"""Matched, case-paired maintenance-policy comparison for issue #9."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd

from .config import SimulationConfig
from .environment import SHAPING_TERMS, LaserWeldingSchedulingEnv, reward_terms
from .policies import (
    alert_only_policy,
    corrective_policy,
    full_orchestra_policy,
    periodic_policy_factory,
    predicted_urgency_policy,
    rule_based_policy,
)
from .prediction import fit_xgb_with_calibration
from .runner import _enrich_for_evaluation
from .simulator import SimulatorOptions, generate_laser_dataset, reserve_scheduler_cases

PROJECT = Path(__file__).resolve().parents[2]
DEFAULT_PROTOCOL = Path(__file__).with_name("maintenance_policy_v1.json")
NOT_A_REVIEW_CONSUMER = {"fixed_periodic", "observable_corrective", "alert_only", "rule_based", "predicted_urgency_only", "oracle_corrective"}
METRICS = (
    "mean_residual_risk", "peak_residual_risk", "failure_proxy", "failure_legacy", "downtime", "cost",
    "maintenance_actions", "major_actions", "inspections", "resource_blocked", "reviewed",
    "reward_shaped", "reward_unshaped",
)


def observable_only(data: pd.DataFrame) -> pd.DataFrame:
    """Hide the latent hazard that the environment would otherwise put in the PPO observation."""
    return data.assign(failure_hazard=0.0)


def run_case(env: LaserWeldingSchedulingEnv, case_id: str, act) -> list[dict[str, object]]:
    """Replay one case; ``act`` receives the environment and returns an action."""
    env.reset(case_id=case_id)
    steps, done = [], False
    while not done:
        reviewed = bool(env.current_row().get("human_review_triggered", False))
        _, reward, done, info = env.step(int(act(env)))
        terms = reward_terms(
            risk_after=info["risk_after_action"], downtime=info["downtime"], cost=info["cost"],
            unnecessary=info["unnecessary"], uncertainty=info["uncertainty"], failure=info["failure"],
            decision=info["orchestra_urgency"], action=info["action"], weights=env.reward_weights | {"shaping": 1.0},
        )
        unshaped = sum(value for name, value in terms.items() if name not in SHAPING_TERMS)
        steps.append({
            "case_id": case_id, "cycle": info["cycle"], "action": info["action"],
            "risk_after_action": info["risk_after_action"], "failure_proxy": info["failure"],
            "failure_legacy": bool(info["failure"] and info["action"] in (0, 1)),
            "downtime": info["downtime"], "cost": info["cost"], "resource_blocked": info["resource_blocked"],
            "reviewed": reviewed, "reward_unshaped": unshaped,
            "reward_shaped": unshaped + sum(terms[name] for name in SHAPING_TERMS),
            **{f"term_{name}": value for name, value in terms.items()},
        })
    return steps


def episode_metrics(steps: pd.DataFrame) -> pd.DataFrame:
    """Aggregate step traces to one row per split, policy, seed and case."""
    frame = steps.assign(
        maintenance_actions=steps["action"] >= 2,
        major_actions=steps["action"] >= 3,
        inspections=steps["action"] == 1,
    )
    terms = [column for column in frame if column.startswith("term_")]
    totals = {name: (name, "sum") for name in METRICS[2:] + tuple(terms)}
    return frame.groupby(["split", "policy", "seed", "case_id"], as_index=False).agg(
        mean_residual_risk=("risk_after_action", "mean"),
        peak_residual_risk=("risk_after_action", "max"),
        steps=("cycle", "size"),
        **totals,
    )


def case_weights(seeds: np.ndarray, repetitions: int, rng: np.random.Generator) -> np.ndarray:
    """Bootstrap multiplicities over cases, resampled within each seed."""
    weights = np.zeros((repetitions, len(seeds)))
    for seed in np.unique(seeds):
        positions = np.flatnonzero(seeds == seed)
        weights[:, positions] = rng.multinomial(len(positions), np.full(len(positions), 1 / len(positions)), size=repetitions)
    return weights


def summarize(episodes: pd.DataFrame, protocol: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return per-policy means and reference-minus-comparator paired differences with 95% intervals."""
    reference = protocol["reference_policy"]
    means, differences = [], []
    for split, subset in episodes.groupby("split"):
        tables = {metric: subset.pivot(index=["seed", "case_id"], columns="policy", values=metric) for metric in METRICS}
        index = tables[METRICS[0]].index
        weights = case_weights(
            index.get_level_values("seed").to_numpy(), protocol["bootstrap_repetitions"],
            np.random.default_rng(protocol["bootstrap_seed"]),
        )

        def interval(values: np.ndarray) -> dict[str, float]:
            draws = weights @ values / len(values)
            low, high = np.quantile(draws, [0.025, 0.975])
            return {"estimate": values.mean(), "ci95_low": low, "ci95_high": high, "cases": len(values)}

        for metric, table in tables.items():
            if table.isna().any().any():
                raise ValueError(f"Unmatched cases between policies for {metric} in {split}.")
            for policy in table:
                means.append({"split": split, "policy": policy, "metric": metric, **interval(table[policy].to_numpy(float))})
            pairs = [(reference, policy) for policy in table if policy != reference]
            pairs.append(("ppo_unshaped", "ppo_shaped"))
            for treatment, control in pairs:
                delta = table[treatment].to_numpy(float) - table[control].to_numpy(float)
                differences.append({"split": split, "treatment": treatment, "control": control, "metric": metric, **interval(delta)})
    return pd.DataFrame(means), pd.DataFrame(differences)


def reward_ablation(means: pd.DataFrame) -> pd.DataFrame:
    """Rank policies under shaped and unshaped scoring of the same trajectories."""
    table = means.query("metric in ('reward_shaped', 'reward_unshaped')").pivot(
        index=["split", "policy"], columns="metric", values="estimate"
    ).reset_index()
    for name in ("shaped", "unshaped"):
        table[f"rank_{name}"] = table.groupby("split")[f"reward_{name}"].rank(ascending=False, method="min").astype(int)
    return table


def plot_tradeoff(means: pd.DataFrame, output: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    splits = sorted(means["split"].unique())
    outcomes = ("mean_residual_risk", "failure_proxy")
    figure, axes = plt.subplots(len(splits), len(outcomes) * 2, figsize=(18, 4.2 * len(splits)), squeeze=False, layout="constrained")
    for row, split in enumerate(splits):
        wide = means[means["split"] == split].set_index(["policy", "metric"])
        policies = wide.index.get_level_values("policy").unique()
        for column, (burden, outcome) in enumerate((b, o) for o in outcomes for b in ("downtime", "cost")):
            axis = axes[row, column]
            for number, policy in enumerate(policies):
                x, y = wide.loc[(policy, burden)], wide.loc[(policy, outcome)]
                axis.errorbar(
                    x["estimate"], y["estimate"], fmt="os^Dv<>PX*h"[number % 11], label=policy,
                    xerr=[[x["estimate"] - x["ci95_low"]], [x["ci95_high"] - x["estimate"]]],
                    yerr=[[y["estimate"] - y["ci95_low"]], [y["ci95_high"] - y["estimate"]]],
                )
            axis.set(title=f"{split}: {outcome} vs {burden}", xlabel=f"{burden} (simulator units / episode)", ylabel=outcome)
    figure.legend(*axes[0, 0].get_legend_handles_labels(), loc="outside lower center", ncols=5)
    figure.savefig(output, dpi=160)
    plt.close(figure)


def seed_steps(seed: int, config: SimulationConfig, protocol: dict, models: Path) -> pd.DataFrame:
    """Fit the predictor and PPO on training cases, then replay every policy on the same held-out cases."""
    from stable_baselines3 import PPO

    from .ppo import train_ppo

    data = generate_laser_dataset(
        n_cases=config.n_cases, episode_length=config.episode_length, seed=seed, ood_fraction=config.ood_fraction,
        options=SimulatorOptions(
            sensor_noise=config.sensor_noise, missing_modality_rate=config.missing_modality_rate,
            concept_drift=config.concept_drift, resource_availability_floor=config.resource_availability_floor,
            maintenance_delay=config.maintenance_delay,
        ),
        train_fraction=config.train_case_fraction, calibration_fraction=config.calibration_case_fraction,
    )
    if not set(protocol["splits"]) <= {"test", "ood"}:
        raise ValueError("Only held-out evaluation splits are allowed")
    data = reserve_scheduler_cases(data)
    predictor, _, _ = fit_xgb_with_calibration(
        data[data["split"] == "train"], data[data["split"] == "calibration"],
        seed=seed, folds=config.cv_folds, xgb_estimators=config.xgb_estimators,
    )
    enriched = {
        split: _enrich_for_evaluation(data[data["split"] == split], predictor, config.review_budget)
        for split in ["ppo_fit", *protocol["splits"]]
    }

    def ppo_actor(model):
        return lambda env: model.predict(env.state(), deterministic=True)[0]

    learned = {}
    for name, shaping in (("ppo_shaped", 1.0), ("ppo_unshaped", 0.0)):
        model, _ = train_ppo(
            observable_only(enriched["ppo_fit"]), reward_weights=config.reward_weights | {"shaping": shaping},
            episode_length=config.episode_length, seed=seed, total_timesteps=config.ppo_timesteps,
            model_path=models / f"{name}_seed_{seed}.zip",
        )
        learned[name] = ppo_actor(model)
    archived = None
    if protocol["archived_ppo_dir"]:
        archived = ppo_actor(PPO.load(PROJECT / protocol["archived_ppo_dir"] / f"ppo_scheduler_seed_{seed}.zip", device="cpu"))

    threshold = protocol["observable_corrective_threshold"]
    row_policies = {
        "observable_corrective": lambda row: 4 if float(row["predicted_urgency"]) >= threshold else 0,
        "alert_only": alert_only_policy,
        "rule_based": rule_based_policy,
        "predicted_urgency_only": predicted_urgency_policy,
        "full_orchestra": full_orchestra_policy,
        "oracle_corrective": corrective_policy,
    }
    steps = []
    for split in protocol["splits"]:
        visible, masked = (
            LaserWeldingSchedulingEnv(frame, config.reward_weights, config.episode_length, seed, config.maintenance_delay)
            for frame in (enriched[split], observable_only(enriched[split]))
        )
        for case_id in visible.case_ids:
            periodic = periodic_policy_factory(protocol["periodic_interval"])
            actors = {name: (visible, lambda env, rule=rule: rule(env.current_row())) for name, rule in row_policies.items()}
            actors["fixed_periodic"] = (visible, lambda env: periodic(env.current_row()))
            actors.update({name: (masked, actor) for name, actor in learned.items()})
            if archived:
                actors["ppo_archived"] = (visible, archived)
            for name, (env, actor) in actors.items():
                for step in run_case(env, case_id, actor):
                    step["reviewed"] &= name not in NOT_A_REVIEW_CONSUMER and not name.startswith("ppo_")
                    steps.append({"split": split, "policy": name, "seed": seed, **step})
    return pd.DataFrame(steps)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=PROJECT, text=True).strip()


def run(output: Path, protocol: dict) -> dict:
    """Execute an agreed protocol from a clean source tree into a new directory."""
    agreement = protocol["agreement"]
    if agreement["status"] != "agreed" or not agreement["agreed_by"] or not agreement["date"]:
        raise ValueError("Issue #9 requires an agreed protocol (status, agreed_by, date) before experimental runs.")
    if output.resolve().is_relative_to(PROJECT / "src/results"):
        raise ValueError("Write outside the frozen archives.")
    dirty = _git("status", "--porcelain", "--", "src/phd_simulation", "src/src")
    if dirty:
        raise ValueError(f"Commit source and protocol before running:\n{dirty}")
    commit = _git("rev-parse", "HEAD")
    config = SimulationConfig.from_dict(SimulationConfig().to_dict() | protocol["simulation_overrides"])
    output.mkdir(parents=True, exist_ok=False)
    steps = pd.concat([seed_steps(seed, config, protocol, output / "models") for seed in config.seeds], ignore_index=True)
    episodes = episode_metrics(steps)
    means, differences = summarize(episodes, protocol)
    components = episodes.groupby(["split", "policy"])[[c for c in episodes if c.startswith("term_")]].mean()

    steps.to_csv(output / "step_traces.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    episodes.to_csv(output / "episode_metrics.csv", index=False)
    means.to_csv(output / "policy_comparison.csv", index=False)
    differences.to_csv(output / "paired_differences.csv", index=False)
    reward_ablation(means).to_csv(output / "reward_shaping_ablation.csv", index=False)
    components.to_csv(output / "reward_components.csv")
    plot_tradeoff(means, output / "tradeoff.png")

    sources = [*sorted(Path(__file__).parent.glob("*.py")), PROJECT / "src/src/orchestra_laser/failure_criterion.py"]
    manifest = {
        "scheduler_fit": "Sorted calibration cases at zero-based odd indices, excluded from predictor calibration",
        "study_version": protocol["study_version"], "protocol": protocol, "source_commit": commit,
        "source_clean": True, "resolved_config": config.to_dict(),
        "python": platform.python_version(),
        "packages": {name: version(name) for name in ("numpy", "pandas", "scikit-learn", "xgboost", "stable-baselines3", "torch", "gymnasium", "matplotlib")},
        "source_sha256": {str(path.relative_to(PROJECT)): _sha256(path) for path in sources},
        "outputs_sha256": {str(path.relative_to(output)): _sha256(path) for path in sorted(output.rglob("*")) if path.is_file()},
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = run(args.output_dir, json.loads(args.protocol.read_text()))
    print(json.dumps({"source_commit": manifest["source_commit"], "output_dir": str(args.output_dir)}))


if __name__ == "__main__":
    main()
