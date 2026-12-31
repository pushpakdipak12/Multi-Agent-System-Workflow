"""One place to read 'now', so tests can move time forward.

All times in this project are naive datetimes in the clinic's local time
(Asia/Kolkata, IST). Both demo clinics are in IST, so no conversion is needed.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_override: datetime | None = None


def now() -> datetime:
    if _override is not None:
        return _override
    return datetime.now(IST).replace(tzinfo=None, microsecond=0)


def set_now(value: datetime | None) -> None:
    """Freeze the clock (tests). Pass None to go back to real time."""
    global _override
    _override = value
