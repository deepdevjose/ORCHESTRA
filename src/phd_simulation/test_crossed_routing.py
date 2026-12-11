"""Small software fixtures for the crossed routing protocol."""

import json

import numpy as np
import pandas as pd

from .crossed_design import GROUPS, POWER, build_dataset, support_diagnostics, support_summary
from .crossed_routing import (
    DEFAULT_CONFIG, _bootstrap_weights, case_counts, metric_values, routing_scores, summarize,
)
from .review import HumanReviewRouter


def fixture_config():
    config = json.loads(DEFAULT_CONFIG.read_text())
    return {
        **config, "seeds": [101], "cycles_per_case": 3, "train_cases_per_risk": 3,
        "calibration_cases_per_group": 2, "test_cases_per_group": 2, "bootstrap_repetitions": 10,
    }


def test_crossed_fixture_preserves_labels_under_measurement_shift():
    config = fixture_config()
    data, cases = build_dataset(config, seed=101)
    unshifted, other_cases = build_dataset({**config, "power_measurement_shift_w": 0}, seed=101)

    pd.testing.assert_frame_equal(cases, other_cases)
    assert cases["case_id"].is_unique
    assert set(cases.loc[cases["split"].eq("train"), "shift"]) == {"id"}
    assert cases.loc[cases["split"].eq("test")].groupby("group").size().to_dict() == dict.fromkeys(GROUPS, 2)
    pd.testing.assert_frame_equal(data.drop(columns=POWER), unshifted.drop(columns=POWER))
    np.testing.assert_allclose(data[POWER] - unshifted[POWER], data["shift"].eq("ood") * 500)
    assert data["high_risk"].eq(data["assigned_risk"].eq("high")).all()


def test_support_limits_do_not_depend_on_test_observations():
    config = fixture_config()
    data, cases = build_dataset(config, seed=101)
    original = support_diagnostics(data, cases, config)
    modified = data.copy()
    modified.loc[modified["split"].eq("test"), POWER] += 5000
    changed = support_diagnostics(modified, cases, config)
    limits = ["support_limit", "power_upper_limit"]

    pd.testing.assert_frame_equal(original[limits], changed[limits])
    summary = support_summary(changed, config).set_index("group")
    assert not summary.loc["id_high", "checks_passed"]
    assert summary.loc["ood_low", "checks_passed"]


def test_removing_support_keeps_original_conflict_term():
    frame = pd.DataFrame({"melt_pool_temp_c": [1750, 1450]})
    urgency = np.array([60.0, 40.0])
    disagreement, support, boundary = (np.array(x) for x in ([0.1, 0.2], [0.3, 0.4], [0.5, 0.6]))
    router = HumanReviewRouter()
    uncertainty, scores = routing_scores(frame, urgency, disagreement, support, boundary, router)

    np.testing.assert_allclose(scores["full_orchestra"], router.priority_scores(frame, urgency, uncertainty))
    np.testing.assert_allclose(scores["full_orchestra"] - scores["full_without_support"], 0.58 * 0.60 * support)
    np.testing.assert_allclose(scores["full_without_support"] - scores["urgency_uncertainty"], [0.06, 0.0])


def test_paired_intervals_and_undefined_denominators():
    cases = pd.DataFrame({"seed": [101] * 4, "group": GROUPS, "shift": ["id", "id", "ood", "ood"]})
    high = np.array([False, True, False, True])
    chosen = np.array([True, True, False, False])
    counts = case_counts(np.arange(4), high, chosen, chosen, 4)
    weights = _bootstrap_weights(cases, 10, np.random.default_rng(123))
    assert np.all(weights == 1)  # One independent case per fixture stratum.
    np.testing.assert_allclose(metric_values(counts.sum(axis=0)), [0.5, 0.5, 0.5, 0.5])
    blocks = {name: counts for name in ("random", "full_orchestra", "full_without_support")}
    summary = summarize(cases, [blocks], fixture_config())
    contrast = summary.loc[summary["analysis"].eq("support_ablation") & summary["scope"].eq("all")]
    assert contrast["estimate"].eq(0).all() and contrast["ci95_high"].eq(0).all()
    undefined = summary.loc[summary["scope"].eq("id_low") & summary["metric"].eq("action_recall")]
    assert undefined["estimate"].isna().all() and undefined["valid_bootstrap_draws"].eq(0).all()


def test_fixture_writes_complete_artifacts(tmp_path, monkeypatch):
    from . import crossed_routing

    config = fixture_config()
    config["random_repetitions"] = 2

    def score_fixture(data, cases, config, seed):
        test = data.loc[data["split"].eq("test")]
        case_indices = pd.Index(cases["case_id"]).get_indexer(test["case_id"])
        high = test["high_risk"].to_numpy()
        selected = np.arange(len(test)) % 4 == 0
        count = case_counts(case_indices, high, selected, selected, len(cases))
        names = (
            "random", "urgency_only", "uncertainty_only", "support_only",
            "urgency_uncertainty", "full_orchestra", "full_without_support",
        )
        return dict.fromkeys(names, count), test[["record_id", "case_id"]], [{"seed": seed, "repeat": 1}], 0.0

    monkeypatch.setattr(crossed_routing, "evaluate_seed", score_fixture)
    monkeypatch.setattr(crossed_routing, "version", lambda name: "fixture")
    output = tmp_path / "fixture"
    manifest = crossed_routing.run(config, output)
    assert manifest["dataset_version"] == "crossed-routing-v1"
    assert {
        "crossed-routing-v1.csv", "split_manifest.csv", "group_counts.csv", "case_support.csv",
        "support_summary.csv", "test_scores.csv", "random_repetitions.csv", "routing_results.csv",
        "four_group_performance.csv", "routing_comparison.png", "resolved_config.json",
    } == set(manifest["outputs_sha256"])
    report = pd.read_csv(output / "routing_results.csv")
    assert set(report["analysis"]) == {"strategy", "versus_random", "support_ablation", "ood_minus_id"}


def test_all_routing_arms_match_budget_and_exclude_labels(monkeypatch):
    import sys
    from types import SimpleNamespace

    from . import crossed_routing
    from .schema import FEATURE_COLUMNS

    class FixtureEstimator:
        pass

    class FixturePredictor:
        model = FixtureEstimator()
        ensemble_models = [FixtureEstimator()]
        feature_columns = FEATURE_COLUMNS

        def predict(self, frame):
            assert list(frame.columns) == FEATURE_COLUMNS
            return np.linspace(30, 85, len(frame))

        def uncertainty_components(self, frame, predictions):
            assert list(frame.columns) == FEATURE_COLUMNS
            return np.zeros(len(frame)), np.ones(len(frame)), np.full(len(frame), 0.5)

    def fit_fixture(train, calibration, **kwargs):
        assert set(train["shift"]) == set(calibration["shift"]) == {"id"}
        assert set(train["case_id"]).isdisjoint(calibration["case_id"])
        return FixturePredictor(), None, 0.0

    config = {**fixture_config(), "random_repetitions": 4}
    data, manifest = build_dataset(config, seed=101)
    cases = manifest.loc[manifest["split"].eq("test")]
    monkeypatch.setitem(sys.modules, "xgboost", SimpleNamespace(XGBRegressor=FixtureEstimator))
    monkeypatch.setattr(crossed_routing, "fit_xgb_with_calibration", fit_fixture)
    counts, trace, repeats, _ = crossed_routing.evaluate_seed(data, cases, config, 101)
    budget = round(len(trace) * 0.25)
    assert len(counts) == 7 and len(repeats) == 4
    assert all(matrix[:, 3].sum() == budget for matrix in counts.values())
    assert all(row["selected"] == budget for row in repeats)
