"""Every outgoing WhatsApp message goes through deliver(), from the webhook worker and the
reminder scheduler alike:

1. Work out the clinic's Twilio number (or use the one the patient wrote to).
2. Turn the message into Twilio's fields; buttons become a quick-reply template when
   TWILIO_BUTTONS_CONTENT_SID is set, numbered text otherwise.
3. If Twilio refuses the quick-reply template, send the numbered text instead.
4. Remember the buttons offered, so the patient's next "1" or "Confirm" counts as a tap.
   The choices live in the database, so a reminder sent by a separate scheduler process works too.
"""
import json
import logging
import re
from datetime import timedelta

from app import clock
from app.db import session_scope
from app.models import PendingChoice
from app.whatsapp import config
from app.whatsapp.render import as_text, choices_of, to_twilio
from app.whatsapp.sender import SendError

log = logging.getLogger("whatsapp")
CHOICE_TTL = timedelta(hours=24)
_DEVANAGARI = str.maketrans("०१२३४५६७८९", "0123456789")


class NoNumber(Exception):
    """The clinic has no Twilio WhatsApp number in TWILIO_WHATSAPP_NUMBERS."""


def remember_choices(clinic_id: str, phone: str, choices: list[tuple[str, str]], session=None) -> None:
    """Pass session when already inside one (SQLite allows one writer at a time)."""
    if session is None:
        with session_scope() as s:
            return remember_choices(clinic_id, phone, choices, s)
    row = session.get(PendingChoice, (clinic_id, phone))
    if not choices:
        if row:
            session.delete(row)
        return
    data = json.dumps([list(c) for c in choices], ensure_ascii=False)
    if row:
        row.choices, row.sent_at = data, clock.now()
    else:
        session.add(PendingChoice(clinic_id=clinic_id, phone=phone, choices=data, sent_at=clock.now()))


def _norm(s: str) -> str:
    s = s.translate(_DEVANAGARI).lower().replace("…", "")
    return re.sub(r"[\s.!,'\"]+", " ", s).strip()


def take_choice(clinic_id: str, phone: str, text: str) -> str | None:
    """The id of the button this text picks ("1", "2", or a button's words), else None.
    The stored choices are removed either way: they only answer the very next message."""
    with session_scope() as s:
        row = s.get(PendingChoice, (clinic_id, phone))
        if row is None:
            return None
        choices, sent_at = json.loads(row.choices), row.sent_at
        s.delete(row)
    if clock.now() - sent_at > CHOICE_TTL:
        return None
    t = _norm(text)
    if t.isdigit() and 1 <= int(t) <= len(choices):
        return choices[int(t) - 1][0]
    for cid, title in choices:
        if t and t == _norm(title):
            return cid
    return None


def deliver(sender, clinic_id: str, msg: dict, from_number: str | None = None, session=None) -> dict:
    """Send one message for a clinic. Raises SendError if Twilio refuses it, NoNumber if the
    clinic has no number to send from. Pass session when called inside one."""
    from_number = from_number or config.number_for_clinic(clinic_id)
    if not from_number:
        raise NoNumber(f"{clinic_id} has no WhatsApp number in TWILIO_WHATSAPP_NUMBERS")
    params = to_twilio(msg, from_number)
    try:
        out = sender.send(params)
    except SendError as e:
        if msg["type"] == "buttons" and "ContentSid" in params and 400 <= e.status < 500 and e.status != 429:
            log.warning("quick-reply template refused, sending numbered text instead: %s", e)
            out = sender.send(to_twilio(as_text(msg), from_number))
        else:
            raise
    remember_choices(clinic_id, msg["to"], choices_of(msg), session)
    return out
