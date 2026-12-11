"""Compare frozen interval rules on case-disjoint ID and sensor-shift data."""

import argparse
from dataclasses import dataclass
from importlib.metadata import version
from math import ceil
from pathlib import Path
import hashlib
import json
import platform
import subprocess

import numpy as np
import pandas as pd

from .crossed_design import POWER
from .crossed_routing import _bootstrap_weights
from .prediction import fit_predictor
from .schema import FEATURE_COLUMNS

DEFAULT_CONFIG = Path(__file__).with_name("ood_recalibration_v1.json")
METRICS = {
    "coverage": ("covered", "rows"),
    "mean_width": ("width", "rows"),
    "mean_interval_score": ("interval_score", "rows"),
    "case_target_rate": ("case_target_met", "cases"),
    "defer_rate": ("deferred", "rows"),
    "retained_coverage": ("retained_covered", "retained"),
    "retained_risk_error": ("retained_error", "retained"),
    "high_risk_defer_rate": ("high_risk_deferred", "high_risk"),
}


def verify_archive(input_dir, config):
    manifest = json.loads((input_dir / "manifest.json").read_text())
    if manifest["dataset_version"] != config["dataset_version"] or not manifest["support_checks_passed"]:
        raise ValueError("The validated crossed-routing archive is required.")
    filenames = [f'{config["dataset_version"]}.csv', "split_manifest.csv", "resolved_config.json"]
    hashes = {name: hashlib.sha256((input_dir / name).read_bytes()).hexdigest() for name in filenames}
    if any(manifest["outputs_sha256"][name] != digest for name, digest in hashes.items()):
        raise ValueError("The input archive differs from its recorded hashes.")
    frame = pd.read_csv(input_dir / filenames[0])
    cases = pd.read_csv(input_dir / filenames[1])
    settings = json.loads((input_dir / filenames[2]).read_text())
    if not cases["case_id"].is_unique or not frame["record_id"].is_unique:
        raise ValueError("Cases and records must have unique IDs in their respective manifests.")
    metadata = ["case_id", "seed", "split", "shift", "assigned_risk"]
    actual = frame[metadata].drop_duplicates().sort_values("case_id").reset_index(drop=True)
    expected = cases[metadata].sort_values("case_id").reset_index(drop=True)
    if not actual.equals(expected):
        raise ValueError("Archived cases disagree with the allocation manifest.")
    if not frame.groupby("case_id")["cycle"].agg(
        lambda cycles: sorted(cycles) == list(range(settings["cycles_per_case"]))
    ).all():
        raise ValueError("An archived case has missing or duplicate cycles.")
    if set(cases["seed"]) != set(settings["seeds"]) or set(cases["split"]) != {"train", "calibration", "test"}:
        raise ValueError("Archived partitions or seeds disagree with the protocol inputs.")
    if not cases.loc[cases["split"].eq("train"), "shift"].eq("id").all():
        raise ValueError("All training cases must be ID.")
    if not frame["maintenance_urgency_score"].between(0, 100).all() or not np.isfinite(frame[FEATURE_COLUMNS]).all().all():
        raise ValueError("The archive contains invalid reference urgency or predictor features.")
    return frame, cases, settings, hashes


def allocate(cases, config):
    """Assign gate-fit roles and severity without examining outcomes or features."""
    assigned = cases.sort_values("case_id").reset_index(drop=True).copy()
    assigned["role"] = assigned["split"].replace({"calibration": "residual_calibration"})
    assigned["power_bias_w"] = 0
    severities = config["ood_power_bias_w"]
    for (seed, split, shift, _), positions in assigned.groupby(
        ["seed", "split", "shift", "assigned_risk"]
    ).indices.items():
        if split == "train":
            continue
        rng = np.random.default_rng(np.random.SeedSequence([int(seed), 1001, int(positions[0])]))
        order = rng.permutation(positions)
        if shift == "ood":
            if len(order) % len(severities):
                raise ValueError("OOD groups must divide evenly among severity levels.")
            assigned.loc[order, "power_bias_w"] = np.repeat(severities, len(order) // len(severities))
        elif split == "calibration":
            size = config["gate_id_cases_per_risk"]
            if size <= 0 or size >= len(order):
                raise ValueError("Reserve separate ID cases for the gate and residual calibration.")
            assigned.loc[order[:size], "role"] = "gate_calibration"
    assigned["group"] = assigned["power_bias_w"].astype(str) + "_" + assigned["assigned_risk"]
    return assigned


def reshape_measurement(frame, cases, old_bias):
    out = frame.merge(cases[["case_id", "role", "power_bias_w", "group"]], on="case_id", validate="many_to_one",
                      suffixes=("_old", ""))
    out[POWER] += out["power_bias_w"] - np.where(out["shift"].eq("ood"), old_bias, 0)
    return out.sort_values(["case_id", "cycle"]).reset_index(drop=True)


@dataclass(frozen=True)
class PowerGate:
    mean: float
    scale: float
    threshold: float

    def scores(self, frame):
        first = frame.loc[frame["cycle"].eq(0), ["case_id", POWER]].set_index("case_id")[POWER]
        return (first.sub(self.mean).abs() / self.scale).rename("gate_score")

    def flags(self, scores):
        return scores.gt(self.threshold)


def fit_gate(train, gate_cases, quantile):
    first = train.loc[train["cycle"].eq(0), POWER]
    scale = float(first.std())
    if not np.isfinite(scale) or scale <= 0 or gate_cases.empty:
        raise ValueError("The power gate needs nondegenerate training and independent ID calibration.")
    origin = PowerGate(float(first.mean()), scale, 0)
    return PowerGate(origin.mean, scale, float(origin.scores(gate_cases).quantile(quantile, interpolation="higher")))


def case_radii(residuals, coverage):
    """Use a within-case order statistic followed by a finite-sample case rank."""
    case_scores = residuals.groupby("case_id")["error"].agg(
        lambda errors: float(np.sort(errors)[ceil(coverage * len(errors)) - 1])
    )
    rank = ceil((len(case_scores) + 1) * coverage)
    # A 100-point radius yields the full [0, 100] target domain.
    radius = float(np.sort(case_scores)[rank - 1]) if rank <= len(case_scores) else 100.0
    return radius, len(case_scores)


def fit_intervals(train, gate_rows, calibration, settings, config, seed):
    from xgboost import XGBRegressor

    coverage = config["nominal_coverage"]
    predictor = fit_predictor(train, seed=seed, xgb_estimators=settings["xgb_estimators"])
    if not isinstance(predictor.model, XGBRegressor):
        raise RuntimeError("This study requires the archived XGBoost model family.")
    gate = fit_gate(train, gate_rows, config["gate_quantile"])
    scores = gate.scores(calibration)
    residuals = calibration[["case_id", "record_id", "shift", "power_bias_w", "assigned_risk"]].copy()
    residuals["error"] = np.abs(
        calibration["maintenance_urgency_score"].to_numpy() - predictor.predict(calibration[FEATURE_COLUMNS])
    )
    residuals = residuals.join(scores, on="case_id")
    residuals["gate_shifted"] = gate.flags(residuals["gate_score"])
    original = float(residuals.loc[residuals["shift"].eq("id"), "error"].quantile(coverage))
    pooled, pooled_n = case_radii(residuals, coverage)
    fitted = {
        "gate": gate.__dict__, "original": original, "pooled_case": pooled,
        "pooled_residual_cases": pooled_n, "calibration_gate_cases": gate_rows["case_id"].nunique(),
        "residual_id_cases": residuals.loc[residuals["shift"].eq("id"), "case_id"].nunique(),
        "residual_ood_cases": residuals.loc[residuals["shift"].eq("ood"), "case_id"].nunique(),
        "max_calibration_score": float(scores.max()),
    }
    for category in (False, True):
        subset = residuals.loc[residuals["gate_shifted"].eq(category)]
        radius, n = case_radii(subset, coverage)
        fitted[f"gated_radius_{int(category)}"] = radius
        fitted[f"gated_cases_{int(category)}"] = n
    return predictor, gate, fitted, residuals


def interval_rows(predictions, truth, radius, coverage):
    lower = np.clip(predictions - radius, 0, 100)
    upper = np.clip(predictions + radius, 0, 100)
    width = upper - lower
    covered = (truth >= lower) & (truth <= upper)
    interval_score = width + 2 / (1 - coverage) * (
        np.maximum(lower - truth, 0) + np.maximum(truth - upper, 0)
    )
    return lower, upper, width, covered, interval_score


def evaluate(test, predictor, gate, fitted, config):
    predictions = predictor.predict(test[FEATURE_COLUMNS])
    result = test[[
        "case_id", "record_id", "seed", "group", "cycle", "power_bias_w", "assigned_risk", "maintenance_urgency_score",
    ]].copy().join(gate.scores(test), on="case_id")
    result["predicted_urgency"] = predictions
    result["gate_shifted"] = gate.flags(result["gate_score"])
    coverage = config["nominal_coverage"]
    truth = result["maintenance_urgency_score"].to_numpy()
    threshold = config["risk_action_threshold"]
    operational = []
    for method, radius in (
        ("original", fitted["original"]),
        ("pooled_case", fitted["pooled_case"]),
        ("ood_aware", np.where(result["gate_shifted"], fitted["gated_radius_1"], fitted["gated_radius_0"])),
    ):
        lower, upper, width, covered, score = interval_rows(predictions, truth, radius, coverage)
        too_wide = width > config["width_limit"]
        crosses_threshold = (lower < threshold) & (upper >= threshold)
        outside_calibration = result["gate_score"].to_numpy() > fitted["max_calibration_score"]
        defer = too_wide | crosses_threshold | outside_calibration
        operational.append(result.assign(
            method=method, radius=radius, lower=lower, upper=upper, width=width, covered=covered,
            too_wide=too_wide, crosses_threshold=crosses_threshold, outside_calibration=outside_calibration,
            interval_score=score, deferred=defer, retained=~defer, retained_covered=~defer & covered,
            retained_error=~defer & ((lower >= threshold) != (truth >= threshold)),
            high_risk=truth >= threshold, high_risk_deferred=(truth >= threshold) & defer,
        ))
    return pd.concat(operational, ignore_index=True)


def summarize(traces, cases, config):
    outcomes = ["covered", "width", "interval_score", "deferred", "retained", "retained_covered",
                "retained_error", "high_risk", "high_risk_deferred"]
    grouped = traces.groupby(["method", "case_id"])
    totals = grouped[outcomes].sum()
    totals["rows"] = grouped.size()
    totals["cases"] = 1
    totals["case_target_met"] = totals["covered"] >= np.ceil(config["nominal_coverage"] * totals["rows"])
    names = list(totals.columns)
    matrices = {
        method: totals.loc[method].reindex(cases["case_id"]).to_numpy(dtype=float)
        for method in totals.index.get_level_values("method").unique()
    }
    scopes = [
        ("all", "all", np.ones(len(cases), dtype=bool)),
        *[("distribution", shift, cases["shift"].eq(shift).to_numpy()) for shift in ("id", "ood")],
        *[("severity", str(bias), cases["power_bias_w"].eq(bias).to_numpy()) for bias in sorted(cases["power_bias_w"].unique())],
        *[("risk", risk, cases["assigned_risk"].eq(risk).to_numpy()) for risk in ("low", "high")],
        *[("severity_risk", group, cases["group"].eq(group).to_numpy()) for group in sorted(cases["group"].unique())],
    ]
    weights = _bootstrap_weights(cases, config["bootstrap_repetitions"], np.random.default_rng(1002))
    rows = []
    for seed in ["pooled", *sorted(cases["seed"].unique())]:
        seed_mask = np.ones(len(cases), dtype=bool) if seed == "pooled" else cases["seed"].eq(seed).to_numpy()
        for scope, stratum, mask in scopes:
            idx = np.flatnonzero(seed_mask & mask)
            if not len(idx):
                continue
            sampled = weights[:, idx].astype(float)
            groups = {method: sampled @ matrix[idx] for method, matrix in matrices.items()}
            for metric, (top, bottom) in METRICS.items():
                a, b = names.index(top), names.index(bottom)
                rates = {method: np.divide(x[:, a], x[:, b], out=np.full(len(x), np.nan), where=x[:, b] > 0)
                         for method, x in groups.items()}
                for method, rates_for_method in rates.items():
                    contrasts = {"absolute": rates_for_method}
                    if method != "original":
                        contrasts["minus_original"] = rates_for_method - rates["original"]
                    if method == "ood_aware":
                        contrasts["minus_pooled_case"] = rates_for_method - rates["pooled_case"]
                    for contrast, estimates in contrasts.items():
                        valid = estimates[1:][np.isfinite(estimates[1:])]
                        ci_low, ci_high = np.quantile(valid, [0.025, 0.975]) if len(valid) else (np.nan, np.nan)
                        value = groups[method][0]
                        rows.append({
                            "seed": seed, "scope": scope, "stratum": stratum, "method": method,
                            "contrast": contrast, "metric": metric, "estimate": estimates[0],
                            "ci95_low": ci_low, "ci95_high": ci_high, "valid_draws": len(valid),
                            "cases": len(idx), "observations": int(value[names.index("rows")]),
                            "numerator": value[a] if contrast == "absolute" else np.nan,
                            "denominator": value[b] if contrast == "absolute" else np.nan,
                        })
    return pd.DataFrame(rows)


def plot(summary, output, config):
    import matplotlib.pyplot as plt

    values = summary.query("seed == 'pooled' and scope == 'severity' and contrast == 'absolute'")
    fig, axes = plt.subplots(1, 3, figsize=(12, 4), layout="constrained")
    for ax, metric in zip(axes, ("coverage", "mean_width", "mean_interval_score")):
        for method, group in values.loc[values["metric"].eq(metric)].groupby("method"):
            group = group.assign(bias=group["stratum"].astype(int)).sort_values("bias")
            ax.plot(group["bias"], group["estimate"], marker="o", label=method.replace("_", " "))
            ax.vlines(group["bias"], group["ci95_low"], group["ci95_high"], alpha=0.7)
        ax.set(title=metric.replace("_", " ").capitalize(), xlabel="Observed power bias (W)")
    axes[0].axhline(config["nominal_coverage"], linestyle="--", color="0.5")
    axes[0].legend(fontsize="small")
    axes[1].axhline(config["width_limit"], linestyle="--", color="0.5")
    fig.savefig(output, dpi=180)
    plt.close(fig)


def run(input_dir, output, config):
    severities = config["ood_power_bias_w"]
    if not severities or sorted(set(severities)) != severities or severities[0] <= 0:
        raise ValueError("Use distinct positive biases in increasing order.")
    if not 0 < config["nominal_coverage"] < 1 or not 0 < config["gate_quantile"] < 1:
        raise ValueError("Coverage and gate quantile must be strictly between 0 and 1.")
    if config["bootstrap_repetitions"] < 1 or not 0 < config["width_limit"] <= 100:
        raise ValueError("Use positive bootstrap repetitions and an interval width limit in (0, 100].")
    project = Path(__file__).resolve().parents[2]
    protected = [input_dir.resolve(), project / "src/results/phd_simulation", project / "results/crossed_routing_v1"]
    if any(output.resolve().is_relative_to(parent) for parent in protected):
        raise ValueError("Write to a new directory outside the frozen archives.")
    frame, archived_cases, settings, input_hashes = verify_archive(input_dir, config)
    cases = allocate(archived_cases, config)
    data = reshape_measurement(frame, cases, settings["power_measurement_shift_w"])
    output.mkdir(parents=True, exist_ok=False)
    (output / "resolved_config.json").write_text(json.dumps(config, indent=2) + "\n")
    cases.to_csv(output / "split_manifest.csv", index=False)
    data.groupby(["seed", "role", "power_bias_w", "assigned_risk"], as_index=False).agg(
        observations=("record_id", "size"), unique_cases=("case_id", "nunique"),
    ).to_csv(output / "sample_sizes.csv", index=False)

    fitted_by_seed, models, residuals = {}, {}, []
    for seed, subset in data.groupby("seed"):
        train = subset.query("role == 'train'")
        gate_rows = subset.query("role == 'gate_calibration'")
        calibration = subset.query("role == 'residual_calibration'")
        predictor, gate, fitted, residual = fit_intervals(train, gate_rows, calibration, settings, config, int(seed))
        fitted_by_seed[str(seed)] = fitted
        models[seed] = (predictor, gate, fitted)
        residuals.append(residual.assign(seed=seed))

    (output / "frozen_calibration.json").write_text(json.dumps(fitted_by_seed, indent=2) + "\n")
    pd.DataFrame.from_dict(fitted_by_seed, orient="index").rename_axis("seed").reset_index().drop(
        columns="gate"
    ).to_csv(output / "calibration_sizes_and_radii.csv", index=False)
    pd.concat(residuals, ignore_index=True).to_csv(
        output / "calibration_residuals.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
    )
    traces = [
        evaluate(subset, *models[seed], config)
        for seed, subset in data.query("role == 'test'").groupby("seed")
    ]
    combined = pd.concat(traces, ignore_index=True)
    combined.to_csv(output / "test_intervals.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    gate_cases = combined.loc[combined["method"].eq("ood_aware") & combined["cycle"].eq(0)]
    gate_cases.groupby(["seed", "power_bias_w", "assigned_risk"], as_index=False).agg(
        cases=("case_id", "size"),
        gate_positive_cases=("gate_shifted", "sum"),
        outside_calibration_cases=("outside_calibration", "sum"),
    ).to_csv(output / "test_gate_counts.csv", index=False)
    summary = summarize(combined, cases.query("role == 'test'").reset_index(drop=True), config)
    summary.to_csv(output / "interval_comparison.csv", index=False)
    plot(summary, output / "interval_comparison.png", config)
    primary = summary.query(
        "seed == 'pooled' and scope == 'severity_risk' and method == 'ood_aware' and contrast == 'absolute'"
    )
    coverage_pass = bool(primary.loc[primary["metric"].eq("coverage"), "estimate"].ge(config["nominal_coverage"]).all())
    width_pass = bool(primary.loc[primary["metric"].eq("mean_width"), "estimate"].le(config["width_limit"]).all())
    manifest = {
        "study_version": config["study_version"], "input_sha256": input_hashes,
        "test_cases": int(cases["role"].eq("test").sum()), "seeds": sorted(fitted_by_seed, key=int),
        "coverage_target_met_in_all_severity_risk_groups": coverage_pass,
        "mean_width_limit_met_in_all_severity_risk_groups": width_pass,
        "frozen_parameters": fitted_by_seed,
        "python": platform.python_version(),
        "packages": {name: version(name) for name in ("numpy", "pandas", "matplotlib", "scikit-learn")},
        "base_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip(),
        "source_sha256": {
            str(source.relative_to(project)): hashlib.sha256(source.read_bytes()).hexdigest()
            for source in sorted(Path(__file__).parent.glob("*.py"))
        },
        "outputs_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(output.iterdir()) if path.is_file()
        },
    }
    import xgboost

    manifest["packages"]["xgboost"] = xgboost.__version__
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("results/crossed_routing_v1"))
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = run(args.input_dir, args.output_dir, json.loads(args.config.read_text()))
    print(json.dumps({key: value for key, value in manifest.items() if "_met_" in key}))


if __name__ == "__main__":
    main()
