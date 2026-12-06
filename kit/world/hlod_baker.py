"""hlod_baker.py — True per-cell merged HLOD proxy MeshParts + baked skyline texture atlas.

Replaces raw per-building far-distance Part soup with merged per-cell silhouette proxy meshes
kept strictly under `max_tris` (default 2000 tris) and `<= 2048` studs per axis, mapped onto a
single shared skyline PNG atlas for minimal far-horizon draw calls.
"""

import base64
import json
import math
import os
import struct
import sys
import zlib

import numpy as np


MAX_TRIS = 2000
MAX_MESH_SIDE = 2048.0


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


def _estimate_tris(part):
    if part.get("tris") is not None:
        return int(part["tris"])
    if part.get("class") == "WedgePart" or part.get("shape") == "Wedge":
        return 8
    return 12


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


def bake_skyline_atlas(cell_buckets, out_path=None, atlas_size=512):
    """Pack per-cell skyline color gradients into a single shared PNG atlas.

    Returns `{atlas_size, cols, rows, tile_w, tile_h, uv_rects, image, file}`.
    """
    keys = sorted(cell_buckets.keys())
    n = max(1, len(keys))
    cols = max(1, int(math.ceil(math.sqrt(n))))
    rows = max(1, int(math.ceil(n / cols)))
    tile_w = max(8, atlas_size // cols)
    tile_h = max(8, atlas_size // rows)
    img = np.full((atlas_size, atlas_size, 3), 120, dtype=np.uint8)
    uv_rects = {}

    for idx, key in enumerate(keys):
        parts = cell_buckets[key]["parts"]
        # Sort parts vertically so lower parts color the base band and upper parts color the crown
        scored = sorted(parts, key=lambda p: (float((p.get("pos") or [0, 0, 0])[1]), float(np.prod(p.get("size") or [1, 1, 1]))))
        lo_cols = [np.array(p.get("color") or [128, 124, 118], dtype=np.float64) for p in scored[: max(1, len(scored) // 2)]]
        hi_cols = [np.array(p.get("color") or [96, 98, 108], dtype=np.float64) for p in scored[len(scored) // 2 :]]
        c_low = np.mean(lo_cols, axis=0)
        c_high = np.mean(hi_cols, axis=0)

        r = idx // cols
        c = idx % cols
        x0, y0 = c * tile_w, r * tile_h
        x1, y1 = min(atlas_size, x0 + tile_w), min(atlas_size, y0 + tile_h)
        grad = np.linspace(0.0, 1.0, y1 - y0)[:, None, None]
        tile_rgb = c_high[None, None, :] * (1.0 - grad) + c_low[None, None, :] * grad
        img[y0:y1, x0:x1] = np.clip(tile_rgb, 0, 255).astype(np.uint8)

        uv_rects[key] = [
            round(x0 / atlas_size, 6),
            round(1.0 - y1 / atlas_size, 6),
            round(x1 / atlas_size, 6),
            round(1.0 - y0 / atlas_size, 6),
        ]

    file_out = None
    if out_path:
        _write_png(out_path, img)
        file_out = out_path.replace(os.sep, "/")

    return {
        "atlas_size": int(atlas_size),
        "cols": cols,
        "rows": rows,
        "tile_w": tile_w,
        "tile_h": tile_h,
        "uv_rects": uv_rects,
        "image": img,
        "file": file_out,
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
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    blf, brf = (-hx, -hy, -hz), (hx, -hy, -hz)
    blb, brb = (-hx, -hy, hz), (hx, -hy, hz)
    tlb, trb = (-hx, hy, hz), (hx, hy, hz)

    local_tris = np.array([
        [blb, brb, trb],
        [blb, trb, tlb],
        [blf, blb, tlb],
        [brf, trb, brb],
        [blf, tlb, trb],
        [blf, brf, brb],
    ], dtype=np.float64)
    w_tris = (local_tris.reshape(-1, 3) @ rot.T) + center
    u0, v0, u1, v1 = uv_rect
    um = 0.5 * (u0 + u1)
    vt = v0 + (v1 - v0) * 0.8
    verts, tris, uvs = [], [], []
    for k in range(len(local_tris)):
        i0 = len(verts)
        for m in range(3):
            p = w_tris[k * 3 + m]
            verts.append(tuple(round(float(v), 4) for v in p))
            uvs.append((round(um, 6), round(vt, 6)))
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


def bake_cell_proxy(cell_key, parts, uv_rect, cell_size=256.0, max_tris=MAX_TRIS):
    """Build a centered, <= max_tris merged proxy mesh for a single cell bucket."""
    if not parts:
        return None
    # Each box with bottom culled = 10 tris; ensure part list decimated below max_tris // 10
    max_boxes = max(1, int(max_tris) // 10)
    working = list(parts)
    grid_step = max(8.0, float(cell_size) / 16.0)
    while len(working) > max_boxes and grid_step <= MAX_MESH_SIDE:
        working = _cluster_parts(working, grid_step)
        grid_step *= 1.5
    if len(working) > max_boxes:
        working.sort(key=lambda p: -float(np.prod(p.get("size") or [1, 1, 1])))
        working = working[:max_boxes]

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
    for p in working:
        c = (np.asarray(p.get("pos") or [0, 0, 0], dtype=np.float64) - anchor) * scale_down
        sz = np.asarray(p.get("size") or [1, 1, 1], dtype=np.float64) * scale_down
        r = _rot(p)
        if p.get("class") == "WedgePart" or p.get("shape") == "Wedge":
            pv, pf, puv = _emit_wedge_geom(c, sz, r, uv_rect)
        else:
            pv, pf, puv = _emit_box_geom(c, sz, r, uv_rect, cull_bottom=True)
        if len(tris) + len(pf) > max_tris:
            break
        off = len(verts)
        verts.extend(pv)
        uvs.extend(puv)
        tris.extend((a + off, b + off, d + off) for a, b, d in pf)

    v_arr = np.asarray(verts, dtype=np.float64)
    lo = v_arr.min(axis=0)
    hi = v_arr.max(axis=0)
    span = np.maximum(hi - lo, 0.1)
    world_center = anchor + 0.5 * (lo + hi)

    return {
        "cell_key": cell_key,
        "verts": verts,
        "tris": tris,
        "uvs": uvs,
        "tri_count": len(tris),
        "source_parts": len(parts),
        "merged_boxes": len(working),
        "anchor": [round(float(v), 3) for v in anchor],
        "center": [round(float(v), 3) for v in world_center],
        "size": [round(float(v), 3) for v in span],
        "bounds_lo": [round(float(v), 3) for v in lo],
        "bounds_hi": [round(float(v), 3) for v in hi],
        "uv_rect": uv_rect,
    }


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


def bake_world_hlod(world_data, out_dir, cell_size=256.0, max_tris=MAX_TRIS, atlas_size=512):
    """Bake per-cell HLOD proxy meshes + shared skyline atlas + Rojo MeshPart manifest."""
    buckets, stats = partition_world_cells(world_data, cell_size=cell_size)
    os.makedirs(out_dir, exist_ok=True)
    atlas_path = os.path.join(out_dir, "hlod_skyline_atlas.png")
    atlas = bake_skyline_atlas(buckets, out_path=atlas_path, atlas_size=atlas_size)

    proxies = []
    descriptors = []
    proxy_tris = 0
    for key in sorted(buckets):
        proxy = bake_cell_proxy(key, buckets[key]["parts"], atlas["uv_rects"][key], cell_size=cell_size, max_tris=max_tris)
        if not proxy or not proxy["tris"]:
            continue
        obj_file, mesh_file = _write_proxy_files(proxy, out_dir)
        proxy_tris += proxy["tri_count"]
        proxies.append(proxy)
        descriptors.append({
            "Name": f"HLOD_{key}",
            "ClassName": "MeshPart",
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

    src_tris = max(1, stats["source_tris"])
    manifest = {
        "format": "parallax_hlod_manifest_v1",
        "world": world_data.get("name") or "world",
        "atlas": atlas["file"],
        "atlas_size": atlas["atlas_size"],
        "cell_size": stats["cell_size"],
        "max_tris": int(max_tris),
        "source_parts": stats["source_parts"],
        "source_tris": stats["source_tris"],
        "proxy_cells": len(descriptors),
        "proxy_tris": proxy_tris,
        "reduction_ratio": round(src_tris / max(1, proxy_tris), 2),
        "descriptors": descriptors,
    }
    manifest_path = os.path.join(out_dir, "hlod_manifest.json")
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")

    return {"manifest": manifest, "manifest_file": manifest_path.replace(os.sep, "/"), "atlas": atlas, "proxies": proxies}


def main(argv):
    if not argv:
        print(json.dumps({"status": "fail", "summary": "usage: hlod_baker.py <compiled_world.json> [--out DIR] [--cell 256] [--max-tris 2000]"}))
        return 1
    path = argv[0]
    if not os.path.isfile(path):
        print(json.dumps({"status": "fail", "summary": f"no compiled world {path}"}))
        return 1
    out_dir = argv[argv.index("--out") + 1] if "--out" in argv else os.path.join("build", "worlds", "hlod")
    cell = float(argv[argv.index("--cell") + 1]) if "--cell" in argv else 256.0
    max_tris = int(argv[argv.index("--max-tris") + 1]) if "--max-tris" in argv else MAX_TRIS
    with open(path, encoding="utf-8") as fh:
        world_data = json.load(fh)
    res = bake_world_hlod(world_data, out_dir, cell_size=cell, max_tris=max_tris)
    m = res["manifest"]
    print(json.dumps({
        "status": "pass",
        "manifest": res["manifest_file"],
        "proxy_cells": m["proxy_cells"],
        "source_tris": m["source_tris"],
        "proxy_tris": m["proxy_tris"],
        "reduction_ratio": m["reduction_ratio"],
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
