"""Is an FAQ answer supported by the clinic text it cites?

Two checks, both offline and repeatable:
- numbers: every number in the answer (a fee, a time, a count) appears in the cited text.
  A wrong price is the error that costs a clinic most, so this one must pass.
- support: the share of the answer's key words found in the cited text. Only used for
  English answers; a Hindi or Marathi answer to English text would score low unfairly.

With a real model, judge() asks the model whether every claim is supported. A model
judging its own family's answers is lenient, so the offline checks stay the gate.
"""
import re

from app.agent import rag

SOURCE_LINE = re.compile(r"\n?\(Source:.*?\)\s*$", re.S)
NUM = re.compile(r"[0-9][0-9,]*(?:\.[0-9]+)?")
SUPPORT_MIN = 0.5


CITE = re.compile(r"\s*\[\d+\]")


def answer_body(reply: str) -> str:
    """The answer without the source line, the 'back to your booking' line and citation marks.
    A mark like [1] is not a fact: counting it as the number 1 made every cited answer
    'not grounded' in the first real Groq run."""
    text = reply.split("\n\n")[0]
    return CITE.sub("", SOURCE_LINE.sub("", text)).strip()


DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")  # a Hindi or Marathi answer may write १,२००


def _numbers(text: str) -> set[str]:
    out = set()
    for n in NUM.findall(text.translate(DIGITS)):
        n = n.replace(",", "").rstrip(".")
        if n and n not in ("0",):
            out.add(n.lstrip("0") or "0")
    return out


def cited_text(clinic_id: str, chunk_ids: list[str]) -> str:
    chunks = {c.id: c for c in rag.faq_index()._clinic_chunks(clinic_id)}
    return "\n".join(chunks[i].text for i in chunk_ids if i in chunks)


def score(answer: str, source: str, language: str = "en") -> dict:
    body = answer_body(answer)
    have = _numbers(source.replace(",", ""))
    nums = _numbers(body)
    # Times like "1:00" give "1" and "00"; check the hour and minutes against the text too.
    missing = sorted(n for n in nums if n not in have)
    support = rag.coverage(rag.key_terms(body), source) if body else 0.0
    english = language == "en"
    grounded = bool(source) and not missing and (support >= SUPPORT_MIN or not english)
    return {"grounded": grounded, "numbers_ok": not missing, "missing_numbers": missing,
            "support": round(support, 3), "support_checked": english}


JUDGE_PROMPT = """You check a clinic assistant's answer against the clinic's own text.
Answer "yes" only if every fact in the ANSWER (fees, times, rules, names) is stated in the TEXT.
TEXT:
{source}
ANSWER:
{answer}"""


def judge(llm, answer: str, source: str) -> bool | None:
    """The model's verdict, or None if it couldn't give one."""
    from pydantic import BaseModel

    class Verdict(BaseModel):
        supported: bool
        reason: str

    try:
        v = llm.with_structured_output(Verdict).invoke(JUDGE_PROMPT.format(source=source, answer=answer_body(answer)))
        return bool(v.supported)
    except Exception:
        return None
