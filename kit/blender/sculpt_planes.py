"""sculpt_planes.py — Crisp Hard-Soft Sculptural Plane-Break & Relief Toolkit (Wave C, Flow 4).

Eliminates soft/clay-like procedural organic forms by projecting sculpted surfaces onto
deliberate planar facets (like ZBrush TrimDynamic / hPolish / Asaro planar anatomy) while
preserving smooth organic transitions elsewhere, extracting 3D landmark ridge polylines for
`retopo_organic` v3, and baking carved bronze/stone/wood micro-normal detail onto low-poly
game quad meshes.

Public API:
  - `project_planar_facets_numpy(verts, faces, planes_or_angle_deg=25.0, crispness=0.75, symmetry_x=True) -> dict`
    Pure-NumPy planar facet carver (importable without Blender for fast unit tests).
  - `carve_planar_facets(obj, planes_or_angle_deg=25.0, crispness=0.75, ...) -> dict`
    Blender 5.2 operator projecting/flattening sculpted regions into crisp artistic plane breaks.
  - `sculpt_ornamental_crest(name, profile_pts, relief_depth_mm=6.0, symmetry=True, unit_scale="meters", ...) -> bpy.types.Object`
    Builds a clean high-detail bilaterally symmetric sculpted relief/crest with sharp plane breaks
    & stored landmark ridge polylines ready for `retopo_organic` v3.
  - `get_sculpt_landmarks(obj) -> list[np.ndarray]`
    Retrieves stored 3D landmark ridge polylines from an object processed by `sculpt_planes`.
  - `bake_sculpt_micro_detail(high_obj, low_obj, out_dir, ...) -> dict`
    Cage-bakes high-to-low normal/AO/curvature maps and composites crisp carved bronze/stone/wood
    micro-surface normals via Reoriented Normal Mapping (RNM).
"""

from __future__ import annotations

import json
import math
import os
import sys
from collections import deque

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import topo_audit  # noqa: E402
import unit_scale as _unit_scale  # noqa: E402


# ---------------------------------------------------------------------------
# Pure-NumPy Geometry & Planar Facet Carving Helpers
# ---------------------------------------------------------------------------


def _norm_edge(u: int, v: int) -> tuple[int, int]:
    iu, iv = int(u), int(v)
    return (iu, iv) if iu <= iv else (iv, iu)


def _compute_face_and_vert_normals(pts: np.ndarray, polys: list[tuple[int, ...]]):
    n_v = len(pts)
    n_f = len(polys)
    f_normals = np.zeros((n_f, 3), dtype=np.float64)
    f_areas = np.zeros(n_f, dtype=np.float64)
    f_centers = np.zeros((n_f, 3), dtype=np.float64)
    v_normals = np.zeros((n_v, 3), dtype=np.float64)
    v_faces: list[list[int]] = [[] for _ in range(n_v)]
    edge_faces: dict[tuple[int, int], list[int]] = {}

    for fi, poly in enumerate(polys):
        if len(poly) < 3:
            continue
        p = pts[np.asarray(poly, dtype=np.int64)]
        c = p.mean(axis=0)
        f_centers[fi] = c
        nxt = np.roll(p, -1, axis=0)
        cross = np.cross(p - c, nxt - c).sum(axis=0)
        mag = float(np.linalg.norm(cross))
        if mag > 1e-18:
            f_areas[fi] = 0.5 * mag
            f_normals[fi] = cross / mag
            for vi in poly:
                v_normals[int(vi)] += cross
        m = len(poly)
        for k in range(m):
            u, v = int(poly[k]), int(poly[(k + 1) % m])
            v_faces[u].append(fi)
            edge_faces.setdefault(_norm_edge(u, v), []).append(fi)

    vn_len = np.linalg.norm(v_normals, axis=1, keepdims=True)
    v_normals = v_normals / np.maximum(vn_len, 1e-12)
    return f_normals, f_areas, f_centers, v_normals, v_faces, edge_faces


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / max(edge1 - edge0, 1e-12), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _normalize_plane_specs(planes, symmetry_x: bool = True) -> list[dict]:
    """Normalize explicit plane specs into a list of canonical dicts (with optional X-mirroring)."""
    out = []
    for item in planes:
        if isinstance(item, dict):
            pt = np.asarray(item["point"], dtype=np.float64).reshape(3)
            nrm = np.asarray(item["normal"], dtype=np.float64).reshape(3)
            radius = float(item.get("radius", 0.0))
            falloff = float(item.get("falloff", 0.35))
            mode = str(item.get("mode", "trim")).strip().lower()
            min_dot = float(item.get("min_normal_dot", 0.05))
            strength = float(item.get("strength", 1.0))
            depth = float(item.get("depth", 0.0))
            sym = bool(item.get("sym_x", symmetry_x))
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            pt = np.asarray(item[0], dtype=np.float64).reshape(3)
            nrm = np.asarray(item[1], dtype=np.float64).reshape(3)
            radius = float(item[2]) if len(item) >= 3 else 0.0
            falloff = float(item[3]) if len(item) >= 4 else 0.35
            mode = str(item[4]).strip().lower() if len(item) >= 5 else "trim"
            min_dot = 0.05
            strength = 1.0
            depth = 0.0
            sym = bool(symmetry_x)
        else:
            raise ValueError(f"Unsupported sculpting plane specification: {item!r}")

        nl = float(np.linalg.norm(nrm))
        if nl <= 1e-12:
            continue
        nrm = nrm / nl
        spec = {
            "point": pt,
            "normal": nrm,
            "radius": radius,
            "falloff": max(0.05, min(0.95, falloff)),
            "mode": mode,
            "min_normal_dot": min_dot,
            "strength": max(0.0, min(1.5, strength)),
            "depth": depth,
        }
        out.append(spec)

        if sym and (abs(float(pt[0])) > 1e-6 or abs(float(nrm[0])) > 1e-6):
            mir = dict(spec)
            mir["point"] = np.array([-pt[0], pt[1], pt[2]], dtype=np.float64)
            mir["normal"] = np.array([-nrm[0], nrm[1], nrm[2]], dtype=np.float64)
            out.append(mir)
    return out


def _project_point_to_two_planes(pt: np.ndarray, p1: np.ndarray, n1: np.ndarray, p2: np.ndarray, n2: np.ndarray) -> np.ndarray:
    """Closest point to `pt` lying on the intersection line of two non-parallel planes."""
    d_line = np.cross(n1, n2)
    denom = float(np.dot(d_line, d_line))
    if denom <= 1e-8:
        # Nearly parallel planes: average plane projections
        q1 = pt - float(np.dot(pt - p1, n1)) * n1
        q2 = pt - float(np.dot(pt - p2, n2)) * n2
        return 0.5 * (q1 + q2)
    # Solve min ||x - pt||^2 s.t. n1.x = c1, n2.x = c2 via 2x2 Lagrange multipliers
    r1 = float(np.dot(p1 - pt, n1))
    r2 = float(np.dot(p2 - pt, n2))
    g12 = float(np.dot(n1, n2))
    det = max(1.0 - g12 * g12, 1e-8)
    lam1 = (r1 - g12 * r2) / det
    lam2 = (r2 - g12 * r1) / det
    return pt + lam1 * n1 + lam2 * n2


def _trace_plane_break_chains(verts: np.ndarray, sharp_edges: list[tuple[int, int]], min_edges: int = 3) -> list[np.ndarray]:
    """Trace connected plane-break edges into ordered 3D ridge polylines."""
    if not sharp_edges:
        return []
    adj: dict[int, list[int]] = {}
    uniq = set()
    for a, b in sharp_edges:
        ek = _norm_edge(a, b)
        if ek[0] == ek[1] or ek in uniq:
            continue
        uniq.add(ek)
        adj.setdefault(ek[0], []).append(ek[1])
        adj.setdefault(ek[1], []).append(ek[0])

    used = set()

    def walk(start: int, nxt: int) -> list[int]:
        chain = [start, nxt]
        used.add(_norm_edge(start, nxt))
        while True:
            cur = chain[-1]
            prev = chain[-2]
            pdir = verts[cur] - verts[prev]
            pl = float(np.linalg.norm(pdir))
            if pl > 1e-12:
                pdir = pdir / pl
            cands = [nb for nb in adj.get(cur, ()) if _norm_edge(cur, nb) not in used]
            if not cands:
                break
            best_nb = None
            best_dot = -2.0
            for nb in cands:
                dv = verts[nb] - verts[cur]
                dl = float(np.linalg.norm(dv))
                dot = float(np.dot(pdir, dv / dl)) if dl > 1e-12 else -1.0
                if dot > best_dot:
                    best_dot = dot
                    best_nb = nb
            if best_nb is None or (len(adj[cur]) > 2 and best_dot < 0.2):
                break
            used.add(_norm_edge(cur, best_nb))
            chain.append(best_nb)
            if best_nb == start:
                break
        return chain

    chains = []
    for v in sorted(adj.keys()):
        if len(adj[v]) != 2:
            for nb in adj[v]:
                if _norm_edge(v, nb) not in used:
                    ch = walk(v, nb)
                    if len(ch) - 1 >= int(min_edges):
                        chains.append(verts[np.asarray(ch, dtype=np.int64)].copy())
    for u, v in sorted(uniq):
        if (u, v) not in used:
            ch = walk(u, v)
            if len(ch) - 1 >= int(min_edges):
                chains.append(verts[np.asarray(ch, dtype=np.int64)].copy())
    return chains


def project_planar_facets_numpy(
    verts,
    faces,
    planes_or_angle_deg=25.0,
    crispness: float = 0.75,
    symmetry_x: bool = True,
    crease_angle_deg: float = 24.0,
) -> dict:
    """Project sculpted regions into crisp artistic plane breaks (pure NumPy).

    Two modes:
      1. Explicit planes (`planes_or_angle_deg` is a list/tuple of plane specs):
         TrimDynamic / hPolish / DamStandard-style sculpting strokes projecting vertices
         inside each plane's influence region toward crisp planar facets.
      2. Automatic angle clustering (`planes_or_angle_deg` is float/int degrees):
         Groups faces into coherent sculptural plane clusters (normal tolerance `angle_deg`),
         projects interior cluster verts toward best-fit planes, and sharpens inter-plane
         boundaries onto exact 2-plane intersection ridge lines!
    """
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3).copy()
    polys = [tuple(int(i) for i in f) for f in faces if len(f) >= 3]
    crisp = float(np.clip(crispness, 0.0, 1.0))
    if not len(pts) or not polys or crisp <= 1e-6:
        return {
            "verts": pts,
            "facets_carved": 0,
            "verts_modified": 0,
            "plane_break_edges": [],
            "plane_break_curves": [],
            "mean_shift": 0.0,
            "max_shift": 0.0,
            "crispness": crisp,
        }

    orig = pts.copy()
    bbox_diag = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
    max_step = max(bbox_diag * 0.08, 1e-5)

    f_normals, f_areas, f_centers, v_normals, v_faces, edge_faces = _compute_face_and_vert_normals(pts, polys)

    facets_carved = 0
    if isinstance(planes_or_angle_deg, (int, float)):
        # --- Mode A: Automatic normal-cluster planarization + ridge-line sharpening ---
        ang_deg = max(5.0, min(75.0, float(planes_or_angle_deg)))
        cos_ang = math.cos(math.radians(ang_deg))
        n_f = len(polys)

        # Build face adjacency
        f_adj: list[list[int]] = [[] for _ in range(n_f)]
        for fids in edge_faces.values():
            if len(fids) == 2:
                a, b = fids
                f_adj[a].append(b)
                f_adj[b].append(a)

        # Greedy deterministic region growing ordered by face area (largest stable planes first)
        order = np.argsort(-f_areas)
        region_id = np.full(n_f, -1, dtype=np.int64)
        regions: list[list[int]] = []
        reg_planes: list[tuple[np.ndarray, np.ndarray]] = []

        for seed in order:
            si = int(seed)
            if region_id[si] >= 0 or f_areas[si] <= 1e-18:
                continue
            seed_n = f_normals[si].copy()
            if float(np.linalg.norm(seed_n)) < 0.5:
                continue
            rid = len(regions)
            comp = [si]
            region_id[si] = rid
            q = deque([si])
            sum_n = seed_n * f_areas[si]
            while q:
                cur = q.popleft()
                mean_n = sum_n / max(float(np.linalg.norm(sum_n)), 1e-12)
                for nb in f_adj[cur]:
                    if region_id[nb] >= 0:
                        continue
                    nn = f_normals[nb]
                    if float(np.dot(nn, seed_n)) >= cos_ang and float(np.dot(nn, mean_n)) >= cos_ang:
                        region_id[nb] = rid
                        comp.append(nb)
                        sum_n = sum_n + nn * f_areas[nb]
                        q.append(nb)
            # Compute area-weighted plane (centroid, normal)
            ws = f_areas[comp]
            w_tot = max(float(ws.sum()), 1e-12)
            p_cent = (f_centers[comp] * ws[:, None]).sum(axis=0) / w_tot
            p_norm = (f_normals[comp] * ws[:, None]).sum(axis=0)
            pnl = float(np.linalg.norm(p_norm))
            p_norm = (p_norm / pnl) if pnl > 1e-12 else seed_n
            regions.append(comp)
            reg_planes.append((p_cent, p_norm))

        # Only flatten clusters with >= 3 faces so tiny isolated facets stay smooth
        valid_regions = {rid for rid, comp in enumerate(regions) if len(comp) >= 3}
        facets_carved = len(valid_regions)

        for vi in range(len(pts)):
            inc = v_faces[vi]
            if not inc:
                continue
            rset = sorted({int(region_id[fi]) for fi in inc if int(region_id[fi]) in valid_regions})
            if not rset:
                continue
            p_cur = pts[vi]
            if len(rset) == 1:
                pc, pn = reg_planes[rset[0]]
                proj = p_cur - float(np.dot(p_cur - pc, pn)) * pn
                delta = (proj - p_cur) * (0.72 * crisp)
            elif len(rset) == 2:
                # Boundary between 2 distinct sculptural planes -> project onto exact ridge intersection!
                p1, n1 = reg_planes[rset[0]]
                p2, n2 = reg_planes[rset[1]]
                if float(np.dot(n1, n2)) < math.cos(math.radians(12.0)):
                    ridge_pt = _project_point_to_two_planes(p_cur, p1, n1, p2, n2)
                    delta = (ridge_pt - p_cur) * (0.65 * crisp)
                else:
                    q1 = p_cur - float(np.dot(p_cur - p1, n1)) * n1
                    q2 = p_cur - float(np.dot(p_cur - p2, n2)) * n2
                    delta = (0.5 * (q1 + q2) - p_cur) * (0.55 * crisp)
            else:
                # Corner where 3+ planes meet -> damped average projection so corners stay sharp without spikes
                qs = [p_cur - float(np.dot(p_cur - reg_planes[r][0], reg_planes[r][1])) * reg_planes[r][1] for r in rset]
                delta = (np.mean(qs, axis=0) - p_cur) * (0.50 * crisp)

            dlen = float(np.linalg.norm(delta))
            if dlen > max_step:
                delta = delta * (max_step / dlen)
            pts[vi] = p_cur + delta
    else:
        # --- Mode B: Explicit TrimDynamic / hPolish / Crease sculpting plane strokes ---
        specs = _normalize_plane_specs(planes_or_angle_deg, symmetry_x=symmetry_x)
        facets_carved = len(specs)
        for sp in specs:
            p0 = sp["point"]
            pn = sp["normal"]
            rad = sp["radius"]
            fall = sp["falloff"]
            mode = sp["mode"]
            min_dot = sp["min_normal_dot"]
            eff_crisp = float(np.clip(crisp * sp["strength"], 0.0, 1.0))

            rel = pts - p0[None, :]
            sdist = rel @ pn  # signed distance along plane normal
            if rad > 1e-9:
                # Lateral distance in plane tangent space
                tang = rel - sdist[:, None] * pn[None, :]
                lat_d = np.linalg.norm(tang, axis=1)
                inner_r = rad * (1.0 - fall)
                w_rad = 1.0 - _smoothstep(inner_r, rad, lat_d)
                # Also attenuate gently in depth so back-side geometry is never sliced!
                w_depth = 1.0 - _smoothstep(rad * 0.65, rad * 1.45, np.abs(sdist))
                w = w_rad * w_depth
            else:
                w = np.ones(len(pts), dtype=np.float64)

            # Normal alignment mask (avoids carving rear faces with opposite normals)
            if min_dot > -0.99:
                ndot = v_normals @ pn
                w_norm = _smoothstep(min_dot - 0.15, min_dot + 0.15, ndot)
                w = w * w_norm

            if mode == "trim":
                # TrimDynamic: shave proud vertices (sdist > 0) cleanly flat onto plane
                mask = (sdist > 0.0) & (w > 1e-6)
                if np.any(mask):
                    shift = np.minimum(sdist[mask], max_step) * (eff_crisp * w[mask])
                    pts[mask] -= shift[:, None] * pn[None, :]
            elif mode == "flatten":
                # hPolish / Flatten: pull both proud and shallow depressed vertices onto plane
                mask = w > 1e-6
                if np.any(mask):
                    clamped = np.clip(sdist[mask], -max_step, max_step)
                    pts[mask] -= (clamped * eff_crisp * w[mask])[:, None] * pn[None, :]
            elif mode == "crease":
                # DamStandard-style crisp groove along plane line (sdist ~= 0)
                groove_w = max(rad * 0.22, bbox_diag * 0.015) if rad > 1e-9 else bbox_diag * 0.02
                groove_d = float(sp["depth"]) if sp["depth"] > 0.0 else groove_w * 0.45
                g_prof = np.exp(-((sdist / max(groove_w, 1e-6)) ** 2))
                mask = (w * g_prof) > 1e-5
                if np.any(mask):
                    pts[mask] -= (groove_d * eff_crisp * w[mask] * g_prof[mask])[:, None] * v_normals[mask]

    # Enforce exact bilateral X symmetry when symmetry_x is active (both Mode A & Mode B)
    if symmetry_x:
        c_tol = max(bbox_diag * 1e-4, 1e-6)
        center_mask = np.abs(orig[:, 0]) <= c_tol
        pts[center_mask, 0] = 0.0
        pos_ids = np.flatnonzero(orig[:, 0] > c_tol)
        neg_ids = np.flatnonzero(orig[:, 0] < -c_tol)
        if len(pos_ids) and len(neg_ids):
            neg_pts = orig[neg_ids]
            match_tol2 = (max(bbox_diag * 2e-3, 1e-4)) ** 2
            # Chunked exact mirror pairing so large sculpts stay fast on Tier 0-1 CPUs
            pos_mir = orig[pos_ids].copy()
            pos_mir[:, 0] = -pos_mir[:, 0]
            batch = 256
            for s in range(0, len(pos_ids), batch):
                e = min(len(pos_ids), s + batch)
                diff = pos_mir[s:e, None, :] - neg_pts[None, :, :]
                d2 = np.sum(diff * diff, axis=2)
                best_j = np.argmin(d2, axis=1)
                best_d2 = d2[np.arange(e - s), best_j]
                for loc_i in range(e - s):
                    if best_d2[loc_i] <= match_tol2:
                        pi = int(pos_ids[s + loc_i])
                        ni = int(neg_ids[int(best_j[loc_i])])
                        p_carved = pts[pi]
                        n_carved = pts[ni]
                        # Average mirrored carved coordinates for clean deterministic bilateral symmetry
                        avg_x = 0.5 * (p_carved[0] - n_carved[0])
                        avg_y = 0.5 * (p_carved[1] + n_carved[1])
                        avg_z = 0.5 * (p_carved[2] + n_carved[2])
                        pts[pi] = (avg_x, avg_y, avg_z)
                        pts[ni] = (-avg_x, avg_y, avg_z)

    # Recompute normals and extract crisp plane-break edges & ridge curves
    f_normals2, _fa2, _fc2, _vn2, _vf2, edge_faces2 = _compute_face_and_vert_normals(pts, polys)
    cos_crease = math.cos(math.radians(float(crease_angle_deg)))
    break_edges = []
    for ek, fids in edge_faces2.items():
        if len(fids) == 2:
            n0, n1 = f_normals2[fids[0]], f_normals2[fids[1]]
            if float(np.linalg.norm(n0)) > 0.5 and float(np.linalg.norm(n1)) > 0.5:
                if float(np.dot(n0, n1)) <= cos_crease:
                    break_edges.append(ek)
    break_edges.sort()
    break_curves = _trace_plane_break_chains(pts, break_edges, min_edges=3)

    shifts = np.linalg.norm(pts - orig, axis=1)
    moved = int(np.sum(shifts > 1e-7))
    return {
        "verts": pts,
        "facets_carved": int(facets_carved),
        "verts_modified": moved,
        "plane_break_edges": break_edges,
        "plane_break_curves": break_curves,
        "mean_shift": float(shifts.mean()) if len(shifts) else 0.0,
        "max_shift": float(shifts.max()) if len(shifts) else 0.0,
        "crispness": crisp,
    }


# ---------------------------------------------------------------------------
# Blender 5.2 Sculptural Plane-Break Operators
# ---------------------------------------------------------------------------


def get_sculpt_landmarks(obj) -> list[np.ndarray]:
    """Retrieve stored 3D landmark ridge polylines from `obj` (if present)."""
    raw = obj.get("sculpt_landmark_curves_json") if hasattr(obj, "get") else None
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return [np.asarray(c, dtype=np.float64) for c in parsed if len(c) >= 2]
    except Exception:  # noqa: BLE001
        return []


def store_sculpt_landmarks(obj, curves: list) -> int:
    """Persist 3D landmark ridge polylines onto `obj['sculpt_landmark_curves_json']`."""
    serialized = []
    for c in curves or ():
        arr = np.asarray(c, dtype=np.float64).reshape(-1, 3)
        if len(arr) >= 2:
            serialized.append([[round(float(x), 6), round(float(y), 6), round(float(z), 6)] for x, y, z in arr])
    obj["sculpt_landmark_curves_json"] = json.dumps(serialized)
    return len(serialized)


def carve_planar_facets(
    obj,
    planes_or_angle_deg=25.0,
    crispness: float = 0.75,
    symmetry_x: bool = True,
    mark_creases: bool = True,
    crease_angle_deg: float = 26.0,
    unit_scale: str | float = "meters",
) -> dict:
    """Project/flatten sculpted regions on a Blender mesh into crisp artistic plane breaks.

    Parameters
    ----------
    obj : bpy.types.Object
        Target Blender MESH object (modified in place).
    planes_or_angle_deg : float | sequence
        Either an automatic facet-clustering dihedral angle in degrees (default `25.0`),
        or an explicit list of TrimDynamic / hPolish / Crease sculpting plane dicts/tuples.
    crispness : float
        Blending strength in `[0.0, 1.0]` toward razor-crisp planar facets (default `0.75`).
    symmetry_x : bool
        Keep bilateral X=0 symmetry exact (mirrors explicit planes across X=0).
    mark_creases : bool
        Mark resulting plane-break edges sharp (`smooth=False`) and UV-seamed (`seam=True`).
    crease_angle_deg : float
        Dihedral angle threshold for plane-break crease detection.
    unit_scale : str | float
        Physical unit scale for mm shift metrics.
    """
    import bmesh  # noqa: PLC0415

    if obj is None or getattr(obj, "type", None) != "MESH":
        raise ValueError("carve_planar_facets requires a Blender MESH object")

    mm_per_u = float(_unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, default="meters"))

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    verts_np = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    polys = [tuple(v.index for v in f.verts) for f in bm.faces]

    res = project_planar_facets_numpy(
        verts_np,
        polys,
        planes_or_angle_deg=planes_or_angle_deg,
        crispness=crispness,
        symmetry_x=symmetry_x,
        crease_angle_deg=crease_angle_deg,
    )

    new_verts = res["verts"]
    for i, v in enumerate(bm.verts):
        v.co = (float(new_verts[i, 0]), float(new_verts[i, 1]), float(new_verts[i, 2]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    break_set = set(res["plane_break_edges"])
    sharp_count = 0
    cos_30 = math.cos(math.radians(30.0))
    for f in bm.faces:
        f.smooth = True
    for e in bm.edges:
        ek = _norm_edge(e.verts[0].index, e.verts[1].index)
        is_break = ek in break_set
        is_geom_sharp = False
        if len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_30:
                is_geom_sharp = True
        if mark_creases and (is_break or is_geom_sharp):
            e.smooth = False
            e.seam = True
            sharp_count += 1
        elif is_geom_sharp:
            e.seam = True

    bm.to_mesh(obj.data)
    bm.free()
    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()

    # Merge new plane-break landmark curves with any existing curves on obj
    existing = get_sculpt_landmarks(obj)
    ranked_new = sorted(
        res["plane_break_curves"],
        key=lambda c: float(np.linalg.norm(np.diff(c, axis=0), axis=1).sum()) if len(c) > 1 else 0.0,
        reverse=True,
    )
    merged_curves = existing + ranked_new[:8]
    if merged_curves:
        store_sculpt_landmarks(obj, merged_curves)

    return {
        "object": obj.name,
        "facets_carved": res["facets_carved"],
        "verts_modified": res["verts_modified"],
        "plane_break_edges": len(res["plane_break_edges"]),
        "plane_break_curves": res["plane_break_curves"],
        "sharp_edges": int(sharp_count),
        "crispness": res["crispness"],
        "mean_shift_mm": round(res["mean_shift"] * mm_per_u, 4),
        "max_shift_mm": round(res["max_shift"] * mm_per_u, 4),
        "unit_scale": str(unit_scale),
        "mm_per_unit": mm_per_u,
    }


def _resample_profile_2d(profile_pts, n_samples: int) -> np.ndarray:
    """Resample a 2D (x, z) half-profile polyline into `n_samples` evenly spaced points."""
    arr = np.asarray(profile_pts, dtype=np.float64)
    if arr.ndim != 2 or len(arr) < 2:
        raise ValueError("profile_pts must be an (N, 2) or (N, 3) sequence with N >= 2")
    if arr.shape[1] >= 3:
        # Use (X, Z) or (X, Y) plane: prefer (X, Z) when Z varies, else (X, Y)
        z_span = float(arr[:, 2].max() - arr[:, 2].min())
        y_span = float(arr[:, 1].max() - arr[:, 1].min())
        pts2 = arr[:, [0, 2]] if z_span >= y_span else arr[:, [0, 1]]
    else:
        pts2 = arr[:, :2]
    segs = np.linalg.norm(np.diff(pts2, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(segs)])
    total = float(cum[-1])
    if total <= 1e-12:
        return np.repeat(pts2[0:1], n_samples, axis=0)
    ts = np.linspace(0.0, total, n_samples)
    xs = np.interp(ts, cum, pts2[:, 0])
    zs = np.interp(ts, cum, pts2[:, 1])
    return np.column_stack([xs, zs])


def sculpt_ornamental_crest(
    name: str,
    profile_pts,
    relief_depth_mm: float = 6.0,
    symmetry: bool = True,
    unit_scale: str | float = "meters",
    nu: int = 24,
    nv: int = 36,
    crispness: float = 0.78,
    collection=None,
):
    """Build a watertight high-detail bilaterally symmetric sculpted relief/crest with sharp plane breaks.

    Constructs a faceted architectural/ornamental crest or guardian crown from `profile_pts`
    (list of `(half_width, z)` or `(x, y, z)` silhouette control points) with:
      - Crisp central dihedral spine ridge rising to `relief_depth_mm`
      - Stepped terraced secondary cheek/wing facets with chamfered undercut rim
      - Exact bilateral X symmetry (when `symmetry=True`)
      - Stored 3D landmark ridge polylines (`get_sculpt_landmarks(obj)`) ready for `retopo_organic` v3!
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    mm_per_u = float(_unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, default="meters"))
    depth_u = float(relief_depth_mm) / mm_per_u
    if depth_u <= 0.0:
        raise ValueError(f"relief_depth_mm must be > 0, got {relief_depth_mm!r}")

    prof = _resample_profile_2d(profile_pts, max(12, int(nv)))
    # Ensure non-negative half-width envelope along +X when symmetry=True
    half_w = np.maximum(np.abs(prof[:, 0]), depth_u * 0.28)
    z_coords = prof[:, 1]
    n_v = len(prof)
    n_u = max(12, int(nu))
    if n_u % 2 != 0:
        n_u += 1

    # Parameterize cross-section around a closed flattened-diamond / faceted crest section at each Z station:
    # u in [0..n_u-1] wraps full 360 deg around the crest cross-section (front carved relief + solid back)
    # Front face (+Y): crisp central spine ridge -> planar mid-flank -> stepped rim bevel
    # Back face (-Y): clean slightly domed mounting back with chamfered rim
    bm = bmesh.new()
    rings = []
    spine_curve = []
    rim_pos_curve = []
    rim_neg_curve = []

    z_lo, z_hi = float(z_coords.min()), float(z_coords.max())
    z_span = max(z_hi - z_lo, 1e-6)

    for iv in range(n_v):
        v_t = iv / float(n_v - 1)
        # Taper relief depth cleanly near the top/bottom tips so ends form watertight sculpted peaks
        tip_taper = math.sin(math.pi * v_t) ** 0.45
        tip_taper = max(0.22, tip_taper)
        w = float(half_w[iv])
        z = float(z_coords[iv])
        # Subtle harmonic sculptural rib modulation along height
        rib = 1.0 + 0.14 * math.cos(3.0 * math.pi * v_t)
        front_d = depth_u * tip_taper * rib
        back_d = depth_u * 0.36 * tip_taper

        # Build symmetric cross-section points around loop:
        # idx 0 = front spine (x=0, y=+front_d)
        # idx n_u//4 = +X outer sharp rim (x=+w, y=+0.10*front_d)
        # idx n_u//2 = back center (x=0, y=-back_d)
        # idx 3*n_u//4 = -X outer sharp rim (x=-w, y=+0.10*front_d)
        ring = []
        q_steps = n_u // 4
        for k in range(n_u):
            # Parameterize symmetrically so +X and -X halves mirror identically
            if k <= q_steps:
                s = k / float(q_steps)  # 0 (spine) -> 1 (+X rim, front)
                sx = 1.0
                front = True
            elif k <= 2 * q_steps:
                s = (2 * q_steps - k) / float(q_steps)  # 1 (+X rim) -> 0 (back center)
                sx = 1.0
                front = False
            elif k < 3 * q_steps:
                s = (k - 2 * q_steps) / float(q_steps)  # 0 (back center) -> <1 (-X back)
                sx = -1.0
                front = False
            else:
                s = (n_u - k) / float(q_steps)  # 1 (-X rim, front) -> 0 (spine)
                sx = -1.0
                front = True

            x = sx * w * s
            if front:
                # 3-plane sculpted relief cross-section with subtle organic camber (crisp breaks, 0 dead-flat waste):
                if s <= 0.38:
                    u_loc = s / 0.38
                    y = front_d * (1.0 - 0.42 * u_loc + 0.045 * math.sin(math.pi * u_loc))
                elif s <= 0.78:
                    u_loc = (s - 0.38) / 0.40
                    y = front_d * (0.58 - 0.36 * u_loc - 0.045 * math.sin(math.pi * u_loc))
                else:
                    u_loc = (s - 0.78) / 0.22
                    lip = 0.08 * math.sin(math.pi * min(1.0, u_loc * 1.35))
                    y = front_d * (0.22 * (1.0 - 0.75 * u_loc) + lip)
            else:
                # Sculpted arched back relief (gentle convex curve prevents flat_waste on retopo)
                y = -back_d * (0.25 + 0.75 * math.cos(0.5 * math.pi * s)) + (0.05 * front_d) * (s ** 2.2)

            # Sculptural forward arch in Y along the crest height
            arch_y = 0.32 * depth_u * math.sin(math.pi * v_t)
            ring.append(bm.verts.new((float(x), float(y + arch_y), float(z))))

        rings.append(ring)
        spine_curve.append((0.0, float(ring[0].co.y), float(ring[0].co.z)))
        rim_pos_curve.append((float(ring[q_steps].co.x), float(ring[q_steps].co.y), float(ring[q_steps].co.z)))
        rim_neg_curve.append((float(ring[3 * q_steps].co.x), float(ring[3 * q_steps].co.y), float(ring[3 * q_steps].co.z)))

    # Connect rings with 100% quads
    for iv in range(n_v - 1):
        r0, r1 = rings[iv], rings[iv + 1]
        for k in range(n_u):
            kn = (k + 1) % n_u
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))

    # Cap bottom & top ends with clean 100%-quad chord strips (zero star poles, zero n-gons)
    def _cap_ring_quads(ring_vs, flip: bool):
        seq = list(reversed(ring_vs)) if flip else list(ring_vs)
        left, right = 0, len(seq) - 1
        while right - left >= 3:
            a, b, c, d = seq[left], seq[left + 1], seq[right - 1], seq[right]
            if b == c:
                break
            try:
                bm.faces.new((a, b, c, d))
            except ValueError:
                pass
            left += 1
            right -= 1

    _cap_ring_quads(rings[0], flip=True)
    _cap_ring_quads(rings[-1], flip=False)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    for f in bm.faces:
        f.smooth = True

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()

    obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    col.objects.link(obj)

    # Store primary anatomical/ornamental ridge landmarks BEFORE plane carving
    landmarks = [
        np.asarray(spine_curve, dtype=np.float64),
        np.asarray(rim_pos_curve, dtype=np.float64),
    ]
    if symmetry:
        landmarks.append(np.asarray(rim_neg_curve, dtype=np.float64))
    store_sculpt_landmarks(obj, landmarks)

    # Carve crisp sculptural planes onto the crest
    carve_planar_facets(
        obj,
        planes_or_angle_deg=24.0,
        crispness=crispness,
        symmetry_x=symmetry,
        mark_creases=True,
        crease_angle_deg=24.0,
        unit_scale=unit_scale,
    )
    obj["sculpt_planes_kind"] = "ornamental_crest"
    obj["sculpt_relief_depth_mm"] = float(relief_depth_mm)
    return obj


def _generate_micro_chisel_height(shape: tuple[int, int], material_kind: str = "bronze", seed: int = 42) -> np.ndarray:
    """Synthesize a crisp carved stone/bronze/wood micro-surface height field in mm (pure NumPy)."""
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_stamps  # noqa: PLC0415

    h, w = int(shape[0]), int(shape[1])
    kind = str(material_kind or "bronze").strip().lower()
    if kind in ("bronze", "brass", "copper", "metal"):
        # Overlapping shallow hammered bronze dimples + fine hand-chisel directional grain
        stamp_h = rbx_stamps.height("hammered", size_mm=(80.0, 80.0), px_per_mm=max(2.0, min(w, h) / 80.0), pitch_mm=5.2, depth_mm=0.28)
        if stamp_h.shape != (h, w):
            stamp_h = PSM._resize_bilinear_2d(stamp_h, h, w, periodic=True)
        fine = PSM._tileable_fbm_noise((h, w), seed=seed + 11, octaves=((24, 24, 0.55), (64, 64, 0.45))) - 0.5
        return (0.65 * stamp_h + 0.10 * fine).astype(np.float32)
    if kind in ("stone", "basalt", "marble", "granite"):
        # Multi-scale chiseled mineral fracture + fine crystalline pitting
        macro = PSM._tileable_fbm_noise((h, w), seed=seed + 23, octaves=((8, 8, 0.50), (20, 20, 0.32), (48, 48, 0.18))) - 0.5
        micro = PSM._tileable_fbm_noise((h, w), seed=seed + 37, octaves=((36, 36, 0.55), (96, 96, 0.45))) - 0.5
        return (0.34 * macro + 0.14 * micro).astype(np.float32)
    # Wood / carved ivory: anisotropic carved fiber striations
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u = xx / float(max(w, 1))
    v = yy / float(max(h, 1))
    warp = PSM._tileable_fbm_noise((h, w), seed=seed + 53, octaves=((6, 6, 0.55), (16, 16, 0.45)))
    striations = np.sin(2.0 * math.pi * (18.0 * u + 1.8 * warp) + 0.4 * np.sin(2.0 * math.pi * 3.0 * v))
    fine = PSM._tileable_fbm_noise((h, w), seed=seed + 71, octaves=((28, 28, 0.55), (72, 72, 0.45))) - 0.5
    return (0.18 * striations + 0.09 * fine).astype(np.float32)


def bake_sculpt_micro_detail(
    high_obj,
    low_obj,
    out_dir: str,
    name: str = "sculpt_micro",
    tex: int = 1024,
    samples: int = 8,
    material_kind: str = "bronze",
    micro_strength: float = 0.42,
    unit_scale: str | float = "meters",
    mm_per_unit: float | None = None,
    seed: int = 42,
    sdf_fn=None,
    chisel_amp_mm: float = 0.35,
) -> dict:
    """Bake high-to-low normal/AO/curvature maps and composite carved micro-normal detail via RNM.

    When ``sdf_fn`` is provided, bypasses cage raycasting and bakes crisp infinite-resolution
    analytical normals, curvature, and cavity directly via ``sdf_sculpt.bake_sdf_to_low_uv``,
    then composites carved bronze/stone/wood micro-surface normals via Reoriented Normal Mapping (RNM).
    Works on Tier 0-1 CPUs in Blender 5.2+ with zero PIL dependency.
    """
    import bake_cage as BC  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415

    if low_obj is None:
        raise ValueError("bake_sculpt_micro_detail requires low_obj")
    if sdf_fn is None and high_obj is None:
        raise ValueError("bake_sculpt_micro_detail requires high_obj when sdf_fn is None")

    mm_per_u = float(_unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit, default="meters"))
    os.makedirs(out_dir, exist_ok=True)

    # Ensure low_obj has a packed UV map before baking
    if not low_obj.data.uv_layers:
        BC.unwrap_and_pack(low_obj, tex=int(tex), angle_deg=35.0, mirror_stack=False)

    cage_self_intersections = 0
    if sdf_fn is not None:
        import sdf_sculpt as SDF  # noqa: PLC0415

        bake_res = SDF.bake_sdf_to_low_uv(
            sdf_fn=sdf_fn,
            low_obj=low_obj,
            out_dir=out_dir,
            res=int(tex),
            chisel_amp_mm=float(chisel_amp_mm),
            prefix=str(name),
            unit_scale=unit_scale,
            seed=int(seed),
        )
        bake_mode = "analytical_sdf"
    else:
        cage_info = BC.build_bake_cage(low_obj, high_obj, unit_scale=unit_scale, mm_per_unit=mm_per_u)
        cage_obj = cage_info["cage_obj"]
        cage_self_intersections = int(cage_info.get("self_intersections", 0))
        try:
            bake_res = BC.bake_maps(
                high_obj,
                low_obj,
                cage_obj,
                out_dir,
                name,
                tex=int(tex),
                samples=int(samples),
                maps=("normal", "ao", "curvature"),
            )
        finally:
            # Clean up temporary bake cage object so it never pollutes scene audits or renders
            import bpy  # noqa: PLC0415

            if cage_obj is not None:
                cdata = cage_obj.data
                bpy.data.objects.remove(cage_obj, do_unlink=True)
                if cdata is not None and cdata.users == 0:
                    bpy.data.meshes.remove(cdata)
        bake_mode = "bake_cage"

    # Overlay crisp carved bronze/stone/wood micro-normal detail onto baked tangent normal via RNM
    normal_path = bake_res["paths"].get("normal")
    micro_applied = False
    if normal_path and os.path.isfile(normal_path) and float(micro_strength) > 1e-4:
        base_nrm = PSM._read_image_array(normal_path).astype(np.float32)
        if base_nrm.ndim == 3 and base_nrm.shape[2] >= 3:
            if float(base_nrm.max()) > 1.001:
                base_nrm = base_nrm[:, :, :3] / np.float32(255.0)
            else:
                base_nrm = base_nrm[:, :, :3]
            h_mm = _generate_micro_chisel_height((base_nrm.shape[0], base_nrm.shape[1]), material_kind=material_kind, seed=seed)
            mm_per_px = 120.0 / float(max(base_nrm.shape[0], 1))
            detail_nrm = PSM._height_mm_to_tangent_normal(
                h_mm,
                mm_per_px_x=mm_per_px,
                mm_per_px_y=mm_per_px,
                strength=float(micro_strength),
            )
            blended = PSM._blend_normals_rnm(base_nrm, detail_nrm)
            PSM._write_png_u8(normal_path, blended)
            micro_applied = True

    return {
        "paths": bake_res["paths"],
        "validation": bake_res["validation"],
        "material_kind": str(material_kind),
        "micro_strength": float(micro_strength),
        "micro_applied": bool(micro_applied),
        "cage_self_intersections": int(cage_self_intersections),
        "unit_scale": str(unit_scale),
        "mm_per_unit": mm_per_u,
        "bake_mode": bake_mode,
    }


__all__ = [
    "project_planar_facets_numpy",
    "carve_planar_facets",
    "sculpt_ornamental_crest",
    "get_sculpt_landmarks",
    "store_sculpt_landmarks",
    "bake_sculpt_micro_detail",
]
