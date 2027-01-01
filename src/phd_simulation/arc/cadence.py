"""Open-loop sampling comparison. Identical trajectories, no action feedback."""
import csv
import sys
from collections import Counter

from .shifts import Timing, cadence, quotas
from .simulation import Cell
from .policy import observe

SCHEDULES = {f"fixed_{n}": Timing(interval=n) for n in (1, 5, 10, 20)}
for n in (5, 10):
    SCHEDULES[f"adaptive_{n}"] = Timing(interval=n, adaptive=True)


def trajectory(seed, old, targets):
    cell = Cell(seed, old)
    for count in targets:
        target = cell.pieces + count
        while cell.pieces < target:
            out = cell.advance(4 if cell.alarm and not cell.remaining else 0, 10)
            if out["failure"]:
                yield "failure", None
            if out["produced"] and cell.pieces < target:
                yield "piece", observe(cell, 10)
        cell.state = "IDLE"
        yield "shift_end", None


def evaluate(trace, timing):
    stats = Counter()
    windows = (1, 5, 10, 20)
    score = None
    elapsed, since_alert = 0, max(windows)
    for event, row in trace:
        if event == "failure":
            stats["faults"] += 1
            for window in windows:
                stats[f"warned_{window}"] += int(since_alert < window)
        if event != "piece":
            elapsed, since_alert, score = 0, max(windows), None
            continue
        elapsed += 1
        since_alert += 1
        if elapsed < cadence(timing, row["warning"], score, row["production_load"]):
            continue
        elapsed = 0
        stats["requests"] += 1
        score = row["predicted_urgency"]
        if row["orchestra_urgency"] >= 35:
            stats["alerts"] += 1
            since_alert = 0
    return stats


METRICS = ["requests", "alerts", "faults", "warned_1", "warned_5", "warned_10", "warned_20"]


def compare():
    plan = quotas(5000, 2)
    for seed in range(501, 561, 10):
        traces = [list(trajectory(seed+i, i >= 3, [day[i] for day in plan])) for i in range(6)]
        for name, timing in SCHEDULES.items():
            stats = sum((evaluate(trace, timing) for trace in traces), Counter())
            yield dict(base_seed=seed, schedule=name, pieces=5000,
                       **{key: stats[key] for key in METRICS})


if __name__ == "__main__":
    writer = csv.DictWriter(sys.stdout, fieldnames=["base_seed", "schedule", "pieces", *METRICS],
                            lineterminator="\n")
    writer.writeheader()
    writer.writerows(compare())
