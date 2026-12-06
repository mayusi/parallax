"""hlod_baker.py — True per-cell merged HLOD proxy MeshParts + baked PBR skyline atlas.

Replaces raw per-building far-distance Part soup with merged per-cell silhouette proxy meshes
kept strictly under `max_tris` (default 2000 tris) and `<= 2048` studs per axis, preserving
prominent tall spires/towers and sloped WedgePart roofs, mapped onto a shared skyline atlas
(`hlod_skyline_atlas.png`, `hlod_skyline_normal.png`, `hlod_skyline_roughness.png`), with
optional unified far-horizon ring proxies via `kit/world/hlod.py`.
"""

import base64
import importlib.util
import json
import math
import os
import struct
import sys
import zlib

import numpy as np


MAX_TRIS = 2000
MAX_MESH_SIDE = 2048.0

_HORIZON_MOD = None

_MATERIAL_ROUGHNESS = {
    "glass": 0.22,
    "ice": 0.24,
    "neon": 0.25,
    "foil": 0.32,
    "metal": 0.35,
    "diamondplate": 0.38,
    "smoothplastic": 0.42,
    "marble": 0.44,
    "granite": 0.48,
    "plastic": 0.56,
    "corrodedmetal": 0.62,
    "wood": 0.68,
    "woodplanks": 0.70,
    "fabric": 0.76,
    "brick": 0.80,
    "concrete": 0.82,
    "asphalt": 0.82,
    "pavement": 0.82,
    "slate": 0.84,
    "cobblestone": 0.85,
    "sandstone": 0.85,
    "limestone": 0.84,
    "basalt": 0.86,
    "rock": 0.86,
    "crackedlava": 0.84,
    "grass": 0.88,
    "leafygrass": 0.88,
    "ground": 0.90,
    "mud": 0.86,
    "sand": 0.90,
    "snow": 0.86,
    "salt": 0.88,
    "glacier": 0.40,
}


def _load_horizon_hlod():
    """Load sibling kit/world/hlod.py cleanly without modifying it."""
    global _HORIZON_MOD
    if _HORIZON_MOD is not None:
        return _HORIZON_MOD
    here = os.path.dirname(os.path.abspath(__file__))
    hlod_path = os.path.join(here, "hlod.py")
    spec = importlib.util.spec_from_file_location("kit_world_hlod_horizon", hlod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _HORIZON_MOD = mod
    return mod


def _write_png(path, img):
    arr = np.ascontiguousarray(img, dtype=np.uint8)
    h, w = arr.shape[:2]
    color_type = 2
    rows = arr.reshape(h, w * 3)
    raw = b"".join(b"\x00" + rows[y].tobytes() for y in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6))
            + chunk(b"IEND", b"")
        )


def _rot(part):
    r = part.get("rot")
    return np.eye(3, dtype=np.float64) if r is None else np.asarray(r, dtype=np.float64)


def _part_aabb(part):
    pos = np.asarray(part.get("pos") or [0.0, 0.0, 0.0], dtype=np.float64)
    half = np.asarray(part.get("size") or [1.0, 1.0, 1.0], dtype=np.float64) * 0.5
    ext = np.abs(_rot(part)) @ half
    return pos - ext, pos + ext


def _is_wedge(part):
    return part.get("class") == "WedgePart" or part.get("shape") == "Wedge"


def _estimate_tris(part):
    if part.get("tris") is not None:
        return int(part["tris"])
    if _is_wedge(part):
        return 8
    return 12


def _part_roughness(part):
    if part.get("roughness") is not None:
        return float(np.clip(float(part["roughness"]), 0.05, 1.0))
    mat = str(part.get("material") or "").strip().lower()
    return _MATERIAL_ROUGHNESS.get(mat, 0.76)


def partition_world_cells(world_data, cell_size=256.0, min_part_size=2.0):
    """Group visible architectural world parts into `(cx, cz)` grid cells."""
    cs = float(cell_size)
    buckets = {}
    source_parts = 0
    source_tris = 0

    for part in world_data.get("parts") or []:
        if part.get("backdrop"):
            continue
        if float(part.get("transparency") or 0.0) >= 0.99:
            continue
        sz = part.get("size") or [0.0, 0.0, 0.0]
        if max(float(v) for v in sz) < float(min_part_size):
            continue
        pos = part.get("pos") or [0.0, 0.0, 0.0]
        cx = int(math.floor(float(pos[0]) / cs))
        cz = int(math.floor(float(pos[2]) / cs))
        key = f"cell_{cx}_{cz}"
        buckets.setdefault(key, {"cell": [cx, cz], "parts": []})["parts"].append(part)
        source_parts += 1
        source_tris += _estimate_tris(part)

    return buckets, {"source_parts": source_parts, "source_tris": source_tris, "cell_size": cs}


def _synthesize_tile_relief(th, tw, is_horizon, tier_count):
    """Synthesize a subtle architectural facade or mountain ridge heightfield for normal/roughness maps."""
    yy = np.linspace(0.0, 1.0, th, dtype=np.float64)[:, None]
    xx = np.linspace(0.0, 1.0, tw, dtype=np.float64)[None, :]
    if is_horizon:
        # Broad ridge striations for distant mountain horizons
        h = (
            0.45 * np.sin(xx * math.pi * 6.0 + yy * math.pi * 2.5)
            + 0.30 * np.cos(xx * math.pi * 11.0 - yy * math.pi * 3.5)
            + 0.25 * (1.0 - yy)
        )
        strength = 0.28
    else:
        # Architectural floor bands (cornices) + vertical bay pilasters
        bands = max(3, min(10, int(tier_count)))
        bays = max(4, min(12, bands + 2))
        h = (
            0.55 * np.sin(yy * math.pi * 2.0 * bands)
            + 0.30 * np.cos(xx * math.pi * 2.0 * bays)
            + 0.15 * np.sin((xx * bays + yy * bands) * math.pi)
        )
        strength = 0.32

    gy, gx = np.gradient(h)
    nx = -gx * strength
    ny = -gy * strength
    nz = np.ones_like(h)
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    nx *= inv_len
    ny *= inv_len
    nz *= inv_len

    normal_tile = np.stack(
        [
            np.clip(128.0 + nx * 127.0, 0.0, 255.0),
            np.clip(128.0 + ny * 127.0, 0.0, 255.0),
            np.clip(128.0 + nz * 127.0, 128.0, 255.0),
        ],
        axis=-1,
    ).astype(np.uint8)
    return h, normal_tile


def bake_skyline_atlas(cell_buckets, out_path=None, atlas_size=512, normal_path=None, roughness_path=None):
    """Pack per-cell skyline color, normal, and roughness maps into shared PNG atlases.

    Returns `{atlas_size, cols, rows, tile_w, tile_h, uv_rects, image, file,
    normal_image, normal_file, roughness_image, roughness_file}`.
    """
    keys = sorted(cell_buckets.keys())
    n = max(1, len(keys))
    cols = max(1, int(math.ceil(math.sqrt(n))))
    rows = max(1, int(math.ceil(n / cols)))
    tile_w = max(8, atlas_size // cols)
    tile_h = max(8, atlas_size // rows)

    img = np.full((atlas_size, atlas_size, 3), 120, dtype=np.uint8)
    normal_img = np.zeros((atlas_size, atlas_size, 3), dtype=np.uint8)
    normal_img[:, :, 0] = 128
    normal_img[:, :, 1] = 128
    normal_img[:, :, 2] = 255
    roughness_img = np.full((atlas_size, atlas_size, 3), 194, dtype=np.uint8)
    uv_rects = {}

    for idx, key in enumerate(keys):
        bucket = cell_buckets[key]
        parts = bucket.get("parts") or []
        is_horizon = bucket.get("kind") == "horizon"

        if parts:
            # Sort parts vertically so lower parts color the base band and upper parts color the crown
            scored = sorted(
                parts,
                key=lambda p: (float((p.get("pos") or [0, 0, 0])[1]), float(np.prod(p.get("size") or [1, 1, 1]))),
            )
            mid = max(1, len(scored) // 2)
            lo_parts = scored[:mid]
            hi_parts = scored[mid:] or scored
            lo_cols = [np.array(p.get("color") or [128, 124, 118], dtype=np.float64) for p in lo_parts]
            hi_cols = [np.array(p.get("color") or [96, 98, 108], dtype=np.float64) for p in hi_parts]
            c_low = np.mean(lo_cols, axis=0)
            c_high = np.mean(hi_cols, axis=0)
            r_low = float(np.mean([_part_roughness(p) for p in lo_parts]))
            r_high = float(np.mean([_part_roughness(p) for p in hi_parts]))
            tier_count = max(3, min(10, int(round(math.sqrt(len(parts))))))
        else:
            base_col = np.array(bucket.get("color") or [108, 118, 134], dtype=np.float64)
            c_low = np.clip(base_col * 0.82, 0, 255)
            c_high = np.clip(base_col * 1.12, 0, 255)
            r_low = float(bucket.get("roughness", 0.88))
            r_high = float(np.clip(r_low - 0.08, 0.1, 1.0))
            tier_count = 4

        r = idx // cols
        c = idx % cols
        x0, y0 = c * tile_w, r * tile_h
        x1, y1 = min(atlas_size, x0 + tile_w), min(atlas_size, y0 + tile_h)
        th, tw = y1 - y0, x1 - x0

        h_field, normal_tile = _synthesize_tile_relief(th, tw, is_horizon, tier_count)
        grad = np.linspace(0.0, 1.0, th, dtype=np.float64)[:, None, None]
        tile_rgb = c_high[None, None, :] * (1.0 - grad) + c_low[None, None, :] * grad
        tile_rgb = tile_rgb + h_field[:, :, None] * 5.0
        img[y0:y1, x0:x1] = np.clip(tile_rgb, 0, 255).astype(np.uint8)

        normal_img[y0:y1, x0:x1] = normal_tile

        r_grad = np.linspace(r_high, r_low, th, dtype=np.float64)[:, None]
        r_tile = np.clip((r_grad + h_field * 0.04) * 255.0, 8.0, 250.0).astype(np.uint8)
        roughness_img[y0:y1, x0:x1] = np.repeat(r_tile[:, :, None], 3, axis=2)

        uv_rects[key] = [
            round(x0 / atlas_size, 6),
            round(1.0 - y1 / atlas_size, 6),
            round(x1 / atlas_size, 6),
            round(1.0 - y0 / atlas_size, 6),
        ]

    file_out = None
    normal_out = None
    roughness_out = None
    if out_path:
        out_dir = os.path.dirname(out_path) or "."
        n_path = normal_path or os.path.join(out_dir, "hlod_skyline_normal.png")
        r_path = roughness_path or os.path.join(out_dir, "hlod_skyline_roughness.png")
        _write_png(out_path, img)
        _write_png(n_path, normal_img)
        _write_png(r_path, roughness_img)
        file_out = out_path.replace(os.sep, "/")
        normal_out = n_path.replace(os.sep, "/")
        roughness_out = r_path.replace(os.sep, "/")

    return {
        "atlas_size": int(atlas_size),
        "cols": cols,
        "rows": rows,
        "tile_w": tile_w,
        "tile_h": tile_h,
        "uv_rects": uv_rects,
        "image": img,
        "file": file_out,
        "normal_image": normal_img,
        "normal_file": normal_out,
        "roughness_image": roughness_img,
        "roughness_file": roughness_out,
    }


def _emit_box_geom(center, size, rot, uv_rect, cull_bottom=True):
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    c000, c100 = (-hx, -hy, -hz), (hx, -hy, -hz)
    c010, c110 = (-hx, hy, -hz), (hx, hy, -hz)
    c001, c101 = (-hx, -hy, hz), (hx, -hy, hz)
    c011, c111 = (-hx, hy, hz), (hx, hy, hz)

    quads = [
        (c000, c010, c110, c100, False),  # -Z
        (c001, c101, c111, c011, False),  # +Z
        (c010, c011, c111, c110, True),   # +Y top
        (c000, c001, c011, c010, False),  # -X
        (c100, c110, c111, c101, False),  # +X
    ]
    if not cull_bottom:
        quads.append((c000, c100, c101, c001, False))

    u0, v0, u1, v1 = uv_rect
    pad_u = (u1 - u0) * 0.1
    pad_v = (v1 - v0) * 0.1
    ua, ub = u0 + pad_u, u1 - pad_u
    va, vb = v0 + pad_v, v1 - pad_v
    v_top = va + (vb - va) * 0.85
    v_bot = va + (vb - va) * 0.15

    verts, tris, uvs = [], [], []
    for a, b, c, d, is_top in quads:
        pts = (np.array([a, b, c, d], dtype=np.float64) @ rot.T) + center
        i0 = len(verts)
        for p in pts:
            verts.append(tuple(round(float(v), 4) for v in p))
        if is_top:
            uvs.extend([(ua, v_top), (ub, v_top), (ub, vb), (ua, vb)])
        else:
            uvs.extend([(ua, v_bot), (ua, v_top), (ub, v_top), (ub, v_bot)])
        tris.append((i0, i0 + 1, i0 + 2))
        tris.append((i0, i0 + 2, i0 + 3))
    return verts, tris, uvs


def _emit_wedge_geom(center, size, rot, uv_rect):
    """Emit a 6-tri bottom-culled Roblox WedgePart with complete outward-facing sloped roof."""
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    blf, brf = (-hx, -hy, -hz), (hx, -hy, -hz)
    blb, brb = (-hx, -hy, hz), (hx, -hy, hz)
    tlb, trb = (-hx, hy, hz), (hx, hy, hz)

    local_tris = np.array([
        [blb, brb, trb],  # +Z back (1)
        [blb, trb, tlb],  # +Z back (2)
        [blf, blb, tlb],  # -X left gable
        [brf, trb, brb],  # +X right gable
        [blf, tlb, trb],  # sloped roof (1)
        [blf, trb, brf],  # sloped roof (2)
    ], dtype=np.float64)
    w_tris = (local_tris.reshape(-1, 3) @ rot.T) + center

    u0, v0, u1, v1 = uv_rect
    pad_u = (u1 - u0) * 0.1
    pad_v = (v1 - v0) * 0.1
    ua, ub = u0 + pad_u, u1 - pad_u
    va, vb = v0 + pad_v, v1 - pad_v
    v_eave = va + (vb - va) * 0.65
    v_ridge = va + (vb - va) * 0.95

    local_uvs = [
        (ua, v_eave), (ub, v_eave), (ub, v_ridge),
        (ua, v_eave), (ub, v_ridge), (ua, v_ridge),
        (ua, v_eave), (ub, v_eave), (ub, v_ridge),
        (ua, v_eave), (ub, v_ridge), (ub, v_eave),
        (ua, v_eave), (ua, v_ridge), (ub, v_ridge),
        (ua, v_eave), (ub, v_ridge), (ub, v_eave),
    ]

    verts, tris, uvs = [], [], []
    for k in range(len(local_tris)):
        i0 = len(verts)
        for m in range(3):
            p = w_tris[k * 3 + m]
            verts.append(tuple(round(float(v), 4) for v in p))
            uu, vv = local_uvs[k * 3 + m]
            uvs.append((round(float(uu), 6), round(float(vv), 6)))
        tris.append((i0, i0 + 1, i0 + 2))
    return verts, tris, uvs


def _cluster_parts(parts, grid_step):
    """Merge parts falling into 3D spatial voxel buckets into combined AABB proxy parts."""
    clusters = {}
    for p in parts:
        pos = p.get("pos") or [0.0, 0.0, 0.0]
        key = (
            int(math.floor(float(pos[0]) / grid_step)),
            int(math.floor(float(pos[1]) / grid_step)),
            int(math.floor(float(pos[2]) / grid_step)),
        )
        lo, hi = _part_aabb(p)
        if key not in clusters:
            clusters[key] = [lo, hi]
        else:
            clusters[key][0] = np.minimum(clusters[key][0], lo)
            clusters[key][1] = np.maximum(clusters[key][1], hi)

    merged = []
    for lo, hi in clusters.values():
        size = np.maximum(hi - lo, 0.5)
        center = 0.5 * (lo + hi)
        merged.append({
            "name": "ProxyCluster",
            "class": "Part",
            "pos": center.tolist(),
            "size": size.tolist(),
            "rot": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        })
    return merged


def _separate_silhouette_features(parts):
    """Separate prominent tall spires/towers and sloped WedgePart roofs before box clustering.

    Returns `(spires, wedges, base_parts)` ordered by visual silhouette prominence.
    """
    if not parts:
        return [], [], []

    metrics = []
    tops = []
    heights = []
    for p in parts:
        lo, hi = _part_aabb(p)
        span = np.maximum(hi - lo, 0.1)
        top_y = float(hi[1])
        h = float(span[1])
        horiz = max(float(span[0]), float(span[2]))
        footprint = float(span[0]) * float(span[2])
        metrics.append((p, top_y, h, horiz, footprint))
        tops.append(top_y)
        heights.append(h)

    med_top = float(np.median(tops))
    med_h = float(np.median(heights))
    peak_thresh = med_top + max(12.0, 0.45 * med_h)

    spires = []
    wedges = []
    base_parts = []

    for p, top_y, h, horiz, footprint in metrics:
        if _is_wedge(p):
            wedges.append((top_y, footprint, h, p))
        else:
            is_tall_peak = top_y > peak_thresh
            is_tall_tower = h >= max(24.0, 1.8 * med_h) and top_y > med_top + 6.0
            is_slender_spire = h >= 20.0 and h >= 2.2 * max(1.0, horiz) and top_y > med_top + 6.0
            if is_tall_peak or is_tall_tower or is_slender_spire:
                spires.append((top_y, h, footprint, p))
            else:
                base_parts.append(p)

    spires.sort(key=lambda item: (-item[0], -item[1], -item[2]))
    wedges.sort(key=lambda item: (-item[0], -item[1], -item[2]))
    return [item[3] for item in spires], [item[3] for item in wedges], base_parts


def bake_cell_proxy(cell_key, parts, uv_rect, cell_size=256.0, max_tris=MAX_TRIS):
    """Build a centered, <= max_tris merged proxy mesh for a single cell bucket.

    Prominent spires/towers and sloped WedgePart roofs are separated before 3D box
    clustering so distant city skylines retain readable silhouettes and roof pitches.
    """
    if not parts:
        return None

    max_tris_i = max(10, int(max_tris))
    spires, wedges, base_parts = _separate_silhouette_features(parts)

    raw_tris = len(spires) * 10 + len(wedges) * 6 + len(base_parts) * 10
    if raw_tris <= max_tris_i:
        kept_spires = list(spires)
        kept_wedges = list(wedges)
        working_base = list(base_parts)
    else:
        spire_budget = max(1, int(max_tris_i * 0.25) // 10) if spires else 0
        kept_spires = spires[:spire_budget]
        overflow_spires = spires[spire_budget:]

        wedge_budget = max(1, int(max_tris_i * 0.30) // 6) if wedges else 0
        kept_wedges = wedges[:wedge_budget]
        overflow_wedges = wedges[wedge_budget:]

        # Keep triangle count strictly within max_tris_i while leaving room for base clusters if base exists
        rem_tris = max_tris_i - (len(kept_spires) * 10 + len(kept_wedges) * 6)
        base_pool = list(base_parts) + overflow_spires + overflow_wedges
        if base_pool and rem_tris < 10:
            while rem_tris < 10 and len(kept_wedges) > 1:
                base_pool.append(kept_wedges.pop())
                rem_tris += 6
            while rem_tris < 10 and len(kept_spires) > 1:
                base_pool.append(kept_spires.pop())
                rem_tris += 10

        max_base_boxes = max(0, rem_tris // 10)
        working_base = list(base_pool)
        if working_base and max_base_boxes > 0:
            grid_step = max(8.0, float(cell_size) / 16.0)
            while len(working_base) > max_base_boxes and grid_step <= MAX_MESH_SIDE:
                working_base = _cluster_parts(working_base, grid_step)
                grid_step *= 1.5
            if len(working_base) > max_base_boxes:
                working_base.sort(key=lambda p: -float(np.prod(p.get("size") or [1, 1, 1])))
                working_base = working_base[:max_base_boxes]
        else:
            working_base = []

    working = kept_spires + kept_wedges + working_base
    if not working:
        return None

    all_los, all_his = zip(*(_part_aabb(p) for p in working))
    min_pt = np.min(all_los, axis=0)
    max_pt = np.max(all_his, axis=0)
    extent = np.maximum(max_pt - min_pt, 0.1)
    # Clamp bounding span to Roblox's 2048-stud MeshPart axis limit if needed
    scale_down = 1.0
    if float(np.max(extent)) > MAX_MESH_SIDE:
        scale_down = MAX_MESH_SIDE / float(np.max(extent))
    anchor = 0.5 * (min_pt + max_pt)

    verts, tris, uvs = [], [], []
    emitted_spires = 0
    emitted_wedges = 0
    spire_count = len(kept_spires)
    wedge_end = spire_count + len(kept_wedges)

    for idx, p in enumerate(working):
        c = (np.asarray(p.get("pos") or [0, 0, 0], dtype=np.float64) - anchor) * scale_down
        sz = np.asarray(p.get("size") or [1, 1, 1], dtype=np.float64) * scale_down
        r = _rot(p)
        if _is_wedge(p):
            pv, pf, puv = _emit_wedge_geom(c, sz, r, uv_rect)
        else:
            pv, pf, puv = _emit_box_geom(c, sz, r, uv_rect, cull_bottom=True)
        if len(tris) + len(pf) > max_tris_i:
            break
        off = len(verts)
        verts.extend(pv)
        uvs.extend(puv)
        tris.extend((a + off, b + off, d + off) for a, b, d in pf)
        if idx < spire_count:
            emitted_spires += 1
        elif idx < wedge_end:
            emitted_wedges += 1

    v_arr = np.asarray(verts, dtype=np.float64)
    lo = v_arr.min(axis=0)
    hi = v_arr.max(axis=0)
    span = np.maximum(hi - lo, 0.1)
    world_center = anchor + 0.5 * (lo + hi)

    return {
        "cell_key": cell_key,
        "kind": "cell",
        "verts": verts,
        "tris": tris,
        "uvs": uvs,
        "tri_count": len(tris),
        "source_parts": len(parts),
        "merged_boxes": len(working),
        "preserved_spires": emitted_spires,
        "preserved_wedges": emitted_wedges,
        "anchor": [round(float(v), 3) for v in anchor],
        "center": [round(float(v), 3) for v in world_center],
        "size": [round(float(v), 3) for v in span],
        "bounds_lo": [round(float(v), 3) for v in lo],
        "bounds_hi": [round(float(v), 3) for v in hi],
        "uv_rect": uv_rect,
    }


def _bake_horizon_quarters(horizon_spec, uv_rects, out_dir):
    """Wrap kit/world/hlod.py ring() quarters into the same HLOD manifest & atlas."""
    hlod_mod = _load_horizon_hlod()
    prefix = str(horizon_spec.get("prefix") or "horizon")
    proxies = []
    descriptors = []

    for q in (1, 2, 3, 4):
        raw_verts, raw_tris = hlod_mod.ring(horizon_spec, q)
        lo_raw, hi_raw = hlod_mod.bounds(raw_verts)
        lo_arr = np.asarray(lo_raw, dtype=np.float64)
        hi_arr = np.asarray(hi_raw, dtype=np.float64)
        anchor = 0.5 * (lo_arr + hi_arr)
        span = np.maximum(hi_arr - lo_arr, 0.1)

        key = f"{prefix}_q{q}"
        uv_rect = uv_rects[key]
        u0, v0, u1, v1 = uv_rect
        pad_u = (u1 - u0) * 0.05
        pad_v = (v1 - v0) * 0.05
        ua, ub = u0 + pad_u, u1 - pad_u
        va, vb = v0 + pad_v, v1 - pad_v

        verts = []
        uvs = []
        n_verts = max(1, len(raw_verts) - 1)
        h_span = max(1.0, float(span[1]))
        for idx, (vx, vy, vz) in enumerate(raw_verts):
            verts.append((
                round(float(vx - anchor[0]), 4),
                round(float(vy - anchor[1]), 4),
                round(float(vz - anchor[2]), 4),
            ))
            t_u = idx / n_verts
            t_v = max(0.0, min(1.0, (float(vy) - float(lo_arr[1])) / h_span))
            uvs.append((
                round(float(ua + (ub - ua) * t_u), 6),
                round(float(va + (vb - va) * t_v), 6),
            ))

        v_arr = np.asarray(verts, dtype=np.float64)
        lo_c = v_arr.min(axis=0)
        hi_c = v_arr.max(axis=0)
        span_c = np.maximum(hi_c - lo_c, 0.1)

        proxy = {
            "cell_key": key,
            "kind": "horizon",
            "quadrant": q,
            "verts": verts,
            "tris": list(raw_tris),
            "uvs": uvs,
            "tri_count": len(raw_tris),
            "source_parts": 1,
            "merged_boxes": 1,
            "preserved_spires": 0,
            "preserved_wedges": 0,
            "anchor": [round(float(v), 3) for v in anchor],
            "center": [round(float(v), 3) for v in anchor],
            "size": [round(float(v), 3) for v in span_c],
            "bounds_lo": [round(float(v), 3) for v in lo_c],
            "bounds_hi": [round(float(v), 3) for v in hi_c],
            "uv_rect": uv_rect,
        }
        obj_file, mesh_file = _write_proxy_files(proxy, out_dir)
        proxies.append(proxy)
        descriptors.append({
            "Name": f"HLOD_{key}",
            "ClassName": "MeshPart",
            "kind": "horizon",
            "quadrant": q,
            "cell_key": key,
            "Properties": {
                "Anchored": True,
                "CanCollide": False,
                "CanQuery": False,
                "CanTouch": False,
                "CastShadow": False,
                "RenderFidelity": "Performance",
                "Size": {"Vector3": proxy["size"]},
                "InitialSize": {"Vector3": proxy["size"]},
                "CFrame": {"CFrame": {"position": proxy["anchor"], "orientation": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}},
            },
            "obj": obj_file,
            "meshJson": mesh_file,
            "tri_count": proxy["tri_count"],
            "uv_rect": proxy["uv_rect"],
        })

    return proxies, descriptors


def _write_proxy_files(proxy, out_dir):
    key = proxy["cell_key"]
    obj_path = os.path.join(out_dir, f"{key}.obj")
    mesh_path = os.path.join(out_dir, f"{key}.mesh.json")

    lines = [f"# hlod proxy {key}"]
    for vx, vy, vz in proxy["verts"]:
        lines.append(f"v {vx:.4f} {vy:.4f} {vz:.4f}")
    for u, v in proxy["uvs"]:
        lines.append(f"vt {u:.5f} {v:.5f}")
    for a, b, c in proxy["tris"]:
        ia, ib, ic = a + 1, b + 1, c + 1
        lines.append(f"f {ia}/{ia} {ib}/{ib} {ic}/{ic}")
    with open(obj_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")

    v_f32 = np.asarray(proxy["verts"], dtype="<f4")
    mesh_payload = {
        "format": "parallax_hlod_mesh_v1",
        "position": base64.b64encode(v_f32.tobytes()).decode("ascii"),
        "min": proxy["bounds_lo"],
        "max": proxy["bounds_hi"],
        "tris": proxy["tri_count"],
    }
    with open(mesh_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(mesh_payload, fh, separators=(",", ":"))
    return obj_path.replace(os.sep, "/"), mesh_path.replace(os.sep, "/")


def bake_world_hlod(world_data, out_dir, cell_size=256.0, max_tris=MAX_TRIS, atlas_size=512, horizon_spec=None):
    """Bake per-cell HLOD proxy meshes + PBR skyline atlases + optional horizon ring manifest."""
    buckets, stats = partition_world_cells(world_data, cell_size=cell_size)
    os.makedirs(out_dir, exist_ok=True)

    atlas_buckets = dict(buckets)
    if horizon_spec is not None:
        prefix = str(horizon_spec.get("prefix") or "horizon")
        h_color = horizon_spec.get("color") or [108, 118, 134]
        h_rough = float(horizon_spec.get("roughness", 0.88))
        for q in (1, 2, 3, 4):
            atlas_buckets[f"{prefix}_q{q}"] = {
                "kind": "horizon",
                "quadrant": q,
                "parts": [],
                "color": h_color,
                "roughness": h_rough,
            }

    atlas_path = os.path.join(out_dir, "hlod_skyline_atlas.png")
    atlas = bake_skyline_atlas(atlas_buckets, out_path=atlas_path, atlas_size=atlas_size)

    proxies = []
    descriptors = []
    proxy_tris = 0
    cell_count = 0

    for key in sorted(buckets):
        proxy = bake_cell_proxy(key, buckets[key]["parts"], atlas["uv_rects"][key], cell_size=cell_size, max_tris=max_tris)
        if not proxy or not proxy["tris"]:
            continue
        obj_file, mesh_file = _write_proxy_files(proxy, out_dir)
        proxy_tris += proxy["tri_count"]
        cell_count += 1
        proxies.append(proxy)
        cx, cz = buckets[key]["cell"]
        descriptors.append({
            "Name": f"HLOD_{key}",
            "ClassName": "MeshPart",
            "kind": "cell",
            "cell": [cx, cz],
            "cell_key": key,
            "cell_id": f"{cx}_{cz}",
            "Properties": {
                "Anchored": True,
                "CanCollide": False,
                "CanQuery": False,
                "CanTouch": False,
                "CastShadow": False,
                "RenderFidelity": "Performance",
                "Size": {"Vector3": proxy["size"]},
                "InitialSize": {"Vector3": proxy["size"]},
                "CFrame": {"CFrame": {"position": proxy["anchor"], "orientation": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}},
            },
            "obj": obj_file,
            "meshJson": mesh_file,
            "tri_count": proxy["tri_count"],
            "preserved_spires": proxy["preserved_spires"],
            "preserved_wedges": proxy["preserved_wedges"],
            "uv_rect": proxy["uv_rect"],
        })

    horizon_quarters = 0
    if horizon_spec is not None:
        h_proxies, h_descs = _bake_horizon_quarters(horizon_spec, atlas["uv_rects"], out_dir)
        for hp, hd in zip(h_proxies, h_descs):
            proxy_tris += hp["tri_count"]
            horizon_quarters += 1
            proxies.append(hp)
            descriptors.append(hd)

    src_tris = max(1, stats["source_tris"])
    manifest = {
        "format": "parallax_hlod_manifest_v1",
        "world": world_data.get("name") or "world",
        "atlas": atlas["file"],
        "atlas_normal": atlas["normal_file"],
        "atlas_roughness": atlas["roughness_file"],
        "atlases": {
            "color": atlas["file"],
            "normal": atlas["normal_file"],
            "roughness": atlas["roughness_file"],
        },
        "atlas_size": atlas["atlas_size"],
        "cell_size": stats["cell_size"],
        "max_tris": int(max_tris),
        "source_parts": stats["source_parts"],
        "source_tris": stats["source_tris"],
        "proxy_cells": cell_count,
        "horizon_quarters": horizon_quarters,
        "total_proxies": len(descriptors),
        "proxy_tris": proxy_tris,
        "reduction_ratio": round(src_tris / max(1, proxy_tris), 2),
        "descriptors": descriptors,
    }
    if horizon_spec is not None:
        manifest["horizon_spec"] = dict(horizon_spec)

    manifest_path = os.path.join(out_dir, "hlod_manifest.json")
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")

    return {"manifest": manifest, "manifest_file": manifest_path.replace(os.sep, "/"), "atlas": atlas, "proxies": proxies}


def main(argv):
    if not argv:
        print(json.dumps({
            "status": "fail",
            "summary": "usage: hlod_baker.py <compiled_world.json> [--out DIR] [--cell 256] [--max-tris 2000] [--horizon-spec JSON]",
        }))
        return 1
    path = argv[0]
    if not os.path.isfile(path):
        print(json.dumps({"status": "fail", "summary": f"no compiled world {path}"}))
        return 1
    out_dir = argv[argv.index("--out") + 1] if "--out" in argv else os.path.join("build", "worlds", "hlod")
    cell = float(argv[argv.index("--cell") + 1]) if "--cell" in argv else 256.0
    max_tris = int(argv[argv.index("--max-tris") + 1]) if "--max-tris" in argv else MAX_TRIS
    horizon_spec = None
    if "--horizon-spec" in argv:
        raw_spec = argv[argv.index("--horizon-spec") + 1]
        if os.path.isfile(raw_spec):
            with open(raw_spec, encoding="utf-8") as fh:
                horizon_spec = json.load(fh)
        else:
            horizon_spec = json.loads(raw_spec)
    with open(path, encoding="utf-8") as fh:
        world_data = json.load(fh)
    res = bake_world_hlod(world_data, out_dir, cell_size=cell, max_tris=max_tris, horizon_spec=horizon_spec)
    m = res["manifest"]
    print(json.dumps({
        "status": "pass",
        "manifest": res["manifest_file"],
        "proxy_cells": m["proxy_cells"],
        "horizon_quarters": m["horizon_quarters"],
        "source_tris": m["source_tris"],
        "proxy_tris": m["proxy_tris"],
        "reduction_ratio": m["reduction_ratio"],
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
