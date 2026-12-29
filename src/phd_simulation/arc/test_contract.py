import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from .contract import FIELDS, SIGNALS, validate_signals
from .simulation import Cell, PROFILE
from .temporal import V1, segment, windows


@pytest.mark.parametrize("key", SIGNALS)
def test_contract_rejects_invalid_channels(key):
    s = Cell(11, False).signals()
    for bad in (float("nan"), -1):
        with pytest.raises(ValueError):
            validate_signals(s | {key: bad}, "IDLE")
    maximum = FIELDS[key][2]
    if maximum is not None:
        with pytest.raises(ValueError):
            validate_signals(s | {key: maximum + 1}, "IDLE")


def test_contract_rejects_inconsistent_signals():
    c = Cell(9, False)
    c.advance(0, 10)
    c.advance(0, 10)
    s = c.signals()
    for field in ("current_a", "voltage_v", "wire_m_min", "power_w", "welding", "arc_ok",
                  "welder_ready", "servo", "program", "tcp_x_mm"):
        with pytest.raises(ValueError):
            validate_signals(s | {field: 0}, c.state)
    for bad in (dict(power_w=1), dict(alarm_code=6502), dict(collision=1), dict(pieces=.5)):
        with pytest.raises(ValueError):
            validate_signals(s | bad, c.state)


def test_temporal_boundaries_and_original_rows():
    rows = pd.DataFrame(dict(time=np.arange(100, 202) / 100, program=1, mode=0, options=0,
                             A=140., V=20., m_min=7.))
    trace = windows(segment(rows).assign(file="f"))
    assert trace.used.tolist() == [True, False]
    assert trace.first_row.tolist() == [2, 102]
    rows.loc[10, "program"] = 2
    rows.loc[20, ["A", "V", "m_min"]] = 0.
    rows.loc[30, "time"] = 0
    rows = rows.drop(index=60)
    trace = windows(segment(rows).assign(file="f"))
    assert not trace.used.any()
    assert set(trace.phase) == {"idle_proxy", "welding_proxy", "time_unknown"}
    assert trace.segment.nunique() == 8


def test_frozen_inventory_and_seconds():
    assert PROFILE["source_inventory_sha256"] == hashlib.sha256(V1.read_bytes()).hexdigest()
    assert PROFILE["current_wire"]["v1_seconds"]["pearson"] == pytest.approx(
        json.loads(V1.read_text())["correlation"][1][2])
    assert PROFILE["seconds"] == 1064 and PROFILE["adjacent_pairs"] == 1019
