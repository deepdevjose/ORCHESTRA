"""Summarize independent seed blocks, with paired contrasts against empirical."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import t

TOTALS = ["pieces", "downtime", "failures", "risk", "maintenance", "staff"]


def interval(series):
    if not np.isfinite(series).all() or len(series) < 2:
        raise ValueError("Incomplete seed block")
    mean = series.mean()
    width = t.ppf(.975, len(series)-1) * series.sem()
    return dict(mean=mean, low=mean-width, high=mean+width)


def metrics(df, probes, reference, cases, horizon):
    if (set(df.case) != set(cases) or df.duplicated(["case", "cycle"]).any()
            or not df.groupby("case").size().eq(horizon).all()
            or not (df.pieces + df.downtime).eq(1).all()):
        raise ValueError("Incomplete paired trajectory")
    stats = df.groupby("case")[TOTALS].sum().mean().to_dict()
    active = df[df.current > 0]
    stats["r_active"] = active.current.corr(active.wire)
    stats["urgency_mean"] = df.urgency.mean()
    stats["urgency_p90"] = df.urgency.quantile(.9)
    stats["switch_pct"] = 100 * df.groupby("case").action.diff().dropna().ne(0).mean()
    for start in range(0, 100, 10):
        stats[f"urgency_{start}"] = 100 * df.urgency.between(start, start + 10, inclusive="left").mean()
    stats["urgency_90"] += 100 * df.urgency.eq(100).mean()
    for action in range(5):
        stats[f"action_{action}"] = df.executed.eq(action).sum()/len(cases)
    stats["vs_empirical_pct"] = 100 * probes.base.ne(reference.base).mean()
    for key in ("current_a", "wire_m_min"):
        rates = []
        for sign in (-1, 1):
            col = f"{key}_{sign}"
            stats[col] = 100 * probes.base.ne(probes[col]).mean()
            rates.append(stats[col])
        stats[key+"_pct"] = np.mean(rates)
    return stats


def figures(root, summary, names):
    plt.rcParams.update({"font.size": 9, "font.family": "DejaVu Sans", "pdf.fonttype": 42,
                         "axes.spines.top": False, "axes.spines.right": False})
    def export(fig, name):
        for ext in ("pdf", "png"):
            fig.savefig(root / f"{name}.{ext}", dpi=300, bbox_inches="tight")
        plt.close(fig)

    fig, axes = plt.subplots(2, 3, figsize=(11, 5.3), sharey=True, layout="constrained")
    keys = ["pieces", "failures", "risk", "r_active", "current_a_pct", "wire_m_min_pct"]
    titles = ["Piezas / 64 ciclos", "Fallos / episodio", "Riesgo acumulado",
              "r observada durante soldadura", "Acción distinta · corriente (%)", "Acción distinta · alambre (%)"]
    for ax, key, title in zip(axes.flat, keys, titles):
        tab = summary[summary.metric == key].set_index("profile").loc[names]
        for y, (_, row) in enumerate(tab.iterrows()):
            ax.errorbar(row["mean"], y, xerr=(row.high-row.low)/2, fmt="o" if y < 2 else "s",
                        capsize=3, color=["#0072B2", "#D55E00", "#009E73"][min(y, 2)])
        ax.grid(axis="x", alpha=.25)
        ax.set_title(title, fontsize=10)
        ax.set_yticks(range(len(names)), names)
    axes[0, 0].invert_yaxis()
    fig.suptitle("ORCHESTRA · Medias e IC del 95 % por semilla", fontweight="bold")
    export(fig, "sensitivity")
    fig, ax = plt.subplots(figsize=(8, 3.5), layout="constrained")
    colors = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#000000", "#E69F00"]
    for i, name in enumerate(names):
        row = summary[summary.profile == name].set_index("metric")
        ax.plot(np.arange(5, 101, 10), [row.at[f"urgency_{j}", "mean"] for j in range(0, 100, 10)],
                marker="os^dx+"[i], label=name, color=colors[i], linestyle=["-", "--", ":"][i%3])
    ax.set(xticks=range(0, 101, 10), xlabel="Urgencia Orchestra · intervalos de 10 puntos",
           ylabel="Ciclos (%)", title="Distribución de urgencia antes de actuar")
    ax.legend(loc="center left", bbox_to_anchor=(1, .5), frameon=False)
    ax.grid(alpha=.2)
    export(fig, "urgency")


def report(root):
    manifest = json.loads((root / "manifest.json").read_text())
    cfg = manifest["config"]
    names = ["empirical", "mechanistic", *cfg["stress_test"]]
    blocks = {}
    all_probes = {}
    for name in names:
        folder = root / name
        rows, actions = [], []
        for seed in cfg["seeds"]:
            df = pd.read_csv(folder / f"steps_{seed}.csv.gz")
            probes = pd.read_csv(folder / f"probes_{seed}.csv")
            ref = pd.read_csv(root / "empirical" / f"probes_{seed}.csv")
            if not df.seed.eq(seed).all() or len(probes) != len(ref):
                raise ValueError("Probe or seed mismatch")
            actions.append(probes.base.to_numpy())
            rows.append(metrics(df, probes, ref, manifest["cases"][str(seed)], manifest["horizon"]))
        all_probes[name] = np.stack(actions)
        block = blocks[name] = pd.DataFrame(rows, index=cfg["seeds"]).rename_axis("seed")
        block.to_csv(folder / "metrics.csv")
        profile = name if name in ("empirical", "mechanistic") else "stress_test"
        recipe = dict(profile=profile, variant=name, version=cfg["version"], seeds=cfg["seeds"],
                      parameters=cfg[profile], parent="../manifest.json", probe_frames=len(ref),
                      parent_sha256=hashlib.sha256((root/"manifest.json").read_bytes()).hexdigest(),
                      hashes={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.glob("*.csv*"))})
        (folder / "manifest.json").write_text(json.dumps(recipe, indent=2) + "\n")
    rows = []
    for name, frame in blocks.items():
        for key in frame:
            delta = frame[key] - blocks["empirical"][key]
            rows.append(dict(profile=name, metric=key, **interval(frame[key]),
                             **{"paired_"+k: v for k, v in interval(delta).items()}))
    summary = pd.DataFrame(rows)
    summary.to_csv(root / "intervals.csv", index=False)
    table = pd.DataFrame({name: frame.mean() for name, frame in blocks.items()}).T
    table["seed_disagreement_pct"] = [
        100 * np.mean([a != b for a, b in itertools.combinations(all_probes[name], 2)]) for name in names]
    table.to_csv(root / "comparison.csv", index_label="profile")
    matrix = pd.DataFrame([[100*np.mean(all_probes[a] != all_probes[b]) for b in names] for a in names],
                          index=names, columns=names)
    matrix.to_csv(root / "paired_disagreement.csv", index_label="profile")
    figures(root, summary, names)
    print(table.round(3).to_string())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    report(parser.parse_args().folder)
