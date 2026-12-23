"""Learn a maintenance policy from the decisions a human expert made in the expert dashboard."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .config import SimulationConfig
from .environment import LaserWeldingSchedulingEnv
from .maintenance_policy_study import episode_metrics, run_case
from .policies import full_orchestra_policy, periodic_policy_factory, rule_based_policy
from .prediction import FittedPredictor, fit_xgb_with_calibration
from .runner import _enrich_for_evaluation
from .simulator import SimulatorOptions, generate_laser_dataset

POLICY_FEATURES = [
    "predicted_urgency", "uncertainty", "cycles_since_maintenance", "cycles_since_inspection",
    "inspections_since_maintenance", "production_load", "resource_availability",
]
# Action-responsive sensor trajectories and a resource stock; models are not mixed.
DATA_MODEL = "realistic-v3"


class IncompatibleDataModelError(ValueError):
    """Raised when saved expert decisions come from a different simulation model."""


class NoExpertDecisionsError(ValueError):
    """Raised when no expert decisions have been collected yet."""


@dataclass
class WearTracker:
    """Maintenance history an operator could read from a logbook."""

    cycles_since_maintenance: int = 0
    cycles_since_inspection: int = 0
    inspections_since_maintenance: int = 0

    def update(self, action: int, blocked: bool) -> None:
        self.cycles_since_maintenance += 1
        self.cycles_since_inspection += 1
        if action == 1:
            self.cycles_since_inspection = 0
            self.inspections_since_maintenance += 1
        elif action >= 2 and not blocked:
            self.cycles_since_maintenance = self.cycles_since_inspection = self.inspections_since_maintenance = 0


def load_cases(seed: int, config: SimulationConfig | None = None) -> pd.DataFrame:
    """Held-out ID and OOD cases with predictions from a model fitted on that seed's training cases."""
    rows, _ = load_cases_with_predictor(seed, config)
    return rows


def load_cases_with_predictor(
    seed: int,
    config: SimulationConfig | None = None,
) -> tuple[pd.DataFrame, FittedPredictor]:
    """Load dashboard cases and return the fitted model for updating post-maintenance predictions."""
    config = config or SimulationConfig()
    data = generate_laser_dataset(
        n_cases=config.n_cases, episode_length=config.episode_length, seed=seed, ood_fraction=config.ood_fraction,
        options=SimulatorOptions(sensor_noise=config.sensor_noise,
                                 resource_availability_floor=config.resource_availability_floor, realistic=True),
        train_fraction=config.train_case_fraction, calibration_fraction=config.calibration_case_fraction,
    )
    predictor, _, _ = fit_xgb_with_calibration(
        data[data["split"] == "train"], data[data["split"] == "calibration"],
        seed=seed, folds=config.cv_folds, xgb_estimators=config.xgb_estimators,
    )
    rows = pd.concat(
        [_enrich_for_evaluation(data[data["split"] == split], predictor, config.review_budget) for split in ("test", "ood")],
        ignore_index=True,
    )
    return rows, predictor


def load_decisions(folder: Path) -> pd.DataFrame:
    records: list[dict[str, object]] = []
    incompatible_files: list[str] = []
    for path in sorted(folder.glob("*.jsonl")):
        file_records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        if any(record.get("data_model") != DATA_MODEL for record in file_records):
            incompatible_files.append(path.name)
        records.extend(file_records)
    if not records:
        raise NoExpertDecisionsError(
            f"No expert decisions found in {folder}. Collect decisions first with "
            f"`python -m src.phd_simulation.expert_dashboard --sessions {folder}`."
        )
    if incompatible_files:
        fresh_folder = "data/expert_sessions_realistic_v1"
        files = ", ".join(incompatible_files)
        raise IncompatibleDataModelError(
            f"{folder} contains decisions from a different data model ({files}). They cannot be mixed "
            f"with {DATA_MODEL}; keep these files unchanged and collect fresh decisions in a new folder. "
            f"Run `python -m src.phd_simulation.expert_dashboard --sessions {fresh_folder}`, then train "
            f"with `python -m src.phd_simulation.expert_policy --sessions {fresh_folder}`."
        )
    return pd.DataFrame(records)


def train(decisions: pd.DataFrame, max_depth: int = 4, min_samples_leaf: int = 5):
    """Fit a shallow tree and score it on whole cases it did not see."""
    from sklearn.metrics import accuracy_score, balanced_accuracy_score
    from sklearn.model_selection import GroupKFold, cross_val_predict
    from sklearn.tree import DecisionTreeClassifier, export_text

    groups = decisions["case_id"]
    if groups.nunique() < 2:
        raise ValueError("Decisions from at least two cases are needed to validate on unseen cases.")
    x, y = decisions[POLICY_FEATURES], decisions["action"]
    model = DecisionTreeClassifier(max_depth=max_depth, min_samples_leaf=min_samples_leaf, random_state=0)
    held_out = cross_val_predict(model, x, y, groups=groups, cv=GroupKFold(min(5, groups.nunique())))
    model.fit(x, y)
    report = {
        "decisions": len(decisions),
        "participants": int(decisions["participant"].nunique()),
        "cases": int(groups.nunique()),
        "actions": {str(k): int(v) for k, v in y.value_counts().sort_index().items()},
        "held_out_case_accuracy": float(accuracy_score(y, held_out)),
        "held_out_case_balanced_accuracy": float(balanced_accuracy_score(y, held_out)),
        "majority_action_accuracy": float(y.value_counts(normalize=True).max()),
        "rules": export_text(model, feature_names=POLICY_FEATURES),
    }
    return model, report


def learned_actor(model):
    """Return an actor for ``run_case`` that tracks maintenance history like the dashboard does."""
    tracker, previous = WearTracker(), 0

    def act(env: LaserWeldingSchedulingEnv) -> int:
        nonlocal tracker, previous
        if env.current_step == 0:
            tracker = WearTracker()
        else:
            tracker.update(previous, env.last_blocked)
        row = env.current_row()
        values = {**vars(tracker), **{name: float(row[name]) for name in POLICY_FEATURES if name in row}}
        previous = int(model.predict(pd.DataFrame([values])[POLICY_FEATURES])[0])
        return previous

    return act


def evaluate(model, rows: pd.DataFrame, config: SimulationConfig | None = None) -> pd.DataFrame:
    """Compare the learned policy with fixed policies on the same cases."""
    config = config or SimulationConfig()
    steps = []
    for split, frame in rows.groupby("split"):
        env = LaserWeldingSchedulingEnv(frame, config.reward_weights, config.episode_length, resource_stock=True)
        for case_id in env.case_ids:
            periodic = periodic_policy_factory(8)
            actors = {
                "expert_learned": learned_actor(model),
                "full_orchestra": lambda e: full_orchestra_policy(e.current_row()),
                "rule_based": lambda e: rule_based_policy(e.current_row()),
                "fixed_periodic": lambda e: periodic(e.current_row()),
            }
            for name, actor in actors.items():
                steps.extend({"split": split, "policy": name, "seed": 0, **step} for step in run_case(env, case_id, actor))
    columns = ["failure_proxy", "mean_residual_risk", "downtime", "cost"]
    return episode_metrics(pd.DataFrame(steps)).groupby(["split", "policy"])[columns].mean()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=Path, default=Path("data/expert_sessions"),
                        help="Folder containing decisions from one data model; use a fresh folder after model changes")
    parser.add_argument("--evaluation-seed", type=int, default=401,
                        help="Fresh cases for the exploratory comparison; 0 skips it")
    args = parser.parse_args()
    try:
        decisions = load_decisions(args.sessions)
    except (IncompatibleDataModelError, NoExpertDecisionsError) as error:
        parser.error(str(error))
    model, report = train(decisions)
    import joblib

    joblib.dump(model, args.sessions / "expert_policy.joblib")
    (args.sessions / "expert_policy_report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "rules"}, indent=2))
    print(report["rules"])
    if args.evaluation_seed:
        print("Exploratory comparison on unseen cases (simulator proxy, not evidence of real safety):")
        print(evaluate(model, load_cases(args.evaluation_seed)).round(3))


if __name__ == "__main__":
    main()
