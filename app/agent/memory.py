"""What the agent remembers about a returning patient, always inside one clinic.

It is built from the clinic's own booking records, not from chat text: completed visits,
the doctor and service they see most, and the time of day they pick. Two things the patient
can say change it: "I prefer Dr. Joshi" / "evenings suit me" (saved), and "forget my
preferences" (cleared, and nothing more is inferred until they book and say otherwise).
"""
from collections import Counter

from sqlalchemy import select

from app.agent.nlp import part_of_day
from app.booking.phone import normalize_phone
from app.db import session_scope
from app.models import Booking, Doctor, Patient

PARTS = {"morning": (0, 12), "afternoon": (12, 17), "evening": (17, 24)}


def _part(hour: int) -> str:
    return next(k for k, (a, b) in PARTS.items() if a <= hour < b)


def profile(clinic_id: str, phone: str) -> dict:
    phone = normalize_phone(phone)
    with session_scope() as s:
        p = s.scalar(select(Patient).where(Patient.clinic_id == clinic_id, Patient.phone == phone))
        if p is None:
            return {"known": False}
        out = {"known": True, "name": p.name, "remember": p.remember}
        if not p.remember:
            return out
        done = list(s.scalars(select(Booking).where(Booking.clinic_id == clinic_id, Booking.patient_id == p.id,
                                                    Booking.status == "completed").order_by(Booking.start_at)))
        out["visits"] = len(done)
        if done:
            last = done[-1]
            out["last_visit"] = {"date": last.start_at.date().isoformat(), "service": last.service.name,
                                 "doctor": last.doctor.name}
            out["usual_service"] = Counter(b.service.name for b in done).most_common(1)[0][0]
        doc_id = p.preferred_doctor_id
        if doc_id is None and len(done) >= 2:
            (top, n), = Counter(b.doctor_id for b in done).most_common(1)
            doc_id = top if n >= 2 else None
        if doc_id:
            d = s.get(Doctor, doc_id)
            if d and d.active and d.clinic_id == clinic_id:
                out["usual_doctor"] = {"id": d.id, "name": d.name, "said_by_patient": p.preferred_doctor_id == d.id}
        if p.preferred_time:
            out["preferred_time"] = {"part": p.preferred_time, "said_by_patient": True}
        elif len(done) >= 3:
            (part, n), = Counter(_part(b.start_at.hour) for b in done).most_common(1)
            if n * 3 >= len(done) * 2:  # two thirds of visits
                out["preferred_time"] = {"part": part, "said_by_patient": False}
        return out


def prompt_line(clinic_id: str, phone: str) -> str:
    pr = profile(clinic_id, phone)
    if not pr.get("known") or not pr.get("remember") or not pr.get("visits") and "usual_doctor" not in pr \
            and "preferred_time" not in pr:
        return ""
    bits = [f"{pr.get('visits', 0)} past visits"]
    if pr.get("last_visit"):
        lv = pr["last_visit"]
        bits.append(f"last {lv['service']} with {lv['doctor']} on {lv['date']}")
    if pr.get("usual_doctor"):
        bits.append(f"usually sees {pr['usual_doctor']['name']}")
    if pr.get("preferred_time"):
        bits.append(f"prefers {pr['preferred_time']['part']}s")
    return ("PATIENT HISTORY (this clinic only; use it to suggest, never to decide for them): "
            + "; ".join(bits) + "\n")


def usual_doctor_id(clinic_id: str, phone: str) -> int | None:
    d = profile(clinic_id, phone).get("usual_doctor")
    return d["id"] if d else None


def save_preference(clinic_id: str, phone: str, doctor_id: int | None = None, part: str | None = None) -> bool:
    """False when there is no patient record yet (they haven't booked here)."""
    with session_scope() as s:
        p = s.scalar(select(Patient).where(Patient.clinic_id == clinic_id, Patient.phone == normalize_phone(phone)))
        if p is None:
            return False
        p.remember = True
        if doctor_id:
            p.preferred_doctor_id = doctor_id
        if part:
            p.preferred_time = part
        return True


def forget(clinic_id: str, phone: str) -> bool:
    with session_scope() as s:
        p = s.scalar(select(Patient).where(Patient.clinic_id == clinic_id, Patient.phone == normalize_phone(phone)))
        if p is None:
            return False
        p.preferred_doctor_id, p.preferred_time, p.remember = None, None, False
        return True


FORGET = ["forget my preferences", "forget my preference", "forget what you know", "don't remember my",
          "do not remember my", "delete my preferences", "stop remembering", "yaad mat rakho", "pasand bhool jao",
          "पसंद भूल जाओ", "याद मत रखो", "aavad visrun ja", "आवड विसरून जा", "lakshat theu naka", "लक्षात ठेवू नका"]
# Only lasting wishes; "Thursday evening suits me" is about this booking, not every booking.
PREFER = ["i prefer", "i'd prefer", "i would prefer", "always book me with", "always with", "always in the",
          "from now on", "in future", "next time onwards", "hamesha", "हमेशा", "nehmi", "नेहमी", "zyada pasand"]


def preference_in(text: str, clinic_id: str) -> dict | None:
    """{"forget": True} or {"doctor_id": .., "part": ..} when the patient states a lasting preference."""
    t = text.lower()
    if any(w in t for w in FORGET):
        return {"forget": True}
    if not any(w in t for w in PREFER):
        return None
    out = {}
    with session_scope() as s:
        for d in s.scalars(select(Doctor).where(Doctor.clinic_id == clinic_id, Doctor.active)):
            last = d.name.replace("Dr. ", "").split()[-1].lower()
            if last in t:
                out["doctor_id"] = d.id
                break
    after, before = part_of_day(t)
    if after:
        out["part"] = _part(int(after[:2]))
    elif before:
        out["part"] = "morning"
    return out or None
