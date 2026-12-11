"""Godot 4 scene & asset emitter for Parallax (Phase 7.2).

Consumes ``kit/core/export_profiles.py`` (``godot4`` profile):
  - Physical scale: meters (1000 mm/unit), ``+Y`` up, ``-Z`` forward
  - Normals: OpenGL ``+Y`` tangent space
  - ORM channel packing: glTF 2.0 RGB (``R=AO, G=Roughness, B=Metalness``)
  - Collision naming: ``<Name>-col`` (single) / ``<Name>_01-col`` (multi-hull)
  - LOD naming: ``<Name>_LOD0..3``

Outputs:
  - ``<name>.glb`` (when running inside Blender with ``export_glb=True``)
  - ``textures/<name>_albedo.png``, ``textures/<name>_orm.png``, ``textures/<name>_normal.png``
  - ``<name>.tres`` (Godot 4 ``StandardMaterial3D``)
  - ``<name>.tscn`` (Godot 4 ``PackedScene`` with ``MeshInstance3D`` LOD ranges +
    ``StaticBody3D`` / ``CollisionShape3D``)

Pure-Python scene/resource generation and PNG writing work on Tier 0-1 CPUs
with zero mandatory GPU, PIL, or Godot binary dependencies.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.dirname(_HERE)
_CORE_DIR = os.path.join(_KIT_DIR, "core")
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)

import export_profiles  # noqa: E402

try:
    import bpy  # type: ignore
    from mathutils import Matrix  # type: ignore
except ImportError:  # pragma: no cover - pure Python mode
    bpy = None
    Matrix = None


DEFAULT_LOD_RANGES: tuple[tuple[float, float], ...] = (
    (0.0, 15.0),
    (15.0, 45.0),
    (45.0, 100.0),
    (100.0, 250.0),
)


# ---------------------------------------------------------------------------
# Pure-Python PNG I/O & Texture Helpers (works in both CPython & Blender 5.2)
# ---------------------------------------------------------------------------

def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _write_png_u8(path: str, img: np.ndarray) -> str:
    """Write a uint8 ``(H, W)``, ``(H, W, 3)``, or ``(H, W, 4)`` array to PNG."""
    arr = np.asarray(img)
    if arr.dtype != np.uint8:
        f = arr.astype(np.float32)
        if f.size and float(np.nanmax(f)) <= 1.001:
            f = f * 255.0
        arr = np.clip(np.rint(f), 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        h, w = arr.shape
        color_type = 0
        raw_rows = arr
    elif arr.ndim == 3 and arr.shape[2] == 3:
        h, w, _ = arr.shape
        color_type = 2
        raw_rows = arr.reshape(h, w * 3)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        h, w, _ = arr.shape
        color_type = 6
        raw_rows = arr.reshape(h, w * 4)
    else:
        raise ValueError(f"Unsupported PNG array shape: {arr.shape}")

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    # Prepend filter byte 0 to each scanline
    filtered = np.concatenate([np.zeros((h, 1), dtype=np.uint8), np.ascontiguousarray(raw_rows)], axis=1)
    compressed = zlib.compress(filtered.tobytes(), level=6)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", compressed) + _png_chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(payload)
    return os.path.abspath(path)


def _read_png_u8(path: str) -> np.ndarray:
    """Read an 8-bit PNG into a bit-exact uint8 numpy array (PIL -> pure-Python PNG -> bpy)."""
    try:
        from PIL import Image  # type: ignore  # noqa: PLC0415

        with Image.open(path) as im:
            return np.asarray(im)
    except Exception:
        pass

    # Pure-Python bit-exact PNG decoder (8-bit Grayscale/RGB/RGBA, filter modes 0..4)
    try:
        with open(path, "rb") as f:
            blob = f.read()
        if blob.startswith(b"\x89PNG\r\n\x1a\n"):
            pos = 8
            w = h = bit_depth = color_type = 0
            idat = bytearray()
            while pos + 8 <= len(blob):
                length = struct.unpack(">I", blob[pos : pos + 4])[0]
                ctype = blob[pos + 4 : pos + 8]
                cdata = blob[pos + 8 : pos + 8 + length]
                pos += 12 + length
                if ctype == b"IHDR":
                    w, h, bit_depth, color_type, _, _, _ = struct.unpack(">IIBBBBB", cdata)
                elif ctype == b"IDAT":
                    idat.extend(cdata)
                elif ctype == b"IEND":
                    break
            if bit_depth == 8 and color_type in (0, 2, 6):
                bpp = {0: 1, 2: 3, 6: 4}[color_type]
                raw = zlib.decompress(bytes(idat))
                stride = w * bpp
                out = np.zeros((h, stride), dtype=np.uint8)
                idx = 0
                for y in range(h):
                    flt = raw[idx]
                    idx += 1
                    row = np.frombuffer(raw[idx : idx + stride], dtype=np.uint8).astype(np.int32)
                    idx += stride
                    prev = out[y - 1].astype(np.int32) if y > 0 else np.zeros(stride, dtype=np.int32)
                    if flt == 0:
                        recon = row
                    elif flt == 1:
                        recon = row.copy()
                        for i in range(bpp, stride):
                            recon[i] = (recon[i] + recon[i - bpp]) & 0xFF
                    elif flt == 2:
                        recon = (row + prev) & 0xFF
                    elif flt == 3:
                        recon = row.copy()
                        for i in range(stride):
                            left = recon[i - bpp] if i >= bpp else 0
                            recon[i] = (recon[i] + ((left + prev[i]) >> 1)) & 0xFF
                    elif flt == 4:
                        recon = row.copy()
                        for i in range(stride):
                            a = recon[i - bpp] if i >= bpp else 0
                            b = prev[i]
                            c = prev[i - bpp] if i >= bpp else 0
                            p = a + b - c
                            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                            pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                            recon[i] = (recon[i] + pr) & 0xFF
                    else:
                        raise ValueError(f"Unsupported PNG filter type {flt}")
                    out[y] = recon.astype(np.uint8)
                return out.reshape(h, w) if bpp == 1 else out.reshape(h, w, bpp)
    except Exception:
        if bpy is None:
            raise

    if bpy is not None:
        img = bpy.data.images.load(os.path.abspath(path), check_existing=False)
        try:
            w, h = int(img.size[0]), int(img.size[1])
            ch = int(img.channels)
            buf = np.empty(w * h * ch, dtype=np.float32)
            img.pixels.foreach_get(buf)
            arr = buf.reshape(h, w, ch)[::-1]
            return np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
        finally:
            bpy.data.images.remove(img)
    raise ValueError(f"Unable to read image file: {path}")


def _resolve_texture_source(src: Any) -> np.ndarray | float | None:
    """Resolve a texture input (ndarray, PNG file path, bpy Image, or scalar) to ndarray/float."""
    if src is None:
        return None
    if isinstance(src, (int, float, np.floating, np.integer)):
        return float(src)
    if isinstance(src, (str, os.PathLike)):
        return _read_png_u8(str(src))
    if bpy is not None and isinstance(src, bpy.types.Image):
        w, h = int(src.size[0]), int(src.size[1])
        ch = int(src.channels)
        buf = np.empty(w * h * ch, dtype=np.float32)
        src.pixels.foreach_get(buf)
        arr = buf.reshape(h, w, ch)[::-1]
        return np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
    return np.asarray(src)


def _as_rgb_or_rgba_u8(arr: np.ndarray, *, force_rgb: bool = False) -> np.ndarray:
    a = np.asarray(arr)
    if a.dtype != np.uint8:
        f = a.astype(np.float32)
        if f.size and float(np.nanmax(f)) <= 1.001:
            f = f * 255.0
        a = np.clip(np.rint(f), 0, 255).astype(np.uint8)
    if a.ndim == 2:
        a = np.stack([a, a, a], axis=-1)
    if force_rgb and a.shape[-1] > 3:
        a = a[..., :3]
    return a


def _clean_name(name: str) -> str:
    return export_profiles._clean_base_name(name)


def _scale_factor_to_profile(source_unit_scale: str, target_profile: str | export_profiles.ExportProfile) -> float:
    """Resolve scale factor from a unit name ('meters', 'cm', 'studs') or profile name to ``target_profile``."""
    unit_to_profile = {
        "m": "godot4",
        "meter": "godot4",
        "meters": "godot4",
        "cm": "unreal5",
        "centimeter": "unreal5",
        "centimeters": "unreal5",
        "stud": "roblox",
        "studs": "roblox",
    }
    key = str(source_unit_scale or "meters").strip().lower()
    src_prof = unit_to_profile.get(key, source_unit_scale)
    return export_profiles.scale_factor_between(src_prof, target_profile)


def _to_res_path(rel_path: str, resource_root: str = "res://") -> str:
    norm = rel_path.replace("\\", "/").lstrip("/")
    root = str(resource_root or "res://").strip()
    if root.endswith("://"):
        return f"{root}{norm}"
    if "://" in root:
        scheme, rest = root.split("://", 1)
        rest = rest.strip("/")
        return f"{scheme}://{rest}/{norm}" if rest else f"{scheme}://{norm}"
    return f"{root.rstrip('/')}/{norm}"


# ---------------------------------------------------------------------------
# Shared Multi-Part LOD Grouping, Armature Preservation & Image Utilities
# ---------------------------------------------------------------------------

_LOD_SUFFIX_RE = re.compile(r"_LOD(\d+)$", re.IGNORECASE)


def _resize_image_u8(arr: np.ndarray, max_res: int, *, is_normal: bool = False) -> np.ndarray:
    """Pure-numpy high-quality resize clamping ``max(H, W) <= max_res`` (renormalizes tangent normals)."""
    a = np.asarray(arr)
    if a.dtype != np.uint8:
        f = a.astype(np.float32)
        if f.size and float(np.nanmax(f)) <= 1.001:
            f = f * 255.0
        a = np.clip(np.rint(f), 0, 255).astype(np.uint8)
    h, w = int(a.shape[0]), int(a.shape[1])
    lim = max(1, int(max_res))
    if max(h, w) <= lim:
        return a.copy()

    scale = float(lim) / float(max(h, w))
    new_h = max(1, int(round(h * scale)))
    new_w = max(1, int(round(w * scale)))

    was_2d = a.ndim == 2
    src = a[..., None].astype(np.float32) if was_2d else a.astype(np.float32)

    # Bilinear resize in pure numpy (fast, deterministic, zero PIL dependency)
    ys = np.linspace(0.0, max(h - 1, 0), new_h, dtype=np.float32)
    xs = np.linspace(0.0, max(w - 1, 0), new_w, dtype=np.float32)
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = np.minimum(y0 + 1, h - 1)
    x1 = np.minimum(x0 + 1, w - 1)
    wy = (ys - y0)[:, None, None]
    wx = (xs - x0)[None, :, None]

    # Separable area/box pre-filter when downscaling >= 2x to avoid aliasing
    ratio = max(h / float(new_h), w / float(new_w))
    if ratio >= 1.9:
        factor = int(ratio)
        if h >= factor * new_h and w >= factor * new_w and (h % factor == 0) and (w % factor == 0):
            # Exact integer block average (e.g. 2048 -> 1024 or 512)
            out_f = src.reshape(h // factor, factor, w // factor, factor, src.shape[2]).mean(axis=(1, 3))
            if out_f.shape[0] != new_h or out_f.shape[1] != new_w:
                sh, sw = out_f.shape[0], out_f.shape[1]
                ys2 = np.linspace(0.0, max(sh - 1, 0), new_h, dtype=np.float32)
                xs2 = np.linspace(0.0, max(sw - 1, 0), new_w, dtype=np.float32)
                y0_2 = np.floor(ys2).astype(np.int32)
                x0_2 = np.floor(xs2).astype(np.int32)
                y1_2 = np.minimum(y0_2 + 1, sh - 1)
                x1_2 = np.minimum(x0_2 + 1, sw - 1)
                wy2 = (ys2 - y0_2)[:, None, None]
                wx2 = (xs2 - x0_2)[None, :, None]
                top = out_f[y0_2][:, x0_2] * (1.0 - wx2) + out_f[y0_2][:, x1_2] * wx2
                bot = out_f[y1_2][:, x0_2] * (1.0 - wx2) + out_f[y1_2][:, x1_2] * wx2
                out_f = top * (1.0 - wy2) + bot * wy2
        else:
            top = src[y0][:, x0] * (1.0 - wx) + src[y0][:, x1] * wx
            bot = src[y1][:, x0] * (1.0 - wx) + src[y1][:, x1] * wx
            out_f = top * (1.0 - wy) + bot * wy
    else:
        top = src[y0][:, x0] * (1.0 - wx) + src[y0][:, x1] * wx
        bot = src[y1][:, x0] * (1.0 - wx) + src[y1][:, x1] * wx
        out_f = top * (1.0 - wy) + bot * wy

    if is_normal and out_f.shape[2] >= 3:
        n = (out_f[..., :3] / 255.0) * 2.0 - 1.0
        lens = np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-6)
        n = n / lens
        out_f = out_f.copy()
        out_f[..., :3] = np.clip((n * 0.5 + 0.5) * 255.0, 0.0, 255.0)

    out_u8 = np.clip(np.rint(out_f), 0, 255).astype(np.uint8)
    return out_u8[..., 0] if was_2d else out_u8


def _parse_lod_level(name_or_key: Any, default: int = 0) -> int:
    if isinstance(name_or_key, (int, np.integer)):
        return max(0, int(name_or_key))
    s = str(name_or_key or "").strip()
    m = _LOD_SUFFIX_RE.search(s)
    if m:
        return int(m.group(1))
    m2 = re.match(r"^LOD(\d+)$", s, re.IGNORECASE)
    if m2:
        return int(m2.group(1))
    return int(default)


def _group_lod_objects(
    clean_name: str,
    base_objs: list[Any],
    lod_objs: Any,
    prof: str | export_profiles.ExportProfile,
) -> tuple[dict[int, list[Any]], dict[int, list[str]], bool]:
    """Group LOD0 (base_objs) + LOD1..N cleanly without dropping LOD0 or scrambling multi-part names.

    Returns ``(lod_groups, level_names, is_multipart)`` where:
      - ``lod_groups`` maps ``lod_level (int) -> list of objects/strings``
      - ``level_names`` maps ``lod_level (int) -> list of engine-formatted target names``
      - ``is_multipart`` is True when any LOD level contains multiple distinct parts.
    """
    profile = export_profiles.get_profile(prof)

    def _is_mesh(o: Any) -> bool:
        return getattr(o, "type", None) == "MESH"

    has_blender = bpy is not None and (
        any(_is_mesh(o) for o in base_objs)
        or (
            isinstance(lod_objs, dict)
            and any(_is_mesh(o) for vs in lod_objs.values() for o in (vs if isinstance(vs, (list, tuple)) else [vs]))
        )
        or (isinstance(lod_objs, (list, tuple)) and any(_is_mesh(o) for o in lod_objs))
    )

    lod_groups: dict[int, list[Any]] = {}

    if isinstance(lod_objs, dict):
        for k, v in lod_objs.items():
            lvl = _parse_lod_level(k, default=0)
            items = list(v) if isinstance(v, (list, tuple)) else [v]
            if has_blender:
                items = [o for o in items if _is_mesh(o)]
            if items:
                lod_groups.setdefault(lvl, []).extend(items)
        # Never drop LOD0 base_objs if caller only passed LOD1..3 in dict
        if 0 not in lod_groups and base_objs:
            b_items = [o for o in base_objs if _is_mesh(o)] if has_blender else list(base_objs)
            if b_items:
                lod_groups[0] = b_items
    elif not has_blender:
        # Pure-Python mode (strings/placeholders): preserve full backward compatibility
        if lod_objs is not None:
            raw_lods = list(lod_objs)
            if raw_lods:
                for i, item in enumerate(raw_lods):
                    lod_groups[i] = [item]
            else:
                lod_groups[0] = list(base_objs) if base_objs else [export_profiles.format_lod_name(clean_name, 0, profile)]
        elif base_objs:
            lod_groups[0] = list(base_objs)
        else:
            lod_groups[0] = [export_profiles.format_lod_name(clean_name, 0, profile)]
    else:
        # Blender MESH mode
        base_meshes = [o for o in base_objs if _is_mesh(o)]
        if lod_objs is None:
            lod_groups[0] = base_meshes
        else:
            lod_meshes = [o for o in lod_objs if _is_mesh(o)]
            base_ids = {id(o) for o in base_meshes}
            lod_ids = {id(o) for o in lod_meshes}
            base_in_lods = bool(base_meshes) and base_ids.issubset(lod_ids)

            if base_in_lods:
                # Caller included LOD0 inside lod_objs (e.g. [lod0, lod1, lod2])
                if all(_LOD_SUFFIX_RE.search(o.name) for o in lod_meshes):
                    for o in lod_meshes:
                        lvl = _parse_lod_level(o.name, default=0)
                        lod_groups.setdefault(lvl, []).append(o)
                elif len(base_meshes) <= 1:
                    for idx, o in enumerate(lod_meshes):
                        lod_groups[idx] = [o]
                else:
                    lod_groups[0] = list(base_meshes)
                    for o in lod_meshes:
                        if id(o) not in base_ids:
                            lvl = _parse_lod_level(o.name, default=1)
                            lod_groups.setdefault(max(1, lvl), []).append(o)
            else:
                # Caller passed base_objs as LOD0 and lod_objs as LOD1..N (NEVER drop LOD0!)
                if base_meshes:
                    lod_groups[0] = list(base_meshes)
                non_base_lods = [o for o in lod_meshes if id(o) not in base_ids]
                if len(base_meshes) <= 1 and non_base_lods and not any(_LOD_SUFFIX_RE.search(o.name) for o in non_base_lods):
                    for idx, o in enumerate(non_base_lods, start=1):
                        lod_groups[idx] = [o]
                else:
                    for o in non_base_lods:
                        m = _LOD_SUFFIX_RE.search(o.name)
                        lvl = int(m.group(1)) if m else 1
                        if lvl == 0 and base_meshes:
                            # Skip duplicate LOD0 clone if base_meshes already provides LOD0
                            continue
                        lod_groups.setdefault(lvl, []).append(o)

    if not lod_groups:
        lod_groups = {0: [export_profiles.format_lod_name(clean_name, 0, profile)]}

    lod_groups = {lvl: lod_groups[lvl] for lvl in sorted(lod_groups.keys())}
    is_multipart = any(len(objs) > 1 for objs in lod_groups.values())

    level_names: dict[int, list[str]] = {}
    used_names: set[str] = set()
    for lvl, objs in lod_groups.items():
        names_here: list[str] = []
        for src in objs:
            if not is_multipart:
                cand = export_profiles.format_lod_name(clean_name, lvl, profile)
            else:
                raw_n = src.name if hasattr(src, "name") else str(src)
                stem = _clean_name(_LOD_SUFFIX_RE.sub("", raw_n))
                cand = export_profiles.format_lod_name(stem, lvl, profile)
                if cand in used_names:
                    suffix_idx = 2
                    while True:
                        alt = export_profiles.format_lod_name(f"{stem}_{suffix_idx:02d}", lvl, profile)
                        if alt not in used_names:
                            cand = alt
                            break
                        suffix_idx += 1
            used_names.add(cand)
            names_here.append(cand)
        level_names[lvl] = names_here

    return lod_groups, level_names, is_multipart


def _collect_linked_armatures(mesh_objs: list[Any], extra_armatures: list[Any] | None = None) -> list[Any]:
    """Collect unique Blender ARMATURE objects referenced by modifiers or parents of ``mesh_objs``."""
    if bpy is None:
        return []
    found: list[Any] = []
    seen: set[int] = set()

    def _add(arm: Any) -> None:
        if arm is not None and getattr(arm, "type", None) == "ARMATURE" and id(arm) not in seen:
            seen.add(id(arm))
            found.append(arm)

    for arm in (extra_armatures or []):
        _add(arm)
    for obj in mesh_objs:
        if obj is None or getattr(obj, "type", None) != "MESH":
            continue
        if getattr(obj, "parent", None) is not None and getattr(obj.parent, "type", None) == "ARMATURE":
            _add(obj.parent)
        for mod in getattr(obj, "modifiers", ()):
            if getattr(mod, "type", None) == "ARMATURE" and getattr(mod, "object", None) is not None:
                _add(mod.object)
    return found


def _find_mesh_armature(obj: Any) -> Any | None:
    if obj is None or getattr(obj, "type", None) != "MESH":
        return None
    for mod in getattr(obj, "modifiers", ()):
        if getattr(mod, "type", None) == "ARMATURE" and getattr(mod, "object", None) is not None:
            if getattr(mod.object, "type", None) == "ARMATURE":
                return mod.object
    if getattr(obj, "parent", None) is not None and getattr(obj.parent, "type", None) == "ARMATURE":
        return obj.parent
    return None


def _normalize_skin_weights(obj: Any, valid_bone_names: set[str] | None = None, max_influences: int = 4) -> dict[str, int]:
    """Normalize vertex group weights on ``obj`` so every skinned vertex has sum==1.0 and <=4 influences."""
    me = obj.data
    if not obj.vertex_groups or len(me.vertices) == 0:
        return {"skinned_verts": 0, "normalized": 0}
    idx_to_vg = {vg.index: vg for vg in obj.vertex_groups}
    valid_indices: set[int] | None = None
    if valid_bone_names:
        matched = {vg.index for vg in obj.vertex_groups if vg.name in valid_bone_names}
        if matched:
            valid_indices = matched

    skinned = 0
    normalized = 0
    for v in me.vertices:
        entries = []
        to_remove = []
        for g in v.groups:
            if valid_indices is not None and g.group not in valid_indices:
                to_remove.append(g.group)
            elif g.weight > 1e-6:
                entries.append((g.group, float(g.weight)))
            else:
                to_remove.append(g.group)
        if not entries:
            for gidx in to_remove:
                idx_to_vg[gidx].remove([v.index])
            continue
        skinned += 1
        entries.sort(key=lambda pair: -pair[1])
        if len(entries) > max_influences:
            for gidx, _w in entries[max_influences:]:
                to_remove.append(gidx)
            entries = entries[:max_influences]
        tot = sum(w for _g, w in entries)
        if tot <= 1e-9:
            continue
        needs_fix = bool(to_remove) or abs(tot - 1.0) > 1e-5
        if needs_fix:
            for gidx in to_remove:
                idx_to_vg[gidx].remove([v.index])
            for gidx, w in entries:
                idx_to_vg[gidx].add([v.index], w / tot, "REPLACE")
            normalized += 1
    return {"skinned_verts": skinned, "normalized": normalized}


def _duplicate_armature_scaled(
    src_arm: Any,
    scale_mat: Any,
    tmp_col: Any,
    *,
    name: str | None = None,
) -> tuple[Any, Any]:
    """Duplicate ``src_arm`` and bake ``scale_mat @ src_arm.matrix_world`` cleanly into edit bones."""
    dup_arm_data = src_arm.data.copy()
    target_name = name or src_arm.name
    dup_arm_data.name = f"{target_name}_Data"
    dup_arm = src_arm.copy()
    dup_arm.data = dup_arm_data
    dup_arm.name = target_name
    dup_arm.parent = None
    tmp_col.objects.link(dup_arm)
    dup_arm.hide_viewport = False
    dup_arm.hide_set(False)

    # Reset pose transforms to rest pose & strip custom bone shape meshes so glTF/FBX never emit stray meshes
    if dup_arm.pose:
        for pb in dup_arm.pose.bones:
            pb.location = (0.0, 0.0, 0.0)
            pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            pb.rotation_euler = (0.0, 0.0, 0.0)
            pb.scale = (1.0, 1.0, 1.0)
            pb.custom_shape = None

    arm_mw = scale_mat @ src_arm.matrix_world
    is_ident = all(
        abs(arm_mw[r][c] - (1.0 if r == c else 0.0)) < 1e-6
        for r in range(4)
        for c in range(4)
    )
    if not is_ident:
        bpy.ops.object.select_all(action="DESELECT")
        dup_arm.select_set(True)
        bpy.context.view_layer.objects.active = dup_arm
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            for eb in dup_arm_data.edit_bones:
                eb.head = arm_mw @ eb.head
                eb.tail = arm_mw @ eb.tail
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
        dup_arm.matrix_world = Matrix.Identity(4)
    else:
        dup_arm.matrix_world = Matrix.Identity(4)

    return dup_arm, dup_arm_data


def _apply_non_armature_modifiers(dup: Any) -> None:
    """Apply non-ARMATURE modifiers cleanly on an export duplicate while preserving ARMATURE skinning."""
    non_arm_mods = [m for m in list(dup.modifiers) if m.type != "ARMATURE"]
    if not non_arm_mods:
        return
    # Temporarily disable ARMATURE modifiers while applying static modifiers (e.g. WEIGHTED_NORMAL)
    arm_states = []
    for m in dup.modifiers:
        if m.type == "ARMATURE":
            arm_states.append((m, m.show_viewport))
            m.show_viewport = False
    try:
        bpy.ops.object.select_all(action="DESELECT")
        dup.select_set(True)
        bpy.context.view_layer.objects.active = dup
        for m in non_arm_mods:
            try:
                with bpy.context.temp_override(object=dup, active_object=dup, selected_objects=[dup]):
                    bpy.ops.object.modifier_apply(modifier=m.name)
            except Exception:
                try:
                    dup.modifiers.remove(m)
                except Exception:
                    pass
    finally:
        for m, prev in arm_states:
            m.show_viewport = prev


def _stash_conflicting_names(
    names_needed: list[str],
    exclude_objs: set[int] | None = None,
) -> tuple[list[tuple[Any, str]], list[tuple[Any, str]]]:
    """Temporarily rename existing scene objects/meshes whose names collide with export target names.

    Prevents Blender from silently appending ``.001`` (e.g. ``Part_LOD1.001``) during export,
    and returns ``(stashed_objs, stashed_meshes)`` to restore verbatim in ``finally``.
    """
    if bpy is None:
        return [], []
    needed = set(names_needed)
    excl = exclude_objs or set()
    stashed_objs: list[tuple[Any, str]] = []
    stashed_meshes: list[tuple[Any, str]] = []
    counter = 0
    for obj in list(bpy.data.objects):
        if id(obj) in excl:
            continue
        if obj.name in needed:
            orig = obj.name
            counter += 1
            obj.name = f"__parallax_stash_{counter}_{orig}"
            stashed_objs.append((obj, orig))
    for me in list(bpy.data.meshes):
        if me.name in needed:
            orig = me.name
            counter += 1
            me.name = f"__parallax_stash_m_{counter}_{orig}"
            stashed_meshes.append((me, orig))
    return stashed_objs, stashed_meshes


def _restore_stashed_names(
    stashed_objs: list[tuple[Any, str]],
    stashed_meshes: list[tuple[Any, str]],
) -> None:
    for obj, orig in stashed_objs:
        try:
            obj.name = orig
        except ReferenceError:
            pass
    for me, orig in stashed_meshes:
        try:
            me.name = orig
        except ReferenceError:
            pass


def _prepare_export_material_copy(mat: Any, *, for_fbx: bool = False) -> Any:
    """Clone ``mat`` and preserve glass/transmission/metallic/roughness defaults across FBX & glTF."""
    if mat is None:
        return None
    dup_mat = mat.copy()
    if not dup_mat.use_nodes or not dup_mat.node_tree:
        return dup_mat
    nt = dup_mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return dup_mat

    # Preserve glass transmission cleanly: in FBX, mirror Transmission Weight into Alpha/Opacity so glass stays transparent
    trans_sock = bsdf.inputs.get("Transmission Weight")
    alpha_sock = bsdf.inputs.get("Alpha")
    trans_val = float(trans_sock.default_value) if (trans_sock is not None and not trans_sock.is_linked) else 0.0
    if for_fbx and trans_val > 0.1 and alpha_sock is not None and not alpha_sock.is_linked:
        if float(alpha_sock.default_value) >= 0.98:
            alpha_sock.default_value = max(0.06, round(1.0 - 0.88 * trans_val, 4))
        dup_mat["parallax_transmission_weight"] = trans_val
        ior_sock = bsdf.inputs.get("IOR")
        if ior_sock is not None:
            dup_mat["parallax_ior"] = float(ior_sock.default_value)

    # Also mirror scalar Roughness/Metallic onto material-level fallback attributes for PrincipledBSDFWrapper
    r_sock = bsdf.inputs.get("Roughness")
    m_sock = bsdf.inputs.get("Metallic")
    if r_sock is not None:
        dup_mat.roughness = float(r_sock.default_value)
    if m_sock is not None:
        dup_mat.metallic = float(m_sock.default_value)
    return dup_mat


# ---------------------------------------------------------------------------
# Pure-Python Godot 4 .tres and .tscn Generators
# ---------------------------------------------------------------------------

def generate_godot_tres(
    name: str,
    *,
    albedo_path: str | None = None,
    orm_path: str | None = None,
    normal_path: str | None = None,
    roughness: float = 1.0,
    metallic: float = 1.0,
    ao_light_affect: float = 0.5,
    normal_scale: float = 1.0,
    resource_root: str = "res://",
) -> str:
    """Generate a valid plain-text Godot 4 ``StandardMaterial3D`` (``.tres``)."""
    clean = _clean_name(name)
    ext_lines: list[str] = []
    ext_ids: dict[str, str] = {}
    idx = 1

    if albedo_path:
        rid = f"{idx}_albedo"
        ext_ids["albedo"] = rid
        ext_lines.append(f'[ext_resource type="Texture2D" path="{_to_res_path(albedo_path, resource_root)}" id="{rid}"]')
        idx += 1
    if orm_path:
        rid = f"{idx}_orm"
        ext_ids["orm"] = rid
        ext_lines.append(f'[ext_resource type="Texture2D" path="{_to_res_path(orm_path, resource_root)}" id="{rid}"]')
        idx += 1
    if normal_path:
        rid = f"{idx}_normal"
        ext_ids["normal"] = rid
        ext_lines.append(f'[ext_resource type="Texture2D" path="{_to_res_path(normal_path, resource_root)}" id="{rid}"]')
        idx += 1

    load_steps = 1 + len(ext_lines)
    lines: list[str] = [f'[gd_resource type="StandardMaterial3D" load_steps={load_steps} format=3]', ""]
    if ext_lines:
        lines.extend(ext_lines)
        lines.append("")

    lines.append("[resource]")
    lines.append(f'resource_name = "{clean}_Mat"')
    if "albedo" in ext_ids:
        lines.append(f'albedo_texture = ExtResource("{ext_ids["albedo"]}")')
    else:
        lines.append("albedo_color = Color(0.8, 0.8, 0.8, 1)")

    if "orm" in ext_ids:
        # glTF 2.0 ORM packing: R=AO (0), G=Roughness (1), B=Metalness (2)
        lines.append(f"metallic = {float(metallic):.4g}")
        lines.append(f'metallic_texture = ExtResource("{ext_ids["orm"]}")')
        lines.append("metallic_texture_channel = 2")
        lines.append(f"roughness = {float(roughness):.4g}")
        lines.append(f'roughness_texture = ExtResource("{ext_ids["orm"]}")')
        lines.append("roughness_texture_channel = 1")
        lines.append("ao_enabled = true")
        lines.append(f"ao_light_affect = {float(ao_light_affect):.4g}")
        lines.append(f'ao_texture = ExtResource("{ext_ids["orm"]}")')
        lines.append("ao_texture_channel = 0")
    else:
        lines.append(f"metallic = {float(metallic):.4g}")
        lines.append(f"roughness = {float(roughness):.4g}")

    if "normal" in ext_ids:
        lines.append("normal_enabled = true")
        lines.append(f"normal_scale = {float(normal_scale):.4g}")
        lines.append(f'normal_texture = ExtResource("{ext_ids["normal"]}")')

    return "\n".join(lines) + "\n"


def generate_godot_tscn(
    name: str,
    *,
    glb_rel_path: str | None = None,
    material_rel_path: str | None = None,
    lod_names: list[str] | None = None,
    lod_ranges: list[tuple[float, float]] | None = None,
    collision_names: list[str] | None = None,
    resource_root: str = "res://",
) -> str:
    """Generate a valid plain-text Godot 4 ``PackedScene`` (``.tscn``).

    Includes:
      - Root ``Node3D``
      - ``MeshInstance3D`` nodes for each LOD with ``visibility_range_begin`` /
        ``visibility_range_end`` and ``StandardMaterial3D`` override
      - ``StaticBody3D`` with ``CollisionShape3D`` convex hulls
    """
    clean = _clean_name(name)
    lods = list(lod_names) if lod_names else [export_profiles.format_lod_name(clean, 0, "godot4")]
    cols = list(collision_names) if collision_names else []
    ranges = list(lod_ranges) if lod_ranges else list(DEFAULT_LOD_RANGES)

    ext_lines: list[str] = []
    ext_ids: dict[str, str] = {}
    eidx = 1
    if glb_rel_path:
        rid = f"{eidx}_glb"
        ext_ids["glb"] = rid
        ext_lines.append(f'[ext_resource type="PackedScene" path="{_to_res_path(glb_rel_path, resource_root)}" id="{rid}"]')
        eidx += 1
    if material_rel_path:
        rid = f"{eidx}_mat"
        ext_ids["mat"] = rid
        ext_lines.append(f'[ext_resource type="Material" path="{_to_res_path(material_rel_path, resource_root)}" id="{rid}"]')
        eidx += 1

    sub_lines: list[str] = []
    col_shape_ids: list[str] = []
    for c_idx in range(len(cols)):
        sid = f"ConvexPolygonShape3D_{c_idx + 1:02d}"
        col_shape_ids.append(sid)
        sub_lines.append(f'[sub_resource type="ConvexPolygonShape3D" id="{sid}"]')

    load_steps = 1 + len(ext_lines) + len(sub_lines)
    lines: list[str] = [f"[gd_scene load_steps={load_steps} format=3]", ""]

    if ext_lines:
        lines.extend(ext_lines)
        lines.append("")
    if sub_lines:
        for sl in sub_lines:
            lines.append(sl)
            lines.append("")

    # Root Node3D
    lines.append(f'[node name="{clean}" type="Node3D"]')
    if "glb" in ext_ids:
        lines.append(f'metadata/source_glb = ExtResource("{ext_ids["glb"]}")')
    lines.append('metadata/parallax_engine = "godot4"')
    lines.append("")

    # LOD MeshInstance3D hierarchy (each mesh inherits the visibility range of its actual LOD level)
    for i, lod_name in enumerate(lods):
        lvl = _parse_lod_level(lod_name, default=i)
        if lvl < len(ranges):
            r_begin, r_end = ranges[lvl]
        else:
            prev_end = ranges[-1][1] if ranges else 15.0
            r_begin = prev_end * (2.0 ** (lvl - len(ranges)))
            r_end = r_begin * 2.5
        lines.append(f'[node name="{lod_name}" type="MeshInstance3D" parent="."]')
        lines.append(f"visibility_range_begin = {float(r_begin):.2f}")
        lines.append(f"visibility_range_end = {float(r_end):.2f}")
        lines.append("visibility_range_fade_mode = 1")
        if "mat" in ext_ids:
            lines.append(f'surface_material_override/0 = ExtResource("{ext_ids["mat"]}")')
        lines.append("")

    # StaticBody3D + CollisionShape3D children
    if cols:
        lines.append('[node name="StaticBody3D" type="StaticBody3D" parent="."]')
        lines.append("")
        for col_name, sid in zip(cols, col_shape_ids):
            lines.append(f'[node name="{col_name}" type="CollisionShape3D" parent="StaticBody3D"]')
            lines.append(f'shape = SubResource("{sid}")')
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def check_godot_cli(scene_path: str | None = None, project_dir: str | None = None) -> dict[str, Any]:
    """Optionally probe ``godot --headless`` if Godot 4 is installed on PATH."""
    exe = shutil.which("godot4") or shutil.which("godot")
    if not exe:
        return {"available": False, "executable": None, "checked": False, "returncode": None, "stdout": ""}

    cmd = [exe, "--headless", "--version"]
    if project_dir and scene_path:
        cmd = [exe, "--headless", "--path", os.path.abspath(project_dir), "--quit"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
        return {
            "available": True,
            "executable": exe,
            "checked": True,
            "returncode": int(proc.returncode),
            "stdout": (proc.stdout or "").strip()[:400],
            "stderr": (proc.stderr or "").strip()[:400],
        }
    except Exception as exc:  # pragma: no cover - environment dependent
        return {
            "available": True,
            "executable": exe,
            "checked": False,
            "returncode": None,
            "error": str(exc),
        }


# ---------------------------------------------------------------------------
# Blender GLB Exporter Helper (non-destructive copy + meters scale + naming)
# ---------------------------------------------------------------------------

def _export_godot_glb(
    clean_name: str,
    glb_path: str,
    lod_groups: dict[int, list[Any]],
    level_names: dict[int, list[str]],
    collision_objs: list[Any],
    *,
    armature_objs: list[Any] | None = None,
    source_unit_scale: str = "meters",
) -> tuple[list[str], list[str], list[str]]:
    """Export grouped LOD0..N, linked Armatures (skinned meshes parented cleanly), and ``-col`` hulls to ``.glb``."""
    if bpy is None:
        raise RuntimeError("_export_godot_glb requires Blender bpy")

    scale = _scale_factor_to_profile(source_unit_scale, "godot4")
    scale_mat = Matrix.Scale(scale, 4)

    all_lod_meshes = [o for objs in lod_groups.values() for o in objs if getattr(o, "type", None) == "MESH"]
    linked_arms = _collect_linked_armatures(all_lod_meshes, extra_armatures=armature_objs)

    prev_sel = list(bpy.context.selected_objects)
    prev_act = bpy.context.view_layer.objects.active
    tmp_col = bpy.data.collections.new(f"_parallax_godot_export_{clean_name}")
    bpy.context.scene.collection.children.link(tmp_col)
    created_objs: list[Any] = []
    created_meshes: list[Any] = []
    created_arm_datas: list[Any] = []
    created_mats: list[Any] = []

    lod_names: list[str] = []
    col_names: list[str] = []
    arm_names: list[str] = []
    arm_map: dict[int, Any] = {}
    arm_bone_names: dict[int, set[str]] = {}
    mat_cache: dict[int, Any] = {}
    stashed_objs: list[tuple[Any, str]] = []
    stashed_meshes: list[tuple[Any, str]] = []

    try:
        is_single_col = len(collision_objs) == 1
        planned_names = [n for lvl in sorted(level_names.keys()) for n in level_names[lvl]]
        planned_names.extend(
            export_profiles.format_collision_name(clean_name, idx, "godot4", single=is_single_col)
            for idx in range(len(collision_objs))
        )
        stashed_objs, stashed_meshes = _stash_conflicting_names(planned_names)

        for src_arm in linked_arms:
            dup_arm, dup_arm_data = _duplicate_armature_scaled(src_arm, scale_mat, tmp_col)
            created_objs.append(dup_arm)
            created_arm_datas.append(dup_arm_data)
            arm_map[id(src_arm)] = dup_arm
            arm_bone_names[id(src_arm)] = {b.name for b in dup_arm_data.bones}
            arm_names.append(dup_arm.name)

        bpy.ops.object.select_all(action="DESELECT")

        for lvl in sorted(lod_groups.keys()):
            objs = lod_groups[lvl]
            names = level_names.get(lvl, [])
            for src, target_name in zip(objs, names):
                if src is None or getattr(src, "type", None) != "MESH":
                    continue
                dup_me = src.data.copy()
                dup_me.name = target_name
                # Clone materials non-destructively so glTF preserves PBR & glass cleanly
                for slot_i in range(len(dup_me.materials)):
                    src_m = dup_me.materials[slot_i]
                    if src_m is not None:
                        if id(src_m) not in mat_cache:
                            dm = _prepare_export_material_copy(src_m, for_fbx=False)
                            mat_cache[id(src_m)] = dm
                            created_mats.append(dm)
                        dup_me.materials[slot_i] = mat_cache[id(src_m)]

                dup = src.copy()
                dup.data = dup_me
                dup.name = target_name
                dup.parent = None
                tmp_col.objects.link(dup)
                dup.hide_viewport = False
                dup.hide_set(False)

                src_arm = _find_mesh_armature(src)
                if src_arm is not None and id(src_arm) in arm_map:
                    dup_arm = arm_map[id(src_arm)]
                    _apply_non_armature_modifiers(dup)
                    dup_me.transform(scale_mat @ src.matrix_world)
                    dup.matrix_world = Matrix.Identity(4)
                    # Retarget or add ARMATURE modifier + parent cleanly to armature (zero glTF warnings!)
                    has_arm_mod = False
                    for mod in dup.modifiers:
                        if mod.type == "ARMATURE":
                            mod.object = dup_arm
                            has_arm_mod = True
                    if not has_arm_mod:
                        am = dup.modifiers.new("Armature", "ARMATURE")
                        am.object = dup_arm
                        am.use_vertex_groups = True
                    dup.parent = dup_arm
                    dup.parent_type = "OBJECT"
                    dup.matrix_parent_inverse = Matrix.Identity(4)
                    dup.matrix_world = Matrix.Identity(4)
                    _normalize_skin_weights(dup, valid_bone_names=arm_bone_names.get(id(src_arm)), max_influences=4)
                else:
                    _apply_non_armature_modifiers(dup)
                    dup.matrix_world = scale_mat @ src.matrix_world

                created_objs.append(dup)
                created_meshes.append(dup_me)
                lod_names.append(target_name)

        is_single_col = len(collision_objs) == 1
        for idx, src in enumerate(collision_objs):
            if src is None or getattr(src, "type", None) != "MESH":
                continue
            target_name = export_profiles.format_collision_name(
                clean_name, idx, "godot4", single=is_single_col
            )
            dup_me = src.data.copy()
            dup_me.name = target_name
            dup = src.copy()
            dup.data = dup_me
            dup.name = target_name
            dup.parent = None
            dup.matrix_world = scale_mat @ src.matrix_world
            tmp_col.objects.link(dup)
            dup.hide_viewport = False
            dup.hide_set(False)
            created_objs.append(dup)
            created_meshes.append(dup_me)
            col_names.append(target_name)

        if created_objs:
            bpy.ops.object.select_all(action="DESELECT")
            for obj in created_objs:
                obj.select_set(True)
            bpy.context.view_layer.objects.active = created_objs[0]
            bpy.context.view_layer.update()
            os.makedirs(os.path.dirname(os.path.abspath(glb_path)), exist_ok=True)
            export_kw: dict[str, Any] = {
                "filepath": os.path.abspath(glb_path),
                "export_format": "GLB",
                "use_selection": True,
                "export_yup": True,
                "export_apply": False,
                "export_normals": True,
            }
            if arm_names:
                export_kw["export_skins"] = True
                export_kw["export_def_bones"] = False
            bpy.ops.export_scene.gltf(**export_kw)
        return lod_names, col_names, arm_names
    finally:
        for obj in created_objs:
            if obj.name in bpy.data.objects:
                bpy.data.objects.remove(obj, do_unlink=True)
        for me in created_meshes:
            if me.name in bpy.data.meshes:
                bpy.data.meshes.remove(me)
        for ad in created_arm_datas:
            if ad.name in bpy.data.armatures:
                bpy.data.armatures.remove(ad)
        for dm in created_mats:
            if dm.name in bpy.data.materials:
                bpy.data.materials.remove(dm)
        if tmp_col.name in bpy.data.collections:
            bpy.data.collections.remove(tmp_col)
        _restore_stashed_names(stashed_objs, stashed_meshes)
        bpy.ops.object.select_all(action="DESELECT")
        for obj in prev_sel:
            try:
                obj.select_set(True)
            except ReferenceError:
                pass
        if prev_act is not None:
            try:
                bpy.context.view_layer.objects.active = prev_act
            except ReferenceError:
                pass


# ---------------------------------------------------------------------------
# Main Public Entry Point
# ---------------------------------------------------------------------------

def emit_godot4_asset(
    name: str,
    mesh_objs: Any,
    out_dir: str,
    textures: dict[str, Any] | None = None,
    lod_objs: Any = None,
    collision_objs: list[Any] | None = None,
    export_glb: bool = True,
    *,
    armature_objs: list[Any] | None = None,
    source_unit_scale: str = "meters",
    source_normal_y: str = "+Y",
    lod_ranges: list[tuple[float, float]] | None = None,
    run_godot_check: bool = False,
) -> dict[str, Any]:
    """Emit a complete Godot 4 asset bundle (``.glb``, ORM/PBR PNGs, ``.tres``, ``.tscn``)."""
    prof = export_profiles.get_profile("godot4")
    clean = _clean_name(name)
    abs_out = os.path.abspath(out_dir)
    tex_dir = os.path.join(abs_out, "textures")
    os.makedirs(tex_dir, exist_ok=True)

    # Normalize object lists (accepts single object, list of Blender objs, or pure-Python name strings)
    if mesh_objs is None:
        base_objs: list[Any] = []
    elif isinstance(mesh_objs, (list, tuple)):
        base_objs = list(mesh_objs)
    else:
        base_objs = [mesh_objs]

    lod_groups, level_names, is_multipart = _group_lod_objects(clean, base_objs, lod_objs, prof)
    effective_lods = [o for lvl in sorted(lod_groups.keys()) for o in lod_groups[lvl]]
    effective_cols = list(collision_objs) if collision_objs is not None else []

    # 1. Export textures (Albedo, OpenGL +Y Normal, glTF ORM R=AO G=Rough B=Metal)
    written_textures: dict[str, str] = {}
    tex_rel: dict[str, str] = {}
    tex = dict(textures or {})

    albedo_src = _resolve_texture_source(tex.get("albedo") if "albedo" in tex else tex.get("base_color"))
    if isinstance(albedo_src, np.ndarray):
        albedo_rel = f"textures/{clean}_albedo.png"
        albedo_abs = _write_png_u8(os.path.join(abs_out, albedo_rel), _as_rgb_or_rgba_u8(albedo_src))
        written_textures["albedo"] = albedo_abs
        tex_rel["albedo"] = albedo_rel

    normal_src = _resolve_texture_source(tex.get("normal"))
    if isinstance(normal_src, np.ndarray):
        # Godot 4 uses +Y OpenGL normals natively
        normal_gl = export_profiles.swizzle_normal_y(
            _as_rgb_or_rgba_u8(normal_src, force_rgb=True),
            from_y=source_normal_y,
            to_y=prof.normal_y,
        )
        normal_rel = f"textures/{clean}_normal.png"
        normal_abs = _write_png_u8(os.path.join(abs_out, normal_rel), normal_gl)
        written_textures["normal"] = normal_abs
        tex_rel["normal"] = normal_rel

    orm_explicit = _resolve_texture_source(tex.get("orm"))
    ao_src = _resolve_texture_source(tex.get("ao"))
    rough_src = _resolve_texture_source(tex.get("roughness"))
    metal_src = _resolve_texture_source(tex.get("metalness") if "metalness" in tex else tex.get("metallic"))

    if isinstance(orm_explicit, np.ndarray):
        orm_u8 = _as_rgb_or_rgba_u8(orm_explicit, force_rgb=True)
        orm_rel = f"textures/{clean}_orm.png"
        orm_abs = _write_png_u8(os.path.join(abs_out, orm_rel), orm_u8)
        written_textures["orm"] = orm_abs
        tex_rel["orm"] = orm_rel
    elif any(x is not None for x in (ao_src, rough_src, metal_src)):
        orm_u8 = export_profiles.pack_orm_channels(
            ao_src, rough_src, metal_src, profile=prof, as_uint8=True
        )
        orm_rel = f"textures/{clean}_orm.png"
        orm_abs = _write_png_u8(os.path.join(abs_out, orm_rel), orm_u8)
        written_textures["orm"] = orm_abs
        tex_rel["orm"] = orm_rel

    # 2. Export GLB (when running inside Blender with Blender MESH objects)
    glb_path: str | None = None
    glb_rel: str | None = None
    arm_names: list[str] = []
    has_blender_meshes = bpy is not None and any(
        getattr(o, "type", None) == "MESH" for o in (effective_lods + effective_cols)
    )

    if export_glb and has_blender_meshes:
        glb_rel = f"{clean}.glb"
        glb_path = os.path.join(abs_out, glb_rel)
        lod_names, col_names, arm_names = _export_godot_glb(
            clean,
            glb_path,
            lod_groups,
            level_names,
            effective_cols,
            armature_objs=armature_objs,
            source_unit_scale=source_unit_scale,
        )
    else:
        lod_names = [n for lvl in sorted(level_names.keys()) for n in level_names[lvl]]
        is_single_col = len(effective_cols) == 1
        col_names = [
            export_profiles.format_collision_name(clean, i, prof, single=is_single_col)
            for i in range(len(effective_cols))
        ]
        if export_glb:
            glb_rel = f"{clean}.glb"

    # 3. Write <name>.tres (StandardMaterial3D) & <name>.tscn (PackedScene)
    tres_rel = f"{clean}.tres"
    tres_path = os.path.join(abs_out, tres_rel)
    tres_text = generate_godot_tres(
        clean,
        albedo_path=tex_rel.get("albedo"),
        orm_path=tex_rel.get("orm"),
        normal_path=tex_rel.get("normal"),
        roughness=1.0 if "orm" in tex_rel else float(rough_src if isinstance(rough_src, float) else 0.5),
        metallic=1.0 if "orm" in tex_rel else float(metal_src if isinstance(metal_src, float) else 0.0),
    )
    with open(tres_path, "w", encoding="utf-8") as f:
        f.write(tres_text)

    tscn_rel = f"{clean}.tscn"
    tscn_path = os.path.join(abs_out, tscn_rel)
    tscn_text = generate_godot_tscn(
        clean,
        glb_rel_path=glb_rel if (glb_path and os.path.isfile(glb_path)) else glb_rel,
        material_rel_path=tres_rel,
        lod_names=lod_names,
        lod_ranges=lod_ranges,
        collision_names=col_names,
    )
    with open(tscn_path, "w", encoding="utf-8") as f:
        f.write(tscn_text)

    godot_check = check_godot_cli(tscn_path, abs_out) if run_godot_check else {
        "available": bool(shutil.which("godot4") or shutil.which("godot")),
        "checked": False,
    }

    return {
        "engine": "godot4",
        "profile": prof.to_dict(),
        "name": clean,
        "out_dir": abs_out,
        "glb_path": glb_path,
        "tscn_path": tscn_path,
        "tres_path": tres_path,
        "textures": written_textures,
        "lod_names": lod_names,
        "lod_levels": {f"LOD{lvl}": level_names[lvl] for lvl in sorted(level_names.keys())},
        "is_multipart": bool(is_multipart),
        "collision_names": col_names,
        "armature_names": arm_names,
        "is_rigged": bool(arm_names),
        "normal_y": prof.normal_y,
        "orm_packing": dict(prof.orm_packing or {}),
        "scale_factor": _scale_factor_to_profile(source_unit_scale, prof),
        "godot_check": godot_check,
        "ok": True,
    }
