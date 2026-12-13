"""gif_showcase.py — Animated GIF & 4-POV 2x2 Grid Showcase Generator for Parallax VFX.

Builds crisp, adaptive-palette animated GIFs (16–24 fps, loop=0) and synchronized
4-POV 2x2 comparison grids (+ high-res static peak PNG) from recorded VFX frame
directories produced by `kit/vfx/capture.py`.

Usage:
  Single-view hero GIF:
    python kit/vfx/gif_showcase.py --single <frames_dir> --view hero --out hero.gif [--width 720] [--fps 20]

  Synchronized 4-POV 2x2 Grid GIF (+ optional high-res peak PNG):
    python kit/vfx/gif_showcase.py --quad <frames_dir> --views hero,side,front,top \\
        --labels "HERO 3/4,SIDE PROFILE,FRONT BARREL,TOP OVERHEAD" \\
        --out quad_pov.gif [--peak-out quad_peak.png] [--width 960] [--fps 18]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

DEFAULT_VIEWS = ["hero", "side", "front", "top"]
DEFAULT_LABELS = ["HERO 3/4", "SIDE PROFILE", "FRONT BARREL", "TOP OVERHEAD"]
BG_COLOR = (10, 12, 18)
BADGE_BG = (12, 16, 26)
BADGE_BORDER = (90, 195, 255)
BADGE_TEXT = (240, 246, 255)
GAP = 4


def _collect_view_frames(frames_dir: str, view: str) -> dict[int, str]:
    """Return {frame_index: path} for <view>_NNN.(png|jpg|jpeg) in frames_dir."""
    out: dict[int, str] = {}
    if not frames_dir or not os.path.isdir(frames_dir):
        return out
    pat = re.compile(rf"^{re.escape(view)}_(\d+)\.(png|jpg|jpeg)$", re.IGNORECASE)
    for path in sorted(glob.glob(os.path.join(frames_dir, f"{view}_*.*"))):
        m = pat.match(os.path.basename(path))
        if m:
            out[int(m.group(1))] = path
    return out


def _subsample(indices: list[int], max_frames: int) -> list[int]:
    if max_frames <= 0 or len(indices) <= max_frames:
        return indices
    picks = [round(k * (len(indices) - 1) / (max_frames - 1)) for k in range(max_frames)]
    seen: set[int] = set()
    out: list[int] = []
    for p in picks:
        idx = indices[p]
        if idx not in seen:
            seen.add(idx)
            out.append(idx)
    return out


def _load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "arialbd.ttf",
        "DejaVuSans-Bold.ttf",
        "seguisb.ttf",
        "consolab.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/seguisb.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _draw_badge(im: Image.Image, text: str, font: ImageFont.ImageFont) -> None:
    if not text:
        return
    draw = ImageDraw.Draw(im)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad_x, pad_y = 8, 4
    x0, y0 = 8, 8
    x1, y1 = x0 + tw + pad_x * 2, y0 + th + pad_y * 2
    draw.rectangle((x0, y0, x1, y1), fill=BADGE_BG, outline=BADGE_BORDER, width=1)
    draw.text((x0 + pad_x - bbox[0], y0 + pad_y - bbox[1]), text, fill=BADGE_TEXT, font=font)


def _quantize_frame(rgb: Image.Image, colors: int = 256) -> Image.Image:
    """Quantize an RGB PIL image with Pillow's adaptive median-cut palette + Floyd-Steinberg dithering."""
    return rgb.quantize(
        colors=max(16, min(256, colors)),
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.FLOYDSTEINBERG,
    )


def _save_gif(frames: list[Image.Image], out_path: str, fps: float, colors: int = 256) -> int:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    duration_ms = max(20, int(round(1000.0 / max(1.0, fps))))
    paletted = [_quantize_frame(im, colors=colors) for im in frames]
    paletted[0].save(
        out_path,
        format="GIF",
        save_all=True,
        append_images=paletted[1:],
        duration=duration_ms,
        loop=0,
        optimize=True,
        disposal=2,
    )
    return os.path.getsize(out_path)


def _energy_score(rgb: Image.Image) -> float:
    """Score visual action energy of a frame (bright effect pixels, ignoring full-screen flash/invert/bw_ink frames)."""
    small = rgb.resize((128, 72), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.float32)
    luma = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
    clipped = float(((arr[..., 0] >= 248) & (arr[..., 1] >= 248) & (arr[..., 2] >= 248)).mean())
    if clipped > 0.65:
        return -1.0  # skip full-screen 1-frame white impact flash when selecting static showcase peak
    if float(luma.mean()) > 175.0 or float((luma > 210.0).mean()) > 0.50:
        return -1.0  # skip full-screen tinted invert / bw_ink impact freeze frames when selecting color action peak
    chroma = (arr.max(axis=2) - arr.min(axis=2)) / 255.0
    bright = np.clip((luma - 28.0) / 227.0, 0.0, 1.0)
    return float((bright * (0.45 + 0.55 * chroma)).mean())


def _compose_quad(
    tile_paths: list[str],
    labels: list[str],
    total_width: int,
    font: ImageFont.ImageFont,
) -> Image.Image:
    cell_w = max(64, (total_width - GAP * 3) // 2)
    tiles: list[Image.Image] = []
    cell_h = 0
    for path, label in zip(tile_paths, labels):
        with Image.open(path) as src:
            rgb = src.convert("RGB")
            sw, sh = rgb.size
            if cell_h == 0:
                cell_h = max(36, int(round(cell_w * sh / max(sw, 1))))
            tile = rgb.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
        _draw_badge(tile, label, font)
        tiles.append(tile)

    grid_w = cell_w * 2 + GAP * 3
    grid_h = cell_h * 2 + GAP * 3
    canvas = Image.new("RGB", (grid_w, grid_h), BG_COLOR)
    positions = [
        (GAP, GAP),
        (GAP * 2 + cell_w, GAP),
        (GAP, GAP * 2 + cell_h),
        (GAP * 2 + cell_w, GAP * 2 + cell_h),
    ]
    for tile, pos in zip(tiles, positions):
        canvas.paste(tile, pos)
    return canvas


def build_single_gif(
    frames_dir: str,
    view: str,
    out_path: str,
    width: int = 720,
    fps: float = 20.0,
    max_frames: int = 120,
    colors: int = 256,
    label: str | None = None,
) -> dict[str, Any]:
    """Generate a single-view animated GIF from `<frames_dir>/<view>_NNN.(png|jpg)`."""
    found = _collect_view_frames(frames_dir, view)
    if not found:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"gif_showcase: no {view}_NNN frames found in {frames_dir}",
            "next_action": f"record view '{view}' into {frames_dir} first",
        }
    indices = _subsample(sorted(found), max_frames)
    font = _load_font(max(12, width // 48)) if label else None
    frames: list[Image.Image] = []
    out_h = 0
    for idx in indices:
        with Image.open(found[idx]) as src:
            rgb = src.convert("RGB")
            sw, sh = rgb.size
            if out_h == 0:
                out_h = max(36, int(round(width * sh / max(sw, 1))))
            resized = rgb.resize((width, out_h), Image.Resampling.LANCZOS)
        if label and font is not None:
            _draw_badge(resized, label, font)
        frames.append(resized)

    size_bytes = _save_gif(frames, out_path, fps=fps, colors=colors)
    return {
        "schema": 1,
        "status": "pass",
        "mode": "single",
        "view": view,
        "out": out_path.replace("\\", "/"),
        "frames": len(frames),
        "fps": fps,
        "width": width,
        "height": out_h,
        "size_bytes": size_bytes,
        "summary": f"gif_showcase single ({view}): {len(frames)} frames @ {fps:g} fps -> {out_path.replace(chr(92), '/')} ({size_bytes // 1024} KB)",
        "next_action": "none",
    }


def build_quad_gif(
    frames_dir: str,
    views: list[str],
    labels: list[str] | None,
    out_path: str,
    width: int = 960,
    fps: float = 18.0,
    peak_out: str | None = None,
    peak_frame: int | None = None,
    peak_width: int | None = None,
    max_frames: int = 120,
    colors: int = 256,
) -> dict[str, Any]:
    """Generate a synchronized 4-POV 2x2 animated GIF (and optional high-res peak PNG)."""
    if len(views) != 4:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"gif_showcase --quad requires exactly 4 views (got {len(views)}: {views})",
            "next_action": "pass --views hero,side,front,top",
        }
    maps = [_collect_view_frames(frames_dir, v) for v in views]
    missing = [v for v, m in zip(views, maps) if not m]
    if missing:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"gif_showcase: missing recorded frames for view(s) {', '.join(missing)} in {frames_dir}",
            "next_action": "record all 4 views before running --quad",
        }
    common = sorted(set(maps[0]).intersection(*maps[1:]))
    if not common:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"gif_showcase: no shared frame indices across views {views} in {frames_dir}",
            "next_action": "ensure all 4 views are recorded with matching frame numbering",
        }

    resolved_labels = labels if labels and len(labels) == 4 else [v.upper() for v in views]
    indices = _subsample(common, max_frames)
    font = _load_font(max(12, width // 64))
    frames: list[Image.Image] = []
    best_idx = common[len(common) // 2]
    best_score = -2.0

    for idx in indices:
        tile_paths = [m[idx] for m in maps]
        grid = _compose_quad(tile_paths, resolved_labels, total_width=width, font=font)
        frames.append(grid)
        if peak_out and peak_frame is None:
            score = _energy_score(grid)
            if score > best_score:
                best_score = score
                best_idx = idx

    size_bytes = _save_gif(frames, out_path, fps=fps, colors=colors)
    grid_w, grid_h = frames[0].size

    chosen_peak = None
    peak_saved = None
    if peak_out:
        chosen_peak = peak_frame if (peak_frame is not None and peak_frame in common) else best_idx
        pw = peak_width or max(width, 1280)
        peak_font = _load_font(max(14, pw // 64))
        peak_img = _compose_quad([m[chosen_peak] for m in maps], resolved_labels, total_width=pw, font=peak_font)
        os.makedirs(os.path.dirname(os.path.abspath(peak_out)), exist_ok=True)
        peak_img.save(peak_out, format="PNG")
        peak_saved = peak_out.replace("\\", "/")

    result: dict[str, Any] = {
        "schema": 1,
        "status": "pass",
        "mode": "quad",
        "views": views,
        "labels": resolved_labels,
        "out": out_path.replace("\\", "/"),
        "frames": len(frames),
        "fps": fps,
        "width": grid_w,
        "height": grid_h,
        "size_bytes": size_bytes,
        "summary": (
            f"gif_showcase quad ({','.join(views)}): {len(frames)} frames @ {fps:g} fps -> "
            f"{out_path.replace(chr(92), '/')} ({size_bytes // 1024} KB)"
            + (f"; peak frame #{chosen_peak:03d} -> {peak_saved}" if peak_saved and chosen_peak is not None else "")
        ),
        "next_action": "none",
    }
    if peak_saved is not None:
        result["peak_out"] = peak_saved
        result["peak_frame"] = chosen_peak
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gif_showcase.py", description="Build animated GIF and 4-POV 2x2 grid showcases.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--single", metavar="DIR", help="Directory containing <view>_NNN.(png|jpg) frames for a single-view GIF")
    mode.add_argument("--quad", metavar="DIR", help="Directory containing 4-POV <view>_NNN.(png|jpg) frames for a 2x2 grid GIF")
    parser.add_argument("--view", default="hero", help="View name for --single (default: hero)")
    parser.add_argument("--views", default=",".join(DEFAULT_VIEWS), help="Comma-separated 4 views for --quad")
    parser.add_argument("--labels", default=None, help="Comma-separated 4 corner labels for --quad (or 1 badge for --single)")
    parser.add_argument("--out", required=True, help="Output animated .gif path")
    parser.add_argument("--peak-out", default=None, help="Optional static 4-POV peak .png output path (--quad)")
    parser.add_argument("--peak-frame", type=int, default=None, help="Optional explicit 1-based frame index for --peak-out")
    parser.add_argument("--peak-width", type=int, default=None, help="Optional width for --peak-out PNG (default: max(width, 1280))")
    parser.add_argument("--width", type=int, default=None, help="Output width in pixels (default: 720 single / 960 quad)")
    parser.add_argument("--fps", type=float, default=None, help="Output GIF FPS (default: 20 single / 18 quad)")
    parser.add_argument("--max-frames", type=int, default=120, help="Maximum frames to include (default: 120)")
    parser.add_argument("--colors", type=int, default=256, help="Adaptive palette colors 16..256 (default: 256)")
    ns = parser.parse_args(argv)

    if ns.single:
        res = build_single_gif(
            frames_dir=ns.single,
            view=ns.view,
            out_path=ns.out,
            width=ns.width or 720,
            fps=ns.fps or 20.0,
            max_frames=ns.max_frames,
            colors=ns.colors,
            label=ns.labels,
        )
    else:
        views = [v.strip() for v in ns.views.split(",") if v.strip()]
        labels = [s.strip() for s in ns.labels.split(",")] if ns.labels else None
        res = build_quad_gif(
            frames_dir=ns.quad,
            views=views,
            labels=labels,
            out_path=ns.out,
            width=ns.width or 960,
            fps=ns.fps or 18.0,
            peak_out=ns.peak_out,
            peak_frame=ns.peak_frame,
            peak_width=ns.peak_width,
            max_frames=ns.max_frames,
            colors=ns.colors,
        )

    print(json.dumps(res))
    return 0 if res.get("status") == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
