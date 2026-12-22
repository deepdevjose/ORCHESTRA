"""Software checks for the issue #9 study on tiny synthetic inputs; not experimental evidence."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from . import maintenance_policy_study as study


def tiny_protocol(status: str) -> dict:
    protocol = json.loads(study.DEFAULT_PROTOCOL.read_text())
    protocol["agreement"] = {"status": status, "agreed_by": "test", "date": "test"}
    protocol["simulation_overrides"] = {
        "seeds": [11], "n_cases": 12, "episode_length": 6, "cv_folds": 2, "xgb_estimators": 5, "ppo_timesteps": 64,
    }
    protocol["archived_ppo_dir"] = None
    protocol["bootstrap_repetitions"] = 20
    return protocol


def test_unagreed_protocol_cannot_run(tmp_path):
    with pytest.raises(ValueError, match="agreed protocol"):
        study.run(tmp_path / "out", tiny_protocol("proposed"))
    assert not (tmp_path / "out").exists()


def test_policies_are_matched_and_paired_by_case(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "_git", lambda *args: "" if args[0] == "status" else "test-sha")
    out = tmp_path / "out"
    manifest = study.run(out, tiny_protocol("agreed"))
    episodes = pd.read_csv(out / "episode_metrics.csv")
    cases = episodes.groupby(["split", "policy"])["case_id"].apply(frozenset)
    assert all(group.nunique() == 1 for _, group in cases.groupby(level="split"))
    assert (episodes["failure_legacy"] <= episodes["failure_proxy"]).all()
    shaping = episodes["term_alignment_bonus"] + episodes["term_under_treatment_penalty"]
    np.testing.assert_allclose(episodes["reward_shaped"] - episodes["reward_unshaped"], shaping, atol=1e-9)
    np.testing.assert_allclose(episodes.filter(like="term_").sum(axis=1), episodes["reward_shaped"], atol=1e-9)

    differences = pd.read_csv(out / "paired_differences.csv")
    row = differences.query("split == 'test' and control == 'fixed_periodic' and metric == 'cost'").iloc[0]
    costs = episodes.query("split == 'test'").pivot(index="case_id", columns="policy", values="cost")
    assert row["estimate"] == pytest.approx((costs["full_orchestra"] - costs["fixed_periodic"]).mean())
    assert manifest["source_commit"] == "test-sha"
    assert {"tradeoff.png", "reward_shaping_ablation.csv", "policy_comparison.csv"} <= set(manifest["outputs_sha256"])


def test_bootstrap_resamples_cases_within_each_seed():
    seeds = np.array([1, 1, 1, 2, 2])
    weights = study.case_weights(seeds, 50, np.random.default_rng(0))
    assert (weights[:, seeds == 1].sum(axis=1) == 3).all()
    assert (weights[:, seeds == 2].sum(axis=1) == 2).all()
