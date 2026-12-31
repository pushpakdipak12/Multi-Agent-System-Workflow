"""Webhook posts shaped like the ones Twilio sends, signed like Twilio signs them, for tests and
scripts/simulate_whatsapp.py. Nothing here talks to Twilio."""
import uuid

from app.whatsapp.config import address, bare_number
from app.whatsapp.signature import sign

TOKEN = "test-auth-token"
ACCOUNT = "AC" + "0" * 32
URL = "http://testserver/webhook/whatsapp"   # what FastAPI's TestClient calls


def form(to: str, sender: str, body: str = "", sid: str | None = None, payload: str | None = None,
         button_text: str | None = None, media: int = 0, name: str = "Test Patient") -> dict:
    f = {"MessageSid": sid or f"SM{uuid.uuid4().hex}", "AccountSid": ACCOUNT, "From": address(sender),
         "To": address(to), "Body": body, "NumMedia": str(media), "NumSegments": "1",
         "ProfileName": name, "WaId": bare_number(sender).lstrip("+"), "ApiVersion": "2010-04-01"}
    if payload:
        f.update(ButtonPayload=payload, ButtonText=button_text or body, Body=button_text or body)
    if media:
        f.update(MediaContentType0="image/jpeg", MediaUrl0="https://api.twilio.com/fake-media")
    return f


def text(to, sender, body, **kw):
    return form(to, sender, body, **kw)


def button(to, sender, bid, title):
    return form(to, sender, title, payload=bid, button_text=title)


def image(to, sender):
    return form(to, sender, "", media=1)


def post(client, fields: dict, token: str | None = TOKEN, url: str = URL, headers: dict | None = None):
    h = dict(headers or {})
    if token:
        h["X-Twilio-Signature"] = sign(token, url, fields)
    return client.post("/webhook/whatsapp", data=fields, headers=h)
