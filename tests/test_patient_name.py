"""After the assistant asks for the patient's name, the next message is the name.
Pushpak's /chat test: "Rahul goa" got "Sorry, I didn't follow..." again and again."""
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import select

from app import db
from app.agent import router
from app.agent.chat import ClinicChat
from app.agent.checkpoint import open_checkpointer
from app.agent.nlp import extract_name, tidy_name
from app.models import Patient

D = "hasya-dental"
PHONE = "9000035001"
ASK = "Wed 30 Dec, 5:00 PM with Dr. Aarti Kulkarni is free. May I have the patient's full name?"


def _chat(bot, *texts):
    return [bot.send(D, PHONE, t) for t in texts]


def _saved_name():
    with db.session_scope() as s:
        return s.scalar(select(Patient.name).where(Patient.phone.like(f"%{PHONE}")))


def test_the_chat_from_the_screenshot_books(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        slots, pick, name, yes = _chat(bot, "Book teeth cleaning tomorrow evening", "5pm", "Rahul goa", "yes")
    assert "full name" in pick["reply"]
    assert name["routes"] == ["booking"] and [c["name"] for c in name["tool_calls"]] == ["hold_slot"]
    assert name["tool_calls"][0]["args"]["patient_name"] == "Rahul goa"
    assert "I've held " in name["reply"] and "5:00 PM" in name["reply"]   # tomorrow at 5 PM
    assert yes["tool_calls"][0]["name"] == "confirm_booking" and "Booked!" in yes["reply"]
    assert _saved_name() == "Rahul Goa"        # tidied for the clinic's records


def test_the_second_try_in_the_screenshot_books_too(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        r = _chat(bot, "Book teeth cleaning tomorrow evening", "5pm", "book tommorow 5pm", "Rahul goa")
    assert "full name" in r[2]["reply"]
    assert r[3]["routes"] == ["booking"] and r[3]["tool_calls"][0]["name"] == "hold_slot"


@pytest.mark.parametrize("typed,saved", [
    ("rahul", "Rahul"),
    ("RAHUL GOA", "Rahul Goa"),
    ("my name is priya deshmukh", "Priya Deshmukh"),
    ("mera naam Amit Jadhav hai", "Amit Jadhav"),
    ("राहुल गोवा", "राहुल गोवा"),
    ("माझे नाव सुनील पाटील", "सुनील पाटील"),
    ("Rahul D'Souza", "Rahul D'Souza"),
    ("Asha More", "Asha More"),            # More is a common Marathi surname, not "show more"
])
def test_names_in_any_casing_or_script(ids, typed, saved):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        r = _chat(bot, "Book teeth cleaning tomorrow evening", "5pm", typed)[-1]
    assert r["routes"] == ["booking"] and r["tool_calls"][0]["name"] == "hold_slot", r["reply"]
    assert _saved_name() == saved


def _state(last_ai: str | None, text: str, **extra) -> dict:
    msgs = ([AIMessage(content=last_ai, name="booking")] if last_ai else []) + [HumanMessage(content=text)]
    return {"messages": msgs, "step": "choosing_slot", "offered_slots": [{"n": 1}], **extra}


def test_router_keeps_the_name_with_booking():
    r = router.rule_route("rahul goa", _state(ASK, "rahul goa"), has_upcoming=False)
    assert r.route == "booking" and r.confidence >= 0.95
    r = router.rule_route("Rahul", _state("Can I have your name please?", "Rahul", step=None, offered_slots=[]),
                          has_upcoming=False)
    assert r.route == "booking"


@pytest.mark.parametrize("text,route", [
    ("yes", "booking"),                       # still an answer in the flow, not a name
    ("cancel my booking", "manage"),
    ("how much is a root canal?", "faq"),
    ("I want to talk to a real person", "handoff"),
    ("my face is swelling and I can't breathe", "handoff"),
])
def test_other_answers_after_the_name_question_still_go_where_they_belong(text, route):
    assert router.rule_route(text, _state(ASK, text), has_upcoming=True).route == route


def test_lowercase_words_are_not_names_unless_asked():
    assert router.rule_route("rahul goa", _state("Which one suits you?", "rahul goa", step=None, offered_slots=[]),
                             has_upcoming=False) is None
    assert extract_name("rahul goa") is None and extract_name("rahul goa", asked=True) == "rahul goa"
    for t in ("ok", "5pm", "2", "tomorrow", "no thanks", "what?", "more", "more times", "any more", "show more"):
        assert extract_name(t, asked=True) is None, t
    assert tidy_name("rahul goa") == "Rahul Goa" and tidy_name("McKenzie Rao") == "McKenzie Rao"


def test_the_model_router_is_told_what_was_just_asked():
    seen = []

    class Fake:
        def with_structured_output(self, schema):
            return SimpleNamespace(invoke=lambda p: seen.append(p) or SimpleNamespace(
                route="booking", confidence=0.9, reason="a name"))

    r = router.llm_route(Fake(), "Rahul goa", _state(ASK, "Rahul goa"), has_upcoming=False)
    assert r.route == "booking" and "patient's full name" in seen[0] and "Rahul goa" in seen[0]
