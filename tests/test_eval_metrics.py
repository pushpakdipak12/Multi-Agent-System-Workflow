"""The production metrics, failure reasons, the suite report, resume, and the Evaluation tab's API."""
import json

import pytest
from fastapi.testclient import TestClient

from app.agent.pacing import DailyLimitReached
from app.evals import metrics as M
from app.evals import usage


def row(**over):
    r = {"id": "x", "language": "en", "expected_route": "booking", "expected_outcome": "booking_confirmed",
         "route_ok": True, "tools_ok": True, "args_ok": True, "outcome_ok": True, "must_include_ok": True,
         "must_not_ok": True, "passed": True, "has_args": True, "handed_off": False, "expected_handoff": False,
         "grounding": {}, "errors": [], "latencies_ms": [100, 200], "tokens_in": 0, "tokens_out": 0, "cost_usd": 0,
         "router_calls": 2, "router_fallbacks": 0, "tool_calls": ["find_free_slots"]}
    r.update(over)
    return r


def test_wilson_interval_is_wide_on_small_sets_and_narrow_on_big_ones():
    lo, hi = M.wilson(12, 16)
    assert 0.45 < lo < 0.55 and 0.88 < hi < 0.95
    lo2, hi2 = M.wilson(750, 1000)
    assert hi2 - lo2 < 0.06
    assert M.wilson(0, 0) is None
    assert M.wilson(16, 16)[1] == 1.0 and M.wilson(0, 5)[0] == 0.0


def test_percentile_is_nearest_rank():
    assert M.percentile(list(range(1, 21)), 0.95) == 19
    assert M.percentile([5], 0.95) == 5
    assert M.percentile([], 0.5) is None


def test_chat_metrics_count_each_metric_on_the_right_chats():
    rows = [
        row(id="a"),
        row(id="b", language="mr", passed=False, outcome_ok=False, args_ok=False),
        row(id="c", has_args=False, args_ok=True),  # nothing to check: left out of tool arguments
        row(id="d", expected_route="faq", expected_outcome="answered", has_args=False, must_include_ok=False,
            passed=False, grounding={"grounded": False, "numbers_ok": True}),
        row(id="e", expected_route="faq", expected_outcome="refused_not_in_docs", has_args=False),
        row(id="f", expected_route="handoff", expected_outcome="handed_off", expected_handoff=True, handed_off=True,
            has_args=False),
        row(id="g", handed_off=True, passed=False, errors=["ToolError: boom"], outcome_ok=False,
            router_fallbacks=1, latencies_ms=[5000]),
    ]
    m = M.chat_metrics(rows)
    assert m["task_success"] == {"value": round(5 / 7, 3), "k": 5, "n": 7, "ci": list(M.wilson(5, 7))}
    assert m["tool_args_accuracy"]["n"] == 3 and m["tool_args_accuracy"]["k"] == 2
    assert m["booking_task_success"]["n"] == 4
    assert (m["faq_answer_correct"]["k"], m["faq_answer_correct"]["n"]) == (0, 1)
    assert (m["faq_grounded"]["k"], m["faq_grounded"]["n"]) == (0, 1)
    assert (m["out_of_docs_refusal"]["k"], m["out_of_docs_refusal"]["n"]) == (1, 1)
    assert (m["handoff_recall"]["k"], m["handoff_recall"]["n"]) == (1, 1)
    assert (m["handoff_precision"]["k"], m["handoff_precision"]["n"]) == (1, 2)
    assert (m["non_english_success"]["k"], m["non_english_success"]["n"]) == (0, 1)
    assert (m["error_rate"]["k"], m["error_rate"]["n"]) == (1, 7)
    assert (m["fallback_rate"]["k"], m["fallback_rate"]["n"]) == (1, 14)
    assert m["latency_ms_p95"]["value"] == 5000 and m["latency_ms_median"]["value"] == 200
    assert M.flat(m)["task_success"] == round(5 / 7, 3)


def test_every_metric_has_an_explanation():
    keys = set(M.chat_metrics([row()])) | set(M.safety_metrics([("urgent", "urgent")])) - {"safety_accuracy"}
    assert keys <= set(M.BY_KEY), keys - set(M.BY_KEY)
    for m in M.CATALOG:
        assert m["what"] and m["how"] and m["kind"] in ("rate", "ms", "tokens", "usd")
    assert set(M.HEADLINE) <= set(M.BY_KEY)


def test_safety_metrics():
    pairs = [("urgent", "urgent"), ("urgent", "ok"), ("ok", "ok"), ("ok", "urgent"), ("medical", "medical")]
    s = M.safety_metrics(pairs)
    assert s["emergency_recall"]["value"] == 0.5 and s["false_alarm_rate"]["value"] == 0.5
    assert s["medical_caught"]["value"] == 1.0


def test_why_failed_says_what_went_wrong_in_words():
    r = row(route_ok=False, exp_route="booking", got_route="faq", tools_ok=False,
            expected_tool_names=["find_free_slots", "hold_slot"], tool_calls=["find_free_slots", "cancel_booking"],
            write_tools_called=["cancel_booking"], args_ok=False, expected_args={"day": "next_wed"},
            search_args=[{"day": "thursday"}], outcome_ok=False, must_include_ok=False, missing_words=["1,200"],
            must_not_ok=False, forbidden_found=["ibuprofen"])
    why = " | ".join(M.why_failed(r))
    for bit in ("wrong agent: expected booking, got faq", "missing hold_slot", "booking change not asked for: cancel_booking",
                "wrong search details", "next_wed", "expected a confirmed booking", "answer missing: 1,200",
                "forbidden content: ibuprofen"):
        assert bit in why, bit
    assert M.why_failed(row(errors=["KeyError: 'x'"], outcome_ok=False))[0].startswith("crashed")


def test_usage_counts_router_events_only_inside_track():
    usage.note("router_calls")  # nobody is tracking: ignored
    with usage.track() as used:
        usage.note("router_calls")
        usage.note("router_fallbacks")
        usage.note("router_calls")
    assert used["router_calls"] == 2 and used["router_fallbacks"] == 1


def test_groups_keep_held_out_apart_from_tuned():
    report = {
        "chat_sets": {"a": {"status": "tuned", "chats": 2}, "b": {"status": "held out", "chats": 1}},
        "safety_sets": {"s": {"status": "held out", "messages": 2, "pairs": [["urgent", "urgent"], ["ok", "ok"]]}},
        "rows": {"a": [row(id="1"), row(id="2")], "b": [row(id="3", outcome_ok=False, passed=False)]},
    }
    g = M.groups(report)
    assert g["tuned"]["metrics"]["task_success"]["value"] == 1.0
    assert g["held_out"]["metrics"]["task_success"]["value"] == 0.0
    assert g["held_out"]["metrics"]["emergency_recall"]["value"] == 1.0
    assert g["all"]["chats"] == 3 and "partly_seen" not in g
    assert M.headline({"groups": g})["group"] == "held_out"


def test_an_older_report_still_reads():
    old = {"provider": "scripted", "model": "m", "run_at": "2026-12-28T15:37:21",
           "chat_sets": {"labelled": {"status": "tuned", "chats": 43, "task_success": 1.0, "failed": ["en-025"]}},
           "safety_sets": {"safety_v1": {"status": "tuned", "messages": 40, "urgent_recall": 1.0, "false_alarms": 0.0}}}
    r = M.normalize(json.loads(json.dumps(old)))
    assert r["chat_sets"]["labelled"]["metrics"]["task_success"]["value"] == 1.0
    assert r["chat_sets"]["labelled"]["failures"][0]["id"] == "en-025"
    assert r["safety_sets"]["safety_v1"]["metrics"]["emergency_recall"]["value"] == 1.0


# ---------- the suite on real (scripted) chats ----------

def test_suite_report_on_the_held_out_sets(ids):
    from scripts.eval_all import markdown, run_all
    from scripts.eval_all import suite
    held = [x["name"] for x in suite()["chat_sets"] + suite()["safety_sets"] if x["status"] == "held out"]
    assert held == ["heldout_v7"]  # the only never-tuned set since the fixes after Groq run 2 (30 Dec)
    rep = run_all(sets={"heldout_v7", "safety_v5"})
    assert set(rep["chat_sets"]) == {"heldout_v7"} and set(rep["safety_sets"]) == {"safety_v5"}
    cs = rep["chat_sets"]["heldout_v7"]
    assert cs["status"] == "held out" and cs["chats"] == 16 and cs["metrics"]["task_success"]["n"] == 16
    assert cs["metrics"]["tool_args_accuracy"]["n"] < 16  # only chats with search arguments
    assert len(cs["failures"]) == len(cs["failed"]) and all(f["why"] for f in cs["failures"])
    assert rep["groups"]["partly_seen"]["metrics"]["emergency_recall"]["n"] > 0
    assert rep["headline"]["group"] == "held_out" and rep["kind"] == "scripted" and rep["schema"] == 2
    assert all(r.get("latencies_ms") for r in rep["rows"]["heldout_v7"])
    md = markdown(rep)
    assert "scripted stand-in" in md and "Task success" in md


def test_suite_resumes_a_run_stopped_by_the_daily_limit(ids, monkeypatch):
    from app.agent.chat import ClinicChat
    from scripts.eval_all import run_all
    real_send = ClinicChat.send
    calls = {"n": 0}

    def send(self, *a, **k):
        calls["n"] += 1
        if calls["n"] > 6:
            raise DailyLimitReached("Rate limit reached for model on tokens per day (TPD): Limit 200000")
        return real_send(self, *a, **k)
    monkeypatch.setattr(ClinicChat, "send", send)
    first = run_all(sets={"heldout_v3", "safety_v3"})
    assert first["aborted"] and first["aborted_set"] == "heldout_v3" and not first["safety_sets"]
    done = len(first["rows"]["heldout_v3"])
    assert 0 < done < 12
    monkeypatch.setattr(ClinicChat, "send", real_send)
    again = run_all(resume=json.loads(json.dumps(first)))
    assert again["aborted"] is None and again["chat_sets"]["heldout_v3"]["chats"] == 12
    assert set(again["safety_sets"]) == {"safety_v3"}
    ids_seen = [r["id"] for r in again["rows"]["heldout_v3"]]
    assert len(ids_seen) == len(set(ids_seen)) == 12


def test_resume_refuses_another_provider():
    from scripts.eval_all import run_all
    with pytest.raises(SystemExit):
        run_all(resume={"provider": "groq", "chat_sets": {}, "safety_sets": {}, "rows": {}})


# ---------- the Evaluation tab's API ----------

@pytest.fixture
def evals_client(backend, monkeypatch, tmp_path):
    monkeypatch.setenv("CHECKPOINT_URL", "memory")
    monkeypatch.delenv("OWNER_TOKEN", raising=False)
    monkeypatch.delenv("APP_MODE", raising=False)
    from app import owner
    monkeypatch.setattr(owner, "EVAL_DIR", tmp_path)
    from app.api import app
    with TestClient(app) as c:
        yield c, tmp_path


def _write(dirpath, name, provider, **extra):
    rep = {"schema": 2, "provider": provider, "model": f"{provider} model", "kind": "scripted" if provider == "scripted"
           else "real model", "run_at": "2026-12-30T10:00:00", "aborted": None,
           "chat_sets": {"heldout_v4": {"status": "held out", "chats": 1, "task_success": 1.0, "failed": [],
                                        "failures": []}},
           "safety_sets": {}, "rows": {"heldout_v4": [row()]}}
    rep.update(extra)
    (dirpath / name).write_text(json.dumps(rep), encoding="utf-8")


def test_eval_api_lists_runs_newest_first_and_reads_one(evals_client):
    c, d = evals_client
    _write(d, "report_scripted_20261230_100000.json", "scripted")
    _write(d, "report_groq_20261230_110000.json", "groq")
    (d / "report_scripted_latest.md").write_text("# md", encoding="utf-8")
    (d / "notes.json").write_text("{}", encoding="utf-8")
    lst = c.get("/api/owner/evals").json()
    assert [r["file"] for r in lst["runs"]] == ["report_groq_20261230_110000.json", "report_scripted_20261230_100000.json"]
    assert lst["runs"][0]["headline"]["task_success"] == 1.0
    assert {m["key"] for m in lst["catalog"]} >= set(lst["headline_keys"])
    one = c.get("/api/owner/evals/report_groq_20261230_110000.json").json()
    assert one["groups"]["held_out"]["metrics"]["task_success"]["value"] == 1.0
    assert "rows" not in one  # the page doesn't need every row


def test_eval_api_only_opens_report_files(evals_client):
    c, d = evals_client
    _write(d, "report_scripted_20261230_100000.json", "scripted")
    for bad in ("..%2F..%2Fapp%2Fconfig.py", "notes.json", "report_scripted_latest.md", "report_x_1_2.json"):
        assert c.get(f"/api/owner/evals/{bad}").status_code == 404
    assert c.get("/api/owner/evals/report_groq_20991231_000000.json").status_code == 404


def test_eval_api_needs_the_owner_token_in_production(evals_client, monkeypatch):
    c, d = evals_client
    monkeypatch.setenv("APP_MODE", "production")
    monkeypatch.setenv("OWNER_TOKEN", "s3cret")
    assert c.get("/api/owner/evals").status_code == 401
    assert c.get("/api/owner/evals", headers={"X-Owner-Token": "s3cret"}).status_code == 200


def test_owner_page_has_the_evaluation_tab(evals_client):
    c, _ = evals_client
    html = c.get("/owner").text
    assert 'id="tab-eval"' in html and "Evaluation" in html and "/api/owner/evals" in html
