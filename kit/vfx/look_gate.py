"""look_gate.py — Visual Look & Beat-Clock Gate for Parallax VFX.

Rejects blown-out #FFFFFF additive soup, enforces tonal contrast and silhouette
separation at impact peaks, and validates that planned beat methods actually
execute inside their beat clock timestamps (not just by static layer tags).

Usage:
  python kit/vfx/look_gate.py --preset <preset.json> [--frames <dir>] [--chart <chart.json>] [--view hero] [--fps 24]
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

CLIP_THRESHOLD = 250
GLOBAL_CLIP_MAX = 0.04
BBOX_CLIP_MAX = 0.12
SAT_BURN_LUMA_MIN = 0.80
SAT_BURN_CHROMA_MAX = 0.22
SAT_BURN_BBOX_MAX = 0.25
MAX_CONSECUTIVE_FLASH_FRAMES = 2
MIN_DYNAMIC_RANGE = 0.28
MIN_FG_BG_SEPARATION = 0.15
BEAT_CLOCK_TOLERANCE = 0.15


def _luma_norm(rgb: np.ndarray) -> np.ndarray:
    """Rec.709 normalized luminance in [0, 1]."""
    return (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) / 255.0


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


MAX_IMPACT_MODE_SEC = 0.085
MAX_HITSTOP_FLASH_FRAMES = 5
FG_DIFF_THRESHOLD = 12.0
IMPACT_MODES = ("flash", "invert", "bw_ink", "slash_split")
SUBTLE_VFX_CATEGORIES = (
    "pure_slash",
    "spatial_fold",
    "dissolve_stealth",
    "liquid_water",
    "organic_strand",
    "environmental",
    "optical_refraction",
    "curse_debuff",
)
SUBTLE_MIN_DYNAMIC_RANGE = 0.18
SUBTLE_MIN_FG_BG_SEPARATION = 0.10


def _resolve_scale_tier(preset: dict[str, Any]) -> str:
    """Return declared scale_tier ('micro'|'small'|'medium'|'large'|'colossal') or infer 'micro' for <=0.9s effects."""
    raw = preset.get("scale_tier") if isinstance(preset, dict) else None
    if isinstance(raw, str) and raw.strip():
        return raw.strip().lower()
    dur = preset.get("duration") if isinstance(preset, dict) else None
    if isinstance(dur, (int, float)) and 0 < float(dur) <= 0.9:
        return "micro"
    return "medium"


def _hitstops(preset: dict[str, Any]) -> list[tuple[float, float, float]]:
    out: list[tuple[float, float, float]] = []
    for h in preset.get("hitstop") or []:
        if isinstance(h, dict) and isinstance(h.get("at"), (int, float)):
            at = float(h["at"])
            hold = max(0.0, float(h.get("hold") or 0.08))
            span = max(0.0, float(h.get("span") or hold))
            out.append((at, hold, span))
    out.sort(key=lambda item: item[0])
    return out


def _hitstop_wall_offset(t_effect: float, stops: list[tuple[float, float, float]]) -> float:
    """Cumulative wall-clock time added by hitstops strictly earlier than t_effect."""
    return sum(hold for at, hold, _ in stops if at < t_effect - 0.04)


def _overlapping_hitstop_hold(t0: float, t1: float, stops: list[tuple[float, float, float]]) -> float:
    """Largest hitstop hold duration overlapping effect-time window [t0, t1]."""
    best = 0.0
    for at, hold, span in stops:
        if at <= t1 + 0.06 and (at + max(hold, span)) >= t0 - 0.06:
            best = max(best, hold, span)
    return best


def _impact_flash_windows(preset: dict[str, Any]) -> list[tuple[float, float]]:
    """Return time windows where brief 1-2f white/ink/invert impact flashes (and hitstop freezes) are intentional."""
    stops = _hitstops(preset)
    windows: list[tuple[float, float]] = []
    for layer in preset.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        kind = layer.get("kind")
        im = layer.get("impactMode")
        if kind == "impact" or (kind == "screen" and im in IMPACT_MODES):
            at = float(layer.get("at") or 0.0)
            raw_life = float(layer.get("life") or 0.06)
            life = min(raw_life, MAX_IMPACT_MODE_SEC) if im in IMPACT_MODES else raw_life
            shift = _hitstop_wall_offset(at, stops)
            extra = _overlapping_hitstop_hold(at, at + life, stops)
            windows.append((at + shift - 0.04, at + shift + life + extra + 0.06))
    for hit in preset.get("hits") or []:
        t = hit if isinstance(hit, (int, float)) else (hit.get("t") if isinstance(hit, dict) else None)
        if isinstance(t, (int, float)):
            ft = float(t)
            shift = _hitstop_wall_offset(ft, stops)
            extra = _overlapping_hitstop_hold(ft, ft + 0.08, stops)
            windows.append((ft + shift - 0.04, ft + shift + 0.08 + extra))
    for at, hold, span in stops:
        shift = _hitstop_wall_offset(at, stops)
        windows.append((at + shift - 0.04, at + shift + max(hold, span, 0.08) + 0.06))
    return windows


def _max_flash_frames_at(t: float, preset: dict[str, Any], fps: float = 24.0) -> int:
    """Allow up to ceil(hitstop.hold * fps) + 1 (capped at 5) consecutive flash frames during an explicit hitstop."""
    stops = _hitstops(preset)
    for at, hold, span in stops:
        shift = _hitstop_wall_offset(at, stops)
        lo = at + shift - 0.04
        hi = at + shift + max(hold, span, 0.08) + 0.08
        if lo <= t <= hi:
            return max(MAX_CONSECUTIVE_FLASH_FRAMES, min(MAX_HITSTOP_FLASH_FRAMES, int(math.ceil(max(hold, span) * max(fps, 1.0))) + 1))
    return MAX_CONSECUTIVE_FLASH_FRAMES


def _impact_mode_windows(preset: dict[str, Any]) -> list[tuple[float, float]]:
    """Return time windows for explicit impactMode ('bw_ink'/'invert'/'flash') bursts (incl. overlapping hitstop)."""
    stops = _hitstops(preset)
    windows: list[tuple[float, float]] = []
    for layer in preset.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        kind = layer.get("kind")
        im = layer.get("impactMode")
        if kind in ("impact", "screen") and im in IMPACT_MODES:
            at = float(layer.get("at") or 0.0)
            life = min(float(layer.get("life") or 0.06), MAX_IMPACT_MODE_SEC)
            shift = _hitstop_wall_offset(at, stops)
            extra = _overlapping_hitstop_hold(at, at + life, stops)
            windows.append((at + shift - 0.04, at + shift + life + extra + 0.06))
    return windows


def _has_bright_sky_baseline(frame_arrays: list[tuple[float, np.ndarray]], preset: dict[str, Any]) -> bool:
    """Return True when frame 0 is a non-clipped bright daylight/overcast/sunset sky baseline."""
    if not frame_arrays:
        return False
    base_t, base_rgb = frame_arrays[0]
    clipped0 = float(
        ((base_rgb[..., 0] >= CLIP_THRESHOLD) & (base_rgb[..., 1] >= CLIP_THRESHOLD) & (base_rgb[..., 2] >= CLIP_THRESHOLD)).mean()
    )
    if clipped0 >= 0.05:
        return False  # an already blown-out white frame is never a valid empty sky baseline
    booth = preset.get("booth") if isinstance(preset, dict) else None
    sky = str((booth or {}).get("sky") or "night").strip().lower() if isinstance(booth, dict) else "night"
    if sky != "night":
        return True
    mean_l = float(_luma_norm(base_rgb).mean())
    return base_t <= 0.05 and 0.35 <= mean_l <= 0.92


def _in_windows(t: float, windows: list[tuple[float, float]]) -> bool:
    return any(lo <= t <= hi for lo, hi in windows)


def check_whiteout(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any],
    fps: float = 24.0,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Reject blown-out #FFFFFF additive soup while permitting 1-2f impact flashes."""
    if not frame_arrays:
        return True, [], {"frames_checked": 0}

    flash_windows = _impact_flash_windows(preset)
    use_baseline = _has_bright_sky_baseline(frame_arrays, preset)
    base_rgb = frame_arrays[0][1] if use_baseline else None
    problems: list[str] = []
    consecutive_flash_clips = 0
    max_global_clip = 0.0
    max_bbox_clip = 0.0

    for t, rgb in frame_arrays:
        clipped = (rgb[..., 0] >= CLIP_THRESHOLD) & (rgb[..., 1] >= CLIP_THRESHOLD) & (rgb[..., 2] >= CLIP_THRESHOLD)
        if base_rgb is not None:
            fg_diff = np.abs(rgb - base_rgb).max(axis=2) > FG_DIFF_THRESHOLD
            clipped_eff = clipped & fg_diff
            active = (rgb.max(axis=2) >= 100) & fg_diff
        else:
            clipped_eff = clipped
            active = rgb.max(axis=2) >= 100

        global_frac = float(clipped_eff.mean())
        max_global_clip = max(max_global_clip, global_frac)

        if int(active.sum()) >= 16:
            bbox_frac = float(clipped_eff[active].mean())
        else:
            bbox_frac = global_frac
        max_bbox_clip = max(max_bbox_clip, bbox_frac)

        is_whiteout = global_frac > GLOBAL_CLIP_MAX or bbox_frac > BBOX_CLIP_MAX
        if is_whiteout:
            if _in_windows(t, flash_windows):
                consecutive_flash_clips += 1
                max_allowed = _max_flash_frames_at(t, preset, fps=fps)
                if consecutive_flash_clips > max_allowed:
                    problems.append(
                        f"sustained white-out across {consecutive_flash_clips} consecutive frames at t={t:.2f}s "
                        f"(global={global_frac:.3f}, bbox={bbox_frac:.3f})"
                    )
            else:
                consecutive_flash_clips = 0
                problems.append(
                    f"blown-out additive white-out at t={t:.2f}s outside impact flash window "
                    f"(global={global_frac:.3f} > {GLOBAL_CLIP_MAX}, bbox={bbox_frac:.3f} > {BBOX_CLIP_MAX})"
                )
        else:
            consecutive_flash_clips = 0

    return (
        len(problems) == 0,
        problems,
        {
            "frames_checked": len(frame_arrays),
            "max_global_clip": round(max_global_clip, 4),
            "max_bbox_clip": round(max_bbox_clip, 4),
        },
    )


def check_saturation_burn(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any],
    fps: float = 24.0,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Reject saturation-burn / pastel washout (high luma + collapsed chroma over >25% of active effect bbox)."""
    if not frame_arrays:
        return True, [], {"frames_checked": 0, "max_washout_frac": 0.0}

    flash_windows = _impact_flash_windows(preset)
    use_baseline = _has_bright_sky_baseline(frame_arrays, preset)
    base_rgb = frame_arrays[0][1] if use_baseline else None
    base_washed = None
    if base_rgb is not None:
        base_luma = _luma_norm(base_rgb)
        base_chroma = (base_rgb.max(axis=2) - base_rgb.min(axis=2)) / 255.0
        base_washed = (base_luma >= SAT_BURN_LUMA_MIN) & (base_chroma <= SAT_BURN_CHROMA_MAX)
    problems: list[str] = []
    consecutive_flash = 0
    max_washout = 0.0

    for t, rgb in frame_arrays:
        luma = _luma_norm(rgb)
        cmax = rgb.max(axis=2) / 255.0
        cmin = rgb.min(axis=2) / 255.0
        chroma = cmax - cmin
        washed = (luma >= SAT_BURN_LUMA_MIN) & (chroma <= SAT_BURN_CHROMA_MAX)

        if base_rgb is not None and base_washed is not None:
            # Subtract empty daylight sky/horizon baseline so bright skies & horizon shift never false-positive;
            # genuine blown-out white/pastel VFX blobs still increase washout above baseline and get caught.
            fg_diff = np.abs(rgb - base_rgb).max(axis=2) > FG_DIFF_THRESHOLD
            active = (rgb.max(axis=2) >= 100) & fg_diff
            if int(active.sum()) >= 16:
                wash_frac = max(0.0, float(washed[active].mean()) - float(base_washed[active].mean()))
            else:
                wash_frac = 0.0
        else:
            active = rgb.max(axis=2) >= 100
            if int(active.sum()) >= 16:
                wash_frac = float(washed[active].mean())
            else:
                wash_frac = 0.0
        max_washout = max(max_washout, wash_frac)

        if wash_frac > SAT_BURN_BBOX_MAX:
            if _in_windows(t, flash_windows):
                consecutive_flash += 1
                max_allowed = _max_flash_frames_at(t, preset, fps=fps)
                if consecutive_flash > max_allowed:
                    problems.append(
                        f"sustained saturation-burn / pastel washout across {consecutive_flash} consecutive frames "
                        f"at t={t:.2f}s (washed={wash_frac:.3f} > {SAT_BURN_BBOX_MAX})"
                    )
            else:
                consecutive_flash = 0
                problems.append(
                    f"saturation-burn / pastel washout at t={t:.2f}s "
                    f"(washed={wash_frac:.3f} > {SAT_BURN_BBOX_MAX}; "
                    f"luma >= {SAT_BURN_LUMA_MIN}, chroma <= {SAT_BURN_CHROMA_MAX})"
                )
        else:
            consecutive_flash = 0

    return (
        len(problems) == 0,
        problems,
        {
            "frames_checked": len(frame_arrays),
            "max_washout_frac": round(max_washout, 4),
        },
    )


def check_contrast(
    frame_arrays: list[tuple[float, np.ndarray]],
    preset: dict[str, Any],
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify tonal dynamic range and foreground/background separation at peak frames."""
    if not frame_arrays:
        return True, [], {"peak_frames_checked": 0}

    flash_windows = _impact_flash_windows(preset)
    impact_mode_windows = _impact_mode_windows(preset)

    def _is_full_flash(t: float, rgb: np.ndarray) -> bool:
        if _in_windows(t, impact_mode_windows):
            return True  # stylized 1-2f bw_ink / invert / flash freeze frames are intentionally high-key / monochrome
        if not _in_windows(t, flash_windows):
            return False
        clipped = (rgb[..., 0] >= CLIP_THRESHOLD) & (rgb[..., 1] >= CLIP_THRESHOLD) & (rgb[..., 2] >= CLIP_THRESHOLD)
        return float(clipped.mean()) > GLOBAL_CLIP_MAX

    non_flash = [(t, rgb) for t, rgb in frame_arrays if not _is_full_flash(t, rgb)]
    pool = non_flash if non_flash else frame_arrays
    peak_candidates = [(t, rgb) for t, rgb in pool if _in_windows(t, flash_windows)]
    if not peak_candidates:
        # On a bright daylight sky, a dark-core/ash/ink effect lowers mean luma, so pick the frame
        # with the largest visual deviation from frame 0 rather than the empty bright sky frame.
        if _has_bright_sky_baseline(frame_arrays, preset):
            base_rgb = frame_arrays[0][1]
            peak_candidates = [max(pool, key=lambda item: float(np.abs(item[1] - base_rgb).mean()))]
        else:
            peak_candidates = [max(pool, key=lambda item: float(_luma_norm(item[1]).mean()))]

    scale_tier = _resolve_scale_tier(preset)
    vfx_category = str(preset.get("vfx_category") or "").strip().lower() if isinstance(preset, dict) else ""
    bright_sky = _has_bright_sky_baseline(frame_arrays, preset)
    if vfx_category in SUBTLE_VFX_CATEGORIES:
        min_dyn_req = SUBTLE_MIN_DYNAMIC_RANGE
        min_sep_req = SUBTLE_MIN_FG_BG_SEPARATION
    else:
        min_dyn_req = 0.20 if (scale_tier == "micro" and bright_sky) else (0.22 if scale_tier == "micro" else MIN_DYNAMIC_RANGE)
        min_sep_req = 0.12 if scale_tier == "micro" else MIN_FG_BG_SEPARATION

    problems: list[str] = []
    min_range = 1.0
    min_sep = 1.0

    for t, rgb in peak_candidates:
        luma = _luma_norm(rgb)
        p10 = float(np.percentile(luma, 10))
        p95 = float(np.percentile(luma, 95))
        dyn_range = p95 - p10
        min_range = min(min_range, dyn_range)

        sorted_luma = np.sort(luma.ravel())
        n = sorted_luma.size
        bg_mean = float(sorted_luma[: max(1, n // 2)].mean())
        fg_mean = float(sorted_luma[max(0, int(n * 0.85)) :].mean())
        sep = fg_mean - bg_mean
        min_sep = min(min_sep, sep)

        if dyn_range < min_dyn_req:
            problems.append(
                f"low tonal contrast at peak t={t:.2f}s (p95-p10={dyn_range:.3f} < {min_dyn_req})"
            )
        if sep < min_sep_req:
            problems.append(
                f"weak silhouette separation at peak t={t:.2f}s (fg-bg={sep:.3f} < {min_sep_req})"
            )

    return (
        len(problems) == 0,
        problems,
        {
            "peak_frames_checked": len(peak_candidates),
            "scale_tier": scale_tier,
            "vfx_category": vfx_category or None,
            "min_dynamic_range": round(min_range, 4),
            "min_fg_bg_separation": round(min_sep, 4),
        },
    )


def _layer_life(layer: dict[str, Any]) -> float:
    for key in ("life", "lifetime"):
        v = layer.get(key)
        if isinstance(v, (int, float)):
            return max(0.0, float(v))
        if isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v):
            return max(0.0, float(max(v)))
    return 0.5


def _beat_key(label: Any) -> str | None:
    if label is None:
        return None
    s = str(label).strip()
    m = re.match(r"^(\d+)", s)
    return m.group(1) if m else s


def _beat_windows(preset: dict[str, Any], chart: dict[str, Any] | None) -> dict[str, tuple[float, float]]:
    windows: dict[str, tuple[float, float]] = {}
    if isinstance(chart, dict):
        for row in chart.get("beats") or []:
            if not isinstance(row, dict):
                continue
            bid = _beat_key(row.get("beat"))
            t = row.get("t")
            length = row.get("len", 0.3)
            if bid and isinstance(t, (int, float)):
                t0 = float(t)
                windows[bid] = (t0, t0 + max(0.05, float(length)))
    beats_map = preset.get("beats")
    if isinstance(beats_map, dict):
        for k, val in beats_map.items():
            bid = _beat_key(k)
            if not bid or bid in windows:
                continue
            if isinstance(val, (int, float)):
                t0 = float(val)
                windows[bid] = (t0, t0 + 0.3)
            elif isinstance(val, list) and len(val) >= 2 and isinstance(val[0], (int, float)) and isinstance(val[1], (int, float)):
                windows[bid] = (float(val[0]), float(val[0]) + max(0.05, float(val[1])))
    return windows


def check_beat_clock(
    preset: dict[str, Any],
    chart: dict[str, Any] | None = None,
    tolerance: float = BEAT_CLOCK_TOLERANCE,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify beat-tagged layers and planned beat methods align with beat clock timestamps."""
    windows = _beat_windows(preset, chart)
    problems: list[str] = []
    if not windows:
        return True, [], {"beats_checked": 0}
    if _resolve_scale_tier(preset) == "micro" and tolerance == BEAT_CLOCK_TOLERANCE:
        tolerance = 0.20

    active_by_beat: dict[str, list[dict[str, Any]]] = {bid: [] for bid in windows}
    for idx, layer in enumerate(preset.get("layers") or []):
        if not isinstance(layer, dict):
            continue
        bid = _beat_key(layer.get("beat"))
        if not bid or bid not in windows:
            continue
        at = float(layer.get("at") or 0.0)
        end = at + _layer_life(layer)
        w0, w1 = windows[bid]
        overlaps = (end >= w0 - tolerance) and (at <= w1 + tolerance)
        if not overlaps:
            lname = layer.get("name") or f"#{idx}"
            problems.append(
                f"layer '{lname}' tagged beat '{bid}' plays at [{at:.2f}s, {end:.2f}s], "
                f"outside beat clock [{w0:.2f}s, {w1:.2f}s] (±{tolerance:.2f}s)"
            )
        else:
            active_by_beat[bid].append(layer)

    if isinstance(chart, dict):
        for row in chart.get("beats") or []:
            if not isinstance(row, dict):
                continue
            bid = _beat_key(row.get("beat"))
            planned = row.get("methods") or []
            if bid and planned and bid in windows and not active_by_beat.get(bid):
                w0, w1 = windows[bid]
                problems.append(
                    f"beat '{bid}' plans methods {planned} at [{w0:.2f}s, {w1:.2f}s], "
                    "but no tagged layer plays inside that beat clock window"
                )

    return len(problems) == 0, problems, {"beats_checked": len(windows)}


def evaluate(
    preset: dict[str, Any],
    frames_dir: str | None = None,
    chart: dict[str, Any] | None = None,
    view: str = "hero",
    fps: float = 24.0,
    frame_arrays: list[tuple[float, np.ndarray]] | None = None,
) -> dict[str, Any]:
    """Run all visual look and beat-clock checks and return a structured verdict."""
    loaded_arrays: list[tuple[float, np.ndarray]] = []
    if frame_arrays is not None:
        loaded_arrays = [(float(t), np.asarray(arr, dtype=np.float64)) for t, arr in frame_arrays]
    elif frames_dir:
        for idx, path in _collect_frames(frames_dir, view):
            with Image.open(path) as im:
                arr = np.asarray(im.convert("RGB").resize((320, 180), Image.Resampling.BILINEAR), dtype=np.float64)
            t = max(0.0, (idx - 1) / max(fps, 1.0))
            loaded_arrays.append((t, arr))

    ok_w, prob_w, info_w = check_whiteout(loaded_arrays, preset, fps=fps)
    ok_s, prob_s, info_s = check_saturation_burn(loaded_arrays, preset, fps=fps)
    ok_c, prob_c, info_c = check_contrast(loaded_arrays, preset)
    ok_b, prob_b, info_b = check_beat_clock(preset, chart)

    problems = prob_w + prob_s + prob_c + prob_b
    checks = [
        {"name": "anti_whiteout", "ok": ok_w, **info_w},
        {"name": "saturation_burn", "ok": ok_s, **info_s},
        {"name": "value_contrast", "ok": ok_c, **info_c},
        {"name": "beat_clock_alignment", "ok": ok_b, **info_b},
    ]
    ok = len(problems) == 0
    return {
        "schema": 1,
        "status": "pass" if ok else "fail",
        "summary": "look gate: all checks passed" if ok else f"look gate: {len(problems)} issue(s) — {problems[0]}",
        "next_action": "none" if ok else problems[0],
        "checks": checks,
        "problems": problems,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="look_gate.py")
    parser.add_argument("--preset", required=True)
    parser.add_argument("--frames", default=None)
    parser.add_argument("--chart", default=None)
    parser.add_argument("--view", default="hero")
    parser.add_argument("--fps", type=float, default=24.0)
    ns = parser.parse_args(argv)

    with open(ns.preset, encoding="utf-8") as fh:
        preset = json.load(fh)
    chart = None
    if ns.chart:
        with open(ns.chart, encoding="utf-8") as fh:
            chart = json.load(fh)

    res = evaluate(preset, frames_dir=ns.frames, chart=chart, view=ns.view, fps=ns.fps)
    print(json.dumps(res))
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
