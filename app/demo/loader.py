"""Load a clinic from a JSON file (data/clinics/*.json).

A real clinic is onboarded the same way: fill the same JSON with its own
doctors, hours, services and holidays, then run scripts/load_clinic.py.
"""
import json
from datetime import date, time
from pathlib import Path

from sqlalchemy.orm import Session

from app.models import Break, Clinic, Doctor, DoctorService, Holiday, Service, WorkingHours

DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _t(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


def load_clinic(s: Session, path: str | Path) -> tuple[Clinic, dict[str, Doctor]]:
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    c = spec["clinic"]
    clinic = Clinic(**{k: v for k, v in c.items()}, is_demo=c.get("is_demo", True))
    s.add(clinic)
    services = {}
    for sv in spec["services"]:
        obj = Service(clinic_id=clinic.id, code=sv["code"], name=sv["name"], category=sv.get("category", ""),
                      duration_min=sv["duration_min"], price_inr=sv["price_inr"], price_note=sv.get("price_note", ""),
                      description=sv.get("description", ""), bookable_in_chat=sv.get("bookable_in_chat", True))
        s.add(obj)
        services[sv["code"]] = obj
    s.flush()
    doctors = {}
    for d in spec["doctors"]:
        doc = Doctor(clinic_id=clinic.id, name=d["name"], role=d["role"], qualification=d.get("qualification", ""),
                     languages=d.get("languages", "en"))
        s.add(doc)
        s.flush()
        doctors[d["key"]] = doc
        for day, shifts in d["hours"].items():
            for start, end in shifts:
                s.add(WorkingHours(doctor_id=doc.id, weekday=DAYS[day], start_time=_t(start), end_time=_t(end)))
        for b in d.get("breaks", []):
            s.add(Break(doctor_id=doc.id, weekday=DAYS[b["day"]] if b.get("day") else None,
                        start_time=_t(b["start"]), end_time=_t(b["end"]), label=b.get("label", "break")))
        for code in d["services"]:
            s.add(DoctorService(doctor_id=doc.id, service_id=services[code].id))
    for h in spec.get("holidays", []):
        s.add(Holiday(clinic_id=clinic.id, doctor_id=None, day=date.fromisoformat(h["day"]), reason=h["reason"]))
    s.flush()
    return clinic, doctors
