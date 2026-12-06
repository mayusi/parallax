"""First-class collision hull builder for Parallax 3D assets (Phase 6.2).

Works 100% locally on Tier 0-1 Windows CPU PCs with zero optional dependencies,
while seamlessly wrapping CoACD (``kit/gen/hulls.py``) when installed:

1. Pure-numpy primitive-fit analyzer (``fit_primitive_collider``) evaluates
   tight OBB-aligned ``box``, ``cylinder``, and ``capsule`` fits against the
   convex hull (and closed mesh volume when provided), picking the tightest
   primitive whenever excess volume <= 25%.
2. Concave fallback decomposes the mesh into tight convex hulls via CoACD
   (when available) or a fast pure-numpy triangle-clipping plane-split convex
   decomposer (handling L-brackets, U-channels, frames, and props with zero
   optional dependencies).
3. Coverage & excess-volume verifier (``audit_collision_fit``) wraps
   ``kit/gen/hulls.py`` to enforce ``coverage >= 99%`` and ``excess <= 35%``.
4. Blender builder (``build_collision_hulls``) emits engine-compliant named
   collider objects using ``kit/core/export_profiles.py`` (``UCX_`` for Unreal,
   ``-col`` for Godot, ``_Col`` for Roblox/Unity) plus a wireframe-over-shaded
   visual diagnostic renderer (``render_collision_preview``).
"""

from __future__ import annotations

import math
import os
import sys
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.dirname(_HERE)
_GEN_DIR = os.path.join(_KIT_DIR, "gen")
_CORE_DIR = os.path.join(_KIT_DIR, "core")
for _p in (_HERE, _GEN_DIR, _CORE_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import export_profiles  # noqa: E402
import hulls as hulls_mod  # noqa: E402

try:
    import bpy  # type: ignore
    from mathutils import Vector  # type: ignore
except ImportError:  # pragma: no cover - pure Python mode
    bpy = None
    Vector = None

PRIMITIVE_MAX_EXCESS = 0.25
MIN_COVERAGE = hulls_mod.COVER_BAR      # 0.99
MAX_EXCESS_VOLUME = hulls_mod.EXCESS_BAR  # 0.35


# ---------------------------------------------------------------------------
# Pure-NumPy 3D Convex Hull & Primitive Mesh Builders
# ---------------------------------------------------------------------------

def _dedup_points(points: np.ndarray, tol: float = 1e-7) -> np.ndarray:
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if len(pts) == 0:
        return pts
    q = np.round(pts / tol).astype(np.int64)
    _, idx = np.unique(q, axis=0, return_index=True)
    return pts[np.sort(idx)]


def convex_hull_3d(points: np.ndarray, tol: float = 1e-8) -> tuple[np.ndarray, np.ndarray]:
    """Build a closed, outward-oriented 3D convex hull ``(verts, tris)`` in pure NumPy.

    Uses scipy.spatial.ConvexHull if installed for very large point clouds, and
    otherwise runs a deterministic pure-numpy incremental 3D convex hull (zero
    external dependencies, works on Tier 0-1 CPU and Blender Python).
    """
    pts = _dedup_points(points, tol=max(tol, 1e-7))
    if len(pts) < 4:
        return _box_from_bounds(pts)

    # Fast path if scipy is installed
    try:
        from scipy.spatial import ConvexHull  # type: ignore  # noqa: PLC0415

        ch = ConvexHull(pts)
        used = np.unique(ch.simplices.ravel())
        remap = np.full(len(pts), -1, dtype=np.int64)
        remap[used] = np.arange(len(used), dtype=np.int64)
        hv = pts[used]
        ht = remap[ch.simplices]
        return _orient_outward(hv, ht)
    except Exception:
        pass

    return _incremental_hull_3d(pts, tol=tol)


def _box_from_bounds(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if len(pts) == 0:
        lo = np.zeros(3, dtype=np.float64)
        hi = np.ones(3, dtype=np.float64) * 1e-3
    else:
        lo = pts.min(axis=0)
        hi = pts.max(axis=0)
        span = np.maximum(hi - lo, 1e-4)
        mid = 0.5 * (lo + hi)
        lo, hi = mid - 0.5 * span, mid + 0.5 * span
    center = 0.5 * (lo + hi)
    half = 0.5 * (hi - lo)
    return _make_box_mesh(center, np.eye(3, dtype=np.float64), half)


def _orient_outward(verts: np.ndarray, tris: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3).copy()
    if len(t) == 0:
        return v, t
    center = v.mean(axis=0)
    tri_v = v[t]
    n = np.cross(tri_v[:, 1] - tri_v[:, 0], tri_v[:, 2] - tri_v[:, 0])
    dots = np.einsum("ij,ij->i", n, tri_v[:, 0] - center)
    flip = dots < 0.0
    t[flip] = t[flip][:, [0, 2, 1]]
    return v, t


def _incremental_hull_3d(pts: np.ndarray, tol: float = 1e-8) -> tuple[np.ndarray, np.ndarray]:
    """Pure-NumPy incremental 3D convex hull algorithm."""
    n = len(pts)
    span = float(np.max(pts.max(axis=0) - pts.min(axis=0)))
    eps = max(tol, 1e-7 * max(span, 1.0))

    # 1. Pick initial non-degenerate tetrahedron
    i0 = int(np.argmin(pts[:, 0]))
    d1 = np.linalg.norm(pts - pts[i0], axis=1)
    i1 = int(np.argmax(d1))
    if d1[i1] <= eps:
        return _box_from_bounds(pts)

    edge01 = pts[i1] - pts[i0]
    edge01_u = edge01 / np.linalg.norm(edge01)
    rel = pts - pts[i0]
    perp = rel - np.outer(rel @ edge01_u, edge01_u)
    d2 = np.linalg.norm(perp, axis=1)
    i2 = int(np.argmax(d2))
    if d2[i2] <= eps:
        return _box_from_bounds(pts)

    n012 = np.cross(pts[i1] - pts[i0], pts[i2] - pts[i0])
    n012 /= np.linalg.norm(n012)
    d3 = np.abs((pts - pts[i0]) @ n012)
    i3 = int(np.argmax(d3))
    if d3[i3] <= eps:
        return _box_from_bounds(pts)

    tet_idx = [i0, i1, i2, i3]
    interior = pts[tet_idx].mean(axis=0)

    def _make_face(a: int, b: int, c: int) -> tuple[tuple[int, int, int], np.ndarray, float]:
        va, vb, vc = pts[a], pts[b], pts[c]
        normal = np.cross(vb - va, vc - va)
        norm_len = float(np.linalg.norm(normal))
        if norm_len <= 1e-18:
            return (a, b, c), np.zeros(3, dtype=np.float64), 0.0
        normal /= norm_len
        offset = float(normal @ va)
        if float(normal @ interior) > offset:
            b, c = c, b
            normal = -normal
            offset = -offset
        return (a, b, c), normal, offset

    faces: list[tuple[tuple[int, int, int], np.ndarray, float]] = [
        _make_face(i0, i1, i2),
        _make_face(i0, i1, i3),
        _make_face(i0, i2, i3),
        _make_face(i1, i2, i3),
    ]

    # Order remaining points farthest-from-interior first to keep intermediate hull small
    used_set = set(tet_idx)
    rem = [idx for idx in range(n) if idx not in used_set]
    rem.sort(key=lambda idx: -float(np.dot(pts[idx] - interior, pts[idx] - interior)))

    for p_idx in rem:
        p = pts[p_idx]
        visible_ids: list[int] = []
        for fi, (_tri, normal, offset) in enumerate(faces):
            if float(normal @ p) - offset > eps:
                visible_ids.append(fi)
        if not visible_ids:
            continue

        vis_set = set(visible_ids)
        vis_edges: set[tuple[int, int]] = set()
        for fi in visible_ids:
            a, b, c = faces[fi][0]
            vis_edges.add((a, b))
            vis_edges.add((b, c))
            vis_edges.add((c, a))

        horizon: list[tuple[int, int]] = [
            (u, v) for (u, v) in vis_edges if (v, u) not in vis_edges
        ]
        faces = [f for fi, f in enumerate(faces) if fi not in vis_set]
        for u, v in horizon:
            f = _make_face(u, v, p_idx)
            if float(np.linalg.norm(f[1])) > 0.5:
                faces.append(f)

    if not faces:
        return _box_from_bounds(pts)

    tri_arr = np.asarray([f[0] for f in faces], dtype=np.int64)
    used_verts = np.unique(tri_arr.ravel())
    remap = np.full(n, -1, dtype=np.int64)
    remap[used_verts] = np.arange(len(used_verts), dtype=np.int64)
    hv = pts[used_verts]
    ht = remap[tri_arr]
    return _orient_outward(hv, ht)


def _make_box_mesh(center: np.ndarray, axes: np.ndarray, half_extents: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Closed oriented box mesh (8 verts, 12 tris) from center, 3x3 column axes, half-extents."""
    hx, hy, hz = [max(float(x), 1e-5) for x in half_extents]
    local = np.array([
        [-hx, -hy, -hz],
        [+hx, -hy, -hz],
        [+hx, +hy, -hz],
        [-hx, +hy, -hz],
        [-hx, -hy, +hz],
        [+hx, -hy, +hz],
        [+hx, +hy, +hz],
        [-hx, +hy, +hz],
    ], dtype=np.float64)
    verts = local @ axes.T + np.asarray(center, dtype=np.float64)
    tris = np.array([
        [0, 2, 1], [0, 3, 2],  # -Z
        [4, 5, 6], [4, 6, 7],  # +Z
        [0, 1, 5], [0, 5, 4],  # -Y
        [2, 3, 7], [2, 7, 6],  # +Y
        [1, 2, 6], [1, 6, 5],  # +X
        [3, 0, 4], [3, 4, 7],  # -X
    ], dtype=np.int64)
    return _orient_outward(verts, tris)


def _make_cylinder_mesh(
    center: np.ndarray,
    axes: np.ndarray,
    radius: float,
    half_len: float,
    axis_idx: int = 2,
    segs: int = 20,
) -> tuple[np.ndarray, np.ndarray]:
    """Closed oriented cylinder mesh aligned to ``axes[:, axis_idx]``."""
    r = max(float(radius), 1e-5)
    hl = max(float(half_len), 1e-5)
    u_idx, v_idx = [i for i in range(3) if i != axis_idx]
    angles = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
    local = np.zeros((2 * segs + 2, 3), dtype=np.float64)
    # Bottom ring: 0..segs-1, Top ring: segs..2*segs-1, Bottom center: 2*segs, Top center: 2*segs+1
    for k, ang in enumerate(angles):
        ca, sa = r * math.cos(ang), r * math.sin(ang)
        local[k, u_idx] = ca
        local[k, v_idx] = sa
        local[k, axis_idx] = -hl
        local[segs + k, u_idx] = ca
        local[segs + k, v_idx] = sa
        local[segs + k, axis_idx] = +hl
    local[2 * segs, axis_idx] = -hl
    local[2 * segs + 1, axis_idx] = +hl

    verts = local @ axes.T + np.asarray(center, dtype=np.float64)
    tris = []
    bc, tc = 2 * segs, 2 * segs + 1
    for k in range(segs):
        kn = (k + 1) % segs
        # Side quad
        tris.append((k, kn, segs + kn))
        tris.append((k, segs + kn, segs + k))
        # Bottom cap
        tris.append((bc, kn, k))
        # Top cap
        tris.append((tc, segs + k, segs + kn))
    return _orient_outward(verts, np.asarray(tris, dtype=np.int64))


def _make_capsule_mesh(
    center: np.ndarray,
    axes: np.ndarray,
    radius: float,
    half_cyl: float,
    axis_idx: int = 2,
    segs: int = 18,
    cap_rings: int = 4,
) -> tuple[np.ndarray, np.ndarray]:
    """Closed oriented capsule mesh aligned to ``axes[:, axis_idx]``."""
    r = max(float(radius), 1e-5)
    hc = max(float(half_cyl), 0.0)
    u_idx, v_idx = [i for i in range(3) if i != axis_idx]
    angles = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)

    rings: list[tuple[float, float]] = []
    # Bottom hemisphere (excluding south pole)
    for j in range(1, cap_rings + 1):
        phi = -0.5 * math.pi + (0.5 * math.pi) * (j / cap_rings)
        rings.append((r * math.cos(phi), -hc + r * math.sin(phi)))
    # Top hemisphere (excluding north pole)
    for j in range(0, cap_rings):
        phi = (0.5 * math.pi) * (j / cap_rings)
        rings.append((r * math.cos(phi), +hc + r * math.sin(phi)))

    pts_local = []
    south = np.zeros(3, dtype=np.float64)
    south[axis_idx] = -(hc + r)
    pts_local.append(south)
    for ring_r, ring_z in rings:
        for ang in angles:
            p = np.zeros(3, dtype=np.float64)
            p[u_idx] = ring_r * math.cos(ang)
            p[v_idx] = ring_r * math.sin(ang)
            p[axis_idx] = ring_z
            pts_local.append(p)
    north = np.zeros(3, dtype=np.float64)
    north[axis_idx] = +(hc + r)
    pts_local.append(north)

    local = np.asarray(pts_local, dtype=np.float64)
    verts = local @ axes.T + np.asarray(center, dtype=np.float64)

    tris = []
    n_rings = len(rings)
    south_i = 0
    north_i = 1 + n_rings * segs
    # South cap
    for k in range(segs):
        kn = (k + 1) % segs
        tris.append((south_i, 1 + kn, 1 + k))
    # Ring strips
    for ri in range(n_rings - 1):
        b0 = 1 + ri * segs
        b1 = 1 + (ri + 1) * segs
        for k in range(segs):
            kn = (k + 1) % segs
            tris.append((b0 + k, b0 + kn, b1 + kn))
            tris.append((b0 + k, b1 + kn, b1 + k))
    # North cap
    top_b = 1 + (n_rings - 1) * segs
    for k in range(segs):
        kn = (k + 1) % segs
        tris.append((north_i, top_b + k, top_b + kn))
    return _orient_outward(verts, np.asarray(tris, dtype=np.int64))


# ---------------------------------------------------------------------------
# Phase 6.2a: Pure-NumPy Primitive-Fit Analyzer
# ---------------------------------------------------------------------------

def _candidate_frames(verts: np.ndarray) -> list[np.ndarray]:
    """Return candidate orthonormal 3x3 frames (world identity + PCA eigenvectors)."""
    frames = [np.eye(3, dtype=np.float64)]
    centered = verts - verts.mean(axis=0)
    if len(verts) >= 4:
        cov = (centered.T @ centered) / max(len(verts), 1)
        eigvals, eigvecs = np.linalg.eigh(cov)
        order = np.argsort(eigvals)[::-1]
        axes = eigvecs[:, order]
        if np.linalg.det(axes) < 0:
            axes[:, 2] = -axes[:, 2]
        frames.append(axes)
    return frames


def fit_primitive_collider(
    verts: np.ndarray,
    max_excess: float = PRIMITIVE_MAX_EXCESS,
    source_tris: np.ndarray | None = None,
) -> dict[str, Any]:
    """Analyze vertex cloud and fit the tightest primitive (``box``, ``cylinder``, ``capsule``).

    Chooses a primitive when its excess volume over the convex hull (and over
    the closed mesh volume if ``source_tris`` is supplied) is ``<= max_excess``
    (default 25%). Otherwise returns ``kind="convex_decomposition"`` so the
    caller runs multi-hull convex decomposition.
    """
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    if len(pts) < 4:
        bv, bt = _box_from_bounds(pts)
        vol = abs(hulls_mod.volume(bv, bt))
        return {
            "kind": "box",
            "use_primitive": True,
            "volume": round(vol, 6),
            "hull_volume": round(vol, 6),
            "excess_vs_hull": 0.0,
            "excess_vs_mesh": 0.0,
            "params": {},
            "verts": bv,
            "faces": bt,
        }

    hv, ht = convex_hull_3d(pts)
    hull_vol = max(abs(hulls_mod.volume(hv, ht)), 1e-12)

    mesh_vol: float | None = None
    if source_tris is not None and len(source_tris) > 0:
        t_arr = np.asarray(source_tris, dtype=np.int64).reshape(-1, 3)
        mv = abs(hulls_mod.volume(pts, t_arr))
        if mv > 1e-12:
            mesh_vol = mv

    # Evaluate box, cylinder (3 axes), capsule (3 axes) across world & PCA frames
    candidates: list[dict[str, Any]] = []
    for axes in _candidate_frames(pts):
        proj = pts @ axes
        lo = proj.min(axis=0)
        hi = proj.max(axis=0)
        mid_local = 0.5 * (lo + hi)
        half = np.maximum(0.5 * (hi - lo), 1e-5)
        center_world = mid_local @ axes.T

        # 1. Box
        box_vol = float(8.0 * half[0] * half[1] * half[2])
        candidates.append({
            "kind": "box",
            "volume": box_vol,
            "axes": axes,
            "center": center_world,
            "half_extents": half,
            "builder": lambda c=center_world, ax=axes, h=half: _make_box_mesh(c, ax, h),
            "params": {
                "center": np.round(center_world, 6).tolist(),
                "half_extents": np.round(half, 6).tolist(),
            },
        })

        centered_local = proj - mid_local
        for axis_idx in range(3):
            u_idx, v_idx = [i for i in range(3) if i != axis_idx]
            rho = np.hypot(centered_local[:, u_idx], centered_local[:, v_idx])
            z = centered_local[:, axis_idx]
            r = max(float(rho.max()), 1e-5)
            hl = max(float(np.abs(z).max()), 1e-5)

            # 2. Cylinder
            cyl_vol = float(math.pi * (r ** 2) * (2.0 * hl))
            # Scale radial margin slightly so 20-gon inscribed polygon encloses radius r
            r_poly = r / math.cos(math.pi / 20.0)
            candidates.append({
                "kind": "cylinder",
                "volume": cyl_vol,
                "axes": axes,
                "center": center_world,
                "builder": lambda c=center_world, ax=axes, rr=r_poly, h=hl, ai=axis_idx: _make_cylinder_mesh(
                    c, ax, rr, h, axis_idx=ai, segs=20
                ),
                "params": {
                    "center": np.round(center_world, 6).tolist(),
                    "radius": round(r, 6),
                    "half_length": round(hl, 6),
                    "axis": int(axis_idx),
                },
            })

            # 3. Capsule: exact minimum half_cyl so every point lies inside capsule of radius r
            cap_reach = np.sqrt(np.maximum(r * r - rho * rho, 0.0))
            hc = max(0.0, float(np.max(np.abs(z) - cap_reach)))
            cap_vol = float(math.pi * (r ** 2) * (2.0 * hc) + (4.0 / 3.0) * math.pi * (r ** 3))
            r_cap_poly = r / math.cos(math.pi / 18.0)
            candidates.append({
                "kind": "capsule",
                "volume": cap_vol,
                "axes": axes,
                "center": center_world,
                "builder": lambda c=center_world, ax=axes, rr=r_cap_poly, h=hc, ai=axis_idx: _make_capsule_mesh(
                    c, ax, rr, h, axis_idx=ai, segs=18, cap_rings=4
                ),
                "params": {
                    "center": np.round(center_world, 6).tolist(),
                    "radius": round(r, 6),
                    "half_cylinder": round(hc, 6),
                    "axis": int(axis_idx),
                },
            })

    # Prefer smallest analytical volume; break ties in favor of simpler primitive (box < cylinder < capsule)
    tie_rank = {"box": 0, "cylinder": 1, "capsule": 2}
    best = min(candidates, key=lambda c: (round(c["volume"] / hull_vol, 4), tie_rank[c["kind"]]))
    excess_vs_hull = float(best["volume"] / hull_vol - 1.0)
    excess_vs_mesh = float(best["volume"] / mesh_vol - 1.0) if mesh_vol is not None else excess_vs_hull

    fits_hull = excess_vs_hull <= float(max_excess)
    fits_mesh = (mesh_vol is None) or (excess_vs_mesh <= float(max_excess))

    if fits_hull and fits_mesh:
        pv, pt = best["builder"]()
        actual_vol = abs(hulls_mod.volume(pv, pt))
        return {
            "kind": best["kind"],
            "use_primitive": True,
            "volume": round(actual_vol, 6),
            "analytical_volume": round(best["volume"], 6),
            "hull_volume": round(hull_vol, 6),
            "mesh_volume": None if mesh_vol is None else round(mesh_vol, 6),
            "excess_vs_hull": round(excess_vs_hull, 4),
            "excess_vs_mesh": round(excess_vs_mesh, 4),
            "params": best["params"],
            "verts": pv,
            "faces": pt,
        }

    return {
        "kind": "convex_decomposition",
        "use_primitive": False,
        "best_primitive": best["kind"],
        "volume": round(hull_vol, 6),
        "hull_volume": round(hull_vol, 6),
        "mesh_volume": None if mesh_vol is None else round(mesh_vol, 6),
        "excess_vs_hull": round(excess_vs_hull, 4),
        "excess_vs_mesh": round(excess_vs_mesh, 4),
        "params": best["params"],
        "verts": hv,
        "faces": ht,
    }


# ---------------------------------------------------------------------------
# Phase 6.2b: Pure-NumPy Concave Plane-Split Convex Decomposition + CoACD Wrap
# ---------------------------------------------------------------------------

def _clip_triangle_plane(tri_pts: np.ndarray, axis: int, offset: float, keep_le: bool) -> list[np.ndarray]:
    """Clip a single 3D triangle (3, 3) against half-space ``x[axis] <= offset`` (or ``>=``)."""
    eps = 1e-9
    vals = tri_pts[:, axis] - offset
    inside = vals <= eps if keep_le else vals >= -eps
    n_in = int(inside.sum())
    if n_in == 0:
        return []
    if n_in == 3:
        return [tri_pts]

    def _lerp(p0: np.ndarray, p1: np.ndarray, v0: float, v1: float) -> np.ndarray:
        denom = v1 - v0
        t = 0.0 if abs(denom) < 1e-18 else float(np.clip(-v0 / denom, 0.0, 1.0))
        return p0 + t * (p1 - p0)

    # Sutherland-Hodgman polygon clip for 3 vertices -> returns 3 or 4 vertices
    out_poly: list[np.ndarray] = []
    for k in range(3):
        kn = (k + 1) % 3
        p0, p1 = tri_pts[k], tri_pts[kn]
        v0, v1 = float(vals[k]), float(vals[kn])
        in0, in1 = bool(inside[k]), bool(inside[kn])
        if in0:
            out_poly.append(p0)
            if not in1:
                out_poly.append(_lerp(p0, p1, v0, v1))
        elif in1:
            out_poly.append(_lerp(p0, p1, v0, v1))

    if len(out_poly) < 3:
        return []
    if len(out_poly) == 3:
        return [np.asarray(out_poly, dtype=np.float64)]
    return [
        np.asarray([out_poly[0], out_poly[1], out_poly[2]], dtype=np.float64),
        np.asarray([out_poly[0], out_poly[2], out_poly[3]], dtype=np.float64),
    ]


def _split_triangles_by_plane(
    tri_coords: np.ndarray,
    axis: int,
    offset: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Split array of triangle coordinates ``(T, 3, 3)`` into left (<=) and right (>=) sets."""
    if len(tri_coords) == 0:
        empty = np.zeros((0, 3, 3), dtype=np.float64)
        return empty, empty

    coords_ax = tri_coords[:, :, axis]
    eps = 1e-9
    all_le = (coords_ax <= offset + eps).all(axis=1)
    all_ge = (coords_ax >= offset - eps).all(axis=1)
    straddle = ~(all_le | all_ge)

    left_list = [tri_coords[all_le]] if all_le.any() else []
    right_list = [tri_coords[all_ge & ~all_le]] if (all_ge & ~all_le).any() else []

    if straddle.any():
        l_clips = []
        r_clips = []
        for tri in tri_coords[straddle]:
            l_clips.extend(_clip_triangle_plane(tri, axis, offset, keep_le=True))
            r_clips.extend(_clip_triangle_plane(tri, axis, offset, keep_le=False))
        if l_clips:
            left_list.append(np.asarray(l_clips, dtype=np.float64))
        if r_clips:
            right_list.append(np.asarray(r_clips, dtype=np.float64))

    left = np.concatenate(left_list, axis=0) if left_list else np.zeros((0, 3, 3), dtype=np.float64)
    right = np.concatenate(right_list, axis=0) if right_list else np.zeros((0, 3, 3), dtype=np.float64)
    return left, right


def _piece_hull_and_vol(tri_coords: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    pts = tri_coords.reshape(-1, 3)
    hv, ht = convex_hull_3d(pts)
    return hv, ht, abs(hulls_mod.volume(hv, ht))


def _fast_aabb_vol(tri_coords: np.ndarray) -> float:
    if len(tri_coords) == 0:
        return 0.0
    pts = tri_coords.reshape(-1, 3)
    span = pts.max(axis=0) - pts.min(axis=0)
    return float(span[0] * span[1] * span[2])


def decompose_convex_hulls_pure(
    verts: np.ndarray,
    tris: np.ndarray,
    max_hulls: int = 8,
    max_excess_volume: float = MAX_EXCESS_VOLUME,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Pure-NumPy concave convex decomposition with zero optional dependencies.

    Greedily splits the mesh along optimal interior axis planes (exact vertex
    coordinates + quantiles) using Sutherland-Hodgman triangle clipping so
    every piece has watertight boundary vertices and exact 3D convex hulls.
    """
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    if len(v) < 4 or len(t) == 0:
        hv, ht = convex_hull_3d(v)
        return [(hv, ht)]

    mesh_vol = abs(hulls_mod.volume(v, t))
    tri_coords = v[t]  # (T, 3, 3)

    hv0, ht0, hvol0 = _piece_hull_and_vol(tri_coords)
    if mesh_vol > 1e-12 and (hvol0 / mesh_vol - 1.0) <= float(max_excess_volume):
        return [(hv0, ht0)]

    # Each piece: {"tris": (Ti,3,3), "hv": hv, "ht": ht, "hvol": float}
    pieces: list[dict[str, Any]] = [
        {"tris": tri_coords, "hv": hv0, "ht": ht0, "hvol": hvol0}
    ]

    max_h = max(1, int(max_hulls))
    while len(pieces) < max_h:
        total_hvol = sum(p["hvol"] for p in pieces)
        if mesh_vol > 1e-12 and (total_hvol / mesh_vol - 1.0) <= float(max_excess_volume):
            break

        # Try splitting the largest-hull piece first (or any piece that gives biggest volume savings)
        best_split: dict[str, Any] | None = None
        for p_idx, piece in enumerate(pieces):
            pts = piece["tris"].reshape(-1, 3)
            if len(pts) < 6:
                continue
            lo = pts.min(axis=0)
            hi = pts.max(axis=0)
            span = hi - lo
            parent_hvol = piece["hvol"]
            if parent_hvol <= 1e-12:
                continue

            for axis in range(3):
                if span[axis] <= 1e-6:
                    continue
                margin = 0.03 * span[axis]
                # Gather candidate offsets: exact interior vertex planes + quantiles
                vals = pts[:, axis]
                uniq = np.unique(np.round(vals, 5))
                interior_u = uniq[(uniq > lo[axis] + margin) & (uniq < hi[axis] - margin)]
                cands: list[float] = []
                if len(interior_u) <= 14:
                    cands.extend(float(x) for x in interior_u)
                else:
                    # Pick most frequent vertex planes (planar notches / inner walls) + uniform quantiles
                    vals_r = np.round(vals, 5)
                    u_vals, u_counts = np.unique(vals_r, return_counts=True)
                    mask_in = (u_vals > lo[axis] + margin) & (u_vals < hi[axis] - margin)
                    u_vals, u_counts = u_vals[mask_in], u_counts[mask_in]
                    if len(u_vals):
                        top_k = np.argsort(u_counts)[::-1][:10]
                        cands.extend(float(u_vals[k]) for k in top_k)
                    for q in (0.25, 0.38, 0.5, 0.62, 0.75):
                        cands.append(float(np.quantile(vals, q)))

                # Deduplicate candidates
                cands = sorted(set(round(c, 5) for c in cands if lo[axis] + margin < c < hi[axis] - margin))
                for offset in cands:
                    left_t, right_t = _split_triangles_by_plane(piece["tris"], axis, offset)
                    if len(left_t) == 0 or len(right_t) == 0:
                        continue
                    # Quick AABB reject before exact hull computation if AABB sum is tiny vs parent
                    lhv, lht, lvol = _piece_hull_and_vol(left_t)
                    rhv, rht, rvol = _piece_hull_and_vol(right_t)
                    if lvol <= 1e-12 or rvol <= 1e-12:
                        continue
                    saving = parent_hvol - (lvol + rvol)
                    if saving > parent_hvol * 0.015:
                        if best_split is None or saving > best_split["saving"]:
                            best_split = {
                                "p_idx": p_idx,
                                "saving": saving,
                                "left": {"tris": left_t, "hv": lhv, "ht": lht, "hvol": lvol},
                                "right": {"tris": right_t, "hv": rhv, "ht": rht, "hvol": rvol},
                            }

        if best_split is None:
            break

        idx = best_split["p_idx"]
        pieces.pop(idx)
        pieces.append(best_split["left"])
        pieces.append(best_split["right"])

    return [(p["hv"], p["ht"]) for p in pieces]


def _try_coacd_decompose(
    verts: np.ndarray,
    tris: np.ndarray,
    max_hulls: int = 8,
    threshold: float = 0.05,
) -> list[tuple[np.ndarray, np.ndarray]] | None:
    """Optionally run CoACD if importable in this Python environment; else None."""
    try:
        import coacd  # type: ignore  # noqa: PLC0415
    except ImportError:
        return None
    try:
        coacd.set_log_level("error")
        closed = hulls_mod.is_closed(tris)
        parts = coacd.run_coacd(
            coacd.Mesh(verts, tris),
            threshold=float(threshold),
            max_convex_hull=int(max_hulls),
            seed=0,
            preprocess_mode="off" if closed else "on",
            resolution=1000,
            mcts_iterations=40,
            mcts_max_depth=2,
            mcts_nodes=10,
        )
        out = [(np.asarray(pv, dtype=np.float64), np.asarray(pf, dtype=np.int64)) for pv, pf in parts]
        return out if out else None
    except Exception:
        return None


def decompose_convex_hulls(
    verts: np.ndarray,
    tris: np.ndarray,
    max_hulls: int = 8,
    max_excess_volume: float = MAX_EXCESS_VOLUME,
    use_coacd: bool = True,
) -> dict[str, Any]:
    """Decompose a mesh into convex hulls using CoACD when installed or pure-NumPy fallback."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    engine = "pure_numpy"
    hull_list: list[tuple[np.ndarray, np.ndarray]] | None = None

    if use_coacd:
        hull_list = _try_coacd_decompose(v, t, max_hulls=max_hulls)
        if hull_list is not None:
            engine = "coacd"

    if hull_list is None:
        hull_list = decompose_convex_hulls_pure(
            v, t, max_hulls=max_hulls, max_excess_volume=max_excess_volume
        )
        engine = "pure_numpy"

    return {"engine": engine, "hulls": hull_list}


# ---------------------------------------------------------------------------
# Phase 6.2c: Coverage & Excess-Volume Verifier (wraps kit/gen/hulls.py)
# ---------------------------------------------------------------------------

def audit_collision_fit(
    source_verts: np.ndarray,
    hull_meshes: list[tuple[np.ndarray, np.ndarray]],
    *,
    source_tris: np.ndarray | None = None,
    min_coverage: float = MIN_COVERAGE,
    max_excess: float = MAX_EXCESS_VOLUME,
    samples: int = 8000,
) -> dict[str, Any]:
    """Verify collision hull coverage (>= 99%) and excess volume (<= 35%).

    Wraps ``kit/gen/hulls.py``'s ``coverage``, ``volume``, and ``surface_points``.
    """
    v = np.asarray(source_verts, dtype=np.float64).reshape(-1, 3)
    if len(v) == 0 or not hull_meshes:
        return {
            "hull_count": len(hull_meshes),
            "coverage": 0.0,
            "excess_volume": None,
            "mesh_volume": 0.0,
            "hull_volumes": [],
            "min_coverage": float(min_coverage),
            "max_excess": float(max_excess),
            "coverage_ok": False,
            "excess_ok": False,
            "ok": False,
        }

    size = max(float(np.max(v.max(axis=0) - v.min(axis=0))), 1e-6)
    hull_vols = [abs(hulls_mod.volume(hv, ht)) for hv, ht in hull_meshes]

    if source_tris is not None and len(source_tris) > 0:
        t = np.asarray(source_tris, dtype=np.int64).reshape(-1, 3)
        pts = hulls_mod.surface_points(v, t, n=int(samples), seed=0)
        # Also include original vertices so sharp corners are always verified
        eval_pts = np.concatenate([pts, v], axis=0) if len(pts) else v
        ref_vol = abs(hulls_mod.volume(v, t))
    else:
        eval_pts = v
        hv_ref, ht_ref = convex_hull_3d(v)
        ref_vol = abs(hulls_mod.volume(hv_ref, ht_ref))

    cov = float(hulls_mod.coverage(eval_pts, hull_meshes, size))
    excess = (sum(hull_vols) / ref_vol - 1.0) if ref_vol > 1e-12 else None

    cov_ok = cov >= float(min_coverage)
    exc_ok = excess is not None and excess <= float(max_excess)
    return {
        "hull_count": len(hull_meshes),
        "coverage": round(cov, 4),
        "excess_volume": None if excess is None else round(float(excess), 4),
        "mesh_volume": round(float(ref_vol), 6),
        "hull_volumes": [round(float(x), 6) for x in hull_vols],
        "min_coverage": float(min_coverage),
        "max_excess": float(max_excess),
        "coverage_ok": bool(cov_ok),
        "excess_ok": bool(exc_ok),
        "ok": bool(cov_ok and exc_ok),
    }


# ---------------------------------------------------------------------------
# Phase 6.2d: Blender Collision Builder & Wireframe Preview Helper
# ---------------------------------------------------------------------------

def _extract_world_mesh(obj: Any) -> tuple[np.ndarray, np.ndarray]:
    """Extract triangulated world-space ``(verts, tris)`` from a Blender mesh object."""
    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(deps)
    me = eval_obj.to_mesh()
    try:
        me.calc_loop_triangles()
        n_v = len(me.vertices)
        verts = np.empty((n_v, 3), dtype=np.float64)
        mw = obj.matrix_world
        for i, vert in enumerate(me.vertices):
            w = mw @ vert.co
            verts[i] = (w.x, w.y, w.z)
        n_t = len(me.loop_triangles)
        tris = np.empty((n_t, 3), dtype=np.int64)
        for i, lt in enumerate(me.loop_triangles):
            tris[i] = (lt.vertices[0], lt.vertices[1], lt.vertices[2])
        return verts, tris
    finally:
        eval_obj.to_mesh_clear()


def _create_blender_hull_object(
    name: str,
    verts: np.ndarray,
    faces: np.ndarray,
    collection: Any,
) -> Any:
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts.tolist(), [], faces.tolist())
    me.update()
    obj = bpy.data.objects.new(name, me)
    collection.objects.link(obj)
    obj.display_type = "WIRE"
    return obj


def build_collision_hulls(
    obj: Any,
    profile: str = "roblox",
    max_hulls: int = 8,
    max_excess_volume: float = MAX_EXCESS_VOLUME,
    *,
    primitive_max_excess: float = PRIMITIVE_MAX_EXCESS,
    use_coacd: bool = True,
    collection: Any = None,
) -> dict[str, Any]:
    """Build engine-named collision hull objects for a Blender mesh object.

    Respects ``kit/core/export_profiles.py`` naming:
      - Unreal 5: ``UCX_<Name>_01``
      - Godot 4:  ``<Name>-col`` / ``<Name>_01-col``
      - Roblox / Unity: ``<Name>_Col`` / ``<Name>_Col_01``
    """
    if bpy is None:
        raise RuntimeError("build_collision_hulls requires Blender (bpy)")
    if obj is None or obj.type != "MESH":
        raise ValueError("build_collision_hulls expects a Blender MESH object")

    prof = export_profiles.get_profile(profile)
    verts, tris = _extract_world_mesh(obj)
    prim = fit_primitive_collider(verts, max_excess=primitive_max_excess, source_tris=tris)

    if prim["use_primitive"]:
        strategy = f"primitive:{prim['kind']}"
        engine = "primitive_fit"
        hull_list = [(prim["verts"], prim["faces"])]
    else:
        decomp = decompose_convex_hulls(
            verts,
            tris,
            max_hulls=max_hulls,
            max_excess_volume=max_excess_volume,
            use_coacd=use_coacd,
        )
        hull_list = decomp["hulls"]
        engine = decomp["engine"]
        strategy = f"convex_decomposition:{engine}"

    audit = audit_collision_fit(
        verts,
        hull_list,
        source_tris=tris,
        min_coverage=MIN_COVERAGE,
        max_excess=max_excess_volume,
    )

    target_col = collection or bpy.context.scene.collection
    created_objs = []
    created_names = []
    is_single = len(hull_list) == 1
    for idx, (hv, ht) in enumerate(hull_list):
        col_name = export_profiles.format_collision_name(
            obj.name, idx, profile=prof, single=is_single
        )
        col_obj = _create_blender_hull_object(col_name, hv, ht, target_col)
        col_obj["parallax_collider"] = True
        col_obj["parallax_collider_source"] = obj.name
        col_obj["parallax_collider_profile"] = prof.name
        col_obj["parallax_collider_strategy"] = strategy
        created_objs.append(col_obj)
        created_names.append(col_obj.name)

    return {
        "source": obj.name,
        "profile": prof.name,
        "strategy": strategy,
        "engine": engine,
        "primitive_analysis": {k: v for k, v in prim.items() if k not in ("verts", "faces")},
        "hull_count": len(created_objs),
        "collider_names": created_names,
        "collider_objects": created_objs,
        "audit": audit,
        "ok": bool(audit["ok"]),
    }


def render_collision_preview(
    source_obj: Any,
    hull_objs: list[Any],
    out_path: str,
    *,
    res: int = 768,
    title: str | None = None,
    audit: dict[str, Any] | None = None,
) -> str:
    """Render solid-shaded source mesh with brightly colored wireframe collision hulls overlaid."""
    if bpy is None:
        raise RuntimeError("render_collision_preview requires Blender (bpy)")

    sc = bpy.context.scene
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    prev_hide = {o: o.hide_render for o in sc.objects}
    prev_cam = sc.camera
    prev_engine = sc.render.engine
    prev_rx, prev_ry = sc.render.resolution_x, sc.render.resolution_y
    prev_trans = sc.render.film_transparent
    prev_vt = sc.view_settings.view_transform
    prev_look = sc.view_settings.look
    prev_exp = sc.view_settings.exposure
    prev_src_color = tuple(source_obj.color)

    palette = [
        (0.10, 0.92, 0.98, 1.0),  # Cyan
        (0.32, 0.98, 0.36, 1.0),  # Lime
        (1.00, 0.72, 0.14, 1.0),  # Amber
        (0.98, 0.28, 0.78, 1.0),  # Magenta
        (0.45, 0.65, 1.00, 1.0),  # Sky blue
        (0.98, 0.42, 0.25, 1.0),  # Coral
    ]

    wire_objs = []
    cam = None
    cam_data = None
    try:
        for o in sc.objects:
            if o.type in ("MESH", "CURVE", "FONT"):
                o.hide_render = True

        source_obj.hide_render = False
        source_obj.color = (0.48, 0.52, 0.58, 1.0)

        # Compute framing from source + hulls
        all_targets = [source_obj] + list(hull_objs)
        corners = [o.matrix_world @ Vector(c) for o in all_targets for c in o.bound_box]
        lo = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
        hi = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
        center = (lo + hi) * 0.5
        radius = max((hi - lo).length * 0.5, 0.1)

        # Create solid-renderable wireframe proxy copies of each hull with subtle outward inflation
        for idx, hobj in enumerate(hull_objs):
            wcopy = hobj.copy()
            wcopy.data = hobj.data.copy()
            wcopy.name = f"_col_wf_{idx}"
            sc.collection.objects.link(wcopy)
            wcopy.hide_render = False
            wcopy.display_type = "SOLID"
            wcopy.color = palette[idx % len(palette)]
            wf = wcopy.modifiers.new("_col_wf", "WIREFRAME")
            wf.thickness = max(1e-4, radius * 0.011)
            wf.offset = 0.008
            wf.use_replace = True
            wf.use_boundary = True
            wf.use_even_offset = True
            wire_objs.append(wcopy)

        cam_data = bpy.data.cameras.new("_col_prev_cam")
        cam = bpy.data.objects.new("_col_prev_cam", cam_data)
        sc.collection.objects.link(cam)
        cam_data.lens = 50.0
        view_dir = Vector((1.20, -1.35, 0.90)).normalized()
        dist = radius * 3.1
        cam.location = center + view_dir * dist
        cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
        cam_data.clip_start = max(0.001, dist * 0.02)
        cam_data.clip_end = dist * 10.0 + 50.0
        sc.camera = cam

        sc.render.engine = "BLENDER_WORKBENCH"
        sc.render.resolution_x = int(res)
        sc.render.resolution_y = int(res)
        sc.render.film_transparent = False
        sc.view_settings.view_transform = "Standard"
        sc.view_settings.look = "None"
        sc.view_settings.exposure = 0.0
        if sc.world is None:
            sc.world = bpy.data.worlds.new("_col_world")
        if sc.world.use_nodes:
            bg = sc.world.node_tree.nodes.get("Background")
            if bg is not None:
                bg.inputs[0].default_value = (0.10, 0.11, 0.13, 1.0)
        else:
            sc.world.color = (0.10, 0.11, 0.13)

        sh = sc.display.shading
        sh.light = "STUDIO"
        sh.color_type = "OBJECT"
        sh.show_cavity = True
        sh.cavity_type = "BOTH"
        sh.show_object_outline = True

        abs_out = os.path.abspath(out_path)
        sc.render.filepath = abs_out
        bpy.ops.render.render(write_still=True)

        # Stamp a clean header bar onto the rendered PNG using game_fidelity's pure-numpy bitmap font
        if title or audit is not None:
            import game_fidelity  # noqa: PLC0415

            raw = game_fidelity._load(abs_out)
            top_down = raw[::-1].copy()
            bar_h = 56
            H, W = top_down.shape[:2]
            canvas = np.zeros((H + bar_h, W, 4), dtype=np.float32)
            canvas[..., :3] = (0.11, 0.12, 0.15)
            canvas[..., 3] = 1.0
            canvas[bar_h:, :, :] = top_down

            hdr = title or f"COLLISION HULLS: {source_obj.name}"
            hdr_scale = 2 if (len(hdr) * 12 + 28 <= W) else 1
            game_fidelity._draw_text_rgb(canvas, 14, 10, hdr, color=(0.88, 0.93, 1.0), scale=hdr_scale)
            if audit is not None:
                ok_txt = "PASS" if audit.get("ok") else "FAIL"
                ok_col = (0.25, 0.92, 0.48) if audit.get("ok") else (0.98, 0.30, 0.28)
                cov_pct = (audit.get("coverage", 0.0) or 0.0) * 100.0
                exc_pct = (audit.get("excess_volume", 0.0) or 0.0) * 100.0
                line2 = (
                    f"{ok_txt} | HULLS {audit.get('hull_count', len(hull_objs))} | "
                    f"COV {cov_pct:.1f}% (>=99%) | EXC {exc_pct:+.1f}% (<=35%)"
                )
                l2_scale = 2 if (len(line2) * 12 + 28 <= W) else 1
                game_fidelity._draw_text_rgb(canvas, 14, 32, line2, color=ok_col, scale=l2_scale)
            game_fidelity._save_rgba_png_blender(abs_out, canvas)

        return abs_out
    finally:
        source_obj.color = prev_src_color
        for o, was_hidden in prev_hide.items():
            try:
                o.hide_render = was_hidden
            except ReferenceError:
                pass
        sc.camera = prev_cam
        sc.render.engine = prev_engine
        sc.render.resolution_x, sc.render.resolution_y = prev_rx, prev_ry
        sc.render.film_transparent = prev_trans
        sc.view_settings.view_transform = prev_vt
        sc.view_settings.look = prev_look
        sc.view_settings.exposure = prev_exp
        for w in wire_objs:
            w_me = w.data
            bpy.data.objects.remove(w, do_unlink=True)
            bpy.data.meshes.remove(w_me)
        if cam is not None:
            bpy.data.objects.remove(cam, do_unlink=True)
        if cam_data is not None:
            bpy.data.cameras.remove(cam_data)
