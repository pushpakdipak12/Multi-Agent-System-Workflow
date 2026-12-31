"""Tokens and cost per chat.

Token counts come from the model's own usage reports (LangChain's usage_metadata), so they
are exact for Groq and Gemini and zero for the scripted stand-in. Cost needs a price:
free tiers cost nothing, so the default is 0. To see what a paid plan would cost, set
LLM_PRICE_IN_PER_M and LLM_PRICE_OUT_PER_M (USD per million tokens) from your provider's
pricing page; prices change, so none are built in.
"""
import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.tracers.context import register_configure_hook


class TokenCounter(BaseCallbackHandler):
    """Adds up usage_metadata from every model reply, whatever the model reports as its name."""

    def __init__(self):
        self.box = {"input": 0, "output": 0, "router_calls": 0, "router_fallbacks": 0}
        self._lock = threading.Lock()

    def on_llm_end(self, response, **kwargs) -> None:
        for gens in response.generations:
            for g in gens:
                u = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
                with self._lock:
                    self.box["input"] += int(u.get("input_tokens", 0) or 0)
                    self.box["output"] += int(u.get("output_tokens", 0) or 0)


_counter: ContextVar[TokenCounter | None] = ContextVar("clinic_token_counter", default=None)
register_configure_hook(_counter, inheritable=True)


@contextmanager
def track():
    """with track() as used: ... -> used["input"], used["output"] (tokens), used["router_calls"] and
    used["router_fallbacks"] (how often the model's routing call failed and keywords decided)."""
    cb = TokenCounter()
    token = _counter.set(cb)
    try:
        yield cb.box
    finally:
        _counter.reset(token)


def note(event: str, n: int = 1) -> None:
    """Count an event (router_calls, router_fallbacks) for the eval that is tracking this chat, if any."""
    cb = _counter.get()
    if cb is not None:
        with cb._lock:
            cb.box[event] = cb.box.get(event, 0) + n


def prices() -> tuple[float, float]:
    return (float(os.environ.get("LLM_PRICE_IN_PER_M", "0") or 0),
            float(os.environ.get("LLM_PRICE_OUT_PER_M", "0") or 0))


def cost_usd(tokens_in: int, tokens_out: int) -> float:
    pin, pout = prices()
    return round(tokens_in / 1e6 * pin + tokens_out / 1e6 * pout, 6)
