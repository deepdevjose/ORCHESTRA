import json
from threading import Event

import pytest

from .cadence import evaluate
from .shifts import ShiftFleet, Timing, quotas


def events(fleet, name):
    return [e for e in map(json.loads, fleet.path.read_text().splitlines()) if e["event"] == name]


def slots(fleet, n):
    for _ in range(n * fleet.timing.polls):
        fleet.tick()


def test_apportionment():
    assert quotas(5000, 2) == [[667,667,667,333,333,333], [445,445,444,222,222,222]]
    for n in range(1, 501):
        plan = quotas(n, 2)
        assert sum(map(sum, plan)) == n
        assert abs(sum(plan[0]) - .6*n) <= .5
        for targets in plan:
            assert min(targets[:3]) >= max(targets[3:])


def test_two_ten_minute_shifts_with_independent_clock(tmp_path):
    now = 0.
    f = ShiftFleet(tmp_path, "P08", clock=lambda: now)
    try:
        with pytest.raises(ValueError, match="agree"):
            f.start()
        f.start(manual=True)
        for _ in range(5000):
            now += f.next_delay()
            f.tick()
            # Assume prediction completes before the next sample in virtual time.
            for pending in f.pending:
                if pending:
                    pending[0].result(timeout=5)
            if f.status == "complete":
                break
        shifts = events(f, "shift_complete")
        assert [sum(s["pieces"]) for s in shifts] == [300, 200]
        assert [s["elapsed_seconds"] for s in shifts] == pytest.approx([600., 600.])
        assert f.elapsed() == 600.
    finally:
        f.close()


def test_review_timeout_is_real_time_and_overrun_keeps_quota(tmp_path):
    now = 0.
    f = ShiftFleet(tmp_path, "P09", timing=Timing(shift_seconds=10), clock=lambda: now)
    try:
        f.start(manual=True)
        f.open_review(0, 2, "prediction")
        ticket = f.tickets[0]["id"]
        now = 59.
        assert f.view()["robots"][0]["review_left"] == 1.
        assert f.cycle == 1 and not f.done(0) and f.next_delay() > 0
        now = 60.
        with pytest.raises(ValueError, match="expired"):
            f.decide(dict(ticket=ticket, robot=0, cycle=1, action=0))
        slots(f, 1)
        assert events(f, "review_closed")[0]["source"] == "timeout"
    finally:
        f.close()


@pytest.mark.parametrize("order", [1, 101, 500])
def test_complete_without_operator(tmp_path, order):
    f = ShiftFleet(tmp_path, "P01", order=order, timing=Timing(polls=3, response_slots=2),
                   infer=lambda s: 0.)
    try:
        assert f.view()["shift"]["status"] == "ready"
        f.start(manual=True)
        slots(f, 500)
        assert f.status == "complete"
        assert [e["pieces"] for e in events(f, "shift_complete")] == f.plan
        assert sum(c.pieces for c in f.cells) == order
        assert len(events(f, "sample")) == 3*(order+f.failures)
        assert all(e["signals"]["welding"] for e in events(f, "sample"))
        assert not any(e["responded"] for e in events(f, "review_closed"))
        assert all(c.assigned == 0 for c in f.cells)
    finally:
        f.close()


def test_slow_prediction_does_not_stop_polls_or_production(tmp_path):
    gate = Event()
    entered = Event()
    def slow(signals):
        entered.set()
        gate.wait(4)
        return 80
    f = ShiftFleet(tmp_path, "P02", timing=Timing(interval=2), infer=slow)
    f.start(manual=True)
    try:
        slots(f, 2)
        f.view()
        assert not entered.is_set()
        slots(f, 1)
        assert entered.wait(1)
        slots(f, 3)
        assert f.cells[0].pieces == 5
        assert events(f, "prediction_busy")
        gate.set()
        f.pending[0][0].result(timeout=2)
        slots(f, 1)
        assert events(f, "prediction_stale")
        assert f.tickets[0] is None
    finally:
        gate.set()
        f.close()


def test_answer_tied_to_alert_and_applied_at_boundary(tmp_path):
    f = ShiftFleet(tmp_path, "P03", timing=Timing(interval=1), infer=lambda s: 60.)
    try:
        f.start(manual=True)
        slots(f, 2)
        f.pending[0][0].result(timeout=2)
        f.tick()
        ticket = f.view()["robots"][0]["ticket"]
        assert ticket
        body = dict(cycle=1, ticket=ticket, robot=0, action=2, clicked_at="2027-01-01T10:00:00.000Z")
        with pytest.raises(ValueError):
            f.decide(body | {"ticket": "expired"})
        f.last[0] = dict(score=64.125, piece=1)
        receipt = f.decide(body | dict(human_urgency_score=0, confidence=90, staff=10))
        answer = events(f, "review_answer")[0]
        assert answer["human"] == receipt
        assert receipt["robot_id"] == "A01" and receipt["staff"] == 2
        assert receipt["clicked_at"] == "2027-01-01T10:00:00+00:00"
        assert "human_urgency_score" not in receipt and "confidence" not in receipt
        assert receipt["robot_urgency"] == answer["before"][0]["orchestra_urgency"] == 64.125
        with pytest.raises(ValueError):
            f.decide(body)
        assert f.cells[0].pieces == 1
        slots(f, 2)
        event = events(f, "review_closed")[0]
        assert event["responded"] and event["ticket"] == ticket
        assert event["outcome"]["executed_action"] == 2
        assert event["outcome"]["pieces"] == 2
        assert f.cycle == 1
    finally:
        f.close()


def test_alarm_timeout_and_prediction_error(tmp_path):
    def broken(s):
        raise RuntimeError()
    f = ShiftFleet(tmp_path, "P04", timing=Timing(interval=1, response_slots=2), infer=broken)
    try:
        f.start(manual=True)
        f.cells[0].wear = 1.
        slots(f, 2)
        assert f.tickets[0]["reason"] == "alarm"
        with pytest.raises(RuntimeError):
            f.pending[1][0].result(timeout=2)
        slots(f, 6)
        assert f.cells[0].alarm == 0
        assert events(f, "prediction_error")[0]["error"] == "RuntimeError"
        closed = events(f, "review_closed")[0]
        assert not closed["responded"] and closed["outcome"]["executed_action"] == 4
        service = events(f, "service_complete")[0]
        assert service["ticket"] == closed["ticket"] and service["outcome"]["alarm_code"] == 0
        assert f.cells[1].pieces > 1
    finally:
        f.close()


def test_cadence_history_resets_after_failure_or_shift():
    piece = ("piece", dict(warning=.4, production_load=.9, predicted_urgency=50, orchestra_urgency=50))
    trace = [piece, ("failure", None), ("failure", None), piece, ("shift_end", None), ("failure", None)]
    assert evaluate(trace, Timing(interval=1))["warned_5"] == 1
    assert evaluate(trace, Timing(interval=5))["requests"] == 0
    assert evaluate(trace, Timing(interval=5, adaptive=True))["requests"] == 2


def test_record_blocked_and_expired_reviews(tmp_path):
    f = ShiftFleet(tmp_path, "P06", timing=Timing(response_slots=1))
    try:
        f.start(manual=True)
        body = dict(cycle=1, action=4)
        for i in range(5):
            f.open_review(i, 4, "prediction")
            request = body | dict(robot=i, ticket=f.tickets[i]["id"])
            if i < 4:
                f.decide(request)
        slots(f, 1)
        with pytest.raises(ValueError):
            f.decide(request)
        slots(f, 1)
        closed = events(f, "review_closed")
        assert [(e["source"], e["status"]) for e in closed] == [
            ("human", "executed")]*3 + [("human", "blocked"), ("timeout", "blocked")]
        assert closed[-1]["outcome"]["executed_action"] is None
        assert f.available() == 1
    finally:
        f.close()


def test_new_alarm_invalidates_same_slot_prediction(tmp_path):
    f = ShiftFleet(tmp_path, "P07", timing=Timing(interval=1), infer=lambda s: 60.)
    try:
        f.start(manual=True)
        slots(f, 2)
        f.pending[0][0].result(timeout=2)
        f.cells[0].wear = 1.
        slots(f, 1)
        old = events(f, "review_closed")[0]
        assert old["status"] == "alarm"
        assert f.tickets[0]["id"] != old["ticket"]
        with pytest.raises(ValueError):
            f.decide(dict(ticket=old["ticket"], robot=0, cycle=1, consent=True, action=0,
                          staff=0, confidence=90, human_urgency_score=20))
    finally:
        f.close()
