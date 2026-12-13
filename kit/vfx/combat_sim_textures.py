"""combat_sim_textures.py — Blade-Arts & Hydro-Pyro Volumetric Simulation Texture/Flipbook Pack generator.

Combines REAL GPU-simulated volumetric fire/smoke (via kit/vfx/sim_fx.py --gpu -> gpusim.py),
3D breakaway water spray & liquid crown splashes (via sim_fx.py), and high-contrast anime
blade-arts / ocean-wave / ground-fissure textures into build/textures/, writes matching
recipes in assets/textures/, and registers all entries cleanly in assets/effects/_textures.json.

Contents:
  1. GPU Volumetric Smoke & Fire (sim_fx.bake_smoke_fire(..., use_gpu=True)):
     - sim_volcano_fire_fb       (1024x1024, grid=4, OneShot) + 5-way lit (512x512) + normal
     - sim_pyroclastic_smoke_fb  (1024x1024, grid=4, OneShot) + 5-way lit (512x512) + normal
  2. 3D Breakaway Water Spray, Liquid Crown & Stylized Wave Ribbon:
     - sim_water_spray_fb        (1024x1024, grid=4, OneShot) + 4-yaw impostors
     - sim_water_crown_fb        (1024x1024, grid=4, OneShot) + 4-yaw impostors
     - water_wave_ribbon         (1024x512,  grid=1, TileU)
  3. High-Contrast Anime Blade-Arts & Ground Scorch Textures:
     - blade_slash_streak        (1024x512,  grid=1, TileU)
     - blade_impact_burst_fb     (1024x1024, grid=4, OneShot)
     - ground_scorch_fissure     (1024x1024, grid=1, Static)

Usage:
  python kit/vfx/combat_sim_textures.py [--out build/textures] [--specs assets/textures]
      [--registry assets/effects/_textures.json] [--sheet build/textures/combat_sim_textures_sheet.png]
      [--grid-res 128] [--no-gpu] [--no-register]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import sim_fx as SF  # noqa: E402

TAU = math.pi * 2.0
LIT_SIDES: tuple[str, ...] = ("top", "left", "right", "back", "front")

FALLBACK_SPARKLES = "rbxasset://textures/particles/sparkles_main.dds"
FALLBACK_FIRE = "rbxasset://textures/particles/fire_main.dds"
FALLBACK_SMOKE = "rbxasset://textures/particles/smoke_main.dds"


# ---------------------------------------------------------------------------
# Deterministic noise & cell-border safety helpers
# ---------------------------------------------------------------------------

def _value_noise_2d(x: np.ndarray, y: np.ndarray, seed: int = 1, period_x: int | None = None) -> np.ndarray:
    ix = np.floor(x).astype(np.int64)
    iy = np.floor(y).astype(np.int64)
    fx = (x - ix).astype(np.float32)
    fy = (y - iy).astype(np.float32)
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)

    ix0 = ix % period_x if period_x else ix
    ix1 = (ix + 1) % period_x if period_x else (ix + 1)

    def h2(px: np.ndarray, py: np.ndarray) -> np.ndarray:
        n = (px * np.int64(374761393) + py * np.int64(668265263) + np.int64(seed) * np.int64(1442695041)) & np.int64(0x7FFFFFFF)
        n = ((n ^ (n >> np.int64(13))) * np.int64(1274126177)) & np.int64(0x7FFFFFFF)
        n = (n ^ (n >> np.int64(16))) & np.int64(0x7FFFFFFF)
        return (n / np.float64(2147483647.0)).astype(np.float32)

    a = h2(ix0, iy)
    b = h2(ix1, iy)
    c = h2(ix0, iy + 1)
    d = h2(ix1, iy + 1)
    return a * (1.0 - ux) * (1.0 - uy) + b * ux * (1.0 - uy) + c * (1.0 - ux) * uy + d * ux * uy


def _fbm_2d(
    x: np.ndarray,
    y: np.ndarray,
    octaves: int = 4,
    seed: int = 1,
    period_x: int | None = None,
) -> np.ndarray:
    val = np.zeros_like(x, dtype=np.float32)
    amp = 0.5
    freq = 1
    norm = 0.0
    for o in range(octaves):
        px = period_x * freq if period_x else None
        val += amp * _value_noise_2d(x * freq, y * freq - o * 7.3, seed=seed + o * 97, period_x=px)
        norm += amp
        amp *= 0.52
        freq *= 2
    return val / max(norm, 1e-6)


def _cell_border_mask(cell: int, margin_frac: float = 0.08) -> np.ndarray:
    """Smooth rectangular-radial cell border mask that guarantees 0 alpha on the outer pixel ring."""
    m = max(2, int(round(cell * margin_frac)))
    lin = np.ones(cell, dtype=np.float32)
    ramp = np.linspace(0.0, 1.0, m, dtype=np.float32) ** 1.4
    lin[:m] = ramp
    lin[-m:] = ramp[::-1]
    lin[0] = 0.0
    lin[-1] = 0.0
    rect = lin[:, None] * lin[None, :]
    return rect


def _enforce_zero_cell_borders(sheet: Image.Image, grid: int = 4, margin_frac: float = 0.075, fade_last: bool = False) -> Image.Image:
    """Apply clean per-cell border fade so max_cell_border_alpha == 0 across every flipbook cell."""
    arr = np.asarray(sheet.convert("RGBA"), dtype=np.float32)
    cell = arr.shape[0] // grid
    mask = _cell_border_mask(cell, margin_frac)
    for r in range(grid):
        for c in range(grid):
            idx = r * grid + c
            sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
            sub[..., 3] *= mask
            if fade_last and idx == grid * grid - 1:
                sub[..., 3] *= 0.15
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGBA")


def _enhance_sim_contrast(
    sheet: Image.Image,
    mode: str,
    grid: int = 4,
) -> Image.Image:
    """Boost readability of volumetric sim_fx sheets while preserving directional lighting cues."""
    arr = np.asarray(sheet.convert("RGBA"), dtype=np.float32) / 255.0
    cell = arr.shape[0] // grid
    mask = _cell_border_mask(cell, 0.07)
    for r in range(grid):
        for c in range(grid):
            idx = r * grid + c
            sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
            rgb = sub[..., :3]
            a = sub[..., 3]
            if mode == "fire":
                # Preserve fiery incandescent peak & crisp dark-charred plume silhouette
                a = np.clip(a * 1.25, 0.0, 1.0)
                rgb = np.clip(np.power(np.clip(rgb, 0.0, 1.0), 0.90) * 1.15, 0.0, 1.0)
            elif mode == "smoke":
                # Sculpted pyroclastic ash contrast (rich shadows + crisp lit crests)
                a = np.clip(a * 1.28, 0.0, 1.0)
                rgb = np.clip((rgb - 0.06) * 1.18 + 0.04, 0.0, 1.0)
            elif mode == "water":
                # Crisp turquoise/white foam specular crests + deep ocean-teal core
                a = np.clip(a * 1.18, 0.0, 1.0)
                lum = rgb.mean(axis=-1, keepdims=True)
                foam_hi = np.clip((lum - 0.62) * 2.5, 0.0, 1.0)
                tint = np.array([0.16, 0.78, 1.00], dtype=np.float32)
                rgb = np.clip(rgb * (0.75 + 0.35 * tint) + foam_hi * 0.28, 0.0, 1.0)
            # Gentle OneShot dissolve envelope on final 2 cells for seamless termination
            tail = 1.0 if idx < 13 else (0.55 if idx == 13 else (0.25 if idx == 14 else 0.0))
            sub[..., :3] = rgb
            sub[..., 3] = a * mask * tail
    return Image.fromarray(np.clip(arr * 255.0, 0, 255).astype(np.uint8), mode="RGBA")


def _tight_frame_gpu_pack(
    main_sheet: Image.Image,
    lit_sheets: dict[str, Image.Image],
    nrm_sheet: Image.Image,
    grid: int = 4,
    margin: float = 0.12,
) -> tuple[Image.Image, dict[str, Image.Image], Image.Image]:
    """Zoom all 16 cells uniformly around the union alpha bbox so GPU plumes fill ~78% of each cell cleanly."""
    arr = np.asarray(main_sheet.convert("RGBA"))
    cell = arr.shape[0] // grid
    union = np.zeros((cell, cell), dtype=bool)
    for r in range(grid):
        for c in range(grid):
            union |= arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell, 3] > 12
    ys, xs = np.where(union)
    if len(xs) < 16:
        return main_sheet, lit_sheets, nrm_sheet

    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
    span = max(x1 - x0 + 1, y1 - y0 + 1)
    # Only zoom in if the plume occupies under 74% of the cell
    if span >= cell * 0.74:
        return main_sheet, lit_sheets, nrm_sheet

    half = max(16.0, span * 0.5 / max(1.0 - 2.0 * margin, 0.35))
    bx0 = int(max(0, math.floor(cx - half)))
    by0 = int(max(0, math.floor(cy - half)))
    bx1 = int(min(cell, math.ceil(cx + half)))
    by1 = int(min(cell, math.ceil(cy + half)))

    def _crop_all(sheet: Image.Image) -> Image.Image:
        out = Image.new("RGBA", sheet.size, (0, 0, 0, 0))
        sc = sheet.width // grid
        for r in range(grid):
            for c in range(grid):
                tile = sheet.crop((c * sc + bx0, r * sc + by0, c * sc + bx1, r * sc + by1))
                out.paste(tile.resize((sc, sc), Image.Resampling.LANCZOS), (c * sc, r * sc))
        return out

    return _crop_all(main_sheet), {s: _crop_all(im) for s, im in lit_sheets.items()}, _crop_all(nrm_sheet)


def _resize_sheet(sheet: Image.Image, target_size: int, grid: int = 4) -> Image.Image:
    """Resize a 4x4 flipbook cell-by-cell to prevent inter-cell Lanczos bleed."""
    src_cell = sheet.width // grid
    dst_cell = target_size // grid
    out = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
    for r in range(grid):
        for c in range(grid):
            tile = sheet.crop((c * src_cell, r * src_cell, (c + 1) * src_cell, (r + 1) * src_cell))
            rs = tile.resize((dst_cell, dst_cell), Image.Resampling.LANCZOS)
            out.paste(rs, (c * dst_cell, r * dst_cell))
    return _enforce_zero_cell_borders(out, grid=grid, margin_frac=0.07)


# ---------------------------------------------------------------------------
# Stylized Wave Ribbon, Blade Slash Streak, Blade Impact Burst, Ground Fissure
# ---------------------------------------------------------------------------

def gen_water_wave_ribbon(width: int = 1024, height: int = 512) -> Image.Image:
    """Seamless H-tiling (1024x512, TileU) stylized anime ocean wave + breaking whitecap foam ribbon."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    u = xx / width   # [0, 1) periodic
    v = yy / height  # 0 top -> 1 bottom

    # Periodic wave crest profile (3 surging anime wave crests across U)
    crest_y = (
        0.30
        + 0.085 * np.sin(u * 3.0 * TAU)
        + 0.042 * np.sin(u * 6.0 * TAU + 1.1)
        + 0.018 * np.cos(u * 12.0 * TAU - 0.6)
    )
    trough_y = 0.86 + 0.03 * np.sin(u * 3.0 * TAU + 0.8)

    # Periodic curl/foam noise in U
    n_big = _fbm_2d(u * 8.0, v * 5.0 + 0.4 * np.sin(u * 3.0 * TAU), octaves=4, seed=311, period_x=8)
    n_fine = _fbm_2d(u * 24.0, v * 12.0 + n_big * 1.4, octaves=3, seed=353, period_x=24)

    # Main wave body mask between crest and trough
    top_edge = crest_y + (n_big - 0.5) * 0.14
    body = np.clip((v - top_edge) / 0.07, 0.0, 1.0) * np.clip((trough_y - v) / 0.14, 0.0, 1.0)

    # Stylized anime breaking whitecap foam ridge along crest + swirling foam streaks inside body
    dist_crest = np.abs(v - top_edge)
    whitecap = np.exp(-((dist_crest / 0.065) ** 2)) * np.clip(n_fine * 1.6 - 0.22, 0.0, 1.0)
    # Curved internal flow-line streaks running along the wave
    flow_phase = (v - top_edge) * 18.0 + 1.8 * np.sin(u * 6.0 * TAU) + (n_big - 0.5) * 3.2
    streaks = (np.clip(np.sin(flow_phase * math.pi), 0.0, 1.0) ** 4.0) * body * np.clip(n_fine * 1.4 - 0.25, 0.0, 1.0)

    # Flying sea-spray droplets above the breaking crest (seamless periodic U)
    spray = np.zeros((height, width), dtype=np.float32)
    rng = np.random.default_rng(319)
    for _ in range(95):
        su = float(rng.uniform(0.0, 1.0))
        crest_at = 0.30 + 0.085 * math.sin(su * 3.0 * TAU) + 0.042 * math.sin(su * 6.0 * TAU + 1.1)
        sv = crest_at - float(rng.uniform(0.03, 0.19))
        sr = float(rng.uniform(0.005, 0.015))
        # Wrapped horizontal distance
        du = np.minimum(np.abs(u - su), 1.0 - np.abs(u - su)) * (width / height)
        dv = v - sv
        spray = np.maximum(spray, np.exp(-((du * du + dv * dv) / (sr * sr))))

    # Soft vertical top/bottom alpha envelope
    vert_env = np.clip(v / 0.08, 0.0, 1.0) * np.clip((1.0 - v) / 0.10, 0.0, 1.0)

    # Color ramp: deep abyssal teal trough -> luminous cerulean mid -> vivid turquoise upper -> pure crisp whitecap foam
    depth_t = np.clip((v - top_edge) / max(0.48, 0.01), 0.0, 1.0)
    foam = np.clip(whitecap * 1.35 + streaks * 0.65 + spray * 1.05, 0.0, 1.0)

    base_r = 0.04 + 0.12 * (1.0 - depth_t)
    base_g = 0.28 + 0.48 * (1.0 - depth_t)
    base_b = 0.56 + 0.42 * (1.0 - depth_t)

    r = np.clip(base_r * (1.0 - foam) + 0.96 * foam, 0.0, 1.0)
    g = np.clip(base_g * (1.0 - foam) + 0.99 * foam, 0.0, 1.0)
    b = np.clip(base_b * (1.0 - foam) + 1.00 * foam, 0.0, 1.0)
    alpha = np.clip((body * (0.72 + 0.28 * n_big) + foam * 0.95) * vert_env, 0.0, 1.0)

    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_blade_slash_streak(width: int = 1024, height: int = 512) -> Image.Image:
    """Razor-sharp anime sword-arc brush stroke (1024x512, TileU) with ink-black core contrast & speed streaks."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    u = xx / width   # along slash arc (periodic in U for seamless scrolling)
    v = yy / height  # 0 leading edge -> 1 trailing wake

    # Periodic brush bristle noise stretched horizontally along the slash direction
    bristle_hi = _fbm_2d(u * 4.0, v * 28.0, octaves=4, seed=501, period_x=4)
    bristle_lo = _fbm_2d(u * 2.0, v * 10.0, octaves=3, seed=523, period_x=2)

    # Leading edge curve (razor-sharp luminous blade tip at v ~ 0.16..0.24)
    lead_v = 0.20 + 0.03 * np.sin(u * 2.0 * TAU) + (bristle_lo - 0.5) * 0.04
    dist_lead = v - lead_v

    # Razor incandescent leading blade edge
    lead_core = np.exp(-((dist_lead / 0.032) ** 2))
    lead_glow = np.exp(-((dist_lead / 0.095) ** 2))

    # Trailing speed-streak brush feathering behind the blade (v > lead_v)
    behind = np.clip(dist_lead / 0.62, 0.0, 1.0)
    in_wake = (dist_lead >= -0.02).astype(np.float32)
    wake_env = np.clip(1.0 - behind, 0.0, 1.0) ** 1.35 * in_wake
    # High-contrast horizontal calligraphic bristle streaks
    streaks = np.clip((bristle_hi - 0.30 - 0.32 * behind) / 0.30, 0.0, 1.0) * wake_env

    # Dramatic anime ink-black core shadow vein right behind the leading edge (v ~ lead_v + 0.11..0.22)
    ink_band = np.exp(-(((dist_lead - 0.14) / 0.075) ** 2)) * np.clip(bristle_hi * 1.45 - 0.15, 0.0, 1.0)
    # Secondary luminous electric rim behind the ink vein for extreme figure-ground pop
    second_arc = np.exp(-(((dist_lead - 0.28) / 0.045) ** 2)) * np.clip(bristle_hi * 1.5 - 0.25, 0.0, 1.0)

    # Vertical clean edge fade
    vert_env = np.clip(v / 0.06, 0.0, 1.0) * np.clip((1.0 - v) / 0.08, 0.0, 1.0)

    # Compose RGB: pure bright tintable white/silver on leading edge & streaks, deep ink-charcoal in shadow vein
    lum = np.clip(lead_core * 1.35 + lead_glow * 0.65 + streaks * 0.85 + second_arc * 0.90, 0.0, 1.0)
    # Carve stark ink-black contrast vein while keeping alpha opaque on the ink stroke!
    ink_cut = np.clip(ink_band * 0.92, 0.0, 0.92)
    final_lum = np.clip(lum * (1.0 - ink_cut) + 0.03 * ink_cut + lead_core * 0.95, 0.0, 1.0)
    alpha = np.clip((lead_core * 1.2 + lead_glow * 0.65 + streaks * 0.95 + ink_band * 0.95 + second_arc * 0.80) * vert_env, 0.0, 1.0)

    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    l_u8 = np.clip(final_lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_blade_impact_burst_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 OneShot): razor cross-cut anime diamond flash + shock-ring + ink-splatter sparks."""
    cells: list[np.ndarray] = []
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    half = (cell - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    rr = np.sqrt(nx * nx + ny * ny) + 1e-6
    ang = np.arctan2(ny, nx)
    bmask = _cell_border_mask(cell, 0.08)

    rng = np.random.default_rng(607)
    spark_ang = rng.uniform(0.0, TAU, size=36)
    spark_spd = rng.uniform(0.55, 1.10, size=36)
    spark_is_ink = rng.random(size=36) < 0.38
    spark_len = rng.uniform(0.08, 0.22, size=36)

    for f in range(16):
        k = f / 15.0
        rise = min(1.0, (f + 1.0) / 1.6)
        fade = 1.0 if f <= 9 else max(0.0, (15.0 - f) / 5.5) ** 1.3
        env = 0.0 if f == 15 else rise * fade

        # Asymmetric razor cross-cut anime slash lines (tilted 28 deg & -62 deg)
        cross = np.zeros_like(rr)
        for theta, length_mul, thick in ((0.48, 0.92, 0.032), (-1.08, 0.72, 0.024)):
            ca, sa = math.cos(theta), math.sin(theta)
            lx = nx * ca + ny * sa
            ly = -nx * sa + ny * ca
            span = (0.35 + 0.58 * math.sin(min(1.0, k * 2.2) * math.pi * 0.5)) * length_mul
            taper = np.clip(1.0 - np.abs(lx) / max(span, 0.08), 0.0, 1.0) ** 1.2
            w_eff = np.maximum(0.006, thick * (1.15 - 0.65 * k) * taper)
            blade = np.exp(-((ly / w_eff) ** 2)) * (np.abs(lx) < span)
            cross = np.maximum(cross, blade)
        cross *= np.clip(1.25 - k * 1.45, 0.0, 1.0)

        # Crisp 4-point central impact diamond flare
        diam = np.abs(nx) ** 0.65 + np.abs(ny) ** 0.65
        flare_r = 0.46 * math.sin(min(1.0, (k + 0.08) * 1.9) * math.pi * 0.5) * np.clip(1.15 - k * 1.2, 0.0, 1.0)
        flare = np.clip(1.0 - diam / max(flare_r, 0.04), 0.0, 1.0) ** 1.5

        # High-velocity jagged shockwave ring
        fbm = _fbm_2d(nx * 4.5 + k * 2.0, ny * 4.5 - k * 1.5, octaves=3, seed=619)
        ring_r = 0.14 + 0.70 * (k ** 0.58)
        ring_w = 0.065 * (1.0 - 0.40 * k)
        ring = np.exp(-((rr - ring_r) / max(ring_w, 0.018)) ** 2) * (0.45 + 0.85 * fbm)
        # Break ring into sharp speed shards on late frames
        shard_cut = np.clip(fbm - max(0.0, (k - 0.35) * 0.9), 0.0, 1.0) / 0.35
        ring *= np.clip(shard_cut + 0.35 * (1.0 - k), 0.0, 1.0)

        # Flying elongated metallic sparks + dark anime ink-splatter streaks
        bright_sparks = np.zeros_like(rr)
        ink_sparks = np.zeros_like(rr)
        for sa, sp, is_ink, slen in zip(spark_ang, spark_spd, spark_is_ink, spark_len):
            dist = 0.10 + 0.78 * (k ** 0.68) * sp
            if dist > 0.88:
                continue
            ca, sna = math.cos(sa), math.sin(sa)
            cx_s, cy_s = ca * dist, sna * dist
            dx, dy = nx - cx_s, ny - cy_s
            along = dx * ca + dy * sna
            perp = -dx * sna + dy * ca
            hl = slen * (1.1 - 0.55 * k)
            hw = 0.016 if not is_ink else 0.024
            streak = np.exp(-((along / max(hl, 0.02)) ** 2) - ((perp / hw) ** 2))
            if is_ink:
                ink_sparks = np.maximum(ink_sparks, streak * (1.0 - 0.55 * k))
            else:
                bright_sparks = np.maximum(bright_sparks, streak * (1.1 - 0.5 * k))

        # High-contrast anime composition: crisp white-gold flash & sparks + stark ink-black splatter flecks
        bright = np.clip((cross * 1.35 + flare * 1.30 + ring * 1.05 + bright_sparks * 1.25) * env, 0.0, 1.4)
        ink = np.clip(ink_sparks * env * 1.15, 0.0, 1.0)

        # White-hot tintable core with sharp dark ink-splatter flecks (preserving alpha on ink!)
        b_cl = np.clip(bright, 0.0, 1.0)
        ink_only = ink * np.clip(1.0 - bright * 1.5, 0.0, 1.0)
        r_ch = np.clip(b_cl * 1.0 + 0.04 * ink_only, 0.0, 1.0)
        g_ch = np.clip((b_cl ** 1.08) * 0.96 + 0.04 * ink_only, 0.0, 1.0)
        b_ch = np.clip((b_cl ** 1.18) * 0.92 + 0.07 * ink_only, 0.0, 1.0)
        alpha = np.clip((1.0 - np.exp(-bright * 3.8)) + ink_only * 0.95, 0.0, 1.0) * bmask

        rgba = np.zeros((cell, cell, 4), dtype=np.uint8)
        rgba[..., 0] = np.clip(r_ch * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 1] = np.clip(g_ch * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 2] = np.clip(b_ch * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        cells.append(rgba)

    sheet = np.zeros((cell * 4, cell * 4, 4), dtype=np.uint8)
    for idx, frame in enumerate(cells):
        r, c = divmod(idx, 4)
        sheet[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell] = frame
    return Image.fromarray(sheet, mode="RGBA")


def _jagged_crack(
    p0: tuple[float, float],
    p1: tuple[float, float],
    rng: np.random.Generator,
    depth: int = 4,
    disp: float = 36.0,
) -> list[tuple[float, float]]:
    pts = [p0, p1]
    cur = disp
    for _ in range(depth):
        nxt = [pts[0]]
        for a, b in zip(pts[:-1], pts[1:]):
            mx, my = (a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5
            dx, dy = b[0] - a[0], b[1] - a[1]
            mag = math.hypot(dx, dy) + 1e-6
            nx, ny = -dy / mag, dx / mag
            off = float(rng.normal(0.0, cur))
            nxt.append((mx + nx * off, my + ny * off))
            nxt.append(b)
        pts = nxt
        cur *= 0.56
    return pts


def gen_ground_scorch_fissure(size: int = 1024) -> Image.Image:
    """1024x1024 (Static): jagged cleaved-earth crater scorch + dark charred rim + molten glowing cracks."""
    rng = np.random.default_rng(733)
    cx = cy = size * 0.5
    R = size * 0.45

    crack_core = Image.new("L", (size, size), 0)
    crack_rim = Image.new("L", (size, size), 0)
    dc = ImageDraw.Draw(crack_core)
    dr = ImageDraw.Draw(crack_rim)

    # 10 primary jagged fissure veins radiating from impact epicenter + 22 secondary forks
    for i in range(10):
        ang = (i / 10.0) * TAU + float(rng.uniform(-0.18, 0.18))
        length = R * float(rng.uniform(0.68, 0.96))
        p0 = (cx + math.cos(ang) * R * 0.04, cy + math.sin(ang) * R * 0.04)
        p1 = (cx + math.cos(ang) * length, cy + math.sin(ang) * length)
        pts = _jagged_crack(p0, p1, rng, depth=4, disp=size * 0.032)

        # Draw tapered thick charred groove + narrower incandescent inner lava/energy vein
        for seg_idx, (a, b) in enumerate(zip(pts[:-1], pts[1:])):
            t = seg_idx / max(len(pts) - 1, 1)
            w_rim = max(4, int(round(20 * (1.0 - 0.68 * t))))
            w_core = max(2, int(round(9 * (1.0 - 0.72 * t))))
            dr.line((a, b), fill=255, width=w_rim)
            dc.line((a, b), fill=int(round(255 * (1.0 - 0.35 * t))), width=w_core)

        # Secondary fracture branches
        for _b in range(2):
            idx = int(rng.integers(3, max(4, len(pts) - 3)))
            bp0 = pts[idx]
            bang = ang + float(rng.choice([-1.0, 1.0])) * float(rng.uniform(0.35, 0.95))
            blen = R * float(rng.uniform(0.18, 0.36))
            bp1 = (bp0[0] + math.cos(bang) * blen, bp0[1] + math.sin(bang) * blen)
            bpts = _jagged_crack(bp0, bp1, rng, depth=3, disp=size * 0.018)
            dr.line(bpts, fill=215, width=8)
            dc.line(bpts, fill=195, width=3)

    # Shattered jagged central crater pit
    pit_pts = [
        (cx + math.cos(a) * R * (0.14 + 0.05 * math.sin(7 * a + 0.5)), cy + math.sin(a) * R * (0.14 + 0.05 * math.sin(7 * a + 0.5)))
        for a in np.linspace(0.0, TAU, 36, endpoint=False)
    ]
    dr.polygon(pit_pts, fill=255)
    dc.polygon(
        [(cx + (px - cx) * 0.65, cy + (py - cy) * 0.65) for px, py in pit_pts],
        fill=245,
    )

    # Soft charred scorch cloud underneath the fissures
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    nx = (xx - cx) / (size * 0.5)
    ny = (yy - cy) / (size * 0.5)
    rr = np.sqrt(nx * nx + ny * ny)
    fbm = _fbm_2d(nx * 4.5 + 3.2, ny * 4.5 - 2.1, octaves=4, seed=743)
    scorch = np.clip(1.0 - (rr / (0.82 + 0.16 * fbm)) ** 1.4, 0.0, 1.0) * (0.55 + 0.45 * fbm)
    edge_fade = np.clip((0.97 - rr) / 0.10, 0.0, 1.0)

    rim_arr = np.asarray(crack_rim.filter(ImageFilter.GaussianBlur(radius=3.0)), dtype=np.float32) / 255.0
    core_sharp = np.asarray(crack_core.filter(ImageFilter.GaussianBlur(radius=1.0)), dtype=np.float32) / 255.0
    core_glow = np.asarray(crack_core.filter(ImageFilter.GaussianBlur(radius=7.5)), dtype=np.float32) / 255.0

    # Deep charred soot base + molten orange/gold/white glowing inner fissures
    molten = np.clip(core_sharp * 1.25 + core_glow * 0.62, 0.0, 1.35)
    char_mask = np.clip(scorch * 0.85 + rim_arr * 0.95, 0.0, 1.0)

    r_ch = np.clip(0.06 * char_mask + np.clip(molten * 1.65, 0.0, 1.0), 0.0, 1.0)
    g_ch = np.clip(0.05 * char_mask + np.clip((molten - 0.25) * 1.15, 0.0, 1.0) ** 1.2, 0.0, 1.0)
    b_ch = np.clip(0.05 * char_mask + np.clip((molten - 0.72) * 1.40, 0.0, 1.0) ** 1.4, 0.0, 1.0)
    alpha = np.clip(np.maximum(char_mask * 0.92, np.clip(molten * 1.3, 0.0, 1.0)), 0.0, 1.0) * edge_fade

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r_ch * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g_ch * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b_ch * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


# ---------------------------------------------------------------------------
# Contact sheet visual verification
# ---------------------------------------------------------------------------

def build_contact_sheet(
    items: list[tuple[str, Image.Image]],
    out_path: str,
    tile: int = 384,
) -> str:
    cols = 4
    rows = max(1, math.ceil(len(items) / cols))
    pad = 16
    label_h = 30
    w = cols * tile + (cols + 1) * pad
    h = rows * (tile + label_h) + (rows + 1) * pad

    sheet = Image.new("RGB", (w, h), (10, 12, 18))
    draw = ImageDraw.Draw(sheet)

    for idx, (label, img) in enumerate(items):
        r, c = divmod(idx, cols)
        x0 = pad + c * (tile + pad)
        y0 = pad + r * (tile + label_h + pad)

        bg = Image.new("RGBA", (tile, tile), (14, 16, 24, 255))
        bg_draw = ImageDraw.Draw(bg)
        sq = 24
        for by in range(0, tile, sq):
            for bx in range(0, tile, sq):
                if ((bx // sq) + (by // sq)) % 2 == 0:
                    bg_draw.rectangle((bx, by, bx + sq, by + sq), fill=(20, 23, 34, 255))

        iw, ih = img.size
        scale = min(tile / iw, tile / ih)
        nw, nh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
        resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
        ox, oy = (tile - nw) // 2, (tile - nh) // 2
        bg.alpha_composite(resized, (ox, oy))
        sheet.paste(bg.convert("RGB"), (x0, y0))
        draw.rectangle((x0, y0, x0 + tile - 1, y0 + tile - 1), outline=(55, 65, 90), width=1)
        draw.text((x0 + 6, y0 + tile + 7), f"{label} ({iw}x{ih})", fill=(220, 232, 250))

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    sheet.save(out_path)
    return out_path


# ---------------------------------------------------------------------------
# Full Bake & Registration
# ---------------------------------------------------------------------------

def bake_combat_sim_pack(
    out_dir: str = os.path.join("build", "textures"),
    specs_dir: str = os.path.join("assets", "textures"),
    registry_path: str = os.path.join("assets", "effects", "_textures.json"),
    sheet_path: str | None = os.path.join("build", "textures", "combat_sim_textures_sheet.png"),
    grid_res: int = 128,
    use_gpu: bool = True,
    register: bool = True,
) -> dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    gpu_backends: dict[str, str] = {}
    textures_meta: dict[str, dict[str, Any]] = {}
    outputs_to_save: list[tuple[str, Image.Image, int, str, dict[str, Any]]] = []

    with tempfile.TemporaryDirectory(prefix="parallax_combat_sim_") as tmp:
        # 1A. REAL GPU Volumetric Fire (sim_fx.bake_smoke_fire(..., mode="fire", use_gpu=True))
        fire_res = SF.bake_smoke_fire(
            mode="fire",
            name="sim_volcano_fire_fb",
            out_dir=tmp,
            frames=16,
            cell=256,
            seed=71,
            grid_res=grid_res,
            use_gpu=use_gpu,
        )
        gpu_backends["sim_volcano_fire_fb"] = fire_res["metrics"]["backend"]
        f_raw_main = Image.open(fire_res["outputs"]["color_sheet"]).convert("RGBA")
        f_raw_lits = {s: Image.open(fire_res["outputs"]["lit_variants"][s]).convert("RGBA") for s in LIT_SIDES}
        f_raw_nrm = Image.open(fire_res["outputs"]["normal_sheet"]).convert("RGBA")
        f_raw_main, f_raw_lits, f_raw_nrm = _tight_frame_gpu_pack(f_raw_main, f_raw_lits, f_raw_nrm)

        fire_main = _enhance_sim_contrast(f_raw_main, "fire")
        fire_nrm = _resize_sheet(f_raw_nrm, 512)
        fire_nrm.save(os.path.join(out_dir, "sim_volcano_fire_fb_normal.png"))
        outputs_to_save.append(
            (
                "sim_volcano_fire_fb",
                fire_main,
                4,
                FALLBACK_FIRE,
                {
                    "frames": 16,
                    "mode": "OneShot",
                    "backend": fire_res["metrics"]["backend"],
                    "lit": {s: f"sim_volcano_fire_fb_lit_{s}" for s in LIT_SIDES},
                },
            )
        )
        for side in LIT_SIDES:
            lit_img = _resize_sheet(_enhance_sim_contrast(f_raw_lits[side], "fire"), 512)
            outputs_to_save.append(
                (
                    f"sim_volcano_fire_fb_lit_{side}",
                    lit_img,
                    4,
                    FALLBACK_FIRE,
                    {"frames": 16, "mode": "OneShot", "of": "sim_volcano_fire_fb", "light": side, "backend": fire_res["metrics"]["backend"]},
                )
            )

        # 1B. REAL GPU Volumetric Smoke (sim_fx.bake_smoke_fire(..., mode="smoke", use_gpu=True))
        smoke_res = SF.bake_smoke_fire(
            mode="smoke",
            name="sim_pyroclastic_smoke_fb",
            out_dir=tmp,
            frames=16,
            cell=256,
            seed=93,
            grid_res=grid_res,
            use_gpu=use_gpu,
        )
        gpu_backends["sim_pyroclastic_smoke_fb"] = smoke_res["metrics"]["backend"]
        s_raw_main = Image.open(smoke_res["outputs"]["color_sheet"]).convert("RGBA")
        s_raw_lits = {s: Image.open(smoke_res["outputs"]["lit_variants"][s]).convert("RGBA") for s in LIT_SIDES}
        s_raw_nrm = Image.open(smoke_res["outputs"]["normal_sheet"]).convert("RGBA")
        s_raw_main, s_raw_lits, s_raw_nrm = _tight_frame_gpu_pack(s_raw_main, s_raw_lits, s_raw_nrm)

        smoke_main = _enhance_sim_contrast(s_raw_main, "smoke")
        smoke_nrm = _resize_sheet(s_raw_nrm, 512)
        smoke_nrm.save(os.path.join(out_dir, "sim_pyroclastic_smoke_fb_normal.png"))
        outputs_to_save.append(
            (
                "sim_pyroclastic_smoke_fb",
                smoke_main,
                4,
                FALLBACK_SMOKE,
                {
                    "frames": 16,
                    "mode": "OneShot",
                    "backend": smoke_res["metrics"]["backend"],
                    "lit": {s: f"sim_pyroclastic_smoke_fb_lit_{s}" for s in LIT_SIDES},
                },
            )
        )
        for side in LIT_SIDES:
            lit_img = _resize_sheet(_enhance_sim_contrast(s_raw_lits[side], "smoke"), 512)
            outputs_to_save.append(
                (
                    f"sim_pyroclastic_smoke_fb_lit_{side}",
                    lit_img,
                    4,
                    FALLBACK_SMOKE,
                    {"frames": 16, "mode": "OneShot", "of": "sim_pyroclastic_smoke_fb", "light": side, "backend": smoke_res["metrics"]["backend"]},
                )
            )

        # 2A. 3D Breakaway Water Spray (sim_fx.bake_water_spray)
        spray_res = SF.bake_water_spray("sim_water_spray_fb", tmp, frames=16, cell=256, seed=31)
        spray_main = _enhance_sim_contrast(Image.open(spray_res["outputs"]["spray_sheet"]), "water")
        outputs_to_save.append(
            (
                "sim_water_spray_fb",
                spray_main,
                4,
                FALLBACK_SMOKE,
                {"frames": 16, "mode": "OneShot", "renderer": spray_res["metrics"]["renderer"]},
            )
        )

        # 2B. 3D Radial Liquid Crown Splash (sim_fx.bake_liquid_splash_3d)
        crown_res = SF.bake_liquid_splash_3d("sim_water_crown_fb", tmp, frames=16, cell=256, seed=47)
        crown_main = _enhance_sim_contrast(Image.open(crown_res["outputs"]["flipbook"]), "water")
        outputs_to_save.append(
            (
                "sim_water_crown_fb",
                crown_main,
                4,
                FALLBACK_SMOKE,
                {"frames": 16, "mode": "OneShot", "renderer": crown_res["metrics"]["renderer"]},
            )
        )

    # 2C & 3. Stylized Ocean Wave Ribbon + Blade-Arts + Ground Scorch Fissure
    wave_ribbon = gen_water_wave_ribbon(1024, 512)
    slash_streak = gen_blade_slash_streak(1024, 512)
    blade_burst = gen_blade_impact_burst_fb(256)
    scorch_fissure = gen_ground_scorch_fissure(1024)

    outputs_to_save.extend(
        [
            ("water_wave_ribbon", wave_ribbon, 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "TileU"}),
            ("blade_slash_streak", slash_streak, 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "TileU"}),
            ("blade_impact_burst_fb", blade_burst, 4, FALLBACK_SPARKLES, {"frames": 16, "mode": "OneShot"}),
            ("ground_scorch_fissure", scorch_fissure, 1, FALLBACK_SMOKE, {"frames": 1, "mode": "Static"}),
        ]
    )

    for key, img, grid, fallback, extra in outputs_to_save:
        png_path = os.path.join(out_dir, f"{key}.png").replace("\\", "/")
        img.save(png_path)
        w, h = img.size
        textures_meta[key] = {
            "file": png_path,
            "width": w,
            "height": h,
            "grid": grid,
            "frames": extra["frames"],
            "mode": extra["mode"],
            "fallback": fallback,
            **{k: v for k, v in extra.items() if k in ("lit", "of", "light", "backend", "renderer")},
        }

    if register:
        os.makedirs(specs_dir, exist_ok=True)
        for key, info in textures_meta.items():
            recipe_doc: dict[str, Any] = {
                "engine": "fx",
                "recipe": "combat_sim_textures",
                "generator": "kit/vfx/combat_sim_textures.py",
                "frames": info["frames"],
                "grid": info["grid"],
                "size": [info["width"], info["height"]],
                "mode": info["mode"],
            }
            for opt_k in ("lit", "of", "light", "backend", "renderer"):
                if opt_k in info:
                    recipe_doc[opt_k] = info[opt_k]
            spec_path = os.path.join(specs_dir, f"{key}.json")
            with open(spec_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(recipe_doc, fh, indent=1)
                fh.write("\n")

        reg_doc: dict[str, Any] = {}
        if os.path.isfile(registry_path):
            with open(registry_path, encoding="utf-8") as fh:
                reg_doc = json.load(fh)
        for key, info in textures_meta.items():
            prev_id = ""
            if isinstance(reg_doc.get(key), dict) and isinstance(reg_doc[key].get("id"), str):
                prev_id = reg_doc[key]["id"]
            reg_doc[key] = {
                "id": prev_id,
                "fallback": info["fallback"],
                "grid": info["grid"],
                "file": info["file"],
            }
        os.makedirs(os.path.dirname(registry_path) or ".", exist_ok=True)
        with open(registry_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(reg_doc, fh, indent=1)
            fh.write("\n")

    contact_out = None
    if sheet_path:
        contact_items = [
            ("sim_volcano_fire_fb (GPU 4x4)", fire_main),
            ("sim_pyroclastic_smoke_fb (GPU 4x4)", smoke_main),
            ("sim_water_spray_fb (3D 4x4)", spray_main),
            ("sim_water_crown_fb (3D 4x4)", crown_main),
            ("water_wave_ribbon (TileU)", wave_ribbon),
            ("blade_slash_streak (TileU)", slash_streak),
            ("blade_impact_burst_fb (4x4)", blade_burst),
            ("ground_scorch_fissure (Static)", scorch_fissure),
        ]
        contact_out = build_contact_sheet(contact_items, sheet_path)

    return {
        "schema": 1,
        "status": "pass",
        "summary": f"baked {len(textures_meta)} combat/sim textures ({'registered' if register else 'raw only'})",
        "gpu_backends": gpu_backends,
        "count": len(textures_meta),
        "contact_sheet": contact_out.replace("\\", "/") if contact_out else None,
        "textures": textures_meta,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="combat_sim_textures.py")
    parser.add_argument("--out", default=os.path.join("build", "textures"))
    parser.add_argument("--specs", default=os.path.join("assets", "textures"))
    parser.add_argument("--registry", default=os.path.join("assets", "effects", "_textures.json"))
    parser.add_argument("--sheet", default=os.path.join("build", "textures", "combat_sim_textures_sheet.png"))
    parser.add_argument("--grid-res", type=int, default=128)
    parser.add_argument("--no-gpu", action="store_true")
    parser.add_argument("--no-register", action="store_true")
    ns = parser.parse_args(argv)

    res = bake_combat_sim_pack(
        out_dir=ns.out,
        specs_dir=ns.specs,
        registry_path=ns.registry,
        sheet_path=ns.sheet,
        grid_res=ns.grid_res,
        use_gpu=not ns.no_gpu,
        register=not ns.no_register,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
