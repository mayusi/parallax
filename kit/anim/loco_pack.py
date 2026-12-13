"""loco_pack.py — Complete matched 10-clip locomotion pack for R6 (R6_IK.blend) and R15.

Builds a cohesive locomotion set backed by the NVIDIA MotionBricks SOMA bridge
(or analytic SOMA synthesis in Tier 0 environments without downloaded ONNX weights):
    idle, walk, run, start, stop, pivot, turnLeft, turnRight, jump, land

Every clip carries:
- Canonical R6 authoring via ``assets/rigs/R6_IK.blend`` (or calibrated CPU fallback),
  or R15 analytic 2-bone IK + floor-locked feet.
- ``foot_phase`` metadata (``left_contact``, ``right_contact``, normalized ``phase`` 0..1)
  plus footstep / jump / pivot events (``FootL``, ``FootR``, ``Takeoff``, ``Land``, ``PivotPlant``).
- Verified ``clip.metrics`` (zero foot skate/slide, zero frame pops, closed loop seams)
  and ``silhouette_gate.check_silhouette`` quality checks.

CLI:
    python kit/anim/loco_pack.py --rig R6|R15 --out <dir>
        [--clips idle,walk,...] [--backend auto|motionbricks|analytic] [--r6-backend auto|blender|cpu]
"""

from __future__ import annotations

import json
import math
import os
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import motionbricks_bridge as MB  # noqa: E402
import r6_loco_synth as RLS  # noqa: E402
import silhouette_gate as SG  # noqa: E402
import validate_r6 as VR  # noqa: E402


def _rig_root(root: str | None, rig_name: str = "R6") -> str:
    base = root or ROOT
    return base if os.path.isfile(C.rig_path(rig_name, base)) else ROOT

LOCO_SPECS: dict[str, dict[str, Any]] = {
    "idle": {
        "kind": "idle",
        "loop": True,
        "priority": "Idle",
        "speed": 0.0,
        "turn_rate": 0.0,
        "duration": 2.4,
        "entry_pose": "idle",
        "exit_pose": "idle",
    },
    "walk": {
        "kind": "walk",
        "loop": True,
        "priority": "Movement",
        "speed": 8.0,
        "turn_rate": 0.0,
        "duration": 0.80,
        "entry_pose": "walk_stride",
        "exit_pose": "walk_stride",
    },
    "run": {
        "kind": "run",
        "loop": True,
        "priority": "Movement",
        "speed": 16.0,
        "turn_rate": 0.0,
        "duration": 0.60,
        "entry_pose": "run_stride",
        "exit_pose": "run_stride",
    },
    "sprint": {
        "kind": "sprint",
        "loop": True,
        "priority": "Movement",
        "speed": 20.0,
        "turn_rate": 0.0,
        "duration": 0.566667,
        "entry_pose": "sprint_stride",
        "exit_pose": "sprint_stride",
    },
    "start": {
        "kind": "start",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "target_speed": 12.0,
        "turn_rate": 0.0,
        "duration": 0.40,
        "entry_pose": "idle",
        "exit_pose": "run_stride",
    },
    "stop": {
        "kind": "stop",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "target_speed": 0.0,
        "turn_rate": 0.0,
        "duration": 0.45,
        "entry_pose": "run_stride",
        "exit_pose": "idle",
    },
    "start_walk": {
        "kind": "start",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "target_speed": 8.0,
        "turn_rate": 0.0,
        "duration": 0.40,
        "entry_pose": "idle",
        "exit_pose": "walk_stride",
    },
    "stop_walk": {
        "kind": "stop",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "target_speed": 0.0,
        "turn_rate": 0.0,
        "duration": 0.45,
        "entry_pose": "walk_stride",
        "exit_pose": "idle",
    },
    "start_sprint": {
        "kind": "start",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "target_speed": 20.0,
        "turn_rate": 0.0,
        "duration": 0.40,
        "entry_pose": "idle",
        "exit_pose": "sprint_stride",
    },
    "stop_sprint": {
        "kind": "stop",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "target_speed": 0.0,
        "turn_rate": 0.0,
        "duration": 0.45,
        "entry_pose": "sprint_stride",
        "exit_pose": "idle",
    },
    "pivot": {
        "kind": "pivot",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": 241.7,
        "duration": 0.60,
        "entry_pose": "run_stride",
        "exit_pose": "run_stride",
    },
    "turnLeft": {
        "kind": "turnLeft",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": 225.0,
        "duration": 0.40,
        "entry_pose": "idle",
        "exit_pose": "idle",
    },
    "turnRight": {
        "kind": "turnRight",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": -225.0,
        "duration": 0.40,
        "entry_pose": "idle",
        "exit_pose": "idle",
    },
    "jump": {
        "kind": "jump",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": 0.0,
        "duration": 0.50,
        "entry_pose": "idle",
        "exit_pose": "airborne",
    },
    "land": {
        "kind": "land",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": 0.0,
        "duration": 0.40,
        "entry_pose": "airborne",
        "exit_pose": "idle",
    },
}

LOCO_ORDER: tuple[str, ...] = (
    "idle",
    "walk",
    "run",
    "start",
    "stop",
    "pivot",
    "turnLeft",
    "turnRight",
    "jump",
    "land",
)

LOCO_FULL_ORDER: tuple[str, ...] = (
    "idle",
    "walk",
    "run",
    "sprint",
    "start",
    "stop",
    "start_walk",
    "stop_walk",
    "start_sprint",
    "stop_sprint",
    "pivot",
    "turnLeft",
    "turnRight",
    "jump",
    "land",
)

# Canonical locomotion state-machine transitions: (from_clip, to_clip, exit_yaw_deg)
# `exit_yaw_deg` is the intended root yaw change completed by `from_clip` before handing off to `to_clip`.
LOCO_TRANSITION_EDGES: tuple[tuple[str, str, float], ...] = (
    ("idle", "start", 0.0),
    ("start", "run", 0.0),
    ("run", "stop", 0.0),
    ("stop", "idle", 0.0),
    ("idle", "start_walk", 0.0),
    ("start_walk", "walk", 0.0),
    ("walk", "stop_walk", 0.0),
    ("stop_walk", "idle", 0.0),
    ("idle", "start_sprint", 0.0),
    ("start_sprint", "sprint", 0.0),
    ("sprint", "stop_sprint", 0.0),
    ("stop_sprint", "idle", 0.0),
    ("run", "pivot", 0.0),
    ("pivot", "run", 180.0),
    ("idle", "turnLeft", 0.0),
    ("turnLeft", "idle", 90.0),
    ("idle", "turnRight", 0.0),
    ("turnRight", "idle", -90.0),
    ("idle", "jump", 0.0),
    ("land", "idle", 0.0),
)

# Boundary anchor map for each transition clip: (entry_source, exit_source, exit_yaw_deg)
R6_ANCHOR_RULES: dict[str, tuple[str | None, str | None, float]] = {
    "start": ("idle", "run", 0.0),
    "stop": ("run", "idle", 0.0),
    "start_walk": ("idle", "walk", 0.0),
    "stop_walk": ("walk", "idle", 0.0),
    "start_sprint": ("idle", "sprint", 0.0),
    "stop_sprint": ("sprint", "idle", 0.0),
    "pivot": ("run", "run", 180.0),
    "turnLeft": ("idle", "idle", 90.0),
    "turnRight": ("idle", "idle", -90.0),
    "jump": ("idle", None, 0.0),
    "land": (None, "idle", 0.0),
}


def _resample_clip_fps(clip: dict[str, Any], target_fps: int = 60) -> dict[str, Any]:
    """Resample an R6 clip cleanly to `target_fps` (slerp rotations, lerp positions)."""
    src_t = np.asarray(clip.get("times") or [], dtype=float)
    if len(src_t) < 2:
        return clip
    cur_fps = int(round(C.clip_fps(clip)))
    if cur_fps == int(target_fps):
        return clip
    dur = float(src_t[-1])
    n_out = max(2, int(round(dur * target_fps)) + 1)
    dst_t = [round(i / float(target_fps), 6) for i in range(n_out)]

    def _interp_track(frames: list[list[float]]) -> list[list[float]]:
        out: list[list[float]] = []
        for tq in dst_t:
            u = float(np.interp(tq, src_t, np.arange(len(src_t), dtype=float)))
            i0 = int(math.floor(u))
            i1 = min(len(frames) - 1, i0 + 1)
            w = u - i0
            q = C.slerp(frames[i0][:4], frames[i1][:4], w)
            p = [float(frames[i0][k]) * (1.0 - w) + float(frames[i1][k]) * w for k in range(4, 7)]
            out.append([round(float(v), 6) for v in q] + [round(float(v), 6) for v in p])
        return out

    out_clip = dict(clip)
    out_clip["fps"] = int(target_fps)
    out_clip["times"] = dst_t
    out_clip["duration"] = float(dst_t[-1])
    out_clip["joints"] = {
        j: {**jd, "frames": _interp_track(jd["frames"])}
        for j, jd in (clip.get("joints") or {}).items()
        if isinstance(jd, dict) and isinstance(jd.get("frames"), list)
    }
    if isinstance(clip.get("root"), list) and len(clip["root"]) == len(src_t):
        out_clip["root"] = _interp_track(clip["root"])
    return out_clip


def _pose_at(clip: dict[str, Any], idx: int) -> dict[str, list[float]]:
    return {
        j: [float(v) for v in jd["frames"][idx]]
        for j, jd in (clip.get("joints") or {}).items()
        if isinstance(jd, dict) and jd.get("frames")
    }


def _yaw_rotate_pose(pose: dict[str, list[float]], yaw_deg: float) -> dict[str, list[float]]:
    """Rotate a pose's Torso by `yaw_deg` about world +Y (used for turn/pivot exit handoffs)."""
    out = {j: list(fr) for j, fr in pose.items()}
    if abs(yaw_deg) < 1e-6 or "Torso" not in out:
        return out
    R_y = C.euler_mat((0.0, float(yaw_deg), 0.0))
    fr = out["Torso"]
    R_new = R_y @ C.quat_mat(fr[:4])
    q_new = C.mat_quat(R_new)
    p_new = R_y @ np.asarray(fr[4:7], dtype=float)
    out["Torso"] = [round(float(v), 6) for v in q_new] + [round(float(v), 6) for v in p_new]
    return out


def _pose_seam_delta(
    pose_a: dict[str, list[float]],
    pose_b: dict[str, list[float]],
    yaw_offset_deg: float = 0.0,
) -> dict[str, Any]:
    """Compute worst-joint angular delta (deg) and translation delta (studs) between two poses."""
    pa = _yaw_rotate_pose(pose_a, -float(yaw_offset_deg)) if abs(yaw_offset_deg) > 1e-6 else pose_a
    worst_ang = 0.0
    worst_pos = 0.0
    worst_joint = ""
    for j in pa:
        if j not in pose_b:
            continue
        qa = np.asarray(pa[j][:4], dtype=float)
        qb = np.asarray(pose_b[j][:4], dtype=float)
        na = float(np.linalg.norm(qa))
        nb = float(np.linalg.norm(qb))
        if na > 1e-9 and nb > 1e-9:
            dot = abs(float(np.dot(qa / na, qb / nb)))
            ang = math.degrees(2.0 * math.acos(min(1.0, max(-1.0, dot))))
        else:
            ang = 0.0
        pos_d = float(np.linalg.norm(np.asarray(pa[j][4:7], dtype=float) - np.asarray(pose_b[j][4:7], dtype=float)))
        if ang > worst_ang:
            worst_ang = ang
            worst_joint = j
        if pos_d > worst_pos:
            worst_pos = pos_d
    return {
        "angle_deg": round(worst_ang, 3),
        "pos_studs": round(worst_pos, 4),
        "worst_joint": worst_joint or "Torso",
    }


def anchor_transition_boundaries(
    clip: dict[str, Any],
    *,
    entry_pose: dict[str, list[float]] | None = None,
    exit_pose: dict[str, list[float]] | None = None,
    exit_yaw_deg: float = 0.0,
    blend_frames: int = 8,
) -> dict[str, Any]:
    """Smoothly anchor frame 0 to `entry_pose` and frame -1 to `exit_pose` (rotated by `exit_yaw_deg`)."""
    joints = clip.get("joints") or {}
    n = len(clip.get("times") or [])
    if n < 4 or not joints:
        return clip
    bw = max(2, min(int(blend_frames), max(2, (n - 2) // 2)))

    exit_target = _yaw_rotate_pose(exit_pose, exit_yaw_deg) if exit_pose is not None else None

    for j, jd in joints.items():
        frames = jd.get("frames")
        if not isinstance(frames, list) or len(frames) != n:
            continue
        if entry_pose is not None and j in entry_pose:
            tgt0 = entry_pose[j]
            for k in range(bw):
                s = k / float(bw)
                # Quintic smoothstep weight: 1.0 at frame 0 -> 0.0 at frame bw
                w = 1.0 - (s * s * s * (10.0 - 15.0 * s + 6.0 * s * s))
                cur = frames[k]
                q = C.slerp(cur[:4], tgt0[:4], w)
                p = [float(cur[4 + m]) * (1.0 - w) + float(tgt0[4 + m]) * w for m in range(3)]
                frames[k] = [round(float(v), 6) for v in q] + [round(float(v), 6) for v in p]
        if exit_target is not None and j in exit_target:
            tgt1 = exit_target[j]
            for k in range(bw):
                idx = n - 1 - k
                s = k / float(bw)
                w = 1.0 - (s * s * s * (10.0 - 15.0 * s + 6.0 * s * s))
                cur = frames[idx]
                q = C.slerp(cur[:4], tgt1[:4], w)
                p = [float(cur[4 + m]) * (1.0 - w) + float(tgt1[4 + m]) * w for m in range(3)]
                frames[idx] = [round(float(v), 6) for v in q] + [round(float(v), 6) for v in p]

    # Ensure quaternion hemisphere continuity across every frame
    for jd in joints.values():
        frames = jd.get("frames")
        if not isinstance(frames, list):
            continue
        for i in range(1, len(frames)):
            if float(np.dot(frames[i - 1][:4], frames[i][:4])) < 0.0:
                frames[i][:4] = [-float(v) for v in frames[i][:4]]
    return clip


def verify_loco_seams(
    clips_by_name: dict[str, dict[str, Any]],
    max_seam_deg: float = 8.0,
) -> dict[str, Any]:
    """Verify state-machine boundary seam continuity (`<= max_seam_deg`) across locomotion edges."""
    edges_out: list[dict[str, Any]] = []
    failures: list[str] = []

    for src_name, dst_name, exit_yaw in LOCO_TRANSITION_EDGES:
        if src_name not in clips_by_name or dst_name not in clips_by_name:
            continue
        c_src = clips_by_name[src_name]
        c_dst = clips_by_name[dst_name]
        d = _pose_seam_delta(_pose_at(c_src, -1), _pose_at(c_dst, 0), yaw_offset_deg=exit_yaw)
        ok = float(d["angle_deg"]) <= float(max_seam_deg)
        edges_out.append({
            "from": src_name,
            "to": dst_name,
            "exit_yaw_deg": exit_yaw,
            **d,
            "pass": ok,
        })
        if not ok:
            failures.append(
                f"seam {src_name} -> {dst_name}: {d['angle_deg']:.2f} deg ({d['worst_joint']}) > {max_seam_deg:.1f} deg"
            )

    # Also verify loop closure for every looping cycle present
    for cname, cl in clips_by_name.items():
        if not cl.get("loop"):
            continue
        d = _pose_seam_delta(_pose_at(cl, -1), _pose_at(cl, 0))
        ok = float(d["angle_deg"]) <= float(max_seam_deg)
        edges_out.append({
            "from": cname,
            "to": cname,
            "exit_yaw_deg": 0.0,
            **d,
            "pass": ok,
        })
        if not ok:
            failures.append(
                f"loop seam {cname}: {d['angle_deg']:.2f} deg ({d['worst_joint']}) > {max_seam_deg:.1f} deg"
            )

    worst = max((float(e["angle_deg"]) for e in edges_out), default=0.0)
    return {
        "schema": 1,
        "status": "pass" if not failures else "fail",
        "pass": len(failures) == 0,
        "max_seam_deg": float(max_seam_deg),
        "worst_seam_deg": round(worst, 3),
        "edges": edges_out,
        "failures": failures,
    }


def _stabilize_r6_contacts_and_hips(
    kind: str, clip: dict[str, Any], rig_obj: dict[str, Any]
) -> None:
    """Keep R6 hip sockets attached without pushing feet into the floor or sliding planted soles."""
    if str((clip.get("source") or {}).get("generator", "")).startswith("r6_loco_synth"):
        return
    joints = clip.get("joints") or {}
    t_fr = (joints.get("Torso") or {}).get("frames")
    n = len(clip.get("times") or [])
    if n < 2 or not isinstance(t_fr, list) or len(t_fr) != n:
        return

    frames = C.world_frames(clip, rig_obj)
    ground = float(C.rest_ground(rig_obj, ["Left Leg", "Right Leg"]) or -3.0)
    thresh = ground + float(C.CONTACT)
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)

    # 1. Tighten excessive hip-socket separation ONLY where hip_gap > 0.42 st.
    sock_r = np.array([0.5, -1.0, 0.0, 1.0], dtype=float)
    sock_l = np.array([-0.5, -1.0, 0.0, 1.0], dtype=float)
    leg_top = np.array([0.0, 1.0, 0.0, 1.0], dtype=float)
    root_tr = clip.get("root") if isinstance(clip.get("root"), list) and len(clip["root"]) == n else None
    for i in range(n):
        fr = frames[i]
        R_root = C.quat_mat(root_tr[i][:4]) if root_tr is not None else np.eye(3, dtype=float)
        R_t = C.quat_mat(t_fr[i][:4])
        # First check planted legs: if a planted leg detaches > 0.42 st, shift Torso toward leg_top
        # and compensate planted leg(s) by -R_t.T @ d_local so planted soles stay 100% fixed!
        for leg, sock in (("Left Leg", sock_l), ("Right Leg", sock_r)):
            l_fr = (joints.get(leg) or {}).get("frames")
            if not isinstance(l_fr, list) or len(l_fr) != n:
                continue
            planted = float((fr[leg] @ sole_loc)[1]) <= thresh
            diff_w = (fr[leg] @ leg_top)[:3] - (fr["Torso"] @ sock)[:3]
            gap = float(np.linalg.norm(diff_w))
            if gap > 0.42 and planted:
                move_w = diff_w * ((gap - 0.38) / gap)
                d_root_loc = R_root.T @ move_w
                t_fr[i][4] = round(float(t_fr[i][4]) + float(d_root_loc[0]), 6)
                t_fr[i][5] = round(float(t_fr[i][5]) + float(d_root_loc[1]), 6)
                t_fr[i][6] = round(float(t_fr[i][6]) + float(d_root_loc[2]), 6)
                d_leg_loc = R_t.T @ d_root_loc
                l_fr[i] = list(l_fr[i][:4]) + [
                    round(float(l_fr[i][4]) - float(d_leg_loc[0]), 6),
                    round(float(l_fr[i][5]) - float(d_leg_loc[1]), 6),
                    round(float(l_fr[i][6]) - float(d_leg_loc[2]), 6),
                ]
                # If the OTHER leg is also planted, compensate it equally so neither foot skates
                other = "Right Leg" if leg == "Left Leg" else "Left Leg"
                o_fr = (joints.get(other) or {}).get("frames")
                if isinstance(o_fr, list) and len(o_fr) == n and float((fr[other] @ sole_loc)[1]) <= thresh:
                    o_fr[i] = list(o_fr[i][:4]) + [
                        round(float(o_fr[i][4]) - float(d_leg_loc[0]), 6),
                        round(float(o_fr[i][5]) - float(d_leg_loc[1]), 6),
                        round(float(o_fr[i][6]) - float(d_leg_loc[2]), 6),
                    ]
                fr = C.world_frames({"rig": "R6", "times": [clip["times"][i]], "joints": {k: {"frames": [joints[k]["frames"][i]]} for k in joints}, **({"root": [root_tr[i]]} if root_tr else {})}, rig_obj)[0]

        for leg, sock in (("Left Leg", sock_l), ("Right Leg", sock_r)):
            l_fr = (joints.get(leg) or {}).get("frames")
            if not isinstance(l_fr, list) or len(l_fr) != n:
                continue
            gap = float(np.linalg.norm((fr[leg] @ leg_top)[:3] - (fr["Torso"] @ sock)[:3]))
            if gap > 0.42:
                vx, vy, vz = float(l_fr[i][4]), float(l_fr[i][5]), float(l_fr[i][6])
                planted = float((fr[leg] @ sole_loc)[1]) <= thresh
                if not planted:
                    hnorm = float(np.hypot(vx, vz))
                    if hnorm > 0.30:
                        scale = 0.30 / hnorm
                        vx *= scale
                        vz *= scale
                    vy = max(-0.26, min(0.32, vy))
                    l_fr[i] = list(l_fr[i][:4]) + [round(vx, 6), round(vy, 6), round(vz, 6)]

    # 2. If any grounded R6 transition leaves a foot with < 2 floor contacts, nudge that swing/idle leg's
    #    unplanted slide strictly onto the floor band at its lowest window without disturbing planted frames.
    frames = C.world_frames(clip, rig_obj)
    if kind != "jump":
        for leg in ("Left Leg", "Right Leg"):
            l_fr = (joints.get(leg) or {}).get("frames")
            if not isinstance(l_fr, list) or len(l_fr) != n:
                continue
            leg_y = np.array([float((fr[leg] @ sole_loc)[1]) for fr in frames], dtype=float)
            if int(np.sum(leg_y <= thresh)) >= 2:
                continue
            # Find 2 adjacent lowest frames for this leg and bring local Y slightly down to thresh - 0.01
            order = np.argsort(leg_y)
            for idx in order[: min(3, n)]:
                need = float(leg_y[idx]) - (thresh - 0.01)
                if 0.0 < need <= 0.16:
                    R_t = C.quat_mat(t_fr[idx][:4])
                    d_loc = R_t.T @ np.array([0.0, -need, 0.0], dtype=float)
                    vx = float(l_fr[idx][4]) + float(d_loc[0])
                    vy = float(l_fr[idx][5]) + float(d_loc[1])
                    vz = float(l_fr[idx][6]) + float(d_loc[2])
                    l_fr[idx] = list(l_fr[idx][:4]) + [round(vx, 6), round(vy, 6), round(vz, 6)]
            frames = C.world_frames(clip, rig_obj)

    # 2b. Smooth localized lateral leg-clearance nudge on interior frames ONLY when legs self-clip > 0.08 st
    #     (strictly preserves frame 0 and frame n-1 boundary anchors; runs before step 3 so any lateral scrape is lifted).
    if n >= 5 and "Right Leg" in joints and "Left Leg" in joints:
        try:
            import anim_vision as AV  # noqa: PLC0415

            r_fr = joints["Right Leg"]["frames"]
            l_fr = joints["Left Leg"]["frames"]
            for _cp in range(2):
                ovs = np.array([AV._leg_self_clip_depth(rig_obj, [w])[0] for w in frames], dtype=float)
                if float(ovs[1:-1].max()) <= 0.08:
                    break
                need = np.maximum(0.0, ovs - 0.03) * 0.65
                need[0] = 0.0
                need[-1] = 0.0
                k_w = np.exp(-0.5 * (np.arange(-3, 4) / 1.6) ** 2)
                k_w /= k_w.sum()
                sm = np.convolve(np.pad(need, 3, mode="edge"), k_w, mode="valid")
                sm[0] = 0.0
                sm[-1] = 0.0
                for idx in range(1, n - 1):
                    d = float(sm[idx])
                    if d > 1e-4:
                        ly_i = float((frames[idx]["Left Leg"] @ sole_loc)[1])
                        ry_i = float((frames[idx]["Right Leg"] @ sole_loc)[1])
                        l_planted = ly_i <= thresh
                        r_planted = ry_i <= thresh
                        if r_planted and not l_planted:
                            l_fr[idx][4] = round(float(l_fr[idx][4]) - 2.0 * d, 6)
                        elif l_planted and not r_planted:
                            r_fr[idx][4] = round(float(r_fr[idx][4]) + 2.0 * d, 6)
                        elif l_planted and r_planted:
                            # Keep the lower/more firmly planted foot locked; slightly lift + separate the other
                            if ry_i <= ly_i:
                                l_fr[idx][4] = round(float(l_fr[idx][4]) - 2.0 * d, 6)
                                l_fr[idx][5] = round(float(l_fr[idx][5]) + max(0.06, (thresh + 0.05) - ly_i), 6)
                            else:
                                r_fr[idx][4] = round(float(r_fr[idx][4]) + 2.0 * d, 6)
                                r_fr[idx][5] = round(float(r_fr[idx][5]) + max(0.06, (thresh + 0.05) - ry_i), 6)
                        else:
                            r_fr[idx][4] = round(float(r_fr[idx][4]) + d, 6)
                            l_fr[idx][4] = round(float(l_fr[idx][4]) - d, 6)
                frames = C.world_frames(clip, rig_obj)
        except Exception:
            pass

    # 3. For R6 grounded transitions, lift any foot mid-step if it scrapes > 0.08 st/frame on the floor
    #    (preserving frame 0 / frame n-1 boundary anchors and >= 2 grounded frames per leg when not jump).
    if any(w in str(kind).lower() for w in ("turn", "pivot", "start", "stop", "jump", "land")) and n >= 6:
        min_keep = 1 if str(kind).lower() == "jump" else 2
        for _pass in range(3):
            for leg in ("Left Leg", "Right Leg"):
                l_fr = (joints.get(leg) or {}).get("frames")
                if not isinstance(l_fr, list) or len(l_fr) != n:
                    continue
                soles = np.array([(fr[leg] @ sole_loc)[:3] for fr in frames], dtype=float)
                on_fl = soles[:, 1] <= thresh
                scored_lift: list[tuple[int, float, int]] = []
                for idx in range(1, n - 1):
                    if on_fl[idx] and (on_fl[idx - 1] or on_fl[idx + 1]):
                        d_prev = float(np.hypot(soles[idx, 0] - soles[idx - 1, 0], soles[idx, 2] - soles[idx - 1, 2])) if on_fl[idx - 1] else 0.0
                        d_next = float(np.hypot(soles[idx + 1, 0] - soles[idx, 0], soles[idx + 1, 2] - soles[idx, 2])) if on_fl[idx + 1] else 0.0
                        d_max = max(d_prev, d_next)
                        if d_max > 0.082:
                            is_bridge = 1 if (on_fl[idx - 1] and on_fl[idx + 1]) else 0
                            scored_lift.append((is_bridge, d_max, idx))
                if not scored_lift:
                    continue
                scored_lift.sort(reverse=True)
                budget = max(0, int(np.sum(on_fl)) - min_keep)
                for _, _, idx in scored_lift[:budget]:
                    need_up = (thresh + 0.05) - float(soles[idx, 1])
                    if need_up > 0.0:
                        R_t = C.quat_mat(t_fr[idx][:4])
                        d_loc = R_t.T @ np.array([0.0, min(0.32, need_up), 0.0], dtype=float)
                        l_fr[idx] = list(l_fr[idx][:4]) + [
                            round(float(l_fr[idx][4]) + float(d_loc[0]), 6),
                            round(float(l_fr[idx][5]) + float(d_loc[1]), 6),
                            round(float(l_fr[idx][6]) + float(d_loc[2]), 6),
                        ]
            frames = C.world_frames(clip, rig_obj)


def _tuck_r6_transition_arms(clip: dict[str, Any], max_out_sin: float = 0.14) -> None:
    """Clamp outward lateral arm flare on upright R6 locomotion transitions so arms stay snug Roblox R6 style."""
    joints = clip.get("joints") or {}
    for arm, side in (("Right Arm", 1.0), ("Left Arm", -1.0)):
        a_fr = (joints.get(arm) or {}).get("frames")
        if not isinstance(a_fr, list):
            continue
        for idx, fr in enumerate(a_fr):
            R = C.quat_mat(fr[:4])
            down = -R[:, 1]
            out_x = side * float(down[0])
            if out_x > max_out_sin:
                # Rotate around Torso Z to bring outward arm back inside max_out_sin
                cur_ang = math.asin(max(-1.0, min(1.0, out_x)))
                tgt_ang = math.asin(max_out_sin)
                delta = -side * (cur_ang - tgt_ang)
                c_d, s_d = math.cos(delta), math.sin(delta)
                Rz = np.array([[c_d, -s_d, 0.0], [s_d, c_d, 0.0], [0.0, 0.0, 1.0]], dtype=float)
                q_new = C.mat_quat(Rz @ R)
                a_fr[idx] = [round(float(v), 6) for v in q_new] + list(fr[4:7])


def _extract_r6_foot_phase_and_events(
    kind: str, clip: dict[str, Any], rig_obj: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Derive foot_phase and footstep events strictly from evaluated R6 sole heights."""
    frames = C.world_frames(clip, rig_obj)
    n_frames = len(frames)
    fps = int(round(C.clip_fps(clip)))
    ground = float(C.rest_ground(rig_obj, ["Left Leg", "Right Leg"]) or -3.0)
    thresh = ground + float(C.CONTACT)
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)

    left_y = [float((fr["Left Leg"] @ sole_loc)[1]) for fr in frames]
    right_y = [float((fr["Right Leg"] @ sole_loc)[1]) for fr in frames]
    left_c = [1.0 if y <= thresh else 0.0 for y in left_y]
    right_c = [1.0 if y <= thresh else 0.0 for y in right_y]
    denom = max(n_frames - 1, 1)
    phases = [round(float(i / denom), 4) for i in range(n_frames)]

    events: list[dict[str, Any]] = []
    for i in range(1, n_frames):
        t = round(i / fps, 6)
        if left_c[i] >= 0.5 and left_c[i - 1] < 0.5:
            events.append({"name": "FootL", "t": t})
        if right_c[i] >= 0.5 and right_c[i - 1] < 0.5:
            events.append({"name": "FootR", "t": t})

    if kind == "jump":
        air = next((i for i in range(n_frames) if left_c[i] < 0.5 and right_c[i] < 0.5), n_frames // 3)
        events.append({"name": "Takeoff", "t": round(air / fps, 6)})
    elif kind == "land":
        land_i = next((i for i in range(n_frames) if left_c[i] >= 0.5 or right_c[i] >= 0.5), 1)
        events.append({"name": "Land", "t": round(land_i / fps, 6)})
    elif kind == "pivot":
        events.append({"name": "PivotPlant", "t": round((n_frames // 4) / fps, 6)})

    events.sort(key=lambda e: float(e["t"]))
    return {"fps": fps, "left_contact": left_c, "right_contact": right_c, "phase": phases}, events


def _extract_foot_phase_and_events(
    kind: str, soma_seq: dict[str, Any], n_frames: int, fps: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    contacts = np.asarray(soma_seq.get("foot_contacts", np.ones((n_frames, 4))), dtype=float)
    if len(contacts) != n_frames:
        idx = np.linspace(0, len(contacts) - 1, n_frames).astype(int)
        contacts = contacts[idx]

    left_c = [round(float(max(row[0], row[1])), 3) for row in contacts]
    right_c = [round(float(max(row[2], row[3])), 3) for row in contacts]
    denom = max(n_frames - 1, 1)
    phases = [round(float(i / denom), 4) for i in range(n_frames)]

    events: list[dict[str, Any]] = []
    for i in range(1, n_frames):
        t = round(i / fps, 6)
        if left_c[i] >= 0.5 and left_c[i - 1] < 0.5:
            events.append({"name": "FootL", "t": t})
        if right_c[i] >= 0.5 and right_c[i - 1] < 0.5:
            events.append({"name": "FootR", "t": t})

    if kind == "jump":
        air = next((i for i in range(n_frames) if left_c[i] < 0.5 and right_c[i] < 0.5), n_frames // 3)
        events.append({"name": "Takeoff", "t": round(air / fps, 6)})
    elif kind == "land":
        land_i = next((i for i in range(n_frames) if left_c[i] >= 0.5 or right_c[i] >= 0.5), 1)
        events.append({"name": "Land", "t": round(land_i / fps, 6)})
    elif kind == "pivot":
        events.append({"name": "PivotPlant", "t": round((n_frames // 4) / fps, 6)})

    events.sort(key=lambda e: float(e["t"]))
    return {"fps": fps, "left_contact": left_c, "right_contact": right_c, "phase": phases}, events


def _synthesize_soma_clip(
    kind: str, spec: dict[str, Any], backend: str = "auto", root: str = ROOT
) -> dict[str, Any]:
    runner = MB.MotionBricksONNXRunner(root=root) if backend != "analytic" else None
    seq = MB.synthesize_soma_inbetween({"kind": kind, **spec}, fps=MB.SOMA_FPS)

    # When MotionBricks ONNX weights are explicitly installed & selected, refine non-loop
    # transitions through the ONNX in-betweener conditioned on start/end context & target frames.
    if runner is not None and runner.model_path is not None and MB.ort is not None and not spec["loop"]:
        pos = seq["positions"]
        rot = seq["rotations"]
        if len(pos) >= 8:
            try:
                seq = runner.infer_segment(pos[:4], rot[:4], pos[-4:], rot[-4:], allowed_tokens=(6,))
            except Exception:
                pass
    return seq


def generate_loco_clip(
    name: str,
    rig: str = "R6",
    backend: str = "auto",
    r6_backend: str = "auto",
    root: str = ROOT,
    anchor_poses: dict[str, dict[str, list[float]]] | None = None,
    target_gait: str | None = None,
) -> dict[str, Any]:
    """Generate one verified clip from the locomotion pack for ``R6`` or ``R15``."""
    if name not in LOCO_SPECS:
        raise ValueError(f"Unknown locomotion clip {name!r}; expected one of {', '.join(LOCO_SPECS)}")

    spec = dict(LOCO_SPECS[name])
    rig_up = str(rig).upper()
    used_native_r6 = False
    anchored_meta: dict[str, Any] | None = None

    if rig_up == "R6" and name in ("walk", "run", "sprint"):
        clip = RLS.synthesize_locomotion(name, name=name, fps=60)
        clip["priority"] = str(spec["priority"])
        clip["loop"] = bool(spec["loop"])
        used_native_r6 = True
        soma_seq = {}
    else:
        soma_seq = _synthesize_soma_clip(spec["kind"], spec, backend=backend, root=root)
        in_place_speed = float(spec["speed"]) if spec["loop"] and float(spec["speed"]) > 0.0 else 0.0
        keep_root = not spec["loop"] and name not in ("turnLeft", "turnRight", "pivot")

        if rig_up == "R6":
            clip = MB.soma_to_r6_controllers(
                soma_seq,
                name=name,
                loop=bool(spec["loop"]),
                priority=str(spec["priority"]),
                in_place_speed=in_place_speed,
                keep_root_motion=keep_root,
                backend=r6_backend,
                root=root,
            )
            # Upgrade 4: Resample R6 idle and transitions to exact 60fps matching r6_loco_synth cycles
            clip = _resample_clip_fps(clip, 60)

            # Resolve exact state-machine boundary anchors for transitions
            entry_pose = None
            exit_pose = None
            exit_yaw = 0.0
            if name in R6_ANCHOR_RULES:
                src_k, dst_k, exit_yaw = R6_ANCHOR_RULES[name]
                if target_gait in ("walk", "run", "sprint"):
                    if name == "start":
                        dst_k = target_gait
                    elif name == "stop":
                        src_k = target_gait
                anchors = dict(anchor_poses or {})
                for need_k in (src_k, dst_k):
                    if need_k and need_k not in anchors:
                        if need_k in ("walk", "run", "sprint"):
                            ref_c = RLS.synthesize_locomotion(need_k, name=need_k, fps=60)
                            anchors[need_k] = _pose_at(ref_c, 0)
                        elif need_k == "idle":
                            ref_idle = generate_loco_clip("idle", rig="R6", backend="analytic", r6_backend=r6_backend, root=root)
                            anchors["idle"] = _pose_at(ref_idle, 0)
                entry_pose = anchors.get(src_k) if src_k else None
                exit_pose = anchors.get(dst_k) if dst_k else None
                if entry_pose is not None or exit_pose is not None:
                    _tuck_r6_transition_arms(clip)
                    anchor_transition_boundaries(
                        clip,
                        entry_pose=entry_pose,
                        exit_pose=exit_pose,
                        exit_yaw_deg=exit_yaw,
                        blend_frames=8,
                    )
                    anchored_meta = {
                        "entry": src_k,
                        "exit": dst_k,
                        "exit_yaw_deg": exit_yaw,
                        "fps": 60,
                    }

            # Refine transition interiors with trained native-R6 residual diffusion (`medium_v3`)
            # while preserving input frame count, pinning 60fps boundary anchors (<= 8 deg),
            # and gating strictly on metrics + validate_r6 + anim_vision hygiene.
            if name in ("start", "stop", "start_walk", "stop_walk", "start_sprint", "stop_sprint", "pivot", "turnLeft", "turnRight") and backend != "analytic":
                _tuck_r6_transition_arms(clip)
                try:
                    import anim_vision as AV  # noqa: PLC0415
                    import motion_fill as MF  # noqa: PLC0415

                    prev_cwd = os.getcwd()
                    try:
                        os.chdir(root)
                        if MF.model_available("medium_v3"):
                            n_in = len(clip.get("times") or [])
                            rig_chk = C.load_rig("R6", root=_rig_root(root, "R6"))
                            _stabilize_r6_contacts_and_hips(spec["kind"], clip, rig_chk)
                            base_av = AV.score_clip(clip, rig=rig_chk, category="locomotion", clip_name=name, root=root)
                            base_overall = float(base_av.get("overall") or 0.0)
                            # Keep MF.fill length aligned to the transition's native frame count (never pad to 35f dead tail)
                            span_target = max(8, n_in - 3)
                            mf_short = max(6, span_target - 2)
                            mf_long = max(mf_short + 2, span_target + 2)
                            anchor_sets = [
                                [0, 1, max(2, n_in - 2), n_in - 1],
                                [0, 1, n_in // 2, max(2, n_in - 2), n_in - 1],
                            ]
                            bad_vision_heads = (
                                "DEAD_TAIL",
                                "LEG_SELF_CLIP",
                                "TORSO_LIMB_CLIP",
                                "FOOT_SLIDE",
                                "GROUND_PEN",
                                "BLOB_SILHOUETTE",
                                "SOCKET_DETACH",
                                "NO_GROUND_CONTACT",
                            )
                            for k_anchors in anchor_sets:
                                mf_clip, mf_info = MF.fill(
                                    clip,
                                    keys=k_anchors,
                                    model="medium_v3",
                                    k=4,
                                    short=mf_short,
                                    long=mf_long,
                                    group="locomotion",
                                    tags=["run"],
                                    quality=0,
                                )
                                picked = next(
                                    (c_i for c_i in (mf_info.get("candidates") or []) if c_i.get("seed") == mf_info.get("picked_seed")),
                                    {},
                                )
                                dtw_val = float(picked.get("dtw_loved") or 0.0)
                                if not ((dtw_val == 0.0 or dtw_val >= 5.0) and int(picked.get("pops", 0)) <= 1):
                                    continue
                                if isinstance(clip.get("root"), list) and len(clip["root"]) >= 2:
                                    r_old = np.asarray(clip["root"], dtype=float)
                                    n_new = len(mf_clip["times"])
                                    u_new = np.linspace(0.0, len(r_old) - 1, n_new)
                                    r_new = []
                                    for u_i in u_new:
                                        i0 = int(math.floor(u_i))
                                        i1 = min(len(r_old) - 1, i0 + 1)
                                        a = float(u_i - i0)
                                        q_r = (1.0 - a) * r_old[i0, :4] + a * r_old[i1, :4]
                                        q_r = q_r / max(float(np.linalg.norm(q_r)), 1e-9)
                                        p_r = (1.0 - a) * r_old[i0, 4:7] + a * r_old[i1, 4:7]
                                        r_new.append([round(float(v), 6) for v in (*q_r, *p_r)])
                                    mf_clip["root"] = r_new
                                _tuck_r6_transition_arms(mf_clip)
                                if entry_pose is not None or exit_pose is not None:
                                    anchor_transition_boundaries(
                                        mf_clip,
                                        entry_pose=entry_pose,
                                        exit_pose=exit_pose,
                                        exit_yaw_deg=exit_yaw,
                                        blend_frames=6,
                                    )
                                _stabilize_r6_contacts_and_hips(spec["kind"], mf_clip, rig_chk)
                                seam_ok = True
                                if entry_pose is not None:
                                    if _pose_seam_delta(_pose_at(mf_clip, 0), entry_pose)["angle_deg"] > 8.0:
                                        seam_ok = False
                                if exit_pose is not None:
                                    if _pose_seam_delta(_pose_at(mf_clip, -1), exit_pose, yaw_offset_deg=exit_yaw)["angle_deg"] > 8.0:
                                        seam_ok = False
                                if not seam_ok or len(C.metrics(mf_clip, rig_chk).get("problems") or []) > 0:
                                    continue
                                if not VR.validate_clip(mf_clip, rig_chk, category="locomotion", root=root).get("pass"):
                                    continue
                                mf_av = AV.score_clip(mf_clip, rig=rig_chk, category="locomotion", clip_name=name, root=root)
                                mf_flags = [str(fl) for fl in (mf_av.get("flags") or [])]
                                has_bad_v = any(fl.startswith(bad_vision_heads) for fl in mf_flags)
                                if str(mf_av.get("gate") or "").upper() != "FAIL" and not has_bad_v and float(mf_av.get("overall") or 0.0) >= base_overall - 3.0:
                                    mf_clip["source"] = {
                                        **(clip.get("source") or {}),
                                        "motion_fill_model": "medium_v3",
                                        "motion_fill_info": mf_info,
                                    }
                                    clip = mf_clip
                                    break
                    finally:
                        os.chdir(prev_cwd)
                except Exception:
                    pass
        elif rig_up == "R15":
            clip = MB.soma_to_r15_clip(
                soma_seq,
                name=name,
                loop=bool(spec["loop"]),
                priority=str(spec["priority"]),
                in_place_speed=in_place_speed,
                keep_root_motion=keep_root,
                root=root,
            )
        else:
            raise ValueError(f"Unsupported locomotion rig {rig!r}; expected 'R6' or 'R15'")

    n_frames = len(clip["times"])
    fps = int(round(C.clip_fps(clip)))
    if rig_up == "R6":
        rig_obj = C.load_rig("R6", root=_rig_root(root, "R6"))
        _stabilize_r6_contacts_and_hips(spec["kind"], clip, rig_obj)
        foot_phase, events = _extract_r6_foot_phase_and_events(spec["kind"], clip, rig_obj)
    else:
        foot_phase, events = _extract_foot_phase_and_events(spec["kind"], soma_seq, n_frames, fps)
    clip["foot_phase"] = foot_phase
    clip["events"] = events
    clip["locomotion"] = {
        **(clip.get("locomotion") or {}),
        "kind": spec["kind"],
        "speed": float(spec["speed"]),
        "target_speed": float(spec.get("target_speed", spec["speed"])),
        "direction": [0.0, 0.0, -1.0],
        "cycle": round(float(clip["duration"]), 4),
        "turn_rate": float(spec["turn_rate"]),
        "entry_pose": spec["entry_pose"],
        "exit_pose": spec["exit_pose"],
        **({"anchored": anchored_meta} if anchored_meta else {}),
    }
    clip["source"] = {
        **(clip.get("source") or {}),
        "generator": "r6_loco_synth.py" if used_native_r6 else "loco_pack.py",
        "backend": "native_r6" if used_native_r6 else backend,
    }
    return clip


def build_loco_pack(
    out_dir: str,
    rig: str = "R6",
    backend: str = "auto",
    clips: list[str] | tuple[str, ...] | None = None,
    r6_backend: str = "auto",
    root: str = ROOT,
    max_seam_deg: float = 8.0,
) -> dict[str, Any]:
    """Generate and validate the full 10-clip locomotion pack + anchored state-machine manifest."""
    names = list(clips) if clips else list(LOCO_ORDER)
    os.makedirs(out_dir, exist_ok=True)
    rig_obj = C.load_rig(rig, root=_rig_root(root, rig))

    # Build base cycles first so transitions anchor directly to exact cycle boundary frames
    cycle_first = [n for n in names if n in ("idle", "walk", "run", "sprint")]
    transitions = [n for n in names if n not in cycle_first]
    build_order = cycle_first + transitions

    entries: dict[str, Any] = {}
    built_clips: dict[str, dict[str, Any]] = {}
    anchor_poses: dict[str, dict[str, list[float]]] = {}
    all_problems: list[str] = []

    for name in build_order:
        clip = generate_loco_clip(
            name,
            rig=rig,
            backend=backend,
            r6_backend=r6_backend,
            root=root,
            anchor_poses=anchor_poses if str(rig).upper() == "R6" else None,
        )
        built_clips[name] = clip
        if name in ("idle", "walk", "run", "sprint"):
            anchor_poses[name] = _pose_at(clip, 0)

    for name in names:
        clip = built_clips[name]
        out_path = os.path.join(out_dir, f"{name}.clip.json")
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(clip, fh, indent=1)

        m = C.metrics(clip, rig_obj)
        sil = SG.check_silhouette(clip, rig_obj)
        vr = VR.validate_clip(clip, rig_obj, root=root) if str(rig).upper() == "R6" else None
        probs = list(m["problems"]) + list(sil["problems"])
        if vr is not None:
            for vp in vr["problems"]:
                if vp not in probs:
                    probs.append(vp)
        if probs:
            all_problems.extend(f"{name}: {p}" for p in probs)

        entries[name] = {
            "file": out_path,
            "frames": len(clip["times"]),
            "fps": int(round(C.clip_fps(clip))),
            "duration": clip["duration"],
            "loop": clip["loop"],
            "locomotion": clip["locomotion"],
            "metrics_problems": m["problems"],
            "silhouette_clear": sil["best_arm_separation"],
            "silhouette_pass": sil["pass"],
            "feet": m.get("feet"),
        }

    seams_rep = verify_loco_seams(built_clips, max_seam_deg=max_seam_deg) if str(rig).upper() == "R6" else None
    if seams_rep is not None and not seams_rep["pass"]:
        all_problems.extend(seams_rep["failures"])

    manifest = {
        "schema": 1,
        "rig": str(rig).upper(),
        "backend": backend,
        "r6_backend": r6_backend if str(rig).upper() == "R6" else None,
        "clips": entries,
        "seams": seams_rep,
        "seam_pass": True if seams_rep is None else bool(seams_rep["pass"]),
        "problems": all_problems,
        "status": "pass" if not all_problems else "fail",
    }
    manifest_path = os.path.join(out_dir, "loco_pack.manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1)
    manifest["manifest_path"] = manifest_path
    return manifest


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--out" not in args:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: loco_pack.py --rig R6|R15 --out <dir> [--clips a,b] [--backend auto|motionbricks|analytic] [--r6-backend auto|blender|cpu]"}))
        return 2

    out_dir = args[args.index("--out") + 1]
    rig = args[args.index("--rig") + 1] if "--rig" in args else "R6"
    backend = args[args.index("--backend") + 1] if "--backend" in args else "auto"
    r6_backend = args[args.index("--r6-backend") + 1] if "--r6-backend" in args else "auto"
    if "--cpu" in args:
        r6_backend = "cpu"
    clips = args[args.index("--clips") + 1].split(",") if "--clips" in args else None

    manifest = build_loco_pack(
        out_dir=out_dir,
        rig=rig,
        backend=backend,
        clips=clips,
        r6_backend=r6_backend,
    )
    print(json.dumps({"schema": 1, "status": manifest["status"], "rig": manifest["rig"], "clips": len(manifest["clips"]), "problems": manifest["problems"], "manifest": manifest["manifest_path"]}, indent=1))
    return 0 if manifest["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
