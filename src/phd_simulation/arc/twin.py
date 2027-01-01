"""Read only the local assembly's visual geometry. Coordinates are Gazebo metres, Z up."""
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from xml.etree import ElementTree as ET
import math

FACTORY = Path(__file__).resolve().parents[3] / "factory_simulation/mas_orchestra_digital_twin"
# The ROS package is outside src/ and also builds independently with colcon.
# Load its pure pose module by location without adding the ROS scripts to sys.path.
_spec = spec_from_file_location("cell_motion", FACTORY / "scripts/cell_motion.py")
_poses = module_from_spec(_spec)
_spec.loader.exec_module(_poses)
JOINTS, motion, target = _poses.JOINTS, _poses.motion, _poses.target

VISUAL = FACTORY / "meshes/welding_arm/visual"
WEB = VISUAL.parent / "web"
MESHES = {p.name: WEB / p.name if (WEB / p.name).is_file() else p for p in VISUAL.glob("*.stl")}


def numbers(s):
    symbols = {"${PI/2}": math.pi/2, "${-PI/2}": -math.pi/2}
    return [symbols[k] if k in symbols else float(k) for k in s.split()]


@lru_cache
def assembly():
    urdf = FACTORY / "urdf"
    layout = ET.parse(urdf / "multi_welding_arm.xacro")
    arm = ET.parse(urdf / "welding_arm_macro.xacro")
    bases = []
    for n in range(1, 7):
        origin = layout.find(f"./joint[@name='world_to_r{n}']/origin")
        bases.append(numbers(origin.get("xyz"))+numbers(origin.get("rpy")))
    chain = []
    for name in ("base", *JOINTS):
        joint = arm.find(".//joint[@name='${ns}/joint_"+name+"']")
        origin = joint.find("origin")
        link = joint.find("child").get("link")
        visual = arm.find(f".//link[@name='{link}']/visual")
        mesh = visual.find("geometry/mesh")
        asset = Path(mesh.get("filename")).name
        if asset not in MESHES:
            raise FileNotFoundError(asset)
        chain.append(dict(name=name, xyz=numbers(origin.get("xyz")), rpy=numbers(origin.get("rpy")),
                          axis=numbers(joint.find("axis").get("xyz")), mesh=asset,
                          scale=numbers(mesh.get("scale")), offset=numbers(visual.find("origin").get("xyz"))))
    world = ET.parse(FACTORY / "worlds/factory.world")
    props = []
    for model in ("conveyor_belt", "tubes"):
        for link in world.findall(f".//model[@name='{model}']/link"):
            for visual in link.findall("visual"):
                geometry = visual.find("geometry")
                size = geometry.findtext("box/size")
                dims = numbers(size) if size else [float(geometry.findtext("cylinder/"+k)) for k in ("radius","length")]
                props.append(dict(link=link.get("name"), part=visual.get("name"),
                                  pose=numbers(link.findtext("pose")), size=dims,
                                  offset=numbers(visual.findtext("pose","0 0 0 0 0 0"))))
    return dict(bases=bases, chain=chain, props=props)


def arm_state(index, cell, job, phase):
    service = cell.job or (job["action"] if job and job["staff"] else None)
    pose = motion(cell.state, service, cell.pieces, phase)
    return dict(**pose, angles=target(index, pose["mode"], pose["progress"]))
