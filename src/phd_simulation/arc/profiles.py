"""Measurement-only variants. Never consume the plant's random stream."""
import numpy as np

from .simulation import COV, LAG, MEAN, Cell
from .temporal import CHANNELS, KEYS


def blocks(windows, stride):
    """Keep entire source files on one side of direct empirical replay."""
    active = windows[windows.used].sort_values(KEYS + ["second"])
    if stride < 2 or active.duplicated(KEYS + ["second"]).any():
        raise ValueError("Invalid window partition")
    held = set(sorted(active.file.unique())[::stride])
    pools = {}
    for name, part in active.groupby(active.file.isin(held)):
        runs = []
        for _, group in part.groupby(KEYS):
            for _, run in group.groupby(group.second.diff().ne(1).cumsum()):
                runs.append(run[CHANNELS].to_numpy())
        pools["test" if name else "train"] = runs
    if set(pools) != {"train", "test"}:
        raise ValueError("Both empirical partitions are required")
    return pools, sorted(held)


def factors(rho):
    """Target stationary residual correlation, holding both voltage covariances fixed."""
    cov = COV.copy()
    cov[1, 2] = cov[2, 1] = rho * np.sqrt(cov[1, 1] * cov[2, 2])
    try:
        return np.linalg.cholesky(cov), np.linalg.cholesky(cov - LAG @ cov @ LAG)
    except np.linalg.LinAlgError as exc:
        raise ValueError(f"Infeasible current/wire residual correlation {rho}") from exc


def replay_blocks(rng, runs, length):
    chunks = []
    remaining = length
    while remaining > 0:
        run = runs[rng.integers(len(runs))]
        chunks.append(run)
        remaining -= len(run)
    return np.concatenate(chunks)[:length]


class ProfileCell(Cell):
    def __init__(self, seed, old, *, name, config, horizon, runs=None):
        super().__init__(seed, old)
        self.name = name
        rng = np.random.default_rng([config["signal_seed"], seed])
        if name == "empirical":
            self.samples = replay_blocks(rng, runs, horizon + 1)
        elif name == "mechanistic":
            self.feedback = config[name]["voltage_feedback"]
            if not 0 <= self.feedback <= 1:
                raise ValueError("Invalid voltage feedback")
        else:
            initial, innovation = factors(config["stress_test"][name])
            draws = rng.normal(size=(horizon + 1, 3))
            self.samples = np.empty_like(draws)
            self.samples[0] = initial @ draws[0]
            for i in range(1, horizon + 1):
                self.samples[i] = LAG @ self.samples[i-1] + innovation @ draws[i]

    def commands(self):
        """Synthetic voltage, current and wire setpoints, unavailable to the actor."""
        if self.state not in ("WELDING", "HIGH_LOAD"):
            return np.zeros(3)
        return MEAN + np.array([.5, 8., .6]) * (self.load - .7)

    def process(self, drift):
        if self.name == "empirical":
            return self.samples[self.cycle]
        if self.name == "mechanistic":
            # Partial power regulation around the v2 load command; an unvalidated hypothesis.
            v_cmd, i_cmd, wire_cmd = self.commands()
            v_meas = v_cmd + self.noise[0] + 2 * drift
            i_ref = i_cmd * (1 + self.feedback * (v_cmd / max(v_meas, 1.) - 1))
            return np.array([v_meas, i_ref + self.noise[1] + 32 * drift,
                             wire_cmd + self.noise[2] - 2 * drift])
        return self.commands() + self.samples[self.cycle] + np.array([2., 32., -2.]) * drift
