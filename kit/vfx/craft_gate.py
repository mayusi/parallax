"""craft_gate.py — Visual Craft Gate v2 for Parallax VFX (Creative Director v4).

Inspects both recorded frames (frame-0 background-subtracted — works on Night AND Daylight with
zero external reference files) and preset/mesh geometry to catch visual craft defects that global
contrast checks miss:

  Rendered-frame checks:
  1. `hard_rect_edge`            — raw rectangular cards, unmasked Bayer boxes, square water tanks
                                   (area >= 1.5%, bbox fill >= 0.86, straight axis-aligned perimeter >= 0.55)
  2. `opaque_smooth_blob`        — opaque turquoise haze eggs, flat plastic balloons
                                   (area >= 3.0%, bbox fill >= 0.72, interior local_std < 9.0, lum_bands <= 2)
  3. `beat_evolution` &          — static / frozen-card VFX (`motion_energy < 0.0035`, or consecutive
     `vfx_static`                  showcase beats stagnant with mask IoU >= 0.82 and mean_diff < 8.0)
  4. `floating_island_check`     — disconnected opaque floating pieces on non-explosion categories
                                   (`spatial_fold`, `mesh_aura`, `dissolve_stealth`; respects `duel` 2-point hops)

  Preset / mesh geometry checks (v2):
  5. `seq_flatness_check`        — cloth `seq` PCA planarity (`lambda_min / lambda_max < 0.035` on >= 25% of
                                   vertical frames with `bbox_height >= 0.8` studs; allows flat floor-collapse)
  6. `mesh_actor_puncture_check` — body-draping cloth `seq` penetration inside Booth actor torso/head capsule
                                   (`r < 0.55`, `y in [1.2, 4.8]`) on `combat`/`duel` stages
  7. `palette_clash_check`       — `light` / emissive hue clash vs primary mesh/particle hues (e.g. bright
                                   orange/amber light under cool purple/indigo stealth/curse preset)
  8. `dissolve_alignment_check`  — `silhouette`-masked dissolve anchor Y (`[1.8, 3.6]`) and vertical height
                                   (`[3.6, 6.8]`) alignment to the 5.2-stud actor envelope on `combat`/`duel`

Usage:
  python kit/vfx/craft_gate.py --preset <preset.json> --frames <dir> [--view hero] [--fps 24] [--out <report.json>]
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import sys
from typing import Any

import numpy as np
from PIL import Image
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import look_gate as LG  # noqa: E402

EVAL_SIZE = (320, 180)
FG_DIFF_THRESH = 18.0
FG_STRONG_THRESH = 28.0

# Thresholds calibrated against vault checks.json + Creative Director v3 blueprint
HARD_RECT_MIN_AREA_FRAC = 0.015
HARD_RECT_MIN_FILL = 0.86
HARD_RECT_MIN_STRAIGHT = 0.55

OPAQUE_BLOB_MIN_AREA_FRAC = 0.030
OPAQUE_BLOB_MIN_FILL = 0.72
OPAQUE_BLOB_MAX_DETAIL = 9.0
OPAQUE_BLOB_MAX_BANDS = 2

MIN_MOTION_ENERGY = 0.0035
STAGNANT_BEAT_IOU = 0.82
STAGNANT_BEAT_MEAN_DIFF = 8.0
ANIM_DYNAMICS_MIN_CONTRAST = 1.80

FLOATING_CHECK_CATEGORIES = ("spatial_fold", "mesh_aura", "dissolve_stealth")
FLOATING_ISLAND_MIN_AREA_FRAC = 0.015
FLOATING_ISLAND_GAP_FRAC = 0.12

# v2 Preset / Mesh Geometry Craft Thresholds (Creative Director v4)
SEQ_FLATNESS_MIN_HEIGHT = 0.8
SEQ_FLATNESS_MIN_PLANARITY = 0.035
SEQ_FLATNESS_MAX_FLAT_FRAC = 0.25

ACTOR_CORE_RADIUS = 0.55
ACTOR_CORE_Y_MIN = 1.2
ACTOR_CORE_Y_MAX = 4.8
ACTOR_CENTER_TOL = 1.5

DISSOLVE_Y_MIN = 1.8
DISSOLVE_Y_MAX = 3.6
DISSOLVE_H_MIN = 3.6
DISSOLVE_H_MAX = 6.8

PALETTE_CLASH_EXEMPT_CATEGORIES = ("prism_refraction", "optical_refraction")
STEALTH_CURSE_CATEGORIES = ("dissolve_stealth", "stealth_dissolve", "curse_debuff")

LUM_BANDS = [(0.0, 90.0), (90.0, 150.0), (150.0, 200.0), (200.0, 235.0), (235.0, 256.0)]


def _collect_frames(frames_dir: str, view: str) -> list[tuple[int, str]]:
    if not frames_dir or not os.path.isdir(frames_dir):
        return []
    pat = re.compile(rf"^{re.escape(view)}_(\d+)\.(png|jpg|jpeg)$", re.IGNORECASE)
    found: list[tuple[int, str]] = []
    for path in sorted(glob.glob(os.path.join(frames_dir, f"{view}_*.*"))):
        m = pat.match(os.path.basename(path))
        if m:
            found.append((int(m.group(1)), path))
    found.sort(key=lambda item: item[0])
    return found


def _local_std(lum: np.ndarray, size: int = 7) -> np.ndarray:
    m = ndimage.uniform_filter(lum, size)
    return np.sqrt(np.clip(ndimage.uniform_filter(lum * lum, size) - m * m, 0.0, None))


def _touches_many_borders(mask: np.ndarray) -> bool:
    """True when a mask touches >= 3 of the 4 image frame borders (e.g. full-screen fog/sky grade, not a card)."""
    h, w = mask.shape
    hits = int(mask[0, :].any()) + int(mask[h - 1, :].any()) + int(mask[:, 0].any()) + int(mask[:, w - 1].any())
    return hits >= 3


def _straight_axis_perimeter_fraction(comp: np.ndarray, y0: int, y1: int, x0: int, x1: int) -> float:
    """Fraction of component boundary pixels belonging to long straight horizontal or vertical edge runs."""
    sub = comp[y0 : y1 + 1, x0 : x1 + 1]
    bh, bw = sub.shape
    eroded = ndimage.binary_erosion(sub, border_value=0)
    perim = sub & (~eroded)
    total = int(perim.sum())
    if total < 8:
        return 0.0

    min_h_run = max(6, int(round(0.25 * bw)))
    min_v_run = max(6, int(round(0.25 * bh)))
    straight = np.zeros_like(perim, dtype=bool)

    # Mark pixels in long horizontal perimeter runs
    for r in range(bh):
        row = perim[r]
        if int(row.sum()) < min_h_run:
            continue
        run_start = -1
        for c in range(bw + 1):
            if c < bw and row[c]:
                if run_start < 0:
                    run_start = c
            elif run_start >= 0:
                if c - run_start >= min_h_run:
                    straight[r, run_start:c] = True
                run_start = -1

    # Mark pixels in long vertical perimeter runs
    for c in range(bw):
        col = perim[:, c]
        if int(col.sum()) < min_v_run:
            continue
        run_start = -1
        for r in range(bh + 1):
            if r < bh and col[r]:
                if run_start < 0:
                    run_start = r
            elif run_start >= 0:
                if r - run_start >= min_v_run:
                    straight[run_start:r, c] = True
                run_start = -1

    return float(straight.sum()) / float(total)


def _fg_mask(rgb: np.ndarray, base_rgb: np.ndarray, thresh: float = FG_DIFF_THRESH) -> np.ndarray:
    return np.abs(rgb - base_rgb).max(axis=2) > thresh


def _uniqueness_brief(preset: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(preset, dict):
        return {}
    for box_key in ("meta", "director"):
        box = preset.get(box_key)
        if isinstance(box, dict) and isinstance(box.get("uniqueness_brief"), dict):
            return box["uniqueness_brief"]
    ub = preset.get("uniqueness_brief")
    return ub if isinstance(ub, dict) else {}


def _sample_active_frames(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any],
    max_samples: int = 16,
) -> list[tuple[float, np.ndarray, np.ndarray]]:
    """Return up to `max_samples` active non-flash (t, rgb, fg_mask) tuples."""
    if len(frame_arrays) < 2:
        return []
    base_rgb = frame_arrays[0][1]
    flash_windows = LG._impact_flash_windows(preset) if isinstance(preset, dict) else []
    active: list[tuple[float, np.ndarray, np.ndarray]] = []
    for t, rgb in frame_arrays[1:]:
        if flash_windows and LG._in_windows(t, flash_windows):
            continue
        fg = _fg_mask(rgb, base_rgb)
        if float(fg.mean()) >= 0.008:
            active.append((t, rgb, fg))
    if len(active) <= max_samples:
        return active
    idxs = np.linspace(0, len(active) - 1, max_samples, dtype=int)
    return [active[int(i)] for i in idxs]


def check_hard_rect_edge(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any],
) -> tuple[bool, list[str], dict[str, Any]]:
    """Catch raw rectangular cards, unmasked Bayer boxes, and square floating water tiles.

    Exempts intentional VHS/RGB reality-slicing presets declaring
    `meta.uniqueness_brief.value_strategy == 'rgb_chromatic'` or `rhythm_mode == 'digital_glitch'`.
    """
    ub = _uniqueness_brief(preset)
    val_strat = str(ub.get("value_strategy") or "").strip().lower()
    rhythm = str(ub.get("rhythm_mode") or "").strip().lower()
    if val_strat == "rgb_chromatic" or rhythm == "digital_glitch":
        return True, [], {
            "skipped": True,
            "exempt_reason": "intentional_rgb_chromatic_or_digital_glitch",
            "frames_checked": 0,
            "hard_rect_score": 0.0,
            "max_bbox_fill": 0.0,
            "max_straight_frac": 0.0,
        }

    samples = _sample_active_frames(frame_arrays, preset)
    if not samples:
        return True, [], {"frames_checked": 0, "hard_rect_score": 0.0, "max_bbox_fill": 0.0, "max_straight_frac": 0.0}

    problems: list[str] = []
    worst_score = 0.0
    worst_fill = 0.0
    worst_straight = 0.0

    for t, _rgb, fg in samples:
        h, w = fg.shape
        frame_area = float(h * w)
        cleaned = ndimage.binary_opening(fg, iterations=1)
        lab, n = ndimage.label(cleaned)
        for cid in range(1, n + 1):
            comp = lab == cid
            area = int(comp.sum())
            area_frac = area / frame_area
            if area_frac < HARD_RECT_MIN_AREA_FRAC or _touches_many_borders(comp):
                continue
            ys, xs = np.nonzero(comp)
            y0, y1, x0, x1 = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())
            bh, bw = y1 - y0 + 1, x1 - x0 + 1
            if bh < 12 or bw < 12:
                continue
            bbox_fill = float(area) / float(bh * bw)
            straight_frac = _straight_axis_perimeter_fraction(comp, y0, y1, x0, x1)
            score = bbox_fill * straight_frac
            if score > worst_score:
                worst_score = score
                worst_fill = bbox_fill
                worst_straight = straight_frac
            if bbox_fill >= HARD_RECT_MIN_FILL and straight_frac >= HARD_RECT_MIN_STRAIGHT:
                problems.append(
                    f"hard rectangular card/box edge at t={t:.2f}s "
                    f"(area={area_frac:.3f}, fill={bbox_fill:.2f} >= {HARD_RECT_MIN_FILL}, "
                    f"straight_edge={straight_frac:.2f} >= {HARD_RECT_MIN_STRAIGHT})"
                )
                break
        if len(problems) >= 3:
            break

    return (
        len(problems) == 0,
        problems,
        {
            "frames_checked": len(samples),
            "hard_rect_score": round(worst_score, 4),
            "max_bbox_fill": round(worst_fill, 4),
            "max_straight_frac": round(worst_straight, 4),
        },
    )


def check_opaque_smooth_blob(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any],
) -> tuple[bool, list[str], dict[str, Any]]:
    """Catch opaque haze eggs and smooth untextured balloon blobs (high fill + low interior detail + <=2 lum bands).

    Respects `meta.uniqueness_brief.value_strategy == 'negative_space_void'`: exempts deliberate pitch-black
    singularity orbs (`interior_mean_lum < 26.0`) while still flagging bright/midtone opaque eggs.
    """
    samples = _sample_active_frames(frame_arrays, preset)
    if not samples:
        return True, [], {"frames_checked": 0, "max_fill": 0.0, "min_detail": None, "min_lum_bands": None}

    ub = _uniqueness_brief(preset)
    is_void_strategy = str(ub.get("value_strategy") or "").strip().lower() == "negative_space_void"
    void_exempted = 0

    problems: list[str] = []
    max_fill = 0.0
    min_detail: float | None = None
    min_bands: int | None = None

    for t, rgb, fg in samples:
        h, w = fg.shape
        frame_area = float(h * w)
        lum = rgb.mean(axis=2)
        lstd = _local_std(lum, size=7)
        cleaned = ndimage.binary_closing(fg, iterations=1)
        lab, n = ndimage.label(cleaned)
        for cid in range(1, n + 1):
            comp = lab == cid
            area = int(comp.sum())
            area_frac = area / frame_area
            if area_frac < OPAQUE_BLOB_MIN_AREA_FRAC or _touches_many_borders(comp):
                continue
            ys, xs = np.nonzero(comp)
            y0, y1, x0, x1 = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())
            bh, bw = y1 - y0 + 1, x1 - x0 + 1
            if bh < 16 or bw < 16:
                continue
            bbox_fill = float(area) / float(bh * bw)
            interior = ndimage.binary_erosion(comp, iterations=2)
            sample_mask = interior if int(interior.sum()) >= 36 else comp
            detail = float(lstd[sample_mask].mean())
            vals = lum[sample_mask]
            mean_lum = float(vals.mean())
            bands = sum(1 for lo, hi in LUM_BANDS if float(((vals >= lo) & (vals < hi)).mean()) >= 0.04)

            if is_void_strategy and mean_lum < 26.0:
                void_exempted += 1
                continue

            max_fill = max(max_fill, bbox_fill)
            min_detail = detail if min_detail is None else min(min_detail, detail)
            min_bands = bands if min_bands is None else min(min_bands, bands)

            if bbox_fill >= OPAQUE_BLOB_MIN_FILL and detail < OPAQUE_BLOB_MAX_DETAIL and bands <= OPAQUE_BLOB_MAX_BANDS:
                problems.append(
                    f"opaque smooth blob/egg at t={t:.2f}s "
                    f"(area={area_frac:.3f}, fill={bbox_fill:.2f} >= {OPAQUE_BLOB_MIN_FILL}, "
                    f"detail={detail:.2f} < {OPAQUE_BLOB_MAX_DETAIL}, lum_bands={bands} <= {OPAQUE_BLOB_MAX_BANDS})"
                )
                break
        if len(problems) >= 3:
            break

    return (
        len(problems) == 0,
        problems,
        {
            "frames_checked": len(samples),
            "max_fill": round(max_fill, 4),
            "min_detail": round(min_detail, 2) if min_detail is not None else None,
            "min_lum_bands": min_bands,
            "void_singularity_exempted": void_exempted,
        },
    )


def check_beat_evolution(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any],
) -> tuple[bool, list[str], dict[str, Any]]:
    """Enforce motion_energy >= 0.0035 (checks.json vfx-static) and beat-to-beat visual evolution across 20/45/70/90%."""
    if len(frame_arrays) < 4:
        return True, [], {"motion_energy": None, "beat_pairs": [], "max_beat_iou": 0.0, "min_beat_diff": None}

    base_rgb = frame_arrays[0][1]
    # Compute motion_energy across active frames (skipping trailing empty cooldown frames)
    active_indices = [i for i in range(1, len(frame_arrays)) if float(_fg_mask(frame_arrays[i][1], base_rgb).mean()) >= 0.004]
    if not active_indices:
        active_indices = list(range(1, len(frame_arrays)))
    lo_i = max(1, active_indices[0])
    hi_i = min(len(frame_arrays) - 1, active_indices[-1])
    deltas = [
        float(np.abs(frame_arrays[i][1] - frame_arrays[i - 1][1]).mean()) / 255.0
        for i in range(lo_i, hi_i + 1)
    ]
    motion_energy = float(np.mean(deltas)) if deltas else 0.0

    # Sample 4 showcase beats at 20%, 45%, 70%, 90%
    n = len(frame_arrays)
    beat_fracs = (0.20, 0.45, 0.70, 0.90)
    beat_idxs = [max(1, min(n - 1, int(round(f * (n - 1))))) for f in beat_fracs]
    beat_pairs: list[dict[str, Any]] = []
    stagnant_pairs = 0
    active_pairs = 0
    max_iou = 0.0
    min_diff: float | None = None

    for a_i, b_i in zip(beat_idxs, beat_idxs[1:]):
        if a_i == b_i:
            continue
        ta, rgba = frame_arrays[a_i]
        tb, rgbb = frame_arrays[b_i]
        ma = _fg_mask(rgba, base_rgb)
        mb = _fg_mask(rgbb, base_rgb)
        union = int((ma | mb).sum())
        inter = int((ma & mb).sum())
        iou = float(inter) / float(union) if union > 0 else 0.0
        mean_diff = float(np.abs(rgba - rgbb).mean())
        beat_pairs.append({
            "t_a": round(ta, 2),
            "t_b": round(tb, 2),
            "mask_iou": round(iou, 4),
            "mean_diff": round(mean_diff, 2),
        })
        if union >= 32:
            active_pairs += 1
            max_iou = max(max_iou, iou)
            min_diff = mean_diff if min_diff is None else min(min_diff, mean_diff)
            if iou >= STAGNANT_BEAT_IOU and mean_diff < STAGNANT_BEAT_MEAN_DIFF:
                stagnant_pairs += 1

    problems: list[str] = []
    if motion_energy < MIN_MOTION_ENERGY:
        problems.append(
            f"vfx-static: low motion energy across active frames ({motion_energy:.5f} < {MIN_MOTION_ENERGY}; "
            "effect reads static instead of flowing)"
        )
    if active_pairs >= 2 and stagnant_pairs == active_pairs:
        problems.append(
            f"stagnant beat evolution: all {active_pairs} active beat transitions stayed frozen "
            f"(max_iou={max_iou:.2f} >= {STAGNANT_BEAT_IOU}, min_diff={min_diff:.2f} < {STAGNANT_BEAT_MEAN_DIFF})"
        )

    return (
        len(problems) == 0,
        problems,
        {
            "motion_energy": round(motion_energy, 5),
            "beat_pairs": beat_pairs,
            "max_beat_iou": round(max_iou, 4),
            "min_beat_diff": round(min_diff, 2) if min_diff is not None else None,
        },
    )


def check_floating_islands(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any],
) -> tuple[bool, list[str], list[str], dict[str, Any]]:
    """On spatial_fold / mesh_aura / dissolve_stealth, detect disconnected opaque islands separated from the subject."""
    cat = str(preset.get("vfx_category") or "").strip().lower() if isinstance(preset, dict) else ""
    if cat not in FLOATING_CHECK_CATEGORIES:
        return True, [], [], {"skipped": True, "vfx_category": cat or None, "max_disconnected": 0}

    booth = preset.get("booth") if isinstance(preset, dict) else None
    stage = str((booth or {}).get("stage") or "clean").strip().lower() if isinstance(booth, dict) else "clean"
    max_allowed_clusters = 2 if stage == "duel" else 1

    samples = _sample_active_frames(frame_arrays, preset, max_samples=12)
    if not samples:
        return True, [], [], {"frames_checked": 0, "max_disconnected": 0, "stage": stage}

    warnings: list[str] = []
    max_clusters = 0

    for t, rgb, _fg in samples:
        strong = _fg_mask(rgb, frame_arrays[0][1], thresh=FG_STRONG_THRESH)
        h, w = strong.shape
        frame_area = float(h * w)
        gap_px = max(6, int(round(FLOATING_ISLAND_GAP_FRAC * w)))
        # Dilate by half the gap threshold so elements within gap_px count as connected
        merged = ndimage.binary_dilation(strong, iterations=max(1, gap_px // 4))
        lab, n = ndimage.label(merged)
        big_clusters: list[tuple[int, int, int, int, int]] = []
        for cid in range(1, n + 1):
            c_raw = strong & (lab == cid)
            area = int(c_raw.sum())
            if area / frame_area >= FLOATING_ISLAND_MIN_AREA_FRAC and not _touches_many_borders(c_raw):
                ys, xs = np.nonzero(c_raw)
                big_clusters.append((area, int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())))
        max_clusters = max(max_clusters, len(big_clusters))
        if len(big_clusters) > max_allowed_clusters:
            # Verify pairwise bounding-box gap exceeds gap_px
            big_clusters.sort(reverse=True)
            _, ax0, ax1, ay0, ay1 = big_clusters[0]
            for _, bx0, bx1, by0, by1 in big_clusters[max_allowed_clusters:]:
                dx = max(0, bx0 - ax1, ax0 - bx1)
                dy = max(0, by0 - ay1, ay0 - by1)
                if math.hypot(dx, dy) > gap_px:
                    warnings.append(
                        f"floating disconnected island at t={t:.2f}s ({len(big_clusters)} separate clusters > {max_allowed_clusters} allowed on stage='{stage}')"
                    )
                    break
        if len(warnings) >= 3:
            break

    # Non-blocking warning for mild cases; keeps strict awareness in craft_report.json
    return (
        True,
        [],
        warnings,
        {
            "frames_checked": len(samples),
            "stage": stage,
            "max_allowed_clusters": max_allowed_clusters,
            "max_disconnected": max_clusters,
        },
    )


# ------------------------------------------------------------------ v2 Preset & Mesh Geometry Checks (Creative Director v4)
def _is_keys(v: Any) -> bool:
    return (
        isinstance(v, list)
        and len(v) > 0
        and isinstance(v[0], list)
        and len(v[0]) == 2
        and isinstance(v[0][0], (int, float))
        and not isinstance(v[0][0], bool)
    )


def _max_scalar(v: Any, default: float = 1.0) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if isinstance(v, list):
        if _is_keys(v):
            vals = [_max_scalar(kp[1], default) for kp in v]
            return max(vals) if vals else default
        nums = [float(x) for x in v if isinstance(x, (int, float)) and not isinstance(x, bool)]
        return max(nums) if nums else default
    if isinstance(v, dict):
        vals = [_max_scalar(v[k], default) for k in ("from", "to") if k in v]
        return max(vals) if vals else default
    return default


def _scale_vec3(v: Any, default: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> tuple[float, float, float]:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        s = abs(float(v))
        return (s, s, s)
    if isinstance(v, list):
        if _is_keys(v):
            vecs = [_scale_vec3(kp[1], default) for kp in v]
            return (
                max(x[0] for x in vecs),
                max(x[1] for x in vecs),
                max(x[2] for x in vecs),
            )
        if len(v) >= 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v[:3]):
            return (abs(float(v[0])), abs(float(v[1])), abs(float(v[2])))
        if len(v) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
            return (abs(float(v[0])), abs(float(v[1])), abs(float(v[0])))
    if isinstance(v, dict):
        vecs = [_scale_vec3(v[k], default) for k in ("from", "to") if k in v]
        if vecs:
            return (
                max(x[0] for x in vecs),
                max(x[1] for x in vecs),
                max(x[2] for x in vecs),
            )
    return default


def _resolve_point(pt: Any, points_map: dict[str, Any] | None) -> tuple[float, float, float]:
    if isinstance(pt, str) and isinstance(points_map, dict):
        pt = points_map.get(pt)
    if isinstance(pt, list) and len(pt) >= 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in pt[:3]):
        return (float(pt[0]), float(pt[1]), float(pt[2]))
    return (0.0, 0.0, 0.0)


def _resolve_colors(c: Any, palette: dict[str, Any] | None) -> list[tuple[float, float, float]]:
    if c is None:
        return []
    if isinstance(c, str):
        val = (palette or {}).get(c)
        return _resolve_colors(val, palette) if val is not None else []
    if isinstance(c, list):
        if _is_keys(c):
            out: list[tuple[float, float, float]] = []
            for kp in c:
                out.extend(_resolve_colors(kp[1], palette))
            return out
        if len(c) == 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in c):
            return [(float(c[0]), float(c[1]), float(c[2]))]
    return []


def _rgb_to_hsv_deg(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    r, g, b = [max(0.0, min(1.0, x / 255.0)) for x in rgb]
    mx, mn = max(r, g, b), min(r, g, b)
    df = mx - mn
    if df <= 1e-9:
        h = 0.0
    elif mx == r:
        h = (60.0 * ((g - b) / df) + 360.0) % 360.0
    elif mx == g:
        h = (60.0 * ((b - r) / df) + 120.0) % 360.0
    else:
        h = (60.0 * ((r - g) / df) + 240.0) % 360.0
    s = 0.0 if mx <= 1e-9 else df / mx
    return h, s, mx


def _hue_distance(h1: float, h2: float) -> float:
    d = abs(h1 - h2) % 360.0
    return min(d, 360.0 - d)


def _load_seq_doc(seq_name: str, effects_dir: str | None = None, seq_loader: Any = None) -> dict[str, Any] | None:
    if not isinstance(seq_name, str) or not seq_name:
        return None
    if seq_loader is not None:
        return seq_loader(seq_name)
    base = effects_dir or os.path.join("assets", "effects")
    cand = seq_name if (os.path.isfile(seq_name) and seq_name.endswith(".json")) else os.path.join(base, "seq", f"{seq_name}.json")
    try:
        with open(cand, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _load_tex_spec(tex_key: str, textures_dir: str | None = None, tex_loader: Any = None) -> dict[str, Any] | None:
    if not isinstance(tex_key, str) or not tex_key:
        return None
    if tex_loader is not None:
        return tex_loader(tex_key)
    base = textures_dir or os.path.join("assets", "textures")
    cand = os.path.join(base, f"{tex_key}.json")
    try:
        with open(cand, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _is_cloth_seq(seq_name: str, seq_doc: dict[str, Any] | None) -> bool:
    sn_l = str(seq_name or "").lower()
    if "cloth" in sn_l:
        return True
    if isinstance(seq_doc, dict):
        if str(seq_doc.get("recipe") or "").lower() == "cloth" or str(seq_doc.get("sim") or "").lower() == "cloth":
            return True
        args = seq_doc.get("args") if isinstance(seq_doc.get("args"), dict) else {}
        if "pin" in args and "stiff" not in args:
            return True
    return False


def _seq_world_scale(layer: dict[str, Any], seq_doc: dict[str, Any] | None) -> tuple[float, float, float]:
    if "scale" in layer and layer["scale"] is not None:
        return _scale_vec3(layer["scale"])
    args = seq_doc.get("args") if isinstance(seq_doc, dict) and isinstance(seq_doc.get("args"), dict) else {}
    sz = args.get("size")
    if isinstance(sz, list) and sz and all(isinstance(x, (int, float)) for x in sz):
        m = float(max(sz))
        return (m, m, m)
    return (1.0, 1.0, 1.0)


def check_seq_flatness(
    preset: dict[str, Any],
    effects_dir: str | None = None,
    seq_loader: Any = None,
    peel_only: bool = False,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify cloth `seq` assets have true 3D curvature (PCA planarity) on vertical active frames.

    Fails if active vertical cloth frames (bbox_height >= 0.8 studs) flatten to a stiff rigid card
    (planarity = lambda_min / lambda_max < 0.035 on >= 25% of vertical frames).
    Intentional flat floor-collapse frames (bbox_height < 0.8 studs) are exempt.
    """
    layers = [l for l in ((preset or {}).get("layers") or []) if isinstance(l, dict)]
    problems: list[str] = []
    details: list[dict[str, Any]] = []
    worst_flat_frac = 0.0

    for l in layers:
        if l.get("kind") != "mesh" or l.get("shape") != "seq":
            continue
        params = l.get("params") if isinstance(l.get("params"), dict) else {}
        seq_name = params.get("seq") or l.get("seq")
        if not isinstance(seq_name, str) or not seq_name:
            continue
        sd = _load_seq_doc(seq_name, effects_dir=effects_dir, seq_loader=seq_loader)
        if not _is_cloth_seq(seq_name, sd):
            continue
        args = sd.get("args") if isinstance(sd, dict) and isinstance(sd.get("args"), dict) else {}
        if peel_only and "peel" not in seq_name.lower() and args.get("peel") is None:
            continue
        frames = (sd or {}).get("frames")
        if not isinstance(frames, list) or not frames:
            continue

        sx, sy, sz = _seq_world_scale(l, sd)
        scale_arr = np.array([sx, sy, sz], dtype=np.float64)
        vert_plans: list[float] = []
        flat_vert = 0
        floor_collapse_frames = 0

        for fr in frames:
            if not isinstance(fr, list) or len(fr) < 12:
                continue
            n_verts = len(fr) // 3
            pts = np.asarray(fr[: n_verts * 3], dtype=np.float64).reshape(n_verts, 3) * scale_arr
            bbox_h = float(pts[:, 1].max() - pts[:, 1].min())
            if bbox_h < SEQ_FLATNESS_MIN_HEIGHT:
                floor_collapse_frames += 1
                continue
            centered = pts - pts.mean(axis=0, keepdims=True)
            cov = (centered.T @ centered) / float(n_verts)
            eigvals = np.linalg.eigvalsh(cov)
            lam_max = float(eigvals[-1])
            planarity = float(max(0.0, eigvals[0]) / lam_max) if lam_max > 1e-12 else 0.0
            vert_plans.append(planarity)
            if planarity < SEQ_FLATNESS_MIN_PLANARITY:
                flat_vert += 1

        vert_count = len(vert_plans)
        flat_frac = (float(flat_vert) / float(vert_count)) if vert_count > 0 else 0.0
        med_plan = float(np.median(vert_plans)) if vert_plans else None
        worst_flat_frac = max(worst_flat_frac, flat_frac)
        entry = {
            "layer": l.get("name", "?"),
            "seq": seq_name,
            "vertical_frames": vert_count,
            "flat_vertical_frames": flat_vert,
            "flat_vertical_frac": round(flat_frac, 4),
            "floor_collapse_frames": floor_collapse_frames,
            "median_planarity": round(med_plan, 4) if med_plan is not None else None,
        }
        details.append(entry)
        if vert_count > 0 and flat_frac >= SEQ_FLATNESS_MAX_FLAT_FRAC:
            problems.append(
                f"{l.get('name', '?')} ({seq_name}): stiff flat cloth card on {flat_vert}/{vert_count} "
                f"vertical frames ({flat_frac:.0%} >= {SEQ_FLATNESS_MAX_FLAT_FRAC:.0%}; "
                f"median PCA planarity={med_plan:.4f}, threshold={SEQ_FLATNESS_MIN_PLANARITY})"
            )

    return (
        len(problems) == 0,
        problems,
        {
            "skipped": len(details) == 0,
            "seqs_checked": len(details),
            "max_flat_vertical_frac": round(worst_flat_frac, 4),
            "details": details,
        },
    )


def check_mesh_actor_puncture(
    preset: dict[str, Any],
    effects_dir: str | None = None,
    seq_loader: Any = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify body-draping cloth `seq` vertices do not deeply penetrate the Booth actor core capsule.

    Checks `combat`/`duel` stages for `cloth_body_drape` / `collide=='body'` seq layers centered
    over an actor (`|dx| <= 1.5, |dz| <= 1.5`), ensuring drape-phase vertices stay outside
    `r < 0.55` for `y in [1.2, 4.8]`.
    """
    booth = (preset or {}).get("booth") if isinstance(preset, dict) else None
    stage = str((booth or {}).get("stage") or "clean").strip().lower() if isinstance(booth, dict) else "clean"
    if stage not in ("combat", "duel"):
        return True, [], {"skipped": True, "stage": stage, "total_penetrations": 0, "details": []}

    actor_centers: list[tuple[float, float]] = [(0.0, 0.0)]
    if stage == "duel" and isinstance(booth, dict):
        tp = booth.get("targetPos")
        if isinstance(tp, list) and len(tp) >= 3 and all(isinstance(x, (int, float)) for x in tp[:3]):
            actor_centers.append((float(tp[0]), float(tp[2])))

    points_map = (preset or {}).get("points") if isinstance(preset, dict) else None
    layers = [l for l in ((preset or {}).get("layers") or []) if isinstance(l, dict)]
    problems: list[str] = []
    details: list[dict[str, Any]] = []
    total_pen_all = 0

    for l in layers:
        if l.get("kind") != "mesh" or l.get("shape") != "seq":
            continue
        params = l.get("params") if isinstance(l.get("params"), dict) else {}
        seq_name = params.get("seq") or l.get("seq")
        if not isinstance(seq_name, str) or not seq_name:
            continue
        sd = _load_seq_doc(seq_name, effects_dir=effects_dir, seq_loader=seq_loader)
        args = sd.get("args") if isinstance(sd, dict) and isinstance(sd.get("args"), dict) else {}
        sn_l = seq_name.lower()
        is_body_drape = (
            "body_drape" in sn_l
            or str(args.get("collide") or "").strip().lower() == "body"
            or ("cloth" in sn_l and "drape" in sn_l)
        )
        if not is_body_drape:
            continue
        frames = (sd or {}).get("frames")
        if not isinstance(frames, list) or not frames:
            continue

        px, py, pz = _resolve_point(l.get("point"), points_map)
        matched_actor = next(
            ((ax, az) for ax, az in actor_centers if abs(px - ax) <= ACTOR_CENTER_TOL and abs(pz - az) <= ACTOR_CENTER_TOL),
            None,
        )
        if matched_actor is None:
            continue
        ax, az = matched_actor
        sx, sy, sz = _seq_world_scale(l, sd)
        scale_arr = np.array([sx, sy, sz], dtype=np.float64)
        offset_arr = np.array([px, py, pz], dtype=np.float64)

        fps = float(args.get("fps") or params.get("fps") or 24.0)
        body_vanish = args.get("body_vanish")
        body_vanish_t = float(body_vanish) if isinstance(body_vanish, (int, float)) and not isinstance(body_vanish, bool) else None

        pen_total = 0
        max_frame_pen = 0
        worst_frame = -1
        drape_frames = 0

        for idx, fr in enumerate(frames):
            if body_vanish_t is not None and (idx / max(fps, 1.0)) >= body_vanish_t:
                continue
            if not isinstance(fr, list) or len(fr) < 12:
                continue
            n_verts = len(fr) // 3
            pts = np.asarray(fr[: n_verts * 3], dtype=np.float64).reshape(n_verts, 3) * scale_arr + offset_arr
            bbox_h = float(pts[:, 1].max() - pts[:, 1].min())
            if bbox_h < SEQ_FLATNESS_MIN_HEIGHT:
                continue
            drape_frames += 1
            r = np.hypot(pts[:, 0] - ax, pts[:, 2] - az)
            inside = (r < ACTOR_CORE_RADIUS) & (pts[:, 1] >= ACTOR_CORE_Y_MIN) & (pts[:, 1] <= ACTOR_CORE_Y_MAX)
            cnt = int(inside.sum())
            pen_total += cnt
            if cnt > max_frame_pen:
                max_frame_pen = cnt
                worst_frame = idx

        total_pen_all += pen_total
        details.append({
            "layer": l.get("name", "?"),
            "seq": seq_name,
            "drape_frames_checked": drape_frames,
            "penetration_count": pen_total,
            "max_frame_penetrations": max_frame_pen,
            "worst_frame": worst_frame if worst_frame >= 0 else None,
        })
        if pen_total > 0:
            problems.append(
                f"{l.get('name', '?')} ({seq_name}): cloth punctures actor core capsule "
                f"({pen_total} vertex hits across drape frames, peak {max_frame_pen} on frame {worst_frame}, "
                f"r < {ACTOR_CORE_RADIUS}, y in [{ACTOR_CORE_Y_MIN}, {ACTOR_CORE_Y_MAX}])"
            )

    return (
        len(problems) == 0,
        problems,
        {
            "skipped": len(details) == 0,
            "stage": stage,
            "total_penetrations": total_pen_all,
            "details": details,
        },
    )


def check_palette_clash(
    preset: dict[str, Any],
) -> tuple[bool, list[str], list[str], dict[str, Any]]:
    """Inspect `light` / emissive colors vs primary mesh/particle hues for unintended complementary clash."""
    if not isinstance(preset, dict):
        return True, [], [], {"skipped": True, "clashes": []}
    cat = str(preset.get("vfx_category") or "").strip().lower()
    art_style = str(preset.get("art_style") or "").strip().lower()
    if cat in PALETTE_CLASH_EXEMPT_CATEGORIES:
        return True, [], [], {"skipped": True, "vfx_category": cat, "art_style": art_style or None, "clashes": []}

    pal = preset.get("palette") if isinstance(preset.get("palette"), dict) else {}
    layers = [l for l in (preset.get("layers") or []) if isinstance(l, dict)]
    primary_hsvs: list[tuple[float, float, float]] = []
    mesh_hsvs: list[tuple[float, float, float]] = []
    for l in layers:
        kind = l.get("kind")
        if kind not in ("mesh", "sprite", "beam", "trail", "decal"):
            continue
        for rgb in _resolve_colors(l.get("color"), pal):
            h, s, v = _rgb_to_hsv_deg(rgb)
            if s >= 0.30 and v >= 0.15:
                primary_hsvs.append((h, s, v))
                if kind in ("mesh", "decal", "beam"):
                    mesh_hsvs.append((h, s, v))

    lights = [l for l in layers if l.get("kind") == "light"]
    if not primary_hsvs or not lights:
        return True, [], [], {"skipped": True, "lights_checked": len(lights), "clashes": []}

    # Compute cool purple/indigo dominance and circular mean primary hue
    cool_purple = sum(1 for h, _s, _v in primary_hsvs if 220.0 <= h <= 320.0)
    cool_purple_share = float(cool_purple) / float(len(primary_hsvs))
    mesh_ref = mesh_hsvs or primary_hsvs
    sin_sum = sum(math.sin(math.radians(h)) for h, _s, _v in primary_hsvs)
    cos_sum = sum(math.cos(math.radians(h)) for h, _s, _v in primary_hsvs)
    coherence = math.hypot(sin_sum, cos_sum) / float(len(primary_hsvs))
    primary_hue = (math.degrees(math.atan2(sin_sum, cos_sum)) + 360.0) % 360.0

    problems: list[str] = []
    warnings: list[str] = []
    clashes: list[dict[str, Any]] = []

    for l in lights:
        brightness = _max_scalar(l.get("brightness", 1.0), default=1.0)
        if brightness < 2.0:
            continue
        l_colors = _resolve_colors(l.get("color"), pal)
        for rgb in l_colors:
            lh, ls, lv = _rgb_to_hsv_deg(rgb)
            if ls < 0.45 or lv < 0.35:
                continue
            # Check if this light hue already belongs to >= 20% of primary mesh/decal/beam surfaces
            same_family_mesh_share = sum(1 for ph, _ps, _pv in mesh_ref if _hue_distance(lh, ph) <= 35.0) / float(len(mesh_ref))
            same_family_all_share = sum(1 for ph, _ps, _pv in primary_hsvs if _hue_distance(lh, ph) <= 35.0) / float(len(primary_hsvs))
            is_orange_on_purple = (
                cool_purple_share >= 0.45
                and (15.0 <= lh <= 58.0)
                and (same_family_mesh_share < 0.25 or (cat in STEALTH_CURSE_CATEGORIES and brightness >= 3.5))
            )
            hdiff = _hue_distance(lh, primary_hue)
            is_extreme_comp = coherence >= 0.55 and hdiff >= 140.0 and brightness >= 3.5 and ls >= 0.55 and same_family_all_share < 0.20

            if not (is_orange_on_purple or is_extreme_comp):
                continue

            reason = (
                f"bright warm orange/amber light (hue={lh:.0f}deg, brightness={brightness:.1f}) "
                f"under cool purple/indigo palette ({cool_purple_share:.0%} purple/indigo)"
                if is_orange_on_purple
                else f"bright complementary light (hue={lh:.0f}deg, brightness={brightness:.1f}) "
                     f"clashes {hdiff:.0f}deg against primary hue {primary_hue:.0f}deg"
            )
            msg = f"{l.get('name', '?')}: {reason}"
            clashes.append({
                "layer": l.get("name", "?"),
                "light_hue": round(lh, 1),
                "primary_hue": round(primary_hue, 1),
                "brightness": round(brightness, 2),
                "cool_purple_share": round(cool_purple_share, 3),
                "reason": reason,
            })
            if art_style == "avant_garde":
                if is_orange_on_purple or cat in STEALTH_CURSE_CATEGORIES:
                    warnings.append(f"{msg} (advisory on art_style='avant_garde')")
            else:
                problems.append(msg)
            break

    return (
        len(problems) == 0,
        problems,
        warnings,
        {
            "skipped": False,
            "lights_checked": len(lights),
            "primary_hue": round(primary_hue, 1),
            "cool_purple_share": round(cool_purple_share, 3),
            "art_style": art_style or None,
            "vfx_category": cat or None,
            "clashes": clashes,
        },
    )


def check_dissolve_alignment(
    preset: dict[str, Any],
    textures_dir: str | None = None,
    tex_loader: Any = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify `silhouette`-masked dissolve layers align to the 5.2-stud actor envelope on `combat`/`duel`."""
    booth = (preset or {}).get("booth") if isinstance(preset, dict) else None
    stage = str((booth or {}).get("stage") or "clean").strip().lower() if isinstance(booth, dict) else "clean"
    if stage not in ("combat", "duel"):
        return True, [], {"skipped": True, "stage": stage, "checked": 0, "details": []}

    points_map = (preset or {}).get("points") if isinstance(preset, dict) else None
    layers = [l for l in ((preset or {}).get("layers") or []) if isinstance(l, dict)]
    problems: list[str] = []
    details: list[dict[str, Any]] = []

    for l in layers:
        kind = l.get("kind")
        if kind not in ("mesh", "sprite"):
            continue
        tex = l.get("texture")
        if not isinstance(tex, str) or not tex:
            continue
        sp = _load_tex_spec(tex, textures_dir=textures_dir, tex_loader=tex_loader)
        if not isinstance(sp, dict) or str(sp.get("recipe") or "").lower() != "dissolve":
            continue
        diss = sp.get("dissolve") if isinstance(sp.get("dissolve"), dict) else {}
        if str(diss.get("mask") or "").strip().lower() != "silhouette":
            continue

        _px, py, _pz = _resolve_point(l.get("point"), points_map)
        if kind == "mesh":
            params = l.get("params") if isinstance(l.get("params"), dict) else {}
            ph = params.get("height")
            sy = _scale_vec3(l.get("scale", 1.0))[1]
            height = float(ph) * sy if isinstance(ph, (int, float)) and not isinstance(ph, bool) else sy
        else:
            sz = l.get("size", 1.0)
            if isinstance(sz, list) and len(sz) == 2 and all(isinstance(x, (int, float)) for x in sz):
                height = float(sz[1])
            else:
                height = _max_scalar(sz, default=1.0)

        center_y = py + height * 0.5 if str(l.get("pivot") or "").lower() == "bottom" else py
        y_ok = DISSOLVE_Y_MIN <= center_y <= DISSOLVE_Y_MAX
        h_ok = DISSOLVE_H_MIN <= height <= DISSOLVE_H_MAX
        details.append({
            "layer": l.get("name", "?"),
            "texture": tex,
            "center_y": round(center_y, 2),
            "height": round(height, 2),
            "y_ok": y_ok,
            "height_ok": h_ok,
        })
        if not y_ok or not h_ok:
            bad_parts = []
            if not y_ok:
                bad_parts.append(f"center_y={center_y:.2f} outside [{DISSOLVE_Y_MIN}, {DISSOLVE_Y_MAX}]")
            if not h_ok:
                bad_parts.append(f"height={height:.2f} outside [{DISSOLVE_H_MIN}, {DISSOLVE_H_MAX}]")
            problems.append(
                f"{l.get('name', '?')} ({tex}): silhouette dissolve misaligned to 5.2-stud actor envelope "
                f"({', '.join(bad_parts)}; risks floating double-headed sticker)"
            )

    return (
        len(problems) == 0,
        problems,
        {
            "skipped": len(details) == 0,
            "stage": stage,
            "checked": len(details),
            "details": details,
        },
    )


def _value_has_eased_keyframe(val: Any) -> bool:
    """Return True when a keyframe track uses a non-linear 3-element ease name ([u, v, 'expoOut'])."""
    if not isinstance(val, list) or not val:
        return False
    for entry in val:
        if isinstance(entry, list) and len(entry) >= 3 and isinstance(entry[0], (int, float)):
            ease = entry[2]
            if isinstance(ease, str) and ease.strip().lower() not in ("", "linear"):
                return True
    return False


def _is_keyframed_track(val: Any) -> bool:
    return (
        isinstance(val, list)
        and len(val) >= 2
        and isinstance(val[0], list)
        and len(val[0]) in (2, 3)
        and isinstance(val[0][0], (int, float))
    )


def _preset_animation_signals(preset: dict[str, Any] | None) -> dict[str, bool]:
    """Inspect a preset structurally for v3.3/v4.0/v5.0 animation, shader & complex hierarchy craft signals."""
    layers = [l for l in ((preset or {}).get("layers") or []) if isinstance(l, dict)]
    has_eased_curve = False
    has_seq_deform = False
    has_animated_rotate = False
    has_parent_hierarchy = False
    has_spline_or_chain = False
    has_erode_edge = False
    has_swarm_shell = False
    has_uv_distort = False
    has_color_ramp = False
    has_alpha_cutout = False
    has_depth_fade = False
    has_refract = False
    has_spring_or_breathe = False
    has_articulated_links = False
    has_velocity_stretch = False

    curve_keys = (
        "scale", "move", "rotate", "transparency", "size", "color", "width",
        "curve", "brightness", "fromMove", "toMove", "glow", "opacity", "speed",
    )
    for l in layers:
        lname = str(l.get("name") or "")
        kind = str(l.get("kind") or "")
        shape = str(l.get("shape") or "").strip().lower()
        if kind == "mesh" and shape == "seq":
            has_seq_deform = True
        if kind == "mesh" and shape == "links":
            has_articulated_links = True
            has_spline_or_chain = True
        if isinstance(l.get("orbit"), dict):
            has_animated_rotate = True
            has_eased_curve = True
        if isinstance(l.get("spline"), dict) or isinstance(l.get("chain"), dict) or re.search(r"\.seg\d+$", lname):
            has_spline_or_chain = True
            has_animated_rotate = True
        if isinstance(l.get("parent"), str) and l["parent"].strip():
            has_parent_hierarchy = True
        else:
            for sk in ("point", "target", "from", "to"):
                sv = l.get(sk)
                if isinstance(sv, str) and sv.startswith("#") and len(sv) > 1:
                    has_parent_hierarchy = True
                    break
        if isinstance(l.get("erodeEdge"), dict):
            has_erode_edge = True
        if isinstance(l.get("uvDistort"), dict):
            has_uv_distort = True
        if isinstance(l.get("colorRamp"), list) and len(l["colorRamp"]) >= 2:
            has_color_ramp = True
        if isinstance(l.get("alphaCutout"), dict):
            has_alpha_cutout = True
        if isinstance(l.get("depthFade"), (int, float)) and not isinstance(l.get("depthFade"), bool) and float(l["depthFade"]) > 0:
            has_depth_fade = True
        if isinstance(l.get("refract"), dict):
            has_refract = True
        if isinstance(l.get("spring"), dict) or isinstance(l.get("breathe"), dict):
            has_spring_or_breathe = True
        if bool(l.get("orientVelocity")) or (isinstance(l.get("stretch"), (int, float)) and float(l["stretch"]) > 1.0):
            has_velocity_stretch = True
        if kind == "swarm" and isinstance(l.get("shell"), str) and l["shell"].strip():
            has_swarm_shell = True
        if kind == "mesh" and _is_keyframed_track(l.get("rotate")):
            has_animated_rotate = True
        ease_prop = l.get("ease")
        if isinstance(ease_prop, str) and ease_prop.strip().lower() not in ("", "linear"):
            has_eased_curve = True
        for k in curve_keys:
            if _value_has_eased_keyframe(l.get(k)):
                has_eased_curve = True
                break

    return {
        "has_eased_curve": has_eased_curve,
        "has_seq_deform": has_seq_deform,
        "has_animated_rotate": has_animated_rotate,
        "has_parent_hierarchy": has_parent_hierarchy,
        "has_spline_or_chain": has_spline_or_chain,
        "has_erode_edge": has_erode_edge,
        "has_swarm_shell": has_swarm_shell,
        "has_uv_distort": has_uv_distort,
        "has_color_ramp": has_color_ramp,
        "has_alpha_cutout": has_alpha_cutout,
        "has_depth_fade": has_depth_fade,
        "has_refract": has_refract,
        "has_spring_or_breathe": has_spring_or_breathe,
        "has_articulated_links": has_articulated_links,
        "has_velocity_stretch": has_velocity_stretch,
    }


def check_animation_dynamics(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any] | None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Measure velocity contrast, peak motion delta, and onset snap energy across rendered frames (Craft Gate v3).

    Emits an advisory warning (non-blocking) when rendered motion is flat/uniform
    (`velocity_contrast_ratio < 1.80`) AND the preset uses zero eased curves, zero `seq`
    vertex deformation, and zero animated `rotate`/`orbit`.
    """
    signals = _preset_animation_signals(preset)
    if len(frame_arrays) < 3:
        return True, [], {
            "skipped": True,
            "frames_checked": len(frame_arrays),
            "velocity_contrast_ratio": None,
            "peak_motion_delta": 0.0,
            "onset_snap_energy": 0.0,
            **signals,
        }

    deltas = [
        float(np.abs(frame_arrays[i][1] - frame_arrays[i - 1][1]).mean()) / 255.0
        for i in range(1, len(frame_arrays))
    ]
    peak_motion_delta = float(max(deltas)) if deltas else 0.0
    p95_delta = float(np.percentile(deltas, 95)) if deltas else 0.0
    median_delta = float(np.median(deltas)) if deltas else 0.0
    velocity_contrast_ratio = float(p95_delta / max(median_delta, 1e-4))
    onset_n = max(1, int(math.ceil(len(deltas) * 0.25)))
    onset_snap_energy = float(max(deltas[:onset_n])) if deltas else 0.0

    warnings: list[str] = []
    has_living_tech = (
        signals["has_eased_curve"]
        or signals["has_seq_deform"]
        or signals["has_animated_rotate"]
        or signals["has_parent_hierarchy"]
        or signals["has_spline_or_chain"]
        or signals["has_swarm_shell"]
    )
    if len(deltas) >= 4 and velocity_contrast_ratio < ANIM_DYNAMICS_MIN_CONTRAST and not has_living_tech:
        warnings.append(
            f"flat linear-statue motion (velocity_contrast_ratio={velocity_contrast_ratio:.2f} < {ANIM_DYNAMICS_MIN_CONTRAST:.2f}) "
            "with zero eased curves, zero seq deformation, and zero animated rotate — add non-linear easing, seq vertex deformation, or animated rotate/orbit"
        )

    return True, warnings, {
        "skipped": False,
        "frames_checked": len(frame_arrays),
        "velocity_contrast_ratio": round(velocity_contrast_ratio, 3),
        "peak_motion_delta": round(peak_motion_delta, 5),
        "median_motion_delta": round(median_delta, 5),
        "onset_snap_energy": round(onset_snap_energy, 5),
        **signals,
    }


def _beat_metrics(
    frame_arrays: list[tuple[float, np.ndarray]],
) -> list[dict[str, Any]]:
    """Compute per-beat silhouette/detail/luminance metrics at 20%, 45%, 70%, 90%."""
    if len(frame_arrays) < 2:
        return []
    base_rgb = frame_arrays[0][1]
    n = len(frame_arrays)
    out_beats: list[dict[str, Any]] = []
    for label, frac in (("beat_1", 0.20), ("beat_2", 0.45), ("beat_3", 0.70), ("beat_4", 0.90)):
        idx = max(1, min(n - 1, int(round(frac * (n - 1)))))
        t, rgb = frame_arrays[idx]
        fg = _fg_mask(rgb, base_rgb)
        lum = rgb.mean(axis=2)
        lstd = _local_std(lum, size=7)
        area = int(fg.sum())
        if area >= 24:
            ys, xs = np.nonzero(fg)
            bh = int(ys.max() - ys.min() + 1)
            bw = int(xs.max() - xs.min() + 1)
            fill = float(area) / float(max(1, bh * bw))
            aspect = float(bh) / float(max(1, bw))
            detail = float(lstd[fg].mean())
            vals = lum[fg]
            bands = sum(1 for lo, hi in LUM_BANDS if float(((vals >= lo) & (vals < hi)).mean()) >= 0.04)
        else:
            fill, aspect, detail, bands = 0.0, 0.0, 0.0, 0
        out_beats.append({
            "beat": label,
            "t": round(t, 2),
            "coverage": round(area / float(fg.size), 4),
            "fill": round(fill, 4),
            "aspect": round(aspect, 2),
            "detail": round(detail, 2),
            "lum_bands": int(bands),
        })
    return out_beats


def check_v5_visual_diagnostics(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any] | None = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Craft Gate v4 non-breaking diagnostics: color_temperature_richness, motion_flow_continuity, silhouette_layering_depth."""
    if len(frame_arrays) < 2:
        return True, [], {
            "skipped": True,
            "frames_checked": len(frame_arrays),
            "color_temperature_richness": None,
            "motion_flow_continuity": None,
            "silhouette_layering_depth": None,
        }

    base_rgb = frame_arrays[0][1]
    n = len(frame_arrays)

    # Sample 6 evenly distributed active frames for temperature richness & silhouette layering depth.
    sample_indices = sorted({max(1, min(n - 1, int(round(f * (n - 1))))) for f in (0.18, 0.34, 0.50, 0.66, 0.80, 0.92)})
    temp_scores: list[float] = []
    depth_scores: list[float] = []

    for idx in sample_indices:
        rgb = frame_arrays[idx][1]
        fg = _fg_mask(rgb, base_rgb)
        area = int(fg.sum())
        if area < 24:
            continue

        # 1. Color temperature richness (warm/cool chromatic balance + circular hue spread on saturated FG pixels)
        px = rgb[fg] / 255.0
        r_c, g_c, b_c = px[:, 0], px[:, 1], px[:, 2]
        cmax = np.maximum(np.maximum(r_c, g_c), b_c)
        cmin = np.minimum(np.minimum(r_c, g_c), b_c)
        diff = cmax - cmin
        sat = np.where(cmax > 1e-4, diff / np.maximum(cmax, 1e-4), 0.0)
        lum_px = 0.2126 * r_c + 0.7152 * g_c + 0.0722 * b_c
        vivid = (sat >= 0.18) & (lum_px >= 0.08)
        if int(vivid.sum()) >= 16:
            rv, gv, bv = r_c[vivid], g_c[vivid], b_c[vivid]
            mxv, dfv = cmax[vivid], diff[vivid]
            hue = np.zeros_like(mxv)
            m_r = (mxv == rv) & (dfv > 1e-6)
            m_g = (mxv == gv) & (dfv > 1e-6) & (~m_r)
            m_b = (dfv > 1e-6) & (~m_r) & (~m_g)
            hue[m_r] = (60.0 * ((gv[m_r] - bv[m_r]) / dfv[m_r]) + 360.0) % 360.0
            hue[m_g] = (60.0 * ((bv[m_g] - rv[m_g]) / dfv[m_g]) + 120.0) % 360.0
            hue[m_b] = (60.0 * ((rv[m_b] - gv[m_b]) / dfv[m_b]) + 240.0) % 360.0

            rad = np.deg2rad(hue)
            hue_spread = float(max(0.0, min(1.0, 1.0 - math.hypot(float(np.sin(rad).mean()), float(np.cos(rad).mean())))))
            warm_share = float(((hue <= 68.0) | (hue >= 312.0)).mean())
            cool_share = float(((hue >= 150.0) & (hue <= 285.0)).mean())
            dual_temp = float(min(1.0, 2.0 * min(warm_share, cool_share) + 0.35 * max(warm_share, cool_share)))
            sat_rich = float(min(1.0, float(sat[vivid].mean()) * 1.35))
            temp_scores.append(min(1.0, 0.45 * hue_spread + 0.35 * dual_temp + 0.20 * sat_rich))
        else:
            # Monochrome / silver-noir effects still earn baseline tonal contrast credit
            temp_scores.append(round(float(min(0.45, float(np.std(lum_px)) * 1.5)), 4))

        # 2. Silhouette layering depth (luminance bands + foreground internal value range + edge-vs-core contrast)
        lum_2d = rgb.mean(axis=2)
        vals = lum_2d[fg]
        bands = sum(1 for lo, hi in LUM_BANDS if float(((vals >= lo) & (vals < hi)).mean()) >= 0.04)
        band_term = min(1.0, bands / 4.0)
        dyn_term = min(1.0, float(np.percentile(vals, 95) - np.percentile(vals, 15)) / 185.0)
        eroded = (
            fg
            & np.roll(fg, 1, axis=0)
            & np.roll(fg, -1, axis=0)
            & np.roll(fg, 1, axis=1)
            & np.roll(fg, -1, axis=1)
        )
        rim_mask = fg & (~eroded)
        if int(eroded.sum()) >= 12 and int(rim_mask.sum()) >= 12:
            rim_contrast = min(1.0, abs(float(lum_2d[eroded].mean()) - float(lum_2d[rim_mask].mean())) / 85.0)
        else:
            rim_contrast = 0.0
        depth_scores.append(min(1.0, 0.45 * band_term + 0.35 * dyn_term + 0.20 * rim_contrast))

    # 3. Motion flow continuity (smoothness of frame-to-frame velocity curve vs erratic strobing)
    deltas = [
        float(np.abs(frame_arrays[i][1] - frame_arrays[i - 1][1]).mean()) / 255.0
        for i in range(1, n)
    ]
    if len(deltas) >= 3:
        d_arr = np.asarray(deltas, dtype=np.float64)
        mean_d = float(d_arr.mean())
        if mean_d <= 1e-5:
            flow_cont = 0.0
        else:
            jerk = float(np.abs(np.diff(d_arr)).mean())
            jerk_ratio = jerk / max(mean_d, 1e-5)
            flow_cont = float(max(0.0, min(1.0, 1.0 - 0.35 * jerk_ratio)))
    else:
        flow_cont = 1.0 if (deltas and deltas[0] > 1e-4) else 0.0

    temp_rich = round(float(np.mean(temp_scores)), 4) if temp_scores else 0.0
    sil_depth = round(float(np.mean(depth_scores)), 4) if depth_scores else 0.0
    flow_val = round(float(flow_cont), 4)

    return True, [], {
        "skipped": False,
        "frames_checked": n,
        "color_temperature_richness": temp_rich,
        "motion_flow_continuity": flow_val,
        "silhouette_layering_depth": sil_depth,
    }


def evaluate(
    preset: dict[str, Any],
    frames_dir: str | None = None,
    view: str = "hero",
    fps: float = 24.0,
    frame_arrays: list[tuple[float, np.ndarray]] | None = None,
    report_out: str | None = None,
    effects_dir: str | None = None,
    textures_dir: str | None = None,
    seq_loader: Any = None,
    tex_loader: Any = None,
) -> dict[str, Any]:
    """Run all rendered-frame + preset/mesh geometry craft checks (v2) and optionally write craft_report.json."""
    loaded: list[tuple[float, np.ndarray]] = []
    if frame_arrays is not None:
        loaded = [(float(t), np.asarray(arr, dtype=np.float64)) for t, arr in frame_arrays]
    elif frames_dir:
        for idx, path in _collect_frames(frames_dir, view):
            with Image.open(path) as im:
                arr = np.asarray(im.convert("RGB").resize(EVAL_SIZE, Image.Resampling.BILINEAR), dtype=np.float64)
            t = max(0.0, (idx - 1) / max(fps, 1.0))
            loaded.append((t, arr))

    ok_rect, prob_rect, info_rect = check_hard_rect_edge(loaded, preset)
    ok_blob, prob_blob, info_blob = check_opaque_smooth_blob(loaded, preset)
    ok_evol, prob_evol, info_evol = check_beat_evolution(loaded, preset)
    ok_float, prob_float, warn_float, info_float = check_floating_islands(loaded, preset)
    ok_flat, prob_flat, info_flat = check_seq_flatness(preset, effects_dir=effects_dir, seq_loader=seq_loader)
    ok_punc, prob_punc, info_punc = check_mesh_actor_puncture(preset, effects_dir=effects_dir, seq_loader=seq_loader)
    ok_pal, prob_pal, warn_pal, info_pal = check_palette_clash(preset)
    ok_diss, prob_diss, info_diss = check_dissolve_alignment(preset, textures_dir=textures_dir, tex_loader=tex_loader)
    ok_dyn, warn_dyn, info_dyn = check_animation_dynamics(loaded, preset)
    ok_v5, warn_v5, info_v5 = check_v5_visual_diagnostics(loaded, preset)
    beats = _beat_metrics(loaded)

    problems = prob_rect + prob_blob + prob_evol + prob_float + prob_flat + prob_punc + prob_pal + prob_diss
    warnings = list(warn_float) + list(warn_pal) + list(warn_dyn) + list(warn_v5)
    checks = [
        {"name": "hard_rect_edge", "ok": ok_rect, **info_rect},
        {"name": "opaque_smooth_blob", "ok": ok_blob, **info_blob},
        {"name": "beat_evolution", "ok": ok_evol, **info_evol},
        {"name": "floating_island_check", "ok": ok_float, "warnings": warn_float, **info_float},
        {"name": "seq_flatness_check", "ok": ok_flat, **info_flat},
        {"name": "mesh_actor_puncture_check", "ok": ok_punc, **info_punc},
        {"name": "palette_clash_check", "ok": ok_pal, "warnings": warn_pal, **info_pal},
        {"name": "dissolve_alignment_check", "ok": ok_diss, **info_diss},
        {"name": "animation_dynamics", "ok": ok_dyn, "warnings": warn_dyn, **info_dyn},
        {"name": "v5_visual_diagnostics", "ok": ok_v5, **info_v5},
    ]
    ok = len(problems) == 0
    metrics = {
        "fill": max((b["fill"] for b in beats), default=0.0),
        "detail": round(float(np.mean([b["detail"] for b in beats if b["coverage"] > 0] or [0.0])), 2),
        "lum_bands": max((b["lum_bands"] for b in beats), default=0),
        "motion_energy": info_evol.get("motion_energy"),
        "hard_rect_score": info_rect.get("hard_rect_score"),
        "beat_iou": info_evol.get("max_beat_iou"),
        "seq_flat_vertical_frac": info_flat.get("max_flat_vertical_frac"),
        "actor_core_penetrations": info_punc.get("total_penetrations"),
        "palette_clashes": len(info_pal.get("clashes") or []),
        "dissolve_misaligned": len(prob_diss),
        "velocity_contrast_ratio": info_dyn.get("velocity_contrast_ratio"),
        "peak_motion_delta": info_dyn.get("peak_motion_delta"),
        "onset_snap_energy": info_dyn.get("onset_snap_energy"),
        "has_parent_hierarchy": info_dyn.get("has_parent_hierarchy"),
        "has_spline_or_chain": info_dyn.get("has_spline_or_chain"),
        "has_erode_edge": info_dyn.get("has_erode_edge"),
        "has_swarm_shell": info_dyn.get("has_swarm_shell"),
        "color_temperature_richness": info_v5.get("color_temperature_richness"),
        "motion_flow_continuity": info_v5.get("motion_flow_continuity"),
        "silhouette_layering_depth": info_v5.get("silhouette_layering_depth"),
    }
    res = {
        "schema": 1,
        "status": "pass" if ok else "fail",
        "summary": "craft gate: all visual craft checks passed" if ok else f"craft gate: {len(problems)} defect(s) — {problems[0]}",
        "next_action": "none" if ok else problems[0],
        "view": view,
        "frames_evaluated": len(loaded),
        "metrics": metrics,
        "beats": beats,
        "checks": checks,
        "problems": problems,
        "warnings": warnings,
    }
    if report_out:
        os.makedirs(os.path.dirname(os.path.abspath(report_out)), exist_ok=True)
        with open(report_out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(res, fh, indent=2)
            fh.write("\n")
    return res


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="craft_gate.py", description="Visual craft gate v2 (Creative Director v4).")
    parser.add_argument("--preset", required=True, help="Path to preset JSON")
    parser.add_argument("--frames", default=None, help="Directory with recorded <view>_NNN.(png|jpg) frames (optional for geometry-only pass)")
    parser.add_argument("--view", default="hero", help="View name (default: hero)")
    parser.add_argument("--fps", type=float, default=24.0, help="Recording FPS (default: 24)")
    parser.add_argument("--out", default=None, help="Optional output path for craft_report.json")
    ns = parser.parse_args(argv)

    with open(ns.preset, encoding="utf-8") as fh:
        preset = json.load(fh)
    res = evaluate(preset, frames_dir=ns.frames, view=ns.view, fps=ns.fps, report_out=ns.out)
    print(json.dumps(res))
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
