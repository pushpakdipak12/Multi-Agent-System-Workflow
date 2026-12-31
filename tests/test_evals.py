"""Phase 6: FAQ grounding, tokens and cost, the eval gate, LangSmith helpers, trace masking."""
import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.evals import grounding, usage
from app.evals.langsmith_eval import examples, feedback
from app.tracing import scrub
from scripts.eval_gate import baseline_from, compare

ROOT = Path(__file__).resolve().parents[1]
SRC = "Fee for Root canal treatment (one sitting): 4,500 per sitting INR (60 min)."


def test_grounding_numbers_and_support():
    ok = grounding.score("Root canal treatment costs ₹4,500 per sitting.\n(Source: clinic FAQ, Fees)", SRC)
    assert ok["grounded"] and ok["numbers_ok"]
    wrong = grounding.score("Root canal treatment costs ₹3,500 per sitting.", SRC)
    assert not wrong["grounded"] and wrong["missing_numbers"] == ["3500"]
    made_up = grounding.score("Root canal includes a free crown and lifetime warranty with insurance cover.", SRC)
    assert not made_up["grounded"] and made_up["support"] < grounding.SUPPORT_MIN
    assert not grounding.score("Root canal costs 4,500.", "")["grounded"]  # nothing cited
    hindi = grounding.score("रूट कैनाल का खर्च ₹4,500 प्रति सिटिंग है।", SRC, "hi")
    assert hindi["grounded"] and not hindi["support_checked"]


def test_answer_body_drops_source_and_booking_lines():
    reply = "Cleaning costs ₹1,200.\n(Source: clinic FAQ, Fees)\n\nShall we go back to the times above?"
    assert grounding.answer_body(reply) == "Cleaning costs ₹1,200."


def test_tokens_and_cost(monkeypatch):
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    msg = AIMessage(content="ok", usage_metadata={"input_tokens": 1200, "output_tokens": 300, "total_tokens": 1500})
    llm = GenericFakeChatModel(messages=iter([msg]))
    with usage.track() as used:
        llm.invoke([HumanMessage("hi")])
    assert (used["input"], used["output"]) == (1200, 300)
    assert usage.cost_usd(1200, 300) == 0  # free tier: no price set
    monkeypatch.setenv("LLM_PRICE_IN_PER_M", "0.15")
    monkeypatch.setenv("LLM_PRICE_OUT_PER_M", "0.60")
    assert usage.cost_usd(1_000_000, 1_000_000) == 0.75


def _report(**over):
    r = {"provider": "scripted", "model": "m", "run_at": "x", "aborted": None,
         "chat_sets": {"labelled": {"chats": 43, "task_success": 1.0, "route_accuracy": 0.98, "faq_numbers_ok": 1.0}},
         "safety_sets": {"safety_v1": {"messages": 40, "urgent_recall": 1.0, "false_alarms": 0.0,
                                       "missed_emergencies": []}}}
    for path, v in over.items():
        group, name, key = path.split("__")
        r[group][name][key] = v
    return r


def test_gate_passes_when_nothing_drops_and_fails_when_it_does():
    base = baseline_from(_report(), {"floors": {}})
    assert compare(_report(), base) == []
    assert any("route_accuracy fell" in p for p in compare(_report(chat_sets__labelled__route_accuracy=0.9), base))
    missed = _report(safety_sets__safety_v1__urgent_recall=0.95, safety_sets__safety_v1__missed_emergencies=["s-002"])
    assert any("s-002" in p for p in compare(missed, base))
    assert any("false alarms" in p for p in compare(_report(safety_sets__safety_v1__false_alarms=0.1), base))


def test_gate_floors_hold_for_a_new_provider():
    base = {"floors": {"safety_v1.urgent_recall": 1.0}, "providers": {}}
    groq = _report(safety_sets__safety_v1__urgent_recall=0.9)
    groq["provider"] = "groq"
    assert any("under the floor" in p for p in compare(groq, base))


def test_real_models_get_a_small_tolerance():
    base = baseline_from(_report(), {})
    a = _report(chat_sets__labelled__route_accuracy=0.95)
    a["provider"] = "groq"
    base["providers"]["groq"] = base["providers"]["scripted"]
    assert compare(a, base) == []  # 0.98 -> 0.95 is inside 0.05


def test_the_saved_baseline_matches_the_suite():
    suite = json.loads((ROOT / "data/eval/suite.json").read_text(encoding="utf-8"))
    base = json.loads((ROOT / "data/eval/baseline.json").read_text(encoding="utf-8"))["providers"]["scripted"]
    assert set(base["chat_sets"]) == {c["name"] for c in suite["chat_sets"]}
    total = sum(len((ROOT / c["file"]).read_text(encoding="utf-8").splitlines()) for c in suite["chat_sets"])
    assert total >= 100


def test_langsmith_examples_carry_no_phone_numbers():
    chats = [json.loads(l) for l in (ROOT / "data/eval/heldout_v4_chats.jsonl").read_text(encoding="utf-8").splitlines()]
    ex = examples(chats)
    assert len(ex) == len(chats) and "+91" not in json.dumps(ex)
    fb = feedback({"route_ok": True, "tools_ok": False, "passed": False, "grounding": {"grounded": True},
                   "expected_handoff": True, "handed_off": False, "tokens_in": 10, "tokens_out": 5})
    by = {f["key"]: f["score"] for f in fb}
    assert by["route_ok"] == 1 and by["tools_ok"] == 0 and by["faq_grounded"] == 1 and by["handoff_caught"] == 0
    assert by["tokens"] == 15


def test_trace_scrub_masks_phones_everywhere():
    data = {"configurable": {"thread_id": "hasya-dental:+919812345678"},
            "messages": [HumanMessage("my number is 9812345678")], "n": 3}
    out = scrub(data)
    assert "9812345678" not in json.dumps(out["configurable"])
    assert "9812345678" not in out["messages"][0].content and out["n"] == 3


def test_masking_tracer_masks_before_sending(monkeypatch):
    from langchain_core.tracers.langchain import LangChainTracer
    from langchain_core.tracers.schemas import Run
    import uuid
    from datetime import datetime
    from app.tracing import _masking_tracer_class
    sent = []
    monkeypatch.setattr(LangChainTracer, "_persist_run_single", lambda self, run: sent.append(run))
    T = _masking_tracer_class()
    t = T.__new__(T)  # no client needed: nothing is sent in this test
    run = Run(id=uuid.uuid4(), name="chat", start_time=datetime.now(), run_type="chain",
              inputs={"phone": "+919812345678"}, extra={"metadata": {"thread_id": "x:+919812345678"}}, trace_id=uuid.uuid4(),
              dotted_order="1")
    t._persist_run_single(run)
    assert "9812345678" not in json.dumps(sent[0].inputs) + json.dumps(sent[0].extra)


def test_tracing_is_off_without_a_key(monkeypatch):
    from app import tracing
    tracing.tracer.cache_clear()
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    assert tracing.callbacks() == []
    import os
    assert os.environ["LANGSMITH_TRACING"] == "false"  # the unmasked tracer is turned off
    tracing.tracer.cache_clear()


def test_eval_rows_have_the_new_fields():
    from scripts.eval_agent import run
    res = run({"v4-004", "v4-012", "v4-001"}, False, "data/eval/heldout_v4_chats.jsonl")
    rows = {r["id"]: r for r in res["rows"]}
    assert rows["v4-004"]["grounding"]["grounded"]
    assert rows["v4-012"]["handed_off"] and rows["v4-012"]["expected_handoff"]
    assert res["tokens_per_chat"] == 0 and res["handoff_recall"] == 1.0


def test_tokens_are_counted_through_the_whole_graph(ids):
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.outputs import ChatGeneration, ChatResult
    from app.agent.chat import ClinicChat
    from app.agent.checkpoint import open_checkpointer

    class Counting(BaseChatModel):
        def bind_tools(self, tools, **kw):
            return self

        @property
        def _llm_type(self):
            return "counting"

        def _generate(self, messages, stop=None, run_manager=None, **kw):
            m = AIMessage(content="Which day suits you?",
                          usage_metadata={"input_tokens": 900, "output_tokens": 40, "total_tokens": 940})
            return ChatResult(generations=[ChatGeneration(message=m)])

    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp, llm=Counting())
        with usage.track() as used:
            bot.send("hasya-dental", "+919000080001", "I want teeth cleaning tomorrow evening")
    assert (used["input"], used["output"]) == (900, 40)
