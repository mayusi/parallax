"""silhouette_gate.py — Pre-review artistic quality & diversity gate for Parallax animations.

Rejects common first-pass combat/action failure modes *before* human review:
1. Gameplay-camera silhouette clarity (arms/weapon clearly separated from torso negative space).
2. Hip -> torso -> shoulder kinetic coupling (blocks arm-only swings & wooden stilts).
3. 3D weapon-arc planarity & sweep (blocks floppy out-of-plane blades & weak flicks).
4. Inter-candidate diversity floor (blocks near-duplicate slider "cousins").

CLI:
    python kit/anim/silhouette_gate.py check <clip.json> [--rig R6]
    python kit/anim/silhouette_gate.py sheet <clip1.json> <clip2.json> ... [--rig R6]
"""

from __future__ import annotations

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
import rig_schema as RS  # noqa: E402

# Canonical gameplay cameras: (name, yaw_deg, pitch_deg)
# Character faces -Z in clip character space; rear_3q is over-the-shoulder gameplay view.
GAMEPLAY_CAMERAS = (
    ("rear_3q", 32.0, 14.0),
    ("side", 90.0, 6.0),
    ("front_3q", 145.0, 10.0),
)

DEFAULTS = {
    "min_arm_sep": 0.18,
    "min_torso_yaw_deg": 20.0,
    "min_crouch_drop": 0.14,
    "min_crouch_hold_share": 0.40,
    "max_plane_dev_deg": 22.0,
    "min_arc_sweep_deg": 45.0,
    "min_pair_distance": 0.18,
    "grid_size": 96,
}


def _cam_proj_matrix(yaw_deg: float, pitch_deg: float) -> np.ndarray:
    """Return 3x3 view rotation mapping character space -> (screen_x, screen_y, depth)."""
    y, p = math.radians(yaw_deg), math.radians(pitch_deg)
    cy, sy = math.cos(y), math.sin(y)
    cp, sp = math.cos(p), math.sin(p)
    ry = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=float)
    rx = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]], dtype=float)
    return rx @ ry


def _hull_2d(pts: np.ndarray) -> np.ndarray:
    """Andrew's monotone chain convex hull for Nx2 points."""
    uniq = sorted({(round(float(p[0]), 5), round(float(p[1]), 5)) for p in pts})
    if len(uniq) < 3:
        return np.asarray(uniq, dtype=float)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lo, hi = [], []
    for p in uniq:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(uniq):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], p) <= 0:
            hi.pop()
        hi.append(p)
    return np.asarray(lo[:-1] + hi[:-1], dtype=float)


def _rasterize_poly(mask: np.ndarray, poly: np.ndarray, bounds: tuple[float, float, float, float]) -> None:
    """Fill a convex 2D polygon into a boolean grid mask in-place (pure numpy)."""
    if len(poly) < 3:
        return
    h, w = mask.shape
    x0, x1, y0, y1 = bounds
    gx = (poly[:, 0] - x0) / max(x1 - x0, 1e-9) * (w - 1)
    gy = (poly[:, 1] - y0) / max(y1 - y0, 1e-9) * (h - 1)
    ix0 = max(0, int(math.floor(float(gx.min()))))
    ix1 = min(w - 1, int(math.ceil(float(gx.max()))))
    iy0 = max(0, int(math.floor(float(gy.min()))))
    iy1 = min(h - 1, int(math.ceil(float(gy.max()))))
    if ix1 < ix0 or iy1 < iy0:
        return
    xs = np.arange(ix0, ix1 + 1, dtype=float)
    ys = np.arange(iy0, iy1 + 1, dtype=float)
    px, py = np.meshgrid(xs, ys)
    inside = np.ones_like(px, dtype=bool)
    n = len(poly)
    for i in range(n):
        ax, ay = gx[i], gy[i]
        bx, by = gx[(i + 1) % n], gy[(i + 1) % n]
        # Andrew's chain is CCW
        inside &= ((bx - ax) * (py - ay) - (by - ay) * (px - ax)) >= -1e-6
    mask[iy0 : iy1 + 1, ix0 : ix1 + 1] |= inside


def _rasterize_segment(
    mask: np.ndarray,
    a: np.ndarray,
    b: np.ndarray,
    radius_studs: float,
    bounds: tuple[float, float, float, float],
) -> None:
    h, w = mask.shape
    x0, x1, y0, y1 = bounds
    ax = (a[0] - x0) / max(x1 - x0, 1e-9) * (w - 1)
    ay = (a[1] - y0) / max(y1 - y0, 1e-9) * (h - 1)
    bx = (b[0] - x0) / max(x1 - x0, 1e-9) * (w - 1)
    by = (b[1] - y0) / max(y1 - y0, 1e-9) * (h - 1)
    r_px = max(1.0, radius_studs / max(x1 - x0, 1e-9) * (w - 1))
    ix0 = max(0, int(math.floor(min(ax, bx) - r_px)))
    ix1 = min(w - 1, int(math.ceil(max(ax, bx) + r_px)))
    iy0 = max(0, int(math.floor(min(ay, by) - r_px)))
    iy1 = min(h - 1, int(math.ceil(max(ay, by) + r_px)))
    if ix1 < ix0 or iy1 < iy0:
        return
    xs = np.arange(ix0, ix1 + 1, dtype=float)
    ys = np.arange(iy0, iy1 + 1, dtype=float)
    px, py = np.meshgrid(xs, ys)
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    t = np.zeros_like(px) if denom < 1e-9 else np.clip(((px - ax) * dx + (py - ay) * dy) / denom, 0.0, 1.0)
    dist2 = (px - (ax + t * dx)) ** 2 + (py - (ay + t * dy)) ** 2
    mask[iy0 : iy1 + 1, ix0 : ix1 + 1] |= dist2 <= r_px * r_px


def render_silhouette_masks(
    rig: dict[str, Any],
    frame_transforms: dict[str, np.ndarray],
    camera: tuple[str, float, float] = GAMEPLAY_CAMERAS[0],
    sword_seg: tuple[np.ndarray, np.ndarray] | None = None,
    grid_size: int = 96,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Project posed rig parts + optional sword into (full_mask, core_mask, limb_mask)."""
    _, yaw, pitch = camera
    Rcam = _cam_proj_matrix(yaw, pitch)
    bounds = (-4.5, 4.5, -4.0, 5.0)
    core_mask = np.zeros((grid_size, grid_size), dtype=bool)
    limb_mask = np.zeros((grid_size, grid_size), dtype=bool)

    for part in rig["order"]:
        if part not in frame_transforms or part not in rig.get("sizes", {}):
            continue
        pts_3d = C.corners(rig, part, frame_transforms[part])
        pts_2d = (Rcam @ pts_3d.T).T[:, :2]
        poly = _hull_2d(pts_2d)
        is_core = ("Torso" in part) or ("Head" in part)
        is_limb = ("Arm" in part) or ("Hand" in part)
        target = core_mask if is_core else (limb_mask if is_limb else None)
        if target is not None:
            _rasterize_poly(target, poly, bounds)
        else:
            _rasterize_poly(core_mask, poly, bounds)

    if sword_seg is not None and sword_seg[0] is not None and sword_seg[1] is not None:
        g_arr = np.asarray(sword_seg[0], dtype=float)
        t_arr = np.asarray(sword_seg[1], dtype=float)
        if g_arr.shape == (3,) and t_arr.shape == (3,) and np.all(np.isfinite(g_arr)) and np.all(np.isfinite(t_arr)):
            g2 = (Rcam @ g_arr)[:2]
            t2 = (Rcam @ t_arr)[:2]
            _rasterize_segment(limb_mask, g2, t2, 0.16, bounds)

    return core_mask | limb_mask, core_mask, limb_mask


def _key_sample_indices(clip: dict[str, Any], frames: list[dict[str, np.ndarray]]) -> list[int]:
    n = len(frames)
    if n <= 1:
        return [0]
    times = np.asarray(clip["times"], dtype=float)
    picks = {0, n // 4, n // 2, (3 * n) // 4, n - 1}
    for ev in clip.get("events") or []:
        if str(ev.get("name", "")).lower() in ("hit", "impact", "strike", "swing"):
            idx = int(np.argmin(np.abs(times - float(ev["t"]))))
            picks.add(idx)
            if idx > 3:
                picks.add(idx - 3)
    return sorted(picks)


def _sword_world_segment(clip: dict[str, Any], idx: int) -> tuple[np.ndarray, np.ndarray] | None:
    sw = clip.get("sword")
    if not isinstance(sw, dict):
        return None
    tips, grips = sw.get("tip"), sw.get("grip_path")
    if not isinstance(tips, (list, tuple)) or not isinstance(grips, (list, tuple)):
        return None
    if idx < 0 or idx >= len(tips) or idx >= len(grips):
        return None
    raw_g, raw_t = grips[idx], tips[idx]
    if raw_g is None or raw_t is None:
        return None
    try:
        g = np.asarray(raw_g, dtype=float)
        t = np.asarray(raw_t, dtype=float)
    except (TypeError, ValueError):
        return None
    if g.shape != (3,) or t.shape != (3,) or not (np.all(np.isfinite(g)) and np.all(np.isfinite(t))):
        return None
    root = clip.get("root")
    if isinstance(root, list) and idx < len(root) and root[idx] is not None:
        R = C.quat_mat(root[idx][:4])
        o = np.asarray(root[idx][4:7], dtype=float)
        g, t = R @ g + o, R @ t + o
    return g, t


def check_silhouette(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]] | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Measure negative-space separation of arms/weapon from torso across gameplay cameras."""
    cfg = {**DEFAULTS, **(config or {})}
    frames = frames if frames is not None else C.world_frames(clip, rig)
    idxs = _key_sample_indices(clip, frames)
    grid = int(cfg["grid_size"])

    cam_best_sep: dict[str, float] = {}
    cam_mean_sep: dict[str, float] = {}
    aspect_widths, aspect_heights = [], []

    for cam in GAMEPLAY_CAMERAS:
        seps = []
        for idx in idxs:
            seg = _sword_world_segment(clip, idx)
            full, core, limb = render_silhouette_masks(rig, frames[idx], cam, seg, grid_size=grid)
            limb_px = int(limb.sum())
            if limb_px == 0:
                seps.append(0.0)
            else:
                clear_px = int((limb & ~core).sum())
                seps.append(clear_px / float(limb_px))
            ys, xs = np.where(full)
            if len(xs) and len(ys):
                aspect_widths.append(int(xs.max() - xs.min() + 1))
                aspect_heights.append(int(ys.max() - ys.min() + 1))
        cam_best_sep[cam[0]] = round(max(seps) if seps else 0.0, 4)
        cam_mean_sep[cam[0]] = round(float(np.mean(seps)) if seps else 0.0, 4)

    best_overall = max(cam_best_sep.values()) if cam_best_sep else 0.0
    width_span = (max(aspect_widths) - min(aspect_widths)) / float(grid) if aspect_widths else 0.0
    problems = []
    if best_overall < float(cfg["min_arm_sep"]):
        problems.append(
            f"silhouette: arms/weapon buried inside torso silhouette across gameplay cameras "
            f"(best clear ratio {best_overall:.2f} < {cfg['min_arm_sep']})"
        )
    return {
        "pass": not problems,
        "problems": problems,
        "best_arm_separation": round(best_overall, 4),
        "camera_best": cam_best_sep,
        "camera_mean": cam_mean_sep,
        "silhouette_width_span": round(width_span, 4),
    }


def _yaw_from_mat(M: np.ndarray) -> float:
    fwd = M[:3, :3] @ np.array([0.0, 0.0, -1.0], dtype=float)
    return math.atan2(-fwd[0], -fwd[2])


def check_kinetic_coupling(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]] | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify hip->torso->shoulder kinetic lead & stance grounding on combat/strike clips."""
    cfg = {**DEFAULTS, **(config or {})}
    frames = frames if frames is not None else C.world_frames(clip, rig)
    n = len(frames)
    times = np.asarray(clip["times"], dtype=float)
    fps = C.clip_fps(clip)

    torso_name = "Torso" if "Torso" in frames[0] else ("UpperTorso" if "UpperTorso" in frames[0] else None)
    arm_name = "Right Arm" if "Right Arm" in frames[0] else ("RightHand" if "RightHand" in frames[0] else None)
    if torso_name is None or arm_name is None or n < 3:
        return {"pass": True, "problems": [], "applicable": False}

    is_combat = bool(clip.get("sword")) or any(
        str(ev.get("name", "")).lower() in C.HIT_NAMES for ev in (clip.get("events") or [])
    )
    if not is_combat:
        return {"pass": True, "problems": [], "applicable": False}

    all_upright = all(float(f[torso_name][1, 1]) > 0.35 for f in frames)
    dt = np.maximum(np.diff(times), 1e-6)
    if all_upright:
        yaws = np.unwrap([_yaw_from_mat(f[torso_name]) for f in frames])
        yaw_range_deg = float(np.degrees(yaws.max() - yaws.min()))
        torso_rate = np.abs(np.degrees(np.diff(yaws))) / dt
        spin_turns = abs(float(yaws[-1] - yaws[0])) / (2.0 * math.pi)
    else:
        up_yaws = [_yaw_from_mat(f[torso_name]) for f in frames if float(f[torso_name][1, 1]) > 0.35]
        if len(up_yaws) >= 2:
            yaws_u = np.unwrap(up_yaws)
            yaw_range_deg = float(np.degrees(yaws_u.max() - yaws_u.min()))
            spin_turns = abs(float(yaws_u[-1] - yaws_u[0])) / (2.0 * math.pi)
        else:
            yaw_range_deg = 0.0
            spin_turns = 0.0
        R_t = np.asarray([f[torso_name][:3, :3] for f in frames], dtype=float)
        dR = np.einsum("nji,njk->nik", R_t[:-1], R_t[1:])
        tr = np.clip((dR[:, 0, 0] + dR[:, 1, 1] + dR[:, 2, 2] - 1.0) * 0.5, -1.0, 1.0)
        torso_rate = np.degrees(np.arccos(tr)) / dt

    # Torso drop / stance crouch
    rest_y = float(rig["rest"][torso_name][1]) if torso_name in rig.get("rest", {}) else 0.0
    drops = np.array([rest_y - float(f[torso_name][1, 3]) for f in frames], dtype=float)
    max_drop = float(drops.max())
    crouch_hold_share = float(np.mean(drops >= 0.5 * max_drop)) if max_drop > 0.05 else 0.0

    # Striker speed curve (Blade tip if sword exists, else primary hand/arm)
    pts = None
    if isinstance(clip.get("sword"), dict) and isinstance(clip["sword"].get("tip"), list) and len(clip["sword"]["tip"]) == n:
        segs = [_sword_world_segment(clip, i) for i in range(n)]
        if all(seg is not None for seg in segs):
            pts = np.asarray([seg[1] for seg in segs], dtype=float)
    if pts is None:
        hand_off = np.array([0.0, -1.0, 0.0, 1.0], dtype=float) if rig["rig"] == "R6" else np.array([0.0, 0.0, 0.0, 1.0], dtype=float)
        pts = np.asarray([(f[arm_name] @ hand_off)[:3] for f in frames], dtype=float)
    striker_speed = np.linalg.norm(np.diff(pts, axis=0), axis=1) / dt

    hit_t = next(
        (float(ev["t"]) for ev in (clip.get("events") or []) if str(ev.get("name", "")).lower() in C.HIT_NAMES),
        None,
    )
    hit_idx = int(np.argmin(np.abs(times - hit_t))) if hit_t is not None else int(np.argmax(striker_speed)) + 1
    win_hi = min(len(striker_speed), max(2, hit_idx + 2))
    strike_peak_i = int(np.argmax(striker_speed[:win_hi]))
    torso_peak_i = int(np.argmax(torso_rate[:win_hi]))
    lead_frames = strike_peak_i - torso_peak_i

    # Check if this is an aerial/spin clip (spins >= 0.9 turns have their own mechanics)
    problems = []
    min_yaw = float(cfg["min_torso_yaw_deg"])
    if yaw_range_deg < min_yaw:
        problems.append(
            f"arm-only swing: torso yaw range {yaw_range_deg:.1f} deg < {min_yaw:.1f} deg (hips/torso must drive the strike)"
        )
    if torso_rate.max() < 30.0:
        problems.append(
            f"arm-only swing: peak torso turn rate {torso_rate.max():.1f} deg/s < 30 deg/s"
        )
    if spin_turns < 0.85 and not clip.get("locomotion"):
        if max_drop >= float(cfg["min_crouch_drop"]) and crouch_hold_share < float(cfg["min_crouch_hold_share"]):
            problems.append(
                f"stilts: crouch is a brief dip, not a held stance (crouch_hold_share {crouch_hold_share:.2f} < {cfg['min_crouch_hold_share']:.2f})"
            )

    return {
        "pass": not problems,
        "problems": problems,
        "applicable": True,
        "torso_yaw_range_deg": round(yaw_range_deg, 2),
        "torso_peak_deg_s": round(float(torso_rate.max()), 1),
        "kinetic_lead_frames": int(lead_frames),
        "max_drop_studs": round(max_drop, 4),
        "crouch_hold_share": round(crouch_hold_share, 3),
        "fps": round(fps, 2),
    }


def check_blade_arc(
    clip: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Check 3D blade-arc planarity and angular sweep over the active strike window."""
    sw = clip.get("sword")
    if not isinstance(sw, dict) or not isinstance(sw.get("tip"), (list, tuple)) or not isinstance(sw.get("grip_path"), (list, tuple)):
        return {"pass": True, "problems": [], "applicable": False}

    cfg = {**DEFAULTS, **(config or {})}
    raw_tips, raw_grips = sw["tip"], sw["grip_path"]
    n = min(len(raw_tips), len(raw_grips), len(clip["times"]))
    if n < 4 or any(x is None for x in raw_tips[:n]) or any(x is None for x in raw_grips[:n]):
        return {"pass": True, "problems": [], "applicable": False}
    try:
        tips = np.asarray(raw_tips[:n], dtype=float)
        grips = np.asarray(raw_grips[:n], dtype=float)
    except (TypeError, ValueError):
        return {"pass": True, "problems": [], "applicable": False}
    if tips.ndim != 2 or grips.ndim != 2 or tips.shape[1] != 3 or grips.shape[1] != 3:
        return {"pass": True, "problems": [], "applicable": False}
    if not (np.all(np.isfinite(tips)) and np.all(np.isfinite(grips))):
        return {"pass": True, "problems": [], "applicable": False}

    times = np.asarray(clip["times"][:n], dtype=float)
    dt = np.maximum(np.diff(times), 1e-6)
    dirs = tips[:n] - grips[:n]
    norms = np.linalg.norm(dirs, axis=1, keepdims=True)
    dirs = dirs / np.maximum(norms, 1e-9)

    tip_sp = np.linalg.norm(np.diff(tips[:n], axis=0), axis=1) / dt
    peak_sp = float(tip_sp.max())
    if peak_sp < 1.0:
        return {"pass": True, "problems": ["blade arc: blade barely moves (peak speed < 1 stud/s)"], "applicable": True}

    hit_t = next(
        (float(ev["t"]) for ev in (clip.get("events") or []) if str(ev.get("name", "")).lower() in C.HIT_NAMES),
        None,
    )
    if hit_t is not None:
        center = int(np.argmin(np.abs(times - hit_t)))
        lo = max(0, center - max(2, int(round(0.2 * C.clip_fps(clip)))))
        hi = min(len(tip_sp) - 1, center + 2)
        pk = lo + int(np.argmax(tip_sp[lo : hi + 1]))
    else:
        pk = int(np.argmax(tip_sp))

    a, b = pk, pk
    thr = 0.35 * float(tip_sp[pk])
    while a > 0 and tip_sp[a - 1] >= thr:
        a -= 1
    while b < len(tip_sp) - 1 and tip_sp[b + 1] >= thr:
        b += 1
    min_half = max(3, int(round(0.06 * C.clip_fps(clip))))
    a = max(0, min(a, pk - min_half))
    b = min(len(tip_sp) - 1, max(b, pk + min_half))
    seg_dirs = dirs[a : min(n, b + 2)]
    if len(seg_dirs) < 3:
        seg_dirs = dirs[max(0, pk - 1) : min(n, pk + 3)]

    # Best-fit plane through origin for blade unit directions
    _, _, vt = np.linalg.svd(seg_dirs, full_matrices=False)
    normal = vt[-1]
    normal = normal / max(float(np.linalg.norm(normal)), 1e-9)
    off_sin = np.clip(np.abs(seg_dirs @ normal), 0.0, 1.0)
    plane_dev_deg = float(np.degrees(np.arcsin(off_sin)).max())

    # Total angular sweep along the active strike arc
    proj = seg_dirs - np.outer(seg_dirs @ normal, normal)
    proj = proj / np.maximum(np.linalg.norm(proj, axis=1, keepdims=True), 1e-9)
    step_angles = np.degrees(np.arccos(np.clip(np.sum(proj[:-1] * proj[1:], axis=1), -1.0, 1.0)))
    arc_sweep_deg = float(step_angles.sum())

    gate_over = clip.get("gate") or {}
    max_dev = float(gate_over.get("max_plane_dev_deg", cfg["max_plane_dev_deg"]))
    min_sweep = float(gate_over.get("min_arc_sweep_deg", cfg["min_arc_sweep_deg"]))

    problems = []
    if plane_dev_deg > max_dev:
        problems.append(
            f"blade arc: cut leaves its plane by {plane_dev_deg:.1f} deg (max {max_dev:.1f} deg)"
        )
    if arc_sweep_deg < min_sweep:
        problems.append(
            f"blade arc: active sweep is only {arc_sweep_deg:.1f} deg (min {min_sweep:.1f} deg)"
        )
    return {
        "pass": not problems,
        "problems": problems,
        "applicable": True,
        "plane_dev_deg": round(plane_dev_deg, 2),
        "arc_sweep_deg": round(arc_sweep_deg, 2),
        "active_window": [int(a), int(min(n - 1, b + 1))],
    }


def _resolve_rig(rig: dict[str, Any] | str | None, clip: dict[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(rig, RS.RigSchema):
        return rig.engine_rig
    if isinstance(rig, dict):
        return rig
    name = str(rig or (clip.get("rig") if clip else None) or "R6")
    try:
        return C.load_rig(name)
    except FileNotFoundError:
        return C.load_rig(name, root=os.path.abspath(os.path.join(HERE, "..", "..")))


def check_clip(
    clip: dict[str, Any],
    rig: dict[str, Any] | str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run all single-clip artistic quality checks (silhouette, kinetic coupling, blade arc)."""
    rig_dict = _resolve_rig(rig, clip)

    frames = C.world_frames(clip, rig_dict)
    sil = check_silhouette(clip, rig_dict, frames, config)
    kin = check_kinetic_coupling(clip, rig_dict, frames, config)
    arc = check_blade_arc(clip, config)

    problems = list(sil["problems"]) + list(kin["problems"]) + list(arc["problems"])
    return {
        "schema": 1,
        "status": "pass" if not problems else "fail",
        "name": clip.get("name"),
        "problems": problems,
        "metrics": {"silhouette": sil, "kinetic": kin, "blade_arc": arc},
    }


def _sample_joint_quats(clip: dict[str, Any], joints: list[str], samples: int = 24) -> np.ndarray | None:
    arrs = []
    for j in joints:
        fr = (clip.get("joints") or {}).get(j, {}).get("frames")
        if not fr:
            continue
        q = np.asarray([f[:4] for f in fr], dtype=float)
        idx = np.round(np.linspace(0, len(q) - 1, samples)).astype(int)
        q = q[idx]
        q = q / np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-9)
        arrs.append(q)
    return np.stack(arrs, axis=0) if arrs else None


def check_candidate_diversity(
    clips: list[dict[str, Any]],
    rig: dict[str, Any] | str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify candidate clips on a sheet are genuinely distinct (rejects slider 'cousins')."""
    cfg = {**DEFAULTS, **(config or {})}
    if len(clips) < 2:
        return {"schema": 1, "status": "pass", "problems": [], "pairs": [], "min_distance": 1.0}

    rig_dict = _resolve_rig(rig, clips[0])

    if not all(c.get("joints") and c.get("rig") == rig_dict["rig"] for c in clips):
        return {"schema": 1, "status": "pass", "problems": [], "pairs": [], "min_distance": 1.0}

    shared_joints = sorted(
        set.intersection(*(set((c.get("joints") or {}).keys()) for c in clips))
    )
    quats = [_sample_joint_quats(c, shared_joints) for c in clips]
    frames_list = [C.world_frames(c, rig_dict) for c in clips]

    # Pre-render silhouettes at mid and peak frames on rear_3q & front_3q
    masks: list[list[np.ndarray]] = []
    for c, frs in zip(clips, frames_list):
        idxs = [max(0, len(frs) // 3), max(0, (2 * len(frs)) // 3)]
        c_masks = []
        for idx in idxs:
            seg = _sword_world_segment(c, idx)
            for cam in (GAMEPLAY_CAMERAS[0], GAMEPLAY_CAMERAS[2]):
                m, _, _ = render_silhouette_masks(rig_dict, frs[idx], cam, seg, grid_size=64)
                c_masks.append(m)
        masks.append(c_masks)

    pairs = []
    problems = []
    min_dist = 1e9
    bar = float(cfg["min_pair_distance"])

    for i in range(len(clips)):
        for j in range(i + 1, len(clips)):
            if quats[i] is not None and quats[j] is not None:
                dots = np.clip(np.abs(np.sum(quats[i] * quats[j], axis=-1)), 0.0, 1.0)
                joint_deg = float(np.mean(2.0 * np.degrees(np.arccos(dots))))
            else:
                joint_deg = 0.0

            ious = []
            for ma, mb in zip(masks[i], masks[j]):
                union = int((ma | mb).sum())
                inter = int((ma & mb).sum())
                ious.append(inter / float(union) if union else 1.0)
            sil_dist = 1.0 - float(np.mean(ious))

            sw_i, sw_j = clips[i].get("sword"), clips[j].get("sword")
            if isinstance(sw_i, dict) and isinstance(sw_j, dict) and sw_i.get("tip") and sw_j.get("tip"):
                ti = np.asarray(sw_i["tip"], dtype=float)
                tj = np.asarray(sw_j["tip"], dtype=float)
                ti = ti[np.round(np.linspace(0, len(ti) - 1, 24)).astype(int)]
                tj = tj[np.round(np.linspace(0, len(tj) - 1, 24)).astype(int)]
                tip_l2 = float(np.mean(np.linalg.norm(ti - tj, axis=1)))
                score = (
                    0.5 * min(1.0, joint_deg / 25.0)
                    + 0.3 * min(1.0, tip_l2 / 1.5)
                    + 0.2 * sil_dist
                )
            else:
                tip_l2 = 0.0
                score = 0.65 * min(1.0, joint_deg / 25.0) + 0.35 * sil_dist

            min_dist = min(min_dist, score)
            na = clips[i].get("name") or f"c{i}"
            nb = clips[j].get("name") or f"c{j}"
            is_clone = score < bar or (joint_deg < 6.0 and sil_dist < 0.12)
            pairs.append(
                {
                    "a": na,
                    "b": nb,
                    "distance": round(score, 4),
                    "joint_deg": round(joint_deg, 2),
                    "tip_l2": round(tip_l2, 3),
                    "silhouette_dist": round(sil_dist, 4),
                    "clone": bool(is_clone),
                }
            )
            if is_clone:
                problems.append(
                    f"cousin_clone: {na} ~ {nb} too similar (dist={score:.3f} < {bar:.2f}, "
                    f"joint={joint_deg:.1f} deg, sil_dist={sil_dist:.3f})"
                )

    return {
        "schema": 1,
        "status": "pass" if not problems else "fail",
        "problems": problems,
        "min_distance": round(float(min_dist if pairs else 1.0), 4),
        "pairs": pairs,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    rig_arg = None
    if "--rig" in args:
        idx = args.index("--rig")
        rig_arg = args[idx + 1]
        args = args[:idx] + args[idx + 2 :]
    if not args or args[0] not in ("check", "sheet"):
        print(__doc__)
        return 2
    cmd, files = args[0], args[1:]
    if not files:
        print(json.dumps({"schema": 1, "status": "fail", "problems": ["no clip path provided"]}))
        return 1
    if cmd == "check":
        res = check_clip(C.load_clip(files[0]), rig=rig_arg)
    else:
        res = check_candidate_diversity([C.load_clip(p) for p in files], rig=rig_arg)
    print(json.dumps(res, indent=1))
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
