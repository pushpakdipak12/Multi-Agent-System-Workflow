"""Thin REST layer over the booking tools, for manual testing and the phase 2 chat page.

    uvicorn app.api:app --reload --port 8010      then open http://127.0.0.1:8010/chat
"""
import json
import os
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent.chat import ClinicChat
from app.agent.checkpoint import open_checkpointer
from app.booking import tools
from app.booking.phone import normalize_phone
from app.db import engine, session_scope
from app.models import Base, Clinic

CHAT_PAGE = Path(__file__).parent / "web" / "chat.html"



@asynccontextmanager
async def lifespan(app_):
    from app.privacy import install_log_masking
    install_log_masking()
    Base.metadata.create_all(engine())
    with ExitStack() as stack:
        app_.state.chat = ClinicChat(stack.enter_context(open_checkpointer()))
        from app.scheduler import Scheduler, enabled
        sched = Scheduler() if enabled() else None
        if sched:
            sched.start()
        try:
            yield
        finally:
            if sched:
                sched.stop()


app = FastAPI(title="Clinic booking core", version="0.1.0", lifespan=lifespan)


class HoldIn(BaseModel):
    phone: str
    service_id: int
    doctor_id: int
    start_at: str
    patient_name: str | None = None
    language: str | None = None


class RescheduleIn(BaseModel):
    new_start_at: str
    new_doctor_id: int | None = None


class CancelIn(BaseModel):
    reason: str = ""


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/clinics/{clinic_id}/services")
def services(clinic_id: str):
    return tools.list_services(clinic_id)


@app.get("/clinics/{clinic_id}/doctors")
def doctors(clinic_id: str, service_id: int | None = None):
    return tools.list_doctors(clinic_id, service_id)


@app.get("/clinics/{clinic_id}/slots")
def slots(clinic_id: str, service_id: int, day: str, doctor_id: int | None = None,
          after: str | None = None, before: str | None = None, limit: int = 8):
    return tools.find_free_slots(clinic_id, service_id, day, doctor_id, after, before, limit)


@app.post("/clinics/{clinic_id}/holds")
def hold(clinic_id: str, body: HoldIn):
    return tools.hold_slot(clinic_id, body.phone, body.service_id, body.doctor_id, body.start_at,
                           body.patient_name, body.language)


@app.post("/clinics/{clinic_id}/bookings/{booking_id}/confirm")
def confirm(clinic_id: str, booking_id: int):
    return tools.confirm_booking(clinic_id, booking_id)


@app.post("/clinics/{clinic_id}/bookings/{booking_id}/cancel")
def cancel(clinic_id: str, booking_id: int, body: CancelIn):
    return tools.cancel_booking(clinic_id, booking_id, body.reason)


@app.post("/clinics/{clinic_id}/bookings/{booking_id}/reschedule")
def reschedule(clinic_id: str, booking_id: int, body: RescheduleIn):
    return tools.reschedule_booking(clinic_id, booking_id, body.new_start_at, body.new_doctor_id)


@app.get("/clinics/{clinic_id}/patients/{phone}/bookings")
def patient_bookings(clinic_id: str, phone: str, include_past: bool = False):
    return tools.get_patient_bookings(clinic_id, phone, include_past)


# ---------- phase 2: the agent on a test chat page ----------

class ChatIn(BaseModel):
    clinic_id: str
    phone: str = Field(description="the patient's mobile number; it identifies the conversation")
    message: str = Field(min_length=1, max_length=1000)


class ResetIn(BaseModel):
    clinic_id: str
    phone: str


@app.get("/chat", response_class=HTMLResponse)
def chat_page():
    return CHAT_PAGE.read_text(encoding="utf-8")


@app.get("/api/clinics")
def clinics(request: Request):
    with session_scope() as s:
        rows = [{"id": c.id, "name": c.name, "city": c.city} for c in s.scalars(select(Clinic).order_by(Clinic.id))]
    return {"clinics": rows, "model": request.app.state.chat.model}


@app.post("/api/chat")
def chat(body: ChatIn, request: Request):
    lim = getattr(request.app.state, "chat_limiter", None)
    if lim is None:
        from app.privacy import RateLimiter
        lim = request.app.state.chat_limiter = RateLimiter()
    from app.agent import safety
    urgent = safety.rule_check(body.message).level == "urgent"  # an emergency always gets through
    if lim.check(f"{body.clinic_id}:{body.phone}") != "ok" and not urgent:
        raise HTTPException(status_code=429, detail="too many messages from this number; wait a few minutes")
    # A public demo page shouldn't let anyone spend your whole free model quota by changing the number.
    everyone = getattr(request.app.state, "chat_limiter_all", None)
    if everyone is None:
        from app.privacy import RateLimiter
        everyone = request.app.state.chat_limiter_all = RateLimiter(
            limit=int(os.environ.get("DEMO_CHAT_PER_HOUR", "300")), seconds=3600)
    if everyone.check("all") != "ok" and not urgent:
        raise HTTPException(status_code=429, detail="the demo is busy; try again in a while")
    try:
        out = request.app.state.chat.send(body.clinic_id, body.phone, body.message)
    except ValueError as e:  # bad phone number
        raise HTTPException(status_code=400, detail=str(e))
    from app.reminders import note_chat
    note_chat(body.clinic_id, normalize_phone(body.phone))
    return out


@app.get("/api/chat/messages")
def chat_messages(request: Request, clinic_id: str, phone: str, after: int = 0):
    """The saved conversation for this clinic and number, from message `after` on. The chat page
    reads it when it opens and every few seconds, so a reply from clinic staff shows up there."""
    try:
        msgs = request.app.state.chat.transcript(clinic_id, phone)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"messages": msgs[max(after, 0):], "total": len(msgs),
            "paused": request.app.state.chat.paused(clinic_id, normalize_phone(phone))}


@app.post("/api/chat/reset")
def chat_reset(body: ResetIn, request: Request):
    request.app.state.chat.reset(body.clinic_id, body.phone)
    return {"ok": True}


# ---------- phase 3: clinic staff answer handed-off chats ----------
# Set OWNER_TOKEN to require the header X-Owner-Token on these routes. Real staff
# logins come with the owner dashboard in phase 7.

import os

from fastapi import Header


def production() -> bool:
    """APP_MODE=production: owner routes need OWNER_TOKEN, and the test chat and raw booking API are off."""
    return os.environ.get("APP_MODE", "demo").lower() == "production"


def _owner(token: str | None) -> None:
    import hmac
    want = os.environ.get("OWNER_TOKEN")
    if production() and not want:
        raise HTTPException(status_code=503, detail="set OWNER_TOKEN before using the owner pages in production")
    if want and not hmac.compare_digest(token or "", want):
        raise HTTPException(status_code=401, detail="owner token needed")


class StaffReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@app.get("/api/owner/handoffs")
def owner_handoffs(request: Request, clinic_id: str | None = None, x_owner_token: str | None = Header(None)):
    _owner(x_owner_token)
    return {"handoffs": request.app.state.chat.open_handoffs(clinic_id)}


@app.post("/api/owner/handoffs/{handoff_id}/reply")
def owner_reply(handoff_id: int, body: StaffReplyIn, request: Request, x_owner_token: str | None = Header(None)):
    _owner(x_owner_token)
    try:
        # The reply is saved in the patient's conversation; their chat page shows it on its next read.
        return request.app.state.chat.staff_reply(handoff_id, body.text)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ---------- phase 7: owner dashboard ----------

from datetime import date as _date

from fastapi.responses import JSONResponse

OWNER_PAGE = Path(__file__).parent / "web" / "owner.html"


@app.middleware("http")
async def production_guard(request: Request, call_next):
    """In production the web chat is off unless ENABLE_TEST_CHAT=1: it doesn't check that the
    person typing owns the phone number, so anyone could read or change that number's bookings.
    The raw booking API needs the owner token for the same reason."""
    if production():
        path = request.url.path
        if path.startswith(("/chat", "/api/chat")) and os.environ.get("ENABLE_TEST_CHAT") != "1":
            return JSONResponse({"detail": "the test chat is off in production"}, status_code=404)
        if path.startswith("/clinics/"):
            try:
                _owner(request.headers.get("x-owner-token"))
            except HTTPException as e:
                return JSONResponse({"detail": e.detail}, status_code=e.status_code)
    return await call_next(request)


class AttendanceIn(BaseModel):
    clinic_id: str
    status: str = Field(pattern="^(completed|no_show)$")


@app.get("/owner", response_class=HTMLResponse)
def owner_page():
    return OWNER_PAGE.read_text(encoding="utf-8")


@app.get("/api/owner/dashboard")
def owner_dashboard(clinic_id: str, day: str | None = None, x_owner_token: str | None = Header(None)):
    _owner(x_owner_token)
    from app import owner
    try:
        return owner.summary(clinic_id, _date.fromisoformat(day) if day else None)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError:
        raise HTTPException(status_code=400, detail="day must be YYYY-MM-DD")


@app.get("/api/owner/evals")
def owner_evals(x_owner_token: str | None = Header(None)):
    """Every saved eval run, newest first, and what each metric means (for the Evaluation tab)."""
    _owner(x_owner_token)
    from app import owner
    return owner.eval_runs()


@app.get("/api/owner/evals/{name}")
def owner_eval(name: str, x_owner_token: str | None = Header(None)):
    _owner(x_owner_token)
    from app import owner
    try:
        return owner.eval_report(name)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/owner/bookings/{booking_id}/attendance")
def owner_attendance(booking_id: int, body: AttendanceIn, x_owner_token: str | None = Header(None)):
    _owner(x_owner_token)
    from app import owner
    from app.booking.errors import BookingError
    try:
        return owner.mark(body.clinic_id, booking_id, body.status)
    except BookingError as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/api/owner/scheduler/run")
def owner_run_scheduler(x_owner_token: str | None = Header(None)):
    """Run the background jobs now. On a free host that sleeps, point a free cron service here."""
    _owner(x_owner_token)
    from app.scheduler import run_once
    return run_once()


class ReminderDoneIn(BaseModel):
    clinic_id: str
    result: str = Field(pattern="^(reminded|confirmed|skipped)$")


@app.post("/api/owner/reminders/{reminder_id}")
def owner_reminder_done(reminder_id: int, body: ReminderDoneIn, x_owner_token: str | None = Header(None)):
    """Staff gave a reminder from the call list (or skipped it)."""
    _owner(x_owner_token)
    from app import owner
    try:
        return owner.reminder_done(body.clinic_id, reminder_id, body.result)
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))


# ---------- Google Calendar sync ----------

@app.post("/api/owner/calendar/sync")
def owner_calendar_sync(clinic_id: str | None = None, x_owner_token: str | None = Header(None)):
    """Read the clinic's calendar and write pending booking events now."""
    _owner(x_owner_token)
    from app.gcal import config as gcal_config
    from app.gcal import sync as gcal
    if gcal.client() is None:
        raise HTTPException(status_code=409, detail="calendar sync isn't set up (see docs/GOOGLE_CALENDAR_SETUP.md)")
    ids = [clinic_id] if clinic_id else list(gcal_config.calendars())
    return {cid: gcal.sync_clinic(cid) for cid in ids if gcal_config.calendar_for(cid)}
