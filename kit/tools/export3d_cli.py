"""export3d_cli.py — CLI runner for `lune run kit export3d` (v6.0).

Unified multi-engine 3D export front door targeting Roblox Studio, Godot 4,
Unreal Engine 5, Unity, or all engines simultaneously:
  ``export3d <file.blend> --name <Asset> --engine roblox|godot4|unreal5|unity|all
             [--lods] [--collision] [--pbr-parity] [--unit-scale auto|meters|studs|cm] [--out <dir>]``

Delegates to:
  - ``kit/blender/lod_chain.py`` (``--lods`` — keeps LOD0 intact + groups LOD1..3 per part)
  - ``kit/blender/collision_build.py`` (``--collision``)
  - ``kit/blender/game_fidelity.py`` (``--pbr-parity`` — real re-import round-trip verification!)
  - ``kit/engines`` (``emit_asset`` covering Roblox, Godot 4, Unreal 5, Unity)
  - ``kit/core/export_profiles.py``

Emits Parallax's JSON contract (``{"schema": 1, "status": "pass"|"fail", "summary": ..., "next_action": ...}``).
Runs 100% locally on Tier 0-1 CPU PCs with zero mandatory GPU or cloud dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
KIT_DIR = os.path.join(REPO, "kit")
BLENDER_DIR = os.path.join(KIT_DIR, "blender")
CORE_DIR = os.path.join(KIT_DIR, "core")
ENGINES_DIR = os.path.join(KIT_DIR, "engines")

for _p in (KIT_DIR, BLENDER_DIR, CORE_DIR, ENGINES_DIR, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

VALID_ENGINES = ("roblox", "godot4", "unreal5", "unity", "all")
_LOD_NONZERO_RE = re.compile(r"_LOD([1-9]\d*)(?:\.\d+)?$", re.IGNORECASE)
_COL_SUFFIX_RE = re.compile(r"(?:-col|_Col(?:_\d+)?)(?:\.\d+)?$")

PARITY_SSIM_MIN = 0.94
PARITY_DE95_MAX = 6.0
PARITY_DE95_TONEMAPPED_MAX = 5.5


def tonemap_reinhard_agx(
    img: np.ndarray,
    *,
    knee: float = 0.22,
    shoulder: float = 4.0,
) -> np.ndarray:
    """Apply C1 Reinhard/AgX-clamped highlight compression in linear space, returning sRGB float32 [0, 1].

    Preserves diffuse shadows and midtones (linear <= ``knee``) 1:1 so genuine albedo or roughness
    regressions still fail cleanly, while softly compressing bright specular highlight glints
    (linear > ``knee``) the way AgX/Reinhard tone mapping renders them in real game engines.
    """
    arr = np.asarray(img)
    if arr.ndim == 2:
        arr = np.repeat(arr[..., None], 3, axis=2)
    if arr.ndim != 3 or arr.shape[2] not in (3, 4):
        raise ValueError(f"Expected (H, W), (H, W, 3), or (H, W, 4) image, got {arr.shape}")
    if np.issubdtype(arr.dtype, np.integer):
        f = arr.astype(np.float32) / float(np.iinfo(arr.dtype).max)
    else:
        f = arr.astype(np.float32)
        if f.size and float(np.nanmax(f)) > 1.001:
            f = f / 255.0
    f = np.clip(np.nan_to_num(f, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)

    srgb = f[..., :3].astype(np.float64)
    lin = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)

    k = float(max(0.0, min(0.95, knee)))
    s = float(max(0.0, shoulder))
    over = np.maximum(lin - k, 0.0)
    # C1-continuous Reinhard shoulder on bright specular highlights (> knee)
    lin_tm = np.where(lin <= k, lin, k + over / (1.0 + s * over))

    # Subtle AgX-style highlight desaturation toward neutral white on extreme peaks
    luma = 0.2126 * lin_tm[..., 0:1] + 0.7152 * lin_tm[..., 1:2] + 0.0722 * lin_tm[..., 2:3]
    hi_blend = np.clip((lin.max(axis=-1, keepdims=True) - 0.55) / 0.45, 0.0, 1.0) * 0.25
    lin_tm = lin_tm * (1.0 - hi_blend) + luma * hi_blend
    lin_tm = np.clip(lin_tm, 0.0, 1.0)

    out_srgb = np.where(
        lin_tm <= 0.0031308,
        lin_tm * 12.92,
        1.055 * (np.maximum(lin_tm, 0.0) ** (1.0 / 2.4)) - 0.055,
    )
    out_srgb = np.clip(out_srgb, 0.0, 1.0).astype(np.float32)
    if f.shape[2] == 4:
        return np.concatenate([out_srgb, f[..., 3:4].astype(np.float32)], axis=-1)
    return out_srgb


def evaluate_specular_aware_parity(
    img_a: np.ndarray,
    img_b: np.ndarray,
    *,
    mask: np.ndarray | None = None,
    ssim_min: float = PARITY_SSIM_MIN,
    de95_max: float = PARITY_DE95_MAX,
    de95_tonemapped_max: float = PARITY_DE95_TONEMAPPED_MAX,
) -> dict[str, Any]:
    """Compute SSIM + BOTH raw DE95 and Reinhard/AgX tone-mapped DE95_tonemapped.

    Passes when ``SSIM >= 0.94`` and (``DE95 <= 6.0`` OR ``DE95_tonemapped <= 5.5``),
    preventing tiny live Bevel specular glints from false-failing a high-SSIM export
    while preserving strict rejection of diffuse albedo/roughness/geometry mismatches.
    """
    import game_fidelity  # noqa: PLC0415

    ssim_val = round(float(game_fidelity.compute_ssim(img_a, img_b, mask=mask)), 5)
    de_raw = game_fidelity.compute_delta_e(img_a, img_b, mask=mask)
    tm_a = tonemap_reinhard_agx(img_a)
    tm_b = tonemap_reinhard_agx(img_b)
    de_tm = game_fidelity.compute_delta_e(tm_a, tm_b, mask=mask)

    pixels = int(de_raw.get("pixels") or 0)
    de95_raw = de_raw.get("p95")
    de95_tm = de_tm.get("p95")

    ssim_bar = float(ssim_min)
    raw_bar = float(de95_max)
    tm_bar = float(de95_tonemapped_max)

    pass_raw = bool(pixels > 0 and ssim_val >= ssim_bar and de95_raw is not None and float(de95_raw) <= raw_bar)
    pass_tm = bool(pixels > 0 and ssim_val >= ssim_bar and de95_tm is not None and float(de95_tm) <= tm_bar)
    passed = bool(pass_raw or pass_tm)

    return {
        "ssim": ssim_val,
        "DE95": None if de95_raw is None else round(float(de95_raw), 4),
        "DE95_tonemapped": None if de95_tm is None else round(float(de95_tm), 4),
        "delta_e_p95": None if de95_raw is None else round(float(de95_raw), 4),
        "delta_e_p95_tonemapped": None if de95_tm is None else round(float(de95_tm), 4),
        "delta_e_mean": de_raw.get("mean"),
        "delta_e_mean_tonemapped": de_tm.get("mean"),
        "pixels": pixels,
        "pass_raw": pass_raw,
        "pass_tonemapped": pass_tm,
        "specular_glint_rescued": bool((not pass_raw) and pass_tm),
        "pass": passed,
        "limits": {
            "ssim_min": ssim_bar,
            "DE95_max": raw_bar,
            "DE95_tonemapped_max": tm_bar,
        },
    }


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    payload = {
        "schema": 1,
        "status": status,
        "summary": summary,
        "next_action": next_action,
        **extra,
    }
    print(json.dumps(payload, ensure_ascii=True, default=str))
    return 0 if status == "pass" else 1


def _find_blender_exe(explicit: str = "") -> str | None:
    if explicit and os.path.isfile(explicit):
        return explicit
    try:
        from blender_path import find_blender  # noqa: PLC0415

        found = find_blender()
        if found and os.path.isfile(found):
            return found
    except Exception:  # noqa: BLE001
        pass
    for var in ("KIT_BLENDER", "BLENDER"):
        cand = os.environ.get(var, "")
        if cand and os.path.isfile(cand):
            return cand
    return None


def _last_json_line(text: str) -> dict[str, Any] | None:
    for line in reversed((text or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict) and parsed.get("schema") == 1:
                    return parsed
            except json.JSONDecodeError:
                continue
    return None


def _is_lookdev_or_helper_mesh(obj: Any) -> bool:
    name = getattr(obj, "name", "") or ""
    if "Lookdev" in name or "Studio_Floor" in name or name.startswith("_wf_") or name.startswith("__master_"):
        return True
    if obj.get("rbx_lookdev_rig"):
        return True
    return False


def _collect_export_meshes() -> list[Any]:
    import bpy  # noqa: PLC0415

    all_meshes = [
        o
        for o in bpy.data.objects
        if o.type == "MESH" and o.data and len(o.data.polygons) > 0 and not _is_lookdev_or_helper_mesh(o)
    ]
    # Prefer visible/renderable meshes so hidden auxiliary/master collections aren't double-exported
    visible = [o for o in all_meshes if not (o.hide_viewport and o.hide_render)]
    return visible if visible else all_meshes


def _resolve_unit_scale(requested: str) -> str:
    import bpy  # noqa: PLC0415

    raw = str(requested or "auto").strip().lower()
    if raw and raw != "auto":
        return raw
    sc = bpy.context.scene
    us = getattr(sc, "unit_settings", None)
    if us is not None:
        sl = float(getattr(us, "scale_length", 1.0))
        if abs(sl - 0.28) < 0.02:
            return "studs"
        if abs(sl - 0.01) < 0.002:
            return "cm"
    return "meters"


def _material_is_glass(mat: Any) -> bool:
    if mat is None or not mat.use_nodes or not mat.node_tree:
        return False
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return False
    trans = bsdf.inputs.get("Transmission Weight")
    if trans is not None and not trans.is_linked and float(trans.default_value) > 0.15:
        return True
    alpha = bsdf.inputs.get("Alpha")
    if alpha is not None and not alpha.is_linked and float(alpha.default_value) < 0.85:
        return True
    return False


def _material_has_procedural_graph(mat: Any) -> bool:
    if mat is None or not mat.use_nodes or not mat.node_tree:
        return False
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return False
    for sock_name in ("Base Color", "Metallic", "Roughness", "Normal"):
        sock = bsdf.inputs.get(sock_name)
        if sock is None or not sock.is_linked:
            continue
        src_n = sock.links[0].from_node
        if sock_name == "Normal" and src_n.type == "NORMAL_MAP":
            c_in = src_n.inputs.get("Color")
            if c_in and c_in.is_linked and c_in.links[0].from_node.type == "TEX_IMAGE":
                continue
            return True
        if src_n.type != "TEX_IMAGE":
            return True
    return False


def _extract_direct_textures_from_materials(mesh_objs: list[Any]) -> dict[str, np.ndarray]:
    """Extract existing direct TEX_IMAGE maps from Principled BSDF materials if present."""
    from godot_emit import _resolve_texture_source  # noqa: PLC0415

    extracted: dict[str, np.ndarray] = {}
    seen_mats: set[int] = set()
    for o in mesh_objs:
        for mat in (o.data.materials or []):
            if mat is None or id(mat) in seen_mats or not mat.use_nodes or not mat.node_tree:
                continue
            seen_mats.add(id(mat))
            if _material_is_glass(mat):
                continue
            nt = mat.node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is None:
                continue

            def _img_from_socket(sock_name: str, allow_normal_map: bool = False):
                sock = bsdf.inputs.get(sock_name)
                if sock is None or not sock.is_linked:
                    return None
                n = sock.links[0].from_node
                if allow_normal_map and n.type == "NORMAL_MAP":
                    cin = n.inputs.get("Color")
                    n = cin.links[0].from_node if (cin and cin.is_linked) else None
                if n is not None and n.type == "TEX_IMAGE" and n.image is not None and n.image.size[0] > 0:
                    return _resolve_texture_source(n.image)
                return None

            if "albedo" not in extracted:
                arr = _img_from_socket("Base Color")
                if isinstance(arr, np.ndarray):
                    extracted["albedo"] = arr
            if "normal" not in extracted:
                arr = _img_from_socket("Normal", allow_normal_map=True)
                if isinstance(arr, np.ndarray):
                    extracted["normal"] = arr
            if "roughness" not in extracted:
                arr = _img_from_socket("Roughness")
                if isinstance(arr, np.ndarray):
                    extracted["roughness"] = arr[..., 0] if arr.ndim == 3 else arr
            if "metalness" not in extracted:
                arr = _img_from_socket("Metallic")
                if isinstance(arr, np.ndarray):
                    extracted["metalness"] = arr[..., 0] if arr.ndim == 3 else arr
    return extracted


def _build_export_ready_pbr_material(
    base_name: str,
    maps: dict[str, np.ndarray],
    tex_cache_dir: str,
    *,
    uv_layer_name: str | None = None,
) -> tuple[Any, list[Any]]:
    """Create a glTF/FBX-exportable Principled BSDF material backed by baked PNG textures + accurate scalar means."""
    import bpy  # noqa: PLC0415
    from godot_emit import _as_rgb_or_rgba_u8, _clean_name, _write_png_u8  # noqa: PLC0415

    clean = _clean_name(base_name)
    mat = bpy.data.materials.new(f"{clean}_BakedPBR")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out_n = nt.nodes.new("ShaderNodeOutputMaterial")
    out_n.location = (480, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (120, 0)
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])

    uv_node = None
    if uv_layer_name:
        uv_node = nt.nodes.new("ShaderNodeUVMap")
        uv_node.uv_map = uv_layer_name
        uv_node.location = (-680, 0)

    loaded_imgs: list[Any] = []
    os.makedirs(tex_cache_dir, exist_ok=True)

    def _mean_nonblack_u8(arr: np.ndarray, default: float) -> float:
        a = np.asarray(arr, dtype=np.float32)
        if a.size == 0:
            return default
        if a.ndim == 3:
            mask = a.max(axis=-1) > 1.0
            vals = a[mask] if np.any(mask) else a.reshape(-1, a.shape[-1])
            return float(vals.mean()) / 255.0
        mask = a > 1.0
        vals = a[mask] if np.any(mask) else a.ravel()
        return float(vals.mean()) / 255.0

    def _attach_tex(key: str, suffix: str, colorspace: str, loc: tuple[int, int]):
        arr = maps.get(key)
        if not isinstance(arr, np.ndarray) or arr.size == 0:
            return None
        path = _write_png_u8(
            os.path.join(tex_cache_dir, f"{clean}_{suffix}.png"),
            _as_rgb_or_rgba_u8(arr, force_rgb=(key == "normal")),
        )
        img = bpy.data.images.load(path, check_existing=False)
        try:
            img.colorspace_settings.name = colorspace
        except Exception:
            pass
        loaded_imgs.append(img)
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = img
        tn.location = loc
        if uv_node is not None:
            nt.links.new(uv_node.outputs["UV"], tn.inputs["Vector"])
        return tn

    alb = maps.get("albedo")
    if isinstance(alb, np.ndarray) and alb.size > 0:
        alb_rgb = _as_rgb_or_rgba_u8(alb, force_rgb=True).astype(np.float32) / 255.0
        mask = alb_rgb.max(axis=-1) > 0.01
        mean_rgb = alb_rgb[mask].mean(axis=0) if np.any(mask) else alb_rgb.reshape(-1, 3).mean(axis=0)
        # Store linear fallback color for PrincipledBSDFWrapper
        lin = np.where(mean_rgb <= 0.04045, mean_rgb / 12.92, ((mean_rgb + 0.055) / 1.055) ** 2.4)
        bsdf.inputs["Base Color"].default_value = (float(lin[0]), float(lin[1]), float(lin[2]), 1.0)
        tn_a = _attach_tex("albedo", "albedo", "sRGB", (-360, 260))
        if tn_a is not None:
            nt.links.new(tn_a.outputs["Color"], bsdf.inputs["Base Color"])

    rgh = maps.get("roughness")
    if isinstance(rgh, np.ndarray) and rgh.size > 0:
        r_mean = float(np.clip(_mean_nonblack_u8(rgh, 0.45), 0.02, 0.99))
        bsdf.inputs["Roughness"].default_value = r_mean
        mat.roughness = r_mean
        tn_r = _attach_tex("roughness", "roughness", "Non-Color", (-360, 20))
        if tn_r is not None:
            nt.links.new(tn_r.outputs["Color"], bsdf.inputs["Roughness"])

    met = maps.get("metalness")
    if isinstance(met, np.ndarray) and met.size > 0:
        # Compute mean over pixels where albedo is painted so unpainted background 0s don't bias metalness downward
        m_arr = (met[..., 0] if met.ndim == 3 else met).astype(np.float32) / 255.0
        if isinstance(alb, np.ndarray) and alb.shape[:2] == m_arr.shape[:2]:
            pmask = _as_rgb_or_rgba_u8(alb, force_rgb=True).max(axis=-1) > 2
            m_mean = float(m_arr[pmask].mean()) if np.any(pmask) else float(m_arr.mean())
        else:
            m_mean = float(m_arr.mean())
        m_mean = float(np.clip(m_mean, 0.0, 1.0))
        bsdf.inputs["Metallic"].default_value = m_mean
        mat.metallic = m_mean
        tn_m = _attach_tex("metalness", "metalness", "Non-Color", (-360, -220))
        if tn_m is not None:
            nt.links.new(tn_m.outputs["Color"], bsdf.inputs["Metallic"])

    nrm = maps.get("normal")
    if isinstance(nrm, np.ndarray) and nrm.size > 0:
        tn_n = _attach_tex("normal", "normal", "Non-Color", (-460, -460))
        if tn_n is not None:
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nmap.space = "TANGENT"
            if uv_layer_name:
                nmap.uv_map = uv_layer_name
            nmap.location = (-160, -460)
            nt.links.new(tn_n.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    return mat, loaded_imgs


def _prepare_baked_textures_and_export_materials(
    name: str,
    mesh_objs: list[Any],
    lod_objs_flat: list[Any],
    cache_dir: str,
) -> tuple[dict[str, np.ndarray], dict[Any, list[Any]], list[Any], list[Any], dict[str, Any]]:
    """Extract or CPU-Cycles-bake PBR maps for Dual-UV / Smart PBR v3 assets and temporarily assign export-safe materials.

    Returns ``(asset_textures, saved_orig_mats, created_mats, created_imgs, bake_info)``.
    Caller MUST restore ``saved_orig_mats`` and remove ``created_mats`` / ``created_imgs`` after export!
    """
    import roblox_emit  # noqa: PLC0415

    saved_mats: dict[Any, list[Any]] = {}
    created_mats: list[Any] = []
    created_imgs: list[Any] = []
    bake_info: dict[str, Any] = {"mode": "none", "baked_materials": 0}

    all_objs = list(mesh_objs) + [o for o in lod_objs_flat if o not in mesh_objs]
    for o in all_objs:
        if o is not None and getattr(o, "type", None) == "MESH":
            saved_mats[o] = list(o.data.materials)

    # 1. Dual-UV Trim v3 asset (e.g. Airlock Gate): bake UV0 x UV1 into crisp 1024px UV_Ground PBR atlas!
    is_dual, detected_uv, dual_objs = roblox_emit._detect_dual_uv_objects(mesh_objs)
    if is_dual and dual_objs:
        baked = roblox_emit.bake_pbr_maps_cycles(
            dual_objs,
            res=1024,
            uv_layer_name=detected_uv,
            bake_ao=True,
            bake_normal=True,
        )
        if baked:
            export_mat, imgs = _build_export_ready_pbr_material(
                f"{name}_DualUV",
                baked,
                cache_dir,
                uv_layer_name=detected_uv,
            )
            created_mats.append(export_mat)
            created_imgs.extend(imgs)
            # Assign clean baked UV_Ground material to all Dual-UV meshes (and their LODs) for glTF/FBX export
            dual_mat_ids = {
                id(m)
                for o in dual_objs
                for m in (o.data.materials or [])
                if m is not None and not _material_is_glass(m)
            }
            for o in all_objs:
                if o is None or getattr(o, "type", None) != "MESH" or not o.data:
                    continue
                if any(id(m) in dual_mat_ids for m in (o.data.materials or []) if m is not None):
                    if detected_uv and detected_uv in o.data.uv_layers:
                        o.data.materials.clear()
                        o.data.materials.append(export_mat)
            bake_info = {
                "mode": "dual_uv_cycles_bake",
                "uv_layer": detected_uv,
                "res": 1024,
                "baked_materials": 1,
                "maps": sorted(baked.keys()),
            }
            return baked, saved_mats, created_mats, created_imgs, bake_info

    # 2. Procedural Smart PBR v3 materials (e.g. Cine Camera, Armored Bust): bake per-material PBR maps cleanly!
    mat_to_objs: dict[Any, list[Any]] = {}
    for o in mesh_objs:
        for m in (o.data.materials or []):
            if m is not None and not _material_is_glass(m) and _material_has_procedural_graph(m):
                mat_to_objs.setdefault(m, []).append(o)

    if mat_to_objs:
        # Bake a representative 256px PBR map per unique procedural material (fast: ~15ms each on CPU!)
        mat_replacement: dict[int, Any] = {}
        hero_textures: dict[str, np.ndarray] = {}
        hero_tris = -1
        for src_m, m_objs in mat_to_objs.items():
            # Pick largest-tri object carrying this material as the bake proxy
            rep = max(m_objs, key=lambda obj: len(obj.data.polygons))
            rep_tris = sum(max(0, len(p.vertices) - 2) for p in rep.data.polygons)
            b_res = 512 if (len(mat_to_objs) <= 6) else 256
            bmaps = roblox_emit.bake_pbr_maps_cycles(
                [rep],
                res=b_res,
                uv_layer_name=rep.data.uv_layers[0].name if rep.data.uv_layers else None,
                bake_ao=True,
                bake_normal=True,
            )
            if not bmaps:
                continue
            exp_m, imgs = _build_export_ready_pbr_material(src_m.name, bmaps, cache_dir)
            created_mats.append(exp_m)
            created_imgs.extend(imgs)
            mat_replacement[id(src_m)] = exp_m
            if rep_tris > hero_tris:
                hero_tris = rep_tris
                hero_textures = bmaps

        for o in all_objs:
            if o is None or getattr(o, "type", None) != "MESH" or not o.data:
                continue
            for si in range(len(o.data.materials)):
                cur_m = o.data.materials[si]
                if cur_m is not None and id(cur_m) in mat_replacement:
                    o.data.materials[si] = mat_replacement[id(cur_m)]

        bake_info = {
            "mode": "smart_pbr_cycles_bake",
            "baked_materials": len(mat_replacement),
            "maps": sorted(hero_textures.keys()),
        }
        return hero_textures, saved_mats, created_mats, created_imgs, bake_info

    # 3. Direct image textures already present on Principled BSDF materials
    direct = _extract_direct_textures_from_materials(mesh_objs)
    if direct:
        bake_info = {"mode": "direct_image_extract", "baked_materials": 0, "maps": sorted(direct.keys())}
        return direct, saved_mats, created_mats, created_imgs, bake_info

    return {}, saved_mats, created_mats, created_imgs, bake_info


def _restore_materials_after_export(
    saved_mats: dict[Any, list[Any]],
    created_mats: list[Any],
    created_imgs: list[Any],
) -> None:
    import bpy  # noqa: PLC0415

    for o, mlist in saved_mats.items():
        try:
            o.data.materials.clear()
            for m in mlist:
                o.data.materials.append(m)
        except ReferenceError:
            pass
    for dm in created_mats:
        if dm.name in bpy.data.materials:
            bpy.data.materials.remove(dm)
    for im in created_imgs:
        if im.name in bpy.data.images:
            bpy.data.images.remove(im)


def _verify_exported_roundtrip(
    source_mesh_objs: list[Any],
    source_armature_objs: list[Any],
    exports: dict[str, Any],
    source_unit_scale: str,
    parity_dir: str,
) -> dict[str, Any]:
    """Perform REAL round-trip verification by re-importing the exported .glb/.fbx and comparing vs source .blend."""
    import bpy  # noqa: PLC0415
    import game_fidelity  # noqa: PLC0415
    from mathutils import Matrix  # noqa: PLC0415

    # Pick the highest-fidelity exported file to re-import (prefer godot4 GLB, then unity/roblox/unreal5 FBX)
    target_engine = None
    target_file = None
    inv_scale = 1.0
    for eng_k, key_name in (
        ("godot4", "glb_path"),
        ("unity", "fbx_path"),
        ("roblox", "fbx_path"),
        ("unreal5", "fbx_path"),
    ):
        er = exports.get(eng_k)
        if not isinstance(er, dict):
            continue
        fp = er.get(key_name)
        if fp and os.path.isfile(fp):
            target_engine = eng_k
            target_file = fp
            sf = float(er.get("scale_factor") or 1.0)
            inv_scale = (1.0 / sf) if abs(sf) > 1e-8 else 1.0
            break

    if not target_file:
        return {"ok": False, "error": "No exported .glb or .fbx file found to verify"}

    source_tris = sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in source_mesh_objs)
    source_bones = sum(len(a.data.bones) for a in source_armature_objs if a.data)

    before_objs = set(bpy.data.objects)
    before_meshes = set(bpy.data.meshes)
    before_arms = set(bpy.data.armatures)
    before_mats = set(bpy.data.materials)
    before_imgs = set(bpy.data.images)

    try:
        ext = os.path.splitext(target_file)[1].lower()
        if ext in (".glb", ".gltf"):
            bpy.ops.import_scene.gltf(filepath=os.path.abspath(target_file))
        else:
            bpy.ops.import_scene.fbx(filepath=os.path.abspath(target_file))
        bpy.context.view_layer.update()

        new_objs = [o for o in bpy.data.objects if o not in before_objs]
        new_arms = [o for o in new_objs if o.type == "ARMATURE"]
        new_meshes = [o for o in new_objs if o.type == "MESH" and o.data and len(o.data.polygons) > 0]

        # Exclude collision hulls and LOD1..3 so we compare LOD0 render meshes 1:1 against source_mesh_objs
        def _is_lod0_render_mesh(o: Any) -> bool:
            nm = o.name
            if nm.startswith("UCX_") or _COL_SUFFIX_RE.search(nm):
                return False
            if _LOD_NONZERO_RE.search(nm):
                return False
            # Exclude stray glTF bone-shape icosphere if created
            if nm.startswith("Icosphere") and len(o.data.vertices) <= 42 and not o.data.materials:
                return False
            return True

        reimp_lod0 = [o for o in new_meshes if _is_lod0_render_mesh(o)]
        if not reimp_lod0:
            reimp_lod0 = new_meshes

        # Normalize re-imported root objects back to source unit scale for 1:1 camera framing & SSIM comparison
        if abs(inv_scale - 1.0) > 1e-5:
            scale_m = Matrix.Scale(inv_scale, 4)
            roots = [o for o in new_objs if o.parent is None or o.parent not in new_objs]
            for r in roots:
                r.matrix_world = scale_m @ r.matrix_world
            bpy.context.view_layer.update()

        reimp_tris = sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in reimp_lod0)
        reimp_bones = sum(len(a.data.bones) for a in new_arms if a.data)
        reimp_uv_meshes = sum(1 for o in reimp_lod0 if len(o.data.uv_layers) > 0)
        reimp_mats = len({m.name for o in reimp_lod0 for m in (o.data.materials or []) if m is not None})

        # Hide non-LOD0 reimported objects so lit parity only renders source vs reimported LOD0
        for o in new_objs:
            if o not in reimp_lod0:
                o.hide_render = True

        pres = game_fidelity.check_lit_pbr_parity(
            source_mesh_objs,
            reimp_lod0,
            out_dir=parity_dir,
            views=2,
            res=256,
            samples=8,
            engine="CYCLES",
            prefer_gpu=False,
        )

        # Compute specular-aware diagnostics (raw DE95 + Reinhard/AgX DE95_tonemapped alongside SSIM)
        from godot_emit import _read_png_u8  # noqa: PLC0415

        view_evals: dict[str, dict[str, Any]] = {}
        for vname in (pres.get("views") or {}).keys():
            m_png = os.path.join(parity_dir, f"lit_master_{vname}.png")
            g_png = os.path.join(parity_dir, f"lit_game_{vname}.png")
            if os.path.isfile(m_png) and os.path.isfile(g_png):
                view_evals[vname] = evaluate_specular_aware_parity(
                    _read_png_u8(m_png),
                    _read_png_u8(g_png),
                )

        if view_evals:
            de95_vals = [v["DE95"] for v in view_evals.values() if v["DE95"] is not None]
            de95_tm_vals = [v["DE95_tonemapped"] for v in view_evals.values() if v["DE95_tonemapped"] is not None]
            ssim_vals = [v["ssim"] for v in view_evals.values()]
            max_de95 = round(float(max(de95_vals)), 4) if de95_vals else pres.get("max_delta_e_p95")
            max_de95_tm = round(float(max(de95_tm_vals)), 4) if de95_tm_vals else None
            min_ssim = round(float(min(ssim_vals)), 5) if ssim_vals else pres.get("min_ssim")
            mean_ssim = round(float(np.mean(ssim_vals)), 5) if ssim_vals else pres.get("mean_ssim")
            lit_ok = all(bool(v["pass"]) for v in view_evals.values())
            glint_rescued = any(bool(v["specular_glint_rescued"]) for v in view_evals.values())
        else:
            max_de95 = pres.get("max_delta_e_p95")
            max_de95_tm = None
            min_ssim = pres.get("min_ssim")
            mean_ssim = pres.get("mean_ssim")
            lit_ok = bool(pres.get("pass", pres.get("ok", False)))
            glint_rescued = False

        bones_ok = (source_bones == 0) or (reimp_bones >= source_bones)
        geo_ok = reimp_tris > 0 and (source_tris == 0 or abs(reimp_tris - source_tris) / max(source_tris, 1) <= 0.15)

        return {
            "ok": bool(lit_ok and bones_ok and geo_ok),
            "roundtrip_verified": True,
            "verified_engine": target_engine,
            "verified_file": os.path.abspath(target_file),
            "source_tris": int(source_tris),
            "reimported_tris": int(reimp_tris),
            "reimported_lod0_parts": len(reimp_lod0),
            "source_bones": int(source_bones),
            "reimported_bones": int(reimp_bones),
            "bones_preserved": bool(bones_ok),
            "reimported_uv_meshes": int(reimp_uv_meshes),
            "reimported_materials": int(reimp_mats),
            "mean_ssim": mean_ssim,
            "min_ssim": min_ssim,
            "mean_delta_e": pres.get("mean_delta_e"),
            "DE95": max_de95,
            "DE95_tonemapped": max_de95_tm,
            "max_delta_e_p95": max_de95,
            "max_delta_e_p95_tonemapped": max_de95_tm,
            "specular_glint_rescued": bool(glint_rescued),
            "views": view_evals,
            "strip_path": pres.get("strip_path"),
        }
    finally:
        for o in list(bpy.data.objects):
            if o not in before_objs:
                bpy.data.objects.remove(o, do_unlink=True)
        for me in list(bpy.data.meshes):
            if me not in before_meshes:
                bpy.data.meshes.remove(me)
        for ad in list(bpy.data.armatures):
            if ad not in before_arms:
                bpy.data.armatures.remove(ad)
        for m in list(bpy.data.materials):
            if m not in before_mats:
                bpy.data.materials.remove(m)
        for im in list(bpy.data.images):
            if im not in before_imgs:
                bpy.data.images.remove(im)


def _blender_export(args: argparse.Namespace) -> int:
    import bpy  # noqa: PLC0415
    import collision_build  # noqa: PLC0415
    import engines as kit_engines  # noqa: PLC0415
    from godot_emit import _collect_linked_armatures  # noqa: PLC0415
    import lod_chain  # noqa: PLC0415

    t0 = time.time()
    unit_scale = _resolve_unit_scale(args.unit_scale)
    mesh_objs = _collect_export_meshes()
    if not mesh_objs:
        return emit(
            "fail",
            f"export3d: no non-empty MESH objects in {os.path.basename(args.blend)}",
            "verify that the input .blend contains at least one mesh object",
        )

    armature_objs = _collect_linked_armatures(mesh_objs)
    out_dir = os.path.abspath(args.out or os.path.join(REPO, "build", "exports", args.name))
    os.makedirs(out_dir, exist_ok=True)

    # 1. Build LOD1..LOD3 while KEEPING LOD0 base objects intact (grouped cleanly per LOD level!)
    lod_groups: dict[int, list[Any]] | None = None
    lod_objs_flat: list[Any] = []
    lod_summary: dict[str, Any] | None = None
    if args.lods:
        lod_groups = {0: list(mesh_objs)}
        levels_out = []
        for obj in mesh_objs:
            lres = lod_chain.build_lod_chain(obj, unit_scale=unit_scale, link_to_scene=True)
            obj_map = lres.get("objects") or {}
            # Remove unused LOD0 duplicate from lod_chain so the original mesh_objs stays LOD0
            dup_lod0 = obj_map.get("LOD0")
            if dup_lod0 is not None and dup_lod0 is not obj:
                d_me = dup_lod0.data
                bpy.data.objects.remove(dup_lod0, do_unlink=True)
                if d_me and d_me.users == 0:
                    bpy.data.meshes.remove(d_me)
            for lvl_key in sorted(obj_map.keys()):
                if lvl_key != "LOD0" and obj_map[lvl_key] is not None:
                    lvl_num = int(re.sub(r"[^0-9]", "", lvl_key) or "1")
                    lod_o = obj_map[lvl_key]
                    lod_groups.setdefault(lvl_num, []).append(lod_o)
                    lod_objs_flat.append(lod_o)
            levels_out.append({
                "source": obj.name,
                "base_tris": lres.get("base_tris"),
                "levels": lres.get("levels"),
                "all_pass_screen_error": lres.get("all_pass_screen_error"),
            })
        lod_summary = {
            "count": len(lod_objs_flat),
            "lod0_parts": len(mesh_objs),
            "lod_levels": sorted(lod_groups.keys()),
            "chains": levels_out,
        }

    # 2. Build engine-named collision hulls
    collision_objs: list[Any] = []
    collision_summary: dict[str, Any] | None = None
    if args.collision:
        col_profile = "roblox" if args.engine in ("roblox", "all") else args.engine
        col_reports = []
        for obj in mesh_objs:
            cres = collision_build.build_collision_hulls(obj, profile=col_profile)
            collision_objs.extend(cres.get("collider_objects") or [])
            col_reports.append({
                "source": obj.name,
                "hull_count": cres.get("hull_count"),
                "collider_names": cres.get("collider_names"),
                "ok": cres.get("ok"),
            })
        collision_summary = {
            "total_hulls": len(collision_objs),
            "parts": col_reports,
        }

    # 3. Extract existing PBR textures OR auto-bake Dual-UV / Smart PBR v3 shaders via fast CPU Cycles
    tex_cache_tmp = tempfile.TemporaryDirectory(prefix="parallax_export3d_tex_")
    exports: dict[str, Any] = {}
    all_ok = True
    bake_info: dict[str, Any] = {}
    saved_mats: dict[Any, list[Any]] = {}
    created_mats: list[Any] = []
    created_imgs: list[Any] = []
    try:
        asset_textures, saved_mats, created_mats, created_imgs, bake_info = (
            _prepare_baked_textures_and_export_materials(
                args.name,
                mesh_objs,
                lod_objs_flat,
                tex_cache_tmp.name,
            )
        )

        # 4. Emit target engine bundle(s) via unified kit/engines
        prebaked_uv = bake_info.get("uv_layer") if bake_info.get("mode") == "dual_uv_cycles_bake" else None
        if args.engine == "all":
            multi = kit_engines.emit_asset(
                "all",
                args.name,
                mesh_objs,
                out_dir,
                textures=asset_textures or None,
                lod_objs=lod_groups,
                collision_objs=collision_objs or None,
                armature_objs=armature_objs or None,
                source_unit_scale=unit_scale,
                include_roblox=True,
                flatten_dual_uv=(prebaked_uv is None),
                prebaked_uv_name=prebaked_uv,
            )
            for k, v in (multi.get("results") or {}).items():
                exports[k] = v
            all_ok = bool(multi.get("ok"))
        else:
            extra_kw: dict[str, Any] = {}
            if args.engine == "roblox":
                extra_kw["flatten_dual_uv"] = (prebaked_uv is None)
                extra_kw["prebaked_uv_name"] = prebaked_uv
            eng_res = kit_engines.emit_asset(
                args.engine,
                args.name,
                mesh_objs,
                out_dir,
                textures=asset_textures or None,
                lod_objs=lod_groups,
                collision_objs=collision_objs or None,
                armature_objs=armature_objs or None,
                source_unit_scale=unit_scale,
                **extra_kw,
            )
            exports[args.engine] = eng_res
            all_ok = bool(eng_res.get("ok"))
    finally:
        # Restore original scene materials BEFORE real round-trip parity check!
        _restore_materials_after_export(saved_mats, created_mats, created_imgs)
        tex_cache_tmp.cleanup()

    # 5. REAL round-trip --pbr-parity verification (re-imports actual exported .glb/.fbx vs original .blend!)
    parity_summary: dict[str, Any] | None = None
    if args.pbr_parity:
        parity_dir = os.path.join(out_dir, "pbr_parity")
        parity_summary = _verify_exported_roundtrip(
            mesh_objs,
            armature_objs,
            exports,
            unit_scale,
            parity_dir,
        )
        if not parity_summary.get("ok"):
            all_ok = False

    elapsed = round(time.time() - t0, 2)
    report_path = os.path.join(out_dir, f"{args.name}_export3d_report.json")
    report = {
        "name": args.name,
        "blend": os.path.abspath(args.blend),
        "engine": args.engine,
        "unit_scale": unit_scale,
        "out_dir": out_dir,
        "engines_emitted": sorted(exports.keys()),
        "armatures_preserved": [a.name for a in armature_objs],
        "texture_bake": bake_info,
        "lods": lod_summary,
        "collision": collision_summary,
        "pbr_parity": parity_summary,
        "exports": exports,
        "elapsed_s": elapsed,
        "ok": all_ok,
    }
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, default=str)

    eng_list = ", ".join(sorted(exports.keys()))
    extras = []
    if lod_summary:
        extras.append(f"{lod_summary['count']} LOD(s)")
    if collision_summary:
        extras.append(f"{collision_summary['total_hulls']} hull(s)")
    if armature_objs:
        extras.append(f"{len(armature_objs)} rig(s)")
    if parity_summary:
        p_txt = f"SSIM={parity_summary.get('mean_ssim')}"
        if parity_summary.get("DE95") is not None:
            p_txt += f", DE95={parity_summary.get('DE95')}"
        if parity_summary.get("DE95_tonemapped") is not None:
            p_txt += f", DE95_tm={parity_summary.get('DE95_tonemapped')}"
        extras.append(p_txt)
    extra_str = f" [{', '.join(extras)}]" if extras else ""

    return emit(
        "pass" if all_ok else "fail",
        f"export3d {args.name} -> {eng_list}{extra_str} in {elapsed}s ({out_dir})",
        f"inspect exported bundles and {report_path}",
        name=args.name,
        engine=args.engine,
        engines_emitted=sorted(exports.keys()),
        out_dir=out_dir,
        report_path=report_path,
        armatures_preserved=[a.name for a in armature_objs],
        texture_bake=bake_info,
        lods=lod_summary,
        collision=collision_summary,
        pbr_parity=parity_summary,
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="export3d_cli.py",
        description="Parallax v6 multi-engine 3D export CLI (Roblox, Godot 4, Unreal 5, Unity, or all).",
    )
    ap.add_argument("blend", help="Path to input .blend file")
    ap.add_argument("--name", required=True, help="Asset name for exported files and manifests")
    ap.add_argument("--engine", default="all", choices=VALID_ENGINES, help="Target engine (roblox|godot4|unreal5|unity|all)")
    ap.add_argument("--lods", action="store_true", help="Generate LOD1..LOD3 chain via lod_chain before export")
    ap.add_argument("--collision", action="store_true", help="Generate engine-named collision hulls via collision_build")
    ap.add_argument("--pbr-parity", dest="pbr_parity", action="store_true", help="Run real exported round-trip CPU Cycles lit PBR parity verification")
    ap.add_argument("--unit-scale", dest="unit_scale", default="auto", help="Source .blend unit scale (auto|meters|studs|cm|mm)")
    ap.add_argument("--out", default="", help="Output directory (defaults to build/exports/<name>)")
    ap.add_argument("--blender", default="", help="Optional explicit Blender executable path")
    ap.add_argument("--__blender-worker", dest="blender_worker", action="store_true", help=argparse.SUPPRESS)
    return ap


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--" in raw:
        raw = raw[raw.index("--") + 1 :]
    ap = build_parser()
    if not raw:
        return emit(
            "fail",
            "export3d: missing <file.blend> and --name <Asset>",
            "lune run kit export3d <file.blend> --name <Asset> --engine roblox|godot4|unreal5|unity|all",
            usage=True,
        )
    try:
        args = ap.parse_args(raw)
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else 1
        if code == 0:
            return 0
        return emit(
            "fail",
            "export3d: invalid arguments (see --help)",
            "lune run kit export3d --help",
            usage=True,
        )

    if not os.path.isfile(args.blend):
        return emit(
            "fail",
            f"export3d: input file not found: {args.blend}",
            "pass an existing .blend file path",
        )

    if "bpy" in sys.modules:
        return _blender_export(args)

    exe = _find_blender_exe(args.blender)
    if not exe:
        return emit(
            "fail",
            "export3d: Blender 5.2+ executable not found",
            "install Blender 5.2+ or set BLENDER / KIT_BLENDER env var",
        )

    inner = [
        os.path.abspath(args.blend),
        "--name",
        args.name,
        "--engine",
        args.engine,
        "--unit-scale",
        args.unit_scale,
        "--__blender-worker",
    ]
    if args.lods:
        inner.append("--lods")
    if args.collision:
        inner.append("--collision")
    if args.pbr_parity:
        inner.append("--pbr-parity")
    if args.out:
        inner += ["--out", os.path.abspath(args.out)]

    cmd = [
        exe,
        "-b",
        "--factory-startup",
        os.path.abspath(args.blend),
        "-P",
        os.path.abspath(__file__),
        "--",
        *inner,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    payload = _last_json_line(proc.stdout)
    if payload is not None:
        print(json.dumps(payload, ensure_ascii=True, default=str))
        return 0 if payload.get("status") == "pass" else 1
    tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-8:]
    return emit(
        "fail",
        f"export3d: Blender worker exited with code {proc.returncode} without JSON result",
        "inspect Blender stderr below and retry",
        tail="\n".join(tail),
    )


if __name__ == "__main__":
    sys.exit(main())
