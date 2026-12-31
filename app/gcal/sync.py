"""Two-way sync between bookings and one Google Calendar per clinic.

pull(): busy events on the calendar block the slots they cover, so the agent never offers
them. A slot is blocked only with a conditional UPDATE from 'free', the same guard bookings
use, so a busy event can never take over a held or booked slot. If an event lands on top of
a booking, nothing is cancelled: it shows on the dashboard as a clash for staff to sort out.
An event that names a doctor (by surname, e.g. "Dr Patil leave") blocks only that doctor;
any other busy event blocks the whole clinic. Free ("transparent") events and the events
this app wrote itself are ignored. When an event is moved or deleted, its slots open again.

push(): each confirmed booking gets one event, moved with the booking and deleted when it is
cancelled. Event ids are fixed per booking ("clinicbooking<id>"), so a crash or a second
scheduler can't create a duplicate: an insert that hits an existing id becomes an update.
"""
import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update

from app import clock
from app.booking.phone import mask_phone
from app.db import session_scope
from app.gcal import config
from app.gcal.client import CalendarError
from app.models import Booking, CalendarEvent, CalendarSync, Clinic, Doctor, Slot

log = logging.getLogger("gcal")
IST = ZoneInfo("Asia/Kolkata")
MAX_ATTEMPTS = 5
_client = None


def client():
    global _client
    if _client is None and config.enabled():
        from app.gcal.client import GoogleCalendarClient
        _client = GoogleCalendarClient(config.service_account_info())
    return _client


def set_client(c) -> None:
    """Tests and the demo put a FakeCalendarClient here."""
    global _client
    _client = c


def event_id(booking_id: int) -> str:
    return f"clinicbooking{booking_id}"  # Google allows a-v and 0-9 in ids; this fits


def _to_ist(value: dict, end: bool = False) -> datetime | None:
    if "dateTime" in value:
        dt = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
        return dt.astimezone(IST).replace(tzinfo=None) if dt.tzinfo else dt
    if "date" in value:  # all-day: from midnight, and the end date is already the day after
        return datetime.fromisoformat(value["date"])
    return None


def _state(s, clinic_id: str, calendar_id: str) -> CalendarSync:
    st = s.get(CalendarSync, clinic_id)
    if st is None:
        st = CalendarSync(clinic_id=clinic_id, calendar_id=calendar_id, conflicts="[]", last_error="")
        s.add(st)
    st.calendar_id = calendar_id
    return st


def _doctor_keys(s, clinic_id: str) -> dict[int, str]:
    out = {}
    for d in s.scalars(select(Doctor).where(Doctor.clinic_id == clinic_id, Doctor.active)):
        surname = d.name.replace("Dr.", "").replace("Dr ", "").split()[-1].lower()
        if len(surname) >= 3:
            out[d.id] = surname
    return out


def busy_windows(events: list[dict], doctors: dict[int, str]) -> list[dict]:
    """[{start, end, doctor_ids or None for all, summary, event_id}] for the events that make time busy."""
    out = []
    for e in events:
        if e.get("status") == "cancelled" or e.get("transparency") == "transparent":
            continue
        if ((e.get("extendedProperties") or {}).get("private") or {}).get("clinicBookingId"):
            continue  # one of our own booking events
        start, end = _to_ist(e.get("start") or {}), _to_ist(e.get("end") or {})
        if not start or not end or end <= start:
            continue
        text = f"{e.get('summary', '')} {e.get('description', '')}".lower()
        named = [d for d, key in doctors.items() if key in text]
        out.append({"start": start, "end": end, "doctor_ids": named or None,
                    "summary": (e.get("summary") or "busy")[:80], "event_id": e.get("id", "")})
    return out


def pull(clinic_id: str, start: datetime | None = None, end: datetime | None = None) -> dict:
    cal = config.calendar_for(clinic_id)
    c = client()
    if not cal or c is None:
        return {"skipped": "calendar not set up"}
    now = clock.now()
    full = start is None  # only a read of the whole window replaces the list of clashes
    with session_scope() as s:
        clinic = s.get(Clinic, clinic_id)
        start = start or now.replace(minute=0, second=0)
        end = end or datetime.combine(now.date() + timedelta(days=clinic.booking_window_days + 1), datetime.min.time())
        doctors = _doctor_keys(s, clinic_id)
    try:
        events = c.list_events(cal, start, end)
    except CalendarError as e:
        with session_scope() as s:
            _state(s, clinic_id, cal).last_error = f"reading the calendar: {e}"[:500]
        log.warning("calendar read for %s failed: %s", clinic_id, e)
        return {"error": str(e)}
    windows = busy_windows(events, doctors)
    blocked = unblocked = 0
    conflicts = []
    with session_scope() as s:
        slots = s.scalars(select(Slot).where(Slot.clinic_id == clinic_id, Slot.start_at >= start,
                                             Slot.start_at < end)).all()
        want = set()
        for sl in slots:
            for w in windows:
                if sl.start_at < w["end"] and sl.end_at > w["start"] and \
                        (w["doctor_ids"] is None or sl.doctor_id in w["doctor_ids"]):
                    want.add(sl.id)
                    if sl.status == "booked" and sl.booking_id:
                        conflicts.append({"booking_id": sl.booking_id, "event": w["summary"],
                                          "at": sl.start_at.isoformat(timespec="minutes")})
                    break
        to_block = [sl.id for sl in slots if sl.id in want and sl.status == "free"]
        to_open = [sl.id for sl in slots if sl.id not in want and sl.status == "blocked" and sl.block_source == "calendar"]
        if to_block:
            blocked = s.execute(update(Slot).where(Slot.id.in_(to_block), Slot.status == "free")
                                .values(status="blocked", block_source="calendar")
                                .execution_options(synchronize_session=False)).rowcount
        if to_open:
            unblocked = s.execute(update(Slot).where(Slot.id.in_(to_open), Slot.status == "blocked",
                                                     Slot.block_source == "calendar", Slot.booking_id.is_(None))
                                  .values(status="free", block_source=None)
                                  .execution_options(synchronize_session=False)).rowcount
        total = s.scalar(select(func.count()).select_from(Slot).where(
            Slot.clinic_id == clinic_id, Slot.status == "blocked", Slot.block_source == "calendar"))
        st = _state(s, clinic_id, cal)
        st.last_pull_at, st.blocked_slots, st.last_error = now, total, ""
        if full:
            seen, uniq = set(), []
            for cf in conflicts:
                if cf["booking_id"] not in seen:
                    seen.add(cf["booking_id"])
                    uniq.append(cf)
            st.conflicts = json.dumps(uniq)
    return {"events": len(windows), "blocked": blocked, "opened": unblocked, "conflicts": len(conflicts)}


def _body(b: Booking, clinic_name: str) -> dict:
    who = b.patient.name.split()
    name = who[0] + (f" {who[-1][0]}." if len(who) > 1 else "")
    phone = b.patient.phone if config.show_phone() else mask_phone(b.patient.phone)
    return {
        "id": event_id(b.id), "status": "confirmed",
        "summary": f"{b.service.name}: {name}",
        "description": (f"Booking #{b.id} with {b.doctor.name}\nPatient: {b.patient.name}, {phone}\n"
                        f"Booked via the {clinic_name} chat assistant. Change it in the assistant, "
                        "not here, or the calendar and the bookings will disagree."),
        "start": {"dateTime": b.start_at.isoformat(), "timeZone": "Asia/Kolkata"},
        "end": {"dateTime": b.end_at.isoformat(), "timeZone": "Asia/Kolkata"},
        "transparency": "opaque",
        "extendedProperties": {"private": {"clinicBookingId": str(b.id), "clinicId": b.clinic_id}},
    }


def _fingerprint(b: Booking) -> str:
    return f"{b.start_at.isoformat()}|{b.end_at.isoformat()}|{b.doctor_id}|{b.service_id}|{b.patient.name}"


def push(clinic_id: str) -> dict:
    cal = config.calendar_for(clinic_id)
    c = client()
    if not cal or c is None:
        return {"skipped": "calendar not set up"}
    now = clock.now()
    counts = {"created": 0, "updated": 0, "deleted": 0, "failed": 0}
    with session_scope() as s:
        clinic_name = s.get(Clinic, clinic_id).name
        rows = {r.booking_id: r for r in s.scalars(select(CalendarEvent).where(CalendarEvent.clinic_id == clinic_id))}
        todo = []
        for b in s.scalars(select(Booking).where(Booking.clinic_id == clinic_id, Booking.status == "confirmed",
                                                 Booking.end_at >= now - timedelta(days=1))):
            r = rows.get(b.id)
            if r is None or r.status != "ok" or r.synced != _fingerprint(b) or r.calendar_id != cal:
                if r is None or r.status != "error" or r.attempts < MAX_ATTEMPTS:
                    todo.append(("upsert", b.id, _body(b, clinic_name), _fingerprint(b)))
        live = {bid for bid, r in rows.items() if r.status == "ok"}
        if live:
            for b in s.scalars(select(Booking).where(Booking.id.in_(live),
                                                     Booking.status.in_(["cancelled", "expired"]))):
                todo.append(("delete", b.id, None, ""))
    for action, bid, body, fp in todo:
        err, how = None, None
        try:
            if action == "upsert":
                try:
                    c.insert(cal, body)
                    how = "created"
                except CalendarError as e:
                    if e.status != 409:
                        raise
                    c.update(cal, body["id"], body)  # already there (an earlier run, or a deleted one): overwrite
                    how = "updated"
            else:
                try:
                    c.delete(cal, event_id(bid))
                except CalendarError as e:
                    if e.status not in (404, 410):
                        raise
                how = "deleted"
        except CalendarError as e:
            err = str(e)[:500]
        with session_scope() as s:
            r = s.get(CalendarEvent, bid)
            if r is None:
                r = CalendarEvent(booking_id=bid, clinic_id=clinic_id, calendar_id=cal, event_id=event_id(bid),
                                  attempts=0, last_error="", updated_at=now)
                s.add(r)
            r.updated_at, r.calendar_id = now, cal
            if err:
                r.status, r.attempts, r.last_error = "error", (r.attempts or 0) + 1, err
                counts["failed"] += 1
                log.warning("calendar event for booking %s not saved: %s", bid, err)
            else:
                r.status, r.attempts, r.last_error = ("deleted" if action == "delete" else "ok"), 0, ""
                if action == "upsert":
                    r.synced = fp
                counts[how] += 1
    with session_scope() as s:
        st = _state(s, clinic_id, cal)
        st.last_push_at = now
        if counts["failed"]:
            st.last_error = f"{counts['failed']} booking(s) couldn't be written to the calendar"
    return counts


def sync_clinic(clinic_id: str) -> dict:
    return {"pull": pull(clinic_id), "push": push(clinic_id)}


def due(clinic_id: str, now: datetime | None = None, seconds: int | None = None) -> bool:
    now = now or clock.now()
    with session_scope() as s:
        st = s.get(CalendarSync, clinic_id)
        return st is None or st.last_pull_at is None or \
            (now - st.last_pull_at).total_seconds() >= (seconds if seconds is not None else config.sync_seconds())


def release_unlinked() -> int:
    """Open the slots a calendar blocked, for clinics whose calendar is no longer linked."""
    linked = set(config.calendars()) if client() is not None else set()
    with session_scope() as s:
        q = update(Slot).where(Slot.status == "blocked", Slot.block_source == "calendar", Slot.booking_id.is_(None))
        if linked:
            q = q.where(Slot.clinic_id.not_in(linked))
        return s.execute(q.values(status="free", block_source=None).execution_options(synchronize_session=False)).rowcount


def sync_all(now: datetime | None = None, force: bool = False) -> dict:
    opened = release_unlinked()
    if opened:
        log.info("opened %s slots that an unlinked calendar had blocked", opened)
    if client() is None:
        return {}
    return {cid: sync_clinic(cid) for cid in config.calendars() if force or due(cid, now)}


def refresh_day(clinic_id: str, day) -> None:
    """Before offering times: read that day again if the last read is over a minute old. Never raises."""
    if client() is None or not config.calendar_for(clinic_id):
        return
    try:
        if due(clinic_id, seconds=60):
            lo = datetime.combine(day, datetime.min.time())
            pull(clinic_id, lo, lo + timedelta(days=1))
    except Exception as e:  # a calendar hiccup must never stop a booking
        log.warning("calendar refresh for %s failed: %s", clinic_id, e)


def status(clinic_id: str) -> dict | None:
    cal = config.calendar_for(clinic_id)
    if not cal:
        return None
    with session_scope() as s:
        st = s.get(CalendarSync, clinic_id)
        errors = s.scalars(select(CalendarEvent).where(CalendarEvent.clinic_id == clinic_id,
                                                       CalendarEvent.status == "error")).all()
        try:
            connected, setup_error = client() is not None, ""
        except Exception as e:  # missing or unreadable key file: show it on the dashboard, don't crash
            connected, setup_error = False, f"Calendar key not usable: {type(e).__name__}: {e}"[:300]
        return {"calendar_id": cal, "connected": connected,
                "last_read": st.last_pull_at.isoformat(timespec="minutes") if st and st.last_pull_at else None,
                "last_write": st.last_push_at.isoformat(timespec="minutes") if st and st.last_push_at else None,
                "blocked_slots": st.blocked_slots if st else 0,
                "clashes": json.loads(st.conflicts) if st else [],
                "write_errors": [{"booking_id": r.booking_id, "error": r.last_error[:200]} for r in errors],
                "last_error": setup_error or (st.last_error if st else "")}
