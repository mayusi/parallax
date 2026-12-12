#!/usr/bin/env python3
"""v5_volumetrics.py — Parallax VFX v5.0 RTX CUDA Volumetric Flipbook & Shader Utility Baker.

Uses `gpusim.py` (PyTorch CUDA 12.8 MacCormack fluid + vorticity confinement + directional
self-shadowed volume rendering, with automatic deterministic CPU fallback) to bake 4 production
1024x1024 (8x8, 64-frame) volumetric RGBA flipbooks, plus 4 crisp 1024x1024 shader utility maps,
and atomically registers all 8 in `assets/effects/_textures.json`:

  Volumetric Flipbooks (1024x1024, grid=8, 64 frames @ 128x128 cell):
    1. gpu_sumi_ink_plume       — rising self-shadowed sumi-ink calligraphy smoke plume
    2. gpu_forge_fire_burst     — explosive blackbody forge-fire burst with curling soot
    3. gpu_shockwave_dust_ring  — top-down radial ground surge dust ring with directional relief
    4. gpu_plasma_vortex_wisp   — Rankine vortex spiral plasma/energy smoke column

  Shader Utility Maps (1024x1024, grid=1):
    5. flow_curl_seamless       — periodically tiling RG curl-noise UV distortion map
    6. sakuga_slash_erosion     — crisp directional dry-brush anime smear alpha mask
    7. refract_ripple_normal    — concentric radial shockwave refraction normal map
    8. anisotropic_spark_streak — needle-sharp glowing anisotropic spark streak

Every generated PNG passes `textures.py --check` (`square`, `pow2`, `<=1024`, `RGBA`,
`not_empty`, `not_opaque`, `cell_border < 0.02`).

Usage:
    python kit/vfx/v5_volumetrics.py [--out build/textures] [--registry assets/effects/_textures.json]
                                     [--res-scale 1.0] [--contact <png>] [name ...]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gpusim as GS  # noqa: E402
import shader_bake as SB  # noqa: E402
import textures as TX  # noqa: E402

DEFAULT_OUT = SB.DEFAULT_OUT
DEFAULT_REGISTRY = SB.DEFAULT_REGISTRY

TEXTURES: dict[str, dict[str, Any]] = {
    "gpu_sumi_ink_plume": {
        "concept": "v5_volumetrics",
        "kind": "volumetric",
        "grid": 8,
        "frames": 64,
        "cell": 128,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "RTX CUDA 8x8 MacCormack volumetric sumi-ink smoke plume with vorticity curls and directional self-shadowing",
    },
    "gpu_forge_fire_burst": {
        "concept": "v5_volumetrics",
        "kind": "volumetric",
        "grid": 8,
        "frames": 64,
        "cell": 128,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/fire_main.dds",
        "about": "RTX CUDA 8x8 MacCormack volumetric forge fire burst with blackbody incandescent core and curling soot",
    },
    "gpu_shockwave_dust_ring": {
        "concept": "v5_volumetrics",
        "kind": "volumetric",
        "grid": 8,
        "frames": 64,
        "cell": 128,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "RTX CUDA 8x8 top-down radial ground-surge shockwave dust ring with raking side-light volumetric relief",
    },
    "gpu_plasma_vortex_wisp": {
        "concept": "v5_volumetrics",
        "kind": "volumetric",
        "grid": 8,
        "frames": 64,
        "cell": 128,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "OneShot",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "RTX CUDA 8x8 Rankine vortex spiral volumetric plasma wisp with high-vorticity helical coils",
    },
    "flow_curl_seamless": {
        "concept": "v5_utility",
        "kind": "utility",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": True,
        "tiling_axes": "xy",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/smoke_main.dds",
        "about": "Periodically tiling 1024x1024 RG curl-noise UV distortion map for heat-haze, flame, and liquid shader advection",
    },
    "sakuga_slash_erosion": {
        "concept": "v5_utility",
        "kind": "utility",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Crisp 1024x1024 directional dry-brush anime smear alpha erosion mask with calligraphic bristle striations",
    },
    "refract_ripple_normal": {
        "concept": "v5_utility",
        "kind": "utility",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Concentric radial shockwave refraction normal map for screen-space distortion shells and sonic rings",
    },
    "anisotropic_spark_streak": {
        "concept": "v5_utility",
        "kind": "utility",
        "grid": 1,
        "frames": 1,
        "cell": 1024,
        "size": [1024, 1024],
        "tiling": False,
        "tiling_axes": "none",
        "mode": "Static",
        "fallback": "rbxasset://textures/particles/sparkles_main.dds",
        "about": "Needle-sharp glowing anisotropic spark streak with tapered hot core for velocity-stretched swarms",
    },
}


# =========================================================================== GPU VOLUMETRIC FLIPBOOKS


def _smoothstep(e0: float, e1: float, x: np.ndarray | float) -> np.ndarray:
    """Bidirectional GLSL smoothstep supporting both e0 < e1 (ramp up) and e0 > e1 (ramp down)."""
    denom = float(e1 - e0)
    if abs(denom) < 1e-12:
        return np.zeros_like(np.asarray(x, dtype=np.float64))
    t = np.clip((np.asarray(x, dtype=np.float64) - float(e0)) / denom, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _scaled_res(base_res: list[int], res_scale: float) -> list[int]:
    s = max(0.2, min(2.0, float(res_scale)))
    return [max(32, int(round(v * s / 8.0)) * 8) for v in base_res]


def _volumetric_spec(name: str, res_scale: float = 1.0) -> dict[str, Any]:
    """Return tuned MacCormack GPU fluid simulation spec for each of the 4 v5.0 flipbooks."""
    scale = max(0.2, min(2.0, float(res_scale)))
    speed_k = scale * (160.0 / 128.0)

    if name == "gpu_sumi_ink_plume":
        return {
            "recipe": "gpu_smoke",
            "frames": 64,
            "grid": 8,
            "cell": 128,
            "seed": 5001,
            "params": {
                "res": _scaled_res([160, 160, 192], scale),
                "steps": 176,
                "sheet_start": 0.10,
                "sheet_end": 1.0,
                "inflow_until": 0.45,
                "emitter": 0.14,
                "emitter_z": 0.11,
                "velocity": 1.85 * speed_k,
                "spread": 0.82 * speed_k,
                "buoyancy": 1.35 * speed_k,
                "weight": 0.03 * speed_k,
                "vorticity": 2.6,
                "turbulence": 0.92 * speed_k,
                "smooth_turb": True,
                "karman": 0.55,
                "cooling": 0.009,
                "dissipation": 0.0025,
                "max_speed": 3.1 * speed_k,
                "damping": 0.005,
                "pressure_iters": 48,
                "maccormack": True,
                "density": 130.0,
                "albedo": [0.94, 0.96, 1.0],
                "light": "left",
                "key": 1.9,
                "fill": 0.35,
                "ambient": 0.14,
                "scatter": 0.36,
                "edge_fade": 0.15,
                "edge_floor": True,
            },
            "exposure": 1.18,
            "alpha_boost": 1.2,
        }

    if name == "gpu_forge_fire_burst":
        return {
            "recipe": "gpu_fire",
            "frames": 64,
            "grid": 8,
            "cell": 128,
            "seed": 5002,
            "params": {
                "res": _scaled_res([160, 160, 192], scale),
                "steps": 168,
                "sheet_start": 0.06,
                "sheet_end": 1.0,
                "inflow_until": 0.38,
                "emitter": 0.18,
                "emitter_z": 0.16,
                "heat": 1.65,
                "velocity": 1.65 * speed_k,
                "spread": 1.35 * speed_k,
                "buoyancy": 1.45 * speed_k,
                "weight": 0.025 * speed_k,
                "vorticity": 2.6,
                "turbulence": 1.05 * speed_k,
                "cooling": 0.015,
                "dissipation": 0.003,
                "max_speed": 3.2 * speed_k,
                "damping": 0.005,
                "pressure_iters": 48,
                "maccormack": True,
                "fire": True,
                "density": 120.0,
                "emission": 3.3,
                "albedo": [0.45, 0.38, 0.35],
                "light": "top",
                "key": 1.5,
                "fill": 0.28,
                "ambient": 0.10,
                "edge_fade": 0.15,
                "edge_floor": True,
            },
            "exposure": 1.12,
            "alpha_boost": 1.28,
            "fire_alpha_weight": 0.70,
        }

    if name == "gpu_shockwave_dust_ring":
        return {
            "recipe": "gpu_smoke",
            "frames": 64,
            "grid": 8,
            "cell": 128,
            "seed": 5003,
            "params": {
                "res": _scaled_res([160, 160, 128], scale),
                "steps": 136,
                "sheet_start": 0.05,
                "sheet_end": 0.92,
                "inflow_until": 0.0,
                "emitter": 0.04,
                "emitter_z": 0.06,
                "velocity": 0.15 * speed_k,
                "spread": 0.22 * speed_k,
                "buoyancy": 0.18 * speed_k,
                "weight": 0.05 * speed_k,
                "vorticity": 2.2,
                "turbulence": 0.55 * speed_k,
                "smooth_turb": True,
                "cooling": 0.014,
                "dissipation": 0.010,
                "max_speed": 2.1 * speed_k,
                "damping": 0.018,
                "pressure_iters": 44,
                "maccormack": True,
                "surge": {
                    "radius": 0.08,
                    "width": 0.045,
                    "height": 0.18,
                    "until": 0.24,
                    "speed": 1.25 * speed_k,
                    "density": 1.05,
                    "heat": 0.14,
                },
                "view": "top",
                "density": 115.0,
                "albedo": [0.95, 0.93, 0.90],
                "light": "left",
                "key": 2.05,
                "fill": 0.40,
                "ambient": 0.15,
                "scatter": 0.28,
                "edge_fade": 0.18,
                "edge_floor": True,
            },
            "exposure": 1.18,
            "alpha_boost": 1.15,
            "radial_mask": True,
        }

    if name == "gpu_plasma_vortex_wisp":
        return {
            "recipe": "gpu_smoke",
            "frames": 64,
            "grid": 8,
            "cell": 128,
            "seed": 5004,
            "params": {
                "res": _scaled_res([160, 160, 192], scale),
                "steps": 168,
                "sheet_start": 0.12,
                "sheet_end": 1.0,
                "inflow_until": 0.52,
                "emitter": 0.13,
                "emitter_z": 0.10,
                "velocity": 1.10 * speed_k,
                "spread": 0.95 * speed_k,
                "buoyancy": 0.72 * speed_k,
                "weight": 0.02 * speed_k,
                "vorticity": 2.7,
                "turbulence": 1.05 * speed_k,
                "smooth_turb": True,
                "wander": 0.55,
                "cooling": 0.012,
                "dissipation": 0.004,
                "max_speed": 2.9 * speed_k,
                "damping": 0.007,
                "pressure_iters": 48,
                "maccormack": True,
                "swirl": {
                    "strength": 2.6,
                    "core": 0.12,
                    "rise": 0.20,
                    "inflow": 0.36,
                    "height": 0.55,
                    "until": 1.0,
                },
                "density": 118.0,
                "albedo": [0.88, 0.95, 1.0],
                "light": "left",
                "key": 1.95,
                "fill": 0.42,
                "ambient": 0.16,
                "scatter": 0.48,
                "edge_fade": 0.16,
                "edge_floor": True,
            },
            "exposure": 1.15,
            "alpha_boost": 1.2,
        }

    raise ValueError(f"unknown volumetric flipbook: {name}")


def _hdr_premul_to_straight_rgba(
    hdr_frames: list[np.ndarray],
    exposure: float = 1.0,
    alpha_boost: float = 1.0,
    fire_alpha_weight: float = 0.0,
) -> list[np.ndarray]:
    """Convert linear premultiplied HDR [H,W,4] frames to straight sRGB RGBA float [0..1] frames."""
    # Global percentile normalization so the flipbook has cohesive brightness across all 64 frames.
    peaks = [float(np.percentile(fr[..., :3], 99.6)) for fr in hdr_frames]
    ref_peak = max(float(np.percentile(peaks, 90)), 0.35)
    norm_scale = (1.65 * float(exposure)) / ref_peak

    out: list[np.ndarray] = []
    for fr in hdr_frames:
        rgb_pm = np.maximum(0.0, fr[..., :3].astype(np.float64)) * norm_scale
        a_cov = np.clip(fr[..., 3].astype(np.float64) * float(alpha_boost), 0.0, 1.0)
        if fire_alpha_weight > 0.0:
            lum_em = np.clip(rgb_pm.max(axis=-1) * float(fire_alpha_weight), 0.0, 1.0)
            a = np.clip(np.maximum(a_cov, lum_em), 0.0, 1.0)
        else:
            a = a_cov

        # Un-premultiply cleanly where alpha > eps, then apply smooth filmic Reinhard + sRGB gamma.
        safe_a = np.maximum(a[..., None], 1e-4)
        rgb_lin = np.where(a[..., None] > 1e-4, rgb_pm / safe_a, 0.0)
        rgb_tm = rgb_lin / (1.0 + rgb_lin * 0.65)
        rgb_srgb = np.power(np.clip(rgb_tm, 0.0, 1.0), 1.0 / 2.2)

        # Keep RGB smooth in low-alpha fringe to prevent dark halos under bilinear filtering.
        rgb_srgb = np.where(a[..., None] > 1e-3, rgb_srgb, 0.0)
        rgba = np.concatenate([rgb_srgb, a[..., None]], axis=-1)
        out.append(rgba)
    return out


def _zero_grid_borders(rgba: np.ndarray, grid: int = 1, pad: int = 3) -> np.ndarray:
    """Zero alpha cleanly along every cell's outer `pad` pixels (soft ramp on inner edge) for mip-bleed safety."""
    out = rgba.copy()
    h, w = out.shape[:2]
    g = max(1, int(grid))
    ch, cw = h // g, w // g
    p = max(1, int(pad))
    for r in range(g):
        for c in range(g):
            cell_a = out[r * ch : (r + 1) * ch, c * cw : (c + 1) * cw, 3]
            cell_a = SB.enforce_cell_border_zero(cell_a, pad=p)
            out[r * ch : (r + 1) * ch, c * cw : (c + 1) * cw, 3] = cell_a
    return out


def _max_grid_border_alpha(rgba_u8: np.ndarray, grid: int = 1) -> float:
    """Return max outer-border alpha across all `grid x grid` cells in [0, 1]."""
    h, w = rgba_u8.shape[:2]
    g = max(1, int(grid))
    ch, cw = h // g, w // g
    worst = 0.0
    for r in range(g):
        for c in range(g):
            ca = rgba_u8[r * ch : (r + 1) * ch, c * cw : (c + 1) * cw, 3]
            m = max(int(ca[0, :].max()), int(ca[-1, :].max()), int(ca[:, 0].max()), int(ca[:, -1].max()))
            if m > worst:
                worst = float(m)
    return worst / 255.0


def _pack_rgba_u8(rgba: np.ndarray) -> np.ndarray:
    return np.clip(np.round(np.nan_to_num(rgba) * 255.0), 0.0, 255.0).astype(np.uint8)


def bake_volumetric_flipbook(name: str, res_scale: float = 1.0) -> tuple[np.ndarray, dict[str, Any]]:
    """Run `gpusim.py` on CUDA (or CPU fallback) and pack a 1024x1024 8x8 RGBA flipbook."""
    t0 = time.perf_counter()
    spec = _volumetric_spec(name, res_scale=res_scale)
    p = spec["params"]
    grid = int(spec["grid"])
    cell = int(spec["cell"])
    fire = bool(p.get("fire", False)) or spec.get("recipe") == "gpu_fire"
    light = str(p.get("light", "top"))

    sim_frames = GS.simulate(spec, keep=None)
    hdr_cells: list[np.ndarray] = []
    for fr in sim_frames:
        img = GS.render(fr, p, light=light, fire=fire, yaw=0)
        # Center top-view discs vertically as well; keep plumes seated nicely inside cell margin.
        resized = GS.resize(img, cell=cell, margin=0.08)
        hdr_cells.append(resized.detach().cpu().numpy().astype(np.float32))

    straight_cells = _hdr_premul_to_straight_rgba(
        hdr_cells,
        exposure=float(spec.get("exposure", 1.0)),
        alpha_boost=float(spec.get("alpha_boost", 1.0)),
        fire_alpha_weight=float(spec.get("fire_alpha_weight", 0.0)),
    )

    sheet_size = grid * cell
    sheet = np.zeros((sheet_size, sheet_size, 4), dtype=np.float64)
    rad_mask = None
    if spec.get("radial_mask"):
        cy, cx = np.mgrid[0:cell, 0:cell].astype(np.float64)
        rr = np.sqrt(((cx + 0.5) / cell * 2.0 - 1.0) ** 2 + ((cy + 0.5) / cell * 2.0 - 1.0) ** 2)
        rad_mask = _smoothstep(0.94, 0.66, rr)
    for idx, cell_arr in enumerate(straight_cells[: grid * grid]):
        r, c = divmod(idx, grid)
        ca = cell_arr.copy()
        if rad_mask is not None:
            ca[..., 3] *= rad_mask
        sheet[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell, :] = ca

    # Guarantee spotless zero-alpha border on every 128x128 cell (zero mip bleed, passes textures.py --check).
    sheet = _zero_grid_borders(sheet, grid=grid, pad=3)
    rgba_u8 = _pack_rgba_u8(sheet)
    elapsed = round(time.perf_counter() - t0, 2)
    return rgba_u8, {
        "device": GS.DEV,
        "res": p["res"],
        "steps": p["steps"],
        "frames": len(straight_cells),
        "elapsed_s": elapsed,
    }


# =========================================================================== SHADER UTILITY MAPS


def make_flow_curl_seamless(size: int = 1024, seed: int = 5101) -> np.ndarray:
    """5) Periodically tiling 1024x1024 RG curl-noise UV distortion map (seamless RGB + soft border-safe alpha)."""
    n = size
    # Multi-scale divergence-free periodic curl field on [0, 1]^2
    vx1, vy1 = SB.curl_field(n, 4.0, seed)
    vx2, vy2 = SB.curl_field(n, 9.0, seed + 37)
    vx3, vy3 = SB.curl_field(n, 18.0, seed + 73)
    vx = 0.58 * vx1 + 0.28 * vx2 + 0.14 * vx3
    vy = 0.58 * vy1 + 0.28 * vy2 + 0.14 * vy3

    mag = np.sqrt(vx * vx + vy * vy)
    p99 = max(float(np.percentile(mag, 99.2)), 1e-6)
    vx_n = np.clip(vx / p99, -1.0, 1.0)
    vy_n = np.clip(vy / p99, -1.0, 1.0)
    mag_n = np.clip(mag / p99, 0.0, 1.0)

    # Encode RG flow vectors seamlessly in [0, 1] centered at 0.5; B stores normalized swirl speed.
    r = 0.5 + 0.48 * vx_n
    g = 0.5 + 0.48 * vy_n
    b = 0.25 + 0.70 * mag_n

    # Border-zero soft vignette on alpha so textures.py --check passes while RGB tiles seamlessly everywhere.
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n
    v = (yy + 0.5) / n
    dx = np.minimum(u, 1.0 - u)
    dy = np.minimum(v, 1.0 - v)
    edge = _smoothstep(0.015, 0.14, dx) * _smoothstep(0.015, 0.14, dy)
    alpha = edge * (0.42 + 0.36 * mag_n)

    rgba = np.stack([r, g, b, alpha], axis=-1)
    rgba = _zero_grid_borders(rgba, grid=1, pad=4)
    return _pack_rgba_u8(rgba)


def make_sakuga_slash_erosion(size: int = 1024, seed: int = 5102) -> np.ndarray:
    """6) Crisp directional dry-brush anime smear alpha mask with calligraphic bristle striations."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n  # along slash sweep (0=tail -> 1=leading tip)
    v = (yy + 0.5) / n  # across blade width (0.5=center spine)

    # Slight sweeping saber curvature along U
    center_v = 0.50 + 0.10 * np.sin((u - 0.15) * math.pi * 1.15) - 0.04 * (u - 0.5) ** 2
    dv = v - center_v

    # Asymmetric blade width: broad razor sweep in middle, needle-sharp tip at u~0.92, feathered dry-brush tail
    width_env = np.sin(np.clip((u - 0.05) / 0.88, 0.0, 1.0) * math.pi) ** 0.72
    half_w = 0.025 + 0.23 * width_env

    # Directional high-frequency dry-brush bristle fibers stretched horizontally along U
    bristle_hi = SB.periodic_fbm(n, [(6.0, 1.0), (14.0, 0.55), (28.0, 0.25)], seed, aspect_x=5.0, aspect_y=1.0)
    # Stretch frequencies horizontally by resampling / combining high-V low-U harmonic fibers
    rng = np.random.default_rng(seed + 19)
    fiber = np.zeros((n, n), dtype=np.float64)
    for freq_v, freq_u, amp in ((14, 2, 0.42), (28, 3, 0.30), (54, 4, 0.18), (92, 6, 0.10)):
        ph = rng.uniform(0.0, 2.0 * math.pi)
        ang_w = rng.uniform(-0.18, 0.18)
        fiber += amp * np.sin(2.0 * math.pi * (freq_v * v + freq_u * u * 0.35 + ang_w * bristle_hi) + ph)
    fiber = np.clip(0.5 + 0.5 * fiber, 0.0, 1.0)

    # Razor outer leading edge (dv > 0) vs shredded dry-brush trailing wake (dv < 0)
    norm_d = np.abs(dv) / np.maximum(half_w, 1e-4)
    leading_mask = _smoothstep(1.04, 0.80, norm_d)
    trailing_cut = 0.55 + 0.55 * fiber + 0.25 * (bristle_hi - 0.5)
    trailing_mask = _smoothstep(1.12, 0.35, norm_d / np.maximum(trailing_cut, 0.25))
    blade_body = np.where(dv >= 0.0, leading_mask, trailing_mask)

    # Crisp leading crescent core + dry-brush tail breakup
    tail_taper = _smoothstep(0.04, 0.30, u + 0.16 * (fiber - 0.5))
    tip_taper = _smoothstep(0.96, 0.84, u)
    core_ridge = np.exp(-((dv - 0.22 * half_w) / np.maximum(0.24 * half_w, 0.01)) ** 2) * width_env
    alpha = np.clip((blade_body * (0.45 + 0.55 * fiber) + 0.55 * core_ridge) * tail_taper * tip_taper, 0.0, 1.0)

    # Slight crisp ink-contrast curve so anime erosion thresholds cleanly
    alpha = np.clip(_smoothstep(0.08, 0.86, alpha), 0.0, 1.0)
    lum = np.clip(0.72 + 0.28 * core_ridge + 0.14 * (fiber - 0.5), 0.0, 1.0)
    rgba = np.stack([lum, lum, lum, alpha], axis=-1)
    rgba = _zero_grid_borders(rgba, grid=1, pad=6)
    return _pack_rgba_u8(rgba)


def make_refract_ripple_normal(size: int = 1024, seed: int = 5103) -> np.ndarray:
    """7) Concentric radial shockwave refraction normal map encoded in tangent-space RGB."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    u = (xx + 0.5) / n * 2.0 - 1.0
    v = (yy + 0.5) / n * 2.0 - 1.0
    r = np.sqrt(u * u + v * v)

    # Subtle organic angular perturbation so shock ripples feel physical, not sterile math circles
    noise = SB.periodic_fbm(n, [(6.0, 1.0), (12.0, 0.5), (24.0, 0.25)], seed) - 0.5
    r_warped = r + 0.025 * noise * _smoothstep(0.08, 0.45, r)

    # Multi-harmonic shockwave heightfield: primary outer blast crest + inner capillary echoes
    ring_outer = np.exp(-((r_warped - 0.62) / 0.105) ** 2) * 1.0
    ring_mid = np.exp(-((r_warped - 0.40) / 0.085) ** 2) * 0.62
    ring_inner = np.exp(-((r_warped - 0.20) / 0.070) ** 2) * 0.36
    ripple_wave = np.sin(r_warped * 28.0) * np.exp(-((r_warped - 0.50) / 0.28) ** 2) * 0.18
    height = (ring_outer + ring_mid + ring_inner + ripple_wave) * _smoothstep(0.92, 0.72, r)
    height = gaussian_filter(height, sigma=1.2)

    # Central-difference tangent-space surface normals
    gy, gx = np.gradient(height)
    strength = 42.0
    nx = -gx * strength
    ny = -gy * strength
    nz = np.ones_like(nx)
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    nx *= inv_len
    ny *= inv_len
    nz *= inv_len

    rn = np.clip(0.5 + 0.5 * nx, 0.0, 1.0)
    gn = np.clip(0.5 + 0.5 * ny, 0.0, 1.0)
    bn = np.clip(0.5 + 0.5 * nz, 0.5, 1.0)

    # Radial alpha envelope fading cleanly to 0 at edges (mean ~ 0.40, border_alpha == 0)
    slope_mag = np.clip(np.sqrt(nx * nx + ny * ny) * 2.2, 0.0, 1.0)
    alpha = _smoothstep(0.92, 0.66, r) * (0.35 + 0.65 * np.maximum(slope_mag, ring_outer * 0.8))

    rgba = np.stack([rn, gn, bn, alpha], axis=-1)
    rgba = _zero_grid_borders(rgba, grid=1, pad=6)
    return _pack_rgba_u8(rgba)


def make_anisotropic_spark_streak(size: int = 1024, seed: int = 5104) -> np.ndarray:
    """8) Needle-sharp glowing anisotropic spark streak oriented vertically along V."""
    n = size
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    x = (xx + 0.5) / n * 2.0 - 1.0  # [-1, 1] across streak width
    y = (yy + 0.5) / n * 2.0 - 1.0  # [-1, 1] along streak length (-1=head, +1=tail)

    # Tapered spear profile: tight hot head at y=-0.35, sleek trailing filament toward y=+0.88
    length_env = _smoothstep(-0.92, -0.35, y) * _smoothstep(0.92, -0.15, y)
    width_scale = 0.022 + 0.042 * np.exp(-((y + 0.30) / 0.32) ** 2) + 0.012 * np.clip(0.5 - y, 0.0, 1.0)

    # Razor hot needle core + softer plasma bloom aura
    core = np.exp(-((x / np.maximum(width_scale * 0.55, 1e-4)) ** 2)) * (length_env ** 0.75)
    halo = np.exp(-((x / np.maximum(width_scale * 2.4, 1e-4)) ** 2)) * (length_env ** 1.25) * 0.48
    tip_flare = np.exp(-(((x / 0.09) ** 2) + (((y + 0.32) / 0.14) ** 2))) * 0.65

    # Subtle micro-noise flutter along the tail so sparks feel superheated, not plastic
    noise = SB.periodic_fbm(n, [(8.0, 1.0), (16.0, 0.5), (32.0, 0.25)], seed)
    tail_flutter = 1.0 - 0.22 * _smoothstep(-0.1, 0.75, y) * (1.0 - noise)

    intensity = np.clip((core + halo + tip_flare) * tail_flutter, 0.0, 1.0)
    alpha = np.clip(np.power(intensity, 0.85), 0.0, 1.0)

    # Pure white-hot core with subtle warm-gold halo rolloff (tints cleanly under any Swarm/Sprite color!)
    r = np.clip(0.96 + 0.04 * core, 0.0, 1.0)
    g = np.clip(0.86 + 0.14 * np.clip(core * 1.4, 0.0, 1.0), 0.0, 1.0)
    b = np.clip(0.74 + 0.26 * np.clip(core * 1.6, 0.0, 1.0), 0.0, 1.0)

    rgba = np.stack([r, g, b, alpha], axis=-1)
    rgba = _zero_grid_borders(rgba, grid=1, pad=6)
    return _pack_rgba_u8(rgba)


UTILITY_BUILDERS = {
    "flow_curl_seamless": make_flow_curl_seamless,
    "sakuga_slash_erosion": make_sakuga_slash_erosion,
    "refract_ripple_normal": make_refract_ripple_normal,
    "anisotropic_spark_streak": make_anisotropic_spark_streak,
}


# =========================================================================== REGISTRY & CONTACT SHEET


def register_textures(registry_path: str, names: list[str]) -> int:
    """Atomically register generated v5.0 textures in `assets/effects/_textures.json`."""
    reg: dict[str, Any] = {}
    if os.path.isfile(registry_path):
        with open(registry_path, encoding="utf-8") as fh:
            reg = json.load(fh)

    for key in names:
        meta = TEXTURES[key]
        existing = reg.get(key) if isinstance(reg.get(key), dict) else {}
        entry = {
            "id": existing.get("id", ""),
            "fallback": meta["fallback"],
            "grid": meta["grid"],
            "frames": meta["frames"],
            "mode": meta["mode"],
            "size": meta["size"],
            "tiling": meta["tiling"],
            "tiling_axes": meta["tiling_axes"],
            "about": meta["about"],
        }
        if "normal_file" in existing:
            entry["normal_file"] = existing["normal_file"]
        if "roughness_file" in existing:
            entry["roughness_file"] = existing["roughness_file"]
        reg[key] = entry

    os.makedirs(os.path.dirname(os.path.abspath(registry_path)), exist_ok=True)
    tmp_path = registry_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(reg, fh, indent=2)
        fh.write("\n")
    os.replace(tmp_path, registry_path)
    return len([k for k in reg if not k.startswith("_")])


def build_contact_sheet(out_dir: str, names: list[str], contact_path: str) -> str:
    """Compose a 4x2 visual inspection sheet on dark obsidian matte showing all 8 textures."""
    cols = 4
    rows = max(1, math.ceil(len(names) / cols))
    tile = 384
    pad = 18
    cap_h = 34
    w = pad + cols * (tile + pad)
    h = pad + rows * (tile + cap_h + pad)
    canvas = Image.new("RGB", (w, h), (10, 12, 18))
    draw = ImageDraw.Draw(canvas)

    for idx, key in enumerate(names):
        png_path = os.path.join(out_dir, f"{key}.png")
        if not os.path.isfile(png_path):
            continue
        r, c = divmod(idx, cols)
        x0 = pad + c * (tile + pad)
        y0 = pad + r * (tile + cap_h + pad)
        with Image.open(png_path) as im:
            rgba = im.convert("RGBA").resize((tile, tile), Image.Resampling.LANCZOS)
        # Composite over dark obsidian checker to show alpha clearly
        bg = Image.new("RGBA", (tile, tile), (16, 19, 28, 255))
        comp = Image.alpha_composite(bg, rgba).convert("RGB")
        canvas.paste(comp, (x0, y0))
        draw.rectangle([x0, y0, x0 + tile - 1, y0 + tile - 1], outline=(48, 56, 74), width=1)
        grid = TEXTURES[key]["grid"]
        tag = f"{key} ({'8x8 GPU' if grid == 8 else '1024 UTIL'})"
        draw.text((x0 + 4, y0 + tile + 8), tag, fill=(230, 236, 248))

    os.makedirs(os.path.dirname(os.path.abspath(contact_path)), exist_ok=True)
    canvas.save(contact_path, format="PNG")
    return contact_path.replace("\\", "/")


def bake_all(
    names: list[str] | None = None,
    out_dir: str = DEFAULT_OUT,
    registry_path: str | None = DEFAULT_REGISTRY,
    res_scale: float = 1.0,
    contact_path: str | None = None,
) -> dict[str, Any]:
    """Bake selected (or all 8) v5.0 volumetric flipbooks & utility maps, validate, and register."""
    targets = list(names) if names else list(TEXTURES.keys())
    unknown = [n for n in targets if n not in TEXTURES]
    if unknown:
        return {"schema": 1, "status": "fail", "summary": f"unknown texture(s): {', '.join(unknown)}"}

    os.makedirs(out_dir, exist_ok=True)
    results: list[dict[str, Any]] = []
    failed: list[str] = []

    for key in targets:
        meta = TEXTURES[key]
        out_png = os.path.join(out_dir, f"{key}.png")
        extra: dict[str, Any] = {}
        if meta["kind"] == "volumetric":
            rgba_u8, extra = bake_volumetric_flipbook(key, res_scale=res_scale)
        else:
            rgba_u8 = UTILITY_BUILDERS[key](size=1024)

        Image.fromarray(rgba_u8, "RGBA").save(out_png, format="PNG")

        # Validate both grid=1 (`textures.py --check`) and native grid (`grid=8` for flipbooks)
        checks_g1 = TX.check(out_png, grid=1)
        checks_native = TX.check(out_png, grid=int(meta["grid"])) if int(meta["grid"]) > 1 else checks_g1
        bad = [c["name"] for c in checks_g1 if not c["ok"]] + [
            f"grid{meta['grid']}:{c['name']}" for c in checks_native if not c["ok"]
        ]
        ok = len(bad) == 0
        if not ok:
            failed.append(f"{key} ({', '.join(bad)})")

        a = rgba_u8[..., 3].astype(np.float64) / 255.0
        results.append({
            "name": key,
            "file": out_png.replace("\\", "/"),
            "grid": meta["grid"],
            "size": [int(rgba_u8.shape[1]), int(rgba_u8.shape[0])],
            "alpha_max": round(float(a.max()), 3),
            "alpha_mean": round(float(a.mean()), 3),
            "border_alpha_max": round(float(_max_grid_border_alpha(rgba_u8, grid=int(meta["grid"]))), 4),
            "ok": ok,
            "failed_checks": bad,
            **extra,
        })

    reg_count = None
    if registry_path:
        reg_count = register_textures(registry_path, targets)

    contact_out = build_contact_sheet(out_dir, targets, contact_path) if contact_path else None
    all_ok = len(failed) == 0
    return {
        "schema": 1,
        "status": "pass" if all_ok else "fail",
        "summary": (
            f"v5_volumetrics: baked & verified {len(results)}/{len(targets)} textures on {GS.DEV}"
            + (f" (registry={reg_count})" if reg_count is not None else "")
            if all_ok
            else f"v5_volumetrics: {len(failed)} failed — {'; '.join(failed)}"
        ),
        "device": GS.DEV,
        "registry_total": reg_count,
        "contact_sheet": contact_out,
        "textures": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="v5_volumetrics.py", description="Parallax VFX v5.0 RTX CUDA volumetric & utility map baker.")
    parser.add_argument("names", nargs="*", help="Optional subset of texture names to bake (default: all 8)")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output textures directory (default: build/textures)")
    parser.add_argument("--registry", default=DEFAULT_REGISTRY, help="Registry JSON path (default: assets/effects/_textures.json)")
    parser.add_argument("--no-register", action="store_true", help="Skip updating _textures.json")
    parser.add_argument("--res-scale", type=float, default=1.0, help="Fluid grid resolution scale (default: 1.0 = 160x160x192)")
    parser.add_argument("--contact", default=None, help="Optional contact sheet PNG path for visual inspection")
    ns = parser.parse_args(argv)

    res = bake_all(
        names=ns.names or None,
        out_dir=ns.out,
        registry_path=None if ns.no_register else ns.registry,
        res_scale=ns.res_scale,
        contact_path=ns.contact,
    )
    print(json.dumps(res))
    return 0 if res.get("status") == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
