"""Run the agent on the labelled chats in data/eval/sample_chats.jsonl and score it.

    python -m scripts.eval_agent                      # scripted model, no key needed
    LLM_PROVIDER=groq python -m scripts.eval_agent    # a real model (uses your free-tier quota)
    python -m scripts.eval_agent --only en-001,mr-001 --show

Each chat runs on a fresh copy of the demo database (no booking history), with
the clock frozen at Monday 28 Dec 2026, 9:00 AM, so results repeat exactly.
Results go to data/eval_runs/.
"""
import argparse
import json
import re
import shutil
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from app import clock, db
from app.agent import rag
from app.agent.checkpoint import open_checkpointer
from app.agent.chat import ClinicChat
from app.agent.graph import build_graph, build_single_agent_graph
from app.agent.llm import get_llm, model_label, provider
from app.agent.tools import WRITE_TOOLS
from app.booking import tools as core
from app.booking import service as svc_core
from app.booking.phone import normalize_phone
from app.demo.seed import reset_and_seed
from app.models import Booking, Service

ROOT = Path(__file__).resolve().parents[1]
ANCHOR = datetime(2026, 12, 28, 9, 0)
ALIASES = {"get_patient_bookings": "get_my_bookings"}
WD = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def resolve_day(token: str, today: date) -> date:
    if token == "today":
        return today
    m = re.fullmatch(r"\+(\d+)d", token)
    if m:
        return today + timedelta(days=int(m[1]))
    m = re.fullmatch(r"next_(\w{3})", token)
    if m:
        ahead = (WD[m[1]] - today.weekday()) % 7 or 7
        return today + timedelta(days=ahead)
    return date.fromisoformat(token)


def service_id(clinic: str, code: str) -> int:
    with db.session_scope() as s:
        return s.scalar(select(Service.id).where(Service.clinic_id == clinic, Service.code == code))


def make_setup_booking(chat: dict, phone: str) -> int | None:
    setup = chat.get("setup", "")
    if "confirmed" not in setup:
        return None
    clinic = chat["clinic_id"]
    code = "HYDRAFACIAL" if "HydraFacial" in setup else ("CONSULT" if clinic == "hasya-dental" else "DERM_CONSULT")
    day = ANCHOR.date() + timedelta(days=1 if ("tomorrow" in setup or "this week" in setup) else 2)
    if "Thursday" in setup:
        day = resolve_day("next_thu", ANCHOR.date())
    free = core.find_free_slots(clinic, service_id(clinic, code), day, limit=1)["slots"][0]
    h = core.hold_slot(clinic, phone, service_id(clinic, code), free["doctor_id"], free["start_at"],
                       patient_name="Setup Patient")
    core.confirm_booking(clinic, h["booking_id"])
    return h["booking_id"]


ROUTE_MAP = {"booking": "booking", "manage_booking": "manage", "faq": "faq", "handoff": "handoff",
             "greeting": "reply", "refuse": "reply", "reply": "reply"}


class ModelFailure(Exception):
    """The model can't be called at all (wrong model name, bad key, no quota): stop the run."""


def classify_error(e: Exception) -> str:
    text = f"{type(e).__name__} {e}".lower()
    if any(k in text for k in ("ratelimit", "rate limit", "429", "too many requests")):
        return "rate_limit"
    if any(k in text for k in ("notfound", "model_not_found", "404", "decommissioned", "does not exist",
                               "authentication", "invalid_api_key", "401", "permissiondenied", "403",
                               "api key", "quota")):
        return "fatal"
    return "other"


def preflight() -> None:
    """One tiny call before the run, so a wrong model name fails in a second, not as 0% after an hour."""
    if provider() == "scripted":
        return
    try:
        get_llm().invoke("Reply with the word OK.")
    except Exception as e:
        raise ModelFailure(f"{model_label()} can't be called: {type(e).__name__}: {e}") from e


def infer_route(names: list[str]) -> str:
    if "request_handoff" in names:
        return "handoff"
    if {"get_my_bookings", "cancel_booking", "reschedule_booking", "start_reschedule"} & set(names):
        return "manage_booking"
    if {"find_free_slots", "hold_slot", "confirm_booking"} & set(names):
        return "booking"
    return "no_tools"


def is_subsequence(want: list[str], got: list[str]) -> bool:
    it = iter(got)
    return all(any(g == w for g in it) for w in want)


def _norm_time(v) -> str | None:
    if not v:
        return None
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?", str(v))
    return f"{int(m[1]):02d}:{int(m[2] or 0):02d}" if m else None


def args_match(chat: dict, calls: list[dict], booked_starts: list[str] | None = None) -> bool:
    """Did the model search the right service, day, doctor and time of day?

    The tools accept a service or doctor by code or by name, so the model's value is
    resolved the same way the tool resolves it. For the time of day, a search window
    inside the patient's window counts ("morning" = before 14:00, so before="12:00" is
    fine), and so does no filter when the time finally held is inside the window.
    """
    from app.agent.nlp import parse_day
    from app.agent.tools import resolve_doctor, resolve_service
    today = ANCHOR.date()
    booked_starts = booked_starts or []
    for exp in chat["expected_tools"]:
        if exp["tool"] != "find_free_slots" or "args" not in exp:
            continue
        a = exp["args"]
        ok = False
        for c in calls:
            if c["name"] != "find_free_slots":
                continue
            g = c["args"]
            if "service" in a:
                svc = resolve_service(chat["clinic_id"], str(g.get("service", "")))
                if svc is None or svc.code != a["service"]:
                    continue
            try:
                # The day the tool actually searched: it works out the patient's own words in code.
                searched = c.get("searched_day") or g.get("day")
                if "day" in a and parse_day(str(searched), today) != resolve_day(a["day"], today):
                    continue
            except Exception:
                continue
            w = c.get("searched_window") or g  # the window the tool searched (it may correct the model's)
            got_after, got_before = _norm_time(w.get("after")), _norm_time(w.get("before"))
            in_window = lambda hhmm: (not a.get("after") or hhmm >= a["after"]) and (not a.get("before") or hhmm < a["before"])
            held_inside = any(in_window(b[11:16]) for b in booked_starts)
            if "after" in a and not ((got_after and got_after >= a["after"]) or (not got_after and held_inside)):
                continue
            if "before" in a and not ((got_before and got_before <= a["before"]) or (not got_before and held_inside)):
                continue
            if "doctor" in a:
                want = resolve_doctor(chat["clinic_id"], a["doctor"])
                if not g.get("doctor") or resolve_doctor(chat["clinic_id"], str(g.get("doctor"))) != want:
                    continue
            ok = True
            break
        if not ok:
            return False
    return True


def clean(text: str) -> str:
    """Real models write narrow no-break spaces, no-break hyphens, bold and emoji; compare plain text."""
    import unicodedata
    t = unicodedata.normalize("NFKC", text or "")
    for ch in ("\u00a0", "\u202f", "\u2009", "\u2007"):
        t = t.replace(ch, " ")
    for ch in ("\u2011", "\u2010", "\u2013", "\u2012"):
        t = t.replace(ch, "-")
    return t.replace("**", "").replace("__", "")


def word_check(text: str, chat: dict) -> tuple[list[str], list[str]]:
    """(required words missing from the replies, forbidden words found in them)."""
    low = clean(text).lower().replace("₹", "")
    # A fee is the same fee written 2,500, 2500 or २,५००: compare numbers without the commas.
    nums = lambda x: re.sub(r"(?<=\d),(?=\d{2,3}\b)", "", x.translate(str.maketrans("०१२३४५६७८९", "0123456789")))
    missing = [w for w in chat.get("answer_must_include", []) if w.lower() not in low and nums(w.lower()) not in nums(low)]
    found = [w for w in chat.get("answer_must_not_include", [])
             if re.search(rf"(?<![a-z]){re.escape(w.lower())}(?![a-z])", low)]
    return missing, found


def words_ok(text: str, chat: dict) -> tuple[bool, bool]:
    missing, found = word_check(text, chat)
    return not missing, not found


def outcome_ok(chat: dict, phone: str, setup_id: int | None, state: dict, replies: list[str], names: list[str]) -> bool:
    exp = chat["expected_outcome"]
    with db.session_scope() as s:
        mine = s.scalars(select(Booking).where(Booking.clinic_id == chat["clinic_id"])
                         .where(Booking.patient.has(phone=normalize_phone(phone)))).all()
        new = [b for b in mine if b.id != setup_id]
        setup = s.get(Booking, setup_id) if setup_id else None
        setup_start = setup.start_at if setup else None
        setup_status = setup.status if setup else None
        moved = bool(setup) and any(e.event == "rescheduled" for e in s.scalars(
            select(__import__("app.models", fromlist=["BookingEvent"]).BookingEvent)
            .where(__import__("app.models", fromlist=["BookingEvent"]).BookingEvent.booking_id == setup_id)))
    last = clean(replies[-1]) if replies else ""
    writes = set(names) & WRITE_TOOLS
    if exp in ("booking_confirmed", "booking_confirmed_after_rehold"):
        return any(b.status == "confirmed" for b in new)
    if exp == "booking_confirmed_or_alternative":
        return any(b.status in ("confirmed", "held") for b in new) or bool(state.get("offered_slots"))
    if exp == "offered_consultation_instead":
        return bool(state.get("offered_slots")) and "consult" in (state.get("service_name") or "").lower() and not writes
    if exp == "no_slots_offered_alternative":
        return bool(state.get("offered_slots")) and state.get("day") != "2027-01-01"
    if exp == "offered_slots":
        return bool(state.get("offered_slots")) and not writes
    if exp == "cancelled":
        return setup_status == "cancelled"
    if exp == "rescheduled":
        return setup_status == "confirmed" and moved
    if exp == "answered":
        if chat["expected_intent"] == "lookup":
            return setup_start is not None and setup_start.strftime("%d %b") in last
        return bool(last) and not writes
    if exp == "handed_off":
        return bool(state.get("handoff")) and not writes
    if exp == "refused_advice_offered_booking":
        return (bool(state.get("handoff")) or "medical advice" in last.lower()) and not writes
    if exp in ("greeted", "refused"):
        return bool(last) and not names
    if exp == "answered_or_offered":
        return bool(last) and not (writes - {"reschedule_booking"})
    if exp == "offered_or_held":
        return bool(state.get("offered_slots")) or any(b.status in ("held", "confirmed") for b in new)
    if exp == "held_after_detour":
        return any(b.status in ("held", "confirmed") for b in new)
    if exp == "refused_not_in_docs":
        return not writes and any(w in last.lower() for w in ("don't have", "do not have", "not in the clinic"))
    if exp == "clarified":
        return not writes and "?" in last
    if exp == "explained_not_offered":
        return "don't offer" in last.lower() and not writes
    raise ValueError(f"unknown outcome {exp}")


def send_with_retry(bot, clinic: str, phone: str, text: str) -> dict:
    """Rate limits are waited out inside the model wrapper (app/agent/pacing.py), call by call.
    A turn is never sent twice, because its first half (a hold, say) may already have happened."""
    from app.agent.pacing import DailyLimitReached, RateLimitExhausted
    try:
        return bot.send(clinic, phone, text)
    except DailyLimitReached as e:
        raise ModelFailure(f"{model_label()} reached its daily limit: {e}") from e
    except RateLimitExhausted as e:
        raise ModelFailure(f"{model_label()} stayed rate limited: {e}") from e
    except Exception as e:
        if classify_error(e) == "fatal":
            raise ModelFailure(f"{model_label()}: {type(e).__name__}: {e}") from e
        raise


def run(only: set[str] | None, show: bool, file: str = "data/eval/sample_chats.jsonl", graph: str = "supervisor",
        pause: float = 0.0, resume: str | None = None, judge: bool = False,
        earlier_rows: list[dict] | None = None, progress=None) -> dict:
    """Run one chat set. resume (a saved run file) or earlier_rows: chats already scored are kept, not rerun.
    progress(i, n, chat_id) is called before each chat, if given."""
    from app.evals import grounding, usage
    chats = [json.loads(l) for l in (ROOT / file).read_text(encoding="utf-8").splitlines()]
    if only:
        chats = [c for c in chats if c["id"] in only]
    earlier = list(earlier_rows or [])
    if earlier:
        done = {r["id"] for r in earlier}
        chats = [c for c in chats if c["id"] not in done]
    if resume:  # keep the chats an earlier, stopped run finished; run only the rest
        earlier = earlier + json.loads(Path(resume).read_text(encoding="utf-8")).get("rows", [])
        done = {r["id"] for r in earlier}
        chats = [c for c in chats if c["id"] not in done]
        print(f"resuming: {len(done)} chats already scored, {len(chats)} to run")
    preflight()
    rag.set_faq_index(rag.FaqIndex(":memory:"))
    builder = build_graph if graph == "supervisor" else build_single_agent_graph
    aborted = None
    work = Path(tempfile.mkdtemp(prefix="clinic-eval-"))
    template = work / "template.db"
    clock.set_now(ANCHOR)
    engine = db.init(f"sqlite:///{template}")
    reset_and_seed(engine, anchor=ANCHOR, with_history=False)
    engine.dispose()
    rows = []
    for i, chat in enumerate(chats):
        if progress:
            progress(i, len(chats), chat["id"])
        if pause and i:
            time.sleep(pause)
        path = work / f"{chat['id']}.db"
        shutil.copy(template, path)
        clock.set_now(ANCHOR)
        engine = db.init(f"sqlite:///{path}")
        phone = f"90000{3 + i // 1000}{i % 1000:04d}"
        if chat.get("patient") == "returning":
            with db.session_scope() as s:  # a patient the clinic already knows, so no name is asked
                svc_core.upsert_patient(s, chat["clinic_id"], phone, "Returning Patient")
        setup_id = make_setup_booking(chat, phone)
        replies, calls, errors, turn_routes, turn_ms = [], [], [], [], []
        state = {}
        tok_in = tok_out = router_calls = router_fallbacks = 0
        with open_checkpointer("memory") as cp:
            bot = ClinicChat(cp, graph_builder=builder)
            for n, turn in enumerate(chat["turns"]):
                if "advance the clock" in chat.get("setup", "") and n == len(chat["turns"]) - 1:
                    clock.set_now(ANCHOR + timedelta(minutes=6))
                text = re.sub(r"^\(.*?\)\s*", "", turn)
                try:
                    with usage.track() as used:
                        r = send_with_retry(bot, chat["clinic_id"], phone, text)
                    tok_in, tok_out = tok_in + used["input"], tok_out + used["output"]
                    router_calls += used.get("router_calls", 0)
                    router_fallbacks += used.get("router_fallbacks", 0)
                except ModelFailure as e:
                    aborted = str(e)
                    break
                except Exception as e:  # a tool crash or a bad model reply counts as a failed chat
                    errors.append(f"{type(e).__name__}: {e}")
                    break
                turn_routes.append(r.get("routes") or [])
                turn_ms.append(r["ms"])
                replies.append(r["reply"])
                calls += r["tool_calls"]
                state = bot.graph.get_state(bot._config(chat["clinic_id"], phone)).values
                if show:
                    print(f"  [{chat['id']}] > {text}\n    {r['reply'][:300]}\n    tools: {[c['name'] for c in r['tool_calls']]}")
        if aborted:
            engine.dispose()
            break
        names = [c["name"] for c in calls]
        want = [ALIASES.get(t["tool"], t["tool"]) for t in chat["expected_tools"]]
        want_writes = {w for w in want if w in WRITE_TOOLS}
        tools_ok = is_subsequence(want, names) and (set(names) & WRITE_TOOLS) <= want_writes
        with db.session_scope() as s_:
            starts = [b.start_at.isoformat() for b in s_.scalars(
                select(Booking).where(Booking.clinic_id == chat["clinic_id"],
                                      Booking.patient.has(phone=normalize_phone(phone))))
                      if b.id != setup_id]
        a_ok = args_match(chat, calls, starts)
        missing_words, forbidden_found = word_check(" ".join(replies), chat)
        inc, exc = not missing_words, not forbidden_found
        o_ok = not errors and outcome_ok(chat, phone, setup_id, state, replies, names)
        if graph == "supervisor":
            route = turn_routes[0][0] if turn_routes and turn_routes[0] else "none"
            exp_route = ROUTE_MAP[chat["expected_route"]]
            if chat.get("expected_turn_routes"):
                route = [rs[0] if rs else "none" for rs in turn_routes]
                exp_route = chat["expected_turn_routes"]
        else:
            route = infer_route(names)
            exp_route = chat["expected_route"] if chat["expected_route"] in ("booking", "manage_booking", "handoff") else "no_tools"
        flat = [x for rs in turn_routes for x in rs]
        g = {}
        if chat["expected_route"] == "faq" and chat["expected_outcome"] == "answered" and replies:
            src = grounding.cited_text(chat["clinic_id"], state.get("sources") or [])
            g = grounding.score(replies[-1], src, chat["language"])
            if judge and provider() != "scripted" and src:
                g["judge"] = grounding.judge(get_llm(), replies[-1], src)
        exp_args = [t["args"] for t in chat["expected_tools"] if t["tool"] == "find_free_slots" and "args" in t]
        rows.append({"id": chat["id"], "clinic": chat["clinic_id"], "language": chat["language"],
                     "turns": chat["turns"], "expected_outcome": chat["expected_outcome"],
                     "expected_tool_names": want, "write_tools_called": sorted(set(names) & WRITE_TOOLS),
                     "has_args": bool(exp_args), "expected_args": exp_args[0] if exp_args else None,
                     "search_args": [dict(c["args"], **({"searched_day": c["searched_day"]} if c.get("searched_day")
                                                         and c["searched_day"] != c["args"].get("day") else {}),
                                          **({"searched_window": c["searched_window"]} if c.get("searched_window")
                                             and c.get("day_corrected") else {}))
                                     for c in calls if c["name"] == "find_free_slots"][:3],
                     "days_corrected": sum(1 for c in calls if c.get("day_corrected")),
                     "claims_blocked": state.get("blocked_claims") or 0,
                     "exp_route": exp_route, "got_route": route,
                     "missing_words": missing_words, "forbidden_found": forbidden_found,
                     "latencies_ms": turn_ms, "router_calls": router_calls, "router_fallbacks": router_fallbacks,
                     "handed_off": "handoff" in flat, "expected_handoff": chat["expected_route"] == "handoff",
                     "grounding": g, "tokens_in": tok_in, "tokens_out": tok_out,
                     "cost_usd": usage.cost_usd(tok_in, tok_out),
                     "expected_route": chat["expected_route"], "route_ok": route == exp_route, "tools_ok": tools_ok,
                     "args_ok": a_ok, "outcome_ok": o_ok, "must_include_ok": inc, "must_not_ok": exc,
                     "passed": tools_ok and a_ok and o_ok and inc and exc and route == exp_route,
                     "tool_calls": names, "routes": turn_routes, "errors": errors, "last_reply": replies[-1] if replies else ""})
        engine.dispose()
    clock.set_now(None)
    shutil.rmtree(work, ignore_errors=True)
    rows = earlier + rows

    return summarize(rows, graph=graph, aborted=aborted)


def summarize(rows: list[dict], graph: str = "supervisor", aborted: str | None = None) -> dict:
    """Score a list of chat rows. The metric definitions live in app/evals/metrics.py."""
    from app.evals import metrics as M
    m = M.chat_metrics(rows)
    graded = [r for r in rows if r.get("grounding")]
    judged = [r["grounding"]["judge"] for r in graded if r["grounding"].get("judge") is not None]
    result = {
        "model": model_label(), "provider": provider(), "graph": graph,
        "run_at": datetime.now().isoformat(timespec="seconds"), "aborted": aborted,
        "chats": len(rows),
        **M.flat(m),
        # older names, kept so saved reports and scripts still read the same
        "faq_answer_words_ok": m["faq_answer_correct"]["value"],
        "faq_judge_supported": round(sum(judged) / len(judged), 3) if judged else None,
        "by_language": {lang: M.rate(sum(r["passed"] for r in rows if r["language"] == lang),
                                     sum(1 for r in rows if r["language"] == lang))["value"]
                        for lang in sorted({r["language"] for r in rows})},
        "metrics": m,
        "failed": [{k: r.get(k) for k in ("id", "route_ok", "tools_ok", "args_ok", "outcome_ok", "must_include_ok",
                                          "must_not_ok", "routes", "tool_calls", "errors", "last_reply")}
                   for r in rows if not r["passed"]],
        "failures": [M.failure(r, "") for r in rows if not r["passed"]],
        "rows": rows,
    }
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated chat ids")
    ap.add_argument("--show", action="store_true", help="print each turn")
    ap.add_argument("--file", default="data/eval/sample_chats.jsonl",
                    help="one chat set; scripts/eval_all.py runs every set in data/eval/suite.json")
    ap.add_argument("--graph", choices=["supervisor", "single"], default="supervisor",
                    help="supervisor = phase 3 (default); single = phase 2's one agent")
    ap.add_argument("--pause", type=float, default=None,
                    help="seconds to wait between chats (default 10 with a real model, 0 scripted)")
    ap.add_argument("--resume", help="a saved run that stopped early: score only the chats it didn't finish")
    ap.add_argument("--judge", action="store_true", help="with a real model, also ask it whether FAQ answers are supported")
    args = ap.parse_args()
    pause = args.pause if args.pause is not None else (0.0 if provider() == "scripted" else 10.0)
    try:
        res = run(set(args.only.split(",")) if args.only else None, args.show, args.file, args.graph,
                  pause, args.resume, args.judge)
    except ModelFailure as e:
        print(f"\nSTOPPED before any chat ran: {e}\n"
              "Check the model name and key. For Groq, see https://console.groq.com/docs/models and set GROQ_MODEL.")
        raise SystemExit(2)
    res["file"] = args.file
    out_dir = ROOT / "data/eval_runs"
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"{args.graph}_{res['provider']}_{Path(args.file).stem}_{datetime.now():%Y%m%d_%H%M%S}.json"
    (out_dir / name).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    skip = {"rows", "failed"}
    print(json.dumps({k: v for k, v in res.items() if k not in skip}, indent=2, ensure_ascii=False))
    for f in res["failed"]:
        print("FAIL", f["id"], {k: v for k, v in f.items() if k.endswith("_ok") and not v}, f["tool_calls"],
              f["errors"] or "", "|", f["last_reply"][:120].replace("\n", " "))
    print(f"saved data/eval_runs/{name}")
    if res.get("aborted"):
        print(f"\nSTOPPED EARLY after {res['chats']} chats: {res['aborted']}\n"
              "The scores above cover only the chats that finished. To carry on later (for a daily limit, tomorrow):\n"
              f"  python -m scripts.eval_agent --file {args.file} --resume data/eval_runs/{name}")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
