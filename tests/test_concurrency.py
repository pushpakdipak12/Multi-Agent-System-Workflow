"""Many patients trying to take the same time at the same moment."""
import random
import threading
from concurrent.futures import ThreadPoolExecutor

from app.booking import tools
from tests.invariants import assert_no_double_booking

D = "hasya-dental"


def _race(n, fn):
    barrier = threading.Barrier(n)

    def run(i):
        barrier.wait()
        return fn(i)

    with ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(run, range(n)))


def test_twenty_patients_one_slot(ids):
    svc, doc = ids["svc"][(D, "CONSULT")], ids["doc"]["kulkarni"]
    results = _race(20, lambda i: tools.hold_slot(D, f"90000120{i:02d}", svc, doc, "2026-12-29T10:00:00",
                                                  patient_name=f"Racer {i}"))
    wins = [r for r in results if r["ok"]]
    assert len(wins) == 1, results
    assert all(r["error"] == "slot_unavailable" for r in results if not r["ok"])
    assert_no_double_booking()


def test_overlapping_services_race(ids):
    """30 and 60 minute services starting at different times all fight for 10:00-11:00."""
    doc = ids["doc"]["kulkarni"]
    plans = [("SCALING", "10:00"), ("SCALING", "10:15"), ("SCALING", "10:30"), ("WHITENING", "10:00"),
             ("CONSULT", "10:45"), ("FILLING", "10:15"), ("WHITENING", "09:45")] * 3
    results = _race(len(plans), lambda i: tools.hold_slot(
        D, f"90000130{i:02d}", ids["svc"][(D, plans[i][0])], doc, f"2026-12-29T{plans[i][1]}:00",
        patient_name=f"Racer {i}"))
    assert sum(r["ok"] for r in results) >= 1
    assert_no_double_booking()


def test_mixed_load_keeps_invariants(ids):
    """Holds, confirms, cancels and reschedules from 16 threads on one morning."""
    doc = ids["doc"]["kulkarni"]
    codes = ["CONSULT", "SCALING", "FILLING", "XRAY"]
    times = [f"2026-12-29T{h:02d}:{m:02d}:00" for h in range(10, 14) for m in (0, 15, 30, 45)]

    def worker(i):
        rng = random.Random(i)
        phone = f"90000140{i:02d}"
        for _ in range(15):
            r = tools.hold_slot(D, phone, ids["svc"][(D, rng.choice(codes))], doc, rng.choice(times),
                                patient_name=f"Load {i}")
            if not r["ok"]:
                continue
            if rng.random() < 0.8 and tools.confirm_booking(D, r["booking_id"])["ok"]:
                roll = rng.random()
                if roll < 0.3:
                    tools.cancel_booking(D, r["booking_id"])
                elif roll < 0.6:
                    tools.reschedule_booking(D, r["booking_id"], rng.choice(times))
        return True

    _race(16, worker)
    assert_no_double_booking()
