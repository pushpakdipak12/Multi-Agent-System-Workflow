import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import app
from app.demo.loader import DAYS

ROOT = Path(__file__).resolve().parents[1]


def test_api_book_flow(ids):
    c = TestClient(app)
    svc = ids["svc"][("hasya-dental", "CONSULT")]
    r = c.get("/clinics/hasya-dental/slots", params={"service_id": svc, "day": "2026-12-29"}).json()
    first = r["slots"][0]
    h = c.post("/clinics/hasya-dental/holds", json={"phone": "9000015001", "service_id": svc,
               "doctor_id": first["doctor_id"], "start_at": first["start_at"], "patient_name": "Api Test"}).json()
    assert h["ok"]
    assert c.post(f"/clinics/hasya-dental/bookings/{h['booking_id']}/confirm").json()["status"] == "confirmed"
    got = c.get("/clinics/hasya-dental/patients/9000015001/bookings").json()
    assert got["bookings"][0]["booking_id"] == h["booking_id"]


def test_sample_chats_match_the_demo_clinics():
    routes = {"booking", "manage_booking", "faq", "handoff", "greeting", "refuse"}
    tools_ok = {"list_services", "list_doctors", "find_free_slots", "hold_slot", "confirm_booking",
                "cancel_booking", "reschedule_booking", "get_patient_bookings"}
    codes = {}
    for f in (ROOT / "data/clinics").glob("*.json"):
        spec = json.loads(f.read_text(encoding="utf-8"))
        codes[spec["clinic"]["id"]] = {s["code"] for s in spec["services"]}
        for d in spec["doctors"]:
            assert set(d["hours"]) <= set(DAYS) and set(d["services"]) <= codes[spec["clinic"]["id"]]
    lines = (ROOT / "data/eval/sample_chats.jsonl").read_text(encoding="utf-8").splitlines()
    seen = set()
    for line in lines:
        chat = json.loads(line)
        assert chat["id"] not in seen
        seen.add(chat["id"])
        assert chat["expected_route"] in routes and chat["clinic_id"] in codes and chat["turns"]
        for call in chat["expected_tools"]:
            assert call["tool"] in tools_ok
            svc = call.get("args", {}).get("service")
            if svc:
                assert svc in codes[chat["clinic_id"]], (chat["id"], svc)
    assert len(lines) >= 40
