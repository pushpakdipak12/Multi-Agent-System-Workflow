"""Read Twilio's inbound WhatsApp webhook (a form-encoded POST) into a simple message."""
from dataclasses import dataclass

from app.whatsapp.config import bare_number


@dataclass
class Incoming:
    message_id: str          # Twilio's MessageSid (SM... or MM...)
    to_number: str           # the clinic's Twilio WhatsApp number, e.g. "+14155238886"
    sender: str              # the patient's number, e.g. "+919000000001"
    kind: str                # text, button, unsupported
    text: str                # what the agent will read
    reply_id: str | None     # id (ButtonPayload) of a tapped quick-reply button
    name: str | None         # the sender's WhatsApp profile name


def parse_form(form: dict[str, str]) -> Incoming | None:
    """One message from Twilio's webhook fields; None if it isn't a WhatsApp message."""
    sid = form.get("MessageSid") or form.get("SmsMessageSid") or ""
    frm, to = form.get("From", ""), form.get("To", "")
    if not sid or not frm.lower().startswith("whatsapp:"):
        return None
    body = (form.get("Body") or "").strip()
    payload = (form.get("ButtonPayload") or "").strip() or None
    if payload:
        kind, text = "button", (form.get("ButtonText") or body).strip()
    elif body:
        kind, text = "text", body
    else:  # a photo, voice note, location or sticker with no text
        kind, text = "unsupported", ""
    return Incoming(message_id=sid, to_number=bare_number(to), sender=bare_number(frm), kind=kind,
                    text=text, reply_id=payload, name=form.get("ProfileName") or None)
