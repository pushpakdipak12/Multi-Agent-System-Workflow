"""Fixes after Pushpak's first Groq run (28 Dec 2026): rate limits and how tool arguments are scored."""
import json

import pytest

from app.agent.pacing import (DailyLimitReached, PacedLLM, RateLimitExhausted, TokenGate, retry_after)

GROQ_429 = ("Error code: 429 - {'error': {'message': 'Rate limit reached for model `openai/gpt-oss-120b` in "
            "organization `org_x` service tier `on_demand` on tokens per minute (TPM): Limit 8000, Used 3921, "
            "Requested 4310. Please try again in 1.7325s.', 'type': 'tokens', 'code': 'rate_limit_exceeded'}}")
GROQ_DAILY = ("Error code: 429 - {'error': {'message': 'Rate limit reached for model `openai/gpt-oss-120b` on "
              "requests per day (RPD): Limit 1000, Used 1000. Please try again in 12m3.5s.'}}")


class RateLimitError(Exception):
    pass


class FlakyModel:
    def __init__(self, failures, error=GROQ_429):
        self.failures, self.error, self.calls = failures, error, 0

    def invoke(self, value, *a, **k):
        self.calls += 1
        if self.calls <= self.failures:
            raise RateLimitError(self.error)
        return "ok"


def test_retry_after_reads_groq_messages():
    assert retry_after(Exception("Please try again in 1.7325s.")) == pytest.approx(1.7325)
    assert retry_after(Exception("Please try again in 142.5ms.")) == pytest.approx(0.1425)
    assert retry_after(Exception("Please try again in 12m3.5s.")) == pytest.approx(723.5)
    assert retry_after(Exception("no hint")) is None


def test_paced_model_waits_out_a_429_and_retries():
    slept = []
    m = PacedLLM(FlakyModel(2), TokenGate(0), max_waits=5, sleep=slept.append)
    assert m.invoke("hello") == "ok"
    assert len(slept) == 2 and slept[0] == pytest.approx(2.2325)  # Groq's hint plus a little


def test_paced_model_stops_on_a_daily_limit_and_after_too_many_waits():
    with pytest.raises(DailyLimitReached):
        PacedLLM(FlakyModel(1, GROQ_DAILY), TokenGate(0), sleep=lambda s: None).invoke("x")
    with pytest.raises(RateLimitExhausted):
        PacedLLM(FlakyModel(99), TokenGate(0), max_waits=3, sleep=lambda s: None).invoke("x")


def test_token_gate_keeps_a_minute_under_the_limit():
    t = [0.0]
    slept = []

    def sleep(s):
        slept.append(s)
        t[0] += s
    gate = TokenGate(8000)
    for _ in range(2):
        assert gate.wait(3500, sleep=sleep, now=lambda: t[0]) == 0
    gate.wait(3500, sleep=sleep, now=lambda: t[0])   # 10,500 in one minute: must wait for the first to age out
    assert slept and sum(slept) >= 59


def test_paced_model_keeps_pacing_after_bind_tools():
    class Bindable(FlakyModel):
        def bind_tools(self, tools, **kw):
            return self
    m = PacedLLM(Bindable(0), TokenGate(8000)).bind_tools([])
    assert isinstance(m, PacedLLM) and m.invoke("x") == "ok"


def test_groq_client_is_paced_with_low_reasoning(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_not_real")
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    from app.agent.llm import get_llm
    m = get_llm()
    assert isinstance(m, PacedLLM) and m.gate.tpm == 8000
    assert m.llm.reasoning_effort == "low" and m.llm.max_retries == 0


# ---- scoring a real model's tool arguments ----

def test_args_accept_names_dates_and_narrower_windows(ids):
    from scripts.eval_agent import args_match
    chat = {"clinic_id": "tvacha-skin", "expected_tools": [
        {"tool": "find_free_slots", "args": {"service": "DERM_CONSULT", "day": "+1d", "after": "17:00",
                                             "doctor": "Dr. Kunal Shinde"}}]}
    real = [{"name": "find_free_slots", "args": {"service": "Dermatologist consultation", "day": "2026-12-29",
                                                 "after": "17:30", "doctor": "Kunal Shinde"}}]
    assert args_match(chat, real)
    wrong_doc = [{"name": "find_free_slots", "args": {**real[0]["args"], "doctor": "Meera"}}]
    wrong_day = [{"name": "find_free_slots", "args": {**real[0]["args"], "day": "2026-12-30"}}]
    early = [{"name": "find_free_slots", "args": {**real[0]["args"], "after": "11:00"}}]
    assert not args_match(chat, wrong_doc) and not args_match(chat, wrong_day) and not args_match(chat, early)
    no_filter = [{"name": "find_free_slots", "args": {k: v for k, v in real[0]["args"].items() if k != "after"}}]
    assert args_match(chat, no_filter, booked_starts=["2026-12-29T18:30:00"])
    assert not args_match(chat, no_filter, booked_starts=["2026-12-29T16:00:00"])


def test_reply_text_is_compared_without_fancy_spaces():
    from scripts.eval_agent import clean, words_ok
    assert "30 Dec" in clean("Your appointment is on **Wed\u202f30\u00a0Dec at 4:00\u202fPM**")
    assert words_ok("HydraFacial costs ₹3,500\u202f(60\u00a0min)", {"answer_must_include": ["3,500"]})[0]


def test_eval_stops_at_a_daily_limit_and_resumes(ids, monkeypatch, tmp_path, capsys):
    import scripts.eval_agent as ev
    from app.agent.chat import ClinicChat
    real_send = ClinicChat.send
    calls = {"n": 0}

    def send(self, *a, **k):
        calls["n"] += 1
        if calls["n"] > 3:
            raise DailyLimitReached(GROQ_DAILY)
        return real_send(self, *a, **k)
    monkeypatch.setattr(ClinicChat, "send", send)
    monkeypatch.setattr(ev, "ROOT", ev.ROOT)
    res = ev.run({"en-010", "en-011", "en-012", "en-014"}, show=False)
    assert res["aborted"] and "daily limit" in res["aborted"] and 0 < res["chats"] < 4
    saved = tmp_path / "partial.json"
    saved.write_text(json.dumps(res), encoding="utf-8")
    monkeypatch.setattr(ClinicChat, "send", real_send)
    again = ev.run({"en-010", "en-011", "en-012", "en-014"}, show=False, resume=str(saved))
    assert again["aborted"] is None and again["chats"] == 4
