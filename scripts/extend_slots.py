"""Make slots for the next N days for every clinic. Run daily (phase 5 puts it on a scheduler)."""
import argparse
from datetime import timedelta

from sqlalchemy import select

from app import clock, db
from app.booking.slots import generate_slots
from app.models import Clinic


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=28)
    args = ap.parse_args()
    db.init()
    today = clock.now().date()
    with db.session_scope() as s:
        for c in s.scalars(select(Clinic)):
            n = generate_slots(s, c.id, today, today + timedelta(days=args.days - 1))
            print(f"{c.id}: {n} new slots")


if __name__ == "__main__":
    main()
