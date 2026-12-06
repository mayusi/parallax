"""nav_audit.py — Triangle-accurate WedgePart/mesh raycasts, 3D R6+R15 capsule sweeps
for stairs/ramps/doorways, and per-cell Roblox performance budgeting.

Works standalone (`python kit/world/nav_audit.py <compiled_world.json>`) or imported
from `kit/world/worldcheck.py`.
"""

import base64
import json
import math
import os
import re
import sys

import numpy as np


RIG_PROFILES = {
    "r6": {"name": "r6", "radius": 1.0, "height": 5.0, "step": 1.0, "max_slope_deg": 45.0},
    "r15": {"name": "r15", "radius": 1.1, "height": 5.5, "step": 1.0, "max_slope_deg": 45.0},
}

PERF_BUDGETS = {
    "parts": 1500,
    "tris": 150000,
    "shadow_casters": 600,
    "lights": 24,
    "shadow_lights": 8,
    "draw_calls_est": 250,
}

_PRIM_TRIS = {
    "Block": 12,
    "Wedge": 8,
    "WedgePart": 8,
    "CornerWedge": 8,
    "Ball": 96,
    "Cylinder": 48,
}


def _rot_matrix(part):
    rot = part.get("rot")
    if rot is None:
        return np.eye(3, dtype=np.float64)
    return np.asarray(rot, dtype=np.float64)


def _part_pos_half(part, use_orig=False):
    if use_orig and part.get("_orig_pos") is not None and part.get("_orig_size") is not None:
        pos = np.asarray(part["_orig_pos"], dtype=np.float64)
        size = np.asarray(part["_orig_size"], dtype=np.float64)
    else:
        pos = np.asarray(part.get("pos") or [0.0, 0.0, 0.0], dtype=np.float64)
        size = np.asarray(part.get("size") or [1.0, 1.0, 1.0], dtype=np.float64)
    return pos, size / 2.0


def part_aabb(part):
    """Exact world-space (lo, hi) AABB for an oriented part."""
    if part.get("triangles") is not None:
        tris = np.asarray(part["triangles"], dtype=np.float64).reshape(-1, 3)
        if len(tris) > 0:
            return tris.min(axis=0), tris.max(axis=0)
    use_orig = bool(part.get("_mesh_file"))
    r = _rot_matrix(part)
    pos, half = _part_pos_half(part, use_orig=use_orig)
    ext = np.abs(r) @ half
    return pos - ext, pos + ext


def _is_solid(part):
    if part.get("backdrop"):
        return False
    if part.get("meshCollide"):
        return True
    if part.get("meshFile") or part.get("meshPath"):
        return bool(part.get("collide", True))
    return bool(part.get("collide", True) and not part.get("mesh"))


_MESH_FILE_CACHE = {}


def _normalize_mesh_dirs(mesh_dirs):
    if mesh_dirs is None:
        return []
    if isinstance(mesh_dirs, str):
        return [mesh_dirs] if mesh_dirs else []
    return [d for d in mesh_dirs if isinstance(d, str) and d]


def resolve_mesh_path(part, mesh_dirs=None):
    """Resolve a part's meshFile / meshPath / _mesh_file / mesh reference to an existing .mesh.json file."""
    refs = []
    for key in ("meshFile", "meshPath", "_mesh_file", "mesh"):
        val = part.get(key)
        if isinstance(val, str) and val.strip():
            refs.append(val.strip())
    if not refs:
        return None

    dirs = _normalize_mesh_dirs(mesh_dirs)
    default_dir = os.path.join("build", "worldmeshes")
    if os.path.isdir(default_dir) and default_dir not in dirs:
        dirs.append(default_dir)

    for ref in refs:
        cands = [ref]
        if not ref.lower().endswith(".mesh.json"):
            cands.append(f"{ref}.mesh.json")
        for c in cands:
            if os.path.isfile(c):
                return os.path.abspath(c)
        base = os.path.basename(ref)
        for d in dirs:
            for rel in (ref, f"{ref}.mesh.json", base, f"{base}.mesh.json"):
                if not rel.lower().endswith(".mesh.json") and not os.path.isfile(os.path.join(d, rel)):
                    continue
                cand = os.path.join(d, rel)
                if os.path.isfile(cand):
                    return os.path.abspath(cand)
    return None


def _parse_indexed_triangles(verts, indices):
    v = np.asarray(verts, dtype=np.float64)
    if v.ndim != 2 or v.shape[1] != 3 or len(v) == 0:
        return None
    if not indices:
        return None
    # Detect flat index list [i0, i1, i2, ...] vs nested [[i0, i1, i2], ...] (including quads/ngons)
    if isinstance(indices[0], (int, np.integer)):
        flat = [int(i) for i in indices]
        tri_idx = [flat[k:k + 3] for k in range(0, len(flat) - 2, 3)]
    else:
        tri_idx = []
        for face in indices:
            if not isinstance(face, (list, tuple)) or len(face) < 3:
                continue
            if isinstance(face[0], (list, tuple)):
                # Already raw triangle vertices [[[x,y,z], [x,y,z], [x,y,z]], ...]
                return np.asarray(indices, dtype=np.float64).reshape(-1, 3, 3)
            f0 = int(face[0])
            for k in range(1, len(face) - 1):
                tri_idx.append((f0, int(face[k]), int(face[k + 1])))
    if not tri_idx:
        return None
    idx_arr = np.asarray(tri_idx, dtype=np.int64)
    if idx_arr.min() < 0 or idx_arr.max() >= len(v):
        return None
    return v[idx_arr]


def load_mesh_json_triangles(path):
    """Load triangles from a `.mesh.json` file and normalize them into [-0.5, 0.5]^3 local space.

    Supports:
      - `verts` + `tris` (indexed or raw triangle lists)
      - `vertices` + `faces` (triangles or polygons fan-triangulated)
      - `triangles` (explicit `(M, 3, 3)` vertex array)
      - `position` (base64 little-endian float32 triangle soup from Blender exporters)

    Returns normalized `(M, 3, 3)` float64 array, or `None` if unreadable/empty.
    """
    if not path or not os.path.isfile(path):
        return None
    abs_path = os.path.abspath(path)
    try:
        st = os.stat(abs_path)
        cache_key = (abs_path, st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    if cache_key in _MESH_FILE_CACHE:
        return _MESH_FILE_CACHE[cache_key]

    tris = None
    try:
        with open(abs_path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            data = {}

        if isinstance(data.get("triangles"), list) and data["triangles"]:
            tris = np.asarray(data["triangles"], dtype=np.float64).reshape(-1, 3, 3)
        elif data.get("verts") is not None and data.get("tris") is not None and isinstance(data["tris"], list):
            tris = _parse_indexed_triangles(data["verts"], data["tris"])
        elif data.get("vertices") is not None and data.get("faces") is not None and isinstance(data["faces"], list):
            tris = _parse_indexed_triangles(data["vertices"], data["faces"])
        elif data.get("vertices") is not None and data.get("tris") is not None and isinstance(data["tris"], list):
            tris = _parse_indexed_triangles(data["vertices"], data["tris"])
        elif data.get("verts") is not None and data.get("faces") is not None and isinstance(data["faces"], list):
            tris = _parse_indexed_triangles(data["verts"], data["faces"])
        elif isinstance(data.get("position"), str) and data["position"]:
            raw = np.frombuffer(base64.b64decode(data["position"]), dtype="<f4").astype(np.float64)
            n_tris = len(raw) // 9
            if n_tris > 0:
                tris = raw[: n_tris * 9].reshape(n_tris, 3, 3)

        if tris is not None and len(tris) > 0:
            pts = tris.reshape(-1, 3)
            if (isinstance(data.get("min"), list) and len(data["min"]) == 3
                    and isinstance(data.get("max"), list) and len(data["max"]) == 3):
                lo = np.asarray(data["min"], dtype=np.float64)
                hi = np.asarray(data["max"], dtype=np.float64)
            else:
                lo = pts.min(axis=0)
                hi = pts.max(axis=0)
            center = (lo + hi) * 0.5
            span = hi - lo
            norm = np.zeros_like(pts)
            for ax in range(3):
                if span[ax] > 1e-6:
                    norm[:, ax] = (pts[:, ax] - center[ax]) / span[ax]
            tris = norm.reshape(-1, 3, 3)
        else:
            tris = None
    except (OSError, ValueError, KeyError, TypeError):
        tris = None

    _MESH_FILE_CACHE[cache_key] = tris
    return tris


def mesh_triangles(part, mesh_dirs=None):
    """Load and transform `.mesh.json` triangles into world space using part pos/size/rot, or None."""
    path = resolve_mesh_path(part, mesh_dirs=mesh_dirs)
    if not path:
        return None
    norm = load_mesh_json_triangles(path)
    if norm is None or len(norm) == 0:
        return None
    use_orig = part.get("_orig_pos") is not None and part.get("_orig_size") is not None
    pos, half = _part_pos_half(part, use_orig=use_orig)
    size = half * 2.0
    r = _rot_matrix(part)
    scaled = norm.reshape(-1, 3) * size
    world = scaled @ r.T + pos
    return world.reshape(-1, 3, 3)


def wedge_triangles(part):
    """Return exact (8, 3, 3) world-space outward-wound triangles for a Roblox WedgePart.

    Roblox WedgePart convention: full height at +Z, sloping down to the front edge at -Z.
    """
    pos, (hx, hy, hz) = _part_pos_half(part)
    r = _rot_matrix(part)

    blf = np.array([-hx, -hy, -hz], dtype=np.float64)
    brf = np.array([hx, -hy, -hz], dtype=np.float64)
    blb = np.array([-hx, -hy, hz], dtype=np.float64)
    brb = np.array([hx, -hy, hz], dtype=np.float64)
    tlb = np.array([-hx, hy, hz], dtype=np.float64)
    trb = np.array([hx, hy, hz], dtype=np.float64)

    local_tris = np.array([
        [blf, brf, brb],  # bottom (-Y)
        [blf, brb, blb],  # bottom (-Y)
        [blb, brb, trb],  # back (+Z)
        [blb, trb, tlb],  # back (+Z)
        [blf, blb, tlb],  # left (-X)
        [brf, trb, brb],  # right (+X)
        [blf, tlb, trb],  # ramp slope (+Y, -Z)
        [blf, trb, brf],  # ramp slope (+Y, -Z)
    ], dtype=np.float64)
    return (local_tris.reshape(-1, 3) @ r.T + pos).reshape(8, 3, 3)


def box_triangles(part):
    """Return exact (12, 3, 3) world-space outward-wound triangles for a Block part."""
    pos, (hx, hy, hz) = _part_pos_half(part)
    r = _rot_matrix(part)

    c000 = np.array([-hx, -hy, -hz], dtype=np.float64)
    c100 = np.array([hx, -hy, -hz], dtype=np.float64)
    c010 = np.array([-hx, hy, -hz], dtype=np.float64)
    c110 = np.array([hx, hy, -hz], dtype=np.float64)
    c001 = np.array([-hx, -hy, hz], dtype=np.float64)
    c101 = np.array([hx, -hy, hz], dtype=np.float64)
    c011 = np.array([-hx, hy, hz], dtype=np.float64)
    c111 = np.array([hx, hy, hz], dtype=np.float64)

    local_tris = np.array([
        [c000, c010, c110], [c000, c110, c100],  # -Z front
        [c001, c101, c111], [c001, c111, c011],  # +Z back
        [c000, c100, c101], [c000, c101, c001],  # -Y bottom
        [c010, c011, c111], [c010, c111, c110],  # +Y top
        [c000, c001, c011], [c000, c011, c010],  # -X left
        [c100, c110, c111], [c100, c111, c101],  # +X right
    ], dtype=np.float64)
    return (local_tris.reshape(-1, 3) @ r.T + pos).reshape(12, 3, 3)


def part_triangles(part, mesh_dirs=None):
    """Return world-space (M, 3, 3) triangles for a part (custom tris, .mesh.json, WedgePart, or Block)."""
    if part.get("triangles") is not None:
        return np.asarray(part["triangles"], dtype=np.float64).reshape(-1, 3, 3)
    if part.get("meshFile") or part.get("meshPath") or part.get("_mesh_file") or part.get("mesh"):
        mtris = mesh_triangles(part, mesh_dirs=mesh_dirs)
        if mtris is not None and len(mtris) > 0:
            return mtris
    if part.get("class") == "WedgePart" or part.get("shape") == "Wedge":
        return wedge_triangles(part)
    return box_triangles(part)


def wedge_slope_normal(part):
    """Return world-space outward unit normal of a WedgePart's sloped ramp face."""
    r = _rot_matrix(part)
    _, (_, hy, hz) = _part_pos_half(part)
    local_n = np.array([0.0, 2.0 * hz, -2.0 * hy], dtype=np.float64)
    wn = r @ local_n
    ln = float(np.linalg.norm(wn))
    return wn / max(ln, 1e-12)


def ray_triangles_hit(origin, direction, max_dist, triangles, double_sided=True):
    """Vectorized Moller-Trumbore ray-triangle intersection.

    Returns (hit_bool, hit_dist, hit_normal).
    """
    tris = np.asarray(triangles, dtype=np.float64)
    if len(tris) == 0:
        return False, None, None
    orig = np.asarray(origin, dtype=np.float64)
    dvec = np.asarray(direction, dtype=np.float64)
    dlen = float(np.linalg.norm(dvec))
    if dlen <= 1e-12:
        return False, None, None
    d = dvec / dlen

    v0 = tris[:, 0]
    e1 = tris[:, 1] - v0
    e2 = tris[:, 2] - v0
    pvec = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, pvec)

    eps = 1e-9
    valid = (np.abs(det) > eps) if double_sided else (det > eps)
    if not np.any(valid):
        return False, None, None

    det_v = det[valid]
    inv_det = 1.0 / det_v
    tvec = orig - v0[valid]
    u = np.einsum("ij,ij->i", tvec, pvec[valid]) * inv_det
    mask = (u >= -1e-6) & (u <= 1.0 + 1e-6)
    if not np.any(mask):
        return False, None, None

    e1_m, e2_m = e1[valid][mask], e2[valid][mask]
    qvec = np.cross(tvec[mask], e1_m)
    v = np.einsum("j,ij->i", d, qvec) * inv_det[mask]
    u_m = u[mask]
    mask2 = (v >= -1e-6) & (u_m + v <= 1.0 + 1e-6)
    if not np.any(mask2):
        return False, None, None

    t = np.einsum("ij,ij->i", e2_m[mask2], qvec[mask2]) * inv_det[mask][mask2]
    mask3 = (t > 1e-6) & (t <= float(max_dist) + 1e-6)
    if not np.any(mask3):
        return False, None, None

    idx = int(np.argmin(t[mask3]))
    hit_dist = float(t[mask3][idx])
    ne1 = e1_m[mask2][mask3][idx]
    ne2 = e2_m[mask2][mask3][idx]
    n = np.cross(ne1, ne2)
    nlen = float(np.linalg.norm(n))
    n = n / max(nlen, 1e-12)
    return True, hit_dist, n


def _ray_aabb_intersect(orig, inv_dir, max_dist, lo, hi):
    t1 = (lo - orig) * inv_dir
    t2 = (hi - orig) * inv_dir
    tmin = np.maximum.reduce(np.minimum(t1, t2), axis=-1)
    tmax = np.minimum.reduce(np.maximum(t1, t2), axis=-1)
    return (tmax >= np.maximum(tmin, 0.0)) & (tmin <= max_dist)


def _ray_ball_hit(orig, d, max_dist, part):
    pos, half = _part_pos_half(part)
    rad = float(min(half))
    oc = orig - pos
    b = float(np.dot(oc, d))
    c = float(np.dot(oc, oc)) - rad * rad
    disc = b * b - c
    if disc < 0.0:
        return False, None, None
    sq = math.sqrt(disc)
    for t in (-b - sq, -b + sq):
        if 1e-6 < t <= max_dist:
            hp = orig + d * t
            n = hp - pos
            return True, t, n / max(float(np.linalg.norm(n)), 1e-12)
    return False, None, None


def raycast_parts(parts, origin, direction, max_dist, include_non_solid=False, lo_arr=None, hi_arr=None, mesh_dirs=None):
    """Raycast against parts using exact .mesh.json/WedgePart/Block triangles and sphere/AABB broadphase.

    Returns dict `{hit, dist, normal, point, part}` or `{hit: False}`.
    """
    solids = parts if include_non_solid else [p for p in parts if _is_solid(p)]
    if not solids:
        return {"hit": False, "dist": None, "normal": None, "point": None, "part": None}

    orig = np.asarray(origin, dtype=np.float64)
    dvec = np.asarray(direction, dtype=np.float64)
    dlen = float(np.linalg.norm(dvec))
    if dlen <= 1e-12:
        return {"hit": False, "dist": None, "normal": None, "point": None, "part": None}
    d = dvec / dlen
    inv_d = np.divide(1.0, d, out=np.full_like(d, 1e12), where=np.abs(d) > 1e-12)

    if lo_arr is None or hi_arr is None:
        los, his = zip(*(part_aabb(p) for p in solids))
        lo_arr = np.asarray(los, dtype=np.float64)
        hi_arr = np.asarray(his, dtype=np.float64)
    cand_idx = np.nonzero(_ray_aabb_intersect(orig, inv_d, float(max_dist), lo_arr, hi_arr))[0]

    best_dist = float(max_dist) + 1e-6
    best_n = None
    best_part = None
    for idx in cand_idx:
        p = solids[int(idx)]
        if (p.get("shape") == "Ball" and p.get("triangles") is None
                and not (p.get("meshFile") or p.get("meshPath") or p.get("_mesh_file") or p.get("mesh"))):
            hit, dist, n = _ray_ball_hit(orig, d, min(best_dist, float(max_dist)), p)
        else:
            tris = p.get("_tris")
            if tris is None:
                tris = part_triangles(p, mesh_dirs=mesh_dirs)
                p["_tris"] = tris
            hit, dist, n = ray_triangles_hit(orig, d, min(best_dist, float(max_dist)), tris)
        if hit and dist is not None and dist < best_dist:
            best_dist = dist
            best_n = n
            best_part = p

    if best_part is None:
        return {"hit": False, "dist": None, "normal": None, "point": None, "part": None}
    return {
        "hit": True,
        "dist": best_dist,
        "normal": best_n.tolist(),
        "point": (orig + d * best_dist).tolist(),
        "part": best_part,
    }


def los_exact(parts, origins, targets, mesh_dirs=None, lo_arr=None, hi_arr=None):
    """Exact segment line-of-sight visibility mask between origins and targets.

    Supports single (3,) vectors or (N, 3) arrays.
    """
    orig_arr = np.asarray(origins, dtype=np.float64)
    targ_arr = np.asarray(targets, dtype=np.float64)
    single = orig_arr.ndim == 1 and targ_arr.ndim == 1
    if orig_arr.ndim == 1:
        orig_arr = orig_arr[None, :]
    if targ_arr.ndim == 1:
        targ_arr = targ_arr[None, :]
    n = max(len(orig_arr), len(targ_arr))
    if n == 0:
        return np.zeros(0, dtype=bool)
    if len(orig_arr) == 1 and n > 1:
        orig_arr = np.repeat(orig_arr, n, axis=0)
    if len(targ_arr) == 1 and n > 1:
        targ_arr = np.repeat(targ_arr, n, axis=0)

    solids = [p for p in parts if _is_solid(p)]
    if not solids:
        out = np.ones(n, dtype=bool)
        return bool(out[0]) if single else out

    if lo_arr is None or hi_arr is None or len(lo_arr) != len(solids):
        los, his = zip(*(part_aabb(p) for p in solids))
        lo_arr = np.asarray(los, dtype=np.float64)
        hi_arr = np.asarray(his, dtype=np.float64)

    out = np.ones(n, dtype=bool)
    for i in range(n):
        delta = targ_arr[i] - orig_arr[i]
        dist = float(np.linalg.norm(delta))
        if dist <= 1e-6:
            continue
        # Trim tiny endpoint epsilon so rays starting flush on eyes/surfaces stay unoccluded
        res = raycast_parts(
            solids,
            orig_arr[i],
            delta,
            max(dist - 1e-3, 1e-5),
            include_non_solid=True,
            lo_arr=lo_arr,
            hi_arr=hi_arr,
            mesh_dirs=mesh_dirs,
        )
        if res["hit"]:
            out[i] = False
    return bool(out[0]) if single else out


def _point_segment_dist2(p, a, b):
    ab = b - a
    den = float(np.dot(ab, ab))
    if den <= 1e-12:
        d = p - a
        return float(np.dot(d, d))
    t = max(0.0, min(1.0, float(np.dot(p - a, ab)) / den))
    proj = a + ab * t
    d = p - proj
    return float(np.dot(d, d))


def _seg_seg_dist2(p1, q1, p2, q2):
    d1 = q1 - p1
    d2 = q2 - p2
    r = p1 - p2
    a = float(np.dot(d1, d1))
    e = float(np.dot(d2, d2))
    f = float(np.dot(d2, r))
    if a <= 1e-12 and e <= 1e-12:
        return float(np.dot(r, r))
    if a <= 1e-12:
        s = 0.0
        t = max(0.0, min(1.0, f / e))
    else:
        c = float(np.dot(d1, r))
        if e <= 1e-12:
            t = 0.0
            s = max(0.0, min(1.0, -c / a))
        else:
            b = float(np.dot(d1, d2))
            denom = a * e - b * b
            if denom != 0.0:
                s = max(0.0, min(1.0, (b * f - c * e) / denom))
            else:
                s = 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = max(0.0, min(1.0, -c / a))
            elif t > 1.0:
                t = 1.0
                s = max(0.0, min(1.0, (b - c) / a))
    diff = (p1 + d1 * s) - (p2 + d2 * t)
    return float(np.dot(diff, diff))


def _point_triangle_dist2(p, tri):
    """Exact squared distance from point p (3,) to triangle tri (3, 3)."""
    a, b, c = tri[0], tri[1], tri[2]
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = float(np.dot(ab, ap)), float(np.dot(ac, ap))
    if d1 <= 0.0 and d2 <= 0.0:
        d = p - a
        return float(np.dot(d, d))
    bp = p - b
    d3, d4 = float(np.dot(ab, bp)), float(np.dot(ac, bp))
    if d3 >= 0.0 and d4 <= d3:
        d = p - b
        return float(np.dot(d, d))
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / max(d1 - d3, 1e-12)
        proj = a + v * ab
        d = p - proj
        return float(np.dot(d, d))
    cp = p - c
    d5, d6 = float(np.dot(ab, cp)), float(np.dot(ac, cp))
    if d6 >= 0.0 and d5 <= d6:
        d = p - c
        return float(np.dot(d, d))
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / max(d2 - d6, 1e-12)
        proj = a + w * ac
        d = p - proj
        return float(np.dot(d, d))
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / max((d4 - d3) + (d5 - d6), 1e-12)
        proj = b + w * (c - b)
        d = p - proj
        return float(np.dot(d, d))
    denom = 1.0 / max(va + vb + vc, 1e-12)
    v = vb * denom
    w = vc * denom
    proj = a + ab * v + ac * w
    d = p - proj
    return float(np.dot(d, d))


def _segment_intersects_triangle(sa, sb, tri):
    seg = sb - sa
    slen = float(np.linalg.norm(seg))
    if slen <= 1e-12:
        return False
    hit, dist, _ = ray_triangles_hit(sa, seg / slen, slen, tri[None, :, :], double_sided=True)
    return bool(hit and dist is not None and dist <= slen + 1e-6)


def _segment_to_triangles_min_dist(seg_a, seg_b, tris, cull_radius=None):
    """Exact minimum 3D Euclidean distance from line segment [seg_a, seg_b] to triangle array."""
    sa = np.asarray(seg_a, dtype=np.float64)
    sb = np.asarray(seg_b, dtype=np.float64)
    if len(tris) == 0:
        return float("inf")
    if cull_radius is not None and len(tris) > 16:
        pad = float(cull_radius) + 1e-6
        seg_lo = np.minimum(sa, sb) - pad
        seg_hi = np.maximum(sa, sb) + pad
        t_lo = tris.min(axis=1)
        t_hi = tris.max(axis=1)
        near = np.all((t_hi >= seg_lo) & (t_lo <= seg_hi), axis=1)
        if not np.any(near):
            return float("inf")
        tris = tris[near]
    best2 = float("inf")
    for tri in tris:
        if _segment_intersects_triangle(sa, sb, tri):
            return 0.0
        best2 = min(best2, _point_triangle_dist2(sa, tri), _point_triangle_dist2(sb, tri))
        for e0, e1 in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            best2 = min(best2, _seg_seg_dist2(sa, sb, e0, e1))
    return math.sqrt(max(0.0, best2))


def capsule_hits_parts(foot_pos, rig, solids, lo_cache=None, hi_cache=None, radius_pad=-0.02, floor_margin=0.45, mesh_dirs=None):
    """Check whether a standing vertical 3D rig capsule at foot_pos intersects solid obstacles.

    Checks the body/head segment `[y_foot + radius + floor_margin, y_foot + height - radius]`
    so legal step treads and ground contacts under foot clearance don't false-trigger while
    low lintels, jambs, walls, and overhanging ceilings catch exact 3D overlaps.
    """
    radius = float(rig["radius"])
    height = float(rig["height"])
    fx, fy, fz = float(foot_pos[0]), float(foot_pos[1]), float(foot_pos[2])

    # Medial torso/head segment keeps bottom clearance for steps <= floor_margin + step_skim
    bot_y = fy + min(radius + floor_margin, height * 0.5)
    top_y = max(fy + height - radius, bot_y + 0.05)
    seg_a = np.array([fx, bot_y, fz], dtype=np.float64)
    seg_b = np.array([fx, top_y, fz], dtype=np.float64)
    r_test = max(0.05, radius + radius_pad)

    q_lo = np.array([fx - r_test, bot_y - radius, fz - r_test], dtype=np.float64)
    q_hi = np.array([fx + r_test, fy + height - 0.02, fz + r_test], dtype=np.float64)

    hits = []
    for idx, p in enumerate(solids):
        if lo_cache is not None and hi_cache is not None:
            plo, phi = lo_cache[idx], hi_cache[idx]
        else:
            plo, phi = part_aabb(p)
        # Strict interior overlap with capsule bounding box
        if np.any(phi <= q_lo) or np.any(plo >= q_hi):
            continue
        tris = p.get("_tris")
        if tris is None:
            tris = part_triangles(p, mesh_dirs=mesh_dirs)
            p["_tris"] = tris
        dist = _segment_to_triangles_min_dist(seg_a, seg_b, tris, cull_radius=r_test)
        if dist < r_test:
            hits.append({
                "part": p.get("name") or "Part",
                "pos": [round(float(v), 2) for v in (p.get("pos") or [0, 0, 0])],
                "clearance": round(dist - radius, 3),
            })
    return hits


def sweep_capsule_path(waypoints, rig, solids, step_dist=0.5, floor_margin=0.45, check_steps=True, mesh_dirs=None):
    """Sweep a 3D vertical capsule for `rig` along `waypoints`.

    Checks step rises / continuous slope limits plus 3D capsule collision against solids.
    Returns `{passed, rig, max_slope_deg, max_step_rise, failures}`.
    """
    if isinstance(rig, str):
        rig = RIG_PROFILES[rig]
    pts = [np.asarray(w, dtype=np.float64) for w in waypoints]
    if not pts:
        return {"passed": True, "rig": rig["name"], "max_slope_deg": 0.0, "max_step_rise": 0.0, "failures": []}

    solid_list = [p for p in solids if _is_solid(p)]
    los, his = (zip(*(part_aabb(p) for p in solid_list)) if solid_list else ([], []))
    lo_arr = np.asarray(los, dtype=np.float64) if solid_list else None
    hi_arr = np.asarray(his, dtype=np.float64) if solid_list else None

    failures = []
    max_slope = 0.0
    max_rise = 0.0

    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        dy = float(b[1] - a[1])
        dh = math.hypot(float(b[0] - a[0]), float(b[2] - a[2]))
        seg_len = float(np.linalg.norm(b - a))
        if dy > 0.0:
            max_rise = max(max_rise, dy)
            slope_deg = math.degrees(math.atan2(dy, max(dh, 1e-9)))
            max_slope = max(max_slope, slope_deg)
            if check_steps and dy > float(rig["step"]) + 1e-4 and slope_deg > float(rig["max_slope_deg"]) + 0.5:
                failures.append({
                    "kind": "steep_or_step",
                    "at": [round(float(v), 2) for v in b],
                    "rise": round(dy, 3),
                    "slope_deg": round(slope_deg, 2),
                    "reason": f"rise {dy:.2f} > step {rig['step']} and slope {slope_deg:.1f} deg > {rig['max_slope_deg']} deg",
                })
        n_samples = max(1, int(math.ceil(seg_len / max(float(step_dist), 0.1))))
        for k in range(n_samples + 1):
            if i > 0 and k == 0:
                continue
            t = k / n_samples
            pos = a + (b - a) * t
            local_margin = floor_margin
            if check_steps and 0.0 < dy <= float(rig["step"]) + 1e-4:
                # Stepping onto a climbable tread/curb raises foot clearance up to target tread top
                local_margin = max(floor_margin, (float(b[1]) - float(pos[1])) + 0.08)
            hits = capsule_hits_parts(
                pos, rig, solid_list, lo_arr, hi_arr, floor_margin=local_margin, mesh_dirs=mesh_dirs
            )
            if hits:
                failures.append({
                    "kind": "blocked",
                    "at": [round(float(v), 2) for v in pos],
                    "hit": hits[0]["part"],
                    "reason": f"{rig['name']} capsule collides with {hits[0]['part']} at ({pos[0]:.1f}, {pos[1]:.1f}, {pos[2]:.1f})",
                })
                break

    return {
        "passed": len(failures) == 0,
        "rig": rig["name"],
        "max_slope_deg": round(max_slope, 2),
        "max_step_rise": round(max_rise, 3),
        "failures": failures,
    }


def _extract_stair_flights(w):
    """Group nearby solid Step parts into walkable stair flights."""
    steps = [
        p for p in w.get("parts") or []
        if _is_solid(p) and (str(p.get("name") or "").lower() == "step" or "stairstep" in str(p.get("name") or "").lower())
    ]
    if len(steps) < 2:
        return []
    used = [False] * len(steps)
    flights = []
    for i, s0 in enumerate(steps):
        if used[i]:
            continue
        used[i] = True
        cluster = [s0]
        queue = [s0]
        while queue:
            cur = queue.pop()
            cp = np.asarray(cur["pos"], dtype=np.float64)
            for j, cand in enumerate(steps):
                if used[j]:
                    continue
                qp = np.asarray(cand["pos"], dtype=np.float64)
                if math.hypot(cp[0] - qp[0], cp[2] - qp[2]) <= 12.0 and abs(cp[1] - qp[1]) <= 6.0:
                    used[j] = True
                    cluster.append(cand)
                    queue.append(cand)
        if len(cluster) >= 2:
            # Top center of each step tread: pos.y + size.y/2
            treads = []
            for p in cluster:
                pos = p["pos"]
                sz = p["size"]
                treads.append(np.array([float(pos[0]), float(pos[1]) + float(sz[1]) / 2.0, float(pos[2])], dtype=np.float64))
            treads.sort(key=lambda t: t[1])
            flights.append(("stairs", treads, set(id(p) for p in cluster)))
    return flights


def _extract_wedge_ramps(w):
    """Extract traversable WedgePart ramps and compute centerline waypoints up their slope."""
    ramps = []
    for p in w.get("parts") or []:
        if not _is_solid(p):
            continue
        if p.get("class") != "WedgePart" and p.get("shape") != "Wedge":
            continue
        pos, (hx, hy, hz) = _part_pos_half(p)
        if hx * 2.0 < 1.5 or hz * 2.0 < 1.5:
            continue
        wn = wedge_slope_normal(p)
        if wn[1] <= 0.15:
            continue  # upside-down or vertical decorative wedge
        r = _rot_matrix(p)
        bot = pos + r @ np.array([0.0, -hy, -hz], dtype=np.float64)
        top = pos + r @ np.array([0.0, hy, hz], dtype=np.float64)
        mid = 0.5 * (bot + top)
        slope_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(wn[1])))))
        ramps.append((p.get("name") or "WedgeRamp", [bot, mid, top], slope_deg, {id(p)}))
    return ramps


_NON_WALL_WORDS = frozenset({
    "step", "stair", "stairstep", "floor", "roof", "slab", "ceiling", "road", "path", "street",
    "table", "chair", "bench", "stool", "shelf", "bookshelf", "bookcase", "cabinet", "wardrobe",
    "crate", "barrel", "chest", "bed", "counter", "bar", "lamp", "lamppost", "lantern", "pole",
    "post", "tree", "trunk", "canopy", "needles", "rock", "boulder", "spire", "spawn", "sign",
    "signpost", "stall", "cart", "fountain", "statue", "plinth", "pedestal", "bollard", "banner",
    "rug", "carpet", "hearth", "fireplace", "anvil", "forge", "well", "pump", "brazier", "ramp",
})

_WALL_HINT_WORDS = frozenset({
    "wall", "jamb", "door", "frame", "gate", "portal", "arch", "facade", "partition", "pillar",
    "column", "pier", "entry", "entrance", "doorway",
})


def _part_name_tokens(name):
    s = str(name or "")
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", s)
    return {w.lower() for w in words} | {re.sub(r"[^a-z]", "", s.lower())}


def _wall_candidate_info(part, min_wall_height=4.5, max_wall_thickness=4.5):
    """Extract horizontal orientation/extent info if `part` is an upright solid wall/jamb segment."""
    if not _is_solid(part):
        return None
    if part.get("class") == "WedgePart" or (part.get("shape") or "Block") != "Block":
        return None
    if part.get("spawn"):
        return None
    tokens = _part_name_tokens(part.get("name"))
    if tokens & _NON_WALL_WORDS and not (tokens & _WALL_HINT_WORDS):
        return None
    r = _rot_matrix(part)
    if abs(float(r[1, 1])) < 0.98:
        return None
    pos, half = _part_pos_half(part)
    hx, hy, hz = float(half[0]), float(half[1]), float(half[2])
    h = 2.0 * hy
    sx, sz = 2.0 * hx, 2.0 * hz
    if h < float(min_wall_height):
        return None
    thick = min(sx, sz)
    length = max(sx, sz)
    if thick > float(max_wall_thickness) or length < 0.4:
        return None
    ax_x = np.array([float(r[0, 0]), float(r[2, 0])], dtype=np.float64)
    ax_z = np.array([float(r[0, 2]), float(r[2, 2])], dtype=np.float64)
    ax_x /= max(float(np.linalg.norm(ax_x)), 1e-12)
    ax_z /= max(float(np.linalg.norm(ax_z)), 1e-12)

    axes = []
    if sx > sz * 1.05:
        axes.append((ax_x, ax_z, hx, hz, False))
    elif sz > sx * 1.05:
        axes.append((ax_z, ax_x, hz, hx, False))
    else:
        # Nearly square pillar/jamb: allow pairing along either horizontal local axis
        is_hinted = bool(tokens & _WALL_HINT_WORDS)
        axes.append((ax_x, ax_z, hx, hz, not is_hinted))
        axes.append((ax_z, ax_x, hz, hx, not is_hinted))

    return {
        "part": part,
        "name": part.get("name") or "Wall",
        "pos": pos,
        "xz": np.array([float(pos[0]), float(pos[2])], dtype=np.float64),
        "y0": float(pos[1] - hy),
        "y1": float(pos[1] + hy),
        "axes": axes,
    }


def detect_doorways(parts, min_gap=2.0, max_gap=10.0, min_wall_height=4.5, max_wall_thickness=4.5):
    """Automatically detect doorway jamb pairs from parallel/collinear solid wall segments.

    Inspects pairs of upright collinear wall segments separated by a clear horizontal gap in
    `[min_gap, max_gap]` studs (with floor-level walkthrough clear of window sills/infill walls)
    and detects any overhead lintel spanning the opening.

    Returns list of dicts `{name, jambs, center, from, to, width, height, lintel, axis, normal, auto}`.
    """
    solids = [p for p in (parts or []) if _is_solid(p)]
    if len(solids) < 2:
        return []

    solid_boxes = [part_aabb(p) for p in solids]
    candidates = []
    for idx, p in enumerate(solids):
        info = _wall_candidate_info(p, min_wall_height=min_wall_height, max_wall_thickness=max_wall_thickness)
        if info is not None:
            info["solid_idx"] = idx
            candidates.append(info)
    if len(candidates) < 2:
        return []

    # Flatten per-axis wall segments for clean collinear pairing
    segs = []
    for c in candidates:
        for u, n, hl, ht, needs_lintel in c["axes"]:
            # Canonicalize axis direction so +u has consistent sign
            if u[0] < -1e-6 or (abs(u[0]) <= 1e-6 and u[1] < 0.0):
                u = -u
            n_vec = np.array([-u[1], u[0]], dtype=np.float64)
            segs.append({
                "cand": c,
                "u": u,
                "n": n_vec,
                "hl": hl,
                "ht": ht,
                "needs_lintel": needs_lintel,
            })

    detected = []
    seen_centers = []
    n_segs = len(segs)
    for i in range(n_segs):
        sa = segs[i]
        ca = sa["cand"]
        for j in range(i + 1, n_segs):
            sb = segs[j]
            cb = sb["cand"]
            if ca["solid_idx"] == cb["solid_idx"]:
                continue
            # Parallel wall axes
            if abs(float(np.dot(sa["u"], sb["u"]))) < 0.985:
                continue
            # Similar floor base and substantial vertical overlap
            if abs(ca["y0"] - cb["y0"]) > 1.5:
                continue
            y0 = max(ca["y0"], cb["y0"])
            y_top = min(ca["y1"], cb["y1"])
            if y_top - y0 < max(3.5, float(min_wall_height) - 0.5):
                continue

            u = sa["u"]
            n_vec = sa["n"]
            delta_xz = cb["xz"] - ca["xz"]
            perp = abs(float(np.dot(delta_xz, n_vec)))
            max_ht = max(sa["ht"], sb["ht"])
            # Collinear wall plane: centerlines within wall thickness band
            if perp > max_ht + 0.5:
                continue

            # Project extents along u to find exact clear horizontal gap between facing jamb ends
            pa_u = float(np.dot(ca["xz"], u))
            pb_u = float(np.dot(cb["xz"], u))
            a0, a1 = pa_u - sa["hl"], pa_u + sa["hl"]
            b0, b1 = pb_u - sb["hl"], pb_u + sb["hl"]
            if a1 <= b0:
                gap = b0 - a1
                mid_u = 0.5 * (a1 + b0)
            elif b1 <= a0:
                gap = a0 - b1
                mid_u = 0.5 * (b1 + a0)
            else:
                continue  # Overlapping along u, not separated by a gap

            if gap < float(min_gap) - 1e-6 or gap > float(max_gap) + 1e-6:
                continue

            # Centerline point of the opening on the shared wall plane
            mid_n = 0.5 * (float(np.dot(ca["xz"], n_vec)) + float(np.dot(cb["xz"], n_vec)))
            center_xz = u * mid_u + n_vec * mid_n
            cx, cz = float(center_xz[0]), float(center_xz[1])

            # Check other solids inside the opening gap:
            # - A solid filling the lower body band [y0 + 0.4, y0 + 2.5] means it's a window sill or
            #   an intermediate wall segment (not a walkable doorway opening).
            # - A solid strictly above [y0 + 2.5] spanning the opening is an overhead lintel/header.
            blocked_low = False
            lintel_y = None
            lintel_name = None
            gap_half_u = max(0.25, gap * 0.5 - 0.15)
            wall_half_n = max_ht + 0.35

            for s_idx, sp in enumerate(solids):
                if s_idx == ca["solid_idx"] or s_idx == cb["solid_idx"]:
                    continue
                plo, phi = solid_boxes[s_idx]
                if phi[1] <= y0 + 0.35:
                    continue  # Floor/threshold below walking band
                if plo[1] > max(ca["y1"], cb["y1"]) + 2.0:
                    continue  # Far above wall top
                # Quick XZ distance check before local wall-frame projection
                sp_pos, sp_half = _part_pos_half(sp)
                sp_r = _rot_matrix(sp)
                sp_xz = np.array([float(sp_pos[0]), float(sp_pos[2])], dtype=np.float64)
                rel = sp_xz - center_xz
                # Projected half-extents of sp along u and n_vec
                u3 = np.array([u[0], 0.0, u[1]], dtype=np.float64)
                n3 = np.array([n_vec[0], 0.0, n_vec[1]], dtype=np.float64)
                ext_u = float(np.abs(u3 @ sp_r) @ sp_half)
                ext_n = float(np.abs(n3 @ sp_r) @ sp_half)
                off_u = abs(float(np.dot(rel, u)))
                off_n = abs(float(np.dot(rel, n_vec)))
                if off_n > ext_n + wall_half_n or off_u > ext_u + gap_half_u:
                    continue

                if plo[1] <= y0 + 2.5 and phi[1] >= y0 + 0.6:
                    # Blocks the lower doorway band (window sill, infill wall, or closed door panel)
                    blocked_low = True
                    break
                if plo[1] > y0 + 2.5:
                    if lintel_y is None or plo[1] < lintel_y:
                        lintel_y = float(plo[1])
                        lintel_name = sp.get("name") or "Lintel"

            if blocked_low:
                continue
            if (sa["needs_lintel"] and sb["needs_lintel"]) and lintel_y is None:
                continue

            # Deduplicate identical openings (e.g. from square pillar dual-axis checks)
            dup = False
            for scx, scy, scz in seen_centers:
                if math.hypot(cx - scx, cz - scz) < 1.5 and abs(y0 - scy) < 1.5:
                    dup = True
                    break
            if dup:
                continue
            seen_centers.append((cx, y0, cz))

            reach = max(max_ht + 1.5, 2.5)
            from_pt = [round(cx - float(n_vec[0]) * reach, 3), round(y0, 3), round(cz - float(n_vec[1]) * reach, 3)]
            to_pt = [round(cx + float(n_vec[0]) * reach, 3), round(y0, 3), round(cz + float(n_vec[1]) * reach, 3)]
            headroom = round(lintel_y - y0, 3) if lintel_y is not None else None
            detected.append({
                "name": f"AutoDoorway({ca['name']}|{cb['name']})",
                "jambs": [ca["name"], cb["name"]],
                "center": [round(cx, 3), round(y0, 3), round(cz, 3)],
                "from": from_pt,
                "to": to_pt,
                "width": round(gap, 3),
                "height": headroom,
                "lintel": lintel_name,
                "axis": [round(float(u[0]), 4), round(float(u[1]), 4)],
                "normal": [round(float(n_vec[0]), 4), round(float(n_vec[1]), 4)],
                "auto": True,
            })

    return detected


def _extract_doorways(w):
    """Collect explicit doorways and doorway/opening fits that carry path geometry."""
    doors = []
    for d in w.get("doorways") or []:
        if isinstance(d, dict) and d.get("from") and d.get("to"):
            mid = [0.5 * (float(d["from"][k]) + float(d["to"][k])) for k in range(3)]
            doors.append((d.get("name") or "Doorway", [d["from"], d["to"]], d.get("width"), d.get("height"), mid, False))
    for f in w.get("fits") or []:
        if not isinstance(f, dict) or f.get("kind") not in ("door", "opening"):
            continue
        sz = f.get("size") or []
        w_dim = float(sz[0]) if len(sz) >= 1 and sz[0] is not None else None
        h_dim = float(sz[1]) if len(sz) >= 2 and sz[1] is not None else None
        pts = [f["from"], f["to"]] if (f.get("from") and f.get("to")) else None
        pos = f.get("pos")
        if pos is None and pts is not None:
            pos = [0.5 * (float(pts[0][k]) + float(pts[1][k])) for k in range(3)]
        doors.append((f.get("name") or f.get("kind"), pts, w_dim, h_dim, pos, False))
    return doors


def audit_stairs_ramps_doorways(world_data, rigs=("r6", "r15"), mesh_dirs=None, auto_doorways=True):
    """Audit stairs, WedgePart ramps, and explicit + auto-detected doorways across R6 and R15 capsules.

    Returns `{passed, rigs, failures, checked, auto_doorways}` with per-rig verification details.
    """
    dirs = _normalize_mesh_dirs(mesh_dirs)
    for k in ("_mesh_dir", "meshDir"):
        d = world_data.get(k)
        if isinstance(d, str) and d and d not in dirs:
            dirs.append(d)

    parts = world_data.get("parts") or []
    solids = [p for p in parts if _is_solid(p)]
    flights = _extract_stair_flights(world_data)
    ramps = _extract_wedge_ramps(world_data)
    doors = _extract_doorways(world_data)

    detected_doors = []
    if auto_doorways:
        explicit_centers = [item[4] for item in doors if item[4] is not None]
        for ad in detect_doorways(parts):
            c = ad["center"]
            near_explicit = any(
                math.hypot(c[0] - float(ec[0]), c[2] - float(ec[2])) <= 2.5 and abs(c[1] - float(ec[1])) <= 2.0
                for ec in explicit_centers
            )
            if near_explicit:
                continue
            detected_doors.append(ad)
            doors.append((ad["name"], [ad["from"], ad["to"]], ad["width"], ad["height"], ad["center"], True))

    results = {}
    all_failures = []
    for rname in rigs:
        rig = RIG_PROFILES[rname] if isinstance(rname, str) else rname
        rk = rig["name"]
        r_fails = []
        checked = {"stairs": 0, "ramps": 0, "doorways": 0, "auto_doorways": len(detected_doors)}

        for label, waypoints, own_ids in flights:
            checked["stairs"] += 1
            other_solids = [p for p in solids if id(p) not in own_ids]
            res = sweep_capsule_path(waypoints, rig, other_solids, check_steps=True, mesh_dirs=dirs)
            if not res["passed"]:
                for f in res["failures"]:
                    r_fails.append({"feature": label, **f, "issue": f.get("kind"), "kind": "stairs"})

        for label, waypoints, slope_deg, own_ids in ramps:
            checked["ramps"] += 1
            other_solids = [p for p in solids if id(p) not in own_ids]
            if slope_deg > float(rig["max_slope_deg"]) + 0.5:
                r_fails.append({
                    "feature": label,
                    "kind": "ramp",
                    "issue": "steep",
                    "at": [round(float(v), 2) for v in waypoints[1]],
                    "slope_deg": round(slope_deg, 2),
                    "reason": f"{label} slope {slope_deg:.1f} deg exceeds {rk} max {rig['max_slope_deg']:.0f} deg",
                })
            else:
                # Lifted slightly off the ramp surface so foot capsule rides cleanly above slope face
                lifted = [w + np.array([0.0, 0.08, 0.0]) for w in waypoints]
                res = sweep_capsule_path(lifted, rig, other_solids, floor_margin=0.35, check_steps=False, mesh_dirs=dirs)
                if not res["passed"]:
                    for f in res["failures"]:
                        r_fails.append({"feature": label, **f, "issue": f.get("kind"), "kind": "ramp"})

        for item in doors:
            checked["doorways"] += 1
            label, pts, w_dim, h_dim, dpos, is_auto = item
            src_tag = "auto" if is_auto else "explicit"
            dim_failed = False
            if w_dim is not None and w_dim < 2.0 * float(rig["radius"]) - 1e-6:
                dim_failed = True
                r_fails.append({
                    "feature": label,
                    "kind": "doorway",
                    "issue": "width",
                    "source": src_tag,
                    "at": [round(float(v), 2) for v in dpos] if dpos is not None else None,
                    "width": round(float(w_dim), 3),
                    "reason": f"{label} width {w_dim:.2f} too narrow for {rk} diameter {2 * rig['radius']:.2f}",
                })
            if h_dim is not None and h_dim < float(rig["height"]) - 1e-6:
                dim_failed = True
                r_fails.append({
                    "feature": label,
                    "kind": "doorway",
                    "issue": "low_lintel" if is_auto else "height",
                    "source": src_tag,
                    "at": [round(float(v), 2) for v in dpos] if dpos is not None else None,
                    "height": round(float(h_dim), 3),
                    "reason": f"{label} height {h_dim:.2f} below {rk} height {rig['height']:.2f}",
                })
            if pts is not None:
                res = sweep_capsule_path(pts, rig, solids, floor_margin=0.35, check_steps=False, mesh_dirs=dirs)
                if not res["passed"] and not (is_auto and dim_failed):
                    for f in res["failures"]:
                        r_fails.append({"feature": label, **f, "source": src_tag, "issue": f.get("kind"), "kind": "doorway"})

        results[rk] = {"passed": len(r_fails) == 0, "checked": checked, "failures": r_fails}
        for f in r_fails:
            all_failures.append({"rig": rk, **f})

    return {
        "passed": len(all_failures) == 0,
        "rigs": results,
        "failures": all_failures,
        "auto_doorways": detected_doors,
        "checked": {k: sum(results[r]["checked"][k] for r in results) // max(len(results), 1)
                    for k in ("stairs", "ramps", "doorways", "auto_doorways")},
    }


def _estimate_part_tris(part, mesh_dirs=None):
    if part.get("tris") is not None:
        return int(part["tris"])
    if part.get("triangles") is not None:
        return int(len(part["triangles"]))
    if part.get("_tris") is not None:
        return int(len(part["_tris"]))
    if part.get("meshFile") or part.get("meshPath") or part.get("_mesh_file") or part.get("mesh"):
        path = resolve_mesh_path(part, mesh_dirs=mesh_dirs)
        if path:
            norm = load_mesh_json_triangles(path)
            if norm is not None and len(norm) > 0:
                return int(len(norm))
        return 400
    if part.get("class") == "WedgePart":
        return 8
    return _PRIM_TRIS.get(part.get("shape") or "Block", 12)


def audit_perf_cells(world_data, cell_size=None, budgets=None):
    """Audit per-cell Roblox instance, triangle, shadow, light, and draw-call budgets."""
    if cell_size is None:
        streaming = world_data.get("streaming") or {}
        cell_size = float(streaming.get("cell") or 256.0)
    else:
        cell_size = float(cell_size)

    limits = dict(PERF_BUDGETS)
    if budgets:
        limits.update(budgets)

    cells = {}
    totals = {
        "parts": 0,
        "mesh_parts": 0,
        "tris": 0,
        "shadow_casters": 0,
        "lights": 0,
        "shadow_lights": 0,
        "particles": 0,
        "surface_appearances": 0,
    }

    for part in world_data.get("parts") or []:
        if part.get("backdrop"):
            continue
        pos = part.get("pos") or [0.0, 0.0, 0.0]
        cx = int(math.floor(float(pos[0]) / cell_size))
        cz = int(math.floor(float(pos[2]) / cell_size))
        key = (cx, cz)
        bucket = cells.get(key)
        if bucket is None:
            bucket = {
                "cell": [cx, cz],
                "bounds": [
                    round(cx * cell_size, 1),
                    round(cz * cell_size, 1),
                    round((cx + 1) * cell_size, 1),
                    round((cz + 1) * cell_size, 1),
                ],
                "parts": 0,
                "mesh_parts": 0,
                "tris": 0,
                "shadow_casters": 0,
                "lights": 0,
                "shadow_lights": 0,
                "particles": 0,
                "surface_appearances": 0,
                "_draw_keys": set(),
            }
            cells[key] = bucket

        tris = _estimate_part_tris(part)
        is_mesh = bool(part.get("mesh") or part.get("class") == "MeshPart")
        casts_shadow = bool(part.get("castShadow", True)) and float(part.get("transparency") or 0.0) < 0.99
        kids = part.get("children") or []
        n_lights = 0
        n_slights = 0
        n_particles = 0
        n_surface = 1 if part.get("surfaceAppearance") else 0
        for kid in kids:
            if not isinstance(kid, dict):
                continue
            k = kid.get("kind")
            if k == "light":
                n_lights += 1
                if (kid.get("spec") or {}).get("shadows"):
                    n_slights += 1
            elif k == "particles":
                n_particles += 1
            elif k == "surface":
                n_surface += 1

        bucket["parts"] += 1
        bucket["mesh_parts"] += 1 if is_mesh else 0
        bucket["tris"] += tris
        bucket["shadow_casters"] += 1 if casts_shadow else 0
        bucket["lights"] += n_lights
        bucket["shadow_lights"] += n_slights
        bucket["particles"] += n_particles
        bucket["surface_appearances"] += n_surface

        col = tuple(part.get("color") or ())
        draw_sig = (
            part.get("class") or "Part",
            part.get("mesh") or part.get("material") or "Plastic",
            col if float(part.get("transparency") or 0.0) == 0.0 else ("T", col),
            n_surface > 0,
        )
        bucket["_draw_keys"].add(draw_sig)

        totals["parts"] += 1
        totals["mesh_parts"] += 1 if is_mesh else 0
        totals["tris"] += tris
        totals["shadow_casters"] += 1 if casts_shadow else 0
        totals["lights"] += n_lights
        totals["shadow_lights"] += n_slights
        totals["particles"] += n_particles
        totals["surface_appearances"] += n_surface

    hotspots = []
    over_budget = []
    warnings = []
    for key in sorted(cells):
        b = cells[key]
        # Distinct instanced material/mesh batches + individual meshes/effects roughly estimate draw calls
        draw_est = len(b.pop("_draw_keys")) + b["mesh_parts"] + b["particles"]
        b["draw_calls_est"] = draw_est
        breaches = []
        for metric in ("parts", "tris", "shadow_casters", "lights", "shadow_lights", "draw_calls_est"):
            if b[metric] > limits[metric]:
                breaches.append(f"{metric} {b[metric]} > {limits[metric]}")
        if breaches:
            b["breaches"] = breaches
            over_budget.append(b)
            warnings.append(
                f"perf: cell ({b['cell'][0]}, {b['cell'][1]}) over budget: {', '.join(breaches)}"
            )
        hotspots.append(b)

    hotspots.sort(key=lambda c: (-(c["tris"] + c["parts"] * 50), c["cell"][0], c["cell"][1]))
    totals["draw_calls_est"] = sum(c["draw_calls_est"] for c in hotspots)
    return {
        "cell_size": cell_size,
        "cell_count": len(cells),
        "budgets": limits,
        "totals": totals,
        "hotspots": hotspots[:10],
        "over_budget_cells": over_budget,
        "warnings": warnings,
        "passed": len(over_budget) == 0,
    }


def run_audit(world_data, cell_size=None, rigs=("r6", "r15"), budgets=None, mesh_dirs=None):
    """Run full nav + perf audit on compiled world data dict."""
    capsule_rep = audit_stairs_ramps_doorways(world_data, rigs=rigs, mesh_dirs=mesh_dirs)
    perf_rep = audit_perf_cells(world_data, cell_size=cell_size, budgets=budgets)
    errors = [f["reason"] for f in capsule_rep["failures"]]
    warnings = list(perf_rep["warnings"])
    return {
        "status": "fail" if errors else "pass",
        "errors": errors,
        "warnings": warnings,
        "rig_capsule": capsule_rep,
        "perf_cells": perf_rep,
    }


def main(argv):
    if not argv:
        print(json.dumps({
            "status": "fail",
            "summary": "usage: nav_audit.py <compiled_world.json> [--cell 256] [--rigs r6,r15] [--out DIR]",
        }))
        return 1

    path = argv[0]
    if not os.path.isfile(path):
        print(json.dumps({"status": "fail", "summary": f"no compiled world {path}"}))
        return 1

    cell = None
    rigs = ("r6", "r15")
    out_dir = None
    i = 1
    while i < len(argv):
        if argv[i] == "--cell" and i + 1 < len(argv):
            cell = float(argv[i + 1])
            i += 2
        elif argv[i] == "--rigs" and i + 1 < len(argv):
            rigs = tuple(r.strip() for r in argv[i + 1].split(",") if r.strip())
            i += 2
        elif argv[i] == "--out" and i + 1 < len(argv):
            out_dir = argv[i + 1]
            i += 2
        else:
            i += 1

    with open(path, encoding="utf-8") as fh:
        world_data = json.load(fh)
    report = run_audit(world_data, cell_size=cell, rigs=rigs)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        name = world_data.get("name") or os.path.splitext(os.path.basename(path))[0]
        out_file = os.path.join(out_dir, f"{name}.nav_audit.json")
        with open(out_file, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, indent=2)
        report["file"] = out_file.replace(os.sep, "/")

    print(json.dumps(report))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
