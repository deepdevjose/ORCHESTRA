"""Within-machine temporal diagnostics under a fixed continue-until-fault rule."""
import json

import pandas as pd

from ..simulator import generate_laser_dataset
from .simulation import Cell, PROFILE


def diagnostics(frame):
    prev = frame.groupby("case").power.shift()
    return dict(frames=len(frame), pairs=int(prev.notna().sum()), lag1=frame.power.corr(prev),
                p95_relative_change=(frame.power / prev - 1).abs().quantile(.95))


def validate():
    laser = generate_laser_dataset(n_cases=60, episode_length=64, seed=71)
    summary = {"laser": diagnostics(laser.rename(columns={"case_id": "case", "laser_power_w": "power"}))}
    rows = []
    for case in range(40000, 40060):
        cell = Cell(case, bool(case % 2))
        for _ in range(64):
            if cell.advance(0, 10)["failure"]:
                break
            s = cell.signals()
            if s["welding"]:
                rows.append(dict(case=case, old=cell.old, cycle=cell.cycle, power=s["power_w"], V=s["voltage_v"],
                                 A=s["current_a"], wire=s["wire_m_min"]))
    arc = pd.DataFrame(rows)
    summary["arc"] = diagnostics(arc)
    summary["arc"]["pieces_before_first_fault_or_end"] = {
        name: float(arc[arc.old == old].groupby("case").size().reindex(
            range(40000 + int(old), 40060, 2), fill_value=0).mean())
        for old, name in ((False, "new"), (True, "old"))
    }
    summary["arc"]["correlation_V_A_wire"] = arc[["V", "A", "wire"]].corr().values.tolist()
    early = arc[(~arc.old) & (arc.cycle <= 10)]
    summary["arc"]["early_new_rows"] = len(early)
    summary["arc"]["early_new_correlation_V_A_wire"] = early[["V", "A", "wire"]].corr().values.tolist()
    summary["auxiliary_correlation_V_A_wire"] = PROFILE["correlation"]
    return summary


if __name__ == "__main__":
    print(json.dumps(validate(), indent=2, allow_nan=False))
