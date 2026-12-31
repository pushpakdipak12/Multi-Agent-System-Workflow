"""Booking rules. Every function takes a Session and runs inside the caller's
transaction; app/booking/tools.py wraps them for the agent.

How double booking is prevented
-------------------------------
1. A booking covers N consecutive 15-minute slot rows of one doctor.
2. To take slots we lock them (SELECT ... FOR UPDATE on Postgres, BEGIN
   IMMEDIATE on SQLite), release any hold on them that has expired, then run
       UPDATE slots SET status=..., booking_id=... WHERE id IN (...) AND status='free'
   and require that exactly N rows changed. If not, the transaction rolls back.
3. A slot row can only point at one booking (and a CHECK constraint ties
   status to booking_id), so two active bookings can never share a slot.
"""
from datetime import date, datetime, timedelta

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app import clock, config
from app.booking.errors import HoldExpired, InvalidRequest, InvalidState, NotFound, SlotUnavailable
from app.booking.phone import normalize_phone
from app.models import (
    ACTIVE_BOOKING_STATUSES, Booking, BookingEvent, Clinic, Doctor, DoctorService,
    Patient, Service, Slot,
)

STEP = timedelta(minutes=config.SLOT_MINUTES)


# ---------- lookups ----------

def get_clinic(s: Session, clinic_id: str) -> Clinic:
    clinic = s.get(Clinic, clinic_id)
    if clinic is None:
        raise NotFound(f"clinic {clinic_id} not found", clinic_id=clinic_id)
    return clinic


def get_service(s: Session, clinic_id: str, service_id: int) -> Service:
    svc = s.get(Service, service_id)
    if svc is None or svc.clinic_id != clinic_id or not svc.active:
        raise NotFound(f"service {service_id} not found at this clinic", service_id=service_id)
    return svc


def get_doctor(s: Session, clinic_id: str, doctor_id: int) -> Doctor:
    doc = s.get(Doctor, doctor_id)
    if doc is None or doc.clinic_id != clinic_id or not doc.active:
        raise NotFound(f"doctor {doctor_id} not found at this clinic", doctor_id=doctor_id)
    return doc


def get_booking(s: Session, clinic_id: str, booking_id: int) -> Booking:
    b = s.get(Booking, booking_id)
    if b is None or b.clinic_id != clinic_id:
        # Same error for "missing" and "other clinic", so ids from one clinic
        # reveal nothing about another.
        raise NotFound(f"booking {booking_id} not found", booking_id=booking_id)
    return b


def doctor_offers(s: Session, doctor_id: int, service_id: int) -> bool:
    return s.get(DoctorService, (doctor_id, service_id)) is not None


def list_services(s: Session, clinic_id: str) -> list[Service]:
    get_clinic(s, clinic_id)
    return list(s.scalars(select(Service).where(Service.clinic_id == clinic_id, Service.active)
                          .order_by(Service.category, Service.price_inr)).all())


def list_doctors(s: Session, clinic_id: str, service_id: int | None = None) -> list[Doctor]:
    q = select(Doctor).where(Doctor.clinic_id == clinic_id, Doctor.active)
    if service_id is not None:
        q = q.join(DoctorService, DoctorService.doctor_id == Doctor.id).where(DoctorService.service_id == service_id)
    return list(s.scalars(q.order_by(Doctor.id)).all())


def upsert_patient(s: Session, clinic_id: str, phone: str, name: str | None = None,
                   language: str | None = None) -> Patient:
    phone = normalize_phone(phone)
    p = s.scalar(select(Patient).where(Patient.clinic_id == clinic_id, Patient.phone == phone))
    if p is None:
        if not name:
            raise InvalidRequest("patient name is needed for a new patient", phone=phone)
        p = Patient(clinic_id=clinic_id, phone=phone, name=name.strip(),
                    preferred_language=language or "en", created_at=clock.now())
        s.add(p)
        s.flush()
    else:
        if name and not p.name:
            p.name = name.strip()
        if language:
            p.preferred_language = language
    return p


def _event(s: Session, booking: Booking, event: str, actor: str, detail: str = "") -> None:
    s.add(BookingEvent(booking_id=booking.id, at=clock.now(), event=event, actor=actor, detail=detail))


# ---------- holds that ran out ----------

def release_expired_holds(s: Session, now: datetime | None = None, slot_ids: list[int] | None = None) -> int:
    """Mark held bookings whose time ran out as expired and free their slots.

    With slot_ids, only holds touching those slots are released (used inside a
    booking transaction). Without, it sweeps the whole database (for a scheduler).
    """
    now = now or clock.now()
    q = select(Booking.id).where(Booking.status == "held", Booking.hold_expires_at <= now)
    if slot_ids is not None:
        q = q.where(Booking.id.in_(select(Slot.booking_id).where(Slot.id.in_(slot_ids))))
    ids = list(s.scalars(q).all())
    if not ids:
        return 0
    s.execute(update(Slot).where(Slot.booking_id.in_(ids))
              .values(status="free", booking_id=None, hold_expires_at=None))
    s.execute(update(Booking).where(Booking.id.in_(ids), Booking.status == "held")
              .values(status="expired", hold_expires_at=None))
    for bid in ids:
        s.add(BookingEvent(booking_id=bid, at=now, event="expired", actor="system"))
    s.flush()
    return len(ids)


# ---------- finding free times ----------

def _is_available(slot: Slot, now: datetime, own_booking_id: int | None = None) -> bool:
    if slot.status == "free":
        return True
    if slot.status == "held" and slot.hold_expires_at is not None and slot.hold_expires_at <= now:
        return True
    return own_booking_id is not None and slot.booking_id == own_booking_id


def find_free_starts(s: Session, clinic_id: str, service_id: int, day: date,
                     doctor_id: int | None = None, after: str | None = None,
                     before: str | None = None, limit: int = 8,
                     own_booking_id: int | None = None) -> list[dict]:
    """Start times on `day` where the service fits in consecutive free slots.

    after/before are "HH:MM" filters, e.g. after="17:00" for an evening slot.
    """
    clinic = get_clinic(s, clinic_id)
    svc = get_service(s, clinic_id, service_id)
    now = clock.now()
    earliest = now + timedelta(minutes=clinic.min_lead_minutes)
    if day > now.date() + timedelta(days=clinic.booking_window_days):
        return []
    n = svc.duration_min // config.SLOT_MINUTES
    doctors = list_doctors(s, clinic_id, service_id)
    if doctor_id is not None:
        doctors = [d for d in doctors if d.id == doctor_id]
        if not doctors:
            raise InvalidRequest("this doctor does not offer this service",
                                 doctor_id=doctor_id, service_id=service_id)
    lo = datetime.combine(day, datetime.min.time())
    hi = lo + timedelta(days=1)
    results = []
    for doc in doctors:
        slots = s.scalars(select(Slot).where(Slot.doctor_id == doc.id, Slot.start_at >= lo,
                                             Slot.start_at < hi).order_by(Slot.start_at)).all()
        for i in range(len(slots) - n + 1):
            run = slots[i:i + n]
            start = run[0].start_at
            if start < earliest:
                continue
            hhmm = start.strftime("%H:%M")
            if after and hhmm < after:
                continue
            if before and hhmm >= before:
                continue
            if any(run[k + 1].start_at != run[k].end_at for k in range(n - 1)):
                continue  # a break or the end of a shift sits inside this run
            if all(_is_available(x, now, own_booking_id) for x in run):
                results.append({"doctor_id": doc.id, "doctor_name": doc.name,
                                "start_at": start, "end_at": run[-1].end_at})
    results.sort(key=lambda r: (r["start_at"], r["doctor_id"]))
    return results[:limit]


# ---------- claiming slots ----------

def _slot_ids_for(s: Session, doctor_id: int, start_at: datetime, n: int) -> list[int]:
    starts = [start_at + STEP * k for k in range(n)]
    rows = s.execute(select(Slot.id, Slot.start_at).where(Slot.doctor_id == doctor_id,
                                                          Slot.start_at.in_(starts))).all()
    if len(rows) != n:
        raise SlotUnavailable("the doctor is not working for the whole of that time",
                              doctor_id=doctor_id, start_at=start_at.isoformat())
    return sorted(r.id for r in rows)


def _lock(s: Session, slot_ids: list[int]) -> None:
    # Postgres: lock rows in id order so two transactions can't deadlock.
    # SQLite ignores FOR UPDATE; BEGIN IMMEDIATE already serialises writers.
    s.execute(select(Slot.id).where(Slot.id.in_(slot_ids)).order_by(Slot.id).with_for_update())


def _claim(s: Session, slot_ids: list[int], booking: Booking, status: str,
           hold_expires_at: datetime | None, allow_own: bool = False) -> None:
    cond = Slot.status == "free"
    if allow_own:
        cond = or_(cond, Slot.booking_id == booking.id)
    res = s.execute(update(Slot).where(Slot.id.in_(slot_ids), cond)
                    .values(status=status, booking_id=booking.id, hold_expires_at=hold_expires_at)
                    .execution_options(synchronize_session=False))
    if res.rowcount != len(slot_ids):
        raise SlotUnavailable("that time was just taken by someone else",
                              start_at=booking.start_at.isoformat())


def _check_future(clinic: Clinic, start_at: datetime) -> None:
    now = clock.now()
    if start_at < now + timedelta(minutes=clinic.min_lead_minutes):
        raise InvalidRequest(f"bookings need to start at least {clinic.min_lead_minutes} minutes from now",
                             start_at=start_at.isoformat())
    if start_at.date() > now.date() + timedelta(days=clinic.booking_window_days):
        raise InvalidRequest(f"bookings open {clinic.booking_window_days} days ahead",
                             start_at=start_at.isoformat())


# ---------- the booking steps ----------

def hold_slot(s: Session, clinic_id: str, phone: str, service_id: int, doctor_id: int,
              start_at: datetime, patient_name: str | None = None, language: str | None = None,
              source: str = "chat", hold_minutes: int | None = None) -> Booking:
    """Reserve a time for a few minutes while the patient confirms."""
    clinic = get_clinic(s, clinic_id)
    svc = get_service(s, clinic_id, service_id)
    get_doctor(s, clinic_id, doctor_id)
    if not doctor_offers(s, doctor_id, service_id):
        raise InvalidRequest("this doctor does not offer this service", doctor_id=doctor_id,
                             service_id=service_id)
    if not svc.bookable_in_chat and source == "chat":
        raise InvalidRequest("this service is booked after a consultation, not directly",
                             service_id=service_id)
    _check_future(clinic, start_at)
    patient = upsert_patient(s, clinic_id, phone, patient_name, language)
    now = clock.now()
    n = svc.duration_min // config.SLOT_MINUTES
    slot_ids = _slot_ids_for(s, doctor_id, start_at, n)
    _lock(s, slot_ids)
    release_expired_holds(s, now, slot_ids)

    # A patient holds one time at a time: picking a new time lets the old one go.
    old = s.scalars(select(Booking).where(Booking.clinic_id == clinic_id, Booking.patient_id == patient.id,
                                          Booking.status == "held")).all()
    for b in old:
        _free_slots(s, b)
        b.status, b.hold_expires_at = "expired", None
        _event(s, b, "expired", "system", "patient picked another time")

    expires = now + timedelta(minutes=hold_minutes or config.HOLD_MINUTES)
    booking = Booking(clinic_id=clinic_id, patient_id=patient.id, doctor_id=doctor_id, service_id=service_id,
                      start_at=start_at, end_at=start_at + STEP * n, status="held",
                      hold_expires_at=expires, price_inr=svc.price_inr, source=source, created_at=now)
    s.add(booking)
    s.flush()
    _claim(s, slot_ids, booking, "held", expires)
    _event(s, booking, "held", "agent", f"until {expires.isoformat()}")
    return booking


def confirm_booking(s: Session, clinic_id: str, booking_id: int) -> Booking:
    b = get_booking(s, clinic_id, booking_id)
    if b.status == "confirmed":
        return b  # confirming twice is harmless
    if b.status != "held":
        raise InvalidState(f"booking is {b.status}, so it can't be confirmed", status=b.status)
    now = clock.now()
    slot_ids = list(s.scalars(select(Slot.id).where(Slot.booking_id == b.id)).all())
    _lock(s, slot_ids)
    s.refresh(b)
    if b.hold_expires_at is None or b.hold_expires_at <= now or b.status != "held":
        release_expired_holds(s, now, slot_ids)
        raise HoldExpired("the hold ran out; please pick the time again", booking_id=b.id)
    n = (b.end_at - b.start_at) // STEP
    res = s.execute(update(Slot).where(Slot.id.in_(slot_ids), Slot.booking_id == b.id, Slot.status == "held")
                    .values(status="booked", hold_expires_at=None)
                    .execution_options(synchronize_session=False))
    if res.rowcount != n:
        raise HoldExpired("the hold was lost; please pick the time again", booking_id=b.id)
    b.status, b.hold_expires_at, b.confirmed_at = "confirmed", None, now
    _event(s, b, "confirmed", "patient")
    s.flush()
    return b


def _free_slots(s: Session, b: Booking) -> None:
    s.execute(update(Slot).where(Slot.booking_id == b.id)
              .values(status="free", booking_id=None, hold_expires_at=None)
              .execution_options(synchronize_session=False))


def cancel_booking(s: Session, clinic_id: str, booking_id: int, reason: str = "",
                   actor: str = "patient") -> tuple[Booking, bool]:
    """Cancel and free the time. Returns (booking, late) where late means inside the notice window."""
    clinic = get_clinic(s, clinic_id)
    b = get_booking(s, clinic_id, booking_id)
    if b.status not in ACTIVE_BOOKING_STATUSES:
        raise InvalidState(f"booking is {b.status}, so it can't be cancelled", status=b.status)
    now = clock.now()
    if b.start_at <= now:
        raise InvalidState("this appointment has already started", status=b.status)
    late = b.status == "confirmed" and b.start_at - now < timedelta(hours=clinic.cancel_notice_hours)
    _free_slots(s, b)
    b.status, b.hold_expires_at, b.cancelled_at = "cancelled", None, now
    b.cancel_reason = (reason or "")[:200]
    _event(s, b, "cancelled", actor, ("late; " if late else "") + (reason or ""))
    s.flush()
    return b, late


def reschedule_booking(s: Session, clinic_id: str, booking_id: int, new_start_at: datetime,
                       new_doctor_id: int | None = None, actor: str = "patient") -> Booking:
    """Move a confirmed booking to a new time (and optionally another doctor) in one step."""
    clinic = get_clinic(s, clinic_id)
    b = get_booking(s, clinic_id, booking_id)
    if b.status != "confirmed":
        raise InvalidState(f"booking is {b.status}; only confirmed bookings can be moved", status=b.status)
    now = clock.now()
    if b.start_at <= now:
        raise InvalidState("this appointment has already started", status=b.status)
    doctor_id = new_doctor_id or b.doctor_id
    get_doctor(s, clinic_id, doctor_id)
    if not doctor_offers(s, doctor_id, b.service_id):
        raise InvalidRequest("this doctor does not offer this service", doctor_id=doctor_id)
    _check_future(clinic, new_start_at)
    n = (b.end_at - b.start_at) // STEP
    new_ids = _slot_ids_for(s, doctor_id, new_start_at, n)
    old_ids = list(s.scalars(select(Slot.id).where(Slot.booking_id == b.id)).all())
    _lock(s, sorted(set(new_ids) | set(old_ids)))
    release_expired_holds(s, now, new_ids)
    old_start, old_doc = b.start_at, b.doctor_id
    # Take the new slots first (slots this booking already has may overlap),
    # then free whatever old slots are no longer used.
    _claim(s, new_ids, b, "booked", None, allow_own=True)
    leftover = [i for i in old_ids if i not in set(new_ids)]
    if leftover:
        s.execute(update(Slot).where(Slot.id.in_(leftover), Slot.booking_id == b.id)
                  .values(status="free", booking_id=None, hold_expires_at=None)
                  .execution_options(synchronize_session=False))
    b.start_at, b.end_at, b.doctor_id = new_start_at, new_start_at + STEP * n, doctor_id
    b.reschedule_count += 1
    _event(s, b, "rescheduled", actor,
           f"from {old_start.isoformat()} doctor {old_doc} to {new_start_at.isoformat()} doctor {doctor_id}")
    s.flush()
    return b


def patient_bookings(s: Session, clinic_id: str, phone: str, include_past: bool = False) -> list[Booking]:
    phone = normalize_phone(phone)
    p = s.scalar(select(Patient).where(Patient.clinic_id == clinic_id, Patient.phone == phone))
    if p is None:
        return []
    q = select(Booking).where(Booking.clinic_id == clinic_id, Booking.patient_id == p.id)
    if not include_past:
        q = q.where(Booking.status.in_(ACTIVE_BOOKING_STATUSES), Booking.start_at > clock.now())
        q = q.where(or_(Booking.status == "confirmed",
                        and_(Booking.status == "held", Booking.hold_expires_at > clock.now())))
    return list(s.scalars(q.order_by(Booking.start_at)).all())


def mark_attendance(s: Session, clinic_id: str, booking_id: int, status: str, actor: str = "owner") -> Booking:
    """Owner marks a past confirmed booking as completed or no_show."""
    if status not in ("completed", "no_show"):
        raise InvalidRequest("status must be completed or no_show")
    b = get_booking(s, clinic_id, booking_id)
    if b.status != "confirmed":
        raise InvalidState(f"booking is {b.status}", status=b.status)
    if b.start_at > clock.now():
        raise InvalidState("this appointment hasn't happened yet")
    b.status = status
    _event(s, b, status, actor)
    s.flush()
    return b
