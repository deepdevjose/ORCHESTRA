import numpy as np
import pytest

from orchestra_laser.decision import resolve_urgency
from orchestra_laser.scheduling_env import LaserMaintenanceSchedulingEnv
from .environment import LaserWeldingSchedulingEnv
from .simulator import generate_laser_dataset


def test_priority_zero_expiry_and_offline_review():
    row = dict(cycle=1, human_cycle=1, human_review_available=True, human_urgency_score=0,
               orchestra_urgency=65, predicted_urgency=33)
    assert resolve_urgency(row)[0] == 0
    assert resolve_urgency(dict(row, human_decision_expired=True))[0] == 65
    assert resolve_urgency(dict(row, cycle=2))[0] == 65
    assert resolve_urgency(dict(row, human_urgency_score=np.nan, orchestra_urgency=None))[0] == 33
    assert resolve_urgency(dict(row, cycle=2, review_mode="uncertainty_triggered"))[0] == 33


@pytest.mark.parametrize("scored", [True, False])
def test_ppo_invariant_to_hidden_labels_and_future(scored):
    data = generate_laser_dataset(n_cases=10, episode_length=8)
    if scored:
        data["predicted_urgency"] = 15.
    other = data.copy()
    other[["maintenance_urgency_score", "failure_hazard", "latent_health",
           "latent_fault_severity", "process_instability_score"]] = 0.
    for env_class in (LaserMaintenanceSchedulingEnv, LaserWeldingSchedulingEnv):
        a, b = [env_class(frame, {}, seed=7) for frame in (data, other)]
        np.testing.assert_array_equal(a.reset(), b.reset())
        for action in range(5):
            np.testing.assert_array_equal(a.step(action)[0], b.step(action)[0])
