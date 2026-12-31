from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from app import db
from app.booking import tools
from app.models import Slot

D = "hasya-dental"
S = "tvacha-skin"


def count_slots(doctor_id, day):
    lo = datetime.combine(day, datetime.min.time())
    with db.session_scope() as s:
        return s.scalar(select(func.count()).select_from(Slot).where(
            Slot.doctor_id == doctor_id, Slot.start_at >= lo, Slot.start_at < lo + timedelta(days=1)))


def test_split_shift_and_tea_break(ids):
    # Dr. Kulkarni: 10:00-14:00 (16 slots) + 17:00-20:30 minus 18:30-18:45 tea (13 slots)
    assert count_slots(ids["doc"]["kulkarni"], date(2026, 12, 29)) == 29


def test_day_off_holiday_and_leave(ids):
    k = ids["doc"]["kulkarni"]
    assert count_slots(k, date(2027, 1, 3)) == 0        # Sunday, she doesn't work
    assert count_slots(k, date(2027, 1, 1)) == 0        # clinic holiday
    assert count_slots(ids["doc"]["patil"], date(2027, 1, 2)) == 0   # Dr. Patil's leave (anchor + 5)
    assert count_slots(ids["doc"]["patil"], date(2027, 1, 3)) == 12  # Sunday 10:00-13:00


def test_free_starts_respect_breaks_and_shift_end(ids):
    r = tools.find_free_slots(D, ids["svc"][(D, "SCALING")], "2026-12-29", doctor_id=ids["doc"]["kulkarni"], limit=100)
    starts = {x["start_at"][11:16] for x in r["slots"]}
    assert "13:30" in starts and "13:45" not in starts   # 30 min must end by 14:00
    assert "18:00" in starts and "18:15" not in starts   # would run into the tea break
    assert "18:45" in starts


def test_today_needs_lead_time(ids):
    r = tools.find_free_slots(D, ids["svc"][(D, "CONSULT")], "2026-12-28", doctor_id=ids["doc"]["kulkarni"], limit=100)
    assert r["ok"] and r["slots"][0]["start_at"].endswith("10:00:00")  # 9:00 now + 30 min lead, shift starts 10


def test_after_before_filters(ids):
    r = tools.find_free_slots(D, ids["svc"][(D, "CONSULT")], "2026-12-29", after="17:00", before="18:00", limit=100)
    assert r["slots"] and all("17:00" <= x["start_at"][11:16] < "18:00" for x in r["slots"])


def test_doctor_must_offer_service(ids):
    r = tools.find_free_slots(D, ids["svc"][(D, "WHITENING")], "2026-12-29", doctor_id=ids["doc"]["patil"])
    assert r == {"ok": False, "error": "invalid_request", "message": "this doctor does not offer this service",
                 "doctor_id": ids["doc"]["patil"], "service_id": ids["svc"][(D, "WHITENING")]}


def test_beyond_booking_window_is_empty(ids):
    r = tools.find_free_slots(D, ids["svc"][(D, "CONSULT")], "2027-02-20")
    assert r["ok"] and r["slots"] == []


def test_generate_is_idempotent(ids):
    from app.booking.slots import generate_slots
    with db.session_scope() as s:
        assert generate_slots(s, D, date(2026, 12, 29), date(2027, 1, 5)) == 0
