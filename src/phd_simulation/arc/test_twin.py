"""The visual twin must follow dispatched actions, not forecasts or clicks."""
import json
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from .contract import SIGNALS, STATES
from .dashboard import server
from .shifts import ShiftFleet, Timing
from .simulation import DURATION, STAFF
from .twin import FACTORY, JOINTS, MESHES, VISUAL, assembly, motion, target


@pytest.fixture
def fleet(tmp_path):
    f = ShiftFleet(tmp_path, "P88", timing=Timing(interval=100, polls=4, poll_ms=500),
                   clock=lambda: 0.)
    try:
        yield f
    finally:
        f.close()


def tick(f, n):
    for _ in range(n):
        f.tick()


def test_assets_and_follower_api(fleet):
    with server(fleet, 0) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        def get(path):
            with urlopen(f"http://127.0.0.1:{http.server_port}/twin/"+path, timeout=5) as r:
                return r.read()
        try:
            spec = json.loads(get("assembly"))
            assert len(spec["bases"]) == 6 and len(spec["chain"]) == 7
            assert sum(p["part"] == "body" for p in spec["props"]) == 6
            assert json.loads(get("state"))["arms"] == [r["arm"] for r in fleet.view()["robots"]]
            for link in spec["chain"]:
                mesh = link["mesh"]
                data = get(mesh)
                assert len(data) == 84 + 50 * int.from_bytes(data[80:84], "little")
                # Simplification must preserve the CAD frame and extents, in mm.
                def bounds(path):
                    points = np.fromfile(path, dtype=[('n','3f'),('v','(3,3)f'),('a','u2')],
                                         offset=84)['v'].reshape(-1,3)
                    return np.array([points.min(0), points.max(0)])
                np.testing.assert_allclose(bounds(MESHES[mesh]), bounds(VISUAL/mesh), atol=3)
            with pytest.raises(HTTPError) as err:
                get("../dashboard.py")
            assert err.value.code == 404
        finally:
            http.shutdown()
            thread.join()


def test_controller_and_urdf_limits():
    arm = ET.parse(FACTORY / "urdf/welding_arm_macro.xacro")
    limits = [arm.find(".//joint[@name='${ns}/joint_"+j+"']/limit") for j in JOINTS]
    config = (FACTORY / "config/r1/controllers_multi.yaml").read_text()
    names = [line.strip()[2:] for line in config.splitlines() if "/joint_" in line]
    assert names == [f"r{i}/joint_{name}" for i in range(1,7) for name in JOINTS]
    for i in range(6):
        for state in STATES:
            for service in range(6):
                for phase in np.linspace(0.,1.,21):
                    pose = motion(state, service, 1, phase)
                    angles = target(i, **pose)
                    for q, limit in zip(angles, limits, strict=True):
                        assert float(limit.get("lower")) <= q <= float(limit.get("upper"))
        assert target(i,"welding_up",1.) == pytest.approx(target(i,"welding_down",0.))


def test_tool_reaches_tube_between_base_and_band():
    # Evaluate the joint chain independently of the planar inverse kinematics.
    from scipy.spatial.transform import Rotation

    spec = assembly()
    for i, base in enumerate(spec["bases"]):
        tube = next(p for p in spec["props"] if p["part"]=="body" and p["pose"][1]==base[1])
        heights = []
        for phase in np.linspace(0.,1.,21):
            p = np.array(base[:3])
            rotation = Rotation.from_euler("xyz", base[3:])
            angles = [0., *target(i, "welding_up", phase)]
            for link, angle in zip(spec["chain"], angles, strict=True):
                p += rotation.apply(link["xyz"])
                rotation *= Rotation.from_euler("xyz", link["rpy"])
                rotation *= Rotation.from_rotvec(np.array(link["axis"])*angle)
            tip = p + rotation.apply([.166,0.,0.])
            assert np.linalg.norm(tip[:2]-tube["pose"][:2]) == pytest.approx(tube["size"][0], abs=.001)
            heights.append(tip[2])
        assert np.all(np.diff(heights)>0)
        assert heights[0] > .65 and heights[-1] < 1.70


@pytest.mark.parametrize("action,mode", list(enumerate(["welding_down","inspection","preventive","major","urgent","paused"])))
def test_action_applies_at_boundary_then_resumes(fleet, action, mode):
    f = fleet
    assert f.view()["robots"][0]["manual"] is None
    f.start(manual=True)
    tick(f, 5)
    before = f.view()["robots"][0]
    body = dict(manual=before["manual"], cycle=1, action=action, robot=0)
    with pytest.raises(ValueError):
        f.decide(body | {"clicked_at":"invalid"})
    assert f.tickets[0] is None
    human = f.decide(body)
    assert human["robot_urgency"] == before["orchestra_urgency"]
    with pytest.raises(ValueError):
        f.decide(body)
    assert f.view()["robots"][0]["arm"]["mode"] == "welding_up"
    tick(f, 4)
    r = f.view()["robots"][0]
    assert r["arm"]["mode"] == mode
    assert f.motion_view()["arms"][0] == r["arm"]
    assert f.available() == 10-STAFF[action]
    assert set(f.frames[-1][0]["sensors"]) == set(SIGNALS)
    if action:
        assert r["manual"] is None and r["sensors"]["welding"] == r["sensors"]["servo"] == 0
        tick(f, DURATION[action]*4-1)
        assert f.history[-1]["outcome"]["executed_action"] == action
        tick(f, 5)
        assert f.view()["robots"][0]["sensors"]["welding"] == 1
        assert f.available() == 10


def test_alert_and_blocked_order(fleet):
    f = fleet
    f.start(manual=True)
    tick(f, 5)
    for i in range(4):
        f.open_review(i, 4, "prediction")
        r = f.view()["robots"][i]
        assert r["manual"] is None and r["sensors"]["welding"]
        f.decide(dict(ticket=r["ticket"], cycle=1, robot=i, action=4))
    tick(f, 4)
    modes = [arm["mode"] for arm in f.motion_view()["arms"][:4]]
    assert modes.count("urgent") == 3 and modes.count("paused") == 1
    tick(f, 3)
    assert sum(e["status"]=="blocked" for e in f.history) == 1


def test_operator_token_expires_and_interpolation_is_read_only(fleet):
    f = fleet
    f.start(manual=True)
    tick(f, 5)
    token = f.view()["robots"][0]["manual"]
    f.clock = lambda: .25
    pose = f.motion_view()["arms"][0]
    assert pose["progress"] == pytest.approx(1/6)
    assert f.poll == 5 and f.cells[0].pieces == 0
    tick(f, 3)
    with pytest.raises(ValueError):
        f.decide(dict(manual=token, robot=0, action=1, cycle=1))
    assert f.tickets[0] is None


def test_ros_message_adapter_without_ros_runtime(monkeypatch, fleet):
    """Stub ROS types only. Use the actual HTTP snapshot and manager code."""
    import runpy
    import sys
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    node = MagicMock()
    class StubNode:
        def __init__(self, name):
            pass

        def __getattr__(self, name):
            return getattr(node, name)

    monkeypatch.syspath_prepend(str(FACTORY / "scripts"))
    monkeypatch.setitem(sys.modules, "rclpy", MagicMock())
    monkeypatch.setitem(sys.modules, "rclpy.node", SimpleNamespace(Node=StubNode))
    monkeypatch.setitem(sys.modules, "std_msgs.msg", SimpleNamespace(String=str))
    monkeypatch.setitem(sys.modules, "trajectory_msgs.msg", SimpleNamespace(
        JointTrajectory=lambda: SimpleNamespace(joint_names=[], points=[]),
        JointTrajectoryPoint=lambda: SimpleNamespace(positions=[], time_from_start=SimpleNamespace())))
    manager = runpy.run_path(str(FACTORY / "scripts/welding_cell_manager.py"))["WeldingCellManager"]
    node.declare_parameter.return_value.value = ""
    standalone = manager()
    assert standalone.cycle_time == node.create_timer.call_args.args[0]
    standalone.command_callback(SimpleNamespace(data="inspection_r4"))
    assert standalone.states["r4"] == "inspection"
    standalone.command_callback(SimpleNamespace(data="continue_r4"))
    assert not standalone.maintenance["r4"]

    with server(fleet, 0) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            node.declare_parameter.return_value.value = f"http://127.0.0.1:{http.server_port}"
            node.get_parameter.return_value.value = False
            with pytest.raises(ValueError):
                manager()
            node.get_parameter.return_value.value = True
            follower = manager()
            publisher = follower.trajectory_pub
            publisher.reset_mock()
            publisher.get_subscription_count.return_value = 1
            fleet.start(manual=True)
            tick(fleet, 6)
            follower.follow_dashboard()
            frame = publisher.publish.call_args.args[0]
            assert len(frame.joint_names) == len(frame.points[0].positions) == 36
            assert frame.points[0].positions == [v for arm in fleet.motion_view()["arms"] for v in arm["angles"]]
            follower.command_callback(SimpleNamespace(data="maintenance_r1"))
            follower.follow_dashboard()
            assert publisher.publish.call_count == 1 and not follower.maintenance["r1"]
        finally:
            http.shutdown()
            thread.join()
