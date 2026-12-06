"""kit world web — a world as ONE self-contained web page (three.js + the kit's own shaders).

    python kit/world/web.py build/worlds/<name>.json <out.html> [--scan-res 512] [--nav-audit <path>] [--hlod <path>] [--max-grid 768]

Reads the flattened world (kit world flatten: parts + terrain field / tiled_heightmap + compiled lighting + terrain
colours + water), optional nav_audit report JSON, and optional hlod_manifest.json, and packs it into
kit/world/web_template.html: heights as base64 Uint16, parts as base64 Float32 + Uint8 records, lights / emitters /
places of interest / nav_audit / HLOD overlays as JSON. Nothing is fetched at view time but three.js itself, so the
page can be published as an Artifact or opened from disk.

Prints one JSON verdict line (status / summary / next_action / out / bytes).
"""

import base64
import json
import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "web_template.html")
LIMIT = 15 * 1024 * 1024  # the Artifact limit is 16 MB; keep a margin

SHAPES = {"Block": 0, "Cylinder": 1, "Ball": 2, "Wedge": 3, "WedgePart": 3, "CornerWedge": 4, "CornerWedgePart": 4}
MAX_STITCHED_GRID = 768  # max heightmap samples per axis in web payload to stay well under Artifact LIMIT
# the viewer's material table (index = id); the shader gives each its own procedural surface
MATERIALS = [
    "Plastic", "SmoothPlastic", "Neon", "Wood", "WoodPlanks", "Slate", "Concrete", "Granite", "Brick", "Cobblestone",
    "Rock", "Sandstone", "Basalt", "Limestone", "Pavement", "Marble", "Metal", "DiamondPlate", "CorrodedMetal",
    "Foil", "Glass", "Ice", "Grass", "LeafyGrass", "Sand", "Ground", "Mud", "Snow", "Salt", "Fabric", "Pebble",
    "Asphalt", "CrackedLava", "Glacier", "Plaster", "ForceField",
]
MAT_ID = {m: i for i, m in enumerate(MATERIALS)}
TERRAIN_MATS = ["Grass", "LeafyGrass", "Rock", "Ground", "Mud", "Sand", "Slate", "Snow", "Basalt", "Sandstone",
                "Limestone", "Asphalt", "Concrete", "Pavement", "Glacier", "Ice", "Salt", "Cobblestone", "Brick",
                "CrackedLava", "WoodPlanks"]
# the scanned surface each terrain material borrows its DETAIL from (ambientCG, CC0: VETLOG.md; kit materials --fetch
# <ids> --res 1K). Detail only: each scan is divided by its own mean colour, so the Roblox terrain colour stays the
# colour and the scan gives it real grain. A blueprint overrides with "scans": {"Grass": "Grass001", ...}.
TERRAIN_SCANS = {"Grass": "Grass004", "LeafyGrass": "Grass001", "Rock": "Rock051", "Ground": "Ground108",
                 "Mud": "Ground111", "Snow": "Snow006", "Glacier": "Snow006", "Slate": "Rock035", "Basalt": "Rock035",
                 "Limestone": "Rock051", "Sandstone": "Rock035", "Cobblestone": "Gravel023", "Salt": "Snow006"}
STUD_M = 0.28  # metres per stud (a Roblox character is 5 studs ~ 1.4 m tall at this scale)
SCAN_RES = 1024  # px per scan layer in the page (--scan-res 512 keeps a page under the Artifact limit)


def pack_scans(world, res=1024):
    """the terrain's scanned PBR surfaces (ambientCG, CC0) -> {"alb": [data URI per layer], "nh": [data URI per layer],
    "res", "tile": [layer per TERRAIN_MATS, -1 = none], "studs": [repeat size per TERRAIN_MATS], "mean": [the
    layer's mean colour, sRGB 0..1, per TERRAIN_MATS], "ids"} or None when no scan is on this machine.
    alb = the scan's real colour; nh = its normal (R, G of the GL normal map) + its height (B, the displacement map):
    the viewer lights the surface with the normals and blends materials by height (grass settles between stones)."""
    root = os.environ.get("KIT_MATERIALS") or os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit", "materials")
    pins_p = os.path.join(root, "pins.json")
    if not os.path.isfile(pins_p):
        return None
    try:
        from io import BytesIO
        from PIL import Image, ImageStat
    except ImportError:
        return None
    pins = json.load(open(pins_p, encoding="utf-8"))
    want = dict(TERRAIN_SCANS)
    want.update(world.get("scans") or {})

    def mapname(row, suffix):
        return next((x for x in row.get("maps", []) if x.endswith(suffix)), None)

    ids, tile, studs, mean = [], [-1] * len(TERRAIN_MATS), [8.0] * len(TERRAIN_MATS), [[.5, .5, .5]] * len(TERRAIN_MATS)
    for k, m in enumerate(TERRAIN_MATS):
        sid = want.get(m)
        if sid and f"{sid}@1K" in pins:  # (the 1K fetch: kit materials --fetch <ids> --res 1K)
            sid = f"{sid}@1K"
        row = pins.get(sid) if sid else None
        if not row:
            continue
        color = mapname(row, "_Color.jpg")
        if not color or not os.path.isfile(os.path.join(root, sid, color)):
            continue
        if sid not in ids:
            ids.append(sid)
        tile[k] = ids.index(sid)
        cm = (row.get("tile_cm") or [0])[0] or 300  # (ambientCG lists 0 for some: a 3 m patch)
        studs[k] = round(cm / 100 / STUD_M, 2)
    if not ids:
        return None

    def uri(im, q=84):
        buf = BytesIO()
        im.save(buf, "JPEG", quality=q)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    alb, nh, means = [], [], []
    for sid in ids:
        row = pins[sid]
        c = Image.open(os.path.join(root, sid, mapname(row, "_Color.jpg"))).convert("RGB").resize((res, res), Image.LANCZOS)
        means.append([round(v / 255, 4) for v in ImageStat.Stat(c).mean])
        alb.append(uri(c))
        nrm_n = mapname(row, "_NormalGL.jpg")
        hgt_n = mapname(row, "_Displacement.jpg")
        if nrm_n and os.path.isfile(os.path.join(root, sid, nrm_n)):
            nr, ng, _ = Image.open(os.path.join(root, sid, nrm_n)).convert("RGB").resize((res, res), Image.LANCZOS).split()
        else:
            nr = ng = Image.new("L", (res, res), 128)
        if hgt_n and os.path.isfile(os.path.join(root, sid, hgt_n)):
            hb = Image.open(os.path.join(root, sid, hgt_n)).convert("L").resize((res, res), Image.LANCZOS)
        else:
            hb = Image.new("L", (res, res), 128)
        nh.append(uri(Image.merge("RGB", (nr, ng, hb)), 90))
    for k in range(len(TERRAIN_MATS)):
        if tile[k] >= 0:
            mean[k] = means[tile[k]]
    return {"alb": alb, "nh": nh, "res": res, "tile": tile, "studs": studs, "mean": mean, "ids": ids}


# Roblox's default terrain colours (Terrain:GetMaterialColor), used where the blueprint sets none
TERRAIN_DEFAULT = {
    "Grass": [106, 127, 63], "LeafyGrass": [115, 132, 74], "Rock": [102, 108, 111], "Ground": [102, 92, 59],
    "Mud": [58, 46, 36], "Sand": [143, 126, 96], "Slate": [63, 127, 107], "Snow": [195, 199, 218],
    "Basalt": [30, 30, 37], "Sandstone": [137, 90, 71], "Limestone": [206, 173, 148], "Asphalt": [115, 123, 107],
    "Concrete": [127, 102, 63], "Pavement": [148, 148, 140], "Glacier": [101, 176, 234], "Ice": [129, 194, 224],
    "Salt": [198, 189, 181], "Cobblestone": [132, 123, 90], "Brick": [138, 86, 62], "CrackedLava": [232, 156, 74],
    "WoodPlanks": [139, 109, 79],
}


def quat(rot):
    """rows of a Roblox rotation (R00..R22) -> (x, y, z, w)"""
    m00, m01, m02 = rot[0]
    m10, m11, m12 = rot[1]
    m20, m21, m22 = rot[2]
    tr = m00 + m11 + m22
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return ((m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s, 0.25 * s)
    if m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        return (0.25 * s, (m01 + m10) / s, (m02 + m20) / s, (m21 - m12) / s)
    if m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        return ((m01 + m10) / s, 0.25 * s, (m12 + m21) / s, (m02 - m20) / s)
    s = math.sqrt(1.0 + m22 - m00 - m11) * 2
    return ((m02 + m20) / s, (m12 + m21) / s, 0.25 * s, (m10 - m01) / s)


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


def pack_splat(sp):
    """the painted surface: one byte per cell = its material's index in TERRAIN_MATS (255 = unknown)"""
    if not sp or not sp.get("roles") or not sp.get("palette"):
        return None
    pal = [TERRAIN_MATS.index(m) if m in TERRAIN_MATS else 255 for m in sp["palette"]]
    # (one character a cell: role i is chr(48 + i), kit/world/terrain.py paint_encode)
    raw = bytes(pal[ord(c) - 48] if 0 <= ord(c) - 48 < len(pal) else 255 for c in sp["roles"])
    return {"nx": sp["nx"], "nz": sp["nz"], "x0": sp["x0"], "z0": sp["z0"], "w": sp["w"], "d": sp["d"], "data": b64(raw)}


def _resample_grid_bilinear(grid, nx, nz, new_nx, new_nz):
    """Bilinearly resample a flattened row-major (nx x nz) height grid to (new_nx x new_nz)."""
    if nx == new_nx and nz == new_nz:
        return list(grid)
    out = [0.0] * (new_nx * new_nz)
    sx = (nx - 1) / max(new_nx - 1, 1)
    sz = (nz - 1) / max(new_nz - 1, 1)
    for ix in range(new_nx):
        fx = ix * sx
        x0 = min(int(math.floor(fx)), nx - 1)
        x1 = min(x0 + 1, nx - 1)
        tx = fx - x0
        row0 = x0 * nz
        row1 = x1 * nz
        out_row = ix * new_nz
        for iz in range(new_nz):
            fz = iz * sz
            z0 = min(int(math.floor(fz)), nz - 1)
            z1 = min(z0 + 1, nz - 1)
            tz = fz - z0
            h00 = grid[row0 + z0]
            h10 = grid[row1 + z0]
            h01 = grid[row0 + z1]
            h11 = grid[row1 + z1]
            out[out_row + iz] = (h00 * (1.0 - tx) + h10 * tx) * (1.0 - tz) + (h01 * (1.0 - tx) + h11 * tx) * tz
    return out


def _resolve_tile_entry(tile, base_dir, fallback_step=None, manifest_x0=None, manifest_z0=None):
    """Load a single heightmap tile entry (inline heights or external .hm.json file)."""
    if not isinstance(tile, dict):
        return None
    data = dict(tile)
    if "heights" not in data and isinstance(data.get("file"), str):
        fpath = data["file"]
        if not os.path.isabs(fpath) and base_dir:
            fpath = os.path.join(base_dir, fpath)
        if not os.path.isfile(fpath):
            raise FileNotFoundError(f"tiled_heightmap tile file not found: {fpath}")
        with open(fpath, encoding="utf-8") as fh:
            hm = json.load(fh)
        for k in ("nx", "nz", "step", "heights", "paint", "roles", "splat"):
            if k in hm and k not in data:
                data[k] = hm[k]
    heights = data.get("heights")
    if not heights:
        return None
    nx = int(data["nx"])
    nz = int(data["nz"])
    step = float(data.get("step") or fallback_step or 4.0)
    if "x0" in data and "z0" in data:
        x0, z0 = float(data["x0"]), float(data["z0"])
    elif "ix0" in data and "iz0" in data and manifest_x0 is not None and manifest_z0 is not None:
        x0 = manifest_x0 + int(data["ix0"]) * step
        z0 = manifest_z0 + int(data["iz0"]) * step
    elif isinstance(data.get("center"), (list, tuple)) and len(data["center"]) >= 3:
        cx, cz = float(data["center"][0]), float(data["center"][2])
        if isinstance(data.get("size"), (list, tuple)) and len(data["size"]) >= 2:
            w, d = float(data["size"][0]), float(data["size"][1])
        else:
            w, d = (nx - 1) * step, (nz - 1) * step
        x0, z0 = cx - w / 2.0, cz - d / 2.0
    else:
        x0, z0 = 0.0, 0.0
    data["nx"] = nx
    data["nz"] = nz
    data["step"] = step
    data["x0"] = x0
    data["z0"] = z0
    return data


def stitch_tiled_heightmap(source_or_tiles, base_dir=None, max_grid=MAX_STITCHED_GRID):
    """Stitch multi-tile `tiled_heightmap` manifests or tile lists into one seamless heightmap ground dict.

    Supports:
      - Path to a `.tiles.json` manifest (from `kit/world/terrain_stamp.py tile_heightmap`)
      - Parsed manifest dict (`{tiled: True, nx, nz, step, center, size, tiles: [...]}`)
      - List of tile dicts (inline `heights` or referencing `file: "<tile>.hm.json"`)
    Automatically downsamples huge stitched grids to <= `max_grid` per axis to respect HTML payload limits.
    """
    manifest = None
    if isinstance(source_or_tiles, str):
        mpath = source_or_tiles
        if not os.path.isabs(mpath) and base_dir:
            mpath = os.path.join(base_dir, mpath)
        with open(mpath, encoding="utf-8") as fh:
            manifest = json.load(fh)
        base_dir = os.path.dirname(os.path.abspath(mpath))
        raw_tiles = manifest.get("tiles") or []
    elif isinstance(source_or_tiles, dict):
        manifest = source_or_tiles
        if isinstance(manifest.get("source"), str) and not manifest.get("tiles"):
            return stitch_tiled_heightmap(manifest["source"], base_dir=base_dir, max_grid=max_grid)
        if manifest.get("manifest_file") and base_dir is None:
            base_dir = os.path.dirname(os.path.abspath(manifest["manifest_file"]))
        raw_tiles = manifest.get("tiles") or []
    elif isinstance(source_or_tiles, list):
        raw_tiles = source_or_tiles
    else:
        return None

    if not raw_tiles:
        return None

    m_step = float(manifest["step"]) if (manifest and manifest.get("step")) else None
    m_x0 = m_z0 = None
    cy = 0.0
    if manifest and isinstance(manifest.get("center"), (list, tuple)) and len(manifest["center"]) >= 3:
        cy = float(manifest["center"][1])
        if manifest.get("nx") and manifest.get("nz") and m_step:
            m_x0 = float(manifest["center"][0]) - (int(manifest["nx"]) - 1) * m_step / 2.0
            m_z0 = float(manifest["center"][2]) - (int(manifest["nz"]) - 1) * m_step / 2.0
        elif isinstance(manifest.get("size"), (list, tuple)) and len(manifest["size"]) >= 2:
            m_x0 = float(manifest["center"][0]) - float(manifest["size"][0]) / 2.0
            m_z0 = float(manifest["center"][2]) - float(manifest["size"][1]) / 2.0

    tiles = []
    for raw_t in raw_tiles:
        loaded = _resolve_tile_entry(raw_t, base_dir, fallback_step=m_step, manifest_x0=m_x0, manifest_z0=m_z0)
        if loaded is not None:
            tiles.append(loaded)
    if not tiles:
        return None

    step = m_step or min(t["step"] for t in tiles)
    has_exact_indices = (
        manifest is not None
        and manifest.get("nx")
        and manifest.get("nz")
        and all("ix0" in t and "iz0" in t for t in tiles)
    )
    if has_exact_indices:
        nx = int(manifest["nx"])
        nz = int(manifest["nz"])
        x0 = m_x0 if m_x0 is not None else min(t["x0"] for t in tiles)
        z0 = m_z0 if m_z0 is not None else min(t["z0"] for t in tiles)
    else:
        x0 = min(t["x0"] for t in tiles)
        z0 = min(t["z0"] for t in tiles)
        x1 = max(t["x0"] + (t["nx"] - 1) * t["step"] for t in tiles)
        z1 = max(t["z0"] + (t["nz"] - 1) * t["step"] for t in tiles)
        nx = max(2, int(round((x1 - x0) / step)) + 1)
        nz = max(2, int(round((z1 - z0) / step)) + 1)

    total = nx * nz
    acc = [0.0] * total
    cnt = [0] * total
    for t in tiles:
        tnx, tnz, tstep = t["nx"], t["nz"], t["step"]
        ths = t["heights"]
        ox = int(t["ix0"]) if has_exact_indices else int(round((t["x0"] - x0) / step))
        oz = int(t["iz0"]) if has_exact_indices else int(round((t["z0"] - z0) / step))
        ratio = tstep / step
        for ix in range(tnx):
            gx = ox + int(round(ix * ratio))
            if gx < 0 or gx >= nx:
                continue
            src_row = ix * tnz
            dst_row = gx * nz
            for iz in range(tnz):
                gz = oz + int(round(iz * ratio))
                if 0 <= gz < nz:
                    idx = dst_row + gz
                    acc[idx] += float(ths[src_row + iz])
                    cnt[idx] += 1

    valid_vals = [acc[i] / cnt[i] for i in range(total) if cnt[i] > 0]
    fallback_h = sum(valid_vals) / len(valid_vals) if valid_vals else 0.0
    stitched = [acc[i] / cnt[i] if cnt[i] > 0 else fallback_h for i in range(total)]

    orig_grid = [nx, nz]
    downsampled = False
    if max_grid and max(nx, nz) > int(max_grid):
        stride = max(nx - 1, nz - 1) / max(int(max_grid) - 1, 1)
        new_nx = max(2, int(round((nx - 1) / stride)) + 1)
        new_nz = max(2, int(round((nz - 1) / stride)) + 1)
        stitched = _resample_grid_bilinear(stitched, nx, nz, new_nx, new_nz)
        step = step * ((nx - 1) / max(new_nx - 1, 1))
        nx, nz = new_nx, new_nz
        downsampled = True

    first = tiles[0]
    out = {
        "x0": round(x0, 4),
        "z0": round(z0, 4),
        "step": round(step, 6),
        "nx": nx,
        "nz": nz,
        "heights": stitched,
        "cy": first.get("cy", cy),
        "material": first.get("material") or (manifest or {}).get("material") or "Grass",
        "rock": first.get("rock") or (manifest or {}).get("rock") or "Rock",
        "rockSlope": first.get("rockSlope") or (manifest or {}).get("rockSlope") or 38,
        "layers": first.get("layers") or (manifest or {}).get("layers") or [],
        "tileCount": len(tiles),
        "originalGrid": orig_grid,
        "downsampled": downsampled,
    }
    return out


def pack_nav_audit(report):
    """Pack a kit/world/nav_audit.py JSON report into a compact viewer overlay payload
    with per-cell green/amber/red budget heat levels and R6/R15 capsule failure markers."""
    if not isinstance(report, dict):
        return None
    perf = report.get("perf_cells") if isinstance(report.get("perf_cells"), dict) else {}
    budgets = dict(perf.get("budgets") or {
        "parts": 1500, "tris": 150000, "shadow_casters": 600, "lights": 24, "shadow_lights": 8, "draw_calls_est": 250,
    })
    raw_cells = {}
    for src_key in ("cells", "hotspots", "over_budget_cells"):
        for c in perf.get(src_key) or []:
            if not isinstance(c, dict) or not isinstance(c.get("cell"), list) or len(c["cell"]) < 2:
                continue
            ck = (int(c["cell"][0]), int(c["cell"][1]))
            raw_cells[ck] = c

    cells_out = []
    counts = {"green": 0, "amber": 0, "red": 0, "failures": 0}
    cs = float(perf.get("cell_size") or 256.0)
    for (cx, cz), c in sorted(raw_cells.items()):
        bounds = c.get("bounds")
        if not (isinstance(bounds, list) and len(bounds) >= 4):
            bounds = [round(cx * cs, 1), round(cz * cs, 1), round((cx + 1) * cs, 1), round((cz + 1) * cs, 1)]
        ratios = []
        for metric, lim in budgets.items():
            if lim and float(lim) > 0 and metric in c:
                ratios.append(float(c[metric]) / float(lim))
        ratio = max(ratios) if ratios else 0.0
        breaches = list(c.get("breaches") or [])
        if breaches or ratio > 1.0:
            level = "red"
        elif ratio >= 0.75:
            level = "amber"
        else:
            level = "green"
        counts[level] += 1
        cells_out.append({
            "cell": [cx, cz],
            "bounds": [float(bounds[0]), float(bounds[1]), float(bounds[2]), float(bounds[3])],
            "status": level,
            "ratio": round(ratio, 3),
            "parts": int(c.get("parts") or 0),
            "tris": int(c.get("tris") or 0),
            "lights": int(c.get("lights") or 0),
            "drawCalls": int(c.get("draw_calls_est") or 0),
            "breaches": breaches,
        })

    failures_out = []
    rig_cap = report.get("rig_capsule") if isinstance(report.get("rig_capsule"), dict) else {}
    raw_fails = list(rig_cap.get("failures") or report.get("failures") or [])
    if not raw_fails and isinstance(rig_cap.get("rigs"), dict):
        for rname, rinfo in rig_cap["rigs"].items():
            for f in (rinfo or {}).get("failures") or []:
                raw_fails.append({"rig": rname, **f})
    for f in raw_fails:
        if not isinstance(f, dict):
            continue
        at = f.get("at") or f.get("pos")
        if not (isinstance(at, (list, tuple)) and len(at) >= 3):
            continue
        failures_out.append({
            "rig": str(f.get("rig") or "r6").lower(),
            "kind": str(f.get("kind") or "capsule"),
            "feature": str(f.get("feature") or f.get("hit") or "obstacle"),
            "issue": str(f.get("issue") or "blocked"),
            "at": [round(float(at[0]), 2), round(float(at[1]), 2), round(float(at[2]), 2)],
            "reason": str(f.get("reason") or ""),
        })
    counts["failures"] = len(failures_out)

    return {
        "status": str(report.get("status") or ("fail" if failures_out else "pass")),
        "cellSize": cs,
        "budgets": budgets,
        "cells": cells_out,
        "failures": failures_out,
        "counts": counts,
    }


def pack_hlod_manifest(manifest):
    """Pack a kit/world/hlod_baker.py `hlod_manifest.json` into a viewer wireframe overlay payload."""
    if not isinstance(manifest, dict):
        return None
    if isinstance(manifest.get("manifest"), dict) and "descriptors" not in manifest:
        manifest = manifest["manifest"]
    cells = []
    for desc in manifest.get("descriptors") or []:
        if not isinstance(desc, dict):
            continue
        props = desc.get("Properties") or {}
        cf = (props.get("CFrame") or {}).get("CFrame") or {}
        center = cf.get("position") or desc.get("center") or desc.get("anchor")
        size = (props.get("Size") or {}).get("Vector3") or desc.get("size")
        if not (isinstance(center, (list, tuple)) and len(center) >= 3 and isinstance(size, (list, tuple)) and len(size) >= 3):
            continue
        cells.append({
            "name": str(desc.get("Name") or desc.get("cell_key") or "HLOD"),
            "kind": str(desc.get("kind") or "cell"),
            "cellKey": str(desc.get("cell_key") or ""),
            "cell": list(desc["cell"]) if isinstance(desc.get("cell"), list) else None,
            "center": [round(float(center[0]), 2), round(float(center[1]), 2), round(float(center[2]), 2)],
            "size": [round(float(size[0]), 2), round(float(size[1]), 2), round(float(size[2]), 2)],
            "tris": int(desc.get("tri_count") or 0),
        })
    return {
        "cellSize": float(manifest.get("cell_size") or 256.0),
        "proxyCells": int(manifest.get("proxy_cells") or sum(1 for c in cells if c["kind"] == "cell")),
        "horizonQuarters": int(manifest.get("horizon_quarters") or sum(1 for c in cells if c["kind"] == "horizon")),
        "proxyTris": int(manifest.get("proxy_tris") or sum(c["tris"] for c in cells)),
        "sourceTris": int(manifest.get("source_tris") or 0),
        "reductionRatio": float(manifest.get("reduction_ratio") or 1.0),
        "cells": cells,
    }


def pack_meshes(world, mesh_dir, insts):
    """the world meshes the placeholders use: geometry arrays + texture (a data URI, downsized for the page)"""
    out = {}
    rp = os.path.join(mesh_dir, "meshes.json")
    reg = json.load(open(rp, encoding="utf-8")) if os.path.isfile(rp) else {}
    names = sorted({i["mesh"] for i in insts})
    for n in names:
        mj = os.path.join(mesh_dir, n + ".mesh.json")
        if not os.path.isfile(mj):
            continue
        m = json.load(open(mj, encoding="utf-8"))
        tex = None
        png = os.path.join(mesh_dir, n + ".png")
        if os.path.isfile(png):
            try:
                from io import BytesIO
                from PIL import Image
                im = Image.open(png).convert("RGBA").resize((512, 512))
                buf = BytesIO()
                im.save(buf, "PNG", optimize=True)
                tex = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
            except Exception:  # noqa: BLE001
                tex = None
        entry = reg.get(n, {})
        out[n] = {"position": m["position"], "normal": m["normal"], "uv": m["uv"], "min": m["min"], "max": m["max"], "texture": tex,
                  "foliage": bool(entry.get("foliage", entry.get("kind") == "tree")), "uvAtlas": entry.get("kind") == "tree"}
    return out


def _should_stitch_grounds(playable):
    """Return True when multiple non-backdrop ground entries represent a multi-tile heightmap grid."""
    if len(playable) < 2:
        return False
    if any(g.get("tiled") or g.get("tileId") or g.get("tile_id") for g in playable):
        return True
    steps = {round(float(g.get("step") or 0), 4) for g in playable}
    return len(steps) == 1 and 0.0 not in steps


def pack(world, mesh_dir=None, nav_audit=None, hlod_manifest=None, base_dir=None, max_grid=MAX_STITCHED_GRID):
    terrain = world.get("terrain") or {}
    grounds = list(terrain.get("ground") or [])
    data = {"name": world.get("name", "World")}
    notes = []

    # ---- ground: single heightmap or stitched multi-tile tiled_heightmap, plus any backdrop scenery fields
    def pack_ground(g):
        hs = g["heights"]
        lo, hi = min(hs), max(hs)
        span = hi - lo
        scale = 100.0 if span <= 0 or span * 100 < 65535 else 65535.0 / span
        raw = struct.pack(f"<{len(hs)}H", *[max(0, min(65535, int(round((h - lo) * scale)))) for h in hs])
        layers = []
        for l in g.get("layers") or []:
            if l.get("material") in TERRAIN_MATS:
                layers.append({
                    "m": TERRAIN_MATS.index(l["material"]),
                    "h": [l.get("minHeight", -1e5), l.get("maxHeight", 1e5)],
                    "s": [l.get("minSlope", -1), l.get("maxSlope", 91)],
                })
        out_g = {
            "x0": g["x0"], "z0": g["z0"], "step": g["step"], "nx": g["nx"], "nz": g["nz"],
            "lo": lo, "scale": scale, "heights": b64(raw), "cy": g.get("cy", 0),
            "material": TERRAIN_MATS.index(g["material"]) if g.get("material") in TERRAIN_MATS else 0,
            "rock": TERRAIN_MATS.index(g["rock"]) if g.get("rock") in TERRAIN_MATS else 2,
            "rockSlope": g.get("rockSlope") or 90,
            "layers": layers[:8],
            "splat": pack_splat(g.get("splat")),
        }
        if g.get("tileCount"):
            out_g["stitchedTiles"] = {
                "tileCount": int(g["tileCount"]),
                "originalGrid": g.get("originalGrid"),
                "packedGrid": [g["nx"], g["nz"]],
                "downsampled": bool(g.get("downsampled")),
            }
        return out_g

    tiled_src = terrain.get("tiled_heightmap") or world.get("tiled_heightmap") or terrain.get("tiles")
    if tiled_src is not None:
        stitched_g = stitch_tiled_heightmap(tiled_src, base_dir=base_dir, max_grid=max_grid)
        if stitched_g is not None:
            data["ground"] = pack_ground(stitched_g)
            data["groundsExtra"] = [pack_ground(g) for g in grounds if g.get("backdrop")]
            notes.append(f"stitched {stitched_g['tileCount']} heightmap tile(s) -> {stitched_g['nx']}x{stitched_g['nz']}")
    elif grounds:
        playable = [g for g in grounds if not g.get("backdrop")]
        backdrops = [g for g in grounds if g.get("backdrop")]
        if _should_stitch_grounds(playable):
            stitched_g = stitch_tiled_heightmap(playable, base_dir=base_dir, max_grid=max_grid)
            data["ground"] = pack_ground(stitched_g)
            data["groundsExtra"] = [pack_ground(g) for g in backdrops]
            notes.append(f"stitched {stitched_g['tileCount']} heightmap tile(s) -> {stitched_g['nx']}x{stitched_g['nz']}")
        else:
            main = playable[0] if playable else grounds[0]
            data["ground"] = pack_ground(main)
            data["groundsExtra"] = [pack_ground(g) for g in grounds if g is not main]

    has_ground = "ground" in data
    colors = dict(TERRAIN_DEFAULT)
    for k, v in (world.get("terrainColors") or {}).items():
        colors[k] = v
    data["terrainColors"] = [colors.get(m, [128, 128, 128]) for m in TERRAIN_MATS]
    data["terrainNames"] = TERRAIN_MATS
    data["scans"] = pack_scans(world, SCAN_RES) if has_ground else None
    if has_ground and not data["scans"]:
        notes.append("no terrain scans on this machine (kit materials --fetch Grass004 Rock051 ... --res 1K): procedural ground only")
    data["water"] = [{"center": w["center"], "size": w["size"]} for w in terrain.get("water") or []]
    data["waterLook"] = world.get("water") or {}
    data["lighting"] = world.get("lighting") or {}
    data["ambient"] = world.get("ambient") or ""

    # ---- parts: Float32 x10 (pos, size, quat) + Uint8 x8 (shape, material, r, g, b, alpha, flags, 0)
    floats, bytes_ = [], bytearray()
    lights, emitters, places = [], [], []
    mesh_insts = []
    skipped = 0
    solids = terrain.get("solids") or []
    parts = list(world.get("parts") or [])
    for s in solids:  # terrain balls / blocks: drawn as parts in the terrain's material
        spec = s.get("spec") or {}
        if s.get("kind") == "ball" and spec.get("center") and spec.get("radius"):
            r = spec["radius"] * 2
            mat = spec.get("material", "Rock")
            parts.append({"name": "TerrainBall", "pos": spec["center"], "size": [r, r, r], "shape": "Ball",
                          "rot": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "material": mat, "terrain": True,
                          "color": colors.get(mat, [120, 120, 120]), "collide": True})
        elif s.get("kind") == "block" and spec.get("center") and spec.get("size"):
            mat = spec.get("material", "Rock")
            parts.append({"name": "TerrainBlock", "pos": spec["center"], "size": spec["size"], "shape": "Block",
                          "rot": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "material": mat, "terrain": True,
                          "color": colors.get(mat, [120, 120, 120]), "collide": True})
    count = 0
    for p in parts:
        name = p.get("name") or ""
        if name.startswith("Grace_"):
            places.append({"name": name[6:], "kind": "grace", "pos": p["pos"]})
        for c in p.get("children") or []:
            if c.get("kind") == "light":
                sp = c.get("spec") or {}
                lights.append({"pos": p["pos"], "color": sp.get("color", [255, 255, 255]),
                               "range": sp.get("range", 16), "brightness": sp.get("brightness", 1)})
            elif c.get("kind") == "particles":
                emitters.append({"pos": p["pos"], "size": p["size"], "preset": c.get("preset"),
                                 "backdrop": bool(p.get("backdrop"))})
        if p.get("mesh"):  # a world mesh placeholder: drawn as its mesh, not as a part
            mesh_insts.append({"mesh": p["mesh"], "pos": p["pos"], "size": p["size"], "rot": p.get("rot"),
                               "col": bool(p.get("meshCollide")),
                               "color": p.get("color") or [128, 128, 128], "material": p.get("material") or "Plastic"})
            continue
        t = p.get("transparency") or 0
        if t >= 0.98:
            skipped += 1
            continue
        cls = p.get("class") or "Part"
        shape = "Wedge" if cls == "WedgePart" else "CornerWedge" if cls == "CornerWedgePart" else p.get("shape") or "Block"
        q = quat(p.get("rot") or [[1, 0, 0], [0, 1, 0], [0, 0, 1]])
        floats.extend([*p["pos"], *p["size"], *q])
        col = p.get("color") or [163, 162, 165]
        flags = (1 if p.get("backdrop") else 0) | (2 if p.get("collide", True) else 0) \
            | (4 if p.get("spawn") or cls == "SpawnLocation" else 0) | (8 if p.get("terrain") else 0)
        bytes_ += bytes([SHAPES.get(shape, 0), MAT_ID.get(p.get("material") or "Plastic", 0),
                         *[max(0, min(255, int(v))) for v in col[:3]], int(round(t * 255)), flags, 0])
        if flags & 4:
            places.append({"name": "Spawn", "kind": "spawn", "pos": p["pos"]})
        count += 1
    data["parts"] = {"count": count, "f": b64(struct.pack(f"<{len(floats)}f", *floats)), "u": b64(bytes(bytes_))}
    data["materials"] = MATERIALS
    meshes = pack_meshes(world, mesh_dir, mesh_insts) if mesh_dir and mesh_insts else {}
    names = sorted(meshes)
    inst = []
    for i in mesh_insts:
        if i["mesh"] in meshes:
            q = quat(i.get("rot") or [[1, 0, 0], [0, 1, 0], [0, 0, 1]])
            inst.append({"m": names.index(i["mesh"]), "f": [*i["pos"], *i["size"], *q], "c": i["color"],
                         "mat": MAT_ID.get(i["material"], 0), **({"col": 1} if i.get("col") else {})})
    data["meshes"] = {"names": names, "data": [meshes[n] for n in names], "inst": inst}
    if mesh_insts and not meshes:
        notes.append(f"{len(mesh_insts)} mesh placeholder(s) but no meshes in {mesh_dir} (kit world meshes)")
    data["lights"] = lights
    data["emitters"] = emitters
    for o in world.get("objectives") or []:
        places.append({"name": o.get("name", "objective"), "kind": "objective", "pos": o["pos"]})
    data["places"] = places
    # worn trails (path "worn"): strokes the viewer rasterises into a paint mask over the terrain
    data["paints"] = [{"m": TERRAIN_MATS.index(st["material"]) if st.get("material") in TERRAIN_MATS else 3,
                       "w": st.get("width", 8), "p": [[round(q[0], 1), round(q[2], 1)] for q in st.get("points", [])]}
                      for st in (world.get("paints") or [])]
    # optional nav_audit heatmap & rig capsule markers + HLOD bounds wireframes
    nav_src = nav_audit if nav_audit is not None else world.get("nav_audit")
    hlod_src = hlod_manifest if hlod_manifest is not None else world.get("hlod_manifest")
    data["navAudit"] = pack_nav_audit(nav_src) if nav_src else None
    data["hlod"] = pack_hlod_manifest(hlod_src) if hlod_src else None
    return data, count, skipped, len(lights), len(emitters), notes


def _auto_detect_json(explicit_path, candidates):
    if explicit_path:
        if os.path.isfile(explicit_path):
            with open(explicit_path, encoding="utf-8") as fh:
                return json.load(fh), explicit_path
        raise FileNotFoundError(f"Requested JSON file not found: {explicit_path}")
    for cand in candidates:
        if cand and os.path.isfile(cand):
            with open(cand, encoding="utf-8") as fh:
                return json.load(fh), cand
    return None, None


def main(argv):
    if len(argv) < 3:
        print(json.dumps({"status": "fail", "summary": "usage: web.py <flat world.json> <out.html> [--scan-res N] [--nav-audit <path>] [--hlod <path>]",
                          "next_action": "lune run kit world web <Name>"}))
        return 2
    src, out = argv[1], argv[2]
    global SCAN_RES
    if "--scan-res" in argv:
        SCAN_RES = int(argv[argv.index("--scan-res") + 1])
    max_grid = MAX_STITCHED_GRID
    if "--max-grid" in argv:
        max_grid = int(argv[argv.index("--max-grid") + 1])
    nav_arg = argv[argv.index("--nav-audit") + 1] if "--nav-audit" in argv and argv.index("--nav-audit") + 1 < len(argv) else None
    hlod_arg = argv[argv.index("--hlod") + 1] if "--hlod" in argv and argv.index("--hlod") + 1 < len(argv) else None

    src_abs = os.path.abspath(src)
    src_dir = os.path.dirname(src_abs)
    src_stem = os.path.splitext(os.path.basename(src_abs))[0]
    build_dir = os.path.dirname(src_dir)
    world = json.load(open(src_abs, encoding="utf-8"))
    wname = world.get("name") or src_stem

    nav_data, nav_path = _auto_detect_json(nav_arg, [
        os.path.join(src_dir, f"{src_stem}.nav_audit.json"),
        os.path.join(src_dir, f"{wname}.nav_audit.json"),
        os.path.join(src_dir, "nav_audit.json"),
    ])
    hlod_data, hlod_path = _auto_detect_json(hlod_arg, [
        os.path.join(src_dir, "hlod_manifest.json"),
        os.path.join(src_dir, "hlod", "hlod_manifest.json"),
        os.path.join(build_dir, "hlod", "hlod_manifest.json"),
    ])

    mesh_dir = os.path.join(build_dir, "worldmeshes")
    data, count, skipped, nl, ne, notes = pack(
        world, mesh_dir, nav_audit=nav_data, hlod_manifest=hlod_data, base_dir=src_dir, max_grid=max_grid
    )
    if nav_path:
        notes.append(f"nav_audit loaded ({len(data['navAudit']['cells'])} cell(s), {len(data['navAudit']['failures'])} marker(s))")
    if hlod_path:
        notes.append(f"hlod loaded ({len(data['hlod']['cells'])} proxy bound(s))")
    with open(TEMPLATE, encoding="utf-8") as f:
        tpl = f.read()
    if "/*__WORLD__*/" not in tpl:
        print(json.dumps({"status": "fail", "summary": "web_template.html lost its /*__WORLD__*/ slot",
                          "next_action": "restore the slot in kit/world/web_template.html"}))
        return 1
    page = tpl.replace("__TITLE__", f"{data['name']} Atlas").replace(
        "/*__WORLD__*/null", json.dumps(data, separators=(",", ":")))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    # <name>.html opens from disk (a whole document); <name>.artifact.html is the body an Artifact publish wraps itself
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
                '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
                '<style>html,body{margin:0}</style>\n</head>\n<body>\n' + page + '\n</body>\n</html>\n')
    with open(os.path.splitext(out)[0] + ".artifact.html", "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    size = os.path.getsize(out)
    ok = "ground" in data
    if size > LIMIT:
        notes.append(f"{size / 1048576:.1f} MB is over the Artifact limit: publish with --scan-res 512")
    summary = (f"{data['name']}: {count} part(s) ({skipped} invisible skipped), {nl} light(s), {ne} emitter(s), "
               f"{len(data['places'])} place(s), {size / 1048576:.1f} MB -> {out}")
    if notes:
        summary += " (" + "; ".join(notes) + ")"
    nxt = (f"open {out} in a browser (or publish it as an Artifact)" if ok else
           "the world has no heightmap ground: add a heightmap terrain op")
    print(json.dumps({"status": "pass" if ok else "fail", "summary": summary, "next_action": nxt,
                      "out": out, "bytes": size, "has_nav_audit": bool(data.get("navAudit")), "has_hlod": bool(data.get("hlod"))}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
