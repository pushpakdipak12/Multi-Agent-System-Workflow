from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app import config


def sqlalchemy_url(url: str) -> str:
    """Hosts like Neon, Supabase and Render give postgres:// or postgresql:// URLs; use psycopg 3 for them."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def make_engine(url: str | None = None) -> Engine:
    url = sqlalchemy_url(url or config.DATABASE_URL)
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"timeout": 30, "check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _sqlite_connect(dbapi_conn, _):
            # Let SQLAlchemy control transactions, and turn on foreign keys.
            dbapi_conn.isolation_level = None
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

        @event.listens_for(engine, "begin")
        def _sqlite_begin(conn):
            # Take the write lock at the start of every transaction, so two
            # bookings can never interleave their read and write steps.
            conn.exec_driver_sql("BEGIN IMMEDIATE")

        return engine
    import os
    size = int(os.environ.get("DB_POOL_SIZE", "5"))  # free Postgres plans allow few connections
    return create_engine(url, pool_pre_ping=True, pool_size=size, max_overflow=size)


_engine: Engine | None = None
_SessionLocal: sessionmaker | None = None


def init(url: str | None = None) -> Engine:
    global _engine, _SessionLocal
    _engine = make_engine(url)
    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def engine() -> Engine:
    if _engine is None:
        init()
    return _engine


@contextmanager
def session_scope() -> Session:
    if _SessionLocal is None:
        init()
    s = _SessionLocal()
    try:
        yield s
        s.commit()
    except Exception as e:
        # Some booking errors still leave useful work to save, such as
        # releasing a hold that ran out. Those set keep_changes = True.
        if getattr(e, "keep_changes", False):
            s.commit()
        else:
            s.rollback()
        raise
    finally:
        s.close()
