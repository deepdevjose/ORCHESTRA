"""Arc-v2 urgency intervals. Only the offline fit and audit read synthetic targets."""
from dataclasses import asdict, dataclass
from functools import lru_cache
from math import ceil, isfinite

import numpy as np
import xgboost

from .contract import SIGNALS, validate_signals
from .policy import PREDICTOR_CASES, features, fit_regressor, predictor, training_data
from ..review import action_from_urgency

CALIBRATION = range(11000, 11128)
CHECK_CASES = range(12000, 12128)
SEED = 7321
MEMBERS = 5
COVERAGE = .90
SUPPORT = ("current_a", "voltage_v", "wire_m_min", "deviation_mm", "service_age")
COLS = [SIGNALS.index(k) for k in SUPPORT]
Z_LIMIT = 3.5


@dataclass(frozen=True)
class Forecast:
    score: float
    radius: float
    spread: float
    max_z: float
    channel: str

    def __post_init__(self):
        if (not all(isfinite(v) and v >= 0 for v in (self.score, self.radius, self.spread, self.max_z))
                or self.score > 100 or self.channel not in SUPPORT):
            raise ValueError("Invalid forecast")

    def evidence(self, warning):
        # The observable warning is an action floor, not a second uncertainty estimate.
        lo, hi = max(0., self.score-self.radius), min(100., self.score+self.radius)
        urgency = max(self.score, warning)
        low_action = action_from_urgency(max(lo, warning))
        high_action = action_from_urgency(max(hi, warning))
        flags = []
        if self.max_z > Z_LIMIT:
            flags.append("unusual_signal")
        if low_action != high_action:
            flags.append("action_boundary")
        if action_from_urgency(urgency) != action_from_urgency(self.score):
            flags.append("warning_conflict")
        return dict(**asdict(self), lower=lo, upper=hi, warning=warning, urgency=urgency,
                    action=action_from_urgency(urgency), low_action=low_action,
                    high_action=high_action, flags=flags)


def one_per_machine(cases):
    """Sample one active state per synthetic history to avoid counting correlated polls."""
    x, y = training_data(cases)
    active = x[:, SIGNALS.index("welding")].reshape(len(cases), -1)
    rng = np.random.default_rng(SEED + cases.start)
    rows = [i*active.shape[1]+rng.choice(np.flatnonzero(mask)) for i, mask in enumerate(active)]
    return x[rows], y[rows]


class ArcEstimator:
    def __init__(self):
        self.point = predictor()
        x, y = training_data(PREDICTOR_CASES)
        active = x[x[:, SIGNALS.index("welding")]==1][:, COLS]
        self.mean, self.sd = active.mean(axis=0), active.std(axis=0)
        rng = np.random.default_rng(SEED)
        blocks = np.arange(len(x)).reshape(len(PREDICTOR_CASES), -1)
        self.members = []
        for _ in range(MEMBERS):
            rows = blocks[rng.integers(len(blocks), size=len(blocks))].ravel()
            self.members.append(fit_regressor(x[rows], y[rows]))
        cal, target = one_per_machine(CALIBRATION)
        pred, spread = self.predict_batch(cal)
        errors = np.abs(pred-target)/(1.+spread)
        self.q = float(np.sort(errors)[ceil((len(errors)+1)*COVERAGE)-1])

    def predict_batch(self, x):
        scores = np.clip(self.point.predict(x), 0, 100).astype(float)
        ensemble = np.clip([m.predict(x) for m in self.members], 0, 100)
        return scores, ensemble.std(axis=0, dtype=float)

    def __call__(self, signals):
        validate_signals(signals, "WELDING")
        x = np.asarray([features(signals)])
        pred, spread = self.predict_batch(x)
        z = np.abs((x[0, COLS]-self.mean)/self.sd)
        return Forecast(float(pred[0]), self.q*(1.+float(spread[0])), float(spread[0]),
                        float(z.max()), SUPPORT[int(z.argmax())])

    def manifest(self):
        return dict(method="arc-block-bootstrap-v1", xgboost=xgboost.__version__, numpy=np.__version__,
                    train=[min(PREDICTOR_CASES), max(PREDICTOR_CASES)],
                    calibration=[min(CALIBRATION), max(CALIBRATION)], seed=SEED, members=MEMBERS,
                    nominal=COVERAGE, quantile=self.q, support=list(SUPPORT), z_limit=Z_LIMIT,
                    center=self.mean.tolist(), scale=self.sd.tolist())


@lru_cache(maxsize=1)
def estimator():
    return ArcEstimator()


def check():
    """Independent reference check, without dashboard logs or human data."""
    model = estimator()
    x, y = one_per_machine(CHECK_CASES)
    pred, spread = model.predict_batch(x)
    radius = model.q*(1.+spread)
    errors = np.abs(pred-y)
    width = np.minimum(pred+radius, 100)-np.maximum(pred-radius, 0)
    return dict(model=model.manifest(), cases=[min(CHECK_CASES), max(CHECK_CASES)], n=len(y),
                mae=float(errors.mean()), coverage=float((errors<=radius).mean()), mean_width=float(width.mean()))


if __name__ == "__main__":
    import json
    print(json.dumps(check(), indent=2))
