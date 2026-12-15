"""Paired issue #7 pilot on the frozen V2 trajectories, with optional fBm disturbance."""

from __future__ import annotations

import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess

import numpy as np
import pandas as pd

from src.phd_simulation.crossed_design_v2 import apply_shift
from src.phd_simulation.crossed_routing import _bootstrap_weights, routing_scores
from src.phd_simulation.crossed_routing_v2 import case_counts, codes, ratios, scope_masks
from src.phd_simulation.prediction import fit_xgb_with_calibration
from src.phd_simulation.review import HumanReviewRouter
from src.phd_simulation.schema import FEATURE_COLUMNS
from src.phd_simulation.simulator import _clip_features

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARCHIVE = ROOT / "results/crossed_routing_v2"
MODELS = ("v2", "fbm")
MONITOR_COLUMNS = (
    "laser_power_w", "melt_pool_temp_c", "production_load", "focal_position_error_mm",
    "visual_defect_score", "maintenance_urgency_score",
)
ARMS = ("no_review", "urgency_only", "full_orchestra", "full_without_support")
ROUTING_METRICS = (
    "action_recall", "action_precision", "net_per_100_observations", "corrected_per_100_reviews",
    "introduced_per_100_reviews", "net_per_100_reviews", "ood_share_of_reviews",
    "selection_rate", "false_positive_review_rate",
)


def case_rng(case_id: str, channel: str) -> np.random.Generator:
    """A stable seed per case and driver that is independent of iteration order."""
    digest = hashlib.sha256(f"issue-07-perlin-v1:{case_id}:{channel}".encode()).digest()
    return np.random.default_rng(int.from_bytes(digest[:8], "little"))


def gradient_noise_1d(x: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Perlin-style signed lattice gradients with quintic interpolation."""
    cell = np.floor(x).astype(int)
    fraction = x - cell
    first = int(cell.min())
    gradients = rng.choice([-1.0, 1.0], size=int(cell.max()) - first + 2)
    start = gradients[cell - first] * fraction
    end = gradients[cell - first + 1] * (fraction - 1)
    fade = fraction**3 * (fraction * (fraction * 6 - 15) + 10)
    return (1 - fade) * start + fade * end


def fbm(cycles: np.ndarray, rng: np.random.Generator, config: dict) -> np.ndarray:
    """Sum octave noise and center and scale it within each finite trajectory."""
    t = cycles / config["base_period_cycles"]
    values = sum(
        config["persistence"] ** octave * gradient_noise_1d(t * 2**octave + rng.uniform(0, 32), rng)
        for octave in range(config["octaves"])
    )
    sd = values.std()
    return (values - values.mean()) / sd if sd > 0 else np.zeros_like(values)


def low_pass(signal: np.ndarray, memory: float) -> np.ndarray:
    """Apply a causal first-order response to the incremental thermal input."""
    filtered = np.empty(len(signal), dtype=float)
    previous = 0.0
    for i, value in enumerate(signal):
        previous = memory * previous + (1 - memory) * value
        filtered[i] = previous
    return filtered


def apply_fbm(nominal: pd.DataFrame, config: dict, threshold: float, margin: float) -> pd.DataFrame:
    """Create a paired perturbation, keeping V2's IDs, splits and sensor residuals."""
    changed = nominal.sort_values(["case_id", "cycle"]).reset_index(drop=True).copy()
    driver = np.empty(len(changed))
    fault_driver = np.empty(len(changed))
    for case, indices in changed.groupby("case_id", sort=False).indices.items():
        cycles = changed["cycle"].to_numpy()[indices]
        driver[indices] = fbm(cycles, case_rng(case, "load"), config)
        fault_driver[indices] = fbm(cycles, case_rng(case, "fault"), config)

    load = changed["production_load"].to_numpy()
    health = changed["latent_health"].to_numpy()
    fault = changed["latent_fault_severity"].to_numpy()
    new_load = np.clip(load + config["load_per_sd"] * driver, 0.18, 0.98)
    new_health = np.clip(health + config["health_per_sd"] * driver, 0, 1.35)
    new_fault = np.clip(fault + config["fault_per_sd"] * fault_driver, 0, 1.5)
    delta_l, delta_h, delta_f = new_load - load, new_health - health, new_fault - fault
    delta_power = 120 * delta_l + config["power_w_per_sd"] * driver
    thermal = np.empty(len(changed))
    for indices in changed.groupby("case_id", sort=False).indices.values():
        thermal[indices] = low_pass(delta_power[indices], config["thermal_memory"])

    # Apply only the affected terms of the existing focal-drift relations.
    changed["laser_power_w"] += delta_power
    changed["welding_speed_mm_s"] += 4 * delta_l
    changed["melt_pool_temp_c"] += (195 / 1800) * thermal + 65 * delta_h
    changed["focal_position_error_mm"] += 0.10 * delta_h + 0.21 * delta_f
    changed["back_reflection_intensity"] += 0.05 * delta_h + 0.08 * delta_f
    changed["plume_intensity"] += 0.04 * delta_h
    changed["vibration_rms"] += 0.05 * delta_h
    changed["robot_path_error_mm"] += 0.025 * delta_h
    changed["bead_width_mm"] += 0.125 * delta_f - 0.04 * delta_l
    changed["porosity_risk"] += 0.08 * delta_h
    changed["visual_defect_score"] += 11 * delta_f + 10 * delta_h
    changed["lens_contamination_level"] += 0.12 * delta_h
    changed["production_load"] = new_load
    changed["latent_health"] = new_health
    changed["latent_fault_severity"] = new_fault

    # Recover V2's continuous hazard, retaining its original latent innovation.
    urgency = changed["maintenance_urgency_score"].to_numpy() / 100
    hazard = np.log(urgency / (1 - urgency)) / 5.8 + 0.43
    hazard = np.clip(hazard + 0.34 * delta_h + (0.22 + 0.12 * 0.50) * delta_f + 0.05 * delta_l, 0, 1.5)
    new_urgency = 100 / (1 + np.exp(-5.8 * (hazard - 0.43)))
    changed["maintenance_urgency_score"] = new_urgency
    changed["maintenance_label"] = np.select([new_urgency > 70, new_urgency > 40], ["high", "medium"], default="low")
    changed["high_risk"] = new_urgency >= threshold
    changed["near_boundary"] = np.abs(new_urgency - threshold) <= margin
    changed["failure_hazard"] = 1 / (1 + np.exp(-7 * (hazard - 0.72)))
    changed["process_instability_score"] = np.clip(
        100 * (0.70 * hazard + 0.30 * changed["visual_defect_score"].clip(0, 100) / 100), 0, 100,
    )
    changed["provenance_source"] = config["experiment"]
    changed = _clip_features(changed)
    # The pilot does not resimulate binary alarms/events or operating-cost fields.
    changed["load_driver_fbm"] = driver
    changed["fault_driver_fbm"] = fault_driver
    return changed


def load_archive(archive: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict, dict]:
    manifest = json.loads((archive / "manifest.json").read_text())
    names = ("latent_and_nominal_observations.csv.gz", "split_manifest.csv", "resolved_config.json")
    hashes = {name: hashlib.sha256((archive / name).read_bytes()).hexdigest() for name in names}
    if any(manifest["outputs_sha256"][name] != sha for name, sha in hashes.items()):
        raise ValueError("The V2 archive does not match its recorded hashes.")
    data = pd.read_csv(archive / names[0])
    cases = pd.read_csv(archive / names[1])
    if not data["record_id"].is_unique or not cases["case_id"].is_unique:
        raise ValueError("Expected unique records and disjoint case assignments.")
    cols = ["case_id", "seed", "split", "mixture", "shift"]
    observed = data[cols].drop_duplicates().sort_values("case_id").reset_index(drop=True)
    allocation = cases[cols].sort_values("case_id").reset_index(drop=True)
    if not observed.equals(allocation) or not data["scenario"].eq("focal_drift").all():
        raise ValueError("Expected the archived V2 focal-drift design and case assignments.")
    return data, cases, json.loads((archive / names[2]).read_text()), hashes


def paired_decisions(test, cases, predictor, budget, seed):
    features = test[FEATURE_COLUMNS]
    p = predictor.predict(features)
    d, s, b = predictor.uncertainty_components(features, p)
    q, rankings = routing_scores(features, p, d, s, b, HumanReviewRouter())
    no_review = codes(p, q, False)
    escalated = codes(p, q, True)
    case_index = pd.Index(cases["case_id"]).get_indexer(test["case_id"])
    if (case_index < 0).any():
        raise ValueError("Missing case in the evaluation split.")
    tie = np.random.default_rng(np.random.SeedSequence([seed, 703])).permutation(len(test))
    masks = scope_masks(test)
    counts, selections = {}, {}
    for arm in ARMS:
        selected = np.zeros(len(test), dtype=bool)
        if arm != "no_review":
            priority = rankings[arm]
            selected[tie[np.argsort(-priority[tie], kind="stable")[:round(budget * len(test))]]] = True
        action = np.where(selected, escalated, no_review)
        counts[arm] = case_counts(
            no_review, action, selected, test["high_risk"].to_numpy(), case_index, masks, len(cases)
        )
        selections[arm] = (selected, action)
    return p, counts, list(masks), selections


def paired_summaries(cases, models, scopes, repetitions, seed):
    """Use common whole-case weights and report conditional experimental contrasts."""
    weights = _bootstrap_weights(cases, repetitions, np.random.default_rng(seed)).astype(float)
    blocks = {
        key: {arm: np.concatenate([sample[arm] for sample in samples], axis=1) for arm in ARMS}
        for key, samples in models.items()
    }
    draws = {
        key: {
            arm: {scope: ratios(weights @ counts[i]) for i, scope in enumerate(scopes)}
            for arm, counts in arms.items()
        }
        for key, arms in blocks.items()
    }

    def row(values, **labels):
        valid = values[1:][np.isfinite(values[1:])]
        lo, hi = np.quantile(valid, [0.025, 0.975]) if len(valid) else (np.nan, np.nan)
        return dict(**labels, estimate=values[0], ci95_low=lo, ci95_high=hi, valid_draws=len(valid))

    rows = []
    for train, test in draws:
        per_arm = draws[train, test]
        for scope in scopes:
            for arm in ARMS:
                for metric in ROUTING_METRICS:
                    values = per_arm[arm][scope][metric]
                    rows.append(row(values, train=train, test=test, scope=scope, arm=arm,
                                    metric=metric, contrast="absolute"))
            for metric in ROUTING_METRICS:
                for arm, contrast in (("urgency_only", "minus_urgency"),
                                      ("full_without_support", "minus_full_without_support")):
                    difference = per_arm["full_orchestra"][scope][metric] - per_arm[arm][scope][metric]
                    rows.append(row(difference, train=train, test=test, scope=scope, arm="full_orchestra",
                                    metric=metric, contrast=contrast))
    for scope in scopes:
        for metric in ROUTING_METRICS:
            fbm_result = draws["fbm", "fbm"]
            baseline = draws["v2", "v2"]
            change = ((fbm_result["full_orchestra"][scope][metric] - fbm_result["urgency_only"][scope][metric])
                      - (baseline["full_orchestra"][scope][metric] - baseline["urgency_only"][scope][metric]))
            rows.append(row(change, train="matched", test="fbm_minus_v2", scope=scope, arm="full_orchestra",
                            metric=metric, contrast="change_in_advantage"))
    return pd.DataFrame(rows)


def temporal_metrics(variants, test_cases):
    rows = []
    for version_name, data in variants.items():
        for case, frame in data.groupby("case_id", sort=False):
            for variable in MONITOR_COLUMNS:
                y = frame[variable].to_numpy()
                sd = y.std()
                rows.append({
                    "version": version_name, "case_id": case, "variable": variable,
                    "lag1_correlation": np.corrcoef(y[:-1], y[1:])[0, 1] if sd else np.nan,
                    "normalized_roughness": np.sqrt(np.mean(np.diff(y)**2)) / sd if sd else np.nan,
                    "within_case_sd": sd,
                })
    return pd.DataFrame(rows).merge(test_cases[["case_id", "seed", "mixture", "shift"]], on="case_id",
                                     validate="many_to_one")


def run(config, output):
    from xgboost import XGBRegressor, __version__ as xgb_version

    if not output.resolve().is_relative_to(HERE) or output.resolve() == HERE:
        raise ValueError("Keep experiment outputs in a new directory under experiments/perlin_issue07.")
    data, cases, v2_settings, hashes = load_archive(ARCHIVE)
    output.mkdir(parents=True, exist_ok=False)
    (output / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    data = data.sort_values(["case_id", "cycle"]).reset_index(drop=True)
    variants = {
        "v2": data,
        "fbm": apply_fbm(data, config, v2_settings["reference_threshold"], v2_settings["boundary_margin"]),
    }
    test_cases = cases.query("split == 'test'").sort_values("case_id")
    test_data = {name: df.query("split == 'test'") for name, df in variants.items()}
    diagnostics = temporal_metrics(test_data, test_cases)
    compressed = {"method": "gzip", "mtime": 0}
    diagnostics.to_csv(output / "trajectory_metrics.csv.gz", index=False, compression=compressed)
    pd.concat([frame.assign(version=name) for name, frame in test_data.items()]).groupby(
        ["version", "seed", "mixture", "shift"], as_index=False
    ).agg(
        observations=("record_id", "size"), cases=("case_id", "nunique"),
        high_risk=("high_risk", "sum"), near_boundary=("near_boundary", "sum"),
        min_urgency=("maintenance_urgency_score", "min"), max_urgency=("maintenance_urgency_score", "max"),
    ).to_csv(output / "risk_counts.csv", index=False)
    edges = np.arange(0, 101, 2)
    histogram = []
    for name, frame in test_data.items():
        counts, _ = np.histogram(frame["maintenance_urgency_score"], bins=edges)
        histogram.append(pd.DataFrame({"version": name, "lower": edges[:-1], "upper": edges[1:], "count": counts}))
    pd.concat(histogram, ignore_index=True).to_csv(output / "urgency_histogram.csv", index=False)

    runs, error_rows, detail = {}, [], []
    for seed in v2_settings["seeds"]:
        predictors = {}
        for name, frame in variants.items():
            subset = frame.loc[frame["seed"].eq(seed)]
            predictor, _, _ = fit_xgb_with_calibration(
                subset.query("split == 'train'"), subset.query("split == 'calibration'"), seed=seed,
                folds=v2_settings["cv_folds"], xgb_estimators=v2_settings["xgb_estimators"],
            )
            if not all(isinstance(model, XGBRegressor) for model in [predictor.model, *predictor.ensemble_models]):
                raise RuntimeError("Expected XGBoost for both versions.")
            predictors[name] = predictor
        for mix in v2_settings["test_cases_per_distribution"]:
            cohort = test_cases.loc[test_cases["seed"].eq(seed) & test_cases["mixture"].eq(mix)]
            for scenario, offsets in v2_settings["measurement_shifts"].items():
                blocks, case_blocks = runs.setdefault((mix, scenario), ({}, []))
                case_blocks.append(cohort)
                for test_name, source in test_data.items():
                    test = apply_shift(source.loc[source["seed"].eq(seed) & source["mixture"].eq(mix)], offsets)
                    for train_name, predictor in predictors.items():
                        predicted, count, scopes, decisions = paired_decisions(test, cohort, predictor, config["budget"], seed)
                        blocks.setdefault((train_name, test_name), []).append(count)
                        errors = np.abs(predicted - test["maintenance_urgency_score"].to_numpy())
                        error_rows.append(dict(seed=seed, mixture=mix, mechanism=scenario, train=train_name,
                                               test=test_name, observations=len(test), mae=errors.mean()))
                        if train_name == test_name:
                            scores = test[["record_id", "case_id", "seed", "shift", "high_risk", "near_boundary"]].copy()
                            scores = scores.assign(version=test_name, scenario=scenario, mixture=mix, predicted_urgency=predicted)
                            for arm, (chosen, action) in decisions.items():
                                scores[f"{arm}_selected"] = chosen
                                scores[f"{arm}_action"] = action
                            detail.append(scores)
        print(f"Completed seed {seed}", flush=True)

    pd.concat(detail, ignore_index=True).to_csv(output / "paired_decisions.csv.gz", index=False, compression=compressed)
    pd.DataFrame(error_rows).to_csv(output / "prediction_mae.csv", index=False)
    summary = pd.concat([
        paired_summaries(pd.concat(case_blocks, ignore_index=True), blocks, scopes,
                         config["bootstrap_repetitions"], config["bootstrap_seed"]).assign(mixture=mix, mechanism=shift)
        for (mix, shift), (blocks, case_blocks) in runs.items()
    ], ignore_index=True)
    summary.to_csv(output / "routing_comparison.csv.gz", index=False, compression=compressed)

    illustration_cases = test_cases.loc[
        test_cases["seed"].eq(config["illustration_seed"])
        & test_cases["mixture"].eq(config["illustration_mixture"])
        & test_cases["shift"].eq("id")
    ]
    label_counts = test_data["v2"].groupby("case_id")["high_risk"].nunique()
    crossing = illustration_cases.loc[illustration_cases["case_id"].isin(label_counts.index[label_counts.eq(2)])]
    candidates = crossing if len(crossing) else illustration_cases
    representative = candidates["case_id"].min()
    examples = pd.concat([
        frame.loc[frame["case_id"].eq(representative), [
            "case_id", "cycle", "timestamp_s", *MONITOR_COLUMNS
        ]].assign(version=name)
        for name, frame in test_data.items()
    ], ignore_index=True)
    examples.to_csv(output / "illustrative_trajectory.csv", index=False)
    columns = list(MONITOR_COLUMNS)
    correlations = []
    for name, frame in test_data.items():
        within = frame[columns] - frame.groupby("case_id")[columns].transform("mean")
        correlations.append(within.corr().rename_axis("feature").reset_index().assign(version=name))
    pd.concat(correlations, ignore_index=True).to_csv(output / "within_case_correlations.csv", index=False)
    manifest = {
        "experiment": config["experiment"], "archive_sha256": hashes, "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "base_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "python": platform.python_version(),
        "packages": {**{name: version(name) for name in ("numpy", "pandas", "scikit-learn", "matplotlib")},
                     "xgboost": xgb_version},
        "test_cases_per_version": len(test_cases), "test_observations_per_version": len(test_data["v2"]),
        "illustrative_case": representative,
        "outputs_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(output.iterdir())},
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=HERE / "config.json")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = run(json.loads(args.config.read_text()), args.output_dir)
    print(json.dumps({k: manifest[k] for k in ("experiment", "test_cases_per_version", "test_observations_per_version")}))
