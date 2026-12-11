"""relight.py — unified screen-wide material & lighting harmonizer (Parallax UI v9, Pillar 3).

Extracts albedo/roughness/metalness + surface normals using Marigold IID + MoGe-2 when available,
or a fast, studio-grade analytic Sobel/Bevel normal + Retinex albedo delighter/relighter (--backend analytic),
and relights every piece on a screen (or a single --piece) under ONE shared directional key light,
subtle Fresnel rim light, harmonized ambient tint, and micro-grain.

    python kit/ui/relight.py <Screen> [--identities assets/ui/identities] [--specs assets/ui] \\
        [--art assets/ui/art] [--light-angle -45] [--elevation 45] [--rim-color #hex] \\
        [--grain 0.04] [--backend auto|marigold|analytic] [--out <dir>]

    python kit/ui/relight.py --piece <identity>/<piece> [--art assets/ui/art] \\
        [--light-angle -45] [--elevation 45] [--rim-color #hex] [--grain 0.04] \\
        [--backend auto|marigold|analytic] [--out <dir>]

Light-angle convention (screen coordinates: +x right, +y down, +z toward viewer):
  - 0 deg    = top (12 o'clock)
  - -45 deg  = top-left (classic studio UI key light)
  - +45 deg  = top-right
  - +135 deg = bottom-right
  - -135 deg = bottom-left
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from PIL import Image
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
ROOT = os.path.dirname(KIT)


def cache_root() -> str:
    return os.environ.get("ROBLOX_KIT_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit")


def models_root(override: Optional[str] = None) -> str:
    if override:
        return override
    return os.environ.get("KIT_MODELS") or os.path.join(cache_root(), "models")


def env_python(env_name: str) -> str:
    base = os.path.join(cache_root(), "envs", env_name)
    cand = os.path.join(base, "Scripts", "python.exe") if os.name == "nt" else os.path.join(base, "bin", "python")
    return cand if os.path.isfile(cand) else sys.executable


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hex_to_rgb01(color: Optional[str], default: Tuple[float, float, float]) -> np.ndarray:
    if not isinstance(color, str):
        return np.array(default, dtype=np.float32)
    s = color.strip()
    if s.startswith("#"):
        h = s[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) == 6:
            try:
                return np.array([int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0], dtype=np.float32)
            except ValueError:
                pass
    return np.array(default, dtype=np.float32)


def rgb01_to_hex(rgb: np.ndarray) -> str:
    c = np.clip(np.round(np.asarray(rgb, dtype=np.float32) * 255.0), 0, 255).astype(int)
    return f"#{c[0]:02x}{c[1]:02x}{c[2]:02x}"


def light_vector(angle_deg: float, elevation_deg: float) -> np.ndarray:
    """Unit 3D light direction in image coordinates (+x right, +y down, +z viewer).

    angle_deg: azimuth clockwise from top (0 = top, -45 = top-left, +45 = top-right, +135 = bottom-right).
    elevation_deg: angle above the UI plane (0..90).
    """
    az = math.radians(float(angle_deg))
    el = math.radians(float(np.clip(elevation_deg, 5.0, 89.0)))
    lx = math.sin(az) * math.cos(el)
    ly = -math.cos(az) * math.cos(el)
    lz = math.sin(el)
    v = np.array([lx, ly, lz], dtype=np.float32)
    return v / max(float(np.linalg.norm(v)), 1e-8)


def angular_diff_deg(a: float, b: float) -> float:
    """Smallest signed angular difference a - b in (-180, 180]."""
    d = (float(a) - float(b) + 180.0) % 360.0 - 180.0
    return 180.0 if d == -180.0 else d


def circular_std_deg(angles_deg: Sequence[float]) -> float:
    """Circular standard deviation in degrees for a list of azimuth angles."""
    if len(angles_deg) <= 1:
        return 0.0
    rad = np.radians(np.asarray(angles_deg, dtype=np.float64))
    R = float(np.hypot(np.mean(np.cos(rad)), np.mean(np.sin(rad))))
    R = min(max(R, 1e-8), 1.0)
    return float(np.degrees(math.sqrt(max(0.0, -2.0 * math.log(R)))))


def _dilate_into_transparent(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Fill transparent exterior pixels with nearest foreground RGB to prevent edge-halo artifacts in filters."""
    fg = alpha > 8
    if fg.all() or not fg.any():
        return rgb.copy()
    _dist, indices = ndimage.distance_transform_edt(~fg, return_indices=True)
    return rgb[indices[0], indices[1]]


def estimate_analytic_normals(
    rgb01: np.ndarray,
    alpha_u8: np.ndarray,
    bevel_strength: float = 1.65,
    detail_strength: float = 0.75,
) -> np.ndarray:
    """Synthesize physically plausible unit surface normals (H, W, 3) from silhouette bevel + luminance relief."""
    H, W = alpha_u8.shape
    fg = alpha_u8 > 16
    filled = _dilate_into_transparent(rgb01, alpha_u8)
    lum = (0.2126 * filled[..., 0] + 0.7152 * filled[..., 1] + 0.0722 * filled[..., 2]).astype(np.float32)

    # 1. Smooth silhouette bevel height via Euclidean distance transform
    if fg.all():
        pad = np.pad(fg, 1, mode="constant", constant_values=False)
        dist = ndimage.distance_transform_edt(pad)[1:-1, 1:-1].astype(np.float32)
    else:
        dist = ndimage.distance_transform_edt(fg).astype(np.float32)

    bevel_r = max(6.0, min(H, W) * 0.14)
    h_bevel = 1.0 - np.exp(-dist / bevel_r)
    h_bevel = cv2.GaussianBlur(h_bevel, (0, 0), sigmaX=max(1.0, bevel_r * 0.12))

    # 2. Micro-relief detail from luminance (bilateral-smoothed + fine detail)
    lum_smooth = cv2.GaussianBlur(lum, (0, 0), sigmaX=1.4)
    # High-pass relief avoids confusing baked global shading gradients with shape height
    lum_low = cv2.GaussianBlur(lum, (0, 0), sigmaX=max(5.0, min(H, W) * 0.08))
    h_detail = np.clip(0.5 + (lum_smooth - lum_low) * 1.4, 0.0, 1.0)

    # Sobel gradients in image coordinates (+x right, +y down)
    bx = cv2.Sobel(h_bevel, cv2.CV_32F, 1, 0, ksize=3) * 0.25
    by = cv2.Sobel(h_bevel, cv2.CV_32F, 0, 1, ksize=3) * 0.25
    dx = cv2.Sobel(h_detail, cv2.CV_32F, 1, 0, ksize=3) * 0.25
    dy = cv2.Sobel(h_detail, cv2.CV_32F, 0, 1, ksize=3) * 0.25

    # Normalize bevel gradient scale so any resolution produces consistent bevel slope
    b_scale = float(np.percentile(np.hypot(bx[fg], by[fg]), 92)) if fg.any() else 1.0
    if b_scale > 1e-5:
        bx = bx / b_scale * 0.65
        by = by / b_scale * 0.65

    gx = bx * bevel_strength + dx * detail_strength
    gy = by * bevel_strength + dy * detail_strength

    nx = -gx
    ny = -gy
    nz = np.ones((H, W), dtype=np.float32)
    norm = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-8
    return np.stack([nx / norm, ny / norm, nz / norm], axis=-1).astype(np.float32)


def estimate_light_angle(
    rgb01: np.ndarray,
    alpha_u8: np.ndarray,
    normals: np.ndarray,
) -> Dict[str, Any]:
    """Fit Lambertian directional shading Y ≈ a*Nx + b*Ny + c*Nz + d to estimate key-light azimuth."""
    fg = alpha_u8 > 128
    lum = (0.2126 * rgb01[..., 0] + 0.7152 * rgb01[..., 1] + 0.0722 * rgb01[..., 2]).astype(np.float64)
    nx = normals[..., 0].astype(np.float64)
    ny = normals[..., 1].astype(np.float64)
    nz = normals[..., 2].astype(np.float64)
    slope = np.hypot(nx, ny)
    sel = fg & (slope > 0.06)
    if int(sel.sum()) < 24:
        sel = fg
    if int(sel.sum()) < 8:
        return {"angle_deg": 0.0, "strength": 0.0, "coeffs": [0.0, 0.0, 0.0, 0.5]}

    # Weight by normal slope so bevel/relief slopes drive direction estimation cleanly
    w = np.sqrt(np.maximum(slope[sel], 0.05))
    X = np.stack([nx[sel], ny[sel], nz[sel], np.ones(int(sel.sum()), dtype=np.float64)], axis=1)
    y = lum[sel]
    Xw = X * w[:, None]
    yw = y * w
    # Slight ridge on nz/intercept keeps a, b well-conditioned even on nearly flat plates
    reg = np.diag([1e-4, 1e-4, 1e-2, 1e-4])
    try:
        beta = np.linalg.solve(Xw.T @ Xw + reg, Xw.T @ yw)
    except np.linalg.LinAlgError:
        beta = np.array([0.0, 0.0, 0.0, float(np.mean(y))])

    a, b, c, d = [float(v) for v in beta]
    strength = float(math.hypot(a, b))
    # Inverse of light_vector: lx = sin(az)*cos(el), ly = -cos(az)*cos(el) -> az = atan2(a, -b)
    angle = float(math.degrees(math.atan2(a, -b))) if strength > 1e-5 else 0.0
    return {
        "angle_deg": round(angle, 2),
        "strength": round(strength, 4),
        "coeffs": [round(a, 4), round(b, 4), round(c, 4), round(d, 4)],
    }


def extract_analytic_intrinsics(
    rgb01: np.ndarray,
    alpha_u8: np.ndarray,
    normals: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Delight image into (albedo, roughness, metalness) via normalized Retinex + directional shading removal."""
    fg = alpha_u8 > 16
    filled = _dilate_into_transparent(rgb01, alpha_u8)
    lum = (0.2126 * filled[..., 0] + 0.7152 * filled[..., 1] + 0.0722 * filled[..., 2]).astype(np.float32)

    # 1. Remove estimated existing directional shading component along surface normals
    est = estimate_light_angle(rgb01, alpha_u8, normals)
    a, b, _c, _d = est["coeffs"]
    if est["strength"] > 0.015:
        mean_lum = float(np.mean(lum[fg])) if fg.any() else 0.5
        dir_shade = a * normals[..., 0] + b * normals[..., 1]
        # Normalized multiplicative illumination estimate centered at 1.0
        illum_dir = np.clip(1.0 + dir_shade / max(mean_lum, 0.15), 0.35, 2.2)
    else:
        illum_dir = np.ones_like(lum, dtype=np.float32)

    # 2. Multi-scale normalized convolution Retinex to flatten broad uneven lighting
    H, W = lum.shape
    sigma = max(8.0, min(H, W) * 0.16)
    lum_after_dir = lum / illum_dir
    fg_f = fg.astype(np.float32)
    num = cv2.GaussianBlur(lum_after_dir * fg_f, (0, 0), sigmaX=sigma)
    den = cv2.GaussianBlur(fg_f, (0, 0), sigmaX=sigma)
    local_mean = num / np.maximum(den, 1e-4)
    global_mean = float(np.mean(lum_after_dir[fg])) if fg.any() else 0.5
    illum_retinex = np.clip(local_mean / max(global_mean, 0.08), 0.55, 1.8)

    # Combine directional delighting (strong) + soft Retinex flattening (moderate) to keep material contrast
    total_illum = illum_dir * (0.55 + 0.45 * illum_retinex)
    albedo = np.clip(filled / np.maximum(total_illum[..., None], 0.25), 0.0, 1.0).astype(np.float32)

    # 3. Analytic roughness & metalness maps
    # Smooth high-contrast specular patches -> lower roughness; matte flat patches -> higher roughness
    gx = cv2.Sobel(lum, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(lum, cv2.CV_32F, 0, 1, ksize=3)
    local_var = cv2.GaussianBlur(np.hypot(gx, gy), (0, 0), sigmaX=3.0)
    sat = (np.max(filled, axis=-1) - np.min(filled, axis=-1)) / np.maximum(np.max(filled, axis=-1), 1e-4)
    roughness = np.clip(0.58 - 0.22 * np.clip(local_var * 2.5, 0.0, 1.0) + 0.15 * sat, 0.22, 0.85).astype(np.float32)
    metalness = np.clip((1.0 - roughness) * 0.45 * (1.0 - 0.5 * sat), 0.05, 0.65).astype(np.float32)
    return albedo, roughness, metalness


def _has_marigold_and_moge(mroot: str) -> Tuple[bool, List[str]]:
    needed = ["marigold-iid-appearance", "moge-2-vitl-normal"]
    missing = []
    for name in needed:
        folder = os.path.join(mroot, name)
        if not os.path.isdir(folder):
            missing.append(name)
            continue
        ok = any(
            os.path.isfile(os.path.join(folder, f))
            for f in ("model_index.json", "model.pt", "model.safetensors")
        )
        if not ok:
            missing.append(name)
    return len(missing) == 0, missing


def _cuda_available() -> bool:
    if os.environ.get("KIT_FORCE_CPU") == "1":
        return False
    try:
        import torch  # noqa: PLC0415

        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        return False


def _extract_marigold_moge(
    src_path: str,
    rgba_u8: np.ndarray,
    models_dir: Optional[str] = None,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Run Marigold IID (albedo/rough/metal) + MoGe-2 (normals) via trellis2 env."""
    H, W = rgba_u8.shape[:2]
    mroot = models_root(models_dir)
    tmp_dir = tempfile.mkdtemp(prefix="kit_ui_relight_mm_")
    try:
        albedo_npz = os.path.join(tmp_dir, "albedo.npz")
        normal_npy = os.path.join(tmp_dir, "normals.npy")
        vision2 = os.path.join(KIT, "gen", "vision2.py")
        py = env_python("trellis2")
        env = os.environ.copy()
        env["KIT_MODELS"] = mroot

        # 1. Marigold IID albedo/roughness/metalness via vision2.py albedo
        r1 = subprocess.run(
            [py, vision2, "albedo", src_path, "-o", albedo_npz, "--ensemble", "1", "--res", "768"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if r1.returncode != 0 or not os.path.isfile(albedo_npz):
            raise RuntimeError(f"Marigold IID failed: {(r1.stdout or '')[-250:]} {(r1.stderr or '')[-250:]}")

        # 2. MoGe-2 surface normals
        moge_script = os.path.join(tmp_dir, "_moge_normals.py")
        with open(moge_script, "w", encoding="utf-8") as fh:
            fh.write(
                "import os, sys, numpy as np, torch\n"
                "from PIL import Image\n"
                "os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')\n"
                "from moge.model.v2 import MoGeModel\n"
                "rgb = np.asarray(Image.open(sys.argv[1]).convert('RGB'), dtype=np.float32) / 255.0\n"
                "moge = MoGeModel.from_pretrained(os.path.join(sys.argv[2], 'moge-2-vitl-normal', 'model.pt')).cuda()\n"
                "moge.train(False)\n"
                "with torch.no_grad():\n"
                "    out = moge.infer(torch.from_numpy(rgb).permute(2, 0, 1).cuda(), apply_mask=False)\n"
                "n = out['normal'].float().cpu().numpy()\n"
                "n /= np.linalg.norm(n, axis=2, keepdims=True) + 1e-8\n"
                "np.save(sys.argv[3], n.astype(np.float32))\n"
            )
        r2 = subprocess.run(
            [py, moge_script, src_path, mroot, normal_npy],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if r2.returncode != 0 or not os.path.isfile(normal_npy):
            raise RuntimeError(f"MoGe-2 normals failed: {(r2.stdout or '')[-250:]} {(r2.stderr or '')[-250:]}")

        ad = np.load(albedo_npz)
        albedo = ad["albedo"].astype(np.float32)
        rough = ad["rough"].astype(np.float32)
        metal = ad["metal"].astype(np.float32)
        normals = np.load(normal_npy).astype(np.float32)

        if albedo.shape[:2] != (H, W):
            albedo = cv2.resize(albedo, (W, H), interpolation=cv2.INTER_LINEAR)
            rough = cv2.resize(rough, (W, H), interpolation=cv2.INTER_LINEAR)
            metal = cv2.resize(metal, (W, H), interpolation=cv2.INTER_LINEAR)
        if normals.shape[:2] != (H, W):
            normals = cv2.resize(normals, (W, H), interpolation=cv2.INTER_LINEAR)
            normals /= np.linalg.norm(normals, axis=-1, keepdims=True) + 1e-8

        # Convert MoGe camera-space normals (x right, y up, z toward camera) -> image-space (+y down, +z viewer)
        normals_img = np.stack([normals[..., 0], -normals[..., 1], np.abs(normals[..., 2])], axis=-1)
        normals_img /= np.linalg.norm(normals_img, axis=-1, keepdims=True) + 1e-8
        return albedo, rough, metal, normals_img.astype(np.float32)
    finally:
        import shutil

        shutil.rmtree(tmp_dir, ignore_errors=True)


def relight_rgba(
    rgba_u8: np.ndarray,
    light_angle: float = -45.0,
    elevation: float = 45.0,
    rim_color: Optional[str] = "#d6e6ff",
    ambient_color: Optional[str] = "#2a3142",
    key_color: Optional[str] = "#fff6e8",
    grain: float = 0.04,
    strength: float = 0.72,
    seed: int = 17,
    precomputed: Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = None,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Relight an RGBA uint8 image under one shared directional key/rim/ambient rig + micro-grain.

    Preserves the input alpha channel bit-for-bit. Returns (relit_rgba_u8, metrics_dict).
    """
    H, W = rgba_u8.shape[:2]
    rgb01 = rgba_u8[..., :3].astype(np.float32) / 255.0
    alpha_u8 = rgba_u8[..., 3].copy()
    fg = alpha_u8 > 8

    if precomputed is not None:
        albedo, roughness, metalness, normals = precomputed
    else:
        normals = estimate_analytic_normals(rgb01, alpha_u8)
        albedo, roughness, metalness = extract_analytic_intrinsics(rgb01, alpha_u8, normals)

    before_est = estimate_light_angle(rgb01, alpha_u8, normals)

    L = light_vector(light_angle, elevation)
    V = np.array([0.0, 0.0, 1.0], dtype=np.float32)
    Half = L + V
    Half /= max(float(np.linalg.norm(Half)), 1e-8)

    key_rgb = hex_to_rgb01(key_color, (1.0, 0.965, 0.91))
    rim_rgb = hex_to_rgb01(rim_color, (0.84, 0.90, 1.0))
    amb_rgb = hex_to_rgb01(ambient_color, (0.18, 0.21, 0.28))
    # Keep ambient tint gentle so dark identity bg tokens don't crush shadows
    amb_tint = 0.65 * np.array([1.0, 1.0, 1.0], dtype=np.float32) + 0.35 * (amb_rgb / max(float(np.max(amb_rgb)), 0.15))

    ndotl_raw = normals[..., 0] * L[0] + normals[..., 1] * L[1] + normals[..., 2] * L[2]
    ndotl = np.clip(ndotl_raw, 0.0, 1.0)
    # Half-Lambert wrap blended with crisp Lambert for tactile UI readability
    wrap_diffuse = 0.72 * ndotl + 0.28 * np.clip(0.5 * ndotl_raw + 0.5, 0.0, 1.0)

    # Blinn-Phong specular catch-light modulated by roughness & metalness
    ndoth = np.clip(normals[..., 0] * Half[0] + normals[..., 1] * Half[1] + normals[..., 2] * Half[2], 0.0, 1.0)
    shininess = np.clip(8.0 + (1.0 - roughness) * 44.0, 8.0, 64.0)
    spec_intensity = np.power(ndoth, shininess) * (0.14 + 0.36 * (1.0 - roughness))
    spec_tint = (1.0 - metalness[..., None]) * key_rgb[None, None, :] + metalness[..., None] * albedo
    spec = spec_intensity[..., None] * spec_tint

    # Grazing Fresnel rim light biased toward silhouette grazing angles
    nz = np.clip(normals[..., 2], 0.0, 1.0)
    fresnel = np.power(1.0 - nz, 2.0)
    # Slight directional rim bias so rim kisses the lit/top-side edge without washing out the shadow side
    rim_dir = np.clip(0.55 + 0.45 * ndotl_raw, 0.15, 1.0)
    rim = (fresnel * rim_dir * 0.28)[..., None] * rim_rgb[None, None, :]

    # Compose physically grounded lit color
    ambient_level = 0.34
    key_level = 1.02
    lit = albedo * (ambient_level * amb_tint[None, None, :] + key_level * wrap_diffuse[..., None] * key_rgb[None, None, :])
    lit = lit + spec + rim

    # Match overall mean foreground luminance softly so pieces don't blow out or collapse
    if fg.any():
        lum_in = 0.2126 * rgb01[..., 0] + 0.7152 * rgb01[..., 1] + 0.0722 * rgb01[..., 2]
        lum_out = 0.2126 * lit[..., 0] + 0.7152 * lit[..., 1] + 0.0722 * lit[..., 2]
        m_in = float(np.mean(lum_in[fg]))
        m_out = float(np.mean(lum_out[fg]))
        if m_out > 1e-4 and m_in > 1e-4:
            gain = float(np.clip(m_in / m_out, 0.72, 1.38))
            lit = lit * (0.35 + 0.65 * gain)

    # Blend between source and relit according to strength (default 0.72 gives strong alignment + retains artist intent)
    s = float(np.clip(strength, 0.0, 1.0))
    out_rgb = np.clip((1.0 - s) * rgb01 + s * lit, 0.0, 1.0)

    # Deterministic luminance micro-grain (no chroma speckle) inside foreground only
    g_amp = float(max(0.0, grain))
    if g_amp > 0.0:
        rng = np.random.default_rng(int(seed))
        noise = rng.normal(0.0, g_amp * 0.6, size=(H, W)).astype(np.float32)
        out_rgb = np.clip(out_rgb + noise[..., None], 0.0, 1.0)

    # Zero transparent RGB strictly and keep exact original alpha
    out_rgb = np.where(alpha_u8[..., None] > 0, out_rgb, 0.0)
    after_est = estimate_light_angle(out_rgb, alpha_u8, normals)

    out_u8 = np.zeros_like(rgba_u8, dtype=np.uint8)
    out_u8[..., :3] = np.clip(np.round(out_rgb * 255.0), 0, 255).astype(np.uint8)
    out_u8[..., 3] = alpha_u8

    lum_before = float(np.mean((0.2126 * rgb01[..., 0] + 0.7152 * rgb01[..., 1] + 0.0722 * rgb01[..., 2])[fg])) if fg.any() else 0.0
    lum_after = float(np.mean((0.2126 * out_rgb[..., 0] + 0.7152 * out_rgb[..., 1] + 0.0722 * out_rgb[..., 2])[fg])) if fg.any() else 0.0

    err_before = abs(angular_diff_deg(before_est["angle_deg"], light_angle))
    err_after = abs(angular_diff_deg(after_est["angle_deg"], light_angle))

    metrics = {
        "target_light_angle_deg": float(light_angle),
        "elevation_deg": float(elevation),
        "before_angle_deg": before_est["angle_deg"],
        "after_angle_deg": after_est["angle_deg"],
        "before_directional_strength": before_est["strength"],
        "after_directional_strength": after_est["strength"],
        "angle_error_before_deg": round(err_before, 2),
        "angle_error_after_deg": round(err_after, 2),
        "angle_improved": bool(err_after <= err_before + 1.0),
        "mean_luminance_before": round(lum_before, 4),
        "mean_luminance_after": round(lum_after, 4),
        "rim_color": rgb01_to_hex(rim_rgb),
        "ambient_color": rgb01_to_hex(amb_rgb),
        "key_color": rgb01_to_hex(key_rgb),
        "grain": g_amp,
        "strength": s,
    }
    return out_u8, metrics


def load_identity_lighting(identity: Optional[str], identities_dir: str) -> Dict[str, Any]:
    """Read optional lighting & palette defaults from assets/ui/identities/<identity>.json."""
    if not identity:
        return {}
    path = os.path.join(identities_dir, f"{identity}.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    lighting = data.get("lighting") if isinstance(data.get("lighting"), dict) else {}
    tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else {}
    out: Dict[str, Any] = {}
    if "angle" in lighting:
        out["light_angle"] = float(lighting["angle"])
    if "elevation" in lighting:
        out["elevation"] = float(lighting["elevation"])
    if "rim_color" in lighting:
        out["rim_color"] = lighting["rim_color"]
    elif isinstance(tokens.get("accent"), str):
        out["rim_color"] = tokens["accent"]
    if "ambient" in lighting:
        out["ambient_color"] = lighting["ambient"]
    elif isinstance(tokens.get("bg"), str):
        out["ambient_color"] = tokens["bg"]
    if "key_color" in lighting:
        out["key_color"] = lighting["key_color"]
    if "grain" in lighting:
        out["grain"] = float(lighting["grain"])
    return out


def collect_screen_pieces(spec: Dict[str, Any], art_root: str) -> List[Tuple[str, str, str]]:
    """Collect unique existing (identity, piece, png_path) referenced by a screen spec."""
    ident = spec.get("identity")
    found: List[Tuple[str, str, str]] = []
    seen = set()

    def add(idn: Optional[str], piece: Optional[str]) -> None:
        if not idn or not piece:
            return
        key = (idn, piece)
        if key in seen:
            return
        png = os.path.join(art_root, idn, f"{piece}.png")
        if os.path.isfile(png):
            seen.add(key)
            found.append((idn, piece, png))

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        for k in ("image", "art", "plate"):
            v = node.get(k)
            if isinstance(v, str) and v.startswith("art:") and "/" in v:
                idn, piece = v[4:].split("/", 1)
                add(idn, piece)
        if node.get("lettering") not in (None, False) and isinstance(node.get("text"), str) and ident:
            nm = node["lettering"].get("name") if isinstance(node["lettering"], dict) else None
            slug = nm or ("w_" + (re.sub(r"[^a-z0-9]+", "_", node["text"].lower()).strip("_")[:40] or "word"))
            add(ident, slug)
        for child in node.get("children") or []:
            walk(child)

    walk(spec.get("root"))
    # Also support explicit top-level "pieces": ["id/piece", ...] if present
    for p in spec.get("pieces") or []:
        if isinstance(p, str) and "/" in p:
            idn, piece = p.split("/", 1)
            add(idn, piece)
    return found


def relight_single_file(
    src_path: str,
    out_path: str,
    identity: str,
    piece: str,
    light_angle: float = -45.0,
    elevation: float = 45.0,
    rim_color: Optional[str] = "#d6e6ff",
    ambient_color: Optional[str] = "#2a3142",
    key_color: Optional[str] = "#fff6e8",
    grain: float = 0.04,
    strength: float = 0.72,
    backend: str = "auto",
    models_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Relight one PNG file, write output PNG + <piece>.relight.json sidecar, and return report dict."""
    t0 = time.time()
    with Image.open(src_path) as im:
        rgba = np.asarray(im.convert("RGBA"), dtype=np.uint8)
    mroot = models_root(models_dir)
    has_mm, missing_mm = _has_marigold_and_moge(mroot)

    precomputed = None
    backend_used = "analytic"
    if backend == "marigold":
        if not has_mm:
            return {
                "schema": 1,
                "status": "fail",
                "summary": f"relight: marigold backend missing cached local model(s): {', '.join(missing_mm)}",
                "next_action": f"lune run kit vision setup {' '.join(missing_mm)}   (or pass --backend analytic)",
                "missing_models": missing_mm,
            }
        try:
            precomputed = _extract_marigold_moge(src_path, rgba, models_dir=mroot)
            backend_used = "marigold"
        except Exception as exc:  # noqa: BLE001
            return {
                "schema": 1,
                "status": "fail",
                "summary": f"relight: marigold+moge backend failed: {exc}",
                "next_action": "check CUDA / model weights or pass --backend analytic",
            }
    elif backend == "auto":
        if has_mm and _cuda_available():
            try:
                precomputed = _extract_marigold_moge(src_path, rgba, models_dir=mroot)
                backend_used = "marigold"
            except Exception:  # noqa: BLE001
                precomputed = None
                backend_used = "analytic"
        else:
            backend_used = "analytic"
    elif backend != "analytic":
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"relight: unsupported backend {backend!r} (choose auto|marigold|analytic)",
            "next_action": "pass --backend auto|marigold|analytic",
        }

    # Deterministic per-piece seed derived from piece name
    piece_seed = int(hashlib.sha256(f"{identity}/{piece}".encode("utf-8")).hexdigest()[:8], 16)
    relit_u8, metrics = relight_rgba(
        rgba,
        light_angle=light_angle,
        elevation=elevation,
        rim_color=rim_color,
        ambient_color=ambient_color,
        key_color=key_color,
        grain=grain,
        strength=strength,
        seed=piece_seed,
        precomputed=precomputed,
    )

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    Image.fromarray(relit_u8, "RGBA").save(out_path)
    sidecar_path = os.path.splitext(out_path)[0] + ".relight.json"

    record = {
        "schema": 1,
        "kind": "relight",
        "identity": identity,
        "piece": piece,
        "source": src_path.replace("\\", "/"),
        "source_sha256": sha256_file(src_path),
        "out": out_path.replace("\\", "/"),
        "backend": backend_used,
        "size": [int(rgba.shape[1]), int(rgba.shape[0])],
        "seconds": round(time.time() - t0, 3),
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **metrics,
    }
    with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(record, fh, indent=1)
    record["sidecar"] = sidecar_path.replace("\\", "/")
    record["status"] = "pass"
    return record


def relight_screen_or_piece(
    screen: Optional[str] = None,
    piece_target: Optional[str] = None,
    identities_dir: str = "assets/ui/identities",
    specs_dir: str = "assets/ui",
    art_root: str = "assets/ui/art",
    light_angle: Optional[float] = None,
    elevation: Optional[float] = None,
    rim_color: Optional[str] = None,
    ambient_color: Optional[str] = None,
    key_color: Optional[str] = None,
    grain: Optional[float] = None,
    strength: float = 0.72,
    backend: str = "auto",
    out_dir: Optional[str] = None,
    models_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Programmatic entry point supporting both screen-wide harmonization and single --piece relight."""
    t0 = time.time()
    if not screen and not piece_target:
        return {
            "schema": 1,
            "status": "fail",
            "summary": "relight: provide either <Screen> or --piece <identity>/<piece>",
            "next_action": "python kit/ui/relight.py <Screen> --backend analytic   OR   --piece <id>/<piece>",
        }

    # Single-piece mode
    if piece_target:
        if "/" not in piece_target:
            return {
                "schema": 1,
                "status": "fail",
                "summary": f"relight: --piece must be <identity>/<piece> (got {piece_target!r})",
                "next_action": "python kit/ui/relight.py --piece <identity>/<piece>",
            }
        ident, piece = piece_target.split("/", 1)
        src_png = os.path.join(art_root, ident, f"{piece}.png")
        if not os.path.isfile(src_png):
            return {
                "schema": 1,
                "status": "fail",
                "summary": f"relight: piece image not found: {src_png}",
                "next_action": f"check --art or generate {ident}/{piece}.png first",
            }
        id_cfg = load_identity_lighting(ident, identities_dir)
        eff_angle = float(light_angle if light_angle is not None else id_cfg.get("light_angle", -45.0))
        eff_elev = float(elevation if elevation is not None else id_cfg.get("elevation", 45.0))
        eff_rim = rim_color if rim_color is not None else id_cfg.get("rim_color", "#d6e6ff")
        eff_amb = ambient_color if ambient_color is not None else id_cfg.get("ambient_color", "#2a3142")
        eff_key = key_color if key_color is not None else id_cfg.get("key_color", "#fff6e8")
        eff_grain = float(grain if grain is not None else id_cfg.get("grain", 0.04))

        if out_dir:
            out_png = out_dir if out_dir.lower().endswith(".png") else os.path.join(out_dir, ident, f"{piece}.png")
        else:
            out_png = src_png

        rec = relight_single_file(
            src_path=src_png,
            out_path=out_png,
            identity=ident,
            piece=piece,
            light_angle=eff_angle,
            elevation=eff_elev,
            rim_color=eff_rim,
            ambient_color=eff_amb,
            key_color=eff_key,
            grain=eff_grain,
            strength=strength,
            backend=backend,
            models_dir=models_dir,
        )
        if rec.get("status") != "pass":
            return rec
        return {
            "schema": 1,
            "status": "pass",
            "summary": (
                f"relight: {ident}/{piece}.png via {rec['backend']} -> key {eff_angle:.0f}deg "
                f"(angle {rec['before_angle_deg']:.1f}deg -> {rec['after_angle_deg']:.1f}deg, "
                f"err {rec['angle_error_before_deg']:.1f}deg -> {rec['angle_error_after_deg']:.1f}deg; "
                f"{rec['seconds']:.2f}s)"
            ),
            "next_action": f"LOOK at {rec['out']} and compare against other pieces on the screen",
            **rec,
        }

    # Screen-wide mode
    assert screen is not None
    spec_path = screen if os.path.isfile(screen) else os.path.join(specs_dir, f"{screen}.json")
    if not os.path.isfile(spec_path):
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"relight: screen spec not found: {spec_path}",
            "next_action": f"pass a screen name in {specs_dir} or use --piece <id>/<piece>",
        }
    with open(spec_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    screen_name = os.path.splitext(os.path.basename(spec_path))[0]
    ident = spec.get("identity")
    id_cfg = load_identity_lighting(ident, identities_dir)

    eff_angle = float(light_angle if light_angle is not None else id_cfg.get("light_angle", -45.0))
    eff_elev = float(elevation if elevation is not None else id_cfg.get("elevation", 45.0))
    eff_rim = rim_color if rim_color is not None else id_cfg.get("rim_color", "#d6e6ff")
    eff_amb = ambient_color if ambient_color is not None else id_cfg.get("ambient_color", "#2a3142")
    eff_key = key_color if key_color is not None else id_cfg.get("key_color", "#fff6e8")
    eff_grain = float(grain if grain is not None else id_cfg.get("grain", 0.04))

    pieces = collect_screen_pieces(spec, art_root)
    if not pieces:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"relight: screen '{screen_name}' has no existing art PNGs under {art_root}",
            "next_action": "check --art path or generate the screen's art pieces first",
        }

    records: List[Dict[str, Any]] = []
    for pid, pname, src_png in pieces:
        out_png = os.path.join(out_dir, pid, f"{pname}.png") if out_dir else src_png
        rec = relight_single_file(
            src_path=src_png,
            out_path=out_png,
            identity=pid,
            piece=pname,
            light_angle=eff_angle,
            elevation=eff_elev,
            rim_color=eff_rim,
            ambient_color=eff_amb,
            key_color=eff_key,
            grain=eff_grain,
            strength=strength,
            backend=backend,
            models_dir=models_dir,
        )
        if rec.get("status") != "pass":
            return rec
        records.append(rec)

    before_angles = [r["before_angle_deg"] for r in records]
    after_angles = [r["after_angle_deg"] for r in records]
    before_mean_err = float(np.mean([r["angle_error_before_deg"] for r in records]))
    after_mean_err = float(np.mean([r["angle_error_after_deg"] for r in records]))
    before_std = circular_std_deg(before_angles)
    after_std = circular_std_deg(after_angles)

    coherence = {
        "piece_count": len(records),
        "target_light_angle_deg": eff_angle,
        "before_mean_error_deg": round(before_mean_err, 2),
        "after_mean_error_deg": round(after_mean_err, 2),
        "before_angle_std_deg": round(before_std, 2),
        "after_angle_std_deg": round(after_std, 2),
        "improved": bool(after_mean_err <= before_mean_err + 1.0),
    }

    report_dir = out_dir if out_dir else os.path.join(ROOT, "build", "ui")
    os.makedirs(report_dir, exist_ok=True)
    report_path = os.path.join(report_dir, f"{screen_name}.relight.json")
    report = {
        "schema": 1,
        "kind": "relight_screen",
        "screen": screen_name,
        "identity": ident,
        "backend": records[0]["backend"],
        "target_light_angle_deg": eff_angle,
        "elevation_deg": eff_elev,
        "rim_color": eff_rim,
        "ambient_color": eff_amb,
        "key_color": eff_key,
        "grain": eff_grain,
        "strength": strength,
        "coherence": coherence,
        "pieces": records,
        "seconds": round(time.time() - t0, 3),
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, indent=1)

    return {
        "schema": 1,
        "status": "pass",
        "summary": (
            f"relight {screen_name}: harmonized {len(records)} piece(s) to {eff_angle:.0f}deg via {records[0]['backend']} "
            f"(mean err {coherence['before_mean_error_deg']:.1f}deg -> {coherence['after_mean_error_deg']:.1f}deg, "
            f"spread {coherence['before_angle_std_deg']:.1f}deg -> {coherence['after_angle_std_deg']:.1f}deg; "
            f"{report['seconds']:.2f}s)"
        ),
        "next_action": f"inspect {report_path.replace(os.sep, '/')} and re-run kit ui preview {screen_name}",
        "report": report_path.replace("\\", "/"),
        "backend": records[0]["backend"],
        "coherence": coherence,
        "pieces": [{"piece": f"{r['identity']}/{r['piece']}", "out": r["out"],
                    "before_angle_deg": r["before_angle_deg"], "after_angle_deg": r["after_angle_deg"]}
                   for r in records],
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Unified screen-wide material & lighting harmonizer (Parallax UI v9, Pillar 3)."
    )
    ap.add_argument("screen", nargs="?", default=None, help="Screen name in --specs (omit when using --piece)")
    ap.add_argument("--piece", default=None, help="Single piece target <identity>/<piece>")
    ap.add_argument("--identities", default="assets/ui/identities", help="Identity JSON directory")
    ap.add_argument("--specs", default="assets/ui", help="Screen specs directory")
    ap.add_argument("--art", default="assets/ui/art", help="Art assets directory")
    ap.add_argument("--light-angle", type=float, default=None, help="Key light azimuth in degrees (default: identity or -45)")
    ap.add_argument("--elevation", type=float, default=None, help="Key light elevation in degrees (default: identity or 45)")
    ap.add_argument("--rim-color", default=None, help="Rim light hex color (default: identity accent or #d6e6ff)")
    ap.add_argument("--ambient-color", default=None, help="Ambient tint hex color")
    ap.add_argument("--key-color", default=None, help="Key light hex color (default: #fff6e8)")
    ap.add_argument("--grain", type=float, default=None, help="Micro-grain strength (default: 0.04)")
    ap.add_argument("--strength", type=float, default=0.72, help="Relight blend strength 0..1 (default: 0.72)")
    ap.add_argument(
        "--backend",
        default="auto",
        choices=["auto", "marigold", "analytic"],
        help="Intrinsic decomposition backend (default: auto)",
    )
    ap.add_argument("--out", default=None, help="Output directory (or PNG path for --piece)")
    ap.add_argument("--models-dir", default=None, help="Override local Tier 4 models cache directory")
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = build_parser()
    a = ap.parse_args(argv)
    res = relight_screen_or_piece(
        screen=a.screen,
        piece_target=a.piece,
        identities_dir=a.identities,
        specs_dir=a.specs,
        art_root=a.art,
        light_angle=a.light_angle,
        elevation=a.elevation,
        rim_color=a.rim_color,
        ambient_color=a.ambient_color,
        key_color=a.key_color,
        grain=a.grain,
        strength=a.strength,
        backend=a.backend,
        out_dir=a.out,
        models_dir=a.models_dir,
    )
    print(json.dumps(res), flush=True)
    return 0 if res.get("status") == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
