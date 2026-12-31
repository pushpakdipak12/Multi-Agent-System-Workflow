"""Settings for calendar sync, all from the environment.

GCAL_CALENDARS                 clinic_id:calendar_id pairs, e.g. "hasya-dental:abc123@group.calendar.google.com"
GCAL_SERVICE_ACCOUNT_FILE      path to the service account's JSON key
GCAL_SERVICE_ACCOUNT_JSON      or the JSON itself (handy on Render, where there's no file)
GCAL_SYNC_SECONDS              how often the scheduler reads the calendars (default 120)
GCAL_SHOW_PHONE                1 puts the patient's full number on the event (default: masked)
"""
import json
import os


def calendars() -> dict[str, str]:
    out = {}
    for pair in (os.environ.get("GCAL_CALENDARS") or "").split(","):
        if ":" in pair:
            clinic, cal = pair.split(":", 1)
            if clinic.strip() and cal.strip():
                out[clinic.strip()] = cal.strip()
    return out


def calendar_for(clinic_id: str) -> str | None:
    return calendars().get(clinic_id)


def service_account_info() -> dict | None:
    raw = os.environ.get("GCAL_SERVICE_ACCOUNT_JSON")
    if raw:
        return json.loads(raw)
    path = os.environ.get("GCAL_SERVICE_ACCOUNT_FILE")
    if path:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def enabled() -> bool:
    return bool(calendars()) and bool(os.environ.get("GCAL_SERVICE_ACCOUNT_JSON") or
                                      os.environ.get("GCAL_SERVICE_ACCOUNT_FILE"))


def sync_seconds() -> int:
    return int(os.environ.get("GCAL_SYNC_SECONDS", "120"))


def show_phone() -> bool:
    return os.environ.get("GCAL_SHOW_PHONE") == "1"
