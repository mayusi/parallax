#!/usr/bin/env python3
"""masterpiece_bakers.py — Masterpiece Collection Procedural Texture & Flipbook Baker for Parallax VFX.

Generates 12 museum-grade, 100% deterministic 1024x1024 straight-RGBA textures
(max_border_alpha == 0 on all non-tiling sheets and every 256x256 flipbook cell):

  Orrery (2):
    1. orrery_brass_engravings  (1024x1024 H+V seamless brushed antique brass with astronomical degree ticks)
    2. orrery_star_chart_lines  (1024x1024 delicate celestial constellation chart with hairline orbits & star nodes)

  Kintsugi (2):
    3. kintsugi_gold_veins      (1024x1024 H+V seamless glazed celadon-ivory porcelain + 24k molten gold seams)
    4. kintsugi_crack_glow_fb   (4x4 @ 256px OneShot animated molten 24k gold lacquer flowing along fault seams)

  Aurora (2):
    5. aurora_shimmer_curtain   (1024x1024 H-seamless tall vertical polar aurora curtains, emerald -> cyan -> violet, top/bottom alpha=0)
    6. aurora_star_dust         (1024x1024 crisp arctic high-altitude stellar pinpoint bokeh & ice glints)

  Clockwork Butterfly (2):
    7. butterfly_filigree_opal  (1024x1024 symmetrical ornate swallowtail bronze filigree & iridescent morpho-opal wings, 1:1 aligned)
    8. butterfly_gold_pollen    (1024x1024 warm glowing golden dust & miniature star sparkle motes)

  Basalt Caldera (2):
    9. basalt_volcanic_crust    (1024x1024 H+V seamless matte charcoal porous basalt + deep cherry-orange ember crevices)
   10. magma_crust_veins_fb     (4x4 @ 256px OneShot animated pulsing incandescent volcanic magma fissures)

  Mycelium (2):
   11. mycelium_neural_veins    (1024x1024 organic branching bioluminescent cyan-amber fungal root network)
   12. mycelium_gill_glow       (1024x1024 radial fluted bioluminescent amber-gold & electric-teal mushroom gill pattern)

Usage:
    python kit/vfx/masterpiece_bakers.py [--out build/textures] [--specs assets/textures]
                                         [--registry assets/effects/_textures.json] [name ...]
"""

import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter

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
periodic_worley = SB.periodic_worley
curl_field = SB.curl_field
warp_periodic = SB.warp_periodic
to_rgba_u8 = SB.to_rgba_u8
enforce_cell_border_zero = SB.enforce_cell_border_zero
border_alpha_max = SB.border_alpha_max


TEXTURES = {
    "orrery_brass_engravings": {
        "concept": "orrery",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "H+V seamless brushed antique gold-brass with finely etched astronomical degree markings and meridian rules",
    },
    "orrery_star_chart_lines": {
        "concept": "orrery",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Delicate celestial constellation chart with hairline planetary orbits, degree rings, and 4-point star nodes",
    },
    "kintsugi_gold_veins": {
        "concept": "kintsugi",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "H+V seamless glazed celadon-ivory Song porcelain with gleaming 24k molten gold lacquer kintsugi fault seams",
    },
    "kintsugi_crack_glow_fb": {
        "concept": "kintsugi",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "4x4 OneShot animated molten 24k gold lacquer racing and glowing along organic ceramic fracture seams",
    },
    "aurora_shimmer_curtain": {
        "concept": "aurora",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "x",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H-seamless towering vertical polar aurora plasma curtains blending luminous emerald base to arctic cyan to violet-magenta",
    },
    "aurora_star_dust": {
        "concept": "aurora",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Crisp high-altitude arctic stellar pinpoint bokeh and ice-crystal star glints",
    },
    "butterfly_filigree_opal": {
        "concept": "butterfly",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Symmetrical ornate swallowtail wing art with antique bronze filigree lacework and iridescent morpho-cyan opal panes aligned 1:1 with clockwork_butterfly_wing",
    },
    "butterfly_gold_pollen": {
        "concept": "butterfly",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Warm glowing 24k golden pollen dust and miniature star-sparkle motes",
    },
    "basalt_volcanic_crust": {
        "concept": "basalt",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless matte dark charcoal volcanic basalt with micro-pitted porous grain and incandescent cherry-orange crevices",
    },
    "magma_crust_veins_fb": {
        "concept": "basalt",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/fire_main.dds",
        "about": "4x4 OneShot animated slow-pulsing incandescent volcanic magma fissures splitting cooled obsidian crust",
    },
    "mycelium_neural_veins": {
        "concept": "mycelium",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Organic branching bioluminescent cyan-amber fungal hyphae root network radiating from center",
    },
    "mycelium_gill_glow": {
        "concept": "mycelium",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Radial fluted bioluminescent amber-gold and electric-teal mushroom gill pattern with glowing spore droplets",
    },
}


# =========================================================================== 1-2: ORRERY


def make_orrery_brass_engravings(size=1024, seed=3001):
    """1) H+V seamless brushed antique gold-brass with finely etched astronomical degree markings."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n

    # Horizontal brushed brass lathe grain (aspect_x < aspect_y => horizontal streaks!)
    brush = periodic_fbm(n, [(4.0, 0.5), (12.0, 0.4), (32.0, 0.3)], seed + 1, aspect_x=1.0, aspect_y=6.0)
    patina = periodic_fbm(n, [(3.0, 1.0), (7.0, 0.55), (16.0, 0.25)], seed + 2)

    # Periodic repeating astronomical engraving bands along V (4 bands across tile so it wraps seamlessly!)
    vb = (v * 4.0) % 1.0
    # Crisp engraved horizontal border rails & center meridian line
    rail = (
        np.exp(-(((vb - 0.12) / 0.012) ** 2))
        + np.exp(-(((vb - 0.88) / 0.012) ** 2))
        + np.exp(-(((vb - 0.50) / 0.008) ** 2)) * 0.7
    )

    # Astronomical degree ruler ticks along U (72 fine 5-deg ticks, 24 medium 15-deg, 8 major 45-deg ticks)
    t_fine = np.exp(-(((np.abs(((u * 72.0) % 1.0) - 0.5)) / 0.075) ** 2)) * smoothstep(0.14, 0.17, vb) * (1.0 - smoothstep(0.28, 0.31, vb))
    t_med = np.exp(-(((np.abs(((u * 24.0) % 1.0) - 0.5)) / 0.048) ** 2)) * smoothstep(0.14, 0.17, vb) * (1.0 - smoothstep(0.40, 0.43, vb))
    t_maj = np.exp(-(((np.abs(((u * 8.0) % 1.0) - 0.5)) / 0.028) ** 2)) * smoothstep(0.14, 0.17, vb) * (1.0 - smoothstep(0.84, 0.87, vb))

    # Mirror subtle vernier ticks along lower border + small etched celestial astrolabe diamonds
    t_bot = np.exp(-(((np.abs(((u * 36.0) % 1.0) - 0.5)) / 0.055) ** 2)) * smoothstep(0.72, 0.75, vb) * (1.0 - smoothstep(0.85, 0.88, vb))
    dx_d = np.abs(((u * 8.0 + 0.5) % 1.0) - 0.5)
    dy_d = np.abs(vb - 0.50)
    diamond = np.exp(-(((dx_d * 2.2 + dy_d * 1.4 - 0.22) / 0.022) ** 2)) * (dx_d < 0.18)

    etch = np.clip(rail + t_fine * 0.65 + t_med * 0.85 + t_maj + t_bot * 0.7 + diamond * 0.85, 0.0, 1.0)

    # Rich antique brass metallic palette (warm burnished gold with dark incised engraving grooves)
    col_groove = np.array([42.0, 30.0, 14.0]) / 255.0
    col_bronze = np.array([154.0, 114.0, 48.0]) / 255.0
    col_gold = np.array([228.0, 186.0, 96.0]) / 255.0
    col_hi = np.array([255.0, 240.0, 184.0]) / 255.0

    # Subtle diagonal brushed sheen + burnished highlights next to etch bevels
    bevel_hi = np.clip(np.roll(etch, -2, axis=0) - etch, 0.0, 1.0)
    sheen = 0.5 + 0.5 * np.sin((u * 2.0 + v * 2.0 + brush * 0.25) * 2.0 * math.pi)

    rgb = mix(col_bronze[None, None, :], col_gold[None, None, :], np.clip((0.35 + 0.45 * brush + 0.22 * patina)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_hi[None, None, :], np.clip(((sheen ** 3.0) * 0.35 + bevel_hi * 0.85)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_groove[None, None, :], np.clip((etch * 0.88)[..., None], 0.0, 1.0))
    alpha = np.full((n, n), 0.98, dtype=np.float64)
    return to_rgba_u8(rgb, alpha)


def make_orrery_star_chart_lines(size=1024, seed=3002):
    """2) Delicate celestial constellation chart with hairline orbits, degree rings, and 4-point star nodes."""
    n = size
    line_img = Image.new("L", (n, n), 0)
    star_img = Image.new("L", (n, n), 0)
    pen_l = ImageDraw.Draw(line_img)
    pen_s = ImageDraw.Draw(star_img)
    cx, cy = n * 0.5, n * 0.5

    # Concentric hairline planetary orbit circles + outer graduated astrolabe degree ring
    for rad, lw, val in ((432, 3, 210), (414, 2, 165), (348, 2, 185), (262, 2, 165), (176, 2, 155), (86, 2, 180)):
        pen_l.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], outline=val, width=lw)

    # Tilted elliptical ecliptic orbit track
    steps = 160
    e_pts = []
    tilt = math.radians(-23.5)
    ct, st = math.cos(tilt), math.sin(tilt)
    for i in range(steps + 1):
        a = (i / steps) * 2.0 * math.pi
        ex, ey = math.cos(a) * 392.0, math.sin(a) * 212.0
        e_pts.append((cx + ex * ct - ey * st, cy + ex * st + ey * ct))
    for i in range(steps):
        pen_l.line([e_pts[i], e_pts[i + 1]], fill=215, width=2)

    # 12 radial right-ascension celestial meridian hairlines + 72 outer degree ticks
    for i in range(12):
        a = math.radians(i * 30.0)
        p0 = (cx + math.cos(a) * 86.0, cy + math.sin(a) * 86.0)
        p1 = (cx + math.cos(a) * 432.0, cy + math.sin(a) * 432.0)
        pen_l.line([p0, p1], fill=120, width=1)
    for i in range(72):
        a = math.radians(i * 5.0)
        r0 = 404.0 if (i % 6 == 0) else 414.0
        p0 = (cx + math.cos(a) * r0, cy + math.sin(a) * r0)
        p1 = (cx + math.cos(a) * 432.0, cy + math.sin(a) * 432.0)
        pen_l.line([p0, p1], fill=215 if (i % 6 == 0) else 155, width=2 if (i % 6 == 0) else 1)

    # 4 delicate asymmetric constellations with crisp 4-point celestial star nodes
    rng = np.random.default_rng(seed + 9)
    constellations = [
        [(0.28, 0.26), (0.35, 0.21), (0.44, 0.24), (0.41, 0.33), (0.31, 0.34)],
        [(0.63, 0.22), (0.71, 0.28), (0.76, 0.39), (0.68, 0.41)],
        [(0.23, 0.61), (0.32, 0.67), (0.39, 0.77), (0.29, 0.79)],
        [(0.59, 0.65), (0.68, 0.62), (0.75, 0.70), (0.67, 0.78), (0.58, 0.74)],
    ]
    all_stars = []
    for chain in constellations:
        pts = [(px * n, py * n) for px, py in chain]
        for i in range(len(pts) - 1):
            pen_l.line([pts[i], pts[i + 1]], fill=185, width=2)
        all_stars.extend(pts)

    # Add 12 orbital waypoint star nodes directly on planetary orbits
    for _ in range(12):
        rad = float(rng.choice([176.0, 262.0, 348.0]))
        a = float(rng.uniform(0.0, 2.0 * math.pi))
        all_stars.append((cx + math.cos(a) * rad, cy + math.sin(a) * rad))

    for sx, sy in all_stars:
        arm = float(rng.uniform(10.0, 19.0))
        pen_s.line([(sx - arm, sy), (sx + arm, sy)], fill=255, width=2)
        pen_s.line([(sx, sy - arm), (sx, sy + arm)], fill=255, width=2)
        pen_s.ellipse([sx - 4, sy - 4, sx + 4, sy + 4], fill=255)

    ln = np.asarray(line_img, dtype=np.float64) / 255.0
    st_arr = np.asarray(star_img, dtype=np.float64) / 255.0
    halo = gaussian_filter(st_arr, 4.5) * 0.72 + gaussian_filter(ln, 2.5) * 0.28

    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    rr = np.sqrt(((xx + 0.5) / n - 0.5) ** 2 + ((yy + 0.5) / n - 0.5) ** 2)
    mask = 1.0 - smoothstep(0.435, 0.475, rr)

    alpha = np.clip(np.maximum.reduce([ln * 0.92, st_arr, halo]) * mask, 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_gold = np.array([232.0, 192.0, 108.0]) / 255.0
    col_ivory = np.array([252.0, 242.0, 214.0]) / 255.0
    col_star = np.array([232.0, 248.0, 255.0]) / 255.0

    rgb = mix(col_gold[None, None, :], col_ivory[None, None, :], np.clip((ln * 0.8 + halo * 0.4)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_star[None, None, :], np.clip((st_arr * 1.1 + gaussian_filter(st_arr, 2.0) * 0.65)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 3-4: KINTSUGI


def make_kintsugi_gold_veins(size=1024, seed=3003):
    """3) H+V seamless glazed celadon-ivory Song porcelain with gleaming 24k molten gold lacquer fault seams."""
    n = size
    # Domain-warped periodic Worley fractures = authentic hand-repaired kintsugi pottery seams!
    wx, wy = curl_field(n, 3.0, seed + 1)
    _, edge1 = periodic_worley(n, 16, seed + 2)
    _, edge2 = periodic_worley(n, 38, seed + 3)

    e1_w = warp_periodic(edge1, wx * 0.048, wy * 0.048)
    e2_w = warp_periodic(edge2, -wx * 0.032, wy * 0.036)

    # Bold primary 24k gold urushi lacquer seams + delicate fine hairline gold cracks
    seam_main = np.exp(-((e1_w / 0.034) ** 2.2))
    seam_core = np.exp(-((e1_w / 0.015) ** 2.0))
    seam_fine = np.exp(-((e2_w / 0.016) ** 2.1)) * 0.72
    gold_mask = np.clip(np.maximum(seam_main, seam_fine), 0.0, 1.0)
    # Dark urushi lacquer under-lip immediately bordering the raised gold river
    urushi_edge = np.exp(-(((e1_w - 0.038) / 0.014) ** 2)) * 0.55

    # Delicate celadon-ivory glazed ceramic body with subtle kiln pooling & micro-craquelure
    glaze = periodic_fbm(n, [(3.0, 1.0), (8.0, 0.45), (20.0, 0.22)], seed + 4)
    craq_f, craq_e = periodic_worley(n, 64, seed + 5)
    craquelure = np.exp(-((craq_e / 0.012) ** 2.0)) * 0.16

    col_porcelain = np.array([232.0, 236.0, 228.0]) / 255.0
    col_celadon = np.array([196.0, 212.0, 204.0]) / 255.0
    col_urushi = np.array([78.0, 44.0, 16.0]) / 255.0
    col_gold_deep = np.array([204.0, 146.0, 28.0]) / 255.0
    col_gold_24k = np.array([252.0, 206.0, 74.0]) / 255.0
    col_gold_hi = np.array([255.0, 248.0, 206.0]) / 255.0

    # Shimmering specular variation along the raised gold seam
    gold_shimmer = periodic_fbm(n, [(6.0, 1.0), (14.0, 0.5)], seed + 6)
    gold_col = mix(col_gold_deep[None, None, :], col_gold_24k[None, None, :], np.clip((0.35 + 0.65 * gold_shimmer + 0.4 * seam_core)[..., None], 0.0, 1.0))
    gold_col = mix(gold_col, col_gold_hi[None, None, :], np.clip(((seam_core ** 1.6) * (0.45 + 0.55 * gold_shimmer))[..., None], 0.0, 1.0))

    base = mix(col_celadon[None, None, :], col_porcelain[None, None, :], np.clip((0.32 + 0.68 * glaze)[..., None], 0.0, 1.0))
    base = mix(base, col_urushi[None, None, :], np.clip((craquelure + urushi_edge * 0.72)[..., None], 0.0, 1.0))
    rgb = mix(base, gold_col, np.clip((gold_mask * 1.15)[..., None], 0.0, 1.0))

    alpha = np.full((n, n), 0.99, dtype=np.float64)
    return to_rgba_u8(rgb, alpha)


def make_kintsugi_crack_glow_fb(cell=256, grid=4, seed=3004):
    """4) 4x4 @ 256px OneShot: Animated molten 24k gold lacquer racing & glowing along fracture seams."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)

    # Static organic kintsugi fault geometry inside each cell so molten gold visibly flows along fixed cracks!
    wx, wy = curl_field(n, 3.0, seed + 1)
    _, e1 = periodic_worley(n, 10, seed + 2)
    _, e2 = periodic_worley(n, 22, seed + 3)
    e1_w = warp_periodic(e1, wx * 0.055, wy * 0.055)
    e2_w = warp_periodic(e2, -wx * 0.040, wy * 0.042)

    crack_main = np.exp(-((e1_w / 0.044) ** 2.0))
    crack_fine = np.exp(-((e2_w / 0.028) ** 2.0)) * 0.72
    cracks = np.clip(np.maximum(crack_main, crack_fine), 0.0, 1.0)
    fb = periodic_fbm(n, [(5.0, 1.0), (11.0, 0.5)], seed + 4)

    col_amber = np.array([212.0, 118.0, 16.0]) / 255.0
    col_gold = np.array([255.0, 206.0, 62.0]) / 255.0
    col_white = np.array([255.0, 250.0, 220.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            rgb = np.broadcast_to(col_gold, (n, n, 3)).copy()
            alpha = np.zeros((n, n), dtype=np.float64)
        else:
            # Molten gold lacquer wave races outward from center (r_front: 0.06 -> 0.44), then cools gracefully!
            r_front = 0.06 + 0.40 * smoothstep(0.0, 0.62, frac)
            flow_mask = 1.0 - smoothstep(r_front - 0.06, r_front + 0.04, rr + (fb - 0.5) * 0.08)
            # Hot incandescent leading molten tip right at the advancing fracture wave front!
            tip_heat = np.exp(-(((rr - r_front * 0.90) / 0.065) ** 2)) * (1.0 - smoothstep(0.58, 0.88, frac))
            fade_out = 1.0 - smoothstep(0.68, 0.98, frac)
            outer_cut = 1.0 - smoothstep(0.38, 0.46, rr)

            vein = cracks * flow_mask * fade_out * outer_cut
            glow = gaussian_filter(vein, 2.4) * 0.65 * fade_out * outer_cut
            alpha = np.clip(np.maximum(vein * 1.15, glow), 0.0, 1.0)
            alpha = enforce_cell_border_zero(alpha, pad=6)

            hot = np.clip((vein ** 1.3) * 0.7 + tip_heat * vein * 1.4, 0.0, 1.0)
            rgb = mix(col_amber[None, None, :], col_gold[None, None, :], np.clip((vein * 1.15 + glow * 0.4)[..., None], 0.0, 1.0))
            rgb = mix(rgb, col_white[None, None, :], hot[..., None])

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


# =========================================================================== 5-6: AURORA


def make_aurora_shimmer_curtain(size=1024, seed=3005):
    """5) H-seamless towering vertical polar aurora curtains (emerald bottom -> arctic cyan -> violet-magenta top, top/bottom alpha=0)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    # v_up = 0 at image BOTTOM (UV v=0 lower curtain hem) -> 1 at image TOP (UV v=1 upper polar sky)!
    v_up = 1.0 - (yy + 0.5) / n

    # Vertical geomagnetic field-line ionization striations (aspect_x > aspect_y => crisp VERTICAL streaks!)
    rays_coarse = periodic_fbm(n, [(6.0, 1.0), (12.0, 0.55)], seed + 1, aspect_x=5.0, aspect_y=1.0)
    rays_fine = periodic_fbm(n, [(16.0, 1.0), (32.0, 0.55)], seed + 2, aspect_x=7.0, aspect_y=1.0)
    # Periodic horizontal brightness modulation along curtain ribbon (100% H-seamless!)
    curtain_wave = 0.55 + 0.45 * np.sin((u * 3.0 + 0.15 * rays_coarse) * 2.0 * math.pi)
    ray_field = np.clip((0.55 * rays_coarse + 0.45 * rays_fine) * 1.35 * (0.45 + 0.55 * curtain_wave), 0.0, 1.0)

    # Undulating lower curtain hem height (strictly periodic in u!)
    hem_v = 0.14 + 0.055 * np.sin(u * 2.0 * math.pi * 2.0 + 0.4) + 0.025 * np.cos(u * 2.0 * math.pi * 5.0)
    # Sharp luminous lower boundary where solar electrons strike denser atmosphere, fading softly upward into space!
    bot_cut = smoothstep(hem_v - 0.04, hem_v + 0.055, v_up)
    # Intense emerald ionization ridge right along the lower hem
    hem_bright = np.exp(-(((v_up - (hem_v + 0.065)) / 0.075) ** 2)) * (0.55 + 0.45 * ray_field)
    # Tall vertical plasma pillars rising high up the curtain and feathering cleanly to 0 at top!
    top_fade = (1.0 - smoothstep(0.32 + 0.34 * ray_field, 0.94, v_up)) ** 1.35
    v_safety = smoothstep(0.02, 0.06, v_up) * (1.0 - smoothstep(0.92, 0.98, v_up))

    intensity = np.clip((ray_field * 0.88 * top_fade + hem_bright * 0.95) * bot_cut * v_safety, 0.0, 1.0)
    alpha = np.clip(intensity * 0.95, 0.0, 0.96)
    # Enforce STRICT top & bottom alpha=0 while keeping horizontal left/right wrap 100% seamless!
    pad_y = 14
    alpha[:pad_y, :] = 0.0
    alpha[-pad_y:, :] = 0.0

    # Real polar aurora emission altitude gradient:
    # Lower hem (v_up 0.12..0.34): luminous oxygen-emerald (#14ff9e) -> mint-white core
    # Mid curtain (v_up 0.34..0.62): arctic turquoise-cyan (#1cd8f5)
    # Upper altitude (v_up 0.62..0.95): high-altitude nitrogen violet-magenta (#9b4dff -> #f43fa2)
    c_emerald = np.array([20.0, 255.0, 152.0]) / 255.0
    c_cyan = np.array([28.0, 224.0, 252.0]) / 255.0
    c_violet = np.array([154.0, 74.0, 255.0]) / 255.0
    c_magenta = np.array([244.0, 64.0, 168.0]) / 255.0
    c_core = np.array([224.0, 255.0, 244.0]) / 255.0

    alt = np.clip((v_up - hem_v) / 0.74, 0.0, 1.0)
    rgb = mix(c_emerald[None, None, :], c_cyan[None, None, :], smoothstep(0.14, 0.42, alt)[..., None])
    rgb = mix(rgb, c_violet[None, None, :], smoothstep(0.40, 0.70, alt)[..., None])
    rgb = mix(rgb, c_magenta[None, None, :], smoothstep(0.68, 0.92, alt)[..., None])
    rgb = mix(rgb, c_core[None, None, :], np.clip(((hem_bright ** 1.6) * 0.72 + (intensity ** 2.4) * 0.35)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


def make_aurora_star_dust(size=1024, seed=3006):
    """6) Crisp arctic high-altitude stellar pinpoint bokeh & delicate 4-point ice-crystal star glints."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr_c = np.sqrt(u * u + v * v)

    rng = np.random.default_rng(seed + 17)
    palette = (
        np.array([245.0, 252.0, 255.0]) / 255.0,  # diamond star white
        np.array([124.0, 234.0, 255.0]) / 255.0,  # arctic cyan
        np.array([110.0, 255.0, 198.0]) / 255.0,  # aurora mint
        np.array([204.0, 168.0, 255.0]) / 255.0,  # polar lavender
    )
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    accum_rgb = np.zeros((n, n, 3), dtype=np.float64)
    accum_a = np.zeros((n, n), dtype=np.float64)

    # 44 crisp arctic stars: 10 larger 4-point diffraction stars + 34 sharp pinpoint stellar motes
    for i in range(44):
        ang = rng.uniform(0.0, 2.0 * math.pi)
        dist = (rng.uniform(0.0, 1.0) ** 0.65) * 0.39
        cx, cy = math.cos(ang) * dist, math.sin(ang) * dist
        dx, dy = u - cx, v - cy
        d = np.sqrt(dx * dx + dy * dy)
        col = palette[i % len(palette)]

        if i < 10:
            rad = rng.uniform(0.008, 0.015)
            core = np.exp(-((d / rad) ** 2))
            halo = np.exp(-((d / (rad * 3.4)) ** 2)) * 0.38
            # Razor 4-point arctic ice-crystal diffraction cross
            sp_h = np.exp(-((dy / (rad * 0.28)) ** 2)) * np.exp(-((dx / (rad * 4.6)) ** 2)) * 0.85
            sp_v = np.exp(-((dx / (rad * 0.28)) ** 2)) * np.exp(-((dy / (rad * 4.6)) ** 2)) * 0.85
            w = np.clip(core + halo + sp_h + sp_v, 0.0, 1.0) * rng.uniform(0.80, 1.0)
        else:
            rad = rng.uniform(0.003, 0.008)
            core = np.exp(-((d / rad) ** 2))
            halo = np.exp(-((d / (rad * 2.8)) ** 2)) * 0.34
            w = np.clip(core + halo, 0.0, 1.0) * rng.uniform(0.65, 1.0)

        c_mix = mix(col[None, None, :], col_white[None, None, :], np.clip((core * 0.85)[..., None], 0.0, 1.0))
        accum_rgb += c_mix * w[..., None]
        accum_a = 1.0 - (1.0 - accum_a) * (1.0 - np.clip(w, 0.0, 0.98))

    alpha = np.clip(accum_a * (1.0 - smoothstep(0.41, 0.47, rr_c)), 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=16)
    rgb = np.clip(accum_rgb / np.maximum(accum_a[..., None], 1e-4), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 7-8: CLOCKWORK BUTTERFLY


def make_butterfly_filigree_opal(size=1024, seed=3007):
    """7) Symmetrical ornate swallowtail wing art: antique bronze filigree lacework & iridescent morpho-opal panes.

    Aligned 1:1 with `clockwork_butterfly_wing` planar UVs (`x_flat = (u-0.5)*3.28`, `z_flat = (y_img-0.5)*2.56`).
    """
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    y_img = (yy + 0.5) / n  # 0=front/head (-Z), 1=rear/swallowtail (+Z)

    # Exact symmetric planar coordinates matching clockwork_butterfly_wing!
    xf = (u - 0.5) * 3.28
    ax = np.abs(xf)
    zf = (y_img - 0.5) * 2.56

    # --- Forewing exact silhouette mask (ax in [0.06..1.52], zf between z_lead and z_trail) ---
    u_fw = np.clip((ax - 0.07) / (1.52 - 0.07), 0.0, 1.2)
    z_lead = -0.22 - 0.84 * (np.minimum(u_fw, 1.0) ** 0.78) + 0.26 * (np.minimum(u_fw, 1.0) ** 2.6)
    z_trail = 0.18 - 0.24 * (np.minimum(u_fw, 1.0) ** 1.15) - 0.36 * (np.minimum(u_fw, 1.0) ** 3.2)
    v_fw = (zf - z_lead) / np.maximum(z_trail - z_lead, 0.05)
    x_max_fw = 1.52 * (1.0 - 0.18 * (np.clip(v_fw, 0.0, 1.0) ** 1.7))
    d_fw_lead = zf - z_lead
    d_fw_trail = z_trail - zf
    d_fw_tip = x_max_fw - ax
    d_fw_root = ax - 0.055
    fw_sdf = np.minimum.reduce([d_fw_lead, d_fw_trail, d_fw_tip * 0.85, d_fw_root * 2.5])
    fw_mask = smoothstep(-0.015, 0.025, fw_sdf)

    # --- Hindwing exact silhouette mask (with scalloped edge & iconic swallowtail streamer!) ---
    dx_h = ax - 0.05
    dz_h = zf - 0.06
    r_h = np.sqrt(dx_h * dx_h + dz_h * dz_h)
    ang_h = np.arctan2(dz_h, np.maximum(dx_h, 1e-5))
    v_hw = (ang_h - 0.08) / (math.pi * 0.44)
    v_hw_c = np.clip(v_hw, 0.0, 1.0)
    scallop = 0.045 * np.sin(v_hw_c * 5.0 * math.pi)
    tail = 0.38 * np.exp(-(((v_hw_c - 0.62) / 0.11) ** 2))
    r_out_hw = (0.98 - 0.16 * v_hw_c) * (0.86 + 0.14 * np.sin(v_hw_c * math.pi)) + scallop + tail
    hw_sdf = np.minimum.reduce([r_out_hw - r_h, (v_hw + 0.04) * 0.8, (1.04 - v_hw) * 0.8, r_h - 0.04])
    hw_mask = smoothstep(-0.015, 0.025, hw_sdf)

    # --- Central sculpted thorax & abdomen silhouette ---
    body_z_env = smoothstep(-0.50, -0.44, zf) * (1.0 - smoothstep(0.58, 0.64, zf))
    body_r = np.where((zf > -0.48) & (zf < 0.62), 0.085 * (np.maximum(0.0, np.sin(np.clip((zf + 0.48) / 1.10, 0.0, 1.0) * math.pi)) ** 0.55) + 0.015, -0.05)
    body_mask = smoothstep(-0.015, 0.015, body_r - ax) * body_z_env

    wing_sdf = np.maximum(fw_sdf, hw_sdf)
    wing_mask = np.clip(np.maximum.reduce([fw_mask, hw_mask, body_mask]), 0.0, 1.0)

    # --- Iridescent Morpho-Cyan & Fire-Opal Stained Glass Wing Panes ---
    irid_n = periodic_fbm(n, [(4.0, 1.0), (10.0, 0.5)], seed + 2)
    # Mirror noise symmetrically across x=0 so left and right wings match like a real jewel butterfly!
    irid_sym = 0.5 * (irid_n + irid_n[:, ::-1])

    c_deep_teal = np.array([12.0, 48.0, 96.0]) / 255.0
    c_morpho = np.array([18.0, 204.0, 248.0]) / 255.0
    c_opal_aqua = np.array([124.0, 252.0, 232.0]) / 255.0
    c_opal_rose = np.array([232.0, 134.0, 245.0]) / 255.0
    c_bronze_dark = np.array([34.0, 24.0, 16.0]) / 255.0
    c_bronze = np.array([196.0, 146.0, 58.0]) / 255.0
    c_gold_hi = np.array([255.0, 232.0, 152.0]) / 255.0

    # Rich radial Morpho-blue glow sweeping from inner wing heart toward jewel borders
    wing_r = np.sqrt((ax / 1.55) ** 2 + ((zf + 0.10) / 1.15) ** 2)
    opal_shift = np.clip(0.5 + 0.5 * np.sin(wing_r * 5.2 + irid_sym * 3.0), 0.0, 1.0)
    pane = mix(c_deep_teal[None, None, :], c_morpho[None, None, :], smoothstep(0.10, 0.65, 1.0 - wing_r * 0.55 + 0.25 * irid_sym)[..., None])
    pane = mix(pane, c_opal_aqua[None, None, :], smoothstep(0.45, 0.85, opal_shift * (1.0 - 0.35 * wing_r))[..., None])
    pane = mix(pane, c_opal_rose[None, None, :], smoothstep(0.68, 0.96, irid_sym * (0.4 + 0.6 * wing_r))[..., None])

    # --- Ornate Antique Bronze Clockwork Filigree Venation + Eyespot Gear Medallions ---
    # 1. Dark velvety bronze outer wing border frame (0.0 .. 0.11 inside wing edge)
    border_band = (1.0 - smoothstep(0.06, 0.13, wing_sdf)) * np.maximum(fw_mask, hw_mask)
    gold_trim = np.exp(-(((wing_sdf - 0.085) / 0.018) ** 2)) * np.maximum(fw_mask, hw_mask)

    # 2. Delicate anatomical butterfly wing veins radiating cleanly from thorax!
    # Forewing radial veins (7 veins fanning across v_fw)
    fw_vein_phase = np.abs(np.sin(np.clip(v_fw, 0.0, 1.0) * 6.0 * math.pi))
    fw_veins = np.exp(-((fw_vein_phase / 0.075) ** 2)) * fw_mask * smoothstep(0.06, 0.24, ax)
    # Curved filigree crossbar arch inside forewing
    fw_arch = np.exp(-(((wing_r - 0.52) / 0.018) ** 2)) * fw_mask

    # Hindwing radial veins + ornate clockwork gear-rosette eyespot!
    hw_vein_phase = np.abs(np.sin(v_hw_c * 5.0 * math.pi))
    hw_veins = np.exp(-((hw_vein_phase / 0.085) ** 2)) * hw_mask * smoothstep(0.10, 0.22, r_h)

    # Symmetric clockwork opal-gold eyespot rosettes on both forewing & hindwing!
    d_eye1 = np.sqrt((ax - 0.88) ** 2 + (zf + 0.36) ** 2)
    d_eye2 = np.sqrt((ax - 0.48) ** 2 + (zf - 0.52) ** 2)
    a_eye1 = np.arctan2(zf + 0.36, ax - 0.88)
    a_eye2 = np.arctan2(zf - 0.52, ax - 0.48)
    gear1 = (
        np.exp(-(((d_eye1 - 0.17) / 0.016) ** 2))
        + np.exp(-(((d_eye1 - 0.085) / 0.014) ** 2))
        + np.exp(-(((d_eye1 - (0.195 + 0.018 * np.cos(a_eye1 * 12.0))) / 0.012) ** 2)) * 0.85
    ) * fw_mask
    gear2 = (
        np.exp(-(((d_eye2 - 0.14) / 0.015) ** 2))
        + np.exp(-(((d_eye2 - 0.065) / 0.013) ** 2))
        + np.exp(-(((d_eye2 - (0.162 + 0.015 * np.cos(a_eye2 * 10.0))) / 0.011) ** 2)) * 0.85
    ) * hw_mask
    eye_jewel = np.exp(-((d_eye1 / 0.075) ** 2)) * fw_mask + np.exp(-((d_eye2 / 0.06) ** 2)) * hw_mask

    # Delicate pearl-opal lace dots along outer dark border
    dot_phase = (np.sin(zf * 22.0) * np.cos(ax * 22.0)) ** 2
    border_dots = np.exp(-(((wing_sdf - 0.042) / 0.016) ** 2)) * smoothstep(0.62, 0.88, dot_phase) * np.maximum(fw_mask, hw_mask)

    filigree = np.clip(np.maximum.reduce([gold_trim, fw_veins, fw_arch, hw_veins, gear1, gear2]), 0.0, 1.0)
    bronze_col = mix(c_bronze[None, None, :], c_gold_hi[None, None, :], np.clip((0.35 + 0.65 * irid_sym + 0.35 * gold_trim)[..., None], 0.0, 1.0))

    rgb = mix(pane, c_bronze_dark[None, None, :], np.clip((border_band * 0.86)[..., None], 0.0, 1.0))
    rgb = mix(rgb, c_opal_aqua[None, None, :], np.clip((eye_jewel * 0.92 + border_dots * 0.95)[..., None], 0.0, 1.0))
    rgb = mix(rgb, bronze_col, np.clip((filigree * 0.96)[..., None], 0.0, 1.0))
    # Sculpted metallic bronze thorax/abdomen body segments
    seg = 0.5 + 0.5 * np.cos(zf * 36.0)
    body_col = mix(c_bronze_dark[None, None, :], c_gold_hi[None, None, :], np.clip((0.45 + 0.45 * seg)[..., None], 0.0, 1.0))
    rgb = mix(rgb, body_col, body_mask[..., None])

    # Translucent glowing stained-opal panes (~0.84) with opaque bronze filigree & body (~0.98)
    alpha = np.clip((0.84 + 0.15 * np.maximum(filigree, body_mask)) * wing_mask, 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=14)
    return to_rgba_u8(rgb, alpha)


def make_butterfly_gold_pollen(size=1024, seed=3008):
    """8) Warm glowing 24k golden pollen dust & miniature star sparkle motes."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr_c = np.sqrt(u * u + v * v)

    rng = np.random.default_rng(seed + 23)
    palette = (
        np.array([255.0, 214.0, 74.0]) / 255.0,   # 24k gold
        np.array([255.0, 178.0, 44.0]) / 255.0,   # warm honey amber
        np.array([255.0, 242.0, 184.0]) / 255.0,  # champagne sparkle
    )
    col_white = np.array([255.0, 253.0, 238.0]) / 255.0

    accum_rgb = np.zeros((n, n, 3), dtype=np.float64)
    accum_a = np.zeros((n, n), dtype=np.float64)

    for i in range(46):
        ang = rng.uniform(0.0, 2.0 * math.pi)
        dist = (rng.uniform(0.0, 1.0) ** 0.72) * 0.37
        cx, cy = math.cos(ang) * dist, math.sin(ang) * dist
        dx, dy = u - cx, v - cy
        d = np.sqrt(dx * dx + dy * dy)
        col = palette[i % len(palette)]

        if i < 12:
            rad = rng.uniform(0.008, 0.018)
            core = np.exp(-((d / rad) ** 2))
            halo = np.exp(-((d / (rad * 3.0)) ** 2)) * 0.42
            star = (
                np.exp(-((dy / (rad * 0.25)) ** 2)) * np.exp(-((dx / (rad * 3.8)) ** 2))
                + np.exp(-((dx / (rad * 0.25)) ** 2)) * np.exp(-((dy / (rad * 3.8)) ** 2))
            ) * 0.78
            w = np.clip(core + halo + star, 0.0, 1.0) * rng.uniform(0.80, 1.0)
        else:
            rad = rng.uniform(0.004, 0.011)
            core = np.exp(-((d / rad) ** 2))
            halo = np.exp(-((d / (rad * 2.6)) ** 2)) * 0.38
            w = np.clip(core + halo, 0.0, 1.0) * rng.uniform(0.65, 0.96)

        c_mix = mix(col[None, None, :], col_white[None, None, :], np.clip((core * 0.88)[..., None], 0.0, 1.0))
        accum_rgb += c_mix * w[..., None]
        accum_a = 1.0 - (1.0 - accum_a) * (1.0 - np.clip(w, 0.0, 0.96))

    alpha = np.clip(accum_a * (1.0 - smoothstep(0.40, 0.47, rr_c)), 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=16)
    rgb = np.clip(accum_rgb / np.maximum(accum_a[..., None], 1e-4), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 9-10: BASALT CALDERA


def make_basalt_volcanic_crust(size=1024, seed=3009):
    """9) H+V seamless matte dark charcoal volcanic basalt with micro-pitted porous grain & incandescent cherry-orange crevices."""
    n = size
    # Angular polygonal basalt cooling fractures via periodic Worley (minimal warp -> crisp volcanic rock faces!)
    wx, wy = curl_field(n, 4.0, seed + 1)
    _, edge1 = periodic_worley(n, 18, seed + 2)
    _, edge2 = periodic_worley(n, 46, seed + 3)
    e1 = warp_periodic(edge1, wx * 0.018, wy * 0.018)
    e2 = warp_periodic(edge2, -wx * 0.014, wy * 0.014)

    # Porous vesicular volcanic basalt rock texture (matte charcoal + tiny gas-bubble pits)
    rock = periodic_fbm(n, [(5.0, 1.0), (14.0, 0.55), (34.0, 0.35), (72.0, 0.25)], seed + 4)
    pits = smoothstep(0.68, 0.86, periodic_fbm(n, [(38.0, 1.0), (80.0, 0.6)], seed + 5))

    # Deep incandescent volcanic ember crevices along major fractures
    crevice_heat = np.exp(-((e1 / 0.040) ** 2.2)) * (0.45 + 0.55 * periodic_fbm(n, [(3.0, 1.0), (8.0, 0.5)], seed + 6))
    crevice_core = np.exp(-((e1 / 0.015) ** 2.0)) * smoothstep(0.32, 0.72, crevice_heat)
    minor_crack = np.exp(-((e2 / 0.016) ** 2.0)) * 0.55

    col_pit = np.array([10.0, 11.0, 14.0]) / 255.0
    col_charcoal = np.array([28.0, 31.0, 38.0]) / 255.0
    col_basalt_hi = np.array([58.0, 62.0, 72.0]) / 255.0
    col_cherry = np.array([196.0, 28.0, 16.0]) / 255.0
    col_lava = np.array([255.0, 96.0, 14.0]) / 255.0
    col_incand = np.array([255.0, 214.0, 92.0]) / 255.0

    # Matte volcanic basalt rock body with dark micro-pits and subtle angular ridge highlights
    base = mix(col_charcoal[None, None, :], col_basalt_hi[None, None, :], np.clip((rock * 0.85)[..., None], 0.0, 1.0))
    base = mix(base, col_pit[None, None, :], np.clip((pits * 0.75 + minor_crack * 0.65)[..., None], 0.0, 1.0))

    # Layer deep glowing cherry-orange magma embers inside the basalt fault crevices!
    rgb = mix(base, col_cherry[None, None, :], np.clip((crevice_heat * 1.15)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_lava[None, None, :], np.clip((crevice_core * 1.25)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_incand[None, None, :], np.clip(((crevice_core ** 2.0) * 1.15)[..., None], 0.0, 1.0))

    alpha = np.full((n, n), 1.0, dtype=np.float64)
    return to_rgba_u8(rgb, alpha)


def make_magma_crust_veins_fb(cell=256, grid=4, seed=3010):
    """10) 4x4 @ 256px OneShot: Animated slow-pulsing incandescent volcanic magma fissures."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)

    wx, wy = curl_field(n, 3.0, seed + 1)
    _, e1 = periodic_worley(n, 9, seed + 2)
    _, e2 = periodic_worley(n, 20, seed + 3)
    e1_w = warp_periodic(e1, wx * 0.036, wy * 0.036)
    e2_w = warp_periodic(e2, -wx * 0.025, wy * 0.028)
    heat_n = periodic_fbm(n, [(4.0, 1.0), (10.0, 0.5)], seed + 4)

    col_crust = np.array([32.0, 14.0, 14.0]) / 255.0
    col_cherry = np.array([204.0, 28.0, 14.0]) / 255.0
    col_orange = np.array([255.0, 108.0, 16.0]) / 255.0
    col_white = np.array([255.0, 236.0, 152.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            rgb = np.broadcast_to(col_orange, (n, n, 3)).copy()
            alpha = np.zeros((n, n), dtype=np.float64)
        else:
            # Slow volcanic breathing pulse: fissures widen & brighten dramatically, then crust & cool!
            pulse = math.sin(min(1.0, frac / 0.88) * math.pi) ** 0.72
            fiss_w = 0.026 + 0.036 * pulse
            cr_main = np.exp(-((e1_w / fiss_w) ** 2.1))
            cr_core = np.exp(-((e1_w / (fiss_w * 0.42)) ** 2.0))
            cr_fine = np.exp(-((e2_w / (0.018 + 0.014 * pulse)) ** 2.0)) * 0.75 * pulse

            # Radial eruption spread envelope
            rad_env = 1.0 - smoothstep(0.24 + 0.16 * pulse, 0.45, rr + (heat_n - 0.5) * 0.08)
            fade = smoothstep(0.0, 0.10, frac + 0.04) * (1.0 - smoothstep(0.74, 0.98, frac))

            vein = np.clip(np.maximum(cr_main, cr_fine) * rad_env * fade, 0.0, 1.0)
            ember_glow = gaussian_filter(vein, 3.0) * 0.58 * fade * rad_env
            alpha = np.clip(np.maximum(vein * 1.15, ember_glow), 0.0, 1.0)
            alpha = enforce_cell_border_zero(alpha, pad=6)

            hot = np.clip(cr_core * (0.45 + 0.55 * heat_n) * pulse * rad_env, 0.0, 1.0)
            rgb = mix(col_crust[None, None, :], col_cherry[None, None, :], np.clip((ember_glow * 1.4 + vein * 0.75)[..., None], 0.0, 1.0))
            rgb = mix(rgb, col_orange[None, None, :], np.clip((vein * (0.65 + 0.35 * pulse))[..., None], 0.0, 1.0))
            rgb = mix(rgb, col_white[None, None, :], np.clip((hot * 1.45)[..., None], 0.0, 1.0))

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


# =========================================================================== 11-12: MYCELIUM


def make_mycelium_neural_veins(size=1024, seed=3011):
    """11) Organic branching bioluminescent cyan-amber fungal root network radiating from center."""
    n = size
    trunk_img = Image.new("L", (n, n), 0)
    fine_img = Image.new("L", (n, n), 0)
    node_img = Image.new("L", (n, n), 0)
    pen_t = ImageDraw.Draw(trunk_img)
    pen_f = ImageDraw.Draw(fine_img)
    pen_n = ImageDraw.Draw(node_img)

    rng = np.random.default_rng(seed + 31)
    cx, cy = n * 0.5, n * 0.5

    # Recursive organic curved hyphae growth from root heart outward (max_r <= 440px -> clean zero border!)
    def grow_branch(x, y, ang, length, width, depth, is_trunk):
        steps = max(8, int(length / 9.0))
        step_len = length / float(steps)
        ca = ang
        pts = [(x, y)]
        for s_i in range(1, steps + 1):
            ca += float(rng.uniform(-0.14, 0.14))
            nx = x + math.cos(ca) * step_len
            ny = y + math.sin(ca) * step_len
            if math.hypot(nx - cx, ny - cy) > 438.0:
                break
            x, y = nx, ny
            pts.append((x, y))
            # Fork secondary/tertiary hyphae along the path!
            if depth > 0 and s_i in (steps // 3, (2 * steps) // 3) and rng.random() < 0.85:
                fork_sign = -1.0 if (rng.random() < 0.5) else 1.0
                fork_ang = ca + fork_sign * float(rng.uniform(0.32, 0.68))
                grow_branch(x, y, fork_ang, length * float(rng.uniform(0.55, 0.76)), max(1.4, width * 0.62), depth - 1, False)
                # Glowing synaptic spore junction right at the fork!
                rad_n = max(3, int(round(width * 1.15)))
                pen_n.ellipse([x - rad_n, y - rad_n, x + rad_n, y + rad_n], fill=255)
        pen = pen_t if is_trunk else pen_f
        for i in range(len(pts) - 1):
            t_prog = i / max(1.0, float(len(pts) - 1))
            w_cur = max(1, int(round(width * (1.0 - 0.52 * t_prog))))
            val = int(round((245 if is_trunk else 210) * (1.0 - 0.35 * t_prog)))
            pen.line([pts[i], pts[i + 1]], fill=val, width=w_cur)
        # Luminous spore bud at tip
        if len(pts) > 2:
            tx, ty = pts[-1]
            r_tip = max(2, int(round(width * 0.95)))
            pen_n.ellipse([tx - r_tip, ty - r_tip, tx + r_tip, ty + r_tip], fill=235)

    # 11 primary organic hyphae trunks radiating asymmetrically from glowing fungal heart
    for i in range(11):
        a0 = i * (2.0 * math.pi / 11.0) + float(rng.uniform(-0.18, 0.18))
        grow_branch(cx, cy, a0, float(rng.uniform(290.0, 395.0)), float(rng.uniform(5.5, 7.5)), depth=2, is_trunk=True)

    # Warm central mycelium heart hub
    pen_n.ellipse([cx - 18, cy - 18, cx + 18, cy + 18], fill=255)

    tr = np.asarray(trunk_img, dtype=np.float64) / 255.0
    fn = np.asarray(fine_img, dtype=np.float64) / 255.0
    nd = np.asarray(node_img, dtype=np.float64) / 255.0

    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    rr = np.sqrt(((xx + 0.5) / n - 0.5) ** 2 + ((yy + 0.5) / n - 0.5) ** 2)
    mask = 1.0 - smoothstep(0.41, 0.47, rr)

    veins = np.clip(np.maximum(tr, fn * 0.88), 0.0, 1.0)
    glow = gaussian_filter(veins, 5.0) * 0.62 + gaussian_filter(nd, 6.0) * 0.72
    alpha = np.clip(np.maximum.reduce([veins, nd, glow]) * mask, 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=16)

    # Bioluminescent color transition: warm amber-gold mycelium heart & synaptic nodes -> electric cyan-teal outer tendrils!
    col_teal = np.array([16.0, 184.0, 178.0]) / 255.0
    col_cyan = np.array([42.0, 240.0, 255.0]) / 255.0
    col_amber = np.array([252.0, 178.0, 44.0]) / 255.0
    col_core = np.array([255.0, 248.0, 214.0]) / 255.0

    heart_t = 1.0 - smoothstep(0.06, 0.28, rr)
    rgb = mix(col_teal[None, None, :], col_cyan[None, None, :], np.clip((veins * 0.95 + glow * 0.45)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_amber[None, None, :], np.clip((heart_t * 0.90 + nd * 0.85 + gaussian_filter(nd, 3.0) * 0.45)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_core[None, None, :], np.clip((nd * 0.92 + (tr ** 2.0) * heart_t * 0.85)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


def make_mycelium_gill_glow(size=1024, seed=3012):
    """12) Radial fluted bioluminescent amber-gold & electric-teal mushroom gill pattern."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    # Organic subtle radial wobble so gills feel alive, not rigid CAD spokes
    fb = periodic_fbm(n, [(6.0, 1.0), (14.0, 0.45)], seed + 2)
    ang_w = ang + (fb - 0.5) * 0.045

    # Primary 36 full-length mushroom lamellae + 36 interleaved shorter outer lamellulae!
    g_pri = (0.5 + 0.5 * np.cos(ang_w * 36.0)) ** 3.2
    g_sec = (0.5 + 0.5 * np.cos(ang_w * 36.0 + math.pi)) ** 4.0 * smoothstep(0.18, 0.30, rr)
    gills = np.clip(np.maximum(g_pri, g_sec * 0.86), 0.0, 1.0)

    # Fluted scalloped outer cap margin (matching 14-lobe mycelium_canopy_cluster cap rim!)
    r_rim = 0.435 + 0.018 * np.cos(ang * 14.0)
    inner_hub = smoothstep(0.045, 0.088, rr)
    outer_env = 1.0 - smoothstep(r_rim - 0.032, r_rim, rr)
    # Soft glowing outer translucent cap rim halo
    rim_glow = np.exp(-(((rr - (r_rim - 0.028)) / 0.022) ** 2)) * 0.78

    # Tiny luminous spore beads nestled along the glowing gill ridges (strictly inside outer cap rim!)
    spores = ((0.5 + 0.5 * np.cos(rr * 88.0 + fb * 4.0)) ** 7.0) * gills * smoothstep(0.10, 0.35, rr) * outer_env

    body = (0.28 + 0.72 * gills) * inner_hub * outer_env
    alpha = np.clip(np.maximum(body * 0.94, rim_glow * outer_env) + spores * 0.35, 0.0, 1.0)
    # Warm glowing stem attachment ring at very center
    hub_glow = np.exp(-((rr / 0.075) ** 2)) * 0.88
    alpha = np.clip(np.maximum(alpha, hub_glow), 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=16)

    # Rich amber-gold inner core -> electric teal & bioluminescent cyan outer fluted gills!
    col_deep = np.array([10.0, 42.0, 56.0]) / 255.0
    col_teal = np.array([18.0, 206.0, 194.0]) / 255.0
    col_cyan = np.array([72.0, 246.0, 255.0]) / 255.0
    col_amber = np.array([255.0, 186.0, 46.0]) / 255.0
    col_cream = np.array([255.0, 248.0, 212.0]) / 255.0

    r_norm = np.clip(rr / 0.44, 0.0, 1.0)
    gill_col = mix(col_amber[None, None, :], col_teal[None, None, :], smoothstep(0.16, 0.62, r_norm)[..., None])
    gill_col = mix(gill_col, col_cyan[None, None, :], smoothstep(0.56, 0.94, r_norm)[..., None])

    rgb = mix(col_deep[None, None, :], gill_col, np.clip((0.28 + 0.88 * gills + 0.6 * rim_glow + 0.7 * hub_glow)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_cream[None, None, :], np.clip(((gills ** 2.2) * (1.0 - 0.55 * r_norm) * 0.72 + spores * 0.9 + hub_glow * 0.65)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


# =========================================================================== REGISTRY & CLI


GENERATORS = {
    "orrery_brass_engravings": make_orrery_brass_engravings,
    "orrery_star_chart_lines": make_orrery_star_chart_lines,
    "kintsugi_gold_veins": make_kintsugi_gold_veins,
    "kintsugi_crack_glow_fb": make_kintsugi_crack_glow_fb,
    "aurora_shimmer_curtain": make_aurora_shimmer_curtain,
    "aurora_star_dust": make_aurora_star_dust,
    "butterfly_filigree_opal": make_butterfly_filigree_opal,
    "butterfly_gold_pollen": make_butterfly_gold_pollen,
    "basalt_volcanic_crust": make_basalt_volcanic_crust,
    "magma_crust_veins_fb": make_magma_crust_veins_fb,
    "mycelium_neural_veins": make_mycelium_neural_veins,
    "mycelium_gill_glow": make_mycelium_gill_glow,
}


def write_spec(name, meta, specs_dir):
    os.makedirs(specs_dir, exist_ok=True)
    spec = {
        "schema": 1,
        "engine": "procedural",
        "name": name,
        "concept": meta["concept"],
        "about": meta["about"],
        "size": meta["size"],
        "grid": meta["grid"],
        "frames": meta["frames"],
        "tiling": meta["tiling"],
        "tiling_axes": meta["tiling_axes"],
        "mode": meta["mode"],
        "baker": "kit/vfx/masterpiece_bakers.py",
    }
    path = os.path.join(specs_dir, f"{name}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, indent=2)
        fh.write("\n")
    return path


def update_registry(reg_path, entries):
    os.makedirs(os.path.dirname(reg_path) or ".", exist_ok=True)
    reg = {}
    if os.path.isfile(reg_path):
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
    for name, meta in entries.items():
        existing_id = ""
        if isinstance(reg.get(name), dict):
            existing_id = str(reg[name].get("id") or "")
        reg[name] = {
            "id": existing_id,
            "file": f"build/textures/{name}.png",
            "grid": meta["grid"],
            "fallback": meta["fallback"],
        }
    reg_sorted = {k: reg[k] for k in sorted(reg.keys())}
    tmp_path = reg_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(reg_sorted, fh, indent=2)
        fh.write("\n")
    os.replace(tmp_path, reg_path)
    return len(reg_sorted)


def bake(names=None, out_dir=DEFAULT_OUT, specs_dir=DEFAULT_SPECS, reg_path=DEFAULT_REGISTRY):
    targets = list(names) if names else list(TEXTURES.keys())
    unknown = [n for n in targets if n not in GENERATORS]
    if unknown:
        raise ValueError(f"Unknown masterpiece texture(s): {unknown}")
    os.makedirs(out_dir, exist_ok=True)
    results = []
    reg_entries = {}
    for name in targets:
        meta = TEXTURES[name]
        arr = GENERATORS[name]()
        png_path = os.path.join(out_dir, f"{name}.png")
        Image.fromarray(arr, "RGBA").save(png_path, optimize=True)
        spec_path = write_spec(name, meta, specs_dir)
        reg_entries[name] = meta
        results.append(
            {
                "name": name,
                "concept": meta["concept"],
                "file": f"build/textures/{name}.png",
                "spec": os.path.relpath(spec_path, os.path.dirname(os.path.dirname(specs_dir)) or ".").replace("\\", "/"),
                "shape": list(arr.shape),
                "grid": meta["grid"],
                "tiling": meta["tiling"],
                "max_border_alpha": int(border_alpha_max(arr)),
                "max_alpha": int(arr[..., 3].max()),
            }
        )
    total = update_registry(reg_path, reg_entries)
    return {
        "schema": 1,
        "status": "pass",
        "summary": f"masterpiece_bakers: baked {len(results)} masterpiece texture(s) (registry={total})",
        "next_action": "Visually inspect generated PNGs via read_file over dark and studio-light backdrops",
        "textures": results,
        "registry_count": total,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bake 12 Masterpiece Collection Parallax VFX textures")
    ap.add_argument("names", nargs="*", help="Optional subset of texture names to bake")
    ap.add_argument("--out", default=DEFAULT_OUT, help="Output PNG directory (default: build/textures)")
    ap.add_argument("--specs", default=DEFAULT_SPECS, help="Output spec JSON directory (default: assets/textures)")
    ap.add_argument("--registry", default=DEFAULT_REGISTRY, help="Registry JSON path (default: assets/effects/_textures.json)")
    args = ap.parse_args(argv)
    report = bake(names=args.names or None, out_dir=args.out, specs_dir=args.specs, reg_path=args.registry)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
