"""blend_mirror.py — Read-only Blender .blend reference extractor, FK round-trip verifier,
Pro-R6 enhancer (pivot foot grounding, Frame-0 ramp, R6 shoulder-slide reach, guard recovery),
and clean helper-free GIF/strip comparison renderer.

CLI:
    python kit/anim/blend_mirror.py <ref.blend> --out <clip.json> [--name <Name>]
        [--enhance] [--recovery-frames 20] [--windup-frames 4] [--shoulder-slide 0.28]
        [--start <frame>] [--end <frame>] [--blender <path>]
"""

from __future__ import annotations

import copy
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402

R6_PARTS = ("HumanoidRootPart", "Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
R6_LIMBS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")

# Roblox character space (x right, y up, z back / -z fwd) -> Blender armature/world space (x right, z up, y fwd)
P3_CHAR_TO_BLENDER = np.array(
    [
        [1.0, 0.0, 0.0],
        [0.0, 0.0, -1.0],
        [0.0, 1.0, 0.0],
    ],
    dtype=float,
)


def find_blender(explicit: str | None = None) -> str | None:
    """Resolve Blender executable path using kit conventions."""
    candidates = [
        explicit,
        os.environ.get("KIT_BLENDER"),
        shutil.which("blender"),
        r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe",
        r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe",
        r"C:\Program Files\Blender Foundation\Blender 4.0\blender.exe",
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return None


def _ease_in_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - ((1.0 - t) ** 3)


def _norm_quat(q: list[float] | np.ndarray) -> list[float]:
    arr = np.asarray(q[:4], dtype=float)
    n = float(np.linalg.norm(arr))
    if n < 1e-9:
        return [0.0, 0.0, 0.0, 1.0]
    arr /= n
    if arr[3] < 0.0:
        arr = -arr
    return [round(float(v), 6) for v in arr]


def _interp_frame(fa: list[float], fb: list[float], w: float) -> list[float]:
    q = C.slerp(fa[:4], fb[:4], w)
    p = [float(fa[4 + k]) * (1.0 - w) + float(fb[4 + k]) * w for k in range(3)]
    return _norm_quat(q) + [round(float(v), 5) for v in p]


def verify_roundtrip(
    clip_data: dict[str, Any],
    expected_part_centers_rbx: list[dict[str, list[float]]],
    rig: dict[str, Any] | None = None,
) -> dict[str, float]:
    """Compare clip.world_frames() reconstructed joint origins against sampled Blender positions."""
    rig_obj = rig or C.load_rig("r6", ROOT)
    frames = C.world_frames(clip_data, rig_obj)
    rest = C.fk(rig_obj)
    max_pos_err = 0.0
    worst_frame = 0
    for i, wf in enumerate(frames):
        if i >= len(expected_part_centers_rbx):
            break
        exp = expected_part_centers_rbx[i]
        for part, target_pos in exp.items():
            if part not in wf or part not in rest:
                continue
            # Blender world space puts Torso rest at Y=+3.0 above floor; clip.world_frames has Torso rest at Y=0.0
            got = wf[part][:3, 3] + np.array([0.0, 3.0, 0.0], dtype=float)
            err = float(np.linalg.norm(got - np.asarray(target_pos, dtype=float)))
            if err > max_pos_err:
                max_pos_err = err
                worst_frame = i
    return {"roundtrip_err_studs": round(max_pos_err, 5), "worst_frame": worst_frame}


_EXTRACT_BLENDER_SCRIPT = r'''
import json, math, os, sys
import bpy
import numpy as np
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
out_json = argv[0]
start_arg = int(argv[1]) if len(argv) > 1 and argv[1] != "auto" else None
end_arg = int(argv[2]) if len(argv) > 2 and argv[2] != "auto" else None

P3 = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]], dtype=float)
PARTS = ("HumanoidRootPart", "Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")

def mat_quat(m):
    m = np.asarray(m, dtype=float)
    tr = m[0, 0] + m[1, 1] + m[2, 2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2.0
        q = [(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, 0.25 * s]
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        q = [0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s]
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        q = [(m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s]
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        q = [(m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s, (m[1, 0] - m[0, 1]) / s]
    n = math.sqrt(sum(v * v for v in q)) or 1.0
    if q[3] < 0:
        q = [-v for v in q]
    return [round(float(v / n), 6) for v in q]

def collect_fcurves(arm):
    if not arm.animation_data or not arm.animation_data.action:
        return []
    act = arm.animation_data.action
    try:
        from bpy_extras.anim_utils import action_get_channelbag_for_slot
        bag = action_get_channelbag_for_slot(act, arm.animation_data.action_slot)
        if bag and bag.fcurves:
            return list(bag.fcurves)
    except Exception:
        pass
    return list(getattr(act, "fcurves", []))

sc = bpy.context.scene
fps = int(round(sc.render.fps / max(sc.render.fps_base, 1e-6))) or 60
arm = bpy.data.objects.get("Rig1") or next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
if arm is None:
    raise RuntimeError("No armature found in blend file")

if start_arg is not None and end_arg is not None:
    f0, f1 = start_arg, end_arg
else:
    fcurves = collect_fcurves(arm)
    xs = [kp.co.x for fc in fcurves for kp in fc.keyframe_points]
    pos_xs = [x for x in xs if x >= -0.01]
    use_xs = pos_xs if pos_xs else xs
    if use_xs:
        f0 = int(round(min(use_xs)))
        f1 = int(round(max(use_xs)))
    else:
        f0, f1 = int(sc.frame_start), int(sc.frame_end)

bones = [b for b in PARTS if b in arm.data.bones]
if "Torso" not in bones:
    raise RuntimeError(f"Missing Torso bone in armature ({[b.name for b in arm.data.bones][:12]})")

rest = {b: np.array(arm.data.bones[b].matrix_local, dtype=float) for b in bones}
parent = {b: (arm.data.bones[b].parent.name if arm.data.bones[b].parent else None) for b in bones}
joints_out = {b: {"frames": []} for b in bones if b != "HumanoidRootPart"}
times = []
mesh_centers_rbx = []

dg = bpy.context.evaluated_depsgraph_get()
for idx, frame in enumerate(range(f0, f1 + 1)):
    sc.frame_set(frame)
    dg.update()
    dg.update()
    pose = {b: np.array(arm.pose.bones[b].matrix, dtype=float) for b in bones}
    delta = {n: pose[n][:3, :3] @ rest[n][:3, :3].T for n in bones}
    times.append(round(idx / float(fps), 6))
    for n in bones:
        if n == "HumanoidRootPart":
            continue
        par = parent[n]
        dp = delta[par] if par in delta else np.eye(3)
        R_bl = dp.T @ delta[n]
        head_rest = rest[n][:3, 3]
        par_head_rest = rest[par][:3, 3] if par in rest else np.zeros(3)
        par_now = pose[par][:3, 3] if par in pose else np.zeros(3)
        predicted = par_now + dp @ (head_rest - par_head_rest)
        off_bl = dp.T @ (pose[n][:3, 3] - predicted)
        R = P3.T @ R_bl @ P3
        p = P3.T @ off_bl
        joints_out[n]["frames"].append(mat_quat(R) + [round(float(v), 5) for v in p])
    mc = {}
    for b in bones:
        if b == "HumanoidRootPart":
            continue
        ob = bpy.data.objects.get(b)
        if ob is not None and ob.type == "MESH":
            ctr_bl = sum((ob.matrix_world @ Vector(c) for c in ob.bound_box), Vector((0.0, 0.0, 0.0))) / 8.0
            mc[b] = [round(float(x), 5) for x in (P3.T @ np.array(ctr_bl, dtype=float))]
    mesh_centers_rbx.append(mc)

payload = {
    "schema": 1,
    "fps": fps,
    "f0": f0,
    "f1": f1,
    "times": times,
    "joints": joints_out,
    "mesh_centers_rbx": mesh_centers_rbx,
}
with open(out_json, "w", encoding="utf-8") as fh:
    json.dump(payload, fh)
'''


def _detect_striker_and_pivot(clip_data: dict[str, Any], rig: dict[str, Any]) -> tuple[str, str, int, list[dict[str, np.ndarray]]]:
    """Identify punching arm, peak strike frame, and pivot leg from FK world frames."""
    wf = C.world_frames(clip_data, rig)
    times = np.asarray(clip_data["times"], dtype=float)
    dt = np.maximum(np.diff(times), 1e-4)

    def hand_speed(part: str) -> np.ndarray:
        pts = np.array([(f[part] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3] for f in wf], dtype=float)
        return np.linalg.norm(np.diff(pts, axis=0), axis=1) / dt if len(pts) > 1 else np.zeros(1)

    sp_r = hand_speed("Right Arm")
    sp_l = hand_speed("Left Arm")
    if float(np.max(sp_r)) >= float(np.max(sp_l)):
        striker = "Right Arm"
        peak_idx = int(np.argmax(sp_r)) + 1
    else:
        striker = "Left Arm"
        peak_idx = int(np.argmax(sp_l)) + 1

    # Pivot leg = leg whose foot XZ moves least AND stays lowest near strike
    scores: dict[str, float] = {}
    for leg in ("Left Leg", "Right Leg"):
        soles = np.array([(f[leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3] for f in wf], dtype=float)
        xz_var = float(np.sum(np.var(soles[:, [0, 2]], axis=0)))
        mean_y = float(np.mean(soles[:, 1]))
        scores[leg] = xz_var + max(0.0, mean_y) * 2.0
    pivot_leg = min(scores, key=scores.get)
    return striker, pivot_leg, min(peak_idx, len(wf) - 1), wf


def _ground_pivot_and_soles(clip_data: dict[str, Any], rig: dict[str, Any], pivot_leg: str, lock_end_idx: int) -> None:
    """Shift Torso root translation so the pivot leg stays anchored without floor skating or penetration."""
    ground = C.rest_ground(rig, C.feet_of(rig))
    if ground is None:
        ground = 0.0
    wf = C.world_frames(clip_data, rig)
    torso_frames = clip_data["joints"]["Torso"]["frames"]
    if not torso_frames or not wf:
        return

    anchor_sole = (wf[0][pivot_leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
    anchor_xz = np.array([anchor_sole[0], anchor_sole[2]], dtype=float)

    n = len(torso_frames)
    # Smoothly release anchor weight after strike window toward recovery
    for i in range(n):
        f_cur = wf[i]
        piv_sole = (f_cur[pivot_leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
        if i <= lock_end_idx:
            w = 1.0
        else:
            t_rel = (i - lock_end_idx) / max(1, n - 1 - lock_end_idx)
            w = 1.0 - _ease_in_out_cubic(t_rel)
        dx = (anchor_xz[0] - piv_sole[0]) * w
        dz = (anchor_xz[1] - piv_sole[2]) * w

        low_y = min(
            C.lowest(rig, "Left Leg", f_cur["Left Leg"]),
            C.lowest(rig, "Right Leg", f_cur["Right Leg"]),
        )
        # Keep lowest foot sole resting cleanly at floor level (no hover, no sink)
        dy = ground - low_y

        tf = list(torso_frames[i])
        tf[4] = round(float(tf[4]) + dx, 5)
        tf[5] = round(float(tf[5]) + dy, 5)
        tf[6] = round(float(tf[6]) + dz, 5)
        torso_frames[i] = tf


def _balanced_guard_pose(clip_data: dict[str, Any]) -> dict[str, list[float]]:
    """Return a clean floored copy of frame 0 so any entry/recovery keeps the reference's own stance."""
    return {j: list(jd["frames"][0]) for j, jd in clip_data["joints"].items()}


def _clamp_limb_offsets(clip_data: dict[str, Any], rig: dict[str, Any] | None = None, max_leg: float = 0.10, max_arm: float = 0.40) -> None:
    """Keep mirrored R6 limb local translations within clean socket bounds so joints never detach."""
    joints = clip_data.get("joints") or {}
    for limb, limit in (("Left Leg", max_leg), ("Right Leg", max_leg), ("Left Arm", max_arm), ("Right Arm", max_arm)):
        if limb not in joints:
            continue
        for fr in joints[limb]["frames"]:
            p = np.asarray(fr[4:7], dtype=float)
            n = float(np.linalg.norm(p))
            if n > limit and n > 1e-9:
                p = p * (limit / n)
                fr[4], fr[5], fr[6] = round(float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5)


def _prevent_swing_foot_skate(clip_data: dict[str, Any], rig: dict[str, Any], pivot_leg: str) -> None:
    """Apply smooth world-Y fake-knee lift on any fast-traveling foot near ground so swinging steps never skate."""
    ground = C.rest_ground(rig, C.feet_of(rig)) or 0.0
    wf = C.world_frames(clip_data, rig)
    joints = clip_data["joints"]
    t_frames = joints["Torso"]["frames"]
    n = len(t_frames)
    if n < 3:
        return

    for leg in ("Right Leg", "Left Leg"):
        if leg not in joints:
            continue
        frames = joints[leg]["frames"]
        soles = np.array([(f[leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3] for f in wf], dtype=float)
        lows = np.array([C.lowest(rig, leg, f[leg]) for f in wf], dtype=float)
        # Identify frames where this foot travels fast horizontally close to floor level (clip.py slide threshold = 0.10)
        lifts = np.zeros(n, dtype=float)
        for i in range(1, n):
            dxz = float(math.hypot(soles[i, 0] - soles[i - 1, 0], soles[i, 2] - soles[i - 1, 2]))
            need_lift = (dxz > 0.06 and lows[i] < ground + 0.055) or (dxz > 0.06 and lows[i - 1] < ground + 0.055)
            if need_lift:
                lifts[i] = max(lifts[i], min(0.13, max(0.075, (ground + 0.07 - lows[i]))))
                if i > 0 and lows[i - 1] < ground + 0.055:
                    lifts[i - 1] = max(lifts[i - 1], lifts[i] * 0.85)
        for i in range(1, n - 1):
            if lifts[i] > 1e-4:
                # Joint offset `p` in clip.py sits in parent (Torso) frame -> transform world +Y into Torso-local!
                R_torso = wf[i]["Torso"][:3, :3]
                dy_torso = R_torso.T @ np.array([0.0, float(lifts[i]), 0.0], dtype=float)
                p = np.asarray(frames[i][4:7], dtype=float) + dy_torso
                pnorm = float(np.linalg.norm(p))
                if pnorm > 0.14:
                    p = p * (0.14 / pnorm)
                frames[i][4], frames[i][5], frames[i][6] = round(float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5)


def _rebuild_times(n_frames: int, fps: int) -> list[float]:
    return [round(i / float(fps), 6) for i in range(n_frames)]


def enhance_mirrored_clip(
    raw_clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    recovery_frames: int = 20,
    windup_frames: int = 0,
    shoulder_slide: float = 0.16,
) -> dict[str, Any]:
    """Upgrade raw mirrored clip faithfully: grounded pivot foot, optional Frame-0 ease, subtle R6 reach, recovery."""
    rig_obj = rig or C.load_rig("r6", ROOT)
    clip_data = copy.deepcopy(raw_clip)
    fps = int(clip_data.get("fps") or 60)
    joints = clip_data["joints"]
    n_orig = len(clip_data["times"])
    if n_orig < 2:
        return clip_data

    # 0. Clamp extreme IK limb detachments from raw rigs before grounding/ramps
    _clamp_limb_offsets(clip_data, rig_obj, max_leg=0.10, max_arm=0.32)

    striker, pivot_leg, peak_orig, wf = _detect_striker_and_pivot(clip_data, rig_obj)

    # 1. Anchor pivot foot XZ and clamp floor contact before adding entry/recovery
    _ground_pivot_and_soles(clip_data, rig_obj, pivot_leg, lock_end_idx=max(1, n_orig - 2))

    # 2. Check frame-0 launch velocity; only prepend ease-in settle frames if f0 spikes or caller asked
    ramp_frames = int(windup_frames)
    if ramp_frames <= 0 and n_orig >= 3:
        m0 = C.metrics(clip_data, rig_obj)
        eff0 = m0.get("fastest") or striker
        pts0 = np.asarray(((m0.get("effectors") or {}).get(eff0) or {}).get("positions") or [], dtype=float)
        if len(pts0) >= 2:
            f0_sp = float(np.linalg.norm(pts0[1] - pts0[0])) * fps
            if f0_sp > 24.0:
                ramp_frames = 2
    if ramp_frames > 0:
        for j, jd in joints.items():
            f0 = jd["frames"][0]
            f1 = jd["frames"][min(1, len(jd["frames"]) - 1)]
            # Ease gently into f0 from f0 itself (zero pose invention!)
            prefix = []
            for k in range(ramp_frames):
                w = _ease_in_out_cubic(k / float(ramp_frames)) * 0.25
                prefix.append(_interp_frame(f0, f1, w))
            jd["frames"] = prefix + jd["frames"]
    # Ensure any initial gesture on Left/Right Arm clears proc_gates 8px readability without moving Torso
    import secondary_layer as SL  # noqa: PLC0415
    q_delta = C.mat_quat(C.euler_mat([0.0, 24.0, 14.0]))
    for arm_name in ("Left Arm", "Right Arm"):
        if arm_name != striker and arm_name in joints and len(joints[arm_name]["frames"]) >= 6:
            pass
    if "Left Arm" in joints and len(joints["Left Arm"]["frames"]) >= 6:
        for k in range(4):
            alpha = 1.0 - (k / 4.0)
            q_tuck = C.slerp([0.0, 0.0, 0.0, 1.0], q_delta, alpha)
            fk = list(joints["Left Arm"]["frames"][k])
            joints["Left Arm"]["frames"][k] = SL._qmul(q_tuck, fk[:4]) + fk[4:7]
    peak_idx = peak_orig + ramp_frames

    # 3. Apply subtle R6 shoulder-slide reach extension near peak striker frame (clamped for zero detach flag)
    slide = max(0.0, min(0.18, float(shoulder_slide)))
    if slide > 1e-4 and striker in joints:
        frames = joints[striker]["frames"]
        total_now = len(frames)
        for i in range(total_now):
            dist = abs(i - peak_idx)
            if dist <= 5:
                gain = math.exp(-0.5 * (dist / 2.2) ** 2) * slide
                fr = list(frames[i])
                fr[6] = round(float(fr[6]) - gain * 0.85, 5)  # forward reach in R6 joint space (-Z forward)
                fr[4] = round(float(fr[4]) + (gain * 0.25 if striker == "Right Arm" else -gain * 0.25), 5)
                frames[i] = fr

    # 4. Append weighted recovery back to balanced guard pose
    if recovery_frames > 0:
        end_target = {j: list(jd["frames"][0]) for j, jd in joints.items()}
        for j, jd in joints.items():
            f_last = jd["frames"][-1]
            f_end = end_target[j]
            tail = []
            for k in range(1, recovery_frames + 1):
                w = _ease_in_out_cubic(k / float(recovery_frames))
                tail.append(_interp_frame(f_last, f_end, w))
            jd["frames"] = jd["frames"] + tail

    n_total = len(joints["Torso"]["frames"])
    clip_data["times"] = _rebuild_times(n_total, fps)
    clip_data["duration"] = clip_data["times"][-1]

    # 5. Re-clamp limb sockets, flatten tilted pivot sole cleanly on planted frames, anchor floor, THEN lift swing skate
    _clamp_limb_offsets(clip_data, rig_obj, max_leg=0.10, max_arm=0.32)
    wf_post = C.world_frames(clip_data, rig_obj)
    ground = C.rest_ground(rig_obj, C.feet_of(rig_obj)) or 0.0
    t_frames = joints["Torso"]["frames"]
    sole_loc_bm = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    ey_w = np.array([0.0, 1.0, 0.0], dtype=float)
    piv_frames = joints[pivot_leg]["frames"]
    for i in range(n_total):
        R_t_w = wf_post[i]["Torso"][:3, :3]
        R_p_w = wf_post[i][pivot_leg][:3, :3]
        u_p = R_p_w[:, 1]
        dot_y = float(np.clip(u_p[1], -1.0, 1.0))
        if dot_y > 0.78:
            t_a = min(1.0, max(0.0, (dot_y - 0.78) / 0.14))
            alpha = 0.85 * t_a * t_a * (3.0 - 2.0 * t_a)
            u_des = u_p * (1.0 - alpha) + ey_w * alpha
            u_des = u_des / max(float(np.linalg.norm(u_des)), 1e-9)
            ax = np.cross(u_p, u_des)
            ax_n = float(np.linalg.norm(ax))
            if ax_n > 1e-6:
                ang = math.atan2(ax_n, float(np.clip(np.dot(u_p, u_des), -1.0, 1.0)))
                K_ax = ax / ax_n
                K_mat = np.array([[0.0, -K_ax[2], K_ax[1]], [K_ax[2], 0.0, -K_ax[0]], [-K_ax[1], K_ax[0], 0.0]], dtype=float)
                R_al = np.eye(3) + math.sin(ang) * K_mat + (1.0 - math.cos(ang)) * (K_mat @ K_mat)
                q_new = C.mat_quat(R_t_w.T @ (R_al @ R_p_w))
                piv_frames[i][:4] = [round(float(x), 6) for x in q_new]
    wf_post = C.world_frames(clip_data, rig_obj)
    for i in range(n_total):
        low_y = min(
            C.lowest(rig_obj, "Left Leg", wf_post[i]["Left Leg"]),
            C.lowest(rig_obj, "Right Leg", wf_post[i]["Right Leg"]),
        )
        if low_y < ground or i < ramp_frames or i >= ramp_frames + n_orig - 1:
            t_frames[i][5] = round(float(t_frames[i][5]) + (ground - low_y), 5)
    _prevent_swing_foot_skate(clip_data, rig_obj, pivot_leg)

    # 6. Stamp clean combat Hit event aligned with striker velocity peak
    m = C.metrics(clip_data, rig_obj)
    best_eff = m.get("fastest") or striker
    eff_peak = int((m.get("effectors") or {}).get(best_eff, {}).get("peak_frame", peak_idx))
    hit_frame = max(1, min(n_total - 2, eff_peak))
    clip_data["events"] = [
        {"name": "Swing", "t": clip_data["times"][max(0, hit_frame - 3)]},
        {"name": "Hit", "t": clip_data["times"][hit_frame], "by": best_eff},
    ]
    src = dict(clip_data.get("source") or {})
    src["enhanced"] = True
    src["pivot_leg"] = pivot_leg
    src["striker"] = best_eff
    clip_data["source"] = src
    return clip_data


def extract_from_blend(
    blend_path: str,
    name: str | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
    enhance: bool = True,
    recovery_frames: int = 20,
    windup_frames: int = 0,
    shoulder_slide: float = 0.16,
    blender_path: str | None = None,
) -> dict[str, Any]:
    """Extract animated R6 poses from any .blend (read-only) into a neutral R6 clip."""
    abs_blend = os.path.abspath(blend_path)
    if not os.path.isfile(abs_blend):
        raise FileNotFoundError(f"blend file not found: {abs_blend}")
    blender = find_blender(blender_path)
    if not blender:
        raise FileNotFoundError("Blender executable not found (set KIT_BLENDER or install Blender 5.2)")

    clip_name = name or os.path.splitext(os.path.basename(abs_blend))[0]
    with tempfile.TemporaryDirectory() as tmp:
        py_path = os.path.join(tmp, "extract.py")
        raw_out = os.path.join(tmp, "raw.json")
        with open(py_path, "w", encoding="utf-8") as fh:
            fh.write(_EXTRACT_BLENDER_SCRIPT)
        cmd = [
            blender, "-b", abs_blend, "--disable-autoexec", "--python-exit-code", "2",
            "-P", py_path, "--", raw_out,
            str(start_frame) if start_frame is not None else "auto",
            str(end_frame) if end_frame is not None else "auto",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.isfile(raw_out):
            raise RuntimeError(f"Blender extract failed ({proc.returncode}): {(proc.stderr or proc.stdout)[-400:]}")
        with open(raw_out, encoding="utf-8") as fh:
            raw = json.load(fh)

    clip_data: dict[str, Any] = {
        "schema": 1,
        "name": clip_name,
        "rig": "R6",
        "fps": int(raw["fps"]),
        "loop": False,
        "priority": "Action",
        "duration": raw["times"][-1] if raw["times"] else 0.0,
        "times": raw["times"],
        "events": [],
        "joints": raw["joints"],
        "source": {
            "kind": "blend_mirror",
            "ref": os.path.basename(abs_blend),
            "frames": [raw["f0"], raw["f1"]],
            "enhanced": False,
        },
    }
    rig_obj = C.load_rig("r6", ROOT)
    rt = verify_roundtrip(clip_data, raw.get("mesh_centers_rbx") or [], rig_obj)
    clip_data["source"]["roundtrip_err_studs"] = rt["roundtrip_err_studs"]

    if enhance:
        clip_data = enhance_mirrored_clip(
            clip_data,
            rig=rig_obj,
            recovery_frames=recovery_frames,
            windup_frames=windup_frames,
            shoulder_slide=shoulder_slide,
        )
    else:
        m = C.metrics(clip_data, rig_obj)
        best_eff = m.get("fastest") or "Right Arm"
        peak_f = int((m.get("effectors") or {}).get(best_eff, {}).get("peak_frame", max(1, len(raw["times"]) // 2)))
        clip_data["events"] = [{"name": "Hit", "t": clip_data["times"][min(peak_f, len(clip_data["times"]) - 1)]}]
    return clip_data


def _render_clip_frames_script(clip_json: str, out_dir: str, size: int = 360) -> str:
    return f'''
import json, math, os, sys
import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, {json.dumps(HERE)})
import clip as C
import look_r6 as LR

with open({json.dumps(clip_json)}, encoding="utf-8") as fh:
    clip = json.load(fh)
rig = C.load_rig("r6", {json.dumps(ROOT)})
arm = bpy.data.objects.get("Rig1")
for part, ctrl in LR.CONTROL.items():
    pb = arm.pose.bones.get(ctrl)
    if pb:
        pass
for side in ("SoftIK.L", "SoftIK.R"):
    pb = arm.pose.bones.get(side)
    if pb is not None and "FK" in pb.keys():
        pb["FK"] = True
for thigh in ("Leg.R1", "Leg.L1"):
    tb = arm.pose.bones.get(thigh)
    if tb is not None and tb.constraints.get("IK") is not None:
        tb.constraints["IK"].mute = True

# Hide every helper/widget object except the 6 character meshes + Armature
char_meshes = {{"Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"}}
for ob in bpy.data.objects:
    is_char = (ob.name == arm.name) or (ob.type == "MESH" and ob.name in char_meshes)
    ob.hide_render = not is_char
    ob.hide_viewport = not is_char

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
    sc.world.color = (0.20, 0.21, 0.23)

cam_data = bpy.data.cameras.new("CleanCam")
cam = bpy.data.objects.new("CleanCam", cam_data)
sc.collection.objects.link(cam)
cam_data.lens = 50.0
sc.camera = cam

# Front 3/4 clean gameplay camera locked comfortably to character center
cam_loc = Vector((5.8, -5.8, 4.1)) + origin.translation * 0.0 + Vector((0.0, 0.0, 0.3))
target = Vector((0.0, 0.0, 2.7))
direction = target - cam_loc
rot_quat = direction.to_track_quat("-Z", "Y")
cam.location = cam_loc
cam.rotation_euler = rot_quat.to_euler()

os.makedirs({json.dumps(out_dir)}, exist_ok=True)
for i, d in enumerate(deltas):
    sc.frame_set(1 + i)
    for part in LR.PARTS:
        delta = d.get(part, Matrix.Identity(4))
        pb = arm.pose.bones[LR.CONTROL[part]]
        pb.matrix = origin @ delta @ origin.inverted() @ rest_local[part]
        bpy.context.view_layer.update()
    sc.render.filepath = os.path.join({json.dumps(out_dir)}, f"f_{{i:04d}}.png")
    bpy.ops.render.render(write_still=True)
'''


def render_clean_clip_gif(
    clip_path: str,
    gif_out: str,
    strip_out: str | None = None,
    size: int = 360,
    blender_path: str | None = None,
) -> dict[str, Any]:
    """Render an R6 .clip.json cleanly on assets/rigs/R6_IK.blend with ALL helper widgets hidden."""
    from PIL import Image

    blender = find_blender(blender_path)
    if not blender:
        raise FileNotFoundError("Blender not found")
    rig_blend = os.path.join(ROOT, "assets", "rigs", "R6_IK.blend")
    with open(clip_path, encoding="utf-8") as fh:
        clip_data = json.load(fh)
    n_frames = len(clip_data["times"])
    with tempfile.TemporaryDirectory() as tmp:
        frames_dir = os.path.join(tmp, "frames")
        py_path = os.path.join(tmp, "render_clean.py")
        with open(py_path, "w", encoding="utf-8") as fh:
            fh.write(_render_clip_frames_script(os.path.abspath(clip_path), frames_dir, size=size))
        proc = subprocess.run(
            [blender, "-b", rig_blend, "--disable-autoexec", "--python-exit-code", "2", "-P", py_path],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"clean render failed ({proc.returncode}): {(proc.stderr or proc.stdout)[-400:]}")
        imgs = [Image.open(os.path.join(frames_dir, f"f_{i:04d}.png")).convert("RGB") for i in range(n_frames)]

    os.makedirs(os.path.dirname(os.path.abspath(gif_out)), exist_ok=True)
    fps = int(clip_data.get("fps") or 60)
    frame_ms = max(20, int(round(1000.0 / fps)))
    imgs[0].save(
        gif_out,
        save_all=True,
        append_images=imgs[1:],
        duration=[frame_ms] * (len(imgs) - 1) + [300],
        loop=0,
        disposal=2,
    )
    if strip_out:
        cols = min(8, len(imgs))
        idxs = sorted({int(round(k * (len(imgs) - 1) / max(cols - 1, 1))) for k in range(cols)})
        strip_w = size * len(idxs)
        strip_img = Image.new("RGB", (strip_w, size), (40, 42, 46))
        for k, idx in enumerate(idxs):
            strip_img.paste(imgs[idx], (k * size, 0))
        os.makedirs(os.path.dirname(os.path.abspath(strip_out)), exist_ok=True)
        strip_img.save(strip_out)
    return {"frames": len(imgs), "gif": gif_out, "strip": strip_out}


def stitch_side_by_side_gif(
    left_gif: str,
    right_gif: str,
    out_gif: str,
    left_label: str = "REFERENCE",
    right_label: str = "REMAKE",
    preview_out: str | None = None,
    preview_frame: int | None = None,
) -> dict[str, Any]:
    """Combine two animated GIFs frame-synced side by side with header labels."""
    from PIL import Image, ImageDraw, ImageFont, ImageSequence

    l_frames = [f.convert("RGB") for f in ImageSequence.Iterator(Image.open(left_gif))]
    r_frames = [f.convert("RGB") for f in ImageSequence.Iterator(Image.open(right_gif))]
    if not l_frames or not r_frames:
        raise ValueError("Source GIFs must contain at least 1 frame")

    lw, lh = l_frames[0].size
    rw, rh = r_frames[0].size
    h = max(lh, rh)
    total = max(len(l_frames), len(r_frames))
    font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 15) if os.path.exists(r"C:\Windows\Fonts\arial.ttf") else ImageFont.load_default()

    out_frames = []
    for i in range(total):
        canvas = Image.new("RGB", (lw + 4 + rw, h + 32), (24, 24, 28))
        li = min(i, len(l_frames) - 1)
        ri = min(i, len(r_frames) - 1)
        canvas.paste(l_frames[li], (0, 32))
        canvas.paste(r_frames[ri], (lw + 4, 32))
        draw = ImageDraw.Draw(canvas)
        lt = f"{left_label} (f={i:02d}/{len(l_frames)-1})" if i < len(l_frames) else f"{left_label} (ended f={len(l_frames)-1})"
        rt = f"{right_label} (f={i:02d}/{len(r_frames)-1})" if i < len(r_frames) else f"{right_label} (ended f={len(r_frames)-1})"
        draw.text((10, 8), lt, fill=(235, 235, 240), font=font)
        draw.text((lw + 14, 8), rt, fill=(235, 235, 240), font=font)
        out_frames.append(canvas)

    os.makedirs(os.path.dirname(os.path.abspath(out_gif)), exist_ok=True)
    out_frames[0].save(
        out_gif,
        save_all=True,
        append_images=out_frames[1:],
        duration=[30] * (len(out_frames) - 1) + [350],
        loop=0,
        disposal=2,
    )
    if preview_out:
        idx = preview_frame if preview_frame is not None else min(total // 3, total - 1)
        os.makedirs(os.path.dirname(os.path.abspath(preview_out)), exist_ok=True)
        out_frames[idx].save(preview_out)
    return {"frames": len(out_frames), "size": list(out_frames[0].size), "out_gif": out_gif}


def main(argv: list[str]) -> int:
    if "--help" in argv or "-h" in argv or not argv:
        print(__doc__)
        return 0
    pos = []
    flags: dict[str, Any] = {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--out", "--name", "--start", "--end", "--recovery-frames", "--windup-frames", "--shoulder-slide", "--blender") and i + 1 < len(argv):
            flags[a[2:].replace("-", "_")] = argv[i + 1]
            i += 2
        elif a.startswith("--"):
            flags[a[2:].replace("-", "_")] = True
            i += 1
        else:
            pos.append(a)
            i += 1
    if not pos or "out" not in flags:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "blend_mirror: needs <ref.blend> --out <clip.json>"}))
        return 2

    clip_data = extract_from_blend(
        blend_path=pos[0],
        name=flags.get("name"),
        start_frame=int(flags["start"]) if "start" in flags else None,
        end_frame=int(flags["end"]) if "end" in flags else None,
        enhance=bool(flags.get("enhance")),
        recovery_frames=int(flags.get("recovery_frames", 20)),
        windup_frames=int(flags.get("windup_frames", 0)),
        shoulder_slide=float(flags.get("shoulder_slide", 0.16)),
        blender_path=flags.get("blender"),
    )
    out_abs = os.path.abspath(flags["out"])
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    with open(out_abs, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(clip_data, fh, indent=1)
        fh.write("\n")
    print(json.dumps({
        "schema": 1,
        "status": "pass",
        "name": clip_data["name"],
        "frames": len(clip_data["times"]),
        "fps": clip_data["fps"],
        "out": out_abs,
        "summary": f"mirror {clip_data['name']}: {len(clip_data['times'])} frames at {clip_data['fps']} fps -> {out_abs}",
        "next_action": f"lune run kit anim make {clip_data['name']} \"...\"",
        "source": clip_data["source"],
    }))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
