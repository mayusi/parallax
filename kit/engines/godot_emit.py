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
    root = resource_root.rstrip("/")
    return f"{root}/{norm}"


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

    # LOD MeshInstance3D hierarchy
    for i, lod_name in enumerate(lods):
        if i < len(ranges):
            r_begin, r_end = ranges[i]
        else:
            prev_end = ranges[-1][1] if ranges else 15.0
            r_begin = prev_end * (2.0 ** (i - len(ranges)))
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
    lod_objs: list[Any],
    collision_objs: list[Any],
    *,
    source_unit_scale: str = "meters",
) -> tuple[list[str], list[str]]:
    """Export LOD0..N and ``-col`` collision hulls to a meters-scaled ``.glb``."""
    if bpy is None:
        raise RuntimeError("_export_godot_glb requires Blender bpy")

    scale = _scale_factor_to_profile(source_unit_scale, "godot4")
    scale_mat = Matrix.Scale(scale, 4)

    prev_sel = list(bpy.context.selected_objects)
    prev_act = bpy.context.view_layer.objects.active
    tmp_col = bpy.data.collections.new(f"_parallax_godot_export_{clean_name}")
    bpy.context.scene.collection.children.link(tmp_col)
    created_objs: list[Any] = []
    created_meshes: list[Any] = []

    lod_names: list[str] = []
    col_names: list[str] = []
    try:
        bpy.ops.object.select_all(action="DESELECT")

        for idx, src in enumerate(lod_objs):
            if src is None or getattr(src, "type", None) != "MESH":
                continue
            target_name = export_profiles.format_lod_name(clean_name, idx, "godot4")
            dup_me = src.data.copy()
            dup_me.name = target_name
            dup = src.copy()
            dup.data = dup_me
            dup.name = target_name
            dup.matrix_world = scale_mat @ src.matrix_world
            tmp_col.objects.link(dup)
            dup.hide_viewport = False
            dup.hide_set(False)
            dup.select_set(True)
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
            dup.matrix_world = scale_mat @ src.matrix_world
            tmp_col.objects.link(dup)
            dup.hide_viewport = False
            dup.hide_set(False)
            dup.select_set(True)
            created_objs.append(dup)
            created_meshes.append(dup_me)
            col_names.append(target_name)

        if created_objs:
            bpy.context.view_layer.objects.active = created_objs[0]
            bpy.context.view_layer.update()
            os.makedirs(os.path.dirname(os.path.abspath(glb_path)), exist_ok=True)
            bpy.ops.export_scene.gltf(
                filepath=os.path.abspath(glb_path),
                export_format="GLB",
                use_selection=True,
                export_yup=True,
                export_apply=True,
            )
        return lod_names, col_names
    finally:
        for obj in created_objs:
            bpy.data.objects.remove(obj, do_unlink=True)
        for me in created_meshes:
            bpy.data.meshes.remove(me)
        bpy.data.collections.remove(tmp_col)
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
    lod_objs: list[Any] | None = None,
    collision_objs: list[Any] | None = None,
    export_glb: bool = True,
    *,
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

    effective_lods = list(lod_objs) if lod_objs is not None else list(base_objs)
    if not effective_lods:
        effective_lods = [export_profiles.format_lod_name(clean, 0, prof)]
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
    has_blender_meshes = bpy is not None and any(
        getattr(o, "type", None) == "MESH" for o in (effective_lods + effective_cols)
    )

    if export_glb and has_blender_meshes:
        glb_rel = f"{clean}.glb"
        glb_path = os.path.join(abs_out, glb_rel)
        lod_names, col_names = _export_godot_glb(
            clean,
            glb_path,
            effective_lods,
            effective_cols,
            source_unit_scale=source_unit_scale,
        )
    else:
        lod_names = [export_profiles.format_lod_name(clean, i, prof) for i in range(len(effective_lods))]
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
        "collision_names": col_names,
        "normal_y": prof.normal_y,
        "orm_packing": dict(prof.orm_packing or {}),
        "scale_factor": _scale_factor_to_profile(source_unit_scale, prof),
        "godot_check": godot_check,
        "ok": True,
    }
