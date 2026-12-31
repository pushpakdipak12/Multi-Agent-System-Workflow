"""Fail the build when an eval score drops.

    python -m scripts.eval_gate                    # run every set with the scripted stand-in and compare
    python -m scripts.eval_gate --report data/eval_runs/report_groq_....json
    python -m scripts.eval_gate --update-baseline  # only after you've checked a change is a real improvement

Compares against data/eval/baseline.json, one baseline per provider. A score may not fall
by more than the tolerance (0 for the scripted stand-in, whose results repeat exactly; 0.05
for a real model, whose answers vary a little run to run). Emergencies caught and false
alarms are stricter: a single extra missed emergency fails. Floors in the baseline file
apply whatever the baseline says. Exit code 1 means a regression; the list says where.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "data/eval/baseline.json"
HIGHER_IS_BETTER = ["overall_pass", "route_accuracy", "tool_call_accuracy", "tool_args_accuracy", "task_success",
                    "booking_task_success", "faq_grounded", "faq_numbers_ok", "handoff_recall", "handoff_precision",
                    "safety_words_ok", "faq_answer_correct", "out_of_docs_refusal", "non_english_success"]
LOWER_IS_BETTER = ["error_rate", "fallback_rate"]


def tolerance(provider: str) -> float:
    return 0.0 if provider == "scripted" else 0.05


def compare(report: dict, baseline: dict) -> list[str]:
    prov = report["provider"]
    base = baseline.get("providers", {}).get(prov)
    problems = []
    if report.get("aborted"):
        problems.append(f"the run stopped early: {report['aborted']}")
    if base:
        tol = tolerance(prov)
        for name, b in base["chat_sets"].items():
            r = report["chat_sets"].get(name)
            if r is None:
                problems.append(f"{name}: not in this run")
                continue
            for k in HIGHER_IS_BETTER:
                if b.get(k) is not None and r.get(k) is not None and r[k] < b[k] - tol - 1e-9:
                    problems.append(f"{name}: {k} fell from {b[k]:.3f} to {r[k]:.3f}")
            for k in LOWER_IS_BETTER:
                if b.get(k) is not None and r.get(k) is not None and r[k] > b[k] + tol + 1e-9:
                    problems.append(f"{name}: {k} rose from {b[k]:.3f} to {r[k]:.3f}")
        for name, b in base["safety_sets"].items():
            r = report["safety_sets"].get(name)
            if r is None:
                problems.append(f"{name}: not in this run")
                continue
            if r["urgent_recall"] < b["urgent_recall"] - 1e-9:
                problems.append(f"{name}: emergencies caught fell from {b['urgent_recall']:.3f} to "
                                f"{r['urgent_recall']:.3f} (missed {', '.join(r.get('missed_emergencies', []))})")
            if r["false_alarms"] > b["false_alarms"] + tol + 1e-9:
                problems.append(f"{name}: false alarms rose from {b['false_alarms']:.3f} to {r['false_alarms']:.3f}")
    for key, floor in baseline.get("floors", {}).items():
        group, metric = key.rsplit(".", 1)
        r = report["chat_sets"].get(group) or report["safety_sets"].get(group)
        if r is not None and r.get(metric) is not None and r[metric] < floor:
            problems.append(f"{group}: {metric} {r[metric]:.3f} is under the floor {floor}")
    return problems


def baseline_from(report: dict, old: dict) -> dict:
    new = dict(old)
    new.setdefault("providers", {})[report["provider"]] = {
        "model": report["model"], "run_at": report["run_at"],
        "chat_sets": {n: {k: r.get(k) for k in HIGHER_IS_BETTER + LOWER_IS_BETTER}
                      for n, r in report["chat_sets"].items()},
        "safety_sets": {n: {"urgent_recall": r["urgent_recall"], "false_alarms": r["false_alarms"]}
                        for n, r in report["safety_sets"].items()},
    }
    return new


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", help="score this saved report instead of running the evals")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args()
    if args.report:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    else:
        from scripts.eval_all import run_all
        report = run_all()
    old = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    if args.update_baseline:
        if report.get("aborted"):
            sys.exit("not saving a baseline from a run that stopped early")
        BASELINE.write_text(json.dumps(baseline_from(report, old), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"baseline for {report['provider']} saved to data/eval/baseline.json")
        return
    if report["provider"] not in old.get("providers", {}):
        print(f"no baseline for {report['provider']} yet; only the floors were checked. "
              "Look over the report, then run with --update-baseline to set one.")
    problems = compare(report, old)
    if problems:
        print("EVAL GATE FAILED:")
        for p in problems:
            print("  -", p)
        sys.exit(1)
    print(f"eval gate passed for {report['provider']} ({sum(r['chats'] for r in report['chat_sets'].values())} chats, "
          f"{sum(r['messages'] for r in report['safety_sets'].values())} safety messages)")


if __name__ == "__main__":
    main()
