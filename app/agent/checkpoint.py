"""Where conversations are saved between messages, so a patient can reply hours later.

CHECKPOINT_URL picks the store:
  postgresql://user:pass@host:5432/db   Postgres (what production uses)
  sqlite:///./checkpoints.db            a local file
  memory                                in-process only (tests)
Unset: the same Postgres as DATABASE_URL, or ./checkpoints.db when DATABASE_URL is SQLite.
"""
import os
import sqlite3
from contextlib import contextmanager

from app import config


def checkpoint_url() -> str:
    url = os.environ.get("CHECKPOINT_URL")
    if url:
        return url
    if config.DATABASE_URL.startswith("postgres"):
        return config.DATABASE_URL
    return "sqlite:///./checkpoints.db"


@contextmanager
def open_checkpointer(url: str | None = None):
    url = url or checkpoint_url()
    if url == "memory":
        from langgraph.checkpoint.memory import InMemorySaver
        yield InMemorySaver()
    elif url.startswith("postgres"):
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg_pool import ConnectionPool
        conninfo = url.replace("postgresql+psycopg://", "postgresql://")
        with ConnectionPool(conninfo, max_size=int(os.environ.get("DB_POOL_SIZE", "5")), kwargs={"autocommit": True, "prepare_threshold": 0}) as pool:
            saver = PostgresSaver(pool)
            saver.setup()  # creates the checkpoint tables once
            yield saver
    elif url.startswith("sqlite"):
        from langgraph.checkpoint.sqlite import SqliteSaver
        path = url.split("///", 1)[1]
        conn = sqlite3.connect(path, check_same_thread=False)
        try:
            saver = SqliteSaver(conn)
            saver.setup()
            yield saver
        finally:
            conn.close()
    else:
        raise ValueError(f"unknown CHECKPOINT_URL {url!r}")


def thread_id(clinic_id: str, phone: str) -> str:
    """One conversation per clinic and phone number."""
    from app.booking.phone import normalize_phone
    return f"{clinic_id}:{normalize_phone(phone)}"


def clear_chats(clinic_ids, url: str | None = None) -> int:
    """Delete the saved conversations of these clinics. Reloading the demo data uses this:
    the bookings and staff requests are recreated, so old chats would point at things
    that no longer exist (a chat waiting for staff with no request staff can see)."""
    clinic_ids = set(clinic_ids)
    with open_checkpointer(url) as cp:
        threads = {c.config["configurable"]["thread_id"] for c in cp.list(None)}
        mine = sorted(t for t in threads if t.split(":", 1)[0] in clinic_ids)
        for t in mine:
            cp.delete_thread(t)
    return len(mine)
