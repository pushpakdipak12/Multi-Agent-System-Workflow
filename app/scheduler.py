"""Background jobs: expired holds, calendar sync, the reminder call list, and keeping slots 4 weeks ahead.

Runs inside the API when SCHEDULER_ENABLED=1 (a thread that wakes every SCHEDULER_SECONDS,
default 60), or once from cron with `python -m scripts.run_scheduler --once`. Every job is
safe to run twice at the same time: reminder rows have a unique key, holds are released
with a conditional update, and slot creation skips slots that already exist.
"""
import logging
import os
import threading
from datetime import timedelta

from sqlalchemy import select

from app import clock, reminders
from app.booking.service import release_expired_holds
from app.booking.slots import generate_slots
from app.db import session_scope
from app.models import Clinic

log = logging.getLogger("scheduler")


def run_once(now=None) -> dict:
    now = now or clock.now()
    out = {}
    with session_scope() as s:
        out["holds_released"] = release_expired_holds(s, now)
    from app.gcal import sync as gcal
    try:
        out["calendar"] = gcal.sync_all(now)
    except Exception:  # the calendar must never stop the other jobs
        log.exception("calendar sync failed")
    out["reminders_planned"] = reminders.plan_reminders(now)
    out["reminders_skipped"] = reminders.skip_stale(now)
    if now.hour == 2 or os.environ.get("SCHEDULER_SLOTS_EVERY_RUN") == "1":  # once a night is enough
        with session_scope() as s:
            out["slots_added"] = sum(generate_slots(s, c.id, now.date(), now.date() + timedelta(days=c.booking_window_days))
                                     for c in s.scalars(select(Clinic)))
    return out


class Scheduler:
    def __init__(self, seconds: int | None = None):
        self.seconds = seconds or int(os.environ.get("SCHEDULER_SECONDS", "60"))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                out = run_once()
                if out["reminders_planned"] or out["holds_released"]:
                    log.info("scheduler: %s", out)
            except Exception:
                log.exception("scheduler run failed; trying again next time")
            self._stop.wait(self.seconds)


def enabled() -> bool:
    return os.environ.get("SCHEDULER_ENABLED") == "1"
