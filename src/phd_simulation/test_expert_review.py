"""Software fixtures for the proposed paired expert evaluation."""

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from .crossed_design import GROUPS, build_dataset
from .crossed_routing import DEFAULT_CONFIG as CROSSED_CONFIG
from .expert_review import (
    DEFAULT_CONFIG, action_codes, decision_outcomes, run,
)


def test_decision_outcomes_keep_neutral_action_changes_separate():
    reference = np.array([2, 3, 3, 4, 0])
    adjusted = np.array([3, 2, 4, 4, 1])
    truth = np.array([True, True, True, False, False])
    result = decision_outcomes(adjusted, reference, truth)
    assert {name: int(mask.sum()) for name, mask in result.items()} == {
        "beneficial": 1, "harmful": 1, "neutral_change": 2, "unchanged": 1,
    }
    assert (sum(result.values()) == 1).all()


def test_paired_fixture_runs_from_frozen_input(tmp_path):
    config = json.loads(DEFAULT_CONFIG.read_text())
    config.update(bootstrap_repetitions=8, expert_noise_sd=[5.0])
    crossed = json.loads(CROSSED_CONFIG.read_text())
    crossed.update(cycles_per_case=4, train_cases_per_risk=2, calibration_cases_per_group=1, test_cases_per_group=1)
    dataset, allocation = build_dataset(crossed, seed=101)
    frozen = tmp_path / "frozen"
    frozen.mkdir()
    (frozen / "resolved_config.json").write_text(json.dumps(crossed))
    dataset.to_csv(frozen / "crossed-routing-v1.csv", index=False)
    allocation.to_csv(frozen / "split_manifest.csv", index=False)
    test = dataset.query("split == 'test'")[["record_id", "case_id", "seed", "group"]].copy()
    selected = np.arange(len(test)) % 4 == 0
    urgency = np.linspace(40, 80, len(test))
    uncertainty = np.full(len(test), 0.65)
    test.assign(predicted_urgency=urgency, uncertainty=uncertainty, full_orchestra_selected=selected,
                full_orchestra_action=action_codes(urgency, uncertainty, selected)).to_csv(
        frozen / "test_scores.csv", index=False
    )
    hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in frozen.iterdir()}
    (frozen / "manifest.json").write_text(json.dumps({
        "dataset_version": "crossed-routing-v1", "support_checks_passed": True, "outputs_sha256": hashes,
    }))
    output = tmp_path / "fixture"
    manifest = run(frozen, output, config)
    assert manifest["seeds"] == [101]
    summary = pd.read_csv(output / "paired_summary.csv")
    assert set(summary["scope"]) == {"all", "id", "ood", *GROUPS}
    assert set(summary["context"]) == {"native", "threshold_stress"}
    trace = pd.read_csv(output / "paired_decisions.csv.gz")
    assert trace.groupby(["context", "arm"])["record_id"].nunique().eq(len(test)).all()
    masks = trace.pivot(index="record_id", columns=["context", "arm"], values="reviewed")
    assert masks.loc[:, masks.columns.get_level_values("arm") != "no_review"].eq(
        masks[("native", "automatic")], axis=0
    ).all().all()
    assert not masks.xs("no_review", axis=1, level="arm").any().any()
    assert (trace[["beneficial", "harmful", "neutral_change", "unchanged"]].sum(axis=1) == 1).all()
    unselected_expert = trace.loc[trace["arm"].str.endswith("sd5") & ~trace["reviewed"]]
    assert unselected_expert["action"].eq(unselected_expert["automatic_action"]).all()
    with pytest.raises(ValueError, match="outside the frozen archives"):
        run(frozen, frozen / "new", config)
    (frozen / "test_scores.csv").write_text("modified")
    with pytest.raises(ValueError, match="hashes differ"):
        run(frozen, tmp_path / "modified", config)
