"""roblox_export_v4.py -- Dual-Target Blender-to-Roblox Studio Compiler for Parallax World v4.

Compiles a World v4 `.blend` scene + `scene_v4.json` cleanly into playable Roblox Studio assets:
  1. Exports organized Blender scene collections into Roblox-budgeted FBX + `.mesh.json` MeshParts
     (hard <= 20,000 tris cap, default target 18,500 tris safety margin via UV/material-preserving
     Blender COLLAPSE Decimate + automatic material & spatial chunk splitting + bottom-center origins)
  2. Registers all exported pieces into `build/worldmeshes/meshes.json` with `original_tris`,
     `exported_tris`, `decimated`, and `SurfaceAppearance` PBR references preserved
  3. Compiles all Enterable Building & Area POIs (`KitPoiDoor`, `KitPoiSwitch`, `KitPoiTerminal`,
     `KitPoiSeat`, `KitPoiArea`) via `kit/world/poi_builder.py` so `src/kit/PoiInteract.luau` drives them live!
  4. Emits a playable Roblox world blueprint JSON (`build/worlds/<name>_v4_roblox.json`) and an
     export manifest JSON ready for `lune run kit world`, `world check`, `world nav`, and `rojo serve`!

Usage:
    python kit/world/v4/roblox_export_v4.py <scene_v4.json> [--out-meshes build/worldmeshes] [--out-world build/worlds/<name>_v4_roblox.json]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
REPO_ROOT = os.path.abspath(os.path.join(WORLD_DIR, "..", ".."))
for _p in (HERE, WORLD_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import poi_builder  # noqa: E402
import polyhaven_catalog as PH  # noqa: E402


def _find_blender() -> str | None:
    """Locate the local Blender executable via env vars, PATH, or standard install paths."""
    for env_key in ("BLENDER_BIN", "BLENDER", "KIT_BLENDER"):
        cand = (os.environ.get(env_key) or "").strip()
        if cand and os.path.isfile(cand):
            return os.path.abspath(cand)
    which_b = shutil.which("blender")
    if which_b:
        return os.path.abspath(which_b)
    for pattern in (
        r"C:\Program Files\Blender Foundation\Blender *\blender.exe",
        r"C:\Program Files (x86)\Blender Foundation\Blender *\blender.exe",
        "/Applications/Blender.app/Contents/MacOS/Blender",
    ):
        matches = sorted(glob.glob(pattern), reverse=True)
        for m in matches:
            if os.path.isfile(m):
                return os.path.abspath(m)
    return None

HARD_MAX_TRIS = 20000
DEFAULT_MAX_TRIS = 20000
DEFAULT_TARGET_TRIS = 18500

_SKY_BACKDROP_TOKENS = (
    "atmosphere",
    "skyline_",
    "skybackdrop",
    "sky_backdrop",
    "gasgiant",
    "gas_giant",
    "planetring",
    "planet_ring",
    "starfield",
    "exoplanet_moon",
    "planet_moon",
    "lightshaft",
    "light_shaft",
    "godray",
    "god_ray",
    "volumetric_shaft",
)

_DECORATIVE_NAME_TOKENS = (
    "_glass",
    "glass",
    "_awning",
    "awning",
    "_sign",
    "_chalkboard",
    "_art",
    "_iron",
    "_brass",
    "_trim",
    "_noren",
    "_lantern",
    "_balcony",
    "_downspout",
    "_railing",
    "_wire",
    "_bulb",
    "_ocean",
    "ocean",
    "_water",
    "water_plane",
    "_foliage",
    "_ivy",
    "_leaf",
    "_leaves",
    "_weed",
    "magma",
    "lava",
    "fissure",
    "crystal_cluster",
    "crystal_spire",
    "biolum_crystal",
    "hologram",
    "holo_display",
    "holo_map",
    "holo_proj",
    "beacon",
    "light_strip",
    "strip_light",
    "spore_pod",
    "reactor_core",
    "decal",
    "waterfall",
    "poolwater",
    "reflectingpool",
    "water_spout",
    "foam",
)

_STRUCTURAL_NAME_TOKENS = (
    "_floor",
    "_stair",
    "_ramp",
    "_steps",
    "_plinth",
    "_exterior",
    "_interior",
    "_wall",
    "_roof",
    "_sidewalk",
    "_curb",
    "_asphalt",
    "_alley",
    "_cobble",
    "_terrace",
    "_promenade",
    "_boardwalk",
    "_deck",
    "_seawall",
    "_barcounter",
    "_counter",
    "_shelf",
    "terrain",
    "basalt",
    "catwalk",
    "bridge",
    "tunnel",
    "corridor",
    "mezzanine",
    "foundation",
    "pier",
    "biodome",
    "roverbay",
    "cantina",
    "holotable",
    "workbench",
    "relicpedestal",
    "conservatory",
    "cloister",
    "aqueduct",
    "orrerypodium",
    "library",
    "poolrim",
)

_DECORATIVE_MAT_TOKENS = (
    "glass",
    "water",
    "ocean",
    "bulb",
    "lantern",
    "magma",
    "lava",
    "biolum_crystal",
    "holo_cyan",
    "beacon_amber",
    "tungsten_interior",
    "reactor_core",
    "decal",
    "waterfall",
    "light_shaft",
)


def is_sky_backdrop_object(
    obj_name: str,
    is_backdrop_prop: bool = False,
    is_light_shaft: bool = False,
) -> bool:
    """Return True if an object is a sky backdrop, celestial body, or volumetric light shaft excluded from MeshPart export."""
    if is_backdrop_prop or is_light_shaft:
        return True
    nm = str(obj_name or "").lower()
    return any(tok in nm for tok in _SKY_BACKDROP_TOKENS)


def classify_collision_class(
    obj_name: str,
    col_name: str,
    material_names: list[str] | None = None,
    support_role: str | None = None,
    is_decal: bool = False,
    is_water: bool = False,
) -> tuple[bool, str]:
    """Separate walkable/structural collision (`CanCollide: true`) from decorative foliage/clutter/decals/water (`false`)."""
    if is_decal or is_water or col_name in ("Botanical_Foliage", "Hero_Props_And_Clutter", "V4_Lights"):
        return False, "decorative"
    nm = str(obj_name or "").lower()
    if any(tok in nm for tok in ("decal", "waterfall", "poolwater", "reflectingpool", "water_spout")):
        return False, "decorative"
    mats_l = [str(m or "").lower() for m in (material_names or [])]
    if mats_l and all(any(tok in m for tok in _DECORATIVE_MAT_TOKENS) for m in mats_l):
        return False, "decorative"
    # Explicit structural support role (e.g. MagmaBridge_Deck tagged v4_support_role="floor") takes priority
    if support_role and str(support_role).strip().lower() in (
        "floor",
        "counter",
        "shelf",
        "terrace",
        "ground",
        "steps",
        "plinth",
        "deck",
        "bridge",
        "catwalk",
        "terrain",
    ):
        return True, "structural"
    # Exclude ocean/water planes (keeping "waterfront" promenade/terrace) and molten magma/lava floors (keeping MagmaBridge/Catwalk/Pier)
    is_water_plane = ("ocean" in nm or "_water" in nm) and "waterfront" not in nm
    is_bridge_or_walk = any(st in nm for st in ("bridge", "catwalk", "deck", "pier", "stair", "ramp", "floor", "tunnel"))
    is_magma_surface = any(tok in nm for tok in ("magma", "lava", "fissure")) and not is_bridge_or_walk
    is_crystal_or_holo = any(
        tok in nm
        for tok in ("crystal_cluster", "crystal_spire", "biolum_crystal", "hologram", "holo_map", "holo_display", "beacon", "spore_pod")
    )
    if is_water_plane or is_magma_surface or is_crystal_or_holo:
        return False, "decorative"
    if any(tok in nm for tok in _DECORATIVE_NAME_TOKENS) and not any(tok in nm for tok in _STRUCTURAL_NAME_TOKENS):
        return False, "decorative"
    if col_name in ("Architecture", "Street_And_Alley", "Terrain"):
        return True, "structural"
    return False, "decorative"


def resolve_lighting_mood(spec: dict[str, Any]) -> str:
    """Resolve canonical lighting mood (`golden_hour` | `solstice_golden` | `coastal_sun` | `twilight_neon` | `exoplanet_dark`)."""
    explicit = str(spec.get("lighting_mood") or "").strip().lower()
    if explicit in ("solstice_golden", "solstice_cathedral"):
        return "solstice_golden"
    if explicit in ("golden_hour", "coastal_sun", "twilight_neon", "exoplanet_dark"):
        return explicit
    gmode = str(spec.get("ground_mode") or "").strip().lower()
    if gmode == "gothic_cliff_cloister":
        return "solstice_golden"
    if gmode == "dark_exoplanet":
        return "exoplanet_dark"
    if gmode == "coastal_waterfront":
        return "coastal_sun"
    if gmode == "twilight_alley":
        return "twilight_neon"
    hdri = str((spec.get("atmosphere") or {}).get("hdri") or "").lower()
    if any(tok in hdri for tok in ("solstice", "cathedral", "cloister")):
        return "solstice_golden"
    if any(tok in hdri for tok in ("exoplanet", "erebus", "obsidian", "starfield")):
        return "exoplanet_dark"
    if any(tok in hdri for tok in ("evening", "night", "twilight", "dusk", "neon", "moon")):
        return "twilight_neon"
    if any(tok in hdri for tok in ("coastal", "beach", "noon", "midday", "clear", "meadow", "kloppenheim", "kloofendal")):
        return "coastal_sun"
    return "golden_hour"


def build_roblox_lighting(
    spec: dict[str, Any],
    sky_name: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build HDRI-matched Roblox `Lighting` config (both `world.luau` blueprint schema and PascalCase manifest)."""
    mood = resolve_lighting_mood(spec)
    atmo = spec.get("atmosphere") if isinstance(spec.get("atmosphere"), dict) else {}
    hdri_id = str(atmo.get("hdri") or "belfast_sunset_puresky")

    if mood == "solstice_golden":
        bp_lighting: dict[str, Any] = {
            "preset": "golden",
            "clockTime": 16.4,
            "brightness": 3.0,
            "ambient": [84, 70, 54],
            "outdoorAmbient": [162, 134, 98],
            "exposure": -0.05,
            "geographicLatitude": 44.0,
            "lightingStyle": "Realistic",
            "atmosphere": {
                "density": 0.32,
                "offset": 0.28,
                "color": [248, 214, 164],
                "decay": [182, 134, 88],
                "glare": 0.52,
                "haze": 2.2,
            },
            "bloom": {"intensity": 0.72, "size": 30, "threshold": 1.12},
            "sunRays": {"intensity": 0.24, "spread": 0.82},
            "colorCorrection": {"contrast": 0.10, "saturation": 0.10, "tint": [255, 245, 228]},
            "clouds": {"cover": 0.36, "density": 0.42, "color": [255, 232, 198]},
        }
    elif mood == "exoplanet_dark":
        bp_lighting = {
            "preset": "neon_night",
            "clockTime": 22.0,
            "brightness": 1.05,
            "ambient": [34, 40, 68],
            "outdoorAmbient": [64, 78, 122],
            "exposure": 0.30,
            "geographicLatitude": 42.0,
            "lightingStyle": "Realistic",
            "atmosphere": {
                "density": 0.42,
                "offset": 0.16,
                "color": [74, 92, 146],
                "decay": [48, 54, 98],
                "glare": 0.16,
                "haze": 2.3,
            },
            "bloom": {"intensity": 0.95, "size": 32, "threshold": 0.96},
            "sunRays": {"intensity": 0.04, "spread": 0.45},
            "colorCorrection": {"contrast": 0.14, "saturation": 0.12, "tint": [228, 238, 255]},
            "clouds": {"cover": 0.38, "density": 0.40, "color": [92, 106, 152]},
        }
    elif mood == "coastal_sun":
        bp_lighting = {
            "preset": "noon",
            "clockTime": 14.5,
            "brightness": 3.2,
            "ambient": [92, 108, 122],
            "outdoorAmbient": [168, 186, 204],
            "exposure": 0.05,
            "geographicLatitude": 25.0,
            "lightingStyle": "Realistic",
            "atmosphere": {
                "density": 0.26,
                "offset": 0.22,
                "color": [198, 224, 248],
                "decay": [148, 178, 210],
                "glare": 0.32,
                "haze": 1.4,
            },
            "bloom": {"intensity": 0.55, "size": 24, "threshold": 1.25},
            "sunRays": {"intensity": 0.14, "spread": 0.72},
            "colorCorrection": {"contrast": 0.08, "saturation": 0.10, "tint": [252, 250, 244]},
            "clouds": {"cover": 0.32, "density": 0.38, "color": [252, 252, 255]},
        }
    elif mood == "twilight_neon":
        bp_lighting = {
            "preset": "neon_night",
            "clockTime": 20.8,
            "brightness": 1.15,
            "ambient": [44, 48, 72],
            "outdoorAmbient": [76, 84, 124],
            "exposure": 0.35,
            "geographicLatitude": 35.0,
            "lightingStyle": "Realistic",
            "atmosphere": {
                "density": 0.40,
                "offset": 0.14,
                "color": [88, 96, 148],
                "decay": [62, 54, 102],
                "glare": 0.18,
                "haze": 2.1,
            },
            "bloom": {"intensity": 1.10, "size": 34, "threshold": 0.92},
            "sunRays": {"intensity": 0.04, "spread": 0.45},
            "colorCorrection": {"contrast": 0.16, "saturation": 0.14, "tint": [238, 236, 255]},
            "clouds": {"cover": 0.55, "density": 0.48, "color": [116, 108, 152]},
        }
    else:  # golden_hour
        bp_lighting = {
            "preset": "golden",
            "clockTime": 17.2,
            "brightness": 2.8,
            "ambient": [74, 58, 48],
            "outdoorAmbient": [148, 118, 92],
            "exposure": -0.10,
            "geographicLatitude": 38.0,
            "lightingStyle": "Realistic",
            "atmosphere": {
                "density": 0.34,
                "offset": 0.25,
                "color": [242, 198, 148],
                "decay": [168, 116, 82],
                "glare": 0.45,
                "haze": 2.0,
            },
            "bloom": {"intensity": 0.65, "size": 28, "threshold": 1.15},
            "sunRays": {"intensity": 0.18, "spread": 0.78},
            "colorCorrection": {"contrast": 0.10, "saturation": 0.08, "tint": [255, 244, 230]},
            "clouds": {"cover": 0.42, "density": 0.44, "color": [255, 224, 188]},
        }

    if sky_name:
        bp_lighting["sky"] = sky_name

    manifest_lighting = {
        "LightingMood": mood,
        "SourceHDRI": hdri_id,
        "ClockTime": bp_lighting["clockTime"],
        "Brightness": bp_lighting["brightness"],
        "Ambient": bp_lighting["ambient"],
        "OutdoorAmbient": bp_lighting["outdoorAmbient"],
        "ExposureCompensation": bp_lighting["exposure"],
        "Atmosphere": bp_lighting["atmosphere"],
        "Bloom": bp_lighting["bloom"],
        "ColorCorrection": bp_lighting["colorCorrection"],
        "Sky": sky_name,
    }
    return bp_lighting, manifest_lighting


def _find_cached_hdri(hdri_id: str) -> str | None:
    if not hdri_id:
        return None
    try:
        hdir = PH.hdri_dir()
    except Exception:
        return None
    for res in ("4k", "2k", "1k"):
        for ext in ("hdr", "exr"):
            cand = os.path.join(hdir, f"{hdri_id}_{res}.{ext}")
            if os.path.isfile(cand):
                return cand
    return None


def bake_roblox_sky_cubemap(
    spec: dict[str, Any],
    name: str,
    blender_exe: str,
    skies_dir: str | None = None,
    size: int = 256,
    force: bool = False,
) -> dict[str, Any]:
    """Invoke `kit/world/sky_blender.py` to bake/reference a 6-face Roblox `Sky` cubemap matching the scene HDRI."""
    sky_script = os.path.join(WORLD_DIR, "sky_blender.py")
    sky_name = re.sub(r"[^A-Za-z0-9_]+", "_", f"{name}_v4_sky").strip("_") or "world_v4_sky"
    out_skies = os.path.abspath(skies_dir or os.path.join(REPO_ROOT, "build", "skies"))
    sky_json = os.path.join(out_skies, f"{sky_name}.sky.json")

    atmo = spec.get("atmosphere") if isinstance(spec.get("atmosphere"), dict) else {}
    hdri_id = str(atmo.get("hdri") or "")
    hdri_path = _find_cached_hdri(hdri_id)

    if not os.path.isfile(sky_script):
        return {"status": "skipped", "sky_name": None, "reason": "sky_blender.py not found"}
    if hdri_id and not hdri_path and not os.path.isfile(sky_json):
        return {"status": "skipped", "sky_name": None, "reason": f"HDRI '{hdri_id}' not cached locally"}

    if not force and os.path.isfile(sky_json):
        try:
            rec = json.loads(open(sky_json, encoding="utf-8").read())
            if isinstance(rec, dict) and isinstance((rec.get("sun") or {}).get("vector"), list):
                return {
                    "status": "cached",
                    "sky_name": sky_name,
                    "sky_json": sky_json.replace("\\", "/"),
                    "faces": rec.get("faces") or {},
                    "hdri": hdri_id or None,
                }
        except Exception:
            pass

    mood = resolve_lighting_mood(spec)
    sun_cfg = atmo.get("sun") if isinstance(atmo.get("sun"), dict) else {}
    default_elev = {"coastal_sun": 42.0, "twilight_neon": 4.5, "exoplanet_dark": 4.0, "solstice_golden": 24.0}.get(mood, 19.0)
    default_azim = {"coastal_sun": 145.0, "twilight_neon": 250.0, "exoplanet_dark": 240.0, "solstice_golden": 218.0}.get(mood, 232.0)
    default_clouds = {"coastal_sun": 0.30, "twilight_neon": 0.55, "exoplanet_dark": 0.35, "solstice_golden": 0.36}.get(mood, 0.42)
    elev = max(3.5, min(60.0, float(sun_cfg.get("elevation_deg", default_elev))))
    azim = float(sun_cfg.get("azimuth_deg", default_azim)) % 360.0

    os.makedirs(out_skies, exist_ok=True)
    proc = subprocess.run(
        [
            blender_exe,
            "-b",
            "--factory-startup",
            "--python-exit-code",
            "2",
            "-P",
            sky_script,
            "--",
            out_skies,
            "--name",
            sky_name,
            "--sun",
            f"{elev:.1f},{azim:.1f}",
            "--clouds",
            f"{default_clouds:.2f}",
            "--size",
            str(int(size)),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    if proc.returncode == 0 and os.path.isfile(sky_json):
        try:
            rec = json.loads(open(sky_json, encoding="utf-8").read())
            return {
                "status": "baked",
                "sky_name": sky_name,
                "sky_json": sky_json.replace("\\", "/"),
                "faces": rec.get("faces") or {},
                "hdri": hdri_id or None,
            }
        except Exception as exc:
            return {"status": "failed", "sky_name": None, "reason": str(exc)}
    tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-8:]
    return {"status": "failed", "sky_name": None, "reason": " | ".join(tail)}


def resolve_tri_budget(
    max_tris: int = DEFAULT_MAX_TRIS,
    target_tris: int | None = None,
) -> tuple[int, int]:
    """Clamp max_tris to Roblox Studio's hard 20,000-tri cap and compute safety-margin target_tris."""
    eff_max = min(HARD_MAX_TRIS, max(100, int(max_tris)))
    if target_tris is None:
        eff_target = DEFAULT_TARGET_TRIS if eff_max >= DEFAULT_MAX_TRIS else max(50, int(eff_max * 0.925))
    else:
        eff_target = max(50, min(eff_max, int(target_tris)))
    return eff_max, min(eff_target, eff_max)


_BLENDER_EXPORT_SCRIPT = r'''
import json, math, os, shutil, sys
import bmesh
import bpy
import numpy as np
from mathutils import Vector

cfg_path = sys.argv[sys.argv.index("--") + 1]
cfg = json.load(open(cfg_path, encoding="utf-8"))
blend_path = cfg["blend_path"]
out_dir = cfg["out_meshes"]
name = cfg["name"]
max_tris = min(20000, max(100, int(cfg.get("max_tris", 20000))))
target_tris = min(max_tris, max(50, int(cfg.get("target_tris", min(18500, int(max_tris * 0.925))))))
bake_pbr = bool(cfg.get("bake_pbr", False))
bake_res = max(64, min(2048, int(cfg.get("bake_res", 512))))
bake_samples = max(1, min(64, int(cfg.get("bake_samples", 8))))
max_baked_pieces = max(0, int(cfg.get("max_baked_pieces", 12)))
world_dir = cfg["world_dir"]
sys.path.insert(0, world_dir)
import meshes_blender as MB

bpy.ops.wm.open_mainfile(filepath=blend_path)
os.makedirs(out_dir, exist_ok=True)
reg_path = os.path.join(out_dir, "meshes.json")
reg = json.load(open(reg_path, encoding="utf-8")) if os.path.isfile(reg_path) else {}

_bake_ready = False


def _configure_cycles_for_bake() -> bool:
    global _bake_ready
    if _bake_ready:
        return True
    try:
        scene = bpy.context.scene
        scene.render.engine = "CYCLES"
        gpu_ok = False
        prefs = bpy.context.preferences.addons.get("cycles")
        if prefs is not None:
            cp = prefs.preferences
            for backend in ("OPTIX", "CUDA", "HIP", "ONEAPI"):
                try:
                    cp.compute_device_type = backend
                    cp.get_devices()
                    devs = [d for d in cp.devices if d.type == backend]
                    if devs:
                        for d in cp.devices:
                            d.use = d.type == backend
                        gpu_ok = True
                        break
                except Exception:
                    continue
        scene.cycles.device = "GPU" if gpu_ok else "CPU"
        scene.cycles.samples = bake_samples
        scene.cycles.use_adaptive_sampling = False
        scene.cycles.use_denoising = False
        scene.cycles.max_bounces = 2
        scene.render.bake.margin = 4
        scene.render.bake.use_pass_direct = False
        scene.render.bake.use_pass_indirect = False
        scene.render.bake.use_pass_color = True
        scene.render.bake.normal_space = "TANGENT"
        _bake_ready = True
        return True
    except Exception:
        return False


def _ensure_bake_uv(obj) -> bool:
    """Create a clean non-overlapping Smart UV Project layer for Roblox SurfaceAppearance baking."""
    try:
        bpy.ops.object.select_all(action="DESELECT")
        obj.hide_viewport = False
        obj.hide_render = False
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        me = obj.data
        uv_layer = me.uv_layers.get("BakeUV")
        if uv_layer is None:
            uv_layer = me.uv_layers.new(name="BakeUV")
        me.uv_layers.active = uv_layer
        uv_layer.active_render = True
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.02)
        bpy.ops.object.mode_set(mode="OBJECT")
        return True
    except Exception:
        try:
            if bpy.context.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass
        return len(obj.data.uv_layers) > 0


def _bake_procedural_pbr(obj, pname: str, out_root: str) -> dict | None:
    """Bake Diffuse (COLOR), Roughness, and Normal PNGs for procedural Cycles materials."""
    mats = [m for m in obj.data.materials if m is not None and getattr(m, "use_nodes", False) and m.node_tree is not None]
    if not mats:
        return None
    if not _configure_cycles_for_bake():
        return None
    if not _ensure_bake_uv(obj):
        return None

    bake_dir = os.path.join(out_root, "baked_pbr", pname)
    os.makedirs(bake_dir, exist_ok=True)
    baked_rel: dict[str, str] = {}
    baked_sa: dict[str, str] = {}
    passes = (
        ("color", "ColorMap", "DIFFUSE", "sRGB", "color.png"),
        ("roughness", "RoughnessMap", "ROUGHNESS", "Non-Color", "roughness.png"),
        ("normal", "NormalMap", "NORMAL", "Non-Color", "normal.png"),
    )

    bpy.ops.object.select_all(action="DESELECT")
    obj.hide_viewport = False
    obj.hide_render = False
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj

    for map_key, sa_key, bake_type, colorspace, fname in passes:
        img = bpy.data.images.new(f"__bake_{pname}_{map_key}", width=bake_res, height=bake_res, alpha=False)
        try:
            img.colorspace_settings.name = colorspace
        except Exception:
            pass
        temp_nodes = []
        saved_active = []
        saved_metallic = []
        try:
            for m in mats:
                nt = m.node_tree
                saved_active.append((nt, nt.nodes.active))
                tex_n = nt.nodes.new("ShaderNodeTexImage")
                tex_n.image = img
                tex_n.select = True
                nt.nodes.active = tex_n
                temp_nodes.append((nt, tex_n))
                # Temporarily zero Metallic during DIFFUSE bake so metallic shaders bake true base color
                if bake_type == "DIFFUSE":
                    for nd in nt.nodes:
                        if nd.type == "BSDF_PRINCIPLED":
                            msock = nd.inputs.get("Metallic")
                            if msock is not None:
                                links_info = [(lk.from_socket, lk.to_socket) for lk in list(msock.links)]
                                orig_val = float(msock.default_value)
                                for lk in list(msock.links):
                                    nt.links.remove(lk)
                                msock.default_value = 0.0
                                saved_metallic.append((nt, msock, orig_val, links_info))

            bpy.ops.object.bake(type=bake_type)
            out_png = os.path.join(bake_dir, fname)
            img.filepath_raw = out_png
            img.file_format = "PNG"
            img.save()
            if os.path.isfile(out_png):
                rel_p = f"baked_pbr/{pname}/{fname}"
                baked_rel[map_key] = rel_p
                baked_sa[sa_key] = rel_p
        except Exception:
            pass
        finally:
            for nt, msock, orig_val, links_info in saved_metallic:
                try:
                    msock.default_value = orig_val
                    for fs, ts in links_info:
                        nt.links.new(fs, ts)
                except Exception:
                    pass
            for nt, tex_n in temp_nodes:
                try:
                    nt.nodes.remove(tex_n)
                except Exception:
                    pass
            for nt, prev_act in saved_active:
                try:
                    nt.nodes.active = prev_act
                except Exception:
                    pass
            try:
                bpy.data.images.remove(img)
            except Exception:
                pass

    if not baked_rel:
        return None
    return {"pbr": baked_rel, "surface_appearance": baked_sa}

# Preserve any pre-existing custom PBR/trim metadata for this scene, then purge stale entries for `name`
# so renamed/split chunks never leave legacy >20k entries behind in meshes.json.
prev_v4 = {
    k: v
    for k, v in reg.items()
    if isinstance(v, dict) and v.get("of") == name and v.get("source_v4")
}
for stale_k in list(prev_v4.keys()):
    reg.pop(stale_k, None)


def _tri_count(mesh) -> int:
    n = len(mesh.polygons)
    if n == 0:
        return 0
    counts = np.empty(n, dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", counts)
    return int(np.maximum(1, counts - 2).sum())


def _safe_piece_name(base: str, suffix: str, used_names: set[str]) -> str:
    if suffix:
        cand = f"{base[: max(1, 60 - len(suffix))]}{suffix}"
    else:
        cand = base[:60]
    if cand not in used_names:
        used_names.add(cand)
        return cand
    idx = 1
    while True:
        tag = f"_{idx:02d}"
        alt = f"{cand[: max(1, 60 - len(tag))]}{tag}"
        if alt not in used_names:
            used_names.add(alt)
            return alt
        idx += 1


def _prune_unused_materials(me) -> None:
    if len(me.materials) <= 1 or len(me.polygons) == 0:
        return
    n_polys = len(me.polygons)
    mat_idxs = np.empty(n_polys, dtype=np.int32)
    me.polygons.foreach_get("material_index", mat_idxs)
    used_idxs = sorted({int(i) for i in np.unique(mat_idxs) if 0 <= int(i) < len(me.materials)})
    if 0 < len(used_idxs) < len(me.materials):
        remap = {old_i: new_i for new_i, old_i in enumerate(used_idxs)}
        kept = [me.materials[i] for i in used_idxs]
        me.materials.clear()
        for km in kept:
            me.materials.append(km)
        new_idxs = np.array([remap.get(int(i), 0) for i in mat_idxs], dtype=np.int32)
        me.polygons.foreach_set("material_index", new_idxs)
        me.update()


def _find_upstream_image(sock, max_depth: int = 6):
    if sock is None or not sock.is_linked:
        return None
    seen = set()
    stack = [(sock, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth or cur in seen:
            continue
        seen.add(cur)
        for lk in getattr(cur, "links", ()):
            node = lk.from_node
            if node is None:
                continue
            if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None:
                return node.image
            for inp in getattr(node, "inputs", ()):
                if inp.is_linked:
                    stack.append((inp, depth + 1))
    return None


def _image_key(img) -> str | None:
    if img is None:
        return None
    fp = (getattr(img, "filepath", "") or "").strip()
    raw = os.path.basename(fp.replace("\\", "/")) if fp else (getattr(img, "name", "") or "").strip()
    if not raw:
        return None
    stem, _ext = os.path.splitext(raw)
    return stem or raw


def _extract_material_pbr(obj) -> dict:
    mats = [m for m in obj.data.materials if m is not None]
    mat_names = [m.name for m in mats]
    pbr = {}
    socket_map = (
        ("Base Color", "color"),
        ("Normal", "normal"),
        ("Roughness", "roughness"),
        ("Metallic", "metal"),
    )
    for m in mats:
        if not getattr(m, "use_nodes", False) or m.node_tree is None:
            continue
        bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        for sock_name, key in socket_map:
            if key in pbr:
                continue
            sock = bsdf.inputs.get(sock_name)
            img = _find_upstream_image(sock)
            ikey = _image_key(img)
            if ikey:
                pbr[key] = ikey
    sa = None
    if pbr:
        sa = {}
        for k, sa_prop in (("color", "ColorMap"), ("normal", "NormalMap"), ("roughness", "RoughnessMap"), ("metal", "MetalnessMap")):
            if k in pbr:
                sa[sa_prop] = pbr[k]
    is_glass = bool(mat_names) and all("glass" in mn.lower() for mn in mat_names)
    is_leaf = any(any(tok in mn.lower() for tok in ("leaf", "leaves", "foliage", "ivy")) for mn in mat_names)
    return {
        "materials": mat_names,
        "pbr": pbr,
        "surface_appearance": sa,
        "is_glass": is_glass,
        "is_leaf": is_leaf,
    }


def _extract_submesh_by_mask(src_obj, keep_mask: np.ndarray, new_name: str):
    bm = bmesh.new()
    bm.from_mesh(src_obj.data)
    bm.faces.ensure_lookup_table()
    to_del = [f for i, f in enumerate(bm.faces) if not bool(keep_mask[i])]
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
    loose_verts = [v for v in bm.verts if not v.link_faces]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
    if len(bm.faces) == 0:
        bm.free()
        return None
    me = bpy.data.meshes.new(new_name)
    bm.to_mesh(me)
    bm.free()
    for m in src_obj.data.materials:
        me.materials.append(m)
    me.update()
    _prune_unused_materials(me)
    obj = bpy.data.objects.new(new_name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _decimate_to_budget(obj, target_t: int, max_t: int) -> tuple[int, bool]:
    """Apply clean Blender COLLAPSE Decimate (preserving UVs/materials) toward target_t."""
    did_decimate = False
    tri_now = _tri_count(obj.data)
    if tri_now <= max_t:
        return tri_now, False

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj

    unrestricted_tried = False
    for p_idx in range(4):
        tri_now = _tri_count(obj.data)
        if tri_now <= target_t:
            break
        ratio = max(0.001, min(0.95, (target_t * 0.94) / float(tri_now)))
        mod = obj.modifiers.new(f"RobloxBudgetDecimate_{p_idx}", type="DECIMATE")
        mod.decimate_type = "COLLAPSE"
        if hasattr(mod, "use_collapse_triangulate"):
            mod.use_collapse_triangulate = True
        try:
            if p_idx == 0 and ratio >= 0.15:
                mod.delimit = {"MATERIAL", "UV"}
            elif p_idx <= 1:
                mod.delimit = {"MATERIAL"}
            else:
                mod.delimit = set()
                unrestricted_tried = True
        except Exception:
            unrestricted_tried = True
        mod.ratio = ratio
        bpy.ops.object.modifier_apply(modifier=mod.name)
        tri_after = _tri_count(obj.data)
        if tri_after < tri_now:
            did_decimate = True
        if tri_after <= target_t:
            tri_now = tri_after
            break
        # If COLLAPSE hit an irreducible topological floor (e.g. disconnected leaf cards), exit to splitter
        if tri_after >= int(tri_now * 0.97) and unrestricted_tried:
            tri_now = tri_after
            break
        tri_now = tri_after

    return _tri_count(obj.data), did_decimate


def _split_by_material(obj, base_name: str) -> list[tuple]:
    me = obj.data
    n_polys = len(me.polygons)
    if n_polys == 0 or len(me.materials) <= 1:
        return [(obj, _tri_count(me), "")]
    mat_idxs = np.empty(n_polys, dtype=np.int32)
    me.polygons.foreach_get("material_index", mat_idxs)
    unique_mats = [int(i) for i in np.unique(mat_idxs)]
    if len(unique_mats) <= 1:
        return [(obj, _tri_count(me), "")]
    pieces = []
    for mi, mat_i in enumerate(unique_mats):
        mask = mat_idxs == mat_i
        sub = _extract_submesh_by_mask(obj, mask, f"{base_name}_m{mi:02d}")
        if sub is not None:
            pieces.append((sub, _tri_count(sub.data), f"_m{mi:02d}"))
    bpy.data.objects.remove(obj, do_unlink=True)
    return pieces


def _spatial_bisect_to_budget(obj, orig_tris: int, target_t: int, max_t: int, base_name: str, depth: int = 0) -> list[tuple]:
    """Recursively bisect a mesh along its longest centroid axis until every chunk is <= target_t <= max_t."""
    me = obj.data
    n_polys = len(me.polygons)
    cur_tris = _tri_count(me)
    if cur_tris <= target_t or n_polys <= 1 or depth >= 16:
        return [(obj, max(orig_tris, cur_tris))]

    loop_totals = np.empty(n_polys, dtype=np.int32)
    me.polygons.foreach_get("loop_total", loop_totals)
    poly_tris = np.maximum(1, loop_totals - 2)

    centers = np.empty(n_polys * 3, dtype=np.float32)
    me.polygons.foreach_get("center", centers)
    centers = centers.reshape((n_polys, 3))
    span = centers.max(axis=0) - centers.min(axis=0)
    axis = int(np.argmax(span))

    order = np.argsort(centers[:, axis], kind="mergesort")
    cum = np.cumsum(poly_tris[order])
    half_tris = cur_tris * 0.5
    split_k = int(np.searchsorted(cum, half_tris, side="right"))
    split_k = max(1, min(n_polys - 1, split_k))

    left_mask = np.zeros(n_polys, dtype=bool)
    left_mask[order[:split_k]] = True
    right_mask = ~left_mask

    left_tris_est = int(poly_tris[left_mask].sum())
    right_tris_est = max(1, cur_tris - left_tris_est)
    orig_left = max(left_tris_est, int(round(orig_tris * (left_tris_est / float(max(1, cur_tris))))))
    orig_right = max(right_tris_est, orig_tris - orig_left)

    left_obj = _extract_submesh_by_mask(obj, left_mask, f"{base_name}_L{depth}")
    right_obj = _extract_submesh_by_mask(obj, right_mask, f"{base_name}_R{depth}")
    bpy.data.objects.remove(obj, do_unlink=True)

    out = []
    if left_obj is not None:
        if _tri_count(left_obj.data) > target_t:
            out.extend(_spatial_bisect_to_budget(left_obj, orig_left, target_t, max_t, f"{base_name}a", depth + 1))
        else:
            out.append((left_obj, orig_left))
    if right_obj is not None:
        if _tri_count(right_obj.data) > target_t:
            out.extend(_spatial_bisect_to_budget(right_obj, orig_right, target_t, max_t, f"{base_name}b", depth + 1))
        else:
            out.append((right_obj, orig_right))
    return out


def _enforce_tri_budget(obj, base_name: str, target_t: int, max_t: int, used_names: set[str]) -> list[dict]:
    """Guarantee 100% of output piece objects are <= max_t (targeting target_t), recording exact stats."""
    orig_total = _tri_count(obj.data)
    if orig_total <= max_t:
        pname = _safe_piece_name(base_name, "", used_names)
        obj.name = pname
        return [{
            "obj": obj,
            "name": pname,
            "original_tris": orig_total,
            "decimated": False,
            "budget_method": "none",
        }]

    # Step 1: Split multi-material over-budget meshes by material FIRST so each Roblox MeshPart keeps
    # single-material SurfaceAppearance fidelity and high-poly foliage never crushes trunk/pot geometry.
    mat_parts = _split_by_material(obj, base_name)
    did_mat_split = len(mat_parts) > 1

    final_pieces = []
    for sub_obj, sub_orig_tris, mat_suffix in mat_parts:
        sub_base = f"{base_name}{mat_suffix}"
        if sub_orig_tris <= max_t:
            pname = _safe_piece_name(base_name, mat_suffix, used_names)
            sub_obj.name = pname
            final_pieces.append({
                "obj": sub_obj,
                "name": pname,
                "original_tris": sub_orig_tris,
                "decimated": False,
                "budget_method": "material_split" if did_mat_split else "none",
            })
            continue

        # Step 2: Apply clean Blender COLLAPSE Decimate (preserving UVs & materials)
        tri_after, did_dec = _decimate_to_budget(sub_obj, target_t, max_t)
        methods = []
        if did_mat_split:
            methods.append("material_split")
        if did_dec:
            methods.append("decimate")

        if tri_after <= max_t:
            pname = _safe_piece_name(base_name, mat_suffix, used_names)
            sub_obj.name = pname
            final_pieces.append({
                "obj": sub_obj,
                "name": pname,
                "original_tris": sub_orig_tris,
                "decimated": did_dec,
                "budget_method": "+".join(methods) if methods else "none",
            })
            continue

        # Step 3: Irreducible floor (e.g. disconnected leaf cards on jacaranda_tree) -> spatial chunk split!
        methods.append("spatial_split")
        method_str = "+".join(methods)
        chunks = _spatial_bisect_to_budget(sub_obj, sub_orig_tris, target_t, max_t, sub_base)
        for ci, (c_obj, c_orig_tris) in enumerate(chunks):
            pname = _safe_piece_name(base_name, f"{mat_suffix}_c{ci:02d}", used_names)
            c_obj.name = pname
            final_pieces.append({
                "obj": c_obj,
                "name": pname,
                "original_tris": c_orig_tris,
                "decimated": did_dec,
                "budget_method": method_str,
            })

    return final_pieces


# Export targeted playable collections as budgeted Roblox MeshParts!
# Separate structural/walkable collision (CanCollide=true) from decorative foliage/clutter/glass/trim (false)!
_SKY_BACKDROP_TOKENS = (
    "atmosphere",
    "skyline_",
    "skybackdrop",
    "sky_backdrop",
    "gasgiant",
    "gas_giant",
    "planetring",
    "planet_ring",
    "starfield",
    "exoplanet_moon",
    "planet_moon",
    "lightshaft",
    "light_shaft",
    "godray",
    "god_ray",
    "volumetric_shaft",
)
_DECORATIVE_NAME_TOKENS = (
    "_glass",
    "glass",
    "_awning",
    "awning",
    "_sign",
    "_chalkboard",
    "_art",
    "_iron",
    "_brass",
    "_trim",
    "_noren",
    "_lantern",
    "_balcony",
    "_downspout",
    "_railing",
    "_wire",
    "_bulb",
    "_ocean",
    "ocean",
    "_water",
    "water_plane",
    "_foliage",
    "_ivy",
    "_leaf",
    "_leaves",
    "_weed",
    "magma",
    "lava",
    "fissure",
    "crystal_cluster",
    "crystal_spire",
    "biolum_crystal",
    "hologram",
    "holo_display",
    "holo_map",
    "holo_proj",
    "beacon",
    "light_strip",
    "strip_light",
    "spore_pod",
    "reactor_core",
    "decal",
    "waterfall",
    "poolwater",
    "reflectingpool",
    "water_spout",
    "foam",
)
_STRUCTURAL_NAME_TOKENS = (
    "_floor",
    "_stair",
    "_ramp",
    "_steps",
    "_plinth",
    "_exterior",
    "_interior",
    "_wall",
    "_roof",
    "_sidewalk",
    "_curb",
    "_asphalt",
    "_alley",
    "_cobble",
    "_terrace",
    "_promenade",
    "_boardwalk",
    "_deck",
    "_seawall",
    "_barcounter",
    "_counter",
    "_shelf",
    "terrain",
    "basalt",
    "catwalk",
    "bridge",
    "tunnel",
    "corridor",
    "mezzanine",
    "foundation",
    "pier",
    "biodome",
    "roverbay",
    "cantina",
    "holotable",
    "workbench",
    "relicpedestal",
    "conservatory",
    "cloister",
    "aqueduct",
    "orrerypodium",
    "library",
    "poolrim",
)
_DECORATIVE_MAT_TOKENS = (
    "glass",
    "water",
    "ocean",
    "bulb",
    "lantern",
    "magma",
    "lava",
    "biolum_crystal",
    "holo_cyan",
    "beacon_amber",
    "tungsten_interior",
    "reactor_core",
    "decal",
    "waterfall",
    "light_shaft",
)


def _is_sky_backdrop(obj) -> bool:
    if hasattr(obj, "get") and (bool(obj.get("v4_sky_backdrop")) or bool(obj.get("v4_light_shaft"))):
        return True
    nm = obj.name.lower()
    return any(tok in nm for tok in _SKY_BACKDROP_TOKENS)


def _classify_obj_collision(obj, col_name: str) -> tuple[bool, str]:
    if hasattr(obj, "get") and (bool(obj.get("v4_decal")) or bool(obj.get("v4_water"))):
        return False, "decorative"
    if col_name in ("Botanical_Foliage", "Hero_Props_And_Clutter", "V4_Lights"):
        return False, "decorative"
    nm = obj.name.lower()
    if any(tok in nm for tok in ("decal", "waterfall", "poolwater", "reflectingpool", "water_spout")):
        return False, "decorative"
    mats_l = [m.name.lower() for m in obj.data.materials if m is not None]
    if mats_l and all(any(tok in m for tok in _DECORATIVE_MAT_TOKENS) for m in mats_l):
        return False, "decorative"
    srole = str(obj.get("v4_support_role", "")).strip().lower() if hasattr(obj, "get") else ""
    if srole in ("floor", "counter", "shelf", "terrace", "ground", "steps", "plinth", "deck", "bridge", "catwalk", "terrain"):
        return True, "structural"
    is_water_plane = ("ocean" in nm or "_water" in nm) and "waterfront" not in nm
    is_bridge_or_walk = any(st in nm for st in ("bridge", "catwalk", "deck", "pier", "stair", "ramp", "floor", "tunnel"))
    is_magma_surface = any(tok in nm for tok in ("magma", "lava", "fissure")) and not is_bridge_or_walk
    is_crystal_or_holo = any(
        tok in nm
        for tok in ("crystal_cluster", "crystal_spire", "biolum_crystal", "hologram", "holo_map", "holo_display", "beacon", "spore_pod")
    )
    if is_water_plane or is_magma_surface or is_crystal_or_holo:
        return False, "decorative"
    if any(tok in nm for tok in _DECORATIVE_NAME_TOKENS) and not any(tok in nm for tok in _STRUCTURAL_NAME_TOKENS):
        return False, "decorative"
    if col_name in ("Architecture", "Street_And_Alley", "Terrain"):
        return True, "structural"
    return False, "decorative"


target_cols = [
    "Terrain",
    "Architecture",
    "Street_And_Alley",
    "Botanical_Foliage",
    "Hero_Props_And_Clutter",
]

used_names: set[str] = set()
exported = []
baked_pieces: list[str] = []
for col_name in target_cols:
    col = bpy.data.collections.get(col_name)
    if not col:
        continue
    mesh_objs = [o for o in col.all_objects if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0]
    if not mesh_objs:
        continue

    # Partition into structural (CanCollide=true) vs decorative (CanCollide/CanQuery/CanTouch=false)
    # so decorative glass/trim/awnings/magma/crystals are never merged into colliding structural hulls!
    buckets = {"structural": [], "decorative": []}
    for o in mesh_objs:
        if _is_sky_backdrop(o):
            continue
        _is_col, cls_label = _classify_obj_collision(o, col_name)
        buckets[cls_label].append(o)

    batch_idx = 0
    for cls_label in ("structural", "decorative"):
        cls_objs = buckets[cls_label]
        if not cls_objs:
            continue
        collide = cls_label == "structural"

        # Chunk objects into <= target_tris batches; isolate single high-poly objects (> target_tris)
        # so decimating a huge model never degrades unrelated nearby small props!
        batches = []
        cur_batch, cur_tris = [], 0
        for o in cls_objs:
            t_est = _tri_count(o.data)
            if t_est == 0:
                continue
            if t_est > target_tris:
                if cur_batch:
                    batches.append(cur_batch)
                    cur_batch, cur_tris = [], 0
                batches.append([o])
                continue
            if cur_batch and cur_tris + t_est > target_tris:
                batches.append(cur_batch)
                cur_batch, cur_tris = [], 0
            cur_batch.append(o)
            cur_tris += t_est
        if cur_batch:
            batches.append(cur_batch)

        for batch in batches:
            bi = batch_idx
            batch_idx += 1
            base_pname = f"{name}__{col_name.lower()}_{bi:02d}"
            src_names = [src.name for src in batch]
            # Duplicate & join batch into a clean export mesh
            bpy.ops.object.select_all(action="DESELECT")
            dups = []
            for src in batch:
                dup = src.copy()
                dup.data = src.data.copy()
                bpy.context.scene.collection.objects.link(dup)
                dup.select_set(True)
                dups.append(dup)
            bpy.context.view_layer.objects.active = dups[0]
            bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
            bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
            if len(dups) > 1:
                bpy.ops.object.join()
            merged = bpy.context.view_layer.objects.active
            merged.name = base_pname

            # Enforce hard <= max_tris (20,000) Roblox MeshPart ceiling (targeting target_tris = 18,500)!
            budgeted_pieces = _enforce_tri_budget(merged, base_pname, target_tris, max_tris, used_names)

            for piece in budgeted_pieces:
                pobj = piece["obj"]
                pname = piece["name"]
                orig_tris = int(piece["original_tris"])
                was_decimated = bool(piece["decimated"])
                budget_method = str(piece["budget_method"])

                # Compute world placement (Roblox coords: X=bx, Y=bz, Z=-by)
                vs = pobj.data.vertices
                if not vs or len(pobj.data.polygons) == 0:
                    bpy.data.objects.remove(pobj, do_unlink=True)
                    continue
                pbr_info = _extract_material_pbr(pobj)
                prev_entry = prev_v4.get(pname) or {}

                # Smart procedural Cycles-to-Roblox PBR baking BEFORE recentering vertices so world-space
                # shaders (4-layer terrain elevation, crevice dirt, magma fissures) bake at exact world coords!
                was_baked_pbr = False
                if (
                    bake_pbr
                    and len(baked_pieces) < max_baked_pieces
                    and not pbr_info["pbr"].get("color")
                    and not pbr_info["is_glass"]
                    and pbr_info["materials"]
                ):
                    baked_res = _bake_procedural_pbr(pobj, pname, out_dir)
                    if baked_res is not None:
                        pbr_info["pbr"] = dict(baked_res["pbr"])
                        pbr_info["surface_appearance"] = dict(baked_res["surface_appearance"])
                        baked_pieces.append(pname)
                        was_baked_pbr = True

                # Re-center vertices to bottom-center for Roblox MeshPart origin
                vs = pobj.data.vertices
                co_arr = np.empty(len(vs) * 3, dtype=np.float32)
                vs.foreach_get("co", co_arr)
                co_arr = co_arr.reshape((-1, 3))
                mn = co_arr.min(axis=0)
                mx = co_arr.max(axis=0)
                cx = float(0.5 * (mn[0] + mx[0]))
                cy = float(0.5 * (mn[1] + mx[1]))
                z0 = float(mn[2])
                co_arr[:, 0] -= cx
                co_arr[:, 1] -= cy
                co_arr[:, 2] -= z0
                vs.foreach_set("co", co_arr.ravel())
                pobj.data.update()

                # Re-verify collision class on single-material split pieces (e.g. glass split off an arch batch)
                piece_collide = collide and (not pbr_info["is_glass"]) and (not pbr_info["is_leaf"])
                piece_cls = "structural" if piece_collide else "decorative"

                fbx_out = os.path.join(out_dir, f"{pname}.fbx")
                json_out = os.path.join(out_dir, f"{pname}.mesh.json")
                MB.export_fbx(pobj, fbx_out)
                shutil.rmtree(os.path.join(out_dir, f"{pname}.fbm"), ignore_errors=True)
                data = MB.mesh_json(pobj, json_out, True)
                exported_tris = int(data["tris"])
                if exported_tris > max_tris:
                    bpy.data.objects.remove(pobj, do_unlink=True)
                    raise RuntimeError(
                        f"Hard Roblox tri-budget violation on '{pname}': {exported_tris} > {max_tris}"
                    )

                # Clamp every axis to >= 0.05 studs (Roblox BasePart/MeshPart min dimension; avoids flat-plane 0-size errors)
                sz = [max(0.05, round(data["max"][i] - data["min"][i], 4)) for i in range(3)]
                reg_entry = {
                    "kind": "piece",
                    "tris": exported_tris,
                    "original_tris": orig_tris,
                    "exported_tris": exported_tris,
                    "decimated": was_decimated,
                    "budget_method": budget_method,
                    "collision_class": piece_cls,
                    "size": sz,
                    "min": data["min"],
                    "textured": True,
                    "foliage": col_name == "Botanical_Foliage" or bool(pbr_info["is_leaf"]),
                    "glass": bool(pbr_info["is_glass"]),
                    "fbx": f"{pname}.fbx",
                    "of": name,
                    "source_v4": True,
                }
                if pbr_info["materials"]:
                    reg_entry["materials"] = pbr_info["materials"]
                if pbr_info["pbr"]:
                    reg_entry["pbr"] = pbr_info["pbr"]
                elif isinstance(prev_entry.get("pbr"), dict):
                    reg_entry["pbr"] = prev_entry["pbr"]
                if pbr_info["surface_appearance"]:
                    reg_entry["surface_appearance"] = pbr_info["surface_appearance"]
                if was_baked_pbr:
                    reg_entry["baked_pbr"] = True
                for keep_key in ("trim", "trim_prefix", "tiling_pbr"):
                    if keep_key in prev_entry and keep_key not in reg_entry:
                        reg_entry[keep_key] = prev_entry[keep_key]

                reg[pname] = reg_entry
                exp_rec = {
                    "mesh": pname,
                    "collection": col_name,
                    "source_objects": src_names,
                    "tris": exported_tris,
                    "original_tris": orig_tris,
                    "exported_tris": exported_tris,
                    "decimated": was_decimated,
                    "budget_method": budget_method,
                    "collision_class": piece_cls,
                    "materials": pbr_info["materials"],
                    "pos_rbx": [round(cx, 3), round(z0, 3), round(-cy, 3)],
                    "size": sz,
                    "height": sz[1],
                    "collide": piece_collide,
                    "query": piece_collide,
                    "touch": piece_collide,
                }
                if "pbr" in reg_entry:
                    exp_rec["pbr"] = reg_entry["pbr"]
                if "surface_appearance" in reg_entry:
                    exp_rec["surface_appearance"] = reg_entry["surface_appearance"]
                if was_baked_pbr:
                    exp_rec["baked_pbr"] = True
                exported.append(exp_rec)
                bpy.data.objects.remove(pobj, do_unlink=True)

with open(reg_path, "w", encoding="utf-8", newline="\n") as fh:
    json.dump(reg, fh, indent=2)

print(json.dumps({
    "status": "pass",
    "name": name,
    "max_tris": max_tris,
    "target_tris": target_tris,
    "pieces": len(exported),
    "structural_pieces": sum(1 for e in exported if e["collide"]),
    "decorative_pieces": sum(1 for e in exported if not e["collide"]),
    "decimated_pieces": sum(1 for e in exported if e["decimated"]),
    "baked_pbr_count": len(baked_pieces),
    "baked_pieces": baked_pieces,
    "max_piece_tris": max((e["exported_tris"] for e in exported), default=0),
    "original_total_tris": sum(e["original_tris"] for e in exported),
    "total_tris": sum(e["exported_tris"] for e in exported),
    "all_within_budget": all(e["exported_tris"] <= max_tris for e in exported),
    "exported": exported,
}))
'''


_POI_KIND_MAP: dict[str, str] = {
    "kitpoidoor": "door",
    "door": "door",
    "kitpoielevator": "elevator",
    "elevator": "elevator",
    "kitpoiswitch": "switch",
    "switch": "switch",
    "kitpoiterminal": "terminal",
    "terminal": "terminal",
    "kitpoiseat": "seat",
    "seat": "seat",
    "kitpoiarea": "area_trigger",
    "area_trigger": "area_trigger",
    "area": "area_trigger",
}


def build_poi_spec_from_scene(spec: dict[str, Any], name: str) -> dict[str, Any]:
    """Build a `poi_builder.compile_poi` spec from `spec['poi']` or `spec['pois']` (with 6-POI fallback when absent)."""
    custom_poi = spec.get("poi")
    if isinstance(custom_poi, dict) and isinstance(custom_poi.get("interactions"), list) and custom_poi["interactions"]:
        return custom_poi

    raw_pois = spec.get("pois")
    if isinstance(raw_pois, list) and len(raw_pois) > 0:
        mood = resolve_lighting_mood(spec)
        interactions: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx, item in enumerate(raw_pois):
            if not isinstance(item, dict):
                continue
            raw_kind = str(item.get("type") or item.get("kind") or item.get("tag") or "").strip().lower()
            itype = _POI_KIND_MAP.get(raw_kind)
            if not itype:
                continue
            raw_name = str(item.get("id") or item.get("name") or f"{name}_{itype}_{idx}").strip()
            base_id = re.sub(r"[^A-Za-z0-9_]+", "_", raw_name).strip("_") or f"{itype}_{idx}"
            iid = base_id
            dup_n = 2
            while iid in seen_ids:
                iid = f"{base_id}_{dup_n}"
                dup_n += 1
            seen_ids.add(iid)

            if isinstance(item.get("pos"), list) and len(item["pos"]) == 3:
                pos = [round(float(v), 3) for v in item["pos"]]
            elif isinstance(item.get("location"), list) and len(item["location"]) == 3:
                bx, by, bz = [float(v) for v in item["location"]]
                pos = [round(bx, 3), round(bz, 3), round(-by, 3)]
            else:
                pos = [0.0, 2.0, 0.0]

            pretty = raw_name.replace("_", " ").strip()
            entry: dict[str, Any] = {
                "id": iid,
                "type": itype,
                "pos": pos,
                "prompt": str(item.get("prompt") or f"Use {pretty}"),
            }
            if item.get("range") is not None:
                entry["range"] = float(item["range"])
            if item.get("cooldown") is not None:
                entry["cooldown"] = float(item["cooldown"])
            if itype == "door":
                entry["style"] = str(item.get("style") or "hinged")
                entry["open_angle"] = float(item.get("open_angle", 95.0))
                entry["starts_open"] = bool(item.get("starts_open", True))
                sz = item.get("size")
                entry["size"] = (
                    [float(v) for v in sz]
                    if isinstance(sz, list) and len(sz) == 3
                    else [6.0, 9.6, 0.36]
                )
                entry["prompt"] = str(item.get("prompt") or f"Open / Close {pretty}")
            elif itype == "switch":
                entry["target"] = str(item.get("target") or f"{iid}_Lights")
                entry["prompt"] = str(item.get("prompt") or f"Toggle {pretty}")
            elif itype == "terminal":
                entry["action"] = str(item.get("action") or f"open_{iid.lower()}")
                entry["prompt"] = str(item.get("prompt") or f"Access {pretty}")
            elif itype == "seat":
                entry["prompt"] = str(item.get("prompt") or f"Sit at {pretty}")
            elif itype == "elevator":
                stops = item.get("stops")
                entry["stops"] = stops if isinstance(stops, list) and len(stops) >= 2 else [0, 1]
            elif itype == "area_trigger":
                sz = item.get("size")
                entry["size"] = (
                    [float(v) for v in sz]
                    if isinstance(sz, list) and len(sz) == 3
                    else [16.0, 12.0, 16.0]
                )
                entry["mood"] = str(item.get("mood") or mood)
                if item.get("acoustics"):
                    entry["acoustics"] = str(item["acoustics"])
                entry["prompt"] = str(item.get("prompt") or f"Enter {pretty}")
            interactions.append(entry)

        if interactions:
            return {
                "id": f"{name}_poi",
                "origin": [0.0, 0.52, 0.0],
                "yaw": 0.0,
                "interactions": interactions,
            }

    return {
        "id": f"{name}_poi",
        "origin": [0.0, 0.52, 0.0],
        "yaw": 0.0,
        "interactions": [
            {"id": "cafe_front_door", "type": "door", "style": "hinged", "open_angle": 95.0, "starts_open": True, "pos": [-7.5, 5.2, 11.65], "size": [6.0, 9.6, 0.36], "prompt": "Open / Close Roast & Bloom Door"},
            {"id": "cafe_lights", "type": "switch", "target": "CafePendantLights", "pos": [-3.6, 5.4, 10.3], "prompt": "Toggle Cafe Pendant Lights"},
            {"id": "espresso_bar", "type": "terminal", "pos": [3.5, 4.6, -5.4], "prompt": "Order Artisan Espresso", "action": "open_cafe_menu"},
            {"id": "upstairs_desk", "type": "terminal", "pos": [-4.0, 17.8, 9.0], "prompt": "Use Studio Laptop", "action": "open_studio_console"},
            {"id": "bistro_seat", "type": "seat", "pos": [4.5, 2.2, 5.2], "prompt": "Sit at Bistro Table"},
            {"id": "cafe_interior_zone", "type": "area_trigger", "pos": [0.0, 14.5, 0.0], "size": [27.5, 27.0, 21.5], "mood": "warm_cafe", "acoustics": "indoor_wood"},
        ],
    }


def export_v4_to_roblox(
    scene_spec_path: str,
    style_mode: str = "cinema_blender",
    out_meshes: str = "build/worldmeshes",
    out_world: str | None = None,
    max_tris: int = DEFAULT_MAX_TRIS,
    target_tris: int | None = None,
    bake_sky: bool = True,
    skies_dir: str | None = None,
    bake_pbr: bool = False,
    bake_res: int = 512,
    bake_samples: int = 8,
    max_baked_pieces: int = 12,
) -> dict[str, Any]:
    """Export a compiled World v4 `.blend` scene to Roblox Studio MeshParts + HDRI-matched Lighting/Sky + Walkable Collision + Enterable POIs."""
    t0 = time.time()
    eff_max_tris, eff_target_tris = resolve_tri_budget(max_tris=max_tris, target_tris=target_tris)
    spec = json.load(open(os.path.abspath(scene_spec_path), encoding="utf-8"))
    name = str(spec.get("name") or "WorldV4Scene")
    out_dir = os.path.abspath(str(spec.get("out_dir") or os.path.join(REPO_ROOT, "build", "worlds_v4", name)))
    blend_path = os.path.join(out_dir, f"{name}_{style_mode}.blend")
    if not os.path.isfile(blend_path):
        raise FileNotFoundError(f"Blend file not found: {blend_path} (run scene_composer.py first)")

    blender_exe = _find_blender()
    if not blender_exe:
        raise RuntimeError("Blender executable not found")

    out_meshes_abs = os.path.abspath(out_meshes)
    work_dir = os.path.join(out_dir, "_roblox_export")
    os.makedirs(work_dir, exist_ok=True)
    cfg_path = os.path.join(work_dir, "export_cfg.json")
    py_path = os.path.join(work_dir, "export_run.py")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({
            "blend_path": blend_path,
            "out_meshes": out_meshes_abs,
            "name": f"{name}_v4",
            "max_tris": eff_max_tris,
            "target_tris": eff_target_tris,
            "bake_pbr": bool(bake_pbr),
            "bake_res": int(bake_res),
            "bake_samples": int(bake_samples),
            "max_baked_pieces": int(max_baked_pieces),
            "world_dir": WORLD_DIR,
        }, fh, indent=2)
    with open(py_path, "w", encoding="utf-8") as fh:
        fh.write(_BLENDER_EXPORT_SCRIPT)

    proc = subprocess.run(
        [blender_exe, "-b", "--factory-startup", "--python-exit-code", "2", "-P", py_path, "--", cfg_path],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=360,
        check=False,
    )
    parsed: dict[str, Any] = {}
    for line in reversed((proc.stdout or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                parsed = json.loads(s)
                break
            except Exception:
                continue
    if proc.returncode != 0 or parsed.get("status") != "pass":
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-15:]
        raise RuntimeError(f"Roblox v4 export failed (exit {proc.returncode}):\n" + "\n".join(tail))

    exported_pieces = parsed.get("exported") or []
    over_budget = [e for e in exported_pieces if int(e.get("exported_tris", e.get("tris", 0))) > eff_max_tris]
    if over_budget:
        bad = ", ".join(f"{e['mesh']}={e.get('exported_tris', e.get('tris'))}" for e in over_budget)
        raise RuntimeError(f"Exported piece(s) exceeded hard max_tris={eff_max_tris}: {bad}")

    # Bake / reference 6-face Roblox Sky cubemap via kit/world/sky_blender.py + HDRI-matched Lighting!
    if bake_sky:
        sky_info = bake_roblox_sky_cubemap(spec, name=name, blender_exe=blender_exe, skies_dir=skies_dir)
    else:
        sky_info = {"status": "disabled", "sky_name": None}
    bp_lighting, manifest_lighting = build_roblox_lighting(spec, sky_name=sky_info.get("sky_name"))

    # Compile Enterable POI interactables from scene spec (`poi` / `pois`, falling back to default 6-POI spec)
    poi_spec = build_poi_spec_from_scene(spec, name)
    poi_res = poi_builder.compile_poi(poi_spec)
    if poi_res.get("status") != "pass":
        raise RuntimeError(f"POI compilation failed: {poi_res.get('issues')}")

    # Emit playable Roblox world blueprint referencing exported MeshParts + walkable collision + Enterable POIs!
    # Keep BaseGround + walkable promenade/plaza unobstructed under open doorways & stairways for R6/R15 nav.
    ground_mat = {
        "coastal_waterfront": "sidewalk",
        "twilight_alley": "asphalt",
    }.get(str(spec.get("ground_mode") or "").lower(), "asphalt")
    build_steps: list[dict[str, Any]] = [
        {"floor": {"name": "BaseGround", "center": [0, 0, 20], "size": [280, 220], "thickness": 1.0, "mat": ground_mat}},
    ]
    for e in exported_pieces:
        is_col = bool(e["collide"])
        raw_sz = e.get("size") or [0.05, max(0.05, float(e["height"])), 0.05]
        sy = max(0.05, float(raw_sz[1]))
        max_axis = max(float(raw_sz[0]), sy, float(raw_sz[2]))
        if max_axis > 2040.0:
            emit_height = max(0.05, round(sy * (2040.0 / max_axis), 4))
        else:
            emit_height = round(sy, 4)
        mstep: dict[str, Any] = {
            "mesh": e["mesh"],
            "pos": e["pos_rbx"],
            "height": emit_height,
            "yaw": 0,
            "mat": "arch_fallback",
            "collide": is_col,
        }
        if not is_col:
            mstep["query"] = False
            mstep["touch"] = False
        build_steps.append({"mesh": mstep})
    poi_steps = poi_res.get("steps") or []
    build_steps.extend(poi_steps)

    spawn_pos = spec.get("roblox_spawn")
    if not (isinstance(spawn_pos, list) and len(spawn_pos) == 3):
        spawn_pos = [-7.5, 0.55, 16.5]
    build_steps.append({"spawn": {"pos": [float(v) for v in spawn_pos], "mat": "sidewalk"}})

    bp = {
        "name": f"{name}_V4_World",
        "palette": {
            "asphalt": {"color": [46, 48, 52], "material": "Asphalt"},
            "sidewalk": {"color": [156, 152, 146], "material": "Concrete"},
            "arch_fallback": {"color": [158, 96, 76], "material": "Brick"},
            "door_wood": {"color": [74, 48, 30], "material": "Wood"},
            "brass_accent": {"color": [196, 158, 72], "material": "Metal"},
            "metal_trim": {"color": [42, 46, 52], "material": "Metal"},
            "wood_trim": {"color": [108, 72, 46], "material": "Wood"},
            "glass_clear": {"color": [196, 220, 232], "material": "Glass"},
        },
        "lighting": bp_lighting,
        "build": build_steps,
    }
    world_out = os.path.abspath(out_world or os.path.join(REPO_ROOT, "build", "worlds", f"{name}_v4_roblox.json"))
    os.makedirs(os.path.dirname(world_out), exist_ok=True)
    with open(world_out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(bp, fh, indent=2)

    poi_tags = sorted({
        tag
        for step in poi_steps
        for tag in ((step.get("part") or {}).get("tags") or [])
    })
    manifest = {
        "status": "pass",
        "name": name,
        "style_mode": style_mode,
        "max_tris": eff_max_tris,
        "target_tris": eff_target_tris,
        "pieces": parsed["pieces"],
        "structural_pieces": parsed.get("structural_pieces", sum(1 for e in exported_pieces if e.get("collide"))),
        "decorative_pieces": parsed.get("decorative_pieces", sum(1 for e in exported_pieces if not e.get("collide"))),
        "decimated_pieces": parsed.get("decimated_pieces", sum(1 for e in exported_pieces if e.get("decimated"))),
        "baked_pbr_count": int(parsed.get("baked_pbr_count", len(parsed.get("baked_pieces") or []))),
        "baked_pieces": list(parsed.get("baked_pieces") or []),
        "max_piece_tris": parsed["max_piece_tris"],
        "original_total_tris": parsed.get("original_total_tris", sum(int(e.get("original_tris", e["tris"])) for e in exported_pieces)),
        "total_tris": parsed["total_tris"],
        "all_within_budget": bool(parsed.get("all_within_budget", True)) and parsed["max_piece_tris"] <= eff_max_tris,
        "lighting": manifest_lighting,
        "sky": sky_info,
        "poi_count": poi_res.get("count", 0),
        "poi_tags": poi_tags,
        "world_blueprint": world_out.replace("\\", "/"),
        "out_meshes": out_meshes_abs.replace("\\", "/"),
        "exported": exported_pieces,
        "time_s": round(time.time() - t0, 2),
    }
    manifest_work = os.path.join(work_dir, "export_manifest.json")
    manifest_meshes = os.path.join(out_meshes_abs, f"{name}_v4_manifest.json")
    for mp in (manifest_work, manifest_meshes):
        with open(mp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(manifest, fh, indent=2)

    return {
        "status": "pass",
        "name": name,
        "max_tris": eff_max_tris,
        "target_tris": eff_target_tris,
        "pieces": parsed["pieces"],
        "structural_pieces": manifest["structural_pieces"],
        "decorative_pieces": manifest["decorative_pieces"],
        "decimated_pieces": manifest["decimated_pieces"],
        "baked_pbr_count": manifest["baked_pbr_count"],
        "baked_pieces": manifest["baked_pieces"],
        "max_piece_tris": parsed["max_piece_tris"],
        "original_total_tris": manifest["original_total_tris"],
        "total_tris": parsed["total_tris"],
        "all_within_budget": manifest["all_within_budget"],
        "lighting_mood": manifest_lighting["LightingMood"],
        "sky": sky_info.get("sky_name"),
        "poi_count": poi_res.get("count", 0),
        "poi_tags": poi_tags,
        "manifest": manifest_meshes.replace("\\", "/"),
        "world_blueprint": world_out.replace("\\", "/"),
        "out_meshes": out_meshes_abs.replace("\\", "/"),
        "time_s": manifest["time_s"],
    }


def emit_world_prop_roblox(
    name: str,
    mesh_objs: Any,
    out_dir: str,
    textures: dict[str, Any] | None = None,
    lod_objs: Any = None,
    collision_objs: list[Any] | None = None,
    *,
    armature_objs: list[Any] | None = None,
    source_unit_scale: str = "studs",
    max_tris_per_mesh: int = 10_000,
    max_tex_res: int = 1024,
    flatten_dual_uv: bool = True,
    export_fbx: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    """Bridge World v4 prop/building export directly to ``kit.engines.roblox_emit``.

    Enforces Roblox Studio's 10,000-tri per-MeshPart budget, <=1024px SurfaceAppearance
    separate PBR maps, Dual-UV -> Single-UV0 flattening, and separated LOD/collision FBX files.
    """
    kit_dir = os.path.join(REPO_ROOT, "kit")
    engines_dir = os.path.join(kit_dir, "engines")
    for p in (kit_dir, engines_dir):
        if p not in sys.path:
            sys.path.insert(0, p)
    import roblox_emit  # noqa: PLC0415

    return roblox_emit.emit_roblox_asset(
        name,
        mesh_objs,
        out_dir,
        textures=textures,
        lod_objs=lod_objs,
        collision_objs=collision_objs,
        export_fbx=export_fbx,
        armature_objs=armature_objs,
        source_unit_scale=source_unit_scale,
        max_tris_per_mesh=max_tris_per_mesh,
        max_tex_res=max_tex_res,
        flatten_dual_uv=flatten_dual_uv,
        **kwargs,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="world v4 export-roblox")
    ap.add_argument("scene_spec", help="Path to scene_v4.json")
    ap.add_argument("--style", default="cinema_blender")
    ap.add_argument("--out-meshes", default="build/worldmeshes")
    ap.add_argument("--out-world", default=None)
    ap.add_argument("--max-tris", type=int, default=DEFAULT_MAX_TRIS)
    ap.add_argument("--target-tris", type=int, default=None)
    ap.add_argument("--no-sky", action="store_true", help="Skip 6-face Roblox Sky cubemap baking")
    ap.add_argument("--bake-pbr", action="store_true", help="Bake procedural Cycles materials into 512px Diffuse/Roughness/Normal PNGs")
    ap.add_argument("--bake-res", type=int, default=512)
    ap.add_argument("--bake-samples", type=int, default=8)
    args = ap.parse_args(argv)
    res = export_v4_to_roblox(
        args.scene_spec,
        style_mode=args.style,
        out_meshes=args.out_meshes,
        out_world=args.out_world,
        max_tris=args.max_tris,
        target_tris=args.target_tris,
        bake_sky=not args.no_sky,
        bake_pbr=args.bake_pbr,
        bake_res=args.bake_res,
        bake_samples=args.bake_samples,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
