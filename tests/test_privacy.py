"""Phase 5: phone numbers are masked in logs; floods are slowed down, emergencies are not."""
import logging

import pytest

from app.privacy import PhoneMaskFilter, RateLimiter, mask_text


def test_mask_text():
    s = "from +919876543210 and 919876501234 and 9876512345 and order 12345678901234"
    out = mask_text(s)
    assert "9876543210" not in out and "+91******3210" in out and "+91******1234" in out
    assert "+91******2345" in out and "12345678901234" in out  # long ids aren't phone numbers


def test_log_filter(caplog):
    lg = logging.getLogger("test-privacy")
    lg.addFilter(PhoneMaskFilter())
    with caplog.at_level(logging.INFO, logger="test-privacy"):
        lg.info("patient %s wrote", "+919812345678")
    assert "9812345678" not in caplog.text and "+91******5678" in caplog.text


def test_rate_limiter():
    t = [0.0]
    lim = RateLimiter(limit=3, seconds=60, clock=lambda: t[0])
    assert [lim.check("a") for _ in range(5)] == ["ok", "ok", "ok", "warn", "drop"]
    assert lim.check("b") == "ok"
    t[0] = 61
    assert lim.check("a") == "ok"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CHECKPOINT_URL", "memory")
    from fastapi.testclient import TestClient
    from app.api import app
    with TestClient(app) as c:
        yield c


def test_flood_in_the_web_chat_but_emergency_gets_through(ids, client):
    client.app.state.chat_limiter = RateLimiter(limit=2, seconds=600)
    msg = {"clinic_id": "hasya-dental", "phone": "9000070001", "message": "hello"}
    for _ in range(2):
        assert client.post("/api/chat", json=msg).status_code == 200
    assert client.post("/api/chat", json=msg).status_code == 429
    r = client.post("/api/chat", json={**msg, "message": "my kid knocked out a tooth just now!!"})
    assert r.status_code == 200 and "108" in r.json()["reply"]
    client.app.state.chat_limiter = None
