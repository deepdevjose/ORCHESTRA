"""Continuous-severity crossed trajectories with measurement-only shifts."""

import numpy as np
import pandas as pd

from .simulator import LatentRiskProfile, generate_laser_dataset


def continuous_profile(severity):
    """Interpolate latent inputs continuously across the same focal-fault mechanism."""
    degradation = 0.08 + 1.04 * severity
    fault = 0.12 + 0.98 * severity
    drift = 0.003 + 0.003 * severity
    return LatentRiskProfile(
        (degradation - 0.035, degradation + 0.035),
        (fault - 0.06, fault + 0.06),
        (drift - 0.001, drift + 0.001),
        0.55 + 0.25 * severity,
    )


def build_cases(config, seed):
    """Assign each case once before reading any simulated observations."""
    rows = []
    for split, mix, shifts, sizes in [
        ("train", "reference", ("id",), [config["train_cases_per_band"]] * 3),
        ("calibration", "reference", ("id",), [config["calibration_cases_per_band"]] * 3),
        *[("test", mix, ("id", "ood"), sizes) for mix, sizes in config["test_cases_per_distribution"].items()],
    ]:
        for shift in shifts:
            for band, count in enumerate(sizes):
                rows.extend((split, mix, shift, band) for _ in range(count))
    rng = np.random.default_rng(np.random.SeedSequence([seed, 701]))
    cases = pd.DataFrame([rows[i] for i in rng.permutation(len(rows))],
                         columns=["split", "mixture", "shift", "severity_band"])
    cases["severity"] = [
        rng.uniform(*config["severity_bands"][band]) for band in cases["severity_band"]
    ]
    base = generate_laser_dataset(
        n_cases=len(cases), episode_length=config["cycles_per_case"], seed=seed,
        risk_profiles=[continuous_profile(s) for s in cases["severity"]],
    )
    mapping = {
        case: f'v2_{case}' for case in base["case_id"].drop_duplicates()
    }
    base["case_id"] = base["case_id"].map(mapping)
    base["record_id"] = "v2_" + base["record_id"]
    cases["case_id"] = base["case_id"].drop_duplicates().to_numpy()
    cases["seed"] = seed
    cases["group"] = cases["shift"] + "_" + cases["severity_band"].astype(str)
    base = base.merge(cases.drop(columns="seed"), on="case_id", validate="many_to_one")
    base["distribution"] = np.where(base["shift"].eq("id"), "in_distribution", "ood")
    base["provenance_source"] = config["study_version"]
    base["high_risk"] = base["maintenance_urgency_score"].ge(config["reference_threshold"])
    base["near_boundary"] = base["maintenance_urgency_score"].sub(
        config["reference_threshold"]
    ).abs().le(config["boundary_margin"])
    return base, cases


def apply_shift(test, offsets):
    """Keep the same latent trajectories and intervene only on listed test measurements."""
    shifted = test.copy()
    mask = shifted["shift"].eq("ood")
    for feature, offset in offsets.items():
        shifted.loc[mask, feature] += offset
    return shifted
