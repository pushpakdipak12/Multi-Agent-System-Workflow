"""A reply must never say a booking was cancelled, moved or confirmed unless a tool did it.

In the first real Groq run the model asked "cancel it?" in its own words, the patient
said yes, cancel_booking refused (it had not asked yet) and the model still wrote
"Your appointment ... has been cancelled". The booking was still there. This check
runs on every booking-agent and bookings-agent reply, whatever the model is, and
swaps a false claim for a true message.
"""
import json
import logging
import re

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

log = logging.getLogger("clinic.claims")

CLAIMS = {
    "cancel": [r"\bcancell?ed\b", r"\bcancel (?:kar|ho) (?:di|diya|diye|gaya|gayi|gai)\b", r"\bcancel (?:keli|kela|kele|zali|jhali|zala)\b",
               "रद्द कर दी", "रद्द कर दिया", "रद्द हो गई", "रद्द हो गया", "कैंसल कर दी", "कैंसल कर दिया", "कैंसल हो गई",
               "रद्द केली", "रद्द केले", "रद्द केला", "रद्द झाली", "रद्द झाले", "रद्द झाला"],
    "reschedule": [r"\brescheduled\b", r"\bmoved (?:it )?to\b", r"\bis now on\b", r"\bnow on (?:mon|tue|wed|thu|fri|sat|sun)",
                   r"\bshifted (?:it )?to\b", r"\bshift (?:kar|ho) (?:di|diya|gaya|gayi)\b", "बदल दी", "बदल दिया",
                   "शिफ्ट कर दी", "शिफ्ट कर दिया", "बदलली", "बदलला", "हलवली"],
    "confirm": [r"\b(?:is|are|now|been) confirmed\b", r"\bbooking confirmed\b", r"\bappointment confirmed\b",
                r"\bhas been booked\b", r"\byou(?:'re| are) booked\b", r"\bconfirm(?:ed)? (?:ho gaya|ho gayi|zala|zali)\b",
                "कन्फर्म हो गई", "कन्फर्म हो गया", "बुक हो गई", "बुक हो गया", "निश्चित झाली", "बुक झाली", "कन्फर्म झाली"],
}
TOOL_FOR = {"cancel": "cancel_booking", "reschedule": "reschedule_booking", "confirm": "confirm_booking"}
NEGATION = re.compile(r"\b(?:not|cannot|unable|couldn't|could not|can't|isn't|wasn't|hasn't|haven't|nahi|nahin|nai)\b|"
                      r"n't\b|नहीं|नही|नाही")

SAY = {
    "ask_cancel": {"en": "Just to check: should I cancel your {service} on {when}? Reply yes to cancel it.",
                   "hi": "पक्का कर लूँ: क्या आपकी {when} की {service} अपॉइंटमेंट रद्द कर दूँ? रद्द करने के लिए हाँ लिखें।",
                   "mr": "खात्री करतो: तुमची {when} ची {service} अपॉइंटमेंट रद्द करू का? रद्द करण्यासाठी हो लिहा.",
                   "hinglish": "Confirm kar loon: kya aapki {when} wali {service} appointment cancel kar doon? Cancel ke liye haan likhiye.",
                   "mr-en": "Confirm karto: tumchi {when} chi {service} appointment cancel karu ka? Cancel sathi ho liha."},
    "not_done": {"en": "Sorry, that didn't go through, so nothing has changed yet. Shall I try again?",
                 "hi": "माफ़ कीजिए, यह पूरा नहीं हुआ, इसलिए अभी कुछ नहीं बदला है। क्या मैं फिर से कोशिश करूँ?",
                 "mr": "माफ करा, हे पूर्ण झाले नाही, त्यामुळे अजून काहीही बदललेले नाही. पुन्हा प्रयत्न करू का?",
                 "hinglish": "Sorry, yeh ho nahi paaya, isliye abhi kuch nahi badla hai. Phir se try karoon?",
                 "mr-en": "Sorry, he zala nahi, tyamule ajun kahi badlela nahi. Parat try karu ka?"},
}


def _say(key: str, lang: str | None, **kw) -> str:
    opts = SAY[key]
    return (opts.get(lang or "en") or opts["en"]).format(**kw)


def claims_in(text: str) -> set[str]:
    """Which writes a reply says happened: sentences with a negation or ending in '?' don't count."""
    out = set()
    for sent in re.split(r"(?<=[.!?।])\s+|\n+", text or ""):
        s = sent.strip().lower()
        if not s or s.endswith("?") or NEGATION.search(s):
            continue
        for kind, pats in CLAIMS.items():
            if any(re.search(p, s) if re.search(r"[a-z\\]", p) else p in s for p in pats):
                out.add(kind)
    return out


def _this_turn(messages: list) -> list:
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], HumanMessage):
            return messages[i + 1:]
    return list(messages)


def _ok(m: ToolMessage) -> bool:
    try:
        return bool(json.loads(m.content).get("ok"))
    except Exception:
        return False


def done(kind: str, state: dict, turn: list) -> bool:
    if any(isinstance(m, ToolMessage) and m.name == TOOL_FOR[kind] and _ok(m) for m in turn):
        return True
    # Done in an earlier message of this chat (tools set these only after a real write).
    return {"cancel": state.get("booking_status") == "cancelled",
            "reschedule": state.get("step") == "rescheduled",
            "confirm": state.get("booking_status") == "confirmed"}[kind]


def check(state: dict) -> dict:
    """Graph node: replace the last reply if it claims a write that didn't happen."""
    msgs = state.get("messages") or []
    last = msgs[-1] if msgs else None
    if not isinstance(last, AIMessage) or last.tool_calls or not isinstance(last.content, str):
        return {}
    turn = _this_turn(msgs)
    false = sorted(k for k in claims_in(last.content) if not done(k, state, turn))
    if not false:
        return {}
    lang = state.get("language")
    pending = state.get("pending_cancel")
    b = next((x for x in state.get("my_bookings") or [] if x.get("booking_id") == pending), None)
    if "cancel" in false and b:
        text = _say("ask_cancel", lang, service=b["service"], when=b["when"])
    else:
        text = _say("not_done", lang)
    log.warning("reply claimed %s without the write; replaced", ",".join(false))
    return {"messages": [AIMessage(content=text, id=last.id, name=last.name)],
            "blocked_claims": (state.get("blocked_claims") or 0) + 1}
