"""prop_lookdev.py -- 6-Panel Cycles GPU Lookdev Inspection Sheet for World 3D Props.

Runs inside Blender (zero PIL dependency):
    blender -b --factory-startup --python-exit-code 2 -P kit/world/prop3d/qa/prop_lookdev.py --
        <model.glb|.gltf|.fbx> <out_sheet.png> [--tile 512] [--samples 24]

Renders a 3x2 studio inspection contact sheet:
  Row 1: Hero Front 3/4 · Rear 3/4 · Left Profile
  Row 2: Right Profile · Top-Down · Neutral Studio Clay (geometry/normal inspection)
"""

from __future__ import annotations

import json
import math
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Vector


def _opt(argv: list[str], flag: str, default):
    if flag in argv:
        idx = argv.index(flag)
        if idx + 1 < len(argv):
            return type(default)(argv[idx + 1])
    return default


def _configure_cycles(scene, samples: int) -> str:
    scene.render.engine = "CYCLES"
    scene.cycles.samples = int(samples)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.03
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 3
    backend = "CPU"
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for dev_type in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
            try:
                prefs.compute_device_type = dev_type
                prefs.get_devices()
                gpu_devs = [d for d in prefs.devices if d.type == dev_type]
                if gpu_devs:
                    for d in prefs.devices:
                        d.use = (d.type == dev_type)
                    scene.cycles.device = "GPU"
                    backend = dev_type
                    break
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        scene.cycles.device = "CPU"
    return backend


def _load_mesh(path: str):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    else:
        raise ValueError(f"Unsupported format: {ext}")
    objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not objs:
        raise ValueError(f"No mesh objects in {path}")
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    if len(objs) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    # Recentre bottom-centre to origin for consistent turntable framing
    vs = [v.co for v in obj.data.vertices]
    lo = Vector((min(v.x for v in vs), min(v.y for v in vs), min(v.z for v in vs)))
    hi = Vector((max(v.x for v in vs), max(v.y for v in vs), max(v.z for v in vs)))
    center = (lo + hi) * 0.5
    span = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z, 1e-3)
    return obj, center, span, lo, hi


def _setup_studio_lighting(scene, center: Vector, span: float):
    world = bpy.data.worlds.new("LookdevWorld")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None)
    if bg:
        bg.inputs["Color"].default_value = (0.09, 0.10, 0.12, 1.0)
        bg.inputs["Strength"].default_value = 0.85

    # Neutral cyclorama floor disc
    bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=span * 3.5, depth=span * 0.04, location=(center.x, center.y, -span * 0.02))
    floor = bpy.context.active_object
    fmat = bpy.data.materials.new("StudioFloor")
    fmat.use_nodes = True
    fbsdf = next(n for n in fmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    fbsdf.inputs["Base Color"].default_value = (0.14, 0.15, 0.17, 1.0)
    fbsdf.inputs["Roughness"].default_value = 0.62
    floor.data.materials.append(fmat)

    # 3-point studio area lighting (warm key, cool fill, crisp rim)
    lights = [
        ("KeyLight", (1.6, -1.8, 1.8), (1.0, 0.96, 0.90), 55.0 * (span ** 2), span * 1.1),
        ("FillLight", (-1.8, -1.2, 1.1), (0.76, 0.88, 1.0), 22.0 * (span ** 2), span * 1.5),
        ("RimLight", (0.2, 2.0, 1.4), (0.88, 0.95, 1.0), 34.0 * (span ** 2), span * 1.0),
    ]
    for name, off, color, energy, size in lights:
        ld = bpy.data.lights.new(name, "AREA")
        ld.color = color
        ld.energy = energy
        ld.size = size
        lo_obj = bpy.data.objects.new(name, ld)
        scene.collection.objects.link(lo_obj)
        lo_obj.location = center + Vector(off) * span
        lo_obj.rotation_euler = (center - lo_obj.location).to_track_quat("-Z", "Y").to_euler()


def _make_clay_material():
    mat = bpy.data.materials.new("StudioClay")
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (0.48, 0.49, 0.52, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.45
    bsdf.inputs["Metallic"].default_value = 0.0
    return mat


def _read_png_rgba(path: str, tile: int) -> np.ndarray:
    im = bpy.data.images.load(path)
    try:
        arr = np.empty(tile * tile * 4, dtype=np.float32)
        im.pixels.foreach_get(arr)
        return arr.reshape((tile, tile, 4))
    finally:
        bpy.data.images.remove(im)


def main(argv: list[str]) -> int:
    t0 = time.time()
    if len(argv) < 2:
        print(json.dumps({"status": "fail", "summary": "prop_lookdev: usage <model> <out_sheet.png>", "next_action": "pass model and output path"}))
        return 1
    src = os.path.abspath(argv[0])
    dst = os.path.abspath(argv[1])
    tile = int(_opt(argv, "--tile", 512))
    samples = int(_opt(argv, "--samples", 24))

    if not os.path.isfile(src):
        print(json.dumps({"status": "fail", "summary": f"prop_lookdev: file not found: {src}", "next_action": "check model path"}))
        return 1

    os.makedirs(os.path.dirname(dst), exist_ok=True)
    obj, center, span, lo, hi = _load_mesh(src)
    scene = bpy.context.scene
    backend = _configure_cycles(scene, samples)
    scene.render.resolution_x = tile
    scene.render.resolution_y = tile
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "AgX"

    # Place floor right beneath object bottom
    _setup_studio_lighting(scene, center, span)
    floor = next((o for o in scene.objects if o.name.startswith("Cylinder")), None)
    if floor:
        floor.location.z = lo.z - span * 0.02

    cam_data = bpy.data.cameras.new("LookdevCam")
    cam_data.lens = 50.0
    cam = bpy.data.objects.new("LookdevCam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam

    dist = span * 1.95
    views = [
        ("front_3q", Vector((0.72, -0.95, 0.42))),
        ("rear_3q", Vector((-0.72, 0.95, 0.42))),
        ("left", Vector((-1.15, 0.0, 0.20))),
        ("right", Vector((1.15, 0.0, 0.20))),
        ("top", Vector((0.0, -0.25, 1.35))),
        ("clay_3q", Vector((0.72, -0.95, 0.42))),
    ]

    orig_mats = list(obj.data.materials)
    clay_mat = _make_clay_material()
    tmp_dir = os.path.join(os.path.dirname(dst), "_lookdev_tiles")
    os.makedirs(tmp_dir, exist_ok=True)

    tiles = []
    for label, dvec in views:
        if label == "clay_3q":
            obj.data.materials.clear()
            obj.data.materials.append(clay_mat)
        else:
            obj.data.materials.clear()
            for m in orig_mats:
                obj.data.materials.append(m)
        cam.location = center + dvec.normalized() * dist
        cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
        tile_path = os.path.join(tmp_dir, f"{label}.png")
        scene.render.filepath = tile_path
        bpy.ops.render.render(write_still=True)
        tiles.append(_read_png_rgba(tile_path, tile))

    # Stitch 3x2 grid (Blender image buffer is bottom-up: row 0 = bottom, row 1 = top)
    grid = np.zeros((tile * 2, tile * 3, 4), dtype=np.float32)
    # Top row: front_3q, rear_3q, left
    grid[tile:tile * 2, 0:tile] = tiles[0]
    grid[tile:tile * 2, tile:tile * 2] = tiles[1]
    grid[tile:tile * 2, tile * 2:tile * 3] = tiles[2]
    # Bottom row: right, top, clay_3q
    grid[0:tile, 0:tile] = tiles[3]
    grid[0:tile, tile:tile * 2] = tiles[4]
    grid[0:tile, tile * 2:tile * 3] = tiles[5]

    out_im = bpy.data.images.new("LookdevSheet", width=tile * 3, height=tile * 2, alpha=False)
    out_im.pixels.foreach_set(grid.ravel())
    out_im.filepath_raw = dst
    out_im.file_format = "PNG"
    out_im.save()
    bpy.data.images.remove(out_im)

    elapsed = round(time.time() - t0, 2)
    report = {
        "status": "pass",
        "summary": f"prop lookdev: 6-view sheet ({tile * 3}x{tile * 2}, CYCLES/{backend}) -> {dst.replace(chr(92), '/')} ({elapsed}s)",
        "next_action": f"LOOK at {dst.replace(chr(92), '/')} before placing the prop in a world",
        "sheet": dst.replace("\\", "/"),
        "views": [v[0] for v in views],
        "backend": backend,
        "samples": samples,
        "time_s": elapsed,
    }
    print(json.dumps(report), flush=True)
    return 0


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    try:
        sys.exit(main(argv))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"status": "fail", "summary": f"prop_lookdev crashed: {exc}", "next_action": "read error above"}), flush=True)
        sys.exit(2)
