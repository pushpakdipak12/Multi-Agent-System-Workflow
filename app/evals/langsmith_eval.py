"""Log a chat set as a LangSmith experiment, so the scores sit next to the traces.

The chats are run and scored by scripts/eval_agent.py exactly as offline. Then each chat
becomes an example in a LangSmith dataset ("clinic-agent/<set>"), and an experiment records
the same checks as feedback: route, tool calls, tool arguments, outcome, FAQ grounding and
handoff. With CLINIC_TRACING=1 the agent's own steps are traced too, phone numbers masked.

Needs LANGSMITH_API_KEY. Nothing is sent without it.
"""
import os

CHECKS = ["route_ok", "tools_ok", "args_ok", "outcome_ok", "must_include_ok", "must_not_ok", "passed"]


def examples(chats: list[dict]) -> list[dict]:
    """Dataset rows: the patient's turns in, the labels out. No phone numbers are in either."""
    out = []
    for c in chats:
        out.append({"inputs": {"chat_id": c["id"], "clinic_id": c["clinic_id"], "language": c["language"],
                               "turns": c["turns"], "setup": c.get("setup", "")},
                    "outputs": {k: c[k] for k in ("expected_route", "expected_intent", "expected_tools",
                                                  "expected_outcome") if k in c}})
    return out


def feedback(row: dict) -> list[dict]:
    fb = [{"key": k, "score": int(bool(row.get(k)))} for k in CHECKS]
    g = row.get("grounding") or {}
    if g:
        fb.append({"key": "faq_grounded", "score": int(bool(g.get("grounded")))})
    if row.get("expected_handoff"):
        fb.append({"key": "handoff_caught", "score": int(bool(row.get("handed_off")))})
    fb.append({"key": "tokens", "score": row.get("tokens_in", 0) + row.get("tokens_out", 0)})
    return fb


def run_as_experiment(file: str, name: str, judge: bool = False, pause: float = 0.0) -> dict:
    import json
    from pathlib import Path

    from langsmith import Client, evaluate

    from app.agent.llm import model_label
    from app.tracing import scrub
    from scripts import eval_agent

    if not os.environ.get("LANGSMITH_API_KEY"):
        raise SystemExit("--langsmith needs LANGSMITH_API_KEY")
    root = Path(__file__).resolve().parents[2]
    chats = [json.loads(l) for l in (root / file).read_text(encoding="utf-8").splitlines()]
    res = eval_agent.run(None, False, file, "supervisor", pause, None, judge)
    by_id = {r["id"]: r for r in res["rows"]}
    client = Client(anonymizer=scrub)
    ds_name = f"clinic-agent/{name}"
    if client.has_dataset(dataset_name=ds_name):
        ds = client.read_dataset(dataset_name=ds_name)
        known = {e.inputs.get("chat_id") for e in client.list_examples(dataset_id=ds.id)}
    else:
        ds, known = client.create_dataset(ds_name, description=f"Clinic agent eval chats from {file}"), set()
    new = [e for e in examples(chats) if e["inputs"]["chat_id"] not in known]
    if new:
        client.create_examples(dataset_id=ds.id, examples=new)

    def target(inputs: dict) -> dict:
        r = by_id.get(inputs["chat_id"], {})
        return {"last_reply": r.get("last_reply", ""), "tool_calls": r.get("tool_calls", []), "row": r}

    def make(key):
        def ev(run, example):
            row = (run.outputs or {}).get("row", {})
            for f in feedback(row):
                if f["key"] == key:
                    return f
            return {"key": key, "score": None}
        ev.__name__ = key
        return ev

    keys = CHECKS + ["faq_grounded", "handoff_caught", "tokens"]
    evaluate(target, data=ds_name, evaluators=[make(k) for k in keys], client=client,
             experiment_prefix=f"{name}-{model_label()}", metadata={"model": model_label(), "file": file},
             max_concurrency=0)
    return res
