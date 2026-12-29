"""Synthetic operating cycles. See README.md for sources and assumptions."""
import json
from pathlib import Path

import numpy as np

from orchestra_laser.failure_criterion import is_failure_candidate
from .contract import ACTIVE, SIGNALS, validate_signals

VERSION = "arc-v2"
PROFILE_PATH = Path(__file__).with_name("profile_v2.json")
PROFILE = json.loads(PROFILE_PATH.read_text())
MEAN = np.array(PROFILE["mean"])
COV = np.array(PROFILE["covariance"])
LAG = np.diag(PROFILE["lag1"])
# Stationary AR(1) innovations preserve cross-channel covariance.
INNOVATION = np.linalg.cholesky(COV - LAG @ COV @ LAG)
POSITION = float(np.median(PROFILE["nist_delta_mm"]))
ACTIONS = ("Continuar", "Inspección", "Preventivo", "Mayor", "Urgente", "Pausar")
STAFF = (0, 1, 2, 2, 3, 0)
DURATION = (0, 1, 1, 2, 3, 1)


class Cell:
    """One independent machine. Only signals() and context are visible to the actor."""

    def __init__(self, seed, old):
        self.rng = np.random.default_rng(seed)
        self.old = old
        self.wear = self.rng.uniform(.46, .69) if old else self.rng.uniform(.01, .06)
        self.noise = self.rng.multivariate_normal(np.zeros(3), COV)
        self.load = self.rng.uniform(.4, .95)
        self.cycle = self.pieces = self.age = self.deferred = 0
        self.state = "IDLE"
        self.remaining = self.assigned = self.alarm = self.job = 0
        self.position_noise = 0.

    def risk(self):
        """Internal synthetic residual risk index. Never transmit to the policy."""
        return min(1., self.wear ** 2 + .10 * self.load + .003 * self.deferred)

    def process(self, drift):
        """Active V, A and m/min. Sensitivity runs vary only this measurement layer."""
        shift = np.array([2., 32., -2.]) * drift
        load_effect = np.array([.5, 8., .6]) * (self.load - .7)
        return MEAN + self.noise + shift + load_effect

    def signals(self):
        active = self.state in ACTIVE
        ready = self.state == "READY"
        drift = max(0., self.wear - .25) ** 2
        volts, amps, wire = np.zeros(3)
        if active:
            volts, amps, wire = np.clip(self.process(drift), 0., [51., 510., 25.5])
        deviation = POSITION * max(0., 1 + 6 * drift + self.position_noise) if active or ready else 0.
        values = (float(amps), float(volts), float(wire), int(active), int(active),
                  int(self.alarm == 6500), int(ready), int(active or ready),
                  int(self.alarm == 6501), self.alarm, 2 if active or ready else int(self.state == "RECOVERY"),
                  2 if active else int(self.state in ("PAUSED", "READY")),
                  (self.pieces % 10) * 10. + deviation, deviation, float(volts * amps), self.pieces, self.age)
        signals = dict(zip(SIGNALS, values, strict=True))
        validate_signals(signals, self.state)
        return signals

    def advance(self, action, available, requested=None):
        """Resolve a single production opportunity. A fault latches until serviced."""
        if action not in range(len(ACTIONS)) or available < 0:
            raise ValueError("Invalid action or staffing")
        needed = STAFF[action] if requested is None else requested
        if not STAFF[action] <= needed <= 10 or (not STAFF[action] and needed):
            raise ValueError("Invalid crew size")
        blocked = needed > available or self.remaining > 0 or (self.alarm and action not in (3, 4))
        executed = None if blocked else action
        staff = 0 if blocked else needed
        noise = self.rng.standard_normal(3)
        event = self.rng.random()
        self.position_noise = .8 * self.position_noise + self.rng.normal(0, .06)
        self.noise = LAG @ self.noise + INNOVATION @ noise
        self.load = float(np.clip(.93 * self.load + .07 * .7 + self.rng.normal(0, .04), .25, 1))
        self.cycle += 1
        self.age += 1
        produced = failure = False
        if executed in (1, 2, 3, 4, 5):
            self.job, self.remaining, self.assigned = action, DURATION[action], staff
            self.state = ("PAUSED" if action == 5 else "INSPECTION" if action == 1 else "MAINTENANCE")
        crew_used = self.assigned
        if self.remaining:
            self.remaining -= 1
            if not self.remaining:
                if self.job in (2, 3, 4):
                    floor = .22 if self.old else .02
                    self.wear = floor + (self.wear - floor) * {2: .55, 3: .25, 4: .08}[self.job]
                    self.age = self.deferred = self.alarm = 0
                    self.state = "RECOVERY"
                self.assigned = self.job = 0
        elif self.alarm:
            self.state = "COLLISION" if self.alarm == 6500 else "ALARM"
        elif blocked:
            self.state = "PAUSED"
            self.deferred += 1
        elif self.state not in ACTIVE | {"READY"}:
            self.state = "READY"
        else:
            self.deferred += 1
            self.wear = min(1., self.wear + (.006 + .012 * self.load) * (1.3 if self.old else 1))
            failure = is_failure_candidate(self.risk())
            if event < .004 or failure:
                self.alarm = 6500 if event < .002 else 6501 if event < .004 else 6502
                self.state = "COLLISION" if self.alarm == 6500 else "ALARM"
                failure = True
            else:
                self.state = "HIGH_LOAD" if self.load >= .8 else "WELDING"
                self.pieces += 1
                produced = True
        return dict(executed_action=executed, blocked=bool(blocked), crew_used=crew_used,
                    failure=failure, produced=int(produced), downtime=int(not produced),
                    state=self.state, alarm_code=self.alarm, pieces=self.pieces)
