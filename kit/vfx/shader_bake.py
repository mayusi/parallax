#!/usr/bin/env python3
"""shader_bake.py — Stylized Shader-Style Texture & Flipbook Baker for Roblox / Three.js Parity.

Produces crisp, high-contrast, anti-aliased, 100% deterministic 1024x1024 RGBA textures that
bring real stylized shader effects (multi-octave FBM + Worley alpha erosion with glowing burn
rims, seamless looping curl-advected wisps, organic feathered ground shadow pools, and
tileable UV-scroll energy streaks) to engines without custom fragment shaders:

  1. shader_erode_veil_fb    (4x4 @ 256px = 1024x1024 OneShot upward FBM+Worley erosion veil)
  2. shader_erode_ribbon_fb  (4x4 @ 256px = 1024x1024 OneShot diagonal arc ribbon erosion)
  3. shader_flow_wisp_fb     (4x4 @ 256px = 1024x1024 seamless looping curl-noise shadow wisps)
  4. shader_shadow_pool_decal (1024x1024 single radial ground shadow pool, feathered zero-rim)
  5. shader_rim_streak       (1024x1024 seamless H+V tileable UV-scroll vertical streak veil)

Usage:
    python kit/vfx/shader_bake.py [--out build/textures] [--specs assets/textures]
                                  [--registry assets/effects/_textures.json] [name ...]
"""

import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, map_coordinates
from scipy.spatial import cKDTree

DEFAULT_OUT = os.path.join("build", "textures")
DEFAULT_SPECS = os.path.join("assets", "textures")
DEFAULT_REGISTRY = os.path.join("assets", "effects", "_textures.json")

# Palette anchors (linear-friendly sRGB 0..1 straight RGBA, never premultiplied)
COL_OBSIDIAN = np.array([22.0, 11.0, 36.0], dtype=np.float64) / 255.0       # #160b24
COL_DEEP_VIOLET = np.array([74.0, 29.0, 122.0], dtype=np.float64) / 255.0   # #4a1d7a
COL_INNER_GLOW = np.array([164.0, 96.0, 245.0], dtype=np.float64) / 255.0   # #a460f5
COL_BURN_LAV = np.array([232.0, 200.0, 255.0], dtype=np.float64) / 255.0    # #e8c8ff
COL_WHITE_HOT = np.array([255.0, 255.0, 255.0], dtype=np.float64) / 255.0   # #ffffff

TEXTURES = {
    "shader_erode_veil_fb": {
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Stylized multi-octave FBM + Worley upward alpha erosion veil (4x4 OneShot, obsidian-violet body with incandescent lavender-white burn rim)",
    },
    "shader_erode_ribbon_fb": {
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Stylized curved diagonal shadow-wisp ribbon eroding tail-to-tip (4x4 OneShot, dark smoky core with crisp bright violet-white erosion front)",
    },
    "shader_flow_wisp_fb": {
        "grid": 4,
        "frames": 16,
        "cell": 256,
        "size": [1024, 1024],
        "tiling": False,
        "mode": "Loop",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Seamless looping curl-noise advected shadow smoke tendrils (4x4 Loop, crisp curling obsidian-violet filaments with silver-lavender rim highlights)",
    },
    "shader_shadow_pool_decal": {
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Swirling obsidian-violet ink shadow pool ground decal with organic multi-lobe wispy radial edge feathering (zero hard rim)",
    },
    "shader_rim_streak": {
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Horizontally and vertically seamless tileable vertical shadow/energy streak veil for UV-scrolling 3D cylinder/shell auras",
    },
}


# --------------------------------------------------------------------------- Math & Noise Primitives


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / np.maximum(e1 - e0, 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def mix(a, b, t):
    return a * (1.0 - t) + b * t


def periodic_fbm(n, octaves, seed, aspect_x=1.0, aspect_y=1.0):
    """100% periodic (H & V tileable) multi-octave spectral FBM normalized to [0, 1].

    `aspect_x` > 1 stretches features vertically (higher X frequency -> vertical streaks).
    """
    rng = np.random.default_rng(int(seed))
    fy = np.fft.fftfreq(n)[:, None] * n / max(float(aspect_y), 1e-6)
    fx = np.fft.fftfreq(n)[None, :] * n / max(float(aspect_x), 1e-6)
    f = np.sqrt(fx * fx + fy * fy)
    acc = np.zeros((n, n), dtype=np.float64)
    w_sum = 0.0
    for freq, weight in octaves:
        band = np.exp(-((f - freq * 0.65) / max(freq * 0.65, 0.75)) ** 2) * (f > 0.5)
        spec = (rng.normal(size=(n, n)) + 1j * rng.normal(size=(n, n))) * band
        raw = np.real(np.fft.ifft2(spec))
        std = float(raw.std())
        if std > 1e-9:
            raw = (raw - raw.mean()) / std
        acc += weight * raw
        w_sum += weight
    acc /= max(w_sum, 1e-9)
    lo, hi = np.percentile(acc, 1.5), np.percentile(acc, 98.5)
    return np.clip((acc - lo) / max(hi - lo, 1e-6), 0.0, 1.0)


def periodic_worley(n, num_pts, seed, stretch_y=1.0):
    """100% periodic cellular Worley F1 and edge (F2 - F1) on [0, 1]^2, normalized to [0, 1]."""
    rng = np.random.default_rng(int(seed))
    # Use integer vertical period tiling (or stretched anisotropic metric) so there is NEVER a wrap discontinuity!
    sy = max(float(stretch_y), 1e-6)
    pts = rng.uniform(0.0, 1.0, size=(int(num_pts), 2))
    # Periodic box [1.0, 1.0/sy] in metric space -> seamlessly periodic on [0, 1]^2 with vertical elongation `sy`!
    box = np.array([1.0, 1.0 / sy], dtype=np.float64)
    pts_scaled = pts * box[None, :]
    tree = cKDTree(pts_scaled, boxsize=box)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = ((yy + 0.5) / n) / sy
    q = np.stack([u.ravel(), v.ravel()], axis=-1)
    dists, _ = tree.query(q, k=2)
    f1 = dists[:, 0].reshape(n, n)
    edge = (dists[:, 1] - dists[:, 0]).reshape(n, n)
    f1_n = np.clip(f1 / max(float(np.percentile(f1, 98.5)), 1e-6), 0.0, 1.0)
    edge_n = np.clip(edge / max(float(np.percentile(edge, 98.5)), 1e-6), 0.0, 1.0)
    return f1_n, edge_n


def curl_field(n, freq, seed):
    """C-infinity smooth divergence-free 2D curl velocity field (vx, vy) from an unclipped periodic streamfunction."""
    rng = np.random.default_rng(int(seed))
    fy = np.fft.fftfreq(n)[:, None] * n
    fx = np.fft.fftfreq(n)[None, :] * n
    f = np.sqrt(fx * fx + fy * fy)
    psi = np.zeros((n, n), dtype=np.float64)
    for sc, wt in ((freq, 1.0), (freq * 2.1, 0.38)):
        band = np.exp(-((f - sc * 0.65) / max(sc * 0.65, 0.75)) ** 2) * (f > 0.5)
        raw = np.real(np.fft.ifft2((rng.normal(size=(n, n)) + 1j * rng.normal(size=(n, n))) * band))
        std = float(raw.std())
        if std > 1e-9:
            psi += wt * (raw / std)
    dpsi_dy = (np.roll(psi, -1, axis=0) - np.roll(psi, 1, axis=0)) * 0.5
    dpsi_dx = (np.roll(psi, -1, axis=1) - np.roll(psi, 1, axis=1)) * 0.5
    vx = dpsi_dy
    vy = -dpsi_dx
    mag = float(np.sqrt(vx * vx + vy * vy).mean()) + 1e-9
    return vx / mag, vy / mag


def warp_periodic(field, dx_px, dy_px):
    """Advect a 2D field with periodic wrapping."""
    n = field.shape[0]
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    sy = (yy + dy_px) % n
    sx = (xx + dx_px) % n
    return map_coordinates(field, [sy, sx], order=1, mode="wrap")


def to_rgba_u8(rgb, alpha):
    """Pack linear/sRGB [H, W, 3] and alpha [H, W] in [0, 1] into straight RGBA uint8."""
    out = np.empty((alpha.shape[0], alpha.shape[1], 4), dtype=np.uint8)
    out[..., :3] = np.clip(rgb * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    out[..., 3] = np.clip(alpha * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    return out


def shade_obsidian_burn(dist_to_front, body_var, rim_band=0.14):
    """Stylized obsidian-violet shadow body with razor-sharp incandescent lavender-white burn rim.

    dist_to_front: E(u, v) - threshold (> 0 inside surviving veil, 0 right on the active cut).
    body_var: [0, 1] internal swirling silk detail so shadow body has rich luminous veining.
    """
    # Deep obsidian core transitioning into rich royal violet silk veins
    v_mix = np.clip(body_var ** 1.25, 0.0, 1.0)
    body_rgb = (
        COL_OBSIDIAN[None, None, :] * (1.0 - v_mix[..., None])
        + COL_DEEP_VIOLET[None, None, :] * v_mix[..., None]
    )
    # Subtle energetic violet inner rim (0 .. rim_band * 1.45)
    outer_rim = np.exp(-((np.maximum(dist_to_front, 0.0) / max(rim_band * 0.85, 1e-4)) ** 1.6))
    # Razor-sharp incandescent lavender-white burn edge strictly hugging dist_to_front in [0, rim_band * 0.55]
    hot_rim = np.exp(-(((dist_to_front - rim_band * 0.14) / max(rim_band * 0.24, 1e-4)) ** 2))
    core_white = np.exp(-(((dist_to_front - rim_band * 0.09) / max(rim_band * 0.11, 1e-4)) ** 2))

    rgb = body_rgb * (1.0 - 0.85 * outer_rim[..., None]) + COL_INNER_GLOW[None, None, :] * (0.85 * outer_rim[..., None])
    rgb = rgb * (1.0 - 0.92 * hot_rim[..., None]) + COL_BURN_LAV[None, None, :] * (0.92 * hot_rim[..., None])
    rgb = np.clip(rgb + COL_WHITE_HOT[None, None, :] * (0.78 * core_white[..., None]), 0.0, 1.0)
    return rgb


def enforce_cell_border_zero(alpha, pad=2):
    """Guarantee strict 0 alpha on the outer `pad` pixels of a cell/image (zero flipbook bleed)."""
    alpha = alpha.copy()
    alpha[:pad, :] = 0.0
    alpha[-pad:, :] = 0.0
    alpha[:, :pad] = 0.0
    alpha[:, -pad:] = 0.0
    return alpha


# --------------------------------------------------------------------------- 5 Stylized Shader Bakes


def make_erode_veil_fb(cell=256, grid=4, seed=101):
    """1) shader_erode_veil_fb: 4x4 @ 256px (1024x1024) upward FBM + Worley alpha erosion veil."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # 0 top .. 1 bottom

    # Curl-warped vertically stretched FBM + cellular Worley tongues (periodic in X!)
    vx, vy = curl_field(n, 3.5, seed + 1)
    fbm_lo = periodic_fbm(n, [(3.5, 1.0), (7.0, 0.6), (14.0, 0.32), (28.0, 0.14)], seed + 2, aspect_x=1.35, aspect_y=0.68)
    fbm_hi = periodic_fbm(n, [(8.0, 1.0), (18.0, 0.55), (36.0, 0.25)], seed + 3, aspect_x=1.25, aspect_y=0.72)
    fbm_w = warp_periodic(fbm_lo, vx * 14.0, vy * 18.0)
    w_f1, w_edge = periodic_worley(n, 28, seed + 4, stretch_y=1.65)
    w_tongues = warp_periodic(1.0 - w_f1, vx * 10.0, vy * 14.0)
    w_veins = warp_periodic(1.0 - smoothstep(0.0, 0.32, w_edge), vx * 10.0, vy * 14.0)

    # Organic wispy vertical silhouette: ragged flame-licked crown at top, soft misty root at bottom,
    # gentle 6px left/right anti-bleed feather with matching periodic X noise
    top_cut = 0.085 + 0.095 * (1.0 - fbm_w) + 0.045 * (1.0 - w_tongues)
    bot_cut = 0.915 - 0.065 * (1.0 - fbm_w)
    vert_env = smoothstep(top_cut, top_cut + 0.095, v) * (1.0 - smoothstep(bot_cut - 0.085, bot_cut, v))
    horiz_env = smoothstep(0.015, 0.055, u) * (1.0 - smoothstep(0.945, 0.985, u))
    env = vert_env * horiz_env
    env = enforce_cell_border_zero(env, pad=3)

    # Upward-sweeping stylized erosion field: bottom erodes first, curling glowing wisps linger at top
    raw_e = 0.40 * (1.0 - v) + 0.34 * fbm_w + 0.26 * w_tongues
    # Subtle ridged swirl breakup so holes tear open organically inside the veil too
    raw_e = raw_e - 0.08 * w_veins
    covered = env > 0.08
    lo_e, hi_e = float(np.percentile(raw_e[covered], 1.5)), float(np.percentile(raw_e[covered], 99.2))
    field = np.clip((raw_e - lo_e) / max(hi_e - lo_e, 1e-6), 0.0, 1.0)

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        # Monotonic upward erosion threshold from -0.04 (frame 0 lush full veil) -> 1.06 (frame 15 empty)
        frac = k / float(frames - 1)
        # Slight vertical upward drift of internal smoke texture as it dissolves
        drift_y = -k * 3.8
        vein_k = warp_periodic(0.55 * fbm_hi + 0.45 * w_veins, vx * (6.0 + k * 0.6), vy * (8.0 + k * 0.8) + drift_y)

        if k == frames - 1:
            # Frame 15: cleanly vanished (empty final frame so OneShot never pops off)
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(COL_BURN_LAV, (n, n, 3)).copy()
        else:
            # Threshold progresses smoothly so coverage drops monotonically every frame
            th = -0.04 + (frac ** 0.92) * 1.02
            dist = field - th
            edge_soft = 0.052
            keep = smoothstep(0.0, edge_soft, dist)
            # Frame 0 shows subtle glowing activation rim along base; frames 1..14 blaze along receding front
            rim_strength = 0.45 if k == 0 else (1.0 - 0.15 * frac)
            alpha = np.clip(env * keep, 0.0, 1.0)
            alpha = enforce_cell_border_zero(alpha, pad=3)
            rgb = shade_obsidian_burn(dist, vein_k, rim_band=0.145 * (0.75 + 0.25 * rim_strength))
            if k == 0:
                # Keep frame 0 rich & velvety with subtle edge energy
                body_only = (
                    COL_OBSIDIAN[None, None, :] * (1.0 - vein_k[..., None])
                    + COL_DEEP_VIOLET[None, None, :] * vein_k[..., None]
                )
                rgb = mix(body_only, rgb, 0.55)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_erode_ribbon_fb(cell=256, grid=4, seed=202):
    """2) shader_erode_ribbon_fb: 4x4 @ 256px (1024x1024) sleek curved diagonal shadow-wisp ribbon eroding tail-to-tip."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n  # 0 top .. 1 bottom

    # Graceful S-curved diagonal arc sweeping from bottom-left tail (0.14, 0.84) to upper-right tip (0.86, 0.16)
    du = u - 0.5
    dv = -(v - 0.5)  # +y upward so +45 deg ascends cleanly bottom-left -> top-right!
    ang = math.pi * 0.25
    ca, sa = math.cos(ang), math.sin(ang)
    s_raw = du * ca + dv * sa
    p_raw = -du * sa + dv * ca
    s = np.clip((s_raw + 0.44) / 0.88, 0.0, 1.0)

    # Dynamic S-curve whip spine + sleek tapered anime-slash ribbon width
    spine_p = 0.095 * np.sin(s * math.pi * 1.75 - 0.25)
    half_w = 0.022 + 0.105 * (np.sin(s * math.pi) ** 0.78) * (1.0 - 0.22 * s)

    vx, vy = curl_field(n, 3.8, seed + 1)
    fbm_w = warp_periodic(
        periodic_fbm(n, [(3.5, 1.0), (8.0, 0.55), (16.0, 0.28)], seed + 2),
        vx * 11.0,
        vy * 11.0,
    )
    w_f1, w_edge = periodic_worley(n, 28, seed + 3, stretch_y=1.0)
    w_t = warp_periodic(1.0 - w_f1, vx * 8.0, vy * 8.0)

    # Silky tattered outer shadow-ribbon silhouette + subtle secondary trailing wisp
    p_dist = np.abs(p_raw - spine_p + 0.048 * (fbm_w - 0.5)) / np.maximum(half_w, 0.014)
    end_env = smoothstep(0.02, 0.11, s) * (1.0 - smoothstep(0.89, 0.99, s))
    ribbon_env = (1.0 - smoothstep(0.55, 1.15, p_dist + 0.30 * (1.0 - fbm_w))) * end_env
    bd = np.minimum(np.minimum(u, 1.0 - u), np.minimum(v, 1.0 - v))
    ribbon_env *= smoothstep(0.025, 0.075, bd)
    ribbon_env = enforce_cell_border_zero(ribbon_env, pad=4)

    # Smooth tail-to-tip erosion field levelled across covered pixels so EVERY frame erodes evenly from frame 0 -> 15!
    raw_e = 0.56 * s + 0.28 * fbm_w + 0.16 * w_t
    covered = ribbon_env > 0.08
    flat = raw_e[covered]
    order = np.argsort(flat, kind="stable")
    rank = np.empty(flat.size, dtype=np.float64)
    rank[order] = (np.arange(flat.size) + 0.5) / flat.size
    field = np.zeros_like(raw_e)
    field[covered] = rank
    # Smooth outside border slightly so anti-aliased fringe inherits neighbor field cleanly
    field = np.where(covered, field, np.clip((raw_e - flat.min()) / max(flat.max() - flat.min(), 1e-6), 0.0, 1.0))
    veins = 0.62 * fbm_w + 0.38 * (1.0 - smoothstep(0.0, 0.32, w_edge))

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        frac = k / float(frames - 1)
        if k == frames - 1:
            alpha = np.zeros((n, n), dtype=np.float64)
            rgb = np.broadcast_to(COL_BURN_LAV, (n, n, 3)).copy()
        else:
            th = -0.02 + frac * 0.98
            dist = field - th
            keep = smoothstep(0.0, 0.055, dist)
            alpha = np.clip(ribbon_env * keep, 0.0, 1.0)
            alpha = enforce_cell_border_zero(alpha, pad=4)
            core_ridge = np.exp(-((p_dist * 1.4) ** 2)) * 0.42
            rgb = shade_obsidian_burn(dist, np.clip(veins * 0.72 + core_ridge, 0.0, 1.0), rim_band=0.165)
            tip_glint = smoothstep(0.65, 0.94, s) * np.exp(-((p_dist * 1.55) ** 2)) * 0.42
            rgb = np.clip(rgb + COL_BURN_LAV[None, None, :] * tip_glint[..., None], 0.0, 1.0)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_flow_wisp_fb(cell=256, grid=4, seed=303):
    """3) shader_flow_wisp_fb: 4x4 @ 256px (1024x1024) silky sweeping painterly looping shadow-smoke wisps."""
    n = cell
    frames = grid * grid
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    r = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    # Low-frequency, broad silky curl velocity & painterly smoke ribbons (NOT busy high-freq crinkle!)
    vx1, vy1 = curl_field(n, 2.2, seed + 1)
    vx2, vy2 = curl_field(n, 2.8, seed + 2)
    base_a = periodic_fbm(n, [(2.0, 1.0), (4.2, 0.52), (8.5, 0.20)], seed + 3)
    base_b = periodic_fbm(n, [(2.2, 1.0), (4.6, 0.50), (9.0, 0.20)], seed + 4)
    fine_a = periodic_fbm(n, [(5.0, 1.0), (11.0, 0.35)], seed + 5)

    # Soft radial fade with strict zero outer border
    rad_env = 1.0 - smoothstep(0.22, 0.45, r)
    rad_env = enforce_cell_border_zero(rad_env, pad=6)

    sheet = np.zeros((grid * n, grid * n, 4), dtype=np.uint8)
    for k in range(frames):
        theta = 2.0 * math.pi * k / float(frames)
        ct, st = math.cos(theta), math.sin(theta)

        # Smooth circular advection + vortex swirl (100% periodic at k=16 == k=0, strictly integer harmonics!)
        dx_p = vx1 * 22.0 * ct + vx2 * 22.0 * st
        dy_p = vy1 * 22.0 * ct + vy2 * 22.0 * st
        dx_q = vx1 * 22.0 * (-st) + vx2 * 22.0 * ct
        dy_q = vy1 * 22.0 * (-st) + vy2 * 22.0 * ct

        swirl_a = ang + 2.8 * np.exp(-r * 3.4)
        swirl_dx = np.cos(swirl_a + 1.45) * 18.0 * np.exp(-r * 2.2)
        swirl_dy = np.sin(swirl_a + 1.45) * 18.0 * np.exp(-r * 2.2)

        f1 = warp_periodic(base_a, dx_p + swirl_dx, dy_p + swirl_dy)
        f2 = warp_periodic(base_b, dx_q + swirl_dx * 0.8, dy_q + swirl_dy * 0.8)
        w_blend = 0.5 + 0.5 * ct
        fld = f1 * w_blend + f2 * (1.0 - w_blend)
        fine = warp_periodic(fine_a, dx_p * 1.1, dy_p * 1.1)

        # Bold painterly crescent smoke tendrils curling around airy negative space!
        # Asymmetric swirling spiral arm envelope (strictly integer harmonics 1 & 2 -> zero seam!)
        arm = 0.5 + 0.5 * np.cos(2.0 * swirl_a - theta + 1.8 * (fld - 0.5))
        crescent = np.exp(-(((r - (0.19 + 0.06 * np.sin(swirl_a - theta) + 0.045 * (fld - 0.5))) / 0.145) ** 2))
        ribbon_body = np.clip(1.0 - np.abs(2.0 * fld - 1.0), 0.0, 1.0) ** 1.65
        wisps = ribbon_body * (0.28 + 0.85 * crescent) * (0.35 + 0.65 * arm)

        alpha = np.clip(smoothstep(0.14, 0.58, wisps) * rad_env * 0.94, 0.0, 1.0)
        alpha = gaussian_filter(alpha, 0.9)
        alpha = enforce_cell_border_zero(alpha, pad=6)

        # Silky obsidian-violet smoke body with delicate luminous lavender-silver highlights along curl crests
        crest = smoothstep(0.58, 0.92, ribbon_body * (0.65 + 0.35 * arm)) * (0.6 + 0.4 * fine)
        body_v = np.clip(0.18 + 0.72 * fld, 0.0, 1.0)
        rgb = mix(COL_OBSIDIAN[None, None, :], COL_DEEP_VIOLET[None, None, :], body_v[..., None])
        rgb = mix(rgb, COL_INNER_GLOW[None, None, :], np.clip(crest[..., None] * 0.72, 0.0, 1.0))
        rgb = np.clip(rgb + COL_BURN_LAV[None, None, :] * ((crest ** 2.3)[..., None] * 0.65), 0.0, 1.0)

        r_idx, c_idx = divmod(k, grid)
        sheet[r_idx * n : (r_idx + 1) * n, c_idx * n : (c_idx + 1) * n] = to_rgba_u8(rgb, alpha)
    return sheet


def make_shadow_pool_decal(size=1024, seed=404):
    """4) shader_shadow_pool_decal: 1024x1024 swirling obsidian-violet ink pool with wispy multi-lobe zero-rim edge."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n - 0.5
    v = (yy + 0.5) / n - 0.5
    r = np.sqrt(u * u + v * v)
    ang = np.arctan2(v, u)

    # Periodic curl warp + multi-octave ink swirl (strictly integer angular harmonics -> ZERO seam!)
    vx, vy = curl_field(n, 3.5, seed + 1)
    swirl_ang = ang + 2.6 * np.exp(-r * 4.2)
    swirl_dx = np.cos(swirl_ang + 1.5) * 34.0 * np.exp(-r * 3.0)
    swirl_dy = np.sin(swirl_ang + 1.5) * 34.0 * np.exp(-r * 3.0)

    ink_lo = periodic_fbm(n, [(3.0, 1.0), (7.0, 0.6), (15.0, 0.3)], seed + 2)
    ink_hi = periodic_fbm(n, [(9.0, 1.0), (20.0, 0.55), (42.0, 0.25)], seed + 3)
    w_lo = warp_periodic(ink_lo, vx * 36.0 + swirl_dx, vy * 36.0 + swirl_dy)
    w_hi = warp_periodic(ink_hi, vx * 24.0 + swirl_dx * 1.2, vy * 24.0 + swirl_dy * 1.2)

    # Organic multi-lobe wispy radial profile (strictly integer harmonics 2, 3, 5 -> zero seam!)
    lobe_mod = (
        0.045 * np.cos(3.0 * swirl_ang - 0.5)
        + 0.032 * np.sin(5.0 * swirl_ang + 1.1)
        + 0.022 * np.cos(2.0 * swirl_ang + 0.8)
        + 0.068 * (w_lo - 0.5)
        + 0.026 * (w_hi - 0.5)
    )
    eff_r = r - lobe_mod

    # Deep velvety ink core fading smoothly through wispy tendrils well inside r <= 0.45 (ZERO hard circle!)
    core_a = 1.0 - smoothstep(0.10, 0.34, eff_r)
    tendril_ridge = np.clip(1.0 - np.abs(2.0 * w_lo - 1.0), 0.0, 1.0) ** 1.9
    outer_wisps = (1.0 - smoothstep(0.18, 0.42, eff_r)) * (0.28 + 0.72 * tendril_ridge) * (0.55 + 0.45 * w_hi)
    # Strict hard safety envelope so alpha == 0 cleanly inside r <= 0.46 on every single angle!
    safe_r = 1.0 - smoothstep(0.36, 0.455, r)
    alpha = np.clip(np.maximum(core_a * 0.94, outer_wisps * 0.78) * safe_r, 0.0, 1.0)
    alpha = gaussian_filter(alpha, 1.2)
    alpha[r >= 0.465] = 0.0
    alpha = enforce_cell_border_zero(alpha, pad=16)

    # Color: velvety abyssal obsidian center (#0a0512) -> dark smoky violet swirl veins (#4a1d7a -> #723cb0)
    # Deliberately muted & atmospheric (ZERO harsh neon plastic ring!) so it grounds both Night & Daylight scenes!
    col_abyss = np.array([10.0, 5.0, 18.0], dtype=np.float64) / 255.0
    col_vein = np.array([116.0, 62.0, 182.0], dtype=np.float64) / 255.0
    swirl_vein = (tendril_ridge ** 1.6) * smoothstep(0.06, 0.24, r) * (1.0 - smoothstep(0.28, 0.44, r))
    rgb = mix(col_abyss[None, None, :], COL_OBSIDIAN[None, None, :], np.clip(w_lo[..., None], 0.0, 1.0))
    rgb = mix(rgb, COL_DEEP_VIOLET[None, None, :], np.clip((0.35 * w_hi + 0.55 * swirl_vein)[..., None], 0.0, 1.0))
    rgb = np.clip(rgb + col_vein[None, None, :] * ((swirl_vein * (0.5 + 0.5 * w_hi))[..., None] * 0.55), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


def make_rim_streak(size=1024, seed=505):
    """5) shader_rim_streak: 1024x1024 seamlessly H & V tileable VERTICAL wispy shadow/energy streaks."""
    n = size
    # 100% periodic FFT spectral synthesis + periodic curl warp -> ZERO seam across both H & V edges!
    # aspect_x > aspect_y -> higher X frequency, lower Y frequency -> tall slender VERTICAL rising streaks!
    vx, vy = curl_field(n, 3.0, seed + 1)
    streaks_lo = periodic_fbm(n, [(6.0, 1.0), (12.0, 0.60), (24.0, 0.28)], seed + 2, aspect_x=1.85, aspect_y=0.26)
    streaks_hi = periodic_fbm(n, [(10.0, 1.0), (22.0, 0.55), (42.0, 0.22)], seed + 3, aspect_x=1.75, aspect_y=0.30)
    # Purely periodic vertical-stretched gap mask (zero Worley wrap artifact!)
    gap_fbm = periodic_fbm(n, [(4.0, 1.0), (9.0, 0.55)], seed + 4, aspect_x=1.40, aspect_y=0.45)

    # Gentle horizontal sway (14px) + vertical flow pull (26px) keeps ribbons sleek and vertical!
    w_lo = warp_periodic(streaks_lo, vx * 14.0, vy * 26.0)
    w_hi = warp_periodic(streaks_hi, vx * 10.0, vy * 20.0)
    w_gaps = warp_periodic(gap_fbm, vx * 12.0, vy * 20.0)

    # Crisp ridged vertical energy filaments + airy organic negative-space gaps
    filament = np.clip(1.0 - np.abs(2.0 * w_lo - 1.0), 0.0, 1.0) ** 2.35
    fine_fil = np.clip(1.0 - np.abs(2.0 * w_hi - 1.0), 0.0, 1.0) ** 2.2
    combined = 0.65 * filament + 0.35 * fine_fil * (0.45 + 0.55 * w_lo)
    gap_mask = smoothstep(0.24, 0.72, 0.62 * w_gaps + 0.38 * w_lo)
    alpha = np.clip(smoothstep(0.16, 0.66, combined) * (0.28 + 0.72 * gap_mask), 0.0, 1.0)

    # Rich obsidian-violet shadow streaks -> electric violet mid-streak -> razor-crisp lavender-white filament cores
    core_hot = smoothstep(0.60, 0.93, filament) * (0.55 + 0.45 * fine_fil)
    rgb = mix(COL_OBSIDIAN[None, None, :], COL_DEEP_VIOLET[None, None, :], np.clip((0.30 + 0.70 * w_hi)[..., None], 0.0, 1.0))
    rgb = mix(rgb, COL_INNER_GLOW[None, None, :], np.clip((combined ** 1.45)[..., None] * 0.82, 0.0, 1.0))
    rgb = mix(rgb, COL_BURN_LAV[None, None, :], np.clip(core_hot[..., None] * 0.88, 0.0, 1.0))
    rgb = np.clip(rgb + COL_WHITE_HOT[None, None, :] * ((core_hot ** 2.3)[..., None] * 0.68), 0.0, 1.0)
    return to_rgba_u8(rgb, alpha)


BUILDERS = {
    "shader_erode_veil_fb": make_erode_veil_fb,
    "shader_erode_ribbon_fb": make_erode_ribbon_fb,
    "shader_flow_wisp_fb": make_flow_wisp_fb,
    "shader_shadow_pool_decal": make_shadow_pool_decal,
    "shader_rim_streak": make_rim_streak,
}


# --------------------------------------------------------------------------- Baking & Registration


def write_spec_json(specs_dir, name, meta):
    os.makedirs(specs_dir, exist_ok=True)
    spec = {
        "engine": "procedural",
        "recipe": "shader_bake",
        "generator": "kit/vfx/shader_bake.py",
        "frames": meta["frames"],
        "grid": meta["grid"],
        "cell": meta["cell"],
        "size": meta["size"],
        "mode": meta["mode"],
        "tiling": meta["tiling"],
        "about": meta["about"],
    }
    path = os.path.join(specs_dir, f"{name}.json")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(spec, fh, indent=2)
        fh.write("\n")
    return path


def register_textures(registry_path, baked_names, out_dir=DEFAULT_OUT):
    """Atomically register baked shader textures in assets/effects/_textures.json."""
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


def border_alpha_max(rgba):
    a = rgba[..., 3]
    return int(max(a[0, :].max(), a[-1, :].max(), a[:, 0].max(), a[:, -1].max()))


def bake_one(name, out_dir=DEFAULT_OUT, specs_dir=DEFAULT_SPECS):
    if name not in BUILDERS:
        raise ValueError(f"Unknown shader texture '{name}'. Expected one of: {', '.join(BUILDERS)}")
    rgba = BUILDERS[name]()
    os.makedirs(out_dir, exist_ok=True)
    png_path = os.path.join(out_dir, f"{name}.png")
    Image.fromarray(rgba, "RGBA").save(png_path)
    spec_path = write_spec_json(specs_dir, name, TEXTURES[name])
    return {
        "name": name,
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
    parser = argparse.ArgumentParser(description="Bake stylized AAA shader-style textures & flipbooks for Parallax VFX.")
    parser.add_argument("names", nargs="*", help="Optional subset of texture names to bake (default: all 5).")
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
        print(json.dumps({"schema": 1, "status": "fail", "summary": f"shader_bake: {exc}", "next_action": "check arguments"}))
        return 1

    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass",
                "summary": f"shader_bake: baked {len(results)} stylized shader texture(s)" + (f" (registry={total_reg})" if total_reg is not None else ""),
                "next_action": "Visually inspect every generated PNG over dark and light backdrops",
                "textures": results,
                "registry_count": total_reg,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
