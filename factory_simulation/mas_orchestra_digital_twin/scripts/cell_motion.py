"""Simulation-only pose contract for the web scene and Gazebo follower."""
import math

JOINTS = ("NAUO2", "NAUO4", "NAUO3", "NAUO5", "NAUO6", "NAUO7")
SERVICES = {1: "inspection", 2: "preventive", 3: "major", 4: "urgent", 5: "paused"}
MODES = {"IDLE": "idle", "READY": "ready", "INSPECTION": "inspection",
         "ALARM": "alarm", "COLLISION": "collision", "RECOVERY": "recovery",
         "PAUSED": "paused", "MAINTENANCE": "home"}


def motion(state, service, pieces, phase):
    if state in ("WELDING", "HIGH_LOAD"):
        direction = "welding_down" if pieces % 2 else "welding_up"
        return dict(mode=direction, progress=phase)
    if state == "MAINTENANCE":
        return dict(mode=SERVICES.get(service, "home"), progress=0.)
    return dict(mode=MODES[state], progress=0.)


def target(index, mode, progress=1.):
    """Six joint angles in URDF order, radians. Never command physical axes."""
    if not 0 <= index < 6 or not 0 <= progress <= 1:
        raise ValueError("Invalid cell snapshot")
    facing = 1.55 if index < 3 else 1.55 - math.pi
    side = 1 if index < 3 else -1
    if mode in ("welding_up", "welding_down"):
        t = progress if mode == "welding_up" else 1-progress
        sweep = .5 - .5*math.cos(t*math.pi)
        # Planar IK for the display torch, horizontal at the tube wall.
        # factory.world: centres 1.10 m apart, tube radius .15. Stay below the band.
        # welding_arm_macro.xacro: shoulder (.185, .975), upper arm .60,
        # forearm (.29+.36, .20), flange .0937. Display nozzle + arc .166.
        x = 1.10 - .15 - .185 - .0937 - .166
        z = 1.10 + .56*sweep - .975
        length = math.hypot(.65, .20)
        elbow = math.acos((x*x + z*z - .60**2 - length**2)/(1.2*length))
        shoulder = math.atan2(z, x) + math.atan2(length*math.sin(elbow), .60+length*math.cos(elbow))
        q2 = shoulder - math.pi/2
        q3 = math.pi/2 - elbow - math.atan2(.20, .65)
        return [facing, q2, q3, 0., -q2-q3, 0.]
    if mode in ("idle", "ready", "recovery"):
        return [facing, .9, -1., 0., 0., 0.]
    if mode == "inspection":
        return [facing, .68, -.68, 0., -.55, 0.]
    if mode in ("home", "preventive", "major", "urgent", "paused", "collision", "alarm"):
        return [facing+side*1.08, .82, -1.13, 0., -.64, 0.]
    raise ValueError("Unknown arm mode")
