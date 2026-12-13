"""Unreal Engine 5 scene & asset emitter for Parallax (Phase 7.3a).

Consumes ``kit/core/export_profiles.py`` (``unreal5`` profile):
  - Physical scale: centimeters (10 mm/unit; 100x meters), ``+Z`` up, ``+X`` forward
  - Normals: DirectX ``-Y`` tangent space (green channel flipped via ``swizzle_normal_y``)
  - ORM channel packing: RGB (``R=AO, G=Roughness, B=Metalness``)
  - Collision naming: ``UCX_<Name>_01..N`` (1-based two-digit zero-padded)
  - LOD naming: ``<Name>_LOD0..3``

Outputs:
  - ``<name>.fbx`` (centimeter-scaled FBX when inside Blender with ``export_fbx=True``)
  - Optional ``<name>.glb`` (when ``export_glb=True``)
  - ``textures/<name>_albedo.png``, ``textures/<name>_orm.png``, ``textures/<name>_normal_dx.png``
  - ``<name>_ue5_manifest.json`` (import, LOD, collision, and material graph contract)
  - ``<name>_import_ue5.py`` (valid Unreal Editor Python API import script)
"""

from __future__ import annotations

import json
import os
import struct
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
from godot_emit import (  # noqa: E402
    _apply_non_armature_modifiers,
    _collect_linked_armatures,
    _duplicate_armature_scaled,
    _find_mesh_armature,
    _group_lod_objects,
    _normalize_skin_weights,
    _parse_lod_level,
    _prepare_export_material_copy,
    _restore_stashed_names,
    _stash_conflicting_names,
)

try:
    import bpy  # type: ignore
    from mathutils import Matrix  # type: ignore
except ImportError:  # pragma: no cover - pure Python mode
    bpy = None
    Matrix = None


DEFAULT_UE5_LOD_SCREEN_SIZES: tuple[float, ...] = (1.0, 0.5, 0.25, 0.1)


# ---------------------------------------------------------------------------
# Pure-Python PNG I/O & Texture Helpers (zero PIL/GPU dependency)
# ---------------------------------------------------------------------------

def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _write_png_u8(path: str, img: np.ndarray) -> str:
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
    filtered = np.concatenate([np.zeros((h, 1), dtype=np.uint8), np.ascontiguousarray(raw_rows)], axis=1)
    compressed = zlib.compress(filtered.tobytes(), level=6)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", compressed) + _png_chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(payload)
    return os.path.abspath(path)


def _read_png_u8(path: str) -> np.ndarray:
    try:
        from PIL import Image  # type: ignore  # noqa: PLC0415

        with Image.open(path) as im:
            return np.asarray(im)
    except Exception:
        pass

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


# ---------------------------------------------------------------------------
# Pure-Python UE5 Manifest & Unreal Editor Python Import Script Generators
# ---------------------------------------------------------------------------

def generate_ue5_manifest(
    name: str,
    *,
    mesh_file: str | None = None,
    glb_file: str | None = None,
    textures: dict[str, str] | None = None,
    lod_names: list[str] | None = None,
    collision_names: list[str] | None = None,
    scale_factor: float = 100.0,
    content_path: str | None = None,
    is_skeletal: bool = False,
    armature_names: list[str] | None = None,
    bone_count: int = 0,
) -> dict[str, Any]:
    """Generate a clean JSON-serializable Unreal Engine 5 import & material manifest."""
    prof = export_profiles.get_profile("unreal5")
    clean = _clean_name(name)
    lods = list(lod_names) if lod_names else [export_profiles.format_lod_name(clean, 0, prof)]
    cols = list(collision_names) if collision_names else []
    tex = dict(textures or {})
    ue_content = content_path or f"/Game/Parallax/{clean}"

    lod_entries = []
    distinct_levels: set[int] = set()
    for idx, lname in enumerate(lods):
        lvl = _parse_lod_level(lname, default=idx)
        distinct_levels.add(lvl)
        ss = (
            DEFAULT_UE5_LOD_SCREEN_SIZES[lvl]
            if lvl < len(DEFAULT_UE5_LOD_SCREEN_SIZES)
            else round(0.1 / (2 ** (lvl - 3)), 4)
        )
        lod_entries.append({"index": lvl, "mesh_name": lname, "screen_size": float(ss)})

    tex_specs: dict[str, dict[str, Any]] = {}
    if "albedo" in tex:
        tex_specs["albedo"] = {
            "file": tex["albedo"],
            "srgb": True,
            "compression": "TC_Default",
            "material_input": "BaseColor",
        }
    if "orm" in tex:
        tex_specs["orm"] = {
            "file": tex["orm"],
            "srgb": False,
            "compression": "TC_Masks",
            "channels": {"R": "AmbientOcclusion", "G": "Roughness", "B": "Metallic"},
        }
    if "normal" in tex:
        tex_specs["normal"] = {
            "file": tex["normal"],
            "srgb": False,
            "compression": "TC_Normalmap",
            "normal_y": "-Y",
            "flip_green_channel": False,
            "material_input": "Normal",
        }

    return {
        "schema_version": 1,
        "engine": "unreal5",
        "asset_name": clean,
        "content_path": ue_content,
        "units": {
            "unit_scale": prof.unit_scale,
            "mm_per_unit": prof.mm_per_unit,
            "up_axis": prof.up_axis,
            "forward_axis": prof.forward_axis,
            "scale_factor_applied": float(scale_factor),
        },
        "mesh": {
            "fbx_file": mesh_file,
            "glb_file": glb_file,
            "import_settings": {
                "import_mesh": True,
                "import_as_skeletal": bool(is_skeletal),
                "combine_meshes": False,
                "import_mesh_lods": len(distinct_levels) > 1,
                "auto_generate_collision": False,
                "one_convex_hull_per_ucx": True,
                "normal_import_method": "FBXNIM_IMPORT_NORMALS_AND_TANGENTS",
            },
            "skeleton": {
                "is_skeletal": bool(is_skeletal),
                "armatures": list(armature_names or []),
                "bone_count": int(bone_count),
            },
            "lods": lod_entries,
        },
        "collision": {
            "prefix": prof.collision_prefix,
            "hulls": cols,
            "hull_count": len(cols),
        },
        "material": {
            "name": f"M_{clean}",
            "model": prof.material_model,
            "normal_convention": "DirectX (-Y)",
            "orm_packing": dict(prof.orm_packing or {}),
            "textures": tex_specs,
        },
    }


def generate_ue5_import_script(
    name: str,
    manifest_filename: str,
    *,
    content_path: str | None = None,
) -> str:
    """Generate a self-contained Unreal Engine 5 Editor Python import script."""
    clean = _clean_name(name)
    ue_content = content_path or f"/Game/Parallax/{clean}"
    return f'''"""Auto-generated Unreal Engine 5 import script for Parallax asset '{clean}'.

Run inside Unreal Engine 5 Editor Python console or via:
    UnrealEditor-Cmd.exe <Project.uproject> -ExecutePythonScript="{clean}_import_ue5.py"
"""

import json
import os


def import_parallax_asset(manifest_path=None):
    import unreal  # type: ignore

    here = os.path.dirname(os.path.abspath(__file__))
    mpath = manifest_path or os.path.join(here, {manifest_filename!r})
    with open(mpath, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    asset_name = manifest["asset_name"]
    dest_path = manifest.get("content_path", {ue_content!r})
    asset_tools = unreal.AssetToolsHelpers.get_asset_tools()
    tasks = []

    # 1. StaticMesh / SkeletalMesh FBX import (centimeter scale, UCX_ hulls, LOD0..N)
    mesh_cfg = manifest.get("mesh", {{}})
    imp_cfg = mesh_cfg.get("import_settings", {{}})
    is_skeletal = bool(imp_cfg.get("import_as_skeletal", False))
    fbx_rel = mesh_cfg.get("fbx_file")
    if fbx_rel:
        fbx_abs = os.path.join(here, fbx_rel)
        mesh_task = unreal.AssetImportTask()
        mesh_task.filename = fbx_abs
        mesh_task.destination_path = dest_path
        mesh_task.destination_name = f"SK_{{asset_name}}" if is_skeletal else f"SM_{{asset_name}}"
        mesh_task.replace_existing = True
        mesh_task.automated = True
        mesh_task.save = True

        opts = unreal.FbxImportUI()
        opts.import_mesh = True
        opts.import_textures = False
        opts.import_materials = False
        opts.import_as_skeletal = is_skeletal
        if is_skeletal and hasattr(unreal, "FBXImportType"):
            opts.mesh_type_to_import = unreal.FBXImportType.FBXIT_SKELETAL_MESH
        sm_data = opts.static_mesh_import_data
        sm_data.combine_meshes = False
        sm_data.auto_generate_collision = False
        sm_data.one_convex_hull_per_ucx = True
        sm_data.import_mesh_lo_ds = bool(imp_cfg.get("import_mesh_lods", False))
        sm_data.normal_import_method = unreal.FBXNormalImportMethod.FBXNIM_IMPORT_NORMALS_AND_TANGENTS
        mesh_task.options = opts
        tasks.append(mesh_task)

    # 2. PBR Textures (Albedo sRGB, DirectX -Y Normal, ORM RGB Masks)
    tex_specs = manifest.get("material", {{}}).get("textures", {{}})
    imported_tex_paths = {{}}
    for key, spec in tex_specs.items():
        rel = spec.get("file")
        if not rel:
            continue
        t_task = unreal.AssetImportTask()
        t_task.filename = os.path.join(here, rel)
        t_task.destination_path = f"{{dest_path}}/Textures"
        t_task.destination_name = f"T_{{asset_name}}_{{key}}"
        t_task.replace_existing = True
        t_task.automated = True
        t_task.save = True
        tasks.append(t_task)
        imported_tex_paths[key] = f"{{dest_path}}/Textures/T_{{asset_name}}_{{key}}"

    if tasks:
        asset_tools.import_asset_tasks(tasks)

    # 3. Configure texture compression & sRGB flags
    for key, obj_path in imported_tex_paths.items():
        tex_obj = unreal.EditorAssetLibrary.load_asset(obj_path)
        if tex_obj is None:
            continue
        spec = tex_specs[key]
        tex_obj.set_editor_property("srgb", bool(spec.get("srgb", False)))
        comp_name = spec.get("compression", "TC_Default")
        if hasattr(unreal.TextureCompressionSettings, comp_name):
            tex_obj.set_editor_property(
                "compression_settings",
                getattr(unreal.TextureCompressionSettings, comp_name),
            )
        if key == "normal":
            # Normal map already swizzled to DirectX (-Y) by Parallax export_profiles
            tex_obj.set_editor_property("flip_green_channel", False)
        unreal.EditorAssetLibrary.save_loaded_asset(tex_obj)

    # 4. Build Material M_<Asset> wiring BaseColor, DirectX Normal, and ORM (R=AO, G=Rough, B=Metal)
    mat_name = manifest.get("material", {{}}).get("name", f"M_{{asset_name}}")
    mat_factory = unreal.MaterialFactoryNew()
    mat = asset_tools.create_asset(mat_name, dest_path, unreal.Material, mat_factory)
    if mat is not None:
        mel = unreal.MaterialEditingLibrary
        if "albedo" in imported_tex_paths:
            node = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSample, -420, -200)
            node.texture = unreal.EditorAssetLibrary.load_asset(imported_tex_paths["albedo"])
            mel.connect_material_property(node, "RGB", unreal.MaterialProperty.MP_BASE_COLOR)
        if "orm" in imported_tex_paths:
            node = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSample, -420, 40)
            node.texture = unreal.EditorAssetLibrary.load_asset(imported_tex_paths["orm"])
            node.sampler_type = unreal.MaterialSamplerType.SAMPLERTYPE_MASKS
            mel.connect_material_property(node, "R", unreal.MaterialProperty.MP_AMBIENT_OCCLUSION)
            mel.connect_material_property(node, "G", unreal.MaterialProperty.MP_ROUGHNESS)
            mel.connect_material_property(node, "B", unreal.MaterialProperty.MP_METALLIC)
        if "normal" in imported_tex_paths:
            node = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSample, -420, 280)
            node.texture = unreal.EditorAssetLibrary.load_asset(imported_tex_paths["normal"])
            node.sampler_type = unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL
            mel.connect_material_property(node, "RGB", unreal.MaterialProperty.MP_NORMAL)
        mel.recompile_material(mat)
        unreal.EditorAssetLibrary.save_loaded_asset(mat)

    return {{"asset_name": asset_name, "destination": dest_path, "textures": imported_tex_paths}}


if __name__ == "__main__":
    import_parallax_asset()
'''


# ---------------------------------------------------------------------------
# Blender Centimeter-Scaled FBX / GLB Exporter Helper
# ---------------------------------------------------------------------------

def _export_ue5_meshes(
    clean_name: str,
    fbx_path: str | None,
    glb_path: str | None,
    lod_groups: dict[int, list[Any]],
    level_names: dict[int, list[str]],
    collision_objs: list[Any],
    *,
    armature_objs: list[Any] | None = None,
    source_unit_scale: str = "meters",
) -> tuple[list[str], list[str], list[str], int, float]:
    """Export centimeter-scaled LOD0..N, linked Armatures, and ``UCX_<Name>_01..N`` meshes from Blender."""
    if bpy is None:
        raise RuntimeError("_export_ue5_meshes requires Blender bpy")

    scale = _scale_factor_to_profile(source_unit_scale, "unreal5")
    scale_mat = Matrix.Scale(scale, 4)

    all_lod_meshes = [o for objs in lod_groups.values() for o in objs if getattr(o, "type", None) == "MESH"]
    linked_arms = _collect_linked_armatures(all_lod_meshes, extra_armatures=armature_objs)

    prev_sel = list(bpy.context.selected_objects)
    prev_act = bpy.context.view_layer.objects.active
    tmp_col = bpy.data.collections.new(f"_parallax_ue5_export_{clean_name}")
    bpy.context.scene.collection.children.link(tmp_col)
    created_objs: list[Any] = []
    created_meshes: list[Any] = []
    created_arm_datas: list[Any] = []
    created_mats: list[Any] = []

    lod_names: list[str] = []
    col_names: list[str] = []
    arm_names: list[str] = []
    bone_count = 0
    arm_map: dict[int, Any] = {}
    arm_bone_names: dict[int, set[str]] = {}
    mat_cache: dict[int, Any] = {}
    stashed_objs: list[tuple[Any, str]] = []
    stashed_meshes: list[tuple[Any, str]] = []

    try:
        planned_names = [n for lvl in sorted(level_names.keys()) for n in level_names[lvl]]
        planned_names.extend(
            export_profiles.format_collision_name(clean_name, idx, "unreal5")
            for idx in range(len(collision_objs))
        )
        stashed_objs, stashed_meshes = _stash_conflicting_names(planned_names)

        for src_arm in linked_arms:
            dup_arm, dup_arm_data = _duplicate_armature_scaled(src_arm, scale_mat, tmp_col)
            created_objs.append(dup_arm)
            created_arm_datas.append(dup_arm_data)
            arm_map[id(src_arm)] = dup_arm
            bnames = {b.name for b in dup_arm_data.bones}
            arm_bone_names[id(src_arm)] = bnames
            bone_count += len(bnames)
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
                for slot_i in range(len(dup_me.materials)):
                    src_m = dup_me.materials[slot_i]
                    if src_m is not None:
                        if id(src_m) not in mat_cache:
                            dm = _prepare_export_material_copy(src_m, for_fbx=True)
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

                _apply_non_armature_modifiers(dup)
                # Bake centimeter world transform into mesh vertices for clean UE5 unit scale
                dup_me.transform(scale_mat @ src.matrix_world)
                dup.matrix_world = Matrix.Identity(4)

                src_arm = _find_mesh_armature(src)
                if src_arm is not None and id(src_arm) in arm_map:
                    dup_arm = arm_map[id(src_arm)]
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

                created_objs.append(dup)
                created_meshes.append(dup_me)
                lod_names.append(target_name)

        for idx, src in enumerate(collision_objs):
            if src is None or getattr(src, "type", None) != "MESH":
                continue
            target_name = export_profiles.format_collision_name(clean_name, idx, "unreal5")
            dup_me = src.data.copy()
            dup_me.name = target_name
            dup = src.copy()
            dup.data = dup_me
            dup.name = target_name
            dup.parent = None
            dup_me.transform(scale_mat @ src.matrix_world)
            dup.matrix_world = Matrix.Identity(4)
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
            if fbx_path:
                os.makedirs(os.path.dirname(os.path.abspath(fbx_path)), exist_ok=True)
                bpy.ops.export_scene.fbx(
                    filepath=os.path.abspath(fbx_path),
                    use_selection=True,
                    object_types={"ARMATURE", "MESH"} if arm_names else {"MESH"},
                    global_scale=1.0,
                    apply_unit_scale=False,
                    apply_scale_options="FBX_SCALE_NONE",
                    axis_forward="X",
                    axis_up="Z",
                    mesh_smooth_type="FACE",
                    use_mesh_modifiers=True,
                    use_armature_deform_only=False,
                    add_leaf_bones=False,
                    bake_anim=False,
                    use_custom_props=True,
                )
            if glb_path:
                os.makedirs(os.path.dirname(os.path.abspath(glb_path)), exist_ok=True)
                glb_kw: dict[str, Any] = {
                    "filepath": os.path.abspath(glb_path),
                    "export_format": "GLB",
                    "use_selection": True,
                    "export_yup": True,
                    "export_apply": False,
                    "export_normals": True,
                }
                if arm_names:
                    glb_kw["export_skins"] = True
                    glb_kw["export_def_bones"] = False
                bpy.ops.export_scene.gltf(**glb_kw)
        return lod_names, col_names, arm_names, bone_count, scale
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

def emit_unreal5_asset(
    name: str,
    mesh_objs: Any,
    out_dir: str,
    textures: dict[str, Any] | None = None,
    lod_objs: Any = None,
    collision_objs: list[Any] | None = None,
    export_fbx: bool = True,
    *,
    armature_objs: list[Any] | None = None,
    export_glb: bool = False,
    source_unit_scale: str = "meters",
    source_normal_y: str = "+Y",
    content_path: str | None = None,
) -> dict[str, Any]:
    """Emit a complete Unreal Engine 5 asset bundle (cm FBX, DX normal, ORM, manifest, import script)."""
    prof = export_profiles.get_profile("unreal5")
    clean = _clean_name(name)
    abs_out = os.path.abspath(out_dir)
    tex_dir = os.path.join(abs_out, "textures")
    os.makedirs(tex_dir, exist_ok=True)

    if mesh_objs is None:
        base_objs: list[Any] = []
    elif isinstance(mesh_objs, (list, tuple)):
        base_objs = list(mesh_objs)
    else:
        base_objs = [mesh_objs]

    lod_groups, level_names, is_multipart = _group_lod_objects(clean, base_objs, lod_objs, prof)
    effective_lods = [o for lvl in sorted(lod_groups.keys()) for o in lod_groups[lvl]]
    effective_cols = list(collision_objs) if collision_objs is not None else []

    # 1. Export textures: Albedo, DirectX -Y Normal (green-swizzled), ORM (R=AO G=Rough B=Metal)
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
        # Swizzle OpenGL (+Y) tangent normal map to DirectX (-Y) for Unreal Engine 5
        normal_dx = export_profiles.swizzle_normal_y(
            _as_rgb_or_rgba_u8(normal_src, force_rgb=True),
            from_y=source_normal_y,
            to_y=prof.normal_y,
        )
        normal_rel = f"textures/{clean}_normal_dx.png"
        normal_abs = _write_png_u8(os.path.join(abs_out, normal_rel), normal_dx)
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

    # 2. Export centimeter-scaled FBX / GLB (when running inside Blender)
    scale_factor = _scale_factor_to_profile(source_unit_scale, prof)
    fbx_rel = f"{clean}.fbx" if export_fbx else None
    glb_rel = f"{clean}.glb" if export_glb else None
    fbx_path: str | None = None
    glb_path: str | None = None
    arm_names: list[str] = []
    bone_count = 0

    has_blender_meshes = bpy is not None and any(
        getattr(o, "type", None) == "MESH" for o in (effective_lods + effective_cols)
    )
    if (export_fbx or export_glb) and has_blender_meshes:
        fbx_target = os.path.join(abs_out, fbx_rel) if fbx_rel else None
        glb_target = os.path.join(abs_out, glb_rel) if glb_rel else None
        lod_names, col_names, arm_names, bone_count, scale_factor = _export_ue5_meshes(
            clean,
            fbx_target,
            glb_target,
            lod_groups,
            level_names,
            effective_cols,
            armature_objs=armature_objs,
            source_unit_scale=source_unit_scale,
        )
        if fbx_target and os.path.isfile(fbx_target):
            fbx_path = fbx_target
        if glb_target and os.path.isfile(glb_target):
            glb_path = glb_target
    else:
        lod_names = [n for lvl in sorted(level_names.keys()) for n in level_names[lvl]]
        col_names = [export_profiles.format_collision_name(clean, i, prof) for i in range(len(effective_cols))]
        if armature_objs:
            arm_names = [getattr(a, "name", str(a)) for a in armature_objs]

    is_skeletal = bool(arm_names)

    # 3. Write <name>_ue5_manifest.json and <name>_import_ue5.py
    manifest_rel = f"{clean}_ue5_manifest.json"
    manifest_path = os.path.join(abs_out, manifest_rel)
    manifest = generate_ue5_manifest(
        clean,
        mesh_file=fbx_rel,
        glb_file=glb_rel,
        textures=tex_rel,
        lod_names=lod_names,
        collision_names=col_names,
        scale_factor=scale_factor,
        content_path=content_path,
        is_skeletal=is_skeletal,
        armature_names=arm_names,
        bone_count=bone_count,
    )
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    script_rel = f"{clean}_import_ue5.py"
    script_path = os.path.join(abs_out, script_rel)
    script_text = generate_ue5_import_script(clean, manifest_rel, content_path=content_path)
    with open(script_path, "w", encoding="utf-8") as f:
        f.write(script_text)

    return {
        "engine": "unreal5",
        "profile": prof.to_dict(),
        "name": clean,
        "out_dir": abs_out,
        "fbx_path": fbx_path,
        "glb_path": glb_path,
        "manifest_path": manifest_path,
        "import_script_path": script_path,
        "manifest": manifest,
        "textures": written_textures,
        "lod_names": lod_names,
        "lod_levels": {f"LOD{lvl}": level_names[lvl] for lvl in sorted(level_names.keys())},
        "is_multipart": bool(is_multipart),
        "collision_names": col_names,
        "armature_names": arm_names,
        "bone_count": int(bone_count),
        "is_rigged": bool(is_skeletal),
        "import_as_skeletal": bool(is_skeletal),
        "normal_y": prof.normal_y,
        "orm_packing": dict(prof.orm_packing or {}),
        "scale_factor": scale_factor,
        "ok": True,
    }
