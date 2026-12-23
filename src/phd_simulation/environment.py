"""Five-action maintenance scheduling environment and episode execution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from orchestra_laser.failure_criterion import is_failure_candidate

from .schema import ACTION_NAMES, OBSERVATION_NAMES


@dataclass(frozen=True)
class StepOutcome:
    """Operational outcome returned after one maintenance action."""
    reward: float
    downtime: float
    cost: float
    failure: bool
    unnecessary: bool
    risk_after_action: float
    action_name: str
    resource_blocked: bool
    maintenance_age: float


SHAPING_TERMS = ("alignment_bonus", "under_treatment_penalty")


def reward_terms(*, risk_after: float, downtime: float, cost: float, unnecessary: bool, uncertainty: float,
                 failure: bool, decision: float, action: int, weights: dict[str, float]) -> dict[str, float]:
    """Return the signed per-step reward components; their ordered sum is the reward."""
    bonus = penalty = 0.0
    if decision >= 82 and action == 4:
        bonus = 2.5
    elif decision >= 68 and action >= 3:
        bonus = 1.5
    elif decision < 35 and action == 0 and uncertainty < 0.45:
        bonus = 0.9
    if decision >= 82 and action < 4:
        penalty = 7.0
    elif decision >= 68 and action < 3:
        penalty = 4.0
    elif decision >= 52 and action < 2:
        penalty = 2.0
    shaping = weights.get("shaping", 1.0)
    return {
        "base": 1.0,
        "residual_risk": -weights.get("risk", 3.0) * risk_after,
        "downtime": -weights.get("downtime", 1.0) * downtime,
        "cost": -weights.get("cost", 0.8) * cost,
        "unnecessary_maintenance": -weights.get("unnecessary_maintenance", 1.0) * float(unnecessary),
        # The historical "human_review" weight multiplies uncertainty, reviewed or not.
        "uncertainty_penalty": -weights.get("human_review", 0.15) * uncertainty,
        "failure_penalty": -weights.get("failure", 45.0) * float(failure),
        "alignment_bonus": shaping * bonus,
        "under_treatment_penalty": -shaping * penalty,
    }


@dataclass
class ResourceStock:
    """Spare parts and technician time: maintenance consumes them and deliveries restore them gradually."""

    level: float = 1.0
    reorder_point: float = 0.5
    delivery_delay: int = 6
    refill_per_cycle: float = 0.08
    cycles_to_delivery: int | None = None
    refilling: bool = False

    @staticmethod
    def need(action: int, severity: float) -> float:
        """Share of a full stock an action uses; a worse fault uses more."""
        return {2: 0.10, 3: 0.22, 4: 0.35}.get(action, 0.0) * (0.5 + severity)

    def advance(self, used: float) -> None:
        self.level = max(0.0, self.level - used)
        if self.cycles_to_delivery is not None:
            self.cycles_to_delivery -= 1
            if self.cycles_to_delivery <= 0:
                self.cycles_to_delivery, self.refilling = None, True
        elif self.refilling:
            self.level = min(1.0, self.level + self.refill_per_cycle)
            self.refilling = self.level < 1.0
        elif self.level < self.reorder_point:
            self.cycles_to_delivery = self.delivery_delay


class LaserWeldingSchedulingEnv:
    """Stateful scheduling environment backed by one case trajectory at a time."""

    def __init__(self, data: pd.DataFrame, reward_weights: dict[str, float], episode_length: int = 40, seed: int = 42, maintenance_delay: int = 0, resource_stock: bool = False):
        if data.empty:
            raise ValueError("Scheduling environment received an empty dataset")
        self.data = data.sort_values(["case_id", "cycle"]).reset_index(drop=True)
        self.reward_weights = dict(reward_weights)
        self.episode_length = int(episode_length)
        self.seed = int(seed)
        self.maintenance_delay = int(maintenance_delay)
        self.resource_stock = bool(resource_stock)
        self.stock: ResourceStock | None = None
        self.last_blocked = False
        self.rng = np.random.default_rng(seed)
        self.case_ids = self.data["case_id"].drop_duplicates().tolist()
        self.case_frame = self.data.iloc[:0].copy()
        self.current_case = ""
        self.current_step = 0
        self.maintenance_age = 0.0
        self.deferred_steps = 0.0

    def reset(self, case_id: str | None = None, seed: int | None = None) -> np.ndarray:
        """Select a case, reset episode counters, and return the initial state."""
        if seed is not None:
            self.rng = np.random.default_rng(seed)
        self.current_case = case_id or str(self.rng.choice(self.case_ids))
        self.case_frame = self.data.loc[self.data["case_id"] == self.current_case].reset_index(drop=True)
        self.current_step = 0
        self.maintenance_age = 0.0
        self.deferred_steps = 0.0
        self.stock = ResourceStock() if self.resource_stock else None
        self.last_blocked = False
        return self.state()

    def current_row(self) -> pd.Series:
        """Return the current trajectory row used for the next decision."""
        if self.case_frame.empty:
            self.reset()
        index = min(self.current_step, len(self.case_frame) - 1)
        row = self.case_frame.iloc[index]
        if self.stock is not None:
            # The stock replaces the random per-cycle availability stored in the trajectory.
            row = row.copy()
            row["resource_availability"] = self.stock.level
        return row

    def state(self) -> np.ndarray:
        """Return the normalized seven-variable observation vector."""
        row = self.current_row()
        decision = float(row.get("orchestra_urgency", row.get("predicted_urgency", row["maintenance_urgency_score"])))
        uncertainty = float(row.get("uncertainty", 0.0))
        return np.array([
            np.clip(decision / 100.0, 0, 1),
            np.clip(uncertainty, 0, 1),
            np.clip(float(row.get("production_load", 0.5)), 0, 1),
            np.clip(float(row.get("resource_availability", 0.8)), 0, 1),
            np.clip(self.maintenance_age / 40.0, 0, 1),
            np.clip(float(row.get("maintenance_cost_context", 0.5)), 0, 1),
            np.clip(float(row.get("failure_hazard", 0.0)) + self.deferred_steps * 0.01, 0, 1),
        ], dtype=np.float32)

    @staticmethod
    def evaluate_action(row: pd.Series, action: int, reward_weights: dict[str, float], maintenance_age: float = 0.0, deferred_steps: float = 0.0) -> StepOutcome:
        """Evaluate one action without mutating the environment state."""
        if action not in ACTION_NAMES:
            raise ValueError(f"Unknown action: {action}")
        decision = float(row.get("orchestra_urgency", row.get("predicted_urgency", row["maintenance_urgency_score"])))
        true_urgency = float(row["maintenance_urgency_score"])
        load = float(row.get("production_load", 0.5))
        resource = float(row.get("resource_availability", 0.8))
        uncertainty = float(row.get("uncertainty", 0.0))
        base_risk = np.clip(true_urgency / 100.0 + 0.004 * maintenance_age + 0.02 * deferred_steps, 0, 1.5)
        reduction = {0: 0.0, 1: 0.10, 2: 0.38, 3: 0.66, 4: 0.88}[action]
        # With a stock, work the stock cannot cover is only partly done, like the existing scarce-resource rule.
        resource_blocked = bool((action >= 3 and resource < 0.42) or resource < float(row.get("required_resources", 0.0)))
        if resource_blocked:
            reduction *= 0.55
        risk_after = float(np.clip(base_risk * (1 - reduction), 0, 1.5))
        downtime = {0: 0.0, 1: 0.06 + 0.08 * load, 2: 0.20 + 0.18 * load, 3: 0.45 + 0.25 * load, 4: 0.78 + 0.18 * load}[action]
        cost = {0: 0.0, 1: 0.06, 2: 0.22, 3: 0.50, 4: 0.86}[action] * (1 + 0.25 * float(row.get("maintenance_cost_context", 0.5)))
        failure_candidate = is_failure_candidate(risk_after)
        failure = failure_candidate
        unnecessary = bool(action >= 2 and true_urgency < {2: 38, 3: 55, 4: 76}[action])
        reward = 0.0
        # Plain sequential addition keeps rewards bit-identical to archived runs.
        for term in reward_terms(
            risk_after=risk_after, downtime=downtime, cost=cost, unnecessary=unnecessary, uncertainty=uncertainty,
            failure=failure, decision=decision, action=action, weights=reward_weights,
        ).values():
            reward += term
        next_age = 0.0 if action >= 2 and not resource_blocked else maintenance_age + 1.0
        return StepOutcome(
            reward=float(reward),
            downtime=float(downtime),
            cost=float(cost),
            failure=failure,
            unnecessary=unnecessary,
            risk_after_action=risk_after,
            action_name=ACTION_NAMES[action],
            resource_blocked=resource_blocked,
            maintenance_age=float(next_age),
        )

    def step(self, action: int) -> tuple[np.ndarray, float, bool, dict[str, object]]:
        """Apply an action and return next state, reward, completion, and trace info."""
        row = self.current_row()
        if self.stock is not None:
            required = self.stock.need(int(action), float(row["maintenance_urgency_score"]) / 100.0)
            row["required_resources"] = required
        result = self.evaluate_action(row, int(action), self.reward_weights, self.maintenance_age, self.deferred_steps)
        self.last_blocked = result.resource_blocked
        if self.stock is not None:
            self.stock.advance(min(required, self.stock.level))
        if int(action) >= 2 and not result.resource_blocked:
            self.maintenance_age = float(self.maintenance_delay)
            self.deferred_steps = float(self.maintenance_delay)
        else:
            self.maintenance_age += 1.0
            self.deferred_steps += 1.0 if int(action) == 0 else 0.25
        self.current_step += 1
        done = self.current_step >= min(self.episode_length, len(self.case_frame))
        info = {
            "record_id": row["record_id"],
            "case_id": row["case_id"],
            "cycle": int(row["cycle"]),
            "scenario": row["scenario"],
            "maintenance_urgency_score": float(row["maintenance_urgency_score"]),
            "predicted_urgency": float(row.get("predicted_urgency", row.get("maintenance_urgency_score", 0.0))),
            "orchestra_urgency": float(row.get("orchestra_urgency", row.get("predicted_urgency", row.get("maintenance_urgency_score", 0.0)))),
            "uncertainty": float(row.get("uncertainty", 0.0)),
            "action": int(action),
            **result.__dict__,
        }
        return self.state(), result.reward, done, info


def run_episode(env: LaserWeldingSchedulingEnv, policy: Callable[[pd.Series], int], *, case_id: str, seed: int, policy_name: str) -> tuple[dict[str, float | int | str], pd.DataFrame]:
    """Run one policy episode and return aggregate metrics plus its trace."""
    env.reset(case_id=case_id, seed=seed)
    trace: list[dict[str, object]] = []
    totals = {"reward": 0.0, "downtime": 0.0, "cost": 0.0, "failures": 0.0, "unnecessary": 0.0, "reviewed": 0.0, "resource_blocked": 0.0}
    done = False
    while not done:
        row = env.current_row()
        action = int(policy(row))
        _, reward, done, info = env.step(action)
        event = {"policy": policy_name, "seed": seed, **info, "reward": reward}
        trace.append(event)
        totals["reward"] += float(reward)
        totals["downtime"] += float(info["downtime"])
        totals["cost"] += float(info["cost"])
        totals["failures"] += float(info["failure"])
        totals["unnecessary"] += float(info["unnecessary"])
        totals["reviewed"] += float(row.get("human_review_triggered", False))
        totals["resource_blocked"] += float(info["resource_blocked"])
    totals.update({"policy": policy_name, "case_id": case_id, "seed": seed, "steps": len(trace)})
    return totals, pd.DataFrame(trace)


def evaluate_policy(env: LaserWeldingSchedulingEnv, policy: Callable[[pd.Series], int], *, policy_name: str, episodes: int = 20, seed: int = 42) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Evaluate a policy over deterministic case/seed combinations."""
    summaries: list[dict[str, float | int | str]] = []
    traces: list[pd.DataFrame] = []
    for episode in range(episodes):
        case_id = env.case_ids[episode % len(env.case_ids)]
        summary, trace = run_episode(env, policy, case_id=case_id, seed=seed + episode, policy_name=policy_name)
        summaries.append(summary)
        traces.append(trace)
    return pd.DataFrame(summaries), pd.concat(traces, ignore_index=True) if traces else pd.DataFrame()


def observation_names() -> tuple[str, ...]:
    """Return the ordered names corresponding to the seven state variables."""
    return OBSERVATION_NAMES
