"""Software checks for the expert dashboard and policy learner; the scripted 'expert' is not study data."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pandas as pd
import pytest

from . import expert_dashboard as dashboard
from .config import SimulationConfig
from .expert_policy import WearTracker, evaluate, load_cases, load_decisions, train


@pytest.fixture(scope="module")
def rows():
    return load_cases(7, SimulationConfig(n_cases=20, episode_length=10, cv_folds=2, xgb_estimators=5))


def scripted_action(observation):
    if observation["cycles_since_maintenance"] >= 4:
        return 2
    return 1 if observation["uncertainty"] > 0.7 else 0


def decide(session, action):
    observation = session.observation()
    session.decide(action, observation["case_id"], observation["cycle"], 100)


def test_wear_tracker_follows_inspections_maintenance_and_blocking():
    tracker = WearTracker()
    for action in (0, 1, 0):
        tracker.update(action, blocked=False)
    assert vars(tracker) == {"cycles_since_maintenance": 3, "cycles_since_inspection": 1, "inspections_since_maintenance": 1}
    tracker.update(3, blocked=True)
    assert tracker.cycles_since_maintenance == 4
    tracker.update(2, blocked=False)
    assert vars(tracker) == {"cycles_since_maintenance": 0, "cycles_since_inspection": 0, "inspections_since_maintenance": 0}


def test_expert_sees_wear_but_no_latent_values_and_can_resume(rows, tmp_path):
    cases = dashboard.select_cases(rows, 2, 7)
    session = dashboard.ExpertSession(rows, cases, "P01", tmp_path)
    decide(session, 0)
    decide(session, 1)
    observation = session.view()["observation"]
    assert (observation["cycles_since_maintenance"], observation["cycles_since_inspection"]) == (2, 0)
    hidden = {"maintenance_urgency_score", "failure_hazard", "latent_health", "risk_after_action", "failure",
              "orchestra_urgency", "expert_estimate"}
    text = json.dumps(session.view()) + session.path.read_text()
    assert not any(f'"{name}"' in text for name in hidden)

    resumed = dashboard.ExpertSession(rows, cases, "P01", tmp_path)
    assert resumed.view() == session.view()
    with pytest.raises(ValueError, match="no longer matches"):
        resumed.decide(0, observation["case_id"], observation["cycle"] - 1, 100)


def test_participant_names_are_rejected(rows, tmp_path):
    with pytest.raises(ValueError, match="anonymous"):
        dashboard.ExpertSession(rows, dashboard.select_cases(rows, 2, 7), "Diego", tmp_path)


def test_server_requires_consent_and_records_decisions(rows, tmp_path):
    server = dashboard.make_server(rows, dashboard.select_cases(rows, 2, 7), tmp_path, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(path, body, content_type="application/json"):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}{path}", json.dumps(body).encode(), {"content-type": content_type})
        with urllib.request.urlopen(request) as response:
            return json.load(response)

    try:
        for body, content_type in [({"participant": "P02", "consent": False}, "application/json"),
                                   ({"participant": "P02", "consent": True}, "text/plain")]:
            with pytest.raises(urllib.error.HTTPError) as refused:
                post("/api/start", body, content_type)
            assert refused.value.code == 422
        view = post("/api/start", {"participant": "P02", "consent": True})
        view = post("/api/decide", {"participant": "P02", "action": 2, "case_id": view["observation"]["case_id"],
                                    "cycle": view["observation"]["cycle"], "elapsed_ms": 900})
        assert view["history"][0]["action"] == 2
        assert load_decisions(tmp_path).loc[0, "elapsed_ms"] == 900
    finally:
        server.shutdown()
        server.server_close()


def test_learner_recovers_a_wear_based_rule_on_unseen_cases(rows, tmp_path):
    session = dashboard.ExpertSession(rows, dashboard.select_cases(rows, 6, 7), "P03", tmp_path)
    while not session.done:
        decide(session, scripted_action(session.observation()))
    model, report = train(load_decisions(tmp_path), min_samples_leaf=1)
    assert report["held_out_case_accuracy"] > 0.95
    assert "cycles_since_maintenance" in report["rules"]
    summary = evaluate(model, rows, SimulationConfig(episode_length=10))
    assert summary.loc[("test", "expert_learned"), "downtime"] > 0
    assert set(summary.index.get_level_values("policy")) == {"expert_learned", "full_orchestra", "rule_based", "fixed_periodic"}


def test_training_needs_more_than_one_case():
    decisions = pd.DataFrame([{"case_id": "a", "action": 0, "participant": "P01"}])
    with pytest.raises(ValueError, match="two cases"):
        train(decisions)
