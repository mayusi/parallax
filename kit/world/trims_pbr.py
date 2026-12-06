"""trims_pbr.py — Hybrid CC0 PBR scan + procedural trim-sheet compiler for style packs.

Reads any `kit/world/style_packs/*.json` (or custom style pack dict/file). For each
strip on each trim sheet (default 2 sheets x 1024x1024: Color, Normal, Roughness = 6 maps):
  - If the strip specifies a CC0 scan ID (`scan`, `scan_id`, or `pbr_scan`, or via
    `scan_overrides`) and that scan exists in `KIT_MATERIALS` or
    `~/.cache/roblox-kit/materials/`, composites the real scan's Color, NormalGL
    (auto-flipping NormalDX green channel when only DX is present), and Roughness
    tiles seamlessly into the strip's pixel band.
  - Otherwise (offline, uncached, or procedural strip), falls back cleanly to
    `arch_kit.py` procedural synthesis.

Writes PNGs via stdlib `zlib` + `struct` (no mandatory PIL dependency, safe inside
Blender's bundled Python). Decodes cached PNGs purely in stdlib+NumPy when PIL is
absent, and uses PIL (or Blender `bpy.data.images` if running inside Blender) for
JPEG/other scan formats.

CLI:
    python kit/world/trims_pbr.py <style> --out <dir> [--size 1024] [--seed 7] [--materials <dir>]
"""

import json
import os
import struct
import sys
import zlib

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import arch_kit  # noqa: E402

DEFAULT_SIZE = 1024
DEFAULT_MAPS = ("color", "normal", "roughness")
MAX_MAPS = 6


def default_materials_dir():
    """Return the configured CC0 PBR material cache directory."""
    env = os.environ.get("KIT_MATERIALS")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit", "materials")


# ------------------------------------------------------------------ stdlib PNG I/O
def write_png(path, img):
    """Write uint8 HxW (grayscale), HxWx3 (RGB), or HxWx4 (RGBA) array as PNG via stdlib zlib."""
    arr = np.ascontiguousarray(img, dtype=np.uint8)
    if arr.ndim == 2:
        h, w = arr.shape
        color_type = 0
        rows = arr
    elif arr.ndim == 3 and arr.shape[2] in (3, 4):
        h, w, c = arr.shape
        color_type = 2 if c == 3 else 6
        rows = arr.reshape(h, w * c)
    else:
        raise ValueError(f"Unsupported PNG array shape: {arr.shape}")

    raw = b"".join(b"\x00" + rows[y].tobytes() for y in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6))
            + chunk(b"IEND", b"")
        )
    return path


def _paeth(a, b, c):
    p = a + b - c
    pa = np.abs(p - a)
    pb = np.abs(p - b)
    pc = np.abs(p - c)
    return np.where((pa <= pb) & (pa <= pc), a, np.where(pb <= pc, b, c))


def read_png(path):
    """Decode an 8-bit non-interlaced PNG (gray/RGB/RGBA) to uint8 numpy array using stdlib+NumPy."""
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Not a PNG file: {path}")

    pos = 8
    width = height = bit_depth = color_type = interlace = None
    idat_parts = []
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_data = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk_data[:13])
        elif ctype == b"IDAT":
            idat_parts.append(chunk_data)
        elif ctype == b"IEND":
            break

    if width is None or height is None:
        raise ValueError(f"Missing IHDR chunk in {path}")
    if bit_depth != 8 or interlace != 0:
        raise ValueError(f"Unsupported PNG format (depth={bit_depth}, interlace={interlace}) in {path}")

    bpp_map = {0: 1, 2: 3, 4: 2, 6: 4}
    if color_type not in bpp_map:
        raise ValueError(f"Unsupported PNG color_type={color_type} in {path}")
    bpp = bpp_map[color_type]
    stride = width * bpp
    raw = zlib.decompress(b"".join(idat_parts))
    expected = height * (1 + stride)
    if len(raw) < expected:
        raise ValueError(f"Truncated PNG image data in {path}")

    out = np.zeros((height, stride), dtype=np.uint8)
    buf = np.frombuffer(raw[:expected], dtype=np.uint8).reshape(height, 1 + stride)
    for y in range(height):
        flt = int(buf[y, 0])
        row = buf[y, 1:].astype(np.int32)
        prev = out[y - 1].astype(np.int32) if y > 0 else np.zeros(stride, dtype=np.int32)
        if flt == 0:
            recon = row
        elif flt == 1:
            recon = row.copy()
            for x in range(bpp, stride):
                recon[x] = (recon[x] + recon[x - bpp]) & 0xFF
        elif flt == 2:
            recon = (row + prev) & 0xFF
        elif flt == 3:
            recon = row.copy()
            for x in range(stride):
                left = recon[x - bpp] if x >= bpp else 0
                recon[x] = (recon[x] + ((left + prev[x]) >> 1)) & 0xFF
        elif flt == 4:
            recon = row.copy()
            for x in range(stride):
                a = recon[x - bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                recon[x] = (recon[x] + pr) & 0xFF
        else:
            raise ValueError(f"Unknown PNG filter {flt} in {path}")
        out[y] = (recon & 0xFF).astype(np.uint8)

    if bpp == 1:
        return out.reshape(height, width)
    return out.reshape(height, width, bpp)


def _load_image_u8(path):
    """Load an image file (PNG/JPG) as uint8 numpy array without mandatory PIL."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".png":
        try:
            return read_png(path)
        except Exception:
            pass
    try:
        from PIL import Image  # noqa: PLC0415

        with Image.open(path) as im:
            if im.mode in ("L", "RGB", "RGBA"):
                return np.asarray(im, dtype=np.uint8)
            return np.asarray(im.convert("RGB"), dtype=np.uint8)
    except ImportError:
        pass
    try:
        import bpy  # noqa: PLC0415

        img = bpy.data.images.load(path, check_existing=False)
        try:
            w, h = int(img.size[0]), int(img.size[1])
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            arr = np.flipud(px.reshape(h, w, 4))
            return np.clip(arr[:, :, :3] * 255.0 + 0.5, 0, 255).astype(np.uint8)
        finally:
            bpy.data.images.remove(img)
    except Exception:
        return None


def _to_rgb_f(arr):
    if arr.ndim == 2:
        rgb = np.stack([arr, arr, arr], axis=-1)
    elif arr.shape[2] >= 3:
        rgb = arr[:, :, :3]
    else:
        rgb = np.repeat(arr[:, :, :1], 3, axis=-1)
    return rgb.astype(np.float64) / 255.0


def _to_gray_f(arr):
    if arr.ndim == 2:
        g = arr.astype(np.float64)
    elif arr.shape[2] >= 3:
        g = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    else:
        g = arr[:, :, 0].astype(np.float64)
    return g / 255.0


def _resample_tile(arr, out_h, out_w):
    """Bilinearly resample a 2D or 3D float array with horizontal/vertical wrap."""
    in_h, in_w = arr.shape[:2]
    if in_h == out_h and in_w == out_w:
        return arr.copy()
    ys = np.linspace(0.0, in_h, out_h, endpoint=False)
    xs = np.linspace(0.0, in_w, out_w, endpoint=False)
    y0 = np.floor(ys).astype(np.int64) % in_h
    x0 = np.floor(xs).astype(np.int64) % in_w
    y1 = (y0 + 1) % in_h
    x1 = (x0 + 1) % in_w
    ty = ys - np.floor(ys)
    tx = xs - np.floor(xs)
    if arr.ndim == 3:
        ty = ty[:, None, None]
        tx = tx[None, :, None]
    else:
        ty = ty[:, None]
        tx = tx[None, :]
    top = arr[y0][:, x0] * (1.0 - tx) + arr[y0][:, x1] * tx
    bot = arr[y1][:, x0] * (1.0 - tx) + arr[y1][:, x1] * tx
    return top * (1.0 - ty) + bot * ty


# ------------------------------------------------------------------ scan cache discovery
def _load_pins(materials_dir):
    pins_path = os.path.join(materials_dir, "pins.json")
    if os.path.isfile(pins_path):
        try:
            with open(pins_path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}
    return {}


def _match_map_file(files, folder, patterns):
    """Find the first file in `files` matching any suffix/token in `patterns`."""
    lower_map = [(f.lower(), f) for f in sorted(files)]
    for pat in patterns:
        for fl, orig in lower_map:
            if not fl.endswith((".png", ".jpg", ".jpeg")):
                continue
            if pat in fl:
                full = os.path.join(folder, orig)
                if os.path.isfile(full):
                    return full
    return None


def resolve_scan_maps(scan_id, materials_dir=None):
    """Locate cached CC0 scan maps for `scan_id`.

    Returns dict `{folder, color, normal, normal_is_dx, roughness}` or None if unavailable.
    """
    if not scan_id:
        return None
    root = materials_dir or default_materials_dir()
    if not root or not os.path.isdir(root):
        return None

    pins = _load_pins(root)
    candidates = [scan_id, f"{scan_id}@1K", f"{scan_id}@2K"]
    folder = None
    files = []
    for key in candidates:
        cand_dir = os.path.join(root, key)
        if os.path.isdir(cand_dir):
            folder = cand_dir
            row = pins.get(key)
            if isinstance(row, dict) and row.get("maps"):
                files = list(row["maps"])
            try:
                disk_files = os.listdir(cand_dir)
                for df in disk_files:
                    if df not in files:
                        files.append(df)
            except OSError:
                pass
            break
    if not folder or not files:
        return None

    color_path = _match_map_file(files, folder, ("_color.", "_albedo.", "_diff.", "color.", "albedo."))
    normal_gl = _match_map_file(files, folder, ("_normalgl.", "_nor_gl.", "normalgl."))
    normal_generic = _match_map_file(files, folder, ("_normal.", "normal."))
    normal_dx = _match_map_file(files, folder, ("_normaldx.", "_nor_dx.", "normaldx."))
    rough_path = _match_map_file(files, folder, ("_roughness.", "_rough.", "roughness.", "rough."))

    if normal_gl:
        normal_path, normal_is_dx = normal_gl, False
    elif normal_generic:
        normal_path, normal_is_dx = normal_generic, False
    elif normal_dx:
        normal_path, normal_is_dx = normal_dx, True
    else:
        normal_path, normal_is_dx = None, False

    if not color_path:
        return None
    return {
        "scan_id": scan_id,
        "folder": folder,
        "color": color_path,
        "normal": normal_path,
        "normal_is_dx": normal_is_dx,
        "roughness": rough_path,
    }


def _normal_from_height(hf, strength=3.0):
    """Compute tangent-space OpenGL normal map (0..1 RGB) for a single strip wrapping horizontally."""
    gy = np.gradient(hf * strength, axis=0)
    gx = (np.roll(hf, -1, axis=1) - np.roll(hf, 1, axis=1)) * (0.5 * strength)
    nrm = np.stack([-gx, gy, np.ones_like(hf)], axis=-1)
    nrm /= np.linalg.norm(nrm, axis=-1, keepdims=True)
    return np.clip(nrm * 0.5 + 0.5, 0.0, 1.0)


def _composite_scan_strip(strip_def, scan_maps, h_px, w_px, rng):
    """Composite cached CC0 scan maps into a tileable strip `(color_f, normal_f, rough_f)`."""
    col_u8 = _load_image_u8(scan_maps["color"])
    if col_u8 is None:
        return None

    repeats = int(strip_def.get("scan_repeats") or max(1, int(round(float(w_px) / max(1, h_px)))))
    tile_w = max(1, int(round(float(w_px) / repeats)))

    def tile_to_strip(arr_f):
        tile = _resample_tile(arr_f, h_px, tile_w)
        tiled = np.tile(tile, (1, repeats, 1) if tile.ndim == 3 else (1, repeats))
        if tiled.shape[1] != w_px:
            tiled = _resample_tile(tiled, h_px, w_px)
        return tiled

    col_f = tile_to_strip(_to_rgb_f(col_u8))
    tint_strength = float(strip_def.get("scan_tint") or 0.0)
    if tint_strength > 0.0 and strip_def.get("color"):
        target = np.array(strip_def["color"], dtype=np.float64) / 255.0
        mean_col = np.maximum(col_f.mean(axis=(0, 1)), 1e-4)
        tinted = np.clip(col_f * (target / mean_col)[None, None, :], 0.0, 1.0)
        col_f = col_f * (1.0 - tint_strength) + tinted * tint_strength

    # Normal map (prefer real scan normal, auto-converting DX -> OpenGL if needed)
    nrm_f = None
    if scan_maps.get("normal"):
        nrm_u8 = _load_image_u8(scan_maps["normal"])
        if nrm_u8 is not None:
            nrm_raw = _to_rgb_f(nrm_u8)
            if scan_maps.get("normal_is_dx"):
                nrm_raw = nrm_raw.copy()
                nrm_raw[:, :, 1] = 1.0 - nrm_raw[:, :, 1]
            nrm_tiled = tile_to_strip(nrm_raw)
            # Re-normalize vectors after bilinear resampling
            vec = nrm_tiled * 2.0 - 1.0
            mag = np.maximum(np.linalg.norm(vec, axis=-1, keepdims=True), 1e-6)
            nrm_f = np.clip((vec / mag) * 0.5 + 0.5, 0.0, 1.0)

    if nrm_f is None:
        # Derive normal from scan luminance height approximation if scan lacked a normal map
        lum = 0.299 * col_f[:, :, 0] + 0.587 * col_f[:, :, 1] + 0.114 * col_f[:, :, 2]
        nrm_f = _normal_from_height(lum, strength=2.2)

    # Roughness map (prefer real scan roughness, else modulate style base roughness)
    rgh_f = None
    if scan_maps.get("roughness"):
        rgh_u8 = _load_image_u8(scan_maps["roughness"])
        if rgh_u8 is not None:
            rgh_f = np.clip(tile_to_strip(_to_gray_f(rgh_u8)), 0.02, 1.0)
    if rgh_f is None:
        base_r = float(strip_def.get("roughness") or 0.72)
        lum = 0.299 * col_f[:, :, 0] + 0.587 * col_f[:, :, 1] + 0.114 * col_f[:, :, 2]
        rgh_f = np.clip(base_r + (0.5 - lum) * 0.15, 0.04, 0.98)

    return np.clip(col_f, 0.0, 1.0), nrm_f, rgh_f


# ------------------------------------------------------------------ public compiler API
def compile_trim_sheets(pack, out_dir=None, seed=7, size=DEFAULT_SIZE, materials_dir=None, scan_overrides=None):
    """Compile hybrid CC0 PBR scan + procedural trim sheets for a style pack.

    Produces 3 maps per sheet (`color`, `normal`, `roughness`) across the style's sheets
    (2 sheets = 6 maps total, staying within the `<= 6` map budget).
    """
    if isinstance(pack, str):
        pack = arch_kit.load_style(pack)
    else:
        issues = arch_kit.validate_style(pack)
        if issues:
            raise ValueError(f"Invalid style pack: {'; '.join(issues)}")

    size = int(size)
    rng = np.random.default_rng(int(seed))
    mat_root = materials_dir if materials_dir is not None else default_materials_dir()
    overrides = dict(scan_overrides or {})
    style_name = pack["name"]

    sheets_out = {}
    map_count = 0

    for skey in sorted(pack["trim_sheets"]):
        sdef = pack["trim_sheets"][skey]
        layout = arch_kit.strip_layout(pack, skey, size=size)
        color = np.zeros((size, size, 3), dtype=np.float64)
        normal = np.zeros((size, size, 3), dtype=np.float64)
        rough = np.zeros((size, size), dtype=np.float64)
        sources = {}

        for st in sdef["strips"]:
            sname = st["name"]
            info = layout[sname]
            t, h_px = info["top_px"], info["height_px"]
            scan_id = overrides.get(sname) or st.get("scan") or st.get("scan_id") or st.get("pbr_scan")

            composited = None
            scan_maps = resolve_scan_maps(scan_id, materials_dir=mat_root) if scan_id else None
            if scan_maps is not None:
                composited = _composite_scan_strip(st, scan_maps, h_px, size, rng)

            if composited is not None:
                c_arr, n_arr, r_arr = composited
                sources[sname] = {
                    "mode": "scan",
                    "scan_id": scan_id,
                    "normal_is_dx": bool(scan_maps.get("normal_is_dx")),
                    "files": {
                        k: scan_maps[k].replace(os.sep, "/")
                        for k in ("color", "normal", "roughness")
                        if scan_maps.get(k)
                    },
                }
            else:
                c_arr, hf_arr, r_arr = arch_kit._synth_strip(st, h_px, size, rng)
                n_arr = _normal_from_height(hf_arr, strength=3.0)
                sources[sname] = {
                    "mode": "procedural",
                    "scan_id": scan_id,
                    "fallback": bool(scan_id),
                }

            color[t : t + h_px] = c_arr
            normal[t : t + h_px] = n_arr
            rough[t : t + h_px] = r_arr

        col_u8 = np.clip(color * 255.0 + 0.5, 0, 255).astype(np.uint8)
        nrm_u8 = np.clip(normal * 255.0 + 0.5, 0, 255).astype(np.uint8)
        rgh_u8 = np.clip(rough * 255.0 + 0.5, 0, 255).astype(np.uint8)

        entry = {
            "color": col_u8,
            "normal": nrm_u8,
            "roughness": rgh_u8,
            "layout": layout,
            "sources": sources,
        }
        if out_dir:
            paths = {}
            for mname, img in (("color", col_u8), ("normal", nrm_u8), ("roughness", rgh_u8)):
                fpath = os.path.join(out_dir, f"arch_{style_name}_{skey}_{mname}.png")
                write_png(fpath, img)
                paths[mname] = fpath.replace(os.sep, "/")
            entry["paths"] = paths
        map_count += len(DEFAULT_MAPS)
        sheets_out[skey] = entry

    return {
        "style": style_name,
        "size": size,
        "map_count": map_count,
        "materials_dir": mat_root.replace(os.sep, "/") if mat_root else None,
        "sheets": sheets_out,
    }


def trim_map_names(pack):
    """Return expected PNG filenames `arch_<style>_<sheet>_<map>.png` for `pack`."""
    if isinstance(pack, str):
        pack = arch_kit.load_style(pack)
    style = pack["name"]
    return [f"arch_{style}_{skey}_{m}.png" for skey in sorted(pack["trim_sheets"]) for m in DEFAULT_MAPS]


def ensure_trim_sheets(pack, out_dir, seed=7, size=DEFAULT_SIZE, materials_dir=None, scan_overrides=None, force=False):
    """Ensure trim-sheet PNGs exist in `out_dir`, compiling them when missing or forced.

    Returns `(paths_by_sheet, compiled_bool)`.
    """
    if isinstance(pack, str):
        pack = arch_kit.load_style(pack)
    style = pack["name"]
    paths_by_sheet = {}
    all_exist = True
    for skey in sorted(pack["trim_sheets"]):
        smap = {}
        for m in DEFAULT_MAPS:
            p = os.path.join(out_dir, f"arch_{style}_{skey}_{m}.png")
            smap[m] = p.replace(os.sep, "/")
            if not os.path.isfile(p):
                all_exist = False
        paths_by_sheet[skey] = smap
    if all_exist and not force and not scan_overrides:
        return paths_by_sheet, False

    res = compile_trim_sheets(
        pack,
        out_dir=out_dir,
        seed=seed,
        size=size,
        materials_dir=materials_dir,
        scan_overrides=scan_overrides,
    )
    return {skey: sdata["paths"] for skey, sdata in res["sheets"].items()}, True


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(json.dumps({
            "status": "fail",
            "summary": "usage: trims_pbr.py <style> --out <dir> [--size 1024] [--seed 7] [--materials <dir>]",
        }))
        return 2
    style = argv[0]
    out = argv[argv.index("--out") + 1] if "--out" in argv else os.path.join("build", "arch_kit", style)
    size = int(argv[argv.index("--size") + 1]) if "--size" in argv else DEFAULT_SIZE
    seed = int(argv[argv.index("--seed") + 1]) if "--seed" in argv else 7
    mat_dir = argv[argv.index("--materials") + 1] if "--materials" in argv else None

    res = compile_trim_sheets(style, out_dir=out, seed=seed, size=size, materials_dir=mat_dir)
    scan_strips = [
        f"{skey}.{sname}={info['scan_id']}"
        for skey, sdata in res["sheets"].items()
        for sname, info in sdata["sources"].items()
        if info["mode"] == "scan"
    ]
    print(json.dumps({
        "status": "pass",
        "style": res["style"],
        "size": res["size"],
        "map_count": res["map_count"],
        "scan_strips": scan_strips,
        "files": {k: v["paths"] for k, v in res["sheets"].items()},
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
