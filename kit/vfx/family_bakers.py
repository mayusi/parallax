#!/usr/bin/env python3
"""family_bakers.py — Modular Procedural Texture & Flipbook Baker for Parallax VFX Families 2, 3, 4 & 6.

Generates 13 crisp, high-contrast, 100% deterministic 1024x1024 straight-RGBA textures
(max_border_alpha == 0 on every non-tiling sheet & flipbook cell border):

  Family 2 — Water & Liquid (4):
    1. water_caustic_flow       (1024x1024, H+V seamless tileable ocean-teal caustic flow)
    2. water_crest_foam_streak  (1024x1024, H-seamless tileable frothy crest foam, top/bottom alpha=0)
    3. water_splash_arc_fb      (4x4 @ 256px OneShot translucent water sheet shattering into droplets)
    4. water_wet_trail_decal    (1024x1024 elongated sweeping wet caustic ground trail decal)

  Family 3 — Mesh VFX & Sculpted Silhouettes (2):
    5. mesh_golden_vortex_flow  (1024x1024, H+V seamless tileable burnished-gold/ivory vortex streaks)
    6. mesh_slash_energy_arc    (1024x1024 beveled white-hot leading edge + speed streaks slash arc)

  Family 4 — 2D Anime / Sakuga VFX (4, bold hand-inked cel craft, zero muddy blur):
    7. sakuga_draw_slash_fb     (4x4 @ 256px OneShot iaijutsu draw-slash crescent + ink shards)
    8. sakuga_ink_burst_fb      (4x4 @ 256px OneShot 2-tone cel dust/smoke puffs + tapered ink outlines)
    9. sakuga_speed_slash_cut   (1024x1024 razor-sharp diagonal calligraphic anime slash cut streak)
   10. sakuga_cel_sparks_fb     (4x4 @ 256px OneShot angular 4-point anime star glints & motion streaks)

  Family 6 — Physics & Realistic Daylight PBR (3, 100% matte Daylight craft, zero neon):
   11. pbr_matte_dust_plume_fb  (4x4 @ 256px OneShot sunlit tan/earth dust plume w/ self-shadowing)
   12. pbr_ground_crater_decal  (1024x1024 realistic cracked concrete crater + radiating fractures)
   13. pbr_gravel_debris_spray  (1024x1024 sharp faceted concrete/gravel splinters + dust flecks)

Usage:
    python kit/vfx/family_bakers.py [--out build/textures] [--specs assets/textures]
                                    [--registry assets/effects/_textures.json] [name ...]
"""

import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import binary_dilation, distance_transform_edt, gaussian_filter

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
    # Family 2: Water & Liquid
    "water_caustic_flow": {
        "family": "water",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless luminous ocean-teal water body with crisp glowing Voronoi caustic webbing and current streaks",
    },
    "water_crest_foam_streak": {
        "family": "water",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "x",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H-seamless frothy white seafoam crest at top breaking downward into lacy turquoise foam tendrils and droplets (top/bottom alpha=0)",
    },
    "water_splash_arc_fb": {
        "family": "water",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Sweeping translucent ocean-teal water sheet arc bursting upward and shattering into crisp specular droplets and white mist spray (4x4 OneShot)",
    },
    "water_wet_trail_decal": {
        "family": "water",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Elongated sweeping splash/caustic ground trail decal with organic lacy shoreline edges blending cleanly into Night and Daylight floors",
    },
    # Family 3: Mesh VFX & Sculpted Silhouettes
    "mesh_golden_vortex_flow": {
        "family": "mesh",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "H+V seamless burnished-gold and incandescent ivory directional helical energy streaks separated by crisp negative-space channels",
    },
    "mesh_slash_energy_arc": {
        "family": "mesh",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Crisp beveled action-slash arc texture with blazing white-hot leading edge, vibrant luminous core band, and feathery trailing speed streaks",
    },
    # Family 4: 2D Anime / Sakuga VFX
    "sakuga_draw_slash_fb": {
        "family": "sakuga",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Hand-inked 2D iaijutsu draw-slash crescent with thick calligraphic black outlines, stark white-hot blade smear, vermilion accent cut, snapping into angular ink shards (4x4 OneShot)",
    },
    "sakuga_ink_burst_fb": {
        "family": "sakuga",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Crisp 2D hand-drawn anime impact dust/smoke clouds with hard 2-tone cel shading (ivory + cool slate) and bold tapered black contour ink outlines (4x4 OneShot)",
    },
    "sakuga_speed_slash_cut": {
        "family": "sakuga",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Razor-sharp diagonal calligraphic anime slash cut streak with blazing white core, vermilion rim accent, stark black ink border, and brush bristles",
    },
    "sakuga_cel_sparks_fb": {
        "family": "sakuga",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Snappy hand-drawn 2D angular 4-point anime star glints and curved cel motion-streak sparks with crisp inked edges (4x4 OneShot)",
    },
    # Family 6: Physics & Realistic Daylight PBR
    "pbr_matte_dust_plume_fb": {
        "family": "pbr",
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Realistic matte billowing dry tan/concrete earth dust plume with top-down Daylight self-shadowing (warm ochre top to cool umber underside, 4x4 OneShot)",
    },
    "pbr_ground_crater_decal": {
        "family": "pbr",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Realistic dark cracked concrete impact crater with sharp radiating fracture lines and powdered rubble halo fading smoothly to alpha=0",
    },
    "pbr_gravel_debris_spray": {
        "family": "pbr",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Sharp angular faceted concrete and gravel splinters with matte Daylight shading and fine airborne dust flecks",
    },
}


# =========================================================================== FAMILY 2: WATER & LIQUID


def make_water_caustic_flow(size=1024, seed=201):
    """1) H+V seamless luminous ocean-teal water body with crisp Voronoi caustic webbing & current streaks."""
    n = size
    vx, vy = curl_field(n, 3.2, seed + 1)
    # Horizontal-flowing current streaks (aspect_x < aspect_y -> flows cleanly along U on wave shells!)
    curr_lo = periodic_fbm(n, [(4.0, 1.0), (9.0, 0.55), (18.0, 0.25)], seed + 2, aspect_x=0.38, aspect_y=1.55)
    curr_hi = periodic_fbm(n, [(9.0, 1.0), (20.0, 0.50)], seed + 3, aspect_x=0.45, aspect_y=1.45)
    w_curr = warp_periodic(curr_lo, vx * 22.0, vy * 12.0)
    w_fine = warp_periodic(curr_hi, vx * 16.0, vy * 10.0)

    # Dual-scale periodic Voronoi caustic webbing (F2 - F1 sharp bright cell ridges!)
    _, e1 = periodic_worley(n, 42, seed + 4, stretch_y=1.0)
    _, e2 = periodic_worley(n, 95, seed + 5, stretch_y=1.0)
    ew1 = warp_periodic(e1, vx * 20.0, vy * 16.0)
    ew2 = warp_periodic(e2, vx * 14.0, vy * 12.0)
    caustic_big = np.exp(-((ew1 / 0.135) ** 1.85))
    caustic_fine = np.exp(-((ew2 / 0.11) ** 1.9)) * 0.55
    caustic = np.clip(caustic_big + caustic_fine * (0.55 + 0.45 * w_curr), 0.0, 1.0)

    # Stylized ocean palette: deep azure troughs -> rich turquoise mid-water -> glowing cyan-white caustic web
    col_deep = np.array([10.0, 52.0, 92.0]) / 255.0
    col_teal = np.array([18.0, 142.0, 168.0]) / 255.0
    col_aqua = np.array([78.0, 218.0, 232.0]) / 255.0
    col_white = np.array([242.0, 253.0, 255.0]) / 255.0

    streak_fil = np.clip(1.0 - np.abs(2.0 * w_curr - 1.0), 0.0, 1.0) ** 2.1
    rgb = mix(col_deep[None, None, :], col_teal[None, None, :], np.clip(0.25 + 0.75 * w_curr, 0.0, 1.0)[..., None])
    rgb = mix(rgb, col_aqua[None, None, :], np.clip((0.42 * streak_fil + 0.35 * w_fine * w_curr)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip((caustic ** 1.25)[..., None] * 0.94, 0.0, 1.0))

    # Translucent glossy alpha (0.52 in calm troughs -> 0.96 on bright caustic crests & current streaks)
    alpha = np.clip(0.50 + 0.24 * w_curr + 0.18 * streak_fil + 0.36 * caustic, 0.0, 0.98)
    return to_rgba_u8(rgb, alpha)


def make_water_crest_foam_streak(size=1024, seed=202):
    """2) H-seamless frothy white seafoam crest at top (v=0.75..0.95) breaking down into lacy turquoise tendrils."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    v_up = 1.0 - (yy + 0.5) / n  # 1.0 at top (crest lip), 0.0 at bottom (wave base)

    vx, vy = curl_field(n, 4.0, seed + 1)
    # Periodic in X & Y so horizontal tiling along wave arc is 100% seamless!
    foam_lo = periodic_fbm(n, [(4.0, 1.0), (9.0, 0.65), (20.0, 0.35)], seed + 2, aspect_x=1.25, aspect_y=0.75)
    foam_hi = periodic_fbm(n, [(12.0, 1.0), (26.0, 0.60), (54.0, 0.30)], seed + 3, aspect_x=1.35, aspect_y=0.85)
    w_lo = warp_periodic(foam_lo, vx * 24.0, vy * 28.0)
    w_hi = warp_periodic(foam_hi, vx * 16.0, vy * 22.0)
    _, w_edge = periodic_worley(n, 64, seed + 4, stretch_y=1.0)
    lace = np.exp(-((warp_periodic(w_edge, vx * 18.0, vy * 22.0) / 0.17) ** 1.7))

    # Dense frothy white seafoam crest band at top (v_up in 0.72..0.95), feathered cleanly to 0 at v_up=1.0!
    crest_top = 0.965 - 0.045 * (1.0 - w_lo)
    crest_bot = 0.70 - 0.12 * w_lo - 0.06 * w_hi
    crest_band = smoothstep(crest_bot, crest_bot + 0.14, v_up) * (1.0 - smoothstep(crest_top - 0.055, crest_top, v_up))

    # Lacy tendrils streaming downward from crest across v_up in 0.12..0.78
    tendril_env = smoothstep(0.06 + 0.18 * (1.0 - w_lo), 0.36, v_up) * (1.0 - smoothstep(0.88, 0.97, v_up))
    tendrils = tendril_env * (0.58 * lace + 0.42 * (np.clip(1.0 - np.abs(2.0 * w_lo - 1.0), 0.0, 1.0) ** 2.0)) * (0.45 + 0.55 * w_hi)

    # Scattered crisp sea-spray droplets below and above the crest (periodic in X!)
    rng = np.random.default_rng(seed + 9)
    drops = np.zeros((n, n), dtype=np.float64)
    for _ in range(180):
        px = rng.uniform(0.0, n)
        py = rng.uniform(0.08 * n, 0.84 * n)
        rad = rng.uniform(2.2, 6.2)
        iy0, iy1 = max(6, int(py - rad * 3)), min(n - 6, int(py + rad * 3 + 1))
        ix_lo, ix_hi = int(px - rad * 3), int(px + rad * 3 + 1)
        xs = np.arange(ix_lo, ix_hi)
        ys = np.arange(iy0, iy1)[:, None]
        d2 = (xs[None, :] - px) ** 2 + (ys - py) ** 2
        val = np.exp(-d2 / (2.0 * rad * rad)) * rng.uniform(0.65, 1.0)
        drops[iy0:iy1, xs % n] = np.maximum(drops[iy0:iy1, xs % n], val)

    alpha = np.clip(np.maximum.reduce([crest_band * (0.78 + 0.22 * w_hi), tendrils * 1.15, drops * 0.85]), 0.0, 1.0)
    # Strict zero feather at top & bottom (v=0 and v=1) while keeping left/right 100% H-seamless!
    alpha *= smoothstep(0.012, 0.045, v_up) * (1.0 - smoothstep(0.955, 0.988, v_up))
    alpha[:4, :] = 0.0
    alpha[-4:, :] = 0.0

    col_turq = np.array([72.0, 212.0, 228.0]) / 255.0
    col_ice = np.array([205.0, 246.0, 252.0]) / 255.0
    col_foam = np.array([250.0, 254.0, 255.0]) / 255.0
    foam_whiteness = np.clip(crest_band * 1.1 + 0.55 * lace + 0.35 * drops, 0.0, 1.0)
    rgb = mix(col_turq[None, None, :], col_ice[None, None, :], np.clip(0.35 + 0.65 * w_hi, 0.0, 1.0)[..., None])
    rgb = mix(rgb, col_foam[None, None, :], (foam_whiteness ** 0.85)[..., None])
    return to_rgba_u8(rgb, alpha)


def make_water_splash_arc_fb(cell=256, grid=4, seed=203):
    """3) 4x4 @ 256px OneShot: sweeping ocean-teal water sheet arc bursting upward & shattering into sleek streaks."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # 0 top .. 1 bottom

    vx, vy = curl_field(n, 4.2, seed + 1)
    nz = warp_periodic(periodic_fbm(n, [(4.5, 1.0), (11.0, 0.6), (24.0, 0.3)], seed + 2), vx * 12.0, vy * 12.0)
    w_f1, w_edge = periodic_worley(n, 32, seed + 3)
    w_holes = warp_periodic(1.0 - w_f1, vx * 10.0, vy * 10.0)

    # 64 high-velocity water droplets flung tangentially FROM the breaking wave crest!
    rng = np.random.default_rng(seed + 7)
    n_drops = 64
    d_ang = rng.uniform(math.radians(24.0), math.radians(156.0), size=n_drops)
    d_spd = rng.uniform(0.55, 1.05, size=n_drops)
    d_r0 = rng.uniform(0.18, 0.34, size=n_drops)  # spawn ON the expanding arch crest, not under it!
    d_rad = rng.uniform(1.3, 3.0, size=n_drops)
    d_t0 = rng.uniform(0.06, 0.34, size=n_drops)

    col_deep = np.array([10.0, 76.0, 128.0]) / 255.0
    col_teal = np.array([28.0, 184.0, 214.0]) / 255.0
    col_spec = np.array([245.0, 254.0, 255.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_spec, (n, n, 3)).copy()
        else:
            dx = u - 0.50
            dy = 0.86 - v
            rr = np.sqrt(dx * dx + dy * dy)
            ang = np.arctan2(dy, dx)

            # Tall dynamic crashing wave arch expanding from r=0.18 -> 0.64 across frames 0..10
            e_t = 1.0 - (1.0 - min(frac * 1.12, 1.0)) ** 1.85
            r_front = 0.18 + 0.44 * e_t
            arc_thick = 0.105 * (1.0 - 0.56 * frac)
            ang_env = smoothstep(0.18, 0.58, ang) * (1.0 - smoothstep(2.56, 2.96, ang))
            # Sweeping asymmetrical liquid fingers bursting off the outer lip
            fingers = 0.055 * np.sin(5.0 * ang - 0.5) + 0.045 * np.cos(8.0 * ang + 0.8) + 0.05 * (nz - 0.5)
            r_mod = r_front + fingers * (0.55 + 0.75 * frac)
            band = np.exp(-(((rr - r_mod) / max(arc_thick, 0.025)) ** 2)) * ang_env * smoothstep(-0.01, 0.07, dy)

            # Crisp lacy cellular web breakup (harder glossy water threshold, zero blurry halo!)
            break_th = max(0.0, (frac - 0.18) * 1.24)
            sheet_keep = smoothstep(break_th - 0.05, break_th + 0.06, 0.58 * w_holes + 0.42 * nz)
            sheet_fade = 1.0 - smoothstep(0.68, 0.96, frac)
            water_sheet = np.clip(smoothstep(0.18, 0.68, band * sheet_keep * 1.45) * sheet_fade, 0.0, 1.0)

            # Sleek 6-tap velocity-stretched teardrop water streaks flung outward from the arch crest!
            drop_map = np.zeros((n, n), dtype=np.float64)
            for i in range(n_drops):
                dt = frac - d_t0[i]
                if dt <= 0.0:
                    continue
                life = dt / max(1.0 - d_t0[i], 0.22)
                if life >= 1.0:
                    continue
                x0 = 0.50 + math.cos(d_ang[i]) * d_r0[i]
                y0 = 0.86 - math.sin(d_ang[i]) * d_r0[i]
                vx_d = math.cos(d_ang[i]) * d_spd[i] * 0.65
                vy_d = math.sin(d_ang[i]) * d_spd[i] * 0.78
                g_d = 0.95
                px = x0 + vx_d * dt
                py = y0 - (vy_d * dt - 0.5 * g_d * dt * dt)
                # Elongated velocity streak vector in pixels!
                ivx = vx_d * 0.095 * n
                ivy = -(vy_d - g_d * dt) * 0.095 * n
                fade_d = (1.0 - life ** 1.55) * smoothstep(0.0, 0.10, life)
                if not (0.05 < px < 0.95 and 0.05 < py < 0.93):
                    continue
                cx_p, cy_p = px * n, py * n
                rad = d_rad[i] * (0.85 + 0.35 * (1.0 - life))
                for tap, w_t in ((0.0, 1.0), (0.22, 0.82), (0.45, 0.62), (0.70, 0.44), (0.95, 0.28), (1.20, 0.14)):
                    tx = cx_p - ivx * tap
                    ty = cy_p - ivy * tap
                    tr = max(0.8, rad * (1.0 - 0.42 * tap))
                    ix0, ix1 = max(5, int(tx - tr * 2.2)), min(n - 5, int(tx + tr * 2.2 + 1))
                    iy0, iy1 = max(5, int(ty - tr * 2.2)), min(n - 5, int(ty + tr * 2.2 + 1))
                    if ix1 > ix0 and iy1 > iy0:
                        d2 = (xx[iy0:iy1, ix0:ix1] - tx) ** 2 + (yy[iy0:iy1, ix0:ix1] - ty) ** 2
                        drop_map[iy0:iy1, ix0:ix1] = np.maximum(
                            drop_map[iy0:iy1, ix0:ix1], np.exp(-d2 / (2.0 * tr * tr)) * w_t * fade_d
                        )

            alpha = np.clip(np.maximum(water_sheet * 0.95, drop_map * 0.98), 0.0, 1.0)
            bd = np.minimum(np.minimum(u, 1.0 - u), np.minimum(v, 1.0 - v))
            alpha *= smoothstep(0.025, 0.08, bd)
            alpha = enforce_cell_border_zero(alpha, pad=5)

            # Glossy translucent teal water body + crisp white specular & aerated foam edge
            gy, gx = np.gradient(gaussian_filter(water_sheet, 1.0))
            spec_rim = np.clip((-gx * 5.0 - gy * 6.0) + 0.50 * (1.0 - smoothstep(0.0, 0.22, w_edge)), 0.0, 1.0)
            edge_foam = smoothstep(0.04, 0.38, water_sheet) * (1.0 - smoothstep(0.45, 0.88, water_sheet))
            rgb = mix(col_deep[None, None, :], col_teal[None, None, :], np.clip(0.35 + 0.65 * nz, 0.0, 1.0)[..., None])
            white_mix = np.clip(0.55 * spec_rim + 0.68 * edge_foam + 0.88 * drop_map, 0.0, 1.0)
            rgb = mix(rgb, col_spec[None, None, :], white_mix[..., None])

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_water_wet_trail_decal(size=1024, seed=204):
    """4) Elongated sweeping splash/caustic ground trail decal with organic lacy shoreline edges (alpha=0 border)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n  # 0..1
    v = (yy + 0.5) / n  # 0..1 (front splash impact near v=0.28, trailing wake down to v=0.84)

    vx, vy = curl_field(n, 3.8, seed + 1)
    nz = warp_periodic(periodic_fbm(n, [(4.0, 1.0), (10.0, 0.6), (22.0, 0.3)], seed + 2), vx * 26.0, vy * 26.0)
    _, w_edge = periodic_worley(n, 52, seed + 3)
    caustic = np.exp(-((warp_periodic(w_edge, vx * 18.0, vy * 18.0) / 0.145) ** 1.8))

    # Elongated teardrop splash wake: wide curved splash head at v=0.30 tapering gracefully down to v=0.86
    t_len = np.clip((v - 0.14) / 0.74, 0.0, 1.0)
    sway = 0.045 * np.sin(t_len * math.pi * 1.6)
    half_w = 0.03 + 0.255 * (np.sin(t_len * math.pi) ** 0.62) * (1.0 - 0.42 * t_len)
    dx_n = np.abs(u - 0.5 - sway + 0.055 * (nz - 0.5)) / np.maximum(half_w, 0.02)
    end_env = smoothstep(0.02, 0.16, t_len) * (1.0 - smoothstep(0.84, 0.99, t_len))
    pool = (1.0 - smoothstep(0.45, 1.08, dx_n + 0.34 * (1.0 - nz))) * end_env

    # Soft safety fade well inside outer bounds
    bd = np.minimum(np.minimum(u, 1.0 - u), np.minimum(v, 1.0 - v))
    alpha = np.clip(pool * (0.58 + 0.42 * caustic) * smoothstep(0.04, 0.12, bd), 0.0, 0.88)
    alpha = gaussian_filter(alpha, 1.1)
    alpha = enforce_cell_border_zero(alpha, pad=16)

    # Subtle translucent ocean-teal puddle + crisp lacy white-aqua caustic webbing & foam rim
    col_wet = np.array([14.0, 74.0, 108.0]) / 255.0
    col_aqua = np.array([56.0, 188.0, 208.0]) / 255.0
    col_lace = np.array([228.0, 248.0, 255.0]) / 255.0
    rim = smoothstep(0.05, 0.28, pool) * (1.0 - smoothstep(0.32, 0.72, pool))
    rgb = mix(col_wet[None, None, :], col_aqua[None, None, :], np.clip(0.30 + 0.70 * nz, 0.0, 1.0)[..., None])
    rgb = mix(rgb, col_lace[None, None, :], np.clip((0.72 * caustic + 0.55 * rim * (0.5 + 0.5 * nz))[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


# =========================================================================== FAMILY 3: MESH VFX


def make_mesh_golden_vortex_flow(size=1024, seed=301):
    """5) H+V seamless burnished-gold & incandescent ivory directional energy streaks w/ dark negative-space gaps."""
    n = size
    vx, vy = curl_field(n, 3.0, seed + 1)
    # Horizontal flow along U (`aspect_x < aspect_y`) for UV-scrolling `vortex_lance_helix` & `spiral_torsion_ribbons`!
    s_lo = periodic_fbm(n, [(6.0, 1.0), (13.0, 0.58), (26.0, 0.25)], seed + 2, aspect_x=0.25, aspect_y=1.85)
    s_hi = periodic_fbm(n, [(11.0, 1.0), (24.0, 0.52)], seed + 3, aspect_x=0.28, aspect_y=1.75)
    gap_f = periodic_fbm(n, [(4.5, 1.0), (10.0, 0.50)], seed + 4, aspect_x=0.40, aspect_y=1.45)

    w_lo = warp_periodic(s_lo, vx * 26.0, vy * 12.0)
    w_hi = warp_periodic(s_hi, vx * 20.0, vy * 10.0)
    w_gap = warp_periodic(gap_f, vx * 18.0, vy * 10.0)

    fil = np.clip(1.0 - np.abs(2.0 * w_lo - 1.0), 0.0, 1.0) ** 2.45
    fil2 = np.clip(1.0 - np.abs(2.0 * w_hi - 1.0), 0.0, 1.0) ** 2.3
    comb = 0.66 * fil + 0.34 * fil2 * (0.45 + 0.55 * w_lo)
    gap_mask = smoothstep(0.28, 0.72, 0.62 * w_gap + 0.38 * w_lo)
    # Crisp negative-space channels so 3D helical vortex ribbons read sharp & supersonic!
    alpha = np.clip(smoothstep(0.18, 0.62, comb) * (0.20 + 0.80 * gap_mask), 0.0, 1.0)

    col_bronze = np.array([128.0, 68.0, 12.0]) / 255.0
    col_gold = np.array([234.0, 168.0, 36.0]) / 255.0
    col_ivory = np.array([255.0, 246.0, 214.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0
    hot = smoothstep(0.58, 0.92, fil) * (0.55 + 0.45 * fil2)
    rgb = mix(col_bronze[None, None, :], col_gold[None, None, :], np.clip((0.35 + 0.65 * comb)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_ivory[None, None, :], np.clip((hot * 0.92)[..., None], 0.0, 1.0))
    rgb = np.clip(rgb + col_white[None, None, :] * ((hot ** 2.2)[..., None] * 0.65), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


def make_mesh_slash_energy_arc(size=1024, seed=302):
    """6) Crisp beveled action-slash arc: blazing white-hot leading edge (top), luminous core, wispy trailing streaks."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n       # 0 tail .. 1 leading blade tip
    v_up = 1.0 - (yy + 0.5) / n  # 0 inner trailing tail (bottom) .. 1 razor leading edge (top)

    vx, vy = curl_field(n, 3.5, seed + 1)
    # Horizontal speed streaks along u
    streaks = warp_periodic(
        periodic_fbm(n, [(6.0, 1.0), (14.0, 0.60), (28.0, 0.30)], seed + 2, aspect_x=0.22, aspect_y=1.95),
        vx * 24.0,
        vy * 8.0,
    )
    fine_s = warp_periodic(
        periodic_fbm(n, [(12.0, 1.0), (26.0, 0.55)], seed + 3, aspect_x=0.25, aspect_y=2.10),
        vx * 18.0,
        vy * 6.0,
    )
    fil = np.clip(1.0 - np.abs(2.0 * streaks - 1.0), 0.0, 1.0) ** 1.85

    # Tapered arc envelope along u (tail u=0 -> peak belly u=0.65 -> sharp tip u=1)
    u_env = smoothstep(0.02, 0.16, u) * (1.0 - smoothstep(0.84, 0.985, u))
    # Leading blade edge hugs v_up ~ 0.88, curving gently inward at ends
    edge_v = 0.92 - 0.10 * ((2.0 * u - 1.0) ** 2)
    # Blazing razor leading edge band
    lead_blade = smoothstep(edge_v - 0.15, edge_v - 0.03, v_up) * (1.0 - smoothstep(edge_v - 0.01, edge_v + 0.045, v_up))
    # Vibrant luminous mid-blade core
    core_band = smoothstep(edge_v - 0.42, edge_v - 0.14, v_up) * (1.0 - smoothstep(edge_v - 0.01, edge_v + 0.045, v_up))
    # Feathery wispy speed streaks trailing behind (v_up = 0.06 .. edge_v - 0.12)
    trail_env = smoothstep(0.04 + 0.16 * (1.0 - streaks), edge_v - 0.18, v_up) * (1.0 - smoothstep(edge_v - 0.04, edge_v + 0.04, v_up))
    trail_streaks = trail_env * (0.45 + 0.55 * fil) * (0.40 + 0.60 * fine_s)

    alpha = np.clip(np.maximum.reduce([lead_blade * 1.0, core_band * (0.72 + 0.28 * streaks), trail_streaks * 0.88]) * u_env, 0.0, 1.0)
    alpha *= smoothstep(0.015, 0.055, v_up) * (1.0 - smoothstep(0.955, 0.99, v_up))
    alpha = enforce_cell_border_zero(alpha, pad=6)

    # Neutral hot white-gold / amber-gold gradient (tints cleanly with any ColorSequence too!)
    col_tail = np.array([218.0, 108.0, 24.0]) / 255.0
    col_core = np.array([255.0, 214.0, 112.0]) / 255.0
    col_white = np.array([255.0, 255.0, 255.0]) / 255.0
    rgb = mix(col_tail[None, None, :], col_core[None, None, :], np.clip((0.35 * trail_streaks + 0.78 * core_band)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_white[None, None, :], np.clip((lead_blade * 1.15 + 0.35 * core_band * fil)[..., None], 0.0, 1.0))
    return to_rgba_u8(rgb, alpha)


# =========================================================================== FAMILY 4: 2D ANIME / SAKUGA VFX


def _cel_outline_and_shade(mask_bool, lit_mask, body_col, shadow_col, ink_col, px_thick=3, shadow_extra=2):
    """Crisp hand-inked 2D cel renderer: hard 2-tone fill + variable-weight calligraphic black ink border."""
    # Variable ink weight: slightly thicker along bottom-right shadow edge (authentic sakuga ink!)
    if not mask_bool.any():
        h, w = mask_bool.shape
        return np.zeros((h, w, 3), dtype=np.float64), np.zeros((h, w), dtype=np.float64)
    dist_out = distance_transform_edt(~mask_bool)
    dist_in = distance_transform_edt(mask_bool)
    # Anti-aliased outer ink silhouette (1.1px crisp AA, ZERO muddy blur!)
    ink_w = float(px_thick) + float(shadow_extra) * (1.0 - lit_mask)
    outer_a = np.clip(1.0 - (dist_out - ink_w) / 1.15, 0.0, 1.0)
    # Crisp fill inside ink border
    fill_a = np.clip(1.0 - (dist_out - 0.35) / 1.0, 0.0, 1.0)
    # Hard 2-tone cel split
    shade = smoothstep(0.45, 0.53, lit_mask)
    fill_rgb = mix(shadow_col[None, None, :], body_col[None, None, :], shade[..., None])
    # Inside outline transitions cleanly from fill to stark black ink
    ink_edge = np.clip((dist_in <= 1.2) | (~mask_bool), 0.0, 1.0)
    rgb = mix(fill_rgb, ink_col[None, None, :], np.clip(1.0 - fill_a * (1.0 - 0.35 * (dist_in < 1.2)), 0.0, 1.0)[..., None])
    return rgb, outer_a


def make_sakuga_draw_slash_fb(cell=256, grid=4, seed=401):
    """7) 4x4 @ 256px OneShot: Iconic hand-inked 2D iaijutsu draw-slash crescent + crimson cut + angular ink shards."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    rr = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    nz = periodic_fbm(n, [(6.0, 1.0), (14.0, 0.5)], seed + 1)
    _, w_edge = periodic_worley(n, 28, seed + 2)

    # Pre-seed 8 dynamic angular anime ink/blade shards flying tangentially off the slash arc in frames 5..14!
    rng = np.random.default_rng(seed + 19)
    n_shards = 8
    sh_a = np.linspace(-1.7, 0.85, n_shards) + rng.uniform(-0.15, 0.15, size=n_shards)
    sh_r0 = rng.uniform(0.26, 0.36, size=n_shards)
    sh_l = rng.uniform(0.045, 0.095, size=n_shards)
    sh_w = rng.uniform(0.012, 0.024, size=n_shards)
    sh_t0 = rng.uniform(0.28, 0.52, size=n_shards)

    col_white = np.array([255.0, 254.0, 250.0]) / 255.0
    col_crimson = np.array([232.0, 32.0, 56.0]) / 255.0
    col_ink = np.array([12.0, 10.0, 18.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_ink, (n, n, 3)).copy()
        else:
            a_start = -2.65 + max(0.0, (frac - 0.18) / 0.72) * 3.35
            a_end = -1.95 + min(1.0, (frac + 0.08) / 0.26) * 2.95
            span = max(a_end - a_start, 0.06)
            s_arc = (ang - a_start) / span
            in_arc = (s_arc >= 0.0) & (s_arc <= 1.0) & (frac < 0.84)
            s_c = np.clip(s_arc, 0.0, 1.0)

            w_arc = (0.145 * (1.0 - 0.42 * frac)) * (np.sin(s_c * math.pi) ** 0.65) * (0.45 + 0.85 * (s_c ** 0.55))
            r_center = 0.295 + 0.050 * frac + 0.022 * np.sin(s_c * math.pi)
            bristle = 0.024 * np.sin(ang * 17.0 + 1.2) * (1.0 - s_c) * smoothstep(0.18, 0.55, frac)
            r_outer = r_center + w_arc * 0.56
            r_inner = r_center - w_arc * 0.68 + bristle

            if frac > 0.32:
                t_sh = (frac - 0.32) / 0.56
                shard_cut = (0.50 * s_c + 0.34 * nz + 0.16 * w_edge) < (t_sh * 0.96)
            else:
                shard_cut = np.zeros_like(in_arc)

            blade_mask = in_arc & (rr <= r_outer) & (rr >= r_inner) & (~shard_cut) & (rr < 0.435)
            crimson_mask = blade_mask & (rr < (r_inner + (r_outer - r_inner) * 0.40))

            # Sleek parallel curved anime speed-whip lines along the outer slash edge (frames 1..7, NO gear teeth!)
            whip_mask = np.zeros((n, n), dtype=bool)
            if 1 <= k <= 7:
                s_w = (ang - (a_start + 0.28 * span)) / max(0.65 * span, 0.05)
                in_w = (s_w >= 0.0) & (s_w <= 1.0)
                w_th = 0.008 * np.sin(np.clip(s_w, 0.0, 1.0) * math.pi)
                whip_mask = in_w & (np.abs(rr - (r_outer + 0.024)) <= w_th) & (rr < 0.435)

            # Dynamic angular cel ink/blade shards flying tangentially off the dissolving crescent (frames 5..14!)
            shard_mask = np.zeros((n, n), dtype=bool)
            shard_red = np.zeros((n, n), dtype=bool)
            for i in range(n_shards):
                if frac < sh_t0[i]:
                    continue
                life = (frac - sh_t0[i]) / max(0.96 - sh_t0[i], 0.15)
                if life >= 1.0:
                    continue
                a_s = sh_a[i] + life * 0.38
                r_s = sh_r0[i] + life * 0.10
                cx, cy = math.cos(a_s) * r_s, math.sin(a_s) * r_s
                # Tangent orientation along the slash arc
                ta = a_s + math.pi * 0.5
                ct, st = math.cos(ta), math.sin(ta)
                dx, dy = u - cx, v - cy
                al = dx * ct + dy * st
                pe = -dx * st + dy * ct
                cl = sh_l[i] * (1.0 - 0.62 * life)
                cw = sh_w[i] * (1.0 - 0.68 * life)
                # Razor diamond cel shard
                sh_m = ((np.abs(al) / max(cl, 0.008) + np.abs(pe) / max(cw, 0.004)) <= 1.0) & (rr < 0.44)
                shard_mask |= sh_m
                if i % 3 == 0:
                    shard_red |= sh_m

            combined = blade_mask | shard_mask
            if combined.any() or whip_mask.any():
                if combined.any():
                    dist_out = distance_transform_edt(~combined)
                    ink_th = 2.6 + 1.5 * (rr < r_center).astype(np.float64)
                    alpha = np.clip(1.0 - (dist_out - ink_th) / 1.0, 0.0, 1.0)
                    fill_a = np.clip(1.0 - (dist_out - 0.3) / 0.9, 0.0, 1.0)
                    is_red = crimson_mask | shard_red
                    fill_rgb = np.where(is_red[..., None], col_crimson[None, None, :], col_white[None, None, :])
                    rgb = mix(col_ink[None, None, :], fill_rgb, fill_a[..., None])
                else:
                    alpha = np.zeros((n, n), dtype=np.float64)
                    rgb = np.broadcast_to(col_ink, (n, n, 3)).copy()
                if whip_mask.any():
                    wd = distance_transform_edt(~whip_mask)
                    wa = np.clip(1.0 - (wd - 1.2) / 0.9, 0.0, 1.0)
                    alpha = np.maximum(alpha, wa)
                    rgb = mix(rgb, col_ink[None, None, :], (wa * (1.0 - (alpha - wa).clip(0, 1)))[..., None])
            else:
                alpha = np.zeros((n, n), dtype=np.float64)
                rgb = np.broadcast_to(col_ink, (n, n, 3)).copy()

            alpha = enforce_cell_border_zero(alpha, pad=5)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_sakuga_ink_burst_fb(cell=256, grid=4, seed=402):
    """8) 4x4 @ 256px OneShot: Crisp 2D hand-drawn scalloped anime impact smoke clouds (hard 2-tone cel + bold black ink)."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5

    # 12 dramatically staggered billowing scalloped anime cloud puffs (varied sizes & offsets -> authentic cauliflower silhouette, ZERO round egg!)
    rng = np.random.default_rng(seed + 5)
    n_lobes = 12
    l_ang = np.linspace(0.0, 2.0 * math.pi, n_lobes, endpoint=False) + rng.uniform(-0.24, 0.24, size=n_lobes)
    l_r0 = rng.uniform(0.065, 0.145, size=n_lobes)   # staggered initial offsets -> immediate scalloped burst!
    l_spd = rng.uniform(0.18, 0.30, size=n_lobes)
    l_rad = np.array([0.095, 0.062, 0.112, 0.058, 0.105, 0.066, 0.118, 0.055, 0.098, 0.064, 0.108, 0.060])
    l_die = rng.uniform(0.76, 0.96, size=n_lobes)

    col_ivory = np.array([250.0, 246.0, 238.0]) / 255.0
    col_slate = np.array([92.0, 102.0, 130.0]) / 255.0
    col_ink = np.array([12.0, 12.0, 20.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_ink, (n, n, 3)).copy()
        else:
            exp_t = 1.0 - (1.0 - frac) ** 2.0
            meta = np.zeros((n, n), dtype=np.float64)
            lit_num = np.zeros((n, n), dtype=np.float64)
            for i in range(n_lobes):
                if frac >= l_die[i]:
                    continue
                life = frac / l_die[i]
                r_cur = l_rad[i] * (0.52 + 0.78 * smoothstep(0.0, 0.22, life)) * (1.0 - smoothstep(0.54, 1.0, life))
                if r_cur < 0.012:
                    continue
                dist_c = l_r0[i] + l_spd[i] * exp_t
                cx = math.cos(l_ang[i]) * dist_c
                cy = math.sin(l_ang[i]) * dist_c * 0.86 - 0.03 * exp_t
                dx = u - cx
                dy = v - cy
                # Crisp hard-edged metaball kernel (higher sharpness preserves distinct scalloped lobes!)
                d2 = dx * dx + dy * dy
                w = np.exp(-d2 / (2.0 * (r_cur * 0.56) ** 2))
                meta += w
                lit_lobe = np.clip(0.56 + (-0.65 * dx - 0.76 * dy) / max(r_cur, 0.02) * 0.72, 0.0, 1.0)
                lit_num += w * lit_lobe

            # Small central billow core on frames 0..3 only, opening rapidly into dynamic anime smoke ring!
            if frac < 0.26:
                c_r = 0.09 * (1.0 - frac / 0.26)
                cw = np.exp(-((u * u + v * v) / max(2.0 * (c_r * 0.65) ** 2, 1e-4)))
                meta += cw
                lit_num += cw * np.clip(0.58 + (-0.65 * u - 0.76 * v) * 4.5, 0.0, 1.0)

            cloud_mask = (meta > 0.58) & ((u * u + v * v) < (0.44 ** 2))
            lit_field = np.where(meta > 1e-4, lit_num / np.maximum(meta, 1e-4), 0.5)
            rgb, alpha = _cel_outline_and_shade(
                cloud_mask, lit_field, col_ivory, col_slate, col_ink, px_thick=2.5, shadow_extra=2.1
            )
            if cloud_mask.any():
                gy, gx = np.gradient(meta)
                crease = cloud_mask & (meta > 0.64) & (meta < 0.84) & (lit_field < 0.44) & (np.sqrt(gx * gx + gy * gy) > 0.05)
                if crease.any():
                    rgb = mix(rgb, col_ink[None, None, :], crease.astype(np.float64)[..., None] * 0.88)
            alpha = enforce_cell_border_zero(alpha, pad=5)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_sakuga_speed_slash_cut(size=1024, seed=403):
    """9) Razor-sharp diagonal calligraphic anime slash cut streak (white core + vermilion accent + black ink)."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = -(yy + 0.5) / n + 0.5  # +y up

    ang = math.radians(34.0)
    ca, sa = math.cos(ang), math.sin(ang)
    s = u * ca + v * sa    # along slash (-0.5..+0.5)
    p = -u * sa + v * ca   # perpendicular

    # Subtle razor whip curve
    spine = 0.032 * np.sin(s * math.pi * 2.1)
    # Ultra-sleek tapered calligraphy needle profile: razor-thin ends, snappy flared mid-cut
    s_n = np.clip((s + 0.44) / 0.88, 0.0, 1.0)
    half_w = 0.048 * (np.sin(s_n * math.pi) ** 0.75) * (0.45 + 0.65 * s_n)
    # Sharp jagged brush bristle notches along outer tail
    nz = periodic_fbm(n, [(12.0, 1.0), (28.0, 0.5)], seed + 1, aspect_x=0.45, aspect_y=1.6)
    bristle_w = half_w * (1.0 + 0.28 * (nz - 0.5) * (1.0 - s_n))
    in_len = (s_n > 0.01) & (s_n < 0.99)
    dp = np.abs(p - spine)

    # Main stark white blade cut + flanking calligraphic brush bristle streaks
    main_mask = in_len & (dp <= bristle_w)
    flank1 = in_len & (s_n > 0.14) & (s_n < 0.86) & (np.abs(p - spine - bristle_w * 1.65) <= 0.008 * np.sin(s_n * math.pi))
    flank2 = in_len & (s_n > 0.22) & (s_n < 0.78) & (np.abs(p - spine + bristle_w * 1.55) <= 0.007 * np.sin(s_n * math.pi))
    all_mask = main_mask | flank1 | flank2

    dist_out = distance_transform_edt(~all_mask)
    ink_w = 6.5 + 3.5 * (p < spine).astype(np.float64)
    alpha = np.clip(1.0 - (dist_out - ink_w) / 1.5, 0.0, 1.0)
    fill_a = np.clip(1.0 - (dist_out - 0.5) / 1.2, 0.0, 1.0)

    col_white = np.array([255.0, 255.0, 255.0]) / 255.0
    col_crimson = np.array([236.0, 34.0, 58.0]) / 255.0
    col_ink = np.array([10.0, 8.0, 16.0]) / 255.0

    # Stark white center + sharp vermilion edge cut on lower bevel
    is_crimson = main_mask & (p < spine - bristle_w * 0.25)
    fill_rgb = np.where(is_crimson[..., None], col_crimson[None, None, :], col_white[None, None, :])
    rgb = mix(col_ink[None, None, :], fill_rgb, fill_a[..., None])
    alpha = enforce_cell_border_zero(alpha, pad=12)
    return to_rgba_u8(rgb, alpha)


def make_sakuga_cel_sparks_fb(cell=256, grid=4, seed=404):
    """10) 4x4 @ 256px OneShot: Snappy hand-drawn 2D angular 4-point anime star glints & curved cel sparks."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5

    rng = np.random.default_rng(seed + 11)
    # 10 snappy outward-bursting cel spark streaks + 4 angular 4-point anime star glints!
    n_sparks = 10
    s_ang = np.linspace(0.0, 2.0 * math.pi, n_sparks, endpoint=False) + rng.uniform(-0.22, 0.22, size=n_sparks)
    s_spd = rng.uniform(0.32, 0.44, size=n_sparks)
    s_len = rng.uniform(0.065, 0.135, size=n_sparks)
    s_t0 = rng.uniform(0.0, 0.18, size=n_sparks)
    s_die = rng.uniform(0.68, 0.94, size=n_sparks)

    n_stars = 5
    st_x = rng.uniform(-0.26, 0.26, size=n_stars)
    st_y = rng.uniform(-0.26, 0.26, size=n_stars)
    st_r = rng.uniform(0.055, 0.115, size=n_stars)
    st_t0 = np.array([0.0, 0.08, 0.18, 0.30, 0.45])
    st_rot = rng.uniform(-0.35, 0.35, size=n_stars)

    col_white = np.array([255.0, 255.0, 252.0]) / 255.0
    col_gold = np.array([255.0, 212.0, 72.0]) / 255.0
    col_ink = np.array([14.0, 10.0, 20.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_ink, (n, n, 3)).copy()
        else:
            core_mask = np.zeros((n, n), dtype=bool)
            gold_mask = np.zeros((n, n), dtype=bool)

            # 1) Snappy radial diamond/dart cel motion streaks
            for i in range(n_sparks):
                if frac < s_t0[i] or frac >= s_die[i]:
                    continue
                life = (frac - s_t0[i]) / max(s_die[i] - s_t0[i], 0.1)
                ca, sa = math.cos(s_ang[i]), math.sin(s_ang[i])
                rc = 0.04 + s_spd[i] * (1.0 - (1.0 - life) ** 1.9)
                cx, cy = ca * rc, sa * rc
                dx, dy = u - cx, v - cy
                along = dx * ca + dy * sa
                perp = -dx * sa + dy * ca
                cur_l = s_len[i] * (0.45 + 0.95 * math.sin(life * math.pi)) * (1.0 - 0.35 * life)
                cur_w = 0.015 * (1.0 - 0.65 * life)
                # Sharp diamond/dart polygon: |along|/cur_l + |perp|/cur_w <= 1
                dart = (np.abs(along) / max(cur_l, 0.01) + np.abs(perp) / max(cur_w, 0.004)) <= 1.0
                core_mask |= dart
                if i % 2 == 1:
                    gold_mask |= dart

            # 2) Iconic crisp 4-point concave anime star glints (|x|^0.55 + |y|^0.55 <= R^0.55)
            for i in range(n_stars):
                life = (frac - st_t0[i]) / 0.42
                if life < 0.0 or life > 1.0:
                    continue
                pulse = math.sin(life * math.pi) ** 0.75
                rad = st_r[i] * pulse
                if rad < 0.014:
                    continue
                cr, sr = math.cos(st_rot[i]), math.sin(st_rot[i])
                dx = (u - st_x[i]) * cr + (v - st_y[i]) * sr
                dy = -(u - st_x[i]) * sr + (v - st_y[i]) * cr
                star = ((np.abs(dx) / rad) ** 0.52 + (np.abs(dy) / rad) ** 0.52) <= 1.0
                inner_star = ((np.abs(dx) / (rad * 0.55)) ** 0.52 + (np.abs(dy) / (rad * 0.55)) ** 0.52) <= 1.0
                core_mask |= star
                gold_mask |= star & (~inner_star)

            if core_mask.any():
                dist_out = distance_transform_edt(~core_mask)
                alpha = np.clip(1.0 - (dist_out - 2.0) / 0.95, 0.0, 1.0)
                fill_a = np.clip(1.0 - (dist_out - 0.25) / 0.85, 0.0, 1.0)
                fill_rgb = np.where(gold_mask[..., None], col_gold[None, None, :], col_white[None, None, :])
                rgb = mix(col_ink[None, None, :], fill_rgb, fill_a[..., None])
            else:
                alpha = np.zeros((n, n), dtype=np.float64)
                rgb = np.broadcast_to(col_ink, (n, n, 3)).copy()

            alpha = enforce_cell_border_zero(alpha, pad=5)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


# =========================================================================== FAMILY 6: REALISTIC DAYLIGHT PBR


def make_pbr_matte_dust_plume_fb(cell=256, grid=4, seed=601):
    """11) 4x4 @ 256px OneShot: Realistic billowing multi-lobe matte tan/concrete dust plume w/ Daylight self-shadowing."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # 0 top .. 1 bottom

    vx, vy = curl_field(n, 3.8, seed + 1)
    fbm_lo = periodic_fbm(n, [(3.5, 1.0), (8.0, 0.65), (18.0, 0.35), (36.0, 0.16)], seed + 2)
    fbm_hi = periodic_fbm(n, [(9.0, 1.0), (20.0, 0.55), (42.0, 0.25)], seed + 3)

    # 13 widely spread cauliflower impact-dust billows rolling outward & rising high across the cell!
    p_x0 = np.array([0.50, 0.36, 0.64, 0.28, 0.72, 0.44, 0.58, 0.32, 0.68, 0.48, 0.55, 0.24, 0.76])
    p_y0 = np.array([0.74, 0.78, 0.78, 0.82, 0.82, 0.66, 0.65, 0.72, 0.72, 0.58, 0.60, 0.80, 0.80])
    p_vx = np.array([0.00, -0.14, 0.14, -0.22, 0.22, -0.08, 0.09, -0.18, 0.18, -0.04, 0.06, -0.20, 0.20])
    p_vy = np.array([-0.24, -0.18, -0.16, -0.08, -0.10, -0.32, -0.30, -0.22, -0.20, -0.38, -0.34, -0.06, -0.05])
    p_r0 = np.array([0.115, 0.105, 0.110, 0.092, 0.095, 0.108, 0.102, 0.096, 0.094, 0.090, 0.088, 0.080, 0.082])

    # 100% MATTE realistic Daylight earth/concrete palette (high-contrast sunlit top -> shadowed deep umber underside)
    col_sun = np.array([226.0, 206.0, 174.0]) / 255.0
    col_mid = np.array([154.0, 136.0, 114.0]) / 255.0
    col_shad = np.array([60.0, 52.0, 44.0]) / 255.0

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(col_mid, (n, n, 3)).copy()
        else:
            exp_t = 1.0 - (1.0 - frac) ** 1.75
            f_lo = warp_periodic(fbm_lo, vx * (12.0 + 18.0 * exp_t), vy * (12.0 + 18.0 * exp_t) + 24.0 * exp_t)
            f_hi = warp_periodic(fbm_hi, vx * (9.0 + 14.0 * exp_t), vy * (9.0 + 14.0 * exp_t) + 30.0 * exp_t)

            dens = np.zeros((n, n), dtype=np.float64)
            for i in range(len(p_x0)):
                cx = p_x0[i] + p_vx[i] * exp_t
                cy = p_y0[i] + p_vy[i] * exp_t
                rad = p_r0[i] * (0.58 + 0.92 * exp_t)
                d2 = ((u - cx) ** 2 + (v - cy) ** 2) / max(rad * rad, 1e-4)
                dens = np.maximum(dens, np.exp(-d2 * 1.55)) + 0.25 * np.exp(-d2 * 1.35)

            # High-detail turbulent cauliflower sculpting + progressive wispy dispersion in frames 9..14
            erosion = 0.24 + 0.72 * (frac ** 1.35)
            billow = dens * (0.48 + 0.85 * f_lo + 0.28 * f_hi) - erosion
            cloud = np.clip(billow * (1.45 - 0.55 * frac), 0.0, 2.0)
            bd = np.minimum(np.minimum(u, 1.0 - u), np.minimum(v, 1.0 - v))
            cloud *= smoothstep(0.03, 0.11, bd)

            # Real directional top-down Daylight self-shadowing + sculpted cauliflower lobe normal lighting
            col_depth = np.cumsum(cloud, axis=0) * (3.6 / n)
            left_depth = np.cumsum(cloud, axis=1) * (1.2 / n)
            trans = np.exp(-(col_depth * 2.3 + left_depth * 0.65))
            gy, gx = np.gradient(gaussian_filter(cloud, 1.2))
            bump = np.clip(-0.45 * gx - 0.90 * gy, -0.45, 0.45) * 6.0
            light = np.clip(0.14 + 0.82 * trans + 0.22 * bump, 0.0, 1.0)

            alpha = np.clip(1.0 - np.exp(-cloud * 2.55), 0.0, 0.94)
            alpha *= 1.0 - smoothstep(0.76, 0.98, frac)
            alpha = enforce_cell_border_zero(alpha, pad=5)

            rgb = np.where(
                light[..., None] < 0.5,
                mix(col_shad[None, None, :], col_mid[None, None, :], np.clip(light * 2.0, 0.0, 1.0)[..., None]),
                mix(col_mid[None, None, :], col_sun[None, None, :], np.clip((light - 0.5) * 2.0, 0.0, 1.0)[..., None]),
            )

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_pbr_ground_crater_decal(size=1024, seed=602):
    """12) Realistic dark cracked concrete impact crater w/ sharp radiating fracture lines & powdered rubble halo."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    r = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    nz_lo = periodic_fbm(n, [(4.0, 1.0), (10.0, 0.6), (24.0, 0.35)], seed + 1)
    nz_hi = periodic_fbm(n, [(16.0, 1.0), (38.0, 0.6), (76.0, 0.3)], seed + 2)
    _, w_edge = periodic_worley(n, 48, seed + 3)

    # 1) Recessed dark concrete crater bowl (irregular fractured edge at r ~ 0.19)
    crater_r = r + 0.032 * (nz_lo - 0.5) + 0.015 * np.cos(5.0 * ang + 0.6)
    bowl = 1.0 - smoothstep(0.11, 0.21, crater_r)
    lip = smoothstep(0.14, 0.19, crater_r) * (1.0 - smoothstep(0.20, 0.28, crater_r))
    rubble_halo = (1.0 - smoothstep(0.18, 0.44, r + 0.04 * (nz_lo - 0.5))) * (0.42 + 0.58 * nz_hi)

    # 2) 11 sharp jagged radiating concrete fracture lines meeting cleanly inside the shattered impact core (NO hub button!)
    rng = np.random.default_rng(seed + 13)
    crack_img = Image.new("L", (n, n), 0)
    pen = ImageDraw.Draw(crack_img)
    base_angs = np.linspace(0.0, 2.0 * math.pi, 11, endpoint=False) + rng.uniform(-0.18, 0.18, size=11)
    for a0 in base_angs:
        max_len = rng.uniform(0.32, 0.435)
        steps = 16
        # Start right inside the impact epicenter with slight organic jitter (zero blank center circle!)
        ox = (0.5 + rng.uniform(-0.008, 0.008)) * n
        oy = (0.5 + rng.uniform(-0.008, 0.008)) * n
        pts = [(ox, oy)]
        ca = a0
        for s_i in range(1, steps + 1):
            frac = s_i / float(steps)
            rad = frac * max_len
            ca += rng.uniform(-0.11, 0.11) * (0.4 + 0.6 * frac)
            px = (0.5 + math.cos(ca) * rad) * n
            py = (0.5 + math.sin(ca) * rad) * n
            pts.append((px, py))
            if s_i in (6, 10) and rng.random() < 0.72:
                ba = ca + rng.choice([-1.0, 1.0]) * rng.uniform(0.35, 0.75)
                b_pts = [(px, py)]
                for bs in range(1, 7):
                    bf = bs / 6.0
                    br = rad + bf * rng.uniform(0.05, 0.11)
                    if br > 0.435:
                        break
                    ba += rng.uniform(-0.12, 0.12)
                    b_pts.append(((0.5 + math.cos(ba) * br) * n, (0.5 + math.sin(ba) * br) * n))
                for j in range(len(b_pts) - 1):
                    w_px = max(2, int(round(5.0 * (1.0 - j / max(len(b_pts), 1)))))
                    pen.line([b_pts[j], b_pts[j + 1]], fill=240, width=w_px)
        for j in range(len(pts) - 1):
            w_px = max(2, int(round(10.5 * (1.0 - j / float(steps)) ** 0.90)))
            pen.line([pts[j], pts[j + 1]], fill=255, width=w_px)

    inner_web = (1.0 - smoothstep(0.0, 0.068, w_edge)) * (1.0 - smoothstep(0.16, 0.28, crater_r))
    # Deep shattered rubble epicenter depression (organic dark fractured pit, not a grey button!)
    epicenter = (1.0 - smoothstep(0.02, 0.095, crater_r)) * (0.55 + 0.45 * nz_hi)
    cracks = np.maximum.reduce([np.asarray(crack_img, dtype=np.float64) / 255.0, inner_web * 0.92, epicenter * 0.85])
    crack_bevel = np.clip(np.roll(np.roll(cracks, 3, axis=0), 3, axis=1) - cracks, 0.0, 1.0)

    col_crevice = np.array([18.0, 16.0, 15.0]) / 255.0
    col_charcoal = np.array([44.0, 40.0, 36.0]) / 255.0
    col_concrete = np.array([128.0, 121.0, 112.0]) / 255.0
    col_dust_lit = np.array([174.0, 164.0, 148.0]) / 255.0

    rim_sun = np.clip(0.5 + 0.5 * (u * 0.7 + v * 0.7) / np.maximum(r, 0.05), 0.0, 1.0)
    rgb = mix(col_charcoal[None, None, :], col_concrete[None, None, :], np.clip((0.35 + 0.45 * nz_hi + 0.35 * lip * rim_sun)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_charcoal[None, None, :], np.clip((bowl * 0.75)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_dust_lit[None, None, :], np.clip((crack_bevel * 0.65 + lip * rim_sun * 0.35)[..., None], 0.0, 1.0))
    rgb = mix(rgb, col_crevice[None, None, :], np.clip((cracks * 0.96)[..., None], 0.0, 1.0))

    safe_r = 1.0 - smoothstep(0.38, 0.46, r)
    alpha = np.clip(np.maximum.reduce([bowl * 0.96, cracks * 0.95, lip * 0.72, rubble_halo * 0.52]) * safe_r, 0.0, 1.0)
    alpha[r >= 0.47] = 0.0
    alpha = enforce_cell_border_zero(alpha, pad=16)
    return to_rgba_u8(rgb, alpha)


def make_pbr_gravel_debris_spray(size=1024, seed=603):
    """13) Sharp angular faceted concrete/gravel splinters + fine airborne dust flecks (100% matte Daylight)."""
    n = size
    rng = np.random.default_rng(seed + 17)
    img_rgb = Image.new("RGB", (n, n), (120, 114, 105))
    img_a = Image.new("L", (n, n), 0)
    draw_rgb = ImageDraw.Draw(img_rgb)
    draw_a = ImageDraw.Draw(img_a)

    # 1) Subtle airborne powdered concrete dust cloud backdrop behind the flying splinters
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    r = np.sqrt(u * u + v * v)
    nz = periodic_fbm(n, [(6.0, 1.0), (16.0, 0.6), (34.0, 0.3)], seed + 1)
    dust_a = np.clip((1.0 - smoothstep(0.10, 0.40, r)) * (0.35 + 0.65 * nz) * 0.28, 0.0, 1.0)

    # 2) 52 sharp angular faceted concrete/gravel shards & splinters (irregular convex polygons w/ 2-facet Daylight shading!)
    for i in range(52):
        # Concentrate larger chunks near middle, smaller splinters flung outward
        rad_pos = (rng.uniform(0.0, 1.0) ** 0.72) * 0.37
        ang_pos = rng.uniform(0.0, 2.0 * math.pi)
        cx = (0.5 + math.cos(ang_pos) * rad_pos) * n
        cy = (0.5 + math.sin(ang_pos) * rad_pos) * n
        size_px = rng.uniform(10.0, 42.0) * (1.15 - 0.65 * (rad_pos / 0.37))
        n_verts = int(rng.integers(4, 7))
        v_angs = np.sort(rng.uniform(0.0, 2.0 * math.pi, size=n_verts))
        elong = rng.uniform(1.1, 2.2)
        rot = rng.uniform(0.0, 2.0 * math.pi)
        cr, sr = math.cos(rot), math.sin(rot)
        pts = []
        for va in v_angs:
            vr = size_px * rng.uniform(0.55, 1.05)
            lx = math.cos(va) * vr * elong
            ly = math.sin(va) * vr
            px = cx + lx * cr - ly * sr
            py = cy + lx * sr + ly * cr
            pts.append((px, py))
        # Matte concrete / basalt / sandstone rock base tone
        base_v = rng.uniform(0.32, 0.62)
        warm = rng.uniform(-0.04, 0.05)
        c_lit = tuple(int(np.clip((base_v + 0.14 + d) * 255, 25, 225)) for d in (warm + 0.02, warm, -0.02))
        c_shad = tuple(int(np.clip((base_v - 0.16 + d) * 255, 20, 180)) for d in (warm + 0.01, warm, -0.01))
        # Draw shadow base polygon + upper-left lit facet split through centroid -> crisp 3D chiseled rock look!
        draw_rgb.polygon(pts, fill=c_shad)
        draw_a.polygon(pts, fill=255)
        # Lit facet: pick top-left half of vertices + centroid
        lit_pts = [(cx, cy)] + [p for p in pts if (p[0] - cx) * 0.65 + (p[1] - cy) * 0.75 <= size_px * 0.25]
        if len(lit_pts) >= 3:
            draw_rgb.polygon(lit_pts, fill=c_lit)

    # 3) 140 tiny sharp airborne grit/sand flecks
    for _ in range(140):
        rad_pos = rng.uniform(0.04, 0.42)
        ang_pos = rng.uniform(0.0, 2.0 * math.pi)
        cx = (0.5 + math.cos(ang_pos) * rad_pos) * n
        cy = (0.5 + math.sin(ang_pos) * rad_pos) * n
        sr = rng.uniform(1.8, 5.2)
        g_col = int(rng.uniform(70, 165))
        draw_rgb.polygon([(cx - sr, cy), (cx, cy - sr * 1.2), (cx + sr, cy + sr * 0.4), (cx - sr * 0.3, cy + sr)], fill=(g_col, g_col - 5, g_col - 12))
        draw_a.polygon([(cx - sr, cy), (cx, cy - sr * 1.2), (cx + sr, cy + sr * 0.4), (cx - sr * 0.3, cy + sr)], fill=235)

    shard_rgb = np.asarray(img_rgb, dtype=np.float64) / 255.0
    shard_a = np.asarray(img_a, dtype=np.float64) / 255.0
    # Anti-alias shard edges softly (0.6px) without losing razor-sharp concrete facets
    shard_a = gaussian_filter(shard_a, 0.55)

    col_dust = np.array([178.0, 164.0, 144.0]) / 255.0
    out_a = np.clip(np.maximum(shard_a, dust_a * (1.0 - smoothstep(0.36, 0.45, r))), 0.0, 1.0)
    out_rgb = mix(col_dust[None, None, :], shard_rgb, np.clip(shard_a * 1.35, 0.0, 1.0)[..., None])
    out_a = enforce_cell_border_zero(out_a, pad=14)
    return to_rgba_u8(out_rgb, out_a)


BUILDERS = {
    "water_caustic_flow": make_water_caustic_flow,
    "water_crest_foam_streak": make_water_crest_foam_streak,
    "water_splash_arc_fb": make_water_splash_arc_fb,
    "water_wet_trail_decal": make_water_wet_trail_decal,
    "mesh_golden_vortex_flow": make_mesh_golden_vortex_flow,
    "mesh_slash_energy_arc": make_mesh_slash_energy_arc,
    "sakuga_draw_slash_fb": make_sakuga_draw_slash_fb,
    "sakuga_ink_burst_fb": make_sakuga_ink_burst_fb,
    "sakuga_speed_slash_cut": make_sakuga_speed_slash_cut,
    "sakuga_cel_sparks_fb": make_sakuga_cel_sparks_fb,
    "pbr_matte_dust_plume_fb": make_pbr_matte_dust_plume_fb,
    "pbr_ground_crater_decal": make_pbr_ground_crater_decal,
    "pbr_gravel_debris_spray": make_pbr_gravel_debris_spray,
}


# =========================================================================== Baking & Registration


def write_spec_json(specs_dir, name, meta):
    os.makedirs(specs_dir, exist_ok=True)
    spec = {
        "engine": "procedural",
        "recipe": "family_bakers",
        "family": meta["family"],
        "generator": "kit/vfx/family_bakers.py",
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
    """Atomically register baked family textures in assets/effects/_textures.json."""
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
        raise ValueError(f"Unknown family texture '{name}'. Expected one of: {', '.join(BUILDERS)}")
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
    parser = argparse.ArgumentParser(description="Bake 13 crisp AAA VFX textures for Families 2, 3, 4 & 6.")
    parser.add_argument("names", nargs="*", help="Optional subset of texture names to bake (default: all 13).")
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
        print(json.dumps({"schema": 1, "status": "fail", "summary": f"family_bakers: {exc}", "next_action": "check arguments"}))
        return 1

    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass",
                "summary": f"family_bakers: baked {len(results)} family VFX texture(s)" + (f" (registry={total_reg})" if total_reg is not None else ""),
                "next_action": "Visually inspect key PNGs over dark and daylight backdrops",
                "textures": results,
                "registry_count": total_reg,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
