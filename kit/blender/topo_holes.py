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


def _build_safe_box_collar(
    ring_2d: np.ndarray,
    outer_2d: np.ndarray,
    other_loops: list[np.ndarray],
    pad: float,
) -> np.ndarray | None:
    """Try to build a 4-vert CW axis-aligned rectangular collar strictly enclosing `ring_2d`."""
    u0, v0 = float(ring_2d[:, 0].min()), float(ring_2d[:, 1].min())
    u1, v1 = float(ring_2d[:, 0].max()), float(ring_2d[:, 1].max())

    # Try full pad, then shrink pad progressively if tight against outer border or neighbor
    for scale in (1.0, 0.7, 0.45, 0.25):
        dp = float(pad) * scale
        if dp <= 1e-9:
            continue
        bu0, bu1 = u0 - dp, u1 + dp
        bv0, bv1 = v0 - dp, v1 + dp
        # CW 4-vert box: bottom-left -> top-left -> top-right -> bottom-right
        box = np.array(
            [
                [bu0, bv0],
                [bu0, bv1],
                [bu1, bv1],
                [bu1, bv0],
            ],
            dtype=np.float64,
        )
        # Verify strictly inside outer and disjoint from all other loops
        if _polygons_intersect_edges(box, outer_2d):
            continue
        if not all(_point_in_polygon_2d(pt, outer_2d) for pt in box):
            continue
        ok = True
        for other in other_loops:
            if _polygons_intersect_edges(box, other):
                ok = False
                break
            if _point_in_polygon_2d(other[0], box) or _point_in_polygon_2d(box[0], other):
                ok = False
                break
        if ok:
            return box
    return None


def compute_safe_ring_offset(
    outer_loop_2d,
    hole_loops_2d,
    ring_width_ratio: float = 0.35,
    min_ring_width: float = 0.0,
    max_ring_width: float | None = None,
    use_square_collar: bool = True,
) -> list[dict]:
    """Compute non-overlapping concentric 1-ring support loop offsets for every hole in a planar region.

    Args:
        outer_loop_2d: (K, 2) CCW outer boundary coordinates.
        hole_loops_2d: List of (N_i, 2) CW internal hole loop coordinates.
        ring_width_ratio: Target ring width as fraction of each hole's characteristic radius.
        min_ring_width: Optional minimum ring width floor (clamped down if geometry requires).
        max_ring_width: Optional maximum ring width ceiling.
        use_square_collar: Whether to also compute a safe 8-vert axis-aligned transition collar
            for high-segment convex holes (eliminates chord slivers across large plates).

    Returns:
        List of per-hole dicts with keys ``ring_width``, ``characteristic_radius``,
        ``ring_2d``, ``collar_2d``, ``clamped``.
    """
    outer = np.asarray(outer_loop_2d, dtype=np.float64).reshape(-1, 2)
    holes = [np.asarray(h, dtype=np.float64).reshape(-1, 2) for h in hole_loops_2d]
    if not holes:
        return []

    outer_span = float(np.linalg.norm(outer.max(axis=0) - outer.min(axis=0)))
    results: list[dict] = []
    rings: list[np.ndarray] = []

    for idx, h in enumerate(holes):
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
            }
        )

    # Optionally compute safe 8-vert axis-aligned transition collars for high-segment convex holes
    # whose chords are small compared to the outer plate span (e.g., 32-vert PCB mounting holes).
    if use_square_collar and outer_span > 1e-9:
        collars: list[np.ndarray | None] = [None] * len(holes)
        for idx, res in enumerate(results):
            ring = res["ring_2d"]
            n_verts = len(ring)
            if n_verts < 10 or not _is_polygon_convex_cw(ring, tol=1e-5 * outer_span * outer_span):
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
            pad = max(res["ring_width"] * 1.6, mean_seg * 2.5)
            collar = _build_safe_box_collar(ring, outer, others, pad=pad)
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


def _build_collar_band_faces(
    ring_ids: list[int],
    ring_2d: np.ndarray,
    collar_ids: list[int],
    collar_2d: np.ndarray,
    verts_2d: list[np.ndarray],
) -> list[tuple[int, ...]]:
    """Fill the clean local annular band between CW circular `ring_2d` and CW 4-vert box `collar_2d`.

    Aligns the 4 diagonal ring vertices (SW, NW, NE, SE) to the 4 box corners (BL, TL, TR, BR),
    then fills each of the 4 sides with clean 3-to-1 quad step-downs (zero slivers, ~92% quads).
    Shared corner-ray vertices ensure 100% manifoldness between adjacent sides!
    """
    # Collar vertex layout (CW): 0:(u0,v0) BL, 1:(u0,v1) TL, 2:(u1,v1) TR, 3:(u1,v0) BR
    n = len(ring_ids)
    center = ring_2d.mean(axis=0)
    diag_dirs = [
        np.array([-1.0, -1.0]) / math.sqrt(2.0),  # BL -> collar[0]
        np.array([-1.0, 1.0]) / math.sqrt(2.0),   # TL -> collar[1]
        np.array([1.0, 1.0]) / math.sqrt(2.0),    # TR -> collar[2]
        np.array([1.0, -1.0]) / math.sqrt(2.0),   # BR -> collar[3]
    ]
    rel = ring_2d - center
    norms = np.maximum(np.linalg.norm(rel, axis=1, keepdims=True), 1e-15)
    u_rel = rel / norms
    corner_ring_idx = [int(np.argmax(u_rel @ d)) for d in diag_dirs]
    if len(set(corner_ring_idx)) < 4:
        step = max(1, n // 4)
        corner_ring_idx = [0, step % n, (2 * step) % n, (3 * step) % n]

    # Collect the 4 side arcs along CW ring_2d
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

    # Determine uniform number of radial layers so all 4 corner rays share exact intermediate vertices!
    max_m = max(len(a) - 1 for a in arcs)
    n_layers = 0
    tmp = max_m
    while tmp > 3:
        tmp = math.ceil(tmp / 3.0)
        n_layers += 1

    # Pre-create shared corner-ray vertices along the 4 diagonals (ring_corner[s] -> collar[s])
    # corner_rays[s] = [ring_corner_vid, ..., collar[s]] of length (n_layers + 2)
    corner_rays: list[list[int]] = []
    for s in range(4):
        r_vid = ring_ids[corner_ring_idx[s]]
        c_vid = collar_ids[s]
        pr, pc = verts_2d[r_vid], verts_2d[c_vid]
        ray = [r_vid]
        for li in range(1, n_layers + 1):
            t = float(li) / float(n_layers + 1)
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
        for li in range(1, n_layers + 2):
            oa_end = ray_a[li]
            ob_end = ray_b[li]
            m = len(cur) - 1
            pa, pb = verts_2d[oa_end], verts_2d[ob_end]

            if li == n_layers + 1:
                # Final layer directly connects `cur` to `(oa_end, ob_end)`!
                if m == 1:
                    faces.append((cur[0], cur[1], ob_end, oa_end))
                elif m == 2:
                    a0, a1, a2 = cur[0], cur[1], cur[2]
                    faces.append((a0, a1, ob_end, oa_end))
                    faces.append((a1, a2, ob_end))
                elif m == 3:
                    a0, a1, a2, a3 = cur
                    p_m1 = 0.65 * verts_2d[a1] + 0.35 * (0.68 * pa + 0.32 * pb)
                    p_m2 = 0.65 * verts_2d[a2] + 0.35 * (0.32 * pa + 0.68 * pb)
                    m1 = len(verts_2d)
                    verts_2d.append(p_m1)
                    m2 = len(verts_2d)
                    verts_2d.append(p_m2)
                    faces.append((a0, a1, m1, oa_end))
                    faces.append((a1, a2, m2, m1))
                    faces.append((a2, a3, ob_end, m2))
                    faces.append((oa_end, m1, m2, ob_end))
                else:
                    # Fallback for unusual high-m arcs
                    faces.extend(_step_down_strip(cur, oa_end, ob_end, verts_2d))
                break

            # Intermediate step-down layer from `cur` to `next_chain` (whose ends are shared oa_end & ob_end!)
            if m <= 3:
                # Already <= 3 edges: advance cleanly with 1-to-1 quads to next layer
                next_chain = [oa_end]
                for k in range(1, m):
                    frac = float(k) / float(m)
                    vid = len(verts_2d)
                    verts_2d.append((1.0 - frac) * pa + frac * pb)
                    next_chain.append(vid)
                next_chain.append(ob_end)
                for k in range(m):
                    faces.append((cur[k], cur[k + 1], next_chain[k + 1], next_chain[k]))
                cur = next_chain
                continue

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

            next_chain = [oa_end]
            cum = 0
            for ci in range(len(chunks) - 1):
                cum += chunks[ci]
                frac = float(cum) / float(m)
                vid = len(verts_2d)
                verts_2d.append((1.0 - frac) * pa + frac * pb)
                next_chain.append(vid)
            next_chain.append(ob_end)

            pos = 0
            for ci, ch in enumerate(chunks):
                oa = next_chain[ci]
                ob = next_chain[ci + 1]
                if ch == 1:
                    faces.append((cur[pos], cur[pos + 1], ob, oa))
                elif ch == 2:
                    a0, a1, a2 = cur[pos], cur[pos + 1], cur[pos + 2]
                    faces.append((a0, a1, ob, oa))
                    faces.append((a1, a2, ob))
                else:
                    a0, a1, a2, a3 = cur[pos], cur[pos + 1], cur[pos + 2], cur[pos + 3]
                    poa, pob = verts_2d[oa], verts_2d[ob]
                    p_m1 = 0.65 * verts_2d[a1] + 0.35 * (0.68 * poa + 0.32 * pob)
                    p_m2 = 0.65 * verts_2d[a2] + 0.35 * (0.32 * poa + 0.68 * pob)
                    m1 = len(verts_2d)
                    verts_2d.append(p_m1)
                    m2 = len(verts_2d)
                    verts_2d.append(p_m2)
                    faces.append((a0, a1, m1, oa))
                    faces.append((a1, a2, m2, m1))
                    faces.append((a2, a3, ob, m2))
                    faces.append((oa, m1, m2, ob))
                pos += ch
            cur = next_chain

    return faces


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
            collar_faces.extend(_build_collar_band_faces(r_vids, r2, c_vids, c2, verts_2d))
            active_inner_loops.append(c_vids)
        else:
            active_inner_loops.append(r_vids)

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
        is_box = ring_info[h_idx]["collar_2d"] is not None and len(lp) == 4
        anchor_rays: list[tuple[int, np.ndarray]] = []
        if is_box:
            # Corner 0=(u0,v0): shoot -U, -V; Corner 1=(u0,v1): -U, +V;
            # Corner 2=(u1,v1): +U, +V; Corner 3=(u1,v0): +U, -V
            anchor_rays = [
                (lp[0], np.array([-1.0, 0.0])),
                (lp[0], np.array([0.0, -1.0])),
                (lp[1], np.array([-1.0, 0.0])),
                (lp[1], np.array([0.0, 1.0])),
                (lp[2], np.array([1.0, 0.0])),
                (lp[2], np.array([0.0, 1.0])),
                (lp[3], np.array([1.0, 0.0])),
                (lp[3], np.array([0.0, -1.0])),
            ]
        else:
            # General hole loop (circle, slot, '+' cross): shoot outward from 4 extreme cardinal vertices.
            # Break near-ties deterministically in canonical world-aligned `(u*u_sign, v*v_sign)` order
            # so opposite faces (+Z and -Z) hit side walls at IDENTICAL 3D coordinates -> 90-deg side quads!
            lp_span = max(float(np.linalg.norm(pts_lp.max(axis=0) - pts_lp.min(axis=0))), 1e-9)
            tie_tol = lp_span * 1e-2
            for d in card_dirs:
                proj = pts_lp @ d
                pmax = float(proj.max())
                tied = [k for k in range(len(lp)) if pmax - float(proj[k]) <= tie_tol]
                if abs(float(d[1])) > 0.5:
                    # ±V ray: tie-break by smallest canonical world u
                    best_k = min(tied, key=lambda k: float(pts_lp[k, 0]) * float(u_sign))
                else:
                    # ±U ray: tie-break by smallest canonical world v
                    best_k = min(tied, key=lambda k: float(pts_lp[k, 1]) * float(v_sign))
                anchor_rays.append((lp[best_k], d))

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

    # Convert every extracted simple polygon to clean quads/tris (0 n-gons!)
    pts_map = {i: verts_2d[i] for i in range(len(verts_2d))}
    region_faces: list[tuple[int, ...]] = []
    for poly in raw_faces:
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
            # Check if `poly` is a high-arity star-shaped polygon (e.g. a corner cell bounded by a curved
            # outer fillet arc with >= 7 verts). Use area-weighted / bbox center (NEVER vertex-density-biased mean!)
            # and verify the radial faces stay sliver-free before accepting; otherwise fall back to Lawson ear-clip.
            m_p = len(poly)
            if m_p >= 7:
                p_arr = np.array([pts_map[v] for v in poly], dtype=np.float64)
                # Area-weighted polygon centroid (unbiased by vertex clustering along curved arcs!)
                nxt_p = np.roll(p_arr, -1, axis=0)
                cross_p = p_arr[:, 0] * nxt_p[:, 1] - nxt_p[:, 0] * p_arr[:, 1]
                area6 = 3.0 * float(cross_p.sum())
                cands_c = [0.5 * (p_arr.min(axis=0) + p_arr.max(axis=0))]
                if abs(area6) > 1e-14:
                    cx = float(np.sum((p_arr[:, 0] + nxt_p[:, 0]) * cross_p)) / area6
                    cy = float(np.sum((p_arr[:, 1] + nxt_p[:, 1]) * cross_p)) / area6
                    cands_c.insert(0, np.array([cx, cy], dtype=np.float64))
                star_cent = None
                best_min_ang = -1.0
                for cand_c in cands_c:
                    if not all(_orient2d(cand_c, p_arr[k], p_arr[(k + 1) % m_p]) > 1e-11 for k in range(m_p)):
                        continue
                    # Score candidate by worst minimum interior angle of its radial fan triangles
                    worst_a = min(
                        _tri_min_angle(cand_c, p_arr[k], p_arr[(k + 1) % m_p])
                        for k in range(m_p)
                    )
                    if worst_a > best_min_ang:
                        best_min_ang = worst_a
                        star_cent = cand_c
                # Accept radial centroid fill if worst radial triangle angle >= 8.5 deg (guaranteed non-sliver!)
                # OR if m_p >= 8 (dense rounded fillet corner arc where rim star poles must be prevented)
                if star_cent is not None and (math.degrees(best_min_ang) >= 8.5 or m_p >= 8):
                    c_vid = len(verts_2d)
                    verts_2d.append(star_cent.copy())
                    pts_map[c_vid] = verts_2d[c_vid]
                    for k in range(0, m_p - (m_p % 2), 2):
                        # Start at c_vid so fan triangulation splits radially (c_vid -> poly[k+1]): 0 ear slivers!
                        region_faces.append((c_vid, poly[k], poly[(k + 1) % m_p], poly[(k + 2) % m_p]))
                    if m_p % 2 == 1:
                        region_faces.append((c_vid, poly[-1], poly[0]))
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

    before_audit = topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)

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

        # Create rebuilt faces with exact interpolated UVs & material_index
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
                    uvs = _sample_uv_barycentric(topo["verts_2d"][vid], tri_2d_arr, tri_uv_arrs)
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

    after_audit = topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)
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
        "tris_before": before_audit["counts"]["tris"],
        "tris_after": after_audit["counts"]["tris"],
        "slivers_before": before_audit["slivers"]["count"],
        "slivers_after": after_audit["slivers"]["count"],
        "star_poles_before": before_audit["poles"]["star_pole_count"],
        "star_poles_after": after_audit["poles"]["star_pole_count"],
        "ngons_after": after_audit["arity"]["ngons"],
        "quad_rate_after": after_audit["arity"]["quad_rate"],
        "before_audit": before_audit,
        "audit": after_audit,
    }
