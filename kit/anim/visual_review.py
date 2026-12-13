"""visual_review.py — Clean helper-free 3-view R6 visual reviewer (Front 3/4 | Side | Rear 3/4 Player).

Renders any R6 `.clip.json` on `assets/rigs/R6_IK.blend` in Blender with classic R6 part colors
(or rig material), subtle ground plane, ZERO widget/helper cubes, and outputs both:
- A 3-view synchronized animated GIF (`front3q | side | rear3q_player`)
- A multi-beat 3-view keyframe contact strip PNG for direct AI and owner visual critique.

CLI:
    python kit/anim/visual_review.py <clip.json> --gif <out.gif> --strip <out.png>
        [--size 288] [--flat] [--fps <fps>] [--blender <path>]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import blend_mirror as BM  # noqa: E402

# In R6_IK.blend (look_r6.py): Roblox (x, y, -z forward) maps to Blender (x, +y forward, z up).
# Camera distances + 42mm lens keep full feet & floor contact inside frame across combat/loco/rolls.
VIEW_CONFIGS = (
    ("FRONT 3/4", (5.8, 7.0, 3.8)),
    ("SIDE PROFILE", (9.4, 0.0, 2.9)),
    ("PLAYER REAR 3/4", (-4.8, -7.4, 4.4)),
)


def _blender_3view_script(clip_json: str, out_dir: str, size: int, flat: bool) -> str:
    return f'''
import json, os, sys
import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, {json.dumps(HERE)})
import clip as C
import look as LK
import look_r6 as LR

with open({json.dumps(clip_json)}, encoding="utf-8") as fh:
    clip = json.load(fh)
rig = C.load_rig("r6", {json.dumps(ROOT)})
arm = bpy.data.objects.get("Rig1")
for side in ("SoftIK.L", "SoftIK.R"):
    pb = arm.pose.bones.get(side)
    if pb is not None and "FK" in pb.keys():
        pb["FK"] = True
for thigh in ("Leg.R1", "Leg.L1"):
    tb = arm.pose.bones.get(thigh)
    if tb is not None and tb.constraints.get("IK") is not None:
        tb.constraints["IK"].mute = True

char_meshes = {{"Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"}}
for ob in bpy.data.objects:
    keep = (ob.name == arm.name) or (ob.type == "MESH" and ob.name in char_meshes)
    ob.hide_render = not keep
    ob.hide_viewport = not keep

if {str(bool(flat))}:
    for ob in bpy.data.objects:
        if ob.type == "MESH" and ob.name in LR.COLOURS:
            mat = bpy.data.materials.new("VR_" + ob.name)
            mat.diffuse_color = (*LR.COLOURS[ob.name], 1.0)
            mat.roughness = 0.65
            ob.data = ob.data.copy()
            ob.data.materials.clear()
            ob.data.materials.append(mat)

# Add clean matte floor plane at ground (Z=0 in Blender)
bpy.ops.mesh.primitive_plane_add(size=64.0, location=(0.0, 0.0, 0.0))
floor_ob = bpy.context.active_object
floor_ob.name = "ReviewFloor"
floor_mat = bpy.data.materials.new("ReviewFloorMat")
floor_mat.diffuse_color = (0.16, 0.17, 0.19, 1.0)
floor_mat.roughness = 0.9
floor_ob.data.materials.append(floor_mat)

hrp_rest = arm.data.bones["HumanoidRootPart"].matrix_local.translation.copy()
origin = Matrix.Translation(hrp_rest)
rest_local = {{part: arm.data.bones[LR.CONTROL[part]].matrix_local.copy() for part in LR.PARTS}}
deltas = LR.part_deltas(clip, rig)

sc = bpy.context.scene
sc.render.engine = "BLENDER_WORKBENCH"
sc.display.shading.light = "STUDIO"
sc.display.shading.color_type = "MATERIAL"
sc.render.resolution_x = {int(size)}
sc.render.resolution_y = {int(size)}
sc.render.image_settings.file_format = "PNG"
sc.view_settings.view_transform = "Standard"
if sc.world:
    sc.world.color = (0.21, 0.22, 0.25)

# Render real 3D weapon mesh + subtle motion trail whenever the clip carries a sword track
if isinstance(clip.get("sword"), dict) and (clip.get("sword") or {{}}).get("tip"):
    try:
        LK.add_weapon(sc, clip, 1, float(clip.get("fps") or 60.0), origin=hrp_rest)
    except Exception:
        pass

cam_data = bpy.data.cameras.new("ReviewCam")
cam = bpy.data.objects.new("ReviewCam", cam_data)
sc.collection.objects.link(cam)
cam_data.lens = 42.0
sc.camera = cam

views = {json.dumps([(label, list(loc)) for label, loc in VIEW_CONFIGS])}
os.makedirs({json.dumps(out_dir)}, exist_ok=True)
base_target_z = 2.4

# Pre-scan vertical peak so high-altitude moves (pullups, muscle-ups, flips) stay 100% framed
torso_frames = (clip.get("joints") or {{}}).get("Torso", {{}}).get("frames") or []
max_dy = max((float(fr[5]) for fr in torso_frames if len(fr) >= 7), default=0.0)
elev_lift = max(0.0, max_dy - 0.35)
dist_scale = 1.0 + min(0.65, elev_lift * 0.18)

# Optional visual-only horizontal bar prop ONLY when clip carries explicit `preview_bar: [x, y_stage, z_stage]`
pbar = clip.get("preview_bar")
if isinstance(pbar, (list, tuple)) and len(pbar) >= 3:
    bpy.ops.mesh.primitive_cylinder_add(
        radius=0.08,
        depth=5.6,
        location=(float(pbar[0]), float(pbar[2]), float(pbar[1])),
        rotation=(0.0, 1.5707963, 0.0),
    )
    bar_ob = bpy.context.active_object
    bar_ob.name = "ReviewBar"
    bar_mat = bpy.data.materials.new("ReviewBarMat")
    bar_mat.diffuse_color = (0.14, 0.15, 0.18, 1.0)
    bar_mat.roughness = 0.35
    bar_ob.data.materials.append(bar_mat)

for i, d in enumerate(deltas):
    sc.frame_set(1 + i)
    for part in LR.PARTS:
        delta = d.get(part, Matrix.Identity(4))
        pb = arm.pose.bones[LR.CONTROL[part]]
        pb.matrix = origin @ delta @ origin.inverted() @ rest_local[part]
        bpy.context.view_layer.update()
    # Track Torso horizontally & elevate camera smoothly for high-altitude moves so head/hands stay in frame
    torso_w = (arm.matrix_world @ arm.pose.bones[LR.CONTROL["Torso"]].matrix).translation
    track_xy = Vector((torso_w.x, torso_w.y, 0.0))
    z_cap = 2.4 + elev_lift * 1.0
    target = Vector((torso_w.x, torso_w.y, max(1.0, min(z_cap, torso_w.z - 0.25))))
    for v_idx, (_, loc) in enumerate(views):
        c_loc = Vector((loc[0] * dist_scale, loc[1] * dist_scale, loc[2] + elev_lift * 0.90)) + track_xy
        cam.location = c_loc
        cam.rotation_euler = (target - c_loc).to_track_quat("-Z", "Y").to_euler()
        sc.render.filepath = os.path.join({json.dumps(out_dir)}, f"v{{v_idx}}_{{i:04d}}.png")
        bpy.ops.render.render(write_still=True)
'''


def render_3view_review(
    clip_path: str,
    gif_out: str,
    strip_out: str | None = None,
    size: int = 288,
    flat: bool = True,
    blender_path: str | None = None,
) -> dict[str, Any]:
    """Render clean 3-view side-by-side animated GIF and multi-beat 3-view contact strip."""
    from PIL import Image, ImageDraw, ImageFont

    blender = BM.find_blender(blender_path)
    if not blender:
        raise FileNotFoundError("Blender not found")
    rig_blend = os.path.join(ROOT, "assets", "rigs", "R6_IK.blend")
    with open(clip_path, encoding="utf-8") as fh:
        clip_data = json.load(fh)
    n_frames = len(clip_data["times"])
    fps = int(clip_data.get("fps") or 60)

    font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 14) if os.path.exists(r"C:\Windows\Fonts\arial.ttf") else ImageFont.load_default()
    n_views = len(VIEW_CONFIGS)
    header_h = 28
    sep = 3
    w_tot = n_views * size + (n_views - 1) * sep
    h_tot = size + header_h

    combined_frames = []
    with tempfile.TemporaryDirectory() as tmp:
        frames_dir = os.path.join(tmp, "frames")
        py_path = os.path.join(tmp, "render_3view.py")
        with open(py_path, "w", encoding="utf-8") as fh:
            fh.write(_blender_3view_script(os.path.abspath(clip_path), frames_dir, size=size, flat=flat))
        proc = subprocess.run(
            [blender, "-b", rig_blend, "--disable-autoexec", "--python-exit-code", "2", "-P", py_path],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"3-view render failed ({proc.returncode}): {(proc.stderr or proc.stdout)[-400:]}")

        for i in range(n_frames):
            canvas = Image.new("RGB", (w_tot, h_tot), (22, 24, 28))
            draw = ImageDraw.Draw(canvas)
            for v_idx, (label, _) in enumerate(VIEW_CONFIGS):
                x0 = v_idx * (size + sep)
                tile = Image.open(os.path.join(frames_dir, f"v{v_idx}_{i:04d}.png")).convert("RGB")
                canvas.paste(tile, (x0, header_h))
                draw.text((x0 + 8, 6), f"{label}  f={i:02d}", fill=(235, 238, 244), font=font)
            combined_frames.append(canvas)

    os.makedirs(os.path.dirname(os.path.abspath(gif_out)), exist_ok=True)
    frame_ms = max(20, int(round(1000.0 / fps)))
    combined_frames[0].save(
        gif_out,
        save_all=True,
        append_images=combined_frames[1:],
        duration=[frame_ms] * (len(combined_frames) - 1) + [300],
        loop=0,
        disposal=2,
    )

    if strip_out:
        cols = min(6, n_frames)
        idxs = sorted({int(round(k * (n_frames - 1) / max(cols - 1, 1))) for k in range(cols)})
        # Stack 3 rows (one per camera view) x `len(idxs)` columns
        strip_w = len(idxs) * size
        strip_h = n_views * (size + header_h)
        strip_img = Image.new("RGB", (strip_w, strip_h), (22, 24, 28))
        draw_s = ImageDraw.Draw(strip_img)
        for v_idx, (label, _) in enumerate(VIEW_CONFIGS):
            y0 = v_idx * (size + header_h)
            for col_idx, f_idx in enumerate(idxs):
                x0 = col_idx * size
                full = combined_frames[f_idx]
                vx = v_idx * (size + sep)
                crop = full.crop((vx, header_h, vx + size, header_h + size))
                strip_img.paste(crop, (x0, y0 + header_h))
                draw_s.text((x0 + 8, y0 + 6), f"{label}  f={f_idx:02d}", fill=(235, 238, 244), font=font)
        os.makedirs(os.path.dirname(os.path.abspath(strip_out)), exist_ok=True)
        strip_img.save(strip_out)

    return {
        "schema": 1,
        "status": "pass",
        "clip": clip_path,
        "frames": n_frames,
        "gif": gif_out,
        "strip": strip_out,
        "summary": f"visual_review {clip_data.get('name')}: rendered {n_frames} 3-view frames -> {gif_out}",
        "next_action": "inspect the 3-view strip and GIF before passing gates",
    }


PAIR_VIEW_CONFIGS = (
    ("FRONT 3/4 DUEL", (8.2, 7.6, 4.4)),
    ("SIDE DUEL PROFILE", (12.8, 0.0, 3.2)),
    ("PLAYER REAR 3/4", (-6.2, -9.8, 5.0)),
)


def _blender_pair_3view_script(
    attacker_json: str,
    victim_json: str,
    out_dir: str,
    size: int,
    victim_offset: list[float],
    victim_yaw_deg: float,
    frame_indices: list[int],
) -> str:
    return f'''
import json, math, os, sys
import bpy
from mathutils import Euler, Matrix, Vector

sys.path.insert(0, {json.dumps(HERE)})
import clip as C
import look as LK
import look_r6 as LR

with open({json.dumps(attacker_json)}, encoding="utf-8") as fh:
    att_clip = json.load(fh)
with open({json.dumps(victim_json)}, encoding="utf-8") as fh:
    vic_clip = json.load(fh)
rig = C.load_rig("r6", {json.dumps(ROOT)})
sc = bpy.context.scene

def _prep_arm(arm_obj):
    for side in ("SoftIK.L", "SoftIK.R"):
        pb = arm_obj.pose.bones.get(side)
        if pb is not None and "FK" in pb.keys():
            pb["FK"] = True
    for thigh in ("Leg.R1", "Leg.L1"):
        tb = arm_obj.pose.bones.get(thigh)
        if tb is not None and tb.constraints.get("IK") is not None:
            tb.constraints["IK"].mute = True

arm_att = bpy.data.objects.get("Rig1")
_prep_arm(arm_att)

char_meshes = {{"Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"}}
for ob in bpy.data.objects:
    keep = (ob.name == arm_att.name) or (ob.type == "MESH" and ob.name in char_meshes)
    ob.hide_render = not keep
    ob.hide_viewport = not keep

# Attacker palette (classic bright R6)
for ob in bpy.data.objects:
    if ob.type == "MESH" and ob.name in LR.COLOURS:
        mat = bpy.data.materials.new("VR_Att_" + ob.name)
        mat.diffuse_color = (*LR.COLOURS[ob.name], 1.0)
        mat.roughness = 0.62
        ob.data = ob.data.copy()
        ob.data.materials.clear()
        ob.data.materials.append(mat)

# Clone the 6 R6 part meshes directly (unparented) for Victim in crimson/charcoal contrast palette.
# Driving each mesh directly via M_vic_place @ origin @ dv[part] @ origin^-1 @ rest_world[part]
# guarantees 100% exact rigid-body placement with zero duplicated-armature constraint/driver bugs.
vic_colours = {{
    "Head": (0.88, 0.74, 0.58),
    "Torso": (0.68, 0.11, 0.14),
    "Right Arm": (0.78, 0.22, 0.20),
    "Left Arm": (0.78, 0.22, 0.20),
    "Right Leg": (0.16, 0.17, 0.22),
    "Left Leg": (0.16, 0.17, 0.22),
}}
vo = {json.dumps([float(victim_offset[0]), float(victim_offset[1]), float(victim_offset[2])])}
vic_world_offset = Vector((vo[0], -vo[2], vo[1]))
vic_yaw_rad = math.radians({float(victim_yaw_deg)})
M_vic_place = Matrix.Translation(vic_world_offset) @ Matrix.Rotation(vic_yaw_rad, 4, "Z")

vic_meshes = {{}}
vic_rest_world = {{}}
for pname in char_meshes:
    src = bpy.data.objects.get(pname)
    if src is None:
        continue
    vic_rest_world[pname] = src.matrix_world.copy()
    dup = src.copy()
    dup.data = src.data.copy()
    dup.name = "Victim_" + pname
    dup.parent = None
    dup.modifiers.clear()
    dup.constraints.clear()
    mat = bpy.data.materials.new("VR_Vic_" + pname)
    mat.diffuse_color = (*vic_colours[pname], 1.0)
    mat.roughness = 0.62
    dup.data.materials.clear()
    dup.data.materials.append(mat)
    dup.hide_render = False
    dup.hide_viewport = False
    sc.collection.objects.link(dup)
    vic_meshes[pname] = dup

# Clean dojo arena floor
bpy.ops.mesh.primitive_plane_add(size=80.0, location=(0.0, 0.0, 0.0))
floor_ob = bpy.context.active_object
floor_ob.name = "ReviewFloor"
floor_mat = bpy.data.materials.new("ReviewFloorMat")
floor_mat.diffuse_color = (0.15, 0.16, 0.19, 1.0)
floor_mat.roughness = 0.9
floor_ob.data.materials.append(floor_mat)

hrp_rest = arm_att.data.bones["HumanoidRootPart"].matrix_local.translation.copy()
origin = Matrix.Translation(hrp_rest)
origin_inv = origin.inverted()
rest_local_att = {{part: arm_att.data.bones[LR.CONTROL[part]].matrix_local.copy() for part in LR.PARTS}}
deltas_att = LR.part_deltas(att_clip, rig)
deltas_vic = LR.part_deltas(vic_clip, rig)

sc.render.engine = "BLENDER_WORKBENCH"
sc.display.shading.light = "STUDIO"
sc.display.shading.color_type = "MATERIAL"
sc.render.resolution_x = {int(size)}
sc.render.resolution_y = {int(size)}
sc.render.image_settings.file_format = "PNG"
sc.view_settings.view_transform = "Standard"
if sc.world:
    sc.world.color = (0.19, 0.20, 0.24)

if isinstance(att_clip.get("sword"), dict) and (att_clip.get("sword") or {{}}).get("tip"):
    try:
        before_objs = set(bpy.data.objects)
        LK.add_weapon(sc, att_clip, 1, float(att_clip.get("fps") or 60.0), origin=hrp_rest)
        # Style impact hit flashes as crisp golden-amber anime sparks
        spark_mat = bpy.data.materials.new("VR_HitSpark")
        spark_mat.diffuse_color = (1.0, 0.72, 0.15, 1.0)
        spark_mat.roughness = 0.2
        for new_ob in set(bpy.data.objects) - before_objs:
            if new_ob.name.startswith("LookFlash"):
                new_ob.scale = (new_ob.scale[0] * 0.55, new_ob.scale[1] * 0.55, new_ob.scale[2] * 0.55)
                if new_ob.data and hasattr(new_ob.data, "materials"):
                    new_ob.data.materials.clear()
                    new_ob.data.materials.append(spark_mat)
    except Exception:
        pass

cam_data = bpy.data.cameras.new("PairCam")
cam = bpy.data.objects.new("PairCam", cam_data)
sc.collection.objects.link(cam)
cam_data.lens = 40.0
sc.camera = cam

views = {json.dumps([(label, list(loc)) for label, loc in PAIR_VIEW_CONFIGS])}
frame_indices = {json.dumps(frame_indices)}
os.makedirs({json.dumps(out_dir)}, exist_ok=True)
n_att = len(deltas_att)
n_vic = len(deltas_vic)

for i in frame_indices:
    sc.frame_set(1 + i)
    da = deltas_att[min(i, n_att - 1)]
    dv = deltas_vic[min(i, n_vic - 1)]
    for part in LR.PARTS:
        pb_a = arm_att.pose.bones[LR.CONTROL[part]]
        pb_a.matrix = origin @ da.get(part, Matrix.Identity(4)) @ origin_inv @ rest_local_att[part]
        bpy.context.view_layer.update()
    for part, dup in vic_meshes.items():
        dup.matrix_world = M_vic_place @ origin @ dv.get(part, Matrix.Identity(4)) @ origin_inv @ vic_rest_world[part]
    bpy.context.view_layer.update()

    ta = (arm_att.matrix_world @ arm_att.pose.bones[LR.CONTROL["Torso"]].matrix).translation
    tv = (M_vic_place @ origin @ dv.get("Torso", Matrix.Identity(4)) @ origin_inv @ Matrix.Translation(hrp_rest)).translation
    mid = (ta + tv) * 0.5
    sep_dist = (ta - tv).length
    zoom_scale = max(1.0, min(1.55, 0.85 + sep_dist / 10.5))
    track_xy = Vector((mid.x, mid.y, 0.0))
    target = Vector((mid.x, mid.y, max(1.2, min(2.5, mid.z - 0.25))))
    for v_idx, (_, loc) in enumerate(views):
        c_loc = Vector((loc[0] * zoom_scale, loc[1] * zoom_scale, loc[2] * (0.92 + 0.08 * zoom_scale))) + track_xy
        cam.location = c_loc
        cam.rotation_euler = (target - c_loc).to_track_quat("-Z", "Y").to_euler()
        sc.render.filepath = os.path.join({json.dumps(out_dir)}, f"v{{v_idx}}_{{i:04d}}.png")
        bpy.ops.render.render(write_still=True)
'''


def render_pair_3view(
    attacker_path: str,
    victim_path: str,
    gif_out: str,
    strip_out: str | None = None,
    victim_offset: tuple[float, float, float] = (0.0, 0.0, -3.5),
    victim_yaw_deg: float = 180.0,
    size: int = 288,
    fps_step: int = 2,
    strip_frames: list[tuple[int, str]] | None = None,
    blender_path: str | None = None,
) -> dict[str, Any]:
    """Render two synchronized R6 fighters (attacker + katana vs crimson victim) across 3 duel angles."""
    from PIL import Image, ImageDraw, ImageFont

    blender = BM.find_blender(blender_path)
    if not blender:
        raise FileNotFoundError("Blender not found")
    rig_blend = os.path.join(ROOT, "assets", "rigs", "R6_IK.blend")
    with open(attacker_path, encoding="utf-8") as fh:
        att_data = json.load(fh)
    with open(victim_path, encoding="utf-8") as fh:
        vic_data = json.load(fh)
    n_frames = max(len(att_data["times"]), len(vic_data["times"]))
    fps = float(att_data.get("fps") or 60.0)
    step = max(1, int(fps_step))
    gif_indices = list(range(0, n_frames, step))
    if gif_indices[-1] != n_frames - 1:
        gif_indices.append(n_frames - 1)

    extra_strip = [int(f) for f, _ in (strip_frames or []) if 0 <= int(f) < n_frames]
    render_indices = sorted(set(gif_indices) | set(extra_strip))

    font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 14) if os.path.exists(r"C:\Windows\Fonts\arial.ttf") else ImageFont.load_default()
    n_views = len(PAIR_VIEW_CONFIGS)
    header_h = 28
    sep = 3
    w_tot = n_views * size + (n_views - 1) * sep
    h_tot = size + header_h

    rendered_tiles: dict[int, list[Image.Image]] = {}
    with tempfile.TemporaryDirectory() as tmp:
        frames_dir = os.path.join(tmp, "frames")
        py_path = os.path.join(tmp, "render_pair_3view.py")
        with open(py_path, "w", encoding="utf-8") as fh:
            fh.write(
                _blender_pair_3view_script(
                    os.path.abspath(attacker_path),
                    os.path.abspath(victim_path),
                    frames_dir,
                    size=size,
                    victim_offset=list(victim_offset),
                    victim_yaw_deg=victim_yaw_deg,
                    frame_indices=render_indices,
                )
            )
        proc = subprocess.run(
            [blender, "-b", rig_blend, "--disable-autoexec", "--python-exit-code", "2", "-P", py_path],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"pair 3-view render failed ({proc.returncode}): {(proc.stderr or proc.stdout)[-500:]}")

        for i in render_indices:
            tiles = []
            for v_idx in range(n_views):
                tiles.append(Image.open(os.path.join(frames_dir, f"v{v_idx}_{i:04d}.png")).convert("RGB"))
            rendered_tiles[i] = tiles

    combined_frames = []
    for i in gif_indices:
        canvas = Image.new("RGB", (w_tot, h_tot), (22, 24, 28))
        draw = ImageDraw.Draw(canvas)
        for v_idx, (label, _) in enumerate(PAIR_VIEW_CONFIGS):
            x0 = v_idx * (size + sep)
            canvas.paste(rendered_tiles[i][v_idx], (x0, header_h))
            draw.text((x0 + 8, 6), f"{label}  f={i:03d} ({i / fps:.2f}s)", fill=(235, 238, 244), font=font)
        combined_frames.append(canvas)

    os.makedirs(os.path.dirname(os.path.abspath(gif_out)), exist_ok=True)
    frame_ms = max(25, int(round(1000.0 * step / fps)))
    combined_frames[0].save(
        gif_out,
        save_all=True,
        append_images=combined_frames[1:],
        duration=[frame_ms] * (len(combined_frames) - 1) + [450],
        loop=0,
        disposal=2,
    )

    if strip_out:
        if strip_frames:
            chosen = [(int(f), str(lbl)) for f, lbl in strip_frames if 0 <= int(f) < n_frames]
        else:
            cols = min(8, len(gif_indices))
            chosen = [(gif_indices[int(round(k * (len(gif_indices) - 1) / max(cols - 1, 1)))], f"f={gif_indices[int(round(k * (len(gif_indices) - 1) / max(cols - 1, 1)))]:03d}") for k in range(cols)]
        # Layout: if > 6 columns, render 2 compact side-by-side blocks (FRONT 3/4 + SIDE DUEL) or 3 rows if <= 6
        if len(chosen) <= 6:
            strip_w = len(chosen) * size
            strip_h = n_views * (size + header_h)
            strip_img = Image.new("RGB", (strip_w, strip_h), (22, 24, 28))
            draw_s = ImageDraw.Draw(strip_img)
            for v_idx, (v_label, _) in enumerate(PAIR_VIEW_CONFIGS):
                y0 = v_idx * (size + header_h)
                for col_idx, (f_idx, b_lbl) in enumerate(chosen):
                    x0 = col_idx * size
                    strip_img.paste(rendered_tiles[f_idx][v_idx], (x0, y0 + header_h))
                    draw_s.text((x0 + 6, y0 + 6), f"{b_lbl} | {v_label[:5]}", fill=(235, 238, 244), font=font)
        else:
            # 2-tier contact sheet: Row 0-1 = FRONT 3/4 DUEL (beats 1..N/2, N/2+1..N), Row 2-3 = SIDE DUEL PROFILE
            half = (len(chosen) + 1) // 2
            strip_w = half * size
            strip_h = 4 * (size + header_h)
            strip_img = Image.new("RGB", (strip_w, strip_h), (22, 24, 28))
            draw_s = ImageDraw.Draw(strip_img)
            for row_group, v_idx in enumerate((0, 1)):
                v_tag = "FRONT" if v_idx == 0 else "SIDE"
                for idx_c, (f_idx, b_lbl) in enumerate(chosen):
                    r = row_group * 2 + (idx_c // half)
                    c = idx_c % half
                    x0 = c * size
                    y0 = r * (size + header_h)
                    strip_img.paste(rendered_tiles[f_idx][v_idx], (x0, y0 + header_h))
                    draw_s.text((x0 + 6, y0 + 6), f"{b_lbl} [{v_tag}]", fill=(235, 238, 244), font=font)
        os.makedirs(os.path.dirname(os.path.abspath(strip_out)), exist_ok=True)
        strip_img.save(strip_out)

    return {
        "schema": 1,
        "status": "pass",
        "attacker": attacker_path,
        "victim": victim_path,
        "frames_total": n_frames,
        "frames_rendered": len(render_indices),
        "gif": gif_out,
        "strip": strip_out,
        "summary": f"visual_review pair: rendered {len(render_indices)} frames ({len(gif_indices)} GIF frames) -> {gif_out}",
    }


def render_pose_sheet(
    name: str,
    clip_path: str,
    out_dir: str,
    dossier: str | None = None,
    root: str = ROOT,
    blender_path: str | None = None,
) -> dict[str, Any]:
    """Run canonical `pose_sheet.py` (plan -> Blender look_r6.py --sheet -> pages) -> <out_dir>/pose_sheet.png."""
    blender = BM.find_blender(blender_path)
    if not blender:
        return {"schema": 1, "status": "fail", "summary": "render_pose_sheet: Blender not found"}
    rig_blend = os.path.join(root, "assets", "rigs", "R6_IK.blend")
    if not os.path.isfile(rig_blend):
        rig_blend = os.path.join(ROOT, "assets", "rigs", "R6_IK.blend")
    os.makedirs(out_dir, exist_ok=True)
    plan_cmd = [sys.executable, os.path.join(HERE, "pose_sheet.py"), "plan", name, "--clip", clip_path, "--out", out_dir]
    if dossier:
        plan_cmd.extend(["--dossier", dossier])
    p1 = subprocess.run(plan_cmd, cwd=root, capture_output=True, text=True)
    plan_json = os.path.join(out_dir, "plan.json")
    if p1.returncode != 0 or not os.path.isfile(plan_json):
        return {"schema": 1, "status": "fail", "summary": f"pose_sheet plan failed: {(p1.stderr or p1.stdout)[-240:]}"}

    b_cmd = [
        blender, "-b", rig_blend, "-noaudio", "--factory-startup",
        "-P", os.path.join(HERE, "look_r6.py"), "--",
        f"{name}.r6", "--clip", clip_path, "--out", out_dir, "--sheet", plan_json,
    ]
    p2 = subprocess.run(b_cmd, cwd=root, capture_output=True, text=True)
    if p2.returncode != 0:
        return {"schema": 1, "status": "fail", "summary": f"look_r6 --sheet failed: {(p2.stderr or p2.stdout)[-240:]}"}

    p3 = subprocess.run([sys.executable, "-I", os.path.join(HERE, "pose_sheet.py"), "pages", out_dir], cwd=root, capture_output=True, text=True)
    sheet_png = os.path.join(out_dir, "pose_sheet.png")
    if p3.returncode != 0 or not os.path.isfile(sheet_png):
        return {"schema": 1, "status": "fail", "summary": f"pose_sheet pages failed: {(p3.stderr or p3.stdout)[-240:]}"}
    return {
        "schema": 1,
        "status": "pass",
        "sheet": sheet_png,
        "dir": out_dir,
        "summary": f"pose_sheet {name}: rendered {sheet_png}",
    }


def main(argv: list[str]) -> int:
    if "--help" in argv or "-h" in argv or not argv:
        print(__doc__)
        return 0
    pos = []
    flags: dict[str, Any] = {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--gif", "--strip", "--size", "--blender") and i + 1 < len(argv):
            flags[a[2:]] = argv[i + 1]
            i += 2
        elif a == "--flat":
            flags["flat"] = True
            i += 1
        elif a.startswith("--"):
            i += 1
        else:
            pos.append(a)
            i += 1
    if not pos or "gif" not in flags:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "visual_review: needs <clip.json> --gif <out.gif>"}))
        return 2
    rep = render_3view_review(
        clip_path=pos[0],
        gif_out=flags["gif"],
        strip_out=flags.get("strip"),
        size=int(flags.get("size", 288)),
        flat=bool(flags.get("flat", True)),
        blender_path=flags.get("blender"),
    )
    print(json.dumps(rep))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
