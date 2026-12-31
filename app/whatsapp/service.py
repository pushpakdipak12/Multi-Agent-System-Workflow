"""What happens to each WhatsApp message after the webhook has answered Twilio.

1. Skip it if its MessageSid was handled before.
2. Find the clinic from the Twilio number it was sent to (TWILIO_WHATSAPP_NUMBERS, or
   TWILIO_DEFAULT_CLINIC for any other number, e.g. the shared sandbox).
3. If it comes from the clinic owner's number and starts with "#<handoff id>", it's a staff reply.
4. Otherwise give the text (or the words behind a tapped or typed button) to ClinicChat, one
   message at a time per patient, then send the reply through Twilio.
5. When a chat is handed off, alert the clinic owner's number.
"""
import logging
import re
import threading
from collections import defaultdict

from sqlalchemy.exc import IntegrityError

from app import clock
from app.agent.lang import detect_language
from app.booking.phone import mask_phone, normalize_phone
from app.db import session_scope
from app.models import ProcessedMessage
from app.whatsapp import config
from app.whatsapp.outbox import NoNumber, deliver, take_choice
from app.whatsapp.parse import Incoming
from app.whatsapp.render import render, text_message, words_for_reply
from app.whatsapp.sender import SendError

log = logging.getLogger("whatsapp")

UNSUPPORTED = {"en": "Sorry, I can only read text messages for now. Please type your message.",
               "hi": "माफ़ कीजिए, अभी मैं सिर्फ़ टेक्स्ट मैसेज पढ़ सकता हूँ। कृपया लिखकर भेजें।",
               "mr": "माफ करा, सध्या मी फक्त टेक्स्ट मेसेज वाचू शकतो. कृपया लिहून पाठवा."}
ERROR = "Sorry, something went wrong on our side. Please try again in a minute, or call the clinic."


class WhatsAppService:
    def __init__(self, chat, sender):
        self.chat, self.sender = chat, sender
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self._guard = threading.Lock()
        from app.privacy import RateLimiter
        self.limiter = RateLimiter()

    # ---- bookkeeping ----

    @staticmethod
    def first_time(message_id: str) -> bool:
        """Record the id; False if it was already there."""
        if not message_id:
            return True
        try:
            with session_scope() as s:
                s.add(ProcessedMessage(message_id=message_id, received_at=clock.now()))
            return True
        except IntegrityError:
            return False

    def _lock(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks[key]

    def _send(self, clinic_id: str, msg: dict, from_number: str | None = None) -> None:
        deliver(self.sender, clinic_id, msg, from_number)

    # ---- the work ----

    def handle(self, m: Incoming) -> None:
        clinic_id = None
        try:
            clinic_id = config.clinic_for_number(m.to_number)
            self._handle(m, clinic_id)
        except Exception:  # never let one bad message break the worker
            log.exception("failed to handle message %s from %s", m.message_id, mask_phone(m.sender))
            if clinic_id:
                try:
                    self._send(clinic_id, text_message(m.sender, ERROR), m.to_number)
                except Exception:
                    log.exception("could not send the error message either")

    def _handle(self, m: Incoming, clinic_id: str | None) -> None:
        if clinic_id is None:
            log.warning("message to unknown number %s ignored; add it to TWILIO_WHATSAPP_NUMBERS "
                        "or set TWILIO_DEFAULT_CLINIC", m.to_number)
            return
        try:
            phone = normalize_phone(m.sender)
        except ValueError:
            log.warning("message from a non-Indian number ignored")
            return
        reply = lambda msg: self._send(clinic_id, msg, m.to_number)  # noqa: E731  answer from the number they wrote to
        if m.kind == "unsupported" or not (m.text or m.reply_id):
            reply(text_message(m.sender, UNSUPPORTED["en"]))
            return
        from app import reminders
        reminders.note_inbound(clinic_id, phone)
        owner = config.owner_number(clinic_id)
        if owner and normalize_phone(owner) == phone and m.kind == "text":
            if self._staff_message(m, clinic_id):
                return
        typed = take_choice(clinic_id, phone, m.text)  # also clears what was offered last time
        reply_id = m.reply_id or typed
        text = words_for_reply(reply_id, m.text) if reply_id else m.text
        from app.agent import safety
        from app.privacy import SLOW_DOWN
        verdict = self.limiter.check(f"{clinic_id}:{phone}")
        if verdict != "ok" and safety.rule_check(text).level != "urgent":  # an emergency always gets through
            log.warning("rate limit for %s at %s: %s", mask_phone(phone), clinic_id, verdict)
            if verdict == "warn":
                reply(text_message(m.sender, SLOW_DOWN.get(detect_language(text), SLOW_DOWN["en"])))
            return
        if reply_id and reply_id.startswith(("remind_confirm", "remind_cancel")):
            answer, text = reminders.handle_reminder_reply(reply_id, clinic_id, phone)
            if text is None:
                reply(text_message(m.sender, answer))
                return
        with self._lock(f"{clinic_id}:{phone}"):
            result = self.chat.send(clinic_id, phone, text)
        for msg in render(m.sender, result):
            reply(msg)
        if ("handoff" in (result.get("routes") or []) and result.get("state", {}).get("handoff")) \
                or result.get("urgent"):
            self.alert_owner(clinic_id, phone, text, result, m.to_number)

    def _staff_message(self, m: Incoming, clinic_id: str) -> bool:
        """Owner writes '#12 your reply' to answer handoff 12. Anything else goes to them as a patient."""
        match = re.match(r"^#(\d+)\s+(.+)$", m.text, re.S)
        reply = lambda body: self._send(clinic_id, text_message(m.sender, body), m.to_number)  # noqa: E731
        if not match:
            open_ = self.chat.open_handoffs(clinic_id)
            if m.text.strip().lower() in ("handoffs", "#", "list"):
                lines = [f"#{h['handoff_id']} {h['kind']}: {h['patient_message'][:80]}" for h in open_] or ["none open"]
                reply("Open handoffs:\n" + "\n".join(lines))
                return True
            return False
        hid, answer = int(match[1]), match[2].strip()
        try:
            result = self.chat.staff_reply(hid, answer)
        except LookupError as e:
            reply(f"Couldn't send: {e}")
            return True
        self.send_staff_reply_to_patient(clinic_id, result, m.to_number)
        reply(f"Sent to the patient (#{hid}).")
        return True

    def send_staff_reply_to_patient(self, clinic_id: str, result: dict, from_number: str | None = None) -> None:
        to = result.get("patient_phone")
        if not to:
            return
        try:
            self._send(clinic_id, text_message(to, result["reply"]), from_number)
        except NoNumber as e:
            log.warning("staff reply not sent on WhatsApp: %s", e)

    def alert_owner(self, clinic_id: str, phone: str, text: str, result: dict, from_number: str | None = None) -> None:
        owner = config.owner_number(clinic_id)
        hid = result.get("state", {}).get("handoff_id")
        if not owner:
            log.warning("handoff %s for %s has no owner number to alert (WA_OWNER_NUMBERS)", hid, clinic_id)
            return
        kind = result.get("state", {}).get("handoff_reason") or "question"
        head = "URGENT " if kind == "urgent" else ""
        body = (f"{head}Handoff #{hid} ({kind}) from {mask_phone(phone)}:\n\"{text[:500]}\"\n"
                f"Reply here with: #{hid} your answer")
        # Free text reaches the owner only within 24 hours of their last message to this number.
        # Outside that, the approved alert template (TWILIO_OWNER_ALERT_CONTENT_SID) is used if set.
        from app.reminders import owner_alert_payload
        msg = owner_alert_payload(normalize_phone(owner), body, hid, kind, clinic_id)
        if msg is None:
            log.warning("handoff %s alert not sent: the owner hasn't written in 24 hours and "
                        "TWILIO_OWNER_ALERT_CONTENT_SID isn't set; it shows in the owner panel", hid)
            return
        try:
            self._send(clinic_id, msg, from_number)
        except (SendError, NoNumber) as e:
            log.warning("owner alert for handoff %s not delivered: %s", hid, e)
