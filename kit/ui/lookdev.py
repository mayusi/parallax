"""lookdev.py — Reusable Cycles PBR shader, world-matched HDRI studio rig, and AOV compositor library for Parallax UI.

Designed to be imported by both ``kit/ui/render.py`` and ``kit/ui/spin_blender.py`` inside Blender, while keeping
all preset lookup, ``kit/materials/physicallybased.json`` integration, world-env discovery, and AOV path resolution
pure Python so unit tests can exercise them without Blender.
"""
import json
import math
import os
import shutil
import tempfile

try:
    import bpy
except ImportError:
    bpy = None

HERE = os.path.dirname(os.path.abspath(__file__))
PHYSICALLY_BASED_PATH = os.path.abspath(os.path.join(HERE, "..", "materials", "physicallybased.json"))

_PBR_CACHE = None

# Curated UI hardware & optical glass presets grounded in kit/materials/physicallybased.json.
# Each entry specifies its physical reference material (`pbr_source`) plus craft finish parameters
# (bevel edge wear, AO cavity patina/verdigris, directional brushed anisotropy, hammered bump, thin film).
CURATED_PRESETS = {
    "aged_brass": {
        "pbr_source": "Brass",
        "color_scale": (0.48, 0.40, 0.32),
        "fallback_base": (0.44, 0.31, 0.14),
        "metallic": 0.88,
        "roughness": 0.38,
        "coat": 0.08,
        "coat_roughness": 0.26,
        "anisotropic": 0.38,
        "anisotropic_rotation": 0.0,
        "anisotropic_scale": (5.0, 75.0, 5.0),
        "wear_edge": 0.78,
        "edge_color": (0.88, 0.72, 0.36),
        "patina": 0.74,
        "patina_color": (0.07, 0.18, 0.14),
        "grime_scale": 18.0,
        "bump_strength": 0.18,
        "hammered": 0.0,
        "bevel_radius": 0.030,
        "ao_distance": 0.24,
        "is_glass": False,
    },
    "gunmetal": {
        "pbr_source": "Stainless Steel",
        "color_scale": (0.24, 0.25, 0.28),
        "fallback_base": (0.15, 0.16, 0.18),
        "metallic": 0.92,
        "roughness": 0.36,
        "coat": 0.10,
        "coat_roughness": 0.25,
        "anisotropic": 0.45,
        "anisotropic_rotation": 0.0,
        "anisotropic_scale": (4.0, 90.0, 4.0),
        "wear_edge": 0.68,
        "edge_color": (0.58, 0.60, 0.65),
        "patina": 0.55,
        "patina_color": (0.03, 0.035, 0.042),
        "grime_scale": 24.0,
        "bump_strength": 0.14,
        "hammered": 0.0,
        "bevel_radius": 0.025,
        "ao_distance": 0.20,
        "is_glass": False,
    },
    "hammered_gold": {
        "pbr_source": "Gold",
        "color_scale": (0.86, 0.82, 0.74),
        "fallback_base": (0.90, 0.63, 0.23),
        "metallic": 1.0,
        "roughness": 0.27,
        "coat": 0.18,
        "coat_roughness": 0.16,
        "anisotropic": 0.18,
        "anisotropic_rotation": 0.0,
        "anisotropic_scale": (8.0, 40.0, 8.0),
        "wear_edge": 0.65,
        "edge_color": (1.0, 0.86, 0.44),
        "patina": 0.52,
        "patina_color": (0.18, 0.10, 0.04),
        "grime_scale": 16.0,
        "bump_strength": 0.20,
        "hammered": 0.65,
        "bevel_radius": 0.026,
        "ao_distance": 0.22,
        "is_glass": False,
    },
    "blued_steel": {
        "pbr_source": "Iron",
        "color_scale": (0.20, 0.27, 0.45),
        "fallback_base": (0.11, 0.14, 0.22),
        "metallic": 0.96,
        "roughness": 0.25,
        "coat": 0.26,
        "coat_roughness": 0.12,
        "anisotropic": 0.52,
        "anisotropic_rotation": 0.0,
        "anisotropic_scale": (3.5, 95.0, 3.5),
        "wear_edge": 0.70,
        "edge_color": (0.64, 0.67, 0.72),
        "patina": 0.44,
        "patina_color": (0.025, 0.032, 0.06),
        "grime_scale": 22.0,
        "bump_strength": 0.12,
        "hammered": 0.0,
        "thin_film_thickness": 360.0,
        "thin_film_ior": 1.75,
        "bevel_radius": 0.024,
        "ao_distance": 0.18,
        "is_glass": False,
    },
    "cathedral_iron": {
        "pbr_source": "Iron",
        "color_scale": (0.22, 0.21, 0.20),
        "fallback_base": (0.12, 0.11, 0.10),
        "metallic": 0.88,
        "roughness": 0.52,
        "coat": 0.05,
        "coat_roughness": 0.35,
        "anisotropic": 0.12,
        "anisotropic_rotation": 0.0,
        "anisotropic_scale": (10.0, 28.0, 10.0),
        "wear_edge": 0.62,
        "edge_color": (0.48, 0.47, 0.45),
        "patina": 0.78,
        "patina_color": (0.065, 0.032, 0.020),
        "grime_scale": 14.0,
        "bump_strength": 0.26,
        "hammered": 0.45,
        "bevel_radius": 0.030,
        "ao_distance": 0.26,
        "is_glass": False,
    },
    "enamel_obsidian": {
        "pbr_source": "Car Paint",
        "color_scale": (0.22, 0.20, 0.28),
        "fallback_base": (0.022, 0.020, 0.028),
        "metallic": 0.08,
        "roughness": 0.18,
        "ior": 1.52,
        "coat": 0.88,
        "coat_roughness": 0.06,
        "anisotropic": 0.0,
        "anisotropic_rotation": 0.0,
        "anisotropic_scale": (10.0, 10.0, 10.0),
        "wear_edge": 0.32,
        "edge_color": (0.20, 0.21, 0.25),
        "patina": 0.35,
        "patina_color": (0.008, 0.008, 0.012),
        "grime_scale": 28.0,
        "bump_strength": 0.05,
        "hammered": 0.0,
        "bevel_radius": 0.022,
        "ao_distance": 0.18,
        "is_glass": False,
    },
    "smoked_glass": {
        "pbr_source": "Glass",
        "color_scale": (0.24, 0.27, 0.32),
        "fallback_base": (0.24, 0.27, 0.32),
        "metallic": 0.0,
        "roughness": 0.065,
        "ior": 1.52,
        "transmission": 0.82,
        "coat": 0.88,
        "coat_roughness": 0.028,
        "thin_film_thickness": 260.0,
        "thin_film_ior": 1.38,
        "scratches": 0.28,
        "condensation": 0.0,
        "wear_edge": 0.0,
        "patina": 0.0,
        "is_glass": True,
    },
    "crystal_glass": {
        "pbr_source": "Glass",
        "color_scale": (0.96, 0.98, 1.0),
        "fallback_base": (0.96, 0.98, 1.0),
        "metallic": 0.0,
        "roughness": 0.025,
        "ior": 1.52,
        "transmission": 1.0,
        "coat": 1.0,
        "coat_roughness": 0.015,
        "thin_film_thickness": 320.0,
        "thin_film_ior": 1.38,
        "scratches": 0.16,
        "condensation": 0.0,
        "wear_edge": 0.0,
        "patina": 0.0,
        "is_glass": True,
    },
}

# Legacy aliases preserved for 100% backwards compatibility with render.py and spin_blender.py
LEGACY_PRESETS = {
    "chrome_gold": {
        "pbr_source": "Gold",
        "fallback_base": (1.0, 0.68, 0.18),
        "use_fallback_base": True,
        "metallic": 1.0,
        "roughness": 0.18,
        "coat": 0.4,
        "wear_edge": 0.25,
        "edge_color": (1.0, 0.88, 0.50),
        "patina": 0.15,
        "patina_color": (0.22, 0.13, 0.04),
        "anisotropic": 0.15,
        "is_glass": False,
    },
    "chrome_silver": {
        "pbr_source": "Chromium",
        "fallback_base": (0.86, 0.86, 0.90),
        "use_fallback_base": True,
        "metallic": 1.0,
        "roughness": 0.16,
        "coat": 0.4,
        "wear_edge": 0.25,
        "edge_color": (0.98, 0.98, 1.0),
        "patina": 0.15,
        "patina_color": (0.12, 0.13, 0.16),
        "anisotropic": 0.20,
        "is_glass": False,
    },
    "chrome_red": {
        "pbr_source": "Chromium",
        "fallback_base": (0.85, 0.10, 0.08),
        "use_fallback_base": True,
        "metallic": 0.9,
        "roughness": 0.20,
        "coat": 0.4,
        "wear_edge": 0.25,
        "edge_color": (1.0, 0.35, 0.28),
        "patina": 0.20,
        "patina_color": (0.16, 0.02, 0.02),
        "anisotropic": 0.15,
        "is_glass": False,
    },
    "black_steel": {
        "pbr_source": "Iron",
        "fallback_base": (0.05, 0.05, 0.06),
        "use_fallback_base": True,
        "metallic": 0.9,
        "roughness": 0.45,
        "coat": 0.1,
        "wear_edge": 0.40,
        "edge_color": (0.36, 0.37, 0.40),
        "patina": 0.40,
        "patina_color": (0.015, 0.015, 0.02),
        "anisotropic": 0.25,
        "is_glass": False,
    },
    "gold": {
        "pbr_source": "Gold",
        "fallback_base": (0.95, 0.72, 0.30),
        "use_fallback_base": True,
        "metallic": 1.0,
        "roughness": 0.22,
        "coat": 0.3,
        "wear_edge": 0.35,
        "edge_color": (1.0, 0.88, 0.52),
        "patina": 0.22,
        "patina_color": (0.20, 0.12, 0.04),
        "anisotropic": 0.25,
        "is_glass": False,
    },
    "chrome": {
        "pbr_source": "Chromium",
        "fallback_base": (0.86, 0.88, 0.92),
        "use_fallback_base": True,
        "metallic": 1.0,
        "roughness": 0.12,
        "coat": 0.3,
        "wear_edge": 0.30,
        "edge_color": (0.98, 0.99, 1.0),
        "patina": 0.18,
        "patina_color": (0.14, 0.15, 0.18),
        "anisotropic": 0.20,
        "is_glass": False,
    },
    "silver": {
        "pbr_source": "Silver",
        "fallback_base": (0.80, 0.82, 0.88),
        "use_fallback_base": True,
        "metallic": 1.0,
        "roughness": 0.25,
        "coat": 0.3,
        "wear_edge": 0.35,
        "edge_color": (0.96, 0.97, 0.99),
        "patina": 0.28,
        "patina_color": (0.12, 0.12, 0.14),
        "anisotropic": 0.28,
        "is_glass": False,
    },
    "enamel": {
        "pbr_source": "Car Paint",
        "fallback_base": (0.08, 0.06, 0.14),
        "use_fallback_base": True,
        "metallic": 0.0,
        "roughness": 0.35,
        "coat": 0.5,
        "wear_edge": 0.18,
        "edge_color": (0.24, 0.22, 0.32),
        "patina": 0.20,
        "patina_color": (0.02, 0.015, 0.04),
        "anisotropic": 0.0,
        "is_glass": False,
    },
}


def _clamp01(v):
    return max(0.0, min(1.0, float(v)))


def _clamp_rgb(rgb):
    return tuple(_clamp01(c) for c in rgb[:3])


def hex_to_linear_rgb(hex_str):
    """Convert ``#rrggbb`` hex color to Blender linear RGB tuple."""
    s = hex_str.strip()
    if s.startswith("#"):
        s = s[1:]
    if len(s) != 6:
        raise ValueError(f"invalid hex color: {hex_str!r}")
    return tuple((int(s[i:i + 2], 16) / 255.0) ** 2.2 for i in (0, 2, 4))


def load_physically_based(path=None):
    """Load and cache ``kit/materials/physicallybased.json`` entries."""
    global _PBR_CACHE
    if path is None and _PBR_CACHE is not None:
        return _PBR_CACHE
    src = path or PHYSICALLY_BASED_PATH
    if not os.path.isfile(src):
        return []
    with open(src, encoding="utf-8") as fh:
        data = json.load(fh)
    if path is None:
        _PBR_CACHE = data
    return data


def lookup_physically_based(name, path=None):
    """Case-insensitive lookup of a material entry in ``physicallybased.json`` by name or tag."""
    if not isinstance(name, str) or not name.strip():
        return None
    key = name.strip().lower().replace("_", " ")
    entries = load_physically_based(path)
    for entry in entries:
        if entry.get("name", "").strip().lower() == key:
            return entry
    for entry in entries:
        tags = [t.strip().lower() for t in (entry.get("tags") or []) if isinstance(t, str) and t.strip()]
        if key in tags:
            return entry
    return None


def list_presets(include_legacy=True):
    """Return sorted list of preset names."""
    names = set(CURATED_PRESETS.keys())
    if include_legacy:
        names.update(LEGACY_PRESETS.keys())
    return sorted(names)


def is_lookdev_preset(name):
    """Return True if ``name`` is a curated v9 lookdev preset or a direct ``physicallybased.json`` entry."""
    if not isinstance(name, str):
        return False
    low = name.strip().lower()
    if low in CURATED_PRESETS:
        return True
    if low in LEGACY_PRESETS:
        return False
    return lookup_physically_based(name) is not None


def resolve_material_spec(material, overrides=None):
    """Resolve a preset name, ``physicallybased.json`` name, hex color, or dict into a normalized lookdev spec.

    Pure Python (no Blender dependency).
    """
    overrides = dict(overrides or {})
    name = "custom"
    source_pbr = None

    if isinstance(material, str):
        raw = material.strip()
        low = raw.lower()
        if raw.startswith("#") and len(raw) == 7:
            name = raw
            base = hex_to_linear_rgb(raw)
            cfg = {
                "base": base,
                "metallic": 0.15,
                "roughness": 0.4,
                "coat": 0.15,
                "wear_edge": 0.2,
                "patina": 0.2,
                "is_glass": False,
            }
        elif low in CURATED_PRESETS or low in LEGACY_PRESETS:
            name = low
            preset = CURATED_PRESETS[low] if low in CURATED_PRESETS else LEGACY_PRESETS[low]
            pbr_entry = lookup_physically_based(preset.get("pbr_source"))
            source_pbr = pbr_entry.get("name") if pbr_entry else None
            if pbr_entry and not preset.get("use_fallback_base"):
                pcol = pbr_entry.get("color") or preset["fallback_base"]
                scale = preset.get("color_scale", (1.0, 1.0, 1.0))
                base = _clamp_rgb((pcol[0] * scale[0], pcol[1] * scale[1], pcol[2] * scale[2]))
            else:
                base = _clamp_rgb(preset["fallback_base"])
            cfg = dict(preset)
            cfg["base"] = base
            if pbr_entry:
                cfg.setdefault("ior", float(pbr_entry.get("ior", 1.5)))
                if "specularColor" in pbr_entry:
                    cfg.setdefault("specular_tint", _clamp_rgb(pbr_entry["specularColor"]))
        else:
            pbr_entry = lookup_physically_based(raw)
            if pbr_entry is None:
                valid = sorted(set(CURATED_PRESETS) | set(LEGACY_PRESETS))
                raise ValueError(f"unknown material {material!r}; expected one of {valid}, a physicallybased.json entry, #rrggbb, or dict")
            name = pbr_entry["name"].lower().replace(" ", "_")
            source_pbr = pbr_entry["name"]
            pcol = _clamp_rgb(pbr_entry.get("color", (0.5, 0.5, 0.5)))
            is_metal = float(pbr_entry.get("metalness", 0.0)) >= 0.5
            trans = float(pbr_entry.get("transmission", 0.0))
            is_glass = trans > 0.25
            rough = float(pbr_entry.get("roughness", 0.25))
            if is_metal and rough < 0.05:
                rough = 0.22  # physicallybased.json stores 0.0 for ideal metals; micro-roughness reads better in UI
            cfg = {
                "base": pcol,
                "metallic": float(pbr_entry.get("metalness", 0.0)),
                "roughness": rough,
                "ior": float(pbr_entry.get("ior", 1.5)),
                "transmission": trans,
                "coat": 0.85 if is_glass else (0.15 if is_metal else 0.1),
                "anisotropic": 0.30 if is_metal else 0.0,
                "wear_edge": 0.45 if is_metal else 0.0,
                "patina": 0.35 if is_metal else 0.0,
                "is_glass": is_glass,
            }
            if "specularColor" in pbr_entry:
                cfg["specular_tint"] = _clamp_rgb(pbr_entry["specularColor"])
    elif isinstance(material, dict):
        if "preset" in material and isinstance(material["preset"], str):
            base_resolved = resolve_material_spec(material["preset"])
            cfg = dict(base_resolved)
            name = base_resolved["name"]
            source_pbr = base_resolved["source_pbr"]
            for k, v in material.items():
                if k != "preset" and v is not None:
                    cfg[k] = v
        else:
            cfg = dict(material)
            if "base" not in cfg:
                cfg["base"] = (0.7, 0.7, 0.72)
            elif isinstance(cfg["base"], str) and cfg["base"].startswith("#"):
                cfg["base"] = hex_to_linear_rgb(cfg["base"])
            else:
                cfg["base"] = _clamp_rgb(cfg["base"])
    else:
        raise ValueError(f"material must be a preset name or dict, got {type(material).__name__}")

    # Apply explicit overrides (ignoring None values)
    for k, v in overrides.items():
        if v is None:
            continue
        if k in ("base", "edge_color", "patina_color") and isinstance(v, str) and v.startswith("#"):
            cfg[k] = hex_to_linear_rgb(v)
        elif k in ("base", "edge_color", "patina_color") and isinstance(v, (list, tuple)):
            cfg[k] = _clamp_rgb(v)
        else:
            cfg[k] = v

    base = _clamp_rgb(cfg.get("base", (0.7, 0.7, 0.72)))
    edge_default = _clamp_rgb((min(1.0, base[0] * 1.35 + 0.14), min(1.0, base[1] * 1.35 + 0.14), min(1.0, base[2] * 1.35 + 0.14)))
    patina_default = _clamp_rgb((base[0] * 0.22, base[1] * 0.22, base[2] * 0.22))

    return {
        "name": name,
        "source_pbr": source_pbr,
        "base": base,
        "metallic": _clamp01(cfg.get("metallic", 1.0)),
        "roughness": _clamp01(cfg.get("roughness", 0.28)),
        "ior": float(cfg.get("ior", 1.5)),
        "coat": _clamp01(cfg.get("coat", 0.2)),
        "coat_roughness": _clamp01(cfg.get("coat_roughness", 0.12)),
        "transmission": _clamp01(cfg.get("transmission", 0.0)),
        "anisotropic": _clamp01(cfg.get("anisotropic", 0.0)),
        "anisotropic_rotation": float(cfg.get("anisotropic_rotation", 0.0)),
        "anisotropic_scale": tuple(cfg.get("anisotropic_scale", (4.0, 80.0, 4.0))),
        "wear_edge": _clamp01(cfg.get("wear_edge", 0.0)),
        "edge_color": _clamp_rgb(cfg.get("edge_color", edge_default)),
        "patina": _clamp01(cfg.get("patina", 0.0)),
        "patina_color": _clamp_rgb(cfg.get("patina_color", patina_default)),
        "grime_scale": float(cfg.get("grime_scale", 20.0)),
        "bump_strength": _clamp01(cfg.get("bump_strength", 0.12)),
        "hammered": _clamp01(cfg.get("hammered", 0.0)),
        "bevel_radius": float(cfg.get("bevel_radius", 0.025)),
        "ao_distance": float(cfg.get("ao_distance", 0.22)),
        "thin_film_thickness": float(cfg.get("thin_film_thickness", 0.0)),
        "thin_film_ior": float(cfg.get("thin_film_ior", 1.38)),
        "scratches": _clamp01(cfg.get("scratches", 0.18)),
        "condensation": _clamp01(cfg.get("condensation", 0.0)),
        "glow": float(cfg.get("glow", 0.0)),
        "is_glass": bool(cfg.get("is_glass", False) or float(cfg.get("transmission", 0.0)) > 0.25),
    }


def discover_world_env(explicit=None, spec_path=None, out_path=None, identity=None, art_root=None):
    """Discover a ``world.png`` environment map for world-matched studio reflections.

    Resolution order:
    1. If ``explicit`` is ``False`` or ``"none"`` -> ``None`` (explicitly disabled).
    2. If ``explicit`` is a string path that exists -> absolute path.
    3. Sibling ``world.png`` beside ``spec_path`` or ``out_path`` (e.g. ``assets/ui/art/<id>/world.png``).
    4. ``<art_root>/<identity>/world.png`` if ``identity`` is given (``art_root`` defaults to ``assets/ui/art``).
    """
    if explicit is False or (isinstance(explicit, str) and explicit.strip().lower() in ("none", "false", "off")):
        return None
    if isinstance(explicit, str) and explicit.strip():
        cand = explicit.strip()
        if os.path.isfile(cand):
            return os.path.abspath(cand)
        if spec_path:
            rel = os.path.join(os.path.dirname(os.path.abspath(spec_path)), cand)
            if os.path.isfile(rel):
                return os.path.abspath(rel)
    for ref in (spec_path, out_path):
        if not ref:
            continue
        folder = os.path.dirname(os.path.abspath(ref))
        cand = os.path.join(folder, "world.png")
        if os.path.isfile(cand):
            return os.path.abspath(cand)
        # Check parent folder in case spec sits in a subfolder under assets/ui/art/<id>/
        parent_cand = os.path.join(os.path.dirname(folder), "world.png")
        if os.path.isfile(parent_cand):
            return os.path.abspath(parent_cand)
    if identity:
        root = art_root or os.path.join(os.path.abspath(os.path.join(HERE, "..", "..")), "assets", "ui", "art")
        cand = os.path.join(root, str(identity), "world.png")
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return None


def aov_output_paths(out_path):
    """Return the composable AOV file paths corresponding to ``out_path``."""
    stem = os.path.splitext(os.path.abspath(out_path))[0]
    return {
        "base": f"{stem}_base.png",
        "shadow": f"{stem}_shadow.png",
        "glass": f"{stem}_glass.png",
        "emissive": f"{stem}_emissive.png",
    }


# ---------------------------------------------------------------------------
# Blender Shader & Lighting Builders (only called inside Blender)
# ---------------------------------------------------------------------------

def _require_bpy():
    if bpy is None:
        raise RuntimeError("lookdev: Blender (bpy) is required for shader/lighting/compositor functions")


def _set_input(node, names, value):
    if isinstance(names, str):
        names = (names,)
    for nm in names:
        if nm in node.inputs:
            node.inputs[nm].default_value = value
            return node.inputs[nm]
    return None


def _mix_rgba(nodes, links, blend_type="MIX", clamp_factor=True):
    """Create a Blender 4.x/5.x compatible RGBA Mix node -> (node, fac, a, b, out)."""
    try:
        node = nodes.new("ShaderNodeMix")
        node.data_type = "RGBA"
        node.blend_type = blend_type
        node.clamp_factor = clamp_factor
        return node, node.inputs[0], node.inputs[6], node.inputs[7], node.outputs[2]
    except Exception:
        node = nodes.new("ShaderNodeMixRGB")
        node.blend_type = blend_type
        node.use_clamp = clamp_factor
        return node, node.inputs["Fac"], node.inputs["Color1"], node.inputs["Color2"], node.outputs["Color"]


def _mix_float(nodes, clamp_factor=True):
    """Create a Blender 4.x/5.x compatible float Mix node -> (node, fac, a, b, out)."""
    node = nodes.new("ShaderNodeMix")
    node.data_type = "FLOAT"
    node.clamp_factor = clamp_factor
    return node, node.inputs[0], node.inputs[2], node.inputs[3], node.outputs[0]


def _attach_glass_aov(nodes, links, value_rgba=(0.0, 0.0, 0.0, 1.0), color_socket=None):
    """Attach a ShaderNodeOutputAOV named ``ui_glass`` so AOV workflows can isolate glass cleanly."""
    try:
        aov = nodes.new("ShaderNodeOutputAOV")
        aov.aov_name = "ui_glass"
        if color_socket is not None:
            links.new(color_socket, aov.inputs["Color"])
        else:
            aov.inputs["Color"].default_value = value_rgba
    except Exception:
        pass


def build_wear_material(name, material_spec, overrides=None, horizon_bounds=None, horizon=False):
    """Build a Cycles PBR shader with procedural Bevel edge-wear, Ambient Occlusion patina/grime,
    optional directional anisotropic brushed grain, hammered micro-dimples, and thin-film tint.
    """
    _require_bpy()
    cfg = resolve_material_spec(material_spec, overrides=overrides)
    if cfg["is_glass"]:
        return build_glass_material(name, cfg)

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes["Principled BSDF"]

    base = cfg["base"]
    base_rgba = base + (1.0,)
    edge_rgba = cfg["edge_color"] + (1.0,)
    patina_rgba = cfg["patina_color"] + (1.0,)
    wear_edge = cfg["wear_edge"]
    patina = cfg["patina"]
    aniso = cfg["anisotropic"]
    hammered = cfg["hammered"]
    roughness_base = cfg["roughness"]

    tex = nodes.new("ShaderNodeTexCoord")

    # 1. Starting base color (optionally modulated by vertical horizon reflection band)
    color_sock = None
    if horizon and horizon_bounds is not None and horizon_bounds[0] != horizon_bounds[1]:
        y_bot, y_top = float(horizon_bounds[0]), float(horizon_bounds[1])
        sep = nodes.new("ShaderNodeSeparateXYZ")
        links.new(tex.outputs["Object"], sep.inputs["Vector"])
        m = nodes.new("ShaderNodeMath")
        m.operation = "MULTIPLY_ADD"
        m.inputs[1].default_value = 1.0 / (y_top - y_bot)
        m.inputs[2].default_value = -y_bot / (y_top - y_bot)
        links.new(sep.outputs["Y"], m.inputs[0])
        ramp = nodes.new("ShaderNodeValToRGB")
        cr = ramp.color_ramp
        cr.interpolation = "LINEAR"
        light = (min(1.0, base[0] * 0.55 + 0.42), min(1.0, base[1] * 0.55 + 0.42), min(1.0, base[2] * 0.55 + 0.42), 1.0)
        dark = (base[0] * 0.25, base[1] * 0.20, base[2] * 0.14, 1.0)
        cr.elements[0].position, cr.elements[0].color = 0.0, (base[0] * 0.78, base[1] * 0.74, base[2] * 0.62, 1.0)
        cr.elements[1].position, cr.elements[1].color = 1.0, light
        e = cr.elements.new(0.45)
        e.color = light
        e = cr.elements.new(0.52)
        e.color = dark
        e = cr.elements.new(0.62)
        e.color = base_rgba
        links.new(m.outputs[0], ramp.inputs["Fac"])
        color_sock = ramp.outputs["Color"]

    # Shared micro-grime noise
    grime_noise = nodes.new("ShaderNodeTexNoise")
    grime_noise.inputs["Scale"].default_value = cfg["grime_scale"]
    grime_noise.inputs["Detail"].default_value = 8.0
    grime_noise.inputs["Roughness"].default_value = 0.65
    links.new(tex.outputs["Object"], grime_noise.inputs["Vector"])

    # 2. Ambient Occlusion cavity grime / patina / verdigris mask
    ao_mask_sock = None
    if patina > 0.001:
        ao = nodes.new("ShaderNodeAmbientOcclusion")
        ao.samples = 8
        ao.only_local = True
        ao.inputs["Distance"].default_value = cfg["ao_distance"]
        # Invert AO: 1 inside crevices/around rivets/recesses, 0 on exposed open planes
        inv_ao = nodes.new("ShaderNodeMath")
        inv_ao.operation = "SUBTRACT"
        inv_ao.use_clamp = True
        inv_ao.inputs[0].default_value = 1.0
        links.new(ao.outputs["AO"], inv_ao.inputs[1])

        ao_ramp = nodes.new("ShaderNodeValToRGB")
        ao_ramp.color_ramp.elements[0].position = 0.08
        ao_ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        ao_ramp.color_ramp.elements[1].position = 0.62
        ao_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        links.new(inv_ao.outputs[0], ao_ramp.inputs["Fac"])

        # Combine cavity AO with subtle organic noise variation (strongest in recesses, faint mottling on flats)
        noise_mod = nodes.new("ShaderNodeMath")
        noise_mod.operation = "MULTIPLY_ADD"
        noise_mod.use_clamp = True
        noise_mod.inputs[1].default_value = 0.55
        noise_mod.inputs[2].default_value = 0.55
        links.new(grime_noise.outputs["Fac"], noise_mod.inputs[0])

        cav_mul = nodes.new("ShaderNodeMath")
        cav_mul.operation = "MULTIPLY"
        cav_mul.use_clamp = True
        links.new(ao_ramp.outputs["Color"], cav_mul.inputs[0])
        links.new(noise_mod.outputs[0], cav_mul.inputs[1])

        pat_scale = nodes.new("ShaderNodeMath")
        pat_scale.operation = "MULTIPLY"
        pat_scale.use_clamp = True
        pat_scale.inputs[1].default_value = patina
        links.new(cav_mul.outputs[0], pat_scale.inputs[0])
        ao_mask_sock = pat_scale.outputs[0]

        _, fac_in, a_in, b_in, out_c = _mix_rgba(nodes, links, "MIX")
        links.new(ao_mask_sock, fac_in)
        if color_sock is not None:
            links.new(color_sock, a_in)
        else:
            a_in.default_value = base_rgba
        b_in.default_value = patina_rgba
        color_sock = out_c

    # 3. Bevel normal-delta edge wear mask (brightens sharp edges & bevels with exposed metal)
    edge_mask_sock = None
    if wear_edge > 0.001:
        geom = nodes.new("ShaderNodeNewGeometry")
        bev = nodes.new("ShaderNodeBevel")
        bev.samples = 4
        bev.inputs["Radius"].default_value = cfg["bevel_radius"]

        vdist = nodes.new("ShaderNodeVectorMath")
        vdist.operation = "DISTANCE"
        links.new(geom.outputs["Normal"], vdist.inputs[0])
        links.new(bev.outputs["Normal"], vdist.inputs[1])

        edge_ramp = nodes.new("ShaderNodeValToRGB")
        edge_ramp.color_ramp.elements[0].position = 0.04
        edge_ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        edge_ramp.color_ramp.elements[1].position = 0.34
        edge_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        links.new(vdist.outputs["Value"], edge_ramp.inputs["Fac"])

        # Organic edge-wear breakup so edges feel hand-handled, not CAD wireframe
        breakup = nodes.new("ShaderNodeMath")
        breakup.operation = "MULTIPLY_ADD"
        breakup.use_clamp = True
        breakup.inputs[1].default_value = 0.65
        breakup.inputs[2].default_value = 0.45
        links.new(grime_noise.outputs["Fac"], breakup.inputs[0])

        edge_mul = nodes.new("ShaderNodeMath")
        edge_mul.operation = "MULTIPLY"
        edge_mul.use_clamp = True
        links.new(edge_ramp.outputs["Color"], edge_mul.inputs[0])
        links.new(breakup.outputs[0], edge_mul.inputs[1])

        edge_scale = nodes.new("ShaderNodeMath")
        edge_scale.operation = "MULTIPLY"
        edge_scale.use_clamp = True
        edge_scale.inputs[1].default_value = wear_edge
        links.new(edge_mul.outputs[0], edge_scale.inputs[0])
        edge_mask_sock = edge_scale.outputs[0]

        _, fac_in, a_in, b_in, out_c = _mix_rgba(nodes, links, "MIX")
        links.new(edge_mask_sock, fac_in)
        if color_sock is not None:
            links.new(color_sock, a_in)
        else:
            a_in.default_value = base_rgba
        b_in.default_value = edge_rgba
        color_sock = out_c

    if color_sock is not None:
        links.new(color_sock, bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = base_rgba

    # 4. Roughness: base + grime variation + rougher inside crevices - smoother on worn edges
    rough_sock = None
    r_noise = nodes.new("ShaderNodeMath")
    r_noise.operation = "MULTIPLY_ADD"
    r_noise.use_clamp = True
    r_noise.inputs[1].default_value = 0.16 * max(0.25, patina)
    r_noise.inputs[2].default_value = max(0.04, roughness_base - 0.08 * max(0.25, patina))
    links.new(grime_noise.outputs["Fac"], r_noise.inputs[0])
    rough_sock = r_noise.outputs[0]

    if ao_mask_sock is not None:
        r_cav = nodes.new("ShaderNodeMath")
        r_cav.operation = "MULTIPLY_ADD"
        r_cav.use_clamp = True
        r_cav.inputs[1].default_value = 0.38
        links.new(ao_mask_sock, r_cav.inputs[0])
        links.new(rough_sock, r_cav.inputs[2])
        rough_sock = r_cav.outputs[0]

    if edge_mask_sock is not None:
        r_edg = nodes.new("ShaderNodeMath")
        r_edg.operation = "MULTIPLY_ADD"
        r_edg.use_clamp = True
        r_edg.inputs[1].default_value = -0.22
        links.new(edge_mask_sock, r_edg.inputs[0])
        links.new(rough_sock, r_edg.inputs[2])
        rough_sock = r_edg.outputs[0]

    links.new(rough_sock, bsdf.inputs["Roughness"])

    # 5. Metallic (patina in crevices slightly damps metallic reflectance like real oxide/verdigris)
    if ao_mask_sock is not None and cfg["metallic"] > 0.2:
        m_sub = nodes.new("ShaderNodeMath")
        m_sub.operation = "MULTIPLY_ADD"
        m_sub.use_clamp = True
        m_sub.inputs[1].default_value = -0.55 * cfg["metallic"]
        m_sub.inputs[2].default_value = cfg["metallic"]
        links.new(ao_mask_sock, m_sub.inputs[0])
        links.new(m_sub.outputs[0], bsdf.inputs["Metallic"])
    else:
        bsdf.inputs["Metallic"].default_value = cfg["metallic"]

    # 6. Directional anisotropic brushed grain + hammered dimples + surface micro-bump
    height_sock = None
    if aniso > 0.01:
        _set_input(bsdf, "Anisotropic", aniso)
        _set_input(bsdf, "Anisotropic Rotation", cfg["anisotropic_rotation"])
        amap = nodes.new("ShaderNodeMapping")
        amap.inputs["Scale"].default_value = cfg["anisotropic_scale"]
        amap.inputs["Rotation"].default_value = (0.0, 0.0, cfg["anisotropic_rotation"] * math.pi * 2.0)
        links.new(tex.outputs["Object"], amap.inputs["Vector"])
        brush = nodes.new("ShaderNodeTexNoise")
        brush.inputs["Scale"].default_value = 2.0
        brush.inputs["Detail"].default_value = 6.0
        brush.inputs["Roughness"].default_value = 0.55
        links.new(amap.outputs["Vector"], brush.inputs["Vector"])
        b_scale = nodes.new("ShaderNodeMath")
        b_scale.operation = "MULTIPLY"
        b_scale.inputs[1].default_value = 0.55 * aniso
        links.new(brush.outputs["Fac"], b_scale.inputs[0])
        height_sock = b_scale.outputs[0]

    if hammered > 0.01:
        vor = nodes.new("ShaderNodeTexVoronoi")
        vor.feature = "SMOOTH_F1"
        vor.inputs["Scale"].default_value = 18.0
        if "Smoothness" in vor.inputs:
            vor.inputs["Smoothness"].default_value = 0.35
        links.new(tex.outputs["Object"], vor.inputs["Vector"])
        h_scale = nodes.new("ShaderNodeMath")
        h_scale.operation = "MULTIPLY"
        h_scale.inputs[1].default_value = 0.85 * hammered
        links.new(vor.outputs["Distance"], h_scale.inputs[0])
        if height_sock is not None:
            h_add = nodes.new("ShaderNodeMath")
            h_add.operation = "ADD"
            links.new(height_sock, h_add.inputs[0])
            links.new(h_scale.outputs[0], h_add.inputs[1])
            height_sock = h_add.outputs[0]
        else:
            height_sock = h_scale.outputs[0]

    if cfg["bump_strength"] > 0.005:
        if height_sock is None:
            height_sock = grime_noise.outputs["Fac"]
        else:
            g_add = nodes.new("ShaderNodeMath")
            g_add.operation = "MULTIPLY_ADD"
            g_add.inputs[1].default_value = 0.35
            links.new(grime_noise.outputs["Fac"], g_add.inputs[0])
            links.new(height_sock, g_add.inputs[2])
            height_sock = g_add.outputs[0]
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = cfg["bump_strength"]
        bump.inputs["Distance"].default_value = 0.015
        links.new(height_sock, bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # 7. Clear coat, IOR, thin-film iridescence, emission
    _set_input(bsdf, "IOR", cfg["ior"])
    _set_input(bsdf, "Coat Weight", cfg["coat"])
    _set_input(bsdf, "Coat Roughness", cfg["coat_roughness"])
    if cfg["thin_film_thickness"] > 0.0:
        _set_input(bsdf, "Thin Film Thickness", cfg["thin_film_thickness"])
        _set_input(bsdf, "Thin Film IOR", cfg["thin_film_ior"])
    if cfg["glow"] > 0.0:
        _set_input(bsdf, "Emission Color", base_rgba)
        _set_input(bsdf, "Emission Strength", cfg["glow"])

    _attach_glass_aov(nodes, links, value_rgba=(0.0, 0.0, 0.0, 1.0))
    return mat


def build_glass_material(name, material_spec="crystal_glass", overrides=None):
    """Build a Cycles optical glass dome & sight-tube lens shader.

    Features Fresnel grazing specular reflections, subtle directional micro-scratches, thin-film anti-reflective
    tint, IOR refraction, optional rim condensation droplets, and shadow-ray transparency so curved glass covers
    never black out dial faces or gauge wells beneath them.
    """
    _require_bpy()
    cfg = resolve_material_spec(material_spec, overrides=overrides)
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes["Principled BSDF"]
    out = nodes["Material Output"]

    base = cfg["base"]
    base_rgba = base + (1.0,)
    ior = float(cfg.get("ior", 1.52))
    rough = max(0.01, float(cfg.get("roughness", 0.025)))
    scratches = float(cfg.get("scratches", 0.18))
    condensation = float(cfg.get("condensation", 0.0))

    tex = nodes.new("ShaderNodeTexCoord")
    lw = nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.28

    # Subtle micro-scratches (fine stretched noise)
    rough_sock = None
    if scratches > 0.005 or condensation > 0.005:
        smap = nodes.new("ShaderNodeMapping")
        smap.inputs["Scale"].default_value = (12.0, 95.0, 12.0)
        smap.inputs["Rotation"].default_value = (0.0, 0.0, 0.6)
        links.new(tex.outputs["Object"], smap.inputs["Vector"])
        snoise = nodes.new("ShaderNodeTexNoise")
        snoise.inputs["Scale"].default_value = 3.5
        snoise.inputs["Detail"].default_value = 6.0
        links.new(smap.outputs["Vector"], snoise.inputs["Vector"])

        sramp = nodes.new("ShaderNodeValToRGB")
        sramp.color_ramp.elements[0].position = 0.62
        sramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        sramp.color_ramp.elements[1].position = 0.88
        sramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        links.new(snoise.outputs["Fac"], sramp.inputs["Fac"])

        r_add = nodes.new("ShaderNodeMath")
        r_add.operation = "MULTIPLY_ADD"
        r_add.use_clamp = True
        r_add.inputs[1].default_value = 0.14 * scratches
        r_add.inputs[2].default_value = rough
        links.new(sramp.outputs["Color"], r_add.inputs[0])
        rough_sock = r_add.outputs[0]

        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.035 * scratches
        bump.inputs["Distance"].default_value = 0.005
        links.new(sramp.outputs["Color"], bump.inputs["Height"])
        bump_out = bump.outputs["Normal"]
    else:
        bump_out = None

    # Optional rim condensation (frosted micro-droplets strongest around grazing curved perimeter)
    rim_cond_sock = None
    if condensation > 0.005:
        pow_rim = nodes.new("ShaderNodeMath")
        pow_rim.operation = "POWER"
        pow_rim.use_clamp = True
        pow_rim.inputs[1].default_value = 2.4
        links.new(lw.outputs["Facing"], pow_rim.inputs[0])

        drops = nodes.new("ShaderNodeTexVoronoi")
        drops.inputs["Scale"].default_value = 48.0
        links.new(tex.outputs["Object"], drops.inputs["Vector"])

        dramp = nodes.new("ShaderNodeValToRGB")
        dramp.color_ramp.elements[0].position = 0.15
        dramp.color_ramp.elements[0].color = (1.0, 1.0, 1.0, 1.0)
        dramp.color_ramp.elements[1].position = 0.58
        dramp.color_ramp.elements[1].color = (0.25, 0.25, 0.25, 1.0)
        links.new(drops.outputs["Distance"], dramp.inputs["Fac"])

        cmul = nodes.new("ShaderNodeMath")
        cmul.operation = "MULTIPLY"
        cmul.use_clamp = True
        links.new(pow_rim.outputs[0], cmul.inputs[0])
        links.new(dramp.outputs["Color"], cmul.inputs[1])

        cscale = nodes.new("ShaderNodeMath")
        cscale.operation = "MULTIPLY"
        cscale.use_clamp = True
        cscale.inputs[1].default_value = condensation
        links.new(cmul.outputs[0], cscale.inputs[0])
        rim_cond_sock = cscale.outputs[0]

        rc_add = nodes.new("ShaderNodeMath")
        rc_add.operation = "MULTIPLY_ADD"
        rc_add.use_clamp = True
        rc_add.inputs[1].default_value = 0.42
        links.new(rim_cond_sock, rc_add.inputs[0])
        if rough_sock is not None:
            links.new(rough_sock, rc_add.inputs[2])
        else:
            rc_add.inputs[2].default_value = rough
        rough_sock = rc_add.outputs[0]

        cbump = nodes.new("ShaderNodeBump")
        cbump.inputs["Strength"].default_value = 0.12 * condensation
        cbump.inputs["Distance"].default_value = 0.008
        links.new(rim_cond_sock, cbump.inputs["Height"])
        if bump_out is not None:
            links.new(bump_out, cbump.inputs["Normal"])
        bump_out = cbump.outputs["Normal"]

    bsdf.inputs["Base Color"].default_value = base_rgba
    bsdf.inputs["Metallic"].default_value = 0.0
    if rough_sock is not None:
        links.new(rough_sock, bsdf.inputs["Roughness"])
    else:
        bsdf.inputs["Roughness"].default_value = rough
    if bump_out is not None:
        links.new(bump_out, bsdf.inputs["Normal"])

    _set_input(bsdf, "IOR", ior)
    _set_input(bsdf, ("Transmission Weight", "Transmission"), 1.0)
    _set_input(bsdf, "Coat Weight", float(cfg.get("coat", 0.95)))
    _set_input(bsdf, "Coat Roughness", float(cfg.get("coat_roughness", 0.02)))
    _set_input(bsdf, "Specular IOR Level", 0.55)
    if cfg.get("thin_film_thickness", 0.0) > 0.0:
        _set_input(bsdf, "Thin Film Thickness", float(cfg["thin_film_thickness"]))
        _set_input(bsdf, "Thin Film IOR", float(cfg.get("thin_film_ior", 1.38)))

    # Shadow rays pass transparently so curved domes & sight-glass covers never black out dial faces/wells
    lp = nodes.new("ShaderNodeLightPath")
    trans = nodes.new("ShaderNodeBsdfTransparent")
    trans.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    shadow_mix = nodes.new("ShaderNodeMixShader")
    links.new(lp.outputs["Is Shadow Ray"], shadow_mix.inputs["Fac"])
    links.new(bsdf.outputs["BSDF"], shadow_mix.inputs[1])
    links.new(trans.outputs["BSDF"], shadow_mix.inputs[2])

    # Clear architectural optical mix: head-on stays crystal clear, grazing angles catch strong Fresnel reflection
    fres = nodes.new("ShaderNodeFresnel")
    fres.inputs["IOR"].default_value = ior
    f_boost = nodes.new("ShaderNodeMath")
    f_boost.operation = "MULTIPLY_ADD"
    f_boost.use_clamp = True
    f_boost.inputs[1].default_value = 0.82
    f_boost.inputs[2].default_value = 0.14 if cfg.get("name") == "smoked_glass" else 0.04
    links.new(fres.outputs["Fac"], f_boost.inputs[0])

    if rim_cond_sock is not None:
        f_cond = nodes.new("ShaderNodeMath")
        f_cond.operation = "MAXIMUM"
        f_cond.use_clamp = True
        links.new(f_boost.outputs[0], f_cond.inputs[0])
        links.new(rim_cond_sock, f_cond.inputs[1])
        glass_fac = f_cond.outputs[0]
    else:
        glass_fac = f_boost.outputs[0]

    # For smoked_glass, tint the transparent transmission slightly; for crystal_glass keep near-white transparent
    if cfg.get("name") == "smoked_glass":
        clear_trans = nodes.new("ShaderNodeBsdfTransparent")
        clear_trans.inputs["Color"].default_value = (
            min(1.0, base[0] * 0.65 + 0.35),
            min(1.0, base[1] * 0.65 + 0.35),
            min(1.0, base[2] * 0.65 + 0.35),
            1.0,
        )
    else:
        clear_trans = trans

    cam_mix = nodes.new("ShaderNodeMixShader")
    links.new(glass_fac, cam_mix.inputs["Fac"])
    links.new(clear_trans.outputs["BSDF"], cam_mix.inputs[1])
    links.new(shadow_mix.outputs["Shader"], cam_mix.inputs[2])
    links.new(cam_mix.outputs["Shader"], out.inputs["Surface"])

    # Export Fresnel/rim mask into custom AOV `ui_glass`
    comb = nodes.new("ShaderNodeCombineColor")
    links.new(glass_fac, comb.inputs["Red"])
    links.new(glass_fac, comb.inputs["Green"])
    links.new(glass_fac, comb.inputs["Blue"])
    _attach_glass_aov(nodes, links, color_socket=comb.outputs["Color"])
    return mat


def setup_world_and_studio_rig(
    scene,
    center=(0.0, 0.0),
    span=2.0,
    world_env=None,
    exposure=1.0,
    world_strength=0.6,
    key_angle=-45.0,
    key_tint=(1.0, 0.92, 0.8),
    rim_tint=(0.75, 0.85, 1.0),
    add_floor=True,
    strip_strength=6.0,
):
    """Configure a world-matched HDRI/environment shader mixed with calibrated macro studio key/rim strips.

    When ``world_env`` points to an existing ``world.png`` screenshot/environment image, projects it softly into
    Blender's World Shader blended with a calibrated studio gradient so metallic and glass UI hardware reflects
    the actual game world palette.
    """
    _require_bpy()
    import mathutils

    cx, cy = float(center[0]), float(center[1])
    span = max(0.5, float(span))
    ex = float(exposure)

    world = bpy.data.worlds.new("lookdev_world")
    scene.world = world
    world.use_nodes = True
    wn, wl = world.node_tree.nodes, world.node_tree.links
    bg = wn["Background"]

    # Calibrated studio vertical sky/floor gradient
    tc = wn.new("ShaderNodeTexCoord")
    sep = wn.new("ShaderNodeSeparateXYZ")
    wl.new(tc.outputs["Generated"], sep.inputs["Vector"])
    grad = wn.new("ShaderNodeValToRGB")
    grad.color_ramp.elements[0].position = 0.0
    grad.color_ramp.elements[0].color = (0.08, 0.09, 0.11, 1.0)
    grad.color_ramp.elements[1].position = 1.0
    grad.color_ramp.elements[1].color = (0.34, 0.36, 0.42, 1.0)
    mid = grad.color_ramp.elements.new(0.5)
    mid.color = (0.20, 0.21, 0.25, 1.0)
    wl.new(sep.outputs["Z"], grad.inputs["Fac"])

    if world_env and os.path.isfile(world_env):
        mapping = wn.new("ShaderNodeMapping")
        mapping.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(20.0))
        wl.new(tc.outputs["Generated"], mapping.inputs["Vector"])
        env = wn.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(os.path.abspath(world_env), check_existing=True)
        wl.new(mapping.outputs["Vector"], env.inputs["Vector"])

        hsv = wn.new("ShaderNodeHueSaturation")
        hsv.inputs["Saturation"].default_value = 0.82
        hsv.inputs["Value"].default_value = 0.90
        wl.new(env.outputs["Color"], hsv.inputs["Color"])

        _, fac_in, a_in, b_in, out_c = _mix_rgba(wn, wl, "MIX")
        fac_in.default_value = 0.68
        wl.new(grad.outputs["Color"], a_in)
        wl.new(hsv.outputs["Color"], b_in)
        wl.new(out_c, bg.inputs["Color"])
        bg.inputs["Strength"].default_value = float(world_strength) * 1.05
    else:
        wl.new(grad.outputs["Color"], bg.inputs["Color"])
        bg.inputs["Strength"].default_value = float(world_strength)

    created = []

    def _area(nm, loc, energy, color, size):
        ld = bpy.data.lights.new(nm, "AREA")
        ld.energy = energy
        ld.color = color
        ld.size = size
        lo = bpy.data.objects.new(nm, ld)
        scene.collection.objects.link(lo)
        lo.location = loc
        target = mathutils.Vector((cx, cy, 0.0))
        direction = target - mathutils.Vector(loc)
        lo.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        created.append(lo)
        return lo

    def _emissive_card(nm, verts, color, strength):
        me = bpy.data.meshes.new(nm)
        me.from_pydata(verts, [], [(0, 1, 2, 3)])
        ob = bpy.data.objects.new(nm, me)
        scene.collection.objects.link(ob)
        mat = bpy.data.materials.new(f"{nm}_mat")
        mat.use_nodes = True
        mn, ml = mat.node_tree.nodes, mat.node_tree.links
        mn.clear()
        o_ = mn.new("ShaderNodeOutputMaterial")
        e_ = mn.new("ShaderNodeEmission")
        e_.inputs["Color"].default_value = tuple(color) + (1.0,)
        e_.inputs["Strength"].default_value = strength
        ml.new(e_.outputs[0], o_.inputs[0])
        ob.data.materials.append(mat)
        ob.visible_camera = False
        created.append(ob)
        return ob

    # Position warm key light along `key_angle` (-45 deg = top-left classic UI key; angled to sculpt bevels/rivets)
    rad = math.radians(float(key_angle))
    kx = cx + math.sin(rad) * span * 1.45
    ky = cy + math.cos(rad) * span * 1.45
    _area("key", (kx, ky, span * 1.65), 620.0 * span * span * ex, key_tint, span * 1.35)
    # Cool rim opposite key
    rx = cx - math.sin(rad) * span * 1.55
    ry = cy - math.cos(rad) * span * 0.45
    _area("rim", (rx, ry, span * 1.25), 420.0 * span * span * ex, rim_tint, span * 0.95)

    # Overhead bright macro strip card (catches crisp specular bands on curved bevels and glass domes)
    _emissive_card(
        "strip",
        [
            (cx - span * 3.0, cy + span * 1.2, span * 1.6),
            (cx + span * 3.0, cy + span * 1.2, span * 1.6),
            (cx + span * 3.0, cy + span * 2.2, span * 0.8),
            (cx - span * 3.0, cy + span * 2.2, span * 0.8),
        ],
        (1.0, 0.97, 0.90),
        float(strip_strength) * ex,
    )

    if add_floor:
        _emissive_card(
            "floor",
            [
                (cx - span * 3.0, cy - span * 1.2, span * 1.6),
                (cx + span * 3.0, cy - span * 1.2, span * 1.6),
                (cx + span * 3.0, cy - span * 2.4, span * 0.6),
                (cx - span * 3.0, cy - span * 2.4, span * 0.6),
            ],
            (0.05, 0.04, 0.03),
            1.0,
        )
    return created


# ---------------------------------------------------------------------------
# Multi-Pass AOV Compositor Helper
# ---------------------------------------------------------------------------

def _find_layer_collection(layer_col, name):
    if layer_col.collection.name == name:
        return layer_col
    for ch in layer_col.children:
        hit = _find_layer_collection(ch, name)
        if hit is not None:
            return hit
    return None


def setup_aov_compositor(scene, out_path, glass_objects=None, base_objects=None):
    """Configure Blender Cycles view layers and compositor to export composable AOV layers alongside the beauty render.

    Produces raw pass files in a temporary directory during ``bpy.ops.render.render(write_still=True)``; call
    ``finalize_aov_outputs(ctx)`` immediately after rendering to write clean RGBA PNGs at:
      - ``<stem>_base.png``     (unobstructed base hardware without glass covers)
      - ``<stem>_shadow.png``   (ambient-occlusion crevice shadow alpha overlay)
      - ``<stem>_glass.png``    (semi-transparent specular glass reflection + rim overlay)
      - ``<stem>_emissive.png`` (emissive glow pass RGBA)
    """
    _require_bpy()
    glass_objects = [ob for ob in (glass_objects or []) if ob is not None]
    glass_set = set(glass_objects)

    vl_main = scene.view_layers[0]
    vl_main.use_pass_emit = True
    vl_main.use_pass_ambient_occlusion = True
    vl_main.use_pass_glossy_direct = True
    vl_main.use_pass_glossy_indirect = True
    if not any(a.name == "ui_glass" for a in vl_main.aovs):
        aov = vl_main.aovs.add()
        aov.name = "ui_glass"
        aov.type = "COLOR"

    has_glass = len(glass_objects) > 0
    vl_base = None
    vl_glass = None

    if has_glass:
        # Partition renderable piece meshes into UI_Base and UI_Glass collections while leaving lights/camera shared.
        col_base = bpy.data.collections.new("UI_Base")
        col_glass = bpy.data.collections.new("UI_Glass")
        scene.collection.children.link(col_base)
        scene.collection.children.link(col_glass)

        if base_objects is None:
            base_candidates = [
                ob for ob in list(scene.collection.objects)
                if ob not in glass_set and ob.type not in ("CAMERA", "LIGHT") and ob.visible_camera
            ]
        else:
            base_candidates = [ob for ob in base_objects if ob is not None and ob not in glass_set]

        for ob in base_candidates:
            if ob.name not in col_base.objects:
                col_base.objects.link(ob)
            if ob.name in scene.collection.objects:
                scene.collection.objects.unlink(ob)
        for ob in glass_objects:
            if ob.name not in col_glass.objects:
                col_glass.objects.link(ob)
            if ob.name in scene.collection.objects:
                scene.collection.objects.unlink(ob)

        # Unobstructed hardware base layer (glass excluded — also supplies clean AO shadow & Emission under glass!)
        vl_base = scene.view_layers.new("AOV_Base")
        vl_base.use_pass_emit = True
        vl_base.use_pass_ambient_occlusion = True
        lc_g_in_base = _find_layer_collection(vl_base.layer_collection, "UI_Glass")
        if lc_g_in_base is not None:
            lc_g_in_base.exclude = True

        # Isolated glass reflection layer (base hardware set indirect_only so glass still reflects it,
        # while direct camera rays only shade the curved glass cover/dome!)
        vl_glass = scene.view_layers.new("AOV_Glass")
        vl_glass.use_pass_glossy_direct = True
        vl_glass.use_pass_glossy_indirect = True
        vl_glass.use_pass_diffuse_direct = True
        vl_glass.use_pass_diffuse_indirect = True
        lc_b_in_glass = _find_layer_collection(vl_glass.layer_collection, "UI_Base")
        if lc_b_in_glass is not None:
            lc_b_in_glass.indirect_only = True

    tmp_dir = tempfile.mkdtemp(prefix="parallax_aov_")

    # Blender 5.0+ uses scene.compositing_node_group; Blender 4.x uses scene.node_tree.
    is_b5 = hasattr(scene, "compositing_node_group")
    if is_b5:
        nt = bpy.data.node_groups.new("ParallaxAOVComp", "CompositorNodeTree")
        scene.compositing_node_group = nt
        nt.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        comp_out = nt.nodes.new("NodeGroupOutput")
        comp_in = comp_out.inputs["Image"]
    else:
        scene.use_nodes = True
        nt = scene.node_tree
        nt.nodes.clear()
        comp_out = nt.nodes.new("CompositorNodeComposite")
        comp_in = comp_out.inputs["Image"]

    rl_main = nt.nodes.new("CompositorNodeRLayers")
    rl_main.layer = vl_main.name
    nt.links.new(rl_main.outputs["Image"], comp_in)

    of = nt.nodes.new("CompositorNodeOutputFile")
    if hasattr(of.format, "media_type"):
        of.format.media_type = "IMAGE"
    of.format.file_format = "PNG"
    of.format.color_mode = "RGBA"
    if hasattr(of, "directory"):
        of.directory = tmp_dir
        of.file_name = ""
    else:
        of.base_path = tmp_dir
        of.file_slots.clear()

    def _add_slot(slot_name, socket):
        if hasattr(of, "file_output_items"):
            of.file_output_items.new("RGBA", slot_name)
            nt.links.new(socket, of.inputs[slot_name])
        else:
            of.file_slots.new(slot_name)
            nt.links.new(socket, of.inputs[-1])

    _add_slot("beauty", rl_main.outputs["Image"])

    if has_glass and vl_base is not None and vl_glass is not None:
        rl_base = nt.nodes.new("CompositorNodeRLayers")
        rl_base.layer = vl_base.name
        rl_glass = nt.nodes.new("CompositorNodeRLayers")
        rl_glass.layer = vl_glass.name
        _add_slot("base", rl_base.outputs["Image"])
        _add_slot("emit", rl_base.outputs["Emission"])
        _add_slot("ao", rl_base.outputs["Ambient Occlusion"])
        _add_slot("glass_img", rl_glass.outputs["Image"])
        _add_slot("glass_gd", rl_glass.outputs["Glossy Direct"])
        _add_slot("glass_gi", rl_glass.outputs["Glossy Indirect"])
        _add_slot("glass_dd", rl_glass.outputs["Diffuse Direct"])
    else:
        _add_slot("base", rl_main.outputs["Image"])
        _add_slot("emit", rl_main.outputs["Emission"])
        _add_slot("ao", rl_main.outputs["Ambient Occlusion"])
        _add_slot("gloss_d", rl_main.outputs["Glossy Direct"])
        _add_slot("gloss_i", rl_main.outputs["Glossy Indirect"])

    return {
        "out_path": os.path.abspath(out_path),
        "tmp_dir": tmp_dir,
        "has_glass": has_glass,
        "paths": aov_output_paths(out_path),
    }


def _find_pass_file(tmp_dir, stem):
    exact = os.path.join(tmp_dir, f"{stem}.png")
    if os.path.isfile(exact):
        return exact
    if os.path.isdir(tmp_dir):
        for fn in sorted(os.listdir(tmp_dir)):
            if fn.startswith(stem) and fn.lower().endswith(".png"):
                return os.path.join(tmp_dir, fn)
    return None


def _load_rgba_array(path):
    import numpy as np
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    arr = np.array(img.pixels[:], dtype=np.float32).reshape(h, w, 4)
    bpy.data.images.remove(img)
    return arr, w, h


def _save_rgba_array(arr, w, h, dest_path):
    import numpy as np
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)) or ".", exist_ok=True)
    img = bpy.data.images.new(os.path.basename(dest_path), width=w, height=h, alpha=True)
    img.pixels.foreach_set(np.clip(arr, 0.0, 1.0).astype(np.float32).ravel())
    img.filepath_raw = os.path.abspath(dest_path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def finalize_aov_outputs(aov_ctx):
    """Compose and write clean RGBA ``_base.png``, ``_shadow.png``, ``_glass.png``, and ``_emissive.png`` passes."""
    _require_bpy()
    import numpy as np

    tmp_dir = aov_ctx["tmp_dir"]
    paths = aov_ctx["paths"]
    has_glass = aov_ctx["has_glass"]

    try:
        beauty_f = _find_pass_file(tmp_dir, "beauty")
        base_f = _find_pass_file(tmp_dir, "base") or beauty_f
        ao_f = _find_pass_file(tmp_dir, "ao")
        emit_f = _find_pass_file(tmp_dir, "emit")

        beauty, w, h = _load_rgba_array(beauty_f)
        base_arr, _, _ = _load_rgba_array(base_f)
        mask_alpha = beauty[:, :, 3]

        # 1. _base.png — unobstructed hardware RGBA
        _save_rgba_array(base_arr, w, h, paths["base"])

        # 2. _shadow.png — ambient occlusion crevice shadow RGBA (dark ink shadow on transparent film)
        if ao_f:
            ao_arr, _, _ = _load_rgba_array(ao_f)
            ao_lum = 0.2126 * ao_arr[:, :, 0] + 0.7152 * ao_arr[:, :, 1] + 0.0722 * ao_arr[:, :, 2]
            shad_a = np.clip((1.0 - ao_lum) * 1.15, 0.0, 0.92) * mask_alpha
        else:
            shad_a = np.zeros((h, w), dtype=np.float32)
        shad = np.zeros((h, w, 4), dtype=np.float32)
        shad[:, :, 0] = 0.02
        shad[:, :, 1] = 0.02
        shad[:, :, 2] = 0.03
        shad[:, :, 3] = shad_a
        _save_rgba_array(shad, w, h, paths["shadow"])

        # 3. _glass.png — denoised semi-transparent glass reflection + Fresnel rim + condensation overlay
        if has_glass:
            g_img_f = _find_pass_file(tmp_dir, "glass_img")
            g_alpha = _load_rgba_array(g_img_f)[0][:, :, 3] if g_img_f else np.zeros((h, w), dtype=np.float32)
            # Both beauty and base are Cycles-denoised; their positive delta over the glass mask isolates
            # silky-smooth curved specular arcs, Fresnel rim, scratches, and condensation without fireflies
            # and without baking the underlying dial face/wells into the overlay.
            diff_pos = np.maximum(beauty[:, :, :3] - base_arr[:, :, :3], 0.0)
            diff_peak = diff_pos.max(axis=2)
            diff_lum = 0.2126 * diff_pos[:, :, 0] + 0.7152 * diff_pos[:, :, 1] + 0.0722 * diff_pos[:, :, 2]
            in_glass = g_alpha > 0.01
            # Un-premultiply color slightly so low-alpha highlights stay luminous when alpha-composited in Roblox
            g_out_a = np.where(in_glass, np.clip(np.maximum(diff_peak * 1.15, diff_lum * 1.25), 0.0, 0.90), 0.0)
            safe_a = np.maximum(g_out_a, 1e-4)[:, :, None]
            g_rgb = np.where(in_glass[:, :, None], np.clip(diff_pos / safe_a, 0.0, 1.0), 0.0)
            g_out = np.zeros((h, w, 4), dtype=np.float32)
            g_out[:, :, :3] = g_rgb
            g_out[:, :, 3] = g_out_a
            _save_rgba_array(g_out, w, h, paths["glass"])
        else:
            gd_f = _find_pass_file(tmp_dir, "gloss_d")
            gi_f = _find_pass_file(tmp_dir, "gloss_i")
            spec_rgb = np.zeros((h, w, 3), dtype=np.float32)
            for pf in (gd_f, gi_f):
                if pf:
                    spec_rgb += _load_rgba_array(pf)[0][:, :, :3]
            spec_peak = spec_rgb.max(axis=2)
            g_out = np.zeros((h, w, 4), dtype=np.float32)
            g_out[:, :, :3] = np.clip(spec_rgb, 0.0, 1.0)
            g_out[:, :, 3] = np.clip(spec_peak * 0.85, 0.0, 0.85) * mask_alpha
            _save_rgba_array(g_out, w, h, paths["glass"])

        # 4. _emissive.png — glowing ticks / gems / halos RGBA
        if emit_f:
            em_arr, _, _ = _load_rgba_array(emit_f)
            em_rgb = np.clip(em_arr[:, :, :3], 0.0, 1.0)
            em_a = np.clip(em_rgb.max(axis=2), 0.0, 1.0)
            em_out = np.zeros((h, w, 4), dtype=np.float32)
            em_out[:, :, :3] = em_rgb
            em_out[:, :, 3] = em_a
        else:
            em_out = np.zeros((h, w, 4), dtype=np.float32)
        _save_rgba_array(em_out, w, h, paths["emissive"])
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return paths
