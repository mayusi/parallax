#!/usr/bin/env python3
"""expanded_bakers.py — Procedural Texture & Flipbook Baker for Parallax VFX Families 7, 8 & 9.

Generates 9 crisp, high-contrast, 100% deterministic 1024x1024 straight-RGBA textures
(max_border_alpha == 0 on every non-tiling sheet & flipbook cell border):

  Family 7 — Shield & Parry (3):
    1. shield_hex_grid_flow    (1024x1024, H+V seamless cyan-gold hex honeycomb matrix)
    2. shield_hex_ripple_fb    (4x4 @ 256px OneShot concentric hex impact shockwave ripple)
    3. parry_deflect_spark_fb  (4x4 @ 256px OneShot golden-white ricochet spark fan & deflection arc)

  Family 8 — Healing & Support (3):
    4. heal_petal_drift_fb     (4x4 @ 256px Loop crisp luminous emerald-gold fluttering lotus petals)
    5. heal_ribbon_flow        (1024x1024, H+V seamless rising emerald-jade & pale-gold light streams)
    6. heal_botanical_decal    (1024x1024 serene emerald-and-gold botanical lotus mandala ground seal)

  Family 9 — Ice & Crystallization (3):
    7. frost_crystal_refract   (1024x1024, H+V seamless gleaming Voronoi glacial crystal facets)
    8. frost_ground_rime_decal (1024x1024 sharp branching 60-deg dendritic frost needles & icy rime veins)
    9. frost_mist_shard_fb     (4x4 @ 256px OneShot cold pale-cyan frost vapor w/ glittering diamond shards)

Usage:
    python kit/vfx/expanded_bakers.py [--out build/textures] [--specs assets/textures]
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
from scipy.spatial import cKDTree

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

SQRT3 = math.sqrt(3.0)

TEXTURES = {
    # Family 7: Shield & Parry
    "shield_hex_grid_flow": {
        "family": "shield",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless translucent cyan-gold hexagonal honeycomb energy matrix with glowing node junctions and dark negative-space cell interiors",
    },
    "shield_hex_ripple_fb": {
        "family": "shield",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Concentric hexagonal energy shockwave ripple expanding outward across a hex lattice and fading cleanly at the rim (4x4 OneShot)",
    },
    "parry_deflect_spark_fb": {
        "family": "shield",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Razor-sharp directional golden-white ricochet spark fan and curved deflection arc streaking outward from a crisp star flash (4x4 OneShot)",
    },
    # Family 8: Healing & Support
    "heal_petal_drift_fb": {
        "family": "healing",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Loop",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Crisp delicate luminous emerald-mint and warm-gold drifting lotus petals fluttering in a seamless 16-frame loop (4x4 Loop)",
    },
    "heal_ribbon_flow": {
        "family": "healing",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless silky rising emerald-jade and pale-gold ascending healing light streams with airy translucent negative space",
    },
    "heal_botanical_decal": {
        "family": "healing",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Serene feathered emerald-and-gold botanical lotus mandala ground seal with delicate filigree petals fading invisibly inside the border",
    },
    # Family 9: Ice & Crystallization
    "frost_crystal_refract": {
        "family": "ice",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless gleaming glacial ice-blue and frost-white Voronoi crystal facets with bright specular edge veins and deep arctic-cobalt interior depth",
    },
    "frost_ground_rime_decal": {
        "family": "ice",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Sharp branching 60-degree dendritic frost-crystal needles and icy rime veins spreading outward across the floor with zero circular pancake edge",
    },
    "frost_mist_shard_fb": {
        "family": "ice",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Swirling cold pale-cyan frost vapor studded with crisp glittering faceted diamond ice shards (4x4 OneShot)",
    },
}


# --------------------------------------------------------------------------- Exact Periodic Hex Lattice


def hex_lattice(u, v, nx=12, ny=7):
    """Exact H+V periodic hexagonal honeycomb field on u,v in [0, 1).

    Returns (edge_dist, vertex_dist, cell_hash):
      - edge_dist: 0.0 on hexagon cell boundary, ~0.5 at cell center
      - vertex_dist: 0.0 at every 3-way hex corner node
      - cell_hash: deterministic [0, 1] per-cell ID for subtle energy flicker/variation
    """
    # Scale into periodic hex-brick space where brick width=1.0, height=sqrt(3)
    # Using nx horizontal repeats and ny vertical 2-row repeats -> exact H & V periodicity!
    sx = u * float(nx)
    sy = v * float(ny) * SQRT3
    # Two staggered rectangular grids whose Voronoi cells are exact regular hexagons!
    # Grid A: integer centers (i, j * sqrt(3))
    # Grid B: shifted centers (i + 0.5, (j + 0.5) * sqrt(3))
    ax = sx - np.round(sx)
    ay = sy - np.round(sy / SQRT3) * SQRT3
    da2 = ax * ax + ay * ay

    bx = (sx - 0.5) - np.round(sx - 0.5)
    by = (sy - 0.5 * SQRT3) - np.round((sy - 0.5 * SQRT3) / SQRT3) * SQRT3
    db2 = bx * bx + by * by

    use_a = da2 <= db2
    lx = np.where(use_a, ax, bx)
    ly = np.where(use_a, ay, by)
    # Integer cell coordinates (wrapped modulo nx, ny so cell_hash tiles seamlessly!)
    ci = np.where(use_a, np.round(sx).astype(np.int64) % nx, (np.round(sx - 0.5).astype(np.int64) % nx) + nx)
    cj = np.where(use_a, np.round(sy / SQRT3).astype(np.int64) % ny, np.round((sy - 0.5 * SQRT3) / SQRT3).astype(np.int64) % ny)
    cell_hash = ((ci * 73856093 ^ cj * 19349663) & 0xFFFF) / 65535.0

    # Exact distance to hexagon boundary (point-top orientation, inradius = 0.5)
    alx, aly = np.abs(lx), np.abs(ly)
    hex_r = np.maximum(alx, 0.5 * alx + (0.5 * SQRT3) * aly)
    edge_dist = np.maximum(0.0, 0.5 - hex_r)

    # Exact distance to nearest of the 6 hex vertices (circumradius = 1/sqrt(3) at angles 30, 90, 150...)
    # Fold into first 60-deg wedge: vertex lies at (0, 1/sqrt(3)) or (0.5, 1/(2*sqrt(3)))
    v1 = np.sqrt(alx ** 2 + (aly - 1.0 / SQRT3) ** 2)
    v2 = np.sqrt((alx - 0.5) ** 2 + (aly - 0.5 / SQRT3) ** 2)
    vertex_dist = np.minimum(v1, v2)
    return edge_dist, vertex_dist, cell_hash


# =========================================================================== FAMILY 7: SHIELD & PARRY


def make_shield_hex_grid_flow(size=1024, seed=701):
    """1) H+V seamless translucent cyan-gold hexagonal honeycomb matrix w/ glowing node junctions."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n

    ed, vd, ch = hex_lattice(u, v, nx=12, ny=7)
    # Subtle energy flow shimmer across the lattice (100% periodic!)
    flow = periodic_fbm(n, [(3.0, 1.0), (7.0, 0.5)], seed + 1)

    # Crisp glowing cyan hex cell borders + subtle inner bevel highlight
    line_core = 1.0 - smoothstep(0.014, 0.036, ed)
    line_halo = np.exp(-((ed / 0.085) ** 1.6)) * 0.45
    # Bright warm gold-white glowing node junctions at every 3-way vertex!
    node_core = 1.0 - smoothstep(0.024, 0.058, vd)
    node_halo = np.exp(-((vd / 0.10) ** 1.7)) * 0.72
    # Clean dark negative-space cell interiors with very subtle faceted energy shimmer
    cell_fill = (0.06 + 0.08 * ch) * (0.55 + 0.45 * flow)

    alpha = np.clip(np.maximum.reduce([cell_fill, line_halo * (0.65 + 0.35 * flow), line_core * 0.92, node_halo * 0.85, node_core]), 0.0, 1.0)

    col_interior = np.array([10.0, 42.0, 68.0]) / 255.0
    col_cyan = np.array([48.0, 224.0, 255.0]) / 255.0
    col_gold = np.array([255.0, 214.0, 102.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    rgb = mix(col_interior[None, None, :], col_cyan[None, None, :], np.clip((line_core * 0.95 + line_halo * 0.85)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_gold[None, None, :], np.clip((node_halo * 0.85 + node_core * 0.92)[..., None], 0.0, 1.0))
    rgb = np.clip(rgb + col_white[None, None, :] * ((node_core * 0.78 + (line_core ** 2) * 0.25)[..., None]), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


def make_shield_hex_ripple_fb(cell=256, grid=4, seed=702):
    """2) 4x4 @ 256px OneShot: Concentric hexagonal energy shockwave ripple expanding across a hex lattice."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n
    dx = u - 0.5
    dy = v - 0.5
    # Point-top hexagonal metric distance from impact center
    r_hex = np.maximum(np.abs(dx), 0.5 * np.abs(dx) + (0.5 * SQRT3) * np.abs(dy))
    r_eu = np.sqrt(dx * dx + dy * dy)

    ed, vd, ch = hex_lattice(u, v, nx=10, ny=6)
    hex_lines = 1.0 - smoothstep(0.022, 0.052, ed)
    hex_nodes = 1.0 - smoothstep(0.032, 0.072, vd)
    hex_halo = np.exp(-((ed / 0.11) ** 1.5))

    col_cyan = np.array([42.0, 220.0, 255.0]) / 255.0
    col_gold = np.array([255.0, 212.0, 96.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    # Outer hex-shaped shield boundary fade (alpha == 0 cleanly well inside border!)
    shield_env = 1.0 - smoothstep(0.35, 0.445, r_hex)

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_cyan, (n, n, 3)).copy()
        else:
            e_t = 1.0 - (1.0 - frac) ** 1.65
            # Primary hexagonal shockwave ring expanding from 0.03 -> 0.43
            r_wave1 = 0.03 + 0.40 * e_t
            w1 = np.exp(-(((r_hex - r_wave1) / (0.042 + 0.022 * frac)) ** 2))
            # Secondary trailing harmonic ripple
            r_wave2 = max(0.0, r_wave1 - 0.095)
            w2 = np.exp(-(((r_hex - r_wave2) / 0.036) ** 2)) * 0.58 * smoothstep(0.08, 0.25, frac)
            # Crisp central impact burst flash on frames 0..4
            core_flash = np.exp(-((r_eu / (0.085 * (1.0 + 0.6 * frac))) ** 2)) * (1.0 - smoothstep(0.05, 0.34, frac))

            # Cells light up crisply as the hex ripple sweeps across them (per-cell phase pop!)
            wave_env = np.clip(w1 + w2, 0.0, 1.0)
            cell_pop = wave_env * (0.25 + 0.55 * ch) * (1.0 - smoothstep(0.65, 0.96, frac))
            lattice_lit = wave_env * (0.95 * hex_lines + 0.65 * hex_halo + 1.0 * hex_nodes)
            # Razor-sharp outer hex ring wave crest
            ring_crest = np.exp(-(((r_hex - r_wave1) / 0.016) ** 2)) * (1.0 - 0.55 * frac)

            life_fade = 1.0 - smoothstep(0.74, 0.98, frac)
            alpha = np.clip(np.maximum.reduce([cell_pop * 0.55, lattice_lit * 0.95, ring_crest * 0.98, core_flash]) * shield_env * life_fade, 0.0, 1.0)
            alpha = enforce_cell_border_zero(alpha, pad=5)

            rgb = mix(col_cyan[None, None, :], col_gold[None, None, :], np.clip((hex_nodes * 0.85 + ring_crest * 0.55 + core_flash * 0.45)[..., None], 0.0, 1.0))
            rgb = np.clip(rgb + col_white[None, None, :] * np.clip((core_flash * 0.95 + ring_crest * 0.65 + hex_nodes * wave_env * 0.55)[..., None], 0.0, 1.0), 0.0, 1.0)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_parry_deflect_spark_fb(cell=256, grid=4, seed=703):
    """3) 4x4 @ 256px OneShot: Razor-sharp directional golden-white ricochet spark fan & curved deflection arc."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # 0 top .. 1 bottom

    # Impact origin at lower-left (0.28, 0.68), sparks ricochet fan diagonally up-right!
    ox, oy = 0.28, 0.68
    dx = u - ox
    dy = oy - v  # +y upward
    rr = np.sqrt(dx * dx + dy * dy)
    ang = np.arctan2(dy, dx)

    rng = np.random.default_rng(seed + 5)
    n_sparks = 28
    # Fan of ricochet angles centered around +42 deg (+-48 deg spread!)
    sp_ang = rng.uniform(math.radians(-6.0), math.radians(92.0), size=n_sparks)
    sp_spd = rng.uniform(0.45, 1.02, size=n_sparks)
    sp_len = rng.uniform(0.055, 0.155, size=n_sparks)
    sp_w = rng.uniform(0.0045, 0.0095, size=n_sparks)
    sp_t0 = rng.uniform(0.0, 0.16, size=n_sparks)
    sp_die = rng.uniform(0.58, 0.94, size=n_sparks)

    col_amber = np.array([255.0, 152.0, 32.0]) / 255.0
    col_gold = np.array([255.0, 224.0, 108.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_gold, (n, n, 3)).copy()
        else:
            # 1) Razor 4-point parry impact flash star at (ox, oy) on frames 0..5
            star_fade = 1.0 - smoothstep(0.08, 0.40, frac)
            star_r = 0.24 * (0.65 + 0.65 * smoothstep(0.0, 0.12, frac)) * (1.0 - 0.55 * frac)
            # Rotated 12 deg for dynamic combat angle
            cr, sr = math.cos(0.22), math.sin(0.22)
            rx = dx * cr + dy * sr
            ry = -dx * sr + dy * cr
            star_core = np.exp(-((rr / max(0.055 * (1.0 - 0.4 * frac), 0.01)) ** 2)) * star_fade
            ray_h = np.exp(-((np.abs(ry) / 0.0085) ** 2)) * np.exp(-((np.abs(rx) / max(star_r, 0.02)) ** 1.3)) * star_fade
            ray_v = np.exp(-((np.abs(rx) / 0.0085) ** 2)) * np.exp(-((np.abs(ry) / max(star_r * 0.85, 0.02)) ** 1.3)) * star_fade
            star = np.clip(star_core * 1.35 + ray_h * 0.95 + ray_v * 0.90, 0.0, 1.0)

            # 2) Curved golden deflection arc sweeping outward from the parry point (frames 0..8)
            arc_r = 0.08 + 0.36 * (1.0 - (1.0 - min(frac * 1.4, 1.0)) ** 1.9)
            arc_env = smoothstep(-0.15, 0.25, ang) * (1.0 - smoothstep(1.30, 1.70, ang))
            arc_fade = (1.0 - smoothstep(0.32, 0.68, frac)) * smoothstep(0.0, 0.08, frac + 0.05)
            deflect_arc = np.exp(-(((rr - arc_r) / 0.016) ** 2)) * arc_env * arc_fade

            # 3) 28 razor-sharp directional ricochet spark needles & curved trails!
            spark_core = np.zeros((n, n), dtype=np.float64)
            spark_halo = np.zeros((n, n), dtype=np.float64)
            for i in range(n_sparks):
                if frac < sp_t0[i] or frac >= sp_die[i]:
                    continue
                life = (frac - sp_t0[i]) / max(sp_die[i] - sp_t0[i], 0.12)
                dt = frac - sp_t0[i]
                vx_s = math.cos(sp_ang[i]) * sp_spd[i] * 0.82
                vy_s = math.sin(sp_ang[i]) * sp_spd[i] * 0.82
                g_s = 0.55
                cx = ox + vx_s * dt
                cy = oy - (vy_s * dt - 0.5 * g_s * dt * dt)
                # Instantaneous tangent direction along curved ballistic ricochet
                tvx = vx_s
                tvy = vy_s - g_s * dt
                tmag = math.hypot(tvx, tvy) + 1e-6
                tx, ty = tvx / tmag, -tvy / tmag  # image coords (y down)
                # Offset vector from spark head
                px = u - cx
                py = v - cy
                # Along-tail projection (0 at head, +L behind tail)
                along = -(px * tx + py * ty)
                perp = np.abs(-px * ty + py * tx)
                cur_l = sp_len[i] * (0.55 + 0.75 * math.sin(life * math.pi)) * (1.0 - 0.35 * life)
                in_seg = (along >= -0.012) & (along <= cur_l)
                if not in_seg.any():
                    continue
                taper = np.clip(1.0 - np.maximum(along, 0.0) / max(cur_l, 0.01), 0.0, 1.0)
                fade_s = (1.0 - life ** 1.5) * smoothstep(0.0, 0.08, life + 0.04)
                w_c = sp_w[i] * (0.45 + 0.55 * taper)
                s_c = np.where(in_seg, np.exp(-((perp / np.maximum(w_c, 0.002)) ** 2)) * (taper ** 0.75) * fade_s, 0.0)
                s_h = np.where(in_seg, np.exp(-((perp / np.maximum(w_c * 2.8, 0.005)) ** 2)) * (taper ** 0.9) * fade_s * 0.55, 0.0)
                spark_core = np.maximum(spark_core, s_c)
                spark_halo = np.maximum(spark_halo, s_h)

            energy = np.clip(np.maximum.reduce([star, deflect_arc * 0.95, spark_core, spark_halo]), 0.0, 1.0)
            bd = np.minimum(np.minimum(u, 1.0 - u), np.minimum(v, 1.0 - v))
            alpha = np.clip(energy * smoothstep(0.025, 0.08, bd), 0.0, 1.0)
            alpha = enforce_cell_border_zero(alpha, pad=5)

            hot = np.clip(star * 1.15 + deflect_arc * 0.85 + spark_core * 1.1, 0.0, 1.0)
            rgb = mix(col_amber[None, None, :], col_gold[None, None, :], np.clip((energy * 1.25)[..., None], 0.0, 1.0))
            rgb = mix(rgb, col_white[None, None, :], (hot ** 1.4)[..., None])

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


# =========================================================================== FAMILY 8: HEALING & SUPPORT


def make_heal_petal_drift_fb(cell=256, grid=4, seed=801):
    """4) 4x4 @ 256px Seamless Loop: Delicate luminous emerald-mint & warm-gold fluttering lotus petals (distinct shapes!)."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5

    # 9 crisp botanical lotus petals fluttering in smooth circular/figure-8 loops (100% periodic at k=16 == k=0!)
    rng = np.random.default_rng(seed + 3)
    petals = [
        # (cx0, cy0, amp_x, amp_y, size, rot0, rot_amp, phase, is_gold)
        (0.00, 0.00, 0.045, 0.035, 0.115, 0.35, 0.42, 0.0, False),
        (-0.22, -0.16, 0.038, 0.032, 0.095, -0.55, 0.50, 0.9, True),
        (0.23, -0.14, 0.040, 0.030, 0.098, 0.85, 0.45, 1.8, False),
        (-0.24, 0.17, 0.035, 0.036, 0.088, 1.45, 0.48, 2.7, False),
        (0.22, 0.18, 0.038, 0.032, 0.092, -1.15, 0.42, 3.6, True),
        (0.02, -0.26, 0.042, 0.028, 0.082, 0.15, 0.55, 4.4, False),
        (-0.04, 0.25, 0.040, 0.028, 0.085, -0.45, 0.52, 5.2, False),
        (-0.12, 0.02, 0.032, 0.036, 0.072, 2.10, 0.60, 1.3, True),
        (0.14, -0.02, 0.032, 0.034, 0.075, -1.85, 0.58, 4.0, False),
    ]

    col_emerald = np.array([38.0, 214.0, 146.0]) / 255.0
    col_mint = np.array([174.0, 255.0, 224.0]) / 255.0
    col_gold = np.array([255.0, 226.0, 132.0]) / 255.0
    col_white = np.array([255.0, 255.0, 248.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        theta = 2.0 * math.pi * k / float(frames)
        acc_rgb = np.zeros((n, n, 3), dtype=np.float64)
        acc_a = np.zeros((n, n), dtype=np.float64)

        for cx0, cy0, ax, ay, sz, r0, ramp, ph, is_gold in petals:
            # Smooth periodic figure-8 flutter + gentle 3D foreshortening tumble!
            cx = cx0 + ax * math.sin(theta + ph)
            cy = cy0 + ay * math.sin(2.0 * theta + ph * 1.3) * 0.65 + ay * math.cos(theta + ph) * 0.45
            rot = r0 + ramp * math.sin(theta + ph * 0.8)
            # Subtle 3D tumbling foreshortening (never collapses to 0!)
            tilt_x = 0.62 + 0.38 * math.cos(theta + ph * 1.5)
            cr, sr = math.cos(rot), math.sin(rot)
            lx = ((u - cx) * cr + (v - cy) * sr) / max(sz * tilt_x, 0.01)
            ly = (-(u - cx) * sr + (v - cy) * cr) / max(sz, 0.01)

            # Iconic sculptural pointed lotus petal outline: ly in [-1, 1], width = sin(pi*(ly+1)/2)^0.75 * 0.55
            s_v = (ly + 1.0) * 0.5  # 0 base -> 1 pointed tip
            in_y = (s_v >= 0.0) & (s_v <= 1.0)
            s_c = np.clip(s_v, 0.0, 1.0)
            w_p = 0.58 * (np.sin(s_c * math.pi) ** 0.78) * (1.0 - 0.18 * s_c)
            # Signed normalized distance inside petal
            d_petal = np.abs(lx) / np.maximum(w_p, 0.01)
            p_a = np.where(in_y, 1.0 - smoothstep(0.84, 1.04, d_petal), 0.0)
            # Crisp tip & base rounding
            p_a *= smoothstep(0.0, 0.06, s_c) * (1.0 - smoothstep(0.95, 1.0, s_c))
            # Delicate soft bioluminescent halo hugging the crisp petal silhouette
            halo = np.where(in_y, np.exp(-((np.maximum(d_petal - 0.85, 0.0) / 0.55) ** 2)) * 0.24 * np.sin(s_c * math.pi), 0.0)
            cur_a = np.clip(np.maximum(p_a * 0.96, halo), 0.0, 1.0)

            # Botanical petal shading: warm golden stem base, luminous center vein, bright mint/gold edge rim
            vein = np.exp(-((np.abs(lx) / 0.075) ** 2)) * np.sin(s_c * math.pi) * 0.45
            rim = smoothstep(0.58, 0.94, d_petal) * 0.55
            base_c = col_gold if is_gold else col_emerald
            tip_c = col_white if is_gold else col_mint
            p_rgb = mix(base_c[None, None, :], tip_c[None, None, :], np.clip((s_c * 0.72 + rim * 0.45)[..., None], 0.0, 1.0))
            p_rgb = mix(p_rgb, col_gold[None, None, :], np.clip(((1.0 - s_c) ** 2.2 * 0.75 + vein)[..., None], 0.0, 1.0))
            p_rgb = np.clip(p_rgb + col_white[None, None, :] * (vein * 0.35)[..., None], 0.0, 1.0)

            # Clean over-compositing in straight RGBA
            blend = cur_a * (1.0 - acc_a * 0.65)
            new_a = np.clip(acc_a + cur_a * (1.0 - acc_a), 0.0, 1.0)
            acc_rgb = np.where(
                new_a[..., None] > 1e-5,
                (acc_rgb * acc_a[..., None] + p_rgb * blend[..., None]) / np.maximum(acc_a[..., None] + blend[..., None], 1e-5),
                acc_rgb,
            )
            acc_a = new_a

        acc_a = enforce_cell_border_zero(acc_a, pad=5)
        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(acc_rgb, acc_a)
    return sheet


def make_heal_ribbon_flow(size=1024, seed=802):
    """5) H+V seamless silky rising emerald-jade & pale-gold ascending healing light streams."""
    n = size
    vx, vy = curl_field(n, 2.8, seed + 1)
    # VERTICAL rising silk streams (aspect_x > aspect_y -> tall slender vertical ribbons!)
    s_lo = periodic_fbm(n, [(4.5, 1.0), (9.5, 0.55), (19.0, 0.22)], seed + 2, aspect_x=1.75, aspect_y=0.28)
    s_hi = periodic_fbm(n, [(9.0, 1.0), (20.0, 0.48)], seed + 3, aspect_x=1.65, aspect_y=0.32)
    gap_f = periodic_fbm(n, [(3.5, 1.0), (7.5, 0.50)], seed + 4, aspect_x=1.35, aspect_y=0.45)

    w_lo = warp_periodic(s_lo, vx * 14.0, vy * 28.0)
    w_hi = warp_periodic(s_hi, vx * 10.0, vy * 22.0)
    w_gap = warp_periodic(gap_f, vx * 12.0, vy * 22.0)

    # Silky luminous ribbons + delicate thin golden light filaments
    silk = np.clip(1.0 - np.abs(2.0 * w_lo - 1.0), 0.0, 1.0) ** 1.85
    fine = np.clip(1.0 - np.abs(2.0 * w_hi - 1.0), 0.0, 1.0) ** 2.4
    comb = 0.68 * silk + 0.32 * fine * (0.45 + 0.55 * w_lo)
    gap = smoothstep(0.24, 0.72, 0.60 * w_gap + 0.40 * w_lo)
    alpha = np.clip(smoothstep(0.14, 0.64, comb) * (0.24 + 0.76 * gap) * 0.92, 0.0, 1.0)

    col_jade = np.array([18.0, 148.0, 102.0]) / 255.0
    col_mint = np.array([86.0, 242.0, 184.0]) / 255.0
    col_gold = np.array([255.0, 234.0, 162.0]) / 255.0
    col_white = np.array([255.0, 255.0, 248.0]) / 255.0

    hot = smoothstep(0.56, 0.92, silk) * (0.50 + 0.50 * fine)
    rgb = mix(col_jade[None, None, :], col_mint[None, None, :], np.clip((0.35 + 0.65 * comb)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_gold[None, None, :], np.clip((hot * 0.88 + fine * 0.35)[..., None], 0.0, 1.0))
    rgb = np.clip(rgb + col_white[None, None, :] * ((hot ** 2.2)[..., None] * 0.62), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


def make_heal_botanical_decal(size=1024, seed=803):
    """6) Serene feathered emerald-and-gold botanical lotus mandala ground seal (alpha=0 well inside border)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    r = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    nz = periodic_fbm(n, [(6.0, 1.0), (14.0, 0.5)], seed + 1)

    # 1) Layered 8-petal inner + 8-petal outer lotus mandala geometry (strictly integer 8-fold symmetry!)
    def lotus_ring(n_petals, phase, r_in, r_out, sharpness=0.72):
        sec = 2.0 * math.pi / n_petals
        a_loc = ((ang - phase + sec * 0.5) % sec) - sec * 0.5
        # Pointed botanical petal contour: outer radius peaks at a_loc=0, dips cleanly between petals
        a_norm = np.abs(a_loc) / (sec * 0.5)
        r_edge = r_in + (r_out - r_in) * ((1.0 - a_norm ** 1.45) ** sharpness)
        # Soft filled petal body + crisp gold filigree contour line + center spine vein!
        inside = smoothstep(r_in - 0.01, r_in + 0.025, r) * (1.0 - smoothstep(r_edge - 0.012, r_edge + 0.008, r))
        outline = np.exp(-(((r - r_edge) / 0.0055) ** 2)) * smoothstep(r_in, r_in + 0.03, r)
        vein = np.exp(-((a_norm / 0.065) ** 2)) * inside * (1.0 - smoothstep(r_out * 0.85, r_out, r))
        return inside, outline, vein

    in1, out1, v1 = lotus_ring(8, 0.0, 0.045, 0.215, sharpness=0.68)
    in2, out2, v2 = lotus_ring(8, math.pi / 8.0, 0.145, 0.365, sharpness=0.78)
    # Delicate outer 16-lobe filigree laurel ring
    in3, out3, _ = lotus_ring(16, 0.0, 0.30, 0.405, sharpness=0.90)

    # Fine concentric sanctuary rings (delicate gold hairlines, NOT thick neon rings!)
    ring_inner = np.exp(-(((r - 0.068) / 0.0045) ** 2))
    ring_mid = np.exp(-(((r - 0.228) / 0.0055) ** 2))
    ring_outer = np.exp(-(((r - 0.375) / 0.0050) ** 2)) * (0.45 + 0.55 * np.cos(8.0 * ang) ** 2)
    # 8 glowing golden dewdrop nodes at petal tips
    a8 = ((ang + math.pi / 8.0) % (math.pi / 4.0)) - math.pi / 8.0
    tip_d = np.sqrt((r - 0.392) ** 2 + (r * a8) ** 2)
    nodes = np.exp(-((tip_d / 0.013) ** 2))

    # Serene soft emerald aura pool beneath the filigree fading invisibly to 0 well inside r <= 0.46
    soft_pool = (1.0 - smoothstep(0.08, 0.43, r + 0.025 * (nz - 0.5))) * 0.42
    petals_fill = np.clip(in1 * 0.48 + in2 * 0.38 + in3 * 0.24, 0.0, 0.72)
    gold_filigree = np.clip(out1 * 0.95 + out2 * 0.92 + out3 * 0.55 + v1 * 0.45 + v2 * 0.38 + ring_inner * 0.85 + ring_mid * 0.90 + ring_outer * 0.75 + nodes, 0.0, 1.0)

    safe_r = 1.0 - smoothstep(0.39, 0.46, r)
    alpha = np.clip(np.maximum.reduce([soft_pool, petals_fill, gold_filigree * 0.96]) * safe_r, 0.0, 1.0)
    alpha[r >= 0.465] = 0.0
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_deep_em = np.array([16.0, 108.0, 78.0]) / 255.0
    col_emerald = np.array([58.0, 224.0, 162.0]) / 255.0
    col_gold = np.array([255.0, 222.0, 124.0]) / 255.0
    col_ivory = np.array([255.0, 252.0, 236.0]) / 255.0

    rgb = mix(col_deep_em[None, None, :], col_emerald[None, None, :], np.clip((0.35 + 0.65 * petals_fill + 0.25 * nz)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_gold[None, None, :], np.clip((gold_filigree * 0.96)[..., None], 0.0, 1.0))
    rgb = np.clip(rgb + col_ivory[None, None, :] * ((gold_filigree ** 2.4 * 0.65 + nodes * 0.55)[..., None]), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


# =========================================================================== FAMILY 9: ICE & CRYSTALLIZATION


def make_frost_crystal_refract(size=1024, seed=901):
    """7) H+V seamless gleaming glacial ice-blue & frost-white Voronoi crystal facets w/ specular veins."""
    n = size
    rng = np.random.default_rng(seed + 1)
    # Periodic Voronoi crystal facets (68 sharp mineral cells!)
    num_pts = 68
    pts = rng.uniform(0.0, 1.0, size=(num_pts, 2))
    cell_tilt = rng.uniform(0.0, 1.0, size=num_pts)
    tree = cKDTree(pts, boxsize=1.0)

    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n
    # Subtle crystalline internal refraction warp (periodic!)
    vx, vy = curl_field(n, 5.0, seed + 2)
    q = np.stack([u.ravel(), v.ravel()], axis=-1)
    dists, idx = tree.query(q, k=2)
    c_id = idx[:, 0].reshape(n, n)
    edge_d = (dists[:, 1] - dists[:, 0]).reshape(n, n)
    edge_n = np.clip(edge_d / max(float(np.percentile(edge_d, 98.0)), 1e-6), 0.0, 1.0)

    # Secondary fine hairline internal ice fractures
    pts2 = rng.uniform(0.0, 1.0, size=(160, 2))
    d2, _ = cKDTree(pts2, boxsize=1.0).query(q, k=2)
    edge2 = np.clip((d2[:, 1] - d2[:, 0]).reshape(n, n) / max(float(np.percentile(d2[:, 1] - d2[:, 0], 98.0)), 1e-6), 0.0, 1.0)

    # Per-facet flat mineral refraction tone + subtle directional specular gradient inside each crystal plane!
    facet_tone = cell_tilt[c_id]
    dx_c = ((u - pts[c_id, 0] + 0.5) % 1.0) - 0.5
    dy_c = ((v - pts[c_id, 1] + 0.5) % 1.0) - 0.5
    plane_grad = np.clip(0.5 + (dx_c * 3.8 + dy_c * 4.6) * (facet_tone - 0.5) * 2.4, 0.0, 1.0)
    internal_frost = warp_periodic(periodic_fbm(n, [(6.0, 1.0), (16.0, 0.55), (34.0, 0.25)], seed + 3), vx * 10.0, vy * 10.0)

    # Razor-bright specular frost-white crystal edge ridges & internal fracture glints!
    ridge_main = np.exp(-((edge_n / 0.085) ** 1.65))
    ridge_fine = np.exp(-((edge2 / 0.065) ** 1.75)) * 0.58
    rim_glint = np.clip(ridge_main + ridge_fine, 0.0, 1.0)

    col_cobalt = np.array([14.0, 56.0, 118.0]) / 255.0
    col_glacier = np.array([54.0, 182.0, 240.0]) / 255.0
    col_ice = np.array([164.0, 236.0, 255.0]) / 255.0
    col_white = np.array([248.0, 253.0, 255.0]) / 255.0

    # Deep arctic-cobalt interior depth contrasting against gleaming cyan & frost-white facet edges!
    body_t = np.clip(0.18 + 0.58 * facet_tone + 0.24 * plane_grad, 0.0, 1.0)
    rgb = mix(col_cobalt[None, None, :], col_glacier[None, None, :], body_t[..., None])
    rgb = mix(rgb, col_ice[None, None, :], np.clip((0.35 * internal_frost + 0.45 * (facet_tone > 0.72).astype(np.float64) * plane_grad)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip((rim_glint * 0.96)[..., None], 0.0, 1.0))

    # Translucent crystalline alpha (0.62 in clear cobalt panes -> 0.98 along frosted specular ridges!)
    alpha = np.clip(0.60 + 0.22 * internal_frost + 0.38 * rim_glint, 0.0, 0.98)
    return to_rgba_u8(rgb, alpha)


def make_frost_ground_rime_decal(size=1024, seed=902):
    """8) Sharp branching 60-deg dendritic frost-crystal needles & icy rime veins (zero circular pancake edge!)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    r = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    nz = periodic_fbm(n, [(6.0, 1.0), (16.0, 0.6), (36.0, 0.3)], seed + 1)

    # Draw 12 razor-sharp branching 60-degree dendritic ice ferns radiating outward from center!
    rng = np.random.default_rng(seed + 13)
    dend_img = Image.new("L", (n, n), 0)
    pen = ImageDraw.Draw(dend_img)
    n_arms = 12
    base_angs = np.linspace(0.0, 2.0 * math.pi, n_arms, endpoint=False) + rng.uniform(-0.10, 0.10, size=n_arms)

    def draw_branch(x0, y0, angle, length, width, depth):
        steps = 8 if depth == 0 else 5
        pts = [(x0, y0)]
        cx, cy, ca = x0, y0, angle
        step_len = length / float(steps)
        for s_i in range(1, steps + 1):
            frac = s_i / float(steps)
            ca += rng.uniform(-0.04, 0.04)
            cx += math.cos(ca) * step_len
            cy += math.sin(ca) * step_len
            # Stay strictly inside safe radius <= 0.445
            if math.hypot(cx / n - 0.5, cy / n - 0.5) > 0.442:
                break
            pts.append((cx, cy))
            # True 60-degree hexagonal ice crystal fern side-needles!
            if depth < 2 and s_i >= 2 and s_i <= steps - 1:
                sub_len = length * (0.44 - 0.14 * depth) * (1.05 - 0.55 * frac)
                for side in (-1.0, 1.0):
                    if depth == 0 or rng.random() < 0.78:
                        draw_branch(cx, cy, ca + side * math.radians(58.0 + rng.uniform(-5.0, 5.0)), sub_len, max(1.4, width * 0.56), depth + 1)
        for j in range(len(pts) - 1):
            w_px = max(1, int(round(width * (1.0 - 0.72 * j / max(len(pts) - 1, 1)))))
            pen.line([pts[j], pts[j + 1]], fill=255, width=w_px)

    for i, a0 in enumerate(base_angs):
        arm_len = (0.425 if i % 2 == 0 else 0.345) * n * rng.uniform(0.92, 1.02)
        draw_branch(0.5 * n, 0.5 * n, a0, arm_len, 8.0 if i % 2 == 0 else 6.0, 0)

    dend_raw = np.asarray(dend_img, dtype=np.float64) / 255.0
    # Crisp bright dendritic needle core + soft icy rime frost halo clinging strictly to the branches (ZERO round pancake!)
    rime_halo = gaussian_filter(dend_raw, 9.0) * (0.55 + 0.65 * nz)
    rime_fine = gaussian_filter(dend_raw, 2.2) * (0.70 + 0.30 * nz)
    # Small irregular crystalline frost core at epicenter
    star_r = r + 0.045 * np.cos(6.0 * ang) * 0.45 + 0.04 * (nz - 0.5)
    ice_core = (1.0 - smoothstep(0.05, 0.16, star_r)) * (0.55 + 0.45 * nz)

    safe_r = 1.0 - smoothstep(0.40, 0.46, r)
    alpha = np.clip(np.maximum.reduce([dend_raw * 0.98, rime_fine * 0.85, rime_halo * 0.92, ice_core * 0.78]) * safe_r, 0.0, 1.0)
    alpha[r >= 0.465] = 0.0
    alpha = enforce_cell_border_zero(alpha, pad=16)

    col_deep_ice = np.array([28.0, 118.0, 196.0]) / 255.0
    col_cyan = np.array([124.0, 224.0, 255.0]) / 255.0
    col_frost = np.array([242.0, 251.0, 255.0]) / 255.0

    rgb = mix(col_deep_ice[None, None, :], col_cyan[None, None, :], np.clip((0.35 + 0.65 * nz + 0.45 * rime_fine)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_frost[None, None, :], np.clip((dend_raw * 0.95 + rime_fine * 0.45)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


def make_frost_mist_shard_fb(cell=256, grid=4, seed=903):
    """9) 4x4 @ 256px OneShot: Swirling cold pale-cyan frost vapor studded w/ crisp glittering diamond ice shards."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    r = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    vx, vy = curl_field(n, 3.2, seed + 1)
    fbm_lo = periodic_fbm(n, [(3.0, 1.0), (7.0, 0.6), (15.0, 0.3)], seed + 2)
    fbm_hi = periodic_fbm(n, [(8.0, 1.0), (18.0, 0.5)], seed + 3)

    # 20 crisp faceted diamond ice shards swirling & glittering outward inside the cold vapor!
    rng = np.random.default_rng(seed + 17)
    n_shards = 20
    sh_a = np.linspace(0.0, 2.0 * math.pi, n_shards, endpoint=False) + rng.uniform(-0.22, 0.22, size=n_shards)
    sh_r0 = rng.uniform(0.04, 0.14, size=n_shards)
    sh_spd = rng.uniform(0.18, 0.34, size=n_shards)
    sh_sz = rng.uniform(0.018, 0.044, size=n_shards)
    sh_rot0 = rng.uniform(0.0, 2.0 * math.pi, size=n_shards)
    sh_spin = rng.uniform(-2.6, 2.6, size=n_shards)
    sh_t0 = rng.uniform(0.0, 0.22, size=n_shards)
    sh_die = rng.uniform(0.72, 0.96, size=n_shards)

    col_glacier = np.array([62.0, 182.0, 238.0]) / 255.0
    col_vapor = np.array([186.0, 240.0, 255.0]) / 255.0
    col_white = np.array([252.0, 255.0, 255.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_vapor, (n, n, 3)).copy()
        else:
            exp_t = 1.0 - (1.0 - frac) ** 1.8
            swirl_a = ang + 2.1 * np.exp(-r * 3.5)
            sdx = np.cos(swirl_a + 1.4) * 16.0 * exp_t
            sdy = np.sin(swirl_a + 1.4) * 16.0 * exp_t
            w_lo = warp_periodic(fbm_lo, vx * (10.0 + 16.0 * exp_t) + sdx, vy * (10.0 + 16.0 * exp_t) + sdy)
            w_hi = warp_periodic(fbm_hi, vx * (8.0 + 12.0 * exp_t) + sdx, vy * (8.0 + 12.0 * exp_t) + sdy)

            # Swirling icy mist puff expanding & fading softly
            r_lim = 0.20 + 0.24 * exp_t
            mist_env = (1.0 - smoothstep(r_lim * 0.42, r_lim, r + 0.06 * (w_lo - 0.5)))
            # Delicate wispy cold vapor filaments (not a flat opaque cotton ball!)
            fil = np.clip(1.0 - np.abs(2.0 * w_lo - 1.0), 0.0, 1.0) ** 1.55
            mist_fade = smoothstep(0.0, 0.14, frac + 0.06) * (1.0 - smoothstep(0.62, 0.96, frac))
            mist_a = np.clip(mist_env * (0.34 + 0.66 * fil) * (0.55 + 0.45 * w_hi) * 0.72 * mist_fade, 0.0, 0.78)

            # 20 glittering faceted diamond ice shards (sharp specular crystal edges!)
            shard_a = np.zeros((n, n), dtype=np.float64)
            shard_glint = np.zeros((n, n), dtype=np.float64)
            for i in range(n_shards):
                if frac < sh_t0[i] or frac >= sh_die[i]:
                    continue
                life = (frac - sh_t0[i]) / max(sh_die[i] - sh_t0[i], 0.15)
                a_cur = sh_a[i] + 0.45 * life
                r_cur = sh_r0[i] + sh_spd[i] * (1.0 - (1.0 - life) ** 1.7)
                cx = math.cos(a_cur) * r_cur
                cy = math.sin(a_cur) * r_cur
                rot = sh_rot0[i] + sh_spin[i] * life
                cr, sr = math.cos(rot), math.sin(rot)
                sz = sh_sz[i] * (0.65 + 0.55 * smoothstep(0.0, 0.18, life)) * (1.0 - smoothstep(0.68, 1.0, life))
                if sz < 0.006:
                    continue
                lx = (u - cx) * cr + (v - cy) * sr
                ly = -(u - cx) * sr + (v - cy) * cr
                # Crisp elongated diamond crystal facet: |lx|/(sz*1.35) + |ly|/(sz*0.58) <= 1
                d_dia = np.abs(lx) / (sz * 1.35) + np.abs(ly) / (sz * 0.58)
                cur_s = 1.0 - smoothstep(0.82, 1.04, d_dia)
                # Twinkling specular facet split (one half gleaming white, other half ice-cyan!)
                twinkle = 0.55 + 0.45 * math.sin(life * math.pi * 3.0 + i)
                glint = cur_s * np.where(lx + ly * 0.6 > 0.0, 0.95 * twinkle, 0.35)
                shard_a = np.maximum(shard_a, cur_s * 0.98)
                shard_glint = np.maximum(shard_glint, glint)

            alpha = np.clip(np.maximum(mist_a, shard_a) * (1.0 - smoothstep(0.37, 0.46, r)), 0.0, 1.0)
            alpha = enforce_cell_border_zero(alpha, pad=5)

            rgb = mix(col_glacier[None, None, :], col_vapor[None, None, :], np.clip((0.35 + 0.65 * w_hi + 0.35 * fil)[..., None], 0.0, 1.0))
            rgb = mix(rgb, col_white[None, None, :], np.clip((shard_glint + shard_a * 0.35)[..., None], 0.0, 1.0))

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


BUILDERS = {
    "shield_hex_grid_flow": make_shield_hex_grid_flow,
    "shield_hex_ripple_fb": make_shield_hex_ripple_fb,
    "parry_deflect_spark_fb": make_parry_deflect_spark_fb,
    "heal_petal_drift_fb": make_heal_petal_drift_fb,
    "heal_ribbon_flow": make_heal_ribbon_flow,
    "heal_botanical_decal": make_heal_botanical_decal,
    "frost_crystal_refract": make_frost_crystal_refract,
    "frost_ground_rime_decal": make_frost_ground_rime_decal,
    "frost_mist_shard_fb": make_frost_mist_shard_fb,
}


# =========================================================================== Baking & Registration


def write_spec_json(specs_dir, name, meta):
    os.makedirs(specs_dir, exist_ok=True)
    spec = {
        "engine": "procedural",
        "recipe": "expanded_bakers",
        "family": meta["family"],
        "generator": "kit/vfx/expanded_bakers.py",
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
    """Atomically register baked expansion textures in assets/effects/_textures.json."""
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
        raise ValueError(f"Unknown expansion texture '{name}'. Expected one of: {', '.join(BUILDERS)}")
    rgba = BUILDERS[name]()
    os.makedirs(out_dir, exist_ok=True)
    png_path = os.path.join(out_dir, f"{name}.png")
    Image.fromarray(rgba, "RGBA").save(png_path)
    spec_path = write_spec_json(specs_dir, name, TEXTURES[name])
    return {
        "name": name,
        "family": TEXTURES[name]["family"],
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
    parser = argparse.ArgumentParser(description="Bake 9 crisp AAA VFX textures for Families 7, 8 & 9.")
    parser.add_argument("names", nargs="*", help="Optional subset of texture names to bake (default: all 9).")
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
        print(json.dumps({"schema": 1, "status": "fail", "summary": f"expanded_bakers: {exc}", "next_action": "check arguments"}))
        return 1

    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass",
                "summary": f"expanded_bakers: baked {len(results)} expansion VFX texture(s)" + (f" (registry={total_reg})" if total_reg is not None else ""),
                "next_action": "Visually inspect key PNGs over dark and daylight backdrops",
                "textures": results,
                "registry_count": total_reg,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
