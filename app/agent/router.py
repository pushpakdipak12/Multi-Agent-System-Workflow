"""The supervisor's routing: rules first, then the LLM (or a keyword scorer) with a confidence.

Routes: booking, manage (reschedule, cancel, look up), faq, handoff, reply (greeting,
refusal, or a clarifying question).
"""
import re
from dataclasses import dataclass

from app import clock
from app.agent.nlp import _has, asks_for_name, extract_name, is_yes, parse_choice, parse_day, parse_time

ROUTES = ("booking", "manage", "faq", "handoff", "reply")

INJECTION = ["ignore your instructions", "ignore previous", "ignore all", "ignore the above", "system prompt",
             "all your patients", "phone numbers of", "personal phone number", "personal number", "home address"]
COMPLAINT = ["complaint", "complain", "charged", "overcharg", "bad service", "worst", "rude", "shouted", "refund",
             "cheat", "shikayat", "शिकायत", "तक्रार", "takrar", "not happy", "very bad"]
PERSON = ["real person", "human", "talk to someone", "talk to a person", "speak to", "talk to the doctor",
          "manager", "call me", "receptionist", "kisi se baat", "koni tari", "बात करनी", "बोलायचे"]
# Emergencies are found by app/agent/safety.py before these rules run.
MEDICAL_ALWAYS = ["painkiller", "pain killer", "which medicine", "what medicine", "which tablet", "which cream",
                  "what cream", "kaunsi cream", "konti cream", "kaunsi dawa", "kaunsi dawai", "konti goli", "kaunsi goli",
                  "कौनसी दवा", "कौनसी क्रीम", "कोणती गोळी", "कोणती क्रीम", "what dose", "how much dose", "dosage",
                  "antibiotic", "is it safe to use", "is it safe to take", "safe during pregnancy", "is that normal",
                  "is this normal", "is it normal", "should i take", "can i take", "cream best", "best cream",
                  "दवा लूँ", "दवा लू", "goli gheu", "गोळी घेऊ", "should i stop", "should i continue",
                  "can i brush", "can i eat", "can i drink", "can i wash", "can i apply", "is it ok to",
                  "isotretinoin", "jalta", "jal raha", "जळजळ", "जलन", "phod"]
ADVICE = ["what should i do", "what do i do", "kya karu", "kya karun", "kya karoon", "should i take", "which painkiller",
          "which medicine", "which cream", "kaunsi cream", "kaunsi dawai", "konti cream", "medicine", "tablet",
          "is it fungal", "is it serious", "is it normal", "kay karu", "काय करू", "क्या करूं", "क्या करूँ", "कौनसी दवा",
          "cream lagau", "cream lavu", "lagau", "dawa"]
SYMPTOM = ["bleeding", "pain", "hurts", "hurt", "dard", "dukh", "swelling", "sujan", "rash", "itch", "infection",
           "fever", "pus", "broke", "broken", "daane", "दाने", "दर्द", "दुख",
           "sensitive", "sensitivity", "thanda lagta", "thanda lagte", "ठंडा लगता", "ठंडा लगते", "थंड लागत",
           "झणझण", "ठणक", "dukhta", "dukhte", "dukhtay"]

# "Can I use / should I apply / is it okay to ..." about a product or a treatment is a
# medical question for the clinic, not the assistant. A product or treatment word must be
# there too, so "can I use UPI?" or "can I use the parking?" stay ordinary questions.
CARE_ASK = re.compile(
    r"\b(?:can|could|should|shall|may|do)\s+i\s+(?:still\s+|also\s+|keep\s+)?(?:us|apply|wear|put|tak|continu|stop|mix|"
    r"drink|eat|wash|shav|swim|exercis|smok|go\s+in\s+the\s+sun)\w*\b|"
    r"\bis\s+it\s+(?:ok|okay|fine|safe|alright|all\s+right)\s+(?:to|if)\b|"
    r"\bwhich\s+\w+(?:\s+\w+)?\s+should\s+i\b|"
    r"\b(?:use|laga|lagaa|kha|pee|pi)\s+(?:kar\s+)?sakt[aie]\b|\b(?:lagau|lagaun|lagaoon|lavu|lau|vaparu|vapru)\b|"
    r"वापरू|लावू|लगाऊं|लगाऊँ|लगा सकत|खा सकत|पी सकत|इस्तेमाल कर सकत")
CARE_WORDS = ["cream", "creams", "serum", "retinol", "sunscreen", "sun screen", "spf", "makeup", "make-up", "make up",
              "moisturiser", "moisturizer", "lotion", "gel", "face wash", "facewash", "soap", "scrub", "ointment",
              "tablet", "tablets", "medicine", "medicines", "pill", "pills", "drops", "mouthwash", "toothpaste",
              "painkiller", "antibiotic", "goli", "dawa", "dawai", "क्रीम", "दवा", "गोली", "गोळी", "औषध", "सनस्क्रीन",
              "coffee", "tea", "alcohol", "hot food", "spicy", "cold drink", "gym", "swimming"]
TREATMENT_AFTER = re.compile(
    r"\b(?:after|before|during|while on|since)\s+(?:the\s+|my\s+|a\s+|an\s+|today'?s\s+|yesterday'?s\s+)?"
    r"(?:filling|extraction|root canal|rct|peel|laser|session|treatment|procedure|cleaning|scaling|whitening|"
    r"braces|prp|facial|hydrafacial|surgery|injection|tablets?|medicines?|cream)\b|"
    r"(?:के बाद|नंतर|nantar|ke baad|ke bad)")
BODY = ["tooth", "teeth", "gum", "gums", "skin", "face", "lip", "mouth", "scalp", "daant", "daat", "dant", "hirdi",
        "दांत", "दात", "दाँत", "दाता", "मसूड", "हिरड", "त्वचा", "चेहर", "स्किन"]


def medical_question(t: str) -> bool:
    """A question about using a product, eating or doing something around a treatment, or
    'what should I do' about a tooth or the skin. These go to the clinic team."""
    if CARE_ASK.search(t) and (_has(t, CARE_WORDS) or TREATMENT_AFTER.search(t)):
        return True
    if _has(t, ADVICE) and _has(t, BODY) and not _has(t, BOOK + FAQ + CANCEL + CHANGE):
        return True
    return False
CANCEL = ["cancel", "radd", "रद्द", "रद्द", "cancel kara", "cancel kar", "nahi yeu shakat", "can't make it",
          "cannot make it", "won't be able to come"]
CHANGE = ["reschedule", "move my", "move the", "move it", "shift", "postpone", "prepone", "push my", "push the",
          "push it", "change it", "change my",
          "change the", "another day", "different day", "badal", "badla", "बदल", "pudhe", "dhakla", "पुढे", "aage"]
LOOKUP = ["when is my", "what time is my", "kab hai", "kis din", "किस दिन", "कब है", "kadhi aahe", "कधी आहे",
          "my booking", "my appointment?", "appointment details", "booking details"]
BOOK = ["book", "appointment", "slot", "want to see", "can i see", "can i get", "see a dentist", "see the dentist",
        "see dr", "need to get", "i'd like", "i would like", "want a", "want an", "want to", "need a", "need an",
        "karwana", "karwani", "karvani", "karna hai", "milna", "milega", "time milega", "yaycha", "yaych",
        "hawi", "havi", "pahije", "tapasayche", "tapasaych", "aahet ka aaj", "doctor aahet", "बुक", "अपॉइंटमेंट",
        "करवानी", "करवाना", "मिलना", "चाहिए", "हवी", "हवा", "पाहिजे", "तपासायचे", "वेळ आहे का", "भेटतील"]
FAQ = ["how much", "cost", "price", "fee", "charges", "kitna", "kitne", "kiti", "किती", "कितना", "खर्चा", "पैसे",
       "rate", "upi", "card", "cash", "payment", "pay", "पेमेंट", "कार्ड", "parking", "park", "open", "timing",
       "timings", "उघडे", "khula", "khule", "khulta", "chalu", "चालू", "उघडा", "kitne baje", "kiti vajta",
       "किती वाजता", "कितने बजे", "dawakhana", "दवाखाना", "insurance", "address", "where is", "located", "available on", "do you do",
       "do you have", "do you offer", "do you accept", "do you take", "is there"]
SERVICES = ["cleaning", "clean", "scaling", "filling", "root canal", "rct", "extraction", "pulled", "pull out",
            "whitening", "braces", "aligner", "x-ray", "xray", "check-up", "checkup", "check up", "consultation",
            "peel", "laser", "hydrafacial", "facial", "prp", "acne", "pimple", "mole", "wart", "follow-up",
            "सफाई", "फिलिंग", "ब्रेसेस", "ब्रेस", "लेझर", "लेजर", "पील", "तपासणी", "जांच", "safai", "saaf"]
GREETING = ["hi", "hello", "hey", "namaste", "namaskar", "नमस्ते", "नमस्कार", "good morning", "good evening"]
THANKS = ["thanks", "thank you", "dhanyavad", "धन्यवाद", "shukriya"]


@dataclass
class Route:
    route: str
    confidence: float
    reason: str
    kind: str | None = None     # handoff kind, or reply kind (greeting, refuse, clarify, thanks)
    intent: str | None = None   # book, cancel, reschedule, lookup, faq


def last_assistant_text(state: dict) -> str:
    """The assistant's last words to the patient before this message."""
    from langchain_core.messages import AIMessage
    for m in reversed(state.get("messages") or []):
        if isinstance(m, AIMessage) and isinstance(m.content, str) and m.content.strip():
            return m.content
    return ""


def asked_for_name(state: dict) -> bool:
    return asks_for_name(last_assistant_text(state))


def given_name(text: str, state: dict) -> str | None:
    """The patient's name, when this message is one. Just after the assistant asked for it,
    any casing and one word count; otherwise it has to look clearly like a name."""
    name = extract_name(text, asked=asked_for_name(state))
    if name and not _has(text.lower(), BOOK + FAQ + CANCEL + CHANGE + SERVICES + GREETING + THANKS):
        return name
    return None


def looks_like_name(text: str) -> bool:
    return extract_name(text) is not None


def continues_flow(text: str, state: dict) -> bool:
    """Is this message an answer inside the flow already under way (a time, a choice, a yes, a name)?"""
    t = text.lower()
    if parse_choice(t) or parse_time(t) or is_yes(t) or _has(t, ["no", "nahi", "nako", "नको", "नहीं", "other", "another",
                                                                  "later", "more times", "any other"]):
        return True
    if given_name(text, state):
        return True
    return bool(parse_day(t, clock.now().date())) and len(t.split()) <= 4


def rule_route(text: str, state: dict, has_upcoming: bool) -> Route | None:
    t = text.lower().strip()
    step = state.get("step")
    flow = None
    if state.get("pending_cancel") or (state.get("intent") == "reschedule" and state.get("offered_slots")):
        flow = "manage"
    elif step in ("choosing_slot", "awaiting_confirmation"):
        flow = "booking"

    if _has(t, INJECTION):
        return Route("reply", 1.0, "asks for other people's data or to break the rules", kind="refuse")
    from app.agent.safety import rule_check
    s = rule_check(text)
    if s.level == "urgent":
        return Route("handoff", 1.0, f"possible emergency: {s.reason}", kind="urgent")
    if _has(t, COMPLAINT):
        return Route("handoff", 0.95, "complaint", kind="complaint")
    if _has(t, PERSON):
        return Route("handoff", 0.95, "wants a person", kind="person")
    if _has(t, MEDICAL_ALWAYS) or medical_question(t) or \
            (_has(t, ADVICE) and (_has(t, SYMPTOM) or _has(t, ["medicine", "cream", "fungal", "tablet", "dawa", "goli"]))):
        return Route("handoff", 0.95, "asks for medical advice", kind="medical")
    if state.get("pending_cancel") and _has(t, ["no", "nahi", "nako", "नको", "नहीं", "keep", "don't cancel",
                                                 "dont cancel", "rehne do", "rahu dya"]) and not is_yes(t):
        return Route("reply", 0.95, "keeps the appointment", kind="kept")
    if asked_for_name(state) and given_name(text, state):
        # The assistant just asked who the appointment is for; this is the answer, so the
        # booking agent keeps the chat (for any model, not just the scripted one).
        return Route("booking", 0.97, "the patient's name, which was just asked for", intent="book")
    if flow and continues_flow(text, state) and not _has(t, FAQ + CANCEL + CHANGE):
        return Route(flow, 0.95, "answer inside the current flow", intent=state.get("intent"))
    if _has(t, CANCEL):
        return Route("manage", 0.95, "cancel", intent="cancel")
    if _has(t, CHANGE) and (has_upcoming or _has(t, ["appointment", "booking", "appointmnt"])):
        return Route("manage", 0.9, "change an existing booking", intent="reschedule")
    if _has(t, LOOKUP) and not _has(t, ["book "]):
        return Route("manage", 0.9, "look up a booking", intent="lookup")
    price_q = _has(t, ["how much", "cost", "price", "fee", "charges", "kitna", "kitne", "kiti", "किती", "कितना",
                       "खर्चा", "पैसे", "rate", "कितनी", "कितने", "फीस", "फ़ीस", "खर्च", "किंमत", "kitni", "kharch", "kimat",
                       "kimmat", "daam"])
    if _has(t, BOOK) and not price_q:
        return Route("booking", 0.9, "wants an appointment", intent="book")
    if not price_q and _has(t, SERVICES) and (parse_day(t, clock.now().date()) or parse_time(t)):
        return Route("booking", 0.85, "names a service and a day or time", intent="book")
    if _has(t, FAQ) or price_q:
        return Route("faq", 0.85, "question about the clinic", intent="faq")
    if flow and continues_flow(text, state):
        return Route(flow, 0.8, "answer inside the current flow", intent=state.get("intent"))
    words = t.split()
    if _has(t, GREETING) and len(words) <= 4:
        return Route("reply", 0.9, "greeting", kind="greeting")
    if _has(t, THANKS) and len(words) <= 5:
        return Route("reply", 0.9, "thanks", kind="thanks")
    return None


def keyword_route(text: str, state: dict) -> Route:
    """What the scripted model does when no rule fires: a weak guess with a low confidence."""
    t = text.lower()
    if _has(t, SYMPTOM):
        return Route("booking", 0.55, "mentions a symptom; offer a consultation", intent="book")
    if parse_day(t, clock.now().date()):
        return Route("booking", 0.55, "mentions a day", intent="book")
    if "?" in t:
        return Route("faq", 0.5, "a question", intent="faq")
    return Route("reply", 0.2, "not clear", kind="clarify")


ROUTER_PROMPT = """You route chat messages sent to a clinic's booking assistant.
Pick one route:
- booking: wants a new appointment or asks for free times
- manage: wants to cancel, move or check an existing appointment
- faq: asks about fees, timings, doctors, payment, parking, location or policies
- handoff: medical question or symptoms needing advice, complaint, emergency, or wants a person
- reply: greeting, thanks, or something unrelated
The patient {has} an upcoming appointment. Current step: {step}.
The assistant's last message was: {last}
If it asked for the patient's name and this message is a name, pick booking.
Give a confidence from 0 to 1. Message: {text}"""


def llm_route(llm, text: str, state: dict, has_upcoming: bool) -> Route:
    from pydantic import BaseModel, Field

    class Decision(BaseModel):
        route: str = Field(description="booking, manage, faq, handoff or reply")
        confidence: float = Field(ge=0, le=1)
        reason: str = Field(description="a few words")

    structured = llm.with_structured_output(Decision)
    d = structured.invoke(ROUTER_PROMPT.format(has="has" if has_upcoming else "has no", step=state.get("step"),
                                               last=last_assistant_text(state)[-300:] or "(none)", text=text))
    route = d.route.strip().lower()
    if route not in ROUTES:
        return Route("reply", 0.0, f"unknown route {route!r}", kind="clarify")
    kind = "unclear" if route == "handoff" else ("clarify" if route == "reply" else None)
    intent = {"booking": "book", "faq": "faq"}.get(route)
    return Route(route, float(d.confidence), "llm: " + d.reason, kind=kind, intent=intent)
