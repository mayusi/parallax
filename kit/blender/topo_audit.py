"""topo_audit.py — Wireframe & topology quality gate + visual diagnostic renderer.

Pure-numpy topology metrics (importable without Blender for fast unit tests) plus
Blender bmesh extraction and Workbench wireframe / heatmap rendering:
  - Sliver / needle triangle rate (aspect > 20 and min interior angle < 8 deg)
  - Face arity (tris, quads, n-gons) and triangulated quad-pair share (rbx_quads)
  - Pole valence >= 6 on non-flat surfaces (star poles that pinch shading)
  - Symmetry coherence across X/Y/Z axis
  - Flat-plane triangle waste (redundant coplanar interior vertices, rbx_topology)
  - Hard-edge <-> UV-seam synchronization rate
"""

import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_quads  # noqa: E402
import rbx_topology  # noqa: E402
import unit_scale as _unit_scale  # noqa: E402

SLIVER_ASPECT = 20.0
SLIVER_MIN_ANGLE_DEG = 8.0
SLIVER_MAX_WIDTH = 0.008
SLIVER_MAX_WIDTH_MM = SLIVER_MAX_WIDTH * _unit_scale.DEFAULT_MM_PER_UNIT
DEFAULT_SYM_TOL_MM = 0.28  # 1e-3 studs at 280 mm/stud
STAR_POLE_VALENCE = 6
SHARP_ANGLE_DEG = 30.0
FLAT_DEG = 1.0

THRESHOLDS = {
    "hardsurface": {
        "max_ngon_rate": 0.0,
        "max_sliver_rate": 0.005,
        "max_star_pole_rate": 0.02,
        "max_flat_waste": 0.10,
        "min_sharp_seam_sync": 0.99,
        "min_quad_rate": 0.75,
        "max_non_manifold_edges": 0,
        "max_floating_shells": 0,
    },
    "organic": {
        "max_ngon_rate": 0.0,
        "max_sliver_rate": 0.005,
        "max_star_pole_rate": 0.02,
        "max_flat_waste": 0.10,
        "min_sharp_seam_sync": 0.99,
        "min_quad_rate": 0.85,
        "min_symmetry": 0.90,
        "max_non_manifold_edges": 0,
        "max_floating_shells": 0,
    },
    "organic_scan": {
        "max_ngon_rate": 0.0,
        "max_sliver_rate": 0.005,
        "max_star_pole_rate": 0.02,
        "max_flat_waste": 0.10,
        "min_sharp_seam_sync": 0.99,
        "min_quad_rate": 0.85,
        "max_non_manifold_edges": 0,
        "max_floating_shells": 0,
    },
}


def _norm_edge(u, v):
    return (int(u), int(v)) if u <= v else (int(v), int(u))


def _poly_normal(verts, poly):
    """Newell normal for a polygon of 3+ vertex indices."""
    p = verts[np.asarray(poly, dtype=np.int64)]
    nxt = np.roll(p, -1, axis=0)
    n = np.cross(p - p.mean(axis=0), nxt - p.mean(axis=0)).sum(axis=0)
    length = float(np.linalg.norm(n))
    if length <= 1e-20:
        return np.array([0.0, 0.0, 0.0], dtype=np.float64)
    return n / length


def _fan_polys(polys):
    """Fan polygons of length >= 3 into triangles -> (tris (T, 3), tri_to_poly (T,))."""
    tris = []
    owners = []
    for idx, poly in enumerate(polys):
        if len(poly) < 3:
            continue
        p0 = int(poly[0])
        for k in range(1, len(poly) - 1):
            tris.append((p0, int(poly[k]), int(poly[k + 1])))
            owners.append(idx)
    if not tris:
        return np.zeros((0, 3), dtype=np.int64), np.zeros(0, dtype=np.int64)
    return np.asarray(tris, dtype=np.int64), np.asarray(owners, dtype=np.int64)


def face_arity_stats(polys):
    """Count triangles, quads, and n-gons (> 4 verts) across polygons."""
    total = len(polys)
    tris = 0
    quads = 0
    ngon_indices = []
    for i, p in enumerate(polys):
        n = len(p)
        if n == 3:
            tris += 1
        elif n == 4:
            quads += 1
        elif n > 4:
            ngon_indices.append(i)
    ngons = len(ngon_indices)
    denom = max(total, 1)
    return {
        "total_faces": int(total),
        "tris": int(tris),
        "quads": int(quads),
        "ngons": int(ngons),
        "tri_rate": round(tris / denom, 6),
        "quad_rate": round(quads / denom, 6),
        "ngon_rate": round(ngons / denom, 6),
        "ngon_indices": ngon_indices,
    }


def _good_quad_polys(verts, polys, planar_deg=20.0, corner_deg=40.0):
    """Return set of polygon indices that are clean, planar, near-rectangular quads."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    good = set()
    cos_corner = math.cos(math.radians(90.0 - float(corner_deg)))
    cos_planar = math.cos(math.radians(float(planar_deg)))
    for fi, poly in enumerate(polys):
        if len(poly) != 4:
            continue
        p = pts[np.asarray(poly, dtype=np.int64)]
        # Check planarity of the two triangles across diagonal 0-2
        n0 = np.cross(p[1] - p[0], p[2] - p[0])
        n1 = np.cross(p[2] - p[0], p[3] - p[0])
        ln0, ln1 = float(np.linalg.norm(n0)), float(np.linalg.norm(n1))
        if ln0 <= 1e-12 or ln1 <= 1e-12:
            continue
        if float(np.dot(n0 / ln0, n1 / ln1)) < cos_planar:
            continue
        ok = True
        for k in range(4):
            e_prev = p[(k - 1) % 4] - p[k]
            e_next = p[(k + 1) % 4] - p[k]
            lp, ln = float(np.linalg.norm(e_prev)), float(np.linalg.norm(e_next))
            if lp <= 1e-12 or ln <= 1e-12:
                ok = False
                break
            if abs(float(np.dot(e_prev / lp, e_next / ln))) > cos_corner:
                ok = False
                break
        if ok:
            good.add(fi)
    return good


def sliver_triangles(
    verts,
    tris,
    aspect_limit=SLIVER_ASPECT,
    min_angle_deg=SLIVER_MIN_ANGLE_DEG,
    width_limit=None,
):
    """Detect needle/sliver triangles by aspect ratio AND minimum interior angle."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    if not len(t) or not len(pts):
        return {
            "count": 0,
            "share": 0.0,
            "worst_aspect": 1.0,
            "min_angle_deg": 60.0,
            "mask": np.zeros(0, dtype=bool),
        }
    p = pts[t]
    e0 = p[:, 1] - p[:, 0]
    e1 = p[:, 2] - p[:, 1]
    e2 = p[:, 0] - p[:, 2]
    l0 = np.linalg.norm(e0, axis=1)
    l1 = np.linalg.norm(e1, axis=1)
    l2 = np.linalg.norm(e2, axis=1)
    longest = np.maximum(l0, np.maximum(l1, l2))
    cross = np.cross(e0, -e2)
    area = 0.5 * np.linalg.norm(cross, axis=1)
    real = area > 1e-12

    aspect = np.ones(len(t), dtype=np.float64)
    aspect[real] = (longest[real] ** 2) / (2.0 * area[real])

    # Interior angles at corners 0, 1, 2
    def _angle(u, v, lu, lv):
        denom = np.maximum(lu * lv, 1e-24)
        cos_a = np.clip((u * v).sum(axis=1) / denom, -1.0, 1.0)
        return np.degrees(np.arccos(cos_a))

    a0 = _angle(e0, -e2, l0, l2)
    a1 = _angle(-e0, e1, l0, l1)
    a2 = _angle(-e1, e2, l1, l2)
    min_ang = np.minimum(a0, np.minimum(a1, a2))

    thin = real & (aspect > float(aspect_limit)) & (min_ang < float(min_angle_deg))
    if width_limit is not None:
        altitude = (2.0 * area) / np.maximum(longest, 1e-24)
        thin &= altitude < float(width_limit)

    real_count = max(int(real.sum()), 1)
    return {
        "count": int(thin.sum()),
        "share": round(float(thin.sum()) / real_count, 6),
        "worst_aspect": round(float(aspect[real].max()) if real.any() else 1.0, 2),
        "min_angle_deg": round(float(min_ang[real].min()) if real.any() else 60.0, 2),
        "mask": thin,
    }


def pole_valence(verts, polys, min_valence=STAR_POLE_VALENCE, flat_deg=FLAT_DEG):
    """Measure vertex valence from polygon edges; flag star poles (>= min_valence) on curved regions."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    nv = len(pts)
    if not nv or not polys:
        return {
            "star_poles": [],
            "star_pole_count": 0,
            "star_pole_rate": 0.0,
            "max_valence": 0,
            "valence_hist": {"3": 0, "4": 0, "5": 0, "6+": 0},
        }

    edges = []
    vert_polys = [[] for _ in range(nv)]
    poly_normals = np.zeros((len(polys), 3), dtype=np.float64)
    for fi, poly in enumerate(polys):
        m = len(poly)
        if m < 3:
            continue
        poly_normals[fi] = _poly_normal(pts, poly)
        for k in range(m):
            u = int(poly[k])
            v = int(poly[(k + 1) % m])
            edges.append(_norm_edge(u, v))
            vert_polys[u].append(fi)

    if not edges:
        return {
            "star_poles": [],
            "star_pole_count": 0,
            "star_pole_rate": 0.0,
            "max_valence": 0,
            "valence_hist": {"3": 0, "4": 0, "5": 0, "6+": 0},
        }

    uniq_edges = np.unique(np.asarray(edges, dtype=np.int64), axis=0)
    valence = np.bincount(uniq_edges.ravel(), minlength=nv)
    used_mask = valence > 0
    used_count = max(int(used_mask.sum()), 1)

    cos_flat = math.cos(math.radians(float(flat_deg)))
    star_poles = []
    for v in np.flatnonzero(valence >= int(min_valence)):
        fids = vert_polys[int(v)]
        if not fids:
            continue
        ns = poly_normals[fids]
        norms = np.linalg.norm(ns, axis=1)
        ns = ns[norms > 0.5]
        if len(ns) >= 2 and float((ns @ ns[0]).min()) < cos_flat:
            star_poles.append(int(v))

    hist = {
        "3": int((valence[used_mask] == 3).sum()),
        "4": int((valence[used_mask] == 4).sum()),
        "5": int((valence[used_mask] == 5).sum()),
        "6+": int((valence[used_mask] >= 6).sum()),
    }
    return {
        "star_poles": star_poles,
        "star_pole_count": len(star_poles),
        "star_pole_rate": round(len(star_poles) / used_count, 6),
        "max_valence": int(valence[used_mask].max()) if used_mask.any() else 0,
        "valence_hist": hist,
    }


def symmetry_coherence(verts, axis="X", tol=1e-3, center_on_origin=False):
    """Measure bilateral vertex symmetry across `axis` (X, Y, or Z) in O(N) time & bounded RAM."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    ax_name = axis.upper()
    if ax_name not in ("X", "Y", "Z"):
        raise ValueError(f"axis must be X, Y, or Z (got {axis!r})")
    ax = {"X": 0, "Y": 1, "Z": 2}[ax_name]
    n = len(pts)
    if not n:
        return {"axis": ax_name, "matched": 0, "total": 0, "rate": 1.0, "max_error": 0.0}

    center = 0.0 if center_on_origin else 0.5 * float(pts[:, ax].min() + pts[:, ax].max())
    mirrored = pts.copy()
    mirrored[:, ax] = 2.0 * center - mirrored[:, ax]
    tol_f = max(float(tol), 0.0)
    tol2 = tol_f * tol_f

    if n <= 1024:
        # Small mesh fast path (< 12 MB RAM, < 2 ms)
        min_dists = np.empty(n, dtype=np.float64)
        batch = 256
        for start in range(0, n, batch):
            end = min(n, start + batch)
            diff = mirrored[start:end, None, :] - pts[None, :, :]
            d2 = (diff * diff).sum(axis=2)
            min_dists[start:end] = np.sqrt(d2.min(axis=1))
        matched = int((min_dists <= tol_f).sum())
        return {
            "axis": ax_name,
            "matched": matched,
            "total": int(n),
            "rate": round(matched / n, 6),
            "max_error": round(float(min_dists.max()), 6),
        }

    # O(N) pure-NumPy 3D spatial voxel hash grid (< 40 MB RAM, < 0.25s on 300k verts).
    min_c = np.minimum(pts.min(axis=0), mirrored.min(axis=0))
    max_c = np.maximum(pts.max(axis=0), mirrored.max(axis=0))
    span = float(np.max(max_c - min_c))
    if span <= 1e-12:
        return {"axis": ax_name, "matched": int(n), "total": int(n), "rate": 1.0, "max_error": 0.0}

    # Cell size >= tol guarantees every neighbor within `tol` lies in the 27 adjacent cells.
    grid_div = min(1024.0, max(64.0, (float(n) ** (1.0 / 3.0)) * 5.0))
    cell = max(tol_f, span / grid_div, 1e-9)
    inv_cell = 1.0 / cell

    p_idx = np.floor((pts - min_c) * inv_cell).astype(np.int64) + 1
    p_keys = (p_idx[:, 0] << 40) | (p_idx[:, 1] << 20) | p_idx[:, 2]
    order = np.argsort(p_keys, kind="quicksort")
    sorted_keys = p_keys[order]
    sorted_pts = pts[order]
    uniq_keys, cell_starts, cell_counts = np.unique(sorted_keys, return_index=True, return_counts=True)
    n_uniq = len(uniq_keys)

    q_scaled = (mirrored - min_c) * inv_cell
    q_floor = np.floor(q_scaled)
    q_frac = (q_scaled - q_floor).astype(np.float32)  # fractional position in [0, 1) within cell
    q_idx = q_floor.astype(np.int64) + 1
    del q_scaled, q_floor
    min_d2 = np.full(n, np.inf, dtype=np.float64)
    cell_sq = cell * cell
    tol2_eps = tol2 + 1e-18

    # Check (0, 0, 0) first so exact/close matches prune almost all 26 neighbor cell lookups.
    offsets = [(0, 0, 0)] + [
        (dx, dy, dz)
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
        for dz in (-1, 0, 1)
        if (dx, dy, dz) != (0, 0, 0)
    ]

    for dx, dy, dz in offsets:
        if dx == 0 and dy == 0 and dz == 0:
            cand = np.arange(n, dtype=np.int64)
        else:
            # Exact lower-bound squared distance from each query point to the (dx, dy, dz) neighbor cell.
            # Any neighbor cell farther than `tol` cannot yield a match within `tol`.
            lb = np.zeros(n, dtype=np.float32)
            if dx == -1:
                lb += q_frac[:, 0] * q_frac[:, 0]
            elif dx == 1:
                t = 1.0 - q_frac[:, 0]
                lb += t * t
            if dy == -1:
                lb += q_frac[:, 1] * q_frac[:, 1]
            elif dy == 1:
                t = 1.0 - q_frac[:, 1]
                lb += t * t
            if dz == -1:
                lb += q_frac[:, 2] * q_frac[:, 2]
            elif dz == 1:
                t = 1.0 - q_frac[:, 2]
                lb += t * t
            limit = np.minimum(min_d2, tol2_eps)
            cand = np.flatnonzero(lb * cell_sq <= limit)
            if not len(cand):
                continue

        q_keys = ((q_idx[cand, 0] + dx) << 40) | ((q_idx[cand, 1] + dy) << 20) | (q_idx[cand, 2] + dz)
        pos = np.searchsorted(uniq_keys, q_keys)
        safe_pos = np.minimum(pos, n_uniq - 1)
        hit_mask = (pos < n_uniq) & (uniq_keys[safe_pos] == q_keys)
        if not hit_mask.any():
            continue
        active = cand[hit_mask]
        act_pos = pos[hit_mask]
        act_start = cell_starts[act_pos]
        act_cnt = cell_counts[act_pos]
        k = 0
        while len(active):
            diff = mirrored[active] - sorted_pts[act_start + k]
            d2 = (diff * diff).sum(axis=1)
            better = d2 < min_d2[active]
            if better.any():
                min_d2[active[better]] = d2[better]
            k += 1
            keep = act_cnt > k
            if not keep.any():
                break
            active = active[keep]
            act_start = act_start[keep]
            act_cnt = act_cnt[keep]

    matched_mask = min_d2 <= tol2
    matched = int(matched_mask.sum())

    max_err = math.sqrt(float(min_d2[matched_mask].max())) if matched_mask.any() else 0.0
    unmatched = np.flatnonzero(~matched_mask)
    if len(unmatched):
        # Compute accurate max_error for unmatched vertices without blowing RAM.
        if len(unmatched) <= 128:
            probe_idx = unmatched
        else:
            # Combine bounding extrema of unmatched points with deterministic strided samples.
            u_pts = mirrored[unmatched]
            ext_local = set()
            for d_i in range(3):
                ext_local.add(int(np.argmin(u_pts[:, d_i])))
                ext_local.add(int(np.argmax(u_pts[:, d_i])))
            step = max(1, len(unmatched) // 96)
            for li in range(0, len(unmatched), step):
                ext_local.add(li)
            probe_idx = unmatched[sorted(ext_local)[:128]]
        probes = mirrored[probe_idx]
        probe_min_d2 = np.full(len(probes), np.inf, dtype=np.float64)
        p_chunk = 2048
        for s0 in range(0, n, p_chunk):
            s1 = min(n, s0 + p_chunk)
            diff = probes[:, None, :] - pts[None, s0:s1, :]
            d2 = (diff * diff).sum(axis=2).min(axis=1)
            probe_min_d2 = np.minimum(probe_min_d2, d2)
        max_err = max(max_err, math.sqrt(float(probe_min_d2.max())))

    return {
        "axis": ax_name,
        "matched": matched,
        "total": int(n),
        "rate": round(matched / n, 6),
        "max_error": round(float(max_err), 6),
    }


def mesh_health_stats(
    verts,
    polys,
    tiny_shell_face_ratio: float = 0.005,
    tiny_shell_area_ratio: float = 0.005,
):
    """Detect non-manifold edges (len(edge_faces) > 2) and tiny floating noise shells."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    nf = len(polys)
    if not len(pts) or nf == 0:
        return {
            "non_manifold_edges": 0,
            "boundary_edges": 0,
            "connected_components": 0,
            "floating_shells": 0,
            "floating_shell_faces": 0,
            "largest_component_faces": 0,
        }

    edge_faces: dict[tuple[int, int], list[int]] = {}
    face_areas = np.zeros(nf, dtype=np.float64)
    for fi, poly in enumerate(polys):
        m = len(poly)
        if m < 3:
            continue
        p0 = pts[poly[0]]
        a_sum = 0.0
        for k in range(1, m - 1):
            a_sum += 0.5 * float(np.linalg.norm(np.cross(pts[poly[k]] - p0, pts[poly[k + 1]] - p0)))
        face_areas[fi] = a_sum
        for k in range(m):
            ek = _norm_edge(poly[k], poly[(k + 1) % m])
            edge_faces.setdefault(ek, []).append(fi)

    non_manifold_edges = 0
    boundary_edges = 0
    # Union-find across shared edges for fast O(F) connected component counting
    parent = list(range(nf))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for fids in edge_faces.values():
        deg = len(fids)
        if deg > 2:
            non_manifold_edges += 1
        elif deg == 1:
            boundary_edges += 1
        if deg >= 2:
            r0 = _find(fids[0])
            for fid in fids[1:]:
                r1 = _find(fid)
                if r0 != r1:
                    parent[r1] = r0

    comp_faces: dict[int, int] = {}
    comp_areas: dict[int, float] = {}
    for fi in range(nf):
        r = _find(fi)
        comp_faces[r] = comp_faces.get(r, 0) + 1
        comp_areas[r] = comp_areas.get(r, 0.0) + float(face_areas[fi])

    comps = sorted(
        ((comp_faces[r], comp_areas[r]) for r in comp_faces),
        key=lambda t: (-t[0], -t[1]),
    )
    total_area = max(float(face_areas.sum()), 1e-12)
    floating_shells = 0
    floating_shell_faces = 0
    if len(comps) > 1:
        for c_cnt, c_area in comps[1:]:
            if (c_cnt / nf) < float(tiny_shell_face_ratio) and (c_area / total_area) < float(tiny_shell_area_ratio):
                floating_shells += 1
                floating_shell_faces += c_cnt

    return {
        "non_manifold_edges": int(non_manifold_edges),
        "boundary_edges": int(boundary_edges),
        "connected_components": int(len(comps)),
        "floating_shells": int(floating_shells),
        "floating_shell_faces": int(floating_shell_faces),
        "largest_component_faces": int(comps[0][0]) if comps else 0,
    }


def sharp_seam_sync(verts, polys, sharp_edges=None, seam_edges=None, sharp_deg=SHARP_ANGLE_DEG):
    """Compare sharp/hard edges against UV seam edges."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    seam_set = {_norm_edge(u, v) for u, v in (seam_edges or ())}

    if sharp_edges is not None:
        sharp_set = {_norm_edge(u, v) for u, v in sharp_edges}
    else:
        sharp_set = set()
        edge_faces = {}
        normals = [_poly_normal(pts, p) if len(p) >= 3 else np.zeros(3) for p in polys]
        for fi, poly in enumerate(polys):
            m = len(poly)
            if m < 3:
                continue
            for k in range(m):
                ek = _norm_edge(poly[k], poly[(k + 1) % m])
                edge_faces.setdefault(ek, []).append(fi)
        cos_sharp = math.cos(math.radians(float(sharp_deg)))
        for ek, fids in edge_faces.items():
            if len(fids) == 2:
                n0, n1 = normals[fids[0]], normals[fids[1]]
                if np.linalg.norm(n0) > 0.5 and np.linalg.norm(n1) > 0.5:
                    if float(n0 @ n1) <= cos_sharp:
                        sharp_set.add(ek)

    with_seam = len(sharp_set & seam_set)
    missing = sorted(sharp_set - seam_set)
    sync_rate = 1.0 if not sharp_set else with_seam / len(sharp_set)
    return {
        "sharp_count": len(sharp_set),
        "seam_count": len(seam_set),
        "sharp_with_seam": with_seam,
        "sharp_without_seam": len(missing),
        "sync_rate": round(sync_rate, 6),
        "missing_edges": [list(e) for e in missing],
    }


def evaluate_gates(report, profile="hardsurface", require_symmetry=None):
    """Evaluate an audit report against THRESHOLDS[profile]."""
    if profile not in THRESHOLDS:
        raise ValueError(f"Unknown topology profile {profile!r}")
    bar = THRESHOLDS[profile]
    gates = {}
    issues = []

    def _add(name, ok, value, limit, fix):
        gates[name] = {"ok": bool(ok), "value": value, "limit": limit, "fix": "" if ok else fix}
        if not ok:
            issues.append(f"{name}: {value} (limit {limit}) — {fix}")

    arity = report["arity"]
    _add(
        "ngons",
        arity["ngon_rate"] <= bar["max_ngon_rate"],
        arity["ngon_rate"],
        f"<= {bar['max_ngon_rate']}",
        f"remove {arity['ngons']} n-gon(s) by triangulating/re-quadrangulating planar faces",
    )
    _add(
        "slivers",
        report["slivers"]["share"] <= bar["max_sliver_rate"],
        report["slivers"]["share"],
        f"<= {bar['max_sliver_rate']}",
        f"clean {report['slivers']['count']} sliver triangle(s) (worst aspect {report['slivers']['worst_aspect']})",
    )
    _add(
        "star_poles",
        report["poles"]["star_pole_rate"] <= bar["max_star_pole_rate"],
        report["poles"]["star_pole_rate"],
        f"<= {bar['max_star_pole_rate']}",
        f"reduce valence on {report['poles']['star_pole_count']} curved star pole(s) (>= {STAR_POLE_VALENCE} edges)",
    )
    _add(
        "flat_waste",
        report["flat_waste"]["share"] <= bar["max_flat_waste"],
        report["flat_waste"]["share"],
        f"<= {bar['max_flat_waste']}",
        f"dissolve {report['flat_waste']['verts']} redundant interior coplanar vertices",
    )
    _add(
        "sharp_seam_sync",
        report["sharp_seam"]["sync_rate"] >= bar["min_sharp_seam_sync"],
        report["sharp_seam"]["sync_rate"],
        f">= {bar['min_sharp_seam_sync']}",
        f"mark UV seams on {report['sharp_seam']['sharp_without_seam']} sharp edge(s) to prevent normal bleed",
    )
    _add(
        "quad_rate",
        arity["quad_rate"] >= bar["min_quad_rate"],
        arity["quad_rate"],
        f">= {bar['min_quad_rate']}",
        "preserve quad edge loops instead of triangulated decimation soup",
    )
    if "health" in report or "non_manifold_edges" in report:
        nm_edges = int(
            report.get("non_manifold_edges", report.get("health", {}).get("non_manifold_edges", 0))
        )
        max_nm = int(bar.get("max_non_manifold_edges", 0))
        _add(
            "non_manifold",
            nm_edges <= max_nm,
            nm_edges,
            f"<= {max_nm}",
            f"repair {nm_edges} non-manifold edge(s) (len(edge_faces) > 2) before retopology/export",
        )
        fl_shells = int(
            report.get("floating_shells", report.get("health", {}).get("floating_shells", 0))
        )
        max_fs = int(bar.get("max_floating_shells", 0))
        _add(
            "floating_shells",
            fl_shells <= max_fs,
            fl_shells,
            f"<= {max_fs}",
            f"strip {fl_shells} tiny disconnected floating noise shell(s)",
        )

    enforce_sym = False
    min_sym_bar = bar.get("min_symmetry", 0.90)
    if require_symmetry is True:
        enforce_sym = True
    elif require_symmetry is False:
        enforce_sym = False
    elif isinstance(require_symmetry, str) and require_symmetry.strip().lower() == "auto":
        # Auto-check: enforce strict symmetry only on approximately symmetric meshes (>= 0.65);
        # inherently asymmetric organic scans (< 0.65) are not penalized.
        enforce_sym = bool(report["symmetry"]["rate"] >= 0.65)
    else:
        enforce_sym = "min_symmetry" in bar and bar["min_symmetry"] is not None

    if enforce_sym:
        _add(
            "symmetry",
            report["symmetry"]["rate"] >= min_sym_bar,
            report["symmetry"]["rate"],
            f">= {min_sym_bar}",
            f"restore {report['symmetry']['axis']}-axis symmetry ({report['symmetry']['matched']}/{report['symmetry']['total']})",
        )

    return {"gates": gates, "pass": len(issues) == 0, "issues": issues}


def _resolve_scale(unit_scale="studs", mm_per_unit=None, scene=None):
    """Resolve (scale_name, mm_per_unit) supporting unit_scale='auto'."""
    if mm_per_unit is not None:
        mm = _unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
        name = str(unit_scale) if isinstance(unit_scale, str) else "custom"
        return name, mm
    if isinstance(unit_scale, str) and unit_scale.strip().lower() == "auto":
        return _unit_scale.detect_blender_unit_scale(scene)
    mm = _unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=None)
    name = str(unit_scale) if isinstance(unit_scale, str) else "custom"
    return name, mm


def _structural_hole_support_verts(verts, polys, flat_deg=FLAT_DEG):
    """Return bool mask of intentional clean quad-support vertices on perforated (holed) planar islands.

    A coplanar connected polygon cluster with >= 2 boundary edge loops (1 outer perimeter +
    >= 1 internal cutout/hole loop) requires concentric quad support rings and orthogonal bridge
    loops to prevent long chord slivers and hole-rim star poles. Clean non-pole quad-support
    vertices (`3 <= valence <= 5`, incident to quads/support-tris) on such perforated clusters are
    marked structural so `flat_waste` does not penalize intentional hole topology, while useless
    subdivision on unholed flat faces (`boundary_loops <= 1`) remains fully flagged.
    """
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    nv = len(pts)
    n_polys = len(polys)
    keep = np.zeros(nv, dtype=bool)
    if not nv or n_polys < 2:
        return keep

    poly_normals = np.zeros((n_polys, 3), dtype=np.float64)
    edge_faces = {}
    vert_polys = [[] for _ in range(nv)]
    vert_edges = [set() for _ in range(nv)]
    for fi, poly in enumerate(polys):
        m = len(poly)
        if m < 3:
            continue
        poly_normals[fi] = _poly_normal(pts, poly)
        for k in range(m):
            u = int(poly[k])
            v = int(poly[(k + 1) % m])
            ek = _norm_edge(u, v)
            edge_faces.setdefault(ek, []).append(fi)
            vert_polys[u].append(fi)
            vert_edges[u].add(ek)
            vert_edges[v].add(ek)

    cos_flat = math.cos(math.radians(float(flat_deg)))
    adj = [[] for _ in range(n_polys)]
    for fids in edge_faces.values():
        if len(fids) == 2:
            f0, f1 = fids
            n0, n1 = poly_normals[f0], poly_normals[f1]
            if np.linalg.norm(n0) > 0.5 and np.linalg.norm(n1) > 0.5 and float(n0 @ n1) >= cos_flat:
                adj[f0].append(f1)
                adj[f1].append(f0)

    seen = [False] * n_polys
    for seed in range(n_polys):
        if seen[seed] or len(polys[seed]) < 3:
            continue
        comp = []
        stack = [seed]
        seen[seed] = True
        while stack:
            u = stack.pop()
            comp.append(u)
            for nb in adj[u]:
                if not seen[nb]:
                    seen[nb] = True
                    stack.append(nb)
        if len(comp) < 2:
            continue

        comp_set = set(comp)
        boundary_edges = []
        comp_verts = set()
        for fi in comp:
            poly = polys[fi]
            m = len(poly)
            comp_verts.update(poly)
            for k in range(m):
                ek = _norm_edge(poly[k], poly[(k + 1) % m])
                if sum(1 for x in edge_faces[ek] if x in comp_set) == 1:
                    boundary_edges.append(ek)

        # Count connected boundary components (1 = simply connected / unholed; >= 2 = contains hole(s)).
        b_adj = {}
        for a, b in boundary_edges:
            b_adj.setdefault(a, []).append(b)
            b_adj.setdefault(b, []).append(a)
        b_seen = set()
        n_loops = 0
        for bv in b_adj:
            if bv in b_seen:
                continue
            n_loops += 1
            q = [bv]
            b_seen.add(bv)
            while q:
                cur = q.pop()
                for nxt in b_adj[cur]:
                    if nxt not in b_seen:
                        b_seen.add(nxt)
                        q.append(nxt)

        if n_loops < 2:
            continue

        # Perforated planar island: exempt clean non-pole quad-support interior vertices.
        for vid in comp_verts:
            if vid in b_adj:
                continue
            val = len(vert_edges[vid])
            if not (3 <= val <= 5):
                continue
            inc = vert_polys[vid]
            if inc and all(len(polys[fi]) in (3, 4) for fi in inc) and any(len(polys[fi]) == 4 for fi in inc):
                keep[vid] = True
    return keep


def audit_mesh_data(
    verts,
    polys,
    sharp_edges=None,
    seam_edges=None,
    axis="X",
    sym_tol=None,
    sharp_deg=SHARP_ANGLE_DEG,
    profile="hardsurface",
    width_limit=None,
    center_on_origin=False,
    unit_scale="studs",
    mm_per_unit=None,
    sym_tol_mm=None,
    width_limit_mm=None,
    require_symmetry=None,
):
    """Run all pure-numpy topology metrics and gate checks on verts + polys."""
    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    if sym_tol is None:
        tol_mm = DEFAULT_SYM_TOL_MM if sym_tol_mm is None else float(sym_tol_mm)
        eff_sym_tol = _unit_scale.mm_to_units(tol_mm, mm_per_unit=mm_per_u)
    else:
        eff_sym_tol = float(sym_tol)

    if width_limit is None and width_limit_mm is not None:
        eff_width_limit = _unit_scale.mm_to_units(float(width_limit_mm), mm_per_unit=mm_per_u)
    else:
        eff_width_limit = width_limit

    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    poly_list = [tuple(int(i) for i in p) for p in polys]
    tris, _owners = _fan_polys(poly_list)

    arity = face_arity_stats(poly_list)
    sliv = sliver_triangles(pts, tris, width_limit=eff_width_limit)
    # A clean rectangular quad (e.g. a long chamfer bevel strip or cylinder quad) is NOT a sliver triangle.
    good_quads = _good_quad_polys(pts, poly_list)
    if good_quads and len(sliv["mask"]):
        raw_mask = sliv["mask"].copy()
        for ti, fi in enumerate(_owners.tolist()):
            if fi in good_quads:
                raw_mask[ti] = False
        real_area_count = max(len(tris), 1)
        sliv = {
            "count": int(raw_mask.sum()),
            "share": round(float(raw_mask.sum()) / real_area_count, 6),
            "worst_aspect": sliv["worst_aspect"] if raw_mask.any() else 1.0,
            "min_angle_deg": sliv["min_angle_deg"] if raw_mask.any() else 60.0,
            "mask": raw_mask,
        }
    poles = pole_valence(pts, poly_list)
    sym = symmetry_coherence(pts, axis=axis, tol=eff_sym_tol, center_on_origin=center_on_origin)
    sym["max_error_mm"] = round(_unit_scale.units_to_mm(sym["max_error"], mm_per_unit=mm_per_u), 4)
    if len(tris):
        hole_keep = _structural_hole_support_verts(pts, poly_list)
        raw_waste = rbx_topology.waste(pts, tris)
        waste = rbx_topology.waste(pts, tris, keep=hole_keep) if hole_keep.any() else raw_waste
    else:
        raw_waste = waste = {"verts": 0, "tris": 0, "share": 0.0}
    q_share, tri_count = rbx_quads.polygon_share(poly_list, pts)
    seam = sharp_seam_sync(pts, poly_list, sharp_edges=sharp_edges, seam_edges=seam_edges, sharp_deg=sharp_deg)
    health = mesh_health_stats(pts, poly_list)

    report = {
        "profile": profile,
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
        "counts": {
            "verts": int(len(pts)),
            "polys": int(len(poly_list)),
            "tris": int(tri_count),
        },
        "arity": {k: v for k, v in arity.items() if k != "ngon_indices"},
        "quad_share": round(float(q_share), 6),
        "slivers": {k: v for k, v in sliv.items() if k != "mask"},
        "poles": poles,
        "symmetry": sym,
        "non_manifold_edges": health["non_manifold_edges"],
        "floating_shells": health["floating_shells"],
        "health": health,
        "flat_waste": {
            "verts": int(waste["verts"]),
            "tris": int(waste["tris"]),
            "share": float(waste["share"]),
            "raw_verts": int(raw_waste["verts"]),
            "raw_share": float(raw_waste["share"]),
            "hole_support_exempt_verts": int(max(0, raw_waste["verts"] - waste["verts"])),
        },
        "sharp_seam": {
            "sharp_count": seam["sharp_count"],
            "seam_count": seam["seam_count"],
            "sharp_with_seam": seam["sharp_with_seam"],
            "sharp_without_seam": seam["sharp_without_seam"],
            "sync_rate": seam["sync_rate"],
        },
    }
    verdict = evaluate_gates(report, profile=profile, require_symmetry=require_symmetry)
    report.update(verdict)
    return report


def extract_object_data(obj, sharp_deg=SHARP_ANGLE_DEG):
    """Extract world-space verts, polys, sharp edges, and UV seam edges from a Blender mesh object."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    mw = obj.matrix_world
    verts = np.array([tuple(mw @ v.co) for v in bm.verts], dtype=np.float64)
    polys = [tuple(v.index for v in f.verts) for f in bm.faces]

    uv_layer = bm.loops.layers.uv.active
    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    sharp_edges = set()
    seam_edges = set()

    for e in bm.edges:
        ek = _norm_edge(e.verts[0].index, e.verts[1].index)
        is_sharp = not e.smooth
        if not is_sharp and len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_sharp:
                is_sharp = True
        if is_sharp:
            sharp_edges.add(ek)

        is_seam = bool(e.seam)
        if not is_seam and uv_layer is not None and len(e.link_faces) == 2:
            f0, f1 = e.link_faces[0], e.link_faces[1]
            uv0 = {l.vert.index: l[uv_layer].uv for l in f0.loops if l.vert in e.verts}
            uv1 = {l.vert.index: l[uv_layer].uv for l in f1.loops if l.vert in e.verts}
            for vid in uv0:
                if vid in uv1 and (uv0[vid] - uv1[vid]).length > 1e-4:
                    is_seam = True
                    break
        if is_seam:
            seam_edges.add(ek)

    bm.free()
    return verts, polys, sharp_edges, seam_edges


def audit_object(
    obj,
    profile="hardsurface",
    axis="X",
    sym_tol=None,
    sharp_deg=SHARP_ANGLE_DEG,
    width_limit=None,
    unit_scale="studs",
    mm_per_unit=None,
    sym_tol_mm=None,
    width_limit_mm=None,
    require_symmetry=None,
):
    """Run full topology audit on a Blender mesh object."""
    scene = None
    if isinstance(unit_scale, str) and unit_scale.strip().lower() == "auto" and mm_per_unit is None:
        import bpy  # noqa: PLC0415

        scene = getattr(bpy.context, "scene", None)
    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit, scene=scene)
    verts, polys, sharp_edges, seam_edges = extract_object_data(obj, sharp_deg=sharp_deg)
    return audit_mesh_data(
        verts,
        polys,
        sharp_edges=sharp_edges,
        seam_edges=seam_edges,
        axis=axis,
        sym_tol=sym_tol,
        sharp_deg=sharp_deg,
        profile=profile,
        width_limit=width_limit,
        unit_scale=scale_name,
        mm_per_unit=mm_per_u,
        sym_tol_mm=sym_tol_mm,
        width_limit_mm=width_limit_mm,
        require_symmetry=require_symmetry,
    )


def render_topology_sheet(obj, out_dir, name, res=1024, sharp_deg=SHARP_ANGLE_DEG):
    """Render wireframe-over-clay, clean shaded, and topology-heatmap 3/4 views for `obj`."""
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    os.makedirs(out_dir, exist_ok=True)
    sc = bpy.context.scene

    verts, polys, sharp_edges, seam_edges = extract_object_data(obj, sharp_deg=sharp_deg)
    tris, tri_owners = _fan_polys(polys)
    sliv = sliver_triangles(verts, tris)
    good_quads = _good_quad_polys(verts, polys)
    poles = pole_valence(verts, polys)
    seam_info = sharp_seam_sync(verts, polys, sharp_edges=sharp_edges, seam_edges=seam_edges, sharp_deg=sharp_deg)

    sliver_polys = {
        int(tri_owners[i])
        for i in np.flatnonzero(sliv["mask"])
        if int(tri_owners[i]) not in good_quads
    }
    star_set = set(poles["star_poles"])
    missing_edge_set = {_norm_edge(u, v) for u, v in seam_info["missing_edges"]}

    # Assign per-face topology heatmap colors on a temporary duplicate.
    cp = obj.copy()
    cp.data = obj.data.copy()
    cp.name = f"_topo_heat_{name}"
    sc.collection.objects.link(cp)
    me = cp.data
    while me.color_attributes:
        me.color_attributes.remove(me.color_attributes[0])
    attr = me.color_attributes.new("_topo_heat", "BYTE_COLOR", "CORNER")
    me.color_attributes.active_color = attr

    colors = np.zeros((len(me.loops), 4), dtype=np.float32)
    for fi, poly in enumerate(me.polygons):
        v_ids = [int(v) for v in poly.vertices]
        m = len(v_ids)
        poly_edges = {_norm_edge(v_ids[k], v_ids[(k + 1) % m]) for k in range(m)}
        if fi in sliver_polys:
            rgba = (1.0, 0.05, 0.10, 1.0)
        elif m > 4:
            rgba = (0.95, 0.35, 0.10, 1.0)
        elif any(v in star_set for v in v_ids):
            rgba = (0.85, 0.15, 0.85, 1.0)
        elif poly_edges & missing_edge_set:
            rgba = (0.10, 0.85, 0.95, 1.0)
        elif m == 3:
            rgba = (0.90, 0.78, 0.20, 1.0)
        else:
            rgba = (0.18, 0.72, 0.30, 1.0)
        for li in range(poly.loop_start, poly.loop_start + poly.loop_total):
            colors[li] = rgba
    attr.data.foreach_set("color", colors.ravel())

    # Also build a wireframe-cage overlay object showing true polygon (quad/tri/ngon) edges.
    wire_obj = obj.copy()
    wire_obj.data = obj.data.copy()
    wire_obj.name = f"_topo_wire_{name}"
    sc.collection.objects.link(wire_obj)
    wire_me = wire_obj.data
    while wire_me.color_attributes:
        wire_me.color_attributes.remove(wire_me.color_attributes[0])
    w_attr = wire_me.color_attributes.new("_topo_heat", "BYTE_COLOR", "CORNER")
    wire_me.color_attributes.active_color = w_attr
    if len(wire_me.loops):
        dark = np.tile(np.array([0.05, 0.06, 0.08, 1.0], dtype=np.float32), (len(wire_me.loops), 1))
        w_attr.data.foreach_set("color", dark.ravel())

    # Isolate target objects during render.
    hidden = []
    for o in sc.objects:
        if o.type in ("MESH", "CURVE", "FONT") and o not in (obj, cp, wire_obj) and not o.hide_render:
            o.hide_render = True
            hidden.append(o)

    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    lo = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
    hi = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
    center = (lo + hi) / 2.0
    ex = hi - lo
    radius = max(ex.length * 0.5, 0.1)

    wf_mod = wire_obj.modifiers.new("_topo_wf", "WIREFRAME")
    wf_mod.thickness = max(1e-4, radius * 0.0045)
    wf_mod.offset = 0.001
    wf_mod.use_replace = True
    wf_mod.use_boundary = True
    wf_mod.use_even_offset = True

    cam_data = bpy.data.cameras.new(f"_topo_cam_{name}")
    cam = bpy.data.objects.new(f"_topo_cam_{name}", cam_data)
    sc.collection.objects.link(cam)
    prev_cam = sc.camera
    sc.camera = cam
    cam.data.lens = 50.0
    view_dir = Vector((1.15, -1.25, 0.85)).normalized()
    dist = radius * 2.9
    cam.location = center + view_dir * dist
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.clip_start = max(0.001, dist * 0.02)
    cam.data.clip_end = dist * 10.0 + 50.0

    prev_engine = sc.render.engine
    prev_rx, prev_ry = sc.render.resolution_x, sc.render.resolution_y
    prev_vt = sc.view_settings.view_transform
    prev_look = sc.view_settings.look
    prev_exp = sc.view_settings.exposure
    prev_trans = sc.render.film_transparent
    prev_obj_color = tuple(obj.color)

    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.resolution_x = int(res)
    sc.render.resolution_y = int(res)
    sc.render.film_transparent = False
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.view_settings.exposure = 0.0
    if sc.world and sc.world.use_nodes:
        bg = sc.world.node_tree.nodes.get("Background")
        if bg:
            bg.inputs[0].default_value = (0.14, 0.15, 0.17, 1.0)
    elif sc.world:
        sc.world.color = (0.14, 0.15, 0.17)

    sh = sc.display.shading
    paths = {}

    # 1. Wireframe-over-clay & 2. Clean shaded on original `obj`
    cp.hide_render = True
    obj.hide_render = False
    obj.color = (0.72, 0.74, 0.78, 1.0)
    wire_obj.color = (0.04, 0.05, 0.08, 1.0)
    sh.light = "STUDIO"
    sh.color_type = "OBJECT"
    sh.show_cavity = True
    sh.cavity_type = "BOTH"
    sh.show_object_outline = True

    wire_obj.hide_render = False
    paths["wireframe"] = os.path.join(out_dir, f"{name}_wireframe.png")
    sc.render.filepath = paths["wireframe"]
    bpy.ops.render.render(write_still=True)

    wire_obj.hide_render = True
    paths["shaded"] = os.path.join(out_dir, f"{name}_shaded.png")
    sc.render.filepath = paths["shaded"]
    bpy.ops.render.render(write_still=True)

    # 3. Color-coded topology heatmap on `cp` + dark wireframe overlay
    obj_was_hidden = obj.hide_render
    obj.hide_render = True
    cp.hide_render = False
    wire_obj.hide_render = False
    sh.light = "FLAT"
    sh.color_type = "VERTEX"
    sh.show_cavity = False
    paths["heatmap"] = os.path.join(out_dir, f"{name}_heatmap.png")
    sc.render.filepath = paths["heatmap"]
    bpy.ops.render.render(write_still=True)

    # Restore state & cleanup
    obj.color = prev_obj_color
    obj.hide_render = obj_was_hidden
    for o in hidden:
        o.hide_render = False
    sc.camera = prev_cam
    sc.render.engine = prev_engine
    sc.render.resolution_x, sc.render.resolution_y = prev_rx, prev_ry
    sc.view_settings.view_transform = prev_vt
    sc.view_settings.look = prev_look
    sc.view_settings.exposure = prev_exp
    sc.render.film_transparent = prev_trans
    sh.color_type = "SINGLE"

    bpy.data.objects.remove(cp, do_unlink=True)
    bpy.data.meshes.remove(me)
    bpy.data.objects.remove(wire_obj, do_unlink=True)
    bpy.data.meshes.remove(wire_me)
    bpy.data.objects.remove(cam, do_unlink=True)
    bpy.data.cameras.remove(cam_data)
    return paths
