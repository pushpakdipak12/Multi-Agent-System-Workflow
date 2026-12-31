"""Send WhatsApp messages through Twilio's Messages API.

TwilioSender sends for real (only when Twilio credentials are set and WA_DRY_RUN isn't 1).
DryRunSender logs instead, and RecordingSender keeps what would have been sent, for tests.
Every sender takes the form fields of POST /2010-04-01/Accounts/{AccountSid}/Messages.json
(From, To, and Body or ContentSid + ContentVariables).
"""
import json
import logging
import threading
import time

from app.booking.phone import mask_phone
from app.whatsapp import config

log = logging.getLogger("whatsapp")
API = "https://api.twilio.com/2010-04-01"


class SendError(Exception):
    def __init__(self, status: int, body: str, code: int | None = None):
        super().__init__(f"Twilio API {status}{f' (error {code})' if code else ''}: {body[:300]}")
        self.status, self.body, self.code = status, body, code


def _masked(params: dict) -> dict:
    return {k: (("whatsapp:" + mask_phone(config.bare_number(v))) if k == "To" else v) for k, v in params.items()}


class TwilioSender:
    def __init__(self, account_sid: str, user: str, password: str, timeout: float = 15.0):
        import httpx
        self.url = f"{API}/Accounts/{account_sid}/Messages.json"
        self.client = httpx.Client(auth=(user, password), timeout=timeout)
        self._last: dict[str, float] = {}
        self._gap_lock = threading.Lock()

    def _wait_turn(self, from_addr: str) -> None:
        """The sandbox number sends one message every 3 seconds; space ours out."""
        gap = config.min_send_gap(from_addr)
        if gap <= 0:
            return
        with self._gap_lock:
            wait = self._last.get(from_addr, 0.0) + gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last[from_addr] = time.monotonic()

    def send(self, params: dict) -> dict:
        for attempt in range(3):
            self._wait_turn(params.get("From", ""))
            r = self.client.post(self.url, data=params)
            if r.status_code < 300:
                return r.json()
            if r.status_code in (429, 500, 502, 503) and attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                continue
            code = None
            try:
                code = r.json().get("code")
            except ValueError:
                pass
            raise SendError(r.status_code, r.text, code)
        raise SendError(0, "unreachable")


class DryRunSender:
    def send(self, params: dict) -> dict:
        log.info("[dry run] would send: %s", json.dumps(_masked(params), ensure_ascii=False)[:500])
        return {"dry_run": True}


class RecordingSender:
    """Keeps every message; can be told to refuse content templates, like a real 400."""
    def __init__(self, reject_content: bool = False):
        self.sent: list[dict] = []
        self.reject_content = reject_content

    def send(self, params: dict) -> dict:
        if self.reject_content and "ContentSid" in params:
            raise SendError(400, '{"code": 21656, "message": "The ContentVariables Parameter is invalid."}', 21656)
        self.sent.append(dict(params))
        return {"sid": f"SMtest{len(self.sent):028d}", "status": "queued"}

    def to(self, number: str) -> list[dict]:
        return [p for p in self.sent if p["To"] == config.address(number)]


def default_sender():
    if config.dry_run():
        return DryRunSender()
    user, password = config.send_login()
    return TwilioSender(config.account_sid(), user, password)
