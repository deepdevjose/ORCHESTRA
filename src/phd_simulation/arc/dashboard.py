"""Local single-operator shift dashboard and historical step-mode replay."""
import argparse
import copy
import json
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from orchestra_laser.decision import resolve_urgency
from .policy import observe
from .shadow import assessment, load_model, shadow
from .contract import LABELS
from .twin import assembly, MESHES
from .simulation import ACTIONS, STAFF, VERSION, Cell

PAGE = Path(__file__).with_name("dashboard.html")


class Fleet:
    def __init__(self, folder, participant, seed=301, order=5000, audit=False, model=None):
        if not re.fullmatch("P[0-9]{2,3}", participant) or order < 1 or not 0 <= seed < 9995:
            raise ValueError("Invalid anonymous code, order or seed")
        self.path = folder / f"{participant}.jsonl"
        self.context = dict(version=VERSION, participant=participant, seed=seed, order=order, audit=audit)
        self.model = model
        self.cells = [Cell(seed+i, i >= 3) for i in range(6)]
        self.history = []
        self.warmup = []
        self.initial_frames = []
        for _ in range(6):
            frame = self.snapshot()
            self.initial_frames.append(frame)
            self.warmup.append([o["orchestra_urgency"] for o in frame])
            for cell in self.cells:
                cell.advance(0, 10)
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                event = json.loads(line)
                if (event["context"] != self.context or event["before"] != self.snapshot()
                        or event["warmup"] != self.warmup):
                    raise ValueError("Session mismatch. Choose another participant or restore configuration.")
                human = event["human"]
                row = self.validate(event["before"], human)
                if event["decision"] != resolve_urgency(assessment(row, human))[0]:
                    raise ValueError("Recorded urgency mismatch")
                if self.model is not None and "ppo_shadow" in event:
                    for key, value in shadow(self.model, row, human).items():
                        if event.get(key) != value:
                            raise ValueError("PPO shadow or checkpoint mismatch")
                cells, outcomes = self.plan(event["before"], event["human"])
                if outcomes != event["outcomes"] or self.snapshot(cells) != event["after"]:
                    raise ValueError("Incompatible simulation history")
                self.cells = cells
                self.history.append(event)

    def snapshot(self, cells=None):
        cells = cells or self.cells
        free = 10 - sum(c.assigned for c in cells)
        return [observe(c, free) for c in cells]

    def view(self):
        public = {k: self.context[k] for k in ("version", "participant", "order", "audit")}
        robots = self.snapshot()
        frames = self.initial_frames + [e["before"] for e in self.history[-63:]] + [robots]
        series = [[dict(cycle=r["cycle"], state=r["state"], urgency=r["orchestra_urgency"],
                        **{k: r["sensors"][k] for k in ("current_a", "voltage_v", "wire_m_min")})
                   for r in frame] for frame in frames[-64:]]
        return dict(context=public, labels=LABELS, robots=robots, actions=ACTIONS, staff=STAFF, warmup=self.warmup,
                    frames=series,
                    history=[dict(robot=e["human"]["robot"], action=e["human"]["action"],
                                  rationale=e["human"].get("rationale", ""), timestamp=e["human"]["timestamp"],
                                  score=e["human"]["human_urgency_score"], confidence=e["human"]["confidence"],
                                  staff=e["human"]["staff"], recommended=e["before"][e["human"]["robot"]]["recommended_action"],
                                  outcomes=e["outcomes"], cycle=e["human"]["cycle"],
                                  urgency=[r["orchestra_urgency"] for r in e["before"]])
                             for e in self.history[-64:]])

    def plan(self, before, human):
        cells = copy.deepcopy(self.cells)
        free = before[0]["available"]
        outcomes = [None] * 6
        order = sorted(range(6), key=lambda i: (i != human["robot"], -before[i]["orchestra_urgency"]))
        for i in order:
            selected = i == human["robot"]
            action = human["action"] if selected else before[i]["recommended_action"]
            staff = human["staff"] if selected else STAFF[action]
            outcome = cells[i].advance(action, free, staff)
            if not before[i]["busy"]:
                free -= outcome["crew_used"]
            outcomes[i] = outcome
        return cells, outcomes

    @staticmethod
    def validate(before, payload):
        fields = ("cycle", "robot", "action", "staff", "human_urgency_score", "confidence")
        if not isinstance(payload, dict) or any(type(payload.get(k)) is not int for k in fields):
            raise ValueError("Se requieren valores enteros")
        if payload.get("consent") is not True or payload["robot"] not in range(6):
            raise ValueError("Revisa consentimiento y robot")
        row = before[payload["robot"]]
        if payload["cycle"] != row["cycle"] or row["busy"]:
            raise ValueError("Ciclo vencido o servicio en curso")
        if not all(0 <= payload[k] <= 100 for k in fields[-2:]):
            raise ValueError("Los porcentajes deben estar entre 0 y 100")
        if payload["action"] not in range(len(ACTIONS)):
            raise ValueError("Acción desconocida")
        rationale = payload.get("rationale", "")
        if not isinstance(rationale, str) or len(rationale) > 300:
            raise ValueError("Justificación inválida (máximo 300 caracteres)")
        return row

    def decide(self, payload):
        before = self.snapshot()
        row = self.validate(before, payload)
        human = {k: payload[k] for k in ("cycle", "robot", "action", "staff", "human_urgency_score", "confidence")}
        human.update(human_cycle=row["cycle"], human_review_available=True, human_decision_expired=False,
                     consent=True, timestamp=datetime.now(timezone.utc).isoformat(),
                     rationale=payload.get("rationale", "").strip())
        reviewed = assessment(row, human)
        paired = shadow(self.model, row, human) if self.model is not None else {}
        cells, outcomes = self.plan(before, human)
        event = dict(context=self.context, before=before, human=human, outcomes=outcomes, warmup=self.warmup,
                     decision=resolve_urgency(reviewed)[0], after=self.snapshot(cells), **paired)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, allow_nan=False) + "\n")
        self.cells = cells
        self.history.append(event)


def server(fleet, port):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data, mime="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/twin/assembly":
                self.reply(200, json.dumps(assembly()).encode())
            elif self.path == "/twin/state" and hasattr(fleet, "motion_view"):
                self.reply(200, json.dumps(fleet.motion_view()).encode())
            elif self.path.startswith("/twin/") and self.path[6:] in MESHES:
                self.reply(200, MESHES[self.path[6:]].read_bytes(), "model/stl")
            elif self.path in ("/twin/scene.js", "/twin/three.js"):
                self.reply(200, (PAGE.parent/self.path[6:]).read_bytes(), "text/javascript")
            elif self.path == "/":
                initial = json.dumps(fleet.view(), allow_nan=False).replace("<", "\\u003c")
                page = PAGE.read_bytes()
                for ext in ("css", "js"):
                    page = page.replace(f"/*{ext}*/".encode(), PAGE.with_suffix("." + ext).read_bytes())
                self.reply(200, page.replace(b"/*INITIAL*/null", initial.encode()), "text/html")
            elif self.path == "/state":
                self.reply(200, json.dumps(fleet.view()).encode())
            else:
                self.send_error(404)

        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < size <= 4096:
                    raise ValueError("Solicitud inválida")
                payload = json.loads(self.rfile.read(size))
                receipt = None
                if self.path == "/start" and hasattr(fleet, "start"):
                    fleet.start(consent=isinstance(payload, dict) and payload.get("consent") is True)
                elif self.path == "/decide":
                    receipt = fleet.decide(payload)
                else:
                    raise ValueError("Solicitud inválida")
            except ValueError as exc:
                self.reply(400, json.dumps(dict(error=str(exc))).encode())
                return
            state = fleet.view()
            if receipt:
                state["receipt"] = receipt
            self.reply(200, json.dumps(state).encode())

    return HTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    from .shifts import ShiftFleet, Timing
    from .routing import MODES, Routing
    parser = argparse.ArgumentParser()
    parser.add_argument("--participant", required=True)
    parser.add_argument("--seed", type=int, default=301, help="Base seed for the six machines")
    parser.add_argument("--review-mode", choices=(*MODES, "legacy"),
                        help="Default selective in shift mode. Legacy reproduces the old dashboard.")
    parser.add_argument("--review-budget", type=float, default=.25, help="Cumulative forecast review cap, 0 to 1")
    parser.add_argument("--routing-seed", type=int, default=42)
    parser.add_argument("--allow-manual", action="store_true", help="Allow additional unbudgeted operator requests")
    parser.add_argument("--folder", type=Path, default=Path("data/arc_sessions") / VERSION)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--order", type=int, help="Default 500 pieces in shift mode, 5000 in step mode")
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--step-mode", action="store_true", help="Historical operator-paced pilot")
    parser.add_argument("--predict-every", type=int, default=5)
    parser.add_argument("--adaptive", action="store_true")
    pace = parser.add_mutually_exclusive_group()
    pace.add_argument("--shift-minutes", type=float, default=10, help="Target duration per production shift")
    pace.add_argument("--poll-ms", type=int, help="Override timed shifts with a fixed poll interval")
    parser.add_argument("--polls-per-piece", type=int, default=5)
    review = parser.add_mutually_exclusive_group()
    review.add_argument("--response-seconds", type=float, default=60)
    review.add_argument("--response-slots", type=int, help="Override the real-time review window")
    parser.add_argument("--new-weight", type=int, default=2)
    parser.add_argument("--ppo", type=Path, help="Trusted local arc model for paired shadow inference")
    args = parser.parse_args()
    model = None
    if args.ppo:
        model = load_model(args.ppo)
    pieces = args.order if args.order is not None else (5000 if args.step_mode else 500)
    options = dict(order=pieces, seed=args.seed, audit=args.audit, model=model)
    if args.step_mode:
        if args.review_mode or args.allow_manual:
            parser.error("Review routing requires shift mode")
        fleet = Fleet(args.folder, args.participant, **options)
    else:
        try:
            routing = None if args.review_mode == "legacy" else Routing(
                args.review_mode or "selective", args.review_budget, args.routing_seed, args.allow_manual)
        except ValueError as exc:
            parser.error(str(exc))
        timing = Timing(args.predict_every, args.adaptive, args.polls_per_piece,
                        args.poll_ms, args.response_slots, args.new_weight,
                        shift_seconds=args.shift_minutes*60, response_seconds=args.response_seconds)
        fleet = ShiftFleet(args.folder, args.participant, timing=timing, routing=routing, **options)
    try:
        with server(fleet, args.port) as http:
            print(f"http://127.0.0.1:{http.server_port} · {fleet.path}", flush=True)
            http.serve_forever()
    finally:
        if not args.step_mode:
            fleet.close()
