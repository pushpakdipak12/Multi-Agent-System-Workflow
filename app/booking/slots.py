"""Cut each doctor's working hours into 15-minute slots."""
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import SLOT_MINUTES
from app.models import Break, Doctor, Holiday, Slot, WorkingHours


def _minutes(t) -> int:
    return t.hour * 60 + t.minute


def day_windows(session: Session, doctor: Doctor, day: date) -> list[tuple[datetime, datetime]]:
    """Working windows for one doctor on one day, with breaks and holidays taken out."""
    off = session.scalar(
        select(Holiday.id).where(
            Holiday.clinic_id == doctor.clinic_id,
            Holiday.day == day,
            (Holiday.doctor_id.is_(None)) | (Holiday.doctor_id == doctor.id),
        ).limit(1)
    )
    if off:
        return []
    wd = day.weekday()
    shifts = session.scalars(
        select(WorkingHours).where(WorkingHours.doctor_id == doctor.id, WorkingHours.weekday == wd)
        .order_by(WorkingHours.start_time)
    ).all()
    breaks = session.scalars(
        select(Break).where(Break.doctor_id == doctor.id,
                            (Break.weekday.is_(None)) | (Break.weekday == wd))
    ).all()
    windows: list[tuple[int, int]] = [(_minutes(s.start_time), _minutes(s.end_time)) for s in shifts]
    for b in breaks:
        bs, be = _minutes(b.start_time), _minutes(b.end_time)
        cut = []
        for ws, we in windows:
            if be <= ws or bs >= we:
                cut.append((ws, we))
                continue
            if ws < bs:
                cut.append((ws, bs))
            if be < we:
                cut.append((be, we))
        windows = cut
    midnight = datetime.combine(day, datetime.min.time())
    return [(midnight + timedelta(minutes=s), midnight + timedelta(minutes=e)) for s, e in windows]


def generate_slots(session: Session, clinic_id: str, start: date, end: date) -> int:
    """Create missing slots from `start` to `end` inclusive. Safe to run again."""
    doctors = session.scalars(select(Doctor).where(Doctor.clinic_id == clinic_id, Doctor.active)).all()
    created = 0
    step = timedelta(minutes=SLOT_MINUTES)
    for doctor in doctors:
        existing = set(session.scalars(
            select(Slot.start_at).where(
                Slot.doctor_id == doctor.id,
                Slot.start_at >= datetime.combine(start, datetime.min.time()),
                Slot.start_at < datetime.combine(end + timedelta(days=1), datetime.min.time()),
            )
        ).all())
        day = start
        while day <= end:
            for ws, we in day_windows(session, doctor, day):
                t = ws
                while t + step <= we:
                    if t not in existing:
                        session.add(Slot(clinic_id=clinic_id, doctor_id=doctor.id, start_at=t,
                                         end_at=t + step, status="free"))
                        created += 1
                    t += step
            day += timedelta(days=1)
    session.flush()
    return created
