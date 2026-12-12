"""terrain_sculpt.py -- Deterministic Volcanic Exoplanet Terrain, Magma Rift, Grotto Arch & Planetary Sky (World v4).

Built for `Erebus-9: Obsidian Rift Colony` and reusable across any alien/volcanic World v4 scene.
Coordinates use Parallax World v4 Blender convention:
  - X right (East), Y depth (North), Z up
  - 1 Blender unit = 1 Roblox stud = 0.28 m

Pure-Python heightfield & query helpers (`sample_height`, `sample_normal`, `sample_slope_deg`,
`sample_rift_info`, `default_erebus9_config`, `merge_terrain_config`, `is_point_on_pad`,
`get_pad_by_name`) have ZERO `bpy`/`bmesh` dependencies and are importable/testable outside Blender.

Blender-native builders:
  - `build_planetary_terrain(name, config, mats, collection) -> dict`
      * Smooth-shaded chunked obsidian basalt terrain (`<= 18,500` tris per chunk, `v4_support_role="terrain"`)
      * Recessed glowing geothermal magma rift floor (`MagmaRiftFloor`, excluded from solid support)
      * Embedded columnar basalt rock outcrops (`BasaltOutcrops`, sunk cleanly below surface)
      * Walkable sculpted basalt rock-arch cavern (`CrystalGrottoArch`, opening >= 12 studs wide x 12.5 high)
      * Ring-3 360-degree distant jagged volcanic caldera mountain ring (`CalderaMountains`)
  - `build_planetary_sky_backdrop(name, config, collection) -> list[bpy.types.Object]`
      * Colossal Ringed Gas Giant (turbulent turquoise-slate-indigo bands + eclipsed terminator + sunlit crescent)
      * Tilted concentric beveled planetary ring system (~24 deg) with radial striations & Cassini division gap
      * Secondary cratered pale-silver crescent moon + distant starfield pinpoints
      * All sky objects set `visible_shadow = False` and `obj["v4_sky_backdrop"] = True`
"""

from __future__ import annotations

import copy
import math
from typing import Any, Callable


# ---------------------------------------------------------------------------
# Default Erebus-9: Obsidian Rift Colony Configuration Schema
# ---------------------------------------------------------------------------

MAX_TERRAIN_CHUNK_TRIS = 18500

DEFAULT_EREBUS9_CONFIG: dict[str, Any] = {
    "seed": 9042,
    "basin": {
        "radius": 52.0,              # playable caldera floor radius (studs)
        "cliff_outer_radius": 110.0, # basalt cliff rim outer radius
        "basin_base_z": 0.45,        # mean caldera floor height inside basin
        "basin_amp": 1.35,           # gentle rolling relief inside basin (Z ~ 0.0..2.2)
        "cliff_height": 28.0,        # basalt rim wall rise around r > 52
        "mountain_inner_r": 120.0,   # Ring-3 caldera peaks inner radius
        "mountain_outer_r": 325.0,   # Ring-3 caldera peaks outer radius
        "mountain_peak_z": 66.0,     # stratified distant volcanic ridge max elevation (frames sky cleanly)
        "sky_notch_azimuth_deg": -26.0,     # primary NNW caldera pass framing Ringed Gas Giant in 01_panorama
        "sky_notch_width_deg": 42.0,
        "sky_notch_depth": 0.58,
        "sky_notch2_azimuth_deg": 18.0,     # secondary NNE pass framing Bio-Dome vista
        "sky_notch2_width_deg": 32.0,
        "sky_notch2_depth": 0.44,
    },
    "grid": {
        "half_extent": 112.0,        # terrain mesh spans [-112, +112] in X and Y
        "cells": 168,                # 168x168 quads -> 1.33 stud spacing, split into 3x3 chunks (6,272 tris/chunk)
        "max_chunk_tris": 18000,     # hard split threshold (always <= 18,500 tris)
    },
    # Flat leveled building pads: EVERY pad is dead-flat at exact `z` across [cx-rx, cx+rx] x [cy-ry, cy+ry]
    # Sized for Erebus-9 enterable buildings: BioDome (r~15.5), Cantina (24x20, docked via SkyTunnel at z=1.6),
    # RoverBay (28x24, East door opens onto MagmaBridge at y=-16), CrystalGrotto (East of rift), CentralPlaza.
    "pads": [
        {
            "name": "central_plaza",
            "cx": -25.0,
            "cy": -7.0,
            "rx": 6.5,
            "ry": 5.5,
            "z": 1.1,
            "blend": 6.0,
            "shape": "box",
        },
        {
            "name": "biodome",
            "cx": 1.0,
            "cy": 19.0,
            "rx": 16.5,
            "ry": 16.5,
            "z": 1.6,
            "blend": 7.0,
            "shape": "box",
        },
        {
            "name": "cantina",
            "cx": -36.0,
            "cy": 19.0,
            "rx": 13.0,
            "ry": 11.0,
            "z": 1.6,
            "blend": 7.0,
            "shape": "box",
        },
        {
            "name": "rover_bay",
            "cx": 0.0,
            "cy": -19.0,
            "rx": 15.0,
            "ry": 13.0,
            "z": 0.8,
            "blend": 6.5,
            "shape": "box",
        },
        {
            "name": "crystal_grotto",
            "cx": 47.0,
            "cy": -16.0,
            "rx": 10.5,
            "ry": 10.5,
            "z": 0.8,
            "blend": 5.5,
            "shape": "box",
        },
    ],
    # Walkable carved R6/R15 pathways (all longitudinal slopes <= 3 deg, transverse blend <= 16 deg)
    "paths": [
        {"name": "plaza_to_biodome", "p0": [-25.0, -7.0], "p1": [1.0, 19.0], "width": 5.8, "z0": 1.1, "z1": 1.6},
        {"name": "plaza_to_cantina", "p0": [-25.0, -7.0], "p1": [-36.0, 19.0], "width": 5.4, "z0": 1.1, "z1": 1.6},
        {"name": "plaza_to_rover", "p0": [-25.0, -7.0], "p1": [0.0, -19.0], "width": 5.8, "z0": 1.1, "z1": 0.8},
        {"name": "biodome_to_rover", "p0": [1.0, 19.0], "p1": [0.0, -19.0], "width": 5.6, "z0": 1.6, "z1": 0.8},
        {"name": "cantina_to_biodome_tunnel", "p0": [-24.0, 19.0], "p1": [-14.5, 19.0], "width": 5.0, "z0": 1.6, "z1": 1.6},
        {"name": "rover_to_west_bridge", "p0": [12.0, -16.0], "p1": [19.0, -16.0], "width": 7.6, "z0": 0.8, "z1": 0.8},
        {"name": "east_bridge_to_grotto", "p0": [36.0, -16.0], "p1": [47.0, -16.0], "width": 7.6, "z0": 0.8, "z1": 0.8},
    ],
    # Recessed glowing geothermal magma rift canyon spanned by a catwalk bridge at Y = -16.0
    "rift": {
        "enabled": True,
        "points": [
            [25.0, -88.0],
            [26.5, -52.0],
            [27.5, -16.0],  # catwalk bridge crossing center (between RoverBay & CrystalGrotto)
            [29.0, 8.0],
            [31.5, 34.0],
            [34.5, 62.0],
            [38.0, 90.0],
        ],
        "half_width": 4.0,
        "rim_width": 4.0,
        "floor_z": -6.5,
        "magma_z": -4.8,
        "wall_jag": 0.75,
        "bridge_crossing": {
            "west": [18.0, -16.0, 0.8],
            "east": [37.0, -16.0, 0.8],
            "center": [27.5, -16.0, 0.8],
            "span": 19.0,
            "width": 7.5,
            "clearance_above_magma": 5.6,
        },
    },
    # Natural walkable basalt rock-arch cavern framing the crystal_grotto pad
    "grotto": {
        "enabled": True,
        "pad_name": "crystal_grotto",
        "opening_x": 38.0,
        "arch_depth": 4.8,
        "clear_width": 13.0,   # >= 10.0 studs guaranteed clear opening
        "clear_height": 13.0,  # >= 11.0 studs guaranteed clear apex height above pad_z
        "vault_back_x": 58.2,
        "skylight_opening": True,
    },
    # Sculpted clustered hexagonal volcanic basalt column outcrops (Giant's Causeway style)
    "outcrops": {
        "enabled": True,
        "count": 28,
        "min_radius": 24.0,
        "max_radius": 84.0,
    },
    # Colossal Ringed Gas Giant + Wide Sweeping Rings + Crescent Moon + Deep Cosmic Sky Dome + Starfield
    "sky_backdrop": {
        "sun_dir": [0.64, 0.32, 0.70],   # upper-right twilight star illuminating crescent limb & rings
        "sky_dome": {
            "enabled": True,
            "radius": 820.0,
            "zenith_color": [0.006, 0.012, 0.028],   # rich deep cosmic midnight-indigo
            "horizon_color": [0.012, 0.044, 0.062],  # subtle dark-teal atmospheric horizon glow
            "nebula_strength": 0.85,
            "star_density": 1.0,
        },
        "gas_giant": {
            "enabled": True,
            "distance": 520.0,
            "azimuth_deg": -26.0,        # NNW soaring unobstructed above stratified caldera pass in 01_panorama
            "elevation_deg": 28.5,       # 28..31 deg: full planet + wide rings soar cleanly ABOVE volcanic peaks!
            "radius": 72.0,              # fits entire sphere + wide sweeping rings uncropped with sky breathing room
            "ring_inner_scale": 1.32,
            "ring_outer_scale": 2.42,    # wide sweeping translucent multi-band rings with crisp Cassini gap
            "ring_tilt_deg": 17.5,       # exact right-handed Saturnian ellipse opening angle (sleek & sweeping!)
            "ring_roll_deg": -22.0,      # sweeping diagonal arc across the cosmic twilight sky
        },
        "moon": {
            "enabled": True,
            "distance": 490.0,
            "azimuth_deg": 9.0,          # cleanly separated right of outer ring arc (zero ring overlap!)
            "elevation_deg": 24.5,
            "radius": 18.5,
        },
        "starfield": {
            "enabled": True,
            "count": 200,
            "distance": 670.0,
            "min_elevation_deg": 10.0,
        },
    },
}


DEFAULT_SOLSTICE_CONFIG: dict[str, Any] = {
    "biome_profile": "gothic_cliff_valley",
    "seed": 4507,
    "basin": {
        "radius": 48.0,              # lush stepped valley floor radius
        "cliff_outer_radius": 108.0, # dramatic mossy limestone cliff escarpments (N/E/W)
        "basin_base_z": 1.15,        # gently undulating mossy stone valley floor
        "basin_amp": 1.35,
        "cliff_height": 26.0,        # mossy limestone cliff rise wrapping N/E/W
        "mountain_inner_r": 116.0,   # Ring-3 sunlit misty distant mountain ridges
        "mountain_outer_r": 330.0,
        "mountain_peak_z": 74.0,
        "sun_vista_azimuth_deg": 212.0,   # SSW golden-hour sunlit valley opening
        "sun_vista_width_deg": 48.0,
        "sun_vista_depth": 0.62,
    },
    "grid": {
        "half_extent": 112.0,
        "cells": 168,                # 168x168 -> 4 seamless chunks of 14,112 tris each (<= 18,500)
        "max_chunk_tris": 18000,
    },
    "pads": [],
    # Multi-elevation flat stepped terraces (every terrace guaranteed dead-flat |err| < 1e-4)
    "terraces": [
        {
            "name": "conservatory_terrace",
            "cx": 0.0,
            "cy": 26.5,
            "rx": 20.0,
            "ry": 16.5,
            "z": 5.8,
            "blend": 6.5,
            "shape": "box",
        },
        {
            "name": "sunken_cloister",
            "cx": -16.0,
            "cy": -20.5,
            "rx": 16.0,
            "ry": 8.0,
            "z": 1.0,
            "blend": 5.5,
            "shape": "box",
        },
        {
            "name": "courtyard_overlook",
            "cx": 4.0,
            "cy": -33.5,
            "rx": 14.0,
            "ry": 5.5,
            "z": 1.0,
            "blend": 5.5,
            "shape": "box",
        },
    ],
    # Walkable graded stone pathways connecting sunken cloister (Z=1.0) <-> upper conservatory terrace (Z=5.8)
    "paths": [
        {"name": "cloister_to_conservatory_center", "p0": [-4.0, -12.5], "p1": [0.0, 10.0], "width": 7.6, "z0": 1.0, "z1": 5.8},
        {"name": "cloister_to_conservatory_west", "p0": [-14.0, -12.5], "p1": [-11.0, 10.0], "width": 6.6, "z0": 1.0, "z1": 5.8},
        {"name": "cloister_to_pool_rim", "p0": [-14.0, -20.5], "p1": [1.5, -20.5], "width": 5.6, "z0": 1.0, "z1": 1.0},
        {"name": "cloister_to_overlook", "p0": [-14.0, -26.5], "p1": [4.0, -33.5], "width": 5.6, "z0": 1.0, "z1": 1.0},
    ],
    # Sunken shimmering reflecting pool carved beneath the multi-arch stone aqueduct waterfall
    "waterfall_pool": {
        "enabled": True,
        "cx": 18.0,
        "cy": -15.0,
        "rx": 12.5,
        "ry": 10.5,
        "water_z": 0.0,
        "bed_z": -2.4,
        "blend": 4.2,
        "shape": "ellipse",
    },
    # Reference aqueduct & waterfall coordinates for arch_molded.build_stone_aqueduct + build_cascading_waterfall
    "aqueduct": {
        "p0": [54.0, -14.0],
        "p1": [28.0, -14.0],
        "deck_z": 11.2,
        "pier_bottom_z": -3.2,
        "waterfall_top": [28.0, -14.0, 11.0],
        "waterfall_bottom": [23.8, -14.0, 0.0],
        "waterfall_width": 3.8,
    },
    "rift": {"enabled": False, "points": []},
    "grotto": {"enabled": False},
    "outcrops": {"enabled": False},
}


def default_erebus9_config() -> dict[str, Any]:
    """Return a fresh deep copy of the canonical Erebus-9 terrain & sky configuration."""
    return copy.deepcopy(DEFAULT_EREBUS9_CONFIG)


def default_solstice_config() -> dict[str, Any]:
    """Return a fresh deep copy of the canonical Solstice Conservatory & Sunken Cloister terrain config."""
    return copy.deepcopy(DEFAULT_SOLSTICE_CONFIG)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def merge_terrain_config(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merge an optional partial user/scene config onto the matching biome default config."""
    if config is not None and config.get("_merged"):
        return config
    if not config:
        out = default_erebus9_config()
        out["_merged"] = True
        return out
    profile = str(config.get("biome_profile") or "").strip().lower()
    if profile == "gothic_cliff_valley":
        out = _deep_merge(DEFAULT_SOLSTICE_CONFIG, config)
    else:
        out = _deep_merge(DEFAULT_EREBUS9_CONFIG, config)
    out["_merged"] = True
    return out


# ---------------------------------------------------------------------------
# Pure-Python Deterministic Noise & Math Helpers (No Blender Dependency)
# ---------------------------------------------------------------------------


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = _clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _smootherstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = _clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def _hash2(ix: int, iy: int, seed: int) -> float:
    """Deterministic integer hash -> [0.0, 1.0] independent of Python PYTHONHASHSEED."""
    n = (ix * 374761393 + iy * 668265263 + seed * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = (n ^ (n >> 16)) & 0xFFFFFFFF
    return n / 4294967295.0


def _value_noise2(x: float, y: float, seed: int) -> float:
    """C2 quintic-interpolated 2D value noise in [-1.0, 1.0]."""
    ix = math.floor(x)
    iy = math.floor(y)
    fx = x - ix
    fy = y - iy
    ux = fx * fx * fx * (fx * (fx * 6.0 - 15.0) + 10.0)
    uy = fy * fy * fy * (fy * (fy * 6.0 - 15.0) + 10.0)

    v00 = _hash2(ix, iy, seed)
    v10 = _hash2(ix + 1, iy, seed)
    v01 = _hash2(ix, iy + 1, seed)
    v11 = _hash2(ix + 1, iy + 1, seed)

    nx0 = v00 + (v10 - v00) * ux
    nx1 = v01 + (v11 - v01) * ux
    return (nx0 + (nx1 - nx0) * uy) * 2.0 - 1.0


def _fbm2(
    x: float,
    y: float,
    seed: int,
    octaves: int = 4,
    lacunarity: float = 2.05,
    gain: float = 0.5,
) -> float:
    """Multi-octave fractal Brownian motion in roughly [-1.0, 1.0]."""
    amp = 1.0
    freq = 1.0
    total = 0.0
    norm = 0.0
    for i in range(octaves):
        # Slight domain rotation per octave eliminates grid-axis artifacts
        rx = x * freq * 0.8660254 - y * freq * 0.5
        ry = x * freq * 0.5 + y * freq * 0.8660254
        total += _value_noise2(rx, ry, seed + i * 1013) * amp
        norm += amp
        amp *= gain
        freq *= lacunarity
    return total / norm if norm > 0.0 else 0.0


def _ridged_fbm2(
    x: float,
    y: float,
    seed: int,
    octaves: int = 4,
    lacunarity: float = 2.1,
    gain: float = 0.52,
) -> float:
    """Ridged volcanic multifractal in [0.0, 1.0] for jagged basalt ridges and caldera peaks."""
    amp = 1.0
    freq = 1.0
    total = 0.0
    norm = 0.0
    weight = 1.0
    for i in range(octaves):
        rx = x * freq * 0.8 - y * freq * 0.6
        ry = x * freq * 0.6 + y * freq * 0.8
        n = 1.0 - abs(_value_noise2(rx, ry, seed + i * 2027))
        n = n * n * weight
        weight = _clamp(n * 1.8, 0.25, 1.0)
        total += n * amp
        norm += amp
        amp *= gain
        freq *= lacunarity
    return total / norm if norm > 0.0 else 0.0


def _dist_to_segment(px: float, py: float, x0: float, y0: float, x1: float, y1: float) -> tuple[float, float]:
    """Return `(euclidean_dist, param_t_clamped_0_1)` from point `(px, py)` to segment `p0->p1`."""
    dx = x1 - x0
    dy = y1 - y0
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - x0, py - y0), 0.0
    t = _clamp(((px - x0) * dx + (py - y0) * dy) / l2, 0.0, 1.0)
    qx = x0 + t * dx
    qy = y0 + t * dy
    return math.hypot(px - qx, py - qy), t


def _dist_to_polyline(px: float, py: float, points: list[list[float]]) -> tuple[float, float, float, float]:
    """Return `(min_dist, normalized_s_0_1, nearest_x, nearest_y)` along a 2D polyline."""
    if not points:
        return 1e9, 0.0, px, py
    if len(points) == 1:
        x0, y0 = float(points[0][0]), float(points[0][1])
        return math.hypot(px - x0, py - y0), 0.0, x0, y0

    seg_lens: list[float] = []
    total_len = 0.0
    for i in range(len(points) - 1):
        sl = math.hypot(
            float(points[i + 1][0]) - float(points[i][0]),
            float(points[i + 1][1]) - float(points[i][1]),
        )
        seg_lens.append(sl)
        total_len += sl

    best_d = 1e18
    best_s = 0.0
    best_x = px
    best_y = py
    accum = 0.0
    for i in range(len(points) - 1):
        x0, y0 = float(points[i][0]), float(points[i][1])
        x1, y1 = float(points[i + 1][0]), float(points[i + 1][1])
        d, t = _dist_to_segment(px, py, x0, y0, x1, y1)
        if d < best_d:
            best_d = d
            best_s = (accum + t * seg_lens[i]) / max(total_len, 1e-6)
            best_x = x0 + t * (x1 - x0)
            best_y = y0 + t * (y1 - y0)
        accum += seg_lens[i]
    return best_d, best_s, best_x, best_y


def _pad_distance_outside(x: float, y: float, pad: dict[str, Any]) -> float:
    """Return Euclidean distance outside the flat pad core (0.0 everywhere inside pad)."""
    cx = float(pad["cx"])
    cy = float(pad["cy"])
    rx = max(0.01, float(pad["rx"]))
    ry = max(0.01, float(pad["ry"]))
    shape = str(pad.get("shape", "box")).strip().lower()
    dx = abs(x - cx)
    dy = abs(y - cy)
    if shape == "ellipse":
        r_ell = math.hypot(dx / rx, dy / ry)
        if r_ell <= 1.0:
            return 0.0
        return (r_ell - 1.0) * min(rx, ry)
    # Default "box": exact flat rectangular building footprint [cx-rx, cx+rx] x [cy-ry, cy+ry]
    # with smooth Euclidean rounded skirt outside -> ZERO floating building corners!
    qx = max(dx - rx, 0.0)
    qy = max(dy - ry, 0.0)
    return math.hypot(qx, qy)


def _angular_diff_deg(a: float, b: float) -> float:
    d = (a - b + 180.0) % 360.0 - 180.0
    return abs(d)


def _base_volcanic_height(x: float, y: float, cfg: dict[str, Any]) -> float:
    """Pure multi-octave volcanic caldera heightfield prior to paths, pads, and magma rift."""
    seed = int(cfg.get("seed", 9042))
    basin = cfg.get("basin") or {}
    r_basin = float(basin.get("radius", 52.0))
    r_cliff_out = float(basin.get("cliff_outer_radius", 110.0))
    basin_base_z = float(basin.get("basin_base_z", 0.45))
    basin_amp = float(basin.get("basin_amp", 1.35))
    cliff_h = float(basin.get("cliff_height", 28.0))
    m_in = float(basin.get("mountain_inner_r", 120.0))
    m_out = float(basin.get("mountain_outer_r", 325.0))
    m_peak = float(basin.get("mountain_peak_z", 66.0))
    notch_az = float(basin.get("sky_notch_azimuth_deg", -26.0))
    notch_w = float(basin.get("sky_notch_width_deg", 42.0))
    notch_d = float(basin.get("sky_notch_depth", 0.58))
    notch2_az = float(basin.get("sky_notch2_azimuth_deg", 18.0))
    notch2_w = float(basin.get("sky_notch2_width_deg", 32.0))
    notch2_d = float(basin.get("sky_notch2_depth", 0.44))

    r = math.hypot(x, y)
    # Azimuth in degrees measured clockwise from +Y (North) toward +X (East)
    az_deg = math.degrees(math.atan2(x, y))

    # 1. Playable caldera basin floor (gentle rolling volcanic floor Z ~ 0.0..2.2)
    n_broad = _fbm2(x * 0.022, y * 0.022, seed + 17, octaves=4)
    n_med = _fbm2(x * 0.068, y * 0.068, seed + 53, octaves=3)
    n_wave = 0.28 * math.sin(x * 0.045 + y * 0.032) + 0.18 * math.cos(x * 0.028 - y * 0.055)
    # Gentle NNW upward slope across the basin so Bio-Dome / Cantina sit naturally higher
    basin_tilt = _clamp((-0.012 * x + 0.018 * y), -0.45, 0.65)
    h_floor = basin_base_z + 0.55 + basin_tilt + basin_amp * (0.48 * n_broad + 0.22 * n_med + 0.16 * n_wave)
    h_floor = _clamp(h_floor, 0.0, 2.25)

    # 2. Dramatic jagged basalt cliff walls around r > 52 studs (with eroded NNW & NNE sky passes)
    cliff_t = _smootherstep(r_basin, r_cliff_out, r)
    if cliff_t > 0.0:
        ridge_cliff = _ridged_fbm2(x * 0.032, y * 0.032, seed + 131, octaves=4)
        crag_fine = _fbm2(x * 0.11, y * 0.11, seed + 211, octaves=3)
        az_d1 = _angular_diff_deg(az_deg, notch_az)
        az_d2 = _angular_diff_deg(az_deg, notch2_az)
        nm1 = 1.0 - (notch_d * 0.72) * (1.0 - _smoothstep(0.0, notch_w, az_d1))
        nm2 = 1.0 - (notch2_d * 0.65) * (1.0 - _smoothstep(0.0, notch2_w, az_d2))
        notch_mask = min(nm1, nm2)
        raw_cliff = cliff_h * cliff_t * (0.40 + 0.80 * ridge_cliff + 0.16 * crag_fine) * notch_mask
        # Stepped basalt lava-flow strata ledges on steep cliffs
        terrace = (math.sin(raw_cliff * 0.68) * 0.65 + math.sin(raw_cliff * 1.45) * 0.22) * cliff_t
        h_cliff = raw_cliff + terrace
    else:
        h_cliff = 0.0

    # 3. Ring-3 stratified asymmetric volcanic caldera ridges (r = 120..325 studs)
    # Designed as eroded multi-ridge basalt massifs with horizontal strata ledges & wide saddle passes
    # (eliminating uniform low-poly paper-triangle spikes and keeping the Ringed Gas Giant unobstructed!)
    m_rise = _smootherstep(m_in - 20.0, m_in + 78.0, r)
    m_fall = 1.0 - 0.30 * _smoothstep(m_out - 35.0, m_out + 45.0, r)
    if m_rise > 0.0:
        # Domain-warped tectonic shear creates asymmetric fault-block cliff escarpments + talus slopes
        wx = x + 36.0 * _fbm2(x * 0.0085, y * 0.0085, seed + 307, octaves=3)
        wy = y + 36.0 * _fbm2(x * 0.0085 + 19.3, y * 0.0085 - 11.7, seed + 353, octaves=3)
        # Anisotropic stretched broad caldera ridge chain (broad massifs, not skinny cones)
        m_broad = _fbm2(wx * 0.0095, wy * 0.0155, seed + 409, octaves=4) * 0.5 + 0.5
        m_ridge = _ridged_fbm2(wx * 0.0145, wy * 0.0145, seed + 479, octaves=4)
        # Eroded secondary buttress spurs & vertical basalt gullies
        m_crag = _ridged_fbm2(x * 0.036 + 7.1, y * 0.036 - 4.9, seed + 613, octaves=3)
        m_gully = _fbm2(x * 0.062, y * 0.062, seed + 683, octaves=2)

        # Wide eroded caldera saddle passes at NNW (01_panorama planet window) and NNE (BioDome vista),
        # framed by majestic asymmetric volcanic shoulder massifs!
        az_d1 = _angular_diff_deg(az_deg, notch_az)
        az_d2 = _angular_diff_deg(az_deg, notch2_az)
        pass1 = 1.0 - notch_d * (1.0 - _smootherstep(8.0, notch_w, az_d1))
        pass2 = 1.0 - notch2_d * (1.0 - _smootherstep(6.0, notch2_w, az_d2))
        saddle_mask = min(pass1, pass2)
        # Asymmetric volcanic flanking massifs bordering the eroded saddle pass
        saddle_mask += 0.22 * math.exp(-((az_d1 - notch_w * 1.18) / 16.0) ** 2)
        saddle_mask += 0.14 * math.exp(-((az_d2 - notch2_w * 1.22) / 15.0) ** 2)

        # Blend broad massif profile + fault ridge + craggy spurs -> asymmetric volcanic silhouette
        raw_m = m_peak * m_rise * m_fall * (
            0.22 + 0.44 * m_broad + 0.38 * (m_ridge ** 1.15) + 0.16 * m_crag + 0.06 * m_gully
        ) * saddle_mask

        # Stepped horizontal geological rock strata ledges (lava-flow benches every ~9-11 studs!)
        strata_primary = -1.65 * math.sin(raw_m * 0.58)
        strata_secondary = -0.60 * math.sin(raw_m * 1.38 + 0.7)
        strata_warp = 0.35 + 0.65 * _clamp(m_ridge, 0.0, 1.0)
        h_mount = max(0.0, raw_m + (strata_primary + strata_secondary) * strata_warp * m_rise)
    else:
        h_mount = 0.0

    return h_floor + h_cliff + h_mount


def _base_gothic_valley_height(x: float, y: float, cfg: dict[str, Any]) -> float:
    """Lush stepped stone cliffside valley framed by mossy limestone escarpments (N/E/W) & Ring-3 misty peaks."""
    seed = int(cfg.get("seed", 4507))
    basin = cfg.get("basin") or {}
    r_basin = float(basin.get("radius", 48.0))
    r_cliff_out = float(basin.get("cliff_outer_radius", 108.0))
    basin_base_z = float(basin.get("basin_base_z", 1.15))
    basin_amp = float(basin.get("basin_amp", 1.35))
    cliff_h = float(basin.get("cliff_height", 26.0))
    m_in = float(basin.get("mountain_inner_r", 116.0))
    m_out = float(basin.get("mountain_outer_r", 330.0))
    m_peak = float(basin.get("mountain_peak_z", 74.0))
    vista_az = float(basin.get("sun_vista_azimuth_deg", 212.0))
    vista_w = float(basin.get("sun_vista_width_deg", 48.0))
    vista_d = float(basin.get("sun_vista_depth", 0.62))

    r = math.hypot(x, y)
    az_deg = math.degrees(math.atan2(x, y)) % 360.0

    # 1. Lush rolling valley floor sloping gently upward toward the North Cathedral bench
    n_broad = _fbm2(x * 0.020, y * 0.020, seed + 19, octaves=4)
    n_med = _fbm2(x * 0.058, y * 0.058, seed + 61, octaves=3)
    north_bench = _smootherstep(-14.0, 26.0, y) * 3.8
    h_floor = basin_base_z + north_bench + basin_amp * (0.55 * n_broad + 0.25 * n_med)
    h_floor = max(0.25, h_floor)

    # 2. Dramatic mossy limestone cliff escarpments wrapping North, East & West (open sunlit SSW valley)
    cliff_t = _smootherstep(r_basin, r_cliff_out, r)
    if cliff_t > 0.0:
        ridge_c = _ridged_fbm2(x * 0.024, y * 0.024, seed + 149, octaves=4)
        broad_c = _fbm2(x * 0.016, y * 0.016, seed + 193, octaves=3) * 0.5 + 0.5
        az_v = _angular_diff_deg(az_deg, vista_az)
        vista_mask = 1.0 - vista_d * (1.0 - _smootherstep(10.0, vista_w, az_v))
        # Subtle East cliff buttress boost around X > 40, Y ~ -14 so the stone aqueduct anchors cleanly into rock!
        east_abut = 0.28 * math.exp(-((az_deg - 108.0) / 24.0) ** 2)
        raw_cliff = cliff_h * cliff_t * (0.38 + 0.45 * broad_c + 0.55 * ridge_c + east_abut) * vista_mask
        # Stepped horizontal limestone rock strata benches
        strata = (-1.15 * math.sin(raw_cliff * 0.55) - 0.35 * math.sin(raw_cliff * 1.25)) * cliff_t
        h_cliff = max(0.0, raw_cliff + strata)
    else:
        h_cliff = 0.0

    # 3. Ring-3 distant sunlit misty mountain ridges closing 360 degrees of horizon
    m_rise = _smootherstep(m_in - 18.0, m_in + 74.0, r)
    m_fall = 1.0 - 0.25 * _smoothstep(m_out - 38.0, m_out + 45.0, r)
    if m_rise > 0.0:
        wx = x + 32.0 * _fbm2(x * 0.008, y * 0.008, seed + 311, octaves=3)
        wy = y + 32.0 * _fbm2(x * 0.008 + 14.1, y * 0.008 - 9.7, seed + 367, octaves=3)
        m_broad = _fbm2(wx * 0.009, wy * 0.014, seed + 421, octaves=4) * 0.5 + 0.5
        m_ridge = _ridged_fbm2(wx * 0.013, wy * 0.013, seed + 491, octaves=4)
        m_crag = _ridged_fbm2(x * 0.030 + 6.3, y * 0.030 - 3.7, seed + 619, octaves=3)
        az_v = _angular_diff_deg(az_deg, vista_az)
        # Keep distant misty mountain rim present even across the SSW golden-hour pass (zero empty void!)
        vista_m = 1.0 - 0.42 * (1.0 - _smootherstep(12.0, vista_w * 1.15, az_v))
        raw_m = m_peak * m_rise * m_fall * (0.26 + 0.46 * m_broad + 0.36 * m_ridge + 0.14 * m_crag) * vista_m
        strata_m = (-1.35 * math.sin(raw_m * 0.50)) * m_rise
        h_mount = max(0.0, raw_m + strata_m)
    else:
        h_mount = 0.0

    return h_floor + h_cliff + h_mount


def sample_pool_info(x: float, y: float, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Query distance, carving mask (`0..1`), and water status for `config["waterfall_pool"]` at `(x, y)`."""
    cfg = merge_terrain_config(config)
    pool = cfg.get("waterfall_pool") or {}
    if not isinstance(pool, dict) or not pool.get("enabled", False):
        return {
            "enabled": False,
            "dist_out": 1e9,
            "mask": 0.0,
            "in_water": False,
            "water_z": 0.0,
            "bed_z": -2.4,
        }
    cx = float(pool.get("cx", 18.0))
    cy = float(pool.get("cy", -15.0))
    rx = max(0.5, float(pool.get("rx", 12.5)))
    ry = max(0.5, float(pool.get("ry", 10.5)))
    water_z = float(pool.get("water_z", 0.0))
    bed_z = float(pool.get("bed_z", -2.4))
    blend = max(0.5, float(pool.get("blend", 4.2)))
    shape = str(pool.get("shape", "ellipse")).strip().lower()
    pool_pad = {"cx": cx, "cy": cy, "rx": rx, "ry": ry, "shape": shape}
    d_out = _pad_distance_outside(x, y, pool_pad)
    # 1.0 inside deep basin, smoothly ramping up to 0.0 across `blend` shoreline studs
    mask = 1.0 - _smootherstep(0.0, blend, d_out)
    in_water = d_out <= (blend * 0.45)
    return {
        "enabled": True,
        "dist_out": d_out,
        "mask": mask,
        "in_water": in_water,
        "water_z": water_z,
        "bed_z": bed_z,
        "cx": cx,
        "cy": cy,
        "rx": rx,
        "ry": ry,
        "blend": blend,
        "shape": shape,
    }


def sample_rift_info(x: float, y: float, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Query distance, carving mask (`0..1`), and lava status for the geothermal magma rift at `(x, y)`."""
    cfg = merge_terrain_config(config)
    rift = cfg.get("rift") or {}
    if not rift.get("enabled", True) or not rift.get("points"):
        return {
            "enabled": False,
            "dist": 1e9,
            "t": 0.0,
            "mask": 0.0,
            "in_magma": False,
            "floor_z": -6.5,
            "magma_z": -4.8,
            "nearest": [x, y],
        }

    seed = int(cfg.get("seed", 9042))
    pts = rift["points"]
    half_w = max(0.5, float(rift.get("half_width", 3.8)))
    rim_w = max(0.5, float(rift.get("rim_width", 3.7)))
    floor_z = float(rift.get("floor_z", -6.5))
    magma_z = float(rift.get("magma_z", -4.8))
    wall_jag = float(rift.get("wall_jag", 0.75))

    d, s_along, nx, ny = _dist_to_polyline(x, y, pts)

    # Keep walls extra crisp right at the catwalk bridge crossing so abutments seat cleanly
    bc = rift.get("bridge_crossing") or {}
    bc_c = bc.get("center") or [27.5, -16.0, 0.8]
    d_bridge = math.hypot(x - float(bc_c[0]), y - float(bc_c[1]))
    jag_fade = _smoothstep(4.5, 11.5, d_bridge)
    jag = wall_jag * jag_fade * _fbm2(x * 0.14, y * 0.14, seed + 777, octaves=3)

    d_eff = max(0.0, d + jag)
    # 1.0 inside flat canyon bottom, smoothly tapering to 0.0 at half_w + rim_w
    mask = 1.0 - _smootherstep(half_w * 0.72, half_w + rim_w, d_eff)
    in_magma = d_eff <= (half_w + rim_w * 0.36)
    return {
        "enabled": True,
        "dist": d,
        "dist_eff": d_eff,
        "t": s_along,
        "mask": mask,
        "in_magma": in_magma,
        "floor_z": floor_z,
        "magma_z": magma_z,
        "nearest": [nx, ny],
    }


def sample_height(x: float, y: float, config: dict[str, Any] | None = None) -> float:
    """Deterministic terrain elevation `Z` (studs) at world `(x, y)`.

    Supports both volcanic exoplanet (`dark_exoplanet`) and sunlit cliffside valley (`gothic_cliff_valley`)
    biome profiles. Guarantees:
      - Every flat plateau in `config["pads"]` and `config["terraces"]` is dead-flat at exact `z` across its
        entire footprint (`|sample_height(x, y, config) - z| < 1e-6`, zero floating corners).
      - Pathways in `config["paths"]` smoothly grade walkable R6/R15 trails (`slope <= 18 deg`).
      - Geothermal magma rift (`config["rift"]`) and sunken reflecting pool (`config["waterfall_pool"]`)
        carve cleanly down to their bed elevations outside flat terrace cores.
    """
    cfg = merge_terrain_config(config)
    seed = int(cfg.get("seed", 9042))
    profile = str(cfg.get("biome_profile") or "").strip().lower()
    if profile == "gothic_cliff_valley":
        h = _base_gothic_valley_height(x, y, cfg)
    else:
        h = _base_volcanic_height(x, y, cfg)

    # 1. Walkable carved pathways (smooth multi-path weighted blend)
    paths = cfg.get("paths") or []
    if paths:
        w_sum = 0.0
        z_sum = 0.0
        w_max = 0.0
        for path in paths:
            p0 = path["p0"]
            p1 = path["p1"]
            width = max(0.5, float(path.get("width", 4.5)))
            half_w = 0.5 * width
            blend = max(1.5, float(path.get("blend", max(3.5, width * 0.75))))
            z0 = float(path["z0"])
            z1 = float(path["z1"])
            d_seg, t_seg = _dist_to_segment(x, y, float(p0[0]), float(p0[1]), float(p1[0]), float(p1[1]))
            if d_seg < half_w + blend:
                w = 1.0 - _smootherstep(half_w, half_w + blend, d_seg)
                if w > 1e-6:
                    z_target = z0 + (z1 - z0) * t_seg
                    w_sum += w
                    z_sum += w * z_target
                    if w > w_max:
                        w_max = w
        if w_sum > 1e-6:
            z_path = z_sum / w_sum
            h = h * (1.0 - w_max) + z_path * w_max

    # 2. Smooth flat leveled building pads & stepped plateau terraces (exact flat inside footprint!)
    plateaus = list(cfg.get("pads") or []) + list(cfg.get("terraces") or [])
    pad_core_lock = 0.0
    if plateaus:
        pw_sum = 0.0
        pz_sum = 0.0
        pw_max = 0.0
        exact_pad_z: float | None = None
        for pad in plateaus:
            d_out = _pad_distance_outside(x, y, pad)
            pz = float(pad["z"])
            blend = max(0.25, float(pad.get("blend", 6.0)))
            if d_out <= 1e-9:
                exact_pad_z = pz
                pad_core_lock = 1.0
                pw_max = 1.0
                break
            if d_out < blend:
                w = 1.0 - _smootherstep(0.0, blend, d_out)
                if w > 1e-6:
                    pw_sum += w
                    pz_sum += w * pz
                    if w > pw_max:
                        pw_max = w
                c_lock = 1.0 - _smoothstep(0.0, blend * 0.30, d_out)
                if c_lock > pad_core_lock:
                    pad_core_lock = c_lock
        if exact_pad_z is not None:
            h = exact_pad_z
        elif pw_sum > 1e-6:
            # Outside flat terrace cores, let graded walkable paths keep their smooth ramp without shoulder kinks
            pw_eff = pw_max * (1.0 - (w_max if paths else 0.0))
            if pw_eff > 1e-6:
                h = h * (1.0 - pw_eff) + (pz_sum / pw_sum) * pw_eff

    # 3. Recessed glowing geothermal magma rift canyon (carved outside flat pad cores)
    rift = cfg.get("rift") or {}
    if rift.get("enabled", True) and rift.get("points") and pad_core_lock < 1.0:
        rinfo = sample_rift_info(x, y, cfg)
        rmask = float(rinfo["mask"]) * (1.0 - pad_core_lock)
        if rmask > 1e-6:
            floor_z = float(rinfo["floor_z"])
            # Subtle volcanic bed texture beneath the lava surface
            bed_var = 0.22 * _fbm2(x * 0.22, y * 0.22, seed + 911, octaves=2)
            target_z = floor_z + bed_var * rmask
            h = h * (1.0 - rmask) + target_z * rmask

    # 4. Sunken reflecting pool basin beneath stone aqueduct waterfall (carved outside flat terrace cores)
    pool = cfg.get("waterfall_pool") or {}
    if isinstance(pool, dict) and pool.get("enabled", False) and pad_core_lock < 1.0:
        pinfo = sample_pool_info(x, y, cfg)
        pmask = float(pinfo["mask"]) * (1.0 - pad_core_lock)
        if pmask > 1e-6:
            bed_z = float(pinfo["bed_z"])
            # Subtle natural river-pebble basin undulation at pool floor
            bed_var = 0.14 * _fbm2(x * 0.18, y * 0.18, seed + 1103, octaves=2)
            target_z = bed_z + bed_var * pmask
            h = h * (1.0 - pmask) + target_z * pmask

    return float(h)


def sample_splat_channels(
    x: float,
    y: float,
    config: dict[str, Any] | None = None,
    *,
    z_override: float | None = None,
    nz_override: float | None = None,
) -> tuple[float, float, float]:
    """Return `(splat_moisture, splat_slope, splat_elevation)` in `[0.0, 1.0]` for 4-layer height-blended shaders.

    - `splat_moisture`: `0.85..1.0` near waterfall pool/streams, `0.35..0.72` in lush mossy valley pockets,
      `0.0` on dry upper ridges.
    - `splat_slope`: `1.0 - normal.z` (`0.0` flat -> `1.0` vertical cliff).
    - `splat_elevation`: normalized elevation `[0.0, 1.0]` from valley basin floor to high peaks.
    """
    cfg = merge_terrain_config(config)
    seed = int(cfg.get("seed", 4507))
    z = float(z_override) if z_override is not None else sample_height(x, y, cfg)
    if nz_override is not None:
        nz = _clamp(float(nz_override), 0.0, 1.0)
    else:
        _, _, nz = sample_normal(x, y, cfg)
    slope = _clamp(1.0 - nz, 0.0, 1.0)

    basin = cfg.get("basin") or {}
    z_max = max(24.0, float(basin.get("cliff_height", 26.0)) + float(basin.get("mountain_peak_z", 74.0)) * 0.65)
    elev = _clamp((z + 2.5) / (z_max + 2.5), 0.0, 1.0)

    # Organic valley moss pockets (highest in shaded/low gentle terrain, fading to 0.0 on dry high ridges)
    n_moss = _fbm2(x * 0.045, y * 0.045, seed + 1709, octaves=3) * 0.5 + 0.5
    valley_fade = 1.0 - _smoothstep(4.5, 22.0, z)
    dry_ridge_cut = 1.0 - _smoothstep(16.0, 34.0, z)
    flat_boost = _smoothstep(0.45, 0.88, nz)
    moisture = (0.34 + 0.38 * n_moss) * valley_fade * (0.45 + 0.55 * flat_boost)
    moisture *= dry_ridge_cut

    # High moisture (0.85..1.0) inside and along the sunken waterfall pool / stream shore!
    pinfo = sample_pool_info(x, y, cfg)
    if pinfo["enabled"]:
        d_pool = float(pinfo["dist_out"])
        shore_w = 1.0 - _smootherstep(0.0, 6.8, d_pool)
        pool_moist = 0.85 + 0.15 * (1.0 - _smoothstep(0.0, 2.5, d_pool))
        if shore_w > 1e-4:
            moisture = max(moisture, pool_moist * shore_w + moisture * (1.0 - shore_w))
        if pinfo["in_water"] or d_pool <= 1.2:
            moisture = max(moisture, 0.92)

    # Also boost moisture along the waterfall spray drop zone if aqueduct/waterfall configured
    aq = cfg.get("aqueduct") or {}
    wf_bot = aq.get("waterfall_bottom")
    if isinstance(wf_bot, (list, tuple)) and len(wf_bot) >= 2:
        d_wf = math.hypot(x - float(wf_bot[0]), y - float(wf_bot[1]))
        if d_wf < 11.0:
            spray = 1.0 - _smootherstep(2.0, 11.0, d_wf)
            moisture = max(moisture, 0.88 * spray)

    return (_clamp(moisture, 0.0, 1.0), slope, elev)


def sample_normal(
    x: float,
    y: float,
    config: dict[str, Any] | None = None,
    eps: float = 0.25,
) -> tuple[float, float, float]:
    """Return unit surface normal `(nx, ny, nz)` of `sample_height` at `(x, y)` via central differences."""
    cfg = merge_terrain_config(config)
    e = max(1e-3, float(eps))
    hx0 = sample_height(x - e, y, cfg)
    hx1 = sample_height(x + e, y, cfg)
    hy0 = sample_height(x, y - e, cfg)
    hy1 = sample_height(x, y + e, cfg)
    dzdx = (hx1 - hx0) / (2.0 * e)
    dzdy = (hy1 - hy0) / (2.0 * e)
    nx, ny, nz = -dzdx, -dzdy, 1.0
    inv = 1.0 / math.sqrt(nx * nx + ny * ny + nz * nz)
    return (nx * inv, ny * inv, nz * inv)


def sample_slope_deg(
    x: float,
    y: float,
    config: dict[str, Any] | None = None,
    eps: float = 0.25,
) -> float:
    """Return terrain slope angle in degrees `[0, 90]` at `(x, y)`."""
    _, _, nz = sample_normal(x, y, config, eps=eps)
    return math.degrees(math.acos(_clamp(nz, -1.0, 1.0)))


def get_pad_by_name(name: str, config: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Lookup a building pad or terrace dict by its `name` field."""
    cfg = merge_terrain_config(config)
    target = str(name or "").strip().lower()
    for pad in list(cfg.get("pads") or []) + list(cfg.get("terraces") or []):
        if str(pad.get("name") or "").strip().lower() == target:
            return copy.deepcopy(pad)
    return None


def is_point_on_pad(
    x: float,
    y: float,
    config: dict[str, Any] | None = None,
    margin: float = 0.0,
) -> str | None:
    """Return the pad/terrace name if `(x, y)` lies within `margin` studs of any pad or terrace, else `None`."""
    cfg = merge_terrain_config(config)
    m = max(0.0, float(margin))
    for i, pad in enumerate(list(cfg.get("pads") or []) + list(cfg.get("terraces") or [])):
        if _pad_distance_outside(x, y, pad) <= m:
            return str(pad.get("name") or f"pad_{i}")
    return None


def _is_point_on_any_path(x: float, y: float, cfg: dict[str, Any], margin: float = 0.0) -> bool:
    for path in cfg.get("paths") or []:
        p0, p1 = path["p0"], path["p1"]
        hw = 0.5 * float(path.get("width", 4.5)) + margin
        d, _ = _dist_to_segment(x, y, float(p0[0]), float(p0[1]), float(p1[0]), float(p1[1]))
        if d <= hw:
            return True
    return False


# ---------------------------------------------------------------------------
# Blender Fallback Materials & Node Helpers (Blender 5.2.2 Cycles/EEVEE Safe)
# ---------------------------------------------------------------------------


def _link_obj(obj, collection) -> None:
    import bpy

    target = collection if collection is not None else bpy.context.scene.collection
    if obj.name not in target.objects:
        target.objects.link(obj)


def _set_smooth_shading(mesh) -> None:
    n_polys = len(mesh.polygons)
    if n_polys > 0:
        mesh.polygons.foreach_set("use_smooth", [True] * n_polys)
    mesh.update()


def _ensure_upward_normals(bm) -> None:
    """Guarantee every face on an open terrain/magma/mountain sheet faces upward (+Z).

    Avoids `bmesh.ops.recalc_face_normals` arbitrarily inverting open heightfield sheets.
    """
    bm.normal_update()
    flipped = False
    for f in bm.faces:
        if f.normal.z < 0.0:
            f.normal_flip()
            flipped = True
    if flipped:
        bm.normal_update()


def _assign_world_planar_uvs(bm) -> None:
    uv_layer = bm.loops.layers.uv.verify()
    for f in bm.faces:
        for lp in f.loops:
            co = lp.vert.co
            lp[uv_layer].uv = (co.x, co.y)


def _assign_world_box_uvs(bm) -> None:
    uv_layer = bm.loops.layers.uv.verify()
    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for lp in f.loops:
            co = lp.vert.co
            if az >= ax and az >= ay:
                lp[uv_layer].uv = (co.x, co.y)
            elif ax >= ay:
                lp[uv_layer].uv = (co.y, co.z)
            else:
                lp[uv_layer].uv = (co.x, co.z)


def _ensure_fallback_basalt_mat(name: str = "V4_ObsidianBasalt_Fallback"):
    """Procedural dark obsidian volcanic basalt PBR material used if `mats` lacks `obsidian_basalt_terrain`."""
    import bpy

    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    n_macro = nt.nodes.new("ShaderNodeTexNoise")
    n_macro.inputs["Scale"].default_value = 0.08
    n_macro.inputs["Detail"].default_value = 8.0
    n_macro.inputs["Roughness"].default_value = 0.62
    nt.links.new(tc.outputs["Object"], n_macro.inputs["Vector"])

    n_micro = nt.nodes.new("ShaderNodeTexNoise")
    n_micro.inputs["Scale"].default_value = 0.85
    n_micro.inputs["Detail"].default_value = 10.0
    n_micro.inputs["Roughness"].default_value = 0.72
    nt.links.new(tc.outputs["Object"], n_micro.inputs["Vector"])

    cr = nt.nodes.new("ShaderNodeValToRGB")
    cr.color_ramp.elements[0].position = 0.25
    cr.color_ramp.elements[0].color = (0.018, 0.020, 0.026, 1.0)
    cr.color_ramp.elements[1].position = 0.78
    cr.color_ramp.elements[1].color = (0.055, 0.062, 0.078, 1.0)
    nt.links.new(n_macro.outputs["Fac"], cr.inputs["Fac"])
    nt.links.new(cr.outputs["Color"], bsdf.inputs["Base Color"])

    mr_rough = nt.nodes.new("ShaderNodeMapRange")
    mr_rough.inputs["From Min"].default_value = 0.2
    mr_rough.inputs["From Max"].default_value = 0.85
    mr_rough.inputs["To Min"].default_value = 0.34
    mr_rough.inputs["To Max"].default_value = 0.78
    nt.links.new(n_micro.outputs["Fac"], mr_rough.inputs["Value"])
    nt.links.new(mr_rough.outputs["Result"], bsdf.inputs["Roughness"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.45
    bump.inputs["Distance"].default_value = 0.15
    nt.links.new(n_micro.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    return mat


def _ensure_fallback_magma_mat(name: str = "V4_MagmaFissure_Fallback"):
    """Procedural glowing cracked lava crust & incandescent magma fissures fallback shader."""
    import bpy

    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")

    # Domain-warped Voronoi distance-to-edge creates authentic cooling volcanic magma plates & glowing cracks
    warp = nt.nodes.new("ShaderNodeTexNoise")
    warp.inputs["Scale"].default_value = 0.22
    warp.inputs["Detail"].default_value = 5.0
    nt.links.new(tc.outputs["Object"], warp.inputs["Vector"])

    vm = nt.nodes.new("ShaderNodeVectorMath")
    vm.operation = "ADD"
    nt.links.new(tc.outputs["Object"], vm.inputs[0])
    vm_s = nt.nodes.new("ShaderNodeVectorMath")
    vm_s.operation = "SCALE"
    vm_s.inputs["Scale"].default_value = 1.65
    nt.links.new(warp.outputs["Color"], vm_s.inputs[0])
    nt.links.new(vm_s.outputs["Vector"], vm.inputs[1])

    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.feature = "DISTANCE_TO_EDGE"
    vor.inputs["Scale"].default_value = 0.42
    nt.links.new(vm.outputs["Vector"], vor.inputs["Vector"])

    # Crack glow ramp: narrow bright orange-yellow magma veins separating dark cooled basalt plates
    cr_em = nt.nodes.new("ShaderNodeValToRGB")
    cr_em.color_ramp.elements[0].position = 0.0
    cr_em.color_ramp.elements[0].color = (1.0, 0.62, 0.12, 1.0)
    e_mid = cr_em.color_ramp.elements.new(0.11)
    e_mid.color = (0.95, 0.16, 0.02, 1.0)
    e_edge = cr_em.color_ramp.elements.new(0.24)
    e_edge.color = (0.28, 0.025, 0.005, 1.0)
    cr_em.color_ramp.elements[-1].position = 0.36
    cr_em.color_ramp.elements[-1].color = (0.0, 0.0, 0.0, 1.0)
    nt.links.new(vor.outputs["Distance"], cr_em.inputs["Fac"])

    bsdf.inputs["Base Color"].default_value = (0.025, 0.022, 0.026, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.55
    if "Emission Color" in bsdf.inputs:
        nt.links.new(cr_em.outputs["Color"], bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = 14.0

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.55
    bump.inputs["Distance"].default_value = 0.18
    nt.links.new(vor.outputs["Distance"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    return mat


def _write_terrain_splat_attributes(mesh, cfg: dict[str, Any]) -> None:
    """Write float vertex attributes `splat_moisture`, `splat_slope`, and `splat_elevation` (POINT domain)."""
    n_verts = len(mesh.vertices)
    if n_verts == 0:
        return
    mcfg = merge_terrain_config(cfg)
    moist = [0.0] * n_verts
    slope = [0.0] * n_verts
    elev = [0.0] * n_verts
    for i, v in enumerate(mesh.vertices):
        m, s, e = sample_splat_channels(v.co.x, v.co.y, mcfg, z_override=v.co.z, nz_override=v.normal.z)
        moist[i] = m
        slope[i] = s
        elev[i] = e
    for attr_name, values in (
        ("splat_moisture", moist),
        ("splat_slope", slope),
        ("splat_elevation", elev),
    ):
        attr = mesh.attributes.get(attr_name)
        if attr is None:
            attr = mesh.attributes.new(name=attr_name, type="FLOAT", domain="POINT")
        attr.data.foreach_set("value", values)


def _ensure_fallback_pool_water_mat(name: str = "V4_AqueductPoolWater_Fallback"):
    """Emerald-teal reflecting pool water fallback shader if `mats` omits `aqueduct_pool_water`."""
    import bpy

    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    bsdf.inputs["Base Color"].default_value = (0.04, 0.19, 0.18, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.045
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = 1.333
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = 0.78
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.85
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.02

    tc = nt.nodes.new("ShaderNodeTexCoord")
    n_rip = nt.nodes.new("ShaderNodeTexNoise")
    n_rip.inputs["Scale"].default_value = 0.85
    n_rip.inputs["Detail"].default_value = 6.0
    n_rip.inputs["Roughness"].default_value = 0.45
    nt.links.new(tc.outputs["Object"], n_rip.inputs["Vector"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.12
    bump.inputs["Distance"].default_value = 0.06
    nt.links.new(n_rip.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    if "Coat Normal" in bsdf.inputs:
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Coat Normal"])
    return mat


def _ensure_fallback_waterfall_mat(name: str = "V4_WaterfallFoam_Fallback"):
    """Translucent streaky rushing white-aqua waterfall curtain fallback shader."""
    import bpy

    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (14.0, 2.2, 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    n_streak = nt.nodes.new("ShaderNodeTexNoise")
    n_streak.inputs["Scale"].default_value = 1.6
    n_streak.inputs["Detail"].default_value = 7.0
    n_streak.inputs["Roughness"].default_value = 0.58
    nt.links.new(mp.outputs["Vector"], n_streak.inputs["Vector"])

    cr_col = nt.nodes.new("ShaderNodeValToRGB")
    cr_col.color_ramp.elements[0].position = 0.25
    cr_col.color_ramp.elements[0].color = (0.38, 0.72, 0.76, 1.0)
    cr_col.color_ramp.elements[1].position = 0.72
    cr_col.color_ramp.elements[1].color = (0.94, 0.98, 0.99, 1.0)
    nt.links.new(n_streak.outputs["Fac"], cr_col.inputs["Fac"])
    nt.links.new(cr_col.outputs["Color"], bsdf.inputs["Base Color"])

    mr_a = nt.nodes.new("ShaderNodeMapRange")
    mr_a.clamp = True
    mr_a.inputs["From Min"].default_value = 0.20
    mr_a.inputs["From Max"].default_value = 0.78
    mr_a.inputs["To Min"].default_value = 0.36
    mr_a.inputs["To Max"].default_value = 0.92
    nt.links.new(n_streak.outputs["Fac"], mr_a.inputs["Value"])
    if "Alpha" in bsdf.inputs:
        nt.links.new(mr_a.outputs["Result"], bsdf.inputs["Alpha"])

    bsdf.inputs["Roughness"].default_value = 0.14
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = 0.55
    if "Emission Color" in bsdf.inputs:
        nt.links.new(cr_col.outputs["Color"], bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = 0.18
    return mat


def _ensure_fallback_valley_mat(name: str = "V4_GothicValleyTerrain_Fallback"):
    """Procedural 4-layer height-blended mossy cliff valley fallback reading `splat_moisture`/`splat_slope`."""
    import bpy

    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    a_moist = nt.nodes.new("ShaderNodeAttribute")
    a_moist.attribute_name = "splat_moisture"
    a_slope = nt.nodes.new("ShaderNodeAttribute")
    a_slope.attribute_name = "splat_slope"

    mix_moss = nt.nodes.new("ShaderNodeMix")
    mix_moss.data_type = "RGBA"
    nt.links.new(a_moist.outputs["Fac"], mix_moss.inputs[0])
    mix_moss.inputs[6].default_value = (0.14, 0.20, 0.11, 1.0)
    mix_moss.inputs[7].default_value = (0.07, 0.11, 0.08, 1.0)

    mr_sl = nt.nodes.new("ShaderNodeMapRange")
    mr_sl.clamp = True
    mr_sl.inputs["From Min"].default_value = 0.18
    mr_sl.inputs["From Max"].default_value = 0.45
    nt.links.new(a_slope.outputs["Fac"], mr_sl.inputs["Value"])

    mix_rock = nt.nodes.new("ShaderNodeMix")
    mix_rock.data_type = "RGBA"
    nt.links.new(mr_sl.outputs["Result"], mix_rock.inputs[0])
    nt.links.new(mix_moss.outputs[2], mix_rock.inputs[6])
    mix_rock.inputs[7].default_value = (0.26, 0.25, 0.23, 1.0)
    nt.links.new(mix_rock.outputs[2], bsdf.inputs["Base Color"])

    mr_r = nt.nodes.new("ShaderNodeMapRange")
    mr_r.clamp = True
    mr_r.inputs["From Min"].default_value = 0.0
    mr_r.inputs["From Max"].default_value = 1.0
    mr_r.inputs["To Min"].default_value = 0.72
    mr_r.inputs["To Max"].default_value = 0.22
    nt.links.new(a_moist.outputs["Fac"], mr_r.inputs["Value"])
    nt.links.new(mr_r.outputs["Result"], bsdf.inputs["Roughness"])
    return mat


def _resolve_mat(mats: dict[str, Any] | None, key: str, fallback_fn: Callable[[], Any]):
    if isinstance(mats, dict) and mats.get(key) is not None:
        return mats[key]
    return fallback_fn()


# ---------------------------------------------------------------------------
# Blender Terrain, Magma Floor, Basalt Outcrops, Grotto Arch & Caldera Builder
# ---------------------------------------------------------------------------


def _build_terrain_chunks(
    name: str,
    cfg: dict[str, Any],
    basalt_mat,
    collection,
) -> list[Any]:
    """Build smooth-shaded subdivided obsidian terrain split cleanly into <= 18,500-tri chunks."""
    import bmesh
    import bpy

    grid_cfg = cfg.get("grid") or {}
    half_ext = float(grid_cfg.get("half_extent", 112.0))
    total_cells = max(16, int(grid_cfg.get("cells", 168)))
    max_tris = min(MAX_TERRAIN_CHUNK_TRIS, max(1000, int(grid_cfg.get("max_chunk_tris", 18000))))

    # Determine chunk grid split so every chunk has <= max_tris triangles (2 tris per quad)
    max_quads_per_chunk = max(64, max_tris // 2)
    max_side_cells = max(8, int(math.floor(math.sqrt(max_quads_per_chunk))))
    n_chunks = max(1, int(math.ceil(total_cells / max_side_cells)))
    # Ensure exact integer cell division across chunks (zero boundary cracks!)
    step = (2.0 * half_ext) / total_cells

    # Pre-sample height grid once so shared chunk boundary edges have bit-identical Z
    zs: list[list[float]] = []
    for iy in range(total_cells + 1):
        y = -half_ext + iy * step
        row: list[float] = []
        for ix in range(total_cells + 1):
            x = -half_ext + ix * step
            row.append(sample_height(x, y, cfg))
        zs.append(row)

    # Partition [0..total_cells] into n_chunks contiguous cell ranges
    bounds: list[tuple[int, int]] = []
    for c in range(n_chunks):
        i0 = (c * total_cells) // n_chunks
        i1 = ((c + 1) * total_cells) // n_chunks
        bounds.append((i0, i1))

    terrain_objs = []
    for cy_idx, (iy0, iy1) in enumerate(bounds):
        for cx_idx, (ix0, ix1) in enumerate(bounds):
            chunk_name = (
                f"{name}_BasaltTerrain"
                if n_chunks == 1
                else f"{name}_BasaltTerrain_{cx_idx}_{cy_idx}"
            )
            bm = bmesh.new()
            nx = ix1 - ix0 + 1
            ny = iy1 - iy0 + 1
            verts_grid: list[list[Any]] = []
            for ly in range(ny):
                iy = iy0 + ly
                y = -half_ext + iy * step
                vrow = []
                for lx in range(nx):
                    ix = ix0 + lx
                    x = -half_ext + ix * step
                    vrow.append(bm.verts.new((x, y, zs[iy][ix])))
                verts_grid.append(vrow)

            for ly in range(ny - 1):
                for lx in range(nx - 1):
                    v00 = verts_grid[ly][lx]
                    v10 = verts_grid[ly][lx + 1]
                    v11 = verts_grid[ly + 1][lx + 1]
                    v01 = verts_grid[ly + 1][lx]
                    bm.faces.new((v00, v10, v11, v01))

            _ensure_upward_normals(bm)
            _assign_world_planar_uvs(bm)

            mesh = bpy.data.meshes.new(chunk_name)
            bm.to_mesh(mesh)
            bm.free()
            _set_smooth_shading(mesh)
            _write_terrain_splat_attributes(mesh, cfg)

            obj = bpy.data.objects.new(chunk_name, mesh)
            if basalt_mat is not None:
                obj.data.materials.append(basalt_mat)
            obj["v4_support_role"] = "terrain"
            _link_obj(obj, collection)
            terrain_objs.append(obj)

    return terrain_objs


def _build_magma_rift_floor(
    name: str,
    cfg: dict[str, Any],
    magma_mat,
    collection,
) -> list[Any]:
    """Build recessed glowing geothermal magma river/fissure floor mesh (excluded from solid support)."""
    import bmesh
    import bpy

    rift = cfg.get("rift") or {}
    if not rift.get("enabled", True) or not rift.get("points") or len(rift["points"]) < 2:
        return []

    seed = int(cfg.get("seed", 9042))
    pts = [(float(p[0]), float(p[1])) for p in rift["points"]]
    half_w = float(rift.get("half_width", 3.8))
    rim_w = float(rift.get("rim_width", 3.7))
    magma_z = float(rift.get("magma_z", -4.8))
    # Wide enough to tuck seamlessly beneath the sloped basalt canyon walls with zero gaps
    ribbon_half_w = half_w + rim_w * 0.56

    # Subdivide polyline finely (~1.8 studs per lengthwise step)
    dense_pts: list[tuple[float, float]] = []
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        seg_l = math.hypot(x1 - x0, y1 - y0)
        n_sub = max(2, int(math.ceil(seg_l / 1.8)))
        for k in range(n_sub):
            t = k / n_sub
            dense_pts.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    dense_pts.append(pts[-1])

    cross_segs = 8
    bm = bmesh.new()
    grid: list[list[Any]] = []
    n_pts = len(dense_pts)
    for i, (cx, cy) in enumerate(dense_pts):
        if i == 0:
            tx, ty = dense_pts[1][0] - cx, dense_pts[1][1] - cy
        elif i == n_pts - 1:
            tx, ty = cx - dense_pts[i - 1][0], cy - dense_pts[i - 1][1]
        else:
            tx = dense_pts[i + 1][0] - dense_pts[i - 1][0]
            ty = dense_pts[i + 1][1] - dense_pts[i - 1][1]
        tl = max(1e-6, math.hypot(tx, ty))
        nx, ny = -ty / tl, tx / tl  # perpendicular normal in XY

        row = []
        for j in range(cross_segs + 1):
            u = (j / cross_segs) * 2.0 - 1.0  # -1..+1
            px = cx + nx * (u * ribbon_half_w)
            py = cy + ny * (u * ribbon_half_w)
            # Gentle molten lava surface undulation
            dz = 0.08 * _fbm2(px * 0.25, py * 0.25, seed + 1301, octaves=2)
            row.append(bm.verts.new((px, py, magma_z + dz)))
        grid.append(row)

    for i in range(n_pts - 1):
        for j in range(cross_segs):
            bm.faces.new((grid[i][j], grid[i][j + 1], grid[i + 1][j + 1], grid[i + 1][j]))

    _ensure_upward_normals(bm)
    _assign_world_planar_uvs(bm)

    mesh_name = f"{name}_MagmaRiftFloor"
    mesh = bpy.data.meshes.new(mesh_name)
    bm.to_mesh(mesh)
    bm.free()
    _set_smooth_shading(mesh)

    obj = bpy.data.objects.new(mesh_name, mesh)
    if magma_mat is not None:
        obj.data.materials.append(magma_mat)
    # Explicitly excluded from solid walkable support (NO v4_support_role!)
    obj["v4_hazard_role"] = "magma"
    obj["v4_non_walkable"] = True
    _link_obj(obj, collection)
    return [obj]


def _add_hex_basalt_prism(
    bm,
    cx: float,
    cy: float,
    z_bot: float,
    z_top: float,
    radius: float,
    rot_z: float,
    tilt_x: float = 0.0,
    tilt_y: float = 0.0,
) -> None:
    """Append a single flat-topped, straight-sided hexagonal volcanic basalt prism with a beveled top crown rim."""
    from mathutils import Matrix, Vector

    h = max(0.35, z_top - z_bot)
    bevel_h = min(h * 0.16, max(0.08, radius * 0.16))
    r_bevel = radius * 0.84
    z_shoulder = z_top - bevel_h

    rot_mat = (
        Matrix.Rotation(tilt_x, 3, "X")
        @ Matrix.Rotation(tilt_y, 3, "Y")
        @ Matrix.Rotation(rot_z, 3, "Z")
    )

    def _pt(rad: float, ang: float, dz: float) -> Vector:
        local = Vector((math.cos(ang) * rad, math.sin(ang) * rad, dz))
        w = rot_mat @ local
        return Vector((cx + w.x, cy + w.y, z_bot + w.z))

    v_bot = []
    v_sh = []
    v_top = []
    for k in range(6):
        ang = (k / 6.0) * math.tau
        v_bot.append(bm.verts.new(_pt(radius, ang, 0.0)))
        v_sh.append(bm.verts.new(_pt(radius, ang, z_shoulder - z_bot)))
        v_top.append(bm.verts.new(_pt(r_bevel, ang, z_top - z_bot)))

    # Flat-shaded crisp basalt prism walls + beveled crown shoulder + flat basalt cleavage top cap
    created_faces = []
    for k in range(6):
        kn = (k + 1) % 6
        created_faces.append(bm.faces.new((v_bot[k], v_bot[kn], v_sh[kn], v_sh[k])))
        created_faces.append(bm.faces.new((v_sh[k], v_sh[kn], v_top[kn], v_top[k])))
    created_faces.append(bm.faces.new(tuple(v_top)))
    created_faces.append(bm.faces.new(tuple(reversed(v_bot))))
    for f in created_faces:
        f.smooth = False


def _add_basalt_column_cluster(
    bm,
    cx: float,
    cy: float,
    base_z: float,
    scale_xy: float,
    height: float,
    seed: int,
    max_cols: int = 11,
) -> None:
    """Append an authentic Giant's Causeway / Icelandic cluster of tightly packed stepped hexagonal basalt columns.

    Every prism is vertical and flat-topped with a beveled crown rim and crisp flat facets (zero stretched cones!).
    """
    # Axial hex lattice coordinates (q, r): center + ring-1 (6) + staggered ring-2 outer steps (6)
    hex_lattice = [
        (0, 0),
        (1, 0), (0, 1), (-1, 1), (-1, 0), (0, -1), (1, -1),
        (2, -1), (1, 1), (-1, 2), (-2, 1), (-1, -1), (1, -2),
    ]
    n_cols = min(len(hex_lattice), max(7, min(max_cols, 8 + int(_hash2(seed, 11, 77) * 5))))
    # Individual hexagonal column radius tightly packed on a true honeycomb lattice
    col_r = _clamp(scale_xy * 0.29, 0.55, 1.35)
    lattice_step = math.sqrt(3.0) * col_r * 1.015
    cluster_rot = _hash2(seed, 3, 19) * math.tau
    cr, sr = math.cos(cluster_rot), math.sin(cluster_rot)
    sink = 2.4

    for idx in range(n_cols):
        q, r_ax = hex_lattice[idx]
        lx = lattice_step * (q + 0.5 * r_ax)
        ly = lattice_step * (0.8660254 * r_ax)
        px = cx + lx * cr - ly * sr
        py = cy + lx * sr + ly * cr

        ring_dist = max(abs(q), abs(r_ax), abs(q + r_ax))
        # Stepped organ-pipe basalt heights: tall central core stepping down organically to outer colonnade steps
        u_h = _hash2(seed, idx, 59)
        if ring_dist == 0:
            h_frac = 0.90 + 0.14 * u_h
        elif ring_dist == 1:
            h_frac = 0.44 + 0.46 * u_h
        else:
            h_frac = 0.18 + 0.34 * u_h
        # Quantize subtly into geological cooling-joint steps for authentic stepped basalt organ silhouettes
        col_h = max(0.9, round((height * h_frac) / 0.45) * 0.45)

        r_var = col_r * (0.95 + 0.08 * _hash2(seed, idx, 41))
        # Very slight natural volcanic lean (<= 2.5 deg) — keeps columns crisp and architectural
        tilt_x = (_hash2(seed, idx, 71) - 0.5) * 0.045
        tilt_y = (_hash2(seed, idx, 83) - 0.5) * 0.045
        _add_hex_basalt_prism(
            bm,
            px,
            py,
            base_z - sink,
            base_z + col_h,
            radius=r_var,
            rot_z=cluster_rot + math.pi / 6.0,
            tilt_x=tilt_x,
            tilt_y=tilt_y,
        )


def _build_basalt_outcrops(
    name: str,
    cfg: dict[str, Any],
    basalt_mat,
    collection,
) -> list[Any]:
    """Build embedded clustered hexagonal volcanic basalt columns across caldera flanks (clear of pads/paths/bridge)."""
    import bmesh
    import bpy

    oc_cfg = cfg.get("outcrops") or {}
    if not oc_cfg.get("enabled", True):
        return []

    seed = int(cfg.get("seed", 9042))
    target_count = int(oc_cfg.get("count", 28))
    min_r = float(oc_cfg.get("min_radius", 24.0))
    max_r = float(oc_cfg.get("max_radius", 84.0))
    bc = (cfg.get("rift") or {}).get("bridge_crossing") or {}
    bc_c = bc.get("center") or [27.5, -16.0, 0.8]
    gcfg = cfg.get("grotto") or {}
    gpad = get_pad_by_name(str(gcfg.get("pad_name", "crystal_grotto")), cfg)

    bm = bmesh.new()
    placed = 0
    attempt = 0
    placed_pts: list[tuple[float, float]] = []

    # Curated hero Giant's Causeway basalt column formations flanking the magma rift & caldera sightlines
    curated_clusters = [
        # Right foreground rim south of Crystal Grotto (replaces smooth cone with stepped hexagonal columns!)
        (36.2, -29.2, 2.5, 5.8, 10),
        (42.5, -31.8, 2.7, 6.4, 11),
        # Magma rift canyon shoulders (north & south of bridge)
        (17.5, -35.5, 2.4, 5.2, 10),
        (18.5, -2.5, 2.5, 5.6, 10),
        (38.0, 3.5, 2.8, 6.8, 11),
        # Framing flanks behind Bio-Dome & Cantina
        (-28.0, 37.5, 3.2, 8.2, 11),
        (22.5, 42.0, 3.2, 8.6, 11),
        (-47.5, -15.0, 3.0, 7.6, 11),
    ]
    for ci, (cpx, cpy, csc, ch, cmax) in enumerate(curated_clusters):
        bz = sample_height(cpx, cpy, cfg)
        _add_basalt_column_cluster(bm, cpx, cpy, bz, csc, ch, seed + 2000 + ci * 43, max_cols=cmax)
        placed_pts.append((cpx, cpy))
        placed += 1

    while placed < target_count and attempt < target_count * 14:
        attempt += 1
        u1 = _hash2(attempt, 17, seed + 501)
        u2 = _hash2(attempt, 31, seed + 509)
        u3 = _hash2(attempt, 47, seed + 521)
        ang = u1 * math.tau
        rad = min_r + (max_r - min_r) * (u2 ** 0.85)
        px = math.cos(ang) * rad
        py = math.sin(ang) * rad

        # Keep pads, paths, magma rift interior, bridgehead approaches, and grotto opening completely clear
        if is_point_on_pad(px, py, cfg, margin=4.5) is not None:
            continue
        if _is_point_on_any_path(px, py, cfg, margin=3.2):
            continue
        rinfo = sample_rift_info(px, py, cfg)
        if rinfo["enabled"] and rinfo["dist"] < 9.5:
            continue
        if math.hypot(px - float(bc_c[0]), py - float(bc_c[1])) < 14.5:
            continue
        # Keep clear of Crystal Grotto Arch footprint & hero panorama sightline corridor
        if gpad is not None:
            gcx, gcy = float(gpad["cx"]), float(gpad["cy"])
            grx, gry = float(gpad["rx"]) + 5.5, float(gpad["ry"]) + 6.5
            if abs(px - gcx) <= grx and abs(py - gcy) <= gry:
                continue
        # Keep foreground panorama camera [44, -48] -> [8, 12] sightline open
        if 22.0 <= px <= 50.0 and -52.0 <= py <= -26.0:
            continue
        # Avoid crowding outcrops on top of each other
        if any(math.hypot(px - ox, py - oy) < 8.5 for ox, oy in placed_pts):
            continue

        bz = sample_height(px, py, cfg)
        scale_xy = 2.2 + 2.2 * u3
        height = 3.2 + 5.6 * _hash2(attempt, 73, seed + 547)
        if rad > 55.0:
            scale_xy *= 1.25
            height *= 1.45

        _add_basalt_column_cluster(bm, px, py, bz, scale_xy, height, seed + attempt * 37, max_cols=11)
        placed_pts.append((px, py))
        placed += 1

    if len(bm.verts) == 0:
        bm.free()
        return []

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    _assign_world_box_uvs(bm)

    mesh_name = f"{name}_BasaltOutcrops"
    mesh = bpy.data.meshes.new(mesh_name)
    bm.to_mesh(mesh)
    bm.free()
    # Keep crisp flat-faceted hexagonal basalt column normals (do NOT overwrite with smooth shading!)
    mesh.update()

    obj = bpy.data.objects.new(mesh_name, mesh)
    if basalt_mat is not None:
        obj.data.materials.append(basalt_mat)
    obj["v4_terrain_feature"] = "basalt_outcrops"
    _link_obj(obj, collection)
    return [obj]


def _build_crystal_grotto_arch(
    name: str,
    cfg: dict[str, Any],
    basalt_mat,
    collection,
) -> tuple[list[Any], dict[str, Any]]:
    """Build natural walkable sculpted basalt rock-arch cavern framing the Bioluminescent Crystal Cavern pad.

    Guarantees a generous unobstructed walkable entrance opening (`clear_width >= 10` studs,
    `clear_height >= 11` studs — default `13.0` wide x `13.0` high) opening West toward the Magma Rift Bridge!
    """
    import bmesh
    import bpy

    gcfg = cfg.get("grotto") or {}
    pad_name = str(gcfg.get("pad_name", "crystal_grotto"))
    pad = get_pad_by_name(pad_name, cfg)
    if pad is None:
        pad = {"name": "crystal_grotto", "cx": 47.0, "cy": -16.0, "rx": 10.5, "ry": 10.5, "z": 0.8, "blend": 5.5}

    clear_w = max(10.5, float(gcfg.get("clear_width", 13.0)))
    clear_h = max(11.5, float(gcfg.get("clear_height", 13.0)))
    cx = float(pad["cx"])
    cy = float(pad["cy"])
    rx = float(pad["rx"])
    ry = float(pad["ry"])
    fz = float(pad["z"])

    opening_x = float(gcfg.get("opening_x", cx - rx + 1.5))
    arch_depth = float(gcfg.get("arch_depth", 4.8))
    vault_back_x = float(gcfg.get("vault_back_x", cx + rx + 1.3))

    grotto_info = copy.deepcopy(pad)
    grotto_info["arch_opening"] = {
        "x": opening_x,
        "center_y": cy,
        "floor_z": fz,
        "clear_width": clear_w,
        "clear_height": clear_h,
        "facing": "-X",
        "vault_back_x": vault_back_x,
    }

    if not gcfg.get("enabled", True):
        return [], grotto_info

    seed = int(cfg.get("seed", 9042))
    bm = bmesh.new()

    def _add_rock_arch_ring(
        x_stations: list[float],
        inner_ry_fn: Callable[[float], float],
        inner_h_fn: Callable[[float], float],
        thick_fn: Callable[[float, float], float],
        theta_min: float = -0.18,
        theta_max: float = math.pi + 0.18,
        n_theta: int = 24,
        noise_seed: int = 100,
    ) -> None:
        """Create a closed thick sculpted volcanic rock shell swept along `x_stations` over arch angle `theta`."""
        inner_grid: list[list[Any]] = []
        outer_grid: list[list[Any]] = []
        nx_st = len(x_stations)

        for ix, xv in enumerate(x_stations):
            u_x = ix / max(1, nx_st - 1)
            ry_in = inner_ry_fn(u_x)
            h_in = inner_h_fn(u_x)
            row_in = []
            row_out = []
            for it in range(n_theta + 1):
                th = theta_min + (theta_max - theta_min) * (it / n_theta)
                # Arch angle: th=0 -> +Y base, th=pi/2 -> top crown, th=pi -> -Y base
                ct = math.cos(th)
                st = math.sin(th)
                # Slightly pointed natural volcanic gothic/catenary arch profile
                arch_z = st if st >= 0.0 else st * 1.45
                py_in = cy + ct * ry_in
                pz_in = fz + arch_z * h_in
                # Only outward-biased organic crag displacement on inner surface (NEVER shrinks clearance!)
                crag_in = max(0.0, _fbm2(xv * 0.24, th * 2.2, seed + noise_seed, octaves=3)) * 0.65
                py_in += ct * crag_in
                pz_in += max(0.0, st) * crag_in

                thick = thick_fn(u_x, th)
                crag_out = (0.68 + 0.52 * _ridged_fbm2(xv * 0.24, th * 3.1, seed + noise_seed + 41, octaves=3))
                t_eff = thick * crag_out
                # Subtle stepped volcanic strata ledges on the outer arch flank (eliminates smooth bulbous cone!)
                strata_step = 0.28 * math.sin(pz_in * 1.45)
                py_out = py_in + ct * (t_eff + strata_step)
                pz_out = pz_in + (st if st >= 0.0 else -0.35) * t_eff
                # Anchor outer skirts firmly underground below Z = fz - 2.6
                if st < 0.02:
                    pz_in = min(pz_in, fz - 2.4)
                    pz_out = min(pz_out, fz - 3.2)

                row_in.append(bm.verts.new((xv, py_in, pz_in)))
                row_out.append(bm.verts.new((xv, py_out, pz_out)))
            inner_grid.append(row_in)
            outer_grid.append(row_out)

        # Smooth-shaded sculpted volcanic rock arch shell (receives 2K triplanar rock displacement cleanly;
        # crisp hexagonal Giant's Causeway basalt columns flank the entrance & sides with sharp flat facets!)
        for ix in range(nx_st - 1):
            for it in range(n_theta):
                f_in = bm.faces.new((
                    inner_grid[ix][it],
                    inner_grid[ix + 1][it],
                    inner_grid[ix + 1][it + 1],
                    inner_grid[ix][it + 1],
                ))
                f_in.smooth = True
                f_out = bm.faces.new((
                    outer_grid[ix][it],
                    outer_grid[ix][it + 1],
                    outer_grid[ix + 1][it + 1],
                    outer_grid[ix + 1][it],
                ))
                f_out.smooth = True
            # Close footing undersides
            bm.faces.new((inner_grid[ix][0], outer_grid[ix][0], outer_grid[ix + 1][0], inner_grid[ix + 1][0])).smooth = True
            bm.faces.new((inner_grid[ix][-1], inner_grid[ix + 1][-1], outer_grid[ix + 1][-1], outer_grid[ix][-1])).smooth = True

        # Close front (ix=0) and back (ix=-1) arch thickness faces
        for it in range(n_theta):
            bm.faces.new((inner_grid[0][it], inner_grid[0][it + 1], outer_grid[0][it + 1], outer_grid[0][it])).smooth = True
            bm.faces.new((inner_grid[-1][it], outer_grid[-1][it], outer_grid[-1][it + 1], inner_grid[-1][it + 1])).smooth = True

    # 1. Monumental Front Basalt Entrance Arch (opening West toward Magma Rift Bridge)
    ry_open = 0.5 * clear_w + 0.35  # 6.85 -> 13.7 stud inner base width (> 13.0 clear!)
    h_open = clear_h + 0.45         # 13.45 stud apex height (> 13.0 clear!)
    x_front = [opening_x + (arch_depth * i / 6.0) for i in range(7)]
    _add_rock_arch_ring(
        x_stations=x_front,
        inner_ry_fn=lambda u: ry_open + 1.8 * (u ** 1.3),
        inner_h_fn=lambda u: h_open + 1.2 * math.sin(u * math.pi),
        thick_fn=lambda u, th: 1.75 + 0.65 * (1.0 - abs(math.sin(th))) + 0.45 * math.sin(u * math.pi),
        n_theta=26,
        noise_seed=801,
    )

    # 2. Rear Cavern Overhanging Vault Arch & Natural Back-Wall Enclosure (frames pad perimeter cleanly)
    x_rear_start = opening_x + arch_depth + 3.8  # leaves dramatic central skylight chasm!
    x_rear = [x_rear_start + ((vault_back_x - x_rear_start) * i / 7.0) for i in range(8)]
    _add_rock_arch_ring(
        x_stations=x_rear,
        inner_ry_fn=lambda u: max(ry + 0.6, ry_open + 2.4) * (1.0 - 0.14 * (u ** 1.6)),
        inner_h_fn=lambda u: (h_open + 2.0) * (1.0 - 0.22 * (u ** 1.8)),
        thick_fn=lambda u, th: 2.8 + 1.4 * u + 0.9 * (1.0 - abs(math.sin(th))),
        n_theta=26,
        noise_seed=853,
    )

    # 3. Clustered Giant's Causeway Hexagonal Basalt Column Buttresses along North/South flanks (crisp flat facets!)
    # Wrap the entrance pier cheeks directly in stepped hexagonal basalt organs so 01_panorama sees crisp columns!
    for side_sign in (-1.0, 1.0):
        # Hero entrance cheek hexagonal colonnade hugging the front arch pier
        cheek_x = opening_x + 1.4
        cheek_y = cy + side_sign * (ry_open + 1.6)
        _add_basalt_column_cluster(
            bm,
            cheek_x,
            cheek_y,
            min(sample_height(cheek_x, cheek_y, cfg), fz),
            scale_xy=2.5,
            height=7.4 if side_sign < 0 else 8.8,
            seed=seed + 880 + (0 if side_sign > 0 else 37),
            max_cols=11,
        )
        y_base = cy + side_sign * (ry + 0.9)
        for k in range(5):
            px = opening_x + 2.8 + k * 4.0
            py = y_base + side_sign * (0.4 + 0.5 * math.sin(k * 1.1))
            bz = sample_height(px, py, cfg)
            h_col = (5.8 + 2.6 * math.sin(k * 0.85)) if (side_sign < 0 and k < 2) else (7.8 + 2.8 * math.sin(k * 0.8))
            _add_basalt_column_cluster(
                bm,
                px,
                py,
                min(bz, fz),
                scale_xy=2.2,
                height=h_col,
                seed=seed + 900 + k * 23 + (0 if side_sign > 0 else 50),
                max_cols=9,
            )

    # 4. Dramatic Stepped Hexagonal Basalt Back-Wall Colonnade closing the East rear of the cavern
    for k in range(7):
        u = (k / 6.0) * 2.0 - 1.0  # -1..+1
        py = cy + u * (ry + 0.5)
        px = vault_back_x + 0.8 + 1.4 * (1.0 - u * u)
        _add_basalt_column_cluster(
            bm,
            px,
            py,
            fz,
            scale_xy=2.6,
            height=10.5 + 4.2 * (1.0 - abs(u)),
            seed=seed + 1020 + k * 31,
            max_cols=9,
        )

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    _assign_world_box_uvs(bm)

    mesh_name = f"{name}_CrystalGrottoArch"
    mesh = bpy.data.meshes.new(mesh_name)
    bm.to_mesh(mesh)
    bm.free()
    # Preserve mixed smooth arch vault + razor-sharp flat-shaded hexagonal basalt column buttresses!
    mesh.update()

    obj = bpy.data.objects.new(mesh_name, mesh)
    if basalt_mat is not None:
        obj.data.materials.append(basalt_mat)
    obj["v4_grotto_role"] = "arch"
    _link_obj(obj, collection)
    return [obj], grotto_info


def _build_ring3_caldera_mountains(
    name: str,
    cfg: dict[str, Any],
    basalt_mat,
    collection,
) -> list[Any]:
    """Build Ring-3 360-degree high-detail stratified volcanic caldera mountain ring split cleanly into <= 18,500-tri chunks."""
    import bmesh
    import bpy

    basin = cfg.get("basin") or {}
    r_inner = max(86.0, float((cfg.get("grid") or {}).get("half_extent", 112.0)) - 14.0)
    r_outer = max(305.0, float(basin.get("mountain_outer_r", 325.0)) + 28.0)

    # High-detail 384 angular x 44 radial mesh split into 4 seamless azimuthal chunks (8,448 tris/chunk <= 18,500!)
    n_sectors = 4
    ang_per_sector = 96
    n_ang_total = n_sectors * ang_per_sector
    n_rad = 44

    # Pre-sample full polar ring grid once so azimuthal sector seams share bit-identical coordinates
    ring_coords: list[list[tuple[float, float, float]]] = []
    for ir in range(n_rad + 1):
        u = ir / n_rad
        rad = r_inner + (r_outer - r_inner) * (u ** 1.12)
        row: list[tuple[float, float, float]] = []
        for ia in range(n_ang_total):
            ang = (ia / n_ang_total) * math.tau
            px = math.cos(ang) * rad
            py = math.sin(ang) * rad
            if ir == 0:
                # Tuck inner edge seamlessly beneath outer rim of BasaltTerrain
                pz = sample_height(px, py, cfg) - 2.2
            elif ir == n_rad:
                # Plunge outer skirt below horizon so zero underside light leaks
                pz = -26.0
            else:
                pz = sample_height(px, py, cfg)
            row.append((px, py, pz))
        ring_coords.append(row)

    mountain_objs = []
    for sec in range(n_sectors):
        ia0 = sec * ang_per_sector
        bm = bmesh.new()
        rings: list[list[Any]] = []
        for ir in range(n_rad + 1):
            vrow = []
            for k in range(ang_per_sector + 1):
                ia = (ia0 + k) % n_ang_total
                vrow.append(bm.verts.new(ring_coords[ir][ia]))
            rings.append(vrow)

        for ir in range(n_rad):
            for k in range(ang_per_sector):
                bm.faces.new((
                    rings[ir][k],
                    rings[ir + 1][k],
                    rings[ir + 1][k + 1],
                    rings[ir][k + 1],
                ))

        _ensure_upward_normals(bm)
        # World-space box UVs prevent cliff-wall stretching and work seamlessly with 2K scanned rock displacement!
        _assign_world_box_uvs(bm)

        mesh_name = f"{name}_CalderaMountains_{sec}"
        mesh = bpy.data.meshes.new(mesh_name)
        bm.to_mesh(mesh)
        bm.free()
        _set_smooth_shading(mesh)
        _write_terrain_splat_attributes(mesh, cfg)

        obj = bpy.data.objects.new(mesh_name, mesh)
        if basalt_mat is not None:
            obj.data.materials.append(basalt_mat)
        obj["v4_horizon_ring"] = "ring3_caldera"
        _link_obj(obj, collection)
        mountain_objs.append(obj)

    return mountain_objs


def _build_reflecting_pool_water(
    name: str,
    cfg: dict[str, Any],
    water_mat,
    collection,
) -> list[Any]:
    """Build shimmering reflecting pool water mesh at `water_z` (excluded from solid walkable support)."""
    import bmesh
    import bpy

    pool = cfg.get("waterfall_pool") or {}
    if not isinstance(pool, dict) or not pool.get("enabled", False):
        return []

    cx = float(pool.get("cx", 18.0))
    cy = float(pool.get("cy", -15.0))
    rx = max(1.0, float(pool.get("rx", 12.5)))
    ry = max(1.0, float(pool.get("ry", 10.5)))
    water_z = float(pool.get("water_z", 0.0))
    blend = max(0.5, float(pool.get("blend", 4.2)))
    # Tuck water sheet edges cleanly beneath the sloped wet pebble shore (zero gaps!)
    ext_rx = rx + blend * 0.58
    ext_ry = ry + blend * 0.58

    n_ang = 56
    n_rad = 14
    bm = bmesh.new()
    v_center = bm.verts.new((cx, cy, water_z))
    rings: list[list[Any]] = []
    for ir in range(1, n_rad + 1):
        u = ir / n_rad
        row = []
        for ia in range(n_ang):
            ang = (ia / n_ang) * math.tau
            px = cx + math.cos(ang) * ext_rx * u
            py = cy + math.sin(ang) * ext_ry * u
            row.append(bm.verts.new((px, py, water_z)))
        rings.append(row)

    for ia in range(n_ang):
        ian = (ia + 1) % n_ang
        bm.faces.new((v_center, rings[0][ia], rings[0][ian]))
    for ir in range(n_rad - 1):
        for ia in range(n_ang):
            ian = (ia + 1) % n_ang
            bm.faces.new((rings[ir][ia], rings[ir + 1][ia], rings[ir + 1][ian], rings[ir][ian]))

    _ensure_upward_normals(bm)
    _assign_world_planar_uvs(bm)

    mesh_name = f"{name}_ReflectingPoolWater"
    mesh = bpy.data.meshes.new(mesh_name)
    bm.to_mesh(mesh)
    bm.free()
    _set_smooth_shading(mesh)

    obj = bpy.data.objects.new(mesh_name, mesh)
    if water_mat is not None:
        obj.data.materials.append(water_mat)
    # Explicitly excluded from solid walkable support (NO v4_support_role!)
    obj["v4_water"] = True
    obj["v4_non_walkable"] = True
    _link_obj(obj, collection)
    return [obj]


def build_cascading_waterfall(
    name: str,
    p_top: list[float] | tuple[float, float, float],
    p_bottom: list[float] | tuple[float, float, float],
    width: float,
    mats: dict[str, Any] | None,
    collection,
) -> list[Any]:
    """Build a graceful parabolic arched translucent foaming waterfall curtain + splash mist ring (`<= 4,500` tris).

    Args:
        name: Prefix for created waterfall objects (`{name}_WaterfallCurtain`, `{name}_WaterfallSplashMist`).
        p_top: `[x, y, z]` top stone aqueduct spout lip center.
        p_bottom: `[x, y, z]` bottom impact center at the reflecting pool water surface.
        width: Water sheet width at the top lip (flares gracefully downward as it cascades).
        mats: Optional materials dict resolving `waterfall_foam_water` / `v4_waterfall_foam_water` (auto fallback).
        collection: Target `bpy.types.Collection` (or `None` for active scene root).

    Returns:
        List of smooth-shaded `bpy.types.Object` meshes tagged `obj["v4_water"] = True`.
    """
    import bmesh
    import bpy

    x0, y0, z0 = float(p_top[0]), float(p_top[1]), float(p_top[2])
    x1, y1, z1 = float(p_bottom[0]), float(p_bottom[1]), float(p_bottom[2])
    w_top = max(0.6, float(width))

    dx, dy = x1 - x0, y1 - y0
    horiz_dist = math.hypot(dx, dy)
    if horiz_dist > 1e-4:
        fx, fy = dx / horiz_dist, dy / horiz_dist
    else:
        fx, fy = 1.0, 0.0
    # Transverse horizontal unit vector across curtain width
    rx, ry = -fy, fx
    drop_h = max(0.5, z0 - z1)
    # Slightly tuck bottom edge below pool surface so zero air gap appears at impact!
    z_end = z1 - 0.35

    foam_mat = None
    if isinstance(mats, dict):
        foam_mat = mats.get("waterfall_foam_water") or mats.get("v4_waterfall_foam_water")
    if foam_mat is None:
        foam_mat = _ensure_fallback_waterfall_mat()

    created: list[Any] = []

    # 1. Dual-veil parabolic arched foaming waterfall curtain (~2,016 tris)
    n_u = 24
    n_v = 21
    bm_curt = bmesh.new()
    uv_layer = bm_curt.loops.layers.uv.verify()

    for layer_idx, (fwd_off, amp_scale, w_mul) in enumerate(((0.0, 0.14, 1.0), (0.28, 0.22, 1.06))):
        grid: list[list[Any]] = []
        uvs: list[list[tuple[float, float]]] = []
        for iv in range(n_v + 1):
            v = iv / n_v
            # Smooth ballistic parabolic trajectory: horizontal launch eases gently while gravity accelerates Z!
            arc_h = horiz_dist * (v ** 0.78)
            arc_z = z0 + (z_end - z0) * (v ** 1.62)
            # Gentle widening flare as water ribbons break into spray near pool surface
            cur_w = w_top * w_mul * (1.0 + 0.32 * (v ** 1.4))
            row = []
            uv_row = []
            for iu in range(n_u + 1):
                u = iu / n_u
                u_s = u * 2.0 - 1.0  # -1..+1
                # Organic rushing flute ripples along the curtain width
                flute = (
                    math.sin(u * math.tau * 3.0 + v * 5.0 + layer_idx * 1.3) * 0.55
                    + math.cos(u * math.tau * 7.0 - v * 3.5) * 0.28
                ) * amp_scale * (0.35 + 0.65 * v)
                # Slightly round curtain edges inward for a realistic volumetric water ribbon
                edge_curve = -0.22 * (u_s * u_s) * (0.4 + 0.6 * v)
                px = x0 + fx * (arc_h + fwd_off + flute + edge_curve) + rx * (u_s * 0.5 * cur_w)
                py = y0 + fy * (arc_h + fwd_off + flute + edge_curve) + ry * (u_s * 0.5 * cur_w)
                pz = arc_z + 0.08 * math.sin(u * math.tau * 4.0) * (1.0 - v)
                row.append(bm_curt.verts.new((px, py, pz)))
                uv_row.append((u, v * max(1.0, drop_h / max(1.0, w_top))))
            grid.append(row)
            uvs.append(uv_row)

        for iv in range(n_v):
            for iu in range(n_u):
                f = bm_curt.faces.new((
                    grid[iv][iu],
                    grid[iv][iu + 1],
                    grid[iv + 1][iu + 1],
                    grid[iv + 1][iu],
                ))
                f.smooth = True
                f_uvs = (uvs[iv][iu], uvs[iv][iu + 1], uvs[iv + 1][iu + 1], uvs[iv + 1][iu])
                for lp, uv_co in zip(f.loops, f_uvs):
                    lp[uv_layer].uv = uv_co

    bmesh.ops.recalc_face_normals(bm_curt, faces=bm_curt.faces)
    mesh_c = bpy.data.meshes.new(f"{name}_WaterfallCurtain")
    bm_curt.to_mesh(mesh_c)
    bm_curt.free()
    _set_smooth_shading(mesh_c)

    obj_c = bpy.data.objects.new(f"{name}_WaterfallCurtain", mesh_c)
    obj_c.data.materials.append(foam_mat)
    obj_c["v4_water"] = True
    obj_c["v4_non_walkable"] = True
    try:
        obj_c.visible_shadow = False
    except Exception:
        pass
    _link_obj(obj_c, collection)
    created.append(obj_c)

    # 2. Sculpted foaming splash mist collar ring at pool impact (`p_bottom.z`, ~768 tris)
    bm_sp = bmesh.new()
    uv_sp = bm_sp.loops.layers.uv.verify()
    n_ang = 32
    n_r = 10
    r_core_x = max(1.1, w_top * 0.34)
    r_core_y = max(1.6, w_top * 0.72)
    r_outer_mul = 2.45

    sp_rings: list[list[Any]] = []
    sp_uvs: list[list[tuple[float, float]]] = []
    for ir in range(n_r + 1):
        t = ir / n_r  # 0 inner plunge -> 1 outer fading foam ripple
        scale_r = 0.28 + (r_outer_mul - 0.28) * t
        # Billowing crest right around the plunge zone (t ~ 0.28), tapering smoothly flat onto pool surface at t=1
        crest_h = 1.05 * math.exp(-((t - 0.26) / 0.24) ** 2)
        row = []
        uv_row = []
        for ia in range(n_ang):
            ang = (ia / n_ang) * math.tau
            ca, sa = math.cos(ang), math.sin(ang)
            billow = 1.0 + 0.26 * math.sin(ang * 5.0 + t * 4.0) + 0.14 * math.cos(ang * 9.0)
            # Orient splash ellipse with waterfall flow direction (fx, fy) and width axis (rx, ry)
            lx = ca * r_core_x * scale_r * (1.0 + 0.14 * math.sin(ang * 4.0))
            ly = sa * r_core_y * scale_r * (1.0 + 0.12 * math.cos(ang * 3.0))
            px = x1 + fx * lx + rx * ly
            py = y1 + fy * lx + ry * ly
            pz = z1 + 0.04 + crest_h * billow * (1.0 - 0.85 * (t ** 2))
            if ir == n_r:
                pz = z1 + 0.02
            row.append(bm_sp.verts.new((px, py, pz)))
            uv_row.append((ia / n_ang, t))
        sp_rings.append(row)
        sp_uvs.append(uv_row)

    for ir in range(n_r):
        for ia in range(n_ang):
            ian = (ia + 1) % n_ang
            f = bm_sp.faces.new((
                sp_rings[ir][ia],
                sp_rings[ir + 1][ia],
                sp_rings[ir + 1][ian],
                sp_rings[ir][ian],
            ))
            f.smooth = True
            u_next = 1.0 if ian == 0 else sp_uvs[ir][ian][0]
            f_uvs = (
                sp_uvs[ir][ia],
                sp_uvs[ir + 1][ia],
                (u_next, sp_uvs[ir + 1][ian][1]),
                (u_next, sp_uvs[ir][ian][1]),
            )
            for lp, uv_co in zip(f.loops, f_uvs):
                lp[uv_sp].uv = uv_co

    _ensure_upward_normals(bm_sp)
    mesh_sp = bpy.data.meshes.new(f"{name}_WaterfallSplashMist")
    bm_sp.to_mesh(mesh_sp)
    bm_sp.free()
    _set_smooth_shading(mesh_sp)

    obj_sp = bpy.data.objects.new(f"{name}_WaterfallSplashMist", mesh_sp)
    obj_sp.data.materials.append(foam_mat)
    obj_sp["v4_water"] = True
    obj_sp["v4_non_walkable"] = True
    try:
        obj_sp.visible_shadow = False
    except Exception:
        pass
    _link_obj(obj_sp, collection)
    created.append(obj_sp)

    return created


def build_biome_terrain(
    name: str,
    config: dict[str, Any] | None,
    mats: dict[str, Any] | None,
    collection,
) -> dict[str, Any]:
    """Biome-aware World v4.5 terrain builder supporting both `dark_exoplanet` and `gothic_cliff_valley`.

    Automatically writes `splat_moisture`, `splat_slope`, and `splat_elevation` vertex attributes onto every
    terrain and mountain chunk (`<= 18,500` tris/chunk, `v4_support_role="terrain"` on walkable chunks), and
    builds the shimmering `ReflectingPoolWater` plane when `config["waterfall_pool"]["enabled"]` is true.
    """
    cfg = merge_terrain_config(config)
    profile = str(cfg.get("biome_profile") or "").strip().lower()
    if profile == "gothic_cliff_valley":
        terrain_mat = None
        if isinstance(mats, dict):
            terrain_mat = (
                mats.get("gothic_valley_terrain")
                or mats.get("v4_gothic_valley_terrain")
                or mats.get("gothic_limestone_mossy")
                or mats.get("obsidian_basalt_terrain")
            )
        if terrain_mat is None:
            terrain_mat = _ensure_fallback_valley_mat()
        water_mat = None
        if isinstance(mats, dict):
            water_mat = mats.get("aqueduct_pool_water") or mats.get("v4_aqueduct_pool_water")
        if water_mat is None:
            water_mat = _ensure_fallback_pool_water_mat()
    else:
        terrain_mat = _resolve_mat(mats, "obsidian_basalt_terrain", _ensure_fallback_basalt_mat)
        water_mat = _resolve_mat(mats, "aqueduct_pool_water", _ensure_fallback_pool_water_mat)

    magma_mat = _resolve_mat(mats, "magma_fissure_glow", _ensure_fallback_magma_mat)

    terrain_objs = _build_terrain_chunks(name, cfg, terrain_mat, collection)
    magma_objs = _build_magma_rift_floor(name, cfg, magma_mat, collection)
    water_objs = _build_reflecting_pool_water(name, cfg, water_mat, collection)
    outcrop_objs = _build_basalt_outcrops(name, cfg, terrain_mat, collection)
    grotto_objs, grotto_pad = _build_crystal_grotto_arch(name, cfg, terrain_mat, collection)
    mountain_objs = _build_ring3_caldera_mountains(name, cfg, terrain_mat, collection)

    all_objs = terrain_objs + magma_objs + water_objs + outcrop_objs + grotto_objs + mountain_objs
    bound_cfg = copy.deepcopy(cfg)
    bound_cfg["_merged"] = True

    def _bound_sample_height(x: float, y: float) -> float:
        return sample_height(x, y, bound_cfg)

    def _bound_sample_splat(x: float, y: float) -> tuple[float, float, float]:
        return sample_splat_channels(x, y, bound_cfg)

    public_cfg = {k: v for k, v in bound_cfg.items() if k != "_merged"}

    return {
        "objects": all_objs,
        "terrain_objs": terrain_objs,
        "magma_objs": magma_objs,
        "water_objs": water_objs,
        "outcrop_objs": outcrop_objs,
        "grotto_objs": grotto_objs,
        "mountain_objs": mountain_objs,
        "grotto_pad": grotto_pad,
        "bridge_crossing": copy.deepcopy((cfg.get("rift") or {}).get("bridge_crossing") or {}),
        "terraces": copy.deepcopy(cfg.get("terraces") or []),
        "pool_info": copy.deepcopy(cfg.get("waterfall_pool") or {}),
        "aqueduct": copy.deepcopy(cfg.get("aqueduct") or {}),
        "config": public_cfg,
        "sample_height": _bound_sample_height,
        "sample_splat_channels": _bound_sample_splat,
    }


def build_planetary_terrain(
    name: str,
    config: dict[str, Any] | None,
    mats: dict[str, Any] | None,
    collection,
) -> dict[str, Any]:
    """Build sculpted terrain, magma rift / reflecting pool, outcrops/grotto & Ring-3 mountains.

    Delegates cleanly to `build_biome_terrain(...)` while remaining 100% backward-compatible with
    all existing `Erebus-9: Obsidian Rift Colony` callers and tests.
    """
    return build_biome_terrain(name, config, mats, collection)


# ---------------------------------------------------------------------------
# 3D Planetary Sky Backdrop Builder (Ringed Gas Giant + Moon + Starfield)
# ---------------------------------------------------------------------------


def _sky_spherical_to_xyz(distance: float, azimuth_deg: float, elevation_deg: float) -> tuple[float, float, float]:
    """Convert `(distance, azimuth_deg_east_of_north, elevation_deg)` -> Blender `(x, y, z)`."""
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    horiz = distance * math.cos(el)
    return (horiz * math.sin(az), horiz * math.cos(az), distance * math.sin(el))


def _normalize3(v: list[float] | tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    l = math.sqrt(x * x + y * y + z * z)
    if l < 1e-8:
        return (0.62, 0.34, 0.706)
    return (x / l, y / l, z / l)


def _make_gas_giant_material(name: str, sun_dir: tuple[float, float, float]):
    """Procedural banded turquoise-slate-indigo turbulent gas giant with eclipsed nightside & sunlit crescent limb."""
    import bpy

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 1.65
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    geom = nt.nodes.new("ShaderNodeNewGeometry")

    # 1. Turbulent atmospheric band distortion using Object coords
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Object"], sep.inputs["Vector"])

    # Stretch noise horizontally into sweeping equatorial jet streams
    mp_jet = nt.nodes.new("ShaderNodeMapping")
    mp_jet.inputs["Scale"].default_value = (0.014, 0.014, 0.055)
    nt.links.new(tc.outputs["Object"], mp_jet.inputs["Vector"])

    n_jet = nt.nodes.new("ShaderNodeTexNoise")
    n_jet.inputs["Scale"].default_value = 2.6
    n_jet.inputs["Detail"].default_value = 10.0
    n_jet.inputs["Roughness"].default_value = 0.62
    n_jet.inputs["Distortion"].default_value = 1.45
    nt.links.new(mp_jet.outputs["Vector"], n_jet.inputs["Vector"])

    n_eddy = nt.nodes.new("ShaderNodeTexNoise")
    n_eddy.inputs["Scale"].default_value = 0.032
    n_eddy.inputs["Detail"].default_value = 8.0
    n_eddy.inputs["Roughness"].default_value = 0.58
    n_eddy.inputs["Distortion"].default_value = 0.9
    nt.links.new(tc.outputs["Object"], n_eddy.inputs["Vector"])

    # Latitude coordinate warped by jet turbulence -> [0..1]
    lat_scale = nt.nodes.new("ShaderNodeMath")
    lat_scale.operation = "MULTIPLY"
    lat_scale.inputs[1].default_value = 0.0042
    nt.links.new(sep.outputs["Z"], lat_scale.inputs[0])

    lat_bias = nt.nodes.new("ShaderNodeMath")
    lat_bias.operation = "ADD"
    lat_bias.inputs[1].default_value = 0.5
    nt.links.new(lat_scale.outputs["Value"], lat_bias.inputs[0])

    jet_amp = nt.nodes.new("ShaderNodeMath")
    jet_amp.operation = "MULTIPLY"
    jet_amp.inputs[1].default_value = 0.24
    nt.links.new(n_jet.outputs["Fac"], jet_amp.inputs[0])

    eddy_amp = nt.nodes.new("ShaderNodeMath")
    eddy_amp.operation = "MULTIPLY"
    eddy_amp.inputs[1].default_value = 0.10
    nt.links.new(n_eddy.outputs["Fac"], eddy_amp.inputs[0])

    lat_w1 = nt.nodes.new("ShaderNodeMath")
    lat_w1.operation = "ADD"
    nt.links.new(lat_bias.outputs["Value"], lat_w1.inputs[0])
    nt.links.new(jet_amp.outputs["Value"], lat_w1.inputs[1])

    lat_w2 = nt.nodes.new("ShaderNodeMath")
    lat_w2.operation = "ADD"
    nt.links.new(lat_w1.outputs["Value"], lat_w2.inputs[0])
    nt.links.new(eddy_amp.outputs["Value"], lat_w2.inputs[1])

    # Rich banded turquoise-slate-indigo-gold gas giant palette
    cr_bands = nt.nodes.new("ShaderNodeValToRGB")
    cr_bands.color_ramp.elements[0].position = 0.14
    cr_bands.color_ramp.elements[0].color = (0.030, 0.055, 0.140, 1.0)   # deep indigo polar belt
    e1 = cr_bands.color_ramp.elements.new(0.32)
    e1.color = (0.075, 0.185, 0.295, 1.0)                                # slate azure zone
    e2 = cr_bands.color_ramp.elements.new(0.49)
    e2.color = (0.140, 0.440, 0.520, 1.0)                                # vibrant turquoise storm belt
    e3 = cr_bands.color_ramp.elements.new(0.64)
    e3.color = (0.520, 0.720, 0.680, 1.0)                                # luminous pale cyan-jade band
    e4 = cr_bands.color_ramp.elements.new(0.76)
    e4.color = (0.820, 0.790, 0.640, 1.0)                                # pale warm gold equatorial haze
    cr_bands.color_ramp.elements[-1].position = 0.90
    cr_bands.color_ramp.elements[-1].color = (0.065, 0.130, 0.240, 1.0)  # north slate indigo band
    nt.links.new(lat_w2.outputs["Value"], cr_bands.inputs["Fac"])

    # 2. Solar terminator: N . sun_dir -> dark eclipsed nightside + sunlit crescent
    dot_sun = nt.nodes.new("ShaderNodeVectorMath")
    dot_sun.operation = "DOT_PRODUCT"
    nt.links.new(geom.outputs["Normal"], dot_sun.inputs[0])
    dot_sun.inputs[1].default_value = sun_dir

    # Day/night terminator curve (subtle indigo earthshine on eclipsed nightside so silhouette reads against stars)
    mr_day = nt.nodes.new("ShaderNodeMapRange")
    mr_day.interpolation_type = "SMOOTHSTEP"
    mr_day.clamp = True
    mr_day.inputs["From Min"].default_value = -0.14
    mr_day.inputs["From Max"].default_value = 0.48
    mr_day.inputs["To Min"].default_value = 0.018
    mr_day.inputs["To Max"].default_value = 1.05
    nt.links.new(dot_sun.outputs["Value"], mr_day.inputs["Value"])

    # 3. Luminous sunlit turquoise/pale-gold atmospheric limb scattering halo
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.35

    fresnel_pow = nt.nodes.new("ShaderNodeMath")
    fresnel_pow.operation = "POWER"
    fresnel_pow.inputs[1].default_value = 2.6
    nt.links.new(lw.outputs["Facing"], fresnel_pow.inputs[0])

    mr_rim_sun = nt.nodes.new("ShaderNodeMapRange")
    mr_rim_sun.interpolation_type = "SMOOTHSTEP"
    mr_rim_sun.clamp = True
    mr_rim_sun.inputs["From Min"].default_value = -0.22
    mr_rim_sun.inputs["From Max"].default_value = 0.35
    mr_rim_sun.inputs["To Min"].default_value = 0.04
    mr_rim_sun.inputs["To Max"].default_value = 1.0
    nt.links.new(dot_sun.outputs["Value"], mr_rim_sun.inputs["Value"])

    rim_fac = nt.nodes.new("ShaderNodeMath")
    rim_fac.operation = "MULTIPLY"
    nt.links.new(fresnel_pow.outputs["Value"], rim_fac.inputs[0])
    nt.links.new(mr_rim_sun.outputs["Result"], rim_fac.inputs[1])

    # Multiply atmosphere bands by sunlit terminator factor
    lit_bands = nt.nodes.new("ShaderNodeMix")
    lit_bands.data_type = "RGBA"
    lit_bands.blend_type = "MULTIPLY"
    lit_bands.inputs[0].default_value = 1.0
    nt.links.new(cr_bands.outputs["Color"], lit_bands.inputs[6])
    nt.links.new(mr_day.outputs["Result"], lit_bands.inputs[7])

    # Add glowing turquoise-pale-gold crescent atmospheric limb
    add_rim = nt.nodes.new("ShaderNodeMix")
    add_rim.data_type = "RGBA"
    add_rim.blend_type = "ADD"
    nt.links.new(rim_fac.outputs["Value"], add_rim.inputs[0])
    nt.links.new(lit_bands.outputs[2], add_rim.inputs[6])
    add_rim.inputs[7].default_value = (0.42, 0.86, 0.88, 1.0)

    nt.links.new(add_rim.outputs[2], emit.inputs["Color"])
    return mat


def _make_planetary_rings_material(
    name: str,
    inner_r: float,
    outer_r: float,
    sun_dir: tuple[float, float, float],
):
    """Procedural multi-band translucent planetary rings with Cassini gap & sunlit icy-gold rim glow."""
    import bpy

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 2.45
    nt.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(emit.outputs["Emission"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")

    # Radial distance in ring plane (Object XY) normalized to [0..1]
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Object"], sep.inputs["Vector"])
    comb_xy = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(sep.outputs["X"], comb_xy.inputs["X"])
    nt.links.new(sep.outputs["Y"], comb_xy.inputs["Y"])

    v_len = nt.nodes.new("ShaderNodeVectorMath")
    v_len.operation = "LENGTH"
    nt.links.new(comb_xy.outputs["Vector"], v_len.inputs[0])

    mr_r = nt.nodes.new("ShaderNodeMapRange")
    mr_r.clamp = True
    mr_r.inputs["From Min"].default_value = float(inner_r)
    mr_r.inputs["From Max"].default_value = float(outer_r)
    mr_r.inputs["To Min"].default_value = 0.0
    mr_r.inputs["To Max"].default_value = 1.0
    nt.links.new(v_len.outputs["Value"], mr_r.inputs["Value"])

    # Fine concentric ringlet density striations using dual-frequency 1D radial noise
    comb_1d = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(mr_r.outputs["Result"], comb_1d.inputs["X"])

    n_fine = nt.nodes.new("ShaderNodeTexNoise")
    n_fine.inputs["Scale"].default_value = 38.0
    n_fine.inputs["Detail"].default_value = 8.0
    n_fine.inputs["Roughness"].default_value = 0.58
    nt.links.new(comb_1d.outputs["Vector"], n_fine.inputs["Vector"])

    # Radial density profile: luminous inner B-ring rim, crisp dark Cassini Division (0.56..0.65), bright A-ring & outer F-ring
    cr_alpha = nt.nodes.new("ShaderNodeValToRGB")
    cr_alpha.color_ramp.elements[0].position = 0.0
    cr_alpha.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
    a1 = cr_alpha.color_ramp.elements.new(0.05)
    a1.color = (0.86, 0.86, 0.86, 1.0)   # bright luminous sunlit inner ring rim
    a2 = cr_alpha.color_ramp.elements.new(0.16)
    a2.color = (0.48, 0.48, 0.48, 1.0)   # translucent C-ring band
    a3 = cr_alpha.color_ramp.elements.new(0.26)
    a3.color = (0.86, 0.86, 0.86, 1.0)   # dense luminous B-ring
    a4 = cr_alpha.color_ramp.elements.new(0.54)
    a4.color = (0.92, 0.92, 0.92, 1.0)   # bright outer B-ring shoulder before Cassini gap
    a5 = cr_alpha.color_ramp.elements.new(0.57)
    a5.color = (0.015, 0.015, 0.015, 1.0)  # razor-crisp Cassini Division inner wall
    a6 = cr_alpha.color_ramp.elements.new(0.65)
    a6.color = (0.015, 0.015, 0.015, 1.0)  # razor-crisp Cassini Division outer wall
    a7 = cr_alpha.color_ramp.elements.new(0.69)
    a7.color = (0.76, 0.76, 0.76, 1.0)   # crisp icy A-ring
    a8 = cr_alpha.color_ramp.elements.new(0.89)
    a8.color = (0.48, 0.48, 0.48, 1.0)   # outer sweeping F-ring
    cr_alpha.color_ramp.elements[-1].position = 1.0
    cr_alpha.color_ramp.elements[-1].color = (0.0, 0.0, 0.0, 1.0)
    nt.links.new(mr_r.outputs["Result"], cr_alpha.inputs["Fac"])

    # Modulate ring density with fine concentric striations
    mr_stri = nt.nodes.new("ShaderNodeMapRange")
    mr_stri.inputs["From Min"].default_value = 0.20
    mr_stri.inputs["From Max"].default_value = 0.80
    mr_stri.inputs["To Min"].default_value = 0.52
    mr_stri.inputs["To Max"].default_value = 1.18
    nt.links.new(n_fine.outputs["Fac"], mr_stri.inputs["Value"])

    alpha_mul = nt.nodes.new("ShaderNodeMath")
    alpha_mul.operation = "MULTIPLY"
    alpha_mul.use_clamp = True
    nt.links.new(cr_alpha.outputs["Color"], alpha_mul.inputs[0])
    nt.links.new(mr_stri.outputs["Result"], alpha_mul.inputs[1])
    nt.links.new(alpha_mul.outputs["Value"], mix_sh.inputs["Fac"])

    # Ring color palette: bright sunlit inner icy-gold edge + turquoise-silver + pale champagne-gold multi-bands
    cr_col = nt.nodes.new("ShaderNodeValToRGB")
    cr_col.color_ramp.elements[0].position = 0.04
    cr_col.color_ramp.elements[0].color = (0.98, 0.92, 0.76, 1.0)   # luminous sunlit inner rim
    c1 = cr_col.color_ramp.elements.new(0.18)
    c1.color = (0.38, 0.72, 0.82, 1.0)                              # icy turquoise inner band
    c2 = cr_col.color_ramp.elements.new(0.38)
    c2.color = (0.82, 0.88, 0.84, 1.0)                              # silver-jade B-ring
    c3 = cr_col.color_ramp.elements.new(0.54)
    c3.color = (0.98, 0.88, 0.68, 1.0)                              # pale gold inner Cassini rim
    c4 = cr_col.color_ramp.elements.new(0.72)
    c4.color = (0.46, 0.82, 0.92, 1.0)                              # luminous turquoise icy A-ring
    cr_col.color_ramp.elements[-1].position = 0.96
    cr_col.color_ramp.elements[-1].color = (0.28, 0.56, 0.74, 1.0)  # outer twilight azure edge
    nt.links.new(mr_r.outputs["Result"], cr_col.inputs["Fac"])

    # Subtle sun-angle shading across the ring arc so sunlit side gleams brightly while shadowed arc deepens
    v_norm = nt.nodes.new("ShaderNodeVectorMath")
    v_norm.operation = "NORMALIZE"
    nt.links.new(tc.outputs["Object"], v_norm.inputs[0])
    dot_s = nt.nodes.new("ShaderNodeVectorMath")
    dot_s.operation = "DOT_PRODUCT"
    nt.links.new(v_norm.outputs["Vector"], dot_s.inputs[0])
    dot_s.inputs[1].default_value = sun_dir

    mr_sh = nt.nodes.new("ShaderNodeMapRange")
    mr_sh.interpolation_type = "SMOOTHSTEP"
    mr_sh.clamp = True
    mr_sh.inputs["From Min"].default_value = -0.88
    mr_sh.inputs["From Max"].default_value = 0.55
    mr_sh.inputs["To Min"].default_value = 0.34
    mr_sh.inputs["To Max"].default_value = 1.20
    nt.links.new(dot_s.outputs["Value"], mr_sh.inputs["Value"])

    col_lit = nt.nodes.new("ShaderNodeMix")
    col_lit.data_type = "RGBA"
    col_lit.blend_type = "MULTIPLY"
    col_lit.inputs[0].default_value = 1.0
    nt.links.new(cr_col.outputs["Color"], col_lit.inputs[6])
    nt.links.new(mr_sh.outputs["Result"], col_lit.inputs[7])
    nt.links.new(col_lit.outputs[2], emit.inputs["Color"])

    return mat


def _make_crescent_moon_material(name: str, sun_dir: tuple[float, float, float]):
    """Procedural cratered pale-silver crescent moon shader."""
    import bpy

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 1.55
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    geom = nt.nodes.new("ShaderNodeNewGeometry")

    # Multi-scale Voronoi craters + regolith maria noise
    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.feature = "F1"
    vor.inputs["Scale"].default_value = 0.16
    nt.links.new(tc.outputs["Object"], vor.inputs["Vector"])

    n_maria = nt.nodes.new("ShaderNodeTexNoise")
    n_maria.inputs["Scale"].default_value = 0.06
    n_maria.inputs["Detail"].default_value = 8.0
    n_maria.inputs["Roughness"].default_value = 0.65
    nt.links.new(tc.outputs["Object"], n_maria.inputs["Vector"])

    cr_reg = nt.nodes.new("ShaderNodeValToRGB")
    cr_reg.color_ramp.elements[0].position = 0.25
    cr_reg.color_ramp.elements[0].color = (0.36, 0.40, 0.46, 1.0)
    cr_reg.color_ramp.elements[1].position = 0.78
    cr_reg.color_ramp.elements[1].color = (0.86, 0.90, 0.94, 1.0)
    nt.links.new(n_maria.outputs["Fac"], cr_reg.inputs["Fac"])

    mr_crater = nt.nodes.new("ShaderNodeMapRange")
    mr_crater.clamp = True
    mr_crater.inputs["From Min"].default_value = 0.0
    mr_crater.inputs["From Max"].default_value = 0.42
    mr_crater.inputs["To Min"].default_value = 0.62
    mr_crater.inputs["To Max"].default_value = 1.05
    nt.links.new(vor.outputs["Distance"], mr_crater.inputs["Value"])

    # Crescent terminator driven by N . sun_dir
    dot_sun = nt.nodes.new("ShaderNodeVectorMath")
    dot_sun.operation = "DOT_PRODUCT"
    nt.links.new(geom.outputs["Normal"], dot_sun.inputs[0])
    dot_sun.inputs[1].default_value = sun_dir

    mr_day = nt.nodes.new("ShaderNodeMapRange")
    mr_day.interpolation_type = "SMOOTHSTEP"
    mr_day.clamp = True
    mr_day.inputs["From Min"].default_value = 0.02
    mr_day.inputs["From Max"].default_value = 0.42
    mr_day.inputs["To Min"].default_value = 0.015
    mr_day.inputs["To Max"].default_value = 1.0
    nt.links.new(dot_sun.outputs["Value"], mr_day.inputs["Value"])

    crat_mul = nt.nodes.new("ShaderNodeMix")
    crat_mul.data_type = "RGBA"
    crat_mul.blend_type = "MULTIPLY"
    crat_mul.inputs[0].default_value = 1.0
    nt.links.new(cr_reg.outputs["Color"], crat_mul.inputs[6])
    nt.links.new(mr_crater.outputs["Result"], crat_mul.inputs[7])

    lit = nt.nodes.new("ShaderNodeMix")
    lit.data_type = "RGBA"
    lit.blend_type = "MULTIPLY"
    lit.inputs[0].default_value = 1.0
    nt.links.new(crat_mul.outputs[2], lit.inputs[6])
    nt.links.new(mr_day.outputs["Result"], lit.inputs[7])
    nt.links.new(lit.outputs[2], emit.inputs["Color"])
    return mat


def _make_cosmic_sky_dome_material(
    name: str,
    zenith_color: tuple[float, float, float] = (0.006, 0.012, 0.028),
    horizon_color: tuple[float, float, float] = (0.012, 0.044, 0.062),
    nebula_strength: float = 0.85,
):
    """Deep cosmic midnight-indigo starfield sky dome with subtle dark-teal horizon glow,
    delicate dark-cyan cosmic nebula dust band, and crisp multi-size twinkling stars (pale blue, warm white, faint amber).
    """
    import bpy

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 1.0
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    v_dir = nt.nodes.new("ShaderNodeVectorMath")
    v_dir.operation = "NORMALIZE"
    nt.links.new(tc.outputs["Object"], v_dir.inputs[0])

    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(v_dir.outputs["Vector"], sep.inputs["Vector"])

    # 1. Deep cosmic midnight-indigo zenith -> subtle dark-teal horizon glow
    mr_el = nt.nodes.new("ShaderNodeMapRange")
    mr_el.interpolation_type = "SMOOTHSTEP"
    mr_el.clamp = True
    mr_el.inputs["From Min"].default_value = 0.02
    mr_el.inputs["From Max"].default_value = 0.42
    mr_el.inputs["To Min"].default_value = 0.0
    mr_el.inputs["To Max"].default_value = 1.0
    nt.links.new(sep.outputs["Z"], mr_el.inputs["Value"])

    mix_sky = nt.nodes.new("ShaderNodeMix")
    mix_sky.data_type = "RGBA"
    nt.links.new(mr_el.outputs["Result"], mix_sky.inputs[0])
    mix_sky.inputs[6].default_value = (horizon_color[0], horizon_color[1], horizon_color[2], 1.0)
    mix_sky.inputs[7].default_value = (zenith_color[0], zenith_color[1], zenith_color[2], 1.0)

    # 2. Delicate dark-cyan cosmic nebula dust band sweeping diagonally across the upper sky
    mp_neb = nt.nodes.new("ShaderNodeMapping")
    mp_neb.inputs["Rotation"].default_value = (math.radians(32.0), math.radians(-26.0), math.radians(18.0))
    nt.links.new(v_dir.outputs["Vector"], mp_neb.inputs["Vector"])

    sep_neb = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(mp_neb.outputs["Vector"], sep_neb.inputs["Vector"])

    abs_z = nt.nodes.new("ShaderNodeMath")
    abs_z.operation = "ABSOLUTE"
    nt.links.new(sep_neb.outputs["Z"], abs_z.inputs[0])

    mr_band = nt.nodes.new("ShaderNodeMapRange")
    mr_band.interpolation_type = "SMOOTHSTEP"
    mr_band.clamp = True
    mr_band.inputs["From Min"].default_value = 0.0
    mr_band.inputs["From Max"].default_value = 0.34
    mr_band.inputs["To Min"].default_value = 1.0
    mr_band.inputs["To Max"].default_value = 0.0
    nt.links.new(abs_z.outputs["Value"], mr_band.inputs["Value"])

    n_neb = nt.nodes.new("ShaderNodeTexNoise")
    n_neb.inputs["Scale"].default_value = 4.2
    n_neb.inputs["Detail"].default_value = 8.0
    n_neb.inputs["Roughness"].default_value = 0.62
    n_neb.inputs["Distortion"].default_value = 0.95
    nt.links.new(mp_neb.outputs["Vector"], n_neb.inputs["Vector"])

    mr_neb_f = nt.nodes.new("ShaderNodeMapRange")
    mr_neb_f.interpolation_type = "SMOOTHSTEP"
    mr_neb_f.clamp = True
    mr_neb_f.inputs["From Min"].default_value = 0.38
    mr_neb_f.inputs["From Max"].default_value = 0.78
    mr_neb_f.inputs["To Min"].default_value = 0.0
    mr_neb_f.inputs["To Max"].default_value = float(nebula_strength)
    nt.links.new(n_neb.outputs["Fac"], mr_neb_f.inputs["Value"])

    neb_mask = nt.nodes.new("ShaderNodeMath")
    neb_mask.operation = "MULTIPLY"
    nt.links.new(mr_band.outputs["Result"], neb_mask.inputs[0])
    nt.links.new(mr_neb_f.outputs["Result"], neb_mask.inputs[1])

    # Fade nebula softly near horizon
    mr_above = nt.nodes.new("ShaderNodeMapRange")
    mr_above.interpolation_type = "SMOOTHSTEP"
    mr_above.clamp = True
    mr_above.inputs["From Min"].default_value = 0.02
    mr_above.inputs["From Max"].default_value = 0.16
    mr_above.inputs["To Min"].default_value = 0.0
    mr_above.inputs["To Max"].default_value = 1.0
    nt.links.new(sep.outputs["Z"], mr_above.inputs["Value"])

    neb_mask2 = nt.nodes.new("ShaderNodeMath")
    neb_mask2.operation = "MULTIPLY"
    nt.links.new(neb_mask.outputs["Value"], neb_mask2.inputs[0])
    nt.links.new(mr_above.outputs["Result"], neb_mask2.inputs[1])

    cr_neb = nt.nodes.new("ShaderNodeValToRGB")
    cr_neb.color_ramp.elements[0].position = 0.25
    cr_neb.color_ramp.elements[0].color = (0.010, 0.036, 0.068, 1.0)   # deep indigo-cyan dust
    e_n1 = cr_neb.color_ramp.elements.new(0.62)
    e_n1.color = (0.016, 0.068, 0.095, 1.0)                             # delicate dark-cyan cosmic band
    cr_neb.color_ramp.elements[-1].position = 0.90
    cr_neb.color_ramp.elements[-1].color = (0.028, 0.048, 0.098, 1.0)   # faint slate-violet core
    nt.links.new(n_neb.outputs["Fac"], cr_neb.inputs["Fac"])

    add_neb = nt.nodes.new("ShaderNodeMix")
    add_neb.data_type = "RGBA"
    add_neb.blend_type = "ADD"
    nt.links.new(neb_mask2.outputs["Value"], add_neb.inputs[0])
    nt.links.new(mix_sky.outputs[2], add_neb.inputs[6])
    nt.links.new(cr_neb.outputs["Color"], add_neb.inputs[7])

    # 3. Crisp multi-size procedural twinkling starfield (bright primary stars + fine stardust)
    def _add_star_layer(scale: float, dot_cut: float, bright_min: float, bright_max: float):
        vor = nt.nodes.new("ShaderNodeTexVoronoi")
        vor.feature = "F1"
        vor.inputs["Scale"].default_value = scale
        nt.links.new(v_dir.outputs["Vector"], vor.inputs["Vector"])

        mr_dot = nt.nodes.new("ShaderNodeMapRange")
        mr_dot.interpolation_type = "SMOOTHSTEP"
        mr_dot.clamp = True
        mr_dot.inputs["From Min"].default_value = 0.0
        mr_dot.inputs["From Max"].default_value = dot_cut
        mr_dot.inputs["To Min"].default_value = 1.0
        mr_dot.inputs["To Max"].default_value = 0.0
        nt.links.new(vor.outputs["Distance"], mr_dot.inputs["Value"])

        # Random per-cell twinkle brightness variation using Voronoi Color.R
        sep_c = nt.nodes.new("ShaderNodeSeparateColor")
        nt.links.new(vor.outputs["Color"], sep_c.inputs["Color"])

        mr_br = nt.nodes.new("ShaderNodeMapRange")
        mr_br.clamp = True
        mr_br.inputs["From Min"].default_value = 0.28
        mr_br.inputs["From Max"].default_value = 1.0
        mr_br.inputs["To Min"].default_value = bright_min
        mr_br.inputs["To Max"].default_value = bright_max
        nt.links.new(sep_c.outputs["Red"], mr_br.inputs["Value"])

        # Spectral color from Voronoi Color.G: pale blue -> warm white -> faint amber
        cr_st = nt.nodes.new("ShaderNodeValToRGB")
        cr_st.color_ramp.elements[0].position = 0.22
        cr_st.color_ramp.elements[0].color = (0.58, 0.80, 1.00, 1.0)    # pale blue star
        es = cr_st.color_ramp.elements.new(0.58)
        es.color = (0.98, 0.96, 0.92, 1.0)                              # crisp warm white star
        cr_st.color_ramp.elements[-1].position = 0.88
        cr_st.color_ramp.elements[-1].color = (1.00, 0.78, 0.50, 1.0)   # faint amber star
        nt.links.new(sep_c.outputs["Green"], cr_st.inputs["Fac"])

        m1 = nt.nodes.new("ShaderNodeMath")
        m1.operation = "MULTIPLY"
        nt.links.new(mr_dot.outputs["Result"], m1.inputs[0])
        nt.links.new(mr_br.outputs["Result"], m1.inputs[1])

        m2 = nt.nodes.new("ShaderNodeMath")
        m2.operation = "MULTIPLY"
        nt.links.new(m1.outputs["Value"], m2.inputs[0])
        nt.links.new(mr_above.outputs["Result"], m2.inputs[1])

        return m2.outputs["Value"], cr_st.outputs["Color"]

    s1_fac, s1_col = _add_star_layer(scale=122.0, dot_cut=0.068, bright_min=0.0, bright_max=3.8)
    s2_fac, s2_col = _add_star_layer(scale=275.0, dot_cut=0.062, bright_min=0.0, bright_max=1.35)

    add_s1 = nt.nodes.new("ShaderNodeMix")
    add_s1.data_type = "RGBA"
    add_s1.blend_type = "ADD"
    nt.links.new(s1_fac, add_s1.inputs[0])
    nt.links.new(add_neb.outputs[2], add_s1.inputs[6])
    nt.links.new(s1_col, add_s1.inputs[7])

    add_s2 = nt.nodes.new("ShaderNodeMix")
    add_s2.data_type = "RGBA"
    add_s2.blend_type = "ADD"
    nt.links.new(s2_fac, add_s2.inputs[0])
    nt.links.new(add_s1.outputs[2], add_s2.inputs[6])
    nt.links.new(s2_col, add_s2.inputs[7])

    nt.links.new(add_s2.outputs[2], emit.inputs["Color"])
    return mat


def _make_starfield_material(name: str):
    """Crisp subtle spectral starfield pinpoint emission shader (pale blue, warm white, faint amber)."""
    import bpy

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 3.2
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    n_spec = nt.nodes.new("ShaderNodeTexNoise")
    n_spec.inputs["Scale"].default_value = 0.08
    nt.links.new(tc.outputs["Object"], n_spec.inputs["Vector"])

    cr = nt.nodes.new("ShaderNodeValToRGB")
    cr.color_ramp.elements[0].position = 0.25
    cr.color_ramp.elements[0].color = (0.60, 0.82, 1.0, 1.0)     # pale icy-blue star
    e_mid = cr.color_ramp.elements.new(0.56)
    e_mid.color = (0.98, 0.96, 0.92, 1.0)                        # warm white star
    cr.color_ramp.elements[-1].position = 0.85
    cr.color_ramp.elements[-1].color = (1.0, 0.80, 0.54, 1.0)    # faint amber star
    nt.links.new(n_spec.outputs["Fac"], cr.inputs["Fac"])
    nt.links.new(cr.outputs["Color"], emit.inputs["Color"])
    return mat


def _tag_sky_backdrop(obj) -> None:
    """Mark sky backdrop mesh so it NEVER blocks sun/HDRI lighting and is cleanly excluded from export/BVH."""
    obj["v4_sky_backdrop"] = True
    try:
        obj.visible_shadow = False
    except Exception:
        pass
    try:
        obj.visible_diffuse = False
        obj.visible_glossy = True
    except Exception:
        pass


def _compute_camera_facing_planet_rotation(
    gg_pos: tuple[float, float, float],
    ring_tilt_deg: float,
    ring_roll_deg: float,
):
    """Build an exact right-handed (det=+1) 3x3->Euler rotation so the planetary ring plane ALWAYS opens cleanly
    toward the colony viewer at `abs(ring_tilt_deg)` (never edge-on!) and sweeps diagonally at `ring_roll_deg`.
    """
    from mathutils import Matrix, Vector

    fwd = Vector((-gg_pos[0], -gg_pos[1], -gg_pos[2])).normalized()  # planet -> colony viewer
    world_up = Vector((0.0, 0.0, 1.0))
    # Right-handed basis: X = camera_right (world_up x fwd), Y = -fwd (away from viewer), Z = camera_up (X x Y)
    right = world_up.cross(fwd)
    if right.length < 1e-5:
        right = Vector((1.0, 0.0, 0.0))
    else:
        right.normalize()
    away = -fwd
    up = right.cross(away).normalized()

    base_m = Matrix((
        (right.x, away.x, up.x),
        (right.y, away.y, up.y),
        (right.z, away.z, up.z),
    ))
    # Roll diagonally in camera sky plane (around local Y = away), then tilt ring plane toward viewer
    # by `open_rad` around local X so rings open into a sleek, dramatic Saturnian ellipse!
    open_rad = math.radians(max(10.0, min(42.0, abs(ring_tilt_deg))))
    roll_rad = math.radians(ring_roll_deg)
    rot_m = base_m @ Matrix.Rotation(roll_rad, 3, "Y") @ Matrix.Rotation(open_rad, 3, "X")
    return rot_m.to_euler("XYZ")


def build_planetary_sky_backdrop(
    name: str,
    config: dict[str, Any] | None,
    collection,
) -> list[Any]:
    """Build deep cosmic midnight-indigo starfield sky dome, colossal Ringed Gas Giant + wide sweeping rings,
    cratered crescent moon & distant hero starfield pinpoints.

    All created meshes have `obj.visible_shadow = False` and `obj["v4_sky_backdrop"] = True`.
    """
    import bmesh
    import bpy
    from mathutils import Matrix

    cfg = merge_terrain_config(config)
    seed = int(cfg.get("seed", 9042))
    sky_cfg = cfg.get("sky_backdrop") or {}
    sun_dir = _normalize3(sky_cfg.get("sun_dir") or [0.64, 0.32, 0.70])

    created: list[Any] = []

    # 0. Deep Cosmic Midnight-Indigo Starfield & Nebula Sky Dome (eliminates washed-out beige-grey sky!)
    dome_cfg = sky_cfg.get("sky_dome") or {}
    if dome_cfg.get("enabled", True):
        dome_r = float(dome_cfg.get("radius", 820.0))
        zenith_col = tuple(float(c) for c in (dome_cfg.get("zenith_color") or [0.006, 0.012, 0.028])[:3])
        horiz_col = tuple(float(c) for c in (dome_cfg.get("horizon_color") or [0.012, 0.044, 0.062])[:3])
        neb_str = float(dome_cfg.get("nebula_strength", 0.85))

        bm_dome = bmesh.new()
        bmesh.ops.create_uvsphere(bm_dome, u_segments=64, v_segments=32, radius=dome_r)
        # Flip normals inward so the cosmic sky dome renders from inside the colony
        bm_dome.normal_update()
        for f in bm_dome.faces:
            f.normal_flip()
        bm_dome.normal_update()

        mesh_dome = bpy.data.meshes.new(f"{name}_SkyBackdropDome")
        bm_dome.to_mesh(mesh_dome)
        bm_dome.free()
        _set_smooth_shading(mesh_dome)

        obj_dome = bpy.data.objects.new(f"{name}_SkyBackdropDome", mesh_dome)
        obj_dome.location = (0.0, 0.0, 0.0)
        obj_dome.data.materials.append(
            _make_cosmic_sky_dome_material(
                f"{name}_CosmicSkyDomeMat",
                zenith_color=zenith_col,
                horizon_color=horiz_col,
                nebula_strength=neb_str,
            )
        )
        _tag_sky_backdrop(obj_dome)
        _link_obj(obj_dome, collection)
        created.append(obj_dome)

    gg_cfg = sky_cfg.get("gas_giant") or {}
    gg_pos = (0.0, 0.0, 0.0)
    gg_rad = float(gg_cfg.get("radius", 72.0))

    # 1. Colossal Ringed Gas Giant Sphere + Wide Sweeping Tilted Concentric Beveled Annular Ring System
    if gg_cfg.get("enabled", True):
        gg_dist = float(gg_cfg.get("distance", 520.0))
        gg_az = float(gg_cfg.get("azimuth_deg", -26.0))
        gg_el = float(gg_cfg.get("elevation_deg", 28.5))
        gg_pos = _sky_spherical_to_xyz(gg_dist, gg_az, gg_el)

        ring_tilt_deg = float(gg_cfg.get("ring_tilt_deg", 17.5))
        ring_roll_deg = float(gg_cfg.get("ring_roll_deg", -22.0))
        planet_rot = _compute_camera_facing_planet_rotation(gg_pos, ring_tilt_deg, ring_roll_deg)

        # Gas Giant UV Sphere
        bm_gg = bmesh.new()
        bmesh.ops.create_uvsphere(bm_gg, u_segments=64, v_segments=32, radius=gg_rad)
        bmesh.ops.recalc_face_normals(bm_gg, faces=bm_gg.faces)
        mesh_gg = bpy.data.meshes.new(f"{name}_RingedGasGiant")
        bm_gg.to_mesh(mesh_gg)
        bm_gg.free()
        _set_smooth_shading(mesh_gg)

        obj_gg = bpy.data.objects.new(f"{name}_RingedGasGiant", mesh_gg)
        obj_gg.location = gg_pos
        obj_gg.rotation_euler = planet_rot
        obj_gg.data.materials.append(_make_gas_giant_material(f"{name}_GasGiantMat", sun_dir))
        _tag_sky_backdrop(obj_gg)
        _link_obj(obj_gg, collection)
        created.append(obj_gg)

        # Wide Sweeping Concentric Beveled Thin Annular Planetary Ring System
        r_in = gg_rad * float(gg_cfg.get("ring_inner_scale", 1.32))
        r_out = gg_rad * float(gg_cfg.get("ring_outer_scale", 2.42))
        ring_thick = max(0.35, gg_rad * 0.0045)
        n_seg = 96
        n_rings = 12

        bm_ring = bmesh.new()
        top_grid: list[list[Any]] = []
        bot_grid: list[list[Any]] = []
        for ir in range(n_rings + 1):
            u = ir / n_rings
            rad = r_in + (r_out - r_in) * u
            # Taper thickness gently at inner and outer beveled lips
            edge_t = 0.35 if (ir == 0 or ir == n_rings) else 1.0
            hz = 0.5 * ring_thick * edge_t
            trow = []
            brow = []
            for iseg in range(n_seg):
                ang = (iseg / n_seg) * math.tau
                x = math.cos(ang) * rad
                y = math.sin(ang) * rad
                trow.append(bm_ring.verts.new((x, y, hz)))
                brow.append(bm_ring.verts.new((x, y, -hz)))
            top_grid.append(trow)
            bot_grid.append(brow)

        for ir in range(n_rings):
            for iseg in range(n_seg):
                jn = (iseg + 1) % n_seg
                bm_ring.faces.new((top_grid[ir][iseg], top_grid[ir + 1][iseg], top_grid[ir + 1][jn], top_grid[ir][jn]))
                bm_ring.faces.new((bot_grid[ir][iseg], bot_grid[ir][jn], bot_grid[ir + 1][jn], bot_grid[ir + 1][iseg]))

        # Close inner & outer beveled rims
        for iseg in range(n_seg):
            jn = (iseg + 1) % n_seg
            bm_ring.faces.new((top_grid[0][iseg], top_grid[0][jn], bot_grid[0][jn], bot_grid[0][iseg]))
            bm_ring.faces.new((top_grid[-1][iseg], bot_grid[-1][iseg], bot_grid[-1][jn], top_grid[-1][jn]))

        bmesh.ops.recalc_face_normals(bm_ring, faces=bm_ring.faces)
        mesh_ring = bpy.data.meshes.new(f"{name}_PlanetRings")
        bm_ring.to_mesh(mesh_ring)
        bm_ring.free()
        _set_smooth_shading(mesh_ring)

        obj_ring = bpy.data.objects.new(f"{name}_PlanetRings", mesh_ring)
        obj_ring.location = gg_pos
        obj_ring.rotation_euler = planet_rot
        obj_ring.data.materials.append(
            _make_planetary_rings_material(f"{name}_PlanetRingsMat", r_in, r_out, sun_dir)
        )
        _tag_sky_backdrop(obj_ring)
        _link_obj(obj_ring, collection)
        created.append(obj_ring)

    # 2. Secondary Cratered Pale-Silver Crescent Moon
    moon_cfg = sky_cfg.get("moon") or {}
    if moon_cfg.get("enabled", True):
        m_dist = float(moon_cfg.get("distance", 490.0))
        m_az = float(moon_cfg.get("azimuth_deg", 9.0))
        m_el = float(moon_cfg.get("elevation_deg", 24.5))
        m_rad = float(moon_cfg.get("radius", 18.5))
        m_pos = _sky_spherical_to_xyz(m_dist, m_az, m_el)

        bm_m = bmesh.new()
        bmesh.ops.create_uvsphere(bm_m, u_segments=48, v_segments=24, radius=m_rad)
        bmesh.ops.recalc_face_normals(bm_m, faces=bm_m.faces)
        mesh_m = bpy.data.meshes.new(f"{name}_CrescentMoon")
        bm_m.to_mesh(mesh_m)
        bm_m.free()
        _set_smooth_shading(mesh_m)

        obj_m = bpy.data.objects.new(f"{name}_CrescentMoon", mesh_m)
        obj_m.location = m_pos
        obj_m.data.materials.append(_make_crescent_moon_material(f"{name}_CrescentMoonMat", sun_dir))
        _tag_sky_backdrop(obj_m)
        _link_obj(obj_m, collection)
        created.append(obj_m)

    # 3. Hero Distant 3D Starfield Pinpoints (avoiding gas giant disk)
    sf_cfg = sky_cfg.get("starfield") or {}
    if sf_cfg.get("enabled", True):
        n_stars = max(16, int(sf_cfg.get("count", 200)))
        sf_dist = float(sf_cfg.get("distance", 670.0))
        min_el = float(sf_cfg.get("min_elevation_deg", 10.0))

        bm_sf = bmesh.new()
        placed = 0
        idx = 0
        gg_dir = _normalize3(gg_pos) if gg_cfg.get("enabled", True) else (0.0, 0.0, -1.0)
        gg_cos_cut = math.cos(math.asin(_clamp(gg_rad / max(1.0, float(gg_cfg.get("distance", 520.0))), 0.0, 0.95)) * 1.15)

        while placed < n_stars and idx < n_stars * 5:
            idx += 1
            az = _hash2(idx, 19, seed + 2201) * 360.0 - 180.0
            el = min_el + (86.0 - min_el) * (_hash2(idx, 37, seed + 2213) ** 0.72)
            s_dist = sf_dist * (0.94 + 0.12 * _hash2(idx, 53, seed + 2221))
            sx, sy, sz = _sky_spherical_to_xyz(s_dist, az, el)
            s_dir = _normalize3((sx, sy, sz))
            # Never place stars in front of the opaque gas giant sphere
            if gg_cfg.get("enabled", True):
                dot_gg = s_dir[0] * gg_dir[0] + s_dir[1] * gg_dir[1] + s_dir[2] * gg_dir[2]
                if dot_gg > gg_cos_cut:
                    continue
            star_r = 0.55 + 1.05 * (_hash2(idx, 71, seed + 2237) ** 2.4)
            bmesh.ops.create_icosphere(
                bm_sf,
                subdivisions=1,
                radius=star_r,
                matrix=Matrix.Translation((sx, sy, sz)),
            )
            placed += 1

        if len(bm_sf.verts) > 0:
            bmesh.ops.recalc_face_normals(bm_sf, faces=bm_sf.faces)
            mesh_sf = bpy.data.meshes.new(f"{name}_Starfield")
            bm_sf.to_mesh(mesh_sf)
            bm_sf.free()

            obj_sf = bpy.data.objects.new(f"{name}_Starfield", mesh_sf)
            obj_sf.data.materials.append(_make_starfield_material(f"{name}_StarfieldMat"))
            _tag_sky_backdrop(obj_sf)
            _link_obj(obj_sf, collection)
            created.append(obj_sf)
        else:
            bm_sf.free()

    return created
