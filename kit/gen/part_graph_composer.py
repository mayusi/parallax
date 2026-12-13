"""part_graph_composer.py — Zero-Template Offline OOD Procedural 3D Synthesizer (Parallax v7.0).

When a user prompt does NOT match any of the 15 canonical archetype families in
``make_archetypes.py`` (for example ``"alien crystal monolith"``, ``"clockwork astrolabe"``,
or ``"steampunk espresso machine"``), this module extracts semantic geometric & material
cues and composes a grounded, 100%-quad, watertight Primary + Secondary + Tertiary
multi-part 3D assembly in Blender 5.2+ (never collapsing into an identical generic box).

Honesty & Audit Contract:
  - Always tags ``spec["fallback"] = True`` and ``spec["fallback_mode"] = "part_graph"``
    so ``craft_audit.audit_archetype_coherence`` scores OOD transparency honestly.
  - 100% public MIT-safe and 100% Tier 0-1 local CPU compatible (zero GPU/PIL/cloud deps).

Pure-Python API (importable without Blender for fast unit tests):
  - ``analyze_prompt_semantics(prompt) -> dict``
  - ``plan_part_graph(prompt, name="asset", sizes=None) -> dict``

Blender 5.2+ Builder API:
  - ``build_part_graph_asset(spec, col, mat_cache, wear=0.28, grime=0.22) -> list``
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any

import numpy as np

M = 0.001  # millimetres -> metres

# ---------------------------------------------------------------------------
# Semantic Keyword Tables (Pure Python)
# ---------------------------------------------------------------------------

_FORM_CLASS_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "monolith_spire",
        (
            "monolith",
            "obelisk",
            "crystal",
            "spire",
            "totem",
            "pillar",
            "tower",
            "prism",
            "shard",
            "pylon",
            "altar",
            "stele",
            "runestone",
            "menhir",
        ),
    ),
    (
        "orrery_ring",
        (
            "astrolabe",
            "orrery",
            "armillary",
            "gyroscope",
            "clockwork",
            "chronometer",
            "sundial",
            "sextant",
            "compass",
            "pendulum",
            "celestial",
            "globe",
            "planetarium",
        ),
    ),
    (
        "machine_appliance",
        (
            "espresso",
            "coffee maker",
            "coffee machine",
            "machine",
            "generator",
            "reactor",
            "boiler",
            "furnace",
            "synthesizer",
            "projector",
            "amplifier",
            "turntable",
            "phonograph",
            "gramophone",
            "compressor",
            "pump",
            "distiller",
            "alembic",
            "steampunk",
            "radio",
            "telegraph",
            "typewriter",
            "camera",
            "turret",
            "drone",
        ),
    ),
    (
        "organic_specimen",
        (
            "alien",
            "coral",
            "mushroom",
            "fungus",
            "cocoon",
            "egg",
            "pod",
            "bonsai",
            "plant",
            "flower",
            "tree",
            "fossil",
            "shell",
            "relic",
            "artifact",
            "crystal cluster",
            "spore",
        ),
    ),
)

_MODIFIER_KEYWORDS: dict[str, tuple[str, ...]] = {
    "tall": ("tall", "tower", "monolith", "spire", "obelisk", "pillar", "column", "high", "vertical", "standing"),
    "wide": ("wide", "long", "broad", "horizontal", "table", "platform", "console", "desk", "bridge", "slab"),
    "cylindrical": (
        "cylindrical",
        "round",
        "drum",
        "boiler",
        "tube",
        "astrolabe",
        "ring",
        "orb",
        "sphere",
        "clockwork",
        "espresso",
        "barrel",
        "canister",
        "reactor",
    ),
    "tiered": ("tiered", "stepped", "stacked", "layered", "monolith", "totem", "altar", "pagoda", "pedestal"),
    "wheeled": ("wheeled", "wheel", "wheels", "cart", "wagon", "carriage", "mobile", "rolling"),
    "legged": ("legged", "legs", "tripod", "stand", "pedestal", "walker", "spider", "easel", "stilts"),
    "organic": ("organic", "alien", "crystal", "coral", "mushroom", "bio", "living", "root", "vine", "spore"),
    "emissive": (
        "alien",
        "crystal",
        "plasma",
        "neon",
        "glow",
        "glowing",
        "luminous",
        "energy",
        "arcane",
        "magic",
        "cyber",
        "holo",
        "core",
        "reactor",
        "beacon",
        "lumen",
    ),
}

_MATERIAL_RULES: tuple[tuple[tuple[str, ...], str, str, str], ...] = (
    # (keywords, primary, secondary, accent)
    (("crystal", "quartz", "ice", "prism", "shard"), "honed_dark_basalt", "ar_optical_glass", "brushed_titanium"),
    (("brass", "clockwork", "steampunk", "astrolabe", "orrery", "bronze", "copper", "gold"), "hammered_brass", "forged_steel", "varnished_walnut"),
    (("espresso", "chrome", "silver", "coffee", "appliance"), "satin_chrome", "matte_anodized_black", "hammered_brass"),
    (("obsidian", "basalt", "monolith", "alien", "void"), "honed_dark_basalt", "anodized_gunmetal", "brushed_titanium"),
    (("stone", "marble", "limestone", "granite", "ruin", "ancient"), "carved_limestone", "honed_dark_basalt", "hammered_brass"),
    (("wood", "oak", "walnut", "mahogany", "timber", "carved"), "varnished_walnut", "weathered_oak", "hammered_brass"),
    (("ceramic", "porcelain", "clay", "terracotta"), "glazed_ceramic", "baked_enamel_cream", "hammered_brass"),
    (("leather", "canvas", "fabric", "vintage"), "worn_leather", "waxed_canvas", "hammered_brass"),
    (("military", "tactical", "olive", "armor"), "painted_armor_olive", "anodized_gunmetal", "tactical_polymer"),
    (("rust", "iron", "industrial", "boiler", "furnace"), "wrought_iron_rust", "forged_steel", "hammered_brass"),
    (("yellow", "hazard", "construction"), "industrial_yellow_enamel", "matte_anodized_black", "forged_steel"),
    (("glass", "amber", "alembic", "potion"), "amber_apothecary_glass", "hammered_brass", "forged_steel"),
)


def _prompt_tokens(prompt: str | None) -> tuple[str, set[str]]:
    raw = str(prompt or "").strip().lower()
    norm = re.sub(r"[^a-z0-9]+", " ", raw).strip()
    padded = f" {norm} " if norm else " "
    tokens = set(norm.split()) if norm else set()
    return padded, tokens


def _deterministic_seed(prompt: str) -> int:
    digest = hashlib.sha256(str(prompt or "prop").strip().lower().encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big")


def analyze_prompt_semantics(prompt: str | None) -> dict[str, Any]:
    """Extract deterministic form class, geometric modifiers, and material palette from any OOD prompt."""
    text = str(prompt or "custom prop").strip()
    padded, tokens = _prompt_tokens(text)
    seed = _deterministic_seed(text)

    # 1. Classify primary form grammar (multi-word phrases first, then single words)
    form_class = "architectural_vessel"
    for candidate, phrases in _FORM_CLASS_RULES:
        if any((" " in ph and f" {ph} " in padded) for ph in phrases):
            form_class = candidate
            break
    else:
        for candidate, phrases in _FORM_CLASS_RULES:
            if any((" " not in ph and ph in tokens) for ph in phrases):
                form_class = candidate
                break

    # 2. Extract semantic geometric modifiers
    cues: dict[str, bool] = {}
    for key, kws in _MODIFIER_KEYWORDS.items():
        cues[key] = any((f" {kw} " in padded if " " in kw else kw in tokens) for kw in kws)

    # Form-class defaults enrich sparse prompts
    if form_class == "monolith_spire":
        cues["tall"] = True
        cues["tiered"] = True
    elif form_class == "orrery_ring":
        cues["cylindrical"] = True
        cues["legged"] = True
    elif form_class == "machine_appliance":
        cues["cylindrical"] = True
    elif form_class == "organic_specimen":
        cues["organic"] = True

    # 3. Extract calibrated Smart PBR material palette
    primary_mat = "anodized_gunmetal"
    secondary_mat = "brushed_titanium"
    accent_mat = "hammered_brass"
    for kws, p_m, s_m, a_m in _MATERIAL_RULES:
        if any(kw in tokens or (f" {kw} " in padded) for kw in kws):
            primary_mat, secondary_mat, accent_mat = p_m, s_m, a_m
            break
    else:
        # Deterministic variety across unlabeled prompts so no two collapse identically
        palettes = (
            ("anodized_gunmetal", "brushed_titanium", "hammered_brass"),
            ("forged_steel", "matte_anodized_black", "satin_chrome"),
            ("carved_limestone", "weathered_oak", "hammered_brass"),
            ("painted_armor_olive", "tactical_polymer", "brushed_titanium"),
        )
        primary_mat, secondary_mat, accent_mat = palettes[seed % len(palettes)]

    # 4. Emissive accent color if prompt suggests luminescence / alien / energy
    emissive_rgb: tuple[float, float, float] | None = None
    if cues["emissive"]:
        if any(w in tokens for w in ("amber", "fire", "solar", "gold", "boiler", "steam", "copper", "orange")):
            emissive_rgb = (1.0, 0.58, 0.14)
        elif any(w in tokens for w in ("alien", "bio", "emerald", "green", "jade", "toxic")):
            emissive_rgb = (0.14, 0.94, 0.48)
        elif any(w in tokens for w in ("violet", "purple", "arcane", "void", "amethyst")):
            emissive_rgb = (0.64, 0.28, 1.0)
        elif any(w in tokens for w in ("red", "crimson", "ruby", "laser")):
            emissive_rgb = (1.0, 0.20, 0.18)
        else:
            emissive_rgb = (0.16, 0.84, 1.0)

    # 5. Default physical height envelope (mm)
    if form_class == "monolith_spire":
        default_h = 1650.0 if cues["tall"] else 980.0
    elif form_class == "orrery_ring":
        default_h = 460.0
    elif form_class == "machine_appliance":
        default_h = 440.0
    elif form_class == "organic_specimen":
        default_h = 520.0
    elif cues["tall"]:
        default_h = 720.0
    elif cues["wide"]:
        default_h = 260.0
    else:
        default_h = 340.0 + float((seed % 5) * 40)

    return {
        "prompt": text,
        "form_class": form_class,
        "cues": cues,
        "primary_material": primary_mat,
        "secondary_material": secondary_mat,
        "accent_material": accent_mat,
        "emissive_rgb": list(emissive_rgb) if emissive_rgb is not None else None,
        "default_height_mm": round(default_h, 2),
        "seed": seed,
    }


def plan_part_graph(prompt: str | None, name: str = "asset", sizes: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a serializable Primary + Secondary + Tertiary functional part graph for an OOD prompt."""
    sem = analyze_prompt_semantics(prompt)
    fc = sem["form_class"]
    cues = sem["cues"]
    p_mat = sem["primary_material"]
    s_mat = sem["secondary_material"]
    a_mat = sem["accent_material"]

    nodes: list[dict[str, Any]] = []
    if fc == "monolith_spire":
        nodes = [
            {"id": "base_plinth", "tier": "primary", "role": "grounded stepped plinth", "material": p_mat},
            {"id": "spire_core", "tier": "primary", "role": "tapered faceted crystal spire", "material": s_mat},
            {"id": "buttress_shards", "tier": "secondary", "role": "4 angled flanking shards", "material": s_mat},
            {"id": "collar_bands", "tier": "secondary", "role": "stepped containment rings", "material": a_mat},
            {"id": "energy_ribs", "tier": "tertiary", "role": "luminous vertical crystal ribs", "material": "emissive" if sem["emissive_rgb"] else a_mat},
        ]
    elif fc == "orrery_ring":
        nodes = [
            {"id": "pedestal_base", "tier": "primary", "role": "stepped turned brass pedestal", "material": a_mat},
            {"id": "meridian_ring", "tier": "primary", "role": "outer calibrated vertical meridian ring", "material": p_mat},
            {"id": "ecliptic_gimbal", "tier": "secondary", "role": "tilted inner ecliptic gimbal ring", "material": p_mat},
            {"id": "equatorial_ring", "tier": "secondary", "role": "horizontal equatorial ring & gear collar", "material": s_mat},
            {"id": "celestial_core", "tier": "tertiary", "role": "central axis spindle, orb & pointer dial", "material": a_mat},
        ]
    elif fc == "machine_appliance":
        nodes = [
            {"id": "base_tray", "tier": "primary", "role": "grounded base plinth with drip grate", "material": s_mat},
            {"id": "boiler_chassis", "tier": "primary", "role": "vertical cylindrical boiler & housing", "material": p_mat},
            {"id": "grouphead_gauge", "tier": "secondary", "role": "protruding portafilter head & dial bezel", "material": a_mat},
            {"id": "steam_conduit", "tier": "secondary", "role": "curved side steam wand & exhaust stack", "material": p_mat},
            {"id": "control_knobs", "tier": "tertiary", "role": "rotary valves, cup gallery & indicator", "material": a_mat},
        ]
    elif fc == "organic_specimen":
        nodes = [
            {"id": "specimen_plinth", "tier": "primary", "role": "chamfered stepped display base", "material": p_mat},
            {"id": "bulbous_core", "tier": "primary", "role": "sculpted tapered organic body", "material": s_mat},
            {"id": "crown_fronds", "tier": "secondary", "role": "4 curved radial crest ribs", "material": s_mat},
            {"id": "collar_mount", "tier": "secondary", "role": "basal containment ring", "material": a_mat},
            {"id": "lumen_nodes", "tier": "tertiary", "role": "accent glowing core pods", "material": "emissive" if sem["emissive_rgb"] else a_mat},
        ]
    else:
        base_role = "wheeled undercarriage" if cues["wheeled"] else ("tripod/4-leg support frame" if cues["legged"] else "stepped mounting plinth")
        body_role = "lathed cylindrical chamber" if cues["cylindrical"] else ("tiered stepped tower" if cues["tiered"] else "chamfered asymmetric main chassis")
        nodes = [
            {"id": "support_base", "tier": "primary", "role": base_role, "material": s_mat},
            {"id": "primary_body", "tier": "primary", "role": body_role, "material": p_mat},
            {"id": "secondary_crown", "tier": "secondary", "role": "upper housing cap & collar", "material": s_mat},
            {"id": "functional_wings", "tier": "secondary", "role": "flanking fins / conduits / ports", "material": a_mat},
            {"id": "tertiary_accents", "tier": "tertiary", "role": "fastener bosses & indicator bezel", "material": a_mat},
        ]

    return {
        "name": str(name or "asset"),
        "fallback": True,
        "fallback_mode": "part_graph",
        "semantics": sem,
        "nodes": nodes,
        "requested_sizes_mm": {
            k: round(float(v["mm"]), 2)
            for k, v in (sizes or {}).items()
            if isinstance(v, dict) and float(v.get("mm") or 0.0) > 1.0
        },
    }


# ---------------------------------------------------------------------------
# Blender 5.2+ 100%-Quad Functional Assemblers
# ---------------------------------------------------------------------------

def _build_monolith_spire(sem: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Grounded alien crystal monolith / obelisk spire with flanking faceted shards & glowing ribs."""
    import make_archetypes as MA  # noqa: PLC0415

    parts = []
    gap = 0.8
    p_mat = sem["primary_material"]
    s_mat = sem["secondary_material"]
    a_mat = sem["accent_material"]
    em_rgb = tuple(sem["emissive_rgb"]) if sem.get("emissive_rgb") else (0.16, 0.84, 1.0)

    # 1. Two-tier octagonal stepped basalt plinth (Z: 0..145 mm)
    base_low = MA._make_lathe_quad_solid(
        "Monolith_Plinth_Lower",
        [(90.0, 0.0), (265.0, 0.0), (275.0, 10.0), (275.0, 62.0), (260.0, 76.0), (90.0, 76.0)],
        n_seg=8,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    MA._apply_smart_mat(base_low, p_mat, mat_cache, wear, grime)
    parts.append(base_low)

    base_hi = MA._make_lathe_quad_solid(
        "Monolith_Plinth_Upper",
        [(70.0, 76.8), (210.0, 76.8), (220.0, 86.0), (210.0, 136.0), (196.0, 146.0), (70.0, 146.0)],
        n_seg=8,
        axis="Z",
        closed_loop=True,
        col=col,
    )
    MA._apply_smart_mat(base_hi, p_mat, mat_cache, wear, grime)
    parts.append(base_hi)

    # 2. Tall faceted tapered hexagonal/octagonal crystal monolith spire (Z: 146.8..1540 mm)
    n_sides = 8
    spire_levels = [
        (146.8, 136.0, 118.0, 0.0),
        (360.0, 148.0, 128.0, 3.0),
        (740.0, 132.0, 114.0, 6.0),
        (1140.0, 106.0, 92.0, 9.0),
        (1380.0, 74.0, 64.0, 12.0),
        (1515.0, 26.0, 22.0, 15.0),
        (1560.0, 8.0, 7.0, 15.0),
    ]
    spire_secs = []
    for z_mm, rx, ry, twist_deg in spire_levels:
        tw = math.radians(twist_deg)
        ring = []
        for k in range(n_sides):
            ang = 2.0 * math.pi * k / n_sides + tw
            ring.append((rx * math.cos(ang), ry * math.sin(ang), z_mm))
        spire_secs.append(ring)
    spire = MA._make_loft_solid("Monolith_Crystal_Spire", spire_secs, cap_ends=True, dome_mm=1.2, col=col)
    MA._apply_smart_mat(spire, s_mat, mat_cache, wear=0.16, grime=0.14)
    parts.append(spire)

    # 3. 2 Stepped containment collar rings embracing the monolith (Z = 420, 920 mm)
    for ci, (cz, cr) in enumerate(((420.0, 154.0), (920.0, 130.0))):
        collar = MA._make_chamfered_cylinder(
            f"Monolith_Containment_Collar_{ci + 1}",
            radius_mm=cr,
            length_mm=34.0,
            center_mm=(0.0, 0.0, cz),
            axis="Z",
            n_seg=8,
            bevel_mm=2.4,
            hollow_ratio=0.84,
            col=col,
        )
        MA._apply_smart_mat(collar, a_mat, mat_cache, wear, grime)
        parts.append(collar)

    # 4. 4 Angled flanking crystal buttress shards seated cleanly around upper plinth (0 clips!)
    for si in range(4):
        ang = math.radians(45.0 + 90.0 * si)
        ca, sa = math.cos(ang), math.sin(ang)
        shard = MA._make_tapered_beam(
            f"Monolith_Crystal_Shard_{si + 1}",
            (182.0 * ca, 182.0 * sa, 148.0),
            (238.0 * ca, 238.0 * sa, 640.0 + (si % 2) * 140.0),
            w0_mm=52.0,
            d0_mm=40.0,
            w1_mm=16.0,
            d1_mm=14.0,
            bevel_mm=2.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        MA._apply_smart_mat(shard, s_mat, mat_cache, wear=0.15, grime=0.12)
        parts.append(shard)

    # 5. 4 Luminous vertical energy ribs along cardinal faces (clean shadow gap outside spire!)
    for ri in range(4):
        ang = math.radians(90.0 * ri)
        ca, sa = math.cos(ang), math.sin(ang)
        rib = MA._make_tapered_beam(
            f"Monolith_Energy_Rib_Mount_{ri + 1}",
            (164.0 * ca, 164.0 * sa, 220.0),
            (108.0 * ca, 108.0 * sa, 1340.0),
            w0_mm=14.0,
            d0_mm=12.0,
            w1_mm=9.0,
            d1_mm=9.0,
            bevel_mm=1.2,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        if sem.get("emissive_rgb"):
            MA._apply_emissive_mat(rib, "Monolith_CrystalGlow", color_rgb=em_rgb, strength=6.5, mat_cache=mat_cache)
        else:
            MA._apply_smart_mat(rib, a_mat, mat_cache, wear, grime)
        parts.append(rib)

    return parts


def _build_orrery_ring(sem: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Clockwork astrolabe / armillary orrery: turned pedestal, nested concentric gimbal rings,
    spindle axis, central celestial sphere, and brass pointer caliper."""
    import make_archetypes as MA  # noqa: PLC0415

    parts = []
    gap = 0.8
    p_mat = sem["primary_material"]
    s_mat = sem["secondary_material"]
    a_mat = sem["accent_material"]

    # 1. Stepped turned pedestal base (Z: 0..54 mm)
    base_prof = [
        (30.0, 0.0),
        (110.0, 0.0),
        (114.0, 3.0),
        (114.0, 16.0),
        (106.0, 22.0),
        (86.0, 30.0),
        (72.0, 42.0),
        (54.0, 52.0),
        (30.0, 54.0),
        (30.0, 24.0),
    ]
    base = MA._make_lathe_quad_solid("Orrery_Pedestal_Base", base_prof, n_seg=24, axis="Z", closed_loop=True, col=col)
    MA._apply_smart_mat(base, a_mat, mat_cache, wear, grime)
    parts.append(base)

    # 2. Turned brass pillar stem + cradle saddle (Z: 54.8..134 mm)
    stem_prof = [
        (12.0, 54.8),
        (32.0, 54.8),
        (34.0, 58.0),
        (22.0, 74.0),
        (28.0, 92.0),
        (20.0, 114.0),
        (26.0, 130.0),
        (24.0, 134.0),
        (12.0, 134.0),
    ]
    stem = MA._make_lathe_quad_solid("Orrery_Pillar_Stem", stem_prof, n_seg=20, axis="Z", closed_loop=True, col=col)
    MA._apply_smart_mat(stem, p_mat, mat_cache, wear, grime)
    parts.append(stem)

    # Mounting fork collar connecting stem cleanly to outer meridian ring
    fork_collar = MA._make_beveled_box(
        "Orrery_Gimbal_Mount_Collar",
        (34.0, 34.0, 18.0),
        center_mm=(0.0, 0.0, 143.8),
        bevel_mm=1.6,
        segs=2,
        col=col,
    )
    MA._apply_smart_mat(fork_collar, s_mat, mat_cache, wear, grime)
    parts.append(fork_collar)

    # Ring center at Z = 308 mm, outer meridian radius = 154 mm (bottom touches collar cleanly at 154 mm!)
    cz = 308.0
    r_outer = 154.0

    # 3. Outer Vertical Meridian Ring (axis Y, Z: 154..462 mm)
    meridian = MA._make_chamfered_cylinder(
        "Orrery_Meridian_Ring",
        radius_mm=r_outer,
        length_mm=20.0,
        center_mm=(0.0, 0.0, cz),
        axis="Y",
        n_seg=32,
        bevel_mm=1.8,
        hollow_ratio=0.87,
        col=col,
    )
    MA._apply_smart_mat(meridian, p_mat, mat_cache, wear, grime)
    parts.append(meridian)

    # 4. Inner Tilted Ecliptic Gimbal Ring (radius 126 mm, tilted cleanly inside meridian ring)
    ecliptic = MA._make_chamfered_cylinder(
        "Orrery_Ecliptic_Ring",
        radius_mm=126.0,
        length_mm=18.0,
        center_mm=(0.0, 0.0, cz),
        axis=(0.42, 0.28, 0.86),
        n_seg=28,
        bevel_mm=1.5,
        hollow_ratio=0.85,
        col=col,
    )
    MA._apply_smart_mat(ecliptic, p_mat, mat_cache, wear, grime)
    parts.append(ecliptic)

    # 5. Inner Horizontal Equatorial Ring (radius 98 mm, strictly inside ecliptic inner radius 107mm -> 0 clips!)
    equator = MA._make_chamfered_cylinder(
        "Orrery_Equatorial_Ring",
        radius_mm=98.0,
        length_mm=14.0,
        center_mm=(0.0, 0.0, cz),
        axis="Z",
        n_seg=28,
        bevel_mm=1.4,
        hollow_ratio=0.84,
        col=col,
    )
    MA._apply_smart_mat(equator, s_mat, mat_cache, wear, grime)
    parts.append(equator)

    # 6. Twin Pivot Pin Bosses linking Meridian -> Ecliptic -> Center Axis cleanly
    for side, sx in (("R", 1.0), ("L", -1.0)):
        pin = MA._make_chamfered_cylinder(
            f"Orrery_Gimbal_Pin_Collar_{side}",
            radius_mm=7.5,
            length_mm=24.0,
            center_mm=(sx * 124.0, 0.0, cz),
            axis="X",
            n_seg=12,
            bevel_mm=0.9,
            hollow_ratio=0.45,
            col=col,
        )
        MA._apply_smart_mat(pin, s_mat, mat_cache, wear, grime)
        parts.append(pin)

    # 7. Central Axis Spindle (upper & lower rods meeting orb cleanly!) + Celestial Core Orb
    for s_tag, sz_c in (("Lower", cz - 82.0), ("Upper", cz + 82.0)):
        spindle = MA._make_chamfered_cylinder(
            f"Orrery_Axis_Spindle_{s_tag}",
            radius_mm=6.0,
            length_mm=92.0,
            center_mm=(0.0, 0.0, sz_c),
            axis="Z",
            n_seg=12,
            bevel_mm=0.8,
            hollow_ratio=0.40,
            col=col,
        )
        MA._apply_smart_mat(spindle, s_mat, mat_cache, wear, grime)
        parts.append(spindle)

    orb = MA._make_smooth_lens_disk(
        "Orrery_Celestial_Core_Orb",
        radius_mm=34.0,
        thickness_mm=68.0,
        center_mm=(0.0, 0.0, cz),
        axis="Z",
        col=col,
    )
    if sem.get("emissive_rgb"):
        MA._apply_emissive_mat(orb, "Orrery_CoreGlow", color_rgb=tuple(sem["emissive_rgb"]), strength=5.0, mat_cache=mat_cache)
    else:
        MA._apply_smart_mat(orb, p_mat, mat_cache, wear, grime)
    parts.append(orb)

    # Top crown finial ring atop meridian
    finial = MA._make_chamfered_cylinder(
        "Orrery_Crown_Ring",
        radius_mm=18.0,
        length_mm=12.0,
        center_mm=(0.0, 0.0, cz + r_outer + gap + 18.0),
        axis="Y",
        n_seg=16,
        bevel_mm=1.2,
        hollow_ratio=0.62,
        col=col,
    )
    MA._apply_smart_mat(finial, p_mat, mat_cache, wear, grime)
    parts.append(finial)

    return parts


def _build_machine_appliance(sem: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Steampunk espresso machine / industrial countertop appliance:
    grounded drip-tray base, rear chassis & vertical cylindrical pressure boiler dome,
    front grouphead + portafilter handle + dial gauge bezel, curved steam wand, and cup rail."""
    import make_archetypes as MA  # noqa: PLC0415

    parts = []
    gap = 0.8
    p_mat = sem["primary_material"]
    s_mat = sem["secondary_material"]
    a_mat = sem["accent_material"]

    # 1. Grounded base plinth + front drip tray (Z: 0..56 mm)
    base = MA._make_beveled_box(
        "Machine_Base_Plinth",
        (310.0, 350.0, 48.0),
        center_mm=(0.0, 0.0, 24.0),
        bevel_mm=2.6,
        segs=2,
        col=col,
    )
    MA._apply_smart_mat(base, s_mat, mat_cache, wear, grime)
    parts.append(base)

    drip_grate = MA._make_beveled_box(
        "Machine_Drip_Tray_Grate",
        (268.0, 140.0, 8.0),
        center_mm=(0.0, -92.0, 48.0 + gap + 4.0),
        bevel_mm=1.2,
        segs=2,
        col=col,
    )
    MA._apply_smart_mat(drip_grate, "brushed_titanium", mat_cache, wear, grime)
    parts.append(drip_grate)

    # 2. Rear upright service chassis strictly behind boiler drum (Z: 48.8..348 mm, Y: +122..+174 mm -> 0 clips!)
    chassis = MA._make_beveled_box(
        "Machine_Rear_Chassis",
        (285.0, 52.0, 298.0),
        center_mm=(0.0, 148.0, 48.8 + 149.0),
        bevel_mm=3.2,
        segs=2,
        col=col,
    )
    MA._apply_smart_mat(chassis, s_mat, mat_cache, wear, grime)
    parts.append(chassis)

    # 3. Hero vertical cylindrical copper/brass/chrome boiler drum rising above chassis (Z: 48.8..415 mm)
    boiler_prof = [
        (42.0, 48.8),
        (92.0, 48.8),
        (96.0, 53.0),
        (96.0, 345.0),
        (92.0, 368.0),
        (78.0, 392.0),
        (56.0, 408.0),
        (42.0, 414.0),
        (42.0, 220.0),
    ]
    boiler = MA._make_lathe_quad_solid(
        "Machine_Boiler_Drum",
        boiler_prof,
        n_seg=24,
        axis="Z",
        center_mm=(0.0, 25.0, 0.0),
        closed_loop=True,
        col=col,
    )
    MA._apply_smart_mat(boiler, p_mat, mat_cache, wear, grime)
    parts.append(boiler)

    # Top exhaust/crown cap & cup-warmer gallery ring
    crown_cap = MA._make_chamfered_cylinder(
        "Machine_Boiler_Crown_Collar",
        radius_mm=38.0,
        length_mm=28.0,
        center_mm=(0.0, 25.0, 414.8 + 14.0),
        axis="Z",
        n_seg=20,
        bevel_mm=1.8,
        hollow_ratio=0.58,
        col=col,
    )
    MA._apply_smart_mat(crown_cap, a_mat, mat_cache, wear, grime)
    parts.append(crown_cap)

    # 4. Protruding upper front grouphead bridge + brew head collar + angled portafilter handle!
    head_bridge = MA._make_beveled_box(
        "Machine_Grouphead_Housing",
        (170.0, 118.0, 88.0),
        center_mm=(0.0, -76.0, 294.0),
        bevel_mm=2.6,
        segs=2,
        col=col,
    )
    MA._apply_smart_mat(head_bridge, p_mat, mat_cache, wear, grime)
    parts.append(head_bridge)

    brew_collar = MA._make_chamfered_cylinder(
        "Machine_Portafilter_Basket_Collar",
        radius_mm=38.0,
        length_mm=36.0,
        center_mm=(0.0, -96.0, 250.0 - gap - 18.0),
        axis="Z",
        n_seg=20,
        bevel_mm=1.8,
        hollow_ratio=0.72,
        col=col,
    )
    MA._apply_smart_mat(brew_collar, a_mat, mat_cache, wear, grime)
    parts.append(brew_collar)

    pf_handle = MA._make_tapered_beam(
        "Machine_Portafilter_Handle",
        (0.0, -135.0, 232.0),
        (0.0, -238.0, 212.0),
        w0_mm=18.0,
        d0_mm=18.0,
        w1_mm=26.0,
        d1_mm=26.0,
        bevel_mm=2.2,
        segs=2,
        up_hint=(0.0, 0.0, 1.0),
        col=col,
    )
    MA._apply_smart_mat(pf_handle, "varnished_walnut", mat_cache, wear, grime)
    parts.append(pf_handle)

    # 5. Front pressure gauge dial bezel seated on grouphead fascia
    dial_bezel = MA._make_chamfered_cylinder(
        "Machine_Pressure_Dial_Bezel",
        radius_mm=30.0,
        length_mm=18.0,
        center_mm=(0.0, -135.0 - gap - 9.0, 296.0),
        axis="-Y",
        n_seg=20,
        bevel_mm=1.4,
        hollow_ratio=0.72,
        col=col,
    )
    MA._apply_smart_mat(dial_bezel, a_mat, mat_cache, wear, grime)
    parts.append(dial_bezel)

    dial_face = MA._make_smooth_lens_disk(
        "Machine_Pressure_Dial_Face",
        radius_mm=21.5,
        thickness_mm=6.0,
        center_mm=(0.0, -145.0, 296.0),
        axis="-Y",
        col=col,
    )
    MA._apply_smart_mat(dial_face, "baked_enamel_cream", mat_cache, wear=0.14, grime=0.14)
    parts.append(dial_face)

    # 6. Curved steam wand conduit (+X side, clean 2mm clearance from grouphead!) + twin rotary steam valve knobs
    wand_pts = [
        (89.0, -76.0, 278.0),
        (118.0, -82.0, 266.0),
        (132.0, -94.0, 224.0),
        (126.0, -112.0, 154.0),
        (118.0, -124.0, 118.0),
    ]
    wand = MA._make_curved_loft("Machine_Steam_Wand_Pipe_Mount", wand_pts, 6.2, 6.2, ch_mm=1.2, up_hint=(0.0, 1.0, 0.0), col=col)
    MA._apply_smart_mat(wand, "satin_chrome", mat_cache, wear, grime)
    parts.append(wand)

    for side, sx in (("R", 1.0), ("L", -1.0)):
        knob = MA._make_chamfered_cylinder(
            f"Machine_Control_Knob_{side}",
            radius_mm=18.0,
            length_mm=22.0,
            center_mm=(sx * (85.0 + gap + 11.0), -76.0, 310.0),
            axis="X",
            n_seg=16,
            bevel_mm=1.5,
            hollow_ratio=0.42,
            col=col,
        )
        MA._apply_smart_mat(knob, "varnished_walnut", mat_cache, wear, grime)
        parts.append(knob)

    return parts


def _build_general_part_graph(sem: dict, col, mat_cache: dict, wear: float, grime: float) -> list:
    """Adaptive functional composer for organic specimens and arbitrary OOD prompts
    (respects tall/wide/cylindrical/tiered/wheeled/legged/organic/emissive cues)."""
    import make_archetypes as MA  # noqa: PLC0415

    parts = []
    gap = 0.8
    cues = sem["cues"]
    p_mat = sem["primary_material"]
    s_mat = sem["secondary_material"]
    a_mat = sem["accent_material"]
    em_rgb = tuple(sem["emissive_rgb"]) if sem.get("emissive_rgb") else None

    z_cursor = 0.0

    # 1. Support base (wheeled / legged / stepped plinth)
    if cues["wheeled"]:
        wr = 68.0
        for wn, wx, wy in (("FR", 118.0, -105.0), ("FL", -118.0, -105.0), ("RR", 118.0, 105.0), ("RL", -118.0, 105.0)):
            wh = MA._make_chamfered_cylinder(
                f"PartGraph_Wheel_{wn}",
                radius_mm=wr,
                length_mm=34.0,
                center_mm=(wx, wy, wr),
                axis="X",
                n_seg=20,
                bevel_mm=4.5,
                hollow_ratio=0.52,
                col=col,
            )
            MA._apply_smart_mat(wh, "tactical_polymer", mat_cache, wear, grime)
            parts.append(wh)
        for an, ay in (("Front", -105.0), ("Rear", 105.0)):
            ax = MA._make_chamfered_cylinder(
                f"PartGraph_Axle_{an}",
                radius_mm=16.0,
                length_mm=224.0,
                center_mm=(0.0, ay, wr),
                axis="X",
                n_seg=12,
                bevel_mm=1.2,
                hollow_ratio=0.40,
                col=col,
            )
            MA._apply_smart_mat(ax, a_mat, mat_cache, wear, grime)
            parts.append(ax)
        z_cursor = wr + 16.0 + gap
    elif cues["legged"]:
        leg_h = 140.0
        for li in range(3):
            ang = math.radians(30.0 + 120.0 * li)
            ca, sa = math.cos(ang), math.sin(ang)
            leg = MA._make_tapered_beam(
                f"PartGraph_Tripod_Leg_{li + 1}",
                (148.0 * ca, 148.0 * sa, 0.0),
                (76.0 * ca, 76.0 * sa, leg_h),
                w0_mm=24.0,
                d0_mm=24.0,
                w1_mm=32.0,
                d1_mm=32.0,
                bevel_mm=2.0,
                segs=2,
                up_hint=(0.0, 0.0, 1.0),
                col=col,
            )
            MA._apply_smart_mat(leg, s_mat, mat_cache, wear, grime)
            parts.append(leg)
        z_cursor = leg_h + gap
    else:
        bw = 340.0 if cues["wide"] else 230.0
        bd = 220.0 if cues["wide"] else 210.0
        base = MA._make_beveled_box(
            "PartGraph_Stepped_Base",
            (bw, bd, 44.0),
            center_mm=(0.0, 0.0, 22.0),
            bevel_mm=2.8,
            segs=2,
            col=col,
        )
        MA._apply_smart_mat(base, s_mat, mat_cache, wear, grime)
        parts.append(base)
        z_cursor = 44.0 + gap

    # 2. Primary Body (organic bulbous / cylindrical / tiered / wide chamfered chassis)
    body_h = 340.0 if cues["tall"] else (150.0 if cues["wide"] else 210.0)
    if cues["organic"] or cues["cylindrical"]:
        r_mid = 112.0 if cues["wide"] else 88.0
        prof = [
            (28.0, z_cursor),
            (r_mid * 0.72, z_cursor),
            (r_mid * 0.80, z_cursor + 10.0),
            (r_mid * 1.04, z_cursor + body_h * 0.36),
            (r_mid * 0.96, z_cursor + body_h * 0.72),
            (r_mid * 0.68, z_cursor + body_h - 10.0),
            (r_mid * 0.60, z_cursor + body_h),
            (28.0, z_cursor + body_h),
            (28.0, z_cursor + body_h * 0.5),
        ]
        core = MA._make_lathe_quad_solid("PartGraph_Primary_Body", prof, n_seg=24, axis="Z", closed_loop=True, col=col)
        MA._apply_smart_mat(core, p_mat, mat_cache, wear, grime)
        parts.append(core)
        z_top = z_cursor + body_h
        r_flank = r_mid
    else:
        cw = 310.0 if cues["wide"] else 188.0
        cd = 195.0 if cues["wide"] else 168.0
        core = MA._make_beveled_box(
            "PartGraph_Primary_Body",
            (cw, cd, body_h),
            center_mm=(0.0, 0.0, z_cursor + body_h * 0.5),
            bevel_mm=3.2,
            segs=2,
            col=col,
        )
        MA._apply_smart_mat(core, p_mat, mat_cache, wear, grime)
        parts.append(core)
        z_top = z_cursor + body_h
        r_flank = cw * 0.5

    # 3. Secondary Crown / Collar + Flanking Functional Ribs / Conduits
    crown = MA._make_chamfered_cylinder(
        "PartGraph_Crown_Collar",
        radius_mm=max(44.0, r_flank * 0.62),
        length_mm=42.0,
        center_mm=(0.0, 0.0, z_top + gap + 21.0),
        axis="Z",
        n_seg=20,
        bevel_mm=2.2,
        hollow_ratio=0.58,
        col=col,
    )
    MA._apply_smart_mat(crown, a_mat, mat_cache, wear, grime)
    parts.append(crown)

    n_fins = 4 if (cues["organic"] or cues["tiered"]) else 2
    for fi in range(n_fins):
        ang = math.radians((90.0 * fi) if n_fins == 4 else (180.0 * fi))
        ca, sa = math.cos(ang), math.sin(ang)
        fin = MA._make_tapered_beam(
            f"PartGraph_Flank_Rib_{fi + 1}",
            ((r_flank + 8.0) * ca, (r_flank + 8.0) * sa, z_cursor + body_h * 0.16),
            ((r_flank + 32.0) * ca, (r_flank + 32.0) * sa, z_cursor + body_h * 0.84),
            w0_mm=24.0,
            d0_mm=36.0,
            w1_mm=16.0,
            d1_mm=22.0,
            bevel_mm=1.8,
            segs=2,
            up_hint=(0.0, 0.0, 1.0),
            col=col,
        )
        MA._apply_smart_mat(fin, a_mat, mat_cache, wear, grime)
        parts.append(fin)

    # 4. Tertiary Front Focal Aperture / Core Orb
    if em_rgb is not None:
        orb = MA._make_smooth_lens_disk(
            "PartGraph_Luminous_Core",
            radius_mm=32.0,
            thickness_mm=46.0,
            center_mm=(0.0, 0.0, z_top + gap + 46.0),
            axis="Z",
            col=col,
        )
        MA._apply_emissive_mat(orb, "PartGraph_EmissiveCore", color_rgb=em_rgb, strength=6.5, mat_cache=mat_cache)
        parts.append(orb)
    else:
        aperture = MA._make_chamfered_cylinder(
            "PartGraph_Front_Aperture_Bezel",
            radius_mm=34.0,
            length_mm=22.0,
            center_mm=(0.0, -(r_flank + gap + 11.0), z_cursor + body_h * 0.52),
            axis="-Y",
            n_seg=20,
            bevel_mm=1.6,
            hollow_ratio=0.64,
            col=col,
        )
        MA._apply_smart_mat(aperture, a_mat, mat_cache, wear, grime)
        parts.append(aperture)

    return parts


def build_part_graph_asset(
    spec: dict[str, Any],
    col,
    mat_cache: dict[str, Any],
    wear: float = 0.28,
    grime: float = 0.22,
) -> list:
    """Build a grounded, 100%-quad, multi-part OOD fallback assembly from ``spec``."""
    pg = spec.get("part_graph")
    if not isinstance(pg, dict) or "semantics" not in pg:
        pg = plan_part_graph(spec.get("prompt") or spec.get("name"), name=spec.get("name", "asset"))
    sem = pg["semantics"]
    fc = sem["form_class"]

    if fc == "monolith_spire":
        return _build_monolith_spire(sem, col, mat_cache, wear, grime)
    if fc == "orrery_ring":
        return _build_orrery_ring(sem, col, mat_cache, wear, grime)
    if fc == "machine_appliance":
        return _build_machine_appliance(sem, col, mat_cache, wear, grime)
    return _build_general_part_graph(sem, col, mat_cache, wear, grime)
