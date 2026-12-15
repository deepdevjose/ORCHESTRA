"""Reconstruct E4 and the manuscript controls from archived predictions only."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .review import HumanReviewRouter, _expert_observable_estimate, action_from_urgency

BUDGETS = (0.10, 0.15, 0.25, 0.35, 0.50)


def replay(archive, output):
    evaluation = archive / "data/evaluation_with_uncertainty.csv"
    sweep = archive / "tables/e4_review_threshold_sweep.csv"
    frame = pd.read_csv(evaluation)
    data = pd.read_csv(sweep)
    prediction = frame["predicted_urgency"].to_numpy()
    uncertainty = frame["uncertainty"].to_numpy()
    high = frame["maintenance_urgency_score"].ge(70).to_numpy()
    proxy = frame.apply(_expert_observable_estimate, axis=1).to_numpy()
    router = HumanReviewRouter()
    priority = router.priority_scores(frame, prediction, uncertainty)
    rows = []
    matched = []
    table_v = []
    random_at_25 = []

    def decisions(seed, budget, targeted):
        rng = np.random.default_rng(seed)
        k = max(1, round(budget * len(frame)))
        order = np.argsort(-priority, kind="stable") if targeted else rng.permutation(len(frame))
        selected = np.zeros(len(frame), dtype=bool)
        selected[order[:k]] = True
        adjusted = prediction.copy()
        estimates = np.clip(proxy[selected] + rng.normal(0, 5, k), 0, 100)
        adjusted[selected] = 0.45 * prediction[selected] + 0.55 * estimates
        binary = (adjusted >= 68) | (selected & (uncertainty >= 0.60))
        return selected, adjusted, binary

    for budget in BUDGETS:
        seed = 101 + int(budget * 1000)
        for mode in ("random_review", "uncertainty_triggered"):
            selected, adjusted, binary = decisions(seed, budget, mode == "uncertainty_triggered")
            archived = data.loc[data["budget"].eq(budget) & data["mode"].eq(mode)].iloc[0]
            recall = np.mean(binary[high])
            override = np.mean(np.abs(adjusted - prediction) >= 7.5)
            rows.append({"budget": budget, "seed": seed, "mode": mode, "recall": recall,
                         "matches_archived_recall": bool(np.isclose(recall, archived["high_risk_recall_after"])),
                         "matches_archived_override_rate": bool(np.isclose(override, archived["override_rate"]))})
            if budget == 0.25:
                auto = np.array([action_from_urgency(p, q, full_review=bool(s))
                                 for p, q, s in zip(prediction, uncertainty, selected)])
                expert = np.array([action_from_urgency(p, q, full_review=bool(s))
                                   for p, q, s in zip(adjusted, uncertainty, selected)])
                table_v.append({"mode": mode, "expert_recall": np.mean(expert[high] >= 3),
                                "automatic_recall": np.mean(auto[high] >= 3),
                                "binary_changes": int(np.count_nonzero((auto >= 3) != (expert >= 3))),
                                "exact_action_changes": int(np.count_nonzero(auto != expert))})
                matched.append(frame[["record_id", "case_id"]].assign(mode=mode, selected=selected,
                    prediction=prediction, uncertainty=uncertainty, adjusted=adjusted, high_risk=high,
                    automatic_action=auto, expert_action=expert))
                if mode == "uncertainty_triggered":
                    targeted_at_25 = binary
        recalls = []
        for random_seed in range(100000, 101000):
            _, _, binary = decisions(random_seed, budget, False)
            recalls.append(float(np.mean(binary[high])))
            if budget == 0.25:
                random_at_25.append(binary)
        rows.append({"budget": budget, "mode": "1000_random_allocations", "recall": np.mean(recalls),
                     "allocation_sd": np.std(recalls, ddof=1), "allocation_p025": np.quantile(recalls, 0.025),
                     "allocation_p975": np.quantile(recalls, 0.975)})
    paired = (targeted_at_25 - np.mean(random_at_25, axis=0)) * high
    grouped = frame[["case_id", "distribution"]].assign(n=high, difference=paired).groupby(
        ["distribution", "case_id"], sort=True
    )[["n", "difference"]].sum()
    rng = np.random.default_rng(20260926)
    draws = np.zeros((2000, 2))
    strata = [group.to_numpy() for _, group in grouped.groupby(level="distribution")]
    # Match the manuscript's case-stratified sampling, with a fixed ID-then-OOD draw order.
    for i in range(len(draws)):
        for stratum in strata:
            draws[i] += stratum[rng.integers(0, len(stratum), len(stratum))].sum(axis=0)
    valid = draws[:, 0] > 0
    ci = np.quantile(draws[valid, 1] / draws[valid, 0], [0.025, 0.975])
    output.mkdir(parents=True, exist_ok=False)
    pd.DataFrame(rows).to_csv(output / "original_allocation_replay.csv", index=False)
    pd.DataFrame(table_v).to_csv(output / "table_v_reconstruction.csv", index=False)
    pd.concat(matched, ignore_index=True).to_csv(output / "table_v_decisions.csv.gz", index=False,
                                                 compression={"method": "gzip", "mtime": 0})
    manifest = {
        "artifact_type": "independent reconstruction from frozen predictions; original artifacts unchanged",
        "input_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (evaluation, sweep)},
        "bootstrap_targeted_minus_mean_random": {"estimate": float(paired.sum() / high.sum()),
                                                 "ci95": ci.tolist(), "valid_draws": int(valid.sum())},
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("src/results/phd_simulation"))
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.output_dir.resolve().is_relative_to(args.archive.resolve()):
        parser.error("Use a fresh output directory outside the original archive.")
    print(json.dumps(replay(args.archive, args.output_dir)))


if __name__ == "__main__":
    main()
