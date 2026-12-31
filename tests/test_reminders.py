"""Reminders: planned once the day before each confirmed visit, shown to staff on the owner
dashboard's call list, marked once, and skipped when the booking changed or the visit passed."""
import threading
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app import clock, reminders
from app.booking import tools as core
from app.db import session_scope
from app.models import Booking, BookingEvent, Reminder
from app.scheduler import run_once
from tests.conftest import ANCHOR

D = "hasya-dental"
PHONE = "+919000050001"


def _book(ids, start_offset_h=30, phone=PHONE):
    """Confirm a check-up about start_offset_h hours after ANCHOR."""
    clock.set_now(ANCHOR)
    svc = core.list_services(D)["services"][0]
    day = (ANCHOR + timedelta(hours=start_offset_h)).date().isoformat()
    free = core.find_free_slots(D, svc["service_id"], day, limit=200)["slots"]
    target = ANCHOR + timedelta(hours=start_offset_h)
    slot = min(free, key=lambda f: abs(datetime.fromisoformat(f["start_at"]) - target))
    h = core.hold_slot(D, phone, svc["service_id"], slot["doctor_id"], slot["start_at"], patient_name="Asha Patil")
    c = core.confirm_booking(D, h["booking_id"])
    return c["booking_id"]


def _start(bid):
    with session_scope() as s:
        return s.get(Booking, bid).start_at


def _row(bid):
    with session_scope() as s:
        return s.scalar(select(Reminder).where(Reminder.booking_id == bid))


def test_plan_once_and_show_when_due(ids):
    bid = _book(ids)
    start = _start(bid)
    assert reminders.plan_reminders(ANCHOR) == 1
    assert reminders.plan_reminders(ANCHOR) == 0  # no duplicates on the next run
    assert reminders.due_list(D, start - timedelta(hours=25)) == []  # not due yet
    due = reminders.due_list(D, start - timedelta(hours=24) + timedelta(minutes=1))
    assert [r["booking_id"] for r in due] == [bid]
    r = due[0]
    assert r["phone"] == PHONE  # staff need the whole number to call
    assert r["message"].startswith("Reminder: Asha") and "tomorrow at" in r["message"]


def test_staff_mark_it_once(ids):
    bid = _book(ids)
    start = _start(bid)
    reminders.plan_reminders(ANCHOR)
    at24 = start - timedelta(hours=24) + timedelta(minutes=1)
    rid = reminders.due_list(D, at24)[0]["reminder_id"]
    out = reminders.staff_done(D, rid, "confirmed", at24)
    assert out["status"] == "sent"
    with pytest.raises(LookupError):
        reminders.staff_done(D, rid, "reminded", at24)  # already done
    assert reminders.due_list(D, at24) == []
    with session_scope() as s:
        events = [e.event for e in s.scalars(select(BookingEvent).where(BookingEvent.booking_id == bid))]
    assert events.count("reminder_sent") == 1 and "patient_confirmed" in events
    with pytest.raises(ValueError):
        reminders.staff_done(D, rid, "maybe", at24)


def test_another_clinic_cant_mark_it(ids):
    bid = _book(ids)
    reminders.plan_reminders(ANCHOR)
    with pytest.raises(LookupError):
        reminders.staff_done("tvacha-skin", _row(bid).id, "reminded")


def test_skip_leaves_no_reminder_event(ids):
    bid = _book(ids)
    reminders.plan_reminders(ANCHOR)
    assert reminders.staff_done(D, _row(bid).id, "skipped")["status"] == "skipped"
    with session_scope() as s:
        assert not s.scalar(select(BookingEvent).where(BookingEvent.booking_id == bid,
                                                       BookingEvent.event == "reminder_sent"))


def test_cancelled_or_moved_bookings_drop_off_the_list(ids):
    bid = _book(ids)
    start = _start(bid)
    reminders.plan_reminders(ANCHOR)
    core.cancel_booking(D, bid, "patient asked")
    at24 = start - timedelta(hours=24) + timedelta(minutes=1)
    assert reminders.due_list(D, at24) == []
    assert reminders.skip_stale(at24) == 1
    assert _row(bid).detail == "booking cancelled or moved"


def test_a_moved_booking_gets_a_new_row(ids):
    bid = _book(ids)
    reminders.plan_reminders(ANCHOR)
    svc = core.list_services(D)["services"][0]
    day = (ANCHOR + timedelta(days=3)).date().isoformat()
    slot = core.find_free_slots(D, svc["service_id"], day)["slots"][0]
    core.reschedule_booking(D, bid, slot["start_at"], slot["doctor_id"])
    assert reminders.plan_reminders(ANCHOR) == 1
    reminders.skip_stale(ANCHOR)
    with session_scope() as s:
        rows = sorted((r.status for r in s.scalars(select(Reminder).where(Reminder.booking_id == bid))))
    assert rows == ["pending", "skipped"]


def test_passed_visits_are_skipped(ids):
    bid = _book(ids)
    start = _start(bid)
    reminders.plan_reminders(ANCHOR)
    assert reminders.skip_stale(start + timedelta(minutes=5)) == 1
    assert _row(bid).detail.startswith("visit time passed")


def test_late_bookings_get_no_reminder(ids):
    _book(ids, start_offset_h=6)
    assert reminders.plan_reminders(ANCHOR) == 0  # booked inside the last day: they know already


def test_two_people_pressing_at_once_record_it_once(backend, ids):
    if backend == "sqlite":
        pytest.skip("SQLite serialises writers; the race matters on Postgres")
    bid = _book(ids)
    reminders.plan_reminders(ANCHOR)
    rid = _row(bid).id
    barrier = threading.Barrier(4)
    wins = []

    def run():
        barrier.wait()
        try:
            reminders.staff_done(D, rid, "reminded")
            wins.append(1)
        except LookupError:
            pass
    ts = [threading.Thread(target=run) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(wins) == 1


def test_hindi_and_marathi_text(ids):
    bid = _book(ids)
    with session_scope() as s:
        b = s.get(Booking, bid)
        b.patient.preferred_language = "mr"
    reminders.plan_reminders(ANCHOR)
    msg = reminders.due_list(D, _start(bid) - timedelta(hours=23))[0]["message"]
    assert msg.startswith("आठवण: Asha")


def test_scheduler_run_once(ids):
    _book(ids)
    out = run_once(ANCHOR)
    assert out["reminders_planned"] == 1 and "holds_released" in out and "reminders_skipped" in out
