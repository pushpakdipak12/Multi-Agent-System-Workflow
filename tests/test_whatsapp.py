"""Phase 4 (Twilio): the WhatsApp webhook, end to end with simulated Twilio posts and a recording sender."""
import json

import pytest
from fastapi.testclient import TestClient

from app.booking import tools as core
from app.whatsapp import config
from app.whatsapp import fake_payloads as wa
from app.whatsapp.parse import parse_form
from app.whatsapp.render import as_text, render, to_twilio
from app.whatsapp.sender import RecordingSender
from app.whatsapp.signature import sign, valid_signature

DENTAL, SKIN = "+14155238886", "+14155550101"   # the sandbox number and a made-up second one
PATIENT = "+919000040001"
OWNER = "+919000099999"
BUTTONS_SID = "HX" + "1" * 32


@pytest.fixture
def client(ids, monkeypatch):
    monkeypatch.setenv("CHECKPOINT_URL", "memory")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", wa.TOKEN)
    monkeypatch.setenv("TWILIO_WHATSAPP_NUMBERS", f"{DENTAL}=hasya-dental,{SKIN}=tvacha-skin")
    monkeypatch.setenv("WA_OWNER_NUMBERS", f"hasya-dental:{OWNER}")
    monkeypatch.setenv("TWILIO_MIN_SEND_GAP", "0")
    from app.api import app
    sender = RecordingSender()
    app.state.wa_sender = sender
    with TestClient(app) as c:
        c.sender = sender
        yield c
    app.state.wa_sender = None


def body(p: dict) -> str:
    """What the patient reads, for text and for a content template."""
    return p["Body"] if "Body" in p else json.loads(p["ContentVariables"]).get("1", "")


def last_to(c, who) -> dict:
    return c.sender.to(who)[-1]


def test_signature_is_required(client):
    f = wa.text(DENTAL, PATIENT, "hi")
    assert wa.post(client, f, token=None).status_code == 403
    assert wa.post(client, wa.text(DENTAL, PATIENT, "hi"), token="wrong-token").status_code == 403
    tampered = wa.text(DENTAL, PATIENT, "hi")
    sig = sign(wa.TOKEN, wa.URL, tampered)
    tampered["Body"] = "cancel everything"
    assert client.post("/webhook/whatsapp", data=tampered, headers={"X-Twilio-Signature": sig}).status_code == 403
    assert client.sender.sent == []
    r = wa.post(client, f)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/xml") and "<Response>" in r.text
    assert len(client.sender.sent) == 1


def test_signature_through_a_tunnel(client, monkeypatch):
    """Twilio signs the public https URL; behind ngrok or cloudflared the app sees localhost."""
    public = "https://abc123.ngrok-free.app/webhook/whatsapp"
    f = wa.text(DENTAL, PATIENT, "hi")
    headers = {"host": "abc123.ngrok-free.app", "x-forwarded-proto": "https"}
    assert wa.post(client, f, url=public, headers=headers).status_code == 200
    f2 = wa.text(DENTAL, PATIENT, "hi again")
    assert wa.post(client, f2, url="https://other.trycloudflare.com/webhook/whatsapp").status_code == 403
    monkeypatch.setenv("TWILIO_PUBLIC_URL", "https://other.trycloudflare.com/")
    f3 = wa.text(DENTAL, PATIENT, "hi again")
    assert wa.post(client, f3, url="https://other.trycloudflare.com/webhook/whatsapp").status_code == 200


def test_signature_helper_and_twilio_library_agree():
    params = {"CallSid": "CA1234567890ABCDE", "Caller": "+12349013030", "Digits": "1234",
              "From": "+12349013030", "To": "+18005551212"}
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    s = sign("12345", url, params)
    assert valid_signature("12345", [url], params, s)
    assert valid_signature("12345", ["https://mycompany.com:443/myapp.php?foo=1&bar=2"], params, s)  # port variant
    assert not valid_signature("12345", [url], {**params, "Digits": "1235"}, s)
    assert not valid_signature("12345", [url], params, None) and not valid_signature(None, [url], params, s)
    twilio = pytest.importorskip("twilio.request_validator")
    assert twilio.RequestValidator("12345").compute_signature(url, params) == s
    assert twilio.RequestValidator("12345").validate(url, params, s)


def test_unsigned_only_when_allowed_and_never_in_production(client, monkeypatch):
    monkeypatch.delenv("TWILIO_AUTH_TOKEN")
    assert wa.post(client, wa.text(DENTAL, PATIENT, "hi"), token=None).status_code == 403
    monkeypatch.setenv("WA_ALLOW_UNSIGNED", "1")
    assert wa.post(client, wa.text(DENTAL, PATIENT, "hi"), token=None).status_code == 200
    monkeypatch.setenv("APP_MODE", "production")
    monkeypatch.setenv("OWNER_TOKEN", "x")
    assert wa.post(client, wa.text(DENTAL, PATIENT, "hi"), token=None).status_code == 403


def test_get_shows_the_url_is_reachable(client):
    r = client.get("/webhook/whatsapp")
    assert r.status_code == 200 and "When a message comes in" in r.json()["detail"]


def test_booking_with_numbered_text(client):
    wa.post(client, wa.text(DENTAL, PATIENT, "I want teeth cleaning tomorrow evening"))
    times = last_to(client, PATIENT)
    assert times["From"] == "whatsapp:" + DENTAL and times["To"] == "whatsapp:" + PATIENT
    assert "\n1. " in times["Body"] and "\n2. " in times["Body"]
    second = next(l for l in times["Body"].splitlines() if l.startswith("2. "))[3:]
    wa.post(client, wa.text(DENTAL, PATIENT, "2"))
    assert "name" in last_to(client, PATIENT)["Body"]
    wa.post(client, wa.text(DENTAL, PATIENT, "Rahul Jadhav"))
    ask = last_to(client, PATIENT)["Body"]
    assert "1. Confirm\n2. Other times\nReply with the number." in ask
    wa.post(client, wa.text(DENTAL, PATIENT, "1"))
    assert "Booked!" in last_to(client, PATIENT)["Body"]
    got = core.get_patient_bookings("hasya-dental", PATIENT)["bookings"]
    assert got[0]["status"] == "confirmed" and second.startswith(got[0]["when"])


def test_quick_reply_buttons_when_a_content_template_is_set(client, monkeypatch):
    monkeypatch.setenv("TWILIO_BUTTONS_CONTENT_SID", BUTTONS_SID)
    wa.post(client, wa.text(DENTAL, PATIENT, "I want teeth cleaning tomorrow evening"))
    wa.post(client, wa.text(DENTAL, PATIENT, "1"))
    wa.post(client, wa.text(DENTAL, PATIENT, "Rahul Jadhav"))
    ask = last_to(client, PATIENT)
    assert ask["ContentSid"] == BUTTONS_SID and "Body" not in ask
    v = json.loads(ask["ContentVariables"])
    assert "confirm" in v["1"].lower() and (v["2"], v["3"], v["4"], v["5"]) == ("Confirm", "Other times", "confirm", "other_times")
    wa.post(client, wa.button(DENTAL, PATIENT, "confirm", "Confirm"))
    assert "Booked!" in last_to(client, PATIENT)["Body"]


def test_refused_template_falls_back_to_numbered_text(client, monkeypatch):
    monkeypatch.setenv("TWILIO_BUTTONS_CONTENT_SID", BUTTONS_SID)
    client.sender.reject_content = True
    wa.post(client, wa.text(DENTAL, PATIENT, "I want teeth cleaning tomorrow evening"))
    wa.post(client, wa.text(DENTAL, PATIENT, "1"))
    wa.post(client, wa.text(DENTAL, PATIENT, "Rahul Jadhav"))
    assert "1. Confirm\n2. Other times" in last_to(client, PATIENT)["Body"]
    wa.post(client, wa.text(DENTAL, PATIENT, "confirm"))  # the button's words count as a tap too
    assert "Booked!" in last_to(client, PATIENT)["Body"]


def test_each_clinic_number_is_its_own_chat(client):
    wa.post(client, wa.text(DENTAL, PATIENT, "Book a check-up tomorrow morning"))
    wa.post(client, wa.text(SKIN, PATIENT, "option 1"))
    skin_reply = [p for p in client.sender.sent if p["From"] == "whatsapp:" + SKIN][-1]
    assert "Body" in skin_reply  # nothing was offered at the skin clinic, so "option 1" means nothing there
    assert core.get_patient_bookings("tvacha-skin", PATIENT)["bookings"] == []


def test_default_clinic_for_any_other_number(client, monkeypatch):
    other = "+14155559999"
    wa.post(client, wa.text(other, PATIENT, "hi"))
    assert client.sender.sent == []  # unknown number, no default: ignored
    monkeypatch.setenv("TWILIO_DEFAULT_CLINIC", "tvacha-skin")
    wa.post(client, wa.text(other, PATIENT, "what are your timings?"))
    out = last_to(client, PATIENT)
    assert out["From"] == "whatsapp:" + other  # answered from the number they wrote to


def test_duplicate_deliveries_are_handled_once(client):
    wa.post(client, wa.text(DENTAL, PATIENT, "hello", sid="SM" + "5" * 32))
    wa.post(client, wa.text(DENTAL, PATIENT, "hello", sid="SM" + "5" * 32))
    assert len(client.sender.sent) == 1


def test_non_whatsapp_posts_and_media(client):
    sms = wa.text(DENTAL, PATIENT, "hi")
    sms["From"] = PATIENT  # a plain SMS, not whatsapp:
    assert wa.post(client, sms).status_code == 200 and client.sender.sent == []
    wa.post(client, wa.image(DENTAL, PATIENT))
    assert "text messages" in last_to(client, PATIENT)["Body"]


def test_cancel_with_numbered_buttons_and_keep_it(client):
    h = core.hold_slot("hasya-dental", PATIENT, _svc("CONSULT"), _doc("kulkarni"), "2026-12-29T10:00:00",
                       patient_name="Setup")
    core.confirm_booking("hasya-dental", h["booking_id"])
    wa.post(client, wa.text(DENTAL, PATIENT, "please cancel my appointment"))
    assert "1. Yes, cancel\n2. Keep it" in last_to(client, PATIENT)["Body"]
    wa.post(client, wa.text(DENTAL, PATIENT, "2"))
    assert "kept your appointment" in last_to(client, PATIENT)["Body"]
    assert core.get_patient_bookings("hasya-dental", PATIENT)["bookings"][0]["status"] == "confirmed"
    wa.post(client, wa.text(DENTAL, PATIENT, "cancel it"))
    wa.post(client, wa.text(DENTAL, PATIENT, "Yes, cancel"))
    assert "Cancelled" in last_to(client, PATIENT)["Body"]
    assert core.get_patient_bookings("hasya-dental", PATIENT)["bookings"] == []


def test_a_stale_number_is_not_a_tap(client):
    """'2' only picks a button in the very next message; later it goes to the agent as typed."""
    from app.whatsapp.outbox import remember_choices, take_choice
    remember_choices("hasya-dental", PATIENT, [("confirm", "Confirm"), ("other_times", "Other times")])
    assert take_choice("hasya-dental", PATIENT, "२") == "other_times"  # Devanagari digits too
    assert take_choice("hasya-dental", PATIENT, "2") is None
    remember_choices("hasya-dental", PATIENT, [("confirm", "Confirm"), ("other_times", "Other times")])
    assert take_choice("hasya-dental", PATIENT, "tomorrow please") is None
    assert take_choice("hasya-dental", PATIENT, "1") is None


def test_handoff_alerts_owner_and_owner_replies_on_whatsapp(client):
    wa.post(client, wa.text(DENTAL, OWNER, "handoffs"))  # the owner wrote today, so free text can reach them
    wa.post(client, wa.text(DENTAL, PATIENT, "Which painkiller should I take for tooth pain?"))
    assert "medical advice" in last_to(client, PATIENT)["Body"]
    alert = last_to(client, OWNER)["Body"]
    assert alert.startswith("Handoff #") and "+91******0001" in alert and "painkiller" in alert
    hid = alert.split("#")[1].split()[0]
    wa.post(client, wa.text(DENTAL, PATIENT, "hello?"))
    assert "clinic team" in last_to(client, PATIENT)["Body"]
    wa.post(client, wa.text(DENTAL, OWNER, f"#{hid} Please come in today at 5 pm, we'll see you."))
    assert last_to(client, PATIENT)["Body"] == "Clinic team: Please come in today at 5 pm, we'll see you."
    assert "Sent to the patient" in last_to(client, OWNER)["Body"]
    wa.post(client, wa.text(DENTAL, PATIENT, "Book a check-up tomorrow morning"))
    assert "\n1. " in last_to(client, PATIENT)["Body"]  # the agent is back and offering times


def test_staff_reply_from_the_api_also_goes_out_on_whatsapp(client):
    wa.post(client, wa.text(DENTAL, PATIENT, "I want to talk to a real person"))
    hid = client.get("/api/owner/handoffs").json()["handoffs"][0]["handoff_id"]
    client.post(f"/api/owner/handoffs/{hid}/reply", json={"text": "Hi, Dr. Kulkarni here."})
    p = last_to(client, PATIENT)
    assert p["Body"] == "Clinic team: Hi, Dr. Kulkarni here." and p["From"] == "whatsapp:" + DENTAL


def test_errors_get_a_polite_reply(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("database down")
    monkeypatch.setattr(client.app.state.chat, "send", boom)
    wa.post(client, wa.text(DENTAL, PATIENT, "hi"))
    assert "something went wrong" in last_to(client, PATIENT)["Body"]


def test_parse_and_render_units(monkeypatch):
    m = parse_form(wa.button(DENTAL, PATIENT, "remind_confirm:7", "Confirm"))
    assert (m.kind, m.reply_id, m.text, m.to_number, m.sender) == ("button", "remind_confirm:7", "Confirm", DENTAL, PATIENT)
    assert parse_form({"MessageSid": "SM1", "From": PATIENT, "To": DENTAL, "Body": "hi"}) is None  # SMS
    assert parse_form(wa.image(DENTAL, PATIENT)).kind == "unsupported"
    btn = render(PATIENT, {"reply": "Shall I confirm it?", "state": {"step": "awaiting_confirmation"}})[0]
    assert as_text(btn)["body"].endswith("1. Confirm\n2. Other times\nReply with the number.")
    p = to_twilio(btn, DENTAL)
    assert p == {"From": "whatsapp:" + DENTAL, "To": "whatsapp:" + PATIENT, "Body": as_text(btn)["body"]}
    assert len(to_twilio({"type": "text", "to": PATIENT, "body": "x" * 3000}, DENTAL)["Body"]) == 1600
    assert config.bare_number("whatsapp:+1 (415) 523-8886") == DENTAL
    monkeypatch.delenv("TWILIO_MIN_SEND_GAP", raising=False)
    assert config.min_send_gap("whatsapp:" + DENTAL) > 3 and config.min_send_gap("whatsapp:+919800000001") == 0


def test_send_login_and_dry_run(monkeypatch):
    for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_API_KEY_SID", "TWILIO_API_KEY_SECRET", "WA_DRY_RUN"):
        monkeypatch.delenv(k, raising=False)
    assert config.dry_run()
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tok")
    assert config.send_login() == ("AC1", "tok") and not config.dry_run()
    monkeypatch.setenv("TWILIO_API_KEY_SID", "SK1")
    monkeypatch.setenv("TWILIO_API_KEY_SECRET", "sec")
    assert config.send_login() == ("SK1", "sec")
    monkeypatch.setenv("WA_DRY_RUN", "1")
    assert config.dry_run()


def _svc(code):
    from sqlalchemy import select
    from app.db import session_scope
    from app.models import Service
    with session_scope() as s:
        return s.scalar(select(Service.id).where(Service.clinic_id == "hasya-dental", Service.code == code))


def _doc(name):
    from sqlalchemy import select
    from app.db import session_scope
    from app.models import Doctor
    with session_scope() as s:
        return next(d.id for d in s.scalars(select(Doctor)) if name in d.name.lower())


def test_owner_alert_outside_24_hours_needs_the_template(client, monkeypatch):
    wa.post(client, wa.text(DENTAL, PATIENT, "I want to talk to a real person"))
    assert client.sender.to(OWNER) == []  # no window, no template: not sent
    monkeypatch.setenv("TWILIO_OWNER_ALERT_CONTENT_SID", "HX" + "2" * 32)
    wa.post(client, wa.text(DENTAL, "+919000040002", "I want to talk to a real person"))
    alert = last_to(client, OWNER)
    v = json.loads(alert["ContentVariables"])
    assert alert["ContentSid"] == "HX" + "2" * 32 and v["1"] == v["3"] and v["2"] == "person"


def test_emergency_while_waiting_alerts_the_owner_again(client):
    wa.post(client, wa.text(DENTAL, OWNER, "handoffs"))
    wa.post(client, wa.text(DENTAL, PATIENT, "Which painkiller should I take for tooth pain?"))
    first = len(client.sender.to(OWNER))
    wa.post(client, wa.text(DENTAL, PATIENT, "my face is swelling fast and I can't swallow"))
    assert "108" in last_to(client, PATIENT)["Body"]
    owner_msgs = client.sender.to(OWNER)
    assert len(owner_msgs) == first + 1 and owner_msgs[-1]["Body"].startswith("URGENT ")


def test_lost_request_is_reopened_and_the_owner_is_told(client):
    """After the demo data is reloaded the chat is still waiting, so staff get a new request and an alert."""
    from sqlalchemy import delete
    from app import db
    from app.models import Handoff
    wa.post(client, wa.text(DENTAL, OWNER, "handoffs"))
    wa.post(client, wa.text(DENTAL, PATIENT, "Which painkiller should I take for tooth pain?"))
    with db.session_scope() as s:
        s.execute(delete(Handoff))
    wa.post(client, wa.text(DENTAL, PATIENT, "hello?"))
    assert "clinic team" in last_to(client, PATIENT)["Body"]
    alert = last_to(client, OWNER)["Body"]
    assert alert.startswith("Handoff #") and "hello?" in alert
    hid = alert.split("#")[1].split()[0]
    [h] = client.get("/api/owner/handoffs").json()["handoffs"]
    assert str(h["handoff_id"]) == hid and "painkiller" in h["patient_message"]
    wa.post(client, wa.text(DENTAL, OWNER, f"#{hid} Please call us on the clinic number."))
    assert last_to(client, PATIENT)["Body"] == "Clinic team: Please call us on the clinic number."


def _booking_tomorrow():
    from datetime import timedelta
    from app import clock
    from tests.conftest import ANCHOR
    clock.set_now(ANCHOR)
    svc = core.list_services("hasya-dental")["services"][0]
    slot = core.find_free_slots("hasya-dental", svc["service_id"], (ANCHOR + timedelta(days=1)).date().isoformat())["slots"][0]
    h = core.hold_slot("hasya-dental", PATIENT, svc["service_id"], slot["doctor_id"], slot["start_at"],
                       patient_name="Asha Patil")
    return core.confirm_booking("hasya-dental", h["booking_id"])["booking_id"]


def test_reminder_buttons_tapped(client):
    bid = _booking_tomorrow()
    wa.post(client, wa.button(DENTAL, PATIENT, f"remind_confirm:{bid}", "Confirm"))
    assert last_to(client, PATIENT)["Body"].startswith("Thank you!")
    wa.post(client, wa.button(DENTAL, PATIENT, "remind_confirm", "Confirm"))  # template button with no id
    assert last_to(client, PATIENT)["Body"].startswith("Thank you!")
    wa.post(client, wa.button(DENTAL, PATIENT, f"remind_cancel:{bid}", "Cancel"))
    assert "cancel" in last_to(client, PATIENT)["Body"].lower()
    assert core.get_patient_bookings("hasya-dental", PATIENT)["bookings"]  # not cancelled until they say yes


def test_reminder_answered_by_typing_its_number(client):
    """The scheduler sends the reminder as numbered text; the patient's '1' confirms it."""
    from datetime import timedelta
    from app import reminders
    from app.db import session_scope
    from app.models import Booking
    bid = _booking_tomorrow()
    with session_scope() as s:
        start = s.get(Booking, bid).start_at
    at24 = start - timedelta(hours=24) + timedelta(minutes=1)
    reminders.note_inbound("hasya-dental", PATIENT, at24 - timedelta(hours=1))
    reminders.plan_reminders(at24 - timedelta(hours=1))
    from app import clock
    clock.set_now(at24)
    assert reminders.send_due_reminders(client.sender, at24)["sent"] == 1
    sent = last_to(client, PATIENT)["Body"]
    assert sent.startswith("Reminder: Asha") and "1. Confirm\n2. Cancel" in sent
    wa.post(client, wa.text(DENTAL, PATIENT, "1"))
    assert last_to(client, PATIENT)["Body"].startswith("Thank you!")
