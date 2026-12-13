"""Roblox Studio production scene & asset emitter for Parallax (v6.0).

Consumes ``kit/core/export_profiles.py`` (``roblox`` profile):
  - Physical scale: studs (280 mm/stud; 3.5714286x from meters), ``+Y`` up, ``-Z`` forward
  - Normals: OpenGL ``+Y`` tangent space
  - SurfaceAppearance PBR maps (separate <=1024px PNGs):
      ``textures/<name>_ColorMap.png``, ``textures/<name>_NormalMap.png``,
      ``textures/<name>_RoughnessMap.png``, ``textures/<name>_MetalnessMap.png``
  - Automatic Dual-UV ``UV0 x UV1`` -> Single-UV0 Flattener (bakes Trim UV0 x
    ``UV_Ground`` 3D AO/Curvature/Grime into single-UV0 <=1024px SurfaceAppearance maps)
  - Automatic 10,000-tri per-MeshPart face-cluster splitter (0 open cracks;
    keeps multi-part meshes <=10k tris each completely intact)
  - Full Armature & normalized skin-weight preservation (``sum == 1.0``, ``<= 4`` influences)
  - Clean separated files (NEVER dumps mixed LOD0+LOD1..3+collision into one FBX):
      - ``<name>_LOD0.fbx`` (clean render meshes + armature if rigged)
      - ``<name>_LOD1.fbx`` .. ``<name>_LOD3.fbx`` (optional separated LOD files)
      - ``<name>_collision.fbx`` (optional separated collision hulls)
      - ``<name>_SurfaceAppearance.json`` (manifest)

Pure-Python manifest generation, texture resizing, and PNG writing work on Tier 0-1
CPUs with zero mandatory GPU or PIL dependencies.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.dirname(_HERE)
_CORE_DIR = os.path.join(_KIT_DIR, "core")
for _p in (_HERE, _CORE_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import export_profiles  # noqa: E402
from godot_emit import (  # noqa: E402
    _apply_non_armature_modifiers,
    _as_rgb_or_rgba_u8,
    _clean_name,
    _collect_linked_armatures,
    _duplicate_armature_scaled,
    _find_mesh_armature,
    _group_lod_objects,
    _normalize_skin_weights,
    _prepare_export_material_copy,
    _read_png_u8,
    _resize_image_u8,
    _resolve_texture_source,
    _restore_stashed_names,
    _scale_factor_to_profile,
    _stash_conflicting_names,
    _write_png_u8,
)

try:
    import bmesh  # type: ignore
    import bpy  # type: ignore
    from mathutils import Matrix, Vector  # type: ignore
except ImportError:  # pragma: no cover - pure Python mode
    bmesh = None
    bpy = None
    Matrix = None
    Vector = None


ROBLOX_MAX_TRIS_PER_MESH = 10_000
ROBLOX_MAX_TEX_RES = 1024
_PREFERRED_GROUND_UVS = ("UV_Ground", "UVMap.001", "UV1", "uv_ground")


# ---------------------------------------------------------------------------
# Pure-Python SurfaceAppearance Manifest Generator
# ---------------------------------------------------------------------------

def generate_roblox_surface_appearance_manifest(
    name: str,
    *,
    lod0_fbx: str | None = None,
    lod_fbxs: dict[str, str] | None = None,
    collision_fbx: str | None = None,
    rbxmx_path: str | None = None,
    textures: dict[str, str] | None = None,
    texture_sizes: dict[str, list[int]] | None = None,
    scale_factor: float = 1.0,
    parts: list[dict[str, Any]] | None = None,
    armatures: list[dict[str, Any]] | None = None,
    dual_uv_flattened: bool = False,
    alpha_mode: str = "Overlay",
    max_tris_per_mesh: int = ROBLOX_MAX_TRIS_PER_MESH,
    max_tex_res: int = ROBLOX_MAX_TEX_RES,
) -> dict[str, Any]:
    """Generate a clean JSON-serializable Roblox Studio SurfaceAppearance & MeshPart manifest."""
    prof = export_profiles.get_profile("roblox")
    clean = _clean_name(name)
    tex = dict(textures or {})
    sa_maps: dict[str, str | None] = {
        "ColorMap": tex.get("ColorMap") or tex.get("albedo"),
        "NormalMap": tex.get("NormalMap") or tex.get("normal"),
        "RoughnessMap": tex.get("RoughnessMap") or tex.get("roughness"),
        "MetalnessMap": tex.get("MetalnessMap") or tex.get("metalness"),
    }
    part_list = list(parts or [])
    arm_list = list(armatures or [])
    max_part_tris = max((int(p.get("tris", 0)) for p in part_list), default=0)

    return {
        "schema_version": 1,
        "engine": "roblox",
        "asset_name": clean,
        "rbxmx_path": rbxmx_path,
        "units": {
            "unit_scale": prof.unit_scale,
            "mm_per_unit": prof.mm_per_unit,
            "up_axis": prof.up_axis,
            "forward_axis": prof.forward_axis,
            "scale_factor_applied": float(scale_factor),
        },
        "limits": {
            "max_tris_per_mesh": int(max_tris_per_mesh),
            "max_texture_res": int(max_tex_res),
            "max_part_tris_actual": int(max_part_tris),
            "within_tri_budget": bool(max_part_tris <= int(max_tris_per_mesh)),
        },
        "files": {
            "lod0_fbx": lod0_fbx,
            "lod_fbxs": dict(lod_fbxs or {}),
            "collision_fbx": collision_fbx,
            "rbxmx": rbxmx_path,
            "rbxmx_path": rbxmx_path,
            "textures": {k: v for k, v in sa_maps.items() if v},
        },
        "surface_appearance": {
            "ClassName": "SurfaceAppearance",
            "Name": f"{clean}_SurfaceAppearance",
            "AlphaMode": str(alpha_mode),
            "NormalConvention": "OpenGL (+Y)",
            "ColorMap": sa_maps["ColorMap"],
            "NormalMap": sa_maps["NormalMap"],
            "RoughnessMap": sa_maps["RoughnessMap"],
            "MetalnessMap": sa_maps["MetalnessMap"],
            "texture_sizes": dict(texture_sizes or {}),
            "dual_uv_flattened": bool(dual_uv_flattened),
        },
        "rig": {
            "is_rigged": bool(arm_list),
            "armatures": arm_list,
            "total_bones": sum(int(a.get("bone_count", 0)) for a in arm_list),
        },
        "parts": part_list,
        "part_count": len(part_list),
        "total_tris": sum(int(p.get("tris", 0)) for p in part_list),
    }


# ---------------------------------------------------------------------------
# Branch A: One-Click Roblox Studio XML Model Emitter (.rbxmx, version="4")
# ---------------------------------------------------------------------------

_ROBLOX_COLLISION_FIDELITY_TOKENS: dict[str, int] = {
    "default": 0,
    "hull": 1,
    "box": 2,
    "preciseconvexdecomposition": 3,
}

_ROBLOX_ALPHA_MODE_TOKENS: dict[str, int] = {
    "overlay": 0,
    "transparency": 1,
    "tintmask": 2,
}


def _fmt_f(val: float) -> str:
    v = float(val)
    if abs(v) < 1e-12:
        v = 0.0
    return f"{v:.6g}"


def _append_vec3(props: ET.Element, name: str, xyz: tuple[float, float, float] | list[float]) -> ET.Element:
    el = ET.SubElement(props, "Vector3", {"name": name})
    for tag, v in zip(("X", "Y", "Z"), xyz):
        ET.SubElement(el, tag).text = _fmt_f(v)
    return el


def _append_cframe(props: ET.Element, name: str, cf12: list[float] | tuple[float, ...]) -> ET.Element:
    vals = list(cf12)
    if len(vals) == 3:
        vals = [vals[0], vals[1], vals[2], 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    elif len(vals) != 12:
        vals = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    el = ET.SubElement(props, "CoordinateFrame", {"name": name})
    tags = ("X", "Y", "Z", "R00", "R01", "R02", "R10", "R11", "R12", "R20", "R21", "R22")
    for tag, v in zip(tags, vals):
        ET.SubElement(el, tag).text = _fmt_f(v)
    return el


def _append_content(props: ET.Element, name: str, url: str | None) -> ET.Element:
    el = ET.SubElement(props, "Content", {"name": name})
    if url:
        ET.SubElement(el, "url").text = str(url).replace("\\", "/")
    else:
        ET.SubElement(el, "null")
    return el


def _normalize_rbxmx_bones(bones: Any) -> list[dict[str, Any]]:
    """Normalize flexible bone specs (dicts, strings, or armature records) into flat bone dicts."""
    if not bones:
        return []
    out: list[dict[str, Any]] = []
    seq = bones if isinstance(bones, (list, tuple)) else [bones]
    for item in seq:
        if isinstance(item, str):
            out.append({"name": item, "parent": None, "head_studs": [0.0, 0.0, 0.0], "tail_studs": [0.0, 0.5, 0.0]})
        elif isinstance(item, dict):
            if "bone_details" in item and isinstance(item["bone_details"], list):
                for bd in item["bone_details"]:
                    if isinstance(bd, dict) and bd.get("name"):
                        out.append(dict(bd))
            elif "bones" in item and isinstance(item["bones"], list) and "name" in item and "head_studs" not in item:
                for b in item["bones"]:
                    if isinstance(b, dict):
                        out.append(dict(b))
                    else:
                        out.append({"name": str(b), "parent": None, "head_studs": [0.0, 0.0, 0.0], "tail_studs": [0.0, 0.5, 0.0]})
            elif item.get("name"):
                out.append(dict(item))
    return out


def _blender_mesh_studs_bounds(obj: Any) -> tuple[list[float], list[float]]:
    """Compute Roblox (+Y up, -Z forward) studs `(size_studs, center_studs)` from a studs-scaled Blender mesh."""
    me = getattr(obj, "data", None)
    if me is None or not getattr(me, "vertices", None):
        return [1.0, 1.0, 1.0], [0.0, 0.0, 0.0]
    n = len(me.vertices)
    buf = np.empty(n * 3, dtype=np.float64)
    me.vertices.foreach_get("co", buf)
    pts = buf.reshape(n, 3)
    # Blender (X, Y, Z) -> Roblox (X, Z, -Y) matching FBX axis_forward="-Z", axis_up="Y"
    rx = pts[:, 0]
    ry = pts[:, 2]
    rz = -pts[:, 1]
    lo = [float(rx.min()), float(ry.min()), float(rz.min())]
    hi = [float(rx.max()), float(ry.max()), float(rz.max())]
    size = [round(max(hi[i] - lo[i], 0.05), 5) for i in range(3)]
    center = [round(0.5 * (lo[i] + hi[i]), 5) for i in range(3)]
    return size, center


# ---------------------------------------------------------------------------
# v8.0 Weapon Animation Sub-Assembly Grouping & Rigging Consolidation
# ---------------------------------------------------------------------------

WEAPON_SUBASSEMBLY_ORDER: tuple[str, ...] = (
    "Receiver_Frame",
    "Barrel_Muzzle",
    "Stock_Grip",
    "Optic_Sight",
    "Blade_Hilt",
    "Magazine_Ammo",
    "Bolt_Slide_Action",
    "Cylinder_Drum",
    "Hammer_Trigger",
)

WEAPON_ANIMATED_SUBASSEMBLIES: frozenset[str] = frozenset({
    "Magazine_Ammo",
    "Bolt_Slide_Action",
    "Cylinder_Drum",
    "Hammer_Trigger",
})

_WEAPON_MOVING_NAME_ALIASES: frozenset[str] = frozenset({
    "magazine",
    "magazine_ammo",
    "bolt_slide_action",
    "cylinder_drum",
    "hammer_trigger",
})

_CANONICAL_SUBASSEMBLY_BY_LOW: dict[str, str] = {n.lower(): n for n in WEAPON_SUBASSEMBLY_ORDER}

_FASTENER_TOKENS: frozenset[str] = frozenset({
    "screw", "screws", "rivet", "rivets", "washer", "washers", "nut", "nuts",
    "fastener", "fasteners", "hexbolt", "socketbolt", "capscrew", "railtooth",
    "railteeth", "tooth", "teeth", "serration", "serrations", "medallion",
    "plaque", "decal", "engraving", "pin", "pins", "stud", "dowel",
})

_FASTENER_MODIFIERS: frozenset[str] = frozenset({
    "hex", "socket", "m2", "m3", "m4", "m5", "m6", "m8", "m10", "m12",
    "cap", "flange", "mount", "clamp", "plate", "frame", "receiver", "rail",
    "picatinny", "side", "lower", "upper", "body", "housing", "screw", "nut",
})


def _tokenize_part_name(name: str) -> tuple[str, list[str], set[str]]:
    raw = str(name or "").strip()
    # Split camelCase & separators into lowercase tokens
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw)
    spaced = re.sub(r"[^a-zA-Z0-9]+", "_", spaced).strip("_").lower()
    raw_tokens = [t for t in spaced.split("_") if t]
    # Strip trailing pure numeric indices when checking semantic words
    word_tokens = [t for t in raw_tokens if not t.isdigit()]
    return spaced, word_tokens, set(word_tokens)


def classify_weapon_subassembly(name: str, role: str | None = None) -> str:
    """Classify a weapon part name/role into one of the 9 canonical animation sub-assemblies."""
    if role:
        r_low = str(role).strip().lower()
        if r_low in _CANONICAL_SUBASSEMBLY_BY_LOW:
            return _CANONICAL_SUBASSEMBLY_BY_LOW[r_low]

    norm, tokens, tok_set = _tokenize_part_name(name)
    if norm in _CANONICAL_SUBASSEMBLY_BY_LOW:
        return _CANONICAL_SUBASSEMBLY_BY_LOW[norm]

    # Helper checks
    def _has_any_tok(words: tuple[str, ...]) -> bool:
        return any(w in tok_set for w in words)

    def _has_any_sub(subs: tuple[str, ...]) -> bool:
        return any(s in norm for s in subs)

    # Detect fasteners / rail teeth first so `hex_bolt_01` doesn't get misclassified as `Bolt_Slide_Action`
    is_fastener_bolt = ("bolt" in tok_set) and (
        bool(tok_set & _FASTENER_MODIFIERS)
        or _has_any_sub(("hex_bolt", "socket_bolt", "bolt_head", "bolt_pin", "screw_bolt", "fastener"))
    )
    is_rail_tooth = _has_any_sub(("rail_tooth", "rail_teeth", "picatinny_tooth", "picatinny_slot", "rail_slot", "mlok_slot"))
    is_generic_fastener = is_fastener_bolt or is_rail_tooth or bool(tok_set & _FASTENER_TOKENS)

    if is_generic_fastener:
        # Route fasteners carrying an explicit parent assembly prefix to that assembly
        if _has_any_tok(("cylinder", "drum", "ratchet", "chamber")):
            return "Cylinder_Drum"
        if _has_any_tok(("mag", "magazine", "ammo", "cartridge", "grenade", "shell", "baseplate")):
            return "Magazine_Ammo"
        if _has_any_tok(("hammer", "trigger", "sear", "selector")):
            return "Hammer_Trigger"
        if _has_any_tok(("optic", "sight", "scope", "reflex", "reddot", "lens", "holo")):
            return "Optic_Sight"
        if _has_any_tok(("barrel", "muzzle", "shroud", "handguard", "comp", "compensator", "suppressor", "brake", "coil")):
            return "Barrel_Muzzle"
        if _has_any_tok(("grip", "stock", "buttstock", "handle", "walnut", "foregrip", "recoil", "cheek", "lanyard")):
            return "Stock_Grip"
        if _has_any_tok(("blade", "tsuba", "hilt", "pommel", "saya", "scabbard", "katana", "sword", "habaki", "seppa")):
            return "Blade_Hilt"
        return "Receiver_Frame"

    # Fixed receiver/frame structural features that contain moving keywords as substrings
    if _has_any_sub(("trigger_guard", "triggerguard", "magwell", "mag_well")):
        return "Receiver_Frame"

    # 1. Cylinder / Rotary Drum (check before Magazine so drum_mag still goes to Magazine_Ammo)
    if _has_any_sub(("drum_mag", "mag_drum")):
        return "Magazine_Ammo"
    if _has_any_tok(("cylinder", "drum", "chamber", "chambers", "ratchet", "crane", "yoke")) or _has_any_sub(("revolver_drum", "rotary_drum", "fluted_drum")):
        return "Cylinder_Drum"

    # 2. Magazine & Ammo
    if _has_any_tok((
        "magazine", "mag", "clip", "ammo", "cartridge", "cartridges", "bullet", "bullets",
        "casing", "casings", "grenade", "grenades", "warhead", "warheads", "shell", "shells",
        "primer", "primers", "ogive", "battery", "canister", "baseplate", "follower", "rounds",
    )) or _has_any_sub(("power_cell", "plasma_cell", "ammo_box", "mag_body", "mag_lip")):
        return "Magazine_Ammo"

    # 3. Bolt / Slide / Charging Action
    if _has_any_tok((
        "slide", "breech", "bcg", "charging", "cocking", "carrier", "reciprocating", "pump", "ejector",
    )) or _has_any_sub((
        "bolt_carrier", "bolt_action", "bolt_handle", "charging_handle", "dust_cover",
        "ejection_port", "action_bar", "pump_forend", "lever_action",
    )) or ("bolt" in tok_set and not is_fastener_bolt):
        return "Bolt_Slide_Action"

    # 4. Hammer / Trigger / Fire Controls
    if _has_any_tok((
        "hammer", "trigger", "sear", "selector", "safety", "firecontrol",
    )) or _has_any_sub((
        "mag_release", "bolt_catch", "slide_stop", "fire_select", "spur_hammer", "trigger_shoe",
    )):
        return "Hammer_Trigger"

    # 5. Optic / Sights / Aiming Modules
    if _has_any_tok((
        "optic", "optics", "sight", "sights", "scope", "reflex", "reddot", "reticle",
        "holo", "eotech", "acog", "lens", "lenses", "emitter", "tritium", "quadrant",
        "laser", "flashlight", "peq", "hud",
    )) or _has_any_sub((
        "red_dot", "iron_sight", "front_sight", "rear_sight", "front_post", "elevation_dial", "carry_handle",
    )):
        return "Optic_Sight"

    # 6. Barrel / Muzzle / Handguard / Shroud / Coils
    if _has_any_tok((
        "barrel", "muzzle", "compensator", "comp", "suppressor", "silencer", "brake",
        "bore", "underlug", "handguard", "mlok", "shroud", "coil", "coils", "accelerator",
    )) or _has_any_sub((
        "flash_hider", "gas_block", "gas_tube", "heat_shield", "vent_rib", "top_rib",
        "ejector_rod", "sling_loop", "rail_barrel",
    )):
        return "Barrel_Muzzle"

    # 7. Blade / Hilt / Sword Furniture
    if _has_any_tok((
        "blade", "sword", "katana", "tachi", "greatsword", "dagger", "fuller", "kissaki",
        "yokote", "hamon", "habaki", "seppa", "tsuba", "fukurin", "crossguard", "ricasso",
        "pariershaken", "saya", "scabbard", "koiguchi", "kojiri", "kurikata", "sageo",
        "tsuka", "samegawa", "menuki", "fuchi", "kashira", "hilt", "pommel", "crest", "skull", "rune", "runes",
    )) or _has_any_sub(("bo_hi", "parrying_lug", "cross_guard")):
        return "Blade_Hilt"

    # 8. Stock / Ergonomic Grip
    if _has_any_tok((
        "stock", "buttstock", "buttpad", "cheek", "grip", "foregrip", "handle",
        "tang", "thumbhole", "sling", "lanyard",
    )) or _has_any_sub((
        "pistol_grip", "vertical_grip", "recoil_pad", "cheek_weld", "buffer_tube",
        "walnut_scale", "grip_scale", "grip_panel",
    )):
        return "Stock_Grip"

    # 9. Receiver / Frame (default structural anchor)
    return "Receiver_Frame"


def _compute_part_aabb_studs(pmeta: dict[str, Any]) -> tuple[list[float], list[float]]:
    raw_size = pmeta.get("size_studs") or pmeta.get("size") or [0.2, 0.2, 0.2]
    sz = [max(0.01, float(raw_size[i])) for i in range(3)]
    if "cframe" in pmeta and pmeta["cframe"] is not None:
        ctr = [float(pmeta["cframe"][i]) for i in range(3)]
    else:
        raw_ctr = pmeta.get("center_studs") or pmeta.get("position") or [0.0, 0.0, 0.0]
        ctr = [float(raw_ctr[i]) for i in range(3)]
    lo = [ctr[i] - 0.5 * sz[i] for i in range(3)]
    hi = [ctr[i] + 0.5 * sz[i] for i in range(3)]
    return lo, hi


def _enforce_max_subassembly_groups(buckets: dict[str, list[Any]], max_groups: int) -> dict[str, list[Any]]:
    """Collapse overflow static buckets into the root sub-assembly so len(buckets) <= max_groups."""
    cap = max(1, int(max_groups))
    if len(buckets) <= cap:
        return buckets

    out = {k: list(v) for k, v in buckets.items()}
    root_key = "Receiver_Frame" if "Receiver_Frame" in out else max(out.keys(), key=lambda k: len(out[k]))

    while len(out) > cap:
        # Prefer merging smallest non-root static buckets first, preserving animated sub-assemblies
        static_cands = [k for k in out if k != root_key and k not in WEAPON_ANIMATED_SUBASSEMBLIES]
        if static_cands:
            victim = min(static_cands, key=lambda k: (len(out[k]), WEAPON_SUBASSEMBLY_ORDER.index(k) if k in WEAPON_SUBASSEMBLY_ORDER else 99))
        else:
            other_cands = [k for k in out if k != root_key]
            if not other_cands:
                break
            victim = min(other_cands, key=lambda k: len(out[k]))
        out[root_key].extend(out.pop(victim))
    return out


def consolidate_weapon_subassemblies(
    part_records: list[dict[str, Any] | str] | None,
    max_groups: int = 8,
) -> list[dict[str, Any]]:
    """Consolidate fragmented weapon parts (e.g. 100+ bolts/screws/rail-teeth) into <= ``max_groups`` animation sub-assemblies.

    Classifies each part into canonical riggable sub-assemblies:
      ``Receiver_Frame``, ``Barrel_Muzzle``, ``Magazine_Ammo``, ``Bolt_Slide_Action``,
      ``Cylinder_Drum``, ``Hammer_Trigger``, ``Optic_Sight``, ``Stock_Grip``, ``Blade_Hilt``.

    Returns merged part metadata dicts ready for ``emit_roblox_rbxmx(...)`` with ``Receiver_Frame``
    (or primary root) first and moving sub-assemblies tagged ``animated=True`` + ``parent_subassembly``.
    Pure-Python (zero ``bpy`` dependency).
    """
    if not part_records:
        return []

    buckets: dict[str, list[dict[str, Any]]] = {}
    for idx, raw in enumerate(part_records):
        if isinstance(raw, str):
            rec = {"name": raw, "tris": 0, "size_studs": [0.2, 0.2, 0.2], "center_studs": [0.0, 0.0, 0.0]}
        else:
            rec = dict(raw)
        pname = str(rec.get("name") or f"Part_{idx + 1}")
        rec["name"] = pname
        role_hint = rec.get("subassembly_role") or rec.get("role")
        group = classify_weapon_subassembly(pname, role=role_hint)
        buckets.setdefault(group, []).append(rec)

    buckets = _enforce_max_subassembly_groups(buckets, max_groups=max_groups)

    root_key = "Receiver_Frame" if "Receiver_Frame" in buckets else max(
        buckets.keys(),
        key=lambda k: (
            1 if k == "Blade_Hilt" else 0,
            sum(int(r.get("tris", 0)) for r in buckets[k]),
            len(buckets[k]),
        ),
    )

    ordered_keys = [root_key] + [k for k in WEAPON_SUBASSEMBLY_ORDER if k in buckets and k != root_key]
    for k in buckets:
        if k not in ordered_keys:
            ordered_keys.append(k)

    consolidated: list[dict[str, Any]] = []
    for gname in ordered_keys:
        members = buckets[gname]
        lo = [float("inf"), float("inf"), float("inf")]
        hi = [float("-inf"), float("-inf"), float("-inf")]
        tris_sum = 0
        src_names: list[str] = []
        col_fid = None
        mesh_id = None
        for m in members:
            m_lo, m_hi = _compute_part_aabb_studs(m)
            for i in range(3):
                lo[i] = min(lo[i], m_lo[i])
                hi[i] = max(hi[i], m_hi[i])
            tris_sum += int(m.get("tris", 0))
            src_names.append(str(m.get("name", "")))
            if col_fid is None and m.get("collision_fidelity"):
                col_fid = m["collision_fidelity"]
            if mesh_id is None and (m.get("mesh_id") or m.get("fbx_rel")):
                mesh_id = m.get("mesh_id") or m.get("fbx_rel")

        size_studs = [round(max(hi[i] - lo[i], 0.05), 5) for i in range(3)]
        center_studs = [round(0.5 * (lo[i] + hi[i]), 5) for i in range(3)]
        cframe = center_studs + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
        is_root = gname == root_key
        is_anim = (gname in WEAPON_ANIMATED_SUBASSEMBLIES) and (not is_root)

        entry: dict[str, Any] = {
            "name": gname,
            "subassembly_role": gname,
            "is_root": is_root,
            "animated": is_anim,
            "parent_subassembly": None if is_root else root_key,
            "pivot_studs": list(center_studs),
            "tris": int(tris_sum),
            "uv_count": 1,
            "split_from": None,
            "size_studs": size_studs,
            "center_studs": center_studs,
            "cframe": cframe,
            "source_parts": src_names,
            "source_part_count": len(src_names),
        }
        if col_fid:
            entry["collision_fidelity"] = col_fid
        if mesh_id:
            entry["mesh_id"] = mesh_id
        consolidated.append(entry)

    return consolidated


def join_weapon_subassemblies_blender(
    mesh_objs: list[Any],
    max_groups: int = 8,
    *,
    collection: Any = None,
    keep_originals: bool = False,
) -> list[Any]:
    """Join Blender mesh objects into <= ``max_groups`` clean riggable weapon sub-assembly MeshParts.

    Preserves materials, UVs, sharp edges, and world-space transforms cleanly on CPU in Blender 5.2.
    Tags each resulting object with ``weapon_subassembly``, ``weapon_animated``,
    ``weapon_parent_subassembly``, and ``weapon_source_part_count`` custom properties.
    """
    meshes = [o for o in (mesh_objs or []) if o is not None and getattr(o, "type", None) == "MESH" and o.data]
    if not meshes or bpy is None:
        return list(meshes)

    buckets: dict[str, list[Any]] = {}
    for obj in meshes:
        role_hint = obj.get("weapon_subassembly") if hasattr(obj, "get") else None
        gname = classify_weapon_subassembly(obj.name, role=role_hint)
        buckets.setdefault(gname, []).append(obj)

    buckets = _enforce_max_subassembly_groups(buckets, max_groups=max_groups)
    root_key = "Receiver_Frame" if "Receiver_Frame" in buckets else max(
        buckets.keys(),
        key=lambda k: (
            1 if k == "Blade_Hilt" else 0,
            sum(_mesh_tri_count(o) for o in buckets[k]),
            len(buckets[k]),
        ),
    )

    ordered_keys = [root_key] + [k for k in WEAPON_SUBASSEMBLY_ORDER if k in buckets and k != root_key]
    for k in buckets:
        if k not in ordered_keys:
            ordered_keys.append(k)

    target_col = collection or (
        meshes[0].users_collection[0] if meshes[0].users_collection else bpy.context.scene.collection
    )

    prev_sel = list(bpy.context.selected_objects)
    prev_act = bpy.context.view_layer.objects.active
    joined_objs: list[Any] = []

    try:
        for gname in ordered_keys:
            members = buckets[gname]
            src_names = [m.name for m in members]
            is_root = gname == root_key
            is_anim = (gname in WEAPON_ANIMATED_SUBASSEMBLIES) and (not is_root)

            work_objs: list[Any] = []
            for m in members:
                if keep_originals:
                    d_me = m.data.copy()
                    d_obj = m.copy()
                    d_obj.data = d_me
                    d_obj.parent = None
                    d_obj.matrix_world = m.matrix_world.copy()
                    target_col.objects.link(d_obj)
                    d_obj.hide_viewport = False
                    d_obj.hide_set(False)
                    work_objs.append(d_obj)
                else:
                    if target_col not in m.users_collection:
                        target_col.objects.link(m)
                    m.hide_viewport = False
                    m.hide_set(False)
                    work_objs.append(m)

            if len(work_objs) == 1:
                out_obj = work_objs[0]
            else:
                bpy.ops.object.select_all(action="DESELECT")
                for wo in work_objs:
                    wo.select_set(True)
                bpy.context.view_layer.objects.active = work_objs[0]
                bpy.context.view_layer.update()
                bpy.ops.object.join()
                out_obj = bpy.context.view_layer.objects.active

            out_obj.name = gname
            if out_obj.data:
                out_obj.data.name = gname
            out_obj["weapon_subassembly"] = gname
            out_obj["weapon_animated"] = bool(is_anim)
            out_obj["weapon_parent_subassembly"] = "" if is_root else root_key
            out_obj["weapon_source_part_count"] = int(len(src_names))
            joined_objs.append(out_obj)
    finally:
        bpy.ops.object.select_all(action="DESELECT")
        for o in prev_sel:
            try:
                if o.name in bpy.data.objects:
                    o.select_set(True)
            except ReferenceError:
                pass
        if prev_act is not None:
            try:
                if prev_act.name in bpy.data.objects:
                    bpy.context.view_layer.objects.active = prev_act
            except ReferenceError:
                pass

    return joined_objs


def emit_roblox_rbxmx(
    asset_name: str,
    parts_meta: list[dict[str, Any]] | None,
    textures_map: dict[str, str] | None,
    out_dir: str,
    bones: list[Any] | None = None,
    *,
    mesh_file: str | None = None,
    alpha_mode: str = "Overlay",
    collision_fidelity: str = "PreciseConvexDecomposition",
    consolidate_weapon: bool = False,
    max_weapon_groups: int = 8,
    auto_weapon_joints: bool = True,
) -> str:
    """Emit a schema-valid Roblox Studio XML `.rbxmx` (`<roblox version="4">`) model file.

    Generates a root `Model` containing:
      - One `MeshPart` per emitted FBX part with studs `Size`, `CFrame`,
        `CollisionFidelity=PreciseConvexDecomposition` (token `3`), and `RenderFidelity=Precise`
      - Child `SurfaceAppearance` per `MeshPart` wired to `ColorMap`, `NormalMap`,
        `RoughnessMap`, `MetalnessMap`, and `AlphaMode=Overlay` (or `Transparency`)
      - `Attachment` and `Motor6D` joint nodes when `bones` are present OR when weapon
        animation sub-assemblies (`Magazine_Ammo`, `Bolt_Slide_Action`, `Cylinder_Drum`,
        `Hammer_Trigger`) are connected to `Receiver_Frame`

    Pure-Python (zero `bpy` or PIL dependency). Returns the absolute path to `<AssetName>.rbxmx`.
    """
    clean = _clean_name(asset_name)
    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)
    rbxmx_path = os.path.join(abs_out, f"{clean}.rbxmx")

    tex = dict(textures_map or {})
    color_url = tex.get("ColorMap") or tex.get("albedo")
    normal_url = tex.get("NormalMap") or tex.get("normal")
    rough_url = tex.get("RoughnessMap") or tex.get("roughness")
    metal_url = tex.get("MetalnessMap") or tex.get("metalness")

    alpha_str = str(alpha_mode or "Overlay").strip()
    alpha_tok = _ROBLOX_ALPHA_MODE_TOKENS.get(alpha_str.lower(), 0)
    col_fid_default = str(collision_fidelity or "PreciseConvexDecomposition").strip()

    bone_list = _normalize_rbxmx_bones(bones)
    is_rigged = bool(bone_list)

    parts_in = list(parts_meta or [])
    if consolidate_weapon and parts_in:
        parts_in = consolidate_weapon_subassemblies(parts_in, max_groups=max_weapon_groups)
    if not parts_in:
        parts_in = [{"name": clean, "size_studs": [1.0, 1.0, 1.0], "center_studs": [0.0, 0.0, 0.0]}]

    ref_counter = [0]

    def _next_ref() -> str:
        ref_counter[0] += 1
        return f"RBX{ref_counter[0]:04X}"

    root = ET.Element(
        "roblox",
        {
            "xmlns:xmime": "http://www.w3.org/2005/05/xmlmime",
            "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "xsi:noNamespaceSchemaLocation": "http://www.roblox.com/roblox.xsd",
            "version": "4",
        },
    )
    ET.SubElement(root, "External").text = "null"
    ET.SubElement(root, "External").text = "nil"

    model_ref = _next_ref()
    model_item = ET.SubElement(root, "Item", {"class": "Model", "referent": model_ref})
    model_props = ET.SubElement(model_item, "Properties")
    ET.SubElement(model_props, "string", {"name": "Name"}).text = clean
    primary_ref_el = ET.SubElement(model_props, "Ref", {"name": "PrimaryPart"})
    _append_cframe(model_props, "WorldPivotData", [0.0, 0.0, 0.0])

    # Pre-scan for weapon sub-assembly moving parts so motorized parts emit Anchored=false
    def _is_weapon_moving_meta(pm: dict[str, Any], p_name: str) -> bool:
        if pm.get("animated") is True:
            return True
        role_l = str(pm.get("subassembly_role") or "").strip().lower()
        name_l = p_name.strip().lower()
        return (role_l in _WEAPON_MOVING_NAME_ALIASES) or (name_l in _WEAPON_MOVING_NAME_ALIASES)

    part_refs: list[tuple[str, str, ET.Element, list[float], dict[str, Any]]] = []
    default_mesh_url = mesh_file or f"{clean}_LOD0.fbx"

    for idx, pmeta in enumerate(parts_in):
        if isinstance(pmeta, str):
            pmeta = {"name": pmeta}
        p_name = str(pmeta.get("name") or f"{clean}_Part{idx + 1}")
        raw_size = pmeta.get("size_studs") or pmeta.get("size") or [1.0, 1.0, 1.0]
        size_studs = [max(0.05, float(raw_size[i])) for i in range(3)]
        if "cframe" in pmeta and pmeta["cframe"] is not None:
            cf_vals = [float(v) for v in pmeta["cframe"]]
            center_studs = cf_vals[:3]
        else:
            raw_ctr = pmeta.get("center_studs") or pmeta.get("position") or [0.0, 0.0, 0.0]
            center_studs = [float(raw_ctr[i]) for i in range(3)]
            cf_vals = center_studs + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]

        p_col_fid = str(pmeta.get("collision_fidelity") or col_fid_default).strip()
        p_col_tok = _ROBLOX_COLLISION_FIDELITY_TOKENS.get(p_col_fid.lower(), 3)
        p_mesh_url = str(pmeta.get("mesh_id") or pmeta.get("fbx_rel") or default_mesh_url)
        is_moving_sub = bool(auto_weapon_joints and _is_weapon_moving_meta(pmeta, p_name))

        p_ref = _next_ref()
        mp_item = ET.SubElement(model_item, "Item", {"class": "MeshPart", "referent": p_ref})
        mp_props = ET.SubElement(mp_item, "Properties")
        ET.SubElement(mp_props, "string", {"name": "Name"}).text = p_name
        _append_content(mp_props, "MeshId", p_mesh_url)
        _append_vec3(mp_props, "Size", size_studs)
        _append_cframe(mp_props, "CFrame", cf_vals)
        mp_props.append(ET.Comment(f" Enum.CollisionFidelity.{p_col_fid} "))
        ET.SubElement(mp_props, "token", {"name": "CollisionFidelity"}).text = str(p_col_tok)
        ET.SubElement(mp_props, "token", {"name": "RenderFidelity"}).text = "1"
        ET.SubElement(mp_props, "bool", {"name": "Anchored"}).text = "false" if (is_rigged or is_moving_sub) else "true"
        ET.SubElement(mp_props, "bool", {"name": "CanCollide"}).text = "true"
        ET.SubElement(mp_props, "bool", {"name": "DoubleSided"}).text = "false"

        # Child SurfaceAppearance node
        sa_ref = _next_ref()
        sa_item = ET.SubElement(mp_item, "Item", {"class": "SurfaceAppearance", "referent": sa_ref})
        sa_props = ET.SubElement(sa_item, "Properties")
        ET.SubElement(sa_props, "string", {"name": "Name"}).text = f"{p_name}_SurfaceAppearance"
        sa_props.append(ET.Comment(f" Enum.AlphaMode.{alpha_str} "))
        ET.SubElement(sa_props, "token", {"name": "AlphaMode"}).text = str(alpha_tok)
        _append_content(sa_props, "ColorMap", color_url)
        _append_content(sa_props, "NormalMap", normal_url)
        _append_content(sa_props, "RoughnessMap", rough_url)
        _append_content(sa_props, "MetalnessMap", metal_url)

        part_refs.append((p_name, p_ref, mp_item, center_studs, pmeta))

    # Prefer Receiver_Frame as PrimaryPart when present
    receiver_entry = next(
        (
            entry for entry in part_refs
            if entry[0].strip().lower() == "receiver_frame"
            or str(entry[4].get("subassembly_role") or "").strip().lower() == "receiver_frame"
            or entry[4].get("is_root") is True
        ),
        None,
    )
    if receiver_entry is not None:
        primary_ref_el.text = receiver_entry[1]
    else:
        primary_ref_el.text = part_refs[0][1] if part_refs else "null"

    # Emit Attachment & Motor6D nodes when bones are present
    emitted_motor_part1_refs: set[str] = set()
    if bone_list and part_refs:
        root_part_name, root_part_ref, root_part_el, root_ctr, _ = part_refs[0]
        part_by_lower = {nm.lower(): (ref, el, ctr) for nm, ref, el, ctr, _ in part_refs}

        for b_idx, binfo in enumerate(bone_list):
            bname = str(binfo.get("name") or f"Bone_{b_idx}")
            raw_head = binfo.get("head_studs") or binfo.get("head") or binfo.get("position") or [0.0, 0.0, 0.0]
            head = [float(raw_head[i]) for i in range(3)]
            local_offset = [head[i] - root_ctr[i] for i in range(3)]
            b_cf = binfo.get("cframe") or (local_offset + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0])

            # Attachment node inside root MeshPart
            att_ref = _next_ref()
            att_item = ET.SubElement(root_part_el, "Item", {"class": "Attachment", "referent": att_ref})
            att_props = ET.SubElement(att_item, "Properties")
            ET.SubElement(att_props, "string", {"name": "Name"}).text = f"{bname}_Attachment"
            _append_cframe(att_props, "CFrame", b_cf)

            # Resolve Part0 (parent) and Part1 (child) for Motor6D
            parent_bname = binfo.get("parent")
            part0_ref = root_part_ref
            if parent_bname and str(parent_bname).lower() in part_by_lower:
                part0_ref = part_by_lower[str(parent_bname).lower()][0]

            part1_ref = root_part_ref
            if bname.lower() in part_by_lower:
                part1_ref = part_by_lower[bname.lower()][0]
            elif len(part_refs) > 1:
                part1_ref = part_refs[min(b_idx + 1, len(part_refs) - 1)][1]
            emitted_motor_part1_refs.add(part1_ref)

            m6d_ref = _next_ref()
            m6d_item = ET.SubElement(root_part_el, "Item", {"class": "Motor6D", "referent": m6d_ref})
            m6d_props = ET.SubElement(m6d_item, "Properties")
            ET.SubElement(m6d_props, "string", {"name": "Name"}).text = f"{bname}_Motor6D"
            ET.SubElement(m6d_props, "Ref", {"name": "Part0"}).text = part0_ref
            ET.SubElement(m6d_props, "Ref", {"name": "Part1"}).text = part1_ref
            _append_cframe(m6d_props, "C0", b_cf)
            _append_cframe(m6d_props, "C1", [0.0, 0.0, 0.0])
            ET.SubElement(m6d_props, "bool", {"name": "Enabled"}).text = "true"

    # v8.0 Automatic Weapon Sub-Assembly Motor6D & Attachment pivot rigging
    if auto_weapon_joints and len(part_refs) >= 2:
        anchor_entry = receiver_entry or part_refs[0]
        anchor_name, anchor_ref, anchor_el, anchor_ctr, _ = anchor_entry
        for p_name, p_ref, _mp_el, p_ctr, pmeta in part_refs:
            if p_ref == anchor_ref or p_ref in emitted_motor_part1_refs:
                continue
            if not _is_weapon_moving_meta(pmeta, p_name):
                continue

            raw_piv = pmeta.get("pivot_studs") or p_ctr
            pivot = [float(raw_piv[i]) for i in range(3)]
            c0_offset = [pivot[i] - anchor_ctr[i] for i in range(3)]
            c1_offset = [pivot[i] - p_ctr[i] for i in range(3)]
            c0_cf = c0_offset + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
            c1_cf = c1_offset + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]

            # Attachment pivot inside Receiver_Frame (anchor)
            att_ref = _next_ref()
            att_item = ET.SubElement(anchor_el, "Item", {"class": "Attachment", "referent": att_ref})
            att_props = ET.SubElement(att_item, "Properties")
            ET.SubElement(att_props, "string", {"name": "Name"}).text = f"{p_name}_Pivot_Attachment"
            _append_cframe(att_props, "CFrame", c0_cf)

            # Motor6D connecting Receiver_Frame (Part0) -> moving sub-assembly (Part1)
            m6d_ref = _next_ref()
            m6d_item = ET.SubElement(anchor_el, "Item", {"class": "Motor6D", "referent": m6d_ref})
            m6d_props = ET.SubElement(m6d_item, "Properties")
            ET.SubElement(m6d_props, "string", {"name": "Name"}).text = f"{p_name}_Motor6D"
            ET.SubElement(m6d_props, "Ref", {"name": "Part0"}).text = anchor_ref
            ET.SubElement(m6d_props, "Ref", {"name": "Part1"}).text = p_ref
            _append_cframe(m6d_props, "C0", c0_cf)
            _append_cframe(m6d_props, "C1", c1_cf)
            ET.SubElement(m6d_props, "bool", {"name": "Enabled"}).text = "true"
            emitted_motor_part1_refs.add(p_ref)

    if hasattr(ET, "indent"):
        ET.indent(root, space="  ")
    tree = ET.ElementTree(root)
    tree.write(rbxmx_path, encoding="utf-8", xml_declaration=True)
    return rbxmx_path


# ---------------------------------------------------------------------------
# Blender Helpers: Triangle Counting, 10k-Tri Splitter & Dual-UV Detection
# ---------------------------------------------------------------------------

def _mesh_tri_count(obj: Any) -> int:
    me = getattr(obj, "data", None)
    if me is None or not hasattr(me, "polygons"):
        return 0
    return sum(max(0, len(p.vertices) - 2) for p in me.polygons)


def _is_glass_material(mat: Any) -> bool:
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


def _detect_dual_uv_objects(mesh_objs: list[Any]) -> tuple[bool, str | None, list[Any]]:
    """Detect if any meshes use Dual-UV (``UV0 x UV1`` / ``UV_Ground``) shaders or >=2 UV layers."""
    dual_objs: list[Any] = []
    chosen_uv: str | None = None
    for o in mesh_objs:
        if o is None or getattr(o, "type", None) != "MESH" or not o.data:
            continue
        uvs = [uv.name for uv in o.data.uv_layers]
        has_two_uvs = len(uvs) >= 2
        has_dual_mat = False
        for m in o.data.materials:
            if m is None or not m.use_nodes or not m.node_tree:
                continue
            uv_nodes = {getattr(n, "uv_map", "") for n in m.node_tree.nodes if n.type == "UVMAP"}
            uv_nodes.discard("")
            if len(uv_nodes) >= 2 or any("DualUV" in n.name for n in m.node_tree.nodes):
                has_dual_mat = True
                break
        if has_two_uvs or has_dual_mat:
            dual_objs.append(o)
            if chosen_uv is None:
                for pref in _PREFERRED_GROUND_UVS:
                    for u in uvs:
                        if u.lower() == pref.lower():
                            chosen_uv = u
                            break
                    if chosen_uv:
                        break
                if chosen_uv is None and len(uvs) >= 2:
                    chosen_uv = uvs[1]
    return bool(dual_objs), chosen_uv, dual_objs


def split_mesh_to_tri_budget(
    obj: Any,
    max_tris: int = ROBLOX_MAX_TRIS_PER_MESH,
    *,
    collection: Any = None,
    name_prefix: str | None = None,
) -> list[Any]:
    """Split a single Blender mesh exceeding ``max_tris`` cleanly along face clusters (0 open cracks).

    Meshes already ``<= max_tris`` are returned untouched as ``[obj]``.
    Split copies preserve exact vertex coordinates along boundaries, UVs, sharp edges,
    materials, vertex groups, parent, and Armature modifiers.
    """
    if bpy is None or bmesh is None:
        return [obj]
    budget = max(100, int(max_tris))
    total_tris = _mesh_tri_count(obj)
    if total_tris <= budget:
        return [obj]

    me = obj.data
    n_polys = len(me.polygons)
    if n_polys == 0:
        return [obj]

    # Build polygon adjacency via shared vertices to partition connected components first
    poly_tris = [max(1, len(p.vertices) - 2) for p in me.polygons]
    poly_centers = [tuple(p.center) for p in me.polygons]

    vert_to_polys: dict[int, list[int]] = {}
    for pi, p in enumerate(me.polygons):
        for vi in p.vertices:
            vert_to_polys.setdefault(vi, []).append(pi)

    visited = [False] * n_polys
    components: list[list[int]] = []
    for start in range(n_polys):
        if visited[start]:
            continue
        comp: list[int] = []
        stack = [start]
        visited[start] = True
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for vi in me.polygons[cur].vertices:
                for nb in vert_to_polys[vi]:
                    if not visited[nb]:
                        visited[nb] = True
                        stack.append(nb)
        components.append(comp)

    # Recursively partition any component > budget along its longest spatial axis
    def _partition_faces(face_indices: list[int]) -> list[list[int]]:
        tri_sum = sum(poly_tris[i] for i in face_indices)
        if tri_sum <= budget or len(face_indices) <= 1:
            return [face_indices]
        pts = np.array([poly_centers[i] for i in face_indices], dtype=np.float64)
        spans = pts.max(axis=0) - pts.min(axis=0)
        axis = int(np.argmax(spans))
        order = sorted(face_indices, key=lambda idx: (poly_centers[idx][axis], idx))
        target_half = tri_sum // 2
        acc = 0
        split_at = 1
        for k, idx in enumerate(order):
            acc += poly_tris[idx]
            if acc >= target_half and k + 1 < len(order):
                split_at = k + 1
                break
        left = order[:split_at]
        right = order[split_at:]
        return _partition_faces(left) + _partition_faces(right)

    # Greedily bin small components together, splitting oversized components cleanly
    clusters: list[list[int]] = []
    cur_bin: list[int] = []
    cur_tris = 0
    for comp in components:
        c_tris = sum(poly_tris[i] for i in comp)
        if c_tris > budget:
            if cur_bin:
                clusters.append(cur_bin)
                cur_bin, cur_tris = [], 0
            clusters.extend(_partition_faces(comp))
        else:
            if cur_bin and cur_tris + c_tris > budget:
                clusters.append(cur_bin)
                cur_bin, cur_tris = [], 0
            cur_bin.extend(comp)
            cur_tris += c_tris
    if cur_bin:
        clusters.append(cur_bin)

    if len(clusters) <= 1:
        return [obj]

    target_col = collection or (obj.users_collection[0] if obj.users_collection else bpy.context.scene.collection)
    stem = name_prefix or obj.name
    split_objs: list[Any] = []

    for ci, keep_list in enumerate(clusters, start=1):
        keep_set = set(keep_list)
        part_name = f"{stem}_P{ci:02d}"
        dup_me = obj.data.copy()
        dup_me.name = part_name
        bm = bmesh.new()
        bm.from_mesh(dup_me)
        bm.faces.ensure_lookup_table()
        del_faces = [f for f in bm.faces if f.index not in keep_set]
        if del_faces:
            bmesh.ops.delete(bm, geom=del_faces, context="FACES")
        # Remove loose verts/edges left after face deletion
        loose_verts = [v for v in bm.verts if not v.link_faces]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
        bm.to_mesh(dup_me)
        bm.free()
        dup_me.update()

        dup = obj.copy()
        dup.data = dup_me
        dup.name = part_name
        target_col.objects.link(dup)
        dup.hide_viewport = False
        dup.hide_set(False)
        split_objs.append(dup)

    return split_objs


# ---------------------------------------------------------------------------
# Fast CPU Cycles PBR Baker (Dual-UV UV0xUV1 & Smart PBR v3 -> Crisp PNG Maps)
# ---------------------------------------------------------------------------

def _pick_bake_uv_name(mesh_objs: list[Any], requested: str | None = None) -> str | None:
    if requested:
        return requested
    for pref in _PREFERRED_GROUND_UVS:
        for o in mesh_objs:
            if o.type == "MESH" and o.data:
                for uv in o.data.uv_layers:
                    if uv.name.lower() == pref.lower():
                        return uv.name
    for o in mesh_objs:
        if o.type == "MESH" and o.data and o.data.uv_layers:
            return o.data.uv_layers[0].name
    return None


def bake_pbr_maps_cycles(
    mesh_objs: list[Any],
    *,
    res: int = 1024,
    uv_layer_name: str | None = None,
    bake_ao: bool = True,
    bake_normal: bool = True,
    margin: int = 4,
) -> dict[str, np.ndarray]:
    """Bake PBR channels (``albedo``, ``roughness``, ``metalness``, ``ao``, ``normal``) via fast CPU Cycles.

    Evaluates arbitrary Dual-UV ``UV0 x UV1`` and Smart PBR v3 procedural node graphs
    using 1-sample ``EMIT`` + ``NORMAL`` passes on CPU. Completely non-destructive:
    restores all scene, UV, material, and selection state in ``finally``.
    """
    if bpy is None:
        raise RuntimeError("bake_pbr_maps_cycles requires Blender bpy")

    res_i = max(64, int(res))
    targets = [
        o for o in mesh_objs
        if o is not None and getattr(o, "type", None) == "MESH" and o.data and len(o.data.polygons) > 0
    ]
    if not targets:
        return {}

    target_uv = _pick_bake_uv_name(targets, requested=uv_layer_name)
    # Filter to objects that possess target_uv (if uv_layer_name was explicitly requested or found)
    if target_uv:
        uv_targets = [o for o in targets if any(uv.name == target_uv for uv in o.data.uv_layers)]
        if uv_targets:
            targets = uv_targets

    # Exclude pure glass meshes from the opaque PBR atlas bake so glass doesn't overwrite opaque texels
    opaque_targets = [
        o for o in targets
        if not (o.data.materials and all(_is_glass_material(m) for m in o.data.materials if m is not None))
    ]
    if opaque_targets:
        targets = opaque_targets

    sc = bpy.context.scene
    prev_engine = sc.render.engine
    prev_device = sc.cycles.device
    prev_samples = sc.cycles.samples
    prev_adapt = sc.cycles.use_adaptive_sampling
    prev_denoise = getattr(sc.cycles, "use_denoising", False)
    prev_margin = sc.render.bake.margin
    prev_clear = sc.render.bake.use_clear
    prev_nspace = sc.render.bake.normal_space
    prev_nr = sc.render.bake.normal_r
    prev_ng = sc.render.bake.normal_g
    prev_nb = sc.render.bake.normal_b
    prev_sel = list(bpy.context.selected_objects)
    prev_act = bpy.context.view_layer.objects.active
    prev_hide_vp = {o: o.hide_viewport for o in targets}
    prev_hide_ren = {o: o.hide_render for o in targets}
    prev_hide_get = {o: o.hide_get() for o in targets}
    prev_uv_active: dict[Any, str | None] = {}
    prev_mats: dict[Any, list[Any]] = {o: list(o.data.materials) for o in targets}

    # Build temporary duplicate materials so source materials are NEVER mutated!
    orig_to_dup_mat: dict[int, Any] = {}
    created_mats: list[Any] = []
    created_imgs: list[Any] = []
    mat_meta: list[dict[str, Any]] = []

    try:
        for o in targets:
            o.hide_viewport = False
            o.hide_render = False
            o.hide_set(False)
            if o.data.uv_layers:
                prev_uv_active[o] = o.data.uv_layers.active.name if o.data.uv_layers.active else None
                if target_uv and target_uv in o.data.uv_layers:
                    o.data.uv_layers.active = o.data.uv_layers[target_uv]
                    o.data.uv_layers[target_uv].active_render = True
            new_slots = []
            for m in o.data.materials:
                if m is None:
                    new_slots.append(None)
                    continue
                if id(m) not in orig_to_dup_mat:
                    dm = m.copy()
                    dm.use_nodes = True
                    orig_to_dup_mat[id(m)] = dm
                    created_mats.append(dm)
                    nt = dm.node_tree
                    out_n = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
                    if out_n is None:
                        out_n = nt.nodes.new("ShaderNodeOutputMaterial")
                    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
                    if bsdf is None:
                        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
                        nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])
                    orig_surf_sock = (
                        out_n.inputs["Surface"].links[0].from_socket
                        if out_n.inputs["Surface"].is_linked
                        else bsdf.outputs["BSDF"]
                    )
                    bake_tex = nt.nodes.new("ShaderNodeTexImage")
                    bake_tex.name = "_ParallaxBakeTarget"
                    emis = nt.nodes.new("ShaderNodeEmission")
                    emis.name = "_ParallaxBakeEmit"
                    mat_meta.append({
                        "mat": dm,
                        "nt": nt,
                        "out": out_n,
                        "bsdf": bsdf,
                        "orig_surf": orig_surf_sock,
                        "bake_tex": bake_tex,
                        "emis": emis,
                    })
                new_slots.append(orig_to_dup_mat[id(m)])
            if not new_slots:
                # Create a neutral fallback material so untextured parts still bake cleanly
                fb = bpy.data.materials.new("_ParallaxBakeFallback")
                fb.use_nodes = True
                created_mats.append(fb)
                nt = fb.node_tree
                out_n = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
                bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
                bake_tex = nt.nodes.new("ShaderNodeTexImage")
                bake_tex.name = "_ParallaxBakeTarget"
                emis = nt.nodes.new("ShaderNodeEmission")
                emis.name = "_ParallaxBakeEmit"
                mat_meta.append({
                    "mat": fb,
                    "nt": nt,
                    "out": out_n,
                    "bsdf": bsdf,
                    "orig_surf": bsdf.outputs["BSDF"],
                    "bake_tex": bake_tex,
                    "emis": emis,
                })
                new_slots = [fb]
            o.data.materials.clear()
            for dm in new_slots:
                o.data.materials.append(dm)

        sc.render.engine = "CYCLES"
        sc.cycles.device = "CPU"
        sc.cycles.samples = 1
        sc.cycles.use_adaptive_sampling = False
        if hasattr(sc.cycles, "use_denoising"):
            sc.cycles.use_denoising = False
        sc.render.bake.margin = int(margin)
        sc.render.bake.use_clear = True

        bpy.ops.object.select_all(action="DESELECT")
        for o in targets:
            o.select_set(True)
        bpy.context.view_layer.objects.active = targets[0]
        bpy.context.view_layer.update()

        def _read_img_topdown(img: Any) -> np.ndarray:
            w, h = int(img.size[0]), int(img.size[1])
            buf = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
            return buf.reshape(h, w, 4)[::-1].copy()

        def _wire_emit_channel(channel: str) -> None:
            for meta in mat_meta:
                nt = meta["nt"]
                bsdf = meta["bsdf"]
                emis = meta["emis"]
                out_n = meta["out"]
                for lnk in list(emis.inputs["Color"].links):
                    nt.links.remove(lnk)
                if channel == "ao":
                    # Prefer explicit DualUV_GroundSep R (3D AO) * DualUV_TrimORM_Sep R if present
                    g_sep = nt.nodes.get("DualUV_GroundSep")
                    ao_sock = None
                    if g_sep is not None and "Red" in g_sep.outputs:
                        ao_sock = g_sep.outputs["Red"]
                    else:
                        ao_node = next((n for n in nt.nodes if n.type == "AMBIENT_OCCLUSION"), None)
                        if ao_node is not None and "AO" in ao_node.outputs:
                            ao_sock = ao_node.outputs["AO"]
                    if ao_sock is not None:
                        nt.links.new(ao_sock, emis.inputs["Color"])
                    else:
                        emis.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
                else:
                    sock = bsdf.inputs.get(channel)
                    if sock is not None and sock.is_linked:
                        nt.links.new(sock.links[0].from_socket, emis.inputs["Color"])
                    elif sock is not None:
                        dv = sock.default_value
                        if hasattr(dv, "__len__"):
                            emis.inputs["Color"].default_value = (float(dv[0]), float(dv[1]), float(dv[2]), 1.0)
                        else:
                            v = float(dv)
                            emis.inputs["Color"].default_value = (v, v, v, 1.0)
                    else:
                        emis.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
                for lnk in list(out_n.inputs["Surface"].links):
                    nt.links.remove(lnk)
                nt.links.new(emis.outputs["Emission"], out_n.inputs["Surface"])

        def _bake_pass(tag: str, bake_type: str, colorspace: str, samples: int = 1) -> np.ndarray:
            img = bpy.data.images.new(f"_parallax_bake_{tag}", res_i, res_i, alpha=False, float_buffer=False)
            try:
                img.colorspace_settings.name = colorspace
            except Exception:
                pass
            created_imgs.append(img)
            for meta in mat_meta:
                nt = meta["nt"]
                bt = meta["bake_tex"]
                bt.image = img
                for n in nt.nodes:
                    n.select = False
                bt.select = True
                nt.nodes.active = bt
            sc.cycles.samples = int(samples)
            bpy.ops.object.bake(type=bake_type)
            return _read_img_topdown(img)

        out_maps: dict[str, np.ndarray] = {}

        # 1. Albedo (sRGB)
        _wire_emit_channel("Base Color")
        alb_f = _bake_pass("albedo", "EMIT", "sRGB", samples=1)
        out_maps["albedo"] = np.clip(np.rint(alb_f[..., :3] * 255.0), 0, 255).astype(np.uint8)

        # 2. Roughness (Non-Color grayscale)
        _wire_emit_channel("Roughness")
        rgh_f = _bake_pass("roughness", "EMIT", "Non-Color", samples=1)
        out_maps["roughness"] = np.clip(np.rint(rgh_f[..., 0] * 255.0), 0, 255).astype(np.uint8)

        # 3. Metalness (Non-Color grayscale)
        _wire_emit_channel("Metallic")
        met_f = _bake_pass("metalness", "EMIT", "Non-Color", samples=1)
        out_maps["metalness"] = np.clip(np.rint(met_f[..., 0] * 255.0), 0, 255).astype(np.uint8)

        # 4. AO (Non-Color grayscale)
        if bake_ao:
            has_explicit_ao = any(
                (m["nt"].nodes.get("DualUV_GroundSep") is not None)
                or any(n.type == "AMBIENT_OCCLUSION" for n in m["nt"].nodes)
                for m in mat_meta
            )
            if has_explicit_ao:
                _wire_emit_channel("ao")
                ao_f = _bake_pass("ao", "EMIT", "Non-Color", samples=1)
            else:
                for meta in mat_meta:
                    nt = meta["nt"]
                    for lnk in list(meta["out"].inputs["Surface"].links):
                        nt.links.remove(lnk)
                    nt.links.new(meta["orig_surf"], meta["out"].inputs["Surface"])
                ao_f = _bake_pass("ao", "AO", "Non-Color", samples=4)
            ao_u8 = np.clip(np.rint(ao_f[..., 0] * 255.0), 0, 255).astype(np.uint8)
            # Keep background unpainted pixels white (255) so AO dilation never introduces black seams
            unpainted = (alb_f[..., 0] < 1e-5) & (alb_f[..., 1] < 1e-5) & (alb_f[..., 2] < 1e-5) & (ao_u8 == 0)
            if np.any(unpainted):
                ao_u8[unpainted] = 255
            out_maps["ao"] = ao_u8

        # 5. Tangent-Space OpenGL (+Y) Normal
        if bake_normal:
            for meta in mat_meta:
                nt = meta["nt"]
                for lnk in list(meta["out"].inputs["Surface"].links):
                    nt.links.remove(lnk)
                nt.links.new(meta["orig_surf"], meta["out"].inputs["Surface"])
            sc.render.bake.normal_space = "TANGENT"
            sc.render.bake.normal_r = "POS_X"
            sc.render.bake.normal_g = "POS_Y"
            sc.render.bake.normal_b = "POS_Z"
            nrm_f = _bake_pass("normal", "NORMAL", "Non-Color", samples=1)
            nrm_u8 = np.clip(np.rint(nrm_f[..., :3] * 255.0), 0, 255).astype(np.uint8)
            bg_mask = (nrm_u8[..., 0] == 0) & (nrm_u8[..., 1] == 0) & (nrm_u8[..., 2] == 0)
            if np.any(bg_mask):
                nrm_u8[bg_mask] = (128, 128, 255)
            out_maps["normal"] = nrm_u8

        return out_maps
    finally:
        # Restore original materials, UVs, visibility, and Cycles settings
        for o, mlist in prev_mats.items():
            try:
                o.data.materials.clear()
                for m in mlist:
                    o.data.materials.append(m)
            except ReferenceError:
                pass
        for o, uv_name in prev_uv_active.items():
            try:
                if uv_name and uv_name in o.data.uv_layers:
                    o.data.uv_layers.active = o.data.uv_layers[uv_name]
            except ReferenceError:
                pass
        for o in targets:
            try:
                o.hide_viewport = prev_hide_vp[o]
                o.hide_render = prev_hide_ren[o]
                o.hide_set(prev_hide_get[o])
            except ReferenceError:
                pass
        for dm in created_mats:
            if dm.name in bpy.data.materials:
                bpy.data.materials.remove(dm)
        for im in created_imgs:
            if im.name in bpy.data.images:
                bpy.data.images.remove(im)
        sc.render.engine = prev_engine
        sc.cycles.device = prev_device
        sc.cycles.samples = prev_samples
        sc.cycles.use_adaptive_sampling = prev_adapt
        if hasattr(sc.cycles, "use_denoising"):
            sc.cycles.use_denoising = prev_denoise
        sc.render.bake.margin = prev_margin
        sc.render.bake.use_clear = prev_clear
        sc.render.bake.normal_space = prev_nspace
        sc.render.bake.normal_r = prev_nr
        sc.render.bake.normal_g = prev_ng
        sc.render.bake.normal_b = prev_nb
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


def _build_single_uv_pbr_material(
    mat_name: str,
    tex_paths: dict[str, str],
) -> tuple[Any, list[Any]]:
    """Build a clean single-UV Principled BSDF material wired to SurfaceAppearance PNG maps."""
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out_n = nt.nodes.new("ShaderNodeOutputMaterial")
    out_n.location = (420, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (100, 0)
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])

    loaded_imgs: list[Any] = []

    def _load(key: str, colorspace: str, loc: tuple[int, int]):
        p = tex_paths.get(key)
        if not p or not os.path.isfile(p):
            return None
        img = bpy.data.images.load(os.path.abspath(p), check_existing=False)
        try:
            img.colorspace_settings.name = colorspace
        except Exception:
            pass
        loaded_imgs.append(img)
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = img
        tn.location = loc
        return tn

    t_col = _load("ColorMap", "sRGB", (-360, 260))
    if t_col is not None:
        nt.links.new(t_col.outputs["Color"], bsdf.inputs["Base Color"])

    t_rgh = _load("RoughnessMap", "Non-Color", (-360, 20))
    if t_rgh is not None:
        nt.links.new(t_rgh.outputs["Color"], bsdf.inputs["Roughness"])

    t_met = _load("MetalnessMap", "Non-Color", (-360, -220))
    if t_met is not None:
        nt.links.new(t_met.outputs["Color"], bsdf.inputs["Metallic"])

    t_nrm = _load("NormalMap", "Non-Color", (-460, -460))
    if t_nrm is not None:
        nmap = nt.nodes.new("ShaderNodeNormalMap")
        nmap.space = "TANGENT"
        nmap.location = (-160, -460)
        nt.links.new(t_nrm.outputs["Color"], nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    return mat, loaded_imgs


def flatten_dual_uv_to_single_uv(
    mesh_objs: list[Any],
    out_tex_dir: str,
    name: str,
    *,
    max_tex_res: int = ROBLOX_MAX_TEX_RES,
    uv_layer_name: str | None = None,
) -> dict[str, Any]:
    """Bake Dual-UV ``UV0 x UV1`` meshes into a single-UV ``<=1024px`` SurfaceAppearance PBR map set.

    Non-destructive on ``mesh_objs``; returns the baked numpy arrays, written PNG paths,
    and target single-UV layer name so Roblox export copies can collapse cleanly to 1 UV channel.
    """
    clean = _clean_name(name)
    is_dual, detected_uv, dual_objs = _detect_dual_uv_objects(mesh_objs)
    chosen_uv = uv_layer_name or detected_uv or _pick_bake_uv_name(mesh_objs)
    bake_res = min(int(max_tex_res), ROBLOX_MAX_TEX_RES)

    bake_targets = dual_objs if dual_objs else [o for o in mesh_objs if getattr(o, "type", None) == "MESH"]
    baked = bake_pbr_maps_cycles(
        bake_targets,
        res=bake_res,
        uv_layer_name=chosen_uv,
        bake_ao=True,
        bake_normal=True,
    )
    os.makedirs(out_tex_dir, exist_ok=True)
    written: dict[str, str] = {}
    sizes: dict[str, list[int]] = {}
    key_map = (
        ("albedo", "ColorMap", False),
        ("normal", "NormalMap", True),
        ("roughness", "RoughnessMap", False),
        ("metalness", "MetalnessMap", False),
    )
    for src_k, rbx_k, is_nrm in key_map:
        arr = baked.get(src_k)
        if arr is None:
            continue
        clamped = _resize_image_u8(arr, bake_res, is_normal=is_nrm)
        out_p = _write_png_u8(os.path.join(out_tex_dir, f"{clean}_{rbx_k}.png"), clamped)
        written[rbx_k] = out_p
        sizes[rbx_k] = [int(clamped.shape[1]), int(clamped.shape[0])]

    return {
        "flattened": bool(written),
        "was_dual_uv": bool(is_dual),
        "target_uv": chosen_uv,
        "baked_maps": baked,
        "written": written,
        "sizes": sizes,
    }


def _collapse_mesh_to_single_uv(me: Any, keep_uv_name: str | None) -> str:
    """Keep exactly one UV layer named ``UVMap`` on ``me``, preserving ``keep_uv_name`` coordinates."""
    if not me.uv_layers:
        uv = me.uv_layers.new(name="UVMap")
        me.uv_layers.active = uv
        return uv.name

    chosen = None
    if keep_uv_name and keep_uv_name in me.uv_layers:
        chosen = me.uv_layers[keep_uv_name]
    else:
        for pref in _PREFERRED_GROUND_UVS:
            for uv in me.uv_layers:
                if uv.name.lower() == pref.lower():
                    chosen = uv
                    break
            if chosen is not None:
                break
        if chosen is None:
            chosen = me.uv_layers[0]

    # Remove all other UV layers
    for uv in list(me.uv_layers):
        if uv != chosen:
            me.uv_layers.remove(uv)
    chosen.name = "UVMap"
    me.uv_layers.active = chosen
    chosen.active_render = True
    return chosen.name


# ---------------------------------------------------------------------------
# Blender Separated-File FBX Exporter (Studs Scale + 10k Splitter + Rig)
# ---------------------------------------------------------------------------

def _export_fbx_file(objs: list[Any], fbx_path: str, *, has_armature: bool) -> bool:
    if not objs:
        return False
    os.makedirs(os.path.dirname(os.path.abspath(fbx_path)), exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.context.view_layer.update()
    bpy.ops.export_scene.fbx(
        filepath=os.path.abspath(fbx_path),
        use_selection=True,
        object_types={"ARMATURE", "MESH"} if has_armature else {"MESH"},
        global_scale=1.0,
        apply_unit_scale=False,
        apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z",
        axis_up="Y",
        mesh_smooth_type="FACE",
        use_mesh_modifiers=True,
        use_armature_deform_only=False,
        add_leaf_bones=False,
        bake_anim=False,
        use_custom_props=True,
    )
    return os.path.isfile(fbx_path)


# ---------------------------------------------------------------------------
# Main Public Entry Point
# ---------------------------------------------------------------------------

def emit_roblox_asset(
    name: str,
    mesh_objs: Any,
    out_dir: str,
    textures: dict[str, Any] | None = None,
    lod_objs: Any = None,
    collision_objs: list[Any] | None = None,
    export_fbx: bool = True,
    *,
    armature_objs: list[Any] | None = None,
    source_unit_scale: str = "meters",
    source_normal_y: str = "+Y",
    max_tris_per_mesh: int = ROBLOX_MAX_TRIS_PER_MESH,
    max_tex_res: int = ROBLOX_MAX_TEX_RES,
    flatten_dual_uv: bool = True,
    prebaked_uv_name: str | None = None,
    export_lods_separate: bool = True,
    consolidate_weapon: bool = False,
    max_weapon_groups: int = 8,
) -> dict[str, Any]:
    """Emit a production Roblox Studio asset bundle solving all Roblox Studio constraints.

    Outputs:
      - ``<name>_LOD0.fbx`` (clean render meshes in studs scale, <=10k tris/part, single-UV0 if flattened, + armature if rigged)
      - ``<name>_LOD1.fbx`` .. ``<name>_LOD3.fbx`` (optional separated LOD FBXs)
      - ``<name>_collision.fbx`` (optional separated collision hull FBX)
      - ``textures/<name>_ColorMap.png``, ``NormalMap.png`` (+Y), ``RoughnessMap.png``, ``MetalnessMap.png`` (all <=1024px)
      - ``<name>_SurfaceAppearance.json``
    """
    prof = export_profiles.get_profile("roblox")
    clean = _clean_name(name)
    abs_out = os.path.abspath(out_dir)
    tex_dir = os.path.join(abs_out, "textures")
    os.makedirs(tex_dir, exist_ok=True)
    tex_cap = min(max(64, int(max_tex_res)), ROBLOX_MAX_TEX_RES)
    tri_cap = max(100, int(max_tris_per_mesh))

    if mesh_objs is None:
        base_objs: list[Any] = []
    elif isinstance(mesh_objs, (list, tuple)):
        base_objs = list(mesh_objs)
    else:
        base_objs = [mesh_objs]

    lod_groups, level_names, is_multipart = _group_lod_objects(clean, base_objs, lod_objs, prof)
    effective_lods = [o for lvl in sorted(lod_groups.keys()) for o in lod_groups[lvl]]
    effective_cols = list(collision_objs) if collision_objs is not None else []
    scale_factor = _scale_factor_to_profile(source_unit_scale, prof)

    has_blender_meshes = bpy is not None and any(
        getattr(o, "type", None) == "MESH" for o in (effective_lods + effective_cols)
    )

    # 1. Dual-UV detection & automatic single-UV0 flattening + <=1024px SurfaceAppearance PBR maps
    written_textures: dict[str, str] = {}
    tex_rel: dict[str, str] = {}
    tex_sizes: dict[str, list[int]] = {}
    dual_uv_flattened = False
    flattened_uv_name: str | None = None
    alpha_mode = "Overlay"

    lod0_blender_meshes = [o for o in lod_groups.get(0, []) if getattr(o, "type", None) == "MESH"]
    is_dual_uv = False
    if has_blender_meshes and prebaked_uv_name and textures:
        dual_uv_flattened = True
        flattened_uv_name = prebaked_uv_name
    elif has_blender_meshes and flatten_dual_uv and lod0_blender_meshes:
        is_dual_uv, detected_uv, _dual_list = _detect_dual_uv_objects(lod0_blender_meshes)
        if is_dual_uv:
            flat_res = flatten_dual_uv_to_single_uv(
                lod0_blender_meshes,
                tex_dir,
                clean,
                max_tex_res=tex_cap,
                uv_layer_name=detected_uv,
            )
            if flat_res.get("flattened"):
                dual_uv_flattened = True
                flattened_uv_name = flat_res.get("target_uv")
                for rbx_k, abs_p in (flat_res.get("written") or {}).items():
                    written_textures[rbx_k] = abs_p
                    tex_rel[rbx_k] = f"textures/{os.path.basename(abs_p)}"
                tex_sizes.update(flat_res.get("sizes") or {})

    # Fallback / explicit textures= dict (always clamped to <=1024px and OpenGL +Y normals)
    tex = dict(textures or {})
    if not written_textures and tex:
        albedo_src = _resolve_texture_source(
            tex.get("ColorMap") if "ColorMap" in tex else (tex.get("albedo") if "albedo" in tex else tex.get("base_color"))
        )
        if isinstance(albedo_src, np.ndarray):
            alb_u8 = _resize_image_u8(_as_rgb_or_rgba_u8(albedo_src), tex_cap, is_normal=False)
            if alb_u8.ndim == 3 and alb_u8.shape[2] == 4:
                alpha_mode = "Transparency"
            rel = f"textures/{clean}_ColorMap.png"
            written_textures["ColorMap"] = _write_png_u8(os.path.join(abs_out, rel), alb_u8)
            tex_rel["ColorMap"] = rel
            tex_sizes["ColorMap"] = [int(alb_u8.shape[1]), int(alb_u8.shape[0])]

        normal_src = _resolve_texture_source(tex.get("NormalMap") if "NormalMap" in tex else tex.get("normal"))
        if isinstance(normal_src, np.ndarray):
            nrm_gl = export_profiles.swizzle_normal_y(
                _as_rgb_or_rgba_u8(normal_src, force_rgb=True),
                from_y=source_normal_y,
                to_y=prof.normal_y,
            )
            nrm_u8 = _resize_image_u8(nrm_gl, tex_cap, is_normal=True)
            rel = f"textures/{clean}_NormalMap.png"
            written_textures["NormalMap"] = _write_png_u8(os.path.join(abs_out, rel), nrm_u8)
            tex_rel["NormalMap"] = rel
            tex_sizes["NormalMap"] = [int(nrm_u8.shape[1]), int(nrm_u8.shape[0])]

        orm_src = _resolve_texture_source(tex.get("orm"))
        rough_src = _resolve_texture_source(tex.get("RoughnessMap") if "RoughnessMap" in tex else tex.get("roughness"))
        metal_src = _resolve_texture_source(
            tex.get("MetalnessMap")
            if "MetalnessMap" in tex
            else (tex.get("metalness") if "metalness" in tex else tex.get("metallic"))
        )
        if rough_src is None and isinstance(orm_src, np.ndarray) and orm_src.ndim == 3 and orm_src.shape[2] >= 2:
            rough_src = orm_src[..., 1]
        if metal_src is None and isinstance(orm_src, np.ndarray) and orm_src.ndim == 3 and orm_src.shape[2] >= 3:
            metal_src = orm_src[..., 2]

        if isinstance(rough_src, np.ndarray):
            r_arr = rough_src[..., 0] if rough_src.ndim == 3 else rough_src
            r_u8 = _resize_image_u8(r_arr, tex_cap, is_normal=False)
            rel = f"textures/{clean}_RoughnessMap.png"
            written_textures["RoughnessMap"] = _write_png_u8(os.path.join(abs_out, rel), r_u8)
            tex_rel["RoughnessMap"] = rel
            tex_sizes["RoughnessMap"] = [int(r_u8.shape[1]), int(r_u8.shape[0])]

        if isinstance(metal_src, np.ndarray):
            m_arr = metal_src[..., 0] if metal_src.ndim == 3 else metal_src
            m_u8 = _resize_image_u8(m_arr, tex_cap, is_normal=False)
            rel = f"textures/{clean}_MetalnessMap.png"
            written_textures["MetalnessMap"] = _write_png_u8(os.path.join(abs_out, rel), m_u8)
            tex_rel["MetalnessMap"] = rel
            tex_sizes["MetalnessMap"] = [int(m_u8.shape[1]), int(m_u8.shape[0])]

    # 2. Export separated FBX files in Blender (studs scale + 10k splitter + armature preservation)
    lod0_fbx_path: str | None = None
    lod_fbx_paths: dict[str, str] = {}
    lod_fbx_rels: dict[str, str] = {}
    collision_fbx_path: str | None = None
    collision_fbx_rel: str | None = None
    part_records: list[dict[str, Any]] = []
    armature_records: list[dict[str, Any]] = []
    lod_names_flat: list[str] = []
    col_names: list[str] = []

    if export_fbx and has_blender_meshes:
        scale_mat = Matrix.Scale(scale_factor, 4)
        all_lod_meshes = [o for objs in lod_groups.values() for o in objs if getattr(o, "type", None) == "MESH"]
        linked_arms = _collect_linked_armatures(all_lod_meshes, extra_armatures=armature_objs)

        prev_sel = list(bpy.context.selected_objects)
        prev_act = bpy.context.view_layer.objects.active
        tmp_col = bpy.data.collections.new(f"_parallax_roblox_export_{clean}")
        bpy.context.scene.collection.children.link(tmp_col)
        created_objs: list[Any] = []
        created_meshes: list[Any] = []
        created_arm_datas: list[Any] = []
        created_mats: list[Any] = []
        created_imgs: list[Any] = []

        arm_map: dict[int, Any] = {}
        arm_bone_names: dict[int, set[str]] = {}
        mat_cache: dict[int, Any] = {}
        flattened_mat = None
        stashed_objs: list[tuple[Any, str]] = []
        stashed_meshes: list[tuple[Any, str]] = []

        try:
            is_single_col_plan = len(effective_cols) == 1
            planned_names = [n for lvl in sorted(level_names.keys()) for n in level_names[lvl]]
            planned_names.extend(
                export_profiles.format_collision_name(clean, idx, "roblox", single=is_single_col_plan)
                for idx in range(len(effective_cols))
            )
            stashed_objs, stashed_meshes = _stash_conflicting_names(planned_names)

            if dual_uv_flattened and written_textures:
                flattened_mat, f_imgs = _build_single_uv_pbr_material(f"{clean}_SurfaceAppearance", written_textures)
                created_mats.append(flattened_mat)
                created_imgs.extend(f_imgs)

            for src_arm in linked_arms:
                dup_arm, dup_arm_data = _duplicate_armature_scaled(src_arm, scale_mat, tmp_col)
                created_objs.append(dup_arm)
                created_arm_datas.append(dup_arm_data)
                arm_map[id(src_arm)] = dup_arm
                bnames = {b.name for b in dup_arm_data.bones}
                arm_bone_names[id(src_arm)] = bnames
                bone_details = []
                for b in dup_arm_data.bones:
                    hw = dup_arm.matrix_world @ b.head_local
                    tw = dup_arm.matrix_world @ b.tail_local
                    bone_details.append({
                        "name": b.name,
                        "parent": b.parent.name if b.parent else None,
                        "head_studs": [round(float(hw.x), 5), round(float(hw.z), 5), round(float(-hw.y), 5)],
                        "tail_studs": [round(float(tw.x), 5), round(float(tw.z), 5), round(float(-tw.y), 5)],
                    })
                armature_records.append({
                    "name": dup_arm.name,
                    "bone_count": len(bnames),
                    "bones": sorted(bnames),
                    "bone_details": bone_details,
                })

            for lvl in sorted(lod_groups.keys()):
                if lvl > 0 and not export_lods_separate:
                    continue
                lvl_objs_out: list[Any] = []
                lvl_arms_used: list[Any] = []
                lvl_arm_ids: set[int] = set()
                objs = lod_groups[lvl]
                names = level_names.get(lvl, [])

                for src, target_name in zip(objs, names):
                    if src is None or getattr(src, "type", None) != "MESH":
                        continue
                    dup_me = src.data.copy()
                    dup_me.name = target_name

                    src_is_glass = bool(
                        src.data.materials and all(_is_glass_material(m) for m in src.data.materials if m is not None)
                    )
                    src_has_dual_uv = len(src.data.uv_layers) >= 2

                    if dual_uv_flattened and flattened_mat is not None and not src_is_glass and (
                        src_has_dual_uv or (flattened_uv_name and flattened_uv_name in dup_me.uv_layers)
                    ):
                        _collapse_mesh_to_single_uv(dup_me, flattened_uv_name)
                        dup_me.materials.clear()
                        dup_me.materials.append(flattened_mat)
                    else:
                        if len(dup_me.uv_layers) > 1:
                            _collapse_mesh_to_single_uv(dup_me, dup_me.uv_layers[0].name)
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
                        if id(dup_arm) not in lvl_arm_ids:
                            lvl_arm_ids.add(id(dup_arm))
                            lvl_arms_used.append(dup_arm)

                    # Enforce Roblox 10,000-tri per-MeshPart limit (split ONLY if > tri_cap)
                    if _mesh_tri_count(dup) > tri_cap:
                        pieces = split_mesh_to_tri_budget(dup, max_tris=tri_cap, collection=tmp_col, name_prefix=target_name)
                        # Remove unsplit oversized copy
                        bpy.data.objects.remove(dup, do_unlink=True)
                        bpy.data.meshes.remove(dup_me)
                        for p_obj in pieces:
                            created_objs.append(p_obj)
                            created_meshes.append(p_obj.data)
                            lvl_objs_out.append(p_obj)
                            lod_names_flat.append(p_obj.name)
                            if lvl == 0:
                                p_size, p_ctr = _blender_mesh_studs_bounds(p_obj)
                                part_records.append({
                                    "name": p_obj.name,
                                    "tris": _mesh_tri_count(p_obj),
                                    "uv_count": len(p_obj.data.uv_layers),
                                    "split_from": target_name,
                                    "size_studs": p_size,
                                    "center_studs": p_ctr,
                                    "cframe": p_ctr + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
                                })
                    else:
                        created_objs.append(dup)
                        created_meshes.append(dup_me)
                        lvl_objs_out.append(dup)
                        lod_names_flat.append(dup.name)
                        if lvl == 0:
                            d_size, d_ctr = _blender_mesh_studs_bounds(dup)
                            rec_item: dict[str, Any] = {
                                "name": dup.name,
                                "tris": _mesh_tri_count(dup),
                                "uv_count": len(dup.data.uv_layers),
                                "split_from": None,
                                "size_studs": d_size,
                                "center_studs": d_ctr,
                                "cframe": d_ctr + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
                            }
                            if hasattr(src, "get") and src.get("weapon_subassembly"):
                                rec_item["subassembly_role"] = str(src.get("weapon_subassembly"))
                                rec_item["animated"] = bool(src.get("weapon_animated", False))
                                if src.get("weapon_parent_subassembly"):
                                    rec_item["parent_subassembly"] = str(src.get("weapon_parent_subassembly"))
                            part_records.append(rec_item)

                if lvl == 0 and consolidate_weapon and len(lvl_objs_out) > 1:
                    joined_lvl0 = join_weapon_subassemblies_blender(
                        lvl_objs_out,
                        max_groups=max_weapon_groups,
                        collection=tmp_col,
                        keep_originals=False,
                    )
                    lvl_objs_out = []
                    part_records = []
                    lod_names_flat = []
                    for j_obj in joined_lvl0:
                        if j_obj not in created_objs:
                            created_objs.append(j_obj)
                        if j_obj.data not in created_meshes:
                            created_meshes.append(j_obj.data)
                        if _mesh_tri_count(j_obj) > tri_cap:
                            j_pieces = split_mesh_to_tri_budget(j_obj, max_tris=tri_cap, collection=tmp_col, name_prefix=j_obj.name)
                            sub_role = str(j_obj.get("weapon_subassembly") or j_obj.name)
                            sub_anim = bool(j_obj.get("weapon_animated", False))
                            bpy.data.objects.remove(j_obj, do_unlink=True)
                            for jp in j_pieces:
                                created_objs.append(jp)
                                created_meshes.append(jp.data)
                                lvl_objs_out.append(jp)
                                lod_names_flat.append(jp.name)
                                p_sz, p_ct = _blender_mesh_studs_bounds(jp)
                                part_records.append({
                                    "name": jp.name,
                                    "subassembly_role": sub_role,
                                    "animated": sub_anim,
                                    "tris": _mesh_tri_count(jp),
                                    "uv_count": len(jp.data.uv_layers),
                                    "split_from": sub_role,
                                    "size_studs": p_sz,
                                    "center_studs": p_ct,
                                    "cframe": p_ct + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
                                })
                        else:
                            lvl_objs_out.append(j_obj)
                            lod_names_flat.append(j_obj.name)
                            j_sz, j_ct = _blender_mesh_studs_bounds(j_obj)
                            part_records.append({
                                "name": j_obj.name,
                                "subassembly_role": str(j_obj.get("weapon_subassembly") or j_obj.name),
                                "animated": bool(j_obj.get("weapon_animated", False)),
                                "parent_subassembly": str(j_obj.get("weapon_parent_subassembly") or "") or None,
                                "tris": _mesh_tri_count(j_obj),
                                "uv_count": len(j_obj.data.uv_layers),
                                "split_from": None,
                                "size_studs": j_sz,
                                "center_studs": j_ct,
                                "cframe": j_ct + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
                            })

                if lvl_objs_out:
                    fbx_rel = f"{clean}_LOD{lvl}.fbx"
                    fbx_abs = os.path.join(abs_out, fbx_rel)
                    to_sel = lvl_arms_used + lvl_objs_out
                    if _export_fbx_file(to_sel, fbx_abs, has_armature=bool(lvl_arms_used)):
                        lod_fbx_paths[f"LOD{lvl}"] = fbx_abs
                        lod_fbx_rels[f"LOD{lvl}"] = fbx_rel
                        if lvl == 0:
                            lod0_fbx_path = fbx_abs

            # Separated collision FBX (NEVER mixed into LOD0 FBX!)
            col_export_objs: list[Any] = []
            is_single_col = len(effective_cols) == 1
            for idx, src in enumerate(effective_cols):
                if src is None or getattr(src, "type", None) != "MESH":
                    continue
                target_name = export_profiles.format_collision_name(clean, idx, "roblox", single=is_single_col)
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
                col_export_objs.append(dup)
                col_names.append(target_name)

            if col_export_objs:
                collision_fbx_rel = f"{clean}_collision.fbx"
                col_abs = os.path.join(abs_out, collision_fbx_rel)
                if _export_fbx_file(col_export_objs, col_abs, has_armature=False):
                    collision_fbx_path = col_abs
        finally:
            for obj in created_objs:
                try:
                    if obj.name in bpy.data.objects:
                        bpy.data.objects.remove(obj, do_unlink=True)
                except ReferenceError:
                    pass
            for me in created_meshes:
                try:
                    if me.name in bpy.data.meshes:
                        bpy.data.meshes.remove(me)
                except ReferenceError:
                    pass
            for ad in created_arm_datas:
                try:
                    if ad.name in bpy.data.armatures:
                        bpy.data.armatures.remove(ad)
                except ReferenceError:
                    pass
            for dm in created_mats:
                try:
                    if dm.name in bpy.data.materials:
                        bpy.data.materials.remove(dm)
                except ReferenceError:
                    pass
            for im in created_imgs:
                try:
                    if im.name in bpy.data.images:
                        bpy.data.images.remove(im)
                except ReferenceError:
                    pass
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
    else:
        lod_names_flat = [n for lvl in sorted(level_names.keys()) for n in level_names[lvl]]
        is_single_col = len(effective_cols) == 1
        col_names = [
            export_profiles.format_collision_name(clean, i, prof, single=is_single_col)
            for i in range(len(effective_cols))
        ]
        for lname in level_names.get(0, []):
            part_records.append({
                "name": lname,
                "tris": 0,
                "uv_count": 1,
                "split_from": None,
                "size_studs": [1.0, 1.0, 1.0],
                "center_studs": [0.0, 0.0, 0.0],
                "cframe": [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
            })
        if consolidate_weapon and part_records:
            part_records = consolidate_weapon_subassemblies(part_records, max_groups=max_weapon_groups)
        if armature_objs:
            for a in armature_objs:
                if isinstance(a, dict):
                    armature_records.append(dict(a))
                else:
                    armature_records.append({"name": getattr(a, "name", str(a)), "bone_count": 0, "bones": []})

    # 3. Emit One-Click Roblox Studio XML Model (<AssetName>.rbxmx)
    rbxmx_rel = f"{clean}.rbxmx"
    rbxmx_path = emit_roblox_rbxmx(
        clean,
        part_records,
        tex_rel,
        abs_out,
        bones=armature_records if armature_records else None,
        mesh_file=lod_fbx_rels.get("LOD0") or f"{clean}_LOD0.fbx",
        alpha_mode=alpha_mode,
    )

    # 4. Write <name>_SurfaceAppearance.json manifest
    manifest_rel = f"{clean}_SurfaceAppearance.json"
    manifest_path = os.path.join(abs_out, manifest_rel)
    manifest = generate_roblox_surface_appearance_manifest(
        clean,
        lod0_fbx=lod_fbx_rels.get("LOD0"),
        lod_fbxs=lod_fbx_rels,
        collision_fbx=collision_fbx_rel,
        rbxmx_path=rbxmx_rel,
        textures=tex_rel,
        texture_sizes=tex_sizes,
        scale_factor=scale_factor,
        parts=part_records,
        armatures=armature_records,
        dual_uv_flattened=dual_uv_flattened,
        alpha_mode=alpha_mode,
        max_tris_per_mesh=tri_cap,
        max_tex_res=tex_cap,
    )
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)

    exported_files = [manifest_path, rbxmx_path]
    if lod0_fbx_path:
        exported_files.append(lod0_fbx_path)
    for k, p in sorted(lod_fbx_paths.items()):
        if p and p not in exported_files:
            exported_files.append(p)
    if collision_fbx_path:
        exported_files.append(collision_fbx_path)
    exported_files.extend(written_textures.values())

    ok = (
        os.path.isfile(manifest_path)
        and os.path.isfile(rbxmx_path)
        and (not (export_fbx and has_blender_meshes) or bool(lod0_fbx_path and os.path.isfile(lod0_fbx_path)))
    )
    return {
        "engine": "roblox",
        "profile": prof.to_dict(),
        "name": clean,
        "out_dir": abs_out,
        "fbx_path": lod0_fbx_path,
        "mesh_path": lod0_fbx_path,
        "rbxmx_path": rbxmx_path,
        "lod_fbx_paths": lod_fbx_paths,
        "collision_fbx_path": collision_fbx_path,
        "manifest_path": manifest_path,
        "surface_appearance_path": manifest_path,
        "manifest": manifest,
        "textures": written_textures,
        "texture_sizes": tex_sizes,
        "dual_uv_flattened": bool(dual_uv_flattened),
        "lod_names": lod_names_flat,
        "lod_levels": {f"LOD{lvl}": level_names[lvl] for lvl in sorted(level_names.keys())},
        "is_multipart": bool(is_multipart),
        "collision_names": col_names,
        "armature_names": [a["name"] for a in armature_records],
        "bone_count": sum(int(a.get("bone_count", 0)) for a in armature_records),
        "is_rigged": bool(armature_records),
        "normal_y": prof.normal_y,
        "scale_factor": scale_factor,
        "max_part_tris": max((int(p["tris"]) for p in part_records), default=0),
        "parts": part_records,
        "files": exported_files,
        "ok": bool(ok),
    }


# Convenience alias matching v7 Branch A public naming
emit_roblox = emit_roblox_asset
