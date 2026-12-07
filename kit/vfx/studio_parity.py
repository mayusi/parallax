"""studio_parity.py — Automated Browser (Three.js) vs. Roblox Studio Parity Runner.

Aligns paired rendered frames across one or more camera views, evaluates the
quantitative parity contract (`kit/vfx/parity_gate.py` + `parity_spec.json`),
and emits:
  - <out>/<preset>_parity_report.json     (per-view SSIM, luminance ratio, p95 delta, clip delta, pass/fail)
  - <out>/<preset>_parity_diff_strip.png  (labeled Browser | Roblox Studio | 3x AbsDiff strip)
  - <out>/<preset>_side_by_side.gif       (looping synchronized Browser | Studio animated GIF)
  - Optional `--calibrate` recommendations for `parity_spec.json` / `player.js` ACES exposure & bloom gain.

Usage:
  python kit/vfx/studio_parity.py <preset> --browser <dir> --studio <dir>
      [--views hero,side,front,top] [--out <dir>] [--calibrate]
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
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gif_showcase as GS  # noqa: E402
import parity_gate as PG  # noqa: E402

DEFAULT_VIEWS = ["hero", "side", "front", "top"]
FRAME_RE = re.compile(r"^([A-Za-z0-9_-]+)_(\d+)\.(png|jpg|jpeg)$", re.IGNORECASE)
BG_COLOR = (10, 12, 18)
HEADER_BG = (18, 22, 32)
HEADER_TEXT = (235, 242, 255)


def _all_views_in(dirpath: str) -> set[str]:
    found: set[str] = set()
    if not dirpath or not os.path.isdir(dirpath):
        return found
    for path in glob.glob(os.path.join(dirpath, "*_*.*")):
        m = FRAME_RE.match(os.path.basename(path))
        if m:
            found.add(m.group(1))
    return found


def discover_views(browser_dir: str, studio_dir: str, requested_views: list[str] | None = None) -> list[str]:
    """Return ordered list of views that have paired frames in both browser_dir and studio_dir."""
    br_views = _all_views_in(browser_dir)
    st_views = _all_views_in(studio_dir)
    common = br_views & st_views
    if requested_views:
        matched = [v for v in requested_views if v in common]
        if matched:
            return matched
    # Fall back to common views in preferred order, then sorted alphabetically
    ordered = [v for v in DEFAULT_VIEWS if v in common]
    ordered += sorted(v for v in common if v not in ordered)
    return ordered


def _p95_signed_delta(browser_dir: str, studio_dir: str, view: str) -> float:
    br_map = PG._index_frames(browser_dir, view)
    st_map = PG._index_frames(studio_dir, view)
    common = sorted(set(br_map) & set(st_map))
    if not common:
        return 0.0
    deltas: list[float] = []
    for idx in common:
        br = PG._load_eval_rgb(br_map[idx])
        st = PG._load_eval_rgb(st_map[idx])
        deltas.append(float(np.percentile(PG._luma(br), 95)) - float(np.percentile(PG._luma(st), 95)))
    return round(sum(deltas) / len(deltas), 3)


def write_labeled_diff_strip(
    browser_dir: str,
    studio_dir: str,
    views: list[str],
    out_path: str,
    max_rows: int = 6,
) -> str | None:
    """Write a labeled Browser | Roblox Studio | 3x AbsDiff PNG comparison strip."""
    rows: list[tuple[str, int, np.ndarray, np.ndarray]] = []
    for view in views:
        br_map = PG._index_frames(browser_dir, view)
        st_map = PG._index_frames(studio_dir, view)
        common = sorted(set(br_map) & set(st_map))
        if not common:
            continue
        # Sample up to 2 frames per view (or more when there is only 1 view)
        per_view = max(1, max_rows // max(len(views), 1))
        if len(views) == 1:
            per_view = min(len(common), max_rows)
        if len(common) > per_view:
            picks = [common[round(k * (len(common) - 1) / max(per_view - 1, 1))] for k in range(per_view)]
        else:
            picks = common
        for idx in picks:
            rows.append((view, idx, PG._load_eval_rgb(br_map[idx]), PG._load_eval_rgb(st_map[idx])))

    if not rows:
        return None
    if len(rows) > max_rows:
        picks = [round(k * (len(rows) - 1) / (max_rows - 1)) for k in range(max_rows)]
        rows = [rows[i] for i in picks]

    w, h = PG.EVAL_SIZE
    header_h = 28
    gap = 3
    total_w = w * 3 + gap * 4
    total_h = header_h + len(rows) * (h + gap) + gap
    canvas = Image.new("RGB", (total_w, total_h), BG_COLOR)
    draw = ImageDraw.Draw(canvas)
    font = GS._load_font(13)
    draw.rectangle((0, 0, total_w, header_h), fill=HEADER_BG)
    cols = ["BROWSER (Three.js)", "ROBLOX STUDIO", "3x ABS DIFF"]
    for c_idx, title in enumerate(cols):
        cx = gap + c_idx * (w + gap)
        draw.text((cx + 8, 6), title, fill=HEADER_TEXT, font=font)

    badge_font = GS._load_font(11)
    for r_idx, (view, f_idx, br, st) in enumerate(rows):
        ry = header_h + gap + r_idx * (h + gap)
        diff = np.clip(np.abs(br - st) * 3.0, 0, 255).astype(np.uint8)
        br_im = Image.fromarray(br.astype(np.uint8))
        st_im = Image.fromarray(st.astype(np.uint8))
        df_im = Image.fromarray(diff)
        GS._draw_badge(br_im, f"{view.upper()} #{f_idx:03d}", badge_font)
        canvas.paste(br_im, (gap, ry))
        canvas.paste(st_im, (gap * 2 + w, ry))
        canvas.paste(df_im, (gap * 3 + w * 2, ry))

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path, format="PNG")
    return out_path.replace("\\", "/")


def write_side_by_side_gif(
    browser_dir: str,
    studio_dir: str,
    view: str,
    out_path: str,
    width: int = 960,
    fps: float = 18.0,
    max_frames: int = 96,
    colors: int = 256,
) -> dict[str, Any] | None:
    """Write a looping synchronized side-by-side Browser | Roblox Studio animated GIF."""
    br_map = PG._index_frames(browser_dir, view)
    st_map = PG._index_frames(studio_dir, view)
    common = sorted(set(br_map) & set(st_map))
    if not common:
        return None
    indices = GS._subsample(common, max_frames)
    gap = 4
    cell_w = max(96, (width - gap * 3) // 2)
    cell_h = 0
    font = GS._load_font(max(12, width // 64))
    frames: list[Image.Image] = []

    for idx in indices:
        with Image.open(br_map[idx]) as br_src, Image.open(st_map[idx]) as st_src:
            br_rgb = br_src.convert("RGB")
            st_rgb = st_src.convert("RGB")
            sw, sh = br_rgb.size
            if cell_h == 0:
                cell_h = max(54, int(round(cell_w * sh / max(sw, 1))))
            left = br_rgb.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            right = st_rgb.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
        GS._draw_badge(left, f"BROWSER (Three.js) · {view.upper()}", font)
        GS._draw_badge(right, f"ROBLOX STUDIO · {view.upper()}", font)
        canvas = Image.new("RGB", (cell_w * 2 + gap * 3, cell_h + gap * 2), BG_COLOR)
        canvas.paste(left, (gap, gap))
        canvas.paste(right, (gap * 2 + cell_w, gap))
        frames.append(canvas)

    size_bytes = GS._save_gif(frames, out_path, fps=fps, colors=colors)
    return {
        "out": out_path.replace("\\", "/"),
        "view": view,
        "frames": len(frames),
        "fps": fps,
        "width": frames[0].size[0],
        "height": frames[0].size[1],
        "size_bytes": size_bytes,
    }


def compute_calibration_advice(
    view_reports: dict[str, dict[str, Any]],
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Compute concrete ACES exposure & bloom gain adjustments when parity drifts."""
    tm = spec.get("tonemapping") or {}
    th = spec.get("parity_thresholds") or {}
    cur_exp = float(tm.get("exposure", 1.0))
    cur_bloom = float(tm.get("bloom_strength", 0.85))
    cur_thresh = float(tm.get("bloom_threshold", 1.0))

    ratio_min = float(th.get("luminance_ratio_min", 0.72))
    ratio_max = float(th.get("luminance_ratio_max", 1.38))
    p95_max = float(th.get("p95_highlight_delta_max", 32.0))
    clip_max = float(th.get("clipped_white_delta_max", 0.05))

    ratios = [float(r["metrics"]["luminance_ratio"]) for r in view_reports.values() if r.get("metrics", {}).get("paired_frames", 0) > 0]
    p95_abs = [float(r["metrics"]["p95_highlight_delta"]) for r in view_reports.values() if r.get("metrics", {}).get("paired_frames", 0) > 0]
    p95_signed = [float(r.get("p95_signed_delta", 0.0)) for r in view_reports.values() if r.get("metrics", {}).get("paired_frames", 0) > 0]
    clips = [float(r["metrics"]["clipped_white_delta"]) for r in view_reports.values() if r.get("metrics", {}).get("paired_frames", 0) > 0]

    mean_ratio = sum(ratios) / len(ratios) if ratios else 1.0
    max_p95 = max(p95_abs) if p95_abs else 0.0
    mean_signed_p95 = sum(p95_signed) / len(p95_signed) if p95_signed else 0.0
    max_clip = max(clips) if clips else 0.0

    sug_exp = cur_exp
    sug_bloom = cur_bloom
    sug_thresh = cur_thresh
    reasons: list[str] = []

    if not (ratio_min <= mean_ratio <= ratio_max):
        gain = max(0.25, min(4.0, 1.0 / max(mean_ratio, 0.05)))
        sug_exp = round(cur_exp * gain, 3)
        direction = "brighter" if mean_ratio > ratio_max else "darker"
        reasons.append(
            f"mean luminance_ratio={mean_ratio:.3f} outside [{ratio_min}, {ratio_max}] "
            f"(Browser is {direction} than Studio); scale ACES exposure {cur_exp:.2f} -> {sug_exp:.3f} (x{gain:.3f})"
        )

    if max_p95 > p95_max or max_clip > clip_max:
        if mean_signed_p95 >= 0:
            # Browser highlights are hotter than Studio -> damp bloom strength and nudge threshold up
            damp = max(0.35, 1.0 - min(0.55, (max_p95 / 255.0) * 0.9 + max_clip * 1.5))
            sug_bloom = round(max(0.20, cur_bloom * damp), 3)
            sug_thresh = round(min(1.6, cur_thresh + 0.15), 3)
            reasons.append(
                f"highlight overshoot (p95_delta={max_p95:.1f} > {p95_max}, clip_delta={max_clip:.3f}); "
                f"reduce bloom_strength {cur_bloom:.2f} -> {sug_bloom:.3f} and raise bloom_threshold {cur_thresh:.2f} -> {sug_thresh:.3f}"
            )
        else:
            # Browser highlights are cooler than Studio -> lift bloom strength slightly
            boost = min(1.65, 1.0 + min(0.5, (max_p95 / 255.0) * 0.9))
            sug_bloom = round(min(1.60, cur_bloom * boost), 3)
            sug_thresh = round(max(0.65, cur_thresh - 0.10), 3)
            reasons.append(
                f"highlight under-shoot (p95_signed={mean_signed_p95:.1f}); "
                f"raise bloom_strength {cur_bloom:.2f} -> {sug_bloom:.3f} and lower bloom_threshold {cur_thresh:.2f} -> {sug_thresh:.3f}"
            )

    ev_delta = round(math.log2(max(sug_exp, 1e-4) / max(cur_exp, 1e-4)), 3)
    needed = len(reasons) > 0
    return {
        "needed": needed,
        "current": {
            "exposure": cur_exp,
            "bloom_strength": cur_bloom,
            "bloom_threshold": cur_thresh,
        },
        "suggested": {
            "exposure": sug_exp,
            "exposure_ev_delta": ev_delta,
            "bloom_strength": sug_bloom,
            "bloom_threshold": sug_thresh,
        },
        "reasons": reasons,
        "parity_spec_patch": {
            "tonemapping": {
                "exposure": sug_exp,
                "bloom_strength": sug_bloom,
                "bloom_threshold": sug_thresh,
            }
        } if needed else {},
    }


def run_studio_parity(
    preset: str,
    browser_dir: str,
    studio_dir: str,
    views: list[str] | None = None,
    out_dir: str | None = None,
    calibrate: bool = False,
    spec_path: str = PG.DEFAULT_SPEC,
    fps: float = 18.0,
    width: int = 960,
) -> dict[str, Any]:
    """Run Browser vs. Roblox Studio parity comparison across aligned views."""
    spec = PG.load_spec(spec_path)
    stem = os.path.basename(preset)
    if stem.lower().endswith(".json"):
        stem = stem[:-5]
    target_out = out_dir or os.path.join("build", "vfx", "parity", stem)
    os.makedirs(target_out, exist_ok=True)

    matched_views = discover_views(browser_dir, studio_dir, views)
    if not matched_views:
        report = {
            "schema": 1,
            "preset": stem,
            "status": "fail",
            "summary": f"studio_parity {stem}: no paired frames found between {browser_dir} and {studio_dir}",
            "next_action": "record matching <view>_NNN.(png|jpg) frames in both Browser and Studio directories",
            "views": {},
            "overall": {"paired_views": 0, "paired_frames": 0},
            "problems": [f"no paired views found in browser={browser_dir} and studio={studio_dir}"],
        }
        report_path = os.path.join(target_out, f"{stem}_parity_report.json")
        with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, indent=2)
            fh.write("\n")
        report["report"] = report_path.replace("\\", "/")
        return report

    view_reports: dict[str, dict[str, Any]] = {}
    all_problems: list[str] = []
    for view in matched_views:
        cmp_res = PG.compare_frames(browser_dir, studio_dir, view=view, spec=spec)
        signed_p95 = _p95_signed_delta(browser_dir, studio_dir, view)
        v_probs = cmp_res["problems"]
        view_reports[view] = {
            "status": "pass" if not v_probs else "fail",
            "metrics": cmp_res["metrics"],
            "p95_signed_delta": signed_p95,
            "problems": v_probs,
        }
        for prob in v_probs:
            all_problems.append(f"{view}: {prob}")

    ssims = [r["metrics"]["mean_ssim"] for r in view_reports.values()]
    ratios = [r["metrics"]["luminance_ratio"] for r in view_reports.values()]
    p95s = [r["metrics"]["p95_highlight_delta"] for r in view_reports.values()]
    clips = [r["metrics"]["clipped_white_delta"] for r in view_reports.values()]
    total_frames = sum(r["metrics"]["paired_frames"] for r in view_reports.values())

    overall = {
        "paired_views": len(matched_views),
        "paired_frames": total_frames,
        "mean_ssim": round(sum(ssims) / len(ssims), 4),
        "min_ssim": round(min(ssims), 4),
        "mean_luminance_ratio": round(sum(ratios) / len(ratios), 4),
        "max_p95_highlight_delta": round(max(p95s), 3),
        "max_clipped_white_delta": round(max(clips), 4),
    }

    diff_strip_path = os.path.join(target_out, f"{stem}_parity_diff_strip.png")
    diff_saved = write_labeled_diff_strip(browser_dir, studio_dir, matched_views, diff_strip_path)

    gif_view = "hero" if "hero" in matched_views else matched_views[0]
    sbs_gif_path = os.path.join(target_out, f"{stem}_side_by_side.gif")
    sbs_gif = write_side_by_side_gif(browser_dir, studio_dir, gif_view, sbs_gif_path, width=width, fps=fps)

    ok = len(all_problems) == 0
    calibration = compute_calibration_advice(view_reports, spec) if calibrate else None

    report_path = os.path.join(target_out, f"{stem}_parity_report.json")
    report: dict[str, Any] = {
        "schema": 1,
        "preset": stem,
        "status": "pass" if ok else "fail",
        "summary": (
            f"studio_parity {stem} ({','.join(matched_views)}, {total_frames} paired frames): "
            + (
                f"PASS (mean_ssim={overall['mean_ssim']}, lum_ratio={overall['mean_luminance_ratio']})"
                if ok
                else f"FAIL — {len(all_problems)} issue(s): {all_problems[0]}"
            )
        ),
        "next_action": "none" if ok else "inspect parity diff strip / side-by-side GIF and apply --calibrate tonemapping adjustments",
        "overall": overall,
        "views": view_reports,
        "problems": all_problems,
        "report": report_path.replace("\\", "/"),
        "diff_strip": diff_saved,
        "side_by_side_gif": sbs_gif["out"] if sbs_gif else None,
    }
    if calibration is not None:
        report["calibration"] = calibration

    with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, indent=2)
        fh.write("\n")

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="studio_parity.py", description="Automated Browser vs. Roblox Studio parity runner.")
    parser.add_argument("preset", help="Preset name or path")
    parser.add_argument("--browser", required=True, help="Directory with Browser rendered <view>_NNN.(png|jpg) frames")
    parser.add_argument("--studio", required=True, help="Directory with Roblox Studio captured <view>_NNN.(png|jpg) frames")
    parser.add_argument("--views", default=",".join(DEFAULT_VIEWS), help="Comma-separated views to align (default: hero,side,front,top)")
    parser.add_argument("--out", default=None, help="Output directory for report, diff strip, and side-by-side GIF")
    parser.add_argument("--calibrate", action="store_true", help="Compute suggested ACES exposure & bloom gain adjustments")
    parser.add_argument("--spec", default=PG.DEFAULT_SPEC, help="Path to parity_spec.json")
    parser.add_argument("--fps", type=float, default=18.0, help="Side-by-side GIF FPS (default: 18)")
    parser.add_argument("--width", type=int, default=960, help="Side-by-side GIF width (default: 960)")
    ns = parser.parse_args(argv)

    views = [v.strip() for v in ns.views.split(",") if v.strip()] if ns.views else None
    res = run_studio_parity(
        preset=ns.preset,
        browser_dir=ns.browser,
        studio_dir=ns.studio,
        views=views,
        out_dir=ns.out,
        calibrate=ns.calibrate,
        spec_path=ns.spec,
        fps=ns.fps,
        width=ns.width,
    )
    print(json.dumps(res))
    return 0 if res.get("status") == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
