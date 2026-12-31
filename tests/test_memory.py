"""Phase 5: patient memory from bookings, stated preferences, forgetting, and clinic separation."""
from datetime import timedelta

from sqlalchemy import select

from app import clock
from app.agent import memory
from app.agent.chat import ClinicChat
from app.agent.checkpoint import open_checkpointer
from app.booking import tools as core
from app.db import session_scope
from app.models import Booking, Doctor, Patient
from tests.conftest import ANCHOR

D, S = "hasya-dental", "tvacha-skin"
PHONE = "+919000060001"


def _past_visits(ids, n=3, hour=18, doctor_key="patil"):
    """n completed visits at the dental clinic with one doctor, in the evening."""
    clock.set_now(ANCHOR)
    with session_scope() as s:
        doc = s.get(Doctor, ids["doc"][doctor_key])
        svc_id = ids["svc"][(D, "CONSULT")]
        p = s.scalar(select(Patient).where(Patient.clinic_id == D, Patient.phone == PHONE))
        if p is None:
            p = Patient(clinic_id=D, phone=PHONE, name="Meera Kale", created_at=ANCHOR - timedelta(days=200))
            s.add(p)
            s.flush()
        for i in range(n):
            start = (ANCHOR - timedelta(days=30 * (i + 1))).replace(hour=hour, minute=0)
            s.add(Booking(clinic_id=D, patient_id=p.id, doctor_id=doc.id, service_id=svc_id, start_at=start,
                          end_at=start + timedelta(minutes=15), status="completed", price_inr=300,
                          created_at=start - timedelta(days=2)))
        return doc.name


def test_profile_from_past_visits(ids):
    name = _past_visits(ids)
    pr = memory.profile(D, PHONE)
    assert pr["visits"] == 3 and pr["usual_doctor"]["name"] == name
    assert pr["preferred_time"] == {"part": "evening", "said_by_patient": False}
    assert "usually sees" in memory.prompt_line(D, PHONE)


def test_memory_stays_inside_one_clinic(ids):
    _past_visits(ids)
    assert memory.profile(S, PHONE) == {"known": False}
    assert memory.prompt_line(S, PHONE) == ""


def test_usual_doctor_is_offered_first(ids):
    name = _past_visits(ids)
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        r = bot.send(D, PHONE, "I need a check-up on Thursday")
    first = next(l for l in r["reply"].splitlines() if l.strip().startswith("1."))
    assert name in first, r["reply"]


def test_stated_preference_and_forgetting(ids):
    _past_visits(ids, n=1)
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        r = bot.send(D, PHONE, "From now on I prefer Dr. Patil in the mornings")
        assert "keep that in mind" in r["reply"]
        pr = memory.profile(D, PHONE)
        assert "Patil" in pr["usual_doctor"]["name"] and pr["usual_doctor"]["said_by_patient"]
        assert pr["preferred_time"]["part"] == "morning"
        r = bot.send(D, PHONE, "please forget my preferences")
        assert "cleared" in r["reply"]
    pr = memory.profile(D, PHONE)
    assert pr["remember"] is False and "usual_doctor" not in pr and memory.prompt_line(D, PHONE) == ""


def test_this_booking_words_are_not_a_lasting_preference(ids):
    assert memory.preference_in("Thursday evening suits me for a cleaning", D) is None
    assert memory.preference_in("cancel it, bhool jao", D) is None


def test_new_patient_preference_waits_for_a_booking(ids):
    with open_checkpointer("memory") as cp:
        r = ClinicChat(cp).send(D, "+919000060099", "I prefer Dr. Joshi from now on")
    assert "first visit" in r["reply"]


def test_preference_with_a_booking_request_still_books(ids):
    _past_visits(ids, n=1)
    clock.set_now(ANCHOR)
    with open_checkpointer("memory") as cp:
        r = ClinicChat(cp).send(D, PHONE, "From now on I prefer Dr. Patil. Book a check-up on Thursday")
    assert r["routes"] == ["booking"] and r["state"]["step"] == "choosing_slot"
    assert "Patil" in memory.profile(D, PHONE)["usual_doctor"]["name"]
