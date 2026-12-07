"""archetype_textures.py — Baked Alpha-Erosion Dissolve Flipbooks & Archetype Texture Forge.

Generates 4 high-contrast 4x4 baked alpha-erosion dissolve flipbooks (replacing
unsupported per-vertex alpha erosion with 100% Roblox-parity animated sheets) and
7 crisp archetype textures into build/textures/, writes matching recipes into
assets/textures/, and atomically updates assets/effects/_textures.json.

Contents:
  1. 4 Baked Alpha-Erosion 4x4 Dissolve Flipbooks (1024x1024, grid=4, frames=16, OneShot):
     - dissolve_fire_lick_fb   : Stylized roaring flame licking & eroding into embers
     - dissolve_ink_shred_fb   : Sumi-e / anime dark ink stroke shredding into droplets & streaks
     - dissolve_smoke_curl_fb  : High-contrast anime smoke curling & eroding into wispy rings
     - dissolve_ice_shatter_fb : Faceted glacial crystal fracturing & exploding into ice shards
  2. 7 High-Contrast Archetype Textures (pure alpha, 100% MIT-safe):
     - claw_rake_streak        (1024x512,  grid=1, TileU)
     - crystal_ice_facet       (1024x1024, grid=1, Static)
     - hex_shield_grid         (1024x1024, grid=1, TileU)
     - chain_rune_links        (1024x512,  grid=1, TileU)
     - dragon_scale_energy     (1024x512,  grid=1, TileU)
     - rift_void_crack         (1024x1024, grid=1, Static)
     - feather_energy_plume    (512x512,   grid=1, Static)

Usage:
  python kit/vfx/archetype_textures.py [--out build/textures] [--specs assets/textures]
      [--registry assets/effects/_textures.json] [--sheet build/textures/archetype_textures_sheet.png]
      [--no-register]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

TAU = math.pi * 2.0

FALLBACK_SPARKLES = "rbxasset://textures/particles/sparkles_main.dds"
FALLBACK_FIRE = "rbxasset://textures/particles/fire_main.dds"
FALLBACK_SMOKE = "rbxasset://textures/particles/smoke_main.dds"


# ---------------------------------------------------------------------------
# Deterministic noise & atomic file helpers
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
        val += amp * _value_noise_2d(x * freq, y * freq, seed=seed + o * 101, period_x=px, period_y=py)
        norm += amp
        amp *= 0.52
        freq *= 2
    return val / max(norm, 1e-6)


def _cell_border_mask(cell: int, margin_frac: float = 0.075) -> np.ndarray:
    m = max(2, int(round(cell * margin_frac)))
    lin = np.ones(cell, dtype=np.float32)
    ramp = np.linspace(0.0, 1.0, m, dtype=np.float32) ** 1.4
    lin[:m] = ramp
    lin[-m:] = ramp[::-1]
    lin[0] = 0.0
    lin[-1] = 0.0
    return lin[:, None] * lin[None, :]


def _pack_4x4(cells: list[np.ndarray], cell: int) -> Image.Image:
    sheet = np.zeros((cell * 4, cell * 4, 4), dtype=np.uint8)
    for idx, frame in enumerate(cells[:16]):
        r, c = divmod(idx, 4)
        sheet[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell] = frame
    return Image.fromarray(sheet, mode="RGBA")


def _atomic_write_json(path: str, doc: Any, indent: int = 1) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=indent)
        fh.write("\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 1. Four Baked Alpha-Erosion 4x4 Dissolve Flipbooks (1024x1024)
# ---------------------------------------------------------------------------

def gen_dissolve_fire_lick_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 OneShot): stylized roaring anime flame licking & eroding into embers."""
    cells: list[np.ndarray] = []
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    half = (cell - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    bmask = _cell_border_mask(cell, 0.08)

    rng = np.random.default_rng(1103)
    emb_x = rng.uniform(-0.55, 0.55, size=28)
    emb_y0 = rng.uniform(-0.15, 0.55, size=28)
    emb_spd = rng.uniform(0.55, 1.25, size=28)
    emb_sz = rng.uniform(0.016, 0.036, size=28)

    for f in range(16):
        k = f / 15.0
        if f == 15:
            cells.append(np.zeros((cell, cell, 4), dtype=np.uint8))
            continue

        scroll_y = k * 3.8
        wx = _fbm_2d(nx * 3.5 + 3.1, ny * 3.5 + scroll_y, octaves=4, seed=111) - 0.5
        wy = _fbm_2d(nx * 3.5 - 2.4, ny * 3.5 + scroll_y * 1.2, octaves=4, seed=131) - 0.5
        px = nx + wx * (0.28 + 0.20 * k)
        py = ny + wy * (0.26 + 0.16 * k)

        # Teardrop licking flame envelope rising & stretching upward
        y_shift = py - (0.18 - 0.34 * k)
        width_at_y = np.clip(0.58 - 0.38 * (-y_shift + 0.25), 0.14, 0.68)
        flame_d = np.sqrt((px / width_at_y) ** 2 + (y_shift / 0.72) ** 2)
        base_shape = np.clip(1.0 - flame_d, 0.0, 1.0)

        # High-contrast anime flame erosion field
        erode_noise = _fbm_2d(px * 5.2 + 1.1, py * 5.2 + scroll_y * 1.45, octaves=4, seed=151)
        lick = base_shape * (0.55 + 0.85 * erode_noise)

        # Progressive alpha-erosion threshold climbing from 0.10 -> 0.92
        thresh = 0.08 + 0.86 * (k ** 1.15)
        edge_w = 0.075
        body = np.clip((lick - thresh) / edge_w, 0.0, 1.0)
        # Bright glowing erosion burn-rim right along the dissolving contour!
        burn_rim = np.exp(-(((lick - thresh) / 0.055) ** 2)) * (base_shape > 0.05)

        # Rising glowing embers detaching as flame erodes
        embers = np.zeros_like(nx)
        for ex, ey0, esp, esz in zip(emb_x, emb_y0, emb_spd, emb_sz):
            ey = ey0 - k * esp * 0.95
            ex_w = ex + 0.08 * math.sin(k * 9.0 + ey0 * 7.0)
            if abs(ex_w) > 0.85 or abs(ey) > 0.85:
                continue
            d2 = (nx - ex_w) ** 2 + (ny - ey) ** 2
            embers = np.maximum(embers, np.exp(-d2 / (esz * esz)) * (1.0 - 0.75 * k))

        tail = 1.0 if f < 12 else max(0.0, (15.0 - f) / 3.2)
        alpha = np.clip((body + embers * 0.95) * tail, 0.0, 1.0) * bmask

        # Stylized anime fire ramp: deep charcoal-crimson rim -> blazing orange -> incandescent gold-white core
        heat = np.clip(body * (0.45 + 0.95 * base_shape) + burn_rim * 0.65 + embers * 1.15, 0.0, 1.35)
        r = np.clip(heat * 1.65, 0.0, 1.0)
        g = np.clip((heat - 0.24) * 1.25, 0.0, 1.0) ** 1.1
        b = np.clip((heat - 0.74) * 1.55, 0.0, 1.0) ** 1.25

        rgba = np.zeros((cell, cell, 4), dtype=np.uint8)
        rgba[..., 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 2] = np.clip(b * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        cells.append(rgba)

    return _pack_4x4(cells, cell)


def gen_dissolve_ink_shred_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 OneShot): sumi-e dark ink slash shredding into ink droplets & crisp streaks."""
    cells: list[np.ndarray] = []
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    half = (cell - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    bmask = _cell_border_mask(cell, 0.08)

    # Tilted slash coordinates (-22 deg dramatic diagonal)
    ca, sa = math.cos(-0.38), math.sin(-0.38)
    sx = nx * ca - ny * sa
    sy = nx * sa + ny * ca

    rng = np.random.default_rng(1207)
    drop_x = rng.uniform(-0.68, 0.68, size=34)
    drop_y = rng.uniform(-0.32, 0.32, size=34)
    drop_vx = rng.uniform(0.15, 0.65, size=34)
    drop_vy = rng.uniform(-0.45, 0.45, size=34)
    drop_r = rng.uniform(0.015, 0.042, size=34)

    for f in range(16):
        k = f / 15.0
        if f == 15:
            cells.append(np.zeros((cell, cell, 4), dtype=np.uint8))
            continue

        # Stretched calligraphic brush bristle noise along slash axis
        bristle = _fbm_2d(sx * 2.8 - k * 2.2, sy * 12.0 + 1.3, octaves=4, seed=211)
        shred_n = _fbm_2d(sx * 5.0 - k * 1.4, sy * 8.0 - k * 1.2, octaves=4, seed=233)

        # Curved sumi-e brush arc envelope
        curve_y = sy - 0.14 * (sx * sx) + 0.05
        thick = 0.28 * np.clip(1.0 - (sx / 0.86) ** 2, 0.0, 1.0) ** 0.65
        stroke = np.clip(1.0 - np.abs(curve_y) / np.maximum(thick, 0.02), 0.0, 1.0) * (np.abs(sx) < 0.86)
        ink_field = stroke * (0.50 + 0.85 * bristle) * (0.55 + 0.65 * shred_n)

        thresh = 0.06 + 0.84 * (k ** 1.15)
        ink_mask = np.clip((ink_field - thresh) / 0.055, 0.0, 1.0)
        # Stark bright silver-white sumi-e highlight outline so dark ink reads crisply even on night skies!
        rim = np.exp(-(((ink_field - thresh) / 0.042) ** 2)) * (stroke > 0.06)

        # Flying shredded ink droplets & whip-streaks
        drops = np.zeros_like(nx)
        for dx0, dy0, vx, vy, dr in zip(drop_x, drop_y, drop_vx, drop_vy, drop_r):
            px = dx0 + vx * k * 0.55
            py = dy0 + vy * k * 0.55
            if abs(px) > 0.86 or abs(py) > 0.86:
                continue
            d2 = ((sx - px) / (dr * 1.6)) ** 2 + ((sy - py) / dr) ** 2
            drops = np.maximum(drops, np.clip(1.0 - d2, 0.0, 1.0))

        tail = 1.0 if f < 12 else max(0.0, (15.0 - f) / 3.2)
        total_ink = np.clip(np.maximum(ink_mask, drops * 0.92), 0.0, 1.0)
        alpha = np.clip((total_ink + rim * 0.85) * tail, 0.0, 1.0) * bmask

        # Pitch-black sumi-e ink interior (RGB ~ 0.04) framed by crisp electric-silver edge rim
        lum = np.clip(0.04 * total_ink + 0.96 * rim * (1.0 - 0.55 * ink_mask), 0.0, 1.0)
        rgba = np.zeros((cell, cell, 4), dtype=np.uint8)
        l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 0] = l_u8
        rgba[..., 1] = l_u8
        rgba[..., 2] = np.clip((lum * 1.03) * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        cells.append(rgba)

    return _pack_4x4(cells, cell)


def gen_dissolve_smoke_curl_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 OneShot): high-contrast cel-shaded anime smoke curling & eroding into wispy rings."""
    cells: list[np.ndarray] = []
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    half = (cell - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    rr = np.sqrt(nx * nx + ny * ny) + 1e-6
    ang = np.arctan2(ny, nx)
    bmask = _cell_border_mask(cell, 0.08)

    for f in range(16):
        k = f / 15.0
        if f == 15:
            cells.append(np.zeros((cell, cell, 4), dtype=np.uint8))
            continue

        # Swirling rotational curl distortion
        twist = ang + 1.65 * (1.0 - np.clip(rr, 0.0, 1.0)) * (0.5 + k) - k * 1.4
        sx = np.cos(twist) * rr
        sy = np.sin(twist) * rr
        n_curl = _fbm_2d(sx * 4.5 + k * 1.6, sy * 4.5 - k * 1.4, octaves=4, seed=313)
        n_fine = _fbm_2d(sx * 8.5 - k * 1.8, sy * 8.5 + k * 1.2, octaves=3, seed=337)

        # Multi-lobe billowing smoke ring expanding through frames 0..14 and hollowing out cleanly
        outer_r = 0.44 + 0.44 * (k ** 0.6)
        inner_hole = max(0.0, (k - 0.22) / 0.78) * 0.50
        lobe_mod = 1.0 + 0.16 * np.sin(6.0 * twist + k * 3.0) + 0.10 * np.cos(9.0 * twist - k * 4.0)
        outer_mask = np.clip(1.0 - rr / (outer_r * lobe_mod), 0.0, 1.0)
        hole_mask = np.clip((rr - inner_hole) / 0.24 + max(0.0, 0.65 - k * 1.4), 0.0, 1.0)
        puff = outer_mask * hole_mask * (0.48 + 0.72 * n_curl + 0.25 * n_fine)

        # Calibrated threshold so frames 0..13 are rich, frame 14 is final wispy curls, frame 15 is 0
        thresh = 0.06 + 0.44 * (k ** 1.35)
        mask = np.clip((puff - thresh) / 0.065, 0.0, 1.0)

        # Sculpted 3D dome + curl height for dramatic anime 2-tone cel lighting (lit top-left, slate bottom-right)
        dome_h = np.sqrt(np.maximum(0.0, 1.0 - np.clip(rr / max(outer_r, 0.2), 0.0, 1.0) ** 2))
        height = (dome_h * 0.65 + n_curl * 0.65 + n_fine * 0.25) * np.clip(puff * 1.8, 0.0, 1.0)
        gy, gx = np.gradient(height)
        nx_s, ny_s, nz_s = -gx * 9.0, -gy * 9.0, np.ones_like(height) * 0.55
        mag = np.sqrt(nx_s * nx_s + ny_s * ny_s + nz_s * nz_s) + 1e-6
        ndotl = np.clip((nx_s * (-0.55) + ny_s * (-0.72) + nz_s * 0.42) / mag, 0.0, 1.0)
        cel = 0.22 + 0.78 * np.clip((ndotl - 0.18) / 0.48, 0.0, 1.0)

        tail = 1.0 if f < 12 else max(0.0, (15.0 - f) / 3.2)
        alpha = np.clip(mask * tail, 0.0, 1.0) * bmask

        rgba = np.zeros((cell, cell, 4), dtype=np.uint8)
        rgba[..., 0] = np.clip((cel * 0.92) * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 1] = np.clip((cel * 0.95) * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 2] = np.clip((cel * 1.00) * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        cells.append(rgba)

    return _pack_4x4(cells, cell)


def gen_dissolve_ice_shatter_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 OneShot): faceted glacial crystal fracturing & exploding into glittering ice shards."""
    cells: list[np.ndarray] = []
    bmask = _cell_border_mask(cell, 0.08)
    cx = cy = cell * 0.5
    rng = np.random.default_rng(1409)

    # 18 deterministic faceted ice shard polygons generated around the crystal center
    shards: list[dict[str, Any]] = []
    for i in range(18):
        ang = (i / 18.0) * TAU + float(rng.uniform(-0.14, 0.14))
        r0 = cell * float(rng.uniform(0.06, 0.24))
        spd = cell * float(rng.uniform(0.18, 0.36))
        spin = float(rng.uniform(-3.8, 3.8))
        sz = cell * float(rng.uniform(0.055, 0.125))
        aspect = float(rng.uniform(0.32, 0.65))
        tone = float(rng.uniform(0.70, 1.00))
        shards.append({"ang": ang, "r0": r0, "spd": spd, "spin": spin, "sz": sz, "aspect": aspect, "tone": tone})

    for f in range(16):
        k = f / 15.0
        if f == 15:
            cells.append(np.zeros((cell, cell, 4), dtype=np.uint8))
            continue

        img = Image.new("RGBA", (cell, cell), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # Frames 0..4: crisp hexagonal ice starburst core fracturing along bright fault lines
        if k < 0.42:
            core_alpha = int(round(240 * max(0.0, 1.0 - k / 0.42)))
            r_hex = cell * (0.28 + 0.08 * k)
            hex_pts = [(cx + math.cos(a) * r_hex, cy + math.sin(a) * r_hex) for a in np.linspace(0, TAU, 6, endpoint=False)]
            draw.polygon(hex_pts, fill=(130, 225, 255, int(core_alpha * 0.72)), outline=(235, 252, 255, core_alpha))
            for i in range(6):
                a = (i / 6.0) * TAU
                draw.line(
                    ((cx, cy), (cx + math.cos(a) * r_hex * 1.12, cy + math.sin(a) * r_hex * 1.12)),
                    fill=(255, 255, 255, core_alpha),
                    width=3,
                )

        # Shards expand & tumble outward after k > 0.12, shrinking cleanly to 0 by frame 15
        burst_k = max(0.0, (k - 0.10) / 0.90)
        shrink = max(0.0, 1.0 - (burst_k ** 1.35))
        tail = 1.0 if f < 12 else max(0.0, (15.0 - f) / 3.2)

        for sh in shards:
            dist = sh["r0"] + sh["spd"] * (burst_k ** 0.72)
            px = cx + math.cos(sh["ang"]) * dist
            py = cy + math.sin(sh["ang"]) * dist
            rot = sh["ang"] + sh["spin"] * burst_k
            L = sh["sz"] * (0.55 + 0.55 * shrink)
            W = L * sh["aspect"]
            if L < 2.0:
                continue
            ca, sa = math.cos(rot), math.sin(rot)
            local = [(L, 0.0), (0.15 * L, W), (-0.85 * L, 0.25 * W), (-0.55 * L, -W)]
            pts = [(px + x * ca - y * sa, py + x * sa + y * ca) for x, y in local]
            a_val = int(round(255 * tail * (0.75 + 0.25 * shrink)))
            # Specular crystal facet shading
            spec = 0.5 + 0.5 * math.sin(rot * 2.0 + k * 8.0)
            r_c = int(round((115 + 140 * spec) * sh["tone"]))
            g_c = int(round((210 + 45 * spec) * sh["tone"]))
            b_c = 255
            draw.polygon(pts, fill=(min(255, r_c), min(255, g_c), b_c, a_val), outline=(245, 253, 255, a_val))
            # Crisp internal specular ridge line
            draw.line((pts[0], pts[2]), fill=(255, 255, 255, a_val), width=1)

        arr = np.asarray(img, dtype=np.float32)
        arr[..., 3] *= bmask
        cells.append(np.clip(arr, 0, 255).astype(np.uint8))

    return _pack_4x4(cells, cell)


# ---------------------------------------------------------------------------
# 2. Seven High-Contrast Archetype Textures
# ---------------------------------------------------------------------------

def gen_claw_rake_streak(width: int = 1024, height: int = 512) -> Image.Image:
    """1024x512 (TileU): 3-track savage beast-claw slash glow with dark ink-core veins."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    u = xx / width
    v = yy / height

    bristle = _fbm_2d(u * 4.0, v * 26.0, octaves=4, seed=551, period_x=4)
    wobble = _fbm_2d(u * 2.0, v * 6.0, octaves=3, seed=563, period_x=2) - 0.5

    lum = np.zeros((height, width), dtype=np.float32)
    ink = np.zeros((height, width), dtype=np.float32)
    alpha = np.zeros((height, width), dtype=np.float32)

    # 3 distinct savage parallel claw tracks across V
    tracks = ((0.22, 0.042, 0.0), (0.50, 0.052, 0.35), (0.78, 0.042, 0.70))
    for center_v, width_v, phase in tracks:
        cv = center_v + 0.025 * np.sin((u + phase) * 2.0 * TAU) + wobble * 0.025
        dv = v - cv
        # Razor incandescent upper edge + jagged bristle streak body + pitch-black ink vein
        edge_hi = np.exp(-(((dv + width_v * 0.35) / (width_v * 0.42)) ** 2))
        ink_vein = np.exp(-(((dv - width_v * 0.25) / (width_v * 0.55)) ** 2)) * np.clip(bristle * 1.45 - 0.12, 0.0, 1.0)
        glow_track = np.exp(-((dv / (width_v * 1.35)) ** 2)) * (0.45 + 0.75 * bristle)

        lum = np.maximum(lum, np.clip(edge_hi * 1.25 + glow_track * 0.80, 0.0, 1.0))
        ink = np.maximum(ink, ink_vein)
        alpha = np.maximum(alpha, np.clip(edge_hi * 1.25 + ink_vein * 0.95 + glow_track * 0.85, 0.0, 1.0))

    vert_env = np.clip(v / 0.06, 0.0, 1.0) * np.clip((1.0 - v) / 0.06, 0.0, 1.0)
    final_lum = np.clip(lum * (1.0 - 0.88 * ink) + 0.03 * ink + np.clip(lum - 0.75, 0.0, 1.0) * 1.4, 0.0, 1.0)

    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    l_u8 = np.clip(final_lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * vert_env * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_crystal_ice_facet(size: int = 1024) -> Image.Image:
    """1024x1024 (Static): sharp specular crystalline ice facet sheen & internal Voronoi frost fractures."""
    # Compute Voronoi crystal cells at 512x512 then upscale with crisp sharpness for fast deterministic bake
    S = 512
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) / S
    rng = np.random.default_rng(661)
    n_sites = 34
    sx = rng.uniform(0.04, 0.96, size=n_sites).astype(np.float32)
    sy = rng.uniform(0.04, 0.96, size=n_sites).astype(np.float32)
    facet_tone = rng.uniform(0.32, 0.95, size=n_sites).astype(np.float32)
    facet_grad_x = rng.uniform(-0.8, 0.8, size=n_sites).astype(np.float32)
    facet_grad_y = rng.uniform(-0.8, 0.8, size=n_sites).astype(np.float32)

    d1 = np.full((S, S), 1e9, dtype=np.float32)
    d2 = np.full((S, S), 1e9, dtype=np.float32)
    nearest = np.zeros((S, S), dtype=np.int32)

    for i in range(n_sites):
        dx = xx - sx[i]
        dy = yy - sy[i]
        dist = np.sqrt(dx * dx + dy * dy)
        closer = dist < d1
        second = (~closer) & (dist < d2)
        d2 = np.where(closer, d1, np.where(second, dist, d2))
        d1 = np.where(closer, dist, d1)
        nearest = np.where(closer, i, nearest)

    edge_dist = d2 - d1
    # Razor bright crystalline bevel seams & internal frost fracture cracks
    ridge = np.exp(-((edge_dist / 0.011) ** 2))
    frost_vein = np.exp(-((edge_dist / 0.004) ** 2))

    # Flat angled specular sheen per Voronoi crystal facet
    dx_n = xx - sx[nearest]
    dy_n = yy - sy[nearest]
    plane_val = np.clip(facet_tone[nearest] + dx_n * facet_grad_x[nearest] + dy_n * facet_grad_y[nearest], 0.18, 1.0)
    spec_glint = np.clip((plane_val - 0.72) * 3.2, 0.0, 1.0)

    # Crisp icy blue-cyan-white crystal color ramp
    r = np.clip(0.20 * plane_val + 0.65 * ridge + 0.90 * frost_vein + 0.55 * spec_glint, 0.0, 1.0)
    g = np.clip(0.68 * plane_val + 0.45 * ridge + 0.95 * frost_vein + 0.40 * spec_glint, 0.0, 1.0)
    b = np.clip(0.95 * plane_val + 0.35 * ridge + 1.00 * frost_vein + 0.25 * spec_glint, 0.0, 1.0)
    alpha = np.clip(0.52 + 0.32 * plane_val + 0.45 * ridge + 0.50 * frost_vein, 0.0, 1.0)

    rgba = np.zeros((S, S, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA").resize((size, size), Image.Resampling.LANCZOS)


def gen_hex_shield_grid(size: int = 1024) -> Image.Image:
    """1024x1024 (TileU): mathematically crisp periodic regular hexagonal honeycomb energy barrier grid."""
    S = size
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) / S
    # Exact periodic regular-hexagon lattice: cols=10 across X, rows=6 across Y (10 / (6 * sqrt(3)) = 0.962)
    cols = 10.0
    rows = 6.0
    sy_scale = cols / (rows * math.sqrt(3.0))

    # Nearest-center Euclidean Voronoi of two staggered sub-lattices produces exact straight-edged hexagons!
    def nearest_offset(gx: np.ndarray, gy: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        fx = gx - np.floor(gx) - 0.5
        fy = (gy - np.floor(gy) - 0.5) * math.sqrt(3.0) * sy_scale
        return fx, fy, fx * fx + fy * fy

    fx_a, fy_a, d2_a = nearest_offset(xx * cols, yy * rows)
    fx_b, fy_b, d2_b = nearest_offset(xx * cols + 0.5, yy * rows + 0.5)
    use_a = d2_a < d2_b
    lx = np.where(use_a, fx_a, fx_b)
    ly = np.where(use_a, fy_a, fy_b)

    # Exact signed distance to regular hexagon boundary (inradius = 0.5)
    ax = np.abs(lx)
    ay = np.abs(ly)
    hex_r = np.maximum(ax, ax * 0.5 + ay * 0.8660254)
    edge_dist = np.abs(0.5 - hex_r)

    # Razor straight hex walls + soft energy halo + subtle inner concentric hex + bright junction vertices
    primary_line = np.exp(-((edge_dist / 0.022) ** 2))
    outer_glow = np.exp(-((edge_dist / 0.068) ** 2))
    inner_hex = np.exp(-(((hex_r - 0.36) / 0.011) ** 2)) * 0.42
    # Hex corners are where ax ≈ 0.5 and ay ≈ 0.2887 (or ax ≈ 0 and ay ≈ 0.577)
    r_euclid = np.sqrt(lx * lx + ly * ly)
    corner_glow = np.exp(-(((r_euclid - 0.577) / 0.065) ** 2)) * primary_line

    cell_hash = np.where(use_a, np.floor(xx * cols) * 7.0 + np.floor(yy * rows) * 13.0, np.floor(xx * cols + 0.5) * 11.0 + np.floor(yy * rows + 0.5) * 17.0)
    cell_fill = (0.06 + 0.11 * (0.5 + 0.5 * np.sin(cell_hash))) * np.clip(1.0 - hex_r * 1.8, 0.0, 1.0)

    lum = np.clip(primary_line * 1.18 + outer_glow * 0.48 + inner_hex + corner_glow * 0.90 + cell_fill, 0.0, 1.0)
    alpha = np.clip(primary_line * 1.08 + outer_glow * 0.55 + inner_hex * 0.72 + cell_fill * 1.3, 0.0, 1.0)

    rgba = np.zeros((S, S, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_chain_rune_links(width: int = 1024, height: int = 512) -> Image.Image:
    """1024x512 (TileU): seamless forged metallic arcane chain-link pattern with glowing rune etchings."""
    W, H = width * 2, height * 2  # 2x SSAA
    base_l = Image.new("L", (W, H), 0)
    glow_l = Image.new("L", (W, H), 0)
    mask_l = Image.new("L", (W, H), 0)
    db = ImageDraw.Draw(base_l)
    dg = ImageDraw.Draw(glow_l)
    dm = ImageDraw.Draw(mask_l)

    links = 8
    step_x = W / links
    cy = H * 0.5

    def draw_stadium(cx: float, rx: float, ry: float, thick: int, val_b: int, val_g: int) -> None:
        for shift in (-W, 0, W):
            x0, x1 = cx + shift - rx, cx + shift + rx
            y0, y1 = cy - ry, cy + ry
            dm.rounded_rectangle((x0, y0, x1, y1), radius=ry, outline=255, width=thick)
            db.rounded_rectangle((x0, y0, x1, y1), radius=ry, outline=val_b, width=thick)
            # Crisp glowing inner/outer metallic bevel edge
            dg.rounded_rectangle((x0 + 8, y0 + 8, x1 - 8, y1 - 8), radius=max(4, ry - 8), outline=val_g, width=6)

    # First pass: flat-on oval links (even indices)
    for i in range(0, links, 2):
        cx = (i + 0.5) * step_x
        draw_stadium(cx, step_x * 0.68, H * 0.28, thick=52, val_b=195, val_g=240)
        # Glowing arcane diamond rune etched on top & bottom bars of each flat link
        for sgn in (-1.0, 1.0):
            ry_bar = cy + sgn * (H * 0.255)
            for shift in (-W, 0, W):
                px = cx + shift
                dg.polygon([(px, ry_bar - 14), (px + 22, ry_bar), (px, ry_bar + 14), (px - 22, ry_bar)], fill=255)

    # Second pass: edge-on interlocking bar links (odd indices)
    for i in range(1, links, 2):
        cx = (i + 0.5) * step_x
        for shift in (-W, 0, W):
            x0, x1 = cx + shift - step_x * 0.56, cx + shift + step_x * 0.56
            y0, y1 = cy - 34, cy + 34
            dm.rounded_rectangle((x0, y0, x1, y1), radius=30, fill=255)
            db.rounded_rectangle((x0, y0, x1, y1), radius=30, fill=145, outline=245, width=10)
            dg.line(((x0 + 28, cy), (x1 - 28, cy)), fill=255, width=10)

    b_rs = np.asarray(base_l.resize((width, height), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0
    g_crisp = glow_l.resize((width, height), Image.Resampling.LANCZOS)
    g_arr = np.asarray(g_crisp, dtype=np.float32) / 255.0
    g_halo = np.asarray(g_crisp.filter(ImageFilter.GaussianBlur(radius=5.0)), dtype=np.float32) / 255.0
    m_arr = np.asarray(mask_l.resize((width, height), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0

    lum = np.clip(b_rs * 0.65 + g_arr * 0.72 + g_halo * 0.38, 0.0, 1.0)
    alpha = np.clip(m_arr * 0.98 + g_halo * 0.50, 0.0, 1.0)

    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_dragon_scale_energy(width: int = 1024, height: int = 512) -> Image.Image:
    """1024x512 (TileU): overlapping pointed diamond dragon scales & flowing luminous energy-mane ribbon."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    u = xx / width
    v = yy / height

    # Staggered overlapping pointed diamond/chevron armored dragon scales (periodic in U=10)
    cols, rows = 10.0, 6.0
    su = u * cols
    sv = v * rows
    scale_rim = np.zeros_like(u)
    scale_shade = np.zeros_like(u)
    for half_shift in (0.0, 0.5):
        fu = (su + half_shift) % 1.0 - 0.5
        fv = (sv + half_shift) % 1.0 - 0.5
        # Sharp pointed dragon scale diamond-chevron pointing along +U
        d_scale = np.abs(fu) * 1.15 + np.abs(fv) * 1.45 - 0.18 * fu
        inside = d_scale < 0.48
        rim = np.exp(-(((d_scale - 0.45) / 0.042) ** 2))
        ridge = np.exp(-((fv / 0.055) ** 2)) * inside * 0.55
        shade = np.where(inside, np.clip(0.28 + 0.62 * (0.5 - fu) + ridge, 0.0, 1.0), 0.0)
        scale_rim = np.maximum(scale_rim, rim)
        scale_shade = np.maximum(scale_shade, shade)

    # Sweeping luminous energy-mane flow streaks running horizontally
    flow = _fbm_2d(u * 6.0, v * 12.0 + 0.4 * np.sin(u * 4.0 * TAU), octaves=4, seed=773, period_x=6)
    mane = (np.clip(np.sin((v * 14.0 + 1.1 * np.sin(u * 3.0 * TAU) + flow * 2.2) * math.pi), 0.0, 1.0) ** 3.2) * flow
    spine = np.exp(-(((v - 0.5) / 0.07) ** 2)) * (0.65 + 0.45 * flow)
    vert_env = np.clip(np.sin(math.pi * v), 0.0, 1.0) ** 0.72

    lum = np.clip(scale_shade * 0.55 + scale_rim * 0.95 + mane * 0.72 + spine * 0.85, 0.0, 1.0)
    alpha = np.clip((scale_shade * 0.78 + scale_rim * 0.98 + mane * 0.78 + spine * 0.95) * vert_env, 0.0, 1.0)

    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_rift_void_crack(size: int = 1024) -> Image.Image:
    """1024x1024 (Static): jagged dimensional reality-tear crack with pitch-black core & prism edge."""
    rng = np.random.default_rng(881)
    cx = cy = size * 0.5
    core_l = Image.new("L", (size, size), 0)
    rim_l = Image.new("L", (size, size), 0)
    dc = ImageDraw.Draw(core_l)
    dr = ImageDraw.Draw(rim_l)

    # Build jagged vertical diamond rift spine + asymmetric fractured walls
    n_pts = 28
    ys = np.linspace(size * 0.06, size * 0.94, n_pts)
    left_wall: list[tuple[float, float]] = []
    right_wall: list[tuple[float, float]] = []
    for i, y in enumerate(ys):
        t = i / (n_pts - 1)
        envelope = math.sin(t * math.pi) ** 1.15
        spine_x = cx + math.sin(t * math.pi * 2.5) * size * 0.045 + float(rng.normal(0.0, size * 0.012)) * envelope
        half_w = size * (0.145 * envelope * (0.72 + 0.55 * float(rng.random())))
        left_wall.append((spine_x - half_w, float(y)))
        right_wall.append((spine_x + half_w, float(y)))

    poly = left_wall + right_wall[::-1]
    dc.polygon(poly, fill=255)
    dr.polygon(poly, outline=255, width=10)

    # Jagged lightning reality-fracture tendrils branching off the rift edges
    for side_pts, dir_x in ((left_wall, -1.0), (right_wall, 1.0)):
        for idx in range(4, n_pts - 4, 3):
            p0 = side_pts[idx]
            ang = (0.0 if dir_x > 0 else math.pi) + float(rng.uniform(-0.75, 0.75))
            pts = [p0]
            cur = p0
            for _seg in range(4):
                step = size * float(rng.uniform(0.03, 0.065))
                ang += float(rng.uniform(-0.55, 0.55))
                cur = (cur[0] + math.cos(ang) * step, cur[1] + math.sin(ang) * step)
                pts.append(cur)
            dr.line(pts, fill=240, width=5)

    # Floating reality-glass shards near the tear
    for _ in range(18):
        ang = float(rng.uniform(0.0, TAU))
        rad = size * float(rng.uniform(0.14, 0.36))
        sx, sy = cx + math.cos(ang) * rad * 0.65, cy + math.sin(ang) * rad
        sz = size * float(rng.uniform(0.012, 0.028))
        sh_pts = [(sx + math.cos(a) * sz, sy + math.sin(a) * sz * 1.4) for a in (0.2, 1.8, 3.6, 5.1)]
        dc.polygon(sh_pts, fill=230)
        dr.polygon(sh_pts, outline=255, width=3)

    core_arr = np.asarray(core_l.filter(ImageFilter.GaussianBlur(radius=1.2)), dtype=np.float32) / 255.0
    rim_sharp = np.asarray(rim_l.filter(ImageFilter.GaussianBlur(radius=1.5)), dtype=np.float32) / 255.0
    rim_glow = np.asarray(rim_l.filter(ImageFilter.GaussianBlur(radius=10.0)), dtype=np.float32) / 255.0

    # Chromatic prism glow: electric cyan on left half, vibrant magenta-violet on right half, white razor hairline
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    side_mix = np.clip((xx - cx) / (size * 0.22) * 0.5 + 0.5, 0.0, 1.0)
    prism_r = 0.22 * (1.0 - side_mix) + 0.96 * side_mix
    prism_g = 0.92 * (1.0 - side_mix) + 0.26 * side_mix
    prism_b = 1.00 * np.ones_like(side_mix)

    # Pitch-black void interior (RGB ~ 0.02) surrounded by razor glowing prism tear!
    void_mask = np.clip(core_arr - rim_sharp * 0.65, 0.0, 1.0)
    glow = np.clip(rim_sharp * 1.15 + rim_glow * 0.85, 0.0, 1.35)
    hot = np.clip(rim_sharp, 0.0, 1.0)

    r = np.clip(0.02 * void_mask + prism_r * glow + 0.75 * hot, 0.0, 1.0)
    g = np.clip(0.01 * void_mask + prism_g * glow + 0.75 * hot, 0.0, 1.0)
    b = np.clip(0.05 * void_mask + prism_b * glow + 0.75 * hot, 0.0, 1.0)
    alpha = np.clip(np.maximum(core_arr * 0.98, np.clip(glow * 1.15, 0.0, 1.0)), 0.0, 1.0)

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def gen_feather_energy_plume(size: int = 512) -> Image.Image:
    """512x512 (Static): crisp stylized radiant seraph feather plume."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    u = xx / (size - 1)  # 0..1 across
    v = yy / (size - 1)  # 0 tip -> 1 quill base

    # Gentle graceful S-curved feather rachis spine
    spine_x = 0.50 + 0.055 * np.sin((v - 0.15) * math.pi * 1.2)
    dx = u - spine_x
    adx = np.abs(dx)

    # Plume silhouette width tapering smoothly to point at tip (v=0.06) and quill root (v=0.92)
    in_span = np.clip((v - 0.05) / 0.10, 0.0, 1.0) * np.clip((0.92 - v) / 0.12, 0.0, 1.0)
    max_w = 0.26 * (np.maximum(0.0, np.sin(np.clip((v - 0.05) / 0.84, 0.0, 1.0) * math.pi)) ** 0.72)

    # Diagonal feather barb filaments sweeping upward from spine + subtle seraph barb notches
    barb_coord = (v * 44.0 - adx * 58.0)
    barbs = 0.62 + 0.38 * (0.5 + 0.5 * np.sin(barb_coord * math.pi))
    notches = 1.0 - 0.35 * (np.sin(v * 22.0) > 0.82).astype(np.float32) * np.clip(adx / np.maximum(max_w, 0.04) - 0.55, 0.0, 1.0) * 2.2
    plume = np.clip(1.0 - adx / np.maximum(max_w * notches, 0.008), 0.0, 1.0) ** 0.65 * in_span * barbs

    # Radiant luminous central quill shaft (rachis)
    quill_w = 0.014 * (0.4 + 0.8 * v)
    quill = np.exp(-((adx / quill_w) ** 2)) * np.clip((v - 0.06) / 0.05, 0.0, 1.0) * np.clip((0.96 - v) / 0.04, 0.0, 1.0)

    lum = np.clip(plume * 0.88 + quill * 1.25, 0.0, 1.0)
    alpha = np.clip(plume * 0.96 + quill * 1.10, 0.0, 1.0)

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = l_u8
    rgba[..., 1] = l_u8
    rgba[..., 2] = l_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


# ---------------------------------------------------------------------------
# Contact Sheet & Full Pack Bake
# ---------------------------------------------------------------------------

def build_contact_sheet(items: list[tuple[str, Image.Image]], out_path: str, tile: int = 340) -> str:
    cols = 4
    rows = max(1, math.ceil(len(items) / cols))
    pad = 14
    label_h = 28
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
        sq = 20
        for by in range(0, tile, sq):
            for bx in range(0, tile, sq):
                if ((bx // sq) + (by // sq)) % 2 == 0:
                    bg_draw.rectangle((bx, by, bx + sq, by + sq), fill=(21, 24, 36, 255))

        iw, ih = img.size
        scale = min(tile / iw, tile / ih)
        nw, nh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
        resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
        bg.alpha_composite(resized, ((tile - nw) // 2, (tile - nh) // 2))
        sheet.paste(bg.convert("RGB"), (x0, y0))
        draw.rectangle((x0, y0, x0 + tile - 1, y0 + tile - 1), outline=(55, 65, 90), width=1)
        draw.text((x0 + 6, y0 + tile + 6), f"{label} ({iw}x{ih})", fill=(220, 232, 250))

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    sheet.save(out_path)
    return out_path


def bake_archetype_pack(
    out_dir: str = os.path.join("build", "textures"),
    specs_dir: str = os.path.join("assets", "textures"),
    registry_path: str = os.path.join("assets", "effects", "_textures.json"),
    sheet_path: str | None = os.path.join("build", "textures", "archetype_textures_sheet.png"),
    register: bool = True,
) -> dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)

    # 1. 4 Baked Alpha-Erosion 4x4 Dissolve Flipbooks
    d_fire = gen_dissolve_fire_lick_fb(256)
    d_ink = gen_dissolve_ink_shred_fb(256)
    d_smoke = gen_dissolve_smoke_curl_fb(256)
    d_ice = gen_dissolve_ice_shatter_fb(256)

    # 2. 7 High-Contrast Archetype Textures
    claw = gen_claw_rake_streak(1024, 512)
    crystal = gen_crystal_ice_facet(1024)
    hex_grid = gen_hex_shield_grid(1024)
    chain = gen_chain_rune_links(1024, 512)
    dragon = gen_dragon_scale_energy(1024, 512)
    rift = gen_rift_void_crack(1024)
    feather = gen_feather_energy_plume(512)

    items: list[tuple[str, Image.Image, int, str, dict[str, Any]]] = [
        ("dissolve_fire_lick_fb", d_fire, 4, FALLBACK_FIRE, {"frames": 16, "mode": "OneShot"}),
        ("dissolve_ink_shred_fb", d_ink, 4, FALLBACK_SMOKE, {"frames": 16, "mode": "OneShot"}),
        ("dissolve_smoke_curl_fb", d_smoke, 4, FALLBACK_SMOKE, {"frames": 16, "mode": "OneShot"}),
        ("dissolve_ice_shatter_fb", d_ice, 4, FALLBACK_SPARKLES, {"frames": 16, "mode": "OneShot"}),
        ("claw_rake_streak", claw, 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "TileU"}),
        ("crystal_ice_facet", crystal, 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "Static"}),
        ("hex_shield_grid", hex_grid, 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "TileU"}),
        ("chain_rune_links", chain, 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "TileU"}),
        ("dragon_scale_energy", dragon, 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "TileU"}),
        ("rift_void_crack", rift, 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "Static"}),
        ("feather_energy_plume", feather, 1, FALLBACK_SPARKLES, {"frames": 1, "mode": "Static"}),
    ]

    textures_meta: dict[str, dict[str, Any]] = {}
    for key, img, grid, fallback, extra in items:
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
        }

    if register:
        os.makedirs(specs_dir, exist_ok=True)
        for key, info in textures_meta.items():
            recipe_doc = {
                "engine": "fx",
                "recipe": "archetype_textures",
                "generator": "kit/vfx/archetype_textures.py",
                "frames": info["frames"],
                "grid": info["grid"],
                "size": [info["width"], info["height"]],
                "mode": info["mode"],
            }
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

    contact_out = None
    if sheet_path:
        contact_out = build_contact_sheet(
            [(f"{k} ({'4x4' if g == 4 else e['mode']})", im) for k, im, g, _, e in items],
            sheet_path,
        )

    return {
        "schema": 1,
        "status": "pass",
        "summary": f"baked {len(textures_meta)} dissolve & archetype textures ({'registered' if register else 'raw only'})",
        "count": len(textures_meta),
        "contact_sheet": contact_out.replace("\\", "/") if contact_out else None,
        "textures": textures_meta,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="archetype_textures.py")
    parser.add_argument("--out", default=os.path.join("build", "textures"))
    parser.add_argument("--specs", default=os.path.join("assets", "textures"))
    parser.add_argument("--registry", default=os.path.join("assets", "effects", "_textures.json"))
    parser.add_argument("--sheet", default=os.path.join("build", "textures", "archetype_textures_sheet.png"))
    parser.add_argument("--no-register", action="store_true")
    ns = parser.parse_args(argv)

    res = bake_archetype_pack(
        out_dir=ns.out,
        specs_dir=ns.specs,
        registry_path=ns.registry,
        sheet_path=ns.sheet,
        register=not ns.no_register,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
