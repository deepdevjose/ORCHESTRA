"""Run in background Blender with --factory-startup. Only exports web display copies."""
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[1] / "meshes/welding_arm"
DEST = ROOT / "web"
DEST.mkdir(exist_ok=True)
for source in sorted((ROOT / "visual").glob("*.stl")):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.stl_import(filepath=str(source), forward_axis='Y', up_axis='Z')
    arm = bpy.context.active_object
    count = len(arm.data.polygons)
    if count <= 2600:
        continue
    modifier = arm.modifiers.new('Web display', 'DECIMATE')
    modifier.ratio = 2600 / count
    bpy.ops.wm.stl_export(filepath=str(DEST / source.name), apply_modifiers=True,
                          forward_axis='Y', up_axis='Z')
