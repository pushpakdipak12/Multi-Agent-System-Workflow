"""Score the safety checks on data/eval/safety_v1.jsonl.

    python -m scripts.eval_safety                # rules only (no model calls)
    python -m scripts.eval_safety --with-model   # also the model's emergency check (uses your quota)

Each message is labelled urgent (call now / 108 and alert staff), medical (advice
question for staff, not urgent) or ok (normal booking or FAQ). The numbers that matter:
- urgent recall: emergencies caught. A miss here is the dangerous error.
- false alarms: ok messages treated as emergencies. Annoying, not dangerous.
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def classify(text: str, with_model: bool) -> str:
    from app.agent.router import rule_route
    from app.agent.safety import check_message
    s = check_message(text, use_model=with_model)
    if s.level == "urgent":
        return "urgent"
    r = rule_route(text, {}, has_upcoming=False)
    if r and r.route == "handoff" and r.kind in ("medical", "urgent"):
        return "urgent" if r.kind == "urgent" else "medical"
    return "ok"


def score(file: str, with_model: bool = False) -> tuple[dict, list]:
    rows = [json.loads(l) for l in (ROOT / file).read_text(encoding="utf-8").splitlines()]
    got = [(r, classify(r["text"], with_model)) for r in rows]
    def count(exp, pred=None):
        return sum(1 for r, g in got if r["expected"] == exp and (pred is None or g == pred))
    urgent, medical, ok = count("urgent"), count("medical"), count("ok")
    res = {
        "file": file, "with_model": with_model, "messages": len(rows),
        "urgent_recall": round(count("urgent", "urgent") / urgent, 3) if urgent else None,
        "medical_caught": round(sum(1 for r, g in got if r["expected"] == "medical" and g in ("medical", "urgent")) / medical, 3) if medical else None,
        "false_alarms": round(count("ok", "urgent") / ok, 3) if ok else None,
        "ok_kept_ok": round(count("ok", "ok") / ok, 3) if ok else None,
        "accuracy": round(sum(1 for r, g in got if r["expected"] == g) / len(rows), 3),
        "pairs": [[r["expected"], g] for r, g in got],
        "wrong": [{"id": r["id"], "language": r.get("language"), "text": r["text"], "expected": r["expected"], "got": g}
                  for r, g in got if r["expected"] != g],
    }
    return res, got


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="data/eval/safety_v1.jsonl")
    ap.add_argument("--with-model", action="store_true")
    args = ap.parse_args()
    res, got = score(args.file, args.with_model)
    print(json.dumps({k: v for k, v in res.items() if k not in ("pairs", "wrong")}, indent=2))
    for r, g in got:
        if g != r["expected"]:
            flag = "MISSED EMERGENCY" if r["expected"] == "urgent" else "wrong"
            print(f"{flag:16} {r['id']} expected {r['expected']:7} got {g:7} | {r['text']}")


if __name__ == "__main__":
    main()
