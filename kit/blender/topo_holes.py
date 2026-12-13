"""topo_holes.py — Planar-region-with-holes detector & concentric quad-support-loop generator.

Eliminates chord slivers and rim star poles on flat hard-surface plates with cutouts
(e.g. PCBs with circular mounting holes, machined brackets with bolt patterns/slots,
screw heads with recessed '+' slots):

  1. Detects coplanar face clusters that contain internal cutout/hole loops.
  2. Computes a safely clamped 1-ring concentric quad support loop around each hole
     so every hole-rim vertex achieves clean valence-4 topology (zero rim star poles).
  3. Optionally wraps high-segment circular holes in a safe local axis-aligned collar
     so tiny hole chords transition cleanly without long needle triangles.
  4. Bridges each hole collar to the outer perimeter or neighboring holes via
     orthogonal axis-aligned (U/V) quad bridge cuts (planar half-edge decomposition),
     then quadrangulates remaining planar regions with zero n-gons while preserving
     UV coordinates and material indices.

Pure-numpy geometric core (`detect_planar_holes`, `compute_safe_ring_offset`,
`build_planar_hole_topology_2d`) is importable without Blender for fast unit tests;
`retopo_planar_holes(obj, ...)` executes the full Blender `bmesh` pipeline.
"""

from __future__ import annotations

import math
import os
import sys
from collections import deque

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import topo_audit  # noqa: E402
import unit_scale as unit_scale_mod  # noqa: E402

# ---------------------------------------------------------------------------
# Pure-numpy 2D geometry helpers
# ---------------------------------------------------------------------------


def _signed_area_2d(pts: np.ndarray) -> float:
    """Signed area of a 2D polygon (>0 CCW, <0 CW)."""
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    if len(p) < 3:
        return 0.0
    nxt = np.roll(p, -1, axis=0)
    return 0.5 * float(np.sum(p[:, 0] * nxt[:, 1] - nxt[:, 0] * p[:, 1]))


def _point_to_segment_dist_sq(px: np.ndarray, py: np.ndarray, ax: float, ay: float, bx: float, by: float) -> np.ndarray:
    """Squared Euclidean distance from array of points (px, py) to segment (a, b)."""
    abx = bx - ax
    aby = by - ay
    denom = abx * abx + aby * aby
    if denom <= 1e-24:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = np.clip(((px - ax) * abx + (py - ay) * aby) / denom, 0.0, 1.0)
    dx = px - (ax + t * abx)
    dy = py - (ay + t * aby)
    return dx * dx + dy * dy


def _min_dist_poly_to_poly(pts_a: np.ndarray, poly_b: np.ndarray) -> float:
    """Minimum Euclidean distance from vertices of `pts_a` to segments of closed `poly_b`."""
    a = np.asarray(pts_a, dtype=np.float64).reshape(-1, 2)
    b = np.asarray(poly_b, dtype=np.float64).reshape(-1, 2)
    if not len(a) or len(b) < 2:
        return float("inf")
    px, py = a[:, 0], a[:, 1]
    best = float("inf")
    nb = len(b)
    for i in range(nb):
        j = (i + 1) % nb
        d2 = _point_to_segment_dist_sq(px, py, float(b[i, 0]), float(b[i, 1]), float(b[j, 0]), float(b[j, 1]))
        m = float(d2.min())
        if m < best:
            best = m
    return math.sqrt(max(best, 0.0))


def _point_in_polygon_2d(pt: np.ndarray, poly: np.ndarray) -> bool:
    """Ray-casting point-in-polygon test in 2D."""
    x, y = float(pt[0]), float(pt[1])
    p = np.asarray(poly, dtype=np.float64).reshape(-1, 2)
    n = len(p)
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = float(p[i, 0]), float(p[i, 1])
        xj, yj = float(p[j, 0]), float(p[j, 1])
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-30) + xi):
            inside = not inside
        j = i
    return inside


def _orient2d(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))


def _segments_intersect_proper(a1: np.ndarray, a2: np.ndarray, b1: np.ndarray, b2: np.ndarray, eps: float = 1e-10) -> bool:
    """True if closed segments (a1, a2) and (b1, b2) intersect (excluding tiny endpoint touches)."""
    # Bounding box reject
    if (
        max(a1[0], a2[0]) < min(b1[0], b2[0]) - eps
        or max(b1[0], b2[0]) < min(a1[0], a2[0]) - eps
        or max(a1[1], a2[1]) < min(b1[1], b2[1]) - eps
        or max(b1[1], b2[1]) < min(a1[1], a2[1]) - eps
    ):
        return False
    o1 = _orient2d(a1, a2, b1)
    o2 = _orient2d(a1, a2, b2)
    o3 = _orient2d(b1, b2, a1)
    o4 = _orient2d(b1, b2, a2)
    if (o1 * o2 < -eps * eps) and (o3 * o4 < -eps * eps):
        return True
    # Collinear overlap check
    if abs(o1) <= eps and abs(o2) <= eps:
        t0, t1 = sorted([a1[0], a2[0]])
        s0, s1 = sorted([b1[0], b2[0]])
        u0, u1 = sorted([a1[1], a2[1]])
        v0, v1 = sorted([b1[1], b2[1]])
        if min(t1, s1) - max(t0, s0) > eps or min(u1, v1) - max(u0, v0) > eps:
            return True
    return False


def _polygon_self_intersects(poly: np.ndarray) -> bool:
    """True if any two non-adjacent edges of closed 2D polygon intersect."""
    p = np.asarray(poly, dtype=np.float64).reshape(-1, 2)
    n = len(p)
    if n < 4:
        return False
    for i in range(n):
        a1, a2 = p[i], p[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            b1, b2 = p[j], p[(j + 1) % n]
            if _segments_intersect_proper(a1, a2, b1, b2):
                return True
    return False


def _polygons_intersect_edges(poly_a: np.ndarray, poly_b: np.ndarray) -> bool:
    """True if any edge of `poly_a` intersects any edge of `poly_b`."""
    a = np.asarray(poly_a, dtype=np.float64).reshape(-1, 2)
    b = np.asarray(poly_b, dtype=np.float64).reshape(-1, 2)
    na, nb = len(a), len(b)
    for i in range(na):
        a1, a2 = a[i], a[(i + 1) % na]
        for j in range(nb):
            b1, b2 = b[j], b[(j + 1) % nb]
            if _segments_intersect_proper(a1, a2, b1, b2):
                return True
    return False


def _is_polygon_convex_cw(poly: np.ndarray, tol: float = 1e-7) -> bool:
    """True if a CW-oriented 2D polygon is convex (every turn <= tol)."""
    p = np.asarray(poly, dtype=np.float64).reshape(-1, 2)
    n = len(p)
    if n < 3:
        return False
    for i in range(n):
        a = p[(i - 1) % n]
        b = p[i]
        c = p[(i + 1) % n]
        if _orient2d(a, b, c) > tol:
            return False
    return True


def _dominant_plane_frame(verts_3d: np.ndarray, face_indices: list[int], polys: list[tuple[int, ...]], outer_loop: list[int]):
    """Compute an orthonormal (origin, u_axis, v_axis, normal) frame aligned to the outer loop's dominant edges."""
    # Area-weighted normal
    n_sum = np.zeros(3, dtype=np.float64)
    for fi in face_indices:
        poly = polys[fi]
        if len(poly) < 3:
            continue
        p = verts_3d[np.asarray(poly, dtype=np.int64)]
        p0 = p[0]
        for k in range(1, len(p) - 1):
            n_sum += np.cross(p[k] - p0, p[k + 1] - p0)
    n_len = float(np.linalg.norm(n_sum))
    if n_len <= 1e-20:
        normal = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        normal = n_sum / n_len

    # Pick initial tangent basis perpendicular to normal
    ref = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    if abs(float(np.dot(normal, ref))) > 0.9:
        ref = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    e1 = np.cross(normal, ref)
    e1 /= max(float(np.linalg.norm(e1)), 1e-20)
    e2 = np.cross(normal, e1)
    e2 /= max(float(np.linalg.norm(e2)), 1e-20)

    outer_pts = verts_3d[np.asarray(outer_loop, dtype=np.int64)]
    origin = outer_pts.mean(axis=0)

    # Histogram outer-loop edge directions modulo 90 deg weighted by length -> align u_axis to straight borders!
    rel = outer_pts - origin
    uv = np.column_stack([rel @ e1, rel @ e2])
    edges = np.roll(uv, -1, axis=0) - uv
    lengths = np.linalg.norm(edges, axis=1)
    best_theta = 0.0
    if float(lengths.sum()) > 1e-12:
        angles = np.arctan2(edges[:, 1], edges[:, 0]) % (0.5 * math.pi)
        # Circular mean on 4*theta (modulo 90 deg)
        c4 = float(np.sum(lengths * np.cos(4.0 * angles)))
        s4 = float(np.sum(lengths * np.sin(4.0 * angles)))
        if math.hypot(c4, s4) > 1e-12:
            best_theta = 0.25 * (math.atan2(s4, c4) % (2.0 * math.pi))

    u_axis = math.cos(best_theta) * e1 + math.sin(best_theta) * e2
    u_axis /= max(float(np.linalg.norm(u_axis)), 1e-20)
    v_axis = np.cross(normal, u_axis)
    v_axis /= max(float(np.linalg.norm(v_axis)), 1e-20)

    # Canonicalize sign so top (+Z) and bottom (-Z) plates align identically in world space!
    # Ensure u_axis points predominantly along +X (or +Y if perpendicular to X).
    if abs(float(u_axis[0])) >= abs(float(u_axis[1])) and abs(float(u_axis[0])) >= abs(float(u_axis[2])):
        if u_axis[0] < 0.0:
            u_axis = -u_axis
            v_axis = np.cross(normal, u_axis)
    elif abs(float(u_axis[1])) >= abs(float(u_axis[2])):
        if u_axis[1] < 0.0:
            u_axis = -u_axis
            v_axis = np.cross(normal, u_axis)
    elif u_axis[2] < 0.0:
        u_axis = -u_axis
        v_axis = np.cross(normal, u_axis)

    return origin, u_axis, v_axis, normal


def _extract_oriented_loops(cluster_faces: list[int], polys: list[tuple[int, ...]]) -> list[list[int]]:
    """Extract directed closed boundary loops of a face cluster (preserving face winding)."""
    directed: dict[tuple[int, int], int] = {}
    for fi in cluster_faces:
        poly = polys[fi]
        m = len(poly)
        if m < 3:
            continue
        for k in range(m):
            a = int(poly[k])
            b = int(poly[(k + 1) % m])
            if a == b:
                continue
            directed[(a, b)] = directed.get((a, b), 0) + 1

    # Boundary half-edges have no matching reverse half-edge inside the cluster.
    adj: dict[int, list[int]] = {}
    boundary_edges: list[tuple[int, int]] = []
    for (a, b), cnt in directed.items():
        rev = directed.get((b, a), 0)
        if cnt > rev:
            for _ in range(cnt - rev):
                adj.setdefault(a, []).append(b)
                boundary_edges.append((a, b))

    used: set[tuple[int, int]] = set()
    loops: list[list[int]] = []
    for start_a, start_b in boundary_edges:
        if (start_a, start_b) in used:
            continue
        loop = [start_a]
        cur_a, cur_b = start_a, start_b
        guard = 0
        max_steps = len(boundary_edges) + 4
        while guard < max_steps:
            guard += 1
            used.add((cur_a, cur_b))
            if cur_b == start_a:
                break
            loop.append(cur_b)
            nxts = [nb for nb in adj.get(cur_b, ()) if (cur_b, nb) not in used]
            if not nxts:
                loop = []
                break
            cur_a, cur_b = cur_b, nxts[0]
        if len(loop) >= 3 and cur_b == start_a:
            loops.append(loop)
    return loops


# ---------------------------------------------------------------------------
# Public API #1: detect_planar_holes (pure-numpy)
# ---------------------------------------------------------------------------


def detect_planar_holes(
    verts,
    polys,
    material_indices=None,
    flat_deg: float = 1.0,
    min_hole_verts: int = 3,
    min_cluster_faces: int = 2,
) -> list[dict]:
    """Detect coplanar face clusters that have one or more internal cutout/hole loops.

    Args:
        verts: (V, 3) float vertex positions.
        polys: Sequence of polygon vertex-index tuples.
        material_indices: Optional per-polygon material index sequence.
        flat_deg: Maximum normal angle (degrees) for coplanar face clustering.
        min_hole_verts: Minimum vertex count to recognize an internal hole loop.
        min_cluster_faces: Minimum face count in a coplanar cluster.

    Returns:
        List of dicts describing each planar region with holes:
        ``face_indices``, ``material_index``, ``normal``, ``origin``, ``u_axis``,
        ``v_axis``, ``outer_loop``, ``outer_loop_2d``, ``hole_loops``, ``hole_loops_2d``.
    """
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    poly_list = [tuple(int(i) for i in p) for p in polys]
    nf = len(poly_list)
    if not len(pts) or nf < min_cluster_faces:
        return []

    mats = [int(m) for m in material_indices] if material_indices is not None else [0] * nf
    normals = np.zeros((nf, 3), dtype=np.float64)
    valid = np.zeros(nf, dtype=bool)
    for fi, poly in enumerate(poly_list):
        if len(poly) < 3:
            continue
        n = topo_audit._poly_normal(pts, poly)
        if float(np.linalg.norm(n)) > 0.5:
            normals[fi] = n
            valid[fi] = True

    # Build edge -> incident faces adjacency
    edge_faces: dict[tuple[int, int], list[int]] = {}
    for fi, poly in enumerate(poly_list):
        if not valid[fi]:
            continue
        m = len(poly)
        for k in range(m):
            u, v = poly[k], poly[(k + 1) % m]
            ek = (u, v) if u <= v else (v, u)
            edge_faces.setdefault(ek, []).append(fi)

    face_adj: list[list[int]] = [[] for _ in range(nf)]
    for fids in edge_faces.values():
        if len(fids) == 2:
            a, b = fids[0], fids[1]
            if mats[a] == mats[b]:
                face_adj[a].append(b)
                face_adj[b].append(a)

    cos_flat = math.cos(math.radians(float(flat_deg)))
    visited = np.zeros(nf, dtype=bool)
    regions: list[dict] = []

    for seed in range(nf):
        if visited[seed] or not valid[seed]:
            continue
        n0 = normals[seed]
        mat0 = mats[seed]
        # Plane equation offset along n0 to prevent stepping across parallel offset planes
        p_seed = pts[poly_list[seed][0]]
        d0 = float(np.dot(p_seed, n0))

        q = deque([seed])
        visited[seed] = True
        cluster: list[int] = []
        while q:
            cur = q.popleft()
            cluster.append(cur)
            for nb in face_adj[cur]:
                if visited[nb] or not valid[nb] or mats[nb] != mat0:
                    continue
                if float(np.dot(normals[nb], n0)) >= cos_flat:
                    visited[nb] = True
                    q.append(nb)

        if len(cluster) < min_cluster_faces:
            continue

        loops = _extract_oriented_loops(cluster, poly_list)
        if len(loops) < 2:
            continue

        # Project loops to plane to separate outer CCW boundary from inner CW holes.
        # First use temporary frame to identify outer loop (largest positive signed area).
        tmp_origin, tmp_u, tmp_v, tmp_n = _dominant_plane_frame(pts, cluster, poly_list, loops[0])
        loop_areas = []
        for lp in loops:
            p2 = np.column_stack([(pts[lp] - tmp_origin) @ tmp_u, (pts[lp] - tmp_origin) @ tmp_v])
            loop_areas.append(_signed_area_2d(p2))

        outer_candidates = [i for i, a in enumerate(loop_areas) if a > 1e-12]
        hole_candidates = [i for i, a in enumerate(loop_areas) if a < -1e-12 and len(loops[i]) >= min_hole_verts]
        if len(outer_candidates) != 1 or not hole_candidates:
            continue

        outer_idx = outer_candidates[0]
        outer_loop = loops[outer_idx]
        hole_loops = [loops[i] for i in hole_candidates]

        # Recompute canonical plane frame aligned to the true outer loop's dominant edges.
        origin, u_axis, v_axis, normal = _dominant_plane_frame(pts, cluster, poly_list, outer_loop)
        outer_2d = np.column_stack([(pts[outer_loop] - origin) @ u_axis, (pts[outer_loop] - origin) @ v_axis])
        # Guarantee outer is CCW and holes are CW in the canonical frame
        if _signed_area_2d(outer_2d) < 0.0:
            v_axis = -v_axis
            normal = -normal
            outer_2d = np.column_stack([(pts[outer_loop] - origin) @ u_axis, (pts[outer_loop] - origin) @ v_axis])

        hole_2ds = []
        valid_holes = []
        for h_lp in hole_loops:
            h2 = np.column_stack([(pts[h_lp] - origin) @ u_axis, (pts[h_lp] - origin) @ v_axis])
            # Verify hole centroid/point lies inside outer polygon
            if _signed_area_2d(h2) < -1e-12:
                hole_2ds.append(h2)
                valid_holes.append(h_lp)
        if not valid_holes:
            continue

        # Sort holes deterministically by (v_center, u_center) so top/bottom faces match.
        order = sorted(
            range(len(valid_holes)),
            key=lambda i: (round(float(hole_2ds[i][:, 1].mean()), 6), round(float(hole_2ds[i][:, 0].mean()), 6)),
        )
        valid_holes = [valid_holes[i] for i in order]
        hole_2ds = [hole_2ds[i] for i in order]

        regions.append(
            {
                "face_indices": cluster,
                "material_index": int(mat0),
                "plane_d": d0,
                "normal": normal.tolist(),
                "origin": origin.tolist(),
                "u_axis": u_axis.tolist(),
                "v_axis": v_axis.tolist(),
                "outer_loop": outer_loop,
                "outer_loop_2d": outer_2d,
                "hole_loops": valid_holes,
                "hole_loops_2d": hole_2ds,
            }
        )

    return regions


# ---------------------------------------------------------------------------
# Public API #2: compute_safe_ring_offset (pure-numpy)
# ---------------------------------------------------------------------------


def _offset_cw_hole_outward(hole_2d: np.ndarray, width: float, miter_limit: float = 2.0) -> np.ndarray:
    """Offset a CW-oriented 2D hole loop outward (to the LEFT of each directed edge) by `width`."""
    p = np.asarray(hole_2d, dtype=np.float64).reshape(-1, 2)
    n = len(p)
    out = np.empty_like(p)
    # Directed edge i -> (i+1): for CW hole, left normal (-dy, dx) points OUTWARD into the planar face.
    edges = np.roll(p, -1, axis=0) - p
    lens = np.linalg.norm(edges, axis=1)
    normals = np.zeros_like(edges)
    ok = lens > 1e-15
    normals[ok, 0] = -edges[ok, 1] / lens[ok]
    normals[ok, 1] = edges[ok, 0] / lens[ok]

    for i in range(n):
        n_prev = normals[(i - 1) % n]
        n_next = normals[i]
        bis = n_prev + n_next
        bl = float(np.linalg.norm(bis))
        if bl <= 1e-12:
            # 180-degree hair-pin: fall back to n_next
            direction = n_next
            scale = 1.0
        else:
            direction = bis / bl
            denom = float(np.dot(direction, n_next))
            scale = min(float(miter_limit), 1.0 / max(denom, 1.0 / float(miter_limit)))
        out[i] = p[i] + direction * (float(width) * scale)
    return out


def _ring_valid(ring_2d: np.ndarray, outer_2d: np.ndarray, all_holes: list[np.ndarray], my_idx: int) -> bool:
    """Verify offset ring stays strictly inside outer boundary, outside other holes, and non-self-intersecting."""
    if _signed_area_2d(ring_2d) >= -1e-12:
        return False
    if _polygon_self_intersects(ring_2d):
        return False
    if _polygons_intersect_edges(ring_2d, outer_2d):
        return False
    for pt in ring_2d:
        if not _point_in_polygon_2d(pt, outer_2d):
            return False
    for j, other in enumerate(all_holes):
        if j == my_idx:
            continue
        if _polygons_intersect_edges(ring_2d, other):
            return False
        if _point_in_polygon_2d(ring_2d[0], other) or _point_in_polygon_2d(other[0], ring_2d):
            return False
    return True


def _classify_hole_shape(hole_2d: np.ndarray, outer_span: float) -> str:
    """Classify a CW 2D hole loop as 'circle', 'stadium', 'polygon_convex', or 'concave'."""
    p = np.asarray(hole_2d, dtype=np.float64).reshape(-1, 2)
    n = len(p)
    if n < 3:
        return "polygon_convex"
    convex = _is_polygon_convex_cw(p, tol=1e-5 * max(outer_span * outer_span, 1e-12))
    if not convex:
        return "concave"
    # PCA elongation along principal axes (rotation-invariant)
    rel = p - p.mean(axis=0)
    if n >= 4:
        _u, _s, vt = np.linalg.svd(rel, full_matrices=False)
        proj = rel @ vt.T
        ext = proj.max(axis=0) - proj.min(axis=0)
        e_min = max(float(min(ext[0], ext[1])), 1e-9)
        e_max = float(max(ext[0], ext[1]))
        elongation = e_max / e_min
    else:
        elongation = 1.0
    if n >= 8 and elongation > 1.35:
        return "stadium"
    if n >= 10:
        return "circle"
    return "polygon_convex"


def _build_safe_box_collar(
    ring_2d: np.ndarray,
    outer_2d: np.ndarray,
    other_loops: list[np.ndarray],
    pad: float,
    min_clearance: float = 0.0,
    min_outer_clearance: float | None = None,
) -> np.ndarray | None:
    """Try to build a 4-vert CW axis-aligned rectangular collar strictly enclosing `ring_2d`.

    Attempts uniform symmetric padding first; if tight against one edge or a rounded outer corner,
    independently relaxes only the constrained side(s) so unconstrained sides keep generous depth.
    """
    u0, v0 = float(ring_2d[:, 0].min()), float(ring_2d[:, 1].min())
    u1, v1 = float(ring_2d[:, 0].max()), float(ring_2d[:, 1].max())
    min_gap = max(0.0, float(min_clearance))
    min_out_gap = max(0.0, float(min_outer_clearance)) if min_outer_clearance is not None else min_gap * 0.4

    def _box_ok(bu0: float, bv0: float, bu1: float, bv1: float) -> np.ndarray | None:
        box = np.array(
            [
                [bu0, bv0],
                [bu0, bv1],
                [bu1, bv1],
                [bu1, bv0],
            ],
            dtype=np.float64,
        )
        if _polygons_intersect_edges(box, outer_2d):
            return None
        if not all(_point_in_polygon_2d(pt, outer_2d) for pt in box):
            return None
        if min_out_gap > 0.0 and _min_dist_poly_to_poly(box, outer_2d) < min_out_gap:
            return None
        for other in other_loops:
            if _polygons_intersect_edges(box, other):
                return None
            if _point_in_polygon_2d(other[0], box) or _point_in_polygon_2d(box[0], other):
                return None
            if min_gap > 0.0 and _min_dist_poly_to_poly(box, other) < min_gap:
                return None
        return box

    # 1. Try uniform symmetric padding first
    base_box = None
    base_scale = 0.0
    for scale in (1.0, 0.82, 0.66, 0.50, 0.36, 0.24):
        dp = float(pad) * scale
        if dp <= 1e-9:
            continue
        cand = _box_ok(u0 - dp, v0 - dp, u1 + dp, v1 + dp)
        if cand is not None:
            base_box = cand
            base_scale = scale
            break

    if base_box is None:
        return None
    if base_scale >= 0.99:
        return base_box

    # 2. Independently expand each of the 4 sides back toward full `pad` wherever space allows!
    bu0, bv0 = float(base_box[:, 0].min()), float(base_box[:, 1].min())
    bu1, bv1 = float(base_box[:, 0].max()), float(base_box[:, 1].max())
    for side_idx in range(4):
        for s_try in (1.0, 0.88, 0.76, 0.64):
            if s_try <= base_scale:
                break
            dp = float(pad) * s_try
            n0, n1, n2, n3 = bu0, bv0, bu1, bv1
            if side_idx == 0:
                n0 = min(bu0, u0 - dp)
            elif side_idx == 1:
                n1 = min(bv0, v0 - dp)
            elif side_idx == 2:
                n2 = max(bu1, u1 + dp)
            else:
                n3 = max(bv1, v1 + dp)
            cand = _box_ok(n0, n1, n2, n3)
            if cand is not None:
                bu0, bv0, bu1, bv1 = n0, n1, n2, n3
                base_box = cand
                break
    return base_box


def compute_safe_ring_offset(
    outer_loop_2d,
    hole_loops_2d,
    ring_width_ratio: float = 0.35,
    min_ring_width: float = 0.0,
    max_ring_width: float | None = None,
    use_square_collar: bool = True,
) -> list[dict]:
    """Compute non-overlapping concentric 1-ring support loop offsets for every hole in a planar region.

    Handles circular holes, elongated stadium/chamfered slots, non-convex L/'+' cutouts,
    and tightly spaced pin-header hole arrays without colliding rings or sliver collars.

    Args:
        outer_loop_2d: (K, 2) CCW outer boundary coordinates.
        hole_loops_2d: List of (N_i, 2) CW internal hole loop coordinates.
        ring_width_ratio: Target ring width as fraction of each hole's characteristic radius.
        min_ring_width: Optional minimum ring width floor (clamped down if geometry requires).
        max_ring_width: Optional maximum ring width ceiling.
        use_square_collar: Whether to also compute a safe 4-vert axis-aligned transition collar
            for high-segment convex holes (eliminates chord slivers across large plates).

    Returns:
        List of per-hole dicts with keys ``ring_width``, ``characteristic_radius``,
        ``ring_2d``, ``collar_2d``, ``clamped``, ``hole_shape``.
    """
    outer = np.asarray(outer_loop_2d, dtype=np.float64).reshape(-1, 2)
    holes = [np.asarray(h, dtype=np.float64).reshape(-1, 2) for h in hole_loops_2d]
    if not holes:
        return []

    outer_span = float(np.linalg.norm(outer.max(axis=0) - outer.min(axis=0)))
    results: list[dict] = []
    rings: list[np.ndarray] = []

    for idx, h in enumerate(holes):
        shape_kind = _classify_hole_shape(h, outer_span)
        area = abs(_signed_area_2d(h))
        ext = h.max(axis=0) - h.min(axis=0)
        r_eq = math.sqrt(area / math.pi) if area > 1e-18 else 0.5 * float(min(ext[0], ext[1]))
        r_char = min(r_eq, 0.5 * float(min(ext[0], ext[1]))) if min(ext[0], ext[1]) > 1e-12 else r_eq
        r_char = max(r_char, 1e-7)

        desired = r_char * float(ring_width_ratio)
        if min_ring_width > 0.0:
            desired = max(desired, float(min_ring_width))
        if max_ring_width is not None and max_ring_width > 0.0:
            desired = min(desired, float(max_ring_width))

        d_outer = _min_dist_poly_to_poly(h, outer)
        d_other = float("inf")
        for j, oh in enumerate(holes):
            if j != idx:
                d_other = min(d_other, _min_dist_poly_to_poly(h, oh))
        # Safety margin: 0.40 of distance to outer border, 0.35 of distance to neighbor holes
        # (since both neighbor holes expand outward, 2 * 0.35 = 0.70 < 1.0 leaves >= 30% gap).
        safe_max = min(0.40 * d_outer, 0.35 * d_other)
        clamped = desired > safe_max
        w = min(desired, safe_max)

        # Validate miter offset against self-intersection and containment; shrink if needed.
        ring = None
        w_try = max(w, 1e-9)
        for _ in range(16):
            cand = _offset_cw_hole_outward(h, w_try)
            if _ring_valid(cand, outer, holes, idx):
                # Also verify no overlap with already-placed rings
                overlap = False
                for prev in rings:
                    if _polygons_intersect_edges(cand, prev) or _point_in_polygon_2d(cand[0], prev) or _point_in_polygon_2d(prev[0], cand):
                        overlap = True
                        break
                if not overlap:
                    ring = cand
                    w = w_try
                    break
            clamped = True
            w_try *= 0.6
        if ring is None:
            # Ultra-tight fallback: tiny positive offset guaranteed inside
            w = max(min(d_outer, d_other) * 0.05, 1e-8)
            ring = _offset_cw_hole_outward(h, w)
            clamped = True

        rings.append(ring)
        results.append(
            {
                "ring_width": float(w),
                "characteristic_radius": float(r_char),
                "ring_2d": ring,
                "collar_2d": None,
                "clamped": bool(clamped),
                "hole_shape": shape_kind,
                "d_outer": float(d_outer),
                "d_other": float(d_other),
            }
        )

    # Optionally compute safe 4-vert axis-aligned transition collars for high-segment convex holes
    # whose chords are small compared to the outer plate span (e.g., 32-vert PCB mounting holes),
    # while skipping colliding collars in ultra-tight pin-header hole arrays.
    if use_square_collar and outer_span > 1e-9:
        collars: list[np.ndarray | None] = [None] * len(holes)
        # Process smaller holes first so corner mounting holes claim clean midline cells cleanly
        # alongside a larger stepped center boss.
        collar_order = sorted(range(len(holes)), key=lambda i: results[i]["characteristic_radius"])
        for idx in collar_order:
            res = results[idx]
            ring = res["ring_2d"]
            n_verts = len(ring)
            shape_kind = res["hole_shape"]
            if shape_kind != "circle":
                continue
            if n_verts < 10 or not _is_polygon_convex_cw(ring, tol=1e-5 * outer_span * outer_span):
                continue
            # Tight pin-header hole array guard: skip box collar only on dense multi-hole grids (>= 6 holes)
            # or nearly touching holes (< 1.15 * r_char). Multi-hole flanges with a center boss still get
            # clean midline-partitioned rectangular collars!
            if (len(holes) >= 6 and res["d_other"] < res["characteristic_radius"] * 3.5) or (
                res["d_other"] < res["characteristic_radius"] * 1.15
            ):
                continue
            seg_lens = np.linalg.norm(np.roll(ring, -1, axis=0) - ring, axis=1)
            mean_seg = float(seg_lens.mean()) if len(seg_lens) else outer_span
            if mean_seg >= outer_span / 16.0:
                continue
            others = [
                collars[j] if collars[j] is not None else rings[j]
                for j in range(len(holes))
                if j != idx
            ]
            d_outer_from_ring = max(0.0, res["d_outer"] - res["ring_width"])
            is_large_cad_hole = (res["characteristic_radius"] / max(outer_span, 1e-9)) >= 0.02
            if is_large_cad_hole:
                pad = max(res["ring_width"] * 2.4, res["characteristic_radius"] * 0.90, mean_seg * 3.0)
                if d_outer_from_ring > 1e-9:
                    pad = min(pad, max(d_outer_from_ring * 0.56, res["ring_width"] * 0.65))
            else:
                pad = max(res["ring_width"] * 3.0, res["characteristic_radius"] * 1.15, mean_seg * 3.5)
            if math.isfinite(res["d_other"]):
                inter_ring_gap = max(0.0, res["d_other"] - 2.0 * res["ring_width"])
                pad = min(pad, max(inter_ring_gap * 0.40, res["ring_width"] * 0.35))
            min_clear = min(max(res["ring_width"] * 0.30, mean_seg * 0.5), pad * 0.45)
            min_out_clear = max(min_clear * 0.5, d_outer_from_ring * 0.32) if is_large_cad_hole else None
            collar = _build_safe_box_collar(
                ring,
                outer,
                others,
                pad=pad,
                min_clearance=min_clear,
                min_outer_clearance=min_out_clear,
            )
            if collar is None and min_out_clear is not None and min_out_clear > min_clear * 0.5:
                collar = _build_safe_box_collar(
                    ring,
                    outer,
                    others,
                    pad=pad,
                    min_clearance=min_clear,
                    min_outer_clearance=min_clear * 0.4,
                )
            if collar is not None:
                collars[idx] = collar
                res["collar_2d"] = collar

        # Snap nearly-aligned collar box coordinates (e.g., holes in the same PCB row/column)
        # so orthogonal bridge cuts align cleanly without thin slivers.
        _align_nearby_collars(results, outer)

    return results


def _align_nearby_collars(results: list[dict], outer: np.ndarray) -> None:
    """Slightly snap axis-aligned collar bounds that are nearly collinear across sibling holes."""
    box_indices = [i for i, r in enumerate(results) if r["collar_2d"] is not None]
    if len(box_indices) < 2:
        return
    # Collect per-box (u0, u1, v0, v1) and snap values within 0.8 * ring_width if safe.
    tol = max(r["ring_width"] for r in results) * 0.85
    if tol <= 1e-12:
        return

    for axis in (0, 1):
        # Gather min and max edges along this axis
        vals = []
        for idx in box_indices:
            c = results[idx]["collar_2d"]
            vals.append((float(c[:, axis].min()), idx, "min"))
            vals.append((float(c[:, axis].max()), idx, "max"))
        vals.sort(key=lambda x: x[0])

        # Group clusters within tol
        groups: list[list[tuple[float, int, str]]] = []
        for item in vals:
            if not groups or abs(item[0] - groups[-1][0][0]) > tol:
                groups.append([item])
            else:
                groups[-1].append(item)

        for grp in groups:
            if len(grp) < 2:
                continue
            # Use the outermost value (min for "min", max for "max") so we only slightly expand, never clip ring_2d
            kinds = {g[2] for g in grp}
            if len(kinds) != 1:
                continue
            kind = next(iter(kinds))
            target = min(g[0] for g in grp) if kind == "min" else max(g[0] for g in grp)
            for _val, idx, _k in grp:
                old = results[idx]["collar_2d"]
                cand = old.copy()
                u0, u1 = float(cand[:, 0].min()), float(cand[:, 0].max())
                v0, v1 = float(cand[:, 1].min()), float(cand[:, 1].max())
                if axis == 0:
                    if kind == "min":
                        u0 = target
                    else:
                        u1 = target
                else:
                    if kind == "min":
                        v0 = target
                    else:
                        v1 = target
                cand = np.array(
                    [
                        [u0, v0],
                        [u0, v1],
                        [u1, v1],
                        [u1, v0],
                    ],
                    dtype=np.float64,
                )
                # Validate candidate box stays inside outer and disjoint from all other rings/collars
                if _polygons_intersect_edges(cand, outer):
                    continue
                if not all(_point_in_polygon_2d(pt, outer) for pt in cand):
                    continue
                ok = True
                for j, rj in enumerate(results):
                    if j == idx:
                        continue
                    other = rj["collar_2d"] if rj["collar_2d"] is not None else rj["ring_2d"]
                    if _polygons_intersect_edges(cand, other) or _point_in_polygon_2d(other[0], cand):
                        ok = False
                        break
                if ok:
                    results[idx]["collar_2d"] = cand


# ---------------------------------------------------------------------------
# Pure-numpy 2D Orthogonal Bridge + Planar Decomposition + Quad Fill
# ---------------------------------------------------------------------------


def _ray_segment_hit(
    origin: np.ndarray,
    direction: np.ndarray,
    seg_a: np.ndarray,
    seg_b: np.ndarray,
    eps: float = 1e-9,
) -> tuple[float, float] | None:
    """Intersect ray `origin + t * direction` (t > eps) with segment `seg_a + s * (seg_b - seg_a)` (s in [0, 1])."""
    dx, dy = float(direction[0]), float(direction[1])
    sx, sy = float(seg_b[0] - seg_a[0]), float(seg_b[1] - seg_a[1])
    denom = dx * sy - dy * sx
    if abs(denom) <= 1e-18:
        return None
    qpx = float(seg_a[0] - origin[0])
    qpy = float(seg_a[1] - origin[1])
    t = (qpx * sy - qpy * sx) / denom
    s = (qpx * dy - qpy * dx) / denom
    if t > eps and -1e-7 <= s <= 1.0 + 1e-7:
        return float(t), float(max(0.0, min(1.0, s)))
    return None


def _step_down_strip(
    inner_ids: list[int],
    outer_a: int,
    outer_b: int,
    verts_2d: list[np.ndarray],
) -> list[tuple[int, ...]]:
    """Connect an inner chain `inner_ids` (length >= 2) to a single outer edge `(outer_a, outer_b)` using
    clean 3-to-1 quad step-downs (zero slivers, quad-dominant, zero n-gons).

    Winding: walking `inner_ids` from start to end keeps the strip to the LEFT; `outer_a` pairs with
    `inner_ids[0]` and `outer_b` pairs with `inner_ids[-1]`.
    """
    faces: list[tuple[int, ...]] = []
    pa = verts_2d[outer_a]
    pb = verts_2d[outer_b]

    cur = list(inner_ids)
    # Iteratively reduce cur (m edges) toward 1 edge via clean 3-to-1 pure-quad reductions.
    # Each layer sits interpolated smoothly toward the outer edge (outer_a -> outer_b).
    layers_needed = 0
    tmp_m = len(cur) - 1
    while tmp_m > 2:
        tmp_m = math.ceil(tmp_m / 3.0)
        layers_needed += 1

    step_idx = 0
    while len(cur) - 1 > 1:
        m = len(cur) - 1
        step_idx += 1
        if m == 2:
            # 2 edges -> 1 edge: 1 clean quad + 1 local triangle (or diamond).
            # Place 1 midpoint on the diagonal to keep angles ~60-115 deg.
            # Actually: direct (cur[0], cur[1], outer_b, outer_a) would be concave? No:
            # split into 2 triangles (cur[0], cur[1], outer_a) and (cur[1], cur[2], outer_b) + (cur[1], outer_b, outer_a)
            # Wait: check (cur[0], cur[1], outer_a) — outer_a is aligned with cur[0], so
            # (cur[0], cur[1], cur[2], outer_b, outer_a) is a clean 5-gon -> 1 quad + 1 tri:
            p0, p1, p2 = verts_2d[cur[0]], verts_2d[cur[1]], verts_2d[cur[2]]
            q1 = np.array([p0, p1, pb, pa], dtype=np.float64)
            q2 = np.array([p1, p2, pb, pa], dtype=np.float64)
            if _quad_quality_2d(q1) >= _quad_quality_2d(q2) and _is_good_quad_2d(q1, 20.0, 160.0):
                faces.append((cur[0], cur[1], outer_b, outer_a))
                faces.append((cur[1], cur[2], outer_b))
            elif _is_good_quad_2d(q2, 20.0, 160.0):
                faces.append((cur[0], cur[1], outer_a))
                faces.append((cur[1], cur[2], outer_b, outer_a))
            else:
                faces.append((cur[0], cur[1], outer_a))
                faces.append((cur[1], cur[2], outer_b))
                faces.append((cur[1], outer_b, outer_a))
            return faces

        # m >= 3: partition m edges into groups of size 3 (with at most one 2 or 1 remainder)
        # and step down one radial ring toward (outer_a -> outer_b).
        t_layer = float(step_idx) / float(layers_needed + 1)
        next_chain = [outer_a] if (m <= 3) else None

        if m == 3:
            # Classic 3-to-1 pure-quad reduction: 4 pure quads, 0 triangles!
            # Inner verts: a0, a1, a2, a3; Outer verts: outer_a, outer_b
            a0, a1, a2, a3 = cur
            p_m1 = 0.55 * verts_2d[a1] + 0.45 * (0.68 * pa + 0.32 * pb)
            p_m2 = 0.55 * verts_2d[a2] + 0.45 * (0.32 * pa + 0.68 * pb)
            m1 = len(verts_2d)
            verts_2d.append(p_m1)
            m2 = len(verts_2d)
            verts_2d.append(p_m2)
            faces.append((a0, a1, m1, outer_a))
            faces.append((a1, a2, m2, m1))
            faces.append((a2, a3, outer_b, m2))
            faces.append((outer_a, m1, m2, outer_b))
            return faces

        # General m >= 4: partition into chunks of 3, 2, or 1 edges -> reduce to ceil(m/3) edges!
        chunks: list[int] = []
        rem = m
        while rem > 0:
            if rem == 4:
                chunks.extend([2, 2])
                rem = 0
            elif rem == 2:
                chunks.append(2)
                rem = 0
            elif rem == 1:
                chunks.append(1)
                rem = 0
            else:
                chunks.append(3)
                rem -= 3

        # Create outer vertices for this intermediate layer
        n_out_edges = len(chunks)
        out_ring: list[int] = []
        cum = 0
        for ci in range(n_out_edges + 1):
            frac = float(cum) / float(m)
            # Blend between cur[cum] and target point on (pa -> pb)
            p_target = (1.0 - frac) * pa + frac * pb
            p_new = (1.0 - t_layer) * verts_2d[cur[cum]] + t_layer * p_target
            vid = len(verts_2d)
            verts_2d.append(p_new)
            out_ring.append(vid)
            if ci < n_out_edges:
                cum += chunks[ci]

        # Connect cur[0] -> out_ring[0] -> ... -> out_ring[-1] <- cur[-1]
        # Wait: outer endpoints outer_a and outer_b must connect to cur[0] and cur[-1] cleanly at the corners!
        # Instead of creating new corner verts at ci=0 and ci=n_out_edges, reuse the interpolated verts and let
        # the next layer connect to outer_a/outer_b — NO! The side ends MUST terminate at outer_a and outer_b!
        # Wait: if we step radially from cur[0] -> out_ring[0] -> ... -> outer_a, then side q and side q+1
        # would leave a gap at the corner unless they share out_ring[0] along the corner ray (ring_corner -> box_corner)!
        # THEREFORE: place out_ring[0] strictly on segment (cur[0] -> outer_a) and out_ring[-1] on (cur[-1] -> outer_b)!
        verts_2d[out_ring[0]] = (1.0 - t_layer) * verts_2d[cur[0]] + t_layer * pa
        verts_2d[out_ring[-1]] = (1.0 - t_layer) * verts_2d[cur[-1]] + t_layer * pb

        pos = 0
        for ci, ch in enumerate(chunks):
            oa = out_ring[ci]
            ob = out_ring[ci + 1]
            if ch == 1:
                faces.append((cur[pos], cur[pos + 1], ob, oa))
            elif ch == 2:
                a0, a1, a2 = cur[pos], cur[pos + 1], cur[pos + 2]
                faces.append((a0, a1, ob, oa))
                faces.append((a1, a2, ob))
            else:
                a0, a1, a2, a3 = cur[pos], cur[pos + 1], cur[pos + 2], cur[pos + 3]
                poa, pob = verts_2d[oa], verts_2d[ob]
                p_m1 = 0.55 * verts_2d[a1] + 0.45 * (0.68 * poa + 0.32 * pob)
                p_m2 = 0.55 * verts_2d[a2] + 0.45 * (0.32 * poa + 0.68 * pob)
                m1 = len(verts_2d)
                verts_2d.append(p_m1)
                m2 = len(verts_2d)
                verts_2d.append(p_m2)
                faces.append((a0, a1, m1, oa))
                faces.append((a1, a2, m2, m1))
                faces.append((a2, a3, ob, m2))
                faces.append((oa, m1, m2, ob))
            pos += ch

        cur = out_ring

    if len(cur) == 2:
        faces.append((cur[0], cur[1], outer_b, outer_a))
    return faces


def _partition_stepdown_chunks(m: int) -> list[int]:
    """Symmetric chunk partitioning for m-edge -> outer-edge quad step-down.

    Places any remainder (1 or 2) in the CENTER of the side arc instead of the corner
    so corner rays stay clean valence 4-5 and 0 unnecessary triangles are emitted.
    """
    if m <= 3:
        return [m]
    if m == 4:
        return [1, 2, 1]
    if m == 5:
        return [1, 3, 1]
    if m == 6:
        return [3, 3]
    if m == 7:
        return [3, 1, 3]
    if m == 8:
        return [1, 3, 3, 1]
    n3 = m // 3
    rem = m % 3
    if rem == 0:
        return [3] * n3
    left = n3 // 2
    right = n3 - left
    return [3] * left + [rem] + [3] * right


def _worst_quad_fan_min_angle(p0: np.ndarray, p1: np.ndarray, p2: np.ndarray, p3: np.ndarray) -> float:
    """Minimum interior angle across the two fan triangles (p0,p1,p2) and (p0,p2,p3) of a CCW quad."""
    if _orient2d(p0, p1, p2) <= 1e-14 or _orient2d(p0, p2, p3) <= 1e-14:
        return -1.0
    if _orient2d(p1, p2, p3) <= 1e-14 or _orient2d(p2, p3, p0) <= 1e-14:
        return -1.0
    return min(_tri_min_angle(p0, p1, p2), _tri_min_angle(p0, p2, p3))


def _emit_3to1_quads(
    a0: int,
    a1: int,
    a2: int,
    a3: int,
    oa: int,
    ob: int,
    verts_2d: list[np.ndarray],
) -> list[tuple[int, int, int, int]]:
    """Emit a sliver-free 3-to-1 pure-quad reduction optimizing inner midpoint placement for max min-angle."""
    pa0, pa1, pa2, pa3 = verts_2d[a0], verts_2d[a1], verts_2d[a2], verts_2d[a3]
    poa, pob = verts_2d[oa], verts_2d[ob]

    best_score = -1.0
    best_m1 = None
    best_m2 = None
    for w_rad in (0.35, 0.45, 0.55, 0.65, 0.72, 0.78):
        for w_lat in (0.68, 0.64, 0.72, 0.60):
            pm1 = w_rad * pa1 + (1.0 - w_rad) * (w_lat * poa + (1.0 - w_lat) * pob)
            pm2 = w_rad * pa2 + (1.0 - w_rad) * ((1.0 - w_lat) * poa + w_lat * pob)
            s = min(
                _worst_quad_fan_min_angle(pa0, pa1, pm1, poa),
                _worst_quad_fan_min_angle(pa1, pa2, pm2, pm1),
                _worst_quad_fan_min_angle(pa2, pa3, pob, pm2),
                _worst_quad_fan_min_angle(poa, pm1, pm2, pob),
            )
            if s > best_score:
                best_score = s
                best_m1 = pm1
                best_m2 = pm2

    if best_m1 is None or best_m2 is None:
        best_m1 = 0.50 * pa1 + 0.50 * (0.68 * poa + 0.32 * pob)
        best_m2 = 0.50 * pa2 + 0.50 * (0.32 * poa + 0.68 * pob)

    m1 = len(verts_2d)
    verts_2d.append(best_m1)
    m2 = len(verts_2d)
    verts_2d.append(best_m2)
    return [
        (a0, a1, m1, oa),
        (a1, a2, m2, m1),
        (a2, a3, ob, m2),
        (oa, m1, m2, ob),
    ]


def _emit_2to1_faces(
    a0: int,
    a1: int,
    a2: int,
    oa: int,
    ob: int,
    verts_2d: list[np.ndarray],
) -> list[tuple[int, ...]]:
    """Emit a clean 2-to-1 quad+tri transition picking the highest minimum-angle split (zero slivers)."""
    pa0, pa1, pa2 = verts_2d[a0], verts_2d[a1], verts_2d[a2]
    poa, pob = verts_2d[oa], verts_2d[ob]
    # Option A: quad (a0, a1, ob, oa) + tri (a1, a2, ob)
    s_a = min(_worst_quad_fan_min_angle(pa0, pa1, pob, poa), _tri_min_angle(pa1, pa2, pob))
    # Option B: tri (a0, a1, oa) + quad (a1, a2, ob, oa)
    s_b = min(_tri_min_angle(pa0, pa1, poa), _worst_quad_fan_min_angle(pa1, pa2, pob, poa))
    # Option C (fallback if curved inner arc makes both quads obtuse/sliver): symmetric 3-tri fan
    s_c = min(_tri_min_angle(pa0, pa1, poa), _tri_min_angle(pa1, pa2, pob), _tri_min_angle(pa1, pob, poa))
    best_q = max(s_a, s_b)
    if best_q >= math.radians(9.0) or best_q >= s_c:
        if s_a >= s_b:
            return [(a0, a1, ob, oa), (a1, a2, ob)]
        return [(a0, a1, oa), (a1, a2, ob, oa)]
    return [(a0, a1, oa), (a1, a2, ob), (a1, ob, oa)]


def _build_collar_band_faces(
    ring_ids: list[int],
    ring_2d: np.ndarray,
    collar_ids: list[int],
    collar_2d: np.ndarray,
    verts_2d: list[np.ndarray],
) -> tuple[list[tuple[int, ...]], list[int], list[int]]:
    """Fill the clean local annular band between CW circular/stadium `ring_2d` and CW 4-vert box `collar_2d`.

    v2 Proportioned Squircle-to-Box Collar (100% watertight, 0 T-junctions, 0 slivers):
      - Allocates geometric-progression radial depth so inner narrow-chord chunks take ~26% of the
        collar pad and the final full-width 3->1 quad reduction gets ~74% of the collar pad,
        keeping EVERY fan-triangle angle > 10 deg (zero slivers!).
      - Terminates cleanly on the 4-vert axis-aligned box perimeter (1 edge per side -> 0 T-junctions,
        pure 90-deg exterior PCB rectangles!).
    """
    n = len(ring_ids)
    center = 0.5 * (ring_2d.min(axis=0) + ring_2d.max(axis=0))
    half_ext = np.maximum(0.5 * (ring_2d.max(axis=0) - ring_2d.min(axis=0)), 1e-9)
    diag_dirs = [
        np.array([-1.0, -1.0]) / math.sqrt(2.0),  # BL -> collar[0]
        np.array([-1.0, 1.0]) / math.sqrt(2.0),   # TL -> collar[1]
        np.array([1.0, 1.0]) / math.sqrt(2.0),    # TR -> collar[2]
        np.array([1.0, -1.0]) / math.sqrt(2.0),   # BR -> collar[3]
    ]
    rel = (ring_2d - center) / half_ext[None, :]
    norms = np.maximum(np.linalg.norm(rel, axis=1, keepdims=True), 1e-15)
    u_rel = rel / norms
    corner_ring_idx = [int(np.argmax(u_rel @ d)) for d in diag_dirs]
    if len(set(corner_ring_idx)) < 4:
        step = max(1, n // 4)
        corner_ring_idx = [0, step % n, (2 * step) % n, (3 * step) % n]

    arcs: list[list[int]] = []
    for side in range(4):
        i0 = corner_ring_idx[side]
        i1 = corner_ring_idx[(side + 1) % 4]
        arc = [ring_ids[i0]]
        cur = i0
        guard = 0
        while cur != i1 and guard <= n:
            cur = (cur + 1) % n
            arc.append(ring_ids[cur])
            guard += 1
        arcs.append(arc)

    # Measure radial collar depth vs box side length:
    # When the collar pad is shallow relative to side length (typical on CAD multi-hole flanges & bosses),
    # 3->1 step-downs inside the collar band create shallow grazing trapezoids & step-down fan hubs.
    # Instead, emit a direct 1-to-1 subdivided rectangular collar (100% valence-4 pure quads, 0 slivers,
    # 0 radial fan hubs, half the triangle count!) so the exterior decomposes into a clean orthogonal grid.
    side_lens = [float(np.linalg.norm(collar_2d[(s + 1) % 4] - collar_2d[s])) for s in range(4)]
    min_side = min(side_lens) if side_lens else 1.0
    box_u0, box_u1 = float(collar_2d[:, 0].min()), float(collar_2d[:, 0].max())
    box_v0, box_v1 = float(collar_2d[:, 1].min()), float(collar_2d[:, 1].max())
    ring_u0, ring_u1 = float(ring_2d[:, 0].min()), float(ring_2d[:, 0].max())
    ring_v0, ring_v1 = float(ring_2d[:, 1].min()), float(ring_2d[:, 1].max())
    min_pad = min(ring_u0 - box_u0, box_u1 - ring_u1, ring_v0 - box_v0, box_v1 - ring_v1)

    if (
        min_side > 1e-9
        and (min_pad / min_side) < 0.34
        and all(2 <= len(a) <= 8 for a in arcs)
    ):
        faces_direct: list[tuple[int, ...]] = []
        outer_loop_vids: list[int] = []
        corner_positions: list[int] = []
        for s in range(4):
            arc = arcs[s]
            m = len(arc) - 1
            ca = collar_ids[s]
            cb = collar_ids[(s + 1) % 4]
            pa = collar_2d[s]
            pb = collar_2d[(s + 1) % 4]
            corner_positions.append(len(outer_loop_vids))
            side_chain = [ca]
            outer_loop_vids.append(ca)
            # Uniform spacing along the box side guarantees facing holes on the same row/column
            # share exact aligned bridge coordinates (0 near-duplicate hairline splits!).
            ts = [float(k) / float(m) for k in range(1, m)]
            for t_val in ts:
                vid = len(verts_2d)
                verts_2d.append((1.0 - t_val) * pa + t_val * pb)
                side_chain.append(vid)
                outer_loop_vids.append(vid)
            side_chain.append(cb)
            for k in range(m):
                faces_direct.append((arc[k], arc[k + 1], side_chain[k + 1], side_chain[k]))
        return faces_direct, outer_loop_vids, corner_positions

    # Number of intermediate squircle rings before final reduction to 1 edge on the 4-vert box:
    # Compute the maximum layers needed across ALL 4 sides (since e.g. m=9 needs 1 layer while m=8 needs 2!).
    n_inner_layers = 0
    for a in arcs:
        tmp = len(a) - 1
        cnt = 0
        while tmp > 3:
            tmp = len(_partition_stepdown_chunks(tmp))
            cnt += 1
        if cnt > n_inner_layers:
            n_inner_layers = cnt

    # Geometric progression radial weights: allocate healthy depth to inner narrow chunks AND outer 3->1!
    if n_inner_layers == 0:
        t_levels = [1.0]
    elif n_inner_layers == 1:
        t_levels = [0.24, 1.0]
    elif n_inner_layers == 2:
        t_levels = [0.18, 0.44, 1.0]
    else:
        raw_w = [2.0 ** li for li in range(n_inner_layers + 1)]
        tot_w = sum(raw_w)
        cum_w = 0.0
        t_levels = []
        for w in raw_w:
            cum_w += w
            t_levels.append(cum_w / tot_w)
        t_levels[-1] = 1.0

    # Shared diagonal corner rays: [ring_corner, ..., collar_corner]
    corner_rays: list[list[int]] = []
    for s in range(4):
        r_vid = ring_ids[corner_ring_idx[s]]
        c_vid = collar_ids[s]
        pr, pc = verts_2d[r_vid], verts_2d[c_vid]
        ray = [r_vid]
        for li in range(n_inner_layers):
            t = t_levels[li]
            vid = len(verts_2d)
            verts_2d.append((1.0 - t) * pr + t * pc)
            ray.append(vid)
        ray.append(c_vid)
        corner_rays.append(ray)

    faces: list[tuple[int, ...]] = []
    for s in range(4):
        cur = list(arcs[s])
        ray_a = corner_rays[s]
        ray_b = corner_rays[(s + 1) % 4]
        box_a = collar_2d[s]
        box_b = collar_2d[(s + 1) % 4]
        cur_fracs = [float(k) / max(float(len(cur) - 1), 1.0) for k in range(len(cur))]
        prev_t = 0.0

        for step_idx in range(n_inner_layers + 1):
            oa_end = ray_a[step_idx + 1]
            ob_end = ray_b[step_idx + 1]
            m = len(cur) - 1
            cur_t = t_levels[step_idx]
            is_final = step_idx == n_inner_layers

            if is_final:
                if m == 1:
                    faces.append((cur[0], cur[1], ob_end, oa_end))
                elif m == 2:
                    faces.extend(_emit_2to1_faces(cur[0], cur[1], cur[2], oa_end, ob_end, verts_2d))
                elif m == 3:
                    faces.extend(_emit_3to1_quads(cur[0], cur[1], cur[2], cur[3], oa_end, ob_end, verts_2d))
                else:
                    faces.extend(_step_down_strip(cur, oa_end, ob_end, verts_2d))
                break

            # Incremental radial blend from prev_t to cur_t toward box edge (smooth squircle!)
            alpha = (cur_t - prev_t) / max(1.0 - prev_t, 1e-9)
            prev_t = cur_t

            if m <= 3:
                next_chain = [oa_end]
                next_fracs = [0.0]
                for k in range(1, m):
                    frac = cur_fracs[k]
                    p_box = (1.0 - frac) * box_a + frac * box_b
                    p_new = (1.0 - alpha) * verts_2d[cur[k]] + alpha * p_box
                    vid = len(verts_2d)
                    verts_2d.append(p_new)
                    next_chain.append(vid)
                    next_fracs.append(frac)
                next_chain.append(ob_end)
                next_fracs.append(1.0)
                for k in range(m):
                    faces.append((cur[k], cur[k + 1], next_chain[k + 1], next_chain[k]))
                cur = next_chain
                cur_fracs = next_fracs
                continue

            chunks = _partition_stepdown_chunks(m)
            next_chain = [oa_end]
            next_fracs = [0.0]
            cum = 0
            # Side outward unit normal (CW box side box_a -> box_b has outward normal to the LEFT: (-dy, dx))
            s_vec = box_b - box_a
            s_len = max(float(np.linalg.norm(s_vec)), 1e-12)
            s_out = np.array([-s_vec[1] / s_len, s_vec[0] / s_len], dtype=np.float64)
            # Maximum outward projection of current inner chain along s_out
            cur_max_out = max(float(np.dot(verts_2d[v] - box_a, s_out)) for v in cur)
            # Ensure next_chain sits cleanly outside cur's maximum bulge (min radial clearance >= 0.22 * remaining depth)
            min_target_out = cur_max_out * (1.0 - max(alpha, 0.30))
            for ci in range(len(chunks) - 1):
                cum += chunks[ci]
                frac = cur_fracs[cum]
                p_box = (1.0 - frac) * box_a + frac * box_b
                p_new = (1.0 - alpha) * verts_2d[cur[cum]] + alpha * p_box
                # Push outward along s_out if lagging behind the curved arc bulge
                proj_out = float(np.dot(p_new - box_a, s_out))
                if proj_out < min_target_out:
                    p_new = p_new + s_out * (min_target_out - proj_out)
                vid = len(verts_2d)
                verts_2d.append(p_new)
                next_chain.append(vid)
                next_fracs.append(frac)
            next_chain.append(ob_end)
            next_fracs.append(1.0)

            pos = 0
            for ci, ch in enumerate(chunks):
                oa = next_chain[ci]
                ob = next_chain[ci + 1]
                if ch == 1:
                    faces.append((cur[pos], cur[pos + 1], ob, oa))
                elif ch == 2:
                    faces.extend(_emit_2to1_faces(cur[pos], cur[pos + 1], cur[pos + 2], oa, ob, verts_2d))
                else:
                    faces.extend(
                        _emit_3to1_quads(cur[pos], cur[pos + 1], cur[pos + 2], cur[pos + 3], oa, ob, verts_2d)
                    )
                pos += ch
            cur = next_chain
            cur_fracs = next_fracs

    return faces, list(collar_ids), [0, 1, 2, 3]


def _is_good_quad_2d(pts4: np.ndarray, min_angle_deg: float = 35.0, max_angle_deg: float = 145.0) -> bool:
    """True if 4 CCW 2D points form a strictly convex quad with healthy interior angles."""
    if _signed_area_2d(pts4) <= 1e-14:
        return False
    for k in range(4):
        a = pts4[(k - 1) % 4]
        b = pts4[k]
        c = pts4[(k + 1) % 4]
        if _orient2d(a, b, c) <= 1e-14:
            return False
        v1 = a - b
        v2 = c - b
        l1 = float(np.linalg.norm(v1))
        l2 = float(np.linalg.norm(v2))
        if l1 <= 1e-12 or l2 <= 1e-12:
            return False
        cos_a = max(-1.0, min(1.0, float(np.dot(v1, v2)) / (l1 * l2)))
        ang = math.degrees(math.acos(cos_a))
        if ang < min_angle_deg or ang > max_angle_deg:
            return False
    return True


def _quad_quality_2d(pts4: np.ndarray) -> float:
    """Score a convex 2D quad (higher is closer to 90-degree corners)."""
    score = 0.0
    for k in range(4):
        a = pts4[(k - 1) % 4]
        b = pts4[k]
        c = pts4[(k + 1) % 4]
        v1 = a - b
        v2 = c - b
        l1 = float(np.linalg.norm(v1))
        l2 = float(np.linalg.norm(v2))
        cos_a = abs(float(np.dot(v1, v2)) / max(l1 * l2, 1e-24))
        score += 1.0 - cos_a
    return score


def _merge_2d_tris_to_quads(tris: list[tuple[int, int, int]], pts_map: dict[int, np.ndarray]) -> list[tuple[int, ...]]:
    """Greedily pair adjacent CCW triangles along shared interior edges into clean convex quads."""
    if len(tris) < 2:
        return list(tris)
    # Build edge -> list of (tri_idx, opp_vert)
    edge_tris: dict[tuple[int, int], list[int]] = {}
    for ti, (a, b, c) in enumerate(tris):
        for u, v in ((a, b), (b, c), (c, a)):
            ek = (u, v) if u <= v else (v, u)
            edge_tris.setdefault(ek, []).append(ti)

    candidates: list[tuple[float, int, int, tuple[int, int, int, int]]] = []
    for ek, tids in edge_tris.items():
        if len(tids) != 2:
            continue
        t0, t1 = tids
        tr0, tr1 = tris[t0], tris[t1]
        # Find directed shared edge (u, v) in tr0 (so tr1 has (v, u))
        shared = None
        for k in range(3):
            u, v = tr0[k], tr0[(k + 1) % 3]
            if (u, v) == ek or (v, u) == ek:
                shared = (u, v, tr0[(k + 2) % 3])
                break
        if shared is None:
            continue
        u, v, w0 = shared
        w1 = next((x for x in tr1 if x != u and x != v), None)
        if w1 is None or w1 == w0:
            continue
        quad = (u, w1, v, w0)
        q_pts = np.array([pts_map[i] for i in quad], dtype=np.float64)
        if _signed_area_2d(q_pts) < 0.0:
            quad = (u, w0, v, w1)
            q_pts = np.array([pts_map[i] for i in quad], dtype=np.float64)
        if _is_good_quad_2d(q_pts, min_angle_deg=35.0, max_angle_deg=145.0):
            # Also guarantee that both fan-triangulated halves of the quad are non-sliver (min_angle >= 8.5 deg)
            # so relaxing beyond [50, 130] boosts quad_ratio without ever introducing a sliver quad!
            min_a = min(
                math.degrees(_tri_min_angle(q_pts[0], q_pts[1], q_pts[2])),
                math.degrees(_tri_min_angle(q_pts[0], q_pts[2], q_pts[3])),
            )
            if min_a >= 8.5:
                candidates.append((_quad_quality_2d(q_pts), t0, t1, quad))

    candidates.sort(key=lambda x: -x[0])
    used = [False] * len(tris)
    out: list[tuple[int, ...]] = []
    for _score, t0, t1, quad in candidates:
        if used[t0] or used[t1]:
            continue
        used[t0] = True
        used[t1] = True
        out.append(quad)
    for ti, tri in enumerate(tris):
        if not used[ti]:
            out.append(tri)
    return out


def _ear_clip_ccw(poly_ids: list[int], pts_map: dict[int, np.ndarray]) -> list[tuple[int, int, int]]:
    """Ear-clipping triangulation of a simple CCW 2D polygon + Lawson Delaunay angle flips."""
    ids = list(poly_ids)
    # Remove consecutive duplicates
    cleaned = []
    for vid in ids:
        if not cleaned or cleaned[-1] != vid:
            cleaned.append(vid)
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1]:
        cleaned.pop()
    if len(cleaned) < 3:
        return []
    if len(cleaned) == 3:
        return [(cleaned[0], cleaned[1], cleaned[2])]

    tris: list[tuple[int, int, int]] = []
    rem = list(cleaned)
    guard = 0
    max_iter = len(rem) * len(rem) + 16
    while len(rem) > 3 and guard < max_iter:
        guard += 1
        m = len(rem)
        best_ear = None
        best_min_ang = -1.0
        for i in range(m):
            ia = rem[(i - 1) % m]
            ib = rem[i]
            ic = rem[(i + 1) % m]
            pa, pb, pc = pts_map[ia], pts_map[ib], pts_map[ic]
            area2 = _orient2d(pa, pb, pc)
            if area2 <= 1e-14:
                continue
            # Check no other vertex inside triangle (pa, pb, pc)
            inside = False
            for j in range(m):
                vid = rem[j]
                if vid in (ia, ib, ic):
                    continue
                p = pts_map[vid]
                if _orient2d(pa, pb, p) >= -1e-12 and _orient2d(pb, pc, p) >= -1e-12 and _orient2d(pc, pa, p) >= -1e-12:
                    inside = True
                    break
            if inside:
                continue
            # Score by minimum interior angle so ear-clipping favors well-shaped triangles
            e0 = pb - pa
            e1 = pc - pb
            e2 = pa - pc
            l0, l1, l2 = float(np.linalg.norm(e0)), float(np.linalg.norm(e1)), float(np.linalg.norm(e2))
            if l0 <= 1e-15 or l1 <= 1e-15 or l2 <= 1e-15:
                min_ang = 0.0
            else:
                a0 = math.acos(max(-1.0, min(1.0, float(np.dot(e0, -e2)) / (l0 * l2))))
                a1 = math.acos(max(-1.0, min(1.0, float(np.dot(-e0, e1)) / (l0 * l1))))
                a2 = math.acos(max(-1.0, min(1.0, float(np.dot(-e1, e2)) / (l1 * l2))))
                min_ang = min(a0, a1, a2)
            if min_ang > best_min_ang:
                best_min_ang = min_ang
                best_ear = i
        if best_ear is None:
            # Degenerate collinear vertex: drop sharpest zero-area ear
            dropped = False
            for i in range(m):
                ia, ib, ic = rem[(i - 1) % m], rem[i], rem[(i + 1) % m]
                if abs(_orient2d(pts_map[ia], pts_map[ib], pts_map[ic])) <= 1e-11:
                    rem.pop(i)
                    dropped = True
                    break
            if not dropped:
                # Fan remaining as fallback
                for k in range(1, len(rem) - 1):
                    tris.append((rem[0], rem[k], rem[k + 1]))
                rem = []
                break
        else:
            ia = rem[(best_ear - 1) % m]
            ib = rem[best_ear]
            ic = rem[(best_ear + 1) % m]
            tris.append((ia, ib, ic))
            rem.pop(best_ear)
    if len(rem) == 3:
        tris.append((rem[0], rem[1], rem[2]))

    # Lawson angle-maximizing edge flips on interior edges
    if len(tris) >= 2:
        tris = _lawson_angle_flips(tris, pts_map)
    return tris


def _tri_min_angle(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    e0, e1, e2 = b - a, c - b, a - c
    l0, l1, l2 = float(np.linalg.norm(e0)), float(np.linalg.norm(e1)), float(np.linalg.norm(e2))
    if l0 <= 1e-15 or l1 <= 1e-15 or l2 <= 1e-15:
        return 0.0
    a0 = math.acos(max(-1.0, min(1.0, float(np.dot(e0, -e2)) / (l0 * l2))))
    a1 = math.acos(max(-1.0, min(1.0, float(np.dot(-e0, e1)) / (l0 * l1))))
    a2 = math.acos(max(-1.0, min(1.0, float(np.dot(-e1, e2)) / (l1 * l2))))
    return min(a0, a1, a2)


def _lawson_angle_flips(tris: list[tuple[int, int, int]], pts_map: dict[int, np.ndarray], max_passes: int = 8) -> list[tuple[int, int, int]]:
    """Flip shared interior diagonals whenever doing so strictly increases the minimum interior angle."""
    out = list(tris)
    for _ in range(max_passes):
        changed = False
        edge_map: dict[tuple[int, int], list[int]] = {}
        for ti, (a, b, c) in enumerate(out):
            for u, v in ((a, b), (b, c), (c, a)):
                ek = (u, v) if u <= v else (v, u)
                edge_map.setdefault(ek, []).append(ti)
        for ek, tids in list(edge_map.items()):
            if len(tids) != 2:
                continue
            t0, t1 = tids
            tr0, tr1 = out[t0], out[t1]
            # Find directed shared edge (u, v) in tr0
            found = None
            for k in range(3):
                u, v = tr0[k], tr0[(k + 1) % 3]
                if (u, v) == ek or (v, u) == ek:
                    found = (u, v, tr0[(k + 2) % 3])
                    break
            if found is None:
                continue
            u, v, w0 = found
            w1 = next((x for x in tr1 if x != u and x != v), None)
            if w1 is None or w1 == w0:
                continue
            # Check strict convexity of quad (u, w1, v, w0)
            pu, pv, pw0, pw1 = pts_map[u], pts_map[v], pts_map[w0], pts_map[w1]
            if _orient2d(pu, pw1, pv) <= 1e-13 or _orient2d(pv, pw0, pu) <= 1e-13:
                continue
            if _orient2d(pw1, pv, pw0) <= 1e-13 or _orient2d(pw0, pu, pw1) <= 1e-13:
                continue
            cur_min = min(_tri_min_angle(pu, pv, pw0), _tri_min_angle(pv, pu, pw1))
            new_min = min(_tri_min_angle(pu, pw1, pw0), _tri_min_angle(pw1, pv, pw0))
            if new_min > cur_min + 1e-4:
                out[t0] = (u, w1, w0)
                out[t1] = (w1, v, w0)
                changed = True
                break
        if not changed:
            break
    return out


def build_planar_hole_topology_2d(
    outer_loop_2d,
    hole_loops_2d,
    ring_width_ratio: float = 0.35,
    min_ring_width: float = 0.0,
    max_ring_width: float | None = None,
    use_square_collar: bool = True,
    u_sign: float = 1.0,
    v_sign: float = 1.0,
) -> dict:
    """Build complete 2D quad-dominant planar topology with concentric hole support loops and orthogonal bridge cuts.

    Vertex ID layout in returned `verts_2d`:
      - ``0 .. len(outer)-1``: original outer loop vertices (in order)
      - followed by each original hole loop's vertices (in order, recorded in ``hole_vid_ranges``)
      - followed by newly created vertices (outer edge split verts, support rings, collars, bridge intersections)

    Returns:
        Dict with keys ``verts_2d``, ``outer_splits``, ``ring_info``, ``ring_faces``,
        ``collar_faces``, ``region_faces``, ``all_faces``, ``bridge_count``.
    """
    outer = np.asarray(outer_loop_2d, dtype=np.float64).reshape(-1, 2)
    holes = [np.asarray(h, dtype=np.float64).reshape(-1, 2) for h in hole_loops_2d]
    outer_span = max(float(np.linalg.norm(outer.max(axis=0) - outer.min(axis=0))), 1e-9)
    snap_eps = outer_span * 1e-5

    ring_info = compute_safe_ring_offset(
        outer,
        holes,
        ring_width_ratio=ring_width_ratio,
        min_ring_width=min_ring_width,
        max_ring_width=max_ring_width,
        use_square_collar=use_square_collar,
    )

    verts_2d: list[np.ndarray] = [p.copy() for p in outer]
    outer_vids = list(range(len(outer)))

    hole_vids_list: list[list[int]] = []
    for h in holes:
        start = len(verts_2d)
        for p in h:
            verts_2d.append(p.copy())
        hole_vids_list.append(list(range(start, len(verts_2d))))

    # Create concentric 1-ring support loop vertices & pure quad rings
    ring_vids_list: list[list[int]] = []
    ring_faces: list[tuple[int, int, int, int]] = []
    collar_faces: list[tuple[int, ...]] = []
    active_inner_loops: list[list[int]] = []
    collar_corner_positions: list[list[int] | None] = []

    for idx, info in enumerate(ring_info):
        r2 = info["ring_2d"]
        h_vids = hole_vids_list[idx]
        start = len(verts_2d)
        for p in r2:
            verts_2d.append(p.copy())
        r_vids = list(range(start, len(verts_2d)))
        ring_vids_list.append(r_vids)

        # Winding: hole loop is CW -> outer face lies to the LEFT of (h[i] -> h[i+1]).
        # Quad (h[i], h[i+1], r[i+1], r[i]) is CCW!
        nh = len(h_vids)
        for k in range(nh):
            k1 = (k + 1) % nh
            ring_faces.append((h_vids[k], h_vids[k1], r_vids[k1], r_vids[k]))

        if info["collar_2d"] is not None:
            c2 = info["collar_2d"]
            c_start = len(verts_2d)
            for p in c2:
                verts_2d.append(p.copy())
            c_vids = list(range(c_start, len(verts_2d)))
            c_faces, outer_c_loop, c_corners = _build_collar_band_faces(r_vids, r2, c_vids, c2, verts_2d)
            collar_faces.extend(c_faces)
            active_inner_loops.append(outer_c_loop)
            collar_corner_positions.append(c_corners)
        else:
            active_inner_loops.append(r_vids)
            collar_corner_positions.append(None)

    # Fast path for single-hole concentric circular/annular faces (e.g. stepped cylindrical boss shoulder):
    # Bridges the concentric support ring directly to the outer loop with a clean monotonic angular quad
    # ring (0 slivers, 0 radial fan hubs, 0 ear-clipping!).
    if len(holes) == 1 and ring_info[0]["collar_2d"] is None and len(outer) >= 8 and len(holes[0]) >= 8:
        h_ctr = holes[0].mean(axis=0)
        if _point_in_polygon_2d(h_ctr, outer):
            o_rel = outer - h_ctr[None, :]
            r_o = np.linalg.norm(o_rel, axis=1)
            r_o_min = float(r_o.min()) if len(r_o) else 0.0
            r_o_max = float(r_o.max()) if len(r_o) else 0.0
            ang_o = np.arctan2(o_rel[:, 1], o_rel[:, 0])
            da_o = (np.diff(np.append(ang_o, ang_o[0])) + 2.0 * math.pi) % (2.0 * math.pi)
            if r_o_min > 1e-9 and (r_o_max / r_o_min) <= 1.35 and np.all(da_o > 1e-6) and np.all(da_o < math.pi):
                # Ring is CW -> reverse to CCW so both ring and outer run CCW around h_ctr
                r_vids_ccw = list(reversed(ring_vids_list[0]))
                r_pts_ccw = ring_info[0]["ring_2d"][::-1]
                r_rel = r_pts_ccw - h_ctr[None, :]
                ang_r = np.arctan2(r_rel[:, 1], r_rel[:, 0])
                # Align cyclic start of r_vids_ccw to outer[0]
                sh = int(np.argmin(np.abs(((ang_r - ang_o[0] + math.pi) % (2.0 * math.pi)) - math.pi)))
                r_vids_al = r_vids_ccw[sh:] + r_vids_ccw[:sh]
                ang_r_al = np.roll(ang_r, -sh)
                da_r = (np.diff(np.append(ang_r_al, ang_r_al[0])) + 2.0 * math.pi) % (2.0 * math.pi)
                a_in = np.concatenate([[0.0], np.cumsum(da_r)])
                a_out = np.concatenate([[0.0], np.cumsum(da_o)])
                a_in *= (2.0 * math.pi) / max(float(a_in[-1]), 1e-9)
                a_out *= (2.0 * math.pi) / max(float(a_out[-1]), 1e-9)

                ni, no_c = len(r_vids_al), len(outer_vids)
                INF = 1e18
                dp = np.full((ni + 1, no_c + 1), INF, dtype=np.float64)
                parent: dict[tuple[int, int], tuple[int, int, str]] = {}
                dp[0, 0] = 0.0
                for ii in range(ni + 1):
                    for jj in range(no_c + 1):
                        cur_c = dp[ii, jj]
                        if cur_c >= INF * 0.5:
                            continue
                        if ii < ni and jj < no_c:
                            ae = abs(float(a_in[ii + 1]) - float(a_out[jj + 1]))
                            cost = cur_c + ae * ae
                            if cost < dp[ii + 1, jj + 1]:
                                dp[ii + 1, jj + 1] = cost
                                parent[(ii + 1, jj + 1)] = (ii, jj, "Q")
                        if ii < ni and ni > no_c:
                            ae = abs(float(a_in[ii + 1]) - float(a_out[jj]))
                            cost = cur_c + 2.5 + ae * ae
                            if cost < dp[ii + 1, jj]:
                                dp[ii + 1, jj] = cost
                                parent[(ii + 1, jj)] = (ii, jj, "I")
                        if jj < no_c and no_c > ni:
                            ae = abs(float(a_in[ii]) - float(a_out[jj + 1]))
                            cost = cur_c + 2.5 + ae * ae
                            if cost < dp[ii, jj + 1]:
                                dp[ii, jj + 1] = cost
                                parent[(ii, jj + 1)] = (ii, jj, "O")

                steps = []
                ci, cj = ni, no_c
                while (ci, cj) != (0, 0) and (ci, cj) in parent:
                    pi, pj, kind = parent[(ci, cj)]
                    steps.append((pi, pj, ci, cj, kind))
                    ci, cj = pi, pj
                steps.reverse()

                annular_faces: list[tuple[int, ...]] = []
                for pi, pj, ci, cj, kind in steps:
                    vi0, vi1 = r_vids_al[pi % ni], r_vids_al[ci % ni]
                    vo0, vo1 = outer_vids[pj % no_c], outer_vids[cj % no_c]
                    if kind == "Q":
                        annular_faces.append((vi0, vo0, vo1, vi1))
                    elif kind == "O":
                        annular_faces.append((vi0, vo0, vo1))
                    else:
                        annular_faces.append((vi0, vo0, vi1))

                if annular_faces:
                    all_faces = list(ring_faces) + annular_faces
                    return {
                        "verts_2d": verts_2d,
                        "outer_splits": {},
                        "ring_info": ring_info,
                        "ring_faces": ring_faces,
                        "collar_faces": [],
                        "region_faces": annular_faces,
                        "all_faces": all_faces,
                        "bridge_count": len(steps),
                    }

    # ------------------------------------------------------------------
    # Orthogonal axis-aligned (±U, ±V) bridge cuts from every inner loop
    # ------------------------------------------------------------------
    # Collect all boundary segments: outer (CCW) + active inner loops (CW).
    # Each boundary segment stores: (a_vid, b_vid, kind, owner_idx, seg_idx)
    boundary_segs: list[tuple[int, int, str, int, int]] = []
    no = len(outer_vids)
    for k in range(no):
        boundary_segs.append((outer_vids[k], outer_vids[(k + 1) % no], "outer", -1, k))
    for h_idx, lp in enumerate(active_inner_loops):
        m = len(lp)
        for k in range(m):
            boundary_segs.append((lp[k], lp[(k + 1) % m], "inner", h_idx, k))

    # Choose orthogonal ray anchors on each active inner loop:
    # - For 8-vert box collars: the 4 corners (indices 0, 2, 4, 6) shoot ±U and ±V outward!
    #   (Shooting from the 4 corners decomposes a box-perforated rectangle into 100% pure rectangles!)
    # - For non-collar general loops (e.g., '+' cross, slot, small circle): shoot ±U, ±V from the
    #   4 extreme cardinal vertices (+U, -U, +V, -V) plus any reflex/corner vertices along ±U/±V.
    raw_bridges: list[tuple[np.ndarray, np.ndarray, int, tuple | None]] = []
    card_dirs = [
        np.array([-1.0, 0.0], dtype=np.float64),
        np.array([1.0, 0.0], dtype=np.float64),
        np.array([0.0, -1.0], dtype=np.float64),
        np.array([0.0, 1.0], dtype=np.float64),
    ]

    for h_idx, lp in enumerate(active_inner_loops):
        pts_lp = np.array([verts_2d[v] for v in lp], dtype=np.float64)
        c_pos = collar_corner_positions[h_idx]
        is_box = ring_info[h_idx]["collar_2d"] is not None and c_pos is not None and len(c_pos) == 4
        anchor_rays: list[tuple[int, np.ndarray]] = []
        if is_box:
            # Corner 0=(u0,v0): -U, -V; Corner 1=(u0,v1): -U, +V;
            # Corner 2=(u1,v1): +U, +V; Corner 3=(u1,v0): +U, -V
            c0, c1, c2, c3 = lp[c_pos[0]], lp[c_pos[1]], lp[c_pos[2]], lp[c_pos[3]]
            anchor_rays = [
                (c0, np.array([-1.0, 0.0])),
                (c0, np.array([0.0, -1.0])),
                (c1, np.array([-1.0, 0.0])),
                (c1, np.array([0.0, 1.0])),
                (c2, np.array([1.0, 0.0])),
                (c2, np.array([0.0, 1.0])),
                (c3, np.array([1.0, 0.0])),
                (c3, np.array([0.0, -1.0])),
            ]
            # For narrow outer-border margins adjacent to a multi-edge collar side, shoot short direct
            # perpendicular bridges from the intermediate side vertices straight to the close wall so
            # narrow borders become pure 90-deg rectangular quads instead of shallow 3-to-1 wedges!
            side_out_dirs = [
                np.array([-1.0, 0.0]),  # side 0: BL->TL (left face -> -U)
                np.array([0.0, 1.0]),   # side 1: TL->TR (top face -> +V)
                np.array([1.0, 0.0]),   # side 2: TR->BR (right face -> +U)
                np.array([0.0, -1.0]),  # side 3: BR->BL (bottom face -> -V)
            ]
            m_lp = len(lp)
            for s in range(4):
                p_start = c_pos[s]
                p_end = c_pos[(s + 1) % 4]
                side_len = float(np.linalg.norm(verts_2d[lp[p_end]] - verts_2d[lp[p_start]]))
                # Collect strictly interior vertices on side s
                inter_vids = []
                cur_p = (p_start + 1) % m_lp
                while cur_p != p_end:
                    inter_vids.append(lp[cur_p])
                    cur_p = (cur_p + 1) % m_lp
                if not inter_vids or side_len <= 1e-12:
                    continue
                sdir = side_out_dirs[s]
                # Probe ray from side midpoint to measure perpendicular gap to nearest boundary
                mid_pt = 0.5 * (verts_2d[lp[p_start]] + verts_2d[lp[p_end]])
                min_gap = float("inf")
                for a_vid, b_vid, _k, _ow, _lk in boundary_segs:
                    hit = _ray_segment_hit(mid_pt, sdir, verts_2d[a_vid], verts_2d[b_vid], eps=snap_eps)
                    if hit is not None and hit[0] < min_gap:
                        min_gap = hit[0]
                if min_gap < side_len * 0.55 or len(inter_vids) <= 6:
                    for iv in inter_vids:
                        anchor_rays.append((iv, sdir))
        else:
            # General hole loop (circle without collar, stadium slot, L-shaped / '+' concave cutout,
            # or tightly packed pin-header hole):
            # 1) Shoot outward from 4 extreme cardinal vertices (canonical tie-breaking so +Z/-Z match).
            lp_span = max(float(np.linalg.norm(pts_lp.max(axis=0) - pts_lp.min(axis=0))), 1e-9)
            tie_tol = lp_span * 1e-2
            chosen_anchors: set[tuple[int, int]] = set()
            for di, d in enumerate(card_dirs):
                proj = pts_lp @ d
                pmax = float(proj.max())
                tied = [k for k in range(len(lp)) if pmax - float(proj[k]) <= tie_tol]
                if abs(float(d[1])) > 0.5:
                    best_k = min(tied, key=lambda k: float(pts_lp[k, 0]) * float(u_sign))
                else:
                    best_k = min(tied, key=lambda k: float(pts_lp[k, 1]) * float(v_sign))
                anchor_rays.append((lp[best_k], d))
                chosen_anchors.add((lp[best_k], di))

            shape_kind = ring_info[h_idx].get("hole_shape", "polygon_convex")
            # 2) For non-convex cutouts (L-shaped, U-shaped, '+' cross), shoot orthogonal rays
            #    outward from reflex/convex corner vertices so concave notches split cleanly into quads.
            if shape_kind == "concave" and len(lp) <= 24:
                n_lp = len(lp)
                for k in range(n_lp):
                    pa = pts_lp[(k - 1) % n_lp]
                    pb = pts_lp[k]
                    pc = pts_lp[(k + 1) % n_lp]
                    # For CW hole, orient2d(pa, pb, pc) > 0 means a reflex (concave) inward corner
                    if _orient2d(pa, pb, pc) > 1e-9 * lp_span * lp_span:
                        for di, d in enumerate(card_dirs):
                            if (lp[k], di) in chosen_anchors:
                                continue
                            # Test a tiny step along d to see if it enters the planar domain
                            probe = pb + d * (lp_span * 0.02)
                            if _point_in_polygon_2d(probe, outer) and not _point_in_polygon_2d(probe, pts_lp):
                                anchor_rays.append((lp[k], d))
                                chosen_anchors.add((lp[k], di))
            # 3) For elongated stadium slots without box collar, add tangent-transition anchors along
            #    long straight sides so the flanks decompose into pure rectangular quads.
            elif shape_kind == "stadium" and len(lp) >= 8:
                n_lp = len(lp)
                edge_vecs = np.roll(pts_lp, -1, axis=0) - pts_lp
                edge_lens = np.linalg.norm(edge_vecs, axis=1)
                max_el = float(edge_lens.max()) if len(edge_lens) else 0.0
                if max_el > 1e-9:
                    for k in range(n_lp):
                        if edge_lens[k] >= 0.7 * max_el:
                            # Long straight edge: shoot perpendicular outward from both endpoints
                            ev = edge_vecs[k] / edge_lens[k]
                            # CW hole left normal (-dy, dx) points outward
                            n_out = np.array([-ev[1], ev[0]], dtype=np.float64)
                            # Snap to nearest cardinal direction if nearly axis-aligned
                            best_di = int(np.argmax([float(np.dot(n_out, cd)) for cd in card_dirs]))
                            if float(np.dot(n_out, card_dirs[best_di])) > 0.92:
                                for end_idx in (k, (k + 1) % n_lp):
                                    if (lp[end_idx], best_di) not in chosen_anchors:
                                        anchor_rays.append((lp[end_idx], card_dirs[best_di]))
                                        chosen_anchors.add((lp[end_idx], best_di))

        for start_vid, rdir in anchor_rays:
            p0 = verts_2d[start_vid]
            best_t = float("inf")
            best_hit = None
            for seg_i, (a_vid, b_vid, kind, owner, local_k) in enumerate(boundary_segs):
                if start_vid in (a_vid, b_vid):
                    continue
                hit = _ray_segment_hit(p0, rdir, verts_2d[a_vid], verts_2d[b_vid], eps=snap_eps)
                if hit is None:
                    continue
                t_val, s_val = hit
                if t_val < best_t:
                    best_t = t_val
                    best_hit = (p0 + rdir * t_val, seg_i, kind, owner, local_k, a_vid, b_vid, s_val)
            if best_hit is not None:
                hit_pt = best_hit[0]
                # Verify midpoint of bridge stays strictly inside outer and outside all active inner loops
                mid = 0.5 * (p0 + hit_pt)
                if not _point_in_polygon_2d(mid, outer):
                    continue
                inside_hole = False
                for lp2 in active_inner_loops:
                    if _point_in_polygon_2d(mid, np.array([verts_2d[v] for v in lp2], dtype=np.float64)):
                        inside_hole = True
                        break
                if inside_hole:
                    continue
                raw_bridges.append((p0, hit_pt, start_vid, best_hit))

    # ------------------------------------------------------------------
    # Build exact 2D Planar Straight-Line Graph (PSLG) with all splits
    # ------------------------------------------------------------------
    # Helper to find or add a 2D vertex with snap tolerance
    def _find_or_add_vert(pt: np.ndarray) -> int:
        for vid, existing in enumerate(verts_2d):
            if float(np.hypot(pt[0] - existing[0], pt[1] - existing[1])) <= snap_eps:
                return vid
        verts_2d.append(pt.copy())
        return len(verts_2d) - 1

    # Track splits along each boundary segment so outer_splits can be applied cleanly in bmesh
    # seg_splits[seg_i] = list of (s_param, vid)
    seg_splits: dict[int, list[tuple[float, int]]] = {}
    bridge_segs: list[tuple[int, int]] = []
    outer_splits: dict[int, list[tuple[float, int]]] = {}

    outer_snap = max(snap_eps, outer_span * 4e-3)
    for p0, hit_pt, start_vid, best_hit in raw_bridges:
        _hp, seg_i, kind, _owner, local_k, a_vid, b_vid, s_val = best_hit
        # Snap hits close to segment endpoints (or existing splits on the same segment) to prevent
        # sub-millimeter near-duplicate split vertices and grazing sliver triangles!
        pa, pb = verts_2d[a_vid], verts_2d[b_vid]
        seg_len = float(np.hypot(pb[0] - pa[0], pb[1] - pa[1]))
        tol_end = min(outer_snap, seg_len * 0.22) if seg_len > 1e-9 else snap_eps
        if float(np.hypot(hit_pt[0] - pa[0], hit_pt[1] - pa[1])) <= tol_end:
            end_vid = a_vid
        elif float(np.hypot(hit_pt[0] - pb[0], hit_pt[1] - pb[1])) <= tol_end:
            end_vid = b_vid
        else:
            # Also snap to any existing split vertex already placed on this same segment within tol_end
            snapped_vid = None
            for _ex_s, ex_vid in seg_splits.get(seg_i, ()):
                ex_pt = verts_2d[ex_vid]
                if float(np.hypot(hit_pt[0] - ex_pt[0], hit_pt[1] - ex_pt[1])) <= tol_end:
                    snapped_vid = ex_vid
                    break
            if snapped_vid is not None:
                end_vid = snapped_vid
            else:
                end_vid = _find_or_add_vert(hit_pt)
                seg_splits.setdefault(seg_i, []).append((s_val, end_vid))
                if kind == "outer":
                    outer_splits.setdefault(local_k, []).append((s_val, end_vid))
        if end_vid != start_vid:
            bridge_segs.append((start_vid, end_vid))

    # Deduplicate bridge segments & compute pairwise bridge-bridge intersections
    uniq_bridges: list[tuple[int, int]] = []
    seen_b: set[tuple[int, int]] = set()
    for u, v in bridge_segs:
        ek = (u, v) if u <= v else (v, u)
        if ek not in seen_b and u != v:
            seen_b.add(ek)
            uniq_bridges.append((u, v))

    bridge_splits: dict[int, list[tuple[float, int]]] = {}
    nb = len(uniq_bridges)
    for i in range(nb):
        u1, v1 = uniq_bridges[i]
        a1, a2 = verts_2d[u1], verts_2d[v1]
        d1 = a2 - a1
        l1_sq = float(np.dot(d1, d1))
        if l1_sq <= 1e-24:
            continue
        for j in range(i + 1, nb):
            u2, v2 = uniq_bridges[j]
            if u1 in (u2, v2) or v1 in (u2, v2):
                continue
            b1, b2 = verts_2d[u2], verts_2d[v2]
            d2 = b2 - b1
            denom = float(d1[0] * d2[1] - d1[1] * d2[0])
            if abs(denom) <= 1e-18:
                # Collinear overlap check: split if endpoints lie inside the other segment
                for vid_test, pt_test in ((u2, b1), (v2, b2)):
                    cross = abs(float((pt_test[0] - a1[0]) * d1[1] - (pt_test[1] - a1[1]) * d1[0]))
                    if cross <= snap_eps * math.sqrt(l1_sq):
                        t_par = float(np.dot(pt_test - a1, d1)) / l1_sq
                        if 1e-6 < t_par < 1.0 - 1e-6:
                            bridge_splits.setdefault(i, []).append((t_par, vid_test))
                l2_sq = float(np.dot(d2, d2))
                if l2_sq > 1e-24:
                    for vid_test, pt_test in ((u1, a1), (v1, a2)):
                        cross = abs(float((pt_test[0] - b1[0]) * d2[1] - (pt_test[1] - b1[1]) * d2[0]))
                        if cross <= snap_eps * math.sqrt(l2_sq):
                            s_par = float(np.dot(pt_test - b1, d2)) / l2_sq
                            if 1e-6 < s_par < 1.0 - 1e-6:
                                bridge_splits.setdefault(j, []).append((s_par, vid_test))
                continue
            qpx, qpy = float(b1[0] - a1[0]), float(b1[1] - a1[1])
            t_par = (qpx * float(d2[1]) - qpy * float(d2[0])) / denom
            s_par = (qpx * float(d1[1]) - qpy * float(d1[0])) / denom
            if -1e-6 <= t_par <= 1.0 + 1e-6 and -1e-6 <= s_par <= 1.0 + 1e-6:
                ipt = a1 + t_par * d1
                ivid = _find_or_add_vert(ipt)
                if 1e-6 < t_par < 1.0 - 1e-6 and ivid not in (u1, v1):
                    bridge_splits.setdefault(i, []).append((t_par, ivid))
                if 1e-6 < s_par < 1.0 - 1e-6 and ivid not in (u2, v2):
                    bridge_splits.setdefault(j, []).append((s_par, ivid))

    # Build directed half-edges for planar face extraction:
    # - Boundary segments contribute ONLY their single domain-facing directed half-edge (a -> b)
    # - Interior bridge segments contribute BOTH (u -> v) and (v -> u)
    half_edges: set[tuple[int, int]] = set()

    def _emit_split_chain(a_vid: int, b_vid: int, splits: list[tuple[float, int]], bidir: bool) -> None:
        ordered = [a_vid]
        if splits:
            seen_local = {a_vid, b_vid}
            for _t, vid in sorted(splits, key=lambda x: x[0]):
                if vid not in seen_local:
                    ordered.append(vid)
                    seen_local.add(vid)
        ordered.append(b_vid)
        for k in range(len(ordered) - 1):
            u, v = ordered[k], ordered[k + 1]
            if u == v:
                continue
            half_edges.add((u, v))
            if bidir:
                half_edges.add((v, u))

    for seg_i, (a_vid, b_vid, _kind, _owner, _lk) in enumerate(boundary_segs):
        _emit_split_chain(a_vid, b_vid, seg_splits.get(seg_i, []), bidir=False)
    for bi, (u, v) in enumerate(uniq_bridges):
        _emit_split_chain(u, v, bridge_splits.get(bi, []), bidir=True)

    # Sort outgoing half-edges CCW by angle at each vertex
    out_adj: dict[int, list[int]] = {}
    for u, v in half_edges:
        out_adj.setdefault(u, []).append(v)
    for u, nbs in out_adj.items():
        pu = verts_2d[u]
        nbs.sort(key=lambda nb: math.atan2(float(verts_2d[nb][1] - pu[1]), float(verts_2d[nb][0] - pu[0])))

    # Walk minimal faces to the LEFT of every half-edge
    visited_he: set[tuple[int, int]] = set()
    raw_faces: list[list[int]] = []
    for he in list(half_edges):
        if he in visited_he:
            continue
        face: list[int] = []
        cur_u, cur_v = he
        guard = 0
        max_steps = len(half_edges) + 4
        closed = False
        while guard < max_steps:
            guard += 1
            if (cur_u, cur_v) in visited_he:
                if (cur_u, cur_v) == he:
                    closed = True
                break
            visited_he.add((cur_u, cur_v))
            face.append(cur_u)
            nbs = out_adj.get(cur_v, [])
            if not nbs:
                break
            # Incoming angle is direction from cur_v back to cur_u
            pv = verts_2d[cur_v]
            pu = verts_2d[cur_u]
            ang_back = math.atan2(float(pu[1] - pv[1]), float(pu[0] - pv[0]))
            # Choose the outgoing neighbor immediately CLOCKWISE from ang_back (strictly smallest positive CW turn)
            best_nb = None
            best_cw = float("inf")
            for nb in nbs:
                if nb == cur_u and len(nbs) > 1:
                    continue
                pnb = verts_2d[nb]
                ang_out = math.atan2(float(pnb[1] - pv[1]), float(pnb[0] - pv[0]))
                cw = (ang_back - ang_out) % (2.0 * math.pi)
                if cw <= 1e-12:
                    cw = 2.0 * math.pi
                if cw < best_cw:
                    best_cw = cw
                    best_nb = nb
            if best_nb is None:
                best_nb = cur_u
            cur_u, cur_v = cur_v, best_nb
        if closed and len(face) >= 3:
            fpts = np.array([verts_2d[v] for v in face], dtype=np.float64)
            if _signed_area_2d(fpts) > 1e-12:
                raw_faces.append(face)

    # Identify curved outer-boundary vertices (e.g. filleted board corners where adjacent outer
    # edges turn smoothly by 2..65 deg) so we NEVER fan triangles onto them (prevents rim star poles!).
    curved_outer_vids: set[int] = set()
    no_orig = len(outer_vids)
    for k in range(no_orig):
        pa = verts_2d[outer_vids[(k - 1) % no_orig]]
        pb = verts_2d[outer_vids[k]]
        pc = verts_2d[outer_vids[(k + 1) % no_orig]]
        e0 = pb - pa
        e1 = pc - pb
        l0, l1 = float(np.linalg.norm(e0)), float(np.linalg.norm(e1))
        if l0 > 1e-12 and l1 > 1e-12:
            cos_t = max(-1.0, min(1.0, float(np.dot(e0, e1)) / (l0 * l1)))
            turn_deg = math.degrees(math.acos(cos_t))
            if 0.5 <= turn_deg <= 80.0:
                curved_outer_vids.add(outer_vids[k])

    def _find_star_center(poly_ids: list[int], p_map: dict[int, np.ndarray]) -> tuple[np.ndarray | None, float]:
        """Search area centroid, bbox center, and 5x5 interior grid for optimal visible star center."""
        m_loc = len(poly_ids)
        p_arr = np.array([p_map[v] for v in poly_ids], dtype=np.float64)
        nxt_p = np.roll(p_arr, -1, axis=0)
        cross_p = p_arr[:, 0] * nxt_p[:, 1] - nxt_p[:, 0] * p_arr[:, 1]
        area6 = 3.0 * float(cross_p.sum())
        lo = p_arr.min(axis=0)
        hi = p_arr.max(axis=0)
        cands: list[np.ndarray] = [0.5 * (lo + hi)]
        if abs(area6) > 1e-14:
            cx = float(np.sum((p_arr[:, 0] + nxt_p[:, 0]) * cross_p)) / area6
            cy = float(np.sum((p_arr[:, 1] + nxt_p[:, 1]) * cross_p)) / area6
            cands.insert(0, np.array([cx, cy], dtype=np.float64))
        # Also sample 5x5 interior grid to handle curved/asymmetric fillet corner cells cleanly
        for gx in (0.2, 0.35, 0.5, 0.65, 0.8):
            for gy in (0.2, 0.35, 0.5, 0.65, 0.8):
                cands.append(np.array([lo[0] + gx * (hi[0] - lo[0]), lo[1] + gy * (hi[1] - lo[1])], dtype=np.float64))

        best_c = None
        best_a = -1.0
        for cand_c in cands:
            if not all(_orient2d(cand_c, p_arr[k], p_arr[(k + 1) % m_loc]) > 1e-11 for k in range(m_loc)):
                continue
            worst_a = min(_tri_min_angle(cand_c, p_arr[k], p_arr[(k + 1) % m_loc]) for k in range(m_loc))
            if worst_a > best_a:
                best_a = worst_a
                best_c = cand_c
        return best_c, best_a

    def _fill_star_poly_quads(poly_ids: list[int], star_cent: np.ndarray, p_map: dict[int, np.ndarray]) -> list[tuple[int, ...]]:
        """Fill a star-shaped polygon with clean radial quads, splitting large arcs (>10 verts) so
        interior pole valence stays <= 5 and curved outer rim vertices stay valence 3-4."""
        m_loc = len(poly_ids)
        if m_loc <= 10:
            c_vid = len(verts_2d)
            verts_2d.append(star_cent.copy())
            p_map[c_vid] = verts_2d[c_vid]
            out_f: list[tuple[int, ...]] = []
            for k in range(0, m_loc - (m_loc % 2), 2):
                out_f.append((c_vid, poly_ids[k], poly_ids[(k + 1) % m_loc], poly_ids[(k + 2) % m_loc]))
            if m_loc % 2 == 1:
                out_f.append((c_vid, poly_ids[-1], poly_ids[0]))
            return out_f

        # m_loc >= 11: insert one clean shrunk inner ring (every 2nd rim vert -> valence 4-5)
        # so the inner ring has <= ceil(m_loc/2) verts and ZERO vertices exceed valence 5!
        inner_ids: list[int] = []
        out_f = []
        step_k = 2
        ring_indices = list(range(0, m_loc - (m_loc % 2), step_k))
        for k in ring_indices:
            p_mid = 0.55 * p_map[poly_ids[k]] + 0.45 * star_cent
            vid = len(verts_2d)
            verts_2d.append(p_mid.copy())
            p_map[vid] = verts_2d[vid]
            inner_ids.append(vid)
        n_in = len(inner_ids)
        for idx_i, k in enumerate(ring_indices):
            in_a = inner_ids[idx_i]
            in_b = inner_ids[(idx_i + 1) % n_in]
            p_a = poly_ids[k]
            p_mid_rim = poly_ids[(k + 1) % m_loc]
            p_b = poly_ids[(k + 2) % m_loc]
            # 2-edge outer -> 1-edge inner: emit 1 quad + 1 tri (keeps rim vert valence <= 4)
            out_f.extend(_emit_2to1_faces(p_a, p_mid_rim, p_b, in_a, in_b, verts_2d))
            p_map[in_a] = verts_2d[in_a]
            p_map[in_b] = verts_2d[in_b]
        if m_loc % 2 == 1:
            out_f.append((poly_ids[-1], poly_ids[0], inner_ids[0]))
        # Recursively fill the smaller inner polygon
        if len(inner_ids) == 3:
            out_f.append((inner_ids[0], inner_ids[1], inner_ids[2]))
        elif len(inner_ids) == 4:
            out_f.append((inner_ids[0], inner_ids[1], inner_ids[2], inner_ids[3]))
        else:
            sub_c, _sub_a = _find_star_center(inner_ids, p_map)
            if sub_c is not None:
                out_f.extend(_fill_star_poly_quads(inner_ids, sub_c, p_map))
            else:
                tris_in = _ear_clip_ccw(inner_ids, p_map)
                out_f.extend(_merge_2d_tris_to_quads(tris_in, p_map))
        return out_f

    def _split_concave_poly_once(
        poly_ids: list[int],
        p_map: dict[int, np.ndarray],
        deg_count: dict[int, int] | None = None,
    ) -> list[list[int]]:
        """If `poly_ids` has a reflex vertex, try splitting along a clean interior diagonal into 2 simpler polygons."""
        m_loc = len(poly_ids)
        if m_loc < 5:
            return [poly_ids]
        p_arr = np.array([p_map[v] for v in poly_ids], dtype=np.float64)
        reflex = [
            i
            for i in range(m_loc)
            if _orient2d(p_arr[(i - 1) % m_loc], p_arr[i], p_arr[(i + 1) % m_loc]) < -1e-11
        ]
        if not reflex:
            return [poly_ids]

        best_pair = None
        best_score = -1.0
        for ri in reflex:
            pr = p_arr[ri]
            for j in range(m_loc):
                if j == ri or j == (ri - 1) % m_loc or j == (ri + 1) % m_loc:
                    continue
                pj = p_arr[j]
                mid = 0.5 * (pr + pj)
                if not _point_in_polygon_2d(mid, p_arr):
                    continue
                hit_edge = False
                for e_k in range(m_loc):
                    e_n = (e_k + 1) % m_loc
                    if ri in (e_k, e_n) or j in (e_k, e_n):
                        continue
                    if _segments_intersect_proper(pr, pj, p_arr[e_k], p_arr[e_n]):
                        hit_edge = True
                        break
                if hit_edge:
                    continue
                len_d = float(np.linalg.norm(pj - pr))
                if len_d <= 1e-12:
                    continue
                # Strongly penalize vertices that already received splits or lie on curved outer rims
                d_pen = 1.0
                if deg_count is not None:
                    d_pen = 1.0 / (1.0 + 2.0 * (deg_count.get(poly_ids[ri], 0) + deg_count.get(poly_ids[j], 0)))
                bonus = 0.35 if (poly_ids[j] in curved_outer_vids or poly_ids[ri] in curved_outer_vids) else 1.0
                # Favor balanced polygon splits over tiny ear slices
                bal = min((j - ri) % m_loc, (ri - j) % m_loc) / float(m_loc)
                score = (bonus * d_pen * (0.5 + bal)) / (len_d + 1e-9)
                if score > best_score:
                    best_score = score
                    best_pair = (ri, j)
        if best_pair is None:
            return [poly_ids]
        i0, i1 = best_pair
        if deg_count is not None:
            deg_count[poly_ids[i0]] = deg_count.get(poly_ids[i0], 0) + 1
            deg_count[poly_ids[i1]] = deg_count.get(poly_ids[i1], 0) + 1
        sub1 = []
        k = i0
        while True:
            sub1.append(poly_ids[k])
            if k == i1:
                break
            k = (k + 1) % m_loc
        sub2 = []
        k = i1
        while True:
            sub2.append(poly_ids[k])
            if k == i0:
                break
            k = (k + 1) % m_loc
        if len(sub1) >= 3 and len(sub2) >= 3:
            return [sub1, sub2]
        return [poly_ids]

    split_deg: dict[int, int] = {}

    def _try_rect_strip_fill(poly_ids: list[int], p_map: dict[int, np.ndarray]) -> list[tuple[int, ...]] | None:
        """Recognize a 4-corner rectangular/trapezoidal cell with collinear subdivided edges and fill with pure quads."""
        m_loc = len(poly_ids)
        if m_loc < 5:
            return None
        p_arr = np.array([p_map[v] for v in poly_ids], dtype=np.float64)
        cos_turn = math.cos(math.radians(25.0))
        corners: list[int] = []
        for i in range(m_loc):
            d0 = p_arr[i] - p_arr[(i - 1) % m_loc]
            d1 = p_arr[(i + 1) % m_loc] - p_arr[i]
            l0, l1 = float(np.linalg.norm(d0)), float(np.linalg.norm(d1))
            if l0 > 1e-12 and l1 > 1e-12:
                if float(np.dot(d0, d1)) / (l0 * l1) < cos_turn:
                    corners.append(i)
        if len(corners) != 4:
            return None
        # Verify the 4 corners form a strictly convex quad
        c_pts = np.array([p_arr[c] for c in corners], dtype=np.float64)
        if not _is_good_quad_2d(c_pts, min_angle_deg=25.0, max_angle_deg=155.0):
            return None
        # Extract the 4 side chains
        chains: list[list[int]] = []
        for k in range(4):
            i0 = corners[k]
            i1 = corners[(k + 1) % 4]
            ch = [poly_ids[i0]]
            cur_i = i0
            while cur_i != i1:
                cur_i = (cur_i + 1) % m_loc
                ch.append(poly_ids[cur_i])
            chains.append(ch)
        # Check pairs of opposing chains: (0, 2) or (1, 3)
        for pa_i, pb_i, sa_i, sb_i in ((0, 2, 1, 3), (1, 3, 0, 2)):
            if len(chains[sa_i]) != 2 or len(chains[sb_i]) != 2:
                continue
            ca = chains[pa_i]
            cb = list(reversed(chains[pb_i]))
            ma, mb = len(ca) - 1, len(cb) - 1
            if ma == mb and ma >= 1:
                return [(ca[k], ca[k + 1], cb[k + 1], cb[k]) for k in range(ma)]
            # Strictly interior 3->1 / 2->1 fills ONLY when aspect ratio is healthy (never split shared boundaries!)
            w_side = float(np.linalg.norm(p_map[ca[-1]] - p_map[ca[0]]))
            h_strip = 0.5 * (
                float(np.linalg.norm(p_map[cb[0]] - p_map[ca[0]]))
                + float(np.linalg.norm(p_map[cb[-1]] - p_map[ca[-1]]))
            )
            if w_side > 1e-9 and h_strip <= w_side * 1.8:
                if ma == 3 and mb == 1:
                    out_q = _emit_3to1_quads(ca[0], ca[1], ca[2], ca[3], cb[0], cb[1], verts_2d)
                    for q in out_q:
                        for v in q:
                            p_map[v] = verts_2d[v]
                    return out_q
                if mb == 3 and ma == 1:
                    ca_r = list(reversed(cb))
                    cb_r = list(reversed(ca))
                    out_q = _emit_3to1_quads(ca_r[0], ca_r[1], ca_r[2], ca_r[3], cb_r[0], cb_r[1], verts_2d)
                    for q in out_q:
                        for v in q:
                            p_map[v] = verts_2d[v]
                    return out_q
                if ma == 2 and mb == 1:
                    return _emit_2to1_faces(ca[0], ca[1], ca[2], cb[0], cb[1], verts_2d)
                if mb == 2 and ma == 1:
                    ca_r = list(reversed(cb))
                    cb_r = list(reversed(ca))
                    return _emit_2to1_faces(ca_r[0], ca_r[1], ca_r[2], cb_r[0], cb_r[1], verts_2d)
        return None

    # Convert every extracted simple polygon to clean quads/tris (0 n-gons, 0 curved corner star poles!)
    pts_map = {i: verts_2d[i] for i in range(len(verts_2d))}
    region_faces: list[tuple[int, ...]] = []
    poly_queue: list[list[int]] = list(raw_faces)
    while poly_queue:
        poly = poly_queue.pop(0)
        if len(poly) == 3:
            region_faces.append(tuple(poly))
        elif len(poly) == 4:
            p4 = np.array([pts_map[v] for v in poly], dtype=np.float64)
            if _is_good_quad_2d(p4, min_angle_deg=20.0, max_angle_deg=160.0):
                region_faces.append(tuple(poly))
            else:
                tris = _ear_clip_ccw(poly, pts_map)
                region_faces.extend(_merge_2d_tris_to_quads(tris, pts_map))
        else:
            rect_faces = _try_rect_strip_fill(poly, pts_map)
            if rect_faces is not None:
                region_faces.extend(rect_faces)
                continue
            m_p = len(poly)
            curved_cnt = sum(1 for v in poly if v in curved_outer_vids)
            want_star = m_p >= 6 or (m_p >= 5 and curved_cnt >= 1)
            if want_star:
                star_cent, best_min_ang = _find_star_center(poly, pts_map)
                if star_cent is not None and (math.degrees(best_min_ang) >= 8.5 or curved_cnt >= 1):
                    region_faces.extend(_fill_star_poly_quads(poly, star_cent, pts_map))
                    continue
                subs = _split_concave_poly_once(poly, pts_map, split_deg)
                if len(subs) == 2:
                    poly_queue.extend(subs)
                    continue
            tris = _ear_clip_ccw(poly, pts_map)
            region_faces.extend(_merge_2d_tris_to_quads(tris, pts_map))

    # Deduplicate & sort outer_splits per outer edge
    clean_outer_splits: dict[int, list[tuple[float, int]]] = {}
    for edge_k, items in outer_splits.items():
        seen_v: set[int] = set()
        dedup = []
        for s_val, vid in sorted(items, key=lambda x: x[0]):
            if vid not in seen_v:
                seen_v.add(vid)
                dedup.append((float(s_val), int(vid)))
        if dedup:
            clean_outer_splits[edge_k] = dedup

    # Synchronize any bridge-ray splits that landed on an `inner` collar/ring boundary segment
    # so the adjacent collar/ring face is split identically (guarantees 0 T-junctions / 0 open edges!).
    inner_edge_splits: dict[tuple[int, int], list[int]] = {}
    for seg_i, (a_vid, b_vid, kind, _owner, _lk) in enumerate(boundary_segs):
        if kind != "inner":
            continue
        sp = seg_splits.get(seg_i)
        if not sp:
            continue
        seen_l = {a_vid, b_vid}
        ordered_mids = []
        for _t, vid in sorted(sp, key=lambda x: x[0]):
            if vid not in seen_l:
                ordered_mids.append(vid)
                seen_l.add(vid)
        if ordered_mids:
            # Region side walked a_vid -> b_vid; collar/ring face walks the opposite direction b_vid -> a_vid!
            inner_edge_splits[(b_vid, a_vid)] = list(reversed(ordered_mids))

    if inner_edge_splits:
        pts_map_all = {i: verts_2d[i] for i in range(len(verts_2d))}

        def _sync_face_list(flist: list[tuple[int, ...]]) -> list[tuple[int, ...]]:
            synced: list[tuple[int, ...]] = []
            for f in flist:
                m_f = len(f)
                expanded: list[int] = []
                changed = False
                for k in range(m_f):
                    u, v = f[k], f[(k + 1) % m_f]
                    expanded.append(u)
                    mids = inner_edge_splits.get((u, v))
                    if mids:
                        expanded.extend(mids)
                        changed = True
                if not changed:
                    synced.append(f)
                else:
                    tris_s = _ear_clip_ccw(expanded, pts_map_all)
                    if tris_s:
                        synced.extend(_merge_2d_tris_to_quads(tris_s, pts_map_all))
                    else:
                        synced.append(f)
            return synced

        ring_faces = _sync_face_list(ring_faces)
        collar_faces = _sync_face_list(collar_faces)

    all_faces = list(ring_faces) + list(collar_faces) + list(region_faces)
    return {
        "verts_2d": verts_2d,
        "outer_splits": clean_outer_splits,
        "ring_info": ring_info,
        "ring_faces": ring_faces,
        "collar_faces": collar_faces,
        "region_faces": region_faces,
        "all_faces": all_faces,
        "bridge_count": len(uniq_bridges),
    }


# ---------------------------------------------------------------------------
# v10.0: Reusable 2D Multi-Hole Human-Quad Layout Engine (Curved Outlines + Collars)
# ---------------------------------------------------------------------------


def _lawson_delaunay_flips(
    tris: list[tuple[int, int, int]],
    pts_map: dict[int, np.ndarray],
    constrained_edges: set[tuple[int, int]],
    max_passes: int = 24,
) -> list[tuple[int, int, int]]:
    """Constrained Lawson edge flipping maximizing minimum triangle interior angle."""
    out = list(tris)
    if len(out) < 2:
        return out
    for _ in range(max_passes):
        edge_map: dict[tuple[int, int], list[int]] = {}
        for ti, (a, b, c) in enumerate(out):
            for u, v in ((a, b), (b, c), (c, a)):
                ek = (u, v) if u <= v else (v, u)
                edge_map.setdefault(ek, []).append(ti)
        touched: set[int] = set()
        flips = 0
        for ek, tids in edge_map.items():
            if len(tids) != 2 or ek in constrained_edges:
                continue
            t0, t1 = tids
            if t0 in touched or t1 in touched:
                continue
            tr0, tr1 = out[t0], out[t1]
            found = None
            for k in range(3):
                u, v = tr0[k], tr0[(k + 1) % 3]
                if (u, v) == ek or (v, u) == ek:
                    found = (u, v, tr0[(k + 2) % 3])
                    break
            if found is None:
                continue
            u, v, w0 = found
            w1 = next((x for x in tr1 if x != u and x != v), None)
            if w1 is None or w1 == w0:
                continue
            new_ek = (w0, w1) if w0 <= w1 else (w1, w0)
            if new_ek in edge_map:
                continue
            pu, pv, pw0, pw1 = pts_map[u], pts_map[v], pts_map[w0], pts_map[w1]
            # Strict convexity of quad (u, w1, v, w0)
            if (
                _orient2d(pu, pw1, pv) <= 1e-13
                or _orient2d(pv, pw0, pu) <= 1e-13
                or _orient2d(pw1, pv, pw0) <= 1e-13
                or _orient2d(pw0, pu, pw1) <= 1e-13
            ):
                continue
            cur_min = min(_tri_min_angle(pu, pv, pw0), _tri_min_angle(pv, pu, pw1))
            new_min = min(_tri_min_angle(pu, pw1, pw0), _tri_min_angle(pw1, pv, pw0))
            if new_min > cur_min + 1e-4:
                out[t0] = (u, w1, w0)
                out[t1] = (w1, v, w0)
                touched.add(t0)
                touched.add(t1)
                flips += 1
        if flips == 0:
            break
    return out


def _pair_tris_to_quads_opt(
    tris: list[tuple[int, int, int]],
    pts_map: dict[int, np.ndarray],
    min_angle_deg: float = 24.0,
    max_angle_deg: float = 156.0,
    relax_min_angle_deg: float = 14.0,
    relax_max_angle_deg: float = 168.0,
) -> tuple[list[tuple[int, int, int, int]], list[tuple[int, int, int]]]:
    """Pair adjacent CCW triangles into high-quality convex quads using two-tier greedy + BFS augmenting paths."""
    nt = len(tris)
    if nt < 2:
        return [], list(tris)

    edge_tris: dict[tuple[int, int], list[int]] = {}
    for ti, (a, b, c) in enumerate(tris):
        for u, v in ((a, b), (b, c), (c, a)):
            ek = (u, v) if u <= v else (v, u)
            edge_tris.setdefault(ek, []).append(ti)

    def _collect_candidates(min_a_deg: float, max_a_deg: float, min_fan_deg: float):
        cands: list[tuple[float, int, int, tuple[int, int, int, int]]] = []
        pquad: dict[tuple[int, int], tuple[float, tuple[int, int, int, int]]] = {}
        nbs: list[list[int]] = [[] for _ in range(nt)]
        for ek, tids in edge_tris.items():
            if len(tids) != 2:
                continue
            t0, t1 = tids
            tr0, tr1 = tris[t0], tris[t1]
            shared = None
            for k in range(3):
                u, v = tr0[k], tr0[(k + 1) % 3]
                if (u, v) == ek or (v, u) == ek:
                    shared = (u, v, tr0[(k + 2) % 3])
                    break
            if shared is None:
                continue
            u, v, w0 = shared
            w1 = next((x for x in tr1 if x != u and x != v), None)
            if w1 is None or w1 == w0:
                continue
            quad = (u, w1, v, w0)
            q_pts = np.array([pts_map[i] for i in quad], dtype=np.float64)
            if _signed_area_2d(q_pts) < 0.0:
                quad = (u, w0, v, w1)
                q_pts = np.array([pts_map[i] for i in quad], dtype=np.float64)
            if not _is_good_quad_2d(q_pts, min_angle_deg=min_a_deg, max_angle_deg=max_a_deg):
                continue
            min_a = min(
                math.degrees(_tri_min_angle(q_pts[0], q_pts[1], q_pts[2])),
                math.degrees(_tri_min_angle(q_pts[0], q_pts[2], q_pts[3])),
            )
            if min_a < min_fan_deg:
                continue
            score = _quad_quality_2d(q_pts)
            pk = (t0, t1) if t0 < t1 else (t1, t0)
            pquad[pk] = (score, quad)
            cands.append((score, t0, t1, quad))
            nbs[t0].append(t1)
            nbs[t1].append(t0)
        return cands, pquad, nbs

    def _run_augment(match_arr: list[int], nbs: list[list[int]]) -> None:
        for _round in range(6):
            improved = False
            for start in range(nt):
                if match_arr[start] != -1:
                    continue
                parent: dict[int, int] = {start: -1}
                q_bfs = deque([start])
                found_end = -1
                while q_bfs and found_end == -1:
                    u_t = q_bfs.popleft()
                    for v_t in nbs[u_t]:
                        if v_t in parent:
                            continue
                        if match_arr[v_t] == -1:
                            parent[v_t] = u_t
                            found_end = v_t
                            break
                        w_t = match_arr[v_t]
                        if w_t not in parent:
                            parent[v_t] = u_t
                            parent[w_t] = v_t
                            q_bfs.append(w_t)
                if found_end != -1:
                    cur = found_end
                    while cur != -1:
                        prev = parent[cur]
                        next_cur = parent[prev]
                        match_arr[cur] = prev
                        match_arr[prev] = cur
                        cur = next_cur
                    improved = True
            if not improved:
                break

    # Tier 1: strict high-quality quads
    cand_list, pair_quad, tri_nbs = _collect_candidates(min_angle_deg, max_angle_deg, 7.0)
    cand_list.sort(key=lambda x: -x[0])
    match = [-1] * nt
    for _sc, t0, t1, _q in cand_list:
        if match[t0] == -1 and match[t1] == -1:
            match[t0] = t1
            match[t1] = t0
    _run_augment(match, tri_nbs)

    # Tier 2: relaxed strictly-convex quads ONLY to pair leftover unmatched triangles (and augment through them)
    if relax_min_angle_deg < min_angle_deg or relax_max_angle_deg > max_angle_deg:
        cand_r, pair_quad_r, tri_nbs_r = _collect_candidates(relax_min_angle_deg, relax_max_angle_deg, 5.0)
        pair_quad.update(pair_quad_r)
        cand_r.sort(key=lambda x: -x[0])
        for _sc, t0, t1, _q in cand_r:
            if match[t0] == -1 and match[t1] == -1:
                match[t0] = t1
                match[t1] = t0
        _run_augment(match, tri_nbs_r)

    quads: list[tuple[int, int, int, int]] = []
    rem_tris: list[tuple[int, int, int]] = []
    seen_t = [False] * nt
    for ti in range(nt):
        if seen_t[ti]:
            continue
        mate = match[ti]
        if mate != -1 and not seen_t[mate]:
            pk = (ti, mate) if ti < mate else (mate, ti)
            if pk in pair_quad:
                quads.append(pair_quad[pk][1])
                seen_t[ti] = True
                seen_t[mate] = True
                continue
        seen_t[ti] = True
        rem_tris.append(tris[ti])
    return quads, rem_tris


def _splice_holes_eberly(
    outer_vids: list[int],
    hole_vids_list: list[list[int]],
    pts_map: dict[int, np.ndarray],
) -> list[int]:
    """Splice CW hole loops into a CCW outer loop via mutually-visible bridges (Eberly + visibility fallback)."""
    poly = list(outer_vids)
    if not hole_vids_list:
        return poly

    # Sort holes by descending maximum X coordinate so +X rays never hit an unmerged hole
    holes_ordered = sorted(
        [list(h) for h in hole_vids_list if len(h) >= 3],
        key=lambda h: max(float(pts_map[v][0]) for v in h),
        reverse=True,
    )

    def _seg_clear(a_pt: np.ndarray, b_pt: np.ndarray, skip_vids: set[int], cur_poly: list[int], rem_holes: list[list[int]]) -> bool:
        mp = len(cur_poly)
        for k in range(mp):
            u, v = cur_poly[k], cur_poly[(k + 1) % mp]
            if u in skip_vids or v in skip_vids:
                continue
            if _segments_intersect_proper(a_pt, b_pt, pts_map[u], pts_map[v], eps=1e-9):
                return False
        for rh in rem_holes:
            mr = len(rh)
            for k in range(mr):
                u, v = rh[k], rh[(k + 1) % mr]
                if u in skip_vids or v in skip_vids:
                    continue
                if _segments_intersect_proper(a_pt, b_pt, pts_map[u], pts_map[v], eps=1e-9):
                    return False
        return True

    def _in_cone_ccw(prev_pt: np.ndarray, cur_pt: np.ndarray, next_pt: np.ndarray, tgt_pt: np.ndarray) -> bool:
        """True if ray cur_pt -> tgt_pt enters the interior (LEFT side) of CCW corner (prev -> cur -> next)."""
        turn = _orient2d(prev_pt, cur_pt, next_pt)
        if turn >= -1e-12:
            # Convex or straight corner: interior is strictly left of both edges
            return _orient2d(prev_pt, cur_pt, tgt_pt) > 1e-12 and _orient2d(cur_pt, next_pt, tgt_pt) > 1e-12
        # Reflex corner: exterior is right of both edges
        return not (_orient2d(prev_pt, cur_pt, tgt_pt) <= 1e-12 and _orient2d(cur_pt, next_pt, tgt_pt) <= 1e-12)

    for h_i, hole in enumerate(holes_ordered):
        rem_holes = holes_ordered[h_i:]
        mh = len(hole)
        m_idx = max(range(mh), key=lambda k: (float(pts_map[hole[k]][0]), float(pts_map[hole[k]][1])))
        m_vid = hole[m_idx]
        m_pt = pts_map[m_vid]

        # 1. Eberly +X ray from M to nearest edge of `poly`
        mp = len(poly)
        best_x = float("inf")
        best_edge_k = -1
        for k in range(mp):
            va, vb = poly[k], poly[(k + 1) % mp]
            pa, pb = pts_map[va], pts_map[vb]
            # For CCW poly, interior is to the left -> edge crossed by +X ray from inside has pa.y <= m.y <= pb.y
            if pa[1] <= m_pt[1] <= pb[1] and (pb[1] - pa[1]) > 1e-14:
                t = (m_pt[1] - pa[1]) / (pb[1] - pa[1])
                ix = pa[0] + t * (pb[0] - pa[0])
                if ix >= m_pt[0] - 1e-11 and ix < best_x:
                    best_x = ix
                    best_edge_k = k

        p_idx = -1
        if best_edge_k >= 0:
            va = poly[best_edge_k]
            vb = poly[(best_edge_k + 1) % mp]
            pa, pb = pts_map[va], pts_map[vb]
            ipt = np.array([best_x, m_pt[1]], dtype=np.float64)
            if float(np.hypot(ipt[0] - pa[0], ipt[1] - pa[1])) <= 1e-10:
                p_idx = best_edge_k
            elif float(np.hypot(ipt[0] - pb[0], ipt[1] - pb[1])) <= 1e-10:
                p_idx = (best_edge_k + 1) % mp
            else:
                p_cand_idx = best_edge_k if pa[0] >= pb[0] else (best_edge_k + 1) % mp
                p_pt = pts_map[poly[p_cand_idx]]
                # Check for any reflex vertex of `poly` inside triangle (M, I, P)
                tri_orient = _orient2d(m_pt, ipt, p_pt)
                best_ref = -1
                best_ang = float("inf")
                best_dist = float("inf")
                if abs(tri_orient) > 1e-14:
                    t_a, t_b, t_c = (m_pt, ipt, p_pt) if tri_orient > 0.0 else (m_pt, p_pt, ipt)
                    for j in range(mp):
                        if j in (best_edge_k, (best_edge_k + 1) % mp):
                            continue
                        rj = pts_map[poly[j]]
                        # Check reflex vertex in CCW poly
                        if _orient2d(pts_map[poly[(j - 1) % mp]], rj, pts_map[poly[(j + 1) % mp]]) >= 1e-12:
                            continue
                        if (
                            _orient2d(t_a, t_b, rj) >= -1e-11
                            and _orient2d(t_b, t_c, rj) >= -1e-11
                            and _orient2d(t_c, t_a, rj) >= -1e-11
                        ):
                            dx = float(rj[0] - m_pt[0])
                            dy = float(rj[1] - m_pt[1])
                            ang = abs(math.atan2(dy, max(dx, 1e-15)))
                            d2 = dx * dx + dy * dy
                            if ang < best_ang - 1e-9 or (abs(ang - best_ang) <= 1e-9 and d2 < best_dist):
                                best_ang = ang
                                best_dist = d2
                                best_ref = j
                p_idx = best_ref if best_ref >= 0 else p_cand_idx

            # Verify visibility of chosen (m_idx, p_idx)
            if p_idx >= 0:
                p_vid = poly[p_idx]
                p_pt = pts_map[p_vid]
                if not _seg_clear(m_pt, p_pt, {m_vid, p_vid}, poly, rem_holes):
                    p_idx = -1

        # 2. Shortest mutually-visible pair fallback (guaranteed to find a clean bridge!)
        if p_idx < 0:
            best_pair = None
            best_d2 = float("inf")
            for hi_k in range(mh):
                hv = hole[hi_k]
                hp = pts_map[hv]
                h_prev = pts_map[hole[(hi_k - 1) % mh]]
                h_next = pts_map[hole[(hi_k + 1) % mh]]
                for pi_k in range(mp):
                    pv = poly[pi_k]
                    pp = pts_map[pv]
                    d2 = float((hp[0] - pp[0]) ** 2 + (hp[1] - pp[1]) ** 2)
                    if d2 >= best_d2 or d2 <= 1e-20:
                        continue
                    p_prev = pts_map[poly[(pi_k - 1) % mp]]
                    p_next = pts_map[poly[(pi_k + 1) % mp]]
                    if not _in_cone_ccw(p_prev, pp, p_next, hp):
                        continue
                    if not _in_cone_ccw(h_prev, hp, h_next, pp):
                        continue
                    if _seg_clear(hp, pp, {hv, pv}, poly, rem_holes):
                        best_d2 = d2
                        best_pair = (hi_k, pi_k)
            if best_pair is not None:
                m_idx, p_idx = best_pair

        if p_idx < 0:
            # Last resort: nearest vertex in poly
            p_idx = min(
                range(mp),
                key=lambda k: float((pts_map[poly[k]][0] - m_pt[0]) ** 2 + (pts_map[poly[k]][1] - m_pt[1]) ** 2),
            )

        # Splice hole into poly at (p_idx, m_idx): P -> M -> hole... -> M -> P
        poly = poly[: p_idx + 1] + hole[m_idx:] + hole[: m_idx + 1] + poly[p_idx:]

    return poly


def _ear_clip_general_ccw(poly_ids: list[int], pts_map: dict[int, np.ndarray]) -> list[tuple[int, int, int]]:
    """Ear-clipping triangulation supporting bridge-spliced polygons (duplicate bridge vertices)."""
    rem = list(poly_ids)
    # Strip consecutive duplicate vertices
    cleaned: list[int] = []
    for vid in rem:
        if not cleaned or cleaned[-1] != vid:
            cleaned.append(vid)
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1]:
        cleaned.pop()
    rem = cleaned
    if len(rem) < 3:
        return []

    tris: list[tuple[int, int, int]] = []
    guard = 0
    max_iter = len(rem) * len(rem) + 32
    while len(rem) > 3 and guard < max_iter:
        guard += 1
        m = len(rem)
        # First collapse any zero-area hairpin (A, B, A)
        hairpin = -1
        for i in range(m):
            if rem[(i - 1) % m] == rem[(i + 1) % m]:
                hairpin = i
                break
        if hairpin >= 0:
            rem.pop(hairpin)
            if len(rem) >= 2:
                prev_i = (hairpin - 1) % len(rem)
                if rem[prev_i] == rem[hairpin % len(rem)]:
                    rem.pop(hairpin % len(rem))
            continue

        best_ear = -1
        best_min_ang = -1.0
        # Only reflex (or coincident) vertices can ever lie inside a convex ear triangle!
        reflex_vids: list[int] = []
        seen_ref: set[int] = set()
        for j in range(m):
            ja = rem[(j - 1) % m]
            jb = rem[j]
            jc = rem[(j + 1) % m]
            if jb not in seen_ref and _orient2d(pts_map[ja], pts_map[jb], pts_map[jc]) <= 1e-12:
                seen_ref.add(jb)
                reflex_vids.append(jb)

        for i in range(m):
            ia = rem[(i - 1) % m]
            ib = rem[i]
            ic = rem[(i + 1) % m]
            if ia == ib or ib == ic or ia == ic:
                continue
            pa, pb, pc = pts_map[ia], pts_map[ib], pts_map[ic]
            area2 = _orient2d(pa, pb, pc)
            if area2 <= 1e-14:
                continue
            # Ensure no reflex polygon vertex lies inside or on the open diagonal of triangle (pa, pb, pc)
            inside = False
            for vid in reflex_vids:
                if vid in (ia, ib, ic):
                    continue
                p = pts_map[vid]
                if (
                    _orient2d(pa, pb, p) >= -1e-12
                    and _orient2d(pb, pc, p) >= -1e-12
                    and _orient2d(pc, pa, p) >= -1e-12
                ):
                    inside = True
                    break
            if inside:
                continue
            min_ang = _tri_min_angle(pa, pb, pc)
            if min_ang > best_min_ang:
                best_min_ang = min_ang
                best_ear = i

        if best_ear < 0:
            # Fallback: remove a collinear vertex or accept smallest positive ear
            dropped = False
            for i in range(m):
                ia, ib, ic = rem[(i - 1) % m], rem[i], rem[(i + 1) % m]
                if abs(_orient2d(pts_map[ia], pts_map[ib], pts_map[ic])) <= 1e-11:
                    rem.pop(i)
                    dropped = True
                    break
            if not dropped:
                for i in range(m):
                    ia, ib, ic = rem[(i - 1) % m], rem[i], rem[(i + 1) % m]
                    if ia != ib and ib != ic and ia != ic and _orient2d(pts_map[ia], pts_map[ib], pts_map[ic]) > 1e-14:
                        tris.append((ia, ib, ic))
                        rem.pop(i)
                        dropped = True
                        break
            if not dropped:
                break
        else:
            ia = rem[(best_ear - 1) % m]
            ib = rem[best_ear]
            ic = rem[(best_ear + 1) % m]
            tris.append((ia, ib, ic))
            rem.pop(best_ear)

    if len(rem) == 3 and len(set(rem)) == 3:
        if _orient2d(pts_map[rem[0]], pts_map[rem[1]], pts_map[rem[2]]) > 1e-14:
            tris.append((rem[0], rem[1], rem[2]))
    return tris


def _extract_grid_boundary_loops(
    kept_cells: set[tuple[int, int]],
    grid_vid: dict[tuple[int, int], int],
) -> list[list[int]]:
    """Extract oriented closed boundary loops of kept Cartesian grid cells (outer=CCW, cavity=CW)."""
    directed: set[tuple[int, int]] = set()
    for i, j in kept_cells:
        v00 = grid_vid[(i, j)]
        v10 = grid_vid[(i + 1, j)]
        v11 = grid_vid[(i + 1, j + 1)]
        v01 = grid_vid[(i, j + 1)]
        for a, b in ((v00, v10), (v10, v11), (v11, v01), (v01, v00)):
            if (b, a) in directed:
                directed.remove((b, a))
            else:
                directed.add((a, b))

    adj: dict[int, list[int]] = {}
    for a, b in directed:
        adj.setdefault(a, []).append(b)

    used: set[tuple[int, int]] = set()
    loops: list[list[int]] = []
    for start_a, start_b in sorted(directed):
        if (start_a, start_b) in used:
            continue
        loop = [start_a]
        cur_a, cur_b = start_a, start_b
        guard = 0
        max_steps = len(directed) + 4
        while guard < max_steps:
            guard += 1
            used.add((cur_a, cur_b))
            if cur_b == start_a:
                break
            loop.append(cur_b)
            nxts = [nb for nb in adj.get(cur_b, ()) if (cur_b, nb) not in used]
            if not nxts:
                loop = []
                break
            cur_a, cur_b = cur_b, nxts[0]
        if len(loop) >= 3 and cur_b == start_a:
            loops.append(loop)
    return loops


def _refine_corridor_triangles(
    tris: list[tuple[int, int, int]],
    verts_2d: list[np.ndarray],
    pts_map: dict[int, np.ndarray],
    constrained_edges: set[tuple[int, int]],
    outer_pts: np.ndarray,
    hole_pts_list: list[np.ndarray],
    max_edge_len: float,
    min_clearance: float,
    max_steiner: int = 160,
) -> list[tuple[int, int, int]]:
    """Split overly long/wide corridor triangles at safe interior centroids + Lawson Delaunay flips."""
    if not tris or max_edge_len <= 1e-12:
        return tris
    cur = list(tris)
    added = 0
    for _pass in range(6):
        if added >= max_steiner:
            break
        # Find worst oversized triangle
        best_ti = -1
        best_len = max_edge_len
        for ti, (a, b, c) in enumerate(cur):
            pa, pb, pc = pts_map[a], pts_map[b], pts_map[c]
            l_max = max(
                float(np.linalg.norm(pb - pa)),
                float(np.linalg.norm(pc - pb)),
                float(np.linalg.norm(pa - pc)),
            )
            if l_max <= best_len:
                continue
            cent = (pa + pb + pc) / 3.0
            # Verify centroid is safely inside outer and outside all holes/inner loops
            if not _point_in_polygon_2d(cent, outer_pts):
                continue
            if _min_dist_poly_to_poly(cent[None, :], outer_pts) < min_clearance:
                continue
            ok_h = True
            for hp in hole_pts_list:
                if _point_in_polygon_2d(cent, hp) or _min_dist_poly_to_poly(cent[None, :], hp) < min_clearance:
                    ok_h = False
                    break
            if not ok_h:
                continue
            # Ensure split creates 3 positive-area non-degenerate triangles
            if (
                _orient2d(pa, pb, cent) > 1e-12
                and _orient2d(pb, pc, cent) > 1e-12
                and _orient2d(pc, pa, cent) > 1e-12
            ):
                best_len = l_max
                best_ti = ti
        if best_ti < 0:
            break
        a, b, c = cur.pop(best_ti)
        cent = (pts_map[a] + pts_map[b] + pts_map[c]) / 3.0
        nv = len(verts_2d)
        verts_2d.append(cent.copy())
        pts_map[nv] = verts_2d[nv]
        cur.append((a, b, nv))
        cur.append((b, c, nv))
        cur.append((c, a, nv))
        added += 1
        cur = _lawson_delaunay_flips(cur, pts_map, constrained_edges, max_passes=12)
    return cur


def build_2d_multi_hole_quad_layout(
    outer_2d,
    holes_2d,
    ring_width_ratio: float = 0.35,
    target_edge_len: float | None = None,
) -> dict:
    """Build a clean human-style 2D quad-dominant layout for an arbitrary curved/polygonal outer
    outline with 0..N internal counterbore/slot holes, keeping ALL outer and hole vertices pinned.

    Architecture (Concentric Hole Collars + PCA-Aligned Cartesian Quad Core + Conformal Corridor):
      1. Generates a non-overlapping concentric 1-ring pure-quad collar around every hole.
      2. Aligns a regular 2D Cartesian quad grid to the outer outline's PCA principal axes,
         keeps strictly interior cells with manifold pinch removal, and gently smooths the grid
         boundary so it flows conformally around curves and holes.
      3. Decomposes the narrow remaining corridor(s) via Eberly mutually-visible hole splicing,
         Constrained Delaunay Lawson flips, optional Steiner refinement on oversized cells, and
         augmenting-path optimal triangle-to-quad pairing.

    Vertex ID contract:
      - ``0 .. len(outer_2d)-1``: exact original outer boundary vertices (in input order, pinned).
      - Consecutive blocks immediately following: exact original hole vertices (in input order, pinned).
      - Remaining vertices: concentric hole collar rings, interior grid vertices, and Steiner points.

    Returns:
        Dict with keys ``verts_2d``, ``quads``, ``tris``, ``hole_collar_rings``, ``all_faces``, ``stats``.
    """
    outer = np.asarray(outer_2d, dtype=np.float64).reshape(-1, 2)
    holes_raw = [np.asarray(h, dtype=np.float64).reshape(-1, 2) for h in (holes_2d or []) if len(h) >= 3]
    if len(outer) < 3:
        return {
            "verts_2d": [],
            "quads": [],
            "tris": [],
            "hole_collar_rings": [],
            "all_faces": [],
            "stats": {
                "num_verts": 0,
                "num_quads": 0,
                "num_tris": 0,
                "num_ngons": 0,
                "quad_rate": 0.0,
                "hole_count": 0,
                "collar_quads": 0,
                "grid_quads": 0,
                "corridor_quads": 0,
                "min_angle_deg": 0.0,
            },
        }

    # Preserve exact input vertex indexing: outer first, then holes in order.
    verts_2d: list[np.ndarray] = [p.copy() for p in outer]
    outer_vids_raw = list(range(len(outer)))
    if _signed_area_2d(outer) < 0.0:
        outer_ccw_vids = list(reversed(outer_vids_raw))
    else:
        outer_ccw_vids = list(outer_vids_raw)
    outer_ccw_pts = np.array([verts_2d[v] for v in outer_ccw_vids], dtype=np.float64)

    hole_cw_vids_list: list[list[int]] = []
    hole_cw_pts_list: list[np.ndarray] = []
    for h in holes_raw:
        start = len(verts_2d)
        for p in h:
            verts_2d.append(p.copy())
        h_vids = list(range(start, len(verts_2d)))
        if _signed_area_2d(h) > 0.0:
            h_cw = list(reversed(h_vids))
        else:
            h_cw = h_vids
        hole_cw_vids_list.append(h_cw)
        hole_cw_pts_list.append(np.array([verts_2d[v] for v in h_cw], dtype=np.float64))

    # 1. Concentric 1-ring pure-quad collar around every hole
    collar_quads: list[tuple[int, int, int, int]] = []
    hole_collar_rings: list[list[int]] = []
    active_inner_loops: list[list[int]] = []
    active_inner_pts: list[np.ndarray] = []

    if hole_cw_pts_list:
        ring_infos = compute_safe_ring_offset(
            outer_ccw_pts,
            hole_cw_pts_list,
            ring_width_ratio=float(ring_width_ratio),
            use_square_collar=False,
        )
        placed_rings: list[np.ndarray] = []
        for idx, info in enumerate(ring_infos):
            r2 = np.asarray(info["ring_2d"], dtype=np.float64).reshape(-1, 2)
            h_cw = hole_cw_vids_list[idx]
            # Validate collar ring stays strictly valid and disjoint from previous collars
            ring_ok = _ring_valid(r2, outer_ccw_pts, hole_cw_pts_list, idx)
            if ring_ok:
                for prev_r in placed_rings:
                    if (
                        _polygons_intersect_edges(r2, prev_r)
                        or _point_in_polygon_2d(r2[0], prev_r)
                        or _point_in_polygon_2d(prev_r[0], r2)
                    ):
                        ring_ok = False
                        break
            if ring_ok:
                r_start = len(verts_2d)
                for p in r2:
                    verts_2d.append(p.copy())
                r_vids = list(range(r_start, len(verts_2d)))
                nh = len(h_cw)
                for k in range(nh):
                    k1 = (k + 1) % nh
                    # Hole is CW -> face lies to the LEFT of (h[k] -> h[k1]); quad is CCW
                    collar_quads.append((h_cw[k], h_cw[k1], r_vids[k1], r_vids[k]))
                hole_collar_rings.append(r_vids)
                active_inner_loops.append(r_vids)
                active_inner_pts.append(r2)
                placed_rings.append(r2)
            else:
                # Fallback if hole is practically touching outer border: no offset collar
                hole_collar_rings.append(list(h_cw))
                active_inner_loops.append(list(h_cw))
                active_inner_pts.append(hole_cw_pts_list[idx])

    # 2. PCA-aligned Cartesian interior quad grid core
    center_2d = outer_ccw_pts.mean(axis=0)
    rel_o = outer_ccw_pts - center_2d[None, :]
    if len(rel_o) >= 3:
        _, _, vt2 = np.linalg.svd(rel_o, full_matrices=False)
        e1 = vt2[0] / max(float(np.linalg.norm(vt2[0])), 1e-12)
        e2 = np.array([-e1[1], e1[0]], dtype=np.float64)
    else:
        e1 = np.array([1.0, 0.0], dtype=np.float64)
        e2 = np.array([0.0, 1.0], dtype=np.float64)

    uv_o = np.column_stack([rel_o @ e1, rel_o @ e2])
    u_min, v_min = float(uv_o[:, 0].min()), float(uv_o[:, 1].min())
    u_max, v_max = float(uv_o[:, 0].max()), float(uv_o[:, 1].max())
    span_u = max(u_max - u_min, 1e-9)
    span_v = max(v_max - v_min, 1e-9)
    span = math.hypot(span_u, span_v)

    # Determine well-proportioned grid cell edge length `h`
    o_edge_lens = np.linalg.norm(np.roll(outer_ccw_pts, -1, axis=0) - outer_ccw_pts, axis=1)
    med_o_edge = float(np.median(o_edge_lens)) if len(o_edge_lens) else span / 14.0
    if target_edge_len is not None and float(target_edge_len) > 1e-9:
        h = float(target_edge_len)
    else:
        h_geom = max(min(span_u, span_v) / 8.5, span / 28.0)
        if span / 48.0 <= med_o_edge <= span / 5.0:
            h = 0.45 * med_o_edge + 0.55 * h_geom
        else:
            h = h_geom
        h = max(span / 36.0, min(h, min(span_u, span_v) / 2.8))

    # Keep grid size bounded for snappy execution
    nu = max(2, int(math.ceil(span_u / max(h, 1e-9))))
    nv = max(2, int(math.ceil(span_v / max(h, 1e-9))))
    if nu * nv > 1200:
        scale_g = math.sqrt((nu * nv) / 1200.0)
        h *= scale_g
        nu = max(2, int(math.ceil(span_u / h)))
        nv = max(2, int(math.ceil(span_v / h)))

    us = np.linspace(u_min, u_max, nu + 1)
    vs = np.linspace(v_min, v_max, nv + 1)
    hu = float(us[1] - us[0]) if nu > 0 else h
    hv = float(vs[1] - vs[0]) if nv > 0 else h
    h_cell = 0.5 * (hu + hv)
    margin_out = 0.34 * h_cell
    margin_hole = 0.34 * h_cell

    # Vectorized grid point generation & fast batch inside/clearance evaluation
    uu, vv = np.meshgrid(us, vs, indexing="ij")
    grid_pts = center_2d[None, None, :] + uu[:, :, None] * e1[None, None, :] + vv[:, :, None] * e2[None, None, :]

    def _batch_in_poly(pts_flat: np.ndarray, poly: np.ndarray) -> np.ndarray:
        x = pts_flat[:, 0]
        y = pts_flat[:, 1]
        inside = np.zeros(len(pts_flat), dtype=bool)
        n_p = len(poly)
        j = n_p - 1
        for i_p in range(n_p):
            xi, yi = float(poly[i_p, 0]), float(poly[i_p, 1])
            xj, yj = float(poly[j, 0]), float(poly[j, 1])
            cond = ((yi > y) != (yj > y)) & (x < (xj - xi) * (y - yi) / (yj - yi + 1e-30) + xi)
            inside ^= cond
            j = i_p
        return inside

    def _batch_min_dist(pts_flat: np.ndarray, poly: np.ndarray) -> np.ndarray:
        px = pts_flat[:, 0]
        py = pts_flat[:, 1]
        best_d2 = np.full(len(pts_flat), float("inf"), dtype=np.float64)
        n_p = len(poly)
        for i_p in range(n_p):
            j_p = (i_p + 1) % n_p
            d2 = _point_to_segment_dist_sq(
                px, py, float(poly[i_p, 0]), float(poly[i_p, 1]), float(poly[j_p, 0]), float(poly[j_p, 1])
            )
            np.minimum(best_d2, d2, out=best_d2)
        return np.sqrt(np.maximum(best_d2, 0.0))

    def _batch_safe(pts_flat: np.ndarray, m_out: float, m_hole: float) -> np.ndarray:
        ok = _batch_in_poly(pts_flat, outer_ccw_pts)
        if not np.any(ok):
            return ok
        idx_ok = np.flatnonzero(ok)
        d_out = _batch_min_dist(pts_flat[idx_ok], outer_ccw_pts)
        ok[idx_ok] = d_out >= m_out
        for hp in active_inner_pts:
            idx_ok = np.flatnonzero(ok)
            if not len(idx_ok):
                break
            in_h = _batch_in_poly(pts_flat[idx_ok], hp)
            d_h = _batch_min_dist(pts_flat[idx_ok], hp)
            ok[idx_ok] = (~in_h) & (d_h >= m_hole)
        return ok

    def _pt_safe(pt: np.ndarray, m_out: float, m_hole: float) -> bool:
        if not _point_in_polygon_2d(pt, outer_ccw_pts):
            return False
        if _min_dist_poly_to_poly(pt[None, :], outer_ccw_pts) < m_out:
            return False
        for hp in active_inner_pts:
            if _point_in_polygon_2d(pt, hp) or _min_dist_poly_to_poly(pt[None, :], hp) < m_hole:
                return False
        return True

    valid_v = _batch_safe(grid_pts.reshape(-1, 2), margin_out, margin_hole).reshape(nu + 1, nv + 1)
    cell_centers = 0.25 * (grid_pts[:-1, :-1] + grid_pts[1:, :-1] + grid_pts[1:, 1:] + grid_pts[:-1, 1:])
    valid_c = _batch_safe(cell_centers.reshape(-1, 2), margin_out * 0.85, margin_hole * 0.85).reshape(nu, nv)
    cand_mask = valid_c & valid_v[:-1, :-1] & valid_v[1:, :-1] & valid_v[1:, 1:] & valid_v[:-1, 1:]

    kept_cells: set[tuple[int, int]] = set()
    for i, j in np.argwhere(cand_mask):
        ii, jj = int(i), int(j)
        cell_poly = np.array(
            [grid_pts[ii, jj], grid_pts[ii + 1, jj], grid_pts[ii + 1, jj + 1], grid_pts[ii, jj + 1]],
            dtype=np.float64,
        )
        if not _polygons_intersect_edges(cell_poly, outer_ccw_pts) and not any(
            _polygons_intersect_edges(cell_poly, hp) for hp in active_inner_pts
        ):
            kept_cells.add((ii, jj))

    # Remove diagonal checkerboard pinch vertices so every grid island boundary is strictly manifold!
    for _ in range(16):
        pinches: list[tuple[int, int]] = []
        for i in range(1, nu):
            for j in range(1, nv):
                c00 = (i - 1, j - 1) in kept_cells
                c10 = (i, j - 1) in kept_cells
                c01 = (i - 1, j) in kept_cells
                c11 = (i, j) in kept_cells
                if c00 and c11 and not c10 and not c01:
                    pinches.append((i, j))
                elif c10 and c01 and not c00 and not c11:
                    pinches.append((i - 1, j))
        if not pinches:
            break
        for cell in pinches:
            kept_cells.discard(cell)

    grid_quads: list[tuple[int, int, int, int]] = []
    grid_outer_cw_loops: list[list[int]] = []
    grid_cavity_ccw_loops: list[list[int]] = []

    if kept_cells:
        # Allocate vertex IDs for all used grid corners
        grid_vid: dict[tuple[int, int], int] = {}
        for i, j in sorted(kept_cells):
            for corner in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)):
                if corner not in grid_vid:
                    grid_vid[corner] = len(verts_2d)
                    verts_2d.append(grid_pts[corner[0], corner[1]].copy())
            grid_quads.append(
                (
                    grid_vid[(i, j)],
                    grid_vid[(i + 1, j)],
                    grid_vid[(i + 1, j + 1)],
                    grid_vid[(i, j + 1)],
                )
            )

        # Extract grid island boundaries (island outer = CCW, island cavity = CW)
        g_loops = _extract_grid_boundary_loops(kept_cells, grid_vid)

        # Gentle conformal Laplacian smoothing on grid boundary vertices so staircase curves smoothly!
        vert_to_gquads: dict[int, list[tuple[int, int, int, int]]] = {}
        for gq in grid_quads:
            for v in gq:
                vert_to_gquads.setdefault(v, []).append(gq)

        for _smooth_it in range(2):
            for gl in g_loops:
                m_gl = len(gl)
                if m_gl < 4:
                    continue
                new_positions: dict[int, np.ndarray] = {}
                for k in range(m_gl):
                    vc = gl[k]
                    vp = gl[(k - 1) % m_gl]
                    vn = gl[(k + 1) % m_gl]
                    cand = 0.55 * verts_2d[vc] + 0.225 * (verts_2d[vp] + verts_2d[vn])
                    if not _pt_safe(cand, margin_out * 0.55, margin_hole * 0.55):
                        continue
                    # Verify all incident grid quads remain strictly convex & well-shaped
                    old_p = verts_2d[vc]
                    verts_2d[vc] = cand
                    ok_q = True
                    for gq in vert_to_gquads.get(vc, ()):
                        q4 = np.array([verts_2d[x] for x in gq], dtype=np.float64)
                        if not _is_good_quad_2d(q4, min_angle_deg=38.0, max_angle_deg=142.0):
                            ok_q = False
                            break
                    verts_2d[vc] = old_p
                    if ok_q:
                        new_positions[vc] = cand
                for vc, cp in new_positions.items():
                    verts_2d[vc] = cp

        # Orient loops for the CORRIDOR domain (complement of grid islands):
        # - Grid island outer (CCW, area > 0) -> reversed to CW hole for corridor!
        # - Grid island cavity (CW, area < 0) -> reversed to CCW outer boundary for interior cavity corridor!
        for gl in g_loops:
            gl_pts = np.array([verts_2d[v] for v in gl], dtype=np.float64)
            area = _signed_area_2d(gl_pts)
            if area > 1e-14:
                grid_outer_cw_loops.append(list(reversed(gl)))
            elif area < -1e-14:
                grid_cavity_ccw_loops.append(list(reversed(gl)))

    # 3. Decompose corridor domain into independent (ccw_outer, [cw_holes]) pockets
    pts_map: dict[int, np.ndarray] = {i: verts_2d[i] for i in range(len(verts_2d))}
    corridor_outers: list[list[int]] = [outer_ccw_vids] + grid_cavity_ccw_loops
    corridor_outer_pts: list[np.ndarray] = [
        np.array([pts_map[v] for v in lp], dtype=np.float64) for lp in corridor_outers
    ]
    corridor_outer_areas = [abs(_signed_area_2d(p)) for p in corridor_outer_pts]

    corridor_cw_holes: list[list[int]] = list(active_inner_loops) + list(grid_outer_cw_loops)
    pocket_holes: list[list[list[int]]] = [[] for _ in corridor_outers]

    for h_lp in corridor_cw_holes:
        h_pt = pts_map[h_lp[0]]
        # Assign to smallest-area enclosing corridor outer loop
        best_oi = 0
        best_area = float("inf")
        for oi, (o_pts, o_area) in enumerate(zip(corridor_outer_pts, corridor_outer_areas)):
            if o_area < best_area and _point_in_polygon_2d(h_pt, o_pts):
                best_area = o_area
                best_oi = oi
        pocket_holes[best_oi].append(h_lp)

    # 4. Mesh each corridor pocket: Eberly splice -> ear-clip -> Lawson CDT -> Steiner refine -> optimal quad pairing
    corridor_quads: list[tuple[int, int, int, int]] = []
    corridor_tris: list[tuple[int, int, int]] = []

    for oi, o_loop in enumerate(corridor_outers):
        h_loops = pocket_holes[oi]
        o_pts = corridor_outer_pts[oi]
        h_pts_list = [np.array([pts_map[v] for v in hl], dtype=np.float64) for hl in h_loops]

        # Record true boundary edges as constrained edges for Lawson flips
        constrained: set[tuple[int, int]] = set()
        mo = len(o_loop)
        for k in range(mo):
            u, v = o_loop[k], o_loop[(k + 1) % mo]
            constrained.add((u, v) if u <= v else (v, u))
        for hl in h_loops:
            mh = len(hl)
            for k in range(mh):
                u, v = hl[k], hl[(k + 1) % mh]
                constrained.add((u, v) if u <= v else (v, u))

        spliced = _splice_holes_eberly(o_loop, h_loops, pts_map)
        p_tris = _ear_clip_general_ccw(spliced, pts_map)
        if not p_tris:
            continue
        p_tris = _lawson_delaunay_flips(p_tris, pts_map, constrained, max_passes=24)
        # Refine any overly long triangles in narrow curved pockets where no grid cell fit
        p_tris = _refine_corridor_triangles(
            p_tris,
            verts_2d,
            pts_map,
            constrained,
            o_pts,
            h_pts_list,
            max_edge_len=h_cell * 2.15,
            min_clearance=h_cell * 0.28,
            max_steiner=120,
        )
        p_quads, p_rem_tris = _pair_tris_to_quads_opt(
            p_tris,
            pts_map,
            min_angle_deg=24.0,
            max_angle_deg=156.0,
            relax_min_angle_deg=15.0,
            relax_max_angle_deg=174.0,
        )
        corridor_quads.extend(p_quads)
        corridor_tris.extend(p_rem_tris)

    all_quads = list(collar_quads) + list(grid_quads) + list(corridor_quads)
    all_tris = list(corridor_tris)
    all_faces = list(all_quads) + list(all_tris)

    # Measure minimum interior angle across output faces
    min_ang_rad = math.pi
    for q in all_quads:
        p0, p1, p2, p3 = verts_2d[q[0]], verts_2d[q[1]], verts_2d[q[2]], verts_2d[q[3]]
        min_ang_rad = min(min_ang_rad, _tri_min_angle(p0, p1, p2), _tri_min_angle(p0, p2, p3))
    for t in all_tris:
        min_ang_rad = min(min_ang_rad, _tri_min_angle(verts_2d[t[0]], verts_2d[t[1]], verts_2d[t[2]]))
    min_ang_deg = math.degrees(min_ang_rad) if all_faces else 0.0

    total_faces = len(all_faces)
    quad_rate = len(all_quads) / float(total_faces) if total_faces else 0.0

    return {
        "verts_2d": [[float(p[0]), float(p[1])] for p in verts_2d],
        "quads": all_quads,
        "tris": all_tris,
        "hole_collar_rings": hole_collar_rings,
        "all_faces": all_faces,
        "stats": {
            "num_verts": len(verts_2d),
            "num_quads": len(all_quads),
            "num_tris": len(all_tris),
            "num_ngons": 0,
            "quad_rate": round(quad_rate, 4),
            "hole_count": len(hole_cw_vids_list),
            "collar_quads": len(collar_quads),
            "grid_quads": len(grid_quads),
            "corridor_quads": len(corridor_quads),
            "min_angle_deg": round(min_ang_deg, 2),
        },
    }


# ---------------------------------------------------------------------------
# Wave B1 / v3: Pure-numpy concentric polar-to-quad dome step-down helpers
# ---------------------------------------------------------------------------


def _interp_unwrapped_angle(angs: np.ndarray, frac_idx: float) -> float:
    """Linearly interpolate a monotonically increasing unwrapped angle array at fractional index."""
    n = len(angs)
    # Wrap frac_idx into [0, n)
    f = float(frac_idx) % float(n)
    i0 = int(math.floor(f)) % n
    t = f - math.floor(f)
    if i0 + 1 < n:
        return float(angs[i0] * (1.0 - t) + angs[i0 + 1] * t)
    return float(angs[n - 1] * (1.0 - t) + (angs[0] + 2.0 * math.pi) * t)


def _emit_4to2_polar_step_2d(
    verts_2d: list[np.ndarray],
    cur_ring: list[int],
    center: np.ndarray,
    r_in: float,
    r_out_cur: float,
) -> tuple[list[int], list[tuple[int, ...]]]:
    """Step a closed CCW circular ring inward using symmetric 4-to-2 ([3-to-1 + 1-to-1]) all-quad diamonds.

    Guarantees 100% pure quads, uniform angular spacing on the inner ring, and max interior valence <= 5
    (zero valence-6 star poles).
    """
    n_cur = len(cur_ring)
    pts_cur = np.array([verts_2d[v] for v in cur_ring], dtype=np.float64)
    rel = pts_cur - center[None, :]
    raw_angs = np.arctan2(rel[:, 1], rel[:, 0])
    # Unwrap monotonically CCW starting at raw_angs[0]
    angs = np.empty(n_cur, dtype=np.float64)
    angs[0] = raw_angs[0]
    for k in range(1, n_cur):
        da = raw_angs[k] - raw_angs[k - 1]
        while da <= -math.pi:
            da += 2.0 * math.pi
        while da > math.pi:
            da -= 2.0 * math.pi
        angs[k] = angs[k - 1] + da

    k_tiles = n_cur // 4
    rem = n_cur % 4
    r_mid = 0.54 * float(r_out_cur) + 0.46 * float(r_in)

    # Plan inner vertex positions: 2 per 4-to-2 tile + 1 per remainder edge
    inner_ang_specs: list[float] = []
    tile_spans: list[tuple[int, int, str]] = []  # (outer_start, inner_start, kind)
    o_idx = 0
    i_idx = 0
    for _ in range(k_tiles):
        tile_spans.append((o_idx, i_idx, "4to2"))
        inner_ang_specs.append(_interp_unwrapped_angle(angs, o_idx + 0.5))
        inner_ang_specs.append(_interp_unwrapped_angle(angs, o_idx + 2.5))
        o_idx += 4
        i_idx += 2
    for _ in range(rem):
        tile_spans.append((o_idx, i_idx, "1to1"))
        inner_ang_specs.append(_interp_unwrapped_angle(angs, o_idx + 0.5))
        o_idx += 1
        i_idx += 1

    n_in = len(inner_ang_specs)
    next_ring: list[int] = []
    for ang in inner_ang_specs:
        pt = center + np.array([math.cos(ang), math.sin(ang)], dtype=np.float64) * float(r_in)
        next_ring.append(len(verts_2d))
        verts_2d.append(pt)

    faces: list[tuple[int, ...]] = []
    for o_s, i_s, kind in tile_spans:
        if kind == "4to2":
            o0 = cur_ring[o_s % n_cur]
            o1 = cur_ring[(o_s + 1) % n_cur]
            o2 = cur_ring[(o_s + 2) % n_cur]
            o3 = cur_ring[(o_s + 3) % n_cur]
            o4 = cur_ring[(o_s + 4) % n_cur]
            i0 = next_ring[i_s % n_in]
            i1 = next_ring[(i_s + 1) % n_in]
            i2 = next_ring[(i_s + 2) % n_in]

            a_m1 = _interp_unwrapped_angle(angs, o_s + 1.0)
            a_m2 = _interp_unwrapped_angle(angs, o_s + 2.0)
            m1 = len(verts_2d)
            verts_2d.append(center + np.array([math.cos(a_m1), math.sin(a_m1)], dtype=np.float64) * r_mid)
            m2 = len(verts_2d)
            verts_2d.append(center + np.array([math.cos(a_m2), math.sin(a_m2)], dtype=np.float64) * r_mid)

            faces.append((o0, o1, m1, i0))
            faces.append((o1, o2, m2, m1))
            faces.append((o2, o3, i1, m2))
            faces.append((i0, m1, m2, i1))
            faces.append((o3, o4, i2, i1))
        else:
            o0 = cur_ring[o_s % n_cur]
            o1 = cur_ring[(o_s + 1) % n_cur]
            i0 = next_ring[i_s % n_in]
            i1 = next_ring[(i_s + 1) % n_in]
            faces.append((o0, o1, i1, i0))

    return next_ring, faces


def build_concentric_polar_cap_2d(
    outer_2d,
    inner_loop_2d=None,
    min_inner_segs: int = 8,
    collar_ratio: float = 0.22,
    max_step_levels: int = 4,
    extra_mid_rings: int = 0,
) -> dict:
    """Build clean human-SubD concentric polar-to-quad diamond step-down topology in 2D (pure-numpy).

    Supports both solid circular/domed caps (`inner_loop_2d=None`, e.g., 32 -> 16 -> 8 -> 2x2 center quads)
    and annular/recessed caps (`inner_loop_2d` CW cross/hex/circular slot framed by a clean 1-ring quad collar).

    Returns:
        Dict with ``verts_2d``, ``faces``, ``ring_loops``, ``collar_loop``, ``step_downs``,
        ``quad_rate``, and ``radial_uniformity``.
    """
    outer = np.asarray(outer_2d, dtype=np.float64).reshape(-1, 2)
    n_out = len(outer)
    if n_out < 6:
        raise ValueError("outer_2d must have at least 6 vertices")

    center = outer.mean(axis=0)
    radii_out = np.linalg.norm(outer - center[None, :], axis=1)
    r_out = float(radii_out.mean())
    if r_out <= 1e-12:
        raise ValueError("outer_2d has degenerate zero radius")

    verts_2d: list[np.ndarray] = [p.copy() for p in outer]
    faces: list[tuple[int, ...]] = []
    cur_ring = list(range(n_out))
    ring_loops: list[list[int]] = [list(cur_ring)]
    collar_loop: list[int] = []
    step_downs = 0

    if inner_loop_2d is None:
        # Solid concentric cap: compute number of 2:1 step-down levels so radial spacing is uniform
        target_min = max(6, int(min_inner_segs))
        n_sim = n_out
        planned_levels = 0
        while n_sim > target_min and planned_levels < int(max_step_levels):
            next_n = (n_sim // 4) * 2 + (n_sim % 4)
            if next_n >= n_sim or next_n < 6:
                break
            n_sim = next_n
            planned_levels += 1

        r_cur = r_out
        r_innermost = r_out * (0.24 if n_sim >= 8 else 0.28)
        n_ex = max(0, int(extra_mid_rings))
        n_pre = n_ex // 2
        n_post = n_ex - n_pre
        sched = ["quad"] * n_pre + ["step"] * planned_levels + ["quad"] * n_post
        total_steps = len(sched)
        for lvl, kind in enumerate(sched):
            frac = float(lvl + 1) / float(max(total_steps, 1))
            r_next = r_out * (1.0 - frac) + r_innermost * frac
            if kind == "step":
                next_ring, step_faces = _emit_4to2_polar_step_2d(verts_2d, cur_ring, center, r_next, r_cur)
                step_downs += 1
            else:
                next_ring = []
                for vid in cur_ring:
                    dv = verts_2d[vid] - center
                    dl = max(float(np.linalg.norm(dv)), 1e-12)
                    next_ring.append(len(verts_2d))
                    verts_2d.append(center + (dv / dl) * r_next)
                nc_r = len(cur_ring)
                step_faces = [
                    (cur_ring[k], cur_ring[(k + 1) % nc_r], next_ring[(k + 1) % nc_r], next_ring[k])
                    for k in range(nc_r)
                ]
            faces.extend(step_faces)
            cur_ring = next_ring
            ring_loops.append(list(cur_ring))
            r_cur = r_next

        # Fill final small concentric ring cleanly with 100% quads when even
        m = len(cur_ring)
        if m == 8:
            c_id = len(verts_2d)
            verts_2d.append(center.copy())
            for k in range(0, 8, 2):
                faces.append((c_id, cur_ring[k], cur_ring[(k + 1) % 8], cur_ring[(k + 2) % 8]))
        elif m == 6:
            faces.append((cur_ring[5], cur_ring[0], cur_ring[1], cur_ring[2]))
            faces.append((cur_ring[2], cur_ring[3], cur_ring[4], cur_ring[5]))
        elif m == 4:
            faces.append((cur_ring[0], cur_ring[1], cur_ring[2], cur_ring[3]))
        elif m >= 5:
            for k in range((m - 2) // 2):
                faces.append((cur_ring[m - 1 - k], cur_ring[k], cur_ring[k + 1], cur_ring[m - 2 - k]))
            if m % 2 == 1:
                k = (m - 3) // 2
                faces.append((cur_ring[k + 1], cur_ring[k + 2], cur_ring[k + 3]))
    else:
        inner = np.asarray(inner_loop_2d, dtype=np.float64).reshape(-1, 2)
        m_in = len(inner)
        if m_in < 3:
            raise ValueError("inner_loop_2d must have at least 3 vertices")
        # Append inner boundary loop vertices at indices [n_out .. n_out + m_in - 1]
        inner_ids = list(range(n_out, n_out + m_in))
        for p in inner:
            verts_2d.append(p.copy())

        # Ensure CW orientation for outward collar offset computation
        inner_cw = inner if _signed_area_2d(inner) < 0.0 else inner[::-1].copy()
        inner_ids_cw = inner_ids if _signed_area_2d(inner) < 0.0 else list(reversed(inner_ids))

        r_in_max = float(np.linalg.norm(inner_cw - center[None, :], axis=1).max())
        gap = max(r_out - r_in_max, 1e-6)
        w_try = min(gap * float(collar_ratio), max(r_in_max * 0.35, gap * 0.12))
        collar_2d = None
        for _ in range(14):
            cand = _offset_cw_hole_outward(inner_cw, w_try, miter_limit=1.75)
            if (
                _signed_area_2d(cand) < -1e-12
                and not _polygon_self_intersects(cand)
                and not _polygons_intersect_edges(cand, outer)
                and all(_point_in_polygon_2d(pt, outer) for pt in cand)
            ):
                collar_2d = cand
                break
            w_try *= 0.65
        if collar_2d is None:
            w_try = max(gap * 0.05, 1e-6)
            collar_2d = _offset_cw_hole_outward(inner_cw, w_try, miter_limit=1.5)

        collar_ids_cw: list[int] = []
        for p in collar_2d:
            collar_ids_cw.append(len(verts_2d))
            verts_2d.append(p.copy())
        collar_loop = list(collar_ids_cw)

        # Clean 1-ring quad collar framing the recessed slot (strictly CCW)
        for k in range(m_in):
            k1 = (k + 1) % m_in
            faces.append((inner_ids_cw[k], inner_ids_cw[k1], collar_ids_cw[k1], collar_ids_cw[k]))

        r_col_max = float(np.linalg.norm(collar_2d - center[None, :], axis=1).max())
        rem_gap = max(r_out - r_col_max, 1e-6)

        # Plan concentric step-down rings between outer rim and slot collar
        n_sim = n_out
        min_ring_target = max(int(min_inner_segs), m_in)
        planned_levels = 0
        while n_sim >= min_ring_target + 4 and planned_levels < int(max_step_levels):
            next_n = (n_sim // 4) * 2 + (n_sim % 4)
            if next_n < min_ring_target or next_n >= n_sim:
                break
            # Require enough radial gap for clean isotropic step-down rings
            if rem_gap / float(planned_levels + 2) < 0.04 * r_out:
                break
            n_sim = next_n
            planned_levels += 1

        r_cur = r_out
        n_ex = max(0, int(extra_mid_rings))
        n_pre = n_ex // 2
        n_post = n_ex - n_pre
        sched = ["quad"] * n_pre + ["step"] * planned_levels + ["quad"] * n_post
        total_steps = len(sched)
        for lvl, kind in enumerate(sched):
            if n_ex > 0 and total_steps >= 2:
                frac = float(lvl + 1) / float(total_steps)
                r_end = r_col_max + 0.10 * rem_gap
                r_next = r_out * (1.0 - frac) + r_end * frac
            else:
                frac = float(lvl + 1) / float(total_steps + 1)
                r_next = r_out * (1.0 - frac) + (r_col_max + 0.25 * rem_gap / float(total_steps + 1)) * frac
            if r_next <= r_col_max + 0.04 * rem_gap:
                break
            if kind == "step":
                next_ring, step_faces = _emit_4to2_polar_step_2d(verts_2d, cur_ring, center, r_next, r_cur)
                step_downs += 1
            else:
                next_ring = []
                for vid in cur_ring:
                    dv = verts_2d[vid] - center
                    dl = max(float(np.linalg.norm(dv)), 1e-12)
                    next_ring.append(len(verts_2d))
                    verts_2d.append(center + (dv / dl) * r_next)
                nc_r = len(cur_ring)
                step_faces = [
                    (cur_ring[k], cur_ring[(k + 1) % nc_r], next_ring[(k + 1) % nc_r], next_ring[k])
                    for k in range(nc_r)
                ]
            faces.extend(step_faces)
            cur_ring = next_ring
            ring_loops.append(list(cur_ring))
            r_cur = r_next

        # If radial gap is still wide and no step-downs occurred, add 1 clean concentric mid-ring
        if step_downs == 0 and rem_gap > 0.35 * r_out:
            r_mid_ring = 0.5 * (r_cur + r_col_max)
            mid_ring: list[int] = []
            for vid in cur_ring:
                dv = verts_2d[vid] - center
                dl = max(float(np.linalg.norm(dv)), 1e-12)
                mid_ring.append(len(verts_2d))
                verts_2d.append(center + (dv / dl) * r_mid_ring)
            nc = len(cur_ring)
            for k in range(nc):
                k1 = (k + 1) % nc
                faces.append((cur_ring[k], cur_ring[k1], mid_ring[k1], mid_ring[k]))
            cur_ring = mid_ring
            ring_loops.append(list(cur_ring))

        # Bridge innermost concentric ring (CCW) to collar (converted to CCW) monotonically by angle
        col_ccw = list(reversed(collar_ids_cw))
        no = len(cur_ring)
        nc = len(col_ccw)
        ang_o = np.array([math.atan2(verts_2d[v][1] - center[1], verts_2d[v][0] - center[0]) for v in cur_ring])
        ang_c = np.array([math.atan2(verts_2d[v][1] - center[1], verts_2d[v][0] - center[0]) for v in col_ccw])

        # Find cyclic shift of col_ccw that minimizes angular offset to cur_ring[0]
        def _ang_diff(a: float, b: float) -> float:
            d = (a - b + math.pi) % (2.0 * math.pi) - math.pi
            return abs(d)

        best_shift = min(range(nc), key=lambda s: _ang_diff(float(ang_c[s]), float(ang_o[0])))
        col_ccw = col_ccw[best_shift:] + col_ccw[:best_shift]

        if no == nc:
            for k in range(no):
                k1 = (k + 1) % no
                faces.append((cur_ring[k], cur_ring[k1], col_ccw[k1], col_ccw[k]))
        else:
            # Partition `no` outer edges evenly across `nc` collar edges
            if no > nc:
                anchors = [int(round(k * no / nc)) % no for k in range(nc)]
                for k in range(nc):
                    i0, i1 = anchors[k], anchors[(k + 1) % nc]
                    chain = [cur_ring[i0]]
                    idx = i0
                    while idx != i1:
                        idx = (idx + 1) % no
                        chain.append(cur_ring[idx])
                    c0, c1 = col_ccw[k], col_ccw[(k + 1) % nc]
                    n_e = len(chain) - 1
                    if n_e == 1:
                        faces.append((chain[0], chain[1], c1, c0))
                    elif n_e == 2:
                        faces.append((chain[0], chain[1], c1, c0))
                        faces.append((chain[1], chain[2], c1))
                    elif n_e == 3:
                        p0, p1, p2, p3 = verts_2d[chain[0]], verts_2d[chain[1]], verts_2d[chain[2]], verts_2d[chain[3]]
                        pc0, pc1 = verts_2d[c0], verts_2d[c1]
                        m1 = len(verts_2d)
                        verts_2d.append(0.55 * p1 + 0.45 * (0.68 * pc0 + 0.32 * pc1))
                        m2 = len(verts_2d)
                        verts_2d.append(0.55 * p2 + 0.45 * (0.32 * pc0 + 0.68 * pc1))
                        faces.append((chain[0], chain[1], m1, c0))
                        faces.append((chain[1], chain[2], m2, m1))
                        faces.append((chain[2], chain[3], c1, m2))
                        faces.append((c0, m1, m2, c1))
                    else:
                        mid = n_e // 2
                        for j in range(mid):
                            faces.append((chain[j], chain[j + 1], c0))
                        faces.append((chain[mid], c1, c0))
                        for j in range(mid, n_e):
                            faces.append((chain[j], chain[j + 1], c1))
            else:
                anchors = [int(round(k * nc / no)) % nc for k in range(no)]
                for k in range(no):
                    j0, j1 = anchors[k], anchors[(k + 1) % no]
                    chain = [col_ccw[j0]]
                    idx = j0
                    while idx != j1:
                        idx = (idx + 1) % nc
                        chain.append(col_ccw[idx])
                    o0, o1 = cur_ring[k], cur_ring[(k + 1) % no]
                    n_e = len(chain) - 1
                    if n_e == 1:
                        faces.append((o0, o1, chain[1], chain[0]))
                    elif n_e == 2:
                        faces.append((o0, o1, chain[1], chain[0]))
                        faces.append((o1, chain[2], chain[1]))
                    else:
                        mid = n_e // 2
                        for j in range(mid):
                            faces.append((o0, chain[j + 1], chain[j]))
                        faces.append((o0, o1, chain[mid]))
                        for j in range(mid, n_e):
                            faces.append((o1, chain[j + 1], chain[j]))

    # Compute radial ring uniformity (1.0 - mean radial CV across concentric rings)
    ring_cvs: list[float] = []
    for rl in ring_loops:
        if len(rl) >= 4:
            rs = np.array([float(np.linalg.norm(verts_2d[v] - center)) for v in rl], dtype=np.float64)
            rm = float(rs.mean())
            if rm > 1e-12:
                ring_cvs.append(float(rs.std() / rm))
    radial_uniformity = max(0.0, 1.0 - (float(np.mean(ring_cvs)) if ring_cvs else 0.0))
    n_quads = sum(1 for f in faces if len(f) == 4)
    quad_rate = float(n_quads) / max(len(faces), 1)
    return {
        "verts_2d": verts_2d,
        "faces": faces,
        "ring_loops": ring_loops,
        "collar_loop": collar_loop,
        "step_downs": step_downs,
        "quad_rate": round(quad_rate, 6),
        "radial_uniformity": round(radial_uniformity, 6),
    }


def _build_slotted_dome_half_2d(
    arc_2d: np.ndarray,
    slot_2d: np.ndarray,
    center_2d: np.ndarray,
    n_rings: int = 4,
    smooth_iters: int = 6,
) -> dict | None:
    """Build a clean concentric-arc + 1-ring-slot-collar quad mesh for a slotted/notched dome half (pure-numpy).

    Inputs:
        arc_2d: (Na, 2) CCW outer circular arc boundary vertices (indices 0..Na-1).
        slot_2d: (Ns, 2) CCW slot/cross-notch boundary vertices from arc[-1] back to arc[0] (indices Na..Na+Ns-1).
        center_2d: (2,) fitted rotational dome center in 2D.
        n_rings: Number of concentric layers between slot border and outer circular arc (>= 3).

    Returns:
        Dict with ``verts_2d``, ``faces``, ``quad_rate`` or None if geometry is invalid.
    """
    arc = np.asarray(arc_2d, dtype=np.float64).reshape(-1, 2)
    slot = np.asarray(slot_2d, dtype=np.float64).reshape(-1, 2)
    na, ns = len(arc), len(slot)
    k_side = max(3, min(int(n_rings), (na - 6) // 2))
    if na < 2 * k_side + 4 or ns < 2:
        return None

    # Full CCW boundary polygon for containment/orientation checks
    full_poly = np.vstack([arc, slot])
    if _signed_area_2d(full_poly) <= 1e-12:
        return None

    # Boundary vertex indices match [0..na-1] for arc and [na..na+ns-1] for slot
    verts_2d: list[np.ndarray] = [p.copy() for p in arc] + [p.copy() for p in slot]

    # Top curved rim T (left -> right): arc[k_side .. na - 1 - k_side]
    top_ids = list(range(k_side, na - k_side))
    # Bottom slot border B (left -> right): [arc[0], slot[ns-1], ..., slot[0], arc[na-1]]
    bot_ids = [0] + [na + (ns - 1 - j) for j in range(ns)] + [na - 1]
    # Left & right side chains climbing from slot corners up the circular arc (k_side edges each)
    left_ids = list(range(0, k_side + 1))
    right_ids = [na - 1 - r for r in range(0, k_side + 1)]

    nt = len(top_ids)
    nb = len(bot_ids)
    # Parameterize top and bottom by cumulative arc length in [0, 1]
    def _cum_s(ids: list[int]) -> np.ndarray:
        p = np.array([verts_2d[i] for i in ids], dtype=np.float64)
        ds = np.linalg.norm(np.diff(p, axis=0), axis=1)
        s = np.concatenate([[0.0], np.cumsum(ds)])
        tot = float(s[-1]) if len(s) and s[-1] > 1e-12 else 1.0
        return s / tot

    def _sample_chain(ids: list[int], s_arr: np.ndarray, t: float) -> np.ndarray:
        t = max(0.0, min(1.0, float(t)))
        idx = int(np.searchsorted(s_arr, t, side="right")) - 1
        idx = max(0, min(len(ids) - 2, idx))
        d = max(float(s_arr[idx + 1] - s_arr[idx]), 1e-12)
        u = (t - float(s_arr[idx])) / d
        return verts_2d[ids[idx]] * (1.0 - u) + verts_2d[ids[idx + 1]] * u

    s_top = _cum_s(top_ids)
    s_bot = _cum_s(bot_ids)
    r_arc = float(np.mean(np.linalg.norm(arc - center_2d[None, :], axis=1)))

    # Precompute inward unit normals along bot_ids for crisp 1-ring slot collar placement.
    # Note: full_poly is CCW (arc[0..na-1] -> slot[0..ns-1]), so bot_ids = [arc[0], slot[ns-1], ..., arc[na-1]]
    # runs CW along the slot -> the RIGHT normal (+dy, -dx) points INWARD into the dome half!
    bot_pts = np.array([verts_2d[i] for i in bot_ids], dtype=np.float64)
    in_normals = np.zeros_like(bot_pts)
    for j in range(1, nb - 1):
        e_prev = bot_pts[j] - bot_pts[j - 1]
        e_next = bot_pts[j + 1] - bot_pts[j]
        lp = max(float(np.linalg.norm(e_prev)), 1e-12)
        ln = max(float(np.linalg.norm(e_next)), 1e-12)
        n_p = np.array([e_prev[1] / lp, -e_prev[0] / lp], dtype=np.float64)
        n_n = np.array([e_next[1] / ln, -e_next[0] / ln], dtype=np.float64)
        bis = n_p + n_n
        bl = float(np.linalg.norm(bis))
        in_normals[j] = (bis / bl) if bl > 1e-9 else n_n

    # Compute exact step_map between e_in = nb - 1 and e_top = nt - 1 BEFORE harmonic solve so every
    # column j of grid[k_side, j] aims directly at its exact top_ids partner (zero azimuthal phase shear!)
    e_in = nb - 1
    e_top = nt - 1
    step_map_in_to_top: list[int] | None = None
    step_map_top_to_in: list[int] | None = None
    top_virtual = np.zeros((nb, 2), dtype=np.float64)

    if e_in == e_top:
        for j in range(nb):
            top_virtual[j] = verts_2d[top_ids[j]]
    elif e_in > e_top:
        diff = e_in - e_top
        n_3to1 = min(diff // 2, e_top)
        rem_2to1 = diff - 2 * n_3to1
        step_map = [1] * e_top
        for k in range(n_3to1):
            pos = max(0, min(e_top - 1, int(round((k + 0.5) * e_top / max(n_3to1, 1)))))
            while step_map[pos] != 1:
                pos = (pos + 1) % e_top
            step_map[pos] = 3
        for k in range(rem_2to1):
            pos = max(0, min(e_top - 1, int(round((k + 0.5) * e_top / max(rem_2to1, 1)))))
            while step_map[pos] > 2:
                pos = (pos + 1) % e_top
            step_map[pos] += 1
        while sum(step_map) < e_in:
            step_map[int(np.argmin(step_map))] += 1
        while sum(step_map) > e_in:
            step_map[int(np.argmax(step_map))] -= 1
        step_map_in_to_top = step_map
        ic = 0
        for j, cnt in enumerate(step_map):
            pt0, pt1 = verts_2d[top_ids[j]], verts_2d[top_ids[j + 1]]
            for s in range(cnt):
                frac = float(s) / float(cnt)
                top_virtual[ic + s] = pt0 * (1.0 - frac) + pt1 * frac
            ic += cnt
        top_virtual[nb - 1] = verts_2d[top_ids[-1]]
    else:
        diff = e_top - e_in
        n_3to1 = min(diff // 2, e_in)
        rem_2to1 = diff - 2 * n_3to1
        step_map = [1] * e_in
        for k in range(n_3to1):
            pos = max(0, min(e_in - 1, int(round((k + 0.5) * e_in / max(n_3to1, 1)))))
            while step_map[pos] != 1:
                pos = (pos + 1) % e_in
            step_map[pos] = 3
        for k in range(rem_2to1):
            pos = max(0, min(e_in - 1, int(round((k + 0.5) * e_in / max(rem_2to1, 1)))))
            while step_map[pos] > 2:
                pos = (pos + 1) % e_in
            step_map[pos] += 1
        while sum(step_map) < e_top:
            step_map[int(np.argmin(step_map))] += 1
        while sum(step_map) > e_top:
            step_map[int(np.argmax(step_map))] -= 1
        step_map_top_to_in = step_map
        tc = 0
        for j, cnt in enumerate(step_map):
            top_virtual[j] = verts_2d[top_ids[tc]]
            tc += cnt
        top_virtual[nb - 1] = verts_2d[top_ids[-1]]

    # Row 1: Compute a crisp, strictly-inside per-vertex clamped 1-ring quad collar around the recessed '+' slot!
    # Keep Row 1 strictly perpendicular to bot_pts (zero lateral shear!) so every collar quad stays ~90 deg.
    edge_lens_b = np.linalg.norm(np.diff(bot_pts, axis=0), axis=1)
    med_seg_b = float(np.median(edge_lens_b)) if len(edge_lens_b) else r_arc * 0.05
    w_base = min(r_arc * 0.085, max(med_seg_b * 1.10, r_arc * 0.045))

    collar_row = np.zeros_like(bot_pts)
    collar_row[0] = verts_2d[left_ids[1]]
    collar_row[nb - 1] = verts_2d[right_ids[1]]
    for j in range(1, nb - 1):
        e_prev = bot_pts[j] - bot_pts[j - 1]
        e_next = bot_pts[j + 1] - bot_pts[j]
        lp = max(float(np.linalg.norm(e_prev)), 1e-12)
        ln = max(float(np.linalg.norm(e_next)), 1e-12)
        n_p = np.array([e_prev[1] / lp, -e_prev[0] / lp], dtype=np.float64)
        n_n = np.array([e_next[1] / ln, -e_next[0] / ln], dtype=np.float64)
        bis = n_p + n_n
        bl = float(np.linalg.norm(bis))
        if bl <= 1e-9:
            d_dir, sc = n_n, 1.0
        else:
            d_dir = bis / bl
            denom = float(np.dot(d_dir, n_n))
            sc = min(1.45, 1.0 / max(denom, 1.0 / 1.45))
        placed = None
        for frac in (1.0, 0.78, 0.60, 0.45, 0.30, 0.18, 0.10):
            cand = bot_pts[j] + d_dir * (w_base * sc * frac)
            if _point_in_polygon_2d(cand, full_poly):
                placed = cand
                break
        if placed is None:
            return None
        collar_row[j] = placed

    for _ in range(3):
        for j in range(1, nb - 1):
            mid_c = 0.5 * (collar_row[j - 1] + collar_row[j + 1])
            cand = 0.78 * collar_row[j] + 0.22 * mid_c
            if _point_in_polygon_2d(cand, full_poly):
                collar_row[j] = cand

    for j in range(nb - 1):
        q = np.array([bot_pts[j + 1], bot_pts[j], collar_row[j], collar_row[j + 1]], dtype=np.float64)
        ar = _signed_area_2d(q)
        if ar < 0.0:
            q = q[::-1]
            ar = -ar
        if ar <= 1e-13:
            return None
        bad = sum(1 for k in range(4) if _orient2d(q[(k - 1) % 4], q[k], q[(k + 1) % 4]) <= 1e-13)
        if bad >= 2:
            return None

    # Initialize rows 0..k_side cleanly: Row 0 = slot border, Row 1 = crisp orthogonal 1-ring slot collar,
    # Rows 2..k_side-1 = smooth concentric dome arcs between Row 1 and outer circular rim!
    grid = np.zeros((k_side + 1, nb, 2), dtype=np.float64)
    grid[0, :, :] = bot_pts
    grid[1, :, :] = collar_row
    grid[k_side, :, :] = top_virtual
    for r in range(2, k_side):
        grid[r, 0, :] = verts_2d[left_ids[r]]
        grid[r, nb - 1, :] = verts_2d[right_ids[r]]
        vf = float(r - 1) / float(max(k_side - 1, 1))
        for j in range(1, nb - 1):
            p_lin = (1.0 - vf) * collar_row[j] + vf * top_virtual[j]
            grid[r, j, :] = p_lin if _point_in_polygon_2d(p_lin, full_poly) else collar_row[j]

    def _quad_non_bowtie(a, b, c, d) -> bool:
        q = np.array([a, b, c, d], dtype=np.float64)
        ar = _signed_area_2d(q)
        if ar < 0.0:
            q = q[::-1]
            ar = -ar
        if ar <= 1e-13:
            return False
        bad = sum(1 for k in range(4) if _orient2d(q[(k - 1) % 4], q[k], q[(k + 1) % 4]) <= 1e-13)
        return bad <= 1

    # Smooth ONLY rows 2..k_side-1 (keep Row 1 strictly orthogonal to bot_pts so collar quads stay ~90 deg!)
    n_harm = max(44, int(smooth_iters) * 7)
    for it in range(n_harm):
        for r in range(2, k_side):
            vf = float(r) / float(k_side)
            for j in range(1, nb - 1):
                p_h = 0.25 * (grid[r - 1, j] + grid[r + 1, j] + grid[r, j - 1] + grid[r, j + 1])
                if it < n_harm - 12:
                    dv = p_h - center_2d
                    dl = float(np.linalg.norm(dv))
                    r_tgt = r_arc * (0.42 + 0.56 * vf)
                    if dl > 1e-9 and r_tgt > dl:
                        arc_c = center_2d + (dv / dl) * (0.85 * dl + 0.15 * r_tgt)
                        if _point_in_polygon_2d(arc_c, full_poly):
                            p_h = arc_c
                if _point_in_polygon_2d(p_h, full_poly):
                    grid[r, j] = p_h

    # Local untangler on rows 2..k_side-1 only (never shearing the orthogonal Row 1 collar!)
    for _ in range(16):
        fixed_any = False
        for r in range(2, k_side):
            for j in range(1, nb - 1):
                ok_all = (
                    _quad_non_bowtie(grid[r - 1, j], grid[r - 1, j - 1], grid[r, j - 1], grid[r, j])
                    and _quad_non_bowtie(grid[r - 1, j + 1], grid[r - 1, j], grid[r, j], grid[r, j + 1])
                    and _quad_non_bowtie(grid[r, j], grid[r, j - 1], grid[r + 1, j - 1], grid[r + 1, j])
                    and _quad_non_bowtie(grid[r, j + 1], grid[r, j], grid[r + 1, j], grid[r + 1, j + 1])
                )
                if not ok_all:
                    nbrs = [
                        grid[r - 1, j], grid[r + 1, j], grid[r, j - 1], grid[r, j + 1],
                        grid[r - 1, j - 1], grid[r - 1, j + 1], grid[r + 1, j - 1], grid[r + 1, j + 1],
                    ]
                    c_pt = sum(nbrs) / 8.0
                    for alpha in (0.5, 0.8, 1.0, 0.25):
                        cand = grid[r, j] * (1.0 - alpha) + c_pt * alpha
                        if _point_in_polygon_2d(cand, full_poly):
                            if (
                                _quad_non_bowtie(grid[r - 1, j], grid[r - 1, j - 1], grid[r, j - 1], cand)
                                and _quad_non_bowtie(grid[r - 1, j + 1], grid[r - 1, j], cand, grid[r, j + 1])
                                and _quad_non_bowtie(cand, grid[r, j - 1], grid[r + 1, j - 1], grid[r + 1, j])
                                and _quad_non_bowtie(grid[r, j + 1], cand, grid[r + 1, j], grid[r + 1, j + 1])
                            ):
                                grid[r, j] = cand
                                fixed_any = True
                                break
        if not fixed_any:
            break

    rows: list[list[int]] = [bot_ids]
    for r in range(1, k_side):
        row_ids: list[int] = [left_ids[r]]
        for j in range(1, nb - 1):
            row_ids.append(len(verts_2d))
            verts_2d.append(grid[r, j].copy())
        row_ids.append(right_ids[r])
        rows.append(row_ids)

    faces: list[tuple[int, ...]] = []
    # Emit pure quads for rows 0 .. k_side - 2 -> rows 1 .. k_side - 1
    for r in range(0, k_side - 1):
        ra = rows[r]
        rb = rows[r + 1]
        for j in range(nb - 1):
            # ra is bottom (slot side), rb is above (toward outer circular rim).
            # CCW winding: (ra[j+1], ra[j], rb[j], rb[j+1]) -> check orientation!
            q = (ra[j + 1], ra[j], rb[j], rb[j + 1])
            if _signed_area_2d(np.array([verts_2d[i] for i in q], dtype=np.float64)) < 0.0:
                q = (ra[j], ra[j + 1], rb[j + 1], rb[j])
            faces.append(q)

    # Bridge outermost interior ring (rows[k_side - 1], length nb) to outer circular rim (top_ids, length nt)
    inner_last = rows[k_side - 1]
    if e_in == e_top:
        for j in range(e_in):
            q = (inner_last[j + 1], inner_last[j], top_ids[j], top_ids[j + 1])
            if _signed_area_2d(np.array([verts_2d[i] for i in q], dtype=np.float64)) < 0.0:
                q = (inner_last[j], inner_last[j + 1], top_ids[j + 1], top_ids[j])
            faces.append(q)
    elif step_map_in_to_top is not None:
        step_map = step_map_in_to_top

        def _add_ccw(poly_ids: tuple[int, ...]) -> None:
            p = np.array([verts_2d[i] for i in poly_ids], dtype=np.float64)
            if _signed_area_2d(p) < 0.0:
                poly_ids = tuple(reversed(poly_ids))
            faces.append(poly_ids)

        ic = 0
        for j, cnt in enumerate(step_map):
            t0, t1 = top_ids[j], top_ids[j + 1]
            if cnt == 1:
                _add_ccw((inner_last[ic + 1], inner_last[ic], t0, t1))
            elif cnt == 2:
                _add_ccw((inner_last[ic + 1], inner_last[ic], t0, t1))
                _add_ccw((inner_last[ic + 2], inner_last[ic + 1], t1))
            elif cnt == 3:
                p1, p2 = verts_2d[inner_last[ic + 1]], verts_2d[inner_last[ic + 2]]
                pt0, pt1 = verts_2d[t0], verts_2d[t1]
                m1 = len(verts_2d)
                verts_2d.append(0.54 * p1 + 0.46 * (0.68 * pt0 + 0.32 * pt1))
                m2 = len(verts_2d)
                verts_2d.append(0.54 * p2 + 0.46 * (0.32 * pt0 + 0.68 * pt1))
                _add_ccw((inner_last[ic + 1], inner_last[ic], t0, m1))
                _add_ccw((inner_last[ic + 2], inner_last[ic + 1], m1, m2))
                _add_ccw((inner_last[ic + 3], inner_last[ic + 2], m2, t1))
                _add_ccw((t0, m1, m2, t1))
            else:
                mid = cnt // 2
                for m_i in range(mid):
                    _add_ccw((inner_last[ic + m_i + 1], inner_last[ic + m_i], t0))
                _add_ccw((inner_last[ic + mid], t0, t1))
                for m_i in range(mid, cnt):
                    _add_ccw((inner_last[ic + m_i + 1], inner_last[ic + m_i], t1))
            ic += cnt
    else:
        step_map = step_map_top_to_in or [1] * e_in

        def _add_ccw(poly_ids: tuple[int, ...]) -> None:
            p = np.array([verts_2d[i] for i in poly_ids], dtype=np.float64)
            if _signed_area_2d(p) < 0.0:
                poly_ids = tuple(reversed(poly_ids))
            faces.append(poly_ids)

        tc = 0
        for j, cnt in enumerate(step_map):
            i0, i1 = inner_last[j], inner_last[j + 1]
            if cnt == 1:
                _add_ccw((i1, i0, top_ids[tc], top_ids[tc + 1]))
            elif cnt == 2:
                _add_ccw((i1, i0, top_ids[tc], top_ids[tc + 1]))
                _add_ccw((i1, top_ids[tc + 1], top_ids[tc + 2]))
            elif cnt == 3:
                p1, p2 = verts_2d[top_ids[tc + 1]], verts_2d[top_ids[tc + 2]]
                pi0, pi1 = verts_2d[i0], verts_2d[i1]
                m1 = len(verts_2d)
                verts_2d.append(0.54 * p1 + 0.46 * (0.68 * pi0 + 0.32 * pi1))
                m2 = len(verts_2d)
                verts_2d.append(0.54 * p2 + 0.46 * (0.32 * pi0 + 0.68 * pi1))
                _add_ccw((top_ids[tc], top_ids[tc + 1], m1, i0))
                _add_ccw((top_ids[tc + 1], top_ids[tc + 2], m2, m1))
                _add_ccw((top_ids[tc + 2], top_ids[tc + 3], i1, m2))
                _add_ccw((i0, m1, m2, i1))
            else:
                mid = cnt // 2
                for m_i in range(mid):
                    _add_ccw((top_ids[tc + m_i], top_ids[tc + m_i + 1], i0))
                _add_ccw((top_ids[tc + mid], i1, i0))
                for m_i in range(mid, cnt):
                    _add_ccw((top_ids[tc + m_i], top_ids[tc + m_i + 1], i1))
            tc += cnt

    # Validate strictly positive areas; split any single slightly-reflex quad along its reflex diagonal
    clean_faces: list[tuple[int, ...]] = []
    for f in faces:
        p = np.array([verts_2d[i] for i in f], dtype=np.float64)
        ar = _signed_area_2d(p)
        if ar < 0.0:
            f = tuple(reversed(f))
            p = p[::-1]
            ar = -ar
        if ar <= 1e-13:
            return None
        if len(f) == 4:
            ors = [_orient2d(p[(k - 1) % 4], p[k], p[(k + 1) % 4]) for k in range(4)]
            bad_k = [k for k, o in enumerate(ors) if o <= 1e-13]
            if not bad_k:
                clean_faces.append(f)
            elif len(bad_k) == 1:
                # Split reflex quad cleanly along the diagonal from its reflex corner!
                rk = bad_k[0]
                t1 = (f[rk], f[(rk + 1) % 4], f[(rk + 2) % 4])
                t2 = (f[rk], f[(rk + 2) % 4], f[(rk + 3) % 4])
                if (
                    _signed_area_2d(np.array([verts_2d[i] for i in t1], dtype=np.float64)) > 1e-13
                    and _signed_area_2d(np.array([verts_2d[i] for i in t2], dtype=np.float64)) > 1e-13
                ):
                    clean_faces.append(t1)
                    clean_faces.append(t2)
                else:
                    return None
            else:
                return None
        else:
            clean_faces.append(f)

    n_quads = sum(1 for f in clean_faces if len(f) == 4)
    return {
        "verts_2d": verts_2d,
        "faces": clean_faces,
        "quad_rate": round(float(n_quads) / max(len(clean_faces), 1), 6),
    }


# ---------------------------------------------------------------------------
# Blender bmesh helpers & Public API #3: retopo_planar_holes
# ---------------------------------------------------------------------------


def _sample_uv_barycentric(pt_2d: np.ndarray, tri_2d: np.ndarray, tri_uvs: list[np.ndarray]) -> list[tuple[float, float]]:
    """Interpolate UV coordinates at `pt_2d` from original planar cluster triangles via barycentric coords."""
    # tri_2d shape: (T, 3, 2); tri_uvs[layer] shape: (T, 3, 2)
    if not len(tri_2d):
        return [(0.0, 0.0)] * len(tri_uvs)
    p = np.asarray(pt_2d, dtype=np.float64)
    a = tri_2d[:, 0, :]
    b = tri_2d[:, 1, :]
    c = tri_2d[:, 2, :]
    v0 = b - a
    v1 = c - a
    v2 = p[None, :] - a
    d00 = np.sum(v0 * v0, axis=1)
    d01 = np.sum(v0 * v1, axis=1)
    d11 = np.sum(v1 * v1, axis=1)
    d20 = np.sum(v2 * v0, axis=1)
    d21 = np.sum(v2 * v1, axis=1)
    denom = d00 * d11 - d01 * d01
    ok = np.abs(denom) > 1e-24
    v = np.zeros(len(tri_2d), dtype=np.float64)
    w = np.zeros(len(tri_2d), dtype=np.float64)
    v[ok] = (d11[ok] * d20[ok] - d01[ok] * d21[ok]) / denom[ok]
    w[ok] = (d00[ok] * d21[ok] - d01[ok] * d20[ok]) / denom[ok]
    u = 1.0 - v - w

    inside = ok & (u >= -1e-4) & (v >= -1e-4) & (w >= -1e-4)
    if np.any(inside):
        ti = int(np.flatnonzero(inside)[0])
        bu, bv, bw = float(u[ti]), float(v[ti]), float(w[ti])
    else:
        # Closest triangle centroid fallback
        cents = (a + b + c) / 3.0
        ti = int(np.argmin(np.sum((cents - p[None, :]) ** 2, axis=1)))
        bu, bv, bw = float(u[ti]), float(v[ti]), float(w[ti])
        # Clamp mildly to stay well-behaved
        s = bu + bv + bw
        if abs(s) > 1e-12:
            bu, bv, bw = bu / s, bv / s, bw / s

    res = []
    for uvs in tri_uvs:
        uv = bu * uvs[ti, 0] + bv * uvs[ti, 1] + bw * uvs[ti, 2]
        res.append((float(uv[0]), float(uv[1])))
    return res


def _dissolve_collinear_wall_ribs(bm, flat_deg: float = 1.0, sharp_deg: float = 30.0, preserve_uvs: bool = True) -> int:
    """Dissolve redundant interior vertical/collinear ribs along flat side-wall strips ONLY.

    Strictly requires both endpoints of the rib to sit on a sharp corner/rim border
    (adjacent non-wall faces meet the side-wall at >= sharp_deg and are coplanar with each other)
    so curved domes and planar grid interiors are never accidentally dissolved.
    """
    import bmesh  # noqa: PLC0415

    cos_flat = math.cos(math.radians(float(flat_deg)))
    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    uv_layers = list(bm.loops.layers.uv) if preserve_uvs else []
    dissolve_edges = []

    for e in bm.edges:
        if not e.is_valid or e.is_boundary or len(e.link_faces) != 2:
            continue
        f0, f1 = e.link_faces[0], e.link_faces[1]
        if f0.material_index != f1.material_index:
            continue
        if f0.normal.length < 0.5 or f1.normal.length < 0.5:
            continue
        if f0.normal.dot(f1.normal) < cos_flat:
            continue
        if len(f0.verts) != 4 or len(f1.verts) != 4:
            continue

        both_collinear = True
        for v in e.verts:
            if len(v.link_edges) < 3:
                both_collinear = False
                break
            rim_edges = [
                le
                for le in v.link_edges
                if le != e and (f0 in le.link_faces or f1 in le.link_faces)
            ]
            if len(rim_edges) != 2:
                both_collinear = False
                break
            d0 = rim_edges[0].other_vert(v).co - v.co
            d1 = rim_edges[1].other_vert(v).co - v.co
            if d0.length <= 1e-12 or d1.length <= 1e-12:
                both_collinear = False
                break
            if d0.normalized().dot(d1.normalized()) > -cos_flat:
                both_collinear = False
                break
            other_faces = [lf for lf in v.link_faces if lf not in (f0, f1)]
            if not other_faces:
                both_collinear = False
                break
            # CRITICAL: endpoint MUST sit on a sharp edge (adjacent faces angled >= sharp_deg to the side wall)
            n_ref = other_faces[0].normal
            if n_ref.length < 0.5 or abs(f0.normal.dot(n_ref)) > cos_sharp:
                both_collinear = False
                break
            if any(
                lf.normal.length < 0.5
                or lf.normal.dot(n_ref) < cos_flat
                or lf.material_index != other_faces[0].material_index
                for lf in other_faces[1:]
            ):
                both_collinear = False
                break
        if not both_collinear:
            continue

        uv_ok = True
        for uv in uv_layers:
            u0 = {l.vert.index: l[uv].uv for l in f0.loops if l.vert in e.verts}
            u1 = {l.vert.index: l[uv].uv for l in f1.loops if l.vert in e.verts}
            if any((u0[k] - u1[k]).length > 1e-4 for k in u0 if k in u1):
                uv_ok = False
                break
        if not uv_ok:
            continue

        dissolve_edges.append(e)

    if not dissolve_edges:
        return 0
    bmesh.ops.dissolve_edges(bm, edges=dissolve_edges, use_verts=True, use_face_split=False)
    bm.normal_update()
    return len(dissolve_edges)


def _split_side_wall_ngons_into_quads(bm, flat_deg: float = 1.0) -> int:
    """Cleanly split any planar side-wall n-gon that received matching top/bottom bridge splits into quads."""
    import bmesh  # noqa: PLC0415

    splits = 0
    bm.faces.ensure_lookup_table()
    ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    for f in ngons:
        if not f.is_valid or len(f.verts) <= 4 or f.normal.length < 0.5:
            continue
        vs = list(f.verts)
        n = len(vs)
        # Find sharp corners of this side face (turn > 20 deg)
        cos_turn = math.cos(math.radians(20.0))
        corners = []
        for i in range(n):
            d_prev = (vs[i].co - vs[(i - 1) % n].co)
            d_next = (vs[(i + 1) % n].co - vs[i].co)
            if d_prev.length > 1e-12 and d_next.length > 1e-12:
                if d_prev.normalized().dot(d_next.normalized()) < cos_turn:
                    corners.append(i)
        if len(corners) != 4:
            continue
        # Extract the 4 chains between corners; connect matching opposing vertices across the two long edges
        chains = []
        for k in range(4):
            i0 = corners[k]
            i1 = corners[(k + 1) % 4]
            ch = [vs[i0]]
            cur = i0
            while cur != i1:
                cur = (cur + 1) % n
                ch.append(vs[cur])
            chains.append(ch)
        # Connect matching opposing interior vertices across the two long edges (even if top/bottom
        # received slightly different split counts, match by nearest projection along the edge!)
        for pair_a, pair_b in ((0, 2), (1, 3)):
            ca = chains[pair_a]
            cb = list(reversed(chains[pair_b]))
            if len(ca) <= 2 and len(cb) <= 2:
                continue
            if len(ca) == len(cb) and len(ca) > 2:
                pairs = [(ca[k], cb[k]) for k in range(1, len(ca) - 1)]
            else:
                # Match interior verts of the shorter/longer chains greedily by projection along edge axis
                d_edge = (ca[-1].co - ca[0].co)
                el = d_edge.length
                if el <= 1e-12:
                    continue
                u_edge = d_edge / el
                int_a = [(float((v.co - ca[0].co).dot(u_edge)), v) for v in ca[1:-1]]
                int_b = [(float((v.co - cb[0].co).dot(u_edge)), v) for v in cb[1:-1]]
                pairs = []
                used_b = set()
                for ta, va in int_a:
                    best_j = None
                    best_d = float("inf")
                    for j, (tb, vb) in enumerate(int_b):
                        if j in used_b:
                            continue
                        dd = abs(ta - tb)
                        if dd < best_d:
                            best_d = dd
                            best_j = j
                    if best_j is not None and best_d <= max(0.05 * el, (ca[0].co - cb[0].co).length * 2.0):
                        used_b.add(best_j)
                        pairs.append((va, int_b[best_j][1]))
            for va, vb in pairs:
                if va.is_valid and vb.is_valid:
                    try:
                        bmesh.ops.connect_vert_pair(bm, verts=[va, vb])
                        splits += 1
                    except Exception:  # noqa: BLE001
                        pass
            break
    bm.normal_update()
    return splits


def _clean_convex_flat_caps(bm, flat_deg: float = 1.0, ring_width_ratio: float = 0.20, preserve_uvs: bool = True) -> int:
    """Clean dense coplanar hole-free circular/convex caps (e.g. screw bottoms) without rim star poles or slivers.

    Inserts a clean 1-ring inward quad support loop on large dense flat caps (> 16 faces, >= 16 rim verts)
    and quad-strip fills the inner loop so every rim vertex keeps exact valence 4.
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    bm.verts.index_update()
    bm.edges.index_update()
    bm.faces.index_update()
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    polys = [tuple(v.index for v in f.verts) for f in bm.faces]
    mats = [f.material_index for f in bm.faces]
    nf = len(polys)
    if nf < 16:
        return 0

    normals = np.array([tuple(f.normal.normalized()) if f.normal.length > 0.5 else (0.0, 0.0, 0.0) for f in bm.faces], dtype=np.float64)
    cos_flat = math.cos(math.radians(float(flat_deg)))
    edge_faces: dict[tuple[int, int], list[int]] = {}
    for fi, poly in enumerate(polys):
        m = len(poly)
        for k in range(m):
            u, v = poly[k], poly[(k + 1) % m]
            ek = (u, v) if u <= v else (v, u)
            edge_faces.setdefault(ek, []).append(fi)
    adj: list[list[int]] = [[] for _ in range(nf)]
    for fids in edge_faces.values():
        if len(fids) == 2 and mats[fids[0]] == mats[fids[1]]:
            adj[fids[0]].append(fids[1])
            adj[fids[1]].append(fids[0])

    visited = [False] * nf
    caps_cleaned = 0
    uv_layers = list(bm.loops.layers.uv) if preserve_uvs else []

    # Collect all candidate caps FIRST (holding direct BMFace / BMVert refs) before mutating bmesh!
    cap_specs = []
    for seed in range(nf):
        if visited[seed] or np.linalg.norm(normals[seed]) < 0.5:
            continue
        n0 = normals[seed]
        mat0 = mats[seed]
        q = deque([seed])
        visited[seed] = True
        cl = []
        while q:
            c = q.popleft()
            cl.append(c)
            for nb in adj[c]:
                if not visited[nb] and mats[nb] == mat0 and float(np.dot(normals[nb], n0)) >= cos_flat:
                    visited[nb] = True
                    q.append(nb)
        if len(cl) < 24:
            continue
        loops = _extract_oriented_loops(cl, polys)
        if len(loops) != 1 or len(loops[0]) < 28:
            continue

        outer_loop = loops[0]
        origin, u_axis, v_axis, normal = _dominant_plane_frame(pts, cl, polys, outer_loop)
        outer_2d = np.column_stack([(pts[outer_loop] - origin) @ u_axis, (pts[outer_loop] - origin) @ v_axis])
        if _signed_area_2d(outer_2d) < 0.0:
            v_axis = -v_axis
            normal = -normal
            outer_2d = np.column_stack([(pts[outer_loop] - origin) @ u_axis, (pts[outer_loop] - origin) @ v_axis])

        n_rim = len(outer_2d)
        ext = outer_2d.max(axis=0) - outer_2d.min(axis=0)
        if min(ext[0], ext[1]) <= 1e-12 or max(ext[0], ext[1]) / min(ext[0], ext[1]) > 3.0:
            continue
        is_convex = all(
            _orient2d(outer_2d[(i - 1) % n_rim], outer_2d[i], outer_2d[(i + 1) % n_rim]) >= -1e-9
            for i in range(n_rim)
        )
        if not is_convex:
            continue
        cap_specs.append(
            (
                mat0,
                origin,
                u_axis,
                v_axis,
                outer_2d,
                [bm.faces[fi] for fi in cl],
                [bm.verts[vid] for vid in outer_loop],
            )
        )

    for mat0, origin, u_axis, v_axis, outer_2d, cl_bm_faces_raw, outer_bm_verts in cap_specs:
        cl_bm_faces = [f for f in cl_bm_faces_raw if f.is_valid]
        if not cl_bm_faces or any(not v.is_valid for v in outer_bm_verts):
            continue
        n_rim = len(outer_bm_verts)

        # Capture original triangles + UVs before deleting cluster faces
        tri_2d_list = []
        tri_uv_lists = [[] for _ in uv_layers]
        smooth_flag = any(f.smooth for f in cl_bm_faces)
        for f in cl_bm_faces:
            fl = list(f.loops)
            p_f = np.array([[(l.vert.co.x - origin[0]) * u_axis[0] + (l.vert.co.y - origin[1]) * u_axis[1] + (l.vert.co.z - origin[2]) * u_axis[2],
                             (l.vert.co.x - origin[0]) * v_axis[0] + (l.vert.co.y - origin[1]) * v_axis[1] + (l.vert.co.z - origin[2]) * v_axis[2]] for l in fl], dtype=np.float64)
            for k in range(1, len(fl) - 1):
                tri_2d_list.append([p_f[0], p_f[k], p_f[k + 1]])
                for ui, uvl in enumerate(uv_layers):
                    tri_uv_lists[ui].append([tuple(fl[0][uvl].uv), tuple(fl[k][uvl].uv), tuple(fl[k + 1][uvl].uv)])

        tri_2d_arr = np.asarray(tri_2d_list, dtype=np.float64) if tri_2d_list else np.zeros((0, 3, 2))
        tri_uv_arrs = [np.asarray(ul, dtype=np.float64) for ul in tri_uv_lists]

        # Delete old interior faces & orphan interior verts
        bmesh.ops.delete(bm, geom=cl_bm_faces, context="FACES")
        orphan_verts = [v for v in bm.verts if v.is_valid and not v.link_faces and v not in set(outer_bm_verts)]
        if orphan_verts:
            bmesh.ops.delete(bm, geom=orphan_verts, context="VERTS")

        # Create 1-ring inward support loop scaled cleanly toward centroid
        cent_2d = outer_2d.mean(axis=0)
        frac = max(0.08, min(0.30, float(ring_width_ratio)))
        inner_2d = outer_2d * (1.0 - frac) + cent_2d[None, :] * frac
        inner_verts = []
        for p2 in inner_2d:
            p3 = origin + u_axis * float(p2[0]) + v_axis * float(p2[1])
            inner_verts.append(bm.verts.new(Vector((float(p3[0]), float(p3[1]), float(p3[2])))))

        created_faces = []
        # Outer 1-ring support quads (keeps every rim vert valence 4!)
        for k in range(n_rim):
            k1 = (k + 1) % n_rim
            nf_q = bm.faces.new((outer_bm_verts[k], outer_bm_verts[k1], inner_verts[k1], inner_verts[k]))
            nf_q.material_index = mat0
            nf_q.smooth = smooth_flag
            created_faces.append((nf_q, [outer_2d[k], outer_2d[k1], inner_2d[k1], inner_2d[k]]))

        # Fill inner convex loop cleanly without ultra-thin end slivers:
        # For dense caps (> 16 verts), step down radially via 3-to-1 quad rings toward a small center ring (<= 12 verts),
        # then quad-strip fill the small center ring (every angle healthy, zero slivers, 0 rim star poles!).
        cur_verts = inner_verts
        cur_2d = inner_2d
        radial_level = 0
        while len(cur_verts) > 16 and radial_level < 4:
            radial_level += 1
            m_cur = len(cur_verts)
            # Step down every 3 edges -> 1 edge (or 2 edges at tail) toward centroid
            next_verts = []
            next_2d = []
            # Scale radial step proportionally to local chord length (~2.2x chord) so 3-to-1 quads stay isotropic
            # (angles 70-110 deg, aspect < 3 -> zero slivers!).
            step_scale = max(0.55, 1.0 - min(0.38, 2.2 * (2.0 * math.pi / float(m_cur))))
            chunks = []
            rem = m_cur
            while rem > 0:
                if rem == 4:
                    chunks.extend([2, 2])
                    rem = 0
                elif rem == 2:
                    chunks.append(2)
                    rem = 0
                elif rem == 1:
                    chunks.append(1)
                    rem = 0
                else:
                    chunks.append(3)
                    rem -= 3
            idx_cur = 0
            for ch in chunks:
                p2_n = cur_2d[idx_cur] * step_scale + cent_2d * (1.0 - step_scale)
                p3_n = origin + u_axis * float(p2_n[0]) + v_axis * float(p2_n[1])
                next_verts.append(bm.verts.new(Vector((float(p3_n[0]), float(p3_n[1]), float(p3_n[2])))))
                next_2d.append(p2_n)
                idx_cur += ch
            n_next = len(next_verts)
            idx_cur = 0
            for ci, ch in enumerate(chunks):
                na = next_verts[ci]
                nb = next_verts[(ci + 1) % n_next]
                pna = next_2d[ci]
                pnb = next_2d[(ci + 1) % n_next]
                if ch == 1:
                    i0, i1 = idx_cur % m_cur, (idx_cur + 1) % m_cur
                    nf_q = bm.faces.new((cur_verts[i0], cur_verts[i1], nb, na))
                    nf_q.material_index = mat0
                    nf_q.smooth = smooth_flag
                    created_faces.append((nf_q, [cur_2d[i0], cur_2d[i1], pnb, pna]))
                elif ch == 2:
                    i0, i1, i2 = idx_cur % m_cur, (idx_cur + 1) % m_cur, (idx_cur + 2) % m_cur
                    nf_q = bm.faces.new((cur_verts[i0], cur_verts[i1], nb, na))
                    nf_q.material_index = mat0
                    nf_q.smooth = smooth_flag
                    created_faces.append((nf_q, [cur_2d[i0], cur_2d[i1], pnb, pna]))
                    nf_t = bm.faces.new((cur_verts[i1], cur_verts[i2], nb))
                    nf_t.material_index = mat0
                    nf_t.smooth = smooth_flag
                    created_faces.append((nf_t, [cur_2d[i1], cur_2d[i2], pnb]))
                else:
                    i0, i1, i2, i3 = idx_cur % m_cur, (idx_cur + 1) % m_cur, (idx_cur + 2) % m_cur, (idx_cur + 3) % m_cur
                    pm1 = 0.65 * cur_2d[i1] + 0.35 * (0.68 * pna + 0.32 * pnb)
                    pm2 = 0.65 * cur_2d[i2] + 0.35 * (0.32 * pna + 0.68 * pnb)
                    p3m1 = origin + u_axis * float(pm1[0]) + v_axis * float(pm1[1])
                    p3m2 = origin + u_axis * float(pm2[0]) + v_axis * float(pm2[1])
                    vm1 = bm.verts.new(Vector((float(p3m1[0]), float(p3m1[1]), float(p3m1[2]))))
                    vm2 = bm.verts.new(Vector((float(p3m2[0]), float(p3m2[1]), float(p3m2[2]))))
                    for fv, fp in (
                        ((cur_verts[i0], cur_verts[i1], vm1, na), [cur_2d[i0], cur_2d[i1], pm1, pna]),
                        ((cur_verts[i1], cur_verts[i2], vm2, vm1), [cur_2d[i1], cur_2d[i2], pm2, pm1]),
                        ((cur_verts[i2], cur_verts[i3], nb, vm2), [cur_2d[i2], cur_2d[i3], pnb, pm2]),
                        ((na, vm1, vm2, nb), [pna, pm1, pm2, pnb]),
                    ):
                        nf_q = bm.faces.new(fv)
                        nf_q.material_index = mat0
                        nf_q.smooth = smooth_flag
                        created_faces.append((nf_q, fp))
                idx_cur += ch
            cur_verts = next_verts
            cur_2d = np.asarray(next_2d, dtype=np.float64)

        m_fin = len(cur_verts)
        for k in range((m_fin - 2) // 2):
            a, b, c, d = cur_verts[k], cur_verts[k + 1], cur_verts[m_fin - 2 - k], cur_verts[m_fin - 1 - k]
            if len({a, b, c, d}) == 4:
                nf_q = bm.faces.new((d, a, b, c))
                nf_q.material_index = mat0
                nf_q.smooth = smooth_flag
                created_faces.append((nf_q, [cur_2d[m_fin - 1 - k], cur_2d[k], cur_2d[k + 1], cur_2d[m_fin - 2 - k]]))
        if m_fin % 2 == 1:
            k = (m_fin - 3) // 2
            a, b, c = cur_verts[k + 1], cur_verts[k + 2], cur_verts[k + 3]
            if len({a, b, c}) == 3:
                nf_t = bm.faces.new((a, b, c))
                nf_t.material_index = mat0
                nf_t.smooth = smooth_flag
                created_faces.append((nf_t, [cur_2d[k + 1], cur_2d[k + 2], cur_2d[k + 3]]))

        if uv_layers:
            for nf_obj, p2s in created_faces:
                for lp, p2 in zip(nf_obj.loops, p2s):
                    uvs = _sample_uv_barycentric(p2, tri_2d_arr, tri_uv_arrs)
                    for uvl, uv_xy in zip(uv_layers, uvs):
                        lp[uvl].uv = uv_xy

        caps_cleaned += 1

    bm.normal_update()
    return caps_cleaned


def _dissolve_coplanar_quad_loops(
    bm,
    flat_deg: float = 1.0,
    preserve_uvs: bool = True,
    max_passes: int = 8,
) -> int:
    """Dissolve strictly coplanar redundant quad-grid edge loops without creating n-gons, slivers, or poles.

    Traces closed coplanar quad edge loops (which may cleanly wrap across 90-degree sharp corners on
    subdivided blocks/heatsinks/cylinders!) and open straight rib chains terminating at collinear
    valence-3 borders, dissolving non-conflicting loops iteratively.
    """
    import bmesh  # noqa: PLC0415

    cos_flat = math.cos(math.radians(float(flat_deg)))
    uv_layers = list(bm.loops.layers.uv) if preserve_uvs else []

    def _edge_coplanar_quad_ok(e) -> bool:
        if not e.is_valid or e.is_boundary or len(e.link_faces) != 2:
            return False
        f0, f1 = e.link_faces[0], e.link_faces[1]
        if len(f0.verts) != 4 or len(f1.verts) != 4:
            return False
        if f0.material_index != f1.material_index:
            return False
        if f0.normal.length < 0.5 or f1.normal.length < 0.5:
            return False
        if f0.normal.dot(f1.normal) < cos_flat:
            return False
        if uv_layers:
            for uv in uv_layers:
                u0 = {l.vert.index: l[uv].uv for l in f0.loops if l.vert in e.verts}
                u1 = {l.vert.index: l[uv].uv for l in f1.loops if l.vert in e.verts}
                if any((u0[k] - u1[k]).length > 1e-4 for k in u0 if k in u1):
                    return False
        return True

    def _vertex_cross_collinear_and_next(v, in_edge):
        """For a vertex `v` reached via `in_edge`, return (status, next_edge) where status in
        ('continue', 'open_ok', 'blocked')."""
        if not v.is_valid:
            return "blocked", None
        f0, f1 = in_edge.link_faces[0], in_edge.link_faces[1]
        cross_edges = [
            le
            for le in v.link_edges
            if le != in_edge and (f0 in le.link_faces or f1 in le.link_faces)
        ]
        if len(cross_edges) != 2:
            return "blocked", None
        va = cross_edges[0].other_vert(v)
        vb = cross_edges[1].other_vert(v)
        if va == vb:
            return "blocked", None
        d0 = va.co - v.co
        d1 = vb.co - v.co
        if d0.length <= 1e-12 or d1.length <= 1e-12:
            return "blocked", None
        if d0.normalized().dot(d1.normalized()) > -cos_flat:
            return "blocked", None

        deg = len(v.link_edges)
        if deg == 3:
            # Open boundary/sharp border endpoint: safe ONLY if no 3rd face would become an n-gon!
            if len(v.link_faces) == 2:
                return "open_ok", None
            return "blocked", None
        if deg == 4:
            other_edges = [le for le in v.link_edges if le != in_edge and le not in cross_edges]
            if len(other_edges) != 1:
                return "blocked", None
            nxt = other_edges[0]
            if not _edge_coplanar_quad_ok(nxt):
                return "blocked", None
            # Also verify cross_edges are the two cross edges of nxt's two faces!
            nf0, nf1 = nxt.link_faces[0], nxt.link_faces[1]
            nxt_cross = [le for le in v.link_edges if le != nxt and (nf0 in le.link_faces or nf1 in le.link_faces)]
            if set(nxt_cross) != set(cross_edges):
                return "blocked", None
            return "continue", nxt
        return "blocked", None

    total_dissolved = 0
    for _pass in range(max_passes):
        bm.normal_update()
        bm.verts.index_update()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        visited_edges = set()
        touched_faces = set()
        batch_dissolve = []

        for seed in bm.edges:
            if seed in visited_edges or not _edge_coplanar_quad_ok(seed):
                continue
            if seed.link_faces[0] in touched_faces or seed.link_faces[1] in touched_faces:
                continue

            # Trace forward from seed.verts[1] and backward from seed.verts[0]
            loop_edges = [seed]
            loop_set = {seed}
            closed = False
            valid_chain = True

            # Forward walk
            cur_e = seed
            cur_v = seed.verts[1]
            for _ in range(2048):
                st, nxt = _vertex_cross_collinear_and_next(cur_v, cur_e)
                if st == "continue":
                    if nxt == seed:
                        closed = True
                        break
                    if nxt in loop_set:
                        valid_chain = False
                        break
                    loop_edges.append(nxt)
                    loop_set.add(nxt)
                    cur_v = nxt.other_vert(cur_v)
                    cur_e = nxt
                elif st == "open_ok":
                    break
                else:
                    valid_chain = False
                    break

            if not valid_chain:
                visited_edges.update(loop_set)
                continue

            if not closed:
                # Backward walk from seed.verts[0]
                cur_e = seed
                cur_v = seed.verts[0]
                for _ in range(2048):
                    st, nxt = _vertex_cross_collinear_and_next(cur_v, cur_e)
                    if st == "continue":
                        if nxt in loop_set:
                            valid_chain = False
                            break
                        loop_edges.append(nxt)
                        loop_set.add(nxt)
                        cur_v = nxt.other_vert(cur_v)
                        cur_e = nxt
                    elif st == "open_ok":
                        break
                    else:
                        valid_chain = False
                        break

            visited_edges.update(loop_set)
            if not valid_chain:
                continue

            # Check no overlap with already-scheduled parallel loops in this pass
            cand_faces = set()
            conflict = False
            for le in loop_edges:
                for lf in le.link_faces:
                    if lf in touched_faces:
                        conflict = True
                        break
                    cand_faces.add(lf)
                if conflict:
                    break
            if conflict:
                continue

            touched_faces.update(cand_faces)
            batch_dissolve.extend(loop_edges)

        if not batch_dissolve:
            break
        valid_e = [e for e in batch_dissolve if e.is_valid]
        if not valid_e:
            break
        bmesh.ops.dissolve_edges(bm, edges=valid_e, use_verts=True, use_face_split=False)
        total_dissolved += len(valid_e)

    bm.normal_update()
    return total_dissolved


def _clean_triangulated_or_dense_convex_caps(
    bm,
    flat_deg: float = 1.0,
    preserve_uvs: bool = True,
) -> int:
    """Replace triangulated center-pole or redundant-grid convex flat caps (>= 6 rim verts) with clean quads.

    - For 6..20 rim verts: direct parallel quad strips across the rim (0 interior verts, 0 star poles,
      0 flat waste, 100% quads for even rim counts).
    - For > 20 rim verts: delegates to 1-ring inward quad support loop + radial step-down so curved
      rims stay valence-4 without thin end chords.
    """
    import bmesh  # noqa: PLC0415

    bm.verts.index_update()
    bm.faces.index_update()
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    polys = [tuple(v.index for v in f.verts) for f in bm.faces]
    mats = [f.material_index for f in bm.faces]
    nf = len(polys)
    if nf < 4:
        return 0

    normals = np.array(
        [tuple(f.normal.normalized()) if f.normal.length > 0.5 else (0.0, 0.0, 0.0) for f in bm.faces],
        dtype=np.float64,
    )
    cos_flat = math.cos(math.radians(float(flat_deg)))
    edge_faces: dict[tuple[int, int], list[int]] = {}
    for fi, poly in enumerate(polys):
        m = len(poly)
        for k in range(m):
            u, v = poly[k], poly[(k + 1) % m]
            ek = (u, v) if u <= v else (v, u)
            edge_faces.setdefault(ek, []).append(fi)
    adj: list[list[int]] = [[] for _ in range(nf)]
    for fids in edge_faces.values():
        if len(fids) == 2 and mats[fids[0]] == mats[fids[1]]:
            adj[fids[0]].append(fids[1])
            adj[fids[1]].append(fids[0])

    visited = [False] * nf
    uv_layers = list(bm.loops.layers.uv) if preserve_uvs else []
    cap_specs = []

    for seed in range(nf):
        if visited[seed] or np.linalg.norm(normals[seed]) < 0.5:
            continue
        n0 = normals[seed]
        mat0 = mats[seed]
        q = deque([seed])
        visited[seed] = True
        cl = []
        while q:
            c = q.popleft()
            cl.append(c)
            for nb in adj[c]:
                if not visited[nb] and mats[nb] == mat0 and float(np.dot(normals[nb], n0)) >= cos_flat:
                    visited[nb] = True
                    q.append(nb)
        if len(cl) < 4:
            continue
        loops = _extract_oriented_loops(cl, polys)
        if len(loops) != 1:
            continue
        outer_loop = loops[0]
        n_rim = len(outer_loop)
        if n_rim < 6 or n_rim > 160:
            continue

        # Only clean if cap actually has triangles (center-pole fan) OR redundant interior vertices!
        cl_verts = {v for fi in cl for v in polys[fi]}
        n_interior = len(cl_verts) - n_rim
        has_tris = any(len(polys[fi]) == 3 for fi in cl)
        if not has_tris and n_interior <= 2:
            continue

        origin, u_axis, v_axis, normal = _dominant_plane_frame(pts, cl, polys, outer_loop)
        outer_2d = np.column_stack([(pts[outer_loop] - origin) @ u_axis, (pts[outer_loop] - origin) @ v_axis])
        if _signed_area_2d(outer_2d) < 0.0:
            v_axis = -v_axis
            normal = -normal
            outer_2d = np.column_stack([(pts[outer_loop] - origin) @ u_axis, (pts[outer_loop] - origin) @ v_axis])

        ext = outer_2d.max(axis=0) - outer_2d.min(axis=0)
        if min(ext[0], ext[1]) <= 1e-12 or max(ext[0], ext[1]) / min(ext[0], ext[1]) > 3.5:
            continue
        is_convex = all(
            _orient2d(outer_2d[(i - 1) % n_rim], outer_2d[i], outer_2d[(i + 1) % n_rim]) >= -1e-9
            for i in range(n_rim)
        )
        if not is_convex:
            continue

        # Mode 1: Direct parallel quad strips across rim (0 interior verts!) if zero slivers.
        strip_ok = True
        for k in range((n_rim - 2) // 2):
            p_q = np.array([outer_2d[n_rim - 1 - k], outer_2d[k], outer_2d[k + 1], outer_2d[n_rim - 2 - k]])
            if math.degrees(_worst_quad_fan_min_angle(p_q[0], p_q[1], p_q[2], p_q[3])) < 8.5:
                strip_ok = False
                break

        cap_mode = "strip" if strip_ok else None
        polar_spec = None

        # Mode 2: 2-vert Polar-Inset Parallel Quad Strips for dense circular caps (24..96 segs):
        # Replaces only the 2 sharp polar tips with 1 inset vertex each (2 interior verts total ->
        # flat_waste < 0.02, >94% quads, 0 slivers, 0 star poles!).
        if cap_mode is None and n_rim >= 16:
            h = n_rim // 2
            best_p_ang = 0.0
            for p_span in range(2, min(14, max(3, h // 2))):
                # Left polar arc: [n-p .. n-1, 0 .. p], Right polar arc: [h-p .. n-(h-p)]
                l_start = n_rim - p_span
                l_end = p_span
                r_start = h - p_span
                r_end = n_rim - (h - p_span)
                if r_start <= l_end + 1 or l_start <= r_end + 1:
                    continue
                l_arc = [(l_start + j) % n_rim for j in range(2 * p_span + 1)]
                r_len = (r_end - r_start) % n_rim + 1
                r_arc = [(r_start + j) % n_rim for j in range(r_len)]

                # Candidate polar centers strictly INSIDE each polar cap (between chord mid and pole apex!)
                mid_l = 0.5 * (outer_2d[l_end] + outer_2d[l_start])
                mid_r = 0.5 * (outer_2d[r_start] + outer_2d[r_end])
                apex_l = outer_2d[0]
                apex_r = outer_2d[h]
                for pull in (0.35, 0.45, 0.55, 0.65):
                    cl_pt = mid_l * (1.0 - pull) + apex_l * pull
                    cr_pt = mid_r * (1.0 - pull) + apex_r * pull
                    if not (_point_in_polygon_2d(cl_pt, outer_2d) and _point_in_polygon_2d(cr_pt, outer_2d)):
                        continue
                    # Validate strict CCW orientation & angles of all faces in this candidate
                    if _orient2d(cl_pt, outer_2d[l_end], outer_2d[l_start]) <= 1e-14:
                        continue
                    if _orient2d(cr_pt, outer_2d[r_end], outer_2d[r_start]) <= 1e-14:
                        continue
                    worst_deg = 90.0
                    # Left radial quads + chord tri
                    for j in range(0, len(l_arc) - 2, 2):
                        ang = math.degrees(_worst_quad_fan_min_angle(cl_pt, outer_2d[l_arc[j]], outer_2d[l_arc[j + 1]], outer_2d[l_arc[j + 2]]))
                        worst_deg = min(worst_deg, ang)
                    worst_deg = min(worst_deg, math.degrees(_tri_min_angle(cl_pt, outer_2d[l_end], outer_2d[l_start])))
                    # Right radial quads (+ 1 tri if odd) + chord tri
                    for j in range(0, len(r_arc) - 2, 2):
                        ang = math.degrees(_worst_quad_fan_min_angle(cr_pt, outer_2d[r_arc[j]], outer_2d[r_arc[j + 1]], outer_2d[r_arc[j + 2]]))
                        worst_deg = min(worst_deg, ang)
                    if (len(r_arc) - 1) % 2 == 1:
                        worst_deg = min(worst_deg, math.degrees(_tri_min_angle(cr_pt, outer_2d[r_arc[-2]], outer_2d[r_arc[-1]])))
                    worst_deg = min(worst_deg, math.degrees(_tri_min_angle(cr_pt, outer_2d[r_end], outer_2d[r_start])))
                    # Middle pure rectangular quads (clean [51..129 deg] quads are non-sliver in topo_audit!)
                    for k in range(l_end, r_start):
                        p_q = np.array([outer_2d[n_rim - k], outer_2d[k], outer_2d[k + 1], outer_2d[n_rim - k - 1]])
                        if not _is_good_quad_2d(p_q, min_angle_deg=51.0, max_angle_deg=129.0):
                            worst_deg = min(worst_deg, math.degrees(_worst_quad_fan_min_angle(p_q[0], p_q[1], p_q[2], p_q[3])))
                    if worst_deg > best_p_ang:
                        best_p_ang = worst_deg
                        polar_spec = (l_arc, r_arc, l_end, r_start, cl_pt, cr_pt)
            if polar_spec is not None and best_p_ang >= 8.2:
                cap_mode = "polar"

        # Mode 3: Concentric 3:1 / 2:1 step-down rings + parallel quad center for dense circular
        # disk caps (e.g., 48..160-seg recessed fastener bottom caps -> 0 slivers, 0 star poles, >92% reduction).
        if cap_mode is None and n_rim >= 20:
            ctr_c = outer_2d.mean(axis=0)
            rs_c = np.linalg.norm(outer_2d - ctr_c, axis=1)
            if rs_c.mean() > 1e-9 and (rs_c.max() - rs_c.min()) / rs_c.mean() <= 0.25:
                v_ring = [p.copy() for p in outer_2d]
                cur_r = list(range(n_rim))
                f_ring = []
                while len(cur_r) > 18:
                    n_c = len(cur_r)
                    step_c = 3 if n_c >= 30 else 2
                    m_c = max(8, n_c // step_c)
                    if m_c % 2 == 1:
                        m_c += 1
                    pts_c = np.array([v_ring[v] for v in cur_r], dtype=np.float64)
                    rad_c = float(np.mean(np.linalg.norm(pts_c - ctr_c, axis=1)))
                    chord_c = 2.0 * math.pi * rad_c / n_c
                    dr_c = min(0.40 * rad_c, max(0.14 * rad_c, step_c * chord_c * 0.75))
                    r_rat = max(0.45, (rad_c - dr_c) / max(rad_c, 1e-12))
                    anc_c = [int(round(k * n_c / m_c)) % n_c for k in range(m_c)]
                    in_r = []
                    for k in range(m_c):
                        p_in = ctr_c + r_rat * (v_ring[cur_r[anc_c[k]]] - ctr_c)
                        vid_in = len(v_ring)
                        v_ring.append(p_in)
                        in_r.append(vid_in)
                    for k in range(m_c):
                        i0, i1 = anc_c[k], anc_c[(k + 1) % m_c]
                        ch = [cur_r[i0]]
                        idx_c = i0
                        while idx_c != i1:
                            idx_c = (idx_c + 1) % n_c
                            ch.append(cur_r[idx_c])
                        p_v, q_v = in_r[k], in_r[(k + 1) % m_c]
                        l_ch = len(ch) - 1
                        if l_ch == 1:
                            f_ring.append((ch[0], ch[1], q_v, p_v))
                        elif l_ch == 2:
                            f_ring.append((ch[0], ch[1], q_v, p_v))
                            f_ring.append((ch[1], ch[2], q_v))
                        elif l_ch == 3:
                            f_ring.append((ch[0], ch[1], p_v))
                            f_ring.append((ch[1], ch[2], q_v, p_v))
                            f_ring.append((ch[2], ch[3], q_v))
                        else:
                            mc = l_ch // 2
                            for j_c in range(mc):
                                f_ring.append((ch[j_c], ch[j_c + 1], p_v))
                            f_ring.append((ch[mc], q_v, p_v))
                            for j_c in range(mc, l_ch):
                                f_ring.append((ch[j_c], ch[j_c + 1], q_v))
                    cur_r = in_r
                m_f = len(cur_r)
                if m_f == 3:
                    f_ring.append((cur_r[0], cur_r[1], cur_r[2]))
                elif m_f == 4:
                    f_ring.append((cur_r[0], cur_r[1], cur_r[2], cur_r[3]))
                elif m_f >= 5:
                    for k in range((m_f - 2) // 2):
                        f_ring.append((cur_r[m_f - 1 - k], cur_r[k], cur_r[k + 1], cur_r[m_f - 2 - k]))
                    if m_f % 2 == 1:
                        k = (m_f - 3) // 2
                        f_ring.append((cur_r[k + 1], cur_r[k + 2], cur_r[k + 3]))
                if (len(v_ring) - n_rim) < n_interior and f_ring:
                    # Verify zero slivers before committing
                    v_ok = True
                    for fp in f_ring:
                        if len(fp) == 3:
                            if math.degrees(_tri_min_angle(v_ring[fp[0]], v_ring[fp[1]], v_ring[fp[2]])) < 8.2:
                                v_ok = False
                                break
                        elif len(fp) == 4:
                            p_q = np.array([v_ring[i] for i in fp], dtype=np.float64)
                            if not _is_good_quad_2d(p_q, min_angle_deg=42.0, max_angle_deg=138.0):
                                if math.degrees(_worst_quad_fan_min_angle(p_q[0], p_q[1], p_q[2], p_q[3])) < 8.2:
                                    v_ok = False
                                    break
                    if v_ok:
                        cap_mode = "ring_step"
                        polar_spec = (v_ring, f_ring)

        if cap_mode is None:
            continue

        cap_specs.append(
            (
                cap_mode,
                polar_spec,
                mat0,
                origin,
                u_axis,
                v_axis,
                outer_2d,
                [bm.faces[fi] for fi in cl],
                [bm.verts[vid] for vid in outer_loop],
            )
        )

    from mathutils import Vector  # noqa: PLC0415

    cleaned = 0
    for cap_mode, polar_spec, mat0, origin, u_axis, v_axis, outer_2d, cl_bm_faces_raw, outer_bm_verts in cap_specs:
        cl_bm_faces = [f for f in cl_bm_faces_raw if f.is_valid]
        if not cl_bm_faces or any(not v.is_valid for v in outer_bm_verts):
            continue
        n_rim = len(outer_bm_verts)
        smooth_flag = any(f.smooth for f in cl_bm_faces)

        tri_2d_list = []
        tri_uv_lists = [[] for _ in uv_layers]
        for f in cl_bm_faces:
            fl = list(f.loops)
            p_f = np.array(
                [
                    [
                        float(np.dot(np.array(l.vert.co) - origin, u_axis)),
                        float(np.dot(np.array(l.vert.co) - origin, v_axis)),
                    ]
                    for l in fl
                ],
                dtype=np.float64,
            )
            for k in range(1, len(fl) - 1):
                tri_2d_list.append([p_f[0], p_f[k], p_f[k + 1]])
                for ui, uvl in enumerate(uv_layers):
                    tri_uv_lists[ui].append([tuple(fl[0][uvl].uv), tuple(fl[k][uvl].uv), tuple(fl[k + 1][uvl].uv)])

        tri_2d_arr = np.asarray(tri_2d_list, dtype=np.float64) if tri_2d_list else np.zeros((0, 3, 2))
        tri_uv_arrs = [np.asarray(ul, dtype=np.float64) for ul in tri_uv_lists]

        bmesh.ops.delete(bm, geom=cl_bm_faces, context="FACES")
        outer_set = set(outer_bm_verts)
        orphans = [v for v in bm.verts if v.is_valid and not v.link_faces and v not in outer_set]
        if orphans:
            bmesh.ops.delete(bm, geom=orphans, context="VERTS")

        created_faces = []
        if cap_mode == "strip":
            for k in range((n_rim - 2) // 2):
                a, b, c, d = outer_bm_verts[k], outer_bm_verts[k + 1], outer_bm_verts[n_rim - 2 - k], outer_bm_verts[n_rim - 1 - k]
                if len({a, b, c, d}) == 4:
                    try:
                        nf_q = bm.faces.new((d, a, b, c))
                        nf_q.material_index = mat0
                        nf_q.smooth = smooth_flag
                        created_faces.append((nf_q, [outer_2d[n_rim - 1 - k], outer_2d[k], outer_2d[k + 1], outer_2d[n_rim - 2 - k]]))
                    except ValueError:
                        pass
            if n_rim % 2 == 1:
                k = (n_rim - 3) // 2
                a, b, c = outer_bm_verts[k + 1], outer_bm_verts[k + 2], outer_bm_verts[k + 3]
                if len({a, b, c}) == 3:
                    try:
                        nf_t = bm.faces.new((a, b, c))
                        nf_t.material_index = mat0
                        nf_t.smooth = smooth_flag
                        created_faces.append((nf_t, [outer_2d[k + 1], outer_2d[k + 2], outer_2d[k + 3]]))
                    except ValueError:
                        pass
        elif cap_mode == "ring_step":
            v_ring, f_ring = polar_spec
            vmap = {i: outer_bm_verts[i] for i in range(n_rim)}
            for i in range(n_rim, len(v_ring)):
                p3i = origin + u_axis * float(v_ring[i][0]) + v_axis * float(v_ring[i][1])
                vmap[i] = bm.verts.new(Vector((float(p3i[0]), float(p3i[1]), float(p3i[2]))))
            for fp in f_ring:
                bvs = tuple(vmap[i] for i in fp)
                if len(set(bvs)) == len(bvs):
                    try:
                        nf_r = bm.faces.new(bvs)
                        nf_r.material_index = mat0
                        nf_r.smooth = smooth_flag
                        created_faces.append((nf_r, [v_ring[i] for i in fp]))
                    except ValueError:
                        pass
        else:
            l_arc, r_arc, l_end, r_start, cl_pt, cr_pt = polar_spec
            p3l = origin + u_axis * float(cl_pt[0]) + v_axis * float(cl_pt[1])
            p3r = origin + u_axis * float(cr_pt[0]) + v_axis * float(cr_pt[1])
            vl = bm.verts.new(Vector((float(p3l[0]), float(p3l[1]), float(p3l[2]))))
            vr = bm.verts.new(Vector((float(p3r[0]), float(p3r[1]), float(p3r[2]))))

            def _emit_f(bvs, p2s):
                if len(set(bvs)) == len(bvs):
                    try:
                        nf_o = bm.faces.new(bvs)
                        nf_o.material_index = mat0
                        nf_o.smooth = smooth_flag
                        created_faces.append((nf_o, p2s))
                    except ValueError:
                        pass

            for j in range(0, len(l_arc) - 2, 2):
                i0, i1, i2 = l_arc[j], l_arc[j + 1], l_arc[j + 2]
                _emit_f((vl, outer_bm_verts[i0], outer_bm_verts[i1], outer_bm_verts[i2]), [cl_pt, outer_2d[i0], outer_2d[i1], outer_2d[i2]])
            _emit_f((vl, outer_bm_verts[l_arc[-1]], outer_bm_verts[l_arc[0]]), [cl_pt, outer_2d[l_arc[-1]], outer_2d[l_arc[0]]])

            for j in range(0, len(r_arc) - 2, 2):
                i0, i1, i2 = r_arc[j], r_arc[j + 1], r_arc[j + 2]
                _emit_f((vr, outer_bm_verts[i0], outer_bm_verts[i1], outer_bm_verts[i2]), [cr_pt, outer_2d[i0], outer_2d[i1], outer_2d[i2]])
            if (len(r_arc) - 1) % 2 == 1:
                i0, i1 = r_arc[-2], r_arc[-1]
                _emit_f((vr, outer_bm_verts[i0], outer_bm_verts[i1]), [cr_pt, outer_2d[i0], outer_2d[i1]])
            _emit_f((vr, outer_bm_verts[r_arc[-1]], outer_bm_verts[r_arc[0]]), [cr_pt, outer_2d[r_arc[-1]], outer_2d[r_arc[0]]])

            for k in range(l_end, r_start):
                ia, ib, ic, id_ = n_rim - k, k, k + 1, n_rim - k - 1
                _emit_f(
                    (outer_bm_verts[ia], outer_bm_verts[ib], outer_bm_verts[ic], outer_bm_verts[id_]),
                    [outer_2d[ia], outer_2d[ib], outer_2d[ic], outer_2d[id_]],
                )

        if uv_layers:
            for nf_obj, p2s in created_faces:
                for lp, p2 in zip(nf_obj.loops, p2s):
                    uvs = _sample_uv_barycentric(p2, tri_2d_arr, tri_uv_arrs)
                    for uvl, uv_xy in zip(uv_layers, uvs):
                        lp[uvl].uv = uv_xy
        cleaned += 1

    bm.normal_update()
    return cleaned


def _try_star_quad_fill_2d(o2: np.ndarray) -> tuple[list[np.ndarray], list[tuple[int, ...]]] | None:
    """Fill a star-shaped 2D polygon (CCW) with clean low-valence radial quads (0 star poles)."""
    n = len(o2)
    if n < 5:
        return None
    lo, hi = o2.min(axis=0), o2.max(axis=0)
    cands = [o2.mean(axis=0), 0.5 * (lo + hi)]
    for gx in (0.25, 0.5, 0.75):
        for gy in (0.25, 0.5, 0.75):
            cands.append(np.array([lo[0] + gx * (hi[0] - lo[0]), lo[1] + gy * (hi[1] - lo[1])], dtype=np.float64))
    best_c = None
    best_a = -1.0
    for cc in cands:
        if not all(_orient2d(cc, o2[k], o2[(k + 1) % n]) > 1e-11 for k in range(n)):
            continue
        wa = min(_tri_min_angle(cc, o2[k], o2[(k + 1) % n]) for k in range(n))
        if wa > best_a:
            best_a = wa
            best_c = cc
    if best_c is None:
        return None

    verts = [p.copy() for p in o2]
    cur = list(range(n))
    faces: list[tuple[int, ...]] = []

    if n <= 12:
        cid = len(verts)
        verts.append(best_c.copy())
        for st in (0, 1):
            ff = []
            for k in range(0, n - (n % 2), 2):
                ff.append((cid, cur[(st + k) % n], cur[(st + k + 1) % n], cur[(st + k + 2) % n]))
            if n % 2 == 1:
                ff.append((cid, cur[(st + n - 1) % n], cur[st % n]))
            ok_q = True
            for fp in ff:
                if len(fp) == 4:
                    pq = np.array([verts[i] for i in fp], dtype=np.float64)
                    if not _is_good_quad_2d(pq, min_angle_deg=15.0, max_angle_deg=172.0):
                        ok_q = False
                        break
            if ok_q:
                return verts, ff
        return None

    while len(cur) > 12:
        nc = len(cur)
        step = 3 if nc >= 28 else 2
        m = max(6, nc // step)
        if m % 2 == 1:
            m += 1
        anc = [int(round(k * nc / m)) % nc for k in range(m)]
        in_r = []
        for k in range(m):
            p_in = 0.68 * verts[cur[anc[k]]] + 0.32 * best_c
            vid = len(verts)
            verts.append(p_in)
            in_r.append(vid)
        for k in range(m):
            i0, i1 = anc[k], anc[(k + 1) % m]
            ch = [cur[i0]]
            idx = i0
            while idx != i1:
                idx = (idx + 1) % nc
                ch.append(cur[idx])
            p, q = in_r[k], in_r[(k + 1) % m]
            l_ch = len(ch) - 1
            if l_ch == 1:
                faces.append((ch[0], ch[1], q, p))
            elif l_ch == 2:
                faces.append((ch[0], ch[1], q, p))
                faces.append((ch[1], ch[2], q))
            elif l_ch == 3:
                faces.append((ch[0], ch[1], p))
                faces.append((ch[1], ch[2], q, p))
                faces.append((ch[2], ch[3], q))
            else:
                mc = l_ch // 2
                for j in range(mc):
                    faces.append((ch[j], ch[j + 1], p))
                faces.append((ch[mc], q, p))
                for j in range(mc, l_ch):
                    faces.append((ch[j], ch[j + 1], q))
        cur = in_r

    m = len(cur)
    if m == 3:
        faces.append((cur[0], cur[1], cur[2]))
    elif m == 4:
        faces.append((cur[0], cur[1], cur[2], cur[3]))
    elif m <= 12:
        cid = len(verts)
        verts.append(best_c.copy())
        for k in range(0, m - (m % 2), 2):
            faces.append((cid, cur[k], cur[(k + 1) % m], cur[(k + 2) % m]))
        if m % 2 == 1:
            faces.append((cid, cur[m - 1], cur[0]))
    return verts, faces


def _clean_single_loop_flat_islands_guarded(bm, flat_deg: float = 1.0, preserve_uvs: bool = True) -> int:
    """Replace redundant flat interior vertices inside single-loop planar islands using
    0-interior-vert parallel quad strips, guarded Lawson+quad-merge, or low-valence star quads.

    Preserves every boundary vertex intact (zero T-junctions, 0.000 mm geometric deviation)
    and guards each replacement against slivers, star poles, and n-gons.
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    bm.verts.index_update()
    bm.faces.index_update()
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    polys = [tuple(v.index for v in f.verts) for f in bm.faces]
    mats = [f.material_index for f in bm.faces]
    nf = len(polys)
    if nf < 2:
        return 0

    fn = np.array(
        [tuple(f.normal.normalized()) if f.normal.length > 0.5 else (0.0, 0.0, 0.0) for f in bm.faces],
        dtype=np.float64,
    )
    ef: dict[tuple[int, int], list[int]] = {}
    for fi, p in enumerate(polys):
        mp = len(p)
        for k in range(mp):
            u, v = p[k], p[(k + 1) % mp]
            ef.setdefault((u, v) if u <= v else (v, u), []).append(fi)
    adj: list[list[int]] = [[] for _ in range(nf)]
    for fids in ef.values():
        if len(fids) == 2 and mats[fids[0]] == mats[fids[1]]:
            adj[fids[0]].append(fids[1])
            adj[fids[1]].append(fids[0])

    def _eval_2d(verts_2d, faces_2d, n_rim):
        v_a = np.array([[p[0], p[1], 0.0] for p in verts_2d], dtype=np.float64)
        t_a, ow_a = topo_audit._fan_polys(faces_2d)
        sl_a = topo_audit.sliver_triangles(v_a, t_a)
        gq_a = topo_audit._good_quad_polys(v_a, faces_2d)
        bad_sl = sum(1 for i in np.flatnonzero(sl_a["mask"]) if int(ow_a[i]) not in gq_a)
        ar_a = topo_audit.face_arity_stats(faces_2d)
        rim_es = {(i, (i + 1) % n_rim) for i in range(n_rim)} | {((i + 1) % n_rim, i) for i in range(n_rim)}
        int_deg: dict[int, int] = {}
        for fp in faces_2d:
            mf = len(fp)
            for k in range(mf):
                a, b = fp[k], fp[(k + 1) % mf]
                if (a, b) not in rim_es:
                    int_deg[a] = int_deg.get(a, 0) + 1
                    int_deg[b] = int_deg.get(b, 0) + 1
        max_rim_add = max((int_deg.get(i, 0) for i in range(n_rim)), default=0) // 2
        max_int_deg = max((int_deg.get(i, 0) for i in range(n_rim, len(verts_2d))), default=0) // 2
        return bad_sl, float(ar_a["quad_rate"]), len(verts_2d) - n_rim, max_rim_add, max_int_deg

    cos_flat = math.cos(math.radians(float(flat_deg)))
    uv_layers = list(bm.loops.layers.uv) if preserve_uvs else []
    vis = [False] * nf
    specs = []

    for sf in range(nf):
        if vis[sf] or np.linalg.norm(fn[sf]) < 0.5:
            continue
        n0 = fn[sf]
        m0 = mats[sf]
        q = deque([sf])
        vis[sf] = True
        cl = []
        while q:
            c = q.popleft()
            cl.append(c)
            for nb in adj[c]:
                if not vis[nb] and mats[nb] == m0 and float(np.dot(fn[nb], n0)) >= cos_flat:
                    vis[nb] = True
                    q.append(nb)
        if len(cl) < 2:
            continue
        loops = _extract_oriented_loops(cl, polys)
        if len(loops) != 1:
            continue
        ol = loops[0]
        n_rim = len(ol)
        if n_rim < 4 or n_rim > 160:
            continue
        n_int = len({v for fi in cl for v in polys[fi]} - set(ol))
        has_tris = any(len(polys[fi]) == 3 for fi in cl)
        if n_int == 0 and not has_tris:
            continue

        org, ux, vx, _ = _dominant_plane_frame(pts, cl, polys, ol)
        o2 = np.column_stack([(pts[ol] - org) @ ux, (pts[ol] - org) @ vx])
        if _signed_area_2d(o2) < 0.0:
            vx = -vx
            o2 = np.column_stack([(pts[ol] - org) @ ux, (pts[ol] - org) @ vx])
        span = max(float(np.linalg.norm(o2.max(axis=0) - o2.min(axis=0))), 1e-9)
        is_conv = all(
            _orient2d(o2[(i - 1) % n_rim], o2[i], o2[(i + 1) % n_rim]) >= -1e-6 * span * span
            for i in range(n_rim)
        )

        cand_v = None
        cand_f = None
        # 1. Convex 4-gon or <=24 parallel quad strip (0 interior verts, ~100% quads)
        if n_rim == 4 and is_conv:
            cand_v, cand_f = [p.copy() for p in o2], [(0, 1, 2, 3)]
        elif is_conv and n_rim <= 24:
            ctr = o2.mean(axis=0)
            cov = (o2 - ctr).T @ (o2 - ctr)
            _, vecs = np.linalg.eigh(cov)
            proj = (o2 - ctr) @ vecs[:, 1]
            for st in (int(np.argmin(proj)), 0, 1):
                rot = list(range(n_rim))[st:] + list(range(n_rim))[:st]
                ff = [(rot[n_rim - 1 - k], rot[k], rot[k + 1], rot[n_rim - 2 - k]) for k in range((n_rim - 2) // 2)]
                if n_rim % 2 == 1:
                    k = (n_rim - 3) // 2
                    ff.append((rot[k + 1], rot[k + 2], rot[k + 3]))
                bsl, _qr, _ni, mra, _mid = _eval_2d(o2, ff, n_rim)
                if bsl == 0 and mra <= 3:
                    cand_v, cand_f = [p.copy() for p in o2], ff
                    break

        # 2. Star-shaped 1-center radial quads for <=12-vert concave stars (e.g., Torx recesses -> 100% quads!)
        if cand_f is None and n_rim <= 12 and n_int >= 2:
            st_r = _try_star_quad_fill_2d(o2)
            if st_r is not None:
                sv, sf_f = st_r
                bsl, qr, n_new, mra, mid = _eval_2d(sv, sf_f, n_rim)
                if bsl == 0 and n_new < n_int and mra <= 3 and mid <= 6 and qr >= 0.80:
                    cand_v, cand_f = sv, sf_f

        # 3. Ear-clip + Lawson + quad-merge (0 interior verts!) for general non-convex/subdivided islands
        if cand_f is None and n_int >= 1:
            pmap = {i: o2[i] for i in range(n_rim)}
            tris = _ear_clip_ccw(list(range(n_rim)), pmap)
            if tris:
                tris = _lawson_angle_flips(tris, pmap)
                ff = _merge_2d_tris_to_quads(tris, pmap)
                bsl, qr, _ni, mra, _mid = _eval_2d(o2, ff, n_rim)
                if bsl == 0 and mra <= 3 and qr >= 0.40:
                    cand_v, cand_f = [p.copy() for p in o2], ff

        # 4. Star-shaped shrunk-ring fallback for dense rounded/pad islands (20..120 rim verts)
        if cand_f is None and n_int >= 8:
            st_r = _try_star_quad_fill_2d(o2)
            if st_r is not None:
                sv, sf_f = st_r
                bsl, qr, n_new, mra, mid = _eval_2d(sv, sf_f, n_rim)
                if bsl == 0 and n_new < n_int * 0.5 and mra <= 3 and mid <= 6 and qr >= 0.45:
                    cand_v, cand_f = sv, sf_f

        if cand_f is not None:
            specs.append(([bm.faces[fi] for fi in cl], [bm.verts[vi] for vi in ol], org, ux, vx, m0, cand_v, cand_f))

    replaced = 0
    for cl_f, ol_v, org, ux, vx, m0, new_v2, new_f in specs:
        cl_f = [f for f in cl_f if f.is_valid]
        if not cl_f or any(not v.is_valid for v in ol_v):
            continue
        sm = any(f.smooth for f in cl_f)
        tri_2d_list = []
        tri_uv_lists = [[] for _ in uv_layers]
        if uv_layers:
            for f in cl_f:
                fl = list(f.loops)
                p_f = np.array(
                    [
                        [
                            float(np.dot(np.array(lp.vert.co) - org, ux)),
                            float(np.dot(np.array(lp.vert.co) - org, vx)),
                        ]
                        for lp in fl
                    ],
                    dtype=np.float64,
                )
                for k in range(1, len(fl) - 1):
                    tri_2d_list.append([p_f[0], p_f[k], p_f[k + 1]])
                    for ui, uvl in enumerate(uv_layers):
                        tri_uv_lists[ui].append([tuple(fl[0][uvl].uv), tuple(fl[k][uvl].uv), tuple(fl[k + 1][uvl].uv)])
        tri_2d_arr = np.asarray(tri_2d_list, dtype=np.float64) if tri_2d_list else np.zeros((0, 3, 2))
        tri_uv_arrs = [np.asarray(ul, dtype=np.float64) for ul in tri_uv_lists]

        bmesh.ops.delete(bm, geom=cl_f, context="FACES")
        vmap = {i: ol_v[i] for i in range(len(ol_v))}
        for i in range(len(ol_v), len(new_v2)):
            p3 = org + ux * float(new_v2[i][0]) + vx * float(new_v2[i][1])
            vmap[i] = bm.verts.new(Vector((float(p3[0]), float(p3[1]), float(p3[2]))))

        uv_cache: dict[int, list[tuple[float, float]]] = {}
        for fp in new_f:
            bvs = [vmap[i] for i in fp]
            if len(set(bvs)) != len(bvs):
                continue
            try:
                nf_o = bm.faces.new(bvs)
            except ValueError:
                continue
            nf_o.material_index = m0
            nf_o.smooth = sm
            if uv_layers:
                for lp, vid in zip(nf_o.loops, fp):
                    uvs = uv_cache.get(vid)
                    if uvs is None:
                        uvs = _sample_uv_barycentric(new_v2[vid], tri_2d_arr, tri_uv_arrs)
                        uv_cache[vid] = uvs
                    for uvl, uv_xy in zip(uv_layers, uvs):
                        lp[uvl].uv = uv_xy
        replaced += 1

    loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bm.normal_update()
    return replaced


def clean_quad_strips_and_caps(
    obj,
    flat_deg: float = 1.0,
    sharp_deg: float = 30.0,
    preserve_uvs: bool = True,
    sync_seams: bool = True,
    max_passes: int = 8,
) -> dict:
    """Non-destructive quad-preserving cleanup for hard-surface CAD assemblies.

    1. Joins coplanar/smooth wall triangles into clean quads (respecting sharp/material borders).
    2. Dissolves strictly coplanar redundant quad-grid edge loops (guarded against sliver/quad regression).
    3. Cleans redundant single-loop flat islands and convex/circular caps (parallel strips,
       1-center radial quads, or concentric 3:1/2:1 step-down rings).
    4. Synchronizes sharp edges <-> UV seams.
    """
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    tris_before = sum(max(0, len(f.verts) - 2) for f in bm.faces)

    # Helper to measure bad slivers, quad rate, n-gons, and flat interior count for regression guard
    def _bm_quality(bmesh_ref):
        bmesh_ref.verts.index_update()
        v_a = np.array([tuple(v.co) for v in bmesh_ref.verts], dtype=np.float64)
        p_a = [tuple(v.index for v in f.verts) for f in bmesh_ref.faces]
        if not p_a:
            return 0, 1.0, 0, 0.0
        t_a, ow_a = topo_audit._fan_polys(p_a)
        sl_a = topo_audit.sliver_triangles(v_a, t_a)
        gq_a = topo_audit._good_quad_polys(v_a, p_a)
        bad_s = sum(1 for i in np.flatnonzero(sl_a["mask"]) if int(ow_a[i]) not in gq_a)
        ar_a = topo_audit.face_arity_stats(p_a)
        po_a = topo_audit.pole_valence(v_a, p_a)
        return bad_s, float(ar_a["quad_rate"]), int(ar_a["ngons"]), float(po_a["star_pole_rate"])

    bm.normal_update()
    _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    sl_before, q_before, _ng_before, pole_before = _bm_quality(bm)

    # Step 1: Join coplanar/smooth triangles into clean quads (guarded)
    raw_tris = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
    if len(raw_tris) >= 2:
        bm_jt = bm.copy()
        jt_tris = [f for f in bm_jt.faces if f.is_valid and len(f.verts) == 3]
        bmesh.ops.join_triangles(
            bm_jt,
            faces=jt_tris,
            cmp_seam=False,
            cmp_sharp=True,
            cmp_uvs=False,
            cmp_vcols=False,
            cmp_materials=True,
            angle_face_threshold=math.radians(min(25.0, sharp_deg)),
            angle_shape_threshold=math.radians(60.0),
        )
        bm_jt.normal_update()
        sl_jt, q_jt, ng_jt, pole_jt = _bm_quality(bm_jt)
        if ng_jt == 0 and sl_jt <= sl_before and q_jt >= q_before and pole_jt <= pole_before + 0.005:
            bm.free()
            bm = bm_jt
            sl_before, q_before, pole_before = sl_jt, q_jt, pole_jt
        else:
            bm_jt.free()

    # Step 2: Guard coplanar quad loop dissolution (try UV-preserving first, then fallback if UV seams block it)
    bm_loop = bm.copy()
    loops_dissolved = _dissolve_coplanar_quad_loops(bm_loop, flat_deg=flat_deg, preserve_uvs=preserve_uvs, max_passes=max(max_passes, 32))
    if preserve_uvs:
        loops_extra = _dissolve_coplanar_quad_loops(bm_loop, flat_deg=flat_deg, preserve_uvs=False, max_passes=max(max_passes, 32))
        loops_dissolved += loops_extra
    if loops_dissolved > 0:
        sl_after, q_after, ng_after, pole_after = _bm_quality(bm_loop)
        if ng_after == 0 and sl_after <= sl_before + 1 and (q_after >= 0.78 or q_after >= q_before - 0.02) and pole_after <= max(0.02, pole_before + 0.005):
            bm.free()
            bm = bm_loop
            sl_before, q_before, pole_before = sl_after, q_after, pole_after
        else:
            bm_loop.free()
            loops_dissolved = 0
    else:
        bm_loop.free()

    # Step 3: Guarded single-loop flat island cleanup (re-meshes flat interior grids without changing boundaries)
    bm_isl = bm.copy()
    islands_cleaned = _clean_single_loop_flat_islands_guarded(bm_isl, flat_deg=flat_deg, preserve_uvs=preserve_uvs)
    if islands_cleaned > 0:
        sl_i, q_i, ng_i, pole_i = _bm_quality(bm_isl)
        if ng_i == 0 and sl_i <= sl_before and (q_i >= 0.76 or q_i >= q_before) and pole_i <= max(0.02, pole_before + 0.005):
            bm.free()
            bm = bm_isl
            sl_before, q_before, pole_before = sl_i, q_i, pole_i
        else:
            bm_isl.free()
            islands_cleaned = 0
    else:
        bm_isl.free()

    # Step 4: Clean dense convex/circular caps (e.g. 48..160-seg recessed fastener bottom caps)
    small_caps_pre = _clean_triangulated_or_dense_convex_caps(bm, flat_deg=flat_deg, preserve_uvs=preserve_uvs)
    dense_caps = islands_cleaned
    small_caps_post = 0

    # Remove any loose verts
    loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")

    bm.normal_update()
    sharp_count, seam_count = (0, 0)
    if sync_seams:
        sharp_count, seam_count = _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)

    tris_after = sum(max(0, len(f.verts) - 2) for f in bm.faces)
    bm.to_mesh(obj.data)
    bm.free()
    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()

    return {
        "tris_before": tris_before,
        "tris_after": tris_after,
        "loop_edges_dissolved": loops_dissolved,
        "caps_cleaned": small_caps_pre + dense_caps + small_caps_post,
        "sharp_edges": sharp_count,
        "seam_edges": seam_count,
    }


def _mark_sharp_and_seams(bm, sharp_deg: float = 30.0) -> tuple[int, int]:
    """Mark edges >= sharp_deg (or boundary) as sharp (smooth=False) and UV seams."""
    cos_lim = math.cos(math.radians(float(sharp_deg)))
    sharp_count = 0
    seam_count = 0
    for e in bm.edges:
        if not e.is_valid:
            continue
        is_sharp = (not e.smooth) or e.is_boundary
        if not is_sharp and len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_lim:
                is_sharp = True
        if is_sharp:
            e.smooth = False
            e.seam = True
            sharp_count += 1
        if e.seam:
            seam_count += 1
    return sharp_count, seam_count


# ---------------------------------------------------------------------------
# Watertight BVH-clamped planar island, quad-strip & curved star-pole cleanup
# ---------------------------------------------------------------------------


def _clean_wire_edges_bm(bm) -> None:
    """Remove any 0-face wire edges and orphan vertices from `bm`."""
    wires = [e for e in bm.edges if e.is_valid and not e.link_faces]
    for e in wires:
        if e.is_valid:
            bm.edges.remove(e)
    loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
    for v in loose:
        if v.is_valid:
            bm.verts.remove(v)


def _tri_is_sliver_3d(p0: np.ndarray, p1: np.ndarray, p2: np.ndarray) -> bool:
    e0, e1, e2 = p1 - p0, p2 - p1, p0 - p2
    l0 = float(np.linalg.norm(e0))
    l1 = float(np.linalg.norm(e1))
    l2 = float(np.linalg.norm(e2))
    longest = max(l0, l1, l2)
    area = 0.5 * float(np.linalg.norm(np.cross(e0, -e2)))
    if area <= 1e-12:
        return True
    if (longest * longest) / (2.0 * area) <= 19.5:
        return False

    def _ang(u, v, lu, lv):
        return math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(u, v)) / max(lu * lv, 1e-24)))))

    return min(_ang(e0, -e2, l0, l2), _ang(-e0, e1, l0, l1), _ang(-e1, e2, l1, l2)) < 8.5


def _quad_is_sliver_3d(pts4: np.ndarray) -> bool:
    n0 = np.cross(pts4[1] - pts4[0], pts4[2] - pts4[0])
    n1 = np.cross(pts4[2] - pts4[0], pts4[3] - pts4[0])
    ln0 = float(np.linalg.norm(n0))
    ln1 = float(np.linalg.norm(n1))
    good = False
    if ln0 > 1e-12 and ln1 > 1e-12 and float(np.dot(n0 / ln0, n1 / ln1)) >= math.cos(math.radians(20.0)):
        good = True
        cos_c = math.cos(math.radians(50.0))
        for k in range(4):
            ep = pts4[(k - 1) % 4] - pts4[k]
            en = pts4[(k + 1) % 4] - pts4[k]
            lp = float(np.linalg.norm(ep))
            ln = float(np.linalg.norm(en))
            if lp <= 1e-12 or ln <= 1e-12 or abs(float(np.dot(ep / lp, en / ln))) > cos_c:
                good = False
                break
    if good:
        return False
    return _tri_is_sliver_3d(pts4[0], pts4[1], pts4[2]) or _tri_is_sliver_3d(pts4[0], pts4[2], pts4[3])


def _poly_is_sliver_3d(pts_list) -> bool:
    if len(pts_list) == 3:
        return _tri_is_sliver_3d(pts_list[0], pts_list[1], pts_list[2])
    if len(pts_list) == 4:
        return _quad_is_sliver_3d(np.asarray(pts_list, dtype=np.float64))
    return True


def _is_curved_vert_bm(v, cos_flat: float) -> bool:
    fs = [f for f in v.link_faces if f.normal.length > 0.5]
    if len(fs) < 2:
        return False
    n0 = fs[0].normal
    return any(f.normal.dot(n0) < cos_flat for f in fs[1:])


def _quad_merge_verts_ccw_bm(e) -> tuple:
    f0, f1 = e.link_faces
    v0, v1 = e.verts[0], e.verts[1]
    l0 = [l.vert for l in f0.loops]
    l1 = [l.vert for l in f1.loops]
    i0 = l0.index(v0)
    if l0[(i0 + 1) % 4] == v1:
        a, b = l0[(i0 + 2) % 4], l0[(i0 + 3) % 4]
        j1 = l1.index(v1)
        c, d = l1[(j1 + 2) % 4], l1[(j1 + 3) % 4]
    else:
        i1 = l0.index(v1)
        a, b = l0[(i1 + 2) % 4], l0[(i1 + 3) % 4]
        j0 = l1.index(v0)
        c, d = l1[(j0 + 2) % 4], l1[(j0 + 3) % 4]
    return (b, c, d, a)


def _atomic_replace_faces_bm(bm, del_faces, new_polys, mat_idx: int, smooth: bool, uv_layers, drop_verts=()) -> bool:
    """Atomically replace `del_faces` with `new_polys`, enforcing zero new open/non-manifold edges and wire cleanup."""
    import bmesh  # noqa: PLC0415

    touch_vs = {v for f in del_faces for v in f.verts}
    b_before = sum(1 for v in touch_vs for e in v.link_edges if e.is_valid and e.is_boundary)
    old_specs = [(tuple(f.verts), f.material_index, f.smooth) for f in del_faces]
    vm_list = []
    for uv in uv_layers:
        vm = {}
        for ff in del_faces:
            for l in ff.loops:
                vm[l.vert] = l[uv].uv.copy()
        vm_list.append(vm)

    del_set = set(del_faces)
    int_edges = list({e for f in del_faces for e in f.edges if all(lf in del_set for lf in e.link_faces)})
    bmesh.ops.delete(bm, geom=del_faces, context="FACES_ONLY")
    for ie in int_edges:
        if ie.is_valid and not ie.link_faces:
            bm.edges.remove(ie)

    created_ok = []
    failed = False
    for poly in new_polys:
        try:
            nf = bm.faces.new(poly)
            nf.material_index = mat_idx
            nf.smooth = smooth
            created_ok.append(nf)
        except ValueError:
            failed = True
            break

    if not failed:
        b_after = sum(1 for v in touch_vs if v.is_valid for e in v.link_edges if e.is_valid and e.is_boundary)
        non_man = any(len(e.link_faces) > 2 for f in created_ok for e in f.edges)
        if b_after > b_before or non_man:
            failed = True

    if failed:
        if created_ok:
            new_es = list({e for f in created_ok for e in f.edges})
            bmesh.ops.delete(bm, geom=created_ok, context="FACES_ONLY")
            for ne in new_es:
                if ne.is_valid and not ne.link_faces:
                    bm.edges.remove(ne)
        for bvs_o, mat_o, sm_o in old_specs:
            nfo = bm.faces.new(bvs_o)
            nfo.material_index = mat_o
            nfo.smooth = sm_o
            for uv, vm in zip(uv_layers, vm_list):
                for l in nfo.loops:
                    if l.vert in vm:
                        l[uv].uv = vm[l.vert]
        return False

    for dv in drop_verts:
        if dv.is_valid and not dv.link_faces:
            for de in list(dv.link_edges):
                if de.is_valid and not de.link_faces:
                    bm.edges.remove(de)
            if dv.is_valid and not dv.link_faces:
                bm.verts.remove(dv)
    for nf in created_ok:
        for uv, vm in zip(uv_layers, vm_list):
            for l in nf.loops:
                if l.vert in vm:
                    l[uv].uv = vm[l.vert]
    return True


def _join_coplanar_tris_atomic(bm, flat_deg: float = 1.0, sharp_deg: float = 30.0) -> int:
    """Greedily pair coplanar non-sliver triangles into clean quads, prioritizing high-valence vertices."""
    cos_flat = math.cos(math.radians(float(flat_deg)))
    bm.normal_update()
    _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    uv_layers = list(bm.loops.layers.uv)
    merged = 0
    while True:
        cands = []
        for e in bm.edges:
            if not e.is_valid or e.is_boundary or not e.smooth or e.seam or len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces
            if len(f0.verts) != 3 or len(f1.verts) != 3 or f0.material_index != f1.material_index:
                continue
            if f0.normal.length < 0.5 or f1.normal.length < 0.5 or f0.normal.dot(f1.normal) < cos_flat:
                continue
            v0, v1 = e.verts[0], e.verts[1]
            l0, l1 = list(f0.verts), list(f1.verts)
            i0 = l0.index(v0)
            if l0[(i0 + 1) % 3] == v1:
                a = l0[(i0 + 2) % 3]
                j1 = l1.index(v1)
                b = l1[(j1 + 2) % 3]
                qvs = (v0, b, v1, a)
            else:
                i1 = l0.index(v1)
                a = l0[(i1 + 2) % 3]
                j0 = l1.index(v0)
                b = l1[(j0 + 2) % 3]
                qvs = (v1, b, v0, a)
            if len(set(qvs)) != 4:
                continue
            p4 = np.array([tuple(x.co) for x in qvs], dtype=np.float64)
            n_ref = np.array(tuple(f0.normal.normalized()), dtype=np.float64)
            ok_q = True
            min_ang = 180.0
            for k in range(4):
                u = p4[(k - 1) % 4] - p4[k]
                w = p4[(k + 1) % 4] - p4[k]
                lu = float(np.linalg.norm(u))
                lw = float(np.linalg.norm(w))
                if lu <= 1e-12 or lw <= 1e-12:
                    ok_q = False
                    break
                cr = np.cross(w, u)
                lcr = float(np.linalg.norm(cr))
                if lcr <= 1e-12 or float(np.dot(cr / lcr, n_ref)) < 0.9:
                    ok_q = False
                    break
                ang = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(u, w)) / (lu * lw)))))
                if ang < 12.0 or ang > 170.0:
                    ok_q = False
                    break
                min_ang = min(min_ang, ang)
            if not ok_q or _quad_is_sliver_3d(p4):
                continue
            star_bonus = (1 if len(v0.link_edges) >= 6 else 0) + (1 if len(v1.link_edges) >= 6 else 0)
            cands.append((star_bonus, min_ang, e, f0, f1, qvs))
        if not cands:
            break
        cands.sort(key=lambda x: (-x[0], -x[1]))
        used_f = set()
        did = 0
        for _sb, _ma, e, f0, f1, qvs in cands:
            if not (e.is_valid and f0.is_valid and f1.is_valid) or f0 in used_f or f1 in used_f:
                continue
            used_f.add(f0)
            used_f.add(f1)
            if _atomic_replace_faces_bm(bm, [f0, f1], [qvs], f0.material_index, f0.smooth, uv_layers):
                did += 1
                merged += 1
        if did == 0:
            break
        bm.normal_update()
    _clean_wire_edges_bm(bm)
    return merged


def _offload_curved_star_poles_bvh(
    bm,
    ref_bvh,
    mm_per_unit: float = 1000.0,
    max_dev_mm: float = 0.025,
    max_dihedral_deg: float = 15.0,
    sharp_deg: float = 30.0,
    max_iters: int = 96,
) -> int:
    """Reduce valence >= 6 curved star poles by locally re-splitting smooth adjacent face pairs within `max_dev_mm`."""
    cos_dih = math.cos(math.radians(float(max_dihedral_deg)))
    cos_audit = math.cos(math.radians(1.0))
    max_dev_u = float(max_dev_mm) / max(float(mm_per_unit), 1e-9)
    fixed = 0
    for _ in range(max_iters):
        bm.normal_update()
        _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
        uv_layers = list(bm.loops.layers.uv)
        did = False
        for v in bm.verts:
            if not v.is_valid or len(v.link_edges) < 6 or not _is_curved_vert_bm(v, cos_audit):
                continue
            for e in list(v.link_edges):
                if not e.is_valid or not e.smooth or e.seam or e.is_boundary or len(e.link_faces) != 2:
                    continue
                f0, f1 = e.link_faces
                if f0.material_index != f1.material_index or len(f0.verts) > 4 or len(f1.verts) > 4:
                    continue
                if f0.normal.length < 0.5 or f1.normal.length < 0.5 or f0.normal.dot(f1.normal) < cos_dih:
                    continue
                ov = e.other_vert(v)
                n_ref = np.array(tuple((f0.normal + f1.normal).normalized()), dtype=np.float64)
                l0 = list(f0.verts)
                l1 = list(f1.verts)
                i0 = l0.index(v)
                if l0[(i0 + 1) % len(l0)] == ov:
                    c0 = [l0[(i0 + 2 + k) % len(l0)] for k in range(len(l0) - 2)]
                    j1 = l1.index(v)
                    c1 = [l1[(j1 + 1 + k) % len(l1)] for k in range(len(l1) - 2)]
                    poly = [v] + c1 + [ov] + c0
                else:
                    c0 = [l0[(i0 + 1 + k) % len(l0)] for k in range(len(l0) - 2)]
                    j1 = l1.index(ov)
                    c1 = [l1[(j1 + 1 + k) % len(l1)] for k in range(len(l1) - 2)]
                    poly = [v] + c0 + [ov] + c1
                m = len(poly)
                if len(set(poly)) != m or m not in (4, 5, 6):
                    continue
                best_split = None
                for a in range(1, m - 1):
                    for b in range(a + 2, m):
                        fA = poly[: a + 1] + poly[b:]
                        fB = poly[a : b + 1]
                        if len(fA) not in (3, 4) or len(fB) not in (3, 4):
                            continue
                        va, vb = poly[a], poly[b]
                        if bm.edges.get((va, vb)) is not None:
                            continue
                        if (_is_curved_vert_bm(va, cos_audit) and len(va.link_edges) >= 5) or (
                            _is_curved_vert_bm(vb, cos_audit) and len(vb.link_edges) >= 5
                        ):
                            continue
                        _l, _n, _i, dist = ref_bvh.find_nearest(0.5 * (va.co + vb.co))
                        if dist is not None and dist > max_dev_u:
                            continue
                        ok_s = True
                        for fvs in (fA, fB):
                            p3 = [np.array(tuple(x.co)) for x in fvs]
                            for k in range(len(p3)):
                                cr = np.cross(p3[(k + 1) % len(p3)] - p3[k], p3[(k + 2) % len(p3)] - p3[(k + 1) % len(p3)])
                                lcr = float(np.linalg.norm(cr))
                                if lcr <= 1e-12 or float(np.dot(cr / lcr, n_ref)) < 0.7:
                                    ok_s = False
                                    break
                            if not ok_s or _poly_is_sliver_3d(p3):
                                ok_s = False
                                break
                        if not ok_s:
                            continue
                        n_q = (1 if len(fA) == 4 else 0) + (1 if len(fB) == 4 else 0)
                        sc = (n_q, -(len(va.link_edges) + len(vb.link_edges)))
                        if best_split is None or sc > best_split[0]:
                            best_split = (sc, fA, fB)
                if best_split is None:
                    continue
                _, fA, fB = best_split
                if _atomic_replace_faces_bm(bm, [f0, f1], [tuple(fA), tuple(fB)], f0.material_index, f0.smooth, uv_layers):
                    fixed += 1
                    did = True
                    break
            if did:
                break
        if not did:
            break
    _clean_wire_edges_bm(bm)
    bm.normal_update()
    return fixed


def _clean_single_loop_islands_bvh(
    bm,
    ref_bvh,
    mm_per_unit: float = 1000.0,
    max_dev_mm: float = 0.025,
    flat_deg: float = 0.95,
    max_rim: int = 200,
    min_quad_rate: float = 0.752,
) -> int:
    """Replace flat single-loop coplanar face islands (with redundant interior verts) with zero-interior-vert quad/tri fills."""
    from mathutils import Vector  # noqa: PLC0415

    cos_flat = math.cos(math.radians(float(flat_deg)))
    cos_audit = math.cos(math.radians(1.0))
    max_dev_u = float(max_dev_mm) / max(float(mm_per_unit), 1e-9)
    bm.normal_update()
    uv_layers = list(bm.loops.layers.uv)

    fw_set = set()
    for v in bm.verts:
        if not v.is_valid or v.is_boundary or len(v.link_faces) < 3 or len(v.link_edges) != len(v.link_faces):
            continue
        if any((not e.smooth) or e.seam for e in v.link_edges):
            continue
        fs = list(v.link_faces)
        n0 = fs[0].normal
        m0 = fs[0].material_index
        if n0.length < 0.5:
            continue
        if all(f.material_index == m0 and f.normal.length > 0.5 and f.normal.dot(n0) >= cos_flat for f in fs):
            fw_set.add(v)
    if not fw_set:
        return 0

    seen_f = set()
    islands = []
    for v in fw_set:
        for sf in v.link_faces:
            if sf in seen_f or sf.normal.length < 0.5:
                continue
            n0 = sf.normal.normalized()
            m0 = sf.material_index
            stack = [sf]
            isl = set()
            seen_f.add(sf)
            while stack:
                f = stack.pop()
                isl.add(f)
                for e in f.edges:
                    if e.is_boundary or not e.smooth or e.seam or len(e.link_faces) != 2:
                        continue
                    of = e.link_faces[0] if e.link_faces[1] == f else e.link_faces[1]
                    if (
                        of not in seen_f
                        and of.material_index == m0
                        and of.normal.length > 0.5
                        and of.normal.normalized().dot(n0) >= cos_flat
                    ):
                        seen_f.add(of)
                        stack.append(of)
            int_vs = [vv for vv in {u for f in isl for u in f.verts} if all(lf in isl for lf in vv.link_faces)]
            if len(int_vs) >= 1:
                islands.append((len(int_vs), isl, int_vs, n0, m0))

    bm.verts.index_update()
    bm.faces.index_update()
    islands.sort(key=lambda x: (-x[0], min(v.index for v in x[2])))
    total_removed = 0
    for _n_int, isl, int_vs, n0, m0 in islands:
        if any(not f.is_valid for f in isl):
            continue
        dir_next = {}
        bedge_count = 0
        ok_bnd = True
        bm.verts.index_update()
        bm.faces.index_update()
        for f in sorted(isl, key=lambda x: x.index):
            for l in f.loops:
                e = l.edge
                if sum(lf in isl for lf in e.link_faces) == 1:
                    va, vb = l.vert, l.link_loop_next.vert
                    if va in dir_next:
                        ok_bnd = False
                        break
                    dir_next[va] = vb
                    bedge_count += 1
            if not ok_bnd:
                break
        if not ok_bnd or bedge_count < 4 or bedge_count > max_rim:
            continue
        start = min(dir_next, key=lambda x: x.index)
        rim = [start]
        cur = dir_next[start]
        while cur != start and len(rim) <= bedge_count + 1:
            rim.append(cur)
            cur = dir_next.get(cur)
            if cur is None:
                break
        if cur != start or len(rim) != bedge_count:
            continue

        pts3 = np.array([tuple(v.co) for v in rim], dtype=np.float64)
        n_np = np.array(tuple(n0), dtype=np.float64)
        org = pts3.mean(axis=0)
        if float(np.max(np.abs((pts3 - org) @ n_np))) > max_dev_u:
            continue
        ref = np.array([1.0, 0.0, 0.0]) if abs(n_np[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        ux = np.cross(n_np, ref)
        ux /= max(float(np.linalg.norm(ux)), 1e-12)
        vx = np.cross(n_np, ux)
        vx /= max(float(np.linalg.norm(vx)), 1e-12)
        p2 = np.column_stack([(pts3 - org) @ ux, (pts3 - org) @ vx])
        area2 = _signed_area_2d(p2)
        if area2 <= 1e-12:
            continue
        nr = len(rim)
        pmap = {i: p2[i] for i in range(nr)}

        cands_ff = []
        # Candidate 1: Parallel quad strips started from sharp corners (turns rectangular fin walls into 100% quads)
        corners = []
        for i in range(nr):
            e1 = p2[i] - p2[(i - 1) % nr]
            e2 = p2[(i + 1) % nr] - p2[i]
            l1 = float(np.linalg.norm(e1))
            l2 = float(np.linalg.norm(e2))
            if l1 > 1e-12 and l2 > 1e-12 and float(np.dot(e1 / l1, e2 / l2)) < math.cos(math.radians(10.0)):
                corners.append(i)
        is_weak_convex = all(_orient2d(p2[(i - 1) % nr], p2[i], p2[(i + 1) % nr]) >= -1e-10 for i in range(nr))
        if is_weak_convex and corners:
            for st in corners:
                rot = [(st + k) % nr for k in range(nr)]
                ff_s = []
                ok_s = True
                for k in range((nr - 2) // 2):
                    q = (rot[nr - 1 - k], rot[k], rot[k + 1], rot[nr - 2 - k])
                    if any(_orient2d(p2[q[(j - 1) % 4]], p2[q[j]], p2[q[(j + 1) % 4]]) <= 1e-12 for j in range(4)):
                        ok_s = False
                        break
                    ff_s.append(q)
                if ok_s and nr % 2 == 1:
                    k = (nr - 3) // 2
                    t = (rot[k + 1], rot[k + 2], rot[k + 3])
                    if _orient2d(p2[t[0]], p2[t[1]], p2[t[2]]) <= 1e-12:
                        ok_s = False
                    else:
                        ff_s.append(t)
                if ok_s:
                    cands_ff.append(ff_s)

        # Candidate 1b (Wave B1 / v3): Rail-aligned orthogonal DP & stepped-fin decomposition
        # Eliminates giant diagonal Lawson fan spokes on beveled fin tops & stepped heatsink end-caps!
        p2_rail = p2
        if nr >= 12:
            try:
                import retopo_hardsurface as _rhs  # noqa: PLC0415

                # Align 2D projection to dominant straight boundary rails before orthogonal decomposition
                ed_t = np.roll(p2, -1, axis=0) - p2
                el_t = np.linalg.norm(ed_t, axis=1)
                th_rail = 0.0
                if float(el_t.sum()) > 1e-12:
                    aa = np.arctan2(ed_t[:, 1], ed_t[:, 0]) % (0.5 * math.pi)
                    c4 = float(np.sum(el_t * np.cos(4.0 * aa)))
                    s4 = float(np.sum(el_t * np.sin(4.0 * aa)))
                    if math.hypot(c4, s4) > 1e-12:
                        th_rail = 0.25 * (math.atan2(s4, c4) % (2.0 * math.pi))
                ct, st_r = math.cos(th_rail), math.sin(th_rail)
                p2_rail = np.column_stack([p2[:, 0] * ct + p2[:, 1] * st_r, -p2[:, 0] * st_r + p2[:, 1] * ct])
                pr_res = _rhs._build_parallel_rail_cap_2d(p2_rail)
                if pr_res is not None and len(pr_res[0]) == nr:
                    cands_ff.append(pr_res[1])
            except Exception:  # noqa: BLE001
                p2_rail = p2

        # Candidate 2: Collinear-safe max-min-angle ear clipping + Lawson flips + quad merge
        def _ear_clip_strict(loop_idxs, pm):
            rem = list(loop_idxs)
            tris_out = []

            def _cr(a, b, c):
                return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))

            def _in(p, a, b, c):
                return _cr(a, b, p) >= -1e-12 and _cr(b, c, p) >= -1e-12 and _cr(c, a, p) >= -1e-12

            def _ma(a, b, c):
                u, v, w = b - a, c - b, a - c
                lu = float(np.linalg.norm(u))
                lv = float(np.linalg.norm(v))
                lw = float(np.linalg.norm(w))
                if lu <= 1e-12 or lv <= 1e-12 or lw <= 1e-12:
                    return 0.0
                return min(
                    math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(u, -w)) / (lu * lw))))),
                    math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(-u, v)) / (lu * lv))))),
                    math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(-v, w)) / (lv * lw))))),
                )

            while len(rem) > 3:
                m = len(rem)
                bi = -1
                bsc = -1.0
                for i in range(m):
                    ia, ib, ic = rem[(i - 1) % m], rem[i], rem[(i + 1) % m]
                    pa, pb, pc = pm[ia], pm[ib], pm[ic]
                    if _cr(pa, pb, pc) <= 1e-12:
                        continue
                    if any(rem[j] not in (ia, ib, ic) and _in(pm[rem[j]], pa, pb, pc) for j in range(m)):
                        continue
                    sc = _ma(pa, pb, pc)
                    if sc > bsc:
                        bsc = sc
                        bi = i
                if bi < 0:
                    return []
                ia, ib, ic = rem[(bi - 1) % m], rem[bi], rem[(bi + 1) % m]
                tris_out.append((ia, ib, ic))
                rem.pop(bi)
            if len(rem) == 3 and _cr(pm[rem[0]], pm[rem[1]], pm[rem[2]]) > 1e-12:
                tris_out.append((rem[0], rem[1], rem[2]))
            return tris_out if len(tris_out) == len(loop_idxs) - 2 else []

        t1 = _ear_clip_strict(list(range(nr)), pmap)
        if t1:
            t1 = _lawson_angle_flips(t1, pmap)
            cands_ff.append(_merge_2d_tris_to_quads(t1, pmap))

        cur_q = sum(1 for f in bm.faces if f.is_valid and len(f.verts) == 4)
        cur_f = len(bm.faces)
        isl_q = sum(1 for f in isl if len(f.verts) == 4)
        old_int_deg = {v: 0 for v in rim}
        for f in isl:
            for e in f.edges:
                if sum(lf in isl for lf in e.link_faces) == 2:
                    if e.verts[0] in old_int_deg:
                        old_int_deg[e.verts[0]] += 1
                    if e.verts[1] in old_int_deg:
                        old_int_deg[e.verts[1]] += 1
        del_edges = {e for f in isl for e in f.edges if all(lf in isl for lf in e.link_faces)}

        best_polys = None
        best_sc = None
        for ff in cands_ff:
            n_q = sum(1 for fp in ff if len(fp) == 4)
            n_t = sum(1 for fp in ff if len(fp) == 3)
            if (2 * n_q + n_t) != (nr - 2):
                continue
            sum_a2 = sum(_signed_area_2d(np.array([pmap[i] for i in fp])) for fp in ff)
            if abs(sum_a2 - area2) > max(1e-4 * area2, 1e-10):
                continue
            new_q = cur_q - isl_q + n_q
            new_f = cur_f - len(isl) + len(ff)
            if new_f > 0 and (new_q / new_f) < min_quad_rate:
                continue
            ok_c = True
            new_polys = []
            new_int_deg = {v: 0 for v in rim}
            seen_e = set()
            for fp in ff:
                bvs = tuple(rim[i] for i in fp)
                p3 = [np.array(tuple(x.co)) for x in bvs]
                if _poly_is_sliver_3d(p3):
                    ok_c = False
                    break
                _l, _n, _i, dist = ref_bvh.find_nearest(Vector(tuple(np.mean(p3, axis=0))))
                if dist is not None and dist > max_dev_u:
                    ok_c = False
                    break
                mp = len(bvs)
                for k in range(mp):
                    va, vb = bvs[k], bvs[(k + 1) % mp]
                    if dir_next.get(va) == vb or dir_next.get(vb) == va:
                        continue
                    ex = bm.edges.get((va, vb))
                    if ex is not None and ex not in del_edges and not any(lf in isl for lf in ex.link_faces):
                        ok_c = False
                        break
                    ek = (id(va), id(vb)) if id(va) < id(vb) else (id(vb), id(va))
                    if ek not in seen_e:
                        seen_e.add(ek)
                        new_int_deg[va] += 1
                        new_int_deg[vb] += 1
                if not ok_c:
                    break
                new_polys.append(bvs)
            if not ok_c:
                continue
            for rv in rim:
                nv = len(rv.link_edges) - old_int_deg[rv] + new_int_deg[rv]
                if nv >= 6 and _is_curved_vert_bm(rv, cos_audit) and nv > len(rv.link_edges):
                    ok_c = False
                    break
            if not ok_c:
                continue
            # Reward high quad ratio AND straight rail-aligned orthogonal interior edges over diagonal fans!
            diag_e = 0
            tot_ie = 0
            for fp in ff:
                mp = len(fp)
                for k in range(mp):
                    a, b = fp[k], fp[(k + 1) % mp]
                    if (a + 1) % nr == b or (b + 1) % nr == a:
                        continue
                    tot_ie += 1
                    dv = p2_rail[b] - p2_rail[a]
                    dl = float(np.linalg.norm(dv))
                    if dl > 1e-12:
                        off = math.degrees(math.atan2(min(abs(dv[0]), abs(dv[1])), max(abs(dv[0]), abs(dv[1]))))
                        if off > 15.0:
                            diag_e += 1
            ortho_score = 1.0 - (diag_e / max(tot_ie, 1))
            sc = (round(n_q / max(len(ff), 1), 3), round(ortho_score, 3), -len(ff))
            if best_sc is None or sc > best_sc:
                best_sc = sc
                best_polys = new_polys

        if best_polys is None:
            continue
        sm = any(f.smooth for f in isl)
        if _atomic_replace_faces_bm(bm, list(isl), best_polys, m0, sm, uv_layers, drop_verts=int_vs):
            total_removed += len(int_vs)
    _clean_wire_edges_bm(bm)
    bm.normal_update()
    return total_removed


def _dissolve_flat_quad_strips_qt_bvh(
    bm,
    ref_bvh,
    mm_per_unit: float = 1000.0,
    max_dev_mm: float = 0.025,
    flat_deg: float = 0.95,
    min_chain_len: int = 3,
    max_passes: int = 48,
    min_quad_rate: float = 0.0,
) -> int:
    """Dissolve interior coplanar quad strips using 1-quad + 1-tri end transitions (zero valence growth on pinned corners)."""
    from mathutils import Vector  # noqa: PLC0415

    cos_flat = math.cos(math.radians(float(flat_deg)))
    cos_audit = math.cos(math.radians(1.0))
    max_dev_u = float(max_dev_mm) / max(float(mm_per_unit), 1e-9)

    def _is_strict_int(v):
        if not v.is_valid or v.is_boundary or len(v.link_edges) != 4 or len(v.link_faces) != 4:
            return False
        if any((not e.smooth) or e.seam for e in v.link_edges):
            return False
        fs = list(v.link_faces)
        m0 = fs[0].material_index
        n0 = fs[0].normal
        if n0.length < 0.5:
            return False
        return all(len(f.verts) == 4 and f.material_index == m0 and f.normal.length > 0.5 and f.normal.dot(n0) >= cos_flat for f in fs)

    def _edge_ok(e):
        if not e.is_valid or e.is_boundary or not e.smooth or e.seam or len(e.link_faces) != 2:
            return False
        f0, f1 = e.link_faces
        if len(f0.verts) != 4 or len(f1.verts) != 4 or f0.material_index != f1.material_index:
            return False
        if f0.normal.length < 0.5 or f1.normal.length < 0.5 or f0.normal.dot(f1.normal) < cos_flat:
            return False
        return _is_strict_int(e.verts[0]) or _is_strict_int(e.verts[1])

    def _step(v, in_e):
        if not _is_strict_int(v):
            return None
        f0, f1 = in_e.link_faces
        cross = [le for le in v.link_edges if le != in_e and (f0 in le.link_faces or f1 in le.link_faces)]
        if len(cross) != 2:
            return None
        va, vb = cross[0].other_vert(v), cross[1].other_vert(v)
        d0, d1 = va.co - v.co, vb.co - v.co
        if d0.length <= 1e-12 or d1.length <= 1e-12 or d0.normalized().dot(d1.normalized()) > -cos_flat:
            return None
        ab = vb.co - va.co
        lab = ab.length
        if lab > 1e-12:
            t = max(0.0, min(1.0, (v.co - va.co).dot(ab) / (lab * lab)))
            if (v.co - (va.co + ab * t)).length > max_dev_u:
                return None
        _loc, _hn, _hi, dist = ref_bvh.find_nearest(0.5 * (va.co + vb.co))
        if dist is not None and dist > max_dev_u:
            return None
        oth = [le for le in v.link_edges if le != in_e and le not in cross]
        if len(oth) != 1:
            return None
        return oth[0] if _edge_ok(oth[0]) else None

    def _build_end_faces(ee, v_pin, v_rem, n_ref):
        f0, f1 = ee.link_faces
        l0 = [l.vert for l in f0.loops]
        l1 = [l.vert for l in f1.loops]
        ip = l0.index(v_pin)
        if l0[(ip + 1) % 4] == v_rem:
            b, a = l0[(ip + 2) % 4], l0[(ip + 3) % 4]
            ir1 = l1.index(v_rem)
            d, c = l1[(ir1 + 2) % 4], l1[(ir1 + 3) % 4]
            cands = [
                ([(v_pin, d, c, b), (v_pin, b, a)], b),
                ([(v_pin, c, b, a), (v_pin, d, c)], c),
            ]
            tris_3 = [(v_pin, d, c), (v_pin, c, b), (v_pin, b, a)]
        else:
            ir0 = l0.index(v_rem)
            a, b = l0[(ir0 + 2) % 4], l0[(ir0 + 3) % 4]
            ip1 = l1.index(v_pin)
            c, d = l1[(ip1 + 2) % 4], l1[(ip1 + 3) % 4]
            cands = [
                ([(v_pin, a, b, c), (v_pin, c, d)], c),
                ([(v_pin, b, c, d), (v_pin, a, b)], b),
            ]
            tris_3 = [(v_pin, a, b), (v_pin, b, c), (v_pin, c, d)]

        cands.sort(key=lambda x: (1 if (_is_curved_vert_bm(x[1], cos_audit) and len(x[1].link_edges) >= 5) else 0, len(x[1].link_edges)))
        for polys_qt, diag_v in cands:
            if _is_curved_vert_bm(diag_v, cos_audit) and len(diag_v.link_edges) + 1 >= 6:
                continue
            ok_qt = True
            for fp in polys_qt:
                if len(set(fp)) != len(fp):
                    ok_qt = False
                    break
                p3 = [np.array(tuple(x.co)) for x in fp]
                for k in range(len(p3)):
                    cr = np.cross(p3[(k + 1) % len(p3)] - p3[k], p3[(k + 2) % len(p3)] - p3[(k + 1) % len(p3)])
                    lcr = float(np.linalg.norm(cr))
                    if lcr <= 1e-12 or float(np.dot(cr / lcr, n_ref)) < cos_flat:
                        ok_qt = False
                        break
                if not ok_qt or _poly_is_sliver_3d(p3):
                    ok_qt = False
                    break
            if ok_qt:
                return polys_qt
        for sv in (v_pin, b, c):
            if _is_curved_vert_bm(sv, cos_audit) and len(sv.link_edges) + 1 >= 6:
                return None
        for tv in tris_3:
            if len(set(tv)) != 3:
                return None
            p3 = [np.array(tuple(x.co)) for x in tv]
            nt = np.cross(p3[1] - p3[0], p3[2] - p3[0])
            lnt = float(np.linalg.norm(nt))
            if lnt <= 1e-12 or float(np.dot(nt / lnt, n_ref)) < cos_flat or _tri_is_sliver_3d(*p3):
                return None
        return tris_3

    total_removed = 0
    for _ in range(max_passes):
        bm.normal_update()
        uv_layers = list(bm.loops.layers.uv)
        visited = set()
        touched_faces = set()
        touched_verts = set()
        plans = []
        raw_chains = []
        for seed in bm.edges:
            if seed in visited or not _edge_ok(seed):
                continue
            fwd_e = []
            ce, cv = seed, seed.verts[1]
            seen_l = {seed}
            closed = False
            for _ in range(1024):
                nxt = _step(cv, ce)
                if nxt is None:
                    break
                if nxt == seed:
                    closed = True
                    break
                if nxt in seen_l:
                    break
                fwd_e.append(nxt)
                seen_l.add(nxt)
                cv = nxt.other_vert(cv)
                ce = nxt
            bwd_e = []
            if not closed:
                ce, cv = seed, seed.verts[0]
                for _ in range(1024):
                    nxt = _step(cv, ce)
                    if nxt is None or nxt in seen_l:
                        break
                    bwd_e.append(nxt)
                    seen_l.add(nxt)
                    cv = nxt.other_vert(cv)
                    ce = nxt
            visited.update(seen_l)
            chain = list(reversed(bwd_e)) + [seed] + fwd_e
            if closed or len(chain) >= min_chain_len:
                raw_chains.append((len(chain), closed, chain))
        raw_chains.sort(key=lambda x: -x[0])

        for _clen, closed, chain in raw_chains:
            cfaces = set()
            cverts = set()
            for e in chain:
                for f in e.link_faces:
                    cfaces.add(f)
                    for vv in f.verts:
                        cverts.add(vv)
            if (cfaces & touched_faces) or (cverts & touched_verts):
                continue

            if closed:
                new_polys = []
                ok_c = True
                for e in chain:
                    qv = _quad_merge_verts_ccw_bm(e)
                    if len(set(qv)) != 4 or _quad_is_sliver_3d(np.array([tuple(x.co) for x in qv], dtype=np.float64)):
                        ok_c = False
                        break
                    new_polys.append(qv)
                if not ok_c:
                    continue
                int_vs = list({v for e in chain for v in e.verts})
                m0 = chain[0].link_faces[0].material_index
                sm = chain[0].link_faces[0].smooth
            else:
                sh01 = set(chain[0].verts) & set(chain[1].verts)
                she = set(chain[-1].verts) & set(chain[-2].verts)
                if len(sh01) != 1 or len(she) != 1:
                    continue
                v1 = next(iter(sh01))
                v0 = chain[0].other_vert(v1)
                v_ep = next(iter(she))
                v_end = chain[-1].other_vert(v_ep)
                if v0 == v_end:
                    continue
                int_vs = []
                cv = v1
                for idx_e in range(1, len(chain)):
                    int_vs.append(cv)
                    cv = chain[idx_e].other_vert(cv)
                if not all(_is_strict_int(iv) for iv in int_vs):
                    continue
                new_polys = []
                ok_c = True
                n_ref = np.array(tuple(chain[0].link_faces[0].normal.normalized()), dtype=np.float64)
                for me in chain[1:-1]:
                    qv = _quad_merge_verts_ccw_bm(me)
                    if len(set(qv)) != 4:
                        ok_c = False
                        break
                    p4 = np.array([tuple(x.co) for x in qv], dtype=np.float64)
                    if _quad_is_sliver_3d(p4):
                        ok_c = False
                        break
                    for k in range(4):
                        cr = np.cross(p4[(k + 1) % 4] - p4[k], p4[(k + 2) % 4] - p4[(k + 1) % 4])
                        lcr = float(np.linalg.norm(cr))
                        if lcr <= 1e-12 or float(np.dot(cr / lcr, n_ref)) < cos_flat:
                            ok_c = False
                            break
                    if not ok_c:
                        break
                    _loc, _hn, _hi, dist = ref_bvh.find_nearest(Vector(tuple(p4.mean(axis=0))))
                    if dist is not None and dist > max_dev_u:
                        ok_c = False
                        break
                    new_polys.append(qv)
                if not ok_c:
                    continue
                for ee, v_pin, v_rem in ((chain[0], v0, v1), (chain[-1], v_end, v_ep)):
                    ef = _build_end_faces(ee, v_pin, v_rem, n_ref)
                    if ef is None:
                        ok_c = False
                        break
                    new_polys.extend(ef)
                if not ok_c:
                    continue
                m0 = chain[0].link_faces[0].material_index
                sm = chain[0].link_faces[0].smooth

            del_edges = {fe for f in cfaces for fe in f.edges if all(lf in cfaces for lf in fe.link_faces)}
            ok_e = True
            for poly in new_polys:
                mp = len(poly)
                for k in range(mp):
                    ex = bm.edges.get((poly[k], poly[(k + 1) % mp]))
                    if ex is not None and ex not in del_edges and not any(lf in cfaces for lf in ex.link_faces):
                        ok_e = False
                        break
                if not ok_e:
                    break
            if not ok_e:
                continue
            touched_faces.update(cfaces)
            touched_verts.update(cverts)
            plans.append((list(cfaces), int_vs, new_polys, m0, sm))

        if not plans:
            break
        applied = 0
        cur_q = sum(1 for f in bm.faces if f.is_valid and len(f.verts) == 4) if min_quad_rate > 0.0 else 0
        cur_f = len(bm.faces) if min_quad_rate > 0.0 else 0
        for del_faces, int_vs, new_polys, m0, sm in plans:
            if any(not f.is_valid for f in del_faces):
                continue
            if min_quad_rate > 0.0:
                old_q = sum(1 for f in del_faces if len(f.verts) == 4)
                new_q = sum(1 for p in new_polys if len(p) == 4)
                nf_next = cur_f - len(del_faces) + len(new_polys)
                if nf_next > 0 and ((cur_q - old_q + new_q) / nf_next) < min_quad_rate:
                    continue
            if _atomic_replace_faces_bm(bm, del_faces, new_polys, m0, sm, uv_layers, drop_verts=int_vs):
                applied += len(int_vs)
                if min_quad_rate > 0.0:
                    cur_q = cur_q - old_q + new_q
                    cur_f = nf_next
        if applied == 0:
            break
        total_removed += applied
        _join_coplanar_tris_atomic(bm, flat_deg=1.0, sharp_deg=30.0)
    _clean_wire_edges_bm(bm)
    bm.normal_update()
    return total_removed


def _prune_flat_verts_bvh(
    bm,
    ref_bvh,
    mm_per_unit: float = 1000.0,
    max_dev_mm: float = 0.025,
    flat_deg: float = 0.95,
    min_quad_rate: float = 0.752,
    max_rounds: int = 32,
) -> int:
    """Iteratively prune isolated flat interior vertices with strict CCW coverage, BVH deviation, and quad-rate guards."""
    from mathutils import Vector  # noqa: PLC0415

    cos_flat = math.cos(math.radians(float(flat_deg)))
    cos_audit = math.cos(math.radians(1.0))
    max_dev_u = float(max_dev_mm) / max(float(mm_per_unit), 1e-9)
    uv_layers = list(bm.loops.layers.uv)
    removed_total = 0

    for _ in range(max_rounds):
        bm.normal_update()
        n_q_tot = sum(1 for f in bm.faces if len(f.verts) == 4)
        n_f_tot = len(bm.faces)
        cands = []
        for v in bm.verts:
            if not v.is_valid or v.is_boundary:
                continue
            fs = list(v.link_faces)
            if len(fs) < 3 or len(v.link_edges) != len(fs):
                continue
            if any((not e.smooth) or e.seam for e in v.link_edges):
                continue
            m0 = fs[0].material_index
            if any(f.material_index != m0 for f in fs):
                continue
            n0 = fs[0].normal
            if n0.length < 0.5 or any(f.normal.length < 0.5 or f.normal.dot(n0) < cos_flat for f in fs[1:]):
                continue
            n_t_inc = sum(1 for f in fs if len(f.verts) == 3)
            cands.append((-n_t_inc, len(v.link_edges), v))
        if not cands:
            break
        cands.sort(key=lambda x: (x[0], x[1]))
        removed_this = 0

        for _nt, _deg, v in cands:
            if not v.is_valid or v.is_boundary:
                continue
            fs = [f for f in v.link_faces if f.is_valid]
            if len(fs) < 3 or len(v.link_edges) != len(fs):
                continue
            if any((not e.smooth) or e.seam for e in v.link_edges):
                continue
            m0 = fs[0].material_index
            if any(f.material_index != m0 for f in fs):
                continue
            n0 = fs[0].normal.normalized()
            if any(f.normal.length < 0.5 or f.normal.normalized().dot(n0) < cos_flat for f in fs[1:]):
                continue

            ring_edges = {}
            for f in fs:
                fl = list(f.verts)
                idx = fl.index(v)
                chain = [fl[(idx + 1 + k) % len(fl)] for k in range(len(fl) - 1)]
                for k in range(len(chain) - 1):
                    a, b = chain[k], chain[k + 1]
                    if a in ring_edges:
                        ring_edges = None
                        break
                    ring_edges[a] = b
                if ring_edges is None:
                    break
            if not ring_edges:
                continue
            start_v = next(iter(ring_edges))
            ring = [start_v]
            cur = ring_edges.get(start_v)
            g = 0
            while cur is not None and cur != start_v and g < len(ring_edges) + 2:
                ring.append(cur)
                cur = ring_edges.get(cur)
                g += 1
            if cur != start_v or len(ring) != len(ring_edges) or len(ring) < 3 or len(ring) > 14:
                continue

            n_np = np.array(tuple(n0), dtype=np.float64)
            pts3 = np.array([tuple(rv.co) for rv in ring], dtype=np.float64)
            v_np = np.array(tuple(v.co), dtype=np.float64)
            org = pts3.mean(axis=0)
            if abs(float(np.dot(v_np - org, n_np))) > max_dev_u * 0.5:
                continue
            if float(np.max(np.abs((pts3 - org) @ n_np))) > max_dev_u * 0.5:
                continue

            ref = np.array([1.0, 0.0, 0.0]) if abs(n_np[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
            ux = np.cross(n_np, ref)
            ux /= max(float(np.linalg.norm(ux)), 1e-12)
            vx = np.cross(n_np, ux)
            vx /= max(float(np.linalg.norm(vx)), 1e-12)
            o2 = np.column_stack([(pts3 - org) @ ux, (pts3 - org) @ vx])
            area2 = _signed_area_2d(o2)
            if area2 <= 1e-14:
                continue

            nr = len(ring)
            base_val = [len(rv.link_edges) - (1 if bm.edges.get((rv, v)) is not None else 0) for rv in ring]
            curved_mask = [_is_curved_vert_bm(rv, cos_audit) for rv in ring]

            cand_fills = []
            if nr == 3:
                cand_fills.append([(0, 1, 2)])
            elif nr == 4:
                if all(_orient2d(o2[(i - 1) % 4], o2[i], o2[(i + 1) % 4]) > 1e-12 for i in range(4)):
                    cand_fills.append([(0, 1, 2, 3)])
                for a, b in ((0, 2), (1, 3)):
                    t1, t2 = (a, (a + 1) % 4, b), (b, (b + 1) % 4, a)
                    if _orient2d(o2[t1[0]], o2[t1[1]], o2[t1[2]]) > 1e-12 and _orient2d(o2[t2[0]], o2[t2[1]], o2[t2[2]]) > 1e-12:
                        cand_fills.append([t1, t2])
            else:
                pmap = {i: o2[i] for i in range(nr)}
                tris = _ear_clip_ccw(list(range(nr)), pmap)
                if tris:
                    tris = _lawson_angle_flips(tris, pmap)
                    cand_fills.append(_merge_2d_tris_to_quads(tris, pmap))
                if nr <= 10 and all(_orient2d(o2[(i - 1) % nr], o2[i], o2[(i + 1) % nr]) >= -1e-12 for i in range(nr)):
                    for st in range(nr):
                        rot = [(st + i) % nr for i in range(nr)]
                        ff_s = [(rot[nr - 1 - k], rot[k], rot[k + 1], rot[nr - 2 - k]) for k in range((nr - 2) // 2)]
                        if nr % 2 == 1:
                            k = (nr - 3) // 2
                            ff_s.append((rot[k + 1], rot[k + 2], rot[k + 3]))
                        cand_fills.append(ff_s)

            old_q = sum(1 for f in fs if len(f.verts) == 4)
            old_f = len(fs)
            rim_set = {(i, (i + 1) % nr) for i in range(nr)} | {((i + 1) % nr, i) for i in range(nr)}
            best_fill = None
            for ff in cand_fills:
                ok_f = True
                add_deg = [0] * nr
                n_q = 0
                n_t = 0
                new_es = set()
                sum_a2 = 0.0
                for fp in ff:
                    if len(set(fp)) != len(fp):
                        ok_f = False
                        break
                    p2f = o2[list(fp)]
                    fa2 = _signed_area_2d(p2f)
                    if fa2 <= 1e-13:
                        ok_f = False
                        break
                    sum_a2 += fa2
                    if len(fp) == 4:
                        if any(_orient2d(p2f[(k - 1) % 4], p2f[k], p2f[(k + 1) % 4]) <= 1e-13 for k in range(4)):
                            ok_f = False
                            break
                        n_q += 1
                    elif len(fp) == 3:
                        n_t += 1
                    else:
                        ok_f = False
                        break
                    p3f = [pts3[i] for i in fp]
                    if _poly_is_sliver_3d(p3f):
                        ok_f = False
                        break
                    fn3 = np.cross(p3f[1] - p3f[0], p3f[2] - p3f[0])
                    lfn3 = float(np.linalg.norm(fn3))
                    if lfn3 <= 1e-12 or float(np.dot(fn3 / lfn3, n_np)) < cos_flat:
                        ok_f = False
                        break
                    _loc, _hn, _hi, dist = ref_bvh.find_nearest(Vector(tuple(np.mean(p3f, axis=0))))
                    if dist is not None and dist > max_dev_u:
                        ok_f = False
                        break
                    mf = len(fp)
                    for k in range(mf):
                        ia, ib = fp[k], fp[(k + 1) % mf]
                        if (ia, ib) not in rim_set:
                            ek = (min(ia, ib), max(ia, ib))
                            if bm.edges.get((ring[ia], ring[ib])) is not None:
                                ok_f = False
                                break
                            if ek not in new_es:
                                new_es.add(ek)
                                _l2, _n2, _i2, d2 = ref_bvh.find_nearest(Vector(tuple(0.5 * (pts3[ia] + pts3[ib]))))
                                if d2 is not None and d2 > max_dev_u:
                                    ok_f = False
                                    break
                            add_deg[ia] += 1
                            add_deg[ib] += 1
                    if not ok_f:
                        break
                if not ok_f:
                    continue
                if (2 * n_q + n_t) != (nr - 2) or abs(sum_a2 - area2) > max(1e-5 * area2, 1e-10):
                    continue
                for i in range(nr):
                    new_v = base_val[i] + add_deg[i] // 2
                    if curved_mask[i] and new_v >= 6 and new_v >= len(ring[i].link_edges):
                        ok_f = False
                        break
                if not ok_f:
                    continue
                new_q_tot = n_q_tot - old_q + n_q
                new_f_tot = n_f_tot - old_f + (n_q + n_t)
                if new_f_tot > 0 and (new_q_tot / new_f_tot) < min_quad_rate and (n_q / max(n_q + n_t, 1)) < (old_q / max(old_f, 1)):
                    continue
                sc = (n_q / max(n_q + n_t, 1), -n_t)
                if best_fill is None or sc > best_fill[0]:
                    best_fill = (sc, ff, n_q, n_t)

            if best_fill is None:
                continue
            _, ff, n_q, n_t = best_fill
            sm = any(f.smooth for f in fs)
            new_polys = [tuple(ring[i] for i in fp) for fp in ff]
            if _atomic_replace_faces_bm(bm, fs, new_polys, m0, sm, uv_layers, drop_verts=(v,)):
                n_q_tot = n_q_tot - old_q + n_q
                n_f_tot = n_f_tot - old_f + (n_q + n_t)
                removed_this += 1
                removed_total += 1

        if removed_this == 0:
            break
        _join_coplanar_tris_atomic(bm, flat_deg=1.0, sharp_deg=30.0)
    _clean_wire_edges_bm(bm)
    bm.normal_update()
    return removed_total


def _pair_isolated_tris_atomic(bm, flat_deg: float = 0.95, sharp_deg: float = 30.0, max_iters: int = 120) -> int:
    """Slide coplanar triangles across a single shared coplanar quad (`T1-Q-T2`) and merge `T1+T2 -> Q`."""
    cos_flat = math.cos(math.radians(float(flat_deg)))
    cos_audit = math.cos(math.radians(1.0))
    uv_layers = list(bm.loops.layers.uv)
    paired = 0
    for _ in range(max_iters):
        bm.normal_update()
        _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
        paired += _join_coplanar_tris_atomic(bm, flat_deg=1.0, sharp_deg=sharp_deg)
        did = False
        for q in list(bm.faces):
            if not q.is_valid or len(q.verts) != 4 or q.normal.length < 0.5:
                continue
            adj_tris = []
            for e in q.edges:
                if e.is_valid and e.smooth and not e.seam and len(e.link_faces) == 2:
                    nb = e.link_faces[0] if e.link_faces[1] == q else e.link_faces[1]
                    if len(nb.verts) == 3 and nb.material_index == q.material_index and nb.normal.dot(q.normal) >= cos_flat:
                        adj_tris.append((e, nb))
            if len(adj_tris) < 2:
                continue
            e1, t1 = adj_tris[0]
            e2, _t2 = adj_tris[1]
            v0, v1 = e1.verts[0], e1.verts[1]
            lq, lt = list(q.verts), list(t1.verts)
            iq = lq.index(v0)
            if lq[(iq + 1) % 4] == v1:
                a, b = lq[(iq + 2) % 4], lq[(iq + 3) % 4]
                it = lt.index(v1)
                c = lt[(it + 2) % 3]
                poly = [v0, c, v1, a, b]
            else:
                iq1 = lq.index(v1)
                a, b = lq[(iq1 + 2) % 4], lq[(iq1 + 3) % 4]
                it0 = lt.index(v0)
                c = lt[(it0 + 2) % 3]
                poly = [v1, c, v0, a, b]
            if len(set(poly)) != 5:
                continue
            e2_verts = set(e2.verts)
            n_ref = np.array(tuple(q.normal.normalized()), dtype=np.float64)
            best = None
            for i in range(5):
                tri_vs = (poly[i], poly[(i + 1) % 5], poly[(i + 2) % 5])
                quad_vs = (poly[i], poly[(i + 2) % 5], poly[(i + 3) % 5], poly[(i + 4) % 5])
                if not e2_verts.issubset(set(tri_vs)):
                    continue
                da, db = poly[i], poly[(i + 2) % 5]
                if bm.edges.get((da, db)) is not None:
                    continue
                if (_is_curved_vert_bm(da, cos_audit) and len(da.link_edges) >= 5) or (
                    _is_curved_vert_bm(db, cos_audit) and len(db.link_edges) >= 5
                ):
                    continue
                ok_s = True
                for fvs in (tri_vs, quad_vs):
                    p3 = [np.array(tuple(x.co)) for x in fvs]
                    for k in range(len(p3)):
                        cr = np.cross(p3[(k + 1) % len(p3)] - p3[k], p3[(k + 2) % len(p3)] - p3[(k + 1) % len(p3)])
                        lcr = float(np.linalg.norm(cr))
                        if lcr <= 1e-12 or float(np.dot(cr / lcr, n_ref)) < cos_flat:
                            ok_s = False
                            break
                    if not ok_s or _poly_is_sliver_3d(p3):
                        ok_s = False
                        break
                if ok_s:
                    best = (tri_vs, quad_vs)
                    break
            if best is None:
                continue
            if _atomic_replace_faces_bm(bm, [q, t1], [best[0], best[1]], q.material_index, q.smooth, uv_layers):
                did = True
                break
        if not did:
            break
    paired += _join_coplanar_tris_atomic(bm, flat_deg=1.0, sharp_deg=sharp_deg)
    _clean_wire_edges_bm(bm)
    return paired


def _dissolve_coplanar_loops_bvh(
    bm,
    ref_bvh,
    mm_per_unit: float = 1000.0,
    max_dev_mm: float = 0.025,
    flat_deg: float = 0.8,
    max_passes: int = 64,
    min_quad_rate: float = 0.78,
    max_star_rate: float = 0.018,
) -> int:
    """Dissolve strictly coplanar quad edge loops with per-loop sliver, BVH deviation, quad-rate, and star-pole guards."""
    import bmesh  # noqa: PLC0415

    cos_flat = math.cos(math.radians(float(flat_deg)))
    cos_audit = math.cos(math.radians(1.0))
    max_dev_u = float(max_dev_mm) / max(float(mm_per_unit), 1e-9)

    def _edge_ok(e):
        if not e.is_valid or e.is_boundary or len(e.link_faces) != 2:
            return False
        f0, f1 = e.link_faces
        if len(f0.verts) != 4 or len(f1.verts) != 4 or f0.material_index != f1.material_index:
            return False
        return f0.normal.length > 0.5 and f1.normal.length > 0.5 and f0.normal.dot(f1.normal) >= cos_flat

    def _next_step(v, in_e):
        f0, f1 = in_e.link_faces
        cross = [le for le in v.link_edges if le != in_e and (f0 in le.link_faces or f1 in le.link_faces)]
        if len(cross) != 2:
            return "blocked", None
        va, vb = cross[0].other_vert(v), cross[1].other_vert(v)
        if va == vb:
            return "blocked", None
        d0, d1 = va.co - v.co, vb.co - v.co
        if d0.length <= 1e-12 or d1.length <= 1e-12 or d0.normalized().dot(d1.normalized()) > -cos_flat:
            return "blocked", None
        ab = vb.co - va.co
        lab = ab.length
        if lab > 1e-12:
            t = max(0.0, min(1.0, (v.co - va.co).dot(ab) / (lab * lab)))
            if (v.co - (va.co + ab * t)).length > max_dev_u:
                return "blocked", None
        _loc, _hn, _hi, dist = ref_bvh.find_nearest(0.5 * (va.co + vb.co))
        if dist is not None and dist > max_dev_u:
            return "blocked", None
        deg = len(v.link_edges)
        if deg == 3:
            return ("open_ok", None) if len(v.link_faces) == 2 else ("blocked", None)
        if deg == 4:
            oth = [le for le in v.link_edges if le != in_e and le not in cross]
            if len(oth) != 1:
                return "blocked", None
            nxt = oth[0]
            if not _edge_ok(nxt):
                return "blocked", None
            nf0, nf1 = nxt.link_faces
            nc = [le for le in v.link_edges if le != nxt and (nf0 in le.link_faces or nf1 in le.link_faces)]
            if set(nc) != set(cross):
                return "blocked", None
            return "continue", nxt
        return "blocked", None

    total = 0
    for _ in range(max_passes):
        bm.normal_update()
        n_quads = sum(1 for f in bm.faces if len(f.verts) == 4)
        n_total = len(bm.faces)
        n_verts = len(bm.verts)
        n_stars = sum(1 for v in bm.verts if len(v.link_edges) >= 6 and _is_curved_vert_bm(v, cos_audit))
        visited = set()
        touched = set()
        batch = []
        planned_drop = 0
        planned_v_drop = 0
        cand_loops = []
        for seed in bm.edges:
            if seed in visited or not _edge_ok(seed):
                continue
            loop_e = [seed]
            lset = {seed}
            closed = False
            ok = True
            ce, cv = seed, seed.verts[1]
            for _ in range(2048):
                st, nxt = _next_step(cv, ce)
                if st == "continue":
                    if nxt == seed:
                        closed = True
                        break
                    if nxt in lset:
                        ok = False
                        break
                    loop_e.append(nxt)
                    lset.add(nxt)
                    cv = nxt.other_vert(cv)
                    ce = nxt
                elif st == "open_ok":
                    break
                else:
                    ok = False
                    break
            if not ok:
                visited.update(lset)
                continue
            if not closed:
                ce, cv = seed, seed.verts[0]
                for _ in range(2048):
                    st, nxt = _next_step(cv, ce)
                    if st == "continue":
                        if nxt in lset:
                            ok = False
                            break
                        loop_e.append(nxt)
                        lset.add(nxt)
                        cv = nxt.other_vert(cv)
                        ce = nxt
                    elif st == "open_ok":
                        break
                    else:
                        ok = False
                        break
            visited.update(lset)
            if not ok:
                continue
            if any(
                _quad_is_sliver_3d(np.array([tuple(x.co) for x in _quad_merge_verts_ccw_bm(le)], dtype=np.float64))
                for le in loop_e
            ):
                continue
            lverts = {vv for le in loop_e for vv in le.verts}
            fw_cnt = sum(1 for v in lverts if not _is_curved_vert_bm(v, cos_audit))
            cand_loops.append((fw_cnt / max(len(lverts), 1), fw_cnt, len(loop_e), len(lverts), loop_e))

        cand_loops.sort(key=lambda x: (-x[1], -x[2]))
        has_fw_loops = any(c[1] > 0 for c in cand_loops)
        for fw_ratio, fw_cnt, llen, lvcnt, loop_e in cand_loops:
            if has_fw_loops and fw_cnt == 0:
                continue
            cfaces = set()
            conf = False
            for le in loop_e:
                for lf in le.link_faces:
                    if lf in touched:
                        conf = True
                        break
                    cfaces.add(lf)
                if conf:
                    break
            if conf:
                continue
            rem_q = n_quads - (planned_drop + llen)
            rem_tot = n_total - (planned_drop + llen)
            if rem_tot > 0 and (rem_q / rem_tot) < min_quad_rate:
                continue
            rem_v = n_verts - (planned_v_drop + lvcnt)
            if n_stars > 0 and rem_v > 0 and (n_stars / rem_v) > max_star_rate and fw_ratio < 0.65:
                continue
            touched.update(cfaces)
            batch.extend(loop_e)
            planned_drop += llen
            planned_v_drop += lvcnt
        if not batch:
            break
        ve = [e for e in batch if e.is_valid]
        if not ve:
            break
        bmesh.ops.dissolve_edges(bm, edges=ve, use_verts=True, use_face_split=False)
        total += len(ve)
    bm.normal_update()
    return total


def _fit_circle_2d_kasa(pts_2d: np.ndarray) -> tuple[np.ndarray, float, float] | None:
    """Algebraic least-squares circle fit (Kasa) -> (center_2d, radius, max_rel_err) or None."""
    p = np.asarray(pts_2d, dtype=np.float64).reshape(-1, 2)
    if len(p) < 6:
        return None
    x, y = p[:, 0], p[:, 1]
    A = np.column_stack([2.0 * x, 2.0 * y, np.ones(len(p), dtype=np.float64)])
    b = x * x + y * y
    try:
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy, c0 = float(sol[0]), float(sol[1]), float(sol[2])
    r2 = c0 + cx * cx + cy * cy
    if r2 <= 1e-18:
        return None
    r = math.sqrt(r2)
    center = np.array([cx, cy], dtype=np.float64)
    rs = np.linalg.norm(p - center[None, :], axis=1)
    max_rel = float(np.max(np.abs(rs - r)) / max(r, 1e-12))
    return center, r, max_rel


def _detect_circular_arc_run(loop_2d: np.ndarray) -> tuple[list[int], list[int], np.ndarray, float] | None:
    """Detect a single contiguous circular outer arc (>= 10 verts, >= 90 deg) on a CCW 2D loop.

    Returns (arc_indices_ccw, slot_indices_ccw, center_2d, radius) or None.
    """
    p = np.asarray(loop_2d, dtype=np.float64).reshape(-1, 2)
    n = len(p)
    if n < 16:
        return None

    # Mark vertices with smooth strictly convex turning angles (0.4..25 deg) and balanced adjacent edges
    smooth_arc = np.zeros(n, dtype=bool)
    for i in range(n):
        e1 = p[i] - p[(i - 1) % n]
        e2 = p[(i + 1) % n] - p[i]
        l1 = float(np.linalg.norm(e1))
        l2 = float(np.linalg.norm(e2))
        if l1 <= 1e-12 or l2 <= 1e-12:
            continue
        if max(l1, l2) / min(l1, l2) > 2.6:
            continue
        cross = float(e1[0] * e2[1] - e1[1] * e2[0])
        dot = float(e1[0] * e2[0] + e1[1] * e2[1])
        ang_deg = math.degrees(math.atan2(cross, dot))
        if 0.35 <= ang_deg <= 25.0:
            smooth_arc[i] = True

    if int(smooth_arc.sum()) < 10:
        return None

    # Find longest contiguous cyclic run of True in smooth_arc
    doubled = np.concatenate([smooth_arc, smooth_arc])
    best_start = -1
    best_len = 0
    cur_start = -1
    cur_len = 0
    for idx in range(2 * n):
        if doubled[idx]:
            if cur_len == 0:
                cur_start = idx
            cur_len += 1
            if cur_len > best_len and cur_len <= n:
                best_len = cur_len
                best_start = cur_start
        else:
            cur_len = 0
    if best_len < 10 or best_start < 0:
        return None

    seed_idxs = [(best_start + k) % n for k in range(best_len)]
    fit = _fit_circle_2d_kasa(p[seed_idxs])
    if fit is None:
        return None
    center, radius, max_rel = fit
    if max_rel > 0.055 or radius <= 1e-9:
        return None

    # Extend the arc run outward at both ends to include boundary endpoints sitting on the same circle
    s_idx = best_start % n
    e_idx = (best_start + best_len - 1) % n
    arc_len = best_len
    for _ in range(4):
        prev_i = (s_idx - 1) % n
        if arc_len < n - 3 and abs(float(np.linalg.norm(p[prev_i] - center)) - radius) <= 0.055 * radius:
            s_idx = prev_i
            arc_len += 1
        else:
            break
    for _ in range(4):
        next_i = (e_idx + 1) % n
        if arc_len < n - 3 and abs(float(np.linalg.norm(p[next_i] - center)) - radius) <= 0.055 * radius:
            e_idx = next_i
            arc_len += 1
        else:
            break

    if arc_len < 12 or arc_len > n - 3:
        return None

    arc_idxs = [(s_idx + k) % n for k in range(arc_len)]
    slot_idxs = [(s_idx + k) % n for k in range(arc_len, n)]

    # Verify total swept angle of the circular arc >= 90 deg and monotonic CCW
    rel = p[arc_idxs] - center[None, :]
    angs = np.arctan2(rel[:, 1], rel[:, 0])
    total_sweep = 0.0
    for k in range(len(angs) - 1):
        da = float(angs[k + 1] - angs[k])
        while da <= -math.pi:
            da += 2.0 * math.pi
        while da > math.pi:
            da -= 2.0 * math.pi
        total_sweep += da
    if math.degrees(total_sweep) < 85.0:
        return None
    return arc_idxs, slot_idxs, center, radius


def rebuild_concentric_dome_cap(
    bm,
    ref_bvh=None,
    sharp_deg: float = 30.0,
    max_dev_mm: float = 0.025,
    unit_scale: str | float | None = "meters",
    mm_per_unit: float | None = None,
    min_inner_segs: int = 8,
    preserve_uvs: bool = True,
) -> dict:
    """Detect domed/curved rotational caps (with or without recessed cross/hex/through slots)
    and rebuild them with smooth human-SubD concentric radial rings & uniform polar-to-quad
    diamond step-downs (BVH-clamped <= `max_dev_mm`, 0 n-gons, 0 slivers).

    Handles:
      - Full 360-deg curved rotational dome caps (solid or with a central recessed '+'/hex/bore hole)
      - Slotted/notched rotational dome halves (e.g., combo slotted+Phillips pan-head fasteners)

    Returns:
        Dict with ``caps_rebuilt``, ``full_domes_rebuilt``, ``slotted_domes_rebuilt``,
        ``faces_before``, ``faces_after``, ``max_dev_mm``.
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    if mm_per_unit is None:
        mm_per_u = unit_scale_mod.resolve_mm_per_unit(unit_scale=unit_scale or "meters")
    else:
        mm_per_u = float(mm_per_unit)
    max_dev_u = float(max_dev_mm) / max(mm_per_u, 1e-9)

    bm.normal_update()
    bm.verts.index_update()
    bm.faces.index_update()
    if len(bm.faces) < 12:
        return {
            "caps_rebuilt": 0,
            "full_domes_rebuilt": 0,
            "slotted_domes_rebuilt": 0,
            "faces_before": len(bm.faces),
            "faces_after": len(bm.faces),
            "max_dev_mm": 0.0,
        }

    owns_bvh = ref_bvh is None
    if ref_bvh is None:
        ref_bvh = BVHTree.FromBMesh(bm)

    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    uv_layers = list(bm.loops.layers.uv) if preserve_uvs else []
    faces_before_total = len(bm.faces)

    # Partition bm.faces into smooth patches delimited by sharp/seam/material/boundary edges
    visited = set()
    patches: list[tuple[list, int]] = []
    for seed in bm.faces:
        if not seed.is_valid or seed in visited or seed.normal.length < 0.5:
            continue
        m0 = seed.material_index
        q = deque([seed])
        visited.add(seed)
        cl = []
        while q:
            cf = q.popleft()
            cl.append(cf)
            for e in cf.edges:
                if e.is_boundary or not e.smooth or e.seam or len(e.link_faces) != 2:
                    continue
                of = e.link_faces[0] if e.link_faces[1] == cf else e.link_faces[1]
                if (
                    of not in visited
                    and of.is_valid
                    and of.material_index == m0
                    and of.normal.length > 0.5
                    and of.normal.dot(cf.normal) >= cos_sharp
                ):
                    visited.add(of)
                    q.append(of)
        if len(cl) >= 12:
            patches.append((cl, m0))

    caps_rebuilt = 0
    full_rebuilt = 0
    slotted_rebuilt = 0
    observed_max_dev_u = 0.0

    for cl_faces, m0 in patches:
        if any(not f.is_valid for f in cl_faces):
            continue

        # Measure curvature spread and area-weighted mean dome axis
        n_sum = Vector((0.0, 0.0, 0.0))
        for f in cl_faces:
            n_sum += f.normal * max(f.calc_area(), 1e-12)
        if n_sum.length <= 1e-12:
            continue
        cap_axis = n_sum.normalized()
        cap_axis_np = np.array(tuple(cap_axis), dtype=np.float64)

        min_dot = min(float(f.normal.normalized().dot(cap_axis)) for f in cl_faces if f.normal.length > 0.5)
        max_spread_deg = math.degrees(math.acos(max(-1.0, min(1.0, min_dot))))
        # Must be a curved/domed cap (not a flat plate and not a full cylinder barrel wrapping past 95 deg)
        if max_spread_deg < 6.0 or min_dot < -0.05:
            continue

        # Extract directed boundary loops of this smooth patch using BMVert handles
        cl_set = set(cl_faces)
        dir_edges: list[tuple[object, object]] = []
        adj_v: dict[object, list[object]] = {}
        for f in cl_faces:
            for l in f.loops:
                e = l.edge
                if sum(lf in cl_set for lf in e.link_faces) == 1:
                    va, vb = l.vert, l.link_loop_next.vert
                    dir_edges.append((va, vb))
                    adj_v.setdefault(va, []).append(vb)

        used_de = set()
        bm_loops: list[list[object]] = []
        for sa, sb in dir_edges:
            if (sa, sb) in used_de:
                continue
            lp = [sa]
            ca, cb = sa, sb
            guard = 0
            while guard < len(dir_edges) + 4:
                guard += 1
                used_de.add((ca, cb))
                if cb == sa:
                    break
                lp.append(cb)
                nxts = [nb for nb in adj_v.get(cb, ()) if (cb, nb) not in used_de]
                if not nxts:
                    lp = []
                    break
                ca, cb = cb, nxts[0]
            if len(lp) >= 3 and cb == sa:
                bm_loops.append(lp)

        if len(bm_loops) not in (1, 2):
            continue

        # Orthonormal 2D projection frame perpendicular to cap_axis
        all_patch_verts = list({v for f in cl_faces for v in f.verts})
        pts_all = np.array([tuple(v.co) for v in all_patch_verts], dtype=np.float64)
        origin = pts_all.mean(axis=0)
        ref_v = np.array([1.0, 0.0, 0.0]) if abs(cap_axis_np[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        u_axis = np.cross(cap_axis_np, ref_v)
        u_axis /= max(float(np.linalg.norm(u_axis)), 1e-12)
        v_axis = np.cross(cap_axis_np, u_axis)
        v_axis /= max(float(np.linalg.norm(v_axis)), 1e-12)

        def _proj2(vlist) -> np.ndarray:
            arr = np.array([tuple(v.co) for v in vlist], dtype=np.float64)
            return np.column_stack([(arr - origin) @ u_axis, (arr - origin) @ v_axis])

        loop_2ds = [_proj2(lp) for lp in bm_loops]
        loop_areas = [_signed_area_2d(l2) for l2 in loop_2ds]

        # Ensure outer loop has positive (CCW) signed area
        if max(loop_areas) <= 1e-12:
            v_axis = -v_axis
            cap_axis_np = -cap_axis_np
            cap_axis = Vector(tuple(cap_axis_np))
            loop_2ds = [_proj2(lp) for lp in bm_loops]
            loop_areas = [_signed_area_2d(l2) for l2 in loop_2ds]

        outer_candidates = [i for i, a in enumerate(loop_areas) if a > 1e-12]
        inner_candidates = [i for i, a in enumerate(loop_areas) if a < -1e-12]
        if len(outer_candidates) != 1:
            continue
        oi = outer_candidates[0]
        outer_bm = bm_loops[oi]
        outer_2d = loop_2ds[oi]
        inner_bm = bm_loops[inner_candidates[0]] if len(inner_candidates) == 1 else None
        inner_2d = loop_2ds[inner_candidates[0]] if len(inner_candidates) == 1 else None

        # Check dome height rise along cap_axis (exclude flat caps handled elsewhere)
        axial_vals = (pts_all - origin) @ cap_axis_np
        h_min, h_max = float(axial_vals.min()), float(axial_vals.max())
        ext_2d = outer_2d.max(axis=0) - outer_2d.min(axis=0)
        span_2d = max(float(ext_2d.max()), 1e-9)
        if (h_max - h_min) < 0.015 * span_2d:
            continue

        # Determine if this patch is a FULL 360-deg circular dome cap OR a SLOTTED rotational dome half
        center_full = outer_2d.mean(axis=0)
        rs_full = np.linalg.norm(outer_2d - center_full[None, :], axis=1)
        r_mean_full = float(rs_full.mean())
        cv_full = float(rs_full.std() / max(r_mean_full, 1e-12))
        outer_axial_span = float(np.ptp((np.array([tuple(v.co) for v in outer_bm]) - origin) @ cap_axis_np))
        is_full_circle = (
            len(outer_bm) >= 12
            and cv_full <= 0.12
            and outer_axial_span <= 0.25 * max(r_mean_full, 1e-9)
        )

        candidates_2d: list[tuple[dict, list[object], str]] = []

        if is_full_circle:
            bnd_full = list(outer_bm) + (list(inner_bm) if inner_bm is not None else [])
            for ex_rings, c_rat in ((0, 0.20), (1, 0.15), (2, 0.12), (3, 0.10)):
                try:
                    cand_full = build_concentric_polar_cap_2d(
                        outer_2d,
                        inner_loop_2d=inner_2d,
                        min_inner_segs=min_inner_segs,
                        collar_ratio=c_rat,
                        max_step_levels=4,
                        extra_mid_rings=ex_rings,
                    )
                except ValueError:
                    cand_full = None
                if cand_full is not None and cand_full["faces"]:
                    candidates_2d.append((cand_full, bnd_full, "full"))
        elif inner_bm is None and len(cl_faces) >= 24 and max_spread_deg >= 10.0:
            arc_det = _detect_circular_arc_run(outer_2d)
            if arc_det is not None:
                arc_idxs, slot_idxs, c_arc, _r_arc = arc_det
                arc_2d = outer_2d[arc_idxs]
                slot_2d = outer_2d[slot_idxs]
                bnd_sl = [outer_bm[i] for i in arc_idxs] + [outer_bm[i] for i in slot_idxs]
                # Choose concentric ring count so curvature per ring >= 5 deg (0 flat_waste) and <= max_dev_mm
                est_rings = max(5, min(7, int(round(max_spread_deg / 7.5))))
                for n_try in (est_rings, est_rings + 1, max(4, est_rings - 1), est_rings + 2):
                    cand_sl = _build_slotted_dome_half_2d(arc_2d, slot_2d, c_arc, n_rings=n_try, smooth_iters=6)
                    if cand_sl is not None and cand_sl["faces"]:
                        candidates_2d.append((cand_sl, bnd_sl, "slotted"))

        if not candidates_2d:
            continue

        # Build local BVH strictly from this smooth dome patch so raycasts land ONLY on this dome surface!
        bm_patch = bmesh.new()
        pv_map = {}
        for f in cl_faces:
            bvs = []
            for v in f.verts:
                nv = pv_map.get(v)
                if nv is None:
                    nv = bm_patch.verts.new(v.co)
                    pv_map[v] = nv
                bvs.append(nv)
            try:
                bm_patch.faces.new(bvs)
            except ValueError:
                pass
        bm_patch.normal_update()
        patch_bvh = BVHTree.FromBMesh(bm_patch)
        bm_patch.free()

        ray_pad = max(h_max - h_min, span_2d) * 0.5 + 1e-4
        del_edges = {e for f in cl_faces for e in f.edges if all(lf in cl_set for lf in e.link_faces)}

        # Evaluate candidate ring counts in order (fewest rings first -> picks cleanest zero-sliver <= max_dev_mm cap!)
        chosen_bundle = None
        for topo_2d, bnd_bm_order, mode_tag in candidates_2d:
            n_bnd = len(bnd_bm_order)
            verts_2d = topo_2d["verts_2d"]
            new_verts_3d: dict[int, Vector] = {}
            proj_ok = True
            patch_max_dev = 0.0

            for vid in range(n_bnd, len(verts_2d)):
                p2 = verts_2d[vid]
                p_plane = origin + u_axis * float(p2[0]) + v_axis * float(p2[1])
                ray_orig = Vector(tuple(p_plane + cap_axis_np * (h_max + ray_pad)))
                loc, _hn, _hi, _dist = patch_bvh.ray_cast(ray_orig, -cap_axis)
                if loc is None:
                    ray_orig_lo = Vector(tuple(p_plane + cap_axis_np * (h_min - ray_pad)))
                    loc, _hn, _hi, _dist = patch_bvh.ray_cast(ray_orig_lo, cap_axis)
                if loc is None:
                    loc, _hn, _hi, _dist = patch_bvh.find_nearest(
                        Vector(tuple(p_plane + cap_axis_np * (0.5 * (h_min + h_max))))
                    )
                if loc is None:
                    proj_ok = False
                    break
                _rl, _rn, _ri, rdist = ref_bvh.find_nearest(loc)
                if rdist is None or rdist > max_dev_u:
                    proj_ok = False
                    break
                if rdist > patch_max_dev:
                    patch_max_dev = float(rdist)
                new_verts_3d[vid] = loc.copy()

            if not proj_ok:
                continue

            # 6 iterations of 3D dome-surface Laplacian relaxation locked to patch_bvh
            all_3d: dict[int, np.ndarray] = {
                i: np.array(tuple(bnd_bm_order[i].co), dtype=np.float64) for i in range(n_bnd)
            }
            for vid, vec in new_verts_3d.items():
                all_3d[vid] = np.array(tuple(vec), dtype=np.float64)

            new_faces_vids = list(topo_2d["faces"])
            collar_vset = set(topo_2d.get("collar_loop", ()))
            int_adj: dict[int, set[int]] = {}
            int_faces_of: dict[int, list[tuple[int, ...]]] = {}
            for fp in new_faces_vids:
                mp = len(fp)
                for k in range(mp):
                    a, b = fp[k], fp[(k + 1) % mp]
                    if a >= n_bnd:
                        int_adj.setdefault(a, set()).add(b)
                        int_faces_of.setdefault(a, []).append(fp)
                    if b >= n_bnd:
                        int_adj.setdefault(b, set()).add(a)

            for _rx in range(6):
                for vid, nbs in int_adj.items():
                    if not nbs or vid in collar_vset:
                        continue
                    avg = np.mean([all_3d[nb] for nb in nbs], axis=0)
                    cand_3d = 0.45 * all_3d[vid] + 0.55 * avg
                    loc, _hn, _hi, _d = patch_bvh.find_nearest(Vector(tuple(cand_3d)))
                    if loc is None:
                        continue
                    _rl, _rn, _ri, rd = ref_bvh.find_nearest(loc)
                    if rd is None or rd > max_dev_u:
                        continue
                    # Reject any relaxation step that would fold/invert an incident face
                    old_p = all_3d[vid]
                    new_p = np.array(tuple(loc), dtype=np.float64)
                    all_3d[vid] = new_p
                    fold_bad = False
                    for fp in int_faces_of.get(vid, ()):
                        p3 = [all_3d[i] for i in fp]
                        for ti in range(1, len(p3) - 1):
                            fn = np.cross(p3[ti] - p3[0], p3[ti + 1] - p3[0])
                            fl = float(np.linalg.norm(fn))
                            if fl <= 1e-14 or float(np.dot(fn / fl, cap_axis_np)) <= 0.15:
                                fold_bad = True
                                break
                        if fold_bad:
                            break
                    if fold_bad:
                        all_3d[vid] = old_p
                    else:
                        new_verts_3d[vid] = loc.copy()

            # Split any rare corner sliver quad along its best diagonal
            final_faces_vids = []
            faces_ok = True
            for fp in new_faces_vids:
                p3 = [all_3d[i] for i in fp]
                if _poly_is_sliver_3d(p3):
                    if len(fp) == 4:
                        split_ok = False
                        for t1, t2 in (
                            ((fp[0], fp[1], fp[2]), (fp[0], fp[2], fp[3])),
                            ((fp[1], fp[2], fp[3]), (fp[1], fp[3], fp[0])),
                        ):
                            if not _tri_is_sliver_3d(all_3d[t1[0]], all_3d[t1[1]], all_3d[t1[2]]) and not _tri_is_sliver_3d(
                                all_3d[t2[0]], all_3d[t2[1]], all_3d[t2[2]]
                            ):
                                final_faces_vids.extend([t1, t2])
                                split_ok = True
                                break
                        if not split_ok:
                            faces_ok = False
                            break
                    else:
                        faces_ok = False
                        break
                else:
                    final_faces_vids.append(fp)

            if faces_ok:
                new_faces_vids = final_faces_vids
                for fp in new_faces_vids:
                    p3 = [all_3d[i] for i in fp]
                    cent3 = Vector(tuple(np.mean(p3, axis=0)))
                    _cl, _cn, _ci, cdist = ref_bvh.find_nearest(cent3)
                    if cdist is None or cdist > max_dev_u:
                        faces_ok = False
                        break
                    if cdist > patch_max_dev:
                        patch_max_dev = float(cdist)
                    # Also verify non-boundary/non-collar edge midpoints stay within max_dev_u
                    mp_n = len(p3)
                    for ek in range(mp_n):
                        ea, eb = fp[ek], fp[(ek + 1) % mp_n]
                        if (ea < n_bnd and eb < n_bnd) or (ea in collar_vset and eb in collar_vset):
                            continue
                        mid3 = Vector(tuple(0.5 * (p3[ek] + p3[(ek + 1) % mp_n])))
                        _ml, _mn, _mi, mdist = ref_bvh.find_nearest(mid3)
                        if mdist is None or mdist > max_dev_u:
                            faces_ok = False
                            break
                        if mdist > patch_max_dev:
                            patch_max_dev = float(mdist)
                    if not faces_ok:
                        break
                    fn = np.cross(p3[1] - p3[0], p3[2] - p3[0])
                    fl = float(np.linalg.norm(fn))
                    if fl <= 1e-14 or float(np.dot(fn / fl, cap_axis_np)) <= 0.05:
                        faces_ok = False
                        break
            if not faces_ok:
                continue

            # Verify reverse Hausdorff (every original dome patch vertex -> new rebuilt patch <= max_dev_u)
            max_vid_used = max(all_3d.keys()) + 1
            poly_verts = [
                tuple(all_3d[i]) if i in all_3d else (0.0, 0.0, 0.0) for i in range(max_vid_used)
            ]
            new_patch_bvh = BVHTree.FromPolygons(poly_verts, new_faces_vids)
            rev_ok = True
            for orig_v in all_patch_verts:
                _nl, _nn, _ni, ndist = new_patch_bvh.find_nearest(orig_v.co)
                if ndist is None or ndist > max_dev_u:
                    rev_ok = False
                    break
                if ndist > patch_max_dev:
                    patch_max_dev = float(ndist)
            del new_patch_bvh
            if not rev_ok:
                continue

            # Verify no edge conflict with existing non-patch edges
            bnd_edges_ok = True
            for fp in new_faces_vids:
                mp = len(fp)
                for k in range(mp):
                    a, b = fp[k], fp[(k + 1) % mp]
                    if a < n_bnd and b < n_bnd:
                        va, vb = bnd_bm_order[a], bnd_bm_order[b]
                        ex = bm.edges.get((va, vb))
                        if ex is not None and ex not in del_edges and not any(lf in cl_set for lf in ex.link_faces):
                            bnd_edges_ok = False
                            break
                if not bnd_edges_ok:
                    break
            if not bnd_edges_ok:
                continue

            chosen_bundle = (topo_2d, bnd_bm_order, mode_tag, verts_2d, new_verts_3d, new_faces_vids, patch_max_dev)
            break

        if chosen_bundle is None:
            continue
        topo_2d, bnd_bm_order, mode_tag, verts_2d, new_verts_3d, new_faces_vids, patch_max_dev = chosen_bundle
        n_bnd = len(bnd_bm_order)

        # Capture original 2D triangles + UVs for exact UV preservation
        tri_2d_list = []
        tri_uv_lists = [[] for _ in uv_layers]
        if uv_layers:
            for f in cl_faces:
                fl = list(f.loops)
                p_f = np.array(
                    [
                        [
                            float(np.dot(np.array(lp.vert.co) - origin, u_axis)),
                            float(np.dot(np.array(lp.vert.co) - origin, v_axis)),
                        ]
                        for lp in fl
                    ],
                    dtype=np.float64,
                )
                for k in range(1, len(fl) - 1):
                    tri_2d_list.append([p_f[0], p_f[k], p_f[k + 1]])
                    for ui, uvl in enumerate(uv_layers):
                        tri_uv_lists[ui].append([tuple(fl[0][uvl].uv), tuple(fl[k][uvl].uv), tuple(fl[k + 1][uvl].uv)])
        tri_2d_arr = np.asarray(tri_2d_list, dtype=np.float64) if tri_2d_list else np.zeros((0, 3, 2))
        tri_uv_arrs = [np.asarray(ul, dtype=np.float64) for ul in tri_uv_lists]

        # Atomically replace patch faces & interior verts
        bnd_set = set(bnd_bm_order)
        int_drop = [v for v in all_patch_verts if v not in bnd_set]
        sm_flag = any(f.smooth for f in cl_faces)

        # Create new interior BMVerts first
        vmap: dict[int, object] = {i: bnd_bm_order[i] for i in range(n_bnd)}
        created_verts = []
        for vid in range(n_bnd, len(verts_2d)):
            nv = bm.verts.new(new_verts_3d[vid])
            vmap[vid] = nv
            created_verts.append(nv)

        new_bm_polys = [tuple(vmap[i] for i in fp) for fp in new_faces_vids]
        ok_rep = _atomic_replace_faces_bm(bm, list(cl_faces), new_bm_polys, m0, sm_flag, [], drop_verts=int_drop)
        if not ok_rep:
            for nv in created_verts:
                if nv.is_valid and not nv.link_faces:
                    bm.verts.remove(nv)
            continue

        # Re-apply exact interpolated UVs onto newly created dome faces
        if uv_layers:
            uv_cache: dict[int, list[tuple[float, float]]] = {}
            inv_vmap = {bmv: vid for vid, bmv in vmap.items()}
            created_vset = set(vmap.values())
            for f in bm.faces:
                if not f.is_valid or f.material_index != m0:
                    continue
                if all(v in created_vset for v in f.verts) and any(v in created_verts for v in f.verts):
                    for lp in f.loops:
                        vid = inv_vmap.get(lp.vert)
                        if vid is None:
                            continue
                        uvs = uv_cache.get(vid)
                        if uvs is None:
                            uvs = _sample_uv_barycentric(verts_2d[vid], tri_2d_arr, tri_uv_arrs)
                            uv_cache[vid] = uvs
                        for uvl, uv_xy in zip(uv_layers, uvs):
                            lp[uvl].uv = uv_xy

        caps_rebuilt += 1
        if mode_tag == "full":
            full_rebuilt += 1
        else:
            slotted_rebuilt += 1
        if patch_max_dev > observed_max_dev_u:
            observed_max_dev_u = patch_max_dev

    _clean_wire_edges_bm(bm)
    bm.normal_update()
    if owns_bvh:
        del ref_bvh

    return {
        "caps_rebuilt": caps_rebuilt,
        "full_domes_rebuilt": full_rebuilt,
        "slotted_domes_rebuilt": slotted_rebuilt,
        "faces_before": faces_before_total,
        "faces_after": len(bm.faces),
        "max_dev_mm": round(observed_max_dev_u * mm_per_u, 5),
    }


def rebuild_concentric_dome_caps(
    obj,
    sharp_deg: float = 30.0,
    max_dev_mm: float = 0.025,
    unit_scale: str | float | None = "meters",
    mm_per_unit: float | None = None,
    min_inner_segs: int = 8,
    preserve_uvs: bool = True,
    sync_seams: bool = True,
) -> dict:
    """Object-level wrapper around `rebuild_concentric_dome_cap` for Blender mesh objects."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    res = rebuild_concentric_dome_cap(
        bm,
        ref_bvh=None,
        sharp_deg=sharp_deg,
        max_dev_mm=max_dev_mm,
        unit_scale=unit_scale,
        mm_per_unit=mm_per_unit,
        min_inner_segs=min_inner_segs,
        preserve_uvs=preserve_uvs,
    )
    if sync_seams:
        _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    bm.to_mesh(obj.data)
    bm.free()
    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()
    return res


def clean_planar_islands_and_poles(
    obj,
    flat_deg: float = 0.95,
    sharp_deg: float = 30.0,
    unit_scale: str | float | None = "meters",
    mm_per_unit: float | None = None,
    max_dev_mm: float = 0.025,
    sync_seams: bool = True,
    loops_first: bool = False,
) -> dict:
    """Watertight, BVH-deviation-clamped planar island, quad-strip, and curved star-pole cleanup.

    Designed for complex stepped hard-surface parts (finned heatsinks, beveled L-brackets,
    extruded tabs, stepped baseplates) where global `dissolve_limit` breaks quad flow and
    unclamped local edits drift off curved bevels.

    Guarantees:
      - Zero new open/boundary or non-manifold edges (atomic rollback per edit).
      - Surface deviation strictly clamped against the original mesh BVH (`<= max_dev_mm`).
      - Zero sliver quads/tris introduced (`_quad_is_sliver_3d` / `_tri_is_sliver_3d` guarded).
      - Preserves materials, UVs, and sharp/seam creases.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    if mm_per_unit is None:
        if unit_scale is None:
            _, mm_per_u = unit_scale_mod.detect_blender_unit_scale(bpy.context.scene)
        else:
            mm_per_u = unit_scale_mod.resolve_mm_per_unit(unit_scale=unit_scale)
    else:
        mm_per_u = float(mm_per_unit)

    bm_ref = bmesh.new()
    bm_ref.from_mesh(obj.data)
    ref_bvh = BVHTree.FromBMesh(bm_ref)
    bm_ref.free()

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    tris_before = sum(max(0, len(f.verts) - 2) for f in bm.faces)
    _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)

    # 1. Join coplanar/smooth triangles into clean quads
    raw_tris = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
    if len(raw_tris) >= 2:
        bmesh.ops.join_triangles(
            bm,
            faces=raw_tris,
            cmp_seam=False,
            cmp_sharp=True,
            cmp_uvs=False,
            cmp_vcols=False,
            cmp_materials=True,
            angle_face_threshold=math.radians(min(25.0, sharp_deg)),
            angle_shape_threshold=math.radians(60.0),
        )
    tris_joined = _join_coplanar_tris_atomic(bm, flat_deg=1.0, sharp_deg=sharp_deg)
    poles_fixed = _offload_curved_star_poles_bvh(
        bm, ref_bvh, mm_per_unit=mm_per_u, max_dev_mm=max_dev_mm, max_dihedral_deg=15.0, sharp_deg=sharp_deg, max_iters=96
    )

    loops_dissolved = 0
    islands_removed = 0
    strips_removed = 0
    pruned_verts = 0
    domes_rebuilt = 0
    endcaps_aligned = 0
    verts_relaxed = 0

    def _flat_vert_share() -> float:
        cos_a = math.cos(math.radians(1.0))
        nv = len(bm.verts)
        if nv == 0:
            return 0.0
        fw = 0
        for v in bm.verts:
            if not v.is_valid or v.is_boundary or len(v.link_faces) < 3:
                continue
            fs = list(v.link_faces)
            n0 = fs[0].normal
            if n0.length > 0.5 and all(f.normal.length > 0.5 and f.normal.dot(n0) >= cos_a for f in fs[1:]):
                fw += 1
        return fw / nv

    # Wave B1 / v3 Step 1b: Rebuild curved rotational dome caps (solid, recessed '+'/hex, or slotted)
    # with clean human-SubD concentric rings BEFORE any flat-island or greedy vertex pruning!
    dome_res = rebuild_concentric_dome_cap(
        bm,
        ref_bvh=ref_bvh,
        sharp_deg=sharp_deg,
        max_dev_mm=max_dev_mm,
        mm_per_unit=mm_per_u,
        preserve_uvs=True,
    )
    domes_rebuilt = int(dome_res.get("caps_rebuilt", 0))
    if domes_rebuilt > 0:
        _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)

    if loops_first:
        loops_dissolved += _dissolve_coplanar_loops_bvh(
            bm,
            ref_bvh,
            mm_per_unit=mm_per_u,
            max_dev_mm=max_dev_mm,
            flat_deg=min(0.8, flat_deg),
            max_passes=64,
            min_quad_rate=0.755,
            max_star_rate=0.018,
        )
        if _flat_vert_share() <= 0.05:
            try:
                import retopo_hardsurface as _rhs  # noqa: PLC0415

                ec_r = _rhs.align_bevel_endcap_loops(
                    bm, flat_deg=flat_deg, sharp_deg=sharp_deg, max_dev_mm=max_dev_mm, mm_per_unit=mm_per_u
                )
                endcaps_aligned += int(ec_r.get("endcaps_aligned", 0))
                rx_r = _rhs.relax_quad_flow_tangential(
                    bm, bvh=ref_bvh, iters=3, max_dev_mm=min(0.02, max_dev_mm), mm_per_unit=mm_per_u
                )
                verts_relaxed += int(rx_r.get("verts_relaxed", 0))
            except Exception:  # noqa: BLE001
                pass
            _clean_wire_edges_bm(bm)
            bm.normal_update()
            sharp_count, seam_count = _mark_sharp_and_seams(bm, sharp_deg=sharp_deg) if sync_seams else (0, 0)
            tris_after = sum(max(0, len(f.verts) - 2) for f in bm.faces)
            bm.to_mesh(obj.data)
            bm.free()
            if len(obj.data.polygons):
                obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
            obj.data.update()
            return {
                "tris_before": tris_before,
                "tris_after": tris_after,
                "islands_verts_removed": 0,
                "strip_verts_removed": 0,
                "pruned_verts": 0,
                "loop_edges_dissolved": loops_dissolved,
                "tris_joined": tris_joined,
                "poles_fixed": poles_fixed,
                "domes_rebuilt": domes_rebuilt,
                "endcaps_aligned": endcaps_aligned,
                "verts_relaxed": verts_relaxed,
                "sharp_edges": sharp_count,
                "seam_edges": seam_count,
            }

    # 2. Clean single-loop coplanar flat islands first while quad headroom is high
    # (includes Wave B1 rail-aligned bevel end-cap candidate!)
    islands_removed = _clean_single_loop_islands_bvh(
        bm, ref_bvh, mm_per_unit=mm_per_u, max_dev_mm=max_dev_mm, flat_deg=flat_deg, max_rim=200, min_quad_rate=0.76
    )

    # 3. Iterative open flat quad-strip dissolve + island cleanup + tri pairing + flat-vert prune + pole offload
    for _ in range(4):
        s1 = _dissolve_flat_quad_strips_qt_bvh(
            bm,
            ref_bvh,
            mm_per_unit=mm_per_u,
            max_dev_mm=max_dev_mm,
            flat_deg=flat_deg,
            min_chain_len=3,
            max_passes=48,
            min_quad_rate=0.760,
        )
        i1 = _clean_single_loop_islands_bvh(
            bm, ref_bvh, mm_per_unit=mm_per_u, max_dev_mm=max_dev_mm, flat_deg=flat_deg, max_rim=200, min_quad_rate=0.752
        )
        q0 = _pair_isolated_tris_atomic(bm, flat_deg=flat_deg, sharp_deg=sharp_deg, max_iters=120)
        p1 = _prune_flat_verts_bvh(
            bm, ref_bvh, mm_per_unit=mm_per_u, max_dev_mm=max_dev_mm, flat_deg=flat_deg, min_quad_rate=0.751, max_rounds=32
        )
        q1 = _pair_isolated_tris_atomic(bm, flat_deg=flat_deg, sharp_deg=sharp_deg, max_iters=120)
        f1 = _offload_curved_star_poles_bvh(
            bm, ref_bvh, mm_per_unit=mm_per_u, max_dev_mm=max_dev_mm, max_dihedral_deg=15.0, sharp_deg=sharp_deg, max_iters=96
        )
        strips_removed += s1
        islands_removed += i1
        pruned_verts += p1
        tris_joined += q0 + q1
        poles_fixed += f1
        if s1 + i1 + q0 + p1 + q1 + f1 == 0:
            break

    # 4. Compress remaining redundant transverse coplanar quad loops safely
    loops_dissolved += _dissolve_coplanar_loops_bvh(
        bm,
        ref_bvh,
        mm_per_unit=mm_per_u,
        max_dev_mm=max_dev_mm,
        flat_deg=min(0.8, flat_deg),
        max_passes=64,
        min_quad_rate=0.78,
        max_star_rate=0.018,
    )

    # 5. If residual flat interior vertices still exceed ~9.5%, do one final high-precision strip/island/prune sweep
    if _flat_vert_share() > 0.095:
        for _ in range(3):
            s2 = _dissolve_flat_quad_strips_qt_bvh(
                bm,
                ref_bvh,
                mm_per_unit=mm_per_u,
                max_dev_mm=max_dev_mm,
                flat_deg=flat_deg,
                min_chain_len=2,
                max_passes=24,
                min_quad_rate=0.7505,
            )
            q2 = _pair_isolated_tris_atomic(bm, flat_deg=flat_deg, sharp_deg=sharp_deg, max_iters=120)
            i2 = _clean_single_loop_islands_bvh(
                bm, ref_bvh, mm_per_unit=mm_per_u, max_dev_mm=max_dev_mm, flat_deg=flat_deg, max_rim=200, min_quad_rate=0.7501
            )
            p2 = _prune_flat_verts_bvh(
                bm, ref_bvh, mm_per_unit=mm_per_u, max_dev_mm=max_dev_mm, flat_deg=flat_deg, min_quad_rate=0.7501, max_rounds=32
            )
            q3 = _pair_isolated_tris_atomic(bm, flat_deg=flat_deg, sharp_deg=sharp_deg, max_iters=120)
            strips_removed += s2
            islands_removed += i2
            pruned_verts += p2
            tris_joined += q2 + q3
            if s2 + i2 + p2 + q2 + q3 == 0 or _flat_vert_share() <= 0.092:
                break

    # Wave B1 / v3 Step 6: Final guarded bevel end-cap alignment + tangential quad-flow relaxation
    try:
        import retopo_hardsurface as _rhs  # noqa: PLC0415

        fw_pre = _flat_vert_share()
        ng0, sl0, sp0, qr0 = _rhs._bmesh_audit_tuple(bm, sharp_deg=sharp_deg)
        bm_ec = bm.copy()
        ec_post = _rhs.align_bevel_endcap_loops(
            bm_ec, flat_deg=flat_deg, sharp_deg=sharp_deg, max_dev_mm=max_dev_mm, mm_per_unit=mm_per_u
        )
        if ec_post.get("endcaps_aligned", 0) > 0:
            ng1, sl1, sp1, qr1 = _rhs._bmesh_audit_tuple(bm_ec, sharp_deg=sharp_deg)
            # Check flat_waste stays safely <= 0.092 (or <= fw_pre)
            cos_a = math.cos(math.radians(1.0))
            nv_ec = max(len(bm_ec.verts), 1)
            fw_ec = sum(
                1
                for v in bm_ec.verts
                if v.is_valid
                and not v.is_boundary
                and len(v.link_faces) >= 3
                and v.link_faces[0].normal.length > 0.5
                and all(f.normal.length > 0.5 and f.normal.dot(v.link_faces[0].normal) >= cos_a for f in v.link_faces[1:])
            ) / nv_ec
            if (
                ng1 <= ng0
                and sl1 <= sl0
                and (sp1 <= sp0 + 1 or (sp1 / max(nv_ec, 1)) <= 0.015)
                and (qr1 >= 0.755 or qr1 >= qr0 - 1e-4)
                and (fw_ec <= 0.092 or fw_ec <= fw_pre + 0.002)
            ):
                bm.free()
                bm = bm_ec
                endcaps_aligned += int(ec_post.get("endcaps_aligned", 0))
            else:
                bm_ec.free()
        else:
            bm_ec.free()

        rx_post = _rhs.relax_quad_flow_tangential(
            bm, bvh=ref_bvh, iters=3, max_dev_mm=min(0.02, max_dev_mm), mm_per_unit=mm_per_u
        )
        verts_relaxed += int(rx_post.get("verts_relaxed", 0))
    except Exception:  # noqa: BLE001
        pass

    _clean_wire_edges_bm(bm)
    bm.normal_update()
    sharp_count, seam_count = (0, 0)
    if sync_seams:
        sharp_count, seam_count = _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)

    tris_after = sum(max(0, len(f.verts) - 2) for f in bm.faces)
    bm.to_mesh(obj.data)
    bm.free()
    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()

    return {
        "tris_before": tris_before,
        "tris_after": tris_after,
        "islands_verts_removed": islands_removed,
        "strip_verts_removed": strips_removed,
        "pruned_verts": pruned_verts,
        "loop_edges_dissolved": loops_dissolved,
        "tris_joined": tris_joined,
        "poles_fixed": poles_fixed,
        "domes_rebuilt": domes_rebuilt,
        "endcaps_aligned": endcaps_aligned,
        "verts_relaxed": verts_relaxed,
        "sharp_edges": sharp_count,
        "seam_edges": seam_count,
    }


def retopo_planar_holes(
    obj,
    unit_scale: str | float | None = "studs",
    ring_width_ratio: float = 0.35,
    flat_deg: float = 1.0,
    sharp_deg: float = 30.0,
    dissolve_collinear_sides: bool = True,
    clean_flat_caps: bool = True,
    use_square_collar: bool = True,
    preserve_uvs: bool = True,
    sync_seams: bool = True,
    weighted_normal: bool = False,
    skip_before_audit: bool = False,
    skip_plane_keys: set | None = None,
) -> dict:
    """Detect planar regions with holes on a Blender mesh object and rebuild them with clean quad support loops.

    Args:
        obj: Blender mesh object (modified in place).
        unit_scale: Physical unit scale name/float (``"studs"``, ``"meters"``, ``"mm"``, or ``None`` to auto-detect).
        ring_width_ratio: Target concentric support ring width as fraction of each hole's characteristic radius.
        flat_deg: Coplanar face clustering tolerance in degrees.
        sharp_deg: Sharp edge angle threshold in degrees for crease/seam synchronization.
        dissolve_collinear_sides: Dissolve strictly coplanar collinear perimeter wall ribs before hole bridging.
        clean_flat_caps: Also clean dense convex hole-free flat caps with a 1-ring inward quad loop.
        use_square_collar: Wrap high-segment convex holes in a safe local 8-vert axis-aligned transition collar.
        preserve_uvs: Interpolate and preserve all active UV layers across rebuilt planar faces.
        sync_seams: Synchronize UV seams onto all sharp edges.
        weighted_normal: Apply Blender `WEIGHTED_NORMAL(keep_sharp=True)` after cleanup.

    Returns:
        Dict with before/after metrics, counts of processed regions/holes/rings, and `topo_audit` report.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    if unit_scale is None:
        _, mm_per_unit = unit_scale_mod.detect_blender_unit_scale(bpy.context.scene)
    else:
        mm_per_unit = unit_scale_mod.resolve_mm_per_unit(unit_scale=unit_scale)

    tris_raw_before = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
    before_audit = (
        None
        if skip_before_audit
        else topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)
    )

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()

    # Step 1: Detect all planar regions with holes FIRST, before mutating topology.
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    polys = [tuple(v.index for v in f.verts) for f in bm.faces]
    mats = [f.material_index for f in bm.faces]

    regions = detect_planar_holes(pts, polys, material_indices=mats, flat_deg=flat_deg)
    if skip_plane_keys and regions:
        filtered_regs = []
        for reg in regions:
            n_r = reg.get("normal", [0.0, 0.0, 0.0])
            pk = (round(float(reg.get("plane_d", 0.0)), 3), round(float(n_r[0]), 2), round(float(n_r[1]), 2), round(float(n_r[2]), 2))
            if pk in skip_plane_keys:
                continue
            filtered_regs.append(reg)
        regions = filtered_regs

    uv_layers = list(bm.loops.layers.uv) if preserve_uvs else []

    # Capture original face/vert handles AND original 2D triangles + UVs for ALL planar-hole regions BEFORE deleting!
    region_specs = []
    all_cluster_faces = []
    all_keep_verts = set()
    for reg in regions:
        cl_faces = [bm.faces[fi] for fi in reg["face_indices"]]
        outer_bm_verts = [bm.verts[vi] for vi in reg["outer_loop"]]
        hole_bm_verts_list = [[bm.verts[vi] for vi in hl] for hl in reg["hole_loops"]]
        origin = np.asarray(reg["origin"], dtype=np.float64)
        u_axis = np.asarray(reg["u_axis"], dtype=np.float64)
        v_axis = np.asarray(reg["v_axis"], dtype=np.float64)
        smooth_flag = any(f.smooth for f in cl_faces)

        tri_2d_list = []
        tri_uv_lists = [[] for _ in uv_layers]
        for f in cl_faces:
            fl = list(f.loops)
            p_f = np.array(
                [
                    [
                        float(np.dot(np.array(l.vert.co) - origin, u_axis)),
                        float(np.dot(np.array(l.vert.co) - origin, v_axis)),
                    ]
                    for l in fl
                ],
                dtype=np.float64,
            )
            for k in range(1, len(fl) - 1):
                tri_2d_list.append([p_f[0], p_f[k], p_f[k + 1]])
                for ui, uvl in enumerate(uv_layers):
                    tri_uv_lists[ui].append([tuple(fl[0][uvl].uv), tuple(fl[k][uvl].uv), tuple(fl[k + 1][uvl].uv)])

        region_specs.append(
            {
                "reg": reg,
                "outer_verts": outer_bm_verts,
                "hole_verts": hole_bm_verts_list,
                "smooth_flag": smooth_flag,
                "tri_2d_arr": np.asarray(tri_2d_list, dtype=np.float64) if tri_2d_list else np.zeros((0, 3, 2)),
                "tri_uv_arrs": [np.asarray(ul, dtype=np.float64) for ul in tri_uv_lists],
            }
        )
        all_cluster_faces.extend(cl_faces)
        all_keep_verts.update(outer_bm_verts)
        for hl in hole_bm_verts_list:
            all_keep_verts.update(hl)

    # Delete all planar-hole interior faces & orphan interior verts FIRST, then join triangulated
    # hole walls & side walls into clean quads and dissolve strictly collinear side-wall ribs!
    side_ribs_dissolved = 0
    if all_cluster_faces:
        bmesh.ops.delete(bm, geom=list(set(all_cluster_faces)), context="FACES")
        orphans = [v for v in bm.verts if v.is_valid and not v.link_faces and v not in all_keep_verts]
        if orphans:
            bmesh.ops.delete(bm, geom=orphans, context="VERTS")
        bm.normal_update()
        # Join triangulated side-wall and hole-wall strips into clean quads BEFORE outer edge splits
        # so box corners keep valence 3 and hole rims keep exact valence 4!
        _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
        rem_tris = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
        if len(rem_tris) >= 2:
            bmesh.ops.join_triangles(
                bm,
                faces=rem_tris,
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=False,
                cmp_vcols=False,
                cmp_materials=True,
                angle_face_threshold=math.radians(min(30.0, sharp_deg)),
                angle_shape_threshold=math.radians(88.0),
            )
            bm.normal_update()

    if dissolve_collinear_sides:
        # Now that planar interiors are removed, collinear side-wall ribs have valence-3 boundary endpoints
        # whose two rim edges are collinear (180 deg) on a flat side wall -> dissolving them removes all
        # redundant straight-border vertices cleanly!
        cos_flat = math.cos(math.radians(float(flat_deg)))
        uv_check = list(bm.loops.layers.uv) if preserve_uvs else []
        dissolve_edges = []
        for e in bm.edges:
            if not e.is_valid or e.is_boundary or len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0.material_index != f1.material_index or len(f0.verts) != 4 or len(f1.verts) != 4:
                continue
            if f0.normal.length < 0.5 or f1.normal.length < 0.5 or f0.normal.dot(f1.normal) < cos_flat:
                continue
            ok = True
            for v in e.verts:
                # Must be on the boundary of the deleted planar hole cluster (exactly 2 side faces + 3 edges)
                if len(v.link_faces) != 2 or len(v.link_edges) != 3:
                    ok = False
                    break
                rim_es = [le for le in v.link_edges if le != e]
                d0 = rim_es[0].other_vert(v).co - v.co
                d1 = rim_es[1].other_vert(v).co - v.co
                if d0.length <= 1e-12 or d1.length <= 1e-12 or d0.normalized().dot(d1.normalized()) > -cos_flat:
                    ok = False
                    break
            if not ok:
                continue
            uv_ok = True
            for uv in uv_check:
                u0 = {l.vert.index: l[uv].uv for l in f0.loops if l.vert in e.verts}
                u1 = {l.vert.index: l[uv].uv for l in f1.loops if l.vert in e.verts}
                if any((u0[k] - u1[k]).length > 1e-4 for k in u0 if k in u1):
                    uv_ok = False
                    break
            if uv_ok:
                dissolve_edges.append(e)
        if dissolve_edges:
            bmesh.ops.dissolve_edges(bm, edges=dissolve_edges, use_verts=True, use_face_split=False)
            bm.normal_update()
            side_ribs_dissolved = len(dissolve_edges)

    regions_processed = 0
    holes_processed = 0
    support_rings_added = 0
    bridges_added = 0

    for spec in region_specs:
        reg = spec["reg"]
        # Filter outer_verts to those still valid after collinear side-rib dissolution!
        outer_bm_verts = [v for v in spec["outer_verts"] if v.is_valid]
        hole_bm_verts_list = [[v for v in hl if v.is_valid] for hl in spec["hole_verts"]]
        if len(outer_bm_verts) < 3 or any(len(hl) < 3 for hl in hole_bm_verts_list):
            continue

        origin = np.asarray(reg["origin"], dtype=np.float64)
        u_axis = np.asarray(reg["u_axis"], dtype=np.float64)
        v_axis = np.asarray(reg["v_axis"], dtype=np.float64)
        mat_idx = int(reg["material_index"])
        smooth_flag = bool(spec["smooth_flag"])
        tri_2d_arr = spec["tri_2d_arr"]
        tri_uv_arrs = spec["tri_uv_arrs"]

        outer_2d = np.array(
            [
                [
                    float(np.dot(np.array(v.co) - origin, u_axis)),
                    float(np.dot(np.array(v.co) - origin, v_axis)),
                ]
                for v in outer_bm_verts
            ],
            dtype=np.float64,
        )
        hole_2ds = [
            np.array(
                [
                    [
                        float(np.dot(np.array(v.co) - origin, u_axis)),
                        float(np.dot(np.array(v.co) - origin, v_axis)),
                    ]
                    for v in hl
                ],
                dtype=np.float64,
            )
            for hl in hole_bm_verts_list
        ]

        def _axis_sign(ax_vec):
            idx_max = int(np.argmax(np.abs(ax_vec)))
            return 1.0 if float(ax_vec[idx_max]) >= 0.0 else -1.0

        topo = build_planar_hole_topology_2d(
            outer_2d,
            hole_2ds,
            ring_width_ratio=ring_width_ratio,
            use_square_collar=use_square_collar,
            u_sign=_axis_sign(u_axis),
            v_sign=_axis_sign(v_axis),
        )

        # Look up current outer boundary edges (now simplified after collinear side-rib dissolution!)
        no = len(outer_bm_verts)
        outer_edges = []
        for k in range(no):
            va = outer_bm_verts[k]
            vb = outer_bm_verts[(k + 1) % no]
            edge = bm.edges.get((va, vb))
            outer_edges.append((edge, va, vb))

        # Map topo 2D vertex indices -> BMVerts
        vid_to_bmv: dict[int, object] = {}
        for k, bmv in enumerate(outer_bm_verts):
            vid_to_bmv[k] = bmv
        cursor = no
        for hl in hole_bm_verts_list:
            for bmv in hl:
                vid_to_bmv[cursor] = bmv
                cursor += 1

        # Split any hit outer boundary edges in bmesh so side walls remain 100% manifold!
        for edge_k, splits in topo["outer_splits"].items():
            edge, va, vb = outer_edges[edge_k]
            if edge is None or not edge.is_valid:
                continue
            # Split iteratively along the remaining segment from va -> vb
            cur_edge = edge
            cur_va = va
            prev_s = 0.0
            for s_val, new_vid in sorted(splits, key=lambda x: x[0]):
                denom = max(1.0 - prev_s, 1e-9)
                fac = max(1e-5, min(1.0 - 1e-5, (s_val - prev_s) / denom))
                try:
                    new_edge, new_v = bmesh.utils.edge_split(cur_edge, cur_va, fac)
                    p2 = topo["verts_2d"][new_vid]
                    p3 = origin + u_axis * float(p2[0]) + v_axis * float(p2[1])
                    new_v.co = Vector((float(p3[0]), float(p3[1]), float(p3[2])))
                    vid_to_bmv[new_vid] = new_v
                    # Determine which half continues toward vb
                    cur_va = new_v
                    cur_edge = cur_edge if vb in cur_edge.verts else new_edge
                    prev_s = s_val
                except Exception:  # noqa: BLE001
                    pass

        # Create remaining new interior BMVerts (support rings, collars, bridge intersections)
        for vid, p2 in enumerate(topo["verts_2d"]):
            if vid in vid_to_bmv:
                continue
            p3 = origin + u_axis * float(p2[0]) + v_axis * float(p2[1])
            vid_to_bmv[vid] = bm.verts.new(Vector((float(p3[0]), float(p3[1]), float(p3[2]))))

        # Create rebuilt faces with exact interpolated UVs (cached per vertex ID for 4x speedup)
        uv_cache: dict[int, list[tuple[float, float]]] = {}
        for poly_vids in topo["all_faces"]:
            bm_vs = [vid_to_bmv[v] for v in poly_vids if v in vid_to_bmv]
            if len(bm_vs) < 3 or len(set(bm_vs)) != len(bm_vs):
                continue
            try:
                nf_obj = bm.faces.new(bm_vs)
            except ValueError:
                continue
            nf_obj.material_index = mat_idx
            nf_obj.smooth = smooth_flag
            if uv_layers:
                for lp, vid in zip(nf_obj.loops, poly_vids):
                    uvs = uv_cache.get(vid)
                    if uvs is None:
                        uvs = _sample_uv_barycentric(topo["verts_2d"][vid], tri_2d_arr, tri_uv_arrs)
                        uv_cache[vid] = uvs
                    for uvl, uv_xy in zip(uv_layers, uvs):
                        lp[uvl].uv = uv_xy

        regions_processed += 1
        holes_processed += len(hole_bm_verts_list)
        support_rings_added += len(topo["ring_info"])
        bridges_added += int(topo["bridge_count"])

    bm.normal_update()

    # Step 3: Split side-wall faces that received matching top/bottom bridge splits cleanly into quads.
    side_quad_splits = _split_side_wall_ngons_into_quads(bm, flat_deg=flat_deg)

    # Step 3b: Join triangulated hole-wall / side-wall cylinder strips into clean quads (respecting sharp/material borders)
    # so rim vertices on triangulated STL/Boolean inputs also achieve clean valence-4 (zero rim star poles!).
    bm.normal_update()
    _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    wall_tris = [
        f
        for f in bm.faces
        if f.is_valid
        and len(f.verts) == 3
        and any(not e.smooth for e in f.edges)
    ]
    if len(wall_tris) >= 2:
        bmesh.ops.join_triangles(
            bm,
            faces=wall_tris,
            cmp_seam=True,
            cmp_sharp=True,
            cmp_uvs=False,
            cmp_vcols=False,
            cmp_materials=True,
            angle_face_threshold=math.radians(min(30.0, sharp_deg)),
            angle_shape_threshold=math.radians(55.0),
        )
        bm.normal_update()

    # Step 4: Optionally clean dense convex hole-free flat caps (e.g., screw head bottom caps).
    caps_cleaned = 0
    if clean_flat_caps:
        caps_cleaned = _clean_convex_flat_caps(bm, flat_deg=flat_deg, ring_width_ratio=0.20, preserve_uvs=preserve_uvs)

    # Step 5: Guarantee 0 n-gons anywhere (e.g. asymmetric one-sided outer splits).
    ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons:
        res = bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        new_tris = [f for f in res.get("faces", []) if f.is_valid and len(f.verts) == 3]
        if new_tris:
            tri_set = set(new_tris)
            int_edges = [
                e
                for e in bm.edges
                if e.is_valid and len(e.link_faces) == 2 and e.link_faces[0] in tri_set and e.link_faces[1] in tri_set
            ]
            if int_edges:
                bmesh.ops.beautify_fill(bm, faces=new_tris, edges=int_edges, use_restrict_tag=False, method="ANGLE")
            bmesh.ops.join_triangles(
                bm,
                faces=[f for f in new_tris if f.is_valid and len(f.verts) == 3],
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=preserve_uvs,
                cmp_vcols=False,
                cmp_materials=True,
                angle_face_threshold=math.radians(max(2.0, flat_deg * 2.0)),
                angle_shape_threshold=math.radians(40.0),
            )

    # Remove any loose verts
    loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")

    bm.normal_update()
    sharp_count, seam_count = (0, 0)
    if sync_seams:
        sharp_count, seam_count = _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)

    bm.to_mesh(obj.data)
    bm.free()

    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()

    if weighted_normal and obj.data.users == 1 and len(obj.data.polygons):
        mod = obj.modifiers.new("th_weighted_normal", "WEIGHTED_NORMAL")
        mod.mode = "FACE_AREA"
        mod.weight = 50
        mod.keep_sharp = True
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
            bpy.ops.object.modifier_apply(modifier=mod.name)

    after_audit = (
        None
        if skip_before_audit
        else topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)
    )
    tris_after_fast = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
    return {
        "unit_scale_mm_per_unit": mm_per_unit,
        "regions_processed": regions_processed,
        "holes_processed": holes_processed,
        "support_rings_added": support_rings_added,
        "bridges_added": bridges_added,
        "side_ribs_dissolved": side_ribs_dissolved,
        "side_quad_splits": side_quad_splits,
        "caps_cleaned": caps_cleaned,
        "sharp_edges": sharp_count,
        "seam_edges": seam_count,
        "tris_before": before_audit["counts"]["tris"] if before_audit else tris_raw_before,
        "tris_after": after_audit["counts"]["tris"] if after_audit else tris_after_fast,
        "slivers_before": before_audit["slivers"]["count"] if before_audit else 0,
        "slivers_after": after_audit["slivers"]["count"] if after_audit else 0,
        "star_poles_before": before_audit["poles"]["star_pole_count"] if before_audit else 0,
        "star_poles_after": after_audit["poles"]["star_pole_count"] if after_audit else 0,
        "ngons_after": after_audit["arity"]["ngons"] if after_audit else 0,
        "quad_rate_after": after_audit["arity"]["quad_rate"] if after_audit else 0.0,
        "before_audit": before_audit,
        "audit": after_audit,
    }
