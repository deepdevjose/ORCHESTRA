from pathlib import Path

import numpy as np
import pandas as pd
from stable_baselines3.common.env_checker import check_env

from .compare import ArcEnv


def test_gym_and_proxy_on_same_trajectory():
    clean, proxy = ArcEnv(), ArcEnv(proxy=True)
    check_env(clean)
    a, _ = clean.reset(options={"case": 31000})
    b, _ = proxy.reset(options={"case": 31000})
    changed = 0
    for _ in range(12):
        np.testing.assert_array_equal(a[1:], b[1:])
        changed += int(a[0] != b[0])
        a, ra, _, _, _ = clean.step(0)
        b, rb, _, _, _ = proxy.step(0)
        assert ra == rb
    assert changed > 0


def test_paired_pilot_accounting():
    archive = Path(__file__).resolve().parents[3] / "results/arc_pilot_v1"
    frame = pd.read_csv(archive / "episodes.csv")
    assert frame.groupby(["seed", "case"]).policy.nunique().eq(2).all()
    arc = frame[frame.policy.str.startswith("arc_")]
    assert (arc.downtime + arc.pieces).eq(64).all()
    assert arc.loc[arc.policy == "arc_clean", "proxy_reviews"].eq(0).all()
    means = pd.read_csv(archive / "means.csv", index_col="policy")
    pd.testing.assert_frame_equal(frame.groupby("policy")[means.columns].mean(), means)

def test_cases_and_proxy_provenance():
    from .compare import TRAIN_CASES, TEST_CASES, PREDICTOR_CASES

    all_cases = [case for cases in (TRAIN_CASES, PREDICTOR_CASES, *TEST_CASES.values()) for case in cases]
    assert len(set(all_cases)) == len(all_cases)
    env = ArcEnv(proxy=True)
    env.reset(options={"case": 31100})
    used = False
    for _ in range(12):
        assert not any(k.startswith("human_") for k in env.row)
        _, _, _, _, info = env.step(0)
        assert "risk" not in info and "reviewed" not in info
        used |= info["proxy_used"]
    assert used


def test_laser_fit_partition_is_disjoint_and_stable():
    import pytest
    from ..simulator import generate_laser_dataset, reserve_scheduler_cases

    raw = generate_laser_dataset(n_cases=60, episode_length=5)
    result = reserve_scheduler_cases(raw)
    assert set(result.split) == {"train", "calibration", "ppo_fit", "test", "ood"}
    assert result.groupby("case_id").split.nunique().eq(1).all()
    shuffled = reserve_scheduler_cases(raw.sample(frac=1, random_state=7))
    pd.testing.assert_series_equal(result.split, shuffled.sort_index().split)
    raw.loc[0, "split"] = "train"
    with pytest.raises(ValueError, match="overlapping"):
        reserve_scheduler_cases(raw)
