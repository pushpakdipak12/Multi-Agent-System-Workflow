"""Reset the database and load the two demo clinics with fake history.

    python -m scripts.seed_demo            # uses DATABASE_URL (default sqlite:///./clinic.db)
    python -m scripts.seed_demo --no-history
    python -m scripts.seed_demo --keep-chats   # don't clear the saved test chats

Saved chats (checkpoints.db, or the checkpoint tables in Postgres) of the demo clinics are
cleared too, because the bookings and staff requests they refer to are recreated.
"""
import argparse
import csv
from collections import Counter
from pathlib import Path

from sqlalchemy import func, select

from app import db
from app.demo.seed import reset_and_seed
from app.models import Booking, Clinic, Doctor, Patient, Service

SNAP = Path(__file__).resolve().parents[1] / "data/demo_snapshot"


def export_snapshot() -> None:
    """Write CSVs of what was seeded, so the demo data can be read without a database."""
    SNAP.mkdir(parents=True, exist_ok=True)
    with db.session_scope() as s:
        with open(SNAP / "services.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["clinic", "code", "name", "duration_min", "price_inr", "price_note", "bookable_in_chat", "doctors"])
            for sv in s.scalars(select(Service).order_by(Service.clinic_id, Service.id)):
                w.writerow([sv.clinic_id, sv.code, sv.name, sv.duration_min, sv.price_inr, sv.price_note,
                            sv.bookable_in_chat, "; ".join(d.name for d in sv.doctors)])
        with open(SNAP / "patients.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["clinic", "patient_id", "name", "phone (fake)", "language", "bookings"])
            counts = dict(s.execute(select(Booking.patient_id, func.count()).group_by(Booking.patient_id)).all())
            for p in s.scalars(select(Patient).order_by(Patient.clinic_id, Patient.id)):
                w.writerow([p.clinic_id, p.id, p.name, p.phone, p.preferred_language, counts.get(p.id, 0)])
        with open(SNAP / "bookings.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["booking_id", "clinic", "start_at", "end_at", "doctor", "service", "patient", "status", "price_inr", "source"])
            for b in s.scalars(select(Booking).order_by(Booking.clinic_id, Booking.start_at)):
                w.writerow([b.id, b.clinic_id, b.start_at.isoformat(sep=" "), b.end_at.strftime("%H:%M"), b.doctor.name,
                            b.service.code, b.patient.name, b.status, b.price_inr, b.source])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-history", action="store_true", help="clinics and slots only, no fake patients or bookings")
    ap.add_argument("--no-snapshot", action="store_true")
    ap.add_argument("--keep-chats", action="store_true", help="leave the saved test chats as they are")
    args = ap.parse_args()
    engine = db.init()
    summary = reset_and_seed(engine, with_history=not args.no_history)
    with db.session_scope() as s:
        for c in s.scalars(select(Clinic)):
            st = Counter(s.scalars(select(Booking.status).where(Booking.clinic_id == c.id)).all())
            docs = s.scalar(select(func.count()).select_from(Doctor).where(Doctor.clinic_id == c.id))
            print(f"{c.name}: {docs} doctors, {summary[c.id]['slots']} slots, {summary[c.id]['patients']} patients, "
                  f"bookings {dict(st)}")
    if not args.keep_chats:
        from app.agent.checkpoint import clear_chats
        try:
            n = clear_chats(summary.keys())
            print(f"cleared {n} saved chats")
        except Exception as e:  # e.g. the file is locked; the data is seeded either way
            print(f"couldn't clear the saved chats ({e}); use New chat on /chat for each test number")
    if not args.no_snapshot:
        export_snapshot()
        print(f"snapshot written to {SNAP}")


if __name__ == "__main__":
    main()
