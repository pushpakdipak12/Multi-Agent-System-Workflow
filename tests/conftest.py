"""Tests run on SQLite always, and also on Postgres when CLINIC_TEST_PG_URL is set, e.g.
    CLINIC_TEST_PG_URL=postgresql+psycopg://clinic:clinic@localhost:5433/clinic_test pytest
The Postgres database is wiped by the tests, so point it at a throwaway one.
"""
import os
from datetime import datetime

os.environ["CLINIC_NO_DOTENV"] = "1"  # never read your .env (keys, calendar) in tests

# Tests never call a real model, download one, trace to LangSmith,
# or touch your own database, whatever is set in the terminal you run them from. (On Windows
# a $env:LLM_PROVIDER="groq" left over from an eval run used to send the whole suite to Groq.)
for _name in ("GROQ_API_KEY", "GOOGLE_API_KEY", "GROQ_MODEL", "GEMINI_MODEL", "LLM_TPM",
              "LANGSMITH_API_KEY", "LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "CLINIC_TRACING",
              "OWNER_TOKEN", "APP_MODE", "DEMO_SEED",
              "SCHEDULER_ENABLED", "DATABASE_URL", "CHECKPOINT_URL", "QDRANT_URL", "QDRANT_API_KEY",
              "LLM_PRICE_IN_PER_M", "LLM_PRICE_OUT_PER_M", "RATE_LIMIT_MESSAGES", "RATE_LIMIT_SECONDS",
              "GCAL_CALENDARS", "GCAL_SERVICE_ACCOUNT_FILE", "GCAL_SERVICE_ACCOUNT_JSON", "GCAL_SHOW_PHONE"):
    os.environ.pop(_name, None)
os.environ["EMBEDDINGS"] = "hash"
os.environ["QDRANT_PATH"] = ":memory:"
os.environ["LLM_PROVIDER"] = "scripted"

import pytest
from sqlalchemy import select

from app import clock, db
from app.demo.seed import reset_and_seed
from app.models import Doctor, Service

# Monday 28 Dec 2026, 9 AM IST. All tests run with the clock frozen here.
ANCHOR = datetime(2026, 12, 28, 9, 0)

@pytest.fixture(autouse=True)
def _no_calendar():
    """No test reaches Google; calendar tests put a fake client in on purpose."""
    from app.gcal import sync
    sync.set_client(None)
    yield
    sync.set_client(None)


@pytest.fixture(autouse=True, scope="session")
def _faq_index():
    from app.agent import rag
    rag.set_faq_index(rag.FaqIndex(":memory:"))
    yield


BACKENDS = ["sqlite"] + (["postgres"] if os.environ.get("CLINIC_TEST_PG_URL") else [])


@pytest.fixture(params=BACKENDS)
def backend(request, tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}" if request.param == "sqlite" else os.environ["CLINIC_TEST_PG_URL"]
    clock.set_now(ANCHOR)
    engine = db.init(url)
    reset_and_seed(engine, anchor=ANCHOR, with_history=False)
    yield request.param
    clock.set_now(None)
    engine.dispose()


@pytest.fixture
def seeded_with_history(tmp_path):
    clock.set_now(ANCHOR)
    url = f"sqlite:///{tmp_path / 'hist.db'}"
    engine = db.init(url)
    reset_and_seed(engine, anchor=ANCHOR, with_history=True)
    yield
    clock.set_now(None)
    engine.dispose()


@pytest.fixture
def ids(backend):
    """Look up demo ids by name, so tests don't hard-code numbers."""
    with db.session_scope() as s:
        docs = {d.name.split()[-1].lower(): d.id for d in s.scalars(select(Doctor))}
        svcs = {(x.clinic_id, x.code): x.id for x in s.scalars(select(Service))}
    return {"doc": docs, "svc": svcs}
