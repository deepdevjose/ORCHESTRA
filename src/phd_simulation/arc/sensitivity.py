"""Paired arc-v2 measurement sensitivity. CPU PPO, no human data."""
import argparse
import hashlib
import json
import platform
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd
import torch

from .compare import ArcEnv, HORIZON, TRAIN_CASES, fit
from .policy import PREDICTOR_CASES, features, observe, predictor, vector
from .profiles import ProfileCell, blocks
from .simulation import Cell, VERSION, PROFILE, PROFILE_PATH
from .temporal import V1, build

CONFIG = Path(__file__).with_name("sensitivity.json")


def cases(cfg, index):
    n = cfg["cases_per_seed"]
    first = cfg["test_start"] + n * index
    return range(first, first + n)


def validate(cfg):
    seeds = cfg["seeds"]
    if (len(set(seeds)) != len(seeds) or len(seeds) < 2 or cfg["steps"] < 128
            or cfg["steps"] % 128 or cfg["cases_per_seed"] < 2 or cfg["cases_per_seed"] % 2
            or cfg["probe_cases"] < 1 or not 0 < cfg["perturb_fraction"] < 1
            or set(cfg["stress_test"]) != {"positive", "weak", "null", "negative"}):
        raise ValueError("Invalid sensitivity design")
    groups = [TRAIN_CASES, PREDICTOR_CASES, range(cfg["probe_start"], cfg["probe_start"] + cfg["probe_cases"]),
              *(cases(cfg, i) for i in range(len(seeds)))]
    if len(set().union(*groups)) != sum(map(len, groups)):
        raise ValueError("Case overlap")


def probe_bank(cfg):
    """Identical frozen welding frames for every policy, before any test action."""
    frames = []
    for seed in range(cfg["probe_start"], cfg["probe_start"] + cfg["probe_cases"]):
        c = Cell(seed, bool(seed % 2))
        for _ in range(HORIZON):
            if c.state in ("HIGH_LOAD", "WELDING"):
                frames.append(observe(c, 10))
            c.advance(4 if c.alarm else 0, 10)
    baseline = np.stack([vector(row) for row in frames])
    bank = {"base": baseline}
    for key in ("current_a", "wire_m_min"):
        for sign in (-1, 1):
            measurements = []
            for row in frames:
                s = row["sensors"].copy()
                s[key] *= 1 + sign * cfg["perturb_fraction"]
                s["power_w"] = s["voltage_v"] * s["current_a"]
                measurements.append(features(s))
            scores = predictor().predict(np.asarray(measurements)).clip(0, 100)
            obs = baseline.copy()
            obs[:, 0] = np.maximum(scores / 100, obs[:, 1])
            bank[f"{key}_{sign}"] = obs
    return bank


def evaluate(env, model, case):
    obs, _ = env.reset(options={"case": case})
    rows = []
    for t in range(HORIZON):
        before = env.row
        sensors = before["sensors"]
        action = int(model.predict(obs, deterministic=True)[0])
        obs, _, _, _, out = env.step(action)
        rows.append(dict(case=case, cycle=t, action=action, executed=out["executed_action"],
                         urgency=before["orchestra_urgency"], risk=env.cell.risk(),
                         current=sensors["current_a"], wire=sensors["wire_m_min"],
                         pieces=out["produced"], downtime=out["downtime"], failures=int(out["failure"]),
                         maintenance=int(out["executed_action"] in (2, 3, 4)), staff=out["crew_used"]))
    return rows


def worker(task):
    name, idx, cfg, folder, pools = task
    torch.set_num_threads(1)
    seed = cfg["seeds"][idx]
    env = ArcEnv()
    factory = partial(ProfileCell, name=name, config=cfg, horizon=HORIZON)
    env.cell_factory = partial(factory, runs=pools["train"])
    model = fit(env, seed, cfg["steps"])
    env.cell_factory = partial(factory, runs=pools["test"])
    records = [row for case in cases(cfg, idx) for row in evaluate(env, model, case)]
    frame = pd.DataFrame(records)
    frame.insert(0, "seed", seed)
    frame.to_csv(folder / f"steps_{seed}.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    probes = probe_bank(cfg)
    actions = {k: model.predict(v, deterministic=True)[0] for k, v in probes.items()}
    pd.DataFrame(actions).to_csv(folder / f"probes_{seed}.csv", index=False)
    print(name, seed, "complete", flush=True)


def run(folder, cfg, workers):
    validate(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    windows = folder / "windows.csv"
    if set(folder.iterdir()) - {windows}:
        raise FileExistsError("Use a new directory or one containing just windows.csv")
    if not windows.exists():
        build(Path("data"), windows)
    if (hashlib.sha256(windows.read_bytes()).hexdigest() != cfg["empirical"]["window_sha256"]
            or hashlib.sha256(V1.read_bytes()).hexdigest() != PROFILE["source_inventory_sha256"]):
        raise ValueError("Regenerated calibration differs from arc-v2")
    pools, held = blocks(pd.read_csv(windows), cfg["empirical"]["holdout_every"])
    manifest = dict(version=VERSION, config=cfg, horizon=HORIZON, python=platform.python_version(),
                    packages={pkg: version(pkg) for pkg in ("numpy", "pandas", "torch", "xgboost",
                                                            "stable-baselines3", "gymnasium", "scipy")},
                    calibration=PROFILE, window_sha256=hashlib.sha256(windows.read_bytes()).hexdigest(),
                    profile_sha256=hashlib.sha256(PROFILE_PATH.read_bytes()).hexdigest(),
                    sources={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in
                             sorted(Path(__file__).parent.glob("*.py"))},
                    empirical_holdout=held, cases={seed: list(cases(cfg, i)) for i, seed in enumerate(cfg["seeds"])},
                    training=[TRAIN_CASES.start, TRAIN_CASES.stop-1], predictor=list(PREDICTOR_CASES),
                    human_sessions=0, validated_physical_model=False)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    tasks = []
    for name in ["empirical", "mechanistic", *cfg["stress_test"]]:
        dest = folder / name
        dest.mkdir()
        tasks.extend((name, i, cfg, dest, pools) for i in range(len(cfg["seeds"])))
    with ProcessPoolExecutor(max_workers=workers) as executor:
        list(executor.map(worker, tasks))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    run(args.folder, json.loads(args.config.read_text()), args.workers)
