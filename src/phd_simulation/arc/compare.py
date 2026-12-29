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
from ..simulator import generate_laser_dataset
from .policy import observe, vector
from .simulation import Cell

HORIZON = 64
SEEDS = (11, 22, 33)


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
    data = generate_laser_dataset(n_cases=60, episode_length=HORIZON, seed=seed)
    train, cal, test = [data[data.split == name] for name in ("train", "calibration", "test")]
    predictor, _, _ = fit_xgb_with_calibration(train, cal, seed=seed, folds=3, xgb_estimators=45)
    weights = SimulationConfig().reward_weights
    for privileged in (True, False):
        def score(frame):
            scored = _enrich_for_evaluation(frame, predictor)
            if privileged:
                scored = scored.drop(columns="review_mode")  # restore offline review
            return scored

        def environment(frame):
            env = make_gym_env(frame, weights, HORIZON, seed)
            return LegacyControl(env) if privileged else env

        model = fit(environment(score(cal)), seed, steps)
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
    observation_space = gym.spaces.Box(0., 1., (9,), dtype=np.float32)
    action_space = gym.spaces.Discrete(5)

    def __init__(self, proxy=False):
        self.proxy = proxy

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        case = options["case"] if options else int(self.np_random.integers(20000, 30000))
        self.cell = Cell(case, bool(case % 2))
        return self.read(), {}

    def read(self):
        c = self.cell
        self.row = observe(c, 10 - c.assigned)
        self.reviewed = bool(self.proxy and c.cycle % 4 == 0 and self.row["sensors"]["welding"])
        if self.reviewed:
            # Counterfactual software check only, using visible workload and warning.
            score = self.row["orchestra_urgency"] + (12 if c.load < .7 else -8)
            self.row.update(human_review_available=True, human_cycle=c.cycle,
                            human_urgency_score=float(np.clip(score, 0, 100)))
        return vector(self.row)

    def step(self, action):
        c = self.cell
        out = c.advance(int(action), self.row["available"])
        out.update(reviewed=self.reviewed, risk=c.risk())
        reward = (out["produced"] - out["downtime"] - .1 * out["crew_used"]
                  - 10 * out["failure"] - 2 * out["risk"])
        return self.read(), reward, False, c.cycle >= HORIZON, out


def arc(seed, steps, folder):
    for proxy in (False, True):
        env = ArcEnv(proxy)
        model = fit(env, seed, steps)
        policy = "arc_proxy" if proxy else "arc_clean"
        model.save(folder / f"{policy}_{seed}")
        for case in range(30000 + seed * 100, 30012 + seed * 100):
            obs, _ = env.reset(options={"case": case})
            results = []
            for _ in range(HORIZON):
                action = int(model.predict(obs, deterministic=True)[0])
                obs, _, _, _, info = env.step(action)
                results.append([info["downtime"], info["failure"], info["executed_action"] in (2, 3, 4),
                                info["risk"], info["produced"], info["crew_used"], info["reviewed"]])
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
    profile = Path(__file__).with_name("profile.json")
    manifest = dict(steps=steps, seeds=SEEDS, horizon=HORIZON, human_sessions=0,
                    profile_sha256=hashlib.sha256(profile.read_bytes()).hexdigest(),
                    simulations=["laser", "synthetic_arc"], review="scripted proxy only")
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--steps", type=int, default=16384)
    args = parser.parse_args()
    run(args.folder, args.steps)
