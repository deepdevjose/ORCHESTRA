"""Arc-v2 production clock. A cycle is one quota-complete shift."""
import json
import math
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from threading import Event, RLock, Thread
from time import monotonic
from uuid import uuid4

from .contract import ACTIVE, LABELS
from .policy import observe, predict, vector
from .routing import Router
from .uncertainty import Forecast, estimator
from .simulation import ACTIONS, STAFF, VERSION, Cell
from .twin import arm_state
from ..review import action_from_urgency


def utc():
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class Timing:
    interval: int = 5
    adaptive: bool = False
    polls: int = 5
    poll_ms: int | None = None
    response_slots: int | None = None
    new_weight: int = 2
    shift_seconds: float = 600
    response_seconds: float = 60

    def __post_init__(self):
        if (any(n is not None and n < 1 for n in (self.interval, self.poll_ms, self.response_slots))
                or min(self.new_weight, self.polls) < 2
                or any(not math.isfinite(s) or s <= 0 for s in (self.shift_seconds, self.response_seconds))):
            raise ValueError("Positive intervals, at least two polls and new weight >= 2 required")


def quotas(order, weight):
    """Nearest whole day quota. Hamilton apportionment with stable robot tie-breaks."""
    day = (3 * order + 2) // 5
    weights = [weight] * 3 + [1] * 3
    def divide(n):
        parts = [divmod(n * w, sum(weights)) for w in weights]
        counts = [q for q, _ in parts]
        for i in sorted(range(6), key=lambda j: -parts[j][1])[:n-sum(counts)]:
            counts[i] += 1
        return counts
    return [divide(day), divide(order-day)]


def cadence(timing, warning, last_score, load):
    """Experimental observable-only scheduling rule. No use of latent plant risk."""
    if not timing.adaptive:
        return timing.interval
    if warning >= .35 or (last_score is not None and last_score >= 35):
        return 1
    if load >= .8 or warning >= .2 or last_score is None:
        return max(1, timing.interval // 2)
    return timing.interval


class ShiftFleet:
    def __init__(self, folder, participant, seed=301, order=500, audit=False,
                 model=None, timing=Timing(), infer=None, clock=monotonic, routing=None):
        if not re.fullmatch("P[0-9]{2,3}", participant) or order < 1 or not 0 <= seed < 9995:
            raise ValueError("Invalid participant, order or seed")
        self.context = dict(version=VERSION, participant=participant, order=order, audit=audit)
        self.router = Router(routing) if routing else None
        self.batch = {}
        if self.router:
            # Fit before the shift clock starts. Workers only evaluate the fitted models.
            if infer is None:
                infer = estimator()
            self.context.update(routing=asdict(routing))
        elif infer is None:
            infer = predict
        self.timing, self.infer, self.model = timing, infer, model
        self.clock = clock
        self.started = self.finished = None
        self.cells = [Cell(seed+i, i >= 3) for i in range(6)]
        self.plan = quotas(order, timing.new_weight)
        self.start_counts = [0]*6
        self.cycle = 1
        self.poll = self.slot = self.downtime = self.failures = 0
        self.sample_time = None
        self.status = "ready"
        self.lock, self.stop = RLock(), Event()
        self.pool = ThreadPoolExecutor(max_workers=6)
        self.thread = None
        self.pending = [None]*6
        self.last = [None]*6
        self.errors = [None]*6
        self.requested_at = [0]*6
        self.jobs = [None]*6
        self.service_ids = [None]*6
        self.tickets = [None]*6
        self.review_count = 0
        self.frames, self.history = deque(maxlen=64), deque(maxlen=64)
        self.run_id = uuid4().hex
        self.path = folder / "shifts" / f"{participant}-{self.run_id}.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.log = self.path.open("x", encoding="utf-8", buffering=1)
        metadata = dict(schema="arc-v2.shifts.2")
        if self.router:
            metadata.update(schema="arc-v2.aided.1", estimator=infer.manifest() if hasattr(infer, "manifest")
                            else {"method": "injected"}, thresholds=[35, 52, 68, 84])
        self.record("order", context=self.context, timing=asdict(timing), seed=seed,
                    quotas=self.plan, **metadata)

    def elapsed(self):
        if self.started is None:
            return 0.
        return (self.finished if self.finished is not None else self.clock()) - self.started

    def next_delay(self):
        """Spread remaining polls across the time budget of the busiest robot."""
        if self.timing.poll_ms is not None:
            return self.timing.poll_ms / 1000
        remaining = max(target - (c.pieces - start)
                        for c, start, target in zip(self.cells, self.start_counts, self.plan[self.cycle-1]))
        polls = remaining * self.timing.polls - self.poll % self.timing.polls
        # Keep collecting data through overruns. Never skip a production step.
        # Limit catch-up to twice the nominal speed so an overdue shift stays usable.
        nominal = self.timing.shift_seconds / (max(self.plan[self.cycle-1]) * self.timing.polls)
        return max(.01, nominal / 2, (self.timing.shift_seconds - self.elapsed()) / max(1, polls))

    def time_left(self, ticket):
        if self.timing.response_slots is not None:
            return ticket["deadline"] - self.slot
        return ticket["deadline"] - self.elapsed()

    def record(self, event, **fields):
        self.log.write(json.dumps(dict(event=event, timestamp=utc(), cycle=self.cycle,
                                  slot=self.slot, poll=self.poll, **fields), allow_nan=False)+"\n")

    def done(self, i):
        return self.cells[i].pieces-self.start_counts[i] == self.plan[self.cycle-1][i]

    def available(self):
        return 10-sum(job["staff"] if job else c.assigned for c, job in zip(self.cells, self.jobs))

    def row(self, i):
        c = self.cells[i]
        last = self.last[i]
        # An absent forecast is explicitly null. Only the current warning is available.
        r = observe(c, self.available(), prediction=last["score"] if last else 0.)
        if last is None:
            r["predicted_urgency"] = None
        ticket = self.tickets[i]
        if self.router:
            # An automatic dispatch is never an answerable review.
            if ticket and ticket.get("automatic"):
                ticket = None
            r.update(forecast=last["forecast"] if last else None,
                     review_evidence=ticket.get("evidence") if ticket else None,
                     review_reason=ticket["reason"] if ticket else None)
        r.update(cycle=self.cycle, target=self.plan[self.cycle-1][i],
                 completed=c.pieces-self.start_counts[i], forecast_piece=last["piece"] if last else None,
                 predicting=self.pending[i] is not None, prediction_error=self.errors[i],
                 ticket=ticket["id"] if ticket else None, answered=bool(ticket and ticket["human"]),
                 deadline=ticket["deadline"] if ticket else None,
                 review_left=max(0, self.time_left(ticket)) if ticket else None)
        if ticket:
            r.update(recommended_action=ticket["action"], recommended_staff=STAFF[ticket["action"]])
        return r

    def view(self):
        with self.lock:
            robots = [self.row(i) for i in range(6)]
            phase = self.stroke_phase()
            for i, row in enumerate(robots):
                row.update(arm=arm_state(i, self.cells[i], self.jobs[i], phase), manual=self.manual_token(i))
            return dict(context=self.context, robots=robots,
                        labels=LABELS | {"service_age": "Pasos desde servicio"},
                        actions=ACTIONS, staff=STAFF, history=list(self.history), frames=list(self.frames),
                        shift=dict(cycle=self.cycle, name=("Day","Night")[self.cycle-1], status=self.status,
                                   quick=True, twin=True, elapsed=self.elapsed(),
                                   routing_counts=dict(eligible=self.router.eligible,
                                                       requested=self.router.requested) if self.router else None,
                                   target=sum(self.plan[self.cycle-1]), slot=self.slot, poll=self.poll,
                                   downtime=self.downtime, failures=self.failures, timing=asdict(self.timing)))

    def stroke_phase(self):
        """Interpolate only within a collected poll, never past the piece boundary."""
        count = self.timing.polls
        sample = self.poll % count
        if not sample or self.sample_time is None:
            return 0.  # Reversed stroke starts at the completed piece's endpoint.
        fraction = min(1., max(0., (self.clock()-self.sample_time)/self.next_delay()))
        return (sample-1 + fraction) / (count-1)

    def motion_view(self):
        with self.lock:
            phase = self.stroke_phase()
            arms = [arm_state(i, c, self.jobs[i], phase) for i, c in enumerate(self.cells)]
            return dict(status=self.status, poll=self.poll, arms=arms)

    def manual_token(self, i):
        if self.router and not self.router.config.allow_manual:
            return None
        if (self.status == "running" and not self.done(i) and not self.tickets[i]
                and self.cells[i].state in ACTIVE | {"READY", "IDLE"} and not self.cells[i].remaining
                and not (self.jobs[i] and self.jobs[i]["ticket"])):
            return f"{self.run_id}/{self.cycle}/{i}/{self.slot}"
        return None

    def request(self, i):
        c = self.cells[i]
        row = self.row(i)
        n = cadence(self.timing, row["warning"], row["predicted_urgency"], c.load)
        if c.pieces-self.requested_at[i] < n:
            return
        if self.pending[i] is not None:
            self.record("prediction_busy", robot=i, piece=c.pieces)
            return
        self.requested_at[i] = c.pieces
        self.record("prediction_requested", robot=i, piece=c.pieces, interval=n, observation=row)
        self.pending[i] = (self.pool.submit(self.infer, row["sensors"].copy()), row)

    def collect(self, i):
        pending = self.pending[i]
        if pending is None or not pending[0].done():
            return
        future, row = pending
        self.pending[i] = None
        piece = row["sensors"]["pieces"]
        try:
            result = future.result()
            if self.router and not isinstance(result, Forecast):
                raise ValueError("Missing uncertainty")
            score = result.score if self.router else float(result)
            if not math.isfinite(score) or not 0 <= score <= 100:
                raise ValueError("Invalid urgency")
        except Exception as exc:
            self.errors[i] = type(exc).__name__
            self.record("prediction_error", robot=i, piece=piece, error=self.errors[i])
            if self.router:
                self.last[i] = None
                if not self.tickets[i]:
                    self.automatic(i, 1, "prediction_error")
            return
        self.errors[i] = None
        if self.cells[i].pieces-piece >= self.timing.interval:
            self.record("prediction_stale", robot=i, piece=piece, score=score)
            return
        self.last[i] = dict(score=score, piece=piece)
        if self.router:
            evidence = result.evidence(row["warning"]*100)
            self.last[i]["forecast"] = evidence
            self.record("prediction", robot=i, piece=piece, **evidence)
            if self.tickets[i]:
                self.record("routing_skipped", robot=i, piece=piece, reason="open_ticket",
                            ticket=self.tickets[i]["id"])
            else:
                self.batch[i] = evidence
            return
        urgency = max(score, row["warning"]*100)
        action = action_from_urgency(urgency)
        self.record("prediction", robot=i, piece=piece, score=score, urgency=urgency, action=action)
        if action and self.tickets[i] is None:
            self.open_review(i, action, "prediction")

    def invalidate(self, i, reason):
        if self.pending[i]:
            future, row = self.pending[i]
            future.cancel()
            self.record("prediction_discarded", robot=i, piece=row["sensors"]["pieces"], reason=reason)
        self.pending[i] = self.last[i] = None
        if self.router and reason in ("alarm", "quota"):
            self.errors[i] = None
        self.requested_at[i] = self.cells[i].pieces

    def automatic(self, i, action, reason):
        key = f"{self.run_id}-auto-{self.poll}-{i}"
        self.tickets[i] = dict(id=key, automatic=True, action=action, reason=reason,
                               deadline=0, human=None)
        self.record("automatic_open", robot=i, ticket=key, action=action, reason=reason,
                    observation=self.row(i))

    def route_batch(self):
        for i, route in self.router.select(self.batch).items():
            evidence = self.batch[i]
            if route["review"]:
                self.open_review(i, evidence["action"], "prediction")
            else:
                self.automatic(i, evidence["action"], route["reason"])
            self.record("routing", robot=i, piece=self.last[i]["piece"], ticket=self.tickets[i]["id"],
                        evidence=evidence, **route)
        self.batch.clear()

    def open_review(self, i, action, reason):
        self.review_count += 1
        if self.timing.response_slots is None:
            deadline = self.elapsed() + self.timing.response_seconds
        else:
            deadline = self.slot + self.timing.response_slots + int(reason == "alarm")
        ticket = dict(id=f"{self.run_id}-{self.review_count}", action=action, reason=reason,
                      deadline=deadline, human=None)
        if self.router:
            ticket["evidence"] = self.last[i]["forecast"] if self.last[i] else None
        self.tickets[i] = ticket
        self.record("review_open", robot=i, ticket=ticket.copy(), observation=self.row(i))

    def decide(self, payload):
        with self.lock:
            if not isinstance(payload, dict) or any(type(payload.get(k)) is not int
                                                    for k in ("cycle", "robot", "action")):
                raise ValueError("Invalid decision")
            i, action = payload["robot"], payload["action"]
            if i not in range(len(self.cells)) or action not in range(len(ACTIONS)):
                raise ValueError("Unknown robot or action")
            clicked = payload.get("clicked_at")
            if clicked is not None:
                if not isinstance(clicked, str) or len(clicked) > 40 or not clicked.endswith("Z"):
                    raise ValueError("Invalid click timestamp")
                clicked = datetime.fromisoformat(clicked[:-1]+"+00:00").isoformat()
            ticket_id = payload.get("ticket")
            if payload.get("manual"):
                if (payload.get("ticket") or payload["cycle"] != self.cycle
                        or payload["manual"] != self.manual_token(i)):
                    raise ValueError("Robot state changed. Review the current state and try again.")
                self.open_review(i, self.row(i)["recommended_action"], "operator")
                ticket_id = self.tickets[i]["id"]
            ticket = self.tickets[i]
            if (self.status != "running" or not ticket or ticket.get("automatic") or ticket["id"] != ticket_id
                    or payload["cycle"] != self.cycle or self.cells[i].remaining
                    or ticket["human"] is not None or self.time_left(ticket) <= 0):
                raise ValueError("Review expired or already answered")
            timestamp = utc()
            before = [self.row(j) for j in range(6)]
            row = before[i]
            human = dict(cycle=self.cycle, robot=i, robot_id=f"A{i+1:02}", action=action,
                         action_name=ACTIONS[action], staff=STAFF[action], timestamp=timestamp,
                         robot_urgency=row["orchestra_urgency"], urgency_source="orchestra")
            if self.router:
                human.update(forecast_at_click=row["forecast"], review_reason=ticket["reason"])
            # Keep client click metadata separate from the authoritative server snapshot.
            if clicked is not None:
                human["clicked_at"] = clicked
            displayed = payload.get("displayed_urgency")
            if type(displayed) in (int, float) and 0 <= displayed <= 100:
                human["displayed_urgency"] = displayed
            ticket["human"] = human
            self.record("review_answer", robot=i, ticket=ticket["id"], human=human, before=before,
                        decision=action, robot_urgency=human["robot_urgency"])
            if self.model is not None:
                self.pool.submit(self.run_shadow, ticket["id"], row, human)
            return human.copy()

    def run_shadow(self, ticket, row, human):
        try:
            obs = vector(row)
            action = int(self.model.predict(obs, deterministic=True)[0])
            result = dict(ppo_action=action, ppo_input=obs.tolist(), human_action=human["action"],
                          ppo_checkpoint=self.model.checkpoint_sha256)
        except Exception as exc:
            result = dict(error=type(exc).__name__)
        with self.lock:
            self.record("shadow", ticket=ticket, **result)

    def finish(self, i, ticket, status, outcome):
        h = ticket["human"]
        source = "human" if h else "superseded" if status in ("alarm", "quota") else "timeout"
        if ticket.get("automatic"):
            source = "automatic"
        self.record("automatic_closed" if ticket.get("automatic") else "review_closed",
                    robot=i, ticket=ticket["id"], responded=h is not None,
                    source=source, status=status, recommended=ticket["action"], outcome=outcome, after=self.row(i))
        self.history.append(dict(robot=i, cycle=self.cycle, poll=self.poll, status=status,
                                 source=source, recommended=ticket["action"], human=h, outcome=outcome))

    def begin_slot(self):
        for i in range(6):
            self.collect(i)
        if self.batch:
            self.route_batch()
        free = self.available()
        def priority(i):
            ticket = self.tickets[i]
            return (not (ticket and ticket["human"]), -self.row(i)["orchestra_urgency"])
        for i in sorted(range(6), key=priority):
            if self.done(i):
                continue
            c = self.cells[i]
            ticket = self.tickets[i]
            action = 0
            requested = 0
            if ticket and (ticket["human"] or self.time_left(ticket) <= 0):
                self.record("automatic_dispatch" if ticket.get("automatic") else "review_dispatch",
                            robot=i, ticket=ticket["id"],
                            robot_urgency=self.row(i)["orchestra_urgency"])
                h = ticket["human"]
                action = h["action"] if h else ticket["action"]
                requested = h["staff"] if h else STAFF[action]
                self.tickets[i] = None
            else:
                ticket = None
            blocked = requested > free or (c.alarm and action not in (3,4))
            crew = c.assigned if c.remaining else (0 if blocked else requested)
            self.jobs[i] = dict(ticket=ticket, action=action, requested=requested,
                                available=free, staff=crew)
            if not c.remaining:
                free -= crew
            if action and not blocked:
                self.invalidate(i, "intervention")
                c.state = "MAINTENANCE" if 2 <= action <= 4 else ("INSPECTION" if action == 1 else "PAUSED")
                self.service_ids[i] = ticket["id"]
            elif not c.remaining and not c.alarm:
                if blocked:
                    c.state = "PAUSED"
                elif c.state in ACTIVE | {"READY"}:
                    c.state = "HIGH_LOAD" if c.load >= .8 else "WELDING"

    def complete_slot(self):
        for i, c in enumerate(self.cells):
            job = self.jobs[i]
            if not job:
                continue
            out = c.advance(job["action"], job["available"], job["requested"])
            self.jobs[i] = None
            self.downtime += out["downtime"]
            self.failures += int(out["failure"])
            self.record("step", robot=i, action=job["action"], outcome=out, service=self.service_ids[i])
            if job["ticket"]:
                self.finish(i, job["ticket"], "executed" if not out["blocked"] else "blocked", out)
            if self.service_ids[i] and not c.remaining:
                self.record("service_complete", robot=i, ticket=self.service_ids[i], outcome=out)
                self.service_ids[i] = None
            if self.done(i) or out["failure"]:
                reason = "quota" if self.done(i) else "alarm"
                self.invalidate(i, reason)
                if self.tickets[i]:
                    ticket, self.tickets[i] = self.tickets[i], None
                    self.finish(i, ticket, reason, out)
                if self.done(i):
                    c.state = "IDLE"
            if c.alarm and not c.remaining and self.tickets[i] is None:
                if self.router:
                    self.automatic(i, 4, "alarm")
                else:
                    self.open_review(i, 4, "alarm")
            elif out["produced"] and not self.done(i):
                self.request(i)
        self.slot += 1
        while all(self.done(i) for i in range(6)):
            counts = [c.pieces for c in self.cells]
            self.finished = self.clock()
            self.record("shift_complete", elapsed_seconds=self.elapsed(),
                        pieces=[n-m for n,m in zip(counts,self.start_counts)])
            if self.cycle == 2:
                self.status = "complete"
                return
            self.cycle += 1
            self.started, self.finished = self.finished, None
            self.start_counts = counts
            self.record("shift_start", quotas=self.plan[1])

    def tick(self):
        with self.lock:
            if self.status != "running":
                return
            if self.poll % self.timing.polls == 0:
                self.begin_slot()
            self.poll += 1
            self.sample_time = self.clock()
            frame = []
            for i, c in enumerate(self.cells):
                r = self.row(i)
                if c.state in ACTIVE:
                    self.record("sample", robot=i, piece=c.pieces+1, signals=r["sensors"])
                frame.append(dict(cycle=self.cycle, poll=self.poll, state=r["state"], sensors=r["sensors"],
                                  urgency=r["orchestra_urgency"],
                                  **{k:r["sensors"][k] for k in ("current_a","voltage_v","wire_m_min")}))
            self.frames.append(frame)
            if self.poll % self.timing.polls == 0:
                self.complete_slot()

    def start(self, *, manual=False, consent=False):
        with self.lock:
            if not manual and consent is not True:
                raise ValueError("Please agree to local recording before starting")
            if self.status != "ready":
                raise ValueError("Order already started")
            self.status = "running"
            self.started = self.clock()
            self.record("shift_start", quotas=self.plan[0], consent=consent)
            if not manual:
                self.thread = Thread(target=self.run, daemon=True)
                self.thread.start()

    def run(self):
        try:
            while self.status == "running" and not self.stop.wait(self.next_delay()):
                self.tick()
        except Exception as exc:
            with self.lock:
                self.status = "error"
                self.record("clock_error", error=type(exc).__name__)
            raise

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()
        self.pool.shutdown(cancel_futures=True)
        if self.status == "running":
            self.record("interrupted", pending=self.tickets, jobs=self.jobs)
        self.log.close()
