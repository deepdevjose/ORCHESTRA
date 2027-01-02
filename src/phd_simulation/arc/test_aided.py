"""Regression tests for the conference protocol. No participant sessions are used."""
import json
from collections import Counter
from dataclasses import replace

import pytest

from .aided_report import automatic_reference, summarize
from .policy import PREDICTOR_CASES, predict, vector
from .routing import Router, Routing
from .shifts import ShiftFleet, Timing
from .simulation import Cell
from .uncertainty import CALIBRATION, CHECK_CASES, Forecast, check, estimator

CLEAR = Forecast(58., 2., .5, 1., "current_a")
AMBIGUOUS = replace(CLEAR, score=51.)


def records(f):
    return list(map(json.loads, f.path.read_text().splitlines()))


def tick(f, count):
    for _ in range(count):
        f.tick()
        for future in f.pending:
            if future:
                future[0].result(timeout=5)


def test_reference_fit_and_observable_inputs():
    assert set(PREDICTOR_CASES).isdisjoint(CALIBRATION)
    assert set(CHECK_CASES).isdisjoint(set(PREDICTOR_CASES) | set(CALIBRATION))
    report = check()
    assert 0 < report["coverage"] <= 1 and 0 < report["mean_width"] < 100
    c = Cell(88, True)
    c.advance(0, 10)
    c.advance(0, 10)
    s = c.signals()
    before = estimator()(s)
    c.wear = 1.
    assert before == estimator()(s) and before.score == predict(s)
    for key in ["risk", "wear", "failure", "maintenance_urgency_score"]:
        with pytest.raises(ValueError):
            estimator()(s | {key: 0.9})
    with pytest.raises(ValueError):
        replace(before, radius=float("nan"))


def test_interval_flags_and_warning_floor():
    assert not CLEAR.evidence(0)["flags"]
    assert AMBIGUOUS.evidence(0)["flags"] == ["action_boundary"]
    assert AMBIGUOUS.evidence(70)["flags"] == ["warning_conflict"]
    assert replace(CLEAR, max_z=4).evidence(0)["flags"] == ["unusual_signal"]
    assert replace(CLEAR, score=1).evidence(0)["lower"] == 0
    assert replace(CLEAR, score=99).evidence(0)["upper"] == 100
    assert replace(CLEAR, score=33).evidence(0)["low_action"] == 0
    assert replace(CLEAR, score=33).evidence(0)["high_action"] == 1


def test_random_comparator_and_online_cap():
    batch = {i: (AMBIGUOUS if i < 3 else CLEAR).evidence(0) for i in range(6)}
    selective = Router(Routing())
    randomized = Router(Routing("random"))
    repeat = Router(Routing("random"))
    assert not selective.select({4: CLEAR.evidence(0)})[4]["review"]
    for r in randomized, repeat:
        r.select({4: CLEAR.evidence(0)})
    for _ in range(10):
        choices = selective.select(batch)
        control = randomized.select(batch)
        assert control == repeat.select(batch)
        assert sum(e["review"] for e in choices.values()) == sum(e["review"] for e in control.values())
        assert all(not choices[i]["review"] for i in range(3, 6))
        assert 0 < selective.requested <= selective.eligible//4
    with pytest.raises(ValueError):
        Routing("automatic", allow_manual=True)
    with pytest.raises(ValueError):
        Routing(budget=float("nan"))


def test_click_preserves_opening_and_live_forecasts(tmp_path):
    f = ShiftFleet(tmp_path, "P99", routing=Routing(budget=1), timing=Timing(interval=1, polls=2),
                   infer=lambda _: AMBIGUOUS, clock=lambda: 0.)
    try:
        f.start(manual=True)
        tick(f, 5)
        row = f.view()["robots"][0]
        assert row["ticket"] and not row["manual"] and row["review_evidence"]["radius"] == 2
        assert vector(row).shape == (9,)
        f.infer = lambda _: CLEAR
        tick(f, 2)
        row = f.row(0)
        assert row["ticket"] and row["recommended_action"] == 1
        assert row["review_evidence"]["score"] == 51 and row["forecast"]["score"] == 58
        response = f.decide(dict(cycle=1, robot=0, ticket=row["ticket"], action=2))
        assert response["forecast_at_click"] == row["forecast"]
        tick(f, 3)
        event, = [e for e in records(f) if e["event"] == "review_closed" and e["ticket"] == row["ticket"]]
        assert event["source"] == "human" and event["outcome"]["executed_action"] == 2
    finally:
        f.close()


def test_immediate_and_alarm_dispatch_do_not_count_as_reviews(tmp_path):
    f = ShiftFleet(tmp_path, "P99", routing=Routing(), timing=Timing(interval=1, polls=2),
                   infer=lambda _: CLEAR)
    try:
        f.start(manual=True)
        f.cells[0].wear = 1.
        tick(f, 4)
        assert f.tickets[0]["automatic"] and f.row(0)["ticket"] is None
        with pytest.raises(ValueError):
            f.decide(dict(robot=0, cycle=1, ticket=f.tickets[0]["id"], action=0))
        tick(f, 2)
        assert f.cells[0].job == 4
        assert any(e["event"] == "automatic_closed" and e["outcome"]["executed_action"] == 2
                   for e in records(f))
        assert f.available() >= 0
        assert not any(e["event"] == "review_answer" for e in records(f))
    finally:
        f.close()


@pytest.mark.parametrize("mode", ["selective", "random", "all", "automatic"])
def test_complete_shift_accounting(tmp_path, mode):
    now = 0.
    f = ShiftFleet(tmp_path, "P99", routing=Routing(mode), clock=lambda: now)
    try:
        f.start(manual=True)
        while f.status=="running" and f.poll<2000:
            now += f.next_delay()
            tick(f, 1)
        assert f.status=="complete"
        log = records(f)
        assert log[0]["schema"] == "arc-v2.aided.1"
        counts = Counter(e["event"] for e in log)
        assert counts["review_open"] == counts["review_closed"] == f.router.requested
        assert counts["automatic_open"] == counts["automatic_closed"] == counts["automatic_dispatch"]
        assert counts["prediction"] == counts["routing"]+counts["routing_skipped"]
        assert counts["routing"] == f.router.eligible
        assert not counts["review_answer"] and not counts["prediction_error"]
        order, summary = summarize(f.path)
        assert summary["downtime"] == f.downtime and summary["failures"] == f.failures
        assert summary["requested"] == f.router.requested and not summary["answered"]
        if mode=="automatic":
            assert f.router.requested == 0
            assert (f.downtime,f.failures) == (128,1)
            reference = automatic_reference(order)
            for key in ("failures", "downtime", "staff_steps", "requested", "urgent"):
                assert summary[key] == reference[key]
        elif mode=="all":
            assert f.router.requested == f.router.eligible
        else:
            assert 0 < f.router.requested <= f.router.eligible//4
        for e in log:
            if e["event"]=="review_closed":
                assert e["source"] in ("timeout","superseded")
    finally:
        f.close()


def test_bad_estimate_does_not_become_confident_continue(tmp_path):
    f = ShiftFleet(tmp_path, "P99", routing=Routing(), timing=Timing(interval=1, polls=2),
                   infer=lambda _: float("nan"))
    try:
        f.start(manual=True)
        tick(f, 5)
        assert f.row(0)["forecast"] is None and f.row(0)["prediction_error"]
        assert f.jobs[0]["action"] == 1
        assert any(e["event"]=="automatic_open" and e["reason"]=="prediction_error" for e in records(f))
    finally:
        f.close()


def test_report_distinguishes_manual_and_reviewed_orders(tmp_path):
    now = 0.
    f = ShiftFleet(tmp_path, "P03", order=80, clock=lambda: now, timing=Timing(interval=2),
                   routing=Routing("all", allow_manual=True), infer=lambda _: AMBIGUOUS)
    try:
        f.start(manual=True, consent=True)
        with pytest.raises(ValueError, match="incomplete"):
            summarize(f.path)
        f.decide(dict(manual=f.manual_token(0), robot=0, cycle=1, action=0))
        while f.status=="running" and f.poll < 1000:
            now += f.next_delay()
            tick(f, 1)
            for i, ticket in enumerate(f.tickets):
                if ticket and not ticket.get("automatic") and not ticket["human"]:
                    f.decide(dict(ticket=ticket["id"], robot=i, cycle=f.cycle, action=0))
        _, summary = summarize(f.path)
        assert summary["manual_requests"] == 1 and summary["recording_consent"]
        assert 0 < summary["executed_answers"] <= summary["answered"] == summary["requested"]
        assert not summary["timeouts"]
        bad = tmp_path/"unmatched.jsonl"
        bad.write_text("\n".join(json.dumps(r) for r in records(f) if r["event"]!="review_answer"))
        with pytest.raises(ValueError, match="unmatched"):
            summarize(bad)
    finally:
        f.close()
