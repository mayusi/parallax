"""sdf_sculpt.py — Pure-NumPy CPU SDF Organic/Hard-Soft Sculptor & Surface Nets Mesher.

Provides fast, Tier 0–1 CPU-compatible signed distance field (SDF) primitives,
smooth CSG combinators, vectorized Dual Surface Nets watertight quad mesh
extraction (< 2.5 s per sculpt on CPU), and an anatomical heroic guardian bust
generator ready for ``sculpt_planes.carve_planar_facets`` -> ``retopo_organic``.

Public API:
  Primitives & CSG (pure NumPy, importable without Blender):
    - ``sdf_ellipsoid(p, center, radii)``
    - ``sdf_capsule(p, a, b, radius)``
    - ``sdf_rounded_box(p, center, half_extents, radius)``
    - ``sdf_cone_frustum(p, a, b, r1, r2)``
    - ``sdf_torus(p, center, major_r, minor_r, axis='Z')``
    - ``sdf_plane(p, point, normal)``
    - ``smin(d1, d2, k)``
    - ``smax_sub(d_base, d_cut, k)``
    - ``smax_inter(d1, d2, k)``
    - ``sym_x(p)``

  Meshing & Blender integration:
    - ``extract_surface_nets_numpy(field, bbox_min, bbox_max, iso=0.0, ...) -> (verts, quads)``
    - ``sdf_to_blender_object(name, sdf_fn, bbox_min, bbox_max, res=72, smooth_iters=2, collection=None)``
    - ``build_anatomical_bust_sdf(name='GuardianBust_High', height_m=0.28, res=76, style='heroic_armored', collection=None)``
"""

from __future__ import annotations

import math
import time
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
):
    """Evaluate ``sdf_fn``, extract watertight quads via Surface Nets, and create a Blender Object."""
    import bpy  # noqa: PLC0415
    import bmesh  # noqa: PLC0415

    bmin = np.asarray(bbox_min, dtype=np.float64).reshape(3)
    bmax = np.asarray(bbox_max, dtype=np.float64).reshape(3)

    field = evaluate_sdf_grid(sdf_fn, bmin, bmax, res=res)
    verts, quads = extract_surface_nets_numpy(
        field,
        bmin,
        bmax,
        iso=0.0,
        smooth_iters=int(smooth_iters),
        project_iters=2,
    )

    me = bpy.data.meshes.new(name)
    if len(verts) > 0 and len(quads) > 0:
        me.from_pydata(verts.tolist(), [], quads.tolist())
        me.update()

        # Recalculate consistent outward normals & smooth shading
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        for f in bm.faces:
            f.smooth = True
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
