"""style_textures.py — Four Art-Style VFX Texture & Simulation Suites generator.

Forges 4 distinct art-style texture/flipbook suites (36 registered textures total)
combining REAL RTX 5070 CUDA GPU fluid sims (sim_fx.py --gpu), REAL hand-drawn
sakuga vector grammars (ink.py / inkgrammar.py), REAL two-phase flow-map advection
(flowbake.py), and bespoke Sumi-e / Cyber-Holo / Stained-Glass / Healing / Neutral
Fissure procedural generators.

Suites:
  1. Realistic PBR Suite (RTX 5070 CUDA, zero neon glow):
     - real_diesel_smoke_fb (1024x1024, 4x4 OneShot) + 5-way lit (512x512) + normal
     - real_fuel_blast_fb   (1024x1024, 4x4 OneShot) + 5-way lit (512x512) + normal
     - real_dust_plume_fb   (512x512,   4x4 OneShot) + 5-way lit (512x512) + normal
     - real_muzzle_flash_side (512x512, Static), real_muzzle_flash_front (512x512, Static)
     - real_scorch_decal (512x512, Static), real_spark_streak (512x128, Static)
  2. Hand-Drawn Anime Sakuga Suite (REAL kit/vfx/ink.py + inkgrammar.py):
     - sakuga_smoke_fb (1024x1024, 4x4 OneShot)
     - sakuga_kanada_bolt_fb (1024x1024, 4x4 Loop)
     - sakuga_slash_arc_fb (1024x1024, 4x4 OneShot)
     - sakuga_flame_lick_fb (1024x1024, 4x4 Loop)
  3. Seamless Flow-Map Suite (REAL kit/vfx/flowbake.py two-phase advection):
     - flow_water_caustic_fb (1024x1024, 4x4 Loop)
     - flow_wind_pressure_fb (1024x1024, 4x4 Loop)
     - flow_ink_mist_fb      (1024x1024, 4x4 Loop)
  4. Sumi-e / Cyber-Holo / Stained-Glass / Healing / Neutral Fissure Suite:
     - sumi_dry_brush_stroke (1024x512, TileU)
     - sumi_ink_splatter_fb  (1024x1024, 4x4 OneShot)
     - cyber_scanline_grid   (1024x1024, TileU)
     - cyber_glitch_burst_fb (1024x1024, 4x4 OneShot)
     - stained_glass_prism   (1024x1024, Static)
     - heal_petal_leaf       (512x512, Static)
     - ground_fissure_mono   (1024x1024, Static — pure neutral white-on-alpha)

Usage:
  python kit/vfx/style_textures.py [--out build/textures] [--specs assets/textures]
      [--registry assets/effects/_textures.json] [--sheet build/textures/style_textures_sheet.png]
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
import flowbake as FB  # noqa: E402
import ink as INK  # noqa: E402
import sim_fx as SF  # noqa: E402

TAU = math.pi * 2.0
LIT_SIDES: tuple[str, ...] = ("top", "left", "right", "back", "front")

FALLBACK_SPARKLES = "rbxasset://textures/particles/sparkles_main.dds"
FALLBACK_FIRE = "rbxasset://textures/particles/fire_main.dds"
FALLBACK_SMOKE = "rbxasset://textures/particles/smoke_main.dds"


# ---------------------------------------------------------------------------
# Shared noise, border-safety, framing & atomic JSON helpers
# ---------------------------------------------------------------------------

def _value_noise_2d(
    x: np.ndarray,
    y: np.ndarray,
    seed: int = 1,
    period_x: int | None = None,
    period_y: int | None = None,
) -> np.ndarray:
    ix = np.floor(x).astype(np.int64)
    iy = np.floor(y).astype(np.int64)
    fx = (x - ix).astype(np.float32)
    fy = (y - iy).astype(np.float32)
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)

    ix0 = ix % period_x if period_x else ix
    ix1 = (ix + 1) % period_x if period_x else (ix + 1)
    iy0 = iy % period_y if period_y else iy
    iy1 = (iy + 1) % period_y if period_y else (iy + 1)

    def h2(px: np.ndarray, py: np.ndarray) -> np.ndarray:
        n = (px * np.int64(374761393) + py * np.int64(668265263) + np.int64(seed) * np.int64(1442695041)) & np.int64(0x7FFFFFFF)
        n = ((n ^ (n >> np.int64(13))) * np.int64(1274126177)) & np.int64(0x7FFFFFFF)
        n = (n ^ (n >> np.int64(16))) & np.int64(0x7FFFFFFF)
        return (n / np.float64(2147483647.0)).astype(np.float32)

    a = h2(ix0, iy0)
    b = h2(ix1, iy0)
    c = h2(ix0, iy1)
    d = h2(ix1, iy1)
    return a * (1.0 - ux) * (1.0 - uy) + b * ux * (1.0 - uy) + c * (1.0 - ux) * uy + d * ux * uy


def _fbm_2d(
    x: np.ndarray,
    y: np.ndarray,
    octaves: int = 4,
    seed: int = 1,
    period_x: int | None = None,
    period_y: int | None = None,
) -> np.ndarray:
    val = np.zeros_like(x, dtype=np.float32)
    amp = 0.5
    freq = 1
    norm = 0.0
    for o in range(octaves):
        px = period_x * freq if period_x else None
        py = period_y * freq if period_y else None
        val += amp * _value_noise_2d(x * freq, y * freq, seed=seed + o * 107, period_x=px, period_y=py)
        norm += amp
        amp *= 0.52
        freq *= 2
    return val / max(norm, 1e-6)


def _cell_border_mask(cell: int, margin_frac: float = 0.07) -> np.ndarray:
    m = max(2, int(round(cell * margin_frac)))
    lin = np.ones(cell, dtype=np.float32)
    ramp = np.linspace(0.0, 1.0, m, dtype=np.float32) ** 1.4
    lin[:m] = ramp
    lin[-m:] = ramp[::-1]
    lin[0] = 0.0
    lin[-1] = 0.0
    return lin[:, None] * lin[None, :]


def _cell_radial_mask(cell: int, inner: float = 0.68, outer: float = 0.94) -> np.ndarray:
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    half = (cell - 1) * 0.5
    rr = np.sqrt(((xx - half) / half) ** 2 + ((yy - half) / half) ** 2)
    m = np.clip((outer - rr) / max(outer - inner, 1e-4), 0.0, 1.0) ** 1.4
    m[[0, -1], :] = 0.0
    m[:, [0, -1]] = 0.0
    return m


def _enforce_zero_cell_borders(sheet: Image.Image, grid: int = 4, margin_frac: float = 0.06) -> Image.Image:
    arr = np.asarray(sheet.convert("RGBA"), dtype=np.float32)
    cell = arr.shape[0] // grid
    mask = _cell_border_mask(cell, margin_frac)
    for r in range(grid):
        for c in range(grid):
            arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell, 3] *= mask
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGBA")


def _resize_sheet(sheet: Image.Image, target_size: int, grid: int = 4) -> Image.Image:
    if sheet.width == target_size and sheet.height == target_size:
        return _enforce_zero_cell_borders(sheet, grid=grid)
    src_cell = sheet.width // grid
    dst_cell = target_size // grid
    out = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
    for r in range(grid):
        for c in range(grid):
            tile = sheet.crop((c * src_cell, r * src_cell, (c + 1) * src_cell, (r + 1) * src_cell))
            out.paste(tile.resize((dst_cell, dst_cell), Image.Resampling.LANCZOS), (c * dst_cell, r * dst_cell))
    return _enforce_zero_cell_borders(out, grid=grid)


def _tight_frame_gpu_pack(
    main_sheet: Image.Image,
    lit_sheets: dict[str, Image.Image],
    nrm_sheet: Image.Image,
    grid: int = 4,
    margin: float = 0.12,
) -> tuple[Image.Image, dict[str, Image.Image], Image.Image]:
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
    if span >= cell * 0.74:
        return main_sheet, lit_sheets, nrm_sheet
    half = max(16.0, span * 0.5 / max(1.0 - 2.0 * margin, 0.35))
    bx0 = int(max(0, math.floor(cx - half)))
    by0 = int(max(0, math.floor(cy - half)))
    bx1 = int(min(cell, math.ceil(cx + half)))
    by1 = int(min(cell, math.ceil(cy + half)))

    def _crop(sheet: Image.Image) -> Image.Image:
        out = Image.new("RGBA", sheet.size, (0, 0, 0, 0))
        sc = sheet.width // grid
        for r in range(grid):
            for c in range(grid):
                tile = sheet.crop((c * sc + bx0, r * sc + by0, c * sc + bx1, r * sc + by1))
                out.paste(tile.resize((sc, sc), Image.Resampling.LANCZOS), (c * sc, r * sc))
        return out

    return _crop(main_sheet), {s: _crop(im) for s, im in lit_sheets.items()}, _crop(nrm_sheet)


def _atomic_write_json(path: str, doc: Any, indent: int = 1) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=indent)
        fh.write("\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Suite 1: Realistic PBR Grading & Photorealistic Ordnance Textures
# ---------------------------------------------------------------------------

def _grade_realistic_pbr(sheet: Image.Image, style: str, grid: int = 4) -> Image.Image:
    """Grade GPU volumetric sheets for photorealistic daylight PBR (zero neon / zero pastel)."""
    arr = np.asarray(sheet.convert("RGBA"), dtype=np.float32) / 255.0
    cell = arr.shape[0] // grid
    mask = _cell_border_mask(cell, 0.07)
    for r in range(grid):
        for c in range(grid):
            idx = r * grid + c
            sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
            rgb = sub[..., :3]
            a = sub[..., 3]
            if style == "diesel_smoke":
                # Dark photographic soot charcoal (albedo 0.14..0.34, rich shadow depth)
                lum = rgb.mean(axis=-1, keepdims=True)
                soot = np.clip(0.05 + lum * 0.34, 0.03, 0.38)
                tint = np.array([1.00, 0.97, 0.94], dtype=np.float32)
                rgb = np.clip(soot * tint, 0.0, 1.0)
                a = np.clip(a * 1.45, 0.0, 1.0)
            elif style == "fuel_blast":
                # Realistic thermite/diesel fuel combustion: charred dark smoke wrapper + natural amber/white core
                lum = rgb.mean(axis=-1)
                hot = np.clip((lum - 0.32) / 0.58, 0.0, 1.0)
                smoke_part = np.stack([lum * 0.28, lum * 0.24, lum * 0.22], axis=-1)
                fire_part = np.stack(
                    [
                        np.clip(hot * 1.45, 0.0, 1.0),
                        np.clip((hot ** 1.45) * 0.92, 0.0, 1.0),
                        np.clip((hot ** 2.6) * 0.72, 0.0, 1.0),
                    ],
                    axis=-1,
                )
                blend = np.clip(hot * 1.6, 0.0, 1.0)[..., None]
                rgb = np.clip(smoke_part * (1.0 - blend) + fire_part * blend, 0.0, 1.0)
                a = np.clip(a * 1.38, 0.0, 1.0)
            elif style == "dust_plume":
                # Dry warm-grey/tan concrete & gravel dust (photographic daylight matte dust)
                lum = rgb.mean(axis=-1, keepdims=True)
                dust_tone = np.array([0.78, 0.73, 0.65], dtype=np.float32)
                rgb = np.clip((0.18 + lum * 0.78) * dust_tone, 0.0, 1.0)
                a = np.clip(a * 1.30, 0.0, 1.0)
            tail = 1.0 if idx < 13 else (0.58 if idx == 13 else (0.24 if idx == 14 else 0.0))
            sub[..., :3] = rgb
            sub[..., 3] = a * mask * tail
    return Image.fromarray(np.clip(arr * 255.0, 0, 255).astype(np.uint8), mode="RGBA")


def gen_real_muzzle_flash_side(size: int = 512) -> Image.Image:
    """512x512 (Static): photorealistic directional rifle muzzle flash side profile (+X cone + side vents)."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32) / (size - 1)
    # Barrel muzzle at x=0.14, y=0.50 firing toward +X
    dx = xx - 0.14
    dy = yy - 0.50
    turb = _fbm_2d(xx * 14.0 + 2.1, yy * 14.0 - 1.7, octaves=4, seed=2101)
    fine = _fbm_2d(xx * 32.0, yy * 32.0, octaves=3, seed=2113)

    # Main forward supersonic gas lance cone
    fwd = np.clip(dx / 0.78, 0.0, 1.0)
    in_fwd = (dx >= -0.02).astype(np.float32)
    cone_w = 0.025 + 0.16 * (fwd ** 0.55) * np.clip(1.15 - fwd * 0.95, 0.08, 1.0)
    main_jet = np.exp(-((dy / cone_w) ** 2)) * np.clip(1.0 - fwd, 0.0, 1.0) ** 0.75 * in_fwd
    # Spiky gas streaks along forward jet
    spiky = main_jet * (0.55 + 0.75 * turb) * (0.72 + 0.45 * fine)

    # Compensator side baffle plumes shooting up/down at x ~ 0.18..0.28
    vent_dx = dx - 0.08
    vent = np.exp(-((vent_dx / 0.048) ** 2)) * np.exp(-((np.abs(dy) / 0.24) ** 1.6)) * (0.5 + 0.7 * turb)

    # White-hot chamber flash bulb right at barrel exit
    bulb = np.exp(-(((dx - 0.05) / 0.09) ** 2 + (dy / 0.065) ** 2))

    # Realistic combustion spectrum: white-hot core -> pale yellow -> fiery orange-amber outer gas
    inten = np.clip(spiky * 1.35 + vent * 0.95 + bulb * 1.55, 0.0, 1.6)
    r = np.clip(inten * 1.45, 0.0, 1.0)
    g = np.clip((inten - 0.14) * 1.18, 0.0, 1.0) ** 1.15
    b = np.clip((inten - 0.58) * 1.35, 0.0, 1.0) ** 1.35
    bmask = _cell_border_mask(size, 0.05)
    alpha = np.clip(1.0 - np.exp(-inten * 3.2), 0.0, 1.0) * bmask

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_real_muzzle_flash_front(size: int = 512) -> Image.Image:
    """512x512 (Static): photorealistic 6-prong star muzzle flash seen head-on."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    half = (size - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    rr = np.sqrt(nx * nx + ny * ny) + 1e-6
    ang = np.arctan2(ny, nx)
    turb = _fbm_2d(nx * 6.5 + 3.0, ny * 6.5 - 2.0, octaves=4, seed=2141)

    # 6 sharp asymmetric compensator prongs + 6 minor secondary tongues
    prongs = np.maximum(0.0, np.cos(3.0 * (ang + 0.18))) ** 6.0
    minor = np.maximum(0.0, np.cos(6.0 * (ang - 0.25))) ** 10.0
    reach = 0.28 + 0.58 * prongs + 0.24 * minor
    star = np.clip(1.0 - rr / reach, 0.0, 1.0) ** 1.35 * (0.60 + 0.65 * turb)
    core = np.exp(-((rr / 0.20) ** 2))

    inten = np.clip(star * 1.35 + core * 1.45, 0.0, 1.6)
    r = np.clip(inten * 1.48, 0.0, 1.0)
    g = np.clip((inten - 0.12) * 1.20, 0.0, 1.0) ** 1.15
    b = np.clip((inten - 0.56) * 1.40, 0.0, 1.0) ** 1.35
    alpha = np.clip(1.0 - np.exp(-inten * 3.4), 0.0, 1.0) * _cell_radial_mask(size, 0.72, 0.96)

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_real_scorch_decal(size: int = 512) -> Image.Image:
    """512x512 (Static): matte charred bullet/blast impact scorch decal (zero glow)."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    half = (size - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    rr = np.sqrt(nx * nx + ny * ny) + 1e-6
    ang = np.arctan2(ny, nx)

    fbm = _fbm_2d(nx * 5.0 + 1.4, ny * 5.0 - 2.3, octaves=4, seed=2203)
    rays = _fbm_2d(np.cos(ang) * 3.5 + rr * 2.0, np.sin(ang) * 3.5 + rr * 2.0, octaves=3, seed=2221)
    # Dark soot blast radial streaks + matte pit center
    soot_r = 0.62 + 0.28 * rays + 0.14 * (fbm - 0.5)
    soot = np.clip(1.0 - rr / soot_r, 0.0, 1.0) ** 1.2 * (0.55 + 0.55 * fbm)
    pit = np.exp(-((rr / 0.17) ** 2))

    # Matte charcoal/ash palette (RGB 0.04..0.16, zero emissive)
    val = np.clip(0.14 - 0.10 * pit + 0.04 * fbm, 0.03, 0.20)
    alpha = np.clip(soot * 1.15 + pit * 0.95, 0.0, 1.0) * _cell_radial_mask(size, 0.72, 0.96)

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(val * 1.02 * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(val * 0.98 * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(val * 0.94 * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_real_spark_streak(width: int = 512, height: int = 128) -> Image.Image:
    """512x128 (Static): crisp tapered white-hot metallic spark streak."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    u = xx / (width - 1)   # 0 tail -> 1 leading hot tip
    v = (yy / (height - 1) - 0.5) * 2.0  # -1..1

    # Tapered needle profile peaking near u=0.84
    long_env = np.clip(u / 0.84, 0.0, 1.0) ** 1.4 * np.clip((1.0 - u) / 0.16, 0.0, 1.0) ** 0.65
    thick = 0.05 + 0.34 * (long_env ** 0.75)
    core = np.exp(-((v / (thick * 0.45)) ** 2)) * long_env
    halo = np.exp(-((v / thick) ** 2)) * (long_env ** 0.7)

    inten = np.clip(core * 1.4 + halo * 0.55, 0.0, 1.5)
    r = np.clip(inten * 1.35, 0.0, 1.0)
    g = np.clip(inten * 1.15 - 0.08, 0.0, 1.0)
    b = np.clip((inten - 0.35) * 1.35, 0.0, 1.0)
    alpha = np.clip(core * 1.2 + halo * 0.72, 0.0, 1.0)
    alpha[[0, -1], :] = 0.0
    alpha[:, [0, -1]] = 0.0

    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


# ---------------------------------------------------------------------------
# Suite 3: Seamless Two-Phase Flow-Map Flipbooks (REAL kit/vfx/flowbake.py)
# ---------------------------------------------------------------------------

def _bake_two_phase_flow(
    seed_rgba: np.ndarray,
    flow_kind: str,
    strength: float,
    frames: int = 16,
    cell: int = 256,
    seed: int = 7,
    radial_fade: bool = True,
) -> Image.Image:
    """Advect a seed RGBA image with REAL flowbake.flow_field + flowbake.sample two-phase loop."""
    src = np.asarray(Image.fromarray(seed_rgba, mode="RGBA").resize((cell, cell), Image.Resampling.LANCZOS), dtype=np.float64) / 255.0
    vx, vy = FB.flow_field(flow_kind, cell, seed=seed)
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float64)
    wrap = flow_kind in ("swirl", "wind")
    grid = 4
    rmask = _cell_radial_mask(cell, 0.68, 0.94) if radial_fade else _cell_border_mask(cell, 0.06)

    sheet = np.zeros((cell * grid, cell * grid, 4), dtype=np.float64)
    for i in range(frames):
        ph = i / frames
        pa, pb = ph % 1.0, (ph + 0.5) % 1.0
        wa = 1.0 - abs(2.0 * pa - 1.0)
        a = FB.sample(src, xx - vx * strength * pa, yy - vy * strength * pa, wrap)
        b = FB.sample(src, xx - vx * strength * pb, yy - vy * strength * pb, wrap)
        fr = a * wa + b * (1.0 - wa)
        fr[..., 3] *= rmask
        r, c = divmod(i, grid)
        sheet[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell] = fr
    return Image.fromarray(np.clip(sheet * 255.0, 0, 255).astype(np.uint8), mode="RGBA")


def gen_flow_water_caustic_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 Loop): seamless flowbake vortex/swirl water-caustic light-web ripple."""
    S = cell
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) / S
    rng = np.random.default_rng(3101)
    n_pts = 28
    sx = rng.uniform(0.0, 1.0, size=n_pts).astype(np.float32)
    sy = rng.uniform(0.0, 1.0, size=n_pts).astype(np.float32)
    d1 = np.full((S, S), 1e9, dtype=np.float32)
    d2 = np.full((S, S), 1e9, dtype=np.float32)
    for i in range(n_pts):
        dx = np.minimum(np.abs(xx - sx[i]), 1.0 - np.abs(xx - sx[i]))
        dy = np.minimum(np.abs(yy - sy[i]), 1.0 - np.abs(yy - sy[i]))
        dist = np.sqrt(dx * dx + dy * dy)
        closer = dist < d1
        second = (~closer) & (dist < d2)
        d2 = np.where(closer, d1, np.where(second, dist, d2))
        d1 = np.where(closer, dist, d1)
    web = np.exp(-(((d2 - d1) / 0.022) ** 2))
    glow = np.exp(-(((d2 - d1) / 0.065) ** 2))
    lum = np.clip(web * 1.15 + glow * 0.45, 0.0, 1.0)
    seed_img = np.zeros((S, S, 4), dtype=np.uint8)
    seed_img[..., 0] = np.clip(lum * 0.85 * 255.0, 0, 255).astype(np.uint8)
    seed_img[..., 1] = np.clip(lum * 0.98 * 255.0, 0, 255).astype(np.uint8)
    seed_img[..., 2] = np.clip(lum * 1.00 * 255.0, 0, 255).astype(np.uint8)
    seed_img[..., 3] = np.clip((web * 1.05 + glow * 0.55) * 255.0, 0, 255).astype(np.uint8)
    return _bake_two_phase_flow(seed_img, "vortex", strength=26.0, frames=16, cell=cell, seed=13)


def gen_flow_wind_pressure_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 Loop): seamless flowbake burst outward anime wind-pressure shockwaves."""
    S = cell
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    half = (S - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    rr = np.sqrt(nx * nx + ny * ny) + 1e-6
    ang = np.arctan2(ny, nx)
    n = _fbm_2d(nx * 5.0 + 2.0, ny * 5.0 - 1.5, octaves=3, seed=3209)
    # Concentric pressure ripples + radial speed streaks
    rings = np.clip(np.sin(rr * 18.0 + n * 2.5), 0.0, 1.0) ** 3.2
    spokes = (np.abs(np.cos(ang * 8.0 + n * 1.8)) ** 5.0) * np.clip(rr * 1.4, 0.0, 1.0)
    lum = np.clip(rings * 0.95 + spokes * 0.72, 0.0, 1.0)
    alpha = np.clip((rings * 0.95 + spokes * 0.75) * np.clip(rr / 0.16, 0.0, 1.0), 0.0, 1.0)
    seed_img = np.zeros((S, S, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    seed_img[..., 0] = l_u8
    seed_img[..., 1] = l_u8
    seed_img[..., 2] = l_u8
    seed_img[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return _bake_two_phase_flow(seed_img, "burst", strength=30.0, frames=16, cell=cell, seed=19)


def gen_flow_ink_mist_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 Loop): seamless flowbake swirl dark undulating sumi-e ink mist cloud."""
    S = cell
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) / S
    f1 = _fbm_2d(xx * 4.0, yy * 4.0, octaves=4, seed=3301, period_x=4, period_y=4)
    f2 = _fbm_2d(xx * 8.0, yy * 8.0, octaves=3, seed=3319, period_x=8, period_y=8)
    # Dark ink clouds with stark pale silver-ink edge contour lines
    ink = np.clip((f1 - 0.34) / 0.32, 0.0, 1.0)
    edge = np.exp(-(((f1 - 0.42) / 0.055) ** 2)) * (0.55 + 0.55 * f2)
    lum = np.clip(0.05 * ink + 0.88 * edge * (1.0 - 0.55 * ink), 0.0, 1.0)
    alpha = np.clip(ink * 0.92 + edge * 0.85, 0.0, 1.0)
    seed_img = np.zeros((S, S, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    seed_img[..., 0] = l_u8
    seed_img[..., 1] = l_u8
    seed_img[..., 2] = np.clip(lum * 1.04 * 255.0, 0, 255).astype(np.uint8)
    seed_img[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return _bake_two_phase_flow(seed_img, "swirl", strength=32.0, frames=16, cell=cell, seed=29)


# ---------------------------------------------------------------------------
# Suite 4: Sumi-e / Cyber-Holo / Stained-Glass / Healing / Neutral Fissure
# ---------------------------------------------------------------------------

def gen_sumi_dry_brush_stroke(width: int = 1024, height: int = 512) -> Image.Image:
    """1024x512 (TileU): bold Japanese calligraphy dry-brush ink stroke with raw split bristle streaks."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    u = xx / width
    v = yy / height

    # High-frequency horizontal dry-brush bristle splits (periodic in U)
    bristle_hi = _fbm_2d(u * 4.0, v * 42.0, octaves=4, seed=4101, period_x=4)
    bristle_mid = _fbm_2d(u * 2.0, v * 14.0, octaves=3, seed=4127, period_x=2)
    center_v = 0.50 + 0.05 * np.sin(u * 2.0 * TAU) + (bristle_mid - 0.5) * 0.06
    dv = np.abs(v - center_v)

    # Thick calligraphy ink core breaking into raw dry-brush hair streaks at upper & lower edges
    core = np.clip((0.18 - dv) / 0.06, 0.0, 1.0)
    dry_edge = np.clip((0.36 - dv) / 0.22, 0.0, 1.0) * np.clip((bristle_hi - 0.36 - dv * 0.45) / 0.22, 0.0, 1.0)
    ink = np.clip(np.maximum(core * (0.72 + 0.40 * bristle_hi), dry_edge * 1.15), 0.0, 1.0)

    # Subtle crisp pale-ivory sumi-e contour highlight along outer edge so black ink reads on night & day!
    rim = np.exp(-(((ink - 0.45) / 0.14) ** 2)) * (dv > 0.12)
    vert_env = np.clip(v / 0.06, 0.0, 1.0) * np.clip((1.0 - v) / 0.06, 0.0, 1.0)

    lum = np.clip(0.03 * ink + 0.85 * rim * (1.0 - 0.7 * ink), 0.0, 1.0)
    alpha = np.clip(np.maximum(ink * 0.98, rim * 0.75) * vert_env, 0.0, 1.0)

    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_sumi_ink_splatter_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 OneShot): dramatic sumi-e ink-drop splatter & flying brush flecks."""
    cells: list[np.ndarray] = []
    bmask = _cell_border_mask(cell, 0.08)
    cx = cy = cell * 0.5
    rng = np.random.default_rng(4201)

    splats = []
    for i in range(28):
        ang = (i / 28.0) * TAU + float(rng.uniform(-0.18, 0.18))
        spd = cell * float(rng.uniform(0.16, 0.42))
        rad = cell * float(rng.uniform(0.014, 0.048))
        stretch = float(rng.uniform(1.4, 3.2))
        splats.append((ang, spd, rad, stretch))

    for f in range(16):
        k = f / 15.0
        if f == 15:
            cells.append(np.zeros((cell, cell, 4), dtype=np.uint8))
            continue

        ink_l = Image.new("L", (cell, cell), 0)
        rim_l = Image.new("L", (cell, cell), 0)
        di = ImageDraw.Draw(ink_l)
        dr = ImageDraw.Draw(rim_l)

        # Central splashing ink blotch that fractures outward
        if k < 0.65:
            cr = cell * (0.09 + 0.14 * (k ** 0.6)) * max(0.0, 1.0 - k / 0.65)
            pts = [
                (cx + math.cos(a) * cr * (0.75 + 0.45 * math.sin(5 * a + f * 0.4)), cy + math.sin(a) * cr * (0.75 + 0.45 * math.cos(7 * a)))
                for a in np.linspace(0, TAU, 24, endpoint=False)
            ]
            di.polygon(pts, fill=255)
            dr.polygon(pts, outline=255, width=2)

        tail = 1.0 if f < 12 else max(0.0, (15.0 - f) / 3.2)
        for ang, spd, rad, stretch in splats:
            dist = cell * 0.04 + spd * (k ** 0.62)
            r_cur = rad * (1.0 - 0.58 * k)
            if r_cur < 1.2 or dist > cell * 0.43:
                continue
            px = cx + math.cos(ang) * dist
            py = cy + math.sin(ang) * dist
            ca, sa = math.cos(ang), math.sin(ang)
            L, W = r_cur * stretch, r_cur * 0.72
            pts = [
                (px + ca * L, py + sa * L),
                (px - sa * W, py + ca * W),
                (px - ca * L * 1.15, py - sa * L * 1.15),
                (px + sa * W, py - ca * W),
            ]
            di.polygon(pts, fill=255)
            dr.polygon(pts, outline=255, width=2)

        i_arr = np.asarray(ink_l, dtype=np.float32) / 255.0
        r_arr = np.asarray(rim_l, dtype=np.float32) / 255.0
        lum = np.clip(0.03 * i_arr + 0.90 * r_arr * (1.0 - 0.65 * i_arr), 0.0, 1.0)
        alpha = np.clip(np.maximum(i_arr * 0.98, r_arr * 0.85) * tail, 0.0, 1.0) * bmask

        rgba = np.zeros((cell, cell, 4), dtype=np.uint8)
        l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 0] = l_u8
        rgba[..., 1] = l_u8
        rgba[..., 2] = l_u8
        rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        cells.append(rgba)

    sheet = np.zeros((cell * 4, cell * 4, 4), dtype=np.uint8)
    for idx, fr in enumerate(cells):
        r, c = divmod(idx, 4)
        sheet[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell] = fr
    return Image.fromarray(sheet, mode="RGBA")


def gen_cyber_scanline_grid(size: int = 1024) -> Image.Image:
    """1024x1024 (TileU): razor-sharp holographic digital HUD scanlines, circuit traces & targeting grid."""
    img = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(img)

    # Crisp major & minor holographic grid lines (8x8 major cells, 32x32 minor subdivisions)
    step_maj = size // 8
    step_min = size // 32
    for x in range(0, size, step_min):
        is_maj = (x % step_maj == 0)
        d.line(((x, 0), (x, size)), fill=190 if is_maj else 62, width=3 if is_maj else 1)
    for y in range(0, size, step_min):
        is_maj = (y % step_maj == 0)
        d.line(((0, y), (size, y)), fill=190 if is_maj else 62, width=3 if is_maj else 1)

    # Fine horizontal CRT/hologram scanlines
    for y in range(0, size, 8):
        d.line(((0, y), (size, y)), fill=48, width=1)

    # Crisp angular circuit traces + data-node pads + HUD corner targeting brackets
    rng = np.random.default_rng(4301)
    for _ in range(36):
        gx = int(rng.integers(0, 16)) * (size // 16)
        gy = int(rng.integers(0, 16)) * (size // 16)
        dx = int(rng.choice([-2, -1, 1, 2])) * (size // 16)
        dy = int(rng.choice([-1, 0, 1])) * (size // 16)
        mid_x = (gx + dx) % size
        mid_y = gy
        end_y = (gy + dy) % size
        d.line(((gx, gy), (mid_x, mid_y)), fill=245, width=4)
        d.line(((mid_x, mid_y), (mid_x, end_y)), fill=245, width=4)
        d.ellipse((gx - 7, gy - 7, gx + 7, gy + 7), fill=255)
        d.rectangle((mid_x - 6, end_y - 6, mid_x + 6, end_y + 6), outline=255, width=2)

    # Targeting crosshairs at major intersections
    for iy in range(4):
        for ix in range(4):
            cx = (ix * 2 + 1) * step_maj
            cy = (iy * 2 + 1) * step_maj
            r = 22
            d.line(((cx - r, cy), (cx - 8, cy)), fill=255, width=3)
            d.line(((cx + 8, cy), (cx + r, cy)), fill=255, width=3)
            d.line(((cx, cy - r), (cx, cy - 8)), fill=255, width=3)
            d.line(((cx, cy + 8), (cx, cy + r)), fill=255, width=3)

    crisp = np.asarray(img, dtype=np.float32) / 255.0
    halo = np.asarray(img.filter(ImageFilter.GaussianBlur(radius=3.5)), dtype=np.float32) / 255.0
    lum = np.clip(crisp * 1.10 + halo * 0.45, 0.0, 1.0)
    alpha = np.clip(crisp * 1.05 + halo * 0.55, 0.0, 1.0)

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_cyber_glitch_burst_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 OneShot): crisp RGB chromatic-split digital glitch blocks & data fragments."""
    cells: list[np.ndarray] = []
    bmask = _cell_border_mask(cell, 0.08)

    for f in range(16):
        k = f / 15.0
        if f == 15:
            cells.append(np.zeros((cell, cell, 4), dtype=np.uint8))
            continue

        rng = np.random.default_rng(4400 + f * 53)
        r_ch = Image.new("L", (cell, cell), 0)
        g_ch = Image.new("L", (cell, cell), 0)
        b_ch = Image.new("L", (cell, cell), 0)
        dr, dg, db = ImageDraw.Draw(r_ch), ImageDraw.Draw(g_ch), ImageDraw.Draw(b_ch)

        spread = 0.22 + 0.56 * (k ** 0.65)
        tail = 1.0 if f < 12 else max(0.0, (15.0 - f) / 3.2)
        n_blocks = max(6, int(round(30 * (1.0 - 0.55 * k))))
        shift_px = int(round(3 + 8 * math.sin(k * math.pi)))

        for _ in range(n_blocks):
            cx = cell * (0.5 + float(rng.uniform(-spread, spread)) * 0.72)
            cy = cell * (0.5 + float(rng.uniform(-spread, spread)) * 0.72)
            bw = float(rng.uniform(cell * 0.04, cell * (0.28 * (1.0 - 0.45 * k))))
            bh = float(rng.uniform(3.0, cell * 0.075))
            x0, y0, x1, y1 = cx - bw * 0.5, cy - bh * 0.5, cx + bw * 0.5, cy + bh * 0.5
            # RGB chromatic aberration horizontal split!
            dr.rectangle((x0 - shift_px, y0, x1 - shift_px, y1), fill=int(240 * tail))
            dg.rectangle((x0, y0, x1, y1), fill=int(255 * tail))
            db.rectangle((x0 + shift_px, y0, x1 + shift_px, y1), fill=int(245 * tail))

        # Horizontal glitch tear scanlines
        for _ in range(6):
            sy = float(rng.uniform(cell * 0.14, cell * 0.86))
            sx0 = float(rng.uniform(cell * 0.12, cell * 0.45))
            sx1 = float(rng.uniform(cell * 0.55, cell * 0.88))
            dg.line(((sx0, sy), (sx1, sy)), fill=int(255 * tail), width=2)
            db.line(((sx0 + 4, sy + 1), (sx1 + 4, sy + 1)), fill=int(220 * tail), width=2)

        ra = np.asarray(r_ch, dtype=np.float32) / 255.0
        ga = np.asarray(g_ch, dtype=np.float32) / 255.0
        ba = np.asarray(b_ch, dtype=np.float32) / 255.0
        alpha = np.clip(np.maximum(np.maximum(ra, ga), ba), 0.0, 1.0) * bmask

        rgba = np.zeros((cell, cell, 4), dtype=np.uint8)
        rgba[..., 0] = np.clip(ra * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 1] = np.clip(ga * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 2] = np.clip(ba * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        cells.append(rgba)

    sheet = np.zeros((cell * 4, cell * 4, 4), dtype=np.uint8)
    for idx, fr in enumerate(cells):
        r, c = divmod(idx, 4)
        sheet[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell] = fr
    return Image.fromarray(sheet, mode="RGBA")


def gen_stained_glass_prism(size: int = 1024) -> Image.Image:
    """1024x1024 (Static): luminous faceted Voronoi stained-glass mosaic with dark lead mullions."""
    S = 512
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) / S
    rng = np.random.default_rng(4507)
    n_sites = 42
    sx = rng.uniform(0.03, 0.97, size=n_sites).astype(np.float32)
    sy = rng.uniform(0.03, 0.97, size=n_sites).astype(np.float32)
    # Jewel-tone stained-glass cathedral palette (sapphire, ruby, emerald, amber, amethyst, turquoise)
    jewels = np.array(
        [
            [0.18, 0.52, 0.98],
            [0.95, 0.22, 0.34],
            [0.16, 0.84, 0.56],
            [0.98, 0.72, 0.16],
            [0.68, 0.26, 0.96],
            [0.18, 0.88, 0.96],
        ],
        dtype=np.float32,
    )
    site_col = jewels[rng.integers(0, len(jewels), size=n_sites)]
    site_tilt = rng.uniform(-0.8, 0.8, size=(n_sites, 2)).astype(np.float32)

    d1 = np.full((S, S), 1e9, dtype=np.float32)
    d2 = np.full((S, S), 1e9, dtype=np.float32)
    nearest = np.zeros((S, S), dtype=np.int32)
    for i in range(n_sites):
        dist = np.sqrt((xx - sx[i]) ** 2 + (yy - sy[i]) ** 2)
        closer = dist < d1
        second = (~closer) & (dist < d2)
        d2 = np.where(closer, d1, np.where(second, dist, d2))
        d1 = np.where(closer, dist, d1)
        nearest = np.where(closer, i, nearest)

    edge_dist = d2 - d1
    # Pitch-black lead mullion lines between glass panes + bright specular glass bevel right inside each pane!
    lead = np.clip((0.011 - edge_dist) / 0.004, 0.0, 1.0)
    bevel = np.exp(-(((edge_dist - 0.016) / 0.006) ** 2))

    dx = xx - sx[nearest]
    dy = yy - sy[nearest]
    sheen = np.clip(0.72 + dx * site_tilt[nearest, 0] + dy * site_tilt[nearest, 1], 0.35, 1.25)
    col = np.clip(site_col[nearest] * sheen[..., None] + bevel[..., None] * 0.45, 0.0, 1.0)
    # Dark lead lines stay opaque dark iron (#0C0E14)
    lead_col = np.array([0.05, 0.06, 0.09], dtype=np.float32)
    rgb = col * (1.0 - lead[..., None]) + lead_col * lead[..., None]
    alpha = np.clip(0.84 + 0.16 * lead + 0.12 * bevel, 0.0, 1.0)

    rgba = np.zeros((S, S, 4), dtype=np.uint8)
    rgba[..., :3] = np.clip(rgb * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA").resize((size, size), Image.Resampling.LANCZOS)


def gen_heal_petal_leaf(size: int = 512) -> Image.Image:
    """512x512 (Static): delicate luminous stylized botanical leaf/petal with crisp silhouette."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    u = xx / (size - 1)
    v = yy / (size - 1)  # 0 pointed tip -> 1 stem base

    spine_x = 0.50 + 0.04 * np.sin((v - 0.15) * math.pi * 1.1)
    dx = np.abs(u - spine_x)
    t_len = np.clip((v - 0.08) / 0.80, 0.0, 1.0)
    # Classic botanical pointed petal curve (graceful teardrop widest near v=0.52)
    half_w = 0.28 * (np.maximum(0.0, np.sin(t_len * math.pi)) ** 0.82) * (0.85 + 0.30 * t_len)
    in_span = (v >= 0.08) & (v <= 0.88)
    dist_edge = half_w - dx
    body = np.where(in_span, np.clip(dist_edge / 0.018, 0.0, 1.0), 0.0)

    # Luminous midrib vein + delicate angled side veins + glowing silhouette rim
    midrib = np.exp(-((dx / 0.012) ** 2)) * body
    vein_wave = np.clip(np.sin((v * 26.0 - dx * 32.0) * math.pi), 0.0, 1.0) ** 6.0 * body * 0.35
    rim = np.exp(-((dist_edge / 0.024) ** 2)) * body
    stem = np.exp(-(((u - 0.50) / 0.010) ** 2)) * np.clip((v - 0.84) / 0.04, 0.0, 1.0) * np.clip((0.95 - v) / 0.03, 0.0, 1.0)

    lum = np.clip(0.76 * body + 0.32 * midrib + 0.28 * rim + vein_wave + 0.90 * stem, 0.0, 1.0)
    alpha = np.clip(np.maximum(body * 0.95, stem * 0.92), 0.0, 1.0)

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def _jagged_crack(
    p0: tuple[float, float],
    p1: tuple[float, float],
    rng: np.random.Generator,
    depth: int = 4,
    disp: float = 34.0,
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
        cur *= 0.55
    return pts


def gen_ground_fissure_mono(size: int = 1024) -> Image.Image:
    """1024x1024 (Static): pure neutral white-on-alpha jagged ground fissure (tints cleanly to any element!)."""
    rng = np.random.default_rng(4703)
    cx = cy = size * 0.5
    R = size * 0.45

    core_l = Image.new("L", (size, size), 0)
    rim_l = Image.new("L", (size, size), 0)
    dc = ImageDraw.Draw(core_l)
    dr = ImageDraw.Draw(rim_l)

    for i in range(11):
        ang = (i / 11.0) * TAU + float(rng.uniform(-0.16, 0.16))
        length = R * float(rng.uniform(0.68, 0.96))
        p0 = (cx + math.cos(ang) * R * 0.03, cy + math.sin(ang) * R * 0.03)
        p1 = (cx + math.cos(ang) * length, cy + math.sin(ang) * length)
        pts = _jagged_crack(p0, p1, rng, depth=4, disp=size * 0.030)
        for seg_idx, (a, b) in enumerate(zip(pts[:-1], pts[1:])):
            t = seg_idx / max(len(pts) - 1, 1)
            dr.line((a, b), fill=255, width=max(4, int(round(18 * (1.0 - 0.68 * t)))))
            dc.line((a, b), fill=int(round(255 * (1.0 - 0.30 * t))), width=max(2, int(round(8 * (1.0 - 0.70 * t)))))
        for _ in range(2):
            idx = int(rng.integers(3, max(4, len(pts) - 3)))
            bp0 = pts[idx]
            bang = ang + float(rng.choice([-1.0, 1.0])) * float(rng.uniform(0.35, 0.92))
            blen = R * float(rng.uniform(0.18, 0.35))
            bp1 = (bp0[0] + math.cos(bang) * blen, bp0[1] + math.sin(bang) * blen)
            bpts = _jagged_crack(bp0, bp1, rng, depth=3, disp=size * 0.017)
            dr.line(bpts, fill=220, width=7)
            dc.line(bpts, fill=215, width=3)

    pit = [
        (cx + math.cos(a) * R * (0.12 + 0.045 * math.sin(7 * a)), cy + math.sin(a) * R * (0.12 + 0.045 * math.sin(7 * a)))
        for a in np.linspace(0.0, TAU, 32, endpoint=False)
    ]
    dr.polygon(pit, fill=255)
    dc.polygon([(cx + (px - cx) * 0.65, cy + (py - cy) * 0.65) for px, py in pit], fill=255)

    rim_arr = np.asarray(rim_l.filter(ImageFilter.GaussianBlur(radius=2.5)), dtype=np.float32) / 255.0
    core_sharp = np.asarray(core_l.filter(ImageFilter.GaussianBlur(radius=0.8)), dtype=np.float32) / 255.0
    core_glow = np.asarray(core_l.filter(ImageFilter.GaussianBlur(radius=6.0)), dtype=np.float32) / 255.0

    # Pure neutral monochrome: crisp dark rim groove + pure white tintable inner crack core!
    lum = np.clip(0.08 * rim_arr + core_sharp * 1.15 + core_glow * 0.45, 0.0, 1.0)
    alpha = np.clip(np.maximum(rim_arr * 0.90, core_sharp * 1.15 + core_glow * 0.55), 0.0, 1.0) * _cell_radial_mask(size, 0.80, 0.97)

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


# ---------------------------------------------------------------------------
# Contact Sheet & Full Bake
# ---------------------------------------------------------------------------

def build_contact_sheet(items: list[tuple[str, Image.Image]], out_path: str, tile: int = 300) -> str:
    cols = 5
    rows = max(1, math.ceil(len(items) / cols))
    pad = 12
    label_h = 26
    w = cols * tile + (cols + 1) * pad
    h = rows * (tile + label_h) + (rows + 1) * pad

    sheet = Image.new("RGB", (w, h), (10, 12, 18))
    draw = ImageDraw.Draw(sheet)

    for idx, (label, img) in enumerate(items):
        r, c = divmod(idx, cols)
        x0 = pad + c * (tile + pad)
        y0 = pad + r * (tile + label_h + pad)

        bg = Image.new("RGBA", (tile, tile), (16, 18, 26, 255))
        bg_draw = ImageDraw.Draw(bg)
        sq = 20
        for by in range(0, tile, sq):
            for bx in range(0, tile, sq):
                if ((bx // sq) + (by // sq)) % 2 == 0:
                    bg_draw.rectangle((bx, by, bx + sq, by + sq), fill=(26, 30, 42, 255))

        iw, ih = img.size
        scale = min(tile / iw, tile / ih)
        nw, nh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
        resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
        bg.alpha_composite(resized, ((tile - nw) // 2, (tile - nh) // 2))
        sheet.paste(bg.convert("RGB"), (x0, y0))
        draw.rectangle((x0, y0, x0 + tile - 1, y0 + tile - 1), outline=(58, 68, 92), width=1)
        draw.text((x0 + 5, y0 + tile + 5), label, fill=(224, 234, 250))

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    sheet.save(out_path)
    return out_path


def bake_style_pack(
    out_dir: str = os.path.join("build", "textures"),
    specs_dir: str = os.path.join("assets", "textures"),
    registry_path: str = os.path.join("assets", "effects", "_textures.json"),
    sheet_path: str | None = os.path.join("build", "textures", "style_textures_sheet.png"),
    grid_res: int = 128,
    use_gpu: bool = True,
    register: bool = True,
) -> dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    gpu_backends: dict[str, str] = {}
    outputs_to_save: list[tuple[str, Image.Image, int, str, dict[str, Any]]] = []
    contact_items: list[tuple[str, Image.Image]] = []

    with tempfile.TemporaryDirectory(prefix="parallax_style_pack_") as tmp:
        # ---- Suite 1: Realistic PBR (RTX 5070 CUDA GPU) ----
        gpu_specs = (
            ("real_diesel_smoke_fb", "smoke", "diesel_smoke", 256, 1024, 101, FALLBACK_SMOKE),
            ("real_fuel_blast_fb", "fire", "fuel_blast", 256, 1024, 137, FALLBACK_FIRE),
            ("real_dust_plume_fb", "smoke", "dust_plume", 128, 512, 173, FALLBACK_SMOKE),
        )
        for key, sim_mode, grade_style, main_cell, main_size, seed, fb in gpu_specs:
            res = SF.bake_smoke_fire(
                mode=sim_mode,
                name=key,
                out_dir=tmp,
                frames=16,
                cell=main_cell,
                seed=seed,
                grid_res=grid_res,
                use_gpu=use_gpu,
            )
            gpu_backends[key] = res["metrics"]["backend"]
            raw_m = Image.open(res["outputs"]["color_sheet"]).convert("RGBA")
            raw_l = {s: Image.open(res["outputs"]["lit_variants"][s]).convert("RGBA") for s in LIT_SIDES}
            raw_n = Image.open(res["outputs"]["normal_sheet"]).convert("RGBA")
            raw_m, raw_l, raw_n = _tight_frame_gpu_pack(raw_m, raw_l, raw_n)

            main_img = _resize_sheet(_grade_realistic_pbr(raw_m, grade_style), main_size)
            nrm_img = _resize_sheet(raw_n, 512)
            nrm_img.save(os.path.join(out_dir, f"{key}_normal.png"))
            outputs_to_save.append(
                (
                    key,
                    main_img,
                    4,
                    fb,
                    {
                        "frames": 16,
                        "mode": "OneShot",
                        "backend": res["metrics"]["backend"],
                        "lit": {s: f"{key}_lit_{s}" for s in LIT_SIDES},
                    },
                )
            )
            contact_items.append((f"{key} (GPU)", main_img))
            for side in LIT_SIDES:
                lit_img = _resize_sheet(_grade_realistic_pbr(raw_l[side], grade_style), 512)
                outputs_to_save.append(
                    (
                        f"{key}_lit_{side}",
                        lit_img,
                        4,
                        fb,
                        {"frames": 16, "mode": "OneShot", "of": key, "light": side, "backend": res["metrics"]["backend"]},
                    )
                )

        # ---- Suite 2: Hand-Drawn Anime Sakuga (REAL kit/vfx/ink.py + inkgrammar.py) ----
        sakuga_specs = (
            ("sakuga_smoke_fb", "sakuga_smoke", {"area_frac": 0.42, "centroid_vel": 0.25, "cutout_ratio": 0.04}, 17, "OneShot", FALLBACK_SMOKE),
            ("sakuga_kanada_bolt_fb", "kanada_bolt", {"area_frac": 0.22, "centroid_vel": 0.15, "cutout_ratio": 0.0}, 23, "Loop", FALLBACK_SPARKLES),
            ("sakuga_slash_arc_fb", "slash_crescent", {"area_frac": 0.32, "centroid_vel": 0.55, "cutout_ratio": 0.03}, 31, "OneShot", FALLBACK_SPARKLES),
            ("sakuga_flame_lick_fb", "flame_tongue", {"area_frac": 0.36, "centroid_vel": 0.45, "cutout_ratio": 0.05}, 41, "Loop", FALLBACK_FIRE),
        )
        for key, grammar, metrics, seed, mode, fb in sakuga_specs:
            sp, _gp = INK.render_grammar(
                grammar,
                metrics,
                frames=16,
                grid=4,
                cell_px=256,
                rhythm=1,
                seed=seed,
                key=key,
                out_dir=tmp,
            )
            img = _enforce_zero_cell_borders(Image.open(sp).convert("RGBA"), grid=4, margin_frac=0.05)
            outputs_to_save.append((key, img, 4, fb, {"frames": 16, "mode": mode, "grammar": grammar}))
            contact_items.append((f"{key} (ink)", img))

    # Realistic ordnance statics
    muzzle_side = gen_real_muzzle_flash_side(512)
    muzzle_front = gen_real_muzzle_flash_front(512)
    scorch_decal = gen_real_scorch_decal(512)
    spark_streak = gen_real_spark_streak(512, 128)
    for k, im, fb in (
        ("real_muzzle_flash_side", muzzle_side, FALLBACK_FIRE),
        ("real_muzzle_flash_front", muzzle_front, FALLBACK_FIRE),
        ("real_scorch_decal", scorch_decal, FALLBACK_SMOKE),
        ("real_spark_streak", spark_streak, FALLBACK_SPARKLES),
    ):
        outputs_to_save.append((k, im, 1, fb, {"frames": 1, "mode": "Static"}))
        contact_items.append((k, im))

    # ---- Suite 3: Seamless Flow-Map Suite (REAL kit/vfx/flowbake.py) ----
    flow_caustic = gen_flow_water_caustic_fb(256)
    flow_wind = gen_flow_wind_pressure_fb(256)
    flow_ink = gen_flow_ink_mist_fb(256)
    for k, im, fb, fl in (
        ("flow_water_caustic_fb", flow_caustic, FALLBACK_SPARKLES, "vortex"),
        ("flow_wind_pressure_fb", flow_wind, FALLBACK_SPARKLES, "burst"),
        ("flow_ink_mist_fb", flow_ink, FALLBACK_SMOKE, "swirl"),
    ):
        outputs_to_save.append((k, im, 4, fb, {"frames": 16, "mode": "Loop", "flow": fl}))
        contact_items.append((f"{k} (flow)", im))

    # ---- Suite 4: Sumi-e / Cyber / Stained-Glass / Healing / Neutral Fissure ----
    suite4 = (
        ("sumi_dry_brush_stroke", gen_sumi_dry_brush_stroke(1024, 512), 1, FALLBACK_SMOKE, {"frames": 1, "mode": "TileU"}),
        ("sumi_ink_splatter_fb", gen_sumi_ink_splatter_fb(256), 4, FALLBACK_SMOKE, {"frames": 16, "mode": "OneShot"}),
        ("cyber_scanline_grid", gen_cyber_scanline_grid(1024), 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "TileU"}),
        ("cyber_glitch_burst_fb", gen_cyber_glitch_burst_fb(256), 4, FALLBACK_SPARKLES, {"frames": 16, "mode": "OneShot"}),
        ("stained_glass_prism", gen_stained_glass_prism(1024), 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "Static"}),
        ("heal_petal_leaf", gen_heal_petal_leaf(512), 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "Static"}),
        ("ground_fissure_mono", gen_ground_fissure_mono(1024), 1, FALLBACK_SMOKE, {"frames": 1, "mode": "Static"}),
    )
    for k, im, g, fb, ex in suite4:
        outputs_to_save.append((k, im, g, fb, ex))
        contact_items.append((k, im))

    textures_meta: dict[str, dict[str, Any]] = {}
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
            **{k: v for k, v in extra.items() if k in ("lit", "of", "light", "backend", "grammar", "flow")},
        }

    if register:
        os.makedirs(specs_dir, exist_ok=True)
        for key, info in textures_meta.items():
            recipe_doc: dict[str, Any] = {
                "engine": "fx",
                "recipe": "style_textures",
                "generator": "kit/vfx/style_textures.py",
                "frames": info["frames"],
                "grid": info["grid"],
                "size": [info["width"], info["height"]],
                "mode": info["mode"],
            }
            for opt_k in ("lit", "of", "light", "backend", "grammar", "flow"):
                if opt_k in info:
                    recipe_doc[opt_k] = info[opt_k]
            _atomic_write_json(os.path.join(specs_dir, f"{key}.json"), recipe_doc, indent=1)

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
        _atomic_write_json(registry_path, reg_doc, indent=1)

    contact_out = build_contact_sheet(contact_items, sheet_path) if sheet_path else None
    return {
        "schema": 1,
        "status": "pass",
        "summary": f"baked {len(textures_meta)} style textures/flipbooks ({'registered' if register else 'raw only'})",
        "gpu_backends": gpu_backends,
        "count": len(textures_meta),
        "contact_sheet": contact_out.replace("\\", "/") if contact_out else None,
        "textures": textures_meta,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="style_textures.py")
    parser.add_argument("--out", default=os.path.join("build", "textures"))
    parser.add_argument("--specs", default=os.path.join("assets", "textures"))
    parser.add_argument("--registry", default=os.path.join("assets", "effects", "_textures.json"))
    parser.add_argument("--sheet", default=os.path.join("build", "textures", "style_textures_sheet.png"))
    parser.add_argument("--grid-res", type=int, default=128)
    parser.add_argument("--no-gpu", action="store_true")
    parser.add_argument("--no-register", action="store_true")
    ns = parser.parse_args(argv)

    res = bake_style_pack(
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
