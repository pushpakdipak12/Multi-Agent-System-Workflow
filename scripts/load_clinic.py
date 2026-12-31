"""Add one clinic from a JSON file and make its slots, without fake history.

    python -m scripts.load_clinic data/clinics/my-clinic.json --days 28
"""
import argparse
from datetime import timedelta

from app import clock, db
from app.booking.slots import generate_slots
from app.demo.loader import load_clinic
from app.models import Base


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--days", type=int, default=28)
    args = ap.parse_args()
    engine = db.init()
    Base.metadata.create_all(engine)
    with db.session_scope() as s:
        clinic, _ = load_clinic(s, args.path)
        today = clock.now().date()
        n = generate_slots(s, clinic.id, today, today + timedelta(days=args.days - 1))
        print(f"loaded {clinic.name}: {n} slots")


if __name__ == "__main__":
    main()
