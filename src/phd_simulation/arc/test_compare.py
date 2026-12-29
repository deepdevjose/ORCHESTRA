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
