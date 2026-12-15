"""Regression fixtures for V2's continuous design and error accounting."""

import json

import numpy as np
import pandas as pd

from .crossed_design_v2 import apply_shift, build_cases
from .crossed_routing_v2 import DEFAULT_CONFIG, case_counts, ratios, scope_masks


def test_continuous_severity_preserves_cases_and_labels_under_shift():
    config = json.loads(DEFAULT_CONFIG.read_text())
    config.update(cycles_per_case=4, train_cases_per_band=3, calibration_cases_per_band=2,
                  test_cases_per_distribution={"fixture": [2, 2, 2]})
    base, cases = build_cases(config, 101)
    assert cases["case_id"].is_unique
    assert cases["severity"].is_unique
    assert set(base.loc[base["split"].eq("train"), "shift"]) == {"id"}
    assert base.groupby("case_id")["split"].nunique().eq(1).all()
    test = base.query("split == 'test'")
    biased = apply_shift(test, config["measurement_shifts"]["combined"])
    fields = list(config["measurement_shifts"]["combined"])
    pd.testing.assert_frame_equal(test.drop(columns=fields), biased.drop(columns=fields))
    for field, offset in config["measurement_shifts"]["combined"].items():
        np.testing.assert_allclose(biased[field] - test[field], test["shift"].eq("ood") * offset)


def test_error_gain_uses_no_review_anchor_and_actual_review_count():
    base = np.array([2, 0, 3, 3])
    action = np.array([3, 3, 3, 3])
    selected = np.array([True, True, False, False])
    truth = np.array([True, False, True, False])
    fixture = pd.DataFrame({"shift": ["id", "ood", "id", "ood"], "high_risk": truth,
                            "near_boundary": [True, False, True, False]})
    counts = case_counts(base, action, selected, truth, np.array([0, 1, 2, 3]), scope_masks(fixture), 4)
    values = ratios(counts[0].sum(axis=0, keepdims=True))
    assert values["corrected_per_100_reviews"][0] == 50
    assert values["introduced_per_100_reviews"][0] == 50
    assert values["net_per_100_reviews"][0] == 0
    assert values["ood_share_of_reviews"][0] == 0.5
    counts = case_counts(base, base, np.zeros(4, dtype=bool), truth, np.arange(4), scope_masks(fixture), 4)
    assert np.isnan(ratios(counts[0].sum(axis=0, keepdims=True))["net_per_100_reviews"][0])
