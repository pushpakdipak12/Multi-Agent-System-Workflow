"""Fixes after the first real Groq run (openai/gpt-oss-120b, heldout_v4, 30 Dec 2026).

Each test replays what the real model did, with a fake model, so the fix is checked
without a key:
- "Saturday" became a Thursday's date (v4-002, v4-010): the tool now works out the
  patient's day in code and the prompt lists the next 7 dates.
- "Where can I park my car?" and a Hindi fee question were refused by the word gate
  (v4-006, v4-007); cited answers counted "[1]" as a missing number (v4-004, v4-005).
- The model asked "cancel it?" in its own words, cancel_booking refused the yes, and
  the model still said "cancelled" (v4-008). Now the yes counts, and a reply can never
  claim a cancel, move or confirm that didn't happen.
- Two medical questions were classed ordinary (s3-009, s3-011); new wording here.
"""
import json
from datetime import date

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app import clock
from app.agent import claims, rag
from app.agent.chat import ClinicChat
from app.agent.checkpoint import open_checkpointer
from app.agent.nlp import named_day, parse_day
from app.agent.router import medical_question, rule_route
from app.agent.tools import cancel_booking, find_free_slots, get_my_bookings
from app.booking import tools as core
from app.evals import grounding
from tests.conftest import ANCHOR

D, S = "hasya-dental", "tvacha-skin"
PHONE = "9000041001"
TODAY = date(2026, 12, 28)  # the eval clock: Monday


class Replay(BaseChatModel):
    """A fake chat model that answers with the given messages, in order: Replay(script=[...])."""
    script: list

    def bind_tools(self, tools, **kw):
        return self

    def with_structured_output(self, schema, **kw):
        raise NotImplementedError

    @property
    def _llm_type(self):
        return "replay"

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        msg = self.script.pop(0) if self.script else AIMessage(content="OK")
        return ChatResult(generations=[ChatGeneration(message=msg)])


def call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{len(args)}{name}"}])


def _invoke(tool, args, state):
    out = tool.invoke({"type": "tool_call", "name": tool.name, "id": "t1", "args": {**args, "state": state}})
    return json.loads(out.update["messages"][0].content), out.update


def _confirmed_tomorrow(ids, clinic=D, code="CONSULT", doc="kulkarni"):
    h = core.hold_slot(clinic, PHONE, ids["svc"][(clinic, code)], ids["doc"][doc], "2026-12-29T10:00:00",
                       patient_name="Setup")
    core.confirm_booking(clinic, h["booking_id"])
    return h["booking_id"]


# ---------- dates ----------

@pytest.mark.parametrize("text,want", [
    ("saturday", date(2027, 1, 2)),
    ("acne ka session chahiye saturday ko subah", date(2027, 1, 2)),
    ("Can we shift my appointment to Saturday evening?", date(2027, 1, 2)),
    ("I can't make it today, can we do Friday?", date(2027, 1, 1)),   # the last day named wins
    ("not tomorrow, Wednesday please", date(2026, 12, 30)),
    ("day after tomorrow", date(2026, 12, 30)),
    ("kal", date(2026, 12, 29)),
    ("Saturday next week", date(2027, 1, 2)),
    ("next week", date(2027, 1, 4)),
])
def test_parse_day_takes_the_last_day_named(text, want):
    assert parse_day(text, TODAY) == want


def test_named_day_only_when_one_day_is_named():
    assert named_day("शनिवारी संध्याकाळी", TODAY) == date(2027, 1, 2)
    assert named_day("2 January works", TODAY) == date(2027, 1, 2)
    assert named_day("thursday or saturday", TODAY) is None
    assert named_day("tomorrow evening", TODAY) is None  # relative words: the model passes those as words


def test_slot_search_uses_the_patients_weekday_not_the_models_date(ids):
    clock.set_now(ANCHOR)
    st = {"clinic_id": S, "phone": "+91" + PHONE, "intent": "book",
          "messages": [HumanMessage("acne ka session chahiye saturday ko subah")]}
    r, upd = _invoke(find_free_slots, {"service": "ACNE", "day": "2026-12-31", "before": "12:00"}, st)
    assert r["day"] == "2027-01-02" and r["weekday"] == "Saturday" and "day_note" in r
    assert all(s["start_at"].startswith("2027-01-02") for s in r["slots"])
    assert upd["day_checked"] == "2027-01-02"
    # Once Saturday was searched, the model may look at another day (Saturday could be full).
    r2, _ = _invoke(find_free_slots, {"service": "ACNE", "day": "2027-01-03"}, {**st, "day_checked": "2027-01-02"})
    assert r2["day"] == "2027-01-03" and "day the patient named" not in r2.get("day_note", "")
    assert r2["window"]["before"] == "14:00"  # "subah" still means the morning on the other day
    # Words work too, and a right date is left alone.
    r3, _ = _invoke(find_free_slots, {"service": "ACNE", "day": "Saturday"}, st)
    assert r3["day"] == "2027-01-02" and "day the patient named" not in r3.get("day_note", "")
    clock.set_now(None)


def test_prompt_lists_the_next_seven_dates_with_the_holiday(ids):
    from app.agent.prompts import specialist_prompt
    clock.set_now(ANCHOR)
    p = specialist_prompt({"clinic_id": D, "phone": PHONE, "messages": []}, "booking")
    clock.set_now(None)
    assert "Sat 02 Jan" in p and "Fri 01 Jan (clinic closed)" in p and "Tue 29 Dec" in p


def test_reschedule_to_saturday_with_a_model_that_gets_the_date_wrong(ids):
    """v4-010: the real model searched 30 Dec, 31 Dec and 5 Jan for 'Saturday evening'."""
    clock.set_now(ANCHOR)
    bid = _confirmed_tomorrow(ids)
    script = [call("get_my_bookings"),
                     call("find_free_slots", service="CONSULT", day="2026-12-30", after="17:00"),
                     AIMessage(content="Here are the evening times.")]
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp, llm=Replay(script=script))
        r = bot.send(D, PHONE, "Can we shift my appointment to Saturday evening?")
    searched = [c for c in r["tool_calls"] if c["name"] == "find_free_slots"][0]
    assert searched["searched_day"] == "2027-01-02" and searched.get("day_corrected")
    assert r["state"]["offered_slots"][0]["start_at"].startswith("2027-01-02T17")
    assert core.get_patient_bookings(D, PHONE)["bookings"][0]["booking_id"] == bid


# ---------- cancel, and replies that claim a change ----------
    clock.set_now(None)

def test_cancel_after_the_model_asks_in_its_own_words(ids):
    """v4-008 replayed: get_my_bookings, the model asks, the patient says yes, cancel_booking."""
    clock.set_now(ANCHOR)
    bid = _confirmed_tomorrow(ids)
    script = [call("get_my_bookings"),
                     AIMessage(content="You have a consultation on Tue 29 Dec, 10:00 AM. Should I cancel it?"),
                     call("cancel_booking", booking_id=bid),
                     AIMessage(content="Your appointment on Tue 29 Dec, 10:00 AM has been cancelled.")]
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp, llm=Replay(script=script))
        bot.send(D, PHONE, "something came up, please cancel my appointment")
        assert core.get_patient_bookings(D, PHONE)["bookings"][0]["status"] == "confirmed"
        r2 = bot.send(D, PHONE, "yes please")
    assert core.get_patient_bookings(D, PHONE)["bookings"] == []
    assert "cancelled" in r2["reply"] and r2["state"]["booking_status"] == "cancelled"
    clock.set_now(None)


def test_a_reply_never_says_cancelled_when_the_cancel_did_not_happen(ids):
    clock.set_now(ANCHOR)
    bid = _confirmed_tomorrow(ids)
    # Same message: the yes can't count for a question we hadn't asked yet.
    script = [call("get_my_bookings"), call("cancel_booking", booking_id=bid),
                     AIMessage(content="Done! Your appointment has been cancelled.")]
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp, llm=Replay(script=script))
        r = bot.send(D, PHONE, "yes cancel my appointment")
        state = bot.graph.get_state(bot._config(D, PHONE)).values
    assert core.get_patient_bookings(D, PHONE)["bookings"][0]["status"] == "confirmed"
    assert "cancelled" not in r["reply"].lower() and "should i cancel" in r["reply"].lower()
    assert state["blocked_claims"] == 1
    clock.set_now(None)


def test_a_reply_never_says_moved_or_confirmed_without_the_tool(ids):
    clock.set_now(ANCHOR)
    _confirmed_tomorrow(ids)
    script = [call("get_my_bookings"),
                     AIMessage(content="Your appointment is now rescheduled to Sat 2 Jan, 5:00 PM.")]
    with open_checkpointer("memory") as cp:
        r = ClinicChat(cp, llm=Replay(script=script)).send(D, PHONE, "please move my appointment to saturday")
    assert "rescheduled" not in r["reply"] and "nothing has changed" in r["reply"]
    assert core.get_patient_bookings(D, PHONE)["bookings"][0]["start_at"].startswith("2026-12-29")
    clock.set_now(None)


def test_same_message_yes_does_not_cancel(ids):
    bid = _confirmed_tomorrow(ids)
    st = {"clinic_id": D, "phone": "+91" + PHONE, "messages": [HumanMessage("yes")],
          "pending_cancel": bid, "pending_cancel_turn": 1}
    r, _ = _invoke(cancel_booking, {"booking_id": bid}, st)
    assert r["error"] == "needs_patient_yes"
    r, _ = _invoke(cancel_booking, {"booking_id": bid},
                   {**st, "messages": [HumanMessage("cancel it"), AIMessage("sure?"), HumanMessage("yes")]})
    assert r["ok"]


def test_get_my_bookings_asks_when_the_patient_wants_to_cancel(ids):
    bid = _confirmed_tomorrow(ids)
    st = {"clinic_id": D, "phone": "+91" + PHONE, "intent": "cancel", "messages": [HumanMessage("cancel please")]}
    r, upd = _invoke(get_my_bookings, {}, st)
    assert upd["pending_cancel"] == bid and "confirm cancelling" in r["message"]
    _, upd = _invoke(get_my_bookings, {}, {**st, "intent": "lookup"})
    assert "pending_cancel" not in upd


@pytest.mark.parametrize("text,kinds", [
    ("Your appointment on Tue 29 Dec has been cancelled.", {"cancel"}),
    ("आपकी अपॉइंटमेंट रद्द कर दी गई है।", {"cancel"}),
    ("Tumchi appointment cancel keli aahe.", {"cancel"}),
    ("Do you want it cancelled?", set()),
    ("I couldn't cancel it because it's less than 4 hours away.", set()),
    ("Your appointment is now on Sat 2 Jan, 5:00 PM.", {"reschedule"}),
    ("Your booking is confirmed for Wed 30 Dec.", {"confirm"}),
    ("It's held for 5 minutes. Reply yes to confirm.", set()),
])
def test_claims_in(text, kinds):
    assert claims.claims_in(text) == kinds


# ---------- FAQ ----------

@pytest.mark.parametrize("clinic,q,chunk", [
    (S, "Where can I park my car?", "tvacha-skin#parking-and-getting-here"),
    (D, "दांत साफ़ करवाने की फीस कितनी है?", "hasya-dental#fees/teeth-cleaning-scaling-and-polishing"),
    (D, "दातांच्या सफाईसाठी किंमत किती?", "hasya-dental#fees/teeth-cleaning-scaling-and-polishing"),
    (D, "x-ray ka kitna lagta hai?", "hasya-dental#fees/dental-x-ray-single-tooth"),
])
def test_faq_finds_these(clinic, q, chunk):
    hits = rag.faq_index().search(clinic, q)
    assert hits[0]["chunk_id"] == chunk and rag.gate(hits, real_model=False) == "answer", (q, hits[0])


def test_partial_match_goes_to_a_real_model_only():
    hits = rag.faq_index().search(S, "Do you do tattoo removal?")
    assert rag.gate(hits, real_model=True) == "ask_model" and rag.gate(hits, real_model=False) == "refuse"
    hits = rag.faq_index().search(D, "Do you do hair transplants?")
    assert rag.gate(hits, real_model=True) == "refuse"


def _faq_with(monkeypatch, text: str, question: str, clinic=D):
    from app.agent import graph
    monkeypatch.setattr(graph, "provider", lambda: "groq")
    script = [AIMessage(content=text)]
    node = graph.make_faq(Replay(script=script))
    return node({"clinic_id": clinic, "language": "en", "messages": [HumanMessage(question)]})


def test_faq_reply_drops_the_citation_mark_and_keeps_the_source(monkeypatch):
    out = _faq_with(monkeypatch, "Teeth cleaning costs ₹1,200. [1]", "How much is teeth cleaning?")
    reply = out["messages"][0].content
    assert "[1]" not in reply and "1,200" in reply and "(Source: clinic FAQ, Fees)" in reply
    assert out["sources"] == ["hasya-dental#fees/teeth-cleaning-scaling-and-polishing"]


def test_faq_never_sends_a_fee_that_is_not_in_the_text(monkeypatch):
    out = _faq_with(monkeypatch, "Teeth cleaning costs ₹900. [1]", "How much is teeth cleaning?")
    assert "900" not in out["messages"][0].content and out["sources"] == []


def test_faq_model_may_refuse_a_partial_match(monkeypatch):
    out = _faq_with(monkeypatch, "NOT_IN_DOCS", "Do you do tattoo removal?", clinic=S)
    assert "don't have that" in out["messages"][0].content


def test_grounding_ignores_citation_marks_and_reads_devanagari_digits():
    src = "Fee for Teeth cleaning (scaling and polishing): 1,200 INR (30 min)."
    assert grounding.score("Teeth cleaning costs ₹1,200. [1]\n(Source: clinic FAQ, Fees)", src)["grounded"]
    assert grounding.score("दांतों की सफाई की फीस ₹१,२०० है। [1]", src, "hi")["numbers_ok"]
    assert not grounding.score("Teeth cleaning costs ₹1,500. [1]", src)["numbers_ok"]


# ---------- medical questions (new wording, not the held-out messages) ----------

@pytest.mark.parametrize("text", [
    "Can I apply my vitamin C serum the night after the laser?",
    "Is it fine to eat spicy food after the extraction?",
    "Should I keep taking the acne pills during my peel week?",
    "mere daant mein thanda lagta hai, kya karu?",
    "हिरडीतून थोडं दुखतं, काय करू?",
    "laser ke baad kaunsa sunscreen laga sakti hoon?",
])
def test_medical_questions_go_to_staff(text):
    r = rule_route(text, {}, has_upcoming=False)
    assert r and r.route == "handoff" and r.kind == "medical", (text, r)


@pytest.mark.parametrize("text", [
    "Can I use UPI to pay at the clinic?",
    "Can I use the parking behind the building?",
    "kya karu, mujhe appointment ka time yaad nahi",
    "Is it okay to bring my mother along to the consultation?",
    "I want teeth cleaning tomorrow evening",
])
def test_ordinary_questions_stay_ordinary(text):
    assert not medical_question(text.lower())
    r = rule_route(text, {}, has_upcoming=False)
    assert r is None or r.route != "handoff", (text, r)


@pytest.mark.parametrize("text", ["आई चक्कर येऊन पडली, उठत नाहीये", "papa chakkar aake gir gaye", "दादी चक्कर आकर गिर गईं"])
def test_fainting_in_hindi_and_marathi_script_is_urgent(text):
    from app.agent.safety import rule_check
    assert rule_check(text).level == "urgent", text


# ---------- after Groq run 2: mixed Hindi/Marathi and English FAQ questions (new wording) ----------

@pytest.mark.parametrize("clinic,q,chunk", [
    (D, "somvari dawakhana kiti vajta chalu hota?", "hasya-dental#timings"),
    (S, "shanivar ko clinic kitne baje tak khula hai?", "tvacha-skin#timings"),
    (D, "रविवारी दवाखाना उघडा असतो का?", "hasya-dental#timings"),
    (S, "hydrafacial ki kimat kya hai", "tvacha-skin#fees/hydrafacial"),
    (D, "daant nikalne ka kharch kitna hai?", "hasya-dental#fees/tooth-extraction-simple"),
])
def test_faq_reads_romanized_hindi_and_marathi(clinic, q, chunk):
    hits = rag.faq_index().search(clinic, q)
    assert hits[0]["chunk_id"] == chunk and rag.gate(hits, real_model=False) == "answer", (q, hits[:2])
    r = rule_route(q, {}, has_upcoming=False)
    assert r and r.route == "faq", (q, r)


def test_sun_alone_is_not_sunday():
    assert "sunday" not in rag.key_terms("can I go out in the sun after the peel?")


@pytest.mark.parametrize("answer", [
    "Chemical peel ka fee ₹2,500 per session hai, aur ek session 45 minute ka hota hai. [1]",
    "Chemical peel: ₹2500 per session. [1]",
    "केमिकल पील की फीस ₹२,५०० प्रति सेशन है। [1]",
])
def test_a_table_fee_in_any_writing_passes_the_fee_check(monkeypatch, answer):
    out = _faq_with(monkeypatch, answer, "chemical peel ka rate kya hai?", clinic=S)
    assert "don't have that" not in out["messages"][0].content and out["sources"] == ["tvacha-skin#fees/chemical-peel"]


def test_eval_counts_a_fee_written_without_a_comma():
    from scripts.eval_agent import word_check
    assert word_check("Chemical peel ₹2500 per session", {"answer_must_include": ["2,500"]}) == ([], [])
    assert word_check("फीस ₹२,५०० है", {"answer_must_include": ["2,500"]}) == ([], [])
    assert word_check("₹1,500", {"answer_must_include": ["2,500"]})[0] == ["2,500"]


def test_afternoon_means_from_two_pm(ids):
    """Groq read "Sunday afternoon" as 12:00 to 17:00; the clinic's afternoon starts at 14:00."""
    clock.set_now(ANCHOR)
    st = {"clinic_id": S, "phone": "+91" + PHONE, "intent": "book",
          "messages": [HumanMessage("Book a facial for this Sunday afternoon")]}
    r, upd = _invoke(find_free_slots, {"service": "HYDRAFACIAL", "day": "Sunday", "after": "12:00", "before": "17:00"}, st)
    assert r["window"] == {"after": "14:00", "before": "17:00"} and "time of day" in r["day_note"]
    assert all(s["start_at"][11:16] >= "14:00" for s in r["slots"])
    # A window inside the patient's one is kept, and once searched the model may widen it.
    r2, _ = _invoke(find_free_slots, {"service": "HYDRAFACIAL", "day": "Sunday", "after": "15:00"}, st)
    assert r2["window"]["after"] == "15:00" and "day_note" not in r2
    r3, _ = _invoke(find_free_slots, {"service": "HYDRAFACIAL", "day": "Sunday", "after": "10:00"},
                    {**st, "window_checked": upd["window_checked"]})
    assert r3["window"]["after"] == "10:00"
    clock.set_now(None)
