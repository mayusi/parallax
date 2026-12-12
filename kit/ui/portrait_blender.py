"""portrait_blender.py — Headless Blender Cycles studio renderer for Parallax UI v10 ``portrait.py``.

Invoked headless by ``kit/ui/portrait.py``:
    blender -b --factory-startup --python-exit-code 2 -P kit/ui/portrait_blender.py -- --config <cfg.json>

Imports any 3D mesh/scene (``.blend``, ``.glb``, ``.gltf``, ``.obj``, ``.fbx``), evaluates its
tight world-space bounding box, positions a telephoto or orthographic portrait camera via the
shared ``compute_shot_framing`` math in ``portrait.py``, builds a ``lookdev.py``-compatible
3-point hero rim studio rig on a transparent Cycles film, and renders ``<piece>_raw.png``
plus an optional normalized ``<piece>_depth.png`` pass.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import tempfile
import time

import bpy  # noqa: E402
import mathutils  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import lookdev  # noqa: E402
from portrait import compute_shot_framing, hex_to_linear_rgb  # noqa: E402


def _clear_scene() -> None:
    """Remove all default factory-startup objects cleanly."""
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    for me in list(bpy.data.meshes):
        if me.users == 0:
            bpy.data.meshes.remove(me)


def _import_model(model_path: str) -> list[bpy.types.Object]:
    """Import a .blend, .glb, .gltf, .obj, or .fbx asset and return the newly added objects."""
    ext = os.path.splitext(model_path)[1].lower()
    before = set(bpy.data.objects)

    if ext == ".blend":
        with bpy.data.libraries.load(model_path, link=False) as (data_from, data_to):
            data_to.objects = list(data_from.objects)
        scene = bpy.context.scene
        imported: list[bpy.types.Object] = []
        for ob in data_to.objects:
            if ob is None:
                continue
            if ob.type in ("CAMERA", "LIGHT"):
                bpy.data.objects.remove(ob, do_unlink=True)
                continue
            if ob.name not in scene.collection.objects:
                scene.collection.objects.link(ob)
            imported.append(ob)
        return imported

    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=model_path)
    elif ext == ".obj":
        if hasattr(bpy.ops.wm, "obj_import"):
            bpy.ops.wm.obj_import(filepath=model_path)
        else:
            bpy.ops.import_scene.obj(filepath=model_path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=model_path)
    else:
        raise ValueError(f"Unsupported 3D model extension '{ext}' for {model_path}")

    added = [ob for ob in bpy.data.objects if ob not in before]
    # Remove any cameras or lights embedded inside GLTF/FBX scenes so our studio rig owns the look
    kept: list[bpy.types.Object] = []
    for ob in added:
        if ob.type in ("CAMERA", "LIGHT"):
            bpy.data.objects.remove(ob, do_unlink=True)
        else:
            kept.append(ob)
    return kept


def _ensure_materials(objects: list[bpy.types.Object], default_preset: str = "gunmetal") -> None:
    """Assign a rich lookdev.py PBR shader to any imported mesh that lacks materials."""
    fallback_mat = None
    for ob in objects:
        if ob.type != "MESH":
            continue
        has_mat = bool(ob.data.materials) and any(m is not None for m in ob.data.materials)
        if not has_mat:
            if fallback_mat is None:
                try:
                    fallback_mat = lookdev.build_wear_material(
                        "portrait_default_mat",
                        default_preset,
                        overrides={"roughness": 0.30, "wear_edge": 0.55, "patina": 0.35},
                    )
                except Exception:  # noqa: BLE001
                    fallback_mat = bpy.data.materials.new("portrait_default_mat")
                    fallback_mat.use_nodes = True
                    bsdf = fallback_mat.node_tree.nodes.get("Principled BSDF")
                    if bsdf is not None:
                        bsdf.inputs["Base Color"].default_value = (0.38, 0.40, 0.46, 1.0)
                        bsdf.inputs["Metallic"].default_value = 0.72
                        bsdf.inputs["Roughness"].default_value = 0.28
            ob.data.materials.clear()
            ob.data.materials.append(fallback_mat)


def _compute_world_bbox(objects: list[bpy.types.Object]) -> tuple[list[float], list[float], int, int]:
    """Compute exact evaluated world-space bounding box across all visible mesh objects."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()

    min_v = [float("inf"), float("inf"), float("inf")]
    max_v = [float("-inf"), float("-inf"), float("-inf")]
    mesh_count = 0
    tri_count = 0

    for ob in objects:
        if ob.type != "MESH" or ob.hide_render:
            continue
        mesh_count += 1
        ob_eval = ob.evaluated_get(depsgraph)
        me = ob_eval.to_mesh()
        try:
            mw = ob_eval.matrix_world
            if len(me.vertices) > 0:
                me.calc_loop_triangles()
                tri_count += len(me.loop_triangles)
                for v in me.vertices:
                    wco = mw @ v.co
                    if wco.x < min_v[0]:
                        min_v[0] = wco.x
                    if wco.y < min_v[1]:
                        min_v[1] = wco.y
                    if wco.z < min_v[2]:
                        min_v[2] = wco.z
                    if wco.x > max_v[0]:
                        max_v[0] = wco.x
                    if wco.y > max_v[1]:
                        max_v[1] = wco.y
                    if wco.z > max_v[2]:
                        max_v[2] = wco.z
            else:
                for corner in ob.bound_box:
                    wco = mw @ mathutils.Vector(corner)
                    for i in range(3):
                        min_v[i] = min(min_v[i], wco[i])
                        max_v[i] = max(max_v[i], wco[i])
        finally:
            ob_eval.to_mesh_clear()

    if mesh_count == 0 or not all(math.isfinite(x) for x in min_v + max_v):
        raise RuntimeError("No visible mesh geometry found in imported model")

    # Guard degenerate zero-thickness axes
    for i in range(3):
        if max_v[i] - min_v[i] < 1e-5:
            min_v[i] -= 0.05
            max_v[i] += 0.05

    return min_v, max_v, mesh_count, tri_count


def _setup_studio_world(scene: bpy.types.Scene, world_env: str | None = None, strength: float = 0.45) -> None:
    """Create a subtle studio environment world shader compatible with lookdev.py."""
    world = bpy.data.worlds.new("portrait_studio_world")
    scene.world = world
    world.use_nodes = True
    wn, wl = world.node_tree.nodes, world.node_tree.links
    bg = wn.get("Background")
    if bg is None:
        wn.clear()
        out = wn.new("ShaderNodeOutputWorld")
        bg = wn.new("ShaderNodeBackground")
        wl.new(bg.outputs["Background"], out.inputs["Surface"])

    tc = wn.new("ShaderNodeTexCoord")
    sep = wn.new("ShaderNodeSeparateXYZ")
    wl.new(tc.outputs["Generated"], sep.inputs["Vector"])
    grad = wn.new("ShaderNodeValToRGB")
    grad.color_ramp.elements[0].position = 0.0
    grad.color_ramp.elements[0].color = (0.06, 0.07, 0.09, 1.0)
    grad.color_ramp.elements[1].position = 1.0
    grad.color_ramp.elements[1].color = (0.28, 0.30, 0.36, 1.0)
    mid = grad.color_ramp.elements.new(0.5)
    mid.color = (0.14, 0.15, 0.19, 1.0)
    wl.new(sep.outputs["Z"], grad.inputs["Fac"])

    if world_env and os.path.isfile(world_env):
        env = wn.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(os.path.abspath(world_env), check_existing=True)
        wl.new(tc.outputs["Generated"], env.inputs["Vector"])
        mix = wn.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.inputs["Factor"].default_value = 0.55
        wl.new(grad.outputs["Color"], mix.inputs["A"])
        wl.new(env.outputs["Color"], mix.inputs["B"])
        wl.new(mix.outputs["Result"], bg.inputs["Color"])
    else:
        wl.new(grad.outputs["Color"], bg.inputs["Color"])

    bg.inputs["Strength"].default_value = float(strength)


def _add_area_light(
    scene: bpy.types.Scene,
    name: str,
    loc: tuple[float, float, float],
    target: tuple[float, float, float],
    energy: float,
    color: tuple[float, float, float],
    size: float,
) -> bpy.types.Object:
    ld = bpy.data.lights.new(name, "AREA")
    ld.energy = float(energy)
    ld.color = tuple(color)
    ld.size = max(0.05, float(size))
    lo = bpy.data.objects.new(name, ld)
    scene.collection.objects.link(lo)
    lo.location = loc
    direction = mathutils.Vector(target) - mathutils.Vector(loc)
    lo.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    return lo


def _add_specular_strip(
    scene: bpy.types.Scene,
    target: tuple[float, float, float],
    cam_right: tuple[float, float, float],
    cam_up: tuple[float, float, float],
    cam_fwd: tuple[float, float, float],
    span: float,
) -> bpy.types.Object:
    """Invisible-to-camera overhead emissive strip card to catch clean specular bands on metals."""
    t = mathutils.Vector(target)
    r = mathutils.Vector(cam_right)
    u = mathutils.Vector(cam_up)
    f = mathutils.Vector(cam_fwd)
    center = t + u * (span * 1.45) - f * (span * 0.35)
    hw = r * (span * 1.4)
    hd = f * (span * 0.45)
    verts = [
        tuple(center - hw - hd),
        tuple(center + hw - hd),
        tuple(center + hw + hd),
        tuple(center - hw + hd),
    ]
    me = bpy.data.meshes.new("portrait_spec_strip")
    me.from_pydata(verts, [], [(0, 1, 2, 3)])
    ob = bpy.data.objects.new("portrait_spec_strip", me)
    scene.collection.objects.link(ob)

    mat = bpy.data.materials.new("portrait_spec_strip_mat")
    mat.use_nodes = True
    mn, ml = mat.node_tree.nodes, mat.node_tree.links
    mn.clear()
    out_n = mn.new("ShaderNodeOutputMaterial")
    em_n = mn.new("ShaderNodeEmission")
    em_n.inputs["Color"].default_value = (1.0, 0.98, 0.94, 1.0)
    em_n.inputs["Strength"].default_value = 4.2
    ml.new(em_n.outputs["Emission"], out_n.inputs["Surface"])
    ob.data.materials.append(mat)
    ob.visible_camera = False
    return ob


def _setup_depth_compositor(scene: bpy.types.Scene, tmp_dir: str) -> None:
    """Wire a normalized Z-depth pass output compatible with both Blender 5.x and 4.x."""
    scene.view_layers[0].use_pass_z = True
    is_b5 = hasattr(scene, "compositing_node_group")
    if is_b5:
        nt = bpy.data.node_groups.new("PortraitDepthComp", "CompositorNodeTree")
        scene.compositing_node_group = nt
        nt.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        comp_out = nt.nodes.new("NodeGroupOutput")
        comp_in = comp_out.inputs["Image"]
    else:
        scene.use_nodes = True
        nt = scene.node_tree
        nt.nodes.clear()
        comp_out = nt.nodes.new("CompositorNodeComposite")
        comp_in = comp_out.inputs["Image"]

    rl = nt.nodes.new("CompositorNodeRLayers")
    nt.links.new(rl.outputs["Image"], comp_in)

    norm = nt.nodes.new("CompositorNodeNormalize")
    nt.links.new(rl.outputs["Depth"], norm.inputs["Value"])

    of = nt.nodes.new("CompositorNodeOutputFile")
    if hasattr(of.format, "media_type"):
        of.format.media_type = "IMAGE"
    of.format.file_format = "PNG"
    of.format.color_mode = "RGBA"
    if hasattr(of, "directory"):
        of.directory = tmp_dir
        of.file_name = ""
        of.file_output_items.new("RGBA", "depth")
        nt.links.new(norm.outputs["Value"], of.inputs["depth"])
    else:
        of.base_path = tmp_dir
        of.file_slots.clear()
        of.file_slots.new("depth")
        nt.links.new(norm.outputs["Value"], of.inputs[-1])


def _render_portrait(cfg: dict) -> dict:
    t0 = time.time()
    _clear_scene()
    scene = bpy.context.scene

    model_path = cfg["model_path"]
    shot = cfg.get("shot", "hero")
    fov = float(cfg.get("fov", 35.0))
    key_angle = float(cfg.get("key_angle", -45.0))
    size = int(cfg.get("size", 1024))
    samples = max(4, int(cfg.get("samples", 48)))
    rim_hex = cfg.get("rim", "#66ccff")
    raw_out = os.path.abspath(cfg["raw_out"])
    depth_out = os.path.abspath(cfg["depth_out"]) if cfg.get("depth_out") else None
    default_preset = cfg.get("default_material", "gunmetal")
    world_env = cfg.get("world_env")

    imported = _import_model(model_path)
    _ensure_materials(imported, default_preset=default_preset)
    bbox_min, bbox_max, mesh_count, tri_count = _compute_world_bbox(imported)

    framing = compute_shot_framing(bbox_min, bbox_max, shot=shot, fov=fov, key_angle=key_angle)

    # Configure portrait camera
    cam_data = bpy.data.cameras.new("portrait_cam")
    cam_data.type = framing["projection"]
    cam_data.clip_start = float(framing["clip_start"])
    cam_data.clip_end = float(framing["clip_end"])
    cam_data.sensor_fit = "AUTO"
    cam_data.sensor_width = 36.0
    if framing["projection"] == "ORTHO":
        cam_data.ortho_scale = float(framing["ortho_scale"])
    else:
        cam_data.lens_unit = "FOV"
        cam_data.angle = math.radians(float(framing["fov"]))

    cam_obj = bpy.data.objects.new("portrait_cam", cam_data)
    scene.collection.objects.link(cam_obj)
    cam_loc = mathutils.Vector(framing["camera_location"])
    target = mathutils.Vector(framing["target"])
    cam_obj.location = cam_loc
    cam_obj.rotation_euler = (target - cam_loc).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam_obj

    # Configure lookdev-compatible 3-point hero rim studio rig
    _setup_studio_world(scene, world_env=world_env, strength=0.42)
    span = max(0.25, float(framing["span"]))
    energy_scale = span * span
    rim_rgb = hex_to_linear_rgb(rim_hex)
    lights = framing["lights"]

    _add_area_light(
        scene,
        "portrait_key",
        tuple(lights["key"]),
        tuple(framing["target"]),
        energy=520.0 * energy_scale,
        color=(1.0, 0.96, 0.90),
        size=span * 1.15,
    )
    _add_area_light(
        scene,
        "portrait_fill",
        tuple(lights["fill"]),
        tuple(framing["target"]),
        energy=165.0 * energy_scale,
        color=(0.82, 0.88, 1.0),
        size=span * 1.65,
    )
    _add_area_light(
        scene,
        "portrait_rim",
        tuple(lights["rim"]),
        tuple(framing["target"]),
        energy=780.0 * energy_scale,
        color=rim_rgb,
        size=span * 0.85,
    )
    _add_specular_strip(
        scene,
        tuple(framing["target"]),
        tuple(framing["basis"]["right"]),
        tuple(framing["basis"]["up"]),
        tuple(framing["basis"]["forward"]),
        span=span,
    )

    # Configure Cycles transparent studio render
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 2
    scene.cycles.transmission_bounces = 2
    scene.cycles.transparent_max_bounces = 4
    try:
        scene.cycles.use_denoising = True
    except Exception:  # noqa: BLE001
        pass

    scene.render.film_transparent = True
    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    for vt in ("AgX", "Filmic", "Standard"):
        try:
            scene.view_settings.view_transform = vt
            break
        except Exception:  # noqa: BLE001
            continue
    scene.view_settings.exposure = 0.15

    depth_tmp = None
    if depth_out:
        depth_tmp = tempfile.mkdtemp(prefix="parallax_portrait_depth_")
        _setup_depth_compositor(scene, depth_tmp)

    os.makedirs(os.path.dirname(raw_out) or ".", exist_ok=True)
    scene.render.filepath = raw_out
    bpy.ops.render.render(write_still=True)

    written_depth = None
    if depth_out and depth_tmp:
        try:
            for fn in sorted(os.listdir(depth_tmp)):
                if fn.startswith("depth") and fn.lower().endswith(".png"):
                    os.makedirs(os.path.dirname(depth_out) or ".", exist_ok=True)
                    shutil.copyfile(os.path.join(depth_tmp, fn), depth_out)
                    written_depth = depth_out
                    break
        finally:
            shutil.rmtree(depth_tmp, ignore_errors=True)

    return {
        "mesh_count": mesh_count,
        "triangle_count": tri_count,
        "bbox": {"min": [round(v, 5) for v in bbox_min], "max": [round(v, 5) for v in bbox_max]},
        "framing": framing,
        "raw_out": raw_out,
        "depth_out": written_depth,
        "render_seconds": round(time.time() - t0, 2),
    }


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--meta-out", required=True)
    args = ap.parse_args(argv)

    with open(args.config, encoding="utf-8") as fh:
        cfg = json.load(fh)

    meta = _render_portrait(cfg)
    with open(args.meta_out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(meta, fh, indent=1)
    print("PORTRAIT_DONE", meta["mesh_count"], meta["triangle_count"], meta["render_seconds"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
