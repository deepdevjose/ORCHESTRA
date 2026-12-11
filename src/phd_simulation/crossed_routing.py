"""Run the prespecified ID/OOD × risk routing comparison in a fresh directory."""

import argparse
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import hashlib
import json
import platform
import subprocess

import numpy as np
import pandas as pd

from .crossed_design import GROUPS, build_dataset, support_diagnostics, support_summary
from .prediction import fit_xgb_with_calibration
from .review import HumanReviewRouter, action_from_urgency

DEFAULT_CONFIG = Path(__file__).with_name("crossed_routing_v1.json")
METRICS = ("action_recall", "action_precision", "false_positive_review_rate", "selection_rate")
NUMERATORS = [6, 6, 4, 3]
DENOMINATORS = [1, 5, 2, 0]
COUNT_COLUMNS = (
    "observations", "high_risk", "low_risk", "selected", "low_risk_selected",
    "actions_3_or_4", "high_risk_actions_3_or_4",
)


def routing_scores(frame, urgency, disagreement, support, boundary, router):
    """Keep the legacy full formula and expose its support-only ablation."""
    uncertainty = np.clip(0.25 * disagreement + 0.60 * support + 0.15 * boundary, 0, 1)
    support_free = np.clip(0.25 * disagreement + 0.15 * boundary, 0, 1)
    scores = {
        "urgency_only": urgency,
        "uncertainty_only": support_free,
        "support_only": support,
        "urgency_uncertainty": router.priority_scores(frame, urgency, support_free, include_conflict=False),
        "full_orchestra": router.priority_scores(frame, urgency, uncertainty),
        "full_without_support": router.priority_scores(frame, urgency, support_free),
    }
    return uncertainty, scores


def case_counts(case_indices, high, selected, high_action, n_cases):
    """Reduce row decisions to additive counts without splitting trajectories."""
    counts = (np.ones(len(high)), high, ~high, selected, selected & ~high, high_action, high & high_action)
    return np.column_stack([
        np.bincount(case_indices, weights=column, minlength=n_cases) for column in counts
    ])


def metric_values(counts):
    numerator, denominator = counts[..., NUMERATORS], counts[..., DENOMINATORS]
    return np.divide(numerator, denominator, out=np.full(numerator.shape, np.nan), where=denominator > 0)


def evaluate_seed(data, cases, config, seed):
    from xgboost import XGBRegressor

    train = data.loc[data["split"].eq("train")]
    calibration = data.loc[data["split"].eq("calibration") & data["shift"].eq("id")]
    test = data.loc[data["split"].eq("test")].copy()
    predictor, _, radius = fit_xgb_with_calibration(
        train, calibration, seed=seed, folds=config["cv_folds"], xgb_estimators=config["xgb_estimators"],
    )
    if not all(isinstance(model, XGBRegressor) for model in [predictor.model, *predictor.ensemble_models]):
        raise RuntimeError("The crossed routing study requires XGBoost for all ensemble members.")
    # Remove label and design metadata from the inputs passed to scoring.
    features = test[predictor.feature_columns]
    predictions = predictor.predict(features)
    disagreement, support, boundary = predictor.uncertainty_components(features, predictions)
    router = HumanReviewRouter(budget=config["review_budget"])
    uncertainty, scores = routing_scores(features, predictions, disagreement, support, boundary, router)
    selected_count = max(1, round(len(test) * config["review_budget"]))
    high = test["high_risk"].to_numpy()
    case_index = pd.Index(cases["case_id"]).get_indexer(test["case_id"])
    if (case_index < 0).any():
        raise ValueError("Test data contains a case absent from the split manifest.")

    # The downstream action rule and its q are shared across every arm.
    base_action = np.array([action_from_urgency(u, q, full_review=False) for u, q in zip(predictions, uncertainty)])
    selected_action = np.array([action_from_urgency(u, q, full_review=True) for u, q in zip(predictions, uncertainty)])

    def evaluate(indices):
        selected = np.zeros(len(test), dtype=bool)
        selected[indices] = True
        actions = np.where(selected, selected_action, base_action)
        return selected, actions, case_counts(case_index, high, selected, actions >= 3, len(cases))

    trace = test[["record_id", "case_id", "seed", "group", "maintenance_urgency_score", "high_risk"]].copy()
    trace = trace.assign(predicted_urgency=predictions, uncertainty=uncertainty, disagreement=disagreement,
                         support_distance=support, boundary_proximity=boundary)
    counts = {}
    rng = np.random.default_rng(np.random.SeedSequence([seed, 2]))
    random_counts = []
    random_rows = []
    for repeat in range(config["random_repetitions"]):
        _, _, count = evaluate(rng.permutation(len(test))[:selected_count])
        random_counts.append(count)
        totals = count.sum(axis=0)
        random_rows.append({"seed": seed, "repeat": repeat + 1, **dict(zip(COUNT_COLUMNS, totals)),
                            **dict(zip(METRICS, metric_values(totals)))})
    counts["random"] = np.mean(random_counts, axis=0)

    # Use one seed-specific, label-blind order for ties in every ranked arm.
    tie_order = np.random.default_rng(np.random.SeedSequence([seed, 3])).permutation(len(test))
    for name, score in scores.items():
        positions = tie_order[np.argsort(-score[tie_order], kind="stable")[:selected_count]]
        selected, actions, counts[name] = evaluate(positions)
        trace[f"{name}_score"] = score
        trace[f"{name}_selected"] = selected
        trace[f"{name}_action"] = actions
    return counts, trace, random_rows, radius


def _bootstrap_weights(cases, repetitions, rng):
    # The same whole-case counts go into every strategy and contrast.
    weights = np.zeros((repetitions + 1, len(cases)), dtype=np.int32)
    weights[0] = 1
    for positions in cases.groupby(["seed", "group"]).indices.values():
        n = len(positions)
        weights[1:, positions] = rng.multinomial(n, np.full(n, 1 / n), size=repetitions)
    return weights


def summarize(cases, all_counts, config):
    """Report pooled and seed-specific point estimates and paired bootstrap intervals."""
    counts = {name: np.concatenate([block[name] for block in all_counts]) for name in all_counts[0]}
    rng = np.random.default_rng(np.random.SeedSequence([*config["seeds"], 4]))
    weights = _bootstrap_weights(cases, config["bootstrap_repetitions"], rng)
    masks = {"all": np.ones(len(cases), dtype=bool)}
    masks.update({shift: cases["shift"].eq(shift).to_numpy() for shift in ("id", "ood")})
    masks.update({group: cases["group"].eq(group).to_numpy() for group in GROUPS})
    rows = []

    def add_rows(analysis, strategy, scope, seed, estimates, point_counts=None):
        for i, metric in enumerate(METRICS):
            point = estimates[0, i]
            draws = estimates[1:, i]
            # A missing denominator means the metric is undefined in that draw.
            valid = draws[np.isfinite(draws)]
            lower, upper = np.quantile(valid, [0.025, 0.975]) if len(valid) else (np.nan, np.nan)
            rows.append({
                "analysis": analysis, "strategy": strategy, "scope": scope, "seed": seed,
                "metric": metric, "estimate": point, "ci95_low": lower, "ci95_high": upper,
                "valid_bootstrap_draws": len(valid),
                "numerator": point_counts[NUMERATORS[i]] if point_counts is not None else np.nan,
                "denominator": point_counts[DENOMINATORS[i]] if point_counts is not None else np.nan,
            })

    for seed in ["pooled", *config["seeds"]]:
        seed_mask = np.ones(len(cases), dtype=bool) if seed == "pooled" else cases["seed"].eq(seed).to_numpy()
        estimates = {}
        for scope, mask in masks.items():
            positions = np.flatnonzero(seed_mask & mask)
            # Convert the slice once so integer weights use floating-point matrix multiplication.
            sampled = weights[:, positions].astype(float)
            for name, matrix in counts.items():
                totals = sampled @ matrix[positions]
                estimates[scope, name] = metric_values(totals)
                add_rows("strategy", name, scope, seed, estimates[scope, name], totals[0])
                if name != "random":
                    add_rows("versus_random", name, scope, seed,
                             estimates[scope, name] - estimates[scope, "random"])
            add_rows("support_ablation", "full_minus_full_without_support", scope, seed,
                     estimates[scope, "full_orchestra"] - estimates[scope, "full_without_support"])
        for name in counts:
            add_rows("ood_minus_id", name, "ood_minus_id", seed, estimates["ood", name] - estimates["id", name])
    return pd.DataFrame(rows)


def plot_comparison(summary, path):
    import matplotlib.pyplot as plt

    main = summary.loc[
        summary["analysis"].eq("strategy") & summary["seed"].eq("pooled")
        & summary["scope"].eq("all") & summary["strategy"].ne("full_without_support")
    ]
    fig, axes = plt.subplots(2, 2, figsize=(11, 7), sharey=True, layout="constrained")
    for ax, metric in zip(axes.flat, METRICS):
        values = main.loc[main["metric"].eq(metric)]
        labels = values["strategy"].str.replace("_", " ")
        ax.hlines(labels, values["ci95_low"], values["ci95_high"], color="#37618a")
        ax.scatter(values["estimate"], labels, color="#174568", zorder=3)
        ax.set_title(metric.replace("_", " ").capitalize())
        ax.set_xlim(0, 1)
        ax.set_xlabel("Proportion")
        ax.grid(axis="x", alpha=0.2)
    fig.suptitle("Crossed routing at 25% review budget · paired case bootstrap")
    fig.savefig(path, dpi=180)
    plt.close(fig)


def run(config: dict, output: Path):
    if len(set(config["seeds"])) != len(config["seeds"]) or not config["seeds"]:
        raise ValueError("Provide a nonempty list of distinct study seeds.")
    for key in (
        "train_cases_per_risk", "calibration_cases_per_group", "test_cases_per_group",
        "cycles_per_case", "random_repetitions", "bootstrap_repetitions", "cv_folds", "xgb_estimators",
    ):
        if type(config[key]) is not int or config[key] < 1:
            raise ValueError(f"{key} must be a positive integer.")
    if config["review_budget"] != 0.25 or config["high_risk_threshold"] != 70:
        raise ValueError("This version fixes the review budget at 25% and the high-risk threshold at 70.")
    try:
        xgboost_package, xgboost_version = "xgboost", version("xgboost")
    except PackageNotFoundError:
        xgboost_package, xgboost_version = "xgboost-cpu", version("xgboost-cpu")
    project = Path(__file__).resolve().parents[2]
    frozen = project / "src/results/phd_simulation"
    if output.resolve().is_relative_to(frozen):
        raise ValueError("Use a fresh directory outside the frozen baseline.")
    output.mkdir(parents=True, exist_ok=False)
    (output / "resolved_config.json").write_text(json.dumps(config, indent=2) + "\n")
    data_frames, manifests, diagnostics, tests, count_blocks, traces, radii = [], [], [], [], [], [], {}
    random_rows = []
    for seed in config["seeds"]:
        data, manifest = build_dataset(config, seed)
        data_frames.append(data)
        manifests.append(manifest)
        diagnostics.append(support_diagnostics(data, manifest, config))
        test_cases = manifest.loc[manifest["split"].eq("test")].reset_index(drop=True)
        tests.append(test_cases)
        counts, trace, repetitions, radius = evaluate_seed(data, test_cases, config, seed)
        count_blocks.append(counts)
        traces.append(trace)
        random_rows.extend(repetitions)
        radii[str(seed)] = radius
    dataset = pd.concat(data_frames, ignore_index=True)
    manifest = pd.concat(manifests, ignore_index=True)
    if not manifest["case_id"].is_unique:
        raise ValueError("Case IDs must be unique across all splits and seeds.")
    dataset.to_csv(output / f'{config["dataset_version"]}.csv', index=False)
    manifest.to_csv(output / "split_manifest.csv", index=False)
    dataset.groupby(["seed", "split", "group"], as_index=False).agg(
        observations=("record_id", "size"), unique_cases=("case_id", "nunique"), high_risk=("high_risk", "sum"),
        high_risk_prevalence=("high_risk", "mean"),
    ).to_csv(output / "group_counts.csv", index=False)
    diagnostic = pd.concat(diagnostics, ignore_index=True)
    diagnostic.to_csv(output / "case_support.csv", index=False)
    checks = support_summary(diagnostic, config)
    checks.to_csv(output / "support_summary.csv", index=False)
    pd.concat(traces, ignore_index=True).to_csv(output / "test_scores.csv", index=False)
    pd.DataFrame(random_rows).to_csv(output / "random_repetitions.csv", index=False)
    summary = summarize(pd.concat(tests, ignore_index=True), count_blocks, config)
    summary.to_csv(output / "routing_results.csv", index=False)
    summary.loc[summary["analysis"].eq("strategy") & summary["scope"].isin(GROUPS)].to_csv(
        output / "four_group_performance.csv", index=False
    )
    plot_comparison(summary, output / "routing_comparison.png")
    run_manifest = {
        "dataset_version": config["dataset_version"],
        "support_checks_passed": bool(checks["checks_passed"].all()),
        "id_only_calibration_radii": radii,
        "python": platform.python_version(),
        "packages": {
            **{name: version(name) for name in ("numpy", "pandas", "scipy", "scikit-learn", "matplotlib")},
            xgboost_package: xgboost_version,
        },
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip(),
        "source_status": subprocess.check_output(
            ["git", "status", "--porcelain", "--", "src/phd_simulation"], cwd=project, text=True
        ).splitlines(),
        "source_sha256": {
            str(file.relative_to(project)): hashlib.sha256(file.read_bytes()).hexdigest()
            for file in sorted(Path(__file__).parent.glob("*.py"))
        },
        "outputs_sha256": {
            file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in sorted(output.iterdir()) if file.is_file()
        },
    }
    (output / "manifest.json").write_text(json.dumps(run_manifest, indent=2) + "\n")
    return run_manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = run(json.loads(args.config.read_text()), args.output_dir)
    print(json.dumps({"output_dir": str(args.output_dir), "support_checks_passed": manifest["support_checks_passed"]}))


if __name__ == "__main__":
    main()
