"""Paired pilot. The privileged laser control is confined to this script."""
import argparse
import hashlib
import json
from pathlib import Path

import gymnasium as gym
import numpy as np
import pandas as pd
from stable_baselines3 import PPO
import torch

from ..config import SimulationConfig
from ..ppo import make_gym_env
from ..prediction import fit_xgb_with_calibration
from ..runner import _enrich_for_evaluation
from ..simulator import generate_laser_dataset, reserve_scheduler_cases
from .policy import OBSERVATIONS, PREDICTOR_CASES, observe, vector
from .simulation import Cell, PROFILE_PATH, VERSION
from .shadow import model_contract

HORIZON = 64
SEEDS = (11, 22, 33)
TRAIN_CASES = range(20000, 30000)
TEST_CASES = {s: range(30000 + s * 100, 30012 + s * 100) for s in SEEDS}


class LegacyControl(gym.ObservationWrapper):
    """Reconstruct d0e80a8 slot seven strictly for the negative control."""
    def observation(self, obs):
        core = self.unwrapped.core
        obs = obs.copy()
        obs[6] = min(1., core.current_row()["failure_hazard"] + .01 * core.deferred_steps)
        return obs


def fit(env, seed, steps):
    return PPO("MlpPolicy", env, seed=seed, device="cpu", n_steps=128, batch_size=64,
               learning_rate=.00025, gamma=.985, ent_coef=.01).learn(steps)


def laser(seed, steps):
    data = reserve_scheduler_cases(generate_laser_dataset(n_cases=60, episode_length=HORIZON, seed=seed))
    train, cal, test = [data[data.split == name] for name in ("train", "calibration", "test")]
    predictor, _, _ = fit_xgb_with_calibration(train, cal, seed=seed, folds=3, xgb_estimators=45)
    weights = SimulationConfig().reward_weights
    for privileged in (True, False):
        def score(frame):
            if privileged:
                return _enrich_for_evaluation(frame, predictor).drop(columns="review_mode")
            pred = predictor.predict(frame)
            return frame.assign(predicted_urgency=pred, uncertainty=predictor.uncertainty(frame, pred))

        def environment(frame):
            env = make_gym_env(frame, weights, HORIZON, seed)
            return LegacyControl(env) if privileged else env

        model = fit(environment(score(data[data.split == "ppo_fit"])), seed, steps)
        for case, frame in score(test).groupby("case_id"):
            env = environment(frame)
            obs, _ = env.reset()
            results = []
            for _ in range(HORIZON):
                action = int(model.predict(obs, deterministic=True)[0])
                obs, _, _, _, info = env.step(action)
                results.append([info["downtime"], info["failure"], action >= 2, info["risk_after_action"]])
            yield dict(seed=seed, case=case, policy="laser_original" if privileged else "laser_clean",
                       **dict(zip(("downtime", "failures", "maintenance", "risk_sum"), np.sum(results, axis=0))))


class ArcEnv(gym.Env):
    observation_space = gym.spaces.Box(0., 1., (len(OBSERVATIONS),), dtype=np.float32)
    action_space = gym.spaces.Discrete(5)

    def __init__(self, proxy=False):
        self.proxy = proxy

    cell_factory = Cell

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        case = options["case"] if options else int(self.np_random.integers(TRAIN_CASES.start, TRAIN_CASES.stop))
        self.cell = self.cell_factory(case, bool(case % 2))
        return self.read(), {}

    def read(self):
        c = self.cell
        self.row = observe(c, 10 - c.assigned)
        self.proxy_used = bool(self.proxy and self.row["cycle"] % 4 == 0 and self.row["sensors"]["welding"])
        obs = vector(self.row)
        if self.proxy_used:
            score = self.row["orchestra_urgency"] + (12 if self.row["production_load"] < .7 else -8)
            obs[OBSERVATIONS.index("urgency")] = np.clip(score, 0, 100) / 100
        return obs

    def step(self, action):
        c = self.cell
        out = c.advance(int(action), self.row["available"])
        out["proxy_used"] = self.proxy_used
        reward = (out["produced"] - out["downtime"] - .1 * out["crew_used"]
                  - 10 * out["failure"] - 2 * c.risk())
        return self.read(), reward, False, c.cycle >= HORIZON, out


def arc(seed, steps, folder):
    for proxy in (False, True):
        env = ArcEnv(proxy)
        model = fit(env, seed, steps)
        policy = "arc_proxy" if proxy else "arc_clean"
        model.arc_contract = model_contract()
        model.save(folder / f"{policy}_{seed}")
        for case in TEST_CASES[seed]:
            obs, _ = env.reset(options={"case": case})
            results = []
            for _ in range(HORIZON):
                action = int(model.predict(obs, deterministic=True)[0])
                obs, _, _, _, info = env.step(action)
                results.append([info["downtime"], info["failure"], info["executed_action"] in (2, 3, 4),
                                env.cell.risk(), info["produced"], info["crew_used"], info["proxy_used"]])
            yield dict(seed=seed, case=str(case), old=bool(case % 2), policy=policy,
                       **dict(zip(("downtime", "failures", "maintenance", "risk_sum", "pieces",
                                   "person_cycles", "proxy_reviews"), np.sum(results, axis=0))))


def run(folder, steps):
    if steps < 128 or steps % 128:
        raise ValueError("Use a positive multiple of 128")
    folder.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(1)
    records = []
    for seed in SEEDS:
        records.extend(laser(seed, steps))
        records.extend(arc(seed, steps, folder))
        print("Completed", seed, flush=True)
    frame = pd.DataFrame(records)
    frame.to_csv(folder / "episodes.csv", index=False)
    summary = frame.groupby("policy")[["downtime", "failures", "maintenance", "risk_sum", "pieces",
                                        "person_cycles", "proxy_reviews"]].mean()
    summary.to_csv(folder / "means.csv")
    print(summary.to_string())
    manifest = dict(steps=steps, seeds=SEEDS, horizon=HORIZON, human_sessions=0, version=VERSION,
                    arc_xgb=[PREDICTOR_CASES.start, PREDICTOR_CASES.stop - 1],
                    arc_ppo=[TRAIN_CASES.start, TRAIN_CASES.stop - 1],
                    arc_test={s: list(cases) for s, cases in TEST_CASES.items()},
                    laser_ppo="odd indices of sorted calibration cases removed before calibration",
                    profile_sha256=hashlib.sha256(PROFILE_PATH.read_bytes()).hexdigest(),
                    simulations=["laser", "synthetic_arc"], review="scripted proxy only")
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--steps", type=int, default=16384)
    args = parser.parse_args()
    run(args.folder, args.steps)
