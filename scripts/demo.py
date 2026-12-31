"""Play the demo conversations against a running server, for screen recording.

    uvicorn app.api:app        (or docker compose up)
    python -m scripts.demo --pause 4

Open http://127.0.0.1:8000/owner in one window and this terminal in another. Each step
sends a patient message to /api/chat, prints the reply, and waits, so the dashboard
updates on screen. Everything is fictional: demo clinics, made-up 90000... numbers.
docs/DEMO_SCRIPT.md has what to say over each step.
"""
import argparse
import os
import time

import httpx

STEPS = [
    ("Booking in Hinglish", "hasya-dental", "9000077001", [
        "Kal shaam ko daant saaf karwana hai", "option 2", "Sneha Patil", "haan, confirm"]),
    ("A price question in the middle of a booking", "tvacha-skin", "9000077002", [
        "I'd like a dermatologist on Thursday evening", "how much is the consultation?", "option 1",
        "Rohit Kulkarni", "yes"]),
    ("Marathi FAQ with its source", "tvacha-skin", "9000077003", ["लेझर हेअर रिमूव्हलसाठी किती पैसे लागतात?"]),
    ("An emergency goes straight to staff", "hasya-dental", "9000077004", ["my kid knocked out a tooth just now!!"]),
    ("Medical advice is refused", "hasya-dental", "9000077005", ["Which painkiller should I take for tooth pain?"]),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--pause", type=float, default=3.0, help="seconds between messages")
    ap.add_argument("--token", default=os.environ.get("OWNER_TOKEN", ""), help="owner token, to answer the handoff")
    args = ap.parse_args()
    c = httpx.Client(base_url=args.url, timeout=120, trust_env=False)
    for title, clinic, phone, turns in STEPS:
        c.post("/api/chat/reset", json={"clinic_id": clinic, "phone": phone})
        print(f"\n=== {title} ({clinic}) ===")
        for text in turns:
            print(f"\n  patient: {text}")
            r = c.post("/api/chat", json={"clinic_id": clinic, "phone": phone, "message": text})
            r.raise_for_status()
            d = r.json()
            print("  agent:   " + d["reply"].replace("\n", "\n           "))
            print(f"           [{' > '.join(d.get('routes') or [])}  {d['ms']} ms]")
            time.sleep(args.pause)
    h = c.get("/api/owner/handoffs", headers={"X-Owner-Token": args.token}).json()["handoffs"]
    urgent = next((x for x in h if x["kind"] == "urgent"), None)
    if urgent:
        print(f"\n=== The clinic answers handoff #{urgent['handoff_id']} from the dashboard ===")
        r = c.post(f"/api/owner/handoffs/{urgent['handoff_id']}/reply", headers={"X-Owner-Token": args.token},
                   json={"text": "Please come in now, Dr. Kulkarni is waiting for you."})
        print("  patient sees: " + r.json()["reply"])
    print("\nDone. The dashboard at /owner now shows these bookings and handoffs.")


if __name__ == "__main__":
    main()
