"""The tools the agent's model can call.

They wrap the phase 1 tools and add the rules a chat needs:
- clinic_id and phone come from state, so the model can't book for someone else;
- a time can only be held if we offered it (no made-up times);
- a booking is confirmed only after the patient's own "yes";
- cancel asks first, and only touches the patient's own bookings;
- results also update the shared state (via Command).
"""
import json
from datetime import date
from typing import Annotated

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.prebuilt import InjectedState
from langgraph.types import Command

from app import clock
from app.agent.nlp import is_yes, named_day, parse_day, part_of_day
from app.booking import tools as core
from app.db import session_scope
from app.models import Doctor, Service
from sqlalchemy import select

State = Annotated[dict, InjectedState]
CallId = Annotated[str, InjectedToolCallId]


def _out(call_id: str, name: str, result: dict, **updates) -> Command:
    msg = ToolMessage(content=json.dumps(result, ensure_ascii=False, default=str), tool_call_id=call_id, name=name)
    updates["last_error"] = None if result.get("ok") else result.get("error")
    return Command(update={"messages": [msg], **updates})


def _last_patient_text(state: dict) -> str:
    for m in reversed(state.get("messages", [])):
        if isinstance(m, HumanMessage):
            return m.content if isinstance(m.content, str) else str(m.content)
    return ""


def _patient_turn(state: dict) -> int:
    """How many messages the patient has sent in this chat (to tell one message from the next)."""
    return sum(1 for m in state.get("messages", []) if isinstance(m, HumanMessage))


def resolve_service(clinic_id: str, service: str) -> Service | None:
    """Accept a code ('SCALING'), a name or part of one ('teeth cleaning')."""
    want = (service or "").strip().lower()
    with session_scope() as s:
        rows = s.scalars(select(Service).where(Service.clinic_id == clinic_id, Service.active)).all()
        for r in rows:
            if want in (r.code.lower(), r.name.lower()):
                return r
        hits = [r for r in rows if want and (want in r.name.lower() or r.name.lower() in want)]
        return hits[0] if len(hits) == 1 else None


def resolve_doctor(clinic_id: str, doctor: str | int | None) -> int | None:
    if doctor in (None, ""):
        return None
    if isinstance(doctor, int) or str(doctor).isdigit():
        return int(doctor)
    words = [w for w in str(doctor).lower().replace("dr.", "").replace("dr ", "").split() if len(w) > 2]
    with session_scope() as s:
        for d in s.scalars(select(Doctor).where(Doctor.clinic_id == clinic_id, Doctor.active)):
            if any(w in d.name.lower() for w in words):
                return d.id
    return -1


@tool
def list_services(state: State, tool_call_id: CallId) -> Command:
    """List this clinic's services with duration, price in INR, the doctors who do them, and whether
    they can be booked directly here (bookable_in_chat false = book a consultation first)."""
    return _out(tool_call_id, "list_services", core.list_services(state["clinic_id"]))


@tool
def find_free_slots(service: str, day: str, state: State, tool_call_id: CallId, doctor: str | None = None,
                    after: str | None = None, before: str | None = None) -> Command:
    """Find free start times for a service on one day.

    service: service code or name, e.g. "SCALING" or "teeth cleaning".
    day: the patient's own words for the day ("Saturday", "next Friday", "tomorrow", "kal", "shanivari"),
        or YYYY-MM-DD. Passing their words is best: the tool works out the date with the clinic's clock.
    doctor: optional doctor name, e.g. "Dr. Sneha Joshi".
    after/before: optional "HH:MM" 24h filters, e.g. after="17:00" for evening.
    Only the times returned here can be held or used to reschedule.
    """
    cid = state["clinic_id"]
    svc = resolve_service(cid, service)
    if svc is None:
        return _out(tool_call_id, "find_free_slots",
                    {"ok": False, "error": "unknown_service", "message": f"no service matches {service!r}; "
                     "call list_services"})
    today = clock.now().date()
    d = parse_day(day, today)
    if d is None:
        return _out(tool_call_id, "find_free_slots", {"ok": False, "error": "invalid_request",
                                                     "message": f"can't read the day {day!r}; pass the patient's "
                                                                "words (e.g. \"Saturday\") or YYYY-MM-DD"})
    d, day_note = _patient_day(state, d, today)
    after, before, time_note, window_key = _patient_window(state, d, after, before)
    day_note = "; ".join(x for x in (day_note, time_note) if x) or None
    doc_id = resolve_doctor(cid, doctor)
    if doc_id == -1:
        return _out(tool_call_id, "find_free_slots", {"ok": False, "error": "unknown_doctor",
                                                     "message": f"no doctor matches {doctor!r}"})
    if not svc.bookable_in_chat and state.get("intent") != "reschedule":
        return _out(tool_call_id, "find_free_slots",
                    {"ok": False, "error": "consultation_first", "service": svc.name,
                     "message": f"{svc.name} is booked after a consultation; offer a consultation instead"},
                    service_code=svc.code, service_name=svc.name)
    from app.gcal.sync import refresh_day
    refresh_day(cid, d)  # busy times just added to the clinic's Google Calendar count too
    r = core.find_free_slots(cid, svc.id, d, doc_id, after, before, limit=24)
    intent = "reschedule" if state.get("intent") == "reschedule" else "book"
    if r.get("ok"):
        every = r["slots"]
        shown = spread(every, 6)
        if doc_id is None:
            # A returning patient's usual doctor goes first, without hiding the others.
            from app.agent.memory import usual_doctor_id
            usual = usual_doctor_id(cid, state["phone"])
            mine = [s for s in every if s["doctor_id"] == usual]
            if usual and mine:
                shown = sorted(spread(mine, 4) + spread([s for s in every if s["doctor_id"] != usual], 2),
                               key=lambda s: (s["doctor_id"] != usual, s["start_at"]))
        r["slots"] = shown
        r["more_times"] = [f"{s['start_at'][11:16]} doctor {s['doctor_id']}" for s in every if s not in shown]
        r["service"], r["weekday"], r["day"] = svc.name, d.strftime("%A"), d.isoformat()
        r["window"] = {"after": after, "before": before}
        if day_note:
            r["day_note"] = day_note
        # The times shown come first, so "option 2" is the second time the patient saw.
        ordered = shown + [s for s in every if s not in shown]
        return _out(tool_call_id, "find_free_slots", r, offered_slots=ordered, service_code=svc.code,
                    service_name=svc.name, day=d.isoformat(), doctor_id=doc_id, intent=intent,
                    step="choosing_slot" if r["slots"] else state.get("step", "start"), day_checked=d.isoformat(),
                    window_checked=window_key)
    r = dict(r, day=d.isoformat(), weekday=d.strftime("%A"), window={"after": after, "before": before},
             **({"day_note": day_note} if day_note else {}))
    return _out(tool_call_id, "find_free_slots", r, day_checked=d.isoformat(), window_checked=window_key)


def _hhmm(v) -> str | None:
    import re as _re
    m = _re.match(r"^\s*(\d{1,2})(?::(\d{2}))?", str(v or ""))
    return f"{int(m[1]):02d}:{int(m[2] or 0):02d}" if m else None


def _patient_window(state: dict, d: date, after: str | None, before: str | None):
    """The time of day to search, using the clinic's own words for it: morning = before 14:00,
    afternoon = from 14:00, evening = from 17:00, "after 5" = from 17:00.

    If the patient's last message names one, and the model's window starts earlier or ends later
    (a real run read "Sunday afternoon" as 12:00 to 17:00), the clinic's window is used. A window
    inside the patient's one is left as it is. Only the first search of that day is corrected, so
    the model can still look at other times when that part of the day is full.
    -> (after, before, note, window_key)"""
    msgs = [m for m in state.get("messages", []) if isinstance(m, HumanMessage)]
    if not msgs:
        return after, before, None, None
    text = msgs[-1].content if isinstance(msgs[-1].content, str) else str(msgs[-1].content)
    want_after, want_before = part_of_day(text)
    if not want_after and not want_before:
        return after, before, None, None
    key = f"{d.isoformat()}|{want_after}|{want_before}|{len(msgs)}"
    a, b = _hhmm(after), _hhmm(before)
    outside = (want_after and (not a or a < want_after)) or (want_before and (not b or b > want_before))
    if not outside or state.get("window_checked") == key:
        return after, before, None, key
    new_after = a if (want_after and a and a >= want_after) else want_after or a
    new_before = b if (want_before and b and b <= want_before) else want_before or b
    return new_after, new_before, (f"searched {new_after or 'opening'} to {new_before or 'closing'}, the time of day the "
                                   f"patient asked for (you passed {a or 'any'} to {b or 'any'})"), key


def _patient_day(state: dict, d: date, today: date) -> tuple[date, str | None]:
    """The day to search: the one the patient named, if the model's date disagrees with it.

    Models turn "Saturday" into a wrong date surprisingly often (a real Groq run searched
    Thursday 31 Dec and Tuesday 5 Jan for "Saturday"), so a weekday or date the patient
    wrote in their last two messages is worked out in code. Only the first search is
    corrected: once that day has been searched, the model may look at other days
    (the patient's day can be full or a holiday)."""
    named = None
    for m in [m for m in state.get("messages", []) if isinstance(m, HumanMessage)][-2:][::-1]:
        named = named_day(m.content if isinstance(m.content, str) else str(m.content), today)
        if named:
            break
    if named is None or named == d or state.get("day_checked") == named.isoformat():
        return d, None
    return named, (f"searched {named:%A %d %b}, the day the patient named, instead of {d.isoformat()}; "
                   "use this date")


def spread(slots: list[dict], k: int) -> list[dict]:
    """Up to k options spread across the day, so the patient sees morning to evening, not 6 x 10:00."""
    if len(slots) <= k:
        return slots
    step = (len(slots) - 1) / (k - 1)
    return [slots[round(i * step)] for i in range(k)]


def _offered(state: dict, doctor_id: int, start_at: str) -> dict | None:
    start_at = start_at.replace(" ", "T")[:19]
    for s in state.get("offered_slots") or []:
        if s["doctor_id"] == int(doctor_id) and s["start_at"][:19] == start_at:
            return s
    return None


@tool
def hold_slot(doctor_id: int, start_at: str, state: State, tool_call_id: CallId,
              patient_name: str | None = None) -> Command:
    """Hold one of the offered times for 5 minutes for this patient.

    doctor_id and start_at must come from the last find_free_slots result.
    patient_name is needed if the patient is new (ask them for it).
    After this, ask the patient to confirm, then call confirm_booking.
    """
    slot = _offered(state, doctor_id, start_at)
    if slot is None:
        return _out(tool_call_id, "hold_slot", {"ok": False, "error": "not_offered",
                    "message": "only a time from the last find_free_slots result can be held"})
    svc = resolve_service(state["clinic_id"], state.get("service_code") or "")
    if svc is None:
        return _out(tool_call_id, "hold_slot", {"ok": False, "error": "unknown_service",
                                               "message": "search for times first"})
    from app.agent.nlp import tidy_name
    name = tidy_name(patient_name or state.get("patient_name"))
    r = core.hold_slot(state["clinic_id"], state["phone"], svc.id, int(doctor_id), slot["start_at"],
                       patient_name=name, language=state.get("language"))
    if r.get("ok"):
        return _out(tool_call_id, "hold_slot", r, booking_id=r["booking_id"], booking_status="held",
                    chosen_slot=slot, patient_name=r["patient_name"], step="awaiting_confirmation", intent="book")
    if r.get("error") == "invalid_request" and "name" in r.get("message", ""):
        r["message"] = "this is a new patient: ask for their name, then hold again with patient_name"
    return _out(tool_call_id, "hold_slot", r)


@tool
def confirm_booking(booking_id: int, state: State, tool_call_id: CallId) -> Command:
    """Confirm a held booking. Call only after the patient clearly said yes to the held time."""
    if state.get("booking_id") != booking_id or state.get("step") != "awaiting_confirmation":
        return _out(tool_call_id, "confirm_booking", {"ok": False, "error": "nothing_to_confirm",
                    "message": "hold a time and ask the patient first"})
    if not is_yes(_last_patient_text(state)):
        return _out(tool_call_id, "confirm_booking", {"ok": False, "error": "needs_patient_yes",
                    "message": "the patient hasn't said yes yet; ask them to confirm"})
    r = core.confirm_booking(state["clinic_id"], booking_id)
    if r.get("ok"):
        return _out(tool_call_id, "confirm_booking", r, booking_status="confirmed", step="booked",
                    offered_slots=[])
    if r.get("error") == "hold_expired":
        r["message"] = ("the 5 minute hold ran out; hold the same time again if it's still in the offered list "
                        "(the patient already said yes to it), otherwise search again")
        return _out(tool_call_id, "confirm_booking", r, booking_status="expired", step="choosing_slot")
    return _out(tool_call_id, "confirm_booking", r)


@tool
def get_my_bookings(state: State, tool_call_id: CallId) -> Command:
    """The patient's upcoming bookings at this clinic (for questions, cancelling or moving)."""
    r = core.get_patient_bookings(state["clinic_id"], state["phone"])
    updates = {"my_bookings": r.get("bookings", [])}
    if not state.get("intent") or state.get("step") in ("booked", "cancelled", "rescheduled", "start"):
        updates["intent"] = state.get("intent") or "lookup"
    if len(r.get("bookings", [])) == 1:
        b = r["bookings"][0]
        updates["booking_id"] = b["booking_id"]
        updates["booking_status"] = b["status"]
        if state.get("intent") == "cancel" and b["status"] == "confirmed":
            # The patient asked to cancel and has one booking: this is the question we ask, so
            # their next "yes" lets cancel_booking go through (a real run asked in its own
            # words, then cancel_booking refused the yes and the model said "cancelled").
            updates["pending_cancel"], updates["pending_cancel_turn"] = b["booking_id"], _patient_turn(state)
            r = dict(r, message=f"ask the patient to confirm cancelling {b['service']} on {b['when']}; "
                                 "after they say yes, call cancel_booking")
    return _out(tool_call_id, "get_my_bookings", r, **updates)


def _owned(state: dict, booking_id: int) -> dict | None:
    r = core.get_patient_bookings(state["clinic_id"], state["phone"])
    return next((b for b in r.get("bookings", []) if b["booking_id"] == booking_id), None)


@tool
def cancel_booking(booking_id: int, state: State, tool_call_id: CallId, reason: str = "") -> Command:
    """Cancel one of the patient's own bookings.

    The first call asks for the patient's yes (it returns needs_patient_yes);
    call again after they say yes.
    """
    b = _owned(state, booking_id)
    if b is None:
        return _out(tool_call_id, "cancel_booking", {"ok": False, "error": "not_found",
                    "message": "this patient has no upcoming booking with that id; call get_my_bookings"})
    # The yes has to come in a message after the one we asked in, never the same message.
    asked_before = state.get("pending_cancel") == booking_id and \
        (state.get("pending_cancel_turn") or 0) < _patient_turn(state)
    if not asked_before or not is_yes(_last_patient_text(state)):
        return _out(tool_call_id, "cancel_booking",
                    {"ok": False, "error": "needs_patient_yes", "booking": b,
                     "message": f"not cancelled yet: ask the patient to confirm cancelling {b['service']} on {b['when']}"},
                    pending_cancel=booking_id, pending_cancel_turn=_patient_turn(state), intent="cancel")
    r = core.cancel_booking(state["clinic_id"], booking_id, reason)
    if r.get("ok"):
        return _out(tool_call_id, "cancel_booking", r, pending_cancel=None, booking_status="cancelled",
                    step="cancelled", booking_id=booking_id)
    return _out(tool_call_id, "cancel_booking", r)


@tool
def start_reschedule(booking_id: int, state: State, tool_call_id: CallId) -> Command:
    """Begin moving one of the patient's bookings: call this before find_free_slots for the new time."""
    b = _owned(state, booking_id)
    if b is None:
        return _out(tool_call_id, "start_reschedule", {"ok": False, "error": "not_found",
                    "message": "this patient has no upcoming booking with that id; call get_my_bookings"})
    svc_code = resolve_service(state["clinic_id"], b["service"])
    return _out(tool_call_id, "start_reschedule", {"ok": True, "booking": b,
                "message": f"now call find_free_slots with service {svc_code.code if svc_code else b['service']!r}"},
                intent="reschedule", booking_id=booking_id, booking_status=b["status"],
                service_code=svc_code.code if svc_code else None, service_name=b["service"])


@tool
def reschedule_booking(booking_id: int, doctor_id: int, start_at: str, state: State,
                       tool_call_id: CallId) -> Command:
    """Move the patient's booking to one of the offered times (from the last find_free_slots)."""
    if _owned(state, booking_id) is None:
        return _out(tool_call_id, "reschedule_booking", {"ok": False, "error": "not_found",
                    "message": "this patient has no upcoming booking with that id"})
    slot = _offered(state, doctor_id, start_at)
    if slot is None:
        return _out(tool_call_id, "reschedule_booking", {"ok": False, "error": "not_offered",
                    "message": "only a time from the last find_free_slots result can be used"})
    r = core.reschedule_booking(state["clinic_id"], booking_id, slot["start_at"], int(doctor_id))
    if r.get("ok"):
        return _out(tool_call_id, "reschedule_booking", r, step="rescheduled", chosen_slot=slot,
                    booking_id=booking_id, booking_status="confirmed", offered_slots=[])
    return _out(tool_call_id, "reschedule_booking", r)


@tool
def request_handoff(reason: str, state: State, tool_call_id: CallId) -> Command:
    """Pass the chat to the clinic team: medical questions, symptoms, complaints, billing disputes,
    emergencies, or when the patient asks for a person. Phase 3 pauses the chat until staff reply."""
    return _out(tool_call_id, "request_handoff", {"ok": True, "message": "the clinic team has been told"},
                handoff=True, handoff_reason=reason[:200], intent="handoff", step="handoff")


@tool
def transfer(to: str, reason: str, state: State, tool_call_id: CallId) -> Command:
    """Send the chat back to the supervisor for another agent, when the patient's message isn't yours to handle.
    to: "booking" (new appointment), "manage" (move, cancel or check an existing one), "faq" (fees, timings,
    policies) or "handoff" (medical question, complaint, wants a person)."""
    to = to.strip().lower()
    if to not in ("booking", "manage", "faq", "handoff"):
        return _out(tool_call_id, "transfer", {"ok": False, "error": "invalid_request", "message": f"unknown agent {to!r}"})
    return _out(tool_call_id, "transfer", {"ok": True, "message": f"handing over to {to}"}, reroute=to,
                route_reason=f"transfer: {reason[:120]}")


BOOKING_TOOLS = [list_services, find_free_slots, hold_slot, confirm_booking, transfer]
MANAGE_TOOLS = [get_my_bookings, cancel_booking, start_reschedule, find_free_slots, reschedule_booking, transfer]

AGENT_TOOLS = [list_services, find_free_slots, hold_slot, confirm_booking, get_my_bookings, cancel_booking,
               start_reschedule, reschedule_booking, request_handoff]
WRITE_TOOLS = {"hold_slot", "confirm_booking", "cancel_booking", "reschedule_booking"}
