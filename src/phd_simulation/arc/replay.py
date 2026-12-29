"""Paired, offline PPO actions with and without an actual operator score."""
import argparse
import json
from pathlib import Path

from .dashboard import Fleet, VERSION
from .shadow import load_model, shadow


def evaluate(model, folder):
    decisions = changed = before_match = after_match = pauses = 0
    for path in sorted(folder.glob("P*.jsonl")):
        with path.open() as stream:
            first = stream.readline()
        if not first:
            continue
        context = json.loads(first).get("context", {})
        if context.get("version") != VERSION or context.get("participant") != path.stem:
            raise ValueError(f"Expected an {VERSION} session matching its participant")
        # Reconstruct the entire sequence, including staffing and post-action states.
        fleet = Fleet(folder, path.stem, context["seed"], context["order"], context["audit"], model)
        for event in fleet.history:
            human = event["human"]
            row = event["before"][human["robot"]]
            pair = event.get("ppo_shadow")
            if pair is None:
                pair = shadow(model, row, human)["ppo_shadow"]
            before, after = pair
            decisions += 1
            changed += before != after
            pauses += human["action"] == 5
            before_match += before == human["action"]
            after_match += after == human["action"]
    return dict(decisions=decisions, changed=changed, pauses_outside_ppo=pauses,
                matched_before=before_match, matched_after=after_match,
                status="paired_actions" if decisions else "no_arc_reviews")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("--folder", type=Path, default=Path("data/arc_sessions") / VERSION)
    args = parser.parse_args()
    print(json.dumps(evaluate(load_model(args.model), args.folder)))
