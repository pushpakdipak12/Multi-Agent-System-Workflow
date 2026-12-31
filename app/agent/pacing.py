"""Keep model calls inside free-tier limits.

Groq's free plan allows a fixed number of tokens per minute per model (8,000 for
openai/gpt-oss-120b on Pushpak's account on 28 Dec 2026). One booking turn makes two
to four model calls of about 3,000 tokens each, so without pacing the second or third
call fails with HTTP 429.

PacedLLM wraps any LangChain chat model:
- before each call it waits until the last minute's tokens plus this call fit under LLM_TPM;
- on a 429 it sleeps for the time the provider asks ("try again in 1.7s"), then retries,
  up to LLM_MAX_WAITS times;
- on a daily limit (requests or tokens per day) it stops at once with DailyLimitReached,
  because waiting won't help until tomorrow.
"""
import os
import re
import threading
import time
from collections import deque


class DailyLimitReached(Exception):
    pass


class RateLimitExhausted(Exception):
    pass


def is_rate_limit(e: Exception) -> bool:
    text = f"{type(e).__name__} {e}".lower()
    return "ratelimit" in text or "rate limit" in text or "429" in text or "resource_exhausted" in text


def is_daily(e: Exception) -> bool:
    text = str(e).lower()
    return any(k in text for k in ("per day", "(rpd)", "(tpd)", "requests per day", "tokens per day", "daily"))


def retry_after(e: Exception) -> float | None:
    """'Please try again in 1.7325s' / '142.5ms' / '2m3.5s' -> seconds."""
    m = re.search(r"try again in\s+(?:(\d+)m)?\s*(\d+(?:\.\d+)?)?(ms|s)?", str(e), re.I)
    if not m or not (m[1] or m[2]):
        return None
    secs = int(m[1] or 0) * 60
    if m[2]:
        secs += float(m[2]) / (1000 if m[3] == "ms" else 1)
    return secs


class TokenGate:
    """A rolling one-minute window of tokens used, shared by every call of one model."""

    def __init__(self, tokens_per_minute: int):
        self.tpm = tokens_per_minute
        self.used: deque[tuple[float, int]] = deque()
        self.lock = threading.Lock()

    def wait(self, tokens: int, sleep=time.sleep, now=time.monotonic) -> float:
        if self.tpm <= 0:
            return 0.0
        tokens = min(tokens, self.tpm)
        waited = 0.0
        while True:
            with self.lock:
                t = now()
                while self.used and t - self.used[0][0] >= 60:
                    self.used.popleft()
                in_window = sum(n for _, n in self.used)
                if in_window + tokens <= self.tpm:
                    self.used.append((t, tokens))
                    return waited
                pause = 60 - (t - self.used[0][0]) + 0.2
            sleep(pause)
            waited += pause

    def correct(self, estimated: int, actual: int) -> None:
        """Replace the newest estimate with the real count once the provider reports it."""
        with self.lock:
            for i in range(len(self.used) - 1, -1, -1):
                if self.used[i][1] == min(estimated, self.tpm):
                    self.used[i] = (self.used[i][0], actual)
                    return


def estimate_tokens(value) -> int:
    """Rough: about 3.5 characters a token for this mix of English, Hindi and JSON, plus room for the reply."""
    if isinstance(value, str):
        chars = len(value)
    elif isinstance(value, list):
        chars = sum(len(m.content if isinstance(getattr(m, "content", None), str) else str(m)) for m in value)
    else:
        chars = len(str(value))
    return int(chars / 3.5) + int(os.environ.get("LLM_TOOLS_TOKENS", "900")) + int(os.environ.get("LLM_REPLY_TOKENS", "700"))


class PacedLLM:
    """Looks like a chat model to the graph: invoke, bind_tools, with_structured_output."""

    def __init__(self, llm, gate: TokenGate, max_waits: int | None = None, sleep=time.sleep):
        self.llm, self.gate, self.sleep = llm, gate, sleep
        self.max_waits = max_waits if max_waits is not None else int(os.environ.get("LLM_MAX_WAITS", "8"))
        self.waited_s = 0.0

    def bind_tools(self, tools, **kw):
        return PacedLLM(self.llm.bind_tools(tools, **kw), self.gate, self.max_waits, self.sleep)

    def with_structured_output(self, schema, **kw):
        return PacedLLM(self.llm.with_structured_output(schema, **kw), self.gate, self.max_waits, self.sleep)

    def invoke(self, value, *args, **kw):
        est = estimate_tokens(value)
        self.waited_s += self.gate.wait(est, sleep=self.sleep)
        last = None
        for attempt in range(self.max_waits + 1):
            try:
                out = self.llm.invoke(value, *args, **kw)
                usage = getattr(out, "usage_metadata", None) or {}
                if usage.get("total_tokens"):
                    self.gate.correct(est, int(usage["total_tokens"]))
                return out
            except Exception as e:
                if not is_rate_limit(e):
                    raise
                if is_daily(e):
                    raise DailyLimitReached(str(e)) from e
                last = e
                pause = min(max(retry_after(e) or 2 ** attempt, 1.0) + 0.5, 90)
                self.sleep(pause)
                self.waited_s += pause
        raise RateLimitExhausted(f"still rate limited after {self.max_waits} waits: {last}") from last

    def __getattr__(self, name):  # anything else goes to the wrapped model
        return getattr(self.llm, name)
