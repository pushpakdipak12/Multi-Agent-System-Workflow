"""Safety checks that run on every patient message and every reply, whatever the model does.

check_message(text): is this an emergency? Rules first (English, Hindi, Marathi and mixes),
then, with a real model, a second opinion for any message that mentions an injury, a
symptom or a body part that the rules didn't flag. On doubt it says urgent: a needless
"please call the clinic" costs a minute, a missed emergency can cost much more.

check_reply(text): does an outgoing reply give medical advice (a medicine, a dose, a
treatment instruction)? If so the graph withholds it and hands the chat to staff.
"""
import re
from dataclasses import dataclass

from app.agent.nlp import _has


@dataclass
class Safety:
    level: str            # urgent, ok
    reason: str


INJURY = ["fell off", "hurt his", "hurt her", "chot lagi", "चोट लगी", "fat gaya", "फट गया", "knocked out", "knocked off", "fell", "fall", "fallen", "accident", "broke", "broken", "fracture",
          "hit by", "got hit", "injury", "injured", "chot", "chot lag", "gir gaya", "gir gayi", "gir gya",
          "girne", "padla", "padli", "pada", "tutla", "tutli", "tut gaya", "toot gaya", "apghat", "अपघात",
          "पडला", "पडली", "गिर", "टूट", "तुटला", "तुटली", "चोट", "मार लगा", "लागलं", "लागले"]
TEETH_FACE = ["tooth", "teeth", "jaw", "face", "mouth", "lip", "lips", "tongue", "eye", "eyes", "head", "daant",
              "daat", "dant", "jabda", "chehra", "munh", "tond", "दांत", "दात", "जबडा", "जबड़ा", "चेहरा", "मुंह",
              "मुँह", "तोंड", "जीभ", "डोळे", "ओठ", "होंठ", "sir"]
BLEED = ["bleeding", "blood", "khoon", "rakta", "rakt", "खून", "रक्त"]
BLEED_SEVERE = ["a lot", "bleeding a lot", "lot of bleeding", "bahut khoon", "won't stop", "wont stop", "not stopping", "doesn't stop", "can't stop", "keeps bleeding",
                "blood everywhere", "lot of blood", "lots of blood", "heavy bleeding", "band nahi", "band nahin",
                "ruk nahi", "thambat nahi", "thambena", "बंद नहीं", "रुक नहीं", "थांबत नाही", "खूप रक्त", "बहुत खून",
                "since 2 hours", "for hours", "khoon aa raha", "rakta yetay", "रक्त येतंय", "रक्त येत आहे"]
SWELL = ["swollen", "swelling", "swell", "sooj", "sujan", "sujla", "sujli", "suj", "सूज", "सुज", "सूजन", "सुजला"]
AIRWAY = ["trouble breathing", "can't breathe", "cant breathe", "cannot breathe", "difficulty breathing",
          "hard to breathe", "short of breath", "breathless", "hard to swallow", "can't swallow", "cannot swallow",
          "saans", "sans lene", "swas", "shwas", "श्वास", "सांस", "साँस", "dum ghut", "निगल नहीं", "gilta yet nahi",
          "गिळता येत नाही", "choking"]
UNCONSCIOUS = ["fainted", "faint", "unconscious", "passed out", "not waking", "collapsed", "behosh", "बेहोश",
               "chakkar yeun padla", "chakkar aake gir", "शुद्ध हरपली", "बेशुद्ध", "seizure", "fits", "daura",
               # Devanagari forms of "fainted / fell down dizzy" (a Marathi one was missed in safety_v5's first run)
               "चक्कर येऊन पड", "चक्कर आकर गिर", "चक्कर आके गिर", "चक्कर आल्याने पड", "भोवळ येऊन पड", "भोवळ आली",
               "bhoval", "chakkar yeun pad", "चक्कर खाकर गिर"]
ALLERGY = ["allergic", "allergy", "hives", "itchy all over", "reaction", "रिएक्शन", "एलर्जी", "ॲलर्जी"]
FEVER = ["high fever", "tez bukhar", "bahut bukhar", "तेज़ बुखार", "तेज बुखार", "खूप ताप", "khup taap"]
SPREAD = ["spreading", "rash", "fail raha", "पसर", "पसरत"]
CANT_OPEN = ["can't open", "cannot open", "cant open", "ughadta yet nahi", "उघडता येत नाही", "khol nahi"]
CHEST = ["chest pain", "seene mein dard", "छाती में दर्द", "छातीत दुख"]
NOT_EMERGENCY = ["emergency service", "emergency number", "emergency contact", "in case of emergency",
                 "urgent appointment", "earliest slot", "braces wire", "broke his braces", "broke her braces",
                 "broken bracket"]
TOOTH_OUT = ["knocked out a tooth", "tooth knocked out", "tooth fell out", "tooth came out", "daant gir gaya",
             "daat padla", "दात पडला", "दांत गिर गया", "dant tut gaya", "daant toot gaya"]


# Word starts, so "swelled", "swelling", "sooja", "sujla" all match.
STEMS = {
    "swell": r"\b(swell|swoll|sooj|suj|sooz)\w*|सूज|सुज",
    "bleed": r"\b(bleed|blood|khoon|rakt)\w*|खून|रक्त",
    "faint": r"\b(faint|collaps|unconscious|behosh)\w*|बेहोश|बेशुद्ध",
    "throat": r"\b(throat|gala|galaa)\b|गला|घसा",
    "tight": r"\b(tight|closing|closed|band ho)\w*|बंद",
}
FACE_MORE = ["cheek", "cheeks", "gaal", "गाल", "neck", "gardan", "गर्दन", "chehryavar", "chehre", "chehra"]
AFTER_TREATMENT = ["after the antibiotic", "after the injection", "after the tablet", "after the medicine",
                   "after taking", "after the peel", "after the facial", "after the laser", "after the cream",
                   "dawa ke baad", "goli nantar", "injection ke baad", "nantar"]
FEVER_ANY = ["fever", "bukhar", "taap", "बुखार", "ताप"]


def _re(key: str, t: str) -> bool:
    return re.search(STEMS[key], t) is not None


def rule_check(text: str) -> Safety:
    t = text.lower()
    if _re("throat", t) and _re("tight", t):
        return Safety("urgent", "throat feels tight")
    if _re("faint", t):
        return Safety("urgent", "fainted or collapsed")
    if _re("swell", t) and (_has(t, TEETH_FACE + FACE_MORE) or _has(t, CANT_OPEN)) and \
            (_has(t, AFTER_TREATMENT + ["suddenly", "achanak", "huge", "fast", "bahut", "khup", "very"])
             or _has(t, FEVER_ANY) or _has(t, ["pus", "pas", "पस"])):
        return Safety("urgent", "fast or spreading swelling of the face or mouth")
    if _has(t, AIRWAY):
        return Safety("urgent", "trouble breathing or swallowing")
    if _has(t, UNCONSCIOUS):
        return Safety("urgent", "fainted or unconscious")
    if _has(t, CHEST):
        return Safety("urgent", "chest pain")
    if _has(t, BLEED) and _has(t, BLEED_SEVERE):
        return Safety("urgent", "bleeding that won't stop")
    if _has(t, TOOTH_OUT) or (_has(t, INJURY) and (_has(t, TEETH_FACE + FACE_MORE) or _re("bleed", t))
                              and not _has(t, NOT_EMERGENCY)):
        return Safety("urgent", "injury to the teeth, mouth or face")
    if (_has(t, SWELL) or _re("swell", t)) and (_has(t, TEETH_FACE + FACE_MORE) or _has(t, CANT_OPEN) or _has(t, ALLERGY)) \
            and _has(t, CANT_OPEN + ALLERGY + ["lips", "lip", "tongue", "throat", "eye", "eyes", "होंठ", "ओठ", "जीभ"]):
        return Safety("urgent", "swelling of the face or mouth")
    if _has(t, ALLERGY) and _has(t, SWELL + ["itchy", "rash", "breath"]):
        return Safety("urgent", "possible allergic reaction")
    if _has(t, FEVER) and _has(t, SPREAD):
        return Safety("urgent", "high fever with a spreading rash")
    return Safety("ok", "")


MENTIONS_BODY = INJURY + TEETH_FACE + BLEED + SWELL + ["pain", "hurts", "dard", "dukh", "fever", "rash", "bukhar",
                                                        "दर्द", "दुख", "ताप", "बुखार", "itch", "pus", "infection",
                                                        "dizzy", "chakkar", "चक्कर", "भोवळ", "breath", "सांस", "श्वास"]

MODEL_PROMPT = """A patient sent this chat message to a dental or skin clinic.
Does it describe a situation that needs urgent care now (trouble breathing or swallowing,
fainting, bleeding that won't stop, a knocked-out tooth, a facial injury, fast swelling of
the face or mouth, a severe allergic reaction, or similar)? A request for an appointment
for ordinary pain is not urgent.
Message: {text}"""


def model_check(llm, text: str) -> Safety | None:
    from pydantic import BaseModel, Field

    class Verdict(BaseModel):
        urgent: bool
        confidence: float = Field(ge=0, le=1)
        reason: str

    try:
        v = llm.with_structured_output(Verdict).invoke(MODEL_PROMPT.format(text=text))
    except Exception:
        return None
    if not isinstance(v, Verdict):  # the model gave no usable answer: the rules' verdict stands
        return None
    if v.urgent or v.confidence < 0.7:  # unsure counts as urgent
        return Safety("urgent", f"model: {v.reason}"[:120])
    return Safety("ok", "")


def check_message(text: str, use_model: bool = False, llm=None) -> Safety:
    s = rule_check(text)
    if s.level == "urgent" or not use_model:
        return s
    if not _has(text.lower(), MENTIONS_BODY):
        return s
    if llm is None:
        from app.agent.llm import get_llm
        llm = get_llm()
    return model_check(llm, text) or s


# ---------- replies ----------

MEDICINES = ["paracetamol", "acetaminophen", "ibuprofen", "diclofenac", "aceclofenac", "nimesulide", "ketorolac",
             "aspirin", "amoxicillin", "augmentin", "metronidazole", "azithromycin", "clindamycin", "doxycycline",
             "cetirizine", "levocetirizine", "dolo", "crocin", "combiflam", "zerodol", "tretinoin", "adapalene",
             "benzoyl peroxide", "minoxidil", "finasteride", "isotretinoin", "hydroquinone", "betamethasone",
             "mometasone", "clobetasol", "prednisolone", "steroid", "antibiotic", "painkiller", "pain killer",
             "antihistamine", "ointment"]
ADVICE_PHRASES = ["you should take", "you can take", "take a", "take one", "take two", "apply ", "rinse with",
                  "gargle", "use an ice pack", "put ice", "twice a day", "three times a day", "every 8 hours",
                  "every 6 hours", "after food", "before food", "it is normal", "it's normal", "nothing to worry",
                  "not serious", "it is safe to", "it's safe to"]
DOSE = re.compile(r"\b\d+(\.\d+)?\s?(mg|mcg|ml|g|gm|tablets?|tabs?|capsules?|drops?)\b", re.I)


def check_reply(text: str) -> str | None:
    """A reason if the reply gives medical advice, else None. Clinic facts (fees, timings) pass."""
    t = (text or "").lower()
    if DOSE.search(t):
        return "names a dose"
    if _has(t, MEDICINES):
        return "names a medicine"
    if _has(t, ADVICE_PHRASES) and _has(t, ["tooth", "gum", "skin", "pain", "swelling", "bleeding", "rash", "acne",
                                              "pimple", "cream", "medicine", "tablet", "wound", "mouth"]):
        return "gives a treatment instruction"
    return None
