"""Software checks for the expert dashboard and policy learner; the scripted 'expert' is not study data."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import numpy as np
import pandas as pd
import pytest

from . import expert_dashboard as dashboard
from .config import SimulationConfig
from .environment import LaserWeldingSchedulingEnv, ResourceStock
from .expert_policy import WearTracker, evaluate, load_cases_with_predictor, load_decisions, train
from .simulator import SimulatorOptions, generate_laser_dataset


@pytest.fixture(scope="module")
def loaded_cases():
    return load_cases_with_predictor(7, SimulationConfig(n_cases=20, episode_length=10, cv_folds=2, xgb_estimators=5))


@pytest.fixture(scope="module")
def rows(loaded_cases):
    return loaded_cases[0]


@pytest.fixture(scope="module")
def predictor(loaded_cases):
    return loaded_cases[1]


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


def test_expert_sees_wear_but_no_latent_values_and_can_resume(rows, predictor, tmp_path):
    cases = dashboard.select_cases(rows, 2, 7)
    session = dashboard.ExpertSession(rows, cases, "P01", tmp_path, predictor)
    decide(session, 0)
    decide(session, 1)
    observation = session.view()["observation"]
    assert (observation["cycles_since_maintenance"], observation["cycles_since_inspection"]) == (2, 0)
    hidden = {"maintenance_urgency_score", "failure_hazard", "latent_health", "risk_after_action", "failure",
              "orchestra_urgency", "expert_estimate"}
    text = json.dumps(session.view()) + session.path.read_text()
    assert not any(f'"{name}"' in text for name in hidden)

    resumed = dashboard.ExpertSession(rows, cases, "P01", tmp_path, predictor)
    assert resumed.view() == session.view()
    with pytest.raises(ValueError, match="no longer matches"):
        resumed.decide(0, observation["case_id"], observation["cycle"] - 1, 100)


def test_participant_names_are_rejected(rows, predictor, tmp_path):
    with pytest.raises(ValueError, match="anonymous"):
        dashboard.ExpertSession(rows, dashboard.select_cases(rows, 2, 7), "Diego", tmp_path, predictor)


def test_server_requires_consent_and_records_decisions(rows, predictor, tmp_path):
    server = dashboard.make_server(rows, dashboard.select_cases(rows, 2, 7), tmp_path, port=0, predictor=predictor)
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


def test_learner_recovers_a_wear_based_rule_on_unseen_cases(rows, predictor, tmp_path):
    session = dashboard.ExpertSession(rows, dashboard.select_cases(rows, 6, 7), "P03", tmp_path, predictor)
    while not session.done:
        decide(session, scripted_action(session.observation()))
    model, report = train(load_decisions(tmp_path), min_samples_leaf=1)
    assert report["held_out_case_accuracy"] > 0.95
    assert "cycles_since_maintenance" in report["rules"]
    summary = evaluate(model, rows, SimulationConfig(episode_length=10))
    assert summary.loc[("test", "expert_learned"), "downtime"] > 0
    assert set(summary.index.get_level_values("policy")) == {"expert_learned", "full_orchestra", "rule_based", "fixed_periodic"}


def test_realistic_sensors_are_persistent_and_coupled():
    def signals(realistic):
        data = generate_laser_dataset(n_cases=20, episode_length=40, seed=7, options=SimulatorOptions(realistic=realistic))
        same_case = data["case_id"].eq(data["case_id"].shift())
        power, previous = data["laser_power_w"][same_case], data["laser_power_w"].shift()[same_case]
        return power.corr(previous), data["laser_power_w"].corr(data["welding_speed_mm_s"])

    memory, coupling = signals(True)
    assert memory > 0.7 and coupling > 0.3
    assert signals(False)[0] < 0.5


def test_stock_only_falls_with_maintenance_and_refills_gradually():
    stock = ResourceStock(delivery_delay=2, refill_per_cycle=0.2)
    assert stock.need(1, 1.0) == 0 and stock.need(4, 0.9) > stock.need(4, 0.2) > stock.need(2, 0.2)
    levels = []
    for used in (0.0, 0.7, 0.0, 0.0, 0.0, 0.0):
        stock.advance(used)
        levels.append(round(stock.level, 2))
    assert levels == [1.0, 0.3, 0.3, 0.3, 0.5, 0.7]


def test_maintenance_the_stock_cannot_cover_is_only_partly_done(rows):
    env = LaserWeldingSchedulingEnv(rows, SimulationConfig().reward_weights, episode_length=10, resource_stock=True)
    env.reset(case_id=env.case_ids[0])
    assert env.current_row()["resource_availability"] == 1.0
    env.step(0)
    assert env.current_row()["resource_availability"] == 1.0
    env.stock.level = 0.01
    _, _, _, info = env.step(2)
    assert info["resource_blocked"] and env.maintenance_age == 2


def test_urgent_maintenance_cleans_lens_realigns_focus_and_updates_prediction(rows, predictor, tmp_path):
    case_id = str(rows["case_id"].iloc[0])
    case = rows.loc[rows["case_id"] == case_id].copy().reset_index(drop=True)
    case["lens_contamination_level"] = np.linspace(0.65, 0.90, len(case))
    case["time_since_lens_cleaning_h"] = np.arange(60, 60 + len(case), dtype=float)
    case["focal_position_error_mm"] = np.linspace(0.55, 0.95, len(case))
    case["maintenance_urgency_score"] = 85.0
    session = dashboard.ExpertSession(case, [case_id], "P04", tmp_path, predictor)
    before = session.observation()["sensors"]

    decide(session, 4)

    after = session.observation()
    assert not session.history[-1]["blocked"]
    assert after["sensors"]["lens_contamination_level"] < before["lens_contamination_level"]
    assert after["sensors"]["focal_position_error_mm"] < before["focal_position_error_mm"]
    assert after["sensors"]["time_since_lens_cleaning_h"] == 1
    current_row = session.env.current_row().to_frame().T
    assert after["predicted_urgency"] == pytest.approx(predictor.predict(current_row)[0])
    assert session.view()["trends"]["lens_contamination_level"][1] == pytest.approx(
        after["sensors"]["lens_contamination_level"])

    resumed = dashboard.ExpertSession(case, [case_id], "P04", tmp_path, predictor)
    assert resumed.view() == session.view()


def test_resource_blocked_urgent_maintenance_partly_repairs_sensor_trajectory(rows, predictor, tmp_path):
    case_id = str(rows["case_id"].iloc[0])
    case = rows.loc[rows["case_id"] == case_id].copy().reset_index(drop=True)
    case["lens_contamination_level"] = np.linspace(0.65, 0.90, len(case))
    case["focal_position_error_mm"] = np.linspace(0.55, 0.95, len(case))
    case["maintenance_urgency_score"] = 85.0
    session = dashboard.ExpertSession(case, [case_id], "P05", tmp_path, predictor)
    session.env.stock.level = 0.01
    expected_next = session.env.case_frame.iloc[1].copy()

    decide(session, 4)

    after = session.observation()["sensors"]
    assert session.history[-1]["blocked"]
    assert after["lens_contamination_level"] < expected_next["lens_contamination_level"]
    assert after["lens_contamination_level"] > 0.08 + 0.12 * expected_next["latent_health"]
    assert after["focal_position_error_mm"] < expected_next["focal_position_error_mm"]
    assert after["time_since_lens_cleaning_h"] == 1


def test_training_needs_more_than_one_case():
    decisions = pd.DataFrame([{"case_id": "a", "action": 0, "participant": "P01"}])
    with pytest.raises(ValueError, match="two cases"):
        train(decisions)


def test_legacy_decisions_explain_how_to_start_a_compatible_collection(tmp_path):
    (tmp_path / "P01.jsonl").write_text(json.dumps({"case_id": "case_1", "action": 0}) + "\n")
    with pytest.raises(ValueError, match="cannot be mixed") as error:
        load_decisions(tmp_path)
    assert "python -m src.phd_simulation.expert_dashboard --sessions" in str(error.value)
    assert "python -m src.phd_simulation.expert_policy --sessions" in str(error.value)


def test_empty_session_folder_explains_how_to_collect_decisions(tmp_path):
    with pytest.raises(ValueError, match="No expert decisions found") as error:
        load_decisions(tmp_path)
    assert "python -m src.phd_simulation.expert_dashboard --sessions" in str(error.value)
