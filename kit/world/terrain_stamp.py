"""terrain_stamp.py — SDF building pads, retaining walls, foundation skirts, roadbeds,
erosion-protected town masks, and seamless tiled heightmaps for large worlds.

Works standalone from CLI (`python kit/world/terrain_stamp.py ...`) or imported
from `kit/world/terrain.py` (`--protect <spec.json>`, `--stamp-spec <spec.json>`).
All coordinates follow Parallax world convention: +X east, +Z south, +Y up.
"""

import json
import math
import os
import sys

import numpy as np


def _smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _turn_matrix_py(yaw_deg):
    """3x3 Y-rotation matrix matching kit/core/world/math.luau turnMatrix."""
    rad = math.radians(float(yaw_deg))
    c, sn = math.cos(rad), math.sin(rad)
    if float(yaw_deg) % 90.0 == 0.0:
        c, sn = float(round(c)), float(round(sn))
    return [[c, 0.0, sn], [0.0, 1.0, 0.0], [-sn, 0.0, c]]


def _grid_xz(shape, cell, origin=None, center=(0.0, 0.0)):
    """Return (gx, gz) meshgrids for shape=(nx, nz) using indexing='ij'."""
    if isinstance(shape, int):
        nx = nz = int(shape)
    else:
        nx, nz = int(shape[0]), int(shape[1])
    cell = float(cell)
    if origin is not None:
        x0, z0 = float(origin[0]), float(origin[1])
        xs = x0 + np.arange(nx, dtype=np.float64) * cell
        zs = z0 + np.arange(nz, dtype=np.float64) * cell
    else:
        cx, cz = float(center[0]), float(center[1])
        xs = cx + (np.arange(nx, dtype=np.float64) - (nx - 1) / 2.0) * cell
        zs = cz + (np.arange(nz, dtype=np.float64) - (nz - 1) / 2.0) * cell
    return np.meshgrid(xs, zs, indexing="ij")


def _sample_bilinear(h, x, z, cell, origin=None, center=(0.0, 0.0)):
    """Bilinearly sample heightmap h at world coordinates (x, z) (scalars or arrays)."""
    arr = np.asarray(h, dtype=np.float64)
    nx, nz = arr.shape
    cell = float(cell)
    if origin is not None:
        x0, z0 = float(origin[0]), float(origin[1])
    else:
        x0 = float(center[0]) - (nx - 1) * cell / 2.0
        z0 = float(center[1]) - (nz - 1) * cell / 2.0

    fx = np.clip((np.asarray(x, dtype=np.float64) - x0) / cell, 0.0, max(0.0, nx - 1.0))
    fz = np.clip((np.asarray(z, dtype=np.float64) - z0) / cell, 0.0, max(0.0, nz - 1.0))
    ix0 = np.clip(np.floor(fx).astype(np.int64), 0, max(0, nx - 2)) if nx > 1 else np.zeros_like(fx, dtype=np.int64)
    iz0 = np.clip(np.floor(fz).astype(np.int64), 0, max(0, nz - 2)) if nz > 1 else np.zeros_like(fz, dtype=np.int64)
    ix1 = np.minimum(ix0 + 1, nx - 1)
    iz1 = np.minimum(iz0 + 1, nz - 1)
    tx = fx - ix0
    tz = fz - iz0
    val = (
        arr[ix0, iz0] * (1.0 - tx) * (1.0 - tz)
        + arr[ix1, iz0] * tx * (1.0 - tz)
        + arr[ix0, iz1] * (1.0 - tx) * tz
        + arr[ix1, iz1] * tx * tz
    )
    if np.ndim(x) == 0 and np.ndim(z) == 0:
        return float(val)
    return val


def sd_obb_2d(gx, gz, cx, cz, hx, hz, yaw_deg=0.0):
    """Exact 2D signed distance to an oriented rectangle centered at (cx, cz).

    Positive outside, zero on edge, negative inside.
    `yaw_deg` follows turnMatrix convention: R = [[c, sn], [-sn, c]].
    """
    dx = np.asarray(gx, dtype=np.float64) - float(cx)
    dz = np.asarray(gz, dtype=np.float64) - float(cz)
    rad = math.radians(float(yaw_deg))
    c, sn = math.cos(rad), math.sin(rad)
    if float(yaw_deg) % 90.0 == 0.0:
        c, sn = float(round(c)), float(round(sn))
    # local = R^T @ [dx, dz]
    lx = c * dx - sn * dz
    lz = sn * dx + c * dz
    qx = np.abs(lx) - float(hx)
    qz = np.abs(lz) - float(hz)
    out_d = np.hypot(np.maximum(qx, 0.0), np.maximum(qz, 0.0))
    in_d = np.minimum(np.maximum(qx, qz), 0.0)
    return out_d + in_d


def sd_polyline_2d(gx, gz, points):
    """Exact unsigned distance, normalized parameter [0..1], and interpolated Y along a polyline.

    Points may be [x, z] or [x, y, z].
    Returns (min_dist, param_t, closest_y).
    """
    pts = []
    for p in points or []:
        if len(p) >= 3:
            pts.append((float(p[0]), float(p[1]), float(p[2])))
        elif len(p) == 2:
            pts.append((float(p[0]), 0.0, float(p[1])))
    gx_a = np.asarray(gx, dtype=np.float64)
    gz_a = np.asarray(gz, dtype=np.float64)
    if not pts:
        inf = np.full_like(gx_a, 1e9, dtype=np.float64)
        zeros = np.zeros_like(gx_a, dtype=np.float64)
        return inf, zeros, zeros
    if len(pts) == 1:
        x0, y0, z0 = pts[0]
        d = np.hypot(gx_a - x0, gz_a - z0)
        return d, np.zeros_like(d), np.full_like(d, y0)

    seg_lens = [math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][2] - pts[i][2]) for i in range(len(pts) - 1)]
    total_len = max(sum(seg_lens), 1e-9)
    cum = 0.0
    best_d = np.full_like(gx_a, 1e18, dtype=np.float64)
    best_t = np.zeros_like(gx_a, dtype=np.float64)
    best_y = np.zeros_like(gx_a, dtype=np.float64)

    for i in range(len(pts) - 1):
        x0, y0, z0 = pts[i]
        x1, y1, z1 = pts[i + 1]
        vx, vz = x1 - x0, z1 - z0
        den = vx * vx + vz * vz
        if den <= 1e-12:
            t_seg = np.zeros_like(gx_a)
        else:
            t_seg = np.clip(((gx_a - x0) * vx + (gz_a - z0) * vz) / den, 0.0, 1.0)
        px = x0 + vx * t_seg
        pz = z0 + vz * t_seg
        d = np.hypot(gx_a - px, gz_a - pz)
        better = d < best_d
        if np.any(better):
            best_d = np.where(better, d, best_d)
            t_glob = (cum + seg_lens[i] * t_seg) / total_len
            y_seg = y0 + (y1 - y0) * t_seg
            best_t = np.where(better, t_glob, best_t)
            best_y = np.where(better, y_seg, best_y)
        cum += seg_lens[i]

    return best_d, best_t, best_y


def _sd_polygon_2d(gx, gz, polygon):
    """Exact 2D signed distance to a simple closed polygon (negative inside)."""
    verts = [(float(p[0]), float(p[-1])) for p in polygon]
    gx_a = np.asarray(gx, dtype=np.float64)
    gz_a = np.asarray(gz, dtype=np.float64)
    if len(verts) < 3:
        return np.full_like(gx_a, 1e9, dtype=np.float64)
    d2 = np.full_like(gx_a, 1e18, dtype=np.float64)
    inside = np.zeros_like(gx_a, dtype=bool)
    n = len(verts)
    for i in range(n):
        x0, z0 = verts[i]
        x1, z1 = verts[(i + 1) % n]
        vx, vz = x1 - x0, z1 - z0
        den = max(vx * vx + vz * vz, 1e-12)
        t = np.clip(((gx_a - x0) * vx + (gz_a - z0) * vz) / den, 0.0, 1.0)
        d2 = np.minimum(d2, (gx_a - (x0 + vx * t)) ** 2 + (gz_a - (z0 + vz * t)) ** 2)
        cond = (z0 > gz_a) != (z1 > gz_a)
        x_int = (x1 - x0) * (gz_a - z0) / (z1 - z0 + 1e-18) + x0
        inside ^= cond & (gx_a < x_int)
    d = np.sqrt(d2)
    return np.where(inside, -d, d)


def _pad_dims(pad):
    size = pad.get("size") or [24.0, 24.0]
    w = float(size[0])
    d = float(size[2] if len(size) >= 3 else size[1])
    return w, d


def load_stamp_spec(path):
    """Load a stamp/protection spec JSON { pads?, roads?, zones? }."""
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: stamp spec must be a JSON object")
    return {
        "pads": list(raw.get("pads") or []),
        "roads": list(raw.get("roads") or []),
        "zones": list(raw.get("zones") or []),
    }


def build_erosion_mask(n, cell, origin=None, pads=None, roads=None, zones=None, center=(0.0, 0.0), default_margin=16.0):
    """Build a [0, 1] erosion protection mask for towns, pads, and roads.

    Values near 1.0 prevent hydraulic/stream erosion from undercutting settlements.
    """
    gx, gz = _grid_xz(n, cell, origin=origin, center=center)
    mask = np.zeros_like(gx, dtype=np.float64)

    for z in zones or []:
        margin = max(float(z.get("margin", z.get("blend", default_margin))), 1e-3)
        weight = float(z.get("weight", 1.0))
        if z.get("polygon"):
            sd = _sd_polygon_2d(gx, gz, z["polygon"])
        elif z.get("size"):
            c = z["center"]
            w, d = _pad_dims(z)
            sd = sd_obb_2d(gx, gz, c[0], c[-1], w / 2.0, d / 2.0, float(z.get("yaw", 0.0)))
        elif z.get("radius") is not None and z.get("center"):
            c = z["center"]
            sd = np.hypot(gx - float(c[0]), gz - float(c[-1])) - float(z["radius"])
        else:
            continue
        w_mask = (1.0 - _smoothstep(sd / margin)) * weight
        mask = np.maximum(mask, w_mask)

    for pad in pads or []:
        c = pad.get("center")
        if not c:
            continue
        w, d = _pad_dims(pad)
        yaw = float(pad.get("yaw", 0.0))
        margin = max(float(pad.get("margin", pad.get("blend", default_margin))), 1e-3)
        sd = sd_obb_2d(gx, gz, c[0], c[-1], w / 2.0, d / 2.0, yaw)
        w_mask = 1.0 - _smoothstep(sd / margin)
        mask = np.maximum(mask, w_mask)

    for road in roads or []:
        pts = road.get("points") or []
        if not pts:
            continue
        half_w = float(road.get("width", 12.0)) / 2.0
        margin = max(float(road.get("margin", road.get("shoulder", default_margin))), 1e-3)
        dist, _, _ = sd_polyline_2d(gx, gz, pts)
        sd = dist - half_w
        w_mask = 1.0 - _smoothstep(sd / margin)
        mask = np.maximum(mask, w_mask)

    return np.clip(mask, 0.0, 1.0).astype(np.float32)


def _pad_ground_samples(h, cell, cx, cz, w, d, yaw, origin=None, center=(0.0, 0.0)):
    """Sample ground heights across an oriented pad footprint cleanly even on coarse grids."""
    hx, hz = w / 2.0, d / 2.0
    rad = math.radians(yaw)
    c, sn = math.cos(rad), math.sin(rad)
    if yaw % 90.0 == 0.0:
        c, sn = float(round(c)), float(round(sn))
    nu = max(3, int(math.ceil(w / max(cell * 0.5, 1.0))) + 1)
    nv = max(3, int(math.ceil(d / max(cell * 0.5, 1.0))) + 1)
    us = np.linspace(-hx, hx, nu)
    vs = np.linspace(-hz, hz, nv)
    uu, vv = np.meshgrid(us, vs, indexing="ij")
    # world = R @ [u, v] + [cx, cz]
    wx = cx + c * uu + sn * vv
    wz = cz - sn * uu + c * vv
    return _sample_bilinear(h, wx.ravel(), wz.ravel(), cell, origin=origin, center=center)


def _resolve_pad_height(pad, foot_vals):
    explicit_h = pad.get("height")
    mode = pad.get("mode") or ("fixed" if explicit_h is not None else "mean")
    min_g = float(np.min(foot_vals))
    max_g = float(np.max(foot_vals))
    if mode == "fixed" and explicit_h is not None:
        target_h = float(explicit_h)
    elif explicit_h is not None and pad.get("mode") is None:
        target_h = float(explicit_h)
    elif mode == "min":
        target_h = min_g
    elif mode == "max":
        target_h = max_g
    elif mode == "median":
        target_h = float(np.median(foot_vals))
    else:
        target_h = float(np.mean(foot_vals))
    return target_h, mode, min_g, max_g


def stamp_building_pads(h, cell, pads, origin=None, center=(0.0, 0.0)):
    """Level oriented SDF building pads onto heightmap h with smooth exterior skirts.

    Returns `(h_out, pad_reports)`.
    """
    out = np.array(h, dtype=np.float64, copy=True)
    if not pads:
        return out, []
    gx, gz = _grid_xz(out.shape, cell, origin=origin, center=center)
    reports = []

    for idx, pad in enumerate(pads):
        c = pad.get("center")
        if not c:
            continue
        cx, cz = float(c[0]), float(c[-1])
        w, d = _pad_dims(pad)
        yaw = float(pad.get("yaw", 0.0))
        blend = max(float(pad.get("blend", 12.0)), 1e-3)
        foot_vals = _pad_ground_samples(out, cell, cx, cz, w, d, yaw, origin=origin, center=center)
        target_h, mode, min_g, max_g = _resolve_pad_height(pad, foot_vals)

        sd = sd_obb_2d(gx, gz, cx, cz, w / 2.0, d / 2.0, yaw)
        alpha = 1.0 - _smoothstep(sd / blend)
        out = out * (1.0 - alpha) + target_h * alpha

        reports.append({
            "id": pad.get("name") or f"pad_{idx + 1}",
            "center": [round(cx, 3), round(cz, 3)],
            "size": [round(w, 3), round(d, 3)],
            "yaw": round(yaw, 3),
            "mode": mode,
            "height": round(target_h, 4),
            "min_ground": round(min_g, 4),
            "max_ground": round(max_g, 4),
            "max_drop": round(max(0.0, target_h - min_g), 4),
            "max_cut": round(max(0.0, max_g - target_h), 4),
        })

    return out, reports


def generate_foundation_skirts(
    h_before,
    cell,
    pads,
    origin=None,
    center=(0.0, 0.0),
    min_drop=0.5,
    bury=4.0,
    overhang=0.4,
    material="Slate",
    color=None,
):
    """Emit foundation plinth Part dicts where pad undersides would hover over sloped terrain."""
    base_color = list(color) if color is not None else [110, 108, 104]
    parts = []
    for idx, pad in enumerate(pads or []):
        c = pad.get("center")
        if not c:
            continue
        cx, cz = float(c[0]), float(c[-1])
        w, d = _pad_dims(pad)
        yaw = float(pad.get("yaw", 0.0))
        foot_vals = _pad_ground_samples(h_before, cell, cx, cz, w, d, yaw, origin=origin, center=center)
        pad_h, _, min_g, _ = _resolve_pad_height(pad, foot_vals)

        drop = pad_h - min_g
        if drop < float(min_drop):
            continue
        top_y = pad_h
        bot_y = min_g - float(bury)
        skirt_h = max(0.5, top_y - bot_y)
        mid_y = (top_y + bot_y) / 2.0
        name = pad.get("name") or f"Pad{idx + 1}"
        parts.append({
            "name": f"{name}_FoundationSkirt",
            "pos": [round(cx, 3), round(mid_y, 3), round(cz, 3)],
            "size": [round(w + 2.0 * overhang, 3), round(skirt_h, 3), round(d + 2.0 * overhang, 3)],
            "rot": _turn_matrix_py(yaw),
            "material": material,
            "color": list(base_color),
            "collide": True,
            "role": "foundation_skirt",
        })
    return parts


def generate_retaining_walls(
    h_before,
    cell,
    pads,
    origin=None,
    center=(0.0, 0.0),
    min_drop=1.5,
    thickness=2.0,
    bury=3.0,
    coping=True,
    material="Cobblestone",
    color=None,
):
    """Emit perimeter retaining walls (and optional coping caps) on downhill pad edges."""
    base_color = list(color) if color is not None else [128, 124, 118]
    cap_color = [min(255, int(v * 1.15)) for v in base_color]
    parts = []

    for idx, pad in enumerate(pads or []):
        c = pad.get("center")
        if not c:
            continue
        cx, cz = float(c[0]), float(c[-1])
        w, d = _pad_dims(pad)
        yaw = float(pad.get("yaw", 0.0))
        hx, hz = w / 2.0, d / 2.0
        foot_vals = _pad_ground_samples(h_before, cell, cx, cz, w, d, yaw, origin=origin, center=center)
        pad_h, _, _, _ = _resolve_pad_height(pad, foot_vals)

        rad = math.radians(yaw)
        cs, sn = math.cos(rad), math.sin(rad)
        if yaw % 90.0 == 0.0:
            cs, sn = float(round(cs)), float(round(sn))
        rot_m = _turn_matrix_py(yaw)
        name = pad.get("name") or f"Pad{idx + 1}"

        # (edge_tag, local_center_u, local_center_v, size_x_local, size_z_local, sample_along_u)
        edges = [
            ("North", 0.0, -hz - thickness * 0.5, w + thickness * 2.0, thickness, True),
            ("South", 0.0, hz + thickness * 0.5, w + thickness * 2.0, thickness, True),
            ("West", -hx - thickness * 0.5, 0.0, thickness, d, False),
            ("East", hx + thickness * 0.5, 0.0, thickness, d, False),
        ]
        for edge_tag, lu, lv, sx_loc, sz_loc, along_u in edges:
            span = sx_loc if along_u else sz_loc
            ns = max(5, int(math.ceil(span / max(float(cell), 2.0))) + 1)
            offs = np.linspace(-span / 2.0, span / 2.0, ns)
            su = lu + offs if along_u else np.full(ns, lu)
            sv = np.full(ns, lv) if along_u else lv + offs
            # Place just outside the wall face to capture downhill slope
            out_u = su + (0.0 if along_u else math.copysign(thickness * 0.6, lu))
            out_v = sv + (math.copysign(thickness * 0.6, lv) if along_u else 0.0)
            wx = cx + cs * out_u + sn * out_v
            wz = cz - sn * out_u + cs * out_v
            edge_gs = _sample_bilinear(h_before, wx, wz, cell, origin=origin, center=center)
            edge_min = float(np.min(edge_gs))
            drop = pad_h - edge_min
            if drop < float(min_drop):
                continue

            top_y = pad_h + float(pad.get("parapet", 0.0))
            bot_y = edge_min - float(bury)
            wall_h = max(0.5, top_y - bot_y)
            mid_y = (top_y + bot_y) / 2.0
            px = cx + cs * lu + sn * lv
            pz = cz - sn * lu + cs * lv

            parts.append({
                "name": f"{name}_{edge_tag}RetainingWall",
                "pos": [round(px, 3), round(mid_y, 3), round(pz, 3)],
                "size": [round(sx_loc, 3), round(wall_h, 3), round(sz_loc, 3)],
                "rot": rot_m,
                "material": material,
                "color": list(base_color),
                "collide": True,
                "role": "retaining_wall",
            })
            if coping:
                cap_sx = sx_loc + (0.0 if along_u else 0.5)
                cap_sz = sz_loc + (0.5 if along_u else 0.0)
                parts.append({
                    "name": f"{name}_{edge_tag}RetainingCoping",
                    "pos": [round(px, 3), round(top_y + 0.3, 3), round(pz, 3)],
                    "size": [round(cap_sx, 3), 0.6, round(cap_sz, 3)],
                    "rot": rot_m,
                    "material": "Slate",
                    "color": list(cap_color),
                    "collide": True,
                    "role": "retaining_coping",
                })

    return parts


def _densify_road_stations(h, cell, road, origin=None, center=(0.0, 0.0)):
    """Densify road polyline and apply longitudinal smoothing + max-grade clamping."""
    pts = road.get("points") or []
    if len(pts) < 2:
        return [], 0.0
    ds = max(1.0, min(float(cell) * 0.5, 4.0))
    raw_3d = []
    drape = bool(road.get("drape", False))
    has_y = all(len(p) >= 3 for p in pts) and not drape

    for i in range(len(pts) - 1):
        p0, p1 = pts[i], pts[i + 1]
        x0, z0 = float(p0[0]), float(p0[-1])
        x1, z1 = float(p1[0]), float(p1[-1])
        y0 = float(p0[1]) if has_y else _sample_bilinear(h, x0, z0, cell, origin=origin, center=center)
        y1 = float(p1[1]) if has_y else _sample_bilinear(h, x1, z1, cell, origin=origin, center=center)
        seg_len = math.hypot(x1 - x0, z1 - z0)
        steps = max(1, int(math.ceil(seg_len / ds)))
        for k in range(steps):
            if i > 0 and k == 0:
                continue
            t = k / steps
            sx, sz = x0 + (x1 - x0) * t, z0 + (z1 - z0) * t
            sy = y0 + (y1 - y0) * t if has_y else _sample_bilinear(h, sx, sz, cell, origin=origin, center=center)
            raw_3d.append([sx, sy, sz])
    lx, lz = float(pts[-1][0]), float(pts[-1][-1])
    ly = float(pts[-1][1]) if has_y else _sample_bilinear(h, lx, lz, cell, origin=origin, center=center)
    raw_3d.append([lx, ly, lz])

    ys = np.array([p[1] for p in raw_3d], dtype=np.float64)
    pin_ends = bool(road.get("pin_ends", True))
    smooth_passes = int(road.get("smooth_passes", 3))
    if len(ys) >= 3 and smooth_passes > 0:
        for _ in range(smooth_passes):
            nxt = ys.copy()
            nxt[1:-1] = 0.25 * ys[:-2] + 0.5 * ys[1:-1] + 0.25 * ys[2:]
            if not pin_ends:
                nxt[0] = 0.5 * ys[0] + 0.5 * ys[1]
                nxt[-1] = 0.5 * ys[-2] + 0.5 * ys[-1]
            ys = nxt

    max_grade = road.get("max_grade", 0.18)
    seg_dists = [
        math.hypot(raw_3d[i + 1][0] - raw_3d[i][0], raw_3d[i + 1][2] - raw_3d[i][2])
        for i in range(len(raw_3d) - 1)
    ]
    if max_grade is not None and float(max_grade) > 0 and len(ys) >= 2:
        mg = float(max_grade)
        # Forward + backward envelope pass guarantees every segment satisfies |dy| <= mg * seg_dist
        for i in range(len(ys) - 1):
            lim = mg * max(seg_dists[i], 1e-6)
            ys[i + 1] = float(np.clip(ys[i + 1], ys[i] - lim, ys[i] + lim))
        if pin_ends:
            ys[-1] = float(raw_3d[-1][1])
        for i in range(len(ys) - 2, -1, -1):
            lim = mg * max(seg_dists[i], 1e-6)
            ys[i] = float(np.clip(ys[i], ys[i + 1] - lim, ys[i + 1] + lim))

    actual_grade = 0.0
    for i, d_step in enumerate(seg_dists):
        if d_step > 1e-6:
            actual_grade = max(actual_grade, abs(ys[i + 1] - ys[i]) / d_step)

    for i in range(len(raw_3d)):
        raw_3d[i][1] = float(ys[i])
    return raw_3d, actual_grade


def stamp_roadbeds(h, cell, roads, origin=None, center=(0.0, 0.0)):
    """Flatten cross-slope and grade-smooth cut/fill road corridors into heightmap h.

    Returns `(h_out, road_reports)`.
    """
    out = np.array(h, dtype=np.float64, copy=True)
    if not roads:
        return out, []
    gx, gz = _grid_xz(out.shape, cell, origin=origin, center=center)
    reports = []

    for idx, road in enumerate(roads):
        stations, max_grade_actual = _densify_road_stations(out, cell, road, origin=origin, center=center)
        if len(stations) < 2:
            continue
        width = float(road.get("width", 12.0))
        half_w = width / 2.0
        shoulder = max(float(road.get("shoulder", max(6.0, width * 0.5))), 1e-3)
        dist, _, target_y = sd_polyline_2d(gx, gz, stations)
        in_road = dist <= (half_w + shoulder)
        if np.any(in_road):
            t_blend = np.where(dist <= half_w, 0.0, (dist - half_w) / shoulder)
            alpha = 1.0 - _smoothstep(t_blend)
            out = out * (1.0 - alpha) + target_y * alpha

        length = sum(
            math.hypot(stations[i + 1][0] - stations[i][0], stations[i + 1][2] - stations[i][2])
            for i in range(len(stations) - 1)
        )
        ys = [p[1] for p in stations]
        reports.append({
            "id": road.get("name") or f"road_{idx + 1}",
            "width": round(width, 2),
            "shoulder": round(shoulder, 2),
            "length": round(length, 2),
            "min_y": round(min(ys), 3),
            "max_y": round(max(ys), 3),
            "max_grade": round(max_grade_actual, 4),
        })

    return out, reports


def _axis_tile_ranges(n_pts, tile_intervals, overlap):
    if n_pts <= 1:
        return [(0, 0)]
    if n_pts - 1 <= tile_intervals:
        return [(0, n_pts - 1)]
    ov = max(0, min(int(overlap), tile_intervals - 2))
    stride = max(2, tile_intervals - ov)
    ranges = []
    i0 = 0
    while True:
        i1 = min(n_pts - 1, i0 + tile_intervals)
        ranges.append((i0, i1))
        if i1 >= n_pts - 1:
            break
        nxt = i0 + stride
        if nxt >= n_pts - 1:
            nxt = max(i0 + 1, i1 - ov)
        i0 = nxt
    return ranges


def tile_heightmap(hm_data, out_dir, prefix="terrain", tile_studs=1024.0, overlap=1, center=None):
    """Split a large heightmap dict into seamless overlapping `.hm.json` tiles + `.tiles.json` manifest.

    Adjacent tiles share `overlap + 1` identical sample columns along shared boundaries so
    there are zero seams across tile edges while keeping every tile under Roblox's 250k cap.
    """
    nx = int(hm_data["nx"])
    nz = int(hm_data["nz"])
    step = float(hm_data["step"])
    heights = np.asarray(hm_data["heights"], dtype=np.float64).reshape(nx, nz)
    paint_str = hm_data.get("paint")
    roles = hm_data.get("roles")
    paint_grid = None
    if isinstance(paint_str, str) and len(paint_str) == nx * nz:
        paint_grid = np.frombuffer(paint_str.encode("ascii"), dtype=np.uint8).reshape(nx, nz)

    total_w = (nx - 1) * step
    total_d = (nz - 1) * step
    ctr = list(center) if center is not None else [0.0, 0.0, 0.0]
    if len(ctr) == 2:
        ctr = [float(ctr[0]), 0.0, float(ctr[1])]
    cx, cy, cz = float(ctr[0]), float(ctr[1]), float(ctr[2])
    x0 = cx - total_w / 2.0
    z0 = cz - total_d / 2.0

    tile_intervals = max(4, int(round(float(tile_studs) / step)))
    ov = max(0, int(overlap))
    x_ranges = _axis_tile_ranges(nx, tile_intervals, ov)
    z_ranges = _axis_tile_ranges(nz, tile_intervals, ov)

    os.makedirs(out_dir, exist_ok=True)
    tiles = []
    for r, (ix0, ix1) in enumerate(x_ranges):
        for c, (iz0, iz1) in enumerate(z_ranges):
            tnx = ix1 - ix0 + 1
            tnz = iz1 - iz0 + 1
            tx0 = x0 + ix0 * step
            tx1 = x0 + ix1 * step
            tz0 = z0 + iz0 * step
            tz1 = z0 + iz1 * step
            tw = round(tx1 - tx0, 4)
            td = round(tz1 - tz0, 4)
            tcx = round((tx0 + tx1) / 2.0, 4)
            tcz = round((tz0 + tz1) / 2.0, 4)

            sub_h = heights[ix0 : ix1 + 1, iz0 : iz1 + 1]
            tid = f"r{r}_c{c}"
            fname = f"{prefix}_{tid}.hm.json"
            fpath = os.path.join(out_dir, fname)
            tile_payload = {
                "nx": tnx,
                "nz": tnz,
                "step": step,
                "relief": round(float(sub_h.max()) if sub_h.size else 0.0, 2),
                "seed": hm_data.get("seed", 0),
                "tile_id": tid,
                "heights": [round(float(v), 2) for v in sub_h.ravel()],
            }
            if paint_grid is not None and roles is not None:
                tile_payload["roles"] = roles
                tile_payload["paint"] = paint_grid[ix0 : ix1 + 1, iz0 : iz1 + 1].tobytes().decode("ascii")
                for extra in ("climate", "imagery"):
                    if extra in hm_data:
                        tile_payload[extra] = hm_data[extra]
            with open(fpath, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(tile_payload, fh, separators=(",", ":"))

            tiles.append({
                "id": tid,
                "row": r,
                "col": c,
                "center": [tcx, cy, tcz],
                "size": [tw, td],
                "nx": tnx,
                "nz": tnz,
                "step": step,
                "ix0": ix0,
                "ix1": ix1,
                "iz0": iz0,
                "iz1": iz1,
                "file": fname,
            })

    manifest_path = os.path.join(out_dir, f"{prefix}.tiles.json")
    manifest = {
        "tiled": True,
        "format": "parallax_tiled_heightmap_v1",
        "prefix": prefix,
        "nx": nx,
        "nz": nz,
        "step": step,
        "size": [round(total_w, 4), round(total_d, 4)],
        "center": [cx, cy, cz],
        "tile_studs": float(tile_studs),
        "overlap": ov,
        "tiles": tiles,
    }
    if roles is not None:
        manifest["roles"] = roles
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")
    manifest["manifest_file"] = manifest_path.replace(os.sep, "/")
    return manifest


def apply_spec_to_heightmap(h, cell, spec, origin=None, center=(0.0, 0.0)):
    """Apply pads + roadbeds and derive hillside foundation skirts + retaining walls."""
    h_before = np.asarray(h, dtype=np.float64)
    pads = spec.get("pads") or []
    roads = spec.get("roads") or []

    skirts = generate_foundation_skirts(h_before, cell, pads, origin=origin, center=center)
    walls = generate_retaining_walls(h_before, cell, pads, origin=origin, center=center)
    h_out, pad_reports = stamp_building_pads(h_before, cell, pads, origin=origin, center=center)
    h_out, road_reports = stamp_roadbeds(h_out, cell, roads, origin=origin, center=center)

    return h_out, {
        "pads": pad_reports,
        "roads": road_reports,
        "skirts": skirts,
        "retaining_walls": walls,
    }


def _flag_value(argv, flag, default=None):
    if flag in argv:
        idx = argv.index(flag)
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return default


def main(argv):
    if not argv:
        print(json.dumps({
            "status": "fail",
            "summary": "usage: terrain_stamp.py <stamp|mask|tile> ...",
            "next_action": "run `python kit/world/terrain_stamp.py stamp <hm.json> --spec <spec.json> --out <out.hm.json>`",
        }))
        return 1

    cmd = argv[0]
    if cmd == "stamp" and len(argv) >= 2:
        hm_path = argv[1]
        spec_path = _flag_value(argv, "--spec")
        out_path = _flag_value(argv, "--out")
        parts_out = _flag_value(argv, "--parts-out")
        if not spec_path or not out_path:
            print(json.dumps({"status": "fail", "summary": "stamp requires --spec <spec.json> and --out <out.hm.json>"}))
            return 1
        with open(hm_path, encoding="utf-8") as fh:
            hm = json.load(fh)
        spec = load_stamp_spec(spec_path)
        nx, nz, cell = int(hm["nx"]), int(hm["nz"]), float(hm["step"])
        h_in = np.asarray(hm["heights"], dtype=np.float64).reshape(nx, nz)
        h_out, meta = apply_spec_to_heightmap(h_in, cell, spec)
        out_hm = dict(hm)
        out_hm["heights"] = [round(float(v), 2) for v in h_out.ravel()]
        out_hm["relief"] = round(float(h_out.max()) if h_out.size else 0.0, 2)
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(out_hm, fh, separators=(",", ":"))
        if parts_out:
            os.makedirs(os.path.dirname(parts_out) or ".", exist_ok=True)
            with open(parts_out, "w", encoding="utf-8", newline="\n") as fh:
                json.dump({"parts": meta["skirts"] + meta["retaining_walls"], **meta}, fh, indent=2)
        print(json.dumps({
            "status": "pass",
            "out": out_path.replace(os.sep, "/"),
            "pads": len(meta["pads"]),
            "roads": len(meta["roads"]),
            "skirts": len(meta["skirts"]),
            "retaining_walls": len(meta["retaining_walls"]),
        }))
        return 0

    if cmd == "mask" and len(argv) >= 2:
        spec_path = argv[1]
        n = int(_flag_value(argv, "--n", "129"))
        step = float(_flag_value(argv, "--step", "4"))
        out_path = _flag_value(argv, "--out")
        spec = load_stamp_spec(spec_path)
        mask = build_erosion_mask(n, step, pads=spec["pads"], roads=spec["roads"], zones=spec["zones"])
        payload = {
            "n": n,
            "step": step,
            "protected_pct": round(float((mask > 0.5).mean() * 100.0), 2),
            "mask": [round(float(v), 3) for v in mask.ravel()],
        }
        if out_path:
            os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
            with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(payload, fh, separators=(",", ":"))
        print(json.dumps({"status": "pass", "n": n, "step": step, "protected_pct": payload["protected_pct"]}))
        return 0

    if cmd == "tile" and len(argv) >= 2:
        hm_path = argv[1]
        out_dir = _flag_value(argv, "--out-dir", os.path.dirname(hm_path) or ".")
        prefix = _flag_value(argv, "--prefix", os.path.splitext(os.path.splitext(os.path.basename(hm_path))[0])[0])
        tile_studs = float(_flag_value(argv, "--tile-studs", "1024"))
        overlap = int(_flag_value(argv, "--overlap", "1"))
        with open(hm_path, encoding="utf-8") as fh:
            hm = json.load(fh)
        manifest = tile_heightmap(hm, out_dir, prefix=prefix, tile_studs=tile_studs, overlap=overlap)
        print(json.dumps({
            "status": "pass",
            "manifest": manifest["manifest_file"],
            "tile_count": len(manifest["tiles"]),
            "size": manifest["size"],
        }))
        return 0

    print(json.dumps({"status": "fail", "summary": f"unknown terrain_stamp command {cmd!r}"}))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
