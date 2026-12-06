"""arch_kit.py — Data-driven multi-style modular architecture and PBR trim-sheet compiler.

Loads JSON style packs from `kit/world/style_packs/` (medieval_stone, japanese_timber,
cyberpunk_concrete, modern_urban, desert_sandstone, scifi_industrial, or any custom pack),
synthesizes tileable 2-sheet PBR trim maps (Color, Normal, Roughness <= 6 maps total),
generates bevelled modular kit pieces bounded to strip UVs, and assembles multi-storey facades.
"""

import json
import math
import os
import struct
import sys
import zlib

import numpy as np


_HERE = os.path.dirname(os.path.abspath(__file__))
STYLE_DIR = os.path.join(_HERE, "style_packs")
INSET_PX = 2
MAX_TRIS = 4000
DOOR_MIN = (4.5, 8.5)
DENSITY_RANGE = (35.0, 70.0)


def list_styles():
    """Return sorted list of built-in style pack names."""
    if not os.path.isdir(STYLE_DIR):
        return []
    return sorted(
        os.path.splitext(f)[0]
        for f in os.listdir(STYLE_DIR)
        if f.endswith(".json") and not f.startswith("_")
    )


def load_style(name_or_path):
    """Load and validate a style pack by built-in name or JSON file path."""
    if os.path.isfile(str(name_or_path)):
        path = str(name_or_path)
    else:
        path = os.path.join(STYLE_DIR, f"{name_or_path}.json")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Unknown style pack {name_or_path!r} (available: {', '.join(list_styles())})")
    with open(path, encoding="utf-8") as fh:
        pack = json.load(fh)
    issues = validate_style(pack)
    if issues:
        raise ValueError(f"Invalid style pack {name_or_path!r}: {'; '.join(issues)}")
    return pack


def validate_style(pack):
    """Validate structural dimensions, doorway clearances, and trim sheets."""
    issues = []
    if not isinstance(pack, dict):
        return ["pack must be a JSON object"]
    if not pack.get("name"):
        issues.append("missing pack name")
    grid = float(pack.get("grid") or 0)
    floor_h = float(pack.get("floor_height") or 0)
    wall_t = float(pack.get("wall_thickness") or 0)
    if grid <= 0:
        issues.append(f"grid must be > 0 (got {grid})")
    if floor_h < 10.0:
        issues.append(f"floor_height must be >= 10.0 studs (got {floor_h})")
    if wall_t <= 0.2:
        issues.append(f"wall_thickness must be > 0.2 (got {wall_t})")
    door = pack.get("door") or {}
    if float(door.get("width") or 0) < DOOR_MIN[0]:
        issues.append(f"door.width must be >= {DOOR_MIN[0]} studs for R6/R15 rigs")
    if float(door.get("height") or 0) < DOOR_MIN[1]:
        issues.append(f"door.height must be >= {DOOR_MIN[1]} studs for R6/R15 rigs")
    sheets = pack.get("trim_sheets") or {}
    if len(sheets) < 1 or len(sheets) > 3:
        issues.append(f"trim_sheets must have 1..3 sheets (got {len(sheets)})")
    for sname, sdef in sheets.items():
        strips = (sdef or {}).get("strips") or []
        if not strips:
            issues.append(f"trim_sheets.{sname} has no strips")
        elif sum(int(st.get("height_px") or 0) for st in strips) <= 0:
            issues.append(f"trim_sheets.{sname} strip heights sum to <= 0")
    return issues


def _write_png(path, img):
    """Write uint8 HxW (grayscale) or HxWx3 (RGB) array as PNG via stdlib zlib."""
    arr = np.ascontiguousarray(img, dtype=np.uint8)
    h, w = arr.shape[:2]
    color_type = 0 if arr.ndim == 2 else 2
    rows = arr if arr.ndim == 2 else arr.reshape(h, w * arr.shape[2])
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


def _tileable_noise(h, w, rng, scales):
    out = np.zeros((h, w), dtype=np.float64)
    for cell, amp in scales:
        gh = max(2, h // max(cell, 2))
        gw = max(2, w // max(cell, 2))
        grid = rng.random((gh, gw))
        ys = np.linspace(0.0, gh, h, endpoint=False)
        xs = np.linspace(0.0, gw, w, endpoint=False)
        y0 = np.floor(ys).astype(np.int64) % gh
        x0 = np.floor(xs).astype(np.int64) % gw
        y1 = (y0 + 1) % gh
        x1 = (x0 + 1) % gw
        ty = (ys - np.floor(ys))[:, None]
        tx = (xs - np.floor(xs))[None, :]
        a = grid[y0][:, x0] * (1.0 - tx) + grid[y0][:, x1] * tx
        b = grid[y1][:, x0] * (1.0 - tx) + grid[y1][:, x1] * tx
        out += amp * (a * (1.0 - ty) + b * ty)
    return out


def _synth_strip(strip_def, h_px, w_px, rng):
    """Synthesize tileable (color_f, height_f, rough_f) arrays for a style strip."""
    pat = str(strip_def.get("pattern") or "ashlar").lower()
    base = np.array(strip_def.get("color") or [140, 140, 140], dtype=np.float64) / 255.0
    accent = np.array(strip_def.get("accent") or [90, 90, 90], dtype=np.float64) / 255.0
    rough0 = float(strip_def.get("roughness") or 0.7)

    noise = _tileable_noise(h_px, w_px, rng, [(max(8, h_px // 4), 0.14), (4, 0.06)])
    ys = np.linspace(0.0, 1.0, h_px, endpoint=False)[:, None]
    xs = np.linspace(0.0, 4.0, w_px, endpoint=False)[None, :]  # 4 repeats per sheet width

    if pat in ("ashlar", "brick", "cobble"):
        rows = 4 if pat != "brick" else 8
        cols = 2 if pat == "ashlar" else (4 if pat == "brick" else 6)
        gy = ys * rows
        ri = np.floor(gy).astype(np.int64)
        gx = xs * (cols / 4.0) + (ri % 2) * 0.5
        ci = np.floor(gx).astype(np.int64)
        fy = gy - ri
        fx = gx - ci
        joint = 0.08 if pat == "ashlar" else 0.11
        bevel = np.minimum(np.minimum(fx, 1.0 - fx), np.minimum(fy, 1.0 - fy))
        hf = np.clip((bevel - joint * 0.5) / 0.12, 0.0, 1.0)
        tone = 0.88 + 0.24 * (((ri * 37 + ci * 17) % 11) / 10.0)
        in_mortar = bevel < joint * 0.5
        col = np.where(in_mortar[..., None], accent[None, None, :], base[None, None, :] * tone[..., None])
        col = col * (0.9 + 0.2 * noise[..., None])
        rough = np.where(in_mortar, np.clip(rough0 + 0.12, 0.05, 0.98), rough0 + (noise - 0.1) * 0.2)
    elif pat in ("panel", "metal", "iron"):
        gx = xs
        gy = ys * 2.0
        fx = gx - np.floor(gx)
        fy = gy - np.floor(gy)
        seam = (fx < 0.03) | (fx > 0.97) | (fy < 0.04) | (fy > 0.96)
        rib = 0.05 * np.sin(ys * math.pi * 16.0) if pat == "metal" else 0.0
        hf = np.where(seam, 0.15, 0.82 + rib)
        col = np.where(seam[..., None], accent[None, None, :], base[None, None, :] * (0.95 + 0.12 * noise[..., None]))
        rough = np.where(seam, rough0 + 0.15, rough0 + (noise - 0.1) * 0.15)
    elif pat in ("planks", "tile"):
        cols = 8 if pat == "planks" else 12
        rows = 1 if pat == "planks" else 6
        gy = ys * rows
        gx = xs * (cols / 4.0) + ((np.floor(gy).astype(np.int64) % 2) * 0.5 if pat == "tile" else 0.0)
        fx = gx - np.floor(gx)
        fy = gy - np.floor(gy)
        groove = (fx < 0.05) | (fy < (0.08 if pat == "tile" else 0.0))
        grain = 0.08 * np.sin(xs * 28.0 + noise * 6.0)
        hf = np.where(groove, 0.2, 0.85 + grain)
        col = np.where(groove[..., None], accent[None, None, :], base[None, None, :] * (0.92 + grain[..., None]))
        rough = rough0 + (0.12 * groove) + (noise - 0.1) * 0.15
    elif pat == "neon":
        band = np.exp(-((ys - 0.3) ** 2) / 0.012) + 0.75 * np.exp(-((ys - 0.72) ** 2) / 0.012)
        col = accent[None, None, :] * (1.0 - band[..., None]) * 0.35 + base[None, None, :] * band[..., None]
        hf = 0.5 + 0.45 * band
        rough = np.where(band > 0.4, 0.12, 0.55)
    elif pat == "glass":
        pane = (np.abs((xs % 1.0) - 0.5) > 0.46) | (np.abs((ys * 2.0 % 1.0) - 0.5) > 0.45)
        hf = np.where(pane, 0.85, 0.35)
        grad = 0.85 + 0.25 * (1.0 - ys)
        col = np.where(pane[..., None], accent[None, None, :] * 0.5, base[None, None, :] * grad[..., None])
        rough = np.where(pane, 0.45, rough0)
    elif pat == "moulding":
        profile = 0.45 + 0.35 * np.sin(ys * math.pi * 4.0) + 0.15 * np.cos(ys * math.pi * 8.0)
        hf = np.clip(profile + 0.04 * noise, 0.0, 1.0)
        col = base[None, None, :] * (0.75 + 0.35 * profile[..., None]) + accent[None, None, :] * 0.15 * (1.0 - profile[..., None])
        rough = np.full((h_px, w_px), rough0, dtype=np.float64)
    else:  # plaster / fallback
        hf = 0.7 + 0.25 * noise
        col = base[None, None, :] * (0.9 + 0.15 * noise[..., None]) + accent[None, None, :] * 0.08 * (1.0 - noise[..., None])
        rough = np.clip(rough0 + (noise - 0.1) * 0.18, 0.05, 0.98)

    return np.clip(col, 0.0, 1.0), np.clip(hf, 0.0, 1.0), np.clip(rough, 0.02, 1.0)


def strip_layout(pack, sheet_key, size=512):
    """Compute pixel bounds (top_px, height_px, span_studs, course_studs) per strip on sheet_key."""
    sdef = pack["trim_sheets"][sheet_key]
    strips = sdef["strips"]
    raw_total = max(1, sum(int(st["height_px"]) for st in strips))
    layout = {}
    cur_top = 0
    for idx, st in enumerate(strips):
        if idx == len(strips) - 1:
            h_px = int(size) - cur_top
        else:
            h_px = max(16, int(round(int(st["height_px"]) * float(size) / raw_total)))
        layout[st["name"]] = {
            "sheet": sheet_key,
            "top_px": cur_top,
            "height_px": h_px,
            "course_studs": float(st.get("course_studs") or 1.0),
            "span_studs": float(sdef.get("span_studs") or 16.0),
        }
        cur_top += h_px
    return layout


def compile_trim_sheets(pack, out_dir=None, seed=7, size=512):
    """Synthesize Color/Normal/Roughness trim sheet textures for a style pack.

    Returns `{style, size, map_count, sheets: {sheet_key: {color, normal, roughness, paths?}}}`.
    """
    if isinstance(pack, str):
        pack = load_style(pack)
    rng = np.random.default_rng(int(seed))
    sheets_out = {}
    style_name = pack["name"]
    map_count = 0

    for skey in sorted(pack["trim_sheets"]):
        sdef = pack["trim_sheets"][skey]
        layout = strip_layout(pack, skey, size=size)
        color = np.zeros((size, size, 3), dtype=np.float64)
        height = np.zeros((size, size), dtype=np.float64)
        rough = np.zeros((size, size), dtype=np.float64)

        for st in sdef["strips"]:
            info = layout[st["name"]]
            t, h_px = info["top_px"], info["height_px"]
            c_arr, hf_arr, r_arr = _synth_strip(st, h_px, size, rng)
            color[t : t + h_px] = c_arr
            height[t : t + h_px] = hf_arr
            rough[t : t + h_px] = r_arr

        gy, gx = np.gradient(height * 3.0)
        gx[:, 0] = (height[:, 1] - height[:, -1]) * 1.5
        nrm = np.stack([-gx, gy, np.ones_like(height)], axis=-1)
        nrm /= np.linalg.norm(nrm, axis=-1, keepdims=True)
        nrm_u8 = np.clip((nrm * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        col_u8 = np.clip(color * 255.0 + 0.5, 0, 255).astype(np.uint8)
        rgh_u8 = np.clip(rough * 255.0 + 0.5, 0, 255).astype(np.uint8)

        entry = {"color": col_u8, "normal": nrm_u8, "roughness": rgh_u8, "layout": layout}
        if out_dir:
            paths = {}
            for mname, img in (("color", col_u8), ("normal", nrm_u8), ("roughness", rgh_u8)):
                fpath = os.path.join(out_dir, f"arch_{style_name}_{skey}_{mname}.png")
                _write_png(fpath, img)
                paths[mname] = fpath.replace(os.sep, "/")
            entry["paths"] = paths
        map_count += 3
        sheets_out[skey] = entry

    return {"style": style_name, "size": int(size), "map_count": map_count, "sheets": sheets_out}


class _MeshBuilder:
    """Outward-wound strip-mapped mesh accumulator respecting UV mip insets."""

    def __init__(self, strip_layouts, sheet_px=1024):
        self.v = []
        self.f = []
        self.uv = []
        self.layouts = strip_layouts
        self.sheet_px = float(sheet_px)
        self.px_per_stud = max(DENSITY_RANGE[0], min(DENSITY_RANGE[1], self.sheet_px / 16.0))
        self.span_studs = self.sheet_px / self.px_per_stud

    def _strip_of(self, strip_name):
        for skey in ("primary", "secondary"):
            if strip_name in self.layouts.get(skey, {}):
                return self.layouts[skey][strip_name]
        # Fallback to first strip of primary sheet
        first_sheet = next(iter(self.layouts.values()))
        return next(iter(first_sheet.values()))

    def quad(self, p0, p1, p2, p3, strip_name, uaxis, vaxis):
        pts = [np.asarray(p, dtype=np.float64) for p in (p0, p1, p2, p3)]
        e1 = pts[1] - pts[0]
        e2 = pts[2] - pts[0]
        if float(np.linalg.norm(np.cross(e1, e2))) < 1e-9:
            return
        info = self._strip_of(strip_name)
        top_px = float(info["top_px"])
        h_px = float(info["height_px"])
        strip_h_studs = max(0.25, (h_px - 2.0 * INSET_PX) / self.px_per_stud)
        ua = np.asarray(uaxis, dtype=np.float64)
        va = np.asarray(vaxis, dtype=np.float64)
        vs = [float(p @ va) for p in pts]
        v_min = min(vs)

        i0 = len(self.v)
        for p, vv in zip(pts, vs):
            u = float(p @ ua) / self.span_studs
            rel_v = min(vv - v_min, strip_h_studs)
            row = top_px + h_px - INSET_PX - rel_v * self.px_per_stud
            row = min(max(row, top_px + INSET_PX), top_px + h_px - INSET_PX)
            v_uv = 1.0 - row / self.sheet_px
            self.v.append(tuple(round(float(c), 5) for c in p))
            self.uv.append((round(u, 6), round(v_uv, 6)))
        self.f.append((i0, i0 + 1, i0 + 2))
        self.f.append((i0, i0 + 2, i0 + 3))

    def box(self, x0, x1, y0, y1, z0, z1, strip_name, top_strip=None, faces="lrbtfk"):
        X, Y, Z = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0])
        want = set(faces)
        if "f" in want:
            self.quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), strip_name, X, Y)
        if "k" in want:
            self.quad((x1, y0, z0), (x0, y0, z0), (x0, y1, z0), (x1, y1, z0), strip_name, -X, Y)
        if "l" in want:
            self.quad((x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), strip_name, Z, Y)
        if "r" in want:
            self.quad((x1, y0, z1), (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), strip_name, -Z, Y)
        if "t" in want:
            self.quad((x0, y1, z1), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0), top_strip or strip_name, X, -Z)
        if "b" in want:
            self.quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), strip_name, X, Z)


def _strip_sheet(layouts, strip_name):
    for skey in ("primary", "secondary"):
        if strip_name in layouts.get(skey, {}):
            return skey
    return "primary"


def _make_module(name, kind, size, grid, sockets, parts_dict, px_per_stud, extra=None):
    parts = []
    total_tris = 0
    for skey, mb in parts_dict.items():
        if not mb.f:
            continue
        total_tris += len(mb.f)
        parts.append({
            "sheet": skey,
            "verts": mb.v,
            "faces": mb.f,
            "uvs": mb.uv,
            "tri_count": len(mb.f),
        })
    mod = {
        "name": name,
        "kind": kind,
        "size": [round(float(v), 3) for v in size],
        "grid": float(grid),
        "sockets": sockets,
        "px_per_stud": round(float(px_per_stud), 2),
        "tri_count": total_tris,
        "parts": parts,
    }
    if extra:
        mod.update(extra)
    return mod


def build_kit(pack, sheet_px=1024):
    """Build 10 modular architectural pieces for `pack` with valid trims, UVs, and R6/R15 gates."""
    if isinstance(pack, str):
        pack = load_style(pack)
    issues = validate_style(pack)
    if issues:
        raise ValueError(f"Invalid style pack: {'; '.join(issues)}")

    layouts = {skey: strip_layout(pack, skey, size=sheet_px) for skey in pack["trim_sheets"]}
    G = float(pack["grid"])
    H = float(pack["floor_height"])
    W = float(pack["wall_thickness"])
    door = pack["door"]
    win = pack["window"]
    roof = pack.get("roof") or {}

    def builders():
        return {skey: _MeshBuilder(layouts, sheet_px=sheet_px) for skey in layouts}

    def mb_for(bs, strip_name):
        return bs[_strip_sheet(layouts, strip_name)]

    modules = {}

    # 1. wall_4 (1-bay blank wall)
    bs = builders()
    mb_for(bs, "wall").box(0.0, G, 0.0, H, -W, 0.0, "wall", top_strip="moulding")
    modules["wall_4"] = _make_module("wall_4", "wall", (G, H, W), G, {"left": (0, 0, 0), "right": (G, 0, 0)}, bs, 64.0)

    # 2. wall_8 (2-bay blank wall with mid moulding)
    bs = builders()
    mb_for(bs, "wall").box(0.0, 2 * G, 0.0, H, -W, 0.0, "wall", top_strip="moulding")
    mb_for(bs, "moulding").box(0.0, 2 * G, H - 0.8, H, -W - 0.15, 0.15, "moulding")
    modules["wall_8"] = _make_module("wall_8", "wall", (2 * G, H, W), G, {"left": (0, 0, 0), "right": (2 * G, 0, 0)}, bs, 64.0)

    # 3. window_4 (1-bay wall pierced with window sill + frame + glass)
    bs = builders()
    ww = min(float(win.get("width") or 2.2), G - 0.8)
    wsill = float(win.get("sill") or 3.4)
    wh = min(float(win.get("height") or 5.0), H - wsill - 1.4)
    lx0, lx1 = (G - ww) / 2.0, (G + ww) / 2.0
    mwall = mb_for(bs, "wall")
    mwall.box(0.0, G, 0.0, wsill, -W, 0.0, "wall")
    mwall.box(0.0, lx0, wsill, wsill + wh, -W, 0.0, "wall")
    mwall.box(lx1, G, wsill, wsill + wh, -W, 0.0, "wall")
    mwall.box(0.0, G, wsill + wh, H, -W, 0.0, "wall")
    mb_for(bs, "moulding").box(lx0 - 0.2, lx1 + 0.2, wsill - 0.35, wsill + 0.1, -W - 0.15, 0.2, "moulding")
    mb_for(bs, "glass").box(lx0 + 0.15, lx1 - 0.15, wsill + 0.1, wsill + wh - 0.15, -W * 0.55, -W * 0.45, "glass")
    modules["window_4"] = _make_module(
        "window_4", "window", (G, H, W), G, {"left": (0, 0, 0), "right": (G, 0, 0)}, bs, 64.0,
        extra={"aperture": {"width": ww, "height": wh, "sill": wsill}},
    )

    # 4. portal_8 (2-bay doorway passing R6/R15 capsule clearance)
    bs = builders()
    dw = float(door["width"])
    dh = float(door["height"])
    dx0, dx1 = G - dw / 2.0, G + dw / 2.0
    mwall = mb_for(bs, "wall")
    mwall.box(0.0, dx0, 0.0, H, -W, 0.0, "wall")
    mwall.box(dx1, 2 * G, 0.0, H, -W, 0.0, "wall")
    mwall.box(dx0, dx1, dh, H, -W, 0.0, "wall")
    mb_for(bs, "moulding").box(dx0 - 0.3, dx0 + 0.15, 0.0, dh + 0.3, -W - 0.12, 0.18, "moulding")
    mb_for(bs, "moulding").box(dx1 - 0.15, dx1 + 0.3, 0.0, dh + 0.3, -W - 0.12, 0.18, "moulding")
    mb_for(bs, "moulding").box(dx0 - 0.3, dx1 + 0.3, dh, dh + 0.45, -W - 0.15, 0.22, "moulding")
    mb_for(bs, "wood").box(dx0 + 0.2, dx1 - 0.2, 0.0, 0.25, -W, 0.15, "wood")  # threshold sill
    modules["portal_8"] = _make_module(
        "portal_8", "portal", (2 * G, H, W), G, {"left": (0, 0, 0), "right": (2 * G, 0, 0)}, bs, 64.0,
        extra={"aperture": {"width": dw, "height": dh}},
    )

    # 5. plinth_4 (base course)
    bs = builders()
    mb_for(bs, "plinth").box(0.0, G, 0.0, 2.5, -W - 0.25, 0.25, "plinth", top_strip="moulding")
    modules["plinth_4"] = _make_module("plinth_4", "trim", (G, 2.5, W + 0.5), G, {}, bs, 64.0)

    # 6. cornice_4 (storey moulding band)
    bs = builders()
    mb_for(bs, "moulding").box(0.0, G, 0.0, 1.0, -W - 0.3, 0.35, "moulding")
    modules["cornice_4"] = _make_module("cornice_4", "trim", (G, 1.0, W + 0.65), G, {}, bs, 64.0)

    # 7. pilaster_1 (vertical corner/bay pier)
    bs = builders()
    mb_for(bs, "moulding").box(-0.5, 0.5, 0.0, H, -W - 0.25, 0.3, "moulding")
    modules["pilaster_1"] = _make_module("pilaster_1", "trim", (1.0, H, W + 0.55), G, {}, bs, 64.0)

    # 8. roof_4 (style-specific roof module: pitched | eaves | beveled | flat)
    bs = builders()
    rkind = str(roof.get("kind") or "pitched").lower()
    overhang = float(roof.get("overhang") or 0.8)
    pitch_deg = float(roof.get("pitch_deg") or 30.0)
    roof_depth = max(4.0, 2 * G)
    rise = 1.5 if rkind == "flat" else max(2.0, math.tan(math.radians(pitch_deg)) * (roof_depth * 0.5))
    mroof = mb_for(bs, "roof")
    if rkind == "flat":
        mroof.box(0.0, G, 0.0, 1.2, -roof_depth, overhang, "roof")
    else:
        # Sloped prism rising toward -roof_depth/2 apex
        z_front = overhang
        z_back = -roof_depth * 0.5
        X, Y = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
        mroof.quad((0.0, 0.0, z_front), (G, 0.0, z_front), (G, rise, z_back), (0.0, rise, z_back), "roof", X, Y)
        mroof.box(0.0, G, -0.3, 0.3, z_back, z_front, "moulding")
    modules["roof_4"] = _make_module("roof_4", "roof", (G, rise, roof_depth + overhang), G, {}, bs, 64.0)

    # 9. parapet_4 (crenellated or modern roof parapet)
    bs = builders()
    mpara = mb_for(bs, "moulding")
    if pack["name"] in ("medieval_stone", "desert_sandstone"):
        mpara.box(0.0, G, 0.0, 1.8, -W, 0.1, "moulding")
        mpara.box(0.2, G * 0.45, 1.8, 3.2, -W, 0.1, "moulding")
        mpara.box(G * 0.55, G - 0.2, 1.8, 3.2, -W, 0.1, "moulding")
    else:
        mpara.box(0.0, G, 0.0, 2.4, -W, 0.15, "moulding")
    modules["parapet_4"] = _make_module("parapet_4", "roof", (G, 3.2, W + 0.15), G, {}, bs, 64.0)

    # 10. ground_4 (paving sett/deck tile)
    bs = builders()
    mb_for(bs, "ground").box(0.0, G, -0.5, 0.0, 0.0, G, "ground")
    modules["ground_4"] = _make_module("ground_4", "ground", (G, 0.5, G), G, {}, bs, 64.0)

    return {
        "style": pack["name"],
        "pack": pack,
        "grid": G,
        "floor_height": H,
        "layouts": layouts,
        "modules": modules,
    }


def assemble_facade(pack, width_bays=4, floors=2, seed=1):
    """Compose a multi-storey architectural facade from modular pieces."""
    if isinstance(pack, str):
        pack = load_style(pack)
    kit = build_kit(pack)
    G = kit["grid"]
    H = kit["floor_height"]
    wb = max(2, int(width_bays))
    fl = max(1, int(floors))
    instances = []

    # Plinth row + pilasters on corners
    for bx in range(wb):
        instances.append({"module": "plinth_4", "pos": [bx * G, 0.0, 0.0], "yaw": 0.0, "storey": 0})
    portal_bay = max(0, (wb - 2) // 2)

    for f in range(fl):
        y0 = f * H
        instances.append({"module": "pilaster_1", "pos": [0.0, y0, 0.0], "yaw": 0.0, "storey": f})
        instances.append({"module": "pilaster_1", "pos": [wb * G, 0.0 + y0, 0.0], "yaw": 0.0, "storey": f})
        bx = 0
        while bx < wb:
            if f == 0 and bx == portal_bay and wb >= 2:
                instances.append({"module": "portal_8", "pos": [bx * G, y0, 0.0], "yaw": 0.0, "storey": f})
                bx += 2
            else:
                use_win = ((bx + f + seed) % 2 == 1) or (wb >= 3 and bx in (0, wb - 1))
                mod = "window_4" if use_win else "wall_4"
                instances.append({"module": mod, "pos": [bx * G, y0, 0.0], "yaw": 0.0, "storey": f})
                bx += 1
        for bx_c in range(wb):
            instances.append({"module": "cornice_4", "pos": [bx_c * G, y0 + H - 0.5, 0.0], "yaw": 0.0, "storey": f})

    top_y = fl * H
    top_mod = "parapet_4" if (pack.get("roof") or {}).get("kind") == "flat" else "roof_4"
    for bx in range(wb):
        instances.append({"module": top_mod, "pos": [bx * G, top_y, 0.0], "yaw": 0.0, "storey": fl})

    return {
        "style": pack["name"],
        "width": wb * G,
        "height": top_y + kit["modules"][top_mod]["size"][1],
        "floors": fl,
        "instances": instances,
    }


def export_obj(module, out_path):
    """Export a compiled kit module's geometry to Wavefront OBJ with UV coordinates."""
    lines = [f"# arch_kit module {module['name']}"]
    v_off = 1
    for part in module["parts"]:
        lines.append(f"g {module['name']}_{part['sheet']}")
        for vx, vy, vz in part["verts"]:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        for u, v in part["uvs"]:
            lines.append(f"vt {u:.5f} {v:.5f}")
        for a, b, c in part["faces"]:
            ia, ib, ic = a + v_off, b + v_off, c + v_off
            lines.append(f"f {ia}/{ia} {ib}/{ib} {ic}/{ic}")
        v_off += len(part["verts"])
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return out_path.replace(os.sep, "/")


def main(argv):
    if not argv or argv[0] == "list":
        print(json.dumps({"status": "pass", "styles": list_styles()}))
        return 0
    cmd = argv[0]
    style = argv[1] if len(argv) >= 2 else "medieval_stone"
    pack = load_style(style)
    if cmd == "trims":
        out = argv[argv.index("--out") + 1] if "--out" in argv else os.path.join("build", "arch_kit", pack["name"])
        res = compile_trim_sheets(pack, out_dir=out)
        print(json.dumps({"status": "pass", "style": res["style"], "map_count": res["map_count"],
                          "files": {k: v.get("paths") for k, v in res["sheets"].items()}}))
        return 0
    if cmd == "build":
        kit = build_kit(pack)
        summary = {k: {"tris": m["tri_count"], "size": m["size"]} for k, m in kit["modules"].items()}
        print(json.dumps({"status": "pass", "style": kit["style"], "modules": summary}))
        return 0
    if cmd == "facade":
        w = int(argv[argv.index("--bays") + 1]) if "--bays" in argv else 4
        fl = int(argv[argv.index("--floors") + 1]) if "--floors" in argv else 2
        fac = assemble_facade(pack, width_bays=w, floors=fl)
        print(json.dumps({"status": "pass", **fac}))
        return 0
    print(json.dumps({"status": "fail", "summary": f"unknown arch_kit subcommand {cmd!r}"}))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
