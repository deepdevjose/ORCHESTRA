"""Fast regression tests for reproducibility, environment behavior, and auditability."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .audit import audit_report, hash_trace
from .environment import LaserWeldingSchedulingEnv
from .simulator import generate_laser_dataset, validate_dataset


def test_seeded_dataset_is_reproducible_and_ood_isolated():
    """Verify identical seeds reproduce the dataset and preserve OOD isolation."""
    first = generate_laser_dataset(n_cases=12, episode_length=8, seed=123, ood_fraction=0.25)
    second = generate_laser_dataset(n_cases=12, episode_length=8, seed=123, ood_fraction=0.25)
    assert first.equals(second)
    report = validate_dataset(first)
    assert report["features_finite"] is True
    assert report["ood_isolated"] is True
    assert set(first.loc[first["split"] == "ood", "distribution"]) == {"ood"}


def test_environment_accepts_all_actions_and_returns_finite_rewards():
    """Verify all five scheduling actions produce finite, correctly tagged rewards."""
    data = generate_laser_dataset(n_cases=8, episode_length=6, seed=9, ood_fraction=0.25)
    env = LaserWeldingSchedulingEnv(data.loc[data["split"] == "test"], {"risk": 3, "downtime": 1, "cost": 0.8, "unnecessary_maintenance": 1, "human_review": 0.15, "failure": 45}, episode_length=6)
    env.reset(seed=9)
    for action in range(5):
        env.reset(seed=9)
        _, reward, _, info = env.step(action)
        assert np.isfinite(reward)
        assert info["action"] == action


def test_failure_candidate_is_independent_of_action_and_resource_blocking():
    """Residual risk, not action eligibility, determines the failure candidate."""
    weights = {
        "risk": 3,
        "downtime": 1,
        "cost": 0.8,
        "unnecessary_maintenance": 1,
        "human_review": 0.15,
        "failure": 45,
    }
    high_risk_blocked = pd.Series({
        "maintenance_urgency_score": 150.0,
        "production_load": 0.5,
        "resource_availability": 0.20,
        "uncertainty": 0.2,
        "maintenance_cost_context": 0.5,
    })

    major = LaserWeldingSchedulingEnv.evaluate_action(
        high_risk_blocked, action=3, reward_weights=weights
    )
    assert major.resource_blocked is True
    assert major.risk_after_action > 0.82
    assert major.failure is True

    high_resource = high_risk_blocked.copy()
    high_resource["resource_availability"] = 0.80
    urgent = LaserWeldingSchedulingEnv.evaluate_action(
        high_resource, action=4, reward_weights=weights
    )
    assert urgent.resource_blocked is False
    assert urgent.risk_after_action < 0.82
    assert urgent.failure is False


def test_legacy_environment_uses_action_independent_failure_threshold():
    """The legacy environment must also classify residual risk independently of action."""
    from orchestra_laser.scheduling_env import LaserMaintenanceSchedulingEnv

    row = pd.Series({
        "maintenance_urgency_score": 100.0,
        "production_load": 0.5,
        "resource_availability": 0.8,
        "uncertainty": 0.2,
        "maintenance_cost_context": 0.5,
    })
    weights = {
        "risk": 2,
        "downtime": 1,
        "cost": 0.8,
        "unnecessary_maintenance": 0.7,
        "human_review": 0.15,
    }

    do_nothing = LaserMaintenanceSchedulingEnv.evaluate_action(row, 0, weights)
    inspect = LaserMaintenanceSchedulingEnv.evaluate_action(row, 1, weights)
    minor_maintenance = LaserMaintenanceSchedulingEnv.evaluate_action(row, 2, weights)
    assert do_nothing.failure is True
    assert inspect.failure is True
    assert minor_maintenance.failure is False


def test_hash_chained_trace_is_reconstructable():
    """Verify a one-step trace can be hashed and audited without missing rows."""
    data = generate_laser_dataset(n_cases=8, episode_length=6, seed=9, ood_fraction=0.25)
    env = LaserWeldingSchedulingEnv(data.loc[data["split"] == "test"], {"risk": 3, "downtime": 1, "cost": 0.8, "unnecessary_maintenance": 1, "human_review": 0.15, "failure": 45}, episode_length=6)
    env.reset(seed=9)
    _, _, _, info = env.step(0)
    trace = hash_trace(__import__("pandas").DataFrame([{**info, "policy": "test", "seed": 9, "reward": 0.0}]))
    report = audit_report(trace)
    assert report["completeness_rate"] == 1.0
    assert report["hash_chain_valid"] is True
