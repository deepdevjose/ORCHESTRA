"""Train on separate synthetic machines and expose only current observable fields."""
from functools import lru_cache

import numpy as np
from xgboost import XGBRegressor

from orchestra_laser.decision import resolve_urgency
from ..review import action_from_urgency
from .simulation import Cell, POSITION, SIGNALS, STAFF


def features(signals):
    return [signals[key] for key in SIGNALS]


@lru_cache(maxsize=1)
def predictor():
    x, y = [], []
    for seed in range(10000, 10064):
        cell = Cell(seed, bool(seed % 2))
        for _ in range(80):
            x.append(features(cell.signals()))
            y.append(100. if cell.alarm else 100 * cell.risk())
            cell.advance(4 if cell.alarm else 2 if cell.rng.random() < .025 else 0, 10)
    model = XGBRegressor(n_estimators=45, max_depth=4, learning_rate=.12, n_jobs=1, random_state=7)
    return model.fit(np.asarray(x), np.asarray(y))


def observe(cell, available):
    signals = cell.signals()
    prediction = float(np.clip(predictor().predict(np.asarray([features(signals)]))[0], 0, 100))
    # An observable warning index, not a calibrated failure probability.
    warning = min(1., max(0., signals["deviation_mm"] / POSITION - 1) / 3)
    if signals["alarm_code"]:
        warning = 1.
    adjusted = max(prediction, 100 * warning)
    action = action_from_urgency(adjusted)
    if cell.remaining:
        action = 0
    elif signals["alarm_code"]:
        action = 4
    elif not signals["welding"]:
        action = 0
    return dict(cycle=cell.cycle, state=cell.state, cohort="vieja" if cell.old else "nueva",
                sensors=signals, production_load=cell.load, available=available,
                deferred_steps=cell.deferred, busy=cell.remaining, predicted_urgency=prediction,
                orchestra_urgency=adjusted, warning=warning, recommended_action=action,
                recommended_staff=STAFF[action])


def vector(row):
    urgency, _ = resolve_urgency(row)
    sensors = row["sensors"]
    return np.array([urgency / 100, row["warning"], row["production_load"], row["available"] / 10,
                     min(1., sensors["service_age"] / 100), min(1., row["deferred_steps"] / 100),
                     float(bool(sensors["alarm_code"])), sensors["welding"], row["busy"] / 3],
                    dtype=np.float32)
