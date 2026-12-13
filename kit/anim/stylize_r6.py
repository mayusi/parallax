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
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import combat_polish as CP  # noqa: E402
import ik_solver as IK  # noqa: E402
import in_hand as IH  # noqa: E402
import rig_schema as RS  # noqa: E402

PRESETS: dict[str, dict[str, Any]] = {
    "action": {
        "torso_scale": 1.38,
        "arm_scale": 1.28,
        "leg_scale": 1.18,
        "crouch_boost": 0.08,
        "knee_lift": 0.28,
        "forward_lean_deg": 4.0,
        "weight": "medium",
        "apply_polish": True,
    },
    "anime": {
        "torso_scale": 1.52,
        "arm_scale": 1.38,
        "leg_scale": 1.24,
        "crouch_boost": 0.14,
        "knee_lift": 0.36,
        "forward_lean_deg": 6.0,
        "weight": "light",
        "apply_polish": True,
    },
    "heavy": {
        "torso_scale": 1.44,
        "arm_scale": 1.34,
        "leg_scale": 1.22,
        "crouch_boost": 0.16,
        "knee_lift": 0.28,
        "forward_lean_deg": 5.0,
        "weight": "heavy",
        "apply_polish": True,
    },
    "snappy": {
        "torso_scale": 1.30,
        "arm_scale": 1.24,
        "leg_scale": 1.15,
        "crouch_boost": 0.06,
        "knee_lift": 0.24,
        "forward_lean_deg": 3.0,
        "weight": "light",
        "apply_polish": True,
    },
    "locomotion": {
        "torso_scale": 1.16,
        "arm_scale": 1.14,
        "leg_scale": 1.08,
        "crouch_boost": 0.0,
        "knee_lift": 0.24,
        "forward_lean_deg": 0.0,
        "weight": "medium",
        "apply_polish": False,
        "tighten_splay": True,
        "max_splay_deg": 14.0,
        "splay_strength": 0.92,
    },
}


def _clamp_r6_arm_sockets(out_clip: dict[str, Any], rig: dict[str, Any], max_detach: float = 0.26) -> None:
    """Guarantee R6 Right/Left Arm tops never detach beyond ``max_detach`` studs from Torso sockets."""
    if rig.get("rig", "R6").upper() != "R6":
        return
    joints = out_clip.get("joints") or {}
    n = len(out_clip.get("times") or [])
    if n < 1 or "Torso" not in joints:
        return
    two_hand = CP._two_hand_locked(out_clip, rig)
    limit = float(max_detach)
    handedness = str((out_clip.get("source") or {}).get("handedness", "")).lower()
    arm_order = ("Left Arm", "Right Arm") if handedness == "left" else ("Right Arm", "Left Arm")
    piv_map = {"Right Arm": np.array([1.0, 0.5, 0.0]), "Left Arm": np.array([-1.0, 0.5, 0.0])}
    top_map = {"Right Arm": np.array([-0.5, 0.5, 0.0, 1.0]), "Left Arm": np.array([0.5, 0.5, 0.0, 1.0])}
    side_map = {"Right Arm": 1.0, "Left Arm": -1.0}

    def _arm_metrics(fr_w: dict[str, np.ndarray], arm_name: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float, bool]:
        side = side_map[arm_name]
        T = fr_w["Torso"]
        Rt = T[:3, :3]
        T_inv = np.linalg.inv(T)
        sh_w = (T @ np.append(piv_map[arm_name], 1.0))[:3]
        top_w = (fr_w[arm_name] @ top_map[arm_name])[:3]
        diff_w = top_w - sh_w
        dl = Rt.T @ diff_w
        ctr_x = float((T_inv @ np.append(fr_w[arm_name][:3, 3], 1.0))[0])
        same_out = side * ctr_x > 1.15
        ox = max(0.0, side * float(dl[0])) * side
        oy = float(dl[1]) if (same_out and float(dl[1]) < -0.25) else max(0.0, float(dl[1]))
        oz = max(0.0, float(dl[2]))
        out_v = np.array([ox, oy, oz], dtype=float)
        return diff_w, dl, out_v, float(np.linalg.norm(diff_w)), float(np.linalg.norm(out_v)), same_out

    frames = C.world_frames(out_clip, rig)
    for idx_a, arm in enumerate(arm_order):
        if arm not in joints or len(joints[arm].get("frames", [])) != n:
            continue
        other_arm = arm_order[1 - idx_a]
        other_fr = joints[other_arm]["frames"] if (two_hand and idx_a == 0 and other_arm in joints and len(joints[other_arm].get("frames", [])) == n) else None
        fr_list = joints[arm]["frames"]
        for i in range(n):
            fr_w = frames[i]
            if "Torso" not in fr_w or arm not in fr_w:
                continue
            diff_w, dl, out_v, d_raw, d_out, same_out = _arm_metrics(fr_w, arm)
            if not two_hand:
                if d_raw > limit and d_raw > 1e-6:
                    pull_w = -diff_w * ((d_raw - limit) / d_raw)
                    pull_loc = fr_w["Torso"][:3, :3].T @ pull_w
                    fr_list[i][4] = round(float(fr_list[i][4]) + float(pull_loc[0]), 5)
                    fr_list[i][5] = round(float(fr_list[i][5]) + float(pull_loc[1]), 5)
                    fr_list[i][6] = round(float(fr_list[i][6]) + float(pull_loc[2]), 5)
            else:
                pull_loc = None
                if d_out > limit and d_out > 1e-6:
                    pull_loc = -out_v * ((d_out - limit) / d_out)
                elif same_out and d_raw > 0.48 and d_raw > 1e-6:
                    pull_loc = -dl * ((d_raw - 0.48) / d_raw)
                if pull_loc is not None:
                    fr_list[i][4] = round(float(fr_list[i][4]) + float(pull_loc[0]), 5)
                    fr_list[i][5] = round(float(fr_list[i][5]) + float(pull_loc[1]), 5)
                    fr_list[i][6] = round(float(fr_list[i][6]) + float(pull_loc[2]), 5)
                    if other_fr is not None and other_arm in fr_w:
                        hr = (fr_w["Right Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
                        hl = (fr_w["Left Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
                        if float(np.linalg.norm(hr - hl)) <= 1.15:
                            _, o_dl, _, _, _, _ = _arm_metrics(fr_w, other_arm)
                            o_side = side_map[other_arm]
                            o_dl_new = o_dl + pull_loc
                            o_out_new = math.hypot(max(0.0, o_side * float(o_dl_new[0])), max(0.0, float(o_dl_new[1])), max(0.0, float(o_dl_new[2])))
                            if o_out_new <= limit + 1e-4:
                                other_fr[i][4] = round(float(other_fr[i][4]) + float(pull_loc[0]), 5)
                                other_fr[i][5] = round(float(other_fr[i][5]) + float(pull_loc[1]), 5)
                                other_fr[i][6] = round(float(other_fr[i][6]) + float(pull_loc[2]), 5)
        if two_hand and idx_a == 0:
            frames = C.world_frames(out_clip, rig)


def _tighten_r6_arm_splay(
    out_clip: dict[str, Any],
    rig: dict[str, Any],
    max_splay_deg: float = 24.0,
    strength: float = 0.70,
) -> None:
    """Pull splayed outward R6 arm abduction toward the sagittal swing plane (fixes chicken-wing arms)."""
    if rig.get("rig", "R6").upper() != "R6":
        return
    joints = out_clip.get("joints") or {}
    n = len(out_clip.get("times") or [])
    if n < 2 or "Torso" not in joints:
        return
    frames = C.world_frames(out_clip, rig)
    down = np.array([0.0, -1.0, 0.0], dtype=float)
    max_lat = math.sin(math.radians(max_splay_deg))

    for arm, side in (("Right Arm", 1.0), ("Left Arm", -1.0)):
        if arm not in joints or len(joints[arm].get("frames", [])) != n:
            continue
        fr_list = joints[arm]["frames"]
        for i in range(n):
            fr_w = frames[i]
            if "Torso" not in fr_w or arm not in fr_w:
                continue
            R_t = fr_w["Torso"][:3, :3]
            R_a_world = fr_w[arm][:3, :3]
            R_a_loc = R_t.T @ R_a_world
            d_loc = R_a_loc @ down
            outward = float(side * d_loc[0])
            if outward > max_lat:
                excess = outward - max_lat
                target_x = float(side * (outward - float(strength) * excess))
                # Reconstruct sagittal direction preserving forward/back swing in Y-Z plane
                yz = np.array([d_loc[1], d_loc[2]], dtype=float)
                yz_norm = float(np.linalg.norm(yz))
                rem = math.sqrt(max(1e-4, 1.0 - target_x * target_x))
                if yz_norm > 1e-6:
                    yz_tgt = yz * (rem / yz_norm)
                else:
                    yz_tgt = np.array([-rem, 0.0], dtype=float)
                d_tgt = np.array([target_x, yz_tgt[0], yz_tgt[1]], dtype=float)
                d_tgt /= max(float(np.linalg.norm(d_tgt)), 1e-9)

                # Shortest arc from d_loc -> d_tgt applied in Torso local space
                v = np.cross(d_loc, d_tgt)
                s = float(np.linalg.norm(v))
                c = float(np.clip(np.dot(d_loc, d_tgt), -1.0, 1.0))
                if s > 1e-6:
                    ang = math.atan2(s, c)
                    ax = v / s
                    kx, ky, kz = float(ax[0]), float(ax[1]), float(ax[2])
                    K = np.array([[0.0, -kz, ky], [kz, 0.0, -kx], [-ky, kx, 0.0]], dtype=float)
                    R_fix = np.eye(3, dtype=float) + math.sin(ang) * K + (1.0 - math.cos(ang)) * (K @ K)
                    R_new_loc = R_fix @ R_a_loc
                    q_new = C.mat_quat(R_new_loc)
                    fr_list[i] = [round(float(val), 6) for val in q_new] + [round(float(val), 5) for val in fr_list[i][4:7]]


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


def _exaggerate_joint_track(
    frames: list[list[float]],
    scale: float,
    loop: bool = False,
    accent_power: float = 0.0,
) -> list[list[float]]:
    if not frames or abs(scale - 1.0) < 1e-4:
        return copy.deepcopy(frames)
    n = len(frames)
    rvs = np.array([_quat_to_rotvec(f[:4]) for f in frames], dtype=float)
    mean_rv = np.median(rvs, axis=0) * 0.35
    delta = rvs - mean_rv

    # Optional curvature-based extremal accent (amplifies coil wind-ups & strike peaks cleanly)
    accent = np.ones(n, dtype=float)
    if accent_power > 1e-4 and n >= 6:
        ang_sp = np.linalg.norm(np.diff(rvs, axis=0), axis=1)
        sp_full = np.r_[ang_sp[0], ang_sp]
        # Accentuate slower held extremal poses without creating velocity spikes
        peak_sp = max(float(sp_full.max()), 1e-4)
        ext_norm = np.linalg.norm(delta, axis=1) / max(float(np.linalg.norm(delta, axis=1).max()), 1e-4)
        hold_mask = np.clip(1.0 - sp_full / peak_sp, 0.0, 1.0)
        accent += float(accent_power) * ext_norm * hold_mask
        if n >= 5:
            a_ker = np.array([0.1, 0.2, 0.4, 0.2, 0.1], dtype=float)
            accent = np.convolve(np.pad(accent, (2, 2), mode="edge"), a_ker, mode="valid")
            accent = np.convolve(np.pad(accent, (2, 2), mode="edge"), a_ker, mode="valid")

    out: list[list[float]] = []
    max_rad = math.radians(165.0)
    for i, f in enumerate(frames):
        sc = 1.0 + (float(scale) - 1.0) * float(accent[i])
        scaled = mean_rv + delta[i] * sc
        mag = float(np.linalg.norm(scaled))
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
    max_slide_mag: float = 0.38,
) -> None:
    """Keep planted R6 soles pinned cleanly and apply angle-driven fake-knee slides on swing legs.

    Per ``anim.md`` #90 & #71: forward-swinging R6 legs tuck slightly upward & forward to fake
    knee bend while backward-swinging legs tuck downward slightly to hide top corner pokes;
    total offset magnitude is bounded safely (`<= max_slide_mag`) to prevent socket detachment.
    """
    feet = C.feet_of(rig)
    if not feet:
        return
    src_frames = C.world_frames(src_clip, rig)
    ground = C.rest_ground(rig, feet)
    if ground is None:
        return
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
        out_frames_pre = C.world_frames(out_clip, rig)
        for i in range(n):
            if is_planted[i] and parent in src_frames[i] and parent in out_frames_pre[i] and leg in src_frames[i]:
                R_leg_w_src = src_frames[i][leg][:3, :3]
                R_par_w_out = out_frames_pre[i][parent][:3, :3]
                R_loc = R_par_w_out.T @ R_leg_w_src
                fr_list[i][:4] = [round(float(v), 6) for v in C.mat_quat(R_loc)]

        out_frames_now = C.world_frames(out_clip, rig)
        for i in range(n):
            src_sole = src_soles[i]
            cur_sole = (out_frames_now[i][leg] @ sole_loc)[:3]
            if is_planted[i]:
                target_w = np.array([src_sole[0], max(ground, src_sole[1]), src_sole[2]], dtype=float)
                delta_w = target_w - cur_sole
            else:
                # Angle-driven fake-knee lift + forward passing drive on swinging leg (character -Z = fwd)
                torso_R = out_frames_now[i].get(parent, np.eye(4))[:3, :3]
                leg_axis_char = torso_R.T @ (out_frames_now[i][leg][:3, :3] @ np.array([0.0, -1.0, 0.0]))
                fwd_comp = float(-leg_axis_char[2])  # + when leg swings forward (-Z)
                lift_add = float(knee_lift) * float(swing_env[i]) * (0.75 + 0.65 * max(0.0, fwd_comp))
                fwd_shift = float(knee_lift) * 0.72 * float(swing_env[i]) * max(-0.25, fwd_comp)
                # Gentle lateral clearance on swing legs so blocky R6 legs never clip at passing
                lat_sign = 1.0 if "Right" in leg else -1.0
                lat_shift = 0.12 * float(swing_env[i]) * lat_sign
                fwd_world = torso_R @ np.array([lat_shift, 0.0, -fwd_shift], dtype=float)
                target_w = np.array(
                    [src_sole[0] + fwd_world[0], max(ground + 0.06, src_sole[1] + lift_add), src_sole[2] + fwd_world[2]],
                    dtype=float,
                )
                delta_w = target_w - cur_sole
            par_R = out_frames_now[i][parent][:3, :3]
            delta_loc = par_R.T @ delta_w
            cand = np.array(fr_list[i][4:7], dtype=float) + delta_loc
            # Clamp leg slide magnitude so limbs never detach visibly from sockets
            if not is_planted[i]:
                mag = float(np.linalg.norm(cand))
                if mag > max_slide_mag:
                    cand = cand * (max_slide_mag / mag)
            fr_list[i][4] = round(float(cand[0]), 5)
            fr_list[i][5] = round(float(cand[1]), 5)
            fr_list[i][6] = round(float(cand[2]), 5)

        # Guarantee unplanted swing soles never drop into the floor/contact band after mag clamp
        check_frames = C.world_frames(out_clip, rig)
        for i in range(n):
            if not is_planted[i]:
                min_allowed_y = max(ground + 0.06, float(src_soles[i][1]))
                cur_sole_y = float((check_frames[i][leg] @ sole_loc)[1])
                if cur_sole_y < min_allowed_y:
                    lift_corr_w = np.array([0.0, min_allowed_y - cur_sole_y + 0.01, 0.0], dtype=float)
                    par_R = check_frames[i][parent][:3, :3]
                    d_loc = par_R.T @ lift_corr_w
                    fr_list[i][4] = round(float(fr_list[i][4]) + float(d_loc[0]), 5)
                    fr_list[i][5] = round(float(fr_list[i][5]) + float(d_loc[1]), 5)
                    fr_list[i][6] = round(float(fr_list[i][6]) + float(d_loc[2]), 5)

    # Post-pass: guarantee zero lower-leg OBB cross-clipping on R6 passing frames
    if "Right Leg" in (out_clip.get("joints") or {}) and "Left Leg" in (out_clip.get("joints") or {}):
        post_frames = C.world_frames(out_clip, rig)
        r_fr = out_clip["joints"]["Right Leg"]["frames"]
        l_fr = out_clip["joints"]["Left Leg"]["frames"]
        sx, sy, sz = (float(v) * 0.5 for v in rig["sizes"]["Right Leg"])
        half = np.array([sx, sy, sz], dtype=float)
        loc_pts = np.array(
            [[x, y, z, 1.0] for x in (-sx, sx) for y in (-sy, -0.55) for z in (-sz, sz)],
            dtype=float,
        )
        r_soles_src = np.array([(src_frames[i]["Right Leg"] @ np.array([0.0, -sy, 0.0, 1.0]))[:3] for i in range(n)])
        l_soles_src = np.array([(src_frames[i]["Left Leg"] @ np.array([0.0, -sy, 0.0, 1.0]))[:3] for i in range(n)])
        for i in range(n):
            f = post_frames[i]
            pen = 0.0
            for a, b in (("Right Leg", "Left Leg"), ("Left Leg", "Right Leg")):
                pts_w = (f[a] @ loc_pts.T).T[:, :3]
                M_inv = np.linalg.inv(f[b])
                pts_b = (M_inv @ np.c_[pts_w, np.ones(len(pts_w))].T).T[:, :3]
                margin = half - np.abs(pts_b)
                inside = np.all(margin > 0.0, axis=1)
                if np.any(inside):
                    pen = max(pen, float(np.min(margin[inside], axis=1).max()))
            if pen > 0.05:
                r_pl = r_soles_src[i, 1] <= ground + C.CONTACT
                l_pl = l_soles_src[i, 1] <= ground + C.CONTACT
                push = pen + 0.04
                if not r_pl and l_pl:
                    r_fr[i][4] = round(float(r_fr[i][4]) + push, 5)
                elif not l_pl and r_pl:
                    l_fr[i][4] = round(float(l_fr[i][4]) - push, 5)
                else:
                    r_fr[i][4] = round(float(r_fr[i][4]) + 0.5 * push, 5)
                    l_fr[i][4] = round(float(l_fr[i][4]) - 0.5 * push, 5)


def _re_ik_r15_legs(src_clip: dict[str, Any], out_clip: dict[str, Any], rig: dict[str, Any], root: str = ROOT) -> None:
    """Re-solve R15 legs via 2-bone IK after torso exaggeration so feet keep exact world targets."""
    schema = RS.load_schema("R15", root=root or ROOT)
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


def _recompute_weapon_track(
    src_clip: dict[str, Any],
    styled_clip: dict[str, Any],
    rig_obj: dict[str, Any],
) -> None:
    """Re-derive R6 sword tip/grip/edge tracks directly from the final styled arm pose."""
    sw_src = src_clip.get("sword")
    sw_out = styled_clip.get("sword")
    if rig_obj["rig"].upper() != "R6" or not isinstance(sw_src, dict) or not isinstance(sw_out, dict):
        return
    src_tips = sw_src.get("tip")
    src_grips = sw_src.get("grip_path")
    if not (isinstance(src_tips, list) and isinstance(src_grips, list) and src_tips and src_grips):
        return

    src_edges = sw_src.get("edge") or []
    src_W = C.world_frames(src_clip, rig_obj)
    out_W = C.world_frames(styled_clip, rig_obj)
    src_t = np.asarray(src_clip.get("times") or [], dtype=float)
    out_t = np.asarray(styled_clip.get("times") or [], dtype=float)
    if len(src_t) != len(src_tips) or len(out_t) != len(out_W):
        return

    handedness = str((styled_clip.get("source") or {}).get("handedness", "")).lower()
    if handedness == "left":
        arm_name = "Left Arm"
    elif "Left" in str(IH.hands_of(styled_clip) or ""):
        arm_name = "Left Arm"
    else:
        arm_name = "Right Arm"
    if arm_name not in src_W[0] or arm_name not in out_W[0]:
        return

    hand_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    grip_span = float(sw_out.get("grip", sw_src.get("grip", 0.75)))
    blade_len = float(sw_out.get("length", sw_src.get("length", 4.5)))

    out_root = styled_clip.get("root")
    src_root = src_clip.get("root")

    def _to_char(pt: np.ndarray, root_seq: Any, idx: int) -> np.ndarray:
        if isinstance(root_seq, list) and idx < len(root_seq):
            R = C.quat_mat(root_seq[idx][:4])
            o = np.asarray(root_seq[idx][4:7], dtype=float)
            return R @ pt + o
        return pt

    def _from_root(pt: np.ndarray, root_seq: Any, idx: int) -> np.ndarray:
        if isinstance(root_seq, list) and idx < len(root_seq):
            R = C.quat_mat(root_seq[idx][:4])
            o = np.asarray(root_seq[idx][4:7], dtype=float)
            return R.T @ (pt - o)
        return pt

    # Capture arm-local weapon orientation across src frames and re-attach onto out arm frames
    new_tips, new_grips, new_edges = [], [], []
    n_src = len(src_W)
    for i in range(len(out_W)):
        # Match normalized progress so retimed clips track the same local wrist attitude
        t_q = float(out_t[i]) * (float(src_t[-1]) / max(float(out_t[-1]), 1e-6)) if len(out_t) > 1 else 0.0
        j = int(np.argmin(np.abs(src_t - t_q))) if len(src_t) else min(i, n_src - 1)

        R_s = src_W[j][arm_name][:3, :3]
        g_s = _to_char(np.asarray(src_grips[j], dtype=float), src_root, j)
        t_s = _to_char(np.asarray(src_tips[j], dtype=float), src_root, j)
        b_dir_s = t_s - g_s
        b_norm = float(np.linalg.norm(b_dir_s))
        b_u_s = b_dir_s / b_norm if b_norm > 1e-9 else np.array([0.0, 0.0, -1.0], dtype=float)
        b_loc = R_s.T @ b_u_s

        if j < len(src_edges):
            e_s = np.asarray(src_edges[j], dtype=float)
            if isinstance(src_root, list) and j < len(src_root):
                e_s = C.quat_mat(src_root[j][:4]) @ e_s
            e_loc = R_s.T @ e_s
        else:
            e_loc = np.array([0.0, 0.0, -1.0], dtype=float)

        R_o = out_W[i][arm_name][:3, :3]
        h_o = (out_W[i][arm_name] @ hand_loc)[:3]
        b_o = R_o @ b_loc
        bn = float(np.linalg.norm(b_o))
        b_o = b_o / bn if bn > 1e-9 else np.array([0.0, 0.0, -1.0], dtype=float)
        e_o = R_o @ e_loc
        en = float(np.linalg.norm(e_o))
        e_o = e_o / en if en > 1e-9 else np.array([0.0, 0.0, -1.0], dtype=float)

        g_o = h_o - b_o * (grip_span * 0.5)
        t_o = g_o + b_o * max(blade_len, 1.0)
        g_rec = _from_root(g_o, out_root, i)
        t_rec = _from_root(t_o, out_root, i)
        if isinstance(out_root, list) and i < len(out_root):
            e_rec = C.quat_mat(out_root[i][:4]).T @ e_o
        else:
            e_rec = e_o

        new_grips.append([round(float(v), 4) for v in g_rec])
        new_tips.append([round(float(v), 4) for v in t_rec])
        new_edges.append([round(float(v), 4) for v in e_rec])

    sw_out["grip_path"] = new_grips
    sw_out["tip"] = new_tips
    if src_edges:
        sw_out["edge"] = new_edges


def stylize_clip(
    clip: dict[str, Any],
    preset: str = "action",
    rig: dict[str, Any] | str | None = None,
    apply_polish: bool | None = None,
    root: str = ROOT,
    tighten_splay: bool | None = None,
    hitstop_mode: str = "baked",
) -> dict[str, Any]:
    """Apply R6/R15 pose exaggeration, fake-knee limb tuck, crouch drop, socket lock, and optional action polish."""
    root = root or ROOT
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
    t_frames_chk = (joints.get("Torso") or {}).get("frames") or []
    is_tumble = bool((out.get("source") or {}).get("full3d_tumble")) or (
        is_r6 and len(t_frames_chk) == n and min(float(C.quat_mat(fr[:4])[1, 1]) for fr in t_frames_chk) < 0.70
    )
    if is_tumble:
        # Never apply upright exaggeration, forward lean, crouch drop, or combat_polish to 360-deg tumble/inverted clips
        out["source"] = {
            **(out.get("source") or {}),
            "stylized": {
                "preset": preset,
                "bypassed_tumble": True,
            },
        }
        return out

    sty_meta = (out.get("source") or {}).get("stylized")
    if sty_meta:
        # Never compound rotation exaggeration multipliers or re-run splay/socket passes on an already-stylized clip:
        # only apply splay tightening + socket clamp once if requested and not yet applied.
        do_splay = bool(cfg.get("tighten_splay", False)) if tighten_splay is None else bool(tighten_splay)
        already_splayed = isinstance(sty_meta, dict) and bool(sty_meta.get("tighten_splay", False))
        if is_r6 and do_splay and not already_splayed:
            _tighten_r6_arm_splay(
                out,
                rig_obj,
                max_splay_deg=float(cfg.get("max_splay_deg", 24.0)),
                strength=float(cfg.get("splay_strength", 0.70)),
            )
            _clamp_r6_arm_sockets(out, rig_obj, max_detach=0.26)
            if isinstance(sty_meta, dict):
                out["source"]["stylized"] = {**sty_meta, "tighten_splay": True}
        return out

    torso_joints = ("Torso", "Head") if is_r6 else ("LowerTorso", "UpperTorso", "Head")
    arm_joints = ("Right Arm", "Left Arm") if is_r6 else (
        "RightUpperArm", "RightLowerArm", "RightHand", "LeftUpperArm", "LeftLowerArm", "LeftHand"
    )
    leg_joints = ("Right Leg", "Left Leg") if is_r6 else ()

    is_loop = bool(out.get("loop"))
    is_native_timed = bool((out.get("source") or {}).get("native_timed"))
    acc = 0.0 if (is_loop or is_native_timed) else 0.30
    t_sc = 1.0 if (is_native_timed or (preset == "locomotion" and not is_loop)) else float(cfg["torso_scale"])
    a_sc = 1.0 if is_native_timed else float(cfg["arm_scale"])
    l_sc = 1.0 if is_native_timed else float(cfg["leg_scale"])
    for jn in torso_joints:
        if jn in joints and joints[jn].get("frames"):
            joints[jn]["frames"] = _exaggerate_joint_track(joints[jn]["frames"], t_sc, loop=is_loop, accent_power=acc)
    for jn in arm_joints:
        if jn in joints and joints[jn].get("frames"):
            joints[jn]["frames"] = _exaggerate_joint_track(joints[jn]["frames"], a_sc, loop=is_loop, accent_power=acc)
    for jn in leg_joints:
        if jn in joints and joints[jn].get("frames"):
            joints[jn]["frames"] = _exaggerate_joint_track(joints[jn]["frames"], l_sc, loop=is_loop, accent_power=0.0)

    # Pro-R6 athletic forward lean boost on Torso (counter-pitched on Head so gaze stays level)
    lean_add = (0.0 if is_native_timed else float(cfg.get("forward_lean_deg", 0.0))) if is_r6 else 0.0
    if abs(lean_add) > 1e-3 and "Torso" in joints and len(joints["Torso"]["frames"]) == n:
        fr_t = joints["Torso"]["frames"]
        fr_h = joints["Head"]["frames"] if "Head" in joints and len(joints["Head"]["frames"]) == n else None
        for i in range(n):
            u = i / max(n - 1, 1)
            w = 1.0 if is_loop else math.sin(math.pi * u)
            if w > 1e-4:
                Rl = C.euler_mat((-lean_add * w, 0.0, 0.0))
                Rt = C.quat_mat(fr_t[i][:4])
                fr_t[i][:4] = [round(float(v), 6) for v in C.mat_quat(Rt @ Rl)]
                if fr_h is not None:
                    Rh = C.quat_mat(fr_h[i][:4])
                    fr_h[i][:4] = [round(float(v), 6) for v in C.mat_quat(C.euler_mat((lean_add * 0.85 * w, 0.0, 0.0)) @ Rh)]

    # Crouch boost on torso Y without breaking loop wrap or pushing R15 calf boxes into ground
    crouch = (0.0 if is_native_timed else float(cfg["crouch_boost"])) if is_r6 else min(0.03, float(cfg["crouch_boost"]))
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

    # Preserve loop seam smoothly across final 3 frames on looping clips (no 1-frame snap)
    if out.get("loop") and n >= 2:
        for jdata in joints.values():
            fr = jdata.get("frames") or []
            if len(fr) == n:
                f0 = fr[0]
                if n >= 6:
                    for offset, w in ((2, 0.25), (1, 0.60)):
                        idx = n - 1 - offset
                        q = C.slerp(fr[idx][:4], f0[:4], w)
                        p = [round(float(fr[idx][k]) * (1.0 - w) + float(f0[k]) * w, 5) for k in range(4, 7)]
                        fr[idx] = [round(float(v), 6) for v in q] + p
                fr[-1] = list(f0)

    # Optional sagittal arm-splay tightening (fixes splayed chicken-wing arms on neural locomotion clips)
    do_splay = bool(cfg.get("tighten_splay", False)) if tighten_splay is None else bool(tighten_splay)
    if is_r6 and do_splay:
        _tighten_r6_arm_splay(
            out,
            rig_obj,
            max_splay_deg=float(cfg.get("max_splay_deg", 24.0)),
            strength=float(cfg.get("splay_strength", 0.70)),
        )

    # Re-anchor feet cleanly onto ground with fake-knee tuck (R6) or 2-bone IK re-lock (R15)
    if is_r6:
        _restock_r6_legs(clip, out, rig_obj, knee_lift=float(cfg["knee_lift"]))
        import smpl_retarget as SR  # noqa: PLC0415
        leg_lim = 0.40 if (is_loop or preset == "locomotion") else 0.44
        SR.clamp_r6_leg_sockets(out, rig_obj, max_detach=leg_lim)
    else:
        _re_ik_r15_legs(clip, out, rig_obj, root=root)

    src_cat = str((out.get("source") or {}).get("category") or "").lower()
    has_combat_signal = (
        bool(isinstance(out.get("sword"), dict) and out["sword"].get("tip"))
        or any(str(e.get("name", "")).lower() in C.HIT_NAMES for e in (out.get("events") or []))
        or src_cat == "combat"
    )
    is_native_timed = bool((out.get("source") or {}).get("native_timed"))
    should_polish = bool(cfg["apply_polish"] and not out.get("loop")) if apply_polish is None else bool(apply_polish)
    if should_polish and not out.get("loop") and (apply_polish is True or (has_combat_signal and (not is_native_timed or hitstop_mode != "baked"))):
        out = CP.retime_combat(out, {"weight": str(cfg["weight"]), "hitstop_mode": hitstop_mode}, rig=rig_obj)

    if is_r6:
        import motionbricks_bridge as MB  # noqa: PLC0415
        import smpl_retarget as SR  # noqa: PLC0415
        leg_lim = 0.40 if (is_loop or preset == "locomotion") else 0.44
        MB._enforce_r6_leg_clearance(out, rig_obj)
        SR.clamp_r6_leg_sockets(out, rig_obj, max_detach=leg_lim)
        _clamp_r6_arm_sockets(out, rig_obj, max_detach=0.26)
        _recompute_weapon_track(clip, out, rig_obj)
        # For non-looping locomotion transitions (e.g. ONNX walk->run), ensure each stance foot touches down
        # cleanly without exceeding floor-slide thresholds.
        if preset == "locomotion" and not is_loop and n >= 6:
            wf_loco = C.world_frames(out, rig_obj)
            ground_l = float(C.rest_ground(rig_obj, ["Right Leg", "Left Leg"]) or -3.0)
            sole_loc_l = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
            for leg_n in ("Right Leg", "Left Leg"):
                if leg_n not in joints:
                    continue
                l_fr_l = joints[leg_n]["frames"]
                s_pts = np.array([(wf_loco[k][leg_n] @ sole_loc_l)[:3] for k in range(n)], dtype=float)
                min_s = float(s_pts[:, 1].min())
                if ground_l + C.CONTACT - 0.005 < min_s < ground_l + 0.35:
                    # Anchor lowest 2+ frames down gently within hip-socket limits
                    low_k = int(np.argmin(s_pts[:, 1]))
                    for k_idx in range(max(0, low_k - 1), min(n, low_k + 2)):
                        need_d = ground_l - float(s_pts[k_idx, 1])
                        R_t_k = wf_loco[k_idx]["Torso"][:3, :3]
                        dp_l = R_t_k.T @ np.array([0.0, need_d, 0.0], dtype=float)
                        p_k = np.asarray(l_fr_l[k_idx][4:7], dtype=float) + dp_l
                        pn_k = float(np.linalg.norm(p_k))
                        if pn_k > leg_lim:
                            p_k = p_k * (leg_lim / pn_k)
                        l_fr_l[k_idx][4:7] = [round(float(v), 5) for v in p_k]
                # Lift any fast horizontal floor-sliding step frame slightly above ground + C.CONTACT
                wf_chk = C.world_frames(out, rig_obj)
                s_pts2 = np.array([(wf_chk[k][leg_n] @ sole_loc_l)[:3] for k in range(n)], dtype=float)
                for k_idx in range(1, n):
                    if s_pts2[k_idx - 1, 1] <= ground_l + C.CONTACT and s_pts2[k_idx, 1] <= ground_l + C.CONTACT:
                        step_xz = math.hypot(float(s_pts2[k_idx, 0] - s_pts2[k_idx - 1, 0]), float(s_pts2[k_idx, 2] - s_pts2[k_idx - 1, 2]))
                        if step_xz > 0.09:
                            lift_y = (ground_l + C.CONTACT + 0.025) - float(s_pts2[k_idx, 1])
                            if lift_y > 0.0:
                                R_t_k = wf_chk[k_idx]["Torso"][:3, :3]
                                p_k = np.asarray(l_fr_l[k_idx][4:7], dtype=float) + R_t_k.T @ np.array([0.0, lift_y, 0.0], dtype=float)
                                l_fr_l[k_idx][4:7] = [round(float(v), 5) for v in p_k]
            SR.clamp_r6_leg_sockets(out, rig_obj, max_detach=leg_lim)
            wf_floor = C.world_frames(out, rig_obj)
            t_fr_l = (joints.get("Torso") or {}).get("frames") or []
            for k_idx in range(min(n, len(t_fr_l))):
                leg_ys = [
                    float((wf_floor[k_idx][leg_n] @ sole_loc_l)[1])
                    for leg_n in ("Right Leg", "Left Leg")
                    if leg_n in wf_floor[k_idx]
                ]
                if leg_ys:
                    min_y_k = min(leg_ys)
                    if min_y_k < ground_l - 0.03:
                        t_fr_l[k_idx][5] = round(float(t_fr_l[k_idx][5]) + (ground_l - 0.025 - min_y_k), 5)
        # Preserve exact loop seam after socket clamping
        if bool(out.get("loop")) and len(out.get("times") or []) >= 2:
            for jd in (out.get("joints") or {}).values():
                fr = jd.get("frames") or []
                if len(fr) == len(out["times"]):
                    fr[-1] = list(fr[0])

    out["source"] = {
        **(out.get("source") or {}),
        "stylized": {
            "preset": preset,
            "torso_scale": cfg["torso_scale"],
            "arm_scale": cfg["arm_scale"],
            "tighten_splay": do_splay,
            "hitstop_mode": hitstop_mode,
        },
    }
    return out


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--out" not in args:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: stylize_r6.py <in.clip.json> --out <out.clip.json> [--preset action|anime|heavy|snappy|locomotion] [--rig R6|R15] [--tighten-splay] [--hitstop-mode baked|engine]"}))
        return 2
    in_path = args[0]
    out_path = args[args.index("--out") + 1]
    preset = args[args.index("--preset") + 1] if "--preset" in args else "action"
    rig = args[args.index("--rig") + 1] if "--rig" in args else None
    tighten_splay = True if "--tighten-splay" in args else None
    hitstop_mode = args[args.index("--hitstop-mode") + 1] if "--hitstop-mode" in args else "baked"

    clip = C.load_clip(in_path)
    out = stylize_clip(clip, preset=preset, rig=rig, root=ROOT, tighten_splay=tighten_splay, hitstop_mode=hitstop_mode)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    ih_worst = None
    if out.get("rig", "R6") == "R6" and isinstance(out.get("sword"), dict) and out["sword"].get("tip"):
        ih = IH.read(out)
        ih_worst = round(float(ih.get("worst", 0.0)), 4)
        if ih_worst > 0.18:
            print(json.dumps({"schema": 1, "status": "fail", "out": out_path, "rig": out["rig"], "preset": preset, "in_hand_worst": ih_worst}))
            return 1
    print(json.dumps({"schema": 1, "status": "pass", "out": out_path, "rig": out["rig"], "preset": preset, **({"in_hand_worst": ih_worst} if ih_worst is not None else {})}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
