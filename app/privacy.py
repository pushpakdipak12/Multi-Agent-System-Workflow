"""Keep patient phone numbers out of logs, and slow down message floods.

PhoneMaskFilter rewrites every log line so Indian mobile numbers show as +91******1234.
RateLimiter allows N messages per phone in a rolling window (default 30 in 10 minutes);
past that, the sender gets one short notice and the rest are dropped until it calms down.
"""
import logging
import os
import re
import threading
import time
from collections import defaultdict, deque

PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?([6-9]\d{5})(\d{4})(?!\d)")


def mask_text(text: str) -> str:
    return PHONE.sub(lambda m: "+91******" + m[2], text)


class PhoneMaskFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        masked = mask_text(msg)
        if masked != msg:
            record.msg, record.args = masked, ()
        return True


def install_log_masking() -> None:
    """Add the filter to every handler of the root logger (and to uvicorn's)."""
    f = PhoneMaskFilter()
    for name in ("", "uvicorn", "uvicorn.access", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.addFilter(f)
        for h in lg.handlers:
            if not any(isinstance(x, PhoneMaskFilter) for x in h.filters):
                h.addFilter(f)


class RateLimiter:
    def __init__(self, limit: int | None = None, seconds: int | None = None, clock=time.monotonic):
        self.limit = limit or int(os.environ.get("RATE_LIMIT_MESSAGES", "30"))
        self.seconds = seconds or int(os.environ.get("RATE_LIMIT_SECONDS", "600"))
        self.clock = clock
        self._hits: dict[str, deque] = defaultdict(deque)
        self._warned: set[str] = set()
        self._lock = threading.Lock()

    def check(self, key: str) -> str:
        """'ok', 'warn' (first message over the limit: send the notice) or 'drop'."""
        now = self.clock()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.seconds:
                q.popleft()
            if len(q) < self.limit:
                q.append(now)
                self._warned.discard(key)
                return "ok"
            if key in self._warned:
                return "drop"
            self._warned.add(key)
            return "warn"


SLOW_DOWN = {"en": "You're sending a lot of messages. Please wait a few minutes, or call the clinic if it's urgent.",
             "hi": "आप बहुत सारे मैसेज भेज रहे हैं। कृपया कुछ मिनट रुकें, या ज़रूरी हो तो क्लिनिक को कॉल करें।",
             "mr": "तुम्ही खूप मेसेज पाठवत आहात. कृपया काही मिनिटे थांबा, किंवा तातडीचे असल्यास क्लिनिकला फोन करा."}
