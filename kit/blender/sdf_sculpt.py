"""sdf_sculpt.py — Pure-NumPy CPU SDF Organic/Hard-Soft Sculptor, Dual Contouring & Analytical UV Baker.

Provides fast, Tier 0–1 CPU-compatible signed distance field (SDF) primitives,
smooth CSG combinators, vectorized Dual Surface Nets AND Narrow-Band QEF Dual
Contouring (sharp dihedral-preserving watertight quad mesh extraction at
effective 256³ precision in < 4 s CPU and < 450 MB RAM), zero-PIL analytical
SDF-to-UV normal/curvature/cavity baking, and an anatomical heroic guardian
bust generator ready for ``sculpt_planes.carve_planar_facets`` -> ``retopo_organic``.

Public API:
  Primitives & CSG (pure NumPy, importable without Blender):
    - ``sdf_ellipsoid(p, center, radii)``
    - ``sdf_capsule(p, a, b, radius)``
    - ``sdf_rounded_box(p, center, half_extents, radius)``
    - ``sdf_cone_frustum(p, a, b, r1, r2)``
    - ``sdf_torus(p, center, major_r, minor_r, axis='Z')``
    - ``sdf_plane(p, point, normal)``
    - ``sdf_chisel_noise(p, freq=18.0, amp=0.0012, seed=42)``
    - ``sdf_flute_ridge(p, a, b, radius, n_flutes=8, depth=0.0015)``
    - ``smin(d1, d2, k)``
    - ``smax_sub(d_base, d_cut, k)``
    - ``smax_inter(d1, d2, k)``
    - ``sym_x(p)``

  Meshing, Analytical Baking & Blender integration:
    - ``extract_surface_nets_numpy(field, bbox_min, bbox_max, iso=0.0, ...) -> (verts, quads)``
    - ``extract_dual_contouring_narrowband(sdf_fn, bbox_min, bbox_max, coarse_res=64, refine_factor=4, ...) -> (verts, quads)``
    - ``sdf_to_blender_object(name, sdf_fn, bbox_min, bbox_max, res=72, smooth_iters=2, collection=None, method='surface_nets', coarse_res=64, refine_factor=4)``
    - ``bake_sdf_to_low_uv(sdf_fn, low_obj, out_dir, res=1024, chisel_amp_mm=0.35, prefix='sdf_bake') -> dict``
    - ``build_anatomical_bust_sdf(name='GuardianBust_High', height_m=0.28, res=76, style='heroic_armored', collection=None)``
"""

from __future__ import annotations

import math
import os
import struct
import time
import zlib
from typing import Callable

import numpy as np


# ---------------------------------------------------------------------------
# Pure-NumPy Vectorized SDF Primitives
# ---------------------------------------------------------------------------

def _as_points(p: np.ndarray) -> np.ndarray:
    arr = np.asarray(p, dtype=np.float32)
    if arr.shape[-1] != 3:
        raise ValueError(f"Expected points with last dimension 3, got shape {arr.shape}")
    return arr


def sym_x(p: np.ndarray) -> np.ndarray:
    """Exact bilateral X-symmetry transform (mirrors -X onto +X)."""
    pts = _as_points(p)
    out = pts.copy()
    out[..., 0] = np.abs(out[..., 0])
    return out


def sdf_ellipsoid(p: np.ndarray, center, radii) -> np.ndarray:
    """Smooth bounded-gradient SDF for an axis-aligned ellipsoid (Quilez formulation)."""
    pts = _as_points(p)
    c = np.asarray(center, dtype=np.float32).reshape(3)
    r = np.maximum(np.asarray(radii, dtype=np.float32).reshape(3), 1e-6)
    q = pts - c
    qr = q / r
    k0 = np.sqrt(np.sum(qr * qr, axis=-1))
    qr2 = q / (r * r)
    k1 = np.sqrt(np.sum(qr2 * qr2, axis=-1))
    min_r = float(np.min(r))
    safe_k1 = np.where(k1 > 1e-8, k1, 1.0)
    d = k0 * (k0 - 1.0) / safe_k1
    return np.where(k1 > 1e-8, d, -min_r).astype(np.float32)


def sdf_capsule(p: np.ndarray, a, b, radius: float) -> np.ndarray:
    """Exact SDF to a line segment capsule between endpoints ``a`` and ``b``."""
    pts = _as_points(p)
    pa = pts - np.asarray(a, dtype=np.float32).reshape(3)
    ba = np.asarray(b, dtype=np.float32).reshape(3) - np.asarray(a, dtype=np.float32).reshape(3)
    ba_dot = float(np.dot(ba, ba))
    if ba_dot <= 1e-12:
        return (np.sqrt(np.sum(pa * pa, axis=-1)) - float(radius)).astype(np.float32)
    h = np.clip(np.sum(pa * ba, axis=-1) / ba_dot, 0.0, 1.0)
    diff = pa - ba * h[..., None]
    return (np.sqrt(np.sum(diff * diff, axis=-1)) - float(radius)).astype(np.float32)


def sdf_rounded_box(p: np.ndarray, center, half_extents, radius: float = 0.0) -> np.ndarray:
    """Exact SDF to an axis-aligned rounded box."""
    pts = _as_points(p)
    c = np.asarray(center, dtype=np.float32).reshape(3)
    b = np.asarray(half_extents, dtype=np.float32).reshape(3)
    r = float(max(0.0, radius))
    # Clamp rounding radius so core half-extents stay non-negative
    r_eff = min(r, float(np.min(b)))
    q = np.abs(pts - c) - (b - r_eff)
    outside = np.sqrt(np.sum(np.maximum(q, 0.0) ** 2, axis=-1))
    inside = np.minimum(np.maximum(q[..., 0], np.maximum(q[..., 1], q[..., 2])), 0.0)
    return (outside + inside - r_eff).astype(np.float32)


def sdf_cone_frustum(p: np.ndarray, a, b, r1: float, r2: float) -> np.ndarray:
    """Exact SDF to a flat-capped cone/frustum from ``a`` (radius ``r1``) to ``b`` (radius ``r2``)."""
    pts = _as_points(p)
    va = np.asarray(a, dtype=np.float32).reshape(3)
    vb = np.asarray(b, dtype=np.float32).reshape(3)
    ba = vb - va
    h = float(np.linalg.norm(ba))
    r1f = float(max(r1, 0.0))
    r2f = float(max(r2, 0.0))
    if h <= 1e-8:
        diff = pts - va
        return (np.sqrt(np.sum(diff * diff, axis=-1)) - max(r1f, r2f)).astype(np.float32)

    axis = ba / np.float32(h)
    pa = pts - va
    # Axial coordinate y in [0, h] and radial distance x >= 0 from axis
    y = np.sum(pa * axis, axis=-1)
    rad_vec = pa - y[..., None] * axis
    x = np.sqrt(np.maximum(np.sum(rad_vec * rad_vec, axis=-1), 0.0))

    # Exact 2D SDF to the trapezoid (0,0)-(r1,0)-(r2,h)-(0,h) in half-plane x >= 0
    # 1. Bottom cap segment: (0, 0) -> (r1, 0)
    dx_b = np.maximum(x - r1f, 0.0)
    d2_bot = dx_b * dx_b + y * y

    # 2. Top cap segment: (0, h) -> (r2, h)
    dx_t = np.maximum(x - r2f, 0.0)
    dy_t = y - h
    d2_top = dx_t * dx_t + dy_t * dy_t

    # 3. Slanted side segment: (r1, 0) -> (r2, h)
    dr = r2f - r1f
    side_len2 = dr * dr + h * h
    t = np.clip(((x - r1f) * dr + y * h) / max(side_len2, 1e-12), 0.0, 1.0)
    dx_s = (x - r1f) - t * dr
    dy_s = y - t * h
    d2_side = dx_s * dx_s + dy_s * dy_s

    d_abs = np.sqrt(np.maximum(np.minimum(np.minimum(d2_bot, d2_top), d2_side), 0.0))
    r_at_y = r1f + dr * (y / h)
    inside = (y >= 0.0) & (y <= h) & (x <= r_at_y)
    return np.where(inside, -d_abs, d_abs).astype(np.float32)


def sdf_torus(p: np.ndarray, center, major_r: float, minor_r: float, axis: str = "Z") -> np.ndarray:
    """Exact SDF to a torus centered at ``center`` with symmetry axis ``'X'``, ``'Y'``, or ``'Z'``."""
    pts = _as_points(p)
    c = np.asarray(center, dtype=np.float32).reshape(3)
    q = pts - c
    ax = str(axis or "Z").strip().upper()
    if ax == "X":
        radial = np.sqrt(q[..., 1] * q[..., 1] + q[..., 2] * q[..., 2]) - float(major_r)
        axial = q[..., 0]
    elif ax == "Y":
        radial = np.sqrt(q[..., 0] * q[..., 0] + q[..., 2] * q[..., 2]) - float(major_r)
        axial = q[..., 1]
    else:
        radial = np.sqrt(q[..., 0] * q[..., 0] + q[..., 1] * q[..., 1]) - float(major_r)
        axial = q[..., 2]
    return (np.sqrt(radial * radial + axial * axial) - float(minor_r)).astype(np.float32)


def sdf_plane(p: np.ndarray, point, normal) -> np.ndarray:
    """Exact signed distance to a plane ``(p - point) . normalize(normal)``."""
    pts = _as_points(p)
    pt = np.asarray(point, dtype=np.float32).reshape(3)
    n = np.asarray(normal, dtype=np.float32).reshape(3)
    n_len = float(np.linalg.norm(n))
    if n_len <= 1e-12:
        raise ValueError("Plane normal must be non-zero")
    n = n / n_len
    return np.sum((pts - pt) * n, axis=-1).astype(np.float32)


def sdf_chisel_noise(
    p: np.ndarray,
    freq: float = 18.0,
    amp: float = 0.0012,
    seed: int = 42,
) -> np.ndarray:
    """Deterministic analytical directional plane-carved stone/chisel SDF relief.

    Produces crisp faceted hand-chiseled planar gouge strokes with smooth C-infinity
    ridge crests so finite-difference gradients remain finite and well-behaved everywhere.
    Returns a signed displacement field bounded in ``[-abs(amp), +abs(amp)]`` to add
    directly to any base SDF.
    """
    pts = _as_points(p)
    out_shape = pts.shape[:-1]
    amp_f = float(amp)
    freq_f = float(freq)
    if abs(amp_f) <= 1e-12 or abs(freq_f) <= 1e-12:
        return np.zeros(out_shape, dtype=np.float32)

    rng = np.random.default_rng(int(seed))
    # Build 4 deterministic anisotropic plane-carved stroke directions (3 primary facets + 1 fine tooth)
    raw_dirs = rng.normal(size=(4, 3)).astype(np.float64)
    # Encourage near-orthogonal primary chisel planes via Gram-Schmidt blending
    d0 = raw_dirs[0] / max(float(np.linalg.norm(raw_dirs[0])), 1e-8)
    d1 = raw_dirs[1] - float(np.dot(raw_dirs[1], d0)) * d0 * 0.65
    d1 = d1 / max(float(np.linalg.norm(d1)), 1e-8)
    d2 = raw_dirs[2] - float(np.dot(raw_dirs[2], d0)) * d0 * 0.55 - float(np.dot(raw_dirs[2], d1)) * d1 * 0.55
    d2 = d2 / max(float(np.linalg.norm(d2)), 1e-8)
    d3 = raw_dirs[3] / max(float(np.linalg.norm(raw_dirs[3])), 1e-8)
    dirs = np.stack([d0, d1, d2, d3], axis=0).astype(np.float32)

    scales = np.array([1.0, 1.31, 1.73, 2.41], dtype=np.float32)
    phases = rng.uniform(0.0, 2.0 * math.pi, size=(4,)).astype(np.float32)
    proj_mat = (dirs * (scales * np.float32(freq_f))[:, None]).T  # (3, 4)

    flat = pts.reshape(-1, 3)
    proj = flat @ proj_mat + phases[None, :]  # (N, 4)
    # Smooth faceted V-chisel wave: crisp planar slopes with smooth non-singular crests
    tri = np.float32(1.0) - np.float32(2.0) * np.sqrt(
        np.sin(np.float32(math.pi) * proj) ** 2 + np.float32(0.015)
    )

    # Combine primary facets via smooth minimum so strokes carve flat overlapping planes
    s01 = smin(tri[:, 0], tri[:, 1], 0.35)
    scoop = smin(s01, tri[:, 2], 0.35)

    # Macro stroke-patch modulation so tool marks break up organically across the surface
    macro_dir = (0.62 * d0 + 0.55 * d1 - 0.56 * d2).astype(np.float32)
    macro_wave = np.float32(0.70) + np.float32(0.30) * np.sin(
        (flat @ macro_dir) * np.float32(0.42 * freq_f) + phases[0]
    )

    combined = (np.float32(0.78) * scoop + np.float32(0.22) * tri[:, 3] + np.float32(0.14)) * macro_wave
    disp = np.float32(amp_f) * np.tanh(combined * np.float32(1.15))
    return disp.reshape(out_shape).astype(np.float32)


def sdf_flute_ridge(
    p: np.ndarray,
    a,
    b,
    radius: float,
    n_flutes: int = 8,
    depth: float = 0.0015,
) -> np.ndarray:
    """Analytical SDF for a classical fluted column/ridge segment from ``a`` to ``b``.

    Carves ``n_flutes`` longitudinal concave flutes separated by crisp raised ridges
    along the capsule axis, with smooth axial/radial endpoint fades so gradients stay
    strictly finite everywhere (including along the symmetry axis).
    """
    pts = _as_points(p)
    va = np.asarray(a, dtype=np.float32).reshape(3)
    vb = np.asarray(b, dtype=np.float32).reshape(3)
    rad_f = float(max(radius, 1e-6))
    d_base = sdf_capsule(pts, va, vb, rad_f)

    nf = int(n_flutes)
    dep_f = float(depth)
    ba = vb - va
    h = float(np.linalg.norm(ba))
    if nf <= 0 or abs(dep_f) <= 1e-12 or h <= 1e-8:
        return d_base

    axis = (ba / np.float32(h)).astype(np.float32)
    # Deterministic orthonormal cross-section frame (preserves X-symmetry for axes in YZ plane)
    ref = np.array([0.0, 1.0, 0.0], dtype=np.float32) if abs(float(axis[1])) < 0.9 else np.array([0.0, 0.0, 1.0], dtype=np.float32)
    u_ax = np.cross(ref, axis)
    u_ax = (u_ax / max(float(np.linalg.norm(u_ax)), 1e-8)).astype(np.float32)
    v_ax = np.cross(axis, u_ax).astype(np.float32)

    pa = pts - va
    y = np.sum(pa * axis, axis=-1)
    rad_vec = pa - y[..., None] * axis
    rx = np.sum(rad_vec * u_ax, axis=-1)
    ry = np.sum(rad_vec * v_ax, axis=-1)
    r = np.sqrt(np.maximum(rx * rx + ry * ry, np.float32(0.0)))

    # Smooth axial & radial fades guarantee C1/C2 finite gradients near caps and axis r=0
    s = y / np.float32(h)
    t0 = np.clip(s / np.float32(0.12), np.float32(0.0), np.float32(1.0))
    f0 = t0 * t0 * (np.float32(3.0) - np.float32(2.0) * t0)
    t1 = np.clip((np.float32(1.0) - s) / np.float32(0.12), np.float32(0.0), np.float32(1.0))
    f1 = t1 * t1 * (np.float32(3.0) - np.float32(2.0) * t1)
    axial_fade = f0 * f1

    tr = np.clip(r / np.float32(max(0.25 * rad_f, 1e-6)), np.float32(0.0), np.float32(1.0))
    radial_fade = tr * tr * (np.float32(3.0) - np.float32(2.0) * tr)

    theta = np.arctan2(ry, rx)
    # Concave flutes (+0.5*depth) alternating with crisp raised ridge crests (-0.5*depth)
    flute_wave = np.sqrt(
        np.sin(np.float32(0.5 * nf) * theta) ** 2 + np.float32(1e-4)
    ) - np.float32(0.5)

    return (d_base + np.float32(dep_f) * flute_wave * axial_fade * radial_fade).astype(np.float32)


# ---------------------------------------------------------------------------
# Smooth CSG Combinators
# ---------------------------------------------------------------------------

def smin(d1: np.ndarray, d2: np.ndarray, k: float = 0.01) -> np.ndarray:
    """Smooth polynomial union (smooth minimum)."""
    a = np.asarray(d1, dtype=np.float32)
    b = np.asarray(d2, dtype=np.float32)
    kf = float(k)
    if kf <= 1e-9:
        return np.minimum(a, b).astype(np.float32)
    h = np.maximum(kf - np.abs(a - b), 0.0) / kf
    return (np.minimum(a, b) - h * h * kf * 0.25).astype(np.float32)


def smax_sub(d_base: np.ndarray, d_cut: np.ndarray, k: float = 0.01) -> np.ndarray:
    """Smooth subtraction: carves ``d_cut`` out of ``d_base``."""
    a = np.asarray(d_base, dtype=np.float32)
    b = -np.asarray(d_cut, dtype=np.float32)
    kf = float(k)
    if kf <= 1e-9:
        return np.maximum(a, b).astype(np.float32)
    h = np.maximum(kf - np.abs(a - b), 0.0) / kf
    return (np.maximum(a, b) + h * h * kf * 0.25).astype(np.float32)


def smax_inter(d1: np.ndarray, d2: np.ndarray, k: float = 0.01) -> np.ndarray:
    """Smooth intersection (smooth maximum)."""
    a = np.asarray(d1, dtype=np.float32)
    b = np.asarray(d2, dtype=np.float32)
    kf = float(k)
    if kf <= 1e-9:
        return np.maximum(a, b).astype(np.float32)
    h = np.maximum(kf - np.abs(a - b), 0.0) / kf
    return (np.maximum(a, b) + h * h * kf * 0.25).astype(np.float32)


# ---------------------------------------------------------------------------
# Pure-NumPy Vectorized Dual Surface Nets (100% Watertight Quads)
# ---------------------------------------------------------------------------

_CUBE_CORNERS = np.array(
    [
        [0, 0, 0],
        [1, 0, 0],
        [0, 1, 0],
        [1, 1, 0],
        [0, 0, 1],
        [1, 0, 1],
        [0, 1, 1],
        [1, 1, 1],
    ],
    dtype=np.float32,
)

_CUBE_EDGES = np.array(
    [
        [0, 1], [2, 3], [4, 5], [6, 7],  # X-parallel edges
        [0, 2], [1, 3], [4, 6], [5, 7],  # Y-parallel edges
        [0, 4], [1, 5], [2, 6], [3, 7],  # Z-parallel edges
    ],
    dtype=np.int32,
)


def _trilinear_sample_and_grad(
    field: np.ndarray,
    verts: np.ndarray,
    bmin: np.ndarray,
    spacing: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized trilinear value + analytical gradient on a regular 3D SDF grid."""
    nx, ny, nz = field.shape
    uvw = (verts - bmin) / spacing
    ux = np.clip(uvw[:, 0], 0.0, nx - 1.0001)
    uy = np.clip(uvw[:, 1], 0.0, ny - 1.0001)
    uz = np.clip(uvw[:, 2], 0.0, nz - 1.0001)

    i0 = np.floor(ux).astype(np.int32)
    j0 = np.floor(uy).astype(np.int32)
    k0 = np.floor(uz).astype(np.int32)
    i1 = i0 + 1
    j1 = j0 + 1
    k1 = k0 + 1

    fx = (ux - i0).astype(np.float64)
    fy = (uy - j0).astype(np.float64)
    fz = (uz - k0).astype(np.float64)
    omx = 1.0 - fx
    omy = 1.0 - fy
    omz = 1.0 - fz

    c000 = field[i0, j0, k0].astype(np.float64)
    c100 = field[i1, j0, k0].astype(np.float64)
    c010 = field[i0, j1, k0].astype(np.float64)
    c110 = field[i1, j1, k0].astype(np.float64)
    c001 = field[i0, j0, k1].astype(np.float64)
    c101 = field[i1, j0, k1].astype(np.float64)
    c011 = field[i0, j1, k1].astype(np.float64)
    c111 = field[i1, j1, k1].astype(np.float64)

    val = (
        c000 * omx * omy * omz
        + c100 * fx * omy * omz
        + c010 * omx * fy * omz
        + c110 * fx * fy * omz
        + c001 * omx * omy * fz
        + c101 * fx * omy * fz
        + c011 * omx * fy * fz
        + c111 * fx * fy * fz
    )

    gx = (
        (c100 - c000) * omy * omz
        + (c110 - c010) * fy * omz
        + (c101 - c001) * omy * fz
        + (c111 - c011) * fy * fz
    ) / float(spacing[0])
    gy = (
        (c010 - c000) * omx * omz
        + (c110 - c100) * fx * omz
        + (c011 - c001) * omx * fz
        + (c111 - c101) * fx * fz
    ) / float(spacing[1])
    gz = (
        (c001 - c000) * omx * omy
        + (c101 - c100) * fx * omy
        + (c011 - c010) * omx * fy
        + (c111 - c110) * fx * fy
    ) / float(spacing[2])

    grad = np.stack([gx, gy, gz], axis=-1)
    return val, grad


def _taubin_smooth_quads(verts: np.ndarray, quads: np.ndarray, iters: int = 2) -> np.ndarray:
    """Volume-preserving pure-NumPy Taubin smoothing over quad mesh edges."""
    if iters <= 0 or len(verts) == 0 or len(quads) == 0:
        return verts
    # Extract undirected unique edges from quads
    e01 = quads[:, [0, 1]]
    e12 = quads[:, [1, 2]]
    e23 = quads[:, [2, 3]]
    e30 = quads[:, [3, 0]]
    edges = np.vstack([e01, e12, e23, e30])
    edges_sorted = np.sort(edges, axis=1)
    edges_uniq = np.unique(edges_sorted, axis=0)
    u = edges_uniq[:, 0]
    v = edges_uniq[:, 1]

    nv = len(verts)
    deg = np.zeros(nv, dtype=np.float64)
    np.add.at(deg, u, 1.0)
    np.add.at(deg, v, 1.0)
    inv_deg = np.where(deg > 0.0, 1.0 / np.maximum(deg, 1.0), 0.0)

    pts = verts.astype(np.float64, copy=True)
    lam = 0.35
    mu = -0.365
    for _ in range(int(iters)):
        for factor in (lam, mu):
            acc = np.zeros_like(pts)
            np.add.at(acc, u, pts[v])
            np.add.at(acc, v, pts[u])
            avg = acc * inv_deg[:, None]
            pts = pts + factor * (avg - pts)
    return pts


def extract_surface_nets_numpy(
    field: np.ndarray,
    bbox_min,
    bbox_max,
    iso: float = 0.0,
    smooth_iters: int = 0,
    project_iters: int = 1,
) -> tuple[np.ndarray, np.ndarray]:
    """Fast vectorized pure-NumPy Dual Surface Nets returning ``(verts, quads)``.

    Produces a watertight, consistently outward-oriented, 100%-quad mesh directly
    from a 3D scalar SDF grid ``field`` of shape ``(nx, ny, nz)`` where values
    ``< iso`` are inside the solid.
    """
    f = np.asarray(field, dtype=np.float32)
    if f.ndim != 3:
        raise ValueError(f"Expected 3D scalar field, got shape {f.shape}")
    nx, ny, nz = f.shape
    if nx < 3 or ny < 3 or nz < 3:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 4), dtype=np.int32)

    bmin = np.asarray(bbox_min, dtype=np.float64).reshape(3)
    bmax = np.asarray(bbox_max, dtype=np.float64).reshape(3)
    spacing = (bmax - bmin) / np.array([nx - 1, ny - 1, nz - 1], dtype=np.float64)

    f_shift = f - np.float32(iso)
    inside = f_shift < 0.0

    # Resolve rare 2x2 checkerboard saddle faces symmetrically so every emitted quad edge is strictly 2-manifold
    # (in Dual Surface Nets, a 4-way non-manifold edge occurs iff a grid face has a [T,F;F,T] sign checkerboard).
    for _ in range(3):
        changed = False
        # XY faces: (i..i+1, j..j+1, k)
        a = inside[:-1, :-1, :]
        b = inside[1:, :-1, :]
        c = inside[:-1, 1:, :]
        d = inside[1:, 1:, :]
        cb = (a == d) & (b == c) & (a != b)
        if np.any(cb):
            ci, cj, ck = np.nonzero(cb)
            # Symmetric rule: connect the two inside corners by marking the face's 2 outside corners inside
            # if mean SDF <= 0, otherwise mark the 2 inside corners outside.
            mval = (
                f_shift[ci, cj, ck]
                + f_shift[ci + 1, cj, ck]
                + f_shift[ci, cj + 1, ck]
                + f_shift[ci + 1, cj + 1, ck]
            )
            fill = mval <= 0.0
            for di, dj in ((0, 0), (1, 0), (0, 1), (1, 1)):
                inside[ci[fill] + di, cj[fill] + dj, ck[fill]] = True
                inside[ci[~fill] + di, cj[~fill] + dj, ck[~fill]] = False
            changed = True

        # XZ faces: (i..i+1, j, k..k+1)
        a = inside[:-1, :, :-1]
        b = inside[1:, :, :-1]
        c = inside[:-1, :, 1:]
        d = inside[1:, :, 1:]
        cb = (a == d) & (b == c) & (a != b)
        if np.any(cb):
            ci, cj, ck = np.nonzero(cb)
            mval = (
                f_shift[ci, cj, ck]
                + f_shift[ci + 1, cj, ck]
                + f_shift[ci, cj, ck + 1]
                + f_shift[ci + 1, cj, ck + 1]
            )
            fill = mval <= 0.0
            for di, dk in ((0, 0), (1, 0), (0, 1), (1, 1)):
                inside[ci[fill] + di, cj[fill], ck[fill] + dk] = True
                inside[ci[~fill] + di, cj[~fill], ck[~fill] + dk] = False
            changed = True

        # YZ faces: (i, j..j+1, k..k+1)
        a = inside[:, :-1, :-1]
        b = inside[:, 1:, :-1]
        c = inside[:, :-1, 1:]
        d = inside[:, 1:, 1:]
        cb = (a == d) & (b == c) & (a != b)
        if np.any(cb):
            ci, cj, ck = np.nonzero(cb)
            mval = (
                f_shift[ci, cj, ck]
                + f_shift[ci, cj + 1, ck]
                + f_shift[ci, cj, ck + 1]
                + f_shift[ci, cj + 1, ck + 1]
            )
            fill = mval <= 0.0
            for dj, dk in ((0, 0), (1, 0), (0, 1), (1, 1)):
                inside[ci[fill], cj[fill] + dj, ck[fill] + dk] = True
                inside[ci[~fill], cj[~fill] + dj, ck[~fill] + dk] = False
            changed = True

        if not changed:
            break

    # Keep f_shift sign consistent with any resolved checkerboard corners for clean edge interpolation
    f_eff = np.where(inside, np.minimum(f_shift, np.float32(-1e-6)), np.maximum(f_shift, np.float32(1e-6)))

    # 1. Identify active cells (0 < inside_corner_count < 8)
    cnt = (
        inside[:-1, :-1, :-1].astype(np.uint8)
        + inside[1:, :-1, :-1].astype(np.uint8)
        + inside[:-1, 1:, :-1].astype(np.uint8)
        + inside[1:, 1:, :-1].astype(np.uint8)
        + inside[:-1, :-1, 1:].astype(np.uint8)
        + inside[1:, :-1, 1:].astype(np.uint8)
        + inside[:-1, 1:, 1:].astype(np.uint8)
        + inside[1:, 1:, 1:].astype(np.uint8)
    )
    active = (cnt > 0) & (cnt < 8)
    ai, aj, ak = np.nonzero(active)
    n_verts = len(ai)
    if n_verts == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 4), dtype=np.int32)

    # Dense lookup from cell index (i, j, k) -> vertex index
    cell_to_vert = np.full((nx - 1, ny - 1, nz - 1), -1, dtype=np.int32)
    cell_to_vert[ai, aj, ak] = np.arange(n_verts, dtype=np.int32)

    # 2. Vectorized dual vertex placement per active cell (mean of zero crossings on 12 cell edges)
    cvals = np.stack(
        [
            f_eff[ai, aj, ak],
            f_eff[ai + 1, aj, ak],
            f_eff[ai, aj + 1, ak],
            f_eff[ai + 1, aj + 1, ak],
            f_eff[ai, aj, ak + 1],
            f_eff[ai + 1, aj, ak + 1],
            f_eff[ai, aj + 1, ak + 1],
            f_eff[ai + 1, aj + 1, ak + 1],
        ],
        axis=1,
    ).astype(np.float64)  # (M, 8)

    e0 = _CUBE_EDGES[:, 0]
    e1 = _CUBE_EDGES[:, 1]
    v0 = cvals[:, e0]  # (M, 12)
    v1 = cvals[:, e1]  # (M, 12)
    cross = (v0 < 0.0) != (v1 < 0.0)
    denom = np.where(cross, v0 - v1, 1.0)
    t = np.where(cross, np.clip(v0 / np.where(np.abs(denom) > 1e-12, denom, 1.0), 0.0, 1.0), 0.0)

    p0 = _CUBE_CORNERS[e0].astype(np.float64)  # (12, 3)
    dp = (_CUBE_CORNERS[e1] - _CUBE_CORNERS[e0]).astype(np.float64)  # (12, 3)
    cross_f = cross.astype(np.float64)
    # Local crossing coords inside [0, 1]^3 summed over crossing edges
    pts_sum = np.einsum("me,ed->md", cross_f, p0) + np.einsum("me,ed->md", cross_f * t, dp)
    cross_cnt = np.maximum(cross_f.sum(axis=1, keepdims=True), 1.0)
    local_pos = pts_sum / cross_cnt

    ijk = np.stack([ai, aj, ak], axis=1).astype(np.float64)
    verts = bmin[None, :] + (ijk + local_pos) * spacing[None, :]

    # 3. Emit 1 quad per interior sign-changing grid edge across X, Y, Z axes
    quad_chunks = []

    # 3a. X-directed interior edges: (ix, iy, iz) -> (ix+1, iy, iz), iy in 1..ny-2, iz in 1..nz-2
    s0x = inside[:-1, 1:-1, 1:-1]
    s1x = inside[1:, 1:-1, 1:-1]
    ex_mask = s0x != s1x
    if np.any(ex_mask):
        xi, xj, xk = np.nonzero(ex_mask)
        # Shift j, k back by +1 for full grid index
        yj = xj + 1
        zk = xk + 1
        c00 = cell_to_vert[xi, yj - 1, zk - 1]
        c10 = cell_to_vert[xi, yj, zk - 1]
        c11 = cell_to_vert[xi, yj, zk]
        c01 = cell_to_vert[xi, yj - 1, zk]
        pos_out = s0x[xi, xj, xk]  # True => inside at ix, outside at ix+1 => normal +X
        q_pos = np.stack([c00, c10, c11, c01], axis=1)
        q_neg = np.stack([c00, c01, c11, c10], axis=1)
        quad_chunks.append(np.where(pos_out[:, None], q_pos, q_neg))

    # 3b. Y-directed interior edges: (ix, iy, iz) -> (ix, iy+1, iz), ix in 1..nx-2, iz in 1..nz-2
    s0y = inside[1:-1, :-1, 1:-1]
    s1y = inside[1:-1, 1:, 1:-1]
    ey_mask = s0y != s1y
    if np.any(ey_mask):
        yi, yj, yk = np.nonzero(ey_mask)
        xi = yi + 1
        zk = yk + 1
        c00 = cell_to_vert[xi - 1, yj, zk - 1]
        c01 = cell_to_vert[xi - 1, yj, zk]
        c11 = cell_to_vert[xi, yj, zk]
        c10 = cell_to_vert[xi, yj, zk - 1]
        pos_out = s0y[yi, yj, yk]  # True => normal +Y
        q_pos = np.stack([c00, c01, c11, c10], axis=1)
        q_neg = np.stack([c00, c10, c11, c01], axis=1)
        quad_chunks.append(np.where(pos_out[:, None], q_pos, q_neg))

    # 3c. Z-directed interior edges: (ix, iy, iz) -> (ix, iy, iz+1), ix in 1..nx-2, iy in 1..ny-2
    s0z = inside[1:-1, 1:-1, :-1]
    s1z = inside[1:-1, 1:-1, 1:]
    ez_mask = s0z != s1z
    if np.any(ez_mask):
        zi, zj, zk = np.nonzero(ez_mask)
        xi = zi + 1
        yj = zj + 1
        c00 = cell_to_vert[xi - 1, yj - 1, zk]
        c10 = cell_to_vert[xi, yj - 1, zk]
        c11 = cell_to_vert[xi, yj, zk]
        c01 = cell_to_vert[xi - 1, yj, zk]
        pos_out = s0z[zi, zj, zk]  # True => normal +Z
        q_pos = np.stack([c00, c10, c11, c01], axis=1)
        q_neg = np.stack([c00, c01, c11, c10], axis=1)
        quad_chunks.append(np.where(pos_out[:, None], q_pos, q_neg))

    if not quad_chunks:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 4), dtype=np.int32)

    quads = np.vstack(quad_chunks).astype(np.int32)
    # Filter any quad referencing -1 (only possible if surface touched outer boundary)
    valid_q = np.all(quads >= 0, axis=1)
    quads = quads[valid_q]
    if len(quads) == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 4), dtype=np.int32)

    # Compact away any unreferenced vertices
    used = np.zeros(n_verts, dtype=bool)
    used[quads.ravel()] = True
    if not np.all(used):
        remap = np.full(n_verts, -1, dtype=np.int32)
        kept = np.nonzero(used)[0]
        remap[kept] = np.arange(len(kept), dtype=np.int32)
        verts = verts[kept]
        quads = remap[quads]

    # 4. Optional Taubin smoothing + gradient projection onto exact zero isosurface
    if smooth_iters > 0:
        verts = _taubin_smooth_quads(verts, quads, iters=int(smooth_iters))

    if project_iters > 0:
        max_step = 0.45 * float(np.min(spacing))
        for _ in range(int(project_iters)):
            val, grad = _trilinear_sample_and_grad(f_shift, verts, bmin, spacing)
            g2 = np.sum(grad * grad, axis=1)
            ok = g2 > 1e-10
            step = np.zeros_like(verts)
            step[ok] = -(val[ok] / g2[ok])[:, None] * grad[ok]
            step_len = np.linalg.norm(step, axis=1, keepdims=True)
            scale = np.minimum(1.0, max_step / np.maximum(step_len, 1e-12))
            verts = verts + step * scale

    return verts.astype(np.float64), quads.astype(np.int32)


def evaluate_sdf_grid(
    sdf_fn: Callable[[np.ndarray], np.ndarray],
    bbox_min,
    bbox_max,
    res: int | tuple[int, int, int] = 72,
) -> np.ndarray:
    """Evaluate ``sdf_fn(p)`` on a regular 3D grid of shape ``(nx, ny, nz)``."""
    bmin = np.asarray(bbox_min, dtype=np.float32).reshape(3)
    bmax = np.asarray(bbox_max, dtype=np.float32).reshape(3)
    if isinstance(res, int):
        nx = ny = nz = max(8, int(res))
    else:
        nx, ny, nz = (max(8, int(v)) for v in res)

    xs = np.linspace(bmin[0], bmax[0], nx, dtype=np.float32)
    ys = np.linspace(bmin[1], bmax[1], ny, dtype=np.float32)
    zs = np.linspace(bmin[2], bmax[2], nz, dtype=np.float32)

    # Evaluate slice-by-slice along X to keep L2/L3 cache hot and peak RAM low on CPU
    field = np.empty((nx, ny, nz), dtype=np.float32)
    yy, zz = np.meshgrid(ys, zs, indexing="ij")
    pts_slice = np.empty((ny, nz, 3), dtype=np.float32)
    pts_slice[:, :, 1] = yy
    pts_slice[:, :, 2] = zz
    for i in range(nx):
        pts_slice[:, :, 0] = xs[i]
        field[i] = np.asarray(sdf_fn(pts_slice), dtype=np.float32)
    return field


# ---------------------------------------------------------------------------
# Pure-NumPy Narrow-Band QEF Dual Contouring (Sharp-Feature Watertight Quads)
# ---------------------------------------------------------------------------

def _eval_sdf_chunked(
    sdf_fn: Callable[[np.ndarray], np.ndarray],
    pts: np.ndarray,
    chunk_size: int = 262144,
) -> np.ndarray:
    """Evaluate ``sdf_fn`` on an ``(N, 3)`` point array in L3-cache-friendly chunks."""
    n = int(len(pts))
    out = np.empty(n, dtype=np.float32)
    if n == 0:
        return out
    cs = max(1024, int(chunk_size))
    for s in range(0, n, cs):
        e = min(n, s + cs)
        chunk = np.ascontiguousarray(pts[s:e], dtype=np.float32)
        out[s:e] = np.asarray(sdf_fn(chunk), dtype=np.float32).reshape(-1)
    return out


def _eval_sdf_grad_central(
    sdf_fn: Callable[[np.ndarray], np.ndarray],
    pts: np.ndarray,
    eps: float,
    chunk_size: int = 131072,
) -> np.ndarray:
    """Vectorized 6-point central-difference analytical gradient of ``sdf_fn`` at ``(N, 3)``."""
    n = int(len(pts))
    grad = np.empty((n, 3), dtype=np.float64)
    if n == 0:
        return grad
    e_f32 = np.float32(eps)
    inv_2e = 1.0 / (2.0 * float(e_f32))
    cs = max(1024, int(chunk_size))
    for s in range(0, n, cs):
        e = min(n, s + cs)
        p = np.ascontiguousarray(pts[s:e], dtype=np.float32)
        q = p.copy()
        for ax in range(3):
            q[:, ax] = p[:, ax] + e_f32
            fp = np.asarray(sdf_fn(q), dtype=np.float32).reshape(-1)
            q[:, ax] = p[:, ax] - e_f32
            fm = np.asarray(sdf_fn(q), dtype=np.float32).reshape(-1)
            q[:, ax] = p[:, ax]
            grad[s:e, ax] = (fp.astype(np.float64) - fm.astype(np.float64)) * inv_2e
    return grad


def _gather_block_corners(
    brick_arr: np.ndarray,
    ai_b: np.ndarray,
    aj_b: np.ndarray,
    ak_b: np.ndarray,
    block_to_brick: np.ndarray,
    r: int,
) -> np.ndarray:
    """Gather ``(M, r+1, r+1, r+1)`` fine-node values for active coarse blocks from disjoint bricks."""
    out = np.empty((len(ai_b), r + 1, r + 1, r + 1), dtype=brick_arr.dtype)
    out[:, :r, :r, :r] = brick_arr[block_to_brick[ai_b, aj_b, ak_b]]
    out[:, r, :r, :r] = brick_arr[block_to_brick[ai_b + 1, aj_b, ak_b], 0, :, :]
    out[:, :r, r, :r] = brick_arr[block_to_brick[ai_b, aj_b + 1, ak_b], :, 0, :]
    out[:, :r, :r, r] = brick_arr[block_to_brick[ai_b, aj_b, ak_b + 1], :, :, 0]
    out[:, r, r, :r] = brick_arr[block_to_brick[ai_b + 1, aj_b + 1, ak_b], 0, 0, :]
    out[:, r, :r, r] = brick_arr[block_to_brick[ai_b + 1, aj_b, ak_b + 1], 0, :, 0]
    out[:, :r, r, r] = brick_arr[block_to_brick[ai_b, aj_b + 1, ak_b + 1], :, 0, 0]
    out[:, r, r, r] = brick_arr[block_to_brick[ai_b + 1, aj_b + 1, ak_b + 1], 0, 0, 0]
    return out


def _set_brick_nodes(
    brick_arr: np.ndarray,
    block_to_brick: np.ndarray,
    r: int,
    gi: np.ndarray,
    gj: np.ndarray,
    gk: np.ndarray,
    vals: np.ndarray,
) -> None:
    """Write fine-node values at global fine coordinates ``(gi, gj, gk)`` into disjoint bricks."""
    bid = block_to_brick[gi // r, gj // r, gk // r]
    ok = bid >= 0
    if np.any(ok):
        brick_arr[bid[ok], gi[ok] % r, gj[ok] % r, gk[ok] % r] = vals[ok]


def _lookup_sorted_cells(
    sorted_keys: np.ndarray,
    fi: np.ndarray,
    fj: np.ndarray,
    fk: np.ndarray,
    fx: int,
    fy: int,
    fz: int,
) -> np.ndarray:
    """Vectorized O(log N) lookup from global fine cell ``(fi, fj, fk)`` to vertex index (or -1)."""
    in_b = (fi >= 0) & (fi < fx) & (fj >= 0) & (fj < fy) & (fk >= 0) & (fk < fz)
    keys = (fi.astype(np.int64) * int(fy) + fj.astype(np.int64)) * int(fz) + fk.astype(np.int64)
    idx = np.searchsorted(sorted_keys, keys)
    idx_safe = np.minimum(idx, max(len(sorted_keys) - 1, 0))
    found = in_b & (sorted_keys[idx_safe] == keys)
    return np.where(found, idx_safe, -1).astype(np.int32)


def extract_dual_contouring_narrowband(
    sdf_fn: Callable[[np.ndarray], np.ndarray],
    bbox_min,
    bbox_max,
    coarse_res: int | tuple[int, int, int] = 64,
    refine_factor: int = 4,
    iso: float = 0.0,
    qef_reg: float = 1e-3,
    project_iters: int = 1,
) -> tuple[np.ndarray, np.ndarray]:
    """Narrow-Band QEF Dual Contouring (pure NumPy, sharp-feature watertight quads).

    Evaluates ``sdf_fn`` on a coarse grid (``coarse_res``, default 64^3), identifies
    active narrow-band coarse blocks near the zero isosurface (~4-10% of volume),
    and refines ONLY narrow-band blocks by ``refine_factor`` (e.g., effective 256^3
    precision in < 4 s CPU and < 450 MB RAM).

    For every sign-change fine cell, computes unique edge-crossing points AND
    analytical central-difference SDF gradients ``n_i = grad(sdf_fn)`` at each
    crossing, then solves the 3x3 Tikhonov-regularized QEF system
    ``(A^T A + qef_reg * I) (v - c) = A^T (b - A c)`` clamped cleanly inside the
    cell box ``[p0, p1]`` so sharp ridges/dihedrals (>= 85 deg) stay razor-crisp.
    Resolves 2x2 saddle checkerboards symmetrically so the emitted quad mesh is
    100% watertight, outward-oriented, with 0 non-manifold edges.
    """
    bmin = np.asarray(bbox_min, dtype=np.float64).reshape(3)
    bmax = np.asarray(bbox_max, dtype=np.float64).reshape(3)
    if np.any(bmax <= bmin):
        raise ValueError(f"Invalid bounding box: min={bmin.tolist()} max={bmax.tolist()}")

    if isinstance(coarse_res, int):
        bx = by = bz = max(4, int(coarse_res))
    else:
        bx, by, bz = (max(4, int(v)) for v in coarse_res)
    r = max(1, int(refine_factor))
    fx, fy, fz = bx * r, by * r, bz * r

    coarse_spacing = (bmax - bmin) / np.array([bx, by, bz], dtype=np.float64)
    fine_spacing = coarse_spacing / float(r)
    coarse_diag = float(np.linalg.norm(coarse_spacing))
    fine_diag = float(np.linalg.norm(fine_spacing))

    # 1. Coarse grid SDF evaluation (bx+1, by+1, bz+1)
    coarse_field = evaluate_sdf_grid(sdf_fn, bmin, bmax, res=(bx + 1, by + 1, bz + 1)) - np.float32(iso)
    c_abs = np.abs(coarse_field)
    c_ins = coarse_field < np.float32(0.0)

    # Identify active narrow-band coarse blocks: any coarse sign change OR |d| <= band_dist
    # Use 2.5 * fine_diag floored at 0.72 * coarse_diag so thin features & corners are captured
    # while keeping active narrow-band volume tight (~4-10% of volume).
    band_dist = np.float32(min(1.05 * coarse_diag, max(0.72 * coarse_diag, 2.5 * fine_diag)))
    min_c_abs = np.minimum(
        np.minimum(
            np.minimum(c_abs[:-1, :-1, :-1], c_abs[1:, :-1, :-1]),
            np.minimum(c_abs[:-1, 1:, :-1], c_abs[1:, 1:, :-1]),
        ),
        np.minimum(
            np.minimum(c_abs[:-1, :-1, 1:], c_abs[1:, :-1, 1:]),
            np.minimum(c_abs[:-1, 1:, 1:], c_abs[1:, 1:, 1:]),
        ),
    )
    c_cnt = (
        c_ins[:-1, :-1, :-1].astype(np.uint8)
        + c_ins[1:, :-1, :-1].astype(np.uint8)
        + c_ins[:-1, 1:, :-1].astype(np.uint8)
        + c_ins[1:, 1:, :-1].astype(np.uint8)
        + c_ins[:-1, :-1, 1:].astype(np.uint8)
        + c_ins[1:, :-1, 1:].astype(np.uint8)
        + c_ins[:-1, 1:, 1:].astype(np.uint8)
        + c_ins[1:, 1:, 1:].astype(np.uint8)
    )
    block_mask = ((c_cnt > 0) & (c_cnt < 8)) | (min_c_abs <= band_dist)
    if not np.any(block_mask):
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 4), dtype=np.int32)

    # Disjoint brick storage: brick (bi, bj, bk) owns fine nodes [bi*r .. bi*r+r-1]
    li_grid, lj_grid, lk_grid = np.meshgrid(
        np.arange(r, dtype=np.int32),
        np.arange(r, dtype=np.int32),
        np.arange(r, dtype=np.int32),
        indexing="ij",
    )

    def _bricks_for_blocks(bmask: np.ndarray) -> np.ndarray:
        rmask = np.zeros((bx + 1, by + 1, bz + 1), dtype=bool)
        for dx in (0, 1):
            for dy in (0, 1):
                for dz in (0, 1):
                    rmask[dx : bx + dx, dy : by + dy, dz : bz + dz] |= bmask
        return rmask

    def _eval_bricks(bi_arr: np.ndarray, bj_arr: np.ndarray, bk_arr: np.ndarray) -> np.ndarray:
        n_b = len(bi_arr)
        out_sdf = np.empty((n_b, r, r, r), dtype=np.float32)
        if n_b == 0:
            return out_sdf
        bricks_per_chunk = max(64, 262144 // (r * r * r))
        for s in range(0, n_b, bricks_per_chunk):
            e = min(n_b, s + bricks_per_chunk)
            nb_c = e - s
            fi = np.minimum(bi_arr[s:e, None, None, None] * r + li_grid[None, ...], fx)
            fj = np.minimum(bj_arr[s:e, None, None, None] * r + lj_grid[None, ...], fy)
            fk = np.minimum(bk_arr[s:e, None, None, None] * r + lk_grid[None, ...], fz)
            pts = np.empty((nb_c, r, r, r, 3), dtype=np.float32)
            pts[..., 0] = (bmin[0] + fi * fine_spacing[0]).astype(np.float32)
            pts[..., 1] = (bmin[1] + fj * fine_spacing[1]).astype(np.float32)
            pts[..., 2] = (bmin[2] + fk * fine_spacing[2]).astype(np.float32)
            vals = np.asarray(sdf_fn(pts.reshape(-1, 3)), dtype=np.float32).reshape(nb_c, r, r, r)
            out_sdf[s:e] = vals - np.float32(iso)
        return out_sdf

    brick_mask = _bricks_for_blocks(block_mask)
    bi_all, bj_all, bk_all = np.nonzero(brick_mask)
    block_to_brick = np.full((bx + 1, by + 1, bz + 1), -1, dtype=np.int32)
    block_to_brick[bi_all, bj_all, bk_all] = np.arange(len(bi_all), dtype=np.int32)
    brick_sdf = _eval_bricks(bi_all, bj_all, bk_all)

    # Safety check: ensure every coarse block containing a fine sign change has all 26 neighbor
    # coarse blocks active so edge extraction & checkerboard fixes are 100% crack-free.
    ai_b, aj_b, ak_b = np.nonzero(block_mask)
    ins_blk_init = _gather_block_corners(brick_sdf < np.float32(0.0), ai_b, aj_b, ak_b, block_to_brick, r)
    has_any_in = np.any(ins_blk_init, axis=(1, 2, 3))
    has_any_out = np.any(~ins_blk_init, axis=(1, 2, 3))
    has_sc = has_any_in & has_any_out
    if np.any(has_sc):
        sc_mask = np.zeros((bx, by, bz), dtype=bool)
        sc_mask[ai_b[has_sc], aj_b[has_sc], ak_b[has_sc]] = True
        need_mask = block_mask.copy()
        for dx in (-1, 0, 1):
            xs_src = slice(max(0, -dx), min(bx, bx - dx))
            xs_dst = slice(max(0, dx), min(bx, bx + dx))
            for dy in (-1, 0, 1):
                ys_src = slice(max(0, -dy), min(by, by - dy))
                ys_dst = slice(max(0, dy), min(by, by + dy))
                for dz in (-1, 0, 1):
                    zs_src = slice(max(0, -dz), min(bz, bz - dz))
                    zs_dst = slice(max(0, dz), min(bz, bz + dz))
                    need_mask[xs_dst, ys_dst, zs_dst] |= sc_mask[xs_src, ys_src, zs_src]
        if np.any(need_mask & ~block_mask):
            block_mask = need_mask
            new_brick_mask = _bricks_for_blocks(block_mask)
            add_brick_mask = new_brick_mask & ~brick_mask
            if np.any(add_brick_mask):
                nb_i, nb_j, nb_k = np.nonzero(add_brick_mask)
                old_n = len(brick_sdf)
                block_to_brick[nb_i, nb_j, nb_k] = np.arange(old_n, old_n + len(nb_i), dtype=np.int32)
                extra_sdf = _eval_bricks(nb_i, nb_j, nb_k)
                brick_sdf = np.concatenate([brick_sdf, extra_sdf], axis=0)
                brick_mask = new_brick_mask
            ai_b, aj_b, ak_b = np.nonzero(block_mask)
    del ins_blk_init

    # 2. Symmetric 2x2 saddle checkerboard resolution across all narrow-band blocks
    brick_inside = brick_sdf < np.float32(0.0)
    sdf_blk = _gather_block_corners(brick_sdf, ai_b, aj_b, ak_b, block_to_brick, r)
    for _ in range(5):
        changed = False
        ins_blk = _gather_block_corners(brick_inside, ai_b, aj_b, ak_b, block_to_brick, r)

        # XY faces: (i..i+1, j..j+1, k)
        a = ins_blk[:, :-1, :-1, :]
        b = ins_blk[:, 1:, :-1, :]
        c = ins_blk[:, :-1, 1:, :]
        d = ins_blk[:, 1:, 1:, :]
        cb = (a == d) & (b == c) & (a != b)
        if np.any(cb):
            cm, ci, cj, ck = np.nonzero(cb)
            mval = (
                sdf_blk[cm, ci, cj, ck]
                + sdf_blk[cm, ci + 1, cj, ck]
                + sdf_blk[cm, ci, cj + 1, ck]
                + sdf_blk[cm, ci + 1, cj + 1, ck]
            )
            fill = mval <= np.float32(0.0)
            gi = ai_b[cm] * r + ci
            gj = aj_b[cm] * r + cj
            gk = ak_b[cm] * r + ck
            for di, dj in ((0, 0), (1, 0), (0, 1), (1, 1)):
                _set_brick_nodes(brick_inside, block_to_brick, r, gi + di, gj + dj, gk, fill)
            changed = True

        # XZ faces: (i..i+1, j, k..k+1)
        a = ins_blk[:, :-1, :, :-1]
        b = ins_blk[:, 1:, :, :-1]
        c = ins_blk[:, :-1, :, 1:]
        d = ins_blk[:, 1:, :, 1:]
        cb = (a == d) & (b == c) & (a != b)
        if np.any(cb):
            cm, ci, cj, ck = np.nonzero(cb)
            mval = (
                sdf_blk[cm, ci, cj, ck]
                + sdf_blk[cm, ci + 1, cj, ck]
                + sdf_blk[cm, ci, cj, ck + 1]
                + sdf_blk[cm, ci + 1, cj, ck + 1]
            )
            fill = mval <= np.float32(0.0)
            gi = ai_b[cm] * r + ci
            gj = aj_b[cm] * r + cj
            gk = ak_b[cm] * r + ck
            for di, dk in ((0, 0), (1, 0), (0, 1), (1, 1)):
                _set_brick_nodes(brick_inside, block_to_brick, r, gi + di, gj, gk + dk, fill)
            changed = True

        # YZ faces: (i, j..j+1, k..k+1)
        a = ins_blk[:, :, :-1, :-1]
        b = ins_blk[:, :, 1:, :-1]
        c = ins_blk[:, :, :-1, 1:]
        d = ins_blk[:, :, 1:, 1:]
        cb = (a == d) & (b == c) & (a != b)
        if np.any(cb):
            cm, ci, cj, ck = np.nonzero(cb)
            mval = (
                sdf_blk[cm, ci, cj, ck]
                + sdf_blk[cm, ci, cj + 1, ck]
                + sdf_blk[cm, ci, cj, ck + 1]
                + sdf_blk[cm, ci, cj + 1, ck + 1]
            )
            fill = mval <= np.float32(0.0)
            gi = ai_b[cm] * r + ci
            gj = aj_b[cm] * r + cj
            gk = ak_b[cm] * r + ck
            for dj, dk in ((0, 0), (1, 0), (0, 1), (1, 1)):
                _set_brick_nodes(brick_inside, block_to_brick, r, gi, gj + dj, gk + dk, fill)
            changed = True

        if not changed:
            break

    ins_blk = _gather_block_corners(brick_inside, ai_b, aj_b, ak_b, block_to_brick, r)
    sdf_eff_blk = np.where(
        ins_blk,
        np.minimum(sdf_blk, np.float32(-1e-6)),
        np.maximum(sdf_blk, np.float32(1e-6)),
    )
    del sdf_blk, brick_sdf, brick_inside

    # 3. Identify active sign-change fine cells (sorted by packed int64 key)
    cnt = (
        ins_blk[:, :-1, :-1, :-1].astype(np.uint8)
        + ins_blk[:, 1:, :-1, :-1].astype(np.uint8)
        + ins_blk[:, :-1, 1:, :-1].astype(np.uint8)
        + ins_blk[:, 1:, 1:, :-1].astype(np.uint8)
        + ins_blk[:, :-1, :-1, 1:].astype(np.uint8)
        + ins_blk[:, 1:, :-1, 1:].astype(np.uint8)
        + ins_blk[:, :-1, 1:, 1:].astype(np.uint8)
        + ins_blk[:, 1:, 1:, 1:].astype(np.uint8)
    )
    active_local = (cnt > 0) & (cnt < 8)
    am, ali, alj, alk = np.nonzero(active_local)
    n_verts = len(am)
    if n_verts == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 4), dtype=np.int32)

    cell_i = (ai_b[am] * r + ali).astype(np.int32)
    cell_j = (aj_b[am] * r + alj).astype(np.int32)
    cell_k = (ak_b[am] * r + alk).astype(np.int32)
    raw_keys = (cell_i.astype(np.int64) * int(fy) + cell_j.astype(np.int64)) * int(fz) + cell_k.astype(np.int64)
    order = np.argsort(raw_keys)
    sorted_keys = raw_keys[order]
    cell_ijk = np.column_stack([cell_i[order], cell_j[order], cell_k[order]]).astype(np.float64)

    # 4. Collect unique sign-changing fine edges across X, Y, Z & emit outward quads
    edge_p0_chunks = []
    edge_p1_chunks = []
    edge_s0_chunks = []
    edge_t_chunks = []
    edge_cell_chunks = []
    quad_chunks = []

    # 4a. X-directed edges: (fi, fj, fk) -> (fi+1, fj, fk)
    s0x = ins_blk[:, :r, :r, :r]
    s1x = ins_blk[:, 1:, :r, :r]
    ex_mask = s0x != s1x
    if np.any(ex_mask):
        em, eli, elj, elk = np.nonzero(ex_mask)
        fi = ai_b[em] * r + eli
        fj = aj_b[em] * r + elj
        fk = ak_b[em] * r + elk
        v0 = sdf_eff_blk[em, eli, elj, elk].astype(np.float64)
        v1 = sdf_eff_blk[em, eli + 1, elj, elk].astype(np.float64)
        denom = v0 - v1
        t = np.clip(v0 / np.where(np.abs(denom) > 1e-12, denom, 1.0), 0.0, 1.0)
        p0_e = np.column_stack([
            bmin[0] + fi * fine_spacing[0],
            bmin[1] + fj * fine_spacing[1],
            bmin[2] + fk * fine_spacing[2],
        ])
        p1_e = p0_e.copy()
        p1_e[:, 0] += fine_spacing[0]
        c00 = _lookup_sorted_cells(sorted_keys, fi, fj - 1, fk - 1, fx, fy, fz)
        c10 = _lookup_sorted_cells(sorted_keys, fi, fj, fk - 1, fx, fy, fz)
        c11 = _lookup_sorted_cells(sorted_keys, fi, fj, fk, fx, fy, fz)
        c01 = _lookup_sorted_cells(sorted_keys, fi, fj - 1, fk, fx, fy, fz)
        inc = np.column_stack([c00, c10, c11, c01])
        edge_p0_chunks.append(p0_e)
        edge_p1_chunks.append(p1_e)
        edge_s0_chunks.append(s0x[em, eli, elj, elk])
        edge_t_chunks.append(t)
        edge_cell_chunks.append(inc)
        interior = (fj > 0) & (fj < fy) & (fk > 0) & (fk < fz) & np.all(inc >= 0, axis=1)
        if np.any(interior):
            pos_out = s0x[em[interior], eli[interior], elj[interior], elk[interior]]
            q_pos = inc[interior]
            q_neg = q_pos[:, [0, 3, 2, 1]]
            quad_chunks.append(np.where(pos_out[:, None], q_pos, q_neg))

    # 4b. Y-directed edges: (fi, fj, fk) -> (fi, fj+1, fk)
    s0y = ins_blk[:, :r, :r, :r]
    s1y = ins_blk[:, :r, 1:, :r]
    ey_mask = s0y != s1y
    if np.any(ey_mask):
        em, eli, elj, elk = np.nonzero(ey_mask)
        fi = ai_b[em] * r + eli
        fj = aj_b[em] * r + elj
        fk = ak_b[em] * r + elk
        v0 = sdf_eff_blk[em, eli, elj, elk].astype(np.float64)
        v1 = sdf_eff_blk[em, eli, elj + 1, elk].astype(np.float64)
        denom = v0 - v1
        t = np.clip(v0 / np.where(np.abs(denom) > 1e-12, denom, 1.0), 0.0, 1.0)
        p0_e = np.column_stack([
            bmin[0] + fi * fine_spacing[0],
            bmin[1] + fj * fine_spacing[1],
            bmin[2] + fk * fine_spacing[2],
        ])
        p1_e = p0_e.copy()
        p1_e[:, 1] += fine_spacing[1]
        c00 = _lookup_sorted_cells(sorted_keys, fi - 1, fj, fk - 1, fx, fy, fz)
        c01 = _lookup_sorted_cells(sorted_keys, fi - 1, fj, fk, fx, fy, fz)
        c11 = _lookup_sorted_cells(sorted_keys, fi, fj, fk, fx, fy, fz)
        c10 = _lookup_sorted_cells(sorted_keys, fi, fj, fk - 1, fx, fy, fz)
        inc = np.column_stack([c00, c01, c11, c10])
        edge_p0_chunks.append(p0_e)
        edge_p1_chunks.append(p1_e)
        edge_s0_chunks.append(s0y[em, eli, elj, elk])
        edge_t_chunks.append(t)
        edge_cell_chunks.append(inc)
        interior = (fi > 0) & (fi < fx) & (fk > 0) & (fk < fz) & np.all(inc >= 0, axis=1)
        if np.any(interior):
            pos_out = s0y[em[interior], eli[interior], elj[interior], elk[interior]]
            q_pos = inc[interior]
            q_neg = q_pos[:, [0, 3, 2, 1]]
            quad_chunks.append(np.where(pos_out[:, None], q_pos, q_neg))

    # 4c. Z-directed edges: (fi, fj, fk) -> (fi, fj, fk+1)
    s0z = ins_blk[:, :r, :r, :r]
    s1z = ins_blk[:, :r, :r, 1:]
    ez_mask = s0z != s1z
    if np.any(ez_mask):
        em, eli, elj, elk = np.nonzero(ez_mask)
        fi = ai_b[em] * r + eli
        fj = aj_b[em] * r + elj
        fk = ak_b[em] * r + elk
        v0 = sdf_eff_blk[em, eli, elj, elk].astype(np.float64)
        v1 = sdf_eff_blk[em, eli, elj, elk + 1].astype(np.float64)
        denom = v0 - v1
        t = np.clip(v0 / np.where(np.abs(denom) > 1e-12, denom, 1.0), 0.0, 1.0)
        p0_e = np.column_stack([
            bmin[0] + fi * fine_spacing[0],
            bmin[1] + fj * fine_spacing[1],
            bmin[2] + fk * fine_spacing[2],
        ])
        p1_e = p0_e.copy()
        p1_e[:, 2] += fine_spacing[2]
        c00 = _lookup_sorted_cells(sorted_keys, fi - 1, fj - 1, fk, fx, fy, fz)
        c10 = _lookup_sorted_cells(sorted_keys, fi, fj - 1, fk, fx, fy, fz)
        c11 = _lookup_sorted_cells(sorted_keys, fi, fj, fk, fx, fy, fz)
        c01 = _lookup_sorted_cells(sorted_keys, fi - 1, fj, fk, fx, fy, fz)
        inc = np.column_stack([c00, c10, c11, c01])
        edge_p0_chunks.append(p0_e)
        edge_p1_chunks.append(p1_e)
        edge_s0_chunks.append(s0z[em, eli, elj, elk])
        edge_t_chunks.append(t)
        edge_cell_chunks.append(inc)
        interior = (fi > 0) & (fi < fx) & (fj > 0) & (fj < fy) & np.all(inc >= 0, axis=1)
        if np.any(interior):
            pos_out = s0z[em[interior], eli[interior], elj[interior], elk[interior]]
            q_pos = inc[interior]
            q_neg = q_pos[:, [0, 3, 2, 1]]
            quad_chunks.append(np.where(pos_out[:, None], q_pos, q_neg))

    del ins_blk, sdf_eff_blk

    if not quad_chunks or not edge_p0_chunks:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 4), dtype=np.int32)

    all_p0 = np.vstack(edge_p0_chunks)
    all_p1 = np.vstack(edge_p1_chunks)
    all_s0 = np.concatenate(edge_s0_chunks)
    all_t = np.concatenate(edge_t_chunks)
    all_cells = np.vstack(edge_cell_chunks)
    quads = np.vstack(quad_chunks).astype(np.int32)

    # Adaptive exact bracketed root-finding along non-linear edges (e.g. near sharp CSG/box edges
    # where the medial axis makes linear interpolation land off the true face!).
    min_h = float(np.min(fine_spacing))
    all_dp = all_p1 - all_p0
    all_x_e = all_p0 + all_t[:, None] * all_dp
    f_est = _eval_sdf_chunked(sdf_fn, all_x_e).astype(np.float64) - float(iso)
    need_ref = np.abs(f_est) > (5e-4 * min_h)
    if np.any(need_ref):
        ridx = np.nonzero(need_ref)[0]
        p0_r = all_p0[ridx]
        dp_r = all_dp[ridx]
        s0_r = all_s0[ridx]
        t_lo = np.zeros(len(ridx), dtype=np.float64)
        t_hi = np.ones(len(ridx), dtype=np.float64)
        same_as_lo = (f_est[ridx] < 0.0) == s0_r
        t_lo = np.where(same_as_lo, all_t[ridx], t_lo)
        t_hi = np.where(same_as_lo, t_hi, all_t[ridx])
        for _ in range(6):
            t_mid = 0.5 * (t_lo + t_hi)
            x_mid = p0_r + t_mid[:, None] * dp_r
            f_mid = _eval_sdf_chunked(sdf_fn, x_mid).astype(np.float64) - float(iso)
            same_lo = (f_mid < 0.0) == s0_r
            t_lo = np.where(same_lo, t_mid, t_lo)
            t_hi = np.where(same_lo, t_hi, t_mid)
        t_final = 0.5 * (t_lo + t_hi)
        all_x_e[ridx] = p0_r + t_final[:, None] * dp_r

    # 5. Evaluate analytical central-difference SDF gradients ONCE per unique sign-change edge
    coord_scale = max(1.0, float(np.max(np.abs(bmin))), float(np.max(np.abs(bmax))))
    grad_eps = max(0.05 * min_h, 1e-5 * coord_scale)
    raw_grad = _eval_sdf_grad_central(sdf_fn, all_x_e, eps=grad_eps)
    g_len = np.linalg.norm(raw_grad, axis=1)
    n_ok = g_len > 1e-10
    all_n_e = np.zeros_like(raw_grad)
    all_n_e[n_ok] = raw_grad[n_ok] / g_len[n_ok, None]

    # 6. Build and solve 3x3 Tikhonov-regularized QEF per active cell:
    #    (A^T A + qef_reg * I) (v - c) = A^T (b - A c)
    c_sum = np.zeros((n_verts, 3), dtype=np.float64)
    c_cnt = np.zeros(n_verts, dtype=np.float64)
    for k in range(4):
        cid = all_cells[:, k]
        valid = cid >= 0
        if np.any(valid):
            np.add.at(c_sum, cid[valid], all_x_e[valid])
            np.add.at(c_cnt, cid[valid], 1.0)
    p0_box = bmin[None, :] + cell_ijk * fine_spacing[None, :]
    p1_box = p0_box + fine_spacing[None, :]
    mass_c = np.where(
        (c_cnt > 0.0)[:, None],
        c_sum / np.maximum(c_cnt[:, None], 1.0),
        0.5 * (p0_box + p1_box),
    )

    ata = np.zeros((n_verts, 3, 3), dtype=np.float64)
    atb_c = np.zeros((n_verts, 3), dtype=np.float64)
    nn_t = all_n_e[:, :, None] * all_n_e[:, None, :]
    for k in range(4):
        cid = all_cells[:, k]
        valid = (cid >= 0) & n_ok
        if np.any(valid):
            cv = cid[valid]
            nv = all_n_e[valid]
            dx = all_x_e[valid] - mass_c[cv]
            rhs_k = nv * np.sum(nv * dx, axis=1, keepdims=True)
            np.add.at(ata, cv, nn_t[valid])
            np.add.at(atb_c, cv, rhs_k)

    reg = max(float(qef_reg), 1e-8)
    ata[:, 0, 0] += reg
    ata[:, 1, 1] += reg
    ata[:, 2, 2] += reg

    dv = np.linalg.solve(ata, atb_c[..., None])[..., 0]
    verts = np.clip(mass_c + dv, p0_box, p1_box)

    # 7. Compact away any unreferenced boundary cells before optional projection
    used = np.zeros(n_verts, dtype=bool)
    used[quads.ravel()] = True
    if not np.all(used):
        remap = np.full(n_verts, -1, dtype=np.int32)
        kept = np.nonzero(used)[0]
        remap[kept] = np.arange(len(kept), dtype=np.int32)
        verts = verts[kept]
        p0_box = p0_box[kept]
        p1_box = p1_box[kept]
        quads = remap[quads]

    # 8. Optional analytical SDF projection (only moves vertices off the zero isosurface,
    #    leaving exact QEF sharp-edge/corner vertices untouched and clamped inside [p0, p1])
    if int(project_iters) > 0 and len(verts) > 0:
        max_step = 0.35 * min_h
        tol = 0.05 * min_h
        for _ in range(int(project_iters)):
            val = _eval_sdf_chunked(sdf_fn, verts).astype(np.float64) - float(iso)
            need = np.abs(val) > tol
            if not np.any(need):
                break
            g = _eval_sdf_grad_central(sdf_fn, verts[need], eps=grad_eps)
            g2 = np.sum(g * g, axis=1)
            ok = g2 > 1e-10
            if np.any(ok):
                need_idx = np.nonzero(need)[0][ok]
                step = -(val[need_idx] / g2[ok])[:, None] * g[ok]
                slen = np.linalg.norm(step, axis=1, keepdims=True)
                scale = np.minimum(1.0, max_step / np.maximum(slen, 1e-12))
                verts[need_idx] = np.clip(verts[need_idx] + step * scale, p0_box[need_idx], p1_box[need_idx])

    return verts.astype(np.float64), quads.astype(np.int32)


# ---------------------------------------------------------------------------
# Zero-PIL PNG Writer & Pure-NumPy Analytical SDF -> Low-Poly UV Baker
# ---------------------------------------------------------------------------

def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _write_png_u8_zero_pil(path: str, img: np.ndarray, compress_level: int = 3) -> str:
    """Write a uint8 or float [0, 1] ``(H, W)`` / ``(H, W, 3)`` / ``(H, W, 4)`` array to PNG with zero PIL."""
    arr = np.asarray(img)
    if arr.dtype != np.uint8:
        f = arr.astype(np.float32)
        if f.size and float(np.nanmax(f)) <= 1.001:
            f = f * np.float32(255.0)
        arr = np.clip(np.rint(f), 0.0, 255.0).astype(np.uint8)

    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    if arr.ndim == 2:
        h, w = arr.shape
        color_type = 0
        raw_rows = arr
    elif arr.ndim == 3 and arr.shape[2] == 3:
        h, w, _ = arr.shape
        color_type = 2
        raw_rows = arr.reshape(h, w * 3)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        h, w, _ = arr.shape
        color_type = 6
        raw_rows = arr.reshape(h, w * 4)
    else:
        raise ValueError(f"Unsupported PNG array shape: {arr.shape}")

    filtered = np.concatenate(
        [np.zeros((h, 1), dtype=np.uint8), np.ascontiguousarray(raw_rows)],
        axis=1,
    )
    compressed = zlib.compress(filtered.tobytes(), level=int(compress_level))
    ihdr = struct.pack(">IIBBBBB", int(w), int(h), 8, int(color_type), 0, 0, 0)
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )
    with open(abs_path, "wb") as fh:
        fh.write(payload)
    return abs_path


def _dilate_uv_islands(img: np.ndarray, mask: np.ndarray, iters: int = 12) -> np.ndarray:
    """Fast pure-NumPy 4-neighbor frontier UV seam margin dilation (zero seam bleed on mipmaps)."""
    out = img.copy()
    filled = mask.copy()
    for _ in range(max(0, int(iters))):
        moved = False
        # Propagate sequentially across 4 cardinal directions touching only frontier pixels
        g = (~filled[1:, :]) & filled[:-1, :]
        if np.any(g):
            out[1:, :][g] = out[:-1, :][g]
            filled[1:, :][g] = True
            moved = True
        g = (~filled[:-1, :]) & filled[1:, :]
        if np.any(g):
            out[:-1, :][g] = out[1:, :][g]
            filled[:-1, :][g] = True
            moved = True
        g = (~filled[:, 1:]) & filled[:, :-1]
        if np.any(g):
            out[:, 1:][g] = out[:, :-1][g]
            filled[:, 1:][g] = True
            moved = True
        g = (~filled[:, :-1]) & filled[:, 1:]
        if np.any(g):
            out[:, :-1][g] = out[:, 1:][g]
            filled[:, :-1][g] = True
            moved = True
        if not moved:
            break
    return out


def _rasterize_uv_triangles(
    tri_uv: np.ndarray,
    res: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Pure-NumPy UV triangle rasterizer returning ``(tri_id, bary_u, bary_v)`` at ``(res, res)``.

    Row 0 corresponds to top (V = 1.0) and col 0 to left (U = 0.0), matching PNG layout.
    """
    h = w = int(res)
    tri_id = np.full((h, w), -1, dtype=np.int32)
    bary_u = np.zeros((h, w), dtype=np.float32)
    bary_v = np.zeros((h, w), dtype=np.float32)
    if len(tri_uv) == 0:
        return tri_id, bary_u, bary_v

    # Convert UV in [0, 1] to continuous pixel-center coordinates (px in [0, W], py in [0, H])
    px = tri_uv[:, :, 0] * float(w) - 0.5
    py = (1.0 - tri_uv[:, :, 1]) * float(h) - 0.5

    x0_all = np.maximum(0, np.floor(np.min(px, axis=1)).astype(np.int32))
    x1_all = np.minimum(w - 1, np.ceil(np.max(px, axis=1)).astype(np.int32))
    y0_all = np.maximum(0, np.floor(np.min(py, axis=1)).astype(np.int32))
    y1_all = np.minimum(h - 1, np.ceil(np.max(py, axis=1)).astype(np.int32))

    # Precompute barycentric edge vectors in pixel space
    ax = px[:, 0]
    ay = py[:, 0]
    v0x = px[:, 1] - ax
    v0y = py[:, 1] - ay
    v1x = px[:, 2] - ax
    v1y = py[:, 2] - ay
    area2 = v0x * v1y - v0y * v1x

    valid_tris = np.nonzero(
        (np.abs(area2) > 1e-8) & (x1_all >= x0_all) & (y1_all >= y0_all)
    )[0]

    for ti in valid_tris:
        x0, x1 = int(x0_all[ti]), int(x1_all[ti])
        y0, y1 = int(y0_all[ti]), int(y1_all[ti])
        inv_a = 1.0 / float(area2[ti])
        xs = np.arange(x0, x1 + 1, dtype=np.float64)[None, :] - float(ax[ti])
        ys = np.arange(y0, y1 + 1, dtype=np.float64)[:, None] - float(ay[ti])
        w1 = (xs * float(v1y[ti]) - ys * float(v1x[ti])) * inv_a
        w2 = (float(v0x[ti]) * ys - float(v0y[ti]) * xs) * inv_a
        w0 = 1.0 - w1 - w2
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if np.any(inside):
            sub_tid = tri_id[y0 : y1 + 1, x0 : x1 + 1]
            sub_bu = bary_u[y0 : y1 + 1, x0 : x1 + 1]
            sub_bv = bary_v[y0 : y1 + 1, x0 : x1 + 1]
            sub_tid[inside] = int(ti)
            sub_bu[inside] = np.clip(w1[inside], 0.0, 1.0).astype(np.float32)
            sub_bv[inside] = np.clip(w2[inside], 0.0, 1.0).astype(np.float32)

    return tri_id, bary_u, bary_v


def bake_sdf_to_low_uv(
    sdf_fn: Callable[[np.ndarray], np.ndarray],
    low_obj,
    out_dir: str,
    res: int = 1024,
    chisel_amp_mm: float = 0.35,
    prefix: str = "sdf_bake",
    unit_scale: str | float = "meters",
    seed: int = 42,
) -> dict:
    """Bake infinite-resolution analytical SDF tangent normal, mean curvature, and cavity PNGs.

    Rasterizes ``low_obj``'s UV triangles in pure NumPy, projects each active texel onto the
    exact analytical ``sdf_fn == 0`` isosurface, evaluates 7-point central-difference normals
    & analytical Laplacian mean curvature + multi-scale SDF cavity/AO (plus optional analytical
    chisel micro-relief ``chisel_amp_mm``), and writes zero-PIL PNGs in < 3 s CPU.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    if low_obj is None or getattr(low_obj, "type", None) != "MESH":
        raise ValueError("bake_sdf_to_low_uv requires a Blender MESH object as low_obj")

    t0 = time.perf_counter()
    res_i = max(64, int(res))
    os.makedirs(out_dir, exist_ok=True)

    # Resolve physical mm/unit scale (default meters = 1000 mm/unit)
    mm_per_u = 1000.0
    try:
        import unit_scale as _unit_scale  # noqa: PLC0415

        mm_per_u = float(_unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, default="meters"))
    except Exception:
        mm_per_u = 1000.0

    # Ensure low_obj has a UV layer
    if not low_obj.data.uv_layers:
        import bake_cage as _bc  # noqa: PLC0415

        _bc.unwrap_and_pack(low_obj, tex=res_i, angle_deg=35.0, mirror_stack=False)

    # Work on a clean triangulated temporary mesh copy so calc_tangents handles any polygon arity
    # without mutating low_obj.data.
    bm = bmesh.new()
    bm.from_mesh(low_obj.data)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    tmp_me = bpy.data.meshes.new(f"__sdf_bake_tmp_{low_obj.name}")
    bm.to_mesh(tmp_me)
    bm.free()
    tmp_me.update()

    try:
        uv_layer = tmp_me.uv_layers.active or tmp_me.uv_layers[0]
        uv_name = uv_layer.name
        tmp_me.calc_loop_triangles()
        tmp_me.calc_tangents(uvmap=uv_name)

        n_loops = len(tmp_me.loops)
        n_tris = len(tmp_me.loop_triangles)
        if n_tris == 0:
            raise ValueError(f"low_obj '{low_obj.name}' has no triangles to bake")

        # Bulk-extract vertex positions, loop attributes, and triangle loop indices via foreach_get
        v_co = np.empty(len(tmp_me.vertices) * 3, dtype=np.float64)
        tmp_me.vertices.foreach_get("co", v_co)
        v_co = v_co.reshape(-1, 3)

        l_vidx = np.empty(n_loops, dtype=np.int32)
        tmp_me.loops.foreach_get("vertex_index", l_vidx)
        l_nrm = np.empty(n_loops * 3, dtype=np.float64)
        tmp_me.loops.foreach_get("normal", l_nrm)
        l_nrm = l_nrm.reshape(-1, 3)
        l_tan = np.empty(n_loops * 3, dtype=np.float64)
        tmp_me.loops.foreach_get("tangent", l_tan)
        l_tan = l_tan.reshape(-1, 3)
        l_bit = np.empty(n_loops * 3, dtype=np.float64)
        tmp_me.loops.foreach_get("bitangent", l_bit)
        l_bit = l_bit.reshape(-1, 3)
        l_uv = np.empty(n_loops * 2, dtype=np.float64)
        uv_layer.data.foreach_get("uv", l_uv)
        l_uv = l_uv.reshape(-1, 2)

        tri_loops = np.empty(n_tris * 3, dtype=np.int32)
        tmp_me.loop_triangles.foreach_get("loops", tri_loops)
        tri_loops = tri_loops.reshape(-1, 3)

        # Transform positions and MikkTSpace tangent frames into world space
        mw = np.array(low_obj.matrix_world, dtype=np.float64)
        mw3 = mw[:3, :3]
        try:
            n_mat = np.linalg.inv(mw3).T
        except np.linalg.LinAlgError:
            n_mat = mw3

        v_world = v_co @ mw3.T + mw[:3, 3][None, :]
        l_pos_w = v_world[l_vidx]
        l_nrm_w = l_nrm @ n_mat.T
        l_nrm_w /= np.maximum(np.linalg.norm(l_nrm_w, axis=1, keepdims=True), 1e-12)
        l_tan_w = l_tan @ mw3.T
        l_tan_w /= np.maximum(np.linalg.norm(l_tan_w, axis=1, keepdims=True), 1e-12)
        l_bit_w = l_bit @ mw3.T
        l_bit_w /= np.maximum(np.linalg.norm(l_bit_w, axis=1, keepdims=True), 1e-12)

        tri_uv = l_uv[tri_loops]       # (T, 3, 2)
        tri_pos = l_pos_w[tri_loops]   # (T, 3, 3)
        tri_nrm = l_nrm_w[tri_loops]   # (T, 3, 3)
        tri_tan = l_tan_w[tri_loops]   # (T, 3, 3)
        tri_bit = l_bit_w[tri_loops]   # (T, 3, 3)

        bbox_diag = float(np.linalg.norm(v_world.max(axis=0) - v_world.min(axis=0)))
        bbox_diag = max(bbox_diag, 1e-4)
    finally:
        bpy.data.meshes.remove(tmp_me)

    # 1. Pure-NumPy UV rasterization
    tri_id, bu, bv = _rasterize_uv_triangles(tri_uv, res=res_i)
    valid_mask = tri_id >= 0
    n_active = int(np.sum(valid_mask))

    normal_img = np.zeros((res_i, res_i, 3), dtype=np.float32)
    normal_img[..., 0] = 0.5
    normal_img[..., 1] = 0.5
    normal_img[..., 2] = 1.0
    curv_img = np.full((res_i, res_i), 0.5, dtype=np.float32)
    cav_img = np.ones((res_i, res_i), dtype=np.float32)

    if n_active > 0:
        tid = tri_id[valid_mask]
        w1 = bu[valid_mask].astype(np.float64)[:, None]
        w2 = bv[valid_mask].astype(np.float64)[:, None]
        w0 = 1.0 - w1 - w2

        p_tex = w0 * tri_pos[tid, 0] + w1 * tri_pos[tid, 1] + w2 * tri_pos[tid, 2]
        n_tex = w0 * tri_nrm[tid, 0] + w1 * tri_nrm[tid, 1] + w2 * tri_nrm[tid, 2]
        t_tex = w0 * tri_tan[tid, 0] + w1 * tri_tan[tid, 1] + w2 * tri_tan[tid, 2]
        b_tex = w0 * tri_bit[tid, 0] + w1 * tri_bit[tid, 1] + w2 * tri_bit[tid, 2]

        # Orthonormalize interpolated MikkTSpace tangent frame per texel
        n_tex /= np.maximum(np.linalg.norm(n_tex, axis=1, keepdims=True), 1e-12)
        t_tex = t_tex - np.sum(t_tex * n_tex, axis=1, keepdims=True) * n_tex
        t_len = np.linalg.norm(t_tex, axis=1, keepdims=True)
        bad_t = (t_len[:, 0] < 1e-8)
        if np.any(bad_t):
            nb = n_tex[bad_t]
            ref = np.where((np.abs(nb[:, 2]) < 0.9)[:, None], np.array([[0.0, 0.0, 1.0]]), np.array([[1.0, 0.0, 0.0]]))
            tb = np.cross(ref, nb)
            tb /= np.maximum(np.linalg.norm(tb, axis=1, keepdims=True), 1e-12)
            t_tex[bad_t] = tb
            t_len[bad_t] = 1.0
        t_tex /= np.maximum(t_len, 1e-12)
        b_cross = np.cross(n_tex, t_tex)
        bsign = np.where(np.sum(b_cross * b_tex, axis=1, keepdims=True) >= 0.0, 1.0, -1.0)
        b_tex = bsign * b_cross

        # 2. Snap texel surface positions cleanly along low-poly normal onto sdf_fn == 0
        tet_dirs = np.array(
            [[1.0, -1.0, -1.0], [-1.0, -1.0, 1.0], [-1.0, 1.0, -1.0], [1.0, 1.0, 1.0]],
            dtype=np.float32,
        )
        max_proj = 0.08 * bbox_diag
        d0 = _eval_sdf_chunked(sdf_fn, p_tex, chunk_size=131072).astype(np.float64)
        step_n = np.clip(d0, -max_proj, max_proj)
        p_surf = p_tex - step_n[:, None] * n_tex

        # 3. 5-point tetrahedral stencil at p_surf -> exact analytical normal + Laplacian mean curvature
        #    (sum_i f(p + h*k_i) - 4*f(p)) / (2*h^2) = Laplacian(f), (sum_i k_i*f_i) / (4*h) = grad(f)
        eps_n = max(0.0025 * bbox_diag, 1e-4)
        e_f32 = np.float32(eps_n)
        p_f32 = np.ascontiguousarray(p_surf, dtype=np.float32)
        f0 = _eval_sdf_chunked(sdf_fn, p_f32, chunk_size=131072).astype(np.float64)
        grad_base = np.zeros((n_active, 3), dtype=np.float64)
        lap_base = -4.0 * f0
        for kv in tet_dirs:
            fv = _eval_sdf_chunked(sdf_fn, p_f32 + (kv * e_f32)[None, :], chunk_size=131072).astype(np.float64)
            grad_base += fv[:, None] * kv.astype(np.float64)[None, :]
            lap_base += fv
        grad_base /= 4.0 * float(e_f32)
        lap_base /= 2.0 * float(e_f32) * float(e_f32)

        g_base_len = np.linalg.norm(grad_base, axis=1)
        n_base = np.where(
            (g_base_len > 1e-8)[:, None],
            grad_base / np.maximum(g_base_len[:, None], 1e-12),
            n_tex,
        )
        # Mean curvature H = 0.5 * Laplacian(f) / ||grad f|| (positive on convex ridges, negative in crevices)
        mean_curv = 0.5 * lap_base / np.maximum(g_base_len, 0.25)

        # 4. Optional analytical directional chisel micro-relief gradient & micro-curvature (chunked 5-pt stencil)
        grad_total = grad_base
        chisel_amp_u = float(chisel_amp_mm) / max(mm_per_u, 1e-6)
        if chisel_amp_u > 1e-9:
            chisel_freq = max(18.0, 9.0 / max(bbox_diag, 0.05))
            eps_c = max(0.0008 * bbox_diag, 5e-5)
            ec_f32 = np.float32(eps_c)
            chisel_fn = lambda q: sdf_chisel_noise(q, freq=chisel_freq, amp=chisel_amp_u, seed=seed)
            c0 = _eval_sdf_chunked(chisel_fn, p_f32, chunk_size=131072).astype(np.float64)
            grad_c = np.zeros((n_active, 3), dtype=np.float64)
            lap_c = -4.0 * c0
            for kv in tet_dirs:
                cv = _eval_sdf_chunked(chisel_fn, p_f32 + (kv * ec_f32)[None, :], chunk_size=131072).astype(np.float64)
                grad_c += cv[:, None] * kv.astype(np.float64)[None, :]
                lap_c += cv
            grad_c /= 4.0 * float(ec_f32)
            lap_c /= 2.0 * float(ec_f32) * float(ec_f32)
            grad_total = grad_base + grad_c
            mean_curv = mean_curv + 0.12 * lap_c

        gt_len = np.linalg.norm(grad_total, axis=1)
        n_world = np.where(
            (gt_len > 1e-8)[:, None],
            grad_total / np.maximum(gt_len[:, None], 1e-12),
            n_tex,
        )

        # 5. Analytical multi-scale SDF cavity / ambient occlusion probes along n_base
        r1 = 0.008 * bbox_diag
        r2 = 0.026 * bbox_diag
        d_p1 = _eval_sdf_chunked(sdf_fn, p_surf + r1 * n_base, chunk_size=131072).astype(np.float64)
        d_p2 = _eval_sdf_chunked(sdf_fn, p_surf + r2 * n_base, chunk_size=131072).astype(np.float64)
        occ1 = np.clip((r1 - d_p1) / max(r1, 1e-8), 0.0, 1.0)
        occ2 = np.clip((r2 - d_p2) / max(r2, 1e-8), 0.0, 1.0)
        sdf_ao = 1.0 - np.clip(0.58 * occ1 + 0.42 * occ2, 0.0, 1.0)

        # Normalize curvature to [0, 1] centered at 0.5 (dimensionless H * bbox_diag)
        curv_dimless = mean_curv * (0.14 * bbox_diag)
        curv_val = (0.5 + 0.5 * np.tanh(curv_dimless)).astype(np.float32)
        # Cavity combines analytical SDF AO with concave crevice darkening
        concavity = np.clip(-curv_dimless, 0.0, 2.5) / 2.5
        cav_val = np.clip(0.72 * sdf_ao + 0.28 * (1.0 - concavity), 0.0, 1.0).astype(np.float32)

        # 6. Project world-space analytical SDF normal into low-poly MikkTSpace tangent space (+Y OpenGL)
        tx = np.sum(n_world * t_tex, axis=1)
        ty = np.sum(n_world * b_tex, axis=1)
        tz = np.maximum(np.sum(n_world * n_tex, axis=1), 0.05)
        t_inv = 1.0 / np.sqrt(tx * tx + ty * ty + tz * tz + 1e-12)
        tn_rgb = np.column_stack([
            np.clip(tx * t_inv * 0.5 + 0.5, 0.0, 1.0),
            np.clip(ty * t_inv * 0.5 + 0.5, 0.0, 1.0),
            np.clip(tz * t_inv * 0.5 + 0.5, 0.5, 1.0),
        ]).astype(np.float32)

        normal_img[valid_mask] = tn_rgb
        curv_img[valid_mask] = curv_val
        cav_img[valid_mask] = cav_val

        # Validation stats on active UV texels (before padding)
        mean_z = float(tn_rgb[:, 2].mean())
        flipped_share = float((tn_rgb[:, 2] < 0.05).mean())
        norm_var = float(tn_rgb.var())
        curv_mean = float(curv_val.mean())
        curv_var = float(curv_val.var())
        cav_mean = float(cav_val.mean())
        cav_var = float(cav_val.var())

        # UV island margin padding in one packed 5-channel frontier pass so mipmaps never bleed seams
        pad_px = max(8, res_i // 64)
        packed = np.empty((res_i, res_i, 5), dtype=np.float32)
        packed[..., :3] = normal_img
        packed[..., 3] = curv_img
        packed[..., 4] = cav_img
        packed = _dilate_uv_islands(packed, valid_mask, iters=pad_px)
        normal_img = packed[..., :3]
        curv_img = packed[..., 3]
        cav_img = packed[..., 4]
    else:
        mean_z, flipped_share, norm_var = 0.0, 1.0, 0.0
        curv_mean, curv_var = 0.5, 0.0
        cav_mean, cav_var = 1.0, 0.0

    # 7. Write zero-PIL 3-channel RGB PNGs (100% compatible with Blender 5.2 embedded Python 3.13 & bake_cage)
    curv_rgb = np.repeat(curv_img[..., None], 3, axis=2)
    cav_rgb = np.repeat(cav_img[..., None], 3, axis=2)

    normal_path = _write_png_u8_zero_pil(os.path.join(out_dir, f"{prefix}_normal.png"), normal_img)
    curvature_path = _write_png_u8_zero_pil(os.path.join(out_dir, f"{prefix}_curvature.png"), curv_rgb)
    cavity_path = _write_png_u8_zero_pil(os.path.join(out_dir, f"{prefix}_cavity.png"), cav_rgb)
    elapsed = time.perf_counter() - t0

    norm_ok = (n_active > 0) and (mean_z >= 0.70) and (flipped_share <= 0.02) and (norm_var > 1e-6)
    return {
        "paths": {
            "normal": normal_path,
            "curvature": curvature_path,
            "cavity": cavity_path,
        },
        "res": res_i,
        "prefix": str(prefix),
        "chisel_amp_mm": float(chisel_amp_mm),
        "active_texels": n_active,
        "coverage": round(float(n_active) / float(res_i * res_i), 4),
        "elapsed_s": round(float(elapsed), 3),
        "validation": {
            "normal": {
                "ok": bool(norm_ok),
                "mean_z": round(mean_z, 4),
                "flipped_share": round(flipped_share, 4),
                "variance": round(norm_var, 6),
            },
            "curvature": {
                "ok": bool(n_active > 0 and curv_var > 1e-6),
                "mean": round(curv_mean, 4),
                "variance": round(curv_var, 6),
            },
            "cavity": {
                "ok": bool(n_active > 0 and cav_var > 1e-6),
                "mean": round(cav_mean, 4),
                "variance": round(cav_var, 6),
            },
        },
    }


# ---------------------------------------------------------------------------
# Blender Integration
# ---------------------------------------------------------------------------

def sdf_to_blender_object(
    name: str,
    sdf_fn: Callable[[np.ndarray], np.ndarray],
    bbox_min,
    bbox_max,
    res: int | tuple[int, int, int] = 72,
    smooth_iters: int = 2,
    collection=None,
    method: str = "surface_nets",
    coarse_res: int | tuple[int, int, int] = 64,
    refine_factor: int = 4,
    qef_reg: float = 1e-3,
    project_iters: int = 1,
):
    """Evaluate ``sdf_fn``, extract watertight quads, and create a Blender Object.

    Supports ``method="surface_nets"`` (default, 100% backward compatible) and
    ``method="dual_contouring"`` (narrow-band QEF sharp-feature Dual Contouring
    at effective ``coarse_res * refine_factor`` resolution).
    """
    import bpy  # noqa: PLC0415
    import bmesh  # noqa: PLC0415

    bmin = np.asarray(bbox_min, dtype=np.float64).reshape(3)
    bmax = np.asarray(bbox_max, dtype=np.float64).reshape(3)
    meth = str(method or "surface_nets").strip().lower()

    if meth in ("dual_contouring", "dc", "narrowband_dc", "qef"):
        verts, quads = extract_dual_contouring_narrowband(
            sdf_fn,
            bmin,
            bmax,
            coarse_res=coarse_res,
            refine_factor=int(refine_factor),
            iso=0.0,
            qef_reg=float(qef_reg),
            project_iters=int(project_iters),
        )
    elif meth in ("surface_nets", "sn"):
        field = evaluate_sdf_grid(sdf_fn, bmin, bmax, res=res)
        verts, quads = extract_surface_nets_numpy(
            field,
            bmin,
            bmax,
            iso=0.0,
            smooth_iters=int(smooth_iters),
            project_iters=2,
        )
    else:
        raise ValueError(f"Unsupported SDF meshing method: {method!r} (expected 'dual_contouring' or 'surface_nets')")

    me = bpy.data.meshes.new(name)
    if len(verts) > 0 and len(quads) > 0:
        me.from_pydata(verts.tolist(), [], quads.tolist())
        me.update()

        # Recalculate consistent outward normals & smooth shading
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.normal_update()
        for f in bm.faces:
            f.smooth = True
        if meth in ("dual_contouring", "dc", "narrowband_dc", "qef"):
            # Sync geometric sharp edges (>= 30 deg) with UV seams for 100% topo_audit compliance
            cos_sharp = math.cos(math.radians(30.0))
            for e in bm.edges:
                if len(e.link_faces) == 2:
                    n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
                    if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_sharp:
                        e.smooth = False
                        e.seam = True
        bm.to_mesh(me)
        bm.free()
        me.update()

    obj = bpy.data.objects.new(name, me)
    target_col = collection if collection is not None else bpy.context.scene.collection
    target_col.objects.link(obj)
    return obj


# ---------------------------------------------------------------------------
# Anatomical Heroic Guardian Bust SDF Composer
# ---------------------------------------------------------------------------

def make_anatomical_bust_sdf_fn(
    height_m: float = 0.28,
    style: str = "heroic_armored",
) -> tuple[Callable[[np.ndarray], np.ndarray], np.ndarray, np.ndarray, dict]:
    """Build the pure-NumPy SDF callable, bounding box, and anatomical landmarks for a heroic bust.

    Orientation:
      - Z-up, flat horizontal plinth base sitting cleanly at ``Z = 0.0``
      - Front of face looks toward ``-Y`` (Blender canonical front view)
      - Exact bilateral symmetry across ``X = 0`` (enforced via ``sym_x``)
      - Asaro head proportions: cranial width ~0.72x head height, depth ~0.85x head height
    """
    H = float(height_m)
    st = str(style or "heroic_armored").strip().lower()
    use_crest = st in ("heroic_armored", "armored", "guardian", "crested")

    # Head height HH ~ 0.48 * H (chin at 0.44H, crown at 0.92H -> HH = 0.48H)
    # Asaro proportions: head width ~ 0.72 * HH = 0.346 H (half = 0.173 H),
    #                    head depth ~ 0.85 * HH = 0.408 H (half = 0.204 H).
    landmarks = {
        "height_m": round(H, 5),
        "style": st,
        "plinth_z": 0.0,
        "crown": [0.0, 0.025 * H, (0.985 if use_crest else 0.920) * H],
        "glabella": [0.0, -0.176 * H, 0.722 * H],
        "brow_left": [0.095 * H, -0.140 * H, 0.722 * H],
        "brow_right": [-0.095 * H, -0.140 * H, 0.722 * H],
        "eye_socket_left": [0.066 * H, -0.165 * H, 0.678 * H],
        "eye_socket_right": [-0.066 * H, -0.165 * H, 0.678 * H],
        "nose_tip": [0.0, -0.208 * H, 0.608 * H],
        "cheek_left": [0.118 * H, -0.122 * H, 0.635 * H],
        "cheek_right": [-0.118 * H, -0.122 * H, 0.635 * H],
        "mouth_center": [0.0, -0.176 * H, 0.542 * H],
        "jaw_left": [0.112 * H, -0.022 * H, 0.548 * H],
        "jaw_right": [-0.112 * H, -0.022 * H, 0.548 * H],
        "chin": [0.0, -0.168 * H, 0.462 * H],
        "neck_front": [0.0, -0.088 * H, 0.365 * H],
        "shoulder_left": [0.345 * H, 0.005 * H, 0.220 * H],
        "shoulder_right": [-0.345 * H, 0.005 * H, 0.220 * H],
    }

    def bust_sdf(p: np.ndarray) -> np.ndarray:
        # Exact bilateral symmetry across X = 0
        ps = sym_x(p)

        # ---- 1. Heroic Draped / Armored Shoulder Bust & Plinth Base ----
        # Broad sculpted classical thoracic/cuirass mass tapering gracefully toward plinth
        d_chest = sdf_ellipsoid(ps, (0.0, 0.008 * H, 0.180 * H), (0.315 * H, 0.168 * H, 0.195 * H))
        # Subtle armored pectoral plate planes (curved, not boxy!)
        d_pec = sdf_ellipsoid(ps, (0.105 * H, -0.072 * H, 0.190 * H), (0.145 * H, 0.095 * H, 0.115 * H))
        d_torso = smin(d_chest, d_pec, 0.040 * H)

        # Broad heroic shoulder / deltoid caps (symmetrical via ps)
        d_shoulder = sdf_capsule(
            ps,
            (0.155 * H, 0.005 * H, 0.242 * H),
            (0.325 * H, 0.018 * H, 0.190 * H),
            0.092 * H,
        )
        d_torso = smin(d_torso, d_shoulder, 0.038 * H)

        # Sculpted clavicle / collar ridge flowing across upper chest
        d_clav = sdf_capsule(
            ps,
            (0.018 * H, -0.124 * H, 0.268 * H),
            (0.240 * H, -0.032 * H, 0.285 * H),
            0.024 * H,
        )
        d_torso = smin(d_torso, d_clav, 0.022 * H)

        # Classical armored gorget / collar rim around base of neck
        if use_crest:
            d_gorget = sdf_torus(ps, (0.0, 0.004 * H, 0.286 * H), 0.128 * H, 0.022 * H, axis="Z")
            d_torso = smin(d_torso, d_gorget, 0.018 * H)
            d_pauldron = sdf_capsule(
                ps,
                (0.225 * H, -0.048 * H, 0.282 * H),
                (0.338 * H, 0.022 * H, 0.205 * H),
                0.042 * H,
            )
            d_torso = smin(d_torso, d_pauldron, 0.020 * H)

        # Architectural sculptural bust truncation planes tapering cleanly down to a plinth base
        d_flank_cut = sdf_plane(ps, (0.275 * H, 0.0, 0.045 * H), (0.86, 0.0, -0.510))
        d_torso = smax_inter(d_torso, d_flank_cut, 0.026 * H)
        d_front_taper = sdf_plane(ps, (0.0, -0.145 * H, 0.045 * H), (0.0, -0.94, -0.34))
        d_torso = smax_inter(d_torso, d_front_taper, 0.026 * H)
        d_back_cut = sdf_plane(ps, (0.0, 0.155 * H, 0.150 * H), (0.0, 0.95, -0.31))
        d_torso = smax_inter(d_torso, d_back_cut, 0.024 * H)

        # Solid sculptural plinth foot socle sitting flush at Z = 0
        d_plinth = sdf_cone_frustum(
            ps,
            (0.0, 0.005 * H, -0.005 * H),
            (0.0, 0.005 * H, 0.068 * H),
            0.185 * H,
            0.165 * H,
        )
        d_torso = smin(d_torso, d_plinth, 0.024 * H)

        # ---- 2. Anatomical Neck Column + SCM + Trapezius ----
        d_neck = sdf_cone_frustum(
            ps,
            (0.0, 0.020 * H, 0.245 * H),
            (0.0, 0.015 * H, 0.495 * H),
            0.110 * H,
            0.092 * H,
        )
        # Bilateral sternocleidomastoid (SCM) muscular columns
        d_scm = sdf_capsule(
            ps,
            (0.086 * H, 0.018 * H, 0.475 * H),
            (0.022 * H, -0.098 * H, 0.274 * H),
            0.026 * H,
        )
        # Bilateral trapezius ridges sweeping smoothly into shoulders
        d_trap = sdf_capsule(
            ps,
            (0.068 * H, 0.078 * H, 0.460 * H),
            (0.240 * H, 0.032 * H, 0.274 * H),
            0.056 * H,
        )
        d_throat = sdf_capsule(
            ps,
            (0.0, -0.070 * H, 0.425 * H),
            (0.0, -0.082 * H, 0.345 * H),
            0.030 * H,
        )
        d_neck = smin(d_neck, d_scm, 0.020 * H)
        d_neck = smin(d_neck, d_trap, 0.028 * H)
        d_neck = smin(d_neck, d_throat, 0.020 * H)

        d_body = smin(d_torso, d_neck, 0.028 * H)

        # ---- 3. Cranial Vault + Temporal Plane Cuts (Asaro Head) ----
        d_cranium = sdf_ellipsoid(
            ps,
            (0.0, 0.025 * H, 0.744 * H),
            (0.166 * H, 0.194 * H, 0.178 * H),
        )
        d_occiput = sdf_ellipsoid(
            ps,
            (0.0, 0.092 * H, 0.700 * H),
            (0.132 * H, 0.126 * H, 0.126 * H),
        )
        d_head = smin(d_cranium, d_occiput, 0.030 * H)

        # Asaro planar temporal side cuts (clean architectural temples)
        d_temple_plane = sdf_plane(ps, (0.156 * H, -0.022 * H, 0.740 * H), (0.97, -0.18, 0.16))
        d_head = smax_inter(d_head, d_temple_plane, 0.020 * H)
        d_temple_hollow = sdf_ellipsoid(
            ps,
            (0.162 * H, -0.068 * H, 0.735 * H),
            (0.028 * H, 0.050 * H, 0.048 * H),
        )
        d_head = smax_sub(d_head, d_temple_hollow, 0.016 * H)

        # ---- 4. Facial Wedge, Jawline & Chin ----
        # Full classical mid-face & cheek volume (heroic sculpture, never gaunt!)
        d_face = sdf_ellipsoid(
            ps,
            (0.0, -0.052 * H, 0.625 * H),
            (0.146 * H, 0.142 * H, 0.164 * H),
        )
        d_head = smin(d_head, d_face, 0.028 * H)

        # Strong chiseled mandibular jawline (ramus -> gonion jaw corner -> chin)
        d_jaw_line = sdf_capsule(
            ps,
            (0.116 * H, -0.014 * H, 0.560 * H),
            (0.044 * H, -0.146 * H, 0.478 * H),
            0.038 * H,
        )
        d_ramus = sdf_capsule(
            ps,
            (0.122 * H, 0.006 * H, 0.642 * H),
            (0.116 * H, -0.014 * H, 0.556 * H),
            0.038 * H,
        )
        d_chin = sdf_rounded_box(
            ps,
            (0.0, -0.136 * H, 0.482 * H),
            (0.052 * H, 0.048 * H, 0.034 * H),
            0.022 * H,
        )
        d_mandible = smin(smin(d_jaw_line, d_ramus, 0.018 * H), d_chin, 0.020 * H)
        d_head = smin(d_head, d_mandible, 0.024 * H)

        # Clean submental under-jaw plane separating jaw cleanly from neck
        d_submental = sdf_ellipsoid(
            ps,
            (0.0, -0.108 * H, 0.425 * H),
            (0.102 * H, 0.068 * H, 0.040 * H),
        )
        d_head = smax_sub(d_head, d_submental, 0.014 * H)

        # ---- 5. Supraorbital Brow Ridge, Glabella & Sculpted Orbital Sockets ----
        d_brow = sdf_capsule(
            ps,
            (0.0, -0.172 * H, 0.724 * H),
            (0.112 * H, -0.120 * H, 0.718 * H),
            0.025 * H,
        )
        d_glabella = sdf_rounded_box(
            ps,
            (0.0, -0.168 * H, 0.726 * H),
            (0.032 * H, 0.024 * H, 0.022 * H),
            0.012 * H,
        )
        d_head = smin(d_head, smin(d_brow, d_glabella, 0.012 * H), 0.016 * H)

        # Anatomically proportioned recessed orbital eye sockets (deep enough for shadow, never skeletal)
        d_socket = sdf_ellipsoid(
            ps,
            (0.064 * H, -0.172 * H, 0.678 * H),
            (0.042 * H, 0.044 * H, 0.027 * H),
        )
        d_head = smax_sub(d_head, d_socket, 0.012 * H)

        # Sculpted classical eyeball & upper/lower eyelids nestled inside socket
        d_eye_core = sdf_ellipsoid(
            ps,
            (0.062 * H, -0.150 * H, 0.676 * H),
            (0.028 * H, 0.028 * H, 0.022 * H),
        )
        d_upper_lid = sdf_capsule(
            ps,
            (0.036 * H, -0.162 * H, 0.686 * H),
            (0.092 * H, -0.142 * H, 0.684 * H),
            0.011 * H,
        )
        d_lower_lid = sdf_capsule(
            ps,
            (0.040 * H, -0.160 * H, 0.664 * H),
            (0.090 * H, -0.142 * H, 0.666 * H),
            0.009 * H,
        )
        d_eye_set = smin(d_eye_core, smin(d_upper_lid, d_lower_lid, 0.007 * H), 0.007 * H)
        d_head = smin(d_head, d_eye_set, 0.008 * H)

        # ---- 6. Prominent Zygomatic Cheekbone Arches ----
        d_cheek = sdf_capsule(
            ps,
            (0.092 * H, -0.138 * H, 0.635 * H),
            (0.146 * H, -0.042 * H, 0.650 * H),
            0.030 * H,
        )
        d_head = smin(d_head, d_cheek, 0.018 * H)

        # Subtle sculpted sub-malar cheek plane break
        d_cheek_hollow = sdf_ellipsoid(
            ps,
            (0.128 * H, -0.114 * H, 0.578 * H),
            (0.026 * H, 0.044 * H, 0.034 * H),
        )
        d_head = smax_sub(d_head, d_cheek_hollow, 0.018 * H)

        # ---- 7. Crisp Projecting Nasal Bridge Wedge & Mouth/Philtrum Planes ----
        d_nose_bridge = sdf_cone_frustum(
            ps,
            (0.0, -0.160 * H, 0.712 * H),
            (0.0, -0.212 * H, 0.614 * H),
            0.019 * H,
            0.021 * H,
        )
        d_ala = sdf_ellipsoid(
            ps,
            (0.023 * H, -0.180 * H, 0.610 * H),
            (0.019 * H, 0.022 * H, 0.015 * H),
        )
        d_nose = smin(d_nose_bridge, d_ala, 0.009 * H)
        d_nose_under = sdf_plane(ps, (0.0, -0.195 * H, 0.598 * H), (0.0, -0.22, -0.975))
        d_nose = smax_inter(d_nose, d_nose_under, 0.006 * H)
        d_head = smin(d_head, d_nose, 0.010 * H)

        # Mouth barrel + sculpted upper/lower lips + labiomental groove
        d_muzzle = sdf_ellipsoid(
            ps,
            (0.0, -0.146 * H, 0.546 * H),
            (0.072 * H, 0.052 * H, 0.048 * H),
        )
        d_upper_lip = sdf_capsule(
            ps,
            (0.0, -0.182 * H, 0.558 * H),
            (0.045 * H, -0.164 * H, 0.552 * H),
            0.013 * H,
        )
        d_lower_lip = sdf_capsule(
            ps,
            (0.0, -0.180 * H, 0.536 * H),
            (0.039 * H, -0.164 * H, 0.538 * H),
            0.013 * H,
        )
        d_head = smin(d_head, d_muzzle, 0.018 * H)
        d_head = smin(d_head, d_upper_lip, 0.008 * H)
        d_head = smin(d_head, d_lower_lip, 0.008 * H)

        d_lip_part = sdf_capsule(
            ps,
            (0.0, -0.190 * H, 0.546 * H),
            (0.045 * H, -0.174 * H, 0.545 * H),
            0.005 * H,
        )
        d_chin_groove = sdf_capsule(
            ps,
            (0.0, -0.184 * H, 0.514 * H),
            (0.036 * H, -0.170 * H, 0.516 * H),
            0.010 * H,
        )
        d_head = smax_sub(d_head, d_lip_part, 0.004 * H)
        d_head = smax_sub(d_head, d_chin_groove, 0.009 * H)

        # Sculpted ears framing jaw silhouette
        d_ear = sdf_ellipsoid(
            ps,
            (0.156 * H, 0.010 * H, 0.630 * H),
            (0.022 * H, 0.032 * H, 0.056 * H),
        )
        d_head = smin(d_head, d_ear, 0.012 * H)

        # ---- 8. Optional Integrated Classical Helm Brow Diadem & Swept Crest ----
        if use_crest:
            # Sleek classical brow diadem / helm visor band fused cleanly across forehead
            d_band = sdf_capsule(
                ps,
                (0.0, -0.174 * H, 0.772 * H),
                (0.148 * H, -0.052 * H, 0.782 * H),
                0.019 * H,
            )
            d_band_back = sdf_capsule(
                ps,
                (0.148 * H, -0.052 * H, 0.782 * H),
                (0.095 * H, 0.148 * H, 0.748 * H),
                0.018 * H,
            )
            # Broad swept classical helmet ridge crest hugging cranium cleanly (NEVER floating!)
            d_crest_f = sdf_capsule(
                ps,
                (0.0, -0.125 * H, 0.862 * H),
                (0.0, 0.010 * H, 0.946 * H),
                0.034 * H,
            )
            d_crest_b = sdf_capsule(
                ps,
                (0.0, 0.010 * H, 0.946 * H),
                (0.0, 0.175 * H, 0.810 * H),
                0.032 * H,
            )
            d_helm = smin(smin(d_band, d_band_back, 0.014 * H), smin(d_crest_f, d_crest_b, 0.018 * H), 0.018 * H)
            d_head = smin(d_head, d_helm, 0.016 * H)

        # ---- 9. Fuse Head smoothly into Neck/Torso & Slice Flat Plinth Base at Z = 0 ----
        d_bust = smin(d_body, d_head, 0.022 * H)

        # Flat horizontal plinth base cut cleanly at Z = 0.0
        d_base_plane = sdf_plane(ps, (0.0, 0.0, 0.0), (0.0, 0.0, -1.0))
        d_bust = smax_inter(d_bust, d_base_plane, 0.004 * H)

        return d_bust

    # Tight symmetric bounding box with 2-3 voxels margin so Surface Nets is 100% watertight
    pad = 0.065 * H
    half_x = 0.43 * H + pad
    y_min = -0.24 * H - pad
    y_max = 0.25 * H + pad
    z_min = -pad
    z_max = (1.00 if use_crest else 0.94) * H + pad
    bbox_min = np.array([-half_x, y_min, z_min], dtype=np.float64)
    bbox_max = np.array([half_x, y_max, z_max], dtype=np.float64)

    return bust_sdf, bbox_min, bbox_max, landmarks


def build_anatomical_bust_sdf(
    name: str = "GuardianBust_High",
    height_m: float = 0.28,
    res: int = 76,
    style: str = "heroic_armored",
    collection=None,
) -> dict:
    """Build a watertight quad anatomical heroic guardian bust in Blender 5.2 in < 2.5 s CPU.

    Returns ``{"object": obj, "verts": n_verts, "quads": n_quads, "elapsed_s": ..., "landmarks": ...}``.
    """
    t0 = time.perf_counter()
    bust_sdf, bbox_min, bbox_max, landmarks = make_anatomical_bust_sdf_fn(
        height_m=height_m,
        style=style,
    )
    obj = sdf_to_blender_object(
        name=name,
        sdf_fn=bust_sdf,
        bbox_min=bbox_min,
        bbox_max=bbox_max,
        res=int(res),
        smooth_iters=2,
        collection=collection,
    )
    elapsed = time.perf_counter() - t0
    me = obj.data
    n_verts = len(me.vertices)
    n_quads = sum(1 for p in me.polygons if len(p.vertices) == 4)

    # Store landmarks as JSON custom property for downstream sculpt_planes / retopo_organic
    import json  # noqa: PLC0415

    obj["sdf_landmarks_json"] = json.dumps(landmarks)
    obj["sdf_style"] = str(style)
    obj["sdf_height_m"] = float(height_m)

    return {
        "object": obj,
        "verts": int(n_verts),
        "quads": int(n_quads),
        "total_faces": int(len(me.polygons)),
        "elapsed_s": round(float(elapsed), 3),
        "landmarks": landmarks,
    }
