"""Validate completed ORCHESTRA-Aided sessions and emit one CSV row per order."""
import argparse
import csv
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory

from .routing import Routing
from .shifts import ShiftFleet, Timing
from .simulation import VERSION

SCHEMA = "arc-v2.aided.1"


def summarize(path):
    with path.open(encoding="utf-8") as stream:
        order = json.loads(next(stream, "{}"))
        if order.get("schema") != SCHEMA:
            raise ValueError("different schema")
        rows = [json.loads(line) for line in stream]
    context = order["context"]
    config = context["routing"]

    def events(name):
        return [e for e in rows if e["event"] == name]

    complete = events("shift_complete")
    if (events("clock_error") or events("interrupted") or len(complete) != 2
            or len(events("shift_start")) != 2
            or [e["pieces"] for e in complete] != order["quotas"]):
        raise ValueError("incomplete or interrupted order")

    def index(name):
        records = events(name)
        indexed = {(r["ticket"]["id"] if name == "review_open" else r["ticket"]): r for r in records}
        if len(indexed) != len(records):
            raise ValueError(f"duplicate {name}")
        return indexed

    opened = index("review_open")
    closed = index("review_closed")
    answers = index("review_answer")
    auto = index("automatic_closed")
    routes = index("routing")
    dispatched = index("review_dispatch")
    selected = {key for key, r in routes.items() if r["review"]}
    if (opened.keys() != closed.keys() or index("automatic_open").keys() != auto.keys()
            or index("automatic_dispatch").keys() != auto.keys()
            or dispatched.keys() != {k for k,r in closed.items() if r["status"] in ("executed","blocked")}
            or selected != {k for k, r in opened.items() if r["ticket"]["reason"] == "prediction"}
            or not (routes.keys()-selected) <= auto.keys()
            or answers.keys() != {k for k,r in closed.items() if r["responded"]}
            or len(events("prediction")) != len(routes)+len(events("routing_skipped"))):
        raise ValueError("unmatched decision events")
    for key, start in opened.items():
        end = closed[key]
        answer = answers.get(key)
        expected = answer["human"]["action"] if answer else start["ticket"]["action"]
        if (start["robot"] != end["robot"] or (answer and answer["robot"] != start["robot"])
                or (end["status"] == "executed" and expected != end["outcome"]["executed_action"])):
            raise ValueError("inconsistent review outcome")
    waits = []
    for k in selected & answers.keys():
        elapsed = (datetime.fromisoformat(answers[k]["human"]["timestamp"])
                   - datetime.fromisoformat(opened[k]["timestamp"])).total_seconds()
        waits.append(elapsed)
    steps = events("step")
    counts = Counter()
    crew = Counter()
    for e in steps:
        outcome = e["outcome"]
        counts["produced"] += outcome["produced"]
        counts["downtime"] += outcome["downtime"]
        counts["failures"] += int(outcome["failure"])
        counts[outcome["executed_action"]] += 1
        crew[e["slot"]] += outcome["crew_used"]
    if (counts["produced"] != context["order"] or counts["produced"]+counts["downtime"] != len(steps)
            or max(crew.values()) > 10):
        raise ValueError("invalid step totals")
    return order, dict(session=path.stem, participant=context["participant"], seed=order["seed"],
                       recording_consent=events("shift_start")[0].get("consent", False),
                       mode=config["mode"], review_cap=config["budget"] if config["mode"] in ("random","selective") else "",
                       routing_seed=config["seed"], manual_enabled=config["allow_manual"], audit=context["audit"],
                       **order["timing"], pieces=counts["produced"], failures=counts["failures"],
                       downtime=counts["downtime"], staff_steps=sum(crew.values()),
                       inspections=counts[1], preventive=counts[2], major=counts[3], urgent=counts[4],
                       pauses=counts[5], seconds=round(sum(r["elapsed_seconds"] for r in complete), 2),
                       forecasts=len(events("prediction")), eligible=len(routes), requested=len(selected),
                       ambiguous=sum(bool(r["evidence"]["flags"]) for r in routes.values()),
                       mixed_batches=len({r["slot"] for r in routes.values()
                                          if 0 < r["batch_selected"] < r["batch_size"]}),
                       answered=len(waits), executed_answers=sum(closed[k]["status"] == "executed"
                                                                 for k in selected & answers.keys()),
                       timeouts=sum(r["source"] == "timeout" for r in closed.values()),
                       superseded=sum(r["status"] in ("quota","alarm") for r in closed.values()),
                       manual_requests=len(opened)-len(selected),
                       median_seconds=round(median(waits), 3) if waits else "",
                       blocked=sum(r["status"] == "blocked" for r in [*auto.values(), *closed.values()]),
                       forecast_errors=len(events("prediction_error")),
                       automatic_orders=len(auto))


def automatic_reference(order):
    """Paired, zero-compute-latency control. Never supply participant actions."""
    now = 0.
    context = order["context"]
    if context["version"] != VERSION:
        raise ValueError("incompatible environment")
    with TemporaryDirectory() as tmp:
        f = ShiftFleet(Path(tmp), "P00", order=context["order"], seed=order["seed"], audit=context["audit"],
                       timing=Timing(**order["timing"]), routing=Routing("automatic"), clock=lambda: now)
        try:
            if f.plan != order["quotas"] or f.infer.manifest() != order["estimator"]:
                raise ValueError("incompatible quotas or estimator")
            f.start(manual=True)
            while f.status == "running":
                if f.slot > 20*(context["order"]+10):
                    raise RuntimeError("automatic control did not finish")
                now += f.next_delay()
                f.tick()
                for item in f.pending:
                    if item:
                        item[0].result(timeout=10)
        finally:
            f.close()
        return summarize(f.path)[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path("data/arc_sessions")/VERSION/"shifts")
    parser.add_argument("--paired-auto", action="store_true", help="Add synthetic controls and signed differences")
    args = parser.parse_args()
    writer = None
    for path in sorted(args.folder.glob("*.jsonl")):
        try:
            order, row = summarize(path)
        except (ValueError, KeyError, TypeError) as exc:
            print(f"Skipping {path.name} ({exc})", file=sys.stderr)
            continue
        if args.paired_auto:
            baseline = automatic_reference(order)
            for field in ("failures", "downtime", "staff_steps", "urgent", "requested"):
                row["auto_"+field] = baseline[field]
                row["delta_"+field] = row[field]-baseline[field]
        if writer is None:
            writer = csv.DictWriter(sys.stdout, fieldnames=list(row))
            writer.writeheader()
        writer.writerow(row)
    if writer is None:
        parser.error("No complete aided sessions found")


if __name__ == "__main__":
    main()
