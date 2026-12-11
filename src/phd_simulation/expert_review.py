"""Paired evaluation of simulated expert adjustment on frozen crossed-routing cases."""

import argparse
from importlib.metadata import version
from pathlib import Path
import hashlib
import json
import platform
import subprocess

import numpy as np
import pandas as pd

from .crossed_design import GROUPS
from .crossed_routing import _bootstrap_weights
from .environment import LaserWeldingSchedulingEnv
from .review import _expert_observable_estimate, action_from_urgency

DEFAULT_CONFIG = Path(__file__).with_name("expert_review_v1.json")
OVERRIDE_THRESHOLD = 7.5
OPERATIONAL = ("downtime", "cost", "risk_after_action", "unnecessary", "resource_blocked", "failure")
COUNTS = (
    "rows", "high", "low", "actions_3_or_4", "true_positive", "true_negative", "low_reviewed",
    "reviewed", "overrides", "action_changes", "beneficial", "harmful", "neutral_change", "unchanged",
    *OPERATIONAL,
)
OUTCOMES = {
    "action_recall": ("true_positive", "high"),
    "action_precision": ("true_positive", "actions_3_or_4"),
    "false_positive_review_rate": ("low_reviewed", "low"),
    "review_rate": ("reviewed", "rows"),
    "override_rate_among_reviewed": ("overrides", "reviewed"),
    **{name: (name, "rows") for name in (
        "action_changes", "beneficial", "harmful", "neutral_change", "unchanged", *OPERATIONAL
    )},
    "specificity": ("true_negative", "low"),
}


def load_inputs(path, config):
    """Verify the frozen inputs and reconstruct the exact eligible test cohort."""
    manifest = json.loads((path / "manifest.json").read_text())
    expected = config["dataset_version"]
    if manifest["dataset_version"] != expected or not manifest["support_checks_passed"]:
        raise ValueError("Expected the validated crossed routing archive.")
    files = [f"{expected}.csv", "test_scores.csv", "split_manifest.csv", "resolved_config.json"]
    hashes = {name: hashlib.sha256((path / name).read_bytes()).hexdigest() for name in files}
    if any(manifest["outputs_sha256"][name] != digest for name, digest in hashes.items()):
        raise ValueError("Frozen input hashes differ from the crossed routing manifest.")
    settings = json.loads((path / "resolved_config.json").read_text())
    if settings["review_budget"] != config["review_budget"] or settings["high_risk_threshold"] != 70:
        raise ValueError("Input review budget or reference threshold differs from this protocol.")
    data = pd.read_csv(path / files[0])
    scores = pd.read_csv(path / files[1])
    allocation = pd.read_csv(path / files[2])
    if not allocation["case_id"].is_unique:
        raise ValueError("The frozen allocation contains overlapping cases.")
    cases = allocation.query("split == 'test'").sort_values(["seed", "case_id"]).reset_index(drop=True)
    keys = ["record_id", "case_id", "seed", "group"]
    test = data.query("split == 'test'").merge(
        scores[keys + ["predicted_urgency", "uncertainty", "full_orchestra_selected", "full_orchestra_action"]],
        on=keys, how="outer", indicator=True, validate="one_to_one",
    )
    cycles = settings["cycles_per_case"]
    if not test["_merge"].eq("both").all() or not test["full_orchestra_selected"].isin([False, True]).all():
        raise ValueError("Frozen scores do not match the test observations.")
    identifiers = test[["case_id", "seed", "group"]].drop_duplicates()
    if set(map(tuple, identifiers.to_numpy())) != set(map(tuple, cases[["case_id", "seed", "group"]].to_numpy())):
        raise ValueError("Frozen rows do not match the test allocation.")
    if not test.groupby("case_id")["cycle"].agg(
        lambda values: sorted(values) == list(range(cycles))
    ).all():
        raise ValueError("Unexpected test trajectory horizon or duplicate cycles.")
    if not test["high_risk"].eq(test["maintenance_urgency_score"].ge(70)).all():
        raise ValueError("Frozen high-risk labels do not match the reference threshold.")
    by_seed = test.groupby("seed")["full_orchestra_selected"]
    if not by_seed.sum().eq((by_seed.size() * config["review_budget"]).round()).all():
        raise ValueError("Frozen selection does not match the requested budget.")
    train = data.query("split == 'train' and shift == 'id'")
    if train.empty or set(train["case_id"]) & set(cases["case_id"]):
        raise ValueError("Missing training observations or overlapping train and test cases.")
    return test.drop(columns="_merge").sort_values(["case_id", "cycle"]).reset_index(drop=True), cases, train, cycles, hashes


def expert_scores(train, test):
    """Fit the secondary proxy calibration on ID training observations only."""
    train_proxy = train.apply(_expert_observable_estimate, axis=1).to_numpy()
    coefficients = np.linalg.lstsq(
        np.column_stack([np.ones(len(train)), train_proxy]), train["maintenance_urgency_score"], rcond=None
    )[0]
    raw = test.apply(_expert_observable_estimate, axis=1).to_numpy()
    return {
        "legacy": raw,
        "calibrated": np.clip(coefficients[0] + coefficients[1] * raw, 0, 100),
    }, {"intercept": float(coefficients[0]), "slope": float(coefficients[1])}


def scenario_inputs(test, config):
    prediction = test["predicted_urgency"].to_numpy()
    uncertainty = test["uncertainty"].to_numpy()
    stress = config["threshold_stress"]
    prediction_noise = np.zeros(len(test))
    expert_noise = np.zeros(len(test))
    for seed, positions in test.groupby("seed").indices.items():
        prediction_noise[positions] = np.random.default_rng(np.random.SeedSequence([seed, 801])).standard_normal(len(positions))
        expert_noise[positions] = np.random.default_rng(np.random.SeedSequence([seed, 802])).standard_normal(len(positions))
    compressed = stress["urgency_center"] + stress["prediction_scale"] * (prediction - stress["urgency_center"])
    perturbed = np.clip(compressed + stress["prediction_noise_sd"] * prediction_noise, 0, 100)
    return {
        "native": (prediction, uncertainty),
        "threshold_stress": (perturbed, np.minimum(uncertainty, stress["uncertainty_cap"])),
    }, expert_noise


def action_codes(urgency, uncertainty, selected):
    return np.array([
        action_from_urgency(v, q, full_review=bool(reviewed))
        for v, q, reviewed in zip(urgency, uncertainty, selected)
    ])


def decision_outcomes(actions, reference, high):
    """Separate threshold correctness from exact action transitions."""
    positive = actions >= 3
    correct = positive == high
    reference_correct = (reference >= 3) == high
    changed = actions != reference
    return {
        "beneficial": correct & ~reference_correct,
        "harmful": ~correct & reference_correct,
        "neutral_change": changed & (correct == reference_correct),
        "unchanged": ~changed,
    }


def replay_operations(test, actions, prediction, uncertainty, adjusted, cycles, reward_weights):
    """Start each arm at the same state and use the existing simulator transitions."""
    frame = test.assign(
        predicted_urgency=prediction, uncertainty=uncertainty, orchestra_urgency=adjusted, action=actions,
    )
    env = LaserWeldingSchedulingEnv(frame, reward_weights, episode_length=cycles)
    operations = {name: np.empty(len(frame), dtype=float) for name in OPERATIONAL}
    for positions in frame.groupby("case_id", sort=False).indices.values():
        env.reset(case_id=frame["case_id"].iat[positions[0]])
        for position in positions:
            _, _, _, result = env.step(int(actions[position]))
            for name in operations:
                operations[name][position] = result[name]
    return operations


def collect_arm(test, cases, prediction, uncertainty, urgency, reviewed, reference, cycles, config):
    action = action_codes(urgency, uncertainty, reviewed)
    high = test["high_risk"].to_numpy(dtype=bool)
    positive = action >= 3
    override = np.abs(urgency - prediction) >= OVERRIDE_THRESHOLD
    transitions = decision_outcomes(action, reference, high)
    operations = replay_operations(test, action, prediction, uncertainty, urgency, cycles, config["reward_weights"])
    metrics = {
        "rows": np.ones(len(test)), "high": high, "low": ~high,
        "actions_3_or_4": positive, "true_positive": high & positive, "true_negative": ~high & ~positive,
        "low_reviewed": ~high & reviewed, "reviewed": reviewed, "overrides": override,
        "action_changes": action != reference, **transitions, **operations,
    }
    index = pd.Index(cases["case_id"]).get_indexer(test["case_id"])
    case_counts = np.column_stack([
        np.bincount(index, weights=metrics[name], minlength=len(cases)) for name in COUNTS
    ])
    trace = test[["record_id", "case_id", "seed", "group", "high_risk"]].assign(
        prediction=prediction, uncertainty=uncertainty, final_urgency=urgency,
        reviewed=reviewed, override=override, exact_action_changed=action != reference,
        automatic_action=reference, action=action,
        **transitions, **operations,
    )
    return case_counts, trace


def measure(counts):
    def rate(numerator, denominator):
        top, bottom = counts[:, COUNTS.index(numerator)], counts[:, COUNTS.index(denominator)]
        return np.divide(top, bottom, out=np.full_like(top, np.nan, dtype=float), where=bottom > 0)

    rates = {name: rate(*columns) for name, columns in OUTCOMES.items()}
    rates["balanced_accuracy"] = 0.5 * (rates["action_recall"] + rates["specificity"])
    return rates


def summarize(cases, matrices, repetitions):
    weights = _bootstrap_weights(cases, repetitions, np.random.default_rng(803))
    scopes = {"all": np.ones(len(cases), dtype=bool)}
    scopes.update({shift: cases["shift"].eq(shift).to_numpy() for shift in ("id", "ood")})
    scopes.update({group: cases["group"].eq(group).to_numpy() for group in GROUPS})
    rows = []
    for context, arms in matrices.items():
        for seed in ["pooled", *sorted(cases["seed"].unique())]:
            seed_mask = np.ones(len(cases), dtype=bool) if seed == "pooled" else cases["seed"].eq(seed).to_numpy()
            for scope, mask in scopes.items():
                positions = np.flatnonzero(seed_mask & mask)
                sampled = weights[:, positions].astype(float)
                totals = {arm: sampled @ counts[positions] for arm, counts in arms.items()}
                rates = {arm: measure(counts) for arm, counts in totals.items()}
                for arm, metrics in rates.items():
                    for metric, values in metrics.items():
                        delta = values - rates["automatic"][metric]
                        for contrast, estimates in (("absolute", values), ("minus_automatic", delta)):
                            draws = estimates[1:]
                            valid = draws[np.isfinite(draws)]
                            low, high = np.quantile(valid, [0.025, 0.975]) if len(valid) else (np.nan, np.nan)
                            numerator, denominator = OUTCOMES.get(metric, (None, None))
                            rows.append({
                                "context": context, "arm": arm, "scope": scope, "seed": seed, "metric": metric,
                                "contrast": contrast, "estimate": estimates[0], "ci95_low": low, "ci95_high": high,
                                "valid_draws": len(valid),
                                "numerator": totals[arm][0, COUNTS.index(numerator)] if numerator and contrast == "absolute" else np.nan,
                                "denominator": totals[arm][0, COUNTS.index(denominator)] if denominator and contrast == "absolute" else np.nan,
                            })
    return pd.DataFrame(rows)


def plot_results(summary, path):
    import matplotlib.pyplot as plt

    plot = summary.query("seed == 'pooled' and scope == 'all' and contrast == 'minus_automatic'")
    plot = plot.loc[plot["arm"].str.startswith(("legacy_", "calibrated_"))]
    fig, axes = plt.subplots(2, 2, figsize=(11, 7), layout="constrained", sharey=True)
    for ax, metric in zip(axes.flat, ("balanced_accuracy", "action_precision", "cost", "downtime")):
        for offset, (context, group) in zip((-0.13, 0.13), plot.loc[plot["metric"].eq(metric)].groupby("context")):
            y = np.arange(len(group)) + offset
            ax.hlines(y, group["ci95_low"], group["ci95_high"], alpha=0.7)
            ax.scatter(group["estimate"], y, label=context.replace("_", " "))
            ax.set_yticks(np.arange(len(group)), group["arm"])
        ax.axvline(0, color="0.45", linewidth=0.8)
        ax.set_title(metric.replace("_", " ").capitalize())
        ax.set_xlabel("Difference from matched automatic escalation")
    axes[0, 0].legend()
    fig.savefig(path, dpi=180)
    plt.close(fig)


def run(input_dir, output, config):
    if config["review_budget"] != 0.25 or config["bootstrap_repetitions"] < 1:
        raise ValueError("Use the fixed 25% budget and a positive bootstrap count.")
    noise_levels = config["expert_noise_sd"]
    if 5 not in noise_levels or len(set(noise_levels)) != len(noise_levels) or any(sd < 0 for sd in noise_levels):
        raise ValueError("Include the primary 5-point scale and use distinct nonnegative noise levels.")
    project = Path(__file__).resolve().parents[2]
    if any(output.resolve().is_relative_to(parent) for parent in (
        input_dir.resolve(), project / "src/results/phd_simulation", project / "results/crossed_routing_v1",
    )):
        raise ValueError("Write to a fresh directory outside the frozen archives.")
    test, cases, train, cycles, hashes = load_inputs(input_dir, config)
    output.mkdir(parents=True, exist_ok=False)
    (output / "resolved_config.json").write_text(json.dumps(config, indent=2) + "\n")
    test.loc[test["full_orchestra_selected"], ["record_id", "case_id", "cycle", "seed", "group"]].to_csv(
        output / "selected_observations.csv", index=False
    )
    proxies, coefficients = expert_scores(train, test)
    contexts, expert_noise = scenario_inputs(test, config)
    reviewed = test["full_orchestra_selected"].to_numpy(dtype=bool)
    empty_selection = np.zeros(len(test), dtype=bool)
    matrices = {}
    traces = []
    for context, (prediction, uncertainty) in contexts.items():
        reference = action_codes(prediction, uncertainty, reviewed)
        if context == "native" and not np.array_equal(reference, test["full_orchestra_action"]):
            raise ValueError("Native control did not reproduce the frozen automatic actions.")
        arms = {"no_review": (prediction, empty_selection), "automatic": (prediction, reviewed)}
        for proxy, score in proxies.items():
            for sd in noise_levels:
                estimate = np.clip(score + sd * expert_noise, 0, 100)
                urgency = np.where(reviewed, 0.45 * prediction + 0.55 * estimate, prediction)
                arms[f"{proxy}_sd{sd:g}"] = (urgency, reviewed)
        matrices[context] = {}
        for arm, (urgency, selection) in arms.items():
            counts, trace = collect_arm(test, cases, prediction, uncertainty, urgency, selection, reference, cycles, config)
            matrices[context][arm] = counts
            traces.append(trace.assign(context=context, arm=arm))
    pd.concat(traces, ignore_index=True).to_csv(
        output / "paired_decisions.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
    )
    summary = summarize(cases, matrices, config["bootstrap_repetitions"])
    summary.to_csv(output / "paired_summary.csv", index=False)
    primary = summary.query(
        "context == 'native' and arm == 'legacy_sd5' and scope == 'all' and seed == 'pooled' "
        "and metric == 'balanced_accuracy' and contrast == 'minus_automatic'"
    ).iloc[0]
    plot_results(summary, output / "incremental_effects.png")
    manifest = {
        "study_version": config["study_version"], "input_dataset_version": config["dataset_version"],
        "test_rows": len(test), "test_cases": len(cases), "seeds": sorted(map(int, cases["seed"].unique())),
        "training_calibration": coefficients, "input_sha256": hashes,
        "primary_contrast": {
            "balanced_accuracy_gain": primary["estimate"], "ci95_low": primary["ci95_low"],
            "ci95_high": primary["ci95_high"],
            "meaningful_gain": bool(primary["estimate"] >= config["primary_balanced_accuracy_min_gain"] and primary["ci95_low"] > 0),
        },
        "python": platform.python_version(),
        "packages": {name: version(name) for name in ("numpy", "pandas", "matplotlib")},
        "base_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip(),
        "source_sha256": {
            str(source.relative_to(project)): hashlib.sha256(source.read_bytes()).hexdigest()
            for source in sorted(Path(__file__).parent.glob("*.py"))
        },
        "outputs_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(output.iterdir()) if path.is_file()
        },
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("results/crossed_routing_v1"))
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = run(args.input_dir, args.output_dir, json.loads(args.config.read_text()))
    print(json.dumps(manifest["primary_contrast"]))


if __name__ == "__main__":
    main()
