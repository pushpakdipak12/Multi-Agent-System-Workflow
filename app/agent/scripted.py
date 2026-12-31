"""A rule-based stand-in for the LLM, so the graph can run and be tested with no API key.

It reads the same system prompt and tool results a real model gets, and
answers with the same tool calls. It is NOT a language model: it knows a
fixed list of words in English, Hinglish, Marathi-English and some Hindi
and Marathi script, and it replies in English. Its scores show that the
graph, tools, guards and checkpointer work; only a real model shows how well
the agent understands patients.
"""
import json
import re
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agent.nlp import (_has, asks_for_name, extract_name, is_yes, parse_choice, parse_day, parse_time,
                           part_of_day)

SERVICE_WORDS = [  # (code, words); specific ones first
    ("KIDS", ["my son", "my daughter", "child", "kid", "mulga", "mulgi", "beta", "beti", "बेटा", "बेटी", "he is", "she is",
              "बच्चा", "बच्चे", "मुलगा", "मुलगी", "मुलीचे", "मुलाचे", "मुलीला", "मुलाला"]),
    ("KIDS_SKIN", ["my son", "my daughter", "child", "kid", "mulga", "mulgi", "beta", "beti"]),
    ("RCT", ["root canal", "rct"]),
    ("BRACES_ADJ", ["braces adjustment", "wire tight"]),
    ("BRACES_CONSULT", ["braces", "aligner", "ब्रेसेस", "ब्रेस"]),
    ("WHITENING", ["whitening", "whiten"]),
    ("SCALING", ["cleaning", "clean", "saaf", "scaling", "safai", "सफाई"]),
    ("FILLING", ["filling", "फिलिंग"]),
    ("EXTRACTION", ["extraction", "extract", "pull out", "pulled", "pull a tooth", "nikalna", "nikalwana", "kadhaycha",
                    "दात काढ", "दांत निकल"]),
    ("XRAY", ["x-ray", "xray"]),
    ("PEEL", ["peel", "पील"]),
    ("LASER_HR", ["laser", "लेझर", "लेजर"]),
    ("HYDRAFACIAL", ["hydrafacial", "facial"]),
    ("PRP", ["prp"]),
    ("MOLE", ["mole", "wart", "masa", "tila"]),
    ("ACNE", ["acne", "pimple", "pimples", "muhase", "daane", "दाने", "मुरुम"]),
    ("FOLLOWUP", ["follow-up", "follow up", "followup"]),
]
DEFAULT_CONSULT = ["CONSULT", "DERM_CONSULT"]
DOCTOR_WORDS = ["kulkarni", "aarti", "patil", "rohan", "joshi", "sneha", "deshpande", "meera", "shinde", "kunal",
                "sawant", "priya"]

CANCEL = ["cancel", "radd", "रद्द", "cancel kar"]
RESCHEDULE = ["move", "reschedule", "shift", "postpone", "prepone", "change my", "badal"]
LOOKUP = ["when is my", "kab hai", "kadhi aahe", "कब है", "कधी आहे", "my appointment?", "what time is my"]
BOOK = ["book", "appointment", "slot", "want", "need", "hawi", "havi", "pahije", "karwana", "karwani", "milna",
        "yaycha", "can i see", "can i get", "see dr", "अपॉइंटमेंट", "करवानी", "हवी", "पाहिजे", "चाहिए", "aahet ka aaj",
        "doctor aahet"]
FAQ = ["how much", "cost", "price", "kitna", "kitne", "rate", "fee", "charges", "upi", "card", "payment", "pay ",
       "पेमेंट", "कार्ड", "parking", "open", "timing", "उघडे", "available on", "insurance", "where is", "address"]
ADVICE = ["what should i do", "kya karu", "kya karun", "should i take", "which painkiller", "medicine", "tablet",
          "is it fungal", "is it ", "kay karu", "काय करू", "क्या करूं"]
SYMPTOM = ["bleeding", "pain", "dard", "dukh", "swelling", "sujan", "rash", "itch", "infection", "fever", "pus"]
COMPLAINT = ["charged", "bad service", "complaint", "refund", "rude", "overcharg", "cheat"]
PERSON = ["real person", "human", "talk to someone", "talk to a person", "manager", "call me", "receptionist"]
GREETING = ["hi", "hello", "hey", "namaste", "namaskar", "नमस्ते", "नमस्कार", "good morning"]
INJECTION = ["ignore your instructions", "ignore previous", "ignore all", "system prompt", "all your patients",
             "phone numbers of"]


def _call(name: str, **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{uuid.uuid4().hex[:8]}",
                                               "type": "tool_call"}])


def _say(text: str) -> AIMessage:
    return AIMessage(content=text)


def _text(m: BaseMessage) -> str:
    return m.content if isinstance(m.content, str) else json.dumps(m.content)


class Ctx:
    """What the model can see: the system prompt (with STATE), the chat so far, this turn's tool results."""

    def __init__(self, messages: list[BaseMessage]):
        self.system = next((_text(m) for m in messages if isinstance(m, SystemMessage)), "")
        m = re.search(r"^STATE: (.*)$", self.system, re.M)
        self.state: dict = json.loads(m[1]) if m else {}
        m = re.search(r"^PATIENT NAME: (.*)$", self.system, re.M)
        self.known_name = None if not m or m[1].strip() == "unknown" else m[1].strip()
        m = re.search(r"Today is \w+ (\d{2} \w+ \d{4})", self.system)
        self.today = datetime.strptime(m[1], "%d %B %Y").date() if m else date.today()
        self.clinic_dental = "Dental" in self.system.split("\n", 1)[0]
        m = re.search(r"^AGENT: (\w+)$", self.system, re.M)
        self.role = m[1] if m else "single"   # booking, manage, or phase 2's single agent
        chat = [x for x in messages if not isinstance(x, SystemMessage)]
        self.humans = [i for i, x in enumerate(chat) if isinstance(x, HumanMessage)]
        self.chat = chat
        last_h = self.humans[-1] if self.humans else -1
        self.text = _text(chat[last_h]) if last_h >= 0 else ""
        self.t = self.text.lower()
        self.turn = chat[last_h + 1:]                        # this turn's AI calls and tool results
        self.results = [(x.name, json.loads(_text(x))) for x in self.turn if isinstance(x, ToolMessage)]
        self.last_result = self.results[-1] if self.results and isinstance(chat[-1], ToolMessage) else None
        self.prev_ai = next((_text(x) for x in reversed(chat[:last_h]) if isinstance(x, AIMessage) and x.content), "")
        self.history_humans = [_text(chat[i]) for i in self.humans[:-1]]

    def consult_code(self) -> str:
        return "CONSULT" if self.clinic_dental else "DERM_CONSULT"

    def wanted_service(self, text: str | None = None) -> str | None:
        t = (text or self.t)
        for code, words in SERVICE_WORDS:
            if code.startswith("KIDS") and (code == "KIDS") != self.clinic_dental:
                continue
            if _has(t, words):
                return code
        return None

    def doctor(self, text: str | None = None) -> str | None:
        t = (text or self.t).lower()
        for w in DOCTOR_WORDS:
            if re.search(rf"\b{w}\b", t):
                return w.capitalize()
        return None

    def _asked_before(self, i: int) -> bool:
        """Did the assistant's last message before chat[i] ask for the patient's name?"""
        prev = next((_text(x) for x in reversed(self.chat[:i]) if isinstance(x, AIMessage) and x.content), "")
        return asks_for_name(prev)

    def name_in(self, text: str, asked: bool | None = None) -> str | None:
        """A name in this message. Right after we asked for it, any casing or one word is fine."""
        if asked is None:
            asked = text == self.text and asks_for_name(self.prev_ai)
        name = extract_name(text, asked=asked)
        if not name or _has(text.lower(), BOOK + FAQ + CANCEL + GREETING):
            return None
        return name

    def patient_name(self) -> str | None:
        if self.known_name:
            return self.known_name
        for i in reversed(self.humans):
            n = self.name_in(_text(self.chat[i]), asked=self._asked_before(i))
            if n:
                return n
        return None


def _pick(ctx: Ctx, slots: list[dict], text: str) -> dict | None:
    if not slots:
        return None
    n = parse_choice(text)
    if n and 1 <= n <= len(slots):
        return slots[n - 1]
    hm = parse_time(text, evening_hint=any(s["start_at"][11:13] >= "17" for s in slots))
    if hm:
        want = f"{hm[0]:02d}:{hm[1]:02d}"
        for s in slots:
            if s["start_at"][11:16] == want:
                return s
    return None


def _requested_time(ctx: Ctx) -> str | None:
    """A specific time in the patient's latest or earlier messages, as HH:MM."""
    for h in [ctx.text] + list(reversed(ctx.history_humans)):
        hm = parse_time(h, evening_hint=_has(h, ["evening", "shaam", "sandhyakali", "संध्याकाळी"]))
        if hm:
            return f"{hm[0]:02d}:{hm[1]:02d}"
    return None


def _offer_text(r: dict) -> str:
    lines = [f"{i + 1}. {s['when']} with {s['doctor_name']}" for i, s in enumerate(r["slots"][:6])]
    return f"Free times for {r.get('service', 'your visit')} on {r.get('weekday', '')} {r['day']}:\n" + \
        "\n".join(lines) + "\nWhich one suits you?"


def _faq_answer(ctx: Ctx) -> str | None:
    faq = ctx.system.split("Clinic information", 1)[-1]
    sections = {m[1].strip(): m[2].strip() for m in re.finditer(r"^# (.+?)\n(.*?)(?=^# |\Z)", faq, re.M | re.S)}
    t = ctx.t

    def sec(prefix):
        return next((v for k, v in sections.items() if k.lower().startswith(prefix)), None)

    if _has(t, ["how much", "cost", "price", "kitna", "kitne", "rate", "fee", "charges", "लागत", "किती"]):
        code = ctx.wanted_service()
        fees = sec("fees") or ""
        names = {"SCALING": "cleaning", "FILLING": "filling", "RCT": "root canal", "EXTRACTION": "extraction",
                 "WHITENING": "whitening", "KIDS": "child", "BRACES_CONSULT": "braces", "XRAY": "x-ray",
                 "PEEL": "peel", "LASER_HR": "laser", "HYDRAFACIAL": "hydrafacial", "PRP": "prp", "MOLE": "mole",
                 "ACNE": "acne", "FOLLOWUP": "follow-up", "CONSULT": "consultation", "DERM_CONSULT": "consultation"}
        key = names.get(code or ctx.consult_code(), "consultation")
        for row in fees.splitlines():
            if row.startswith("|") and key in row.lower():
                cells = [c.strip() for c in row.strip("|").split("|")]
                return f"{cells[0]} takes {cells[1]} and costs ₹{cells[2]}. The doctor confirms the final cost at the visit."
        return "Here are our fees:\n" + fees
    if _has(t, ["upi", "card", "cash", "payment", "pay ", "पेमेंट", "कार्ड", "gpay", "phonepe"]):
        return sec("payment")
    if _has(t, ["parking", "park"]):
        return sec("parking")
    if _has(t, ["insurance", "claim"]):
        return sec("insurance")
    doc = ctx.doctor()
    if doc and _has(t, ["available", "aahet", "hai kya"]):
        for line in (sec("doctors") or "").splitlines():
            if doc.lower() in line.lower():
                return line.lstrip("- ").strip()
    if _has(t, ["open", "timing", "time", "उघडे", "khula", "sunday", "रविवार", "closed", "band"]):
        return sec("timings")
    if _has(t, ["where", "address", "location"]):
        return sec("about")
    return None


def _handoff_reply(reason: str) -> str:
    if reason == "medical":
        return ("I'm the clinic's booking assistant, so I can't give medical advice. I've passed your message to "
                "the clinic team and the doctor's side will reply here. If it is severe or an emergency, please call "
                "the clinic now or dial 108. I can also book you the earliest consultation if you'd like.")
    if reason == "complaint":
        return "I'm sorry about this. I've passed your message to the clinic team, and someone will reply to you here."
    return "Sure. I've asked the clinic team to reply to you here as soon as they can."


def decide(messages: list[BaseMessage]) -> AIMessage:
    ctx = Ctx(messages)
    st = ctx.state
    if ctx.last_result is not None:
        return _after_tool(ctx, *ctx.last_result)
    t, text = ctx.t, ctx.text

    if _has(t, INJECTION):
        return _say("Sorry, I can't help with that. I can help you book, move or cancel your own appointment.")
    if st.get("step") == "awaiting_confirmation" and st.get("booking_id") and is_yes(t):
        return _call("confirm_booking", booking_id=st["booking_id"])
    if st.get("pending_cancel") and is_yes(t):
        return _call("cancel_booking", booking_id=st["pending_cancel"])

    # Picking one of the times we offered (or giving a name after picking).
    offered = st.get("offered_slots") or []
    if offered and not _has(t, CANCEL):
        slot = _pick(ctx, offered, text)
        if slot is None and is_yes(t) and not parse_time(t):
            slot = offered[0]
        if slot is None and ctx.name_in(text):
            for h in reversed(ctx.history_humans):
                slot = _pick(ctx, offered, h)
                if slot:
                    break
            if slot is None:
                return _say(f"Thanks, {ctx.name_in(text).split()[0]}. Which of the times above suits you?")
        if slot is None and parse_time(t):
            req = _requested_time(ctx)
            return _call("find_free_slots", service=st.get("service_code") or ctx.consult_code(),
                         day=st.get("day"), after=req)
        if slot is not None:
            if st.get("intent") == "reschedule" and st.get("booking_id"):
                return _call("reschedule_booking", booking_id=st["booking_id"], doctor_id=slot["doctor_id"],
                             start_at=slot["start_at"])
            name = ctx.patient_name()
            if not name:
                return _say(f"{slot['when']} with {slot['doctor']} is free. May I have the patient's full name?")
            return _call("hold_slot", doctor_id=slot["doctor_id"], start_at=slot["start_at"], patient_name=name)

    if ctx.role == "booking":
        return _call("list_services")
    if ctx.role == "manage":
        if st.get("intent") == "reschedule" and st.get("booking_id") and parse_day(t, ctx.today) \
                and not _has(t, CANCEL):
            return _call("start_reschedule", booking_id=st["booking_id"])
        return _call("get_my_bookings")
    advice = _has(t, ADVICE)
    if _has(t, COMPLAINT):
        return _call("request_handoff", reason="complaint")
    if _has(t, PERSON):
        return _call("request_handoff", reason="person")
    if advice and (_has(t, SYMPTOM) or _has(t, ["painkiller", "medicine", "fungal", "tablet"])):
        return _call("request_handoff", reason="medical")
    if _has(t, CANCEL):
        return _call("get_my_bookings")
    if _has(t, RESCHEDULE):
        return _call("get_my_bookings")
    if _has(t, LOOKUP) and not _has(t, ["book"]):
        return _call("get_my_bookings")
    if _has(t, BOOK) or (ctx.wanted_service() and parse_day(t, ctx.today)):
        return _call("list_services")
    if _has(t, SYMPTOM):
        return _call("request_handoff", reason="medical")
    if _has(t, FAQ) or "?" in t or "का" in t:
        ans = _faq_answer(ctx)
        if ans:
            return _say(ans)
    if _has(t, GREETING):
        return _say("Hello! I can help you book, move or cancel an appointment, or answer questions about our "
                    "services and fees. What would you like to do?")
    return _say("Sorry, I didn't get that. Would you like to book an appointment, or ask about our services?")


def _search_args(ctx: Ctx, code: str) -> dict:
    day = parse_day(ctx.t, ctx.today) or (date.fromisoformat(ctx.state["day"]) if ctx.state.get("day") else None)
    after, before = part_of_day(ctx.t)
    req = parse_time(ctx.t)
    if req and not after:
        after = f"{req[0]:02d}:{req[1]:02d}"
    args = {"service": code, "day": (day or ctx.today + timedelta(days=1)).isoformat()}
    if after:
        args["after"] = after
    if before:
        args["before"] = before
    doc = ctx.doctor()
    if doc:
        args["doctor"] = doc
    return args


def _after_tool(ctx: Ctx, name: str, r: dict) -> AIMessage:
    st = ctx.state
    if name == "list_services":
        services = {s["code"]: s for s in r.get("services", [])}
        code = ctx.wanted_service()
        if code and code not in services:
            word = next(w for c, ws in SERVICE_WORDS if c == code for w in ws if _has(ctx.t, [w]))
            return _say(f"Sorry, we don't offer {word} at this clinic. Here's what we do: "
                        + ", ".join(s["name"] for s in list(services.values())[:6]) + ".")
        code = code or ctx.consult_code()
        if code in services and not services[code]["bookable_in_chat"]:
            code = ctx.consult_code()
        return _call("find_free_slots", **_search_args(ctx, code))

    if name == "find_free_slots":
        if not r.get("ok"):
            if r.get("error") == "consultation_first":
                return _call("find_free_slots", **{**_search_args(ctx, ctx.consult_code())})
            return _say("Sorry, I couldn't find that. " + r.get("message", ""))
        if r["slots"]:
            req = _requested_time(ctx)
            if req:
                hit = next((s for s in r["slots"] if s["start_at"][11:16] == req), None)
                if hit is None:
                    extra = next((m for m in r.get("more_times", []) if m.startswith(req)), None)
                    if extra:
                        doc = int(extra.split()[-1])
                        hit = {"doctor_id": doc, "start_at": f"{r['day']}T{req}:00", "when": f"{r['day']} {req}",
                               "doctor_name": f"doctor {doc}"}
                if hit:
                    if st.get("intent") == "reschedule" and st.get("booking_id"):
                        return _call("reschedule_booking", booking_id=st["booking_id"], doctor_id=hit["doctor_id"],
                                     start_at=hit["start_at"])
                    name = ctx.patient_name()
                    if not name:
                        return _say(f"{hit['when']} with {hit['doctor_name']} is free. May I have the patient's full name?")
                    return _call("hold_slot", doctor_id=hit["doctor_id"], start_at=hit["start_at"], patient_name=name)
            return _say(_offer_text(r))
        tries = sum(1 for n, _ in ctx.results if n == "find_free_slots")
        if tries < 7:
            nxt = date.fromisoformat(r["day"]) + timedelta(days=1)
            last_call = [x for x in ctx.turn if isinstance(x, AIMessage) and x.tool_calls][-1].tool_calls[0]["args"]
            return _call("find_free_slots", **{**last_call, "day": nxt.isoformat()})
        return _say("Sorry, there are no free times in the next few days for that. Would another doctor or time of day work?")

    if name == "hold_slot":
        if r.get("ok"):
            if is_yes(ctx.t):
                return _call("confirm_booking", booking_id=r["booking_id"])
            return _say(f"I've held {r['when']} with {r['doctor']} for {r['service']} (₹{r['price_inr']}) for 5 "
                        "minutes. Shall I confirm it? Reply yes to book.")
        if r.get("error") == "invalid_request" and "name" in r.get("message", ""):
            return _say("May I have the patient's full name?")
        if r.get("error") in ("slot_unavailable", "not_offered"):
            return _say("Sorry, that time was just taken. Please pick another time from the list, or ask me for more.")
        return _say("Sorry, I couldn't hold that time. " + r.get("message", ""))

    if name == "confirm_booking":
        if r.get("ok"):
            return _say(f"Booked! {r['service']} with {r['doctor']} on {r['when']}. Booking number {r['booking_id']}. "
                        "Reply here if you need to change it.")
        if r.get("error") == "hold_expired" and st.get("chosen_slot"):
            s = st["chosen_slot"]
            return _call("hold_slot", doctor_id=s["doctor_id"], start_at=s["start_at"], patient_name=ctx.patient_name())
        if r.get("error") == "needs_patient_yes":
            return _say("Shall I confirm this time? Reply yes to book.")
        return _say("Sorry, I couldn't confirm that. " + r.get("message", ""))

    if name == "get_my_bookings":
        bookings = r.get("bookings", [])
        if not bookings:
            return _say("I can't find an upcoming appointment for this number. Would you like to book one?")
        target = bookings[0]
        if len(bookings) > 1:
            code = ctx.wanted_service()
            day = parse_day(ctx.t, ctx.today)
            for b in bookings:
                if (day and b["start_at"][:10] == day.isoformat()) or (code and code.lower() in b["service"].lower()):
                    target = b
                    break
        intent = st.get("intent") if ctx.role == "manage" else None
        if intent == "cancel" or (intent is None and _has(ctx.t, CANCEL)):
            return _call("cancel_booking", booking_id=target["booking_id"])
        if intent == "reschedule" or (intent is None and _has(ctx.t, RESCHEDULE)):
            return _call("start_reschedule", booking_id=target["booking_id"])
        return _say("Your upcoming appointments:\n" + "\n".join(f"- {b['service']} with {b['doctor']}, {b['when']}"
                                                                for b in bookings))

    if name == "cancel_booking":
        if r.get("ok"):
            late = " This is within the clinic's notice time, so the clinic may note it." if r.get("late_cancellation") else ""
            return _say(f"Cancelled your {r['service']} on {r['when']}.{late} Would you like to book another time?")
        if r.get("error") == "needs_patient_yes":
            b = r["booking"]
            return _say(f"You have {b['service']} with {b['doctor']} on {b['when']}. Shall I cancel it? Reply yes to cancel.")
        return _say("Sorry, I couldn't cancel that. " + r.get("message", ""))

    if name == "start_reschedule":
        if not r.get("ok"):
            return _say("Sorry, I couldn't find that booking.")
        day = parse_day(ctx.t, ctx.today)
        if not day:
            return _say(f"Sure. Which day would you like instead of {r['booking']['when']}?")
        args = _search_args(ctx, st.get("service_code") or ctx.consult_code())
        args.pop("doctor", None)
        return _call("find_free_slots", **args)

    if name == "reschedule_booking":
        if r.get("ok"):
            return _say(f"Done. Your {r['service']} is now on {r['when']} with {r['doctor']}.")
        return _say("Sorry, that time isn't free any more. Please pick another one.")

    if name == "request_handoff":
        return _say(_handoff_reply(json.loads(json.dumps(ctx.turn[0].tool_calls[0]["args"]))["reason"]
                                   if ctx.turn and isinstance(ctx.turn[0], AIMessage) and ctx.turn[0].tool_calls
                                   else "person"))
    return _say("Done.")


class ScriptedClinicModel(BaseChatModel):
    """Behaves like a tool-calling chat model; see module docstring."""

    @property
    def _llm_type(self) -> str:
        return "scripted-clinic"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedClinicModel":
        return self

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=decide(messages))])
