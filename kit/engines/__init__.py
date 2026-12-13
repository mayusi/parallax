"""Multi-engine scene & asset emitters for Parallax (Phase 7.2, 7.3 & v6.0).

Unified entry point ``emit_asset(engine, ...)`` targeting:
  - ``"roblox"``  — Roblox Studio (studs ``.fbx``, <=1024px ``SurfaceAppearance``
    separate PBR maps, Dual-UV->Single-UV0 flattener, 10k-tri splitter)
  - ``"godot4"``  — Godot 4 (``.glb``, ORM, ``+Y`` normals, ``.tres``, ``.tscn``)
  - ``"unreal5"`` — Unreal Engine 5 (cm ``.fbx``, DirectX ``-Y`` normals, ORM,
    ``UCX_`` collision, ``_ue5_manifest.json``, ``_import_ue5.py``)
  - ``"unity"``   — Unity URP/HDRP (m ``.fbx``, MetallicSmoothness RGBA, ``+Y``
    normals, ``.mat``, ``.prefab`` with ``LODGroup`` + ``MeshCollider``, ``.meta``)
  - ``"all"``     — Export one single master asset simultaneously to multiple engines
"""

from __future__ import annotations

import os
import sys
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.dirname(_HERE)
_CORE_DIR = os.path.join(_KIT_DIR, "core")
for _p in (_HERE, _CORE_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import export_profiles  # noqa: E402
from godot_emit import (  # noqa: E402
    check_godot_cli,
    emit_godot4_asset,
    generate_godot_tres,
    generate_godot_tscn,
)
from roblox_emit import (  # noqa: E402
    ROBLOX_MAX_TEX_RES,
    ROBLOX_MAX_TRIS_PER_MESH,
    bake_pbr_maps_cycles,
    emit_roblox_asset,
    flatten_dual_uv_to_single_uv,
    generate_roblox_surface_appearance_manifest,
    split_mesh_to_tri_budget,
)
from unity_emit import (  # noqa: E402
    deterministic_unity_guid,
    emit_unity_asset,
    generate_unity_material,
    generate_unity_meta,
    generate_unity_prefab,
    pack_unity_metallic_smoothness,
)
from unreal_emit import (  # noqa: E402
    emit_unreal5_asset,
    generate_ue5_import_script,
    generate_ue5_manifest,
)

__all__ = [
    "SUPPORTED_ENGINES",
    "ROBLOX_MAX_TRIS_PER_MESH",
    "ROBLOX_MAX_TEX_RES",
    "emit_asset",
    "emit_roblox_asset",
    "emit_godot4_asset",
    "emit_unreal5_asset",
    "emit_unity_asset",
    "bake_pbr_maps_cycles",
    "flatten_dual_uv_to_single_uv",
    "split_mesh_to_tri_budget",
    "generate_roblox_surface_appearance_manifest",
    "generate_godot_tscn",
    "generate_godot_tres",
    "check_godot_cli",
    "generate_ue5_manifest",
    "generate_ue5_import_script",
    "generate_unity_prefab",
    "generate_unity_material",
    "generate_unity_meta",
    "deterministic_unity_guid",
    "pack_unity_metallic_smoothness",
]

SUPPORTED_ENGINES: tuple[str, ...] = ("roblox", "godot4", "unreal5", "unity")


def _resolve_engine_key(engine: str) -> str:
    raw = str(engine or "").strip().lower()
    if raw == "all":
        return "all"
    prof = export_profiles.get_profile(raw)
    if prof.name not in SUPPORTED_ENGINES:
        valid = ", ".join((*SUPPORTED_ENGINES, "all"))
        raise ValueError(f"Unsupported emitter engine {engine!r}; expected one of: {valid}")
    return prof.name


def emit_asset(
    engine: str,
    name: str,
    mesh_objs: Any,
    out_dir: str,
    textures: dict[str, Any] | None = None,
    lod_objs: list[Any] | None = None,
    collision_objs: list[Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Unified multi-engine asset emitter.

    Supports ``engine`` in ``{"godot4", "unreal5", "unity", "all"}`` (plus
    canonical aliases from ``kit/core/export_profiles.py`` such as ``"godot"``,
    ``"ue5"``, ``"unity_urp"``).
    """
    target = _resolve_engine_key(engine)
    if target == "roblox":
        return emit_roblox_asset(
            name,
            mesh_objs,
            out_dir,
            textures=textures,
            lod_objs=lod_objs,
            collision_objs=collision_objs,
            **kwargs,
        )
    if target == "godot4":
        return emit_godot4_asset(
            name,
            mesh_objs,
            out_dir,
            textures=textures,
            lod_objs=lod_objs,
            collision_objs=collision_objs,
            **kwargs,
        )
    if target == "unreal5":
        return emit_unreal5_asset(
            name,
            mesh_objs,
            out_dir,
            textures=textures,
            lod_objs=lod_objs,
            collision_objs=collision_objs,
            **kwargs,
        )
    if target == "unity":
        return emit_unity_asset(
            name,
            mesh_objs,
            out_dir,
            textures=textures,
            lod_objs=lod_objs,
            collision_objs=collision_objs,
            **kwargs,
        )

    # target == "all": emit simultaneously to engine subfolders
    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)
    include_roblox = bool(kwargs.get("include_roblox", False))
    common_kw = {
        k: v
        for k, v in kwargs.items()
        if k in ("source_unit_scale", "source_normal_y", "armature_objs")
    }
    res_godot = emit_godot4_asset(
        name,
        mesh_objs,
        os.path.join(abs_out, "godot4"),
        textures=textures,
        lod_objs=lod_objs,
        collision_objs=collision_objs,
        export_glb=kwargs.get("export_glb", True),
        **common_kw,
    )
    res_unreal = emit_unreal5_asset(
        name,
        mesh_objs,
        os.path.join(abs_out, "unreal5"),
        textures=textures,
        lod_objs=lod_objs,
        collision_objs=collision_objs,
        export_fbx=kwargs.get("export_fbx", True),
        **common_kw,
    )
    res_unity = emit_unity_asset(
        name,
        mesh_objs,
        os.path.join(abs_out, "unity"),
        textures=textures,
        lod_objs=lod_objs,
        collision_objs=collision_objs,
        export_fbx=kwargs.get("export_fbx", True),
        pipeline=kwargs.get("pipeline", "urp"),
        **common_kw,
    )
    results = {
        "godot4": res_godot,
        "unreal5": res_unreal,
        "unity": res_unity,
    }
    if include_roblox:
        results["roblox"] = emit_roblox_asset(
            name,
            mesh_objs,
            os.path.join(abs_out, "roblox"),
            textures=textures,
            lod_objs=lod_objs,
            collision_objs=collision_objs,
            export_fbx=kwargs.get("export_fbx", True),
            max_tris_per_mesh=kwargs.get("max_tris_per_mesh", ROBLOX_MAX_TRIS_PER_MESH),
            max_tex_res=kwargs.get("max_tex_res", ROBLOX_MAX_TEX_RES),
            flatten_dual_uv=kwargs.get("flatten_dual_uv", True),
            prebaked_uv_name=kwargs.get("prebaked_uv_name"),
            **common_kw,
        )
    return {
        "engine": "all",
        "name": export_profiles._clean_base_name(name),
        "out_dir": abs_out,
        "engines": list(results.keys()),
        "results": results,
        "ok": all(bool(r.get("ok")) for r in results.values()),
    }
