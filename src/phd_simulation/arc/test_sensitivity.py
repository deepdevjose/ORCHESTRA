import json
import numpy as np
import pandas as pd
import pytest

from .profiles import ProfileCell, blocks, factors
from .sensitivity import CONFIG, cases, probe_bank, validate
from .simulation import Cell, COV, LAG
from .summarize import interval

CFG = json.loads(CONFIG.read_text())


def test_pairing_and_partitions():
    validate(CFG)
    for i in range(len(CFG["seeds"])):
        assert sum(n % 2 for n in cases(CFG, i)) * 2 == CFG["cases_per_seed"]
    with pytest.raises(ValueError, match="overlap"):
        validate(CFG | {"test_start": CFG["probe_start"]})
    with pytest.raises(ValueError, match="Incomplete"):
        interval(pd.Series([1., np.nan]))
    assert interval(pd.Series([1., 1.])) == {"mean": 1., "low": 1., "high": 1.}


def test_blocks_keep_joint_samples_and_gaps():
    windows = pd.DataFrame(dict(file=list("aabbbb"), segment=[1]*6, second=[1, 2, 1, 2, 3, 4],
                                used=[True]*4 + [False, True], V=20, A=150, m_min=range(1, 7)))
    pools, held = blocks(windows, 2)
    assert held == ["a"]
    assert [a[:, 2].tolist() for a in pools["train"]] == [[3, 4], [6]]
    assert pools["test"][0][:, 2].tolist() == [1, 2]
    cell = ProfileCell(7, True, name="empirical", config=CFG, horizon=4, runs=pools["test"])
    assert cell.signals()["current_a"] == 0
    cell.advance(0, 10)
    cell.advance(0, 10)
    assert cell.signals()["power_w"] == 3000


def test_stress_changes_only_wire_under_fixed_actions():
    controls = []
    for name, rho in CFG["stress_test"].items():
        initial, innovations = factors(rho)
        cov = initial @ initial.T
        assert cov[1, 2] / np.sqrt(cov[1, 1]*cov[2, 2]) == pytest.approx(rho)
        np.testing.assert_allclose(cov[0], COV[0])
        np.testing.assert_allclose(innovations @ innovations.T, cov - LAG @ cov @ LAG, atol=1e-10)
        controls.append(ProfileCell(31, True, name=name, config=CFG, horizon=64))
    with pytest.raises(ValueError):
        factors(.999)
    base = Cell(31, True)
    for _ in range(64):
        action = 4 if base.alarm else 0
        out = base.advance(action, 10)
        for c in controls:
            assert c.advance(action, 10) == out
            assert c.risk() == base.risk()
            assert c.rng.bit_generator.state == base.rng.bit_generator.state
            s = c.signals()
            for key, value in controls[0].signals().items():
                if key != "wire_m_min":
                    assert s[key] == pytest.approx(value)


def test_commands_and_probes():
    c = ProfileCell(41, True, name="mechanistic", config=CFG, horizon=64)
    assert not c.commands().any()
    c.advance(0, 10)
    c.advance(0, 10)
    assert (c.commands() > 0).all()
    assert c.signals()["voltage_v"] != c.commands()[0]
    bank = probe_bank(CFG)
    assert len(bank) == 5
    for values in bank.values():
        np.testing.assert_array_equal(values[:, 1:], bank["base"][:, 1:])
        assert np.all((values >= 0) & (values <= 1))
