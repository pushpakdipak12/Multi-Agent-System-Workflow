"""Agent-facing tools.

Each function opens its own transaction, never raises for a booking problem,
and returns a plain JSON-friendly dict:
    {"ok": True, ...}                     on success
    {"ok": False, "error": code, "message": ...}  when a rule stops it
Phase 2 wraps these as LangGraph tools without changes.
"""
from datetime import date, datetime

from sqlalchemy.exc import IntegrityError, OperationalError

from app import clock
from app.booking import service as svc
from app.booking.errors import BookingError, SlotUnavailable
from app.db import session_scope
from app.models import Booking


def _label(dt: datetime) -> str:
    return dt.strftime("%a %d %b, %I:%M %p").replace(" 0", " ")


def _booking_dict(b: Booking) -> dict:
    return {
        "booking_id": b.id,
        "status": b.status,
        "service": b.service.name,
        "service_id": b.service_id,
        "doctor": b.doctor.name,
        "doctor_id": b.doctor_id,
        "start_at": b.start_at.isoformat(),
        "end_at": b.end_at.isoformat(),
        "when": _label(b.start_at),
        "price_inr": b.price_inr,
        "patient_name": b.patient.name,
        "hold_expires_at": b.hold_expires_at.isoformat() if b.hold_expires_at else None,
    }


def _run(fn):
    try:
        return fn()
    except BookingError as e:
        return {"ok": False, "error": e.code, "message": e.message, **e.detail}
    except ValueError as e:  # bad phone number, bad date string
        return {"ok": False, "error": "invalid_request", "message": str(e)}
    except (IntegrityError, OperationalError) as e:
        # A database-level guard fired (unique slot, check constraint, lock
        # timeout). Treat it as the time being taken; nothing was written.
        return {"ok": False, "error": SlotUnavailable.code,
                "message": "that time was just taken by someone else", "db_error": type(e).__name__}


def _dt(value) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def _d(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value)


def list_services(clinic_id: str) -> dict:
    def go():
        with session_scope() as s:
            items = [{"service_id": x.id, "code": x.code, "name": x.name, "category": x.category,
                      "duration_min": x.duration_min, "price_inr": x.price_inr, "price_note": x.price_note,
                      "bookable_in_chat": x.bookable_in_chat,
                      "doctors": [d.name for d in x.doctors if d.active]}
                     for x in svc.list_services(s, clinic_id)]
            return {"ok": True, "services": items}
    return _run(go)


def list_doctors(clinic_id: str, service_id: int | None = None) -> dict:
    def go():
        with session_scope() as s:
            svc.get_clinic(s, clinic_id)
            items = [{"doctor_id": d.id, "name": d.name, "role": d.role, "qualification": d.qualification,
                      "languages": d.languages.split(",")} for d in svc.list_doctors(s, clinic_id, service_id)]
            return {"ok": True, "doctors": items}
    return _run(go)


def find_free_slots(clinic_id: str, service_id: int, day: str | date, doctor_id: int | None = None,
                    after: str | None = None, before: str | None = None, limit: int = 8) -> dict:
    def go():
        with session_scope() as s:
            rows = svc.find_free_starts(s, clinic_id, service_id, _d(day), doctor_id, after, before, limit)
            return {"ok": True, "day": _d(day).isoformat(),
                    "slots": [{**r, "start_at": r["start_at"].isoformat(), "end_at": r["end_at"].isoformat(),
                               "when": _label(r["start_at"])} for r in rows]}
    return _run(go)


def hold_slot(clinic_id: str, phone: str, service_id: int, doctor_id: int, start_at: str | datetime,
              patient_name: str | None = None, language: str | None = None) -> dict:
    def go():
        with session_scope() as s:
            b = svc.hold_slot(s, clinic_id, phone, service_id, doctor_id, _dt(start_at), patient_name, language)
            return {"ok": True, **_booking_dict(b)}
    return _run(go)


def confirm_booking(clinic_id: str, booking_id: int) -> dict:
    def go():
        with session_scope() as s:
            b = svc.confirm_booking(s, clinic_id, booking_id)
            return {"ok": True, **_booking_dict(b)}
    return _run(go)


def cancel_booking(clinic_id: str, booking_id: int, reason: str = "") -> dict:
    def go():
        with session_scope() as s:
            b, late = svc.cancel_booking(s, clinic_id, booking_id, reason)
            return {"ok": True, "late_cancellation": late, **_booking_dict(b)}
    return _run(go)


def reschedule_booking(clinic_id: str, booking_id: int, new_start_at: str | datetime,
                       new_doctor_id: int | None = None) -> dict:
    def go():
        with session_scope() as s:
            b = svc.reschedule_booking(s, clinic_id, booking_id, _dt(new_start_at), new_doctor_id)
            return {"ok": True, **_booking_dict(b)}
    return _run(go)


def get_patient_bookings(clinic_id: str, phone: str, include_past: bool = False) -> dict:
    def go():
        with session_scope() as s:
            return {"ok": True, "now": clock.now().isoformat(),
                    "bookings": [_booking_dict(b) for b in svc.patient_bookings(s, clinic_id, phone, include_past)]}
    return _run(go)


def release_expired_holds() -> dict:
    """For a scheduler (phase 5) to run every minute."""
    with session_scope() as s:
        return {"ok": True, "released": svc.release_expired_holds(s)}


TOOLS = {f.__name__: f for f in (list_services, list_doctors, find_free_slots, hold_slot, confirm_booking,
                                 cancel_booking, reschedule_booking, get_patient_bookings)}
