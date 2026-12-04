"""combat_polish.py — Snappy anime/action spacing, hitstop, overlap drag, and smear-arc pass.

Transforms linear or evenly-spaced combat clips into punchy action timing:
    anticipation hold -> 2..4f explosive snap -> 2..4f impact hold (hitstop)
    -> weighted overshoot + overlapping drag (head +3f, free arm +2f)
while preserving foot ground contact and emitting engine-neutral ``smear_arcs`` and
synchronized combat markers (``Swing``, ``ActiveStart``, ``Hit``, ``HitstopStart``,
``HitstopEnd``, ``ActiveEnd``, ``Smear``).

CLI:
    python kit/anim/combat_polish.py <in.clip.json> --out <out.clip.json> [--weight medium|light|heavy]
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

WEIGHT_PRESETS = {
    "light": {"antic_hold_f": 2, "snap_f": 2, "hitstop_f": 2, "overshoot": 0.08, "drag": {"Head": 2, "Left Arm": 1}},
    "medium": {"antic_hold_f": 3, "snap_f": 3, "hitstop_f": 3, "overshoot": 0.12, "drag": {"Head": 3, "Left Arm": 2}},
    "heavy": {"antic_hold_f": 4, "snap_f": 4, "hitstop_f": 4, "overshoot": 0.16, "drag": {"Head": 3, "Left Arm": 2}},
}


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else np.zeros_like(v)


def _sample_frame_list(frames: list[list[float]], u_idx: float) -> list[float]:
    n = len(frames)
    u_idx = max(0.0, min(float(n - 1), float(u_idx)))
    i = int(math.floor(u_idx))
    j = min(n - 1, i + 1)
    w = u_idx - i
    if i == j or w <= 1e-9:
        return [float(x) for x in frames[i]]
    q = C.slerp(frames[i][:4], frames[j][:4], w)
    p = [float(frames[i][k]) * (1.0 - w) + float(frames[j][k]) * w for k in range(4, len(frames[i]))]
    return [round(float(v), 6) for v in q] + [round(float(v), 5) for v in p]


def _sample_vec3_list(vecs: list[list[float]], u_idx: float) -> list[float]:
    n = len(vecs)
    u_idx = max(0.0, min(float(n - 1), float(u_idx)))
    i = int(math.floor(u_idx))
    j = min(n - 1, i + 1)
    w = u_idx - i
    v = np.asarray(vecs[i], dtype=float) * (1.0 - w) + np.asarray(vecs[j], dtype=float) * w
    return [round(float(x), 4) for x in v]


def _find_hit_index(clip: dict[str, Any], rig: dict[str, Any]) -> int:
    times = np.asarray(clip["times"], dtype=float)
    hit_t = next(
        (float(ev["t"]) for ev in (clip.get("events") or []) if str(ev.get("name", "")).lower() in C.HIT_NAMES),
        None,
    )
    if hit_t is not None:
        return int(np.argmin(np.abs(times - hit_t)))
    m = C.metrics(clip, rig)
    f = m.get("fastest")
    if f and f in m.get("effectors", {}):
        return int(m["effectors"][f].get("peak_frame", len(times) // 2))
    return max(1, len(times) // 2)


def _two_hand_locked(clip: dict[str, Any], rig: dict[str, Any]) -> bool:
    """Detect if both hands stay rigidly spaced on the hilt (so off-hand must not drift off grip)."""
    if rig.get("rig", "R6").upper() != "R6":
        return False
    has_sword = isinstance(clip.get("sword"), dict)
    has_flag = bool(clip.get("two_hand"))
    if not (has_sword or has_flag):
        return False
    joints = clip.get("joints") or {}
    if "Right Arm" not in joints or "Left Arm" not in joints:
        return False
    frames = C.world_frames(clip, rig)
    dists = []
    for fr in frames:
        if "Right Arm" not in fr or "Left Arm" not in fr:
            continue
        hr = (fr["Right Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
        hl = (fr["Left Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
        dists.append(float(np.linalg.norm(hr - hl)))
    if not dists:
        return False
    med = float(np.median(dists))
    p10 = float(np.percentile(dists, 10))
    p90 = float(np.percentile(dists, 90))
    spread = p90 - p10
    if has_flag:
        return med < 1.10 and p90 < 1.15 and spread < 0.42
    return spread < 0.25 and med < 1.10


def _preserve_foot_pins(
    src_clip: dict[str, Any],
    out_clip: dict[str, Any],
    rig: dict[str, Any],
    src_sample_indices: list[float],
) -> None:
    """Re-anchor planted leg joints so retiming/hitstop never introduces foot slide or floor dip."""
    feet = C.feet_of(rig)
    if not feet:
        return
    src_frames = C.world_frames(src_clip, rig)
    ground = C.rest_ground(rig, feet)
    if ground is None:
        return
    out_frames = C.world_frames(out_clip, rig)
    for leg in feet:
        if leg not in (out_clip.get("joints") or {}):
            continue
        parent_name = rig["joints"][leg]["parent"]
        sole_local = np.array([0.0, -rig["sizes"][leg][1] / 2.0, 0.0, 1.0], dtype=float)
        fr_list = out_clip["joints"][leg]["frames"]
        anchor_sole = None
        for i in range(len(fr_list)):
            si = min(len(src_frames) - 1, max(0, int(round(src_sample_indices[i]))))
            src_sole = (src_frames[si][leg] @ sole_local)[:3]
            out_sole = (out_frames[i][leg] @ sole_local)[:3]
            if src_sole[1] <= ground + C.CONTACT:
                if anchor_sole is None:
                    anchor_sole = src_sole.copy()
                # Keep foot pinned to continuous planted anchor (and >= ground)
                target_sole = np.array([anchor_sole[0], max(ground, src_sole[1]), anchor_sole[2]], dtype=float)
                delta_w = target_sole - out_sole
                par_R = out_frames[i][parent_name][:3, :3]
                delta_loc = par_R.T @ delta_w
                fr_list[i][4] = round(float(fr_list[i][4]) + float(delta_loc[0]), 5)
                fr_list[i][5] = round(float(fr_list[i][5]) + float(delta_loc[1]), 5)
                fr_list[i][6] = round(float(fr_list[i][6]) + float(delta_loc[2]), 5)
            else:
                anchor_sole = None
                if out_sole[1] < ground - 0.02:
                    par_R = out_frames[i][parent_name][:3, :3]
                    delta_loc = par_R.T @ np.array([0.0, ground - out_sole[1], 0.0], dtype=float)
                    fr_list[i][4] = round(float(fr_list[i][4]) + float(delta_loc[0]), 5)
                    fr_list[i][5] = round(float(fr_list[i][5]) + float(delta_loc[1]), 5)
                    fr_list[i][6] = round(float(fr_list[i][6]) + float(delta_loc[2]), 5)


def build_smear_arcs(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    threshold_ratio: float = 0.45,
    root: str = ROOT,
) -> list[dict[str, Any]]:
    """Emit engine-neutral smear-arc descriptors along the peak strike window."""
    rig = rig or C.load_rig(clip.get("rig", "R6"), root=root or ROOT)
    times = np.asarray(clip["times"], dtype=float)
    n = len(times)
    if n < 3:
        return []
    dt = np.maximum(np.diff(times), 1e-6)
    sw = clip.get("sword")
    if isinstance(sw, dict) and sw.get("tip") and sw.get("grip_path") and len(sw["tip"]) == n:
        outer = np.asarray(sw["tip"], dtype=float)
        inner = np.asarray(sw["grip_path"], dtype=float)
    else:
        frames = C.world_frames(clip, rig)
        arm = "Right Arm" if "Right Arm" in frames[0] else ("RightHand" if "RightHand" in frames[0] else None)
        if arm is None:
            return []
        if rig["rig"] == "R6":
            outer = np.asarray([(f[arm] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3] for f in frames], dtype=float)
            inner = np.asarray([(f[arm] @ np.array([0.0, 0.5, 0.0, 1.0]))[:3] for f in frames], dtype=float)
        else:
            outer = np.asarray([f[arm][:3, 3] for f in frames], dtype=float)
            upper = "RightUpperArm" if "RightUpperArm" in frames[0] else arm
            inner = np.asarray([f[upper][:3, 3] for f in frames], dtype=float)

    sp = np.linalg.norm(np.diff(outer, axis=0), axis=1) / dt
    peak_sp = float(sp.max())
    if peak_sp < 2.0:
        return []
    thr = peak_sp * float(threshold_ratio)

    arcs: list[dict[str, Any]] = []
    i = 0
    while i < len(sp):
        if sp[i] >= thr:
            a = i
            while i + 1 < len(sp) and sp[i + 1] >= thr:
                i += 1
            b = min(n - 1, i + 1)
            if b - a >= 1:
                seg_v = outer[a : b + 1] - inner[a : b + 1]
                if len(seg_v) >= 3:
                    _, _, vt = np.linalg.svd(seg_v, full_matrices=False)
                    nrm = _unit(vt[-1])
                else:
                    nrm = _unit(np.cross(seg_v[-1], seg_v[0])) if len(seg_v) >= 2 else np.array([0.0, 1.0, 0.0])
                span = b - a + 1
                opacity = [round(math.sin(math.pi * (k + 0.5) / span), 3) for k in range(span)]
                arcs.append(
                    {
                        "start_f": int(a),
                        "end_f": int(b),
                        "t_start": round(float(times[a]), 4),
                        "t_end": round(float(times[b]), 4),
                        "peak_speed_studs_s": round(float(sp[a : max(a + 1, b)].max()), 2),
                        "plane_normal": [round(float(x), 4) for x in nrm],
                        "outer_arc": [[round(float(x), 4) for x in p] for p in outer[a : b + 1]],
                        "inner_arc": [[round(float(x), 4) for x in p] for p in inner[a : b + 1]],
                        "opacity_curve": opacity,
                    }
                )
        i += 1
    return arcs


def stamp_combat_markers(
    clip: dict[str, Any],
    hit_t: float,
    hitstop_start_t: float,
    hitstop_end_t: float,
    smear_arcs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Stamp synchronized combat events while preserving non-auto author events."""
    times = np.asarray(clip["times"], dtype=float)
    n = len(times)
    fps = C.clip_fps(clip)
    orig_by = next(
        (
            str(ev.get("by")).strip()
            for ev in (clip.get("events") or [])
            if str(ev.get("name", "")).lower() in C.HIT_NAMES and ev.get("by")
        ),
        None,
    )
    existing = [
        ev for ev in (clip.get("events") or [])
        if ev.get("name") not in ("Swing", "ActiveStart", "Hit", "HitstopStart", "HitstopEnd", "ActiveEnd", "Smear", "SmearOn", "SmearOff", "VFXImpact")
    ]

    sw = clip.get("sword")
    has_sword = isinstance(sw, dict) and bool(sw.get("tip")) and len(sw["tip"]) == n
    if has_sword:
        pts = np.asarray(sw["tip"], dtype=float)
    else:
        pts = None
    swing_t = max(0.0, hit_t - 4.0 / fps)
    active_end_t = min(float(times[-1]), hitstop_end_t + 2.0 / fps)
    if pts is not None and n > 2:
        dt = np.maximum(np.diff(times), 1e-6)
        sp = np.linalg.norm(np.diff(pts, axis=0), axis=1) / dt
        hi = min(len(sp) - 1, int(np.argmin(np.abs(times - hit_t))))
        lo = max(0, hi - int(round(0.35 * fps)))
        pk = lo + int(np.argmax(sp[lo : hi + 1]))
        p_loc = sp[pk]
        j = pk
        while j > 0 and sp[j - 1] > 0.4 * p_loc:
            j -= 1
        swing_t = float(times[j])

    src_meta = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    striker_src = str(src_meta.get("striker") or "").strip()
    handedness = str(src_meta.get("handedness") or "").lower()
    default_arm = "Left Arm" if handedness == "left" else "Right Arm"
    fastest_eff = None
    if not has_sword and not orig_by and not striker_src:
        try:
            rig_obj = C.load_rig(clip.get("rig", "R6"), root=ROOT)
            fastest_eff = C.metrics(clip, rig_obj).get("fastest")
        except Exception:
            fastest_eff = None
    striker_limb = (
        orig_by
        if orig_by in ("Right Arm", "Left Arm", "Right Leg", "Left Leg")
        else (striker_src or fastest_eff or default_arm)
    )
    hit_by = "Blade" if has_sword else (orig_by or striker_limb)

    hit_ev: dict[str, Any] = {"name": "Hit", "t": round(hit_t, 4), "by": hit_by}
    events = existing + [
        {"name": "Swing", "t": round(swing_t, 4)},
        {"name": "ActiveStart", "t": round(max(0.0, hit_t - 1.0 / fps), 4)},
        hit_ev,
        {"name": "HitstopStart", "t": round(hitstop_start_t, 4)},
        {"name": "HitstopEnd", "t": round(hitstop_end_t, 4)},
        {"name": "ActiveEnd", "t": round(active_end_t, 4)},
    ]
    if smear_arcs:
        best_arc = max(smear_arcs, key=lambda a: a["peak_speed_studs_s"])
        dur = max(1.0 / fps, best_arc["t_end"] - best_arc["t_start"])
        smear_val = default_arm if has_sword else striker_limb
        events.append({"name": "Smear", "t": best_arc["t_start"], "value": f"{smear_val};{dur:g}"})
        events.append({"name": "SmearOn", "t": round(float(best_arc["t_start"]), 4), "value": smear_val})
        events.append({"name": "SmearOff", "t": round(float(best_arc["t_end"]), 4), "value": smear_val})
    events.append({"name": "VFXImpact", "t": round(hit_t, 4)})
    events.sort(key=lambda e: float(e["t"]))
    return events


def _clamp_r6_arm_sockets_cp(out_clip: dict[str, Any], rig: dict[str, Any], max_detach: float = 0.28) -> None:
    if rig.get("rig", "R6").upper() != "R6":
        return
    joints = out_clip.get("joints") or {}
    n = len(out_clip.get("times") or [])
    if n < 1 or "Torso" not in joints:
        return
    two_hand = _two_hand_locked(out_clip, rig)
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


def _quat_step_deg(q0: list[float], q1: list[float]) -> float:
    dot = abs(sum(float(a) * float(b) for a, b in zip(q0[:4], q1[:4])))
    dot = max(-1.0, min(1.0, dot))
    return math.degrees(2.0 * math.acos(dot))


def _soften_joint_pops(clip_data: dict[str, Any], max_deg: float = 86.0) -> int:
    """Locally relax isolated >max_deg/frame joint rotation pops via SLERP without dulling <=max_deg whips."""
    fixes = 0
    for jdata in (clip_data.get("joints") or {}).values():
        frames = jdata.get("frames") if isinstance(jdata, dict) else None
        if not isinstance(frames, list) or len(frames) < 3:
            continue
        n = len(frames)
        for _ in range(10):
            changed = False
            for i in range(n - 1):
                ang = _quat_step_deg(frames[i], frames[i + 1])
                if ang <= max_deg:
                    continue
                changed = True
                fixes += 1
                excess_ratio = (ang - (max_deg - 3.0)) / max(ang, 1e-6)
                alpha = min(0.70, max(0.20, excess_ratio * 0.80))
                if i > 0:
                    q_new = C.slerp(frames[i][:4], frames[i + 1][:4], alpha)
                    p_new = [
                        round(
                            (1.0 - alpha * 0.5) * float(frames[i][4 + k]) + (alpha * 0.5) * float(frames[i + 1][4 + k]),
                            6,
                        )
                        for k in range(3)
                    ]
                    frames[i] = [round(float(v), 6) for v in q_new] + p_new
                else:
                    q_new = C.slerp(frames[i + 1][:4], frames[i][:4], alpha)
                    frames[i + 1] = [round(float(v), 6) for v in q_new] + list(frames[i + 1][4:7])
            if not changed:
                break
    return fixes


def retime_combat(
    clip: dict[str, Any],
    config: dict[str, Any] | None = None,
    rig: dict[str, Any] | None = None,
    root: str = ROOT,
) -> dict[str, Any]:
    """Apply anime/action spacing curves (antic hold -> snap -> hitstop -> overshoot + drag)."""
    cfg = copy.deepcopy(WEIGHT_PRESETS.get(str((config or {}).get("weight", "medium")), WEIGHT_PRESETS["medium"]))
    if config:
        for k in ("antic_hold_f", "snap_f", "hitstop_f", "overshoot", "drag"):
            if k in config:
                cfg[k] = config[k]

    rig_dict = rig or C.load_rig(clip.get("rig", "R6"), root=root or ROOT)
    n_src = len(clip["times"])
    if n_src < 6:
        return copy.deepcopy(clip)
    src_meta = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    if bool(src_meta.get("full3d_tumble")):
        return copy.deepcopy(clip)
    t_frames_chk = (clip.get("joints") or {}).get("Torso", {}).get("frames") or []
    if t_frames_chk:
        t_mats = [C.quat_mat(fr[:4]) for fr in t_frames_chk]
        min_up_y = min(float(m[1, 1]) for m in t_mats)
        pitches = np.unwrap([math.atan2(float(m[2, 1]), float(m[1, 1])) for m in t_mats])
        pitch_span_deg = math.degrees(float(pitches.max() - pitches.min())) if len(pitches) >= 2 else 0.0
        if min_up_y < -0.30 or (pitch_span_deg >= 150.0 and min_up_y < 0.10):
            return copy.deepcopy(clip)

    fps = float(C.clip_fps(clip))
    hit_i = _find_hit_index(clip, rig_dict)
    hitstop_mode = str((config or {}).get("hitstop_mode", "baked")).lower()
    snap_f = max(2, min(4, int(cfg["snap_f"])))
    hitstop_f = max(2, min(4, int(cfg["hitstop_f"])))
    hitstop_frames_engine = max(4, hitstop_f + 2)
    antic_hold_f = max(1, int(cfg["antic_hold_f"]))

    # Find anticipation apex before the strike peak (so the snap compresses the whole cut)
    sw = clip.get("sword")
    if isinstance(sw, dict) and sw.get("tip") and len(sw["tip"]) == n_src:
        tip_pts = np.asarray(sw["tip"], dtype=float)
        sp = np.linalg.norm(np.diff(tip_pts, axis=0), axis=1)
        pk_i = int(np.argmax(sp[: max(1, hit_i + 1)]))
        a_start = pk_i
        while a_start > 1 and sp[a_start - 1] > 0.30 * float(sp[pk_i]):
            a_start -= 1
        antic_i = max(1, min(hit_i - 2, a_start))
    else:
        # Unarmed / kick: walk backward on fastest effector velocity so full windup isn't crushed
        frames_src = C.world_frames(clip, rig_dict)
        strikers = [e for e in C.effectors_of(rig_dict) if e in frames_src[0]]
        best_sp = None
        best_top = 0.0
        for e in strikers:
            pts = np.array([fr[e][:3, 3] for fr in frames_src], dtype=float)
            sp_e = np.linalg.norm(np.diff(pts, axis=0), axis=1)
            top = float(sp_e[: max(1, hit_i + 1)].max()) if len(sp_e) else 0.0
            if top > best_top:
                best_top = top
                best_sp = sp_e
        if best_sp is not None and best_top > 1e-4:
            pk_i = int(np.argmax(best_sp[: max(1, hit_i + 1)]))
            a_start = pk_i
            while a_start > 1 and best_sp[a_start - 1] > 0.35 * float(best_sp[pk_i]):
                a_start -= 1
            antic_i = max(1, min(hit_i - 2, a_start))
        else:
            antic_i = max(1, min(hit_i - 2, int(round(hit_i * 0.65))))
    # Never pull antic_i further back than ~0.20s before hit_i so large arcs don't crush into 1-frame pops
    antic_i = max(antic_i, max(1, hit_i - max(8, int(round(0.20 * fps)))))

    if bool(src_meta.get("native_timed")) and hitstop_mode == "baked":
        # Native Battlegrounds R6 clips already carry calibrated anticipation/whip/hitstop spacing;
        # avoid re-crushing 3..4f whips into 1-frame pops while still running foot pins, socket clamps,
        # sword recomputation, smear arcs, and canonical combat markers.
        src_indices = [float(i) for i in range(n_src)]
        hitstop_start_out = max(1, min(n_src - 2, int(hit_i)))
        hitstop_end_out = min(n_src - 1, hitstop_start_out + hitstop_f)
        out_times = [round(float(t), 6) for t in clip["times"]]
        drag_map = {}
    else:
        # Build monotonic source-index timeline at output frames:
        # 1) Lead-in to antic_i
        # 2) Anticipation hold (antic_hold_f frames barely creeping through coil)
        # 3) Explosive snap (snap_f frames racing from antic_i..hit_i with graduated acceleration)
        # 4) Hitstop freeze (hitstop_f frames holding hit_i)
        # 5) Smooth ease-out into weighted overshoot + recovery settle over remaining frames
        src_indices = []
        # Segment 1: 0 .. antic_i
        for k in range(antic_i):
            src_indices.append(float(k))
        # Segment 2: antic hold
        for k in range(antic_hold_f):
            u = k / float(max(1, antic_hold_f))
            src_indices.append(float(antic_i) + 0.35 * u)
        # Segment 3: explosive snap (1.45 power keeps snap crisp without >3x step pops)
        snap_start = float(antic_i) + 0.35
        span_f = float(hit_i) - snap_start
        snap_eff = max(snap_f, min(6, int(round(span_f * 0.55)))) if span_f > 7.5 else (max(snap_f, 4) if span_f > 6.5 else snap_f)
        for k in range(1, snap_eff + 1):
            u = k / float(snap_eff)
            eased = u ** 1.45
            src_indices.append(snap_start + (float(hit_i) - snap_start) * eased)
        hitstop_start_out = len(src_indices) - 1
        # Segment 4: hitstop hold ('baked' duplicates hit pose frames; 'engine' emits Luau hitstop markers on 1 crisp impact pose)
        hold_repeat = 0 if hitstop_mode == "engine" else hitstop_f
        for _ in range(hold_repeat):
            src_indices.append(float(hit_i))
        hitstop_end_out = len(src_indices) - 1
        # Segment 5: recovery / follow-through from hit_i .. n_src - 1 with progressive ease-out from freeze
        rem = max(3, n_src - 1 - hit_i)
        overshoot = float(cfg["overshoot"])
        pivot_u = 0.35
        pivot_v = min(0.85, 0.35 + overshoot)
        for k in range(1, rem + 1):
            u = k / float(rem)
            if u <= pivot_u:
                s = u / pivot_u
                # Smoothstep ease-out out of hitstop freeze (s^2 * (3 - 2s) would slow at end; s^1.6 ramps cleanly)
                v = pivot_v * (s ** 1.55)
            else:
                s = (u - pivot_u) / (1.0 - pivot_u)
                v = pivot_v + (1.0 - pivot_v) * (s ** 0.90)
            src_indices.append(min(float(n_src - 1), float(hit_i) + (n_src - 1 - hit_i) * v))
        out_times = [round(i / fps, 6) for i in range(len(src_indices))]
        drag_map = dict(cfg.get("drag") or {})

    n_out = len(src_indices)
    if _two_hand_locked(clip, rig_dict):
        # Never drag off-hand separately when both hands hold the hilt
        drag_map.pop("Left Arm", None)

    out_joints: dict[str, dict[str, Any]] = {}
    for jname, jdata in (clip.get("joints") or {}).items():
        src_fr = jdata.get("frames") or []
        if not src_fr:
            continue
        lag = float(drag_map.get(jname, 0.0))
        new_fr = []
        for i in range(n_out):
            u_idx = src_indices[i]
            if lag > 0.0:
                u_idx = max(0.0, src_indices[max(0, i - int(round(lag)))])
            new_fr.append(_sample_frame_list(src_fr, u_idx))
        out_joints[jname] = {"frames": new_fr}

    out_clip = copy.deepcopy(clip)
    out_clip["fps"] = fps
    out_clip["times"] = out_times
    out_clip["duration"] = out_times[-1]
    out_clip["joints"] = out_joints

    if isinstance(clip.get("beats"), dict) and n_src > 1:
        src_t_arr = np.asarray(clip["times"], dtype=float)
        u_arr = np.asarray(src_indices, dtype=float)

        def _remap_t(t_val: float) -> float:
            u_target = float(np.interp(float(t_val), src_t_arr, np.arange(n_src, dtype=float)))
            k = int(np.argmin(np.abs(u_arr - u_target)))
            return float(out_times[k])

        remapped_beats = {}
        for b_name, span in clip["beats"].items():
            if isinstance(span, (list, tuple)) and len(span) == 2:
                try:
                    ra = round(_remap_t(float(span[0])), 6)
                    rb = round(_remap_t(float(span[1])), 6)
                    remapped_beats[b_name] = [ra, max(ra, rb)]
                except (TypeError, ValueError):
                    remapped_beats[b_name] = span
            else:
                remapped_beats[b_name] = span
        out_clip["beats"] = remapped_beats

    if isinstance(clip.get("root"), list) and len(clip["root"]) == n_src:
        out_clip["root"] = [
            _sample_frame_list(clip["root"], u) for u in src_indices
        ]

    if isinstance(clip.get("sword"), dict):
        sw = copy.deepcopy(clip["sword"])
        for track in ("tip", "grip_path", "edge"):
            if isinstance(sw.get(track), list) and len(sw[track]) == n_src:
                sw[track] = [_sample_vec3_list(sw[track], u) for u in src_indices]
        if isinstance(sw.get("grip_rot"), list) and len(sw["grip_rot"]) == n_src:
            sw["grip_rot"] = [
                [round(float(x), 6) for x in C.slerp(sw["grip_rot"][int(u)], sw["grip_rot"][min(n_src - 1, int(u) + 1)], u - int(u))]
                for u in src_indices
            ]
        out_clip["sword"] = sw

    _preserve_foot_pins(clip, out_clip, rig_dict, src_indices)
    _clamp_r6_arm_sockets_cp(out_clip, rig_dict, max_detach=0.28)
    _soften_joint_pops(out_clip, max_deg=86.0)
    if rig_dict.get("rig", "R6").upper() == "R6":
        import smpl_retarget as SR  # noqa: PLC0415
        SR.clamp_r6_leg_sockets(out_clip, rig_dict, max_detach=0.44)
        if isinstance(out_clip.get("sword"), dict):
            import stylize_r6 as ST  # noqa: PLC0415
            ST._recompute_weapon_track(clip, out_clip, rig_dict)
    smear_arcs = build_smear_arcs(out_clip, rig_dict)
    out_clip["smear_arcs"] = smear_arcs
    hit_t = out_times[hitstop_start_out]
    hs_end_t = round(hit_t + (hitstop_frames_engine / fps), 4) if hitstop_mode == "engine" else out_times[hitstop_end_out]
    out_clip["events"] = stamp_combat_markers(
        out_clip,
        hit_t,
        out_times[hitstop_start_out],
        hs_end_t,
        smear_arcs,
    )
    out_clip["combat_polish"] = {
        "weight": str((config or {}).get("weight", "medium")),
        "hitstop_mode": hitstop_mode,
        "antic_hold_f": antic_hold_f,
        "snap_f": snap_f,
        "hitstop_f": hitstop_frames_engine if hitstop_mode == "engine" else hitstop_f,
        "hitstop_window": [out_times[hitstop_start_out], hs_end_t],
    }
    out_clip["combat_meta"] = {
        "hitstop_mode": hitstop_mode,
        "hitstop_frames": hitstop_frames_engine if hitstop_mode == "engine" else hitstop_f,
        "hit_t": round(float(hit_t), 4),
        "smear_arc_count": len(smear_arcs),
    }
    return out_clip


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--out" not in args:
        print(__doc__)
        return 2
    in_path = args[0]
    out_path = args[args.index("--out") + 1]
    weight = args[args.index("--weight") + 1] if "--weight" in args else "medium"
    clip = C.load_clip(in_path)
    polished = retime_combat(clip, {"weight": weight}, root=ROOT)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(polished, fh, indent=1)
    print(json.dumps({
        "schema": 1,
        "status": "pass",
        "out": out_path,
        "frames": len(polished["times"]),
        "smear_arcs": len(polished.get("smear_arcs") or []),
        "events": [e["name"] for e in polished.get("events") or []],
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
