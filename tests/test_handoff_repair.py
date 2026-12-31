"""A chat waiting for staff must always have a request staff can see.
Pushpak's Windows run: after reloading the demo data, a /chat conversation stayed paused
("Your message is with the clinic team") while the dashboard showed nothing to answer."""
import sys

from sqlalchemy import delete, select

from app import db
from app.agent.chat import ClinicChat
from app.agent.checkpoint import clear_chats, open_checkpointer
from app.models import Handoff

D, S = "hasya-dental", "tvacha-skin"
PHONE, OTHER = "9000037201", "9000037202"
MEDICAL = "I have a red itchy rash on my arm. Is it fungal?"


def _wipe_handoffs():
    with db.session_scope() as s:
        s.execute(delete(Handoff))


def test_lost_request_comes_back_for_staff(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        assert bot.send(S, PHONE, MEDICAL)["paused"]
        _wipe_handoffs()                      # what reloading the demo data did
        assert bot.open_handoffs(S) == []
        r = bot.send(S, PHONE, "Hi can u cancel my booking")
        assert r["paused"] and r["handoff_restored"] and "handoff" in r["routes"]
        [h] = bot.open_handoffs(S)
        assert h["kind"] == "medical" and h["phone"].endswith(PHONE)
        assert MEDICAL in h["patient_message"] and "cancel my booking" in h["patient_message"]
        assert r["state"]["handoff_id"] == h["handoff_id"]
        # A second message adds to the same request, it doesn't open another one.
        r2 = bot.send(S, PHONE, "When is my appointment?")
        assert not r2["handoff_restored"] and len(bot.open_handoffs(S)) == 1
        assert "When is my appointment?" in bot.open_handoffs(S)[0]["patient_message"]
        # Staff can answer it, and the agent takes the chat back.
        out = bot.staff_reply(h["handoff_id"], "Please send a photo of the rash.")
        assert "photo" in out["reply"] and not bot.paused(S, PHONE)
        assert bot.open_handoffs(S) == []


def test_emergency_in_a_lost_chat_stays_with_staff_as_urgent(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        bot.send(S, PHONE, MEDICAL)
        _wipe_handoffs()
        r = bot.send(S, PHONE, "now my lips and eyes are swelling and I can't breathe properly")
        assert r["urgent"] and r["paused"] and "108" in r["reply"] and r["handoff_restored"]
        [h] = bot.open_handoffs(S)
        assert h["kind"] == "urgent" and "can't breathe" in h["patient_message"]
        assert bot.paused(S, PHONE)           # never carries on by itself


def test_a_reused_request_number_never_mixes_two_patients(ids):
    with open_checkpointer("memory") as cp:
        bot = ClinicChat(cp)
        bot.send(S, PHONE, MEDICAL)
        _wipe_handoffs()
        # After a reload, ids start again from 1, so another patient's request can get the
        # number this chat still remembers.
        first = bot.send(D, OTHER, "Is it safe to take ibuprofen after an extraction?")["state"]["handoff_id"]
        bot.graph.update_state(bot._config(S, PHONE), {"handoff_id": first}, as_node="handoff")
        r = bot.send(S, PHONE, "hello? anyone there")
        assert r["handoff_restored"] and r["state"]["handoff_id"] != first
        with db.session_scope() as s:
            other = s.get(Handoff, first)
            assert "anyone there" not in other.patient_message and other.clinic_id == D
        mine = [h for h in bot.open_handoffs(S) if h["phone"].endswith(PHONE)]
        assert len(mine) == 1 and "anyone there" in mine[0]["patient_message"]


def test_clear_chats_removes_only_the_demo_clinics(tmp_path, ids):
    url = f"sqlite:///{tmp_path / 'checkpoints.db'}"
    with open_checkpointer(url) as cp:
        bot = ClinicChat(cp)
        bot.send(S, PHONE, MEDICAL)
        bot.send(D, OTHER, "What are your timings?")
        cp.put({"configurable": {"thread_id": "real-clinic:+919000000000", "checkpoint_ns": ""}},
               {"v": 1, "id": "1ef00000-0000-6000-8000-000000000001", "ts": "2026-12-28T09:00:00+00:00",
                "channel_values": {}, "channel_versions": {}, "versions_seen": {}}, {}, {})
    assert clear_chats([D, S], url) == 2
    with open_checkpointer(url) as cp:
        left = {c.config["configurable"]["thread_id"] for c in cp.list(None)}
        assert left == {"real-clinic:+919000000000"}
        assert not ClinicChat(cp).paused(S, PHONE)


def test_reloading_the_demo_data_clears_saved_chats(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    from scripts import seed_demo
    monkeypatch.setattr(sys, "argv", ["seed_demo", "--no-snapshot", "--no-history"])
    seed_demo.main()
    with open_checkpointer("sqlite:///./checkpoints.db") as cp:
        bot = ClinicChat(cp)
        assert bot.send(S, PHONE, MEDICAL)["paused"]
    seed_demo.main()
    assert "cleared 1 saved chats" in capsys.readouterr().out
    with open_checkpointer("sqlite:///./checkpoints.db") as cp:
        bot = ClinicChat(cp)
        assert not bot.paused(S, PHONE)
        assert not bot.send(S, PHONE, "What are your timings?")["paused"]
    monkeypatch.setattr(sys, "argv", ["seed_demo", "--no-snapshot", "--no-history", "--keep-chats"])
    with open_checkpointer("sqlite:///./checkpoints.db") as cp:
        ClinicChat(cp).send(S, PHONE, MEDICAL)
    seed_demo.main()
    with open_checkpointer("sqlite:///./checkpoints.db") as cp:
        assert ClinicChat(cp).paused(S, PHONE)
