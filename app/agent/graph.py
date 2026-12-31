"""Phase 3 graph: a supervisor routing to four agents.

    START -> load_patient -> supervisor --booking--> booking agent  --+
                                 ^      --manage---> bookings agent --+
                                 |      --faq------> FAQ agent -------+--> supervisor -> END
                                 |      --reply----> reply -----------+
                                 |      --handoff--> handoff -> wait_for_staff (interrupt) -> END
                                 +------- a specialist can transfer back (at most twice a turn)

The supervisor routes each new patient message with rules first, then the LLM
(or the scripted keyword scorer) with a confidence. Each specialist is its own
small agent-and-tools loop over the same shared state. The checkpointer saves
every step, so a paused handoff survives restarts until staff reply.

build_single_agent_graph() is phase 2's single agent, kept for comparison.
"""
import re
from datetime import datetime

from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.types import interrupt
from sqlalchemy import select

from app import clock
from app.agent import claims, memory, rag, safety
from app.agent.lang import detect_language, say
from app.agent.llm import get_llm, provider
from app.agent.prompts import FAQ_PROMPT, clinic_info, specialist_prompt, system_prompt
from app.agent.router import keyword_route, llm_route, rule_route
from app.evals import usage as _usage
from app.agent.state import BookingState
from app.agent.tools import AGENT_TOOLS, BOOKING_TOOLS, MANAGE_TOOLS
from app.booking import tools as core
from app.booking.phone import normalize_phone
from app.db import session_scope
from app.models import Handoff, Patient

HISTORY = 24          # messages sent to a model each turn; the checkpoint keeps them all
MIN_CONFIDENCE = 0.6  # below this the supervisor asks a clarifying question (twice in a row: handoff)
MAX_HOPS = 2
SAFE_SPEAKERS = ("supervisor", "handoff", "staff")  # fixed templates and staff words are not re-checked


def _recent(messages: list) -> list:
    msgs = messages[-HISTORY:]
    while msgs and isinstance(msgs[0], ToolMessage):
        msgs = msgs[1:]
    return msgs


def _last_human(state: BookingState) -> str:
    for m in reversed(state.get("messages", [])):
        if isinstance(m, HumanMessage):
            return m.content if isinstance(m.content, str) else str(m.content)
    return ""


def load_patient(state: BookingState) -> dict:
    out = {"language": detect_language(_last_human(state))}
    if not state.get("patient_name"):
        with session_scope() as s:
            p = s.scalar(select(Patient).where(Patient.clinic_id == state["clinic_id"],
                                               Patient.phone == normalize_phone(state["phone"])))
            if p:
                out["patient_name"] = p.name
    return out


def _has_upcoming(state: BookingState) -> bool:
    r = core.get_patient_bookings(state["clinic_id"], state["phone"])
    return bool(r.get("bookings"))


def _preference_reply(state: BookingState, pref: dict) -> dict:
    cid, phone, lang = state["clinic_id"], state["phone"], state.get("language")
    if pref.get("forget"):
        ok = memory.forget(cid, phone)
        kind = "forgot" if ok else "nothing_saved"
    else:
        ok = memory.save_preference(cid, phone, pref.get("doctor_id"), pref.get("part"))
        kind = "pref_saved" if ok else "pref_after_booking"
    return {"messages": [AIMessage(content=say(kind, lang), name="supervisor")], "route": "end",
            "route_kind": kind, "route_reason": "patient preference", "route_confidence": 1.0,
            "turn_routes": ["reply"], "hops": 0, "reroute": None, "unclear_count": 0}


def make_supervisor(llm):
    def supervisor(state: BookingState) -> dict:
        last = state["messages"][-1]
        if not isinstance(last, HumanMessage):
            # A specialist has replied. Check it for medical advice before it can reach the patient.
            if isinstance(last, AIMessage) and last.name not in SAFE_SPEAKERS and not last.tool_calls:
                why = safety.check_reply(last.content if isinstance(last.content, str) else str(last.content))
                if why:
                    return {"messages": [RemoveMessage(id=last.id)], "route": "handoff", "route_kind": "medical",
                            "route_reason": f"reply blocked: {why}", "reroute": None,
                            "turn_routes": (state.get("turn_routes") or []) + ["handoff"],
                            "blocked_replies": (state.get("blocked_replies") or 0) + 1}
            # Go round again only if it transferred the chat.
            if state.get("reroute") and state.get("hops", 0) < MAX_HOPS:
                to = state["reroute"]
                return {"route": to, "reroute": None, "hops": state.get("hops", 0) + 1,
                        "turn_routes": (state.get("turn_routes") or []) + [to],
                        "route_kind": "unclear" if to == "handoff" else None}
            return {"route": "end", "reroute": None}
        text = _last_human(state)
        has_upcoming = _has_upcoming(state)
        r = rule_route(text, state, has_upcoming)
        pref = memory.preference_in(text, state["clinic_id"]) if not (r and r.kind == "urgent") else None
        if pref:
            reply_now = _preference_reply(state, pref)
            # "I prefer Dr. Joshi, book a cleaning on Friday": saved, and the booking goes on.
            if not (r and r.route in ("booking", "manage")) or pref.get("forget"):
                return reply_now
        if (r is None or r.kind != "urgent") and provider() != "scripted":
            # Second look by the model, only for messages that mention the body. Unsure counts as urgent.
            s = safety.check_message(text, use_model=True, llm=llm)
            if s.level == "urgent":
                from app.agent.router import Route
                r = Route("handoff", 1.0, s.reason, kind="urgent")
        if r is None:
            if provider() == "scripted":
                r = keyword_route(text, state)
            else:
                try:
                    r = llm_route(llm, text, state, has_upcoming)
                except Exception as e:  # a bad structured reply shouldn't break the chat
                    r = keyword_route(text, state)
                    r.reason = f"fallback: {r.reason} (model router failed: {type(e).__name__})"
                    _usage.note("router_fallbacks")
        _usage.note("router_calls")
        unclear = state.get("unclear_count", 0)
        if r.confidence < MIN_CONFIDENCE:
            if unclear >= 1:  # twice in a row: a person should look
                r.route, r.kind, r.reason = "handoff", "unclear", f"low confidence twice ({r.reason})"
            else:
                r.route, r.kind = "reply", "clarify"
            unclear += 1
        else:
            unclear = 0
        out = {"route": r.route, "route_reason": r.reason, "route_confidence": round(r.confidence, 2),
               "route_kind": r.kind, "turn_routes": [r.route], "hops": 0, "reroute": None, "unclear_count": unclear}
        if r.intent:
            out["intent"] = r.intent
        if r.route in ("booking", "manage") and r.intent in ("book", "cancel", "reschedule", "lookup") \
                and state.get("step") in ("booked", "cancelled", "rescheduled", "handoff", None):
            out["step"] = "start"
        if r.route == "manage" and r.intent in ("cancel", "lookup"):
            out["offered_slots"] = []
        if r.kind == "kept":
            out.update(pending_cancel=None, intent="lookup")
        if r.route == "booking" and state.get("intent") in ("reschedule", "cancel") and r.intent == "book":
            out.update(offered_slots=[], booking_id=None, pending_cancel=None)
        return out
    return supervisor


def make_specialist(llm, role: str, tools: list):
    model = llm.bind_tools(tools)

    def agent(state: BookingState) -> dict:
        reply = model.invoke([SystemMessage(content=specialist_prompt(state, role))] + _recent(state["messages"]))
        if not isinstance(reply, AIMessage):
            reply = AIMessage(content=str(reply.content))
        return {"messages": [reply]}

    g = StateGraph(BookingState)
    g.add_node("agent", agent)
    g.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    g.add_node("check_claims", claims.check)  # never "cancelled"/"moved"/"confirmed" without the write
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: "check_claims"})
    g.add_edge("tools", "agent")
    g.add_edge("check_claims", END)
    return g.compile()


def _extract(hit: dict, question: str) -> str:
    text = hit["text"]
    if text.startswith("Fee for "):
        name, rest = text[8:].split(":", 1)
        fee, dur = rest.strip().rstrip(".").split(" INR ")
        return f"{name} costs ₹{fee} {dur}.".replace("  ", " ")
    lines = [l.strip("- ").strip() for l in text.splitlines()[1:] if l.strip() and not l.startswith("|")] \
        or [text.strip()]
    keep = [l for l in lines if rag.coverage(hit["terms"], l) > 0] or lines[:3]
    return " ".join(keep[:3])


def make_faq(llm):
    def faq(state: BookingState) -> dict:
        question, cid, lang = _last_human(state), state["clinic_id"], state.get("language")
        hits = rag.faq_index().search(cid, question, k=4)
        gate = rag.gate(hits, real_model=provider() != "scripted")
        if gate == "refuse":
            answer, sources = say("not_in_docs", lang), []
        elif provider() == "scripted":
            answer, sources = _extract(hits[0], question) + f"\n(Source: clinic FAQ, {hits[0]['section']})", [hits[0]["chunk_id"]]
        else:
            name, city = clinic_info(cid)
            good = [h for h in hits if h["coverage"] > 0] or hits[:1]
            passages = "\n".join(f"[{i + 1}] {h['text']}" for i, h in enumerate(good))
            out = llm.invoke(FAQ_PROMPT.format(clinic=name, city=city, language=lang or "en", passages=passages,
                                               question=question))
            text = out.content if isinstance(out.content, str) else str(out.content)
            used = [good[int(n) - 1] for n in sorted(set(re.findall(r"\[(\d)\]", text)))
                    if 0 < int(n) <= len(good)] or good[:1]
            body = re.sub(r"\s*\[\d\](?:\s*\[\d\])*", "", text).strip()  # the patient sees the source line, not [1]
            from app.evals.grounding import score as _ground
            ground = _ground(body, "\n".join(h["text"] for h in good), lang or "en")
            if "NOT_IN_DOCS" in text or not body:
                answer, sources = say("not_in_docs", lang), []
            elif not ground["numbers_ok"]:
                # A fee or time that isn't in the clinic's text is the costliest mistake: don't send it.
                answer, sources = say("not_in_docs", lang), []
            else:
                answer = body + "\n(Source: clinic FAQ, " + ", ".join(dict.fromkeys(h["section"] for h in used)) + ")"
                sources = [h["chunk_id"] for h in used]
        step = state.get("step")
        if step == "choosing_slot" and state.get("offered_slots"):
            answer += "\n\n" + say("back_to_booking", lang)
        elif step == "awaiting_confirmation":
            answer += "\n\n" + say("back_to_confirm", lang)
        return {"messages": [AIMessage(content=answer, name="faq")], "sources": sources}
    return faq


def reply(state: BookingState) -> dict:
    kind = state.get("route_kind") or "clarify"
    return {"messages": [AIMessage(content=say(kind, state.get("language")), name="supervisor")]}


def handoff(state: BookingState) -> dict:
    kind = state.get("route_kind") or "unclear"
    kind = kind if kind in ("medical", "urgent", "complaint", "person", "unclear") else "unclear"
    from app.agent.checkpoint import thread_id
    with session_scope() as s:
        h = Handoff(clinic_id=state["clinic_id"], thread_id=thread_id(state["clinic_id"], state["phone"]),
                    phone=normalize_phone(state["phone"]), kind=kind, reason=state.get("route_reason") or "",
                    patient_message=_last_human(state), status="open", created_at=clock.now())
        s.add(h)
        s.flush()
        hid = h.id
    return {"messages": [AIMessage(content=say(f"handoff_{kind}", state.get("language")), name="handoff")],
            "handoff": True, "handoff_reason": kind, "handoff_id": hid, "intent": "handoff", "step": "handoff"}


def wait_for_staff(state: BookingState) -> dict:
    """Pause here until clinic staff answer (ClinicChat.staff_reply resumes with their text)."""
    answer = interrupt({"handoff_id": state.get("handoff_id"), "kind": state.get("handoff_reason"),
                        "clinic_id": state["clinic_id"], "phone": state["phone"]})
    text = answer.get("text", "") if isinstance(answer, dict) else str(answer)
    return {"messages": [AIMessage(content=f"Clinic team: {text}", name="staff")], "handoff": False,
            "step": "start", "offered_slots": [], "pending_cancel": None, "route": "end"}


def build_graph(checkpointer=None, llm=None):
    llm = llm or get_llm()
    g = StateGraph(BookingState)
    g.add_node("load_patient", load_patient)
    g.add_node("supervisor", make_supervisor(llm))
    g.add_node("booking", make_specialist(llm, "booking", BOOKING_TOOLS))
    g.add_node("manage", make_specialist(llm, "manage", MANAGE_TOOLS))
    g.add_node("faq", make_faq(llm))
    g.add_node("reply", reply)
    g.add_node("handoff", handoff)
    g.add_node("wait_for_staff", wait_for_staff)
    g.add_edge(START, "load_patient")
    g.add_edge("load_patient", "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s.get("route") or "end",
                            {"booking": "booking", "manage": "manage", "faq": "faq", "reply": "reply",
                             "handoff": "handoff", "end": END})
    for n in ("booking", "manage", "faq", "reply"):
        g.add_edge(n, "supervisor")
    g.add_edge("handoff", "wait_for_staff")
    g.add_edge("wait_for_staff", END)
    return g.compile(checkpointer=checkpointer)


def build_single_agent_graph(checkpointer=None, llm=None):
    """Phase 2: one agent with every tool and the FAQ in its prompt."""
    model = (llm or get_llm()).bind_tools(AGENT_TOOLS)

    def agent(state: BookingState) -> dict:
        r = model.invoke([SystemMessage(content=system_prompt(state))] + _recent(state["messages"]))
        return {"messages": [r if isinstance(r, AIMessage) else AIMessage(content=str(r.content))]}

    g = StateGraph(BookingState)
    g.add_node("load_patient", load_patient)
    g.add_node("agent", agent)
    g.add_node("tools", ToolNode(AGENT_TOOLS, handle_tool_errors=True))
    g.add_edge(START, "load_patient")
    g.add_edge("load_patient", "agent")
    g.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    g.add_edge("tools", "agent")
    return g.compile(checkpointer=checkpointer)
