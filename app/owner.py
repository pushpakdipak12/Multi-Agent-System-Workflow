"""What the owner dashboard shows, as plain dicts (one clinic at a time).

Everything here is read from the clinic's own tables. Patient phone numbers are masked;
names are shown, since the clinic already has them. The one exception is the reminder call list,
which shows the full number because staff have to call or text it.
"""
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from app import clock
from app.booking.phone import mask_phone
from app.db import session_scope
from app.models import Booking, BookingEvent, ChatActivity, Clinic, Handoff, Reminder

ROOT = Path(__file__).resolve().parents[1]


def _t(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


def day_bookings(s, clinic_id: str, day: date) -> list[dict]:
    start, end = datetime.combine(day, datetime.min.time()), datetime.combine(day + timedelta(days=1), datetime.min.time())
    rows = s.scalars(select(Booking).where(Booking.clinic_id == clinic_id, Booking.start_at >= start,
                                           Booking.start_at < end, Booking.status != "expired")
                     .order_by(Booking.start_at)).all()
    ids = [b.id for b in rows]
    rem = {}
    for r in s.scalars(select(Reminder).where(Reminder.booking_id.in_(ids))) if ids else []:
        if r.for_start == next(b.start_at for b in rows if b.id == r.booking_id):
            rem.setdefault(r.booking_id, {})[r.kind] = r.status
    said_yes = set(s.scalars(select(BookingEvent.booking_id).where(BookingEvent.booking_id.in_(ids),
                                                                   BookingEvent.event == "patient_confirmed"))) if ids else set()
    now = clock.now()
    return [{"booking_id": b.id, "time": _t(b.start_at), "start_at": b.start_at.isoformat(timespec="minutes"),
             "patient": b.patient.name, "phone": mask_phone(b.patient.phone), "service": b.service.name,
             "doctor": b.doctor.name, "status": b.status, "source": b.source,
             "reminders": rem.get(b.id, {}), "patient_confirmed": b.id in said_yes,
             "can_mark": b.status == "confirmed" and b.start_at <= now} for b in rows]


def summary(clinic_id: str, day: date | None = None) -> dict:
    now = clock.now()
    day = day or now.date()
    calendar = _calendar(clinic_id)  # its own session; SQLite allows one writer at a time
    from app import reminders
    to_remind = reminders.due_list(clinic_id, now)  # its own session too
    with session_scope() as s:
        clinic = s.get(Clinic, clinic_id)
        if clinic is None:
            raise LookupError(f"no clinic {clinic_id}")
        bookings = day_bookings(s, clinic_id, day)
        counts = {}
        for b in bookings:
            counts[b["status"]] = counts.get(b["status"], 0) + 1
        since = now - timedelta(days=30)
        done = dict(s.execute(select(Booking.status, func.count()).where(
            Booking.clinic_id == clinic_id, Booking.start_at >= since, Booking.start_at < now,
            Booking.status.in_(["completed", "no_show"])).group_by(Booking.status)).all())
        attended = done.get("completed", 0) + done.get("no_show", 0)
        week = s.scalar(select(func.count()).select_from(Booking).where(
            Booking.clinic_id == clinic_id, Booking.status == "confirmed", Booking.start_at >= now,
            Booking.start_at < now + timedelta(days=7)))
        handoffs = [{"handoff_id": h.id, "kind": h.kind, "reason": h.reason, "phone": mask_phone(h.phone),
                     "message": h.patient_message[-400:], "waiting_since": h.created_at.isoformat(timespec="minutes"),
                     "minutes_waiting": int((now - h.created_at).total_seconds() // 60)}
                    for h in s.scalars(select(Handoff).where(Handoff.clinic_id == clinic_id, Handoff.status == "open")
                                       .order_by(Handoff.created_at))]
        handoffs.sort(key=lambda h: (h["kind"] != "urgent", h["waiting_since"]))
        week_handoffs = dict(s.execute(select(Handoff.kind, func.count()).where(
            Handoff.clinic_id == clinic_id, Handoff.created_at >= now - timedelta(days=7)).group_by(Handoff.kind)).all())
        chats = [{"phone": mask_phone(c.phone), "last_message_at": c.last_inbound_at.isoformat(timespec="minutes")}
                 for c in s.scalars(select(ChatActivity).where(ChatActivity.clinic_id == clinic_id,
                                                              ChatActivity.last_inbound_at >= now - timedelta(hours=24))
                                    .order_by(ChatActivity.last_inbound_at.desc()).limit(50))]
        day_start = datetime.combine(day, datetime.min.time())
        rem = dict(s.execute(select(Reminder.status, func.count()).where(
            Reminder.clinic_id == clinic_id, Reminder.due_at >= day_start,
            Reminder.due_at < day_start + timedelta(days=1)).group_by(Reminder.status)).all())
        skipped = [r.detail for r in s.scalars(select(Reminder).where(
            Reminder.clinic_id == clinic_id, Reminder.status.in_(["skipped", "failed"]),
            Reminder.due_at >= day_start, Reminder.due_at < day_start + timedelta(days=1)))]
        reasons = {}
        for d in skipped:
            reasons[d] = reasons.get(d, 0) + 1
        return {
            "clinic": {"id": clinic.id, "name": clinic.name, "city": clinic.city},
            "day": day.isoformat(), "now": now.isoformat(timespec="minutes"),
            "bookings": bookings, "counts": counts, "week_ahead_confirmed": week,
            "no_show_rate_30d": round(done.get("no_show", 0) / attended, 3) if attended else None,
            "visits_30d": attended,
            "open_handoffs": handoffs, "handoffs_7d": week_handoffs,
            "chats_24h": chats,
            "reminders_due": to_remind, "reminders_today": rem, "reminder_problems": reasons,
            "accuracy": latest_eval(),
            "calendar": calendar,
        }


def _calendar(clinic_id: str) -> dict | None:
    from app.gcal.sync import status
    return status(clinic_id)


EVAL_DIR: Path | None = None  # None: ROOT/data/eval_runs (tests point it elsewhere)
RUN_NAME = re.compile(r"^report_[a-z0-9-]+_\d{8}_\d{6}\.json$")


def _eval_dir() -> Path:
    return EVAL_DIR or ROOT / "data/eval_runs"


def _runs() -> list[Path]:
    """Saved suite reports, newest first (by the time in the file name)."""
    d = _eval_dir()
    files = [p for p in d.glob("report_*_*.json") if RUN_NAME.match(p.name)] if d.exists() else []
    return sorted(files, key=lambda p: p.stem[-15:], reverse=True)


def _read(path: Path) -> dict:
    from app.evals import metrics as M
    r = json.loads(path.read_text(encoding="utf-8"))
    if not r.get("groups") and r.get("rows"):
        r["groups"] = M.groups(r)
    r = M.normalize(r)
    r["file"] = path.name
    if not r.get("headline") or r["headline"].get("group") is None:
        r["headline"] = M.headline(r)
    return r


def eval_runs() -> dict:
    """Every saved eval run (for the Evaluation tab's pickers), plus what each metric means."""
    from app.evals import metrics as M
    out = []
    for p in _runs():
        try:
            r = _read(p)
        except (OSError, ValueError, KeyError) as e:
            out.append({"file": p.name, "error": f"can't read this report: {type(e).__name__}"})
            continue
        out.append({"file": p.name, "model": r.get("model"), "provider": r.get("provider"), "kind": r.get("kind"),
                    "run_at": r.get("run_at"), "aborted": r.get("aborted"), "schema": r.get("schema", 1),
                    "chats": sum(cs.get("chats", 0) for cs in r.get("chat_sets", {}).values()),
                    "safety_messages": sum(ss.get("messages", 0) for ss in r.get("safety_sets", {}).values()),
                    "headline": r.get("headline")})
    return {"runs": out, "catalog": M.CATALOG, "headline_keys": M.HEADLINE}


def eval_report(name: str) -> dict:
    """One saved run, in the shape the Evaluation tab reads. Only names from the runs folder are allowed."""
    if not RUN_NAME.match(name or ""):
        raise LookupError("not an eval report name")
    path = _eval_dir() / name
    if not path.is_file():
        raise LookupError(f"no eval report {name}")
    return _read(path)


def latest_eval() -> dict | None:
    """The newest eval report, preferring a real model's over the scripted stand-in's."""
    runs = _runs()
    if not runs:
        return None
    real = [p for p in runs if not p.name.startswith("report_scripted_")]
    r = _read((real or runs)[0])
    keep = ["overall_pass", "route_accuracy", "tool_call_accuracy", "tool_args_accuracy", "task_success",
            "faq_grounded", "handoff_recall", "latency_ms_median", "tokens_per_chat", "cost_usd_per_chat"]
    return {"model": r["model"], "provider": r["provider"], "kind": r.get("kind"), "run_at": r["run_at"],
            "file": r["file"], "headline": r.get("headline"),
            "chat_sets": {n: {"status": v["status"], "chats": v["chats"], **{k: v.get(k) for k in keep}}
                          for n, v in r["chat_sets"].items()},
            "safety_sets": {n: {k: v.get(k) for k in ("status", "messages", "urgent_recall", "medical_caught",
                                                      "false_alarms")} for n, v in r.get("safety_sets", {}).items()},
            "aborted": r.get("aborted")}


def reminder_done(clinic_id: str, reminder_id: int, result: str) -> dict:
    from app import reminders
    return reminders.staff_done(clinic_id, reminder_id, result)


def mark(clinic_id: str, booking_id: int, status: str) -> dict:
    from app.booking import service
    with session_scope() as s:
        b = service.mark_attendance(s, clinic_id, booking_id, status)
        return {"booking_id": b.id, "status": b.status}
