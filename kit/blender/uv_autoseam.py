"""uv_autoseam.py — Automatic visibility-, occlusion-, and curvature-guided UV seam placement.

Provides pure-numpy graph & UV distortion metrics (testable without Blender) plus
a Blender 5.2 seam-placement & unwrap pipeline that:
  1. Marks sharp edges (dihedral >= sharp_angle_deg) as both sharp and UV seams.
  2. Estimates per-vertex ambient occlusion via fast CPU BVHTree hemisphere rays.
  3. Scores every edge by sharpness, concavity, underside orientation, hero camera
     visibility, and ambient occlusion.
  4. Opens closed and non-disc UV shells (spheres, capsules, cylinders, tori,
     organic torsos) along minimum-visibility Dijkstra seam paths.
  5. Iteratively places minimal-visibility relief cuts until UV area & angle
     stretch fall below ``max_stretch`` (default 5%).
"""

from __future__ import annotations

import heapq
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_seamplace  # noqa: E402
import rbx_uvcheck  # noqa: E402
import rbx_uvpack  # noqa: E402

# Default hero camera directions in Blender Z-up, -Y-front convention:
# front, front-left, front-right, and high front-top three-quarter.
DEFAULT_CAMERA_DIRS = np.array(
    [
        [0.0, -1.0, 0.20],
        [0.45, -0.88, 0.20],
        [-0.45, -0.88, 0.20],
        [0.0, -0.45, 0.90],
    ],
    dtype=np.float64,
)


def _normalize_rows(arr: np.ndarray) -> np.ndarray:
    arr = np.asarray(arr, dtype=np.float64)
    norms = np.linalg.norm(arr, axis=-1, keepdims=True)
    return np.where(norms > 1e-12, arr / np.maximum(norms, 1e-12), 0.0)


def _face_normals_and_centroids(verts: np.ndarray, faces) -> tuple[np.ndarray, np.ndarray]:
    """Compute per-face unit normals (Newell) and centroids for arbitrary polygons."""
    pts = np.asarray(verts, dtype=np.float64)
    n_faces = len(faces)
    normals = np.zeros((n_faces, 3), dtype=np.float64)
    centroids = np.zeros((n_faces, 3), dtype=np.float64)
    for fi, f in enumerate(faces):
        idx = list(f)
        if len(idx) < 3:
            continue
        p = pts[idx]
        c = p.mean(axis=0)
        centroids[fi] = c
        if len(idx) == 3:
            n = np.cross(p[1] - p[0], p[2] - p[0])
        else:
            rel = p - c
            n = np.cross(rel, np.roll(rel, -1, axis=0)).sum(axis=0)
        ln = float(np.linalg.norm(n))
        if ln > 1e-12:
            normals[fi] = n / ln
    return normals, centroids


def build_vertex_adjacency(num_verts: int, edges) -> list[list[tuple[int, int]]]:
    """Build adjacency list ``adj[u] = [(v, edge_idx), ...]`` for an undirected edge list."""
    adj: list[list[tuple[int, int]]] = [[] for _ in range(int(num_verts))]
    edges_arr = np.asarray(edges, dtype=np.int64).reshape(-1, 2)
    for ei, (u, v) in enumerate(edges_arr):
        iu, iv = int(u), int(v)
        adj[iu].append((iv, ei))
        adj[iv].append((iu, ei))
    return adj


def compute_edge_seam_costs(
    verts,
    faces,
    edges,
    edge_faces,
    sharp_mask=None,
    camera_dirs=None,
    occlusion=None,
    sharp_angle_deg: float = 35.0,
) -> np.ndarray:
    """Compute per-edge UV seam placement cost (lower = better place to hide a seam).

    Assigns low cost to:
      - sharp edges (explicit ``sharp_mask`` or dihedral >= ``sharp_angle_deg``),
      - concave creases (natural shadow grooves),
      - underside / back-facing edges (``normal.z < -0.2`` or away from hero cameras),
      - ambiently occluded edges (high ``occlusion`` in ``[0, 1]``).
    Assigns high cost to front/hero visible smooth edges.

    Parameters
    ----------
    verts : array-like (V, 3)
    faces : sequence of vertex-index sequences
    edges : array-like (E, 2)
    edge_faces : sequence of length E (or dict {edge_idx: (f0, ...)}) mapping edge -> incident faces
    sharp_mask : optional bool array-like (E,)
    camera_dirs : optional array-like (C, 3) unit vectors pointing *toward* hero cameras
    occlusion : optional float array-like (V,) or (E,) in [0, 1] (1 = fully occluded)
    sharp_angle_deg : float, dihedral threshold when sharp_mask is not given

    Returns
    -------
    np.ndarray of shape (E,), dtype float64, strictly positive seam costs.
    """
    pts = np.asarray(verts, dtype=np.float64)
    edges_arr = np.asarray(edges, dtype=np.int64).reshape(-1, 2)
    n_edges = len(edges_arr)
    if n_edges == 0:
        return np.zeros(0, dtype=np.float64)

    face_normals, face_centroids = _face_normals_and_centroids(pts, faces)
    cam_dirs = _normalize_rows(DEFAULT_CAMERA_DIRS if camera_dirs is None else np.asarray(camera_dirs, dtype=np.float64))
    if cam_dirs.ndim == 1:
        cam_dirs = cam_dirs.reshape(1, 3)

    sharp_arr = None if sharp_mask is None else np.asarray(sharp_mask, dtype=bool)
    occ_arr = None if occlusion is None else np.clip(np.asarray(occlusion, dtype=np.float64), 0.0, 1.0)
    occ_is_vert = occ_arr is not None and len(occ_arr) == len(pts) and len(occ_arr) != n_edges

    cos_sharp = math.cos(math.radians(float(sharp_angle_deg)))
    cos_concave_mild = math.cos(math.radians(10.0))

    edge_vecs = pts[edges_arr[:, 1]] - pts[edges_arr[:, 0]]
    edge_lens = np.linalg.norm(edge_vecs, axis=1)
    mean_len = float(edge_lens.mean()) if edge_lens.size and edge_lens.mean() > 1e-12 else 1.0

    is_dict = isinstance(edge_faces, dict)
    costs = np.ones(n_edges, dtype=np.float64)

    for ei in range(n_edges):
        u, v = int(edges_arr[ei, 0]), int(edges_arr[ei, 1])
        inc = edge_faces.get(ei, ()) if is_dict else edge_faces[ei]
        n_inc = len(inc)

        if n_inc == 0:
            costs[ei] = 0.05
            continue
        if n_inc == 1:
            # Open mesh boundary: naturally free seam edge.
            costs[ei] = 0.05
            continue

        # Manifold (2 faces) or non-manifold (>2 faces).
        f0, f1 = int(inc[0]), int(inc[1])
        n0, n1 = face_normals[f0], face_normals[f1]
        dot_n = float(np.clip(np.dot(n0, n1), -1.0, 1.0))

        is_sharp = bool(sharp_arr[ei]) if sharp_arr is not None else (dot_n <= cos_sharp + 1e-9)
        if not is_sharp and dot_n <= cos_sharp + 1e-9:
            is_sharp = True

        # Concavity test: f1 centroid lies on the positive normal side of f0.
        delta_c = face_centroids[f1] - face_centroids[f0]
        is_concave = (dot_n < cos_concave_mild) and (float(np.dot(delta_c, n0)) > 1e-6)

        # Average edge outward normal for visibility & underside checks.
        en = n0 + n1
        en_len = float(np.linalg.norm(en))
        if en_len > 1e-9:
            en = en / en_len
        else:
            en = n0

        # Start from neutral smooth cost.
        c = 1.0

        # 1. Curvature / sharpness / concavity factor.
        if n_inc > 2:
            c *= 0.08
        elif is_sharp and is_concave:
            c *= 0.04
        elif is_sharp:
            c *= 0.08
        elif is_concave:
            # Smooth concave valley (e.g. armpit, recessed groove)
            c *= 0.25

        # 2. Hero camera visibility & underside factor.
        vis = float(np.max(cam_dirs @ en)) if len(cam_dirs) else 0.0
        vis_pos = max(0.0, vis)

        if en[2] < -0.2:
            # Underside edge: strongly favored for hiding seams.
            under_t = min(1.0, (-en[2] - 0.2) / 0.8)
            c *= 0.30 - 0.15 * under_t  # 0.30 down to 0.15
        elif vis_pos <= 0.05:
            # Back-facing relative to hero cameras.
            c *= 0.35
        else:
            # Hero visible smooth edges incur steep penalty so seams avoid them.
            hero_mult = 1.0 + 6.0 * (vis_pos ** 1.5)
            if is_sharp:
                # Sharp edges stay cheap even on front (hard edges must split UVs).
                hero_mult = 1.0 + 0.5 * vis_pos
            c *= hero_mult

        # 3. Ambient occlusion discount (higher occlusion = more hidden = cheaper).
        if occ_arr is not None:
            if occ_is_vert or len(occ_arr) == len(pts):
                occ_e = 0.5 * (float(occ_arr[u]) + float(occ_arr[v]))
            else:
                occ_e = float(occ_arr[ei])
            c *= 1.0 - 0.75 * occ_e

        # 4. Mild length weighting so Dijkstra prefers clean, direct cuts.
        len_factor = 0.25 + 0.75 * (float(edge_lens[ei]) / mean_len)
        costs[ei] = max(1e-4, c * len_factor)

    return costs


def route_dijkstra_seam(adj, edge_costs, start_v, goal_v, blocked_edges=None, blocked_verts=None) -> list[int]:
    """Find shortest minimum-cost seam path along the mesh edge graph.

    Parameters
    ----------
    adj : list or dict
        Adjacency mapping ``adj[u] -> iterable of (neighbor_v, edge_idx)``.
    edge_costs : array-like (E,)
        Non-negative cost per edge index.
    start_v : int or iterable[int]
        Starting vertex index (or set/list of source vertices for multi-source Dijkstra).
    goal_v : int or iterable[int]
        Goal vertex index (or set/list of target vertices for multi-target Dijkstra).
    blocked_edges : optional set[int]
        Edge indices forbidden from traversal.
    blocked_verts : optional set[int]
        Interior vertex indices forbidden from traversal (start/goal are still allowed).

    Returns
    -------
    list[int]
        Ordered list of edge indices along the minimum-cost seam path from start to goal.
        Returns ``[]`` if start intersects goal or no path exists.
    """
    costs = np.asarray(edge_costs, dtype=np.float64)
    starts = [int(start_v)] if isinstance(start_v, (int, np.integer)) else [int(v) for v in start_v]
    goals = {int(goal_v)} if isinstance(goal_v, (int, np.integer)) else {int(v) for v in goal_v}
    if not starts or not goals:
        return []
    for s in starts:
        if s in goals:
            return []

    b_edges = set(blocked_edges) if blocked_edges else set()
    b_verts = set(blocked_verts) if blocked_verts else set()

    dist: dict[int, float] = {}
    prev: dict[int, tuple[int, int]] = {}
    pq: list[tuple[float, int]] = []
    for s in starts:
        dist[s] = 0.0
        heapq.heappush(pq, (0.0, s))

    reached = None
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, float("inf")) + 1e-12:
            continue
        if u in goals:
            reached = u
            break
        nbrs = adj[u] if isinstance(adj, list) else adj.get(u, ())
        for v, ei in nbrs:
            if ei in b_edges:
                continue
            if v in b_verts and v not in goals:
                continue
            w = max(float(costs[ei]), 1e-9)
            nd = d + w
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                prev[v] = (u, int(ei))
                heapq.heappush(pq, (nd, int(v)))

    if reached is None:
        return []

    path_edges: list[int] = []
    cur = reached
    while cur in prev:
        pu, ei = prev[cur]
        path_edges.append(ei)
        cur = pu
    path_edges.reverse()
    return path_edges


def _extract_triangle_data(verts, faces, uvs):
    """Triangulate polygon faces and align per-corner 3D coordinates + 2D UVs."""
    pts = np.asarray(verts, dtype=np.float64)
    n_faces = len(faces)
    uv_per_vert = False
    uv_arr = None
    if isinstance(uvs, np.ndarray) and uvs.ndim == 2 and uvs.shape[0] == len(pts) and uvs.shape[1] == 2:
        uv_per_vert = True
        uv_arr = np.asarray(uvs, dtype=np.float64)
    elif isinstance(uvs, np.ndarray) and uvs.ndim == 3 and uvs.shape[0] == n_faces and uvs.shape[2] == 2:
        uv_arr = np.asarray(uvs, dtype=np.float64)

    tri_pts = []
    tri_uvs = []
    tri_face = []
    for fi, f in enumerate(faces):
        idx = list(f)
        k = len(idx)
        if k < 3:
            continue
        p = pts[idx]
        if uv_per_vert:
            q = uv_arr[idx]
        elif uv_arr is not None:
            q = uv_arr[fi]
        else:
            q = np.asarray(uvs[fi], dtype=np.float64)
        for j in range(1, k - 1):
            tri_pts.append((p[0], p[j], p[j + 1]))
            tri_uvs.append((q[0], q[j], q[j + 1]))
            tri_face.append(fi)
    if not tri_pts:
        return np.zeros((0, 3, 3), np.float64), np.zeros((0, 3, 2), np.float64), np.zeros(0, np.int64)
    return (
        np.asarray(tri_pts, dtype=np.float64),
        np.asarray(tri_uvs, dtype=np.float64),
        np.asarray(tri_face, dtype=np.int64),
    )


def measure_uv_stretch(verts, faces, uvs) -> dict:
    """Compute per-face area distortion and angle (conformal) distortion metrics.

    Metrics are normalized in ``[0.0, 1.0]`` where ``0.0`` is an exact isometric
    unwrap and ``0.05`` represents 5% distortion (our production target ``< 5%``).

    Parameters
    ----------
    verts : array-like (V, 3)
    faces : sequence of vertex-index sequences (tris, quads, or polygons)
    uvs : per-face sequence of (k, 2) UV arrays, (F, 3, 2) array, or (V, 2) per-vertex UV array

    Returns
    -------
    dict with ``area_stretch``, ``angle_stretch``, ``max_stretch``, ``area_stretch_p95``,
    ``angle_stretch_p95``, ``stretch_ratio_p50``, ``stretch_ratio_p90``, ``crushed_share``,
    ``flipped_share``, and ``per_face_stretch`` (np.ndarray of shape (F,)).
    """
    n_faces = len(faces)
    tri_pts, tri_uvs, tri_face = _extract_triangle_data(verts, faces, uvs)
    if len(tri_pts) == 0:
        return {
            "area_stretch": 0.0,
            "angle_stretch": 0.0,
            "max_stretch": 0.0,
            "area_stretch_p95": 0.0,
            "angle_stretch_p95": 0.0,
            "stretch_ratio_p50": 1.0,
            "stretch_ratio_p90": 1.0,
            "crushed_share": 0.0,
            "flipped_share": 0.0,
            "per_face_stretch": np.zeros(n_faces, dtype=np.float64),
        }

    d1 = tri_pts[:, 1] - tri_pts[:, 0]
    d2 = tri_pts[:, 2] - tri_pts[:, 0]
    a3 = 0.5 * np.linalg.norm(np.cross(d1, d2), axis=1)

    e1 = tri_uvs[:, 1] - tri_uvs[:, 0]
    e2 = tri_uvs[:, 2] - tri_uvs[:, 0]
    det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    a2_signed = 0.5 * det
    a2 = np.abs(a2_signed)

    real = a3 > 1e-14
    total_a3 = float(a3[real].sum())
    if total_a3 <= 1e-14:
        return {
            "area_stretch": 0.0,
            "angle_stretch": 0.0,
            "max_stretch": 0.0,
            "area_stretch_p95": 0.0,
            "angle_stretch_p95": 0.0,
            "stretch_ratio_p50": 1.0,
            "stretch_ratio_p90": 1.0,
            "crushed_share": 0.0,
            "flipped_share": 0.0,
            "per_face_stretch": np.zeros(n_faces, dtype=np.float64),
        }

    total_a2 = float(a2[real].sum())
    crushed = real & (a2 <= 1e-14)
    good = real & ~crushed

    # 1. Area distortion: normalized relative scale error 1 - min(r, 1/r) in [0, 1].
    tri_area_err = np.zeros(len(tri_pts), dtype=np.float64)
    if total_a2 <= 1e-14:
        tri_area_err[real] = 1.0
    else:
        a3_share = a3 / total_a3
        a2_share = a2 / total_a2
        tri_area_err[crushed] = 1.0
        if good.any():
            ratio_a = a2_share[good] / np.maximum(a3_share[good], 1e-30)
            tri_area_err[good] = 1.0 - np.minimum(ratio_a, 1.0 / np.maximum(ratio_a, 1e-30))

    # 2. Angle / conformal distortion from singular values of UV -> 3D Jacobian.
    st = rbx_uvcheck.stretch(tri_uvs, tri_pts)
    sv_ratio = np.asarray(st["ratio"], dtype=np.float64)
    tri_angle_err = np.zeros(len(tri_pts), dtype=np.float64)
    tri_angle_err[crushed] = 1.0
    if good.any():
        r_good = np.maximum(sv_ratio[good], 1.0)
        tri_angle_err[good] = 1.0 - (1.0 / r_good)

    # Flipped triangles (minority winding sign relative to dominant UV orientation).
    pos_area = float(a3[good & (a2_signed > 0)].sum())
    neg_area = float(a3[good & (a2_signed < 0)].sum())
    flipped_mask = good & (a2_signed < 0 if pos_area >= neg_area else a2_signed > 0)
    flipped_share = float(a3[flipped_mask].sum() / total_a3)
    crushed_share = float(a3[crushed].sum() / total_a3)

    w = a3[real]
    w_sum = float(w.sum())
    area_mean = float((tri_area_err[real] * w).sum() / w_sum)
    angle_mean = float((tri_angle_err[real] * w).sum() / w_sum)

    def _weighted_p95(vals, weights):
        if not len(vals):
            return 0.0
        order = np.argsort(vals)
        cum = np.cumsum(weights[order]) / max(float(weights.sum()), 1e-30)
        idx = min(int(np.searchsorted(cum, 0.95)), len(order) - 1)
        return float(vals[order[idx]])

    area_p95 = _weighted_p95(tri_area_err[real], w)
    angle_p95 = _weighted_p95(tri_angle_err[real], w)

    # Aggregate per-face stretch (max of area & angle distortion per face).
    tri_comb = np.maximum(tri_area_err, tri_angle_err)
    face_w = np.bincount(tri_face, weights=a3, minlength=n_faces)
    face_s = np.bincount(tri_face, weights=tri_comb * a3, minlength=n_faces)
    per_face_stretch = np.where(face_w > 1e-14, face_s / np.maximum(face_w, 1e-14), 0.0)

    return {
        "area_stretch": round(area_mean, 5),
        "angle_stretch": round(angle_mean, 5),
        "max_stretch": round(max(area_mean, angle_mean), 5),
        "area_stretch_p95": round(area_p95, 5),
        "angle_stretch_p95": round(angle_p95, 5),
        "stretch_ratio_p50": float(st["p50"]),
        "stretch_ratio_p90": float(st["p90"]),
        "crushed_share": round(crushed_share, 5),
        "flipped_share": round(flipped_share, 5),
        "per_face_stretch": per_face_stretch,
    }


# ---------------------------------------------------------------------------
# Pure-numpy topological shell analysis & seam-opening helpers
# ---------------------------------------------------------------------------

def _analyze_island_topology(
    island_faces: list[int],
    faces,
    face_edges,
    edges_arr: np.ndarray,
    seams: set[int],
) -> dict:
    """Inspect a UV island's cut-graph topology: Euler char, boundary loops, interior edges."""
    edge_use: dict[int, int] = {}
    verts_in_isl: set[int] = set()
    for fi in island_faces:
        for v in faces[fi]:
            verts_in_isl.add(int(v))
        for ei in face_edges[fi]:
            edge_use[ei] = edge_use.get(ei, 0) + 1

    # An edge is on the island's boundary if only 1 face of the island uses it OR it is a seam.
    # Note: if an internal seam cuts *inside* the island (two island faces on either side),
    # that seam edge splits into TWO boundary half-edges in the unwrapped cut graph!
    boundary_edges_ext = set()
    internal_seam_edges = set()
    interior_edges = set()
    for ei, cnt in edge_use.items():
        if cnt == 1:
            boundary_edges_ext.add(ei)
        elif ei in seams:
            internal_seam_edges.add(ei)
        else:
            interior_edges.add(ei)

    # Build the cut-open corner graph for exact Euler characteristic & boundary loop count.
    # Two face corners at the same mesh vertex are welded iff connected by a non-seam shared edge.
    corner_id: dict[tuple[int, int], int] = {}
    corner_list: list[tuple[int, int]] = []
    for fi in island_faces:
        for v in faces[fi]:
            key = (fi, int(v))
            corner_id[key] = len(corner_list)
            corner_list.append(key)

    parent = list(range(len(corner_list)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    # Map each interior (non-seam) edge to the two island faces sharing it.
    edge_to_isl_faces: dict[int, list[int]] = {}
    for fi in island_faces:
        for ei in face_edges[fi]:
            edge_to_isl_faces.setdefault(ei, []).append(fi)

    for ei in interior_edges:
        fs = edge_to_isl_faces[ei]
        if len(fs) == 2:
            f0, f1 = fs[0], fs[1]
            u, v = int(edges_arr[ei, 0]), int(edges_arr[ei, 1])
            if (f0, u) in corner_id and (f1, u) in corner_id:
                union(corner_id[(f0, u)], corner_id[(f1, u)])
            if (f0, v) in corner_id and (f1, v) in corner_id:
                union(corner_id[(f0, v)], corner_id[(f1, v)])

    # Count distinct welded vertices, welded edges, and boundary half-edges on the cut graph.
    v_roots = {find(i) for i in range(len(corner_list))}
    he_counts: dict[tuple[int, int], int] = {}
    dir_boundary: dict[int, list[tuple[int, int]]] = {}  # welded_v -> [(next_welded_v, mesh_v_orig)]
    welded_to_mesh_v: dict[int, int] = {}
    for idx, (_fi, mv) in enumerate(corner_list):
        welded_to_mesh_v[find(idx)] = mv

    for fi in island_faces:
        fvs = list(faces[fi])
        k = len(fvs)
        for j in range(k):
            va, vb = int(fvs[j]), int(fvs[(j + 1) % k])
            ra = find(corner_id[(fi, va)])
            rb = find(corner_id[(fi, vb)])
            ekey = (min(ra, rb), max(ra, rb))
            he_counts[ekey] = he_counts.get(ekey, 0) + 1

    # Boundary half-edges have undirected count == 1.
    b_adj: dict[int, list[int]] = {}
    for (ra, rb), cnt in he_counts.items():
        if cnt == 1:
            b_adj.setdefault(ra, []).append(rb)
            b_adj.setdefault(rb, []).append(ra)

    # Connected components of boundary vertices -> boundary loops (mapped to mesh vertex sets).
    seen_b: set[int] = set()
    boundary_loops: list[set[int]] = []
    for bv in sorted(b_adj):
        if bv in seen_b:
            continue
        stack = [bv]
        seen_b.add(bv)
        loop_mesh_verts: set[int] = set()
        while stack:
            cur = stack.pop()
            loop_mesh_verts.add(welded_to_mesh_v[cur])
            for nb in b_adj.get(cur, ()):
                if nb not in seen_b:
                    seen_b.add(nb)
                    stack.append(nb)
        boundary_loops.append(loop_mesh_verts)

    chi = len(v_roots) - len(he_counts) + len(island_faces)
    return {
        "verts": verts_in_isl,
        "interior_edges": interior_edges,
        "boundary_edges": boundary_edges_ext | internal_seam_edges,
        "boundary_loops": boundary_loops,
        "chi": chi,
        "is_disc": (chi == 1 and len(boundary_loops) == 1),
    }


def _island_adj(verts_in_isl: set[int], interior_edges: set[int], edges_arr: np.ndarray) -> dict[int, list[tuple[int, int]]]:
    adj: dict[int, list[tuple[int, int]]] = {v: [] for v in verts_in_isl}
    for ei in interior_edges:
        u, v = int(edges_arr[ei, 0]), int(edges_arr[ei, 1])
        adj[u].append((v, ei))
        adj[v].append((u, ei))
    return adj


def _pick_pole_pair(verts: np.ndarray, isl_verts: set[int], edge_costs: np.ndarray, adj: dict[int, list[tuple[int, int]]]) -> tuple[int, int]:
    """Pick two opposite pole vertices along the shell's principal axis, nudged to lowest seam cost."""
    v_list = sorted(isl_verts)
    pts = verts[v_list]
    center = pts.mean(axis=0)
    rel = pts - center
    # Principal axis via SVD
    _u, _s, vt = np.linalg.svd(rel, full_matrices=False)
    axis = vt[0]
    proj = rel @ axis
    span = float(proj.max() - proj.min())

    # Mean incident edge cost per vertex so ties break toward underside/hidden vertices.
    v_cost = {}
    for v in v_list:
        inc = adj.get(v, ())
        v_cost[v] = float(np.mean([edge_costs[ei] for _nb, ei in inc])) if inc else 1.0

    lo_thresh = float(proj.min()) + 0.08 * max(span, 1e-6)
    hi_thresh = float(proj.max()) - 0.08 * max(span, 1e-6)
    lo_cands = [v_list[i] for i in range(len(v_list)) if proj[i] <= lo_thresh]
    hi_cands = [v_list[i] for i in range(len(v_list)) if proj[i] >= hi_thresh]
    va = min(lo_cands, key=lambda v: v_cost[v]) if lo_cands else v_list[int(np.argmin(proj))]
    vb = min(hi_cands, key=lambda v: v_cost[v]) if hi_cands else v_list[int(np.argmax(proj))]
    if va == vb and len(v_list) >= 2:
        vb = v_list[-1] if v_list[0] == va else v_list[0]
    return int(va), int(vb)


def _tree_cotree_cut_locus(
    isl_faces: list[int],
    face_edges,
    interior_edges: set[int],
    edges_arr: np.ndarray,
    edge_costs: np.ndarray,
) -> list[int]:
    """Compute a minimal-visibility cut locus for a genus >= 1 shell via Tree-Cotree decomposition.

    Builds a maximum-cost spanning tree T* on the dual face graph so the most visible
    (highest seam-cost) hero edges remain stitched together, takes the complement cut
    graph (E \\ T*), and prunes all degree-1 dead-end leaves. The remaining 2-core is
    guaranteed to open any closed genus-g surface into a single topological disc along
    minimum-visibility edges.
    """
    if not interior_edges or len(isl_faces) < 2:
        return []

    # Map each interior edge to its two incident faces within this island.
    edge_to_faces: dict[int, list[int]] = {}
    for fi in isl_faces:
        for ei in face_edges[fi]:
            if ei in interior_edges:
                edge_to_faces.setdefault(ei, []).append(fi)

    # Kruskal Maximum Spanning Tree on dual graph (highest cost = hero visible edges kept uncut).
    parent = {fi: fi for fi in isl_faces}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    dual_edges = []
    for ei, fs in edge_to_faces.items():
        if len(fs) == 2:
            dual_edges.append((float(edge_costs[ei]), ei, fs[0], fs[1]))
    dual_edges.sort(key=lambda item: -item[0])

    dual_tree: set[int] = set()
    for _w, ei, f0, f1 in dual_edges:
        r0, r1 = find(f0), find(f1)
        if r0 != r1:
            parent[max(r0, r1)] = min(r0, r1)
            dual_tree.add(ei)

    # Complement graph E \ T* opens the surface into a topological disc; prune degree-1 leaves.
    cut_edges: set[int] = set(interior_edges) - dual_tree
    v_inc: dict[int, set[int]] = {}
    for ei in cut_edges:
        u, v = int(edges_arr[ei, 0]), int(edges_arr[ei, 1])
        v_inc.setdefault(u, set()).add(ei)
        v_inc.setdefault(v, set()).add(ei)

    leaf_queue = [v for v, es in v_inc.items() if len(es) == 1]
    qi = 0
    while qi < len(leaf_queue):
        v = leaf_queue[qi]
        qi += 1
        es = v_inc.get(v)
        if not es or len(es) != 1:
            continue
        ei = next(iter(es))
        if ei not in cut_edges:
            continue
        cut_edges.remove(ei)
        u0, u1 = int(edges_arr[ei, 0]), int(edges_arr[ei, 1])
        other = u1 if u0 == v else u0
        v_inc[v].discard(ei)
        v_inc[other].discard(ei)
        if len(v_inc[other]) == 1:
            leaf_queue.append(other)

    return sorted(cut_edges)


def _open_non_disc_shells(
    verts: np.ndarray,
    faces,
    face_edges,
    edges_arr: np.ndarray,
    edge_costs: np.ndarray,
    seams: set[int],
    max_cuts_per_island: int = 4,
) -> list[int]:
    """Iteratively route minimum-visibility Dijkstra seams until every shell is a topological disc."""
    added: list[int] = []
    for _pass in range(max_cuts_per_island * 4):
        labels = rbx_seamplace.islands(face_edges, seams)
        isl_map: dict[int, list[int]] = {}
        for fi, lab in enumerate(labels):
            isl_map.setdefault(lab, []).append(fi)

        made_cut = False
        for _lab, isl_faces in sorted(isl_map.items()):
            topo = _analyze_island_topology(isl_faces, faces, face_edges, edges_arr, seams)
            if topo["is_disc"]:
                continue

            adj = _island_adj(topo["verts"], topo["interior_edges"], edges_arr)
            if not topo["interior_edges"]:
                continue

            loops = topo["boundary_loops"]
            new_path: list[int] = []

            if len(loops) == 0:
                if topo["chi"] >= 2:
                    # Closed genus-0 shell (sphere, capsule, closed organic hull):
                    # single pole-to-pole Dijkstra seam down the hidden/underside opens into a disc.
                    va, vb = _pick_pole_pair(verts, topo["verts"], edge_costs, adj)
                    new_path = route_dijkstra_seam(adj, edge_costs, va, vb)
                else:
                    # Closed genus >= 1 shell (torus, handle): Tree-Cotree minimal cut locus.
                    new_path = _tree_cotree_cut_locus(
                        isl_faces, face_edges, topo["interior_edges"], edges_arr, edge_costs
                    )
            elif len(loops) >= 2:
                # Open tube / annulus / sliced torus: connect boundary loop 0 to any other boundary loop
                # along the cheapest hidden seam path.
                src_verts = loops[0]
                dst_verts = set().union(*loops[1:])
                new_path = route_dijkstra_seam(adj, edge_costs, src_verts, dst_verts)
            else:
                # 1 boundary loop with chi < 1 (punctured torus / handle):
                # find farthest interior vertex from boundary and route two disjoint paths to boundary.
                b_verts = loops[0]
                bfs_d: dict[int, int] = {v: 0 for v in b_verts}
                q = list(b_verts)
                qi = 0
                while qi < len(q):
                    cur = q[qi]
                    qi += 1
                    for nb, _ei in adj.get(cur, ()):
                        if nb not in bfs_d:
                            bfs_d[nb] = bfs_d[cur] + 1
                            q.append(nb)
                interior_only = [v for v in topo["verts"] if v not in b_verts]
                if interior_only:
                    peak_v = max(interior_only, key=lambda v: bfs_d.get(v, 0))
                    p1 = route_dijkstra_seam(adj, edge_costs, peak_v, b_verts)
                    if p1:
                        p1_end = int(edges_arr[p1[-1], 0]) if int(edges_arr[p1[-1], 0]) in b_verts else int(edges_arr[p1[-1], 1])
                        p2 = route_dijkstra_seam(
                            adj,
                            edge_costs,
                            peak_v,
                            b_verts - {p1_end} if len(b_verts) > 1 else b_verts,
                            blocked_edges=set(p1),
                        )
                        new_path = list(dict.fromkeys(p1 + p2))

            if new_path:
                for ei in new_path:
                    if ei not in seams:
                        seams.add(ei)
                        added.append(ei)
                        made_cut = True

        if not made_cut:
            break
    return added


# ---------------------------------------------------------------------------
# Blender 5.2 Pipeline
# ---------------------------------------------------------------------------

def _hemisphere_samples(n_rays: int) -> np.ndarray:
    """Deterministic Fibonacci hemisphere directions around +Z."""
    n = max(1, int(n_rays))
    idx = np.arange(n, dtype=np.float64) + 0.5
    phi = np.pi * (1.0 + math.sqrt(5.0)) * idx
    cos_t = np.clip(idx / float(n), 0.05, 1.0)
    sin_t = np.sqrt(np.maximum(0.0, 1.0 - cos_t * cos_t))
    return np.column_stack([sin_t * np.cos(phi), sin_t * np.sin(phi), cos_t])


def _compute_bvh_occlusion(bm, n_rays: int = 8) -> np.ndarray:
    """Fast CPU per-vertex ambient occlusion in [0, 1] using BVHTree hemisphere rays."""
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    n_verts = len(bm.verts)
    if n_verts == 0 or n_rays <= 0:
        return np.zeros(n_verts, dtype=np.float64)

    bm.verts.ensure_lookup_table()
    bm.normal_update()
    bvh = BVHTree.FromBMesh(bm, epsilon=1e-6)

    coords = np.array([v.co[:] for v in bm.verts], dtype=np.float64)
    diag = float(np.linalg.norm(coords.max(axis=0) - coords.min(axis=0)))
    ray_dist = max(diag * 0.5, 1e-3)
    eps = max(diag * 1e-4, 1e-5)

    local_dirs = _hemisphere_samples(n_rays)
    occ = np.zeros(n_verts, dtype=np.float64)
    up_x = Vector((1.0, 0.0, 0.0))
    up_y = Vector((0.0, 1.0, 0.0))

    for i, v in enumerate(bm.verts):
        n = v.normal.normalized() if v.normal.length > 1e-8 else Vector((0.0, 0.0, 1.0))
        ref = up_x if abs(n.x) < 0.85 else up_y
        t1 = n.cross(ref).normalized()
        t2 = n.cross(t1).normalized()
        origin = v.co + n * eps
        hits = 0
        for lx, ly, lz in local_dirs:
            d = (t1 * float(lx) + t2 * float(ly) + n * float(lz)).normalized()
            loc, _hn, _idx, _dist = bvh.ray_cast(origin, d, ray_dist)
            if loc is not None:
                hits += 1
        occ[i] = hits / float(len(local_dirs))
    return occ


def _read_mesh_uv_stretch(obj) -> dict:
    """Read active UV layer from obj (in Object Mode) and compute stretch metrics."""
    me = obj.data
    uv_layer = me.uv_layers.active
    n_verts = len(me.vertices)
    if uv_layer is None or not me.polygons:
        return measure_uv_stretch(np.zeros((0, 3)), [], [])

    verts = np.empty(n_verts * 3, dtype=np.float64)
    me.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3)

    all_uv = np.empty(len(me.loops) * 2, dtype=np.float64)
    uv_layer.data.foreach_get("uv", all_uv)
    all_uv = all_uv.reshape(-1, 2)

    faces = []
    face_uvs = []
    for p in me.polygons:
        faces.append(tuple(p.vertices))
        ls = p.loop_start
        lt = p.loop_total
        face_uvs.append(all_uv[ls : ls + lt])
    return measure_uv_stretch(verts, faces, face_uvs)


def _apply_seams_and_unwrap(obj, sharp_edges: set[int], seam_edges: set[int], unwrap: bool, method: str = "ANGLE_BASED"):
    """Apply sharp flags & UV seams to obj.data and optionally run Blender UV unwrap."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.edges.ensure_lookup_table()
    for ei, e in enumerate(bm.edges):
        e.seam = ei in seam_edges
        if ei in sharp_edges:
            e.smooth = False
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()

    if not unwrap:
        return

    me = obj.data
    if not me.uv_layers:
        me.uv_layers.new(name="UVMap")

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.unwrap(method=method, margin=0.008)
    try:
        bpy.ops.uv.average_islands_scale()
        bpy.ops.uv.pack_islands(margin=0.008)
    except Exception:
        pass
    bpy.ops.object.mode_set(mode="OBJECT")
    # Blender 5.2: always re-fetch mesh & active UV layer after exiting Edit Mode.
    me = obj.data
    _uv_layer = me.uv_layers.active
    me.update()


def auto_place_seams(
    obj,
    sharp_angle_deg: float = 35.0,
    max_stretch: float = 0.05,
    occlusion_rays: int = 8,
    unwrap: bool = True,
    max_rounds: int = 8,
    unwrap_method: str = "ANGLE_BASED",
    camera_dirs=None,
) -> dict:
    """Automatically place visibility-, occlusion-, and curvature-guided UV seams on a Blender mesh.

    1. Marks all sharp edges (explicitly sharp, boundary, or dihedral >= ``sharp_angle_deg``)
       as both sharp and UV seams.
    2. Computes fast CPU per-vertex ambient occlusion via ``BVHTree`` hemisphere rays.
    3. Scores edge seam costs with ``compute_edge_seam_costs``.
    4. Opens closed/non-disc UV shells (cylinders, spheres, capsules, tori, organic hulls)
       using minimum-visibility Dijkstra seam paths.
    5. When ``unwrap=True``, iteratively unwraps and adds relief cuts in high-stretch shells
       until distortion falls below ``max_stretch`` (or ``max_rounds`` reached).

    Returns a JSON-serializable summary dict with seam counts, island count, stretch metrics,
    and hidden-seam placement share.
    """
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    n_verts = len(bm.verts)
    n_edges = len(bm.edges)
    n_faces = len(bm.faces)
    if n_faces == 0 or n_edges == 0:
        bm.free()
        return {
            "seam_edges": 0,
            "sharp_seams": 0,
            "dijkstra_seams": 0,
            "islands": 0,
            "rounds": 0,
            "area_stretch": 0.0,
            "angle_stretch": 0.0,
            "max_stretch": 0.0,
            "stretch_ratio_p50": 1.0,
            "stretch_ratio_p90": 1.0,
            "crushed_share": 0.0,
            "flipped_share": 0.0,
            "hidden_seam_share": 1.0,
            "ok": True,
        }

    verts = np.array([v.co[:] for v in bm.verts], dtype=np.float64)
    faces = [tuple(v.index for v in f.verts) for f in bm.faces]
    face_edges = [tuple(e.index for e in f.edges) for f in bm.faces]
    edges_arr = np.array([(e.verts[0].index, e.verts[1].index) for e in bm.edges], dtype=np.int64)
    edge_faces = [tuple(f.index for f in e.link_faces) for e in bm.edges]

    # Step 1: Mark sharp edges as seams first.
    cos_lim = math.cos(math.radians(float(sharp_angle_deg)))
    sharp_mask = np.zeros(n_edges, dtype=bool)
    sharp_edges: set[int] = set()
    seams: set[int] = set()
    for ei, e in enumerate(bm.edges):
        is_sharp = (not e.smooth) or e.is_boundary
        if not is_sharp and len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_lim:
                is_sharp = True
        if is_sharp:
            sharp_mask[ei] = True
            sharp_edges.add(ei)
            seams.add(ei)

    # Step 2: Fast CPU BVHTree vertex ambient occlusion.
    occlusion = _compute_bvh_occlusion(bm, n_rays=int(occlusion_rays))
    bm.free()
    face_normals_all, _face_centroids_all = _face_normals_and_centroids(verts, faces)

    # Step 3: Visibility-, occlusion-, and curvature-guided seam costs.
    edge_costs = compute_edge_seam_costs(
        verts,
        faces,
        edges_arr,
        edge_faces,
        sharp_mask=sharp_mask,
        camera_dirs=camera_dirs,
        occlusion=occlusion,
        sharp_angle_deg=sharp_angle_deg,
    )

    # Step 4: Open all closed and non-disc shells via minimum-visibility Dijkstra paths.
    dijkstra_added = set(
        _open_non_disc_shells(verts, faces, face_edges, edges_arr, edge_costs, seams)
    )

    # Step 5: Unwrap and iteratively relieve any remaining high-stretch islands.
    rounds = 0
    metrics = {
        "area_stretch": 0.0,
        "angle_stretch": 0.0,
        "max_stretch": 0.0,
        "area_stretch_p95": 0.0,
        "angle_stretch_p95": 0.0,
        "stretch_ratio_p50": 1.0,
        "stretch_ratio_p90": 1.0,
        "crushed_share": 0.0,
        "flipped_share": 0.0,
        "per_face_stretch": np.zeros(n_faces, dtype=np.float64),
    }

    if unwrap:
        for r_idx in range(max(1, int(max_rounds))):
            rounds = r_idx + 1
            _apply_seams_and_unwrap(obj, sharp_edges, seams, unwrap=True, method=unwrap_method)
            metrics = _read_mesh_uv_stretch(obj)
            if metrics["max_stretch"] <= max_stretch and metrics["crushed_share"] <= 0.01:
                break
            if r_idx + 1 >= int(max_rounds):
                break

            # Identify the highest-stretch island and place a relief Dijkstra cut.
            labels = rbx_seamplace.islands(face_edges, seams)
            isl_map: dict[int, list[int]] = {}
            for fi, lab in enumerate(labels):
                isl_map.setdefault(lab, []).append(fi)

            per_face = metrics["per_face_stretch"]
            # Consider splittable islands in descending order of total stretch contribution.
            ranked_labs = sorted(
                isl_map,
                key=lambda lab: -float(np.sum([per_face[fi] for fi in isl_map[lab]])),
            )
            added_any = False
            for worst_lab in ranked_labs:
                isl_faces = isl_map[worst_lab]
                if len(isl_faces) < 4:
                    continue
                if float(np.mean([per_face[fi] for fi in isl_faces])) <= max_stretch * 0.5:
                    continue

                topo = _analyze_island_topology(isl_faces, faces, face_edges, edges_arr, seams)
                if not topo["interior_edges"]:
                    continue
                adj = _island_adj(topo["verts"], topo["interior_edges"], edges_arr)

                b_verts_all = set().union(*topo["boundary_loops"]) if topo["boundary_loops"] else set()
                # Only boundary vertices with at least one incident interior edge can start an interior cut!
                b_verts = {bv for bv in b_verts_all if adj.get(bv)}
                interior_verts = [v for v in topo["verts"] if v not in b_verts_all and adj.get(v)]

                new_path: list[int] = []
                if interior_verts and len(b_verts) >= 2:
                    # Normal-variation PCA bisector: split the island along the 0-contour of its
                    # dominant face-normal spread so each resulting half has lower Gaussian curvature
                    # and unfolds with minimal area & angle stretch.
                    isl_fn = face_normals_all[isl_faces]
                    mean_fn = isl_fn.mean(axis=0)
                    centered_fn = isl_fn - mean_fn
                    if float(np.linalg.norm(centered_fn)) > 1e-6:
                        _u, _s, vt = np.linalg.svd(centered_fn, full_matrices=False)
                        n_axis = vt[0]
                    else:
                        n_axis = np.array([0.0, 0.0, 1.0], dtype=np.float64)

                    v_norm_sum: dict[int, np.ndarray] = {}
                    for fi in isl_faces:
                        fn = face_normals_all[fi]
                        for v in faces[fi]:
                            iv = int(v)
                            if iv in v_norm_sum:
                                v_norm_sum[iv] = v_norm_sum[iv] + fn
                            else:
                                v_norm_sum[iv] = fn.copy()
                    v_proj: dict[int, float] = {}
                    for iv, ns in v_norm_sum.items():
                        nl = float(np.linalg.norm(ns))
                        vn = ns / nl if nl > 1e-9 else mean_fn
                        v_proj[iv] = float(np.dot(vn - mean_fn, n_axis))

                    b_list = sorted(b_verts)
                    abs_bp = np.array([abs(v_proj.get(bv, 0.0)) for bv in b_list], dtype=np.float64)
                    thresh = float(np.quantile(abs_bp, 0.35)) + 1e-4
                    zero_b = [b_list[i] for i in range(len(b_list)) if abs_bp[i] <= thresh]
                    if len(zero_b) < 2:
                        zero_b = b_list

                    zb_pts = verts[zero_b]
                    best_pair = (zero_b[0], zero_b[-1])
                    best_d = -1.0
                    for ii in range(len(zero_b)):
                        dists = np.linalg.norm(zb_pts[ii + 1 :] - zb_pts[ii], axis=1)
                        if len(dists):
                            jj = int(np.argmax(dists))
                            if float(dists[jj]) > best_d:
                                best_d = float(dists[jj])
                                best_pair = (zero_b[ii], zero_b[ii + 1 + jj])

                    b_start, b_end = best_pair
                    local_costs = edge_costs.copy()
                    for ei in topo["interior_edges"]:
                        u_e, v_e = int(edges_arr[ei, 0]), int(edges_arr[ei, 1])
                        mid_p = 0.5 * (v_proj.get(u_e, 0.0) + v_proj.get(v_e, 0.0))
                        local_costs[ei] = max(1e-4, float(edge_costs[ei]) * (0.20 + 4.5 * abs(mid_p)))

                    blocked_b = b_verts_all - {b_start, b_end}
                    new_path = route_dijkstra_seam(
                        adj, local_costs, b_start, b_end, blocked_verts=blocked_b
                    )
                    if not new_path:
                        new_path = route_dijkstra_seam(adj, local_costs, b_start, b_end)

                    # Fallback: route from highest-stretch interior vertex to two opposite boundary vertices.
                    if not new_path:
                        v_st: dict[int, list[float]] = {}
                        for fi in isl_faces:
                            sv = float(per_face[fi])
                            for v in faces[fi]:
                                v_st.setdefault(int(v), []).append(sv)
                        peak_v = max(interior_verts, key=lambda v: float(np.mean(v_st.get(v, [0.0]))))
                        p1 = route_dijkstra_seam(adj, edge_costs, peak_v, b_verts)
                        if p1:
                            end_e = p1[-1]
                            u_e, v_e = int(edges_arr[end_e, 0]), int(edges_arr[end_e, 1])
                            end_b = u_e if u_e in b_verts else v_e
                            p2 = route_dijkstra_seam(
                                adj, edge_costs, peak_v, b_verts - {end_b}, blocked_edges=set(p1)
                            )
                            new_path = list(dict.fromkeys(p1 + p2))
                elif len(topo["verts"]) >= 2:
                    va, vb = _pick_pole_pair(verts, topo["verts"], edge_costs, adj)
                    new_path = route_dijkstra_seam(adj, edge_costs, va, vb)

                for ei in new_path:
                    if ei not in seams:
                        seams.add(ei)
                        dijkstra_added.add(ei)
                        added_any = True
                if added_any:
                    break
            if not added_any:
                break
    else:
        _apply_seams_and_unwrap(obj, sharp_edges, seams, unwrap=False, method=unwrap_method)

    # Compute fraction of non-sharp Dijkstra seam edges avoiding high-visibility hero surfaces
    # (edge cost below mesh mean cost, since hero front smooth edges sit far above the mean).
    if dijkstra_added:
        mean_cost = float(np.mean(edge_costs))
        hidden_count = sum(1 for ei in dijkstra_added if float(edge_costs[ei]) <= mean_cost)
        hidden_share = hidden_count / float(len(dijkstra_added))
    else:
        hidden_share = 1.0

    final_labels = rbx_seamplace.islands(face_edges, seams)
    island_count = len(set(final_labels))

    return {
        "seam_edges": len(seams),
        "sharp_seams": len(sharp_edges),
        "dijkstra_seams": len(dijkstra_added),
        "islands": island_count,
        "rounds": rounds,
        "area_stretch": float(metrics["area_stretch"]),
        "angle_stretch": float(metrics["angle_stretch"]),
        "max_stretch": float(metrics["max_stretch"]),
        "area_stretch_p95": float(metrics["area_stretch_p95"]),
        "angle_stretch_p95": float(metrics["angle_stretch_p95"]),
        "stretch_ratio_p50": float(metrics["stretch_ratio_p50"]),
        "stretch_ratio_p90": float(metrics["stretch_ratio_p90"]),
        "crushed_share": float(metrics["crushed_share"]),
        "flipped_share": float(metrics["flipped_share"]),
        "hidden_seam_share": round(float(hidden_share), 4),
        "ok": bool(
            (not unwrap)
            or (metrics["max_stretch"] <= max_stretch and metrics["crushed_share"] <= 0.01)
        ),
    }
