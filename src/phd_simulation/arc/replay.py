"""Paired, offline PPO actions with and without an actual operator score."""
import argparse
import json
from pathlib import Path

from .dashboard import VERSION
from .policy import vector


def evaluate(model, folder):
    decisions = changed = before_match = after_match = pauses = 0
    for path in sorted(folder.glob("P*.jsonl")):
        for line in path.read_text().splitlines():
            event = json.loads(line)
            if event.get("context", {}).get("version") != VERSION:
                raise ValueError(f"Expected an {VERSION} session")
            human = event["human"]
            row = event["before"][human["robot"]]
            if (human["consent"] is not True or human["human_cycle"] != row["cycle"]
                    or not human["human_review_available"] or human["human_decision_expired"]):
                raise ValueError("Invalid or stale review")
            before, after = [int(model.predict(vector(o), deterministic=True)[0])
                             for o in (row, row | human)]
            decisions += 1
            changed += before != after
            pauses += human["action"] == 5
            before_match += before == human["action"]
            after_match += after == human["action"]
    return dict(decisions=decisions, changed=changed, pauses_outside_ppo=pauses,
                matched_before=before_match, matched_after=after_match,
                status="paired_actions" if decisions else "no_arc_reviews")


if __name__ == "__main__":
    from stable_baselines3 import PPO

    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("--folder", type=Path, default=Path("data/arc_sessions") / VERSION)
    args = parser.parse_args()
    print(json.dumps(evaluate(PPO.load(args.model, device="cpu"), args.folder)))
