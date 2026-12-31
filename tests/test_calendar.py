"""Google Calendar sync, against a fake calendar that behaves like Google's for what we use."""
import json
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app import clock
from app.booking import tools as core
from app.db import session_scope
from app.gcal import sync
from app.gcal.client import CalendarError, FakeCalendarClient, GoogleCalendarClient
from app.models import Slot
from tests.conftest import ANCHOR

D = "hasya-dental"
CAL = "hasya-test@group.calendar.google.com"
PHONE = "+919000088001"
TOMORROW = ANCHOR.date() + timedelta(days=1)


@pytest.fixture
def cal(ids, monkeypatch):
    monkeypatch.setenv("GCAL_CALENDARS", f"{D}:{CAL}")
    fake = FakeCalendarClient()
    sync.set_client(fake)
    clock.set_now(ANCHOR)
    return fake


def at(h, m=0, day=TOMORROW):
    return datetime.combine(day, datetime.min.time()).replace(hour=h, minute=m)


def free_starts(svc_code="CONSULT", ids=None, day=TOMORROW, doctor=None):
    svc = next(s for s in core.list_services(D)["services"] if s["code"] == svc_code)
    r = core.find_free_slots(D, svc["service_id"], day.isoformat(), doctor, limit=500)
    return {(x["doctor_id"], x["start_at"][11:16]) for x in r["slots"]}, svc


def test_busy_event_blocks_and_frees_again(cal, ids):
    before, _ = free_starts()
    assert any(t == "10:00" for _, t in before)
    eid = cal.add_busy(CAL, "Staff meeting", at(10), at(11))
    out = sync.pull(D)
    after, _ = free_starts()
    assert out["blocked"] > 0 and not any("10:00" <= t < "11:00" for _, t in after)
    assert any(t == "11:00" for _, t in after)
    del cal.events[(CAL, eid)]
    out = sync.pull(D)
    assert out["opened"] > 0 and free_starts()[0] == before


def test_event_naming_a_doctor_blocks_only_that_doctor(cal, ids):
    cal.add_busy(CAL, "Dr Kulkarni at a conference", at(10), at(13))
    sync.pull(D)
    starts, _ = free_starts()
    kul, patil = ids["doc"]["kulkarni"], ids["doc"]["patil"]
    assert not any(d == kul and "10:00" <= t < "13:00" for d, t in starts)
    with session_scope() as s:  # Dr Patil's slots that morning, if any, are untouched
        patil_blocked = s.scalars(select(Slot).where(Slot.doctor_id == patil, Slot.status == "blocked")).all()
    assert patil_blocked == []


def test_free_and_own_events_are_ignored_and_all_day_events_block(cal, ids):
    cal.add_busy(CAL, "Reminder: order gloves", at(10), at(12), transparent=True)
    cal.events[(CAL, "clinicbooking999")] = {"id": "clinicbooking999", "summary": "x", "status": "confirmed",
                                              "start": {"dateTime": at(15).isoformat() + "+05:30"},
                                              "end": {"dateTime": at(16).isoformat() + "+05:30"},
                                              "extendedProperties": {"private": {"clinicBookingId": "999"}}}
    assert sync.pull(D)["blocked"] == 0
    cal.add_busy(CAL, "Clinic closed for repairs", TOMORROW.isoformat(),
                 (TOMORROW + timedelta(days=1)).isoformat(), all_day=True)
    sync.pull(D)
    assert free_starts()[0] == set()


def test_a_busy_event_never_takes_a_booked_slot(cal, ids):
    starts, svc = free_starts()
    doc, t = sorted(starts)[0]
    h = core.hold_slot(D, PHONE, svc["service_id"], doc, f"{TOMORROW.isoformat()}T{t}:00", patient_name="Asha Patil")
    bid = core.confirm_booking(D, h["booking_id"])["booking_id"]
    hh, mm = map(int, t.split(":"))
    cal.add_busy(CAL, "Dentist away", at(hh, mm), at(hh, mm) + timedelta(minutes=30))
    sync.pull(D)
    assert core.get_patient_bookings(D, PHONE)["bookings"][0]["booking_id"] == bid  # still booked
    st = sync.status(D)
    assert st["clashes"] and st["clashes"][0]["booking_id"] == bid


def test_hold_cannot_claim_a_blocked_slot(cal, ids):
    starts, svc = free_starts()
    doc, t = sorted(starts)[0]
    hh, mm = map(int, t.split(":"))
    cal.add_busy(CAL, "Blocked", at(hh, mm), at(hh, mm) + timedelta(minutes=15))
    sync.pull(D)
    r = core.hold_slot(D, PHONE, svc["service_id"], doc, f"{TOMORROW.isoformat()}T{t}:00", patient_name="Asha Patil")
    assert not r["ok"]


def _book(svc_code="CONSULT", phone=PHONE):
    starts, svc = free_starts(svc_code)
    doc, t = sorted(starts)[0]
    h = core.hold_slot(D, phone, svc["service_id"], doc, f"{TOMORROW.isoformat()}T{t}:00", patient_name="Asha Patil")
    return core.confirm_booking(D, h["booking_id"])["booking_id"]


def test_bookings_are_written_moved_and_removed(cal, ids):
    bid = _book()
    assert sync.push(D)["created"] == 1
    ev = cal.live(CAL)[f"clinicbooking{bid}"]
    assert ev["summary"].endswith("Asha P.") and "******" in ev["description"]
    assert ev["extendedProperties"]["private"]["clinicBookingId"] == str(bid)
    assert sync.push(D) == {"created": 0, "updated": 0, "deleted": 0, "failed": 0}  # nothing changed
    later = core.find_free_slots(D, next(s for s in core.list_services(D)["services"] if s["code"] == "CONSULT")["service_id"],
                                 TOMORROW.isoformat(), after="17:00")["slots"][0]
    core.reschedule_booking(D, bid, later["start_at"], later["doctor_id"])
    assert sync.push(D)["updated"] == 1
    assert cal.live(CAL)[f"clinicbooking{bid}"]["start"]["dateTime"].startswith(later["start_at"][:16])
    core.cancel_booking(D, bid, "patient asked")
    assert sync.push(D)["deleted"] == 1 and f"clinicbooking{bid}" not in cal.live(CAL)
    assert sync.push(D)["deleted"] == 0


def test_a_crash_after_insert_never_makes_a_duplicate(cal, ids):
    bid = _book()
    sync.push(D)
    with session_scope() as s:  # as if the app died before saving that the event was written
        from app.models import CalendarEvent
        s.delete(s.get(CalendarEvent, bid))
    out = sync.push(D)
    assert out["updated"] == 1 and len(cal.live(CAL)) == 1


def test_errors_are_kept_and_retried(cal, ids):
    bid = _book()
    cal.fail_next = [CalendarError(500, "backend error")]
    assert sync.push(D)["failed"] == 1
    assert sync.status(D)["write_errors"][0]["booking_id"] == bid
    assert sync.push(D)["created"] == 1 and sync.status(D)["write_errors"] == []


def test_calendar_trouble_never_stops_a_booking(cal, ids):
    from app.agent.chat import ClinicChat
    from app.agent.checkpoint import open_checkpointer
    cal.fail_next = [CalendarError(503, "down")] * 5
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        r = bot.send(D, "9000088002", "I want teeth cleaning tomorrow evening")
    assert r["state"]["step"] == "choosing_slot"
    assert "reading the calendar" in sync.status(D)["last_error"]


def test_a_booking_in_chat_goes_on_the_calendar_straight_away(cal, ids):
    from app.agent.chat import ClinicChat
    from app.agent.checkpoint import open_checkpointer
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        for text in ["I want teeth cleaning tomorrow evening", "option 1", "Ravi Shinde", "yes"]:
            r = bot.send(D, "9000088003", text)
    assert r["state"]["booking_status"] == "confirmed"
    assert any("Ravi S." in e["summary"] for e in cal.live(CAL).values())


def test_other_clinics_are_left_alone(cal, ids):
    cal.add_busy(CAL, "Staff meeting", at(10), at(20))
    sync.pull(D)
    with session_scope() as s:
        assert s.scalars(select(Slot).where(Slot.clinic_id == "tvacha-skin", Slot.status == "blocked")).all() == []
    assert sync.pull("tvacha-skin") == {"skipped": "calendar not set up"}


def test_scheduler_and_dashboard(cal, ids, monkeypatch):
    from fastapi.testclient import TestClient
    from app.scheduler import run_once
    _book()
    out = run_once(ANCHOR)
    assert out["calendar"][D]["push"]["created"] == 1
    assert run_once(ANCHOR + timedelta(seconds=30))["calendar"] == {}  # not due yet
    monkeypatch.setenv("CHECKPOINT_URL", "memory")
    from app.api import app
    with TestClient(app) as c:
        d = c.get("/api/owner/dashboard", params={"clinic_id": D}).json()
        assert d["calendar"]["calendar_id"] == CAL and d["calendar"]["last_write"]
        assert D in c.post("/api/owner/calendar/sync").json()


def test_off_by_default(ids):
    assert sync.client() is None and sync.pull(D) == {"skipped": "calendar not set up"}
    assert sync.status(D) is None


def test_google_client_signs_in_and_calls_the_api():
    """The real client, with Google's endpoints replaced by a local stand-in."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    info = {"type": "service_account", "client_email": "clinic-agent@demo.iam.gserviceaccount.com",
            "private_key": pem, "private_key_id": "k1", "token_uri": "https://oauth2.googleapis.com/token"}
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.host == "oauth2.googleapis.com":
            assert b"jwt-bearer" in req.content and b"assertion=" in req.content
            return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer ya29.test"
        if req.method == "GET":
            return httpx.Response(200, json={"items": [{"id": "e1"}]})
        if req.method == "POST":
            return httpx.Response(409, json={"error": {"message": "exists"}})
        return httpx.Response(204)

    c = GoogleCalendarClient(info, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert c.list_events(CAL, at(0), at(23)) == [{"id": "e1"}]
    with pytest.raises(CalendarError) as e:
        c.insert(CAL, {"id": "clinicbooking1"})
    assert e.value.status == 409
    c.delete(CAL, "clinicbooking1")
    assert sum(1 for r in seen if r.url.host == "oauth2.googleapis.com") == 1  # the token is reused
    get = next(r for r in seen if r.method == "GET")
    assert "hasya-test%40group.calendar.google.com" in str(get.url) and "singleEvents=true" in str(get.url)


def test_calendar_and_patients_racing_for_one_slot(cal, ids):
    """Patients holding and the calendar blocking the same time at once: never both, never two holds."""
    import threading
    starts, svc = free_starts()
    doc, t = sorted(starts)[0]
    hh, mm = map(int, t.split(":"))
    cal.add_busy(CAL, "Dr Kulkarni away" if doc == ids["doc"]["kulkarni"] else "Clinic busy",
                 at(hh, mm), at(hh, mm) + timedelta(minutes=15))
    results, barrier = [], threading.Barrier(9)

    def patient(i):
        barrier.wait()
        results.append(core.hold_slot(D, f"+91900008{9000 + i}", svc["service_id"], doc,
                                      f"{TOMORROW.isoformat()}T{t}:00", patient_name=f"Racer {i}"))

    def calendar():
        barrier.wait()
        sync.pull(D)
    ts = [threading.Thread(target=patient, args=(i,)) for i in range(8)] + [threading.Thread(target=calendar)]
    [x.start() for x in ts]
    [x.join() for x in ts]
    held = [r for r in results if r.get("ok")]
    with session_scope() as s:
        slot = s.scalar(select(Slot).where(Slot.doctor_id == doc, Slot.start_at == at(hh, mm)))
        assert (slot.status, len(held)) in (("blocked", 0), ("held", 1))


def test_unlinking_opens_the_blocked_slots(cal, ids, monkeypatch):
    from app.scheduler import run_once
    cal.add_busy(CAL, "Staff meeting", at(10), at(12))
    sync.pull(D)
    monkeypatch.delenv("GCAL_CALENDARS")
    sync.set_client(None)
    run_once(ANCHOR)
    with session_scope() as s:
        assert s.scalars(select(Slot).where(Slot.status == "blocked")).all() == []
