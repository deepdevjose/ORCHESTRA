"""Online forecast triage for ORCHESTRA-Aided. No future forecasts or outcome labels."""
from dataclasses import dataclass
from math import floor
from random import Random

MODES = ("selective", "random", "automatic", "all")


@dataclass(frozen=True)
class Routing:
    mode: str = "selective"
    budget: float = .25
    seed: int = 42
    allow_manual: bool = False

    def __post_init__(self):
        if self.mode not in MODES or not 0 <= self.budget <= 1 or self.seed < 0:
            raise ValueError("Invalid routing mode, budget or random seed")
        if self.allow_manual and self.mode == "automatic":
            raise ValueError("Manual overrides would invalidate the automatic control")


def priority(evidence):
    # Rank only actionable ambiguity. The tuple is ordered lexicographically.
    return ("unusual_signal" in evidence["flags"], len(evidence["flags"]),
            evidence["high_action"]-evidence["low_action"], evidence["radius"],
            evidence["urgency"])


class Router:
    def __init__(self, config):
        self.config = config
        self.rng = Random(config.seed)
        self.eligible = self.requested = 0

    def select(self, batch):
        """Compare with random selection of the same count on the current boundary."""
        self.eligible += len(batch)
        mode = self.config.mode
        flagged = [i for i in batch if batch[i]["flags"]]
        limit = floor(self.eligible*self.config.budget)
        count = min(len(flagged), max(0, limit-self.requested))
        if mode == "selective":
            selected = sorted(flagged, key=lambda i: priority(batch[i]), reverse=True)[:count]
        elif mode == "random":
            selected = self.rng.sample(list(batch), count)
        elif mode == "all":
            selected = list(batch)
        else:
            selected = []
        self.requested += len(selected)
        decisions = {}
        for i, evidence in batch.items():
            review = i in selected
            reason = mode
            if mode == "selective":
                reason = ("uncertain" if review else
                          "budget_limit" if evidence["flags"] else "clear")
            decisions[i] = dict(review=review, reason=reason, batch_size=len(batch),
                                batch_selected=len(selected), cap=limit if mode in ("selective","random") else None,
                                eligible=self.eligible, requested=self.requested)
        return decisions
