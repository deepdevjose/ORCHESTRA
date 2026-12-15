"""Generate the four notebook figures from the paired pilot and frozen inputs."""

from pathlib import Path
import argparse

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .compare import HERE, MONITOR_COLUMNS

COLORS = {"v2": "#275887", "fbm": "#a6421b"}
LABELS = {"v2": "V2 simulator", "fbm": "V2 + Perlin/fBm"}
FEATURE_LABELS = ["Power", "Temperature", "Load", "Focal error", "Visual defects", "Urgency"]


def series(run, output):
    data = pd.read_csv(run / "illustrative_trajectory.csv")
    case = data["case_id"].iloc[0]
    fig, axes = plt.subplots(2, 2, figsize=(10, 6.1), layout="constrained", sharex=True)
    for ax, feature, unit in zip(axes.flat,
        ("laser_power_w", "melt_pool_temp_c", "focal_position_error_mm", "maintenance_urgency_score"),
        ("Measured laser power (W)", "Melt-pool temperature (°C)", "Focal position error (mm)", "Reference urgency"),
    ):
        for name in ("v2", "fbm"):
            frame = data.loc[data["version"].eq(name)].sort_values("cycle")
            ax.plot(frame["cycle"], frame[feature], label=LABELS[name], color=COLORS[name],
                    linestyle="-" if name == "v2" else "--", linewidth=1.55)
        ax.set_ylabel(unit)
        ax.grid(alpha=0.2)
    axes[1, 1].axhspan(65, 75, color="#c1ced7", alpha=0.4, zorder=0)
    axes[1, 1].axhline(70, color="0.4", linewidth=1, linestyle=":")
    axes[0, 0].legend(frameon=False, loc="best")
    for ax in axes[1]:
        ax.set_xlabel("Cycle")
        ax.set_xticks(range(0, 20, 4))
    fig.suptitle(f"Matched ID trajectory · {case} · near the risk threshold")
    fig.savefig(output / "trajectory.png", dpi=155)
    plt.close(fig)


def structure(run, output):
    correlations = pd.read_csv(run / "within_case_correlations.csv")
    temporal = pd.read_csv(run / "trajectory_metrics.csv.gz")
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.2), layout="constrained",
                             gridspec_kw={"width_ratios": [1, 1, 1.15]})
    for i, name in enumerate(("v2", "fbm")):
        ax = axes[i]
        fields = list(MONITOR_COLUMNS)
        matrix = correlations.loc[correlations["version"].eq(name)].set_index("feature").loc[fields, fields]
        plot = ax.imshow(matrix, vmin=-1, vmax=1, cmap="RdBu_r")
        ax.set(xticks=range(len(fields)), yticks=range(len(fields)), xticklabels=FEATURE_LABELS,
               yticklabels=FEATURE_LABELS if i == 0 else [], title=LABELS[name])
        ax.tick_params(axis="x", labelrotation=52)
        for (y, x), value in np.ndenumerate(matrix.to_numpy()):
            ax.text(x, y, f"{value:.2f}", ha="center", va="center",
                    fontsize=8, color="white" if abs(value) > 0.58 else "#192932")
    fig.colorbar(plot, ax=axes[:2], label="Correlation", shrink=0.7)
    ax = axes[2]
    variables = ["laser_power_w", "melt_pool_temp_c", "maintenance_urgency_score"]
    labels = ["Power", "Temperature", "Urgency"]
    positions = np.arange(len(variables))
    for offset, name, marker in ((-0.16, "v2", "o"), (0.16, "fbm", "s")):
        sub = temporal.loc[temporal["version"].eq(name)]
        q = sub.groupby("variable")["lag1_correlation"].quantile([0.25, 0.5, 0.75]).unstack().loc[variables]
        ax.hlines(positions + offset, q[0.25], q[0.75], color=COLORS[name], linewidth=1.7)
        ax.scatter(q[0.5], positions + offset, color=COLORS[name], marker=marker, label=LABELS[name], zorder=3)
    ax.axvline(0, color="0.65", linewidth=0.8)
    ax.set(yticks=positions, yticklabels=labels, ylim=(2.5, -0.5), xlim=(-0.55, 1),
           xlabel="Lag-1 autocorrelation", title="Median and interquartile range")
    ax.legend(frameon=False, fontsize=8)
    ax.grid(axis="x", alpha=0.2)
    fig.suptitle("Within-case correlations and temporal persistence")
    fig.savefig(output / "structure.png", dpi=155)
    plt.close(fig)


def risk(run, output):
    counts = pd.read_csv(run / "risk_counts.csv")
    summary = counts.groupby(["version", "mixture"])[["observations", "high_risk", "near_boundary"]].sum()
    levels = ["low_severity_mix", "balanced_severity_mix", "high_severity_mix"]
    positions = np.arange(3)
    fig, axes = plt.subplots(1, 3, figsize=(12.3, 4.3), layout="constrained",
                             gridspec_kw={"width_ratios": [1.3, 1, 1]})
    hist = pd.read_csv(run / "urgency_histogram.csv")
    ax = axes[0]
    ax.axvspan(65, 75, color="#c1ced7", alpha=0.4)
    ax.axvline(70, color="0.4", linestyle=":", linewidth=1)
    for name in ("v2", "fbm"):
        sub = hist.loc[hist["version"].eq(name)].sort_values("lower")
        edges = np.r_[sub["lower"].to_numpy(), sub["upper"].iloc[-1]]
        ax.stairs(100 * sub["count"] / sub["count"].sum(), edges, color=COLORS[name], label=LABELS[name],
                  linestyle="-" if name == "v2" else "--", linewidth=1.5)
    ax.set(xlim=(0, 100), xlabel="Reference urgency", ylabel="Observations per bin (%)",
           title="Urgency distribution")
    ax.legend(frameon=False, fontsize=8)
    ax.grid(axis="y", alpha=0.2)
    for ax, metric, title in zip(axes[1:], ("high_risk", "near_boundary"), ("High risk (≥70)", "Near the threshold (65–75)")):
        for name, offset, marker in (("v2", -0.15, "o"), ("fbm", 0.15, "s")):
            group = summary.loc[name].loc[levels]
            percent = 100 * group[metric] / group["observations"]
            ax.bar(positions + offset, percent, width=0.28, color=COLORS[name], label=LABELS[name],
                   hatch=None if marker == "o" else "///", alpha=0.88)
            for x, value in zip(positions + offset, percent):
                ax.text(x, value + 0.8, f"{value:.1f}", ha="center", fontsize=8)
        ax.set(xticks=positions, xticklabels=["Low", "Balanced", "High"], ylim=(0, 54), title=title,
               xlabel="Severity mix")
        ax.grid(axis="y", alpha=0.2)
    axes[1].set_ylabel("Test observations (%)")
    fig.suptitle("High- and low-risk observations across severity mixes")
    fig.savefig(output / "risk.png", dpi=155)
    plt.close(fig)


def routing(run, output):
    summary = pd.read_csv(run / "routing_comparison.csv.gz")
    subset = summary.query("scope == 'all' and metric == 'net_per_100_reviews' and contrast == 'minus_urgency'")
    labels = [
        (mixture, shift, label + " / " + shift)
        for mixture, label in (("low_severity_mix", "Low"), ("balanced_severity_mix", "Balanced"),
                               ("high_severity_mix", "High"))
        for shift in ("power", "gas", "combined")
    ]
    fig, (ax, matrix_ax) = plt.subplots(1, 2, figsize=(11.7, 4.8), layout="constrained",
                                       gridspec_kw={"width_ratios": [1.65, 1]})
    y = np.arange(len(labels))
    for name, offset, marker in (("v2", -0.15, "o"), ("fbm", 0.15, "s")):
        points = subset.loc[subset["train"].eq(name) & subset["test"].eq(name)].set_index(["mixture", "mechanism"])
        points = points.loc[[(m,s) for m,s,_ in labels]]
        ax.hlines(y + offset, points["ci95_low"], points["ci95_high"], color=COLORS[name], linewidth=1.4)
        ax.scatter(points["estimate"], y + offset, color=COLORS[name], marker=marker, label=LABELS[name], zorder=3)
    ax.axvline(0, color="#667887", linestyle=":", linewidth=1)
    ax.set(yticks=y, yticklabels=[label for _,_,label in labels], ylim=(8.55, -0.55), xlim=(-31, 2),
           xlabel="Difference in net corrections per 100 reviews", title="A. Full ORCHESTRA minus urgency-only routing")
    ax.legend(frameon=False, loc="center left", fontsize=8)
    ax.grid(axis="x", alpha=0.2)
    errors = pd.read_csv(run / "prediction_mae.csv")
    matrix = errors.pivot_table(index="train", columns="test", values="mae").loc[["v2", "fbm"], ["v2", "fbm"]]
    matrix_ax.imshow(matrix, cmap="Blues", vmin=0, vmax=6, aspect="auto")
    for (x, z), value in np.ndenumerate(matrix.to_numpy()):
        matrix_ax.text(z, x, f"{value:.3f}", ha="center", va="center",
                       fontsize=12, color="white", fontweight="bold")
    matrix_ax.set(xticks=[0,1], yticks=[0,1], xticklabels=["V2", "fBm"], yticklabels=["V2", "fBm"],
                  xlabel="Test data", ylabel="Training data", title="B. Mean absolute urgency error")
    fig.savefig(output / "routing.png", dpi=155)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=HERE / "run_v1")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "axes.spines.top": False, "axes.spines.right": False})
    series(args.run, args.output_dir)
    structure(args.run, args.output_dir)
    risk(args.run, args.output_dir)
    routing(args.run, args.output_dir)
