"""pbr_smart_materials.py — Curvature/AO/Bent-Normal-Driven Procedural Smart PBR Material System (v4).

Pure-NumPy, CPU-fast (< 0.35s at 1024px on Tier 0-1 CPUs) smart mask synthesis,
29 curated MIT-safe production material presets with restrained factory-used 3-layer
physical paint wear (Topcoat -> Narrow Primer Halo -> Exposed Bare Metal), razor-sharp
Voronoi + fine-noise thresholded chipping, directional anisotropic brushed metal
(UV, radial lathe, and triplanar coordinates), 2D domain-warped chiseled stone &
organic/mineral/bark/cast/lacquer/woven micro-grain, full `rbx_stamps.py` height-field
detail stamp projection with Reoriented Normal Mapping (RNM), procedural chipped
analytic-SDF vector stencils & circular/linear dials, single- and multi-Material-ID
PBR map composition, multi-engine channel export (Roblox, Godot 4, Unreal 5, Unity via
``kit/core/export_profiles.py``), low-IOR anti-reflective crystal with shadow-ray bypass,
gradient emissive cores, per-island ``Col_BlockJitter`` shading, matte optical baffles,
and a live Blender 5.2+ Cycles Principled BSDF shader graph builder.

Pure-NumPy API (zero Blender or GPU dependencies):
  - ``SMART_PRESETS`` (29 curated production presets)
  - ``list_presets()`` / ``get_preset(preset)``
  - ``compute_wear_mask(curvature, ao=None, noise_seed=42, edge_strength=0.75, wear_amount=0.30)``
  - ``compute_three_layer_wear_masks(wear_mask, primer_width=0.08, bare_threshold=0.42)``
  - ``compute_grime_mask(ao, bent_normal=None, cavity_strength=0.8, dust_up_strength=0.35)``
  - ``compose_smart_pbr_maps(preset, baked_channels, wear=0.30, grime=0.25, seed=0)``
  - ``compose_multi_id_smart_pbr(id_map, id_to_preset, baked_channels, wear=0.30, grime=0.25, seed=0)``
  - ``apply_detail_stamps_to_maps(maps, stamp_specs, tex_size_mm=(100.0, 100.0))``
  - ``stamp_technical_decal(maps, kind, uv_box=..., ...)``
  - ``save_smart_pbr_set(maps, out_dir, name, engine="all")``

Blender 5.2+ Live Shader Graph API:
  - ``apply_smart_material(obj, preset, baked_paths=None, wear=0.30, grime=0.25, name=None, ..., brush_mode="auto")``
  - ``apply_smart_pbr_material`` (alias for ``apply_smart_material``)
  - ``apply_optical_baffle_material(obj, name=None)``
  - ``build_gradient_emissive_material(name, core_rgb=..., edge_rgb=..., strength=7.5)``
"""

from __future__ import annotations

import math
import os
import struct
import sys
import zlib
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.dirname(_HERE)
_CORE_DIR = os.path.join(_KIT_DIR, "core")
for _p in (_HERE, _CORE_DIR):
    if _p not in sys.path and os.path.isdir(_p):
        sys.path.insert(0, _p)

import export_profiles  # noqa: E402
import rbx_stamps  # noqa: E402

try:
    import bpy  # type: ignore
except ImportError:  # pragma: no cover - pure-Python mode
    bpy = None


# ---------------------------------------------------------------------------
# Curated MIT-Safe Production Smart Material Presets (29 presets)
# ---------------------------------------------------------------------------

SMART_PRESETS: dict[str, dict[str, Any]] = {
    "anodized_gunmetal": {
        "name": "anodized_gunmetal",
        "label": "Anodized Gunmetal",
        "category": "metal",
        "base_color": (0.14, 0.155, 0.18),
        "metallic": 0.88,
        "roughness": 0.34,
        "wear_color": (0.64, 0.67, 0.71),
        "wear_metallic": 0.98,
        "wear_roughness": 0.22,
        "primer_color": (0.34, 0.36, 0.40),  # bead-blasted oxide conversion underlayer
        "primer_metallic": 0.55,
        "primer_roughness": 0.42,
        "primer_width": 0.08,
        "grime_color": (0.04, 0.042, 0.048),
        "grime_roughness": 0.78,
        "grime_metallic": 0.08,
        "dust_color": (0.28, 0.27, 0.25),
        "micro_grain_scale": 96.0,
        "micro_grain_aniso": 4.5,
        "grain_type": "brushed",
        "brush_axis": "u",
        "anisotropic": 0.35,
        "bump_strength": 0.10,
        "roughness_variation": 0.08,
        "albedo_variation": 0.04,
        "coat_weight": 0.18,
        "coat_roughness": 0.22,
        "transmission": 0.0,
        "ior": 1.45,
        "edge_strength": 0.80,
        "cavity_strength": 0.82,
        "dust_up_strength": 0.30,
    },
    "brushed_titanium": {
        "name": "brushed_titanium",
        "label": "Brushed Titanium",
        "category": "metal",
        "base_color": (0.56, 0.58, 0.61),
        "metallic": 0.96,
        "roughness": 0.28,
        "wear_color": (0.78, 0.80, 0.83),
        "wear_metallic": 1.00,
        "wear_roughness": 0.14,
        "grime_color": (0.10, 0.11, 0.12),
        "grime_roughness": 0.74,
        "grime_metallic": 0.12,
        "dust_color": (0.42, 0.41, 0.39),
        "micro_grain_scale": 128.0,
        "micro_grain_aniso": 10.0,
        "grain_type": "brushed",
        "brush_axis": "u",
        "anisotropic": 0.45,
        "bump_strength": 0.12,
        "roughness_variation": 0.09,
        "albedo_variation": 0.04,
        "coat_weight": 0.0,
        "coat_roughness": 0.15,
        "transmission": 0.0,
        "ior": 1.45,
        "edge_strength": 0.72,
        "cavity_strength": 0.76,
        "dust_up_strength": 0.25,
    },
    "hammered_brass": {
        "name": "hammered_brass",
        "label": "Hammered Brass",
        "category": "metal",
        "base_color": (0.76, 0.57, 0.24),
        "metallic": 0.95,
        "roughness": 0.32,
        "wear_color": (0.91, 0.77, 0.42),
        "wear_metallic": 1.00,
        "wear_roughness": 0.15,
        "grime_color": (0.16, 0.20, 0.14),  # dark oxidized bronze/verdigris patina
        "grime_roughness": 0.82,
        "grime_metallic": 0.10,
        "dust_color": (0.38, 0.35, 0.28),
        "micro_grain_scale": 34.0,
        "micro_grain_aniso": 2.2,
        "grain_type": "hammered",
        "brush_axis": "u",
        "bump_strength": 0.24,
        "roughness_variation": 0.11,
        "albedo_variation": 0.06,
        "coat_weight": 0.05,
        "coat_roughness": 0.25,
        "transmission": 0.0,
        "ior": 1.45,
        "edge_strength": 0.78,
        "cavity_strength": 0.86,
        "dust_up_strength": 0.28,
    },
    "forged_steel": {
        "name": "forged_steel",
        "label": "Forged Steel",
        "category": "metal",
        "base_color": (0.28, 0.295, 0.32),
        "metallic": 0.92,
        "roughness": 0.44,
        "wear_color": (0.74, 0.76, 0.79),
        "wear_metallic": 0.99,
        "wear_roughness": 0.19,
        "grime_color": (0.07, 0.06, 0.055),  # mill scale & forge soot
        "grime_roughness": 0.86,
        "grime_metallic": 0.06,
        "dust_color": (0.31, 0.29, 0.26),
        "micro_grain_scale": 52.0,
        "micro_grain_aniso": 3.2,
        "grain_type": "brushed",
        "brush_axis": "u",
        "bump_strength": 0.22,
        "roughness_variation": 0.13,
        "albedo_variation": 0.07,
        "coat_weight": 0.0,
        "coat_roughness": 0.30,
        "transmission": 0.0,
        "ior": 1.45,
        "edge_strength": 0.85,
        "cavity_strength": 0.85,
        "dust_up_strength": 0.32,
    },
    "tactical_polymer": {
        "name": "tactical_polymer",
        "label": "Tactical Polymer",
        "category": "polymer",
        "base_color": (0.11, 0.118, 0.128),
        "metallic": 0.0,
        "roughness": 0.56,
        "wear_color": (0.24, 0.25, 0.27),  # scuffed matte polymer highlights
        "wear_metallic": 0.0,
        "wear_roughness": 0.38,
        "grime_color": (0.045, 0.046, 0.044),
        "grime_roughness": 0.84,
        "grime_metallic": 0.0,
        "dust_color": (0.30, 0.29, 0.26),
        "micro_grain_scale": 140.0,
        "micro_grain_aniso": 1.0,
        "bump_strength": 0.15,
        "roughness_variation": 0.09,
        "albedo_variation": 0.03,
        "coat_weight": 0.04,
        "coat_roughness": 0.45,
        "transmission": 0.0,
        "ior": 1.48,
        "edge_strength": 0.68,
        "cavity_strength": 0.78,
        "dust_up_strength": 0.40,
    },
    "worn_leather": {
        "name": "worn_leather",
        "label": "Worn Leather",
        "category": "organic",
        "base_color": (0.21, 0.125, 0.075),
        "metallic": 0.0,
        "roughness": 0.60,
        "wear_color": (0.40, 0.26, 0.16),  # burnished lighter tan hide on creases/edges
        "wear_metallic": 0.0,
        "wear_roughness": 0.42,
        "grime_color": (0.065, 0.042, 0.028),
        "grime_roughness": 0.82,
        "grime_metallic": 0.0,
        "dust_color": (0.32, 0.27, 0.22),
        "micro_grain_scale": 88.0,
        "micro_grain_aniso": 1.2,
        "grain_type": "leather",
        "bump_strength": 0.26,
        "roughness_variation": 0.14,
        "albedo_variation": 0.08,
        "coat_weight": 0.06,
        "coat_roughness": 0.38,
        "transmission": 0.0,
        "ior": 1.46,
        "edge_strength": 0.72,
        "cavity_strength": 0.84,
        "dust_up_strength": 0.34,
    },
    "varnished_walnut": {
        "name": "varnished_walnut",
        "label": "Varnished Walnut",
        "category": "wood",
        "base_color": (0.26, 0.14, 0.072),
        "metallic": 0.0,
        "roughness": 0.30,
        "wear_color": (0.46, 0.31, 0.18),  # raw exposed dry timber under chipped varnish
        "wear_metallic": 0.0,
        "wear_roughness": 0.68,
        "grime_color": (0.08, 0.048, 0.028),
        "grime_roughness": 0.76,
        "grime_metallic": 0.0,
        "dust_color": (0.35, 0.31, 0.26),
        "micro_grain_scale": 64.0,
        "micro_grain_aniso": 7.5,
        "grain_type": "wood",
        "brush_axis": "u",
        "bump_strength": 0.14,
        "roughness_variation": 0.10,
        "albedo_variation": 0.11,
        "coat_weight": 0.55,
        "coat_roughness": 0.14,
        "transmission": 0.0,
        "ior": 1.50,
        "edge_strength": 0.70,
        "cavity_strength": 0.76,
        "dust_up_strength": 0.32,
    },
    "painted_armor_olive": {
        "name": "painted_armor_olive",
        "label": "Painted Armor Olive",
        "category": "coated_metal",
        "base_color": (0.21, 0.26, 0.165),
        "metallic": 0.06,
        "roughness": 0.48,
        "wear_color": (0.72, 0.74, 0.77),  # chipped bare steel/alloy along convex armor edges!
        "wear_metallic": 0.96,
        "wear_roughness": 0.24,
        "primer_color": (0.38, 0.39, 0.34),  # realistic muted zinc-oxide undercoat halo
        "primer_metallic": 0.05,
        "primer_roughness": 0.62,
        "primer_width": 0.08,
        "grime_color": (0.065, 0.062, 0.048),  # field oil & dark mud in crevices
        "grime_roughness": 0.86,
        "grime_metallic": 0.0,
        "dust_color": (0.39, 0.36, 0.29),  # dry field dust on upward armor faces
        "micro_grain_scale": 84.0,
        "micro_grain_aniso": 1.6,
        "bump_strength": 0.14,
        "roughness_variation": 0.11,
        "albedo_variation": 0.05,
        "coat_weight": 0.10,
        "coat_roughness": 0.34,
        "transmission": 0.0,
        "ior": 1.47,
        "edge_strength": 0.88,
        "cavity_strength": 0.84,
        "dust_up_strength": 0.42,
    },
    "pcb_soldermask": {
        "name": "pcb_soldermask",
        "label": "PCB Soldermask",
        "category": "electronics",
        "base_color": (0.035, 0.24, 0.11),
        "metallic": 0.04,
        "roughness": 0.26,
        "wear_color": (0.78, 0.52, 0.25),  # exposed copper traces on scratched edges
        "wear_metallic": 0.94,
        "wear_roughness": 0.24,
        "primer_color": (0.52, 0.56, 0.38),  # FR-4 fiberglass / nickel-barrier underlayer halo
        "primer_metallic": 0.14,
        "primer_roughness": 0.54,
        "primer_width": 0.08,
        "grime_color": (0.025, 0.075, 0.04),  # rosin flux residue in joints
        "grime_roughness": 0.58,
        "grime_metallic": 0.02,
        "dust_color": (0.24, 0.27, 0.24),
        "micro_grain_scale": 110.0,
        "micro_grain_aniso": 3.0,
        "bump_strength": 0.09,
        "roughness_variation": 0.07,
        "albedo_variation": 0.04,
        "coat_weight": 0.62,
        "coat_roughness": 0.12,
        "transmission": 0.0,
        "ior": 1.52,
        "edge_strength": 0.65,
        "cavity_strength": 0.72,
        "dust_up_strength": 0.22,
    },
    "optical_glass": {
        "name": "optical_glass",
        "label": "Optical Glass",
        "category": "glass",
        "base_color": (0.94, 0.98, 0.99),
        "metallic": 0.0,
        "roughness": 0.012,
        "wear_color": (0.95, 0.98, 0.99),  # subtle micro-edge specular glint only
        "wear_metallic": 0.0,
        "wear_roughness": 0.04,
        "grime_color": (0.24, 0.28, 0.30),  # faint bezel-edge tint, never frosted center
        "grime_roughness": 0.06,
        "grime_metallic": 0.0,
        "dust_color": (0.58, 0.62, 0.64),
        "micro_grain_scale": 180.0,
        "micro_grain_aniso": 1.0,
        "bump_strength": 0.004,
        "roughness_variation": 0.004,
        "albedo_variation": 0.008,
        "coat_weight": 1.0,
        "coat_roughness": 0.008,
        "transmission": 0.96,
        "ior": 1.52,
        "thin_film_thickness": 380.0,
        "thin_film_ior": 1.38,
        "glass_clean_aperture": True,
        "edge_strength": 0.20,
        "cavity_strength": 0.15,
        "dust_up_strength": 0.0,
    },
    "satin_chrome": {
        "name": "satin_chrome",
        "label": "Satin Chrome",
        "category": "metal",
        "base_color": (0.80, 0.81, 0.82),
        "metallic": 0.98,
        "roughness": 0.20,
        "wear_color": (0.92, 0.93, 0.94),  # burnished mirror-chrome chamfer catch
        "wear_metallic": 1.00,
        "wear_roughness": 0.09,
        "grime_color": (0.14, 0.145, 0.15),
        "grime_roughness": 0.58,
        "grime_metallic": 0.25,
        "dust_color": (0.48, 0.48, 0.47),
        "micro_grain_scale": 180.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "beadblast",
        "bump_strength": 0.03,
        "roughness_variation": 0.025,
        "albedo_variation": 0.015,
        "coat_weight": 0.15,
        "coat_roughness": 0.10,
        "transmission": 0.0,
        "ior": 1.45,
        "edge_strength": 0.55,
        "cavity_strength": 0.50,
        "dust_up_strength": 0.12,
    },
    "vulcanite_leatherette": {
        "name": "vulcanite_leatherette",
        "label": "Vulcanite Leatherette",
        "category": "organic",
        "base_color": (0.055, 0.057, 0.062),
        "metallic": 0.0,
        "roughness": 0.52,
        "wear_color": (0.11, 0.115, 0.12),  # lightly burnished high pebble crowns
        "wear_metallic": 0.0,
        "wear_roughness": 0.36,
        "grime_color": (0.025, 0.026, 0.028),
        "grime_roughness": 0.78,
        "grime_metallic": 0.0,
        "dust_color": (0.24, 0.24, 0.23),
        "micro_grain_scale": 140.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "voronoi_pebble",
        "bump_strength": 0.32,
        "roughness_variation": 0.08,
        "albedo_variation": 0.04,
        "coat_weight": 0.08,
        "coat_roughness": 0.34,
        "transmission": 0.0,
        "ior": 1.48,
        "edge_strength": 0.52,
        "cavity_strength": 0.72,
        "dust_up_strength": 0.18,
    },
    "matte_anodized_black": {
        "name": "matte_anodized_black",
        "label": "Matte Anodized Black",
        "category": "metal",
        "base_color": (0.045, 0.048, 0.054),
        "metallic": 0.86,
        "roughness": 0.32,
        "wear_color": (0.76, 0.78, 0.81),  # bright bare CNC aluminum micro-edge catch
        "wear_metallic": 0.99,
        "wear_roughness": 0.16,
        "grime_color": (0.02, 0.022, 0.025),
        "grime_roughness": 0.72,
        "grime_metallic": 0.10,
        "dust_color": (0.22, 0.22, 0.21),
        "micro_grain_scale": 165.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "beadblast",
        "bump_strength": 0.045,
        "roughness_variation": 0.035,
        "albedo_variation": 0.02,
        "coat_weight": 0.10,
        "coat_roughness": 0.24,
        "transmission": 0.0,
        "ior": 1.45,
        "edge_strength": 0.78,
        "cavity_strength": 0.62,
        "dust_up_strength": 0.14,
    },
    "baked_enamel_cream": {
        "name": "baked_enamel_cream",
        "label": "Baked Enamel Cream",
        "category": "coated_metal",
        "base_color": (0.86, 0.83, 0.75),
        "metallic": 0.0,
        "roughness": 0.28,
        "wear_color": (0.58, 0.56, 0.52),  # subtle exposed dial bezel rim substrate
        "wear_metallic": 0.75,
        "wear_roughness": 0.32,
        "grime_color": (0.26, 0.24, 0.20),
        "grime_roughness": 0.68,
        "grime_metallic": 0.0,
        "dust_color": (0.56, 0.54, 0.49),
        "micro_grain_scale": 130.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "beadblast",
        "bump_strength": 0.03,
        "roughness_variation": 0.03,
        "albedo_variation": 0.018,
        "coat_weight": 0.48,
        "coat_roughness": 0.12,
        "transmission": 0.0,
        "ior": 1.50,
        "edge_strength": 0.45,
        "cavity_strength": 0.52,
        "dust_up_strength": 0.16,
    },
    "ar_optical_glass": {
        "name": "ar_optical_glass",
        "label": "AR Optical Glass",
        "category": "glass",
        "base_color": (0.95, 0.985, 0.995),
        "metallic": 0.0,
        "roughness": 0.01,
        "wear_color": (0.95, 0.98, 0.99),
        "wear_metallic": 0.0,
        "wear_roughness": 0.035,
        "grime_color": (0.28, 0.32, 0.34),
        "grime_roughness": 0.05,
        "grime_metallic": 0.0,
        "dust_color": (0.58, 0.62, 0.64),
        "micro_grain_scale": 200.0,
        "micro_grain_aniso": 1.0,
        "bump_strength": 0.002,
        "roughness_variation": 0.002,
        "albedo_variation": 0.005,
        "coat_weight": 1.0,
        "coat_roughness": 0.008,
        "transmission": 0.98,
        "ior": 1.20,  # Low-IOR anti-reflective front Fresnel keeps watch dials dark & razor-contrast
        "thin_film_thickness": 380.0,
        "thin_film_ior": 1.38,
        "ar_shadow_bypass": True,
        "glass_clean_aperture": True,
        "edge_strength": 0.15,
        "cavity_strength": 0.10,
        "dust_up_strength": 0.0,
    },
    "honed_dark_basalt": {
        "name": "honed_dark_basalt",
        "label": "Honed Dark Basalt",
        "category": "stone",
        "base_color": (0.13, 0.135, 0.142),
        "metallic": 0.0,
        "roughness": 0.78,
        "wear_color": (0.23, 0.235, 0.24),  # abraded matte basalt arris
        "wear_metallic": 0.0,
        "wear_roughness": 0.66,
        "grime_color": (0.055, 0.058, 0.055),
        "grime_roughness": 0.92,
        "grime_metallic": 0.0,
        "dust_color": (0.30, 0.295, 0.28),
        "micro_grain_scale": 115.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "mineral_speckle",
        "bump_strength": 0.22,
        "roughness_variation": 0.08,
        "albedo_variation": 0.06,
        "coat_weight": 0.0,
        "coat_roughness": 0.50,
        "specular_ior_level": 0.24,
        "transmission": 0.0,
        "ior": 1.42,
        "edge_strength": 0.58,
        "cavity_strength": 0.78,
        "dust_up_strength": 0.28,
    },
    "weathered_oak": {
        "name": "weathered_oak",
        "label": "Weathered Oak",
        "category": "wood",
        "base_color": (0.36, 0.28, 0.20),
        "metallic": 0.0,
        "roughness": 0.68,
        "wear_color": (0.58, 0.55, 0.50),  # subtle silvered sun-weathered edge wear
        "wear_metallic": 0.0,
        "wear_roughness": 0.74,
        "grime_color": (0.11, 0.085, 0.06),  # dark crevice grime in joints & grain splits
        "grime_roughness": 0.88,
        "grime_metallic": 0.0,
        "dust_color": (0.44, 0.41, 0.36),
        "micro_grain_scale": 58.0,
        "micro_grain_aniso": 7.0,
        "grain_type": "wood",
        "brush_axis": "u",
        "bump_strength": 0.22,
        "roughness_variation": 0.11,
        "albedo_variation": 0.10,
        "coat_weight": 0.0,
        "coat_roughness": 0.45,
        "transmission": 0.0,
        "ior": 1.48,
        "edge_strength": 0.65,
        "cavity_strength": 0.82,
        "dust_up_strength": 0.34,
    },
    "carved_limestone": {
        "name": "carved_limestone",
        "label": "Carved Limestone",
        "category": "stone",
        "base_color": (0.64, 0.60, 0.52),
        "metallic": 0.0,
        "roughness": 0.78,
        "wear_color": (0.76, 0.73, 0.66),  # chalky abraded ashlar stone arris
        "wear_metallic": 0.0,
        "wear_roughness": 0.84,
        "grime_color": (0.20, 0.25, 0.14),  # subtle green-olive cavity moss/lichen patina
        "grime_roughness": 0.92,
        "grime_metallic": 0.0,
        "dust_color": (0.56, 0.53, 0.46),
        "micro_grain_scale": 92.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "stone",
        "bump_strength": 0.26,
        "roughness_variation": 0.09,
        "albedo_variation": 0.07,
        "coat_weight": 0.0,
        "coat_roughness": 0.55,
        "specular_ior_level": 0.26,
        "transmission": 0.0,
        "ior": 1.44,
        "edge_strength": 0.62,
        "cavity_strength": 0.84,
        "dust_up_strength": 0.36,
    },
    "glazed_ceramic": {
        "name": "glazed_ceramic",
        "label": "Glazed Ceramic",
        "category": "ceramic",
        "base_color": (0.79, 0.83, 0.78),  # kiln-glazed cream/celadon porcelain
        "metallic": 0.0,
        "roughness": 0.14,
        "primer_color": (0.74, 0.64, 0.54),  # unglazed stoneware slip rim halo
        "primer_metallic": 0.0,
        "primer_roughness": 0.62,
        "primer_width": 0.07,
        "wear_color": (0.56, 0.30, 0.19),  # matte terracotta clay chip underlayer
        "wear_metallic": 0.0,
        "wear_roughness": 0.80,
        "grime_color": (0.24, 0.22, 0.18),
        "grime_roughness": 0.74,
        "grime_metallic": 0.0,
        "dust_color": (0.58, 0.56, 0.50),
        "micro_grain_scale": 145.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "beadblast",
        "bump_strength": 0.06,
        "roughness_variation": 0.03,
        "albedo_variation": 0.025,
        "coat_weight": 0.85,
        "coat_roughness": 0.06,
        "transmission": 0.0,
        "ior": 1.52,
        "edge_strength": 0.72,
        "cavity_strength": 0.66,
        "dust_up_strength": 0.22,
    },
    "waxed_canvas": {
        "name": "waxed_canvas",
        "label": "Waxed Canvas",
        "category": "fabric",
        "base_color": (0.34, 0.31, 0.23),  # heavy woven field pack duck canvas
        "metallic": 0.0,
        "roughness": 0.82,
        "wear_color": (0.48, 0.44, 0.34),  # lighter wax-burnished creases & fold crowns
        "wear_metallic": 0.0,
        "wear_roughness": 0.64,
        "grime_color": (0.13, 0.12, 0.09),
        "grime_roughness": 0.92,
        "grime_metallic": 0.0,
        "dust_color": (0.46, 0.43, 0.36),
        "micro_grain_scale": 120.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "weave",
        "bump_strength": 0.26,
        "roughness_variation": 0.08,
        "albedo_variation": 0.06,
        "coat_weight": 0.0,
        "coat_roughness": 0.50,
        "specular_ior_level": 0.28,
        "transmission": 0.0,
        "ior": 1.46,
        "edge_strength": 0.66,
        "cavity_strength": 0.80,
        "dust_up_strength": 0.36,
    },
    "wrought_iron_rust": {
        "name": "wrought_iron_rust",
        "label": "Wrought Iron Rust",
        "category": "metal",
        "base_color": (0.14, 0.14, 0.15),  # dark forged/cast architectural wrought iron
        "metallic": 0.86,
        "roughness": 0.50,
        "wear_color": (0.54, 0.56, 0.59),  # burnished bare iron highlights on raised edges
        "wear_metallic": 0.96,
        "wear_roughness": 0.26,
        "grime_color": (0.36, 0.16, 0.07),  # muted rust-oxide crevice patina
        "grime_roughness": 0.90,
        "grime_metallic": 0.04,
        "dust_color": (0.32, 0.22, 0.15),
        "micro_grain_scale": 46.0,
        "micro_grain_aniso": 1.8,
        "grain_type": "hammered",
        "brush_axis": "u",
        "bump_strength": 0.26,
        "roughness_variation": 0.12,
        "albedo_variation": 0.06,
        "coat_weight": 0.0,
        "coat_roughness": 0.35,
        "transmission": 0.0,
        "ior": 1.45,
        "edge_strength": 0.78,
        "cavity_strength": 0.88,
        "dust_up_strength": 0.30,
    },
    "amber_apothecary_glass": {
        "name": "amber_apothecary_glass",
        "label": "Amber Apothecary Glass",
        "category": "glass",
        "base_color": (0.68, 0.34, 0.08),  # deep warm amber laboratory/apothecary glass
        "metallic": 0.0,
        "roughness": 0.02,
        "wear_color": (0.76, 0.44, 0.14),
        "wear_metallic": 0.0,
        "wear_roughness": 0.09,
        "grime_color": (0.26, 0.15, 0.06),
        "grime_roughness": 0.12,
        "grime_metallic": 0.0,
        "dust_color": (0.48, 0.38, 0.26),
        "micro_grain_scale": 160.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "beadblast",
        "bump_strength": 0.008,
        "roughness_variation": 0.006,
        "albedo_variation": 0.015,
        "coat_weight": 0.92,
        "coat_roughness": 0.015,
        "transmission": 0.90,
        "ior": 1.52,
        "glass_clean_aperture": True,
        "edge_strength": 0.25,
        "cavity_strength": 0.20,
        "dust_up_strength": 0.0,
    },
    "industrial_yellow_enamel": {
        "name": "industrial_yellow_enamel",
        "label": "Industrial Yellow Enamel",
        "category": "coated_metal",
        "base_color": (0.82, 0.60, 0.07),  # safety-yellow heavy machinery powder-coat enamel
        "metallic": 0.04,
        "roughness": 0.32,
        "primer_color": (0.46, 0.24, 0.16),  # tight oxide primer halo
        "primer_metallic": 0.06,
        "primer_roughness": 0.62,
        "primer_width": 0.07,
        "wear_color": (0.72, 0.74, 0.77),  # exposed steel edge chips
        "wear_metallic": 0.96,
        "wear_roughness": 0.22,
        "grime_color": (0.10, 0.09, 0.07),
        "grime_roughness": 0.84,
        "grime_metallic": 0.0,
        "dust_color": (0.48, 0.44, 0.36),
        "micro_grain_scale": 110.0,
        "micro_grain_aniso": 1.2,
        "grain_type": "beadblast",
        "bump_strength": 0.11,
        "roughness_variation": 0.07,
        "albedo_variation": 0.035,
        "coat_weight": 0.35,
        "coat_roughness": 0.16,
        "transmission": 0.0,
        "ior": 1.50,
        "edge_strength": 0.86,
        "cavity_strength": 0.82,
        "dust_up_strength": 0.38,
    },
    "polished_blade_steel": {
        "name": "polished_blade_steel",
        "label": "Polished Blade Steel",
        "category": "metal",
        "base_color": (0.76, 0.78, 0.81),  # satin-honed fullered weapon/tool steel
        "metallic": 0.98,
        "roughness": 0.16,
        "wear_color": (0.93, 0.94, 0.96),  # crisp specular honed bevel edge highlight
        "wear_metallic": 1.00,
        "wear_roughness": 0.07,
        "grime_color": (0.14, 0.145, 0.155),
        "grime_roughness": 0.66,
        "grime_metallic": 0.22,
        "dust_color": (0.44, 0.44, 0.43),
        "micro_grain_scale": 148.0,
        "micro_grain_aniso": 11.0,
        "grain_type": "brushed",
        "brush_axis": "u",
        "anisotropic": 0.55,
        "bump_strength": 0.06,
        "roughness_variation": 0.05,
        "albedo_variation": 0.025,
        "coat_weight": 0.08,
        "coat_roughness": 0.10,
        "transmission": 0.0,
        "ior": 1.45,
        "edge_strength": 0.78,
        "cavity_strength": 0.68,
        "dust_up_strength": 0.14,
    },
    "sand_cast_iron": {
        "name": "sand_cast_iron",
        "label": "Sand-Cast Iron",
        "category": "metal",
        "base_color": (0.115, 0.118, 0.125),  # matte pitted foundry iron
        "metallic": 0.82,
        "roughness": 0.72,
        "wear_color": (0.44, 0.46, 0.49),  # lightly burnished cast iron arris
        "wear_metallic": 0.94,
        "wear_roughness": 0.36,
        "grime_color": (0.036, 0.035, 0.033),  # foundry carbon scale & porous pit soot
        "grime_roughness": 0.92,
        "grime_metallic": 0.06,
        "dust_color": (0.26, 0.25, 0.23),
        "micro_grain_scale": 96.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "cast_iron",
        "bump_strength": 0.28,
        "roughness_variation": 0.09,
        "albedo_variation": 0.05,
        "coat_weight": 0.0,
        "coat_roughness": 0.45,
        "transmission": 0.0,
        "ior": 1.45,
        "edge_strength": 0.74,
        "cavity_strength": 0.86,
        "dust_up_strength": 0.30,
    },
    "urushi_lacquer_armor": {
        "name": "urushi_lacquer_armor",
        "label": "Urushi Lacquer Armor",
        "category": "coated_metal",
        "base_color": (0.048, 0.022, 0.020),  # deep dark oxblood-ebony urushi lacquer
        "metallic": 0.08,
        "roughness": 0.24,
        "primer_color": (0.34, 0.095, 0.048),  # sabi-urushi red-brown undercoat halo
        "primer_metallic": 0.05,
        "primer_roughness": 0.46,
        "primer_width": 0.07,
        "wear_color": (0.78, 0.59, 0.25),  # worn brass armor edge reveal
        "wear_metallic": 0.94,
        "wear_roughness": 0.26,
        "grime_color": (0.022, 0.018, 0.016),
        "grime_roughness": 0.74,
        "grime_metallic": 0.02,
        "dust_color": (0.26, 0.24, 0.21),
        "micro_grain_scale": 140.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "lacquer_flake",
        "bump_strength": 0.045,
        "roughness_variation": 0.045,
        "albedo_variation": 0.035,
        "coat_weight": 0.85,
        "coat_roughness": 0.12,
        "transmission": 0.0,
        "ior": 1.54,
        "edge_strength": 0.82,
        "cavity_strength": 0.74,
        "dust_up_strength": 0.20,
    },
    "flaky_pine_bark": {
        "name": "flaky_pine_bark",
        "label": "Flaky Pine Bark",
        "category": "wood",
        "base_color": (0.25, 0.165, 0.115),  # weathered reddish-umber pine bark plates
        "metallic": 0.0,
        "roughness": 0.84,
        "primer_color": (0.44, 0.24, 0.10),  # warm amber-cinnamon exfoliating inner bark
        "primer_metallic": 0.0,
        "primer_roughness": 0.78,
        "primer_width": 0.10,
        "wear_color": (0.46, 0.37, 0.29),  # dry sun-bleached bark plate ridges
        "wear_metallic": 0.0,
        "wear_roughness": 0.88,
        "grime_color": (0.24, 0.115, 0.048),  # deep warm amber inner bark crevices
        "grime_roughness": 0.94,
        "grime_metallic": 0.0,
        "dust_color": (0.30, 0.35, 0.19),  # olive lichen dust on upward bark ledges
        "micro_grain_scale": 68.0,
        "micro_grain_aniso": 4.0,
        "grain_type": "pine_bark",
        "brush_axis": "v",
        "bump_strength": 0.38,
        "roughness_variation": 0.10,
        "albedo_variation": 0.12,
        "coat_weight": 0.0,
        "coat_roughness": 0.55,
        "specular_ior_level": 0.24,
        "transmission": 0.0,
        "ior": 1.46,
        "edge_strength": 0.72,
        "cavity_strength": 0.88,
        "dust_up_strength": 0.48,
    },
    "chiseled_ashlar_stone": {
        "name": "chiseled_ashlar_stone",
        "label": "Chiseled Ashlar Stone",
        "category": "stone",
        "base_color": (0.59, 0.555, 0.485),  # dressed warm-neutral limestone ashlar
        "metallic": 0.0,
        "roughness": 0.80,
        "wear_color": (0.74, 0.71, 0.64),  # chipped chalky limestone arris
        "wear_metallic": 0.0,
        "wear_roughness": 0.86,
        "grime_color": (0.36, 0.34, 0.28),  # recessed lime mortar dust & weathered shadow
        "grime_roughness": 0.94,
        "grime_metallic": 0.0,
        "dust_color": (0.67, 0.64, 0.57),  # dry pale mortar dust on upper ledges
        "micro_grain_scale": 88.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "stone",
        "bump_strength": 0.30,
        "roughness_variation": 0.10,
        "albedo_variation": 0.08,
        "coat_weight": 0.0,
        "coat_roughness": 0.55,
        "specular_ior_level": 0.25,
        "transmission": 0.0,
        "ior": 1.44,
        "edge_strength": 0.66,
        "cavity_strength": 0.84,
        "dust_up_strength": 0.42,
    },
    "woven_silk_odoshi": {
        "name": "woven_silk_odoshi",
        "label": "Woven Silk Odoshi",
        "category": "fabric",
        "base_color": (0.13, 0.16, 0.30),  # deep indigo samurai kon-ito-odoshi silk cord
        "metallic": 0.02,
        "roughness": 0.44,
        "wear_color": (0.24, 0.28, 0.44),  # lightly burnished silk twill cord crowns
        "wear_metallic": 0.0,
        "wear_roughness": 0.56,
        "grime_color": (0.05, 0.06, 0.11),
        "grime_roughness": 0.82,
        "grime_metallic": 0.0,
        "dust_color": (0.30, 0.31, 0.34),
        "micro_grain_scale": 148.0,
        "micro_grain_aniso": 1.0,
        "grain_type": "silk_twill",
        "anisotropic": 0.38,
        "bump_strength": 0.24,
        "roughness_variation": 0.08,
        "albedo_variation": 0.05,
        "coat_weight": 0.14,
        "coat_roughness": 0.30,
        "specular_ior_level": 0.54,
        "transmission": 0.0,
        "ior": 1.54,
        "edge_strength": 0.62,
        "cavity_strength": 0.78,
        "dust_up_strength": 0.24,
    },
}

_PRESET_DEFAULTS: dict[str, Any] = {
    "name": "custom",
    "label": "Custom Smart Material",
    "category": "custom",
    "base_color": (0.5, 0.5, 0.5),
    "metallic": 0.0,
    "roughness": 0.5,
    "wear_color": (0.75, 0.75, 0.75),
    "wear_metallic": 0.9,
    "wear_roughness": 0.24,
    "primer_color": None,
    "primer_metallic": 0.06,
    "primer_roughness": 0.58,
    "primer_width": 0.08,
    "grime_color": (0.06, 0.06, 0.05),
    "grime_roughness": 0.82,
    "grime_metallic": 0.0,
    "dust_color": (0.35, 0.33, 0.29),
    "micro_grain_scale": 80.0,
    "micro_grain_aniso": 1.0,
    "grain_type": "auto",
    "brush_axis": "u",
    "anisotropic": 0.0,
    "bump_strength": 0.12,
    "roughness_variation": 0.08,
    "albedo_variation": 0.05,
    "coat_weight": 0.0,
    "coat_roughness": 0.25,
    "specular_ior_level": None,
    "transmission": 0.0,
    "ior": 1.45,
    "thin_film_thickness": 0.0,
    "thin_film_ior": 1.38,
    "ar_shadow_bypass": False,
    "glass_clean_aperture": False,
    "edge_strength": 0.75,
    "cavity_strength": 0.80,
    "dust_up_strength": 0.35,
}


def list_presets() -> list[str]:
    """Return the canonical ordered list of built-in smart PBR preset names."""
    return list(SMART_PRESETS.keys())


def get_preset(preset: str | dict[str, Any]) -> dict[str, Any]:
    """Resolve a preset name or custom parameter dict into a complete normalized preset dict."""
    if isinstance(preset, dict):
        base_name = preset.get("base_preset") or preset.get("preset")
        merged = dict(_PRESET_DEFAULTS)
        if base_name is not None:
            key = str(base_name).strip().lower()
            if key not in SMART_PRESETS:
                raise KeyError(f"Unknown smart PBR base preset {base_name!r}; valid: {list_presets()}")
            merged.update(SMART_PRESETS[key])
        merged.update(preset)
        return merged

    key = str(preset).strip().lower()
    if key not in SMART_PRESETS:
        raise KeyError(f"Unknown smart PBR preset {preset!r}; expected one of: {', '.join(list_presets())}")
    return dict(SMART_PRESETS[key])


# ---------------------------------------------------------------------------
# Fast Pure-NumPy Image I/O & Channel Normalization Helpers
# ---------------------------------------------------------------------------

def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _write_png_u8(path: str, img: np.ndarray) -> str:
    """Write a uint8 or float [0,1] (H,W), (H,W,3), or (H,W,4) array to PNG cleanly."""
    arr = np.asarray(img)
    if arr.dtype != np.uint8:
        f = arr.astype(np.float32)
        if f.size and float(np.nanmax(f)) <= 1.001:
            f = f * 255.0
        arr = np.clip(np.rint(f), 0, 255).astype(np.uint8)

    abs_path = os.path.abspath(path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)

    # Prefer PIL when installed for speed on large maps; fallback to zero-dep zlib PNG writer.
    try:
        from PIL import Image  # type: ignore  # noqa: PLC0415

        Image.fromarray(arr).save(abs_path, format="PNG")
        return abs_path
    except Exception:
        pass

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

    filtered = np.concatenate([np.zeros((h, 1), dtype=np.uint8), np.ascontiguousarray(raw_rows)], axis=1)
    compressed = zlib.compress(filtered.tobytes(), level=6)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", compressed) + _png_chunk(b"IEND", b"")
    with open(abs_path, "wb") as fh:
        fh.write(payload)
    return abs_path


def _read_image_array(src: Any) -> np.ndarray:
    """Accept an ndarray or image file path and return a numpy array."""
    if isinstance(src, np.ndarray):
        return src
    if isinstance(src, (str, os.PathLike)):
        path = os.fspath(src)
        try:
            from PIL import Image  # type: ignore  # noqa: PLC0415

            with Image.open(path) as im:
                return np.asarray(im)
        except Exception:
            pass
        if bpy is not None:
            img = bpy.data.images.load(os.path.abspath(path), check_existing=False)
            try:
                w, h = int(img.size[0]), int(img.size[1])
                ch = int(img.channels)
                buf = np.empty(w * h * ch, dtype=np.float32)
                img.pixels.foreach_get(buf)
                return buf.reshape(h, w, ch)[::-1].copy()
            finally:
                bpy.data.images.remove(img)
        raise RuntimeError(f"Cannot load image file without PIL or bpy: {path}")
    return np.asarray(src)


def _to_gray_f32(arr: Any, shape: tuple[int, int] | None = None, default: float = 0.5) -> np.ndarray:
    """Normalize a 2D/3D grayscale/RGB/RGBA array (or scalar/None) to float32 `(H, W)` in `[0, 1]`."""
    if arr is None:
        if shape is None:
            raise ValueError("Cannot infer shape when input channel is None")
        return np.full(shape, float(default), dtype=np.float32)
    if isinstance(arr, (int, float, np.number)) and not isinstance(arr, bool):
        if shape is None:
            raise ValueError("Cannot infer shape for scalar channel")
        return np.full(shape, float(arr), dtype=np.float32)

    a = _read_image_array(arr)
    if a.ndim == 3:
        a = a[..., 0] if a.shape[2] == 1 else (0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2])
    if a.ndim != 2:
        raise ValueError(f"Expected 2D or 3D channel array, got shape {a.shape}")
    if np.issubdtype(a.dtype, np.integer):
        f = a.astype(np.float32) / float(np.iinfo(a.dtype).max)
        np.clip(f, 0.0, 1.0, out=f)
    else:
        f = a if a.dtype == np.float32 else a.astype(np.float32)
        if f.size:
            fmin = float(f.min())
            fmax = float(f.max())
            if fmax > 1.001:
                f = f * np.float32(1.0 / 255.0)
                np.clip(f, 0.0, 1.0, out=f)
            elif fmin < 0.0 or fmax > 1.0:
                f = np.clip(f, 0.0, 1.0)
    if shape is not None and f.shape != shape:
        f = _resize_bilinear_2d(f, shape[0], shape[1])
    return np.ascontiguousarray(f, dtype=np.float32)


def _to_rgb_f32(arr: Any, shape: tuple[int, int] | None = None, default: tuple[float, float, float] = (0.5, 0.5, 1.0)) -> np.ndarray:
    """Normalize an RGB/RGBA image array (or path/None) to float32 `(H, W, 3)` in `[0, 1]`."""
    if arr is None:
        if shape is None:
            raise ValueError("Cannot infer shape when RGB channel is None")
        out = np.empty((shape[0], shape[1], 3), dtype=np.float32)
        out[..., 0] = default[0]
        out[..., 1] = default[1]
        out[..., 2] = default[2]
        return out

    a = _read_image_array(arr)
    if a.ndim == 2:
        a = np.stack([a, a, a], axis=-1)
    elif a.ndim == 3 and a.shape[2] >= 3:
        a = a[..., :3]
    else:
        raise ValueError(f"Expected RGB/RGBA array, got shape {a.shape}")

    if np.issubdtype(a.dtype, np.integer):
        f = a.astype(np.float32) / float(np.iinfo(a.dtype).max)
    else:
        f = a if a.dtype == np.float32 else a.astype(np.float32)
        if f.size and float(f.max()) > 1.001:
            f = f * np.float32(1.0 / 255.0)
    if shape is not None and f.shape[:2] != shape:
        f = np.stack([_resize_bilinear_2d(f[..., c], shape[0], shape[1]) for c in range(3)], axis=-1)
    return np.ascontiguousarray(f, dtype=np.float32)


def _resize_bilinear_2d(grid: np.ndarray, out_h: int, out_w: int, periodic: bool = False) -> np.ndarray:
    """Fast vectorized separable 2D bilinear upsampling/resizing (float32)."""
    gh, gw = grid.shape
    if gh == out_h and gw == out_w:
        return grid.astype(np.float32, copy=False)

    if periodic:
        y = np.linspace(0.0, float(gh), out_h, endpoint=False, dtype=np.float32)
        x = np.linspace(0.0, float(gw), out_w, endpoint=False, dtype=np.float32)
        y0 = np.floor(y).astype(np.int32) % gh
        x0 = np.floor(x).astype(np.int32) % gw
        y1 = (y0 + 1) % gh
        x1 = (x0 + 1) % gw
    else:
        y = np.linspace(0.0, max(0.0, float(gh - 1)), out_h, dtype=np.float32)
        x = np.linspace(0.0, max(0.0, float(gw - 1)), out_w, dtype=np.float32)
        y0 = np.floor(y).astype(np.int32)
        x0 = np.floor(x).astype(np.int32)
        y1 = np.minimum(y0 + 1, gh - 1)
        x1 = np.minimum(x0 + 1, gw - 1)

    wy = (y - np.floor(y)).astype(np.float32)
    wx = (x - np.floor(x)).astype(np.float32)
    # Hermite smoothstep for C1-smooth value noise without grid-axis Mach bands
    wy = wy * wy * (3.0 - 2.0 * wy)
    wx = wx * wx * (3.0 - 2.0 * wx)

    # Separable interpolation with in-place arithmetic to minimize memory bandwidth
    tmp = grid[:, x1].astype(np.float32, copy=True)
    tmp0 = grid[:, x0]
    tmp -= tmp0
    tmp *= wx[None, :]
    tmp += tmp0
    out = tmp[y1, :]
    out0 = tmp[y0, :]
    out -= out0
    out *= wy[:, None]
    out += out0
    return out


def _tileable_fbm_noise(
    shape: tuple[int, int],
    seed: int = 42,
    octaves: tuple[tuple[int, int, float], ...] = ((12, 12, 0.50), (36, 36, 0.32), (108, 108, 0.18)),
) -> np.ndarray:
    """Fast, strictly tileable multi-octave periodic value noise in `[0, 1]` (float32)."""
    h, w = int(shape[0]), int(shape[1])
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    acc = np.zeros((h, w), dtype=np.float32)
    wsum = 0.0
    for gy, gx, weight in octaves:
        gy_c = max(2, min(int(gy), max(2, h)))
        gx_c = max(2, min(int(gx), max(2, w)))
        grid = rng.random((gy_c, gx_c), dtype=np.float32)
        acc += float(weight) * _resize_bilinear_2d(grid, h, w, periodic=True)
        wsum += float(weight)
    if wsum > 0.0:
        acc /= np.float32(wsum)
    return np.clip(acc, 0.0, 1.0)


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    """Fast float32 Hermite smoothstep in `[0, 1]`."""
    span = max(float(edge1 - edge0), 1e-6)
    t = np.clip((x - np.float32(edge0)) / np.float32(span), 0.0, 1.0)
    return t * t * (np.float32(3.0) - np.float32(2.0) * t)


def _brushed_scratch_noise(
    shape: tuple[int, int],
    seed: int = 101,
    aniso: float = 8.0,
    base_freq: int = 24,
    axis: str = "u",
) -> np.ndarray:
    """Fast tileable directional micro-scratch / brushed-grain field in `[0, 1]` (float32).

    ``axis="u"`` stretches streaks horizontally along the U tangent direction;
    ``axis="v"`` stretches streaks vertically along the V tangent direction.
    """
    h, w = int(shape[0]), int(shape[1])
    rng = np.random.default_rng((int(seed) + 7919) & 0xFFFFFFFF)
    aniso_f = max(1.0, float(aniso))
    hi_1 = max(4, min(max(h, w), int(round(base_freq * min(aniso_f, 12.0)))))
    lo_1 = max(4, min(min(h, w), int(round(base_freq / max(1.0, math.sqrt(aniso_f))))))
    hi_2 = max(8, min(max(h, w), int(round(hi_1 * 2.2))))
    lo_2 = max(4, min(min(h, w), int(round(lo_1 * 1.8))))

    if str(axis).strip().lower() == "v":
        gy1, gx1 = min(h, lo_1), min(w, hi_1)
        gy2, gx2 = min(h, lo_2), min(w, hi_2)
    else:
        gy1, gx1 = min(h, hi_1), min(w, lo_1)
        gy2, gx2 = min(h, hi_2), min(w, lo_2)

    g1 = rng.random((max(2, gy1), max(2, gx1)), dtype=np.float32)
    g2 = rng.random((max(2, gy2), max(2, gx2)), dtype=np.float32)
    n1 = _resize_bilinear_2d(g1, h, w, periodic=True)
    n2 = _resize_bilinear_2d(g2, h, w, periodic=True)
    raw = np.float32(0.58) * n1 + np.float32(0.42) * n2
    return np.clip(raw, 0.0, 1.0)


def _leather_pebble_grain(shape: tuple[int, int], seed: int = 211, base_freq: int = 36) -> np.ndarray:
    """Fast pure-NumPy tileable leather pebble & pore-crease micro-grain in `[0, 1]`."""
    h, w = int(shape[0]), int(shape[1])
    rng = np.random.default_rng((int(seed) + 4127) & 0xFFFFFFFF)
    f_cell = max(8, min(min(h, w) // 2, int(round(base_freq * 1.6))))
    f_fine = max(16, min(min(h, w), int(round(base_freq * 3.0))))
    g1 = rng.random((f_cell, f_cell), dtype=np.float32)
    g2 = rng.random((f_cell, f_cell), dtype=np.float32)
    g3 = rng.random((f_fine, f_fine), dtype=np.float32)
    n1 = _resize_bilinear_2d(g1, h, w, periodic=True)
    n2 = _resize_bilinear_2d(g2, h, w, periodic=True)
    n3 = _resize_bilinear_2d(g3, h, w, periodic=True)
    # Intersecting ridged folds produce raised rounded pebbles separated by recessed pore creases
    r1 = np.abs(n1 * np.float32(2.0) - np.float32(1.0))
    r2 = np.abs(n2 * np.float32(2.0) - np.float32(1.0))
    pebbles = np.sqrt(np.clip(np.float32(0.5) * (r1 * r1 + r2 * r2), 0.0, 1.0))
    pores = np.float32(1.0) - np.abs(n3 * np.float32(2.0) - np.float32(1.0))
    return np.clip(np.float32(0.72) * pebbles + np.float32(0.28) * pores, 0.0, 1.0)


def _wood_cathedral_grain(
    shape: tuple[int, int],
    seed: int = 307,
    base_freq: int = 24,
    axis: str = "u",
) -> np.ndarray:
    """Fast pure-NumPy wood cathedral growth-ring + fine vessel-pore grain in `[0, 1]`."""
    h, w = int(shape[0]), int(shape[1])
    rng = np.random.default_rng((int(seed) + 6311) & 0xFFFFFFFF)
    v_lin = np.linspace(0.0, 1.0, h, endpoint=False, dtype=np.float32)[:, None]
    u_lin = np.linspace(0.0, 1.0, w, endpoint=False, dtype=np.float32)[None, :]
    across, along = (u_lin, v_lin) if str(axis).strip().lower() == "v" else (v_lin, u_lin)

    warp = _resize_bilinear_2d(rng.random((8, 6), dtype=np.float32), h, w, periodic=True)
    ring_phase = (across * np.float32(max(4.0, base_freq * 0.45))
                  + np.float32(1.65) * warp
                  + np.float32(0.35) * np.sin(np.float32(2.0 * math.pi) * along))
    rings = np.float32(0.5) + np.float32(0.5) * np.sin(np.float32(2.0 * math.pi) * ring_phase)
    rings = rings * np.float32(0.65) + (rings * rings) * np.float32(0.35)
    fibers = _brushed_scratch_noise(shape, seed=int(seed) + 19, aniso=9.0, base_freq=max(10, base_freq), axis=axis)
    return np.clip(np.float32(0.68) * rings + np.float32(0.32) * fibers, 0.0, 1.0)


def _hammered_peen_grain(
    shape: tuple[int, int],
    seed: int = 409,
    base_freq: int = 18,
    axis: str = "u",
) -> np.ndarray:
    """Fast pure-NumPy hammered peen dimple variation blended with subtle directional burnish."""
    h, w = int(shape[0]), int(shape[1])
    rng = np.random.default_rng((int(seed) + 8819) & 0xFFFFFFFF)
    f1 = max(6, min(min(h, w) // 2, int(round(base_freq * 0.9))))
    f2 = max(10, min(min(h, w) // 2, int(round(base_freq * 1.7))))
    n1 = _resize_bilinear_2d(rng.random((f1, f1), dtype=np.float32), h, w, periodic=True)
    n2 = _resize_bilinear_2d(rng.random((f2, f2), dtype=np.float32), h, w, periodic=True)
    dimples = np.float32(0.62) * (np.float32(1.0) - np.abs(n1 * np.float32(2.0) - np.float32(1.0))) + np.float32(0.38) * n2
    burnish = _brushed_scratch_noise(shape, seed=int(seed) + 37, aniso=3.5, base_freq=max(8, base_freq), axis=axis)
    return np.clip(np.float32(0.75) * dimples + np.float32(0.25) * burnish, 0.0, 1.0)


def _voronoi_f1_periodic(
    shape: tuple[int, int],
    cells: int = 36,
    seed: int = 42,
    jitter: float = 0.88,
) -> np.ndarray:
    """Fast vectorized tileable 2D cellular Voronoi F1 distance field in `[0, 1]` (float32)."""
    h, w = int(shape[0]), int(shape[1])
    # Evaluate on a capped working grid (<= 256px) with separable indexing for <10ms CPU speed at 1024px+
    wh = min(h, 256)
    ww = min(w, 256)
    c_y = max(4, min(max(4, wh // 2), int(cells)))
    c_x = max(4, min(max(4, ww // 2), int(cells)))
    rng = np.random.default_rng((int(seed) + 3571) & 0xFFFFFFFF)
    jit = float(np.clip(jitter, 0.0, 1.0))
    off_y = np.float32(0.5 - 0.5 * jit) + np.float32(jit) * rng.random((c_y, c_x), dtype=np.float32)
    off_x = np.float32(0.5 - 0.5 * jit) + np.float32(jit) * rng.random((c_y, c_x), dtype=np.float32)

    y = np.linspace(0.0, float(c_y), wh, endpoint=False, dtype=np.float32)
    x = np.linspace(0.0, float(c_x), ww, endpoint=False, dtype=np.float32)
    iy = np.floor(y).astype(np.int32)
    ix = np.floor(x).astype(np.int32)
    fy = (y - iy).astype(np.float32)[:, None]
    fx = (x - ix).astype(np.float32)[None, :]

    min_d2 = np.full((wh, ww), np.float32(4.0), dtype=np.float32)
    for dy in (-1, 0, 1):
        ny = (iy + dy) % c_y
        oy_rows = off_y[ny]
        ox_rows = off_x[ny]
        for dx in (-1, 0, 1):
            nx = (ix + dx) % c_x
            py = oy_rows[:, nx] + (np.float32(dy) - fy)
            px = ox_rows[:, nx] + (np.float32(dx) - fx)
            d2 = px * px + py * py
            np.minimum(min_d2, d2, out=min_d2)

    np.sqrt(min_d2, out=min_d2)
    min_d2 *= np.float32(1.15)
    np.clip(min_d2, 0.0, 1.0, out=min_d2)
    if wh != h or ww != w:
        return _resize_bilinear_2d(min_d2, h, w, periodic=True)
    return min_d2


def _voronoi_pebble_grain(shape: tuple[int, int], seed: int = 211, base_freq: int = 44) -> np.ndarray:
    """Crisp 1:1 Voronoi pebbled vulcanite leatherette micro-grain in `[0, 1]`."""
    h, w = int(shape[0]), int(shape[1])
    cells = max(12, min(max(12, min(h, w) // 3), int(round(base_freq * 1.15))))
    f1 = _voronoi_f1_periodic(shape, cells=cells, seed=seed, jitter=0.86)
    pebbles = np.float32(1.0) - _smoothstep(0.08, 0.76, f1)
    fine = _tileable_fbm_noise(shape, seed=int(seed) + 73, octaves=((cells * 2, cells * 2, 1.0),))
    return np.clip(np.float32(0.84) * pebbles + np.float32(0.16) * fine, 0.0, 1.0)


def _beadblast_grain(shape: tuple[int, int], seed: int = 611, base_freq: int = 64) -> np.ndarray:
    """Ultra-fine uniform isotropic CNC bead-blast micro-grain with zero low-frequency blotches."""
    h, w = int(shape[0]), int(shape[1])
    f1 = max(24, min(h, int(round(base_freq * 1.6))))
    f2 = max(48, min(h, int(round(base_freq * 3.0))))
    return _tileable_fbm_noise(
        shape,
        seed=int(seed) + 611,
        octaves=((f1, f1, 0.45), (f2, f2, 0.55)),
    )


def _mineral_speckle_grain(shape: tuple[int, int], seed: int = 719, base_freq: int = 40) -> np.ndarray:
    """Matte volcanic basalt mineral micro-speckle & fine stone grain in `[0, 1]`."""
    h, w = int(shape[0]), int(shape[1])
    cells = max(16, min(max(16, min(h, w) // 3), int(round(base_freq * 1.3))))
    f1 = _voronoi_f1_periodic(shape, cells=cells, seed=seed + 31, jitter=0.95)
    speckle = _smoothstep(0.55, 0.85, np.float32(1.0) - f1)
    stone = _tileable_fbm_noise(
        shape,
        seed=int(seed) + 719,
        octaves=((max(12, base_freq), max(12, base_freq), 0.48), (max(28, base_freq * 2), max(28, base_freq * 2), 0.52)),
    )
    return np.clip(np.float32(0.74) * stone + np.float32(0.26) * speckle, 0.0, 1.0)


def _woven_fabric_grain(shape: tuple[int, int], seed: int = 821, base_freq: int = 48) -> np.ndarray:
    """Fast pure-NumPy crisp woven canvas cross-hatch (warp/weft over-under + yarn slub) in `[0, 1]`."""
    h, w = int(shape[0]), int(shape[1])
    threads = max(16, min(max(16, min(h, w) // 4), int(round(base_freq * 1.35))))
    u_lin = np.linspace(0.0, float(threads), w, endpoint=False, dtype=np.float32)
    v_lin = np.linspace(0.0, float(threads), h, endpoint=False, dtype=np.float32)

    warp_prof = np.abs(np.sin(u_lin * np.float32(math.pi)))[None, :]
    weft_prof = np.abs(np.sin(v_lin * np.float32(math.pi)))[:, None]
    parity = (((np.floor(u_lin).astype(np.int32)[None, :] + np.floor(v_lin).astype(np.int32)[:, None]) & 1) == 0)

    warp_crown = warp_prof * (np.float32(0.56) + np.float32(0.44) * weft_prof)
    weft_crown = weft_prof * (np.float32(0.56) + np.float32(0.44) * warp_prof)
    weave = np.where(parity, warp_crown, weft_crown).astype(np.float32, copy=False)

    f_lo = max(6, min(min(h, w) // 4, threads // 4))
    f_hi = max(12, min(min(h, w) // 2, threads // 2))
    slub = _tileable_fbm_noise(shape, seed=int(seed) + 821, octaves=((f_lo, f_lo, 0.55), (f_hi, f_hi, 0.45)))
    return np.clip(np.float32(0.78) * weave + np.float32(0.22) * slub, 0.0, 1.0)


def _sample_periodic_bilinear(grid: np.ndarray, u_01: np.ndarray, v_01: np.ndarray) -> np.ndarray:
    """Fast vectorized periodic Hermite-bilinear lookup of float32 `(gh, gw)` grid at `[0, 1)` coords."""
    gh, gw = grid.shape
    x = np.mod(u_01 * np.float32(gw), np.float32(gw))
    y = np.mod(v_01 * np.float32(gh), np.float32(gh))
    x0 = np.floor(x).astype(np.int32) % gw
    y0 = np.floor(y).astype(np.int32) % gh
    x1 = (x0 + 1) % gw
    y1 = (y0 + 1) % gh
    wx = (x - np.floor(x)).astype(np.float32)
    wy = (y - np.floor(y)).astype(np.float32)
    wx = wx * wx * (np.float32(3.0) - np.float32(2.0) * wx)
    wy = wy * wy * (np.float32(3.0) - np.float32(2.0) * wy)

    c00 = grid[y0, x0]
    c10 = grid[y0, x1]
    c01 = grid[y1, x0]
    c11 = grid[y1, x1]
    top = c00 + (c10 - c00) * wx
    bot = c01 + (c11 - c01) * wx
    return top + (bot - top) * wy


def _stone_mineral_grain(shape: tuple[int, int], seed: int = 911, base_freq: int = 40) -> np.ndarray:
    """Domain-warped chiseled architectural limestone grain with chisel marks & Voronoi micro-pitting in `[0, 1]`.

    Applies 2D low-frequency tileable domain warping (`warp_x`, `warp_y`) before sedimentary
    bedding evaluation to eliminate uniform horizontal ashlar stripes, blends angled hand-dressed
    masonry chisel tool marks, and layers Voronoi micro-pitting & chipped arris relief.
    """
    h, w = int(shape[0]), int(shape[1])
    s = int(seed)
    rng = np.random.default_rng((s + 911) & 0xFFFFFFFF)

    # Evaluate warped low/mid-frequency strata, chisel marks & Voronoi relief on <=256px grid, then upsample once!
    wh = min(h, 256)
    ww = min(w, 256)

    # 1. Low-frequency tileable 2D domain warp (breaks uniform horizontal ashlar striping completely)
    warp_x = _tileable_fbm_noise((wh, ww), seed=s + 17, octaves=((3, 3, 0.58), (8, 8, 0.42)))
    warp_y = _tileable_fbm_noise((wh, ww), seed=s + 53, octaves=((3, 3, 0.58), (8, 8, 0.42)))

    u_lin = np.linspace(0.0, 1.0, ww, endpoint=False, dtype=np.float32)[None, :]
    v_lin = np.linspace(0.0, 1.0, wh, endpoint=False, dtype=np.float32)[:, None]
    u_w = np.mod(u_lin + np.float32(0.28) * (warp_x - np.float32(0.5)), np.float32(1.0))
    v_w = np.mod(v_lin + np.float32(0.32) * (warp_y - np.float32(0.5)), np.float32(1.0))

    f_bed_y = max(6, min(wh // 2, int(round(base_freq * 0.40))))
    f_bed_x = max(5, min(ww // 2, int(round(base_freq * 0.32))))
    f_mid = max(12, min(min(wh, ww) // 2, int(round(base_freq * 0.85))))
    g_bed = rng.random((f_bed_y, f_bed_x), dtype=np.float32)
    g_mid = rng.random((f_mid, f_mid), dtype=np.float32)
    bed_lo = _sample_periodic_bilinear(g_bed, u_w, v_w)
    bed_mid = _sample_periodic_bilinear(g_mid, u_w, v_w)
    warped_strata = np.float32(0.54) * bed_lo + np.float32(0.46) * bed_mid

    # 2. Directional masonry chisel tool marks (periodic integer-winding diagonal lattice, ~26.6 deg dressed strikes)
    diag_u = np.mod(u_lin * np.float32(2.0) + v_lin * np.float32(1.0) + np.float32(0.09) * (warp_x - np.float32(0.5)), np.float32(1.0))
    diag_v = np.mod(v_lin * np.float32(2.0) - u_lin * np.float32(1.0) + np.float32(0.09) * (warp_y - np.float32(0.5)), np.float32(1.0))
    ch_across = max(16, min(wh // 2, int(round(base_freq * 0.95))))
    ch_along = max(5, min(ww // 4, int(round(base_freq * 0.24))))
    ch_raw = _sample_periodic_bilinear(rng.random((ch_across, ch_along), dtype=np.float32), diag_u, diag_v)
    chisel_ridge = np.float32(1.0) - np.abs(ch_raw * np.float32(2.0) - np.float32(1.0))
    chisel_patch = _smoothstep(0.28, 0.72, np.float32(0.5) * (warp_x + warp_y))
    chisel_marks = np.float32(0.5) + (chisel_ridge - np.float32(0.5)) * (np.float32(0.35) + np.float32(0.65) * chisel_patch)

    # 3. Voronoi micro-pitting, calcite flecks, and chipped arris cleavage relief (evaluated at working res)
    cells_pit = max(16, min(max(16, min(wh, ww) // 3), int(round(base_freq * 1.25))))
    f1_pit = _voronoi_f1_periodic((wh, ww), cells=cells_pit, seed=s + 59, jitter=0.94)
    micro_pits = _smoothstep(0.30, 0.05, f1_pit)
    flecks = _smoothstep(0.52, 0.88, np.float32(1.0) - f1_pit)

    cells_chip = max(8, min(max(8, min(wh, ww) // 6), int(round(base_freq * 0.42))))
    f1_chip = _voronoi_f1_periodic((wh, ww), cells=cells_chip, seed=s + 131, jitter=0.92)
    chipped_arris = _smoothstep(0.66, 0.95, f1_chip)

    macro_stone = (
        np.float32(0.54) * (np.float32(0.68) * warped_strata + np.float32(0.32) * chisel_marks)
        + np.float32(0.16) * flecks
        - np.float32(0.16) * micro_pits
        - np.float32(0.08) * chipped_arris
        + np.float32(0.08)
    )
    if wh != h or ww != w:
        macro_stone = _resize_bilinear_2d(macro_stone, h, w, periodic=True)

    # 4. Native-resolution fine mineral crystal micro-grain
    f_fine = max(24, min(min(h, w), base_freq * 2))
    fine_mineral = _tileable_fbm_noise(shape, seed=s + 977, octaves=((f_fine, f_fine, 1.0),))

    out = macro_stone + np.float32(0.24) * fine_mineral
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def _cast_iron_grain(shape: tuple[int, int], seed: int = 1013, base_freq: int = 44) -> np.ndarray:
    """Matte pitted orange-peel foundry sand-cast iron grain with porous micro-cavities in `[0, 1]`."""
    h, w = int(shape[0]), int(shape[1])
    s = int(seed)
    wh, ww = min(h, 256), min(w, 256)
    f_peel = max(10, min(min(wh, ww) // 4, int(round(base_freq * 0.55))))
    f_sand = max(24, min(min(wh, ww) // 2, int(round(base_freq * 1.6))))
    peel = _tileable_fbm_noise((wh, ww), seed=s + 1013, octaves=((f_peel, f_peel, 0.45), (f_sand, f_sand, 0.55)))
    cells = max(20, min(max(20, min(wh, ww) // 3), int(round(base_freq * 1.45))))
    f1 = _voronoi_f1_periodic((wh, ww), cells=cells, seed=s + 71, jitter=0.95)
    pores = _smoothstep(0.32, 0.05, f1)
    macro = np.float32(0.84) * peel - np.float32(0.28) * pores + np.float32(0.12)
    if wh != h or ww != w:
        macro = _resize_bilinear_2d(macro, h, w, periodic=True)
    f_micro = max(48, min(min(h, w), int(round(base_freq * 2.8))))
    micro = _tileable_fbm_noise(shape, seed=s + 1031, octaves=((f_micro, f_micro, 1.0),))
    return np.clip(np.float32(0.78) * macro + np.float32(0.22) * micro, 0.0, 1.0).astype(np.float32, copy=False)


def _lacquer_flake_grain(shape: tuple[int, int], seed: int = 1129, base_freq: int = 56) -> np.ndarray:
    """Hand-rubbed semi-gloss urushi lacquer flow with subtle metallic micro-flake speckle in `[0, 1]`."""
    h, w = int(shape[0]), int(shape[1])
    s = int(seed)
    wh, ww = min(h, 256), min(w, 256)
    f_flow = max(6, min(min(wh, ww) // 6, int(round(base_freq * 0.25))))
    f_fine = max(24, min(min(wh, ww) // 2, int(round(base_freq * 1.2))))
    flow = _tileable_fbm_noise((wh, ww), seed=s + 1129, octaves=((f_flow, f_flow, 0.65), (f_fine, f_fine, 0.35)))
    cells = max(24, min(max(24, min(wh, ww) // 2), int(round(base_freq * 1.35))))
    f1 = _voronoi_f1_periodic((wh, ww), cells=cells, seed=s + 193, jitter=0.96)
    flakes = _smoothstep(0.22, 0.04, f1)
    out = np.clip(np.float32(0.76) * flow + np.float32(0.28) * flakes, 0.0, 1.0)
    if wh != h or ww != w:
        out = _resize_bilinear_2d(out, h, w, periodic=True)
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def _pine_bark_grain(
    shape: tuple[int, int],
    seed: int = 1237,
    base_freq: int = 32,
    axis: str = "v",
) -> np.ndarray:
    """Deep vertical fissured exfoliating pine bark plates with scaly horizontal fracture steps in `[0, 1]`."""
    h, w = int(shape[0]), int(shape[1])
    s = int(seed)
    rng = np.random.default_rng((s + 1237) & 0xFFFFFFFF)
    wh = min(h, 256)
    ww = min(w, 256)

    warp_x = _tileable_fbm_noise((wh, ww), seed=s + 29, octaves=((4, 4, 0.60), (10, 10, 0.40)))
    warp_y = _tileable_fbm_noise((wh, ww), seed=s + 83, octaves=((4, 4, 0.60), (10, 10, 0.40)))
    u_lin = np.linspace(0.0, 1.0, ww, endpoint=False, dtype=np.float32)[None, :]
    v_lin = np.linspace(0.0, 1.0, wh, endpoint=False, dtype=np.float32)[:, None]

    is_vert = str(axis).strip().lower() != "u"
    u_w = np.mod(u_lin + np.float32(0.14) * (warp_x - np.float32(0.5)), np.float32(1.0))
    v_w = np.mod(v_lin + np.float32(0.12) * (warp_y - np.float32(0.5)), np.float32(1.0))

    # Deep elongated bark ridges & fissures along trunk axis
    f_across = max(14, min(min(wh, ww) // 2, int(round(base_freq * 1.15))))
    f_along = max(4, min(min(wh, ww) // 4, int(round(base_freq * 0.28))))
    gy, gx = (f_along, f_across) if is_vert else (f_across, f_along)
    ridge_raw = _sample_periodic_bilinear(rng.random((gy, gx), dtype=np.float32), u_w, v_w)
    # Sharp V-fissures separating broad exfoliating bark plates
    fissure = np.abs(ridge_raw * np.float32(2.0) - np.float32(1.0))
    plates = _smoothstep(0.10, 0.58, fissure)

    # Secondary flaky bark plate overlap steps
    gy2, gx2 = (max(8, f_along * 2), max(12, f_across // 2)) if is_vert else (max(12, f_across // 2), max(8, f_along * 2))
    flake_raw = _sample_periodic_bilinear(rng.random((gy2, gx2), dtype=np.float32), u_w, v_w)
    flakes = _smoothstep(0.25, 0.78, flake_raw)

    bark_base = np.float32(0.68) * plates + np.float32(0.32) * flakes
    # Fine fibrous wood/bark texture blended at working resolution -> single fast upsample
    fibers = _brushed_scratch_noise((wh, ww), seed=s + 43, aniso=5.0, base_freq=max(12, base_freq), axis="v" if is_vert else "u")
    out = np.clip(np.float32(0.76) * bark_base + np.float32(0.24) * fibers, 0.0, 1.0)
    if wh != h or ww != w:
        out = _resize_bilinear_2d(out, h, w, periodic=True)
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def _silk_twill_grain(shape: tuple[int, int], seed: int = 1361, base_freq: int = 64) -> np.ndarray:
    """High-frequency diagonal 2/2 silk twill braided cord texture for samurai odoshi armor lacing in `[0, 1]`."""
    h, w = int(shape[0]), int(shape[1])
    s = int(seed)
    cords = max(24, min(max(24, min(h, w) // 3), int(round(base_freq * 1.4))))
    u_lin = np.linspace(0.0, float(cords), w, endpoint=False, dtype=np.float32)[None, :]
    v_lin = np.linspace(0.0, float(cords), h, endpoint=False, dtype=np.float32)[:, None]

    # Sharp 2/2 diagonal twill ribs (45-deg braided silk ridges) + fine counter-thread interlace
    diag_main = np.float32(0.5) + np.float32(0.5) * np.sin((u_lin + v_lin) * np.float32(2.0 * math.pi))
    diag_cross = np.float32(0.5) + np.float32(0.5) * np.sin((u_lin - v_lin) * np.float32(math.pi))
    strand_rib = np.abs(np.sin(u_lin * np.float32(math.pi))) * np.float32(0.55) + np.abs(np.sin(v_lin * np.float32(math.pi))) * np.float32(0.45)

    twill = (
        np.float32(0.52) * (diag_main * (np.float32(0.65) + np.float32(0.35) * diag_cross))
        + np.float32(0.34) * strand_rib
    )
    f_lo = max(6, min(min(h, w) // 6, cords // 4))
    sheen = _tileable_fbm_noise(shape, seed=s + 1361, octaves=((f_lo, f_lo, 0.60), (f_lo * 2, f_lo * 2, 0.40)))
    return np.clip(twill + np.float32(0.18) * sheen, 0.0, 1.0).astype(np.float32, copy=False)


def _synthesize_micro_grain(shape: tuple[int, int], cfg: dict[str, Any], seed: int) -> np.ndarray:
    """Dispatch material-specific micro-surface grain (brushed, Voronoi pebble, beadblast, mineral, stone, cast_iron, lacquer_flake, pine_bark, silk_twill, weave, leather, wood, hammered)."""
    h, w = shape
    aniso = float(cfg.get("micro_grain_aniso", 1.0))
    scale = float(cfg.get("micro_grain_scale", 80.0))
    base_freq = max(6, min(min(h, w) // 4, int(round(scale * 0.45))))
    gtype = str(cfg.get("grain_type", "auto")).strip().lower()
    axis = str(cfg.get("brush_axis", "u")).strip().lower()

    if gtype == "voronoi_pebble":
        return _voronoi_pebble_grain(shape, seed=int(seed) + 509, base_freq=base_freq)
    if gtype == "beadblast":
        return _beadblast_grain(shape, seed=int(seed) + 509, base_freq=base_freq)
    if gtype == "mineral_speckle":
        return _mineral_speckle_grain(shape, seed=int(seed) + 509, base_freq=base_freq)
    if gtype == "stone":
        return _stone_mineral_grain(shape, seed=int(seed) + 509, base_freq=base_freq)
    if gtype == "cast_iron":
        return _cast_iron_grain(shape, seed=int(seed) + 509, base_freq=base_freq)
    if gtype == "lacquer_flake":
        return _lacquer_flake_grain(shape, seed=int(seed) + 509, base_freq=base_freq)
    if gtype == "pine_bark":
        return _pine_bark_grain(shape, seed=int(seed) + 509, base_freq=base_freq, axis=axis)
    if gtype == "silk_twill":
        return _silk_twill_grain(shape, seed=int(seed) + 509, base_freq=base_freq)
    if gtype == "weave":
        return _woven_fabric_grain(shape, seed=int(seed) + 509, base_freq=base_freq)
    if gtype == "leather":
        return _leather_pebble_grain(shape, seed=int(seed) + 509, base_freq=base_freq)
    if gtype == "wood":
        return _wood_cathedral_grain(shape, seed=int(seed) + 509, base_freq=base_freq, axis=axis)
    if gtype == "hammered":
        return _hammered_peen_grain(shape, seed=int(seed) + 509, base_freq=base_freq, axis=axis)
    if gtype == "brushed" or (gtype == "auto" and aniso > 1.8):
        return _brushed_scratch_noise(shape, seed=int(seed) + 509, aniso=max(2.0, aniso), base_freq=base_freq, axis=axis)

    f1 = max(6, min(h, base_freq // 2))
    f2 = max(12, min(h, base_freq))
    f3 = max(24, min(h, base_freq * 2))
    return _tileable_fbm_noise(
        shape,
        seed=int(seed) + 509,
        octaves=((f1, f1, 0.45), (f2, f2, 0.35), (f3, f3, 0.20)),
    )


def compute_three_layer_wear_masks(
    wear_mask: np.ndarray,
    primer_width: float = 0.08,
    bare_threshold: float = 0.42,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Split a `[0, 1]` wear mask into physical 3-layer paint-wear weights.

    Returns ``(topcoat_mask, primer_mask, bare_mask)`` as float32 arrays in `[0, 1]`
    that partition every pixel (`topcoat + primer + bare == 1.0`):
      1. ``topcoat_mask``: intact outer paint / coating
      2. ``primer_mask``: crisp narrow primer undercoat halo along the chipped boundary
      3. ``bare_mask``: inner exposed bare metallic substrate
    """
    w = _to_gray_f32(wear_mask)
    pw = float(np.clip(primer_width, 0.03, 0.50))
    bt = float(np.clip(bare_threshold, 0.20, 0.78))
    primer_lo = max(0.04, bt - pw)

    # Scale smoothstep edge widths proportionally when primer_width is narrow (e.g. 0.08)
    # while keeping exact legacy widths for wide caller-specified primer_width (>= 0.20).
    bare_half_lo = min(0.08, max(0.02, pw * 0.45))
    bare_half_hi = min(0.14, max(0.04, pw * 0.75))
    pri_half_lo = min(0.05, max(0.015, pw * 0.35))
    pri_half_hi = min(0.09, max(0.025, pw * 0.50))

    bare_mask = _smoothstep(bt - bare_half_lo, bt + bare_half_hi, w)
    primer_outer = _smoothstep(primer_lo - pri_half_lo, primer_lo + pri_half_hi, w)
    primer_mask = np.clip(primer_outer * (np.float32(1.0) - bare_mask), 0.0, 1.0)
    topcoat_mask = np.clip(np.float32(1.0) - primer_mask - bare_mask, 0.0, 1.0)
    return topcoat_mask.astype(np.float32, copy=False), primer_mask.astype(np.float32, copy=False), bare_mask.astype(np.float32, copy=False)


# ---------------------------------------------------------------------------
# Pure-NumPy Smart Mask Synthesis
# ---------------------------------------------------------------------------

def compute_wear_mask(
    curvature: np.ndarray,
    ao: np.ndarray | None = None,
    noise_seed: int = 42,
    edge_strength: float = 0.75,
    wear_amount: float = 0.30,
) -> np.ndarray:
    """Compute a `[0, 1]` float32 convex-edge chipping & directional micro-scratch wear mask.

    Drives wear strictly from sharp convex curvature (`> 0.53`), modulated by crisp
    high-frequency Voronoi + fine-noise thresholded micro-flake chipping and sparse
    micro-scratches, and attenuated inside deeply occluded cavities when `ao` is provided.
    """
    curv = _to_gray_f32(curvature)
    shape = curv.shape
    w_amt = float(np.clip(wear_amount, 0.0, 1.5))
    e_str = float(np.clip(edge_strength, 0.0, 2.0))
    if w_amt <= 1e-6:
        return np.zeros(shape, dtype=np.float32)

    # Sharp convex edge response: flat surfaces sit at ~0.50 -> 0.0; crisp ridges/bevels > 0.53.
    convex = np.clip((curv - np.float32(0.53)) * np.float32(4.4), 0.0, 1.0)
    convex_shaped = np.float32(0.5) * (convex + np.sqrt(convex))

    # Crisp high-frequency Voronoi + fine-noise thresholded chipping (micro-flaked, zero blurry clouds)
    vor_cells = max(12, min(72, min(shape) // 6))
    vor_chip = _voronoi_f1_periodic(shape, cells=vor_cells, seed=noise_seed + 19, jitter=0.92)
    fine_chip = _tileable_fbm_noise(
        shape,
        seed=noise_seed,
        octaves=((28, 28, 0.55), (84, 84, 0.45)),
    )
    chip_field = np.float32(0.62) * (np.float32(1.0) - vor_chip) + np.float32(0.38) * fine_chip
    chip_mod = _smoothstep(0.34, 0.48, chip_field)

    # Brushed directional micro-scratches (sparse crisp streaks concentrated on exposed convex edges)
    scratch_raw = _brushed_scratch_noise(shape, seed=noise_seed + 313, aniso=7.5, base_freq=24)
    scratches = np.clip((scratch_raw - np.float32(0.70)) * np.float32(4.0), 0.0, 1.0)

    # Edge chipping concentrates tightly on sharp convex edges; flat regions stay crisp & clean (< 5% wear)
    edge_wear = convex_shaped * np.float32(e_str) * (np.float32(0.28) + np.float32(0.92) * chip_mod)
    scratch_wear = scratches * (np.float32(0.02) + np.float32(0.42) * convex_shaped)

    mask = (edge_wear * np.float32(0.85 + 0.70 * w_amt) + scratch_wear * np.float32(w_amt))
    mask = mask * np.float32(min(1.0, w_amt * 1.35))

    if ao is not None:
        ao_f = _to_gray_f32(ao, shape=shape)
        # Deep cavities are shielded from mechanical abrasion/edge-rubbing
        ao_shield = np.clip((ao_f - np.float32(0.12)) * np.float32(1.35), 0.15, 1.0)
        mask *= ao_shield

    return np.clip(mask, 0.0, 1.0).astype(np.float32, copy=False)


def compute_grime_mask(
    ao: np.ndarray,
    bent_normal: np.ndarray | None = None,
    cavity_strength: float = 0.8,
    dust_up_strength: float = 0.35,
    noise_seed: int = 137,
) -> np.ndarray:
    """Compute a `[0, 1]` float32 concave cavity grime/oil & upward-facing dust mask.

    Combines concave ambient-occlusion crevices (`1 - ao`) with optional upward-facing
    surface dust accumulation from `bent_normal[..., 2]` (or `normal[..., 2]`),
    broken up by organic tileable blotch variation.
    """
    ao_f = _to_gray_f32(ao)
    shape = ao_f.shape
    c_str = float(np.clip(cavity_strength, 0.0, 2.0))
    d_str = float(np.clip(dust_up_strength, 0.0, 2.0))

    # Concave cavity occlusion: open areas (ao ~ 1.0) -> 0, tight crevices (ao -> 0) -> 1
    inv_ao = np.clip(np.float32(1.0) - ao_f, 0.0, 1.0)
    cavity = inv_ao * np.sqrt(inv_ao + np.float32(1e-8))

    # Organic blotch breakup so grime looks accumulated rather than uniform
    blotch = _tileable_fbm_noise(
        shape,
        seed=noise_seed,
        octaves=((10, 10, 0.58), (36, 36, 0.42)),
    )
    cavity_term = cavity * np.float32(c_str) * (np.float32(0.68) + np.float32(0.55) * blotch)

    dust_term = np.float32(0.0)
    if bent_normal is not None and d_str > 1e-6:
        bn = _to_rgb_f32(bent_normal, shape=shape)
        bn_z = bn[..., 2]
        # Handle both signed [-1, 1] and standard [0, 1]-encoded normal maps seamlessly
        if bn.size and float(bn_z.min()) < -0.05:
            up_z = np.clip(bn_z, 0.0, 1.0)
        else:
            up_z = np.clip((bn_z - np.float32(0.5)) * np.float32(2.0), 0.0, 1.0)
        up_facing = up_z * up_z
        # Dust settles on upward-facing ledges, boosted slightly near crevices
        dust_term = up_facing * np.float32(d_str) * (np.float32(0.55) + np.float32(0.65) * blotch)

    combined = cavity_term + dust_term * (np.float32(1.0) - np.float32(0.35) * cavity_term)
    return np.clip(combined, 0.0, 1.0).astype(np.float32, copy=False)


# ---------------------------------------------------------------------------
# Pure-NumPy Smart PBR Map Composition (Single Preset & Multi-ID Atlas)
# ---------------------------------------------------------------------------

def _infer_channel_shape(baked_channels: dict[str, Any]) -> tuple[int, int]:
    for key in ("curvature", "ao", "normal", "bent_normal", "height", "material_id"):
        val = baked_channels.get(key)
        if val is not None and not (isinstance(val, (int, float, np.number)) and not isinstance(val, bool)):
            arr = _read_image_array(val)
            if arr.ndim >= 2:
                return int(arr.shape[0]), int(arr.shape[1])
    raise ValueError("baked_channels must include at least one 2D/3D map (e.g. 'ao' or 'curvature')")


def _perturb_normal_from_height(
    base_normal: np.ndarray,
    micro_height: np.ndarray,
    strength: float,
) -> np.ndarray:
    """Perturb an OpenGL `+Y` `[0,1]` tangent-space normal map with finite-difference gradients."""
    s = float(strength)
    if s <= 1e-6:
        return base_normal.copy()

    h = micro_height
    scale = np.float32(0.5 * s * 6.0)
    # Periodic central differences via direct slicing (avoids 4 full-frame np.roll allocations)
    dx = np.empty_like(h, dtype=np.float32)
    dx[:, 1:-1] = h[:, 2:] - h[:, :-2]
    dx[:, 0] = h[:, 1] - h[:, -1]
    dx[:, -1] = h[:, 0] - h[:, -2]
    dx *= scale

    dy = np.empty_like(h, dtype=np.float32)
    dy[1:-1, :] = h[2:, :] - h[:-2, :]
    dy[0, :] = h[1, :] - h[-1, :]
    dy[-1, :] = h[0, :] - h[-2, :]
    dy *= scale

    nx = base_normal[..., 0] * np.float32(2.0) - np.float32(1.0)
    nx -= dx
    ny = base_normal[..., 1] * np.float32(2.0) - np.float32(1.0)
    ny += dy  # +Y OpenGL upward tangent
    nz = np.maximum(base_normal[..., 2] * np.float32(2.0) - np.float32(1.0), np.float32(0.05))

    inv_len = nx * nx
    inv_len += ny * ny
    inv_len += nz * nz
    inv_len += np.float32(1e-10)
    np.sqrt(inv_len, out=inv_len)
    np.reciprocal(inv_len, out=inv_len)
    inv_len *= np.float32(0.5)

    out = np.empty_like(base_normal, dtype=np.float32)
    nx *= inv_len
    nx += np.float32(0.5)
    np.clip(nx, 0.0, 1.0, out=out[..., 0])
    ny *= inv_len
    ny += np.float32(0.5)
    np.clip(ny, 0.0, 1.0, out=out[..., 1])
    nz *= inv_len
    nz += np.float32(0.5)
    np.clip(nz, 0.5, 1.0, out=out[..., 2])
    return out


def compose_smart_pbr_maps(
    preset: str | dict[str, Any],
    baked_channels: dict[str, Any],
    wear: float = 0.30,
    grime: float = 0.25,
    seed: int = 0,
) -> dict[str, np.ndarray]:
    """Synthesize pixel-aligned PBR maps from baked mesh channels and a smart material preset.

    Parameters
    ----------
    preset:
        Built-in preset name from ``SMART_PRESETS`` or custom preset dict.
    baked_channels:
        Dict containing ``ao`` and ``curvature``, plus optional ``normal`` (+Y OpenGL),
        ``bent_normal``, ``height``, and ``material_id``.
    wear:
        Global edge-wear intensity multiplier (`0.0` = pristine, `0.30` = restrained factory-used, `1.0` = heavy).
    grime:
        Global cavity grime & dust intensity multiplier (`0.0` = clean, `0.25` = restrained realistic, `1.0` = heavy).
    seed:
        Deterministic random seed for procedural micro-grain, chipping, and scratches.

    Returns
    -------
    dict[str, np.ndarray]
        Pixel-aligned float32 `[0, 1]` maps:
        ``albedo`` `(H, W, 3)`, ``roughness`` `(H, W)`, ``metalness`` `(H, W)`,
        ``normal`` `(H, W, 3)` (+Y OpenGL), ``ao`` `(H, W)`,
        ``wear_mask`` `(H, W)`, ``grime_mask`` `(H, W)`.
    """
    cfg = get_preset(preset)
    shape = _infer_channel_shape(baked_channels)
    h, w = shape

    ao = _to_gray_f32(baked_channels.get("ao"), shape=shape, default=1.0)
    curvature = _to_gray_f32(baked_channels.get("curvature"), shape=shape, default=0.5)
    bent_normal_raw = baked_channels.get("bent_normal")

    wear_f = float(np.clip(wear, 0.0, 1.5))
    grime_f = float(np.clip(grime, 0.0, 1.5))
    is_clean_glass = bool(cfg.get("glass_clean_aperture", False))
    bn = _to_rgb_f32(bent_normal_raw, shape=shape) if (bent_normal_raw is not None and not is_clean_glass) else None

    wear_mask = compute_wear_mask(
        curvature,
        ao=ao,
        noise_seed=int(seed) + 42,
        edge_strength=float(cfg.get("edge_strength", 0.75)),
        wear_amount=wear_f * (0.25 if is_clean_glass else 1.0),
    )
    raw_grime = compute_grime_mask(
        ao,
        bent_normal=bn,
        cavity_strength=float(cfg.get("cavity_strength", 0.80)),
        dust_up_strength=float(cfg.get("dust_up_strength", 0.35)),
        noise_seed=int(seed) + 137,
    )
    grime_scale_f = 0.25 if is_clean_glass else 1.35
    grime_mask = np.clip(raw_grime * np.float32(grime_f * grime_scale_f if grime_f > 0.0 else 0.0), 0.0, 1.0)

    # Procedural surface micro-grain (anisotropic brushed metal, Voronoi pebble, beadblast, mineral, leather, wood, hammered)
    micro_grain = _synthesize_micro_grain(shape, cfg, seed=int(seed))
    grain_centered = (micro_grain - np.float32(0.5)) * np.float32(2.0)  # [-1, 1]

    # 3-Layer Physical Paint Wear Stack (Topcoat -> Primer Halo -> Exposed Bare Metal) when preset has primer_color
    primer_rgb_cfg = cfg.get("primer_color")
    use_three_layer = primer_rgb_cfg is not None
    if use_three_layer:
        topcoat_m, primer_m, bare_m = compute_three_layer_wear_masks(
            wear_mask,
            primer_width=float(cfg.get("primer_width", 0.08)),
            bare_threshold=float(cfg.get("bare_threshold", 0.42)),
        )
    else:
        topcoat_m = np.float32(1.0) - wear_mask
        primer_m = None
        bare_m = wear_mask

    # 1. Albedo synthesis (in-place per-channel arithmetic avoids large (H,W,3) temp allocations)
    base_rgb = np.array(cfg["base_color"], dtype=np.float32)
    wear_rgb = np.array(cfg["wear_color"], dtype=np.float32)
    grime_rgb = np.array(cfg["grime_color"], dtype=np.float32)
    dust_rgb = np.array(cfg.get("dust_color", cfg["grime_color"]), dtype=np.float32)

    alb_var = np.float32(cfg.get("albedo_variation", 0.05))
    grain_scale = np.float32(1.0) + alb_var * grain_centered

    albedo = np.empty((h, w, 3), dtype=np.float32)
    if use_three_layer:
        primer_rgb = np.array(primer_rgb_cfg, dtype=np.float32)
        for c in range(3):
            ch = base_rgb[c] * topcoat_m
            ch += primer_rgb[c] * primer_m
            ch += wear_rgb[c] * bare_m
            ch *= grain_scale
            np.clip(ch, 0.0, 1.0, out=albedo[..., c])
    else:
        inv_wm = np.float32(1.0) - wear_mask
        for c in range(3):
            ch = np.clip(base_rgb[c] * grain_scale, 0.0, 1.0)
            ch *= inv_wm
            ch += wear_rgb[c] * wear_mask
            albedo[..., c] = ch

    # Mix cavity grime vs upward-facing dust tint when bent_normal is present
    inv_gm = np.float32(1.0) - grime_mask
    if bn is not None:
        bn_z = bn[..., 2]
        up_z = np.clip(bn_z, 0.0, 1.0) if float(bn_z.min()) < -0.05 else np.clip((bn_z - np.float32(0.5)) * np.float32(2.0), 0.0, 1.0)
        dust_blend = np.clip(up_z * ao, 0.0, 1.0)
        inv_db = np.float32(1.0) - dust_blend
        for c in range(3):
            eff_g = grime_rgb[c] * inv_db + dust_rgb[c] * dust_blend
            albedo[..., c] *= inv_gm
            albedo[..., c] += eff_g * grime_mask
    else:
        for c in range(3):
            albedo[..., c] *= inv_gm
            albedo[..., c] += grime_rgb[c] * grime_mask

    # Gentle non-destructive cavity darkening (keeps albedo PBR-safe while grounding recesses)
    if not is_clean_glass:
        ao_dark = np.float32(0.84) + np.float32(0.16) * ao
        for c in range(3):
            albedo[..., c] *= ao_dark
    np.clip(albedo, 0.0, 1.0, out=albedo)

    # 2. Roughness synthesis
    r_base = np.float32(cfg["roughness"])
    r_var = np.float32(cfg.get("roughness_variation", 0.08))
    r_top = np.clip(r_base + r_var * grain_centered, 0.005, 0.99)
    if use_three_layer:
        r_primer = np.float32(cfg.get("primer_roughness", 0.58))
        r_bare = np.clip(np.float32(cfg["wear_roughness"]) + np.float32(0.4) * r_var * grain_centered, 0.005, 0.99)
        roughness = r_top * topcoat_m + r_primer * primer_m + r_bare * bare_m
    else:
        roughness = r_top * (np.float32(1.0) - wear_mask) + np.float32(cfg["wear_roughness"]) * wear_mask
    roughness = roughness * (np.float32(1.0) - grime_mask) + np.float32(cfg["grime_roughness"]) * grime_mask
    roughness = np.clip(roughness, 0.005, 0.99).astype(np.float32, copy=False)

    # 3. Metalness synthesis
    if use_three_layer:
        m_top = np.float32(cfg["metallic"])
        m_primer = np.float32(cfg.get("primer_metallic", 0.06))
        m_bare = np.float32(cfg["wear_metallic"])
        metalness = m_top * topcoat_m + m_primer * primer_m + m_bare * bare_m
    else:
        metalness = np.full(shape, np.float32(cfg["metallic"]), dtype=np.float32)
        metalness = metalness * (np.float32(1.0) - wear_mask) + np.float32(cfg["wear_metallic"]) * wear_mask
    g_met = np.float32(cfg.get("grime_metallic", 0.0))
    metalness = metalness * (np.float32(1.0) - grime_mask) + g_met * grime_mask
    metalness = np.clip(metalness, 0.0, 1.0).astype(np.float32, copy=False)

    # 4. Tangent-space Normal synthesis (+Y OpenGL)
    base_nrm = _to_rgb_f32(baked_channels.get("normal"), shape=shape, default=(0.5, 0.5, 1.0))
    # Build micro-relief height field: surface grain + physical paint-chip step rim + optional baked height detail
    bump_str = float(cfg.get("bump_strength", 0.12))
    if use_three_layer:
        # Intact topcoat stands proudest, primer is a mid-step ledge, bare metal is recessed inside the chip
        paint_step = np.float32(0.26) * topcoat_m + np.float32(0.11) * primer_m
        micro_h = micro_grain * np.float32(0.72) + paint_step
    else:
        micro_h = micro_grain * np.float32(0.75) - wear_mask * np.float32(0.25)
    if baked_channels.get("height") is not None:
        h_map = _to_gray_f32(baked_channels["height"], shape=shape)
        micro_h = micro_h + np.float32(0.35) * h_map
    normal = _perturb_normal_from_height(base_nrm, micro_h, strength=bump_str)

    # 5. Final AO (preserve baked AO with subtle grime crevice reinforcement)
    ao_out = np.clip(ao * (np.float32(1.0) - np.float32(0.18) * grime_mask), 0.0, 1.0).astype(np.float32, copy=False)

    return {
        "albedo": albedo,
        "roughness": roughness,
        "metalness": metalness,
        "normal": normal,
        "ao": ao_out,
        "wear_mask": wear_mask,
        "grime_mask": grime_mask,
    }


def _normalize_id_rgb_key(key: Any) -> np.ndarray:
    arr = np.asarray(key, dtype=np.float32).reshape(-1)[:3]
    if float(arr.max()) > 1.001:
        arr = arr / 255.0
    return np.clip(arr, 0.0, 1.0)


def compose_multi_id_smart_pbr(
    id_map: np.ndarray,
    id_to_preset: dict[Any, Any],
    baked_channels: dict[str, Any],
    wear: float = 0.30,
    grime: float = 0.25,
    seed: int = 0,
    default_preset: str = "anodized_gunmetal",
) -> dict[str, np.ndarray]:
    """Composite multiple smart PBR materials cleanly across one Material-ID atlas.

    Supports both:
      - Integer label maps ``(H, W)`` with ``id_to_preset = {0: "painted_armor_olive", 1: "brushed_titanium", ...}``
      - Color-coded Material-ID maps ``(H, W, 3|4)`` (e.g. from ``bake_cage.bake_pbr_channels``)
        with ``id_to_preset = {(0.9, 0.22, 0.21): "painted_armor_olive", ...}``

    Each entry value in ``id_to_preset`` may be a preset name string, a custom preset dict,
    or a spec dict ``{"preset": ..., "wear": ..., "grime": ..., "seed": ...}``.
    """
    id_arr = _read_image_array(id_map)
    if id_arr.ndim not in (2, 3):
        raise ValueError(f"id_map must be 2D integer labels or 3D RGB/RGBA color map, got shape {id_arr.shape}")
    shape = (int(id_arr.shape[0]), int(id_arr.shape[1]))
    h, w = shape

    # Build normalized channels matching id_map resolution
    norm_channels = dict(baked_channels)
    if "ao" not in norm_channels or norm_channels["ao"] is None:
        norm_channels["ao"] = np.ones(shape, dtype=np.float32)
    if "curvature" not in norm_channels or norm_channels["curvature"] is None:
        norm_channels["curvature"] = np.full(shape, 0.5, dtype=np.float32)

    # Resolve per-pixel region index (0..K-1) for each entry in id_to_preset
    entries = list(id_to_preset.items())
    if not entries:
        return compose_smart_pbr_maps(default_preset, norm_channels, wear=wear, grime=grime, seed=seed)

    region_idx = np.full(shape, -1, dtype=np.int32)
    if id_arr.ndim == 2:
        id_int = np.rint(id_arr).astype(np.int64)
        for idx, (k, _spec) in enumerate(entries):
            region_idx[id_int == int(k)] = idx
    else:
        rgb = _to_rgb_f32(id_arr, shape=shape)
        palette = np.stack([_normalize_id_rgb_key(k) for k, _ in entries], axis=0)  # (K, 3)
        # Nearest RGB palette entry per pixel (fast vectorized distance)
        diff = rgb[..., None, :] - palette[None, None, :, :]  # (H, W, K, 3)
        dist2 = np.sum(diff * diff, axis=-1)  # (H, W, K)
        region_idx = np.argmin(dist2, axis=-1).astype(np.int32)

    out_albedo = np.zeros((h, w, 3), dtype=np.float32)
    out_rough = np.zeros((h, w), dtype=np.float32)
    out_metal = np.zeros((h, w), dtype=np.float32)
    out_normal = np.zeros((h, w, 3), dtype=np.float32)
    out_normal[..., 0] = 0.5
    out_normal[..., 1] = 0.5
    out_normal[..., 2] = 1.0
    out_ao = np.ones((h, w), dtype=np.float32)
    out_wear = np.zeros((h, w), dtype=np.float32)
    out_grime = np.zeros((h, w), dtype=np.float32)

    def _compose_for_spec(spec: Any, idx_offset: int) -> dict[str, np.ndarray]:
        if isinstance(spec, dict) and "preset" in spec:
            p = spec["preset"]
            w_v = float(spec.get("wear", wear))
            g_v = float(spec.get("grime", grime))
            s_v = int(spec.get("seed", int(seed) + idx_offset * 97))
        else:
            p = spec
            w_v = wear
            g_v = grime
            s_v = int(seed) + idx_offset * 97
        return compose_smart_pbr_maps(p, norm_channels, wear=w_v, grime=g_v, seed=s_v)

    for idx, (_k, spec) in enumerate(entries):
        mask = region_idx == idx
        if not np.any(mask):
            continue
        sub = _compose_for_spec(spec, idx)
        out_albedo[mask] = sub["albedo"][mask]
        out_rough[mask] = sub["roughness"][mask]
        out_metal[mask] = sub["metalness"][mask]
        out_normal[mask] = sub["normal"][mask]
        out_ao[mask] = sub["ao"][mask]
        out_wear[mask] = sub["wear_mask"][mask]
        out_grime[mask] = sub["grime_mask"][mask]

    unassigned = region_idx < 0
    if np.any(unassigned):
        fb = compose_smart_pbr_maps(default_preset, norm_channels, wear=wear, grime=grime, seed=int(seed) + 991)
        out_albedo[unassigned] = fb["albedo"][unassigned]
        out_rough[unassigned] = fb["roughness"][unassigned]
        out_metal[unassigned] = fb["metalness"][unassigned]
        out_normal[unassigned] = fb["normal"][unassigned]
        out_ao[unassigned] = fb["ao"][unassigned]
        out_wear[unassigned] = fb["wear_mask"][unassigned]
        out_grime[unassigned] = fb["grime_mask"][unassigned]

    return {
        "albedo": out_albedo,
        "roughness": out_rough,
        "metalness": out_metal,
        "normal": out_normal,
        "ao": out_ao,
        "wear_mask": out_wear,
        "grime_mask": out_grime,
    }


# ---------------------------------------------------------------------------
# Reoriented Normal Mapping (RNM) & All-23 `rbx_stamps.py` Detail Projection
# ---------------------------------------------------------------------------

def _uv_box_to_slices(
    uv_box: tuple[float, float, float, float],
    shape: tuple[int, int],
    uv_space: bool = True,
) -> tuple[int, int, int, int]:
    """Convert `(u0, v0, u1, v1)` in `[0, 1]` to clamped pixel slice bounds `(y0, y1, x0, x1)`."""
    h, w = int(shape[0]), int(shape[1])
    u0, v0, u1, v1 = (float(uv_box[0]), float(uv_box[1]), float(uv_box[2]), float(uv_box[3]))
    ua, ub = min(u0, u1), max(u0, u1)
    va, vb = min(v0, v1), max(v0, v1)
    x0 = int(np.clip(round(ua * w), 0, w - 1))
    x1 = int(np.clip(round(ub * w), x0 + 1, w))
    if uv_space:
        # Standard UV: v=1 is top row (0), v=0 is bottom row (h)
        y0 = int(np.clip(round((1.0 - vb) * h), 0, h - 1))
        y1 = int(np.clip(round((1.0 - va) * h), y0 + 1, h))
    else:
        y0 = int(np.clip(round(va * h), 0, h - 1))
        y1 = int(np.clip(round(vb * h), y0 + 1, h))
    return y0, y1, x0, x1


def _blend_normals_rnm(base_nrm: np.ndarray, detail_nrm: np.ndarray) -> np.ndarray:
    """Reoriented Normal Mapping (RNM, SIGGRAPH 2012) on `[0, 1]` OpenGL `+Y` tangent normals."""
    tx = base_nrm[..., 0] * np.float32(2.0) - np.float32(1.0)
    ty = base_nrm[..., 1] * np.float32(2.0) - np.float32(1.0)
    tz = np.maximum(base_nrm[..., 2] * np.float32(2.0) - np.float32(1.0), np.float32(0.02)) + np.float32(1.0)

    ux = -(detail_nrm[..., 0] * np.float32(2.0) - np.float32(1.0))
    uy = -(detail_nrm[..., 1] * np.float32(2.0) - np.float32(1.0))
    uz = np.maximum(detail_nrm[..., 2] * np.float32(2.0) - np.float32(1.0), np.float32(0.02))

    dot_tu = (tx * ux + ty * uy + tz * uz) / np.maximum(tz, np.float32(1e-5))
    rx = tx * dot_tu - ux
    ry = ty * dot_tu - uy
    rz = np.maximum(tz * dot_tu - uz, np.float32(0.02))

    inv_len = np.float32(1.0) / np.sqrt(rx * rx + ry * ry + rz * rz + np.float32(1e-10))
    out = np.empty_like(base_nrm, dtype=np.float32)
    out[..., 0] = np.clip(rx * inv_len * np.float32(0.5) + np.float32(0.5), 0.0, 1.0)
    out[..., 1] = np.clip(ry * inv_len * np.float32(0.5) + np.float32(0.5), 0.0, 1.0)
    out[..., 2] = np.clip(rz * inv_len * np.float32(0.5) + np.float32(0.5), 0.5, 1.0)
    return out


def _height_mm_to_tangent_normal(
    h_mm: np.ndarray,
    mm_per_px_x: float,
    mm_per_px_y: float,
    strength: float = 1.0,
) -> np.ndarray:
    """Convert a millimeter height field `(H, W)` (row 0 = top / +V) into a `[0, 1]` `+Y` tangent normal map."""
    h = np.asarray(h_mm, dtype=np.float32)
    dx_mm = max(float(mm_per_px_x), 1e-5)
    dy_mm = max(float(mm_per_px_y), 1e-5)
    s = np.float32(strength)

    # Central differences with edge-clamped padding (zero wrap artifacts at stamp border)
    hp = np.pad(h, ((1, 1), (1, 1)), mode="edge")
    dh_dx = (hp[1:-1, 2:] - hp[1:-1, :-2]) / np.float32(2.0 * dx_mm)
    dh_drow = (hp[2:, 1:-1] - hp[:-2, 1:-1]) / np.float32(2.0 * dy_mm)

    # +U is +x, +V (+Y OpenGL) is -row -> normal = normalize((-dh/dU, -dh/dV, 1)) = normalize((-dh/dx, +dh/drow, 1))
    nx = -dh_dx * s
    ny = dh_drow * s
    nz = np.ones_like(nx, dtype=np.float32)
    inv_len = np.float32(1.0) / np.sqrt(nx * nx + ny * ny + nz * nz + np.float32(1e-10))

    out = np.empty((h.shape[0], h.shape[1], 3), dtype=np.float32)
    out[..., 0] = np.clip(nx * inv_len * np.float32(0.5) + np.float32(0.5), 0.0, 1.0)
    out[..., 1] = np.clip(ny * inv_len * np.float32(0.5) + np.float32(0.5), 0.0, 1.0)
    out[..., 2] = np.clip(nz * inv_len * np.float32(0.5) + np.float32(0.5), 0.5, 1.0)
    return out


def apply_detail_stamps_to_maps(
    maps: dict[str, np.ndarray],
    stamp_specs: list[dict[str, Any]],
    tex_size_mm: tuple[float, float] = (100.0, 100.0),
    uv_space: bool = True,
) -> dict[str, np.ndarray]:
    """Project declarative `rbx_stamps.py` millimeter height-field stamps into PBR texture maps.

    Supports all stamp kinds provided by ``rbx_stamps.py`` (``rivets``, ``screws``, ``bolts``,
    ``vent``, ``panel_line``, ``grille``, ``knurl``, ``weld``, ``stitches``, ``socket``,
    ``treadplate``, ``louver``, ``hinge``, ``rib``, ``hammered``, ``nameplate``, ``rope``,
    ``fluting``, ``milgrain``, ``scales``, ``scroll``, and ``ornament``).

    Each item in ``stamp_specs`` is a dict:
      - ``kind``: stamp kind name from ``rbx_stamps.KINDS`` / ``PICTURE_KINDS``
      - ``uv_box``: ``(u0, v0, u1, v1)`` in `[0, 1]` UV coordinates (default `(0, 0, 1, 1)`)
      - ``opts``: optional dict of keyword options passed straight to ``rbx_stamps.height(...)``
      - ``normal_strength``: tangent-space slope multiplier (default `1.0`)
      - ``ao_depth``: cavity occlusion & albedo darkening factor for negative recesses (default `0.45`;
        automatically skipped for ``rbx_stamps.OPEN_KINDS`` such as ``"hammered"``)
      - ``size_mm``: optional physical `(w_mm, h_mm)` override instead of inferring from `uv_box * tex_size_mm`
      - ``rotate_90``: optional integer number of 90-degree CCW rotations (`0..3`)

    Returns a new map dict with updated ``normal`` (via RNM blending), ``ao``, ``albedo``,
    ``roughness``, and ``curvature`` (convex stamp ridges lifted above 0.5; recesses lowered).
    """
    out = dict(maps)
    # Infer base (H, W) from whichever map is present
    ref = out.get("normal") if out.get("normal") is not None else out.get("albedo")
    if ref is None:
        ref = out.get("ao") if out.get("ao") is not None else out.get("roughness")
    if ref is None:
        raise ValueError("maps must contain at least one 2D/3D PBR map ('normal', 'albedo', 'ao', or 'roughness')")
    shape = (int(ref.shape[0]), int(ref.shape[1]))
    h_img, w_img = shape

    normal = _to_rgb_f32(out.get("normal"), shape=shape, default=(0.5, 0.5, 1.0)).copy()
    ao = _to_gray_f32(out.get("ao"), shape=shape, default=1.0).copy()
    curvature = _to_gray_f32(out.get("curvature"), shape=shape, default=0.5).copy()
    albedo = _to_rgb_f32(out["albedo"], shape=shape).copy() if out.get("albedo") is not None else None
    roughness = _to_gray_f32(out["roughness"], shape=shape).copy() if out.get("roughness") is not None else None

    tex_w_mm = max(1e-3, float(tex_size_mm[0]))
    tex_h_mm = max(1e-3, float(tex_size_mm[1]))

    for spec in (stamp_specs or ()):
        kind = str(spec["kind"]).strip().lower()
        uv_box = spec.get("uv_box", (0.0, 0.0, 1.0, 1.0))
        opts = dict(spec.get("opts") or {})
        n_strength = float(spec.get("normal_strength", 1.0))
        ao_depth = float(np.clip(spec.get("ao_depth", 0.45), 0.0, 0.95))
        rot90 = int(spec.get("rotate_90", 0)) % 4

        y0, y1, x0, x1 = _uv_box_to_slices(uv_box, shape, uv_space=uv_space)
        box_h = max(1, y1 - y0)
        box_w = max(1, x1 - x0)

        if spec.get("size_mm") is not None:
            stamp_w_mm = max(1e-3, float(spec["size_mm"][0]))
            stamp_h_mm = max(1e-3, float(spec["size_mm"][1]))
        else:
            u_span = max(1e-4, abs(float(uv_box[2]) - float(uv_box[0])))
            v_span = max(1e-4, abs(float(uv_box[3]) - float(uv_box[1])))
            stamp_w_mm = max(0.5, u_span * tex_w_mm)
            stamp_h_mm = max(0.5, v_span * tex_h_mm)

        gen_w_mm, gen_h_mm = (stamp_h_mm, stamp_w_mm) if (rot90 % 2 == 1) else (stamp_w_mm, stamp_h_mm)
        gen_w_px, gen_h_px = (box_h, box_w) if (rot90 % 2 == 1) else (box_w, box_h)
        px_per_mm = max(gen_w_px / gen_w_mm, gen_h_px / gen_h_mm, 1.0)

        h_mm = rbx_stamps.height(kind, size_mm=(gen_w_mm, gen_h_mm), px_per_mm=px_per_mm, **opts)
        if rot90:
            h_mm = np.rot90(h_mm, k=rot90)
        if h_mm.shape != (box_h, box_w):
            h_mm = _resize_bilinear_2d(h_mm, box_h, box_w, periodic=False)

        mm_per_px_x = stamp_w_mm / float(box_w)
        mm_per_px_y = stamp_h_mm / float(box_h)

        # 1. Exact tangent-space detail normal blended onto base normal via RNM
        detail_nrm = _height_mm_to_tangent_normal(h_mm, mm_per_px_x, mm_per_px_y, strength=n_strength)
        normal[y0:y1, x0:x1] = _blend_normals_rnm(normal[y0:y1, x0:x1], detail_nrm)

        # 2. Normalized height & local ridge curvature
        peak_mm = float(np.max(np.abs(h_mm)))
        if peak_mm <= 1e-6:
            continue
        h_norm = (h_mm / np.float32(peak_mm)).astype(np.float32, copy=False)
        recess = np.clip(-h_norm, 0.0, 1.0)
        proud = np.clip(h_norm, 0.0, 1.0)

        # Fast 3x3 local Laplacian for crisp convex ridge detection
        hp = np.pad(h_norm, ((1, 1), (1, 1)), mode="edge")
        local_avg = np.float32(0.25) * (hp[:-2, 1:-1] + hp[2:, 1:-1] + hp[1:-1, :-2] + hp[1:-1, 2:])
        lap = h_norm - local_avg
        ridge = np.clip(np.float32(0.55) * proud + np.float32(2.2) * np.clip(lap, 0.0, 1.0), 0.0, 1.0)

        # 3. Cavity darkening into AO & Albedo (skip OPEN_KINDS like 'hammered')
        is_open = kind in rbx_stamps.OPEN_KINDS
        if not is_open and ao_depth > 1e-6:
            cavity_mask = recess * np.float32(ao_depth)
            ao[y0:y1, x0:x1] = np.clip(ao[y0:y1, x0:x1] * (np.float32(1.0) - cavity_mask), 0.0, 1.0)
            if albedo is not None:
                albedo[y0:y1, x0:x1] = np.clip(
                    albedo[y0:y1, x0:x1] * (np.float32(1.0) - np.float32(0.55) * cavity_mask[..., None]),
                    0.0,
                    1.0,
                )
            if roughness is not None:
                roughness[y0:y1, x0:x1] = np.clip(
                    roughness[y0:y1, x0:x1] + np.float32(0.20) * cavity_mask,
                    0.02,
                    0.99,
                )

        # 4. Lift convex stamp ridges into curvature & burnish ridge roughness
        curv_delta = np.float32(0.38) * ridge - (np.float32(0.0) if is_open else np.float32(0.30) * recess)
        curvature[y0:y1, x0:x1] = np.clip(curvature[y0:y1, x0:x1] + curv_delta, 0.0, 1.0)
        if roughness is not None:
            roughness[y0:y1, x0:x1] = np.clip(
                roughness[y0:y1, x0:x1] - np.float32(0.11) * ridge,
                0.02,
                0.99,
            )

    out["normal"] = normal
    out["ao"] = ao
    out["curvature"] = curvature
    if albedo is not None:
        out["albedo"] = albedo
    if roughness is not None:
        out["roughness"] = roughness
    return out


# ---------------------------------------------------------------------------
# Procedural Technical Stencil & Engraving Decal Layer (Pure-NumPy Analytic SDF)
# ---------------------------------------------------------------------------

def _sdf_segment_2d(
    px: np.ndarray,
    py: np.ndarray,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> np.ndarray:
    """Exact pure-NumPy 2D Euclidean distance from pixel grid `(px, py)` to segment `(a -> b)`."""
    pax = px - np.float32(ax)
    pay = py - np.float32(ay)
    bax = np.float32(bx - ax)
    bay = np.float32(by - ay)
    denom = float(bax * bax + bay * bay)
    if denom <= 1e-12:
        return np.hypot(pax, pay)
    h = np.clip((pax * bax + pay * bay) * np.float32(1.0 / denom), np.float32(0.0), np.float32(1.0))
    return np.hypot(pax - bax * h, pay - bay * h)


def _sdf_arc_2d(
    px: np.ndarray,
    py: np.ndarray,
    cx: float,
    cy: float,
    radius: float,
    a0_deg: float,
    a1_deg: float,
) -> np.ndarray:
    """Exact pure-NumPy 2D Euclidean distance to a circular arc in screen coords (`0=+x, 90=+y`)."""
    dx = px - np.float32(cx)
    dy = py - np.float32(cy)
    r_f = np.float32(max(1e-6, float(radius)))
    span_deg = abs(float(a1_deg) - float(a0_deg))
    if span_deg >= 359.99:
        return np.abs(np.hypot(dx, dy) - r_f)

    mid = math.radians(0.5 * (float(a0_deg) + float(a1_deg)))
    half_span = math.radians(0.5 * span_deg)
    c_m = np.float32(math.cos(mid))
    s_m = np.float32(math.sin(mid))
    ux = dx * c_m + dy * s_m
    uy = np.abs(-dx * s_m + dy * c_m)

    sc_x = np.float32(math.cos(half_span))
    sc_y = np.float32(math.sin(half_span))
    in_sector = (ux * sc_y) >= (uy * sc_x)
    d_arc = np.abs(np.hypot(ux, uy) - r_f)
    d_end = np.hypot(ux - r_f * sc_x, uy - r_f * sc_y)
    return np.where(in_sector, d_arc, d_end)


# Industrial DIN / engineering geometric vector stroke font.
# Each entry maps character -> (advance_width, tuple_of_primitives), where cap height spans y in [0.0, 1.0]:
#   ("S", ax, ay, bx, by)       : straight stroke segment
#   ("A", cx, cy, r, a0, a1)    : circular arc (degrees, 0=+x, 90=+y down)
#   ("D", cx, cy, r_extra)      : filled circular dot
_VECTOR_FONT_DIN: dict[str, tuple[float, tuple[tuple[Any, ...], ...]]] = {
    # Uppercase A-Z
    "A": (0.66, (("S", 0.04, 1.0, 0.33, 0.0), ("S", 0.33, 0.0, 0.62, 1.0), ("S", 0.14, 0.68, 0.52, 0.68))),
    "B": (0.60, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.06, 0.0, 0.30, 0.0), ("S", 0.06, 0.48, 0.32, 0.48), ("S", 0.06, 1.0, 0.32, 1.0), ("A", 0.30, 0.24, 0.24, -90.0, 90.0), ("A", 0.32, 0.74, 0.26, -90.0, 90.0))),
    "C": (0.60, (("A", 0.32, 0.28, 0.28, 180.0, 330.0), ("S", 0.04, 0.28, 0.04, 0.72), ("A", 0.32, 0.72, 0.28, 30.0, 180.0))),
    "D": (0.62, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.06, 0.0, 0.26, 0.0), ("S", 0.06, 1.0, 0.26, 1.0), ("A", 0.26, 0.32, 0.32, 270.0, 360.0), ("S", 0.58, 0.32, 0.58, 0.68), ("A", 0.26, 0.68, 0.32, 0.0, 90.0))),
    "E": (0.54, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.06, 0.0, 0.50, 0.0), ("S", 0.06, 0.48, 0.44, 0.48), ("S", 0.06, 1.0, 0.50, 1.0))),
    "F": (0.52, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.06, 0.0, 0.48, 0.0), ("S", 0.06, 0.48, 0.42, 0.48))),
    "G": (0.64, (("A", 0.32, 0.28, 0.28, 180.0, 335.0), ("S", 0.04, 0.28, 0.04, 0.72), ("A", 0.32, 0.72, 0.28, 0.0, 180.0), ("S", 0.60, 0.52, 0.60, 0.72), ("S", 0.36, 0.52, 0.60, 0.52))),
    "H": (0.62, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.56, 0.0, 0.56, 1.0), ("S", 0.06, 0.48, 0.56, 0.48))),
    "I": (0.26, (("S", 0.13, 0.0, 0.13, 1.0),)),
    "J": (0.48, (("S", 0.42, 0.0, 0.42, 0.76), ("A", 0.18, 0.76, 0.24, 0.0, 145.0))),
    "K": (0.60, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.55, 0.0, 0.08, 0.54), ("S", 0.24, 0.37, 0.56, 1.0))),
    "L": (0.50, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.06, 1.0, 0.47, 1.0))),
    "M": (0.76, (("S", 0.06, 1.0, 0.06, 0.0), ("S", 0.06, 0.0, 0.38, 0.66), ("S", 0.38, 0.66, 0.70, 0.0), ("S", 0.70, 0.0, 0.70, 1.0))),
    "N": (0.64, (("S", 0.06, 1.0, 0.06, 0.0), ("S", 0.06, 0.0, 0.58, 1.0), ("S", 0.58, 1.0, 0.58, 0.0))),
    "O": (0.64, (("A", 0.32, 0.28, 0.28, 180.0, 360.0), ("S", 0.04, 0.28, 0.04, 0.72), ("S", 0.60, 0.28, 0.60, 0.72), ("A", 0.32, 0.72, 0.28, 0.0, 180.0))),
    "P": (0.58, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.06, 0.0, 0.29, 0.0), ("S", 0.06, 0.54, 0.29, 0.54), ("A", 0.29, 0.27, 0.27, -90.0, 90.0))),
    "Q": (0.64, (("A", 0.32, 0.28, 0.28, 180.0, 360.0), ("S", 0.04, 0.28, 0.04, 0.72), ("S", 0.60, 0.28, 0.60, 0.72), ("A", 0.32, 0.72, 0.28, 0.0, 180.0), ("S", 0.40, 0.78, 0.62, 1.04))),
    "R": (0.60, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.06, 0.0, 0.29, 0.0), ("S", 0.06, 0.54, 0.29, 0.54), ("A", 0.29, 0.27, 0.27, -90.0, 90.0), ("S", 0.35, 0.54, 0.57, 1.0))),
    "S": (0.60, (("A", 0.30, 0.24, 0.24, 106.1, 335.0), ("S", 0.2335, 0.4706, 0.3693, 0.5098), ("A", 0.30, 0.75, 0.25, -73.9, 155.0))),
    "T": (0.58, (("S", 0.02, 0.0, 0.56, 0.0), ("S", 0.29, 0.0, 0.29, 1.0))),
    "U": (0.62, (("S", 0.05, 0.0, 0.05, 0.74), ("A", 0.31, 0.74, 0.26, 0.0, 180.0), ("S", 0.57, 0.0, 0.57, 0.74))),
    "V": (0.64, (("S", 0.04, 0.0, 0.32, 1.0), ("S", 0.32, 1.0, 0.60, 0.0))),
    "W": (0.84, (("S", 0.04, 0.0, 0.22, 1.0), ("S", 0.22, 1.0, 0.42, 0.28), ("S", 0.42, 0.28, 0.62, 1.0), ("S", 0.62, 1.0, 0.80, 0.0))),
    "X": (0.60, (("S", 0.05, 0.0, 0.55, 1.0), ("S", 0.55, 0.0, 0.05, 1.0))),
    "Y": (0.60, (("S", 0.04, 0.0, 0.30, 0.50), ("S", 0.56, 0.0, 0.30, 0.50), ("S", 0.30, 0.50, 0.30, 1.0))),
    "Z": (0.56, (("S", 0.04, 0.0, 0.52, 0.0), ("S", 0.52, 0.0, 0.04, 1.0), ("S", 0.04, 1.0, 0.52, 1.0))),
    # Digits 0-9
    "0": (0.58, (("A", 0.29, 0.25, 0.25, 180.0, 360.0), ("S", 0.04, 0.25, 0.04, 0.75), ("S", 0.54, 0.25, 0.54, 0.75), ("A", 0.29, 0.75, 0.25, 0.0, 180.0))),
    "1": (0.42, (("S", 0.08, 0.20, 0.26, 0.0), ("S", 0.26, 0.0, 0.26, 1.0))),
    "2": (0.58, (("A", 0.29, 0.25, 0.25, 195.0, 396.9), ("S", 0.49, 0.40, 0.04, 1.0), ("S", 0.04, 1.0, 0.54, 1.0))),
    "3": (0.58, (("A", 0.29, 0.24, 0.24, 215.0, 450.0), ("S", 0.20, 0.48, 0.29, 0.48), ("A", 0.29, 0.74, 0.26, -90.0, 150.0))),
    "4": (0.60, (("S", 0.44, 1.0, 0.44, 0.0), ("S", 0.44, 0.0, 0.04, 0.68), ("S", 0.04, 0.68, 0.56, 0.68))),
    "5": (0.58, (("S", 0.52, 0.0, 0.08, 0.0), ("S", 0.08, 0.0, 0.06, 0.44), ("S", 0.06, 0.44, 0.29, 0.44), ("A", 0.29, 0.72, 0.28, -90.0, 150.0))),
    "6": (0.60, (("A", 0.30, 0.73, 0.27, 0.0, 360.0), ("S", 0.03, 0.27, 0.03, 0.73), ("A", 0.30, 0.27, 0.27, 180.0, 330.0))),
    "7": (0.56, (("S", 0.04, 0.0, 0.52, 0.0), ("S", 0.52, 0.0, 0.20, 1.0))),
    "8": (0.60, (("A", 0.30, 0.24, 0.24, 0.0, 360.0), ("A", 0.30, 0.74, 0.26, 0.0, 360.0))),
    "9": (0.60, (("A", 0.30, 0.27, 0.27, 0.0, 360.0), ("S", 0.57, 0.27, 0.57, 0.73), ("A", 0.30, 0.73, 0.27, 0.0, 150.0))),
    # Lowercase a-z (clean DIN x-height 0.32..1.0, descender to 1.22)
    "a": (0.54, (("A", 0.27, 0.50, 0.18, 210.0, 360.0), ("S", 0.45, 0.50, 0.45, 1.0), ("A", 0.26, 0.81, 0.19, 0.0, 360.0))),
    "b": (0.56, (("S", 0.06, 0.0, 0.06, 1.0), ("A", 0.28, 0.54, 0.22, 180.0, 360.0), ("S", 0.50, 0.54, 0.50, 0.78), ("A", 0.28, 0.78, 0.22, 0.0, 180.0))),
    "c": (0.50, (("A", 0.27, 0.54, 0.22, 180.0, 330.0), ("S", 0.05, 0.54, 0.05, 0.78), ("A", 0.27, 0.78, 0.22, 30.0, 180.0))),
    "d": (0.56, (("S", 0.50, 0.0, 0.50, 1.0), ("A", 0.28, 0.54, 0.22, 180.0, 360.0), ("S", 0.06, 0.54, 0.06, 0.78), ("A", 0.28, 0.78, 0.22, 0.0, 180.0))),
    "e": (0.54, (("S", 0.05, 0.64, 0.49, 0.64), ("S", 0.49, 0.54, 0.49, 0.64), ("A", 0.27, 0.54, 0.22, 180.0, 360.0), ("S", 0.05, 0.54, 0.05, 0.78), ("A", 0.27, 0.78, 0.22, 30.0, 180.0))),
    "f": (0.38, (("A", 0.28, 0.14, 0.14, 180.0, 290.0), ("S", 0.14, 0.14, 0.14, 1.0), ("S", 0.03, 0.34, 0.33, 0.34))),
    "g": (0.56, (("S", 0.50, 0.32, 0.50, 1.00), ("A", 0.28, 1.00, 0.22, 0.0, 145.0), ("A", 0.28, 0.54, 0.22, 180.0, 360.0), ("S", 0.06, 0.54, 0.06, 0.76), ("A", 0.28, 0.76, 0.22, 0.0, 180.0))),
    "h": (0.54, (("S", 0.06, 0.0, 0.06, 1.0), ("A", 0.27, 0.53, 0.21, 180.0, 360.0), ("S", 0.48, 0.53, 0.48, 1.0))),
    "i": (0.24, (("S", 0.12, 0.34, 0.12, 1.0), ("D", 0.12, 0.12, 0.015))),
    "j": (0.30, (("S", 0.20, 0.34, 0.20, 1.06), ("A", 0.06, 1.06, 0.14, 0.0, 110.0), ("D", 0.20, 0.12, 0.015))),
    "k": (0.52, (("S", 0.06, 0.0, 0.06, 1.0), ("S", 0.46, 0.32, 0.08, 0.72), ("S", 0.22, 0.58, 0.48, 1.0))),
    "l": (0.26, (("S", 0.13, 0.0, 0.13, 0.88), ("A", 0.25, 0.88, 0.12, 90.0, 180.0))),
    "m": (0.78, (("S", 0.06, 0.32, 0.06, 1.0), ("A", 0.22, 0.48, 0.16, 180.0, 360.0), ("S", 0.38, 0.48, 0.38, 1.0), ("A", 0.54, 0.48, 0.16, 180.0, 360.0), ("S", 0.70, 0.48, 0.70, 1.0))),
    "n": (0.54, (("S", 0.06, 0.32, 0.06, 1.0), ("A", 0.27, 0.53, 0.21, 180.0, 360.0), ("S", 0.48, 0.53, 0.48, 1.0))),
    "o": (0.54, (("A", 0.27, 0.54, 0.22, 180.0, 360.0), ("S", 0.05, 0.54, 0.05, 0.78), ("S", 0.49, 0.54, 0.49, 0.78), ("A", 0.27, 0.78, 0.22, 0.0, 180.0))),
    "p": (0.56, (("S", 0.06, 0.32, 0.06, 1.22), ("A", 0.28, 0.54, 0.22, 180.0, 360.0), ("S", 0.50, 0.54, 0.50, 0.78), ("A", 0.28, 0.78, 0.22, 0.0, 180.0))),
    "q": (0.56, (("S", 0.50, 0.32, 0.50, 1.22), ("A", 0.28, 0.54, 0.22, 180.0, 360.0), ("S", 0.06, 0.54, 0.06, 0.78), ("A", 0.28, 0.78, 0.22, 0.0, 180.0))),
    "r": (0.38, (("S", 0.06, 0.32, 0.06, 1.0), ("A", 0.24, 0.50, 0.18, 180.0, 305.0))),
    "s": (0.48, (("A", 0.24, 0.48, 0.16, 108.0, 335.0), ("S", 0.19, 0.632, 0.292, 0.678), ("A", 0.24, 0.83, 0.17, -72.0, 155.0))),
    "t": (0.38, (("S", 0.16, 0.08, 0.16, 0.86), ("A", 0.30, 0.86, 0.14, 90.0, 180.0), ("S", 0.04, 0.34, 0.33, 0.34))),
    "u": (0.54, (("S", 0.06, 0.32, 0.06, 0.79), ("A", 0.27, 0.79, 0.21, 0.0, 180.0), ("S", 0.48, 0.32, 0.48, 1.0))),
    "v": (0.52, (("S", 0.04, 0.32, 0.26, 1.0), ("S", 0.26, 1.0, 0.48, 0.32))),
    "w": (0.74, (("S", 0.04, 0.32, 0.20, 1.0), ("S", 0.20, 1.0, 0.37, 0.44), ("S", 0.37, 0.44, 0.54, 1.0), ("S", 0.54, 1.0, 0.70, 0.32))),
    "x": (0.50, (("S", 0.05, 0.32, 0.45, 1.0), ("S", 0.45, 0.32, 0.05, 1.0))),
    "y": (0.52, (("S", 0.04, 0.32, 0.26, 0.98), ("S", 0.48, 0.32, 0.16, 1.22))),
    "z": (0.48, (("S", 0.04, 0.32, 0.44, 0.32), ("S", 0.44, 0.32, 0.04, 1.0), ("S", 0.04, 1.0, 0.44, 1.0))),
    # Space & Technical Punctuation / Engineering Symbols
    " ": (0.36, ()),
    "-": (0.44, (("S", 0.06, 0.52, 0.38, 0.52),)),
    "/": (0.46, (("S", 0.40, 0.0, 0.06, 1.0),)),
    ".": (0.22, (("D", 0.11, 0.95, 0.025),)),
    ",": (0.24, (("D", 0.13, 0.94, 0.02), ("S", 0.14, 0.95, 0.08, 1.12))),
    ":": (0.22, (("D", 0.11, 0.38, 0.025), ("D", 0.11, 0.92, 0.025))),
    "+": (0.56, (("S", 0.06, 0.52, 0.50, 0.52), ("S", 0.28, 0.30, 0.28, 0.74))),
    "=": (0.56, (("S", 0.06, 0.38, 0.50, 0.38), ("S", 0.06, 0.66, 0.50, 0.66))),
    "_": (0.56, (("S", 0.04, 1.04, 0.52, 1.04),)),
    "(": (0.38, (("A", 0.66, 0.52, 0.58, 124.0, 236.0),)),
    ")": (0.38, (("A", -0.28, 0.52, 0.58, -56.0, 56.0),)),
    "[": (0.30, (("S", 0.24, 0.0, 0.08, 0.0), ("S", 0.08, 0.0, 0.08, 1.02), ("S", 0.08, 1.02, 0.24, 1.02))),
    "]": (0.30, (("S", 0.06, 0.0, 0.22, 0.0), ("S", 0.22, 0.0, 0.22, 1.02), ("S", 0.06, 1.02, 0.22, 1.02))),
    "#": (0.62, (("S", 0.20, 0.04, 0.14, 0.96), ("S", 0.48, 0.04, 0.42, 0.96), ("S", 0.06, 0.34, 0.56, 0.34), ("S", 0.04, 0.68, 0.54, 0.68))),
    "%": (0.74, (("A", 0.17, 0.18, 0.13, 0.0, 360.0), ("S", 0.13, 0.98, 0.61, 0.02), ("A", 0.57, 0.82, 0.13, 0.0, 360.0))),
    "\u00b0": (0.34, (("A", 0.17, 0.16, 0.12, 0.0, 360.0),)),  # ° degree
    "\u00b1": (0.56, (("S", 0.06, 0.44, 0.50, 0.44), ("S", 0.28, 0.22, 0.28, 0.66), ("S", 0.06, 0.90, 0.50, 0.90))),  # ± plus-minus
    "\u00d7": (0.52, (("S", 0.08, 0.30, 0.44, 0.74), ("S", 0.44, 0.30, 0.08, 0.74))),  # × multiplication
    "\u00b5": (0.58, (("S", 0.08, 0.32, 0.08, 1.22), ("A", 0.29, 0.79, 0.21, 0.0, 180.0), ("S", 0.50, 0.32, 0.50, 1.0))),  # µ micro
    "\u03bc": (0.58, (("S", 0.08, 0.32, 0.08, 1.22), ("A", 0.29, 0.79, 0.21, 0.0, 180.0), ("S", 0.50, 0.32, 0.50, 1.0))),  # μ Greek mu alias
    "\u03a9": (0.68, (("A", 0.34, 0.36, 0.30, 125.0, 415.0), ("S", 0.168, 0.606, 0.24, 0.98), ("S", 0.04, 0.98, 0.24, 0.98), ("S", 0.512, 0.606, 0.44, 0.98), ("S", 0.44, 0.98, 0.64, 0.98))),  # Ω Ohm
    "\u2126": (0.68, (("A", 0.34, 0.36, 0.30, 125.0, 415.0), ("S", 0.168, 0.606, 0.24, 0.98), ("S", 0.04, 0.98, 0.24, 0.98), ("S", 0.512, 0.606, 0.44, 0.98), ("S", 0.44, 0.98, 0.64, 0.98))),  # Ω Ohm sign alias
    "!": (0.24, (("S", 0.12, 0.0, 0.12, 0.70), ("D", 0.12, 0.95, 0.025))),
    "?": (0.52, (("A", 0.26, 0.22, 0.22, 195.0, 405.0), ("S", 0.415, 0.375, 0.26, 0.56), ("S", 0.26, 0.56, 0.26, 0.72), ("D", 0.26, 0.95, 0.025))),
}

# Proportional optical kerning adjustments (in cap-height units) for common industrial glyph pairs
_VECTOR_FONT_KERNING: dict[tuple[str, str], float] = {
    ("A", "V"): -0.07, ("V", "A"): -0.07,
    ("A", "W"): -0.06, ("W", "A"): -0.06,
    ("A", "T"): -0.06, ("T", "A"): -0.06,
    ("A", "Y"): -0.06, ("Y", "A"): -0.06,
    ("L", "T"): -0.07, ("L", "V"): -0.07, ("L", "Y"): -0.07, ("L", "W"): -0.05,
    ("P", "A"): -0.06, ("F", "A"): -0.06,
    ("P", "."): -0.06, ("F", "."): -0.06, ("T", "."): -0.06, ("V", "."): -0.06, ("Y", "."): -0.06,
    ("T", "o"): -0.05, ("T", "r"): -0.05, ("T", "e"): -0.05, ("T", "a"): -0.05,
    ("V", "o"): -0.05, ("W", "o"): -0.04, ("Y", "o"): -0.05,
    ("7", "."): -0.06, ("1", "1"): -0.04,
    ("/", "A"): -0.06, ("A", "/"): -0.04, ("/", "4"): -0.05, ("/", "P"): -0.03,
    ("B", "A"): -0.02, ("P", "G"): -0.02, ("R", "/"): -0.03,
}


def _try_rasterize_ttf_text(
    text: str,
    box_h: int,
    box_w: int,
    padding: float,
    ttf_path: str | None = None,
) -> np.ndarray | None:
    """Optional Pillow TTF fast-path when caller sets `opts={'use_ttf': True}` and PIL+TTF exist."""
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore  # noqa: PLC0415
    except Exception:
        return None

    candidates: list[str] = []
    if ttf_path:
        candidates.append(str(ttf_path))
    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for fname in ("bahnschrift.ttf", "consolab.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"):
        candidates.append(os.path.join(win_fonts, fname))
        candidates.append(os.path.join("/usr/share/fonts/truetype/dejavu", fname))
        candidates.append(os.path.join("/usr/share/fonts/truetype/liberation", fname))

    font_file = next((p for p in candidates if os.path.isfile(p)), None)
    if font_file is None:
        return None

    pad = float(np.clip(padding, 0.02, 0.35))
    ss = 2
    sh, sw = max(4, box_h * ss), max(4, box_w * ss)
    inner_w = max(2, int(round(sw * (1.0 - 2.0 * pad))))
    inner_h = max(2, int(round(sh * (1.0 - 2.0 * pad))))

    try:
        ref_size = max(12, inner_h)
        font = ImageFont.truetype(font_file, size=ref_size)
        probe = Image.new("L", (16, 16), 0)
        pdraw = ImageDraw.Draw(probe)
        bb = pdraw.textbbox((0, 0), text, font=font)
        tw = max(1, bb[2] - bb[0])
        th = max(1, bb[3] - bb[1])
        scale = min(inner_w / float(tw), inner_h / float(th))
        final_size = max(8, int(round(ref_size * scale)))
        font = ImageFont.truetype(font_file, size=final_size)
        bb = pdraw.textbbox((0, 0), text, font=font)
        tw = max(1, bb[2] - bb[0])
        th = max(1, bb[3] - bb[1])

        canvas = Image.new("L", (sw, sh), 0)
        draw = ImageDraw.Draw(canvas)
        ox = (sw - tw) * 0.5 - bb[0]
        oy = (sh - th) * 0.5 - bb[1]
        draw.text((ox, oy), text, fill=255, font=font)
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BILINEAR)
        out_img = canvas.resize((box_w, box_h), resample=resample)
        return np.clip(np.asarray(out_img, dtype=np.float32) / np.float32(255.0), 0.0, 1.0)
    except Exception:
        return None


def _rasterize_stencil_text(
    text: str,
    box_h: int,
    box_w: int,
    padding: float = 0.14,
    frame: bool = False,
    opts: dict[str, Any] | None = None,
) -> np.ndarray:
    """Rasterize razor-sharp industrial DIN vector text into a float32 `(box_h, box_w)` mask in `[0, 1]`.

    Uses pure-NumPy analytic signed-distance evaluation (`_sdf_segment_2d`, `_sdf_arc_2d`)
    with proportional kerning and smooth `1.0 px` analytic anti-aliasing by default (zero
    external dependencies — identical macro-clean curves in Blender 5.2 embedded Python 3.13
    without PIL and in System Python 3.11).

    When ``opts={"use_ttf": True}`` is requested and Pillow + a system TTF font are installed,
    uses the optional supersampled TTF fast-path and falls back cleanly to analytic SDF otherwise.
    """
    opt = dict(opts or {})
    s = str(text or "")
    if opt.get("uppercase", False):
        s = s.upper()
    if not s:
        return np.zeros((box_h, box_w), dtype=np.float32)

    out = None
    if bool(opt.get("use_ttf", False)):
        out = _try_rasterize_ttf_text(s, box_h, box_w, padding=padding, ttf_path=opt.get("ttf_path"))

    if out is None:
        # Pure-NumPy analytic SDF vector stroke renderer (deterministic default)
        tracking = float(opt.get("tracking", 0.14))
        stroke_ratio = float(np.clip(opt.get("stroke_weight", 0.062), 0.025, 0.14))

        # Layout glyph x-origins with proportional advances + optical pair kerning
        glyph_placements: list[tuple[float, tuple[tuple[Any, ...], ...], float]] = []
        cursor = 0.0
        has_descender = False
        prev_ch: str | None = None
        for ch in s:
            entry = _VECTOR_FONT_DIN.get(ch)
            if entry is None:
                entry = _VECTOR_FONT_DIN.get(ch.upper(), _VECTOR_FONT_DIN[" "])
            adv, prims = entry
            if prev_ch is not None:
                kern = _VECTOR_FONT_KERNING.get((prev_ch, ch), 0.0)
                cursor += tracking + kern
            if ch in ("g", "j", "p", "q", "y", "\u00b5", "\u03bc", ",", "Q"):
                has_descender = True
            glyph_placements.append((cursor, prims, adv))
            cursor += adv
            prev_ch = ch

        total_w = max(0.25, cursor)
        y_min_g = -stroke_ratio
        y_max_g = (1.22 if has_descender else 1.0) + stroke_ratio
        x_min_g = -stroke_ratio
        x_max_g = total_w + stroke_ratio
        span_x = max(1e-4, x_max_g - x_min_g)
        span_y = max(1e-4, y_max_g - y_min_g)

        pad = float(np.clip(padding, 0.02, 0.35))
        if frame:
            pad = max(pad, 0.12)
        inner_w = max(2.0, float(box_w) * (1.0 - 2.0 * pad))
        inner_h = max(2.0, float(box_h) * (1.0 - 2.0 * pad))
        scale_px = min(inner_w / span_x, inner_h / span_y)

        draw_w_px = span_x * scale_px
        draw_h_px = span_y * scale_px
        ox = 0.5 * (float(box_w) - draw_w_px) - x_min_g * scale_px
        oy = 0.5 * (float(box_h) - draw_h_px) - y_min_g * scale_px

        # Analytic stroke half-width in pixels (floor to 0.58px so tiny stamps stay legible)
        half_w_px = max(0.58, stroke_ratio * scale_px)
        aa_half = np.float32(0.55)  # smooth 1.1px (~1.0px) analytic anti-aliasing band
        inv_scale = np.float32(1.0 / max(scale_px, 1e-6))
        scale_f = np.float32(scale_px)

        min_dist_px = np.full((box_h, box_w), np.float32(1e6), dtype=np.float32)
        margin_px = int(math.ceil(half_w_px + 2.5))

        for gx0, prims, adv in glyph_placements:
            if not prims:
                continue
            # Local pixel ROI for this glyph -> O(pixels_per_glyph), super fast at 1024px+
            px0 = max(0, int(math.floor(ox + (gx0 - 0.15) * scale_px)) - margin_px)
            px1 = min(box_w, int(math.ceil(ox + (gx0 + adv + 0.15) * scale_px)) + margin_px)
            py0 = max(0, int(math.floor(oy - 0.12 * scale_px)) - margin_px)
            py1 = min(box_h, int(math.ceil(oy + (1.28 if has_descender else 1.08) * scale_px)) + margin_px)
            if px1 <= px0 or py1 <= py0:
                continue

            xs = (np.arange(px0, px1, dtype=np.float32) + np.float32(0.5) - np.float32(ox)) * inv_scale - np.float32(gx0)
            ys = (np.arange(py0, py1, dtype=np.float32) + np.float32(0.5) - np.float32(oy)) * inv_scale
            gx_grid = xs[None, :]
            gy_grid = ys[:, None]

            g_dist = np.full((py1 - py0, px1 - px0), np.float32(1e6), dtype=np.float32)
            for prim in prims:
                ptype = prim[0]
                if ptype == "S":
                    d = _sdf_segment_2d(gx_grid, gy_grid, prim[1], prim[2], prim[3], prim[4])
                elif ptype == "A":
                    d = _sdf_arc_2d(gx_grid, gy_grid, prim[1], prim[2], prim[3], prim[4], prim[5])
                elif ptype == "D":
                    d = np.maximum(np.float32(0.0), np.hypot(gx_grid - np.float32(prim[1]), gy_grid - np.float32(prim[2])) - np.float32(prim[3]))
                else:
                    continue
                np.minimum(g_dist, d, out=g_dist)

            g_dist *= scale_f
            np.minimum(min_dist_px[py0:py1, px0:px1], g_dist, out=min_dist_px[py0:py1, px0:px1])

        sd_px = min_dist_px - np.float32(half_w_px)
        out = np.float32(1.0) - _smoothstep(-float(aa_half), float(aa_half), sd_px)

    if frame:
        # Analytic anti-aliased crisp rectangular frame
        yy_f, xx_f = np.mgrid[0:box_h, 0:box_w].astype(np.float32)
        xx_f += np.float32(0.5)
        yy_f += np.float32(0.5)
        bw = max(1.0, min(box_h, box_w) * 0.045)
        m_y = max(1.5, box_h * 0.04 + 0.5 * bw)
        m_x = max(1.5, box_w * 0.03 + 0.5 * bw)
        cx_f = 0.5 * box_w
        cy_f = 0.5 * box_h
        hx = max(1.0, cx_f - m_x)
        hy = max(1.0, cy_f - m_y)
        qx = np.abs(xx_f - np.float32(cx_f)) - np.float32(hx)
        qy = np.abs(yy_f - np.float32(cy_f)) - np.float32(hy)
        box_sd = np.hypot(np.maximum(qx, np.float32(0.0)), np.maximum(qy, np.float32(0.0))) + np.minimum(np.maximum(qx, qy), np.float32(0.0))
        frame_sd = np.abs(box_sd) - np.float32(0.5 * bw)
        frame_alpha = np.float32(1.0) - _smoothstep(-0.55, 0.55, frame_sd)
        out = np.maximum(out, frame_alpha)

    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def _rasterize_scale_ring(
    box_h: int,
    box_w: int,
    opts: dict[str, Any],
) -> np.ndarray:
    """Rasterize crisp analytic-AA graduated scale ticks (linear ruler or circular gauge/optic dial).

    Circular mode activates whenever ``opts.get("circular")`` is truthy OR ``opts.get("mode")``
    is ``"circular"`` / ``"dial"`` / ``"arc"``. Supports ``arc_deg`` (e.g. `270.0` gauge sweep),
    ``start_deg`` (e.g. `135.0` bottom-left start), ``major_ticks``, ``minor_per_major``,
    and optional ``bezel_ring`` (default `True`).
    """
    mode_str = str(opts.get("mode", "linear")).strip().lower()
    is_circular = bool(opts.get("circular", False)) or mode_str in ("circular", "dial", "arc", "radial")
    major_ticks = max(2, int(opts.get("major_ticks", 12 if is_circular else 8)))
    minor_per_major = max(1, int(opts.get("minor_per_major", 4)))

    if is_circular:
        yy, xx = np.mgrid[0:box_h, 0:box_w].astype(np.float32)
        xx += np.float32(0.5)
        yy += np.float32(0.5)
        cx = 0.5 * float(box_w)
        cy = 0.5 * float(box_h)
        rad_max = min(cx, cy) * 0.94
        dx = xx - np.float32(cx)
        dy = yy - np.float32(cy)
        r = np.hypot(dx, dy)

        arc_deg = float(np.clip(opts.get("arc_deg", 360.0), 10.0, 360.0))
        start_deg = float(opts.get("start_deg", 0.0))
        is_full_circle = arc_deg >= 359.5
        bezel_ring = bool(opts.get("bezel_ring", opts.get("ring", True)))

        start_rad = math.radians(start_deg)
        arc_rad = math.radians(360.0 if is_full_circle else arc_deg)
        total_ticks = major_ticks * minor_per_major
        step = arc_rad / float(total_ticks)

        ang = np.arctan2(dy, dx)
        rel = (ang - np.float32(start_rad)) % np.float32(2.0 * math.pi)
        if not is_full_circle:
            gap_mid = np.float32(0.5 * (arc_rad + 2.0 * math.pi))
            rel = np.where(rel > gap_mid, rel - np.float32(2.0 * math.pi), rel)
            idx = np.clip(np.rint(rel / np.float32(step)), 0.0, float(total_ticks)).astype(np.int32)
        else:
            idx = (np.rint(rel / np.float32(step)).astype(np.int32)) % total_ticks

        tick_ang = np.float32(start_rad) + idx.astype(np.float32) * np.float32(step)
        cos_t = np.cos(tick_ang)
        sin_t = np.sin(tick_ang)
        t_along = dx * cos_t + dy * sin_t
        t_perp = np.abs(-dx * sin_t + dy * cos_t)

        is_major = (idx % minor_per_major) == 0
        has_mid = (minor_per_major % 2 == 0) and (minor_per_major >= 2)
        is_mid = (~is_major) & ((idx % (minor_per_major // 2)) == 0) if has_mid else np.zeros_like(is_major)

        r_outer = np.float32(rad_max * 0.96)
        r_in_major = np.float32(rad_max * 0.72)
        r_in_mid = np.float32(rad_max * 0.80)
        r_in_minor = np.float32(rad_max * 0.85)
        r_in = np.where(is_major, r_in_major, np.where(is_mid, r_in_mid, r_in_minor))

        hw_major = np.float32(max(0.95, rad_max * 0.0145))
        hw_mid = np.float32(max(0.75, rad_max * 0.0100))
        hw_minor = np.float32(max(0.60, rad_max * 0.0072))
        half_w = np.where(is_major, hw_major, np.where(is_mid, hw_mid, hw_minor))

        d_rad = np.maximum(np.float32(0.0), np.maximum(r_in - t_along, t_along - r_outer))
        sd = np.hypot(t_perp, d_rad) - half_w

        if bezel_ring:
            ring_hw = np.float32(max(0.85, rad_max * 0.011))
            if is_full_circle:
                d_ring = np.abs(r - r_outer) - ring_hw
            else:
                d_ring = _sdf_arc_2d(xx, yy, cx, cy, float(r_outer), start_deg, start_deg + arc_deg) - ring_hw
            sd = np.minimum(sd, d_ring)

        if bool(opts.get("inner_ring", False)):
            in_ring_hw = np.float32(max(0.65, rad_max * 0.0075))
            if is_full_circle:
                d_in = np.abs(r - r_in_major) - in_ring_hw
            else:
                d_in = _sdf_arc_2d(xx, yy, cx, cy, float(r_in_major), start_deg, start_deg + arc_deg) - in_ring_hw
            sd = np.minimum(sd, d_in)

        out = np.float32(1.0) - _smoothstep(-0.55, 0.55, sd)
        return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)

    # Linear precision scale (f-stop / elevation / mil strip along horizontal or vertical long axis)
    horiz = box_w >= box_h
    L, S = (box_w, box_h) if horiz else (box_h, box_w)
    yy_l, xx_l = np.mgrid[0:S, 0:L].astype(np.float32)
    xx_l += np.float32(0.5)
    yy_l += np.float32(0.5)

    total_ticks = major_ticks * minor_per_major
    margin = max(2.0, float(L) * 0.04)
    span = max(1.0, float(L) - 2.0 * margin)
    step_x = span / float(total_ticks)

    base_thick = max(1.0, float(S) * 0.07)
    base_y = float(S) - 0.5 * base_thick
    sd_base = _sdf_segment_2d(xx_l, yy_l, margin, base_y, float(L) - margin, base_y) - np.float32(0.5 * base_thick)

    idx_l = np.clip(np.rint((xx_l - np.float32(margin)) / np.float32(step_x)), 0.0, float(total_ticks)).astype(np.int32)
    tick_x = np.float32(margin) + idx_l.astype(np.float32) * np.float32(step_x)
    dx_t = np.abs(xx_l - tick_x)

    is_major = (idx_l % minor_per_major) == 0
    has_mid = (minor_per_major % 2 == 0) and (minor_per_major >= 2)
    is_mid = (~is_major) & ((idx_l % (minor_per_major // 2)) == 0) if has_mid else np.zeros_like(is_major)

    y_bot = np.float32(float(S) - 0.5 * base_thick)
    y_top_maj = np.float32(max(1.0, float(S) - base_thick - float(S) * 0.72))
    y_top_mid = np.float32(max(1.0, float(S) - base_thick - float(S) * 0.50))
    y_top_min = np.float32(max(1.0, float(S) - base_thick - float(S) * 0.34))
    y_top = np.where(is_major, y_top_maj, np.where(is_mid, y_top_mid, y_top_min))

    hw_maj = np.float32(max(0.70, float(L) * 0.0042))
    hw_mid = np.float32(max(0.58, float(L) * 0.0030))
    hw_min = np.float32(max(0.50, float(L) * 0.0022))
    hw_l = np.where(is_major, hw_maj, np.where(is_mid, hw_mid, hw_min))

    dy_t = np.maximum(np.float32(0.0), np.maximum(y_top - yy_l, yy_l - y_bot))
    sd_ticks = np.hypot(dx_t, dy_t) - hw_l
    sd_lin = np.minimum(sd_base, sd_ticks)

    strip = np.float32(1.0) - _smoothstep(-0.55, 0.55, sd_lin)
    out = strip if horiz else strip.T
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def _rasterize_hazard_chevrons(box_h: int, box_w: int, opts: dict[str, Any]) -> np.ndarray:
    """Rasterize crisp diagonal industrial hazard/caution chevron stripes."""
    stripes = max(2, int(opts.get("stripes", 8)))
    duty = float(np.clip(opts.get("duty", 0.5), 0.15, 0.85))
    angle = math.radians(float(opts.get("angle_deg", 45.0)))
    border = bool(opts.get("border", True))

    yy, xx = np.mgrid[0:box_h, 0:box_w].astype(np.float32)
    scale = float(max(box_w, box_h)) / float(stripes)
    proj = (xx * math.cos(angle) + yy * math.sin(angle)) / max(scale, 1.0)
    phase = proj - np.floor(proj)
    # Anti-aliased stripe edge
    aa_w = max(0.015, 1.2 / max(scale, 2.0))
    mask = _smoothstep(0.0, aa_w, phase) * (np.float32(1.0) - _smoothstep(duty - aa_w, duty, phase))

    if border:
        bh = max(1, int(round(min(box_h, box_w) * 0.08)))
        mask[:bh, :] = 1.0
        mask[box_h - bh :, :] = 1.0
    return np.clip(mask, 0.0, 1.0).astype(np.float32, copy=False)


def _rasterize_reticle(box_h: int, box_w: int, opts: dict[str, Any]) -> np.ndarray:
    """Rasterize a precision optical reticle crosshair with concentric calibration rings & mil-dots."""
    yy, xx = np.mgrid[0:box_h, 0:box_w].astype(np.float32)
    cx, cy = (box_w - 1) * 0.5, (box_h - 1) * 0.5
    rad = min(cx, cy) * 0.92
    dx, dy = xx - cx, yy - cy
    r = np.hypot(dx, dy)
    lw = max(0.9, rad * float(opts.get("line_width", 0.025)))

    outer_ring = np.abs(r - rad * 0.86) <= lw
    inner_ring = np.abs(r - rad * 0.36) <= lw * 0.8
    # Cardinal crosshair bars with clean center gap
    h_bar = (np.abs(dy) <= lw * 0.85) & (np.abs(dx) >= rad * 0.14) & (np.abs(dx) <= rad * 0.98)
    v_bar = (np.abs(dx) <= lw * 0.85) & (np.abs(dy) >= rad * 0.14) & (np.abs(dy) <= rad * 0.98)
    center_dot = r <= lw * 1.15
    # Mil-dot hash ticks along axes
    mil = np.zeros((box_h, box_w), dtype=bool)
    for frac in (0.26, 0.52, 0.68):
        pos = rad * frac
        mil |= (np.abs(np.abs(dx) - pos) <= lw * 0.65) & (np.abs(dy) <= rad * 0.07)
        mil |= (np.abs(np.abs(dy) - pos) <= lw * 0.65) & (np.abs(dx) <= rad * 0.07)

    out = (outer_ring | inner_ring | h_bar | v_bar | center_dot | mil).astype(np.float32)
    p = np.pad(out, ((1, 1), (1, 1)), mode="constant")
    aa = np.float32(0.56) * p[1:-1, 1:-1] + np.float32(0.11) * (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:])
    return np.clip(aa * np.float32(1.12), 0.0, 1.0).astype(np.float32, copy=False)


def _rasterize_warning_arrow(box_h: int, box_w: int, opts: dict[str, Any]) -> np.ndarray:
    """Rasterize a crisp industrial directional arrow / alignment triangle."""
    direction = str(opts.get("direction", "right")).strip().lower()
    yy, xx = np.mgrid[0:box_h, 0:box_w].astype(np.float32)
    u = (xx + 0.5) / float(max(1, box_w))
    v = (yy + 0.5) / float(max(1, box_h))

    if direction == "left":
        u = 1.0 - u
    elif direction == "up":
        u, v = 1.0 - v, u
    elif direction == "down":
        u, v = v, u

    # Arrow shaft + triangular head pointing toward +u
    shaft = (u >= 0.08) & (u <= 0.58) & (np.abs(v - 0.5) <= 0.16)
    head = (u >= 0.54) & (u <= 0.94) & (np.abs(v - 0.5) <= 0.42 * np.clip((0.94 - u) / 0.40, 0.0, 1.0))
    out = (shaft | head).astype(np.float32)
    p = np.pad(out, ((1, 1), (1, 1)), mode="constant")
    aa = np.float32(0.56) * p[1:-1, 1:-1] + np.float32(0.11) * (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:])
    return np.clip(aa * np.float32(1.12), 0.0, 1.0).astype(np.float32, copy=False)


def stamp_technical_decal(
    maps: dict[str, np.ndarray],
    kind: str,
    uv_box: tuple[float, float, float, float] = (0.1, 0.1, 0.9, 0.3),
    text: str = "PX-042",
    color: tuple[float, float, float] = (0.88, 0.86, 0.80),
    opacity: float = 0.92,
    wear_chipping: float = 0.75,
    engrave_depth: float = 0.0,
    roughness: float = 0.42,
    metalness: float = 0.0,
    opts: dict[str, Any] | None = None,
    uv_space: bool = True,
    seed: int = 73,
) -> dict[str, np.ndarray]:
    """Stamp a crisp procedural industrial stencil or engraved marking onto PBR maps.

    Supported ``kind`` values:
      - ``"serial_text"`` (alias ``"text"``): crisp built-in stencil lettering (e.g. ``"OPT-042"``)
      - ``"scale_ring"`` (aliases ``"graduated_scale"``, ``"dial"``): linear or circular tick dial
      - ``"hazard_chevrons"`` (alias ``"chevron"``): diagonal caution stripes
      - ``"reticle"`` (alias ``"crosshair"``): concentric optical reticle & mil-dots
      - ``"warning_arrow"`` (alias ``"arrow"``): directional industrial arrow

    When ``maps`` contains ``"wear_mask"`` and ``wear_chipping > 0``, paint chips cleanly off
    the stencil along worn edges! When ``engrave_depth != 0``, tangent-space micro-normal
    depth is blended via RNM (negative = laser-engraved groove, positive = raised silk-screen).
    Updates/accumulates ``maps["stencil_mask"]`` `(H, W)` float32 in `[0, 1]`.
    """
    out = dict(maps)
    ref = out.get("albedo") if out.get("albedo") is not None else out.get("normal")
    if ref is None:
        ref = out.get("roughness") if out.get("roughness") is not None else out.get("ao")
    if ref is None:
        raise ValueError("maps must contain at least one 2D/3D PBR map")
    shape = (int(ref.shape[0]), int(ref.shape[1]))

    y0, y1, x0, x1 = _uv_box_to_slices(uv_box, shape, uv_space=uv_space)
    box_h = max(1, y1 - y0)
    box_w = max(1, x1 - x0)
    opt = dict(opts or {})

    k = str(kind).strip().lower()
    if k in ("serial_text", "text", "stencil_text"):
        raw_mask = _rasterize_stencil_text(
            text=text,
            box_h=box_h,
            box_w=box_w,
            padding=float(opt.get("padding", 0.14)),
            frame=bool(opt.get("frame", False)),
            opts=opt,
        )
    elif k in ("scale_ring", "graduated_scale", "dial", "ticks"):
        raw_mask = _rasterize_scale_ring(box_h, box_w, opt)
    elif k in ("hazard_chevrons", "chevron", "hazard"):
        raw_mask = _rasterize_hazard_chevrons(box_h, box_w, opt)
    elif k in ("reticle", "crosshair"):
        raw_mask = _rasterize_reticle(box_h, box_w, opt)
    elif k in ("warning_arrow", "arrow"):
        raw_mask = _rasterize_warning_arrow(box_h, box_w, opt)
    else:
        raise ValueError(
            f"Unknown technical decal kind {kind!r}; expected one of: "
            "serial_text, scale_ring, hazard_chevrons, reticle, warning_arrow"
        )

    alpha = raw_mask * np.float32(np.clip(opacity, 0.0, 1.0))

    # Edge-wear chipping eats through painted decals along worn edges
    wc = float(np.clip(wear_chipping, 0.0, 1.5))
    if wc > 1e-6 and out.get("wear_mask") is not None:
        wm_full = _to_gray_f32(out["wear_mask"], shape=shape)
        wm_box = wm_full[y0:y1, x0:x1]
        chip_n = _tileable_fbm_noise((box_h, box_w), seed=int(seed) + 911, octaves=((6, 6, 0.5), (18, 18, 0.5)))
        chip_cut = _smoothstep(0.18, 0.55, wm_box * (np.float32(0.70) + np.float32(0.75) * chip_n))
        alpha = alpha * np.clip(np.float32(1.0) - np.float32(wc) * chip_cut, 0.0, 1.0)

    alpha = np.clip(alpha, 0.0, 1.0).astype(np.float32, copy=False)

    # Blend albedo, roughness, metalness
    if out.get("albedo") is not None:
        albedo = _to_rgb_f32(out["albedo"], shape=shape).copy()
        col_rgb = np.array(color[:3], dtype=np.float32).reshape(1, 1, 3)
        a3 = alpha[..., None]
        albedo[y0:y1, x0:x1] = np.clip(albedo[y0:y1, x0:x1] * (np.float32(1.0) - a3) + col_rgb * a3, 0.0, 1.0)
        out["albedo"] = albedo

    if out.get("roughness") is not None:
        r_map = _to_gray_f32(out["roughness"], shape=shape).copy()
        r_map[y0:y1, x0:x1] = np.clip(
            r_map[y0:y1, x0:x1] * (np.float32(1.0) - alpha) + np.float32(roughness) * alpha,
            0.02,
            0.99,
        )
        out["roughness"] = r_map

    if out.get("metalness") is not None:
        m_map = _to_gray_f32(out["metalness"], shape=shape).copy()
        m_map[y0:y1, x0:x1] = np.clip(
            m_map[y0:y1, x0:x1] * (np.float32(1.0) - alpha) + np.float32(metalness) * alpha,
            0.0,
            1.0,
        )
        out["metalness"] = m_map

    # Optional laser-engraved / raised micro-normal perturbation via RNM
    ed = float(engrave_depth)
    if abs(ed) > 1e-6:
        nrm = _to_rgb_f32(out.get("normal"), shape=shape, default=(0.5, 0.5, 1.0)).copy()
        # Use raw_mask for physical engraving (laser etch survives even if paint wears!)
        etch_h = raw_mask * np.float32(ed)
        detail_nrm = _height_mm_to_tangent_normal(etch_h, mm_per_px_x=0.25, mm_per_px_y=0.25, strength=1.0)
        nrm[y0:y1, x0:x1] = _blend_normals_rnm(nrm[y0:y1, x0:x1], detail_nrm)
        out["normal"] = nrm
        if ed < 0.0 and out.get("ao") is not None:
            ao_map = _to_gray_f32(out["ao"], shape=shape).copy()
            ao_map[y0:y1, x0:x1] = np.clip(
                ao_map[y0:y1, x0:x1] * (np.float32(1.0) - np.float32(min(0.45, abs(ed) * 0.45)) * raw_mask),
                0.0,
                1.0,
            )
            out["ao"] = ao_map

    # Record accumulated chipped stencil mask
    prev_stencil = _to_gray_f32(out.get("stencil_mask"), shape=shape, default=0.0).copy()
    prev_stencil[y0:y1, x0:x1] = np.maximum(prev_stencil[y0:y1, x0:x1], alpha)
    out["stencil_mask"] = prev_stencil
    return out


# ---------------------------------------------------------------------------
# Engine-Aware PBR Texture Set Exporter (via kit/core/export_profiles.py)
# ---------------------------------------------------------------------------

def _save_single_engine_set(
    maps: dict[str, np.ndarray],
    target_dir: str,
    clean_name: str,
    profile_name: str,
) -> dict[str, Any]:
    prof = export_profiles.get_profile(profile_name)
    os.makedirs(target_dir, exist_ok=True)

    albedo = maps["albedo"]
    roughness = maps["roughness"]
    metalness = maps["metalness"]
    normal_gl = maps["normal"]
    ao = maps.get("ao")
    if ao is None:
        ao = np.ones(roughness.shape[:2], dtype=np.float32)

    written: dict[str, str] = {}
    written["albedo"] = _write_png_u8(os.path.join(target_dir, f"{clean_name}_albedo.png"), albedo)

    # Quantize tangent normal to 8-bit before Y-swizzle so +Y / -Y pairs are bit-exact (G_+Y + G_-Y == 255)
    nrm_arr = np.asarray(normal_gl)
    if nrm_arr.dtype != np.uint8:
        nf = nrm_arr.astype(np.float32)
        if nf.size and float(np.nanmax(nf)) <= 1.001:
            nf = nf * 255.0
        nrm_u8 = np.clip(np.rint(nf), 0, 255).astype(np.uint8)
    else:
        nrm_u8 = nrm_arr
    normal_out = export_profiles.swizzle_normal_y(nrm_u8, from_y="+Y", to_y=prof.normal_y)
    written["normal"] = _write_png_u8(os.path.join(target_dir, f"{clean_name}_normal.png"), normal_out)

    if prof.separate_pbr_maps or prof.orm_packing is None:
        # Roblox Studio: separate RoughnessMap, MetalnessMap, and AO
        written["roughness"] = _write_png_u8(os.path.join(target_dir, f"{clean_name}_roughness.png"), roughness)
        written["metalness"] = _write_png_u8(os.path.join(target_dir, f"{clean_name}_metalness.png"), metalness)
        written["ao"] = _write_png_u8(os.path.join(target_dir, f"{clean_name}_ao.png"), ao)
    elif prof.name == "unity":
        # Unity URP/HDRP MaskMap / MetallicSmoothness (RGBA: R=Metalness, G=AO, B=Detail, A=Smoothness)
        mask_map = export_profiles.pack_orm_channels(ao, roughness, metalness, profile="unity", as_uint8=True)
        written["metallic_smoothness"] = _write_png_u8(
            os.path.join(target_dir, f"{clean_name}_metallic_smoothness.png"), mask_map
        )
        written["ao"] = _write_png_u8(os.path.join(target_dir, f"{clean_name}_ao.png"), ao)
    else:
        # Godot 4 / Unreal Engine 5: glTF 2.0 ORM RGB (R=AO, G=Roughness, B=Metalness)
        orm = export_profiles.pack_orm_channels(ao, roughness, metalness, profile=prof, as_uint8=True)
        written["orm"] = _write_png_u8(os.path.join(target_dir, f"{clean_name}_orm.png"), orm)

    return {
        "engine": prof.name,
        "normal_y": prof.normal_y,
        "orm_packing": dict(prof.orm_packing) if prof.orm_packing else None,
        "separate_pbr_maps": bool(prof.separate_pbr_maps),
        "out_dir": os.path.abspath(target_dir),
        "files": written,
    }


def save_smart_pbr_set(
    maps: dict[str, np.ndarray],
    out_dir: str,
    name: str,
    engine: str = "all",
) -> dict[str, Any]:
    """Save composed smart PBR maps formatted for Roblox, Godot 4, Unreal 5, Unity, or all engines.

    Uses ``kit/core/export_profiles.py`` for canonical channel packing and normal-Y swizzling:
      - ``roblox``  : separate albedo, +Y normal, roughness, metalness, ao
      - ``godot4``  : albedo, +Y normal, RGB ORM (R=AO, G=Roughness, B=Metalness)
      - ``unreal5`` : albedo, -Y DirectX normal, RGB ORM (R=AO, G=Roughness, B=Metalness)
      - ``unity``   : albedo, +Y normal, RGBA MetallicSmoothness/MaskMap (R=Metal, G=AO, B=1, A=1-Rough), ao
      - ``all``     : writes all four engine sets into ``out_dir/{roblox,godot4,unreal5,unity}/``
    """
    clean_name = export_profiles._clean_base_name(name)
    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)

    eng_key = str(engine or "all").strip().lower()
    if eng_key == "all":
        engines = ("roblox", "godot4", "unreal5", "unity")
        results = {}
        for eng in engines:
            results[eng] = _save_single_engine_set(maps, os.path.join(abs_out, eng), clean_name, eng)
        return {
            "engine": "all",
            "name": clean_name,
            "out_dir": abs_out,
            "engines": results,
            "ok": True,
        }

    prof = export_profiles.get_profile(eng_key)
    res = _save_single_engine_set(maps, abs_out, clean_name, prof.name)
    res["name"] = clean_name
    res["ok"] = True
    return res


# ---------------------------------------------------------------------------
# Live Blender 5.2+ Cycles Principled BSDF Smart Material Builder
# ---------------------------------------------------------------------------

def _set_bsdf_input(bsdf, candidates: tuple[str, ...], value: Any) -> None:
    """Safely set a Principled BSDF socket across Blender 4.x / 5.2 naming conventions."""
    for sock_name in candidates:
        sock = bsdf.inputs.get(sock_name)
        if sock is not None:
            sock.default_value = value
            return


def _get_bsdf_input(bsdf, candidates: tuple[str, ...]):
    for sock_name in candidates:
        sock = bsdf.inputs.get(sock_name)
        if sock is not None:
            return sock
    return None


def _srgb_to_linear_channel(c: float) -> float:
    x = max(0.0, min(1.0, float(c)))
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def _srgb_to_linear_rgba(rgb: tuple[float, float, float]) -> tuple[float, float, float, float]:
    """Convert display/albedo sRGB triple (0..1) into Blender linear-scene RGBA."""
    return (
        _srgb_to_linear_channel(rgb[0]),
        _srgb_to_linear_channel(rgb[1]),
        _srgb_to_linear_channel(rgb[2]),
        1.0,
    )


def _load_blender_image(path: str, colorspace: str = "Non-Color"):
    img = bpy.data.images.load(os.path.abspath(path), check_existing=True)
    try:
        img.colorspace_settings.name = colorspace
    except Exception:
        pass
    return img


def _assign_material_to_objs(obj: Any, mat: Any) -> None:
    """Assign a Blender material cleanly to a single object, iterable of objects, or None."""
    if obj is None:
        return
    targets = list(obj) if isinstance(obj, (list, tuple)) else [obj]
    for o in targets:
        if o is None or getattr(o, "data", None) is None:
            continue
        if hasattr(o.data, "materials"):
            o.data.materials.clear()
            o.data.materials.append(mat)


def _detect_lathe_axis(first_obj: Any) -> str:
    """Infer the radial symmetry axis ('X', 'Y', or 'Z') of a turned cylinder/lens object."""
    if first_obj is None or not hasattr(first_obj, "dimensions"):
        return "Z"
    dx, dy, dz = (abs(float(first_obj.dimensions[i])) for i in range(3))
    # Two orthogonal dimensions nearly equal -> the third axis is the lathe axis.
    pairs = [
        ("Z", abs(dx - dy) / max(dx, dy, 1e-6)),
        ("Y", abs(dx - dz) / max(dx, dz, 1e-6)),
        ("X", abs(dy - dz) / max(dy, dz, 1e-6)),
    ]
    pairs.sort(key=lambda item: item[1])
    return pairs[0][0]


def _looks_like_turned_cylinder(first_obj: Any) -> bool:
    """Heuristic check for turned cylindrical/lens/dial geometry in brush_mode='auto'."""
    if first_obj is None or getattr(first_obj, "type", None) != "MESH":
        return False
    nm = str(getattr(first_obj, "name", "")).lower()
    cyl_tokens = ("lens", "barrel", "ring", "dial", "knob", "cylinder", "cyl", "collar", "bezel", "flange", "tube", "optic", "cap")
    if any(tok in nm for tok in cyl_tokens):
        return True
    dims = [abs(float(d)) for d in getattr(first_obj, "dimensions", (0.0, 0.0, 0.0))]
    if min(dims) <= 1e-6:
        return False
    # Two radial axes within 12% of each other and distinct from axial dimension
    pairs = [
        (abs(dims[0] - dims[1]) / max(dims[0], dims[1]), abs(dims[2] - 0.5 * (dims[0] + dims[1])) / max(dims)),
        (abs(dims[0] - dims[2]) / max(dims[0], dims[2]), abs(dims[1] - 0.5 * (dims[0] + dims[2])) / max(dims)),
        (abs(dims[1] - dims[2]) / max(dims[1], dims[2]), abs(dims[0] - 0.5 * (dims[1] + dims[2])) / max(dims)),
    ]
    best_rad_err, axial_diff = min(pairs, key=lambda p: p[0])
    if best_rad_err <= 0.12 and axial_diff >= 0.08:
        me = getattr(first_obj, "data", None)
        if me is not None and len(getattr(me, "polygons", ())) >= 16:
            return True
    return False


def _resolve_brush_mode(brush_mode: str, first_obj: Any, cfg: dict[str, Any]) -> str:
    """Resolve brush_mode ('auto'|'uv'|'radial_lathe'|'triplanar') to a concrete coordinate mode."""
    bm = str(brush_mode or "auto").strip().lower()
    if bm in ("uv", "radial_lathe", "triplanar"):
        return bm
    if bm != "auto":
        raise ValueError(f"Unknown brush_mode {brush_mode!r}; expected 'auto', 'uv', 'radial_lathe', or 'triplanar'")

    aniso = float(cfg.get("micro_grain_aniso", 1.0))
    gtype = str(cfg.get("grain_type", "auto")).strip().lower()
    has_uv = (
        first_obj is not None
        and getattr(first_obj, "data", None) is not None
        and bool(getattr(first_obj.data, "uv_layers", None))
    )
    if aniso > 1.8 and gtype in ("brushed", "auto") and _looks_like_turned_cylinder(first_obj):
        return "radial_lathe"
    if has_uv:
        return "uv"
    return "triplanar"


def _build_grain_coord_socket(
    nodes: Any,
    links: Any,
    tex_coord: Any,
    resolved_mode: str,
    first_obj: Any,
    cfg: dict[str, Any],
    scale_ref: float,
) -> tuple[Any, float]:
    """Build procedural micro-grain coordinate vector socket + appropriate scale multiplier.

    - ``uv``: clean UV coordinates (respects metric UVs and 1:1 Voronoi leatherette wraps).
    - ``radial_lathe``: concentric cylindrical tangent coordinates `(r*aniso, theta, axial*aniso)`
      so turned barrels, lenses, and bezels show realistic lathe brushing without World-Y smear.
    - ``triplanar``: object-space coordinates oriented cleanly to the dominant face normal axis
      so un-UV'd boxes/organic hulls never smear along a single world axis.
    """
    aniso = max(1.0, float(cfg.get("micro_grain_aniso", 1.0)))
    axis_u = str(cfg.get("brush_axis", "u")).strip().lower()

    if resolved_mode == "uv":
        mapping = nodes.new("ShaderNodeMapping")
        mapping.location = (-1040, -260)
        if aniso > 1.05:
            mapping.inputs["Scale"].default_value = (aniso, 1.0, 1.0) if axis_u == "v" else (1.0, aniso, 1.0)
        else:
            mapping.inputs["Scale"].default_value = (1.0, 1.0, 1.0)
        links.new(tex_coord.outputs["UV"], mapping.inputs["Vector"])
        return mapping.outputs["Vector"], 0.45

    if resolved_mode == "radial_lathe":
        lathe_axis = _detect_lathe_axis(first_obj)
        sep_p = nodes.new("ShaderNodeSeparateXYZ")
        sep_p.location = (-1180, -320)
        links.new(tex_coord.outputs["Object"], sep_p.inputs["Vector"])

        if lathe_axis == "Y":
            ra, rb, ax = sep_p.outputs["X"], sep_p.outputs["Z"], sep_p.outputs["Y"]
        elif lathe_axis == "X":
            ra, rb, ax = sep_p.outputs["Y"], sep_p.outputs["Z"], sep_p.outputs["X"]
        else:
            ra, rb, ax = sep_p.outputs["X"], sep_p.outputs["Y"], sep_p.outputs["Z"]

        # Radial distance r = hypot(ra, rb)
        comb_rad = nodes.new("ShaderNodeCombineXYZ")
        comb_rad.location = (-1060, -260)
        links.new(ra, comb_rad.inputs["X"])
        links.new(rb, comb_rad.inputs["Y"])
        rad_len = nodes.new("ShaderNodeVectorMath")
        rad_len.location = (-940, -240)
        rad_len.operation = "LENGTH"
        links.new(comb_rad.outputs["Vector"], rad_len.inputs[0])

        # Azimuth angle theta = atan2(rb, ra), scaled low so streaks wrap concentrically around the lathe axis
        theta = nodes.new("ShaderNodeMath")
        theta.location = (-1060, -400)
        theta.operation = "ARCTAN2"
        links.new(rb, theta.inputs[0])
        links.new(ra, theta.inputs[1])

        theta_scaled = nodes.new("ShaderNodeMath")
        theta_scaled.location = (-940, -400)
        theta_scaled.operation = "MULTIPLY"
        theta_scaled.inputs[1].default_value = 0.08 / max(1.0, math.sqrt(aniso))
        links.new(theta.outputs["Value"], theta_scaled.inputs[0])

        # Stretch r & axial by aniso so concentric turning grooves stay crisp across barrels & flat bezels
        r_mul = nodes.new("ShaderNodeMath")
        r_mul.location = (-840, -240)
        r_mul.operation = "MULTIPLY"
        r_mul.inputs[1].default_value = aniso
        links.new(rad_len.outputs["Value"], r_mul.inputs[0])

        ax_mul = nodes.new("ShaderNodeMath")
        ax_mul.location = (-840, -340)
        ax_mul.operation = "MULTIPLY"
        ax_mul.inputs[1].default_value = aniso
        links.new(ax, ax_mul.inputs[0])

        comb_lathe = nodes.new("ShaderNodeCombineXYZ")
        comb_lathe.location = (-740, -300)
        links.new(r_mul.outputs["Value"], comb_lathe.inputs["X"])
        links.new(theta_scaled.outputs["Value"], comb_lathe.inputs["Y"])
        links.new(ax_mul.outputs["Value"], comb_lathe.inputs["Z"])
        return comb_lathe.outputs["Vector"], (0.25 / max(scale_ref, 0.05))

    # Triplanar object-space mode: isotropic uses clean 3D Object coords; anisotropic swaps dominant normal axis
    if aniso <= 1.2:
        mapping = nodes.new("ShaderNodeMapping")
        mapping.location = (-1040, -260)
        mapping.inputs["Scale"].default_value = (1.0, 1.0, 1.0)
        links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
        return mapping.outputs["Vector"], (0.25 / max(scale_ref, 0.05))

    geo_tp = nodes.new("ShaderNodeNewGeometry")
    geo_tp.location = (-1240, -360)
    abs_n = nodes.new("ShaderNodeVectorMath")
    abs_n.location = (-1120, -360)
    abs_n.operation = "ABSOLUTE"
    links.new(geo_tp.outputs["Normal"], abs_n.inputs[0])
    sep_an = nodes.new("ShaderNodeSeparateXYZ")
    sep_an.location = (-1000, -360)
    links.new(abs_n.outputs["Vector"], sep_an.inputs["Vector"])

    # In-plane brushed mapping for Z-facing (XY plane) vs X/Y-facing (vertical walls)
    map_xy = nodes.new("ShaderNodeMapping")
    map_xy.location = (-1040, -220)
    map_xy.inputs["Scale"].default_value = (1.0, aniso, 1.0)
    links.new(tex_coord.outputs["Object"], map_xy.inputs["Vector"])

    map_wall = nodes.new("ShaderNodeMapping")
    map_wall.location = (-1040, -480)
    map_wall.inputs["Scale"].default_value = (1.0, 1.0, aniso)
    links.new(tex_coord.outputs["Object"], map_wall.inputs["Vector"])

    z_dom = nodes.new("ShaderNodeMapRange")
    z_dom.location = (-880, -360)
    z_dom.clamp = True
    z_dom.inputs["From Min"].default_value = 0.45
    z_dom.inputs["From Max"].default_value = 0.72
    links.new(sep_an.outputs["Z"], z_dom.inputs["Value"])

    mix_tp = nodes.new("ShaderNodeMix")
    mix_tp.data_type = "VECTOR"
    mix_tp.location = (-740, -280)
    links.new(z_dom.outputs["Result"], mix_tp.inputs["Factor"])
    links.new(map_wall.outputs["Vector"], mix_tp.inputs["A"])
    links.new(map_xy.outputs["Vector"], mix_tp.inputs["B"])
    return mix_tp.outputs["Result"], (0.25 / max(scale_ref, 0.05))


def apply_optical_baffle_material(obj: Any, name: str | None = None) -> Any:
    """Create and assign an ultra-dark matte optical black baffle material in Blender 5.2+.

    Designed for recessed lens barrels, viewfinder tunnels, and optical interior baffles
    where stray internal reflections must be suppressed:
      - Base Color: ``(0.012, 0.012, 0.012)`` (~1.2% reflectance optical black)
      - Roughness: ``0.94`` (diffuse matte flocking / anodized interior)
      - Specular IOR Level: ``0.08`` (minimal Fresnel glare)
      - Metallic / Coat: ``0.0``
    """
    if bpy is None:
        raise RuntimeError("apply_optical_baffle_material requires running inside Blender (bpy)")

    mat_name = name or "OpticalBaffle_MatteBlack"
    mat = bpy.data.materials.new(name=mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (360, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (60, 0)
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    _set_bsdf_input(bsdf, ("Base Color",), (0.012, 0.012, 0.012, 1.0))
    _set_bsdf_input(bsdf, ("Metallic",), 0.0)
    _set_bsdf_input(bsdf, ("Roughness",), 0.94)
    _set_bsdf_input(bsdf, ("Specular IOR Level", "Specular"), 0.08)
    _set_bsdf_input(bsdf, ("Coat Weight", "Clearcoat"), 0.0)
    _set_bsdf_input(bsdf, ("IOR",), 1.45)

    mat["pbr_preset"] = "optical_baffle"
    _assign_material_to_objs(obj, mat)
    return mat


def build_gradient_emissive_material(
    name: str,
    core_rgb: tuple[float, float, float] = (1.0, 0.85, 0.55),
    edge_rgb: tuple[float, float, float] = (0.95, 0.38, 0.08),
    strength: float = 7.5,
    obj: Any = None,
    blend: float = 0.35,
) -> Any:
    """Build a warm, clip-resistant gradient emissive material using ``LayerWeight(Facing)`` falloff.

    Center-facing lantern / filament cores glow brightly with ``core_rgb`` at full ``strength``,
    transitioning smoothly toward rich, saturated ``edge_rgb`` at softened rim intensity along
    grazing angles so glowing elements stay rich under AgX without flat white clipping.
    """
    if bpy is None:
        raise RuntimeError("build_gradient_emissive_material requires running inside Blender (bpy)")

    mat_name = str(name or "GradientEmissive_Mat")
    mat = bpy.data.materials.new(name=mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (620, 0)

    em = nodes.new("ShaderNodeEmission")
    em.location = (360, 0)
    links.new(em.outputs["Emission"], out.inputs["Surface"])

    lw = nodes.new("ShaderNodeLayerWeight")
    lw.name = "EmissiveFacingWeight"
    lw.location = (-360, 0)
    lw.inputs["Blend"].default_value = float(np.clip(blend, 0.05, 0.95))

    # Smooth Facing falloff curve (0 = luminous center core, 1 = rich warm grazing rim)
    fac_map = nodes.new("ShaderNodeMapRange")
    fac_map.location = (-140, 80)
    fac_map.clamp = True
    fac_map.inputs["From Min"].default_value = 0.04
    fac_map.inputs["From Max"].default_value = 0.92
    fac_map.inputs["To Min"].default_value = 0.0
    fac_map.inputs["To Max"].default_value = 1.0
    links.new(lw.outputs["Facing"], fac_map.inputs["Value"])

    mix_col = nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.name = "EmissiveGradientColor"
    mix_col.location = (110, 120)
    mix_col.inputs["A"].default_value = _srgb_to_linear_rgba(core_rgb)
    mix_col.inputs["B"].default_value = _srgb_to_linear_rgba(edge_rgb)
    links.new(fac_map.outputs["Result"], mix_col.inputs["Factor"])
    links.new(mix_col.outputs["Result"], em.inputs["Color"])

    # Soften intensity smoothly toward grazing silhouette rim to preserve warm saturation under AgX
    s_core = max(0.0, float(strength))
    str_map = nodes.new("ShaderNodeMapRange")
    str_map.name = "EmissiveGradientStrength"
    str_map.location = (110, -120)
    str_map.clamp = True
    str_map.inputs["From Min"].default_value = 0.0
    str_map.inputs["From Max"].default_value = 1.0
    str_map.inputs["To Min"].default_value = s_core
    str_map.inputs["To Max"].default_value = s_core * 0.36
    links.new(fac_map.outputs["Result"], str_map.inputs["Value"])
    links.new(str_map.outputs["Result"], em.inputs["Strength"])

    mat["pbr_preset"] = "gradient_emissive"
    mat["emissive_core_rgb"] = [float(c) for c in core_rgb[:3]]
    mat["emissive_edge_rgb"] = [float(c) for c in edge_rgb[:3]]
    mat["emissive_strength"] = s_core
    if obj is not None:
        _assign_material_to_objs(obj, mat)
    return mat


def _has_block_jitter_attribute(obj: Any) -> bool:
    """Return True if target object (or any object in an iterable) carries ``Col_BlockJitter``."""
    if obj is None:
        return False
    targets = list(obj) if isinstance(obj, (list, tuple)) else [obj]
    for o in targets:
        me = getattr(o, "data", None)
        if me is None:
            continue
        if hasattr(me, "color_attributes") and me.color_attributes.get("Col_BlockJitter") is not None:
            return True
        if hasattr(me, "attributes") and me.attributes.get("Col_BlockJitter") is not None:
            return True
    return False


def _wire_block_jitter_nodes(
    nodes: Any,
    links: Any,
    color_sock: Any,
    rough_sock: Any,
    bsdf: Any,
    default_rough: float = 0.5,
) -> None:
    """Wire optional ``Col_BlockJitter`` attribute (R=val_mult, G=0.5+warmth, B=0.5+rough_delta) into BSDF.

    Uses ``Red > 0.05`` presence gating so meshes lacking ``Col_BlockJitter`` (where Blender
    evaluates missing Color attributes to ``(0, 0, 0)``) pass color & roughness through untouched,
    regardless of whether ``apply_per_island_material_jitter`` runs before or after material assignment.
    """
    attr = nodes.new("ShaderNodeAttribute")
    attr.name = "BlockJitter_Attr"
    attr.attribute_name = "Col_BlockJitter"
    attr.location = (220, 560)

    sep = nodes.new("ShaderNodeSeparateColor")
    sep.name = "BlockJitter_Split"
    sep.location = (380, 560)
    links.new(attr.outputs["Color"], sep.inputs["Color"])

    # Presence flag: 1.0 when Col_BlockJitter exists (R ~ 0.94..1.06), 0.0 when missing (R == 0.0)
    present = nodes.new("ShaderNodeMath")
    present.name = "BlockJitter_Present"
    present.operation = "GREATER_THAN"
    present.location = (540, 680)
    present.inputs[1].default_value = 0.05
    links.new(sep.outputs["Red"], present.inputs[0])

    # Warmth shift: warmth = (G - 0.5) -> subtle RGB tint (R*(1+w), G, B*(1-w)) scaled by val_mult (R)
    warmth = nodes.new("ShaderNodeMath")
    warmth.operation = "SUBTRACT"
    warmth.location = (540, 540)
    warmth.inputs[1].default_value = 0.5
    links.new(sep.outputs["Green"], warmth.inputs[0])

    warm_r = nodes.new("ShaderNodeMath")
    warm_r.operation = "ADD"
    warm_r.location = (700, 620)
    warm_r.inputs[1].default_value = 1.0
    links.new(warmth.outputs["Value"], warm_r.inputs[0])

    warm_b = nodes.new("ShaderNodeMath")
    warm_b.operation = "SUBTRACT"
    warm_b.location = (700, 500)
    warm_b.inputs[0].default_value = 1.0
    links.new(warmth.outputs["Value"], warm_b.inputs[1])

    mul_r = nodes.new("ShaderNodeMath")
    mul_r.operation = "MULTIPLY"
    mul_r.location = (860, 620)
    links.new(sep.outputs["Red"], mul_r.inputs[0])
    links.new(warm_r.outputs["Value"], mul_r.inputs[1])

    mul_b = nodes.new("ShaderNodeMath")
    mul_b.operation = "MULTIPLY"
    mul_b.location = (860, 500)
    links.new(sep.outputs["Red"], mul_b.inputs[0])
    links.new(warm_b.outputs["Value"], mul_b.inputs[1])

    comb_tint = nodes.new("ShaderNodeCombineColor")
    comb_tint.location = (1020, 560)
    links.new(mul_r.outputs["Value"], comb_tint.inputs["Red"])
    links.new(sep.outputs["Red"], comb_tint.inputs["Green"])
    links.new(mul_b.outputs["Value"], comb_tint.inputs["Blue"])

    if color_sock is not None:
        mul_col = nodes.new("ShaderNodeMix")
        mul_col.data_type = "RGBA"
        mul_col.blend_type = "MULTIPLY"
        mul_col.name = "BlockJitter_ColorApply"
        mul_col.location = (1180, 400)
        links.new(present.outputs["Value"], mul_col.inputs["Factor"])
        links.new(color_sock, mul_col.inputs["A"])
        links.new(comb_tint.outputs["Color"], mul_col.inputs["B"])
        links.new(mul_col.outputs["Result"], bsdf.inputs["Base Color"])

    # Roughness offset: r_delta = (B - 0.5) * present -> add to roughness and clamp [0.01, 0.99]
    r_sub = nodes.new("ShaderNodeMath")
    r_sub.operation = "SUBTRACT"
    r_sub.location = (540, 380)
    r_sub.inputs[1].default_value = 0.5
    links.new(sep.outputs["Blue"], r_sub.inputs[0])

    r_gated = nodes.new("ShaderNodeMath")
    r_gated.operation = "MULTIPLY"
    r_gated.location = (700, 380)
    links.new(r_sub.outputs["Value"], r_gated.inputs[0])
    links.new(present.outputs["Value"], r_gated.inputs[1])

    r_add = nodes.new("ShaderNodeMath")
    r_add.name = "BlockJitter_RoughApply"
    r_add.operation = "ADD"
    r_add.use_clamp = True
    r_add.location = (1180, 180)
    if rough_sock is not None:
        links.new(rough_sock, r_add.inputs[0])
    else:
        r_add.inputs[0].default_value = float(default_rough)
    links.new(r_gated.outputs["Value"], r_add.inputs[1])
    links.new(r_add.outputs["Value"], bsdf.inputs["Roughness"])


def _wire_ar_crystal_output(nodes: Any, links: Any, bsdf: Any, out: Any) -> None:
    """Wire low-IOR AR sapphire/optical crystal thin-film grazing rim + ``LightPath(Is Shadow Ray)`` bypass."""
    lw = nodes.new("ShaderNodeLayerWeight")
    lw.name = "AR_LayerWeight"
    lw.location = (560, -280)
    lw.inputs["Blend"].default_value = 0.20

    # Grazing-only subtle cyan/violet anti-reflective interference tint (0 at normal incidence -> clear dark dial!)
    rim_fac = nodes.new("ShaderNodeMapRange")
    rim_fac.name = "AR_GrazingRimFactor"
    rim_fac.location = (740, -240)
    rim_fac.clamp = True
    rim_fac.inputs["From Min"].default_value = 0.52
    rim_fac.inputs["From Max"].default_value = 0.97
    rim_fac.inputs["To Min"].default_value = 0.0
    rim_fac.inputs["To Max"].default_value = 0.14
    links.new(lw.outputs["Facing"], rim_fac.inputs["Value"])

    ar_tint = nodes.new("ShaderNodeMix")
    ar_tint.data_type = "RGBA"
    ar_tint.name = "AR_CyanVioletTint"
    ar_tint.location = (740, -440)
    ar_tint.inputs["A"].default_value = _srgb_to_linear_rgba((0.20, 0.78, 0.96))  # subtle AR cyan
    ar_tint.inputs["B"].default_value = _srgb_to_linear_rgba((0.52, 0.28, 0.96))  # grazing AR violet
    links.new(lw.outputs["Facing"], ar_tint.inputs["Factor"])

    ar_gloss = nodes.new("ShaderNodeBsdfGlossy")
    ar_gloss.name = "AR_ThinFilmGlossy"
    ar_gloss.location = (920, -380)
    ar_gloss.inputs["Roughness"].default_value = 0.018
    links.new(ar_tint.outputs["Result"], ar_gloss.inputs["Color"])

    mix_rim = nodes.new("ShaderNodeMixShader")
    mix_rim.name = "AR_RimMix"
    mix_rim.location = (1120, -80)
    links.new(rim_fac.outputs["Result"], mix_rim.inputs["Fac"])
    links.new(bsdf.outputs["BSDF"], mix_rim.inputs[1])
    links.new(ar_gloss.outputs["BSDF"], mix_rim.inputs[2])

    # Shadow-ray transparent bypass so direct studio light hits watch dials/gauges cleanly without dark refractive shadows!
    lp = nodes.new("ShaderNodeLightPath")
    lp.name = "AR_LightPath"
    lp.location = (1120, 220)

    transp_sh = nodes.new("ShaderNodeBsdfTransparent")
    transp_sh.name = "AR_ShadowTransparent"
    transp_sh.location = (1120, -280)
    transp_sh.inputs["Color"].default_value = (0.98, 0.99, 1.0, 1.0)

    mix_shadow = nodes.new("ShaderNodeMixShader")
    mix_shadow.name = "AR_ShadowBypass"
    mix_shadow.location = (1340, 0)
    links.new(lp.outputs["Is Shadow Ray"], mix_shadow.inputs["Fac"])
    links.new(mix_rim.outputs["Shader"], mix_shadow.inputs[1])
    links.new(transp_sh.outputs["BSDF"], mix_shadow.inputs[2])

    out.location = (1560, 0)
    links.new(mix_shadow.outputs["Shader"], out.inputs["Surface"])


def apply_smart_material(
    obj: Any,
    preset: str | dict[str, Any],
    baked_paths: dict[str, str] | None = None,
    wear: float = 0.30,
    grime: float = 0.25,
    name: str | None = None,
    emission_color: tuple[float, float, float] | None = None,
    emission_strength: float = 0.0,
    brush_mode: str = "auto",
) -> Any:
    """Build and assign a rich live Cycles Principled BSDF Smart PBR material in Blender 5.2+.

    Supports three seamless modes:
      1. **Composed PBR Texture Mode**: when ``baked_paths`` supplies composed ``albedo`` +
         ``roughness`` / ``metalness`` / ``normal`` textures (e.g. from ``save_smart_pbr_set``).
      2. **Baked-Channel Smart Shader Mode**: when ``baked_paths`` supplies raw ``curvature``
         and/or ``ao`` (and optional ``normal`` / ``bent_normal``) from ``bake_cage.py``.
      3. **Live Procedural Cycles Smart Shader Mode** (default when ``baked_paths=None``):
         uses ``ShaderNodeAmbientOcclusion`` for real concave cavity grime, tightened
         ``ShaderNodeBevel`` + ``ShaderNodeNewGeometry`` normal divergence & pointiness for
         crisp localized convex edge wear modulated by high-frequency Voronoi + fine-noise
         micro-flake chipping, world-Z upward dust accumulation, UV / radial-lathe / triplanar
         micro-grain roughness & bump, and physically calibrated Principled BSDF coat,
         transmission, IOR, and Thin Film AR optical coatings!

    ``brush_mode`` controls micro-grain / brushed anisotropy coordinates:
      - ``"auto"`` (default): selects ``"radial_lathe"`` for turned cylindrical brushed parts,
        ``"uv"`` when the object has UV coordinates, else ``"triplanar"``.
      - ``"uv"``: UV-space grain (ideal for metric UV leatherette, flat panels, wrapped parts).
      - ``"radial_lathe"``: concentric cylindrical tangent coordinates around the lathe axis.
      - ``"triplanar"``: object-space normal-aligned coordinates without World-Y smearing.

    ``obj`` may be a single ``bpy.types.Object``, an iterable of objects, or ``None``.
    Returns the created ``bpy.types.Material``.
    """
    if bpy is None:
        raise RuntimeError("apply_smart_material requires running inside Blender (bpy)")

    cfg = get_preset(preset)
    mat_name = name or f"SmartPBR_{cfg['name']}"
    mat = bpy.data.materials.new(name=mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (900, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (560, 0)
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # Configure physical secondary BSDF parameters (coat, transmission, IOR, Thin Film AR, specular, anisotropy)
    _set_bsdf_input(bsdf, ("IOR",), float(cfg.get("ior", 1.45)))
    _set_bsdf_input(bsdf, ("Coat Weight", "Clearcoat"), float(cfg.get("coat_weight", 0.0)))
    _set_bsdf_input(bsdf, ("Coat Roughness", "Clearcoat Roughness"), float(cfg.get("coat_roughness", 0.25)))
    _set_bsdf_input(bsdf, ("Transmission Weight", "Transmission"), float(cfg.get("transmission", 0.0)))
    if cfg.get("specular_ior_level") is not None:
        _set_bsdf_input(bsdf, ("Specular IOR Level", "Specular"), float(cfg["specular_ior_level"]))
    if float(cfg.get("anisotropic", 0.0)) > 0.0:
        _set_bsdf_input(bsdf, ("Anisotropic",), float(cfg["anisotropic"]))
    if float(cfg.get("thin_film_thickness", 0.0)) > 0.0:
        _set_bsdf_input(bsdf, ("Thin Film Thickness",), float(cfg["thin_film_thickness"]))
        _set_bsdf_input(bsdf, ("Thin Film IOR",), float(cfg.get("thin_film_ior", 1.38)))
    if emission_color is not None and float(emission_strength) > 0.0:
        _set_bsdf_input(bsdf, ("Emission Color", "Emission"), (*emission_color[:3], 1.0))
        _set_bsdf_input(bsdf, ("Emission Strength",), float(emission_strength))

    bpaths = dict(baked_paths or {})
    wear_f = float(np.clip(wear, 0.0, 1.5))
    grime_f = float(np.clip(grime, 0.0, 1.5))
    is_clean_glass = bool(cfg.get("glass_clean_aperture", False))
    is_ar_crystal = bool(cfg.get("ar_shadow_bypass", False))

    first_obj = None
    if obj is not None:
        first_obj = (obj[0] if obj else None) if isinstance(obj, (list, tuple)) else obj
    resolved_brush_mode = _resolve_brush_mode(brush_mode, first_obj, cfg)
    has_jitter_attr = _has_block_jitter_attribute(obj)
    mat["pbr_preset"] = str(cfg.get("name", "custom"))
    mat["pbr_brush_mode"] = resolved_brush_mode
    mat["supports_block_jitter"] = not is_clean_glass
    mat["has_block_jitter"] = has_jitter_attr

    # Mode 1: Pre-composed PBR texture maps passed directly (albedo + roughness/metalness/orm)
    if "albedo" in bpaths and os.path.isfile(str(bpaths["albedo"])):
        tex_coord = nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-600, 0)

        t_alb = nodes.new("ShaderNodeTexImage")
        t_alb.location = (-220, 260)
        t_alb.image = _load_blender_image(str(bpaths["albedo"]), colorspace="sRGB")
        links.new(tex_coord.outputs["UV"], t_alb.inputs["Vector"])
        final_col_sock = t_alb.outputs["Color"]
        final_rough_sock = None

        if "orm" in bpaths and os.path.isfile(str(bpaths["orm"])):
            t_orm = nodes.new("ShaderNodeTexImage")
            t_orm.location = (-220, -20)
            t_orm.image = _load_blender_image(str(bpaths["orm"]), colorspace="Non-Color")
            links.new(tex_coord.outputs["UV"], t_orm.inputs["Vector"])
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (80, -20)
            links.new(t_orm.outputs["Color"], sep.inputs["Color"])
            final_rough_sock = sep.outputs["Green"]
            links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
        else:
            if "roughness" in bpaths and os.path.isfile(str(bpaths["roughness"])):
                t_r = nodes.new("ShaderNodeTexImage")
                t_r.location = (-220, 0)
                t_r.image = _load_blender_image(str(bpaths["roughness"]), colorspace="Non-Color")
                links.new(tex_coord.outputs["UV"], t_r.inputs["Vector"])
                final_rough_sock = t_r.outputs["Color"]
            else:
                bsdf.inputs["Roughness"].default_value = float(cfg["roughness"])
            if "metalness" in bpaths and os.path.isfile(str(bpaths["metalness"])):
                t_m = nodes.new("ShaderNodeTexImage")
                t_m.location = (-220, -240)
                t_m.image = _load_blender_image(str(bpaths["metalness"]), colorspace="Non-Color")
                links.new(tex_coord.outputs["UV"], t_m.inputs["Vector"])
                links.new(t_m.outputs["Color"], bsdf.inputs["Metallic"])
            else:
                bsdf.inputs["Metallic"].default_value = float(cfg["metallic"])

        if not is_clean_glass:
            _wire_block_jitter_nodes(
                nodes, links, final_col_sock, final_rough_sock, bsdf, default_rough=float(cfg["roughness"])
            )
        else:
            links.new(final_col_sock, bsdf.inputs["Base Color"])
            if final_rough_sock is not None:
                links.new(final_rough_sock, bsdf.inputs["Roughness"])

        if "normal" in bpaths and os.path.isfile(str(bpaths["normal"])):
            t_n = nodes.new("ShaderNodeTexImage")
            t_n.location = (-220, -480)
            t_n.image = _load_blender_image(str(bpaths["normal"]), colorspace="Non-Color")
            links.new(tex_coord.outputs["UV"], t_n.inputs["Vector"])
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (180, -460)
            nmap.space = "TANGENT"
            links.new(t_n.outputs["Color"], nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    else:
        # Mode 2 & 3: Live procedural Cycles Smart PBR shader (optionally driven by baked AO / Curvature!)
        tex_coord = nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-1320, 0)

        # Estimate physical object scale so AO distance & Bevel radius stay razor-crisp at any scale
        scale_ref = 0.25
        if first_obj is not None and hasattr(first_obj, "dimensions"):
            dims = [float(d) for d in first_obj.dimensions if float(d) > 1e-6]
            if dims:
                scale_ref = max(0.02, min(2.0, float(max(dims))))
        obj_scale_factor = 0.25 / max(scale_ref, 0.05)

        # -- A. Micro-Grain & Crisp Thresholded Voronoi Chipping --
        grain_vec_sock, grain_scale_mult = _build_grain_coord_socket(
            nodes, links, tex_coord, resolved_brush_mode, first_obj, cfg, scale_ref
        )
        gtype = str(cfg.get("grain_type", "auto")).strip().lower()
        micro_scale = float(cfg.get("micro_grain_scale", 80.0)) * grain_scale_mult

        if gtype == "voronoi_pebble":
            # Crisp 1:1 Voronoi pebbled camera vulcanite leatherette (raised domes + tight valleys)
            pebble_vor = nodes.new("ShaderNodeTexVoronoi")
            pebble_vor.location = (-600, -260)
            pebble_vor.feature = "F1"
            pebble_vor.inputs["Scale"].default_value = micro_scale
            if "Randomness" in pebble_vor.inputs:
                pebble_vor.inputs["Randomness"].default_value = 0.86
            links.new(grain_vec_sock, pebble_vor.inputs["Vector"])

            pebble_map = nodes.new("ShaderNodeMapRange")
            pebble_map.location = (-400, -260)
            pebble_map.clamp = True
            pebble_map.inputs["From Min"].default_value = 0.06
            pebble_map.inputs["From Max"].default_value = 0.72
            pebble_map.inputs["To Min"].default_value = 1.0
            pebble_map.inputs["To Max"].default_value = 0.0
            links.new(pebble_vor.outputs["Distance"], pebble_map.inputs["Value"])
            grain_fac_socket = pebble_map.outputs["Result"]
        elif gtype in ("mineral_speckle", "stone"):
            # Domain-warped dressed stone (breaks horizontal striping) + angled chisel marks + Voronoi micro-pitting
            if gtype == "stone":
                warp_noise = nodes.new("ShaderNodeTexNoise")
                warp_noise.location = (-840, -260)
                warp_noise.inputs["Scale"].default_value = max(2.0, micro_scale * 0.14)
                warp_noise.inputs["Detail"].default_value = 3.0
                links.new(grain_vec_sock, warp_noise.inputs["Vector"])

                warp_vec = nodes.new("ShaderNodeMix")
                warp_vec.data_type = "VECTOR"
                warp_vec.location = (-720, -260)
                warp_vec.inputs["Factor"].default_value = 0.18
                links.new(grain_vec_sock, warp_vec.inputs["A"])
                links.new(warp_noise.outputs["Color"], warp_vec.inputs["B"])
                stone_vec_sock = warp_vec.outputs["Result"]
            else:
                stone_vec_sock = grain_vec_sock

            stone_noise = nodes.new("ShaderNodeTexNoise")
            stone_noise.location = (-600, -200)
            stone_noise.inputs["Scale"].default_value = micro_scale
            stone_noise.inputs["Detail"].default_value = 8.0
            stone_noise.inputs["Roughness"].default_value = 0.65
            links.new(stone_vec_sock, stone_noise.inputs["Vector"])

            speck_vor = nodes.new("ShaderNodeTexVoronoi")
            speck_vor.location = (-600, -380)
            speck_vor.feature = "F1"
            speck_vor.inputs["Scale"].default_value = micro_scale * 1.4
            if "Randomness" in speck_vor.inputs:
                speck_vor.inputs["Randomness"].default_value = 0.95
            links.new(stone_vec_sock, speck_vor.inputs["Vector"])

            mix_stone = nodes.new("ShaderNodeMix")
            mix_stone.data_type = "FLOAT"
            mix_stone.location = (-400, -280)
            mix_stone.inputs["Factor"].default_value = 0.28
            links.new(stone_noise.outputs["Fac"], mix_stone.inputs["A"])
            links.new(speck_vor.outputs["Distance"], mix_stone.inputs["B"])
            grain_fac_socket = mix_stone.outputs["Result"]
        elif gtype == "cast_iron":
            # Orange-peel foundry casting noise + porous Voronoi micro-pitting
            cast_noise = nodes.new("ShaderNodeTexNoise")
            cast_noise.location = (-620, -200)
            cast_noise.inputs["Scale"].default_value = micro_scale * 1.15
            cast_noise.inputs["Detail"].default_value = 10.0
            cast_noise.inputs["Roughness"].default_value = 0.70
            links.new(grain_vec_sock, cast_noise.inputs["Vector"])

            pit_vor = nodes.new("ShaderNodeTexVoronoi")
            pit_vor.location = (-620, -380)
            pit_vor.feature = "F1"
            pit_vor.inputs["Scale"].default_value = micro_scale * 1.65
            if "Randomness" in pit_vor.inputs:
                pit_vor.inputs["Randomness"].default_value = 0.95
            links.new(grain_vec_sock, pit_vor.inputs["Vector"])

            mix_cast = nodes.new("ShaderNodeMix")
            mix_cast.data_type = "FLOAT"
            mix_cast.location = (-400, -280)
            mix_cast.inputs["Factor"].default_value = 0.30
            links.new(cast_noise.outputs["Fac"], mix_cast.inputs["A"])
            links.new(pit_vor.outputs["Distance"], mix_cast.inputs["B"])
            grain_fac_socket = mix_cast.outputs["Result"]
        elif gtype == "lacquer_flake":
            # Smooth hand-rubbed lacquer flow + subtle metallic micro-flake sparkle
            flow_noise = nodes.new("ShaderNodeTexNoise")
            flow_noise.location = (-620, -200)
            flow_noise.inputs["Scale"].default_value = max(4.0, micro_scale * 0.25)
            flow_noise.inputs["Detail"].default_value = 4.0
            links.new(grain_vec_sock, flow_noise.inputs["Vector"])

            flake_vor = nodes.new("ShaderNodeTexVoronoi")
            flake_vor.location = (-620, -380)
            flake_vor.feature = "F1"
            flake_vor.inputs["Scale"].default_value = micro_scale * 2.2
            if "Randomness" in flake_vor.inputs:
                flake_vor.inputs["Randomness"].default_value = 0.96
            links.new(grain_vec_sock, flake_vor.inputs["Vector"])

            flake_peak = nodes.new("ShaderNodeMapRange")
            flake_peak.location = (-480, -380)
            flake_peak.clamp = True
            flake_peak.inputs["From Min"].default_value = 0.22
            flake_peak.inputs["From Max"].default_value = 0.04
            links.new(flake_vor.outputs["Distance"], flake_peak.inputs["Value"])

            mix_lac = nodes.new("ShaderNodeMix")
            mix_lac.data_type = "FLOAT"
            mix_lac.location = (-340, -280)
            mix_lac.inputs["Factor"].default_value = 0.26
            links.new(flow_noise.outputs["Fac"], mix_lac.inputs["A"])
            links.new(flake_peak.outputs["Result"], mix_lac.inputs["B"])
            grain_fac_socket = mix_lac.outputs["Result"]
        elif gtype == "pine_bark":
            # Deep vertical fissured exfoliating pine bark plates
            bark_warp = nodes.new("ShaderNodeTexNoise")
            bark_warp.location = (-840, -260)
            bark_warp.inputs["Scale"].default_value = max(2.0, micro_scale * 0.16)
            bark_warp.inputs["Detail"].default_value = 4.0
            links.new(grain_vec_sock, bark_warp.inputs["Vector"])

            bark_vec = nodes.new("ShaderNodeMix")
            bark_vec.data_type = "VECTOR"
            bark_vec.location = (-720, -260)
            bark_vec.inputs["Factor"].default_value = 0.14
            links.new(grain_vec_sock, bark_vec.inputs["A"])
            links.new(bark_warp.outputs["Color"], bark_vec.inputs["B"])

            bark_vor = nodes.new("ShaderNodeTexVoronoi")
            bark_vor.location = (-560, -200)
            bark_vor.feature = "DISTANCE_TO_EDGE"
            bark_vor.inputs["Scale"].default_value = micro_scale * 0.72
            links.new(bark_vec.outputs["Result"], bark_vor.inputs["Vector"])

            bark_fib = nodes.new("ShaderNodeTexNoise")
            bark_fib.location = (-560, -380)
            bark_fib.inputs["Scale"].default_value = micro_scale * 1.4
            bark_fib.inputs["Detail"].default_value = 8.0
            bark_fib.inputs["Roughness"].default_value = 0.72
            links.new(bark_vec.outputs["Result"], bark_fib.inputs["Vector"])

            mix_bark = nodes.new("ShaderNodeMix")
            mix_bark.data_type = "FLOAT"
            mix_bark.location = (-380, -280)
            mix_bark.inputs["Factor"].default_value = 0.35
            links.new(bark_vor.outputs["Distance"], mix_bark.inputs["A"])
            links.new(bark_fib.outputs["Fac"], mix_bark.inputs["B"])
            grain_fac_socket = mix_bark.outputs["Result"]
        elif gtype == "silk_twill":
            # High-frequency diagonal silk twill cord texture for samurai odoshi lacing
            twill_rot = nodes.new("ShaderNodeMapping")
            twill_rot.location = (-780, -260)
            twill_rot.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(45.0))
            links.new(grain_vec_sock, twill_rot.inputs["Vector"])

            twill_main = nodes.new("ShaderNodeTexWave")
            twill_main.location = (-600, -180)
            twill_main.wave_type = "BANDS"
            twill_main.bands_direction = "X"
            twill_main.inputs["Scale"].default_value = micro_scale * 0.85
            twill_main.inputs["Distortion"].default_value = 0.25
            links.new(twill_rot.outputs["Vector"], twill_main.inputs["Vector"])

            twill_cross = nodes.new("ShaderNodeTexWave")
            twill_cross.location = (-600, -360)
            twill_cross.wave_type = "BANDS"
            twill_cross.bands_direction = "Y"
            twill_cross.inputs["Scale"].default_value = micro_scale * 0.45
            twill_cross.inputs["Distortion"].default_value = 0.20
            links.new(twill_rot.outputs["Vector"], twill_cross.inputs["Vector"])

            mix_twill = nodes.new("ShaderNodeMix")
            mix_twill.data_type = "FLOAT"
            mix_twill.location = (-400, -260)
            mix_twill.inputs["Factor"].default_value = 0.32
            links.new(twill_main.outputs["Fac"], mix_twill.inputs["A"])
            links.new(twill_cross.outputs["Fac"], mix_twill.inputs["B"])
            grain_fac_socket = mix_twill.outputs["Result"]
        elif gtype == "weave":
            # Crisp woven canvas cross-hatch: orthogonal X/Y wave threads blended with fine yarn slub noise
            warp_wave = nodes.new("ShaderNodeTexWave")
            warp_wave.location = (-640, -180)
            warp_wave.wave_type = "BANDS"
            warp_wave.bands_direction = "X"
            warp_wave.inputs["Scale"].default_value = micro_scale * 0.65
            warp_wave.inputs["Distortion"].default_value = 0.4
            links.new(grain_vec_sock, warp_wave.inputs["Vector"])

            weft_wave = nodes.new("ShaderNodeTexWave")
            weft_wave.location = (-640, -360)
            weft_wave.wave_type = "BANDS"
            weft_wave.bands_direction = "Y"
            weft_wave.inputs["Scale"].default_value = micro_scale * 0.65
            weft_wave.inputs["Distortion"].default_value = 0.4
            links.new(grain_vec_sock, weft_wave.inputs["Vector"])

            mix_weave = nodes.new("ShaderNodeMix")
            mix_weave.data_type = "FLOAT"
            mix_weave.location = (-420, -260)
            mix_weave.inputs["Factor"].default_value = 0.50
            links.new(warp_wave.outputs["Fac"], mix_weave.inputs["A"])
            links.new(weft_wave.outputs["Fac"], mix_weave.inputs["B"])
            grain_fac_socket = mix_weave.outputs["Result"]
        else:
            grain_noise = nodes.new("ShaderNodeTexNoise")
            grain_noise.location = (-600, -260)
            grain_noise.inputs["Scale"].default_value = micro_scale
            grain_noise.inputs["Detail"].default_value = 8.0 if gtype == "beadblast" else 6.0
            grain_noise.inputs["Roughness"].default_value = 0.48 if gtype == "beadblast" else 0.58
            links.new(grain_vec_sock, grain_noise.inputs["Vector"])
            grain_fac_socket = grain_noise.outputs["Fac"]

        # Crisp high-frequency Voronoi + fine Noise thresholded chipping (replaces blurry Perlin clouds)
        chip_fine_noise = nodes.new("ShaderNodeTexNoise")
        chip_fine_noise.location = (-1040, 80)
        chip_fine_noise.inputs["Scale"].default_value = 92.0 * obj_scale_factor
        chip_fine_noise.inputs["Detail"].default_value = 10.0
        chip_fine_noise.inputs["Roughness"].default_value = 0.72
        links.new(tex_coord.outputs["Object"], chip_fine_noise.inputs["Vector"])

        chip_distort = nodes.new("ShaderNodeMix")
        chip_distort.data_type = "VECTOR"
        chip_distort.location = (-860, 120)
        chip_distort.inputs["Factor"].default_value = 0.06
        links.new(tex_coord.outputs["Object"], chip_distort.inputs["A"])
        links.new(chip_fine_noise.outputs["Color"], chip_distort.inputs["B"])

        chip_voronoi = nodes.new("ShaderNodeTexVoronoi")
        chip_voronoi.location = (-700, 140)
        chip_voronoi.feature = "F1"
        chip_voronoi.inputs["Scale"].default_value = 46.0 * obj_scale_factor
        if "Randomness" in chip_voronoi.inputs:
            chip_voronoi.inputs["Randomness"].default_value = 0.92
        links.new(chip_distort.outputs["Result"], chip_voronoi.inputs["Vector"])

        chip_blend = nodes.new("ShaderNodeMix")
        chip_blend.data_type = "FLOAT"
        chip_blend.location = (-540, 120)
        chip_blend.inputs["Factor"].default_value = 0.36
        links.new(chip_voronoi.outputs["Distance"], chip_blend.inputs["A"])
        links.new(chip_fine_noise.outputs["Fac"], chip_blend.inputs["B"])

        # -- B. Convex Edge-Wear Mask (Baked Curvature OR Tightened Live Bevel + Pointiness) --
        if "curvature" in bpaths and os.path.isfile(str(bpaths["curvature"])):
            curv_tex = nodes.new("ShaderNodeTexImage")
            curv_tex.location = (-820, 420)
            curv_tex.image = _load_blender_image(str(bpaths["curvature"]), colorspace="Non-Color")
            links.new(tex_coord.outputs["UV"], curv_tex.inputs["Vector"])

            curv_map = nodes.new("ShaderNodeMapRange")
            curv_map.location = (-560, 420)
            curv_map.clamp = True
            curv_map.inputs["From Min"].default_value = 0.53
            curv_map.inputs["From Max"].default_value = 0.78
            links.new(curv_tex.outputs["Color"], curv_map.inputs["Value"])
            raw_edge_socket = curv_map.outputs["Result"]
        else:
            geo = nodes.new("ShaderNodeNewGeometry")
            geo.location = (-1040, 460)
            bevel = nodes.new("ShaderNodeBevel")
            bevel.location = (-1040, 280)
            bevel.samples = 4
            bevel.inputs["Radius"].default_value = max(0.0004, min(0.0025, scale_ref * 0.0045))

            # Tight edge sharpness via dot(Bevel.Normal, Geometry.Normal): fires only on sharp >24.5 deg edges
            dot_n = nodes.new("ShaderNodeVectorMath")
            dot_n.location = (-800, 380)
            dot_n.operation = "DOT_PRODUCT"
            links.new(geo.outputs["Normal"], dot_n.inputs[0])
            links.new(bevel.outputs["Normal"], dot_n.inputs[1])

            inv_dot = nodes.new("ShaderNodeMapRange")
            inv_dot.location = (-600, 380)
            inv_dot.clamp = True
            inv_dot.inputs["From Min"].default_value = 0.91
            inv_dot.inputs["From Max"].default_value = 0.62
            inv_dot.inputs["To Min"].default_value = 0.0
            inv_dot.inputs["To Max"].default_value = 1.0
            links.new(dot_n.outputs["Value"], inv_dot.inputs["Value"])

            # Tight Geometry Pointiness convex ridge response (flat/smooth curved panels stay clean)
            pt_map = nodes.new("ShaderNodeMapRange")
            pt_map.location = (-600, 560)
            pt_map.clamp = True
            pt_map.inputs["From Min"].default_value = 0.548
            pt_map.inputs["From Max"].default_value = 0.63
            links.new(geo.outputs["Pointiness"], pt_map.inputs["Value"])

            edge_max = nodes.new("ShaderNodeMath")
            edge_max.location = (-400, 440)
            edge_max.operation = "MAXIMUM"
            edge_max.use_clamp = True
            links.new(inv_dot.outputs["Result"], edge_max.inputs[0])
            links.new(pt_map.outputs["Result"], edge_max.inputs[1])
            raw_edge_socket = edge_max.outputs["Value"]

        # Sharp thresholded chipping breakup (razor-sharp micro-flakes, zero mid-panel clouds)
        chip_map = nodes.new("ShaderNodeMapRange")
        chip_map.location = (-380, 120)
        chip_map.clamp = True
        chip_map.inputs["From Min"].default_value = 0.36
        chip_map.inputs["From Max"].default_value = 0.48
        chip_map.inputs["To Min"].default_value = 0.0
        chip_map.inputs["To Max"].default_value = 1.15
        links.new(chip_blend.outputs["Result"], chip_map.inputs["Value"])

        wear_mul = nodes.new("ShaderNodeMath")
        wear_mul.location = (-220, 340)
        wear_mul.operation = "MULTIPLY"
        wear_mul.use_clamp = True
        links.new(raw_edge_socket, wear_mul.inputs[0])
        links.new(chip_map.outputs["Result"], wear_mul.inputs[1])

        wear_scale = nodes.new("ShaderNodeMath")
        wear_scale.location = (-40, 340)
        wear_scale.operation = "MULTIPLY"
        wear_scale.use_clamp = True
        live_wear_mult = 0.25 if is_clean_glass else 0.85
        wear_scale.inputs[1].default_value = float(wear_f * cfg.get("edge_strength", 0.75) * live_wear_mult)
        links.new(wear_mul.outputs["Value"], wear_scale.inputs[0])
        wear_mask_socket = wear_scale.outputs["Value"]

        # -- C. Cavity Grime + Upward Dust Mask (Baked AO OR Live ShaderNodeAmbientOcclusion) --
        if "ao" in bpaths and os.path.isfile(str(bpaths["ao"])):
            ao_tex = nodes.new("ShaderNodeTexImage")
            ao_tex.location = (-820, -40)
            ao_tex.image = _load_blender_image(str(bpaths["ao"]), colorspace="Non-Color")
            links.new(tex_coord.outputs["UV"], ao_tex.inputs["Vector"])
            ao_socket = ao_tex.outputs["Color"]
        else:
            ao_node = nodes.new("ShaderNodeAmbientOcclusion")
            ao_node.location = (-820, -40)
            ao_node.samples = 8
            ao_node.inputs["Distance"].default_value = max(0.015, scale_ref * 0.14)
            ao_socket = ao_node.outputs["AO"]

        inv_ao = nodes.new("ShaderNodeMapRange")
        inv_ao.location = (-560, -40)
        inv_ao.clamp = True
        inv_ao.inputs["From Min"].default_value = 0.96
        inv_ao.inputs["From Max"].default_value = 0.22
        inv_ao.inputs["To Min"].default_value = 0.0
        inv_ao.inputs["To Max"].default_value = float(cfg.get("cavity_strength", 0.80))
        links.new(ao_socket, inv_ao.inputs["Value"])

        # Upward-facing surface dust from world normal Z (0.0 for optical glass)
        geo_up = nodes.new("ShaderNodeNewGeometry")
        geo_up.location = (-1040, -520)
        sep_n = nodes.new("ShaderNodeSeparateXYZ")
        sep_n.location = (-820, -520)
        links.new(geo_up.outputs["Normal"], sep_n.inputs["Vector"])

        dust_map = nodes.new("ShaderNodeMapRange")
        dust_map.location = (-560, -520)
        dust_map.clamp = True
        dust_map.inputs["From Min"].default_value = 0.35
        dust_map.inputs["From Max"].default_value = 0.96
        dust_map.inputs["To Min"].default_value = 0.0
        dust_map.inputs["To Max"].default_value = 0.0 if is_clean_glass else float(cfg.get("dust_up_strength", 0.35))
        links.new(sep_n.outputs["Z"], dust_map.inputs["Value"])

        grime_add = nodes.new("ShaderNodeMath")
        grime_add.location = (-300, -120)
        grime_add.operation = "ADD"
        grime_add.use_clamp = True
        links.new(inv_ao.outputs["Result"], grime_add.inputs[0])
        links.new(dust_map.outputs["Result"], grime_add.inputs[1])

        grime_scale = nodes.new("ShaderNodeMath")
        grime_scale.location = (-100, -120)
        grime_scale.operation = "MULTIPLY"
        grime_scale.use_clamp = True
        live_grime_mult = 0.25 if is_clean_glass else 1.15
        grime_scale.inputs[1].default_value = float(grime_f * live_grime_mult)
        links.new(grime_add.outputs["Value"], grime_scale.inputs[0])
        grime_mask_socket = grime_scale.outputs["Value"]

        # -- D. Albedo Chain (Base + grain -> [3-Layer Primer Halo ->] Wear -> Grime, sRGB -> Linear) --
        base_col = _srgb_to_linear_rgba(cfg["base_color"])
        dark_base = _srgb_to_linear_rgba(
            tuple(max(0.0, c * (1.0 - float(cfg.get("albedo_variation", 0.05)) * 2.2)) for c in cfg["base_color"])
        )
        wear_col = _srgb_to_linear_rgba(cfg["wear_color"])
        grime_col = _srgb_to_linear_rgba(cfg["grime_color"])
        has_primer = cfg.get("primer_color") is not None

        mix_grain_col = nodes.new("ShaderNodeMix")
        mix_grain_col.data_type = "RGBA"
        mix_grain_col.location = (60, 260)
        mix_grain_col.inputs["A"].default_value = dark_base
        mix_grain_col.inputs["B"].default_value = base_col
        links.new(grain_fac_socket, mix_grain_col.inputs["Factor"])

        if has_primer:
            primer_col = _srgb_to_linear_rgba(cfg["primer_color"])
            p_width = float(np.clip(cfg.get("primer_width", 0.08), 0.03, 0.50))
            b_thresh = float(np.clip(cfg.get("bare_threshold", 0.42), 0.20, 0.78))
            p_lo = max(0.04, b_thresh - p_width)
            bare_half_lo = min(0.08, max(0.02, p_width * 0.45))
            bare_half_hi = min(0.14, max(0.04, p_width * 0.75))
            pri_half_lo = min(0.05, max(0.015, p_width * 0.35))
            pri_half_hi = min(0.09, max(0.025, p_width * 0.50))

            primer_outer = nodes.new("ShaderNodeMapRange")
            primer_outer.location = (40, 440)
            primer_outer.clamp = True
            primer_outer.inputs["From Min"].default_value = max(0.01, p_lo - pri_half_lo)
            primer_outer.inputs["From Max"].default_value = p_lo + pri_half_hi
            links.new(wear_mask_socket, primer_outer.inputs["Value"])

            bare_inner = nodes.new("ShaderNodeMapRange")
            bare_inner.location = (40, 620)
            bare_inner.clamp = True
            bare_inner.inputs["From Min"].default_value = max(0.05, b_thresh - bare_half_lo)
            bare_inner.inputs["From Max"].default_value = min(0.99, b_thresh + bare_half_hi)
            links.new(wear_mask_socket, bare_inner.inputs["Value"])

            mix_primer_col = nodes.new("ShaderNodeMix")
            mix_primer_col.data_type = "RGBA"
            mix_primer_col.location = (180, 310)
            mix_primer_col.inputs["B"].default_value = primer_col
            links.new(primer_outer.outputs["Result"], mix_primer_col.inputs["Factor"])
            links.new(mix_grain_col.outputs["Result"], mix_primer_col.inputs["A"])

            mix_wear_col = nodes.new("ShaderNodeMix")
            mix_wear_col.data_type = "RGBA"
            mix_wear_col.location = (300, 310)
            mix_wear_col.inputs["B"].default_value = wear_col
            links.new(bare_inner.outputs["Result"], mix_wear_col.inputs["Factor"])
            links.new(mix_primer_col.outputs["Result"], mix_wear_col.inputs["A"])
            primer_outer_sock = primer_outer.outputs["Result"]
            bare_inner_sock = bare_inner.outputs["Result"]
        else:
            mix_wear_col = nodes.new("ShaderNodeMix")
            mix_wear_col.data_type = "RGBA"
            mix_wear_col.location = (220, 260)
            mix_wear_col.inputs["B"].default_value = wear_col
            links.new(wear_mask_socket, mix_wear_col.inputs["Factor"])
            links.new(mix_grain_col.outputs["Result"], mix_wear_col.inputs["A"])
            primer_outer_sock = None
            bare_inner_sock = wear_mask_socket

        mix_grime_col = nodes.new("ShaderNodeMix")
        mix_grime_col.data_type = "RGBA"
        mix_grime_col.location = (420, 260)
        mix_grime_col.inputs["B"].default_value = grime_col
        links.new(grime_mask_socket, mix_grime_col.inputs["Factor"])
        links.new(mix_wear_col.outputs["Result"], mix_grime_col.inputs["A"])
        final_col_sock = mix_grime_col.outputs["Result"]

        # -- E. Roughness Chain (Base +/- variation -> [Primer ->] Wear -> Grime) --
        r_base = float(cfg["roughness"])
        r_var = float(cfg.get("roughness_variation", 0.08))
        r_map = nodes.new("ShaderNodeMapRange")
        r_map.location = (60, 20)
        r_map.clamp = True
        r_map.inputs["From Min"].default_value = 0.2
        r_map.inputs["From Max"].default_value = 0.8
        r_map.inputs["To Min"].default_value = max(0.005, r_base - r_var)
        r_map.inputs["To Max"].default_value = min(0.98, r_base + r_var)
        links.new(grain_fac_socket, r_map.inputs["Value"])

        if has_primer:
            mix_primer_r = nodes.new("ShaderNodeMix")
            mix_primer_r.data_type = "FLOAT"
            mix_primer_r.location = (180, 20)
            mix_primer_r.inputs["B"].default_value = float(cfg.get("primer_roughness", 0.58))
            links.new(primer_outer_sock, mix_primer_r.inputs["Factor"])
            links.new(r_map.outputs["Result"], mix_primer_r.inputs["A"])
            r_prev_sock = mix_primer_r.outputs["Result"]
        else:
            r_prev_sock = r_map.outputs["Result"]

        mix_wear_r = nodes.new("ShaderNodeMix")
        mix_wear_r.data_type = "FLOAT"
        mix_wear_r.location = (300, 20)
        mix_wear_r.inputs["B"].default_value = float(cfg["wear_roughness"])
        links.new(bare_inner_sock, mix_wear_r.inputs["Factor"])
        links.new(r_prev_sock, mix_wear_r.inputs["A"])

        mix_grime_r = nodes.new("ShaderNodeMix")
        mix_grime_r.data_type = "FLOAT"
        mix_grime_r.location = (420, 20)
        mix_grime_r.inputs["B"].default_value = float(cfg["grime_roughness"])
        links.new(grime_mask_socket, mix_grime_r.inputs["Factor"])
        links.new(mix_wear_r.outputs["Result"], mix_grime_r.inputs["A"])
        final_rough_sock = mix_grime_r.outputs["Result"]

        if not is_clean_glass:
            _wire_block_jitter_nodes(
                nodes, links, final_col_sock, final_rough_sock, bsdf, default_rough=r_base
            )
        else:
            links.new(final_col_sock, bsdf.inputs["Base Color"])
            links.new(final_rough_sock, bsdf.inputs["Roughness"])

        # -- F. Metallic Chain (Base -> [Primer ->] Wear -> Grime) --
        if has_primer:
            mix_primer_m = nodes.new("ShaderNodeMix")
            mix_primer_m.data_type = "FLOAT"
            mix_primer_m.location = (180, -180)
            mix_primer_m.inputs["A"].default_value = float(cfg["metallic"])
            mix_primer_m.inputs["B"].default_value = float(cfg.get("primer_metallic", 0.06))
            links.new(primer_outer_sock, mix_primer_m.inputs["Factor"])

            mix_wear_m = nodes.new("ShaderNodeMix")
            mix_wear_m.data_type = "FLOAT"
            mix_wear_m.location = (300, -180)
            mix_wear_m.inputs["B"].default_value = float(cfg["wear_metallic"])
            links.new(bare_inner_sock, mix_wear_m.inputs["Factor"])
            links.new(mix_primer_m.outputs["Result"], mix_wear_m.inputs["A"])
        else:
            mix_wear_m = nodes.new("ShaderNodeMix")
            mix_wear_m.data_type = "FLOAT"
            mix_wear_m.location = (220, -180)
            mix_wear_m.inputs["A"].default_value = float(cfg["metallic"])
            mix_wear_m.inputs["B"].default_value = float(cfg["wear_metallic"])
            links.new(bare_inner_sock, mix_wear_m.inputs["Factor"])

        mix_grime_m = nodes.new("ShaderNodeMix")
        mix_grime_m.data_type = "FLOAT"
        mix_grime_m.location = (420, -180)
        mix_grime_m.inputs["B"].default_value = float(cfg.get("grime_metallic", 0.0))
        links.new(grime_mask_socket, mix_grime_m.inputs["Factor"])
        links.new(mix_wear_m.outputs["Result"], mix_grime_m.inputs["A"])
        links.new(mix_grime_m.outputs["Result"], bsdf.inputs["Metallic"])

        # -- G. Normal / Micro-Bump Chain (Optional Baked Normal + Procedural Micro-Grain Bump) --
        bump = nodes.new("ShaderNodeBump")
        bump.location = (360, -400)
        bump.inputs["Strength"].default_value = float(np.clip(cfg.get("bump_strength", 0.12), 0.0, 0.5))
        bump.inputs["Distance"].default_value = max(0.0005, scale_ref * 0.004)
        links.new(grain_fac_socket, bump.inputs["Height"])

        if "normal" in bpaths and os.path.isfile(str(bpaths["normal"])):
            t_n = nodes.new("ShaderNodeTexImage")
            t_n.location = (-200, -440)
            t_n.image = _load_blender_image(str(bpaths["normal"]), colorspace="Non-Color")
            links.new(tex_coord.outputs["UV"], t_n.inputs["Vector"])
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (120, -440)
            nmap.space = "TANGENT"
            links.new(t_n.outputs["Color"], nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bump.inputs["Normal"])

        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # Low-IOR AR crystal upgrade: cyan/violet grazing rim + LightPath(Is Shadow Ray) transparent bypass
    if is_ar_crystal:
        _wire_ar_crystal_output(nodes, links, bsdf, out)

    # Assign material to target object(s)
    _assign_material_to_objs(obj, mat)
    return mat


# Public v4 alias requested by Parallax 3D v7.0 smart PBR contracts
apply_smart_pbr_material = apply_smart_material
