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
from .expert_policy import DATA_MODEL, WearTracker, load_cases_with_predictor
from .prediction import FittedPredictor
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

    def __init__(
        self,
        rows: pd.DataFrame,
        cases: list[str],
        participant: str,
        folder: Path,
        predictor: FittedPredictor,
    ):
        if not PARTICIPANT.fullmatch(participant):
            raise ValueError("Use an anonymous participant code such as P01, never a name.")
        config = SimulationConfig()
        self.participant = participant
        self.path = folder / f"{participant}.jsonl"
        self.predictor = predictor
        self.env = LaserWeldingSchedulingEnv(
            rows[rows["case_id"].isin(cases)], config.reward_weights, config.episode_length, resource_stock=True)
        order_seed = int(hashlib.sha256(participant.encode()).hexdigest()[:8], 16)
        self.cases = [str(case) for case in np.random.default_rng(order_seed).permutation(cases)]
        self.case_index = 0
        self._start_case()
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                record = json.loads(line)
                if (record.get("data_model") != DATA_MODEL or self.done
                        or (record["case_id"], record["cycle"]) != self._position()):
                    raise ValueError(f"{self.path} was recorded with different cases or data; move it elsewhere.")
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
            "cycles_to_delivery": self.env.stock.cycles_to_delivery,
            "refilling": self.env.stock.refilling,
            **vars(self.tracker),
            "sensors": {name: float(row[name]) for name in FEATURE_COLUMNS},
        }

    def view(self) -> dict[str, object]:
        if self.done:
            return {"done": True, "participant": self.participant, "cases": len(self.cases)}
        seen = self.env.case_frame.iloc[: self.env.current_step + 1]
        return {
            "done": False, "participant": self.participant, "case_number": self.case_index + 1,
            "cases": len(self.cases), "cycles": self.env.episode_length,
            "observation": self.observation(), "history": self.history,
            "trends": {name: [float(value) for value in seen[name]] for name in FEATURE_COLUMNS},
        }

    def _advance(self, action: int) -> None:
        cycle = int(self.env.current_row()["cycle"])
        estimate = float(self.env.current_row()["predicted_urgency"])
        _, _, finished, info = self.env.step(action)
        if action >= 2:
            completion = 0.55 if info["resource_blocked"] else 1.0
            self._apply_maintenance_response(action, cycle, completion)
        self.tracker.update(action, info["resource_blocked"])
        self.history.append({"action": action, "predicted_urgency": estimate, "blocked": info["resource_blocked"]})
        if finished:
            self.case_index += 1
            self._start_case()

    def _apply_maintenance_response(self, action: int, cycle: int, completion: float) -> None:
        """Repair optics on maintenance and recalibrate focus on major/urgent work."""
        future = self.env.case_frame.loc[self.env.case_frame["cycle"] > cycle].copy()
        if future.empty:
            return

        indices = future.index
        elapsed = future["cycle"].to_numpy(dtype=float) - cycle
        health = future["latent_health"].to_numpy(dtype=float)
        lens_before = future["lens_contamination_level"].to_numpy(dtype=float)
        lens_floor = np.minimum(lens_before, 0.08 + 0.12 * health)
        lens_residual = np.minimum(
            1.0,
            1.0 - completion * (1.0 - {2: 0.35, 3: 0.15, 4: 0.05}[action]) + 0.012 * elapsed,
        )
        lens_after = lens_floor + (lens_before - lens_floor) * lens_residual
        lens_reduction = np.maximum(lens_before - lens_after, 0.0)
        self.env.case_frame.loc[indices, "lens_contamination_level"] = lens_after
        self.env.case_frame.loc[indices, "time_since_lens_cleaning_h"] = elapsed

        focal_reduction = np.zeros(len(future), dtype=float)
        if action >= 3:
            focal_before = future["focal_position_error_mm"].to_numpy(dtype=float)
            speed = future["welding_speed_mm_s"].to_numpy(dtype=float)
            focal_floor = np.minimum(focal_before, 0.06 + 0.10 * health + 0.004 * np.maximum(speed - 35, 0))
            focal_residual = np.minimum(
                1.0,
                1.0 - completion * (1.0 - {3: 0.30, 4: 0.08}[action]) + 0.015 * elapsed,
            )
            focal_after = focal_floor + (focal_before - focal_floor) * focal_residual
            focal_reduction = np.maximum(focal_before - focal_after, 0.0)
            self.env.case_frame.loc[indices, "focal_position_error_mm"] = focal_after
            self.env.case_frame.loc[indices, "bead_width_mm"] = np.clip(
                future["bead_width_mm"].to_numpy(dtype=float) - (0.25 / 0.42) * focal_reduction, 0.8, 4.2)

        # Preserve the linked optical and quality signals from the simulator's sensor equations.
        self.env.case_frame.loc[indices, "back_reflection_intensity"] = np.clip(
            future["back_reflection_intensity"].to_numpy(dtype=float)
            - (0.25 / 0.48) * lens_reduction
            - (0.16 / 0.42) * focal_reduction,
            0,
            1,
        )
        self.env.case_frame.loc[indices, "plume_intensity"] = np.clip(
            future["plume_intensity"].to_numpy(dtype=float) - (0.12 / 0.48) * lens_reduction, 0, 1)
        visual_reduction = (18.0 / 0.48) * lens_reduction + (22.0 / 0.42) * focal_reduction
        visual_after = np.clip(future["visual_defect_score"].to_numpy(dtype=float) - visual_reduction, 0, 100)
        self.env.case_frame.loc[indices, "visual_defect_score"] = visual_after

        # Invert the simulator's urgency sigmoid to remove only the repaired fault contribution.
        urgency = np.clip(future["maintenance_urgency_score"].to_numpy(dtype=float) / 100.0, 1e-6, 1 - 1e-6)
        hazard = 0.43 + np.log(urgency / (1 - urgency)) / 5.8
        hazard -= (0.08 / 0.48) * lens_reduction + (0.12 / 0.42) * focal_reduction
        hazard = np.clip(hazard, 0, 1.5)
        urgency_after = 100.0 / (1.0 + np.exp(-5.8 * (hazard - 0.43)))
        self.env.case_frame.loc[indices, "maintenance_urgency_score"] = urgency_after
        self.env.case_frame.loc[indices, "maintenance_label"] = np.where(
            urgency_after > 70, "high", np.where(urgency_after > 40, "medium", "low"))
        self.env.case_frame.loc[indices, "failure_hazard"] = 1.0 / (1.0 + np.exp(-7.0 * (hazard - 0.72)))
        self.env.case_frame.loc[indices, "process_instability_score"] = np.clip(
            100.0 * (0.70 * hazard + 0.30 * np.clip(visual_after / 100.0, 0, 1)), 0, 100)

        updated = self.env.case_frame.loc[indices]
        predictions = self.predictor.predict(updated)
        self.env.case_frame.loc[indices, "predicted_urgency"] = predictions
        self.env.case_frame.loc[indices, "uncertainty"] = self.predictor.uncertainty(updated, predictions)
        if "orchestra_urgency" in self.env.case_frame:
            self.env.case_frame.loc[indices, "orchestra_urgency"] = predictions

    def decide(self, action: int, case_id: str, cycle: int, elapsed_ms: int) -> None:
        if action not in ACTION_NAMES:
            raise ValueError("Unknown action.")
        if self.done or (case_id, cycle) != self._position():
            raise ValueError("This decision no longer matches the current cycle; reload the page.")
        observation = self.observation()
        sensors = observation.pop("sensors")
        record = {
            "participant": self.participant, "data_model": DATA_MODEL, **observation, **sensors, "action": action,
            "elapsed_ms": int(elapsed_ms), "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
        self._advance(action)


def make_server(
    rows: pd.DataFrame,
    cases: list[str],
    folder: Path,
    port: int,
    predictor: FittedPredictor,
) -> ThreadingHTTPServer:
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
                        sessions[participant] = ExpertSession(rows, cases, participant, folder, predictor)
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
    parser.add_argument("--sessions", type=Path, default=Path("data/expert_sessions"),
                        help="Folder for decision logs; use a fresh folder after simulation model changes")
    args = parser.parse_args()
    print("Preparing cases and the predictor...")
    rows, predictor = load_cases_with_predictor(args.seed)
    server = make_server(rows, select_cases(rows, args.cases, args.seed), args.sessions, args.port, predictor)
    print(f"Expert dashboard: http://127.0.0.1:{args.port}  (Ctrl+C to stop; progress is saved)")
    server.serve_forever()


if __name__ == "__main__":
    main()
