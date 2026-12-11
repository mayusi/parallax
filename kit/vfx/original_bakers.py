#!/usr/bin/env python3
"""original_bakers.py — Bespoke Non-Elemental Concept Texture & Flipbook Baker for Parallax VFX.

Generates 12 unmistakable, high-contrast, 100% deterministic 1024x1024 straight-RGBA textures
across 6 non-elemental original VFX concepts (max_border_alpha == 0 on all non-tiling sheets
and every flipbook cell border):

  Marionette Threads (2):
    1. marionette_thread_glow    (1024x1024 V-seamless taut crimson-silver metallic thread, L/R alpha=0)
    2. marionette_cross_anchor   (1024x1024 gothic dark-crimson/silver puppeteer crossbar silhouette)

  Void Singularity (2):
    3. void_accretion_streak     (1024x1024 H+V seamless pure-white & deep-ultraviolet warped light streaks)
    4. void_suction_dust_fb      (4x4 @ 256px OneShot ink & white light motes spiraling INWARD to pinpoint)

  Time Fracture (2):
    5. time_clockwork_fracture   (1024x1024 shattered antique ivory-gold Roman clock dial + glass fractures)
    6. time_mirror_glint         (1024x1024 H+V seamless angular mirror-plane reflection streaks)

  Origami Talisman (2):
    7. origami_talisman_paper    (1024x1024 matte cream rice-paper talisman + black calligraphy + red seal)
    8. origami_burn_edge_fb      (4x4 @ 256px OneShot paper talisman singeing inward from corners to ash)

  Cymatic Acoustics (2):
    9. cymatic_chladni_pattern   (1024x1024 true mathematical Chladni standing-wave nodal sand curves)
   10. acoustic_pressure_ring    (1024x1024 ultra-clean concentric translucent air-density ripples)

  Digital Glitch (2):
   11. glitch_rgb_slice_fb       (4x4 @ 256px OneShot hard-edged offset RGB cyan/magenta/white tear bars)
   12. glitch_corrupt_grid       (1024x1024 H+V seamless corrupted pixel-block displacement & VHS tears)

Usage:
    python kit/vfx/original_bakers.py [--out build/textures] [--specs assets/textures]
                                      [--registry assets/effects/_textures.json] [name ...]
"""

import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import distance_transform_edt, gaussian_filter

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import shader_bake as SB  # noqa: E402

DEFAULT_OUT = SB.DEFAULT_OUT
DEFAULT_SPECS = SB.DEFAULT_SPECS
DEFAULT_REGISTRY = SB.DEFAULT_REGISTRY

smoothstep = SB.smoothstep
mix = SB.mix
periodic_fbm = SB.periodic_fbm
curl_field = SB.curl_field
warp_periodic = SB.warp_periodic
to_rgba_u8 = SB.to_rgba_u8
enforce_cell_border_zero = SB.enforce_cell_border_zero
border_alpha_max = SB.border_alpha_max


TEXTURES = {
    "marionette_thread_glow": {
        "concept": "marionette",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "y",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "V-seamless razor-thin taut crimson-silver metallic puppeteer tension thread with harmonic pluck shimmer (L/R alpha=0)",
    },
    "marionette_cross_anchor": {
        "concept": "marionette",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Minimalist gothic dark-crimson and brushed-silver puppeteer crossbar silhouette with tension-knot glints",
    },
    "void_accretion_streak": {
        "concept": "void",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless stark pure-white and deep-ultraviolet warped accretion light streaks across pitch-black negative space",
    },
    "void_suction_dust_fb": {
        "concept": "void",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Stark dark-ink streaks and crisp pure-white light motes spiraling INWARD from outer rim to a single compressed center pinpoint (4x4 OneShot)",
    },
    "time_clockwork_fracture": {
        "concept": "time",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Fractured antique ivory-gold Roman clockwork chapter ring, frozen bent hands, and razor hairline glass spiderweb cracks",
    },
    "time_mirror_glint": {
        "concept": "time",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "H+V seamless angular diagonal mirror-plane specular reflection streaks with cool silver and pale antique-gold glass edges",
    },
    "origami_talisman_paper": {
        "concept": "origami",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Authentic matte cream rice-paper talisman with bold hand-painted sumi-e black calligraphy strokes and crisp vermilion square seal stamp",
    },
    "origami_burn_edge_fb": {
        "concept": "origami",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/fire_main.dds",
        "about": "Matte cream paper talisman singeing cleanly from corners inward with charred dark charcoal and bright vermilion ember lines into ash curls (4x4 OneShot)",
    },
    "cymatic_chladni_pattern": {
        "concept": "cymatics",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "True mathematical Chladni acoustic standing-wave nodal sand curves (cos(n*pi*x)*cos(m*pi*y) - cos(m*pi*x)*cos(n*pi*y) == 0) in crisp silver-white",
    },
    "acoustic_pressure_ring": {
        "concept": "cymatics",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Ultra-clean concentric translucent air-density compression pressure ripples with crisp ice-white refractive sheen and clear interior",
    },
    "glitch_rgb_slice_fb": {
        "concept": "glitch",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Bold hard-edged offset RGB chromatic scanline tear strips (electric cyan, hot magenta, stark white) snapping erratically across frames (4x4 OneShot)",
    },
    "glitch_corrupt_grid": {
        "concept": "glitch",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "H+V seamless corrupted digital pixel-block displacement bands, broken VHS tracking lines, and high-contrast monochrome/cyan/magenta data tears",
    },
}


# =========================================================================== 1-2: MARIONETTE THREADS


def make_marionette_thread_glow(size=1024, seed=1001):
    """1) V-seamless razor-thin taut crimson-silver metallic puppeteer tension thread (L/R alpha=0)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # periodic 0..1 vertically!

    # Ultra-subtle taut harmonic pluck vibration (strictly integer vertical harmonics -> 100% V-seamless!)
    pluck = 0.0022 * np.sin(2.0 * math.pi * v * 3.0) + 0.0011 * np.cos(2.0 * math.pi * v * 7.0 + 0.6)
    du = np.abs(u - 0.5 - pluck)

    # Metallic specular shimmer beads traveling smoothly along the taut silk-wire thread
    shimmer = 0.55 + 0.45 * (0.60 * np.sin(2.0 * math.pi * v * 5.0 + 0.3) + 0.40 * np.cos(2.0 * math.pi * v * 11.0))
    shimmer = np.clip(shimmer, 0.0, 1.0)

    # Razor-thin taut core (~0.006 width = ~6px out of 1024!) + tight metallic crimson sheath + tiny air-glint halo
    core_wire = np.exp(-((du / 0.0038) ** 2.4))
    sheath = np.exp(-((du / 0.0115) ** 1.9)) * 0.72
    tension_glint = np.exp(-((du / 0.026) ** 1.6)) * (0.24 * shimmer)
    # Zero alpha well outside du > 0.12 so left/right borders are strictly 0!
    lr_fade = 1.0 - smoothstep(0.06, 0.14, du)
    alpha = np.clip(np.maximum.reduce([core_wire, sheath, tension_glint]) * lr_fade, 0.0, 1.0)
    alpha[:, :16] = 0.0
    alpha[:, -16:] = 0.0

    col_crimson = np.array([186.0, 18.0, 42.0]) / 255.0
    col_scarlet = np.array([242.0, 64.0, 86.0]) / 255.0
    col_silver = np.array([242.0, 245.0, 252.0]) / 255.0

    rgb = mix(col_crimson[None, None, :], col_scarlet[None, None, :], np.clip((sheath * 0.8 + tension_glint)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_silver[None, None, :], np.clip((core_wire * (0.68 + 0.32 * shimmer))[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


def make_marionette_cross_anchor(size=1024, seed=1002):
    """2) Minimalist gothic dark-crimson/silver puppeteer crossbar silhouette w/ tension-knot glints."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5

    # Two slender sculpted gothic crossbars rotated +-34 deg (classic puppeteer control cross!)
    bar_mask = np.zeros((n, n), dtype=np.float64)
    bevel_hi = np.zeros((n, n), dtype=np.float64)
    silver_band = np.zeros((n, n), dtype=np.float64)
    knots = np.zeros((n, n), dtype=np.float64)

    for ang_deg, half_len in ((32.0, 0.38), (-58.0, 0.34)):
        ang = math.radians(ang_deg)
        ca, sa = math.cos(ang), math.sin(ang)
        s = u * ca + v * sa      # along bar
        p = -u * sa + v * ca     # across bar
        # Slender gothic tapered bar with pointed architectural finials & pinched center
        sn = np.abs(s) / half_len
        w_bar = 0.022 * (1.0 - 0.25 * sn) * (1.0 + 0.38 * np.exp(-(((sn - 0.88) / 0.07) ** 2))) * (1.0 - smoothstep(0.92, 1.02, sn))
        in_bar = (sn <= 1.02) & (np.abs(p) <= w_bar)
        # Smooth crisp anti-aliased edge
        edge = np.clip(1.0 - (np.abs(p) - w_bar) / 0.0035, 0.0, 1.0) * (1.0 - smoothstep(0.98, 1.015, sn))
        # Raised center chamfer ridge along each bar
        ridge = np.clip(1.0 - np.abs(p) / np.maximum(w_bar, 0.005), 0.0, 1.0) * edge
        # Brushed-silver metallic hardware ferrules near string eyelets (sn ~ 0.78) and center hub (sn < 0.14)
        ferrule = (np.exp(-(((sn - 0.78) / 0.032) ** 4)) + np.exp(-((sn / 0.13) ** 4))) * edge

        bar_mask = np.maximum(bar_mask, edge)
        bevel_hi = np.maximum(bevel_hi, ridge)
        silver_band = np.maximum(silver_band, ferrule)

        # Tiny glowing crimson-silver tension-knot glints at both eyelet ends!
        for sign in (-1.0, 1.0):
            kx = sign * half_len * 0.78 * ca
            ky = sign * half_len * 0.78 * sa
            kd = np.sqrt((u - kx) ** 2 + (v - ky) ** 2)
            # Crisp tiny 4-point metallic glint star
            glint = np.exp(-((kd / 0.015) ** 2)) + 0.65 * np.exp(-((np.abs(u - kx) / 0.0035) ** 2)) * np.exp(-((np.abs(v - ky) / 0.038) ** 1.4)) + 0.65 * np.exp(-((np.abs(v - ky) / 0.0035) ** 2)) * np.exp(-((np.abs(u - kx) / 0.038) ** 1.4))
            knots = np.maximum(knots, glint)

    # Center gothic diamond clasp + small hanging ring
    d_hub = np.abs(u) + np.abs(v)
    hub = 1.0 - smoothstep(0.052, 0.058, d_hub)
    hub_rim = np.exp(-(((d_hub - 0.054) / 0.005) ** 2))

    alpha = np.clip(np.maximum.reduce([bar_mask, hub, knots * 0.92]), 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_ebony = np.array([28.0, 10.0, 18.0]) / 255.0
    col_crimson = np.array([136.0, 18.0, 38.0]) / 255.0
    col_silver = np.array([218.0, 224.0, 236.0]) / 255.0
    col_glint = np.array([255.0, 238.0, 242.0]) / 255.0

    rgb = mix(col_ebony[None, None, :], col_crimson[None, None, :], np.clip((bevel_hi * 0.85)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_silver[None, None, :], np.clip((silver_band * 0.88 + hub_rim * 0.92)[..., None], 0.0, 1.0))
    rgb = np.clip(rgb + col_glint[None, None, :] * (knots * 0.85)[..., None], 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 3-4: VOID SINGULARITY


def make_void_accretion_streak(size=1024, seed=1003):
    """3) H+V seamless stark pure-white & deep-ultraviolet warped accretion streaks across pitch-black void."""
    n = size
    vx, vy = curl_field(n, 3.0, seed + 1)
    # Razor-thin horizontal relativistic shear streams along U (`aspect_x < aspect_y`)!
    s_lo = periodic_fbm(n, [(6.0, 1.0), (14.0, 0.55), (28.0, 0.25)], seed + 2, aspect_x=0.18, aspect_y=2.20)
    s_hi = periodic_fbm(n, [(12.0, 1.0), (28.0, 0.50)], seed + 3, aspect_x=0.22, aspect_y=2.40)
    gap_f = periodic_fbm(n, [(3.5, 1.0), (8.0, 0.50)], seed + 4, aspect_x=0.35, aspect_y=1.60)

    # Strong relativistic warp shear
    w_lo = warp_periodic(s_lo, vx * 34.0, vy * 12.0)
    w_hi = warp_periodic(s_hi, vx * 24.0, vy * 9.0)
    w_gap = warp_periodic(gap_f, vx * 20.0, vy * 10.0)

    # Razor-thin high-contrast monochromatic filaments (sharp power -> hairline lensing streaks!)
    fil1 = np.clip(1.0 - np.abs(2.0 * w_lo - 1.0), 0.0, 1.0) ** 4.2
    fil2 = np.clip(1.0 - np.abs(2.0 * w_hi - 1.0), 0.0, 1.0) ** 3.8
    # Narrow ultraviolet chromatic fringe hugging the edges of the razor-white filaments!
    uv_fringe = np.clip(1.0 - np.abs(2.0 * w_lo - 1.0), 0.0, 1.0) ** 1.9 - fil1
    uv_fringe = np.clip(uv_fringe, 0.0, 1.0)

    gap_mask = smoothstep(0.28, 0.70, w_gap)
    white_core = np.clip((fil1 + 0.65 * fil2) * (0.25 + 0.75 * gap_mask), 0.0, 1.0)
    # Dark void body bands interspersed with wide transparent negative-space gaps
    dark_band = smoothstep(0.32, 0.72, w_lo) * (1.0 - gap_mask * 0.75) * 0.52

    alpha = np.clip(np.maximum.reduce([dark_band, uv_fringe * 0.55 * gap_mask, white_core * 1.0]), 0.0, 1.0)

    col_void = np.array([5.0, 3.0, 10.0]) / 255.0
    col_uv = np.array([106.0, 38.0, 245.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    rgb = mix(col_void[None, None, :], col_uv[None, None, :], np.clip((uv_fringe * 1.15)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip((white_core * 1.18)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


def make_void_suction_dust_fb(cell=256, grid=4, seed=1004):
    """4) 4x4 @ 256px OneShot: Stark dark-ink & pure-white light motes spiraling INWARD to a compressed pinpoint."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)

    # 56 particles (mix of stark pitch-black ink filaments & razor pure-white light motes) spiraling INWARD!
    rng = np.random.default_rng(seed + 7)
    n_p = 56
    p_a0 = np.linspace(0.0, 2.0 * math.pi, n_p, endpoint=False) + rng.uniform(-0.16, 0.16, size=n_p)
    p_r0 = rng.uniform(0.32, 0.44, size=n_p)
    p_spin = rng.uniform(2.3, 3.5, size=n_p)
    p_w = rng.uniform(0.0045, 0.0095, size=n_p)
    p_is_white = (np.arange(n_p) % 2 == 0)
    # Negative start offsets ensure frame 0 already shows dramatic outer-rim inward suction streaks!
    p_t0 = rng.uniform(-0.16, 0.06, size=n_p)

    col_ink = np.array([6.0, 3.0, 12.0]) / 255.0
    col_uv = np.array([124.0, 58.0, 255.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_white, (n, n, 3)).copy()
        else:
            ink_a = np.zeros((n, n), dtype=np.float64)
            white_a = np.zeros((n, n), dtype=np.float64)
            uv_a = np.zeros((n, n), dtype=np.float64)

            for i in range(n_p):
                if frac < p_t0[i]:
                    continue
                # Accelerating gravitational collapse INWARD: r(t) = r0 * (1 - lt^1.38) -> compressed center pinpoint!
                life = min(1.0, (frac - p_t0[i]) / max(0.92 - p_t0[i], 0.25))
                if life >= 0.99:
                    continue
                # Continuous 20-tap smooth curved spiral wake trailing BEHIND (at slightly earlier, larger radius!)
                fade_in = smoothstep(0.0, 0.12, life)
                fade_out = 1.0 - smoothstep(0.86, 1.0, life)
                n_taps = 20
                for tap in range(n_taps):
                    tf = tap / float(n_taps - 1)
                    lt = max(0.0, life - tf * 0.18)
                    r_t = p_r0[i] * max(0.010, (1.0 - (lt ** 1.38)) * 0.98)
                    a_t = p_a0[i] + p_spin[i] * (lt ** 1.25)
                    cx = math.cos(a_t) * r_t
                    cy = math.sin(a_t) * r_t
                    wt = ((1.0 - tf) ** 1.25) * fade_in * fade_out
                    rad = p_w[i] * (0.42 + 0.72 * (1.0 - tf)) * (0.42 + 0.58 * (r_t / p_r0[i]))
                    d2 = (u - cx) ** 2 + (v - cy) ** 2
                    spot = np.exp(-d2 / max(2.0 * rad * rad, 1e-6)) * wt
                    if p_is_white[i]:
                        white_a = np.maximum(white_a, spot)
                        uv_a = np.maximum(uv_a, np.exp(-d2 / max(2.0 * (rad * 2.2) ** 2, 1e-6)) * wt * 0.42)
                    else:
                        ink_a = np.maximum(ink_a, spot * 0.96)

            # Compressed gravitational pinpoint flash intensifying right before final collapse (frames 9..14)!
            pin_r = 0.045 * (1.0 - 0.68 * frac) + 0.008
            pin_core = np.exp(-((rr / pin_r) ** 2)) * smoothstep(0.30, 0.72, frac) * (1.0 - smoothstep(0.88, 1.0, frac))
            pin_ring = np.exp(-(((rr - pin_r * 1.45) / 0.008) ** 2)) * smoothstep(0.25, 0.65, frac) * (1.0 - smoothstep(0.85, 1.0, frac))

            alpha = np.clip(np.maximum.reduce([ink_a, uv_a, white_a, pin_core, pin_ring]), 0.0, 1.0)
            alpha *= 1.0 - smoothstep(0.39, 0.46, rr)
            alpha = enforce_cell_border_zero(alpha, pad=5)

            # High-contrast stark ink strands + razor white light motes + thin UV fringe
            rgb = mix(col_ink[None, None, :], col_uv[None, None, :], np.clip((uv_a * 1.2 + pin_ring * 0.65)[..., None], 0.0, 1.0))
            rgb = mix(rgb, col_white[None, None, :], np.clip((white_a * 1.25 + pin_core * 1.2 + pin_ring * 0.9)[..., None], 0.0, 1.0))

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


# =========================================================================== 5-6: TIME FRACTURE


def make_time_clockwork_fracture(size=1024, seed=1005):
    """5) Fractured antique ivory-gold Roman clock dial & asymmetric razor hairline glass spiderweb cracks."""
    n = size
    # Draw crisp high-resolution shattered antique timepiece with PIL at 1024x1024!
    dial_a = Image.new("L", (n, n), 0)
    dial_gold = Image.new("L", (n, n), 0)
    crack_img = Image.new("L", (n, n), 0)
    pen_a = ImageDraw.Draw(dial_a)
    pen_g = ImageDraw.Draw(dial_gold)
    pen_c = ImageDraw.Draw(crack_img)

    cx0, cy0 = n * 0.5, n * 0.5
    # 5 shattered, slightly displaced arc wedges of the antique clock chapter ring (REAL BROKEN TIMEPIECE!)
    wedges = [
        # (start_deg, end_deg, dx_px, dy_px, dr_px)
        (-15, 62, 10, -8, 6),
        (72, 138, 14, 12, -4),
        (148, 218, -12, 14, 8),
        (228, 294, -14, -10, -5),
        (304, 338, 6, -16, 4),
    ]

    def draw_arc_polyline(pen, ox, oy, r, a0_deg, a1_deg, width, val):
        steps = max(8, int(abs(a1_deg - a0_deg) / 2.5))
        pts = [
            (ox + math.cos(math.radians(a0_deg + (a1_deg - a0_deg) * i / steps)) * r,
             oy + math.sin(math.radians(a0_deg + (a1_deg - a0_deg) * i / steps)) * r)
            for i in range(steps + 1)
        ]
        for i in range(len(pts) - 1):
            pen.line([pts[i], pts[i + 1]], fill=val, width=width)

    def draw_roman_stroke(pen, ox, oy, r_mid, ang_deg, h_idx, val):
        # Clean crisp architectural Roman numeral strokes (I, II, III, IV, V, VI, VII, VIII, IX, X, XI, XII)
        glyphs = {
            0: "XII", 1: "I", 2: "II", 3: "III", 4: "IV", 5: "V",
            6: "VI", 7: "VII", 8: "VIII", 9: "IX", 10: "X", 11: "XI",
        }
        g = glyphs[h_idx % 12]
        rad = math.radians(ang_deg)
        # Local radial (outward) and tangential vectors
        rx, ry = math.cos(rad), math.sin(rad)
        tx, ty = -ry, rx
        hx = ox + rx * r_mid
        hy = oy + ry * r_mid
        char_h = 28.0
        char_w = 12.5
        spacing = 14.5
        total_w = (len(g) - 1) * spacing
        for ci, ch in enumerate(g):
            off_t = -total_w * 0.5 + ci * spacing
            px = hx + tx * off_t
            py = hy + ty * off_t
            top = (px + rx * char_h * 0.5, py + ry * char_h * 0.5)
            bot = (px - rx * char_h * 0.5, py - ry * char_h * 0.5)
            tl = (top[0] - tx * char_w * 0.45, top[1] - ty * char_w * 0.45)
            tr = (top[0] + tx * char_w * 0.45, top[1] + ty * char_w * 0.45)
            bl = (bot[0] - tx * char_w * 0.45, bot[1] - ty * char_w * 0.45)
            br = (bot[0] + tx * char_w * 0.45, bot[1] + ty * char_w * 0.45)
            if ch == "I":
                pen.line([top, bot], fill=val, width=4)
                pen.line([tl, tr], fill=val, width=2)
                pen.line([bl, br], fill=val, width=2)
            elif ch == "V":
                pen.line([tl, bot], fill=val, width=4)
                pen.line([tr, bot], fill=val, width=4)
            elif ch == "X":
                pen.line([tl, br], fill=val, width=4)
                pen.line([tr, bl], fill=val, width=4)

    for a0, a1, dx, dy, dr in wedges:
        ox, oy = cx0 + dx, cy0 + dy
        r_out = 392.0 + dr
        r_in = 308.0 + dr
        # Outer & inner antique bezel rings
        draw_arc_polyline(pen_a, ox, oy, r_out, a0, a1, 8, 255)
        draw_arc_polyline(pen_g, ox, oy, r_out, a0, a1, 8, 235)
        draw_arc_polyline(pen_a, ox, oy, r_in, a0, a1, 5, 235)
        draw_arc_polyline(pen_g, ox, oy, r_in, a0, a1, 5, 220)
        # Minute ticks every 6 deg & Roman hour numerals every 30 deg (aligned to true 6-deg grid!)
        deg_start = ((a0 + 3 + 5) // 6) * 6
        for deg in range(deg_start, a1 - 2, 6):
            rad = math.radians(deg)
            is_hr = (deg % 30 == 0)
            p0 = (ox + math.cos(rad) * (r_out - (18 if is_hr else 10)), oy + math.sin(rad) * (r_out - (18 if is_hr else 10)))
            p1 = (ox + math.cos(rad) * r_out, oy + math.sin(rad) * r_out)
            pen_a.line([p0, p1], fill=235 if is_hr else 175, width=4 if is_hr else 2)
            pen_g.line([p0, p1], fill=225 if is_hr else 165, width=4 if is_hr else 2)
            if is_hr:
                # 12 o'clock is at -90 deg (270 deg)
                h_idx = ((deg + 90) // 30) % 12
                draw_roman_stroke(pen_a, ox, oy, (r_out + r_in) * 0.5 - 2.0, deg, h_idx, 250)
                draw_roman_stroke(pen_g, ox, oy, (r_out + r_in) * 0.5 - 2.0, deg, h_idx, 255)

    # Two antique sculpted clock hands frozen slightly broken off-axis (11:58!)
    for ang_deg, h_len, h_w, off_x, off_y in ((-98.0, 295.0, 7, 4, -4), (-128.0, 205.0, 11, -3, 3)):
        rad = math.radians(ang_deg)
        rx, ry = math.cos(rad), math.sin(rad)
        tx, ty = -ry, rx
        ox, oy = cx0 + off_x, cy0 + off_y
        tip = (ox + rx * h_len, oy + ry * h_len)
        tail = (ox - rx * 42.0, oy - ry * 42.0)
        left = (ox + rx * 28.0 - tx * h_w, oy + ry * 28.0 - ty * h_w)
        right = (ox + rx * 28.0 + tx * h_w, oy + ry * 28.0 + ty * h_w)
        pen_a.polygon([tail, left, tip, right], fill=255)
        pen_g.polygon([tail, left, tip, right], fill=245)
    # Central cracked brass arbor pivot
    pen_a.ellipse([cx0 - 18, cy0 - 18, cx0 + 18, cy0 + 18], fill=255)
    pen_g.ellipse([cx0 - 14, cy0 - 14, cx0 + 14, cy0 + 14], fill=255)

    # Asymmetric razor hairline glass spiderweb fractures radiating from an off-center shatter point (0.56, 0.44)!
    rng = np.random.default_rng(seed + 19)
    fx0, fy0 = n * 0.55, n * 0.45
    ray_angs = np.linspace(0.0, 2.0 * math.pi, 13, endpoint=False) + rng.uniform(-0.16, 0.16, size=13)
    ray_pts_all = []
    for a0 in ray_angs:
        max_l = rng.uniform(220.0, 415.0)
        steps = 10
        ca = a0
        pts = [(fx0, fy0)]
        for s_i in range(1, steps + 1):
            ca += rng.uniform(-0.08, 0.08)
            rad = max_l * (s_i / float(steps))
            px, py = fx0 + math.cos(ca) * rad, fy0 + math.sin(ca) * rad
            if math.hypot(px - cx0, py - cy0) > 455.0:
                break
            pts.append((px, py))
        ray_pts_all.append(pts)
        for j in range(len(pts) - 1):
            pen_c.line([pts[j], pts[j + 1]], fill=255, width=max(1, int(round(4.0 * (1.0 - j / float(steps))))))
    # Concentric glass spiderweb fracture cross-links between adjacent rays!
    for ring_i in (2, 4, 6):
        for r_idx in range(len(ray_pts_all)):
            p_a = ray_pts_all[r_idx]
            p_b = ray_pts_all[(r_idx + 1) % len(ray_pts_all)]
            if len(p_a) > ring_i and len(p_b) > ring_i and rng.random() < 0.72:
                pen_c.line([p_a[ring_i], p_b[ring_i]], fill=210, width=2)

    da = np.asarray(dial_a, dtype=np.float64) / 255.0
    dg = np.asarray(dial_gold, dtype=np.float64) / 255.0
    cr = np.asarray(crack_img, dtype=np.float64) / 255.0

    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    rr = np.sqrt(((xx + 0.5) / n - 0.5) ** 2 + ((yy + 0.5) / n - 0.5) ** 2)
    # Soft subtle antique ivory-glass sheen under the shattered dial
    glass_glow = (gaussian_filter(cr, 3.5) * 0.55 + gaussian_filter(da, 4.0) * 0.25) * (1.0 - smoothstep(0.40, 0.47, rr))

    alpha = np.clip(np.maximum.reduce([da * 0.96, cr * 0.95, glass_glow]), 0.0, 1.0)
    alpha *= 1.0 - smoothstep(0.43, 0.475, rr)
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_bronze = np.array([178.0, 134.0, 68.0]) / 255.0
    col_ivory = np.array([248.0, 236.0, 206.0]) / 255.0
    col_glass = np.array([228.0, 244.0, 255.0]) / 255.0

    rgb = mix(col_bronze[None, None, :], col_ivory[None, None, :], np.clip((dg * 0.85)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_glass[None, None, :], np.clip((cr * 0.92 + gaussian_filter(cr, 2.0) * 0.45)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


def make_time_mirror_glint(size=1024, seed=1006):
    """6) H+V seamless angular diagonal mirror-plane specular streaks + silver-gold prismatic edges."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n

    # 100% periodic diagonal mirror sheen bands (`u + v` wraps seamlessly on torus [0,1]^2!)
    diag = (u + v) % 1.0
    # Crisp angular reflection bands
    band1 = np.exp(-(((np.abs(diag - 0.22) % 1.0) / 0.032) ** 2))
    band2 = np.exp(-(((np.abs(diag - 0.64) % 1.0) / 0.055) ** 2)) * 0.72
    hairline1 = np.exp(-(((np.abs(diag - 0.255) % 1.0) / 0.008) ** 2))
    hairline2 = np.exp(-(((np.abs(diag - 0.82) % 1.0) / 0.011) ** 2)) * 0.85

    # Sharp faceted mirror-glass bevel creases via periodic Worley
    _, w_edge = SB.periodic_worley(n, 28, seed + 2)
    bevel = np.exp(-((w_edge / 0.06) ** 1.8)) * 0.85
    subtle_tex = periodic_fbm(n, [(6.0, 1.0), (14.0, 0.5)], seed + 3)

    glint = np.clip(band1 + band2 + hairline1 + hairline2 + bevel * 0.75, 0.0, 1.0)
    alpha = np.clip(0.28 + 0.14 * subtle_tex + 0.68 * glint, 0.0, 0.96)

    col_mirror = np.array([42.0, 52.0, 68.0]) / 255.0
    col_silver = np.array([218.0, 228.0, 242.0]) / 255.0
    col_gold = np.array([246.0, 224.0, 174.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    rgb = mix(col_mirror[None, None, :], col_silver[None, None, :], np.clip((0.35 + 0.65 * glint)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_gold[None, None, :], np.clip((bevel * 0.58 + hairline2 * 0.55)[..., None], 0.0, 1.0))
    rgb = np.clip(rgb + col_white[None, None, :] * ((band1 * 0.75 + hairline1 * 0.85)[..., None]), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 7-8: ORIGAMI TALISMAN


def _render_talisman_card(n, seed=1007):
    """Shared matte cream rice-paper talisman generator returning (rgb[n,n,3], alpha[n,n]) in [0,1]."""
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n

    # Organic mulberry rice-paper fibers (100% matte physical paper!)
    fiber_lo = periodic_fbm(n, [(8.0, 1.0), (22.0, 0.6), (52.0, 0.35)], seed + 1)
    fiber_strands = periodic_fbm(n, [(16.0, 1.0), (38.0, 0.5)], seed + 2, aspect_x=0.45, aspect_y=1.8)
    paper_tex = 0.72 * fiber_lo + 0.28 * fiber_strands

    # Rectangular ofuda talisman card proportions (u in [0.23, 0.77], v in [0.07, 0.93]) with slight natural deckled fiber edge!
    deckle = 0.0055 * (fiber_lo - 0.5)
    left_d = u - (0.235 + deckle)
    right_d = (0.765 + deckle) - u
    top_d = v - (0.075 + deckle)
    bot_d = (0.925 + deckle) - v
    edge_d = np.minimum(np.minimum(left_d, right_d), np.minimum(top_d, bot_d))
    card_a = smoothstep(-0.002, 0.004, edge_d)

    # Hand-painted sumi-e black calligraphic strokes + crimson vermilion square seal drawn cleanly on PIL!
    ink_img = Image.new("L", (n, n), 0)
    seal_img = Image.new("L", (n, n), 0)
    pen_k = ImageDraw.Draw(ink_img)
    pen_r = ImageDraw.Draw(seal_img)

    # Subtle outer double ink frame inside the paper margin
    m_x0, m_x1 = int(0.285 * n), int(0.715 * n)
    m_y0, m_y1 = int(0.115 * n), int(0.885 * n)
    pen_k.rectangle([m_x0, m_y0, m_x1, m_y1], outline=215, width=max(2, int(0.007 * n)))
    pen_k.rectangle([m_x0 + int(0.016 * n), m_y0 + int(0.016 * n), m_x1 - int(0.016 * n), m_y1 - int(0.016 * n)], outline=185, width=max(1, int(0.003 * n)))

    # Bold original geometric sumi-e brush calligraphy column down center (tapered expressive strokes!)
    def brush_stroke(pts_norm, w_start, w_end):
        for i in range(len(pts_norm) - 1):
            x0, y0 = pts_norm[i][0] * n, pts_norm[i][1] * n
            x1, y1 = pts_norm[i + 1][0] * n, pts_norm[i + 1][1] * n
            steps = 12
            for s in range(steps):
                t0, t1 = s / float(steps), (s + 1) / float(steps)
                frac = (i + t0) / max(len(pts_norm) - 1, 1)
                w = max(2, int(round((w_start * (1.0 - frac) + w_end * frac) * n)))
                pen_k.line([(x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0), (x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1)], fill=245, width=w)

    # Top crown crest stroke + vertical spine + bold sweeping abstract calligraphy flourishes
    brush_stroke([(0.36, 0.20), (0.50, 0.18), (0.64, 0.21)], 0.022, 0.014)
    brush_stroke([(0.50, 0.16), (0.495, 0.42), (0.505, 0.67)], 0.026, 0.018)
    brush_stroke([(0.35, 0.29), (0.50, 0.27), (0.63, 0.29), (0.58, 0.37), (0.38, 0.38)], 0.018, 0.012)
    brush_stroke([(0.37, 0.47), (0.62, 0.44)], 0.024, 0.014)
    brush_stroke([(0.49, 0.46), (0.36, 0.60)], 0.020, 0.007)
    brush_stroke([(0.51, 0.47), (0.64, 0.61)], 0.020, 0.008)
    brush_stroke([(0.40, 0.65), (0.50, 0.62), (0.60, 0.66)], 0.016, 0.010)

    # Crisp vermilion red square hanko seal stamp at bottom center (u in 0.42..0.58, v in 0.72..0.84)
    sx0, sy0, sx1, sy1 = int(0.425 * n), int(0.735 * n), int(0.575 * n), int(0.845 * n)
    pen_r.rectangle([sx0, sy0, sx1, sy1], outline=245, width=max(3, int(0.010 * n)))
    # Carved interior seal lines
    mid_x, mid_y = (sx0 + sx1) // 2, (sy0 + sy1) // 2
    pen_r.line([(mid_x, sy0 + int(0.012 * n)), (mid_x, sy1 - int(0.012 * n))], fill=235, width=max(2, int(0.006 * n)))
    pen_r.line([(sx0 + int(0.014 * n), mid_y), (sx1 - int(0.014 * n), mid_y)], fill=235, width=max(2, int(0.006 * n)))
    pen_r.rectangle([sx0 + int(0.026 * n), sy0 + int(0.022 * n), sx1 - int(0.026 * n), sy1 - int(0.022 * n)], outline=220, width=max(2, int(0.005 * n)))

    ink = (np.asarray(ink_img, dtype=np.float64) / 255.0) * (0.76 + 0.24 * paper_tex)
    seal = (np.asarray(seal_img, dtype=np.float64) / 255.0) * (0.78 + 0.22 * paper_tex)

    # Matte cream rice-paper color (#f3ebd8) with warm aged deckle rim tint
    col_cream = np.array([243.0, 235.0, 216.0]) / 255.0
    col_aged = np.array([224.0, 210.0, 184.0]) / 255.0
    col_sumi = np.array([22.0, 20.0, 20.0]) / 255.0
    col_vermilion = np.array([202.0, 34.0, 28.0]) / 255.0

    rim_age = 1.0 - smoothstep(0.0, 0.045, edge_d)
    rgb = mix(col_cream[None, None, :], col_aged[None, None, :], np.clip((0.28 * (1.0 - paper_tex) + 0.55 * rim_age)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_sumi[None, None, :], np.clip(ink[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_vermilion[None, None, :], np.clip(seal[..., None], 0.0, 1.0))
    card_a = enforce_cell_border_zero(card_a, pad=max(4, n // 64))
    return rgb, card_a


def make_origami_talisman_paper(size=1024, seed=1007):
    """7) Authentic matte cream rice-paper talisman + bold black calligraphy + vermilion square seal."""
    rgb, alpha = _render_talisman_card(size, seed=seed)
    return to_rgba_u8(rgb, alpha)


def make_origami_burn_edge_fb(cell=256, grid=4, seed=1008):
    """8) 4x4 @ 256px OneShot: Matte cream paper talisman singeing inward from corners with charcoal + ember front to ash."""
    n = cell
    frames = grid * grid
    paper_rgb, paper_a = _render_talisman_card(n, seed=seed)

    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n

    # Distance from nearest of the 4 paper corners (low at corners -> corners ignite FIRST and burn inward!)
    vx, vy = curl_field(n, 4.0, seed + 1)
    nz = warp_periodic(periodic_fbm(n, [(4.5, 1.0), (11.0, 0.6), (24.0, 0.3)], seed + 2), vx * 10.0, vy * 10.0)
    # Center-distance inverted so corners = 0.0, center = 1.0
    dx_n = (u - 0.5) / 0.27
    dy_n = (v - 0.5) / 0.43
    corner_inward = 1.0 - np.clip(np.sqrt(dx_n * dx_n + dy_n * dy_n) / 1.42, 0.0, 1.0)
    raw_burn = 0.56 * corner_inward + 0.44 * nz
    covered = paper_a > 0.15
    lo_b, hi_b = float(np.percentile(raw_burn[covered], 1.5)), float(np.percentile(raw_burn[covered], 99.0))
    burn_field = np.clip((raw_burn - lo_b) / max(hi_b - lo_b, 1e-6), 0.0, 1.0)

    # Pre-seed 16 floating curling dark ash flecks drifting upward off the burning edges in frames 6..14!
    rng = np.random.default_rng(seed + 23)
    n_ash = 16
    ash_x0 = rng.uniform(0.28, 0.72, size=n_ash)
    ash_y0 = rng.uniform(0.22, 0.78, size=n_ash)
    ash_vx = rng.uniform(-0.14, 0.14, size=n_ash)
    ash_vy = rng.uniform(-0.28, -0.10, size=n_ash)
    ash_t0 = rng.uniform(0.32, 0.62, size=n_ash)

    col_char = np.array([26.0, 20.0, 18.0]) / 255.0
    col_ember = np.array([255.0, 74.0, 20.0]) / 255.0
    col_hot = np.array([255.0, 208.0, 92.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_char, (n, n, 3)).copy()
        else:
            th = -0.05 + (frac ** 0.95) * 1.06
            dist = burn_field - th
            keep = smoothstep(0.0, 0.038, dist)
            # Razor-sharp dark charred charcoal rim (dist in 0.04..0.14) + blazing vermilion ember line right at cut (dist in 0..0.055)!
            char_band = smoothstep(0.02, 0.06, dist) * (1.0 - smoothstep(0.08, 0.17, dist)) * (1.0 if k > 0 else 0.0)
            ember_band = np.exp(-(((dist - 0.026) / 0.022) ** 2)) * (1.0 if k > 0 else 0.0)
            hot_tip = np.exp(-(((dist - 0.020) / 0.010) ** 2)) * (1.0 if k > 0 else 0.0)

            rgb = mix(paper_rgb, col_char[None, None, :], np.clip(char_band * 0.94, 0.0, 1.0)[..., None])
            rgb = mix(rgb, col_ember[None, None, :], np.clip(ember_band * 0.96, 0.0, 1.0)[..., None])
            rgb = np.clip(rgb + col_hot[None, None, :] * (hot_tip * 0.85)[..., None], 0.0, 1.0)
            alpha = np.clip(paper_a * keep, 0.0, 1.0)

            # Floating curling dark ash flakes with tiny dying ember glow in frames 5..14
            ash_a = np.zeros((n, n), dtype=np.float64)
            for i in range(n_ash):
                if frac < ash_t0[i]:
                    continue
                life = (frac - ash_t0[i]) / max(0.97 - ash_t0[i], 0.15)
                if life >= 1.0:
                    continue
                ax = ash_x0[i] + ash_vx[i] * life + 0.03 * math.sin(life * 7.0 + i)
                ay = ash_y0[i] + ash_vy[i] * life
                if not (0.08 < ax < 0.92 and 0.08 < ay < 0.92):
                    continue
                dx = (u - ax)
                dy = (v - ay)
                ang = life * 3.5 + i
                lx = dx * math.cos(ang) + dy * math.sin(ang)
                ly = -dx * math.sin(ang) + dy * math.cos(ang)
                # Curved tiny ash curl flake
                fl = (1.0 - smoothstep(0.012, 0.020, np.sqrt((lx / 1.4) ** 2 + (ly / 0.55) ** 2))) * (1.0 - life ** 1.6)
                ash_a = np.maximum(ash_a, fl * 0.88)
            if ash_a.any():
                rgb = mix(rgb, col_char[None, None, :], (ash_a * (1.0 - alpha))[..., None])
                alpha = np.maximum(alpha, ash_a)

            alpha = enforce_cell_border_zero(alpha, pad=5)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


# =========================================================================== 9-10: CYMATIC ACOUSTICS


def make_cymatic_chladni_pattern(size=1024, seed=1009):
    """9) True mathematical Chladni acoustic standing-wave nodal pattern in fine crisp silver-white sand curves."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    # Normalized resonant plate coordinates in [-1, 1]^2
    x = ((xx + 0.5) / n - 0.5) * 2.15
    y = ((yy + 0.5) / n - 0.5) * 2.15
    r = np.sqrt(x * x + y * y)

    # Exact Chladni square-plate eigenmode: cos(n*pi*x)*cos(m*pi*y) - cos(m*pi*x)*cos(n*pi*y) == 0!
    # Mode (3, 7) gives unmistakable intricate acoustic nodal curves (ZERO fantasy runes!)
    z1 = np.cos(3.0 * math.pi * x * 0.52) * np.cos(7.0 * math.pi * y * 0.52) - np.cos(7.0 * math.pi * x * 0.52) * np.cos(3.0 * math.pi * y * 0.52)
    # Subtle second overtone mode (2, 5) for harmonic depth
    z2 = np.cos(2.0 * math.pi * x * 0.52) * np.cos(5.0 * math.pi * y * 0.52) - np.cos(5.0 * math.pi * x * 0.52) * np.cos(2.0 * math.pi * y * 0.52)

    # Crisp fine sand-grain modulation along the exact zero-crossing nodal lines!
    rng = np.random.default_rng(seed + 11)
    sand_grain = 0.62 + 0.38 * rng.uniform(0.0, 1.0, size=(n, n))
    sand_clump = periodic_fbm(n, [(24.0, 1.0), (56.0, 0.55)], seed + 12)

    # Normalize by local gradient magnitude so nodal lines have uniform razor-crisp width everywhere!
    gy1, gx1 = np.gradient(z1)
    g1 = np.sqrt(gx1 * gx1 + gy1 * gy1) * (n * 0.5) + 1e-4
    dist1 = np.abs(z1) / g1
    nodal1 = np.exp(-((dist1 / 0.0055) ** 1.75))

    gy2, gx2 = np.gradient(z2)
    g2 = np.sqrt(gx2 * gx2 + gy2 * gy2) * (n * 0.5) + 1e-4
    dist2 = np.abs(z2) / g2
    nodal2 = np.exp(-((dist2 / 0.0042) ** 1.85)) * 0.52

    # Subtle outer circular acoustic plate nodal boundary ring
    plate_rim = np.exp(-(((r - 0.88) / 0.010) ** 2)) * 0.75
    plate_env = 1.0 - smoothstep(0.84, 0.96, r)

    nodes = np.clip(np.maximum.reduce([nodal1, nodal2, plate_rim]), 0.0, 1.0)
    # Fine acoustic sand-particle accumulation along nodal curves + subtle soft resonant sheen
    sand = nodes * (0.65 + 0.35 * sand_clump) * sand_grain
    alpha = np.clip(np.maximum(sand * 1.05, gaussian_filter(nodes, 2.2) * 0.28) * plate_env, 0.0, 1.0)
    alpha[r >= 0.965] = 0.0
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_ice = np.array([174.0, 224.0, 248.0]) / 255.0
    col_silver = np.array([232.0, 240.0, 250.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0
    rgb = mix(col_ice[None, None, :], col_silver[None, None, :], np.clip((0.40 + 0.60 * nodes)[..., None], 0.0, 1.0))
    rgb = np.clip(rgb + col_white[None, None, :] * ((nodes ** 2.0 * 0.65)[..., None]), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


def make_acoustic_pressure_ring(size=1024, seed=1010):
    """10) Ultra-clean concentric translucent air-density pressure ripples (ice-white sheen, clear interior)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    r = np.sqrt(u * u + v * v)

    # 4 crisp concentric sinusoidal air-compression wave crests (clear transparent interior & gaps!)
    rings = (
        np.exp(-(((r - 0.415) / 0.014) ** 2)) * 0.92
        + np.exp(-(((r - 0.345) / 0.011) ** 2)) * 0.68
        + np.exp(-(((r - 0.275) / 0.009) ** 2)) * 0.46
        + np.exp(-(((r - 0.205) / 0.007) ** 2)) * 0.28
    )
    # Subtle glass-refraction leading-edge shimmer on the outer compression shock front
    front_sheen = np.exp(-(((r - 0.422) / 0.0045) ** 2)) * 0.85
    safe_r = 1.0 - smoothstep(0.435, 0.47, r)
    alpha = np.clip(np.maximum(rings * 0.86, front_sheen) * safe_r, 0.0, 0.94)
    alpha[r >= 0.472] = 0.0
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_air = np.array([162.0, 218.0, 245.0]) / 255.0
    col_white = np.array([250.0, 254.0, 255.0]) / 255.0
    rgb = mix(col_air[None, None, :], col_white[None, None, :], np.clip((rings * 0.65 + front_sheen * 0.95)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 11-12: DIGITAL GLITCH


def make_glitch_rgb_slice_fb(cell=256, grid=4, seed=1011):
    """11) 4x4 @ 256px OneShot: Bold hard-edged offset RGB cyan/magenta/white scanline tear strips."""
    n = cell
    frames = grid * grid
    rng = np.random.default_rng(seed + 31)

    col_cyan = np.array([0.0, 245.0, 255.0]) / 255.0       # #00f5ff
    col_magenta = np.array([255.0, 0.0, 110.0]) / 255.0    # #ff006e
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0
    col_dark = np.array([14.0, 12.0, 22.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.zeros((n, n, 3), dtype=np.float64)
        else:
            rgb = np.zeros((n, n, 3), dtype=np.float64)
            alpha = np.zeros((n, n), dtype=np.float64)
            # Peak intensity across frames 1..10, snapping erratically into thinner glitch fragments in frames 11..14!
            intensity = (1.0 if k <= 10 else max(0.25, 1.0 - (k - 10) / 5.0))
            n_bars = int(round((14 if k <= 9 else 7) * (0.75 + 0.35 * rng.random())))

            for b_i in range(n_bars):
                # Hard-edged horizontal digital slice bands strictly inside safe margin [12 .. n-12]!
                bh = int(rng.integers(3, 18 if k <= 8 else 9))
                y0 = int(rng.integers(14, n - 14 - bh))
                bw = int(rng.integers(int(n * 0.22), int(n * 0.72)))
                x0 = int(rng.integers(14, n - 14 - bw))
                # Chromatic channel split offset (cyan shifted left, magenta shifted right, white core!)
                shift = int(rng.integers(6, 22))
                c_x0 = max(10, x0 - shift)
                c_x1 = min(n - 10, x0 + bw - shift)
                m_x0 = max(10, x0 + shift)
                m_x1 = min(n - 10, x0 + bw + shift)

                # Crisp 100% hard-edged digital blocks (ZERO Gaussian blur!)
                if c_x1 > c_x0:
                    rgb[y0 : y0 + bh, c_x0:c_x1] = col_cyan
                    alpha[y0 : y0 + bh, c_x0:c_x1] = 0.94 * intensity
                if m_x1 > m_x0:
                    rgb[y0 : y0 + bh, m_x0:m_x1] = col_magenta
                    alpha[y0 : y0 + bh, m_x0:m_x1] = 0.94 * intensity
                # Overlap white core or stark black data dropout notch
                ov0, ov1 = max(c_x0, m_x0), min(c_x1, m_x1)
                if ov1 > ov0:
                    rgb[y0 : y0 + bh, ov0:ov1] = col_white if (b_i % 4 != 0) else col_dark
                    alpha[y0 : y0 + bh, ov0:ov1] = 0.98 * intensity

                # Fine 1px horizontal scanline dropout stripes inside thicker bars
                if bh >= 8:
                    alpha[y0 + 1 : y0 + bh : 3, x0 : x0 + bw] *= 0.25

            # Add 6 tiny displaced digital pixel-block shards snapping near the slice zone
            for _ in range(8):
                sw = int(rng.integers(4, 16))
                sh = int(rng.integers(2, 7))
                sx = int(rng.integers(18, n - 18 - sw))
                sy = int(rng.integers(18, n - 18 - sh))
                col = (col_cyan, col_magenta, col_white)[int(rng.integers(0, 3))]
                rgb[sy : sy + sh, sx : sx + sw] = col
                alpha[sy : sy + sh, sx : sx + sw] = 0.96 * intensity

            alpha = enforce_cell_border_zero(alpha, pad=6)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_glitch_corrupt_grid(size=1024, seed=1012):
    """12) H+V seamless corrupted digital pixel-block displacement bands, VHS tracking lines & RGB data tears."""
    n = size
    rng = np.random.default_rng(seed + 41)
    rgb = np.zeros((n, n, 3), dtype=np.float64)
    alpha = np.zeros((n, n), dtype=np.float64)

    col_cyan = np.array([0.0, 245.0, 255.0]) / 255.0
    col_magenta = np.array([255.0, 0.0, 110.0]) / 255.0
    col_white = np.array([248.0, 252.0, 255.0]) / 255.0
    col_dark = np.array([12.0, 10.0, 18.0]) / 255.0

    # 1) Periodic horizontal VHS tracking scanline bands (100% H & V wrap via modulo indexing!)
    for _ in range(44):
        bh = int(rng.integers(4, 28))
        y0 = int(rng.integers(0, n))
        bw = int(rng.integers(120, 680))
        x0 = int(rng.integers(0, n))
        ys = (np.arange(y0, y0 + bh) % n)[:, None]
        xs = (np.arange(x0, x0 + bw) % n)[None, :]
        kind = int(rng.integers(0, 5))
        if kind == 0:
            col, a_v = col_cyan, 0.88
        elif kind == 1:
            col, a_v = col_magenta, 0.88
        elif kind == 2:
            col, a_v = col_white, 0.94
        elif kind == 3:
            col, a_v = col_dark, 0.86
        else:
            # Split cyan/magenta chromatic pair!
            sh = int(rng.integers(12, 32))
            rgb[ys, (xs - sh) % n] = col_cyan
            alpha[ys, (xs - sh) % n] = 0.88
            rgb[ys, (xs + sh) % n] = col_magenta
            alpha[ys, (xs + sh) % n] = 0.88
            col, a_v = col_white, 0.96
        rgb[ys, xs] = col
        alpha[ys, xs] = a_v

    # 2) Corrupted pixel-block macroblocks (16px / 32px grid-aligned periodic blocks!)
    for _ in range(110):
        bx = int(rng.integers(0, n // 16)) * 16
        by = int(rng.integers(0, n // 16)) * 16
        bw = int(rng.choice([16, 32, 48, 64]))
        bh = int(rng.choice([8, 16, 24]))
        ys = (np.arange(by, by + bh) % n)[:, None]
        xs = (np.arange(bx, bx + bw) % n)[None, :]
        col = (col_cyan, col_magenta, col_white, col_dark)[int(rng.integers(0, 4))]
        rgb[ys, xs] = col
        alpha[ys, xs] = rng.uniform(0.65, 0.98)

    # 3) Subtle crisp CRT scanline modulation (strictly periodic every 4px -> 1024 % 4 == 0!)
    scan = np.ones((n, 1), dtype=np.float64)
    scan[1::4, 0] = 0.62
    scan[3::4, 0] = 0.84
    alpha = np.clip(alpha * scan, 0.0, 1.0)
    # Ensure exact seam identity on row 0 / row -1 and col 0 / col -1 for strict seamless tiling!
    rgb[-1, :] = rgb[0, :]
    alpha[-1, :] = alpha[0, :]
    rgb[:, -1] = rgb[:, 0]
    alpha[:, -1] = alpha[:, 0]
    return to_rgba_u8(rgb, alpha)


BUILDERS = {
    "marionette_thread_glow": make_marionette_thread_glow,
    "marionette_cross_anchor": make_marionette_cross_anchor,
    "void_accretion_streak": make_void_accretion_streak,
    "void_suction_dust_fb": make_void_suction_dust_fb,
    "time_clockwork_fracture": make_time_clockwork_fracture,
    "time_mirror_glint": make_time_mirror_glint,
    "origami_talisman_paper": make_origami_talisman_paper,
    "origami_burn_edge_fb": make_origami_burn_edge_fb,
    "cymatic_chladni_pattern": make_cymatic_chladni_pattern,
    "acoustic_pressure_ring": make_acoustic_pressure_ring,
    "glitch_rgb_slice_fb": make_glitch_rgb_slice_fb,
    "glitch_corrupt_grid": make_glitch_corrupt_grid,
}


# =========================================================================== Baking & Registration


def write_spec_json(specs_dir, name, meta):
    os.makedirs(specs_dir, exist_ok=True)
    spec = {
        "engine": "procedural",
        "recipe": "original_bakers",
        "concept": meta["concept"],
        "generator": "kit/vfx/original_bakers.py",
        "frames": meta["frames"],
        "grid": meta["grid"],
        "cell": meta["cell"],
        "size": meta["size"],
        "mode": meta["mode"],
        "tiling": meta["tiling"],
        "tiling_axes": meta["tiling_axes"],
        "about": meta["about"],
    }
    path = os.path.join(specs_dir, f"{name}.json")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(spec, fh, indent=2)
        fh.write("\n")
    return path


def register_textures(registry_path, baked_names, out_dir=DEFAULT_OUT):
    """Atomically register baked original-concept textures in assets/effects/_textures.json."""
    reg = {}
    if os.path.isfile(registry_path):
        with open(registry_path, encoding="utf-8") as fh:
            reg = json.load(fh)
    for name in baked_names:
        meta = TEXTURES[name]
        rel_file = os.path.join(out_dir, f"{name}.png").replace(os.sep, "/")
        reg[name] = {
            "fallback": meta["fallback"],
            "file": rel_file,
            "grid": meta["grid"],
            "id": reg.get(name, {}).get("id", ""),
        }
    os.makedirs(os.path.dirname(registry_path) or ".", exist_ok=True)
    tmp_path = registry_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(reg, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp_path, registry_path)
    return len(reg)


def bake_one(name, out_dir=DEFAULT_OUT, specs_dir=DEFAULT_SPECS):
    if name not in BUILDERS:
        raise ValueError(f"Unknown original texture '{name}'. Expected one of: {', '.join(BUILDERS)}")
    rgba = BUILDERS[name]()
    os.makedirs(out_dir, exist_ok=True)
    png_path = os.path.join(out_dir, f"{name}.png")
    Image.fromarray(rgba, "RGBA").save(png_path)
    spec_path = write_spec_json(specs_dir, name, TEXTURES[name])
    return {
        "name": name,
        "concept": TEXTURES[name]["concept"],
        "file": png_path.replace(os.sep, "/"),
        "spec": spec_path.replace(os.sep, "/"),
        "shape": list(rgba.shape),
        "grid": TEXTURES[name]["grid"],
        "tiling": TEXTURES[name]["tiling"],
        "max_border_alpha": border_alpha_max(rgba),
        "max_alpha": int(rgba[..., 3].max()),
    }


def bake_all(names=None, out_dir=DEFAULT_OUT, specs_dir=DEFAULT_SPECS, registry_path=DEFAULT_REGISTRY):
    targets = list(BUILDERS.keys()) if not names else list(names)
    results = [bake_one(name, out_dir=out_dir, specs_dir=specs_dir) for name in targets]
    total_registered = register_textures(registry_path, targets, out_dir=out_dir) if registry_path else None
    return results, total_registered


def main(argv=None):
    parser = argparse.ArgumentParser(description="Bake 12 bespoke non-elemental concept VFX textures.")
    parser.add_argument("names", nargs="*", help="Optional subset of texture names to bake (default: all 12).")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output PNG directory (default: build/textures).")
    parser.add_argument("--specs", default=DEFAULT_SPECS, help="Spec JSON directory (default: assets/textures).")
    parser.add_argument("--registry", default=DEFAULT_REGISTRY, help="Texture registry path (default: assets/effects/_textures.json).")
    parser.add_argument("--no-register", action="store_true", help="Skip updating _textures.json.")
    args = parser.parse_args(argv)

    try:
        results, total_reg = bake_all(
            names=args.names or None,
            out_dir=args.out,
            specs_dir=args.specs,
            registry_path=None if args.no_register else args.registry,
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"schema": 1, "status": "fail", "summary": f"original_bakers: {exc}", "next_action": "check arguments"}))
        return 1

    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass",
                "summary": f"original_bakers: baked {len(results)} original concept texture(s)" + (f" (registry={total_reg})" if total_reg is not None else ""),
                "next_action": "Visually inspect key PNGs over dark and daylight backdrops",
                "textures": results,
                "registry_count": total_reg,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
