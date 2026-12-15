"""Version 2 of the paired risk and distribution-shift routing experiment."""

import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess

import numpy as np
import pandas as pd

from .crossed_design_v2 import apply_shift, build_cases
from .crossed_routing import _bootstrap_weights, routing_scores
from .prediction import fit_xgb_with_calibration
from .review import HumanReviewRouter, _conflict_score, _expert_observable_estimate, action_from_urgency
from .schema import FEATURE_COLUMNS

DEFAULT_CONFIG = Path(__file__).with_name("crossed_routing_v2.json")
COUNT_NAMES = (
    "rows", "high", "low", "selected", "low_selected", "ood_selected", "positive",
    "tp", "tn", "corrected", "introduced",
)
METRICS = {
    "action_recall": ("tp", "high", 1),
    "action_precision": ("tp", "positive", 1),
    "specificity": ("tn", "low", 1),
    "false_positive_review_rate": ("low_selected", "low", 1),
    "selection_rate": ("selected", "rows", 1),
    "ood_share_of_reviews": ("ood_selected", "selected", 1),
    "corrected_per_100_reviews": ("corrected", "selected", 100),
    "introduced_per_100_reviews": ("introduced", "selected", 100),
    "net_per_100_reviews": ("net", "selected", 100),
    "net_per_100_observations": ("net", "rows", 100),
}


def codes(prediction, uncertainty, full_review):
    return np.array([action_from_urgency(p, q, full_review=full_review) for p, q in zip(prediction, uncertainty)])


def scope_masks(test):
    shifted = test["shift"].eq("ood").to_numpy()
    high = test["high_risk"].to_numpy()
    near = test["near_boundary"].to_numpy()
    return {
        "all": np.ones(len(test), dtype=bool),
        "id": ~shifted, "ood": shifted, "near_boundary": near,
        "id_low": ~shifted & ~high, "id_high": ~shifted & high,
        "ood_low": shifted & ~high, "ood_high": shifted & high,
    }


def case_counts(base, action, selected, high, case_index, masks, n_cases):
    positive = action >= 3
    base_correct = (base >= 3) == high
    correct = positive == high
    cols = (np.ones(len(high)), high, ~high, selected, selected & ~high, selected & masks["ood"],
            positive, high & positive, ~high & ~positive, ~base_correct & correct, base_correct & ~correct)
    return np.array([
        np.column_stack([np.bincount(case_index[mask], weights=col[mask], minlength=n_cases) for col in cols])
        for mask in masks.values()
    ])


def ratios(counts):
    values = dict(zip(COUNT_NAMES, counts.T))
    values["net"] = values["corrected"] - values["introduced"]
    return {
        name: np.divide(values[a] * scale, values[b], out=np.full(len(counts), np.nan), where=values[b] > 0)
        for name, (a, b, scale) in METRICS.items()
    }


def arm_scores(features, prediction, d, s, b):
    router = HumanReviewRouter()
    q, scores = routing_scores(features, prediction, d, s, b, router)
    conflict = features.apply(_conflict_score, axis=1).to_numpy()
    urgency = np.clip((prediction - 55) / 45, 0, 1)
    for label, altered_q in (
        ("full_without_disagreement", np.clip(0.60 * s + 0.15 * b, 0, 1)),
        ("full_without_boundary", np.clip(0.25 * d + 0.60 * s, 0, 1)),
    ):
        scores[label] = np.clip(0.58 * altered_q + 0.24 * conflict + 0.18 * urgency, 0, 1)
    scores["full_without_conflict"] = np.clip(0.58 * q + 0.18 * urgency, 0, 1)
    scores["full_without_direct_urgency"] = np.clip(0.58 * q + 0.24 * conflict, 0, 1)
    return q, scores


def evaluate_scores(test, cases, config, seed, predictor):
    features = test[FEATURE_COLUMNS]
    p = predictor.predict(features)
    d, s, b = predictor.uncertainty_components(features, p)
    q, scores = arm_scores(features, p, d, s, b)
    z = (features - predictor.means).abs() / predictor.stds
    no_review = codes(p, q, False)
    auto = codes(p, q, True)
    auto_no_support = codes(p, np.clip(0.25 * d + 0.15 * b, 0, 1), True)
    noise_rng = np.random.default_rng(np.random.SeedSequence([seed, 702]))
    estimate = np.clip(features.apply(_expert_observable_estimate, axis=1).to_numpy() +
                       noise_rng.normal(0, 5, len(test)), 0, 100)
    expert = codes(0.45 * p + 0.55 * estimate, q, True)
    masks = scope_masks(test)
    high = test["high_risk"].to_numpy()
    case_index = pd.Index(cases["case_id"]).get_indexer(test["case_id"])
    if (case_index < 0).any():
        raise ValueError("Missing test case in the split manifest.")
    empty = np.zeros(len(test), dtype=bool)
    tie = np.random.default_rng(np.random.SeedSequence([seed, 703])).permutation(len(test))
    orders = {name: tie[np.argsort(-score[tie], kind="stable")] for name, score in scores.items()}
    rng = np.random.default_rng(np.random.SeedSequence([seed, 704]))
    random_orders = [rng.permutation(len(test)) for _ in range(config["random_repetitions"])]
    trace = test[["record_id", "case_id", "seed", "shift", "maintenance_urgency_score", "high_risk", "near_boundary"]].copy()
    trace = trace.assign(predicted_urgency=p, uncertainty=q, disagreement=d, support_distance=s, boundary_proximity=b,
                         no_review_action=no_review, max_training_z=z.max(axis=1))
    by_budget = {}
    for budget in config["budgets"]:
        k = max(1, round(budget * len(test)))
        arm_counts = {}
        for name, order in orders.items():
            chosen = empty.copy()
            chosen[order[:k]] = True
            action = np.where(chosen, auto, no_review)
            arm_counts[name] = case_counts(no_review, action, chosen, high, case_index, masks, len(cases))
            if budget == config["primary_budget"]:
                trace[f"{name}_score"] = scores[name]
                trace[f"{name}_selected"] = chosen
                trace[f"{name}_action"] = action
            if name == "full_orchestra":
                for variant, policy in (
                    ("full_with_expert", expert),
                    ("full_without_support_in_escalation", auto_no_support),
                ):
                    variant_action = np.where(chosen, policy, no_review)
                    arm_counts[variant] = case_counts(no_review, variant_action, chosen, high, case_index, masks, len(cases))
                    if budget == config["primary_budget"]:
                        trace[f"{variant}_action"] = variant_action
        arm_counts["no_review"] = case_counts(no_review, no_review, empty, high, case_index, masks, len(cases))
        random_counts = np.zeros_like(arm_counts["no_review"])
        repeats = []
        for repeat, order in enumerate(random_orders, 1):
            mask = empty.copy()
            mask[order[:k]] = True
            count = case_counts(no_review, np.where(mask, auto, no_review), mask, high, case_index, masks, len(cases))
            random_counts += count
            repeat_rates = ratios(count[0].sum(axis=0, keepdims=True))
            repeats.append({"repeat": repeat, **{name: rate[0] for name, rate in repeat_rates.items()}})
        arm_counts["random"] = random_counts / config["random_repetitions"]
        by_budget[budget] = (arm_counts, repeats)
    return by_budget, trace, list(masks)


def summarize(cases, blocks, scopes, config):
    rng = np.random.default_rng(705)
    weights = _bootstrap_weights(cases, config["bootstrap_repetitions"], rng).astype(float)
    names = list(blocks[0])
    # Keep one bootstrap draw paired across every arm, scope and budget.
    matrices = np.concatenate([np.stack([block[n] for n in names], axis=0) for block in blocks], axis=2)
    rows = []
    variants = [n for n in names if n.startswith("full_") and n != "full_orchestra"]
    for label in ["pooled", *config["seeds"]]:
        positions = np.flatnonzero(np.ones(len(cases), dtype=bool) if label == "pooled" else cases["seed"].eq(label))
        counts = matrices[:, :, positions, :]
        # A single multiplication reuses the same case bootstrap weights for each metric and arm.
        wide = counts.transpose(2, 0, 1, 3).reshape(len(positions), -1)
        sampled = weights if label == "pooled" else weights[:1]
        total = (sampled[:, positions] @ wide).reshape(len(sampled), len(names), len(scopes), len(COUNT_NAMES))
        for i, scope in enumerate(scopes):
            results = {name: ratios(total[:, j, i]) for j, name in enumerate(names)}
            comparisons = [(name, None) for name in names]
            comparisons.extend(("full_orchestra", comparator) for comparator in ["urgency_only", "random", *variants])
            comparisons.append(("full_with_expert", "full_orchestra"))
            for name, comparator in comparisons:
                for metric, values in results[name].items():
                    if comparator:
                        values = values - results[comparator][metric]
                    draws = values[1:][np.isfinite(values[1:])]
                    low, high = np.quantile(draws, [0.025, 0.975]) if len(draws) else (np.nan, np.nan)
                    rows.append({"seed": label, "scope": scope, "arm": name, "reference": comparator or "absolute",
                                 "metric": metric, "estimate": values[0], "ci95_low": low, "ci95_high": high,
                                 "valid_draws": len(draws),
                                 "observations": int(total[0, names.index(name), i, 0]),
                                 "reviews": total[0, names.index(name), i, COUNT_NAMES.index("selected")]})
    return pd.DataFrame(rows)


def plot_results(summary, output, budget):
    import matplotlib.pyplot as plt

    data = summary.query(
        "seed == 'pooled' and scope == 'all' and budget == @budget and arm == 'full_orchestra' "
        "and reference == 'urgency_only' and metric in ['net_per_100_reviews','introduced_per_100_reviews']"
    )
    fig, axes = plt.subplots(1, 2, figsize=(11, 5), layout="constrained", sharey=True)
    for ax, (metric, rows) in zip(axes, data.groupby("metric", sort=True)):
        labels = rows["shift_scenario"] + " / " + rows["mixture"].str.replace("_severity_mix", "")
        ax.axvline(0, color="0.5", linewidth=0.8)
        ax.hlines(labels, rows["ci95_low"], rows["ci95_high"], color="#146782")
        ax.scatter(rows["estimate"], labels, color="#146782")
        ax.set_title(metric.replace("_", " ").capitalize())
    fig.suptitle(f"Full ORCHESTRA minus urgency-only routing at a {budget:.0%} budget")
    fig.savefig(output, dpi=175)
    plt.close(fig)


def run(config, output):
    from xgboost import XGBRegressor, __version__ as xgb_version

    project = Path(__file__).resolve().parents[2]
    for frozen in ("src/results/phd_simulation", "results/crossed_routing_v1", "results/expert_review_v1",
                   "results/ood_recalibration_v1", "results/original_review_replay_v1"):
        if output.resolve().is_relative_to(project / frozen):
            raise ValueError("Use a new location outside frozen archives.")
    output.mkdir(parents=True, exist_ok=False)
    (output / "resolved_config.json").write_text(json.dumps(config, indent=2) + "\n")
    all_cases, all_base, trace_frames, random_rows = [], [], [], []
    runs = {}
    for seed in config["seeds"]:
        base, cases = build_cases(config, seed)
        predictor, _, _ = fit_xgb_with_calibration(
            base.query("split == 'train'"), base.query("split == 'calibration'"),
            seed=seed, folds=config["cv_folds"], xgb_estimators=config["xgb_estimators"],
        )
        if not all(isinstance(m, XGBRegressor) for m in [predictor.model, *predictor.ensemble_models]):
            raise RuntimeError("The V2 protocol requires XGBoost.")
        all_cases.append(cases)
        all_base.append(base)
        for mix in config["test_cases_per_distribution"]:
            test = base.loc[base["mixture"].eq(mix)].reset_index(drop=True)
            subset = cases.loc[cases["mixture"].eq(mix)].reset_index(drop=True)
            for scenario, offsets in config["measurement_shifts"].items():
                results, trace, scopes = evaluate_scores(apply_shift(test, offsets), subset, config, seed, predictor)
                trace_frames.append(trace.assign(mixture=mix, shift_scenario=scenario))
                for budget, (counts, repeats) in results.items():
                    case_list, blocks = runs.setdefault((mix, scenario, budget), ([], []))
                    case_list.append(subset)
                    blocks.append(counts)
                    random_rows.extend({"seed": seed, "mixture": mix, "shift_scenario": scenario, "budget": budget, **r}
                                       for r in repeats)
        print(f"Evaluated seed {seed}", flush=True)
    cases = pd.concat(all_cases, ignore_index=True)
    if not cases["case_id"].is_unique:
        raise ValueError("Overlapping cases in the split manifest.")
    cases.to_csv(output / "split_manifest.csv", index=False)
    base = pd.concat(all_base, ignore_index=True)
    compressed = {"method": "gzip", "mtime": 0}
    base.to_csv(output / "latent_and_nominal_observations.csv.gz", index=False, compression=compressed)
    base.groupby(["seed", "split", "mixture", "shift", "severity_band"], as_index=False).agg(
        observations=("record_id", "size"), cases=("case_id", "nunique"), high_risk=("high_risk", "sum"),
        realized_prevalence=("high_risk", "mean"), near_boundary=("near_boundary", "sum"),
        min_urgency=("maintenance_urgency_score", "min"), max_urgency=("maintenance_urgency_score", "max"),
    ).to_csv(output / "group_counts.csv", index=False)
    test = base.query("split == 'test'").assign(risk=lambda x: np.where(x["high_risk"], "high", "low"))
    test.groupby(["seed", "mixture", "shift", "risk"], as_index=False).agg(
        observations=("record_id", "size"), cases=("case_id", "nunique"), near_boundary=("near_boundary", "sum")
    ).to_csv(output / "four_group_counts.csv", index=False)
    test_traces = pd.concat(trace_frames, ignore_index=True)
    test_traces.to_csv(output / "test_primary_decisions.csv.gz", index=False, compression=compressed)
    test_traces.groupby(["seed", "mixture", "shift_scenario", "shift", "high_risk"], as_index=False).agg(
        observations=("record_id", "size"), cases=("case_id", "nunique"),
        mean_max_training_z=("max_training_z", "mean"), mean_support_score=("support_distance", "mean"),
    ).to_csv(output / "support_diagnostics.csv", index=False)
    pd.DataFrame(random_rows).to_csv(output / "random_repetitions.csv.gz", index=False, compression=compressed)
    summary = pd.concat([
        summarize(pd.concat(case_list, ignore_index=True), blocks, scopes, config).assign(
            mixture=mix, shift_scenario=scenario, budget=budget
        )
        for (mix, scenario, budget), (case_list, blocks) in runs.items()
    ], ignore_index=True)
    summary.to_csv(output / "routing_results.csv.gz", index=False, compression=compressed)
    primary = summary.loc[summary["budget"].eq(config["primary_budget"]) & summary["seed"].eq("pooled")]
    primary.to_csv(output / "primary_comparison.csv", index=False)
    plot_results(summary, output / "primary_comparison.png", config["primary_budget"])
    manifest = {
        "study_version": config["study_version"],
        "base_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip(),
        "python": platform.python_version(),
        "packages": {**{name: version(name) for name in ("numpy", "pandas", "scikit-learn", "matplotlib")},
                     "xgboost": xgb_version},
        "source_sha256": {str(p.relative_to(project)): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in sorted(Path(__file__).parent.glob("*.py"))},
        "outputs_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(output.iterdir())},
        "cases": len(cases), "test_cases": int(cases["split"].eq("test").sum()),
        "test_observations": len(test), "bootstrap_repetitions": config["bootstrap_repetitions"],
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = run(json.loads(args.config.read_text()), args.output_dir)
    print(json.dumps({key: manifest[key] for key in ("study_version", "test_cases", "test_observations")}))


if __name__ == "__main__":
    main()
