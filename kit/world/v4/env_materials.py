"""env_materials.py -- Multi-layer weathered PBR shaders, wet asphalt rain puddles, procedural signage/art decals,
and 3-Style Look Engine (`photoreal_roblox` | `cinema_blender` | `stylized_aaa`) for Parallax World v4.

Key realism upgrades over single-texture World v3:
  - Anti-tiling dual-scale macro grunge modulation (completely breaks up brick/plaster/asphalt repetition!)
  - True Cycles micro-displacement + OpenGL normal maps + Cycles geometric crevice AO + world-Z dampness
  - Wet Urban Asphalt shader with reflective mirror rain puddles (`Roughness=0.02, Coat Weight=1.0`), curb grit,
    and naturally weathered/chipped crosswalk markings!
  - High-res PIL-generated storefront signboards, chalkboard menus, interior wall art canvases, and rain-streak decals
  - Style-adaptive shader graph: `photoreal_roblox`, `cinema_blender`, and `stylized_aaa`!
"""

from __future__ import annotations

import math
import os
import random
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
if WORLD_DIR not in os.sys.path:
    os.sys.path.insert(0, WORLD_DIR)
import arch_pbr  # noqa: E402

if HERE not in os.sys.path:
    os.sys.path.insert(0, HERE)
import polyhaven_catalog as PH  # noqa: E402


STYLE_MODES = ("photoreal_roblox", "cinema_blender", "stylized_aaa")

# Map semantic v4 material roles -> preferred Poly Haven 2K/4K PBR scan ID (with AmbientCG fallback!)
V4_TEXTURE_ROLES: dict[str, dict[str, Any]] = {
    "brick_heritage": {
        "ph": "brick_wall_02",
        "fallback": "brick_red",
        "tile_studs": 5.2,
        "tint": (0.84, 0.72, 0.66),
        "rough_mul": 1.0,
        "normal_str": 1.35,
        "disp_scale": 0.06,
        "grime": 0.36,
        "macro_var": 0.24,
        "micro_bump": 0.06,
        "splash_damp": 0.24,
        "rain_streaks": 0.22,
    },
    "brick_aged_brown": {
        "ph": "brick_wall_04",
        "fallback": "brick_dark",
        "tile_studs": 5.2,
        "tint": (0.76, 0.68, 0.62),
        "rough_mul": 1.04,
        "normal_str": 1.35,
        "disp_scale": 0.06,
        "grime": 0.38,
        "macro_var": 0.26,
        "micro_bump": 0.06,
        "splash_damp": 0.26,
        "rain_streaks": 0.24,
    },
    "alley_brick_paver": {
        "ph": "brick_pavement_02",
        "fallback": "stone_dark",
        "tile_studs": 5.5,
        "tint": (0.72, 0.68, 0.65),
        "rough_mul": 0.78,
        "normal_str": 1.25,
        "disp_scale": 0.05,
        "grime": 0.22,
        "macro_var": 0.28,
        "wetness": 0.45,
        "micro_bump": 0.07,
    },
    "sidewalk_paver": {
        "ph": "concrete_pavers_01",
        "fallback": "concrete_weathered",
        "tile_studs": 6.0,
        "tint": (0.86, 0.85, 0.82),
        "rough_mul": 0.88,
        "normal_str": 1.05,
        "disp_scale": 0.03,
        "grime": 0.18,
        "macro_var": 0.24,
        "wetness": 0.30,
        "micro_bump": 0.09,
        "rough_var": 0.06,
    },
    "asphalt_wet": {
        "ph": "asphalt_02",
        "fallback": "asphalt_dark",
        "tile_studs": 9.5,
        "tint": (0.58, 0.60, 0.64),
        "rough_mul": 0.85,
        "normal_str": 1.15,
        "disp_scale": 0.03,
        "grime": 0.12,
        "macro_var": 0.30,
        "wetness": 0.72,
        "micro_bump": 0.08,
        "rough_var": 0.10,
    },
    "plaster_cafe_warm": {
        "ph": "plastered_wall",
        "fallback": "plaster_warm",
        "tile_studs": 8.0,
        "tint": (0.94, 0.88, 0.78),
        "rough_mul": 0.96,
        "normal_str": 0.55,
        "disp_scale": 0.01,
        "grime": 0.14,
        "macro_var": 0.14,
    },
    "plaster_sage": {
        "ph": "plastered_wall",
        "fallback": "plaster_warm",
        "tile_studs": 8.0,
        "tint": (0.54, 0.64, 0.56),
        "rough_mul": 0.92,
        "normal_str": 0.50,
        "disp_scale": 0.01,
        "grime": 0.16,
        "macro_var": 0.14,
    },
    "limestone_facade": {
        "ph": "plastered_wall",
        "fallback": "travertine",
        "tile_studs": 9.0,
        "tint": (0.88, 0.83, 0.75),
        "rough_mul": 0.92,
        "normal_str": 0.85,
        "disp_scale": 0.03,
        "grime": 0.28,
        "macro_var": 0.22,
        "micro_bump": 0.06,
        "splash_damp": 0.22,
        "rain_streaks": 0.26,
    },
    "hardwood_oak": {
        "ph": "wood_floor",
        "fallback": "wood_floor",
        "tile_studs": 7.2,
        "tint": (0.86, 0.74, 0.62),
        "rough_mul": 0.76,
        "normal_str": 0.90,
        "disp_scale": 0.015,
        "grime": 0.06,
        "macro_var": 0.15,
    },
    "slate_roof_tiles": {
        "ph": "slate_roof_01",
        "fallback": "slate_roof",
        "tile_studs": 6.5,
        "tint": (0.64, 0.68, 0.74),
        "rough_mul": 0.86,
        "normal_str": 1.30,
        "disp_scale": 0.05,
        "grime": 0.20,
        "macro_var": 0.20,
    },
    "stone_cornice": {
        "ph": None,
        "fallback": "concrete_weathered",
        "tile_studs": 7.0,
        "tint": (0.84, 0.82, 0.78),
        "rough_mul": 0.94,
        "normal_str": 1.0,
        "disp_scale": 0.02,
        "grime": 0.26,
        "macro_var": 0.18,
        "micro_bump": 0.08,
        "splash_damp": 0.16,
        "rain_streaks": 0.24,
    },
    "granite_curb": {
        "ph": None,
        "fallback": "stone_granite",
        "tile_studs": 5.5,
        "tint": (0.76, 0.75, 0.73),
        "rough_mul": 0.84,
        "normal_str": 1.15,
        "disp_scale": 0.02,
        "grime": 0.28,
        "macro_var": 0.22,
        "wetness": 0.35,
        "micro_bump": 0.10,
        "splash_damp": 0.20,
    },
    "wood_trim_espresso": {
        "ph": None,
        "fallback": "timber_dark",
        "tile_studs": 5.0,
        "tint": (0.34, 0.22, 0.14),
        "rough_mul": 0.68,
        "normal_str": 0.75,
        "disp_scale": 0.01,
        "grime": 0.06,
        "macro_var": 0.10,
    },
    "wood_trim_cream": {
        "ph": None,
        "fallback": "plaster_white",
        "tile_studs": 6.0,
        "tint": (0.92, 0.90, 0.85),
        "rough_mul": 0.56,
        "normal_str": 0.35,
        "disp_scale": 0.005,
        "grime": 0.08,
        "macro_var": 0.08,
    },
    "iron_architectural": {
        "ph": None,
        "fallback": "metal_dark",
        "tile_studs": 4.5,
        "tint": (0.14, 0.15, 0.17),
        "rough_mul": 0.62,
        "metal": 0.88,
        "normal_str": 0.65,
        "disp_scale": 0.005,
        "grime": 0.14,
        "macro_var": 0.16,
    },
    "brass_hardware": {
        "ph": None,
        "fallback": "metal_brushed",
        "tile_studs": 3.0,
        "tint": (0.86, 0.66, 0.28),
        "rough_mul": 0.42,
        "metal": 0.94,
        "normal_str": 0.40,
        "disp_scale": 0.003,
        "grime": 0.04,
        "macro_var": 0.08,
    },
    "awning_forest_canvas": {
        "ph": None,
        "fallback": "fabric_awning",
        "tile_studs": 2.2,
        "tint": (0.14, 0.30, 0.24),
        "rough_mul": 1.05,
        "normal_str": 1.32,
        "disp_scale": 0.01,
        "grime": 0.14,
        "macro_var": 0.18,
        "sheen": 0.05,
        "sheen_roughness": 0.75,
        "specular_ior_level": 0.26,
        "canvas_weave_bump": 0.22,
    },
    "awning_burgundy_canvas": {
        "ph": None,
        "fallback": "fabric_awning",
        "tile_studs": 2.2,
        "tint": (0.42, 0.14, 0.15),
        "rough_mul": 1.05,
        "normal_str": 1.32,
        "disp_scale": 0.01,
        "grime": 0.14,
        "macro_var": 0.18,
        "sheen": 0.05,
        "sheen_roughness": 0.75,
        "specular_ior_level": 0.26,
        "canvas_weave_bump": 0.22,
    },
    "tree_pit_soil": {
        "ph": None,
        "scan": "Ground108@1K",
        "fallback": "asphalt_dark",
        "tile_studs": 3.0,
        "tint": (0.28, 0.21, 0.15),
        "rough_mul": 0.96,
        "normal_str": 1.35,
        "disp_scale": 0.03,
        "grime": 0.12,
        "macro_var": 0.28,
        "wetness": 0.22,
        "micro_bump": 0.14,
    },
    "tree_pit_iron": {
        "ph": None,
        "fallback": "metal_dark",
        "tile_studs": 3.5,
        "tint": (0.13, 0.14, 0.15),
        "rough_mul": 0.72,
        "metal": 0.84,
        "normal_str": 0.85,
        "disp_scale": 0.008,
        "grime": 0.26,
        "macro_var": 0.22,
        "wetness": 0.20,
        "micro_bump": 0.09,
    },
    # ---- Multi-Biome Roles: Coastal Waterfront Pavilion & Twilight Japanese Lantern Alley ----
    "travertine_stone": {
        "ph": "marble_01",
        "ph_raw": True,
        "fallback": "travertine",
        "tile_studs": 7.5,
        "tint": (0.95, 0.89, 0.78),
        "rough_mul": 0.86,
        "normal_str": 0.78,
        "disp_scale": 0.015,
        "grime": 0.08,
        "macro_var": 0.16,
        "micro_bump": 0.07,
        "rough_var": 0.06,
    },
    "coastal_sand": {
        "ph": "coast_sand_01",
        "ph_raw": True,
        "scan": "Ground108@1K",
        "fallback": "concrete_weathered",
        "tile_studs": 6.5,
        "tint": (0.94, 0.86, 0.72),
        "rough_mul": 0.92,
        "normal_str": 0.72,
        "disp_scale": 0.015,
        "grime": 0.0,
        "macro_var": 0.16,
        "micro_bump": 0.14,
        "sand_ripple_bump": 0.20,
        "sand_sparkle": 0.18,
    },
    "cedar_slats": {
        "ph": "japanese_cedar_planks",
        "ph_raw": True,
        "scan": "Wood066",
        "fallback": "wood_plank",
        "tile_studs": 5.5,
        "tint": (0.86, 0.64, 0.42),
        "rough_mul": 0.72,
        "normal_str": 0.92,
        "disp_scale": 0.014,
        "grime": 0.05,
        "macro_var": 0.14,
        "micro_bump": 0.04,
    },
    "dark_cedar_yakisugi": {
        "ph": "dark_wooden_planks",
        "ph_raw": True,
        "fallback": "timber_dark",
        "tile_studs": 5.2,
        "tint": (0.24, 0.19, 0.16),
        "rough_mul": 0.78,
        "normal_str": 1.25,
        "disp_scale": 0.025,
        "grime": 0.18,
        "macro_var": 0.18,
        "micro_bump": 0.07,
        "splash_damp": 0.22,
    },
    "roof_tile_slate": {
        "ph": "roof_slates_02",
        "ph_raw": True,
        "fallback": "slate_roof",
        "tile_studs": 5.0,
        "tint": (0.30, 0.35, 0.44),
        "rough_mul": 0.62,
        "normal_str": 1.35,
        "disp_scale": 0.045,
        "grime": 0.16,
        "macro_var": 0.18,
        "coat_weight": 0.22,
        "coat_roughness": 0.18,
    },
    "wet_alley_cobble": {
        "ph": "cobblestone_floor_08",
        "ph_raw": True,
        "fallback": "stone_dark",
        "tile_studs": 5.8,
        "tint": (0.44, 0.46, 0.50),
        "rough_mul": 0.68,
        "normal_str": 1.35,
        "disp_scale": 0.045,
        "grime": 0.18,
        "macro_var": 0.24,
        "wetness": 0.78,
        "micro_bump": 0.08,
        "rough_var": 0.08,
    },
    "bronze_arch": {
        "ph": None,
        "fallback": "metal_brushed",
        "tile_studs": 4.0,
        "tint": (0.26, 0.20, 0.14),
        "rough_mul": 0.46,
        "metal": 0.90,
        "normal_str": 0.42,
        "disp_scale": 0.004,
        "grime": 0.05,
        "macro_var": 0.10,
    },
    "paper_lantern_warm": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.0,
        "tint": (0.98, 0.76, 0.42),
        "rough_mul": 0.82,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "lantern_color": (1.0, 0.74, 0.36),
        "lantern_strength": 5.2,
    },
    "paper_lantern_crimson": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.0,
        "tint": (0.92, 0.22, 0.12),
        "rough_mul": 0.82,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "lantern_color": (0.96, 0.22, 0.11),
        "lantern_strength": 5.6,
    },
    "shoji_screen_warm": {
        "ph": None,
        "fallback": None,
        "tile_studs": 3.0,
        "tint": (0.98, 0.82, 0.56),
        "rough_mul": 0.84,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "shoji_color": (1.0, 0.76, 0.44),
        "shoji_strength": 2.0,
    },
    # ---- Crown-Jewel Venetian Piazza & Palazzo Roles ----
    "venetian_istrian_stone": {
        "ph": "white_sandstone_blocks_02",
        "ph_raw": True,
        "fallback": "travertine",
        "tile_studs": 7.0,
        "tint": (0.93, 0.90, 0.84),
        "rough_mul": 0.86,
        "normal_str": 0.90,
        "disp_scale": 0.02,
        "grime": 0.14,
        "macro_var": 0.20,
        "micro_bump": 0.08,
        "rain_streaks": 0.22,
        "canal_moss": 0.58,
    },
    "venetian_terracotta_plaster": {
        "ph": "red_plaster_weathered",
        "fallback": "plaster_warm",
        "tile_studs": 7.5,
        "tint": (0.94, 0.78, 0.70),
        "rough_mul": 0.94,
        "normal_str": 0.95,
        "disp_scale": 0.022,
        "grime": 0.24,
        "macro_var": 0.28,
        "micro_bump": 0.07,
        "splash_damp": 0.26,
        "rain_streaks": 0.24,
    },
    "venetian_ochre_plaster": {
        "ph": "yellow_plaster_02",
        "fallback": "plaster_warm",
        "tile_studs": 7.5,
        "tint": (0.96, 0.88, 0.72),
        "rough_mul": 0.92,
        "normal_str": 0.92,
        "disp_scale": 0.022,
        "grime": 0.22,
        "macro_var": 0.26,
        "micro_bump": 0.07,
        "rough_var": 0.08,
        "splash_damp": 0.22,
        "rain_streaks": 0.22,
    },
    "venetian_cream_plaster": {
        "ph": "worn_plaster_wall",
        "fallback": "plaster_warm",
        "tile_studs": 8.0,
        "tint": (0.96, 0.92, 0.84),
        "rough_mul": 0.92,
        "normal_str": 0.82,
        "disp_scale": 0.018,
        "grime": 0.18,
        "macro_var": 0.22,
        "micro_bump": 0.05,
        "splash_damp": 0.18,
        "rain_streaks": 0.18,
    },
    "carrara_marble_check": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.6,
        "tint": (0.90, 0.89, 0.86),
        "rough_mul": 0.22,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "carrara_check": True,
    },
    "venetian_piazza_pavers": {
        "ph": "monastery_stone_floor",
        "fallback": "stone_dark",
        "tile_studs": 6.5,
        "tint": (0.62, 0.60, 0.56),
        "rough_mul": 0.72,
        "normal_str": 1.25,
        "disp_scale": 0.035,
        "grime": 0.18,
        "macro_var": 0.26,
        "wetness": 0.56,
        "micro_bump": 0.08,
        "rough_var": 0.09,
    },
    "verdigris_bronze": {
        "ph": None,
        "fallback": "metal_brushed",
        "tile_studs": 3.5,
        "tint": (0.34, 0.26, 0.16),
        "rough_mul": 0.46,
        "metal": 0.86,
        "normal_str": 0.55,
        "disp_scale": 0.005,
        "grime": 0.10,
        "macro_var": 0.16,
        "micro_bump": 0.06,
        "verdigris": 0.62,
    },
    "gondola_mahogany": {
        "ph": None,
        "scan": "Wood096",
        "fallback": "timber_dark",
        "tile_studs": 4.5,
        "tint": (0.18, 0.075, 0.045),
        "rough_mul": 0.22,
        "normal_str": 0.40,
        "disp_scale": 0.004,
        "grime": 0.0,
        "macro_var": 0.08,
        "coat_weight": 0.55,
        "coat_roughness": 0.04,
    },
    "crimson_velvet": {
        "ph": None,
        "fallback": "fabric_awning",
        "tile_studs": 1.8,
        "tint": (0.48, 0.055, 0.075),
        "rough_mul": 1.05,
        "normal_str": 0.65,
        "disp_scale": 0.005,
        "grime": 0.0,
        "macro_var": 0.10,
        "sheen": 0.45,
        "sheen_roughness": 0.48,
        "sheen_tint_boost": 1.45,
        "specular_ior_level": 0.20,
    },
    "terracotta_roof_tile": {
        "ph": "clay_roof_tiles_02",
        "ph_raw": True,
        "fallback": "brick_red",
        "tile_studs": 5.5,
        "tint": (0.86, 0.56, 0.42),
        "rough_mul": 0.90,
        "normal_str": 1.35,
        "disp_scale": 0.05,
        "grime": 0.18,
        "macro_var": 0.24,
        "micro_bump": 0.07,
    },
    "venetian_lantern_glass": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.0,
        "tint": (1.0, 0.58, 0.16),
        "rough_mul": 0.28,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "lantern_glass_color": (1.0, 0.58, 0.16),
        "lantern_glass_strength": 3.2,
    },
    "venetian_window_warm": {
        "ph": None,
        "fallback": None,
        "tile_studs": 3.0,
        "tint": (1.0, 0.62, 0.24),
        "rough_mul": 0.08,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "venetian_window_color": (1.0, 0.62, 0.24),
        "venetian_window_strength": 1.45,
    },
    # ---- Dark Exoplanet Colony Roles ("Erebus-9: Obsidian Rift Colony") ----
    "obsidian_basalt_terrain": {
        "ph": "rock_face_03",
        "ph_raw": True,
        "fallback": "slate_roof",
        "tile_studs": 12.0,
        "tint": (0.38, 0.42, 0.50),
        "rough_mul": 0.62,
        "normal_str": 1.35,
        "disp_scale": 0.065,
        "grime": 0.0,
        "macro_var": 0.30,
        "micro_bump": 0.14,
        "rough_var": 0.12,
        "triplanar_box": True,
        "box_blend": 0.28,
        "slope_volcanic_ash": True,
        "coat_weight": 0.20,
        "coat_roughness": 0.22,
    },
    "magma_fissure_glow": {
        "ph": None,
        "fallback": None,
        "tile_studs": 6.0,
        "tint": (0.06, 0.055, 0.065),
        "rough_mul": 0.76,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "magma_fissure": True,
    },
    "titanium_hull_dark": {
        "ph": None,
        "fallback": "metal_brushed",
        "tile_studs": 6.5,
        "tint": (0.32, 0.36, 0.44),
        "rough_mul": 0.95,
        "rough_min": 0.34,
        "rough_max": 0.44,
        "metal": 0.65,
        "normal_str": 0.32,
        "disp_scale": 0.003,
        "grime": 0.04,
        "macro_var": 0.12,
        "micro_bump": 0.03,
    },
    "titanium_trim_light": {
        "ph": None,
        "fallback": "metal_brushed",
        "tile_studs": 5.0,
        "tint": (0.42, 0.46, 0.54),
        "rough_mul": 0.38,
        "metal": 0.88,
        "normal_str": 0.25,
        "disp_scale": 0.002,
        "grime": 0.05,
        "macro_var": 0.10,
    },
    "grated_steel_catwalk": {
        "ph": "metal_grate_rusty",
        "ph_raw": True,
        "fallback": "metal_dark",
        "tile_studs": 2.4,
        "tint": (0.36, 0.40, 0.46),
        "rough_mul": 0.56,
        "metal": 0.82,
        "normal_str": 0.85,
        "disp_scale": 0.008,
        "grime": 0.08,
        "macro_var": 0.14,
        "catwalk_tread_bump": 0.30,
    },
    "cantina_warm_oak": {
        "ph": "wood_floor",
        "fallback": "wood_floor",
        "tile_studs": 6.5,
        "tint": (0.76, 0.54, 0.34),
        "rough_mul": 0.66,
        "normal_str": 0.85,
        "disp_scale": 0.012,
        "grime": 0.04,
        "macro_var": 0.14,
        "coat_weight": 0.14,
        "coat_roughness": 0.18,
    },
    "biolum_crystal_cyan": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.0,
        "tint": (0.08, 0.85, 1.0),
        "rough_mul": 0.10,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "crystal_kind": "cyan",
    },
    "biolum_crystal_amethyst": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.0,
        "tint": (0.62, 0.22, 1.0),
        "rough_mul": 0.10,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "crystal_kind": "amethyst",
    },
    "holo_cyan_display": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.0,
        "tint": (0.08, 0.86, 1.0),
        "rough_mul": 0.18,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "scifi_emissive": {"color": (0.08, 0.86, 1.0), "strength": 2.6, "scanlines": True},
    },
    "beacon_amber_strip": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.0,
        "tint": (1.0, 0.48, 0.06),
        "rough_mul": 0.22,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "scifi_emissive": {"color": (1.0, 0.48, 0.06), "strength": 3.6, "scanlines": False},
    },
    "reactor_core_cyan": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.0,
        "tint": (0.10, 0.88, 1.0),
        "rough_mul": 0.14,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "scifi_emissive": {"color": (0.10, 0.88, 1.0), "strength": 4.2, "scanlines": True, "core_falloff": True},
    },
    "tungsten_interior_strip": {
        "ph": None,
        "fallback": None,
        "tile_studs": 2.0,
        "tint": (1.0, 0.66, 0.28),
        "rough_mul": 0.25,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "scifi_emissive": {"color": (1.0, 0.66, 0.28), "strength": 3.0, "scanlines": False},
    },
    "rubber_tire_tread": {
        "ph": None,
        "scan": "Rubber001",
        "fallback": "asphalt_dark",
        "tile_studs": 1.8,
        "tint": (0.09, 0.095, 0.105),
        "rough_mul": 0.92,
        "metal": 0.0,
        "normal_str": 0.90,
        "disp_scale": 0.004,
        "grime": 0.0,
        "macro_var": 0.10,
        "micro_bump": 0.14,
        "specular_ior_level": 0.32,
    },
    "alloy_wheel_metal": {
        "ph": None,
        "fallback": "metal_brushed",
        "tile_studs": 2.5,
        "tint": (0.76, 0.79, 0.84),
        "rough_mul": 0.32,
        "metal": 0.94,
        "normal_str": 0.22,
        "disp_scale": 0.002,
        "grime": 0.0,
        "macro_var": 0.06,
    },
    # ---- World v4.5 Gothic-Botanical Conservatory & Sunken Cloister Roles ----
    "gothic_limestone_mossy": {
        "ph": "mossy_stone_wall",
        "ph_raw": True,
        "fallback": "travertine",
        "tile_studs": 6.8,
        "tint": (0.90, 0.89, 0.82),
        "rough_mul": 0.92,
        "normal_str": 1.35,
        "disp_scale": 0.045,
        "grime": 0.20,
        "macro_var": 0.26,
        "micro_bump": 0.08,
        "rain_streaks": 0.22,
        "edge_wear": 0.20,
        "crevice_dirt": 0.32,
        "edge_color": (0.86, 0.84, 0.76),
        "crevice_color": (0.10, 0.14, 0.07),
    },
    "gothic_ashlar_stone": {
        "ph": "castle_wall_varriation",
        "ph_raw": True,
        "fallback": "travertine",
        "tile_studs": 6.5,
        "tint": (0.90, 0.87, 0.80),
        "rough_mul": 0.90,
        "normal_str": 1.25,
        "disp_scale": 0.035,
        "grime": 0.18,
        "macro_var": 0.24,
        "micro_bump": 0.07,
        "rain_streaks": 0.20,
        "edge_wear": 0.18,
        "crevice_dirt": 0.28,
        "edge_color": (0.90, 0.87, 0.79),
        "crevice_color": (0.12, 0.13, 0.09),
    },
    "wrought_iron_verdigris": {
        "ph": None,
        "fallback": "metal_dark",
        "tile_studs": 3.8,
        "tint": (0.13, 0.16, 0.16),
        "rough_mul": 0.56,
        "metal": 0.86,
        "normal_str": 0.65,
        "disp_scale": 0.005,
        "grime": 0.10,
        "macro_var": 0.16,
        "micro_bump": 0.06,
        "verdigris": 0.34,
        "edge_wear": 0.22,
        "crevice_dirt": 0.28,
        "edge_color": (0.50, 0.56, 0.54),
        "crevice_color": (0.07, 0.13, 0.11),
    },
    "antique_brass_burnished": {
        "ph": None,
        "fallback": "metal_brushed",
        "tile_studs": 2.8,
        "tint": (0.84, 0.63, 0.25),
        "rough_mul": 0.36,
        "rough_min": 0.16,
        "rough_max": 0.44,
        "metal": 0.95,
        "normal_str": 0.34,
        "disp_scale": 0.003,
        "grime": 0.04,
        "macro_var": 0.10,
        "micro_bump": 0.03,
        "edge_wear": 0.24,
        "crevice_dirt": 0.22,
        "edge_color": (0.98, 0.85, 0.48),
        "crevice_color": (0.14, 0.10, 0.04),
    },
    "dark_oak_library": {
        "ph": "oak_veneer_01",
        "ph_raw": True,
        "scan": "Wood096",
        "fallback": "timber_dark",
        "tile_studs": 4.8,
        "tint": (0.42, 0.27, 0.15),
        "rough_mul": 0.54,
        "normal_str": 0.68,
        "disp_scale": 0.008,
        "grime": 0.06,
        "macro_var": 0.14,
        "coat_weight": 0.22,
        "coat_roughness": 0.18,
        "edge_wear": 0.14,
        "crevice_dirt": 0.24,
        "edge_color": (0.58, 0.41, 0.24),
        "crevice_color": (0.08, 0.05, 0.03),
    },
    "stained_glass_rose": {
        "ph": None,
        "fallback": None,
        "tile_studs": 1.0,
        "tint": (1.0, 0.84, 0.42),
        "rough_mul": 0.08,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "stained_glass_rose": True,
        "strength": 2.2,
    },
    "aqueduct_pool_water": {
        "ph": None,
        "fallback": None,
        "tile_studs": 4.0,
        "tint": (0.02, 0.26, 0.24),
        "rough_mul": 0.035,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "aqueduct_pool_water": True,
    },
    "waterfall_foam_water": {
        "ph": None,
        "fallback": None,
        "tile_studs": 4.0,
        "tint": (0.86, 0.96, 0.98),
        "rough_mul": 0.18,
        "normal_str": 0.0,
        "disp_scale": 0.0,
        "grime": 0.0,
        "macro_var": 0.0,
        "waterfall_foam_water": True,
    },
    "gothic_valley_terrain": {
        "ph": None,
        "fallback": None,
        "tile_studs": 10.0,
        "tint": (0.76, 0.78, 0.72),
        "rough_mul": 0.85,
        "normal_str": 1.25,
        "disp_scale": 0.055,
        "grime": 0.0,
        "macro_var": 0.24,
        "multilayer_terrain": True,
    },
}


def resolve_v4_maps(role: str) -> tuple[dict[str, Any], dict[str, str]]:
    """Resolve role config + local 2K/4K PBR map paths (preferring cached Poly Haven, falling back to AmbientCG)."""
    cfg = dict(V4_TEXTURE_ROLES.get(role, V4_TEXTURE_ROLES["stone_cornice"]))
    maps: dict[str, str] = {}
    ph_id = cfg.get("ph")
    if ph_id:
        tdir = os.path.join(PH.cache_root(), "materials", "polyhaven", ph_id)
        for meta_fn in ("maps_4k.json", "maps_2k.json", "maps_1k.json"):
            mp = os.path.join(tdir, meta_fn)
            if os.path.isfile(mp):
                try:
                    import json

                    loaded = json.load(open(mp, encoding="utf-8"))
                    if loaded and all(os.path.isfile(p) for p in loaded.values()):
                        maps = loaded
                        break
                except Exception:
                    pass
        if not maps.get("color") and cfg.get("ph_raw") and os.path.isdir(tdir):
            # Discover raw cached Poly Haven PBR scans (e.g. *_diff_2k.jpg) for opt-in multi-biome roles
            for res_tag in ("4k", "2k", "1k"):
                cand: dict[str, str] = {}
                for key, suffix in (
                    ("color", f"{ph_id}_diff_{res_tag}.jpg"),
                    ("normal", f"{ph_id}_nor_gl_{res_tag}.jpg"),
                    ("roughness", f"{ph_id}_rough_{res_tag}.jpg"),
                    ("ao", f"{ph_id}_ao_{res_tag}.jpg"),
                    ("displacement", f"{ph_id}_disp_{res_tag}.jpg"),
                ):
                    p = os.path.join(tdir, suffix)
                    if os.path.isfile(p):
                        cand[key] = p
                if cand.get("color"):
                    maps = cand
                    break
    if not maps.get("color") and cfg.get("scan"):
        maps = dict(arch_pbr.resolve_scan_maps(str(cfg["scan"])) or {})
    if not maps.get("color") and cfg.get("fallback"):
        fb = arch_pbr.resolve_role_spec(str(cfg["fallback"]))
        maps = dict(fb.get("maps") or {})
    return cfg, maps


def _load_font(size: int, bold: bool = False):
    from PIL import ImageFont

    cands = (
        ["C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/calibrib.ttf"]
        if bold
        else ["C:/Windows/Fonts/georgia.ttf", "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/calibri.ttf"]
    )
    for fp in cands:
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def generate_graphic_textures(
    out_dir: str,
    force: bool = False,
    biome: str = "urban_bistro",
    sign_title: str | None = None,
    sign_subtitle: str | None = None,
) -> dict[str, str]:
    """Generate crisp, authentic graphic storytelling textures (storefront signboard, chalkboard menu,
    framed wall art paintings, botanical leaf alpha sprite, plus coastal & twilight-alley biome signage)."""
    os.makedirs(out_dir, exist_ok=True)
    biome_key = str(biome or "urban_bistro").strip().lower()
    expected: dict[str, str] = {
        "sign_storefront": os.path.join(out_dir, "sign_roast_bloom.png"),
        "chalkboard_menu": os.path.join(out_dir, "chalkboard_menu.png"),
        "wall_art_1": os.path.join(out_dir, "wall_art_1.png"),
        "wall_art_2": os.path.join(out_dir, "wall_art_2.png"),
        "leaf_sprig": os.path.join(out_dir, "botanical_leaf_sprig.png"),
    }
    want_coastal = biome_key in ("coastal_pavilion", "all")
    want_twilight = biome_key in ("twilight_alley", "all")
    want_venetian = biome_key in ("venetian_piazza", "all")
    want_exoplanet = biome_key in ("dark_exoplanet", "all")
    want_gothic = biome_key in ("gothic_conservatory", "all")
    if want_coastal:
        expected["sign_azure_sail"] = os.path.join(out_dir, "sign_azure_sail.png")
    if want_twilight:
        expected["sign_kurogane_ramen"] = os.path.join(out_dir, "sign_kurogane_ramen.png")
        expected["noren_kurogane"] = os.path.join(out_dir, "noren_kurogane.png")
        expected["lantern_kanji"] = os.path.join(out_dir, "lantern_kanji.png")
        expected["chalkboard_kurogane"] = os.path.join(out_dir, "chalkboard_kurogane.png")
    if want_venetian:
        expected["sign_san_lorenzo"] = os.path.join(out_dir, "sign_san_lorenzo.png")
        expected["chalkboard_san_lorenzo"] = os.path.join(out_dir, "chalkboard_san_lorenzo.png")
    if want_exoplanet:
        expected["sign_erebus_outpost"] = os.path.join(out_dir, "sign_erebus_outpost.png")
        expected["holo_planet_map"] = os.path.join(out_dir, "holo_planet_map.png")
        expected["panel_telemetry"] = os.path.join(out_dir, "panel_telemetry.png")
        expected["decal_airlock_warning"] = os.path.join(out_dir, "decal_airlock_warning.png")
    if want_gothic:
        expected["stained_glass_rose"] = os.path.join(out_dir, "stained_glass_rose.png")
        expected["sign_solstice_conservatory"] = os.path.join(out_dir, "sign_solstice_conservatory.png")

    if (not force) and all(os.path.isfile(p) and os.path.getsize(p) > 0 for p in expected.values()):
        res = dict(expected)
        if want_gothic:
            res["sign_biome"] = res["sign_solstice_conservatory"]
            res["chalkboard_biome"] = res["chalkboard_menu"]
        elif want_exoplanet:
            res["sign_biome"] = res["sign_erebus_outpost"]
            res["chalkboard_biome"] = res["panel_telemetry"]
        elif want_venetian:
            res["sign_biome"] = res["sign_san_lorenzo"]
            res["chalkboard_biome"] = res["chalkboard_san_lorenzo"]
        elif want_coastal:
            res["sign_biome"] = res["sign_azure_sail"]
            res["chalkboard_biome"] = res["chalkboard_menu"]
        elif want_twilight:
            res["sign_biome"] = res["sign_kurogane_ramen"]
            res["chalkboard_biome"] = res["chalkboard_kurogane"]
        else:
            res["sign_biome"] = res["sign_storefront"]
            res["chalkboard_biome"] = res["chalkboard_menu"]
        return res

    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    out: dict[str, str] = {}

    # 1. Storefront Fascia Signboard: "ROAST & BLOOM" in warm brushed gold on deep forest enamel!
    sign_path = os.path.join(out_dir, "sign_roast_bloom.png")
    rng = random.Random(42)
    # Subtle baked-enamel field variation & dark edge-vignette (built smoothly at low-res then upscaled)
    sw, sh = 192, 48
    enamel_lo = Image.new("RGB", (sw, sh))
    epix = enamel_lo.load()
    for y in range(sh):
        ny = abs((y + 0.5) / sh - 0.5) * 2.0  # 0 at center -> 1 at edge
        for x in range(sw):
            nx = abs((x + 0.5) / sw - 0.5) * 2.0
            edge = max(0.0, max(nx, ny) - 0.72) / 0.28
            corner = math.hypot(max(0.0, nx - 0.65), max(0.0, ny - 0.55))
            vig = max(0.70, 1.0 - 0.22 * (edge ** 1.6) - 0.14 * (corner ** 1.8))
            mottle = 1.0 + rng.uniform(-0.035, 0.035)
            k = vig * mottle
            epix[x, y] = (
                max(0, min(255, int(round(20 * k)))),
                max(0, min(255, int(round(42 * k)))),
                max(0, min(255, int(round(34 * k)))),
            )
    img = enamel_lo.filter(ImageFilter.GaussianBlur(radius=1.1)).resize((1536, 384), Image.BICUBIC)
    # Fine subtle vintage enamel micro-grain tile (blended lightly so flat regions have porcelain tooth)
    tile_e = Image.new("RGB", (128, 128))
    tp_e = tile_e.load()
    for ty in range(128):
        row_shift = rng.randint(-1, 1)
        for tx in range(128):
            dv = rng.randint(-5, 5) + row_shift
            tp_e[tx, ty] = (
                max(0, min(255, 20 + dv)),
                max(0, min(255, 42 + dv)),
                max(0, min(255, 34 + dv)),
            )
    grain_e = Image.new("RGB", (1536, 384))
    for gy in range(0, 384, 128):
        for gx in range(0, 1536, 128):
            grain_e.paste(tile_e, (gx, gy))
    img = Image.blend(img, grain_e, 0.16)
    draw = ImageDraw.Draw(img)
    # Recessed enamel frame shadow & beveled gold molding depth along outer/inner gold frames
    draw.rectangle([20, 20, 1520, 368], outline=(9, 20, 16), width=5)
    draw.rectangle([18, 18, 1518, 366], outline=(212, 174, 98), width=5)
    # Top/left warm-gold bevel highlight & bottom/right antique-gold shadow on outer frame
    draw.line([(17, 17), (1518, 17)], fill=(242, 212, 140), width=1)
    draw.line([(17, 17), (17, 366)], fill=(242, 212, 140), width=1)
    draw.line([(18, 367), (1519, 367)], fill=(146, 114, 54), width=1)
    draw.line([(1519, 18), (1519, 367)], fill=(146, 114, 54), width=1)
    draw.rectangle([23, 23, 1513, 361], outline=(11, 24, 19), width=2)
    draw.rectangle([32, 32, 1508, 356], outline=(10, 22, 17), width=2)
    draw.rectangle([30, 30, 1506, 354], outline=(168, 134, 72), width=2)
    draw.line([(30, 30), (1506, 30)], fill=(202, 168, 98), width=1)
    draw.line([(30, 30), (30, 354)], fill=(202, 168, 98), width=1)
    f_big = _load_font(128, bold=True)
    f_sub = _load_font(44, bold=False)
    # Ultra-subtle gilded relief drop-shadow behind typography
    draw.text((770, 151), "ROAST & BLOOM", fill=(10, 22, 17), font=f_big, anchor="mm")
    draw.text((768, 148), "ROAST & BLOOM", fill=(238, 204, 128), font=f_big, anchor="mm")
    draw.text((769, 288), "ARTISAN ESPRESSO  •  BAKERY  •  EST. 1928", fill=(10, 22, 17), font=f_sub, anchor="mm")
    draw.text((768, 286), "ARTISAN ESPRESSO  •  BAKERY  •  EST. 1928", fill=(214, 198, 164), font=f_sub, anchor="mm")
    img.save(sign_path)
    out["sign_storefront"] = sign_path

    # 2. Sidewalk A-Frame Chalkboard Menu
    chalk_path = os.path.join(out_dir, "chalkboard_menu.png")
    # Organic dusty slate background with faint chalk-eraser wipe clouds & recessed frame edge vignette
    cw, ch_h = 96, 128
    slate_lo = Image.new("RGB", (cw, ch_h))
    spix = slate_lo.load()
    for y in range(ch_h):
        ny = abs((y + 0.5) / ch_h - 0.5) * 2.0
        for x in range(cw):
            nx = abs((x + 0.5) / cw - 0.5) * 2.0
            edge = max(0.0, max(nx, ny) - 0.80) / 0.20
            vig = max(0.76, 1.0 - 0.22 * (edge ** 1.5))
            # Faint chalk-dust halo slightly stronger near center writing zone
            dust = rng.uniform(-2.5, 4.5) * (1.0 - 0.45 * max(nx, ny))
            spix[x, y] = (
                max(0, min(255, int(round((28 + dust) * vig)))),
                max(0, min(255, int(round((31 + dust) * vig)))),
                max(0, min(255, int(round((33 + dust) * vig)))),
            )
    d_wipe = ImageDraw.Draw(slate_lo, "RGBA")
    # Soft sweeping diagonal/curved eraser-dust wipes across the slate
    for _ in range(9):
        x0 = rng.randint(8, cw - 20)
        y0 = rng.randint(14, ch_h - 24)
        dx = rng.randint(-28, 28)
        dy = rng.randint(-12, 14)
        alpha = rng.randint(10, 22)
        d_wipe.line([(x0, y0), (x0 + dx, y0 + dy)], fill=(175, 178, 176, alpha), width=rng.randint(6, 14))
    ch = slate_lo.filter(ImageFilter.GaussianBlur(radius=3.8)).resize((768, 1024), Image.BICUBIC)
    # Fine mineral slate & residual chalk-dust micro-grain tile
    tile_c = Image.new("RGB", (128, 128))
    tp_c = tile_c.load()
    for ty in range(128):
        for tx in range(128):
            v = rng.randint(22, 42)
            if rng.random() < 0.04:
                v += rng.randint(6, 16)
            tp_c[tx, ty] = (min(255, v), min(255, v + 2), min(255, v + 3))
    grain_c = Image.new("RGB", (768, 1024))
    for gy in range(0, 1024, 128):
        for gx in range(0, 768, 128):
            grain_c.paste(tile_c, (gx, gy))
    ch = Image.blend(ch, grain_c, 0.28)

    # Render chalk lettering & border onto an RGBA overlay so strokes pick up faint chalk-tooth grain & dust halo
    txt_layer = Image.new("RGBA", (768, 1024), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(txt_layer)
    d2.rectangle([28, 28, 740, 996], outline=(228, 224, 210, 255), width=4)
    d2.text((384, 120), "FRESH BREWED", fill=(246, 216, 136, 255), font=_load_font(68, bold=True), anchor="mm")
    d2.text((384, 196), "DAILY SPECIALS", fill=(232, 232, 226, 255), font=_load_font(42, bold=False), anchor="mm")
    d2.line([(120, 244), (648, 244)], fill=(210, 205, 192, 255), width=3)
    items = [
        ("Espresso Double", "$4.50"),
        ("Honey Oat Latte", "$5.75"),
        ("Pour Over Single", "$5.25"),
        ("Cardamom Croissant", "$4.75"),
        ("Almond Tart", "$6.00"),
        ("Cold Brew Tonic", "$5.50"),
    ]
    f_it = _load_font(40, bold=False)
    for idx, (label, price) in enumerate(items):
        yy = 325 + idx * 96
        d2.text((84, yy), label, fill=(236, 234, 226, 255), font=f_it, anchor="lm")
        d2.text((684, yy), price, fill=(242, 208, 134, 255), font=f_it, anchor="rm")
    d2.text((384, 922), "COME ON IN — OPEN TIL 9PM", fill=(182, 218, 186, 255), font=_load_font(34, bold=True), anchor="mm")

    # Subtle chalk-dust halo behind strokes + subtle slate-tooth alpha modulation (keeps lettering crisp & organic)
    halo = txt_layer.filter(ImageFilter.GaussianBlur(radius=1.8))
    hr, hg, hb, ha = halo.split()
    ha = ha.point(lambda a: int(a * 0.16))
    halo = Image.merge("RGBA", (hr, hg, hb, ha))

    tooth_tile = Image.new("L", (64, 64))
    tt_p = tooth_tile.load()
    for ty in range(64):
        for tx in range(64):
            tt_p[tx, ty] = rng.randint(214, 255)
    tooth = Image.new("L", (768, 1024))
    for gy in range(0, 1024, 64):
        for gx in range(0, 768, 64):
            tooth.paste(tooth_tile, (gx, gy))
    tr, tg, tb, ta = txt_layer.split()
    ta = ImageChops.multiply(ta, tooth)
    txt_layer = Image.merge("RGBA", (tr, tg, tb, ta))

    ch_rgba = ch.convert("RGBA")
    ch_rgba.alpha_composite(halo)
    ch_rgba.alpha_composite(txt_layer)
    ch_rgba.convert("RGB").save(chalk_path)
    out["chalkboard_menu"] = chalk_path

    # 3. Framed Wall Art Paintings (2 warm painterly abstract/architectural prints!)
    for idx, palette in enumerate((
        [(234, 214, 184), (192, 114, 72), (56, 78, 86), (222, 174, 102)],
        [(224, 218, 204), (62, 92, 74), (168, 96, 62), (38, 48, 56)],
    )):
        ap = os.path.join(out_dir, f"wall_art_{idx+1}.png")
        art = Image.new("RGB", (512, 640), palette[0])
        da = ImageDraw.Draw(art)
        # Mat border
        da.rectangle([0, 0, 512, 640], fill=(242, 238, 230))
        da.rectangle([48, 56, 464, 584], fill=palette[0])
        if idx == 0:
            da.ellipse([110, 120, 410, 420], fill=palette[1])
            da.polygon([(48, 440), (220, 290), (464, 410), (464, 584), (48, 584)], fill=palette[2])
            da.ellipse([260, 150, 355, 245], fill=palette[3])
        else:
            da.rectangle([48, 350, 464, 584], fill=palette[3])
            da.ellipse([86, 130, 320, 460], fill=palette[1])
            da.ellipse([240, 220, 430, 490], fill=palette[2])
        art = art.filter(ImageFilter.GaussianBlur(radius=0.8))
        art.save(ap)
        out[f"wall_art_{idx+1}"] = ap

    # 4. Crisp Compound Multi-Leaf Botanical Twig Sprig (1024x1024 RGBA for street trees & wall ivy!)
    leaf_path = os.path.join(out_dir, "botanical_leaf_sprig.png")
    LSIZE = 1024
    lf = Image.new("RGBA", (LSIZE, LSIZE), (0, 0, 0, 0))
    dl = ImageDraw.Draw(lf)
    lrng = random.Random(108)

    # Gently curved, tapered dark woody central twig stem
    def _stem_x(y: float) -> float:
        t = (995.0 - y) / 670.0
        return 512.0 + math.sin(t * math.pi * 1.12) * 18.0 - 6.0 * t

    stem_ys = [995 - i * 16 for i in range(43)]  # 995 down to 323
    for idx in range(len(stem_ys) - 1):
        y0, y1 = stem_ys[idx], stem_ys[idx + 1]
        x0, x1 = _stem_x(y0), _stem_x(y1)
        t = idx / max(1, len(stem_ys) - 2)
        w_stem = max(4, int(round(13 * (1.0 - 0.65 * t))))
        dl.line([(x0, y0), (x1, y1)], fill=(68, 50, 33, 255), width=w_stem)
        if w_stem >= 6:
            dl.line([(x0 - 2, y0), (x1 - 2, y1)], fill=(96, 74, 49, 210), width=max(2, w_stem // 3))

    def _draw_serrated_leaf(
        length: float,
        half_w: float,
        base_col: tuple[int, int, int],
        tip_col: tuple[int, int, int],
        asym: float,
        n_teeth: int,
        seed_rng: random.Random,
    ):
        """Render one realistic pointed, serrated, pinnately veined leaf centered at its petiole base."""
        cs = 512
        cx_l, by_l = 256.0, 444.0
        sub = Image.new("RGBA", (cs, cs), (0, 0, 0, 0))

        # Build high-res ovate-lanceolate leaf outline with delicate forward-angled marginal serrations
        def _width_profile(s: float) -> float:
            # s=0 at petiole base -> s=1 at sharp acuminate tip; widest near s=0.38
            if s <= 0.0 or s >= 1.0:
                return 0.0
            body = (math.sin(math.pi * (s ** 0.78)) ** 0.92) * (1.0 - 0.14 * s)
            return max(0.0, body)

        right_pts: list[tuple[float, float]] = []
        left_pts: list[tuple[float, float]] = []
        steps = 96
        for i in range(steps + 1):
            s = i / steps
            w_base = half_w * _width_profile(s)
            # Subtle sawtooth serrations along s in [0.14, 0.94]
            tooth_r = 0.0
            tooth_l = 0.0
            if 0.14 < s < 0.94 and w_base > 6.0:
                env = math.sin(math.pi * (s - 0.14) / 0.80)
                ph_r = ((s - 0.14) / 0.80) * n_teeth
                ph_l = ph_r + 0.35
                # Asymmetric forward-pointing sawtooth wave (steep upper notch, gentle lower rise)
                fr_r = ph_r - math.floor(ph_r)
                fr_l = ph_l - math.floor(ph_l)
                saw_r = (fr_r / 0.72) if fr_r < 0.72 else (1.0 - (fr_r - 0.72) / 0.28)
                saw_l = (fr_l / 0.72) if fr_l < 0.72 else (1.0 - (fr_l - 0.72) / 0.28)
                amp = half_w * 0.085 * env
                tooth_r = amp * (saw_r - 0.35)
                tooth_l = amp * (saw_l - 0.35)
            curve_x = asym * math.sin(math.pi * s) * 14.0
            y = by_l - s * length
            right_pts.append((cx_l + curve_x + max(0.0, w_base * (1.0 + 0.04 * asym) + tooth_r), y))
            left_pts.append((cx_l + curve_x - max(0.0, w_base * (1.0 - 0.04 * asym) + tooth_l), y))
        poly = [(cx_l, by_l + 2.0)] + right_pts[1:-1] + [(cx_l + asym * 2.0, by_l - length)] + list(reversed(left_pts[1:-1]))

        # Crisp leaf silhouette mask
        mask = Image.new("L", (cs, cs), 0)
        ImageDraw.Draw(mask).polygon(poly, fill=255)

        # Shaded chlorophyll blade gradient (richer deep green at base & one half, warm sunlit green toward tip/margin)
        lo_s = 64
        blade_lo = Image.new("RGB", (lo_s, lo_s))
        bp = blade_lo.load()
        for gy in range(lo_s):
            py = (gy + 0.5) * (cs / lo_s)
            s = max(0.0, min(1.0, (by_l - py) / max(1.0, length)))
            for gx in range(lo_s):
                px = (gx + 0.5) * (cs / lo_s)
                dx = (px - cx_l) / max(1.0, half_w)
                side_shade = 0.94 if dx < 0.0 else 1.04  # natural gentle fold light/shadow across midrib
                edge_lift = 1.0 + 0.08 * min(1.0, abs(dx))
                mottle = 1.0 + seed_rng.uniform(-0.055, 0.055)
                k = side_shade * edge_lift * mottle
                r = int(round((base_col[0] * (1.0 - s) + tip_col[0] * s) * k))
                g = int(round((base_col[1] * (1.0 - s) + tip_col[1] * s) * k))
                b = int(round((base_col[2] * (1.0 - s) + tip_col[2] * s) * k))
                bp[gx, gy] = (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))
        blade = blade_lo.filter(ImageFilter.GaussianBlur(radius=0.8)).resize((cs, cs), Image.BICUBIC)
        sub.paste(blade, (0, 0), mask)

        # Delicate central midrib + curved pinnate lateral veins clipped strictly to leaf mask
        vein_layer = Image.new("RGBA", (cs, cs), (0, 0, 0, 0))
        dv = ImageDraw.Draw(vein_layer)
        vein_hi = (
            min(255, int(base_col[0] * 0.45 + tip_col[0] * 0.55 + 36)),
            min(255, int(base_col[1] * 0.45 + tip_col[1] * 0.55 + 40)),
            min(255, int(base_col[2] * 0.45 + tip_col[2] * 0.55 + 22)),
            215,
        )
        vein_soft = (vein_hi[0], vein_hi[1], vein_hi[2], 145)
        mid_shadow = (max(0, base_col[0] - 18), max(0, base_col[1] - 22), max(0, base_col[2] - 12), 110)

        # Tapered central midrib
        mid_segs = 18
        for mi in range(mid_segs):
            s0 = mi / mid_segs
            s1 = (mi + 1) / mid_segs
            mx0 = cx_l + asym * math.sin(math.pi * s0) * 14.0
            my0 = by_l - s0 * length
            mx1 = cx_l + asym * math.sin(math.pi * s1) * 14.0
            my1 = by_l - s1 * length
            mw = max(1, int(round(4.8 * (1.0 - 0.78 * s0))))
            dv.line([(mx0 + 1.5, my0), (mx1 + 1.5, my1)], fill=mid_shadow, width=mw)
            dv.line([(mx0, my0), (mx1, my1)], fill=vein_hi, width=mw)

        # 7 pairs of smoothly curved quadratic-Bezier pinnate lateral veins arcing forward toward serrations
        for vi in range(7):
            sv = 0.14 + vi * 0.105
            for side in (-1.0, 1.0):
                s_start = sv + (0.025 if side > 0 else 0.0)
                if s_start > 0.84:
                    continue
                mx = cx_l + asym * math.sin(math.pi * s_start) * 14.0
                my = by_l - s_start * length
                s_end = min(0.95, s_start + 0.17)
                w_end = half_w * _width_profile(s_end) * 0.88
                ex = cx_l + asym * math.sin(math.pi * s_end) * 14.0 + side * w_end
                ey = by_l - s_end * length
                # Smooth quadratic Bezier control point curving gracefully outward then forward
                cx_m = mx + side * w_end * 0.62
                cy_m = my - (my - ey) * 0.28
                vpts = []
                for bi in range(7):
                    bt = bi / 6.0
                    omt = 1.0 - bt
                    bx = omt * omt * mx + 2.0 * omt * bt * cx_m + bt * bt * ex
                    by = omt * omt * my + 2.0 * omt * bt * cy_m + bt * bt * ey
                    vpts.append((bx, by))
                vw = 2 if vi < 4 else 1
                dv.line(vpts, fill=vein_soft, width=vw)

        # Clip veins cleanly to leaf blade mask & composite
        vr, vg, vb, va = vein_layer.split()
        va = ImageChops.multiply(va, mask)
        sub.alpha_composite(Image.merge("RGBA", (vr, vg, vb, va)))

        # Crisp dark petiole stem nub at leaf base
        ds_sub = ImageDraw.Draw(sub)
        ds_sub.line([(cx_l, by_l + 20), (cx_l, by_l - 6)], fill=(74, 56, 36, 255), width=5)
        return sub

    # 7 naturally staggered compound twig leaves (all cleanly inside 1024x1024 with >=24px alpha margin!)
    # Format: (stem_y, side_sign, ang_deg, length, half_w, base_col, tip_col, asym, n_teeth, petiole_len)
    leaf_specs = [
        (805, -1, -55.0, 295.0, 88.0, (42, 86, 32), (62, 114, 42), -0.6, 11, 30),
        (778, +1, +52.0, 300.0, 90.0, (46, 92, 34), (68, 118, 44), +0.5, 11, 30),
        (630, -1, -48.0, 325.0, 98.0, (48, 96, 36), (74, 124, 46), -0.4, 12, 28),
        (600, +1, +46.0, 320.0, 96.0, (52, 100, 38), (78, 128, 48), +0.6, 12, 28),
        (462, -1, -38.0, 295.0, 88.0, (54, 104, 38), (82, 134, 50), -0.3, 10, 24),
        (438, +1, +36.0, 290.0, 86.0, (58, 108, 40), (86, 138, 52), +0.4, 10, 24),
        (332,  0,  -2.5, 290.0, 88.0, (60, 112, 42), (92, 144, 54), +0.2, 11, 16),
    ]
    for sy, side, ang_deg, l_len, hw, bcol, tcol, asym, teeth, plen in leaf_specs:
        sx = _stem_x(sy)
        rad = math.radians(ang_deg)
        # Branching woody petiole connecting central twig cleanly to leaf base
        px = sx + math.sin(rad) * plen
        py = sy - math.cos(rad) * plen
        dl.line([(sx, sy), (px, py)], fill=(72, 54, 35, 255), width=5)

        leaf_img = _draw_serrated_leaf(l_len, hw, bcol, tcol, asym, teeth, lrng)
        # Rotate around leaf base (256, 444) so petiole aligns seamlessly with (px, py)
        rot = leaf_img.rotate(-ang_deg, resample=Image.BICUBIC, center=(256, 444), expand=False)
        dest_x = int(round(px - 256))
        dest_y = int(round(py - 444))
        # Subtle soft drop shadow onto lower overlapping leaves
        sh_alpha = rot.split()[3].filter(ImageFilter.GaussianBlur(radius=4.0)).point(lambda a: int(a * 0.28))
        sh_img = Image.new("RGBA", rot.size, (18, 34, 14, 0))
        sh_img.putalpha(sh_alpha)
        # Only cast shadow onto existing opaque sprig pixels (never muddy the transparent background!)
        existing_a = lf.split()[3]
        sh_full = Image.new("RGBA", (LSIZE, LSIZE), (0, 0, 0, 0))
        sh_full.alpha_composite(sh_img, dest=(dest_x + 4, dest_y + 6))
        sr, sg, sb, sa = sh_full.split()
        sa = ImageChops.multiply(sa, existing_a)
        lf.alpha_composite(Image.merge("RGBA", (sr, sg, sb, sa)))
        lf.alpha_composite(rot, dest=(dest_x, dest_y))

    # Color-bleed transparent pixels to deep leaf-green RGB (keeping Alpha=0) to eliminate Cycles bilinear edge fringes!
    lr, lg, lb, la = lf.split()
    bg_pad = Image.new("RGB", (LSIZE, LSIZE), (48, 90, 36))
    bleed = Image.composite(lf.convert("RGB"), bg_pad, la)
    br, bg_c, bb = bleed.split()
    Image.merge("RGBA", (br, bg_c, bb, la)).save(leaf_path)
    out["leaf_sprig"] = leaf_path

    # 5. Coastal Waterfront Pavilion Fascia Signboard (`sign_azure_sail.png`, 1536x384)
    if want_coastal:
        az_path = os.path.join(out_dir, "sign_azure_sail.png")
        arng = random.Random(204)
        # Sleek brushed dark architectural bronze plate with subtle edge depth
        aw, ah = 192, 48
        brz_lo = Image.new("RGB", (aw, ah))
        bpix = brz_lo.load()
        for y in range(ah):
            ny = abs((y + 0.5) / ah - 0.5) * 2.0
            for x in range(aw):
                nx = abs((x + 0.5) / aw - 0.5) * 2.0
                edge = max(0.0, max(nx, ny) - 0.76) / 0.24
                vig = max(0.74, 1.0 - 0.20 * (edge ** 1.5))
                sheen = 1.0 + 0.05 * math.sin(nx * 2.2 + ny * 0.8) + arng.uniform(-0.025, 0.025)
                k = vig * sheen
                bpix[x, y] = (
                    max(0, min(255, int(round(40 * k)))),
                    max(0, min(255, int(round(32 * k)))),
                    max(0, min(255, int(round(26 * k)))),
                )
        az = brz_lo.filter(ImageFilter.GaussianBlur(radius=1.0)).resize((1536, 384), Image.BICUBIC)
        # Fine horizontal brushed-bronze metal grain
        btile = Image.new("RGB", (128, 64))
        btp = btile.load()
        for ty in range(64):
            streak = arng.randint(-3, 3)
            for tx in range(128):
                dv = streak + arng.randint(-2, 2)
                btp[tx, ty] = (max(0, min(255, 40 + dv)), max(0, min(255, 32 + dv)), max(0, min(255, 26 + dv)))
        bgrain = Image.new("RGB", (1536, 384))
        for gy in range(0, 384, 64):
            for gx in range(0, 1536, 128):
                bgrain.paste(btile, (gx, gy))
        az = Image.blend(az, bgrain, 0.18)
        da = ImageDraw.Draw(az)
        # Minimalist double champagne-gold hairline frame + top-left bevel catchlight
        da.rectangle([20, 20, 1516, 364], outline=(212, 184, 132), width=3)
        da.line([(20, 20), (1516, 20)], fill=(242, 220, 174), width=1)
        da.line([(20, 20), (20, 364)], fill=(242, 220, 174), width=1)
        da.rectangle([30, 30, 1506, 354], outline=(142, 118, 82), width=1)

        # Minimalist gold compass-rose & double coastal wave emblem on the left
        ecx, ecy = 172, 192
        da.ellipse([ecx - 72, ecy - 72, ecx + 72, ecy + 72], outline=(218, 190, 136), width=3)
        da.ellipse([ecx - 58, ecy - 58, ecx + 58, ecy + 58], outline=(156, 132, 92), width=1)
        # 4-point nautical compass star
        star_pts = [
            (ecx, ecy - 50), (ecx + 11, ecy - 11), (ecx + 50, ecy),
            (ecx + 11, ecy + 11), (ecx, ecy + 50), (ecx - 11, ecy + 11),
            (ecx - 50, ecy), (ecx - 11, ecy - 11),
        ]
        da.polygon(star_pts, fill=(224, 196, 140))
        da.ellipse([ecx - 7, ecy - 7, ecx + 7, ecy + 7], fill=(40, 32, 26))
        # Subtle turquoise-gold wave underline under compass
        for wy_off, wcol in ((78, (112, 188, 192)), (88, (206, 178, 126))):
            wpts = [(ecx - 64 + i * 8, ecy + wy_off + math.sin(i * 0.78) * 5.0) for i in range(17)]
            da.line(wpts, fill=wcol, width=3)

        # Vertical gold divider rule
        da.line([(292, 82), (292, 302)], fill=(182, 154, 108), width=2)

        t_coastal = sign_title or "AZURE SAIL"
        s_coastal = sign_subtitle or "WATERFRONT PAVILION  •  CAFE"
        f_az_big = _load_font(118, bold=True)
        f_az_sub = _load_font(38, bold=False)
        da.text((902, 146), t_coastal, fill=(18, 14, 11), font=f_az_big, anchor="mm")
        da.text((900, 144), t_coastal, fill=(246, 241, 230), font=f_az_big, anchor="mm")
        da.text((901, 266), s_coastal, fill=(18, 14, 11), font=f_az_sub, anchor="mm")
        da.text((900, 264), s_coastal, fill=(218, 192, 140), font=f_az_sub, anchor="mm")
        az.save(az_path)
        out["sign_azure_sail"] = az_path

    # 6. Twilight Japanese Lantern Alley Graphics (`sign_kurogane_ramen.png`, `noren_kurogane.png`, `lantern_kanji.png`)
    if want_twilight:
        krng = random.Random(309)

        # 6a. Kurogane Ramen Wooden/Enamel Shop Signboard (1536x384)
        kr_path = os.path.join(out_dir, "sign_kurogane_ramen.png")
        kw, kh = 192, 48
        wood_lo = Image.new("RGB", (kw, kh))
        wpix = wood_lo.load()
        for y in range(kh):
            ny = abs((y + 0.5) / kh - 0.5) * 2.0
            row_var = krng.uniform(-0.06, 0.06)
            for x in range(kw):
                nx = abs((x + 0.5) / kw - 0.5) * 2.0
                edge = max(0.0, max(nx, ny) - 0.74) / 0.26
                vig = max(0.68, 1.0 - 0.24 * (edge ** 1.6))
                k = vig * (1.0 + row_var + krng.uniform(-0.025, 0.025))
                wpix[x, y] = (
                    max(0, min(255, int(round(26 * k)))),
                    max(0, min(255, int(round(21 * k)))),
                    max(0, min(255, int(round(19 * k)))),
                )
        kr = wood_lo.filter(ImageFilter.GaussianBlur(radius=0.9)).resize((1536, 384), Image.BICUBIC)
        # Subtle charred-wood grain lines
        wtile = Image.new("RGB", (128, 64))
        wtp = wtile.load()
        for ty in range(64):
            gv = krng.randint(-4, 4)
            for tx in range(128):
                dv = gv + krng.randint(-2, 2)
                wtp[tx, ty] = (max(0, 26 + dv), max(0, 21 + dv), max(0, 19 + dv))
        wgrain = Image.new("RGB", (1536, 384))
        for gy in range(0, 384, 64):
            for gx in range(0, 1536, 128):
                wgrain.paste(wtile, (gx, gy))
        kr = Image.blend(kr, wgrain, 0.20)
        dk = ImageDraw.Draw(kr)
        # Warm cream outer border + rich vermilion inner rule
        dk.rectangle([18, 18, 1518, 366], outline=(236, 224, 198), width=5)
        dk.rectangle([30, 30, 1506, 354], outline=(196, 56, 38), width=3)
        # Geometric crimson Japanese kamon / hanko emblem on the left
        hcx, hcy = 166, 192
        dk.ellipse([hcx - 74, hcy - 74, hcx + 74, hcy + 74], fill=(184, 42, 30), outline=(238, 224, 196), width=4)
        dk.ellipse([hcx - 54, hcy - 54, hcx + 54, hcy + 54], outline=(242, 230, 206), width=3)
        # Stylized ramen bowl + rising steam arcs inside emblem
        dk.chord([hcx - 38, hcy - 4, hcx + 38, hcy + 42], start=0, end=180, fill=(242, 230, 206))
        dk.line([(hcx - 42, hcy + 16), (hcx + 42, hcy + 16)], fill=(242, 230, 206), width=4)
        dk.line([(hcx - 28, hcy + 4), (hcx + 36, hcy - 14)], fill=(242, 230, 206), width=4)
        dk.line([(hcx - 26, hcy - 4), (hcx + 36, hcy - 24)], fill=(242, 230, 206), width=3)
        for sx_off in (-16, 0, 16):
            spts = [(hcx + sx_off + math.sin(i * 1.1) * 4, hcy - 18 - i * 8) for i in range(4)]
            dk.line(spts, fill=(242, 230, 206), width=3)

        t_ramen = sign_title or "KUROGANE RAMEN"
        s_ramen = sign_subtitle or "NOODLES  •  IZAKAYA  •  OPEN LATE"
        f_kr_big = _load_font(104, bold=True)
        f_kr_sub = _load_font(40, bold=False)
        dk.text((884, 148), t_ramen, fill=(10, 8, 7), font=f_kr_big, anchor="mm")
        dk.text((882, 145), t_ramen, fill=(246, 236, 212), font=f_kr_big, anchor="mm")
        dk.text((883, 272), s_ramen, fill=(10, 8, 7), font=f_kr_sub, anchor="mm")
        dk.text((882, 270), s_ramen, fill=(232, 194, 126), font=f_kr_sub, anchor="mm")
        kr.save(kr_path)
        out["sign_kurogane_ramen"] = kr_path

        # 6b. Deep Indigo Woven Cotton Shop Curtain (`noren_kurogane.png`, 1024x640)
        nr_path = os.path.join(out_dir, "noren_kurogane.png")
        nr = Image.new("RGB", (1024, 640), (19, 32, 58))
        # Fine woven indigo cotton/linen cross-hatch texture
        ntile = Image.new("RGB", (64, 64))
        ntp = ntile.load()
        for ty in range(64):
            weft = 3 if (ty % 2 == 0) else -3
            for tx in range(64):
                warp = 3 if (tx % 2 == 0) else -3
                dv = weft + warp + krng.randint(-4, 4)
                ntp[tx, ty] = (
                    max(0, min(255, 19 + dv)),
                    max(0, min(255, 32 + dv)),
                    max(0, min(255, 58 + dv)),
                )
        ngrain = Image.new("RGB", (1024, 640))
        for gy in range(0, 640, 64):
            for gx in range(0, 1024, 64):
                ngrain.paste(ntile, (gx, gy))
        nr = Image.blend(nr, ngrain, 0.45)
        dn = ImageDraw.Draw(nr)
        # Subtle top rod hem & bottom border stripes in natural off-white dye
        dn.rectangle([0, 0, 1024, 42], fill=(14, 24, 44))
        dn.line([(0, 44), (1024, 44)], fill=(228, 224, 212), width=3)
        dn.line([(0, 594), (1024, 594)], fill=(228, 224, 212), width=4)
        dn.line([(0, 608), (1024, 608)], fill=(196, 192, 182), width=2)
        # Central crisp white Japanese circular kamon crest (iron-mountain geometric emblem + flanking diamond marks)
        ncx, ncy = 512, 318
        dn.ellipse([ncx - 146, ncy - 146, ncx + 146, ncy + 146], outline=(238, 234, 222), width=14)
        dn.ellipse([ncx - 118, ncy - 118, ncx + 118, ncy + 118], outline=(238, 234, 222), width=4)
        # Bold geometric inner kamon (3 stacked stylized peaks / horizontal iron-bar strokes)
        dn.polygon([(ncx, ncy - 86), (ncx + 86, ncy + 18), (ncx - 86, ncy + 18)], fill=(238, 234, 222))
        dn.polygon([(ncx, ncy - 34), (ncx + 54, ncy + 26), (ncx - 54, ncy + 26)], fill=(19, 32, 58))
        dn.rectangle([ncx - 74, ncy + 38, ncx + 74, ncy + 58], fill=(238, 234, 222))
        dn.rectangle([ncx - 48, ncy + 72, ncx + 48, ncy + 88], fill=(238, 234, 222))
        # Flanking panel minimalist vertical brushstroke diamond crests (cleanly centered on left/right panels)
        for fx in (172, 852):
            dn.ellipse([fx - 56, ncy - 56, fx + 56, ncy + 56], outline=(228, 224, 212), width=6)
            dn.polygon([(fx, ncy - 30), (fx + 30, ncy), (fx, ncy + 30), (fx - 30, ncy)], outline=(228, 224, 212), width=5)
            dn.ellipse([fx - 9, ncy - 9, fx + 9, ncy + 9], fill=(228, 224, 212))
        nr = nr.filter(ImageFilter.GaussianBlur(radius=0.4))
        nr.save(nr_path)
        out["noren_kurogane"] = nr_path

        # 6c. Traditional Washi Paper Lantern Texture (`lantern_kanji.png`, 512x512)
        lk_path = os.path.join(out_dir, "lantern_kanji.png")
        lk = Image.new("RGB", (512, 512), (244, 226, 188))
        # Organic washi paper fiber mottling
        wlo = Image.new("RGB", (64, 64))
        wlp = wlo.load()
        for y in range(64):
            for x in range(64):
                dv = krng.randint(-10, 10)
                wlp[x, y] = (max(0, min(255, 244 + dv)), max(0, min(255, 226 + dv)), max(0, min(255, 188 + dv)))
        lk = wlo.filter(ImageFilter.GaussianBlur(radius=1.2)).resize((512, 512), Image.BICUBIC)
        dlk = ImageDraw.Draw(lk)
        # Subtle horizontal bamboo rib lines across the lantern body
        for ry in range(32, 496, 40):
            dlk.line([(0, ry), (512, ry)], fill=(182, 152, 114), width=3)
            dlk.line([(0, ry + 2), (512, ry + 2)], fill=(252, 240, 212), width=1)
        # Vermilion top/bottom trim bands
        dlk.rectangle([0, 0, 512, 28], fill=(168, 38, 28))
        dlk.rectangle([0, 484, 512, 512], fill=(168, 38, 28))
        # Crisp bold sumi-ink geometric brush emblem repeated cleanly at X=128 & X=384 (visible from front & back!)
        for bx in (128, 384):
            # Bold vertical calligraphy-style brush emblem + crimson hanko stamp
            dlk.rectangle([bx - 42, 116, bx + 42, 134], fill=(24, 20, 18))
            dlk.rectangle([bx - 10, 96, bx + 10, 326], fill=(24, 20, 18))
            dlk.rectangle([bx - 52, 178, bx + 52, 198], fill=(24, 20, 18))
            dlk.rectangle([bx - 44, 178, bx - 28, 274], fill=(24, 20, 18))
            dlk.rectangle([bx + 28, 178, bx + 44, 274], fill=(24, 20, 18))
            dlk.rectangle([bx - 44, 258, bx + 44, 274], fill=(24, 20, 18))
            dlk.rectangle([bx - 58, 314, bx + 58, 332], fill=(24, 20, 18))
            # Small crimson hanko stamp below brush strokes
            dlk.rectangle([bx - 22, 360, bx + 22, 404], fill=(186, 40, 28))
            dlk.rectangle([bx - 14, 368, bx + 14, 396], outline=(244, 226, 188), width=3)
            dlk.line([(bx, 368), (bx, 396)], fill=(244, 226, 188), width=2)
        lk.save(lk_path)
        out["lantern_kanji"] = lk_path

        # 6d. Kurogane Ramen Sidewalk Chalkboard Menu (`chalkboard_kurogane.png`, 768x1024)
        ck_path = os.path.join(out_dir, "chalkboard_kurogane.png")
        ck_lo = Image.new("RGB", (96, 128))
        ckp = ck_lo.load()
        for y in range(128):
            ny = abs((y + 0.5) / 128 - 0.5) * 2.0
            for x in range(96):
                nx = abs((x + 0.5) / 96 - 0.5) * 2.0
                edge = max(0.0, max(nx, ny) - 0.80) / 0.20
                vig = max(0.75, 1.0 - 0.22 * (edge ** 1.5))
                dust = krng.uniform(-2.5, 4.5) * (1.0 - 0.45 * max(nx, ny))
                ckp[x, y] = (
                    max(0, min(255, int(round((27 + dust) * vig)))),
                    max(0, min(255, int(round((29 + dust) * vig)))),
                    max(0, min(255, int(round((32 + dust) * vig)))),
                )
        ck = ck_lo.filter(ImageFilter.GaussianBlur(radius=3.6)).resize((768, 1024), Image.BICUBIC)
        ck = Image.blend(ck, grain_c, 0.26)
        tk_layer = Image.new("RGBA", (768, 1024), (0, 0, 0, 0))
        dk2 = ImageDraw.Draw(tk_layer)
        dk2.rectangle([28, 28, 740, 996], outline=(228, 220, 204, 255), width=4)
        dk2.rectangle([38, 38, 730, 986], outline=(196, 68, 48, 220), width=2)
        dk2.text((384, 118), "KUROGANE RAMEN", fill=(246, 214, 134, 255), font=_load_font(54, bold=True), anchor="mm")
        dk2.text((384, 188), "TONIGHT'S SPECIALS", fill=(232, 230, 222, 255), font=_load_font(38, bold=False), anchor="mm")
        dk2.line([(116, 238), (652, 238)], fill=(214, 102, 78, 255), width=3)
        k_items = [
            ("Tonkotsu Ramen", "¥1,200"),
            ("Black Garlic Shoyu", "¥1,350"),
            ("Spicy Miso Ramen", "¥1,300"),
            ("Crispy Pork Gyoza", "¥650"),
            ("Warm Junmai Sake", "¥800"),
            ("Yuzu Highball", "¥750"),
        ]
        f_kit = _load_font(38, bold=False)
        for idx, (label, price) in enumerate(k_items):
            yy = 320 + idx * 96
            dk2.text((80, yy), label, fill=(238, 234, 224, 255), font=f_kit, anchor="lm")
            dk2.text((688, yy), price, fill=(242, 206, 132, 255), font=f_kit, anchor="rm")
        dk2.text((384, 922), "IRASSHAIMASE — OPEN TIL 2AM", fill=(236, 146, 122, 255), font=_load_font(31, bold=True), anchor="mm")
        tkr, tkg, tkb, tka = tk_layer.split()
        tka = ImageChops.multiply(tka, tooth)
        ck_rgba = ck.convert("RGBA")
        ck_rgba.alpha_composite(Image.merge("RGBA", (tkr, tkg, tkb, tka)))
        ck_rgba.convert("RGB").save(ck_path)
        out["chalkboard_kurogane"] = ck_path

    # 7. Venetian Piazza San Lorenzo Signage & Italian Chalkboard (`sign_san_lorenzo.png`, `chalkboard_san_lorenzo.png`)
    if want_venetian:
        vrng = random.Random(417)

        # 7a. Ornate Antique Gold-Leaf on Deep Venetian Emerald-Black Enamel (`sign_san_lorenzo.png`, 1536x384)
        sl_path = os.path.join(out_dir, "sign_san_lorenzo.png")
        vw, vh = 192, 48
        ven_lo = Image.new("RGB", (vw, vh))
        vpix = ven_lo.load()
        for y in range(vh):
            ny = abs((y + 0.5) / vh - 0.5) * 2.0
            for x in range(vw):
                nx = abs((x + 0.5) / vw - 0.5) * 2.0
                edge = max(0.0, max(nx, ny) - 0.70) / 0.30
                corner = math.hypot(max(0.0, nx - 0.62), max(0.0, ny - 0.52))
                vig = max(0.66, 1.0 - 0.24 * (edge ** 1.5) - 0.16 * (corner ** 1.8))
                k = vig * (1.0 + vrng.uniform(-0.035, 0.035))
                vpix[x, y] = (
                    max(0, min(255, int(round(13 * k)))),
                    max(0, min(255, int(round(31 * k)))),
                    max(0, min(255, int(round(26 * k)))),
                )
        sl = ven_lo.filter(ImageFilter.GaussianBlur(radius=1.1)).resize((1536, 384), Image.BICUBIC)
        sl = Image.blend(sl, grain_e, 0.14)
        ds = ImageDraw.Draw(sl)
        # Filigree antique-gold double border with corner medallions & inset enamel shadow
        ds.rectangle([20, 20, 1520, 368], outline=(6, 14, 11), width=5)
        ds.rectangle([18, 18, 1518, 366], outline=(218, 182, 104), width=5)
        ds.line([(17, 17), (1518, 17)], fill=(246, 220, 148), width=1)
        ds.line([(17, 17), (17, 366)], fill=(246, 220, 148), width=1)
        ds.rectangle([32, 32, 1504, 352], outline=(176, 142, 76), width=2)
        ds.rectangle([40, 40, 1496, 344], outline=(112, 92, 52), width=1)
        # Ornate Venetian diamond/quatrefoil corner filigree medallions
        for cx_c, cy_c in ((56, 56), (1480, 56), (56, 328), (1480, 328)):
            ds.ellipse([cx_c - 18, cy_c - 18, cx_c + 18, cy_c + 18], fill=(13, 31, 26), outline=(218, 182, 104), width=2)
            ds.polygon([(cx_c, cy_c - 11), (cx_c + 11, cy_c), (cx_c, cy_c + 11), (cx_c - 11, cy_c)], fill=(224, 190, 112))
            ds.ellipse([cx_c - 4, cy_c - 4, cx_c + 4, cy_c + 4], fill=(13, 31, 26))
        # Subtle gold center rule flourishes flanking subtitle
        ds.line([(208, 286), (372, 286)], fill=(182, 148, 82), width=2)
        ds.line([(1164, 286), (1328, 286)], fill=(182, 148, 82), width=2)
        for dx_f in (384, 1152):
            ds.polygon([(dx_f, 280), (dx_f + 6, 286), (dx_f, 292), (dx_f - 6, 286)], fill=(218, 182, 104))

        t_ven = sign_title or "CAFFÈ SAN LORENZO"
        s_ven = sign_subtitle or "VENEZIA  •  DAL 1742"
        f_v_big = _load_font(104, bold=True)
        f_v_sub = _load_font(42, bold=False)
        ds.text((770, 151), t_ven, fill=(6, 15, 12), font=f_v_big, anchor="mm")
        ds.text((768, 148), t_ven, fill=(242, 210, 134), font=f_v_big, anchor="mm")
        ds.text((769, 288), s_ven, fill=(6, 15, 12), font=f_v_sub, anchor="mm")
        ds.text((768, 286), s_ven, fill=(220, 200, 154), font=f_v_sub, anchor="mm")
        sl.save(sl_path)
        out["sign_san_lorenzo"] = sl_path

        # 7b. Venetian Sidewalk Chalkboard Menu (`chalkboard_san_lorenzo.png`, 768x1024)
        cv_path = os.path.join(out_dir, "chalkboard_san_lorenzo.png")
        cv_lo = Image.new("RGB", (96, 128))
        cvp = cv_lo.load()
        for y in range(128):
            ny = abs((y + 0.5) / 128 - 0.5) * 2.0
            for x in range(96):
                nx = abs((x + 0.5) / 96 - 0.5) * 2.0
                edge = max(0.0, max(nx, ny) - 0.80) / 0.20
                vig = max(0.75, 1.0 - 0.22 * (edge ** 1.5))
                dust = vrng.uniform(-2.5, 4.5) * (1.0 - 0.45 * max(nx, ny))
                cvp[x, y] = (
                    max(0, min(255, int(round((24 + dust) * vig)))),
                    max(0, min(255, int(round((30 + dust) * vig)))),
                    max(0, min(255, int(round((29 + dust) * vig)))),
                )
        d_vw = ImageDraw.Draw(cv_lo, "RGBA")
        for _ in range(8):
            x0 = vrng.randint(8, 76)
            y0 = vrng.randint(14, 104)
            d_vw.line([(x0, y0), (x0 + vrng.randint(-26, 26), y0 + vrng.randint(-12, 12))], fill=(178, 182, 178, vrng.randint(10, 20)), width=vrng.randint(6, 13))
        cv = cv_lo.filter(ImageFilter.GaussianBlur(radius=3.6)).resize((768, 1024), Image.BICUBIC)
        cv = Image.blend(cv, grain_c, 0.26)
        tv_layer = Image.new("RGBA", (768, 1024), (0, 0, 0, 0))
        dv2 = ImageDraw.Draw(tv_layer)
        dv2.rectangle([26, 26, 742, 998], outline=(228, 212, 174, 255), width=4)
        dv2.rectangle([38, 38, 730, 986], outline=(176, 152, 102, 220), width=2)
        dv2.text((384, 114), "CAFFÈ SAN LORENZO", fill=(246, 214, 134, 255), font=_load_font(52, bold=True), anchor="mm")
        dv2.text((384, 184), "VENEZIA  •  DAL 1742", fill=(228, 224, 212, 255), font=_load_font(34, bold=False), anchor="mm")
        dv2.line([(106, 232), (662, 232)], fill=(214, 186, 124, 255), width=3)
        v_items = [
            ("Espresso Veneziano", "€3.50"),
            ("Bellini Classico", "€9.00"),
            ("Spritz Veneziano", "€7.50"),
            ("Tiramisù della Casa", "€6.50"),
            ("Cicchetti Misti", "€8.00"),
            ("Cappuccino Cremoso", "€4.50"),
        ]
        f_vit = _load_font(37, bold=False)
        for idx, (label, price) in enumerate(v_items):
            yy = 314 + idx * 96
            dv2.text((78, yy), label, fill=(238, 234, 224, 255), font=f_vit, anchor="lm")
            dv2.text((690, yy), price, fill=(242, 206, 132, 255), font=f_vit, anchor="rm")
        dv2.text((384, 924), "BENVENUTI — TERRAZZA SUL CANALE", fill=(186, 220, 190, 255), font=_load_font(28, bold=True), anchor="mm")
        vhalo = tv_layer.filter(ImageFilter.GaussianBlur(radius=1.6))
        vhr, vhg, vhb, vha = vhalo.split()
        vha = vha.point(lambda a: int(a * 0.15))
        tvr, tvg, tvb, tva = tv_layer.split()
        tva = ImageChops.multiply(tva, tooth)
        cv_rgba = cv.convert("RGBA")
        cv_rgba.alpha_composite(Image.merge("RGBA", (vhr, vhg, vhb, vha)))
        cv_rgba.alpha_composite(Image.merge("RGBA", (tvr, tvg, tvb, tva)))
        cv_rgba.convert("RGB").save(cv_path)
        out["chalkboard_san_lorenzo"] = cv_path

    # 8. Dark Exoplanet Colony Graphics (`sign_erebus_outpost`, `holo_planet_map`, `panel_telemetry`, `decal_airlock_warning`)
    if want_exoplanet:
        erng = random.Random(909)

        # 8a. Illuminated Dark-Titanium Colony Header (`sign_erebus_outpost.png`, 1536x384)
        er_path = os.path.join(out_dir, "sign_erebus_outpost.png")
        ew, eh = 192, 48
        ti_lo = Image.new("RGB", (ew, eh))
        tip = ti_lo.load()
        for y in range(eh):
            ny = abs((y + 0.5) / eh - 0.5) * 2.0
            for x in range(ew):
                nx = abs((x + 0.5) / ew - 0.5) * 2.0
                edge = max(0.0, max(nx, ny) - 0.74) / 0.26
                vig = max(0.72, 1.0 - 0.22 * (edge ** 1.5))
                k = vig * (1.0 + 0.04 * math.sin(nx * 2.5) + erng.uniform(-0.025, 0.025))
                tip[x, y] = (
                    max(0, min(255, int(round(24 * k)))),
                    max(0, min(255, int(round(29 * k)))),
                    max(0, min(255, int(round(38 * k)))),
                )
        er = ti_lo.filter(ImageFilter.GaussianBlur(radius=1.0)).resize((1536, 384), Image.BICUBIC)
        ttile = Image.new("RGB", (128, 64))
        ttp = ttile.load()
        for ty in range(64):
            sv = erng.randint(-3, 3)
            for tx in range(128):
                dv = sv + erng.randint(-2, 2)
                ttp[tx, ty] = (max(0, 24 + dv), max(0, 29 + dv), max(0, 38 + dv))
        tgrain = Image.new("RGB", (1536, 384))
        for gy in range(0, 384, 64):
            for gx in range(0, 1536, 128):
                tgrain.paste(ttile, (gx, gy))
        er = Image.blend(er, tgrain, 0.18)
        de = ImageDraw.Draw(er)
        # Beveled aerospace border + cyan top accent bar + amber lower hazard accent bar
        de.rectangle([16, 16, 1520, 368], outline=(68, 82, 102), width=3)
        de.line([(16, 16), (1520, 16)], fill=(56, 214, 240), width=4)
        de.line([(16, 368), (1520, 368)], fill=(238, 146, 46), width=4)
        de.rectangle([28, 28, 1508, 356], outline=(42, 52, 66), width=1)
        # Milled hex corner bolts
        for bx, by in ((46, 46), (1490, 46), (46, 338), (1490, 338)):
            de.ellipse([bx - 8, by - 8, bx + 8, by + 8], fill=(46, 56, 70), outline=(92, 108, 130), width=2)
            de.ellipse([bx - 3, by - 3, bx + 3, by + 3], fill=(16, 20, 26))
        # Geometric hexagonal ringed-planet & rift sector emblem on the left
        hcx, hcy = 186, 192
        hex_pts = [(hcx + 76 * math.cos(math.radians(60 * k - 30)), hcy + 76 * math.sin(math.radians(60 * k - 30))) for k in range(6)]
        de.polygon(hex_pts, fill=(14, 22, 32), outline=(56, 214, 240), width=4)
        de.ellipse([hcx - 34, hcy - 34, hcx + 34, hcy + 34], fill=(22, 42, 58), outline=(140, 234, 248), width=3)
        # Tilted planetary ring across emblem
        rpts = [(hcx + 62 * math.cos(th), hcy + 18 * math.sin(th) - 18 * math.cos(th) * 0.45) for th in [i * 0.2 for i in range(33)]]
        de.line(rpts, fill=(242, 156, 52), width=4)
        # Glowing rift slash inside planet
        de.line([(hcx - 18, hcy + 14), (hcx - 2, hcy - 2), (hcx + 16, hcy - 12)], fill=(252, 132, 38), width=4)
        # Vertical divider & telemetry accent bars (with clean generous margin around centered header text!)
        de.line([(292, 72), (292, 312)], fill=(58, 186, 212), width=3)
        for bi, bw in enumerate((34, 52, 42, 26)):
            de.rectangle([1408, 134 + bi * 26, 1408 + bw, 146 + bi * 26], fill=(56, 214, 240) if bi != 2 else (242, 156, 52))

        t_exo = sign_title or "EREBUS-9  //  OBSIDIAN RIFT COLONY"
        s_exo = sign_subtitle or "SECTOR 04  •  GEOTHERMAL RESEARCH & BIO-DOME"
        f_ex_big = _load_font(46, bold=True)
        f_ex_sub = _load_font(31, bold=False)
        de.text((846, 148), t_exo, fill=(8, 12, 18), font=f_ex_big, anchor="mm")
        de.text((844, 145), t_exo, fill=(224, 246, 255), font=f_ex_big, anchor="mm")
        de.text((845, 256), s_exo, fill=(8, 12, 18), font=f_ex_sub, anchor="mm")
        de.text((844, 254), s_exo, fill=(244, 174, 74), font=f_ex_sub, anchor="mm")
        er.save(er_path)
        out["sign_erebus_outpost"] = er_path

        # 8b. Bio-Dome Holographic Exoplanet Rift Command Map (`holo_planet_map.png`, 1024x1024)
        hm_path = os.path.join(out_dir, "holo_planet_map.png")
        hm = Image.new("RGB", (1024, 1024), (6, 15, 25))
        dhm = ImageDraw.Draw(hm)
        # Fine Cartesian tactical grid
        for g in range(64, 1024, 64):
            dhm.line([(g, 0), (g, 1024)], fill=(12, 34, 52), width=1)
            dhm.line([(0, g), (1024, g)], fill=(12, 34, 52), width=1)
        # Concentric orbital telemetry rings & degree tick marks
        mcx, mcy = 512, 512
        for rad, col, w in ((440, (28, 138, 168), 3), (330, (22, 108, 136), 2), (210, (38, 178, 208), 2), (100, (56, 214, 240), 2)):
            dhm.ellipse([mcx - rad, mcy - rad, mcx + rad, mcy + rad], outline=col, width=w)
        for deg in range(0, 360, 10):
            ang = math.radians(deg)
            r0 = 426 if deg % 30 == 0 else 434
            dhm.line([(mcx + r0 * math.cos(ang), mcy + r0 * math.sin(ang)), (mcx + 448 * math.cos(ang), mcy + 448 * math.sin(ang))], fill=(62, 218, 242), width=2 if deg % 30 == 0 else 1)
        # Glowing cyan topographic caldera elevation contours
        for ring_i in range(5):
            rr = 140 + ring_i * 62
            cpts = []
            for k in range(49):
                th = 2.0 * math.pi * (k / 48.0)
                wob = 22.0 * math.sin(th * 3.0 + ring_i * 0.9) + 12.0 * math.cos(th * 5.0 - ring_i)
                cpts.append((mcx + (rr + wob) * math.cos(th), mcy + (rr + wob) * math.sin(th)))
            dhm.line(cpts, fill=(24, 152 + ring_i * 14, 186 + ring_i * 10), width=2)
        # Glowing molten amber Obsidian Magma Rift slicing diagonally across the caldera!
        rift_pts = [(118, 760), (240, 680), (368, 610), (508, 520), (642, 430), (776, 354), (906, 260)]
        dhm.line(rift_pts, fill=(142, 44, 14), width=26)
        dhm.line(rift_pts, fill=(238, 114, 26), width=12)
        dhm.line(rift_pts, fill=(255, 204, 88), width=4)
        # Colony Sector POI target callouts
        f_hm = _load_font(22, bold=True)
        for sx, sy, lbl, col in (
            (320, 370, "01 BIO-DOME", (82, 236, 255)),
            (250, 560, "02 CANTINA", (248, 186, 86)),
            (540, 330, "03 ROVER BAY", (82, 236, 255)),
            (695, 595, "04 CRYSTAL GROTTO", (196, 124, 255)),
            (512, 520, "MAGMA BRIDGE", (255, 166, 62)),
        ):
            dhm.ellipse([sx - 12, sy - 12, sx + 12, sy + 12], outline=col, width=3)
            dhm.ellipse([sx - 4, sy - 4, sx + 4, sy + 4], fill=col)
            dhm.line([(sx + 12, sy - 8), (sx + 32, sy - 24)], fill=col, width=2)
            dhm.text((sx + 36, sy - 26), lbl, fill=col, font=f_hm, anchor="lm")
        dhm.text((512, 46), "EREBUS-9  //  OBSIDIAN RIFT TOPOGRAPHIC TELEMETRY", fill=(116, 236, 255), font=_load_font(26, bold=True), anchor="mm")
        dhm.text((512, 978), "THERMAL OUTPUT: 4.2 GW   •   PRESSURE: 101.3 kPa   •   ORBITAL LINK: ACTIVE", fill=(242, 174, 72), font=_load_font(20, bold=False), anchor="mm")
        hm.save(hm_path)
        out["holo_planet_map"] = hm_path

        # 8c. Sci-Fi Telemetry Console Readout (`panel_telemetry.png`, 1024x640)
        pt_path = os.path.join(out_dir, "panel_telemetry.png")
        pt = Image.new("RGB", (1024, 640), (10, 16, 25))
        dpt = ImageDraw.Draw(pt)
        dpt.rectangle([12, 12, 1012, 628], outline=(48, 178, 206), width=3)
        dpt.rectangle([16, 16, 1008, 66], fill=(16, 34, 48))
        dpt.text((36, 41), "EREBUS-9 COLONY TELEMETRY  //  SECTOR 04", fill=(164, 240, 255), font=_load_font(26, bold=True), anchor="lm")
        dpt.text((986, 41), "NOMINAL", fill=(86, 238, 174), font=_load_font(24, bold=True), anchor="rm")
        # 4 Quadrant console panels
        for px0, py0, px1, py1, title, accent in (
            (28, 84, 502, 342, "SEISMIC RIFT ACTIVITY", (246, 152, 52)),
            (522, 84, 996, 342, "BIO-DOME ATMOSPHERE", (68, 224, 246)),
            (28, 358, 502, 612, "GEOTHERMAL REACTOR CORE", (68, 224, 246)),
            (522, 358, 996, 612, "AIRLOCK & SECTOR STATUS", (246, 176, 72)),
        ):
            dpt.rectangle([px0, py0, px1, py1], fill=(13, 22, 34), outline=(34, 64, 86), width=2)
            dpt.line([(px0, py0), (px1, py0)], fill=accent, width=3)
            dpt.text((px0 + 16, py0 + 22), title, fill=accent, font=_load_font(20, bold=True), anchor="lm")
        # Q1: Seismic rift jagged amber waveform
        for gy in range(138, 326, 36):
            dpt.line([(44, gy), (486, gy)], fill=(22, 38, 52), width=1)
        wpts = []
        for i in range(44):
            wx = 44 + i * 10
            amp = 54.0 if 16 <= i <= 26 else 18.0
            wy = 228 + int(math.sin(i * 1.4) * amp * erng.uniform(0.55, 1.0))
            wpts.append((wx, wy))
        dpt.line(wpts, fill=(248, 144, 42), width=4)
        dpt.text((484, 320), "RIFT THERMAL: 1,140 K  |  4.2 GW", fill=(246, 192, 114), font=_load_font(18, bold=False), anchor="rm")
        # Q2: Atmosphere horizontal bar gauges
        f_sm = _load_font(19, bold=False)
        for idx, (lbl, val_txt, pct, col) in enumerate((
            ("O2 MIX", "21.4%", 0.84, (68, 224, 246)),
            ("PRESSURE", "101.3 kPa", 0.92, (82, 238, 178)),
            ("TEMP", "21.5 C", 0.72, (246, 178, 76)),
            ("HUMIDITY", "48.0%", 0.56, (108, 198, 248)),
        )):
            by = 144 + idx * 46
            dpt.text((542, by), lbl, fill=(198, 222, 236), font=f_sm, anchor="lm")
            dpt.rectangle([660, by - 10, 886, by + 10], fill=(20, 34, 48), outline=(42, 74, 96), width=1)
            dpt.rectangle([662, by - 8, 662 + int(222 * pct), by + 8], fill=col)
            dpt.text((982, by), val_txt, fill=col, font=f_sm, anchor="rm")
        # Q3: Geothermal core circular gauge
        rcx, rcy = 152, 496
        dpt.ellipse([rcx - 76, rcy - 76, rcx + 76, rcy + 76], outline=(28, 68, 88), width=12)
        dpt.arc([rcx - 76, rcy - 76, rcx + 76, rcy + 76], start=-90, end=240, fill=(64, 228, 248), width=12)
        dpt.text((rcx, rcy - 6), "94%", fill=(214, 248, 255), font=_load_font(36, bold=True), anchor="mm")
        dpt.text((rcx, rcy + 24), "CORE", fill=(102, 212, 232), font=_load_font(16, bold=True), anchor="mm")
        for idx, line_t in enumerate(("COOLANT: 292 K", "CONTAINMENT: LOCKED", "TURBINE A: 1,840 RPM", "TURBINE B: 1,836 RPM")):
            dpt.text((254, 434 + idx * 38), line_t, fill=(184, 224, 238), font=_load_font(18, bold=False), anchor="lm")
        # Q4: Sector status badges
        for idx, (s_lbl, s_st, scol) in enumerate((
            ("AIRLOCK 04", "OPEN / SEALED", (82, 238, 178)),
            ("SKY-TUNNEL", "PRESSURIZED", (68, 224, 246)),
            ("ROVER BAY", "EXO-6X6 DOCKED", (246, 178, 76)),
            ("MAGMA BRIDGE", "BEACONS ACTIVE", (246, 146, 54)),
        )):
            sy = 424 + idx * 44
            dpt.ellipse([542, sy - 7, 556, sy + 7], fill=scol)
            dpt.text((572, sy), s_lbl, fill=(210, 228, 238), font=_load_font(19, bold=True), anchor="lm")
            dpt.text((980, sy), s_st, fill=scol, font=_load_font(18, bold=False), anchor="rm")
        pt.save(pt_path)
        out["panel_telemetry"] = pt_path

        # 8d. Industrial Bulkhead Airlock Warning Stencil (`decal_airlock_warning.png`, 1024x256)
        aw_path = os.path.join(out_dir, "decal_airlock_warning.png")
        aw_im = Image.new("RGB", (1024, 256), (26, 29, 35))
        daw = ImageDraw.Draw(aw_im)
        # Diagonal amber/black industrial hazard chevron bands along top & bottom margins
        for band_y0, band_y1 in ((0, 38), (218, 256)):
            daw.rectangle([0, band_y0, 1024, band_y1], fill=(228, 148, 32))
            for sx in range(-64, 1088, 64):
                daw.polygon([(sx, band_y1), (sx + 32, band_y1), (sx + 60, band_y0), (sx + 28, band_y0)], fill=(20, 22, 26))
        daw.line([(0, 40), (1024, 40)], fill=(78, 86, 98), width=3)
        daw.line([(0, 216), (1024, 216)], fill=(78, 86, 98), width=3)
        for bx, by in ((36, 72), (988, 72), (36, 184), (988, 184)):
            daw.ellipse([bx - 8, by - 8, bx + 8, by + 8], fill=(48, 54, 64), outline=(92, 100, 114), width=2)
        daw.text((512, 104), "SECTOR 04  //  PRESSURIZED AIRLOCK", fill=(244, 178, 64), font=_load_font(44, bold=True), anchor="mm")
        daw.text((512, 166), "ACCESS OPEN  •  MAINTAIN SEAL PROTOCOL", fill=(214, 232, 242), font=_load_font(28, bold=False), anchor="mm")
        aw_im.save(aw_path)
        out["decal_airlock_warning"] = aw_path

    # 9. Gothic-Botanical Solstice Conservatory Graphics (`stained_glass_rose.png`, `sign_solstice_conservatory.png`)
    if want_gothic:
        grng = random.Random(719)

        # 9a. Jewel-Toned Gothic Radial Stained-Glass Rose Window (`stained_glass_rose.png`, 1024x1024)
        rg_path = os.path.join(out_dir, "stained_glass_rose.png")
        RSIZE = 1024
        rcx, rcy = RSIZE // 2, RSIZE // 2
        rose = Image.new("RGB", (RSIZE, RSIZE), (10, 12, 13))
        dr = ImageDraw.Draw(rose)

        # Deep cathedral stained-glass jewel palette (high saturation for AgX luminance!)
        c_amber = (252, 188, 38)
        c_gold = (255, 218, 76)
        c_ruby = (224, 26, 36)
        c_sapphire = (26, 98, 236)
        c_emerald = (24, 174, 94)
        c_lead = (10, 12, 14)

        # Subtle blown-glass mottle field multiplied cleanly onto glass panes (keeps lead bars crisp black!)
        glo = Image.new("RGB", (128, 128))
        gpix = glo.load()
        for gy in range(128):
            for gx in range(128):
                v = int(round(228 + grng.uniform(-26, 26)))
                gpix[gx, gy] = (max(175, min(255, v)), max(175, min(255, v)), max(175, min(255, v)))
        glass_mottle = glo.filter(ImageFilter.GaussianBlur(radius=1.4)).resize((RSIZE, RSIZE), Image.BICUBIC)

        # Outer circular stone & lead perimeter frame
        dr.ellipse([rcx - 492, rcy - 492, rcx + 492, rcy + 492], fill=(16, 22, 34), outline=c_lead, width=22)

        # Outer ring: 24 alternating sapphire & emerald jewel border panes with dark lead mullions
        for i in range(24):
            a0 = i * 15.0
            a1 = (i + 1) * 15.0
            col = c_sapphire if (i % 2 == 0) else c_emerald
            dr.pieslice([rcx - 468, rcy - 468, rcx + 468, rcy + 468], start=a0, end=a1, fill=col, outline=c_lead, width=8)

        # Middle ring: 12 sweeping Gothic pointed lancet petals (alternating ruby-crimson & golden-amber!)
        dr.ellipse([rcx - 404, rcy - 404, rcx + 404, rcy + 404], fill=c_lead)
        for i in range(12):
            th_mid = math.radians(i * 30.0)
            th_l = math.radians(i * 30.0 - 11.5)
            th_r = math.radians(i * 30.0 + 11.5)
            pcol = c_ruby if (i % 2 == 0) else c_amber
            incol = c_gold if (i % 2 == 0) else c_ruby

            # Outer trefoil medallion perched above each lancet petal
            mcx = rcx + 422 * math.cos(th_mid)
            mcy = rcy + 422 * math.sin(th_mid)
            dr.ellipse([mcx - 36, mcy - 36, mcx + 36, mcy + 36], fill=c_lead)
            dr.ellipse([mcx - 28, mcy - 28, mcx + 28, mcy + 28], fill=c_gold if (i % 2 == 0) else c_sapphire)
            dr.ellipse([mcx - 13, mcy - 13, mcx + 13, mcy + 13], fill=c_ruby if (i % 2 == 0) else c_emerald, outline=c_lead, width=3)

            # Pointed Gothic lancet petal polygon (inner radius 148 -> pointed apex 384)
            petal_pts = [
                (rcx + 148 * math.cos(th_l * 0.99 + th_mid * 0.01), rcy + 148 * math.sin(th_l * 0.99 + th_mid * 0.01)),
                (rcx + 258 * math.cos(th_l), rcy + 258 * math.sin(th_l)),
                (rcx + 332 * math.cos(math.radians(i * 30.0 - 8.2)), rcy + 332 * math.sin(math.radians(i * 30.0 - 8.2))),
                (rcx + 382 * math.cos(th_mid), rcy + 382 * math.sin(th_mid)),
                (rcx + 332 * math.cos(math.radians(i * 30.0 + 8.2)), rcy + 332 * math.sin(math.radians(i * 30.0 + 8.2))),
                (rcx + 258 * math.cos(th_r), rcy + 258 * math.sin(th_r)),
                (rcx + 148 * math.cos(th_r * 0.99 + th_mid * 0.01), rcy + 148 * math.sin(th_r * 0.99 + th_mid * 0.01)),
            ]
            dr.polygon(petal_pts, fill=pcol, outline=c_lead)

            # Inner jewel diamond inset inside each petal for leaded sub-panes
            inset_pts = [
                (rcx + 188 * math.cos(th_mid), rcy + 188 * math.sin(th_mid)),
                (rcx + 266 * math.cos(math.radians(i * 30.0 - 6.0)), rcy + 266 * math.sin(math.radians(i * 30.0 - 6.0))),
                (rcx + 344 * math.cos(th_mid), rcy + 344 * math.sin(th_mid)),
                (rcx + 266 * math.cos(math.radians(i * 30.0 + 6.0)), rcy + 266 * math.sin(math.radians(i * 30.0 + 6.0))),
            ]
            dr.polygon(inset_pts, fill=incol, outline=c_lead)
            # Dark leaded cross-bar through each lancet
            dr.line(
                [
                    (rcx + 266 * math.cos(th_l), rcy + 266 * math.sin(th_l)),
                    (rcx + 266 * math.cos(th_r), rcy + 266 * math.sin(th_r)),
                ],
                fill=c_lead,
                width=5,
            )

            # Spandrel emerald/sapphire teardrop tucked between lancet tips
            th_sp = math.radians(i * 30.0 + 15.0)
            scx = rcx + 356 * math.cos(th_sp)
            scy = rcy + 356 * math.sin(th_sp)
            dr.ellipse([scx - 22, scy - 22, scx + 22, scy + 22], fill=c_emerald if (i % 2 == 0) else c_sapphire, outline=c_lead, width=5)

        # Inner sanctuary ring: 12 miniature sapphire/emerald/ruby mosaic wedges around golden sunburst oculus
        dr.ellipse([rcx - 166, rcy - 166, rcx + 166, rcy + 166], fill=c_lead)
        for i in range(12):
            a0 = i * 30.0
            a1 = (i + 1) * 30.0
            wcol = (c_sapphire, c_emerald, c_amber)[i % 3]
            dr.pieslice([rcx - 148, rcy - 148, rcx + 148, rcy + 148], start=a0, end=a1, fill=wcol, outline=c_lead, width=7)

        # Luminous golden-amber central solstice sunburst oculus
        dr.ellipse([rcx - 94, rcy - 94, rcx + 94, rcy + 94], fill=c_lead)
        for i in range(12):
            a0 = i * 30.0
            a1 = (i + 1) * 30.0
            dr.pieslice(
                [rcx - 82, rcy - 82, rcx + 82, rcy + 82],
                start=a0,
                end=a1,
                fill=c_gold if (i % 2 == 0) else c_amber,
                outline=c_lead,
                width=5,
            )
        dr.ellipse([rcx - 36, rcy - 36, rcx + 36, rcy + 36], fill=c_ruby, outline=c_lead, width=6)
        dr.ellipse([rcx - 18, rcy - 18, rcx + 18, rcy + 18], fill=c_gold, outline=c_lead, width=4)

        # Heavy cathedral stone & leaded radial tracery spokes + concentric rings
        for i in range(12):
            th = math.radians(i * 30.0 + 15.0)
            dr.line(
                [(rcx + 92 * math.cos(th), rcy + 92 * math.sin(th)), (rcx + 486 * math.cos(th), rcy + 486 * math.sin(th))],
                fill=c_lead,
                width=12,
            )
        for rad, lw_w in ((482, 20), (398, 14), (160, 12), (90, 10)):
            dr.ellipse([rcx - rad, rcy - rad, rcx + rad, rcy + rad], outline=c_lead, width=lw_w)

        # Multiply blown-glass antique texture softly so glass panes shimmer organically while lead stays dark
        rose = ImageChops.multiply(rose, glass_mottle)
        rose.save(rg_path)
        out["stained_glass_rose"] = rg_path

        # 9b. Carved Stone & Gilded Brass Header Plaque (`sign_solstice_conservatory.png`, 1536x384)
        sc_path = os.path.join(out_dir, "sign_solstice_conservatory.png")
        sw_g, sh_g = 192, 48
        st_lo = Image.new("RGB", (sw_g, sh_g))
        stpix = st_lo.load()
        for y in range(sh_g):
            ny = abs((y + 0.5) / sh_g - 0.5) * 2.0
            for x in range(sw_g):
                nx = abs((x + 0.5) / sw_g - 0.5) * 2.0
                edge = max(0.0, max(nx, ny) - 0.72) / 0.28
                corner = math.hypot(max(0.0, nx - 0.62), max(0.0, ny - 0.52))
                vig = max(0.68, 1.0 - 0.24 * (edge ** 1.5) - 0.14 * (corner ** 1.7))
                moss_hint = 1.0 + 0.05 * math.sin(nx * 3.2 - ny * 1.9)
                k = vig * (1.0 + grng.uniform(-0.045, 0.045))
                stpix[x, y] = (
                    max(0, min(255, int(round(36 * k)))),
                    max(0, min(255, int(round(40 * k * moss_hint)))),
                    max(0, min(255, int(round(34 * k)))),
                )
        sc = st_lo.filter(ImageFilter.GaussianBlur(radius=1.0)).resize((1536, 384), Image.BICUBIC)
        # Fine chiseled limestone mineral tooth
        stile = Image.new("RGB", (128, 128))
        stp = stile.load()
        for ty in range(128):
            for tx in range(128):
                dv = grng.randint(-8, 8)
                stp[tx, ty] = (max(0, 36 + dv), max(0, 40 + dv), max(0, 34 + dv))
        sgrain = Image.new("RGB", (1536, 384))
        for gy in range(0, 384, 128):
            for gx in range(0, 1536, 128):
                sgrain.paste(stile, (gx, gy))
        sc = Image.blend(sc, sgrain, 0.24)
        dsc = ImageDraw.Draw(sc)

        # Double beveled burnished-brass border + Gothic quatrefoil corner bosses
        dsc.rectangle([20, 20, 1520, 368], outline=(14, 16, 13), width=6)
        dsc.rectangle([18, 18, 1518, 366], outline=(214, 178, 96), width=5)
        dsc.line([(17, 17), (1518, 17)], fill=(246, 218, 142), width=2)
        dsc.line([(17, 17), (17, 366)], fill=(246, 218, 142), width=2)
        dsc.rectangle([32, 32, 1504, 352], outline=(158, 128, 66), width=2)
        for bx_c, by_c in ((56, 56), (1480, 56), (56, 328), (1480, 328)):
            dsc.ellipse([bx_c - 18, by_c - 18, bx_c + 18, by_c + 18], fill=(32, 36, 30), outline=(214, 178, 96), width=3)
            for qx, qy in ((0, -8), (8, 0), (0, 8), (-8, 0)):
                dsc.ellipse([bx_c + qx - 5, by_c + qy - 5, bx_c + qx + 5, by_c + qy + 5], fill=(224, 188, 108))
            dsc.ellipse([bx_c - 4, by_c - 4, bx_c + 4, by_c + 4], fill=(32, 36, 30))

        # Gilded Solstice Armillary / Sunburst Emblem on the left
        ecx, ecy = 176, 192
        dsc.ellipse([ecx - 72, ecy - 72, ecx + 72, ecy + 72], outline=(218, 182, 100), width=4)
        dsc.ellipse([ecx - 54, ecy - 54, ecx + 54, ecy + 54], outline=(168, 138, 72), width=2)
        # Tilted celestial ecliptic ellipse + polar axis
        epts = [
            (ecx + 64 * math.cos(th), ecy + 24 * math.sin(th) - 22 * math.cos(th) * 0.45)
            for th in [i * (2.0 * math.pi / 40.0) for i in range(41)]
        ]
        dsc.line(epts, fill=(238, 204, 122), width=3)
        dsc.line([(ecx - 30, ecy - 58), (ecx + 30, ecy + 58)], fill=(214, 178, 96), width=3)
        # 8-ray golden solstice star at center
        for ri in range(8):
            ang = math.radians(ri * 45.0)
            r_len = 28 if (ri % 2 == 0) else 18
            dsc.line([(ecx, ecy), (ecx + r_len * math.cos(ang), ecy + r_len * math.sin(ang))], fill=(246, 214, 126), width=3)
        dsc.ellipse([ecx - 10, ecy - 10, ecx + 10, ecy + 10], fill=(246, 214, 126), outline=(36, 40, 34), width=2)
        dsc.line([(286, 74), (286, 310)], fill=(176, 146, 78), width=2)

        t_goth = sign_title or "SOLSTICE CONSERVATORY"
        s_goth = sign_subtitle or "ARCHIVES  •  CLOISTER"
        f_g_big = _load_font(78, bold=True)
        f_g_sub = _load_font(40, bold=False)
        dsc.text((882, 149), t_goth, fill=(10, 12, 10), font=f_g_big, anchor="mm")
        dsc.text((880, 145), t_goth, fill=(242, 208, 124), font=f_g_big, anchor="mm")
        dsc.text((881, 266), s_goth, fill=(10, 12, 10), font=f_g_sub, anchor="mm")
        dsc.text((880, 264), s_goth, fill=(218, 206, 172), font=f_g_sub, anchor="mm")
        # Subtle brass accent lines flanking subtitle
        dsc.line([(472, 264), (602, 264)], fill=(176, 146, 78), width=2)
        dsc.line([(1158, 264), (1288, 264)], fill=(176, 146, 78), width=2)
        sc.save(sc_path)
        out["sign_solstice_conservatory"] = sc_path

    if want_gothic:
        out["sign_biome"] = out["sign_solstice_conservatory"]
        out["chalkboard_biome"] = out["chalkboard_menu"]
    elif want_exoplanet:
        out["sign_biome"] = out["sign_erebus_outpost"]
        out["chalkboard_biome"] = out["panel_telemetry"]
    elif want_venetian:
        out["sign_biome"] = out["sign_san_lorenzo"]
        out["chalkboard_biome"] = out["chalkboard_san_lorenzo"]
    elif want_coastal:
        out["sign_biome"] = out["sign_azure_sail"]
        out["chalkboard_biome"] = out["chalkboard_menu"]
    elif want_twilight:
        out["sign_biome"] = out["sign_kurogane_ramen"]
        out["chalkboard_biome"] = out["chalkboard_kurogane"]
    else:
        out["sign_biome"] = out["sign_storefront"]
        out["chalkboard_biome"] = out["chalkboard_menu"]

    return out


def generate_decal_textures(out_dir: str, force: bool = False) -> dict[str, str]:
    """Generate crisp 512x512 RGBA procedural weathering & narrative decal PNGs via PIL:
    `grime_streak`, `moss_patch`, `hazard_stripe`, `rust_stain`, and `poster_sheet`.
    All transparent borders are RGB color-bled so Cycles bilinear filtering produces zero dark box halos."""
    os.makedirs(out_dir, exist_ok=True)
    expected: dict[str, str] = {
        "grime_streak": os.path.join(out_dir, "decal_grime_streak.png"),
        "moss_patch": os.path.join(out_dir, "decal_moss_patch.png"),
        "hazard_stripe": os.path.join(out_dir, "decal_hazard_stripe.png"),
        "rust_stain": os.path.join(out_dir, "decal_rust_stain.png"),
        "poster_sheet": os.path.join(out_dir, "decal_poster_sheet.png"),
    }
    if (not force) and all(os.path.isfile(p) and os.path.getsize(p) > 0 for p in expected.values()):
        return dict(expected)

    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    S = 512
    rng = random.Random(517)

    def _bleed_rgba(im_rgba, pad_rgb: tuple[int, int, int]):
        r, g, b, a = im_rgba.split()
        bg = Image.new("RGB", im_rgba.size, pad_rgb)
        comp = Image.composite(im_rgba.convert("RGB"), bg, a)
        cr, cg, cb = comp.split()
        return Image.merge("RGBA", (cr, cg, cb, a))

    def _fbm_gray(octaves: list[tuple[int, int, float]], seed_offset: int = 0) -> Image.Image:
        """Fast pure-PIL multi-octave fractal fBM noise in L mode (0..255, zero blocky circles!)."""
        lr = random.Random(517 + seed_offset)
        acc = None
        w_sum = 0.0
        for gw, gh, weight in octaves:
            lo = Image.new("L", (max(2, gw), max(2, gh)))
            lo.putdata([lr.randint(0, 255) for _ in range(max(2, gw) * max(2, gh))])
            up = lo.resize((S, S), Image.BICUBIC)
            if acc is None:
                acc = up
                w_sum = weight
            else:
                w_sum += weight
                acc = Image.blend(acc, up, weight / w_sum)
        return acc if acc is not None else Image.new("L", (S, S), 128)

    # 1. `decal_grime_streak.png` -- photorealistic vertical rain-runoff soot & mineral streaks
    n_streak = _fbm_gray([(18, 4, 0.44), (42, 8, 0.30), (96, 20, 0.16), (220, 64, 0.10)], seed_offset=11)
    n_grit = _fbm_gray([(12, 12, 0.45), (40, 40, 0.35), (140, 140, 0.20)], seed_offset=19)
    spix = n_streak.load()
    gpix = n_grit.load()
    im_g = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out_gp = im_g.load()
    for y in range(S):
        ny = y / float(S - 1)
        # Smooth top entry fade (0..0.07) + long natural vertical runoff taper down to 0 at ny=0.96
        env_y = min(1.0, ny / 0.065) * (max(0.0, 1.0 - max(0.0, (ny - 0.06) / 0.90)) ** 1.45)
        for x in range(S):
            nx = x / float(S - 1)
            env_x = min(1.0, nx / 0.12) * min(1.0, (1.0 - nx) / 0.12)
            sv = spix[x, y] / 255.0
            gv = gpix[x, y] / 255.0
            # Sharpened streak channels that fade organically lower down
            streak_val = max(0.0, (sv - (0.34 + 0.24 * ny)) / 0.42)
            density = min(1.0, (streak_val * 0.85 + max(0.0, gv - 0.46) * 0.55) * env_y * env_x)
            al = int(round(max(0.0, min(1.0, density)) * 225))
            v_col = int(round(20 + 24 * (1.0 - density) + 12 * gv))
            out_gp[x, y] = (v_col + 3, v_col + 2, max(0, v_col - 2), al)
    _bleed_rgba(im_g, (28, 26, 22)).save(expected["grime_streak"])

    # 2. `decal_moss_patch.png` -- photorealistic velvety stone-moss & lichen cluster (fractal fBM!)
    n_macro = _fbm_gray([(7, 7, 0.52), (16, 16, 0.28), (38, 38, 0.14), (96, 96, 0.06)], seed_offset=31)
    n_micro = _fbm_gray([(32, 32, 0.35), (84, 84, 0.35), (210, 210, 0.30)], seed_offset=43)
    n_col = _fbm_gray([(10, 10, 0.45), (28, 28, 0.35), (90, 90, 0.20)], seed_offset=57)
    mpix = n_macro.load()
    fpix = n_micro.load()
    cpix = n_col.load()
    im_m = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out_mp = im_m.load()
    for y in range(S):
        dy = (y - 256.0) / 228.0
        for x in range(S):
            dx = (x - 256.0) / 228.0
            r_dist = math.hypot(dx * 0.94, dy * 1.04)
            # Soft radial cluster envelope with strict zero outer rim
            rad_env = max(0.0, min(1.0, (0.98 - r_dist) / 0.56))
            mv = mpix[x, y] / 255.0
            fv = fpix[x, y] / 255.0
            cv = cpix[x, y] / 255.0
            # Irregular fractal moss silhouette (lichen tendrils & micro-tuft edges, zero polka dots!)
            field = rad_env * 0.72 + mv * 0.48 + fv * 0.18 - 0.54
            al_f = max(0.0, min(1.0, field / 0.24)) * (1.0 if r_dist < 0.96 else 0.0)
            # Smooth edge rolloff & velvety micro-stipple shading
            shade = 0.68 + 0.52 * fv
            # Blend deep shadowed forest moss -> rich emerald -> warm sunlit olive tips
            r_c = int(round((24 + 58 * cv + 22 * max(0.0, fv - 0.55)) * shade))
            g_c = int(round((54 + 72 * cv + 28 * max(0.0, fv - 0.50)) * shade))
            b_c = int(round((16 + 24 * cv + 10 * max(0.0, fv - 0.60)) * shade))
            out_mp[x, y] = (
                max(0, min(255, r_c)),
                max(0, min(255, g_c)),
                max(0, min(255, b_c)),
                int(round(al_f * 246)),
            )
    _bleed_rgba(im_m, (42, 74, 24)).save(expected["moss_patch"])

    # 3. `decal_hazard_stripe.png` -- weathered chipped industrial amber/black diagonal floor warning band
    im_h = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    dh = ImageDraw.Draw(im_h)
    y_top, y_bot = 156, 356
    dh.rectangle([28, y_top, S - 28, y_bot], fill=(222, 148, 22, 255))
    for sx in range(-S, S * 2, 92):
        dh.polygon(
            [(sx, y_bot), (sx + 46, y_bot), (sx + 132, y_top), (sx + 86, y_top)],
            fill=(24, 25, 28, 255),
        )
    dh.rectangle([28, y_top, S - 28, y_top + 8], fill=(24, 25, 28, 255))
    dh.rectangle([28, y_bot - 8, S - 28, y_bot], fill=(24, 25, 28, 255))
    # Crisp fractal chipped-paint abrasion strictly inside the stripe rectangle (zero overhanging ovals!)
    n_chip = _fbm_gray([(14, 10, 0.35), (42, 30, 0.35), (128, 128, 0.30)], seed_offset=73)
    n_scuff = _fbm_gray([(20, 64, 0.50), (72, 180, 0.50)], seed_offset=89)
    chp = n_chip.load()
    scp = n_scuff.load()
    hpix = im_h.load()
    for y in range(S):
        for x in range(S):
            if x < 28 or x >= S - 28 or y < y_top or y >= y_bot:
                hpix[x, y] = (0, 0, 0, 0)
                continue
            # Slight extra paint flaking along worn edges & center traffic lane
            edge_wear_bias = 0.0
            if (y - y_top) < 16 or (y_bot - y) < 16:
                edge_wear_bias = 0.14
            elif (x - 28) < 16 or (S - 28 - x) < 16:
                edge_wear_bias = 0.14
            cv = chp[x, y] / 255.0
            sv = scp[x, y] / 255.0
            keep = (cv * 0.72 + sv * 0.28) - edge_wear_bias
            # Crisp paint flake threshold (real jagged chipped floor tape!)
            al_f = max(0.0, min(1.0, (keep - 0.30) / 0.09))
            r0, g0, b0, _ = hpix[x, y]
            # Subtle dusty grime tint across painted surface
            gr = 0.86 + 0.16 * sv
            hpix[x, y] = (
                max(0, min(255, int(round(r0 * gr)))),
                max(0, min(255, int(round(g0 * gr)))),
                max(0, min(255, int(round(b0 * gr)))),
                int(round(al_f * 242)),
            )
    _bleed_rgba(im_h, (132, 92, 24)).save(expected["hazard_stripe"])

    # 4. `decal_rust_stain.png` -- organic ferrous oxide bloom & downward drip stain beneath metal brackets
    n_rstr = _fbm_gray([(16, 4, 0.44), (42, 10, 0.32), (110, 32, 0.24)], seed_offset=103)
    n_rblm = _fbm_gray([(10, 10, 0.45), (30, 30, 0.35), (96, 96, 0.20)], seed_offset=117)
    rsp = n_rstr.load()
    rbp = n_rblm.load()
    im_r = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out_rp = im_r.load()
    for y in range(S):
        ny = y / float(S - 1)
        for x in range(S):
            nx = x / float(S - 1)
            dx = (nx - 0.5) / 0.24
            dy_top = (ny - 0.18) / 0.14
            # Organic iron-oxide halo around upper bracket + tapered downward drip curtain
            bloom = max(0.0, 1.0 - math.hypot(dx * 0.9, dy_top))
            drip_x = max(0.0, 1.0 - (abs(nx - 0.5) / 0.22) ** 1.6)
            drip_y = min(1.0, max(0.0, (ny - 0.10) / 0.08)) * (max(0.0, 1.0 - max(0.0, (ny - 0.16) / 0.78)) ** 1.35)
            sv = rsp[x, y] / 255.0
            bv = rbp[x, y] / 255.0
            streak = max(0.0, (sv - (0.36 + 0.18 * ny)) / 0.42) * drip_x * drip_y
            core = max(0.0, bloom * (0.55 + 0.75 * bv) - 0.18)
            dens = max(0.0, min(1.0, max(core, streak * 1.15)))
            edge_guard = min(1.0, nx / 0.10) * min(1.0, (1.0 - nx) / 0.10) * min(1.0, ny / 0.06) * min(1.0, (1.0 - ny) / 0.06)
            dens *= edge_guard
            # Deep dark-iron core -> rich burnt sienna -> warm ochre edges
            r_c = int(round(108 + 68 * bv + 22 * (1.0 - dens)))
            g_c = int(round(36 + 40 * bv + 18 * (1.0 - dens)))
            b_c = int(round(12 + 16 * bv))
            out_rp[x, y] = (
                max(0, min(255, r_c)),
                max(0, min(255, g_c)),
                max(0, min(255, b_c)),
                int(round(dens * 235)),
            )
    _bleed_rgba(im_r, (134, 54, 20)).save(expected["rust_stain"])

    # 5. `decal_poster_sheet.png` -- aged parchment botanical field-sketch / architectural notice pinned to stone
    im_p = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # Deckled slightly irregular parchment polygon with clean transparent outer margins
    poly_pts = []
    for x in range(64, 449, 24):
        poly_pts.append((x, 42 + rng.randint(-4, 4)))
    for y in range(44, 469, 24):
        poly_pts.append((448 + rng.randint(-4, 4), y))
    for x in range(448, 63, -24):
        poly_pts.append((x, 468 + rng.randint(-5, 5)))
    for y in range(466, 43, -24):
        poly_pts.append((64 + rng.randint(-4, 4), y))
    pmask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(pmask).polygon(poly_pts, fill=255)

    # Warm aged rag parchment surface with organic fractal foxing stains & subtle fiber tooth
    n_fox = _fbm_gray([(8, 8, 0.45), (22, 22, 0.35), (68, 68, 0.20)], seed_offset=131)
    fp = n_fox.load()
    paper = Image.new("RGB", (S, S))
    ppix = paper.load()
    for gy in range(S):
        ny = abs((gy + 0.5) / S - 0.5) * 2.0
        for gx in range(S):
            nx = abs((gx + 0.5) / S - 0.5) * 2.0
            edge = max(0.0, max(nx, ny) - 0.55) / 0.45
            fv = fp[gx, gy] / 255.0
            fox_darken = max(0.0, (fv - 0.58) / 0.42) * 0.18
            k = max(0.74, 1.0 - 0.22 * (edge ** 1.4) - fox_darken + (fv - 0.5) * 0.08)
            ppix[gx, gy] = (
                max(0, min(255, int(round(224 * k)))),
                max(0, min(255, int(round(205 * k)))),
                max(0, min(255, int(round(166 * k)))),
            )
    dp = ImageDraw.Draw(paper)
    # Crisp sepia architectural double frame & header typography
    ink = (54, 38, 26)
    ink_soft = (104, 78, 52)
    dp.rectangle([82, 60, 430, 450], outline=ink, width=3)
    dp.rectangle([90, 68, 422, 442], outline=ink_soft, width=1)
    dp.text((256, 98), "SOLSTICE ARCHIVES", fill=ink, font=_load_font(26, bold=True), anchor="mm")
    dp.text((256, 126), "BOTANICAL SPECIMEN  •  FOLIO IV", fill=ink_soft, font=_load_font(15, bold=False), anchor="mm")
    dp.line([(114, 144), (398, 144)], fill=ink, width=2)

    # Ink botanical fern & celestial compass field sketch inside poster
    sk_cx, sk_cy = 256, 258
    dp.ellipse([sk_cx - 82, sk_cy - 82, sk_cx + 82, sk_cy + 82], outline=ink_soft, width=2)
    dp.ellipse([sk_cx - 66, sk_cy - 66, sk_cx + 66, sk_cy + 66], outline=(138, 108, 74), width=1)
    # Botanical frond stem + paired ink leaves
    dp.line([(sk_cx, sk_cy + 68), (sk_cx, sk_cy - 68)], fill=(48, 72, 42), width=3)
    for li in range(5):
        ly = sk_cy + 46 - li * 24
        lw_i = 40 - li * 5
        for side in (-1, 1):
            dp.polygon(
                [(sk_cx, ly), (sk_cx + side * lw_i * 0.6, ly - 14), (sk_cx + side * lw_i, ly - 22), (sk_cx + side * lw_i * 0.45, ly + 2)],
                fill=(66, 96, 54),
                outline=(42, 62, 34),
            )
    dp.polygon([(sk_cx, sk_cy - 72), (sk_cx + 10, sk_cy - 48), (sk_cx, sk_cy - 42), (sk_cx - 10, sk_cy - 48)], fill=(66, 96, 54), outline=(42, 62, 34))

    # Handwritten-style catalog notes lines below sketch + wax seal accent
    dp.line([(114, 356), (398, 356)], fill=ink_soft, width=1)
    for li, y_ln in enumerate((376, 396, 416)):
        x_end = 382 if li < 2 else 306
        dp.line([(118, y_ln), (x_end, y_ln)], fill=ink_soft, width=2)
    # Deep crimson wax seal bottom-right
    dp.ellipse([348, 392, 392, 436], fill=(142, 34, 28), outline=(96, 22, 18), width=2)
    dp.ellipse([358, 402, 382, 426], outline=(196, 134, 96), width=2)
    # Brass corner tacks pinning parchment to masonry
    for px, py in ((86, 62), (426, 62)):
        dp.ellipse([px - 8, py - 8, px + 8, py + 8], fill=(176, 138, 64), outline=(62, 46, 22), width=2)
        dp.ellipse([px - 3, py - 4, px + 1, py], fill=(238, 210, 134))

    im_p.paste(paper, (0, 0), pmask)
    _bleed_rgba(im_p, (206, 188, 152)).save(expected["poster_sheet"])

    return expected


# ------------------------------------------------------------------ Blender Cycles Multi-Layer Shader Builders
def build_v4_material(
    mat_name: str,
    role: str,
    style_mode: str = "cinema_blender",
    uv_mode: str = "uv",
    overrides: dict[str, Any] | None = None,
    edge_wear: float = 0.0,
    crevice_dirt: float = 0.0,
):
    """Build a multi-layer anti-tiling weathered PBR material in Blender Cycles with 3-style support,
    optional automatic convex bevel edge-wear (`edge_wear`) and concave crevice-dirt (`crevice_dirt`)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    cfg, maps = resolve_v4_maps(role)
    if overrides:
        cfg.update(overrides)

    # Delegate specialized multi-biome procedural roles cleanly to their builders!
    if cfg.get("multilayer_terrain"):
        return build_multilayer_terrain_material(mat_name=mat_name, style_mode=style_mode)
    if cfg.get("stained_glass_rose"):
        return build_stained_glass_rose_material(
            image_path=cfg.get("image_path"),
            mat_name=mat_name,
            strength=float(cfg.get("strength", 2.2)),
            style_mode=style_mode,
        )
    if cfg.get("aqueduct_pool_water"):
        return build_aqueduct_pool_water_material(
            mat_name=mat_name,
            style_mode=style_mode,
            pool_center=tuple(cfg.get("pool_center", (18.0, -15.0))),
            splash_pos=tuple(cfg["splash_pos"]) if cfg.get("splash_pos") else None,
        )
    if cfg.get("waterfall_foam_water"):
        return build_waterfall_foam_material(mat_name=mat_name, style_mode=style_mode)
    if cfg.get("lantern_color"):
        return build_emissive_lantern_material(
            mat_name=mat_name,
            color=tuple(cfg["lantern_color"]),
            strength=float(cfg.get("lantern_strength", 5.2)),
            style_mode=style_mode,
        )
    if cfg.get("shoji_color"):
        return build_shoji_screen_material(
            mat_name=mat_name,
            color=tuple(cfg["shoji_color"]),
            strength=float(cfg.get("shoji_strength", 2.0)),
            style_mode=style_mode,
        )
    if cfg.get("carrara_check"):
        return build_carrara_marble_check_material(
            mat_name=mat_name,
            style_mode=style_mode,
            tile_size=float(cfg.get("tile_studs", 2.6)),
        )
    if cfg.get("lantern_glass_color"):
        return build_venetian_lantern_glass_material(
            mat_name=mat_name,
            color=tuple(cfg["lantern_glass_color"]),
            strength=float(cfg.get("lantern_glass_strength", 3.2)),
            style_mode=style_mode,
        )
    if cfg.get("venetian_window_color"):
        return build_venetian_window_warm_material(
            mat_name=mat_name,
            color=tuple(cfg["venetian_window_color"]),
            strength=float(cfg.get("venetian_window_strength", 1.45)),
            style_mode=style_mode,
        )
    if cfg.get("magma_fissure"):
        return build_magma_fissure_material(mat_name=mat_name, style_mode=style_mode)
    if cfg.get("crystal_kind"):
        return build_biolum_crystal_material(
            kind=str(cfg["crystal_kind"]),
            mat_name=mat_name,
            style_mode=style_mode,
        )
    if cfg.get("scifi_emissive"):
        se = cfg["scifi_emissive"]
        return build_scifi_emissive_material(
            mat_name=mat_name,
            color=tuple(se["color"]),
            strength=float(se.get("strength", 3.0)),
            scanlines=bool(se.get("scanlines", False)),
            core_falloff=bool(se.get("core_falloff", False)),
            style_mode=style_mode,
        )

    tile_studs = max(0.5, float(cfg.get("tile_studs", 7.0)))
    tint = tuple(float(c) for c in (cfg.get("tint") or (1.0, 1.0, 1.0))[:3])
    rough_mul = float(cfg.get("rough_mul", 1.0))
    rough_min = cfg.get("rough_min")
    rough_max = cfg.get("rough_max")
    metal_val = float(cfg.get("metal", 0.0))
    norm_str = float(cfg.get("normal_str", 1.0))
    disp_scale = float(cfg.get("disp_scale", 0.02))
    grime_amt = float(cfg.get("grime", 0.20))
    macro_var = float(cfg.get("macro_var", 0.20))
    wetness = float(cfg.get("wetness", 0.0))
    sheen_w = float(cfg.get("sheen", 0.0))
    sheen_rough = float(cfg.get("sheen_roughness", 0.62))
    sheen_tint_boost = float(cfg.get("sheen_tint_boost", 1.0))
    spec_ior_lvl = cfg.get("specular_ior_level")
    coat_w = float(cfg.get("coat_weight", 0.0))
    coat_r = float(cfg.get("coat_roughness", 0.18))
    canvas_weave_bump = float(cfg.get("canvas_weave_bump", 0.0))
    catwalk_tread_bump = float(cfg.get("catwalk_tread_bump", 0.0))
    sand_ripple_bump = float(cfg.get("sand_ripple_bump", 0.0))
    sand_sparkle = float(cfg.get("sand_sparkle", 0.0))
    micro_bump = float(cfg.get("micro_bump", 0.0))
    rough_var = float(cfg.get("rough_var", 0.0))
    splash_damp = float(cfg.get("splash_damp", 0.0))
    rain_streaks = float(cfg.get("rain_streaks", 0.0))
    canal_moss = float(cfg.get("canal_moss", 0.0))
    verdigris = float(cfg.get("verdigris", 0.0))
    ew_amt = float(edge_wear) if float(edge_wear) > 0.0 else float(cfg.get("edge_wear", 0.0))
    cd_amt = float(crevice_dirt) if float(crevice_dirt) > 0.0 else float(cfg.get("crevice_dirt", 0.0))
    edge_col_cfg = cfg.get("edge_color")
    crevice_col_cfg = cfg.get("crevice_color")

    if style_mode == "stylized_aaa":
        norm_str *= 0.42
        macro_var *= 0.55
        rough_mul = max(0.55, rough_mul * 1.12)
        disp_scale = 0.0
        canvas_weave_bump *= 0.35
        catwalk_tread_bump *= 0.45
        sand_ripple_bump *= 0.40
        sand_sparkle *= 0.25
        micro_bump *= 0.25
        rough_var *= 0.35
        splash_damp *= 0.45
        rain_streaks *= 0.40
        canal_moss *= 0.65
        ew_amt *= 0.45
        cd_amt *= 0.55

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    out_node = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")

    def _load(path: str, non_color: bool):
        im = bpy.data.images.load(path, check_existing=True)
        try:
            im.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
        except Exception:
            pass
        return im

    triplanar_box = bool(cfg.get("triplanar_box", False))
    box_blend = float(cfg.get("box_blend", 0.28 if triplanar_box else 0.25))
    slope_volcanic_ash = bool(cfg.get("slope_volcanic_ash", False))
    use_box = (uv_mode == "box") or triplanar_box
    tc = nt.nodes.new("ShaderNodeTexCoord")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.0 / tile_studs, 1.0 / tile_studs, 1.0 / tile_studs)
    if triplanar_box:
        nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    elif use_box:
        nt.links.new(geo.outputs["Position"], mp.inputs["Vector"])
    else:
        nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    def _tex(path: str, non_color: bool):
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = _load(path, non_color=non_color)
        if use_box:
            tn.projection = "BOX"
            tn.projection_blend = box_blend
        nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
        return tn

    # 1. Base Albedo + Tint + Scan AO + Dual-Scale Macro Grunge Breakup (kills visible brick/stone tiling!)
    if maps.get("color"):
        t_col = _tex(maps["color"], non_color=False)
        col_out = t_col.outputs["Color"]

        if style_mode == "stylized_aaa":
            hsv = nt.nodes.new("ShaderNodeHueSaturation")
            hsv.inputs["Saturation"].default_value = 1.34
            hsv.inputs["Value"].default_value = 1.08
            nt.links.new(col_out, hsv.inputs["Color"])
            col_out = hsv.outputs["Color"]

        mix_tint = nt.nodes.new("ShaderNodeMix")
        mix_tint.data_type = "RGBA"
        mix_tint.blend_type = "MULTIPLY"
        mix_tint.inputs["Factor"].default_value = 1.0
        mix_tint.inputs[7].default_value = (*tint, 1.0)
        nt.links.new(col_out, mix_tint.inputs[6])
        col_out = mix_tint.outputs[2]

        if maps.get("ao"):
            t_ao = _tex(maps["ao"], non_color=True)
            mix_sao = nt.nodes.new("ShaderNodeMix")
            mix_sao.data_type = "RGBA"
            mix_sao.blend_type = "MULTIPLY"
            mix_sao.inputs["Factor"].default_value = 0.60
            nt.links.new(col_out, mix_sao.inputs[6])
            nt.links.new(t_ao.outputs["Color"], mix_sao.inputs[7])
            col_out = mix_sao.outputs[2]
    else:
        rgb = nt.nodes.new("ShaderNodeRGB")
        rgb.outputs[0].default_value = (*tint, 1.0)
        col_out = rgb.outputs[0]

    # Dual-scale world-space macro + medium weathering variation (breaks repeating brick/stone/asphalt patterns!)
    if macro_var > 0.01:
        n_mac = nt.nodes.new("ShaderNodeTexNoise")
        n_mac.inputs["Scale"].default_value = 0.09
        n_mac.inputs["Detail"].default_value = 5.0
        n_mac.inputs["Roughness"].default_value = 0.62
        nt.links.new(geo.outputs["Position"], n_mac.inputs["Vector"])

        n_med = nt.nodes.new("ShaderNodeTexNoise")
        n_med.inputs["Scale"].default_value = 0.34
        n_med.inputs["Detail"].default_value = 4.0
        n_med.inputs["Roughness"].default_value = 0.58
        nt.links.new(geo.outputs["Position"], n_med.inputs["Vector"])

        mix_nm = nt.nodes.new("ShaderNodeMix")
        mix_nm.data_type = "FLOAT"
        mix_nm.inputs["Factor"].default_value = 0.32
        nt.links.new(n_mac.outputs["Fac"], mix_nm.inputs["A"])
        nt.links.new(n_med.outputs["Fac"], mix_nm.inputs["B"])

        ramp_m = nt.nodes.new("ShaderNodeValToRGB")
        ramp_m.color_ramp.elements[0].position = 0.28
        ramp_m.color_ramp.elements[0].color = (0.70, 0.68, 0.64, 1.0)
        ramp_m.color_ramp.elements[1].position = 0.76
        ramp_m.color_ramp.elements[1].color = (1.06, 1.04, 1.02, 1.0)
        nt.links.new(mix_nm.outputs["Result"], ramp_m.inputs["Fac"])
        mix_mac = nt.nodes.new("ShaderNodeMix")
        mix_mac.data_type = "RGBA"
        mix_mac.blend_type = "MULTIPLY"
        mix_mac.inputs["Factor"].default_value = macro_var
        nt.links.new(col_out, mix_mac.inputs[6])
        nt.links.new(ramp_m.outputs["Color"], mix_mac.inputs[7])
        col_out = mix_mac.outputs[2]

    # Geometric Cycles crevice AO (darkens corners, cornice undersides, window reveals!)
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 4
    ao.inputs["Distance"].default_value = 2.6
    nt.links.new(col_out, ao.inputs["Color"])
    if style_mode == "stylized_aaa":
        # Stylized warm-key / cool-indigo crevice AO shift for bold painterly separation from photoreal_roblox!
        ramp_sao = nt.nodes.new("ShaderNodeValToRGB")
        ramp_sao.color_ramp.elements[0].position = 0.18
        ramp_sao.color_ramp.elements[0].color = (0.46, 0.52, 0.74, 1.0)
        ramp_sao.color_ramp.elements[1].position = 0.85
        ramp_sao.color_ramp.elements[1].color = (1.03, 1.00, 0.96, 1.0)
        nt.links.new(ao.outputs["AO"], ramp_sao.inputs["Fac"])
        mix_ao = nt.nodes.new("ShaderNodeMix")
        mix_ao.data_type = "RGBA"
        mix_ao.blend_type = "MULTIPLY"
        mix_ao.inputs["Factor"].default_value = 0.58
        nt.links.new(col_out, mix_ao.inputs[6])
        nt.links.new(ramp_sao.outputs["Color"], mix_ao.inputs[7])
        col_out = mix_ao.outputs[2]
    else:
        mix_ao = nt.nodes.new("ShaderNodeMix")
        mix_ao.data_type = "RGBA"
        mix_ao.blend_type = "MULTIPLY"
        mix_ao.inputs["Factor"].default_value = 0.48
        nt.links.new(col_out, mix_ao.inputs[6])
        nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
        col_out = mix_ao.outputs[2]

    # World-Z base-of-wall rising dampness / sidewalk splash grime / Venetian canal waterline moss patina
    sep_xyz = None
    if grime_amt > 0.01 or splash_damp > 0.01 or canal_moss > 0.01:
        sep_xyz = nt.nodes.new("ShaderNodeSeparateXYZ")
        nt.links.new(geo.outputs["Position"], sep_xyz.inputs["Vector"])

    if grime_amt > 0.01:
        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.inputs["From Min"].default_value = 0.2
        mr.inputs["From Max"].default_value = 3.8
        mr.inputs["To Min"].default_value = grime_amt
        mr.inputs["To Max"].default_value = 0.0
        nt.links.new(sep_xyz.outputs["Z"], mr.inputs["Value"])
        mix_g = nt.nodes.new("ShaderNodeMix")
        mix_g.data_type = "RGBA"
        mix_g.blend_type = "MULTIPLY"
        mix_g.inputs[7].default_value = (0.36, 0.34, 0.31, 1.0)
        nt.links.new(mr.outputs["Result"], mix_g.inputs["Factor"])
        nt.links.new(col_out, mix_g.inputs[6])
        col_out = mix_g.outputs[2]

    # Organic noise-modulated foundation dampness / sidewalk splashback (bottom ~0..1.8 studs above sidewalk)
    splash_mask = None
    if splash_damp > 0.01:
        n_sp = nt.nodes.new("ShaderNodeTexNoise")
        n_sp.inputs["Scale"].default_value = 0.36
        n_sp.inputs["Detail"].default_value = 4.0
        n_sp.inputs["Roughness"].default_value = 0.60
        nt.links.new(geo.outputs["Position"], n_sp.inputs["Vector"])

        mr_sp_jit = nt.nodes.new("ShaderNodeMapRange")
        mr_sp_jit.clamp = True
        mr_sp_jit.inputs["From Min"].default_value = 0.25
        mr_sp_jit.inputs["From Max"].default_value = 0.75
        mr_sp_jit.inputs["To Min"].default_value = -0.42
        mr_sp_jit.inputs["To Max"].default_value = 0.42
        nt.links.new(n_sp.outputs["Fac"], mr_sp_jit.inputs["Value"])

        z_pert = nt.nodes.new("ShaderNodeMath")
        z_pert.operation = "ADD"
        nt.links.new(sep_xyz.outputs["Z"], z_pert.inputs[0])
        nt.links.new(mr_sp_jit.outputs["Result"], z_pert.inputs[1])

        mr_sp = nt.nodes.new("ShaderNodeMapRange")
        mr_sp.clamp = True
        mr_sp.inputs["From Min"].default_value = 0.45
        mr_sp.inputs["From Max"].default_value = 2.35
        mr_sp.inputs["To Min"].default_value = splash_damp
        mr_sp.inputs["To Max"].default_value = 0.0
        nt.links.new(z_pert.outputs["Value"], mr_sp.inputs["Value"])
        splash_mask = mr_sp.outputs["Result"]

        mix_sp = nt.nodes.new("ShaderNodeMix")
        mix_sp.data_type = "RGBA"
        mix_sp.blend_type = "MULTIPLY"
        mix_sp.inputs[7].default_value = (0.62, 0.60, 0.58, 1.0)
        nt.links.new(splash_mask, mix_sp.inputs["Factor"])
        nt.links.new(col_out, mix_sp.inputs[6])
        col_out = mix_sp.outputs[2]

    # Delicate vertical rain-streak / crevice runoff weathering on exterior brick & stone masonry
    streak_mask = None
    if rain_streaks > 0.01:
        mp_rs = nt.nodes.new("ShaderNodeMapping")
        mp_rs.inputs["Scale"].default_value = (0.55, 0.55, 0.085)
        nt.links.new(geo.outputs["Position"], mp_rs.inputs["Vector"])

        n_rs = nt.nodes.new("ShaderNodeTexNoise")
        n_rs.inputs["Scale"].default_value = 1.6
        n_rs.inputs["Detail"].default_value = 5.0
        n_rs.inputs["Roughness"].default_value = 0.62
        if "Distortion" in n_rs.inputs:
            n_rs.inputs["Distortion"].default_value = 0.12
        nt.links.new(mp_rs.outputs["Vector"], n_rs.inputs["Vector"])

        mr_rs = nt.nodes.new("ShaderNodeMapRange")
        mr_rs.clamp = True
        mr_rs.inputs["From Min"].default_value = 0.48
        mr_rs.inputs["From Max"].default_value = 0.78
        mr_rs.inputs["To Min"].default_value = 0.0
        mr_rs.inputs["To Max"].default_value = rain_streaks
        nt.links.new(n_rs.outputs["Fac"], mr_rs.inputs["Value"])
        streak_mask = mr_rs.outputs["Result"]

        mix_rs = nt.nodes.new("ShaderNodeMix")
        mix_rs.data_type = "RGBA"
        mix_rs.blend_type = "MULTIPLY"
        mix_rs.inputs[7].default_value = (0.76, 0.74, 0.70, 1.0)
        nt.links.new(streak_mask, mix_rs.inputs["Factor"])
        nt.links.new(col_out, mix_rs.inputs[6])
        col_out = mix_rs.outputs[2]

    # Venetian low-Z damp olive-moss canal patina band (Z < 3.2 along canal quays, bridge abutments & plinths)
    moss_mask = None
    if canal_moss > 0.01:
        n_ms = nt.nodes.new("ShaderNodeTexNoise")
        n_ms.inputs["Scale"].default_value = 0.42
        n_ms.inputs["Detail"].default_value = 5.0
        n_ms.inputs["Roughness"].default_value = 0.65
        nt.links.new(geo.outputs["Position"], n_ms.inputs["Vector"])

        mr_ms_j = nt.nodes.new("ShaderNodeMapRange")
        mr_ms_j.clamp = True
        mr_ms_j.inputs["From Min"].default_value = 0.25
        mr_ms_j.inputs["From Max"].default_value = 0.75
        mr_ms_j.inputs["To Min"].default_value = -0.55
        mr_ms_j.inputs["To Max"].default_value = 0.55
        nt.links.new(n_ms.outputs["Fac"], mr_ms_j.inputs["Value"])

        z_ms = nt.nodes.new("ShaderNodeMath")
        z_ms.operation = "ADD"
        nt.links.new(sep_xyz.outputs["Z"], z_ms.inputs[0])
        nt.links.new(mr_ms_j.outputs["Result"], z_ms.inputs[1])

        mr_ms = nt.nodes.new("ShaderNodeMapRange")
        mr_ms.clamp = True
        mr_ms.inputs["From Min"].default_value = 0.15
        mr_ms.inputs["From Max"].default_value = 3.20
        mr_ms.inputs["To Min"].default_value = canal_moss
        mr_ms.inputs["To Max"].default_value = 0.0
        nt.links.new(z_ms.outputs["Value"], mr_ms.inputs["Value"])
        moss_mask = mr_ms.outputs["Result"]

        mix_ms = nt.nodes.new("ShaderNodeMix")
        mix_ms.data_type = "RGBA"
        mix_ms.inputs[7].default_value = (0.16, 0.23, 0.13, 1.0)
        nt.links.new(moss_mask, mix_ms.inputs["Factor"])
        nt.links.new(col_out, mix_ms.inputs[6])
        col_out = mix_ms.outputs[2]

    # Antique Renaissance bronze crevice turquoise verdigris oxidation patina
    verdigris_mask = None
    if verdigris > 0.01:
        inv_ao = nt.nodes.new("ShaderNodeMath")
        inv_ao.operation = "SUBTRACT"
        inv_ao.use_clamp = True
        inv_ao.inputs[0].default_value = 1.0
        nt.links.new(ao.outputs["AO"], inv_ao.inputs[1])

        n_vg = nt.nodes.new("ShaderNodeTexNoise")
        n_vg.inputs["Scale"].default_value = 1.4
        n_vg.inputs["Detail"].default_value = 5.0
        n_vg.inputs["Roughness"].default_value = 0.62
        nt.links.new(geo.outputs["Position"], n_vg.inputs["Vector"])

        mr_vg = nt.nodes.new("ShaderNodeMapRange")
        mr_vg.clamp = True
        mr_vg.inputs["From Min"].default_value = 0.28
        mr_vg.inputs["From Max"].default_value = 0.72
        mr_vg.inputs["To Min"].default_value = 0.25
        mr_vg.inputs["To Max"].default_value = 1.0
        nt.links.new(n_vg.outputs["Fac"], mr_vg.inputs["Value"])

        mul_vg1 = nt.nodes.new("ShaderNodeMath")
        mul_vg1.operation = "MULTIPLY"
        mul_vg1.use_clamp = True
        nt.links.new(inv_ao.outputs["Value"], mul_vg1.inputs[0])
        nt.links.new(mr_vg.outputs["Result"], mul_vg1.inputs[1])

        mul_vg2 = nt.nodes.new("ShaderNodeMath")
        mul_vg2.operation = "MULTIPLY"
        mul_vg2.use_clamp = True
        mul_vg2.inputs[1].default_value = verdigris * 1.45
        nt.links.new(mul_vg1.outputs["Value"], mul_vg2.inputs[0])
        verdigris_mask = mul_vg2.outputs["Value"]

        mix_vg = nt.nodes.new("ShaderNodeMix")
        mix_vg.data_type = "RGBA"
        mix_vg.inputs[7].default_value = (0.16, 0.46, 0.40, 1.0)
        nt.links.new(verdigris_mask, mix_vg.inputs["Factor"])
        nt.links.new(col_out, mix_vg.inputs[6])
        col_out = mix_vg.outputs[2]

    # 2. Roughness + Wet Rain Puddles (Mirror Reflections on Wet Street & Sidewalk!)
    if maps.get("roughness"):
        t_r = _tex(maps["roughness"], non_color=True)
        mul_r = nt.nodes.new("ShaderNodeMath")
        mul_r.operation = "MULTIPLY"
        mul_r.use_clamp = True
        mul_r.inputs[1].default_value = rough_mul
        nt.links.new(t_r.outputs["Color"], mul_r.inputs[0])
        rough_out = mul_r.outputs["Value"]
    else:
        val_r = nt.nodes.new("ShaderNodeValue")
        val_r.outputs[0].default_value = max(0.08, min(0.95, 0.56 * rough_mul))
        rough_out = val_r.outputs[0]

    # Subtle dampness sheen along foundation splashback & delicate roughness nuance on rain streaks
    if splash_mask is not None:
        mr_sr = nt.nodes.new("ShaderNodeMapRange")
        mr_sr.clamp = True
        mr_sr.inputs["From Min"].default_value = 0.0
        mr_sr.inputs["From Max"].default_value = 1.0
        mr_sr.inputs["To Min"].default_value = 1.0
        mr_sr.inputs["To Max"].default_value = 0.74
        nt.links.new(splash_mask, mr_sr.inputs["Value"])
        mul_sr = nt.nodes.new("ShaderNodeMath")
        mul_sr.operation = "MULTIPLY"
        mul_sr.use_clamp = True
        nt.links.new(rough_out, mul_sr.inputs[0])
        nt.links.new(mr_sr.outputs["Result"], mul_sr.inputs[1])
        rough_out = mul_sr.outputs["Value"]
    if streak_mask is not None:
        mr_rr = nt.nodes.new("ShaderNodeMapRange")
        mr_rr.clamp = True
        mr_rr.inputs["From Min"].default_value = 0.0
        mr_rr.inputs["From Max"].default_value = 1.0
        mr_rr.inputs["To Min"].default_value = 1.0
        mr_rr.inputs["To Max"].default_value = 0.88
        nt.links.new(streak_mask, mr_rr.inputs["Value"])
        mul_rr = nt.nodes.new("ShaderNodeMath")
        mul_rr.operation = "MULTIPLY"
        mul_rr.use_clamp = True
        nt.links.new(rough_out, mul_rr.inputs[0])
        nt.links.new(mr_rr.outputs["Result"], mul_rr.inputs[1])
        rough_out = mul_rr.outputs["Value"]

    # Subtle world-space roughness breakup outside puddles (eliminates specular tiling on large asphalt/sidewalks!)
    if rough_var > 0.005:
        n_rv = nt.nodes.new("ShaderNodeTexNoise")
        n_rv.inputs["Scale"].default_value = 0.14
        n_rv.inputs["Detail"].default_value = 4.0
        n_rv.inputs["Roughness"].default_value = 0.58
        nt.links.new(geo.outputs["Position"], n_rv.inputs["Vector"])
        mr_rv = nt.nodes.new("ShaderNodeMapRange")
        mr_rv.clamp = True
        mr_rv.inputs["From Min"].default_value = 0.25
        mr_rv.inputs["From Max"].default_value = 0.75
        mr_rv.inputs["To Min"].default_value = 1.0 - rough_var
        mr_rv.inputs["To Max"].default_value = 1.0 + rough_var
        nt.links.new(n_rv.outputs["Fac"], mr_rv.inputs["Value"])
        mul_rv = nt.nodes.new("ShaderNodeMath")
        mul_rv.operation = "MULTIPLY"
        mul_rv.use_clamp = True
        nt.links.new(rough_out, mul_rv.inputs[0])
        nt.links.new(mr_rv.outputs["Result"], mul_rv.inputs[1])
        rough_out = mul_rv.outputs["Value"]

    puddle_mask = None
    inv_p_val = None
    if wetness > 0.05 and style_mode != "stylized_aaa":
        n_pud = nt.nodes.new("ShaderNodeTexNoise")
        n_pud.inputs["Scale"].default_value = 0.068
        n_pud.inputs["Detail"].default_value = 6.0
        n_pud.inputs["Roughness"].default_value = 0.52
        if "Distortion" in n_pud.inputs:
            n_pud.inputs["Distortion"].default_value = 0.16
        nt.links.new(geo.outputs["Position"], n_pud.inputs["Vector"])
        ramp_p = nt.nodes.new("ShaderNodeValToRGB")
        lo_t = max(0.28, 0.64 - wetness * 0.30)
        ramp_p.color_ramp.elements[0].position = lo_t
        ramp_p.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        ramp_p.color_ramp.elements[1].position = min(0.95, lo_t + 0.10)
        ramp_p.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        nt.links.new(n_pud.outputs["Fac"], ramp_p.inputs["Fac"])
        puddle_mask = ramp_p.outputs["Color"]

        inv_p = nt.nodes.new("ShaderNodeMath")
        inv_p.operation = "SUBTRACT"
        inv_p.use_clamp = True
        inv_p.inputs[0].default_value = 1.0
        nt.links.new(puddle_mask, inv_p.inputs[1])
        inv_p_val = inv_p.outputs["Value"]

        # Darken wet asphalt/stone albedo inside puddles (realistic wet absorption!)
        mix_wc = nt.nodes.new("ShaderNodeMix")
        mix_wc.data_type = "RGBA"
        mix_wc.blend_type = "MULTIPLY"
        mix_wc.inputs[7].default_value = (0.44, 0.45, 0.48, 1.0)
        nt.links.new(puddle_mask, mix_wc.inputs["Factor"])
        nt.links.new(col_out, mix_wc.inputs[6])
        col_out = mix_wc.outputs[2]

        # Drop puddle roughness to crisp 0.020 mirror sheen!
        mix_wr = nt.nodes.new("ShaderNodeMix")
        mix_wr.data_type = "FLOAT"
        mix_wr.inputs["B"].default_value = 0.020
        nt.links.new(puddle_mask, mix_wr.inputs["Factor"])
        nt.links.new(rough_out, mix_wr.inputs["A"])
        rough_out = mix_wr.outputs["Result"]

        if "Coat Weight" in bsdf.inputs:
            nt.links.new(puddle_mask, bsdf.inputs["Coat Weight"])
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.012
    elif coat_w > 0.001:
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = coat_w
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = coat_r

    # Volcanic basalt slope blending (steep cliffs -> darker glossy wet-sheen obsidian; flat trails -> dustier volcanic ash!)
    if slope_volcanic_ash:
        sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
        nt.links.new(geo.outputs["Normal"], sep_n.inputs["Vector"])
        n_sl = nt.nodes.new("ShaderNodeTexNoise")
        n_sl.inputs["Scale"].default_value = 0.16
        n_sl.inputs["Detail"].default_value = 4.0
        n_sl.inputs["Roughness"].default_value = 0.58
        nt.links.new(geo.outputs["Position"], n_sl.inputs["Vector"])
        mr_slj = nt.nodes.new("ShaderNodeMapRange")
        mr_slj.clamp = True
        mr_slj.inputs["From Min"].default_value = 0.25
        mr_slj.inputs["From Max"].default_value = 0.75
        mr_slj.inputs["To Min"].default_value = -0.10
        mr_slj.inputs["To Max"].default_value = 0.10
        nt.links.new(n_sl.outputs["Fac"], mr_slj.inputs["Value"])
        add_nz = nt.nodes.new("ShaderNodeMath")
        add_nz.operation = "ADD"
        nt.links.new(sep_n.outputs["Z"], add_nz.inputs[0])
        nt.links.new(mr_slj.outputs["Result"], add_nz.inputs[1])

        mr_flat = nt.nodes.new("ShaderNodeMapRange")
        mr_flat.clamp = True
        mr_flat.inputs["From Min"].default_value = 0.58
        mr_flat.inputs["From Max"].default_value = 0.84
        mr_flat.inputs["To Min"].default_value = 0.0
        mr_flat.inputs["To Max"].default_value = 1.0
        nt.links.new(add_nz.outputs["Value"], mr_flat.inputs["Value"])
        flat_mask = mr_flat.outputs["Result"]

        # Steep cliffs: richer darker fractured obsidian basalt; flat trails: slightly dustier dark charcoal-slate ash
        mix_cliff = nt.nodes.new("ShaderNodeMix")
        mix_cliff.data_type = "RGBA"
        mix_cliff.blend_type = "MULTIPLY"
        mix_cliff.inputs["Factor"].default_value = 1.0
        mix_cliff.inputs[7].default_value = (0.64, 0.68, 0.78, 1.0)
        nt.links.new(col_out, mix_cliff.inputs[6])

        mix_ash = nt.nodes.new("ShaderNodeMix")
        mix_ash.data_type = "RGBA"
        mix_ash.inputs["Factor"].default_value = 0.34
        nt.links.new(col_out, mix_ash.inputs[6])
        mix_ash.inputs[7].default_value = (0.14, 0.15, 0.18, 1.0)

        mix_scol = nt.nodes.new("ShaderNodeMix")
        mix_scol.data_type = "RGBA"
        nt.links.new(flat_mask, mix_scol.inputs["Factor"])
        nt.links.new(mix_cliff.outputs[2], mix_scol.inputs[6])
        nt.links.new(mix_ash.outputs[2], mix_scol.inputs[7])
        col_out = mix_scol.outputs[2]

        # Roughness: steep obsidian cliffs ~0.40 wet mineral sheen vs flat ash trails ~0.68
        mix_sr = nt.nodes.new("ShaderNodeMix")
        mix_sr.data_type = "FLOAT"
        mix_sr.inputs["A"].default_value = 0.40
        mix_sr.inputs["B"].default_value = 0.68
        nt.links.new(flat_mask, mix_sr.inputs["Factor"])
        mix_r_blend = nt.nodes.new("ShaderNodeMix")
        mix_r_blend.data_type = "FLOAT"
        mix_r_blend.inputs["Factor"].default_value = 0.65
        nt.links.new(rough_out, mix_r_blend.inputs["A"])
        nt.links.new(mix_sr.outputs["Result"], mix_r_blend.inputs["B"])
        rough_out = mix_r_blend.outputs["Result"]

        if "Coat Weight" in bsdf.inputs and coat_w > 0.001:
            inv_fl = nt.nodes.new("ShaderNodeMath")
            inv_fl.operation = "SUBTRACT"
            inv_fl.use_clamp = True
            inv_fl.inputs[0].default_value = 1.0
            nt.links.new(flat_mask, inv_fl.inputs[1])
            mul_fc = nt.nodes.new("ShaderNodeMath")
            mul_fc.operation = "MULTIPLY"
            mul_fc.inputs[1].default_value = coat_w
            nt.links.new(inv_fl.outputs["Value"], mul_fc.inputs[0])
            nt.links.new(mul_fc.outputs["Value"], bsdf.inputs["Coat Weight"])

    # Subtle coastal quartz-sand micro-sparkle roughness glints
    if sand_sparkle > 0.005:
        n_spkl = nt.nodes.new("ShaderNodeTexNoise")
        n_spkl.inputs["Scale"].default_value = 46.0
        n_spkl.inputs["Detail"].default_value = 3.0
        n_spkl.inputs["Roughness"].default_value = 0.50
        nt.links.new(geo.outputs["Position"], n_spkl.inputs["Vector"])
        mr_spkl = nt.nodes.new("ShaderNodeMapRange")
        mr_spkl.clamp = True
        mr_spkl.inputs["From Min"].default_value = 0.72
        mr_spkl.inputs["From Max"].default_value = 0.84
        mr_spkl.inputs["To Min"].default_value = 0.0
        mr_spkl.inputs["To Max"].default_value = sand_sparkle
        nt.links.new(n_spkl.outputs["Fac"], mr_spkl.inputs["Value"])
        mix_spkl = nt.nodes.new("ShaderNodeMix")
        mix_spkl.data_type = "FLOAT"
        mix_spkl.inputs["B"].default_value = 0.22
        nt.links.new(mr_spkl.outputs["Result"], mix_spkl.inputs["Factor"])
        nt.links.new(rough_out, mix_spkl.inputs["A"])
        rough_out = mix_spkl.outputs["Result"]

    # Simplify stylized_aaa roughness into crisp painted bands (distinct from photoreal_roblox!)
    if style_mode == "stylized_aaa":
        ramp_sr = nt.nodes.new("ShaderNodeValToRGB")
        ramp_sr.color_ramp.interpolation = "EASE"
        ramp_sr.color_ramp.elements[0].position = 0.22
        ramp_sr.color_ramp.elements[0].color = (0.34, 0.34, 0.34, 1.0)
        ramp_sr.color_ramp.elements[1].position = 0.78
        ramp_sr.color_ramp.elements[1].color = (0.84, 0.84, 0.84, 1.0)
        e_mid = ramp_sr.color_ramp.elements.new(0.50)
        e_mid.color = (0.60, 0.60, 0.60, 1.0)
        nt.links.new(rough_out, ramp_sr.inputs["Fac"])
        rough_out = ramp_sr.outputs["Color"]

    # Damp sheen on Venetian canal moss & chalky matte roughness on bronze verdigris oxidation
    if moss_mask is not None:
        mix_mr = nt.nodes.new("ShaderNodeMix")
        mix_mr.data_type = "FLOAT"
        mix_mr.inputs["B"].default_value = 0.32
        nt.links.new(moss_mask, mix_mr.inputs["Factor"])
        nt.links.new(rough_out, mix_mr.inputs["A"])
        rough_out = mix_mr.outputs["Result"]
    if verdigris_mask is not None:
        mix_vr = nt.nodes.new("ShaderNodeMix")
        mix_vr.data_type = "FLOAT"
        mix_vr.inputs["B"].default_value = 0.74
        nt.links.new(verdigris_mask, mix_vr.inputs["Factor"])
        nt.links.new(rough_out, mix_vr.inputs["A"])
        rough_out = mix_vr.outputs["Result"]

    # Optional explicit satin roughness clamp/floor (keeps brushed aerospace gunmetal readable under dark skies!)
    if rough_min is not None or rough_max is not None:
        mr_rc = nt.nodes.new("ShaderNodeMapRange")
        mr_rc.clamp = True
        mr_rc.inputs["From Min"].default_value = 0.0
        mr_rc.inputs["From Max"].default_value = 1.0
        mr_rc.inputs["To Min"].default_value = float(rough_min if rough_min is not None else 0.0)
        mr_rc.inputs["To Max"].default_value = float(rough_max if rough_max is not None else 1.0)
        nt.links.new(rough_out, mr_rc.inputs["Value"])
        rough_out = mr_rc.outputs["Result"]

    # World v4.5 Automatic Concave Crevice-Dirt Layer (tight 0.45-stud AO darkens recesses & raises roughness!)
    if cd_amt > 0.005:
        ao_cd = nt.nodes.new("ShaderNodeAmbientOcclusion")
        ao_cd.samples = 4
        ao_cd.inputs["Distance"].default_value = 0.45

        inv_cd = nt.nodes.new("ShaderNodeMath")
        inv_cd.operation = "SUBTRACT"
        inv_cd.use_clamp = True
        inv_cd.inputs[0].default_value = 1.0
        nt.links.new(ao_cd.outputs["AO"], inv_cd.inputs[1])

        mr_cd = nt.nodes.new("ShaderNodeMapRange")
        mr_cd.clamp = True
        mr_cd.inputs["From Min"].default_value = 0.08
        mr_cd.inputs["From Max"].default_value = 0.62
        mr_cd.inputs["To Min"].default_value = 0.0
        mr_cd.inputs["To Max"].default_value = 1.0
        nt.links.new(inv_cd.outputs["Value"], mr_cd.inputs["Value"])

        n_cd = nt.nodes.new("ShaderNodeTexNoise")
        n_cd.inputs["Scale"].default_value = 2.4
        n_cd.inputs["Detail"].default_value = 5.0
        n_cd.inputs["Roughness"].default_value = 0.65
        nt.links.new(geo.outputs["Position"], n_cd.inputs["Vector"])

        mr_cdn = nt.nodes.new("ShaderNodeMapRange")
        mr_cdn.clamp = True
        mr_cdn.inputs["From Min"].default_value = 0.22
        mr_cdn.inputs["From Max"].default_value = 0.78
        mr_cdn.inputs["To Min"].default_value = 0.55
        mr_cdn.inputs["To Max"].default_value = 1.15
        nt.links.new(n_cd.outputs["Fac"], mr_cdn.inputs["Value"])

        mul_cd1 = nt.nodes.new("ShaderNodeMath")
        mul_cd1.operation = "MULTIPLY"
        mul_cd1.use_clamp = True
        nt.links.new(mr_cd.outputs["Result"], mul_cd1.inputs[0])
        nt.links.new(mr_cdn.outputs["Result"], mul_cd1.inputs[1])

        mul_cd2 = nt.nodes.new("ShaderNodeMath")
        mul_cd2.operation = "MULTIPLY"
        mul_cd2.use_clamp = True
        mul_cd2.inputs[1].default_value = min(1.0, cd_amt)
        nt.links.new(mul_cd1.outputs["Value"], mul_cd2.inputs[0])
        crevice_mask = mul_cd2.outputs["Value"]

        cd_rgb = tuple(float(c) for c in crevice_col_cfg[:3]) if crevice_col_cfg else (0.11, 0.12, 0.08)
        mix_cdc = nt.nodes.new("ShaderNodeMix")
        mix_cdc.data_type = "RGBA"
        mix_cdc.inputs[7].default_value = (*cd_rgb, 1.0)
        nt.links.new(crevice_mask, mix_cdc.inputs["Factor"])
        nt.links.new(col_out, mix_cdc.inputs[6])
        col_out = mix_cdc.outputs[2]

        # Slightly raise roughness inside concave corners/moldings so recessed dirt stays matte
        mul_cdr = nt.nodes.new("ShaderNodeMath")
        mul_cdr.operation = "MULTIPLY"
        mul_cdr.use_clamp = True
        mul_cdr.inputs[1].default_value = 0.65
        nt.links.new(crevice_mask, mul_cdr.inputs[0])

        mix_cdr = nt.nodes.new("ShaderNodeMix")
        mix_cdr.data_type = "FLOAT"
        mix_cdr.inputs["B"].default_value = 0.92
        nt.links.new(mul_cdr.outputs["Value"], mix_cdr.inputs["Factor"])
        nt.links.new(rough_out, mix_cdr.inputs["A"])
        rough_out = mix_cdr.outputs["Result"]

    # World v4.5 Automatic Convex Bevel Edge-Wear Layer (Pointiness 0.505..0.56 -> worn stone or burnished metal!)
    if ew_amt > 0.005:
        mr_pt = nt.nodes.new("ShaderNodeMapRange")
        mr_pt.clamp = True
        mr_pt.inputs["From Min"].default_value = 0.505
        mr_pt.inputs["From Max"].default_value = 0.56
        mr_pt.inputs["To Min"].default_value = 0.0
        mr_pt.inputs["To Max"].default_value = 1.0
        nt.links.new(geo.outputs["Pointiness"], mr_pt.inputs["Value"])

        n_ew = nt.nodes.new("ShaderNodeTexNoise")
        n_ew.inputs["Scale"].default_value = 3.8
        n_ew.inputs["Detail"].default_value = 5.0
        n_ew.inputs["Roughness"].default_value = 0.62
        nt.links.new(geo.outputs["Position"], n_ew.inputs["Vector"])

        mr_ewn = nt.nodes.new("ShaderNodeMapRange")
        mr_ewn.clamp = True
        mr_ewn.inputs["From Min"].default_value = 0.25
        mr_ewn.inputs["From Max"].default_value = 0.78
        mr_ewn.inputs["To Min"].default_value = 0.45
        mr_ewn.inputs["To Max"].default_value = 1.0
        nt.links.new(n_ew.outputs["Fac"], mr_ewn.inputs["Value"])

        mul_ew1 = nt.nodes.new("ShaderNodeMath")
        mul_ew1.operation = "MULTIPLY"
        mul_ew1.use_clamp = True
        nt.links.new(mr_pt.outputs["Result"], mul_ew1.inputs[0])
        nt.links.new(mr_ewn.outputs["Result"], mul_ew1.inputs[1])

        mul_ew2 = nt.nodes.new("ShaderNodeMath")
        mul_ew2.operation = "MULTIPLY"
        mul_ew2.use_clamp = True
        mul_ew2.inputs[1].default_value = min(1.0, ew_amt)
        nt.links.new(mul_ew1.outputs["Value"], mul_ew2.inputs[0])
        edge_mask = mul_ew2.outputs["Value"]

        mix_ewc = nt.nodes.new("ShaderNodeMix")
        mix_ewc.data_type = "RGBA"
        nt.links.new(edge_mask, mix_ewc.inputs["Factor"])
        nt.links.new(col_out, mix_ewc.inputs[6])
        if edge_col_cfg:
            ew_rgb = tuple(float(c) for c in edge_col_cfg[:3])
            mix_ewc.inputs[7].default_value = (*ew_rgb, 1.0)
        else:
            hsv_ew = nt.nodes.new("ShaderNodeHueSaturation")
            hsv_ew.inputs["Saturation"].default_value = 0.78 if metal_val < 0.45 else 1.05
            hsv_ew.inputs["Value"].default_value = 1.38 if metal_val < 0.45 else 1.28
            nt.links.new(col_out, hsv_ew.inputs["Color"])
            nt.links.new(hsv_ew.outputs["Color"], mix_ewc.inputs[7])
        col_out = mix_ewc.outputs[2]

        if metal_val >= 0.45:
            # Gleaming burnished metallic edge specular (lower roughness along worn convex ridges!)
            mul_ewr = nt.nodes.new("ShaderNodeMath")
            mul_ewr.operation = "MULTIPLY"
            mul_ewr.use_clamp = True
            mul_ewr.inputs[1].default_value = 0.85
            nt.links.new(edge_mask, mul_ewr.inputs[0])

            mix_ewr = nt.nodes.new("ShaderNodeMix")
            mix_ewr.data_type = "FLOAT"
            mix_ewr.inputs["B"].default_value = 0.14
            nt.links.new(mul_ewr.outputs["Value"], mix_ewr.inputs["Factor"])
            nt.links.new(rough_out, mix_ewr.inputs["A"])
            rough_out = mix_ewr.outputs["Result"]
        else:
            # Delicate rubbed sheen on polished wood/stone arrises
            mul_ewr = nt.nodes.new("ShaderNodeMath")
            mul_ewr.operation = "MULTIPLY"
            mul_ewr.use_clamp = True
            mul_ewr.inputs[1].default_value = 0.35
            nt.links.new(edge_mask, mul_ewr.inputs[0])

            mix_ewr = nt.nodes.new("ShaderNodeMix")
            mix_ewr.data_type = "FLOAT"
            mix_ewr.inputs["B"].default_value = 0.52 if rough_mul < 0.70 else 0.78
            nt.links.new(mul_ewr.outputs["Value"], mix_ewr.inputs["Factor"])
            nt.links.new(rough_out, mix_ewr.inputs["A"])
            rough_out = mix_ewr.outputs["Result"]

    nt.links.new(col_out, bsdf.inputs["Base Color"])
    nt.links.new(rough_out, bsdf.inputs["Roughness"])

    # Fabric Sheen & Specular IOR Level (makes woven awning canvas & plush velvet read authentically without grey washout!)
    if sheen_w > 0.001:
        if "Sheen Weight" in bsdf.inputs:
            bsdf.inputs["Sheen Weight"].default_value = sheen_w
        elif "Sheen" in bsdf.inputs:
            bsdf.inputs["Sheen"].default_value = sheen_w
        if "Sheen Roughness" in bsdf.inputs:
            bsdf.inputs["Sheen Roughness"].default_value = sheen_rough
        if "Sheen Tint" in bsdf.inputs and getattr(bsdf.inputs["Sheen Tint"], "type", "") == "RGBA":
            st = tuple(min(1.0, c * sheen_tint_boost) for c in tint)
            bsdf.inputs["Sheen Tint"].default_value = (*st, 1.0)
    if spec_ior_lvl is not None and "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = float(spec_ior_lvl)

    # Metallic (attenuated cleanly in turquoise verdigris oxidation pockets!)
    if verdigris_mask is not None and metal_val > 0.05:
        mix_vm = nt.nodes.new("ShaderNodeMix")
        mix_vm.data_type = "FLOAT"
        mix_vm.inputs["A"].default_value = metal_val
        mix_vm.inputs["B"].default_value = 0.16
        nt.links.new(verdigris_mask, mix_vm.inputs["Factor"])
        nt.links.new(mix_vm.outputs["Result"], bsdf.inputs["Metallic"])
    elif maps.get("metallic") and metal_val > 0.05:
        t_m = _tex(maps["metallic"], non_color=True)
        nt.links.new(t_m.outputs["Color"], bsdf.inputs["Metallic"])
    else:
        bsdf.inputs["Metallic"].default_value = metal_val

    # 3. Normal Map + Optional Woven Canvas / Fine Mineral Micro-Bump (all flattened cleanly inside mirror rain puddles!)
    normal_chain = None
    if maps.get("normal"):
        t_n = _tex(maps["normal"], non_color=True)
        nm = nt.nodes.new("ShaderNodeNormalMap")
        if inv_p_val is not None:
            mul_ns = nt.nodes.new("ShaderNodeMath")
            mul_ns.operation = "MULTIPLY"
            mul_ns.inputs[1].default_value = norm_str
            nt.links.new(inv_p_val, mul_ns.inputs[0])
            nt.links.new(mul_ns.outputs["Value"], nm.inputs["Strength"])
        else:
            nm.inputs["Strength"].default_value = norm_str
        nt.links.new(t_n.outputs["Color"], nm.inputs["Color"])
        normal_chain = nm.outputs["Normal"]

    if canvas_weave_bump > 0.001:
        wx = nt.nodes.new("ShaderNodeTexWave")
        wx.wave_type = "BANDS"
        wx.bands_direction = "X"
        wx.wave_profile = "SIN"
        wx.inputs["Scale"].default_value = 26.0
        wx.inputs["Distortion"].default_value = 0.35
        wx.inputs["Detail"].default_value = 2.0
        nt.links.new(mp.outputs["Vector"], wx.inputs["Vector"])

        wy = nt.nodes.new("ShaderNodeTexWave")
        wy.wave_type = "BANDS"
        wy.bands_direction = "Y"
        wy.wave_profile = "SIN"
        wy.inputs["Scale"].default_value = 26.0
        wy.inputs["Distortion"].default_value = 0.35
        wy.inputs["Detail"].default_value = 2.0
        nt.links.new(mp.outputs["Vector"], wy.inputs["Vector"])

        w_mul = nt.nodes.new("ShaderNodeMath")
        w_mul.operation = "MULTIPLY"
        nt.links.new(wx.outputs["Fac"], w_mul.inputs[0])
        nt.links.new(wy.outputs["Fac"], w_mul.inputs[1])

        b_weave = nt.nodes.new("ShaderNodeBump")
        b_weave.inputs["Strength"].default_value = canvas_weave_bump
        b_weave.inputs["Distance"].default_value = 0.008
        nt.links.new(w_mul.outputs["Value"], b_weave.inputs["Height"])
        if normal_chain is not None:
            nt.links.new(normal_chain, b_weave.inputs["Normal"])
        normal_chain = b_weave.outputs["Normal"]

    if sand_ripple_bump > 0.001:
        w_sand = nt.nodes.new("ShaderNodeTexWave")
        w_sand.wave_type = "BANDS"
        w_sand.bands_direction = "Y"
        w_sand.wave_profile = "SIN"
        w_sand.inputs["Scale"].default_value = 1.65
        w_sand.inputs["Distortion"].default_value = 3.2
        w_sand.inputs["Detail"].default_value = 3.0
        nt.links.new(geo.outputs["Position"], w_sand.inputs["Vector"])

        b_sand = nt.nodes.new("ShaderNodeBump")
        b_sand.inputs["Strength"].default_value = sand_ripple_bump
        b_sand.inputs["Distance"].default_value = 0.025
        nt.links.new(w_sand.outputs["Fac"], b_sand.inputs["Height"])
        if normal_chain is not None:
            nt.links.new(normal_chain, b_sand.inputs["Normal"])
        normal_chain = b_sand.outputs["Normal"]

    if catwalk_tread_bump > 0.001:
        mp_cw = nt.nodes.new("ShaderNodeMapping")
        mp_cw.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(45.0))
        nt.links.new(geo.outputs["Position"], mp_cw.inputs["Vector"])

        cwx = nt.nodes.new("ShaderNodeTexWave")
        cwx.wave_type = "BANDS"
        cwx.bands_direction = "X"
        cwx.wave_profile = "SIN"
        cwx.inputs["Scale"].default_value = 5.6
        nt.links.new(mp_cw.outputs["Vector"], cwx.inputs["Vector"])

        cwy = nt.nodes.new("ShaderNodeTexWave")
        cwy.wave_type = "BANDS"
        cwy.bands_direction = "Y"
        cwy.wave_profile = "SIN"
        cwy.inputs["Scale"].default_value = 5.6
        nt.links.new(mp_cw.outputs["Vector"], cwy.inputs["Vector"])

        cw_mul = nt.nodes.new("ShaderNodeMath")
        cw_mul.operation = "MULTIPLY"
        nt.links.new(cwx.outputs["Fac"], cw_mul.inputs[0])
        nt.links.new(cwy.outputs["Fac"], cw_mul.inputs[1])

        b_cw = nt.nodes.new("ShaderNodeBump")
        b_cw.inputs["Strength"].default_value = catwalk_tread_bump
        b_cw.inputs["Distance"].default_value = 0.014
        nt.links.new(cw_mul.outputs["Value"], b_cw.inputs["Height"])
        if normal_chain is not None:
            nt.links.new(normal_chain, b_cw.inputs["Normal"])
        normal_chain = b_cw.outputs["Normal"]

    if micro_bump > 0.001:
        n_mb = nt.nodes.new("ShaderNodeTexNoise")
        n_mb.inputs["Scale"].default_value = 16.0
        n_mb.inputs["Detail"].default_value = 6.0
        n_mb.inputs["Roughness"].default_value = 0.68
        nt.links.new(geo.outputs["Position"], n_mb.inputs["Vector"])

        b_mic = nt.nodes.new("ShaderNodeBump")
        b_mic.inputs["Distance"].default_value = 0.006
        if inv_p_val is not None:
            mul_mb = nt.nodes.new("ShaderNodeMath")
            mul_mb.operation = "MULTIPLY"
            mul_mb.inputs[1].default_value = micro_bump
            nt.links.new(inv_p_val, mul_mb.inputs[0])
            nt.links.new(mul_mb.outputs["Value"], b_mic.inputs["Strength"])
        else:
            b_mic.inputs["Strength"].default_value = micro_bump
        nt.links.new(n_mb.outputs["Fac"], b_mic.inputs["Height"])
        if normal_chain is not None:
            nt.links.new(normal_chain, b_mic.inputs["Normal"])
        normal_chain = b_mic.outputs["Normal"]

    # Optional Cycles ShaderNodeBevel ONLY when explicitly opted-in (keeps DoF + volume shaders fast & VRAM-safe;
    # convex edge-wear stays driven by zero-overhead Geometry.Pointiness + normal maps!)
    if ew_amt > 0.005 and style_mode == "cinema_blender" and cfg.get("use_bevel_node"):
        bev = nt.nodes.new("ShaderNodeBevel")
        bev.samples = 1
        bev.inputs["Radius"].default_value = float(cfg.get("bevel_radius", 0.022))
        if normal_chain is not None:
            nt.links.new(normal_chain, bev.inputs["Normal"])
        normal_chain = bev.outputs["Normal"]

    if normal_chain is not None:
        nt.links.new(normal_chain, bsdf.inputs["Normal"])

    # 4. Subtle Cycles Bump/Displacement relief in cinema_blender mode (cleanly flattened inside puddles for crisp reflections!)
    if maps.get("displacement") and style_mode == "cinema_blender" and disp_scale > 0.002:
        t_d = _tex(maps["displacement"], non_color=True)
        disp = nt.nodes.new("ShaderNodeDisplacement")
        disp.inputs["Midlevel"].default_value = 0.5
        if inv_p_val is not None:
            mul_ds = nt.nodes.new("ShaderNodeMath")
            mul_ds.operation = "MULTIPLY"
            mul_ds.inputs[1].default_value = disp_scale
            nt.links.new(inv_p_val, mul_ds.inputs[0])
            nt.links.new(mul_ds.outputs["Value"], disp.inputs["Scale"])
        else:
            disp.inputs["Scale"].default_value = disp_scale
        nt.links.new(t_d.outputs["Color"], disp.inputs["Height"])
        nt.links.new(disp.outputs["Displacement"], out_node.inputs["Displacement"])

    return mat


def build_glass_material(mat_name: str = "v4_arch_glass", tint=(0.86, 0.93, 0.96), roughness: float = 0.03):
    """Build physically realistic architectural thin glass (clear view into warm interiors + HDRI reflections)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    lp = nt.nodes.new("ShaderNodeLightPath")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (0.96, 0.98, 0.99, 1.0)
    glossy = nt.nodes.new("ShaderNodeBsdfGlossy")
    glossy.inputs["Color"].default_value = (*tint, 1.0)
    glossy.inputs["Roughness"].default_value = roughness
    fresnel = nt.nodes.new("ShaderNodeLayerWeight")
    fresnel.inputs["Blend"].default_value = 0.14
    mix_vis = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(fresnel.outputs["Fresnel"], mix_vis.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix_vis.inputs[1])
    nt.links.new(glossy.outputs["BSDF"], mix_vis.inputs[2])
    # Shadow rays pass straight through glass cleanly (zero dark interior artifacts!)
    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Shadow Ray"], mix_sh.inputs["Fac"])
    nt.links.new(mix_vis.outputs["Shader"], mix_sh.inputs[1])
    nt.links.new(transp.outputs["BSDF"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_image_material(mat_name: str, image_path: str, roughness: float = 0.35, emit_strength: float = 0.0):
    """Build a crisp UV-mapped material for signboards, chalkboard menus, or framed wall art."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tn = nt.nodes.new("ShaderNodeTexImage")
    tn.image = bpy.data.images.load(image_path, check_existing=True)
    nt.links.new(tn.outputs["Color"], bsdf.inputs["Base Color"])
    if emit_strength > 0.0:
        bsdf.inputs["Roughness"].default_value = roughness
        if "Emission Color" in bsdf.inputs:
            nt.links.new(tn.outputs["Color"], bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = emit_strength
    else:
        # Ultra-subtle procedural surface micro-roughness & enamel/slate finish so graphics never look flat-digital
        tc = nt.nodes.new("ShaderNodeTexCoord")
        n_surf = nt.nodes.new("ShaderNodeTexNoise")
        n_surf.inputs["Scale"].default_value = 18.0
        n_surf.inputs["Detail"].default_value = 4.0
        n_surf.inputs["Roughness"].default_value = 0.60
        nt.links.new(tc.outputs["UV"], n_surf.inputs["Vector"])
        mr_r = nt.nodes.new("ShaderNodeMapRange")
        mr_r.clamp = True
        mr_r.inputs["From Min"].default_value = 0.25
        mr_r.inputs["From Max"].default_value = 0.75
        mr_r.inputs["To Min"].default_value = max(0.05, roughness - 0.04)
        mr_r.inputs["To Max"].default_value = min(0.98, roughness + 0.04)
        nt.links.new(n_surf.outputs["Fac"], mr_r.inputs["Value"])
        nt.links.new(mr_r.outputs["Result"], bsdf.inputs["Roughness"])
        if roughness <= 0.35:
            # Subtle baked porcelain-enamel clearcoat on fascia signboard
            if "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 0.18
            if "Coat Roughness" in bsdf.inputs:
                bsdf.inputs["Coat Roughness"].default_value = 0.14
        elif roughness >= 0.70:
            # Subtle mineral slate grain micro-bump on matte chalkboard
            n_sl = nt.nodes.new("ShaderNodeTexNoise")
            n_sl.inputs["Scale"].default_value = 65.0
            n_sl.inputs["Detail"].default_value = 5.0
            n_sl.inputs["Roughness"].default_value = 0.65
            nt.links.new(tc.outputs["UV"], n_sl.inputs["Vector"])
            b_sl = nt.nodes.new("ShaderNodeBump")
            b_sl.inputs["Strength"].default_value = 0.035
            b_sl.inputs["Distance"].default_value = 0.004
            nt.links.new(n_sl.outputs["Fac"], b_sl.inputs["Height"])
            nt.links.new(b_sl.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_botanical_leaf_material(
    leaf_image_path: str,
    mat_name: str = "v4_botanical_leaves",
    style_mode: str = "cinema_blender",
    leaf_tint: tuple[float, float, float] | None = None,
    emissive_strength: float = 0.0,
):
    """Build backlit translucent alpha-cutout foliage shader with per-instance & world-space hue/value
    variation, optional `leaf_tint` recoloring (Japanese maple, palm, olive, Venetian blossoms, alien
    bioluminescent flora), optional vein-modulated `emissive_strength`, and sunlit Translucent BSDF glow."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")

    tex = nt.nodes.new("ShaderNodeTexImage")
    im = bpy.data.images.load(leaf_image_path, check_existing=True)
    try:
        im.colorspace_settings.name = "sRGB"
    except Exception:
        pass
    tex.image = im

    geo = nt.nodes.new("ShaderNodeNewGeometry")
    obj_info = nt.nodes.new("ShaderNodeObjectInfo")

    # Optional luminance-preserving recoloring so green leaf sprigs recolor cleanly to crimson maple or palm!
    base_tex_col = tex.outputs["Color"]
    if leaf_tint is not None:
        lt = tuple(float(c) for c in leaf_tint[:3])
        bw = nt.nodes.new("ShaderNodeRGBToBW")
        nt.links.new(tex.outputs["Color"], bw.inputs["Color"])
        mr_lum = nt.nodes.new("ShaderNodeMapRange")
        mr_lum.clamp = True
        mr_lum.inputs["From Min"].default_value = 0.05
        mr_lum.inputs["From Max"].default_value = 0.45
        mr_lum.inputs["To Min"].default_value = 0.45
        mr_lum.inputs["To Max"].default_value = 1.35
        nt.links.new(bw.outputs["Val"], mr_lum.inputs["Value"])
        mix_lt = nt.nodes.new("ShaderNodeMix")
        mix_lt.data_type = "RGBA"
        mix_lt.blend_type = "MULTIPLY"
        mix_lt.inputs["Factor"].default_value = 1.0
        mix_lt.inputs[7].default_value = (*lt, 1.0)
        nt.links.new(mr_lum.outputs["Result"], mix_lt.inputs[6])
        base_tex_col = mix_lt.outputs[2]

    # Per-instance + dual-scale world-space variation (mixes warm sunlit tips with deeper shaded foliage!)
    n_canopy = nt.nodes.new("ShaderNodeTexNoise")
    n_canopy.inputs["Scale"].default_value = 0.18
    n_canopy.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n_canopy.inputs["Vector"])

    n_cluster = nt.nodes.new("ShaderNodeTexNoise")
    n_cluster.inputs["Scale"].default_value = 0.72
    n_cluster.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n_cluster.inputs["Vector"])

    mix_var = nt.nodes.new("ShaderNodeMix")
    mix_var.data_type = "FLOAT"
    mix_var.inputs["Factor"].default_value = 0.42
    nt.links.new(n_canopy.outputs["Fac"], mix_var.inputs["A"])
    nt.links.new(n_cluster.outputs["Fac"], mix_var.inputs["B"])

    mix_inst = nt.nodes.new("ShaderNodeMix")
    mix_inst.data_type = "FLOAT"
    mix_inst.inputs["Factor"].default_value = 0.22
    nt.links.new(mix_var.outputs["Result"], mix_inst.inputs["A"])
    nt.links.new(obj_info.outputs["Random"], mix_inst.inputs["B"])

    mr_h = nt.nodes.new("ShaderNodeMapRange")
    mr_h.clamp = True
    mr_h.inputs["From Min"].default_value = 0.22
    mr_h.inputs["From Max"].default_value = 0.78
    mr_h.inputs["To Min"].default_value = 0.455 if style_mode != "stylized_aaa" else 0.43
    mr_h.inputs["To Max"].default_value = 0.535
    nt.links.new(mix_inst.outputs["Result"], mr_h.inputs["Value"])

    mr_v = nt.nodes.new("ShaderNodeMapRange")
    mr_v.clamp = True
    mr_v.inputs["From Min"].default_value = 0.22
    mr_v.inputs["From Max"].default_value = 0.78
    mr_v.inputs["To Min"].default_value = 0.76
    mr_v.inputs["To Max"].default_value = 1.14
    nt.links.new(n_cluster.outputs["Fac"], mr_v.inputs["Value"])

    hsv = nt.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Saturation"].default_value = 1.06 if style_mode != "stylized_aaa" else 1.22
    nt.links.new(mr_h.outputs["Result"], hsv.inputs["Hue"])
    nt.links.new(mr_v.outputs["Result"], hsv.inputs["Value"])
    nt.links.new(base_tex_col, hsv.inputs["Color"])

    # Principled BSDF with waxy leaf cuticle specular sheen (Roughness ~0.42) & delicate vein micro-bump
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(hsv.outputs["Color"], bsdf.inputs["Base Color"])
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.42

    mr_rough = nt.nodes.new("ShaderNodeMapRange")
    mr_rough.clamp = True
    mr_rough.inputs["From Min"].default_value = 0.25
    mr_rough.inputs["From Max"].default_value = 0.75
    mr_rough.inputs["To Min"].default_value = 0.36
    mr_rough.inputs["To Max"].default_value = 0.48
    nt.links.new(n_cluster.outputs["Fac"], mr_rough.inputs["Value"])
    nt.links.new(mr_rough.outputs["Result"], bsdf.inputs["Roughness"])

    b_vein = nt.nodes.new("ShaderNodeBump")
    b_vein.inputs["Strength"].default_value = 0.08 if style_mode != "stylized_aaa" else 0.04
    b_vein.inputs["Distance"].default_value = 0.005
    nt.links.new(tex.outputs["Color"], b_vein.inputs["Height"])
    nt.links.new(b_vein.outputs["Normal"], bsdf.inputs["Normal"])

    # Optional bioluminescent vein glow for alien exoplanet flora (zero impact when emissive_strength == 0.0!)
    if float(emissive_strength) > 0.001 and "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
        bw_em = nt.nodes.new("ShaderNodeRGBToBW")
        nt.links.new(tex.outputs["Color"], bw_em.inputs["Color"])
        mr_vein = nt.nodes.new("ShaderNodeMapRange")
        mr_vein.clamp = True
        mr_vein.inputs["From Min"].default_value = 0.14
        mr_vein.inputs["From Max"].default_value = 0.48
        mr_vein.inputs["To Min"].default_value = 0.38
        mr_vein.inputs["To Max"].default_value = 1.25
        nt.links.new(bw_em.outputs["Val"], mr_vein.inputs["Value"])
        mul_em = nt.nodes.new("ShaderNodeMath")
        mul_em.operation = "MULTIPLY"
        mul_em.inputs[1].default_value = float(emissive_strength)
        nt.links.new(mr_vein.outputs["Result"], mul_em.inputs[0])
        nt.links.new(hsv.outputs["Color"], bsdf.inputs["Emission Color"])
        nt.links.new(mul_em.outputs["Value"], bsdf.inputs["Emission Strength"])

    # Warm chlorophyll / blossom backlit Translucent BSDF glow so sunlight filters softly through foliage!
    hsv_tl = nt.nodes.new("ShaderNodeHueSaturation")
    hsv_tl.inputs["Hue"].default_value = 0.478 if leaf_tint is None else 0.496
    hsv_tl.inputs["Saturation"].default_value = 1.16
    hsv_tl.inputs["Value"].default_value = 1.18
    nt.links.new(hsv.outputs["Color"], hsv_tl.inputs["Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(hsv_tl.outputs["Color"], transl.inputs["Color"])

    mix_tl = nt.nodes.new("ShaderNodeMixShader")
    mix_tl.inputs["Fac"].default_value = 0.36 if style_mode != "stylized_aaa" else 0.28
    nt.links.new(bsdf.outputs["BSDF"], mix_tl.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_tl.inputs[2])

    # Crisp serrated alpha cutout (clamped ramp prevents semi-transparent edge halo)
    mr_a = nt.nodes.new("ShaderNodeMapRange")
    mr_a.clamp = True
    mr_a.inputs["From Min"].default_value = 0.15
    mr_a.inputs["From Max"].default_value = 0.55
    mr_a.inputs["To Min"].default_value = 0.0
    mr_a.inputs["To Max"].default_value = 1.0
    nt.links.new(tex.outputs["Alpha"], mr_a.inputs["Value"])

    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix_a = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(mr_a.outputs["Result"], mix_a.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix_a.inputs[1])
    nt.links.new(mix_tl.outputs["Shader"], mix_a.inputs[2])
    nt.links.new(mix_a.outputs["Shader"], out.inputs["Surface"])
    return mat


build_leaf_material = build_botanical_leaf_material


def build_coastal_ocean_material(
    mat_name: str = "v4_coastal_ocean",
    style_mode: str = "cinema_blender",
    shoreline_y: float = -24.0,
):
    """Build luxury Mediterranean/coastal ocean water shader: world-Y shoreline depth gradient
    (aquamarine-turquoise shallows -> deep sapphire offshore), multi-scale anisotropic wind waves,
    IOR=1.333 specular coat glints, and lacy white shoreline seafoam."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sep.inputs["Vector"])

    # Organic shoreline distance |Y - shoreline_y| with subtle horizontal wave-edge wobble
    sub_y = nt.nodes.new("ShaderNodeMath")
    sub_y.operation = "SUBTRACT"
    sub_y.inputs[1].default_value = float(shoreline_y)
    nt.links.new(sep.outputs["Y"], sub_y.inputs[0])

    abs_y = nt.nodes.new("ShaderNodeMath")
    abs_y.operation = "ABSOLUTE"
    nt.links.new(sub_y.outputs["Value"], abs_y.inputs[0])

    n_edge = nt.nodes.new("ShaderNodeTexNoise")
    n_edge.inputs["Scale"].default_value = 0.065
    n_edge.inputs["Detail"].default_value = 4.0
    n_edge.inputs["Roughness"].default_value = 0.55
    nt.links.new(geo.outputs["Position"], n_edge.inputs["Vector"])

    mr_wob = nt.nodes.new("ShaderNodeMapRange")
    mr_wob.clamp = True
    mr_wob.inputs["From Min"].default_value = 0.25
    mr_wob.inputs["From Max"].default_value = 0.75
    mr_wob.inputs["To Min"].default_value = -2.2
    mr_wob.inputs["To Max"].default_value = 2.2
    nt.links.new(n_edge.outputs["Fac"], mr_wob.inputs["Value"])

    dist_sh = nt.nodes.new("ShaderNodeMath")
    dist_sh.operation = "ADD"
    nt.links.new(abs_y.outputs["Value"], dist_sh.inputs[0])
    nt.links.new(mr_wob.outputs["Result"], dist_sh.inputs[1])

    # Depth gradient 0..55 studs: shallow aquamarine-turquoise -> Mediterranean teal -> deep offshore sapphire
    mr_depth = nt.nodes.new("ShaderNodeMapRange")
    mr_depth.clamp = True
    mr_depth.inputs["From Min"].default_value = 0.0
    mr_depth.inputs["From Max"].default_value = 55.0
    mr_depth.inputs["To Min"].default_value = 0.0
    mr_depth.inputs["To Max"].default_value = 1.0
    nt.links.new(dist_sh.outputs["Value"], mr_depth.inputs["Value"])

    ramp_w = nt.nodes.new("ShaderNodeValToRGB")
    ramp_w.color_ramp.interpolation = "EASE"
    ramp_w.color_ramp.elements[0].position = 0.0
    ramp_w.color_ramp.elements[0].color = (0.035, 0.56, 0.58, 1.0)
    ramp_w.color_ramp.elements[1].position = 1.0
    ramp_w.color_ramp.elements[1].color = (0.004, 0.065, 0.22, 1.0)
    e1 = ramp_w.color_ramp.elements.new(0.22)
    e1.color = (0.012, 0.30, 0.45, 1.0)
    e2 = ramp_w.color_ramp.elements.new(0.55)
    e2.color = (0.007, 0.14, 0.33, 1.0)
    nt.links.new(mr_depth.outputs["Result"], ramp_w.inputs["Fac"])

    # Subtle lacy white shoreline seafoam near the beach edge (dist < ~5.8 studs)
    mr_fband = nt.nodes.new("ShaderNodeMapRange")
    mr_fband.clamp = True
    mr_fband.inputs["From Min"].default_value = 0.0
    mr_fband.inputs["From Max"].default_value = 5.8
    mr_fband.inputs["To Min"].default_value = 1.0
    mr_fband.inputs["To Max"].default_value = 0.0
    nt.links.new(dist_sh.outputs["Value"], mr_fband.inputs["Value"])

    n_foam = nt.nodes.new("ShaderNodeTexNoise")
    n_foam.inputs["Scale"].default_value = 0.85
    n_foam.inputs["Detail"].default_value = 6.0
    n_foam.inputs["Roughness"].default_value = 0.68
    if "Distortion" in n_foam.inputs:
        n_foam.inputs["Distortion"].default_value = 0.42
    nt.links.new(geo.outputs["Position"], n_foam.inputs["Vector"])

    mr_flace = nt.nodes.new("ShaderNodeMapRange")
    mr_flace.clamp = True
    mr_flace.inputs["From Min"].default_value = 0.48
    mr_flace.inputs["From Max"].default_value = 0.66
    mr_flace.inputs["To Min"].default_value = 0.0
    mr_flace.inputs["To Max"].default_value = 0.85
    nt.links.new(n_foam.outputs["Fac"], mr_flace.inputs["Value"])

    foam_mask = nt.nodes.new("ShaderNodeMath")
    foam_mask.operation = "MULTIPLY"
    foam_mask.use_clamp = True
    nt.links.new(mr_fband.outputs["Result"], foam_mask.inputs[0])
    nt.links.new(mr_flace.outputs["Result"], foam_mask.inputs[1])

    mix_col = nt.nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.inputs[7].default_value = (0.93, 0.96, 0.98, 1.0)
    nt.links.new(foam_mask.outputs["Value"], mix_col.inputs["Factor"])
    nt.links.new(ramp_w.outputs["Color"], mix_col.inputs[6])
    nt.links.new(mix_col.outputs[2], bsdf.inputs["Base Color"])

    # Balanced grazing Fresnel & low Coat Weight (<= 0.12) so turquoise/sapphire body color reads richly at horizon angles
    base_rough = 0.065 if style_mode != "stylized_aaa" else 0.095
    mix_r = nt.nodes.new("ShaderNodeMix")
    mix_r.data_type = "FLOAT"
    mix_r.inputs["A"].default_value = base_rough
    mix_r.inputs["B"].default_value = 0.54
    nt.links.new(foam_mask.outputs["Value"], mix_r.inputs["Factor"])
    nt.links.new(mix_r.outputs["Result"], bsdf.inputs["Roughness"])

    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = 1.24
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.38
    if "Specular Tint" in bsdf.inputs and getattr(bsdf.inputs["Specular Tint"], "type", "") == "RGBA":
        bsdf.inputs["Specular Tint"].default_value = (0.86, 0.96, 1.0, 1.0)
    if "Coat Weight" in bsdf.inputs:
        inv_f = nt.nodes.new("ShaderNodeMath")
        inv_f.operation = "SUBTRACT"
        inv_f.use_clamp = True
        inv_f.inputs[0].default_value = 1.0
        nt.links.new(foam_mask.outputs["Value"], inv_f.inputs[1])
        mul_c = nt.nodes.new("ShaderNodeMath")
        mul_c.operation = "MULTIPLY"
        mul_c.inputs[1].default_value = 0.12
        nt.links.new(inv_f.outputs["Value"], mul_c.inputs[0])
        nt.links.new(mul_c.outputs["Value"], bsdf.inputs["Coat Weight"])
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.035

    # 3-scale wave normal bump (swell + medium chop + fine wind ripples) linked to BOTH Normal & Coat Normal!
    mp_sw = nt.nodes.new("ShaderNodeMapping")
    mp_sw.inputs["Scale"].default_value = (0.055, 0.24, 0.08)
    nt.links.new(geo.outputs["Position"], mp_sw.inputs["Vector"])

    n_sw = nt.nodes.new("ShaderNodeTexNoise")
    n_sw.inputs["Scale"].default_value = 1.65
    n_sw.inputs["Detail"].default_value = 4.0
    n_sw.inputs["Roughness"].default_value = 0.52
    if "Distortion" in n_sw.inputs:
        n_sw.inputs["Distortion"].default_value = 0.28
    nt.links.new(mp_sw.outputs["Vector"], n_sw.inputs["Vector"])

    b_sw = nt.nodes.new("ShaderNodeBump")
    b_sw.inputs["Strength"].default_value = 0.52 if style_mode != "stylized_aaa" else 0.30
    b_sw.inputs["Distance"].default_value = 0.24
    nt.links.new(n_sw.outputs["Fac"], b_sw.inputs["Height"])

    n_med = nt.nodes.new("ShaderNodeTexNoise")
    n_med.inputs["Scale"].default_value = 0.45
    n_med.inputs["Detail"].default_value = 5.0
    n_med.inputs["Roughness"].default_value = 0.56
    nt.links.new(geo.outputs["Position"], n_med.inputs["Vector"])

    b_med = nt.nodes.new("ShaderNodeBump")
    b_med.inputs["Strength"].default_value = 0.48 if style_mode != "stylized_aaa" else 0.26
    b_med.inputs["Distance"].default_value = 0.09
    nt.links.new(n_med.outputs["Fac"], b_med.inputs["Height"])
    nt.links.new(b_sw.outputs["Normal"], b_med.inputs["Normal"])

    n_rip = nt.nodes.new("ShaderNodeTexNoise")
    n_rip.inputs["Scale"].default_value = 1.65
    n_rip.inputs["Detail"].default_value = 6.0
    n_rip.inputs["Roughness"].default_value = 0.60
    nt.links.new(geo.outputs["Position"], n_rip.inputs["Vector"])

    b_rip = nt.nodes.new("ShaderNodeBump")
    b_rip.inputs["Strength"].default_value = 0.32 if style_mode != "stylized_aaa" else 0.16
    b_rip.inputs["Distance"].default_value = 0.03
    nt.links.new(n_rip.outputs["Fac"], b_rip.inputs["Height"])
    nt.links.new(b_med.outputs["Normal"], b_rip.inputs["Normal"])
    nt.links.new(b_rip.outputs["Normal"], bsdf.inputs["Normal"])
    if "Coat Normal" in bsdf.inputs:
        nt.links.new(b_rip.outputs["Normal"], bsdf.inputs["Coat Normal"])
    return mat


def build_emissive_lantern_material(
    mat_name: str = "v4_lantern_warm",
    color=(1.0, 0.74, 0.36),
    strength: float = 5.2,
    image_path: str | None = None,
    style_mode: str = "cinema_blender",
):
    """Build glowing Japanese washi paper lantern (`chochin`) shader with subtle horizontal bamboo-rib
    structure, fibrous paper mottling, optional kanji texture, and warm non-blown-out internal core glow."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep_g = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Generated"], sep_g.inputs["Vector"])

    # Warm internal candle core falloff (stronger in center Z=0.5, richer/darker near top & bottom caps!)
    sub_c = nt.nodes.new("ShaderNodeMath")
    sub_c.operation = "SUBTRACT"
    sub_c.inputs[1].default_value = 0.5
    nt.links.new(sep_g.outputs["Z"], sub_c.inputs[0])

    abs_c = nt.nodes.new("ShaderNodeMath")
    abs_c.operation = "ABSOLUTE"
    nt.links.new(sub_c.outputs["Value"], abs_c.inputs[0])

    mr_core = nt.nodes.new("ShaderNodeMapRange")
    mr_core.clamp = True
    mr_core.inputs["From Min"].default_value = 0.0
    mr_core.inputs["From Max"].default_value = 0.5
    mr_core.inputs["To Min"].default_value = 1.0
    mr_core.inputs["To Max"].default_value = 0.42
    nt.links.new(abs_c.outputs["Value"], mr_core.inputs["Value"])

    # Horizontal bamboo rib rings along Generated Z
    w_rib = nt.nodes.new("ShaderNodeTexWave")
    w_rib.wave_type = "BANDS"
    w_rib.bands_direction = "Z"
    w_rib.wave_profile = "SIN"
    w_rib.inputs["Scale"].default_value = 5.5
    w_rib.inputs["Distortion"].default_value = 0.08
    nt.links.new(tc.outputs["Generated"], w_rib.inputs["Vector"])

    mr_rib = nt.nodes.new("ShaderNodeMapRange")
    mr_rib.clamp = True
    mr_rib.inputs["From Min"].default_value = 0.0
    mr_rib.inputs["From Max"].default_value = 0.16
    mr_rib.inputs["To Min"].default_value = 0.48
    mr_rib.inputs["To Max"].default_value = 1.0
    nt.links.new(w_rib.outputs["Fac"], mr_rib.inputs["Value"])

    # Organic washi paper fiber mottling
    n_washi = nt.nodes.new("ShaderNodeTexNoise")
    n_washi.inputs["Scale"].default_value = 24.0
    n_washi.inputs["Detail"].default_value = 5.0
    n_washi.inputs["Roughness"].default_value = 0.65
    nt.links.new(tc.outputs["Object"], n_washi.inputs["Vector"])

    mr_washi = nt.nodes.new("ShaderNodeMapRange")
    mr_washi.clamp = True
    mr_washi.inputs["From Min"].default_value = 0.25
    mr_washi.inputs["From Max"].default_value = 0.75
    mr_washi.inputs["To Min"].default_value = 0.86
    mr_washi.inputs["To Max"].default_value = 1.08
    nt.links.new(n_washi.outputs["Fac"], mr_washi.inputs["Value"])

    # Combine core glow * ribs * washi fiber
    mul_cr = nt.nodes.new("ShaderNodeMath")
    mul_cr.operation = "MULTIPLY"
    nt.links.new(mr_core.outputs["Result"], mul_cr.inputs[0])
    nt.links.new(mr_rib.outputs["Result"], mul_cr.inputs[1])

    mul_all = nt.nodes.new("ShaderNodeMath")
    mul_all.operation = "MULTIPLY"
    nt.links.new(mul_cr.outputs["Value"], mul_all.inputs[0])
    nt.links.new(mr_washi.outputs["Result"], mul_all.inputs[1])

    # Base lantern color (optionally modulated by `lantern_kanji.png`)
    col_node = nt.nodes.new("ShaderNodeRGB")
    col_node.outputs[0].default_value = (*tuple(float(c) for c in color[:3]), 1.0)
    col_out = col_node.outputs[0]

    if image_path and os.path.isfile(image_path):
        t_lk = nt.nodes.new("ShaderNodeTexImage")
        t_lk.image = bpy.data.images.load(image_path, check_existing=True)
        mix_lk = nt.nodes.new("ShaderNodeMix")
        mix_lk.data_type = "RGBA"
        mix_lk.blend_type = "MULTIPLY"
        mix_lk.inputs["Factor"].default_value = 0.92
        nt.links.new(col_out, mix_lk.inputs[6])
        nt.links.new(t_lk.outputs["Color"], mix_lk.inputs[7])
        col_out = mix_lk.outputs[2]

    mix_shade = nt.nodes.new("ShaderNodeMix")
    mix_shade.data_type = "RGBA"
    mix_shade.blend_type = "MULTIPLY"
    mix_shade.inputs["Factor"].default_value = 1.0
    nt.links.new(col_out, mix_shade.inputs[6])
    nt.links.new(mul_all.outputs["Value"], mix_shade.inputs[7])
    final_col = mix_shade.outputs[2]

    nt.links.new(final_col, bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.82
    if "Emission Color" in bsdf.inputs:
        nt.links.new(final_col, bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        mul_es = nt.nodes.new("ShaderNodeMath")
        mul_es.operation = "MULTIPLY"
        mul_es.inputs[1].default_value = float(strength) * (0.85 if style_mode == "stylized_aaa" else 1.0)
        nt.links.new(mul_all.outputs["Value"], mul_es.inputs[0])
        nt.links.new(mul_es.outputs["Value"], bsdf.inputs["Emission Strength"])

    # Subtle bamboo-rib + paper relief bump
    b_rib = nt.nodes.new("ShaderNodeBump")
    b_rib.inputs["Strength"].default_value = 0.14
    b_rib.inputs["Distance"].default_value = 0.012
    nt.links.new(w_rib.outputs["Fac"], b_rib.inputs["Height"])
    nt.links.new(b_rib.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_shoji_screen_material(
    mat_name: str = "v4_shoji_screen_warm",
    color=(1.0, 0.76, 0.44),
    strength: float = 2.0,
    style_mode: str = "cinema_blender",
):
    """Build warm backlit translucent rice-paper shoji window glow material (soft warm interior amber)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    geo = nt.nodes.new("ShaderNodeNewGeometry")
    n_p = nt.nodes.new("ShaderNodeTexNoise")
    n_p.inputs["Scale"].default_value = 3.5
    n_p.inputs["Detail"].default_value = 5.0
    n_p.inputs["Roughness"].default_value = 0.62
    nt.links.new(geo.outputs["Position"], n_p.inputs["Vector"])

    mr_p = nt.nodes.new("ShaderNodeMapRange")
    mr_p.clamp = True
    mr_p.inputs["From Min"].default_value = 0.25
    mr_p.inputs["From Max"].default_value = 0.75
    mr_p.inputs["To Min"].default_value = 0.80
    mr_p.inputs["To Max"].default_value = 1.12
    nt.links.new(n_p.outputs["Fac"], mr_p.inputs["Value"])

    rgb = nt.nodes.new("ShaderNodeRGB")
    rgb.outputs[0].default_value = (*tuple(float(c) for c in color[:3]), 1.0)
    mix_c = nt.nodes.new("ShaderNodeMix")
    mix_c.data_type = "RGBA"
    mix_c.blend_type = "MULTIPLY"
    mix_c.inputs["Factor"].default_value = 1.0
    nt.links.new(rgb.outputs[0], mix_c.inputs[6])
    nt.links.new(mr_p.outputs["Result"], mix_c.inputs[7])

    nt.links.new(mix_c.outputs[2], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.84
    if "Emission Color" in bsdf.inputs:
        nt.links.new(mix_c.outputs[2], bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        mul_s = nt.nodes.new("ShaderNodeMath")
        mul_s.operation = "MULTIPLY"
        mul_s.inputs[1].default_value = float(strength)
        nt.links.new(mr_p.outputs["Result"], mul_s.inputs[0])
        nt.links.new(mul_s.outputs["Value"], bsdf.inputs["Emission Strength"])

    b_p = nt.nodes.new("ShaderNodeBump")
    b_p.inputs["Strength"].default_value = 0.04
    b_p.inputs["Distance"].default_value = 0.005
    nt.links.new(n_p.outputs["Fac"], b_p.inputs["Height"])
    nt.links.new(b_p.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_venetian_canal_water(
    mat_name: str = "v4_venetian_canal",
    style_mode: str = "cinema_blender",
    canal_half_width: float = 13.0,
):
    """Build deep moody emerald-sapphire Venetian canal water shader with slow multi-scale boat-wake
    ripples linked to BOTH Normal & Coat Normal so bridge lanterns & lit palazzo arches stretch into
    luminous liquid ribbons across the water (never flat grey!)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sep.inputs["Vector"])

    # Grade canal body color from mossy dark emerald near quay walls (|X| -> canal_half_width) to deep sapphire-teal center
    abs_x = nt.nodes.new("ShaderNodeMath")
    abs_x.operation = "ABSOLUTE"
    nt.links.new(sep.outputs["X"], abs_x.inputs[0])

    mr_quay = nt.nodes.new("ShaderNodeMapRange")
    mr_quay.clamp = True
    mr_quay.inputs["From Min"].default_value = 0.0
    mr_quay.inputs["From Max"].default_value = max(2.0, float(canal_half_width))
    mr_quay.inputs["To Min"].default_value = 0.0
    mr_quay.inputs["To Max"].default_value = 1.0
    nt.links.new(abs_x.outputs["Value"], mr_quay.inputs["Value"])

    n_eddy = nt.nodes.new("ShaderNodeTexNoise")
    n_eddy.inputs["Scale"].default_value = 0.08
    n_eddy.inputs["Detail"].default_value = 4.0
    n_eddy.inputs["Roughness"].default_value = 0.55
    nt.links.new(geo.outputs["Position"], n_eddy.inputs["Vector"])

    mix_col_fac = nt.nodes.new("ShaderNodeMix")
    mix_col_fac.data_type = "FLOAT"
    mix_col_fac.inputs["Factor"].default_value = 0.35
    nt.links.new(mr_quay.outputs["Result"], mix_col_fac.inputs["A"])
    nt.links.new(n_eddy.outputs["Fac"], mix_col_fac.inputs["B"])

    ramp_c = nt.nodes.new("ShaderNodeValToRGB")
    ramp_c.color_ramp.interpolation = "EASE"
    ramp_c.color_ramp.elements[0].position = 0.0
    ramp_c.color_ramp.elements[0].color = (0.005, 0.068, 0.125, 1.0)  # deep Venetian sapphire-teal center
    ramp_c.color_ramp.elements[1].position = 1.0
    ramp_c.color_ramp.elements[1].color = (0.012, 0.135, 0.095, 1.0)  # mossy dark emerald quay edge
    e_mid = ramp_c.color_ramp.elements.new(0.55)
    e_mid.color = (0.008, 0.105, 0.115, 1.0)
    nt.links.new(mix_col_fac.outputs["Result"], ramp_c.inputs["Fac"])
    nt.links.new(ramp_c.outputs["Color"], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.045 if style_mode != "stylized_aaa" else 0.08
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = 1.28
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.45
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.14
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.025

    # 3-scale slow boat-wake swell + canal chop + fine shimmering twilight ripples -> BOTH Normal & Coat Normal!
    mp_wk = nt.nodes.new("ShaderNodeMapping")
    mp_wk.inputs["Scale"].default_value = (0.14, 0.065, 0.08)
    nt.links.new(geo.outputs["Position"], mp_wk.inputs["Vector"])

    n_wk = nt.nodes.new("ShaderNodeTexNoise")
    n_wk.inputs["Scale"].default_value = 1.35
    n_wk.inputs["Detail"].default_value = 4.0
    n_wk.inputs["Roughness"].default_value = 0.50
    if "Distortion" in n_wk.inputs:
        n_wk.inputs["Distortion"].default_value = 0.32
    nt.links.new(mp_wk.outputs["Vector"], n_wk.inputs["Vector"])

    b_wk = nt.nodes.new("ShaderNodeBump")
    b_wk.inputs["Strength"].default_value = 0.38 if style_mode != "stylized_aaa" else 0.22
    b_wk.inputs["Distance"].default_value = 0.14
    nt.links.new(n_wk.outputs["Fac"], b_wk.inputs["Height"])

    n_ch = nt.nodes.new("ShaderNodeTexNoise")
    n_ch.inputs["Scale"].default_value = 0.55
    n_ch.inputs["Detail"].default_value = 5.0
    n_ch.inputs["Roughness"].default_value = 0.55
    nt.links.new(geo.outputs["Position"], n_ch.inputs["Vector"])

    b_ch = nt.nodes.new("ShaderNodeBump")
    b_ch.inputs["Strength"].default_value = 0.30 if style_mode != "stylized_aaa" else 0.16
    b_ch.inputs["Distance"].default_value = 0.06
    nt.links.new(n_ch.outputs["Fac"], b_ch.inputs["Height"])
    nt.links.new(b_wk.outputs["Normal"], b_ch.inputs["Normal"])

    n_fn = nt.nodes.new("ShaderNodeTexNoise")
    n_fn.inputs["Scale"].default_value = 2.0
    n_fn.inputs["Detail"].default_value = 6.0
    n_fn.inputs["Roughness"].default_value = 0.58
    nt.links.new(geo.outputs["Position"], n_fn.inputs["Vector"])

    b_fn = nt.nodes.new("ShaderNodeBump")
    b_fn.inputs["Strength"].default_value = 0.18 if style_mode != "stylized_aaa" else 0.09
    b_fn.inputs["Distance"].default_value = 0.022
    nt.links.new(n_fn.outputs["Fac"], b_fn.inputs["Height"])
    nt.links.new(b_ch.outputs["Normal"], b_fn.inputs["Normal"])

    nt.links.new(b_fn.outputs["Normal"], bsdf.inputs["Normal"])
    if "Coat Normal" in bsdf.inputs:
        nt.links.new(b_fn.outputs["Normal"], bsdf.inputs["Coat Normal"])
    return mat


def build_carrara_marble_check_material(
    mat_name: str = "v4_carrara_marble_check",
    style_mode: str = "cinema_blender",
    tile_size: float = 2.6,
):
    """Build polished diagonal checkerboard Carrara white & Verde Alpi dark emerald-grey marble
    palazzo gallery floor with mineral veining and crisp stone grout micro-bevel."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    geo = nt.nodes.new("ShaderNodeNewGeometry")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(45.0))
    nt.links.new(geo.outputs["Position"], mp.inputs["Vector"])

    # Checkerboard tile selector (white Carrara vs dark Verde Alpi emerald-grey)
    chk = nt.nodes.new("ShaderNodeTexChecker")
    chk.inputs["Scale"].default_value = 1.0 / max(0.5, float(tile_size))
    nt.links.new(mp.outputs["Vector"], chk.inputs["Vector"])

    # Mineral marble veining wave texture
    w_vn = nt.nodes.new("ShaderNodeTexWave")
    w_vn.wave_type = "BANDS"
    w_vn.wave_profile = "SIN"
    w_vn.inputs["Scale"].default_value = 0.55
    w_vn.inputs["Distortion"].default_value = 6.5
    w_vn.inputs["Detail"].default_value = 5.0
    w_vn.inputs["Detail Roughness"].default_value = 0.62
    nt.links.new(geo.outputs["Position"], w_vn.inputs["Vector"])

    ramp_white = nt.nodes.new("ShaderNodeValToRGB")
    ramp_white.color_ramp.elements[0].position = 0.12
    ramp_white.color_ramp.elements[0].color = (0.62, 0.63, 0.65, 1.0)
    ramp_white.color_ramp.elements[1].position = 0.42
    ramp_white.color_ramp.elements[1].color = (0.91, 0.90, 0.87, 1.0)
    nt.links.new(w_vn.outputs["Fac"], ramp_white.inputs["Fac"])

    ramp_dark = nt.nodes.new("ShaderNodeValToRGB")
    ramp_dark.color_ramp.elements[0].position = 0.14
    ramp_dark.color_ramp.elements[0].color = (0.28, 0.36, 0.31, 1.0)
    ramp_dark.color_ramp.elements[1].position = 0.38
    ramp_dark.color_ramp.elements[1].color = (0.075, 0.135, 0.105, 1.0)
    nt.links.new(w_vn.outputs["Fac"], ramp_dark.inputs["Fac"])

    mix_tile = nt.nodes.new("ShaderNodeMix")
    mix_tile.data_type = "RGBA"
    nt.links.new(chk.outputs["Fac"], mix_tile.inputs["Factor"])
    nt.links.new(ramp_dark.outputs["Color"], mix_tile.inputs[6])
    nt.links.new(ramp_white.outputs["Color"], mix_tile.inputs[7])

    # Recessed stone grout lines matching tile_size cleanly
    brk = nt.nodes.new("ShaderNodeTexBrick")
    brk.offset = 0.0
    brk.inputs["Scale"].default_value = 1.0
    brk.inputs["Brick Width"].default_value = max(0.5, float(tile_size))
    brk.inputs["Row Height"].default_value = max(0.5, float(tile_size))
    brk.inputs["Mortar Size"].default_value = 0.022
    brk.inputs["Mortar Smooth"].default_value = 0.30
    nt.links.new(mp.outputs["Vector"], brk.inputs["Vector"])

    # Invert Brick Fac (1 on mortar -> grout darkening & roughness lift)
    inv_gr = nt.nodes.new("ShaderNodeMath")
    inv_gr.operation = "SUBTRACT"
    inv_gr.use_clamp = True
    inv_gr.inputs[0].default_value = 1.0
    nt.links.new(brk.outputs["Fac"], inv_gr.inputs[1])

    mix_col = nt.nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.inputs[7].default_value = (0.26, 0.25, 0.23, 1.0)
    nt.links.new(inv_gr.outputs["Value"], mix_col.inputs["Factor"])
    nt.links.new(mix_tile.outputs[2], mix_col.inputs[6])
    nt.links.new(mix_col.outputs[2], bsdf.inputs["Base Color"])

    base_r = 0.12 if style_mode != "stylized_aaa" else 0.22
    mix_r = nt.nodes.new("ShaderNodeMix")
    mix_r.data_type = "FLOAT"
    mix_r.inputs["A"].default_value = base_r
    mix_r.inputs["B"].default_value = 0.65
    nt.links.new(inv_gr.outputs["Value"], mix_r.inputs["Factor"])
    nt.links.new(mix_r.outputs["Result"], bsdf.inputs["Roughness"])

    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.35 if style_mode != "stylized_aaa" else 0.15
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.06

    b_gr = nt.nodes.new("ShaderNodeBump")
    b_gr.inputs["Strength"].default_value = 0.16 if style_mode != "stylized_aaa" else 0.08
    b_gr.inputs["Distance"].default_value = 0.015
    nt.links.new(brk.outputs["Fac"], b_gr.inputs["Height"])
    nt.links.new(b_gr.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_venetian_lantern_glass_material(
    mat_name: str = "v4_venetian_lantern_glass",
    color=(1.0, 0.58, 0.16),
    strength: float = 3.2,
    style_mode: str = "cinema_blender",
):
    """Build warm 2400K golden-amber frosted Venetian globe lantern glass shader with rich amber core-to-rim
    falloff tuned cleanly for AgX (zero white clipping!)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.42

    col_rgb = tuple(float(c) for c in color[:3])
    core_col = (min(1.0, col_rgb[0]), min(1.0, col_rgb[1] * 1.08), min(1.0, col_rgb[2] * 1.15), 1.0)
    rim_col = (col_rgb[0] * 0.90, col_rgb[1] * 0.62, col_rgb[2] * 0.36, 1.0)

    mix_g = nt.nodes.new("ShaderNodeMix")
    mix_g.data_type = "RGBA"
    nt.links.new(lw.outputs["Facing"], mix_g.inputs["Factor"])
    mix_g.inputs[6].default_value = core_col
    mix_g.inputs[7].default_value = rim_col

    nt.links.new(mix_g.outputs[2], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.28
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.30
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.08
    if "Emission Color" in bsdf.inputs:
        nt.links.new(mix_g.outputs[2], bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        mr_s = nt.nodes.new("ShaderNodeMapRange")
        mr_s.clamp = True
        mr_s.inputs["From Min"].default_value = 0.0
        mr_s.inputs["From Max"].default_value = 1.0
        mr_s.inputs["To Min"].default_value = float(strength) * 1.05
        mr_s.inputs["To Max"].default_value = float(strength) * 0.48
        nt.links.new(lw.outputs["Facing"], mr_s.inputs["Value"])
        nt.links.new(mr_s.outputs["Result"], bsdf.inputs["Emission Strength"])
    return mat


def build_venetian_window_warm_material(
    mat_name: str = "v4_venetian_window_warm",
    color=(1.0, 0.62, 0.24),
    strength: float = 1.45,
    style_mode: str = "cinema_blender",
):
    """Build candlelit Venetian palazzo interior window shader: warm amber room glow modulated by subtle
    dark interior drapes/room shadows beneath reflective leaded glass (never flat white cutouts under AgX!)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    geo = nt.nodes.new("ShaderNodeNewGeometry")

    # Vertical curtain/drape folds + broader interior room shadow modulation
    mp_dr = nt.nodes.new("ShaderNodeMapping")
    mp_dr.inputs["Scale"].default_value = (0.55, 0.55, 0.18)
    nt.links.new(geo.outputs["Position"], mp_dr.inputs["Vector"])

    n_dr = nt.nodes.new("ShaderNodeTexNoise")
    n_dr.inputs["Scale"].default_value = 1.65
    n_dr.inputs["Detail"].default_value = 4.0
    n_dr.inputs["Roughness"].default_value = 0.58
    nt.links.new(mp_dr.outputs["Vector"], n_dr.inputs["Vector"])

    n_rm = nt.nodes.new("ShaderNodeTexNoise")
    n_rm.inputs["Scale"].default_value = 0.22
    n_rm.inputs["Detail"].default_value = 3.0
    n_rm.inputs["Roughness"].default_value = 0.50
    nt.links.new(geo.outputs["Position"], n_rm.inputs["Vector"])

    mix_n = nt.nodes.new("ShaderNodeMix")
    mix_n.data_type = "FLOAT"
    mix_n.inputs["Factor"].default_value = 0.45
    nt.links.new(n_dr.outputs["Fac"], mix_n.inputs["A"])
    nt.links.new(n_rm.outputs["Fac"], mix_n.inputs["B"])

    mr_int = nt.nodes.new("ShaderNodeMapRange")
    mr_int.clamp = True
    mr_int.inputs["From Min"].default_value = 0.26
    mr_int.inputs["From Max"].default_value = 0.74
    mr_int.inputs["To Min"].default_value = 0.22
    mr_int.inputs["To Max"].default_value = 1.0
    nt.links.new(mix_n.outputs["Result"], mr_int.inputs["Value"])

    col_rgb = tuple(float(c) for c in color[:3])
    ramp_c = nt.nodes.new("ShaderNodeValToRGB")
    ramp_c.color_ramp.interpolation = "EASE"
    ramp_c.color_ramp.elements[0].position = 0.18
    ramp_c.color_ramp.elements[0].color = (0.14, 0.08, 0.04, 1.0)
    ramp_c.color_ramp.elements[1].position = 0.85
    ramp_c.color_ramp.elements[1].color = (*col_rgb, 1.0)
    nt.links.new(mr_int.outputs["Result"], ramp_c.inputs["Fac"])

    nt.links.new(ramp_c.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.08
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = 1.50
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.55
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.04
    if "Emission Color" in bsdf.inputs:
        nt.links.new(ramp_c.outputs["Color"], bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        mul_s = nt.nodes.new("ShaderNodeMath")
        mul_s.operation = "MULTIPLY"
        mul_s.inputs[1].default_value = float(strength)
        nt.links.new(mr_int.outputs["Result"], mul_s.inputs[0])
        nt.links.new(mul_s.outputs["Value"], bsdf.inputs["Emission Strength"])
    return mat


def build_magma_fissure_material(
    mat_name: str = "v4_magma_fissure",
    style_mode: str = "cinema_blender",
):
    """Build cooled cracked dark volcanic basalt crust (~75% surface) laced with jagged, multi-octave
    noise-warped molten magma fissures (deep crimson -> vivid fiery orange -> molten gold under AgX)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    geo = nt.nodes.new("ShaderNodeNewGeometry")

    # Strong multi-octave Noise domain displacement so Voronoi edges warp into jagged organic lava cracks!
    n_warp1 = nt.nodes.new("ShaderNodeTexNoise")
    n_warp1.inputs["Scale"].default_value = 0.22
    n_warp1.inputs["Detail"].default_value = 8.0
    n_warp1.inputs["Roughness"].default_value = 0.68
    nt.links.new(geo.outputs["Position"], n_warp1.inputs["Vector"])

    v_sub1 = nt.nodes.new("ShaderNodeVectorMath")
    v_sub1.operation = "SUBTRACT"
    v_sub1.inputs[1].default_value = (0.5, 0.5, 0.5)
    nt.links.new(n_warp1.outputs["Color"], v_sub1.inputs[0])

    v_sc1 = nt.nodes.new("ShaderNodeVectorMath")
    v_sc1.operation = "SCALE"
    v_sc1.inputs["Scale"].default_value = 4.6
    nt.links.new(v_sub1.outputs["Vector"], v_sc1.inputs[0])

    n_warp2 = nt.nodes.new("ShaderNodeTexNoise")
    n_warp2.inputs["Scale"].default_value = 1.05
    n_warp2.inputs["Detail"].default_value = 8.0
    n_warp2.inputs["Roughness"].default_value = 0.65
    nt.links.new(geo.outputs["Position"], n_warp2.inputs["Vector"])

    v_sub2 = nt.nodes.new("ShaderNodeVectorMath")
    v_sub2.operation = "SUBTRACT"
    v_sub2.inputs[1].default_value = (0.5, 0.5, 0.5)
    nt.links.new(n_warp2.outputs["Color"], v_sub2.inputs[0])

    v_sc2 = nt.nodes.new("ShaderNodeVectorMath")
    v_sc2.operation = "SCALE"
    v_sc2.inputs["Scale"].default_value = 1.15
    nt.links.new(v_sub2.outputs["Vector"], v_sc2.inputs[0])

    v_add1 = nt.nodes.new("ShaderNodeVectorMath")
    v_add1.operation = "ADD"
    nt.links.new(geo.outputs["Position"], v_add1.inputs[0])
    nt.links.new(v_sc1.outputs["Vector"], v_add1.inputs[1])

    v_warped = nt.nodes.new("ShaderNodeVectorMath")
    v_warped.operation = "ADD"
    nt.links.new(v_add1.outputs["Vector"], v_warped.inputs[0])
    nt.links.new(v_sc2.outputs["Vector"], v_warped.inputs[1])

    # Macro jagged molten magma rivers + thin branching cooling fractures
    v_mac = nt.nodes.new("ShaderNodeTexVoronoi")
    v_mac.feature = "DISTANCE_TO_EDGE"
    v_mac.inputs["Scale"].default_value = 0.16
    nt.links.new(v_warped.outputs["Vector"], v_mac.inputs["Vector"])

    v_fin = nt.nodes.new("ShaderNodeTexVoronoi")
    v_fin.feature = "DISTANCE_TO_EDGE"
    v_fin.inputs["Scale"].default_value = 0.42
    nt.links.new(v_warped.outputs["Vector"], v_fin.inputs["Vector"])

    # Convert distances to narrow fissure heat masks so ~75% stays dark cooled basalt crust!
    mr_main = nt.nodes.new("ShaderNodeMapRange")
    mr_main.clamp = True
    mr_main.inputs["From Min"].default_value = 0.005
    mr_main.inputs["From Max"].default_value = 0.072
    mr_main.inputs["To Min"].default_value = 1.0
    mr_main.inputs["To Max"].default_value = 0.0
    nt.links.new(v_mac.outputs["Distance"], mr_main.inputs["Value"])

    mr_sub = nt.nodes.new("ShaderNodeMapRange")
    mr_sub.clamp = True
    mr_sub.inputs["From Min"].default_value = 0.004
    mr_sub.inputs["From Max"].default_value = 0.036
    mr_sub.inputs["To Min"].default_value = 0.65
    mr_sub.inputs["To Max"].default_value = 0.0
    nt.links.new(v_fin.outputs["Distance"], mr_sub.inputs["Value"])

    heat_max = nt.nodes.new("ShaderNodeMath")
    heat_max.operation = "MAXIMUM"
    heat_max.use_clamp = True
    nt.links.new(mr_main.outputs["Result"], heat_max.inputs[0])
    nt.links.new(mr_sub.outputs["Result"], heat_max.inputs[1])

    # Cooled dark rocky volcanic basalt crust albedo
    n_rock = nt.nodes.new("ShaderNodeTexNoise")
    n_rock.inputs["Scale"].default_value = 2.2
    n_rock.inputs["Detail"].default_value = 8.0
    n_rock.inputs["Roughness"].default_value = 0.68
    nt.links.new(geo.outputs["Position"], n_rock.inputs["Vector"])

    ramp_crust = nt.nodes.new("ShaderNodeValToRGB")
    ramp_crust.color_ramp.elements[0].position = 0.25
    ramp_crust.color_ramp.elements[0].color = (0.028, 0.028, 0.034, 1.0)
    ramp_crust.color_ramp.elements[1].position = 0.78
    ramp_crust.color_ramp.elements[1].color = (0.085, 0.082, 0.095, 1.0)
    nt.links.new(n_rock.outputs["Fac"], ramp_crust.inputs["Fac"])
    nt.links.new(ramp_crust.outputs["Color"], bsdf.inputs["Base Color"])

    # Roughness: 0.80 rough cooled volcanic crust, 0.26 glossy molten magma inside veins
    mr_r = nt.nodes.new("ShaderNodeMapRange")
    mr_r.clamp = True
    mr_r.inputs["From Min"].default_value = 0.0
    mr_r.inputs["From Max"].default_value = 1.0
    mr_r.inputs["To Min"].default_value = 0.80
    mr_r.inputs["To Max"].default_value = 0.26
    nt.links.new(heat_max.outputs["Value"], mr_r.inputs["Value"])
    nt.links.new(mr_r.outputs["Result"], bsdf.inputs["Roughness"])

    # Saturated AgX-calibrated volcanic magma gradient (zero pastel-pink blowout!)
    ramp_em = nt.nodes.new("ShaderNodeValToRGB")
    ramp_em.color_ramp.interpolation = "EASE"
    ramp_em.color_ramp.elements[0].position = 0.0
    ramp_em.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
    ramp_em.color_ramp.elements[1].position = 1.0
    ramp_em.color_ramp.elements[1].color = (1.0, 0.50, 0.03, 1.0)  # molten gold core
    e1 = ramp_em.color_ramp.elements.new(0.22)
    e1.color = (0.42, 0.015, 0.002, 1.0)  # deep cooling ember crimson
    e2 = ramp_em.color_ramp.elements.new(0.62)
    e2.color = (1.0, 0.22, 0.012, 1.0)  # vivid molten orange
    nt.links.new(heat_max.outputs["Value"], ramp_em.inputs["Fac"])

    # Calibrated AgX emission strength (4.8 peak inside molten core -> 0.0 across cooled crust)
    mul_es = nt.nodes.new("ShaderNodeMath")
    mul_es.operation = "MULTIPLY"
    mul_es.inputs[1].default_value = 4.8 if style_mode != "stylized_aaa" else 4.2
    nt.links.new(heat_max.outputs["Value"], mul_es.inputs[0])

    if "Emission Color" in bsdf.inputs:
        nt.links.new(ramp_em.outputs["Color"], bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        nt.links.new(mul_es.outputs["Value"], bsdf.inputs["Emission Strength"])

    # Raised cooled basalt crust over recessed jagged molten fissures + craggy lava-rock bump
    inv_h = nt.nodes.new("ShaderNodeMath")
    inv_h.operation = "SUBTRACT"
    inv_h.use_clamp = True
    inv_h.inputs[0].default_value = 1.0
    nt.links.new(heat_max.outputs["Value"], inv_h.inputs[1])

    b_cr = nt.nodes.new("ShaderNodeBump")
    b_cr.inputs["Strength"].default_value = 0.72
    b_cr.inputs["Distance"].default_value = 0.20
    nt.links.new(inv_h.outputs["Value"], b_cr.inputs["Height"])

    b_rk = nt.nodes.new("ShaderNodeBump")
    b_rk.inputs["Strength"].default_value = 0.42
    b_rk.inputs["Distance"].default_value = 0.05
    nt.links.new(n_rock.outputs["Fac"], b_rk.inputs["Height"])
    nt.links.new(b_cr.outputs["Normal"], b_rk.inputs["Normal"])
    nt.links.new(b_rk.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_biolum_crystal_material(
    kind: str = "cyan",
    mat_name: str | None = None,
    style_mode: str = "cinema_blender",
):
    """Build dark mirror-faceted translucent refractive gemstone quartz shader (`kind='cyan'|'amethyst'`):
    deep saturated glass body (`Transmission=0.78`, `IOR=1.62`, `Roughness=0.04`, `Coat Weight=1.0`,
    `Coat Roughness=0.015`) with a smooth vertical base-to-heart internal glow + delicate hairline
    internal cleavage glints (zero surface noise blotches, zero pastel washout)."""
    import bpy

    k = str(kind or "cyan").strip().lower()
    mname = mat_name or f"v4_biolum_crystal_{k}"
    if mname in bpy.data.materials:
        return bpy.data.materials[mname]
    mat = bpy.data.materials.new(mname)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    if k == "amethyst":
        base_col = (0.14, 0.016, 0.30, 1.0)
        edge_col = (0.04, 0.005, 0.11, 1.0)
        em_col = (0.46, 0.05, 1.0, 1.0)
        heart_str = 0.95
    else:
        base_col = (0.012, 0.16, 0.26, 1.0)
        edge_col = (0.004, 0.05, 0.10, 1.0)
        em_col = (0.015, 0.74, 1.0, 1.0)
        heart_str = 1.05

    geo = nt.nodes.new("ShaderNodeNewGeometry")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep_g = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Generated"], sep_g.inputs["Vector"])

    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.44

    # Dark glassy refractive gemstone body (mirror-dark sapphire/amethyst on grazing facets!)
    mix_base = nt.nodes.new("ShaderNodeMix")
    mix_base.data_type = "RGBA"
    nt.links.new(lw.outputs["Facing"], mix_base.inputs["Factor"])
    mix_base.inputs[6].default_value = base_col
    mix_base.inputs[7].default_value = edge_col

    nt.links.new(mix_base.outputs[2], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.04 if style_mode != "stylized_aaa" else 0.08
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = 1.62
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.75
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 1.0
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.015
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = 0.78 if style_mode != "stylized_aaa" else 0.42

    # Smooth vertical base-to-heart luminance (glowing near rock base -> dark translucent glassy tips!)
    mr_base = nt.nodes.new("ShaderNodeMapRange")
    mr_base.clamp = True
    mr_base.inputs["From Min"].default_value = 0.04
    mr_base.inputs["From Max"].default_value = 0.64
    mr_base.inputs["To Min"].default_value = 1.0
    mr_base.inputs["To Max"].default_value = 0.08
    nt.links.new(sep_g.outputs["Z"], mr_base.inputs["Value"])

    pow_base = nt.nodes.new("ShaderNodeMath")
    pow_base.operation = "POWER"
    pow_base.inputs[1].default_value = 1.8
    nt.links.new(mr_base.outputs["Result"], pow_base.inputs[0])

    # Ultra-delicate hairline crystalline cleavage glints (razor-thin Voronoi edge lines, zero blotches!)
    v_clv = nt.nodes.new("ShaderNodeTexVoronoi")
    v_clv.feature = "DISTANCE_TO_EDGE"
    v_clv.inputs["Scale"].default_value = 1.5
    nt.links.new(geo.outputs["Position"], v_clv.inputs["Vector"])

    mr_clv = nt.nodes.new("ShaderNodeMapRange")
    mr_clv.clamp = True
    mr_clv.inputs["From Min"].default_value = 0.0
    mr_clv.inputs["From Max"].default_value = 0.016
    mr_clv.inputs["To Min"].default_value = 0.32
    mr_clv.inputs["To Max"].default_value = 0.0
    nt.links.new(v_clv.outputs["Distance"], mr_clv.inputs["Value"])

    add_heart = nt.nodes.new("ShaderNodeMath")
    add_heart.operation = "ADD"
    add_heart.use_clamp = True
    nt.links.new(pow_base.outputs["Value"], add_heart.inputs[0])
    nt.links.new(mr_clv.outputs["Result"], add_heart.inputs[1])

    # Fresnel core focus so outer beveled prism faces stay dark & mirror-reflective!
    inv_f = nt.nodes.new("ShaderNodeMapRange")
    inv_f.clamp = True
    inv_f.inputs["From Min"].default_value = 0.0
    inv_f.inputs["From Max"].default_value = 0.78
    inv_f.inputs["To Min"].default_value = 1.0
    inv_f.inputs["To Max"].default_value = 0.12
    nt.links.new(lw.outputs["Facing"], inv_f.inputs["Value"])

    mul_core = nt.nodes.new("ShaderNodeMath")
    mul_core.operation = "MULTIPLY"
    nt.links.new(add_heart.outputs["Value"], mul_core.inputs[0])
    nt.links.new(inv_f.outputs["Result"], mul_core.inputs[1])

    mul_es = nt.nodes.new("ShaderNodeMath")
    mul_es.operation = "MULTIPLY"
    mul_es.inputs[1].default_value = heart_str
    nt.links.new(mul_core.outputs["Value"], mul_es.inputs[0])

    if "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = em_col
    if "Emission Strength" in bsdf.inputs:
        nt.links.new(mul_es.outputs["Value"], bsdf.inputs["Emission Strength"])

    # Ultra-subtle horizontal quartz growth striations bump (keeps facet speculars razor-crisp)
    mp_st = nt.nodes.new("ShaderNodeMapping")
    mp_st.inputs["Scale"].default_value = (1.2, 1.2, 10.0)
    nt.links.new(geo.outputs["Position"], mp_st.inputs["Vector"])
    n_st = nt.nodes.new("ShaderNodeTexNoise")
    n_st.inputs["Scale"].default_value = 2.0
    n_st.inputs["Detail"].default_value = 3.0
    n_st.inputs["Roughness"].default_value = 0.50
    nt.links.new(mp_st.outputs["Vector"], n_st.inputs["Vector"])

    b_cr = nt.nodes.new("ShaderNodeBump")
    b_cr.inputs["Strength"].default_value = 0.035
    b_cr.inputs["Distance"].default_value = 0.005
    nt.links.new(n_st.outputs["Fac"], b_cr.inputs["Height"])
    nt.links.new(b_cr.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_scifi_emissive_material(
    mat_name: str = "v4_scifi_emissive",
    color=(0.08, 0.86, 1.0),
    strength: float = 3.0,
    scanlines: bool = False,
    core_falloff: bool = False,
    style_mode: str = "cinema_blender",
):
    """Build calibrated AgX-safe sci-fi emissive shader (holograms, amber hazard beacons, reactor core,
    warm 2700K interior ceiling light troughs)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    col_rgba = (*tuple(float(c) for c in color[:3]), 1.0)
    bsdf.inputs["Base Color"].default_value = col_rgba
    bsdf.inputs["Roughness"].default_value = 0.20

    mod_sock = None
    if scanlines:
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        w_sc = nt.nodes.new("ShaderNodeTexWave")
        w_sc.wave_type = "BANDS"
        w_sc.bands_direction = "Z"
        w_sc.wave_profile = "SIN"
        w_sc.inputs["Scale"].default_value = 18.0
        nt.links.new(geo.outputs["Position"], w_sc.inputs["Vector"])
        mr_sc = nt.nodes.new("ShaderNodeMapRange")
        mr_sc.clamp = True
        mr_sc.inputs["From Min"].default_value = 0.0
        mr_sc.inputs["From Max"].default_value = 1.0
        mr_sc.inputs["To Min"].default_value = 0.72
        mr_sc.inputs["To Max"].default_value = 1.05
        nt.links.new(w_sc.outputs["Fac"], mr_sc.inputs["Value"])
        mod_sock = mr_sc.outputs["Result"]

    if core_falloff:
        lw = nt.nodes.new("ShaderNodeLayerWeight")
        lw.inputs["Blend"].default_value = 0.40
        mr_cf = nt.nodes.new("ShaderNodeMapRange")
        mr_cf.clamp = True
        mr_cf.inputs["From Min"].default_value = 0.0
        mr_cf.inputs["From Max"].default_value = 1.0
        mr_cf.inputs["To Min"].default_value = 1.05
        mr_cf.inputs["To Max"].default_value = 0.48
        nt.links.new(lw.outputs["Facing"], mr_cf.inputs["Value"])
        if mod_sock is not None:
            mul_m = nt.nodes.new("ShaderNodeMath")
            mul_m.operation = "MULTIPLY"
            nt.links.new(mod_sock, mul_m.inputs[0])
            nt.links.new(mr_cf.outputs["Result"], mul_m.inputs[1])
            mod_sock = mul_m.outputs["Value"]
        else:
            mod_sock = mr_cf.outputs["Result"]

    if "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = col_rgba
    if "Emission Strength" in bsdf.inputs:
        if mod_sock is not None:
            mul_es = nt.nodes.new("ShaderNodeMath")
            mul_es.operation = "MULTIPLY"
            mul_es.inputs[1].default_value = float(strength)
            nt.links.new(mod_sock, mul_es.inputs[0])
            nt.links.new(mul_es.outputs["Value"], bsdf.inputs["Emission Strength"])
        else:
            bsdf.inputs["Emission Strength"].default_value = float(strength)
    return mat


def build_emissive_filament_material(mat_name: str = "v4_edison_warm", color=(1.0, 0.72, 0.34), strength: float = 18.0):
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    if "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*color, 1.0)
        bsdf.inputs["Emission Strength"].default_value = strength
    return mat


def _resolve_ph_scan_maps(ph_ids: tuple[str, ...], fallback_role: str = "stone_dark") -> dict[str, str]:
    """Resolve the first locally cached Poly Haven 2K/4K scan from `ph_ids`, falling back to AmbientCG."""
    import json

    for ph_id in ph_ids:
        tdir = os.path.join(PH.cache_root(), "materials", "polyhaven", ph_id)
        for meta_fn in ("maps_4k.json", "maps_2k.json", "maps_1k.json"):
            mp = os.path.join(tdir, meta_fn)
            if os.path.isfile(mp):
                try:
                    loaded = json.load(open(mp, encoding="utf-8"))
                    if loaded and all(os.path.isfile(p) for p in loaded.values()):
                        return loaded
                except Exception:
                    pass
        if os.path.isdir(tdir):
            for res_tag in ("4k", "2k", "1k"):
                cand: dict[str, str] = {}
                for key, suffix in (
                    ("color", f"{ph_id}_diff_{res_tag}.jpg"),
                    ("normal", f"{ph_id}_nor_gl_{res_tag}.jpg"),
                    ("roughness", f"{ph_id}_rough_{res_tag}.jpg"),
                    ("ao", f"{ph_id}_ao_{res_tag}.jpg"),
                    ("displacement", f"{ph_id}_disp_{res_tag}.jpg"),
                ):
                    p = os.path.join(tdir, suffix)
                    if os.path.isfile(p):
                        cand[key] = p
                if cand.get("color"):
                    return cand
    fb = arch_pbr.resolve_role_spec(fallback_role)
    return dict(fb.get("maps") or {})


def build_multilayer_terrain_material(
    mat_name: str = "v4_gothic_valley_terrain",
    style_mode: str = "cinema_blender",
    water_z: float = 0.0,
    ridge_z: float = 16.0,
):
    """Build World v4.5 4-layer height-blended biome terrain shader using Object-space Tri-Planar
    Box Projection (`projection='BOX'`) + sharp displacement height-contrast blending driven by
    vertex splat attributes (`splat_moisture`, `splat_slope`, `splat_elevation`) with automatic
    geometry `Normal.Z` & world-Z fallbacks:
      1. Wet Stream Pebbles / Dark Earth (high `splat_moisture`, glossy wet `Roughness ~0.18`),
      2. Lush Mossy Courtyard Earth (flat gentle slopes `Normal.Z > 0.72` + medium moisture),
      3. Weathered Gothic Cliff Limestone (steep cliff faces `Normal.Z < 0.65`),
      4. Sunlit Dry Crag Stone (high elevation peaks & ridges)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    out_node = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")

    tc = nt.nodes.new("ShaderNodeTexCoord")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    def _load(path: str, non_color: bool):
        im = bpy.data.images.load(path, check_existing=True)
        try:
            im.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
        except Exception:
            pass
        return im

    def _build_layer(
        ph_ids: tuple[str, ...],
        fallback_role: str,
        tile_studs: float,
        tint: tuple[float, float, float],
        rough_range: tuple[float, float],
        norm_str: float,
        moss_loam_breakup: bool = False,
        strata_bump: float = 0.0,
        turf_bump: float = 0.0,
    ):
        maps = _resolve_ph_scan_maps(ph_ids, fallback_role=fallback_role)
        mp = nt.nodes.new("ShaderNodeMapping")
        inv_s = 1.0 / max(1.0, float(tile_studs))
        mp.inputs["Scale"].default_value = (inv_s, inv_s, inv_s)
        nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])

        def _box_tex(key: str, non_color: bool):
            p = maps.get(key)
            if not p or not os.path.isfile(p):
                return None
            tn = nt.nodes.new("ShaderNodeTexImage")
            tn.image = _load(p, non_color=non_color)
            tn.projection = "BOX"
            tn.projection_blend = 0.28
            nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
            return tn

        t_col = _box_tex("color", non_color=False)
        if t_col is not None:
            src_col = t_col.outputs["Color"]
            if moss_loam_breakup:
                # Preserve 100% of the 2K rock/soil/twig contrast while modulating organic dark mossy forest earth
                # (~(0.14, 0.23, 0.11) with exposed dark forest humus/pebble patches — ZERO flat green putty!)
                bc = nt.nodes.new("ShaderNodeBrightContrast")
                bc.inputs["Bright"].default_value = 0.06
                bc.inputs["Contrast"].default_value = 0.24
                nt.links.new(src_col, bc.inputs["Color"])

                n_m1 = nt.nodes.new("ShaderNodeTexNoise")
                n_m1.inputs["Scale"].default_value = 0.085
                n_m1.inputs["Detail"].default_value = 6.0
                n_m1.inputs["Roughness"].default_value = 0.65
                nt.links.new(geo.outputs["Position"], n_m1.inputs["Vector"])

                n_m2 = nt.nodes.new("ShaderNodeTexNoise")
                n_m2.inputs["Scale"].default_value = 0.34
                n_m2.inputs["Detail"].default_value = 5.0
                n_m2.inputs["Roughness"].default_value = 0.68
                nt.links.new(geo.outputs["Position"], n_m2.inputs["Vector"])

                mix_mn = nt.nodes.new("ShaderNodeMix")
                mix_mn.data_type = "FLOAT"
                mix_mn.inputs["Factor"].default_value = 0.42
                nt.links.new(n_m1.outputs["Fac"], mix_mn.inputs["A"])
                nt.links.new(n_m2.outputs["Fac"], mix_mn.inputs["B"])

                # Ramp between dark damp forest loam -> deep emerald moss -> sunlit mossy tufts (MULTIPLIED!)
                ramp_ml = nt.nodes.new("ShaderNodeValToRGB")
                ramp_ml.color_ramp.interpolation = "EASE"
                ramp_ml.color_ramp.elements[0].position = 0.24
                ramp_ml.color_ramp.elements[0].color = (0.36, 0.31, 0.23, 1.0)  # exposed dark mossy humus/soil
                ramp_ml.color_ramp.elements[1].position = 0.78
                ramp_ml.color_ramp.elements[1].color = (0.42, 0.66, 0.24, 1.0)  # lush sunlit mossy tufts
                e_m = ramp_ml.color_ramp.elements.new(0.48)
                e_m.color = (0.26, 0.46, 0.18, 1.0)  # deep rich forest-emerald moss
                nt.links.new(mix_mn.outputs["Result"], ramp_ml.inputs["Fac"])

                mix_t = nt.nodes.new("ShaderNodeMix")
                mix_t.data_type = "RGBA"
                mix_t.blend_type = "MULTIPLY"
                mix_t.inputs["Factor"].default_value = 1.0
                nt.links.new(bc.outputs["Color"], mix_t.inputs[6])
                nt.links.new(ramp_ml.outputs["Color"], mix_t.inputs[7])
                col_s = mix_t.outputs[2]
            else:
                mix_t = nt.nodes.new("ShaderNodeMix")
                mix_t.data_type = "RGBA"
                mix_t.blend_type = "MULTIPLY"
                mix_t.inputs["Factor"].default_value = 1.0
                mix_t.inputs[7].default_value = (*tint, 1.0)
                nt.links.new(src_col, mix_t.inputs[6])
                col_s = mix_t.outputs[2]
        else:
            rgb = nt.nodes.new("ShaderNodeRGB")
            rgb.outputs[0].default_value = (*tint, 1.0)
            col_s = rgb.outputs[0]

        if strata_bump > 0.001:
            # Layered horizontal Gothic limestone/slate geological strata shading (kills pale smooth sand-dune look!)
            mp_st = nt.nodes.new("ShaderNodeMapping")
            mp_st.inputs["Scale"].default_value = (0.045, 0.045, 0.26)
            nt.links.new(geo.outputs["Position"], mp_st.inputs["Vector"])

            n_st = nt.nodes.new("ShaderNodeTexNoise")
            n_st.inputs["Scale"].default_value = 1.8
            n_st.inputs["Detail"].default_value = 8.0
            n_st.inputs["Roughness"].default_value = 0.72
            if "Distortion" in n_st.inputs:
                n_st.inputs["Distortion"].default_value = 0.35
            nt.links.new(mp_st.outputs["Vector"], n_st.inputs["Vector"])

            ramp_st = nt.nodes.new("ShaderNodeValToRGB")
            ramp_st.color_ramp.elements[0].position = 0.26
            ramp_st.color_ramp.elements[0].color = (0.56, 0.60, 0.62, 1.0)  # deep weathered slate strata shadow
            ramp_st.color_ramp.elements[1].position = 0.76
            ramp_st.color_ramp.elements[1].color = (1.18, 1.18, 1.14, 1.0)  # lighter exposed limestone ridge
            nt.links.new(n_st.outputs["Fac"], ramp_st.inputs["Fac"])

            mix_st = nt.nodes.new("ShaderNodeMix")
            mix_st.data_type = "RGBA"
            mix_st.blend_type = "MULTIPLY"
            mix_st.inputs["Factor"].default_value = 0.62
            nt.links.new(col_s, mix_st.inputs[6])
            nt.links.new(ramp_st.outputs["Color"], mix_st.inputs[7])
            col_s = mix_st.outputs[2]
        else:
            n_st = None

        t_r = _box_tex("roughness", non_color=True)
        if t_r is not None:
            mr_r = nt.nodes.new("ShaderNodeMapRange")
            mr_r.clamp = True
            mr_r.inputs["From Min"].default_value = 0.0
            mr_r.inputs["From Max"].default_value = 1.0
            mr_r.inputs["To Min"].default_value = float(rough_range[0])
            mr_r.inputs["To Max"].default_value = float(rough_range[1])
            nt.links.new(t_r.outputs["Color"], mr_r.inputs["Value"])
            rough_s = mr_r.outputs["Result"]
        else:
            vr = nt.nodes.new("ShaderNodeValue")
            vr.outputs[0].default_value = 0.5 * (rough_range[0] + rough_range[1])
            rough_s = vr.outputs[0]

        t_d = _box_tex("displacement", non_color=True)
        if t_d is not None:
            height_s = t_d.outputs["Color"]
        else:
            n_fb = nt.nodes.new("ShaderNodeTexNoise")
            n_fb.inputs["Scale"].default_value = 1.2
            n_fb.inputs["Detail"].default_value = 5.0
            nt.links.new(mp.outputs["Vector"], n_fb.inputs["Vector"])
            height_s = n_fb.outputs["Fac"]

        t_n = _box_tex("normal", non_color=True)
        if t_n is not None:
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.inputs["Strength"].default_value = norm_str * (0.45 if style_mode == "stylized_aaa" else 1.0)
            nt.links.new(t_n.outputs["Color"], nm.inputs["Color"])
            norm_s = nm.outputs["Normal"]
        else:
            bn = nt.nodes.new("ShaderNodeBump")
            bn.inputs["Strength"].default_value = 0.35
            bn.inputs["Distance"].default_value = 0.05
            nt.links.new(height_s, bn.inputs["Height"])
            norm_s = bn.outputs["Normal"]

        if turf_bump > 0.001 and style_mode != "stylized_aaa":
            # Tactile organic moss-clump & soil-pebble relief so flat valley ground never looks smooth!
            n_tb = nt.nodes.new("ShaderNodeTexNoise")
            n_tb.inputs["Scale"].default_value = 1.65
            n_tb.inputs["Detail"].default_value = 8.0
            n_tb.inputs["Roughness"].default_value = 0.72
            nt.links.new(geo.outputs["Position"], n_tb.inputs["Vector"])
            b_tb = nt.nodes.new("ShaderNodeBump")
            b_tb.inputs["Strength"].default_value = turf_bump
            b_tb.inputs["Distance"].default_value = 0.06
            nt.links.new(n_tb.outputs["Fac"], b_tb.inputs["Height"])
            nt.links.new(norm_s, b_tb.inputs["Normal"])
            norm_s = b_tb.outputs["Normal"]

        if n_st is not None and style_mode != "stylized_aaa":
            # Dramatic layered rock-strata normal relief visible even on Ring-3 mountain ridges!
            b_st = nt.nodes.new("ShaderNodeBump")
            b_st.inputs["Strength"].default_value = strata_bump
            b_st.inputs["Distance"].default_value = 0.22
            nt.links.new(n_st.outputs["Fac"], b_st.inputs["Height"])
            nt.links.new(norm_s, b_st.inputs["Normal"])
            norm_s = b_st.outputs["Normal"]

        return {"col": col_s, "rough": rough_s, "height": height_s, "norm": norm_s}

    # Resolve all 4 real 2K scanned PBR layers (chunky world-scale detail ~0.09..0.16, cool dark-slate cliffs!)
    layer_pebble = _build_layer(
        ("ganges_river_pebbles", "river_small_rocks"),
        "stone_dark",
        tile_studs=6.0,
        tint=(0.38, 0.40, 0.38),
        rough_range=(0.10, 0.24),  # glossy wet stream pebbles (~0.18 mean!)
        norm_str=1.40,
    )
    layer_moss_earth = _build_layer(
        ("forest_ground_04", "forest_floor", "brown_mud_leaves_01"),
        "concrete_weathered",
        tile_studs=7.4,
        tint=(0.24, 0.36, 0.18),
        rough_range=(0.76, 0.94),
        norm_str=1.35,
        moss_loam_breakup=True,
        turf_bump=0.45,
    )
    layer_cliff = _build_layer(
        ("mossy_rock", "castle_wall_slates", "rock_face_03"),
        "stone_granite",
        tile_studs=9.5,
        tint=(0.24, 0.30, 0.34),  # deep cool weathered dark-slate / charcoal-mossy limestone cliffs
        rough_range=(0.66, 0.88),
        norm_str=1.55,
        strata_bump=0.55,
    )
    layer_crag = _build_layer(
        ("mossy_rock", "castle_wall_slates", "rock_face_03"),
        "stone_granite",
        tile_studs=12.0,
        tint=(0.30, 0.36, 0.42),  # cool dark weathered slate-limestone crag ridges (ZERO brown/sandy dunes!)
        rough_range=(0.68, 0.90),
        norm_str=1.55,
        strata_bump=0.62,
    )

    # Read vertex splat attributes + compute automatic Normal.Z / World-Z geometry fallbacks
    sep_pos = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sep_pos.inputs["Vector"])
    sep_nrm = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Normal"], sep_nrm.inputs["Vector"])

    attr_moist = nt.nodes.new("ShaderNodeAttribute")
    attr_moist.attribute_type = "GEOMETRY"
    attr_moist.attribute_name = "splat_moisture"

    attr_slope = nt.nodes.new("ShaderNodeAttribute")
    attr_slope.attribute_type = "GEOMETRY"
    attr_slope.attribute_name = "splat_slope"

    attr_elev = nt.nodes.new("ShaderNodeAttribute")
    attr_elev.attribute_type = "GEOMETRY"
    attr_elev.attribute_name = "splat_elevation"

    # Moisture channel: vertex splat_moisture OR low world-Z near waterfall pool
    mr_mz = nt.nodes.new("ShaderNodeMapRange")
    mr_mz.clamp = True
    mr_mz.inputs["From Min"].default_value = float(water_z) - 0.6
    mr_mz.inputs["From Max"].default_value = float(water_z) + 2.2
    mr_mz.inputs["To Min"].default_value = 0.94
    mr_mz.inputs["To Max"].default_value = 0.0
    nt.links.new(sep_pos.outputs["Z"], mr_mz.inputs["Value"])

    moist_max = nt.nodes.new("ShaderNodeMath")
    moist_max.operation = "MAXIMUM"
    moist_max.use_clamp = True
    nt.links.new(attr_moist.outputs["Fac"], moist_max.inputs[0])
    nt.links.new(mr_mz.outputs["Result"], moist_max.inputs[1])

    w_wet = nt.nodes.new("ShaderNodeMapRange")
    w_wet.clamp = True
    w_wet.inputs["From Min"].default_value = 0.42
    w_wet.inputs["From Max"].default_value = 0.84
    w_wet.inputs["To Min"].default_value = 0.0
    w_wet.inputs["To Max"].default_value = 1.0
    nt.links.new(moist_max.outputs["Value"], w_wet.inputs["Value"])

    # Steepness channel: vertex splat_slope OR (1.0 - Normal.Z) -> cliffs where Normal.Z < 0.65 (steep > 0.35)
    inv_nz = nt.nodes.new("ShaderNodeMath")
    inv_nz.operation = "SUBTRACT"
    inv_nz.use_clamp = True
    inv_nz.inputs[0].default_value = 1.0
    nt.links.new(sep_nrm.outputs["Z"], inv_nz.inputs[1])

    steep_max = nt.nodes.new("ShaderNodeMath")
    steep_max.operation = "MAXIMUM"
    steep_max.use_clamp = True
    nt.links.new(attr_slope.outputs["Fac"], steep_max.inputs[0])
    nt.links.new(inv_nz.outputs["Value"], steep_max.inputs[1])

    w_cliff = nt.nodes.new("ShaderNodeMapRange")
    w_cliff.clamp = True
    w_cliff.inputs["From Min"].default_value = 0.18
    w_cliff.inputs["From Max"].default_value = 0.36
    w_cliff.inputs["To Min"].default_value = 0.0
    w_cliff.inputs["To Max"].default_value = 1.0
    nt.links.new(steep_max.outputs["Value"], w_cliff.inputs["Value"])

    # Elevation channel: vertex splat_elevation OR high world-Z crags/ridges (suppressed in wet pool areas!)
    mr_ez = nt.nodes.new("ShaderNodeMapRange")
    mr_ez.clamp = True
    mr_ez.inputs["From Min"].default_value = float(ridge_z) * 0.45
    mr_ez.inputs["From Max"].default_value = float(ridge_z) * 1.15
    mr_ez.inputs["To Min"].default_value = 0.0
    mr_ez.inputs["To Max"].default_value = 1.0
    nt.links.new(sep_pos.outputs["Z"], mr_ez.inputs["Value"])

    elev_max = nt.nodes.new("ShaderNodeMath")
    elev_max.operation = "MAXIMUM"
    elev_max.use_clamp = True
    nt.links.new(attr_elev.outputs["Fac"], elev_max.inputs[0])
    nt.links.new(mr_ez.outputs["Result"], elev_max.inputs[1])

    inv_w_wet = nt.nodes.new("ShaderNodeMath")
    inv_w_wet.operation = "SUBTRACT"
    inv_w_wet.use_clamp = True
    inv_w_wet.inputs[0].default_value = 1.0
    nt.links.new(w_wet.outputs["Result"], inv_w_wet.inputs[1])

    mr_crag = nt.nodes.new("ShaderNodeMapRange")
    mr_crag.clamp = True
    mr_crag.inputs["From Min"].default_value = 0.56
    mr_crag.inputs["From Max"].default_value = 0.88
    mr_crag.inputs["To Min"].default_value = 0.0
    mr_crag.inputs["To Max"].default_value = 1.0
    nt.links.new(elev_max.outputs["Value"], mr_crag.inputs["Value"])

    w_crag = nt.nodes.new("ShaderNodeMath")
    w_crag.operation = "MULTIPLY"
    w_crag.use_clamp = True
    nt.links.new(mr_crag.outputs["Result"], w_crag.inputs[0])
    nt.links.new(inv_w_wet.outputs["Value"], w_crag.inputs[1])

    # Sharp Height-Contrast Layer Blending: rocks & pebbles poke crisply through moss & earth!
    def _height_blend_mask(w_b_sock, h_a_sock, h_b_sock, contrast: float = 0.14):
        # score = w_b * (1 + 0.85 * h_b) - (1 - w_b) * (1 + 0.85 * h_a)
        m_ha = nt.nodes.new("ShaderNodeMath")
        m_ha.operation = "MULTIPLY_ADD"
        m_ha.inputs[1].default_value = 0.85
        m_ha.inputs[2].default_value = 1.0
        nt.links.new(h_a_sock, m_ha.inputs[0])

        m_hb = nt.nodes.new("ShaderNodeMath")
        m_hb.operation = "MULTIPLY_ADD"
        m_hb.inputs[1].default_value = 0.85
        m_hb.inputs[2].default_value = 1.0
        nt.links.new(h_b_sock, m_hb.inputs[0])

        inv_wb = nt.nodes.new("ShaderNodeMath")
        inv_wb.operation = "SUBTRACT"
        inv_wb.use_clamp = True
        inv_wb.inputs[0].default_value = 1.0
        nt.links.new(w_b_sock, inv_wb.inputs[1])

        term_b = nt.nodes.new("ShaderNodeMath")
        term_b.operation = "MULTIPLY"
        nt.links.new(w_b_sock, term_b.inputs[0])
        nt.links.new(m_hb.outputs["Value"], term_b.inputs[1])

        term_a = nt.nodes.new("ShaderNodeMath")
        term_a.operation = "MULTIPLY"
        nt.links.new(inv_wb.outputs["Value"], term_a.inputs[0])
        nt.links.new(m_ha.outputs["Value"], term_a.inputs[1])

        diff = nt.nodes.new("ShaderNodeMath")
        diff.operation = "SUBTRACT"
        nt.links.new(term_b.outputs["Value"], diff.inputs[0])
        nt.links.new(term_a.outputs["Value"], diff.inputs[1])

        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.inputs["From Min"].default_value = -float(contrast)
        mr.inputs["From Max"].default_value = float(contrast)
        mr.inputs["To Min"].default_value = 0.0
        mr.inputs["To Max"].default_value = 1.0
        nt.links.new(diff.outputs["Value"], mr.inputs["Value"])
        return mr.outputs["Result"]

    def _mix_layers(la: dict, lb: dict, weight_b_sock, contrast: float = 0.14) -> tuple[dict, Any]:
        hm = _height_blend_mask(weight_b_sock, la["height"], lb["height"], contrast=contrast)

        mc = nt.nodes.new("ShaderNodeMix")
        mc.data_type = "RGBA"
        nt.links.new(hm, mc.inputs["Factor"])
        nt.links.new(la["col"], mc.inputs[6])
        nt.links.new(lb["col"], mc.inputs[7])

        mr = nt.nodes.new("ShaderNodeMix")
        mr.data_type = "FLOAT"
        nt.links.new(hm, mr.inputs["Factor"])
        nt.links.new(la["rough"], mr.inputs["A"])
        nt.links.new(lb["rough"], mr.inputs["B"])

        mh = nt.nodes.new("ShaderNodeMix")
        mh.data_type = "FLOAT"
        nt.links.new(hm, mh.inputs["Factor"])
        nt.links.new(la["height"], mh.inputs["A"])
        nt.links.new(lb["height"], mh.inputs["B"])

        mn = nt.nodes.new("ShaderNodeMix")
        mn.data_type = "VECTOR"
        nt.links.new(hm, mn.inputs["Factor"])
        nt.links.new(la["norm"], mn.inputs[4])
        nt.links.new(lb["norm"], mn.inputs[5])

        return {"col": mc.outputs[2], "rough": mr.outputs["Result"], "height": mh.outputs["Result"], "norm": mn.outputs[1]}, hm

    # Stage 1: Lush Mossy Courtyard Earth + Wet Stream Pebbles (near waterfall pool/stream!)
    stage1, wet_hm = _mix_layers(layer_moss_earth, layer_pebble, w_wet.outputs["Result"], contrast=0.12)
    # Stage 2: + Weathered Gothic Cliff Limestone on steep cliff escarpments (Normal.Z < 0.65)
    stage2, _cliff_hm = _mix_layers(stage1, layer_cliff, w_cliff.outputs["Result"], contrast=0.14)
    # Stage 3: + Sunlit Dry Crag Stone on upper peaks & ridges
    stage3, _crag_hm = _mix_layers(stage2, layer_crag, w_crag.outputs["Value"], contrast=0.16)

    # Dual-scale macro color breakup across the valley + subtle Cycles AO darkening in rock crevices
    n_mac = nt.nodes.new("ShaderNodeTexNoise")
    n_mac.inputs["Scale"].default_value = 0.045
    n_mac.inputs["Detail"].default_value = 5.0
    n_mac.inputs["Roughness"].default_value = 0.60
    nt.links.new(geo.outputs["Position"], n_mac.inputs["Vector"])

    ramp_mac = nt.nodes.new("ShaderNodeValToRGB")
    ramp_mac.color_ramp.elements[0].position = 0.25
    ramp_mac.color_ramp.elements[0].color = (0.68, 0.72, 0.66, 1.0)
    ramp_mac.color_ramp.elements[1].position = 0.76
    ramp_mac.color_ramp.elements[1].color = (1.14, 1.12, 1.04, 1.0)
    nt.links.new(n_mac.outputs["Fac"], ramp_mac.inputs["Fac"])

    mix_mac = nt.nodes.new("ShaderNodeMix")
    mix_mac.data_type = "RGBA"
    mix_mac.blend_type = "MULTIPLY"
    mix_mac.inputs["Factor"].default_value = 0.34 if style_mode != "stylized_aaa" else 0.18
    nt.links.new(stage3["col"], mix_mac.inputs[6])
    nt.links.new(ramp_mac.outputs["Color"], mix_mac.inputs[7])

    ao_t = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao_t.samples = 4
    ao_t.inputs["Distance"].default_value = 2.4
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.42
    nt.links.new(mix_mac.outputs[2], mix_ao.inputs[6])
    nt.links.new(ao_t.outputs["AO"], mix_ao.inputs[7])

    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])
    nt.links.new(stage3["rough"], bsdf.inputs["Roughness"])
    nt.links.new(stage3["norm"], bsdf.inputs["Normal"])

    # Glossy wet water-film sheen exclusively over wet stream pebbles near waterfall pool!
    if "Coat Weight" in bsdf.inputs and style_mode != "stylized_aaa":
        mul_coat = nt.nodes.new("ShaderNodeMath")
        mul_coat.operation = "MULTIPLY"
        mul_coat.use_clamp = True
        mul_coat.inputs[1].default_value = 0.42
        nt.links.new(wet_hm, mul_coat.inputs[0])
        nt.links.new(mul_coat.outputs["Value"], bsdf.inputs["Coat Weight"])
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.04
    if "Coat Normal" in bsdf.inputs:
        nt.links.new(stage3["norm"], bsdf.inputs["Coat Normal"])

    # Micro-displacement relief in cinema_blender mode
    if style_mode == "cinema_blender":
        disp = nt.nodes.new("ShaderNodeDisplacement")
        disp.inputs["Midlevel"].default_value = 0.5
        disp.inputs["Scale"].default_value = 0.055
        nt.links.new(stage3["height"], disp.inputs["Height"])
        nt.links.new(disp.outputs["Displacement"], out_node.inputs["Displacement"])

    return mat


def build_decal_material(
    decal_path: str,
    kind: str = "grime_streak",
    opacity: float = 0.78,
    mat_name: str | None = None,
):
    """Build Cycles alpha-blended PBR surface decal material (`grime_streak`, `moss_patch`,
    `hazard_stripe`, `rust_stain`, `poster_sheet`) wired cleanly with image Alpha so projected decals
    blend seamlessly onto masonry/floors with zero dark box borders."""
    import bpy

    k = str(kind or "grime_streak").strip().lower()
    op = max(0.05, min(1.0, float(opacity)))
    mname = mat_name or f"v4_decal_tex_{k}_{int(round(op * 100))}_{abs(hash(os.path.abspath(decal_path))) % 99991}"
    if mname in bpy.data.materials:
        return bpy.data.materials[mname]

    mat = bpy.data.materials.new(mname)
    mat.use_nodes = True
    if hasattr(mat, "blend_method"):
        try:
            mat.blend_method = "BLEND"
        except Exception:
            pass
    if hasattr(mat, "shadow_method"):
        try:
            mat.shadow_method = "NONE"
        except Exception:
            pass

    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    tn = nt.nodes.new("ShaderNodeTexImage")
    im = bpy.data.images.load(decal_path, check_existing=True)
    try:
        im.colorspace_settings.name = "sRGB"
    except Exception:
        pass
    tn.image = im
    tn.extension = "CLIP"

    nt.links.new(tn.outputs["Color"], bsdf.inputs["Base Color"])

    mul_a = nt.nodes.new("ShaderNodeMath")
    mul_a.operation = "MULTIPLY"
    mul_a.use_clamp = True
    mul_a.inputs[1].default_value = op
    nt.links.new(tn.outputs["Alpha"], mul_a.inputs[0])
    nt.links.new(mul_a.outputs["Value"], bsdf.inputs["Alpha"])

    # Kind-calibrated physically accurate roughness & delicate tactile micro-bump
    rough_map = {
        "grime_streak": 0.84,
        "moss_patch": 0.90,
        "hazard_stripe": 0.46,
        "rust_stain": 0.86,
        "poster_sheet": 0.76,
    }
    bsdf.inputs["Roughness"].default_value = rough_map.get(k, 0.80)
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.25 if k in ("moss_patch", "poster_sheet", "grime_streak") else 0.42

    bump_str = {"moss_patch": 0.18, "rust_stain": 0.10, "poster_sheet": 0.04}.get(k, 0.0)
    if bump_str > 0.001:
        b = nt.nodes.new("ShaderNodeBump")
        b.inputs["Strength"].default_value = bump_str
        b.inputs["Distance"].default_value = 0.012
        nt.links.new(tn.outputs["Color"], b.inputs["Height"])
        nt.links.new(b.outputs["Normal"], bsdf.inputs["Normal"])

    return mat


def build_stained_glass_rose_material(
    image_path: str | None = None,
    mat_name: str = "v4_stained_glass_rose",
    strength: float = 2.2,
    style_mode: str = "cinema_blender",
):
    """Build jewel-toned translucent + emissive Gothic Rose Stained-Glass Window shader:
    dark leaded tracery stays crisp & non-emissive while ruby/amber/sapphire/emerald panes glow
    vividly (`strength=2.2`, AgX-calibrated) AND cast colored stained-glass shadow transmission!"""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")

    if image_path and os.path.isfile(str(image_path)):
        tn = nt.nodes.new("ShaderNodeTexImage")
        im = bpy.data.images.load(str(image_path), check_existing=True)
        try:
            im.colorspace_settings.name = "sRGB"
        except Exception:
            pass
        tn.image = im
        col_sock = tn.outputs["Color"]
    else:
        # Procedural radial rose fallback when called without a pre-generated PNG path
        tc = nt.nodes.new("ShaderNodeTexCoord")
        grad = nt.nodes.new("ShaderNodeTexGradient")
        grad.gradient_type = "SPHERICAL"
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.inputs["Location"].default_value = (-1.0, -1.0, 0.0)
        mp.inputs["Scale"].default_value = (2.0, 2.0, 1.0)
        nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
        nt.links.new(mp.outputs["Vector"], grad.inputs["Vector"])
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.0
        ramp.color_ramp.elements[0].color = (0.04, 0.12, 0.56, 1.0)
        ramp.color_ramp.elements[1].position = 1.0
        ramp.color_ramp.elements[1].color = (1.0, 0.72, 0.14, 1.0)
        e_mid = ramp.color_ramp.elements.new(0.45)
        e_mid.color = (0.86, 0.10, 0.14, 1.0)
        nt.links.new(grad.outputs["Fac"], ramp.inputs["Fac"])
        col_sock = ramp.outputs["Color"]

    # Luminance mask so dark leaded cames emit 0.0 and stay crisp dark iron while glass panes glow!
    bw = nt.nodes.new("ShaderNodeRGBToBW")
    nt.links.new(col_sock, bw.inputs["Color"])

    mr_glass = nt.nodes.new("ShaderNodeMapRange")
    mr_glass.clamp = True
    mr_glass.inputs["From Min"].default_value = 0.04
    mr_glass.inputs["From Max"].default_value = 0.18
    mr_glass.inputs["To Min"].default_value = 0.0
    mr_glass.inputs["To Max"].default_value = 1.0
    nt.links.new(bw.outputs["Val"], mr_glass.inputs["Value"])

    mul_em = nt.nodes.new("ShaderNodeMath")
    mul_em.operation = "MULTIPLY"
    mul_em.inputs[1].default_value = float(strength) * (0.90 if style_mode == "stylized_aaa" else 1.0)
    nt.links.new(mr_glass.outputs["Result"], mul_em.inputs[0])

    # Glossy leaded glass Principled BSDF + warm jewel emission
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(col_sock, bsdf.inputs["Base Color"])

    mix_r = nt.nodes.new("ShaderNodeMix")
    mix_r.data_type = "FLOAT"
    mix_r.inputs["A"].default_value = 0.55  # matte dark lead came
    mix_r.inputs["B"].default_value = 0.08  # glossy blown stained glass
    nt.links.new(mr_glass.outputs["Result"], mix_r.inputs["Factor"])
    nt.links.new(mix_r.outputs["Result"], bsdf.inputs["Roughness"])

    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.45
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.04
    if "Emission Color" in bsdf.inputs:
        nt.links.new(col_sock, bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        nt.links.new(mul_em.outputs["Value"], bsdf.inputs["Emission Strength"])

    # Backlit translucent stained-glass radiance mixed cleanly onto glass panes
    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(col_sock, transl.inputs["Color"])

    mul_tl = nt.nodes.new("ShaderNodeMath")
    mul_tl.operation = "MULTIPLY"
    mul_tl.use_clamp = True
    mul_tl.inputs[1].default_value = 0.34
    nt.links.new(mr_glass.outputs["Result"], mul_tl.inputs[0])

    mix_vis = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(mul_tl.outputs["Value"], mix_vis.inputs["Fac"])
    nt.links.new(bsdf.outputs["BSDF"], mix_vis.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_vis.inputs[2])

    # Tinted stained-glass shadow ray pass-through so sunbeams cast jewel-toned light onto the Orrery!
    lp = nt.nodes.new("ShaderNodeLightPath")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix_shcol = nt.nodes.new("ShaderNodeMix")
    mix_shcol.data_type = "RGBA"
    mix_shcol.inputs[6].default_value = (0.04, 0.04, 0.04, 1.0)
    nt.links.new(mr_glass.outputs["Result"], mix_shcol.inputs["Factor"])
    nt.links.new(col_sock, mix_shcol.inputs[7])
    nt.links.new(mix_shcol.outputs[2], transp.inputs["Color"])

    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Shadow Ray"], mix_sh.inputs["Fac"])
    nt.links.new(mix_vis.outputs["Shader"], mix_sh.inputs[1])
    nt.links.new(transp.outputs["BSDF"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_aqueduct_pool_water_material(
    mat_name: str = "v4_aqueduct_pool_water",
    style_mode: str = "cinema_blender",
    pool_center: tuple[float, float] = (18.0, -15.0),
    splash_pos: tuple[float, float] | None = (23.8, -14.0),
):
    """Build emerald-teal Gothic reflecting pool & aqueduct channel water shader with gentle concentric
    waterfall ripples radiating from `splash_pos` + fine breeze ripples linked cleanly to BOTH
    `Normal` & `Coat Normal` (zero flat-grey mirror artifacts!)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    geo = nt.nodes.new("ShaderNodeNewGeometry")
    cx, cy = float(pool_center[0]), float(pool_center[1])
    sx, sy = (float(splash_pos[0]), float(splash_pos[1])) if splash_pos else (cx, cy)

    # Radial distance from pool center for shallow-jade rim -> deep emerald-teal center gradient
    v_pc = nt.nodes.new("ShaderNodeVectorMath")
    v_pc.operation = "SUBTRACT"
    v_pc.inputs[1].default_value = (cx, cy, 0.0)
    nt.links.new(geo.outputs["Position"], v_pc.inputs[0])

    sep_pc = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(v_pc.outputs["Vector"], sep_pc.inputs["Vector"])
    comb_pc = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(sep_pc.outputs["X"], comb_pc.inputs["X"])
    nt.links.new(sep_pc.outputs["Y"], comb_pc.inputs["Y"])

    len_pc = nt.nodes.new("ShaderNodeVectorMath")
    len_pc.operation = "LENGTH"
    nt.links.new(comb_pc.outputs["Vector"], len_pc.inputs[0])

    mr_rad = nt.nodes.new("ShaderNodeMapRange")
    mr_rad.clamp = True
    mr_rad.inputs["From Min"].default_value = 0.0
    mr_rad.inputs["From Max"].default_value = 12.0
    mr_rad.inputs["To Min"].default_value = 0.0
    mr_rad.inputs["To Max"].default_value = 1.0
    nt.links.new(len_pc.outputs["Value"], mr_rad.inputs["Value"])

    # Concentric waterfall splash coordinates & attenuation around `splash_pos`
    v_sp = nt.nodes.new("ShaderNodeVectorMath")
    v_sp.operation = "SUBTRACT"
    v_sp.inputs[1].default_value = (sx, sy, 0.0)
    nt.links.new(geo.outputs["Position"], v_sp.inputs[0])

    sep_sp = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(v_sp.outputs["Vector"], sep_sp.inputs["Vector"])
    comb_sp = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(sep_sp.outputs["X"], comb_sp.inputs["X"])
    nt.links.new(sep_sp.outputs["Y"], comb_sp.inputs["Y"])

    len_sp = nt.nodes.new("ShaderNodeVectorMath")
    len_sp.operation = "LENGTH"
    nt.links.new(comb_sp.outputs["Vector"], len_sp.inputs[0])

    # Delicate aerated aqua-white foam ring immediately around waterfall splash zone (dist < 3.6 studs)
    mr_foam_d = nt.nodes.new("ShaderNodeMapRange")
    mr_foam_d.clamp = True
    mr_foam_d.inputs["From Min"].default_value = 0.4
    mr_foam_d.inputs["From Max"].default_value = 3.8
    mr_foam_d.inputs["To Min"].default_value = 0.82
    mr_foam_d.inputs["To Max"].default_value = 0.0
    nt.links.new(len_sp.outputs["Value"], mr_foam_d.inputs["Value"])

    n_fm = nt.nodes.new("ShaderNodeTexNoise")
    n_fm.inputs["Scale"].default_value = 1.4
    n_fm.inputs["Detail"].default_value = 6.0
    n_fm.inputs["Roughness"].default_value = 0.65
    nt.links.new(geo.outputs["Position"], n_fm.inputs["Vector"])

    mr_fmn = nt.nodes.new("ShaderNodeMapRange")
    mr_fmn.clamp = True
    mr_fmn.inputs["From Min"].default_value = 0.42
    mr_fmn.inputs["From Max"].default_value = 0.68
    mr_fmn.inputs["To Min"].default_value = 0.0
    mr_fmn.inputs["To Max"].default_value = 1.0
    nt.links.new(n_fm.outputs["Fac"], mr_fmn.inputs["Value"])

    foam_fac = nt.nodes.new("ShaderNodeMath")
    foam_fac.operation = "MULTIPLY"
    foam_fac.use_clamp = True
    nt.links.new(mr_foam_d.outputs["Result"], foam_fac.inputs[0])
    nt.links.new(mr_fmn.outputs["Result"], foam_fac.inputs[1])

    ramp_p = nt.nodes.new("ShaderNodeValToRGB")
    ramp_p.color_ramp.interpolation = "EASE"
    ramp_p.color_ramp.elements[0].position = 0.0
    ramp_p.color_ramp.elements[0].color = (0.006, 0.095, 0.125, 1.0)  # deep emerald-sapphire center
    ramp_p.color_ramp.elements[1].position = 1.0
    ramp_p.color_ramp.elements[1].color = (0.018, 0.215, 0.185, 1.0)  # sunlit shallow jade-teal rim
    e_mid = ramp_p.color_ramp.elements.new(0.55)
    e_mid.color = (0.010, 0.145, 0.155, 1.0)
    nt.links.new(mr_rad.outputs["Result"], ramp_p.inputs["Fac"])

    mix_col = nt.nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.inputs[7].default_value = (0.88, 0.96, 0.97, 1.0)
    nt.links.new(foam_fac.outputs["Value"], mix_col.inputs["Factor"])
    nt.links.new(ramp_p.outputs["Color"], mix_col.inputs[6])
    nt.links.new(mix_col.outputs[2], bsdf.inputs["Base Color"])

    base_r = 0.035 if style_mode != "stylized_aaa" else 0.075
    mix_r = nt.nodes.new("ShaderNodeMix")
    mix_r.data_type = "FLOAT"
    mix_r.inputs["A"].default_value = base_r
    mix_r.inputs["B"].default_value = 0.45
    nt.links.new(foam_fac.outputs["Value"], mix_r.inputs["Factor"])
    nt.links.new(mix_r.outputs["Result"], bsdf.inputs["Roughness"])

    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = 1.26
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.46
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.14
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.02

    # Gentle concentric waterfall ripples around splash_pos attenuated smoothly with distance!
    w_ring = nt.nodes.new("ShaderNodeTexWave")
    w_ring.wave_type = "RINGS"
    w_ring.rings_direction = "SPHERICAL"
    w_ring.wave_profile = "SIN"
    w_ring.inputs["Scale"].default_value = 0.62
    w_ring.inputs["Distortion"].default_value = 0.85
    w_ring.inputs["Detail"].default_value = 3.0
    nt.links.new(comb_sp.outputs["Vector"], w_ring.inputs["Vector"])

    mr_att = nt.nodes.new("ShaderNodeMapRange")
    mr_att.clamp = True
    mr_att.inputs["From Min"].default_value = 0.5
    mr_att.inputs["From Max"].default_value = 14.0
    mr_att.inputs["To Min"].default_value = 0.34 if style_mode != "stylized_aaa" else 0.18
    mr_att.inputs["To Max"].default_value = 0.05
    nt.links.new(len_sp.outputs["Value"], mr_att.inputs["Value"])

    b_ring = nt.nodes.new("ShaderNodeBump")
    b_ring.inputs["Distance"].default_value = 0.055
    nt.links.new(mr_att.outputs["Result"], b_ring.inputs["Strength"])
    nt.links.new(w_ring.outputs["Fac"], b_ring.inputs["Height"])

    # Fine courtyard breeze micro-ripples layered cleanly over the concentric rings
    n_rip = nt.nodes.new("ShaderNodeTexNoise")
    n_rip.inputs["Scale"].default_value = 1.15
    n_rip.inputs["Detail"].default_value = 5.0
    n_rip.inputs["Roughness"].default_value = 0.55
    nt.links.new(geo.outputs["Position"], n_rip.inputs["Vector"])

    b_rip = nt.nodes.new("ShaderNodeBump")
    b_rip.inputs["Strength"].default_value = 0.14 if style_mode != "stylized_aaa" else 0.08
    b_rip.inputs["Distance"].default_value = 0.020
    nt.links.new(n_rip.outputs["Fac"], b_rip.inputs["Height"])
    nt.links.new(b_ring.outputs["Normal"], b_rip.inputs["Normal"])

    # Link final multi-scale ripple normal to BOTH Normal AND Coat Normal!
    nt.links.new(b_rip.outputs["Normal"], bsdf.inputs["Normal"])
    if "Coat Normal" in bsdf.inputs:
        nt.links.new(b_rip.outputs["Normal"], bsdf.inputs["Coat Normal"])
    return mat


def build_waterfall_foam_material(
    mat_name: str = "v4_waterfall_foam_water",
    style_mode: str = "cinema_blender",
):
    """Build translucent streaky rushing white-aqua cascading waterfall curtain & splash mist shader
    (uses vertical flow UVs from `terrain_sculpt.build_cascading_waterfall`, never casts opaque dark slabs)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    if hasattr(mat, "blend_method"):
        try:
            mat.blend_method = "BLEND"
        except Exception:
            pass
    if hasattr(mat, "shadow_method"):
        try:
            mat.shadow_method = "NONE"
        except Exception:
            pass

    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")

    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep_uv = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["UV"], sep_uv.inputs["Vector"])

    # Vertically stretched rushing water streaks in UV space (fast downward flow filaments!)
    mp_str = nt.nodes.new("ShaderNodeMapping")
    mp_str.inputs["Scale"].default_value = (13.0, 1.6, 1.0)
    nt.links.new(tc.outputs["UV"], mp_str.inputs["Vector"])

    n_str = nt.nodes.new("ShaderNodeTexNoise")
    n_str.inputs["Scale"].default_value = 2.6
    n_str.inputs["Detail"].default_value = 7.0
    n_str.inputs["Roughness"].default_value = 0.68
    if "Distortion" in n_str.inputs:
        n_str.inputs["Distortion"].default_value = 0.45
    nt.links.new(mp_str.outputs["Vector"], n_str.inputs["Vector"])

    n_mist = nt.nodes.new("ShaderNodeTexNoise")
    n_mist.inputs["Scale"].default_value = 8.5
    n_mist.inputs["Detail"].default_value = 6.0
    n_mist.inputs["Roughness"].default_value = 0.65
    nt.links.new(tc.outputs["UV"], n_mist.inputs["Vector"])

    mix_foam = nt.nodes.new("ShaderNodeMix")
    mix_foam.data_type = "FLOAT"
    mix_foam.inputs["Factor"].default_value = 0.30
    nt.links.new(n_str.outputs["Fac"], mix_foam.inputs["A"])
    nt.links.new(n_mist.outputs["Fac"], mix_foam.inputs["B"])

    # Soft horizontal edge feathering so waterfall veil edges dissolve into mist cleanly
    sub_u = nt.nodes.new("ShaderNodeMath")
    sub_u.operation = "SUBTRACT"
    sub_u.inputs[1].default_value = 0.5
    nt.links.new(sep_uv.outputs["X"], sub_u.inputs[0])
    abs_u = nt.nodes.new("ShaderNodeMath")
    abs_u.operation = "ABSOLUTE"
    nt.links.new(sub_u.outputs["Value"], abs_u.inputs[0])
    edge_u = nt.nodes.new("ShaderNodeMapRange")
    edge_u.clamp = True
    edge_u.inputs["From Min"].default_value = 0.36
    edge_u.inputs["From Max"].default_value = 0.50
    edge_u.inputs["To Min"].default_value = 1.0
    edge_u.inputs["To Max"].default_value = 0.0
    nt.links.new(abs_u.outputs["Value"], edge_u.inputs["Value"])

    # Extra foaming turbulence near top lip & bottom splash impact
    ramp_col = nt.nodes.new("ShaderNodeValToRGB")
    ramp_col.color_ramp.interpolation = "EASE"
    ramp_col.color_ramp.elements[0].position = 0.28
    ramp_col.color_ramp.elements[0].color = (0.34, 0.72, 0.76, 1.0)  # rushing translucent aqua water
    ramp_col.color_ramp.elements[1].position = 0.66
    ramp_col.color_ramp.elements[1].color = (0.94, 0.98, 1.0, 1.0)  # aerated sparkling white foam
    nt.links.new(mix_foam.outputs["Result"], ramp_col.inputs["Fac"])

    mr_a = nt.nodes.new("ShaderNodeMapRange")
    mr_a.clamp = True
    mr_a.inputs["From Min"].default_value = 0.24
    mr_a.inputs["From Max"].default_value = 0.72
    mr_a.inputs["To Min"].default_value = 0.34
    mr_a.inputs["To Max"].default_value = 0.92
    nt.links.new(mix_foam.outputs["Result"], mr_a.inputs["Value"])

    alpha_fin = nt.nodes.new("ShaderNodeMath")
    alpha_fin.operation = "MULTIPLY"
    alpha_fin.use_clamp = True
    nt.links.new(mr_a.outputs["Result"], alpha_fin.inputs[0])
    nt.links.new(edge_u.outputs["Result"], alpha_fin.inputs[1])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(ramp_col.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.16 if style_mode != "stylized_aaa" else 0.24
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = 1.333
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.25
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.06
    # Subtle sunlit mist forward-scatter glow on brightest foam crests (never clipped!)
    if "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (0.90, 0.96, 1.0, 1.0)
        mr_gl = nt.nodes.new("ShaderNodeMapRange")
        mr_gl.clamp = True
        mr_gl.inputs["From Min"].default_value = 0.56
        mr_gl.inputs["From Max"].default_value = 0.85
        mr_gl.inputs["To Min"].default_value = 0.0
        mr_gl.inputs["To Max"].default_value = 0.28
        nt.links.new(mix_foam.outputs["Result"], mr_gl.inputs["Value"])
        nt.links.new(mr_gl.outputs["Result"], bsdf.inputs["Emission Strength"])

    b_wf = nt.nodes.new("ShaderNodeBump")
    b_wf.inputs["Strength"].default_value = 0.26
    b_wf.inputs["Distance"].default_value = 0.04
    nt.links.new(mix_foam.outputs["Result"], b_wf.inputs["Height"])
    nt.links.new(b_wf.outputs["Normal"], bsdf.inputs["Normal"])
    if "Coat Normal" in bsdf.inputs:
        nt.links.new(b_wf.outputs["Normal"], bsdf.inputs["Coat Normal"])

    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (0.92, 0.98, 0.99, 1.0)

    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(alpha_fin.outputs["Value"], mix_sh.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[2])

    # Shadow rays pass lightly through the waterfall so the pool beneath stays bright & reflective!
    lp = nt.nodes.new("ShaderNodeLightPath")
    mix_sd = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Shadow Ray"], mix_sd.inputs["Fac"])
    nt.links.new(mix_sh.outputs["Shader"], mix_sd.inputs[1])
    nt.links.new(transp.outputs["BSDF"], mix_sd.inputs[2])
    nt.links.new(mix_sd.outputs["Shader"], out.inputs["Surface"])
    return mat
