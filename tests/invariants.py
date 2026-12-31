"""Checks that must hold in the database at every moment."""
from collections import defaultdict

from sqlalchemy import select

from app import clock, db
from app.models import Booking, Slot


def assert_no_double_booking() -> None:
    now = clock.now()
    with db.session_scope() as s:
        active = [b for b in s.scalars(select(Booking).where(Booking.status.in_(("confirmed", "completed", "no_show", "held"))))
                  if b.status != "held" or (b.hold_expires_at and b.hold_expires_at > now)]
        by_doc = defaultdict(list)
        for b in active:
            by_doc[b.doctor_id].append((b.start_at, b.end_at, b.id))
        for doc, items in by_doc.items():
            items.sort()
            for (s1, e1, id1), (s2, e2, id2) in zip(items, items[1:]):
                assert s2 >= e1, f"doctor {doc}: bookings {id1} and {id2} overlap"
        # Every live booking owns exactly the slots it covers, and no slot is shared.
        for b in active:
            owned = s.scalars(select(Slot).where(Slot.booking_id == b.id).order_by(Slot.start_at)).all()
            assert owned, f"booking {b.id} has no slots"
            assert owned[0].start_at == b.start_at and owned[-1].end_at == b.end_at, f"booking {b.id} slots don't match"
            assert all(x.doctor_id == b.doctor_id for x in owned)
            want = "held" if b.status == "held" else "booked"
            assert all(x.status == want for x in owned), f"booking {b.id} slot status wrong"
        for x in s.scalars(select(Slot).where(Slot.booking_id.is_not(None))):
            assert x.status in ("held", "booked")
