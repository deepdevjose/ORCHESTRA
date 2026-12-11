"""Case allocation and support diagnostics for the crossed routing study."""

from itertools import product

import numpy as np
import pandas as pd

from .schema import FEATURE_COLUMNS
from .simulator import LatentRiskProfile, generate_laser_dataset

RISKS = ("low", "high")
DISTRIBUTIONS = ("id", "ood")
GROUPS = tuple(f"{shift}_{risk}" for shift, risk in product(DISTRIBUTIONS, RISKS))
POWER = "laser_power_w"


def build_dataset(config: dict, seed: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Assign cases before simulation and apply shift only to observed power."""
    allocation = []
    for split, shifts, count in (
        ("train", ("id",), config["train_cases_per_risk"]),
        ("calibration", DISTRIBUTIONS, config["calibration_cases_per_group"]),
        ("test", DISTRIBUTIONS, config["test_cases_per_group"]),
    ):
        allocation.extend(list(product((split,), shifts, RISKS)) * count)
    rng = np.random.default_rng(np.random.SeedSequence([seed, 1]))
    manifest = pd.DataFrame(
        [allocation[i] for i in rng.permutation(len(allocation))],
        columns=["split", "shift", "assigned_risk"],
    )
    profiles = {label: LatentRiskProfile(**values) for label, values in config["risk_profiles"].items()}
    data = generate_laser_dataset(
        n_cases=len(allocation), episode_length=config["cycles_per_case"], seed=seed,
        risk_profiles=[profiles[risk] for risk in manifest["assigned_risk"]],
    )
    manifest["case_id"] = data["case_id"].drop_duplicates().to_numpy()
    manifest["seed"] = seed
    manifest["group"] = manifest["shift"] + "_" + manifest["assigned_risk"]
    manifest["dataset_version"] = config["dataset_version"]
    data = data.merge(manifest.drop(columns="seed"), on="case_id", validate="many_to_one")
    shifted = data["shift"].eq("ood")
    data["distribution"] = np.where(shifted, "ood", "in_distribution")
    data.loc[shifted, POWER] += config["power_measurement_shift_w"]
    data["provenance_source"] = config["dataset_version"]
    data["high_risk"] = data["maintenance_urgency_score"] >= config["high_risk_threshold"]
    if not data["high_risk"].eq(data["assigned_risk"].eq("high")).all():
        raise ValueError("Reference labels crossed the prespecified risk bands. No cases were relabeled or dropped.")
    if not data["record_id"].is_unique or not np.isfinite(data[FEATURE_COLUMNS].to_numpy()).all():
        raise ValueError("Invalid record IDs or nonfinite features in the crossed dataset.")
    return data, manifest


def support_diagnostics(data: pd.DataFrame, manifest: pd.DataFrame, config: dict) -> pd.DataFrame:
    """Fit diagnostic scales on training case means and limits on ID calibration."""
    case_features = data.groupby("case_id")[FEATURE_COLUMNS].mean()
    training = case_features.loc[manifest.loc[manifest["split"].eq("train"), "case_id"]]
    standardized = (case_features - training.mean()) / training.std().replace(0, 1).fillna(1)
    diagnostics = manifest.join(
        standardized.abs().max(axis=1).rename("max_abs_case_z"), on="case_id"
    ).join(standardized[POWER].rename("power_case_z"), on="case_id")
    calibration = diagnostics.loc[diagnostics["split"].eq("calibration") & diagnostics["shift"].eq("id")]
    limits = calibration.groupby("assigned_risk")[["max_abs_case_z", "power_case_z"]].quantile(
        config["support_quantile"]
    ).rename(columns={"max_abs_case_z": "support_limit", "power_case_z": "power_upper_limit"})
    diagnostics = diagnostics.join(limits, on="assigned_risk")
    diagnostics["within_support"] = diagnostics["max_abs_case_z"] <= diagnostics["support_limit"]
    diagnostics["above_power_support"] = diagnostics["power_case_z"] > diagnostics["power_upper_limit"]
    return diagnostics


def support_summary(diagnostics: pd.DataFrame, config: dict) -> pd.DataFrame:
    test = diagnostics.loc[diagnostics["split"].eq("test")]
    result = test.groupby(["seed", "group"], as_index=False).agg(
        cases=("case_id", "size"),
        within_support_rate=("within_support", "mean"),
        above_power_support_rate=("above_power_support", "mean"),
    )
    id_high = result.loc[result["group"].eq("id_high"), "within_support_rate"]
    ood_low = result.loc[result["group"].eq("ood_low"), "above_power_support_rate"]
    result["checks_passed"] = (
        (result["group"].ne("id_high") | result["within_support_rate"].ge(config["min_id_high_in_support"]))
        & (result["group"].ne("ood_low") | result["above_power_support_rate"].ge(config["min_ood_low_above_power_support"]))
    )
    if id_high.empty or ood_low.empty:
        raise ValueError("Missing strata for the support checks.")
    return result
