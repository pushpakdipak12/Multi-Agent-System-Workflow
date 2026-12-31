"""One call per patient message: what the web chat page uses."""
import json
import time

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.types import Command
from sqlalchemy import select

from app import clock
from app.agent import safety
from app.agent.checkpoint import thread_id
from app.agent.graph import build_graph
from app.agent.lang import detect_language, say
from app.agent.llm import model_label
from app.agent.state import summary
from app.booking.phone import normalize_phone
from app.db import session_scope
from app.models import Clinic, Handoff

HANDOFF_KINDS = ("medical", "urgent", "complaint", "person", "unclear")


def _waiting_messages(messages: list, limit: int = 10) -> list[str]:
    """What the patient wrote since the agent last answered them: the message that was handed
    to staff and everything sent while waiting."""
    out = []
    for m in reversed(messages):
        if isinstance(m, HumanMessage):
            out.append(m.content if isinstance(m.content, str) else str(m.content))
        elif isinstance(m, AIMessage) and m.name != "handoff":
            break
    return list(reversed(out))[-limit:]


class ClinicChat:
    def __init__(self, checkpointer, llm=None, graph_builder=build_graph):
        self.checkpointer = checkpointer
        self.graph = graph_builder(checkpointer, llm)
        self.model = model_label() if llm is None else type(llm).__name__

    def _config(self, clinic_id: str, phone: str) -> dict:
        from app.tracing import callbacks
        cfg = {"configurable": {"thread_id": thread_id(clinic_id, phone)}, "recursion_limit": 40,
               "metadata": {"clinic_id": clinic_id}, "tags": [clinic_id]}
        cb = callbacks()
        if cb:
            cfg["callbacks"] = cb
        return cfg

    def paused(self, clinic_id: str, phone: str) -> bool:
        snap = self.graph.get_state(self._config(clinic_id, phone))
        return bool(snap and snap.next and "wait_for_staff" in snap.next)

    def send(self, clinic_id: str, phone: str, text: str) -> dict:
        phone = normalize_phone(phone)
        cfg = self._config(clinic_id, phone)
        started = time.perf_counter()
        if self.paused(clinic_id, phone):
            # Staff have this chat. Keep the message for them and don't run the agents.
            lang = detect_language(text)
            urgent = safety.rule_check(text).level == "urgent"
            # An emergency while staff have the chat still gets the emergency reply, and staff are told again.
            hold = AIMessage(content=say("handoff_urgent" if urgent else "paused", lang), name="handoff")
            self.graph.update_state(cfg, {"messages": [HumanMessage(content=text), hold]}, as_node="handoff")
            values = self.graph.get_state(cfg).values
            restored = self._restore_handoff(cfg, clinic_id, phone, values, urgent)
            if restored is None:
                with session_scope() as s:
                    h = s.get(Handoff, values["handoff_id"])
                    h.patient_message = (h.patient_message + "\n" + text).strip()
                    if urgent and h.kind != "urgent":
                        h.kind, h.reason = "urgent", f"emergency while waiting ({h.kind}: {h.reason})"[:200]
                if urgent:
                    self.graph.update_state(cfg, {"handoff_reason": "urgent"}, as_node="handoff")
            values = self.graph.get_state(cfg).values
            # A restored request is new to staff, so it is reported like a fresh handoff.
            routes = ["paused", "handoff"] if restored else ["paused"]
            return {"reply": hold.content, "tool_calls": [], "routes": routes, "state": summary(values),
                    "paused": True, "urgent": urgent, "handoff_restored": bool(restored),
                    "ms": round((time.perf_counter() - started) * 1000)}
        before = len(self.history(clinic_id, phone))
        out = self.graph.invoke({"messages": [HumanMessage(content=text)], "clinic_id": clinic_id, "phone": phone},
                                cfg)
        res = self._result(out, before, started, clinic_id, phone)
        if any(c["name"] in ("confirm_booking", "cancel_booking", "reschedule_booking") for c in res["tool_calls"]):
            self._calendar_push(clinic_id)
        return res

    def _restore_handoff(self, cfg: dict, clinic_id: str, phone: str, values: dict, urgent: bool) -> int | None:
        """A chat waiting for staff must have an open request that staff can see and answer.
        If it's gone (the demo data was reloaded, or the row was deleted) or the saved id now
        belongs to another chat, open a new one with the messages that are waiting. The chat
        never just carries on by itself: it stays with staff, so an emergency is never dropped.
        Returns the new request's id, or None when the existing one is fine."""
        tid = thread_id(clinic_id, phone)
        with session_scope() as s:
            hid = values.get("handoff_id")
            h = s.get(Handoff, hid) if hid else None
            if h is not None and h.thread_id == tid and h.status == "open":
                return None
            if s.get(Clinic, clinic_id) is None:
                raise LookupError(f"unknown clinic {clinic_id!r}")
            kind = "urgent" if urgent else (values.get("handoff_reason") or "unclear")
            kind = kind if kind in HANDOFF_KINDS else "unclear"
            new = Handoff(clinic_id=clinic_id, thread_id=tid, phone=phone, kind=kind,
                          reason="reopened: this chat was waiting for staff but its request was missing",
                          patient_message="\n".join(_waiting_messages(values.get("messages") or [])),
                          status="open", created_at=clock.now())
            s.add(new)
            s.flush()
            new_id = new.id
        self.graph.update_state(cfg, {"handoff_id": new_id, "handoff_reason": kind, "handoff": True}, as_node="handoff")
        import logging
        logging.getLogger("handoff").warning("chat %s was waiting for staff with no open request; opened #%s",
                                             clinic_id, new_id)
        return new_id

    @staticmethod
    def _calendar_push(clinic_id: str) -> None:
        """Put a new, moved or cancelled booking on the clinic's Google Calendar now, not at the next sync."""
        from app.gcal import sync as gcal
        if gcal.client() is None:
            return
        try:
            gcal.push(clinic_id)
        except Exception as e:  # the booking is saved either way; the scheduler retries
            import logging
            logging.getLogger("gcal").warning("calendar update after a chat failed: %s", e)

    def _result(self, out: dict, before: int, started: float, clinic_id: str, phone: str) -> dict:
        new = out["messages"][before:]
        results = {}
        for m in new:
            if isinstance(m, ToolMessage):
                try:
                    results[m.tool_call_id] = json.loads(m.content)
                except Exception:
                    pass
        tool_calls = []
        for m in new:
            for c in (m.tool_calls or []) if isinstance(m, AIMessage) else []:
                call = {"name": c["name"], "args": c["args"]}
                res = results.get(c.get("id")) or {}
                if c["name"] == "find_free_slots" and res.get("day"):
                    call["searched_day"] = res["day"]  # the day the tool searched (it may correct the model's)
                    if isinstance(res.get("window"), dict):
                        call["searched_window"] = res["window"]
                    if res.get("day_note"):
                        call["day_corrected"] = True
                tool_calls.append(call)
        replies = [m.content for m in new if isinstance(m, AIMessage) and m.content]
        reply = replies[-1] if replies else ""
        return {"reply": reply if isinstance(reply, str) else str(reply), "tool_calls": tool_calls,
                "routes": out.get("turn_routes") or [], "state": summary(out),
                "paused": self.paused(clinic_id, phone), "ms": round((time.perf_counter() - started) * 1000)}

    def staff_reply(self, handoff_id: int, text: str) -> dict:
        """Clinic staff answer a handed-off chat; the agent takes over again after this."""
        with session_scope() as s:
            h = s.get(Handoff, handoff_id)
            if h is None or h.status != "open":
                raise LookupError(f"no open handoff {handoff_id}")
            clinic_id, phone = h.clinic_id, h.phone
        if not self.paused(clinic_id, phone):
            raise LookupError(f"chat for handoff {handoff_id} isn't waiting for staff")
        before = len(self.history(clinic_id, phone))
        out = self.graph.invoke(Command(resume={"text": text}), self._config(clinic_id, phone))
        with session_scope() as s:
            h = s.get(Handoff, handoff_id)
            h.status, h.staff_reply, h.answered_at = "answered", text, clock.now()
        res = self._result(out, before, time.perf_counter(), clinic_id, phone)
        res.update(clinic_id=clinic_id, patient_phone=phone, handoff_id=handoff_id)
        return res

    def open_handoffs(self, clinic_id: str | None = None) -> list[dict]:
        with session_scope() as s:
            q = select(Handoff).where(Handoff.status == "open").order_by(Handoff.created_at)
            if clinic_id:
                q = q.where(Handoff.clinic_id == clinic_id)
            return [{"handoff_id": h.id, "clinic_id": h.clinic_id, "phone": h.phone, "kind": h.kind,
                     "reason": h.reason, "patient_message": h.patient_message,
                     "created_at": h.created_at.isoformat()} for h in s.scalars(q)]

    def history(self, clinic_id: str, phone: str) -> list:
        snap = self.graph.get_state(self._config(clinic_id, phone))
        return snap.values.get("messages", []) if snap and snap.values else []

    def transcript(self, clinic_id: str, phone: str) -> list[dict]:
        """What the patient sees: their messages, the assistant's replies and clinic staff replies,
        oldest first (tool calls and tool results left out)."""
        out = []
        for m in self.history(clinic_id, normalize_phone(phone)):
            text = m.content if isinstance(m.content, str) else ""
            if isinstance(m, HumanMessage) and text:
                out.append({"from": "patient", "text": text})
            elif isinstance(m, AIMessage) and text:
                out.append({"from": "staff" if m.name == "staff" else "assistant", "text": text})
        return out

    def reset(self, clinic_id: str, phone: str) -> None:
        self.checkpointer.delete_thread(thread_id(clinic_id, phone))
        with session_scope() as s:
            for h in s.scalars(select(Handoff).where(Handoff.thread_id == thread_id(clinic_id, phone),
                                                     Handoff.status == "open")):
                h.status = "closed"
