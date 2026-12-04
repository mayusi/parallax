"""coupled_pair.py — Coupled two-character contact, parry-lock, and grab/throw constraint solver.

Jointly adjusts attacker and victim root/limb trajectories around contact windows
(blade impact, parry lock, grab/throw) on a shared FPS-agnostic timeline while enforcing:
  - Physical contact convergence between specified attacker & victim parts
  - Smooth C2 skirt blending so no joint pops or velocity spikes are introduced
  - Grounded soles (zero floor penetration) on both characters
  - COM-over-feet A-frame balance (via ``motion_core.frame_balance_margin``) on both characters

CLI (single-line JSON verdict on stdout):
    python kit/anim/coupled_pair.py <attacker.clip.json> <victim.clip.json>
        --contacts <contacts.json> [--out-dir <dir>] [--spacing 3.2] [--victim-yaw 180]
    python kit/anim/coupled_pair.py <attacker.clip.json> <victim.clip.json>
        --contact blade_impact:0.20:0.35:RightHand:Torso [--out-dir <dir>]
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
import motion_core as MC  # noqa: E402

_CONTACT_DEFAULTS: dict[str, dict[str, float]] = {
    "blade_impact": {"target_dist": 0.35, "weight_attacker": 0.40, "weight_victim": 0.60},
    "parry_lock": {"target_dist": 0.18, "weight_attacker": 0.50, "weight_victim": 0.50},
    "grab": {"target_dist": 0.18, "weight_attacker": 0.35, "weight_victim": 0.65},
    "throw": {"target_dist": 0.20, "weight_attacker": 0.30, "weight_victim": 0.70},
    "contact": {"target_dist": 0.30, "weight_attacker": 0.45, "weight_victim": 0.55},
}

_ARM_FROM_PART = {
    "RightHand": "Right Arm",
    "Right Arm": "Right Arm",
    "BladeTip": "Right Arm",
    "LeftHand": "Left Arm",
    "Left Arm": "Left Arm",
}


def _resample_clip(clip_data: dict[str, Any], target_times: list[float], fps: float) -> dict[str, Any]:
    """Resample an R6 clip onto an exact shared timeline using quaternion SLERP & linear positions."""
    src_t = np.asarray(clip_data.get("times") or [0.0], dtype=float)
    out = copy.deepcopy(clip_data)
    out["fps"] = round(float(fps), 3)
    out["times"] = [round(float(t), 6) for t in target_times]
    out["duration"] = round(float(target_times[-1]), 6) if target_times else 0.0

    def _interp_track(frames: list[list[float]], t_q: float) -> list[float]:
        if len(frames) == 1 or len(src_t) <= 1:
            return list(frames[0])
        u = float(np.interp(t_q, src_t, np.arange(len(src_t), dtype=float)))
        i = int(math.floor(u))
        j = min(len(frames) - 1, i + 1)
        w = u - i
        q = C.slerp(frames[i][:4], frames[j][:4], w)
        p = [float(frames[i][k]) * (1.0 - w) + float(frames[j][k]) * w for k in range(4, min(7, len(frames[i])))]
        return [round(float(v), 6) for v in q] + [round(float(v), 5) for v in p]

    for jname, jdata in (clip_data.get("joints") or {}).items():
        fr = jdata.get("frames") if isinstance(jdata, dict) else None
        if fr:
            out["joints"][jname]["frames"] = [_interp_track(fr, t) for t in target_times]

    if isinstance(clip_data.get("root"), list) and len(clip_data["root"]) == len(src_t):
        out["root"] = [_interp_track(clip_data["root"], t) for t in target_times]
    else:
        out["root"] = [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in target_times]

    if isinstance(clip_data.get("sword"), dict):
        sw = copy.deepcopy(clip_data["sword"])
        for track in ("tip", "grip_path", "edge"):
            if isinstance(sw.get(track), list) and len(sw[track]) == len(src_t):
                vecs = np.asarray(sw[track], dtype=float)
                sw[track] = [
                    [round(float(np.interp(t, src_t, vecs[:, c])), 4) for c in range(3)]
                    for t in target_times
                ]
        out["sword"] = sw
    return out


def _part_world_point(
    clip_data: dict[str, Any],
    wf_i: dict[str, np.ndarray],
    idx: int,
    part: str,
    stage_offset: np.ndarray,
    stage_rot: np.ndarray,
) -> np.ndarray:
    """Compute world-space 3D position of ``part`` (BladeTip, RightHand, LeftHand, Foot, Torso, etc.)."""
    if part == "BladeTip" and isinstance(clip_data.get("sword"), dict) and clip_data["sword"].get("tip"):
        p_loc = np.asarray(clip_data["sword"]["tip"][idx], dtype=float)
        if isinstance(clip_data.get("root"), list) and idx < len(clip_data["root"]):
            r = clip_data["root"][idx]
            p = C.quat_mat(r[:4]) @ p_loc + np.asarray(r[4:7], dtype=float)
        else:
            p = p_loc
    elif part in ("RightHand", "Right Arm") and "Right Arm" in wf_i:
        p = (wf_i["Right Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
    elif part in ("LeftHand", "Left Arm") and "Left Arm" in wf_i:
        p = (wf_i["Left Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
    elif part in ("RightFoot", "Right Leg") and "Right Leg" in wf_i:
        p = (wf_i["Right Leg"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
    elif part in ("LeftFoot", "Left Leg") and "Left Leg" in wf_i:
        p = (wf_i["Left Leg"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
    elif part in wf_i:
        p = wf_i[part][:3, 3]
    else:
        p = wf_i["Torso"][:3, 3]
    return stage_rot @ p + stage_offset


def _window_weights(n: int, f0: int, f1: int, skirt: int) -> np.ndarray:
    """Smooth C2 plateau weight curve: 1.0 inside [f0, f1], cosine falloff over ``skirt`` frames outside."""
    w = np.zeros(n, dtype=float)
    f0 = max(0, min(n - 1, f0))
    f1 = max(f0, min(n - 1, f1))
    w[f0 : f1 + 1] = 1.0
    if skirt > 0:
        for d in range(1, skirt + 1):
            val = 0.5 * (1.0 + math.cos(math.pi * d / (skirt + 1)))
            if f0 - d >= 0:
                w[f0 - d] = max(w[f0 - d], val)
            if f1 + d < n:
                w[f1 + d] = max(w[f1 + d], val)
    return w


def _rot_between(v_from: np.ndarray, v_to: np.ndarray, gain: float = 1.0, max_deg: float = 18.0) -> np.ndarray:
    """Return bounded 3x3 rotation rotating direction ``v_from`` partway toward ``v_to``."""
    na = float(np.linalg.norm(v_from))
    nb = float(np.linalg.norm(v_to))
    if na < 1e-6 or nb < 1e-6:
        return np.eye(3, dtype=float)
    a = v_from / na
    b = v_to / nb
    dot = float(np.clip(np.dot(a, b), -1.0, 1.0))
    ang = math.degrees(math.acos(dot)) * float(gain)
    ang = min(float(max_deg), max(0.0, ang))
    if ang < 1e-4:
        return np.eye(3, dtype=float)
    axis = np.cross(a, b)
    ax_n = float(np.linalg.norm(axis))
    if ax_n < 1e-6:
        return np.eye(3, dtype=float)
    axis /= ax_n
    rad = math.radians(ang)
    c, s, t = math.cos(rad), math.sin(rad), 1.0 - math.cos(rad)
    x, y, z = axis
    return np.array([
        [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
        [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
        [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
    ], dtype=float)


def _smooth_1d(arr: np.ndarray, passes: int = 2) -> np.ndarray:
    out = arr.copy()
    if len(out) < 3:
        return out
    for _ in range(passes):
        nxt = out.copy()
        nxt[1:-1] = 0.25 * out[:-2] + 0.50 * out[1:-1] + 0.25 * out[2:]
        out = nxt
    return out


def _project_grounding_and_balance(
    clip_data: dict[str, Any],
    rig: dict[str, Any],
    *,
    ground_y: float = -3.0,
) -> dict[str, Any]:
    """Enforce grounded floor clearance and COM-over-feet A-frame balance on every frame."""
    wf = C.world_frames(clip_data, rig)
    torso_fr = (clip_data.get("joints") or {}).get("Torso", {}).get("frames")
    root_tr = clip_data.get("root")
    if not torso_fr or len(torso_fr) != len(wf):
        return {"min_sole_y": ground_y, "adjustments": 0}

    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    adj_count = 0
    for i, fr in enumerate(wf):
        ly = float((fr["Left Leg"] @ sole_loc)[1]) if "Left Leg" in fr else ground_y
        ry = float((fr["Right Leg"] @ sole_loc)[1]) if "Right Leg" in fr else ground_y
        low_y = min(ly, ry)
        if low_y < ground_y - 0.005:
            dy = ground_y - low_y
            torso_fr[i][5] = round(float(torso_fr[i][5]) + dy, 5)
            adj_count += 1
        elif root_tr and abs(float(root_tr[i][5])) > 0.001 and low_y > ground_y + 0.02:
            # Keep root strictly on ground plane so contact shifts never float the character
            root_tr[i][5] = 0.0
            adj_count += 1

    # Re-evaluate COM balance and gently pull Torso XZ back inside support envelope if off-balance
    wf2 = C.world_frames(clip_data, rig)
    min_sole = 999.0
    for i, fr in enumerate(wf2):
        ly = float((fr["Left Leg"] @ sole_loc)[1]) if "Left Leg" in fr else ground_y
        ry = float((fr["Right Leg"] @ sole_loc)[1]) if "Right Leg" in fr else ground_y
        min_sole = min(min_sole, ly, ry)
        bal = MC.frame_balance_margin(fr, rig, ground_y=ground_y)
        if not bal["airborne"] and float(bal["margin_st"]) < -0.20:
            # Compute planted foot center in character XZ and pull torso slightly toward it
            planted = []
            for leg in ("Left Leg", "Right Leg"):
                if leg in fr:
                    s = (fr[leg] @ sole_loc)[:3]
                    if s[1] <= ground_y + 0.35:
                        planted.append(s)
            if planted:
                foot_mid = np.mean(planted, axis=0)
                com_xz = np.array([bal["com_xz"][0], 0.0, bal["com_xz"][1]], dtype=float)
                pull_w = np.array([foot_mid[0] - com_xz[0], 0.0, foot_mid[2] - com_xz[2]], dtype=float)
                pull_n = float(np.linalg.norm(pull_w))
                if pull_n > 1e-4:
                    step = min(pull_n * 0.55, 0.35) * (pull_w / pull_n)
                    # Convert world pull to root-local XZ
                    if isinstance(root_tr, list) and i < len(root_tr):
                        R_r = C.quat_mat(root_tr[i][:4])
                        step_loc = R_r.T @ step
                    else:
                        step_loc = step
                    torso_fr[i][4] = round(float(torso_fr[i][4]) + float(step_loc[0]), 5)
                    torso_fr[i][6] = round(float(torso_fr[i][6]) + float(step_loc[2]), 5)
                    adj_count += 1

    return {"min_sole_y": round(float(min_sole), 4), "adjustments": adj_count}


def _refine_arm_towards(
    clip_data: dict[str, Any],
    rig: dict[str, Any],
    idx: int,
    arm_part: str,
    target_world: np.ndarray,
    stage_offset: np.ndarray,
    stage_rot: np.ndarray,
    weight: float,
    is_blade: bool = False,
) -> None:
    """Rotate arm (and translate/aim sword tip if armed) slightly toward ``target_world`` within R6 reach limits."""
    joints = clip_data.get("joints") or {}
    if arm_part not in joints or not joints[arm_part].get("frames"):
        return
    wf = C.world_frames(clip_data, rig)
    fr = wf[idx]
    if arm_part not in fr or "Torso" not in fr:
        return

    # Transform target into character-world space (before stage placement)
    tgt_char = stage_rot.T @ (target_world - stage_offset)
    root_tr = clip_data.get("root")
    if isinstance(root_tr, list) and idx < len(root_tr):
        R_r = C.quat_mat(root_tr[idx][:4])
        p_r = np.asarray(root_tr[idx][4:7], dtype=float)
    else:
        R_r = np.eye(3, dtype=float)
        p_r = np.zeros(3, dtype=float)

    # Shoulder pivot in character-world space
    sx = 1.5 if arm_part == "Right Arm" else -1.5
    shoulder = (fr["Torso"] @ np.array([sx, 0.5, 0.0, 1.0]))[:3]
    if is_blade and isinstance(clip_data.get("sword"), dict) and clip_data["sword"].get("tip"):
        cur_tip_loc = np.asarray(clip_data["sword"]["tip"][idx], dtype=float)
        cur_end = R_r @ cur_tip_loc + p_r
    else:
        cur_end = (fr[arm_part] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]

    dR_world = _rot_between(cur_end - shoulder, tgt_char - shoulder, gain=0.45 * weight, max_deg=12.0 * weight)
    # Apply dR in Torso/character-joint space
    R_torso = fr["Torso"][:3, :3]
    dR_local = R_torso.T @ dR_world @ R_torso

    cur_fr = joints[arm_part]["frames"][idx]
    R_cur = C.quat_mat(cur_fr[:4])
    R_new = dR_local @ R_cur
    q_new = C.mat_quat(R_new)

    # Small bounded reach slide along arm axis (<= 0.35 studs)
    cur_pos = np.asarray(cur_fr[4:7], dtype=float)
    reach_err = (tgt_char - cur_end)
    err_n = float(np.linalg.norm(reach_err))
    if err_n > 0.05:
        slide_w = reach_err / err_n * min(err_n * 0.25 * weight, 0.12 * weight)
        slide_loc = R_torso.T @ slide_w
        cand_pos = cur_pos + slide_loc
        if float(np.linalg.norm(cand_pos)) <= 0.45:
            cur_pos = cand_pos

    joints[arm_part]["frames"][idx] = [round(float(v), 6) for v in q_new] + [round(float(v), 5) for v in cur_pos]

    # Keep blade tip / grip tracks coherent if armed
    if is_blade and isinstance(clip_data.get("sword"), dict) and clip_data["sword"].get("tip"):
        sw = clip_data["sword"]
        tip_w = cur_end
        new_tip_w = shoulder + dR_world @ (tip_w - shoulder)
        # Pull tip slightly closer along vector if within blade reach
        rem = tgt_char - new_tip_w
        rem_n = float(np.linalg.norm(rem))
        if rem_n > 0.02:
            new_tip_w = new_tip_w + rem * min(0.35 * weight, 0.35)
        new_tip_loc = R_r.T @ (new_tip_w - p_r)
        sw["tip"][idx] = [round(float(v), 4) for v in new_tip_loc]
        if isinstance(sw.get("grip_path"), list) and len(sw["grip_path"]) > idx:
            wf_upd = C.world_frames(clip_data, rig)
            hand_w = (wf_upd[idx][arm_part] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
            sw["grip_path"][idx] = [round(float(v), 4) for v in (R_r.T @ (hand_w - p_r))]


def solve_coupled_pair(
    attacker_clip: str | dict[str, Any],
    victim_clip: str | dict[str, Any],
    contacts: list[dict[str, Any]],
    *,
    spacing: float = 3.2,
    victim_yaw_deg: float = 180.0,
    max_iters: int = 20,
    ground_y: float = -3.0,
    root: str = ROOT,
) -> dict[str, Any]:
    """Jointly optimize attacker + victim trajectories around contact windows while staying grounded & balanced."""
    if not contacts:
        raise ValueError("solve_coupled_pair requires at least one contact constraint")

    att_in = C.load_clip(attacker_clip) if isinstance(attacker_clip, str) else copy.deepcopy(attacker_clip)
    vic_in = C.load_clip(victim_clip) if isinstance(victim_clip, str) else copy.deepcopy(victim_clip)
    rig = C.load_rig("r6", root=root)

    fps = max(MC.clip_fps(att_in), MC.clip_fps(vic_in))
    dur_att = float((att_in.get("times") or [0.0])[-1])
    dur_vic = float((vic_in.get("times") or [0.0])[-1])
    dur = max(dur_att, dur_vic, 1.0 / max(fps, 1.0))
    n = max(3, int(round(dur * fps)) + 1)
    shared_times = [round(i / fps, 6) for i in range(n)]

    att = _resample_clip(att_in, shared_times, fps)
    vic = _resample_clip(vic_in, shared_times, fps)

    att_off = np.zeros(3, dtype=float)
    att_rot = np.eye(3, dtype=float)
    vic_off = np.array([0.0, 0.0, -float(spacing)], dtype=float)
    vic_rot = C.euler_mat((0.0, float(victim_yaw_deg), 0.0))

    # Normalize contact specs
    norm_contacts: list[dict[str, Any]] = []
    for ci, raw_c in enumerate(contacts):
        ctype = str(raw_c.get("type", "contact")).strip().lower()
        defaults = _CONTACT_DEFAULTS.get(ctype, _CONTACT_DEFAULTS["contact"])
        if "t_start" in raw_c and "t_end" in raw_c:
            ts, te = float(raw_c["t_start"]), float(raw_c["t_end"])
        else:
            tc = float(raw_c.get("t", dur * 0.45))
            half_w = float(raw_c.get("window_half_s", 0.06))
            ts, te = max(0.0, tc - half_w), min(dur, tc + half_w)
        f0 = int(np.argmin(np.abs(np.asarray(shared_times) - ts)))
        f1 = max(f0, int(np.argmin(np.abs(np.asarray(shared_times) - te))))
        wa = float(raw_c.get("weight_attacker", defaults["weight_attacker"]))
        wv = float(raw_c.get("weight_victim", defaults["weight_victim"]))
        w_sum = max(wa + wv, 1e-6)
        norm_contacts.append({
            "index": ci,
            "type": ctype,
            "t_start": round(shared_times[f0], 4),
            "t_end": round(shared_times[f1], 4),
            "f0": f0,
            "f1": f1,
            "attacker_part": str(raw_c.get("attacker_part", "BladeTip" if isinstance(att.get("sword"), dict) else "RightHand")),
            "victim_part": str(raw_c.get("victim_part", "Torso")),
            "target_dist": float(raw_c.get("target_dist", defaults["target_dist"])),
            "weight_attacker": wa / w_sum,
            "weight_victim": wv / w_sum,
            "release_impulse": float(raw_c.get("release_impulse", 1.2 if ctype == "throw" else 0.0)),
        })

    def _measure_contacts(a_clip: dict[str, Any], v_clip: dict[str, Any]) -> list[dict[str, float]]:
        wf_a = C.world_frames(a_clip, rig)
        wf_v = C.world_frames(v_clip, rig)
        out: list[dict[str, float]] = []
        for nc in norm_contacts:
            dists = []
            for fi in range(nc["f0"], nc["f1"] + 1):
                pa = _part_world_point(a_clip, wf_a[fi], fi, nc["attacker_part"], att_off, att_rot)
                pv = _part_world_point(v_clip, wf_v[fi], fi, nc["victim_part"], vic_off, vic_rot)
                dists.append(float(np.linalg.norm(pv - pa)))
            out.append({
                "min_dist": round(float(min(dists)), 4),
                "mean_dist": round(float(np.mean(dists)), 4),
                "max_dist": round(float(max(dists)), 4),
            })
        return out

    before_contacts = _measure_contacts(att, vic)
    att_bal_before = MC.clip_balance_report(att, rig)
    vic_bal_before = MC.clip_balance_report(vic, rig)

    skirt = max(3, int(round(0.14 * fps)))
    att_root_dxz = np.zeros((n, 2), dtype=float)
    vic_root_dxz = np.zeros((n, 2), dtype=float)

    # Iterative coupled trajectory solver
    for it in range(int(max_iters)):
        wf_a = C.world_frames(att, rig)
        wf_v = C.world_frames(vic, rig)
        max_err = 0.0

        step_att_xz = np.zeros((n, 2), dtype=float)
        step_vic_xz = np.zeros((n, 2), dtype=float)

        for nc in norm_contacts:
            w_curve = _window_weights(n, nc["f0"], nc["f1"], skirt)
            t_dist = nc["target_dist"]
            wa, wv = nc["weight_attacker"], nc["weight_victim"]
            a_part, v_part = nc["attacker_part"], nc["victim_part"]

            # Measure window-average XZ gap so root shift stays smooth across the contact hold
            xz_gaps = []
            for fi in range(nc["f0"], nc["f1"] + 1):
                pa = _part_world_point(att, wf_a[fi], fi, a_part, att_off, att_rot)
                pv = _part_world_point(vic, wf_v[fi], fi, v_part, vic_off, vic_rot)
                vec = pv - pa
                dist = float(np.linalg.norm(vec))
                err = max(0.0, dist - t_dist)
                if err > max_err:
                    max_err = err
                if dist > 1e-5 and err > 1e-4:
                    corr = vec * (err / dist)
                    xz_gaps.append(np.array([corr[0], corr[2]], dtype=float))

                # Fine limb refinement inside active contact window
                if err > 0.03:
                    mid_target = pa + vec * (1.0 - t_dist / max(dist, 1e-5))
                    if a_part in _ARM_FROM_PART:
                        _refine_arm_towards(
                            att, rig, fi, _ARM_FROM_PART[a_part],
                            pa + (mid_target - pa) * min(1.0, wa + 0.35),
                            att_off, att_rot, weight=min(1.0, wa + 0.3),
                            is_blade=(a_part == "BladeTip"),
                        )
                    if v_part in _ARM_FROM_PART:
                        _refine_arm_towards(
                            vic, rig, fi, _ARM_FROM_PART[v_part],
                            pv - (mid_target - pa) * min(1.0, wv + 0.35),
                            vic_off, vic_rot, weight=min(1.0, wv + 0.3),
                            is_blade=(v_part == "BladeTip"),
                        )

            if xz_gaps:
                mean_xz = np.mean(xz_gaps, axis=0)
                gain = 0.45
                step_att_xz += np.outer(w_curve, mean_xz * (wa * gain))
                step_vic_xz += np.outer(w_curve, -mean_xz * (wv * gain))

        # Smooth root XZ deltas temporally and apply in each actor's local root space
        step_att_xz[:, 0] = _smooth_1d(step_att_xz[:, 0], passes=2)
        step_att_xz[:, 1] = _smooth_1d(step_att_xz[:, 1], passes=2)
        step_vic_xz[:, 0] = _smooth_1d(step_vic_xz[:, 0], passes=2)
        step_vic_xz[:, 1] = _smooth_1d(step_vic_xz[:, 1], passes=2)

        for fi in range(n):
            da_w = np.array([step_att_xz[fi, 0], 0.0, step_att_xz[fi, 1]], dtype=float)
            dv_w = np.array([step_vic_xz[fi, 0], 0.0, step_vic_xz[fi, 1]], dtype=float)
            da_loc = att_rot.T @ da_w
            dv_loc = vic_rot.T @ dv_w
            att["root"][fi][4] = round(float(att["root"][fi][4]) + float(da_loc[0]), 5)
            att["root"][fi][6] = round(float(att["root"][fi][6]) + float(da_loc[2]), 5)
            vic["root"][fi][4] = round(float(vic["root"][fi][4]) + float(dv_loc[0]), 5)
            vic["root"][fi][6] = round(float(vic["root"][fi][6]) + float(dv_loc[2]), 5)

        att_root_dxz += step_att_xz
        vic_root_dxz += step_vic_xz

        if max_err < 0.05:
            break

    # Optional post-release throw trajectory on victim (smoothly grounded along -Z away from attacker)
    for nc in norm_contacts:
        if nc["type"] == "throw" and nc["release_impulse"] > 0.0 and nc["f1"] < n - 1:
            rem_frames = n - 1 - nc["f1"]
            for k in range(1, rem_frames + 1):
                u = MC.eval_ease("cubic_out", k / max(rem_frames, 1))
                push_w = np.array([0.0, 0.0, -nc["release_impulse"] * u], dtype=float)
                push_loc = vic_rot.T @ push_w
                fi = nc["f1"] + k
                vic["root"][fi][4] = round(float(vic["root"][fi][4]) + float(push_loc[0]), 5)
                vic["root"][fi][6] = round(float(vic["root"][fi][6]) + float(push_loc[2]), 5)

    # Project both actors onto grounding + COM-over-feet balance constraints
    att_ground = _project_grounding_and_balance(att, rig, ground_y=ground_y)
    vic_ground = _project_grounding_and_balance(vic, rig, ground_y=ground_y)

    after_contacts = _measure_contacts(att, vic)
    att_bal_after = MC.clip_balance_report(att, rig)
    vic_bal_after = MC.clip_balance_report(vic, rig)

    contact_results: list[dict[str, Any]] = []
    pair_events: list[dict[str, Any]] = []
    all_converged = True
    for nc, bef, aft in zip(norm_contacts, before_contacts, after_contacts):
        tol = nc["target_dist"] + 0.45
        met = aft["min_dist"] <= tol or (aft["mean_dist"] <= bef["mean_dist"] * 0.65 and aft["min_dist"] <= tol + 0.25)
        if not met:
            all_converged = False
        contact_results.append({
            "type": nc["type"],
            "window_s": [nc["t_start"], nc["t_end"]],
            "attacker_part": nc["attacker_part"],
            "victim_part": nc["victim_part"],
            "target_dist": nc["target_dist"],
            "before_min_dist": bef["min_dist"],
            "after_min_dist": aft["min_dist"],
            "before_mean_dist": bef["mean_dist"],
            "after_mean_dist": aft["mean_dist"],
            "improved_studs": round(bef["mean_dist"] - aft["mean_dist"], 4),
            "satisfied": met,
        })
        pair_events.extend([
            {"name": f"{nc['type']}_start", "t": nc["t_start"]},
            {"name": f"{nc['type']}_end", "t": nc["t_end"]},
        ])

    att_grounded = att_ground["min_sole_y"] >= ground_y - 0.08
    vic_grounded = vic_ground["min_sole_y"] >= ground_y - 0.08
    both_balanced = (
        (bool(att_bal_after.get("balanced")) or not bool(att_bal_before.get("balanced")))
        and (bool(vic_bal_after.get("balanced")) or not bool(vic_bal_before.get("balanced")))
    )
    passed = all_converged and att_grounded and vic_grounded and both_balanced

    att["source"] = {**(att.get("source") or {}), "coupled_pair": True, "role": "attacker"}
    vic["source"] = {**(vic.get("source") or {}), "coupled_pair": True, "role": "victim"}

    return {
        "schema": 1,
        "status": "pass" if passed else "fail",
        "pass": passed,
        "fps": round(fps, 3),
        "frames": n,
        "duration_s": round(shared_times[-1], 4),
        "spacing": float(spacing),
        "victim_yaw_deg": float(victim_yaw_deg),
        "contacts": contact_results,
        "pair_events": pair_events,
        "attacker_balance": {"before": att_bal_before, "after": att_bal_after},
        "victim_balance": {"before": vic_bal_before, "after": vic_bal_after},
        "grounding": {"attacker": att_ground, "victim": vic_ground},
        "attacker": att,
        "victim": vic,
        "summary": (
            f"coupled_pair: {'PASS' if passed else 'FAIL'} "
            f"({len(contact_results)} contact(s), mean dist {before_contacts[0]['mean_dist']:.2f}->{after_contacts[0]['mean_dist']:.2f}st)"
        ),
    }


def _parse_inline_contact(spec: str) -> dict[str, Any]:
    """Parse ``type:t_start:t_end:attacker_part:victim_part[:target_dist]``."""
    parts = [p.strip() for p in spec.split(":")]
    if len(parts) < 5:
        raise ValueError("Inline --contact format: type:t_start:t_end:attacker_part:victim_part[:target_dist]")
    out: dict[str, Any] = {
        "type": parts[0],
        "t_start": float(parts[1]),
        "t_end": float(parts[2]),
        "attacker_part": parts[3],
        "victim_part": parts[4],
    }
    if len(parts) >= 6 and parts[5]:
        out["target_dist"] = float(parts[5])
    return out


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0

    def _opt(flag: str, default: str | None = None) -> str | None:
        if flag in args:
            i = args.index(flag)
            if i + 1 < len(args):
                return args[i + 1]
        return default

    try:
        att_p, vic_p = args[0], args[1]
        contacts_p = _opt("--contacts")
        contacts: list[dict[str, Any]] = []
        if contacts_p:
            with open(contacts_p, encoding="utf-8") as fh:
                raw = json.load(fh)
            contacts = raw if isinstance(raw, list) else raw.get("contacts", [])
        i = 0
        while i < len(args):
            if args[i] == "--contact" and i + 1 < len(args):
                contacts.append(_parse_inline_contact(args[i + 1]))
                i += 2
            else:
                i += 1
        if not contacts:
            raise ValueError("Provide --contacts <file.json> or --contact type:t0:t1:att_part:vic_part")

        spacing = float(_opt("--spacing", "3.2") or "3.2")
        vyaw = float(_opt("--victim-yaw", "180.0") or "180.0")
        out_dir = _opt("--out-dir")

        res = solve_coupled_pair(att_p, vic_p, contacts, spacing=spacing, victim_yaw_deg=vyaw, root=ROOT)

        saved: dict[str, str] = {}
        if out_dir:
            abs_d = out_dir if os.path.isabs(out_dir) else os.path.join(ROOT, out_dir)
            os.makedirs(abs_d, exist_ok=True)
            att_out = os.path.join(abs_d, f"{res['attacker'].get('name', 'Attacker')}_coupled.clip.json")
            vic_out = os.path.join(abs_d, f"{res['victim'].get('name', 'Victim')}_coupled.clip.json")
            man_out = os.path.join(abs_d, "coupled_pair.manifest.json")
            with open(att_out, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(res["attacker"], fh, indent=1)
            with open(vic_out, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(res["victim"], fh, indent=1)
            manifest = {k: v for k, v in res.items() if k not in ("attacker", "victim")}
            manifest["attacker_clip"] = att_out
            manifest["victim_clip"] = vic_out
            with open(man_out, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(manifest, fh, indent=2)
            saved = {"attacker": att_out, "victim": vic_out, "manifest": man_out}

        verdict = {k: v for k, v in res.items() if k not in ("attacker", "victim")}
        if saved:
            verdict["saved"] = saved
        print(json.dumps(verdict))
        return 0 if res["pass"] else 1
    except Exception as exc:
        print(json.dumps({"schema": 1, "status": "fail", "pass": False, "error": str(exc), "summary": f"coupled_pair failed: {exc}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
