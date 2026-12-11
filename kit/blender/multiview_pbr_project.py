"""multiview_pbr_project.py — Tier 0-1 CPU Multi-View Conditioning & UV PBR Projection Pipeline.

Works 100% locally on Tier 0-1 Windows/Linux CPUs with ZERO mandatory GPU or cloud
dependencies — either with hand-painted/concept PNG sheets OR with optional Colab GPU
ControlNet/FLUX/SDXL paint-overs aligned pixel-for-pixel to Parallax's quad game meshes.

Pure-NumPy API (zero Blender or GPU dependencies):
  - ``DEFAULT_PROJECTION_VIEWS`` (4 canonical views: front, right, back, left)
  - ``OPTIONAL_PROJECTION_VIEWS`` / ``ALL_PROJECTION_VIEWS`` (adds ``top_34``)
  - ``build_ortho_camera_spec(name, center, extents, direction, up, res=512, pad=1.12)``
  - ``project_multiview_to_uv_numpy(verts, faces, face_uvs, face_normals, view_images, view_cameras, tex_res=512, feather_power=3.0)``
  - ``harmonize_projected_pbr_maps(proj_albedo, confidence, baked_channels, preset='anodized_gunmetal', blend_smart_pbr=0.35, wear=0.30, grime=0.25, seed=0)``

Blender 5.2+ API:
  - ``render_conditioning_views(objs, out_dir, res=512, views=None)``
  - ``project_multiview_to_pbr(obj, view_images_map, cameras_meta, out_dir, tex_res=512, preset='anodized_gunmetal', blend_smart_pbr=0.35, engine='all')``
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.dirname(_HERE)
_CORE_DIR = os.path.join(_KIT_DIR, "core")
for _p in (_HERE, _CORE_DIR):
    if _p not in sys.path and os.path.isdir(_p):
        sys.path.insert(0, _p)

import pbr_smart_materials as PSM  # noqa: E402

try:
    import trim_pipeline as TP  # noqa: E402
except ImportError:  # pragma: no cover
    TP = None

try:
    import bpy  # type: ignore
    import mathutils  # type: ignore
except ImportError:  # pragma: no cover - pure-Python mode
    bpy = None
    mathutils = None


# ---------------------------------------------------------------------------
# Canonical Orthographic / 3/4 Multi-View Camera Definitions
# ---------------------------------------------------------------------------

# ``direction`` is the unit vector from subject center toward the camera position
# (i.e. camera looks along ``-direction``).
DEFAULT_PROJECTION_VIEWS: dict[str, dict[str, Any]] = {
    "front": {
        "direction": (0.0, -1.0, 0.0),
        "up": (0.0, 0.0, 1.0),
        "label": "Front Orthographic (-Y -> +Y)",
    },
    "right": {
        "direction": (1.0, 0.0, 0.0),
        "up": (0.0, 0.0, 1.0),
        "label": "Right Orthographic (+X -> -X)",
    },
    "back": {
        "direction": (0.0, 1.0, 0.0),
        "up": (0.0, 0.0, 1.0),
        "label": "Back Orthographic (+Y -> -Y)",
    },
    "left": {
        "direction": (-1.0, 0.0, 0.0),
        "up": (0.0, 0.0, 1.0),
        "label": "Left Orthographic (-X -> +X)",
    },
}

OPTIONAL_PROJECTION_VIEWS: dict[str, dict[str, Any]] = {
    "top_34": {
        "direction": (0.52, -0.52, 0.68),
        "up": (0.0, 0.0, 1.0),
        "label": "Top Three-Quarter Orthographic",
    },
}

ALL_PROJECTION_VIEWS: dict[str, dict[str, Any]] = {
    **DEFAULT_PROJECTION_VIEWS,
    **OPTIONAL_PROJECTION_VIEWS,
}


# ---------------------------------------------------------------------------
# Pure-NumPy Camera Math & Image Helpers
# ---------------------------------------------------------------------------

def _normalize_vec3(v: Any, fallback: tuple[float, float, float] = (0.0, 0.0, 1.0)) -> np.ndarray:
    arr = np.asarray(v, dtype=np.float64).reshape(3)
    n = float(np.linalg.norm(arr))
    if n < 1e-12:
        return np.asarray(fallback, dtype=np.float64)
    return arr / n


def build_ortho_camera_spec(
    name: str,
    center: Any,
    extents: Any,
    direction: Any,
    up: Any = (0.0, 0.0, 1.0),
    *,
    res: int = 512,
    pad: float = 1.12,
) -> dict[str, Any]:
    """Compute exact right-handed orthographic camera matrices & bounds for a bounding box.

    Matches Blender's orthographic camera conventions identically:
      - Camera ``+X`` = screen right
      - Camera ``+Y`` = screen up
      - Camera ``-Z`` = view direction (from camera toward target)
    """
    c = np.asarray(center, dtype=np.float64).reshape(3)
    ext = np.maximum(np.asarray(extents, dtype=np.float64).reshape(3), 1e-4)
    cam_z = _normalize_vec3(direction, (0.0, -1.0, 0.0))  # from center toward camera
    view_dir = -cam_z  # camera looks along -Z toward target

    up_ref = _normalize_vec3(up, (0.0, 0.0, 1.0))
    if abs(float(np.dot(view_dir, up_ref))) > 0.999:
        up_ref = np.array([0.0, 1.0, 0.0], dtype=np.float64)

    right = _normalize_vec3(np.cross(view_dir, up_ref), (1.0, 0.0, 0.0))
    cam_up = _normalize_vec3(np.cross(cam_z, right), (0.0, 0.0, 1.0))

    # Project the 8 bounding-box corners onto camera basis to find exact spans
    half = 0.5 * ext
    signs = np.array(
        [
            [-1, -1, -1],
            [-1, -1, 1],
            [-1, 1, -1],
            [-1, 1, 1],
            [1, -1, -1],
            [1, -1, 1],
            [1, 1, -1],
            [1, 1, 1],
        ],
        dtype=np.float64,
    )
    corners = signs * half[None, :]
    r_proj = corners @ right
    u_proj = corners @ cam_up
    d_proj = corners @ view_dir

    w_span = max(float(r_proj.max() - r_proj.min()), 1e-3)
    h_span = max(float(u_proj.max() - u_proj.min()), 1e-3)
    d_span = max(float(d_proj.max() - d_proj.min()), 1e-3)

    size = max(16, int(res))
    ortho_scale = max(w_span, h_span) * float(pad)
    dist = max(d_span * 1.5, ortho_scale * 1.2, 0.5)
    location = c + cam_z * dist

    # Build camera-to-world 4x4 matrix (columns = right, cam_up, cam_z, location)
    mat_c2w = np.eye(4, dtype=np.float64)
    mat_c2w[:3, 0] = right
    mat_c2w[:3, 1] = cam_up
    mat_c2w[:3, 2] = cam_z
    mat_c2w[:3, 3] = location

    # Exact inverse (world-to-camera)
    rot_t = mat_c2w[:3, :3].T
    mat_w2c = np.eye(4, dtype=np.float64)
    mat_w2c[:3, :3] = rot_t
    mat_w2c[:3, 3] = -(rot_t @ location)

    clip_start = max(0.01, dist - 0.65 * d_span - 0.1)
    clip_end = dist + 0.65 * d_span + 0.5
    depth_near = max(clip_start, dist - 0.5 * d_span - 0.02 * d_span)
    depth_far = dist + 0.5 * d_span + 0.02 * d_span

    return {
        "name": str(name),
        "type": "ORTHO",
        "width": size,
        "height": size,
        "ortho_scale": float(ortho_scale),
        "ortho_w": float(ortho_scale),
        "ortho_h": float(ortho_scale),
        "clip_start": float(clip_start),
        "clip_end": float(clip_end),
        "depth_near": float(depth_near),
        "depth_far": float(depth_far),
        "location": [float(x) for x in location],
        "target": [float(x) for x in c],
        "view_dir": [float(x) for x in view_dir],
        "right": [float(x) for x in right],
        "up": [float(x) for x in cam_up],
        "matrix_world": [[float(v) for v in row] for row in mat_c2w],
        "world_to_cam": [[float(v) for v in row] for row in mat_w2c],
        "bounds_min": [float(x) for x in (c - half)],
        "bounds_max": [float(x) for x in (c + half)],
    }


def _to_rgba_f32(img_src: Any) -> tuple[np.ndarray, np.ndarray]:
    """Normalize an image array or file path to float32 RGB `(H, W, 3)` and Alpha `(H, W)` in `[0, 1]`."""
    arr = PSM._read_image_array(img_src)
    if arr.ndim == 2:
        arr = np.stack([arr, arr, arr], axis=-1)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError(f"Expected 2D/3D RGB(A) image, got shape {arr.shape}")

    if np.issubdtype(arr.dtype, np.integer):
        f = arr.astype(np.float32) / float(np.iinfo(arr.dtype).max)
    else:
        f = arr.astype(np.float32, copy=False)
        if f.size and float(np.nanmax(f)) > 1.001:
            f = f / np.float32(255.0)
    f = np.clip(f, 0.0, 1.0)
    rgb = np.ascontiguousarray(f[..., :3], dtype=np.float32)
    if f.shape[2] >= 4:
        alpha = np.ascontiguousarray(f[..., 3], dtype=np.float32)
    else:
        alpha = np.ones(rgb.shape[:2], dtype=np.float32)
    return rgb, alpha


def _bilinear_sample_rgba(
    rgb: np.ndarray,
    alpha: np.ndarray,
    u_img: np.ndarray,
    v_img: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized bilinear sample of `(H, W, 3)` RGB and `(H, W)` alpha at normalized `[0, 1]` coords."""
    h, w = rgb.shape[:2]
    fx = np.clip(u_img * np.float32(w) - np.float32(0.5), 0.0, float(max(0, w - 1)))
    fy = np.clip(v_img * np.float32(h) - np.float32(0.5), 0.0, float(max(0, h - 1)))

    x0 = np.floor(fx).astype(np.int32)
    y0 = np.floor(fy).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)

    wx = (fx - x0).astype(np.float32)
    wy = (fy - y0).astype(np.float32)
    w00 = (np.float32(1.0) - wx) * (np.float32(1.0) - wy)
    w10 = wx * (np.float32(1.0) - wy)
    w01 = (np.float32(1.0) - wx) * wy
    w11 = wx * wy

    c00 = rgb[y0, x0]
    c10 = rgb[y0, x1]
    c01 = rgb[y1, x0]
    c11 = rgb[y1, x1]
    sampled_rgb = (
        c00 * w00[:, None]
        + c10 * w10[:, None]
        + c01 * w01[:, None]
        + c11 * w11[:, None]
    )

    sampled_a = (
        alpha[y0, x0] * w00
        + alpha[y0, x1] * w10
        + alpha[y1, x0] * w01
        + alpha[y1, x1] * w11
    )
    return sampled_rgb, sampled_a


def _dilate_uv_map(arr: np.ndarray, valid_mask: np.ndarray, iterations: int = 6) -> np.ndarray:
    """Dilate valid UV island border pixels outward by `iterations` pixels to prevent seam bleeding."""
    out = np.asarray(arr, dtype=np.float32).copy()
    mask = np.asarray(valid_mask, dtype=bool).copy()
    is_2d = out.ndim == 2
    if is_2d:
        out = out[..., None]

    h, w = mask.shape
    for _ in range(max(0, int(iterations))):
        if np.all(mask):
            break
        acc = np.zeros_like(out, dtype=np.float32)
        cnt = np.zeros((h, w), dtype=np.float32)
        m_pad = np.pad(mask, ((1, 1), (1, 1)), mode="constant", constant_values=False)
        c_pad = np.pad(out, ((1, 1), (1, 1), (0, 0)), mode="edge")
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
            sy = slice(1 + dy, 1 + dy + h)
            sx = slice(1 + dx, 1 + dx + w)
            nm = m_pad[sy, sx]
            weight = np.float32(1.0 if (dy == 0 or dx == 0) else 0.7071)
            wm = nm.astype(np.float32) * weight
            acc += c_pad[sy, sx] * wm[..., None]
            cnt += wm
        fill = (~mask) & (cnt > np.float32(0.0))
        if not np.any(fill):
            break
        out[fill] = acc[fill] / cnt[fill, None]
        mask[fill] = True

    return out[..., 0] if is_2d else out


def _box_blur_2d(img: np.ndarray, radius: int = 2) -> np.ndarray:
    """Fast pure-NumPy separable box blur for `(H, W)` float32 arrays."""
    r = max(1, int(radius))
    k = 2 * r + 1
    p_h = np.pad(img, ((0, 0), (r, r)), mode="edge")
    cs_h = np.cumsum(np.pad(p_h, ((0, 0), (1, 0)), mode="constant"), axis=1)
    blur_h = (cs_h[:, k:] - cs_h[:, :-k]) / np.float32(k)
    p_v = np.pad(blur_h, ((r, r), (0, 0)), mode="edge")
    cs_v = np.cumsum(np.pad(p_v, ((1, 0), (0, 0)), mode="constant"), axis=0)
    return ((cs_v[k:, :] - cs_v[:-k, :]) / np.float32(k)).astype(np.float32, copy=False)


def _unpack_camera_params(cam: dict[str, Any], img_w: int, img_h: int) -> dict[str, Any]:
    """Extract normalized orthographic camera matrices and view vector from a camera dict."""
    if "world_to_cam" in cam:
        w2c = np.asarray(cam["world_to_cam"], dtype=np.float64).reshape(4, 4)
        rot = w2c[:3, :3]
        trans = w2c[:3, 3]
        view_dir = _normalize_vec3(cam.get("view_dir", -rot[2, :]), (0.0, 1.0, 0.0))
    elif "matrix_world" in cam:
        c2w = np.asarray(cam["matrix_world"], dtype=np.float64).reshape(4, 4)
        w2c = np.linalg.inv(c2w)
        rot = w2c[:3, :3]
        trans = w2c[:3, 3]
        view_dir = _normalize_vec3(cam.get("view_dir", -c2w[:3, 2]), (0.0, 1.0, 0.0))
    else:
        # Build from location / target / view_dir / right / up
        loc = np.asarray(cam.get("location", (0.0, -2.0, 0.0)), dtype=np.float64).reshape(3)
        if "view_dir" in cam:
            view_dir = _normalize_vec3(cam["view_dir"], (0.0, 1.0, 0.0))
        elif "target" in cam:
            target = np.asarray(cam["target"], dtype=np.float64).reshape(3)
            view_dir = _normalize_vec3(target - loc, (0.0, 1.0, 0.0))
        else:
            view_dir = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        cam_z = -view_dir
        up_ref = _normalize_vec3(cam.get("up", (0.0, 0.0, 1.0)), (0.0, 0.0, 1.0))
        right = _normalize_vec3(cam.get("right", np.cross(view_dir, up_ref)), (1.0, 0.0, 0.0))
        cam_up = _normalize_vec3(np.cross(cam_z, right), (0.0, 0.0, 1.0))
        rot = np.vstack([right, cam_up, cam_z])
        trans = -(rot @ loc)

    ortho_scale = float(cam.get("ortho_scale", 2.0))
    if "ortho_w" in cam and "ortho_h" in cam:
        ortho_w = float(cam["ortho_w"])
        ortho_h = float(cam["ortho_h"])
    elif img_w >= img_h:
        ortho_w = ortho_scale
        ortho_h = ortho_scale * (float(img_h) / max(float(img_w), 1.0))
    else:
        ortho_h = ortho_scale
        ortho_w = ortho_scale * (float(img_w) / max(float(img_h), 1.0))

    return {
        "rot": rot.astype(np.float32),
        "trans": trans.astype(np.float32),
        "view_dir": view_dir.astype(np.float32),
        "ortho_w": max(ortho_w, 1e-6),
        "ortho_h": max(ortho_h, 1e-6),
        "clip_start": float(cam.get("clip_start", 0.0)),
        "clip_end": float(cam.get("clip_end", 1e9)),
    }


def _rasterize_uv_surface_maps(
    verts: np.ndarray,
    faces: Any,
    face_uvs: Any,
    face_normals: Any,
    tex_res: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rasterize world positions & unit world normals into UV space `(tex_res, tex_res)`."""
    size = max(16, int(tex_res))
    pts = np.asarray(verts, dtype=np.float32).reshape(-1, 3)

    cov = np.zeros((size, size), dtype=bool)
    pos_map = np.zeros((size, size, 3), dtype=np.float32)
    nrm_map = np.zeros((size, size, 3), dtype=np.float32)

    n_faces = len(faces)
    has_normals = face_normals is not None and len(face_normals) == n_faces

    for fi in range(n_faces):
        f = faces[fi]
        m = len(f)
        if m < 3 or fi >= len(face_uvs) or face_uvs[fi] is None:
            continue
        f_uv = np.asarray(face_uvs[fi], dtype=np.float64)
        if f_uv.shape[0] != m:
            continue

        vids = [int(v) for v in f]
        # Compute or unpack normal(s) for this face
        corner_normals = None
        if has_normals:
            fn_raw = np.asarray(face_normals[fi], dtype=np.float32)
            if fn_raw.ndim == 2 and fn_raw.shape == (m, 3):
                corner_normals = fn_raw
                fn_unit = None
            else:
                fn_v = fn_raw.reshape(3)
                ln = float(np.linalg.norm(fn_v))
                fn_unit = (fn_v / ln) if ln > 1e-8 else np.array([0.0, 0.0, 1.0], dtype=np.float32)
        else:
            p_poly = pts[vids]
            c = p_poly.mean(axis=0)
            nxt = np.roll(p_poly, -1, axis=0)
            cr = np.cross(p_poly - c, nxt - c).sum(axis=0)
            ln = float(np.linalg.norm(cr))
            fn_unit = (cr / ln).astype(np.float32) if ln > 1e-8 else np.array([0.0, 0.0, 1.0], dtype=np.float32)

        px_poly = f_uv[:, 0] * float(size)
        py_poly = (1.0 - f_uv[:, 1]) * float(size)

        for k in range(1, m - 1):
            i0, i1, i2 = 0, k, k + 1
            x0, y0 = float(px_poly[i0]), float(py_poly[i0])
            x1, y1 = float(px_poly[i1]), float(py_poly[i1])
            x2, y2 = float(px_poly[i2]), float(py_poly[i2])

            denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(denom) < 1e-7:
                continue

            bx0 = max(0, int(math.floor(min(x0, x1, x2))))
            bx1 = min(size, int(math.ceil(max(x0, x1, x2))) + 1)
            by0 = max(0, int(math.floor(min(y0, y1, y2))))
            by1 = min(size, int(math.ceil(max(y0, y1, y2))) + 1)
            if bx0 >= bx1 or by0 >= by1:
                continue

            xs = np.arange(bx0, bx1, dtype=np.float32) + np.float32(0.5)
            ys = np.arange(by0, by1, dtype=np.float32) + np.float32(0.5)
            gx, gy = np.meshgrid(xs, ys)

            inv_d = np.float32(1.0 / denom)
            w0 = ((np.float32(y1 - y2) * (gx - np.float32(x2))) + (np.float32(x2 - x1) * (gy - np.float32(y2)))) * inv_d
            w1 = ((np.float32(y2 - y0) * (gx - np.float32(x2))) + (np.float32(x0 - x2) * (gy - np.float32(y2)))) * inv_d
            w2 = np.float32(1.0) - w0 - w1
            inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            if not np.any(inside):
                continue

            w0_in = np.clip(w0[inside], 0.0, 1.0)
            w1_in = np.clip(w1[inside], 0.0, 1.0)
            w2_in = np.clip(w2[inside], 0.0, 1.0)
            wsum = np.maximum(w0_in + w1_in + w2_in, np.float32(1e-6))
            w0_in /= wsum
            w1_in /= wsum
            w2_in /= wsum

            p0 = pts[vids[i0]]
            p1 = pts[vids[i1]]
            p2 = pts[vids[i2]]
            world_p = (
                w0_in[:, None] * p0[None, :]
                + w1_in[:, None] * p1[None, :]
                + w2_in[:, None] * p2[None, :]
            )

            sub_cov = cov[by0:by1, bx0:bx1]
            sub_p = pos_map[by0:by1, bx0:bx1]
            sub_n = nrm_map[by0:by1, bx0:bx1]
            sub_cov[inside] = True
            sub_p[inside] = world_p

            if corner_normals is not None:
                n_interp = (
                    w0_in[:, None] * corner_normals[i0][None, :]
                    + w1_in[:, None] * corner_normals[i1][None, :]
                    + w2_in[:, None] * corner_normals[i2][None, :]
                )
                n_len = np.maximum(np.linalg.norm(n_interp, axis=1, keepdims=True), np.float32(1e-8))
                sub_n[inside] = n_interp / n_len
            else:
                sub_n[inside] = fn_unit

    return cov, pos_map, nrm_map


# ---------------------------------------------------------------------------
# Pure-NumPy Vectorized Multi-View Back-Projection into UV Space
# ---------------------------------------------------------------------------

def project_multiview_to_uv_numpy(
    verts: Any,
    faces: Any,
    face_uvs: Any,
    face_normals: Any,
    view_images: dict[str, Any],
    view_cameras: dict[str, Any],
    tex_res: int = 512,
    feather_power: float = 3.0,
    *,
    gutter_px: int = 6,
) -> dict[str, Any]:
    """Vectorized pure-NumPy angle-weighted multi-view back-projection into UV space.

    Projects one or more orthographic/3/4 multi-view images onto the mesh's UV layout
    using ``max(0, dot(n, -view_dir)) ** feather_power`` angle weighting, alpha-aware
    bilinear sampling, and ``gutter_px`` (default 6px) UV gutter dilation.

    Runs in < 1.0s on Tier 0-1 CPU at 512x512 with zero Blender or GPU dependencies.
    """
    t0 = time.perf_counter()
    size = max(16, int(tex_res))
    power = max(0.5, float(feather_power))
    gutter = max(0, int(gutter_px))

    # Unwrap cameras.json structure automatically if top-level metadata dict was passed
    cams_dict = view_cameras.get("views", view_cameras) if isinstance(view_cameras, dict) else {}

    cov, pos_map, nrm_map = _rasterize_uv_surface_maps(verts, faces, face_uvs, face_normals, size)

    albedo = np.zeros((size, size, 3), dtype=np.float32)
    confidence = np.zeros((size, size), dtype=np.float32)
    views_used: list[str] = []

    if not np.any(cov):
        return {
            "albedo": albedo,
            "confidence": confidence,
            "coverage_mask": cov,
            "coverage_ratio": 0.0,
            "mean_confidence": 0.0,
            "views_used": views_used,
            "tex_res": size,
            "feather_power": power,
            "gutter_px": gutter,
            "seconds": round(time.perf_counter() - t0, 4),
        }

    # Gather all covered UV texels once for fully vectorized multi-view projection
    pos_flat = pos_map[cov]  # (N, 3)
    nrm_flat = nrm_map[cov]  # (N, 3)
    n_tex = pos_flat.shape[0]

    color_acc = np.zeros((n_tex, 3), dtype=np.float32)
    weight_acc = np.zeros(n_tex, dtype=np.float32)

    for vname, img_src in (view_images or {}).items():
        if vname not in cams_dict:
            continue
        rgb, alpha = _to_rgba_f32(img_src)
        img_h, img_w = rgb.shape[:2]
        cam = _unpack_camera_params(cams_dict[vname], img_w, img_h)

        # Facing angle weight: max(0, dot(n, -view_dir))^p
        to_cam = -cam["view_dir"]
        ndotv = np.sum(nrm_flat * to_cam[None, :], axis=1)
        w_ang = np.where(ndotv > np.float32(1e-4), np.power(np.maximum(ndotv, np.float32(0.0)), power), np.float32(0.0))
        if not np.any(w_ang > np.float32(1e-5)):
            continue

        # World -> camera coordinates (vectorized matmul)
        p_cam = pos_flat @ cam["rot"].T + cam["trans"][None, :]
        depth = -p_cam[:, 2]

        u_img = p_cam[:, 0] / np.float32(cam["ortho_w"]) + np.float32(0.5)
        v_img = np.float32(0.5) - p_cam[:, 1] / np.float32(cam["ortho_h"])

        in_bounds = (
            (w_ang > np.float32(1e-5))
            & (u_img >= np.float32(0.0))
            & (u_img <= np.float32(1.0))
            & (v_img >= np.float32(0.0))
            & (v_img <= np.float32(1.0))
            & (depth >= np.float32(cam["clip_start"]))
            & (depth <= np.float32(cam["clip_end"]))
        )
        if not np.any(in_bounds):
            continue

        idx_in = np.where(in_bounds)[0]
        s_rgb, s_alpha = _bilinear_sample_rgba(rgb, alpha, u_img[idx_in], v_img[idx_in])

        # Alpha-aware silhouette mask so background never bleeds across UV islands
        eff_w = w_ang[idx_in] * np.where(s_alpha >= np.float32(0.05), s_alpha, np.float32(0.0))
        pos_w = eff_w > np.float32(1e-5)
        if not np.any(pos_w):
            continue

        idx_ok = idx_in[pos_w]
        w_ok = eff_w[pos_w]
        color_acc[idx_ok] += s_rgb[pos_w] * w_ok[:, None]
        weight_acc[idx_ok] += w_ok
        views_used.append(str(vname))

    valid_flat = weight_acc > np.float32(1e-5)
    albedo_flat = np.zeros((n_tex, 3), dtype=np.float32)
    albedo_flat[valid_flat] = np.clip(color_acc[valid_flat] / weight_acc[valid_flat, None], 0.0, 1.0)
    conf_flat = np.clip(weight_acc, 0.0, 1.0)

    albedo[cov] = albedo_flat
    confidence[cov] = conf_flat

    valid_mask_2d = np.zeros((size, size), dtype=bool)
    valid_mask_2d[cov] = valid_flat

    # 6px UV gutter dilation prevents dark mipmap bleeding across UV seams
    if gutter > 0 and np.any(valid_mask_2d):
        albedo = _dilate_uv_map(albedo, valid_mask_2d, iterations=gutter)

    cov_count = int(np.count_nonzero(cov))
    valid_count = int(np.count_nonzero(valid_flat))
    coverage_ratio = float(valid_count / max(cov_count, 1))
    mean_confidence = float(conf_flat.mean()) if n_tex > 0 else 0.0

    return {
        "albedo": np.clip(albedo, 0.0, 1.0).astype(np.float32, copy=False),
        "confidence": np.clip(confidence, 0.0, 1.0).astype(np.float32, copy=False),
        "coverage_mask": cov,
        "valid_mask": valid_mask_2d,
        "coverage_ratio": round(coverage_ratio, 4),
        "mean_confidence": round(mean_confidence, 4),
        "views_used": views_used,
        "tex_res": size,
        "feather_power": power,
        "gutter_px": gutter,
        "seconds": round(time.perf_counter() - t0, 4),
    }


# ---------------------------------------------------------------------------
# Pure-NumPy Smart PBR Harmonization / Channel Decomposition
# ---------------------------------------------------------------------------

def harmonize_projected_pbr_maps(
    proj_albedo: np.ndarray,
    confidence: np.ndarray,
    baked_channels: dict[str, Any] | None = None,
    *,
    preset: str | dict[str, Any] = "anodized_gunmetal",
    blend_smart_pbr: float = 0.35,
    wear: float = 0.30,
    grime: float = 0.25,
    seed: int = 0,
    coverage_mask: np.ndarray | None = None,
    gutter_px: int = 6,
) -> dict[str, np.ndarray]:
    """Harmonize back-projected concept albedo with ``pbr_smart_materials`` v3 physical channels.

    Decomposes physically plausible Roughness, Metalness, micro-relief Tangent Normal (+Y),
    and 3D AO from the projected concept art + procedural smart material preset so assets
    never look like flat pasted photos and unseen undersides blend seamlessly.
    """
    alb_in = np.clip(np.asarray(proj_albedo, dtype=np.float32), 0.0, 1.0)
    h, w = alb_in.shape[:2]
    conf = np.clip(np.asarray(confidence, dtype=np.float32).reshape(h, w), 0.0, 1.0)
    blend = float(np.clip(blend_smart_pbr, 0.0, 1.0))

    cfg = PSM.get_preset(preset)
    channels = dict(baked_channels or {})
    if "ao" not in channels or channels["ao"] is None:
        channels["ao"] = np.ones((h, w), dtype=np.float32)
    if "curvature" not in channels or channels["curvature"] is None:
        channels["curvature"] = np.full((h, w), 0.5, dtype=np.float32)

    smart = PSM.compose_smart_pbr_maps(cfg, channels, wear=wear, grime=grime, seed=seed)
    smart_alb = smart["albedo"]
    smart_rgh = smart["roughness"]
    smart_met = smart["metalness"]
    smart_nrm = smart["normal"]
    smart_ao = smart["ao"]

    # 1. Albedo harmonization: PBR-safe range + seamless fallback on low-confidence regions
    # Keep projected colors vibrant while preventing impossible pure-0 / pure-1 albedo values
    alb_safe = np.clip(alb_in * np.float32(0.92) + np.float32(0.03), 0.02, 0.94)
    projected_mix = alb_safe * np.float32(1.0 - blend) + smart_alb * np.float32(blend)
    albedo = smart_alb * (np.float32(1.0) - conf[..., None]) + projected_mix * conf[..., None]
    # Gentle non-destructive 3D AO cavity grounding
    albedo = np.clip(albedo * (np.float32(0.86) + np.float32(0.14) * smart_ao[..., None]), 0.0, 1.0)

    # 2. Luminance, HSV saturation, and local micro-contrast from projected concept art
    luma = (
        np.float32(0.2126) * alb_in[..., 0]
        + np.float32(0.7152) * alb_in[..., 1]
        + np.float32(0.0722) * alb_in[..., 2]
    )
    luma_blur = _box_blur_2d(luma, radius=max(2, h // 128))
    high_freq = luma - luma_blur

    c_max = np.max(alb_in, axis=-1)
    c_min = np.min(alb_in, axis=-1)
    sat = np.where(c_max > np.float32(1e-4), (c_max - c_min) / np.maximum(c_max, np.float32(1e-4)), np.float32(0.0))

    # 3. Roughness decomposition: dark smudges/paint rougher, bright scratches/highlights smoother
    proj_influence = conf * np.float32(1.0 - 0.45 * blend)
    dark_smudge = np.clip(-high_freq * np.float32(1.8), 0.0, 0.35)
    bright_scuff = np.clip(high_freq * np.float32(1.4), 0.0, 0.25)
    rough_delta = (np.float32(0.50) - luma) * np.float32(0.16) + dark_smudge - bright_scuff
    roughness = np.clip(smart_rgh + rough_delta * proj_influence, 0.04, 0.98).astype(np.float32)

    # 4. Metalness decomposition:
    # Metallic presets drop metalness on saturated painted markings/stripes & dark grime while
    # preserving metallic response on neutral metallic tones and exposed edge wear.
    base_is_metal = float(cfg.get("metallic", 0.0)) >= 0.45
    if base_is_metal:
        sat_paint = np.clip((sat - np.float32(0.22)) / np.float32(0.40), 0.0, 1.0)
        dark_coating = np.clip((np.float32(0.14) - luma) / np.float32(0.14), 0.0, 1.0) * np.float32(0.55)
        dielectric_mask = np.clip(np.maximum(sat_paint, dark_coating), 0.0, 1.0) * proj_influence
        wear_restore = smart.get("wear_mask", np.zeros((h, w), dtype=np.float32))
        metalness = smart_met * (np.float32(1.0) - np.float32(0.78) * dielectric_mask)
        metalness = np.maximum(metalness, wear_restore * np.float32(cfg.get("wear_metallic", 0.95)))
        metalness = np.clip(metalness, 0.0, 1.0).astype(np.float32)
    else:
        metalness = smart_met.astype(np.float32, copy=False)

    # 5. Micro-relief Tangent Normal (+Y OpenGL): inject high-pass projected detail into smart normal
    detail_h = np.clip(np.float32(0.5) + high_freq * conf * np.float32(1.5), 0.0, 1.0)
    bump_strength = float(0.10 * (1.0 - 0.4 * blend))
    normal = PSM._perturb_normal_from_height(smart_nrm, detail_h, strength=bump_strength)

    # Dilate all channels over UV gutters if a coverage mask was provided
    if coverage_mask is not None and gutter_px > 0 and np.any(coverage_mask):
        albedo = _dilate_uv_map(albedo, coverage_mask, iterations=gutter_px)
        roughness = _dilate_uv_map(roughness, coverage_mask, iterations=gutter_px)
        metalness = _dilate_uv_map(metalness, coverage_mask, iterations=gutter_px)
        normal = _dilate_uv_map(normal, coverage_mask, iterations=gutter_px)
        smart_ao = _dilate_uv_map(smart_ao, coverage_mask, iterations=gutter_px)

    return {
        "albedo": np.clip(albedo, 0.0, 1.0).astype(np.float32, copy=False),
        "roughness": np.clip(roughness, 0.04, 0.98).astype(np.float32, copy=False),
        "metalness": np.clip(metalness, 0.0, 1.0).astype(np.float32, copy=False),
        "normal": np.clip(normal, 0.0, 1.0).astype(np.float32, copy=False),
        "ao": np.clip(smart_ao, 0.0, 1.0).astype(np.float32, copy=False),
        "confidence": conf,
        "wear_mask": smart["wear_mask"],
        "grime_mask": smart["grime_mask"],
    }


# ---------------------------------------------------------------------------
# Blender 5.2+ Conditioning View Renderer
# ---------------------------------------------------------------------------

def _resolve_mesh_list(objs: Any) -> list[Any]:
    if objs is None:
        return []
    seq = list(objs) if isinstance(objs, (list, tuple, set)) else [objs]
    return [o for o in seq if o is not None and getattr(o, "type", "") == "MESH" and len(o.data.polygons) > 0]


def _compute_world_bounds(mesh_objs: list[Any]) -> tuple[np.ndarray, np.ndarray]:
    pts = []
    for o in mesh_objs:
        mw = o.matrix_world
        for corner in o.bound_box:
            wc = mw @ mathutils.Vector(corner)
            pts.append((float(wc.x), float(wc.y), float(wc.z)))
    arr = np.asarray(pts, dtype=np.float64)
    return arr.min(axis=0), arr.max(axis=0)


def _resolve_requested_views(views: Any) -> dict[str, dict[str, Any]]:
    if views is None:
        return {k: dict(v) for k, v in DEFAULT_PROJECTION_VIEWS.items()}
    if isinstance(views, dict):
        out: dict[str, dict[str, Any]] = {}
        for k, v in views.items():
            if isinstance(v, dict):
                out[str(k)] = dict(v)
            elif str(k) in ALL_PROJECTION_VIEWS:
                out[str(k)] = dict(ALL_PROJECTION_VIEWS[str(k)])
        return out
    out = {}
    for name in views:
        key = str(name).strip()
        if key not in ALL_PROJECTION_VIEWS:
            valid = ", ".join(sorted(ALL_PROJECTION_VIEWS.keys()))
            raise ValueError(f"Unknown projection view {key!r}; expected one of: {valid}")
        out[key] = dict(ALL_PROJECTION_VIEWS[key])
    return out


def _make_clay_override_material(name: str = "_MVP_ClayMat") -> Any:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (0.48, 0.49, 0.51, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.58
        bsdf.inputs["Metallic"].default_value = 0.0
    return mat


def _make_world_normal_override_material(name: str = "_MVP_WorldNormalMat") -> Any:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    scale = nt.nodes.new("ShaderNodeVectorMath")
    scale.operation = "SCALE"
    scale.inputs["Scale"].default_value = 0.5
    add = nt.nodes.new("ShaderNodeVectorMath")
    add.operation = "ADD"
    add.inputs[1].default_value = (0.5, 0.5, 0.5)
    nt.links.new(geo.outputs["Normal"], scale.inputs[0])
    nt.links.new(scale.outputs["Vector"], add.inputs[0])
    nt.links.new(add.outputs["Vector"], em.inputs["Color"])
    em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _make_depth_override_material(depth_near: float, depth_far: float, name: str = "_MVP_DepthMat") -> Any:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    cam_data = nt.nodes.new("ShaderNodeCameraData")
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.clamp = True
    mr.inputs["From Min"].default_value = float(depth_near)
    mr.inputs["From Max"].default_value = float(max(depth_far, depth_near + 1e-4))
    # ControlNet depth convention: near = 1.0 (white), far = 0.15 (dark grey), background = 0 (black)
    mr.inputs["To Min"].default_value = 1.0
    mr.inputs["To Max"].default_value = 0.15
    nt.links.new(cam_data.outputs["View Z Depth"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], em.inputs["Color"])
    em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def render_conditioning_views(
    objs: Any,
    out_dir: str,
    res: int = 512,
    views: Any = None,
    *,
    clay_samples: int = 8,
    pad: float = 1.12,
) -> dict[str, Any]:
    """Render pixel-aligned orthographic Depth + World Normal + Clay + Silhouette Alpha PNGs + ``cameras.json``.

    Executes cleanly on Tier 0-1 headless Blender 5.2 CPU (Cycles CPU) without disturbing
    existing scene materials, lighting, camera, or render configuration.
    """
    if bpy is None or mathutils is None:
        raise RuntimeError("render_conditioning_views requires Blender (bpy)")

    t0 = time.perf_counter()
    mesh_objs = _resolve_mesh_list(objs)
    if not mesh_objs:
        raise ValueError("render_conditioning_views requires at least one non-empty mesh object")

    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)
    size = max(32, int(res))
    view_specs = _resolve_requested_views(views)

    lo, hi = _compute_world_bounds(mesh_objs)
    center = 0.5 * (lo + hi)
    extents = np.maximum(hi - lo, 1e-3)

    sc = bpy.context.scene
    vl = bpy.context.view_layer
    target_set = set(mesh_objs)

    # Snapshot scene state for clean restoration
    saved = {
        "engine": sc.render.engine,
        "res_x": sc.render.resolution_x,
        "res_y": sc.render.resolution_y,
        "res_pct": sc.render.resolution_percentage,
        "film_transparent": sc.render.film_transparent,
        "file_format": sc.render.image_settings.file_format,
        "color_mode": sc.render.image_settings.color_mode,
        "filepath": sc.render.filepath,
        "filter_size": sc.render.filter_size,
        "camera": sc.camera,
        "world": sc.world,
        "view_transform": sc.view_settings.view_transform,
        "material_override": vl.material_override,
        "cycles_device": getattr(sc.cycles, "device", "CPU"),
        "cycles_samples": getattr(sc.cycles, "samples", 16),
        "cycles_denoise": getattr(sc.cycles, "use_denoising", False),
        "cycles_max_bounces": getattr(sc.cycles, "max_bounces", 4),
        "hide_render": {o: o.hide_render for o in sc.objects},
    }

    created_objs: list[Any] = []
    created_mats: list[Any] = []
    created_worlds: list[Any] = []
    cameras_views: dict[str, dict[str, Any]] = {}

    try:
        # Isolate target meshes during conditioning render
        for o in sc.objects:
            if o.type == "MESH":
                o.hide_render = o not in target_set
            elif o.type == "LIGHT":
                o.hide_render = True

        # Set up temporary neutral studio world + dual key/fill sun lights for crisp clay shading
        tmp_world = bpy.data.worlds.new("_MVP_CondWorld")
        tmp_world.use_nodes = True
        bg = tmp_world.node_tree.nodes.get("Background")
        if bg is not None:
            bg.inputs["Color"].default_value = (0.28, 0.29, 0.31, 1.0)
            bg.inputs["Strength"].default_value = 0.9
        sc.world = tmp_world
        created_worlds.append(tmp_world)

        for idx, (energy, ldir) in enumerate(((2.6, (0.55, -0.75, 0.85)), (1.1, (-0.75, 0.45, 0.55)))):
            ldata = bpy.data.lights.new(f"_MVP_Sun_{idx}", "SUN")
            ldata.energy = energy
            lobj = bpy.data.objects.new(f"_MVP_Sun_{idx}", ldata)
            lobj.rotation_euler = (mathutils.Vector(ldir) * -1.0).to_track_quat("-Z", "Y").to_euler()
            sc.collection.objects.link(lobj)
            created_objs.append(lobj)

        cam_data = bpy.data.cameras.new("_MVP_OrthoCam")
        cam_data.type = "ORTHO"
        cam_data.sensor_fit = "AUTO"
        cam_obj = bpy.data.objects.new("_MVP_OrthoCam", cam_data)
        sc.collection.objects.link(cam_obj)
        created_objs.append(cam_obj)
        sc.camera = cam_obj

        clay_mat = _make_clay_override_material()
        nrm_mat = _make_world_normal_override_material()
        created_mats.extend([clay_mat, nrm_mat])

        sc.render.engine = "CYCLES"
        sc.cycles.device = "CPU"
        sc.cycles.use_denoising = False
        sc.cycles.max_bounces = 2
        sc.render.resolution_x = size
        sc.render.resolution_y = size
        sc.render.resolution_percentage = 100
        sc.render.film_transparent = True
        sc.render.image_settings.file_format = "PNG"
        sc.render.image_settings.color_mode = "RGBA"

        for vname, vspec in view_specs.items():
            cam_meta = build_ortho_camera_spec(
                vname,
                center=center,
                extents=extents,
                direction=vspec["direction"],
                up=vspec.get("up", (0.0, 0.0, 1.0)),
                res=size,
                pad=pad,
            )

            # Apply exact camera transform & orthographic scale
            cam_data.ortho_scale = cam_meta["ortho_scale"]
            cam_data.clip_start = cam_meta["clip_start"]
            cam_data.clip_end = cam_meta["clip_end"]
            cam_obj.matrix_world = mathutils.Matrix(cam_meta["matrix_world"])

            clay_path = os.path.join(abs_out, f"{vname}_clay.png")
            normal_path = os.path.join(abs_out, f"{vname}_normal.png")
            depth_path = os.path.join(abs_out, f"{vname}_depth.png")
            alpha_path = os.path.join(abs_out, f"{vname}_alpha.png")

            # 1. Clay pass (shaded neutral clay with transparent film)
            vl.material_override = clay_mat
            sc.cycles.samples = max(2, int(clay_samples))
            sc.render.filter_size = 1.5
            try:
                sc.view_settings.view_transform = "AgX"
            except TypeError:
                sc.view_settings.view_transform = "Standard"
            sc.render.filepath = clay_path
            bpy.ops.render.render(write_still=True)

            # 2. World Normal pass (exact 1-sample Raw un-antialiased normal encoding)
            vl.material_override = nrm_mat
            sc.cycles.samples = 1
            sc.render.filter_size = 0.01
            try:
                sc.view_settings.view_transform = "Raw"
            except TypeError:
                sc.view_settings.view_transform = "Standard"
            sc.render.filepath = normal_path
            bpy.ops.render.render(write_still=True)

            # 3. Linear Normalized Depth pass (ControlNet white=near, dark=far)
            depth_mat = _make_depth_override_material(
                cam_meta["depth_near"],
                cam_meta["depth_far"],
                name=f"_MVP_Depth_{vname}",
            )
            created_mats.append(depth_mat)
            vl.material_override = depth_mat
            sc.render.filepath = depth_path
            bpy.ops.render.render(write_still=True)

            # 4. Crisp Silhouette Alpha PNG extracted directly from the rendered clay RGBA
            _rgb, alpha_arr = _to_rgba_f32(clay_path)
            PSM._write_png_u8(alpha_path, alpha_arr)

            cam_meta["files"] = {
                "clay": os.path.basename(clay_path),
                "normal": os.path.basename(normal_path),
                "depth": os.path.basename(depth_path),
                "alpha": os.path.basename(alpha_path),
            }
            cam_meta["paths"] = {
                "clay": clay_path,
                "normal": normal_path,
                "depth": depth_path,
                "alpha": alpha_path,
            }
            cameras_views[vname] = cam_meta

    finally:
        # Restore scene state & remove temporary datablocks cleanly
        vl.material_override = saved["material_override"]
        sc.render.engine = saved["engine"]
        sc.render.resolution_x = saved["res_x"]
        sc.render.resolution_y = saved["res_y"]
        sc.render.resolution_percentage = saved["res_pct"]
        sc.render.film_transparent = saved["film_transparent"]
        sc.render.image_settings.file_format = saved["file_format"]
        sc.render.image_settings.color_mode = saved["color_mode"]
        sc.render.filepath = saved["filepath"]
        sc.render.filter_size = saved["filter_size"]
        sc.camera = saved["camera"]
        sc.world = saved["world"]
        try:
            sc.view_settings.view_transform = saved["view_transform"]
        except TypeError:
            pass
        sc.cycles.device = saved["cycles_device"]
        sc.cycles.samples = saved["cycles_samples"]
        sc.cycles.use_denoising = saved["cycles_denoise"]
        sc.cycles.max_bounces = saved["cycles_max_bounces"]
        for o, was_hidden in saved["hide_render"].items():
            try:
                o.hide_render = was_hidden
            except ReferenceError:
                pass
        for o in created_objs:
            data_ref = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            if isinstance(data_ref, bpy.types.Camera) and data_ref.users == 0:
                bpy.data.cameras.remove(data_ref)
            elif isinstance(data_ref, bpy.types.Light) and data_ref.users == 0:
                bpy.data.lights.remove(data_ref)
        for m in created_mats:
            if m.users == 0:
                bpy.data.materials.remove(m)
        for w in created_worlds:
            if w.users == 0:
                bpy.data.worlds.remove(w)

    cameras_payload = {
        "schema": 1,
        "res": size,
        "bounds_min": [float(x) for x in lo],
        "bounds_max": [float(x) for x in hi],
        "center": [float(x) for x in center],
        "extents": [float(x) for x in extents],
        "objects": [o.name for o in mesh_objs],
        "views": {
            k: {mk: mv for mk, mv in v.items() if mk != "paths"}
            for k, v in cameras_views.items()
        },
    }
    cameras_json_path = os.path.join(abs_out, "cameras.json")
    with open(cameras_json_path, "w", encoding="utf-8") as fh:
        json.dump(cameras_payload, fh, indent=2)

    return {
        "ok": True,
        "out_dir": abs_out,
        "res": size,
        "cameras_json": cameras_json_path,
        "cameras_meta": cameras_payload,
        "views": cameras_views,
        "seconds": round(time.perf_counter() - t0, 3),
    }


# ---------------------------------------------------------------------------
# Blender 5.2+ End-to-End Multi-View Back-Projection + Smart PBR Harmonization
# ---------------------------------------------------------------------------

def _ensure_object_uv_map(obj: Any, uv_name: str = "UVMap") -> Any:
    me = obj.data
    uv = me.uv_layers.get(uv_name) or me.uv_layers.active
    if uv is None:
        uv = me.uv_layers.new(name=uv_name)
        me.uv_layers.active = uv
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.02)
        bpy.ops.object.mode_set(mode="OBJECT")
        uv = me.uv_layers.get(uv_name) or me.uv_layers.active
    return uv


def _extract_blender_mesh_uv_data(
    obj: Any,
    uv_name: str = "UVMap",
) -> tuple[np.ndarray, list[tuple[int, ...]], list[np.ndarray], np.ndarray]:
    me = obj.data
    uv_layer = _ensure_object_uv_map(obj, uv_name=uv_name)
    mw = obj.matrix_world
    nrm_mat = mw.to_3x3().inverted_safe().transposed()

    verts = np.empty((len(me.vertices), 3), dtype=np.float64)
    for i, v in enumerate(me.vertices):
        wv = mw @ v.co
        verts[i] = (wv.x, wv.y, wv.z)

    faces: list[tuple[int, ...]] = []
    face_uvs: list[np.ndarray] = []
    face_normals = np.empty((len(me.polygons), 3), dtype=np.float64)

    for fi, poly in enumerate(me.polygons):
        vids = tuple(int(v) for v in poly.vertices)
        faces.append(vids)
        uvs = np.empty((len(poly.loop_indices), 2), dtype=np.float64)
        for li_idx, loop_idx in enumerate(poly.loop_indices):
            uv_co = uv_layer.data[loop_idx].uv
            uvs[li_idx] = (float(uv_co.x), float(uv_co.y))
        face_uvs.append(uvs)
        wn = (nrm_mat @ poly.normal).normalized()
        face_normals[fi] = (wn.x, wn.y, wn.z) if wn.length > 1e-6 else (0.0, 0.0, 1.0)

    return verts, faces, face_uvs, face_normals


def project_multiview_to_pbr(
    obj: Any,
    view_images_map: dict[str, Any],
    cameras_meta: dict[str, Any] | str,
    out_dir: str,
    tex_res: int = 512,
    preset: str | dict[str, Any] = "anodized_gunmetal",
    blend_smart_pbr: float = 0.35,
    engine: str = "all",
    *,
    uv_name: str = "UVMap",
    feather_power: float = 3.0,
    wear: float = 0.30,
    grime: float = 0.25,
    seed: int = 0,
    baked_channels: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Back-project multi-view painted images onto ``obj``'s metric UVMap and harmonize full PBR sets.

    Steps:
      1. Extracts world-space geometry & ``UVMap`` from ``obj``.
      2. Back-projects ``view_images_map`` via angle-weighted pure-NumPy projection with 6px UV gutter dilation.
      3. Synthesizes pixel-aligned 3D geometry AO & edge curvature on the same UV layout (unless ``baked_channels`` provided).
      4. Harmonizes & decomposes physically plausible Albedo, Roughness, Metalness, Tangent Normal (+Y),
         and AO via ``pbr_smart_materials`` v3.
      5. Saves multi-engine PBR sets via ``pbr_smart_materials.save_smart_pbr_set(...)``.
    """
    if bpy is None or mathutils is None:
        raise RuntimeError("project_multiview_to_pbr requires Blender (bpy)")

    t0 = time.perf_counter()
    if obj is None or getattr(obj, "type", "") != "MESH":
        raise ValueError("project_multiview_to_pbr requires a Blender MESH object")

    if isinstance(cameras_meta, (str, os.PathLike)):
        with open(cameras_meta, encoding="utf-8") as fh:
            cams = json.load(fh)
    else:
        cams = dict(cameras_meta)

    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)
    size = max(32, int(tex_res))

    verts, faces, face_uvs, face_normals = _extract_blender_mesh_uv_data(obj, uv_name=uv_name)

    proj = project_multiview_to_uv_numpy(
        verts=verts,
        faces=faces,
        face_uvs=face_uvs,
        face_normals=face_normals,
        view_images=view_images_map,
        view_cameras=cams,
        tex_res=size,
        feather_power=feather_power,
        gutter_px=6,
    )

    channels = dict(baked_channels or {})
    if ("ao" not in channels or "curvature" not in channels) and TP is not None:
        g_res = TP.synthesize_grounding_mask_from_geometry(
            verts,
            faces,
            face_uvs,
            res=size,
            unit_scale="meters",
            seed=int(seed) + 42,
        )
        if g_res.get("ok"):
            channels.setdefault("ao", g_res["ao"])
            channels.setdefault("curvature", g_res["curvature"])

    maps = harmonize_projected_pbr_maps(
        proj_albedo=proj["albedo"],
        confidence=proj["confidence"],
        baked_channels=channels,
        preset=preset,
        blend_smart_pbr=blend_smart_pbr,
        wear=wear,
        grime=grime,
        seed=seed,
        coverage_mask=proj["coverage_mask"],
        gutter_px=6,
    )

    asset_name = obj.name or "asset"
    export_res = PSM.save_smart_pbr_set(maps, abs_out, name=asset_name, engine=engine)
    conf_path = PSM._write_png_u8(os.path.join(abs_out, f"{export_res['name']}_confidence.png"), proj["confidence"])

    report = {
        "ok": True,
        "object_name": obj.name,
        "asset_name": export_res["name"],
        "tex_res": size,
        "preset": preset if isinstance(preset, str) else str(preset.get("name", "custom")),
        "blend_smart_pbr": float(blend_smart_pbr),
        "engine": str(engine),
        "coverage_ratio": proj["coverage_ratio"],
        "mean_confidence": proj["mean_confidence"],
        "views_used": proj["views_used"],
        "projection_seconds": proj["seconds"],
        "total_seconds": round(time.perf_counter() - t0, 3),
        "confidence_path": conf_path,
        "pbr_export": export_res,
    }
    report_path = os.path.join(abs_out, "projection_report.json")
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)

    report["report_path"] = report_path
    report["maps"] = maps
    return report
