"""stylize_r6.py — Stylized R6/R15 "De-Mocapifier" pass for MotionBricks & mocap clips.

Raw neural or mocap motion (NVIDIA MotionBricks SOMA, BVH, or video mocap) looks
realistic on a 30-joint human skeleton, but when retargeted onto rigid 6-block
Roblox R6 (or R15) avatars it often reads restrained and floaty.

``stylize_clip`` converts realistic retargeted clips into punchy Roblox/anime game feel:
1. Contrast exaggeration: amplifies hip/torso twist & lean contrast and widens arm/leg
   swing arcs around each joint's mean pose while preserving exact loop closure.
2. Stance drop & R6 fake-knee lift: lowers the torso center of gravity on active beats
   and adds R6-style upward knee/thigh tuck during unplanted leg swing frames while
   strictly keeping planted feet pinned on the floor (zero foot slide / skate / pop).
3. Action timing polish: optionally applies anticipation/snap/hitstop spacing via
   ``combat_polish.polish_clip`` for non-looping combat/action clips.

CLI:
    python kit/anim/stylize_r6.py <in.clip.json> --out <out.clip.json>
        [--preset action|anime|heavy|snappy|locomotion] [--rig R6|R15]
"""

from __future__ import annotations

import copy
import json
import math
import os
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import combat_polish as CP  # noqa: E402
import ik_solver as IK  # noqa: E402
import rig_schema as RS  # noqa: E402

PRESETS: dict[str, dict[str, Any]] = {
    "action": {
        "torso_scale": 1.38,
        "arm_scale": 1.28,
        "leg_scale": 1.18,
        "crouch_boost": 0.08,
        "knee_lift": 0.22,
        "weight": "medium",
        "apply_polish": True,
    },
    "anime": {
        "torso_scale": 1.52,
        "arm_scale": 1.38,
        "leg_scale": 1.24,
        "crouch_boost": 0.14,
        "knee_lift": 0.28,
        "weight": "light",
        "apply_polish": True,
    },
    "heavy": {
        "torso_scale": 1.44,
        "arm_scale": 1.34,
        "leg_scale": 1.22,
        "crouch_boost": 0.16,
        "knee_lift": 0.24,
        "weight": "heavy",
        "apply_polish": True,
    },
    "snappy": {
        "torso_scale": 1.30,
        "arm_scale": 1.24,
        "leg_scale": 1.15,
        "crouch_boost": 0.06,
        "knee_lift": 0.20,
        "weight": "light",
        "apply_polish": True,
    },
    "locomotion": {
        "torso_scale": 1.28,
        "arm_scale": 1.25,
        "leg_scale": 1.10,
        "crouch_boost": 0.0,
        "knee_lift": 0.22,
        "weight": "medium",
        "apply_polish": False,
    },
}


def _quat_to_rotvec(q: list[float] | np.ndarray) -> np.ndarray:
    x, y, z, w = (float(v) for v in q[:4])
    n = math.sqrt(x * x + y * y + z * z + w * w)
    if n < 1e-12:
        return np.zeros(3, dtype=float)
    x, y, z, w = x / n, y / n, z / n, w / n
    if w < 0.0:
        x, y, z, w = -x, -y, -z, -w
    v_norm = math.sqrt(x * x + y * y + z * z)
    if v_norm < 1e-9:
        return np.zeros(3, dtype=float)
    ang = 2.0 * math.atan2(v_norm, min(1.0, w))
    return np.array([x, y, z], dtype=float) * (ang / v_norm)


def _rotvec_to_quat(rv: np.ndarray) -> list[float]:
    ang = float(np.linalg.norm(rv))
    if ang < 1e-9:
        return [0.0, 0.0, 0.0, 1.0]
    ax = rv / ang
    s = math.sin(0.5 * ang)
    c = math.cos(0.5 * ang)
    return [round(float(ax[0] * s), 6), round(float(ax[1] * s), 6), round(float(ax[2] * s), 6), round(float(c), 6)]


def _exaggerate_joint_track(frames: list[list[float]], scale: float) -> list[list[float]]:
    if not frames or abs(scale - 1.0) < 1e-4:
        return copy.deepcopy(frames)
    rvs = np.array([_quat_to_rotvec(f[:4]) for f in frames], dtype=float)
    # Keep rotation scale smooth and cap single-axis angle below 165 deg to prevent quaternion flip
    mean_rv = np.median(rvs, axis=0) * 0.35
    out: list[list[float]] = []
    for i, f in enumerate(frames):
        scaled = mean_rv + (rvs[i] - mean_rv) * float(scale)
        mag = float(np.linalg.norm(scaled))
        max_rad = math.radians(165.0)
        if mag > max_rad:
            scaled = scaled * (max_rad / mag)
        out.append(_rotvec_to_quat(scaled) + [round(float(v), 5) for v in f[4:7]])
    return out


def _unplanted_envelopes(contact_bool: np.ndarray, n: int) -> np.ndarray:
    """Build smooth [0..1] sine bell envelopes over unplanted leg spans (zero at transitions)."""
    env = np.zeros(n, dtype=float)
    i = 0
    while i < n:
        if not contact_bool[i]:
            j = i
            while j + 1 < n and not contact_bool[j + 1]:
                j += 1
            span = j - i + 1
            if span >= 3:
                for k in range(span):
                    u = (k + 1) / (span + 1)
                    env[i + k] = math.sin(math.pi * u)
            i = j + 1
        else:
            i += 1
    return env


def _restock_r6_legs(
    src_clip: dict[str, Any],
    out_clip: dict[str, Any],
    rig: dict[str, Any],
    knee_lift: float,
) -> None:
    """Keep planted R6 soles pinned exactly to source sole trajectory and tuck unplanted swing legs."""
    feet = C.feet_of(rig)
    if not feet:
        return
    src_frames = C.world_frames(src_clip, rig)
    ground = C.rest_ground(rig, feet)
    if ground is None:
        return
    out_frames = C.world_frames(out_clip, rig)
    n = len(out_clip["times"])

    for leg in feet:
        if leg not in (out_clip.get("joints") or {}) or leg not in (src_clip.get("joints") or {}):
            continue
        parent = rig["joints"][leg]["parent"]
        sole_loc = np.array([0.0, -rig["sizes"][leg][1] / 2.0, 0.0, 1.0], dtype=float)
        src_soles = np.array([(src_frames[i][leg] @ sole_loc)[:3] for i in range(n)], dtype=float)
        is_planted = src_soles[:, 1] <= ground + C.CONTACT
        swing_env = _unplanted_envelopes(is_planted, n)

        fr_list = out_clip["joints"][leg]["frames"]
        # Match source rotation closely on planted frames so foot tilt never pops or clips
        for i in range(n):
            if is_planted[i]:
                src_f = src_clip["joints"][leg]["frames"][i]
                fr_list[i][:4] = list(src_f[:4])

        # Re-evaluate world frames after updating planted rotations
        out_frames_now = C.world_frames(out_clip, rig)
        for i in range(n):
            src_sole = src_soles[i]
            cur_sole = (out_frames_now[i][leg] @ sole_loc)[:3]
            if is_planted[i]:
                target_w = np.array([src_sole[0], max(ground, src_sole[1]), src_sole[2]], dtype=float)
                delta_w = target_w - cur_sole
            else:
                # Re-anchor near source XZ + add smooth fake-knee lift above floor
                lift_add = float(knee_lift) * float(swing_env[i])
                target_w = np.array([src_sole[0], max(ground + 0.05, src_sole[1] + lift_add), src_sole[2]], dtype=float)
                delta_w = target_w - cur_sole
            par_R = out_frames_now[i][parent][:3, :3]
            delta_loc = par_R.T @ delta_w
            fr_list[i][4] = round(float(fr_list[i][4]) + float(delta_loc[0]), 5)
            fr_list[i][5] = round(float(fr_list[i][5]) + float(delta_loc[1]), 5)
            fr_list[i][6] = round(float(fr_list[i][6]) + float(delta_loc[2]), 5)


def _re_ik_r15_legs(src_clip: dict[str, Any], out_clip: dict[str, Any], rig: dict[str, Any], root: str = ".") -> None:
    """Re-solve R15 legs via 2-bone IK after torso exaggeration so feet keep exact world targets."""
    schema = RS.load_schema("R15", root=root)
    src_frames = C.world_frames(src_clip, rig)
    out_frames = C.world_frames(out_clip, rig)
    n = len(out_clip["times"])
    down = np.array([0.0, -1.0, 0.0], dtype=float)
    ankle_to_sole = abs(schema.ground_y - schema.chains["right_leg"].rest_pivots[2][1])

    root_arr = out_clip.get("root")
    for ch_key, u_name, l_name, f_name in (
        ("right_leg", "RightUpperLeg", "RightLowerLeg", "RightFoot"),
        ("left_leg", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot"),
    ):
        if u_name not in out_clip["joints"] or l_name not in out_clip["joints"]:
            continue
        ch = schema.chains[ch_key]
        hip_off = ch.rest_pivots[0] - schema.rest_pos["LowerTorso"]
        ankle_off_loc = ch.rest_pivots[2] - schema.rest_pos[f_name]
        for i in range(n):
            R_inv_root = np.eye(3, dtype=float)
            p_root = np.zeros(3, dtype=float)
            if isinstance(root_arr, list) and i < len(root_arr):
                R_inv_root = C.quat_mat(root_arr[i][:4]).T
                p_root = np.asarray(root_arr[i][4:7], dtype=float)
            M_lt_ch = np.eye(4, dtype=float)
            M_lt_ch[:3, :3] = R_inv_root @ out_frames[i]["LowerTorso"][:3, :3]
            M_lt_ch[:3, 3] = R_inv_root @ (out_frames[i]["LowerTorso"][:3, 3] - p_root)
            R_torso = M_lt_ch[:3, :3]
            hip_piv = M_lt_ch[:3, 3] + R_torso @ hip_off
            tgt_ankle = R_inv_root @ (src_frames[i][f_name][:3, 3] - p_root) + (
                R_inv_root @ src_frames[i][f_name][:3, :3] @ ankle_off_loc
            )
            sol = IK.solve_two_bone_ik(
                hip_piv,
                tgt_ankle,
                ch.bone_lengths[0],
                ch.bone_lengths[1],
                pole_vec=R_torso @ np.array([0.0, 0.0, -1.0], dtype=float),
                rest_upper_dir=down,
                rest_lower_dir=down,
                foot_floor_y=schema.ground_y + ankle_to_sole,
            )
            out_clip["joints"][u_name]["frames"][i] = C.mat_quat(R_torso.T @ sol["R_upper"]) + [0.0, 0.0, 0.0]
            out_clip["joints"][l_name]["frames"][i] = C.mat_quat(sol["R_upper"].T @ sol["R_lower"]) + [0.0, 0.0, 0.0]
            if f_name in out_clip["joints"]:
                R_f_world = R_inv_root @ src_frames[i][f_name][:3, :3]
                out_clip["joints"][f_name]["frames"][i] = C.mat_quat(sol["R_lower"].T @ R_f_world) + [0.0, 0.0, 0.0]

    # Guard against calf-box ground penetration when knees bend over thin R15 feet:
    # if LowerLeg bottom dips below ground - 0.03, nudge LowerTorso up on that frame and re-solve both legs.
    for _pass in range(2):
        check_frames = C.world_frames(out_clip, rig)
        fixed_any = False
        for i in range(n):
            low_calf = min(
                C.lowest(rig, "RightLowerLeg", check_frames[i]["RightLowerLeg"]),
                C.lowest(rig, "LeftLowerLeg", check_frames[i]["LeftLowerLeg"]),
            )
            min_allowed = schema.ground_y - 0.025
            if low_calf < min_allowed:
                fixed_any = True
                lt_fr = out_clip["joints"]["LowerTorso"]["frames"][i]
                lt_fr[5] = round(float(lt_fr[5]) + (min_allowed - low_calf) + 0.005, 5)
        if not fixed_any:
            break
        out_frames = C.world_frames(out_clip, rig)
        for ch_key, u_name, l_name, f_name in (
            ("right_leg", "RightUpperLeg", "RightLowerLeg", "RightFoot"),
            ("left_leg", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot"),
        ):
            if u_name not in out_clip["joints"] or l_name not in out_clip["joints"]:
                continue
            ch = schema.chains[ch_key]
            hip_off = ch.rest_pivots[0] - schema.rest_pos["LowerTorso"]
            ankle_off_loc = ch.rest_pivots[2] - schema.rest_pos[f_name]
            for i in range(n):
                R_inv_root = np.eye(3, dtype=float)
                p_root = np.zeros(3, dtype=float)
                if isinstance(root_arr, list) and i < len(root_arr):
                    R_inv_root = C.quat_mat(root_arr[i][:4]).T
                    p_root = np.asarray(root_arr[i][4:7], dtype=float)
                M_lt_ch = np.eye(4, dtype=float)
                M_lt_ch[:3, :3] = R_inv_root @ out_frames[i]["LowerTorso"][:3, :3]
                M_lt_ch[:3, 3] = R_inv_root @ (out_frames[i]["LowerTorso"][:3, 3] - p_root)
                R_torso = M_lt_ch[:3, :3]
                hip_piv = M_lt_ch[:3, 3] + R_torso @ hip_off
                tgt_ankle = R_inv_root @ (src_frames[i][f_name][:3, 3] - p_root) + (
                    R_inv_root @ src_frames[i][f_name][:3, :3] @ ankle_off_loc
                )
                sol = IK.solve_two_bone_ik(
                    hip_piv,
                    tgt_ankle,
                    ch.bone_lengths[0],
                    ch.bone_lengths[1],
                    pole_vec=R_torso @ np.array([0.0, 0.0, -1.0], dtype=float),
                    rest_upper_dir=down,
                    rest_lower_dir=down,
                    foot_floor_y=schema.ground_y + ankle_to_sole,
                )
                out_clip["joints"][u_name]["frames"][i] = C.mat_quat(R_torso.T @ sol["R_upper"]) + [0.0, 0.0, 0.0]
                out_clip["joints"][l_name]["frames"][i] = C.mat_quat(sol["R_upper"].T @ sol["R_lower"]) + [0.0, 0.0, 0.0]
                if f_name in out_clip["joints"]:
                    R_f_world = R_inv_root @ src_frames[i][f_name][:3, :3]
                    out_clip["joints"][f_name]["frames"][i] = C.mat_quat(sol["R_lower"].T @ R_f_world) + [0.0, 0.0, 0.0]


def stylize_clip(
    clip: dict[str, Any],
    preset: str = "action",
    rig: dict[str, Any] | str | None = None,
    apply_polish: bool | None = None,
    root: str = ".",
) -> dict[str, Any]:
    """Apply R6/R15 pose exaggeration, fake-knee limb tuck, crouch drop, and optional action polish."""
    if preset not in PRESETS:
        raise ValueError(f"Unknown stylize preset {preset!r}; expected {', '.join(PRESETS)}")
    cfg = PRESETS[preset]

    if isinstance(rig, dict):
        rig_obj = rig
    else:
        rig_name = str(rig or clip.get("rig") or "R6")
        rig_obj = C.load_rig(rig_name, root=root)

    out = copy.deepcopy(clip)
    joints = out.get("joints") or {}
    n = len(out.get("times") or [])
    if n < 2:
        return out

    is_r6 = rig_obj["rig"].upper() == "R6"
    torso_joints = ("Torso", "Head") if is_r6 else ("LowerTorso", "UpperTorso", "Head")
    arm_joints = ("Right Arm", "Left Arm") if is_r6 else (
        "RightUpperArm", "RightLowerArm", "RightHand", "LeftUpperArm", "LeftLowerArm", "LeftHand"
    )
    leg_joints = ("Right Leg", "Left Leg") if is_r6 else ()

    for jn in torso_joints:
        if jn in joints and joints[jn].get("frames"):
            joints[jn]["frames"] = _exaggerate_joint_track(joints[jn]["frames"], cfg["torso_scale"])
    for jn in arm_joints:
        if jn in joints and joints[jn].get("frames"):
            joints[jn]["frames"] = _exaggerate_joint_track(joints[jn]["frames"], cfg["arm_scale"])
    for jn in leg_joints:
        if jn in joints and joints[jn].get("frames"):
            joints[jn]["frames"] = _exaggerate_joint_track(joints[jn]["frames"], cfg["leg_scale"])

    # Crouch boost on torso Y without breaking loop wrap or pushing R15 calf boxes into ground
    crouch = float(cfg["crouch_boost"]) if is_r6 else min(0.03, float(cfg["crouch_boost"]))
    torso_key = "Torso" if is_r6 else "LowerTorso"
    if crouch > 1e-4 and torso_key in joints and len(joints[torso_key]["frames"]) == n:
        fr_t = joints[torso_key]["frames"]
        for i in range(n):
            u = i / max(n - 1, 1)
            env = 0.0 if (out.get("loop") and i in (0, n - 1)) else math.sin(math.pi * u)
            new_y = float(fr_t[i][5]) - crouch * env
            if not is_r6:
                new_y = max(-0.08, new_y)
            fr_t[i][5] = round(new_y, 5)

    # Preserve loop seam on looping clips
    if out.get("loop") and n >= 2:
        for jdata in joints.values():
            fr = jdata.get("frames") or []
            if len(fr) == n:
                fr[-1] = list(fr[0])

    # Re-anchor feet cleanly onto ground with fake-knee tuck (R6) or 2-bone IK re-lock (R15)
    if is_r6:
        _restock_r6_legs(clip, out, rig_obj, knee_lift=float(cfg["knee_lift"]))
    else:
        _re_ik_r15_legs(clip, out, rig_obj, root=root)

    should_polish = bool(cfg["apply_polish"] and not out.get("loop")) if apply_polish is None else bool(apply_polish)
    if should_polish and not out.get("loop"):
        out = CP.retime_combat(out, {"weight": str(cfg["weight"])}, rig=rig_obj)

    out["source"] = {
        **(out.get("source") or {}),
        "stylized": {"preset": preset, "torso_scale": cfg["torso_scale"], "arm_scale": cfg["arm_scale"]},
    }
    return out


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--out" not in args:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: stylize_r6.py <in.clip.json> --out <out.clip.json> [--preset action|anime|heavy|snappy|locomotion]"}))
        return 2
    in_path = args[0]
    out_path = args[args.index("--out") + 1]
    preset = args[args.index("--preset") + 1] if "--preset" in args else "action"
    rig = args[args.index("--rig") + 1] if "--rig" in args else None

    clip = C.load_clip(in_path)
    out = stylize_clip(clip, preset=preset, rig=rig)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print(json.dumps({"schema": 1, "status": "pass", "out": out_path, "rig": out["rig"], "preset": preset}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
