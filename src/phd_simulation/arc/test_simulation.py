import numpy as np
import pytest

from .policy import observe, vector
from .simulation import Cell, SIGNALS, COV, LAG, INNOVATION


def test_calibration():
    np.testing.assert_allclose(INNOVATION @ INNOVATION.T + LAG @ COV @ LAG, COV)
    assert len(set(SIGNALS)) == 17


def test_wear_reproducibility_and_priority():
    def first_alarm(seed, old):
        c = Cell(seed, old)
        for _ in range(100):
            result = c.advance(0, 10)
            if result["failure"]:
                return c.cycle
        pytest.fail("No alarm")
    new = [first_alarm(i, False) for i in range(20)]
    old = [first_alarm(i, True) for i in range(20)]
    assert np.median(new) > np.median(old)
    assert old == [first_alarm(i, True) for i in range(20)]


def test_alarm_latch_and_crew():
    c = Cell(7, True)
    c.advance(0, 10)
    c.wear = .99
    assert c.advance(0, 10)["failure"]
    assert c.advance(0, 10)["blocked"] and c.alarm
    assert c.advance(4, 2)["blocked"] and c.assigned == 0
    assert c.advance(4, 3)["crew_used"] == 3 and c.assigned == 3
    assert c.advance(0, 0)["crew_used"] == 3
    c.advance(0, 0)
    assert not c.alarm and not c.assigned and not c.age and c.wear < .4
    assert c.state == "RECOVERY"


def test_only_observable_inputs():
    c = Cell(7, True)
    c.advance(0, 10)
    c.advance(0, 10)
    o = observe(c, 10)
    assert tuple(o["sensors"]) == SIGNALS
    assert o["sensors"]["power_w"] > 0
    before = vector(o)
    o.update(wear=.999, failure_hazard=.999, maintenance_urgency_score=0, latent_health=0)
    np.testing.assert_array_equal(before, vector(o))
    o.update(human_review_available=True, human_urgency_score=0, human_cycle=c.cycle)
    assert vector(o)[0] == 0
    c.advance(2, 10)
    assert not c.signals()["power_w"] and c.age == 0

def test_exact_actor_contract_and_hidden_state_boundary(monkeypatch):
    from .policy import OBSERVATIONS, features

    c = Cell(1, True)
    c.advance(0, 10)
    c.advance(0, 10)
    frozen = c.signals()
    o = observe(c, 7)
    assert features(frozen | {"risk": 1000}) == list(frozen.values())
    expected = [o["orchestra_urgency"] / 100, o["warning"], c.load, .7, .02, .01, 0, 1, 0]
    assert len(OBSERVATIONS) == len(expected)
    np.testing.assert_allclose(vector(o), expected)
    # Hold the measured channels fixed while changing the unobservable state.
    monkeypatch.setattr(c, "signals", lambda: frozen)
    c.wear = 0.
    c.rng = np.random.default_rng(909)
    monkeypatch.setattr(c, "risk", lambda: pytest.fail("Risk read during inference"))
    assert observe(c, 7) == o
    with pytest.raises(ValueError):
        vector(o | {"available": 11})
