import json
from threading import Thread
from urllib.request import Request, urlopen

import pytest

from .dashboard import Fleet, server


def payload():
    return dict(cycle=6, robot=0, action=4, staff=3, human_urgency_score=0, confidence=75, consent=True)


def test_replay_consent_expiry_and_resources(tmp_path):
    fleet = Fleet(tmp_path, "P01")
    for change in (dict(consent=False), dict(confidence=101), dict(staff=1), dict(cycle=5), dict(robot=-1)):
        with pytest.raises(ValueError):
            fleet.decide(payload() | change)
    assert not fleet.path.exists()
    fleet.decide(payload())
    row = json.loads(fleet.path.read_text())
    assert row["decision"] == 0 and len(row["before"]) == 6
    assert row["outcomes"][0]["executed_action"] == 4
    assert sum(r["crew_used"] for r in row["outcomes"]) <= 10
    assert row["after"][0]["available"] <= 7
    with pytest.raises(ValueError):
        fleet.decide(payload())
    assert Fleet(tmp_path, "P01").view() == fleet.view()
    with pytest.raises(ValueError):
        Fleet(tmp_path, "P01", audit=True)


def test_http_roundtrip(tmp_path):
    with server(Fleet(tmp_path, "P02"), 0) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{http.server_port}"
            page = urlopen(url, timeout=5).read()
            assert b"ORCHESTRA" in page and b"Human review queue" in page
            assert b"/*INITIAL*/" not in page and b"function chart(" in page
            assert len(json.load(urlopen(url+"/state", timeout=5))["robots"]) == 6
            note = "</script><script>alert(1)</script>"
            body = json.dumps(payload() | {"rationale": note}).encode()
            request = Request(url+"/decide", body, {"Content-Type": "application/json"})
            result = json.load(urlopen(request, timeout=5))
            assert result["robots"][0]["cycle"] == 7
            assert result["history"][-1]["rationale"] == note
            assert note.encode() not in urlopen(url, timeout=5).read()
        finally:
            http.shutdown()
            thread.join()


def test_http_start_production_without_browser_or_operator(tmp_path):
    from .shifts import ShiftFleet, Timing

    fleet = ShiftFleet(tmp_path, "P05", order=50, timing=Timing(polls=2, poll_ms=5, response_slots=2),
                       infer=lambda s: 0.)
    with server(fleet, 0) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{http.server_port}"
            assert json.load(urlopen(url+"/state", timeout=5))["shift"]["status"] == "ready"
            request = Request(url+"/start", b'{"consent":true}', {"Content-Type":"application/json"})
            assert json.load(urlopen(request, timeout=5))["shift"]["status"] == "running"
            fleet.thread.join(timeout=5)
            view = json.load(urlopen(url+"/state", timeout=5))
            assert view["shift"]["status"] == "complete"
            assert view["shift"]["cycle"] == 2
            assert sum(r["sensors"]["pieces"] for r in view["robots"]) == 50
        finally:
            http.shutdown()
            thread.join()
            fleet.close()

def test_review_changes_policy_input(tmp_path):
    from .replay import evaluate

    class Stub:
        checkpoint_sha256 = "synthetic-test-model"

        def predict(self, obs, deterministic):
            return int(obs[0] > 0), None

    model = Stub()
    assert evaluate(model, tmp_path)["status"] == "no_arc_reviews"
    fleet = Fleet(tmp_path, "P03", model=model)
    fleet.decide(payload())
    assert fleet.history[0]["ppo_shadow"] == [1, 0]
    before, after = fleet.history[0]["ppo_inputs"]
    assert before[1:] == after[1:] and before[0] != after[0]
    assert evaluate(model, tmp_path)["changed"] == 1
    model.checkpoint_sha256 = "other"
    with pytest.raises(ValueError, match="checkpoint"):
        evaluate(model, tmp_path)

def test_private_seed_and_duplicate_review(tmp_path):
    from .replay import evaluate

    fleet = Fleet(tmp_path, "P03")
    fleet.decide(payload())
    assert set(fleet.view()["context"]) == {"version", "participant", "order", "audit"}
    assert len(fleet.view()["labels"]) == 17
    with fleet.path.open("a") as log:
        log.write(json.dumps(fleet.history[0]) + "\n")
    with pytest.raises(ValueError, match="Session mismatch"):
        evaluate(None, tmp_path)


def test_human_priority_under_scarcity(tmp_path):
    fleet = Fleet(tmp_path, "P04")
    before = fleet.snapshot()
    for row in before:
        row.update(recommended_action=4, orchestra_urgency=99)
    before[5]["orchestra_urgency"] = 5
    _, outcomes = fleet.plan(before, payload() | dict(robot=5, action=3, staff=10))
    assert outcomes[5]["executed_action"] == 3
    assert all(o["blocked"] for o in outcomes[:5])
    assert sum(o["crew_used"] for o in outcomes) == 10


def test_replay_intervention_whitelist(tmp_path):
    from .shadow import assessment

    fleet = Fleet(tmp_path, "P03")
    fleet.decide(payload())
    event = fleet.history[0]
    row = event["before"][0]
    review = event["human"] | dict(sensors={}, production_load=0, available=0)
    result = assessment(row, review)
    assert all(result[k] == row[k] for k in row)
    with pytest.raises(ValueError, match="stale"):
        assessment(row, review | dict(human_decision_expired=True))


def test_dashboard_history_is_bounded_observable_and_replayable(tmp_path):
    fleet = Fleet(tmp_path, "P09")
    for invalid in ("x" * 301, 42):
        with pytest.raises(ValueError):
            fleet.decide(payload() | dict(rationale=invalid))
    assert len(fleet.view()["frames"]) == 7
    for cycle in range(6, 72):
        fleet.decide(payload() | dict(cycle=cycle, action=0, staff=0, rationale="test"))
    view = fleet.view()
    assert len(view["history"]) == len(view["frames"]) == 64
    assert [f[0]["cycle"] for f in view["frames"]] == list(range(9, 73))
    for i, r in enumerate(view["frames"][-1]):
        assert set(r) == {"cycle", "state", "urgency", "current_a", "voltage_v", "wire_m_min"}
        assert r["current_a"] == view["robots"][i]["sensors"]["current_a"]
    assert view["history"][-1]["rationale"] == "test"
    assert Fleet(tmp_path, "P09").view() == view
