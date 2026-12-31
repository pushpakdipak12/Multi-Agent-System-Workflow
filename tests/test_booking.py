from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app import clock, db
from app.booking import tools
from app.booking.phone import mask_phone, normalize_phone
from app.models import Booking, Slot
from tests.conftest import ANCHOR
from tests.invariants import assert_no_double_booking

D = "hasya-dental"
S = "tvacha-skin"
TUE10 = "2026-12-29T10:00:00"


def hold(ids, phone="9000011001", code="CONSULT", doc="kulkarni", start=TUE10, name="Test Patient", clinic=D):
    return tools.hold_slot(clinic, phone, ids["svc"][(clinic, code)], ids["doc"][doc], start, patient_name=name)


def test_hold_then_confirm(ids):
    h = hold(ids, code="SCALING")
    assert h["ok"] and h["status"] == "held" and h["end_at"] == "2026-12-29T10:30:00"
    assert h["hold_expires_at"] == (ANCHOR + timedelta(minutes=5)).isoformat()
    c = tools.confirm_booking(D, h["booking_id"])
    assert c["ok"] and c["status"] == "confirmed"
    with db.session_scope() as s:
        st = s.scalars(select(Slot.status).where(Slot.booking_id == h["booking_id"])).all()
    assert st == ["booked", "booked"]
    assert tools.confirm_booking(D, h["booking_id"])["ok"]  # confirming twice is harmless
    assert_no_double_booking()


def test_same_time_cannot_be_held_twice(ids):
    assert hold(ids)["ok"]
    r = hold(ids, phone="9000011002", name="Other")
    assert r["ok"] is False and r["error"] == "slot_unavailable"


def test_overlapping_time_cannot_be_held(ids):
    assert hold(ids, code="SCALING", start="2026-12-29T10:15:00")["ok"]  # 10:15-10:45
    r = hold(ids, phone="9000011002", code="SCALING", start=TUE10, name="Other")  # 10:00-10:30
    assert r["error"] == "slot_unavailable"
    assert hold(ids, phone="9000011003", code="CONSULT", start=TUE10, name="Third")["ok"]  # 10:00-10:15 is still free
    assert_no_double_booking()


def test_other_doctor_same_time_is_fine(ids):
    assert hold(ids)["ok"]
    assert hold(ids, phone="9000011002", doc="joshi", start="2026-12-29T11:00:00", name="Other")["ok"]


def test_hold_expires_and_slot_is_released(ids):
    h1 = hold(ids)
    clock.set_now(ANCHOR + timedelta(minutes=4))
    assert hold(ids, phone="9000011002", name="Other")["error"] == "slot_unavailable"
    clock.set_now(ANCHOR + timedelta(minutes=6))
    free = tools.find_free_slots(D, ids["svc"][(D, "CONSULT")], "2026-12-29", ids["doc"]["kulkarni"])
    assert free["slots"][0]["start_at"] == TUE10  # an expired hold shows as free
    r = tools.confirm_booking(D, h1["booking_id"])
    assert r["error"] == "hold_expired"
    with db.session_scope() as s:
        assert s.get(Booking, h1["booking_id"]).status == "expired"  # kept even though confirm failed
    h2 = hold(ids, phone="9000011002", name="Other")
    assert h2["ok"]
    assert tools.confirm_booking(D, h2["booking_id"])["ok"]
    assert_no_double_booking()


def test_expired_hold_taken_over_without_sweep(ids):
    h1 = hold(ids, code="SCALING")
    clock.set_now(ANCHOR + timedelta(minutes=10))
    h2 = hold(ids, phone="9000011002", code="CONSULT", start="2026-12-29T10:15:00", name="Other")
    assert h2["ok"]
    with db.session_scope() as s:
        assert s.get(Booking, h1["booking_id"]).status == "expired"
        # h1's other slot (10:00) went back to free too
        assert s.scalar(select(Slot.status).where(Slot.doctor_id == ids["doc"]["kulkarni"],
                                                  Slot.start_at == datetime(2026, 12, 29, 10, 0))) == "free"
    assert_no_double_booking()


def test_sweep_releases_holds(ids):
    hold(ids)
    clock.set_now(ANCHOR + timedelta(minutes=6))
    assert tools.release_expired_holds()["released"] == 1
    assert tools.release_expired_holds()["released"] == 0


def test_new_hold_by_same_patient_releases_old_one(ids):
    h1 = hold(ids)
    h2 = hold(ids, start="2026-12-29T11:00:00")
    assert h2["ok"]
    assert tools.confirm_booking(D, h1["booking_id"])["error"] == "invalid_state"
    assert hold(ids, phone="9000011002", name="Other")["ok"]  # 10:00 is free again


def test_cancel_frees_the_time(ids):
    h = hold(ids)
    tools.confirm_booking(D, h["booking_id"])
    c = tools.cancel_booking(D, h["booking_id"], "out of town")
    assert c["ok"] and c["status"] == "cancelled" and c["late_cancellation"] is False
    assert hold(ids, phone="9000011002", name="Other")["ok"]
    assert tools.cancel_booking(D, h["booking_id"])["error"] == "invalid_state"


def test_late_cancellation_is_flagged(ids):
    h = hold(ids, start="2026-12-28T11:00:00")  # today, 2 hours from now; notice is 4 hours
    tools.confirm_booking(D, h["booking_id"])
    assert tools.cancel_booking(D, h["booking_id"])["late_cancellation"] is True


def test_reschedule_moves_and_frees(ids):
    h = hold(ids, code="SCALING")
    tools.confirm_booking(D, h["booking_id"])
    r = tools.reschedule_booking(D, h["booking_id"], "2026-12-29T10:15:00")  # overlaps its own old time
    assert r["ok"] and r["start_at"] == "2026-12-29T10:15:00" and r["end_at"] == "2026-12-29T10:45:00"
    assert hold(ids, phone="9000011002", name="Other")["ok"]  # 10:00 freed
    r = tools.reschedule_booking(D, h["booking_id"], "2026-12-30T17:00:00", new_doctor_id=ids["doc"]["patil"])
    assert r["ok"] is False  # Patil doesn't work Wednesday evening
    r = tools.reschedule_booking(D, h["booking_id"], "2026-12-31T17:00:00", new_doctor_id=ids["doc"]["patil"])
    assert r["ok"] and r["doctor"] == "Dr. Rohan Patil"
    assert_no_double_booking()


def test_reschedule_to_taken_time_changes_nothing(ids):
    a = hold(ids)
    tools.confirm_booking(D, a["booking_id"])
    b = hold(ids, phone="9000011002", start="2026-12-29T11:00:00", name="Other")
    tools.confirm_booking(D, b["booking_id"])
    r = tools.reschedule_booking(D, b["booking_id"], TUE10)
    assert r["error"] == "slot_unavailable"
    mine = tools.get_patient_bookings(D, "9000011002")["bookings"]
    assert mine[0]["start_at"] == "2026-12-29T11:00:00"
    assert_no_double_booking()


def test_cannot_book_the_past_or_too_soon(ids):
    assert hold(ids, start="2026-12-28T09:15:00")["error"] == "invalid_request"   # inside 30 min lead time
    assert hold(ids, start="2026-12-21T10:00:00")["error"] == "invalid_request"


def test_service_booked_after_consultation_only(ids):
    r = hold(ids, code="RCT")
    assert r["error"] == "invalid_request"


def test_clinics_are_kept_apart(ids):
    h = hold(ids)
    assert tools.confirm_booking(S, h["booking_id"])["error"] == "not_found"
    assert tools.cancel_booking(S, h["booking_id"])["error"] == "not_found"
    # a skin-clinic service can't be booked with a dental doctor
    r = tools.hold_slot(D, "9000011005", ids["svc"][(S, "PEEL")], ids["doc"]["kulkarni"], TUE10, patient_name="X")
    assert r["error"] == "not_found"
    # the same phone number is a separate patient at each clinic
    assert tools.get_patient_bookings(S, "9000011001")["bookings"] == []


def test_patient_bookings_lookup(ids):
    h = hold(ids, phone="+91 90000 11001")
    tools.confirm_booking(D, h["booking_id"])
    got = tools.get_patient_bookings(D, "09000011001")
    assert [b["booking_id"] for b in got["bookings"]] == [h["booking_id"]]
    assert got["bookings"][0]["when"] == "Tue 29 Dec, 10:00 AM"


def test_new_patient_needs_a_name(ids):
    r = tools.hold_slot(D, "9000011009", ids["svc"][(D, "CONSULT")], ids["doc"]["kulkarni"], TUE10)
    assert r["error"] == "invalid_request"


def test_database_rejects_slot_without_owner(ids):
    with pytest.raises(IntegrityError):
        with db.session_scope() as s:
            s.execute(update(Slot).where(Slot.id == 1).values(status="booked", booking_id=None))


def test_phone_helpers():
    assert normalize_phone("98 2222 3333") == "+919822223333"
    assert normalize_phone("+91-98222-23333") == "+919822223333"
    assert mask_phone("+919822223333") == "+91******3333"
    with pytest.raises(ValueError):
        normalize_phone("12345")
