"""Software checks for the isolated procedural-noise pilot."""

import json

import numpy as np
import pandas as pd

from experiments.perlin_issue07.compare import ARCHIVE, HERE, apply_fbm, case_rng, fbm, load_archive, low_pass
from src.phd_simulation.crossed_design_v2 import apply_shift


def test_seeded_noise_is_case_local_and_time_correlated():
    config = json.loads((HERE / "config.json").read_text())
    cycles = np.arange(20)
    first = fbm(cycles, case_rng("v2_case_11_0001", "load"), config)
    second = fbm(cycles, case_rng("v2_case_11_0001", "load"), config)
    other = fbm(cycles, case_rng("v2_case_11_0001", "fault"), config)
    np.testing.assert_array_equal(first, second)
    assert not np.array_equal(first, other)
    np.testing.assert_allclose([first.mean(), first.std()], [0, 1], atol=1e-12)
    assert np.corrcoef(first[:-1], first[1:])[0, 1] > 0.4
    np.testing.assert_allclose(low_pass(np.array([0, 1, 0]), 0.5), [0, 0.5, 0.25])


def test_paired_design_and_measurement_shift_keep_case_metadata():
    config = json.loads((HERE / "config.json").read_text())
    archive, _, settings, _ = load_archive(ARCHIVE)
    data = archive.sort_values(["case_id", "cycle"]).head(60).reset_index(drop=True)
    f = apply_fbm(data, config, settings["reference_threshold"], settings["boundary_margin"])
    assert not f["maintenance_urgency_score"].equals(data["maintenance_urgency_score"])
    keys = ["record_id", "case_id", "seed", "split", "mixture", "shift", "cycle"]
    pd.testing.assert_frame_equal(f[keys], data[keys])
    updated = apply_shift(f, {"laser_power_w": 500})
    pd.testing.assert_frame_equal(updated.drop(columns="laser_power_w"), f.drop(columns="laser_power_w"))
    np.testing.assert_allclose(updated["laser_power_w"] - f["laser_power_w"], f["shift"].eq("ood") * 500)
    assert f["high_risk"].eq(f["maintenance_urgency_score"].ge(70)).all()
