"""craft_gate.py — Rendered-Frame Visual Craft Gate for Parallax VFX (Creative Director v3).

Inspects recorded frames (frame-0 background-subtracted — works on Night AND Daylight with
zero external reference files) to catch visual craft defects that static JSON lints and
global contrast checks miss:

  1. `hard_rect_edge`        — raw rectangular cards, unmasked Bayer boxes, square water tanks
                               (area >= 1.5%, bbox fill >= 0.86, straight axis-aligned perimeter >= 0.55)
  2. `opaque_smooth_blob`    — opaque turquoise haze eggs, flat plastic balloons
                               (area >= 3.0%, bbox fill >= 0.72, interior local_std < 9.0, lum_bands <= 2)
  3. `beat_evolution` &      — static / frozen-card VFX (`motion_energy < 0.0035`, or consecutive
     `vfx_static`              showcase beats stagnant with mask IoU >= 0.82 and mean_diff < 8.0)
  4. `floating_island_check` — disconnected opaque floating pieces on non-explosion categories
                               (`spatial_fold`, `mesh_aura`, `dissolve_stealth`; respects `duel` 2-point hops)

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

FLOATING_CHECK_CATEGORIES = ("spatial_fold", "mesh_aura", "dissolve_stealth")
FLOATING_ISLAND_MIN_AREA_FRAC = 0.015
FLOATING_ISLAND_GAP_FRAC = 0.12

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
    """Catch raw rectangular cards, unmasked Bayer boxes, and square floating water tiles."""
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
    """Catch opaque haze eggs and smooth untextured balloon blobs (high fill + low interior detail + <=2 lum bands)."""
    samples = _sample_active_frames(frame_arrays, preset)
    if not samples:
        return True, [], {"frames_checked": 0, "max_fill": 0.0, "min_detail": None, "min_lum_bands": None}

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
            bands = sum(1 for lo, hi in LUM_BANDS if float(((vals >= lo) & (vals < hi)).mean()) >= 0.04)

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


def evaluate(
    preset: dict[str, Any],
    frames_dir: str | None = None,
    view: str = "hero",
    fps: float = 24.0,
    frame_arrays: list[tuple[float, np.ndarray]] | None = None,
    report_out: str | None = None,
) -> dict[str, Any]:
    """Run all rendered-frame craft checks and optionally write <preset>_craft_report.json."""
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
    beats = _beat_metrics(loaded)

    problems = prob_rect + prob_blob + prob_evol + prob_float
    warnings = list(warn_float)
    checks = [
        {"name": "hard_rect_edge", "ok": ok_rect, **info_rect},
        {"name": "opaque_smooth_blob", "ok": ok_blob, **info_blob},
        {"name": "beat_evolution", "ok": ok_evol, **info_evol},
        {"name": "floating_island_check", "ok": ok_float, "warnings": warn_float, **info_float},
    ]
    ok = len(problems) == 0
    metrics = {
        "fill": max((b["fill"] for b in beats), default=0.0),
        "detail": round(float(np.mean([b["detail"] for b in beats if b["coverage"] > 0] or [0.0])), 2),
        "lum_bands": max((b["lum_bands"] for b in beats), default=0),
        "motion_energy": info_evol.get("motion_energy"),
        "hard_rect_score": info_rect.get("hard_rect_score"),
        "beat_iou": info_evol.get("max_beat_iou"),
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
    parser = argparse.ArgumentParser(prog="craft_gate.py", description="Rendered-frame visual craft gate (Creative Director v3).")
    parser.add_argument("--preset", required=True, help="Path to preset JSON")
    parser.add_argument("--frames", required=True, help="Directory with recorded <view>_NNN.(png|jpg) frames")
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
