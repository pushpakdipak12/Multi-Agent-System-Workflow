"""WhatsApp through Twilio: every setting comes from environment variables (or .env).

TWILIO_ACCOUNT_SID         AC... from the Twilio Console home page
TWILIO_AUTH_TOKEN          from the same page. Needed to check X-Twilio-Signature on every webhook,
                           and used to send unless an API key is set
TWILIO_API_KEY_SID         optional SK... API key for sending (then the auth token only checks webhooks)
TWILIO_API_KEY_SECRET      its secret
TWILIO_WHATSAPP_NUMBERS    which Twilio WhatsApp number belongs to which clinic, as number=clinic_id,
                           e.g. "+14155238886=hasya-dental" (the sandbox number) or
                           "+14155238886=hasya-dental,+919800000001=tvacha-skin"
TWILIO_DEFAULT_CLINIC      clinic for messages to a number that isn't in the list (handy with the
                           sandbox, which every Twilio account shares)
TWILIO_PUBLIC_URL          optional: the public base URL Twilio calls, e.g. https://abc.ngrok-free.app.
                           Without it the URL is worked out from the tunnel's forwarded headers.
TWILIO_BUTTONS_CONTENT_SID optional HX... quick-reply content template (2 buttons, all variables) for
                           Confirm / Other times and Yes, cancel / Keep it. Unset = numbered text.
TWILIO_REMINDER_CONTENT_SID     optional approved template for reminders outside the 24-hour window
TWILIO_OWNER_ALERT_CONTENT_SID  optional approved template for staff alerts outside the 24-hour window
TWILIO_MIN_SEND_GAP        seconds between messages from one number (default 3.1 on the sandbox, else 0)
WA_OWNER_NUMBERS           who gets handoff alerts, as clinic_id:+91..., e.g. "hasya-dental:+919800000000"
WA_DRY_RUN=1               log messages instead of sending them (default when no Twilio credentials)
WA_ALLOW_UNSIGNED=1        accept webhooks without a signature: local testing only, never on a public URL
"""
import os
import re

SANDBOX_NUMBER = "+14155238886"   # Twilio's shared WhatsApp sandbox number


def bare_number(raw: str | None) -> str:
    """'whatsapp:+1 415 523 8886' -> '+14155238886'."""
    raw = (raw or "").strip()
    if raw.lower().startswith("whatsapp:"):
        raw = raw.split(":", 1)[1]
    digits = re.sub(r"\D", "", raw)
    return "+" + digits if digits else ""


def address(number: str) -> str:
    """'+14155238886' -> 'whatsapp:+14155238886', the form Twilio's API wants."""
    return "whatsapp:" + bare_number(number)


def _numbers() -> dict[str, str]:
    """number -> clinic_id from TWILIO_WHATSAPP_NUMBERS."""
    out = {}
    for part in os.environ.get("TWILIO_WHATSAPP_NUMBERS", "").split(","):
        if "=" in part:
            num, clinic = part.split("=", 1)
            if bare_number(num) and clinic.strip():
                out[bare_number(num)] = clinic.strip()
    return out


def _pairs(name: str) -> dict[str, str]:
    out = {}
    for part in os.environ.get(name, "").split(","):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def account_sid() -> str | None:
    return (os.environ.get("TWILIO_ACCOUNT_SID") or "").strip() or None


def auth_token() -> str | None:
    return (os.environ.get("TWILIO_AUTH_TOKEN") or "").strip() or None


def send_login() -> tuple[str, str] | None:
    """(user, password) for Twilio's REST API: an API key if set, else Account SID + Auth Token."""
    key = (os.environ.get("TWILIO_API_KEY_SID") or "").strip()
    secret = (os.environ.get("TWILIO_API_KEY_SECRET") or "").strip()
    if account_sid() and key and secret:
        return key, secret
    if account_sid() and auth_token():
        return account_sid(), auth_token()
    return None


def allow_unsigned() -> bool:
    return os.environ.get("WA_ALLOW_UNSIGNED") == "1"


def dry_run() -> bool:
    return os.environ.get("WA_DRY_RUN") == "1" or send_login() is None


def public_url() -> str | None:
    url = (os.environ.get("TWILIO_PUBLIC_URL") or "").strip().rstrip("/")
    return url or None


def default_clinic() -> str | None:
    return (os.environ.get("TWILIO_DEFAULT_CLINIC") or "").strip() or None


def clinic_for_number(number: str) -> str | None:
    """The clinic that owns the Twilio number a message was sent to."""
    return _numbers().get(bare_number(number)) or default_clinic()


def number_for_clinic(clinic_id: str) -> str | None:
    """The Twilio number a clinic sends from, e.g. '+14155238886'."""
    return next((num for num, cid in _numbers().items() if cid == clinic_id), None)


def owner_number(clinic_id: str) -> str | None:
    return _pairs("WA_OWNER_NUMBERS").get(clinic_id)


def buttons_content_sid() -> str | None:
    return (os.environ.get("TWILIO_BUTTONS_CONTENT_SID") or "").strip() or None


def reminder_content_sid() -> str | None:
    """Approved template for reminders sent outside the 24-hour window."""
    return (os.environ.get("TWILIO_REMINDER_CONTENT_SID") or "").strip() or None


def owner_alert_content_sid() -> str | None:
    """Approved template for staff alerts sent outside the 24-hour window."""
    return (os.environ.get("TWILIO_OWNER_ALERT_CONTENT_SID") or "").strip() or None


def min_send_gap(from_number: str) -> float:
    """Seconds between two messages from one number. The sandbox sends one every 3 seconds."""
    raw = os.environ.get("TWILIO_MIN_SEND_GAP")
    if raw:
        return float(raw)
    return 3.1 if bare_number(from_number) == SANDBOX_NUMBER else 0.0
