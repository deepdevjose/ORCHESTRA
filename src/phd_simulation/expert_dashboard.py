"""Local dashboard where a human expert chooses maintenance actions, cycle by cycle.

Only information an operator could observe is sent to the browser. Latent urgency,
hazard, residual risk and failure flags are never shown or recorded as inputs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pandas as pd

from .config import SimulationConfig
from .environment import LaserWeldingSchedulingEnv
from .expert_policy import WearTracker, load_cases
from .schema import ACTION_NAMES, FEATURE_COLUMNS

PAGE = Path(__file__).with_name("expert_dashboard.html")
PARTICIPANT = re.compile(r"P\d{2,3}")


def select_cases(rows: pd.DataFrame, count: int, seed: int) -> list[str]:
    """Take alternating ID and OOD cases so every participant judges the same set."""
    rng = np.random.default_rng(seed)
    pools = [list(rng.permutation(rows.loc[rows["split"] == split, "case_id"].unique())) for split in ("test", "ood")]
    mixed = [str(case) for pair in zip(*pools) for case in pair]
    return mixed[:count]


class ExpertSession:
    """One participant's progress; rebuilt from the decision log after a restart."""

    def __init__(self, rows: pd.DataFrame, cases: list[str], participant: str, folder: Path):
        if not PARTICIPANT.fullmatch(participant):
            raise ValueError("Use an anonymous participant code such as P01, never a name.")
        config = SimulationConfig()
        self.participant = participant
        self.path = folder / f"{participant}.jsonl"
        self.env = LaserWeldingSchedulingEnv(rows[rows["case_id"].isin(cases)], config.reward_weights, config.episode_length)
        order_seed = int(hashlib.sha256(participant.encode()).hexdigest()[:8], 16)
        self.cases = [str(case) for case in np.random.default_rng(order_seed).permutation(cases)]
        self.case_index = 0
        self._start_case()
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                record = json.loads(line)
                if self.done or (record["case_id"], record["cycle"]) != self._position():
                    raise ValueError(f"{self.path} belongs to a different set of cases; use another folder.")
                self._advance(record["action"])

    @property
    def done(self) -> bool:
        return self.case_index >= len(self.cases)

    def _start_case(self) -> None:
        self.tracker = WearTracker()
        self.history: list[dict[str, float]] = []
        if not self.done:
            self.env.reset(case_id=self.cases[self.case_index])

    def _position(self) -> tuple[str, int]:
        return self.cases[self.case_index], int(self.env.current_row()["cycle"])

    def observation(self) -> dict[str, object]:
        """Explicit whitelist of what the expert may see."""
        row = self.env.current_row()
        case_id, cycle = self._position()
        return {
            "case_id": case_id,
            "cycle": cycle,
            "predicted_urgency": float(row["predicted_urgency"]),
            "uncertainty": float(row["uncertainty"]),
            "production_load": float(row["production_load"]),
            "resource_availability": float(row["resource_availability"]),
            **vars(self.tracker),
            "sensors": {name: float(row[name]) for name in FEATURE_COLUMNS},
        }

    def view(self) -> dict[str, object]:
        if self.done:
            return {"done": True, "participant": self.participant, "cases": len(self.cases)}
        return {
            "done": False, "participant": self.participant, "case_number": self.case_index + 1,
            "cases": len(self.cases), "cycles": self.env.episode_length,
            "observation": self.observation(), "history": self.history,
        }

    def _advance(self, action: int) -> None:
        estimate = float(self.env.current_row()["predicted_urgency"])
        _, _, finished, info = self.env.step(action)
        self.tracker.update(action, info["resource_blocked"])
        self.history.append({"action": action, "predicted_urgency": estimate, "blocked": info["resource_blocked"]})
        if finished:
            self.case_index += 1
            self._start_case()

    def decide(self, action: int, case_id: str, cycle: int, elapsed_ms: int) -> None:
        if action not in ACTION_NAMES:
            raise ValueError("Unknown action.")
        if self.done or (case_id, cycle) != self._position():
            raise ValueError("This decision no longer matches the current cycle; reload the page.")
        observation = self.observation()
        sensors = observation.pop("sensors")
        record = {
            "participant": self.participant, **observation, **sensors, "action": action,
            "elapsed_ms": int(elapsed_ms), "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
        self._advance(action)


def make_server(rows: pd.DataFrame, cases: list[str], folder: Path, port: int) -> ThreadingHTTPServer:
    sessions: dict[str, ExpertSession] = {}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("content-type", content_type)
            self.send_header("content-length", str(len(body)))
            self.send_header("cache-control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/":
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self) -> None:  # noqa: N802
            try:
                # Requiring JSON keeps other web pages from posting decisions to this local server.
                if self.headers.get("content-type", "").split(";")[0] != "application/json":
                    raise ValueError("Send JSON.")
                payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
                with lock:
                    participant = str(payload["participant"])
                    if self.path == "/api/start":
                        if payload.get("consent") is not True:
                            raise ValueError("Signed informed consent is required before starting.")
                        sessions[participant] = ExpertSession(rows, cases, participant, folder)
                    elif self.path == "/api/decide" and participant in sessions:
                        sessions[participant].decide(
                            int(payload["action"]), str(payload["case_id"]), int(payload["cycle"]), int(payload["elapsed_ms"]))
                    else:
                        raise ValueError("Start the session first.")
                    view = sessions[participant].view()
                self._send(200, json.dumps(view).encode(), "application/json")
            except (KeyError, TypeError, ValueError) as error:
                self._send(422, json.dumps({"error": str(error)}).encode(), "application/json")

        def log_message(self, format: str, *args: object) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--cases", type=int, default=4, help="Cases per participant; each has 40 decisions")
    parser.add_argument("--seed", type=int, default=301, help="Case seed, separate from the evaluation seeds")
    parser.add_argument("--sessions", type=Path, default=Path("data/expert_sessions"))
    args = parser.parse_args()
    print("Preparing cases and the predictor...")
    rows = load_cases(args.seed)
    server = make_server(rows, select_cases(rows, args.cases, args.seed), args.sessions, args.port)
    print(f"Expert dashboard: http://127.0.0.1:{args.port}  (Ctrl+C to stop; progress is saved)")
    server.serve_forever()


if __name__ == "__main__":
    main()
