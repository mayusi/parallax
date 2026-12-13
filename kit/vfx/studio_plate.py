"""studio_plate.py — Museum-grade ArtStation studio plate & GIF exporter for Parallax VFX.

Renders clean, borderless pure-VFX animated hero GIFs and architectural matte-canvas
breakdown plates with zero HUD overlays or neon boxes stamped over the artwork.

Public API:
  - extract_palette_swatches(image_path, count=5)
  - select_climax_hero_frame(frames, preset_doc=None, fps=24.0, exclude_windows=None)
  - build_studio_hero_gif(frame_paths, out_gif, size=(960, 540), fps=24)
  - build_studio_plate(hero_path, beat_paths, light_path, out_png, title, subtitle, metrics_line=None, swatches=None)
  - build_gallery_sheet(items, out_png, cols=3, title=..., subtitle=...)
  - build_comparison_plate(pairs, out_png, left_label="v4.5", right_label="v5.0", ...)
  - export_mp4_if_available(frame_paths, out_mp4, fps=24, size=(1280, 720))
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFont

MATTE_BG = (9, 11, 16)          # #090b10 architectural obsidian matte
PANEL_BG = (13, 16, 23)         # #0d1017 subtle inset backplate
HAIRLINE = (38, 44, 58)         # #262c3a 1px hairline rule & panel frame
TEXT_PRIMARY = (242, 245, 251)  # #f2f5fb sleek title white
TEXT_MUTED = (146, 157, 178)    # #929db2 understated subtitle / captions
TEXT_DIM = (104, 115, 138)      # #68738a metrics & swatch hex labels

PLATE_W = 2400
PLATE_H = 1350
GALLERY_W = 2400
GALLERY_H = 1500
GALLERY_3X2_H = 1080
MOTION_STRIP_W = 2400
MOTION_STRIP_H = 880
STUDIO_GIF_FRAME_MS = 30              # exact 3 centiseconds -> 33.333 fps (zero GIF quantization stutter)
STUDIO_GIF_FPS = 1000.0 / 30.0
PLATE_HERO_BOX = (506, 156, 1894, 937)  # exact un-overlaid 1388x781 16:9 hero panel in 2400x1350 studio plates
MARGIN = 44

DEFAULT_BEAT_LABELS = ("01 · ONSET", "02 · CLIMAX", "03 · RESOLVE", "04 · STUDIO LIGHT")

_BOLD_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\calibrib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
)

_REGULAR_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\calibri.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)

_MONO_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\consola.ttf",
    r"C:\Windows\Fonts\lucon.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/System/Library/Fonts/Supplemental/Courier New.ttf",
)


def _load_font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if weight == "bold":
        candidates = _BOLD_FONT_CANDIDATES + _REGULAR_FONT_CANDIDATES
    elif weight == "mono":
        candidates = _MONO_FONT_CANDIDATES + _REGULAR_FONT_CANDIDATES
    else:
        candidates = _REGULAR_FONT_CANDIDATES + _BOLD_FONT_CANDIDATES
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, max(8, int(size)))
            except OSError:
                continue
    return ImageFont.load_default()


def _fit_cover(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Resize and center-crop img to fill (target_w, target_h) cleanly without distortion."""
    rgb = img.convert("RGB")
    sw, sh = rgb.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (target_w, target_h), PANEL_BG)
    scale = max(target_w / sw, target_h / sh)
    nw = max(target_w, int(round(sw * scale)))
    nh = max(target_h, int(round(sh * scale)))
    resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
    x0 = (nw - target_w) // 2
    y0 = (nh - target_h) // 2
    return resized.crop((x0, y0, x0 + target_w, y0 + target_h))


def _fit_contain(img: Image.Image, target_w: int, target_h: int, bg: tuple[int, int, int] = PANEL_BG) -> Image.Image:
    """Letterbox-fit img inside (target_w, target_h) preserving full framing."""
    rgb = img.convert("RGB")
    sw, sh = rgb.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (target_w, target_h), bg)
    scale = min(target_w / sw, target_h / sh)
    nw = max(1, min(target_w, int(round(sw * scale))))
    nh = max(1, min(target_h, int(round(sh * scale))))
    resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
    if nw == target_w and nh == target_h:
        return resized
    out = Image.new("RGB", (target_w, target_h), bg)
    out.paste(resized, ((target_w - nw) // 2, (target_h - nh) // 2))
    return out


def _truncate_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> str:
    if max_width <= 0 or not text:
        return ""
    if draw.textlength(text, font=font) <= max_width:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid].rstrip() + ell, font=font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() + ell) if lo > 0 else ""


def _rgb_to_hex(rgb: Sequence[int]) -> str:
    r = max(0, min(255, int(round(rgb[0]))))
    g = max(0, min(255, int(round(rgb[1]))))
    b = max(0, min(255, int(round(rgb[2]))))
    return f"#{r:02X}{g:02X}{b:02X}"


def resolve_plate_subtitle(preset_doc: dict[str, Any] | None, fallback_subtitle: str = "") -> str:
    """Resolve an editorial plate subtitle, preferring `meta.uniqueness_brief.metaphor`."""
    if isinstance(preset_doc, dict):
        meta = preset_doc.get("meta")
        if isinstance(meta, dict):
            brief = meta.get("uniqueness_brief")
            if isinstance(brief, dict):
                metaphor = brief.get("metaphor")
                if isinstance(metaphor, str) and metaphor.strip():
                    return f"{metaphor.strip()}  ·  Pure-VFX Studio Breakdown  ·  Parallax"
        if fallback_subtitle and fallback_subtitle.strip():
            return fallback_subtitle.strip()
        raw_cat = preset_doc.get("vfx_category") or preset_doc.get("category") or preset_doc.get("family")
        if isinstance(raw_cat, str) and raw_cat.strip():
            cat_clean = re.sub(r"[_-]+", " ", raw_cat).strip().title()
            if cat_clean.lower() not in ("real time vfx", "vfx"):
                return f"{cat_clean}  ·  Pure-VFX Studio Breakdown  ·  Parallax"
    if fallback_subtitle and fallback_subtitle.strip():
        return fallback_subtitle.strip()
    return "Pure-VFX Studio Breakdown  ·  Parallax"


def extract_palette_swatches(image_path: str, count: int = 5) -> list[dict[str, Any]]:
    """Extract dominant non-background VFX accent colors from a hero peak frame.

    Ignores dark/neutral studio cyclorama backdrops and dim grey shadows so the 5
    swatches spotlight the true signature colors of the VFX, returning deterministic
    swatches as `[{"rgb": [r, g, b], "hex": "#RRGGBB"}, ...]`.
    """
    n_target = max(1, int(count))
    with Image.open(image_path) as im:
        small = im.convert("RGB").resize((240, 135), Image.Resampling.LANCZOS)
        arr = np.asarray(small, dtype=np.float32)

    h, w, _ = arr.shape
    border_pixels = np.concatenate(
        [
            arr[: max(2, h // 10), :, :].reshape(-1, 3),
            arr[-max(2, h // 10) :, :, :].reshape(-1, 3),
            arr[:, : max(2, w // 12), :].reshape(-1, 3),
            arr[:, -max(2, w // 12) :, :].reshape(-1, 3),
        ],
        axis=0,
    )
    bg_rgb = np.median(border_pixels, axis=0)

    flat = arr.reshape(-1, 3)
    cmax = flat.max(axis=1)
    cmin = flat.min(axis=1)
    sat = np.where(cmax > 1e-3, (cmax - cmin) / np.maximum(cmax, 1e-3), 0.0)
    val = cmax / 255.0
    lum = (0.2126 * flat[:, 0] + 0.7152 * flat[:, 1] + 0.0722 * flat[:, 2]) / 255.0
    bg_dist = np.linalg.norm(flat - bg_rgb, axis=1)

    # Primary mask: reject dim dark-grey cyclorama & low-chroma shadow fringe pixels.
    not_dim_grey = ~((lum < 0.24) & (sat < 0.22))
    mask = (
        (bg_dist >= 34.0)
        & not_dim_grey
        & (((sat >= 0.20) & (val >= 0.28) & (lum >= 0.14)) | ((lum >= 0.42) & (bg_dist >= 48.0)))
    )
    candidates = flat[mask]

    # Secondary mask for silver / metallic chrome / sculptural matte-physical VFX.
    if len(candidates) < max(24, n_target * 6):
        mask2 = (bg_dist >= 24.0) & not_dim_grey & (lum >= 0.18)
        candidates = flat[mask2]
    # Relaxed mask for subtle monochrome / negative-space void VFX.
    if len(candidates) < max(16, n_target * 4):
        mask3 = (bg_dist >= 16.0) & (val >= 0.10)
        candidates = flat[mask3]
    if len(candidates) < n_target:
        # Final fallback: pick highest-contrast pixels against background.
        order = np.argsort(-bg_dist)
        candidates = flat[order[: max(n_target * 8, min(len(flat), 200))]]

    # Deterministic farthest-point seeding starting from highest chroma-weighted pixel.
    cand_max = candidates.max(axis=1)
    cand_min = candidates.min(axis=1)
    cand_sat = np.where(cand_max > 1e-3, (cand_max - cand_min) / np.maximum(cand_max, 1e-3), 0.0)
    cand_lum = (0.2126 * candidates[:, 0] + 0.7152 * candidates[:, 1] + 0.0722 * candidates[:, 2]) / 255.0
    seed_score = cand_sat * 0.65 + cand_lum * 0.35

    k = min(n_target, len(candidates))
    centroids = np.zeros((k, 3), dtype=np.float32)
    centroids[0] = candidates[int(np.argmax(seed_score))]
    for ci in range(1, k):
        dists = np.min(
            np.linalg.norm(candidates[:, None, :] - centroids[None, :ci, :], axis=2),
            axis=1,
        )
        # Bias farthest-point selection toward vivid luminous VFX colors rather than dim dark-grey pixels.
        weighted = dists * (0.40 + 0.38 * cand_sat + 0.22 * cand_lum)
        centroids[ci] = candidates[int(np.argmax(weighted))]

    # Deterministic Lloyd k-means refinement (12 iterations).
    labels = np.zeros(len(candidates), dtype=np.int32)
    for _ in range(12):
        dmat = np.linalg.norm(candidates[:, None, :] - centroids[None, :, :], axis=2)
        new_labels = np.argmin(dmat, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for ci in range(k):
            pts = candidates[labels == ci]
            if len(pts) > 0:
                centroids[ci] = pts.mean(axis=0)

    # Deduplicate overly close centroids while discarding dim neutral-grey shadow drift when brighter clusters exist.
    clusters: list[tuple[int, np.ndarray]] = []
    for ci in range(k):
        cnt = int(np.sum(labels == ci))
        if cnt > 0:
            clusters.append((cnt, centroids[ci]))
    clusters.sort(key=lambda item: -item[0])

    def _is_dim_grey(rgb: np.ndarray) -> bool:
        mx = float(rgb.max())
        mn = float(rgb.min())
        s = (mx - mn) / max(mx, 1e-3)
        l_val = (0.2126 * float(rgb[0]) + 0.7152 * float(rgb[1]) + 0.0722 * float(rgb[2])) / 255.0
        return l_val < 0.22 and s < 0.22

    vivid_clusters = [(cnt, rgb) for cnt, rgb in clusters if not _is_dim_grey(rgb)]
    active_clusters = vivid_clusters if vivid_clusters else clusters

    deduped: list[np.ndarray] = []
    for _, rgb in active_clusters:
        if all(float(np.linalg.norm(rgb - prev)) >= 22.0 for prev in deduped):
            deduped.append(rgb)

    # Pad cleanly if monochrome/flat frame yielded fewer than n_target distinct hues.
    if not deduped:
        deduped.append(np.array([180.0, 190.0, 210.0], dtype=np.float32))
    base = deduped[0]
    step_factors = (1.35, 0.78, 1.58, 0.62, 0.45)
    idx_step = 0
    while len(deduped) < n_target:
        fac = step_factors[idx_step % len(step_factors)]
        idx_step += 1
        synth = np.clip(base * fac + (20.0 if fac > 1.0 else 4.0), 36.0, 248.0)
        deduped.append(synth)

    deduped = deduped[:n_target]
    # Sort from brightest / most luminous highlight to deepest accent for editorial rhythm.
    deduped.sort(
        key=lambda c: -(0.2126 * float(c[0]) + 0.7152 * float(c[1]) + 0.0722 * float(c[2]))
    )

    swatches: list[dict[str, Any]] = []
    for c in deduped:
        rgb_int = [int(max(0, min(255, round(float(v))))) for v in c]
        swatches.append({"rgb": rgb_int, "hex": _rgb_to_hex(rgb_int)})
    return swatches


_CLIMAX_BEAT_TOKENS = (
    "climax", "strike", "peak", "rupture", "shatter", "barrage", "release",
    "deton", "collapse", "jet", "surge", "impact", "eruption", "lash", "whip",
)


def _in_time_windows(t_sec: float, windows: Sequence[tuple[float, float]] | None) -> bool:
    if not windows:
        return False
    for a, b in windows:
        if float(a) <= t_sec <= float(b):
            return True
    return False


def _climax_timeline_weight(
    t_sec: float,
    duration: float,
    preset_doc: dict[str, Any] | None,
) -> float:
    """Compute a smooth timeline weight biasing Hero selection toward Act III/IV climax beats.

    - Gently attenuates calm Act I opening frames (`u < 0.22`) when a multi-act storyboard exists.
    - Boosts frames inside Act III / early Act IV (`u in [0.44, 0.84]`) and around named climax beats.
    """
    dur = max(0.5, float(duration or 3.0))
    u = max(0.0, min(1.0, float(t_sec) / dur))

    meta = preset_doc.get("meta") if isinstance(preset_doc, dict) and isinstance(preset_doc.get("meta"), dict) else {}
    sb = meta.get("storyboard")
    acts: list[dict[str, Any]] = []
    if isinstance(sb, list):
        acts = [a for a in sb if isinstance(a, dict)]
    elif isinstance(sb, dict):
        acts = [a for a in sb.values() if isinstance(a, dict)]
    has_storyboard = len(acts) >= 3

    # Base temporal envelope: avoid empty intro/outro and bias multi-act presets toward Acts III/IV.
    if has_storyboard:
        if u < 0.22:
            weight = 0.42 + 1.1 * u
        elif u < 0.44:
            weight = 0.72 + 1.0 * (u - 0.22)
        elif u <= 0.84:
            # Peak plateau centered around u=0.64 (Act III / Act IV transition)
            weight = 1.25 + 0.35 * math.exp(-((u - 0.64) / 0.18) ** 2)
        else:
            weight = max(0.35, 1.10 - 3.6 * (u - 0.84))
    else:
        if u < 0.14:
            weight = 0.65 + 1.5 * u
        elif u <= 0.82:
            weight = 1.0 + 0.22 * math.exp(-((u - 0.56) / 0.24) ** 2)
        else:
            weight = max(0.45, 1.0 - 2.6 * (u - 0.82))

    # Additional Gaussian boost for explicitly authored climax beats or storyboard act timestamps.
    climax_ts: list[float] = []
    if isinstance(preset_doc, dict):
        beats = preset_doc.get("beats")
        if isinstance(beats, dict):
            for bname, bval in beats.items():
                bn = str(bname).lower()
                if any(tok in bn for tok in _CLIMAX_BEAT_TOKENS) or "act3" in bn or "act_3" in bn or "act4" in bn or "act_4" in bn:
                    if isinstance(bval, (int, float)) and not isinstance(bval, bool):
                        climax_ts.append(float(bval) + 0.18)
                    elif isinstance(bval, list) and bval and isinstance(bval[0], (int, float)):
                        span = float(bval[1]) if len(bval) >= 2 and isinstance(bval[1], (int, float)) else 0.4
                        climax_ts.append(float(bval[0]) + 0.45 * max(0.1, span))
        elif isinstance(beats, list):
            for row in beats:
                if not isinstance(row, dict) or not isinstance(row.get("t"), (int, float)):
                    continue
                bn = str(row.get("beat") or row.get("name") or "").lower()
                if any(tok in bn for tok in _CLIMAX_BEAT_TOKENS):
                    span = float(row.get("len") or 0.4)
                    climax_ts.append(float(row["t"]) + 0.45 * max(0.1, span))

    if climax_ts:
        peak_bonus = max(math.exp(-((t_sec - ct) / max(0.28, dur * 0.11)) ** 2) for ct in climax_ts)
        weight *= 1.0 + 0.42 * peak_bonus

    return float(weight)


def select_climax_hero_frame(
    frames: dict[int, str] | Sequence[str],
    preset_doc: dict[str, Any] | None = None,
    fps: float = 24.0,
    exclude_windows: Sequence[tuple[float, float]] | None = None,
) -> tuple[int, str] | None:
    """Climax-aware Hero frame selector weighting Act III/IV storyboard peaks + motion + visual energy."""
    if isinstance(frames, dict):
        fmap = {int(k): str(v) for k, v in frames.items() if v and os.path.isfile(str(v))}
    else:
        fmap = {i + 1: str(p) for i, p in enumerate(frames) if p and os.path.isfile(str(p))}
    if not fmap:
        return None

    indices = sorted(fmap)
    fps_eff = max(1.0, float(fps))
    duration = float((preset_doc or {}).get("duration") or max(0.5, (indices[-1] - 1) / fps_eff))

    # Filter out hard whiteout impact-flash windows when non-impact frames exist.
    candidates = [idx for idx in indices if not _in_time_windows(max(0.0, (idx - 1) / fps_eff), exclude_windows)]
    if not candidates:
        candidates = list(indices)

    # Downsample frames once for fast, deterministic visual + temporal motion scoring.
    thumbs: dict[int, np.ndarray] = {}
    for idx in indices:
        with Image.open(fmap[idx]) as im:
            thumbs[idx] = np.asarray(im.convert("RGB").resize((160, 90), Image.Resampling.BILINEAR), dtype=np.float32)

    base = thumbs[indices[0]]
    pos_by_idx = {idx: pos for pos, idx in enumerate(indices)}

    # Compute raw visual energy and local temporal motion energy for each candidate.
    vis_scores: dict[int, float] = {}
    mot_scores: dict[int, float] = {}
    for idx in candidates:
        arr = thumbs[idx]
        diff_bg = np.abs(arr - base).mean(axis=2) / 255.0
        fg = diff_bg > 0.045
        cmax = arr.max(axis=2) / 255.0
        cmin = arr.min(axis=2) / 255.0
        sat = np.where(cmax > 1e-3, (cmax - cmin) / np.maximum(cmax, 1e-3), 0.0)
        lum = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) / 255.0

        # Reward rich foreground mass + chroma vibrancy while gently penalizing blown-out white frames.
        fg_energy = float(diff_bg.mean())
        chroma_energy = float((sat * np.clip(lum * 1.4, 0.0, 1.0) * fg).mean()) if fg.any() else 0.0
        clip_frac = float((lum > 0.96).mean())
        clip_pen = max(0.15, 1.0 - max(0.0, clip_frac - 0.10) * 2.5)
        vis_scores[idx] = (fg_energy * 0.72 + chroma_energy * 0.58) * clip_pen

        pos = pos_by_idx[idx]
        prev_idx = indices[max(0, pos - 1)]
        next_idx = indices[min(len(indices) - 1, pos + 1)]
        d_prev = float(np.abs(arr - thumbs[prev_idx]).mean()) / 255.0
        d_next = float(np.abs(thumbs[next_idx] - arr).mean()) / 255.0
        mot_scores[idx] = 0.5 * (d_prev + d_next)

    max_vis = max(max(vis_scores.values(), default=0.0), 1e-6)
    max_mot = max(max(mot_scores.values(), default=0.0), 1e-6)

    best_idx = candidates[len(candidates) // 2]
    best_score = -1.0
    for idx in candidates:
        t_sec = max(0.0, (idx - 1) / fps_eff)
        v_norm = vis_scores[idx] / max_vis
        m_norm = mot_scores[idx] / max_mot
        tl_w = _climax_timeline_weight(t_sec, duration, preset_doc)
        # Visual presence dominates so an empty fast camera sweep never wins, boosted by motion + climax weight.
        score = (0.68 * v_norm + 0.32 * m_norm) * tl_w
        if score > best_score:
            best_score = score
            best_idx = idx

    return best_idx, fmap[best_idx]


def build_studio_hero_gif(
    frame_paths: Sequence[str],
    out_gif: str,
    size: tuple[int, int] = (960, 540),
    fps: float = STUDIO_GIF_FPS,
    duration_ms: int | None = None,
) -> dict[str, Any]:
    """Build a borderless, full-bleed high-color adaptive hero GIF with zero overlays.

    Defaults to exact 30 ms per frame (33.333 fps) to eliminate GIF centisecond quantization stutter.
    """
    valid_paths = [p for p in frame_paths if p and os.path.isfile(p)]
    if not valid_paths:
        return {"ok": False, "error": "no valid frame paths supplied", "out": None}

    tw, th = max(32, int(size[0])), max(32, int(size[1]))
    if duration_ms is not None:
        frame_ms = max(20, int(round(duration_ms)))
    else:
        fps_in = max(1.0, float(fps))
        # Quantize cleanly to GIF 10 ms centiseconds (33 / 33.333 fps -> exact 30 ms)
        frame_ms = max(20, int(round((1000.0 / fps_in) / 10.0) * 10))
    effective_fps = round(1000.0 / float(frame_ms), 3)

    quantized: list[Image.Image] = []
    for path in valid_paths:
        with Image.open(path) as im:
            frame = _fit_cover(im, tw, th)
            q = frame.quantize(
                colors=256,
                method=Image.Quantize.MEDIANCUT,
                dither=Image.Dither.FLOYDSTEINBERG,
            )
            quantized.append(q)

    os.makedirs(os.path.dirname(os.path.abspath(out_gif)), exist_ok=True)
    quantized[0].save(
        out_gif,
        format="GIF",
        save_all=True,
        append_images=quantized[1:],
        duration=frame_ms,
        loop=0,
        optimize=False,
        disposal=2,
    )
    return {
        "ok": True,
        "out": out_gif.replace("\\", "/"),
        "frames": len(quantized),
        "width": tw,
        "height": th,
        "fps": effective_fps,
        "duration_ms": frame_ms,
        "size_bytes": os.path.getsize(out_gif),
    }


def build_motion_strip(
    frame_paths: Sequence[str],
    out_png: str,
    count: int = 8,
    title: str = "MOTION STRIP",
    subtitle: str = "Sequential Animation Beat Audit · Zero HUD Overlays",
    fps: float = STUDIO_GIF_FPS,
) -> dict[str, Any]:
    """Render an 8-frame (4x2) sequential animation strip on #090b10 matte canvas (t0 -> t7)."""
    valid_paths = [p for p in frame_paths if p and os.path.isfile(p)]
    if not valid_paths:
        return {"ok": False, "error": "no valid frame paths supplied", "out": None}

    n_picks = max(2, int(count))
    n_total = len(valid_paths)
    idxs = [int(round(i * (n_total - 1) / max(1, n_picks - 1))) for i in range(n_picks)]
    fps_val = max(1.0, float(fps))

    n_cols = 4 if n_picks >= 4 else n_picks
    n_rows = max(1, int(math.ceil(n_picks / n_cols)))
    inner_w = MOTION_STRIP_W - 2 * MARGIN  # 2312
    col_gap = 20
    tile_w = (inner_w - (n_cols - 1) * col_gap) // n_cols  # 563 for 4 cols
    tile_h = int(round(tile_w * 9 / 16))                   # 317 for 4 cols
    caption_h = 28
    row_gap = 24
    header_rule_y = 122
    grid_top = header_rule_y + 24
    strip_h = grid_top + n_rows * (tile_h + caption_h) + (n_rows - 1) * row_gap + MARGIN

    canvas = Image.new("RGB", (MOTION_STRIP_W, strip_h), MATTE_BG)
    draw = ImageDraw.Draw(canvas)

    font_title = _load_font(28, weight="bold")
    font_sub = _load_font(14, weight="regular")
    font_cap = _load_font(13, weight="mono")

    clean_title = _truncate_text(draw, str(title or "MOTION STRIP").strip().upper(), font_title, inner_w)
    draw.text((MARGIN, MARGIN - 2), clean_title, fill=TEXT_PRIMARY, font=font_title)
    if subtitle:
        clean_sub = _truncate_text(draw, str(subtitle).strip(), font_sub, inner_w)
        draw.text((MARGIN, MARGIN + 36), clean_sub, fill=TEXT_MUTED, font=font_sub)
    draw.line([(MARGIN, header_rule_y), (MOTION_STRIP_W - MARGIN, header_rule_y)], fill=HAIRLINE, width=1)

    labels: list[str] = []
    picked_paths: list[str] = []
    caption_ys: list[int] = []
    for k, fidx in enumerate(idxs):
        row = k // n_cols
        col = k % n_cols
        tx = MARGIN + col * (tile_w + col_gap)
        ty = grid_top + row * (tile_h + caption_h + row_gap)
        src = valid_paths[fidx]
        picked_paths.append(src)
        with Image.open(src) as im:
            tile = _fit_cover(im, tile_w, tile_h)
        canvas.paste(tile, (tx, ty))
        _draw_hairline_frame(draw, tx, ty, tile_w, tile_h)
        t_sec = fidx / fps_val
        lbl = f"{k + 1:02d} · t={t_sec:.2f}s (f{fidx + 1:02d})"
        labels.append(lbl)
        cy = ty + tile_h + 8
        caption_ys.append(cy)
        draw.text((tx, cy), _truncate_text(draw, lbl, font_cap, tile_w), fill=TEXT_MUTED, font=font_cap)

    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    canvas.save(out_png, format="PNG")
    return {
        "ok": True,
        "out": out_png.replace("\\", "/"),
        "width": MOTION_STRIP_W,
        "height": strip_h,
        "count": len(idxs),
        "cols": n_cols,
        "rows": n_rows,
        "frames": picked_paths,
        "labels": labels,
        "caption_ys": caption_ys,
    }


def _normalize_beat_entries(
    beat_paths: Sequence[str | tuple[str, str] | dict[str, str]],
    light_path: str | None,
) -> list[tuple[str, str]]:
    """Normalize beat inputs + studio light frame into exactly 4 (label, path) tuples."""
    entries: list[tuple[str, str]] = []
    for i, item in enumerate(beat_paths[:3]):
        default_lbl = DEFAULT_BEAT_LABELS[i] if i < 3 else f"0{i + 1} · BEAT"
        if isinstance(item, dict):
            lbl = str(item.get("label") or default_lbl).strip().upper()
            path = str(item.get("path") or "")
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            lbl = str(item[0] or default_lbl).strip().upper()
            path = str(item[1] or "")
        else:
            lbl = default_lbl
            path = str(item or "")
        if path:
            entries.append((lbl, path))

    while len(entries) < 3 and entries:
        entries.append((DEFAULT_BEAT_LABELS[len(entries)], entries[-1][1]))

    if light_path:
        entries.append((DEFAULT_BEAT_LABELS[3], str(light_path)))
    elif len(beat_paths) >= 4:
        item = beat_paths[3]
        if isinstance(item, dict):
            entries.append((str(item.get("label") or DEFAULT_BEAT_LABELS[3]).strip().upper(), str(item.get("path") or "")))
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            entries.append((str(item[0] or DEFAULT_BEAT_LABELS[3]).strip().upper(), str(item[1] or "")))
        else:
            entries.append((DEFAULT_BEAT_LABELS[3], str(item or "")))
    elif entries:
        entries.append((DEFAULT_BEAT_LABELS[3], entries[-1][1]))

    return entries[:4]


def _draw_hairline_frame(
    draw: ImageDraw.ImageDraw,
    x0: int,
    y0: int,
    w: int,
    h: int,
    color: tuple[int, int, int] = HAIRLINE,
) -> None:
    draw.rectangle([x0 - 1, y0 - 1, x0 + w, y0 + h], outline=color, width=1)


def build_studio_plate(
    hero_path: str,
    beat_paths: Sequence[str | tuple[str, str] | dict[str, str]],
    light_path: str | None,
    out_png: str,
    title: str,
    subtitle: str = "",
    metrics_line: str | None = None,
    swatches: Sequence[dict[str, Any]] | None = None,
    preset_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Render a museum-grade 2400x1350 ArtStation breakdown plate on #090b10 matte canvas.

    Layout:
      - 44px outer matte margin on all sides
      - Clean architectural header: uppercase title, muted subtitle, optional metrics line,
        5 extracted palette swatch chips with hex codes, and a 1px #262c3a hairline rule
      - Large 16:9 Pure-VFX Hero Beauty panel with ZERO text/badges overlaid on the artwork
      - Bottom 4-panel strip (01 · ONSET, 02 · CLIMAX, 03 · RESOLVE, 04 · STUDIO LIGHT)
        with understated captions placed strictly beneath each frame in the matte margin
    """
    if not hero_path or not os.path.isfile(hero_path):
        return {"ok": False, "error": f"hero_path not found: {hero_path}", "out": None}

    palette = list(swatches) if swatches else extract_palette_swatches(hero_path, count=5)
    palette = palette[:5]

    canvas = Image.new("RGB", (PLATE_W, PLATE_H), MATTE_BG)
    draw = ImageDraw.Draw(canvas)

    font_title = _load_font(30, weight="bold")
    font_sub = _load_font(15, weight="regular")
    font_meta = _load_font(12, weight="mono")
    font_hex = _load_font(12, weight="mono")
    font_caption = _load_font(13, weight="regular")

    # 1. Header zone (y = 44..132)
    swatch_w = 104
    swatch_h = 34
    swatch_gap = 14
    n_sw = len(palette)
    swatch_block_w = n_sw * swatch_w + max(0, n_sw - 1) * swatch_gap
    swatch_x0 = PLATE_W - MARGIN - swatch_block_w

    max_title_w = max(400, swatch_x0 - MARGIN - 40)
    clean_title = _truncate_text(draw, str(title or "PARALLAX VFX").strip().upper(), font_title, max_title_w)
    draw.text((MARGIN, MARGIN - 2), clean_title, fill=TEXT_PRIMARY, font=font_title)

    sub_text = str(subtitle or "").strip()
    if preset_doc is not None and (not sub_text or sub_text.lower().startswith("real time vfx")):
        sub_text = resolve_plate_subtitle(preset_doc, fallback_subtitle=sub_text)
    if sub_text:
        clean_sub = _truncate_text(draw, sub_text, font_sub, max_title_w)
        draw.text((MARGIN, MARGIN + 38), clean_sub, fill=TEXT_MUTED, font=font_sub)

    if metrics_line:
        clean_meta = _truncate_text(draw, str(metrics_line).strip(), font_meta, max_title_w)
        draw.text((MARGIN, MARGIN + 62), clean_meta, fill=TEXT_DIM, font=font_meta)

    # Right-aligned 5 color-palette swatch chips + hex labels
    chip_y = MARGIN + 4
    for i, sw in enumerate(palette):
        rgb_raw = sw.get("rgb", [180, 185, 195])
        rgb = (int(rgb_raw[0]), int(rgb_raw[1]), int(rgb_raw[2]))
        hex_code = str(sw.get("hex") or _rgb_to_hex(rgb)).upper()
        sx = swatch_x0 + i * (swatch_w + swatch_gap)
        draw.rounded_rectangle(
            [sx, chip_y, sx + swatch_w, chip_y + swatch_h],
            radius=5,
            fill=rgb,
            outline=HAIRLINE,
            width=1,
        )
        hw = draw.textlength(hex_code, font=font_hex)
        draw.text((sx + (swatch_w - hw) / 2.0, chip_y + swatch_h + 7), hex_code, fill=TEXT_MUTED, font=font_hex)

    # 1px hairline rule separating header from artwork
    header_rule_y = 132
    draw.line([(MARGIN, header_rule_y), (PLATE_W - MARGIN, header_rule_y)], fill=HAIRLINE, width=1)

    # 2. Bottom 4-panel strip geometry (exact 16:9 tiles spanning full inner width 2312px)
    inner_w = PLATE_W - 2 * MARGIN  # 2312
    strip_gap = 20
    tile_w = (inner_w - 3 * strip_gap) // 4  # 563
    tile_h = int(round(tile_w * 9 / 16))     # 317
    caption_h = 28
    strip_y = PLATE_H - MARGIN - caption_h - tile_h  # 961

    # 3. Hero Beauty Panel (exact 16:9 centered between header rule and bottom strip; ZERO overlays)
    hero_top_gap = 24
    hero_bot_gap = 24
    avail_hero_h = strip_y - header_rule_y - hero_top_gap - hero_bot_gap  # 781
    hero_h = max(360, avail_hero_h)
    hero_w = min(inner_w, int(round(hero_h * 16 / 9)))
    hero_h = int(round(hero_w * 9 / 16))
    hero_x = (PLATE_W - hero_w) // 2
    hero_y = header_rule_y + hero_top_gap + (avail_hero_h - hero_h) // 2

    with Image.open(hero_path) as im_hero:
        hero_img = _fit_cover(im_hero, hero_w, hero_h)
    canvas.paste(hero_img, (hero_x, hero_y))
    _draw_hairline_frame(draw, hero_x, hero_y, hero_w, hero_h)

    # 4. Paste bottom 4-panel strip with captions strictly beneath each frame
    strip_entries = _normalize_beat_entries(beat_paths, light_path)
    if not strip_entries:
        strip_entries = [(lbl, hero_path) for lbl in DEFAULT_BEAT_LABELS]
    while len(strip_entries) < 4:
        strip_entries.append((DEFAULT_BEAT_LABELS[len(strip_entries)], hero_path))

    caption_y = strip_y + tile_h + 10
    for i, (lbl, img_path) in enumerate(strip_entries[:4]):
        tx = MARGIN + i * (tile_w + strip_gap)
        if img_path and os.path.isfile(img_path):
            with Image.open(img_path) as im_tile:
                tile_img = _fit_cover(im_tile, tile_w, tile_h)
        else:
            tile_img = Image.new("RGB", (tile_w, tile_h), PANEL_BG)
        canvas.paste(tile_img, (tx, strip_y))
        _draw_hairline_frame(draw, tx, strip_y, tile_w, tile_h)
        clean_cap = _truncate_text(draw, lbl, font_caption, tile_w)
        draw.text((tx, caption_y), clean_cap, fill=TEXT_MUTED, font=font_caption)

    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    canvas.save(out_png, format="PNG")
    return {
        "ok": True,
        "out": out_png.replace("\\", "/"),
        "width": PLATE_W,
        "height": PLATE_H,
        "swatches": palette,
        "hero_box": [hero_x, hero_y, hero_x + hero_w, hero_y + hero_h],
        "strip_y": strip_y,
        "strip_tile_size": [tile_w, tile_h],
        "caption_y": caption_y,
        "subtitle": sub_text,
        "labels": [lbl for lbl, _ in strip_entries[:4]],
    }


def build_gallery_sheet(
    items: Sequence[dict[str, Any] | tuple[str, str] | str],
    out_png: str,
    cols: int = 3,
    title: str = "PARALLAX VFX — STUDIO GALLERY",
    subtitle: str = "Pure-VFX Studio Captures · Roblox Parity Ready",
    size: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Render a clean ArtStation portfolio contact sheet on #090b10 matte canvas.

    Defaults to 2400x1500 (3x3), and accepts explicit `size=(2400, 1080)` for panoramic 3x2 sheets.
    Every frame has a crisp 1px hairline border with captions strictly beneath the image.
    """
    normalized: list[dict[str, str]] = []
    for idx, item in enumerate(items):
        if isinstance(item, dict):
            path = str(item.get("image") or item.get("path") or "")
            t = str(item.get("title") or item.get("label") or f"ITEM {idx + 1:02d}")
            sub = str(item.get("subtitle") or "")
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            path = str(item[0] or "")
            t = str(item[1] or f"ITEM {idx + 1:02d}")
            sub = str(item[2]) if len(item) >= 3 else ""
        else:
            path = str(item or "")
            stem = os.path.splitext(os.path.basename(path))[0]
            t = stem.replace("_", " ").upper() or f"ITEM {idx + 1:02d}"
            sub = ""
        normalized.append({"image": path, "title": t.strip().upper(), "subtitle": sub.strip()})

    if not normalized:
        return {"ok": False, "error": "no gallery items provided", "out": None}

    n_cols = max(1, int(cols))
    n_rows = max(1, int(math.ceil(len(normalized) / n_cols)))
    gal_w = int(size[0]) if size else GALLERY_W
    gal_h = int(size[1]) if size else GALLERY_H

    canvas = Image.new("RGB", (gal_w, gal_h), MATTE_BG)
    draw = ImageDraw.Draw(canvas)

    font_title = _load_font(30, weight="bold")
    font_sub = _load_font(15, weight="regular")
    font_card_title = _load_font(15, weight="bold")
    font_card_sub = _load_font(12, weight="regular")

    # Header
    inner_w = gal_w - 2 * MARGIN
    clean_title = _truncate_text(draw, str(title or "").strip().upper(), font_title, inner_w)
    draw.text((MARGIN, MARGIN - 2), clean_title, fill=TEXT_PRIMARY, font=font_title)
    if subtitle:
        clean_sub = _truncate_text(draw, str(subtitle).strip(), font_sub, inner_w)
        draw.text((MARGIN, MARGIN + 38), clean_sub, fill=TEXT_MUTED, font=font_sub)

    header_rule_y = 122
    draw.line([(MARGIN, header_rule_y), (gal_w - MARGIN, header_rule_y)], fill=HAIRLINE, width=1)

    # Grid layout preserving 16:9 frames and generous caption margin below every card
    grid_top = header_rule_y + 28
    grid_h = gal_h - MARGIN - grid_top
    col_gap = 28
    row_gap = 30
    has_sub = any(bool(it["subtitle"]) for it in normalized)
    caption_block_h = 46 if has_sub else 28

    max_tile_w = (inner_w - (n_cols - 1) * col_gap) // n_cols
    max_tile_h = (grid_h - (n_rows - 1) * row_gap) // n_rows - caption_block_h
    max_tile_h = max(90, max_tile_h)

    tile_w = min(max_tile_w, int(round(max_tile_h * 16 / 9)))
    tile_h = int(round(tile_w * 9 / 16))
    if tile_h > max_tile_h:
        tile_h = max_tile_h
        tile_w = int(round(tile_h * 16 / 9))

    total_grid_w = n_cols * tile_w + (n_cols - 1) * col_gap
    total_grid_h = n_rows * (tile_h + caption_block_h) + (n_rows - 1) * row_gap
    origin_x = (gal_w - total_grid_w) // 2
    origin_y = grid_top + max(0, (grid_h - total_grid_h) // 2)

    card_boxes: list[dict[str, Any]] = []
    for idx, item in enumerate(normalized):
        row = idx // n_cols
        col = idx % n_cols
        cx = origin_x + col * (tile_w + col_gap)
        cy = origin_y + row * (tile_h + caption_block_h + row_gap)

        img_path = item["image"]
        if img_path and os.path.isfile(img_path):
            with Image.open(img_path) as im:
                tile = _fit_cover(im, tile_w, tile_h)
        else:
            tile = Image.new("RGB", (tile_w, tile_h), PANEL_BG)

        canvas.paste(tile, (cx, cy))
        _draw_hairline_frame(draw, cx, cy, tile_w, tile_h)

        ty = cy + tile_h + 10
        ct = _truncate_text(draw, item["title"], font_card_title, tile_w)
        draw.text((cx, ty), ct, fill=TEXT_PRIMARY, font=font_card_title)
        if item["subtitle"]:
            cs = _truncate_text(draw, item["subtitle"], font_card_sub, tile_w)
            draw.text((cx, ty + 20), cs, fill=TEXT_MUTED, font=font_card_sub)

        card_boxes.append({"title": item["title"], "image_box": [cx, cy, cx + tile_w, cy + tile_h], "caption_y": ty})

    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    canvas.save(out_png, format="PNG")
    return {
        "ok": True,
        "out": out_png.replace("\\", "/"),
        "width": gal_w,
        "height": gal_h,
        "cols": n_cols,
        "rows": n_rows,
        "count": len(normalized),
        "cards": card_boxes,
    }


def _preset_stem_from_plate(path: str) -> str:
    base = os.path.splitext(os.path.basename(path))[0]
    for suffix in ("_studio_plate", "_hero", "_peak"):
        if base.lower().endswith(suffix):
            return base[: -len(suffix)]
    return base


def _load_preset_metadata(stem: str, effects_dir: str | None) -> tuple[str, str]:
    """Return (title, subtitle) derived from matching preset JSON metaphor if available."""
    default_title = re.sub(r"[_-]+", " ", stem).strip().upper() or "PARALLAX VFX"
    if not effects_dir or not stem:
        return default_title, "Pure-VFX Studio Capture · Roblox Parity"
    cand = os.path.join(effects_dir, f"{stem}.json")
    if not os.path.isfile(cand):
        return default_title, "Pure-VFX Studio Capture · Roblox Parity"
    try:
        with open(cand, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return default_title, "Pure-VFX Studio Capture · Roblox Parity"
    raw_title = doc.get("title") if isinstance(doc, dict) else None
    title = str(raw_title).strip().upper() if isinstance(raw_title, str) and raw_title.strip() else default_title
    meta = doc.get("meta") if isinstance(doc, dict) else None
    brief = meta.get("uniqueness_brief") if isinstance(meta, dict) else None
    metaphor = brief.get("metaphor") if isinstance(brief, dict) else None
    if isinstance(metaphor, str) and metaphor.strip():
        return title, f"{metaphor.strip()} · Roblox Parity"
    cat = doc.get("vfx_category") or doc.get("category") or doc.get("family")
    if isinstance(cat, str) and cat.strip():
        return title, f"{re.sub(r'[_-]+', ' ', cat).strip().title()} · Roblox Parity"
    return title, "Pure-VFX Studio Capture · Roblox Parity"


def extract_hero_from_plate(image_path: str, out_path: str) -> str:
    """Extract clean un-overlaid hero panel from a 2400x1350 studio plate, or pass raw images through."""
    with Image.open(image_path) as im:
        w, h = im.size
        base = os.path.basename(image_path).lower()
        if (w, h) == (PLATE_W, PLATE_H) and ("studio_plate" in base or im.getpixel((10, 10)) == MATTE_BG):
            im.crop(PLATE_HERO_BOX).save(out_path, format="PNG")
            return out_path
    return image_path


def _resolve_gallery_input(spec: str | dict[str, Any], effects_dir: str | None) -> dict[str, str] | None:
    """Resolve a studio dir, studio_plate PNG, raw image, or 'path::TITLE::SUBTITLE' into a gallery entry."""
    explicit_title = ""
    explicit_sub = ""
    if isinstance(spec, dict):
        raw_path = str(spec.get("image") or spec.get("path") or "").strip()
        explicit_title = str(spec.get("title") or spec.get("label") or "").strip()
        explicit_sub = str(spec.get("subtitle") or "").strip()
    else:
        raw_str = str(spec or "").strip()
        parts = raw_str.split("::")
        raw_path = parts[0].strip()
        if len(parts) >= 2:
            explicit_title = parts[1].strip()
        if len(parts) >= 3:
            explicit_sub = parts[2].strip()

    if not raw_path:
        return None

    img_path = raw_path
    if os.path.isdir(raw_path):
        plates = sorted(glob.glob(os.path.join(raw_path, "*_studio_plate.png")))
        if plates:
            img_path = plates[0]
        else:
            pngs = sorted(glob.glob(os.path.join(raw_path, "*.png")))
            if not pngs:
                return None
            img_path = pngs[0]
    elif not os.path.isfile(raw_path):
        return None

    stem = _preset_stem_from_plate(img_path)
    auto_title, auto_sub = _load_preset_metadata(stem, effects_dir)
    return {
        "image": img_path,
        "title": (explicit_title or auto_title).upper(),
        "subtitle": explicit_sub or auto_sub,
    }


def build_gallery_from_inputs(
    inputs: Sequence[str | dict[str, Any]],
    out_png: str,
    cols: int = 3,
    title: str = "PARALLAX VFX — PRO STUDIO GALLERY",
    subtitle: str = "Pure-VFX Studio Captures · Zero R6 Rig · 100% Roblox Parity",
    size: tuple[int, int] | None = None,
    effects_dir: str | None = os.path.join("assets", "effects"),
) -> dict[str, Any]:
    """Compose a 2400x1080 (3x2) or 2400x1500 (3x3) ArtStation Gallery Sheet from studio plates or dirs."""
    resolved: list[dict[str, str]] = []
    missing: list[str] = []
    for raw in inputs:
        entry = _resolve_gallery_input(raw, effects_dir=effects_dir)
        if entry is None:
            missing.append(str(raw))
        else:
            resolved.append(entry)

    if not resolved:
        return {"ok": False, "error": f"no valid studio plates/images resolved from inputs ({missing})", "out": None}

    n_cols = max(1, int(cols))
    target_size = size
    if target_size is None:
        n_rows = max(1, int(math.ceil(len(resolved) / n_cols)))
        target_size = (GALLERY_W, GALLERY_3X2_H) if (n_cols >= 3 and n_rows <= 2) else (GALLERY_W, GALLERY_H)

    with tempfile.TemporaryDirectory(prefix="vfx_studio_gal_") as tmp:
        sheet_items: list[dict[str, str]] = []
        for idx, item in enumerate(resolved):
            crop_dst = os.path.join(tmp, f"hero_{idx:02d}.png")
            hero_img = extract_hero_from_plate(item["image"], crop_dst)
            sheet_items.append({"image": hero_img, "title": item["title"], "subtitle": item["subtitle"]})
        res = build_gallery_sheet(
            sheet_items,
            out_png,
            cols=n_cols,
            title=title,
            subtitle=subtitle,
            size=target_size,
        )
    if missing:
        res["skipped_inputs"] = missing
    return res


def export_mp4_if_available(
    frame_paths: Sequence[str],
    out_mp4: str,
    fps: float = STUDIO_GIF_FPS,
    size: tuple[int, int] = (1280, 720),
    target_fps: int = 60,
) -> dict[str, Any]:
    """Emit a crisp 60 fps H.264 MP4 when ffmpeg is available on PATH; never fail if missing."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "skipped": True, "reason": "ffmpeg not found on PATH", "out": None}

    valid_paths = [p for p in frame_paths if p and os.path.isfile(p)]
    if not valid_paths:
        return {"ok": False, "skipped": True, "reason": "no valid frame paths supplied", "out": None}

    tw, th = max(32, int(size[0])), max(32, int(size[1]))
    # H.264 yuv420p requires even dimensions.
    tw -= tw % 2
    th -= th % 2
    fps_in = max(1.0, float(fps))
    out_fps = max(1, int(round(target_fps))) if target_fps and target_fps > 0 else int(round(fps_in))
    fps_in_str = str(int(round(fps_in))) if abs(fps_in - round(fps_in)) < 1e-4 else f"{fps_in:.3f}"

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="vfx_studio_mp4_") as tmp:
        for i, src in enumerate(valid_paths):
            dst = os.path.join(tmp, f"f_{i:05d}.png")
            with Image.open(src) as im:
                _fit_cover(im, tw, th).save(dst, format="PNG")

        def _build_cmd(use_blend: bool) -> list[str]:
            cmd = [
                ffmpeg,
                "-y",
                "-framerate",
                fps_in_str,
                "-i",
                os.path.join(tmp, "f_%05d.png"),
            ]
            if use_blend and out_fps > fps_in + 1.0:
                cmd += ["-vf", f"minterpolate=fps={out_fps}:mi_mode=blend"]
            elif out_fps != int(round(fps_in)):
                cmd += ["-r", str(out_fps)]
            cmd += [
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-crf",
                "16",
                "-movflags",
                "+faststart",
                out_mp4,
            ]
            return cmd

        try:
            proc = subprocess.run(_build_cmd(use_blend=True), capture_output=True, text=True, check=False, timeout=120)
            if proc.returncode != 0 or not os.path.isfile(out_mp4):
                proc = subprocess.run(_build_cmd(use_blend=False), capture_output=True, text=True, check=False, timeout=120)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "skipped": True, "reason": str(exc), "out": None}

        if proc.returncode != 0 or not os.path.isfile(out_mp4):
            err = (proc.stderr or proc.stdout or "ffmpeg failed").strip()[-240:]
            return {"ok": False, "skipped": True, "reason": err, "out": None}

    return {
        "ok": True,
        "skipped": False,
        "out": out_mp4.replace("\\", "/"),
        "frames": len(valid_paths),
        "width": tw,
        "height": th,
        "fps": out_fps,
        "source_fps": round(fps_in, 3),
        "size_bytes": os.path.getsize(out_mp4),
    }


def build_comparison_plate(
    pairs: Sequence[dict[str, Any] | tuple[str, str] | tuple[str, str, str]],
    out_png: str,
    left_label: str = "v4.5",
    right_label: str = "v5.0",
    title: str = "PARALLAX VFX — v4.5 vs v5.0 UPGRADE COMPARISON",
    subtitle: str = "Side-by-Side Pure-VFX Studio Comparison · Zero HUD Overlays · 100% Roblox Parity",
    size: tuple[int, int] | None = None,
    effects_dir: str | None = os.path.join("assets", "effects"),
) -> dict[str, Any]:
    """Assemble a clean matte-canvas side-by-side Before/After (v4.5 vs v5.0) comparison plate."""
    resolved_pairs: list[dict[str, str]] = []
    for idx, raw in enumerate(pairs):
        if isinstance(raw, dict):
            b_spec = str(raw.get("before") or raw.get("left") or "")
            a_spec = str(raw.get("after") or raw.get("right") or "")
            row_title = str(raw.get("title") or "").strip()
            row_sub = str(raw.get("subtitle") or "").strip()
        elif isinstance(raw, (tuple, list)) and len(raw) >= 2:
            b_spec = str(raw[0] or "")
            a_spec = str(raw[1] or "")
            row_title = str(raw[2]).strip() if len(raw) >= 3 else ""
            row_sub = str(raw[3]).strip() if len(raw) >= 4 else ""
        else:
            continue
        left_entry = _resolve_gallery_input(b_spec, effects_dir=effects_dir)
        right_entry = _resolve_gallery_input(a_spec, effects_dir=effects_dir)
        if left_entry is None or right_entry is None:
            continue
        resolved_pairs.append({
            "before": left_entry["image"],
            "after": right_entry["image"],
            "title": (row_title or right_entry["title"] or left_entry["title"] or f"COMPARISON {idx + 1:02d}").upper(),
            "subtitle": row_sub or right_entry["subtitle"] or left_entry["subtitle"],
        })

    if not resolved_pairs:
        return {"ok": False, "error": "no valid before/after pairs resolved", "out": None}

    n_rows = len(resolved_pairs)
    comp_w = int(size[0]) if size else PLATE_W
    if size:
        comp_h = int(size[1])
    else:
        comp_h = 920 if n_rows == 1 else min(2400, 220 + n_rows * 680)

    canvas = Image.new("RGB", (comp_w, comp_h), MATTE_BG)
    draw = ImageDraw.Draw(canvas)

    font_title = _load_font(30, weight="bold")
    font_sub = _load_font(15, weight="regular")
    font_col = _load_font(16, weight="bold")
    font_row_title = _load_font(16, weight="bold")
    font_row_sub = _load_font(13, weight="regular")

    inner_w = comp_w - 2 * MARGIN
    clean_title = _truncate_text(draw, str(title or "").strip().upper(), font_title, inner_w)
    draw.text((MARGIN, MARGIN - 2), clean_title, fill=TEXT_PRIMARY, font=font_title)
    if subtitle:
        clean_sub = _truncate_text(draw, str(subtitle).strip(), font_sub, inner_w)
        draw.text((MARGIN, MARGIN + 38), clean_sub, fill=TEXT_MUTED, font=font_sub)

    header_rule_y = 122
    draw.line([(MARGIN, header_rule_y), (comp_w - MARGIN, header_rule_y)], fill=HAIRLINE, width=1)

    col_gap = 28
    row_gap = 28
    col_header_h = 28
    caption_h = 46
    grid_top = header_rule_y + 20 + col_header_h
    grid_h = comp_h - MARGIN - grid_top

    max_tile_w = (inner_w - col_gap) // 2
    max_tile_h = max(90, (grid_h - (n_rows - 1) * row_gap) // n_rows - caption_h)
    tile_w = min(max_tile_w, int(round(max_tile_h * 16 / 9)))
    tile_h = int(round(tile_w * 9 / 16))
    if tile_h > max_tile_h:
        tile_h = max_tile_h
        tile_w = int(round(tile_h * 16 / 9))

    total_w = tile_w * 2 + col_gap
    total_h = n_rows * (tile_h + caption_h) + (n_rows - 1) * row_gap
    ox = (comp_w - total_w) // 2
    oy = grid_top + max(0, (grid_h - total_h) // 2)

    # Column labels strictly above the first row (zero overlay on artwork)
    col_lbl_y = oy - col_header_h + 2
    draw.text((ox, col_lbl_y), str(left_label).strip().upper(), fill=TEXT_MUTED, font=font_col)
    draw.text((ox + tile_w + col_gap, col_lbl_y), str(right_label).strip().upper(), fill=TEXT_PRIMARY, font=font_col)

    rows_meta: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="vfx_cmp_") as tmp:
        for r_idx, pair in enumerate(resolved_pairs):
            ry = oy + r_idx * (tile_h + caption_h + row_gap)
            left_src = extract_hero_from_plate(pair["before"], os.path.join(tmp, f"l_{r_idx:02d}.png"))
            right_src = extract_hero_from_plate(pair["after"], os.path.join(tmp, f"r_{r_idx:02d}.png"))

            for c_idx, src in enumerate((left_src, right_src)):
                cx = ox + c_idx * (tile_w + col_gap)
                with Image.open(src) as im:
                    tile = _fit_cover(im, tile_w, tile_h)
                canvas.paste(tile, (cx, ry))
                _draw_hairline_frame(draw, cx, ry, tile_w, tile_h)

            ty = ry + tile_h + 10
            rt = _truncate_text(draw, pair["title"], font_row_title, total_w)
            draw.text((ox, ty), rt, fill=TEXT_PRIMARY, font=font_row_title)
            if pair["subtitle"]:
                rs = _truncate_text(draw, pair["subtitle"], font_row_sub, total_w)
                draw.text((ox, ty + 22), rs, fill=TEXT_MUTED, font=font_row_sub)
            rows_meta.append({
                "title": pair["title"],
                "left_box": [ox, ry, ox + tile_w, ry + tile_h],
                "right_box": [ox + tile_w + col_gap, ry, ox + 2 * tile_w + col_gap, ry + tile_h],
            })

    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    canvas.save(out_png, format="PNG")
    return {
        "ok": True,
        "out": out_png.replace("\\", "/"),
        "width": comp_w,
        "height": comp_h,
        "count": len(resolved_pairs),
        "left_label": left_label,
        "right_label": right_label,
        "rows": rows_meta,
    }


def _parse_size_arg(raw: str | None) -> tuple[int, int] | None:
    if not raw:
        return None
    m = re.match(r"^\s*(\d+)\s*[xX×]\s*(\d+)\s*$", str(raw))
    if not m:
        raise ValueError(f"invalid --size '{raw}' (expected WxH, e.g. 2400x1080 or 2400x1500)")
    return (max(320, int(m.group(1))), max(180, int(m.group(2))))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="studio_plate.py", description="ArtStation studio breakdown plate & gallery CLI.")
    sub = parser.add_subparsers(dest="cmd")

    gal = sub.add_parser("gallery", help="Compose a 2400x1080 (3x2) or 2400x1500 (3x3) ArtStation portfolio gallery sheet.")
    gal.add_argument("--inputs", nargs="+", required=True, help="Studio plate PNGs, showcase directories, or raw images (supports path::TITLE::SUBTITLE)")
    gal.add_argument("--out", required=True, help="Output PNG path")
    gal.add_argument("--cols", type=int, default=3, help="Grid columns (default: 3)")
    gal.add_argument("--title", default="PARALLAX VFX — PRO STUDIO GALLERY", help="Gallery header title")
    gal.add_argument("--subtitle", default="Pure-VFX Studio Captures · Zero R6 Rig · 100% Roblox Parity", help="Gallery header subtitle")
    gal.add_argument("--size", default=None, help="Optional canvas WxH (default: 2400x1080 for 3x2, 2400x1500 for 3x3+)")
    gal.add_argument("--effects", default=os.path.join("assets", "effects"), help="Effects dir for automatic metaphor subtitle lookup")

    cmp_p = sub.add_parser("compare", help="Compose a side-by-side Before/After (v4.5 vs v5.0) ArtStation comparison plate.")
    cmp_p.add_argument("--before", default=None, help="Before (v4.5) studio plate PNG, showcase directory, or raw image")
    cmp_p.add_argument("--after", default=None, help="After (v5.0) studio plate PNG, showcase directory, or raw image")
    cmp_p.add_argument("--pairs", nargs="+", default=None, help="Multiple pairs as before::after[::TITLE[::SUBTITLE]]")
    cmp_p.add_argument("--out", required=True, help="Output PNG path")
    cmp_p.add_argument("--left-label", default="v4.5", help="Left column label (default: v4.5)")
    cmp_p.add_argument("--right-label", default="v5.0", help="Right column label (default: v5.0)")
    cmp_p.add_argument("--title", default="PARALLAX VFX — v4.5 vs v5.0 UPGRADE COMPARISON", help="Plate header title")
    cmp_p.add_argument("--subtitle", default="Side-by-Side Pure-VFX Studio Comparison · Zero HUD Overlays · 100% Roblox Parity", help="Plate header subtitle")
    cmp_p.add_argument("--size", default=None, help="Optional canvas WxH (e.g. 2400x920 or 2400x1350)")
    cmp_p.add_argument("--effects", default=os.path.join("assets", "effects"), help="Effects dir for automatic metadata lookup")

    ns = parser.parse_args(argv)
    if ns.cmd == "compare":
        pair_list: list[dict[str, str]] = []
        if ns.before and ns.after:
            pair_list.append({"before": ns.before, "after": ns.after})
        if ns.pairs:
            for tok in ns.pairs:
                parts = str(tok).split("::")
                if len(parts) >= 2:
                    pair_list.append({
                        "before": parts[0].strip(),
                        "after": parts[1].strip(),
                        "title": parts[2].strip() if len(parts) >= 3 else "",
                        "subtitle": parts[3].strip() if len(parts) >= 4 else "",
                    })
        try:
            size_val = _parse_size_arg(ns.size)
        except ValueError as exc:
            print(json.dumps({"schema": 1, "status": "fail", "summary": str(exc)}))
            return 1
        res = build_comparison_plate(
            pair_list,
            out_png=ns.out,
            left_label=ns.left_label,
            right_label=ns.right_label,
            title=ns.title,
            subtitle=ns.subtitle,
            size=size_val,
            effects_dir=ns.effects,
        )
        ok = bool(res.get("ok"))
        payload = {
            "schema": 1,
            "status": "pass" if ok else "fail",
            "summary": f"studio compare ({res.get('count', 0)} pair(s), {res.get('width')}x{res.get('height')}): {res.get('out')}"
            if ok
            else f"studio compare failed: {res.get('error')}",
            **res,
        }
        print(json.dumps(payload))
        return 0 if ok else 1

    if ns.cmd != "gallery":
        parser.print_help()
        return 1

    flat_inputs: list[str] = []
    for tok in ns.inputs:
        for piece in str(tok).split(","):
            piece = piece.strip()
            if piece:
                flat_inputs.append(piece)

    try:
        size_val = _parse_size_arg(ns.size)
    except ValueError as exc:
        print(json.dumps({"schema": 1, "status": "fail", "summary": str(exc)}))
        return 1

    res = build_gallery_from_inputs(
        flat_inputs,
        out_png=ns.out,
        cols=ns.cols,
        title=ns.title,
        subtitle=ns.subtitle,
        size=size_val,
        effects_dir=ns.effects,
    )
    ok = bool(res.get("ok"))
    payload = {
        "schema": 1,
        "status": "pass" if ok else "fail",
        "summary": f"studio gallery ({res.get('count', 0)} items, {res.get('width')}x{res.get('height')}): {res.get('out')}"
        if ok
        else f"studio gallery failed: {res.get('error')}",
        **res,
    }
    print(json.dumps(payload))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
