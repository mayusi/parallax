"""comp.py — 2D GFX Compositing & Post-FX Finishing Stage for Parallax UI v10 (Pillar A).

Fuses foreground cutouts and backdrops atmospherically so hero figures, cards, and frames share
one optical environment instead of sitting like pasted stickers:
  - Background light-wrap: samples multi-scale blurred backdrop luminance around the foreground
    silhouette's inner rim and blends warmly onto the foreground edge.
  - Two-stage directional cast + contact shadow: tight dark contact occlusion + wider feathered
    directional drop shadow matching the key-light angle.
  - HDR-thresholded multi-radius optical bloom + subtle red-shift film halation.
  - Volumetric radial/directional god-rays streaking from bright/emissive regions.
  - Radial chromatic edge split & 6 curated filmic split-tone LUT color grades + lens vignette.

CLI:
    python kit/ui/comp.py <identity>/<piece> --fg <png> [--bg <png>]
        [--light-wrap 0.35] [--light-wrap-radius 14]
        [--cast-shadow -45,18,22,0.55] [--bloom 0.35,16,0.72]
        [--god-rays 0.25,-45] [--chromatic 1.5]
        [--lut none|warm_cathedral|abyssal_teal|sumi_print|tactical_nvg|neon_arcade|gilded_fantasy]
        [--vignette 0.2] [--mode fg_only|merged] [--art assets/ui/art]

Python API:
    from comp import (
        composite_gfx,
        apply_light_wrap,
        apply_cast_shadow,
        apply_optical_bloom,
        apply_god_rays,
        apply_chromatic_aberration,
        apply_lut,
        apply_vignette,
    )
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from typing import Any, Sequence

import numpy as np
from PIL import Image
from scipy import ndimage

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(KIT)

LUTS = (
    "none",
    "warm_cathedral",
    "abyssal_teal",
    "sumi_print",
    "tactical_nvg",
    "neon_arcade",
    "gilded_fantasy",
)

_TUPLE_FLAGS = {"--cast-shadow", "--bloom", "--god-rays"}


# --------------------------------------------------------------------------- conversions & helpers
def _to_pil_rgba(img: Image.Image | np.ndarray) -> Image.Image:
    if isinstance(img, Image.Image):
        return img.convert("RGBA")
    arr = np.asarray(img)
    if arr.dtype != np.uint8:
        arr = np.clip(np.round(arr * 255.0), 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        arr = np.stack([arr, arr, arr, np.full_like(arr, 255)], axis=-1)
    elif arr.shape[-1] == 3:
        arr = np.concatenate([arr, np.full((*arr.shape[:2], 1), 255, dtype=np.uint8)], axis=-1)
    return Image.fromarray(arr, "RGBA")


def _to_rgba_f32(img: Image.Image | np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    pil = _to_pil_rgba(img)
    arr = np.asarray(pil, dtype=np.float32) / 255.0
    return arr[..., :3].copy(), arr[..., 3].copy()


def _from_rgba_f32(rgb: np.ndarray, alpha: np.ndarray, zero_transparent: bool = True) -> Image.Image:
    a = np.clip(alpha, 0.0, 1.0)
    c = np.clip(rgb, 0.0, 1.0)
    if zero_transparent:
        c = np.where(a[..., None] > (0.5 / 255.0), c, 0.0)
    merged = np.concatenate([c, a[..., None]], axis=-1)
    u8 = np.clip(np.round(merged * 255.0), 0, 255).astype(np.uint8)
    return Image.fromarray(u8, "RGBA")


def _luma(rgb: np.ndarray) -> np.ndarray:
    return (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]).astype(np.float32)


def _hex_to_rgb01(color: str | None, default: tuple[float, float, float]) -> np.ndarray:
    if isinstance(color, str):
        s = color.strip().lstrip("#")
        if len(s) == 3:
            s = "".join(ch * 2 for ch in s)
        if len(s) in (6, 8):
            try:
                return np.array(
                    [int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0],
                    dtype=np.float32,
                )
            except ValueError:
                pass
    return np.array(default, dtype=np.float32)


def _light_source_dir_2d(angle_deg: float) -> tuple[float, float]:
    """Unit 2D vector pointing FROM image center TOWARD key light source in screen coords (+x right, +y down).

    Matches relight.py convention:
      0 deg    = top (0, -1)
      -45 deg  = top-left (-0.707, -0.707) -> shadows & rays cast toward bottom-right (+0.707, +0.707)
      +45 deg  = top-right (+0.707, -0.707) -> shadows & rays cast toward bottom-left (-0.707, +0.707)
    """
    az = math.radians(float(angle_deg))
    return (math.sin(az), -math.cos(az))


def _alpha_over(
    fg_rgb: np.ndarray,
    fg_a: np.ndarray,
    bg_rgb: np.ndarray,
    bg_a: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Standard Porter-Duff Source-Over compositing in straight float32 RGBA."""
    out_a = fg_a + bg_a * (1.0 - fg_a)
    num = fg_rgb * fg_a[..., None] + bg_rgb * (bg_a * (1.0 - fg_a))[..., None]
    safe_a = np.maximum(out_a, 1e-6)
    out_rgb = np.where(out_a[..., None] > 1e-5, num / safe_a[..., None], 0.0)
    return np.clip(out_rgb, 0.0, 1.0), np.clip(out_a, 0.0, 1.0)


def _gaussian_rgb(rgb: np.ndarray, sigma: float) -> np.ndarray:
    s = max(0.0, float(sigma))
    if s <= 1e-3:
        return rgb.copy()
    out = np.empty_like(rgb, dtype=np.float32)
    for ch in range(3):
        out[..., ch] = ndimage.gaussian_filter(rgb[..., ch], sigma=s, mode="nearest")
    return out


# --------------------------------------------------------------------------- GFX Pass 1: Light-Wrap
def apply_light_wrap(
    fg_img: Image.Image | np.ndarray,
    bg_img: Image.Image | np.ndarray,
    strength: float = 0.35,
    radius: float = 14.0,
) -> Image.Image:
    """Wrap multi-scale blurred backdrop luminance/color onto the foreground silhouette's inner rim.

    Eliminates pasted sticker cutouts while preserving the foreground alpha channel strictly.
    """
    fg_pil = _to_pil_rgba(fg_img)
    bg_pil = _to_pil_rgba(bg_img)
    if bg_pil.size != fg_pil.size:
        bg_pil = bg_pil.resize(fg_pil.size, Image.LANCZOS)

    st = max(0.0, min(1.5, float(strength)))
    if st <= 1e-5:
        return fg_pil.copy()

    fg_rgb, fg_a = _to_rgba_f32(fg_pil)
    bg_rgb, bg_a = _to_rgba_f32(bg_pil)
    # Weight bg color by bg alpha so transparent backdrops don't leak arbitrary RGB
    bg_pm = bg_rgb * bg_a[..., None]

    rad = max(1.0, float(radius))
    # Multi-scale backdrop blur: tight rim kiss + wide atmospheric spill
    bg_tight = _gaussian_rgb(bg_pm, rad * 0.45)
    bg_wide = _gaussian_rgb(bg_pm, rad * 1.15)
    bg_blur = np.clip(0.55 * bg_tight + 0.45 * bg_wide, 0.0, 1.0)

    # Inner-rim silhouette mask from distance transform + blurred inverse alpha
    fg_mask = fg_a > 0.04
    if not np.any(fg_mask):
        return fg_pil.copy()
    if np.all(fg_mask):
        h, w = fg_a.shape
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        dist = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy))
    else:
        dist = ndimage.distance_transform_edt(fg_mask).astype(np.float32)

    rim_exp = np.exp(-dist / max(1.2, rad * 0.52))
    a_blur = ndimage.gaussian_filter(fg_a, sigma=max(0.8, rad * 0.45), mode="constant", cval=0.0)
    outside_spill = np.clip(1.0 - a_blur, 0.0, 1.0)
    rim_mask = np.clip(0.60 * rim_exp + 1.25 * outside_spill, 0.0, 1.0) * (fg_a > 0.01)

    # Stronger wrap where the blurred backdrop behind that rim is luminous
    bg_lum = _luma(bg_blur)
    lum_boost = 0.28 + 0.92 * np.power(np.clip(bg_lum, 0.0, 1.0), 0.72)
    wrap_w = np.clip(st * rim_mask * lum_boost, 0.0, 0.95)

    # Blend screened + soft additive wrap so dark silhouettes warm up smoothly without chalky inversion
    screened = 1.0 - (1.0 - fg_rgb) * (1.0 - bg_blur)
    added = np.clip(fg_rgb + bg_blur * 0.85, 0.0, 1.0)
    wrapped = 0.62 * screened + 0.38 * added
    out_rgb = fg_rgb * (1.0 - wrap_w[..., None]) + wrapped * wrap_w[..., None]

    # Preserve exact input alpha channel
    out_pil = _from_rgba_f32(out_rgb, fg_a, zero_transparent=True)
    out_arr = np.asarray(out_pil).copy()
    out_arr[..., 3] = np.asarray(fg_pil)[..., 3]
    return Image.fromarray(out_arr, "RGBA")


# --------------------------------------------------------------------------- GFX Pass 2: Cast + Contact Shadow
def apply_cast_shadow(
    fg_img: Image.Image | np.ndarray,
    bg_img: Image.Image | np.ndarray | None = None,
    angle: float = -45.0,
    distance: float = 18.0,
    blur: float = 22.0,
    opacity: float = 0.55,
    color: str = "#09070e",
) -> Image.Image:
    """Two-stage directional cast + contact occlusion shadow projected behind fg_img.

    If bg_img is given, composites shadow onto bg_img and places fg_img on top.
    If bg_img is None, composites shadow behind fg_img on a transparent canvas.
    """
    fg_pil = _to_pil_rgba(fg_img)
    fg_rgb, fg_a = _to_rgba_f32(fg_pil)
    op = max(0.0, min(1.0, float(opacity)))

    lx, ly = _light_source_dir_2d(angle)
    # Shadow shifts opposite to the key-light source direction
    sx, sy = -lx * float(distance), -ly * float(distance)
    sh_col = _hex_to_rgb01(color, (0.035, 0.027, 0.055))

    # Stage 1: tight contact occlusion near silhouette base
    contact_shift = ndimage.shift(fg_a, shift=(sy * 0.18, sx * 0.18), order=1, mode="constant", cval=0.0)
    contact_sigma = max(1.2, float(blur) * 0.18)
    contact_a = np.clip(ndimage.gaussian_filter(contact_shift, sigma=contact_sigma, mode="constant", cval=0.0), 0.0, 1.0)
    contact_a *= min(0.95, op * 1.05)

    # Stage 2: wider feathered directional cast shadow
    cast_shift = ndimage.shift(fg_a, shift=(sy, sx), order=1, mode="constant", cval=0.0)
    cast_sigma = max(1.5, float(blur) * 0.48)
    cast_a = np.clip(ndimage.gaussian_filter(cast_shift, sigma=cast_sigma, mode="constant", cval=0.0), 0.0, 1.0)
    cast_a *= op * 0.80

    shadow_a = np.clip(1.0 - (1.0 - contact_a) * (1.0 - cast_a), 0.0, 0.96)
    shadow_rgb = np.broadcast_to(sh_col[None, None, :], fg_rgb.shape).copy()

    if bg_img is not None:
        bg_pil = _to_pil_rgba(bg_img)
        if bg_pil.size != fg_pil.size:
            bg_pil = bg_pil.resize(fg_pil.size, Image.LANCZOS)
        bg_rgb, bg_a = _to_rgba_f32(bg_pil)
        # Blend backdrop smoothly toward dark multiplied shadow tint without double-attenuating opacity
        sh_target = np.clip(bg_rgb * sh_col[None, None, :] * 0.65 + sh_col[None, None, :] * 0.35, 0.0, 1.0)
        bg_sh_rgb = bg_rgb * (1.0 - shadow_a[..., None]) + sh_target * shadow_a[..., None]
        bg_sh_a = np.clip(bg_a + shadow_a * (1.0 - bg_a), 0.0, 1.0)
        out_rgb, out_a = _alpha_over(fg_rgb, fg_a, bg_sh_rgb, bg_sh_a)
    else:
        out_rgb, out_a = _alpha_over(fg_rgb, fg_a, shadow_rgb, shadow_a)

    return _from_rgba_f32(out_rgb, out_a, zero_transparent=True)


# --------------------------------------------------------------------------- GFX Pass 3: Optical Bloom & Halation
def apply_optical_bloom(
    img: Image.Image | np.ndarray,
    strength: float = 0.35,
    radius: float = 16.0,
    threshold: float = 0.72,
    halation: float = 0.18,
    preserve_alpha: bool = False,
) -> Image.Image:
    """HDR-thresholded multi-radius Gaussian optical bloom + subtle red-shift film halation."""
    pil = _to_pil_rgba(img)
    st = max(0.0, min(2.0, float(strength)))
    if st <= 1e-5:
        return pil.copy()

    rgb, a = _to_rgba_f32(pil)
    rgb_pm = rgb * a[..., None]
    lum = _luma(rgb_pm)

    thr = float(np.clip(threshold, 0.05, 0.98))
    knee = 0.12
    lo = max(0.0, thr - knee)
    excess = np.clip((lum - lo) / max(1e-4, 1.0 - lo), 0.0, 1.0)
    bright_mask = np.where(lum > lo, np.power(excess, 1.35), 0.0).astype(np.float32)
    hdr = rgb_pm * bright_mask[..., None]

    rad = max(1.0, float(radius))
    b_core = _gaussian_rgb(hdr, rad * 0.28)
    b_mid = _gaussian_rgb(hdr, rad * 0.78)
    b_wide = _gaussian_rgb(hdr, rad * 1.85)
    bloom = 0.45 * b_core + 0.35 * b_mid + 0.20 * b_wide

    # Subtle red-shift film halation scatter around intense highlights
    hal_amt = max(0.0, float(halation))
    if hal_amt > 1e-5:
        hal_luma = ndimage.gaussian_filter(_luma(hdr), sigma=max(1.0, rad * 1.25), mode="nearest")
        hal_rgb = hal_luma[..., None] * np.array([1.0, 0.26, 0.06], dtype=np.float32)[None, None, :] * hal_amt
    else:
        hal_rgb = np.zeros_like(bloom)

    add_glow = (bloom + hal_rgb) * (st * 1.65)

    # Filmic soft-rolloff additive glow prevents ugly flat-clipped white patches
    out_rgb = 1.0 - (1.0 - rgb) * np.exp(-add_glow)

    if preserve_alpha:
        out_a = a
        out_rgb = np.where(a[..., None] > 1e-5, out_rgb, 0.0)
    else:
        glow_a = np.clip(np.max(add_glow, axis=-1) * 0.85, 0.0, 1.0)
        out_a = np.clip(a + glow_a * (1.0 - a), 0.0, 1.0)
        # In newly glowing transparent pixels, use glow color smoothly
        glow_col = np.clip(add_glow / np.maximum(np.max(add_glow, axis=-1, keepdims=True), 1e-4), 0.0, 1.0)
        out_rgb = np.where(a[..., None] > 0.05, out_rgb, glow_col)

    out_pil = _from_rgba_f32(out_rgb, out_a, zero_transparent=True)
    if preserve_alpha:
        out_arr = np.asarray(out_pil).copy()
        out_arr[..., 3] = np.asarray(pil)[..., 3]
        return Image.fromarray(out_arr, "RGBA")
    return out_pil


# --------------------------------------------------------------------------- GFX Pass 4: Volumetric God-Rays
def apply_god_rays(
    img: Image.Image | np.ndarray,
    strength: float = 0.25,
    angle: float = -45.0,
    samples: int = 28,
    decay: float = 0.93,
    threshold: float = 0.65,
    preserve_alpha: bool = False,
) -> Image.Image:
    """Volumetric directional light shafts streaking from bright/emissive regions."""
    pil = _to_pil_rgba(img)
    st = max(0.0, min(2.0, float(strength)))
    if st <= 1e-5:
        return pil.copy()

    rgb, a = _to_rgba_f32(pil)
    h, w = a.shape
    rgb_pm = rgb * a[..., None]
    lum = _luma(rgb_pm)
    thr = float(np.clip(threshold, 0.05, 0.98))
    em_mask = np.power(np.clip((lum - thr) / max(1e-4, 1.0 - thr), 0.0, 1.0), 1.15)
    emissive = rgb_pm * em_mask[..., None]

    # Ray travel direction is opposite the light source (top-left light -> rays streak down-right)
    lx, ly = _light_source_dir_2d(angle)
    dx, dy = -lx, -ly
    n_steps = max(8, int(samples))
    span = max(12.0, min(h, w) * 0.26)

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    acc = np.zeros_like(emissive, dtype=np.float32)
    weight = 1.0
    w_sum = 0.0
    for k in range(1, n_steps + 1):
        dist = (k / n_steps) * span
        # Sample backwards along ray travel direction to gather upstream bright emitters
        sy = yy - dy * dist
        sx = xx - dx * dist
        # Fast bilinear gather with zero border
        valid = (sy >= 0.0) & (sy <= h - 1.001) & (sx >= 0.0) & (sx <= w - 1.001)
        sy_c = np.clip(sy, 0.0, h - 1.001)
        sx_c = np.clip(sx, 0.0, w - 1.001)
        y0 = sy_c.astype(np.int32)
        x0 = sx_c.astype(np.int32)
        fy = (sy_c - y0)[..., None]
        fx = (sx_c - x0)[..., None]
        y1 = np.minimum(y0 + 1, h - 1)
        x1 = np.minimum(x0 + 1, w - 1)
        samp = (
            emissive[y0, x0] * (1.0 - fy) * (1.0 - fx)
            + emissive[y0, x1] * (1.0 - fy) * fx
            + emissive[y1, x0] * fy * (1.0 - fx)
            + emissive[y1, x1] * fy * fx
        )
        samp *= valid[..., None]
        acc += samp * weight
        w_sum += weight
        weight *= float(decay)

    rays = acc / max(w_sum, 1e-5)
    # Softly smooth rays to eliminate discrete sample banding
    rays = _gaussian_rgb(rays, 1.35)
    # Slight warm atmospheric scattering tint
    rays *= np.array([1.06, 1.00, 0.90], dtype=np.float32)[None, None, :]

    ray_add = rays * (st * 2.4)
    out_rgb = 1.0 - (1.0 - rgb) * np.exp(-ray_add)

    if preserve_alpha:
        out_a = a
        out_rgb = np.where(a[..., None] > 1e-5, out_rgb, 0.0)
    else:
        ray_a = np.clip(np.max(ray_add, axis=-1) * 0.75, 0.0, 1.0)
        out_a = np.clip(a + ray_a * (1.0 - a), 0.0, 1.0)
        ray_col = np.clip(ray_add / np.maximum(np.max(ray_add, axis=-1, keepdims=True), 1e-4), 0.0, 1.0)
        out_rgb = np.where(a[..., None] > 0.05, out_rgb, ray_col)

    out_pil = _from_rgba_f32(out_rgb, out_a, zero_transparent=True)
    if preserve_alpha:
        out_arr = np.asarray(out_pil).copy()
        out_arr[..., 3] = np.asarray(pil)[..., 3]
        return Image.fromarray(out_arr, "RGBA")
    return out_pil


# --------------------------------------------------------------------------- GFX Pass 5: Chromatic Edge Split
def apply_chromatic_aberration(
    img: Image.Image | np.ndarray,
    amount: float = 1.5,
) -> Image.Image:
    """Subtle radial optical chromatic edge split (R shifted outward, B inward, center razor-sharp)."""
    pil = _to_pil_rgba(img)
    amt = float(amount)
    if abs(amt) <= 1e-5:
        return pil.copy()

    rgb, a = _to_rgba_f32(pil)
    h, w = a.shape
    cy, cx = (h - 1) * 0.5, (w - 1) * 0.5
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    ny = (yy - cy) / max(1.0, cy)
    nx = (xx - cx) / max(1.0, cx)
    r = np.hypot(nx, ny)
    # Radial weight stays near zero at center and ramps smoothly toward edges
    falloff = np.power(np.clip(r, 0.0, 1.4), 1.45)
    ux = nx / np.maximum(r, 1e-5)
    uy = ny / np.maximum(r, 1e-5)

    dx = ux * falloff * amt
    dy = uy * falloff * amt

    r_coords = np.array([np.clip(yy - dy, 0.0, h - 1.0), np.clip(xx - dx, 0.0, w - 1.0)])
    b_coords = np.array([np.clip(yy + dy, 0.0, h - 1.0), np.clip(xx + dx, 0.0, w - 1.0)])

    out_rgb = rgb.copy()
    out_rgb[..., 0] = ndimage.map_coordinates(rgb[..., 0], r_coords, order=1, mode="nearest")
    out_rgb[..., 2] = ndimage.map_coordinates(rgb[..., 2], b_coords, order=1, mode="nearest")

    out_pil = _from_rgba_f32(out_rgb, a, zero_transparent=True)
    out_arr = np.asarray(out_pil).copy()
    out_arr[..., 3] = np.asarray(pil)[..., 3]
    return Image.fromarray(out_arr, "RGBA")


# --------------------------------------------------------------------------- GFX Pass 6: Curated Film/Split-Tone LUTs
_LUT_RECIPES: dict[str, dict[str, Any]] = {
    "warm_cathedral": {
        "shadow": (0.10, 0.05, 0.16),
        "mid": (1.06, 0.96, 0.84),
        "high": (1.08, 0.95, 0.72),
        "contrast": 1.12,
        "sat": 1.06,
        "lift": 0.015,
    },
    "abyssal_teal": {
        "shadow": (0.02, 0.11, 0.16),
        "mid": (0.86, 1.02, 1.06),
        "high": (0.82, 1.04, 1.02),
        "contrast": 1.14,
        "sat": 0.96,
        "lift": 0.010,
    },
    "sumi_print": {
        "shadow": (0.09, 0.08, 0.10),
        "mid": (1.02, 0.98, 0.90),
        "high": (1.04, 0.99, 0.88),
        "contrast": 1.08,
        "sat": 0.74,
        "lift": 0.040,
    },
    "tactical_nvg": {
        "shadow": (0.01, 0.09, 0.03),
        "mid": (0.62, 1.16, 0.68),
        "high": (0.84, 1.15, 0.82),
        "contrast": 1.20,
        "sat": 0.68,
        "lift": 0.015,
        "mono_tint": (0.25, 0.95, 0.38),
        "mono_mix": 0.52,
    },
    "neon_arcade": {
        "shadow": (0.14, 0.03, 0.22),
        "mid": (1.06, 0.92, 1.10),
        "high": (0.94, 1.08, 1.12),
        "contrast": 1.18,
        "sat": 1.28,
        "lift": 0.010,
    },
    "gilded_fantasy": {
        "shadow": (0.13, 0.08, 0.04),
        "mid": (1.08, 0.98, 0.82),
        "high": (1.10, 1.02, 0.78),
        "contrast": 1.10,
        "sat": 1.08,
        "lift": 0.018,
    },
}


def apply_lut(
    img: Image.Image | np.ndarray,
    lut: str = "none",
    strength: float = 1.0,
) -> Image.Image:
    """Apply one of 6 curated split-tone / filmic LUT color grades while preserving alpha strictly."""
    pil = _to_pil_rgba(img)
    key = (lut or "none").strip().lower()
    if key not in LUTS:
        raise ValueError(f"Unknown LUT '{lut}' (supported: {', '.join(LUTS)})")
    st = max(0.0, min(1.0, float(strength)))
    if key == "none" or st <= 1e-5:
        return pil.copy()

    spec = _LUT_RECIPES[key]
    rgb, a = _to_rgba_f32(pil)
    lum = _luma(rgb)

    # 1. Optional partial monochrome phosphor tint (e.g. tactical_nvg)
    graded = rgb.copy()
    if spec.get("mono_mix", 0.0) > 0.0:
        mt = np.array(spec["mono_tint"], dtype=np.float32)[None, None, :]
        mm = float(spec["mono_mix"])
        graded = graded * (1.0 - mm) + (lum[..., None] * mt) * mm

    # 2. Saturation adjustment around perceptual luminance
    sat = float(spec["sat"])
    g_lum = _luma(graded)[..., None]
    graded = np.clip(g_lum + (graded - g_lum) * sat, 0.0, 1.0)

    # 3. Filmic S-curve contrast around mid-gray pivot
    c = float(spec["contrast"])
    graded = np.clip((graded - 0.5) * c + 0.5, 0.0, 1.0)
    # Soft toe/shoulder roll-off
    graded = graded * (1.0 - 0.08) + (graded * graded * (3.0 - 2.0 * graded)) * 0.08

    # 4. Smooth 3-band split-tone (shadows / midtones / highlights)
    l2 = _luma(graded)
    w_sh = np.power(np.clip(1.0 - l2 * 1.45, 0.0, 1.0), 1.6)[..., None]
    w_hi = np.power(np.clip((l2 - 0.42) / 0.58, 0.0, 1.0), 1.5)[..., None]
    w_mid = np.clip(1.0 - w_sh - w_hi, 0.0, 1.0)

    sh_tint = np.array(spec["shadow"], dtype=np.float32)[None, None, :]
    mid_mul = np.array(spec["mid"], dtype=np.float32)[None, None, :]
    hi_mul = np.array(spec["high"], dtype=np.float32)[None, None, :]

    # Lift shadows gently toward shadow tint, multiply mids & highs
    graded = graded * (w_mid * mid_mul + w_hi * hi_mul + w_sh * 0.92) + w_sh * sh_tint * 0.65
    lift = float(spec.get("lift", 0.0))
    if lift > 0.0:
        graded = lift + graded * (1.0 - lift)

    graded = np.clip(graded, 0.0, 1.0)
    out_rgb = rgb * (1.0 - st) + graded * st

    out_pil = _from_rgba_f32(out_rgb, a, zero_transparent=True)
    out_arr = np.asarray(out_pil).copy()
    out_arr[..., 3] = np.asarray(pil)[..., 3]
    return Image.fromarray(out_arr, "RGBA")


# --------------------------------------------------------------------------- GFX Pass 7: Vignette
def apply_vignette(
    img: Image.Image | np.ndarray,
    strength: float = 0.2,
) -> Image.Image:
    """Smooth elliptical optical lens vignette darkening corners while keeping alpha intact."""
    pil = _to_pil_rgba(img)
    st = max(0.0, min(1.0, float(strength)))
    if st <= 1e-5:
        return pil.copy()

    rgb, a = _to_rgba_f32(pil)
    h, w = a.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    ny = (yy - (h - 1) * 0.5) / max(1.0, h * 0.5)
    nx = (xx - (w - 1) * 0.5) / max(1.0, w * 0.5)
    r = np.hypot(nx, ny)
    falloff = np.power(np.clip((r - 0.45) / 0.95, 0.0, 1.0), 1.8)
    factor = 1.0 - st * 0.85 * falloff
    out_rgb = rgb * factor[..., None]

    out_pil = _from_rgba_f32(out_rgb, a, zero_transparent=True)
    out_arr = np.asarray(out_pil).copy()
    out_arr[..., 3] = np.asarray(pil)[..., 3]
    return Image.fromarray(out_arr, "RGBA")


# --------------------------------------------------------------------------- Master Pipeline
def composite_gfx(
    fg_img: Image.Image | np.ndarray,
    bg_img: Image.Image | np.ndarray | None = None,
    *,
    light_wrap: float = 0.35,
    light_wrap_radius: float = 14.0,
    cast_shadow: Sequence[float] | None = None,
    bloom: Sequence[float] | None = None,
    god_rays: Sequence[float] | None = None,
    chromatic: float = 0.0,
    lut: str = "none",
    lut_strength: float = 1.0,
    vignette: float = 0.0,
    mode: str | None = None,
) -> Image.Image:
    """Run the full Parallax v10 GFX compositing & post-FX finishing stack.

    Args:
        fg_img: Foreground RGBA PIL image (or numpy array).
        bg_img: Optional backdrop RGBA/RGB PIL image.
        light_wrap: Backdrop inner-rim light-wrap strength (0 disables).
        light_wrap_radius: Light-wrap blur radius in pixels.
        cast_shadow: Optional tuple (angle, distance, blur[, opacity]).
        bloom: Optional tuple (strength[, radius[, threshold]]).
        god_rays: Optional tuple (strength[, angle]).
        chromatic: Radial chromatic edge split shift in pixels (0 disables).
        lut: Color grade preset name in LUTS.
        lut_strength: Blend weight for LUT (0..1).
        vignette: Optical vignette strength (0..1).
        mode: 'fg_only' or 'merged' (defaults to 'merged' when bg_img is given, else 'fg_only').
    """
    fg_pil = _to_pil_rgba(fg_img)
    bg_pil = _to_pil_rgba(bg_img) if bg_img is not None else None
    if bg_pil is not None and bg_pil.size != fg_pil.size:
        bg_pil = bg_pil.resize(fg_pil.size, Image.LANCZOS)

    eff_mode = (mode or ("merged" if bg_pil is not None else "fg_only")).strip().lower()
    if eff_mode not in ("fg_only", "merged"):
        raise ValueError(f"Unsupported mode '{mode}' (choose fg_only|merged)")

    cur_fg = fg_pil
    # 1. Background light-wrap onto foreground silhouette inner rim
    if bg_pil is not None and float(light_wrap) > 1e-5:
        cur_fg = apply_light_wrap(cur_fg, bg_pil, strength=float(light_wrap), radius=float(light_wrap_radius))

    # 2. Directional cast + contact shadow and foreground/background merge
    if cast_shadow is not None:
        cs = list(cast_shadow)
        cs_angle = float(cs[0]) if len(cs) > 0 else -45.0
        cs_dist = float(cs[1]) if len(cs) > 1 else 18.0
        cs_blur = float(cs[2]) if len(cs) > 2 else 22.0
        cs_op = float(cs[3]) if len(cs) > 3 else 0.55
        if eff_mode == "merged" and bg_pil is not None:
            out = apply_cast_shadow(cur_fg, bg_pil, angle=cs_angle, distance=cs_dist, blur=cs_blur, opacity=cs_op)
        else:
            out = apply_cast_shadow(cur_fg, None, angle=cs_angle, distance=cs_dist, blur=cs_blur, opacity=cs_op)
    elif eff_mode == "merged" and bg_pil is not None:
        f_rgb, f_a = _to_rgba_f32(cur_fg)
        b_rgb, b_a = _to_rgba_f32(bg_pil)
        m_rgb, m_a = _alpha_over(f_rgb, f_a, b_rgb, b_a)
        out = _from_rgba_f32(m_rgb, m_a, zero_transparent=True)
    else:
        out = cur_fg

    # Preserve cutout alpha in fg_only mode when no expanding shadow/glow is needed
    preserve_a = eff_mode == "fg_only" and cast_shadow is None

    # 3. Volumetric god-rays
    if god_rays is not None:
        gr = list(god_rays)
        gr_st = float(gr[0]) if len(gr) > 0 else 0.25
        gr_ang = float(gr[1]) if len(gr) > 1 else -45.0
        if gr_st > 1e-5:
            out = apply_god_rays(out, strength=gr_st, angle=gr_ang, preserve_alpha=preserve_a)

    # 4. HDR optical bloom + halation
    if bloom is not None:
        bl = list(bloom)
        bl_st = float(bl[0]) if len(bl) > 0 else 0.35
        bl_rad = float(bl[1]) if len(bl) > 1 else 16.0
        bl_thr = float(bl[2]) if len(bl) > 2 else 0.72
        if bl_st > 1e-5:
            out = apply_optical_bloom(out, strength=bl_st, radius=bl_rad, threshold=bl_thr, preserve_alpha=preserve_a)

    # 5. Radial chromatic edge split
    if abs(float(chromatic)) > 1e-5:
        out = apply_chromatic_aberration(out, amount=float(chromatic))

    # 6. Curated film / split-tone LUT color grade
    if lut and lut != "none":
        out = apply_lut(out, lut=lut, strength=float(lut_strength))

    # 7. Lens vignette
    if float(vignette) > 1e-5:
        out = apply_vignette(out, strength=float(vignette))

    return out


# --------------------------------------------------------------------------- CLI helpers
def _parse_float_tuple(raw: str | None, defaults: Sequence[float], flag_name: str) -> tuple[float, ...] | None:
    if raw is None:
        return None
    s = raw.strip().lower()
    if not s or s in ("none", "off", "false", "0"):
        return None
    parts = [p.strip() for p in s.split(",") if p.strip() != ""]
    if not parts or len(parts) > len(defaults):
        raise ValueError(f"{flag_name}: expected 1..{len(defaults)} comma-separated floats, got {raw!r}")
    vals = [float(p) for p in parts]
    while len(vals) < len(defaults):
        vals.append(float(defaults[len(vals)]))
    return tuple(vals)


def _preprocess_argv(argv: list[str]) -> list[str]:
    """Rewrite `--flag -45,...` into `--flag=-45,...` so argparse handles negative-angle tuples cleanly."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in _TUPLE_FLAGS and i + 1 < len(argv):
            out.append(f"{tok}={argv[i + 1]}")
            i += 2
        else:
            out.append(tok)
            i += 1
    return out


def _emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description="Parallax UI v10 GFX Compositing & Post-FX Finishing Stage")
    ap.add_argument("target", help="<identity>/<piece>")
    ap.add_argument("--fg", required=True, help="foreground RGBA PNG path")
    ap.add_argument("--bg", default=None, help="optional backdrop PNG path")
    ap.add_argument("--light-wrap", type=float, default=0.35, help="background light-wrap strength (default 0.35)")
    ap.add_argument("--light-wrap-radius", type=float, default=14.0, help="light-wrap blur radius px (default 14)")
    ap.add_argument("--cast-shadow", default=None, help="angle,distance,blur,opacity (e.g. -45,18,22,0.55)")
    ap.add_argument("--bloom", default=None, help="strength,radius,threshold (e.g. 0.35,16,0.72)")
    ap.add_argument("--god-rays", default=None, help="strength,angle (e.g. 0.25,-45)")
    ap.add_argument("--chromatic", type=float, default=0.0, help="chromatic aberration edge shift px (default 0)")
    ap.add_argument("--lut", default="none", choices=LUTS, help="curated split-tone/film LUT preset")
    ap.add_argument("--lut-strength", type=float, default=1.0, help="LUT blend strength 0..1 (default 1.0)")
    ap.add_argument("--vignette", type=float, default=0.0, help="optical lens vignette strength 0..1 (default 0)")
    ap.add_argument("--mode", default=None, choices=("fg_only", "merged"), help="composite output mode")
    ap.add_argument("--art", default="assets/ui/art", help="root art output directory")
    a = ap.parse_args(_preprocess_argv(raw_argv))
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    if "/" not in a.target:
        return _emit("fail", "comp: target must be <identity>/<piece>", "python kit/ui/comp.py <id>/<piece> --fg in.png")
    ident, piece = a.target.split("/", 1)
    if not os.path.isfile(a.fg):
        return _emit("fail", f"comp: foreground image not found: {a.fg}", "check --fg path")
    if a.bg is not None and not os.path.isfile(a.bg):
        return _emit("fail", f"comp: background image not found: {a.bg}", "check --bg path")

    try:
        cs_tuple = _parse_float_tuple(a.cast_shadow, (-45.0, 18.0, 22.0, 0.55), "--cast-shadow")
        bl_tuple = _parse_float_tuple(a.bloom, (0.35, 16.0, 0.72), "--bloom")
        gr_tuple = _parse_float_tuple(a.god_rays, (0.25, -45.0), "--god-rays")
    except ValueError as exc:
        return _emit("fail", f"comp: invalid effect parameter: {exc}", "verify comma-separated effect flags")

    t0 = time.time()
    eff_mode = a.mode or ("merged" if a.bg is not None else "fg_only")
    try:
        with Image.open(a.fg) as fg_src:
            fg_im = fg_src.convert("RGBA")
        bg_im = None
        if a.bg is not None:
            with Image.open(a.bg) as bg_src:
                bg_im = bg_src.convert("RGBA")
        out_im = composite_gfx(
            fg_im,
            bg_im,
            light_wrap=a.light_wrap,
            light_wrap_radius=a.light_wrap_radius,
            cast_shadow=cs_tuple,
            bloom=bl_tuple,
            god_rays=gr_tuple,
            chromatic=a.chromatic,
            lut=a.lut,
            lut_strength=a.lut_strength,
            vignette=a.vignette,
            mode=eff_mode,
        )
    except Exception as exc:  # noqa: BLE001
        return _emit("fail", f"comp: compositing failed: {exc}", "inspect input PNGs and flags")

    out_dir = os.path.join(a.art, ident) if os.path.isabs(a.art) else os.path.join(ROOT, a.art, ident)
    os.makedirs(out_dir, exist_ok=True)
    out_png = os.path.join(out_dir, f"{piece}.png")
    out_im.save(out_png)

    def _rel(path: str | None) -> str | None:
        if path is None:
            return None
        try:
            return os.path.relpath(path, ROOT).replace("\\", "/")
        except ValueError:
            return path.replace("\\", "/")

    effects = {
        "light_wrap": {"strength": a.light_wrap, "radius": a.light_wrap_radius} if (a.bg and a.light_wrap > 0) else None,
        "cast_shadow": (
            {"angle": cs_tuple[0], "distance": cs_tuple[1], "blur": cs_tuple[2], "opacity": cs_tuple[3]}
            if cs_tuple is not None
            else None
        ),
        "bloom": (
            {"strength": bl_tuple[0], "radius": bl_tuple[1], "threshold": bl_tuple[2]}
            if bl_tuple is not None
            else None
        ),
        "god_rays": {"strength": gr_tuple[0], "angle": gr_tuple[1]} if gr_tuple is not None else None,
        "chromatic": a.chromatic if abs(a.chromatic) > 1e-5 else None,
        "lut": {"name": a.lut, "strength": a.lut_strength} if a.lut != "none" else None,
        "vignette": a.vignette if a.vignette > 1e-5 else None,
    }
    active = [k for k, v in effects.items() if v is not None]
    sidecar = {
        "schema": 1,
        "kind": "comp",
        "identity": ident,
        "piece": piece,
        "fg": _rel(a.fg),
        "bg": _rel(a.bg),
        "mode": eff_mode,
        "size": list(out_im.size),
        "effects": effects,
        "active_effects": active,
        "seconds": round(time.time() - t0, 3),
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    sidecar_path = os.path.join(out_dir, f"{piece}.comp.json")
    with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sidecar, fh, indent=1)

    active_str = ", ".join(active) if active else "passthrough"
    return _emit(
        "pass",
        f"comp {ident}/{piece}: {eff_mode} ({out_im.width}x{out_im.height}; {active_str}; {sidecar['seconds']:.2f}s)",
        f"inspect {_rel(out_png) if not os.path.isabs(a.art) else out_png}",
        output=out_png.replace("\\", "/"),
        sidecar=sidecar_path.replace("\\", "/"),
        mode=eff_mode,
        size=list(out_im.size),
        active_effects=active,
    )


if __name__ == "__main__":
    raise SystemExit(main())
