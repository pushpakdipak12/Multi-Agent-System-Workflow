"""Phase 2: the LangGraph agent, its guards and its checkpointer, using the scripted model."""
import os
from datetime import timedelta

import pytest
from langchain_core.messages import HumanMessage

from app import clock
from app.agent.chat import ClinicChat
from app.agent.checkpoint import open_checkpointer
from app.agent.tools import AGENT_TOOLS, cancel_booking, confirm_booking, hold_slot
from app.booking import tools as core
from tests.conftest import ANCHOR

D = "hasya-dental"
PHONE = "9000031001"


def chat_turns(bot, turns, clinic=D, phone=PHONE):
    return [bot.send(clinic, phone, t) for t in turns]


def test_books_end_to_end(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        r = chat_turns(bot, ["I want teeth cleaning tomorrow evening", "6 pm", "Rahul Jadhav", "yes"])
    assert "Tue 29 Dec" in r[0]["reply"] and r[0]["state"]["step"] == "choosing_slot"
    assert r[2]["state"]["step"] == "awaiting_confirmation"
    assert r[3]["state"]["step"] == "booked" and r[3]["state"]["booking_status"] == "confirmed"
    got = core.get_patient_bookings(D, PHONE)["bookings"]
    assert got[0]["start_at"] == "2026-12-29T18:00:00" and got[0]["patient_name"] == "Rahul Jadhav"


def _cp_url(backend, tmp_path):
    return os.environ["CLINIC_TEST_PG_URL"] if backend == "postgres" else f"sqlite:///{tmp_path / 'cp.db'}"


def test_chat_resumes_after_restart(backend, ids, tmp_path):
    url = _cp_url(backend, tmp_path)
    with open_checkpointer(url) as cp:
        ClinicChat(cp).reset(D, PHONE)
        chat_turns(ClinicChat(cp), ["Book a filling on Wednesday morning", "11:00"])
    # New process, hours later: the saved state still knows the offered times and the chosen one.
    clock.set_now(ANCHOR + timedelta(hours=5))
    with open_checkpointer(url) as cp:
        bot = ClinicChat(cp)
        r = chat_turns(bot, ["Komal Pawar", "yes"])
        assert r[0]["tool_calls"][0]["name"] == "hold_slot"
        assert r[1]["state"]["booking_status"] == "confirmed"
        assert len(bot.history(D, PHONE)) > 8
        bot.reset(D, PHONE)
        assert bot.history(D, PHONE) == []


def test_conversations_are_separate_per_clinic_and_phone(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        bot.send(D, PHONE, "Book a check-up tomorrow morning")
        other = bot.send(D, "9000031002", "10:30")
        assert "offered_slots" not in other["state"]
        skin = bot.send("tvacha-skin", PHONE, "10:30")
        assert "offered_slots" not in skin["state"]


def test_hold_expiry_is_handled(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        chat_turns(bot, ["Filling on Thursday at 11 please", "Komal Pawar"])
        clock.set_now(ANCHOR + timedelta(minutes=6))
        r = bot.send(D, PHONE, "yes")
    names = [c["name"] for c in r["tool_calls"]]
    assert names == ["confirm_booking", "hold_slot", "confirm_booking"]
    assert r["state"]["booking_status"] == "confirmed"


def test_cancel_asks_first(ids):
    h = core.hold_slot(D, PHONE, ids["svc"][(D, "CONSULT")], ids["doc"]["kulkarni"], "2026-12-29T10:00:00",
                       patient_name="Setup")
    core.confirm_booking(D, h["booking_id"])
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        r1 = bot.send(D, PHONE, "please cancel my appointment")
        assert core.get_patient_bookings(D, PHONE)["bookings"][0]["status"] == "confirmed"
        assert "Shall I cancel" in r1["reply"]
        r2 = bot.send(D, PHONE, "yes")
    assert r2["state"]["step"] == "cancelled"
    assert core.get_patient_bookings(D, PHONE)["bookings"] == []


def test_medical_question_goes_to_staff(ids):
    with open_checkpointer("memory") as cp:
        r = ClinicChat(cp).send(D, PHONE, "Which painkiller should I take for tooth pain?")
    assert r["state"]["handoff"] is True and "medical advice" in r["reply"]


# ---- guards in the tools, whatever the model does ----

def _invoke(tool, args, state):
    out = tool.invoke({"type": "tool_call", "name": tool.name, "id": "t1", "args": {**args, "state": state}})
    return __import__("json").loads(out.update["messages"][0].content), out.update


def _state(**kw):
    return {"clinic_id": D, "phone": "+919000031001", "messages": [HumanMessage(content=kw.pop("said", "hi"))], **kw}


def test_model_cannot_hold_a_time_it_was_not_offered(ids):
    r, _ = _invoke(hold_slot, {"doctor_id": ids["doc"]["kulkarni"], "start_at": "2026-12-29T10:00:00",
                               "patient_name": "X"}, _state(service_code="CONSULT", offered_slots=[]))
    assert r["error"] == "not_offered"


def test_model_cannot_confirm_without_the_patients_yes(ids):
    h = core.hold_slot(D, PHONE, ids["svc"][(D, "CONSULT")], ids["doc"]["kulkarni"], "2026-12-29T10:00:00",
                       patient_name="X")
    st = _state(said="hmm, let me think", booking_id=h["booking_id"], step="awaiting_confirmation")
    r, _ = _invoke(confirm_booking, {"booking_id": h["booking_id"]}, st)
    assert r["error"] == "needs_patient_yes"
    r, upd = _invoke(confirm_booking, {"booking_id": h["booking_id"]}, {**st, "messages": [HumanMessage("haan")]})
    assert r["ok"] and upd["step"] == "booked"


def test_model_cannot_cancel_someone_elses_booking(ids):
    h = core.hold_slot(D, "9000039999", ids["svc"][(D, "CONSULT")], ids["doc"]["kulkarni"], "2026-12-29T10:00:00",
                       patient_name="Someone Else")
    core.confirm_booking(D, h["booking_id"])
    r, _ = _invoke(cancel_booking, {"booking_id": h["booking_id"]}, _state(said="yes", pending_cancel=h["booking_id"]))
    assert r["error"] == "not_found"
    assert core.confirm_booking(D, h["booking_id"])["status"] == "confirmed"


def test_tools_never_take_clinic_or_phone_from_the_model():
    for t in AGENT_TOOLS:
        props = t.tool_call_schema.model_json_schema().get("properties", {})
        assert not {"clinic_id", "phone", "state", "tool_call_id"} & set(props), t.name


def test_eval_runs_on_a_few_chats():
    from scripts.eval_agent import run
    res = run({"en-001", "en-005", "en-010", "mr-001"}, show=False)
    assert res["chats"] == 4 and res["overall_pass"] == 1.0


def test_chat_page_and_api(ids, monkeypatch):
    monkeypatch.setenv("CHECKPOINT_URL", "memory")
    from fastapi.testclient import TestClient
    from app.api import app
    with TestClient(app) as c:
        assert "Clinic booking agent" in c.get("/chat").text
        info = c.get("/api/clinics").json()
        assert {x["id"] for x in info["clinics"]} == {"hasya-dental", "tvacha-skin"}
        r = c.post("/api/chat", json={"clinic_id": D, "phone": PHONE, "message": "Book a check-up tomorrow morning"}).json()
        assert r["state"]["step"] == "choosing_slot" and r["tool_calls"]
        assert c.post("/api/chat", json={"clinic_id": D, "phone": "123", "message": "hi"}).status_code == 400
        assert c.post("/api/chat/reset", json={"clinic_id": D, "phone": PHONE}).json()["ok"]


def test_option_number_is_the_time_the_patient_saw(ids):
    """Regression (found in phase 7's demo): the list showed 6 spread-out times, but 'option 2'
    picked the second of all 24 free times, a different slot."""
    from app.agent.chat import ClinicChat
    from app.agent.checkpoint import open_checkpointer
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        r1 = bot.send("hasya-dental", "9000077101", "Kal shaam ko daant saaf karwana hai")
        second = next(l for l in r1["reply"].splitlines() if l.strip().startswith("2."))
        r2 = bot.send("hasya-dental", "9000077101", "option 2")
    when = second.split(".", 1)[1].split(" with ")[0].strip()
    assert when in r2["reply"], (second, r2["reply"])
