"""make_archetypes.py — Universal 15-Family / 28-Variant Offline Procedural 3D Synthesizer (Parallax v7.0).

Eliminates the generic-box collapse of offline `kit make --no-gen` by classifying arbitrary
natural-language prompts into 15 real-world parametric + SDF 3D archetype families with 28+
distinct domain sub-variant silhouettes (plus zero-template `part_graph_composer` OOD synthesis)
and constructing watertight, 100%-quad, 0-ngon, 0-sliver, 100%-sharp/seam-synced, metric-UV'd,
grounded-at-Z=0 multi-part assemblies in Blender 5.2+ using calibrated 24-preset Smart PBR v3
materials.

100% public MIT-safe and 100% Tier 0–1 local CPU compatible (zero GPU or cloud dependencies).

Pure-Python API (importable without Blender for fast unit tests):
  - ``ARCHETYPES`` (tuple of 15 canonical archetype family keys)
  - ``ARCHETYPE_VARIANTS`` (dict mapping each family to its canonical sub-variant silhouettes)
  - ``classify_prompt_archetype(prompt) -> str``
  - ``classify_prompt_variant(prompt, archetype=None) -> str``
  - ``infer_archetype_spec(name, prompt, sizes=None) -> dict``

Blender 5.2+ Builder API:
  - ``build_archetype_asset(spec, collection=None, out_dir=None, wear=0.28, grime=0.22) -> dict``
"""

from __future__ import annotations

import math
import os
import re
import sys
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT = os.path.abspath(os.path.join(_HERE, ".."))
_BLENDER_DIR = os.path.join(_KIT, "blender")
for _p in (_HERE, _BLENDER_DIR):
    if _p not in sys.path and os.path.isdir(_p):
        sys.path.insert(0, _p)

ARCHETYPES: tuple[str, ...] = (
    "bladed_weapon",
    "seating_furniture",
    "ranged_weapon",
    "architectural_arch",
    "vessel_bottle",
    "articulated_hand",
    "industrial_vehicle",
    "optical_instrument",
    "pack_container",
    "street_lamp",
    "pressure_gauge",
    "lantern",
    "cabinet_console",
    "musical_instrument",
    "sculpted_statue",
)

ARCHETYPE_VARIANTS: dict[str, tuple[str, ...]] = {
    "bladed_weapon": ("broadsword", "katana", "battleaxe", "dagger"),
    "seating_furniture": ("tavern_chair", "barstool", "bench", "throne"),
    "ranged_weapon": ("plasma_rifle",),
    "architectural_arch": ("gothic_arch",),
    "vessel_bottle": ("apothecary_bottle", "mug_saucer", "goblet"),
    "articulated_hand": ("robotic_hand",),
    "industrial_vehicle": ("forklift", "motorcycle"),
    "optical_instrument": ("brass_telescope",),
    "pack_container": ("field_backpack",),
    "street_lamp": ("street_lamp",),
    "pressure_gauge": ("pressure_gauge",),
    "lantern": ("oil_lantern",),
    "cabinet_console": ("arcade_cabinet", "jukebox", "vending_machine"),
    "musical_instrument": ("grand_piano",),
    "sculpted_statue": ("dragon_statue", "gargoyle", "statue"),
}

# Ordered priority table: multi-word/compound patterns (e.g. "street lamp") MUST match
# BEFORE shorter fallback nouns (e.g. "lamp" -> lantern).
_CLASSIFIER_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "street_lamp",
        (
            "street lamp",
            "streetlamp",
            "lamppost",
            "lamp post",
            "streetlight",
            "street light",
            "gas lamp",
            "victorian lamp",
            "lamp standard",
        ),
    ),
    (
        "cabinet_console",
        (
            "arcade cabinet",
            "retro arcade",
            "arcade machine",
            "pinball machine",
            "vending machine",
            "snack machine",
            "soda machine",
            "claw machine",
            "game cabinet",
            "cabinet console",
            "jukebox console",
            "arcade",
            "jukebox",
            "vending",
            "kiosk",
        ),
    ),
    (
        "musical_instrument",
        (
            "grand piano",
            "baby grand",
            "concert grand",
            "upright piano",
            "pipe organ",
            "piano",
            "harpsichord",
        ),
    ),
    (
        "sculpted_statue",
        (
            "dragon statue",
            "medieval dragon",
            "stone dragon",
            "bronze dragon",
            "winged dragon",
            "gargoyle statue",
            "stone gargoyle",
            "guardian statue",
            "marble statue",
            "bronze statue",
            "stone sculpture",
            "dragon",
            "gargoyle",
            "statue",
            "sculpture",
            "figurine",
            "bust",
            "chimera",
            "griffin",
        ),
    ),
    (
        "pressure_gauge",
        (
            "pressure gauge",
            "barometer",
            "manometer",
            "dial gauge",
            "vacuum gauge",
            "gauge",
            "dial",
        ),
    ),
    (
        "ranged_weapon",
        (
            "plasma rifle",
            "laser rifle",
            "pulse rifle",
            "assault rifle",
            "sniper rifle",
            "battle rifle",
            "rifle",
            "blaster",
            "carbine",
            "shotgun",
            "pistol",
            "handgun",
            "revolver",
            "submachine gun",
            "smg",
            "raygun",
            "ray gun",
            "musket",
        ),
    ),
    (
        "bladed_weapon",
        (
            "broadsword",
            "longsword",
            "greatsword",
            "shortsword",
            "claymore",
            "gladius",
            "sword",
            "dagger",
            "katana",
            "wakizashi",
            "scimitar",
            "rapier",
            "saber",
            "sabre",
            "cutlass",
            "falchion",
            "blade",
            "battleaxe",
            "battle axe",
            "war axe",
            "bearded axe",
            "halberd",
            "hatchet",
            "axe",
            "cleaver",
            "knife",
        ),
    ),
    (
        "seating_furniture",
        (
            "tavern chair",
            "dining chair",
            "wooden chair",
            "armchair",
            "chair",
            "barstool",
            "bar stool",
            "pub stool",
            "counter stool",
            "stool",
            "bench",
            "throne",
            "taboret",
            "seat",
        ),
    ),
    (
        "architectural_arch",
        (
            "gothic archway",
            "stone archway",
            "pointed arch",
            "archway",
            "arch",
            "portal",
            "doorway",
            "gateway",
            "gate",
        ),
    ),
    (
        "vessel_bottle",
        (
            "apothecary bottle",
            "potion bottle",
            "medicine bottle",
            "wine bottle",
            "coffee mug",
            "mug on saucer",
            "cup and saucer",
            "coffee cup",
            "tea cup",
            "teacup",
            "ceramic mug",
            "wine goblet",
            "golden goblet",
            "silver chalice",
            "bottle",
            "flask",
            "potion",
            "apothecary",
            "vase",
            "jar",
            "amphora",
            "decanter",
            "carafe",
            "jug",
            "vial",
            "flagon",
            "mug",
            "saucer",
            "cup",
            "goblet",
            "chalice",
            "stein",
            "tankard",
            "pitcher",
        ),
    ),
    (
        "articulated_hand",
        (
            "robotic hand",
            "mechanical hand",
            "cybernetic hand",
            "prosthetic hand",
            "bionic hand",
            "armor gauntlet",
            "gauntlet",
            "prosthetic",
            "hand",
        ),
    ),
    (
        "industrial_vehicle",
        (
            "cafe racer",
            "vintage motorcycle",
            "classic motorcycle",
            "racing motorcycle",
            "sport bike",
            "dirt bike",
            "motor bike",
            "forklift",
            "fork lift",
            "lift truck",
            "skid steer",
            "wheel loader",
            "motorcycle",
            "motorbike",
            "chopper",
            "scooter",
            "vespa",
            "moped",
            "loader",
            "tractor",
            "rover",
            "hand truck",
            "cart",
            "bulldozer",
            "excavator",
        ),
    ),
    (
        "optical_instrument",
        (
            "brass telescope",
            "telescope",
            "spyglass",
            "monocular",
            "binoculars",
            "refractor",
            "microscope",
            "spotting scope",
            "scope",
        ),
    ),
    (
        "pack_container",
        (
            "field backpack",
            "leather backpack",
            "backpack",
            "rucksack",
            "knapsack",
            "haversack",
            "satchel",
            "field pack",
            "messenger bag",
            "duffel bag",
            "duffel",
            "bag",
            "pack",
            "crate",
        ),
    ),
    (
        "lantern",
        (
            "oil lantern",
            "hand lantern",
            "field lantern",
            "camp lantern",
            "hurricane lamp",
            "oil lamp",
            "table lamp",
            "desk lamp",
            "lantern",
            "lamp",
            "beacon",
        ),
    ),
)

# Default realistic physical height/length envelopes in millimetres for each archetype
DEFAULT_DIMENSIONS_MM: dict[str, dict[str, float]] = {
    "bladed_weapon": {"height": 1060.0},
    "seating_furniture": {"height": 900.0},
    "ranged_weapon": {"length": 820.0, "height": 265.0},
    "architectural_arch": {"height": 2550.0, "width": 1760.0},
    "vessel_bottle": {"height": 215.0},
    "articulated_hand": {"height": 245.0},
    "industrial_vehicle": {"height": 2080.0, "length": 2350.0},
    "optical_instrument": {"length": 470.0, "height": 95.0},
    "pack_container": {"height": 470.0, "width": 320.0},
    "street_lamp": {"height": 2850.0},
    "pressure_gauge": {"diameter": 110.0, "height": 168.0},
    "lantern": {"height": 285.0},
    "cabinet_console": {"height": 1740.0, "width": 680.0},
    "musical_instrument": {"height": 1560.0, "width": 1480.0, "length": 1860.0},
    "sculpted_statue": {"height": 640.0},
    "mechanical_prop": {"height": 340.0},
}

VARIANT_DIMENSIONS_MM: dict[tuple[str, str], dict[str, float]] = {
    ("bladed_weapon", "katana"): {"height": 1025.0},
    ("bladed_weapon", "battleaxe"): {"height": 865.0},
    ("bladed_weapon", "dagger"): {"height": 395.0},
    ("seating_furniture", "barstool"): {"height": 750.0},
    ("seating_furniture", "bench"): {"height": 460.0, "width": 1220.0},
    ("seating_furniture", "throne"): {"height": 1340.0, "width": 640.0},
    ("vessel_bottle", "mug_saucer"): {"height": 110.0},
    ("vessel_bottle", "goblet"): {"height": 195.0},
    ("industrial_vehicle", "motorcycle"): {"height": 1080.0, "length": 2040.0},
    ("cabinet_console", "arcade_cabinet"): {"height": 1740.0, "width": 680.0},
    ("cabinet_console", "jukebox"): {"height": 1520.0, "width": 780.0},
    ("cabinet_console", "vending_machine"): {"height": 1830.0, "width": 920.0},
    ("musical_instrument", "grand_piano"): {"height": 1560.0, "width": 1480.0, "length": 1860.0},
    ("sculpted_statue", "dragon_statue"): {"height": 640.0},
    ("sculpted_statue", "gargoyle"): {"height": 580.0},
    ("sculpted_statue", "statue"): {"height": 520.0},
}


def _normalize_padded(prompt: str | None) -> str:
    raw = str(prompt or "").strip().lower()
    if not raw:
        return ""
    norm = re.sub(r"[^a-z0-9]+", " ", raw).strip()
    return f" {norm} " if norm else ""


def _matches_any_phrase(padded: str, phrases: tuple[str, ...]) -> bool:
    if not padded:
        return False
    for phrase in phrases:
        if f" {phrase} " in padded:
            return True
    return False


def classify_prompt_archetype(prompt: str | None) -> str:
    """Classify a natural-language asset prompt into one of the 15 canonical archetype families.

    Uses two-pass word-boundary phrase matching in priority order:
      Pass 1: multi-word compound phrases (e.g. ``"street lamp"``, ``"arcade cabinet"``,
              ``"grand piano"``, ``"cafe racer"``) beat shorter single-word nouns!
      Pass 2: single-word domain nouns in priority order.
    Returns ``"mechanical_prop"`` only when no specific domain keyword matches (which then
    routes to ``part_graph_composer`` OOD synthesis with ``fallback=True``).
    """
    padded = _normalize_padded(prompt)
    if not padded:
        return "mechanical_prop"
    # Pass 1: multi-word phrases (longest / highest specificity first)
    for archetype, phrases in _CLASSIFIER_RULES:
        for phrase in phrases:
            if " " in phrase and f" {phrase} " in padded:
                return archetype
    # Pass 2: single-word nouns in canonical priority order
    for archetype, phrases in _CLASSIFIER_RULES:
        for phrase in phrases:
            if " " not in phrase and f" {phrase} " in padded:
                return archetype
    return "mechanical_prop"


def classify_prompt_variant(prompt: str | None, archetype: str | None = None) -> str:
    """Resolve the specific sub-variant silhouette within ``archetype`` for ``prompt``."""
    arch = str(archetype or classify_prompt_archetype(prompt)).strip().lower()
    padded = _normalize_padded(prompt)

    if arch == "bladed_weapon":
        if _matches_any_phrase(padded, ("katana", "wakizashi", "samurai", "tachi", "nodachi", "tanto")):
            return "katana"
        if _matches_any_phrase(padded, ("battleaxe", "battle axe", "war axe", "bearded axe", "halberd", "hatchet", "axe", "cleaver")):
            return "battleaxe"
        if _matches_any_phrase(padded, ("dagger", "dirk", "stiletto", "kunai", "knife", "poignard")):
            return "dagger"
        return "broadsword"

    if arch == "seating_furniture":
        if _matches_any_phrase(padded, ("barstool", "bar stool", "pub stool", "counter stool", "stool", "taboret")):
            return "barstool"
        if _matches_any_phrase(padded, ("bench", "pew", "settee")):
            return "bench"
        if _matches_any_phrase(padded, ("throne", "royal chair", "king chair", "armchair")):
            return "throne"
        return "tavern_chair"

    if arch == "vessel_bottle":
        if _matches_any_phrase(padded, ("mug on saucer", "cup and saucer", "coffee mug", "ceramic mug", "coffee cup", "tea cup", "teacup", "mug", "saucer", "cup")):
            return "mug_saucer"
        if _matches_any_phrase(padded, ("wine goblet", "golden goblet", "silver chalice", "goblet", "chalice", "grail", "stein", "tankard")):
            return "goblet"
        return "apothecary_bottle"

    if arch == "industrial_vehicle":
        if _matches_any_phrase(padded, ("cafe racer", "vintage motorcycle", "classic motorcycle", "racing motorcycle", "sport bike", "dirt bike", "motor bike", "motorcycle", "motorbike", "chopper", "scooter", "vespa", "moped")):
            return "motorcycle"
        return "forklift"

    if arch == "cabinet_console":
        if _matches_any_phrase(padded, ("jukebox", "jukebox console")):
            return "jukebox"
        if _matches_any_phrase(padded, ("vending machine", "snack machine", "soda machine", "vending")):
            return "vending_machine"
        return "arcade_cabinet"

    if arch == "musical_instrument":
        return "grand_piano"

    if arch == "sculpted_statue":
        if _matches_any_phrase(padded, ("gargoyle", "stone gargoyle", "gargoyle statue")):
            return "gargoyle"
        if _matches_any_phrase(padded, ("dragon", "dragon statue", "medieval dragon", "winged dragon", "wyvern", "drake", "chimera", "griffin")):
            return "dragon_statue"
        return "statue"

    if arch in ARCHETYPE_VARIANTS:
        return ARCHETYPE_VARIANTS[arch][0]

    import part_graph_composer as PGC  # noqa: PLC0415

    return str(PGC.analyze_prompt_semantics(prompt)["form_class"])


def infer_archetype_spec(name: str, prompt: str, sizes: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a normalized declarative specification for `build_archetype_asset`."""
    desc = str(prompt or name or "prop").strip()
    desc_low = desc.lower()
    archetype = classify_prompt_archetype(desc)
    variant = classify_prompt_variant(desc, archetype)
    is_fallback = archetype == "mechanical_prop"

    h_mm = float((sizes or {}).get("height", {}).get("mm") or 0.0)
    w_mm = float((sizes or {}).get("width", {}).get("mm") or 0.0)
    l_mm = float((sizes or {}).get("length", {}).get("mm") or 0.0)

    defaults_mm = dict(
        VARIANT_DIMENSIONS_MM.get(
            (archetype, variant),
            DEFAULT_DIMENSIONS_MM.get(archetype, {"height": 340.0}),
        )
    )

    spec: dict[str, Any] = {
        "name": str(name or "asset"),
        "prompt": desc,
        "archetype": archetype,
        "variant": variant,
        "fallback": is_fallback,
        "fallback_mode": "part_graph" if is_fallback else None,
        "unit": "mm",
        "symmetry": "X",
        "requested_sizes_mm": {
            k: round(v, 2)
            for k, v in (("height", h_mm), ("width", w_mm), ("length", l_mm))
            if v > 1.0
        },
        "defaults_mm": defaults_mm,
    }

    if is_fallback:
        import part_graph_composer as PGC  # noqa: PLC0415

        pg = PGC.plan_part_graph(desc, name=spec["name"], sizes=sizes)
        spec["part_graph"] = pg
        spec["defaults_mm"] = {"height": float(pg["semantics"]["default_height_mm"])}
        return spec

    if archetype == "pressure_gauge":
        dia = max(76.0, min(180.0, w_mm if w_mm > 20.0 else 110.0))
        spec.update(
            {
                "dial_diameter_mm": round(dia, 2),
                "dial_label": "BAR / PSI",
                "serial_code": "PG-160",
                "primary_material": "hammered_brass" if "brass" in desc_low else "brushed_titanium",
                "accent_material": "anodized_gunmetal",
            }
        )
    elif archetype == "vessel_bottle":
        if variant == "mug_saucer":
            is_ceramic = not any(k in desc_low for k in ("glass", "crystal", "steel", "brass", "copper"))
            spec["vessel_material"] = "glazed_ceramic" if is_ceramic else "amber_apothecary_glass"
            spec["is_ceramic"] = is_ceramic
        elif variant == "goblet":
            is_ceramic = any(k in desc_low for k in ("ceramic", "clay", "pottery", "stoneware"))
            spec["vessel_material"] = (
                "glazed_ceramic"
                if is_ceramic
                else ("satin_chrome" if any(k in desc_low for k in ("silver", "pewter", "steel")) else "hammered_brass")
            )
            spec["is_ceramic"] = is_ceramic
        else:
            is_ceramic = any(k in desc_low for k in ("ceramic", "porcelain", "clay", "pottery", "stoneware", "terracotta", "vase"))
            spec["vessel_material"] = "glazed_ceramic" if is_ceramic else "amber_apothecary_glass"
            spec["is_ceramic"] = is_ceramic
    elif archetype == "seating_furniture":
        spec["wood_material"] = "varnished_walnut" if any(k in desc_low for k in ("walnut", "mahogany", "polished", "varnished", "dining")) else "weathered_oak"
        spec["footring_material"] = "hammered_brass" if any(k in desc_low for k in ("brass", "gold", "copper")) else "wrought_iron_rust"
    elif archetype == "bladed_weapon":
        spec["guard_material"] = "hammered_brass" if any(k in desc_low for k in ("brass", "gold", "ornate", "royal", "samurai", "katana")) else "forged_steel"
    elif archetype == "ranged_weapon":
        spec["coil_color"] = (1.0, 0.56, 0.10) if any(k in desc_low for k in ("amber", "solar", "orange", "thermal")) else (0.10, 0.86, 1.0)
    elif archetype == "pack_container":
        spec["body_material"] = "worn_leather" if ("leather" in desc_low and "canvas" not in desc_low) else "waxed_canvas"
        spec["strap_material"] = "worn_leather" if spec["body_material"] == "waxed_canvas" else "waxed_canvas"
    elif archetype == "industrial_vehicle":
        if variant == "motorcycle":
            if any(k in desc_low for k in ("olive", "green", "british", "military")):
                spec["tank_material"] = "painted_armor_olive"
            elif any(k in desc_low for k in ("black", "noir", "stealth", "dark")):
                spec["tank_material"] = "matte_anodized_black"
            elif any(k in desc_low for k in ("cream", "white", "ivory")):
                spec["tank_material"] = "baked_enamel_cream"
            else:
                spec["tank_material"] = "industrial_yellow_enamel"
    elif archetype == "musical_instrument":
        spec["case_material"] = "varnished_walnut" if any(k in desc_low for k in ("walnut", "mahogany", "wood", "oak", "cherry")) else "matte_anodized_black"
    elif archetype == "sculpted_statue":
        if any(k in desc_low for k in ("bronze", "brass", "gold", "gilded")):
            spec["statue_material"] = "hammered_brass"
        elif any(k in desc_low for k in ("basalt", "obsidian", "dark", "black", "iron")):
            spec["statue_material"] = "honed_dark_basalt"
        else:
            spec["statue_material"] = "carved_limestone"
    return spec


# ---------------------------------------------------------------------------
# Blender 5.2+ 100%-Quad Geometric Primitives & Material Utilities
# ---------------------------------------------------------------------------

M = 0.001  # millimetres -> metres


def _basis_from_dir(direction: np.ndarray, up_hint=(0.0, 0.0, 1.0)):
    z = np.asarray(direction, dtype=np.float64)
    zn = float(np.linalg.norm(z))
    if zn <= 1e-12:
        z = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        z = z / zn
    up = np.asarray(up_hint, dtype=np.float64)
    if abs(float(np.dot(z, up))) > 0.96:
        up = np.array([1.0, 0.0, 0.0], dtype=np.float64) if abs(z[0]) < 0.9 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    x = np.cross(up, z)
    x /= max(float(np.linalg.norm(x)), 1e-12)
    y = np.cross(z, x)
    y /= max(float(np.linalg.norm(y)), 1e-12)
    return x, y, z


def _apply_smart_mat(obj, mat_tag: str, mat_cache: dict, wear: float = 0.28, grime: float = 0.22):
    import maquette as MQ  # noqa: PLC0415

    mat = MQ._assign_smart_material_to_part(obj, mat_tag, mat_cache=mat_cache, wear=wear, grime=grime)
    obj["maquette_material"] = str(mat_tag)
    return mat


def _apply_emissive_mat(obj, name: str, color_rgb=(0.12, 0.86, 1.0), strength: float = 6.0, mat_cache: dict | None = None):
    import bpy  # noqa: PLC0415

    cache_key = f"__emissive__{name}"
    if mat_cache is not None and cache_key in mat_cache:
        mat = mat_cache[cache_key]
        obj.data.materials.clear()
        obj.data.materials.append(mat)
        return mat

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        r, g, b = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]))
        bsdf.inputs["Base Color"].default_value = (r, g, b, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.18
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = (r, g, b, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = float(strength)
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    if mat_cache is not None:
        mat_cache[cache_key] = mat
    return mat


def _apply_baffle_mat(obj, name: str, mat_cache: dict | None = None):
    import pbr_smart_materials as PSM  # noqa: PLC0415

    cache_key = f"__baffle__{name}"
    if mat_cache is not None and cache_key in mat_cache:
        mat = mat_cache[cache_key]
        obj.data.materials.clear()
        obj.data.materials.append(mat)
        return mat
    mat = PSM.apply_optical_baffle_material(obj, name=name)
    if mat_cache is not None:
        mat_cache[cache_key] = mat
    return mat


def _finalize_bm(bm, name: str, col, sharp_deg: float = 30.0):
    import bmesh  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    obj, _ = DC._finalize_new_object(bm, name, collection=col, sharp_deg=sharp_deg, explicit_sharp_deg=sharp_deg)
    return obj


def _make_beveled_box(
    name: str,
    size_mm,
    center_mm=(0.0, 0.0, 0.0),
    rot_deg=(0.0, 0.0, 0.0),
    bevel_mm: float = 1.6,
    segs: int = 2,
    col=None,
    subdiv_axes: tuple[int, int, int] = (0, 0, 0),
):
    """Build a 100%-quad chamfered rectangular prism in metres."""
    import bmesh  # noqa: PLC0415
    from mathutils import Euler, Matrix  # noqa: PLC0415

    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    sx, sy, sz = (max(0.5, float(v)) * M for v in size_mm)
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=ret["verts"])

    # Optional balanced axial loop cuts on very long beams so adjacent-quad ratios stay clean
    for ax_i, cuts in enumerate(subdiv_axes):
        if cuts > 0:
            bm.edges.ensure_lookup_table()
            ax_edges = []
            for e in bm.edges:
                dv = (e.verts[1].co - e.verts[0].co)
                ln = dv.length
                if ln > 1e-8 and abs(dv[ax_i]) / ln > 0.9:
                    ax_edges.append(e)
            if ax_edges:
                bmesh.ops.subdivide_edges(bm, edges=ax_edges, cuts=int(cuts), use_grid_fill=False)

    bev_u = min(float(bevel_mm) * M, min(sx, sy, sz) * 0.28)
    if bev_u > 1e-6:
        sharp_edges = [e for e in bm.edges if e.calc_face_angle(0.0) > math.radians(35.0)]
        if sharp_edges:
            bmesh.ops.bevel(
                bm,
                geom=sharp_edges,
                offset=bev_u,
                offset_type="OFFSET",
                segments=max(1, int(segs)),
                profile=0.55,
                affect="EDGES",
                clamp_overlap=True,
            )

    rx, ry, rz = (math.radians(float(a)) for a in rot_deg)
    if abs(rx) + abs(ry) + abs(rz) > 1e-8:
        rot_m = Euler((rx, ry, rz), "XYZ").to_matrix().to_4x4()
        bmesh.ops.transform(bm, matrix=rot_m, verts=bm.verts[:])

    cx, cy, cz = (float(v) * M for v in center_mm)
    if abs(cx) + abs(cy) + abs(cz) > 1e-12:
        bmesh.ops.translate(bm, vec=(cx, cy, cz), verts=bm.verts[:])

    return _finalize_bm(bm, name, col)


def _make_tapered_beam(
    name: str,
    p0_mm,
    p1_mm,
    w0_mm: float,
    d0_mm: float,
    w1_mm: float | None = None,
    d1_mm: float | None = None,
    bevel_mm: float = 1.4,
    segs: int = 2,
    up_hint=(0.0, 0.0, 1.0),
    col=None,
):
    """Build a 100%-quad beveled tapered rectangular bar spanning exactly from `p0_mm` to `p1_mm`."""
    import bmesh  # noqa: PLC0415

    p0 = np.asarray(p0_mm, dtype=np.float64) * M
    p1 = np.asarray(p1_mm, dtype=np.float64) * M
    vec = p1 - p0
    length = float(np.linalg.norm(vec))
    if length < 1e-6:
        return _make_beveled_box(name, (w0_mm, d0_mm, 5.0), center_mm=p0_mm, bevel_mm=bevel_mm, segs=segs, col=col)

    ex, ey, ez = _basis_from_dir(vec, up_hint=up_hint)
    hw0 = 0.5 * float(w0_mm) * M
    hd0 = 0.5 * float(d0_mm) * M
    hw1 = 0.5 * float(w0_mm if w1_mm is None else w1_mm) * M
    hd1 = 0.5 * float(d0_mm if d1_mm is None else d1_mm) * M

    bm = bmesh.new()
    corners0 = [
        p0 - hw0 * ex - hd0 * ey,
        p0 + hw0 * ex - hd0 * ey,
        p0 + hw0 * ex + hd0 * ey,
        p0 - hw0 * ex + hd0 * ey,
    ]
    corners1 = [
        p1 - hw1 * ex - hd1 * ey,
        p1 + hw1 * ex - hd1 * ey,
        p1 + hw1 * ex + hd1 * ey,
        p1 - hw1 * ex + hd1 * ey,
    ]
    v0 = [bm.verts.new(tuple(c)) for c in corners0]
    v1 = [bm.verts.new(tuple(c)) for c in corners1]
    bm.faces.new((v0[3], v0[2], v0[1], v0[0]))
    bm.faces.new((v1[0], v1[1], v1[2], v1[3]))
    for k in range(4):
        kn = (k + 1) % 4
        bm.faces.new((v0[k], v0[kn], v1[kn], v1[k]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    min_dim = min(2.0 * hw0, 2.0 * hd0, 2.0 * hw1, 2.0 * hd1, length)
    bev_u = min(float(bevel_mm) * M, min_dim * 0.28)
    if bev_u > 1e-6:
        bmesh.ops.bevel(
            bm,
            geom=bm.edges[:],
            offset=bev_u,
            offset_type="OFFSET",
            segments=max(1, int(segs)),
            profile=0.55,
            affect="EDGES",
            clamp_overlap=True,
        )
    return _finalize_bm(bm, name, col)


def _cap_ring_coons_quad(bm, ring_verts, flip: bool = False, dome_mm: float = 0.0, axis_vec=None):
    """Fill an even boundary ring (multiple of 4, >=8) with a 100%-quad Coons patch (0 fan hubs, 0 n-gons)."""
    n_seg = len(ring_verts)
    if n_seg == 4:
        vs_q = tuple(ring_verts[::-1]) if flip else tuple(ring_verts)
        bm.faces.new(vs_q)
        return
    su = max(1, n_seg // 4)
    sv = max(1, (n_seg // 2) - su)
    pts = np.array([tuple(v.co) for v in ring_verts], dtype=np.float64)
    B = pts[0 : su + 1]
    R = pts[su : su + sv + 1]
    T = pts[su + sv : 2 * su + sv + 1][::-1]
    L = np.vstack([pts[2 * su + sv :], pts[0:1]])[::-1]

    ax = None
    if abs(dome_mm) > 1e-6 and axis_vec is not None:
        ax = np.asarray(axis_vec, dtype=np.float64)
        ax /= max(float(np.linalg.norm(ax)), 1e-12)

    grid: dict[tuple[int, int], Any] = {}
    for ii in range(su + 1):
        grid[(ii, 0)] = ring_verts[ii]
        grid[(ii, sv)] = ring_verts[2 * su + sv - ii]
    for jj in range(1, sv):
        grid[(su, jj)] = ring_verts[su + jj]
        grid[(0, jj)] = ring_verts[(2 * su + 2 * sv - jj) % n_seg]
    for ii in range(1, su):
        s = ii / float(su)
        for jj in range(1, sv):
            t = jj / float(sv)
            pt = (
                (1.0 - t) * B[ii]
                + t * T[ii]
                + (1.0 - s) * L[jj]
                + s * R[jj]
                - (
                    (1.0 - s) * (1.0 - t) * B[0]
                    + s * (1.0 - t) * B[-1]
                    + s * t * T[-1]
                    + (1.0 - s) * t * T[0]
                )
            )
            if ax is not None:
                # Smooth parabolic dome bump (prevents flat_waste coplanar verts when desired)
                bump = math.sin(math.pi * s) * math.sin(math.pi * t) * (float(dome_mm) * M)
                pt = pt + ax * bump
            grid[(ii, jj)] = bm.verts.new((float(pt[0]), float(pt[1]), float(pt[2])))

    for ii in range(su):
        for jj in range(sv):
            vs_q = (grid[(ii, jj)], grid[(ii + 1, jj)], grid[(ii + 1, jj + 1)], grid[(ii, jj + 1)])
            bm.faces.new(vs_q[::-1] if flip else vs_q)


def _make_lathe_quad_solid(
    name: str,
    profile_rz_mm,
    n_seg: int = 24,
    axis="Z",
    center_mm=(0.0, 0.0, 0.0),
    closed_loop: bool = True,
    dome_mm: float = 0.0,
    col=None,
):
    """Build a 100%-quad watertight revolved solid from a 2D `(r_mm, z_mm)` profile."""
    import bmesh  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415

    n_seg = max(8, int(round(n_seg / 4.0) * 4))
    bm = bmesh.new()
    t_ax, b_ax, n_ax = DC._axis_basis(axis)
    orig = np.asarray(center_mm, dtype=np.float64) * M

    rings = []
    for r_mm, z_mm in profile_rz_mm:
        r_u = max(1e-5, float(r_mm) * M)
        z_u = float(z_mm) * M
        ring = []
        for k in range(n_seg):
            ang = 2.0 * math.pi * k / n_seg
            p = orig + (r_u * math.cos(ang)) * t_ax + (r_u * math.sin(ang)) * b_ax + z_u * n_ax
            ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        rings.append(ring)

    m_rings = len(rings)
    limit = m_rings if closed_loop else (m_rings - 1)
    for i in range(limit):
        r0 = rings[i]
        r1 = rings[(i + 1) % m_rings]
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))

    if not closed_loop:
        _cap_ring_coons_quad(bm, rings[-1], flip=False, dome_mm=dome_mm, axis_vec=n_ax)
        _cap_ring_coons_quad(bm, rings[0], flip=True, dome_mm=-dome_mm, axis_vec=n_ax)

    return _finalize_bm(bm, name, col)


def _make_chamfered_cylinder(
    name: str,
    radius_mm: float,
    length_mm: float,
    center_mm=(0.0, 0.0, 0.0),
    axis="Z",
    r2_mm: float | None = None,
    n_seg: int = 16,
    bevel_mm: float = 1.4,
    hollow_ratio: float = 0.0,
    dome_mm: float = 0.6,
    col=None,
):
    """Build a chamfered 100%-quad cylinder or frustum (solid or hollow tube)."""
    r1 = max(1.0, float(radius_mm))
    r2 = r1 if r2_mm is None else max(1.0, float(r2_mm))
    half_h = 0.5 * max(1.0, float(length_mm))
    ch = min(float(bevel_mm), min(r1, r2) * 0.25, half_h * 0.35)

    if hollow_ratio > 0.05:
        ri1 = max(0.5, r1 * float(hollow_ratio))
        ri2 = max(0.5, r2 * float(hollow_ratio))
        chi = min(ch * 0.8, (r1 - ri1) * 0.32, (r2 - ri2) * 0.32)
        prof = [
            (ri1 + chi, -half_h),
            (r1 - ch, -half_h),
            (r1, -half_h + ch),
            (r2, half_h - ch),
            (r2 - ch, half_h),
            (ri2 + chi, half_h),
            (ri2, half_h - chi),
            (ri1, -half_h + chi),
        ]
        return _make_lathe_quad_solid(name, prof, n_seg=n_seg, axis=axis, center_mm=center_mm, closed_loop=True, col=col)

    # Solid chamfered cylinder with balanced intermediate axial ring if long
    prof = [
        (max(0.5, r1 - ch), -half_h),
        (r1, -half_h + ch),
    ]
    wall_h = 2.0 * (half_h - ch)
    circ_step = 2.0 * math.pi * max(r1, r2) / max(n_seg, 8)
    n_ax = max(1, min(6, int(round(wall_h / max(circ_step * 2.2, 1.0)))))
    for i in range(1, n_ax):
        t = i / float(n_ax)
        prof.append((r1 + (r2 - r1) * t, (-half_h + ch) + wall_h * t))
    prof.extend(
        [
            (r2, half_h - ch),
            (max(0.5, r2 - ch), half_h),
        ]
    )
    return _make_lathe_quad_solid(
        name,
        prof,
        n_seg=n_seg,
        axis=axis,
        center_mm=center_mm,
        closed_loop=False,
        dome_mm=dome_mm,
        col=col,
    )


def _make_loft_solid(name: str, sections_mm, cap_ends: bool = True, dome_mm: float = 0.0, col=None):
    """Build a 100%-quad watertight loft across ordered 3D cross-section rings (same vertex count)."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    rings = []
    for sec in sections_mm:
        ring = [bm.verts.new((float(p[0]) * M, float(p[1]) * M, float(p[2]) * M)) for p in sec]
        rings.append(ring)

    n_u = len(rings[0])
    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for k in range(n_u):
            kn = (k + 1) % n_u
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))

    if cap_ends:
        # Compute approximate end axes for optional subtle crown
        p_s0 = np.mean([[v.co.x, v.co.y, v.co.z] for v in rings[0]], axis=0)
        p_s1 = np.mean([[v.co.x, v.co.y, v.co.z] for v in rings[1]], axis=0)
        p_e0 = np.mean([[v.co.x, v.co.y, v.co.z] for v in rings[-2]], axis=0)
        p_e1 = np.mean([[v.co.x, v.co.y, v.co.z] for v in rings[-1]], axis=0)
        _cap_ring_coons_quad(bm, rings[-1], flip=False, dome_mm=dome_mm, axis_vec=(p_e1 - p_e0))
        _cap_ring_coons_quad(bm, rings[0], flip=True, dome_mm=-dome_mm, axis_vec=(p_s1 - p_s0))

    return _finalize_bm(bm, name, col)


def _chamfered_rect_ring_2d(hw: float, hd: float, ch: float) -> list[tuple[float, float]]:
    """Return an 8-point CCW chamfered rectangle cross-section in local (x, y) mm."""
    c = min(float(ch), hw * 0.42, hd * 0.42)
    return [
        (-hw + c, -hd),
        (hw - c, -hd),
        (hw, -hd + c),
        (hw, hd - c),
        (hw - c, hd),
        (-hw + c, hd),
        (-hw, hd - c),
        (-hw, -hd + c),
    ]


def _make_curved_loft(
    name: str,
    centers_mm,
    hw_list,
    hd_list,
    ch_mm: float = 1.5,
    up_hint=(0.0, 1.0, 0.0),
    col=None,
):
    """Loft a 4-point rectangular cross-section along a 3D centerline curve and apply a clean
    2-segment physical chamfer bevel (100% pure quads, 0 irregular cap quads, 0 slivers)."""
    import bmesh  # noqa: PLC0415

    pts = [np.asarray(p, dtype=np.float64) for p in centers_mm]
    n_pts = len(pts)
    bm = bmesh.new()
    rings = []
    min_dim = 1e9

    for i in range(n_pts):
        if i == 0:
            tang = pts[1] - pts[0]
        elif i == n_pts - 1:
            tang = pts[-1] - pts[-2]
        else:
            tang = pts[i + 1] - pts[i - 1]
        ex, ey, _ez = _basis_from_dir(tang, up_hint=up_hint)
        hw = float(hw_list[i]) if isinstance(hw_list, (list, tuple, np.ndarray)) else float(hw_list)
        hd = float(hd_list[i]) if isinstance(hd_list, (list, tuple, np.ndarray)) else float(hd_list)
        min_dim = min(min_dim, 2.0 * hw, 2.0 * hd)
        corners = [
            pts[i] - hw * ex - hd * ey,
            pts[i] + hw * ex - hd * ey,
            pts[i] + hw * ex + hd * ey,
            pts[i] - hw * ex + hd * ey,
        ]
        rings.append([bm.verts.new((float(c[0]) * M, float(c[1]) * M, float(c[2]) * M)) for c in corners])

    for i in range(n_pts - 1):
        r0, r1 = rings[i], rings[i + 1]
        for k in range(4):
            kn = (k + 1) % 4
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))

    bm.faces.new((rings[0][3], rings[0][2], rings[0][1], rings[0][0]))
    bm.faces.new((rings[-1][0], rings[-1][1], rings[-1][2], rings[-1][3]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    # Bevel ONLY the 4 longitudinal spine chains + 8 end-cap boundary edges (NEVER interior bend rings!)
    bev_u = min(float(ch_mm) * M, max(0.3, min_dim) * 0.28 * M)
    if bev_u > 1e-6:
        bm.edges.ensure_lookup_table()
        bevel_edges = []
        seen_e = set()
        for i in range(n_pts - 1):
            for k in range(4):
                e = bm.edges.get((rings[i][k], rings[i + 1][k]))
                if e is not None and e not in seen_e:
                    seen_e.add(e)
                    bevel_edges.append(e)
        for end_ring in (rings[0], rings[-1]):
            for k in range(4):
                e = bm.edges.get((end_ring[k], end_ring[(k + 1) % 4]))
                if e is not None and e not in seen_e:
                    seen_e.add(e)
                    bevel_edges.append(e)
        if bevel_edges:
            bmesh.ops.bevel(
                bm,
                geom=bevel_edges,
                offset=bev_u,
                offset_type="OFFSET",
                segments=2,
                profile=0.55,
                affect="EDGES",
                clamp_overlap=True,
            )
    return _finalize_bm(bm, name, col)


def _make_smooth_lens_disk(name: str, radius_mm: float, thickness_mm: float, center_mm, axis="-Y", col=None):
    """Build a 100%-quad Catmull-Clark subdivided biconvex optical glass lens (0 irregular caps, 0 flat waste!)."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415
    import rbx_subd_kit as SK  # noqa: PLC0415

    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    (col or bpy.context.scene.collection).objects.link(obj)
    sub = obj.modifiers.new("LensSubd", "SUBSURF")
    sub.levels = 2
    sub.render_levels = 2
    sub.subdivision_type = "CATMULL_CLARK"
    SK._apply_evaluated_mesh(obj)

    t_ax, b_ax, n_ax = DC._axis_basis(axis)
    orig = np.asarray(center_mm, dtype=np.float64) * M
    r_u = float(radius_mm) * M
    h_u = 0.5 * float(thickness_mm) * M
    # Map unit cube-sphere cleanly into circular biconvex lens oriented along `axis`
    coords = np.array([tuple(v.co) for v in obj.data.vertices], dtype=np.float64)
    rad_max = max(float(np.max(np.linalg.norm(coords, axis=1))), 1e-6)
    for v in obj.data.vertices:
        p = np.array([v.co.x, v.co.y, v.co.z], dtype=np.float64) / rad_max
        wp = orig + (p[0] * r_u) * t_ax + (p[1] * r_u) * b_ax + (p[2] * h_u) * n_ax
        v.co.x, v.co.y, v.co.z = float(wp[0]), float(wp[1]), float(wp[2])
    obj.data.update()
    return obj


def _ground_and_scale_assembly(parts: list, target_height_mm: float | None = None, target_length_mm: float | None = None):
    """Ground assembly cleanly at Z = 0.0 and optionally apply uniform origin-anchored scaling.

    Because every vertex is scaled uniformly around `(0, 0, 0)` (NEVER per-part), all
    seated contacts and flush joints stay mathematically intact with zero floating drift.
    """
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    if not parts:
        return
    bpy.context.view_layer.update()

    # Compute exact world bounds from mesh vertices
    mins = np.array([1e9, 1e9, 1e9], dtype=np.float64)
    maxs = np.array([-1e9, -1e9, -1e9], dtype=np.float64)
    for o in parts:
        mw = o.matrix_world
        for v in o.data.vertices:
            wp = mw @ v.co
            mins = np.minimum(mins, (wp.x, wp.y, wp.z))
            maxs = np.maximum(maxs, (wp.x, wp.y, wp.z))

    # Ground at Z = 0.0 by translating object locations uniformly (exact rigid shift)
    dz = -float(mins[2])
    if abs(dz) > 1e-7:
        for o in parts:
            o.location.z += dz
        mins[2] = 0.0
        maxs[2] += dz

    # Optional gentle bounded uniform scale around base origin (0, 0, 0) if user/dossier specifies size
    cur_h_mm = float(maxs[2] - mins[2]) * 1000.0
    cur_l_mm = float(max(maxs[0] - mins[0], maxs[1] - mins[1])) * 1000.0
    scale_f = 1.0
    if target_height_mm and target_height_mm > 10.0 and cur_h_mm > 1.0:
        scale_f = float(target_height_mm) / cur_h_mm
    elif target_length_mm and target_length_mm > 10.0 and cur_l_mm > 1.0:
        scale_f = float(target_length_mm) / cur_l_mm

    # Clamp uniform scale to [0.60, 1.55] so physical chamfers & shadow gaps remain within craft tolerances
    scale_f = max(0.60, min(1.55, scale_f))
    if abs(scale_f - 1.0) > 0.03:
        for o in parts:
            # Bake uniform scale directly into vertex coordinates & location around (0, 0, 0)
            o.location = Vector((o.location.x * scale_f, o.location.y * scale_f, o.location.z * scale_f))
            for v in o.data.vertices:
                v.co.x *= scale_f
                v.co.y *= scale_f
                v.co.z *= scale_f
            o.data.update()
    bpy.context.view_layer.update()


# ---------------------------------------------------------------------------
# Archetype 1: Bladed Weapon (Broadsword / Katana / Battleaxe / Dagger)
# ---------------------------------------------------------------------------

def _build_bladed_katana(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Authentic Samurai Katana standing upright on Kashira pommel cap at Z=0:
    oval Kashira cap, diamond-wrapped Tsuka handle with Fuchi collar & menuki ornaments,
    pierced circular Tsuba handguard, Seppa washer, tapered brass Habaki collar, and
    curved single-edge sori shinogi-zukuri blade tapering to a sharp kissaki point."""
    parts = []
    gap = 0.65
    guard_mat = spec.get("guard_material", "hammered_brass")

    def _sori_y(z_mm: float) -> float:
        """Subtle traditional katana sori curvature along +Y (spine bends gently rearward)."""
        t = max(0.0, (z_mm - 120.0) / 905.0)
        return 26.0 * (t * t)

    # 1. Kashira pommel end-cap (Z: 0..17 mm, oval chamfered hollow collar)
    kashira = _make_lathe_quad_solid(
        "Katana_Kashira_Cap",
        [(6.0, 0.0), (14.2, 0.0), (15.8, 1.8), (15.8, 15.0), (14.2, 17.0), (6.0, 17.0)],
        n_seg=20,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    for v in kashira.data.vertices:
        v.co.x *= 0.68
    kashira.data.update()
    _apply_smart_mat(kashira, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(kashira)

    # 2. Tsuka diamond-wrapped oval hilt (Z: 17.7..268 mm) with 10 tsuka-ito wrap ridges
    tsuka_secs = []
    n_wraps = 10
    z_t0, z_t1 = 17.7, 268.0
    n_pts_ts = n_wraps * 2 + 1
    for i in range(n_pts_ts):
        s = i / float(n_pts_ts - 1)
        zc = z_t0 + s * (z_t1 - z_t0)
        yc = _sori_y(zc)
        is_ridge = (i % 2 == 1)
        rx = 11.4 if is_ridge else 9.8
        ry = 16.4 if is_ridge else 14.6
        ring = []
        for k in range(12):
            ang = 2.0 * math.pi * k / 12.0
            # Subtle diamond faceted waist along X/Y for authentic tsuka-ito rhythm
            diam = 1.06 if (k % 3 == 0 and is_ridge) else 1.0
            ring.append((rx * diam * math.cos(ang), yc + ry * diam * math.sin(ang), zc))
        tsuka_secs.append(ring)
    tsuka = _make_loft_solid("Katana_Tsuka_Handle", tsuka_secs, cap_ends=True, dome_mm=0.6, col=col)
    _apply_smart_mat(tsuka, "vulcanite_leatherette", mat_cache, wear, grime)
    parts.append(tsuka)

    # Twin small brass Menuki ornaments seated on Tsuka flanks
    for side, sx, mz in (("R", 1.0, 108.0), ("L", -1.0, 168.0)):
        menuki = _make_beveled_box(
            f"Katana_Menuki_Boss_{side}",
            (4.5, 11.0, 18.0),
            center_mm=(sx * (11.5 + gap + 2.2), _sori_y(mz), mz),
            bevel_mm=0.8,
            segs=2,
            col=col,
        )
        _apply_smart_mat(menuki, "hammered_brass", mat_cache, wear, grime)
        parts.append(menuki)

    # 3. Fuchi upper handle collar (Z: 268.7..284 mm)
    y_fuchi = _sori_y(276.0)
    fuchi = _make_lathe_quad_solid(
        "Katana_Fuchi_Collar",
        [(7.2, 268.7), (15.6, 268.7), (17.0, 270.3), (17.0, 282.4), (15.6, 284.0), (7.2, 284.0)],
        n_seg=20,
        axis="Z",
        center_mm=(0.0, y_fuchi, 0.0),
        closed_loop=True,
        col=col,
    )
    for v in fuchi.data.vertices:
        v.co.x *= 0.70
    fuchi.data.update()
    _apply_smart_mat(fuchi, guard_mat, mat_cache, wear, grime)
    parts.append(fuchi)

    # 4. Pierced Circular Tsuba Handguard (Z: 284.7..292.7 mm):
    #    Outer bevelled circular rim + central seppa-dai collar + 4 radial pierced-openwork spokes!
    tz_c = 288.7
    y_tsuba = _sori_y(tz_c)
    tsuba_rim = _make_chamfered_cylinder(
        "Katana_Tsuba_Rim",
        radius_mm=43.0,
        length_mm=8.0,
        center_mm=(0.0, y_tsuba, tz_c),
        axis="Z",
        n_seg=28,
        bevel_mm=1.4,
        hollow_ratio=0.78,
        col=col,
    )
    _apply_smart_mat(tsuba_rim, guard_mat, mat_cache, wear, grime)
    parts.append(tsuba_rim)

    tsuba_hub = _make_chamfered_cylinder(
        "Katana_Tsuba_Hub_Collar",
        radius_mm=18.5,
        length_mm=7.4,
        center_mm=(0.0, y_tsuba, tz_c),
        axis="Z",
        n_seg=20,
        bevel_mm=1.1,
        hollow_ratio=0.56,
        col=col,
    )
    _apply_smart_mat(tsuba_hub, guard_mat, mat_cache, wear, grime)
    parts.append(tsuba_hub)

    for ki, ang_deg in enumerate((0.0, 90.0, 180.0, 270.0)):
        ang = math.radians(ang_deg)
        ca, sa = math.cos(ang), math.sin(ang)
        spoke = _make_tapered_beam(
            f"Katana_Tsuba_Spoke_{ki + 1}",
            (18.5 * ca, y_tsuba + 18.5 * sa, tz_c),
            (33.2 * ca, y_tsuba + 33.2 * sa, tz_c),
            w0_mm=7.0,
            d0_mm=5.6,
            w1_mm=9.0,
            d1_mm=6.2,
            bevel_mm=0.9,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(spoke, guard_mat, mat_cache, wear, grime)
        parts.append(spoke)

    # 5. Brass Seppa washer + Tapered Habaki blade collar (Z: 293.4..325.5 mm)
    seppa = _make_chamfered_cylinder(
        "Katana_Seppa_Washer",
        radius_mm=17.5,
        length_mm=3.6,
        center_mm=(0.0, _sori_y(295.2), 295.2),
        axis="Z",
        n_seg=20,
        bevel_mm=0.6,
        hollow_ratio=0.58,
        col=col,
    )
    for v in seppa.data.vertices:
        v.co.x *= 0.68
    seppa.data.update()
    _apply_smart_mat(seppa, "hammered_brass", mat_cache, wear, grime)
    parts.append(seppa)

    habaki = _make_tapered_beam(
        "Katana_Habaki_Collar",
        (0.0, _sori_y(297.7), 297.7),
        (0.0, _sori_y(325.5), 325.5),
        w0_mm=14.2,
        d0_mm=34.0,
        w1_mm=11.4,
        d1_mm=30.5,
        bevel_mm=1.2,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(habaki, "hammered_brass", mat_cache, wear, grime)
    parts.append(habaki)

    # 6. Curved Single-Edge Sori Shinogi-Zukuri Blade (Z: 326.2..1025 mm)
    #    8-point asymmetric single-edge section: beveled mune spine (+Y), shinogi flank ridge, sharp ha edge (-Y)
    def _katana_blade_sec(z_mm: float, yc: float, half_t: float, depth_y: float) -> list[tuple[float, float, float]]:
        y_edge = yc - depth_y * 0.54  # sharp cutting edge (-Y)
        y_shin = yc + depth_y * 0.16  # shinogi ridge
        y_mune = yc + depth_y * 0.46  # flat/peaked spine (+Y)
        edge_x = max(0.55, half_t * 0.18)
        mune_x = max(1.1, half_t * 0.72)
        return [
            (-edge_x, y_edge, z_mm),
            (edge_x, y_edge, z_mm),
            (half_t, y_shin, z_mm),
            (mune_x, y_mune, z_mm),
            (0.0, y_mune + half_t * 0.32, z_mm),
            (-mune_x, y_mune, z_mm),
            (-half_t, y_shin, z_mm),
            (-half_t * 0.56, y_edge + depth_y * 0.34, z_mm),
        ]

    bz0, bz1 = 326.2, 1020.0
    n_st = 16
    b_secs = []
    for i in range(n_st):
        s = i / float(n_st - 1)
        zc = bz0 + s * (bz1 - bz0)
        yc = _sori_y(zc)
        if s <= 0.88:
            ht = 4.4 - 1.1 * (s / 0.88)
            dy = 30.0 - 5.5 * (s / 0.88)
        else:
            # Classic angled kissaki point sweeping toward spine (+Y)
            u = (s - 0.88) / 0.12
            ht = 3.3 * (1.0 - 0.52 * u)
            dy = 24.5 * (1.0 - 0.78 * (u ** 1.15))
            yc += 9.5 * u
        b_secs.append(_katana_blade_sec(zc, yc, max(1.3, ht), max(5.2, dy)))
    tip_sec = _katana_blade_sec(bz1 + 5.0, _sori_y(bz1) + 11.8, 1.0, 3.0)
    blade = _make_loft_solid("Katana_Curved_Sori_Blade", b_secs + [tip_sec], cap_ends=True, dome_mm=0.6, col=col)
    _apply_smart_mat(blade, "polished_blade_steel", mat_cache, wear, grime)
    parts.append(blade)

    return parts


def _build_bladed_battleaxe(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Medieval bearded battleaxe standing upright on steel pommel at Z=0:
    weighted steel pommel, leather lower grip, tapered oak haft, riveted steel eye socket,
    swept bearded crescent blade, rear hammer poll, and finial spike."""
    parts = []
    gap = 0.7

    # 1. Weighted steel pommel cap (Z: 0..42 mm)
    pommel = _make_lathe_quad_solid(
        "Axe_Steel_Pommel",
        [(7.0, 0.0), (19.0, 0.0), (21.5, 3.0), (21.5, 24.0), (17.5, 38.0), (16.0, 42.0), (7.0, 42.0)],
        n_seg=16,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(pommel, "forged_steel", mat_cache, wear, grime)
    parts.append(pommel)

    # 2. Ribbed lower leather grip (Z: 42.7..240 mm) + twin brass grip bands
    grip = _make_chamfered_cylinder(
        "Axe_Leather_Grip",
        radius_mm=18.0,
        r2_mm=17.5,
        length_mm=197.0,
        center_mm=(0.0, 0.0, 141.2),
        n_seg=16,
        bevel_mm=1.6,
        hollow_ratio=0.52,
        col=col,
    )
    for v in grip.data.vertices:
        v.co.y *= 0.82
    grip.data.update()
    _apply_smart_mat(grip, "worn_leather", mat_cache, wear, grime)
    parts.append(grip)

    for bi, bz in enumerate((56.0, 228.0)):
        band = _make_chamfered_cylinder(
            f"Axe_Grip_Collar_{bi + 1}",
            radius_mm=19.8,
            length_mm=11.0,
            center_mm=(0.0, 0.0, bz),
            n_seg=16,
            bevel_mm=1.0,
            hollow_ratio=0.80,
            col=col,
        )
        for v in band.data.vertices:
            v.co.y *= 0.82
        band.data.update()
        _apply_smart_mat(band, "hammered_brass", mat_cache, wear, grime)
        parts.append(band)

    # 3. Tapered hardwood haft (Z: 240.5..792 mm)
    haft = _make_tapered_beam(
        "Axe_Wood_Haft",
        (0.0, 0.0, 240.5),
        (0.0, 0.0, 792.0),
        w0_mm=32.0,
        d0_mm=26.0,
        w1_mm=40.0,
        d1_mm=30.0,
        bevel_mm=2.6,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(haft, "weathered_oak", mat_cache, wear, grime)
    parts.append(haft)

    # 4. Riveted forged-steel eye socket collar (Z: 642..768 mm) + brass cheek rivets
    socket = _make_beveled_box(
        "Axe_Head_Socket_Collar",
        (56.0, 44.0, 124.0),
        center_mm=(0.0, 0.0, 705.0),
        bevel_mm=2.4,
        segs=2,
        col=col,
    )
    _apply_smart_mat(socket, "forged_steel", mat_cache, wear, grime)
    parts.append(socket)

    for ri, rz in enumerate((674.0, 736.0)):
        rivet = _make_chamfered_cylinder(
            f"Axe_Socket_Rivet_{ri + 1}",
            radius_mm=5.2,
            length_mm=48.0,
            center_mm=(0.0, 0.0, rz),
            axis="Y",
            n_seg=12,
            bevel_mm=0.8,
            hollow_ratio=0.40,
            col=col,
        )
        _apply_smart_mat(rivet, "hammered_brass", mat_cache, wear, grime)
        parts.append(rivet)

    # 5. Swept Bearded Curved Axe Blade (+X side, X: 28.8..198 mm, Z: 562..804 mm)
    #    100%-quad loft expanding vertically as it sweeps outward and downward into a classic Viking/medieval beard!
    blade_secs = []
    n_bx = 9
    for i in range(n_bx):
        s = i / float(n_bx - 1)
        xc = 28.8 + s * 168.0
        # Top horn rises smoothly to 804 mm; lower beard sweeps dramatically down to 562 mm!
        z_top = 758.0 + 46.0 * (s ** 1.35)
        z_bot = 656.0 - 94.0 * (s ** 1.25)
        z_mid = 0.5 * (z_top + z_bot)
        half_t = 14.5 * (1.0 - 0.84 * (s ** 0.85))
        edge_t = max(1.4, half_t)
        # 8-point bevelled lens profile in (Y, Z) at station X = xc
        dz = 0.5 * (z_top - z_bot)
        ring = [
            (xc, -edge_t * 0.45, z_bot),
            (xc, edge_t * 0.45, z_bot),
            (xc, edge_t, z_mid - dz * 0.62),
            (xc, edge_t * 1.06, z_mid + dz * 0.62),
            (xc, edge_t * 0.45, z_top),
            (xc, -edge_t * 0.45, z_top),
            (xc, -edge_t * 1.06, z_mid + dz * 0.62),
            (xc, -edge_t, z_mid - dz * 0.62),
        ]
        blade_secs.append(ring)
    axe_blade = _make_loft_solid("Axe_Bearded_Blade", blade_secs, cap_ends=True, dome_mm=0.7, col=col)
    _apply_smart_mat(axe_blade, "polished_blade_steel", mat_cache, wear, grime)
    parts.append(axe_blade)

    # 6. Rear forged-steel war-hammer poll (-X side) + top finial spire
    poll = _make_tapered_beam(
        "Axe_Rear_Hammer_Poll",
        (-28.8, 0.0, 708.0),
        (-96.0, 0.0, 708.0),
        w0_mm=34.0,
        d0_mm=44.0,
        w1_mm=24.0,
        d1_mm=28.0,
        bevel_mm=2.0,
        segs=2,
        up_hint=(0.0, 0.0, 1.0),
        col=col,
    )
    _apply_smart_mat(poll, "forged_steel", mat_cache, wear, grime)
    parts.append(poll)

    finial = _make_tapered_beam(
        "Axe_Top_Finial_Spike",
        (0.0, 0.0, 792.8),
        (0.0, 0.0, 865.0),
        w0_mm=28.0,
        d0_mm=24.0,
        w1_mm=6.0,
        d1_mm=6.0,
        bevel_mm=1.2,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(finial, "forged_steel", mat_cache, wear, grime)
    parts.append(finial)

    return parts


def _build_bladed_dagger(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Compact double-edged leaf-blade dagger with curved quillons (Z: 0..395 mm)."""
    parts = []
    guard_mat = spec.get("guard_material", "hammered_brass")

    pommel = _make_lathe_quad_solid(
        "Dagger_Pommel",
        [(5.0, 0.0), (12.0, 0.0), (15.5, 7.0), (16.5, 16.0), (13.0, 26.0), (10.5, 31.0), (5.0, 31.0)],
        n_seg=16,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(pommel, guard_mat, mat_cache, wear, grime)
    parts.append(pommel)

    grip = _make_chamfered_cylinder(
        "Dagger_Wrapped_Grip",
        radius_mm=12.2,
        r2_mm=13.2,
        length_mm=90.0,
        center_mm=(0.0, 0.0, 76.8),
        n_seg=16,
        bevel_mm=1.4,
        hollow_ratio=0.52,
        col=col,
    )
    for v in grip.data.vertices:
        v.co.y *= 0.78
    grip.data.update()
    _apply_smart_mat(grip, "worn_leather", mat_cache, wear, grime)
    parts.append(grip)

    grip_col = _make_chamfered_cylinder(
        "Dagger_Guard_Collar",
        radius_mm=14.2,
        length_mm=6.2,
        center_mm=(0.0, 0.0, 125.6),
        n_seg=16,
        bevel_mm=1.0,
        hollow_ratio=0.60,
        col=col,
    )
    _apply_smart_mat(grip_col, guard_mat, mat_cache, wear, grime)
    parts.append(grip_col)

    # Curved sweeping quillons crossguard
    q_pts, q_hw, q_hd = [], [], []
    for i in range(9):
        u = -1.0 + 2.0 * (i / 8.0)
        q_pts.append((u * 66.0, 0.0, 137.0 + 14.0 * (u * u)))
        q_hw.append(7.5 - 2.2 * (u * u))
        q_hd.append(9.0 - 2.5 * (u * u))
    guard = _make_curved_loft("Dagger_Curved_Quillons", q_pts, q_hw, q_hd, ch_mm=1.0, up_hint=(0.0, 1.0, 0.0), col=col)
    _apply_smart_mat(guard, guard_mat, mat_cache, wear, grime)
    parts.append(guard)

    ricasso = _make_beveled_box("Dagger_Ricasso_Collar", (34.0, 13.0, 11.0), center_mm=(0.0, 0.0, 149.8), bevel_mm=1.0, segs=2, col=col)
    _apply_smart_mat(ricasso, guard_mat, mat_cache, wear, grime)
    parts.append(ricasso)

    # Leaf-shaped waisted double-edged blade (Z: 156..395 mm)
    secs = []
    for i in range(13):
        s = i / 12.0
        zc = 156.0 + s * 234.0
        # Subtle waist at s=0.22, gentle leaf swell at s=0.55, keen taper to tip
        leaf = 1.0 - 0.14 * math.sin(math.pi * min(1.0, s / 0.40)) + 0.18 * math.sin(math.pi * max(0.0, (s - 0.25) / 0.55))
        taper = 1.0 if s < 0.65 else max(0.14, 1.0 - ((s - 0.65) / 0.35) ** 1.15)
        hw = max(3.0, 18.0 * leaf * taper)
        hd = max(1.4, 4.6 * (1.0 - 0.62 * s))
        et = max(0.6, hd * 0.22)
        secs.append([
            (-hw, -et, zc),
            (0.0, -hd, zc),
            (hw, -et, zc),
            (hw, et, zc),
            (0.0, hd, zc),
            (-hw, et, zc),
            (-hw * 0.52, hd * 0.65, zc),
            (-hw * 0.52, -hd * 0.65, zc),
        ])
    tip = [(-1.8, -0.5, 395.0), (0.0, -1.1, 395.0), (1.8, -0.5, 395.0), (1.8, 0.5, 395.0), (0.0, 1.1, 395.0), (-1.8, 0.5, 395.0), (-1.0, 0.8, 395.0), (-1.0, -0.8, 395.0)]
    blade = _make_loft_solid("Dagger_Leaf_Blade", secs + [tip], cap_ends=True, dome_mm=0.5, col=col)
    _apply_smart_mat(blade, "polished_blade_steel", mat_cache, wear, grime)
    parts.append(blade)

    return parts


def _build_bladed_weapon(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Dispatch bladed_weapon sub-variants (`katana`, `battleaxe`, `dagger`, default `broadsword`)."""
    variant = str(spec.get("variant") or "broadsword").strip().lower()
    if variant == "katana":
        return _build_bladed_katana(spec, col, mat_cache, wear, grime)
    if variant == "battleaxe":
        return _build_bladed_battleaxe(spec, col, mat_cache, wear, grime)
    if variant == "dagger":
        return _build_bladed_dagger(spec, col, mat_cache, wear, grime)

    # Default: Medieval broadsword standing upright on pommel at Z=0
    parts = []
    guard_mat = spec.get("guard_material", "forged_steel")

    # 1. Stepped weighted brass/steel pommel (Z: 0..64 mm, chamfered inner & outer rims -> 0 razor edges!)
    pommel_prof = [
        (6.7, 0.0),
        (13.5, 0.0),
        (15.2, 1.7),
        (23.5, 16.0),
        (25.0, 26.0),
        (25.0, 38.0),
        (21.0, 48.0),
        (15.0, 56.0),
        (14.0, 62.2),
        (12.2, 64.0),
        (6.7, 64.0),
        (5.5, 62.8),
        (5.5, 48.0),
        (5.5, 24.0),
        (5.5, 1.2),
    ]
    pommel = _make_lathe_quad_solid("Sword_Pommel", pommel_prof, n_seg=16, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(pommel, "hammered_brass", mat_cache, wear, grime)
    parts.append(pommel)

    # 2. Lower pommel collar ring (Z: 64.8..76.8 mm, 0.8mm crisp shadow gap)
    col_low = _make_chamfered_cylinder(
        "Sword_Pommel_Collar",
        radius_mm=15.5,
        length_mm=12.0,
        center_mm=(0.0, 0.0, 70.8),
        n_seg=16,
        bevel_mm=1.2,
        hollow_ratio=0.68,
        col=col,
    )
    _apply_smart_mat(col_low, "hammered_brass", mat_cache, wear, grime)
    parts.append(col_low)

    # 3. Ribbed leather-wrapped ergonomic oval grip (Z: 77.6..238 mm, chamfered inner & outer rims -> 0 razor edges!)
    grip_prof = []
    z0_g, z1_g = 77.6, 238.0
    n_ribs = 7
    grip_prof.append((8.7, z0_g))
    grip_prof.append((12.4, z0_g))
    grip_prof.append((13.8, z0_g + 1.8))
    for i in range(n_ribs):
        t0 = i / float(n_ribs)
        t1 = (i + 0.5) / float(n_ribs)
        t2 = (i + 1.0) / float(n_ribs)
        za = z0_g + 4.0 + (z1_g - z0_g - 8.0) * t0
        zm = z0_g + 4.0 + (z1_g - z0_g - 8.0) * t1
        zb = z0_g + 4.0 + (z1_g - z0_g - 8.0) * t2
        swell = 1.0 + 0.14 * math.sin(math.pi * t1)
        grip_prof.append((13.4 * swell, za))
        grip_prof.append((15.0 * swell, zm))
        if i == n_ribs - 1:
            grip_prof.append((13.4 * swell, zb))
    grip_prof.extend([
        (13.8, z1_g - 1.8),
        (12.4, z1_g),
        (8.7, z1_g),
        (7.5, z1_g - 1.2),
        (7.5, 196.0),
        (7.5, 156.0),
        (7.5, 116.0),
        (7.5, z0_g + 1.2),
    ])
    grip = _make_lathe_quad_solid("Sword_Wrapped_Grip", grip_prof, n_seg=16, axis="Z", closed_loop=True, col=col)
    for v in grip.data.vertices:
        v.co.y *= 0.80
    grip.data.update()
    _apply_smart_mat(grip, "worn_leather", mat_cache, wear, grime)
    parts.append(grip)

    # 4. Upper grip bolster collar (Z: 238.8..250.8 mm)
    col_hi = _make_chamfered_cylinder(
        "Sword_Guard_Collar",
        radius_mm=16.8,
        length_mm=12.0,
        center_mm=(0.0, 0.0, 244.8),
        n_seg=16,
        bevel_mm=1.2,
        hollow_ratio=0.66,
        col=col,
    )
    _apply_smart_mat(col_hi, "hammered_brass", mat_cache, wear, grime)
    parts.append(col_hi)

    # 5. Chamfered curved crossguard (centered at Z = 266 mm, spanning X in [-112, +112] mm)
    cg_pts = []
    cg_hw = []
    cg_hd = []
    n_cg = 9
    for i in range(n_cg):
        u = -1.0 + 2.0 * (i / float(n_cg - 1))  # -1..+1
        x = u * 112.0
        z = 264.0 + 13.0 * (u * u)
        cg_pts.append((x, 0.0, z))
        thick_z = 14.0 - 5.0 * (u * u) + (2.5 if abs(u) > 0.82 else 0.0)
        thick_y = 14.5 - 4.0 * (u * u) + (2.0 if abs(u) > 0.82 else 0.0)
        cg_hw.append(thick_z)
        cg_hd.append(thick_y)
    crossguard = _make_curved_loft("Sword_Crossguard", cg_pts, cg_hw, cg_hd, ch_mm=1.2, up_hint=(0.0, 1.0, 0.0), col=col)
    _apply_smart_mat(crossguard, guard_mat, mat_cache, wear, grime)
    parts.append(crossguard)

    # 6. Central guard ecusson / rain-guard boss (Z: 253..282 mm, framing guard-to-blade junction)
    boss = _make_beveled_box("Sword_Guard_Boss", (58.0, 32.0, 24.0), center_mm=(0.0, 0.0, 266.0), bevel_mm=1.4, segs=2, col=col)
    _apply_smart_mat(boss, guard_mat, mat_cache, wear, grime)
    parts.append(boss)

    # 6b. Twin ornamental brass grip divider rings (adds multi-tier micro bevels & medieval hilt detail!)
    for ri, rz in enumerate((126.0, 186.0)):
        gring = _make_chamfered_cylinder(
            f"Sword_Grip_Ring_{ri + 1}",
            radius_mm=16.8,
            length_mm=7.5,
            center_mm=(0.0, 0.0, rz),
            n_seg=20,
            bevel_mm=0.65,
            hollow_ratio=0.78,
            col=col,
        )
        for v in gring.data.vertices:
            v.co.y *= 0.82
        gring.data.update()
        _apply_smart_mat(gring, "hammered_brass", mat_cache, wear, grime)
        parts.append(gring)

    # 6c. Chamfered ricasso collar / rain-guard flange seating blade cleanly into crossguard!
    ricasso = _make_beveled_box("Sword_Ricasso_Collar", (60.0, 18.0, 14.0), center_mm=(0.0, 0.0, 285.7), bevel_mm=1.1, segs=2, col=col)
    _apply_smart_mat(ricasso, "hammered_brass", mat_cache, wear, grime)
    parts.append(ricasso)

    # 7. Tapered double-edge diamond-section blade with central fuller groove (Z: 293.4..1055 mm)
    # 12-point honed cross-section loft (0 slivers, 0 cap fans, clean bevels!)
    def _blade_section(z_mm: float, hw: float, hd: float, fuller_depth: float) -> list[tuple[float, float, float]]:
        fw = hw * 0.42
        edge_t = max(0.75, min(1.35, hd * 0.24))
        fd = max(hd * 0.66, hd - fuller_depth)
        return [
            (-hw, -edge_t, z_mm),
            (-fw, -hd, z_mm),
            (-fw * 0.45, -fd, z_mm),
            (fw * 0.45, -fd, z_mm),
            (fw, -hd, z_mm),
            (hw, -edge_t, z_mm),
            (hw, edge_t, z_mm),
            (fw, hd, z_mm),
            (fw * 0.45, fd, z_mm),
            (-fw * 0.45, fd, z_mm),
            (-fw, hd, z_mm),
            (-hw, edge_t, z_mm),
        ]

    blade_z0 = 293.4
    blade_z1 = 1055.0
    blade_len = blade_z1 - blade_z0
    blade_secs = []
    n_st = 15
    for i in range(n_st):
        s = i / float(n_st - 1)
        z_cur = blade_z0 + s * blade_len
        if s <= 0.78:
            hw = 28.0 - 5.5 * (s / 0.78)
            hd = 6.2 - 1.4 * (s / 0.78)
        else:
            u = (s - 0.78) / 0.22
            hw = 22.5 * (1.0 - 0.76 * (u ** 1.2))
            hd = 4.8 * (1.0 - 0.52 * (u ** 1.1))
        if 0.08 <= s <= 0.74:
            f_env = math.sin(math.pi * (s - 0.08) / 0.66)
            fuller_d = 1.45 * (f_env ** 0.5)
        else:
            fuller_d = 0.0
        blade_secs.append(_blade_section(z_cur, max(5.4, hw), max(2.2, hd), fuller_d))

    base_ring = _blade_section(blade_z0 - 1.2, 24.0, 4.6, 0.0)
    tip_ring = _blade_section(blade_z1 + 4.5, 2.8, 1.4, 0.0)
    blade = _make_loft_solid("Sword_Fullered_Blade", [base_ring] + blade_secs + [tip_ring], cap_ends=True, dome_mm=0.8, col=col)
    _apply_smart_mat(blade, "polished_blade_steel", mat_cache, wear, grime)
    parts.append(blade)

    return parts


# ---------------------------------------------------------------------------
# Archetype 2: Seating Furniture (Tavern Chair / Barstool / Bench / Throne)
# ---------------------------------------------------------------------------

def _build_seating_barstool(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Tall round-seat backless oak tavern barstool (~750 mm height):
    thick turned bevelled wooden seat disc, under-seat apron hub, 4 splayed tapered legs
    with brass foot ferrules, circular iron/brass footring with 4 mounting brackets, and
    upper cross-brace stretchers."""
    parts = []
    wood = spec.get("wood_material", "weathered_oak")
    ring_mat = spec.get("footring_material", "wrought_iron_rust")
    gap = 0.7

    # 1. Thick round bevelled seat disc (Z: 706..750 mm, radius 182 mm; subtle dished top & hollow recess underside!)
    seat_prof = [
        (46.0, 706.0),
        (170.0, 706.0),
        (178.0, 710.0),
        (182.0, 720.0),
        (182.0, 738.0),
        (174.0, 747.0),
        (160.0, 750.0),
        (100.0, 748.0),
        (46.0, 745.5),
        (46.0, 726.0),
    ]
    seat = _make_lathe_quad_solid("Barstool_Round_Seat", seat_prof, n_seg=28, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(seat, wood, mat_cache, wear, grime)
    parts.append(seat)

    # Central flush seat button plug closing the inner dished well cleanly (0 flat waste!)
    seat_core = _make_smooth_lens_disk(
        "Barstool_Seat_Center_Plug",
        radius_mm=45.2,
        thickness_mm=10.0,
        center_mm=(0.0, 0.0, 743.0),
        axis="Z",
        col=col,
    )
    _apply_smart_mat(seat_core, wood, mat_cache, wear, grime)
    parts.append(seat_core)

    # 2. Under-seat circular oak apron hub (Z: 660..705.3 mm, radius 132 mm)
    apron = _make_chamfered_cylinder(
        "Barstool_Apron_Hub",
        radius_mm=132.0,
        length_mm=45.0,
        center_mm=(0.0, 0.0, 682.6),
        axis="Z",
        n_seg=24,
        bevel_mm=2.2,
        hollow_ratio=0.68,
        col=col,
    )
    _apply_smart_mat(apron, wood, mat_cache, wear, grime)
    parts.append(apron)

    # 3. 4 Splayed tapered oak legs + grounded brass foot ferrules (Z: 0..655 mm)
    r_top = 104.0
    r_bot = 204.0
    leg_z0 = 29.0
    leg_z1 = 654.5
    z_ring = 250.0
    t_ring = (z_ring - leg_z0) / (leg_z1 - leg_z0)
    r_at_ring = r_bot + (r_top - r_bot) * t_ring  # ~168.5 mm

    for ki, ang_deg in enumerate((45.0, 135.0, 225.0, 315.0)):
        ang = math.radians(ang_deg)
        ca, sa = math.cos(ang), math.sin(ang)
        # Grounded brass ferrule foot cap (Z: 0..25.3 mm)
        ferrule = _make_chamfered_cylinder(
            f"Barstool_Foot_Ferrule_{ki + 1}",
            radius_mm=19.0,
            r2_mm=17.5,
            length_mm=25.3,
            center_mm=(r_bot * ca, r_bot * sa, 12.65),
            axis="Z",
            n_seg=16,
            bevel_mm=1.4,
            hollow_ratio=0.42,
            col=col,
        )
        _apply_smart_mat(ferrule, "hammered_brass", mat_cache, wear, grime)
        parts.append(ferrule)

        # Tapered splayed wooden leg rising from ferrule cleanly into apron hub
        leg = _make_tapered_beam(
            f"Barstool_Splayed_Leg_{ki + 1}",
            (r_bot * ca, r_bot * sa, leg_z0),
            (r_top * ca, r_top * sa, leg_z1),
            w0_mm=30.0,
            d0_mm=30.0,
            w1_mm=40.0,
            d1_mm=40.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 1.0, 0.0),
            col=col,
        )
        _apply_smart_mat(leg, wood, mat_cache, wear, grime)
        parts.append(leg)

        # Radial iron/brass footring bracket collar seating footring cleanly onto leg
        brkt = _make_chamfered_cylinder(
            f"Barstool_Footring_Mount_Collar_{ki + 1}",
            radius_mm=11.0,
            length_mm=26.0,
            center_mm=((r_at_ring + 16.0) * ca, (r_at_ring + 16.0) * sa, z_ring),
            axis=(ca, sa, 0.0),
            n_seg=12,
            bevel_mm=1.0,
            hollow_ratio=0.40,
            col=col,
        )
        _apply_smart_mat(brkt, ring_mat, mat_cache, wear, grime)
        parts.append(brkt)

    # 4. Circular Iron/Brass Footring surrounding all 4 legs (Z: 239..261 mm)
    r_fr_outer = r_at_ring + 36.0
    footring = _make_chamfered_cylinder(
        "Barstool_Footring",
        radius_mm=r_fr_outer,
        length_mm=20.0,
        center_mm=(0.0, 0.0, z_ring),
        axis="Z",
        n_seg=32,
        bevel_mm=2.2,
        hollow_ratio=0.89,
        col=col,
    )
    _apply_smart_mat(footring, ring_mat, mat_cache, wear, grime)
    parts.append(footring)

    # 5. Upper wooden X-brace stretchers at Z = 515 mm (between opposite legs, strictly non-intersecting!)
    z_str = 515.0
    t_str = (z_str - leg_z0) / (leg_z1 - leg_z0)
    r_str = r_bot + (r_top - r_bot) * t_str - 31.0
    for si, (ang_deg, z_off) in enumerate(((45.0, -14.0), (135.0, 14.0))):
        ang = math.radians(ang_deg)
        ca, sa = math.cos(ang), math.sin(ang)
        brace = _make_tapered_beam(
            f"Barstool_Upper_Brace_{si + 1}",
            (-r_str * ca, -r_str * sa, z_str + z_off),
            (r_str * ca, r_str * sa, z_str + z_off),
            w0_mm=22.0,
            d0_mm=22.0,
            bevel_mm=1.6,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(brace, wood, mat_cache, wear, grime)
        parts.append(brace)

    return parts


def _build_seating_bench(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Wide two-seat tavern plank bench with A-frame trestle legs and wedged through-stretcher (~1220x380x460 mm)."""
    parts = []
    wood = spec.get("wood_material", "weathered_oak")
    gap = 0.8

    # 1. Twin full-width beveled oak seat planks (Z: 422..460 mm)
    for idx, sy in enumerate((-96.0, 96.0)):
        plank = _make_beveled_box(
            f"Bench_Seat_Plank_{idx + 1}",
            (1220.0, 188.0, 38.0),
            center_mm=(0.0, sy, 441.0),
            bevel_mm=3.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(plank, wood, mat_cache, wear, grime)
        parts.append(plank)

    # Under-seat apron beam spanning between trestles
    apron = _make_beveled_box(
        "Bench_Under_Apron",
        (810.0, 48.0, 56.0),
        center_mm=(0.0, 0.0, 422.0 - gap - 28.0),
        bevel_mm=2.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(apron, wood, mat_cache, wear, grime)
    parts.append(apron)

    # 2. Twin A-frame trestle leg assemblies at X = ±440 mm
    for side, sx in (("R", 1.0), ("L", -1.0)):
        tx = sx * 440.0
        # Grounded trestle foot skid (Z: 0..48 mm)
        skid = _make_beveled_box(
            f"Bench_Trestle_Foot_{side}",
            (64.0, 368.0, 48.0),
            center_mm=(tx, 0.0, 24.0),
            bevel_mm=2.8,
            segs=2,
            col=col,
        )
        _apply_smart_mat(skid, wood, mat_cache, wear, grime)
        parts.append(skid)

        # Top cross-bearer under seat planks (Z: 374..421.2 mm)
        bearer = _make_beveled_box(
            f"Bench_Trestle_Bearer_{side}",
            (62.0, 344.0, 47.0),
            center_mm=(tx, 0.0, 397.7),
            bevel_mm=2.4,
            segs=2,
            col=col,
        )
        _apply_smart_mat(bearer, wood, mat_cache, wear, grime)
        parts.append(bearer)

        # Twin angled trestle leg uprights connecting foot skid to top bearer
        for leg_s, ly_b, ly_t in (("F", -128.0, -96.0), ("R", 128.0, 96.0)):
            leg = _make_tapered_beam(
                f"Bench_Trestle_Leg_{side}_{leg_s}",
                (tx, ly_b, 52.8),
                (tx, ly_t, 368.5),
                w0_mm=54.0,
                d0_mm=46.0,
                w1_mm=48.0,
                d1_mm=44.0,
                bevel_mm=2.4,
                segs=2,
                up_hint=(1.0, 0.0, 0.0),
                col=col,
            )
            _apply_smart_mat(leg, wood, mat_cache, wear, grime)
            parts.append(leg)

        # Wedged end tenon peg outside trestle
        peg = _make_beveled_box(
            f"Bench_Stretcher_Wedge_{side}",
            (22.0, 26.0, 52.0),
            center_mm=(sx * 484.0, 0.0, 178.0),
            bevel_mm=1.6,
            segs=2,
            col=col,
        )
        _apply_smart_mat(peg, "hammered_brass", mat_cache, wear, grime)
        parts.append(peg)

    # 3. Central full-length lower mortise stretcher beam linking both trestles
    stretcher = _make_beveled_box(
        "Bench_Lower_Stretcher",
        (812.0, 38.0, 56.0),
        center_mm=(0.0, 0.0, 178.0),
        bevel_mm=2.2,
        segs=2,
        col=col,
    )
    _apply_smart_mat(stretcher, wood, mat_cache, wear, grime)
    parts.append(stretcher)

    return parts


def _build_seating_throne(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """High-backed carved oak/walnut royal throne with armrests, brass finials, and leather backrest (~1340 mm H)."""
    parts = []
    wood = spec.get("wood_material", "varnished_walnut")
    gap = 0.8

    # 1. Stepped grounded base runners & 4 carved square legs (Z: 0..430 mm)
    leg_x, leg_yf, leg_yr = 262.0, -235.0, 235.0
    for side, sx in (("R", 1.0), ("L", -1.0)):
        runner = _make_beveled_box(
            f"Throne_Base_Runner_{side}",
            (72.0, 550.0, 36.0),
            center_mm=(sx * leg_x, 0.0, 18.0),
            bevel_mm=2.6,
            segs=2,
            col=col,
        )
        _apply_smart_mat(runner, wood, mat_cache, wear, grime)
        parts.append(runner)

        for ln, ly in (("Front", leg_yf), ("Rear", leg_yr)):
            leg = _make_beveled_box(
                f"Throne_Leg_{ln}_{side}",
                (62.0, 62.0, 392.0),
                center_mm=(sx * leg_x, ly, 36.8 + 196.0),
                bevel_mm=2.6,
                segs=2,
                col=col,
            )
            _apply_smart_mat(leg, wood, mat_cache, wear, grime)
            parts.append(leg)

    # Front & side lower apron stretchers
    f_apron = _make_beveled_box("Throne_Front_Apron", (460.0, 32.0, 74.0), center_mm=(0.0, leg_yf, 390.0), bevel_mm=2.0, segs=2, col=col)
    _apply_smart_mat(f_apron, wood, mat_cache, wear, grime)
    parts.append(f_apron)

    # 2. Thick beveled throne seat deck + embossed leather seat cushion (Z: 430..515 mm)
    seat_deck = _make_beveled_box("Throne_Seat_Deck", (610.0, 556.0, 44.0), center_mm=(0.0, 0.0, 452.0), bevel_mm=3.0, segs=2, col=col)
    _apply_smart_mat(seat_deck, wood, mat_cache, wear, grime)
    parts.append(seat_deck)

    cushion = _make_beveled_box("Throne_Seat_Cushion", (505.0, 452.0, 40.0), center_mm=(0.0, -8.0, 494.8), bevel_mm=3.8, segs=2, col=col)
    _apply_smart_mat(cushion, "worn_leather", mat_cache, wear, grime)
    parts.append(cushion)

    # 3. Carved Armrests supported by turned front armrest posts (Z: 475..735 mm)
    for side, sx in (("R", 1.0), ("L", -1.0)):
        arm_post = _make_tapered_beam(
            f"Throne_Arm_Post_{side}",
            (sx * leg_x, leg_yf + 16.0, 474.8),
            (sx * leg_x, leg_yf + 16.0, 696.0),
            w0_mm=44.0,
            d0_mm=44.0,
            w1_mm=38.0,
            d1_mm=38.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 1.0, 0.0),
            col=col,
        )
        _apply_smart_mat(arm_post, wood, mat_cache, wear, grime)
        parts.append(arm_post)

        armrest = _make_beveled_box(
            f"Throne_Armrest_{side}",
            (66.0, 418.0, 38.0),
            center_mm=(sx * leg_x, -12.0, 716.0),
            bevel_mm=3.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(armrest, wood, mat_cache, wear, grime)
        parts.append(armrest)

    # 4. Tall high-backed stiles (Z: 475..1260 mm) + ornate brass finial crowns (Z: 1261..1342 mm)
    for side, sx in (("R", 1.0), ("L", -1.0)):
        stile = _make_beveled_box(
            f"Throne_Back_Stile_{side}",
            (64.0, 64.0, 784.0),
            center_mm=(sx * leg_x, leg_yr, 474.8 + 392.0),
            bevel_mm=2.8,
            segs=2,
            col=col,
        )
        _apply_smart_mat(stile, wood, mat_cache, wear, grime)
        parts.append(stile)

        finial = _make_lathe_quad_solid(
            f"Throne_Brass_Finial_{side}",
            [(8.0, 1259.6), (22.0, 1259.6), (26.0, 1272.0), (16.0, 1288.0), (24.0, 1308.0), (16.0, 1328.0), (8.0, 1340.0)],
            n_seg=16,
            axis="Z",
            center_mm=(sx * leg_x, leg_yr, 0.0),
            closed_loop=True,
            col=col,
        )
        _apply_smart_mat(finial, "hammered_brass", mat_cache, wear, grime)
        parts.append(finial)

    # 5. Tall paneled backrest + leather upholstery panel + stepped carved crest pediment
    back_panel = _make_beveled_box("Throne_Back_Panel", (458.0, 38.0, 695.0), center_mm=(0.0, leg_yr, 845.0), bevel_mm=2.4, segs=2, col=col)
    _apply_smart_mat(back_panel, wood, mat_cache, wear, grime)
    parts.append(back_panel)

    back_pad = _make_beveled_box("Throne_Back_Upholstery", (386.0, 22.0, 585.0), center_mm=(0.0, leg_yr - 19.0 - gap - 11.0, 845.0), bevel_mm=3.2, segs=2, col=col)
    _apply_smart_mat(back_pad, "worn_leather", mat_cache, wear, grime)
    parts.append(back_pad)

    crest_low = _make_beveled_box("Throne_Crest_Rail", (458.0, 56.0, 68.0), center_mm=(0.0, leg_yr, 1228.0), bevel_mm=2.6, segs=2, col=col)
    _apply_smart_mat(crest_low, wood, mat_cache, wear, grime)
    parts.append(crest_low)

    crest_crown = _make_beveled_box(
        "Throne_Crown_Pediment",
        (320.0, 46.0, 52.0),
        center_mm=(0.0, leg_yr, 1262.8 + 26.0),
        bevel_mm=2.6,
        segs=2,
        col=col,
    )
    _apply_smart_mat(crest_crown, "hammered_brass", mat_cache, wear, grime)
    parts.append(crest_crown)

    crest_apex = _make_beveled_box(
        "Throne_Crown_Apex",
        (180.0, 38.0, 26.0),
        center_mm=(0.0, leg_yr, 1315.8 + 13.0),
        bevel_mm=2.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(crest_apex, "hammered_brass", mat_cache, wear, grime)
    parts.append(crest_apex)

    return parts


def _build_seating_furniture(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Dispatch seating_furniture sub-variants (`barstool`, `bench`, `throne`, default `tavern_chair`)."""
    variant = str(spec.get("variant") or "tavern_chair").strip().lower()
    if variant == "barstool":
        return _build_seating_barstool(spec, col, mat_cache, wear, grime)
    if variant == "bench":
        return _build_seating_bench(spec, col, mat_cache, wear, grime)
    if variant == "throne":
        return _build_seating_throne(spec, col, mat_cache, wear, grime)

    # Default: Grounded wooden tavern chair
    parts = []
    wood = spec.get("wood_material", "weathered_oak")
    gap = 0.7

    seat_z_bot = 430.0
    seat_h = 34.0
    seat_z_top = seat_z_bot + seat_h  # 464 mm
    seat_w = 450.0
    seat_d = 435.0

    leg_x = 182.0
    leg_yf = -172.0
    leg_yr = 172.0

    # 1. Contoured beveled tavern plank seat (3 joined bevel-grooved oak planks for real joinery!)
    plank_d = (seat_d - 2.0 * gap) / 3.0
    for idx in range(3):
        py = -seat_d * 0.5 + plank_d * 0.5 + idx * (plank_d + gap)
        # Subtle front plank lip rounding + slightly narrower rear plank taper
        pw = seat_w if idx == 0 else (seat_w - 8.0 * idx)
        plank = _make_beveled_box(
            f"Chair_Seat_Plank_{idx + 1}",
            (pw, plank_d, seat_h),
            center_mm=(0.0, py, seat_z_bot + seat_h * 0.5),
            bevel_mm=3.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(plank, wood, mat_cache, wear, grime)
        parts.append(plank)

    # 2. Under-seat apron frame rails (seat tightly against seat underside & between legs!)
    apron_h = 46.0
    apron_zc = seat_z_bot - gap - apron_h * 0.5
    apron_f = _make_beveled_box(
        "Chair_Apron_Front",
        (2.0 * leg_x - 46.0 - 2.0 * gap, 22.0, apron_h),
        center_mm=(0.0, leg_yf + 4.0, apron_zc),
        bevel_mm=1.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(apron_f, wood, mat_cache, wear, grime)
    parts.append(apron_f)

    apron_r = _make_beveled_box(
        "Chair_Apron_Rear",
        (2.0 * leg_x - 46.0 - 2.0 * gap, 22.0, apron_h),
        center_mm=(0.0, leg_yr - 4.0, apron_zc),
        bevel_mm=1.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(apron_r, wood, mat_cache, wear, grime)
    parts.append(apron_r)

    for side, sx in (("R", 1.0), ("L", -1.0)):
        apron_s = _make_beveled_box(
            f"Chair_Apron_Side_{side}",
            (22.0, (leg_yr - leg_yf) - 46.0 - 2.0 * gap, apron_h),
            center_mm=(sx * (leg_x - 4.0), 0.0, apron_zc),
            bevel_mm=1.0,
            segs=2,
            col=col,
        )
        _apply_smart_mat(apron_s, wood, mat_cache, wear, grime)
        parts.append(apron_s)

    # 3. 4 Chamfered tapered oak legs (Z: 0 -> seat_z_bot - gap, slight outward tavern splay!)
    for side, sx in (("R", 1.0), ("L", -1.0)):
        # Front leg: gently splayed outward at floor for authentic tavern stance
        fl = _make_tapered_beam(
            f"Chair_Leg_Front_{side}",
            (sx * (leg_x + 14.0), leg_yf - 12.0, 0.0),
            (sx * leg_x, leg_yf, seat_z_bot - gap),
            w0_mm=34.0,
            d0_mm=34.0,
            w1_mm=44.0,
            d1_mm=44.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 1.0, 0.0),
            col=col,
        )
        _apply_smart_mat(fl, wood, mat_cache, wear, grime)
        parts.append(fl)

        # Rear leg: Z: 0 -> seat_z_bot - gap
        rl = _make_tapered_beam(
            f"Chair_Leg_Rear_{side}",
            (sx * (leg_x + 10.0), leg_yr + 16.0, 0.0),
            (sx * leg_x, leg_yr, seat_z_bot - gap),
            w0_mm=36.0,
            d0_mm=36.0,
            w1_mm=44.0,
            d1_mm=44.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 1.0, 0.0),
            col=col,
        )
        _apply_smart_mat(rl, wood, mat_cache, wear, grime)
        parts.append(rl)

    # 4. Side & Front Stretchers connecting the legs cleanly at Z = 155 mm & 185 mm
    # Interpolate leg centerlines at stretcher height so joints seat flush within 0.7mm!
    def _lerp_leg_x(x_bot, x_top, z):
        t = z / (seat_z_bot - gap)
        return x_bot + (x_top - x_bot) * t

    def _lerp_leg_y(y_bot, y_top, z):
        t = z / (seat_z_bot - gap)
        return y_bot + (y_top - y_bot) * t

    z_str_side = 155.0
    z_str_front = 185.0
    for side, sx in (("R", 1.0), ("L", -1.0)):
        xf = sx * _lerp_leg_x(leg_x + 14.0, leg_x, z_str_side)
        yf = _lerp_leg_y(leg_yf - 12.0, leg_yf, z_str_side)
        xr = sx * _lerp_leg_x(leg_x + 10.0, leg_x, z_str_side)
        yr = _lerp_leg_y(leg_yr + 16.0, leg_yr, z_str_side)
        st_s = _make_tapered_beam(
            f"Chair_Stretcher_Side_{side}",
            (xf, yf + 20.0 + gap, z_str_side),
            (xr, yr - 20.0 - gap, z_str_side),
            w0_mm=24.0,
            d0_mm=28.0,
            bevel_mm=1.8,
            segs=2,
            col=col,
        )
        _apply_smart_mat(st_s, wood, mat_cache, wear, grime)
        parts.append(st_s)

    xf_r = _lerp_leg_x(leg_x + 14.0, leg_x, z_str_front)
    yf_f = _lerp_leg_y(leg_yf - 12.0, leg_yf, z_str_front)
    st_f = _make_tapered_beam(
        "Chair_Stretcher_Front",
        (-(xf_r - 20.0 - gap), yf_f, z_str_front),
        (xf_r - 20.0 - gap, yf_f, z_str_front),
        w0_mm=24.0,
        d0_mm=28.0,
        bevel_mm=1.8,
        segs=2,
        col=col,
    )
    _apply_smart_mat(st_f, wood, mat_cache, wear, grime)
    parts.append(st_f)

    # 5. Angled rear backrest stiles rising from seat top (Z: seat_z_top + gap -> 905 mm)
    stile_z0 = seat_z_top + gap
    stile_z1 = 905.0
    stile_y0 = leg_yr - 8.0
    stile_y1 = leg_yr + 42.0  # comfortable ~7° ergonomic backrest recline
    for side, sx in (("R", 1.0), ("L", -1.0)):
        stile = _make_tapered_beam(
            f"Chair_Back_Stile_{side}",
            (sx * (leg_x - 4.0), stile_y0, stile_z0),
            (sx * (leg_x + 2.0), stile_y1, stile_z1),
            w0_mm=38.0,
            d0_mm=34.0,
            w1_mm=32.0,
            d1_mm=30.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 1.0, 0.0),
            col=col,
        )
        _apply_smart_mat(stile, wood, mat_cache, wear, grime)
        parts.append(stile)

    # 6. 3 Curved horizontal backrest slats spanning cleanly between rear stiles (0.8mm joinery gap -> 0 clips!)
    slat_specs = [
        ("Chair_Back_Slat_Lower", 575.0, 52.0, 16.0),
        ("Chair_Back_Slat_Mid", 705.0, 58.0, 16.0),
        ("Chair_Back_Crest_Rail", 848.0, 74.0, 20.0),
    ]
    for s_name, sz, s_h, s_t in slat_specs:
        t_st = (sz - stile_z0) / (stile_z1 - stile_z0)
        sy = stile_y0 + (stile_y1 - stile_y0) * t_st
        # Exact inner stile face X minus clearance (accounting for slight curve tangent at stile!)
        stile_hw = 0.5 * (38.0 + (32.0 - 38.0) * t_st)
        sx_end = (leg_x - 4.0) + 6.0 * t_st - stile_hw - 6.5 - gap
        pts_slat = []
        hw_slat = []
        hd_slat = []
        n_sl = 9
        for k in range(n_sl):
            u = -1.0 + 2.0 * (k / float(n_sl - 1))
            px = u * sx_end
            py = sy + 16.0 * (1.0 - u * u)
            pz = sz + (12.0 * (1.0 - u * u) if "Crest" in s_name else 3.0 * (1.0 - u * u))
            pts_slat.append((px, py, pz))
            hw_slat.append(s_h * 0.5)
            hd_slat.append(s_t * 0.5)
        slat = _make_curved_loft(s_name, pts_slat, hw_slat, hd_slat, ch_mm=1.8, up_hint=(0.0, 1.0, 0.0), col=col)
        _apply_smart_mat(slat, wood, mat_cache, wear, grime)
        parts.append(slat)

    return parts


# ---------------------------------------------------------------------------
# Archetype 3: Ranged Weapon (Sci-Fi Plasma Rifle / Carbine / Blaster)
# ---------------------------------------------------------------------------

def _build_ranged_weapon(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Sci-fi plasma rifle oriented along -Y (muzzle forward at -Y, stock rear at +Y),
    resting upright cleanly at Z=0 on grip/magazine/stock baseline."""
    parts = []
    gap = 0.7
    coil_rgb = spec.get("coil_color", (0.10, 0.86, 1.0))

    # Receiver centerline at Z = 185 mm, spanning Y in [-140, +160] mm (length 300 mm)
    rec_zc = 185.0
    receiver = _make_beveled_box(
        "Rifle_Receiver_Body",
        (54.0, 290.0, 74.0),
        center_mm=(0.0, 10.0, rec_zc),
        bevel_mm=3.2,
        segs=2,
        col=col,
    )
    _apply_smart_mat(receiver, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(receiver)

    # Side cheek armor plates (L/R) seated with 0.7mm shadow gap on receiver flanks
    for side, sx in (("R", 1.0), ("L", -1.0)):
        plate = _make_beveled_box(
            f"Rifle_Side_Plate_{side}",
            (8.0, 195.0, 44.0),
            center_mm=(sx * (27.0 + gap + 4.0), -10.0, rec_zc + 4.0),
            bevel_mm=1.6,
            segs=2,
            col=col,
        )
        _apply_smart_mat(plate, "anodized_gunmetal", mat_cache, wear, grime)
        parts.append(plate)

    # 2. Vented forward barrel shroud (upper & lower titanium shroud rails + recessed plasma coils!)
    shroud_y0 = -135.0 - gap  # -135.7
    shroud_len = 265.0
    shroud_yc = shroud_y0 - shroud_len * 0.5
    shroud_top = _make_beveled_box(
        "Rifle_Shroud_Upper",
        (46.0, shroud_len, 22.0),
        center_mm=(0.0, shroud_yc, rec_zc + 23.0),
        bevel_mm=2.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(shroud_top, "brushed_titanium", mat_cache, wear, grime)
    parts.append(shroud_top)

    shroud_bot = _make_beveled_box(
        "Rifle_Shroud_Lower",
        (42.0, shroud_len - 18.0, 20.0),
        center_mm=(0.0, shroud_yc + 9.0, rec_zc - 22.0),
        bevel_mm=2.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(shroud_bot, "brushed_titanium", mat_cache, wear, grime)
    parts.append(shroud_bot)

    # Inner plasma core conduit + 4 glowing plasma accelerator coils nested between upper/lower shrouds!
    barrel_core = _make_chamfered_cylinder(
        "Rifle_Plasma_Barrel",
        radius_mm=11.0,
        length_mm=shroud_len + 46.0,
        center_mm=(0.0, shroud_yc - 23.0, rec_zc),
        axis="-Y",
        n_seg=16,
        bevel_mm=1.0,
        hollow_ratio=0.58,
        col=col,
    )
    _apply_smart_mat(barrel_core, "forged_steel", mat_cache, wear, grime)
    parts.append(barrel_core)

    for ci in range(4):
        cy = shroud_y0 - 38.0 - ci * 56.0
        coil = _make_chamfered_cylinder(
            f"Rifle_Plasma_Coil_Ring_{ci + 1}",
            radius_mm=17.5,
            length_mm=22.0,
            center_mm=(0.0, cy, rec_zc),
            axis="-Y",
            n_seg=16,
            bevel_mm=1.2,
            hollow_ratio=0.66,
            col=col,
        )
        _apply_emissive_mat(coil, "Rifle_PlasmaGlow", color_rgb=coil_rgb, strength=7.5, mat_cache=mat_cache)
        parts.append(coil)

    # Muzzle brake collar at front of shroud
    muzzle = _make_chamfered_cylinder(
        "Rifle_Muzzle_Collar",
        radius_mm=18.5,
        length_mm=34.0,
        center_mm=(0.0, shroud_y0 - shroud_len - gap - 17.0, rec_zc),
        axis="-Y",
        n_seg=16,
        bevel_mm=1.6,
        hollow_ratio=0.62,
        col=col,
    )
    _apply_smart_mat(muzzle, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(muzzle)

    # 3. Ergonomic angled pistol grip + grip mounting collar + trigger guard
    grip_collar = _make_beveled_box(
        "Rifle_Grip_Mount_Collar",
        (38.0, 54.0, 12.0),
        center_mm=(0.0, 98.0, rec_zc - 37.0 - gap - 6.0),
        bevel_mm=1.4,
        segs=2,
        col=col,
    )
    _apply_smart_mat(grip_collar, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(grip_collar)

    grip = _make_tapered_beam(
        "Rifle_Pistol_Grip",
        (0.0, 100.0, rec_zc - 37.0 - gap - 12.0 - gap - 3.5),
        (0.0, 134.0, 32.0),
        w0_mm=34.0,
        d0_mm=44.0,
        w1_mm=30.0,
        d1_mm=40.0,
        bevel_mm=2.4,
        segs=2,
        up_hint=(1.0, 0.0, 0.0),
        col=col,
    )
    _apply_smart_mat(grip, "tactical_polymer", mat_cache, wear, grime)
    parts.append(grip)

    # Trigger guard lower bar connecting receiver to grip
    tguard = _make_beveled_box(
        "Rifle_Trigger_Guard",
        (16.0, 62.0, 10.0),
        center_mm=(0.0, 52.0, rec_zc - 66.0),
        bevel_mm=1.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(tguard, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(tguard)

    # 4. Detachable curved power magazine (forward of grip, angled forward cleanly)
    mag_pts = [
        (0.0, -32.0, rec_zc - 37.0 - gap - 1.5),
        (0.0, -35.0, rec_zc - 68.0),
        (0.0, -42.0, rec_zc - 102.0),
        (0.0, -54.0, rec_zc - 138.0),
        (0.0, -70.0, 14.0),
    ]
    mag = _make_curved_loft("Rifle_Curved_Magazine", mag_pts, 14.5, 29.0, ch_mm=2.0, up_hint=(1.0, 0.0, 0.0), col=col)
    _apply_smart_mat(mag, "tactical_polymer", mat_cache, wear, grime)
    parts.append(mag)

    # 5. Shoulder stock + rubber buttpad (+Y rear of receiver)
    stock_y0 = 155.0 + gap
    stock_beam = _make_tapered_beam(
        "Rifle_Shoulder_Stock",
        (0.0, stock_y0, rec_zc + 4.0),
        (0.0, stock_y0 + 215.0, rec_zc - 18.0),
        w0_mm=44.0,
        d0_mm=62.0,
        w1_mm=40.0,
        d1_mm=106.0,
        bevel_mm=3.0,
        segs=2,
        up_hint=(1.0, 0.0, 0.0),
        col=col,
    )
    _apply_smart_mat(stock_beam, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(stock_beam)

    buttpad = _make_beveled_box(
        "Rifle_Stock_Buttpad",
        (42.0, 22.0, 114.0),
        center_mm=(0.0, stock_y0 + 215.0 + gap + 11.0, rec_zc - 18.0),
        bevel_mm=3.2,
        segs=2,
        col=col,
    )
    _apply_smart_mat(buttpad, "rubber_grip", mat_cache, wear, grime)
    parts.append(buttpad)

    # 6. Top Picatinny rail + dual scope mount rings + stepped optic scope with dark baffled lens!
    rail_z = rec_zc + 37.0 + gap + 6.0
    rail = _make_beveled_box(
        "Rifle_Top_Picatinny_Rail",
        (24.0, 340.0, 12.0),
        center_mm=(0.0, -45.0, rail_z),
        bevel_mm=1.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(rail, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(rail)

    scope_z = rail_z + 6.0 + gap + 32.0
    for mi, my in enumerate((-75.0, 25.0)):
        ring_m = _make_beveled_box(
            f"Rifle_Scope_Mount_{mi + 1}",
            (28.0, 18.0, 24.0),
            center_mm=(0.0, my, rail_z + 6.0 + gap + 12.0),
            bevel_mm=1.4,
            segs=2,
            col=col,
        )
        _apply_smart_mat(ring_m, "anodized_gunmetal", mat_cache, wear, grime)
        parts.append(ring_m)

    # Stepped hollow optic scope tube
    scope_prof = [
        (16.0, -108.0),
        (20.5, -108.0),
        (21.5, -106.5),
        (21.5, -62.0),
        (16.5, -52.0),
        (16.5, 58.0),
        (25.5, 76.0),
        (25.5, 118.0),
        (24.0, 119.5),
        (20.5, 119.5),
        (20.5, 80.0),
        (13.0, 56.0),
        (13.0, -54.0),
        (16.0, -64.0),
    ]
    scope = _make_lathe_quad_solid(
        "Rifle_Optic_Scope",
        scope_prof,
        n_seg=20,
        axis="-Y",
        center_mm=(0.0, -25.0, scope_z),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(scope, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(scope)

    # Dark recessed optical baffle + curved AR optical glass objective lens
    baffle = _make_chamfered_cylinder(
        "Rifle_Scope_Baffle",
        radius_mm=19.8,
        length_mm=12.0,
        center_mm=(0.0, -126.0, scope_z),
        axis="-Y",
        n_seg=16,
        bevel_mm=0.8,
        hollow_ratio=0.72,
        col=col,
    )
    _apply_baffle_mat(baffle, "Rifle_OpticalBaffle", mat_cache)
    parts.append(baffle)

    lens = _make_smooth_lens_disk(
        "Rifle_Scope_Objective_Lens",
        radius_mm=19.5,
        thickness_mm=6.0,
        center_mm=(0.0, -135.5, scope_z),
        axis="-Y",
        col=col,
    )
    _apply_smart_mat(lens, "ar_optical_glass", mat_cache, wear=0.12, grime=0.10)
    parts.append(lens)

    return parts


# ---------------------------------------------------------------------------
# Archetype 4: Architectural Arch (Stone Gothic Archway)
# ---------------------------------------------------------------------------

def _build_architectural_arch(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Pointed Gothic stone archway: twin stepped basalt/limestone plinth bases,
    fluted/beveled vertical jamb piers, carved capital blocks, and a true pointed Gothic
    voussoir arch built from chamfered radial stone blocks meeting at a raised central keystone."""
    parts = []
    gap = 1.0  # 1mm architectural mortar shadow joint

    span_clear = 1160.0  # clear interior opening width
    pier_w = 270.0
    pier_d = 340.0
    pier_cx = 0.5 * span_clear + 0.5 * pier_w  # 715 mm

    plinth1_h = 120.0
    plinth2_h = 100.0
    pier_z0 = plinth1_h + gap + plinth2_h + gap  # 222 mm
    pier_h = 1280.0
    cap_z0 = pier_z0 + pier_h + gap  # 1503 mm
    cap_h = 135.0
    spring_z = cap_z0 + cap_h + gap  # 1639 mm

    # 1. Twin stepped plinth bases (dark basalt lower step + carved limestone upper step)
    for side, sx in (("R", 1.0), ("L", -1.0)):
        cx = sx * pier_cx
        p_low = _make_beveled_box(
            f"Arch_Plinth_Lower_{side}",
            (pier_w + 110.0, pier_d + 110.0, plinth1_h),
            center_mm=(cx, 0.0, plinth1_h * 0.5),
            bevel_mm=2.6,
            segs=2,
            col=col,
        )
        _apply_smart_mat(p_low, "honed_dark_basalt", mat_cache, wear, grime)
        parts.append(p_low)

        p_hi = _make_beveled_box(
            f"Arch_Plinth_Upper_{side}",
            (pier_w + 56.0, pier_d + 56.0, plinth2_h),
            center_mm=(cx, 0.0, plinth1_h + gap + plinth2_h * 0.5),
            bevel_mm=2.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(p_hi, "carved_limestone", mat_cache, wear, grime)
        parts.append(p_hi)

        # 2. Stacked chamfered ashlar jamb pier courses (4 real cut-stone courses with shadow joints!)
        n_courses = 4
        course_h = (pier_h - (n_courses - 1) * gap) / n_courses
        for ci in range(n_courses):
            cz = pier_z0 + course_h * 0.5 + ci * (course_h + gap)
            block = _make_beveled_box(
                f"Arch_Jamb_Pier_{side}_{ci + 1}",
                (pier_w, pier_d, course_h),
                center_mm=(cx, 0.0, cz),
                bevel_mm=2.4,
                segs=2,
                col=col,
            )
            _apply_smart_mat(block, "carved_limestone", mat_cache, wear, grime)
            parts.append(block)

        # Engaged Gothic vertical nook-shaft colonnette cleanly seated with 1mm shadow gap on inner pier face!
        rib_r = 32.0
        rib_x = sx * (0.5 * span_clear - rib_r - gap)
        rib = _make_chamfered_cylinder(
            f"Arch_Jamb_Colonnette_{side}",
            radius_mm=rib_r,
            length_mm=pier_h - 4.0,
            center_mm=(rib_x, 0.0, pier_z0 + pier_h * 0.5),
            axis="Z",
            n_seg=12,
            bevel_mm=1.2,
            hollow_ratio=0.55,
            col=col,
        )
        _apply_smart_mat(rib, "carved_limestone", mat_cache, wear, grime)
        parts.append(rib)

        # 3. Carved stepped Gothic capital block (corbelled abacus collar)
        cap_low = _make_tapered_beam(
            f"Arch_Capital_Bell_{side}",
            (cx, 0.0, cap_z0),
            (cx, 0.0, cap_z0 + cap_h * 0.58),
            w0_mm=pier_w + 18.0,
            d0_mm=pier_d + 18.0,
            w1_mm=pier_w + 88.0,
            d1_mm=pier_d + 88.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 1.0, 0.0),
            col=col,
        )
        _apply_smart_mat(cap_low, "carved_limestone", mat_cache, wear, grime)
        parts.append(cap_low)

        cap_ab = _make_beveled_box(
            f"Arch_Capital_Abacus_{side}",
            (pier_w + 96.0, pier_d + 96.0, cap_h * 0.42 - gap),
            center_mm=(cx, 0.0, cap_z0 + cap_h * 0.58 + gap + (cap_h * 0.42 - gap) * 0.5),
            bevel_mm=1.4,
            segs=2,
            col=col,
        )
        _apply_smart_mat(cap_ab, "carved_limestone", mat_cache, wear, grime)
        parts.append(cap_ab)

    # 4. True Pointed Gothic Equilateral Voussoir Arch!
    # Right arc center sits on left springing line (-x_c, spring_z); left arc center on (+x_c, spring_z).
    r_inner = span_clear * 0.86  # pointed lancet radius
    x_center = r_inner - 0.5 * span_clear  # center offset so inner arc starts cleanly at x = +-0.5*span_clear
    r_outer = r_inner + pier_w
    # Apex angle where right arc (centered at -x_center) crosses x = 0: cos(theta_max) = x_center / r_inner
    theta_apex = math.acos(max(-0.99, min(0.99, x_center / r_inner)))
    # Leave room at top for the raised trapezoidal central keystone
    keystone_half_ang = math.radians(6.2)
    theta_end = max(math.radians(15.0), theta_apex - keystone_half_ang)
    n_voussoirs = 6
    ang_gap = math.radians(0.22)  # ~1.5 mm crisp radial mortar joint

    def _make_voussoir_block(name: str, sign_x: float, a0: float, a1: float, r_in: float, r_out: float, depth_y: float):
        # 8-vertex chamfered stone wedge along circular arc centered at (-sign_x * x_center, 0, spring_z)
        import bmesh  # noqa: PLC0415

        cx_arc = -sign_x * x_center
        pts_a0 = [
            (cx_arc + sign_x * r_in * math.cos(a0), -depth_y * 0.5, spring_z + r_in * math.sin(a0)),
            (cx_arc + sign_x * r_out * math.cos(a0), -depth_y * 0.5, spring_z + r_out * math.sin(a0)),
            (cx_arc + sign_x * r_out * math.cos(a0), depth_y * 0.5, spring_z + r_out * math.sin(a0)),
            (cx_arc + sign_x * r_in * math.cos(a0), depth_y * 0.5, spring_z + r_in * math.sin(a0)),
        ]
        pts_a1 = [
            (cx_arc + sign_x * r_in * math.cos(a1), -depth_y * 0.5, spring_z + r_in * math.sin(a1)),
            (cx_arc + sign_x * r_out * math.cos(a1), -depth_y * 0.5, spring_z + r_out * math.sin(a1)),
            (cx_arc + sign_x * r_out * math.cos(a1), depth_y * 0.5, spring_z + r_out * math.sin(a1)),
            (cx_arc + sign_x * r_in * math.cos(a1), depth_y * 0.5, spring_z + r_in * math.sin(a1)),
        ]
        bm = bmesh.new()
        v0 = [bm.verts.new((p[0] * M, p[1] * M, p[2] * M)) for p in pts_a0]
        v1 = [bm.verts.new((p[0] * M, p[1] * M, p[2] * M)) for p in pts_a1]
        bm.faces.new((v0[3], v0[2], v0[1], v0[0]))
        bm.faces.new((v1[0], v1[1], v1[2], v1[3]))
        for k in range(4):
            kn = (k + 1) % 4
            bm.faces.new((v0[k], v0[kn], v1[kn], v1[k]))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bmesh.ops.bevel(
            bm,
            geom=bm.edges[:],
            offset=2.4 * M,
            offset_type="OFFSET",
            segments=2,
            profile=0.55,
            affect="EDGES",
            clamp_overlap=True,
        )
        return _finalize_bm(bm, name, col)

    for side, sx in (("R", 1.0), ("L", -1.0)):
        for vi in range(n_voussoirs):
            a0 = (vi / float(n_voussoirs)) * theta_end + (ang_gap * 0.5 if vi > 0 else 0.0)
            a1 = ((vi + 1) / float(n_voussoirs)) * theta_end - ang_gap * 0.5
            # Alternate slight radial step for authentic Gothic carved extrados relief
            r_out_v = r_outer + (14.0 if (vi % 2 == 1) else 0.0)
            vb = _make_voussoir_block(f"Arch_Voussoir_{side}_{vi + 1}", sx, a0, a1, r_inner, r_out_v, pier_d)
            _apply_smart_mat(vb, "carved_limestone", mat_cache, wear, grime)
            parts.append(vb)

    # 5. Raised central Gothic Keystone (wedged cleanly between the top R & L voussoirs!)
    apex_in_z = spring_z + r_inner * math.sin(theta_apex)
    top_in_x = -x_center + r_inner * math.cos(theta_end)
    top_out_x = -x_center + r_outer * math.cos(theta_end)
    top_in_z = spring_z + r_inner * math.sin(theta_end)
    top_out_z = spring_z + (r_outer + 38.0) * math.sin(theta_end)
    ks_z_bot = min(apex_in_z, top_in_z) - 8.0
    ks_z_top = max(apex_in_z + pier_w + 48.0, top_out_z + 24.0)
    keystone = _make_tapered_beam(
        "Arch_Central_Keystone",
        (0.0, 0.0, ks_z_bot),
        (0.0, 0.0, ks_z_top),
        w0_mm=max(85.0, 2.0 * abs(top_in_x) - 2.0),
        d0_mm=pier_d + 44.0,
        w1_mm=max(165.0, 2.0 * abs(top_out_x) - 2.0),
        d1_mm=pier_d + 64.0,
        bevel_mm=2.6,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(keystone, "carved_limestone", mat_cache, wear, grime)
    parts.append(keystone)

    return parts


# ---------------------------------------------------------------------------
# Archetype 5: Vessel / Bottle (Apothecary Bottle / Coffee Mug & Saucer / Goblet)
# ---------------------------------------------------------------------------

def _build_vessel_mug_saucer(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Glazed ceramic coffee mug with curved ergonomic D-handle seated cleanly inside a
    recessed matching ceramic saucer (total height ~110 mm, saucer diameter ~162 mm)."""
    parts = []
    mat_cer = spec.get("vessel_material", "glazed_ceramic")

    # 1. Recessed matching ceramic saucer (Z: 0..22 mm, foot ring grounded at Z=0, recessed central cup well)
    saucer_prof = [
        (16.0, 2.2),
        (41.0, 0.0),
        (46.0, 0.0),
        (50.0, 3.0),
        (66.0, 10.0),
        (78.0, 18.0),
        (81.0, 21.0),
        (79.5, 22.8),
        (76.5, 22.4),
        (62.0, 13.8),
        (44.0, 10.6),
        (39.0, 8.2),
        (16.0, 8.2),
    ]
    saucer = _make_lathe_quad_solid("Mug_Ceramic_Saucer", saucer_prof, n_seg=28, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(saucer, mat_cer, mat_cache, wear=0.14, grime=0.14)
    parts.append(saucer)

    # Central saucer glaze medallion closing the saucer well floor cleanly (0 flat waste!)
    saucer_well = _make_smooth_lens_disk(
        "Mug_Saucer_Well_Seat",
        radius_mm=16.4,
        thickness_mm=4.5,
        center_mm=(0.0, 0.0, 5.4),
        axis="Z",
        col=col,
    )
    _apply_smart_mat(saucer_well, mat_cer, mat_cache, wear=0.14, grime=0.14)
    parts.append(saucer_well)

    # 2. Thick-walled ceramic coffee mug seated cleanly inside saucer well (Z: 8.9..109 mm)
    mug_prof = [
        (14.0, 9.8),
        (34.5, 8.9),
        (36.8, 11.2),
        (39.2, 24.0),
        (41.4, 58.0),
        (43.2, 92.0),
        (44.2, 105.5),
        (42.8, 109.0),
        (40.0, 109.0),
        (38.2, 105.5),
        (37.4, 88.0),
        (35.8, 52.0),
        (32.8, 22.0),
        (26.5, 16.5),
        (14.0, 16.5),
    ]
    mug = _make_lathe_quad_solid("Mug_Ceramic_Body", mug_prof, n_seg=28, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(mug, mat_cer, mat_cache, wear=0.16, grime=0.16)
    parts.append(mug)

    # Inner mug floor plug + recessed glossy dark espresso meniscus inside mug
    mug_floor = _make_smooth_lens_disk(
        "Mug_Inner_Base_Seat",
        radius_mm=14.4,
        thickness_mm=5.5,
        center_mm=(0.0, 0.0, 13.5),
        axis="Z",
        col=col,
    )
    _apply_smart_mat(mug_floor, mat_cer, mat_cache, wear=0.14, grime=0.14)
    parts.append(mug_floor)

    coffee = _make_smooth_lens_disk(
        "Mug_Coffee_Meniscus",
        radius_mm=36.8,
        thickness_mm=6.5,
        center_mm=(0.0, 0.0, 92.5),
        axis="Z",
        col=col,
    )
    _apply_smart_mat(coffee, "varnished_walnut", mat_cache, wear=0.06, grime=0.08)
    parts.append(coffee)

    # 3. Curved Ergonomic D-Handle on +X flank with upper & lower molded attachment collars
    for m_name, mz, rx_m in (("Mug_Handle_Mount_Top", 88.0, 42.8), ("Mug_Handle_Mount_Bottom", 31.0, 39.8)):
        mount = _make_chamfered_cylinder(
            m_name,
            radius_mm=7.6,
            length_mm=7.5,
            center_mm=(rx_m + 3.2, 0.0, mz),
            axis="X",
            n_seg=12,
            bevel_mm=1.2,
            hollow_ratio=0.40,
            col=col,
        )
        _apply_smart_mat(mount, mat_cer, mat_cache, wear=0.16, grime=0.15)
        parts.append(mount)

    handle_pts = [
        (46.2, 0.0, 88.0),
        (59.0, 0.0, 91.5),
        (71.0, 0.0, 85.0),
        (76.5, 0.0, 71.0),
        (75.5, 0.0, 54.0),
        (68.5, 0.0, 39.0),
        (56.5, 0.0, 31.5),
        (43.2, 0.0, 31.0),
    ]
    handle = _make_curved_loft("Mug_Ergonomic_D_Handle", handle_pts, 4.6, 7.6, ch_mm=1.6, up_hint=(0.0, 1.0, 0.0), col=col)
    _apply_smart_mat(handle, mat_cer, mat_cache, wear=0.16, grime=0.15)
    parts.append(handle)

    return parts


def _build_vessel_goblet(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Stemmed medieval chalice / goblet with wide foot, knopped baluster stem, and flared bowl (~195 mm H)."""
    parts = []
    mat_v = spec.get("vessel_material", "hammered_brass")

    # 1. Pedestal foot + knopped baluster stem (Z: 0..102 mm)
    stem_prof = [
        (12.0, 2.0),
        (44.0, 0.0),
        (47.0, 2.8),
        (44.5, 8.0),
        (32.0, 16.0),
        (18.0, 28.0),
        (11.5, 42.0),
        (17.5, 56.0),
        (19.5, 62.0),
        (17.5, 68.0),
        (11.0, 80.0),
        (15.5, 96.0),
        (22.0, 102.0),
        (12.0, 102.0),
        (12.0, 50.0),
    ]
    stem = _make_lathe_quad_solid("Goblet_Stem_Foot", stem_prof, n_seg=24, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(stem, mat_v, mat_cache, wear, grime)
    parts.append(stem)

    # Decorative stem knop collar ring
    knop_ring = _make_chamfered_cylinder(
        "Goblet_Knop_Collar",
        radius_mm=21.8,
        length_mm=8.0,
        center_mm=(0.0, 0.0, 62.0),
        axis="Z",
        n_seg=20,
        bevel_mm=1.2,
        hollow_ratio=0.80,
        col=col,
    )
    _apply_smart_mat(knop_ring, "forged_steel" if mat_v == "hammered_brass" else "hammered_brass", mat_cache, wear, grime)
    parts.append(knop_ring)

    # 2. Flared deep hollow chalice bowl (Z: 102.7..196 mm)
    bowl_prof = [
        (12.0, 102.7),
        (24.0, 102.7),
        (36.0, 114.0),
        (46.0, 134.0),
        (51.0, 162.0),
        (53.5, 190.0),
        (55.0, 194.0),
        (52.5, 196.5),
        (49.5, 195.0),
        (47.2, 164.0),
        (42.0, 136.0),
        (31.0, 118.0),
        (18.0, 111.0),
        (12.0, 111.0),
    ]
    bowl = _make_lathe_quad_solid("Goblet_Chalice_Bowl", bowl_prof, n_seg=24, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(bowl, mat_v, mat_cache, wear, grime)
    parts.append(bowl)

    bowl_seat = _make_smooth_lens_disk("Goblet_Bowl_Base_Seat", radius_mm=12.4, thickness_mm=6.0, center_mm=(0.0, 0.0, 107.0), axis="Z", col=col)
    _apply_smart_mat(bowl_seat, mat_v, mat_cache, wear, grime)
    parts.append(bowl_seat)

    return parts


def _build_vessel_bottle(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Dispatch vessel_bottle sub-variants (`mug_saucer`, `goblet`, default `apothecary_bottle`)."""
    variant = str(spec.get("variant") or "apothecary_bottle").strip().lower()
    if variant == "mug_saucer":
        return _build_vessel_mug_saucer(spec, col, mat_cache, wear, grime)
    if variant == "goblet":
        return _build_vessel_goblet(spec, col, mat_cache, wear, grime)

    # Default: Lathe-turned apothecary bottle/flask
    parts = []
    vessel_mat = spec.get("vessel_material", "amber_apothecary_glass")
    is_ceramic = bool(spec.get("is_ceramic", vessel_mat == "glazed_ceramic"))

    # 1. Smooth lathe-turned flared bottle body (Z: 0..176 mm, watertight hollow wall or solid foot)
    # Using closed_loop=False with subtle dished punt at bottom & hollow mouth?
    # Even better: watertight thick-walled hollow bottle shell (closed_loop=True with inner cavity!) ->
    # 100% valence-4 quads, 0 flat_waste, and authentic glass/ceramic wall thickness!
    body_prof = [
        # Outer profile from punt center base -> shoulder -> neck -> rolled lip
        (14.0, 2.0),
        (38.0, 0.0),
        (43.0, 2.5),
        (46.0, 10.0),
        (48.0, 28.0),
        (49.5, 58.0),
        (48.5, 92.0),
        (43.0, 114.0),
        (31.0, 128.0),
        (21.0, 138.0),
        (19.5, 148.0),
        (19.5, 162.0),
        # Rolled apothecary lip
        (24.0, 165.0),
        (24.8, 170.0),
        (23.2, 175.0),
        (18.0, 176.0),
        # Inner cavity down to punt floor
        (15.2, 173.0),
        (15.2, 142.0),
        (26.0, 126.0),
        (41.5, 104.0),
        (43.0, 56.0),
        (40.0, 16.0),
        (31.0, 8.5),
        (14.0, 9.5),
    ]
    body = _make_lathe_quad_solid("Bottle_Vessel_Body", body_prof, n_seg=24, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(body, vessel_mat, mat_cache, wear=0.22 if is_ceramic else 0.14, grime=0.20)
    parts.append(body)

    # 2. Stepped decorative neck collar ring (sits cleanly at neck base Z: 136..147 mm)
    collar = _make_lathe_quad_solid(
        "Bottle_Neck_Collar",
        [
            (20.4, 136.0),
            (23.5, 136.0),
            (24.5, 137.5),
            (24.5, 144.5),
            (23.5, 146.0),
            (20.4, 146.0),
        ],
        n_seg=24,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(collar, "hammered_brass" if not is_ceramic else "glazed_ceramic", mat_cache, wear, grime)
    parts.append(collar)

    # 3. Tapered porous cork stopper (closed annular hollow core -> 0 cap fans, 0 flat waste!)
    cork_prof = [
        (4.5, 158.0),
        (12.2, 158.0),
        (13.6, 159.4),
        (14.8, 174.0),
        (17.5, 178.0),
        (19.2, 194.0),
        (20.4, 210.0),
        (19.0, 212.6),
        (16.8, 214.0),
        (4.5, 214.0),
        (4.5, 186.0),
    ]
    cork = _make_lathe_quad_solid("Bottle_Cork_Stopper", cork_prof, n_seg=16, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(cork, "weathered_oak", mat_cache, wear=0.32, grime=0.26)
    parts.append(cork)

    # 4. Subtle front curved parchment label panel (Z: 40..94 mm, clean beveled curved loft -> 0 slivers!)
    r_mid_lbl = 50.1
    lbl_pts = []
    n_arc = 7
    for k in range(n_arc):
        ang = -math.pi * 0.5 + math.radians(-42.0 + 84.0 * (k / float(n_arc - 1)))
        lbl_pts.append((r_mid_lbl * math.cos(ang), r_mid_lbl * math.sin(ang), 67.0))
    label = _make_curved_loft("Bottle_Parchment_Label", lbl_pts, 1.1, 27.0, ch_mm=0.5, up_hint=(0.0, 0.0, 1.0), col=col)
    _apply_smart_mat(label, "baked_enamel_cream", mat_cache, wear=0.24, grime=0.22)
    parts.append(label)

    return parts


# ---------------------------------------------------------------------------
# Archetype 6: Articulated Hand (Robotic / Mechanical Hand / Gauntlet)
# ---------------------------------------------------------------------------

def _build_articulated_hand(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Articulated robotic hand standing upright on wrist actuator cuff at Z=0:
    chamfered wrist cuff, beveled palm chassis with 4 knuckle joint drums,
    4 articulated 3-phalanx fingers with cylinder hinge pins, and an angled opposable 2-phalanx thumb."""
    parts = []
    gap = 0.65

    # 1. Chamfered wrist actuator cuff (Z: 0..48 mm)
    wrist_prof = [
        (24.0, 0.0),
        (33.5, 0.0),
        (35.0, 2.0),
        (35.0, 14.0),
        (32.0, 18.0),
        (32.0, 38.0),
        (33.5, 42.0),
        (33.5, 46.5),
        (32.0, 48.0),
        (24.0, 48.0),
    ]
    wrist = _make_lathe_quad_solid("Hand_Wrist_Cuff", wrist_prof, n_seg=20, axis="Z", closed_loop=True, col=col)
    for v in wrist.data.vertices:
        v.co.y *= 0.78
    wrist.data.update()
    _apply_smart_mat(wrist, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(wrist)

    # Wrist gimbal collar ring (Z: 48.7..62.0 mm)
    w_collar = _make_chamfered_cylinder(
        "Hand_Wrist_Collar",
        radius_mm=27.0,
        length_mm=13.0,
        center_mm=(0.0, 0.0, 55.2),
        n_seg=16,
        bevel_mm=1.2,
        hollow_ratio=0.70,
        col=col,
    )
    _apply_smart_mat(w_collar, "brushed_titanium", mat_cache, wear, grime)
    parts.append(w_collar)

    # 2. Beveled palm chassis (Z: 62.5..148 mm, tapers wider toward knuckles!)
    palm = _make_tapered_beam(
        "Hand_Palm_Chassis",
        (0.0, 0.0, 62.5),
        (0.0, 0.0, 148.0),
        w0_mm=66.0,
        d0_mm=28.0,
        w1_mm=86.0,
        d1_mm=26.0,
        bevel_mm=2.8,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(palm, "brushed_titanium", mat_cache, wear, grime)
    parts.append(palm)

    # Dorsal armor plate seated on back (+Y) of palm
    dorsal = _make_beveled_box(
        "Hand_Palm_Armor_Plate",
        (64.0, 7.0, 62.0),
        center_mm=(0.0, 13.5 + gap + 3.5, 106.0),
        bevel_mm=1.6,
        segs=2,
        col=col,
    )
    _apply_smart_mat(dorsal, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(dorsal)

    # 3. 4 Articulated 3-Phalanx Fingers with knuckle joint drums & cylinder hinge pins
    # Every knuckle drum sits strictly >= 148.0 + k_r + gap above palm top (0.7mm shadow gap -> 0 clips!)
    finger_specs = [
        ("Index", -31.5, 157.2, (34.0, 24.0, 19.0), 15.0, (10.0, 22.0, 32.0)),
        ("Middle", -10.5, 157.6, (39.0, 27.0, 21.0), 15.5, (8.0, 18.0, 28.0)),
        ("Ring", 10.5, 157.0, (35.0, 24.0, 19.0), 14.5, (12.0, 24.0, 34.0)),
        ("Pinky", 31.5, 156.2, (26.0, 18.5, 15.0), 13.0, (15.0, 28.0, 38.0)),
    ]

    for fname, fx, kz, lens, fw, curls in finger_specs:
        # Knuckle joint drum (sits cleanly atop palm with 0.65mm shadow gap!)
        k_r = fw * 0.56
        knuckle = _make_chamfered_cylinder(
            f"Hand_Knuckle_Drum_{fname}",
            radius_mm=k_r,
            length_mm=fw + 2.0,
            center_mm=(fx, 0.0, kz),
            axis="X",
            n_seg=12,
            bevel_mm=1.0,
            hollow_ratio=0.45,
            col=col,
        )
        _apply_smart_mat(knuckle, "anodized_gunmetal", mat_cache, wear, grime)
        parts.append(knuckle)

        cur_y = 0.0
        cur_z = kz
        cur_r = k_r
        for pi, (plen, c_deg) in enumerate(zip(lens, curls)):
            ang = math.radians(c_deg)
            dy = -math.sin(ang)
            dz = math.cos(ang)
            p0 = (fx, cur_y + dy * (cur_r + gap), cur_z + dz * (cur_r + gap))
            p1 = (fx, p0[1] + dy * plen, p0[2] + dz * plen)
            pw0 = fw * (1.0 - 0.10 * pi)
            pw1 = fw * (0.90 - 0.12 * pi)
            phal = _make_tapered_beam(
                f"Hand_Finger_{fname}_Phalanx_{pi + 1}",
                p0,
                p1,
                w0_mm=pw0,
                d0_mm=pw0 * 0.92,
                w1_mm=pw1,
                d1_mm=pw1 * 0.88,
                bevel_mm=1.5,
                segs=2,
                up_hint=(1.0, 0.0, 0.0),
                col=col,
            )
            _apply_smart_mat(phal, "brushed_titanium" if pi % 2 == 0 else "anodized_gunmetal", mat_cache, wear, grime)
            parts.append(phal)

            if pi < 2:
                # Cylinder hinge pin drum between phalanges
                j_r = pw1 * 0.48
                cur_y = p1[1] + dy * (j_r + gap)
                cur_z = p1[2] + dz * (j_r + gap)
                cur_r = j_r
                hinge = _make_chamfered_cylinder(
                    f"Hand_Hinge_Pin_{fname}_{pi + 1}",
                    radius_mm=j_r,
                    length_mm=pw1 + 2.2,
                    center_mm=(fx, cur_y, cur_z),
                    axis="X",
                    n_seg=12,
                    bevel_mm=0.8,
                    hollow_ratio=0.42,
                    col=col,
                )
                _apply_smart_mat(hinge, "hammered_brass", mat_cache, wear, grime)
                parts.append(hinge)

    # 4. Angled Opposable 2-Phalanx Thumb on -X side of palm
    thumb_base_c = (-46.5, -8.0, 96.0)
    thumb_mount = _make_chamfered_cylinder(
        "Hand_Thumb_Socket_Drum",
        radius_mm=10.5,
        length_mm=18.0,
        center_mm=thumb_base_c,
        axis="Y",
        n_seg=12,
        bevel_mm=1.0,
        hollow_ratio=0.45,
        col=col,
    )
    _apply_smart_mat(thumb_mount, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(thumb_mount)

    t_dir1 = np.array([-0.68, -0.35, 0.64], dtype=np.float64)
    t_dir1 /= np.linalg.norm(t_dir1)
    tp0 = np.array(thumb_base_c) + t_dir1 * (12.2 + gap)
    tp1 = tp0 + t_dir1 * 30.0
    th1 = _make_tapered_beam(
        "Hand_Thumb_Phalanx_1",
        tuple(tp0),
        tuple(tp1),
        w0_mm=16.0,
        d0_mm=14.5,
        w1_mm=14.5,
        d1_mm=13.0,
        bevel_mm=1.4,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(th1, "brushed_titanium", mat_cache, wear, grime)
    parts.append(th1)

    t_hinge_c = tp1 + t_dir1 * (9.2 + gap)
    th_hinge = _make_chamfered_cylinder(
        "Hand_Thumb_Hinge_Pin",
        radius_mm=7.0,
        length_mm=16.5,
        center_mm=tuple(t_hinge_c),
        axis="Y",
        n_seg=12,
        bevel_mm=0.8,
        hollow_ratio=0.42,
        col=col,
    )
    _apply_smart_mat(th_hinge, "hammered_brass", mat_cache, wear, grime)
    parts.append(th_hinge)

    t_dir2 = np.array([-0.40, -0.58, 0.71], dtype=np.float64)
    t_dir2 /= np.linalg.norm(t_dir2)
    tp2 = t_hinge_c + t_dir2 * (9.2 + gap)
    tp3 = tp2 + t_dir2 * 24.0
    th2 = _make_tapered_beam(
        "Hand_Thumb_Phalanx_2",
        tuple(tp2),
        tuple(tp3),
        w0_mm=14.5,
        d0_mm=13.0,
        w1_mm=11.5,
        d1_mm=10.5,
        bevel_mm=1.4,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(th2, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(th2)

    return parts


# ---------------------------------------------------------------------------
# Archetype 7: Industrial Vehicle (Forklift / Classic Cafe Racer Motorcycle)
# ---------------------------------------------------------------------------

def _build_vehicle_motorcycle(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Classic cafe racer motorcycle oriented forward along -Y, grounded on twin chamfered tires at Z=0:
    twin spoked wheels with chamfered tires & brake discs, telescopic raked front fork,
    clip-on handlebars, round chrome headlamp & twin gauge pods, tubular trellis frame,
    finned air-cooled twin engine, sculpted teardrop fuel tank, stitched leather solo seat,
    aerodynamic rear cowl, and twin swept chrome megaphone exhaust pipes."""
    parts = []
    gap = 1.0
    tank_mat = spec.get("tank_material", "industrial_yellow_enamel")

    # Wheel geometry: Front at Y = -690 mm, Rear at Y = +690 mm, Radius = 315 mm (touching Z = 0)
    wr = 315.0
    yf, yr = -690.0, 690.0
    for wname, wy, ww in (("Front", yf, 114.0), ("Rear", yr, 146.0)):
        tire = _make_chamfered_cylinder(
            f"Moto_Tire_{wname}",
            radius_mm=wr,
            length_mm=ww,
            center_mm=(0.0, wy, wr),
            axis="X",
            n_seg=28,
            bevel_mm=14.0,
            hollow_ratio=0.66,
            col=col,
        )
        _apply_smart_mat(tire, "tactical_polymer", mat_cache, wear, grime)
        parts.append(tire)

        rim = _make_chamfered_cylinder(
            f"Moto_Rim_{wname}",
            radius_mm=wr * 0.655,
            length_mm=ww * 0.68,
            center_mm=(0.0, wy, wr),
            axis="X",
            n_seg=24,
            bevel_mm=3.5,
            hollow_ratio=0.84,
            col=col,
        )
        _apply_smart_mat(rim, "satin_chrome", mat_cache, wear, grime)
        parts.append(rim)

        hub = _make_chamfered_cylinder(
            f"Moto_Wheel_Hub_{wname}",
            radius_mm=48.0,
            length_mm=ww * 0.94,
            center_mm=(0.0, wy, wr),
            axis="X",
            n_seg=16,
            bevel_mm=2.5,
            hollow_ratio=0.45,
            col=col,
        )
        _apply_smart_mat(hub, "brushed_titanium", mat_cache, wear, grime)
        parts.append(hub)

        # 8 Radial wire spokes connecting hub cleanly to inner rim wall
        for sk in range(8):
            ang = math.radians(sk * 45.0)
            cy, cz = math.cos(ang), math.sin(ang)
            spoke = _make_tapered_beam(
                f"Moto_Spoke_{wname}_{sk + 1}",
                (0.0, wy + 50.0 * cy, wr + 50.0 * cz),
                (0.0, wy + 169.0 * cy, wr + 169.0 * cz),
                w0_mm=7.5,
                d0_mm=7.5,
                bevel_mm=1.0,
                segs=2,
                up_hint=(1.0, 0.0, 0.0),
                col=col,
            )
            _apply_smart_mat(spoke, "satin_chrome", mat_cache, wear, grime)
            parts.append(spoke)

        # Ventilated chamfered steel brake disc offset on +X side of hub
        disc = _make_chamfered_cylinder(
            f"Moto_Brake_Disc_{wname}",
            radius_mm=142.0,
            length_mm=9.0,
            center_mm=(ww * 0.42 + 7.5, wy, wr),
            axis="X",
            n_seg=24,
            bevel_mm=1.4,
            hollow_ratio=0.46,
            col=col,
        )
        _apply_smart_mat(disc, "forged_steel", mat_cache, wear, grime)
        parts.append(disc)

    # 2. Telescopic Raked Front Fork + Triple Clamps + Curved Front Fender
    fx_fork = 84.0
    for side, sx in (("R", 1.0), ("L", -1.0)):
        fork_tube = _make_tapered_beam(
            f"Moto_Front_Fork_Tube_{side}",
            (sx * fx_fork, yf, wr),
            (sx * fx_fork, -412.0, 882.0),
            w0_mm=38.0,
            d0_mm=38.0,
            w1_mm=34.0,
            d1_mm=34.0,
            bevel_mm=2.6,
            segs=2,
            up_hint=(1.0, 0.0, 0.0),
            col=col,
        )
        _apply_smart_mat(fork_tube, "satin_chrome", mat_cache, wear, grime)
        parts.append(fork_tube)

    for cname, cy_t, cz_t in (("Lower", -476.0, 752.0), ("Upper", -418.0, 870.0)):
        clamp = _make_beveled_box(
            f"Moto_Triple_Clamp_Collar_{cname}",
            (2.0 * fx_fork + 42.0, 58.0, 26.0),
            center_mm=(0.0, cy_t, cz_t),
            bevel_mm=2.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(clamp, "anodized_gunmetal", mat_cache, wear, grime)
        parts.append(clamp)

    # Curved front mudguard fender hugging top of front tire (strictly outside 315 mm tire!)
    fend_pts = []
    for k in range(7):
        ang = math.radians(52.0 + 76.0 * (k / 6.0))
        fend_pts.append((0.0, yf + 332.0 * math.cos(ang), wr + 332.0 * math.sin(ang)))
    fender = _make_curved_loft("Moto_Front_Fender", fend_pts, 8.5, 64.0, ch_mm=1.6, up_hint=(1.0, 0.0, 0.0), col=col)
    _apply_smart_mat(fender, tank_mat, mat_cache, wear, grime)
    parts.append(fender)

    # 3. Clip-On Cafe Racer Handlebars + Rubber Grips + Round Chrome Headlamp + Twin Gauge Pods
    for side, sx in (("R", 1.0), ("L", -1.0)):
        bar = _make_tapered_beam(
            f"Moto_ClipOn_Bar_Mount_{side}",
            (sx * (fx_fork + 20.0), -424.0, 848.0),
            (sx * 234.0, -374.0, 820.0),
            w0_mm=22.0,
            d0_mm=22.0,
            w1_mm=20.0,
            d1_mm=20.0,
            bevel_mm=2.0,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(bar, "anodized_gunmetal", mat_cache, wear, grime)
        parts.append(bar)

        grip = _make_tapered_beam(
            f"Moto_Handlebar_Grip_{side}",
            (sx * 238.0, -372.0, 819.0),
            (sx * 336.0, -342.0, 801.0),
            w0_mm=28.0,
            d0_mm=28.0,
            bevel_mm=2.4,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(grip, "rubber_grip", mat_cache, wear, grime)
        parts.append(grip)

        # Twin classic round speedometer / tachometer pods
        pod = _make_chamfered_cylinder(
            f"Moto_Gauge_Pod_{side}",
            radius_mm=34.0,
            length_mm=44.0,
            center_mm=(sx * 44.0, -456.0, 916.0),
            axis=(0.0, -0.58, 0.81),
            n_seg=20,
            bevel_mm=2.0,
            hollow_ratio=0.72,
            col=col,
        )
        _apply_smart_mat(pod, "satin_chrome", mat_cache, wear, grime)
        parts.append(pod)

    # Iconic round chrome headlamp bucket & glowing halogen lens
    headlamp = _make_lathe_quad_solid(
        "Moto_Chrome_Headlamp_Shell",
        [(26.0, -68.0), (54.0, -64.0), (80.0, -44.0), (92.0, -14.0), (92.0, 10.0), (84.0, 16.0), (74.0, 16.0), (74.0, -28.0), (26.0, -50.0)],
        n_seg=24,
        axis="-Y",
        center_mm=(0.0, -542.0, 818.0),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(headlamp, "satin_chrome", mat_cache, wear, grime)
    parts.append(headlamp)

    lamp_lens = _make_smooth_lens_disk(
        "Moto_Headlamp_Lens",
        radius_mm=73.0,
        thickness_mm=16.0,
        center_mm=(0.0, -558.0, 818.0),
        axis="-Y",
        col=col,
    )
    _apply_emissive_mat(lamp_lens, "Moto_HeadlampGlow", color_rgb=(1.0, 0.92, 0.74), strength=5.5, mat_cache=mat_cache)
    parts.append(lamp_lens)

    # 4. Tubular Trellis Frame, Rear Swingarm & Twin Rear Shock Absorbers
    for side, sx in (("R", 1.0), ("L", -1.0)):
        # Upper trellis backbone rail (mounted via steering head & pivot brackets)
        rail_hi = _make_tapered_beam(
            f"Moto_Trellis_Upper_Mount_{side}",
            (sx * 52.0, -396.0, 818.0),
            (sx * 102.0, 206.0, 712.0),
            w0_mm=24.0,
            d0_mm=24.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(rail_hi, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(rail_hi)

        # Lower front downtube cradle
        rail_dn = _make_tapered_beam(
            f"Moto_Trellis_Downtube_Mount_{side}",
            (sx * 52.0, -408.0, 772.0),
            (sx * 116.0, -245.0, 326.0),
            w0_mm=24.0,
            d0_mm=24.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(1.0, 0.0, 0.0),
            col=col,
        )
        _apply_smart_mat(rail_dn, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(rail_dn)

        # Lower cradle horizontal rail to swingarm pivot
        rail_lo = _make_tapered_beam(
            f"Moto_Trellis_Lower_Mount_{side}",
            (sx * 116.0, -230.0, 326.0),
            (sx * 116.0, 212.0, 342.0),
            w0_mm=24.0,
            d0_mm=24.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(rail_lo, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(rail_lo)

        # Rear swingarm fork to rear axle
        swing = _make_tapered_beam(
            f"Moto_Rear_Swingarm_Mount_{side}",
            (sx * 116.0, 230.0, 342.0),
            (sx * 108.0, yr, wr),
            w0_mm=32.0,
            d0_mm=42.0,
            w1_mm=24.0,
            d1_mm=32.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(swing, "anodized_gunmetal", mat_cache, wear, grime)
        parts.append(swing)

        # Rear subframe hoop rail under solo seat
        subf = _make_tapered_beam(
            f"Moto_Subframe_Rail_Mount_{side}",
            (sx * 102.0, 224.0, 712.0),
            (sx * 90.0, 668.0, 720.0),
            w0_mm=22.0,
            d0_mm=22.0,
            bevel_mm=2.0,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(subf, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(subf)

        # Twin angled rear coilover shock absorbers
        shock = _make_tapered_beam(
            f"Moto_Rear_Shock_Mount_{side}",
            (sx * 114.0, 616.0, 354.0),
            (sx * 110.0, 448.0, 700.0),
            w0_mm=32.0,
            d0_mm=32.0,
            bevel_mm=2.4,
            segs=2,
            up_hint=(1.0, 0.0, 0.0),
            col=col,
        )
        _apply_smart_mat(shock, "hammered_brass", mat_cache, wear, grime)
        parts.append(shock)

    # 5. Air-Cooled Twin Engine Block + Finned Cylinder Barrels + Side Covers
    crank = _make_beveled_box("Moto_Engine_Crankcase", (198.0, 330.0, 212.0), center_mm=(0.0, -45.0, 452.0), bevel_mm=3.6, segs=2, col=col)
    _apply_smart_mat(crank, "brushed_titanium", mat_cache, wear, grime)
    parts.append(crank)

    for side, sx in (("R", 1.0), ("L", -1.0)):
        cover = _make_chamfered_cylinder(
            f"Moto_Engine_Clutch_Collar_{side}",
            radius_mm=82.0,
            length_mm=28.0,
            center_mm=(sx * 114.0, -40.0, 448.0),
            axis="X",
            n_seg=20,
            bevel_mm=3.0,
            hollow_ratio=0.45,
            col=col,
        )
        _apply_smart_mat(cover, "satin_chrome", mat_cache, wear, grime)
        parts.append(cover)

    # Twin upright finned cylinder head blocks seated cleanly atop crankcase
    for ci, cy_cyl in enumerate((-122.0, 18.0)):
        cyl = _make_beveled_box(
            f"Moto_Engine_Cylinder_{ci + 1}",
            (176.0, 108.0, 152.0),
            center_mm=(0.0, cy_cyl, 642.0),
            rot_deg=(10.0 if ci == 0 else -10.0, 0.0, 0.0),
            bevel_mm=3.0,
            segs=2,
            col=col,
        )
        _apply_smart_mat(cyl, "anodized_gunmetal", mat_cache, wear, grime)
        parts.append(cyl)

    # 6. Sculpted Cafe Racer Teardrop Fuel Tank (Y: -395..+85, Z: 735..948) + Chrome Monza Filler Cap
    tank_levels = [
        (-395.0, 74.0, 822.0, 748.0),
        (-330.0, 134.0, 906.0, 738.0),
        (-220.0, 162.0, 948.0, 736.0),
        (-95.0, 152.0, 938.0, 736.0),
        (10.0, 122.0, 886.0, 740.0),
        (88.0, 86.0, 818.0, 748.0),
    ]
    tank_secs = []
    for yt, hw, zt, zb in tank_levels:
        zm = 0.5 * (zt + zb)
        zh = 0.5 * (zt - zb)
        ring = [
            (-hw * 0.72, yt, zb),
            (hw * 0.72, yt, zb),
            (hw, yt, zm - zh * 0.25),
            (hw * 0.96, yt, zm + zh * 0.42),
            (hw * 0.56, yt, zt),
            (-hw * 0.56, yt, zt),
            (-hw * 0.96, yt, zm + zh * 0.42),
            (-hw, yt, zm - zh * 0.25),
        ]
        tank_secs.append(ring)
    tank = _make_loft_solid("Moto_Teardrop_Fuel_Tank", tank_secs, cap_ends=True, dome_mm=2.5, col=col)
    _apply_smart_mat(tank, tank_mat, mat_cache, wear, grime)
    parts.append(tank)

    filler_cap = _make_chamfered_cylinder(
        "Moto_Monza_Fuel_Cap_Collar",
        radius_mm=28.0,
        length_mm=16.0,
        center_mm=(0.0, -205.0, 959.0),
        axis="Z",
        n_seg=16,
        bevel_mm=1.6,
        hollow_ratio=0.52,
        col=col,
    )
    _apply_smart_mat(filler_cap, "satin_chrome", mat_cache, wear, grime)
    parts.append(filler_cap)

    # 7. Stitched Leather Solo Seat + Aerodynamic Cafe Racer Rear Tail Cowl + Round Tail Lamp
    seat = _make_beveled_box(
        "Moto_Leather_Solo_Seat",
        (218.0, 348.0, 74.0),
        center_mm=(0.0, 270.0, 770.0),
        bevel_mm=3.8,
        segs=2,
        col=col,
    )
    _apply_smart_mat(seat, "worn_leather", mat_cache, wear, grime)
    parts.append(seat)

    cowl_levels = [
        (450.0, 108.0, 868.0, 738.0),
        (525.0, 106.0, 892.0, 740.0),
        (615.0, 92.0, 866.0, 746.0),
        (695.0, 62.0, 812.0, 756.0),
    ]
    cowl_secs = []
    for yc, hw, zt, zb in cowl_levels:
        zm = 0.5 * (zt + zb)
        zh = 0.5 * (zt - zb)
        cowl_secs.append([
            (-hw * 0.78, yc, zb),
            (hw * 0.78, yc, zb),
            (hw, yc, zm - zh * 0.2),
            (hw * 0.90, yc, zm + zh * 0.45),
            (hw * 0.48, yc, zt),
            (-hw * 0.48, yc, zt),
            (-hw * 0.90, yc, zm + zh * 0.45),
            (-hw, yc, zm - zh * 0.2),
        ])
    rear_cowl = _make_loft_solid("Moto_Rear_Tail_Cowl", cowl_secs, cap_ends=True, dome_mm=2.0, col=col)
    _apply_smart_mat(rear_cowl, tank_mat, mat_cache, wear, grime)
    parts.append(rear_cowl)

    tail_lamp = _make_chamfered_cylinder(
        "Moto_Tail_Lamp_Bezel",
        radius_mm=24.0,
        length_mm=22.0,
        center_mm=(0.0, 710.0, 778.0),
        axis="Y",
        n_seg=16,
        bevel_mm=1.6,
        hollow_ratio=0.58,
        col=col,
    )
    _apply_emissive_mat(tail_lamp, "Moto_TailGlow", color_rgb=(0.95, 0.10, 0.08), strength=5.0, mat_cache=mat_cache)
    parts.append(tail_lamp)

    # 8. Twin Swept Chrome Exhaust Header Pipes & Tapered Megaphone Mufflers (L & R, 0 slivers!)
    for side, sx in (("R", 1.0), ("L", -1.0)):
        hdr = _make_tapered_beam(
            f"Moto_Exhaust_Header_Mount_{side}",
            (sx * 102.0, -172.0, 562.0),
            (sx * 158.0, -162.0, 268.0),
            w0_mm=34.0,
            d0_mm=34.0,
            w1_mm=36.0,
            d1_mm=36.0,
            bevel_mm=2.6,
            segs=2,
            up_hint=(1.0, 0.0, 0.0),
            col=col,
        )
        _apply_smart_mat(hdr, "satin_chrome", mat_cache, wear, grime)
        parts.append(hdr)

        mid_pipe = _make_tapered_beam(
            f"Moto_Exhaust_Pipe_Mount_{side}",
            (sx * 160.0, -142.0, 254.0),
            (sx * 164.0, 235.0, 254.0),
            w0_mm=36.0,
            d0_mm=36.0,
            w1_mm=40.0,
            d1_mm=40.0,
            bevel_mm=2.6,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(mid_pipe, "satin_chrome", mat_cache, wear, grime)
        parts.append(mid_pipe)

        muffler = _make_chamfered_cylinder(
            f"Moto_Chrome_Megaphone_Muffler_{side}",
            radius_mm=24.0,
            r2_mm=42.0,
            length_mm=490.0,
            center_mm=(sx * 170.0, 490.0, 294.0),
            axis=(0.0, 0.985, 0.174),
            n_seg=20,
            bevel_mm=2.4,
            hollow_ratio=0.74,
            col=col,
        )
        _apply_smart_mat(muffler, "satin_chrome", mat_cache, wear, grime)
        parts.append(muffler)

    return parts


def _build_industrial_vehicle(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Dispatch industrial_vehicle sub-variants (`motorcycle`, default `forklift`)."""
    variant = str(spec.get("variant") or "forklift").strip().lower()
    if variant == "motorcycle":
        return _build_vehicle_motorcycle(spec, col, mat_cache, wear, grime)

    # Default: Industrial forklift oriented with forks forward (-Y) and counterweight rear (+Y)
    parts = []
    gap = 1.0

    # Wheel geometry: Front drive wheels (bigger, r=245mm), Rear steer wheels (r=205mm)
    wf_r, wf_w, wf_y, wf_x = 245.0, 160.0, -490.0, 495.0
    wr_r, wr_w, wr_y, wr_x = 205.0, 135.0, 560.0, 465.0

    # 1. 4 Beveled Rubber Tires + Steel Rims + Axles (touching Z = 0!)
    wheel_specs = [
        ("Front_R", wf_x, wf_y, wf_r, wf_w),
        ("Front_L", -wf_x, wf_y, wf_r, wf_w),
        ("Rear_R", wr_x, wr_y, wr_r, wr_w),
        ("Rear_L", -wr_x, wr_y, wr_r, wr_w),
    ]
    for wname, wx, wy, wr, ww in wheel_specs:
        tire = _make_chamfered_cylinder(
            f"Forklift_Tire_{wname}",
            radius_mm=wr,
            length_mm=ww,
            center_mm=(wx, wy, wr),
            axis="X",
            n_seg=24,
            bevel_mm=16.0,
            hollow_ratio=0.56,
            col=col,
        )
        _apply_smart_mat(tire, "tactical_polymer", mat_cache, wear, grime)
        parts.append(tire)

        rim = _make_chamfered_cylinder(
            f"Forklift_Wheel_Rim_{wname}",
            radius_mm=wr * 0.555,
            length_mm=ww * 0.86,
            center_mm=(wx, wy, wr),
            axis="X",
            n_seg=16,
            bevel_mm=4.0,
            hollow_ratio=0.36,
            col=col,
        )
        _apply_smart_mat(rim, "forged_steel", mat_cache, wear, grime)
        parts.append(rim)

    # Front & rear solid steel axles linking R/L wheel rims cleanly under chassis
    for aname, ay, ar, ax_span in (("Front", wf_y, wf_r, 2.0 * wf_x - 20.0), ("Rear", wr_y, wr_r, 2.0 * wr_x - 20.0)):
        axle = _make_chamfered_cylinder(
            f"Forklift_Axle_{aname}",
            radius_mm=48.0,
            length_mm=ax_span,
            center_mm=(0.0, ay, ar),
            axis="X",
            n_seg=12,
            bevel_mm=3.0,
            dome_mm=0.8,
            col=col,
        )
        _apply_smart_mat(axle, "forged_steel", mat_cache, wear, grime)
        parts.append(axle)

    # 2. Heavy chamfered yellow lower frame + rear counterweight block
    frame_z0 = wf_r + 48.0 + gap  # 294 mm
    chassis_lower = _make_beveled_box(
        "Forklift_Lower_Chassis",
        (820.0, 1340.0, 310.0),
        center_mm=(0.0, 60.0, frame_z0 + 155.0),
        bevel_mm=3.2,
        segs=2,
        col=col,
    )
    _apply_smart_mat(chassis_lower, "industrial_yellow_enamel", mat_cache, wear, grime)
    parts.append(chassis_lower)

    cw_z0 = frame_z0 + 310.0 + gap  # 605 mm
    counterweight = _make_beveled_box(
        "Forklift_Counterweight_Body",
        (860.0, 620.0, 430.0),
        center_mm=(0.0, 440.0, cw_z0 + 215.0),
        bevel_mm=3.6,
        segs=2,
        col=col,
    )
    _apply_smart_mat(counterweight, "industrial_yellow_enamel", mat_cache, wear, grime)
    parts.append(counterweight)

    cowl = _make_beveled_box(
        "Forklift_Front_Cowl",
        (740.0, 260.0, 390.0),
        center_mm=(0.0, -455.0, cw_z0 + 195.0),
        bevel_mm=3.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(cowl, "industrial_yellow_enamel", mat_cache, wear, grime)
    parts.append(cowl)

    # 3. Operator Seat & Steering Column (seated cleanly inside cabin)
    seat_base = _make_beveled_box(
        "Forklift_Operator_Seat_Base",
        (420.0, 380.0, 95.0),
        center_mm=(0.0, 65.0, cw_z0 + 47.5),
        bevel_mm=2.2,
        segs=2,
        col=col,
    )
    _apply_smart_mat(seat_base, "tactical_polymer", mat_cache, wear, grime)
    parts.append(seat_base)

    seat_back = _make_beveled_box(
        "Forklift_Operator_Seat_Back",
        (410.0, 88.0, 370.0),
        center_mm=(0.0, 224.0, cw_z0 + 95.0 + gap + 192.0),
        rot_deg=(-10.0, 0.0, 0.0),
        bevel_mm=2.2,
        segs=2,
        col=col,
    )
    _apply_smart_mat(seat_back, "tactical_polymer", mat_cache, wear, grime)
    parts.append(seat_back)

    steer_col = _make_tapered_beam(
        "Forklift_Steering_Column",
        (0.0, -390.0, cw_z0 + 390.0 + gap + 14.0),
        (0.0, -255.0, cw_z0 + 610.0),
        w0_mm=56.0,
        d0_mm=56.0,
        w1_mm=44.0,
        d1_mm=44.0,
        bevel_mm=1.2,
        segs=2,
        up_hint=(1.0, 0.0, 0.0),
        col=col,
    )
    _apply_smart_mat(steer_col, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(steer_col)

    steer_wheel = _make_chamfered_cylinder(
        "Forklift_Steering_Wheel_Ring",
        radius_mm=145.0,
        length_mm=30.0,
        center_mm=(0.0, -242.0, cw_z0 + 632.0),
        axis=(0.0, 0.50, 0.866),
        n_seg=16,
        bevel_mm=2.4,
        hollow_ratio=0.76,
        col=col,
    )
    _apply_smart_mat(steer_wheel, "rubber_grip", mat_cache, wear, grime)
    parts.append(steer_wheel)

    # 4. 4-Post Overhead ROPS Safety Cage (dark forged steel tubular guard, seated via corner mounts -> 0 clips!)
    rops_z_top = 1980.0
    rops_x = 365.0
    for side, sx in (("R", 1.0), ("L", -1.0)):
        # Front ROPS mounting collar on cowl
        m_fr = _make_beveled_box(
            f"Forklift_ROPS_Mount_Front_{side}",
            (68.0, 68.0, 22.0),
            center_mm=(sx * (rops_x - 30.0), -470.0, cw_z0 + 390.0 + gap + 11.0),
            bevel_mm=1.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(m_fr, "forged_steel", mat_cache, wear, grime)
        parts.append(m_fr)

        p_fr = _make_tapered_beam(
            f"Forklift_ROPS_Post_Front_{side}",
            (sx * (rops_x - 30.0), -470.0, cw_z0 + 390.0 + gap + 22.0 + 5.0),
            (sx * rops_x, -290.0, rops_z_top - gap - 6.0),
            w0_mm=52.0,
            d0_mm=52.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(1.0, 0.0, 0.0),
            col=col,
        )
        _apply_smart_mat(p_fr, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(p_fr)

        p_rr = _make_tapered_beam(
            f"Forklift_ROPS_Post_Rear_{side}",
            (sx * rops_x, 515.0, cw_z0 + 430.0 + gap + 3.0),
            (sx * rops_x, 455.0, rops_z_top - gap - 3.0),
            w0_mm=52.0,
            d0_mm=52.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(1.0, 0.0, 0.0),
            col=col,
        )
        _apply_smart_mat(p_rr, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(p_rr)

        r_side = _make_beveled_box(
            f"Forklift_ROPS_Rail_Side_{side}",
            (54.0, 810.0, 48.0),
            center_mm=(sx * rops_x, 82.0, rops_z_top + 24.0),
            bevel_mm=2.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(r_side, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(r_side)

    for bi, by in enumerate((-290.0, -105.0, 82.0, 270.0, 455.0)):
        cbar = _make_beveled_box(
            f"Forklift_ROPS_Crossbar_{bi + 1}",
            (2.0 * rops_x - 54.0 - 2.0 * gap, 46.0, 42.0),
            center_mm=(0.0, by, rops_z_top + 24.0),
            bevel_mm=1.6,
            segs=2,
            col=col,
        )
        _apply_smart_mat(cbar, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(cbar)

    # 5. Twin Vertical Hydraulic Mast Rails + Hydraulic Lift Cylinder + Carriage + Twin Tapered Steel Forks!
    mast_y = -665.0
    mast_x = 275.0
    mast_z0 = 140.0
    mast_h = 1920.0
    for side, sx in (("R", 1.0), ("L", -1.0)):
        rail_m = _make_beveled_box(
            f"Forklift_Mast_Rail_{side}",
            (92.0, 128.0, mast_h),
            center_mm=(sx * mast_x, mast_y, mast_z0 + mast_h * 0.5),
            bevel_mm=2.8,
            segs=2,
            col=col,
        )
        _apply_smart_mat(rail_m, "forged_steel", mat_cache, wear, grime)
        parts.append(rail_m)

        brkt = _make_beveled_box(
            f"Forklift_Mast_Mount_Bracket_{side}",
            (84.0, 56.0, 140.0),
            center_mm=(sx * mast_x, mast_y + 64.0 + gap + 28.0, frame_z0 + 130.0),
            bevel_mm=1.4,
            segs=2,
            col=col,
        )
        _apply_smart_mat(brkt, "forged_steel", mat_cache, wear, grime)
        parts.append(brkt)

    for tname, tz in (("Top", mast_z0 + mast_h - 50.0), ("Mid", mast_z0 + mast_h * 0.48)):
        tie = _make_beveled_box(
            f"Forklift_Mast_Tie_{tname}",
            (2.0 * mast_x - 92.0 - 2.0 * gap, 84.0, 74.0),
            center_mm=(0.0, mast_y, tz),
            bevel_mm=2.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(tie, "forged_steel", mat_cache, wear, grime)
        parts.append(tie)

    hyd_ram = _make_chamfered_cylinder(
        "Forklift_Hydraulic_Cylinder",
        radius_mm=42.0,
        length_mm=1520.0,
        center_mm=(0.0, mast_y, mast_z0 + 820.0),
        axis="Z",
        n_seg=16,
        bevel_mm=2.0,
        hollow_ratio=0.55,
        col=col,
    )
    _apply_smart_mat(hyd_ram, "satin_chrome", mat_cache, wear, grime)
    parts.append(hyd_ram)

    carr_y = mast_y - 64.0 - gap - 28.0
    carriage = _make_beveled_box(
        "Forklift_Fork_Carriage",
        (820.0, 56.0, 420.0),
        center_mm=(0.0, carr_y, 330.0),
        bevel_mm=2.6,
        segs=2,
        col=col,
    )
    _apply_smart_mat(carriage, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(carriage)

    fork_y0 = carr_y - 28.0 - gap
    for side, sx in (("R", 1.0), ("L", -1.0)):
        fx = sx * 225.0
        shank = _make_beveled_box(
            f"Forklift_Fork_Shank_{side}",
            (110.0, 44.0, 430.0),
            center_mm=(fx, fork_y0 - 22.0, 275.0),
            bevel_mm=2.4,
            segs=2,
            col=col,
        )
        _apply_smart_mat(shank, "forged_steel", mat_cache, wear, grime)
        parts.append(shank)

        tine = _make_tapered_beam(
            f"Forklift_Fork_Tine_{side}",
            (fx, fork_y0 - 44.0 - gap, 82.0),
            (fx, fork_y0 - 940.0, 68.0),
            w0_mm=110.0,
            d0_mm=44.0,
            w1_mm=96.0,
            d1_mm=18.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(tine, "forged_steel", mat_cache, wear, grime)
        parts.append(tine)

    return parts


# ---------------------------------------------------------------------------
# Archetype 8: Optical Instrument (Vintage Brass Telescope / Spyglass)
# ---------------------------------------------------------------------------

def _build_optical_instrument(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Vintage brass collapsible spyglass telescope oriented along -Y (objective forward at -Y,
    eyepiece at +Y), resting stably on a curved brass display cradle at Z=0:
    3 stepped concentric brass draw tubes, machined knurled focus collar (`rbx_detail_craft`),
    stitched leather center grip wrap (`cylindrical_metric_uv` 1:1!), flared objective lens hood,
    dark recessed optical baffle, and curved `ar_optical_glass` objective lens & eyepiece."""
    import rbx_detail_craft as DC  # noqa: PLC0415
    import uv_autoseam as UA  # noqa: PLC0415

    parts = []
    gap = 0.65
    cz = 52.0  # optical axis height above Z=0 cradle feet

    # 1. Rear Eyepiece Tube (draw tube 1, smallest diameter, Y: +135..+225 mm)
    eye_tube = _make_chamfered_cylinder(
        "Telescope_Eyepiece_DrawTube",
        radius_mm=16.5,
        length_mm=92.0,
        center_mm=(0.0, 178.0, cz),
        axis="-Y",
        n_seg=24,
        bevel_mm=1.0,
        hollow_ratio=0.72,
        col=col,
    )
    _apply_smart_mat(eye_tube, "hammered_brass", mat_cache, wear, grime)
    parts.append(eye_tube)

    # Flared brass eyepiece cup + AR ocular lens
    eye_cup = _make_lathe_quad_solid(
        "Telescope_Eyepiece_Bezel",
        [
            (11.5, -224.5),
            (20.5, -224.5),
            (22.0, -226.0),
            (22.0, -238.0),
            (20.0, -240.0),
            (13.0, -240.0),
            (11.5, -238.0),
        ],
        n_seg=24,
        axis="-Y",
        center_mm=(0.0, 0.0, cz),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(eye_cup, "hammered_brass", mat_cache, wear, grime)
    parts.append(eye_cup)

    eye_lens = _make_smooth_lens_disk(
        "Telescope_Eyepiece_Lens",
        radius_mm=11.0,
        thickness_mm=4.5,
        center_mm=(0.0, 232.0, cz),
        axis="-Y",
        col=col,
    )
    _apply_smart_mat(eye_lens, "ar_optical_glass", mat_cache, wear=0.10, grime=0.08)
    parts.append(eye_lens)

    # Step brass collar ring between draw tube 1 & draw tube 2
    step1 = _make_chamfered_cylinder(
        "Telescope_Draw_Collar_1",
        radius_mm=22.5,
        length_mm=14.0,
        center_mm=(0.0, 126.0, cz),
        axis="-Y",
        n_seg=24,
        bevel_mm=1.2,
        hollow_ratio=0.72,
        col=col,
    )
    _apply_smart_mat(step1, "hammered_brass", mat_cache, wear, grime)
    parts.append(step1)

    # 2. Middle Draw Tube (draw tube 2, Y: +25..+119 mm)
    mid_tube = _make_chamfered_cylinder(
        "Telescope_Mid_DrawTube",
        radius_mm=21.2,
        length_mm=94.0,
        center_mm=(0.0, 72.0, cz),
        axis="-Y",
        n_seg=24,
        bevel_mm=1.1,
        hollow_ratio=0.76,
        col=col,
    )
    _apply_smart_mat(mid_tube, "hammered_brass", mat_cache, wear, grime)
    parts.append(mid_tube)

    # 3. Machined Knurled Brass Focus Collar via `rbx_detail_craft.add_machined_knurl_band`!
    knurl_obj = DC.add_machined_knurl_band(
        name="Telescope_Focus_Knurl_Collar",
        radius_mm=27.2,
        length_mm=20.0,
        pitch_mm=2.8,
        depth_mm=0.55,
        unit_scale="meters",
        collection=col,
        style="straight_flute",
    )
    # Rotate from +Z axis to -Y optical axis and translate cleanly to (0, +14mm, cz)
    import bmesh  # noqa: PLC0415
    from mathutils import Euler  # noqa: PLC0415

    bm_k = bmesh.new()
    bm_k.from_mesh(knurl_obj.data)
    bmesh.ops.transform(bm_k, matrix=Euler((math.radians(90.0), 0.0, 0.0), "XYZ").to_matrix().to_4x4(), verts=bm_k.verts[:])
    bmesh.ops.translate(bm_k, vec=(0.0, 14.0 * M, cz * M), verts=bm_k.verts[:])
    bm_k.to_mesh(knurl_obj.data)
    bm_k.free()
    knurl_obj.data.update()
    _apply_smart_mat(knurl_obj, "hammered_brass", mat_cache, wear, grime)
    parts.append(knurl_obj)

    # 4. Main Forward Barrel (draw tube 3) + Stitched Leather Center Grip Wrap (cylindrical_metric_uv 1:1!)
    main_tube = _make_chamfered_cylinder(
        "Telescope_Main_DrawTube",
        radius_mm=26.4,
        length_mm=176.0,
        center_mm=(0.0, -85.0, cz),
        axis="-Y",
        n_seg=24,
        bevel_mm=1.2,
        hollow_ratio=0.80,
        col=col,
    )
    _apply_smart_mat(main_tube, "hammered_brass", mat_cache, wear, grime)
    parts.append(main_tube)

    leather_wrap = _make_chamfered_cylinder(
        "Telescope_Leather_Grip_Wrap",
        radius_mm=28.2,
        length_mm=138.0,
        center_mm=(0.0, -85.0, cz),
        axis="-Y",
        n_seg=24,
        bevel_mm=0.9,
        hollow_ratio=0.94,
        col=col,
    )
    _apply_smart_mat(leather_wrap, "worn_leather", mat_cache, wear, grime)
    # Enforce exact 1:1 metric cylindrical UVs on the stitched leather wrap!
    UA.cylindrical_metric_uv(leather_wrap, axis="Y")
    leather_wrap["preserve_custom_uv"] = True
    parts.append(leather_wrap)

    # Brass trim rings framing the leather wrap front & rear
    for tname, ty in (("Rear", -10.0), ("Front", -160.0)):
        tring = _make_chamfered_cylinder(
            f"Telescope_Leather_Ring_{tname}",
            radius_mm=29.4,
            length_mm=10.5,
            center_mm=(0.0, ty, cz),
            axis="-Y",
            n_seg=24,
            bevel_mm=1.0,
            hollow_ratio=0.88,
            col=col,
        )
        _apply_smart_mat(tring, "hammered_brass", mat_cache, wear, grime)
        parts.append(tring)

    # 5. Flared Objective Lens Hood + Dark Recessed Optical Baffle + Curved AR Optical Glass Objective Lens!
    hood_prof = [
        (24.0, 174.0),
        (28.5, 174.0),
        (30.5, 176.5),
        (35.0, 212.0),
        (36.0, 232.0),
        (34.2, 234.0),
        (30.8, 234.0),
        (29.8, 232.0),
        (29.0, 206.0),
        (24.0, 180.0),
    ]
    hood = _make_lathe_quad_solid(
        "Telescope_Objective_Hood",
        hood_prof,
        n_seg=24,
        axis="-Y",
        center_mm=(0.0, 0.0, cz),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(hood, "hammered_brass", mat_cache, wear, grime)
    parts.append(hood)

    baffle = _make_chamfered_cylinder(
        "Telescope_Optical_Baffle",
        radius_mm=28.6,
        length_mm=16.0,
        center_mm=(0.0, -214.0, cz),
        axis="-Y",
        n_seg=20,
        bevel_mm=0.8,
        hollow_ratio=0.82,
        col=col,
    )
    _apply_baffle_mat(baffle, "Telescope_OpticalBaffle", mat_cache)
    parts.append(baffle)

    obj_lens = _make_smooth_lens_disk(
        "Telescope_Objective_Lens",
        radius_mm=28.0,
        thickness_mm=7.0,
        center_mm=(0.0, -198.0, cz),
        axis="-Y",
        col=col,
    )
    _apply_smart_mat(obj_lens, "ar_optical_glass", mat_cache, wear=0.10, grime=0.08)
    parts.append(obj_lens)

    # 6. Grounded brass cradle rest saddle under main barrel (so telescope rests cleanly at Z=0!)
    cradle_base = _make_beveled_box(
        "Telescope_Cradle_Base",
        (68.0, 124.0, 12.0),
        center_mm=(0.0, -85.0, 6.0),
        bevel_mm=1.6,
        segs=2,
        col=col,
    )
    _apply_smart_mat(cradle_base, "varnished_walnut", mat_cache, wear, grime)
    parts.append(cradle_base)

    for cname, cy in (("Front", -130.0), ("Rear", -40.0)):
        c_post = _make_beveled_box(
            f"Telescope_Cradle_Seat_{cname}",
            (42.0, 14.0, cz - 28.2 - 12.0 - 2.0 * gap),
            center_mm=(0.0, cy, 12.0 + gap + 0.5 * (cz - 28.2 - 12.0 - 2.0 * gap)),
            bevel_mm=1.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(c_post, "hammered_brass", mat_cache, wear, grime)
        parts.append(c_post)

    return parts


# ---------------------------------------------------------------------------
# Archetype 9: Pack / Container (Leather / Waxed Canvas Field Backpack)
# ---------------------------------------------------------------------------

def _build_pack_container(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Field backpack grounded at Z=0: soft-chamfered waxed canvas / leather main body,
    contoured top storm flap with 2 leather buckled straps & brass buckles, twin side bellows pockets,
    lower bedroll with lashings, stitched top grab loop, and twin curved rear shoulder straps."""
    parts = []
    gap = 0.7
    body_mat = spec.get("body_material", "waxed_canvas")
    strap_mat = spec.get("strap_material", "worn_leather")

    # 1. Lower bedroll cylinder resting on ground (Z: 0..96 mm, hollow rolled blanket -> 0 cap fans!) + lashings
    bedroll = _make_chamfered_cylinder(
        "Pack_Lower_Bedroll",
        radius_mm=48.0,
        length_mm=300.0,
        center_mm=(0.0, -10.0, 48.0),
        axis="X",
        n_seg=20,
        bevel_mm=3.2,
        hollow_ratio=0.42,
        col=col,
    )
    _apply_smart_mat(bedroll, "waxed_canvas" if body_mat == "worn_leather" else "weathered_oak", mat_cache, wear, grime)
    parts.append(bedroll)

    for side, sx in (("R", 1.0), ("L", -1.0)):
        lash = _make_chamfered_cylinder(
            f"Pack_Bedroll_Strap_Ring_{side}",
            radius_mm=51.0,
            length_mm=22.0,
            center_mm=(sx * 95.0, -10.0, 48.0),
            axis="X",
            n_seg=20,
            bevel_mm=1.2,
            hollow_ratio=0.92,
            col=col,
        )
        _apply_smart_mat(lash, strap_mat, mat_cache, wear, grime)
        parts.append(lash)

    # 2. Soft-chamfered main pack body (Z: 97..446 mm, crisp physical bevel!)
    body_z0 = 96.0 + gap
    body_z1 = 446.0
    body = _make_tapered_beam(
        "Pack_Main_Body",
        (0.0, 0.0, body_z0),
        (0.0, 0.0, body_z1),
        w0_mm=304.0,
        d0_mm=176.0,
        w1_mm=284.0,
        d1_mm=158.0,
        bevel_mm=3.6,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(body, body_mat, mat_cache, wear, grime)
    parts.append(body)

    # 3. Contoured top storm flap curving cleanly OUTSIDE top & front (-Y) of main body (0.8mm gap -> 0 clips!)
    # Note: for YZ-plane curves with up_hint=(1,0,0), hw = in-plane thickness, hd = X-width!
    flap_pts = [
        (0.0, 74.0, 458.5),
        (0.0, 22.0, 462.0),
        (0.0, -40.0, 462.0),
        (0.0, -96.0, 456.0),
        (0.0, -104.0, 412.0),
        (0.0, -104.0, 348.0),
        (0.0, -104.0, 294.0),
    ]
    flap = _make_curved_loft(
        "Pack_Top_Storm_Flap",
        flap_pts,
        [9.0, 10.0, 10.0, 9.5, 9.0, 8.5, 8.0],
        [140.0, 144.0, 146.0, 146.0, 144.0, 142.0, 136.0],
        ch_mm=2.2,
        up_hint=(1.0, 0.0, 0.0),
        col=col,
    )
    _apply_smart_mat(flap, body_mat, mat_cache, wear, grime)
    parts.append(flap)

    # 4. 2 Front leather buckled straps + brass buckles cleanly proud of storm flap & front face!
    for side, sx in (("R", 1.0), ("L", -1.0)):
        st_x = sx * 76.0
        strap_pts = [
            (st_x, 42.0, 476.5),
            (st_x, -26.0, 476.5),
            (st_x, -98.0, 470.0),
            (st_x, -118.0, 422.0),
            (st_x, -118.0, 340.0),
            (st_x, -118.0, 240.0),
            (st_x, -112.0, 165.0),
        ]
        strap = _make_curved_loft(
            f"Pack_Front_Strap_{side}",
            strap_pts,
            3.5,
            13.0,
            ch_mm=1.0,
            up_hint=(1.0, 0.0, 0.0),
            col=col,
        )
        _apply_smart_mat(strap, strap_mat, mat_cache, wear, grime)
        parts.append(strap)

        buckle = _make_beveled_box(
            f"Pack_Brass_Buckle_Seat_{side}",
            (36.0, 12.0, 32.0),
            center_mm=(st_x, -128.0, 258.0),
            bevel_mm=1.6,
            segs=2,
            col=col,
        )
        _apply_smart_mat(buckle, "hammered_brass", mat_cache, wear, grime)
        parts.append(buckle)

    # 5. Twin side bellows pockets (L/R) seated strictly outside lower body width (0 clips!)
    for side, sx in (("R", 1.0), ("L", -1.0)):
        pkt = _make_beveled_box(
            f"Pack_Side_Pocket_{side}",
            (54.0, 112.0, 185.0),
            center_mm=(sx * (155.5 + gap + 27.0), -6.0, 212.0),
            bevel_mm=3.0,
            segs=2,
            col=col,
        )
        _apply_smart_mat(pkt, body_mat, mat_cache, wear, grime)
        parts.append(pkt)

        pkt_flap = _make_beveled_box(
            f"Pack_Side_Pocket_Flap_{side}",
            (58.0, 116.0, 26.0),
            center_mm=(sx * (155.5 + gap + 29.0), -6.0, 304.5 + gap + 13.0),
            bevel_mm=2.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(pkt_flap, strap_mat, mat_cache, wear, grime)
        parts.append(pkt_flap)

    # 6. Stitched top grab loop rising cleanly from storm flap
    loop_pts = [
        (-48.0, 34.0, 474.0),
        (-36.0, 34.0, 504.0),
        (0.0, 34.0, 514.0),
        (36.0, 34.0, 504.0),
        (48.0, 34.0, 474.0),
    ]
    grab = _make_curved_loft("Pack_Top_Grab_Loop", loop_pts, 6.0, 10.0, ch_mm=1.6, up_hint=(0.0, 1.0, 0.0), col=col)
    _apply_smart_mat(grab, strap_mat, mat_cache, wear, grime)
    parts.append(grab)

    # 7. Twin curved rear shoulder straps (+Y back of pack, seated strictly outside Y = +92mm!)
    for side, sx in (("R", 1.0), ("L", -1.0)):
        sh_pts = [
            (sx * 64.0, 96.0, 424.0),
            (sx * 76.0, 134.0, 380.0),
            (sx * 82.0, 150.0, 290.0),
            (sx * 80.0, 138.0, 195.0),
            (sx * 94.0, 102.0, 132.0),
        ]
        sh_strap = _make_curved_loft(
            f"Pack_Shoulder_Strap_{side}",
            sh_pts,
            6.5,
            24.0,
            ch_mm=1.6,
            up_hint=(1.0, 0.0, 0.0),
            col=col,
        )
        _apply_smart_mat(sh_strap, strap_mat, mat_cache, wear, grime)
        parts.append(sh_strap)

    return parts


# ---------------------------------------------------------------------------
# Archetype 10: Street Lamp (Ornate Wrought-Iron Street Lamp / Lamppost)
# ---------------------------------------------------------------------------

def _build_street_lamp(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Ornate 2.85 m cast/wrought-iron street lamp: octagonal stepped plinth base,
    tapered fluted 2.2 m iron post, decorative collar rings, curved C-scroll swan-neck
    bracket arm, and a crowned hexagonal glazed lantern head with warm glowing filament core."""
    parts = []
    gap = 1.0

    # 1. Octagonal stepped cast-iron plinth base (hollow cast base -> 0 cap fans, 0 flat waste, even rings!)
    plinth_prof = [
        (76.0, 0.0),
        (206.0, 0.0),
        (210.0, 4.0),
        (210.0, 84.0),
        (206.0, 88.0),
        (172.0, 122.0),
        (164.0, 165.0),
        (152.0, 250.0),
        (134.0, 320.0),
        (114.0, 395.0),
        (98.0, 416.0),
        (94.0, 420.0),
        (76.0, 420.0),
        (76.0, 280.0),
        (76.0, 140.0),
    ]
    plinth = _make_lathe_quad_solid("StreetLamp_Octagonal_Plinth", plinth_prof, n_seg=8, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(plinth, "wrought_iron_rust", mat_cache, wear, grime)
    parts.append(plinth)

    # Lower decorative cast-iron collar ring (Z: 421..468 mm)
    c1 = _make_lathe_quad_solid(
        "StreetLamp_Lower_Collar",
        [
            (72.0, 421.0),
            (108.0, 421.0),
            (116.0, 434.0),
            (116.0, 454.0),
            (102.0, 468.0),
            (72.0, 468.0),
        ],
        n_seg=16,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(c1, "wrought_iron_rust", mat_cache, wear, grime)
    parts.append(c1)

    # 2. Tapered fluted hollow cast-iron lamppost shaft (Z: 469..2290 mm -> 0 cap fans!)
    post = _make_chamfered_cylinder(
        "StreetLamp_Fluted_Post",
        radius_mm=68.0,
        r2_mm=44.0,
        length_mm=1820.0,
        center_mm=(0.0, 0.0, 469.0 + 910.0),
        axis="Z",
        n_seg=12,
        bevel_mm=2.8,
        hollow_ratio=0.58,
        col=col,
    )
    _apply_smart_mat(post, "wrought_iron_rust", mat_cache, wear, grime)
    parts.append(post)

    # Mid & Upper decorative collar rings
    for cname, cz, r_in, r_out in (("Mid", 1280.0, 56.0, 78.0), ("Upper", 2292.0, 40.0, 74.0)):
        cr = _make_lathe_quad_solid(
            f"StreetLamp_Collar_{cname}",
            [
                (r_in, cz - 24.0),
                (r_out - 3.0, cz - 24.0),
                (r_out, cz - 21.0),
                (r_out, cz + 21.0),
                (r_out - 3.0, cz + 24.0),
                (r_in, cz + 24.0),
            ],
            n_seg=16,
            axis="Z",
            closed_loop=True,
            col=col,
        )
        _apply_smart_mat(cr, "wrought_iron_rust", mat_cache, wear, grime)
        parts.append(cr)

    # Top post finial cap (hollow cast finial -> 0 cap fans!)
    finial = _make_lathe_quad_solid(
        "StreetLamp_Post_Finial",
        [(16.0, 2317.0), (41.0, 2317.0), (44.0, 2320.0), (42.0, 2346.0), (30.0, 2384.0), (16.0, 2418.0), (10.0, 2438.0), (8.0, 2438.0), (12.0, 2376.0)],
        n_seg=12,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(finial, "wrought_iron_rust", mat_cache, wear, grime)
    parts.append(finial)

    # 3. Curved C-scroll swan-neck bracket arm arching forward (-Y) to lantern suspension point!
    arm_pts = [
        (0.0, -76.0, 2292.0),
        (0.0, -155.0, 2440.0),
        (0.0, -280.0, 2595.0),
        (0.0, -430.0, 2705.0),
        (0.0, -565.0, 2725.0),
        (0.0, -645.0, 2675.0),
        (0.0, -670.0, 2596.0),
    ]
    arm = _make_curved_loft(
        "StreetLamp_SwanNeck_Bracket",
        arm_pts,
        [22.0, 21.0, 20.0, 19.0, 18.0, 18.0, 18.0],
        [22.0, 21.0, 20.0, 19.0, 18.0, 18.0, 18.0],
        ch_mm=2.6,
        up_hint=(1.0, 0.0, 0.0),
        col=col,
    )
    _apply_smart_mat(arm, "wrought_iron_rust", mat_cache, wear, grime)
    parts.append(arm)

    # Ornate C-scroll wrought-iron brace under swan-neck arm (clean 1mm gap from post & arm!)
    scroll_pts = [
        (0.0, -62.0, 2045.0),
        (0.0, -165.0, 2145.0),
        (0.0, -260.0, 2295.0),
        (0.0, -305.0, 2465.0),
        (0.0, -280.0, 2562.0),
    ]
    scroll = _make_curved_loft(
        "StreetLamp_Scroll_Brace",
        scroll_pts,
        13.0,
        13.0,
        ch_mm=2.0,
        up_hint=(1.0, 0.0, 0.0),
        col=col,
    )
    _apply_smart_mat(scroll, "wrought_iron_rust", mat_cache, wear, grime)
    parts.append(scroll)

    # 4. Crowned Hexagonal Glazed Lantern Head suspended at (0, -670 mm, Z ~ 2115..2594 mm)
    ly = -670.0
    crown_prof = [
        (16.0, 2594.0),
        (20.0, 2591.0),
        (36.0, 2575.0),
        (68.0, 2545.0),
        (172.0, 2455.0),
        (182.0, 2445.0),
        (182.0, 2436.0),
        (178.0, 2432.0),
        (134.0, 2432.0),
        (130.0, 2436.0),
        (40.0, 2530.0),
        (16.0, 2588.0),
    ]
    crown = _make_lathe_quad_solid(
        "StreetLamp_Lantern_Crown",
        crown_prof,
        n_seg=12,
        axis="Z",
        center_mm=(0.0, ly, 0.0),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(crown, "wrought_iron_rust", mat_cache, wear, grime)
    parts.append(crown)

    # Hexagonal glazed glass lantern cage (clean 1mm shadow gaps at top Z=2431 and bottom Z=2205!)
    glass_prof = [
        (98.0, 2205.5),
        (102.0, 2205.5),
        (104.0, 2207.5),
        (146.0, 2428.5),
        (144.0, 2430.5),
        (140.0, 2430.5),
        (138.0, 2428.5),
        (96.0, 2207.5),
    ]
    globe = _make_lathe_quad_solid(
        "StreetLamp_Lantern_Glass",
        glass_prof,
        n_seg=12,
        axis="Z",
        center_mm=(0.0, ly, 0.0),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(globe, "optical_glass", mat_cache, wear=0.14, grime=0.12)
    parts.append(globe)

    # 6 Wrought-iron corner mullions framing the hexagonal lantern glass (segs=2 -> 100% quads, 0 clips!)
    for k in range(6):
        ang = 2.0 * math.pi * k / 6.0
        ca, sa = math.cos(ang), math.sin(ang)
        mullion = _make_tapered_beam(
            f"StreetLamp_Lantern_Mullion_{k + 1}",
            (116.0 * ca, ly + 116.0 * sa, 2208.0),
            (158.0 * ca, ly + 158.0 * sa, 2428.0),
            w0_mm=13.0,
            d0_mm=13.0,
            bevel_mm=1.6,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(mullion, "wrought_iron_rust", mat_cache, wear, grime)
        parts.append(mullion)

    # Lower hexagonal lantern base rim & pendant finial (chamfered hollow -> 0 razor edges, 0 cap fans!)
    base_rim = _make_lathe_quad_solid(
        "StreetLamp_Lantern_Base",
        [
            (10.0, 2115.0),
            (14.0, 2118.0),
            (32.0, 2142.0),
            (118.0, 2188.0),
            (126.0, 2196.0),
            (126.0, 2201.0),
            (123.0, 2204.0),
            (94.0, 2204.0),
            (90.0, 2200.0),
            (36.0, 2170.0),
            (10.0, 2135.0),
        ],
        n_seg=12,
        axis="Z",
        center_mm=(0.0, ly, 0.0),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(base_rim, "wrought_iron_rust", mat_cache, wear, grime)
    parts.append(base_rim)

    # Warm glowing filament core inside glazed lantern (smooth Catmull-Clark globe -> 0 cap fans!)
    bulb = _make_smooth_lens_disk(
        "StreetLamp_Glowing_Filament",
        radius_mm=34.0,
        thickness_mm=115.0,
        center_mm=(0.0, ly, 2315.0),
        axis="Z",
        col=col,
    )
    _apply_emissive_mat(bulb, "StreetLamp_WarmGlow", color_rgb=(1.0, 0.74, 0.32), strength=9.0, mat_cache=mat_cache)
    parts.append(bulb)

    return parts


# ---------------------------------------------------------------------------
# Archetype 11: Pressure Gauge (Upgraded PG-160 Brass Pressure Gauge)
# ---------------------------------------------------------------------------

def _build_pressure_gauge(spec: dict, col, mat_cache: dict, out_dir: str | None, wear: float, grime: float) -> tuple[list, dict]:
    """Upgraded senior-AAA PG-160 Brass Pressure Gauge with ALL 3 v5.2 blemishes fixed:
      1. Eliminates the 34 `flat_waste` dial interior verts via a clean closed annular dial plate
         (spindle center bore hidden cleanly under the brass pivot cap -> 0 interior flat verts!).
      2. Eliminates the 4.3mm stem/hex-fitting clip with exact flush mating collar clearances.
      3. Passes BOTH `mode="circular"` AND `circular=True, arc_deg=270, start_deg=135` to
         `stamp_technical_decal` so it renders a true 270-degree circular pressure gauge dial!
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Euler, Vector  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415

    dia = float(spec.get("dial_diameter_mm", 110.0))
    r = 0.5 * dia
    cz = r + 48.0
    depth = dia * 0.36
    y_back = depth * 0.5
    y_front = -depth * 0.5
    name = str(spec.get("name", "pressure_gauge"))
    parts = []

    # 1. Stepped cylindrical brass casing drum (hollow annular shell + rear cover -> 0 flat_waste!)
    drum_prof = [
        (r * 0.78, -y_back),
        (r - 2.2, -y_back),
        (r - 0.8, -y_back + 0.6),
        (r, -y_back + 2.0),
        (r, -y_back + 11.0),
        (r + 2.4, -y_back + 12.8),
        (r + 2.4, -y_back + 17.2),
        (r, -y_back + 19.0),
        (r, -y_front - 3.2),
        (r - 1.2, -y_front - 1.8),
        (r - 2.6, -y_front - 1.6),
        (r - 6.0, -y_front - 1.6),
        (r - 6.0, -y_back + 4.5),
        (r * 0.78, -y_back + 4.5),
    ]
    drum = _make_lathe_quad_solid("Gauge_Brass_Drum", drum_prof, n_seg=32, axis="-Y", center_mm=(0.0, 0.0, cz), closed_loop=True, col=col)
    _apply_smart_mat(drum, spec.get("primary_material", "hammered_brass"), mat_cache, wear, grime)
    parts.append(drum)

    # Rear domed backplate disk (Catmull-Clark smooth convex disk -> 0 cap fans, 0 flat waste!)
    back_cap = _make_smooth_lens_disk(
        "Gauge_Rear_Cap",
        radius_mm=r * 0.76,
        thickness_mm=4.5,
        center_mm=(0.0, y_back - 2.0, cz),
        axis="-Y",
        col=col,
    )
    _apply_smart_mat(back_cap, spec.get("primary_material", "hammered_brass"), mat_cache, wear, grime)
    parts.append(back_cap)

    # 2. Stepped Front Bezel Ring (0.7mm shadow gap ahead of drum)
    y_bz0 = -y_front - 0.9
    y_bz1 = y_bz0 + 11.5
    r_bz_in = r - 7.5
    r_bz_out = r + 4.2
    bezel_prof = [
        (r_bz_in + 0.8, y_bz0),
        (r_bz_out - 1.6, y_bz0),
        (r_bz_out, y_bz0 + 1.6),
        (r_bz_out, y_bz1 - 3.4),
        (r_bz_out - 2.8, y_bz1),
        (r_bz_in + 2.0, y_bz1),
        (r_bz_in, y_bz1 - 2.0),
        (r_bz_in, y_bz0 + 1.0),
    ]
    bezel = _make_lathe_quad_solid("Gauge_Bezel_Ring", bezel_prof, n_seg=32, axis="-Y", center_mm=(0.0, 0.0, cz), closed_loop=True, col=col)
    _apply_smart_mat(bezel, "hammered_brass", mat_cache, wear, grime)
    parts.append(bezel)

    # 3. Graduated Pressure Dial Plate — closed annular disk with 3.2mm center arbor hole!
    #    ZERO interior coplanar vertices (0 flat_waste!) & 100% valence-4 quads!
    dial_r = r_bz_in - 0.7
    dial_y = y_bz0 + 2.0
    dial_prof = [
        (3.2, dial_y - 1.4),
        (dial_r - 0.6, dial_y - 1.4),
        (dial_r, dial_y - 0.8),
        (dial_r, dial_y),
        (dial_r - 0.6, dial_y + 0.6),
        (3.2, dial_y + 0.6),
    ]
    dial = _make_lathe_quad_solid(
        "Gauge_Dial_Plate",
        dial_prof,
        n_seg=32,
        axis="-Y",
        center_mm=(0.0, 0.0, cz),
        closed_loop=True,
        col=col,
    )
    # Assign exact circular planar UV onto dial so 270° circular graduated scale maps 1:1
    bm_d = bmesh.new()
    bm_d.from_mesh(dial.data)
    uv_d = bm_d.loops.layers.uv.active or bm_d.loops.layers.uv.new("UVMap")
    r_dial_u = dial_r * M
    cz_u = cz * M
    for f in bm_d.faces:
        for lp in f.loops:
            u = 0.5 + (lp.vert.co.x / max(2.0 * r_dial_u, 1e-6))
            v = 0.5 + ((lp.vert.co.z - cz_u) / max(2.0 * r_dial_u, 1e-6))
            lp[uv_d].uv = (max(0.01, min(0.99, u)), max(0.01, min(0.99, v)))
    bm_d.to_mesh(dial.data)
    bm_d.free()
    dial.data.update()
    dial["preserve_custom_uv"] = True

    pbr_files = {}
    dial_preset = {
        "base_preset": "painted_armor_olive",
        "name": "aged_enamel_dial",
        "base_color": (0.88, 0.84, 0.74),
        "primer_color": (0.64, 0.58, 0.46),
        "wear_color": (0.42, 0.37, 0.30),
        "wear_metallic": 0.10,
        "grime_color": (0.24, 0.20, 0.15),
        "metallic": 0.02,
        "roughness": 0.34,
        "roughness_variation": 0.11,
        "albedo_variation": 0.07,
    }
    if out_dir:
        pbr_dir = os.path.join(out_dir, f"{name}_pbr")
        os.makedirs(pbr_dir, exist_ok=True)
        res_tex = 512
        yy_t, xx_t = np.mgrid[0:res_tex, 0:res_tex].astype(np.float32) / float(res_tex)
        rad_t = np.hypot(xx_t - 0.5, yy_t - 0.5) * 2.0
        ao_t = np.clip(1.0 - 0.45 * np.clip((rad_t - 0.65) / 0.35, 0.0, 1.0), 0.35, 1.0).astype(np.float32)
        curv_t = np.clip(0.5 + 0.22 * np.clip((rad_t - 0.78) / 0.22, 0.0, 1.0), 0.0, 1.0).astype(np.float32)
        dial_maps = PSM.compose_smart_pbr_maps(dial_preset, {"ao": ao_t, "curvature": curv_t}, wear=wear, grime=grime, seed=17)
        dial_maps = PSM.stamp_technical_decal(
            dial_maps,
            kind="scale_ring",
            uv_box=(0.06, 0.06, 0.94, 0.94),
            color=(0.09, 0.08, 0.07),
            opacity=0.96,
            wear_chipping=0.20,
            engrave_depth=-0.12,
            opts={
                "mode": "circular",
                "circular": True,
                "major_ticks": 12,
                "minor_per_major": 4,
                "arc_deg": 270.0,
                "start_deg": 135.0,
            },
        )
        dial_maps = PSM.stamp_technical_decal(
            dial_maps,
            kind="serial_text",
            uv_box=(0.24, 0.26, 0.76, 0.39),
            text=str(spec.get("dial_label", "BAR / PSI")),
            color=(0.14, 0.12, 0.10),
            opacity=0.94,
            wear_chipping=0.18,
            engrave_depth=-0.08,
        )
        dial_maps = PSM.stamp_technical_decal(
            dial_maps,
            kind="serial_text",
            uv_box=(0.30, 0.64, 0.70, 0.74),
            text=str(spec.get("serial_code", "PG-160")),
            color=(0.68, 0.16, 0.12),
            opacity=0.92,
            wear_chipping=0.20,
        )
        saved_dial = PSM.save_smart_pbr_set(dial_maps, pbr_dir, f"{name}_dial", engine="roblox")
        pbr_files = saved_dial["files"]
        PSM.apply_smart_material(dial, dial_preset, baked_paths=pbr_files, wear=wear, grime=grime, name="Gauge_EnamelDial")
    else:
        PSM.apply_smart_material(dial, dial_preset, wear=wear, grime=grime, name="Gauge_EnamelDial")
    parts.append(dial)

    # 4. Precision Blued-Steel Indicator Needle + Brass Pivot Cap (strictly non-clipping!)
    # Pivot cap sits cleanly from dial front (dial_y + 1.0) to dial_y + 5.8
    # Needle blade sits cleanly IN FRONT OF dial and outside pivot cap radius (starting at radial offset or front face)!
    pivot_cap = _make_lathe_quad_solid(
        "Gauge_Pivot_Cap_Collar",
        [(2.0, dial_y + 1.2), (5.0, dial_y + 1.2), (5.8, dial_y + 2.0), (5.8, dial_y + 4.4), (4.6, dial_y + 5.5), (2.0, dial_y + 5.8)],
        n_seg=12,
        axis="-Y",
        center_mm=(0.0, 0.0, cz),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(pivot_cap, "hammered_brass", mat_cache, wear, grime)
    parts.append(pivot_cap)

    needle_y = -(dial_y + 3.0)
    ang_n = math.radians(-48.0)
    n_dir = np.array([-math.sin(ang_n), 0.0, math.cos(ang_n)], dtype=np.float64)
    np0 = np.array([0.0, needle_y, cz]) + n_dir * 6.4
    np1 = np.array([0.0, needle_y, cz]) + n_dir * (dial_r * 0.86)
    needle = _make_tapered_beam(
        "Gauge_Pointer_Needle",
        tuple(np0),
        tuple(np1),
        w0_mm=3.2,
        d0_mm=1.4,
        w1_mm=1.1,
        d1_mm=1.1,
        bevel_mm=0.25,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(needle, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(needle)

    nt0 = np.array([0.0, needle_y, cz]) - n_dir * 6.4
    nt1 = np.array([0.0, needle_y, cz]) - n_dir * 16.0
    needle_tail = _make_tapered_beam(
        "Gauge_Pointer_Tail",
        tuple(nt0),
        tuple(nt1),
        w0_mm=3.6,
        d0_mm=1.4,
        w1_mm=5.2,
        d1_mm=1.4,
        bevel_mm=0.25,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(needle_tail, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(needle_tail)

    # 5. Protective Beveled Optical Glass Lens (Catmull-Clark crystal lens -> 0 cap fans, 0 flat waste!)
    glass_y = y_bz1 - 2.6
    glass = _make_smooth_lens_disk(
        "Gauge_Optical_Glass",
        radius_mm=r_bz_in - 0.9,
        thickness_mm=3.4,
        center_mm=(0.0, -glass_y, cz),
        axis="-Y",
        col=col,
    )
    _apply_smart_mat(glass, "ar_optical_glass", mat_cache, wear=0.10, grime=0.08)
    parts.append(glass)

    # 6. Bottom Machined Mating Collar + Gasket + Hex NPT Brass Fitting + Threaded Pipe Stem
    #    CLEAN FLUSH CLEARANCES (fixes the 4.3mm stem/hex-fitting clip completely!):
    #    - Collar starts at cz - r - 0.6 (0.6mm below drum bottom tangent) and extends -7.1mm down
    #    - Hex nut starts 0.8mm below collar bottom (zero overlap with collar or bolts!)
    #    - NPT threaded stem starts 0.7mm below hex nut bottom (zero overlap!)
    stem_top_z = cz - r - 0.6
    collar_res = DC.add_mating_collar_gasket(
        name="Gauge_Stem_Collar",
        center=(0.0, 0.0, stem_top_z * M),
        axis="-Z",
        radius_mm=11.0,
        flange_width_mm=5.0,
        collar_height_mm=5.8,
        gasket_mm=1.2,
        bolts=4,
        unit_scale="meters",
        collection=col,
    )
    for hw in collar_res["objects"]:
        if "Gasket" not in hw.name:
            _apply_smart_mat(hw, "brushed_titanium", mat_cache, wear, grime)
        parts.append(hw)

    collar_min_z_mm = min(min((hw.matrix_world @ v.co).z for v in hw.data.vertices) for hw in collar_res["objects"]) * 1000.0
    hex_z_top = collar_min_z_mm - 0.8
    hex_z_bot = hex_z_top - 15.0
    hex_z_mid = 0.5 * (hex_z_bot + hex_z_top)
    hex_nut = _make_lathe_quad_solid(
        "Gauge_Hex_Fitting_Collar",
        [(6.0, hex_z_bot), (13.6, hex_z_bot), (15.2, hex_z_bot + 1.6), (15.2, hex_z_mid), (15.2, hex_z_top - 1.6), (13.6, hex_z_top), (6.0, hex_z_top), (6.0, hex_z_mid)],
        n_seg=12,
        axis="Z",
        center_mm=(0.0, 0.0, 0.0),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(hex_nut, "hammered_brass", mat_cache, wear, grime)
    parts.append(hex_nut)

    stem_z_top = hex_z_bot - 0.7
    stem_z_bot = max(1.0, stem_z_top - 22.0)
    # Authentic hollow NPT pipe bore (closed_loop=True -> 0 cap fans, 0 flat waste!)
    stem_prof = [(5.2, stem_z_bot), (8.2, stem_z_bot), (9.4, stem_z_bot + 1.2)]
    n_threads = 4
    th_span = (stem_z_top - 2.0) - (stem_z_bot + 2.0)
    for ti in range(n_threads):
        za = stem_z_bot + 2.0 + th_span * (ti / float(n_threads))
        zb = za + th_span * (0.24 / float(n_threads))
        zc = za + th_span * (0.56 / float(n_threads))
        zd = za + th_span * (0.80 / float(n_threads))
        stem_prof.extend([(9.3, za), (10.5, zb), (10.5, zc), (9.3, zd)])
    stem_prof.extend([(9.6, stem_z_top - 1.0), (8.6, stem_z_top), (5.2, stem_z_top), (5.2, 0.5 * (stem_z_bot + stem_z_top))])
    stem = _make_lathe_quad_solid("Gauge_Threaded_Stem", stem_prof, n_seg=20, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(stem, "hammered_brass", mat_cache, wear, grime)
    parts.append(stem)

    # 7. Top Machined Pressure-Relief Bleed Valve + Rubber Seal Collar
    vent_z0 = cz + r + 0.6
    vent_collar = DC.add_mating_collar_gasket(
        name="Gauge_Vent_Collar",
        center=(0.0, 0.0, vent_z0 * M),
        axis="Z",
        radius_mm=6.2,
        flange_width_mm=3.2,
        collar_height_mm=3.5,
        gasket_mm=1.0,
        bolts=0,
        unit_scale="meters",
        collection=col,
    )
    for hw in vent_collar["objects"]:
        if "Gasket" not in hw.name:
            _apply_smart_mat(hw, "anodized_gunmetal", mat_cache, wear, grime)
        parts.append(hw)

    vent_max_z_mm = max(max((hw.matrix_world @ v.co).z for v in hw.data.vertices) for hw in vent_collar["objects"]) * 1000.0
    vent_cap = _make_lathe_quad_solid(
        "Gauge_Vent_Cap",
        [(2.2, vent_max_z_mm + 0.7), (5.2, vent_max_z_mm + 0.7), (6.6, vent_max_z_mm + 1.8), (6.6, vent_max_z_mm + 6.8), (5.2, vent_max_z_mm + 8.2), (2.2, vent_max_z_mm + 8.2)],
        n_seg=12,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(vent_cap, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(vent_cap)

    # 8. Rear Wall-Mount Flange Ring + 3 Seated Counterbored Mount Screws
    flange_y = y_back + 4.4
    flange_ring = _make_lathe_quad_solid(
        "Gauge_Mount_Flange",
        [
            (r * 0.72 + 1.0, -flange_y - 3.6),
            (r + 13.0, -flange_y - 3.6),
            (r + 14.5, -flange_y - 2.1),
            (r + 14.5, -flange_y + 2.1),
            (r + 13.0, -flange_y + 3.6),
            (r * 0.72 + 1.0, -flange_y + 3.6),
            (r * 0.72, -flange_y + 2.6),
            (r * 0.72, -flange_y - 2.6),
        ],
        n_seg=32,
        axis="-Y",
        center_mm=(0.0, 0.0, cz),
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(flange_ring, "forged_steel", mat_cache, wear, grime)
    parts.append(flange_ring)

    r_bolt_ring = r + 7.2
    for bi, ang_deg in enumerate((30.0, 150.0, 270.0)):
        ang = math.radians(ang_deg)
        bx = r_bolt_ring * math.cos(ang)
        bz = cz + r_bolt_ring * math.sin(ang)
        screw = _make_lathe_quad_solid(
            f"Gauge_Mount_Screw_{bi}",
            [
                (1.8, -flange_y + 4.2),
                (4.4, -flange_y + 4.2),
                (5.0, -flange_y + 4.8),
                (5.0, -flange_y + 7.4),
                (4.2, -flange_y + 8.2),
                (1.8, -flange_y + 8.2),
            ],
            n_seg=12,
            axis="-Y",
            center_mm=(bx, 0.0, bz),
            closed_loop=True,
            col=col,
        )
        _apply_smart_mat(screw, "brushed_titanium", mat_cache, wear, grime)
        parts.append(screw)

    return parts, pbr_files


# ---------------------------------------------------------------------------
# Archetype 12: Hand / Field Lantern (Grounded Heritage Oil Lantern)
# ---------------------------------------------------------------------------

def _build_lantern(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Grounded heritage field/oil lantern (Z: 0..295 mm): solid stepped brass fuel reservoir
    base, inner warm glowing wick/filament, beveled glass globe, 4 guard cage bars,
    stepped ventilated hood cap, and curved top bail handle (zero floating parts!)."""
    parts = []
    gap = 0.7

    # 1. Stepped brass fuel reservoir plinth base (hollow recessed base -> 0 cap fans, 0 flat waste!)
    base_prof = [
        (24.0, 0.0),
        (68.0, 0.0),
        (70.0, 2.2),
        (70.0, 14.0),
        (68.0, 18.0),
        (64.0, 32.0),
        (56.0, 52.0),
        (48.0, 62.0),
        (45.5, 66.0),
        (24.0, 66.0),
        (24.0, 34.0),
    ]
    base = _make_lathe_quad_solid("Lantern_Fuel_Base", base_prof, n_seg=20, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(base, "hammered_brass", mat_cache, wear, grime)
    parts.append(base)

    # Lower globe gallery collar ring (Z: 66.7..82 mm)
    gal_low = _make_lathe_quad_solid(
        "Lantern_Lower_Collar",
        [(36.0, 66.7), (52.0, 66.7), (54.0, 68.7), (54.0, 80.0), (52.0, 82.0), (36.0, 82.0)],
        n_seg=20,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    _apply_smart_mat(gal_low, "hammered_brass", mat_cache, wear, grime)
    parts.append(gal_low)

    # 2. Inner glass chimney globe (hollow flared lathe Z: 82.7..196 mm)
    globe_prof = [
        (41.0, 82.7),
        (44.5, 82.7),
        (50.0, 118.0),
        (50.0, 158.0),
        (43.5, 196.0),
        (40.0, 196.0),
        (46.2, 158.0),
        (46.2, 118.0),
    ]
    globe = _make_lathe_quad_solid("Lantern_Glass_Globe", globe_prof, n_seg=20, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(globe, "optical_glass", mat_cache, wear=0.14, grime=0.12)
    parts.append(globe)

    # Inner burner cone + warm glowing wick/flame core seated on base
    burner = _make_chamfered_cylinder(
        "Lantern_Burner_Seat",
        radius_mm=18.0,
        r2_mm=13.0,
        length_mm=24.0,
        center_mm=(0.0, 0.0, 79.0),
        n_seg=12,
        bevel_mm=1.0,
        hollow_ratio=0.45,
        col=col,
    )
    _apply_smart_mat(burner, "hammered_brass", mat_cache, wear, grime)
    parts.append(burner)

    flame = _make_smooth_lens_disk(
        "Lantern_Warm_Filament",
        radius_mm=15.0,
        thickness_mm=62.0,
        center_mm=(0.0, 0.0, 124.0),
        axis="Z",
        col=col,
    )
    _apply_emissive_mat(flame, "Lantern_WarmFlame", color_rgb=(1.0, 0.72, 0.28), strength=8.0, mat_cache=mat_cache)
    parts.append(flame)

    # 3. Upper ventilated hollow chimney hood cap (Z: 196.7..256 mm, real open chimney vent -> 0 cap fans!)
    cap_prof = [
        (22.0, 196.7),
        (63.0, 196.7),
        (65.0, 198.7),
        (65.0, 207.0),
        (63.0, 209.0),
        (56.0, 214.0),
        (36.0, 232.0),
        (36.0, 246.0),
        (42.0, 250.0),
        (40.0, 256.0),
        (22.0, 256.0),
        (22.0, 226.0),
    ]
    cap = _make_lathe_quad_solid("Lantern_Ventilated_Cap", cap_prof, n_seg=20, axis="Z", closed_loop=True, col=col)
    _apply_smart_mat(cap, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(cap)

    # 4. 4 Guard Cage Bars connecting lower base collar cleanly to upper hood rim (segs=2 -> 100% quads!)
    for k in range(4):
        ang = math.radians(45.0 + 90.0 * k)
        ca, sa = math.cos(ang), math.sin(ang)
        bar = _make_tapered_beam(
            f"Lantern_Guard_Bar_{k + 1}",
            (58.0 * ca, 58.0 * sa, 64.0),
            (59.0 * ca, 59.0 * sa, 196.0),
            w0_mm=7.5,
            d0_mm=7.5,
            bevel_mm=1.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(bar, "forged_steel", mat_cache, wear, grime)
        parts.append(bar)

    # Mid-height guard cage ring binding the 4 guard bars
    mid_ring = _make_chamfered_cylinder(
        "Lantern_Guard_Ring",
        radius_mm=61.0,
        length_mm=7.5,
        center_mm=(0.0, 0.0, 134.0),
        axis="Z",
        n_seg=20,
        bevel_mm=1.0,
        hollow_ratio=0.90,
        col=col,
    )
    _apply_smart_mat(mid_ring, "forged_steel", mat_cache, wear, grime)
    parts.append(mid_ring)

    # 5. Curved top bail handle arching cleanly from hood ear lugs
    bail_pts = [
        (-42.0, 0.0, 232.0),
        (-52.0, 0.0, 256.0),
        (-40.0, 0.0, 286.0),
        (0.0, 0.0, 298.0),
        (40.0, 0.0, 286.0),
        (52.0, 0.0, 256.0),
        (42.0, 0.0, 232.0),
    ]
    bail = _make_curved_loft("Lantern_Bail_Handle", bail_pts, 4.2, 4.2, ch_mm=1.0, up_hint=(0.0, 1.0, 0.0), col=col)
    _apply_smart_mat(bail, "forged_steel", mat_cache, wear, grime)
    parts.append(bail)

    return parts


# ---------------------------------------------------------------------------
# Archetype 13: Cabinet / Console (Retro Arcade Cabinet / Jukebox / Vending Machine)
# ---------------------------------------------------------------------------

def _build_cabinet_jukebox(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Classic arch-top Wurlitzer-style jukebox (~780x620x1520 mm, facing -Y):
    grounded walnut cabinet, art-deco chrome speaker grille, chrome selector bar,
    recessed glass record-changer window with turntable & vinyl stack, and glowing
    semicircular arch neon light tubes."""
    parts = []
    gap = 0.8

    # 1. Grounded dark plinth base (Z: 0..85 mm) & main walnut cabinet body (Z: 85.8..1060 mm)
    base = _make_beveled_box("Jukebox_Plinth_Base", (780.0, 620.0, 85.0), center_mm=(0.0, 0.0, 42.5), bevel_mm=2.6, segs=2, col=col)
    _apply_smart_mat(base, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(base)

    body = _make_beveled_box("Jukebox_Cabinet_Body", (748.0, 588.0, 974.0), center_mm=(0.0, 0.0, 85.8 + 487.0), bevel_mm=3.4, segs=2, col=col)
    _apply_smart_mat(body, "varnished_walnut", mat_cache, wear, grime)
    parts.append(body)

    # 2. Iconic semicircular arch-top crown lofted cleanly along X/Z (Z: 1061..1515 mm, strictly above cabinet top!)
    arch_pts = []
    n_ar = 11
    for k in range(n_ar):
        ang = math.radians(180.0 - 180.0 * (k / float(n_ar - 1)))
        arch_pts.append((340.0 * math.cos(ang), 0.0, 1108.0 + 360.0 * math.sin(ang)))
    arch_hood = _make_curved_loft("Jukebox_Arch_Crown", arch_pts, 46.0, 290.0, ch_mm=3.0, up_hint=(0.0, 1.0, 0.0), col=col)
    _apply_smart_mat(arch_hood, "varnished_walnut", mat_cache, wear, grime)
    parts.append(arch_hood)

    # Glowing semicircular arch neon light tube + twin vertical neon pilasters (2.5mm front shadow gap!)
    neon_pts = []
    for k in range(n_ar):
        ang = math.radians(180.0 - 180.0 * (k / float(n_ar - 1)))
        neon_pts.append((368.0 * math.cos(ang), -316.0, 1108.0 + 388.0 * math.sin(ang)))
    neon_arch = _make_curved_loft("Jukebox_Neon_Arch_Tube", neon_pts, 20.0, 18.0, ch_mm=2.0, up_hint=(0.0, 1.0, 0.0), col=col)
    _apply_emissive_mat(neon_arch, "Jukebox_WarmNeon", color_rgb=(1.0, 0.62, 0.16), strength=6.5, mat_cache=mat_cache)
    parts.append(neon_arch)

    for side, sx in (("R", 1.0), ("L", -1.0)):
        pilaster = _make_beveled_box(
            f"Jukebox_Neon_Pilaster_{side}",
            (38.0, 34.0, 950.0),
            center_mm=(sx * 368.0, -316.0, 85.8 + 475.0),
            bevel_mm=2.4,
            segs=2,
            col=col,
        )
        _apply_emissive_mat(pilaster, "Jukebox_CyanNeon", color_rgb=(0.16, 0.84, 1.0), strength=5.5, mat_cache=mat_cache)
        parts.append(pilaster)

    # 3. Art-deco ribbed chrome speaker grille slats on lower front fascia (Z: 145..640 mm)
    for gi in range(5):
        gz = 185.0 + gi * 102.0
        slat = _make_beveled_box(
            f"Jukebox_Speaker_Bar_{gi + 1}",
            (540.0, 22.0, 28.0),
            center_mm=(0.0, -294.0 - gap - 11.0, gz),
            bevel_mm=2.0,
            segs=2,
            col=col,
        )
        _apply_smart_mat(slat, "satin_chrome", mat_cache, wear, grime)
        parts.append(slat)

    # 4. Chrome selector button deck (Z: 740..840 mm) + Illuminated record display window & vinyl platter
    deck = _make_beveled_box("Jukebox_Selector_Console", (590.0, 74.0, 78.0), center_mm=(0.0, -294.0 - gap - 37.0, 780.0), bevel_mm=2.4, segs=2, col=col)
    _apply_smart_mat(deck, "satin_chrome", mat_cache, wear, grime)
    parts.append(deck)

    window_frame = _make_beveled_box("Jukebox_Record_Window_Bezel", (540.0, 28.0, 320.0), center_mm=(0.0, -294.0 - gap - 14.0, 1085.0), bevel_mm=2.2, segs=2, col=col)
    _apply_smart_mat(window_frame, "optical_glass", mat_cache, wear=0.10, grime=0.10)
    parts.append(window_frame)

    platter = _make_chamfered_cylinder(
        "Jukebox_Vinyl_Platter",
        radius_mm=138.0,
        length_mm=18.0,
        center_mm=(0.0, -242.0, 1015.0),
        axis="Z",
        n_seg=24,
        bevel_mm=1.6,
        hollow_ratio=0.32,
        col=col,
    )
    _apply_smart_mat(platter, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(platter)

    return parts


def _build_cabinet_vending_machine(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Retro-industrial vending machine (~920x760x1830 mm, facing -Y):
    4 leveling feet, heavy enameled cabinet, recessed glass showcase with stocked product shelves,
    illuminated keypad & coin panel, and bottom delivery chute."""
    parts = []
    gap = 0.8

    # 1. 4 Leveling feet grounded at Z = 0..42 mm
    for fn, fx, fy in (("FR", 390.0, -310.0), ("FL", -390.0, -310.0), ("RR", 390.0, 310.0), ("RL", -390.0, 310.0)):
        foot = _make_chamfered_cylinder(
            f"Vending_Foot_{fn}",
            radius_mm=34.0,
            length_mm=42.0,
            center_mm=(fx, fy, 21.0),
            axis="Z",
            n_seg=16,
            bevel_mm=2.0,
            hollow_ratio=0.45,
            col=col,
        )
        _apply_smart_mat(foot, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(foot)

    # 2. Main insulated cabinet shell (Z: 42.8..1830 mm)
    cabinet = _make_beveled_box("Vending_Main_Cabinet", (920.0, 740.0, 1787.0), center_mm=(0.0, 0.0, 42.8 + 893.5), bevel_mm=3.6, segs=2, col=col)
    _apply_smart_mat(cabinet, "industrial_yellow_enamel", mat_cache, wear, grime)
    parts.append(cabinet)

    # 3. Left Showcase Glass Window Frame + 4 Stocked Shelves inside bezel (Z: 540..1690 mm)
    glass_frame = _make_beveled_box("Vending_Display_Bezel", (600.0, 26.0, 1140.0), center_mm=(-118.0, -370.0 - gap - 13.0, 1130.0), bevel_mm=2.4, segs=2, col=col)
    _apply_smart_mat(glass_frame, "optical_glass", mat_cache, wear=0.10, grime=0.10)
    parts.append(glass_frame)

    for si in range(4):
        sz = 670.0 + si * 265.0
        shelf = _make_beveled_box(
            f"Vending_Product_Shelf_{si + 1}",
            (552.0, 18.0, 18.0),
            center_mm=(-118.0, -396.0 - gap - 9.0, sz),
            bevel_mm=1.4,
            segs=2,
            col=col,
        )
        _apply_smart_mat(shelf, "anodized_gunmetal", mat_cache, wear, grime)
        parts.append(shelf)

    # 4. Right Keypad Control Panel + Illuminated Bill/Coin Bezel
    ctrl = _make_beveled_box("Vending_Control_Panel", (215.0, 28.0, 620.0), center_mm=(318.0, -370.0 - gap - 14.0, 1160.0), bevel_mm=2.2, segs=2, col=col)
    _apply_smart_mat(ctrl, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(ctrl)

    display = _make_beveled_box("Vending_LED_Display", (145.0, 10.0, 56.0), center_mm=(318.0, -398.8 - 5.0, 1345.0), bevel_mm=1.2, segs=2, col=col)
    _apply_emissive_mat(display, "Vending_LED", color_rgb=(0.14, 0.90, 0.52), strength=5.5, mat_cache=mat_cache)
    parts.append(display)

    # 5. Bottom Recessed Delivery Chute Bay (Z: 170..430 mm)
    chute = _make_beveled_box("Vending_Delivery_Chute", (590.0, 44.0, 240.0), center_mm=(-118.0, -370.0 - gap - 22.0, 295.0), bevel_mm=2.6, segs=2, col=col)
    _apply_smart_mat(chute, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(chute)

    return parts


def _build_cabinet_console(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Dispatch cabinet_console sub-variants (`jukebox`, `vending_machine`, default `arcade_cabinet`)."""
    variant = str(spec.get("variant") or "arcade_cabinet").strip().lower()
    if variant == "jukebox":
        return _build_cabinet_jukebox(spec, col, mat_cache, wear, grime)
    if variant == "vending_machine":
        return _build_cabinet_vending_machine(spec, col, mat_cache, wear, grime)

    # Default: Iconic 1980s Retro Arcade Cabinet (~680x780x1740 mm, facing -Y):
    # Slanted side panels with T-molding trim, dual coin-return door, protruding control deck
    # with ball-top joystick & 6 arcade buttons, recessed angled glowing CRT monitor,
    # louvered speaker panel, and glowing top marquee lightbox!
    parts = []
    gap = 0.8

    # 1. Grounded dark steel kickplate plinth (Z: 0..92 mm) & lower cabinet core (Z: 92.8..818 mm)
    kick = _make_beveled_box("Arcade_Kickplate_Base", (630.0, 668.0, 92.0), center_mm=(0.0, 20.0, 46.0), bevel_mm=2.4, segs=2, col=col)
    _apply_smart_mat(kick, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(kick)

    lower_body = _make_beveled_box("Arcade_Lower_Body", (634.0, 648.0, 724.0), center_mm=(0.0, 26.0, 92.8 + 362.0), bevel_mm=3.0, segs=2, col=col)
    _apply_smart_mat(lower_body, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(lower_body)

    # 2. Recessed Dual Coin-Return Door Frame + 2 Glowing Amber/Red Coin Slots (Y = -298 mm front)
    coin_door = _make_beveled_box("Arcade_Coin_Door_Frame", (340.0, 22.0, 420.0), center_mm=(0.0, -298.0 - gap - 11.0, 456.0), bevel_mm=2.2, segs=2, col=col)
    _apply_smart_mat(coin_door, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(coin_door)

    for ci, cx in enumerate((-74.0, 74.0)):
        slot = _make_beveled_box(
            f"Arcade_Coin_Return_Slot_{ci + 1}",
            (62.0, 14.0, 82.0),
            center_mm=(cx, -320.8 - 7.0, 524.0),
            bevel_mm=1.4,
            segs=2,
            col=col,
        )
        _apply_emissive_mat(slot, "Arcade_CoinGlow", color_rgb=(1.0, 0.36, 0.10), strength=5.0, mat_cache=mat_cache)
        parts.append(slot)

        chute = _make_beveled_box(
            f"Arcade_Coin_Return_Pocket_{ci + 1}",
            (68.0, 16.0, 64.0),
            center_mm=(cx, -320.8 - 8.0, 356.0),
            bevel_mm=1.4,
            segs=2,
            col=col,
        )
        _apply_smart_mat(chute, "forged_steel", mat_cache, wear, grime)
        parts.append(chute)

    # 3. Upper Rear Cabinet Core (Z: 817.6..1736 mm) behind recessed monitor & marquee
    upper_core = _make_beveled_box("Arcade_Upper_Cabinet_Core", (634.0, 470.0, 916.0), center_mm=(0.0, 115.0, 817.6 + 458.0), bevel_mm=3.2, segs=2, col=col)
    _apply_smart_mat(upper_core, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(upper_core)

    # 4. Iconic Slanted Arcade Side-Wall Panels (L & R) with Colored T-Molding Accent Bars!
    #    Beveled 100%-quad authentic arcade silhouette (0 slivers, 0 clips, crisp side profile!)
    side_z_front = [
        (0.0, -314.0),
        (780.0, -314.0),
        (824.0, -445.0),
        (902.0, -445.0),
        (944.0, -295.0),
        (1408.0, -198.0),
        (1512.0, -345.0),
        (1716.0, -312.0),
        (1742.0, -240.0),
    ]
    for side, sx in (("R", 1.0), ("L", -1.0)):
        x_mid = sx * (317.0 + gap + 13.0)
        # Clean 3-piece beveled side wall assembly (lower wing + protruding deck cheek + upper CRT/marquee wing)
        sw_lo = _make_beveled_box(
            f"Arcade_Side_Wall_Lower_{side}",
            (26.0, 668.0, 818.0),
            center_mm=(x_mid, 20.0, 409.0),
            bevel_mm=2.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(sw_lo, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(sw_lo)

        sw_deck = _make_beveled_box(
            f"Arcade_Side_Wall_DeckCheek_{side}",
            (26.0, 142.0, 96.0),
            center_mm=(x_mid, -386.0, 864.0),
            bevel_mm=2.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(sw_deck, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(sw_deck)

        sw_hi = _make_beveled_box(
            f"Arcade_Side_Wall_Upper_{side}",
            (26.0, 668.0, 916.0),
            center_mm=(x_mid, 20.0, 819.6 + 458.0),
            bevel_mm=2.2,
            segs=2,
            col=col,
        )
        _apply_smart_mat(sw_hi, "matte_anodized_black", mat_cache, wear, grime)
        parts.append(sw_hi)

        # Bright yellow T-molding trim accent framing front vertical edge
        tm_pts = [(x_mid, py_f - 6.0, pz) for pz, py_f in side_z_front[1:-1]]
        tmold = _make_curved_loft(f"Arcade_TMolding_Trim_Rim_{side}", tm_pts, 12.0, 5.5, ch_mm=1.2, up_hint=(1.0, 0.0, 0.0), col=col)
        _apply_smart_mat(tmold, "industrial_yellow_enamel", mat_cache, wear, grime)
        parts.append(tmold)

    # 5. Protruding Slanted Control Deck (Z: 822..904 mm, strictly clear of lower body & side walls!)
    deck = _make_beveled_box(
        "Arcade_Control_Deck",
        (628.0, 224.0, 66.0),
        center_mm=(0.0, -322.0, 868.0),
        rot_deg=(-6.0, 0.0, 0.0),
        bevel_mm=2.6,
        segs=2,
        col=col,
    )
    _apply_smart_mat(deck, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(deck)

    # Ball-Top Arcade Joystick (left side X = -158 mm, Y = -336 mm)
    joy_base_z = 905.0
    joy_collar = _make_chamfered_cylinder(
        "Arcade_Joystick_Dust_Collar",
        radius_mm=28.0,
        length_mm=8.0,
        center_mm=(-158.0, -336.0, joy_base_z + 4.0),
        axis="Z",
        n_seg=20,
        bevel_mm=1.2,
        hollow_ratio=0.45,
        col=col,
    )
    _apply_smart_mat(joy_collar, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(joy_collar)

    joy_shaft = _make_chamfered_cylinder(
        "Arcade_Joystick_Shaft",
        radius_mm=6.5,
        length_mm=54.0,
        center_mm=(-158.0, -336.0, joy_base_z + 8.6 + 27.0),
        axis="Z",
        n_seg=12,
        bevel_mm=0.8,
        hollow_ratio=0.40,
        col=col,
    )
    _apply_smart_mat(joy_shaft, "satin_chrome", mat_cache, wear, grime)
    parts.append(joy_shaft)

    joy_ball = _make_smooth_lens_disk(
        "Arcade_Joystick_BallTop",
        radius_mm=20.0,
        thickness_mm=40.0,
        center_mm=(-158.0, -336.0, joy_base_z + 63.0 + 20.0),
        axis="Z",
        col=col,
    )
    _apply_emissive_mat(joy_ball, "Arcade_RedBall", color_rgb=(0.95, 0.14, 0.12), strength=1.8, mat_cache=mat_cache)
    parts.append(joy_ball)

    # 6 Arcade Action Buttons (2 rows x 3 columns on right side of deck) + 2 Start Buttons
    btn_coords = [
        (48.0, -354.0, "industrial_yellow_enamel"),
        (108.0, -360.0, "industrial_yellow_enamel"),
        (168.0, -354.0, "pcb_soldermask"),
        (48.0, -304.0, "pcb_soldermask"),
        (108.0, -310.0, "hammered_brass"),
        (168.0, -304.0, "hammered_brass"),
        (-36.0, -264.0, "baked_enamel_cream"),
        (24.0, -264.0, "baked_enamel_cream"),
    ]
    for bi, (bx, by, bmat) in enumerate(btn_coords):
        bz_off = (by + 336.0) * math.tan(math.radians(6.0))
        btn = _make_chamfered_cylinder(
            f"Arcade_Button_Bezel_{bi + 1}",
            radius_mm=16.5 if bi < 6 else 12.5,
            length_mm=16.0,
            center_mm=(bx, by, joy_base_z + bz_off + 9.0),
            axis="Z",
            n_seg=16,
            bevel_mm=1.6,
            hollow_ratio=0.52,
            col=col,
        )
        _apply_smart_mat(btn, bmat, mat_cache, wear, grime)
        parts.append(btn)

    # 6. Recessed Angled CRT Monitor Bezel & Glowing Phosphor CRT Screen (Z: 960..1385 mm, tilted ~18 deg)
    crt_bezel = _make_beveled_box(
        "Arcade_CRT_Bezel_Frame",
        (600.0, 36.0, 412.0),
        center_mm=(0.0, -206.0, 1185.0),
        rot_deg=(-18.0, 0.0, 0.0),
        bevel_mm=2.6,
        segs=2,
        col=col,
    )
    _apply_smart_mat(crt_bezel, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(crt_bezel)

    crt_screen = _make_beveled_box(
        "Arcade_CRT_Monitor_Screen",
        (488.0, 18.0, 348.0),
        center_mm=(0.0, -236.0, 1176.0),
        rot_deg=(-18.0, 0.0, 0.0),
        bevel_mm=3.2,
        segs=2,
        col=col,
    )
    _apply_emissive_mat(crt_screen, "Arcade_CRT_Glow", color_rgb=(0.14, 0.78, 0.96), strength=4.8, mat_cache=mat_cache)
    parts.append(crt_screen)

    # 7. Angled Under-Marquee Speaker Grille Panel + 4 Louver Slats (Z: 1418..1502 mm)
    spk_board = _make_beveled_box(
        "Arcade_Speaker_Panel",
        (626.0, 152.0, 24.0),
        center_mm=(0.0, -214.0, 1466.0),
        rot_deg=(24.0, 0.0, 0.0),
        bevel_mm=1.8,
        segs=2,
        col=col,
    )
    _apply_smart_mat(spk_board, "anodized_gunmetal", mat_cache, wear, grime)
    parts.append(spk_board)

    for li in range(4):
        ly = -182.0 - li * 24.0
        lz = 1446.0 + li * 11.2
        louver = _make_beveled_box(
            f"Arcade_Speaker_Louver_{li + 1}",
            (460.0, 12.0, 10.0),
            center_mm=(0.0, ly, lz - 19.0),
            rot_deg=(24.0, 0.0, 0.0),
            bevel_mm=1.0,
            segs=2,
            col=col,
        )
        _apply_smart_mat(louver, "forged_steel", mat_cache, wear, grime)
        parts.append(louver)

    # 8. Glowing Top Marquee Lightbox + Top Roof Cap (Z: 1515..1740 mm, clean gap in front of upper_core!)
    marquee_box = _make_beveled_box(
        "Arcade_Marquee_Housing",
        (626.0, 186.0, 204.0),
        center_mm=(0.0, -216.0, 1624.0),
        bevel_mm=2.6,
        segs=2,
        col=col,
    )
    _apply_smart_mat(marquee_box, "matte_anodized_black", mat_cache, wear, grime)
    parts.append(marquee_box)

    marquee_sign = _make_beveled_box(
        "Arcade_Marquee_Lightbox",
        (596.0, 14.0, 168.0),
        center_mm=(0.0, -310.0 - gap - 7.0, 1624.0),
        bevel_mm=1.6,
        segs=2,
        col=col,
    )
    _apply_emissive_mat(marquee_sign, "Arcade_MarqueeGlow", color_rgb=(1.0, 0.68, 0.14), strength=6.0, mat_cache=mat_cache)
    parts.append(marquee_sign)

    return parts


# ---------------------------------------------------------------------------
# Archetype 14: Musical Instrument (Concert Grand Piano)
# ---------------------------------------------------------------------------

def _piano_contour_lr(y_mm: float) -> tuple[float, float]:
    """Return `(x_left_mm, x_right_mm)` across the iconic concert grand piano S-curve for `y_mm` in [-520, +940]."""
    # Left bass spine: straight along X = -710 until Y = +540, then smooth quarter-curve tail
    if y_mm <= 540.0:
        xl = -710.0
    else:
        u = min(1.0, max(0.0, (y_mm - 540.0) / 400.0))
        xl = -710.0 + 380.0 * (1.0 - math.sqrt(max(0.0, 1.0 - u * u)))

    # Right bentside: straight treble cheek (-520..-240), classic inward S-curve (-240..+540), rounded tail (+540..+940)
    if y_mm <= -240.0:
        xr = 710.0
    elif y_mm <= 540.0:
        s = (y_mm + 240.0) / 780.0
        xr = 710.0 - 520.0 * (0.5 - 0.5 * math.cos(math.pi * s))
    else:
        u = min(1.0, max(0.0, (y_mm - 540.0) / 400.0))
        xr = 190.0 - 330.0 * (1.0 - math.sqrt(max(0.0, 1.0 - u * u)))

    # Guarantee generous non-pinched tail width (>= 180 mm) so every quad stays well-proportioned!
    if xr - xl < 180.0:
        mid = 0.5 * (xl + xr)
        xl, xr = mid - 90.0, mid + 90.0
    return xl, xr


def _make_piano_scurve_slab(
    name: str,
    z_bot_mm: float,
    z_top_mm: float,
    inset_mm: float = 0.0,
    tilt_deg_hinge: float = 0.0,
    hinge_x_mm: float = -710.0,
    hinge_z_mm: float = 965.0,
    bevel_mm: float = 2.4,
    col=None,
):
    """Build a 100%-quad, zero-fan, zero-sliver beveled S-curved grand piano slab (floor, soundboard, or hinged lid)."""
    import bmesh  # noqa: PLC0415

    y_samples = [-520.0, -380.0, -240.0, -80.0, 80.0, 240.0, 400.0, 540.0, 660.0, 775.0, 865.0, 932.0]
    n_y = len(y_samples)
    n_x = 6  # 5 quad columns across X

    bm = bmesh.new()
    bot_grid = []
    top_grid = []
    tilt_rad = math.radians(float(tilt_deg_hinge))
    ct, st = math.cos(tilt_rad), math.sin(tilt_rad)

    def _pt(x_mm: float, y_mm: float, z_mm: float):
        if abs(tilt_rad) > 1e-6:
            dx = x_mm - hinge_x_mm
            dz = z_mm - hinge_z_mm
            xr = hinge_x_mm + dx * ct - dz * st
            zr = hinge_z_mm + dx * st + dz * ct
            return (xr * M, y_mm * M, zr * M)
        return (x_mm * M, y_mm * M, z_mm * M)

    for y_mm in y_samples:
        xl, xr = _piano_contour_lr(y_mm)
        xl_i = xl + inset_mm
        xr_i = xr - inset_mm
        if xr_i - xl_i < 80.0:
            mid = 0.5 * (xl + xr)
            xl_i, xr_i = mid - 40.0, mid + 40.0
        row_b = []
        row_t = []
        for ix in range(n_x):
            u = ix / float(n_x - 1)
            xm = xl_i + (xr_i - xl_i) * u
            row_b.append(bm.verts.new(_pt(xm, y_mm, z_bot_mm)))
            row_t.append(bm.verts.new(_pt(xm, y_mm, z_top_mm)))
        bot_grid.append(row_b)
        top_grid.append(row_t)

    # Bottom and top interior quad grids
    for iy in range(n_y - 1):
        for ix in range(n_x - 1):
            bm.faces.new((bot_grid[iy][ix], bot_grid[iy + 1][ix], bot_grid[iy + 1][ix + 1], bot_grid[iy][ix + 1]))
            bm.faces.new((top_grid[iy][ix], top_grid[iy][ix + 1], top_grid[iy + 1][ix + 1], top_grid[iy + 1][ix]))

    # Perimeter side walls (left spine, right bentside, front edge, rear tail)
    for iy in range(n_y - 1):
        bm.faces.new((bot_grid[iy][0], top_grid[iy][0], top_grid[iy + 1][0], bot_grid[iy + 1][0]))
        bm.faces.new((bot_grid[iy][-1], bot_grid[iy + 1][-1], top_grid[iy + 1][-1], top_grid[iy][-1]))
    for ix in range(n_x - 1):
        bm.faces.new((bot_grid[0][ix], bot_grid[0][ix + 1], top_grid[0][ix + 1], top_grid[0][ix]))
        bm.faces.new((bot_grid[-1][ix], top_grid[-1][ix], top_grid[-1][ix + 1], bot_grid[-1][ix + 1]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    bev_u = min(float(bevel_mm) * M, abs(z_top_mm - z_bot_mm) * 0.25 * M)
    if bev_u > 1e-6:
        sharp_edges = [e for e in bm.edges if e.calc_face_angle(0.0) > math.radians(40.0)]
        if sharp_edges:
            bmesh.ops.bevel(
                bm,
                geom=sharp_edges,
                offset=bev_u,
                offset_type="OFFSET",
                segments=2,
                profile=0.55,
                affect="EDGES",
                clamp_overlap=True,
            )
    return _finalize_bm(bm, name, col)


def _make_piano_scurve_rim_wall(name: str, z_bot_mm: float, z_top_mm: float, wall_t_mm: float = 42.0, col=None):
    """Build the 100%-quad curved vertical grand piano rim enclosure around the open harp cavity."""
    import bmesh  # noqa: PLC0415

    y_samples = [-520.0, -380.0, -240.0, -80.0, 80.0, 240.0, 400.0, 540.0, 660.0, 775.0, 865.0, 932.0]
    outer_pts = []
    inner_pts = []
    # Trace left bass spine back -> rear tail -> right bentside forward (open at front keyboard bay!)
    for y_mm in y_samples:
        xl, _xr = _piano_contour_lr(y_mm)
        outer_pts.append((xl, y_mm))
        inner_pts.append((xl + wall_t_mm, y_mm))
    for y_mm in reversed(y_samples):
        _xl, xr = _piano_contour_lr(y_mm)
        outer_pts.append((xr, y_mm))
        inner_pts.append((xr - wall_t_mm, y_mm))

    bm = bmesh.new()
    # Create 4-ring bevelled C-channel rim loop along the S-curve perimeter
    ch = 2.6
    rings = []
    for ox, oy in outer_pts:
        pass
    n_p = len(outer_pts)
    for i in range(n_p):
        ox, oy = outer_pts[i]
        ix, iy = inner_pts[i]
        # 4-corner cross-section of rim wall (bottom-outer, top-outer, top-inner, bottom-inner)
        sec = [
            bm.verts.new((ox * M, oy * M, z_bot_mm * M)),
            bm.verts.new((ox * M, oy * M, z_top_mm * M)),
            bm.verts.new((ix * M, iy * M, z_top_mm * M)),
            bm.verts.new((ix * M, iy * M, z_bot_mm * M)),
        ]
        rings.append(sec)

    for i in range(n_p - 1):
        r0, r1 = rings[i], rings[i + 1]
        for k in range(4):
            kn = (k + 1) % 4
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    bm.faces.new((rings[0][3], rings[0][2], rings[0][1], rings[0][0]))
    bm.faces.new((rings[-1][0], rings[-1][1], rings[-1][2], rings[-1][3]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    sharp_edges = [e for e in bm.edges if e.calc_face_angle(0.0) > math.radians(40.0)]
    if sharp_edges:
        bmesh.ops.bevel(
            bm,
            geom=sharp_edges,
            offset=ch * M,
            offset_type="OFFSET",
            segments=2,
            profile=0.55,
            affect="EDGES",
            clamp_overlap=True,
        )
    return _finalize_bm(bm, name, col)


def _build_musical_instrument(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Concert Grand Piano (~1480x1860x1560 mm, keyboard facing -Y):
    iconic S-curved rim case, hinged propped lid with brass prop stick, exposed golden cast-iron
    harp & spruce soundboard with steel string bands, 3 tapered turned legs with brass casters,
    central pedal lyre with 3 brass pedals, recessed black-and-white keybed, and music desk."""
    parts = []
    gap = 1.0
    case_mat = spec.get("case_material", "matte_anodized_black")

    # 1. 3 Tapered Turned Legs with Grounded Brass Casters (Z: 0..688 mm)
    leg_coords = [
        ("Front_L", -595.0, -410.0),
        ("Front_R", 595.0, -410.0),
        ("Rear_Tail", -180.0, 740.0),
    ]
    for lname, lx, ly in leg_coords:
        caster_wheel = _make_chamfered_cylinder(
            f"Piano_Caster_Wheel_{lname}",
            radius_mm=24.0,
            length_mm=28.0,
            center_mm=(lx, ly, 24.0),
            axis="X",
            n_seg=16,
            bevel_mm=2.2,
            hollow_ratio=0.45,
            col=col,
        )
        _apply_smart_mat(caster_wheel, "hammered_brass", mat_cache, wear, grime)
        parts.append(caster_wheel)

        caster_cup = _make_chamfered_cylinder(
            f"Piano_Caster_Collar_{lname}",
            radius_mm=30.0,
            length_mm=36.0,
            center_mm=(lx, ly, 49.0 + 18.0),
            axis="Z",
            n_seg=16,
            bevel_mm=2.0,
            hollow_ratio=0.52,
            col=col,
        )
        _apply_smart_mat(caster_cup, "hammered_brass", mat_cache, wear, grime)
        parts.append(caster_cup)

        leg = _make_tapered_beam(
            f"Piano_Turned_Leg_{lname}",
            (lx, ly, 86.0),
            (lx, ly, 616.0),
            w0_mm=56.0,
            d0_mm=56.0,
            w1_mm=96.0,
            d1_mm=96.0,
            bevel_mm=3.2,
            segs=2,
            up_hint=(0.0, 1.0, 0.0),
            col=col,
        )
        _apply_smart_mat(leg, case_mat, mat_cache, wear, grime)
        parts.append(leg)

        capital = _make_beveled_box(
            f"Piano_Leg_Mount_Block_{lname}",
            (132.0, 132.0, 70.0),
            center_mm=(lx, ly, 617.0 + 35.0),
            bevel_mm=2.8,
            segs=2,
            col=col,
        )
        _apply_smart_mat(capital, case_mat, mat_cache, wear, grime)
        parts.append(capital)

    # 2. Central Pedal Lyre with 3 Brass Pedals & Rear Diagonal Brace Struts (Z: 56..686 mm)
    lyre_y = -320.0
    pedal_box = _make_beveled_box("Piano_Pedal_Lyre_Box", (268.0, 86.0, 68.0), center_mm=(0.0, lyre_y, 90.0), bevel_mm=2.6, segs=2, col=col)
    _apply_smart_mat(pedal_box, case_mat, mat_cache, wear, grime)
    parts.append(pedal_box)

    for side, sx in (("R", 1.0), ("L", -1.0)):
        pillar = _make_tapered_beam(
            f"Piano_Lyre_Pillar_{side}",
            (sx * 96.0, lyre_y, 125.0),
            (sx * 96.0, lyre_y, 686.0),
            w0_mm=32.0,
            d0_mm=32.0,
            w1_mm=38.0,
            d1_mm=38.0,
            bevel_mm=2.0,
            segs=2,
            up_hint=(0.0, 1.0, 0.0),
            col=col,
        )
        _apply_smart_mat(pillar, case_mat, mat_cache, wear, grime)
        parts.append(pillar)

        brace = _make_tapered_beam(
            f"Piano_Lyre_Brace_{side}",
            (sx * 82.0, lyre_y + 44.0, 114.0),
            (sx * 116.0, 85.0, 686.0),
            w0_mm=20.0,
            d0_mm=20.0,
            bevel_mm=1.6,
            segs=2,
            up_hint=(1.0, 0.0, 0.0),
            col=col,
        )
        _apply_smart_mat(brace, case_mat, mat_cache, wear, grime)
        parts.append(brace)

    # 3 Sculpted Brass Pedals (Una Corda, Sostenuto, Damper)
    for pi, px in enumerate((-76.0, 0.0, 76.0)):
        pedal = _make_tapered_beam(
            f"Piano_Brass_Pedal_{pi + 1}",
            (px, lyre_y - 44.0, 74.0),
            (px, lyre_y - 166.0, 62.0),
            w0_mm=24.0,
            d0_mm=14.0,
            w1_mm=34.0,
            d1_mm=10.0,
            bevel_mm=1.8,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(pedal, "hammered_brass", mat_cache, wear, grime)
        parts.append(pedal)

    # 3. Iconic S-Curved Grand Piano Case Floor, Curved Rim Enclosure, Spruce Soundboard & Gold Cast-Iron Harp!
    case_floor = _make_piano_scurve_slab("Piano_Case_Floor", 688.0, 756.0, inset_mm=0.0, bevel_mm=3.0, col=col)
    _apply_smart_mat(case_floor, case_mat, mat_cache, wear, grime)
    parts.append(case_floor)

    rim_wall = _make_piano_scurve_rim_wall("Piano_SCurve_Rim_Case", 757.0, 962.0, wall_t_mm=44.0, col=col)
    _apply_smart_mat(rim_wall, case_mat, mat_cache, wear, grime)
    parts.append(rim_wall)

    soundboard = _make_piano_scurve_slab("Piano_Spruce_Soundboard", 757.5, 815.0, inset_mm=46.0, bevel_mm=2.2, col=col)
    _apply_smart_mat(soundboard, "weathered_oak", mat_cache, wear=0.16, grime=0.14)
    parts.append(soundboard)

    # Exposed Golden Cast-Iron Harp Frame & Diagonal String Rib Beams inside rim cavity (Z: 816..918 mm)
    harp_plate = _make_piano_scurve_slab("Piano_Gold_Harp_Frame", 816.5, 858.0, inset_mm=78.0, bevel_mm=2.2, col=col)
    _apply_smart_mat(harp_plate, "hammered_brass", mat_cache, wear=0.18, grime=0.14)
    parts.append(harp_plate)

    # 4 Fan-spread golden structural harp struts + gleaming taut steel string ribbons (strict Z clearance!)
    harp_struts = [
        ((-550.0, -340.0, 874.0), (-485.0, 620.0, 874.0)),
        ((-260.0, -340.0, 874.0), (-220.0, 750.0, 874.0)),
        ((95.0, -340.0, 874.0), (-40.0, 560.0, 874.0)),
        ((440.0, -340.0, 874.0), (160.0, 260.0, 874.0)),
    ]
    for si, (p0, p1) in enumerate(harp_struts):
        strut = _make_tapered_beam(
            f"Piano_Harp_Strut_{si + 1}",
            p0,
            p1,
            w0_mm=34.0,
            d0_mm=26.0,
            w1_mm=26.0,
            d1_mm=22.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(strut, "hammered_brass", mat_cache, wear, grime)
        parts.append(strut)

    for bi, (x0, x1, y1) in enumerate(((-440.0, -360.0, 660.0), (-110.0, -140.0, 660.0), (240.0, 65.0, 410.0))):
        strings = _make_tapered_beam(
            f"Piano_Steel_String_Band_{bi + 1}",
            (x0, -330.0, 912.0),
            (x1, y1, 912.0),
            w0_mm=130.0,
            d0_mm=8.0,
            w1_mm=96.0,
            d1_mm=8.0,
            bevel_mm=1.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(strings, "satin_chrome", mat_cache, wear=0.14, grime=0.12)
        parts.append(strings)

    # 4. Recessed Keybed, Cheekblocks, Fallboard, Black-and-White Keybed & Upright Music Desk!
    keybed = _make_beveled_box("Piano_Keybed_Shelf", (1420.0, 265.0, 66.0), center_mm=(0.0, -654.0, 722.0), bevel_mm=2.8, segs=2, col=col)
    _apply_smart_mat(keybed, case_mat, mat_cache, wear, grime)
    parts.append(keybed)

    for side, sx in (("R", 1.0), ("L", -1.0)):
        cheek = _make_beveled_box(
            f"Piano_Cheekblock_{side}",
            (86.0, 260.0, 118.0),
            center_mm=(sx * 666.0, -654.0, 756.2 + 59.0),
            bevel_mm=2.6,
            segs=2,
            col=col,
        )
        _apply_smart_mat(cheek, case_mat, mat_cache, wear, grime)
        parts.append(cheek)

    fallboard = _make_beveled_box("Piano_Fallboard_Back", (1238.0, 56.0, 146.0), center_mm=(0.0, -552.0, 830.0), bevel_mm=2.6, segs=2, col=col)
    _apply_smart_mat(fallboard, case_mat, mat_cache, wear, grime)
    parts.append(fallboard)

    # White ivory natural keyboard deck (grouped into 7 crisp octave segments for clean quad rhythm!)
    for oi in range(7):
        ox = -516.0 + oi * 172.0
        w_keys = _make_beveled_box(
            f"Piano_White_Keys_Octave_{oi + 1}",
            (168.0, 182.0, 24.0),
            center_mm=(ox, -674.0, 756.2 + 12.0),
            bevel_mm=1.6,
            segs=2,
            col=col,
        )
        _apply_smart_mat(w_keys, "baked_enamel_cream", mat_cache, wear=0.10, grime=0.10)
        parts.append(w_keys)

        # Classic 2-black + 3-black ebony sharp key banks per octave
        for bx_off in (-52.0, -24.0, 18.0, 46.0, 74.0):
            b_key = _make_beveled_box(
                f"Piano_Black_Key_{oi + 1}_{int(bx_off + 60)}",
                (14.0, 102.0, 16.0),
                center_mm=(ox + bx_off, -634.0, 781.2 + 8.0),
                bevel_mm=1.2,
                segs=2,
                col=col,
            )
            _apply_smart_mat(b_key, "matte_anodized_black", mat_cache, wear=0.08, grime=0.08)
            parts.append(b_key)

    # Folding Music Desk atop fallboard (clean 2mm gap above fallboard top!)
    music_desk = _make_beveled_box(
        "Piano_Music_Desk",
        (740.0, 18.0, 192.0),
        center_mm=(0.0, -536.0, 1006.0),
        rot_deg=(-14.0, 0.0, 0.0),
        bevel_mm=2.0,
        segs=2,
        col=col,
    )
    _apply_smart_mat(music_desk, case_mat, mat_cache, wear, grime)
    parts.append(music_desk)

    # 5. Hinged Propped S-Curved Grand Lid (tilted 30 deg along -X bass spine) + Brass Prop Stick!
    lid = _make_piano_scurve_slab(
        "Piano_Hinged_Grand_Lid",
        966.0,
        1000.0,
        inset_mm=-8.0,
        tilt_deg_hinge=30.0,
        hinge_x_mm=-710.0,
        hinge_z_mm=968.0,
        bevel_mm=2.6,
        col=col,
    )
    _apply_smart_mat(lid, case_mat, mat_cache, wear, grime)
    parts.append(lid)

    # Brass lid prop stick seated cleanly inside +X bentside rim supporting propped lid (2mm gaps at ends!)
    prop_stick = _make_tapered_beam(
        "Piano_Brass_Prop_Stick_Mount",
        (506.0, -140.0, 964.0),
        (366.0, -140.0, 1554.0),
        w0_mm=20.0,
        d0_mm=20.0,
        w1_mm=16.0,
        d1_mm=16.0,
        bevel_mm=1.6,
        segs=2,
        up_hint=(0.0, 1.0, 0.0),
        col=col,
    )
    _apply_smart_mat(prop_stick, "hammered_brass", mat_cache, wear, grime)
    parts.append(prop_stick)

    return parts


# ---------------------------------------------------------------------------
# Archetype 15: Sculpted Statue (Medieval Dragon Statue / Gargoyle / Guardian Bust)
# ---------------------------------------------------------------------------

def _sdf_extract_sculpt_object(
    name: str,
    sdf_fn,
    bbox_min,
    bbox_max,
    res: int = 44,
    smooth_iters: int = 2,
    carve_angle_deg: float = 26.0,
    crispness: float = 0.45,
    col=None,
):
    """Extract a watertight 100%-quad SDF sculpt using Pillar 1's narrowband Dual Contouring
    (via ``getattr`` if available) or ``sdf_to_blender_object``, then carve crisp sculptural
    plane breaks with ``sculpt_planes.carve_planar_facets``."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import sculpt_planes as SP  # noqa: PLC0415
    import sdf_sculpt as SS  # noqa: PLC0415

    dc_fn = getattr(SS, "extract_dual_contouring_narrowband", None)
    obj = None
    if callable(dc_fn):
        try:
            coarse_r = max(16, int(round(res / 2.0)))
            dc_res = dc_fn(sdf_fn, bbox_min, bbox_max, coarse_res=coarse_r, refine_factor=2, qef_reg=0.05, project_iters=1)
            if isinstance(dc_res, tuple) and len(dc_res) >= 2:
                verts, quads = dc_res[0], dc_res[1]
                if len(verts) > 0 and len(quads) > 0:
                    smooth_fn = getattr(SS, "_taubin_smooth_quads", None)
                    if callable(smooth_fn) and smooth_iters > 0:
                        verts = smooth_fn(np.asarray(verts, dtype=np.float64), np.asarray(quads, dtype=np.int64), iters=max(3, int(smooth_iters)))
                    me = bpy.data.meshes.new(name)
                    me.from_pydata(np.asarray(verts, dtype=np.float64).tolist(), [], np.asarray(quads, dtype=np.int64).tolist())
                    me.update()
                    bm = bmesh.new()
                    bm.from_mesh(me)
                    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
                    for f in bm.faces:
                        f.smooth = True
                    bm.to_mesh(me)
                    bm.free()
                    me.update()
                    obj = bpy.data.objects.new(name, me)
                    (col or bpy.context.scene.collection).objects.link(obj)
        except Exception:
            obj = None

    if obj is None:
        obj = SS.sdf_to_blender_object(
            name=name,
            sdf_fn=sdf_fn,
            bbox_min=bbox_min,
            bbox_max=bbox_max,
            res=res,
            smooth_iters=smooth_iters,
            collection=col,
        )

    # Apply crisp sculptural plane breaks while preserving 100% quad arity & zero slivers
    try:
        SP.carve_planar_facets(
            obj,
            planes_or_angle_deg=float(carve_angle_deg),
            crispness=float(crispness),
            symmetry_x=True,
        )
    except Exception:
        pass
    return obj


def _make_dragon_sdf_fn(gargoyle: bool = False):
    """Build a vectorized pure-NumPy SDF for a perched winged horned medieval dragon or gargoyle (metres)."""
    import sdf_sculpt as SS  # noqa: PLC0415

    def _sdf(p: np.ndarray) -> np.ndarray:
        ps = SS.sym_x(p)
        # 1. Seated haunches & muscular torso rising from plinth top (Z ~ 0.12 m -> 0.42 m)
        haunch = SS.sdf_ellipsoid(p, (0.0, 0.045, 0.205), (0.092, 0.105, 0.095))
        chest = SS.sdf_ellipsoid(p, (0.0, -0.025, 0.305), (0.088 if not gargoyle else 0.102, 0.082, 0.098))
        d = SS.smin(haunch, chest, k=0.035)

        # 2. Muscular folded thighs, forelimbs & claws gripping the plinth rim (sym_x)
        thigh = SS.sdf_capsule(ps, (0.068, 0.055, 0.195), (0.092, -0.005, 0.145), 0.042)
        hind_foot = SS.sdf_ellipsoid(ps, (0.095, -0.025, 0.138), (0.036, 0.052, 0.024))
        forearm = SS.sdf_capsule(ps, (0.072, -0.038, 0.285), (0.084, -0.098, 0.150), 0.032)
        fore_claw = SS.sdf_ellipsoid(ps, (0.086, -0.118, 0.136), (0.034, 0.044, 0.022))
        d = SS.smin(d, thigh, k=0.024)
        d = SS.smin(d, hind_foot, k=0.015)
        d = SS.smin(d, forearm, k=0.022)
        d = SS.smin(d, fore_claw, k=0.014)

        # 3. Coiled dragon tail sweeping around rear & right flank of plinth
        if not gargoyle:
            t1 = SS.sdf_capsule(p, (0.0, 0.095, 0.165), (0.095, 0.140, 0.152), 0.036)
            t2 = SS.sdf_capsule(p, (0.095, 0.140, 0.152), (0.145, 0.065, 0.148), 0.028)
            t3 = SS.sdf_capsule(p, (0.145, 0.065, 0.148), (0.148, -0.045, 0.152), 0.020)
            d = SS.smin(d, t1, k=0.022)
            d = SS.smin(d, t2, k=0.018)
            d = SS.smin(d, t3, k=0.014)

        # 4. Proud S-curved neck (taller for dragon, hunched & crouching for gargoyle)
        if not gargoyle:
            n1 = SS.sdf_capsule(p, (0.0, -0.035, 0.365), (0.0, -0.005, 0.455), 0.046)
            n2 = SS.sdf_capsule(p, (0.0, -0.005, 0.455), (0.0, -0.055, 0.515), 0.038)
            d = SS.smin(d, n1, k=0.028)
            d = SS.smin(d, n2, k=0.022)
            head_c = (0.0, -0.088, 0.528)
            snout_b = (0.0, -0.172, 0.506)
        else:
            n1 = SS.sdf_capsule(p, (0.0, -0.040, 0.355), (0.0, -0.072, 0.425), 0.048)
            d = SS.smin(d, n1, k=0.026)
            head_c = (0.0, -0.098, 0.445)
            snout_b = (0.0, -0.165, 0.428)

        # 5. Sculpted horned dragon/gargoyle cranium, ridged snout, jaw, brow crests & twin swept horns
        cranium = SS.sdf_ellipsoid(p, head_c, (0.052, 0.064, 0.048))
        snout = SS.sdf_cone_frustum(p, head_c, snout_b, 0.042, 0.024)
        jaw = SS.sdf_capsule(p, (0.0, head_c[1] - 0.01, head_c[2] - 0.025), (0.0, snout_b[1] + 0.01, snout_b[2] - 0.026), 0.020)
        brow = SS.sdf_capsule(ps, (0.026, head_c[1] - 0.025, head_c[2] + 0.024), (0.046, head_c[1] + 0.018, head_c[2] + 0.036), 0.015)
        horn1 = SS.sdf_cone_frustum(
            ps,
            (0.030, head_c[1] + 0.012, head_c[2] + 0.026),
            (0.082, head_c[1] + 0.095, head_c[2] + 0.098),
            0.019,
            0.007,
        )
        d = SS.smin(d, cranium, k=0.020)
        d = SS.smin(d, snout, k=0.016)
        d = SS.smin(d, jaw, k=0.014)
        d = SS.smin(d, brow, k=0.012)
        d = SS.smin(d, horn1, k=0.012)

        # Sculpted eye sockets carved cleanly under brow ridge
        eye_cut = SS.sdf_ellipsoid(ps, (0.034, head_c[1] - 0.032, head_c[2] + 0.008), (0.016, 0.018, 0.014))
        d = SS.smax_sub(d, eye_cut, k=0.008)

        # Dorsal spine ridge crest running down neck & back
        spine_crest = SS.sdf_capsule(p, (0.0, 0.018, 0.450 if not gargoyle else 0.405), (0.0, 0.068, 0.255), 0.018)
        d = SS.smin(d, spine_crest, k=0.014)

        # Clean flat seated bottom cut at Z = 0.119 m so statue rests solidly atop basalt plinth!
        base_cut = SS.sdf_plane(p, (0.0, 0.0, 0.119), (0.0, 0.0, -1.0))
        d = SS.smax_inter(d, base_cut, k=0.006)
        return d

    return _sdf


def _build_sculpted_statue(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Medieval Dragon Statue / Gargoyle / Heroic Guardian Statue on a stepped bevelled basalt plinth:
    uses SDF sculpt extraction + ``sculpt_planes.carve_planar_facets`` for crisp stone/bronze
    sculptural forms, paired with 100%-quad stepped plinth & dramatic swept stone wings."""
    parts = []
    variant = str(spec.get("variant") or "dragon_statue").strip().lower()
    statue_mat = spec.get("statue_material", "carved_limestone")
    plinth_mat = "honed_dark_basalt"

    # 1. 3-Tier Stepped Bevelled Basalt Plinth (Z: 0..118 mm) + Front Brass Nameplate Plaque
    plinth_lo = _make_beveled_box("Statue_Plinth_Base", (380.0, 380.0, 42.0), center_mm=(0.0, 0.0, 21.0), bevel_mm=3.2, segs=2, col=col)
    _apply_smart_mat(plinth_lo, plinth_mat, mat_cache, wear, grime)
    parts.append(plinth_lo)

    plinth_mid = _make_beveled_box("Statue_Plinth_Mid", (342.0, 342.0, 44.0), center_mm=(0.0, 0.0, 42.8 + 22.0), bevel_mm=3.0, segs=2, col=col)
    _apply_smart_mat(plinth_mid, plinth_mat, mat_cache, wear, grime)
    parts.append(plinth_mid)

    plinth_top = _make_beveled_box("Statue_Plinth_Cap", (312.0, 312.0, 30.0), center_mm=(0.0, 0.0, 87.6 + 15.0), bevel_mm=2.8, segs=2, col=col)
    _apply_smart_mat(plinth_top, plinth_mat, mat_cache, wear, grime)
    parts.append(plinth_top)

    plaque = _make_beveled_box("Statue_Brass_Plaque", (164.0, 10.0, 30.0), center_mm=(0.0, -171.8 - 5.0, 64.8), bevel_mm=1.2, segs=2, col=col)
    _apply_smart_mat(plaque, "hammered_brass", mat_cache, wear, grime)
    parts.append(plaque)

    if variant == "statue":
        # Heroic Armored Guardian Bust via sdf_sculpt + carve_planar_facets seated on turned basalt collar
        import sdf_sculpt as SS  # noqa: PLC0415

        collar = _make_chamfered_cylinder(
            "Statue_Bust_Pedestal_Collar",
            radius_mm=84.0,
            length_mm=38.0,
            center_mm=(0.0, 0.0, 118.4 + 19.0),
            axis="Z",
            n_seg=24,
            bevel_mm=2.2,
            hollow_ratio=0.55,
            col=col,
        )
        _apply_smart_mat(collar, plinth_mat, mat_cache, wear, grime)
        parts.append(collar)

        bust_ret = SS.make_anatomical_bust_sdf_fn(height_m=0.35, style="heroic_armored")
        bust_fn, bmin, bmax = bust_ret[0], bust_ret[1], bust_ret[2]
        bust = _sdf_extract_sculpt_object(
            "Statue_Guardian_Sculpt",
            bust_fn,
            bmin,
            bmax,
            res=42,
            smooth_iters=2,
            carve_angle_deg=26.0,
            crispness=0.32,
            col=col,
        )
        # Shift bust cleanly atop collar (Z = 157.2 mm)
        lo_z = min(v.co.z for v in bust.data.vertices)
        dz_u = 157.2 * M - float(lo_z)
        for v in bust.data.vertices:
            v.co.z += dz_u
        bust.data.update()
        _apply_smart_mat(bust, statue_mat, mat_cache, wear, grime)
        parts.append(bust)
        return parts

    # 2. Winged Horned Medieval Dragon / Gargoyle SDF Sculpt Body seated cleanly at Z = 119 mm
    is_gargoyle = (variant == "gargoyle")
    dragon_fn = _make_dragon_sdf_fn(gargoyle=is_gargoyle)
    body = _sdf_extract_sculpt_object(
        "Gargoyle_Sculpt_Body" if is_gargoyle else "Dragon_Sculpt_Body",
        dragon_fn,
        bbox_min=(-0.20, -0.21, 0.105),
        bbox_max=(0.20, 0.20, 0.65),
        res=44,
        smooth_iters=2,
        carve_angle_deg=26.0,
        crispness=0.30,
        col=col,
    )
    _apply_smart_mat(body, statue_mat, mat_cache, wear, grime)
    parts.append(body)

    # 3. Dramatic Swept Bat-Like Articulated Stone Wings (L & R) seated via shoulder collar sockets!
    #    100%-quad beveled wing arm spars + faceted tapered wing sails -> unmistakable winged dragon silhouette!
    wing_span_x = 295.0 if not is_gargoyle else 255.0
    wing_top_z = 625.0 if not is_gargoyle else 565.0
    for side, sx in (("R", 1.0), ("L", -1.0)):
        # Sculpted shoulder mount collar bridging torso cleanly to wing arm (prevents raw clipping!)
        sh_collar = _make_chamfered_cylinder(
            f"Dragon_Wing_Shoulder_Collar_{side}",
            radius_mm=28.0,
            length_mm=34.0,
            center_mm=(sx * 82.0, 26.0, 326.0),
            axis=(sx * 0.88, 0.32, 0.35),
            n_seg=12,
            bevel_mm=2.2,
            hollow_ratio=0.45,
            col=col,
        )
        _apply_smart_mat(sh_collar, statue_mat, mat_cache, wear, grime)
        parts.append(sh_collar)

        # Swept arched leading-edge wing arm spars (2 clean tapered beveled beams -> 0 slivers!)
        elbow_pt = (sx * (wing_span_x * 0.64), 98.0, wing_top_z - 18.0)
        tip_pt = (sx * wing_span_x, 152.0, wing_top_z - 110.0)
        arm_in = _make_tapered_beam(
            f"Dragon_Wing_Arm_Inner_{side}",
            (sx * 96.0, 34.0, 336.0),
            elbow_pt,
            w0_mm=28.0,
            d0_mm=28.0,
            w1_mm=22.0,
            d1_mm=22.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(arm_in, statue_mat, mat_cache, wear, grime)
        parts.append(arm_in)

        arm_out = _make_tapered_beam(
            f"Dragon_Wing_Arm_Outer_Mount_{side}",
            (elbow_pt[0] + sx * 10.0, elbow_pt[1] + 6.0, elbow_pt[2] - 8.0),
            tip_pt,
            w0_mm=20.0,
            d0_mm=20.0,
            w1_mm=12.0,
            d1_mm=12.0,
            bevel_mm=1.8,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        _apply_smart_mat(arm_out, statue_mat, mat_cache, wear, grime)
        parts.append(arm_out)

        # Sculpted faceted wing membrane sail spanning cleanly below leading-edge spar (0 slivers!)
        sail_secs = []
        sail_stations = [
            (sx * 106.0, 42.0, 326.0, 224.0, 11.0),
            (sx * (wing_span_x * 0.62), 96.0, wing_top_z - 38.0, 258.0, 10.0),
            (sx * (wing_span_x - 20.0), 146.0, wing_top_z - 122.0, 336.0, 8.5),
        ]
        for wx, wy, z_hi, z_lo, ht in sail_stations:
            zm = 0.5 * (z_hi + z_lo)
            sail_secs.append([
                (wx, wy - ht, z_lo),
                (wx, wy + ht, z_lo),
                (wx, wy + ht * 1.15, zm),
                (wx, wy + ht, z_hi),
                (wx, wy - ht, z_hi),
                (wx, wy - ht * 1.15, zm),
            ])
        if sx < 0:
            sail_secs = [list(reversed(r)) for r in sail_secs]
        wing_sail = _make_loft_solid(f"Dragon_Wing_Sail_{side}", sail_secs, cap_ends=True, dome_mm=1.0, col=col)
        _apply_smart_mat(wing_sail, statue_mat, mat_cache, wear, grime)
        parts.append(wing_sail)

    return parts


# ---------------------------------------------------------------------------
# Generic Fallback (Zero-Template `part_graph_composer` OOD Synthesizer)
# ---------------------------------------------------------------------------

def _build_mechanical_prop_fallback(spec: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Delegate truly OOD prompts to ``part_graph_composer`` so no two distinct prompts
    collapse to an identical generic box while preserving honest OOD fallback metadata."""
    import part_graph_composer as PGC  # noqa: PLC0415

    return PGC.build_part_graph_asset(spec, col, mat_cache, wear=wear, grime=grime)


# ---------------------------------------------------------------------------
# Unified Dispatcher
# ---------------------------------------------------------------------------

def build_archetype_asset(
    spec: dict[str, Any],
    collection=None,
    out_dir: str | None = None,
    wear: float = 0.28,
    grime: float = 0.22,
) -> dict[str, Any]:
    """Build a complete, grounded, 100%-quad, Smart-PBR 3D asset in Blender for `spec`.

    Returns ``{"archetype", "variant", "fallback", "fallback_mode", "objects", "pbr_files",
    "collection", "bbox_min", "bbox_max", "size_mm"}``.
    """
    import bpy  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import uv_autoseam as UA  # noqa: PLC0415

    prompt = str(spec.get("prompt") or spec.get("name") or "prop")
    archetype = str(spec.get("archetype") or classify_prompt_archetype(prompt)).strip().lower()
    variant = str(spec.get("variant") or classify_prompt_variant(prompt, archetype)).strip().lower()
    name = str(spec.get("name", archetype))
    spec_local = dict(spec)
    spec_local["archetype"] = archetype
    spec_local["variant"] = variant

    if collection is None:
        col = bpy.data.collections.new(f"Archetype_{name}")
        bpy.context.scene.collection.children.link(col)
    else:
        col = collection

    mat_cache: dict[str, Any] = {}
    pbr_files: dict[str, Any] = {}
    is_fallback = False
    fallback_mode = spec.get("fallback_mode")

    if archetype == "bladed_weapon":
        parts = _build_bladed_weapon(spec_local, col, mat_cache, wear, grime)
    elif archetype == "seating_furniture":
        parts = _build_seating_furniture(spec_local, col, mat_cache, wear, grime)
    elif archetype == "ranged_weapon":
        parts = _build_ranged_weapon(spec_local, col, mat_cache, wear, grime)
    elif archetype == "architectural_arch":
        parts = _build_architectural_arch(spec_local, col, mat_cache, wear, grime)
    elif archetype == "vessel_bottle":
        parts = _build_vessel_bottle(spec_local, col, mat_cache, wear, grime)
    elif archetype == "articulated_hand":
        parts = _build_articulated_hand(spec_local, col, mat_cache, wear, grime)
    elif archetype == "industrial_vehicle":
        parts = _build_industrial_vehicle(spec_local, col, mat_cache, wear, grime)
    elif archetype == "optical_instrument":
        parts = _build_optical_instrument(spec_local, col, mat_cache, wear, grime)
    elif archetype == "pack_container":
        parts = _build_pack_container(spec_local, col, mat_cache, wear, grime)
    elif archetype == "street_lamp":
        parts = _build_street_lamp(spec_local, col, mat_cache, wear, grime)
    elif archetype == "pressure_gauge":
        parts, pbr_files = _build_pressure_gauge(spec_local, col, mat_cache, out_dir, wear, grime)
    elif archetype == "lantern":
        parts = _build_lantern(spec_local, col, mat_cache, wear, grime)
    elif archetype == "cabinet_console":
        parts = _build_cabinet_console(spec_local, col, mat_cache, wear, grime)
    elif archetype == "musical_instrument":
        parts = _build_musical_instrument(spec_local, col, mat_cache, wear, grime)
    elif archetype == "sculpted_statue":
        parts = _build_sculpted_statue(spec_local, col, mat_cache, wear, grime)
    else:
        archetype = "mechanical_prop"
        is_fallback = True
        fallback_mode = str(fallback_mode or "part_graph")
        spec_local["fallback"] = True
        spec_local["fallback_mode"] = fallback_mode
        parts = _build_mechanical_prop_fallback(spec_local, col, mat_cache, wear, grime)

    # Ground at Z = 0.0 and apply safe uniform base-origin scaling if requested_sizes_mm specifies one
    req = spec_local.get("requested_sizes_mm") or {}
    _ground_and_scale_assembly(
        parts,
        target_height_mm=req.get("height") if archetype not in ("ranged_weapon", "optical_instrument") else None,
        target_length_mm=req.get("length") if archetype in ("ranged_weapon", "optical_instrument") else None,
    )

    # Tag metadata & guarantee 100% sharp/UV-seam sync + metric UV scale on every part
    for o in parts:
        o["make_archetype"] = archetype
        o["make_variant"] = variant
        o["make_prompt"] = prompt
        if is_fallback:
            o["make_fallback"] = True
            o["make_fallback_mode"] = str(fallback_mode)
            o["fallback_mode"] = str(fallback_mode)
        MQ.enforce_sharp_seams(o, sharp_deg=30.0, weighted_normal=True)
        if not o.get("preserve_custom_uv"):
            UA.enforce_metric_uv_scale(o, texels_per_m=1024.0, unit_scale="meters")

    bpy.context.view_layer.update()
    lo, hi = MQ._scene_bounds(parts)
    ext = hi - lo

    return {
        "archetype": archetype,
        "variant": variant,
        "fallback": is_fallback,
        "fallback_mode": fallback_mode if is_fallback else None,
        "name": name,
        "prompt": prompt,
        "collection": col,
        "objects": parts,
        "pbr_files": pbr_files,
        "bbox_min": [round(float(lo.x), 5), round(float(lo.y), 5), round(float(lo.z), 5)],
        "bbox_max": [round(float(hi.x), 5), round(float(hi.y), 5), round(float(hi.z), 5)],
        "size_mm": [
            round(float(ext.x) * 1000.0, 2),
            round(float(ext.y) * 1000.0, 2),
            round(float(ext.z) * 1000.0, 2),
        ],
    }
