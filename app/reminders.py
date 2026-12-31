"""Appointment reminders, as a call list for clinic staff on the owner dashboard.

The web chat can't reach a patient who isn't on the page, so the app doesn't send reminders
itself. The day before each confirmed visit a reminder becomes due, the dashboard lists it with
the patient's number and a ready message (in the patient's language) to read out or text, and
staff mark it reminded, confirmed or skipped.

How it stays safe to run on a schedule, even on two servers at once:
- plan_reminders() makes one row per booking and booking time. A unique key means a second run
  can't add a duplicate, and a reschedule gets a new row (the old one is skipped).
- staff_done() changes a row only while it is still pending (a conditional UPDATE), so two
  people pressing the button at once record it once.
- skip_stale() skips rows whose booking was cancelled or moved, or whose visit time has passed.
"""
from datetime import datetime, timedelta

from sqlalchemy import select, update

from app import clock
from app.db import session_scope
from app.models import Booking, BookingEvent, ChatActivity, Clinic, Reminder

OFFSETS = {"24h": timedelta(hours=24)}  # one call the day before
LOOKAHEAD = timedelta(days=7)    # plan a week ahead; rows for moved or cancelled bookings are skipped
RESULTS = ("reminded", "confirmed", "skipped")

TEXT = {
    "en": "Reminder: {name}, your {service} with {doctor} at {clinic} is {when}. Please confirm or tell us if you need to change it.",
    "hi": "याद दिला रहे हैं: {name}, {clinic} में {doctor} के साथ आपका {service} {when} है। कृपया पक्का करें या बदलना हो तो बताएं।",
    "mr": "आठवण: {name}, {clinic} येथे {doctor} यांच्याकडे तुमची {service} {when} आहे. कृपया निश्चित करा किंवा बदल हवा असल्यास कळवा.",
}


def note_chat(clinic_id: str, phone: str, at: datetime | None = None) -> None:
    """Record that this number just wrote in the web chat (for the dashboard's recent chats)."""
    at = at or clock.now()
    with session_scope() as s:
        row = s.get(ChatActivity, (clinic_id, phone))
        if row:
            row.last_inbound_at = max(row.last_inbound_at, at)
        else:
            s.add(ChatActivity(clinic_id=clinic_id, phone=phone, last_inbound_at=at))


def _still_holds(b: Booking | None, r: Reminder) -> bool:
    return b is not None and b.status == "confirmed" and b.start_at == r.for_start


def plan_reminders(now: datetime | None = None) -> int:
    """Add reminder rows for confirmed bookings in the next week. Returns rows added."""
    now = now or clock.now()
    added = 0
    with session_scope() as s:
        have = {(r.booking_id, r.kind, r.for_start) for r in s.scalars(
            select(Reminder).where(Reminder.for_start > now))}
        q = select(Booking).where(Booking.status == "confirmed", Booking.start_at > now,
                                  Booking.start_at <= now + LOOKAHEAD)
        for b in s.scalars(q):
            for kind, off in OFFSETS.items():
                if (b.id, kind, b.start_at) in have:
                    continue
                due = b.start_at - off
                booked_at = b.confirmed_at or b.created_at
                if booked_at >= due:
                    continue  # booked inside the last day: they know already
                s.add(Reminder(booking_id=b.id, clinic_id=b.clinic_id, kind=kind, for_start=b.start_at,
                               due_at=due, status="pending"))
                added += 1
    return added


def skip_stale(now: datetime | None = None) -> int:
    """Skip pending rows that no longer make sense. Returns rows skipped."""
    now = now or clock.now()
    n = 0
    with session_scope() as s:
        for r in s.scalars(select(Reminder).where(Reminder.status == "pending")):
            b = s.get(Booking, r.booking_id)
            if not _still_holds(b, r):
                r.status, r.detail = "skipped", "booking cancelled or moved"
            elif now >= r.for_start:
                r.status, r.detail = "skipped", "visit time passed before anyone reminded"
            else:
                continue
            n += 1
    return n


def _when(start: datetime, now: datetime) -> str:
    day = "today" if start.date() == now.date() else "tomorrow" if start.date() == (now + timedelta(days=1)).date() \
        else start.strftime("%a %d %b")
    return f"{day} at {start.strftime('%I:%M %p').lstrip('0').lower()}"


def message_for(s, b: Booking, now: datetime) -> str:
    """The reminder text in the patient's language, for staff to read out or send."""
    clinic = s.get(Clinic, b.clinic_id)
    lang = b.patient.preferred_language if b.patient.preferred_language in TEXT else "en"
    return TEXT[lang].format(name=b.patient.name.split()[0], service=b.service.name, doctor=b.doctor.name,
                             clinic=clinic.name, when=_when(b.start_at, now))


def due_list(clinic_id: str, now: datetime | None = None) -> list[dict]:
    """Reminders staff should give now: due, still pending, booking unchanged, visit not started."""
    now = now or clock.now()
    out = []
    with session_scope() as s:
        q = (select(Reminder).where(Reminder.clinic_id == clinic_id, Reminder.status == "pending",
                                    Reminder.due_at <= now, Reminder.for_start > now).order_by(Reminder.for_start))
        for r in s.scalars(q):
            b = s.get(Booking, r.booking_id)
            if not _still_holds(b, r):
                continue
            out.append({"reminder_id": r.id, "booking_id": b.id, "patient": b.patient.name,
                        "phone": b.patient.phone, "language": b.patient.preferred_language,
                        "service": b.service.name, "doctor": b.doctor.name,
                        "start_at": b.start_at.isoformat(timespec="minutes"), "message": message_for(s, b, now)})
    return out


def staff_done(clinic_id: str, reminder_id: int, result: str, now: datetime | None = None) -> dict:
    """Staff gave (or skipped) a reminder. result: reminded, confirmed (the patient said they'll
    come) or skipped. Raises LookupError if the row isn't this clinic's or is no longer pending."""
    if result not in RESULTS:
        raise ValueError(f"result must be one of {', '.join(RESULTS)}")
    now = now or clock.now()
    status = "skipped" if result == "skipped" else "sent"
    detail = "staff skipped it" if result == "skipped" else f"staff: {result}"
    with session_scope() as s:
        res = s.execute(update(Reminder).where(Reminder.id == reminder_id, Reminder.clinic_id == clinic_id,
                                               Reminder.status == "pending")
                        .values(status=status, sent_at=None if result == "skipped" else now,
                                channel="staff", detail=detail))
        if res.rowcount != 1:
            raise LookupError(f"no pending reminder {reminder_id} for {clinic_id}")
        r = s.get(Reminder, reminder_id)
        if result != "skipped":
            s.add(BookingEvent(booking_id=r.booking_id, at=now, event="reminder_sent", actor="owner",
                               detail=f"{r.kind} reminder given by staff"))
        if result == "confirmed":
            s.add(BookingEvent(booking_id=r.booking_id, at=now, event="patient_confirmed", actor="owner",
                               detail="told staff during the reminder"))
        return {"reminder_id": reminder_id, "status": status, "result": result}
