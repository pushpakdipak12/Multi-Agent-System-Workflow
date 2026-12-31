"""The shared state every node and tool reads and writes.

clinic_id and phone come from the channel (the web chat), never from the model,
and tools read them from state.
"""
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class BookingState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    clinic_id: str
    phone: str
    patient_name: str | None
    language: str | None
    intent: str | None            # book, reschedule, cancel, lookup, faq, handoff
    service_code: str | None
    service_name: str | None
    doctor_id: int | None
    day: str | None               # YYYY-MM-DD the patient asked about
    day_checked: str | None       # last day find_free_slots searched (the patient's named day is searched first)
    window_checked: str | None    # the patient's time of day already searched once for this message
    offered_slots: list[dict[str, Any]]  # the last times we showed; only these can be held
    chosen_slot: dict[str, Any] | None
    booking_id: int | None        # the booking this chat is working on
    booking_status: str | None
    pending_cancel: int | None    # booking we asked "cancel this?" about
    pending_cancel_turn: int | None  # the patient message count when we asked; the yes must come later
    my_bookings: list[dict[str, Any]]
    step: str                     # start, choosing_slot, awaiting_confirmation, booked, cancelled, rescheduled, handoff
    handoff: bool
    handoff_reason: str | None
    handoff_id: int | None
    last_error: str | None
    # phase 3: the supervisor
    route: str | None             # booking, manage, faq, handoff, reply, end
    route_reason: str | None
    route_confidence: float | None
    route_kind: str | None        # handoff kind or reply kind
    turn_routes: list[str]        # every route taken since the patient's last message
    hops: int                     # reroutes this turn (a specialist can send the chat back once or twice)
    reroute: str | None           # set by the transfer tool
    blocked_replies: int          # replies the safety check stopped (sent to staff instead)
    blocked_claims: int           # replies that said cancelled/moved/confirmed when no tool did it (replaced)
    unclear_count: int            # messages in a row the supervisor couldn't place
    sources: list[str]            # FAQ chunks the last answer came from


def summary(state: BookingState) -> dict:
    """The part of state that is safe and useful to show the model and the test page."""
    keys = ("patient_name", "language", "intent", "turn_routes", "route_reason", "route_confidence", "service_code",
            "service_name", "doctor_id", "day", "chosen_slot", "booking_id", "booking_status", "pending_cancel",
            "step", "handoff", "handoff_reason", "handoff_id", "sources", "last_error")
    out = {k: state.get(k) for k in keys if state.get(k) not in (None, [], "")}
    if state.get("offered_slots"):
        out["offered_slots"] = [{"n": i + 1, "doctor_id": s["doctor_id"], "doctor": s["doctor_name"],
                                 "start_at": s["start_at"], "when": s["when"]}
                                for i, s in enumerate(state["offered_slots"])]
    if state.get("my_bookings"):
        out["my_bookings"] = [{"booking_id": b["booking_id"], "service": b["service"], "doctor": b["doctor"],
                               "when": b["when"], "status": b["status"]} for b in state["my_bookings"]]
    return out
