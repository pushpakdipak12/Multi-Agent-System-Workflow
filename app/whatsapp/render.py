"""Turn the agent's reply into WhatsApp messages, then into Twilio's API fields.

The agent's numbered list of times goes out as it is: the patient answers "2" and the agent
already understands that. Yes/no steps (confirm, cancel, reminders) are buttons. Twilio sends
buttons only through a quick-reply content template, so with TWILIO_BUTTONS_CONTENT_SID set
they go out as real buttons, and otherwise as numbered text ("1. Confirm  2. Other times").
Either way a typed "1", or the button's words, counts as a tap (see outbox.take_choice).

Messages here are plain dicts:
  {"type": "text", "to": "+91...", "body": ...}
  {"type": "buttons", "to": ..., "body": ..., "buttons": [(id, title), ...]}       # 2 or 3
  {"type": "template", "to": ..., "content_sid": "HX...", "variables": {"1": ...},
   "choices": [(id, title), ...]}                                                 # outside 24 h
"""
import json

from app.whatsapp import config

TEXT_LIMIT = 1600          # Twilio's limit for Body
BUTTON_BODY_LIMIT = 1024   # WhatsApp's limit above quick-reply buttons
TITLE_LIMIT = 20           # WhatsApp's limit for a button title

BUTTON_WORDS = {
    "confirm": "yes, confirm",
    "other_times": "show me other times",
    "cancel_yes": "yes",
    "cancel_no": "no, keep my appointment",
}


def words_for_reply(reply_id: str | None, title: str) -> str:
    """The text the agent reads for a tapped button."""
    if not reply_id:
        return title
    if reply_id.startswith("slot:"):
        return f"option {reply_id.split(':', 1)[1]}"
    return BUTTON_WORDS.get(reply_id, title)


def _cut(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def text_message(to: str, body: str) -> dict:
    return {"type": "text", "to": config.bare_number(to), "body": body}


def buttons_message(to: str, body: str, buttons: list[tuple[str, str]]) -> dict:
    return {"type": "buttons", "to": config.bare_number(to), "body": body,
            "buttons": [(i, _cut(t, TITLE_LIMIT)) for i, t in buttons[:3]]}


def template_message(to: str, content_sid: str, variables: dict, choices=None) -> dict:
    return {"type": "template", "to": config.bare_number(to), "content_sid": content_sid,
            "variables": {str(k): str(v) for k, v in variables.items()}, "choices": list(choices or [])}


def render(to: str, result: dict) -> list[dict]:
    """Messages to send for one ClinicChat.send result."""
    reply, state = result.get("reply") or "", result.get("state") or {}
    step = state.get("step")
    if result.get("paused") or state.get("handoff"):
        return [text_message(to, reply)]
    if state.get("pending_cancel") and "cancel" in reply.lower():
        return [buttons_message(to, reply, [("cancel_yes", "Yes, cancel"), ("cancel_no", "Keep it")])]
    if step == "awaiting_confirmation" and "confirm" in reply.lower():
        return [buttons_message(to, reply, [("confirm", "Confirm"), ("other_times", "Other times")])]
    return [text_message(to, reply)]


def choices_of(msg: dict) -> list[tuple[str, str]]:
    """The buttons a message offers, as (id, title)."""
    if msg["type"] == "buttons":
        return list(msg["buttons"])
    if msg["type"] == "template":
        return list(msg.get("choices") or [])
    return []


def as_text(msg: dict) -> dict:
    """The numbered-text form of a buttons message."""
    if msg["type"] != "buttons":
        return msg
    lines = "\n".join(f"{n}. {t}" for n, (_, t) in enumerate(msg["buttons"], 1))
    return text_message(msg["to"], f"{msg['body']}\n\n{lines}\nReply with the number.")


def to_twilio(msg: dict, from_number: str, use_content: bool = True) -> dict:
    """The form fields for POST /Messages.json."""
    base = {"From": config.address(from_number), "To": config.address(msg["to"])}
    if msg["type"] == "template":
        return {**base, "ContentSid": msg["content_sid"],
                "ContentVariables": json.dumps(msg["variables"], ensure_ascii=False)}
    sid = config.buttons_content_sid()
    if msg["type"] == "buttons" and sid and use_content and len(msg["buttons"]) == 2:
        (id1, t1), (id2, t2) = msg["buttons"]
        variables = {"1": _cut(msg["body"], BUTTON_BODY_LIMIT), "2": t1, "3": t2, "4": id1, "5": id2}
        return {**base, "ContentSid": sid, "ContentVariables": json.dumps(variables, ensure_ascii=False)}
    if msg["type"] == "buttons":
        msg = as_text(msg)
    return {**base, "Body": _cut(msg["body"], TEXT_LIMIT)}
