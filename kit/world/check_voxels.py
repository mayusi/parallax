"""check_voxels.py — Voxel grid, R6 standability/walkability graph, fine local re-checks,
oblique lane/wall span measurement, and exact WedgePart/meshCollide sightline refinement.
"""

import base64
import importlib.util
import json
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_kit_module(name):
    """Load kit/world/<name>.py as a process-shared cached module without polluting sys.path."""
    mod_key = f"_kit_world_shared_{name}"
    cached = sys.modules.get(mod_key)
    if cached is not None:
        return cached
    path = os.path.join(_HERE, f"{name}.py")
    spec = importlib.util.spec_from_file_location(mod_key, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_key] = mod
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ meshes + shapes

_MESH_CACHE = {}


def mesh_points(mesh_dir, name):
    """A world mesh's own vertices (<name>.mesh.json from kit world import: base64 float32 triangle soup, Y up),
    centred on its bounds and divided by its size -> (N, 3) in -0.5..0.5, or None when unavailable."""
    key = (mesh_dir or "", name)
    if key in _MESH_CACHE:
        return _MESH_CACHE[key]
    pts = None
    path = os.path.join(mesh_dir, f"{name}.mesh.json") if mesh_dir else ""
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                d = json.load(fh)
            v = np.frombuffer(base64.b64decode(d["position"]), dtype="<f4").reshape(-1, 3).astype(float)
            lo, hi = np.array(d["min"], float), np.array(d["max"], float)
            pts = (v - (lo + hi) / 2) / np.maximum(hi - lo, 1e-6)
        except (OSError, ValueError, KeyError, TypeError):
            pts = None
    _MESH_CACHE[key] = pts
    return pts


def mesh_hulls(w, mesh_dir=None):
    """Resolve solid world-mesh placeholders against build/worldmeshes/<mesh>.mesh.json.

    A scanned rock's placeholder is its bounding box while the rock fills less of it. When
    vertex data is on disk, `_points` captures the real hull for voxelization and `_mesh_file`
    + `_orig_pos`/`_orig_size` are preserved for exact triangle raycasts/sweeps in nav_audit.
    """
    if mesh_dir:
        w["_mesh_dir"] = mesh_dir
    for p in w.get("parts") or []:
        if p.get("mesh") and p.get("meshCollide") and p.get("size") and p.get("pos"):
            p["_orig_pos"] = list(p["pos"])
            p["_orig_size"] = list(p["size"])
            mpath = os.path.join(mesh_dir, f"{p['mesh']}.mesh.json") if mesh_dir else ""
            if mpath and os.path.isfile(mpath):
                p["_mesh_file"] = mpath
            local = mesh_points(mesh_dir, p["mesh"])
            if local is not None and len(local):
                p["_points"] = np.array(p["pos"], float) + (local * np.array(p["size"], float)) @ rot_matrix(p).T
            # Reduced box stays the part's size for look-lint roads/clips; voxels read _points
            sx, sy, sz = p["size"]
            p["size"] = [sx * 0.75, sy * 0.8, sz * 0.75]
            p["pos"] = [p["pos"][0], p["pos"][1] - sy * 0.1, p["pos"][2]]


def is_solid(p):
    """What a player collides with: a colliding part or a world-mesh placeholder with meshCollide."""
    return bool(p.get("meshCollide")) or (p.get("collide", True) and not p.get("mesh"))


def rot_matrix(p):
    return np.array(p.get("rot") or [[1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=float)


def part_inside(p, pts, min_half=0.0):
    """pts (N, 3) world -> bool mask of points inside the part's solid (Block, Ball, Cylinder on X, Wedge)."""
    r = rot_matrix(p)
    local = (pts - np.array(p["pos"], dtype=float)) @ r  # world = R*local + pos -> local = R^T (w - pos)
    hx, hy, hz = np.maximum(np.array(p["size"], dtype=float) / 2, min_half)
    shape = p.get("shape") or "Block"
    if p.get("class") == "WedgePart":
        inside = (np.abs(local[:, 0]) <= hx) & (np.abs(local[:, 1]) <= hy) & (np.abs(local[:, 2]) <= hz)
        # Roblox wedge: full height at the back (+Z), sloping down to the front (-Z)
        return inside & ((local[:, 1] + hy) <= (local[:, 2] + hz) * (2 * hy) / max(2 * hz, 1e-6))
    if shape == "Ball":
        rad = min(hx, hy, hz)
        return np.sum(local**2, axis=1) <= rad * rad
    if shape == "Cylinder":
        rad = min(hy, hz)
        return (np.abs(local[:, 0]) <= hx) & (local[:, 1] ** 2 + local[:, 2] ** 2 <= rad * rad)
    return (np.abs(local[:, 0]) <= hx) & (np.abs(local[:, 1]) <= hy) & (np.abs(local[:, 2]) <= hz)


def part_aabb(p):
    r = rot_matrix(p)
    half = np.array(p["size"], dtype=float) / 2
    ext = np.abs(r) @ half
    c = np.array(p["pos"], dtype=float)
    return c - ext, c + ext


def _ground_height(gr, xs, zs):
    """A ground op's height at world points (bilinear, as voxels are filled); -inf off its edge."""
    hx = np.array(gr["heights"], dtype=float).reshape(gr["nx"], gr["nz"])
    fx = (np.asarray(xs, float) - gr["x0"]) / gr["step"]
    fz = (np.asarray(zs, float) - gr["z0"]) / gr["step"]
    ok = (fx >= 0) & (fx <= gr["nx"] - 1) & (fz >= 0) & (fz <= gr["nz"] - 1)
    x0 = np.clip(np.floor(fx).astype(int), 0, max(gr["nx"] - 2, 0))
    z0 = np.clip(np.floor(fz).astype(int), 0, max(gr["nz"] - 2, 0))
    x1, z1 = np.minimum(x0 + 1, gr["nx"] - 1), np.minimum(z0 + 1, gr["nz"] - 1)
    tx, tz = np.clip(fx - x0, 0, 1), np.clip(fz - z0, 0, 1)
    h = (hx[x0, z0] * (1 - tx) * (1 - tz) + hx[x1, z0] * tx * (1 - tz)
         + hx[x0, z1] * (1 - tx) * tz + hx[x1, z1] * tx * tz)
    return np.where(ok, h, -np.inf)


def _solid_boxes(solids):
    if not solids:
        return np.zeros((0, 3)), np.zeros((0, 3))
    los, his = zip(*(part_aabb(q) for q in solids))
    return np.array(los), np.array(his)


def _is_refinable_part(p):
    """True for WedgePart or meshCollide hulls whose voxel occupancy can over-occlude sightlines."""
    return p.get("class") == "WedgePart" or p.get("shape") == "Wedge" or bool(p.get("meshCollide"))


# ------------------------------------------------------------------ voxel grid


class Grid:
    def __init__(self, lo, hi, res):
        self.res = res
        self.lo = np.floor(np.array(lo) / res) * res
        self.n = np.maximum(1, np.ceil((np.array(hi) - self.lo) / res).astype(int))
        self.occ = np.zeros(tuple(self.n), dtype=bool)  # [x, y, z]
        # Tracks non-refinable occupancy (terrain + standard parts) lazily once any
        # WedgePart or meshCollide hull is added, enabling exact LOS refinement.
        self._base_occ = None
        self.refine_parts = []
        self._refine_aabbs = None

    def centre(self, ix, iy, iz):
        return self.lo + (np.stack([ix, iy, iz], axis=-1) + 0.5) * self.res

    def index(self, pt):
        return np.floor((np.array(pt, dtype=float) - self.lo) / self.res).astype(int)

    def _fill_points_into(self, pts, target):
        idx = np.floor((pts - self.lo) / self.res).astype(int)
        ok = np.all((idx >= 0) & (idx < self.n), axis=1)
        idx = idx[ok]
        if not len(idx):
            return
        col = idx[:, 0] * self.n[2] + idx[:, 2]
        top = np.full(self.n[0] * self.n[2], -1)
        bot = np.full(self.n[0] * self.n[2], self.n[1])
        np.maximum.at(top, col, idx[:, 1])
        np.minimum.at(bot, col, idx[:, 1])
        cols = np.nonzero(top >= 0)[0]
        xs, zs = cols // self.n[2], cols % self.n[2]
        ys = np.arange(self.n[1])[None, :]
        target[xs, :, zs] |= (ys >= bot[cols, None]) & (ys <= top[cols, None])

    def fill_points(self, pts):
        """A mesh's real shape: per column, solid from its lowest to its highest vertex in that column."""
        self._fill_points_into(pts, self.occ)

    def fill_part(self, p):
        refinable = _is_refinable_part(p)
        if refinable:
            if self._base_occ is None:
                self._base_occ = self.occ.copy()
            self.refine_parts.append(p)
            self._refine_aabbs = None
        if p.get("_points") is not None:
            self._fill_points_into(p["_points"], self.occ)
            if not refinable and self._base_occ is not None:
                self._fill_points_into(p["_points"], self._base_occ)
            return
        a, b = part_aabb(p)
        i0 = np.clip(np.floor((a - self.lo) / self.res).astype(int), 0, self.n)
        i1 = np.clip(np.ceil((b - self.lo) / self.res).astype(int), 0, self.n)
        if np.any(i1 <= i0):
            return
        xs, ys, zs = (np.arange(i0[k], i1[k]) for k in range(3))
        gx, gy, gz = np.meshgrid(xs, ys, zs, indexing="ij")
        pts = self.centre(gx.ravel(), gy.ravel(), gz.ravel())
        m = part_inside(p, pts, self.res / 2 + 1e-6)
        if m.any():
            ix, iy, iz = gx.ravel()[m], gy.ravel()[m], gz.ravel()[m]
            self.occ[ix, iy, iz] = True
            if not refinable and self._base_occ is not None:
                self._base_occ[ix, iy, iz] = True

    def fill_ground(self, g):
        hx = np.array(g["heights"], dtype=float).reshape(g["nx"], g["nz"])
        ix = np.arange(self.n[0])
        iz = np.arange(self.n[2])
        cx = self.lo[0] + (ix + 0.5) * self.res
        cz = self.lo[2] + (iz + 0.5) * self.res
        fx = (cx - g["x0"]) / g["step"]
        fz = (cz - g["z0"]) / g["step"]
        okx = (fx >= 0) & (fx <= g["nx"] - 1)
        okz = (fz >= 0) & (fz <= g["nz"] - 1)
        if not okx.any() or not okz.any():
            return
        x0 = np.clip(np.floor(fx).astype(int), 0, g["nx"] - 2) if g["nx"] > 1 else np.zeros_like(ix)
        z0 = np.clip(np.floor(fz).astype(int), 0, g["nz"] - 2) if g["nz"] > 1 else np.zeros_like(iz)
        tx = np.clip(fx - x0, 0, 1)[:, None]
        tz = np.clip(fz - z0, 0, 1)[None, :]
        h00 = hx[x0][:, z0]
        h10 = hx[np.minimum(x0 + 1, g["nx"] - 1)][:, z0]
        h01 = hx[x0][:, np.minimum(z0 + 1, g["nz"] - 1)]
        h11 = hx[np.minimum(x0 + 1, g["nx"] - 1)][:, np.minimum(z0 + 1, g["nz"] - 1)]
        h = h00 * (1 - tx) * (1 - tz) + h10 * tx * (1 - tz) + h01 * (1 - tx) * tz + h11 * tx * tz
        mask = okx[:, None] & okz[None, :]
        ycent = self.lo[1] + (np.arange(self.n[1]) + 0.5) * self.res
        solid = (ycent[None, :, None] <= h[:, None, :]) & mask[:, None, :]
        self.occ |= solid
        if self._base_occ is not None:
            self._base_occ |= solid

    def fill_solid(self, op):
        s = op["spec"]
        if op["kind"] == "sdf":
            return self.fill_sdf(op)
        c = s["center"]
        if op["kind"] == "ball":
            self.fill_part({"pos": c, "size": [2 * s["radius"]] * 3, "shape": "Ball"})
        elif op["kind"] == "cylinder":  # terrain cylinders stand upright (axis Y)
            r = s["radius"]
            a = np.array(c) - [r, s["height"] / 2, r]
            b = np.array(c) + [r, s["height"] / 2, r]
            i0 = np.clip(np.floor((a - self.lo) / self.res).astype(int), 0, self.n)
            i1 = np.clip(np.ceil((b - self.lo) / self.res).astype(int), 0, self.n)
            gx, gy, gz = np.meshgrid(*(np.arange(i0[k], i1[k]) for k in range(3)), indexing="ij")
            pts = self.centre(gx.ravel(), gy.ravel(), gz.ravel())
            m = (pts[:, 0] - c[0]) ** 2 + (pts[:, 2] - c[2]) ** 2 <= r * r
            ix, iy, iz = gx.ravel()[m], gy.ravel()[m], gz.ravel()[m]
            self.occ[ix, iy, iz] = True
            if self._base_occ is not None:
                self._base_occ[ix, iy, iz] = True
        elif op["kind"] == "block":
            self.fill_part({"pos": c, "size": s["size"]})

    def fill_sdf(self, op):
        """Signed-distance terrain op (kit/world/sdf.py): adds land and carves cutting shapes."""
        sdf = _load_kit_module("sdf")
        lo, hi = sdf.bounds(op["spec"])
        i0 = np.clip(np.floor((np.array(lo) - self.lo) / self.res).astype(int), 0, self.n)
        i1 = np.clip(np.ceil((np.array(hi) - self.lo) / self.res).astype(int), 0, self.n)
        if (i1 <= i0).any():
            return
        gx, gy, gz = np.meshgrid(*(np.arange(i0[k], i1[k]) for k in range(3)), indexing="ij")
        pts = self.centre(gx.ravel(), gy.ravel(), gz.ravel())
        d, cut = sdf.at_many(op["spec"], pts)
        out = (cut < 0) & (d >= 0)
        ox, oy, oz = gx.ravel()[out], gy.ravel()[out], gz.ravel()[out]
        self.occ[ox, oy, oz] = False
        land = d < 0
        lx, ly, lz = gx.ravel()[land], gy.ravel()[land], gz.ravel()[land]
        self.occ[lx, ly, lz] = True
        if self._base_occ is not None:
            self._base_occ[ox, oy, oz] = False
            self._base_occ[lx, ly, lz] = True


# ------------------------------------------------------------------ standing + moving


def standable_levels(g, height, foot=2):
    """Per column the floor heights (cell index of the first free cell above a solid) with `height` studs of
    headroom over a foot x foot footprint. Returns L [nx, nz, K] (cell index, -1 = none)."""
    occ = g.occ
    nh = max(1, int(math.ceil(height / g.res)))
    free = ~occ
    cs = np.concatenate([np.zeros((occ.shape[0], 1, occ.shape[2]), int), np.cumsum(free, axis=1)], axis=1)
    ny = occ.shape[1]
    head = np.zeros_like(occ)
    if ny > nh:
        head[:, : ny - nh + 1, :] = (cs[:, nh:, :] - cs[:, : ny - nh + 1, :]) == nh
    fp = max(1, int(round(foot / g.res)))
    g.foot = fp
    g.squares = None
    if fp > 1:
        sq = np.ones_like(head)
        for a in range(fp):
            for b in range(fp):
                shifted = np.zeros_like(head)
                shifted[: head.shape[0] - a, :, : head.shape[2] - b] = head[a:, :, b:]
                sq &= shifted
        g.squares = sq
        any_side = np.zeros_like(head)
        for a in range(fp):
            for b in range(fp):
                any_side[a:, :, b:] |= sq[: head.shape[0] - a, :, : head.shape[2] - b]
        head = any_side
    support = np.zeros_like(occ)
    support[:, 1:, :] = occ[:, :-1, :]
    stand = head & support & free
    K = int(stand.sum(axis=1).max()) if stand.any() else 1
    K = max(1, K)
    L = -np.ones((occ.shape[0], occ.shape[2], K), dtype=int)
    xs, ys, zs = np.nonzero(stand)
    order = np.lexsort((ys, zs, xs))
    xs, ys, zs = xs[order], ys[order], zs[order]
    col = xs * occ.shape[2] + zs
    first = np.r_[True, col[1:] != col[:-1]]
    rank = np.arange(len(col)) - np.maximum.accumulate(np.where(first, np.arange(len(col)), 0))
    L[xs, zs, rank] = ys
    return L


def build_graph(g, L, P):
    """Directed edges between standable cells: walk / climb / drop to the 8 neighbours, gap jumps over air."""
    nx, nz, K = L.shape
    nid = lambda x, z, k: (x * nz + z) * K + k  # noqa: E731
    step = P["step"] / g.res
    jump = P["jump"] / g.res
    src, dst, cost = [], [], []
    xs, zs = np.meshgrid(np.arange(nx), np.arange(nz), indexing="ij")
    ny = g.occ.shape[1]
    solid_below = np.concatenate([np.zeros((nx, 1, nz), int), np.cumsum(g.occ, axis=1)], axis=1)
    fp = getattr(g, "foot", 1)
    squares = getattr(g, "squares", None)

    def shared_square(ax_, az_, bx_, bz_, y):
        if squares is None:
            return np.ones(len(ax_), bool)
        ok = np.zeros(len(ax_), bool)
        lo_x, hi_x = np.maximum(ax_, bx_) - fp + 1, np.minimum(ax_, bx_)
        lo_z, hi_z = np.maximum(az_, bz_) - fp + 1, np.minimum(az_, bz_)
        yy = np.clip(y, 0, ny - 1)
        for ox in range(fp):
            for oz in range(fp):
                cx, cz = lo_x + ox, lo_z + oz
                inside = (cx <= hi_x) & (cz <= hi_z) & (cx >= 0) & (cz >= 0)
                ok |= inside & squares[np.clip(cx, 0, nx - 1), yy, np.clip(cz, 0, nz - 1)]
        return ok

    def nothing_between(cx, cz, y_low, y_high):
        lo = np.clip(y_low, 0, ny)
        hi = np.clip(np.maximum(y_high, y_low), 0, ny)
        return solid_below[cx, hi, cz] - solid_below[cx, lo, cz] == 0

    for dx in (-1, 0, 1):
        for dz in (-1, 0, 1):
            if dx == 0 and dz == 0:
                continue
            x2, z2 = xs + dx, zs + dz
            ok = (x2 >= 0) & (x2 < nx) & (z2 >= 0) & (z2 < nz)
            a_x, a_z, b_x, b_z = xs[ok], zs[ok], x2[ok], z2[ok]
            d = math.hypot(dx, dz)
            head_n = max(1, int(math.ceil(P["height"] / g.res)))
            for k in range(K):
                ya = L[a_x, a_z, k]
                for k2 in range(K):
                    yb = L[b_x, b_z, k2]
                    m = (ya >= 0) & (yb >= 0) & (yb - ya <= jump)
                    if dx and dz and m.any():
                        sel = np.nonzero(m)[0]
                        ys = ya[sel]
                        ok = np.ones(len(sel), bool)
                        for sx, sz in ((a_x[sel] + dx, a_z[sel]), (a_x[sel], a_z[sel] + dz)):
                            for hy in range(head_n):
                                yy = np.minimum(ys + hy, g.occ.shape[1] - 1)
                                ok &= ~g.occ[sx, yy, sz]
                        m[sel[~ok]] = False
                    if m.any():
                        sel = np.nonzero(m)[0]
                        y_a, y_b = ya[sel], yb[sel]
                        top = np.maximum(y_a, y_b)
                        ok = shared_square(a_x[sel], a_z[sel], b_x[sel], b_z[sel], top)
                        ok &= nothing_between(a_x[sel], a_z[sel], y_a, top + head_n)
                        ok &= nothing_between(b_x[sel], b_z[sel], y_b, top + head_n)
                        m[sel[~ok]] = False
                    if m.any():
                        src.append(nid(a_x[m], a_z[m], k))
                        dst.append(nid(b_x[m], b_z[m], k2))
                        rise = np.maximum(yb[m] - ya[m], 0)
                        cost.append(d + np.where(rise > step, 2.0, 0.0))

    G, J, run = 196.2, P["jump"], float(P.get("speed", 16.0))
    v = math.sqrt(2 * G * J)
    apex_d = run * v / G

    def rise_at(d):
        if d <= apex_d:
            return J
        t = d / run
        return v * t - G * t * t / 2

    t_far = (v + math.sqrt(v * v + 2 * G * 3 * J)) / G
    head = max(1, int(math.ceil(P["height"] / g.res)))
    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
        unit = math.hypot(dx, dz) * g.res
        reach = int(min(P["gap"] * 1.6, run * t_far) / unit)
        for dist in range(2, reach + 1):
            allowed = rise_at(dist * unit) / g.res
            x2, z2 = xs + dx * dist, zs + dz * dist
            ok = (x2 >= 0) & (x2 < nx) & (z2 >= 0) & (z2 < nz)
            a_x, a_z, b_x, b_z = xs[ok], zs[ok], x2[ok], z2[ok]
            for k in range(K):
                ya = L[a_x, a_z, k]
                for k2 in range(K):
                    yb = L[b_x, b_z, k2]
                    m = (ya >= 0) & (yb >= 0) & (yb - ya <= allowed) & (yb >= ya - 3 * jump)
                    if not m.any():
                        continue
                    clear = np.ones(m.sum(), bool)
                    sx, sz, sy = a_x[m], a_z[m], ya[m]
                    steps = [(sx + dx * t, sz + dz * t) for t in range(1, dist)]
                    fp_jump = max(1, int(round(2 / g.res))) - 1

                    def free_at(cx, cz, y0):
                        cx = np.clip(cx, 0, g.occ.shape[0] - 1)
                        cz = np.clip(cz, 0, g.occ.shape[2] - 1)
                        ok_f = np.ones(len(sy), bool)
                        top = np.minimum(y0 + head, g.occ.shape[1])
                        for hy in range(head):
                            yy = np.minimum(y0 + hy, g.occ.shape[1] - 1)
                            ok_f &= ~g.occ[cx, yy, cz] | (y0 + hy >= top)
                        return ok_f

                    for cx, cz in steps:
                        clear &= free_at(cx, cz, sy)
                        inb = (cx >= 0) & (cx < nx) & (cz >= 0) & (cz < nz)
                        clear &= ~inb | nothing_between(
                            np.clip(cx, 0, nx - 1), np.clip(cz, 0, nz - 1), sy, np.maximum(sy, yb[m]) + head
                        )
                    if fp_jump and not (dx and dz):
                        either = np.zeros(m.sum(), bool)
                        ey = yb[m]
                        for sgn in (fp_jump, -fp_jump):
                            ox, oz = (sgn if dz else 0), (sgn if dx else 0)
                            side = np.ones(m.sum(), bool)
                            for cx, cz in steps:
                                side &= free_at(cx + ox, cz + oz, sy)
                            side &= free_at(sx + ox, sz + oz, sy)
                            side &= free_at(sx + dx * dist + ox, sz + dz * dist + oz, np.maximum(sy, ey))
                            either |= side
                        clear &= either
                    if dx and dz:
                        for t in range(1, dist + 1):
                            clear &= free_at(sx + dx * t, sz + dz * (t - 1), sy)
                            clear &= free_at(sx + dx * (t - 1), sz + dz * t, sy)
                    clear &= nothing_between(b_x[m], b_z[m], yb[m], np.maximum(sy, yb[m]) + head)
                    clear &= nothing_between(sx, sz, sy, np.maximum(sy, yb[m]) + head)
                    keep = np.nonzero(m)[0][clear]
                    if len(keep):
                        src.append(nid(a_x[keep], a_z[keep], k))
                        dst.append(nid(b_x[keep], b_z[keep], k2))
                        cost.append(np.full(len(keep), dist * math.hypot(dx, dz) + 2.0))
    n = nx * nz * K
    if not src:
        return n, np.zeros(0, int), np.zeros(0, int), np.zeros(0)
    return n, np.concatenate(src), np.concatenate(dst), np.concatenate(cost)


def fine_walk(x0, x1, z0, z1, ytop, g, L, reach, back, solids, terr, P):
    """Walk again at 1-stud cells inside one box (x0..x1, z0..z1, from the grid's floor to ytop),
    seeded along the rim where the coarse pass reached the same column at the same height."""
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import breadth_first_order

    res = g.res
    f = Grid(np.array([x0, g.lo[1], z0]), np.array([x1, ytop, z1]), 1.0)
    for gr in [x for x in terr.get("ground", []) if not x.get("backdrop")]:
        f.fill_ground(gr)
    for op in terr.get("solids", []):
        f.fill_solid(op)
    for p in solids:
        a, b = part_aabb(p)
        if np.all(b >= f.lo) and np.all(a <= f.lo + f.n * f.res):
            f.fill_part(p)
    Lf = standable_levels(f, P["height"])
    n, src, dst, _ = build_graph(f, Lf, P)
    if n == 0:
        return None
    nxf, nzf, Kf = Lf.shape
    ids = np.arange(nxf * nzf * Kf)
    fx, fz, fk = ids // (nzf * Kf), (ids // Kf) % nzf, ids % Kf
    lev = Lf[fx, fz, fk]
    valid = lev >= 0
    wx = f.lo[0] + (fx + 0.5)
    wz = f.lo[2] + (fz + 0.5)
    wy = f.lo[1] + lev
    rim = valid & ((fx < 3) | (fx >= nxf - 3) | (fz < 3) | (fz >= nzf - 3))
    nx_, nz_, K = L.shape
    cx = np.clip(np.floor((wx - g.lo[0]) / res).astype(int), 0, nx_ - 1)
    cz = np.clip(np.floor((wz - g.lo[2]) / res).astype(int), 0, nz_ - 1)
    fwd_seeds, back_seeds = [], []
    for i in np.nonzero(rim)[0]:
        for k in range(K):
            lv = L[cx[i], cz[i], k]
            if lv >= 0 and abs(g.lo[1] + lv * res - wy[i]) <= res + 1:
                node = (cx[i] * nz_ + cz[i]) * K + k
                if reach[node]:
                    fwd_seeds.append(i)
                if back is not None and back[node]:
                    back_seeds.append(i)
                break
    if not fwd_seeds:
        return None
    A = csr_matrix((np.ones(len(src)), (src, dst)), shape=(n, n))

    def spread(M, seeds):
        got = np.zeros(n, bool)
        for s in seeds:
            if not got[s]:
                got[breadth_first_order(M, s, directed=True, return_predecessors=False)] = True
        return got

    fwd = spread(A, fwd_seeds)
    bwd = spread(A.T.tocsr(), back_seeds) if back is not None else None
    return wx, wy, wz, valid, fwd, bwd


def fine_reach(plat, g, L, reach, solids, terr, P, margin=24.0):
    """One unreachable floor walked again at 1-stud cells (box + margin): fraction of platform floor reached."""
    r = fine_walk(plat["x"][0] - margin, plat["x"][1] + margin, plat["z"][0] - margin, plat["z"][1] + margin,
                  plat["y"] + P["height"] + 6, g, L, reach, None, solids, terr, P)
    if r is None:
        return None
    wx, wy, wz, valid, fwd, _ = r
    on = (valid & (wx >= plat["x"][0]) & (wx <= plat["x"][1]) & (wz >= plat["z"][0]) & (wz <= plat["z"][1])
          & (np.abs(wy - plat["y"]) <= 2.5))
    if not on.any():
        return None
    return float(fwd[on].sum() / on.sum())


def fine_trap(pos, y, g, L, reach, back, solids, terr, P, margin=16.0):
    """A small trap walked again at 1-stud cells around it: fine trap area (sq studs) within 4 studs."""
    r = fine_walk(pos[0] - margin, pos[0] + margin, pos[1] - margin, pos[1] + margin, y + P["height"] + 6,
                  g, L, reach, back, solids, terr, P)
    if r is None:
        return None
    wx, wy, wz, valid, fwd, bwd = r
    near = valid & (np.abs(wx - pos[0]) <= 4) & (np.abs(wz - pos[1]) <= 4)
    return float((near & fwd & ~bwd).sum())


def nearest_node(g, L, pos):
    i = g.index(pos)
    nx, nz, K = L.shape
    best, bd = None, 1e9
    for r in range(0, 8):
        for x in range(max(0, i[0] - r), min(nx, i[0] + r + 1)):
            for z in range(max(0, i[2] - r), min(nz, i[2] + r + 1)):
                for k in range(K):
                    y = L[x, z, k]
                    if y < 0:
                        continue
                    d = abs(x - i[0]) + abs(z - i[2]) + abs(y - i[1]) * 0.5
                    if d < bd:
                        best, bd = (x * nz + z) * K + k, d
        if best is not None:
            return best
    return None


# ------------------------------------------------------------------ sightlines + guidance


def los_mask(g, a, b, step=0.75, exact_parts=None, refine_exact=True, mesh_dirs=None):
    """a (N, 3), b (N, 3) world points -> bool visibility mask.

    Marches voxel occupancy on `g.occ`, and whenever a ray is blocked solely by a
    `WedgePart` or `meshCollide` hull (`g.refine_parts`), refines that hit via
    `nav_audit.los_exact` so sloped roofs, ramps, and scanned meshes do not suffer
    from `res/2` voxel-bloat false occlusions.
    """
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    if len(a) == 0:
        return np.zeros(0, dtype=bool)
    if exact_parts:
        na = _load_kit_module("nav_audit")
        return na.los_exact(exact_parts, a, b, mesh_dirs=mesh_dirs)

    d = b - a
    length = np.linalg.norm(d, axis=1)
    n = max(2, int(np.ceil(float(length.max()) / step)))
    ok = np.ones(len(a), bool)
    refine_parts = getattr(g, "refine_parts", None) if refine_exact else None
    base_occ = getattr(g, "_base_occ", None) if refine_parts else None
    hit_base = np.zeros(len(a), bool) if base_occ is not None else None

    for t in np.linspace(0, 1, n)[1:-1]:
        p = a + d * t
        idx = np.floor((p - g.lo) / g.res).astype(int)
        inb = np.all((idx >= 0) & (idx < g.n), axis=1)
        if not inb.any():
            continue
        ix, iy, iz = idx[inb, 0], idx[inb, 1], idx[inb, 2]
        hit = np.zeros(len(a), bool)
        hit[inb] = g.occ[ix, iy, iz]
        ok &= ~hit
        if hit_base is not None:
            hb = np.zeros(len(a), bool)
            hb[inb] = base_occ[ix, iy, iz]
            hit_base |= hb

    if refine_parts:
        cand = (~ok) & (~hit_base if hit_base is not None else True)
        if cand.any():
            na = _load_kit_module("nav_audit")
            aabbs = getattr(g, "_refine_aabbs", None)
            if aabbs is None:
                solids = [p for p in refine_parts if na._is_solid(p)]
                if solids:
                    los, his = zip(*(na.part_aabb(p) for p in solids))
                    aabbs = (solids, np.asarray(los, dtype=np.float64), np.asarray(his, dtype=np.float64))
                else:
                    aabbs = ([], None, None)
                g._refine_aabbs = aabbs
            solids, lo_arr, hi_arr = aabbs
            if solids:
                ok[cand] = na.los_exact(solids, a[cand], b[cand], mesh_dirs=mesh_dirs, lo_arr=lo_arr, hi_arr=hi_arr)
            else:
                ok[cand] = True
    return ok


def road_samples(w, every=16.0):
    """Points along every worn road / trail (the paints), in walking order per road: [(road index, (x, y, z))]."""
    out = []
    for ri, stroke in enumerate(w.get("paints") or []):
        pts = [np.array(p, float) for p in stroke.get("points") or [] if isinstance(p, (list, tuple)) and len(p) == 3]
        carry = 0.0
        for a, b in zip(pts, pts[1:]):
            seg = float(np.linalg.norm(b - a))
            d = carry
            while d < seg:
                out.append((ri, a + (b - a) * (d / max(seg, 1e-9))))
                d += every
            carry = d - seg
        if pts:
            out.append((ri, pts[-1]))
    return out


def guidance(w, g, P, C):
    """Landmark visibility and POI pacing along roads -> (warnings, stats)."""
    warns, stats = [], {}
    samples = road_samples(w)
    if not samples:
        return warns, stats
    eye = np.array([p for _, p in samples]) + [0, P["eye"], 0]
    marks = [m for m in w.get("landmarks") or [] if isinstance(m.get("top"), list)]
    mesh_dir = w.get("_mesh_dir")
    if marks:
        seen = np.zeros(len(eye), bool)
        for m in marks:
            top = np.array(m["top"], float) + [0, 3, 0]
            near = np.linalg.norm(eye[:, [0, 2]] - top[[0, 2]], axis=1) < 1500
            if near.any():
                ok = los_mask(
                    g, eye[near], np.repeat(top[None, :], int(near.sum()), 0),
                    step=0.9 * g.res, mesh_dirs=mesh_dir,
                )
                seen[np.nonzero(near)[0][ok]] = True
        pct = float(seen.mean() * 100)
        stats["landmark_view_pct"] = round(pct, 1)
        if pct < C["landmark_pct"]:
            best, cur, start, best_at = 0, 0, None, None
            for i, (ri, p) in enumerate(samples):
                same = i > 0 and samples[i - 1][0] == ri
                if not seen[i]:
                    cur = cur + 1 if same else 1
                    start = p if cur == 1 else start
                    if cur > best:
                        best, best_at = cur, (start, p)
                else:
                    cur = 0
            where = (f" (the longest blind stretch: {best * 16:.0f} studs from ({best_at[0][0]:.0f}, {best_at[0][2]:.0f}) "
                     f"to ({best_at[1][0]:.0f}, {best_at[1][2]:.0f}))") if best_at else ""
            warns.append(f"improve: a landmark is in view from only {pct:.0f} % of the roads (min {C['landmark_pct']:.0f} %){where} — raise or light a landmark there, or clear the view to one")
    else:
        warns.append("improve: no landmark — mark the world's weenie (\"landmark\": true on its step: the castle, the great tree)")
    pois = [np.array(o["pos"], float) for o in w.get("objectives") or [] if isinstance(o.get("pos"), list)]
    pois += [np.array(m["top"], float) for m in marks]
    pois += [np.array(p["pos"], float) for p in w.get("parts") or [] if p.get("spawn")]
    if pois:
        P2 = np.array([[p[0], p[2]] for p in pois])
        worst, worst_at, run_d, run_from = 0.0, None, 0.0, None
        prev = None
        for ri, p in samples:
            if prev is not None and prev[0] == ri:
                run_d += float(np.linalg.norm(p - prev[1]))
            else:
                run_d, run_from = 0.0, p
            if float(np.min(np.linalg.norm(P2 - p[[0, 2]], axis=1))) < 80:
                run_d, run_from = 0.0, p
            if run_d > worst:
                worst, worst_at = run_d, (run_from, p)
            prev = (ri, p)
        gap_s = worst / P.get("speed", 16.0)
        stats["pacing_max_gap_s"] = round(gap_s, 1)
        if gap_s > C["pacing_s"]:
            warns.append(f"improve: {gap_s:.0f} s of road with nothing to find (max {C['pacing_s']:.0f} s) from ({worst_at[0][0]:.0f}, {worst_at[0][2]:.0f}) to ({worst_at[1][0]:.0f}, {worst_at[1][2]:.0f}) — a point of interest there (a ruin, a camp, a grace, a vista)")
    return warns, stats


# ------------------------------------------------------------------ voxel span + oblique lane measurement


def _span(g, x, y, z, ax, cap=240.0):
    """The free run (studs) across the point along axis ax (0 = x, 2 = z) in the body band (1..5 over y)."""
    res = g.res
    iy0 = int(np.floor((y + 1 - g.lo[1]) / res))
    iy1 = max(iy0 + 1, int(np.ceil((y + 5 - g.lo[1]) / res)))
    total = 0.0
    for sgn in (-1, 1):
        d = res / 2
        while d < cap:
            pt = [x, y, z]
            pt[ax] += sgn * d
            i = g.index(pt)
            if not (0 <= i[0] < g.n[0] and 0 <= i[2] < g.n[2]):
                return None
            if g.occ[i[0], max(0, iy0):min(g.n[1], iy1), i[2]].any():
                break
            d += res
        if d >= cap:
            return None
        total += d - res / 2
    return total


OBLIQUE_STEP = 0.25
_BODY = (1.0, 5.0)
_BODY_HEIGHTS = tuple(_BODY[0] + 0.125 + 0.25 * i for i in range(16))


def _is_oblique(dx, dz, eps=1e-6):
    return abs(dx) > eps and abs(dz) > eps


def _upright_box(q):
    r = q.get("rot")
    return (q.get("class") != "WedgePart" and (q.get("shape") or "Block") == "Block"
            and (r is None or abs(abs(r[1][1]) - 1.0) < 1e-9))


class Lane:
    """Measure oblique/sloped lanes and rotated run walls against exact part shapes, ground, and mesh voxels."""

    def __init__(self, parts, grounds=(), terrain_solids=(), grid=None):
        solid = [q for q in parts if is_solid(q) and not q.get("backdrop")]
        mesh = [q for q in solid if q.get("_points") is not None]
        boxed = [q for q in solid if q.get("_points") is None]
        for op in terrain_solids:
            if op["kind"] == "sdf":
                continue
            sp, c = op["spec"], op["spec"]["center"]
            if op["kind"] == "ball":
                boxed.append({"pos": c, "size": [2 * sp["radius"]] * 3, "shape": "Ball"})
            elif op["kind"] == "cylinder":
                boxed.append({"pos": c, "size": [sp["height"], 2 * sp["radius"], 2 * sp["radius"]], "shape": "Cylinder",
                              "rot": [[0, -1, 0], [1, 0, 0], [0, 0, 1]]})
            elif op["kind"] == "block":
                boxed.append({"pos": c, "size": sp["size"]})
        self.boxes = [q for q in boxed if _upright_box(q)]
        self.others = [q for q in boxed if not _upright_box(q)]
        self.other_boxes = _solid_boxes(self.others)
        self.every = self.boxes + self.others
        self.every_boxes = _solid_boxes(self.every)
        if self.boxes:
            self.c = np.array([q["pos"] for q in self.boxes], float)
            self.h = np.array([q["size"] for q in self.boxes], float) / 2
            rots = np.array([q.get("rot") or [[1, 0, 0], [0, 1, 0], [0, 0, 1]] for q in self.boxes], float)
            self.ax = rots[:, [0, 2], 0]
            self.az = rots[:, [0, 2], 2]
        self.grounds = [gr for gr in grounds if not gr.get("backdrop")]
        self.res = float(grid.res) if grid is not None else 1.0
        self.mesh = None
        if grid is not None and mesh:
            self.mesh = Grid.__new__(Grid)
            self.mesh.res, self.mesh.lo, self.mesh.n = grid.res, grid.lo, grid.n
            self.mesh.occ = np.zeros_like(grid.occ)
            self.mesh._base_occ = None
            self.mesh.refine_parts = []
            self.mesh._refine_aabbs = None
            for q in mesh:
                self.mesh.fill_part(q)

    def _boxes_run(self, x, y, z, ux, uz, cap):
        if not self.boxes:
            return None
        in_band = (self.c[:, 1] + self.h[:, 1] > y + _BODY[0] + 1e-9) & (self.c[:, 1] - self.h[:, 1] < y + _BODY[1] - 1e-9)
        if not in_band.any():
            return None
        o = np.array([x, z]) - self.c[:, [0, 2]]
        d = np.array([ux, uz])
        best = np.full(len(self.boxes), np.inf)
        lo_t = np.full(len(self.boxes), -np.inf)
        hi_t = np.full(len(self.boxes), np.inf)
        miss = ~in_band
        for axis, half in ((self.ax, self.h[:, 0]), (self.az, self.h[:, 2])):
            oo = np.einsum("ij,ij->i", o, axis)
            dd = axis @ d
            flat = np.abs(dd) < 1e-12
            miss |= flat & (np.abs(oo) > half)
            safe = np.where(flat, 1.0, dd)
            t1, t2 = (-half - oo) / safe, (half - oo) / safe
            lo_t = np.where(flat, lo_t, np.maximum(lo_t, np.minimum(t1, t2)))
            hi_t = np.where(flat, hi_t, np.minimum(hi_t, np.maximum(t1, t2)))
        hit = ~miss & (hi_t >= np.maximum(lo_t, 0.0))
        best[hit] = np.maximum(lo_t[hit], 0.0)
        t = float(best.min())
        return t if t <= cap else None

    def _marched_run(self, x, y, z, ux, uz, cap):
        lo, hi = self.other_boxes
        cand = []
        if len(self.others):
            ex, ez = x + ux * cap, z + uz * cap
            near = ((hi[:, 0] >= min(x, ex) - 0.5) & (lo[:, 0] <= max(x, ex) + 0.5) & (hi[:, 2] >= min(z, ez) - 0.5)
                    & (lo[:, 2] <= max(z, ez) + 0.5) & (hi[:, 1] >= y + _BODY[0]) & (lo[:, 1] <= y + _BODY[1]))
            cand = [self.others[i] for i in np.nonzero(near)[0]]
        if not cand and not self.grounds:
            return None
        land_at = y + _BODY[0] + self.res / 2

        def blocked(ts):
            ts = np.atleast_1d(np.asarray(ts, float))
            out = np.zeros(len(ts), bool)
            if cand:
                pts = np.concatenate([np.stack([x + ux * ts, np.full(len(ts), y + h), z + uz * ts], axis=1) for h in _BODY_HEIGHTS])
                m = np.zeros(len(pts), bool)
                for q in cand:
                    m |= part_inside(q, pts)
                out |= m.reshape(len(_BODY_HEIGHTS), len(ts)).any(axis=0)
            for gr in self.grounds:
                out |= _ground_height(gr, x + ux * ts, z + uz * ts) >= land_at
            return out

        ts = np.arange(0.0, cap + OBLIQUE_STEP, OBLIQUE_STEP)
        for i in range(0, len(ts), 128):
            chunk = ts[i:i + 128]
            hit = np.nonzero(blocked(chunk))[0]
            if len(hit):
                k = i + int(hit[0])
                if k == 0:
                    return 0.0
                a, b = ts[k - 1], ts[k]
                for _ in range(36):
                    mid = (a + b) / 2
                    if blocked(mid)[0]:
                        b = mid
                    else:
                        a = mid
                return float(b)
        return None

    def _mesh_run(self, x, y, z, ux, uz, cap):
        g = self.mesh
        if g is None:
            return None
        res = g.res
        iy0 = int(np.floor((y + _BODY[0] - g.lo[1]) / res))
        iy1 = max(iy0 + 1, int(np.ceil((y + _BODY[1] - g.lo[1]) / res)))
        d = 0.0
        while d < cap:
            i = g.index([x + ux * d, y, z + uz * d])
            if not (0 <= i[0] < g.n[0] and 0 <= i[2] < g.n[2]):
                return None
            if g.occ[i[0], max(0, iy0):min(g.n[1], iy1), i[2]].any():
                enter = 0.0
                for u, o, lo_c in ((ux, x, g.lo[0] + i[0] * res), (uz, z, g.lo[2] + i[2] * res)):
                    if abs(u) > 1e-12:
                        enter = max(enter, min((lo_c - o) / u, (lo_c + res - o) / u))
                return max(0.0, min(enter, d))
            d += res / 4
        return None

    def run(self, x, y, z, ux, uz, cap=240.0):
        """Distance from (x, y, z) along unit (ux, uz) before hitting solid; None = open."""
        found = [t for t in (self._boxes_run(x, y, z, ux, uz, cap), self._marched_run(x, y, z, ux, uz, cap),
                             self._mesh_run(x, y, z, ux, uz, cap)) if t is not None]
        return min(found) if found else None

    def run_on(self, x, y, z, ux, uz, climb=0.0, cap=64.0, step=0.25):
        """Distance from (x, y, z) along unit (ux, uz) over a sloped floor plane (climbing `climb` per stud)."""
        ex, ez = x + ux * cap, z + uz * cap
        cand = []
        if self.every:
            lo, hi = self.every_boxes
            y0, y1 = y + min(0.0, climb * cap) + _BODY[0], y + max(0.0, climb * cap) + _BODY[1]
            near = ((hi[:, 0] >= min(x, ex) - 0.5) & (lo[:, 0] <= max(x, ex) + 0.5) & (hi[:, 2] >= min(z, ez) - 0.5)
                    & (lo[:, 2] <= max(z, ez) + 0.5) & (hi[:, 1] >= y0) & (lo[:, 1] <= y1))
            cand = [self.every[i] for i in np.nonzero(near)[0]]

        def blocked(ts):
            ts = np.atleast_1d(np.asarray(ts, float))
            out = np.zeros(len(ts), bool)
            if cand:
                pts = np.concatenate([np.stack([x + ux * ts, y + climb * ts + h, z + uz * ts], axis=1) for h in _BODY_HEIGHTS])
                m = np.zeros(len(pts), bool)
                for q in cand:
                    m |= part_inside(q, pts)
                out |= m.reshape(len(_BODY_HEIGHTS), len(ts)).any(axis=0)
            for gr in self.grounds:
                out |= _ground_height(gr, x + ux * ts, z + uz * ts) >= y + climb * ts + _BODY[0] + self.res / 2
            return out

        found = []
        if cand or self.grounds:
            ts = np.arange(0.0, cap + step, step)
            hit = np.nonzero(blocked(ts))[0]
            if len(hit):
                k = int(hit[0])
                if k == 0:
                    return 0.0
                a, b = ts[k - 1], ts[k]
                for _ in range(24):
                    mid = (a + b) / 2
                    if blocked(mid)[0]:
                        b = mid
                    else:
                        a = mid
                found.append((a + b) / 2)
        mesh = self._mesh_run(x, y, z, ux, uz, cap)
        if mesh is not None:
            found.append(mesh)
        return min(found) if found else None

    def span(self, x, y, z, ux, uz, cap=240.0):
        """Free span across (x, y, z) along +-(ux, uz), or None when a side is open."""
        total = 0.0
        for sgn in (-1, 1):
            t = self.run(x, y, z, sgn * ux, sgn * uz, cap)
            if t is None:
                return None
            total += t
        return total

    def proud(self, pts):
        """True if any point lies inside solid geometry (for rotated run-wall flush checks)."""
        pts = np.asarray(pts, float)
        every = self.boxes + self.others
        if every:
            lo, hi = _solid_boxes(every)
            near = np.all(hi >= pts.min(axis=0) - 0.5, axis=1) & np.all(lo <= pts.max(axis=0) + 0.5, axis=1)
            if any(part_inside(every[k], pts).any() for k in np.nonzero(near)[0]):
                return True
        for gr in self.grounds:
            if (_ground_height(gr, pts[:, 0], pts[:, 2]) >= pts[:, 1]).any():
                return True
        if self.mesh is not None:
            g = self.mesh
            idx = np.floor((pts - g.lo) / g.res).astype(int)
            ok = np.all((idx >= 0) & (idx < g.n), axis=1)
            if ok.any() and g.occ[idx[ok, 0], idx[ok, 1], idx[ok, 2]].any():
                return True
        return False


def _lane_of(w, g):
    terr = w.get("terrain") or {}
    return Lane(w.get("parts") or [], terr.get("ground") or [], terr.get("solids") or [], g)
