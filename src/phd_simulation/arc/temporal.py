"""Rebuild the arc-v2 auxiliary profile without joining discontinuous runs."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .profile import sheet

V1 = Path(__file__).with_name("profile.json")
CHANNELS = ["V", "A", "m_min"]
KEYS = ["file", "segment"]
HEADERS = ["Time (s)", "Status", "Mode", "Options", "Voltage (V)", "Current (A)",
           "Wire Speed (m/min)", "Program"]


def segment(frame):
    """Keep original sheet order. One file per call. Activity is a proxy."""
    x = frame.copy().reset_index(drop=True)
    if not np.isfinite(x.to_numpy()).all():
        raise ValueError("Missing/non-finite log field")
    x["row"] = x.index + 2
    x["tick"] = np.rint(x.time * 100).astype(int)
    if not np.allclose(x.tick / 100, x.time, rtol=0, atol=1e-7):
        raise ValueError("Unexpected time grid")
    x["phase"] = np.select(
        [x.time <= 0, x[CHANNELS].gt(0).all(axis=1), x[CHANNELS].eq(0).all(axis=1)],
        ["time_unknown", "welding_proxy", "idle_proxy"], default="mixed")
    boundaries = x[["program", "mode", "options", "phase"]].ne(
        x[["program", "mode", "options", "phase"]].shift()).any(axis=1)
    x["segment"] = (boundaries | ~x.tick.diff().isin([0, 1])).cumsum()
    x["second"] = x.tick // 100
    return x


def windows(x):
    keys = [*KEYS, "second"]
    group = x.groupby(keys)
    trace = group.agg(phase=("phase", "first"), program=("program", "first"), mode=("mode", "first"),
                      options=("options", "first"), first_row=("row", "min"), last_row=("row", "max"),
                      t0=("time", "first"), t1=("time", "last"), ticks=("tick", "nunique"))
    # Equal weight per distinct timestamp, even when there are repeated samples.
    ticks = x.groupby(keys + ["tick"])[CHANNELS].mean()
    trace = trace.join(ticks.groupby(level=keys).mean()).reset_index()
    trace["used"] = trace.phase.eq("welding_proxy") & trace.ticks.eq(100)
    return trace


def association(frame):
    demeaned = frame[CHANNELS] - frame.groupby("file")[CHANNELS].transform("mean")
    return dict(n=len(frame), pearson=frame.A.corr(frame.m_min),
                within_file=demeaned.A.corr(demeaned.m_min))


def build(root, output=None):
    previous = json.loads(V1.read_text())
    records = []
    for name, item in previous["files"].items():
        path, = root.glob("*/" + name)
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]:
                raise ValueError(f"Input differs from v1 inventory: {name}")
        if not name.startswith("welding_log_") or "duplicate_of" in item:
            continue
        rows = sheet(path, "ABCDEFGZ", 1)
        if next(rows) != HEADERS:
            raise ValueError(name)
        values = pd.DataFrame(np.array(list(rows), float),
                              columns=["time", "status", "mode", "options", *CHANNELS, "program"])
        records.append(segment(values).assign(file=name))
    all_rows = pd.concat(records, ignore_index=True)
    active = all_rows[all_rows.phase == "welding_proxy"]
    ticks = active.groupby(["file", "tick"])[CHANNELS].mean().reset_index()
    pooled = ticks.groupby(["file", ticks.tick // 100])[CHANNELS].mean().reset_index()
    trace = windows(all_rows)
    if output:
        trace.to_csv(output, index=False, mode="x")
    complete = trace[trace.used]
    groups = complete.groupby(KEYS)
    pairs = groups.second.diff().eq(1)
    lag = complete[CHANNELS].corrwith(groups[CHANNELS].shift().where(pairs, axis=0))
    return dict(source_inventory_sha256=hashlib.sha256(V1.read_bytes()).hexdigest(),
                nist_delta_mm=previous["nist_delta_mm"], files=len(records), rows=len(all_rows),
                phases=all_rows.phase.value_counts().to_dict(),
                observed_program_mode_options=active[["program", "mode", "options"]].drop_duplicates().values.tolist(),
                active_segments=len(active[KEYS].drop_duplicates()), seconds=len(complete),
                adjacent_pairs=int(pairs.sum()), mean=complete[CHANNELS].mean().tolist(),
                covariance=complete[CHANNELS].cov().values.tolist(),
                correlation=complete[CHANNELS].corr().values.tolist(), lag1=lag.tolist(),
                current_wire=dict(active_rows=association(active), timestamps=association(ticks),
                                  v1_seconds=association(pooled), complete=association(complete)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--windows", type=Path, help="New CSV for all traceable windows")
    args = parser.parse_args()
    print(json.dumps(build(Path("data"), args.windows), indent=2, allow_nan=False))
