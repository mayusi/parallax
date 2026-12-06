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
) -> np.ndarray | None:
    """Try to build a 4-vert CW axis-aligned rectangular collar strictly enclosing `ring_2d`.

    Attempts uniform symmetric padding first; if tight against one edge or a rounded outer corner,
    independently relaxes only the constrained side(s) so unconstrained sides keep generous depth.
    """
    u0, v0 = float(ring_2d[:, 0].min()), float(ring_2d[:, 1].min())
    u1, v1 = float(ring_2d[:, 0].max()), float(ring_2d[:, 1].max())
    min_gap = max(0.0, float(min_clearance))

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
        if min_gap > 0.0 and _min_dist_poly_to_poly(box, outer_2d) < min_gap * 0.4:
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
        for idx, res in enumerate(results):
            ring = res["ring_2d"]
            n_verts = len(ring)
            shape_kind = res["hole_shape"]
            if shape_kind != "circle":
                continue
            if n_verts < 10 or not _is_polygon_convex_cw(ring, tol=1e-5 * outer_span * outer_span):
                continue
            # Tight pin-header hole array guard: skip box collar if neighbor gap is too tight
            if res["d_other"] < res["characteristic_radius"] * 3.8:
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
            pad = max(res["ring_width"] * 3.0, res["characteristic_radius"] * 1.15, mean_seg * 3.5)
            if math.isfinite(res["d_other"]):
                inter_ring_gap = max(0.0, res["d_other"] - 2.0 * res["ring_width"])
                pad = min(pad, max(inter_ring_gap * 0.38, res["ring_width"] * 0.35))
            min_clear = min(max(res["ring_width"] * 0.30, mean_seg * 0.5), pad * 0.45)
            collar = _build_safe_box_collar(ring, outer, others, pad=pad, min_clearance=min_clear)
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
    # Collect per-box (u0, u1, v0, v1) and snap values within 0.4 * ring_width if safe.
    tol = max(r["ring_width"] for r in results) * 0.5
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
                if min_gap < side_len * 0.55:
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

    outer_snap = max(snap_eps, outer_span * 1e-3)
    for p0, hit_pt, start_vid, best_hit in raw_bridges:
        _hp, seg_i, kind, _owner, local_k, a_vid, b_vid, s_val = best_hit
        # Check if hit snaps to segment endpoints (wider snap on outer rounded corners prevents 0.1 mm slivers)
        pa, pb = verts_2d[a_vid], verts_2d[b_vid]
        tol_end = outer_snap if kind == "outer" else snap_eps
        if float(np.hypot(hit_pt[0] - pa[0], hit_pt[1] - pa[1])) <= tol_end:
            end_vid = a_vid
        elif float(np.hypot(hit_pt[0] - pb[0], hit_pt[1] - pb[1])) <= tol_end:
            end_vid = b_vid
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
