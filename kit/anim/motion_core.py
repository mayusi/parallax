"""motion_core.py — Single shared motion-math core for Parallax R6/R15 animation tools.

Consolidates duplicated spline/easing math, FPS-agnostic hit-peak alignment (eliminating
hardcoded 60 fps assumptions), support-polygon COM balance analysis, and error-bounded
keyframe reduction into one canonical module.
"""
from __future__ import annotations

import copy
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

R6_PART_MASS: dict[str, float] = {
    "Torso": 4.0,
    "Head": 1.0,
    "Right Arm": 1.2,
    "Left Arm": 1.2,
    "Right Leg": 1.6,
    "Left Leg": 1.6,
}


def clip_fps(clip: dict[str, Any], default: float = 60.0) -> float:
    """Return the clip's true FPS from clip['fps'] or clip['times'], never assuming 60."""
    raw = clip.get("fps")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and float(raw) > 0:
        return float(raw)
    times = clip.get("times") or []
    if len(times) >= 2:
        dt = float(times[1]) - float(times[0])
        if dt > 1e-6:
            return round(1.0 / dt, 3)
    return float(default)


def eval_ease(name: str, u: float) -> float:
    """Unified easing curve evaluator shared across builders."""
    t = max(0.0, min(1.0, float(u)))
    e = str(name or "cubic_inout").strip().lower()
    if e == "linear":
        return t
    if e == "quad_in":
        return t * t
    if e == "quad_out":
        return 1.0 - (1.0 - t) * (1.0 - t)
    if e == "cubic_in":
        return t * t * t
    if e == "cubic_out":
        return 1.0 - (1.0 - t) ** 3
    if e in ("bezier", "smoothstep"):
        return t * t * (3.0 - 2.0 * t)
    # cubic_inout default
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def align_hit_to_peak(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    *,
    max_window_s: float = 0.20,
    max_lag_frames: int = 2,
    root: str = ROOT,
) -> dict[str, Any]:
    """FPS-agnostic Hit event alignment: snaps each Hit 0..max_lag_frames after its local striker speed peak."""
    out = copy.deepcopy(clip)
    events = out.get("events") or []
    if not events:
        return out
    fps = clip_fps(out)
    rig_obj = rig or C.load_rig(out.get("rig", "R6"), root=root)
    times = np.asarray(out.get("times") or [], dtype=float)
    n = len(times)
    if n < 3:
        return out

    # Striker track: sword tip if present, else Right Arm hand
    sw = out.get("sword") if isinstance(out.get("sword"), dict) else None
    if sw and isinstance(sw.get("tip"), list) and len(sw["tip"]) == n:
        pts = np.asarray(sw["tip"], dtype=float)
    else:
        wf = C.world_frames(out, rig_obj)
        hand_loc = np.array([0.0, -1.0, 0.0, 1.0])
        pts = np.array([(f["Right Arm"] @ hand_loc)[:3] for f in wf], dtype=float)

    spd = np.r_[0.0, np.linalg.norm(np.diff(pts, axis=0), axis=1)] * fps
    win_f = max(3, int(round(max_window_s * fps)))
    for ev in events:
        if not isinstance(ev, dict) or ev.get("name") != "Hit":
            continue
        cur_f = int(np.argmin(np.abs(times - float(ev.get("t", 0.0)))))
        lo = max(1, cur_f - win_f)
        hi = min(n - 1, cur_f + max(2, win_f // 2))
        pk_f = lo + int(np.argmax(spd[lo : hi + 1]))
        if abs(pk_f - cur_f) <= win_f and (cur_f < pk_f or cur_f > pk_f + max_lag_frames):
            new_f = min(max(cur_f, pk_f), pk_f + max_lag_frames, n - 1)
            ev["t"] = float(times[new_f])
    return out


def frame_balance_margin(frame: dict[str, np.ndarray], rig: dict[str, Any] | None = None, ground_y: float = -3.0) -> dict[str, Any]:
    """Measure horizontal signed margin of the R6 center of mass inside the planted-foot support envelope.

    Positive margin = COM is safely inside the support base (feet straddling COM).
    Negative margin = COM projects outside the planted-foot base by `|margin|` studs (falling over).
    """
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0])
    com = np.zeros(3, dtype=float)
    tot_m = 0.0
    for part, m in R6_PART_MASS.items():
        if part in frame:
            com += m * frame[part][:3, 3]
            tot_m += m
    if tot_m > 0:
        com /= tot_m

    planted_xz: list[np.ndarray] = []
    for leg in ("Left Leg", "Right Leg"):
        if leg not in frame:
            continue
        sole = (frame[leg] @ sole_loc)[:3]
        if sole[1] <= ground_y + 0.35:
            planted_xz.append(np.array([sole[0], sole[2]], dtype=float))

    if not planted_xz:
        return {"airborne": True, "margin_st": 0.0, "com_xz": [round(float(com[0]), 3), round(float(com[2]), 3)]}

    # Foot sole footprint half-extents (R6 leg is 1x1 studs in XZ -> +/-0.50 st around sole center)
    xs = [p[0] for p in planted_xz]
    zs = [p[1] for p in planted_xz]
    pad = 0.50
    x_lo, x_hi = min(xs) - pad, max(xs) + pad
    z_lo, z_hi = min(zs) - pad, max(zs) + pad
    mx = min(com[0] - x_lo, x_hi - com[0])
    mz = min(com[2] - z_lo, z_hi - com[2])
    margin = float(min(mx, mz))
    return {
        "airborne": False,
        "margin_st": round(margin, 4),
        "com_xz": [round(float(com[0]), 3), round(float(com[2]), 3)],
        "support_z": [round(float(z_lo), 3), round(float(z_hi), 3)],
    }


def clip_balance_report(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    *,
    tolerance_st: float = -0.30,
    root: str = ROOT,
) -> dict[str, Any]:
    """Evaluate per-frame and per-phase COM support-polygon balance across a clip."""
    rig_obj = rig or C.load_rig(clip.get("rig", "R6"), root=root)
    wf = C.world_frames(clip, rig_obj)
    margins: list[float] = []
    airborne_count = 0
    worst_f = 0
    worst_m = 999.0
    for i, fr in enumerate(wf):
        b = frame_balance_margin(fr, rig_obj)
        if b["airborne"]:
            airborne_count += 1
            continue
        m = float(b["margin_st"])
        margins.append(m)
        if m < worst_m:
            worst_m = m
            worst_f = i

    if not margins:
        return {"balanced": True, "min_margin_st": 0.0, "worst_frame": 0, "airborne_frames": airborne_count, "grounded_frames": 0}
    return {
        "balanced": worst_m >= tolerance_st,
        "min_margin_st": round(worst_m, 4),
        "mean_margin_st": round(float(np.mean(margins)), 4),
        "worst_frame": worst_f,
        "grounded_frames": len(margins),
        "airborne_frames": airborne_count,
    }


def _quat_ang_deg(q1: list[float], q2: list[float]) -> float:
    dot = abs(sum(float(a) * float(b) for a, b in zip(q1[:4], q2[:4])))
    return math.degrees(2.0 * math.acos(max(-1.0, min(1.0, dot))))


def reduce_keys(
    clip: dict[str, Any],
    *,
    max_deg: float = 0.5,
    max_pos: float = 0.008,
) -> dict[str, Any]:
    """Error-bounded Ramer-Douglas-Peucker key reduction per joint, guaranteeing <= max_deg & <= max_pos fidelity."""
    times = clip.get("times") or []
    n = len(times)
    if n <= 2:
        return {"kept_indices": list(range(n)), "original_keys": n, "reduced_keys": n, "max_deg_err": 0.0, "max_pos_err": 0.0}

    joints = clip.get("joints") or {}
    # Always preserve event timestamps
    pinned: set[int] = {0, n - 1}
    for ev in clip.get("events") or []:
        if isinstance(ev, dict) and ev.get("t") is not None:
            idx = int(np.argmin(np.abs(np.asarray(times, dtype=float) - float(ev["t"]))))
            pinned.add(idx)

    def frame_err(i_a: int, i_b: int, i_m: int) -> tuple[float, float]:
        t0, t1, tm = float(times[i_a]), float(times[i_b]), float(times[i_m])
        u = (tm - t0) / max(t1 - t0, 1e-9)
        worst_d = 0.0
        worst_p = 0.0
        for jd in joints.values():
            fr = jd.get("frames") if isinstance(jd, dict) else None
            if not fr or len(fr) != n:
                continue
            qa = C.slerp(fr[i_a][:4], fr[i_b][:4], u)
            d_ang = _quat_ang_deg(qa, fr[i_m][:4])
            if d_ang > worst_d:
                worst_d = d_ang
            pa = [float(fr[i_a][k]) * (1.0 - u) + float(fr[i_b][k]) * u for k in range(4, 7)]
            dp = math.sqrt(sum((pa[k] - float(fr[i_m][4 + k])) ** 2 for k in range(3)))
            if dp > worst_p:
                worst_p = dp
        return worst_d, worst_p

    keep: set[int] = set(pinned)

    def rdp(lo: int, hi: int) -> None:
        if hi - lo <= 1:
            return
        best_i = -1
        best_ratio = 0.0
        for m in range(lo + 1, hi):
            ed, ep = frame_err(lo, hi, m)
            ratio = max(ed / max(max_deg, 1e-6), ep / max(max_pos, 1e-6))
            if ratio > best_ratio:
                best_ratio = ratio
                best_i = m
        if best_ratio > 1.0 and best_i > lo:
            keep.add(best_i)
            rdp(lo, best_i)
            rdp(best_i, hi)

    pin_sorted = sorted(pinned)
    for a, b in zip(pin_sorted, pin_sorted[1:]):
        rdp(a, b)

    kept = sorted(keep)
    # Verify exact worst reconstruction error across all dropped frames
    max_d_err = 0.0
    max_p_err = 0.0
    for a, b in zip(kept, kept[1:]):
        for m in range(a + 1, b):
            ed, ep = frame_err(a, b, m)
            max_d_err = max(max_d_err, ed)
            max_p_err = max(max_p_err, ep)

    return {
        "kept_indices": kept,
        "original_keys": n,
        "reduced_keys": len(kept),
        "compression_ratio": round(len(kept) / max(n, 1), 3),
        "max_deg_err": round(max_d_err, 4),
        "max_pos_err": round(max_p_err, 5),
    }
