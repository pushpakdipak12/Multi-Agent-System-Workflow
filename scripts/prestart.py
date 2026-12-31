"""Run once when the container starts: create tables, and seed the demo clinics if asked.

DEMO_SEED=1 fills an EMPTY database with the two fictional clinics and their history.
It never touches a database that already has clinics, so a real clinic's data is safe.
"""
import os

from sqlalchemy import func, select

from app import db
from app.models import Base, Clinic


def main() -> None:
    engine = db.init()
    Base.metadata.create_all(engine)
    with db.session_scope() as s:
        clinics = s.scalar(select(func.count()).select_from(Clinic))
    if clinics == 0 and os.environ.get("DEMO_SEED") == "1":
        from app.demo.seed import reset_and_seed
        reset_and_seed(engine, with_history=True)
        print("seeded the two demo clinics")
    else:
        print(f"{clinics} clinics in the database; nothing seeded")


if __name__ == "__main__":
    main()
