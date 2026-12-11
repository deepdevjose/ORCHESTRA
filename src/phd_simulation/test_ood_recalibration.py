"""Deterministic software fixtures for the proposed recalibration study."""

from pathlib import Path
import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from . import ood_recalibration as study
from .crossed_design import POWER, build_dataset
from .crossed_routing import DEFAULT_CONFIG as CROSSED_CONFIG
from .schema import FEATURE_COLUMNS


def config_fixture():
    config = json.loads(study.DEFAULT_CONFIG.read_text())
    config.update(gate_id_cases_per_risk=1, bootstrap_repetitions=8)
    return config


def case_fixture():
    config = json.loads(CROSSED_CONFIG.read_text())
    settings = dict(config, seeds=[101], cycles_per_case=4, train_cases_per_risk=3,
                    calibration_cases_per_group=3, test_cases_per_group=3)
    data, cases = build_dataset(settings, seed=101)
    return settings, data, cases


def test_assignments_preserve_case_partitions_and_latent_target():
    settings, original, cases = case_fixture()
    config = config_fixture()
    allocation = study.allocate(cases, config)
    test = allocation.query("role == 'test'")
    assert test.groupby("group").size().to_dict() == {
        f"{bias}_{risk}": n for bias, n in [(0, 3), (250, 1), (500, 1), (750, 1)] for risk in ("low", "high")
    }
    original = original.sort_values(["case_id", "cycle"]).reset_index(drop=True)
    adjusted = study.reshape_measurement(original, allocation, settings["power_measurement_shift_w"])
    assert allocation["case_id"].is_unique
    assert allocation.query("role == 'gate_calibration'")["shift"].eq("id").all()
    pd.testing.assert_series_equal(adjusted["maintenance_urgency_score"], original["maintenance_urgency_score"])
    untouched_features = [name for name in FEATURE_COLUMNS if name != POWER]
    pd.testing.assert_frame_equal(adjusted[untouched_features], original[untouched_features])
    expected = adjusted["power_bias_w"] - original["shift"].eq("ood") * settings["power_measurement_shift_w"]
    np.testing.assert_allclose(adjusted[POWER] - original[POWER], expected)


def test_finite_case_rank_and_small_bin_fallback():
    residuals = pd.DataFrame({"case_id": np.repeat(np.arange(10), 2),
                              "error": np.column_stack([np.zeros(10), np.arange(1, 11)]).flatten()})
    assert study.case_radii(residuals, 0.9) == (10.0, 10)
    assert study.case_radii(residuals.query("case_id < 8"), 0.9) == (100.0, 8)


def test_interval_score_and_conservative_defer():
    center = np.array([60.0, 90.0])
    truth = np.array([75.0, 95.0])
    lower, upper, width, covered, score = study.interval_rows(center, truth, np.array([10, 30]), 0.9)
    np.testing.assert_allclose(lower, [50, 60])
    np.testing.assert_allclose(upper, [70, 100])
    np.testing.assert_allclose(width, [20, 40])
    np.testing.assert_array_equal(covered, [False, True])
    np.testing.assert_allclose(score, [120, 40])


def test_fixture_writes_frozen_parameters_and_paired_artifacts(tmp_path, monkeypatch):
    settings, data, split = case_fixture()
    frozen = tmp_path / "frozen"
    frozen.mkdir()
    data.to_csv(frozen / "crossed-routing-v1.csv", index=False)
    split.to_csv(frozen / "split_manifest.csv", index=False)
    (frozen / "resolved_config.json").write_text(json.dumps(settings))
    hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in frozen.iterdir()}
    (frozen / "manifest.json").write_text(json.dumps({
        "dataset_version": "crossed-routing-v1", "support_checks_passed": True, "outputs_sha256": hashes,
    }))
    output = tmp_path / "fixture"
    original_evaluate = study.evaluate

    class PredictorStub:
        def predict(self, frame):
            assert list(frame.columns) == FEATURE_COLUMNS
            return np.full(len(frame), 70)

    def fit_fixture(train, gate_rows, calibration, settings, config, seed):
        assert set(train["role"]) == {"train"}
        assert set(gate_rows["role"]) == {"gate_calibration"}
        assert set(calibration["role"]) == {"residual_calibration"}
        assert sum(part["case_id"].nunique() for part in (train, gate_rows, calibration)) == pd.concat(
            [train, gate_rows, calibration]
        )["case_id"].nunique()
        gate = study.fit_gate(train, gate_rows, config["gate_quantile"])
        params = dict(gate=gate.__dict__, original=10, pooled_case=20, gated_radius_0=10, gated_radius_1=100,
                      max_calibration_score=100)
        return PredictorStub(), gate, params, calibration[["case_id"]].assign(error=0)

    def evaluate_fixture(*args):
        assert (output / "frozen_calibration.json").exists()
        return original_evaluate(*args)

    monkeypatch.setattr(study, "fit_intervals", fit_fixture)
    monkeypatch.setattr(study, "evaluate", evaluate_fixture)
    manifest = study.run(frozen, output, config_fixture())
    assert manifest["test_cases"] == 12
    report = pd.read_csv(output / "interval_comparison.csv")
    assert set(report["method"]) == {"original", "pooled_case", "ood_aware"}
    assert "minus_pooled_case" in set(report["contrast"])
    trace = pd.read_csv(output / "test_intervals.csv.gz")
    assert trace["deferred"].all()  # Every fixture interval crosses 70.
    with pytest.raises(ValueError, match="outside the frozen archives"):
        study.run(frozen, frozen / "new", config_fixture())
