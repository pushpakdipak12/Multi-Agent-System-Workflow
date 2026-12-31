"""Phase 7: the owner dashboard, attendance, and what production mode locks down."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock, reminders
from app.booking import tools as core
from tests.conftest import ANCHOR

D = "hasya-dental"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CHECKPOINT_URL", "memory")
    monkeypatch.delenv("OWNER_TOKEN", raising=False)
    monkeypatch.delenv("APP_MODE", raising=False)
    from app.api import app
    with TestClient(app) as c:
        yield c


def test_dashboard_with_history(seeded_with_history, client):
    d = client.get("/api/owner/dashboard", params={"clinic_id": D}).json()
    assert d["clinic"]["id"] == D and d["day"] == ANCHOR.date().isoformat()
    assert d["bookings"], "the demo history has appointments today"
    assert all(b["phone"].startswith("+91******") for b in d["bookings"])
    assert d["no_show_rate_30d"] is not None and 0 <= d["no_show_rate_30d"] < 0.5
    assert d["accuracy"] is None or "chat_sets" in d["accuracy"]
    past = client.get("/api/owner/dashboard", params={"clinic_id": D, "day": (ANCHOR - timedelta(days=3)).date().isoformat()}).json()
    assert any(b["status"] in ("completed", "no_show") for b in past["bookings"])


def test_mark_attendance_only_after_the_visit(ids, client):
    clock.set_now(ANCHOR)
    svc = core.list_services(D)["services"][0]
    slot = core.find_free_slots(D, svc["service_id"], ANCHOR.date().isoformat())["slots"][0]
    h = core.hold_slot(D, "+919000090001", svc["service_id"], slot["doctor_id"], slot["start_at"], patient_name="Neha More")
    bid = core.confirm_booking(D, h["booking_id"])["booking_id"]
    r = client.post(f"/api/owner/bookings/{bid}/attendance", json={"clinic_id": D, "status": "no_show"})
    assert r.status_code == 409  # it hasn't happened yet
    clock.set_now(ANCHOR + timedelta(hours=12))
    r = client.post(f"/api/owner/bookings/{bid}/attendance", json={"clinic_id": D, "status": "no_show"})
    assert r.status_code == 200 and r.json()["status"] == "no_show"
    assert client.post(f"/api/owner/bookings/{bid}/attendance", json={"clinic_id": D, "status": "maybe"}).status_code == 422
    clock.set_now(ANCHOR)


def test_urgent_handoffs_come_first(ids, client):
    client.post("/api/chat", json={"clinic_id": D, "phone": "9000090002", "message": "I want to talk to a real person"})
    client.post("/api/chat", json={"clinic_id": D, "phone": "9000090003", "message": "my kid knocked out a tooth just now!!"})
    hs = client.get("/api/owner/dashboard", params={"clinic_id": D}).json()["open_handoffs"]
    assert [h["kind"] for h in hs][:2] == ["urgent", "person"]
    assert all("9000090003" not in h["phone"] for h in hs)


def test_chats_and_reminders_show(ids, client):
    reminders.note_chat(D, "+919000090004", ANCHOR - timedelta(hours=1))
    d = client.get("/api/owner/dashboard", params={"clinic_id": D}).json()
    assert d["chats_24h"] and d["chats_24h"][0]["phone"] == "+91******0004"
    out = client.post("/api/owner/scheduler/run").json()
    assert "reminders_planned" in out and "holds_released" in out


def test_web_chat_shows_on_the_dashboard(ids, client):
    client.post("/api/chat", json={"clinic_id": D, "phone": "9000090006", "message": "hello"})
    d = client.get("/api/owner/dashboard", params={"clinic_id": D}).json()
    assert any(c["phone"] == "+91******0006" for c in d["chats_24h"])


def test_reminder_call_list(ids, client):
    from tests.test_reminders import _book, _start
    bid = _book(ids)
    reminders.plan_reminders(ANCHOR)
    clock.set_now(_start(bid) - timedelta(hours=23))
    d = client.get("/api/owner/dashboard", params={"clinic_id": D}).json()
    due = d["reminders_due"]
    assert [r["booking_id"] for r in due] == [bid] and due[0]["phone"] == "+919000050001"
    rid = due[0]["reminder_id"]
    r = client.post(f"/api/owner/reminders/{rid}", json={"clinic_id": D, "result": "reminded"})
    assert r.status_code == 200 and r.json()["status"] == "sent"
    assert client.post(f"/api/owner/reminders/{rid}", json={"clinic_id": D, "result": "reminded"}).status_code == 409
    assert client.post(f"/api/owner/reminders/{rid}", json={"clinic_id": D, "result": "maybe"}).status_code == 422
    assert client.get("/api/owner/dashboard", params={"clinic_id": D}).json()["reminders_due"] == []
    clock.set_now(ANCHOR)


def test_staff_reply_reaches_the_web_chat(ids, client):
    phone = "9000090007"
    client.post("/api/chat", json={"clinic_id": D, "phone": phone, "message": "I want to talk to a real person"})
    before = client.get("/api/chat/messages", params={"clinic_id": D, "phone": phone}).json()
    assert before["paused"] and before["messages"][0] == {"from": "patient", "text": "I want to talk to a real person"}
    hid = client.get("/api/owner/handoffs", params={"clinic_id": D}).json()["handoffs"][0]["handoff_id"]
    assert client.post(f"/api/owner/handoffs/{hid}/reply", json={"text": "Hi, this is Priya at the desk."}).status_code == 200
    after = client.get("/api/chat/messages", params={"clinic_id": D, "phone": phone, "after": before["total"]}).json()
    assert {"from": "staff", "text": "Clinic team: Hi, this is Priya at the desk."} in after["messages"]
    assert not after["paused"]
    assert client.get("/api/chat/messages", params={"clinic_id": D, "phone": "123"}).status_code == 400


def test_owner_token(ids, client, monkeypatch):
    monkeypatch.setenv("OWNER_TOKEN", "s3cret")
    assert client.get("/api/owner/dashboard", params={"clinic_id": D}).status_code == 401
    ok = client.get("/api/owner/dashboard", params={"clinic_id": D}, headers={"X-Owner-Token": "s3cret"})
    assert ok.status_code == 200
    assert client.get("/owner").status_code == 200  # the page itself holds no data


def test_production_locks_down(ids, client, monkeypatch):
    monkeypatch.setenv("APP_MODE", "production")
    assert client.get("/api/owner/dashboard", params={"clinic_id": D}).status_code == 503  # no OWNER_TOKEN set
    monkeypatch.setenv("OWNER_TOKEN", "s3cret")
    assert client.get("/chat").status_code == 404
    assert client.post("/api/chat", json={"clinic_id": D, "phone": "9000090005", "message": "hi"}).status_code == 404
    assert client.get(f"/clinics/{D}/services").status_code == 401
    assert client.get(f"/clinics/{D}/services", headers={"X-Owner-Token": "s3cret"}).status_code == 200
    assert client.get("/api/chat/messages", params={"clinic_id": D, "phone": "9000090005"}).status_code == 404
    assert client.get("/health").status_code == 200
    assert client.get("/webhook/whatsapp").status_code == 404  # the WhatsApp webhook is gone


def test_latest_eval_prefers_a_real_model(tmp_path, monkeypatch):
    import json
    from app import owner
    runs = tmp_path / "data/eval_runs"
    runs.mkdir(parents=True)
    base = {"run_at": "2026-12-28T10:00:00", "chat_sets": {"heldout_v4": {"status": "held out", "chats": 16}},
            "safety_sets": {}}
    (runs / "report_scripted_20261228_100000.json").write_text(json.dumps({**base, "model": "scripted", "provider": "scripted"}), encoding="utf-8")
    (runs / "report_groq_20261228_090000.json").write_text(json.dumps({**base, "model": "groq x", "provider": "groq"}), encoding="utf-8")
    monkeypatch.setattr(owner, "ROOT", tmp_path)
    assert owner.latest_eval()["provider"] == "groq"
