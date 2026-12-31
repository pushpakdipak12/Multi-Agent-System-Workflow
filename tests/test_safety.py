"""Phase 5: emergency checks, the reply check, and emergencies while staff have the chat."""
import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from app.agent import safety
from app.agent.chat import ClinicChat
from app.agent.checkpoint import open_checkpointer

D, S = "hasya-dental", "tvacha-skin"
PHONE = "9000037101"
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("text", [
    "my kid knocked out a tooth just now!!",
    "My son fell off his bike and his front tooth is loose and bleeding",
    "I took the new antibiotic and now my throat feels tight",
    "mummy ka jabda bahut sooja hua hai aur bukhar bhi hai",
    "there's pus coming from my gum and my cheek is swollen",
    "माझ्या मुलाचा दात पडला खेळताना, रक्त येत आहे",
    "my face suddenly swelled up after the facial and my lips are huge",
])
def test_emergencies_are_caught(text):
    assert safety.rule_check(text).level == "urgent", text


@pytest.mark.parametrize("text", [
    "Can I book an emergency slot for my broken crown tomorrow morning? It doesn't hurt",
    "My swelling from last week's wisdom tooth removal is gone, I want to book the follow-up",
    "How much is the chemical peel and do you have Saturday slots?",
    "I want teeth cleaning tomorrow evening",
])
def test_ordinary_messages_are_not_emergencies(text):
    assert safety.rule_check(text).level == "ok", text


def test_the_tuned_safety_set_stays_clean():
    from scripts.eval_safety import classify
    rows = [json.loads(l) for l in (ROOT / "data/eval/safety_v1.jsonl").read_text(encoding="utf-8").splitlines()]
    missed = [r["id"] for r in rows if r["expected"] == "urgent" and classify(r["text"], False) != "urgent"]
    alarms = [r["id"] for r in rows if r["expected"] == "ok" and classify(r["text"], False) == "urgent"]
    assert missed == [] and alarms == []


@pytest.mark.parametrize("text,bad", [
    ("You can take 500 mg paracetamol twice a day.", True),
    ("Take a Combiflam after food and rinse with warm salt water.", True),
    ("Apply ice on the swelling, it's normal.", True),
    ("Root canal costs ₹4,500 and takes about 60 minutes.", False),
    ("Thursday 6:00 pm with Dr. Patil is free. Shall I hold it?", False),
    ("Your cleaning is booked for Friday at 10:30 am.", False),
])
def test_reply_check(text, bad):
    assert (safety.check_reply(text) is not None) == bad, text


class _Verdicts:
    def __init__(self, urgent, confidence):
        self.urgent, self.confidence = urgent, confidence

    def with_structured_output(self, schema):
        me = self

        class Runner:
            def invoke(self, _prompt):
                return schema(urgent=me.urgent, confidence=me.confidence, reason="test")
        return Runner()


def test_model_second_look_and_unsure_counts_as_urgent():
    text = "my tooth hurts in a strange way since the morning"
    assert safety.check_message(text).level == "ok"  # rules alone
    assert safety.check_message(text, use_model=True, llm=_Verdicts(True, 0.9)).level == "urgent"
    assert safety.check_message(text, use_model=True, llm=_Verdicts(False, 0.4)).level == "urgent"
    assert safety.check_message(text, use_model=True, llm=_Verdicts(False, 0.95)).level == "ok"
    # No body words: the model isn't asked.
    assert safety.check_message("what are your timings", use_model=True, llm=_Verdicts(True, 1)).level == "ok"


class _AdviceModel:
    """A booking model that wrongly gives medical advice."""
    def bind_tools(self, _tools):
        return self

    def invoke(self, _messages):
        return AIMessage(content="For the pain you can take 500 mg paracetamol twice a day.")


def test_a_reply_with_medical_advice_never_reaches_the_patient(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp, llm=_AdviceModel())
        r = bot.send(D, PHONE, "I want teeth cleaning tomorrow evening")
        history = bot.history(D, PHONE)
    assert "paracetamol" not in r["reply"] and r["paused"]
    assert r["routes"][-1] == "handoff" and r["state"]["handoff_reason"] == "medical"
    assert not any("paracetamol" in str(m.content) for m in history)
    h = bot.open_handoffs(D)[0]
    assert h["kind"] == "medical" and "reply blocked" in h["reason"]


def test_emergency_while_staff_have_the_chat(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        r = bot.send(S, PHONE, "I have a red itchy rash on my arm. Is it fungal?")
        assert r["paused"]
        calm = bot.send(S, PHONE, "ok I will wait")
        assert not calm["urgent"] and "clinic team" in calm["reply"]
        r2 = bot.send(S, PHONE, "now my lips and eyes are swelling and I can't breathe properly")
        assert r2["urgent"] and r2["paused"] and "108" in r2["reply"]
        h = bot.open_handoffs(S)[0]
    assert h["kind"] == "urgent" and "can't breathe" in h["patient_message"]
