"""Fill the database with two fictional clinics, fake patients and a booking history.

Everything is random but repeatable (fixed seed), and dated relative to
`anchor` (today by default): one week of past visits and four weeks ahead.
"""
import random
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock, config
from app.booking.slots import generate_slots
from app.demo.loader import load_clinic
from app.models import Base, Booking, BookingEvent, Holiday, Patient, Service, Slot

ROOT = Path(__file__).resolve().parents[2]
CLINIC_FILES = [ROOT / "data/clinics/hasya-dental.json", ROOT / "data/clinics/tvacha-skin.json"]

FIRST = ["Aditya", "Akash", "Amol", "Anil", "Ankita", "Anuja", "Ashwini", "Bhagyashree", "Chetan", "Deepak",
         "Dhanashree", "Ganesh", "Gauri", "Harshad", "Jayashree", "Kavita", "Ketan", "Komal", "Madhuri", "Mahesh",
         "Manasi", "Mangesh", "Neha", "Nikhil", "Omkar", "Pallavi", "Pooja", "Prachi", "Pranav", "Prasad",
         "Rahul", "Rajesh", "Rutuja", "Sachin", "Sagar", "Sakshi", "Sandeep", "Shital", "Shubham", "Snehal",
         "Sonali", "Suhas", "Sunita", "Swapnil", "Tejas", "Vaishali", "Vijay", "Yogesh", "Ayesha", "Imran",
         "Farhan", "Sana", "Rakesh", "Priyanka", "Anand", "Meghana"]
LAST = ["Jadhav", "Pawar", "Chavan", "Mane", "More", "Gaikwad", "Kadam", "Salunkhe", "Mohite", "Shinde",
        "Bhosale", "Patil", "Kulkarni", "Desai", "Kamble", "Mulla", "Shaikh", "Nikam", "Yadav", "Ghorpade",
        "Sawant", "Mali", "Khot", "Deshmukh", "Jagtap"]
LANGS = ["en", "mr", "mr", "hi", "en", "mr"]
CANCEL_REASONS = ["not feeling well", "out of town", "work came up", "will come next week", "booked by mistake", ""]

# Doctor leave days, as days after the anchor date.
LEAVE = {"hasya-dental": [("patil", 5, "Dr. Patil on leave")],
         "tvacha-skin": [("deshpande", 9, "Dr. Deshpande at a conference")]}


def _fake_phone(clinic_no: int, i: int) -> str:
    # +91 90000 1xxxx for the dental clinic, +91 90000 2xxxx for the skin clinic.
    return f"+9190000{clinic_no}{i:04d}"


def _make_patients(s: Session, rng: random.Random, clinic_id: str, clinic_no: int, count: int,
                   anchor: datetime) -> list[Patient]:
    used, out = set(), []
    i = 1
    while len(out) < count:
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        if name in used:
            continue
        used.add(name)
        p = Patient(clinic_id=clinic_id, name=name, phone=_fake_phone(clinic_no, 100 + i),
                    preferred_language=rng.choice(LANGS), created_at=anchor - timedelta(days=rng.randint(10, 400)))
        s.add(p)
        out.append(p)
        i += 1
    s.flush()
    return out


def _place(s: Session, rng: random.Random, clinic_id: str, run: list[Slot], svc: Service, patient: Patient,
           status: str, anchor: datetime) -> Booking:
    start = run[0].start_at
    created = min(start - timedelta(hours=rng.randint(3, 120)), anchor - timedelta(minutes=5))
    b = Booking(clinic_id=clinic_id, patient_id=patient.id, doctor_id=run[0].doctor_id, service_id=svc.id,
                start_at=start, end_at=run[-1].end_at, status=status, price_inr=svc.price_inr,
                source=rng.choice(["chat", "chat", "chat", "phone", "walk_in"]
                                  if svc.bookable_in_chat else ["phone", "walk_in"]), created_at=created,
                confirmed_at=created + timedelta(minutes=2) if status != "expired" else None)
    s.add(b)
    s.flush()
    s.add(BookingEvent(booking_id=b.id, at=created, event="held", actor="agent"))
    if status == "expired":
        s.add(BookingEvent(booking_id=b.id, at=created + timedelta(minutes=config.HOLD_MINUTES), event="expired",
                           actor="system"))
        return b
    s.add(BookingEvent(booking_id=b.id, at=created + timedelta(minutes=2), event="confirmed", actor="patient"))
    if status == "cancelled":
        b.cancelled_at = min(start - timedelta(hours=rng.randint(1, 48)), anchor - timedelta(minutes=1))
        b.cancel_reason = rng.choice(CANCEL_REASONS)
        s.add(BookingEvent(booking_id=b.id, at=b.cancelled_at, event="cancelled", actor="patient", detail=b.cancel_reason))
    else:
        for x in run:  # confirmed, completed and no_show keep their slots
            x.status, x.booking_id = "booked", b.id
        if status in ("completed", "no_show"):
            s.add(BookingEvent(booking_id=b.id, at=run[-1].end_at, event=status, actor="owner"))
    return b


def _fill_history(s: Session, rng: random.Random, clinic_id: str, patients: list[Patient], anchor: datetime) -> None:
    services = {sv.id: sv for sv in s.scalars(select(Service).where(Service.clinic_id == clinic_id))}
    from app.models import DoctorService, Doctor
    doctors = s.scalars(select(Doctor).where(Doctor.clinic_id == clinic_id)).all()
    # Regulars come back more often, so a few patients have several visits.
    weights = [3 if i < len(patients) // 4 else 1 for i in range(len(patients))]
    booked_days: set[tuple[int, date]] = set()  # one visit per patient per day
    for doc in doctors:
        offered = [services[ds.service_id] for ds in s.scalars(select(DoctorService).where(DoctorService.doctor_id == doc.id))]
        slots = s.scalars(select(Slot).where(Slot.doctor_id == doc.id).order_by(Slot.start_at)).all()
        i = 0
        while i < len(slots):
            start = slots[i].start_at
            days_ahead = (start.date() - anchor.date()).days
            busy = 0.35 if days_ahead < 0 else 0.45 if days_ahead < 3 else 0.2 if days_ahead < 10 else 0.08
            if rng.random() > busy:
                i += 1
                continue
            svc = rng.choice(offered)
            n = svc.duration_min // config.SLOT_MINUTES
            run = slots[i:i + n]
            if len(run) < n or any(run[k + 1].start_at != run[k].end_at for k in range(n - 1)) \
                    or any(x.status != "free" for x in run):
                i += 1
                continue
            past = start < anchor
            if past:
                status = rng.choices(["completed", "no_show", "cancelled", "expired"], [80, 9, 9, 2])[0]
            else:
                status = rng.choices(["confirmed", "cancelled"], [90, 10])[0]
            for _ in range(20):
                patient = rng.choices(patients, weights)[0]
                if (patient.id, start.date()) not in booked_days:
                    break
            else:
                i += 1
                continue
            if status != "cancelled":
                booked_days.add((patient.id, start.date()))
            _place(s, rng, clinic_id, run, svc, patient, status, anchor)
            i += n
    s.flush()


def seed(s: Session, anchor: datetime | None = None, rng_seed: int = 2026, with_history: bool = True) -> dict:
    anchor = anchor or clock.now()
    rng = random.Random(rng_seed)
    first_day = anchor.date() - timedelta(days=7)
    last_day = anchor.date() + timedelta(days=27)
    summary = {}
    for no, path in enumerate(CLINIC_FILES, start=1):
        clinic, doctors = load_clinic(s, path)
        for key, offset, reason in LEAVE.get(clinic.id, []):
            s.add(Holiday(clinic_id=clinic.id, doctor_id=doctors[key].id, day=anchor.date() + timedelta(days=offset),
                          reason=reason))
        s.flush()
        n_slots = generate_slots(s, clinic.id, first_day, last_day)
        patients = _make_patients(s, rng, clinic.id, no, 45, anchor) if with_history else []
        if with_history:
            _fill_history(s, rng, clinic.id, patients, anchor)
        summary[clinic.id] = {"slots": n_slots, "patients": len(patients)}
    return summary


# Tables from the WhatsApp version (removed 31 Dec 2026). Some point at clinics, so they are
# dropped first, or dropping clinics would fail on a database made by an older version.
OLD_TABLES = ("pending_choices", "contact_windows", "processed_messages")


def drop_old_tables(engine) -> None:
    from sqlalchemy import inspect, text
    have = set(inspect(engine).get_table_names())
    with engine.begin() as conn:
        for name in OLD_TABLES:
            if name in have:
                conn.execute(text(f"DROP TABLE {name}"))


def reset_and_seed(engine, anchor: datetime | None = None, with_history: bool = True) -> dict:
    from app.db import session_scope
    drop_old_tables(engine)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with session_scope() as s:
        return seed(s, anchor, with_history=with_history)
