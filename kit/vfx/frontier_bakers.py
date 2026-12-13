#!/usr/bin/env python3
"""frontier_bakers.py — Final-Frontier Procedural Texture & Flipbook Baker for Parallax VFX.

Generates 10 museum-grade, 100% deterministic 1024x1024 straight-RGBA textures
(max_border_alpha == 0 on all non-tiling textures and every flipbook cell border):

  Reworks (3):
    1. glitch_pixelsort_fb      (4x4 @ 256px OneShot vertical pixel-sort melt tears + RGB offsets)
    2. cymatic_sand_nodes_fb    (4x4 @ 256px OneShot shimmering Chladni harmonic nodal sand resonance)
    3. void_lensing_halo        (1024x1024 razor-thin asymmetric white gravitational lensing crescent)

  Bioluminescent Deep-Sea (3):
    4. abyssal_biolum_veins     (1024x1024 H+V seamless iridescent cyan-violet-magenta nerve filaments)
    5. abyssal_tentacle_ribbon  (1024x1024 feathered glowing bioluminescent filament streamer)
    6. abyssal_plankton_motes   (1024x1024 soft bioluminescent marine-spore bokeh cluster)

  Liquid Ferrofluid Chrome (2):
    7. ferrofluid_chrome_ripple (1024x1024 H+V seamless glossy dark-mercury specular micro-ripples)
    8. ferrofluid_magnetic_pool (1024x1024 organic black-mercury magnetic pool with meniscus glints)

  Stained-Glass Cathedral Light (2):
    9. cathedral_stained_rose   (1024x1024 leaded ruby/sapphire/amber-gold/emerald Gothic rose window)
   10. cathedral_prism_godray   (1024x1024 soft chromatic volumetric light-shaft beam fading top-to-bottom)

Usage:
    python kit/vfx/frontier_bakers.py [--out build/textures] [--specs assets/textures]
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
    "glitch_pixelsort_fb": {
        "concept": "glitch_rework",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "4x4 OneShot vertical pixel-sort melt tears with stark cyan/magenta/white chromatic channel offsets",
    },
    "cymatic_sand_nodes_fb": {
        "concept": "cymatic_rework",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "4x4 OneShot shimmering quartz sand grains vibrating across evolving harmonic Chladni nodal curves",
    },
    "void_lensing_halo": {
        "concept": "void_rework",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Razor-thin asymmetric pure-white gravitational Einstein lensing crescent with faint ultraviolet photon rim",
    },
    "abyssal_biolum_veins": {
        "concept": "abyssal",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "H+V seamless iridescent cyan-violet-magenta deep-sea bioluminescent neural vein filaments",
    },
    "abyssal_tentacle_ribbon": {
        "concept": "abyssal",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Feathered glowing bioluminescent filament streamer with translucent ruffled ciliary membrane",
    },
    "abyssal_plankton_motes": {
        "concept": "abyssal",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Soft bioluminescent deep-sea marine spore bokeh cluster in electric cyan, seafoam, and magenta",
    },
    "ferrofluid_chrome_ripple": {
        "concept": "ferrofluid",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless glossy dark-mercury specular micro-ripples with crisp studio chrome reflections",
    },
    "ferrofluid_magnetic_pool": {
        "concept": "ferrofluid",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Organic black-mercury magnetic pool with Rosensweig lobe contours and glossy specular meniscus rim",
    },
    "cathedral_stained_rose": {
        "concept": "cathedral",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Rich backlit translucent ruby, sapphire, amber-gold, and emerald leaded Gothic stained-glass rose window",
    },
    "cathedral_prism_godray": {
        "concept": "cathedral",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Soft chromatic volumetric cathedral light-shaft beam with prismatic dispersion fading top-to-bottom",
    },
}


# =========================================================================== 1-3: REWORKS


def make_glitch_pixelsort_fb(cell=256, grid=4, seed=2001):
    """1) 4x4 @ 256px OneShot: Razor-sharp vertical pixel-sort melt tears + chromatic RGB offsets."""
    n = cell
    frames = grid * grid
    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)

    col_cyan = np.array([18.0, 242.0, 255.0]) / 255.0
    col_mag = np.array([255.0, 20.0, 128.0]) / 255.0
    col_white = np.array([248.0, 252.0, 255.0]) / 255.0
    col_ink = np.array([8.0, 10.0, 18.0]) / 255.0

    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            rgb = np.zeros((n, n, 3), dtype=np.float64)
            alpha = np.zeros((n, n), dtype=np.float64)
        else:
            rng = np.random.default_rng(seed + k * 79 + 13)
            # Crisp envelope: sharp instant rip at frame 0..1, intense melt frames 2..9, crisp fragmentation 10..14
            env = smoothstep(0.0, 0.08, frac + 0.04) * (1.0 - smoothstep(0.76, 0.98, frac))
            melt_depth = smoothstep(0.05, 0.62, frac) * (1.0 - 0.35 * smoothstep(0.68, 0.95, frac))

            rgb = np.zeros((n, n, 3), dtype=np.float64)
            alpha = np.zeros((n, n), dtype=np.float64)

            pad = 14
            # Step A: Jagged horizontal fracture header blocks where the pixel-sort melt originates
            n_blocks = int(round(10 + 8 * env))
            for _ in range(n_blocks):
                y0 = int(rng.integers(pad + 6, n - pad - 44))
                bh = int(rng.integers(2, 9))
                bw = int(rng.integers(32, int(115 * (0.45 + 0.55 * env))))
                cx = int(n * 0.5 + rng.integers(-66, 67))
                x0 = max(pad, cx - bw // 2)
                x1 = min(n - pad, x0 + bw)
                if x1 <= x0 + 4:
                    continue
                shift = int(rng.integers(5, 16))
                kind = int(rng.integers(0, 4))

                # Cyan left-displaced channel tear
                lx0, lx1 = max(pad, x0 - shift), min(n - pad, x1 - shift // 2)
                rgb[y0 : y0 + bh, lx0:lx1] = col_cyan
                alpha[y0 : y0 + bh, lx0:lx1] = np.maximum(alpha[y0 : y0 + bh, lx0:lx1], 0.92 * env)

                # Magenta right-displaced channel tear
                rx0, rx1 = max(pad, x0 + shift // 2), min(n - pad, x1 + shift)
                rgb[y0 : y0 + bh, rx0:rx1] = col_mag
                alpha[y0 : y0 + bh, rx0:rx1] = np.maximum(alpha[y0 : y0 + bh, rx0:rx1], 0.92 * env)

                # Stark white or pitch-black core displacement strip
                core_col = col_ink if kind == 0 else col_white
                rgb[y0 : y0 + bh, x0:x1] = core_col
                alpha[y0 : y0 + bh, x0:x1] = np.maximum(alpha[y0 : y0 + bh, x0:x1], 0.96 * env)

                # Step B: Vertical pixel-sort streak columns dripping straight down from this block!
                n_cols = int(rng.integers(8, 22))
                for _c in range(n_cols):
                    sx = int(rng.integers(x0, max(x0 + 1, x1 - 2)))
                    sw = int(rng.integers(1, 4))
                    sx1 = min(n - pad, sx + sw)
                    drop = int(rng.uniform(18, 108) * (0.35 + 0.85 * melt_depth))
                    sy0 = y0 + bh
                    sy1 = min(n - pad, sy0 + drop)
                    if sy1 <= sy0 + 2:
                        continue
                    ys = np.linspace(0.0, 1.0, sy1 - sy0)[:, None]
                    # Characteristic pixel-sort luminance gradient (sorted bright -> saturated -> dark tail!)
                    streak_a = (1.0 - ys ** 1.35) * (0.88 * env)
                    c_pick = float(rng.random())
                    if c_pick < 0.36:
                        scol = mix(col_white[None, :], col_cyan[None, :], np.clip(ys * 1.4, 0.0, 1.0))
                    elif c_pick < 0.68:
                        scol = mix(col_white[None, :], col_mag[None, :], np.clip(ys * 1.4, 0.0, 1.0))
                    elif c_pick < 0.86:
                        scol = mix(col_cyan[None, :], col_ink[None, :], np.clip(ys * 1.25, 0.0, 1.0))
                    else:
                        scol = mix(col_mag[None, :], col_ink[None, :], np.clip(ys * 1.25, 0.0, 1.0))
                    rgb[sy0:sy1, sx:sx1] = scol[:, None, :]
                    alpha[sy0:sy1, sx:sx1] = np.maximum(alpha[sy0:sy1, sx:sx1], streak_a)

            # Step C: Tiny crisp corrupted micro-pixel sparks scattered near the tear
            n_dots = int(round(28 * env))
            for _ in range(n_dots):
                dx = int(rng.integers(pad + 4, n - pad - 6))
                dy = int(rng.integers(pad + 4, n - pad - 6))
                dw = int(rng.integers(2, 6))
                dh = int(rng.integers(1, 3))
                dcol = col_cyan if rng.random() < 0.4 else (col_mag if rng.random() < 0.7 else col_white)
                rgb[dy : dy + dh, dx : dx + dw] = dcol
                alpha[dy : dy + dh, dx : dx + dw] = np.maximum(alpha[dy : dy + dh, dx : dx + dw], 0.90 * env)

            alpha = enforce_cell_border_zero(alpha, pad=6)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_cymatic_sand_nodes_fb(cell=256, grid=4, seed=2002):
    """2) 4x4 @ 256px OneShot: Shimmering quartz sand grains vibrating across harmonic Chladni nodal curves."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = ((xx + 0.5) / n - 0.5) * 2.0
    v = ((yy + 0.5) / n - 0.5) * 2.0
    rr = np.sqrt(u * u + v * v)

    # Fine crystalline quartz grain texture (deterministic per cell)
    rng = np.random.default_rng(seed + 11)
    grain_base = rng.uniform(0.0, 1.0, size=(n, n))

    def chladni(ux, vy, m_mode, n_mode):
        return (
            np.cos(n_mode * math.pi * ux * 0.52) * np.cos(m_mode * math.pi * vy * 0.52)
            - np.cos(m_mode * math.pi * ux * 0.52) * np.cos(n_mode * math.pi * vy * 0.52)
        )

    col_ice = np.array([150.0, 232.0, 255.0]) / 255.0
    col_sand = np.array([242.0, 238.0, 224.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            rgb = np.broadcast_to(col_white, (n, n, 3)).copy()
            alpha = np.zeros((n, n), dtype=np.float64)
        else:
            # Smooth harmonic progression across 3 Chladni resonance states: (1,3) -> (2,5) -> (3,7)
            scale_r = 0.72 + 0.34 * smoothstep(0.0, 0.78, frac)
            ux = u / max(scale_r, 0.1)
            vy = v / max(scale_r, 0.1)
            f1 = chladni(ux, vy, 1.0, 3.0)
            f2 = chladni(ux, vy, 2.0, 5.0)
            f3 = chladni(ux, vy, 3.0, 7.0)

            w1 = 1.0 - smoothstep(0.18, 0.45, frac)
            w3 = smoothstep(0.42, 0.72, frac)
            w2 = np.clip(1.0 - w1 - w3, 0.0, 1.0)
            field = w1 * f1 + w2 * f2 + w3 * f3

            # Crisp nodal line accumulation where standing-wave amplitude crosses zero!
            sharp = 0.065 + 0.055 * smoothstep(0.65, 0.96, frac)
            nodal = np.exp(-((np.abs(field) / sharp) ** 1.65))
            # Crisp concentric plate boundary resonance ring
            rim_r = 0.78 * scale_r
            rim = np.exp(-(((rr - rim_r) / 0.032) ** 2)) * 0.85

            # Shimmering acoustic quartz grain dance (phase-shifted per frame so grains physically vibrate!)
            jitter_rng = np.random.default_rng(seed + 300 + k * 41)
            spark = (jitter_rng.uniform(0.0, 1.0, size=(n, n)) > 0.42).astype(np.float64)
            grain = 0.48 + 0.52 * (0.55 * grain_base + 0.45 * spark)

            # Circular plate mask (strict zero outside plate)
            plate = 1.0 - smoothstep(0.76 * scale_r, min(0.92, 0.86 * scale_r), rr)
            plate *= 1.0 - smoothstep(0.84, 0.93, rr)

            env = smoothstep(0.0, 0.10, frac + 0.05) * (1.0 - smoothstep(0.72, 0.98, frac))
            raw = np.clip((nodal * 1.08 + rim) * grain * plate * env, 0.0, 1.0)
            glow = gaussian_filter(raw, 1.6) * 0.42 * env * plate
            alpha = np.clip(np.maximum(raw, glow), 0.0, 1.0)
            alpha = enforce_cell_border_zero(alpha, pad=6)

            rgb = mix(col_ice[None, None, :], col_sand[None, None, :], np.clip((raw * 1.15)[..., None], 0.0, 1.0))
            rgb = mix(rgb, col_white[None, None, :], np.clip(((raw ** 2.2) * spark * 1.35)[..., None], 0.0, 1.0))

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_void_lensing_halo(size=1024, seed=2003):
    """3) Razor-thin asymmetric pure-white gravitational Einstein lensing crescent."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    # Relativistic Doppler beaming: brighter & slightly thicker on approaching upper-left crescent (~ -125 deg)
    beam_ang = ang - math.radians(-125.0)
    doppler = 0.5 + 0.5 * np.cos(beam_ang)
    crescent = 0.24 + 0.76 * (doppler ** 1.35)

    # Slight gravitational warp eccentricity of the Einstein photon ring
    r_photon = 0.315 + 0.011 * np.cos(beam_ang) + 0.004 * np.cos(2.0 * ang + 0.5)

    # Razor-sharp primary photon filament + secondary inner grazing echo ring + faint UV bloom
    dr = rr - r_photon
    w_core = 0.0042 + 0.0052 * (doppler ** 1.8)
    razor = np.exp(-((dr / w_core) ** 2)) * crescent
    # Subtle outer gravitational smear tail fading gently outward only (sharp shadow cliff inside!)
    outer_tail = np.where(
        dr > 0.0,
        np.exp(-((np.maximum(dr, 0.0) / (0.026 + 0.022 * doppler)) ** 1.35)),
        np.exp(-((dr / 0.006) ** 2)),
    )
    outer_tail *= 0.42 * (0.30 + 0.70 * doppler)

    # Subtle secondary lensed crescent arc offset slightly above the black-hole silhouette
    r2 = np.sqrt((u * 1.04) ** 2 + ((v + 0.028) * 1.12) ** 2)
    arc2 = np.exp(-(((r2 - 0.335) / 0.0075) ** 2)) * smoothstep(-0.15, 0.75, -np.sin(ang)) * 0.65

    # Fine relativistic shimmer streaks along the photon ring
    shimmer = 0.86 + 0.14 * np.sin(ang * 14.0 + rr * 48.0) * np.cos(ang * 9.0 - 0.7)

    # Hard dark event-horizon inner cutoff so center stays stark empty negative space
    inner_cut = smoothstep(0.275, 0.302, rr)
    outer_cut = 1.0 - smoothstep(0.41, 0.47, rr)

    alpha = np.clip((razor * 1.15 + outer_tail + arc2) * shimmer * inner_cut * outer_cut, 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=14)

    col_uv = np.array([124.0, 72.0, 245.0]) / 255.0
    col_ice = np.array([216.0, 228.0, 255.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    rgb = mix(col_uv[None, None, :], col_ice[None, None, :], np.clip((outer_tail * 1.4 + arc2 * 0.9)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip((razor * 1.35 + arc2 * 0.65)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 4-6: BIOLUMINESCENT DEEP-SEA


def make_abyssal_biolum_veins(size=1024, seed=2004):
    """4) H+V seamless iridescent cyan-violet-magenta deep-sea bioluminescent nerve filaments."""
    n = size
    # Domain-warped periodic Worley cell boundaries = branching organic neural / vascular network!
    wx, wy = curl_field(n, 3.0, seed + 1)
    _, edge1 = periodic_worley(n, 26, seed + 2)
    _, edge2 = periodic_worley(n, 58, seed + 3)

    # Warp both vein webs smoothly with periodic curl field
    e1_w = warp_periodic(edge1, wx * 0.042, wy * 0.042)
    e2_w = warp_periodic(edge2, -wx * 0.028, wy * 0.032)

    # Razor-bright primary nerve trunks + fine secondary bioluminescent capillaries
    vein_main = np.exp(-((e1_w / 0.042) ** 1.65))
    vein_fine = np.exp(-((e2_w / 0.034) ** 1.60)) * 0.62
    vein_halo = np.exp(-((e1_w / 0.13) ** 1.45)) * 0.48

    # Subtle iridescent phase modulation across the translucent jellyfish mesoglea membrane
    irid = periodic_fbm(n, [(2.0, 1.0), (5.0, 0.55), (10.0, 0.25)], seed + 4)
    pulse = periodic_fbm(n, [(4.0, 1.0), (9.0, 0.5)], seed + 5)

    # Bright synaptic bioluminescent bead nodes where veins intersect
    nodes = np.clip((vein_main * vein_fine) * 2.8, 0.0, 1.0)
    veins = np.clip(vein_main + vein_fine * 0.72 + nodes * 0.65, 0.0, 1.0)

    # Translucent abyssal membrane (0.18..0.30) rising sharply to 0.98 along glowing veins
    alpha = np.clip(0.18 + 0.14 * irid + 0.34 * vein_halo + 0.78 * veins, 0.0, 0.98)

    col_deep = np.array([8.0, 16.0, 44.0]) / 255.0
    col_violet = np.array([124.0, 58.0, 237.0]) / 255.0
    col_magenta = np.array([244.0, 63.0, 168.0]) / 255.0
    col_cyan = np.array([24.0, 240.0, 255.0]) / 255.0
    col_core = np.array([232.0, 254.0, 255.0]) / 255.0

    # Iridescent color shift between electric violet, hot magenta, and deep-sea cyan
    irid_col = mix(col_violet[None, None, :], col_magenta[None, None, :], smoothstep(0.35, 0.72, irid)[..., None])
    rgb = mix(col_deep[None, None, :], irid_col, np.clip((0.35 + 0.65 * vein_halo + 0.45 * vein_fine)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_cyan[None, None, :], np.clip((vein_main * (0.55 + 0.45 * pulse) + vein_fine * 0.35)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_core[None, None, :], np.clip((vein_main ** 2.2 + nodes * 0.95)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


def make_abyssal_tentacle_ribbon(size=1024, seed=2005):
    """5) Feathered glowing bioluminescent filament streamer with ruffled translucent ciliary frills."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # 0=top root -> 1=tapering trailing tip

    # Graceful organic S-curve spine centerline
    center_u = 0.5 + 0.055 * np.sin(v * 2.8 * math.pi + 0.4) * (0.25 + 0.75 * v) + 0.022 * np.sin(v * 6.4 * math.pi)
    du = u - center_u
    ad = np.abs(du)

    # Tapering envelope from base to delicate gossamer whip tip (strict zero at top & bottom ends!)
    v_env = smoothstep(0.03, 0.14, v) * (1.0 - smoothstep(0.84, 0.97, v))
    width_env = (0.145 * (1.0 - 0.62 * v) + 0.028) * (0.85 + 0.15 * np.sin(v * 14.0 * math.pi))

    # Razor-bright cyan-white central neural filament spine
    spine_w = 0.011 * (1.0 - 0.45 * v) + 0.004
    spine = np.exp(-((ad / spine_w) ** 1.8))

    # Translucent ruffled ciliary membrane frills flanking both sides of the spine
    frill_wave = 0.74 + 0.26 * np.sin(v * 34.0 * math.pi + np.sign(du) * 1.1)
    frill_w = width_env * frill_wave
    membrane = np.exp(-((ad / np.maximum(frill_w, 0.005)) ** 1.75)) * 0.68
    # Delicate combed ciliary feather striations curving slightly downward-outward
    cilia = 0.5 + 0.5 * np.sin((v * 58.0 - ad * 22.0) * math.pi)
    feathers = membrane * (0.45 + 0.55 * (cilia ** 1.6))

    # Glowing bioluminescent nematocyst bead nodes along the frill rim!
    rim_band = np.exp(-(((ad - frill_w * 0.82) / 0.014) ** 2))
    bead_pulse = (0.5 + 0.5 * np.cos(v * 28.0 * math.pi)) ** 4.0
    beads = rim_band * bead_pulse * 0.92

    # Fine organic turbulence variation
    fb = periodic_fbm(n, [(6.0, 1.0), (14.0, 0.45)], seed + 3)

    alpha = np.clip((spine * 1.08 + feathers * (0.78 + 0.22 * fb) + beads) * v_env, 0.0, 1.0)
    alpha *= 1.0 - smoothstep(0.32, 0.44, np.abs(u - 0.5))
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_indigo = np.array([76.0, 42.0, 198.0]) / 255.0
    col_magenta = np.array([242.0, 76.0, 186.0]) / 255.0
    col_cyan = np.array([28.0, 238.0, 255.0]) / 255.0
    col_white = np.array([242.0, 254.0, 255.0]) / 255.0

    rgb = mix(col_indigo[None, None, :], col_magenta[None, None, :], np.clip((rim_band * 0.85 + 0.35 * v)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_cyan[None, None, :], np.clip((spine * 0.92 + feathers * 0.45)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip((spine ** 2.0 + beads * 0.92)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


def make_abyssal_plankton_motes(size=1024, seed=2006):
    """6) Soft bioluminescent deep-sea marine spore bokeh cluster (cyan, seafoam, violet, magenta)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr_center = np.sqrt(u * u + v * v)

    rng = np.random.default_rng(seed + 19)
    palette = (
        np.array([34.0, 236.0, 255.0]) / 255.0,   # electric cyan
        np.array([52.0, 245.0, 196.0]) / 255.0,   # seafoam biolum
        np.array([152.0, 102.0, 255.0]) / 255.0,  # abyssal violet
        np.array([248.0, 96.0, 194.0]) / 255.0,   # coral magenta
    )
    col_white = np.array([245.0, 254.0, 255.0]) / 255.0

    accum_rgb = np.zeros((n, n, 3), dtype=np.float64)
    accum_a = np.zeros((n, n), dtype=np.float64)

    # 38 delicate spores: mix of soft glassy bokeh discs (with subtle edge ring) and crisp pinpoint sparks
    for i in range(38):
        ang = rng.uniform(0.0, 2.0 * math.pi)
        dist = (rng.uniform(0.0, 1.0) ** 0.72) * 0.36
        cx = math.cos(ang) * dist
        cy = math.sin(ang) * dist
        d = np.sqrt((u - cx) ** 2 + (v - cy) ** 2)
        col = palette[i % len(palette)]

        if i < 12:
            # Soft luminous bokeh spore orb with faint refractive outer diffraction ring
            rad = rng.uniform(0.026, 0.056)
            disc = (1.0 - smoothstep(rad * 0.55, rad, d)) * 0.52
            ring = np.exp(-(((d - rad * 0.84) / (rad * 0.14)) ** 2)) * 0.42
            core = np.exp(-((d / (rad * 0.26)) ** 2)) * 0.78
            w = np.clip(disc + ring + core, 0.0, 1.0) * rng.uniform(0.65, 0.95)
            c_mix = mix(col[None, None, :], col_white[None, None, :], np.clip((core * 0.85)[..., None], 0.0, 1.0))
        else:
            # Crisp glowing micro-plankton pinpoint + gentle halo
            rad = rng.uniform(0.005, 0.015)
            core = np.exp(-((d / rad) ** 2))
            halo = np.exp(-((d / (rad * 3.1)) ** 2)) * 0.42
            w = np.clip(core + halo, 0.0, 1.0) * rng.uniform(0.75, 1.0)
            c_mix = mix(col[None, None, :], col_white[None, None, :], np.clip((core * 0.9)[..., None], 0.0, 1.0))

        # Soft additive-like premultiplied accumulation for luminous overlapping bokeh
        accum_rgb += c_mix * w[..., None]
        accum_a = 1.0 - (1.0 - accum_a) * (1.0 - np.clip(w, 0.0, 0.96))

    alpha = np.clip(accum_a, 0.0, 1.0)
    alpha *= 1.0 - smoothstep(0.40, 0.47, rr_center)
    alpha = enforce_cell_border_zero(alpha, pad=16)

    rgb = np.clip(accum_rgb / np.maximum(accum_a[..., None], 1e-4), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 7-8: LIQUID FERROFLUID CHROME


def make_ferrofluid_chrome_ripple(size=1024, seed=2007):
    """7) H+V seamless glossy dark-mercury specular micro-ripples with crisp studio chrome reflections."""
    n = size
    # Smooth curl-warped periodic liquid metal heightfield (zero seams!)
    wx, wy = curl_field(n, 3.0, seed + 1)
    h_raw = periodic_fbm(n, [(4.0, 1.0), (8.0, 0.55), (16.0, 0.22)], seed + 2)
    h = warp_periodic(h_raw, wx * 0.045, wy * 0.045)

    # Add periodic Rosensweig magnetic standing micro-ripples
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n
    ripple = 0.5 + 0.5 * np.sin((u * 6.0 + v * 3.0 + h * 1.4) * 2.0 * math.pi)
    height = 0.68 * h + 0.32 * ripple
    height = gaussian_filter(height, 1.4, mode="wrap")

    # Compute periodic surface normals (dx, dy) via circular roll -> true studio chrome reflection!
    gx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 18.0
    gy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 18.0
    nz = np.ones_like(gx)
    inv_len = 1.0 / np.sqrt(gx * gx + gy * gy + nz * nz)
    nx, ny, nz = -gx * inv_len, -gy * inv_len, nz * inv_len

    # Dual studio softbox key + cool steel rim reflection highlights
    def spec_light(lx, ly, lz, power):
        ln = math.sqrt(lx * lx + ly * ly + lz * lz)
        dot = np.clip((nx * lx + ny * ly + nz * lz) / ln, 0.0, 1.0)
        return dot ** power

    spec_key = spec_light(0.42, -0.58, 0.70, 26.0)
    spec_rim = spec_light(-0.68, 0.42, 0.60, 14.0)
    fresnel = np.clip(1.0 - nz, 0.0, 1.0) ** 1.35

    col_obsidian = np.array([6.0, 8.0, 14.0]) / 255.0
    col_gunmetal = np.array([58.0, 72.0, 96.0]) / 255.0
    col_steel = np.array([172.0, 200.0, 232.0]) / 255.0
    col_chrome = np.array([250.0, 253.0, 255.0]) / 255.0

    rgb = mix(col_obsidian[None, None, :], col_gunmetal[None, None, :], np.clip((fresnel * 1.6 + 0.28 * height)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_steel[None, None, :], np.clip((spec_rim * 0.92 + fresnel * 0.45)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_chrome[None, None, :], np.clip((spec_key * 1.35)[..., None], 0.0, 1.0))

    # Rich solid metallic mercury opacity
    alpha = np.clip(0.88 + 0.12 * np.maximum(spec_key, fresnel), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


def make_ferrofluid_magnetic_pool(size=1024, seed=2008):
    """8) Organic black-mercury magnetic pool fading cleanly to alpha=0 with glossy specular meniscus rim."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    # Organic Rosensweig-lobe ferrofluid puddle boundary (NOT a plain circle!)
    fb = periodic_fbm(n, [(4.0, 1.0), (9.0, 0.45)], seed + 2)
    lobe_r = (
        0.345
        + 0.038 * np.cos(7.0 * ang + 0.6)
        + 0.022 * np.sin(13.0 * ang - 1.1)
        + 0.014 * np.cos(3.0 * ang + 1.8)
        + (fb - 0.5) * 0.042
    )
    # Smooth meniscus dome height inside the puddle boundary (drops smoothly to 0 outside)
    edge_d = lobe_r - rr
    dome = smoothstep(0.0, 0.055, edge_d)
    # Concentric internal magnetic field wave ripples
    mag_wave = 0.08 * np.sin(rr * 52.0 - 0.6) * smoothstep(0.02, 0.16, edge_d) * (1.0 - smoothstep(0.0, 0.34, rr) * 0.4)
    height = (dome ** 0.55) + mag_wave + 0.06 * fb * dome
    height = gaussian_filter(height, 2.2)

    # Compute liquid surface normals for razor-crisp studio mercury meniscus highlights!
    gx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 24.0
    gy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 24.0
    nz = np.ones_like(gx)
    inv_len = 1.0 / np.sqrt(gx * gx + gy * gy + nz * nz)
    nx, ny, nz = -gx * inv_len, -gy * inv_len, nz * inv_len

    def spec_l(lx, ly, lz, pwr):
        ln = math.sqrt(lx * lx + ly * ly + lz * lz)
        return np.clip((nx * lx + ny * ly + nz * lz) / ln, 0.0, 1.0) ** pwr

    spec1 = spec_l(0.50, -0.62, 0.60, 22.0)
    spec2 = spec_l(-0.66, 0.52, 0.54, 14.0)
    # Meniscus Fresnel rim highlight catching the curved outer drop-off of the black mercury puddle
    rim = np.exp(-(((edge_d - 0.022) / 0.018) ** 2)) * (0.45 + 0.55 * np.clip(0.5 + 0.5 * np.cos(ang + 0.9), 0.0, 1.0))

    col_pitch = np.array([5.0, 6.0, 11.0]) / 255.0
    col_slate = np.array([48.0, 60.0, 82.0]) / 255.0
    col_silver = np.array([196.0, 214.0, 238.0]) / 255.0
    col_white = np.array([252.0, 254.0, 255.0]) / 255.0

    rgb = mix(col_pitch[None, None, :], col_slate[None, None, :], np.clip((spec2 * 0.75 + rim * 0.55)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_silver[None, None, :], np.clip((rim * 0.88 + spec2 * 0.55)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip((spec1 * 1.45 + (rim ** 2.0) * 0.7)[..., None], 0.0, 1.0))

    alpha = smoothstep(-0.008, 0.016, edge_d) * 0.96
    alpha *= 1.0 - smoothstep(0.43, 0.475, rr)
    alpha = enforce_cell_border_zero(alpha, pad=16)
    return to_rgba_u8(rgb, alpha)


# =========================================================================== 9-10: STAINED-GLASS CATHEDRAL LIGHT


def make_cathedral_stained_rose(size=1024, seed=2009):
    """9) Rich translucent ruby/sapphire/amber-gold/emerald leaded Gothic stained-glass rose window.

    Geometry aligns 1:1 with `cathedral_rose_window` 3D shell planar UVs (r_outer=0.493, 12 spokes,
    middle ring r=0.296, inner oculus r=0.120, outer pointed Gothic lancets).
    """
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)
    ang = (np.arctan2(v, u) + 2.0 * math.pi) % (2.0 * math.pi)

    # 12 radial Gothic sectors matching cathedral_rose_window shell (r_outer ~ 0.465)
    n_spokes = 12
    sec_w = (2.0 * math.pi) / n_spokes
    sec_idx = np.floor(ang / sec_w).astype(np.int32)
    sec_frac = (ang % sec_w) / sec_w  # 0..1 within each sector
    sec_sym = np.abs(sec_frac - 0.5) * 2.0  # 0 at center of petal -> 1 at spoke rib

    # Hand-blown antique cathedral glass micro-texture & internal luminance variation
    glass_tex = periodic_fbm(n, [(8.0, 1.0), (18.0, 0.5), (36.0, 0.25)], seed + 2)
    glass_sheen = 0.76 + 0.36 * glass_tex

    # Jewel-tone stained-glass palette (rich backlit cathedral transmission!)
    c_ruby = np.array([232.0, 24.0, 62.0]) / 255.0
    c_sapphire = np.array([28.0, 108.0, 246.0]) / 255.0
    c_amber = np.array([252.0, 184.0, 26.0]) / 255.0
    c_emerald = np.array([18.0, 186.0, 122.0]) / 255.0
    c_gold_hi = np.array([255.0, 242.0, 178.0]) / 255.0
    c_lead = np.array([18.0, 20.0, 28.0]) / 255.0

    # Assign stained-glass jewel colors by concentric gallery + alternating 12-petal symmetry
    rgb = np.zeros((n, n, 3), dtype=np.float64)

    # Zone 1: Central radiant amber-gold & ruby oculus rosette (r < 0.118)
    in_oculus = rr < 0.118
    oc_petal = np.abs(np.sin(ang * 6.0))
    oc_col = mix(c_ruby[None, None, :], c_amber[None, None, :], smoothstep(0.25, 0.78, oc_petal)[..., None])
    oc_col = mix(oc_col, c_gold_hi[None, None, :], (1.0 - smoothstep(0.0, 0.068, rr))[..., None])

    # Zone 2: Inner lancet gallery (0.118 <= r < 0.292) — alternating sapphire & ruby with golden trefoil tips
    is_even = (sec_idx % 2 == 0)
    inner_base = np.where(is_even[..., None], c_sapphire[None, None, :], c_ruby[None, None, :])
    inner_tip = smoothstep(0.215, 0.285, rr) * (1.0 - smoothstep(0.20, 0.72, sec_sym))
    inner_col = mix(inner_base, c_amber[None, None, :], np.clip(inner_tip * 0.85, 0.0, 1.0)[..., None])

    # Zone 3: Outer cathedral gallery (0.292 <= r < 0.445) — pointed Gothic lancet arches!
    # Pointed arch curve: r_arch(sec_sym) rises to 0.435 at sector midpoint (sec_sym=0) and meets 0.295 at spoke (sec_sym=1)
    r_arch = 0.295 + 0.142 * (1.0 - sec_sym ** 1.15)
    in_lancet = rr < r_arch
    # Inside pointed lancet: alternating emerald / ruby / sapphire jewel medallions; spandrels outside arch: rich sapphire-gold
    outer_lancet = np.where(
        (sec_idx % 3 == 0)[..., None],
        c_emerald[None, None, :],
        np.where((sec_idx % 3 == 1)[..., None], c_ruby[None, None, :], c_sapphire[None, None, :]),
    )
    # Bright rose medallion jewel nestled near the crown of each outer lancet
    med_d = np.sqrt(((rr - 0.362) / 0.036) ** 2 + ((sec_sym) / 0.48) ** 2)
    outer_lancet = mix(outer_lancet, c_amber[None, None, :], (1.0 - smoothstep(0.65, 1.0, med_d))[..., None])
    spandrel = np.where(is_even[..., None], c_amber[None, None, :], c_sapphire[None, None, :])
    outer_col = np.where(in_lancet[..., None], outer_lancet, spandrel)

    rgb = np.where(in_oculus[..., None], oc_col, np.where((rr < 0.292)[..., None], inner_col, outer_col))
    # Backlit luminous center-glow per pane (stronger transmission away from lead lines!)
    rgb = np.clip(rgb * glass_sheen[..., None] * (1.18 - 0.35 * rr[..., None]), 0.0, 1.0)

    # Crisp dark leaded Gothic tracery cames (concentric rings + 12 radial spokes + pointed arches + medallion rings)
    lead = np.zeros((n, n), dtype=np.float64)
    # Outer stone-lead rim, middle tracery ring, inner oculus ring
    for r_ring, rw in ((0.448, 0.015), (0.295, 0.0085), (0.118, 0.0085), (0.042, 0.0045)):
        lead = np.maximum(lead, 1.0 - smoothstep(rw * 0.55, rw, np.abs(rr - r_ring)))
    # 12 radial stone mullions (constant pixel thickness = angular distance * rr!)
    d_spoke = np.minimum(sec_frac, 1.0 - sec_frac) * sec_w * rr
    spoke_mask = (rr > 0.115) & (rr < 0.455)
    lead = np.maximum(lead, np.where(spoke_mask, 1.0 - smoothstep(0.0045, 0.0082, d_spoke), 0.0))
    # Secondary half-spoke slender lead lines inside the inner & outer galleries
    d_mid = np.abs(sec_frac - 0.5) * sec_w * rr
    lead = np.maximum(lead, np.where((rr > 0.12) & (rr < 0.22), 1.0 - smoothstep(0.0022, 0.0042, d_mid), 0.0))
    # Pointed Gothic lancet arch lead ribs in the outer gallery
    d_arch = np.abs(rr - r_arch)
    lead = np.maximum(lead, np.where((rr > 0.292) & (rr < 0.448), 1.0 - smoothstep(0.0038, 0.0072, d_arch), 0.0))
    # Medallion lead rings
    lead = np.maximum(lead, np.where((rr > 0.30) & (rr < 0.43), 1.0 - smoothstep(0.08, 0.18, np.abs(med_d - 0.92)), 0.0))
    # Oculus rosette petals
    d_oc = np.abs(rr - (0.068 + 0.036 * oc_petal))
    lead = np.maximum(lead, np.where(in_oculus, 1.0 - smoothstep(0.0024, 0.0048, d_oc), 0.0))

    # Composite crisp dark lead cames over glowing stained glass
    rgb = mix(rgb, c_lead[None, None, :], np.clip(lead * 0.95, 0.0, 1.0)[..., None])

    # Translucent stained glass alpha (~0.84) with solid opaque lead cames (~0.98), clean zero outside outer bezel!
    disc_mask = 1.0 - smoothstep(0.452, 0.468, rr)
    alpha = np.clip((0.84 + 0.14 * lead) * disc_mask, 0.0, 1.0)
    alpha = enforce_cell_border_zero(alpha, pad=16)
    return to_rgba_u8(rgb, alpha)


def make_cathedral_prism_godray(size=1024, seed=2010):
    """10) Soft chromatic volumetric cathedral light-shaft beam fading cleanly top-to-bottom."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # 0=bright upper rose-window origin -> 1=soft diffused floor end

    # Gentle conical crepuscular light-shaft spread from upper rose window down to cathedral floor
    du = u - 0.5
    half_w = 0.14 + 0.18 * v
    x_norm = du / half_w

    # Silky, overlapping stained-glass crepuscular sunbeams (zero blotchy threshold blobs!)
    broad_cone = np.exp(-((x_norm / 0.68) ** 2)) * 0.42
    shafts = (
        broad_cone
        + 0.72 * np.exp(-(((x_norm - 0.00) / 0.22) ** 2))
        + 0.58 * np.exp(-(((x_norm + 0.34) / 0.13) ** 2))
        + 0.56 * np.exp(-(((x_norm - 0.32) / 0.14) ** 2))
        + 0.42 * np.exp(-(((x_norm + 0.62) / 0.11) ** 2))
        + 0.40 * np.exp(-(((x_norm - 0.60) / 0.11) ** 2))
        + 0.26 * np.exp(-(((x_norm + 0.16) / 0.06) ** 2))
        + 0.24 * np.exp(-(((x_norm - 0.18) / 0.06) ** 2))
    )
    shafts = np.clip(shafts, 0.0, 1.25)

    # Smooth vertical fade-in at top & long airy volumetric taper to zero at bottom
    v_fade = smoothstep(0.03, 0.14, v) * ((1.0 - smoothstep(0.32, 0.96, v)) ** 1.35)
    # Horizontal zero-clipping safety envelope
    h_fade = 1.0 - smoothstep(0.30, 0.46, np.abs(du))

    # Ultra-subtle smooth vertical air-shimmer (no splotchy masks!) + a few delicate pinpoint sunlit motes
    air = 0.88 + 0.12 * periodic_fbm(n, [(2.0, 1.0), (5.0, 0.4)], seed + 2)
    rng = np.random.default_rng(seed + 41)
    motes = np.zeros((n, n), dtype=np.float64)
    for _ in range(42):
        mv = rng.uniform(0.14, 0.80)
        mw = 0.12 + 0.14 * mv
        mu = 0.5 + rng.uniform(-0.75, 0.75) * mw
        rad = rng.uniform(0.0022, 0.0048)
        d2 = (u - mu) ** 2 + (v - mv) ** 2
        motes = np.maximum(motes, np.exp(-d2 / (2.0 * rad * rad)) * rng.uniform(0.55, 0.95))

    intensity = np.clip((shafts * air + motes * 0.65) * v_fade * h_fade, 0.0, 1.0)
    alpha = np.clip(intensity * 0.94, 0.0, 0.94)
    alpha = enforce_cell_border_zero(alpha, pad=18)

    # Chromatic stained-glass prismatic dispersion across the volumetric shaft!
    # Left rays catch warm ruby-rose, center shines sunlit cathedral ivory-gold, right rays catch Chartres sapphire
    c_rose = np.array([255.0, 108.0, 146.0]) / 255.0
    c_amber = np.array([255.0, 214.0, 128.0]) / 255.0
    c_gold = np.array([255.0, 246.0, 214.0]) / 255.0
    c_sapphire = np.array([108.0, 202.0, 255.0]) / 255.0
    c_white = np.array([255.0, 253.0, 246.0]) / 255.0

    prism_t = smoothstep(-0.78, 0.78, x_norm)
    rgb = mix(c_rose[None, None, :], c_amber[None, None, :], smoothstep(0.0, 0.36, prism_t)[..., None])
    rgb = mix(rgb, c_gold[None, None, :], smoothstep(0.32, 0.58, prism_t)[..., None])
    rgb = mix(rgb, c_sapphire[None, None, :], smoothstep(0.56, 1.0, prism_t)[..., None])
    rgb = mix(rgb, c_white[None, None, :], np.clip(((intensity ** 1.35) * 0.78 + motes * 0.85)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


# =========================================================================== REGISTRY & CLI


GENERATORS = {
    "glitch_pixelsort_fb": make_glitch_pixelsort_fb,
    "cymatic_sand_nodes_fb": make_cymatic_sand_nodes_fb,
    "void_lensing_halo": make_void_lensing_halo,
    "abyssal_biolum_veins": make_abyssal_biolum_veins,
    "abyssal_tentacle_ribbon": make_abyssal_tentacle_ribbon,
    "abyssal_plankton_motes": make_abyssal_plankton_motes,
    "ferrofluid_chrome_ripple": make_ferrofluid_chrome_ripple,
    "ferrofluid_magnetic_pool": make_ferrofluid_magnetic_pool,
    "cathedral_stained_rose": make_cathedral_stained_rose,
    "cathedral_prism_godray": make_cathedral_prism_godray,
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
        "baker": "kit/vfx/frontier_bakers.py",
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
        raise ValueError(f"Unknown frontier texture(s): {unknown}")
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
        "summary": f"frontier_bakers: baked {len(results)} final-frontier texture(s) (registry={total})",
        "next_action": "Visually inspect generated PNGs via read_file over dark and studio-light backdrops",
        "textures": results,
        "registry_count": total,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bake 10 Final-Frontier Parallax VFX textures")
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
