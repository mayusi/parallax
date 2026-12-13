#!/usr/bin/env python3
"""v4_bakers.py — Parallax VFX v4.0 Complex Engine Texture & Flipbook Baker.

Generates 8 museum-grade, 100% deterministic 1024x1024 straight-RGBA textures
and atomically registers them in `assets/effects/_textures.json` (214 -> 222,
`max_border_alpha == 0` on all non-tiling sheets and flipbook cells):

  1. leviathan_scales_gold      (1024x1024 H+V seamless obsidian-indigo dragon scales trimmed in hammered 24k gold)
  2. ink_whisker_ribbon         (1024x1024 feathered sumi-ink & liquid-gold dragon whisker streamer)
  3. mirror_crack_voronoi       (1024x1024 crisp silver-violet Voronoi mirror fracture lines)
  4. void_portal_burn_fb        (4x4 @ 256px OneShot burning violet-gold dimensional rift edge)
  5. forged_ember_chain         (1024x1024 H+V seamless hammered charred iron with glowing crimson-orange seams)
  6. singularity_accretion_dust (1024x1024 H+V seamless swirling indigo/silver/ember cosmic dust)
  7. stained_shatter_glass      (1024x1024 faceted ruby-sapphire-gold beveled stained glass shard art)
  8. relativistic_jet_beam      (1024x1024 feathered luminous polar astrophysical jet beam with Mach shock diamonds)

Usage:
    python kit/vfx/v4_bakers.py [--out build/textures] [--specs assets/textures]
                                [--registry assets/effects/_textures.json] [name ...]
"""

import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image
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
    "leviathan_scales_gold": {
        "concept": "leviathan",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "H+V seamless overlapping obsidian-indigo celestial dragon scales trimmed in hammered 24k gold",
    },
    "ink_whisker_ribbon": {
        "concept": "leviathan",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Feathered sumi-ink calligraphy brushstroke and luminous liquid-gold whisker streamer",
    },
    "mirror_crack_voronoi": {
        "concept": "mirror_dimension",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Crisp silver-violet Voronoi mirror fracture lines with prismatic specular edges",
    },
    "void_portal_burn_fb": {
        "concept": "mirror_dimension",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/fire_main.dds",
        "about": "4x4 OneShot burning ultraviolet-violet and incandescent 24k gold dimensional rift frontier",
    },
    "forged_ember_chain": {
        "concept": "chain_whip",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless hammered charred gothic iron with glowing crimson-orange forge-heat seams",
    },
    "singularity_accretion_dust": {
        "concept": "singularity",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless swirling indigo, starlight-silver, and ember cosmic accretion dust streams",
    },
    "stained_shatter_glass": {
        "concept": "mirror_dimension",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Faceted backlit ruby, sapphire, and amber-gold beveled stained-glass cathedral shard art",
    },
    "relativistic_jet_beam": {
        "concept": "singularity",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Feathered luminous polar astrophysical jet beam with periodic glowing Mach shock diamonds",
    },
}


# =========================================================================== 1-2: LEVIATHAN


def make_leviathan_scales_gold(size=1024, seed=4001):
    """1) H+V seamless overlapping obsidian-indigo celestial dragon scales trimmed in hammered 24k gold."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n

    # Periodic 10x10 staggered half-offset dragon scale lattice (100% H+V seamless!)
    nx_s, ny_s = 10.0, 10.0
    gx = u * nx_s
    gy = v * ny_s

    # Evaluate overlapping scale rows (back-to-front painter layering so upper scales overlap lower scales cleanly!)
    best_depth = np.full((n, n), -1e9, dtype=np.float64)
    best_d = np.ones((n, n), dtype=np.float64)
    best_lx = np.zeros((n, n), dtype=np.float64)
    best_ly = np.zeros((n, n), dtype=np.float64)

    # Check 3 neighboring row offsets (dy in -1, 0, +1) and 2 column offsets to resolve exact scale overlap!
    for r_off in (-1, 0, 1):
        row_idx = np.floor(gy) + r_off
        # Half-cell horizontal stagger on odd rows (mod 2 wraps cleanly because ny_s=10 is even!)
        stagger = 0.5 * (row_idx.astype(np.int64) & 1)
        for c_off in (-1, 0, 1):
            col_idx = np.floor(gx - stagger) + c_off
            cx = col_idx + stagger + 0.5
            cy = row_idx + 0.5
            lx = gx - cx
            ly = gy - cy
            # Pointed arched celestial dragon scale SDF (shield-leaf contour!)
            scale_r = np.sqrt((lx / 0.56) ** 2 + ((ly - 0.08) / 0.66) ** 2) - 0.10 * np.maximum(0.0, ly) * (1.0 - np.abs(lx) * 1.4)
            inside = scale_r <= 1.0
            # Higher row_idx overlaps lower row_idx (or vice-versa for imbricated armor!)
            depth = -row_idx
            better = inside & (depth > best_depth)
            best_depth = np.where(better, depth, best_depth)
            best_d = np.where(better, scale_r, best_d)
            best_lx = np.where(better, lx, best_lx)
            best_ly = np.where(better, ly, best_ly)

    # Fine hammered metal & obsidian iridescence micro-grain
    hammer = periodic_fbm(n, [(12.0, 1.0), (28.0, 0.55), (56.0, 0.25)], seed + 2)
    irid = periodic_fbm(n, [(3.0, 1.0), (7.0, 0.5)], seed + 3)

    # Raised central spine ridge on each dragon scale + beveled gold trim rim + recessed shadow lip!
    edge_dist = np.clip(1.0 - best_d, 0.0, 1.0)
    gold_rim = np.exp(-(((edge_dist - 0.085) / 0.055) ** 2))
    outer_shadow = 1.0 - smoothstep(0.0, 0.045, edge_dist)
    center_keel = np.exp(-((best_lx / 0.085) ** 2)) * smoothstep(0.08, 0.45, edge_dist) * (0.45 + 0.55 * hammer)
    dome_shade = smoothstep(0.06, 0.72, edge_dist)

    col_pitch = np.array([6.0, 8.0, 18.0]) / 255.0
    col_obsidian = np.array([14.0, 22.0, 48.0]) / 255.0
    col_indigo = np.array([34.0, 62.0, 138.0]) / 255.0
    col_teal = np.array([32.0, 136.0, 178.0]) / 255.0
    col_gold_deep = np.array([186.0, 128.0, 28.0]) / 255.0
    col_gold_24k = np.array([252.0, 208.0, 78.0]) / 255.0
    col_gold_hi = np.array([255.0, 246.0, 198.0]) / 255.0

    # Deep iridescent obsidian-indigo scale body
    scale_col = mix(col_obsidian[None, None, :], col_indigo[None, None, :], np.clip((dome_shade * 0.85 + 0.25 * hammer)[..., None], 0.0, 1.0))
    scale_col = mix(scale_col, col_teal[None, None, :], np.clip((center_keel * 0.55 + dome_shade * irid * 0.45)[..., None], 0.0, 1.0))

    # Hammered 24k gold trim around every scale lip + fine gold highlight along central spine keel
    gold_col = mix(col_gold_deep[None, None, :], col_gold_24k[None, None, :], np.clip((0.35 + 0.65 * hammer)[..., None], 0.0, 1.0))
    gold_col = mix(gold_col, col_gold_hi[None, None, :], np.clip(((gold_rim ** 1.8) * (0.4 + 0.6 * hammer))[..., None], 0.0, 1.0))

    rgb = mix(scale_col, gold_col, np.clip((gold_rim * 1.15 + center_keel * 0.35)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_pitch[None, None, :], np.clip((outer_shadow * 0.92)[..., None], 0.0, 1.0))

    alpha = np.full((n, n), 1.0, dtype=np.float64)
    return to_rgba_u8(rgb, alpha)


def make_ink_whisker_ribbon(size=1024, seed=4002):
    """2) Feathered sumi-ink & liquid-gold dragon whisker streamer (max_border_alpha == 0)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # 0=root -> 1=delicate whip tip

    # Graceful S-curved calligraphy whisker centerline
    c_u = 0.5 + 0.068 * np.sin(v * 2.5 * math.pi + 0.2) * (0.2 + 0.8 * v) + 0.025 * np.sin(v * 5.8 * math.pi)
    du = u - c_u
    ad = np.abs(du)

    # Dry-brush calligraphy bristle striations along the ribbon length (aspect_x > aspect_y => vertical streaks!)
    bristle = periodic_fbm(n, [(12.0, 1.0), (28.0, 0.6), (56.0, 0.35)], seed + 2, aspect_x=6.0, aspect_y=1.0)
    wash = periodic_fbm(n, [(4.0, 1.0), (10.0, 0.5)], seed + 3)

    # Smooth tapering stroke envelope (strict zero top & bottom!)
    v_env = smoothstep(0.03, 0.13, v) * (1.0 - smoothstep(0.80, 0.96, v))
    w_ink = (0.105 * (1.0 - 0.72 * v) + 0.016) * (0.72 + 0.45 * bristle)

    # Bold sumi-ink calligraphy body with feathered dry-brush bristle wisps
    ink_core = 1.0 - smoothstep(w_ink * 0.45, w_ink, ad)
    ink_feather = np.exp(-((ad / np.maximum(w_ink * 1.45, 0.006)) ** 1.6)) * (bristle ** 1.4) * 0.78
    ink_mask = np.clip(np.maximum(ink_core, ink_feather), 0.0, 1.0)

    # Intertwined luminous 24k liquid-gold filament weaving delicately along & around the ink whisker!
    gold_u1 = c_u + 0.032 * np.sin(v * 7.0 * math.pi) * (1.0 - 0.55 * v)
    gold_u2 = c_u - 0.024 * np.cos(v * 5.0 * math.pi + 0.6) * (1.0 - 0.50 * v)
    g1 = np.exp(-(((u - gold_u1) / (0.013 * (1.0 - 0.45 * v) + 0.004)) ** 2))
    g2 = np.exp(-(((u - gold_u2) / (0.008 * (1.0 - 0.45 * v) + 0.003)) ** 2)) * 0.85
    gold_glow = np.exp(-(((u - gold_u1) / 0.038) ** 2)) * 0.42
    gold_mask = np.clip(g1 + g2, 0.0, 1.0)

    alpha = np.clip(np.maximum.reduce([ink_mask * 0.96, gold_mask, gold_glow]) * v_env, 0.0, 1.0)
    alpha *= 1.0 - smoothstep(0.32, 0.45, np.abs(u - 0.5))
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_sumi = np.array([10.0, 11.0, 18.0]) / 255.0
    col_slate = np.array([34.0, 38.0, 56.0]) / 255.0
    col_gold = np.array([248.0, 194.0, 54.0]) / 255.0
    col_white = np.array([255.0, 248.0, 214.0]) / 255.0

    rgb = mix(col_sumi[None, None, :], col_slate[None, None, :], np.clip((wash * 0.45 + ink_feather * 0.35)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_gold[None, None, :], np.clip((gold_mask * 1.15 + gold_glow * 0.75)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip(((g1 ** 1.8) * 0.95)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 3-4: MIRROR DIMENSION


def make_mirror_crack_voronoi(size=1024, seed=4003):
    """3) Crisp silver-violet Voronoi mirror fracture lines with prismatic specular edges."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)

    # Sharp crisp Voronoi crystalline fracture lines (primary bold cracks + fine secondary spiderweb splinters!)
    _, e1 = periodic_worley(n, 22, seed + 1)
    _, e2 = periodic_worley(n, 54, seed + 2)

    # Slight off-center impact density falloff so cracks radiate dramatically from the shatter epicentre
    r_imp = np.sqrt((u - 0.04) ** 2 + (v + 0.03) ** 2)
    imp_w = 1.0 - smoothstep(0.18, 0.44, r_imp)

    crack_pri = np.exp(-((e1 / (0.012 + 0.010 * imp_w)) ** 1.85))
    crack_sec = np.exp(-((e2 / 0.009) ** 1.80)) * 0.72 * (0.35 + 0.65 * imp_w)
    # Chromatic violet prismatic bevel offset 3px from the razor silver mirror crack!
    prism_l = np.roll(crack_pri, 3, axis=1) * 0.65
    prism_r = np.roll(crack_pri, -3, axis=1) * 0.58
    cracks = np.clip(np.maximum(crack_pri, crack_sec), 0.0, 1.0)
    glow = gaussian_filter(cracks, 3.0) * 0.48

    # Clean radial boundary falloff (strict zero border!)
    mask = 1.0 - smoothstep(0.37, 0.46, rr)
    alpha = np.clip(np.maximum.reduce([cracks * 1.08, prism_l * 0.72, prism_r * 0.72, glow]) * mask, 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_violet = np.array([138.0, 74.0, 255.0]) / 255.0
    col_cyan = np.array([116.0, 226.0, 255.0]) / 255.0
    col_silver = np.array([224.0, 232.0, 248.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    rgb = mix(col_violet[None, None, :], col_cyan[None, None, :], np.clip((prism_r * 1.15)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_silver[None, None, :], np.clip((glow * 0.8 + cracks * 0.75)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip((crack_pri * 1.25 + crack_sec * 0.65)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


def make_void_portal_burn_fb(cell=256, grid=4, seed=4004):
    """4) 4x4 @ 256px OneShot: Burning violet-gold dimensional rift frontier tearing open & evaporating."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    wx, wy = curl_field(n, 3.0, seed + 1)
    fb_base = periodic_fbm(n, [(4.0, 1.0), (9.0, 0.55), (18.0, 0.25)], seed + 2)
    fb_w = warp_periodic(fb_base, wx * 0.06, wy * 0.06)

    col_void = np.array([42.0, 12.0, 88.0]) / 255.0
    col_violet = np.array([154.0, 62.0, 255.0]) / 255.0
    col_gold = np.array([255.0, 198.0, 58.0]) / 255.0
    col_white = np.array([255.0, 248.0, 224.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            rgb = np.broadcast_to(col_violet, (n, n, 3)).copy()
            alpha = np.zeros((n, n), dtype=np.float64)
        else:
            # Rift radius tears rapidly open (0.04 -> 0.34), burns fiercely with jagged angular tongues, then fragments!
            r_ring = 0.045 + 0.30 * (1.0 - (1.0 - min(1.0, frac / 0.72)) ** 2.6)
            # Dynamic swirling dimensional warp along ring frontier
            shift = int(round(frac * 28.0))
            turb = np.roll(fb_w, shift, axis=1)
            r_warp = rr + (turb - 0.5) * 0.13 + 0.025 * np.sin(ang * 5.0 - frac * 6.0)

            band_w = 0.042 + 0.022 * math.sin(frac * math.pi)
            ring_core = np.exp(-(((r_warp - r_ring) / (band_w * 0.42)) ** 2))
            ring_violet = np.exp(-(((r_warp - r_ring) / (band_w * 1.35)) ** 2)) * 0.85

            # Late-stage fragmentation dissolve into crackling embers (frames 10..14)
            erode_th = smoothstep(0.60, 0.96, frac)
            survive = smoothstep(erode_th - 0.10, erode_th + 0.10, turb)
            fade = smoothstep(0.0, 0.08, frac + 0.04) * (1.0 - smoothstep(0.80, 0.99, frac))
            outer_cut = 1.0 - smoothstep(0.39, 0.46, rr)

            core = ring_core * survive * fade * outer_cut
            flame = ring_violet * (0.45 + 0.55 * survive) * fade * outer_cut
            alpha = np.clip(np.maximum(core * 1.2, flame), 0.0, 1.0)
            alpha = enforce_cell_border_zero(alpha, pad=6)

            # Outer violet dimensional plasma -> hot molten 24k gold burn edge -> white-gold spark core!
            rgb = mix(col_void[None, None, :], col_violet[None, None, :], np.clip((flame * 1.3)[..., None], 0.0, 1.0))
            rgb = mix(rgb, col_gold[None, None, :], np.clip((core * 1.15 + (turb > 0.62) * flame * 0.45)[..., None], 0.0, 1.0))
            rgb = mix(rgb, col_white[None, None, :], np.clip(((core ** 1.8) * 1.15)[..., None], 0.0, 1.0))

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


# =========================================================================== 5-6: CHAIN & SINGULARITY


def make_forged_ember_chain(size=1024, seed=4005):
    """5) H+V seamless hammered charred gothic iron with glowing crimson-orange forge-heat seams."""
    n = size
    # Periodic Worley hammer-peen dimples + forged thermal fissure seams!
    f_peen, _ = periodic_worley(n, 44, seed + 1)
    wx, wy = curl_field(n, 4.0, seed + 2)
    _, e_seam = periodic_worley(n, 16, seed + 3)
    seam_w = warp_periodic(e_seam, wx * 0.024, wy * 0.024)

    iron_grain = periodic_fbm(n, [(6.0, 1.0), (16.0, 0.55), (38.0, 0.35)], seed + 4)
    heat_mod = periodic_fbm(n, [(3.0, 1.0), (8.0, 0.5)], seed + 5)

    # Hammered iron relief highlight on peen ridges + recessed charcoal dimples
    peen_hi = smoothstep(0.32, 0.78, f_peen)
    # Incandescent forge-heat glowing seams pulsing through forged iron plates
    ember = np.exp(-((seam_w / 0.036) ** 2.1)) * (0.48 + 0.52 * heat_mod)
    ember_core = np.exp(-((seam_w / 0.014) ** 2.0)) * smoothstep(0.30, 0.72, ember)

    col_char = np.array([16.0, 18.0, 24.0]) / 255.0
    col_iron = np.array([62.0, 68.0, 82.0]) / 255.0
    col_steel_hi = np.array([138.0, 148.0, 168.0]) / 255.0
    col_crimson = np.array([198.0, 24.0, 18.0]) / 255.0
    col_orange = np.array([255.0, 102.0, 18.0]) / 255.0
    col_molten = np.array([255.0, 226.0, 120.0]) / 255.0

    rgb = mix(col_char[None, None, :], col_iron[None, None, :], np.clip((0.35 + 0.50 * peen_hi + 0.25 * iron_grain)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_steel_hi[None, None, :], np.clip(((peen_hi ** 2.8) * iron_grain * 0.85)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_crimson[None, None, :], np.clip((ember * 1.2)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_orange[None, None, :], np.clip((ember_core * 1.25)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_molten[None, None, :], np.clip(((ember_core ** 1.9) * 1.15)[..., None], 0.0, 1.0))

    alpha = np.full((n, n), 1.0, dtype=np.float64)
    return to_rgba_u8(rgb, alpha)


def make_singularity_accretion_dust(size=1024, seed=4006):
    """6) H+V seamless swirling indigo/silver/ember cosmic accretion dust streams."""
    n = size
    wx, wy = curl_field(n, 3.0, seed + 1)
    # Horizontal orbital accretion streams (aspect_x < aspect_y => horizontal swept flow!)
    stream1 = periodic_fbm(n, [(4.0, 1.0), (10.0, 0.55), (22.0, 0.28)], seed + 2, aspect_x=1.0, aspect_y=4.5)
    stream2 = periodic_fbm(n, [(6.0, 1.0), (16.0, 0.5)], seed + 3, aspect_x=1.0, aspect_y=6.0)
    swirl1 = warp_periodic(stream1, wx * 0.055, wy * 0.025)
    swirl2 = warp_periodic(stream2, -wx * 0.042, wy * 0.020)

    # Crisp swirling bright dust filaments + subtle ember accretion lanes + pinpoint cosmic stars!
    filaments = smoothstep(0.38, 0.82, swirl1)
    silver_whips = smoothstep(0.56, 0.88, swirl2)
    ember_lanes = smoothstep(0.50, 0.84, swirl1 * (1.0 - swirl2 * 0.55)) * smoothstep(0.42, 0.72, periodic_fbm(n, [(3.0, 1.0), (7.0, 0.5)], seed + 4))

    rng = np.random.default_rng(seed + 19)
    stars = (rng.uniform(0.0, 1.0, size=(n, n)) > 0.9965).astype(np.float64)
    stars = np.clip(gaussian_filter(stars, 1.0, mode="wrap") * 5.5, 0.0, 1.0)

    col_space = np.array([8.0, 10.0, 26.0]) / 255.0
    col_indigo = np.array([56.0, 44.0, 152.0]) / 255.0
    col_ember = np.array([248.0, 118.0, 32.0]) / 255.0
    col_silver = np.array([218.0, 232.0, 255.0]) / 255.0
    col_white = np.array([255.0, 252.0, 246.0]) / 255.0

    rgb = mix(col_space[None, None, :], col_indigo[None, None, :], np.clip((filaments * 0.95 + swirl1 * 0.35)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_ember[None, None, :], np.clip((ember_lanes * 0.95)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_silver[None, None, :], np.clip((silver_whips * 0.92)[..., None], 0.0, 1.0))
    rgb = np.clip(rgb + col_white[None, None, :] * (stars * 0.95)[..., None], 0.0, 1.0)

    alpha = np.clip(0.18 + 0.62 * filaments + 0.55 * silver_whips + 0.45 * ember_lanes + stars * 0.8, 0.0, 0.96)
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 7-8: SHATTER GLASS & RELATIVISTIC JET


def make_stained_shatter_glass(size=1024, seed=4007):
    """7) Faceted backlit ruby-sapphire-gold beveled stained glass shard art (max_border_alpha == 0)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5

    # Jagged asymmetric 7-vertex stained-glass cathedral shard silhouette!
    ang = np.arctan2(v, u)
    rr = np.sqrt(u * u + v * v)
    # Polygonal crystal shard boundary built from 7 plane half-spaces (razor-sharp faceted silhouette!)
    planes = (
        (0.00, 0.98, 0.36),
        (0.82, 0.56, 0.34),
        (0.95, -0.32, 0.32),
        (0.42, -0.90, 0.37),
        (-0.55, -0.84, 0.35),
        (-0.96, -0.18, 0.31),
        (-0.74, 0.68, 0.36),
    )
    sdf = np.full((n, n), 1e9, dtype=np.float64)
    for nx, ny, dist in planes:
        sdf = np.minimum(sdf, dist - (u * nx + v * ny))
    shard_mask = smoothstep(-0.004, 0.006, sdf)

    # Internal Voronoi jewel-toned stained-glass sub-facets with deterministic ruby / sapphire / gold assignment!
    rng = np.random.default_rng(seed + 13)
    n_cells = 18
    pts_x = rng.uniform(-0.36, 0.36, size=n_cells)
    pts_y = rng.uniform(-0.36, 0.36, size=n_cells)
    palette = (
        np.array([232.0, 24.0, 68.0]) / 255.0,    # cathedral ruby
        np.array([28.0, 108.0, 248.0]) / 255.0,   # Chartres sapphire
        np.array([252.0, 186.0, 28.0]) / 255.0,   # sunlit amber-gold
    )

    d1 = np.full((n, n), 1e9, dtype=np.float64)
    d2 = np.full((n, n), 1e9, dtype=np.float64)
    cid = np.zeros((n, n), dtype=np.int32)
    for i in range(n_cells):
        d = np.sqrt((u - pts_x[i]) ** 2 + (v - pts_y[i]) ** 2)
        m1 = d < d1
        d2 = np.where(m1, d1, np.minimum(d2, d))
        cid = np.where(m1, i, cid)
        d1 = np.where(m1, d, d1)

    edge_v = d2 - d1
    lead_line = 1.0 - smoothstep(0.004, 0.011, edge_v)
    bevel_glint = np.exp(-(((edge_v - 0.016) / 0.009) ** 2)) * 0.82
    outer_bevel = np.exp(-(((sdf - 0.014) / 0.011) ** 2)) * shard_mask

    glass_tex = periodic_fbm(n, [(8.0, 1.0), (20.0, 0.45)], seed + 5)
    # Assign jewel color per Voronoi facet
    rgb = np.zeros((n, n, 3), dtype=np.float64)
    for ci, col in enumerate(palette):
        m = (cid % 3 == ci)[..., None]
        rgb = np.where(m, col[None, None, :], rgb)

    # Backlit stained-glass center transmission + diagonal prism sheen + dark lead cames + bright bevel glints!
    sheen = np.exp(-((((u + v) - 0.04) / 0.14) ** 2)) * 0.48
    rgb = np.clip(rgb * (0.78 + 0.38 * glass_tex)[..., None] + sheen[..., None], 0.0, 1.0)
    col_lead = np.array([20.0, 18.0, 28.0]) / 255.0
    col_hi = np.array([255.0, 250.0, 240.0]) / 255.0
    rgb = mix(rgb, col_hi[None, None, :], np.clip((bevel_glint * 0.72 + outer_bevel * 0.92)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_lead[None, None, :], np.clip((lead_line * 0.92)[..., None], 0.0, 1.0))

    alpha = np.clip((0.84 + 0.15 * np.maximum(lead_line, outer_bevel)) * shard_mask, 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=16)
    return to_rgba_u8(rgb, alpha)


def make_relativistic_jet_beam(size=1024, seed=4008):
    """8) Feathered luminous polar astrophysical jet beam with 5 periodic glowing Mach shock diamonds."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # 0=polar launch nozzle -> 1=collimated far-field jet
    du = u - 0.5
    ad = np.abs(du)

    # Vertical relativistic plasma streaks (aspect_x > aspect_y => vertical streaks!)
    plasma = periodic_fbm(n, [(8.0, 1.0), (20.0, 0.55), (42.0, 0.25)], seed + 2, aspect_x=5.0, aspect_y=1.0)

    # Collimated parabolic jet envelope flaring subtly from base nozzle -> upper plume
    w_core = 0.032 + 0.022 * v
    w_sheath = 0.095 + 0.075 * v
    v_env = smoothstep(0.03, 0.12, v) * (1.0 - smoothstep(0.76, 0.96, v))
    h_env = 1.0 - smoothstep(0.28, 0.44, ad)

    core = np.exp(-((ad / w_core) ** 2.0))
    sheath = np.exp(-((ad / w_sheath) ** 1.75)) * (0.55 + 0.45 * plasma) * 0.72

    # 5 crisp periodic astrophysical Mach shock-diamond compression nodes along the beam axis!
    diamonds = np.zeros((n, n), dtype=np.float64)
    for d_i in range(5):
        vc = 0.18 + d_i * 0.155
        # Diamond-shaped shock wave (|du|/rx + |v-vc|/ry)
        rx = 0.055 + 0.012 * d_i
        ry = 0.048 + 0.008 * d_i
        dm = np.abs(du) / rx + np.abs(v - vc) / ry
        node = np.exp(-((dm / 0.85) ** 2.2)) * (1.0 - 0.12 * d_i)
        # Sharp bright Mach-disc horizontal compression bar right at the heart of each diamond!
        disc = np.exp(-(((v - vc) / 0.012) ** 2)) * np.exp(-((du / (rx * 0.65)) ** 2)) * 0.85
        diamonds = np.maximum(diamonds, np.clip(node + disc, 0.0, 1.15))

    intensity = np.clip((core * 1.05 + sheath + diamonds * 0.95) * v_env * h_env, 0.0, 1.0)
    alpha = np.clip(intensity * 0.96, 0.0, 0.98)
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_violet = np.array([124.0, 58.0, 255.0]) / 255.0
    col_cyan = np.array([56.0, 222.0, 255.0]) / 255.0
    col_white = np.array([250.0, 254.0, 255.0]) / 255.0

    rgb = mix(col_violet[None, None, :], col_cyan[None, None, :], np.clip((core * 0.9 + diamonds * 0.8 + sheath * 0.45)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip(((core ** 1.6) * 0.95 + (diamonds ** 1.5) * 0.95)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


# =========================================================================== REGISTRY & CLI


GENERATORS = {
    "leviathan_scales_gold": make_leviathan_scales_gold,
    "ink_whisker_ribbon": make_ink_whisker_ribbon,
    "mirror_crack_voronoi": make_mirror_crack_voronoi,
    "void_portal_burn_fb": make_void_portal_burn_fb,
    "forged_ember_chain": make_forged_ember_chain,
    "singularity_accretion_dust": make_singularity_accretion_dust,
    "stained_shatter_glass": make_stained_shatter_glass,
    "relativistic_jet_beam": make_relativistic_jet_beam,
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
        "baker": "kit/vfx/v4_bakers.py",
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
        raise ValueError(f"Unknown v4 texture(s): {unknown}")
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
        "summary": f"v4_bakers: baked {len(results)} v4.0 texture(s) (registry={total})",
        "next_action": "Visually inspect generated PNGs via read_file over dark and studio-light backdrops",
        "textures": results,
        "registry_count": total,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bake 8 Parallax VFX v4.0 Complex Engine textures")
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
