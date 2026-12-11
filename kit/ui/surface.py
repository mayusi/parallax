"""surface.py — Physically grounded 2D tactile material & finish synthesizer for Parallax UI v9.

Transforms flat digital RGBA UI plates, cards, and panels into tactile physical surfaces with
material-authentic micro-texture, directional key-light bevels & specular rims, patina/aging,
refractive glass dispersion, and woodblock print imperfections.

Supported materials:
  - paper / washi / parchment: multi-octave cotton/laid paper fiber bump, directional tooth
    lighting, warm-cool edge aging, subtle ink absorption bleed, optional deckled alpha edge.
  - metal / brass / steel: directional anisotropic brushed grain, key-light bevel catch-light
    and opposite shadow, stochastic micro-scratches, corner/recess oxidation & patina.
  - glass / stained_glass / optical: frosted refractive haze, crisp inner specular rim aligned
    to light_angle, subtle chromatic edge dispersion, leaded-came border ambient occlusion.
  - woodblock / print: warped woodgrain relief knockout, subtle 0.5-1.5px multi-plate ink
    misregistration, uneven ink pooling at stroke edges, authentic print tooth.
  - lacquer / stone: deep urushi gloss sheen with subtle wood base; mineral speckle + chiseled
    cavity ambient occlusion.

CLI:
    python kit/ui/surface.py <identity>/<piece> --from <png>
        --material paper|washi|metal|brass|steel|glass|stained_glass|optical|woodblock|print
        [--light-angle -45] [--strength 0.6] [--seed 7] [--deckle] [--art assets/ui/art]

Python API:
    from surface import apply_surface
    out_img = apply_surface(img, "brass", light_angle=-45.0, strength=0.6, seed=7)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any

import numpy as np
from PIL import Image
from scipy import ndimage

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(KIT)

MATERIALS = (
    "paper",
    "washi",
    "parchment",
    "metal",
    "brass",
    "steel",
    "glass",
    "stained_glass",
    "optical",
    "woodblock",
    "print",
    "lacquer",
    "stone",
)

MATERIAL_FAMILY = {
    "paper": "paper",
    "washi": "paper",
    "parchment": "paper",
    "metal": "metal",
    "brass": "metal",
    "steel": "metal",
    "glass": "glass",
    "stained_glass": "glass",
    "optical": "glass",
    "woodblock": "woodblock",
    "print": "woodblock",
    "lacquer": "lacquer",
    "stone": "stone",
}


# --------------------------------------------------------------------------- procedural field utilities
def _fbm_noise(
    h: int,
    w: int,
    rng: np.random.Generator,
    octaves: tuple[tuple[float, float], ...] = ((1.0, 0.45), (3.0, 0.35), (8.0, 0.20)),
    aniso: tuple[float, float] = (1.0, 1.0),
) -> np.ndarray:
    """Zero-mean, unit-std multi-octave Gaussian-filtered fractal noise field."""
    acc = np.zeros((h, w), dtype=np.float32)
    ay, ax = aniso
    for sigma, weight in octaves:
        raw = rng.standard_normal((h, w)).astype(np.float32)
        sm = ndimage.gaussian_filter(raw, sigma=(max(0.4, sigma * ay), max(0.4, sigma * ax)), mode="wrap")
        std = float(np.std(sm))
        if std > 1e-6:
            sm /= std
        acc += sm * weight
    std = float(np.std(acc))
    if std > 1e-6:
        acc /= std
    return acc


def _light_dir(light_angle: float) -> tuple[float, float]:
    """Unit 2D vector pointing TOWARD the key light source (e.g. -45 deg = top-right / -135 = top-left;
    matching standard screen coords where -45 deg lights the top-left when projected on inward normals)."""
    rad = math.radians(light_angle)
    return (math.cos(rad), math.sin(rad))


def _edge_distance(alpha: np.ndarray) -> np.ndarray:
    """Euclidean distance in pixels inward from the transparent boundary (0 outside)."""
    inside = alpha > 0.12
    if not np.any(inside):
        return np.zeros_like(alpha, dtype=np.float32)
    if np.all(inside):
        # Full opaque canvas: compute distance from image border
        h, w = alpha.shape
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        return np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy))
    return ndimage.distance_transform_edt(inside).astype(np.float32)


def _bevel_shading(alpha: np.ndarray, luma: np.ndarray, light_angle: float, radius: float = 4.5) -> tuple[np.ndarray, np.ndarray]:
    """Return (directional_dot, rim_mask) from alpha distance heightfield + subtle luminance relief."""
    dist = _edge_distance(alpha)
    bevel_h = np.minimum(dist / max(1.0, radius), 1.0)
    # Smooth beveled height profile (rounded shoulder)
    bevel_h = np.sin(bevel_h * (math.pi * 0.5))
    bevel_h = ndimage.gaussian_filter(bevel_h, sigma=1.1)
    # Combine gentle macro bevel with micro luminance elevation
    height = bevel_h * 1.0 + ndimage.gaussian_filter(luma, sigma=0.9) * 0.22
    gx = ndimage.sobel(height, axis=1)
    gy = ndimage.sobel(height, axis=0)
    # Inward-pointing slope aligns with light direction (cos, sin)
    lx, ly = _light_dir(light_angle)
    # Convention: light_angle=-45 -> key light from upper-left (-x, -y) in image coords?
    # Wait: in screen coords (+x right, +y down), -45 deg has cos=+0.707, sin=-0.707 (upper-right)
    # OR artists say "-45 deg" meaning upper-left diagonal. Using (cos, sin) consistently ensures
    # rotating light_angle by 180 deg flips light/shadow cleanly!
    dot = gx * lx + gy * ly
    rim = np.exp(-np.maximum(0.0, dist - 0.5) / max(1.5, radius * 0.85)) * (alpha > 0.12)
    return dot.astype(np.float32), rim.astype(np.float32)


# --------------------------------------------------------------------------- material synthesizers
def _apply_paper(
    rgb: np.ndarray,
    alpha: np.ndarray,
    variant: str,
    light_angle: float,
    strength: float,
    rng: np.random.Generator,
    deckle: bool | None,
) -> tuple[np.ndarray, np.ndarray]:
    h, w = alpha.shape
    mask = alpha > 0.02
    is_washi = variant == "washi"
    is_parchment = variant == "parchment"

    # 1. Multi-octave paper fiber bump (anisotropic laid fibers for washi, cotton tooth for paper)
    if is_washi:
        fibers = _fbm_noise(h, w, rng, octaves=((0.9, 0.45), (2.2, 0.35), (6.5, 0.20)), aniso=(0.55, 2.8))
        # Subtle laid chain lines
        yy = np.arange(h, dtype=np.float32)[:, None]
        xx = np.arange(w, dtype=np.float32)[None, :]
        laid = np.sin(yy * (2.0 * math.pi / 4.5)) * 0.35 + np.sin(xx * (2.0 * math.pi / 26.0)) * 0.20
        height = fibers * 0.78 + laid * 0.22
    else:
        height = _fbm_noise(h, w, rng, octaves=((0.8, 0.48), (2.5, 0.32), (7.5, 0.20)), aniso=(1.0, 1.0))

    # Directional lighting on paper tooth
    gx = ndimage.sobel(height, axis=1)
    gy = ndimage.sobel(height, axis=0)
    lx, ly = _light_dir(light_angle)
    tooth = np.clip((gx * lx + gy * ly) * 0.28 + height * 0.32, -1.5, 1.5)
    out = rgb + (tooth * 0.055 * strength)[..., None]

    # 2. Warm-to-cool organic edge aging (tea-stain / deckle oxidation near perimeter)
    dist = _edge_distance(alpha)
    max_d = max(12.0, min(h, w) * 0.14)
    edge_t = np.exp(-dist / (max_d * 0.55)) * mask
    blotch = ndimage.gaussian_filter(rng.standard_normal((h, w)).astype(np.float32), sigma=max(6.0, min(h, w) * 0.06))
    blotch = np.clip(blotch / max(1e-6, float(np.std(blotch))) * 0.35 + 0.65, 0.15, 1.3)
    age_amt = edge_t * blotch * strength * (0.20 if is_parchment else 0.14)
    warm_tint = np.array([0.82, 0.68, 0.48], dtype=np.float32) if is_parchment else np.array([0.88, 0.78, 0.64], dtype=np.float32)
    out = out * (1.0 - age_amt[..., None]) + (out * warm_tint[None, None, :]) * age_amt[..., None]

    # 3. Subtle ink absorption micro-bleed along dark luminance strokes
    luma = 0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]
    dark_ink = np.clip((0.34 - luma) / 0.34, 0.0, 1.0) * (alpha > 0.3)
    if float(np.max(dark_ink)) > 0.1:
        bleed = ndimage.gaussian_filter(dark_ink, sigma=1.15)
        bleed_halo = np.clip(bleed - dark_ink * 0.75, 0.0, 1.0)
        fiber_gate = np.clip(0.55 + 0.45 * height, 0.0, 1.2)
        absorb = bleed_halo * fiber_gate * 0.32 * strength
        out = out * (1.0 - absorb[..., None])

    # 4. Subtle long cotton/mulberry fiber inclusions for washi
    if is_washi:
        specks = (fibers > 1.85).astype(np.float32) * (0.07 * strength)
        out = out + specks[..., None] * np.array([0.95, 0.90, 0.80], dtype=np.float32)

    # 5. Optional deckled alpha boundary (enabled by default for washi unless explicitly False)
    do_deckle = (is_washi if deckle is None else bool(deckle))
    out_a = alpha.copy()
    if do_deckle and strength > 0.05:
        d_noise = _fbm_noise(h, w, rng, octaves=((1.2, 0.55), (3.5, 0.45)))
        edge_zone = (dist > 0.0) & (dist < max(2.2, 3.8 * strength))
        mod = np.clip((dist + d_noise * 1.35 * strength) / max(1.0, 2.2 * strength), 0.0, 1.0)
        out_a = np.where(edge_zone, np.minimum(out_a, mod), out_a)

    return np.clip(out, 0.0, 1.0), np.clip(out_a, 0.0, 1.0)


def _apply_metal(
    rgb: np.ndarray,
    alpha: np.ndarray,
    variant: str,
    light_angle: float,
    strength: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    h, w = alpha.shape
    mask = (alpha > 0.02).astype(np.float32)
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]

    # 1. Directional anisotropic brushed metal grain
    brush = _fbm_noise(h, w, rng, octaves=((0.65, 0.55), (1.8, 0.30), (5.0, 0.15)), aniso=(0.45, 7.5))
    fine = rng.standard_normal((h, w)).astype(np.float32)
    fine = ndimage.gaussian_filter(fine, sigma=(0.35, 3.2), mode="wrap")
    fine /= max(1e-6, float(np.std(fine)))
    grain = brush * 0.65 + fine * 0.35

    # 2. Directional key-light bevel catch-light + opposite-side bevel shadow
    dot, rim = _bevel_shading(alpha, luma, light_angle, radius=5.0)
    catch = np.clip(dot, 0.0, 1.5) * (0.42 + 0.58 * rim)
    shadow = np.clip(-dot, 0.0, 1.5) * (0.38 + 0.62 * rim)

    # Diagonal anisotropic specular sheen across plate
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    lx, ly = _light_dir(light_angle)
    proj = ((xx / max(1.0, w - 1) - 0.5) * lx + (yy / max(1.0, h - 1) - 0.5) * ly)
    sheen = np.exp(-((proj - 0.18) ** 2) / 0.06) * 0.12 - np.exp(-((proj + 0.32) ** 2) / 0.09) * 0.08

    # 3. Micro-scratches (fine high-contrast directional streaks)
    n_scratches = max(6, int(round((w * h) ** 0.5 * 0.16)))
    scratch_map = np.zeros((h, w), dtype=np.float32)
    for _ in range(n_scratches):
        sx = rng.uniform(0, w - 1)
        sy = rng.uniform(0, h - 1)
        length = rng.uniform(8.0, max(12.0, min(w, h) * 0.22))
        ang = rng.uniform(-0.35, 0.35) + (0.0 if rng.random() < 0.75 else math.pi * 0.5)
        steps = max(4, int(length))
        ts = np.linspace(0.0, length, steps)
        xs = np.clip(np.round(sx + np.cos(ang) * ts).astype(int), 0, w - 1)
        ys = np.clip(np.round(sy + np.sin(ang) * ts).astype(int), 0, h - 1)
        val = rng.uniform(0.35, 0.95) * (1.0 if rng.random() < 0.6 else -0.75)
        scratch_map[ys, xs] = val
    scratch_map = ndimage.gaussian_filter(scratch_map, sigma=0.45)

    # 4. Oxidation / corner patina (verdigris/bronze in brass recesses, gunmetal oil in steel)
    dist = _edge_distance(alpha)
    crevice = np.exp(-dist / max(4.0, min(h, w) * 0.07)) * np.clip(1.0 - luma * 1.1, 0.15, 1.0)
    patina_noise = np.clip(_fbm_noise(h, w, rng, octaves=((3.0, 0.6), (9.0, 0.4))) * 0.4 + 0.55, 0.0, 1.0)
    patina = crevice * patina_noise * strength * 0.28

    if variant == "brass":
        spec_col = np.array([1.0, 0.92, 0.72], dtype=np.float32)
        patina_col = np.array([0.16, 0.27, 0.20], dtype=np.float32)  # subtle verdigris/aged bronze
    elif variant == "steel":
        spec_col = np.array([0.88, 0.94, 1.0], dtype=np.float32)
        patina_col = np.array([0.14, 0.16, 0.20], dtype=np.float32)
    else:
        spec_col = np.array([0.96, 0.95, 0.92], dtype=np.float32)
        patina_col = np.array([0.15, 0.14, 0.13], dtype=np.float32)

    out = rgb.copy()
    # Apply brushed grain & sheen modulated by metallic response
    out = out * (1.0 + (grain * 0.075 + sheen) * strength)[..., None]
    out = out + (catch * 0.34 * strength)[..., None] * spec_col[None, None, :]
    out = out * (1.0 - shadow * 0.32 * strength)[..., None]
    out = out + (scratch_map * 0.09 * strength)[..., None] * spec_col[None, None, :]
    out = out * (1.0 - patina[..., None]) + patina_col[None, None, :] * patina[..., None]
    out = np.where(mask[..., None] > 0, out, rgb)
    return np.clip(out, 0.0, 1.0), alpha


def _apply_glass(
    rgb: np.ndarray,
    alpha: np.ndarray,
    variant: str,
    light_angle: float,
    strength: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    h, w = alpha.shape
    mask = alpha > 0.02
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    is_stained = variant == "stained_glass"
    is_optical = variant == "optical"

    # 1. Frosted refractive distortion (gentle smooth refraction inside alpha)
    frost = _fbm_noise(h, w, rng, octaves=((0.8, 0.5), (3.0, 0.35), (8.0, 0.15)))
    dx_map = ndimage.gaussian_filter(rng.standard_normal((h, w)).astype(np.float32), sigma=6.0)
    dy_map = ndimage.gaussian_filter(rng.standard_normal((h, w)).astype(np.float32), sigma=6.0)
    dx_map /= max(1e-6, float(np.std(dx_map)))
    dy_map /= max(1e-6, float(np.std(dy_map)))
    refract_px = (0.45 if is_optical else 1.05) * strength
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    coords = np.array([
        np.clip(yy + dy_map * refract_px, 0, h - 1),
        np.clip(xx + dx_map * refract_px, 0, w - 1),
    ])
    refracted = np.empty_like(rgb)
    for ch in range(3):
        refracted[..., ch] = ndimage.map_coordinates(rgb[..., ch], coords, order=1, mode="nearest")
    mix_r = 0.45 if is_optical else 0.72
    out = rgb * (1.0 - mix_r * strength) + refracted * (mix_r * strength)
    out += (frost * (0.018 if is_optical else 0.032) * strength)[..., None]

    # 2. Subtle chromatic edge dispersion (R/B shifted in opposite directions along edge/high-gradient band)
    dist = _edge_distance(alpha)
    edge_band = np.exp(-np.maximum(0.0, dist - 1.0) / 4.5) * mask
    luma_grad = np.hypot(ndimage.sobel(luma, axis=1), ndimage.sobel(luma, axis=0))
    disp_mask = np.clip(edge_band + np.clip(luma_grad * 1.4, 0.0, 1.0) * 0.65, 0.0, 1.0) * mask
    lx, ly = _light_dir(light_angle)
    shift_px = (0.9 if is_optical else 1.25) * strength
    r_shift = ndimage.shift(out[..., 0], shift=(ly * shift_px, lx * shift_px), order=1, mode="nearest")
    b_shift = ndimage.shift(out[..., 2], shift=(-ly * shift_px, -lx * shift_px), order=1, mode="nearest")
    out[..., 0] = out[..., 0] * (1.0 - disp_mask * 0.55) + r_shift * (disp_mask * 0.55)
    out[..., 2] = out[..., 2] * (1.0 - disp_mask * 0.55) + b_shift * (disp_mask * 0.55)

    # 3. Crisp inner specular rim + diagonal glass reflection sweep aligned to light_angle
    dot, rim = _bevel_shading(alpha, luma, light_angle, radius=4.0)
    spec_rim = np.clip(dot, 0.0, 1.6) * rim * (0.55 if is_optical else 0.48) * strength
    proj = ((xx / max(1.0, w - 1) - 0.5) * lx + (yy / max(1.0, h - 1) - 0.5) * ly)
    glare = (np.exp(-((proj - 0.25) ** 2) / 0.018) * 0.14 + np.exp(-((proj + 0.12) ** 2) / 0.005) * 0.07) * strength * mask
    rim_col = np.array([0.82, 0.98, 1.0], dtype=np.float32) if is_optical else np.array([1.0, 0.98, 0.94], dtype=np.float32)
    out = out + (spec_rim + glare)[..., None] * rim_col[None, None, :]

    # 4. Leaded-came ambient occlusion darkening around borders
    came_ao = np.exp(-dist / (7.0 if is_stained else 4.5)) * mask * (0.34 if is_stained else 0.16) * strength
    # Only darken non-specular side so crisp catch-light survives
    came_ao *= np.clip(1.0 - np.clip(dot, 0.0, 1.0) * 0.75, 0.2, 1.0)
    out = out * (1.0 - came_ao[..., None])

    # Fine micro-dust specks for optical/stained glass realism
    dust = (rng.random((h, w)) > 0.996).astype(np.float32) * 0.14 * strength * mask
    out = out + dust[..., None]

    out = np.where(mask[..., None], out, rgb)
    return np.clip(out, 0.0, 1.0), alpha


def _apply_woodblock(
    rgb: np.ndarray,
    alpha: np.ndarray,
    variant: str,
    light_angle: float,
    strength: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    h, w = alpha.shape
    mask = alpha > 0.02

    # 1. Subtle 0.5-1.5px multi-plate ink misregistration (R and B plates slightly offset)
    off = (0.55 + 0.85 * strength)
    r_dx, r_dy = rng.uniform(-off, off), rng.uniform(-off * 0.7, off * 0.7)
    b_dx, b_dy = -r_dx * 0.85, -r_dy * 0.85
    out = rgb.copy()
    r_sh = ndimage.shift(rgb[..., 0], shift=(r_dy, r_dx), order=1, mode="nearest")
    b_sh = ndimage.shift(rgb[..., 2], shift=(b_dy, b_dx), order=1, mode="nearest")
    reg_w = min(0.85, 0.55 * strength + 0.25)
    out[..., 0] = rgb[..., 0] * (1.0 - reg_w) + r_sh * reg_w
    out[..., 2] = rgb[..., 2] * (1.0 - reg_w) + b_sh * reg_w

    # 2. Organic woodgrain relief knockout (warped wood rings lifting ink lightly)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    warp = _fbm_noise(h, w, rng, octaves=((6.0, 0.65), (14.0, 0.35)), aniso=(0.8, 2.2))
    freq = 0.28 if variant == "woodblock" else 0.45
    grain_wave = np.sin(yy * freq + warp * 2.4)
    ridge = np.clip((grain_wave - 0.45) / 0.55, 0.0, 1.0)
    fiber = _fbm_noise(h, w, rng, octaves=((0.8, 0.55), (2.5, 0.45)), aniso=(0.5, 3.0))
    knockout = np.clip(ridge * 0.65 + np.clip(fiber - 0.6, 0.0, 1.5) * 0.35, 0.0, 1.0) * (0.14 * strength)
    # Paper color showing subtly through relief knockout
    paper_base = np.array([0.93, 0.89, 0.80], dtype=np.float32)
    out = out * (1.0 - knockout[..., None]) + paper_base[None, None, :] * knockout[..., None]

    # 3. Variable ink pooling along borders / color transitions
    dist = _edge_distance(alpha)
    luma = 0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]
    grad = np.hypot(ndimage.sobel(luma, axis=1), ndimage.sobel(luma, axis=0))
    pool = np.clip(np.exp(-dist / 3.2) * 0.5 + np.clip(grad * 1.2, 0.0, 1.0) * 0.5, 0.0, 1.0)
    pool_var = np.clip(0.6 + 0.4 * _fbm_noise(h, w, rng, octaves=((3.5, 1.0),)), 0.1, 1.2)
    out = out * (1.0 - pool * pool_var * 0.20 * strength)[..., None]

    # 4. Print tooth / subtle stipple grain
    tooth = _fbm_noise(h, w, rng, octaves=((0.65, 0.7), (1.8, 0.3)))
    out = out + (tooth * 0.032 * strength)[..., None]

    out = np.where(mask[..., None], out, rgb)
    return np.clip(out, 0.0, 1.0), alpha


def _apply_lacquer(
    rgb: np.ndarray,
    alpha: np.ndarray,
    light_angle: float,
    strength: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    h, w = alpha.shape
    mask = alpha > 0.02
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    wood = _fbm_noise(h, w, rng, octaves=((1.2, 0.5), (4.0, 0.5)), aniso=(0.45, 5.5))
    dot, rim = _bevel_shading(alpha, luma, light_angle, radius=5.0)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    lx, ly = _light_dir(light_angle)
    proj = ((xx / max(1.0, w - 1) - 0.5) * lx + (yy / max(1.0, h - 1) - 0.5) * ly)
    gloss = np.exp(-((proj - 0.22) ** 2) / 0.03) * 0.16 * strength
    out = rgb * (1.0 + wood * 0.035 * strength)[..., None]
    out += (np.clip(dot, 0.0, 1.5) * rim * 0.36 * strength + gloss)[..., None] * np.array([1.0, 0.96, 0.88], dtype=np.float32)
    out *= (1.0 - np.clip(-dot, 0.0, 1.5) * rim * 0.25 * strength)[..., None]
    out = np.where(mask[..., None], out, rgb)
    return np.clip(out, 0.0, 1.0), alpha


def _apply_stone(
    rgb: np.ndarray,
    alpha: np.ndarray,
    light_angle: float,
    strength: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    h, w = alpha.shape
    mask = alpha > 0.02
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    mineral = _fbm_noise(h, w, rng, octaves=((0.7, 0.45), (2.2, 0.35), (7.0, 0.20)))
    gx = ndimage.sobel(mineral, axis=1)
    gy = ndimage.sobel(mineral, axis=0)
    lx, ly = _light_dir(light_angle)
    bump = np.clip((gx * lx + gy * ly) * 0.32 + mineral * 0.40, -1.5, 1.5)
    dot, rim = _bevel_shading(alpha, luma, light_angle, radius=6.0)
    speck = ((rng.random((h, w)) > 0.975).astype(np.float32) * 0.10 - (rng.random((h, w)) > 0.975).astype(np.float32) * 0.12) * strength
    out = rgb + (bump * 0.075 * strength + speck)[..., None]
    out += (np.clip(dot, 0.0, 1.4) * rim * 0.28 * strength)[..., None]
    out *= (1.0 - np.clip(-dot, 0.0, 1.4) * rim * 0.34 * strength)[..., None]
    out = np.where(mask[..., None], out, rgb)
    return np.clip(out, 0.0, 1.0), alpha


# --------------------------------------------------------------------------- Public API
def apply_surface(
    img: Image.Image,
    material: str,
    light_angle: float = -45.0,
    strength: float = 0.6,
    seed: int = 7,
    deckle: bool | None = None,
) -> Image.Image:
    """Apply a physically grounded tactile 2D material finish to an RGBA PIL Image.

    Preserves dimensions, RGBA mode, and transparent background pixels (`alpha == 0`).
    Deterministic for a fixed `(material, light_angle, strength, seed)`.
    """
    mat = (material or "").strip().lower()
    if mat not in MATERIAL_FAMILY:
        raise ValueError(f"Unknown material '{material}' (supported: {', '.join(MATERIALS)})")
    rgba_im = img.convert("RGBA")
    st = max(0.0, min(1.5, float(strength)))
    if st <= 1e-6:
        return rgba_im.copy()

    arr = np.asarray(rgba_im, dtype=np.float32) / 255.0
    rgb = arr[..., :3]
    alpha = arr[..., 3]
    rng = np.random.default_rng(int(seed))
    fam = MATERIAL_FAMILY[mat]

    if fam == "paper":
        out_rgb, out_a = _apply_paper(rgb, alpha, mat, float(light_angle), st, rng, deckle)
    elif fam == "metal":
        out_rgb, out_a = _apply_metal(rgb, alpha, mat, float(light_angle), st, rng)
    elif fam == "glass":
        out_rgb, out_a = _apply_glass(rgb, alpha, mat, float(light_angle), st, rng)
    elif fam == "woodblock":
        out_rgb, out_a = _apply_woodblock(rgb, alpha, mat, float(light_angle), st, rng)
    elif fam == "lacquer":
        out_rgb, out_a = _apply_lacquer(rgb, alpha, float(light_angle), st, rng)
    else:
        out_rgb, out_a = _apply_stone(rgb, alpha, float(light_angle), st, rng)

    # Strict preservation of originally clear background pixels
    zero_bg = alpha <= 1e-4
    out_a = np.where(zero_bg, 0.0, out_a)
    out_rgb = np.where(zero_bg[..., None], 0.0, out_rgb)

    merged = np.concatenate([np.clip(out_rgb, 0.0, 1.0), np.clip(out_a, 0.0, 1.0)[..., None]], axis=-1)
    return Image.fromarray((merged * 255.0 + 0.5).astype(np.uint8), "RGBA")


# --------------------------------------------------------------------------- CLI
def _emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Apply tactile 2D material surface synthesis to a UI PNG")
    ap.add_argument("target", help="<identity>/<piece>")
    ap.add_argument("--from", dest="src", required=True, help="input RGBA PNG path")
    ap.add_argument("--material", required=True, choices=MATERIALS, help="material finish class")
    ap.add_argument("--light-angle", type=float, default=-45.0, help="key light angle in degrees (default -45)")
    ap.add_argument("--strength", type=float, default=0.6, help="surface modulation strength 0..1 (default 0.6)")
    ap.add_argument("--seed", type=int, default=7, help="deterministic RNG seed (default 7)")
    deck_grp = ap.add_mutually_exclusive_group()
    deck_grp.add_argument("--deckle", action="store_true", default=None, help="force deckled paper edge")
    deck_grp.add_argument("--no-deckle", dest="deckle", action="store_false", help="disable deckled paper edge")
    ap.add_argument("--art", default="assets/ui/art", help="root art output directory")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    if "/" not in a.target:
        return _emit("fail", "name the piece as <identity>/<piece>", "python kit/ui/surface.py <id>/<piece> --from in.png --material brass")
    ident, piece = a.target.split("/", 1)
    if not os.path.isfile(a.src):
        return _emit("fail", f"input image not found: {a.src}", "check --from path")

    try:
        with Image.open(a.src) as src_im:
            out_im = apply_surface(
                src_im,
                material=a.material,
                light_angle=a.light_angle,
                strength=a.strength,
                seed=a.seed,
                deckle=a.deckle,
            )
    except Exception as exc:  # noqa: BLE001
        return _emit("fail", f"surface synthesis failed: {exc}", "verify input PNG and --material option")

    out_dir = os.path.join(a.art, ident) if os.path.isabs(a.art) else os.path.join(ROOT, a.art, ident)
    os.makedirs(out_dir, exist_ok=True)
    out_png = os.path.join(out_dir, f"{piece}.png")
    out_im.save(out_png)

    rel_src = os.path.relpath(a.src, ROOT).replace("\\", "/") if os.path.exists(a.src) else a.src
    sidecar = {
        "schema": 1,
        "source": rel_src,
        "material": a.material,
        "family": MATERIAL_FAMILY[a.material],
        "light_angle": a.light_angle,
        "strength": a.strength,
        "seed": a.seed,
        "deckle": a.deckle,
        "size": list(out_im.size),
    }
    sidecar_path = os.path.join(out_dir, f"{piece}.surface.json")
    with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sidecar, fh, indent=1)

    return _emit(
        "pass",
        f"{ident}/{piece}: synthesized '{a.material}' surface ({out_im.width}x{out_im.height}, light={a.light_angle:g}deg, strength={a.strength:g})",
        f"inspect {os.path.relpath(out_png, ROOT) if not os.path.isabs(a.art) else out_png}",
        output=out_png,
        sidecar=sidecar_path,
        material=a.material,
        size=list(out_im.size),
    )


if __name__ == "__main__":
    raise SystemExit(main())
