"""Fast regression tests for reproducibility, environment behavior, and auditability."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from orchestra_laser.scheduling_env import LaserMaintenanceSchedulingEnv

from .audit import audit_report, hash_trace
from .environment import LaserWeldingSchedulingEnv, reward_terms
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


def test_both_environments_use_shared_failure_criterion(monkeypatch):
    """A changed shared threshold must affect both implementations."""
    from orchestra_laser import failure_criterion

    monkeypatch.setattr(failure_criterion, "FAILURE_RISK_THRESHOLD", 0.4)
    row = pd.Series({"maintenance_urgency_score": 50.0})
    assert LaserWeldingSchedulingEnv.evaluate_action(row, 0, {}).failure is True
    assert LaserMaintenanceSchedulingEnv.evaluate_action(row, 0, {}).failure is True


@pytest.mark.parametrize(
    ("action", "expected_risk", "expected_failure"),
    [(0, 1.5, True), (1, 1.35, True), (2, 0.93, True),
     (3, 0.9555, True), (4, 0.774, False)],
)
def test_phd_failure_candidate_after_each_action(action, expected_risk, expected_failure):
    """Classify the residual risk of each action in the same blocked-resource state."""
    row = pd.Series({"maintenance_urgency_score": 100.0, "resource_availability": 0.2})
    outcome = LaserWeldingSchedulingEnv.evaluate_action(row, action, {}, maintenance_age=125.0)
    assert outcome.risk_after_action == pytest.approx(expected_risk)
    assert outcome.failure is expected_failure
    assert outcome.resource_blocked is (action >= 3)


def test_phd_blocking_changes_risk_not_failure_eligibility():
    """A blocked major action can remain critical; its penalty follows the failure flag."""
    row = pd.Series({"maintenance_urgency_score": 100.0, "resource_availability": 0.2})
    blocked = LaserWeldingSchedulingEnv.evaluate_action(row, 3, {"failure": 45.0}, maintenance_age=125.0)
    unpenalized = LaserWeldingSchedulingEnv.evaluate_action(row, 3, {"failure": 0.0}, maintenance_age=125.0)
    row["resource_availability"] = 0.42
    available = LaserWeldingSchedulingEnv.evaluate_action(row, 3, {"failure": 45.0}, maintenance_age=125.0)
    assert blocked.resource_blocked and blocked.failure
    assert blocked.reward == pytest.approx(unpenalized.reward - 45.0)
    assert not available.resource_blocked and not available.failure
    assert available.risk_after_action == pytest.approx(0.51)


@pytest.mark.parametrize("action", range(5))
def test_disabling_shaping_removes_only_urgency_action_terms(action):
    row = pd.Series({"maintenance_urgency_score": 90.0, "predicted_urgency": 90.0, "uncertainty": 0.3})
    terms = reward_terms(
        risk_after=0.5, downtime=0.2, cost=0.1, unnecessary=False, uncertainty=0.3, failure=False,
        decision=90.0, action=action, weights={},
    )
    shaped = LaserWeldingSchedulingEnv.evaluate_action(row, action, {})
    unshaped = LaserWeldingSchedulingEnv.evaluate_action(row, action, {"shaping": 0.0})
    # Major maintenance at critical urgency collects both a bonus and a penalty.
    expected = {0: -7.0, 1: -7.0, 2: -7.0, 3: -5.5, 4: 2.5}[action]
    assert terms["alignment_bonus"] + terms["under_treatment_penalty"] == expected
    assert shaped.reward - unshaped.reward == pytest.approx(expected)


@pytest.mark.parametrize(("urgency", "expected_failure"), [(81.999999, False), (82.0, False), (82.000001, True)])
def test_phd_failure_threshold_is_strict(urgency, expected_failure):
    outcome = LaserWeldingSchedulingEnv.evaluate_action(
        pd.Series({"maintenance_urgency_score": urgency}), 0, {}
    )
    assert outcome.failure is expected_failure


@pytest.mark.parametrize(("action", "urgency"), [(0, 80), (1, 100), (2, 200), (3, 400), (4, 1100)])
def test_legacy_high_residual_risk_is_not_exempted_by_action(action, urgency):
    """Values above 100 are synthetic inputs used to exercise otherwise unreachable cases."""
    row = pd.Series({"maintenance_urgency_score": float(urgency), "resource_availability": 0.2})
    outcome = LaserMaintenanceSchedulingEnv.evaluate_action(row, action, {})
    assert outcome.risk_after_action > 0.82
    assert outcome.failure is True


@pytest.mark.parametrize(("urgency", "expected_failure"), [(163.999999, False), (164.0, False), (164.000001, True)])
def test_legacy_failure_threshold_is_strict(urgency, expected_failure):
    outcome = LaserMaintenanceSchedulingEnv.evaluate_action(
        pd.Series({"maintenance_urgency_score": urgency}), 2, {}
    )
    assert outcome.failure is expected_failure


@pytest.mark.parametrize(("action", "expected_risk"), [(2, 0.5), (3, 0.22), (4, 0.08)])
def test_legacy_maintenance_at_maximum_pipeline_urgency(action, expected_risk):
    """Pipeline urgency is bounded by 100, so these maintenance actions stay below the threshold."""
    outcome = LaserMaintenanceSchedulingEnv.evaluate_action(
        pd.Series({"maintenance_urgency_score": 100.0, "resource_availability": 0.2}), action, {}
    )
    assert outcome.risk_after_action == pytest.approx(expected_risk)
    assert outcome.failure is False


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
