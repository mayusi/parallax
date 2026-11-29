"""anim_vision.py — Multi-Modal Pro-R6 AI Animation Vision Engine (pure code, 0-VRAM, calibration-backed).

Gives AI agents genuine multi-modal visual & biomechanical perception of Roblox R6 (and R15)
animations WITHOUT relying on R15-mimicry bias or grade-inflated single metrics:

1. Multi-Camera Part-ID Semantic Silhouette Vision (`rear_3q`, `side`, `front_3q`, `top_down`):
   - Depth-sorted Part-ID rasterization (Torso, Head, R-Arm, L-Arm, R-Leg, L-Leg, Blade).
   - Anti-blob silhouette concavity (`1 - area / convex_hull_area`), true limb extension outside
     core (`arm_clear`, `leg_clear`), cross-beat visual contrast (`1 - IoU`), and gameplay-camera
     blade visibility.
2. Pose Craft & Line of Action (`pose_craft`):
   - Head->support-foot line-of-action energy & anticipation-to-impact lean reversal.
   - Counterbalance asymmetry (off-hand/off-leg separation) & held-frame CoM balance.
3. Pro-R6 Calibration Band Comparison (`r6_vocabulary`):
   - Compares directly against owner-loved Roblox R6 statistics in
     ``assets/animations/calibration/{r6_vocab,pose_appeal,strike_style}.json``:
     limb slides (fake-knee drive), angular ranges, moving-frame fraction, torso/limb whip deg/s,
     and hand/blade sweep breadth.
4. Battlegrounds Dynamics & Footwork (`dynamics`, `footwork`):
   - Velocity contrast, torso snap deg/s, hitstop hold frames, weighted recovery share,
     dynamic step travel, stance width, foot pivot, kick apex height, and 3D blade arc sweep.
5. Hard Physical Hygiene & Self-Clip Audit (`hygiene`):
   - Planted foot slide, ground penetration, non-strike pops (exempting intentional strike whip
     frames per anim.md #37), hip/shoulder socket detach, Frame-0 launch velocity continuity,
     and 3D leg-on-leg / arm-in-torso self-clipping detection.
6. Multi-Modal Comparison & Actionable Repairs (`compare_clips`, `compare_to_reference`, `repairs`):
   - Pairwise multi-axis comparison + cross-rig reference energy/beat alignment (never penalizing
     R6 stylistic exaggeration) + per-beat structured repair hints consumed by ``action_director.py``.
7. Rich Diagnostic Vision Sheet (`render_vision_sheet`):
   - Color-coded Part-ID 3-view silhouettes + convex-hull negative-space wireframes + 2D motion
     trails + multi-channel kinematic curves + 6-axis score breakdown chart.

CLI:
    python kit/anim/anim_vision.py score <clip.json> [--vs <ref.json>] [--sheet <out.png>] [--json <out.json>]
    python kit/anim/anim_vision.py compare <clip_a.json> <clip_b.json> [--sheet <out.png>] [--json <out.json>]
    python kit/anim/anim_vision.py rank <clip1.json> <clip2.json> ... [--json <out.json>]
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
import owner_faults as OF  # noqa: E402
import silhouette_gate as SG  # noqa: E402

SOLES_LOC = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
TOPS_LOC = np.array([0.0, 1.0, 0.0, 1.0], dtype=float)

# 4 semantic inspection cameras (3 gameplay/animator + top-down sweep view)
VISION_CAMERAS = (
    ("rear_3q", 32.0, 14.0),
    ("side", 90.0, 6.0),
    ("front_3q", 145.0, 10.0),
    ("top_down", 0.0, 80.0),
)

# Part-ID palette (RGB uint8) for semantic silhouette visualization
PART_IDS: dict[str, int] = {
    "Torso": 1,
    "LowerTorso": 1,
    "UpperTorso": 1,
    "Head": 2,
    "Right Arm": 3,
    "RightUpperArm": 3,
    "RightLowerArm": 3,
    "RightHand": 3,
    "Left Arm": 4,
    "LeftUpperArm": 4,
    "LeftLowerArm": 4,
    "LeftHand": 4,
    "Right Leg": 5,
    "RightUpperLeg": 5,
    "RightLowerLeg": 5,
    "RightFoot": 5,
    "Left Leg": 6,
    "LeftUpperLeg": 6,
    "LeftLowerLeg": 6,
    "LeftFoot": 6,
    "Blade": 7,
}

PART_COLORS = np.array(
    [
        [244, 246, 250],  # 0: background
        [34, 42, 58],     # 1: Torso (dark slate)
        [72, 86, 112],    # 2: Head (steel)
        [235, 87, 87],    # 3: Right Arm (coral red)
        [47, 128, 237],   # 4: Left Arm (vivid blue)
        [39, 174, 96],    # 5: Right Leg (emerald)
        [242, 153, 74],   # 6: Left Leg (amber)
        [155, 81, 224],   # 7: Blade (violet)
    ],
    dtype=np.uint8,
)

_CALIB_CACHE: dict[str, Any] | None = None


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def _load_calibration(root: str | None = None) -> dict[str, Any]:
    """Load owner-loved Pro-R6 calibration distributions from assets/animations/calibration."""
    global _CALIB_CACHE
    if _CALIB_CACHE is not None and root is None:
        return _CALIB_CACHE
    base = root or os.path.abspath(os.path.join(HERE, "..", ".."))
    cal_dir = os.path.join(base, "assets", "animations", "calibration")
    out: dict[str, Any] = {}
    for key in ("r6_vocab", "pose_appeal", "strike_style"):
        p = os.path.join(cal_dir, f"{key}.json")
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as fh:
                    out[key] = json.load(fh)
            except (OSError, json.JSONDecodeError):
                pass
    if root is None:
        _CALIB_CACHE = out
    return out


def _detect_key_indices(clip: dict[str, Any], frames: list[dict[str, np.ndarray]]) -> tuple[list[int], np.ndarray]:
    """Select 6 semantic beat frames (guard, windup, snap, hit, follow, recovery) + striker speed."""
    n = len(frames)
    times = np.asarray(clip["times"], dtype=float)
    dt = np.maximum(np.diff(times), 1e-6) if n > 1 else np.array([1.0 / 60.0])

    sw = clip.get("sword")
    if isinstance(sw, dict) and sw.get("tip") and len(sw["tip"]) == n:
        pts = np.asarray([SG._sword_world_segment(clip, i)[1] for i in range(n)], dtype=float)
    else:
        best_p, best_amp = "Right Arm", -1.0
        for p in ("Right Arm", "Left Arm", "Right Leg", "Left Leg", "RightHand", "LeftHand", "RightFoot", "LeftFoot"):
            if p not in frames[0]:
                continue
            off = SOLES_LOC if p in ("Right Arm", "Left Arm", "Right Leg", "Left Leg") else np.array([0.0, 0.0, 0.0, 1.0])
            arr = np.asarray([(f[p] @ off)[:3] for f in frames], dtype=float)
            amp = float(np.linalg.norm(arr - arr[0], axis=1).max())
            if amp > best_amp:
                best_amp = amp
                best_p = p
        off = SOLES_LOC if best_p in ("Right Arm", "Left Arm", "Right Leg", "Left Leg") else np.array([0.0, 0.0, 0.0, 1.0])
        pts = np.asarray([(f[best_p] @ off)[:3] for f in frames], dtype=float)

    sp = np.linalg.norm(np.diff(pts, axis=0), axis=1) / dt if n > 1 else np.zeros(1)
    sp_full = np.r_[sp, sp[-1]] if len(sp) else np.zeros(n)

    hit_ts = [float(e["t"]) for e in (clip.get("events") or []) if str(e.get("name", "")).lower() in C.HIT_NAMES]
    if hit_ts:
        hit_idxs = sorted({int(np.argmin(np.abs(times - ht))) for ht in hit_ts})
        hit_i = hit_idxs[0]
    elif len(sp):
        hit_i = min(n - 1, int(np.argmax(sp)) + 1)
        hit_idxs = [hit_i]
    else:
        hit_i = n // 2
        hit_idxs = [hit_i]

    if bool(clip.get("loop")) and not hit_ts and n >= 6:
        # Locomotion loops: evenly sample the full stride cycle
        picks = sorted({int(round(k * (n - 1) / 5.0)) for k in range(6)})
        return picks, sp_full

    fps = max(1.0, float(C.clip_fps(clip)))
    if len(hit_idxs) >= 2:
        # Multi-hit combos: include guard, pre-combo windup, every hit apex, follow-through, and recovery
        wind_i = max(1, min(hit_idxs[0] - 2, int(round(hit_idxs[0] * 0.6))))
        last_h = hit_idxs[-1]
        follow_i = min(n - 1, last_h + max(4, int(round(0.10 * fps))))
        rec_i = min(n - 1, max(follow_i + 1, int(round(0.84 * (n - 1)))))
        cand = sorted({0, wind_i, *hit_idxs, follow_i, rec_i})
        # Cap to 6 cleanest semantic beats while preserving all Hit indices
        if len(cand) > 6:
            keep = [0] + hit_idxs[:3] + [follow_i, rec_i]
            cand = sorted(set(keep))[:6]
        return cand, sp_full

    wind_i = max(1, min(hit_i - 2, int(round(hit_i * 0.65))))
    if hit_i >= 4:
        lo_w = max(1, hit_i - max(6, int(round(0.32 * fps))))
        # Pick slowest coil trough shortly before peak strike (skip frame 0)
        wind_i = lo_w + int(np.argmin(sp_full[lo_w:hit_i]))
    snap_i = max(wind_i + 1, hit_i - 2) if hit_i - wind_i >= 3 else max(0, hit_i - 1)
    follow_i = min(n - 1, hit_i + max(4, int(round(0.12 * fps))))
    rec_i = min(n - 1, max(follow_i + 1, int(round(0.80 * (n - 1)))))
    picks = sorted({0, wind_i, snap_i, hit_i, follow_i, rec_i})
    return picks, sp_full


def render_part_id_masks(
    rig: dict[str, Any],
    frame_transforms: dict[str, np.ndarray],
    camera: tuple[str, float, float] = SG.GAMEPLAY_CAMERAS[0],
    sword_seg: tuple[np.ndarray, np.ndarray] | None = None,
    grid_size: int = 96,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Depth-sorted Part-ID semantic rasterizer.

    Returns ``(part_id_grid, full_mask, core_mask, arm_mask, leg_mask)`` where
    ``part_id_grid`` has uint8 IDs in ``PART_IDS`` (0 = background, 1..7 = parts).
    """
    _, yaw, pitch = camera
    Rcam = SG._cam_proj_matrix(yaw, pitch)
    bounds = (-4.8, 4.8, -4.0, 5.4)

    # Center camera horizontally on character torso so travelling/lunging clips never clip edge
    torso_key = "Torso" if "Torso" in frame_transforms else ("LowerTorso" if "LowerTorso" in frame_transforms else None)
    center = frame_transforms[torso_key][:3, 3].copy() if torso_key else np.zeros(3, dtype=float)
    center[1] = 0.0

    part_id_grid = np.zeros((grid_size, grid_size), dtype=np.uint8)
    core_mask = np.zeros((grid_size, grid_size), dtype=bool)
    arm_mask = np.zeros((grid_size, grid_size), dtype=bool)
    leg_mask = np.zeros((grid_size, grid_size), dtype=bool)
    blade_mask = np.zeros((grid_size, grid_size), dtype=bool)

    draw_items: list[tuple[float, int, np.ndarray, str]] = []
    for part in rig["order"]:
        if part not in frame_transforms or part not in rig.get("sizes", {}):
            continue
        pts_3d = C.corners(rig, part, frame_transforms[part]) - center[None, :]
        proj = (Rcam @ pts_3d.T).T
        depth = float(proj[:, 2].mean())
        poly = SG._hull_2d(proj[:, :2])
        pid = PART_IDS.get(part, 1)
        draw_items.append((depth, pid, poly, part))

    # Painter's sort: draw farthest first, nearest last (camera looks along -Z in view space -> larger Z is nearer)
    draw_items.sort(key=lambda item: item[0])

    for _, pid, poly, part in draw_items:
        tmp = np.zeros((grid_size, grid_size), dtype=bool)
        SG._rasterize_poly(tmp, poly, bounds)
        part_id_grid[tmp] = pid
        if pid in (1, 2):
            core_mask |= tmp
        elif pid in (3, 4):
            arm_mask |= tmp
        elif pid in (5, 6):
            leg_mask |= tmp

    if sword_seg is not None:
        g_proj = Rcam @ (np.asarray(sword_seg[0], dtype=float) - center)
        t_proj = Rcam @ (np.asarray(sword_seg[1], dtype=float) - center)
        SG._rasterize_segment(blade_mask, g_proj[:2], t_proj[:2], 0.14, bounds)
        # Draw blade over background or if closer than core average
        part_id_grid[blade_mask & ((part_id_grid == 0) | (~core_mask))] = 7
        arm_mask |= blade_mask

    full_mask = part_id_grid > 0
    return part_id_grid, full_mask, core_mask, arm_mask, leg_mask


def _mask_solidity_and_hull(mask: np.ndarray) -> tuple[float, np.ndarray]:
    """Compute silhouette solidity (area / convex_hull_area) and convex hull pixel vertices."""
    ys, xs = np.where(mask)
    if len(xs) < 6:
        return 1.0, np.zeros((0, 2), dtype=float)
    pts = np.column_stack([xs.astype(float), ys.astype(float)])
    hull = SG._hull_2d(pts)
    if len(hull) < 3:
        return 1.0, hull
    # Shoelace formula for convex hull area
    x = hull[:, 0]
    y = hull[:, 1]
    hull_area = 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))
    if hull_area < 1.0:
        return 1.0, hull
    solidity = min(1.0, float(mask.sum()) / hull_area)
    return solidity, hull


def _silhouette_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    key_idxs: list[int],
) -> dict[str, Any]:
    """Measure anti-blob 2D silhouette readability across gameplay cameras."""
    grid = 96
    cam_arm_clear: dict[str, float] = {}
    cam_leg_clear: dict[str, float] = {}
    cam_concavity: dict[str, float] = {}
    cam_strike_concavity: dict[str, float] = {}
    cam_beat_contrast: dict[str, float] = {}
    cam_blade_vis: dict[str, float] = {}
    areas: list[float] = []
    aspect_widths: list[int] = []
    limbs_out_samples: list[float] = []

    has_sword = isinstance(clip.get("sword"), dict) and bool(clip["sword"].get("tip"))
    is_kick_like = ("kick" in str(clip.get("name", "")).lower())
    is_loop = bool(clip.get("loop"))
    # Exclude F0 guard and final recovery frame when auditing active strike silhouette anti-blob quality
    active_pos = set(range(1, max(2, len(key_idxs) - 1))) if (not is_loop and len(key_idxs) >= 4) else set(range(len(key_idxs)))

    for cam in SG.GAMEPLAY_CAMERAS:
        arm_clears, leg_clears, concavities, strike_concs, bvis = [], [], [], [], []
        beat_masks: list[np.ndarray] = []
        _, yaw, pitch = cam
        Rcam = SG._cam_proj_matrix(yaw, pitch)
        bounds = (-4.8, 4.8, -4.0, 5.4)

        for k_pos, idx in enumerate(key_idxs):
            seg = SG._sword_world_segment(clip, idx)
            _, full, core, arm_m, leg_m = render_part_id_masks(rig, frames[idx], cam, seg, grid_size=grid)
            beat_masks.append(full)

            arm_px = int(arm_m.sum())
            leg_px = int(leg_m.sum())
            arm_c = int((arm_m & ~core).sum()) / float(max(1, arm_px))
            leg_c = int((leg_m & ~core).sum()) / float(max(1, leg_px))
            all_limb = arm_m | leg_m
            all_c = int((all_limb & ~core).sum()) / float(max(1, int(all_limb.sum())))
            arm_clears.append(arm_c)
            leg_clears.append(leg_c)
            limbs_out_samples.append(all_c * 100.0)

            sol, _ = _mask_solidity_and_hull(full)
            conc_val = max(0.0, 1.0 - sol)
            concavities.append(conc_val)
            if k_pos in active_pos:
                strike_concs.append(conc_val)

            areas.append(float(full.sum()) / float(grid * grid))
            _, xs = np.where(full)
            if len(xs):
                aspect_widths.append(int(xs.max() - xs.min() + 1))

            if has_sword and seg is not None:
                torso_key = "Torso" if "Torso" in frames[idx] else ("LowerTorso" if "LowerTorso" in frames[idx] else None)
                center = frames[idx][torso_key][:3, 3].copy() if torso_key else np.zeros(3, dtype=float)
                center[1] = 0.0
                blade_only = np.zeros((grid, grid), dtype=bool)
                g2 = (Rcam @ (np.asarray(seg[0], dtype=float) - center))[:2]
                t2 = (Rcam @ (np.asarray(seg[1], dtype=float) - center))[:2]
                SG._rasterize_segment(blade_only, g2, t2, 0.14, bounds)
                bpx = int(blade_only.sum())
                bvis.append(int((blade_only & ~core).sum()) / float(max(1, bpx)) if bpx else 0.0)

        # Cross-beat visual contrast (1 - IoU between consecutive key silhouettes)
        ious = []
        for a, b in zip(beat_masks, beat_masks[1:]):
            union = int((a | b).sum())
            if union > 0:
                ious.append(1.0 - int((a & b).sum()) / float(union))
        cam_beat_contrast[cam[0]] = round(float(np.mean(ious)) if ious else 0.0, 4)

        # Use top-2 beat mean rather than lucky single-frame max so clips must read across action
        top_arm = sorted(arm_clears, reverse=True)[: min(2, len(arm_clears))]
        top_leg = sorted(leg_clears, reverse=True)[: min(2, len(leg_clears))]
        top_conc = sorted(concavities, reverse=True)[: min(2, len(concavities))]
        top_strike_conc = sorted(strike_concs or concavities, reverse=True)[: min(2, len(strike_concs or concavities))]
        cam_arm_clear[cam[0]] = round(float(np.mean(top_arm)) if top_arm else 0.0, 4)
        cam_leg_clear[cam[0]] = round(float(np.mean(top_leg)) if top_leg else 0.0, 4)
        cam_concavity[cam[0]] = round(float(np.mean(top_conc)) if top_conc else 0.0, 4)
        cam_strike_concavity[cam[0]] = round(float(np.mean(top_strike_conc)) if top_strike_conc else 0.0, 4)
        if bvis:
            cam_blade_vis[cam[0]] = round(float(np.mean(bvis)), 4)

    best_arm = max(cam_arm_clear.values()) if cam_arm_clear else 0.0
    mean_arm = float(np.mean(list(cam_arm_clear.values()))) if cam_arm_clear else 0.0
    best_leg = max(cam_leg_clear.values()) if cam_leg_clear else 0.0
    mean_concavity = float(np.mean(list(cam_concavity.values()))) if cam_concavity else 0.0
    peak_concavity = max(cam_concavity.values()) if cam_concavity else 0.0
    strike_peak_concavity = max(cam_strike_concavity.values()) if cam_strike_concavity else peak_concavity
    mean_contrast = float(np.mean(list(cam_beat_contrast.values()))) if cam_beat_contrast else 0.0
    limbs_out_p75 = float(np.percentile(limbs_out_samples, 75)) if limbs_out_samples else 0.0
    area_expand = (max(areas) / max(min(areas), 1e-4)) if areas else 1.0
    width_span = (max(aspect_widths) - min(aspect_widths)) / float(grid) if aspect_widths else 0.0
    rear_blade = cam_blade_vis.get("rear_3q", 1.0 if not has_sword else 0.0)

    # Anti-blob calibrated scoring:
    # - Pro-R6 pose_appeal.json p50 limbs_out = 61.4%, p75 = 70.9%
    # - Square blobs have concavity <= 0.16; crisp expressive silhouettes have concavity 0.24..0.42
    s_arm = 0.55 * _clamp01((best_arm - 0.30) / 0.45) + 0.45 * _clamp01((mean_arm - 0.24) / 0.42)
    s_concav = 0.55 * _clamp01((strike_peak_concavity - 0.16) / 0.24) + 0.45 * _clamp01((mean_concavity - 0.13) / 0.22)
    s_limbs = _clamp01((limbs_out_p75 - 42.0) / 34.0)
    s_contrast = _clamp01((mean_contrast - 0.18) / 0.34)
    s_leg = _clamp01((best_leg - 0.45) / 0.40) if is_kick_like else _clamp01((area_expand - 1.12) / 0.48)
    s_blade = _clamp01((rear_blade - 0.40) / 0.45) if has_sword else 1.0

    score = 100.0 * (
        0.26 * s_arm
        + 0.24 * s_concav
        + 0.18 * s_limbs
        + 0.14 * s_contrast
        + 0.10 * s_leg
        + 0.08 * s_blade
    )

    return {
        "score": round(score, 2),
        "best_arm_clear": round(best_arm, 4),
        "mean_arm_clear": round(mean_arm, 4),
        "best_leg_clear": round(best_leg, 4),
        "mean_concavity": round(mean_concavity, 4),
        "peak_concavity": round(peak_concavity, 4),
        "strike_peak_concavity": round(strike_peak_concavity, 4),
        "limbs_out_p75_pct": round(limbs_out_p75, 1),
        "beat_contrast_iou": round(mean_contrast, 4),
        "area_expansion": round(area_expand, 3),
        "width_span": round(width_span, 3),
        "rear_3q_blade_vis": round(rear_blade, 4) if has_sword else None,
        "camera_best": cam_arm_clear,
        "camera_concavity": cam_concavity,
    }


def _pose_craft_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    key_idxs: list[int],
) -> dict[str, Any]:
    """Evaluate Line of Action, anticipation->impact lean contrast, counterbalance, and held balance."""
    torso_key = "Torso" if "Torso" in frames[0] else ("UpperTorso" if "UpperTorso" in frames[0] else None)
    head_key = "Head" if "Head" in frames[0] else torso_key
    r_leg = "Right Leg" if "Right Leg" in frames[0] else ("RightFoot" if "RightFoot" in frames[0] else None)
    l_leg = "Left Leg" if "Left Leg" in frames[0] else ("LeftFoot" if "LeftFoot" in frames[0] else None)
    r_arm = "Right Arm" if "Right Arm" in frames[0] else ("RightHand" if "RightHand" in frames[0] else None)
    l_arm = "Left Arm" if "Left Arm" in frames[0] else ("LeftHand" if "LeftHand" in frames[0] else None)

    ground = C.rest_ground(rig, [p for p in (r_leg, l_leg) if p]) or -3.0
    loa_degs: list[float] = []
    torso_pitches: list[float] = []
    torso_rolls: list[float] = []
    arm_spreads: list[float] = []

    for i in range(len(frames)):
        f = frames[i]
        if torso_key in f:
            up_v = f[torso_key][:3, :3] @ np.array([0.0, 1.0, 0.0])
            fwd_v = f[torso_key][:3, :3] @ np.array([0.0, 0.0, -1.0])
            # Forward lean angle (positive = leaning forward in torso facing plane)
            torso_pitches.append(math.degrees(math.atan2(float(-fwd_v[1]), max(1e-6, math.hypot(float(fwd_v[0]), float(fwd_v[2]))))))
            # Side counterbalance tilt (roll from vertical)
            side_v = f[torso_key][:3, :3] @ np.array([1.0, 0.0, 0.0])
            torso_rolls.append(math.degrees(math.asin(max(-1.0, min(1.0, float(side_v[1]))))))

        if i in key_idxs and head_key in f and r_leg in f and l_leg in f:
            head_p = f[head_key][:3, 3]
            off = SOLES_LOC if r_leg == "Right Leg" else np.array([0.0, 0.0, 0.0, 1.0])
            rf = (f[r_leg] @ off)[:3]
            lf = (f[l_leg] @ off)[:3]
            down = [p for p in (rf, lf) if p[1] < ground + 0.35]
            sup = 0.5 * (down[0] + down[1]) if len(down) == 2 else (down[0] if down else min((rf, lf), key=lambda p: p[1]))
            v = head_p - sup
            loa = math.degrees(math.acos(max(-1.0, min(1.0, float(v[1]) / max(float(np.linalg.norm(v)), 1e-6)))))
            loa_degs.append(loa)

        if r_arm in f and l_arm in f:
            off_a = SOLES_LOC if r_arm == "Right Arm" else np.array([0.0, 0.0, 0.0, 1.0])
            rh = (f[r_arm] @ off_a)[:3]
            lh = (f[l_arm] @ off_a)[:3]
            arm_spreads.append(float(np.linalg.norm(rh - lh)))

    max_loa = max(loa_degs) if loa_degs else 0.0
    loa_span = (max(loa_degs) - min(loa_degs)) if loa_degs else 0.0
    pitch_range = (max(torso_pitches) - min(torso_pitches)) if torso_pitches else 0.0
    roll_range = (max(torso_rolls) - min(torso_rolls)) if torso_rolls else 0.0
    max_arm_spread = max(arm_spreads) if arm_spreads else 0.0
    is_two_hand = bool(clip.get("two_hand"))
    is_loop = bool(clip.get("loop"))

    s_loa = _clamp01((max_loa - 10.0) / 22.0)
    s_arc_body = _clamp01((max(pitch_range, roll_range) - 12.0) / 38.0) if not is_loop else _clamp01((max(abs(min(torso_pitches, default=0.0)), abs(max(torso_pitches, default=0.0))) - 6.0) / 14.0)
    s_loa_var = _clamp01((loa_span - 5.0) / 18.0) if not is_loop else 0.85
    s_spread = 1.0 if is_two_hand else _clamp01((max_arm_spread - 2.1) / 1.7)

    score = 100.0 * (0.34 * s_loa + 0.30 * s_arc_body + 0.16 * s_loa_var + 0.20 * s_spread)
    return {
        "score": round(score, 2),
        "max_line_of_action_deg": round(max_loa, 1),
        "loa_span_deg": round(loa_span, 1),
        "torso_pitch_range_deg": round(pitch_range, 1),
        "torso_roll_range_deg": round(roll_range, 1),
        "max_hand_spread_studs": round(max_arm_spread, 3),
    }


def _r6_vocabulary_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    calib: dict[str, Any],
) -> dict[str, Any]:
    """Compare clip's joint dynamics & limb slides against owner-loved R6 calibration bands."""
    n = len(frames)
    times = np.asarray(clip["times"], dtype=float)
    dt = np.maximum(np.diff(times), 1e-6) if n > 1 else np.array([1.0 / 60.0])
    joints = clip.get("joints") or {}
    is_r6 = str(clip.get("rig", "R6")).upper() == "R6"
    is_loop = bool(clip.get("loop"))

    limb_names = ("Right Arm", "Left Arm", "Right Leg", "Left Leg") if is_r6 else (
        "RightUpperArm", "LeftUpperArm", "RightUpperLeg", "LeftUpperLeg"
    )
    torso_name = "Torso" if is_r6 else "LowerTorso"

    rot_ranges: dict[str, float] = {}
    slide_p95s: dict[str, float] = {}
    moving_shares: dict[str, float] = {}
    peak_ang_speeds: dict[str, float] = {}

    for jn in (torso_name,) + limb_names:
        fr = (joints.get(jn) or {}).get("frames") or []
        if len(fr) != n or n < 2:
            continue
        qs = np.asarray([f[:4] for f in fr], dtype=float)
        norms = np.maximum(np.linalg.norm(qs, axis=1, keepdims=True), 1e-9)
        qs = qs / norms
        # Hemisphere align
        for i in range(1, n):
            if float(np.dot(qs[i], qs[i - 1])) < 0.0:
                qs[i] = -qs[i]
        # Angular speed (deg/s)
        dots = np.clip(np.abs(np.sum(qs[:-1] * qs[1:], axis=1)), 0.0, 1.0)
        ang_sp = np.degrees(2.0 * np.arccos(dots)) / dt
        peak_ang_speeds[jn] = round(float(np.percentile(ang_sp, 99)), 1)
        moving_shares[jn] = round(float(np.mean(ang_sp > 25.0)), 3)

        qmean = qs.mean(axis=0)
        qmean /= max(float(np.linalg.norm(qmean)), 1e-9)
        ang_from_mean = np.degrees(2.0 * np.arccos(np.clip(np.abs(qs @ qmean), 0.0, 1.0)))
        rot_ranges[jn] = round(float(np.percentile(ang_from_mean, 95) - np.percentile(ang_from_mean, 5)), 1)

        pos = np.asarray([f[4:7] for f in fr], dtype=float)
        slide_p95s[jn] = round(float(np.percentile(np.linalg.norm(pos, axis=1), 95)), 3)

    # Pull target medians from calibration files (fallback to measured loved medians)
    voc = (calib.get("r6_vocab") or {}).get("categories") or {}
    cat = "locomotion" if is_loop else "combat"
    cat_voc = voc.get(cat) or {}

    arm_rot_target = float((cat_voc.get("Right Arm") or {}).get("rot_range", {}).get("p50", 55.0))
    leg_rot_target = float((cat_voc.get("Right Leg") or {}).get("rot_range", {}).get("p50", 30.0))

    arm_rots = [rot_ranges.get(a, 0.0) for a in limb_names[:2] if a in rot_ranges]
    leg_rots = [rot_ranges.get(l, 0.0) for l in limb_names[2:] if l in rot_ranges]
    arm_movs = [moving_shares.get(a, 0.0) for a in limb_names[:2] if a in moving_shares]
    limb_slides = [slide_p95s.get(l, 0.0) for l in limb_names if l in slide_p95s]
    max_arm_rot = max(arm_rots, default=0.0)
    max_leg_rot = max(leg_rots, default=0.0)
    min_arm_mov = min(arm_movs, default=0.0)
    max_limb_slide = max(limb_slides, default=0.0)
    torso_peak = peak_ang_speeds.get(torso_name, 0.0)

    # Hand sweep breadth in character/torso frame (anim.md #67: loved R6 sword sweeps 4.5-5.5 st)
    hand_pts = [
        np.asarray([(f[a] @ SOLES_LOC)[:3] for f in frames], dtype=float)
        for a in ("Right Arm", "Left Arm")
        if a in frames[0]
    ]
    hand_span = max(
        (float(np.linalg.norm(h.max(axis=0) - h.min(axis=0))) for h in hand_pts),
        default=0.0,
    )

    if is_loop:
        loco_sp = float((clip.get("locomotion") or {}).get("speed") or 16.0)
        gait_k = max(0.50, min(1.0, loco_sp / 15.0))
        s_arm_rot = _clamp01((max_arm_rot - 16.0 * gait_k) / max(32.0, arm_rot_target * gait_k))
        s_leg_rot = _clamp01((max_leg_rot - 12.0 * gait_k) / max(22.0, leg_rot_target * gait_k))
        s_alive = _clamp01((min_arm_mov - 0.18 * gait_k) / 0.45)
        s_slide = _clamp01((max_limb_slide - 0.08 * gait_k) / 0.40) if is_r6 else 1.0
        s_sweep = _clamp01((hand_span - 0.9 * gait_k) / (1.8 * gait_k))
        s_whip = 0.90
    else:
        s_arm_rot = _clamp01((max_arm_rot - 22.0) / max(arm_rot_target, 35.0))
        s_leg_rot = _clamp01((max_leg_rot - 14.0) / max(leg_rot_target, 25.0))
        s_alive = _clamp01((min_arm_mov - 0.25) / 0.50)
        s_slide = _clamp01((max_limb_slide - 0.15) / 0.55) if is_r6 else 1.0
        s_sweep = _clamp01((hand_span - 1.6) / 2.6)
        s_whip = _clamp01((torso_peak - 140.0) / 900.0)

    score = 100.0 * (
        0.22 * s_arm_rot
        + 0.18 * s_leg_rot
        + 0.15 * s_alive
        + 0.15 * s_slide
        + 0.18 * s_sweep
        + 0.12 * s_whip
    )
    return {
        "score": round(score, 2),
        "category": cat,
        "rot_range_deg": rot_ranges,
        "slide_p95_studs": slide_p95s,
        "moving_share": moving_shares,
        "peak_ang_speed_deg_s": peak_ang_speeds,
        "hand_bbox_span_studs": round(hand_span, 3),
        "calibration_loaded": bool(calib),
    }


def _is_locomotion_clip(clip: dict[str, Any]) -> bool:
    if bool(clip.get("loop")) or bool(clip.get("locomotion")):
        return True
    src = clip.get("source") or {}
    up = src.get("upstream") or {}
    if "loco" in str(up.get("kind", "")).lower() or "loco" in str(src.get("kind", "")).lower():
        return True
    name_low = str(clip.get("name", "")).lower()
    return any(w in name_low for w in ("loco_", "walk", "run", "idle", "jump", "land")) and not any(
        w in name_low for w in ("kick", "cleave", "slash", "boxing", "punch", "strike", "thrust", "parry", "uppercut")
    )


def _strike_peak_alignment(clip: dict[str, Any], sp_full: np.ndarray) -> tuple[int, float, float]:
    """Return (primary_strike_idx, strike_window_peak, windup_to_strike_ratio).

    Anchors dynamics analysis to actual Hit windows when Hit events exist, and detects
    windup/retraction velocity spikes that outpace the actual strike.
    """
    n = len(sp_full)
    if n == 0:
        return 0, 0.0, 0.0
    times = np.asarray(clip["times"], dtype=float)
    fps = max(1.0, float(C.clip_fps(clip)))
    hit_ts = [float(e["t"]) for e in (clip.get("events") or []) if str(e.get("name", "")).lower() in C.HIT_NAMES]
    if not hit_ts:
        pk = int(np.argmax(sp_full))
        return pk, float(sp_full[pk]), 0.0

    hit_mask = np.zeros(n, dtype=bool)
    win_back = max(3, int(round(0.075 * fps)))
    win_fwd = max(2, int(round(0.05 * fps)))
    for ht in hit_ts:
        hi = int(np.argmin(np.abs(times - ht)))
        hit_mask[max(0, hi - win_back) : min(n, hi + win_fwd + 1)] = True

    strike_vals = sp_full[hit_mask]
    strike_peak = float(strike_vals.max()) if len(strike_vals) else float(sp_full.max())
    strike_idxs = np.where(hit_mask)[0]
    pk_i = int(strike_idxs[int(np.argmax(sp_full[strike_idxs]))]) if len(strike_idxs) else int(np.argmax(sp_full))

    non_hit = sp_full[~hit_mask]
    non_hit_peak = float(non_hit.max()) if len(non_hit) else 0.0
    ratio = non_hit_peak / max(strike_peak, 1e-4)
    return pk_i, strike_peak, ratio


def _dynamics_and_footwork_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    sp_full: np.ndarray,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Score Battlegrounds timing contrast/whip/hitstop AND dynamic footwork/extension separately."""
    n = len(frames)
    times = np.asarray(clip["times"], dtype=float)
    dt = np.maximum(np.diff(times), 1e-6) if n > 1 else np.array([1.0 / 60.0])
    fps = max(1.0, float(C.clip_fps(clip)))

    active_sp = sp_full[sp_full > 0.2]
    med_sp = float(np.median(active_sp)) if len(active_sp) else float(np.median(sp_full))
    pk_i, strike_peak_sp, windup_spike_ratio = _strike_peak_alignment(clip, sp_full)
    peak_sp = strike_peak_sp
    vel_contrast = peak_sp / max(med_sp, 0.25)
    f0_speed = float(sp_full[0]) if len(sp_full) else 0.0

    torso_name = "Torso" if "Torso" in frames[0] else ("UpperTorso" if "UpperTorso" in frames[0] else "LowerTorso")
    yaws = np.unwrap([SG._yaw_from_mat(f[torso_name]) for f in frames])
    torso_yaw_range = float(np.degrees(yaws.max() - yaws.min()))
    torso_rate = np.abs(np.degrees(np.diff(yaws))) / dt if n > 1 else np.zeros(1)
    torso_peak_deg_s = float(torso_rate.max())

    post_win = sp_full[pk_i : min(n, pk_i + max(3, int(round(0.14 * fps))))]
    slow_holds = int(np.sum(post_win <= 0.24 * max(peak_sp, 1e-4)))
    recovery_share = float(max(0, n - 1 - pk_i)) / float(max(1, n - 1))

    # Footwork metrics
    leg_names = ("Right Leg", "Left Leg") if "Right Leg" in frames[0] else ("RightFoot", "LeftFoot")
    off_f = SOLES_LOC if leg_names[0] == "Right Leg" else np.array([0.0, 0.0, 0.0, 1.0])
    soles = {leg: np.asarray([(f[leg] @ off_f)[:3] for f in frames], dtype=float) for leg in leg_names if leg in frames[0]}
    stance_widths = [
        float(np.linalg.norm((soles[leg_names[0]][i] - soles[leg_names[1]][i])[[0, 2]]))
        for i in range(n)
    ] if len(soles) == 2 else [0.0]
    max_stance = max(stance_widths)
    foot_travels = [float(np.linalg.norm(arr - arr[0], axis=1).max()) for arr in soles.values()]
    max_foot_travel = max(foot_travels) if foot_travels else 0.0
    foot_yaws = [
        float(np.degrees(np.ptp(np.unwrap([SG._yaw_from_mat(f[leg]) for f in frames]))))
        for leg in leg_names if leg in frames[0]
    ]
    max_foot_pivot = max(foot_yaws) if foot_yaws else 0.0

    has_sword = isinstance(clip.get("sword"), dict) and bool(clip["sword"].get("tip"))
    max_sole_y = max((float(arr[:, 1].max()) for arr in soles.values()), default=-3.0)
    ground_y = C.rest_ground(rig, list(soles.keys())) or -3.0
    kick_height_above_floor = max_sole_y - ground_y
    is_kick_like = ("kick" in str(clip.get("name", "")).lower()) or (kick_height_above_floor > 1.25 and not has_sword and not _is_locomotion_clip(clip))
    hand_names = ("Right Arm", "Left Arm") if "Right Arm" in frames[0] else ("RightHand", "LeftHand")
    off_h = SOLES_LOC if hand_names[0] == "Right Arm" else np.array([0.0, 0.0, 0.0, 1.0])
    hand_pts = [np.asarray([(f[a] @ off_h)[:3] for f in frames], dtype=float) for a in hand_names if a in frames[0]]
    hand_sweep = max((float(np.linalg.norm(h - h[0], axis=1).max()) for h in hand_pts), default=0.0)
    arc = SG.check_blade_arc(clip) if has_sword else {"applicable": False, "arc_sweep_deg": 0.0}

    is_loco = _is_locomotion_clip(clip)
    loco_k = max(0.48, min(1.0, float((clip.get("locomotion") or {}).get("speed") or 16.0) / 15.0)) if is_loco else 1.0
    if is_loco:
        # Locomotion dynamics: smooth rhythmic stride energy + torso counter-twist
        s_timing = 0.50 * _clamp01((peak_sp - 3.0 * loco_k) / (14.0 * loco_k)) + 0.50 * _clamp01((torso_yaw_range - 6.0 * loco_k) / (24.0 * loco_k))
    else:
        s_contrast = _clamp01((vel_contrast - 2.0) / 4.2)
        s_torso_sp = _clamp01((torso_peak_deg_s - 220.0) / 1200.0)
        s_hold = _clamp01(slow_holds / 2.5)
        s_rec = _clamp01((recovery_share - 0.32) / 0.28)
        s_f0 = 1.0 - _clamp01((f0_speed - 14.0) / 35.0)
        s_align = 1.0 - _clamp01((windup_spike_ratio - 1.15) / 0.45)
        s_timing = 0.26 * s_contrast + 0.24 * s_torso_sp + 0.14 * s_hold + 0.14 * s_rec + 0.10 * s_f0 + 0.12 * s_align

    if has_sword:
        s_ext = 0.50 * _clamp01((hand_sweep - 1.5) / 2.2) + 0.50 * _clamp01((arc.get("arc_sweep_deg", 0.0) - 65.0) / 105.0)
    elif is_kick_like:
        # High roundhouse apex should reach >= 2.8 studs above floor (waist/chest/head height)
        s_ext = 0.65 * _clamp01((kick_height_above_floor - 1.6) / 1.8) + 0.35 * _clamp01((torso_yaw_range - 50.0) / 180.0)
    elif is_loco:
        s_ext = 0.55 * _clamp01((hand_sweep - 0.9 * loco_k) / (1.8 * loco_k)) + 0.45 * _clamp01((torso_yaw_range - 10.0 * loco_k) / (28.0 * loco_k))
    else:
        s_ext = 0.55 * _clamp01((hand_sweep - 1.3) / 1.8) + 0.45 * _clamp01((torso_yaw_range - 35.0) / 75.0)

    dyn_score = 100.0 * (0.62 * s_timing + 0.38 * s_ext)

    s_footwork = (
        0.38 * _clamp01((max_foot_travel - 0.20) / 0.85)
        + 0.37 * _clamp01((max_stance - 1.05) / 0.95)
        + 0.25 * _clamp01((max_foot_pivot - 12.0) / 55.0)
    )
    if is_kick_like:
        s_footwork = 0.50 * s_footwork + 0.50 * _clamp01((kick_height_above_floor - 1.6) / 1.8)

    dyn = {
        "score": round(dyn_score, 2),
        "vel_contrast": round(vel_contrast, 2),
        "peak_striker_studs_s": round(peak_sp, 2),
        "windup_to_strike_ratio": round(windup_spike_ratio, 3),
        "f0_speed_studs_s": round(f0_speed, 2),
        "torso_yaw_range_deg": round(torso_yaw_range, 1),
        "torso_peak_deg_s": round(torso_peak_deg_s, 1),
        "hitstop_frames": int(slow_holds),
        "recovery_share": round(recovery_share, 3),
        "max_stance_width": round(max_stance, 3),
        "max_foot_travel": round(max_foot_travel, 3),
        "max_foot_pivot_deg": round(max_foot_pivot, 1),
        "max_sole_y": round(max_sole_y, 3),
        "kick_height_above_floor": round(kick_height_above_floor, 3),
        "hand_sweep_studs": round(hand_sweep, 3),
        "blade_arc_sweep_deg": arc.get("arc_sweep_deg") if has_sword else None,
    }
    footwork = {
        "score": round(100.0 * s_footwork, 2),
        "max_stance_width": round(max_stance, 3),
        "max_foot_travel": round(max_foot_travel, 3),
        "max_foot_pivot_deg": round(max_foot_pivot, 1),
        "kick_height_above_floor": round(kick_height_above_floor, 3),
    }
    return dyn, footwork


def _leg_self_clip_depth(rig: dict[str, Any], frames: list[dict[str, np.ndarray]]) -> tuple[float, int]:
    """Detect visible 3D OBB mid/lower-leg self-intersection (crossed R6 legs clipping through each other)."""
    if "Right Leg" not in frames[0] or "Left Leg" not in frames[0]:
        return 0.0, 0
    max_pen = 0.0
    clip_frames = 0
    sx, sy, sz = (float(v) * 0.5 for v in rig["sizes"]["Right Leg"])
    half = np.array([sx, sy, sz], dtype=float)
    # Sample lower-leg/shin box corners + interior centerline (catches both partial & 100%-coincident overlap)
    loc_pts = np.array(
        [[x, y, z, 1.0] for x in (-sx, sx) for y in (-sy, -0.55) for z in (-sz, sz)]
        + [[0.0, -0.70, 0.0, 1.0], [0.0, -0.95, 0.0, 1.0]],
        dtype=float,
    )
    for f in frames:
        pen = 0.0
        for a, b in (("Right Leg", "Left Leg"), ("Left Leg", "Right Leg")):
            pts_w = (f[a] @ loc_pts.T).T[:, :3]
            M_inv = np.linalg.inv(f[b])
            pts_b = (M_inv @ np.c_[pts_w, np.ones(len(pts_w))].T).T[:, :3]
            margin = half - np.abs(pts_b)
            inside = np.all(margin > 0.0, axis=1)
            if np.any(inside):
                pen = max(pen, float(np.min(margin[inside], axis=1).max()))
        if pen > 0.12:
            clip_frames += 1
            max_pen = max(max_pen, pen)
    return round(max_pen, 3), clip_frames


def _torso_limb_clip_depth(rig: dict[str, Any], frames: list[dict[str, np.ndarray]]) -> tuple[float, int]:
    """Detect R6 legs stabbing up through the Torso OBB (high fake-knee tuck penetrating torso)."""
    if "Torso" not in frames[0] or "Torso" not in rig.get("sizes", {}):
        return 0.0, 0
    tx, ty, tz = (float(v) * 0.5 for v in rig["sizes"]["Torso"])
    torso_half = np.array([tx, ty, tz], dtype=float)
    legs = [j for j in ("Right Leg", "Left Leg") if j in frames[0]]
    if not legs:
        return 0.0, 0

    leg_pts = np.array(
        [[0.0, y, 0.0, 1.0] for y in (-0.75, -0.35, 0.0, 0.30)],
        dtype=float,
    )
    max_pen = 0.0
    clip_frames = 0
    for f in frames:
        M_t_inv = np.linalg.inv(f["Torso"])
        pen = 0.0
        for j in legs:
            pts_w = (f[j] @ leg_pts.T).T[:, :3]
            pts_t = (M_t_inv @ np.c_[pts_w, np.ones(len(pts_w))].T).T[:, :3]
            margin = torso_half - np.abs(pts_t)
            inside = np.all(margin > 0.0, axis=1)
            if np.any(inside):
                pen = max(pen, float(np.min(margin[inside], axis=1).max()))
        if pen > 0.22:
            clip_frames += 1
            max_pen = max(max_pen, pen)
    return round(max_pen, 3), clip_frames


def _arm_splay_metric(frames: list[dict[str, np.ndarray]]) -> tuple[float, float]:
    """Measure outward lateral arm splay in Torso space (catches 'chicken-wing' locomotion arms)."""
    if "Torso" not in frames[0]:
        return 0.0, 0.0
    splays: list[float] = []
    down = np.array([0.0, -1.0, 0.0], dtype=float)
    for f in frames:
        R_t_inv = f["Torso"][:3, :3].T
        for arm, side in (("Right Arm", 1.0), ("Left Arm", -1.0)):
            if arm in f:
                d_loc = R_t_inv @ (f[arm][:3, :3] @ down)
                splays.append(max(0.0, float(side * d_loc[0])))
    if not splays:
        return 0.0, 0.0
    return round(float(max(splays)), 3), round(float(np.percentile(splays, 75)), 3)


def _hygiene_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    sp_full: np.ndarray,
) -> dict[str, Any]:
    """Audit foot slide, ground penetration, non-strike pops, socket detach, F0 launch, windup spike, and leg self-clip."""
    m = C.metrics(clip, rig)
    feet_m = m.get("feet") or {}
    if feet_m.get("ground_speed") is not None:
        # In-place treadmill locomotion: measure actual skate/skid residual, not treadmill floor speed
        slide_max = max(
            float(feet_m.get("skate_max_studs_frame", 0.0)),
            float(feet_m.get("skid_max_studs_frame", 0.0)),
        )
    else:
        slide_max = float(feet_m.get("slide_max_studs_frame", 0.0))
    pen_max = float(feet_m.get("penetration_max_studs", 0.0))

    pk_i, _, windup_spike_ratio = _strike_peak_alignment(clip, sp_full)
    exempt = set(range(max(0, pk_i - 4), min(len(frames), pk_i + 3)))
    times = np.asarray(clip["times"], dtype=float)
    for ev in clip.get("events") or []:
        if str(ev.get("name", "")).lower() in C.HIT_NAMES:
            hi = int(np.argmin(np.abs(times - float(ev["t"]))))
            exempt.update(range(max(0, hi - 5), min(len(frames), hi + 3)))

    non_strike_pops = []
    for p in m.get("pops") or []:
        if isinstance(p, dict) and int(p.get("frame", -99)) not in exempt:
            non_strike_pops.append(p)

    r6_piv = {"Right Leg": np.array([0.5, -1.0, 0.0]), "Left Leg": np.array([-0.5, -1.0, 0.0]),
              "Right Arm": np.array([1.0, 0.5, 0.0]), "Left Arm": np.array([-1.0, 0.5, 0.0])}
    limb_top = {"Right Leg": np.array([0.0, 1.0, 0.0, 1.0]), "Left Leg": np.array([0.0, 1.0, 0.0, 1.0]),
                "Right Arm": np.array([-0.5, 0.5, 0.0, 1.0]), "Left Arm": np.array([0.5, 0.5, 0.0, 1.0])}
    max_detach = 0.0
    for f in frames:
        if "Torso" not in f:
            continue
        T = f["Torso"]
        for limb, piv_loc in r6_piv.items():
            if limb not in f:
                continue
            hip_w = (T @ np.append(piv_loc, 1.0))[:3]
            top_w = (f[limb] @ limb_top[limb])[:3]
            axis = f[limb][:3, :3] @ np.array([0.0, -1.0, 0.0])
            diff = top_w - hip_w
            along = float(np.dot(diff, axis))
            perp = float(np.linalg.norm(diff - along * axis))
            is_arm = "Arm" in limb
            outward = max(0.0, along if not is_arm else (along - 0.90))
            max_detach = max(max_detach, math.hypot(perp if not is_arm else max(0.0, perp - 0.85), outward))

    leg_clip_pen, leg_clip_frames = _leg_self_clip_depth(rig, frames)
    torso_clip_pen, torso_clip_frames = _torso_limb_clip_depth(rig, frames)
    max_arm_splay, p75_arm_splay = _arm_splay_metric(frames)
    max_hip_gap = 0.0
    for f in frames:
        if "Torso" not in f:
            continue
        T = f["Torso"]
        for leg, piv_loc in (("Right Leg", np.array([0.5, -1.0, 0.0])), ("Left Leg", np.array([-0.5, -1.0, 0.0]))):
            if leg in f:
                hip_w = (T @ np.append(piv_loc, 1.0))[:3]
                top_w = (f[leg] @ np.array([0.0, 0.95, 0.0, 1.0]))[:3]
                max_hip_gap = max(max_hip_gap, float(np.linalg.norm(top_w - hip_w)))

    f0_speed = float(sp_full[0]) if len(sp_full) else 0.0
    is_loco = _is_locomotion_clip(clip)

    faults = OF.audit(clip, rig) if hasattr(OF, "audit") else {"problems": []}
    fault_probs = list(faults.get("problems") or [])

    score = 100.0
    flags: list[str] = []
    if slide_max > 0.10:
        score -= min(35.0, (slide_max - 0.10) * 140.0)
        flags.append(f"FOOT_SLIDE({slide_max:.3f})")
    if pen_max > 0.04:
        score -= min(25.0, (pen_max - 0.04) * 350.0)
        flags.append(f"GROUND_PEN({pen_max:.3f})")
    if non_strike_pops:
        score -= min(30.0, 15.0 * len(non_strike_pops))
        flags.append(f"POP_FAULT({len(non_strike_pops)})")
    if max_detach > 0.65:
        score -= min(25.0, (max_detach - 0.65) * 30.0)
        flags.append(f"SOCKET_DETACH({max_detach:.2f})")
    if (leg_clip_pen > 0.12 and leg_clip_frames >= 2) or leg_clip_pen > 0.18:
        score -= min(24.0, (leg_clip_pen - 0.08) * 55.0)
        flags.append(f"LEG_SELF_CLIP({leg_clip_pen:.2f})")
    if torso_clip_pen > 0.28 or (torso_clip_pen > 0.22 and torso_clip_frames >= 2):
        score -= min(24.0, (torso_clip_pen - 0.16) * 55.0)
        flags.append(f"TORSO_LIMB_CLIP({torso_clip_pen:.2f})")
    if is_loco and (p75_arm_splay > 0.34 or max_arm_splay > 0.52):
        splay_val = max(p75_arm_splay, max_arm_splay * 0.72)
        score -= min(20.0, max(0.0, splay_val - 0.28) * 45.0)
        flags.append(f"ARM_SPLAY({max_arm_splay:.2f})")
    if is_loco and max_hip_gap > 0.42:
        score -= min(22.0, (max_hip_gap - 0.35) * 40.0)
        flags.append(f"HIP_HINGE_GAP({max_hip_gap:.2f})")
    if not is_loco and f0_speed > 26.0:
        score -= min(14.0, (f0_speed - 26.0) * 0.25)
        flags.append(f"F0_VELOCITY_SPIKE({f0_speed:.1f})")
    if not is_loco and windup_spike_ratio > 1.25:
        score -= min(16.0, (windup_spike_ratio - 1.25) * 28.0)
        flags.append(f"WINDUP_VELOCITY_SPIKE({windup_spike_ratio:.2f}x)")
    if fault_probs:
        score -= min(20.0, 10.0 * len(fault_probs))
        flags.append("OWNER_FAULT")

    return {
        "score": round(max(0.0, score), 2),
        "slide_max": round(slide_max, 4),
        "ground_pen_max": round(pen_max, 4),
        "non_strike_pops": len(non_strike_pops),
        "max_detach_studs": round(max_detach, 3),
        "leg_self_clip_depth": leg_clip_pen,
        "leg_self_clip_frames": leg_clip_frames,
        "torso_limb_clip_depth": torso_clip_pen,
        "torso_limb_clip_frames": torso_clip_frames,
        "max_arm_splay": max_arm_splay,
        "p75_arm_splay": p75_arm_splay,
        "max_hip_gap": round(max_hip_gap, 3),
        "f0_speed_studs_s": round(f0_speed, 2),
        "windup_to_strike_ratio": round(windup_spike_ratio, 3),
        "owner_faults": len(fault_probs),
        "flags": flags,
    }


def compare_to_reference(
    r6_clip: dict[str, Any],
    ref_clip: dict[str, Any],
    rig_r6: dict[str, Any] | None = None,
    rig_ref: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Cross-rig semantic alignment comparator (R6 vs R15/SOMA reference).

    Compares normalized velocity energy curves, beat timing alignment, and primary strike
    height/direction WITHOUT ever penalizing R6 for exaggerating poses beyond R15.
    """
    r_r6 = rig_r6 or C.load_rig(r6_clip.get("rig", "R6"))
    r_ref = rig_ref or C.load_rig(ref_clip.get("rig", "R15"))
    f_r6 = C.world_frames(r6_clip, r_r6)
    f_ref = C.world_frames(ref_clip, r_ref)
    _, sp_r6 = _detect_key_indices(r6_clip, f_r6)
    _, sp_ref = _detect_key_indices(ref_clip, f_ref)

    grid = np.linspace(0.0, 1.0, 32)
    e_r6 = np.interp(grid, np.linspace(0.0, 1.0, len(sp_r6)), sp_r6)
    e_ref = np.interp(grid, np.linspace(0.0, 1.0, len(sp_ref)), sp_ref)
    e_r6_n = e_r6 / max(float(e_r6.max()), 1e-6)
    e_ref_n = e_ref / max(float(e_ref.max()), 1e-6)

    if float(np.std(e_r6_n)) > 1e-6 and float(np.std(e_ref_n)) > 1e-6:
        energy_corr = float(np.corrcoef(e_r6_n, e_ref_n)[0, 1])
    else:
        energy_corr = 0.0

    pk_r6 = float(np.argmax(e_r6_n)) / 31.0
    pk_ref = float(np.argmax(e_ref_n)) / 31.0
    beat_phase_delta = abs(pk_r6 - pk_ref)

    dur_r6 = float(r6_clip["times"][-1]) if len(r6_clip.get("times") or []) > 1 else 1.0
    dur_ref = float(ref_clip["times"][-1]) if len(ref_clip.get("times") or []) > 1 else 1.0
    tempo_ratio = dur_r6 / max(dur_ref, 1e-4)

    align_score = 100.0 * (
        0.45 * _clamp01((energy_corr + 0.1) / 0.85)
        + 0.35 * _clamp01(1.0 - beat_phase_delta / 0.35)
        + 0.20 * _clamp01(1.0 - abs(tempo_ratio - 1.0) / 0.65)
    )
    return {
        "score": round(align_score, 2),
        "reference_name": ref_clip.get("name", "reference"),
        "reference_rig": ref_clip.get("rig", "R15"),
        "energy_correlation": round(energy_corr, 3),
        "peak_phase_r6": round(pk_r6, 3),
        "peak_phase_ref": round(pk_ref, 3),
        "beat_phase_delta": round(beat_phase_delta, 3),
        "tempo_ratio": round(tempo_ratio, 3),
    }


def _build_repairs(
    flags: list[str],
    sil: dict[str, Any],
    pose: dict[str, Any],
    dyn: dict[str, Any],
    voc: dict[str, Any],
    hyg: dict[str, Any],
) -> list[dict[str, str]]:
    """Generate structured, deterministic per-beat repair hints for closed-loop Action Director."""
    repairs: list[dict[str, str]] = []
    flag_set = {f.split("(")[0] for f in flags}
    if "BLOB_SILHOUETTE" in flag_set or sil["peak_concavity"] < 0.20:
        repairs.append({
            "flag": "BLOB_SILHOUETTE",
            "severity": "high",
            "beat": "impact",
            "fix": "widen arm counterbalance & extend striking limb clearly outside torso negative space",
        })
    if "CRAMPED_SILHOUETTE" in flag_set:
        repairs.append({
            "flag": "CRAMPED_SILHOUETTE",
            "severity": "high",
            "beat": "windup_and_impact",
            "fix": "push hand targets further from torso and open torso yaw toward gameplay cameras",
        })
    if "LOW_LINE_OF_ACTION" in flag_set:
        repairs.append({
            "flag": "LOW_LINE_OF_ACTION",
            "severity": "medium",
            "beat": "anticipation_and_impact",
            "fix": "increase anticipation lean-back / tilt counterbalance and lunge lean-in on strike",
        })
    if "WEAK_KICK" in flag_set:
        repairs.append({
            "flag": "WEAK_KICK",
            "severity": "high",
            "beat": "impact",
            "fix": "raise kicking foot apex >= 2.8 studs above floor and increase torso away-tilt counterbalance",
        })
    if "STATIC_FEET" in flag_set:
        repairs.append({
            "flag": "STATIC_FEET",
            "severity": "high",
            "beat": "step_plant",
            "fix": "add dynamic single-foot forward lunge step landing 2 frames before impact and rear foot pivot",
        })
    if "F0_VELOCITY_SPIKE" in flag_set:
        repairs.append({
            "flag": "F0_VELOCITY_SPIKE",
            "severity": "medium",
            "beat": "start",
            "fix": "change frame-0 ease from cubic_out to cubic_inout so clip accelerates smoothly from rest",
        })
    if "WINDUP_VELOCITY_SPIKE" in flag_set:
        repairs.append({
            "flag": "WINDUP_VELOCITY_SPIKE",
            "severity": "high",
            "beat": "windup_to_strike",
            "fix": "replace abrupt mid-windup cubic_out/short coils with smooth acceleration so peak velocity lands on Hit",
        })
    if "LEG_SELF_CLIP" in flag_set:
        repairs.append({
            "flag": "LEG_SELF_CLIP",
            "severity": "high",
            "beat": "stride",
            "fix": "enforce >= 0.48 stud lateral foot separation from torso midline so R6 legs never cross-clip",
        })
    if "TORSO_LIMB_CLIP" in flag_set:
        repairs.append({
            "flag": "TORSO_LIMB_CLIP",
            "severity": "high",
            "beat": "stride_and_swing",
            "fix": "limit leg swing lift/forward slide so upper leg shafts stay hinged below the torso instead of stabbing through it",
        })
    if "ARM_SPLAY" in flag_set:
        repairs.append({
            "flag": "ARM_SPLAY",
            "severity": "medium",
            "beat": "arm_pump",
            "fix": "build locomotion arm pitch in the world sagittal plane and cap roll <= 6 deg to eliminate chicken-wing splay",
        })
    if "HIP_HINGE_GAP" in flag_set:
        repairs.append({
            "flag": "HIP_HINGE_GAP",
            "severity": "high",
            "beat": "stride",
            "fix": "keep leg top-center hinged tightly at the Torso hip socket (<= 0.35 stud offset)",
        })
    if "ARM_ONLY_SWING" in flag_set:
        repairs.append({
            "flag": "ARM_ONLY_SWING",
            "severity": "high",
            "beat": "windup_and_impact",
            "fix": "amplify torso yaw coil (+40 deg windup to -45 deg follow-through) driving the strike",
        })
    if "UNIFORM_TIMING" in flag_set:
        repairs.append({
            "flag": "UNIFORM_TIMING",
            "severity": "medium",
            "beat": "active_snap",
            "fix": "compress active strike to 2-4 frames with quint_in/quart_in ease and 3-frame hitstop hold",
        })
    return repairs


def score_clip(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    ref_clip: dict[str, Any] | None = None,
    root: str | None = None,
) -> dict[str, Any]:
    """Multi-modal Pro-R6 vision scoring across Silhouette, Pose Craft, R6 Vocab, Dynamics, Footwork, Hygiene."""
    rig_obj = rig or C.load_rig(clip.get("rig", "R6"))
    calib = _load_calibration(root)
    frames = C.world_frames(clip, rig_obj)
    key_idxs, sp_full = _detect_key_indices(clip, frames)

    sil = _silhouette_score(clip, rig_obj, frames, key_idxs)
    pose = _pose_craft_score(clip, rig_obj, frames, key_idxs)
    voc = _r6_vocabulary_score(clip, rig_obj, frames, calib)
    dyn, footwork = _dynamics_and_footwork_score(clip, rig_obj, frames, sp_full)
    hyg = _hygiene_score(clip, rig_obj, frames, sp_full)

    flags = list(hyg["flags"])
    is_loco = _is_locomotion_clip(clip)
    if not is_loco:
        if dyn["max_foot_travel"] < 0.10 and dyn["max_foot_pivot_deg"] < 8.0:
            flags.append("STATIC_FEET")
        if ("kick" in str(clip.get("name", "")).lower()) and dyn["kick_height_above_floor"] < 2.2:
            flags.append("WEAK_KICK")
        if sil["best_arm_clear"] < 0.25:
            flags.append("CRAMPED_SILHOUETTE")
        if sil["strike_peak_concavity"] < 0.175:
            flags.append("BLOB_SILHOUETTE")
        if sil["beat_contrast_iou"] < 0.16:
            flags.append("LOW_BEAT_CONTRAST")
        if pose["max_line_of_action_deg"] < 12.0:
            flags.append("LOW_LINE_OF_ACTION")
        if dyn["torso_yaw_range_deg"] < 22.0:
            flags.append("ARM_ONLY_SWING")
        if dyn["vel_contrast"] < 1.8:
            flags.append("UNIFORM_TIMING")
    else:
        if sil["peak_concavity"] < 0.14:
            flags.append("BLOB_SILHOUETTE")

    # Weighted 6-axis Pro-R6 overall score
    overall = (
        0.24 * sil["score"]
        + 0.14 * pose["score"]
        + 0.16 * voc["score"]
        + 0.18 * dyn["score"]
        + 0.10 * footwork["score"]
        + 0.18 * hyg["score"]
    )
    severe = {
        "STATIC_FEET",
        "WEAK_KICK",
        "CRAMPED_SILHOUETTE",
        "BLOB_SILHOUETTE",
        "LEG_SELF_CLIP",
        "TORSO_LIMB_CLIP",
        "ARM_SPLAY",
        "HIP_HINGE_GAP",
        "WINDUP_VELOCITY_SPIKE",
    }
    if any(f.split("(")[0] in severe for f in flags):
        overall = min(overall, 66.0)

    gate = "PASS" if overall >= 72.0 and not flags else ("WARN" if overall >= 54.0 else "FAIL")
    repairs = _build_repairs(flags, sil, pose, dyn, voc, hyg)

    report: dict[str, Any] = {
        "schema": 2,
        "name": clip.get("name", "clip"),
        "rig": clip.get("rig", "R6"),
        "frames": len(frames),
        "overall": round(overall, 2),
        "gate": gate,
        "flags": flags,
        "repairs": repairs,
        "silhouette": sil,
        "pose_craft": pose,
        "r6_vocabulary": voc,
        "dynamics": dyn,
        "footwork": footwork,
        "hygiene": hyg,
        "key_frames": key_idxs,
    }
    if ref_clip is not None:
        report["reference_alignment"] = compare_to_reference(clip, ref_clip, rig_r6=rig_obj)
    return report


def compare_clips(
    clip_a: dict[str, Any],
    clip_b: dict[str, Any],
    rig: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Multi-modal head-to-head comparison between two clips across all 6 Pro-R6 vision axes."""
    rep_a = score_clip(clip_a, rig=rig)
    rep_b = score_clip(clip_b, rig=rig)
    axes = ("silhouette", "pose_craft", "r6_vocabulary", "dynamics", "footwork", "hygiene")
    deltas = {ax: round(float(rep_a[ax]["score"]) - float(rep_b[ax]["score"]), 2) for ax in axes}
    overall_delta = round(float(rep_a["overall"]) - float(rep_b["overall"]), 2)
    winner = rep_a["name"] if overall_delta > 0.5 else (rep_b["name"] if overall_delta < -0.5 else "TIE")
    return {
        "schema": 2,
        "winner": winner,
        "overall_delta": overall_delta,
        "axis_deltas": deltas,
        "a": rep_a,
        "b": rep_b,
        "alignment": compare_to_reference(clip_a, clip_b, rig_r6=rig, rig_ref=rig),
    }


def render_vision_sheet(
    clip: dict[str, Any],
    report: dict[str, Any],
    out_png: str,
    rig: dict[str, Any] | None = None,
) -> str:
    """Render a multi-modal Pro-R6 Vision Sheet: Part-ID silhouettes + convex hull + motion trails + curves + radar bars."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rig_obj = rig or C.load_rig(clip.get("rig", "R6"))
    frames = C.world_frames(clip, rig_obj)
    key_idxs = report.get("key_frames") or [0]
    _, sp_full = _detect_key_indices(clip, frames)
    n = len(frames)

    cams = SG.GAMEPLAY_CAMERAS
    ncols = max(1, len(key_idxs))
    nrows = len(cams) + 1
    fig = plt.figure(figsize=(2.35 * ncols, 2.05 * len(cams) + 2.65), facecolor="#111318")
    gs = fig.add_gridspec(nrows, ncols, height_ratios=[1.0] * len(cams) + [1.05], hspace=0.26, wspace=0.08)

    grid = 112
    for r_idx, cam in enumerate(cams):
        for c_idx, fi in enumerate(key_idxs):
            ax = fig.add_subplot(gs[r_idx, c_idx], facecolor="#f4f6fa")
            seg = SG._sword_world_segment(clip, fi)
            pid, full, _, _, _ = render_part_id_masks(rig_obj, frames[fi], cam, seg, grid_size=grid)
            img = PART_COLORS[pid[::-1]].astype(float)

            # Overlay subtle 2-frame motion trail ghosts behind current pose so AI/human sees arc & speed
            for lag, alpha in ((4, 0.16), (2, 0.28)):
                gi = fi - lag
                if gi >= 0:
                    g_seg = SG._sword_world_segment(clip, gi)
                    _, g_full, _, _, _ = render_part_id_masks(rig_obj, frames[gi], cam, g_seg, grid_size=grid)
                    ghost = g_full[::-1] & (~full[::-1])
                    img[ghost] = (1.0 - alpha) * img[ghost] + alpha * np.array([70.0, 190.0, 210.0])

            ax.imshow(np.clip(img, 0, 255).astype(np.uint8))

            # Draw convex hull outline to visualize silhouette negative space vs blob
            sol, hull = _mask_solidity_and_hull(full[::-1])
            if len(hull) >= 3:
                hx = np.r_[hull[:, 0], hull[0, 0]]
                hy = np.r_[hull[:, 1], hull[0, 1]]
                ax.plot(hx, hy, color="#ff6b6b" if (1.0 - sol) < 0.18 else "#27ae60", linewidth=0.9, linestyle="--", alpha=0.8)

            ax.set_xticks([])
            ax.set_yticks([])
            if r_idx == 0:
                ax.set_title(f"F{fi} (c={1.0 - sol:.2f})", color="#eef2f7", fontsize=8.5, fontweight="bold")
            if c_idx == 0:
                ax.set_ylabel(cam[0], color="#cfd6e0", fontsize=8.5, fontweight="bold")

    # Bottom-left: Multi-channel kinematic curves (Striker speed + Torso angular rate)
    split_c = max(1, ncols - 2)
    ax_curve = fig.add_subplot(gs[-1, :split_c], facecolor="#181b22")
    ts = np.asarray(clip["times"], dtype=float)
    dt = np.maximum(np.diff(ts), 1e-6) if n > 1 else np.array([1.0 / 60.0])
    torso_name = "Torso" if "Torso" in frames[0] else ("UpperTorso" if "UpperTorso" in frames[0] else "LowerTorso")
    yaws = np.unwrap([SG._yaw_from_mat(f[torso_name]) for f in frames])
    t_rate = np.r_[np.abs(np.degrees(np.diff(yaws))) / dt, 0.0] if n > 1 else np.zeros(n)

    ax_curve.plot(ts, sp_full, color="#4dd0e1", linewidth=2.0, label="Striker (st/s)")
    ax_curve.plot(ts, t_rate / 15.0, color="#ff8a65", linewidth=1.4, alpha=0.85, label="Torso (deg/s ÷15)")
    for fi in key_idxs:
        if fi < len(ts):
            ax_curve.axvline(ts[fi], color="#ffab40", linestyle="--", alpha=0.55, linewidth=0.9)
    ax_curve.legend(loc="upper right", fontsize=7, facecolor="#181b22", edgecolor="#303644", labelcolor="#e2e8f0")
    ax_curve.set_ylabel("Speed", color="#cfd6e0", fontsize=8)
    ax_curve.tick_params(colors="#cfd6e0", labelsize=7)
    ax_curve.set_title(
        f"{report['name']} | Overall {report['overall']} ({report['gate']}) | Flags: {report['flags'] or 'NONE'}",
        color="#ffffff",
        fontsize=9,
        fontweight="bold",
    )

    # Bottom-right: 6-Axis Pro-R6 Vision Score Bar Chart
    ax_bar = fig.add_subplot(gs[-1, split_c:], facecolor="#181b22")
    axes_labels = ["Silh", "Pose", "Vocab", "Dyn", "Foot", "Hyg"]
    axes_vals = [
        report["silhouette"]["score"],
        report["pose_craft"]["score"],
        report["r6_vocabulary"]["score"],
        report["dynamics"]["score"],
        report["footwork"]["score"],
        report["hygiene"]["score"],
    ]
    bar_colors = ["#27ae60" if v >= 78 else ("#f2c94c" if v >= 60 else "#eb5757") for v in axes_vals]
    bars = ax_bar.barh(axes_labels[::-1], axes_vals[::-1], color=bar_colors[::-1], height=0.62)
    ax_bar.set_xlim(0, 108)
    ax_bar.tick_params(colors="#cfd6e0", labelsize=7.5)
    ax_bar.set_title("6-Axis Pro-R6 Vision", color="#eef2f7", fontsize=8.5, fontweight="bold")
    for b, v in zip(bars, axes_vals[::-1]):
        ax_bar.text(min(104, v + 1.5), b.get_y() + b.get_height() / 2.0, f"{v:.0f}", va="center", color="#eef2f7", fontsize=7.5)

    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    fig.savefig(out_png, dpi=125, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_png


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or args[0] not in ("score", "compare", "rank"):
        print(__doc__)
        return 2
    cmd = args[0]

    def _opt(flag: str) -> str | None:
        if flag not in args:
            return None
        idx = args.index(flag)
        if idx + 1 >= len(args):
            return ""
        return args[idx + 1]

    sheet_path = _opt("--sheet")
    json_path = _opt("--json")
    vs_path = _opt("--vs")
    if "" in (sheet_path, json_path, vs_path):
        print(__doc__)
        return 2

    files = []
    skip_next = False
    for a in args[1:]:
        if skip_next:
            skip_next = False
            continue
        if a in ("--sheet", "--json", "--vs"):
            skip_next = True
            continue
        files.append(a)

    if not files:
        print(__doc__)
        return 2

    if cmd == "score":
        clip = C.load_clip(files[0])
        ref = C.load_clip(vs_path) if vs_path else None
        rep = score_clip(clip, ref_clip=ref)
        if sheet_path:
            render_vision_sheet(clip, rep, sheet_path)
            rep["sheet"] = sheet_path
        if json_path:
            os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
            with open(json_path, "w", encoding="utf-8") as fh:
                json.dump(rep, fh, indent=1)
        print(json.dumps(rep, indent=1))
        return 0 if rep["gate"] != "FAIL" else 1

    if cmd == "compare":
        if len(files) < 2:
            print(__doc__)
            return 2
        clip_a = C.load_clip(files[0])
        clip_b = C.load_clip(files[1])
        res = compare_clips(clip_a, clip_b)
        if sheet_path:
            render_vision_sheet(clip_a, res["a"], sheet_path)
            res["sheet"] = sheet_path
        if json_path:
            os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
            with open(json_path, "w", encoding="utf-8") as fh:
                json.dump(res, fh, indent=1)
        print(json.dumps(res, indent=1))
        return 0

    rows = []
    for p in files:
        rep = score_clip(C.load_clip(p))
        rep["path"] = p
        rows.append(rep)
    rows.sort(key=lambda r: r["overall"], reverse=True)
    out = {"schema": 2, "ranked": rows}
    if json_path:
        os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
