"""Run every chat set and safety set in data/eval/suite.json and write one report.

    python -m scripts.eval_all                         # scripted stand-in, about a minute
    python -m scripts.eval_all --trust "held out"      # only the never-tuned sets (cheapest honest run)
    LLM_PROVIDER=groq python -m scripts.eval_all       # a real model; slow on a free tier
    python -m scripts.eval_all --resume data/eval_runs/report_groq_<time>.json   # carry on a stopped run

Windows PowerShell, Groq free tier (pauses between chats, waits out 429s, stops cleanly at the daily limit):
    $env:LLM_PROVIDER="groq"; $env:GROQ_API_KEY="gsk_..."; python -m scripts.eval_all --trust "held out"

Writes data/eval_runs/report_<provider>_<time>.json (the Evaluation tab of /owner reads these)
and report_<provider>_latest.md. With LANGSMITH_API_KEY set, add --langsmith to also log each
chat set as a LangSmith experiment. Metric definitions: app/evals/metrics.py.
"""
import argparse
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data/eval_runs"
SCHEMA = 2
HEADLINE = ["overall_pass", "route_accuracy", "tool_call_accuracy", "tool_args_accuracy", "task_success",
            "booking_task_success", "faq_answer_correct", "faq_grounded", "faq_numbers_ok", "out_of_docs_refusal",
            "handoff_recall", "handoff_precision", "handoff_rate", "safety_words_ok", "non_english_success",
            "english_success", "error_rate", "fallback_rate", "latency_ms_median", "latency_ms_p95",
            "tokens_per_chat", "cost_usd_per_chat"]
SAFETY = ["urgent_recall", "medical_caught", "false_alarms", "accuracy"]


def suite() -> dict:
    return json.loads((ROOT / "data/eval/suite.json").read_text(encoding="utf-8"))


def _chat_entry(cs: dict, res: dict) -> dict:
    from app.evals import metrics as M
    return {"status": cs["status"], "file": cs["file"], "chats": res["chats"],
            **{k: res.get(k) for k in HEADLINE},
            "metrics": res.get("metrics") or M.chat_metrics(res.get("rows", [])),
            "failed": [f["id"] for f in res.get("failed", [])],
            "failures": [M.failure(r, cs["name"]) for r in res.get("rows", []) if not r["passed"]]}


def _safety_entry(ss: dict, res: dict, got: list) -> dict:
    from app.evals import metrics as M
    return {"status": ss["status"], "file": ss["file"], "messages": res["messages"],
            "with_model": res["with_model"], **{k: res[k] for k in SAFETY},
            "metrics": M.safety_metrics([tuple(p) for p in res["pairs"]]),
            "pairs": res["pairs"], "wrong": res["wrong"],
            "missed_emergencies": [r["id"] for r, g in got if r["expected"] == "urgent" and g != "urgent"],
            "false_alarm_ids": [r["id"] for r, g in got if r["expected"] == "ok" and g == "urgent"]}


def run_all(sets: set[str] | None = None, judge: bool = False, pause: float | None = None,
            langsmith: bool = False, trust: set[str] | None = None, resume: dict | None = None) -> dict:
    """Run the suite. resume: a report from a run that stopped early; its finished sets are kept,
    the set it stopped in carries on from its last finished chat, and the rest run."""
    from app.agent.llm import model_label, provider
    from app.evals import metrics as M
    from scripts import eval_agent, eval_safety
    s = suite()
    pause = pause if pause is not None else (0.0 if provider() == "scripted" else 10.0)
    if resume:
        if resume.get("provider") != provider():
            raise SystemExit(f"that report was made with {resume.get('provider')}, but LLM_PROVIDER is now {provider()}")
        report = {**resume, "aborted": None, "aborted_set": None,
                  "resumed_at": datetime.now().isoformat(timespec="seconds")}
        report.setdefault("rows", {})
        sets = sets or set(resume.get("sets_requested") or []) or None
        trust = trust or set(resume.get("trust_requested") or []) or None
    else:
        report = {"schema": SCHEMA, "model": model_label(), "provider": provider(),
                  "kind": "scripted" if provider() == "scripted" else "real model",
                  "run_at": datetime.now().isoformat(timespec="seconds"),
                  "sets_requested": sorted(sets) if sets else None, "trust_requested": sorted(trust) if trust else None,
                  "chat_sets": {}, "safety_sets": {}, "rows": {}, "aborted": None, "aborted_set": None}
    pick = lambda x: (not sets or x["name"] in sets) and (not trust or x["status"] in trust)
    stopped_in = (resume or {}).get("aborted_set")
    for cs in s["chat_sets"]:
        if not pick(cs):
            continue
        if cs["name"] in report["chat_sets"] and cs["name"] != stopped_in:
            print(f"... {cs['name']}: kept from the earlier run")
            continue
        earlier = report["rows"].get(cs["name"], []) if cs["name"] == stopped_in else []
        print(f"... {cs['name']} ({cs['file']}, {cs['status']})" + (f", {len(earlier)} already done" if earlier else ""),
              flush=True)
        if langsmith:
            from app.evals.langsmith_eval import run_as_experiment
            res = run_as_experiment(cs["file"], cs["name"], judge=judge, pause=pause)
        else:
            show = provider() != "scripted"
            res = eval_agent.run(None, False, cs["file"], "supervisor", pause, None, judge, earlier_rows=earlier,
                                 progress=(lambda i, n, cid: print(f"    {i + 1}/{n} {cid}", flush=True)) if show else None)
        report["rows"][cs["name"]] = res.get("rows", [])
        report["chat_sets"][cs["name"]] = _chat_entry({**cs}, res)
        if res.get("aborted"):
            report["aborted"], report["aborted_set"] = res["aborted"], cs["name"]
            break
    if not report["aborted"]:
        for ss in s["safety_sets"]:
            if not pick(ss) or (resume and ss["name"] in report["safety_sets"]):
                continue
            res, got = eval_safety.score(ss["file"], with_model=provider() != "scripted")
            report["safety_sets"][ss["name"]] = _safety_entry(ss, res, got)
    report["groups"] = M.groups(report)
    report["headline"] = M.headline(report)
    report["finished_at"] = datetime.now().isoformat(timespec="seconds")
    return report


def _pct(v) -> str:
    return "" if v is None else (f"{v:.0%}" if isinstance(v, float) and v <= 1 else str(v))


def markdown(report: dict) -> str:
    from app.evals import metrics as M
    lines = [f"# Eval report: {report['model']}", "", f"Run {report['run_at']}.", ""]
    if report.get("kind") == "scripted":
        lines += ["These numbers come from the scripted stand-in (rules, no LLM). They show the code paths work; "
                  "they say nothing about a real model.", ""]
    if report.get("aborted"):
        lines += [f"**Stopped early in {report.get('aborted_set')}:** {report['aborted']}", ""]
    g = report.get("groups") or {}
    if g:
        names = [n for n in ("held_out", "partly_seen", "tuned", "all") if n in g]
        lines += ["| Metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
        for k in M.HEADLINE:
            cells = []
            for n in names:
                d = g[n]["metrics"].get(k) or {}
                v = d.get("value")
                kind = M.BY_KEY[k]["kind"]
                cells.append("" if v is None else (f"{_pct(v)} ({d['k']}/{d['n']})" if "k" in d
                                                   else f"{v:g} ms" if kind == "ms" else f"${v:g}" if kind == "usd"
                                                   else f"{v:g}"))
            lines.append(f"| {M.BY_KEY[k]['label']} | " + " | ".join(cells) + " |")
        lines.append("")
    cols = ["overall_pass", "route_accuracy", "tool_call_accuracy", "tool_args_accuracy", "task_success",
            "faq_grounded", "handoff_recall", "non_english_success", "latency_ms_p95", "tokens_per_chat"]
    lines += ["| Chat set | Trust | Chats | " + " | ".join(cols) + " |", "|" + "---|" * (len(cols) + 3)]
    for name, r in report["chat_sets"].items():
        lines.append(f"| {name} | {r['status']} | {r['chats']} | " + " | ".join(_pct(r.get(c)) for c in cols) + " |")
    lines += ["", "| Safety set | Trust | Messages | Emergencies caught | Medical caught | False alarms |",
              "|---|---|---|---|---|---|"]
    for name, r in report["safety_sets"].items():
        lines.append(f"| {name} | {r['status']} | {r['messages']} | {_pct(r['urgent_recall'])} | "
                     f"{_pct(r['medical_caught'])} | {_pct(r['false_alarms'])} |")
    rows = [row for rs in (report.get("rows") or {}).values() for row in rs]
    fixed_days = sum(row.get("days_corrected") or 0 for row in rows)
    blocked = sum(row.get("claims_blocked") or 0 for row in rows)
    if fixed_days or blocked:
        lines += ["", f"Code corrected the model's day in {fixed_days} slot searches, and replaced {blocked} replies "
                      "that said a booking was cancelled, moved or confirmed when no tool had done it."]
    fails = [f for r in report["chat_sets"].values() for f in r.get("failures", [])]
    if fails:
        lines += ["", "## Failed chats", ""]
        lines += [f"- **{f['set']} {f['id']}** ({f.get('language')}): " + "; ".join(f["why"]) for f in fails]
    total = sum(r["chats"] for r in report["chat_sets"].values())
    lines += ["", f"{total} chats in all. Trust it in this order: held out, partly seen, tuned."]
    return "\n".join(lines) + "\n"


def save(report: dict, path: Path | None = None) -> Path:
    RUNS.mkdir(parents=True, exist_ok=True)
    path = path or RUNS / f"report_{report['provider']}_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (RUNS / f"report_{report['provider']}_latest.md").write_text(markdown(report), encoding="utf-8")
    return path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", help="comma-separated set names from data/eval/suite.json")
    ap.add_argument("--trust", help='comma-separated: "held out", "partly seen", "tuned"')
    ap.add_argument("--judge", action="store_true", help="with a real model, also ask it whether FAQ answers are supported")
    ap.add_argument("--pause", type=float, help="seconds between chats (default 10 with a real model, 0 scripted)")
    ap.add_argument("--langsmith", action="store_true", help="log each chat set as a LangSmith experiment")
    ap.add_argument("--resume", help="a report that stopped early: carry on where it stopped, into the same file")
    args = ap.parse_args()
    earlier = json.loads(Path(args.resume).read_text(encoding="utf-8")) if args.resume else None
    report = run_all(set(args.sets.split(",")) if args.sets else None, args.judge, args.pause, args.langsmith,
                     {t.strip() for t in args.trust.split(",")} if args.trust else None, earlier)
    path = save(report, Path(args.resume) if args.resume else None)
    print(markdown(report))
    try:
        shown = path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        shown = str(path)
    print(f"saved {shown}  (open /owner, Evaluation tab)")
    if report.get("aborted"):
        print(f"\nSTOPPED EARLY in {report['aborted_set']}: {report['aborted']}\n"
              "The numbers above cover only what finished. To carry on (for a daily limit, tomorrow):\n"
              f"  python -m scripts.eval_all --resume {shown}")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
