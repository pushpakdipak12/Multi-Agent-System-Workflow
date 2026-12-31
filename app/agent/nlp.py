"""Small, deterministic text helpers shared by the tools and the scripted test model.

They cover English, Hinglish, Marathi-English and a little Hindi/Marathi script.
They don't replace the LLM: the tools use them only to read dates the model
passes in words, and to check that a patient really said yes.
"""
import re
from datetime import date, timedelta

WEEKDAYS = {
    0: ["monday", "mon", "somvar", "somvari", "सोमवार", "सोमवारी"],
    1: ["tuesday", "tue", "mangalvar", "mangalvari", "मंगलवार", "मंगळवारी"],
    2: ["wednesday", "wed", "budhvar", "budhvari", "बुधवार", "बुधवारी"],
    3: ["thursday", "thu", "guruvar", "guruvari", "गुरुवार", "गुरुवारी"],
    4: ["friday", "fri", "shukravar", "shukravari", "शुक्रवार", "शुक्रवारी"],
    5: ["saturday", "sat", "shanivar", "shanivari", "शनिवार", "शनिवारी"],
    6: ["sunday", "sun", "ravivar", "ravivari", "रविवार", "रविवारी"],
}
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                            "august", "september", "october", "november", "december"])}
TODAY = ["today", "aaj", "aj", "आज", "aaj shaam"]
TOMORROW = ["tomorrow", "tmrw", "kal", "udya", "उद्या", "कल"]

YES = ["yes", "yeah", "yep", "ok", "okay", "confirm", "sure", "go ahead", "book it", "done", "haan", "han", "ha ",
       "ho", "hoy", "chalel", "theek", "thik", "barobar", "please do", "हाँ", "हां", "हो", "ठीक", "चालेल", "जी"]
NO = ["no", "nahi", "nako", "नहीं", "नको", "don't", "dont", "not now", "wait"]

MORNING = ["morning", "mornings", "subah", "sakali", "sakaali", "सुबह", "सकाळी"]
AFTERNOON = ["afternoon", "afternoons", "dopahar", "dupari", "दोपहर", "दुपारी"]
EVENING = ["evening", "evenings", "shaam", "sham", "sandhyakali", "sandhyakaali", "संध्याकाळी", "शाम", "night", "raat"]


def _has(text: str, words) -> bool:
    t = f" {text.lower()} "
    for w in words:
        if re.search(r"[a-z]", w):
            if re.search(rf"(?<![a-z]){re.escape(w.strip())}(?![a-z])", t):
                return True
        elif w in t:
            return True
    return False


def is_yes(text: str) -> bool:
    t = text.lower()
    if _has(t, NO) and not _has(t, ["yes", "haan", "ho", "हो", "हाँ"]):
        return False
    return _has(t, YES)


def parse_day(text: str, today: date) -> date | None:
    """'today', 'kal', 'udya', 'next friday', 'Saturday', '1 January', '2027-01-01' -> a date."""
    t = text.lower().strip()
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(january|february|march|april|may|june|july|august|september|"
                  r"october|november|december)\b", t) or re.search(
        r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(\d{1,2})\b", t)
    if m:
        a, b = m[1], m[2]
        day, month = (int(a), MONTHS[b]) if a.isdigit() else (int(b), MONTHS[a])
        year = today.year if (month, day) >= (today.month, today.day) else today.year + 1
        return date(year, month, day)
    # Every relative day and weekday mentioned, by position; the last one wins, so
    # "I can't come tomorrow, can we do Thursday" means Thursday and
    # "from Thursday to Saturday" means Saturday.
    found = _day_mentions(t, today)
    if found:
        return max(found)[1]
    return None


DAY_AFTER = ["day after tomorrow", "parso", "parva", "परवा"]
NEXT_WEEK = ["next week", "agle hafte", "pudhchya athavdyat"]


def _spans(t: str, words) -> list[tuple[int, int]]:
    out = []
    for w in words:
        pat = rf"(?<![a-z]){re.escape(w)}(?![a-z])" if re.search(r"[a-z]", w) else re.escape(w)
        out += [(m.start(), m.end()) for m in re.finditer(pat, t)]
    return out


def _weekday_mentions(t: str, today: date) -> list[tuple[int, date]]:
    found = []
    for wd, names in WEEKDAYS.items():
        for a, _ in _spans(t, names):
            ahead = (wd - today.weekday()) % 7
            found.append((a, today + timedelta(days=ahead or 7)))  # "Monday" said on a Monday means next Monday
    return found


def _day_mentions(t: str, today: date) -> list[tuple[int, date]]:
    after = _spans(t, DAY_AFTER)
    inside = lambda a: any(x <= a < y for x, y in after)
    found = [(a, today + timedelta(days=2)) for a, _ in after]
    found += [(a, today + timedelta(days=1)) for a, _ in _spans(t, TOMORROW) if not inside(a)]
    found += [(a, today) for a, _ in _spans(t, TODAY)]
    found += _weekday_mentions(t, today)
    if not found:  # "Saturday next week" is still that Saturday
        found = [(a, today + timedelta(days=7)) for a, _ in _spans(t, NEXT_WEEK)]
    return found


def named_day(text: str, today: date) -> date | None:
    """The one calendar day a patient's message names by weekday or date ("Saturday",
    "shanivari", "2 January"), or None when it names none or more than one.

    Used to check the day a model passes: models are good at words and bad at
    calendar sums ("Saturday" came back as a Thursday's date in a real run)."""
    t = text.lower()
    days = {d for _, d in _weekday_mentions(t, today)}
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        days.add(date(int(m[1]), int(m[2]), int(m[3])))
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(january|february|march|april|may|june|july|august|"
                         r"september|october|november|december)\b", t):
        day, month = int(m[1]), MONTHS[m[2]]
        days.add(date(today.year if (month, day) >= (today.month, today.day) else today.year + 1, month, day))
    return days.pop() if len(days) == 1 else None


def part_of_day(text: str) -> tuple[str | None, str | None]:
    """-> (after, before) as HH:MM."""
    t = text.lower()
    m = re.search(r"(?:after|ke baad|nantar)\s*(\d{1,2})|(\d{1,2})\s*(?:baje|vajta|pm)?\s*(?:ke baad|nantar|ke bad)", t)
    if m:
        h = int(m[1] or m[2])
        h = h + 12 if h < 9 else h
        return f"{h:02d}:00", None
    if _has(t, EVENING):
        return "17:00", None
    if _has(t, AFTERNOON):
        return "14:00", None
    if _has(t, MORNING):
        return None, "14:00"
    return None, None


MARATHI_TIMES = {"साडेसहा": (18, 30), "साडेपाच": (17, 30), "साडेसात": (19, 30), "साडेदहा": (10, 30),
                 "साडेअकरा": (11, 30), "sadesaha": (18, 30), "sadepach": (17, 30), "sadesat": (19, 30)}


def parse_time(text: str, evening_hint: bool = False) -> tuple[int, int] | None:
    """'6 pm', '7 baje', '11:30', '10:30 वाला', 'साडेसहा', '11 vajta' -> (hour, minute) on a 24h clock."""
    t = text.lower()
    for k, v in MARATHI_TIMES.items():
        if k in t:
            return v
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm)?", t) or re.search(
        r"\b(\d{1,2})\s*(am|pm|baje|vajta|vajata|o'?clock|वाजता|बजे)", t) or re.search(
        r"\b(?:at|@)\s*(\d{1,2})(?![\d:])()", t)
    if not m:
        return None
    h = int(m[1])
    mins = int(m[2]) if m.lastindex and m.lastindex >= 2 and m[2] and m[2].isdigit() else 0
    suffix = m[m.lastindex] if m.lastindex else ""
    if suffix == "pm" and h < 12:
        h += 12
    elif suffix != "am" and (h < 9 or (evening_hint and h == 9)):
        h += 12  # "6", "7 baje": the clinics are closed at 6 AM, so it means evening
    return h, mins


ORDINALS = {1: ["first", "1st", "pehla", "pahila", "पहिला", "पहला"], 2: ["second", "2nd", "dusra", "dusara", "दुसरा"],
            3: ["third", "3rd", "teesra", "tisra"], 4: ["fourth", "4th"]}


def parse_choice(text: str) -> int | None:
    """'the first one', 'option 2', '2' -> 1-based index."""
    t = text.lower().strip()
    if re.fullmatch(r"\(?\d{1,2}\)?\.?", t):
        return int(re.sub(r"\D", "", t))
    m = re.search(r"(?:option|number|no\.?)\s*(\d{1,2})", t)
    if m:
        return int(m[1])
    for n, words in ORDINALS.items():
        if _has(t, words):
            return n
    return None


# The patient's name. When the assistant has just asked for it, any casing and a single
# word count ("rahul goa", "RAHUL", "राहुल गोवा"); otherwise only Title Case or Devanagari
# with 2 to 4 words, so ordinary messages aren't mistaken for names.
_ASKS_NAME = re.compile(r"(full name|your name|patient'?s name|patient name|\bname\b\s*\?|\bnaam\b|\bnav\b|"
                        r"नाम|नाव)", re.I)
_NAME_PREFIX = re.compile(r"^(?:(?:my|patient'?s|the patient'?s|his|her) name is|name is|name\s*[:\-]|naam\s*[:\-]|"
                          r"i am|i'm|im|this is|it'?s|mera naam|mera nam|mera name|maza nav|maza naav|majha nav|"
                          r"majhe nav|maze nav|maz nav|naav|nav|naam|माझे नाव|माझं नाव|माझे नाव आहे|मेरा नाम|नाम|नाव)"
                          r"\s+", re.I)
_NAME_SUFFIX = re.compile(r"\s+(?:hai|he|aahe|ahe|ji|है|आहे|जी)$", re.I)
_NOT_NAMES = {"ok", "okay", "okk", "yes", "no", "hi", "hello", "hey", "thanks", "thank", "sorry", "what", "why",
              "when", "how", "please", "later", "wait", "more", "other", "another", "time", "times", "slot", "which",
              "help", "hmm", "huh", "sure", "fine", "done", "nothing", "none", "same", "me", "myself", "the", "a",
              "an", "it", "this", "that", "and", "or", "for", "pm", "am", "dr", "doctor", "booking", "appointment",
              "any", "some", "show", "see", "give", "need", "want",
              "हो", "हाँ", "हां", "ठीक", "चालेल", "नहीं", "नको", "नाही", "हाय", "धन्यवाद"}
# Common Maharashtrian surnames that are also English words: fine after a first name ("Asha More").
_SURNAME_WORDS = {"more"}


def asks_for_name(text: str) -> bool:
    """Did this assistant message ask for the patient's name?"""
    return bool(text) and bool(_ASKS_NAME.search(text))


def extract_name(text: str, asked: bool = False) -> str | None:
    s = text.strip().strip(".!,")
    s = _NAME_SUFFIX.sub("", _NAME_PREFIX.sub("", s)).strip().strip(".!,")
    toks = s.split()
    if not (1 if asked else 2) <= len(toks) <= 4:
        return None
    if asked:
        latin = all(re.fullmatch(r"[A-Za-z][A-Za-z'.\-]*", w) for w in toks)
    else:
        latin = all(re.fullmatch(r"[A-Z][a-z]+", w) for w in toks)
    deva = all(re.fullmatch(r"[\u0900-\u097F]+", w) for w in toks)
    if not (latin or deva) or any(w.lower().strip(".") in _NOT_NAMES - (_SURNAME_WORDS if i else set())
                                   for i, w in enumerate(toks)):
        return None
    low = s.lower()
    if latin and (is_yes(low) or _has(low, NO)):
        return None
    if parse_time(low) or parse_choice(low) or parse_day(low, date.today()):
        return None
    return s


def tidy_name(name: str | None) -> str | None:
    """'rahul goa', 'Rahul goa' or 'RAHUL GOA' -> 'Rahul Goa'. A word typed with its own
    capitals ('McKenzie', "D'Souza") and names in other scripts stay as typed."""
    if not name:
        return name

    def word(w: str) -> str:
        if re.fullmatch(r"[a-z'.\-]+", w) or (len(w) > 1 and re.fullmatch(r"[A-Z'.\-]+", w)):
            return w[:1].upper() + w[1:].lower()
        return w
    return " ".join(word(w) for w in name.split())
