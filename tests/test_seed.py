from collections import Counter

from sqlalchemy import select

from app import db
from app.models import Booking, Patient
from tests.invariants import assert_no_double_booking


def test_seeded_history_is_consistent(seeded_with_history):
    assert_no_double_booking()
    with db.session_scope() as s:
        st = Counter(s.scalars(select(Booking.status)).all())
        assert {"completed", "no_show", "cancelled", "confirmed"} <= set(st)
        assert s.scalars(select(Patient.phone)).first().startswith("+9190000")
        # past bookings are finished, future ones are not
        for b in s.scalars(select(Booking)):
            if b.status in ("completed", "no_show"):
                assert b.end_at <= db_now()
            if b.status == "confirmed":
                assert b.start_at >= db_now()


def db_now():
    from app import clock
    return clock.now()


def test_reseed_drops_tables_left_by_the_whatsapp_version(backend):
    """A database made before WhatsApp was removed still has pending_choices (and others) pointing
    at clinics; reseeding must drop them first, or dropping clinics fails on Postgres."""
    from sqlalchemy import inspect, text
    from app import db
    from app.demo.seed import reset_and_seed
    from tests.conftest import ANCHOR
    engine = db.engine()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE pending_choices (clinic_id VARCHAR(40) REFERENCES clinics(id), "
                          "phone VARCHAR(20), choices TEXT)"))
        conn.execute(text("INSERT INTO pending_choices VALUES ('hasya-dental', '+919000000001', '[]')"))
    reset_and_seed(engine, anchor=ANCHOR, with_history=False)
    assert "pending_choices" not in inspect(engine).get_table_names()
