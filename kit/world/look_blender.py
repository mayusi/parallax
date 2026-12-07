"""look_blender.py — the world at EYE LEVEL (runs inside Blender): kit world look <Name>.

blender -b --factory-startup -P kit/world/look_blender.py -- build/worlds/<name>.json <out_dir> [--res 1920x1080] [--rig r6|r15|both] [--hlod <hlod_manifest.json>]
Builds the compiled world (parts: Block / Ball / Cylinder / Wedge with their colours + a roughness per Roblox
material; terrain ground as a mesh from the compiler's height samples; terrain balls / cylinders / blocks; water),
lights it from the world's compiled lighting (clockTime -> sun height, Atmosphere -> Volume Scatter, Sky -> cubemap/tint,
DepthOfField -> camera DoF f-stop & focus distance, ColorCorrection -> AgX/ACES compositor grade), and renders the
world's STATIONS (1920 x 1080 unless --res says otherwise):
  eye_<n>.png   from every spawn as the player sees it: Roblox's default camera 12 studs behind the scale rig (7.5 up,
                pulled in by a wall behind), looking at the objective / the map's centre, vertical FOV 70
  view_<name>.png  the blueprint's own "views" (inside a house, down a lane)
  at_<name>.png the same camera behind the rig standing AT each objective (the first two), looking back the way he came
  over.png      an establishing shot from above a corner
and writes stations.json: every station's name, kind, title and CAMERA in Roblox's own axes (studs), so
`kit world studio` shoots the very same views in Roblox Studio (kit/world/studio_shots.py) and the pages
(kit/world/lookpages.py) can say what each one is.
Real meshes: parts with "mesh": "<name>" are imported from build/worldmeshes/<name>.fbx, arch_kit.py .obj modules
with PBR trim sheets (Color/Normal/Roughness), or hlod_baker.py proxy .obj meshes, and placed as linked duplicates
scaled to match the placeholder's size.
Scale reference rigs (--rig r6|r15|both): accurate R6 (4x5x2 studs, eye 4.5) and/or R15 (4.5x5.5x2 studs, eye 5.0)
figures stand at look stations for scale verification.
Each mesh is fitted by its own box to its part's box (as Roblox fits a MeshPart) and read back: placement_error.
Roblox space (+Y up) -> Blender (+Z up): (x, y, z) -> (x, -z, y); 1 stud = 1 Blender unit.
Pure-Python lighting conversion, OBJ/trim resolution, and R6/R15 rig helpers are importable outside Blender (`bpy` guarded).
Prints one JSON line: {status, summary, next_action, renders:[], meshes_placed, distinct_meshes, placeholders_primitive,
placement_error}.
"""

import glob
import json
import math
import os
import sys

try:
    import bpy
    from mathutils import Matrix, Vector
except ImportError:  # pragma: no cover - pure-Python test/import path outside Blender
    bpy = None
    Matrix = None
    Vector = None

ROUGH = {"Metal": 0.35, "DiamondPlate": 0.4, "Glass": 0.05, "Neon": 0.5, "SmoothPlastic": 0.3, "Plastic": 0.5,
         "Ice": 0.1, "Marble": 0.25, "Granite": 0.6, "Slate": 0.75, "Basalt": 0.78, "Rock": 0.82,
         "Concrete": 0.85, "Asphalt": 0.82, "Brick": 0.9, "Wood": 0.7, "WoodPlanks": 0.75,
         "Grass": 0.95, "Sand": 0.95, "Fabric": 0.95, "Cobblestone": 0.85, "Pebble": 0.85}

# Default CC0 AmbientCG scan mapping per Roblox Material for automatic triplanar PBR shading in look_blender.py.
# Falls back cleanly to multi-scale procedural bump + roughness + AO when offline / uncached.
PART_MATERIAL_SCANS = {
    "Slate": {"scan": "Rock051", "tile_studs": 14.0, "normal_strength": 1.15, "tint_mix": 0.62},
    "Rock": {"scan": "Rock051", "tile_studs": 14.0, "normal_strength": 1.15, "tint_mix": 0.62},
    "Basalt": {"scan": "Rock064", "tile_studs": 14.0, "normal_strength": 1.25, "tint_mix": 0.65},
    "Concrete": {"scan": "Concrete034", "tile_studs": 12.0, "normal_strength": 0.85, "tint_mix": 0.68},
    "Asphalt": {"scan": "Concrete034", "tile_studs": 10.0, "normal_strength": 0.95, "tint_mix": 0.78},
    "Metal": {"scan": "Metal049A", "tile_studs": 8.0, "normal_strength": 0.55, "tint_mix": 0.72},
    "DiamondPlate": {"scan": "Metal050C", "tile_studs": 6.0, "normal_strength": 0.95, "tint_mix": 0.72},
    "Brick": {"scan": "Bricks104", "tile_studs": 10.0, "normal_strength": 1.0, "tint_mix": 0.55},
    "Wood": {"scan": "Wood049", "tile_studs": 10.0, "normal_strength": 0.75, "tint_mix": 0.58},
    "WoodPlanks": {"scan": "Wood051", "tile_studs": 10.0, "normal_strength": 0.8, "tint_mix": 0.58},
    "Granite": {"scan": "Granite001A", "tile_studs": 12.0, "normal_strength": 0.9, "tint_mix": 0.62},
    "Cobblestone": {"scan": "Granite001A", "tile_studs": 10.0, "normal_strength": 1.0, "tint_mix": 0.6},
    "Fabric": {"scan": "Fabric030", "tile_studs": 6.0, "normal_strength": 0.6, "tint_mix": 0.72},
    "Grass": {"scan": "Grass004", "tile_studs": 16.0, "normal_strength": 0.7, "tint_mix": 0.55},
}

_HERE_LB = os.path.dirname(os.path.abspath(__file__))
if _HERE_LB not in sys.path:
    sys.path.insert(0, _HERE_LB)


def parse_engine_config(argv):
    """Parse --engine auto|cycles|eevee, --samples N, and --gpu / --cpu flags (pure-Python testable)."""
    args = list(argv or [])
    engine = "auto"
    if "--engine" in args:
        idx = args.index("--engine")
        if idx + 1 < len(args):
            engine = str(args[idx + 1]).strip().lower()
    if engine not in ("auto", "cycles", "eevee"):
        raise ValueError(f"Unknown --engine {engine!r} (expected auto, cycles, or eevee)")
    samples = 64
    if "--samples" in args:
        idx = args.index("--samples")
        if idx + 1 < len(args):
            samples = max(4, int(args[idx + 1]))
    prefer_gpu = "--cpu" not in args
    return {"engine": engine, "samples": samples, "prefer_gpu": prefer_gpu}


def resolve_part_scan_maps(roblox_mat, materials_dir=None, overrides=None):
    """Resolve local CC0 PBR scan maps for a Roblox material name (or None when offline/uncached)."""
    cfg = dict(PART_MATERIAL_SCANS.get(str(roblox_mat or "")) or {})
    if isinstance(overrides, dict) and roblox_mat in overrides:
        cfg["scan"] = overrides[roblox_mat]
    scan_id = cfg.get("scan")
    if not scan_id:
        return None
    try:
        import trims_pbr  # noqa: PLC0415

        found = trims_pbr.resolve_scan_maps(scan_id, materials_dir=materials_dir)
    except Exception:  # noqa: BLE001
        return None
    if not found:
        return None
    out = dict(found)
    out["tile_studs"] = float(cfg.get("tile_studs", 12.0))
    out["normal_strength"] = float(cfg.get("normal_strength", 0.85))
    out["tint_mix"] = float(cfg.get("tint_mix", 0.65))
    return out


def configure_render_engine(scene, engine_cfg):
    """Configure Blender Cycles (OptiX/CUDA/HIP/Metal GPU + OIDN denoiser) or EEVEE cleanly.
    Returns dict `{engine, device, backend, samples}`."""
    want = engine_cfg.get("engine", "auto")
    samples = int(engine_cfg.get("samples", 64))
    prefer_gpu = bool(engine_cfg.get("prefer_gpu", True))

    gpu_backend = None
    if prefer_gpu and want in ("auto", "cycles"):
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            for backend in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
                try:
                    prefs.compute_device_type = backend
                    prefs.get_devices()
                    gpu_devs = [d for d in prefs.devices if d.type == backend]
                    if gpu_devs:
                        for d in prefs.devices:
                            d.use = d.type == backend
                        gpu_backend = backend
                        break
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            gpu_backend = None

    use_cycles = (want == "cycles") or (want == "auto" and gpu_backend is not None)
    if use_cycles:
        scene.render.engine = "CYCLES"
        scene.cycles.samples = samples
        scene.cycles.use_adaptive_sampling = True
        scene.cycles.adaptive_threshold = 0.025
        scene.cycles.use_denoising = True
        try:
            scene.cycles.denoiser = "OPENIMAGEDENOISE"
        except Exception:  # noqa: BLE001
            pass
        scene.cycles.max_bounces = 6
        scene.cycles.diffuse_bounces = 3
        scene.cycles.glossy_bounces = 3
        scene.cycles.transmission_bounces = 4
        scene.cycles.transparent_max_bounces = 8
        scene.cycles.volume_bounces = 1
        scene.cycles.sample_clamp_indirect = 8.0
        if gpu_backend:
            scene.cycles.device = "GPU"
        else:
            scene.cycles.device = "CPU"
        return {"engine": "CYCLES", "device": scene.cycles.device, "backend": gpu_backend or "CPU", "samples": samples}

    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scene.render.engine = eng
            break
        except TypeError:
            continue
    if hasattr(scene, "eevee"):
        for prop, val in (("shadow_pool_size", "1024"), ("taa_render_samples", samples)):
            if hasattr(scene.eevee, prop):
                try:
                    setattr(scene.eevee, prop, val)
                except Exception:  # noqa: BLE001
                    pass
    return {"engine": scene.render.engine, "device": "GPU", "backend": "EEVEE", "samples": samples}
C = Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0))) if Matrix is not None else None  # rbx -> blender basis
# Roblox's mesh import turns an FBX 180 deg about Y and export_fbx pre-turns the data to cancel it: undo it here
ROT_Z_180 = Matrix.Rotation(math.pi, 4, "Z") if Matrix is not None else None

SKYBOX_FACES = ("SkyboxBk", "SkyboxDn", "SkyboxFt", "SkyboxLf", "SkyboxRt", "SkyboxUp")

# Canonical Roblox rig dimensions & box breakdown (1 stud = 1 Blender unit)
RIG_SPECS = {
    "r6": {
        "name": "r6",
        "size": [4.0, 5.0, 2.0],
        "width": 4.0,
        "height": 5.0,
        "depth": 2.0,
        "eye_height": 4.5,
        "color": (160, 160, 160),
        "parts": [
            ("LeftLeg", (1.0, 1.0, 2.0), -0.5, 0.0),
            ("RightLeg", (1.0, 1.0, 2.0), 0.5, 0.0),
            ("Torso", (2.0, 1.0, 2.0), 0.0, 2.0),
            ("LeftArm", (1.0, 1.0, 2.0), -1.5, 2.0),
            ("RightArm", (1.0, 1.0, 2.0), 1.5, 2.0),
            ("Head", (1.0, 1.0, 1.0), 0.0, 4.0),
        ],
    },
    "r15": {
        "name": "r15",
        "size": [4.5, 5.5, 2.0],
        "width": 4.5,
        "height": 5.5,
        "depth": 2.0,
        "eye_height": 5.0,
        "color": (132, 164, 198),
        "parts": [
            ("LeftLeg", (1.05, 1.0, 2.2), -0.55, 0.0),
            ("RightLeg", (1.05, 1.0, 2.2), 0.55, 0.0),
            ("Torso", (2.2, 1.1, 2.1), 0.0, 2.2),
            ("LeftArm", (1.15, 1.0, 2.1), -1.675, 2.2),
            ("RightArm", (1.15, 1.0, 2.1), 1.675, 2.2),
            ("Head", (1.2, 1.2, 1.2), 0.0, 4.3),
        ],
    },
}


def _clamp(val, lo, hi):
    return max(lo, min(hi, float(val)))


def to_b(v):
    return Vector((v[0], -v[2], v[1])) if Vector is not None else (float(v[0]), -float(v[2]), float(v[1]))


def srgb_to_linear(c):
    c = float(c) / 255.0
    c = _clamp(c, 0.0, 1.0)
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _rgb_to_255(col, default=(255, 255, 255), normalized=False):
    if not isinstance(col, (list, tuple)) or len(col) < 3:
        return [float(default[0]), float(default[1]), float(default[2])]
    vals = [float(col[0]), float(col[1]), float(col[2])]
    if normalized:
        return [_clamp(v * 255.0, 0.0, 255.0) for v in vals]
    return [_clamp(v, 0.0, 255.0) for v in vals]


def parse_rig_mode(rig_arg="r6"):
    """Parse --rig r6|r15|both into an ordered tuple of rig keys."""
    mode = str(rig_arg or "r6").strip().lower()
    if mode == "r6":
        return ("r6",)
    if mode == "r15":
        return ("r15",)
    if mode == "both":
        return ("r6", "r15")
    raise ValueError(f"Unknown --rig mode {rig_arg!r} (expected r6, r15, or both)")


def get_rig_spec(rig_name):
    """Return a copy of the canonical R6 or R15 scale reference specification."""
    key = str(rig_name or "r6").strip().lower()
    if key not in RIG_SPECS:
        raise ValueError(f"Unknown rig {rig_name!r} (expected r6 or r15)")
    spec = RIG_SPECS[key]
    return {
        **spec,
        "size": list(spec["size"]),
        "color": tuple(spec["color"]),
        "parts": list(spec["parts"]),
    }


def normalize_lighting_input(raw):
    """Normalize either an environmentSpec dict, compiled world dict, or lighting_compiler.luau
    Rojo lightingService tree into a canonical Roblox lighting dictionary."""
    if not isinstance(raw, dict):
        return {}
    if raw.get("$className") == "Lighting" or "$properties" in raw:
        props = raw.get("$properties") or {}
        out = {
            "clockTime": float(props.get("ClockTime", 14.0)),
            "brightness": float(props.get("Brightness", 2.5)),
            "exposure": float(props.get("ExposureCompensation", 0.0)),
            "geographicLatitude": float(props.get("GeographicLatitude", 41.7)),
            "lightingStyle": str(props.get("LightingStyle", "Realistic")),
            "ambient": _rgb_to_255(props.get("Ambient"), (40, 44, 52), normalized=True),
            "outdoorAmbient": _rgb_to_255(props.get("OutdoorAmbient"), (128, 132, 140), normalized=True),
        }
        atm_node = raw.get("KitAtmosphere") or next(
            (v for v in raw.values() if isinstance(v, dict) and v.get("$className") == "Atmosphere"), None
        )
        if isinstance(atm_node, dict):
            ap = atm_node.get("$properties") or {}
            out["atmosphere"] = {
                "density": float(ap.get("Density", 0.3)),
                "offset": float(ap.get("Offset", 0.2)),
                "color": _rgb_to_255(ap.get("Color"), (199, 215, 235), normalized=True),
                "decay": _rgb_to_255(ap.get("Decay"), (106, 112, 125), normalized=True),
                "glare": float(ap.get("Glare", 0.2)),
                "haze": float(ap.get("Haze", 1.2)),
            }
        sky_node = raw.get("KitSky") or next(
            (v for v in raw.values() if isinstance(v, dict) and v.get("$className") == "Sky"), None
        )
        if isinstance(sky_node, dict):
            sp = sky_node.get("$properties") or {}
            faces = {f: sp[f] for f in SKYBOX_FACES if isinstance(sp.get(f), str) and sp.get(f)}
            sky_out = {"faces": faces}
            if "CelestialBodiesShown" in sp:
                sky_out["celestialBodiesShown"] = bool(sp["CelestialBodiesShown"])
            if "StarCount" in sp:
                sky_out["starCount"] = int(sp["StarCount"])
            if "SunAngularSize" in sp:
                sky_out["sunAngularSize"] = float(sp["SunAngularSize"])
            if "MoonAngularSize" in sp:
                sky_out["moonAngularSize"] = float(sp["MoonAngularSize"])
            if "Tint" in sp or "tint" in sp:
                sky_out["tint"] = _rgb_to_255(sp.get("Tint", sp.get("tint")), (255, 255, 255), normalized="Tint" in sp)
            out["sky"] = sky_out
        dof_node = raw.get("KitDepthOfField") or next(
            (v for v in raw.values() if isinstance(v, dict) and v.get("$className") == "DepthOfFieldEffect"), None
        )
        if isinstance(dof_node, dict):
            dp = dof_node.get("$properties") or {}
            out["depthOfField"] = {
                "enabled": bool(dp.get("Enabled", True)),
                "focusDistance": float(dp.get("FocusDistance", 65.0)),
                "inFocusRadius": float(dp.get("InFocusRadius", 45.0)),
                "farIntensity": float(dp.get("FarIntensity", 0.18)),
                "nearIntensity": float(dp.get("NearIntensity", 0.0)),
            }
        cc_node = raw.get("KitColorCorrection") or next(
            (v for v in raw.values() if isinstance(v, dict) and v.get("$className") == "ColorCorrectionEffect"), None
        )
        if isinstance(cc_node, dict):
            cp = cc_node.get("$properties") or {}
            out["colorCorrection"] = {
                "brightness": float(cp.get("Brightness", 0.0)),
                "contrast": float(cp.get("Contrast", 0.0)),
                "saturation": float(cp.get("Saturation", 0.0)),
                "tint": _rgb_to_255(cp.get("TintColor"), (255, 255, 255), normalized=True),
            }
        return out

    # Compiled world dict wrapper or flat environmentSpec
    base = dict(raw.get("lighting") or {}) if isinstance(raw.get("lighting"), dict) else dict(raw)
    if "sky" not in base and isinstance(raw.get("sky"), dict):
        base["sky"] = dict(raw["sky"])
    if "depthOfField" not in base:
        if isinstance(base.get("dof"), dict):
            base["depthOfField"] = dict(base["dof"])
        elif isinstance(raw.get("dof"), dict):
            base["depthOfField"] = dict(raw["dof"])
        elif isinstance(raw.get("depthOfField"), dict):
            base["depthOfField"] = dict(raw["depthOfField"])
    return base


def roblox_atmosphere_to_blender(atmosphere):
    """Convert Roblox Atmosphere (density/haze/color/decay/glare/offset) to Blender world Volume Scatter settings."""
    atm = atmosphere if isinstance(atmosphere, dict) else {}
    raw_density = _clamp(atm.get("density", atm.get("Density", 0.0)), 0.0, 1.0)
    raw_haze = _clamp(atm.get("haze", atm.get("Haze", 0.0)), 0.0, 10.0)
    raw_offset = _clamp(atm.get("offset", atm.get("Offset", 0.2)), 0.0, 1.0)
    raw_glare = _clamp(atm.get("glare", atm.get("Glare", 0.0)), 0.0, 10.0)
    col_srgb = _rgb_to_255(atm.get("color", atm.get("Color")), (199, 215, 235))
    dec_srgb = _rgb_to_255(atm.get("decay", atm.get("Decay")), (106, 112, 125))
    col_lin = [round(srgb_to_linear(c), 5) for c in col_srgb]
    dec_lin = [round(srgb_to_linear(c), 5) for c in dec_srgb]
    decay_mix = _clamp(raw_offset * 0.25, 0.0, 0.25)
    scatter_col = [round(col_lin[i] * (1.0 - decay_mix) + dec_lin[i] * decay_mix, 5) for i in range(3)]
    enabled = (raw_density > 1e-4) or (raw_haze > 1e-4)
    vol_density = round(_clamp(raw_density * 0.0045 + raw_haze * 0.0005, 0.0, 0.05), 6) if enabled else 0.0
    anisotropy = round(_clamp(raw_glare * 0.75, 0.0, 0.85), 4)
    mist_start = round(max(4.0, 20.0 + raw_offset * 120.0), 2)
    mist_depth = round(max(60.0, 1200.0 * (1.0 - 0.75 * raw_density)), 2)
    return {
        "enabled": enabled,
        "node_type": "ShaderNodeVolumeScatter",
        "density": vol_density,
        "color_srgb": [round(v, 2) for v in col_srgb],
        "color_linear": scatter_col,
        "decay_linear": dec_lin,
        "anisotropy": anisotropy,
        "haze": round(raw_haze, 4),
        "offset": round(raw_offset, 4),
        "mist_start": mist_start,
        "mist_depth": mist_depth,
    }


def roblox_sky_to_blender(sky, clock_time=14.0, outdoor_ambient=None):
    """Convert Roblox Sky (cubemap faces/tint/celestials) + clockTime to Blender world sky settings."""
    sk = sky if isinstance(sky, dict) else {}
    face_src = sk.get("faces") if isinstance(sk.get("faces"), dict) else sk
    faces = {f: str(face_src[f]) for f in SKYBOX_FACES if isinstance(face_src.get(f), str) and face_src.get(f)}
    tint_srgb = _rgb_to_255(sk.get("tint", sk.get("Tint")), (255, 255, 255))
    tint_lin = [round(srgb_to_linear(c), 5) for c in tint_srgb]
    amb_srgb = _rgb_to_255(outdoor_ambient, (128, 140, 160))
    amb_lin = [round(srgb_to_linear(c), 5) for c in amb_srgb]
    clk = float(clock_time) % 24.0
    is_night = not (5.5 < clk < 18.5)
    if is_night:
        mclock = (clk + 12.0) % 24.0
        elev = max(8.0, 90.0 * (1.0 - abs(mclock - 12.0) / 6.5)) if 5.5 < mclock < 18.5 else 8.0
    else:
        elev = max(4.0, 90.0 * (1.0 - abs(clk - 12.0) / 6.5))
    sun_ang_deg = float(sk.get("sunAngularSize", sk.get("SunAngularSize", 11.0)))
    moon_ang_deg = float(sk.get("moonAngularSize", sk.get("MoonAngularSize", 11.0)))
    return {
        "has_cubemap": len(faces) > 0,
        "faces": faces,
        "tint_srgb": [round(v, 2) for v in tint_srgb],
        "tint_linear": tint_lin,
        "outdoor_ambient_linear": amb_lin,
        "celestial_bodies_shown": bool(sk.get("celestialBodiesShown", sk.get("CelestialBodiesShown", len(faces) == 0))),
        "star_count": int(sk.get("starCount", sk.get("StarCount", 3000))),
        "sun_angular_size_deg": round(sun_ang_deg, 3),
        "sun_size_rad": round(math.radians(_clamp(sun_ang_deg, 0.2, 45.0)), 5),
        "moon_angular_size_deg": round(moon_ang_deg, 3),
        "sun_elevation_deg": round(elev, 3),
        "is_night": is_night,
    }


def roblox_dof_to_blender(dof, sensor_height_mm=24.0, fov_deg=70.0):
    """Convert Roblox DepthOfFieldEffect (FocusDistance/InFocusRadius/FarIntensity/NearIntensity)
    to Blender camera DoF (focus_distance & aperture_fstop)."""
    d = dof if isinstance(dof, dict) else {}
    enabled = bool(d.get("enabled", d.get("Enabled", False))) if d else False
    focus_dist = max(0.1, float(d.get("focusDistance", d.get("FocusDistance", 65.0))))
    in_focus_rad = max(0.0, float(d.get("inFocusRadius", d.get("InFocusRadius", 45.0))))
    far_int = _clamp(d.get("farIntensity", d.get("FarIntensity", 0.0)), 0.0, 1.0)
    near_int = _clamp(d.get("nearIntensity", d.get("NearIntensity", 0.0)), 0.0, 1.0)
    focal_mm = round(float(sensor_height_mm) / (2.0 * math.tan(math.radians(_clamp(fov_deg, 5.0, 150.0)) / 2.0)), 3)
    strength = max(far_int, near_int * 0.85)
    use_dof = bool(enabled and strength > 1e-4)
    if not use_dof:
        fstop = 16.0
    else:
        radius_factor = _clamp(in_focus_rad / max(focus_dist, 1.0), 0.05, 4.0)
        fstop = _clamp((1.4 + 10.0 * radius_factor) / (0.35 + 2.65 * strength), 0.7, 32.0)
    return {
        "use_dof": use_dof,
        "focus_distance": round(focus_dist, 3),
        "aperture_fstop": round(fstop, 3),
        "aperture_blades": 6,
        "focal_length_mm": focal_mm,
        "in_focus_radius": round(in_focus_rad, 3),
        "far_intensity": round(far_int, 4),
        "near_intensity": round(near_int, 4),
    }


def roblox_color_correction_to_blender(cc, exposure=0.0):
    """Convert Roblox ColorCorrectionEffect (brightness/contrast/saturation/tint) + ExposureCompensation
    to Blender AgX/ACES color-management and compositor settings."""
    c = cc if isinstance(cc, dict) else {}
    bri = _clamp(c.get("brightness", c.get("Brightness", 0.0)), -1.0, 1.0)
    con = _clamp(c.get("contrast", c.get("Contrast", 0.0)), -1.0, 1.0)
    sat = _clamp(c.get("saturation", c.get("Saturation", 0.0)), -1.0, 1.0)
    tint_srgb = _rgb_to_255(c.get("tint", c.get("TintColor")), (255, 255, 255))
    tint_lin = [round(srgb_to_linear(v), 5) for v in tint_srgb]
    if con >= 0.25:
        look = "AgX - Very High Contrast"
    elif con >= 0.12:
        look = "AgX - High Contrast"
    elif con >= 0.04:
        look = "AgX - Medium High Contrast"
    elif con <= -0.15:
        look = "AgX - Very Low Contrast"
    elif con <= -0.05:
        look = "AgX - Low Contrast"
    else:
        look = "AgX - Base Contrast"
    total_exp = round(float(exposure) + bri * 1.5, 4)
    gamma = round(_clamp(1.0 - bri * 0.35, 0.5, 2.0), 4)
    return {
        "view_transform": "AgX",
        "fallback_view_transforms": ["AgX", "ACES", "Filmic"],
        "look": look,
        "exposure": total_exp,
        "gamma": gamma,
        "compositor": {
            "use_nodes": True,
            "brightness": round(bri, 4),
            "contrast": round(con * 100.0, 3),
            "saturation": round(_clamp(1.0 + sat, 0.0, 2.0), 4),
            "tint_srgb": [round(v, 2) for v in tint_srgb],
            "tint_linear": tint_lin,
        },
    }


def convert_roblox_lighting(lighting_or_service, fov_deg=70.0):
    """Convert a lighting_compiler.luau environmentSpec or lightingService Rojo tree into
    a unified Blender lighting/world/DoF/color-management descriptor."""
    spec = normalize_lighting_input(lighting_or_service)
    clock_time = float(spec.get("clockTime", 14.0))
    exposure = float(spec.get("exposure", 0.0))
    return {
        "lighting": {
            "clockTime": clock_time,
            "brightness": float(spec.get("brightness", 2.0)),
            "exposure": exposure,
            "ambient": _rgb_to_255(spec.get("ambient"), (40, 44, 52)),
            "outdoorAmbient": _rgb_to_255(spec.get("outdoorAmbient"), (128, 140, 160)),
            "lightingStyle": str(spec.get("lightingStyle", "Realistic")),
        },
        "atmosphere": roblox_atmosphere_to_blender(spec.get("atmosphere")),
        "sky": roblox_sky_to_blender(spec.get("sky"), clock_time=clock_time, outdoor_ambient=spec.get("outdoorAmbient")),
        "dof": roblox_dof_to_blender(spec.get("depthOfField"), fov_deg=fov_deg),
        "color_correction": roblox_color_correction_to_blender(spec.get("colorCorrection"), exposure=exposure),
    }


def parse_obj_bounds(obj_path):
    """Parse vertex bounds and group names of a Wavefront OBJ file in pure Python."""
    if not obj_path or not os.path.isfile(obj_path):
        return None
    mins = [float("inf"), float("inf"), float("inf")]
    maxs = [float("-inf"), float("-inf"), float("-inf")]
    count = 0
    groups = []
    with open(obj_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if s.startswith("v "):
                parts = s.split()
                if len(parts) >= 4:
                    vx, vy, vz = float(parts[1]), float(parts[2]), float(parts[3])
                    for i, v in enumerate((vx, vy, vz)):
                        if v < mins[i]:
                            mins[i] = v
                        if v > maxs[i]:
                            maxs[i] = v
                    count += 1
            elif s.startswith("g "):
                gname = s[2:].strip()
                if gname and gname not in groups:
                    groups.append(gname)
    if count == 0:
        return None
    size = [round(max(maxs[i] - mins[i], 1e-4), 5) for i in range(3)]
    return {
        "min": [round(v, 5) for v in mins],
        "max": [round(v, 5) for v in maxs],
        "size": size,
        "vertex_count": count,
        "groups": groups,
    }


def resolve_trim_maps(search_dirs, sheet, style=None):
    """Locate Color/Normal/Roughness PNG trim maps across arch_kit, kit_trim, and hlod naming schemes.

    Returns dict `{color, normal, roughness}` (only keys found on disk) or None if no color map exists.
    """
    dirs = [search_dirs] if isinstance(search_dirs, str) else [d for d in (search_dirs or []) if d]
    sheet_s = str(sheet or "").strip()
    if not sheet_s:
        return None
    candidates = []
    if style:
        candidates.append((f"arch_{style}_{sheet_s}_color.png", f"arch_{style}_{sheet_s}_normal.png", f"arch_{style}_{sheet_s}_roughness.png"))
    candidates.extend([
        (f"kit_trim_{sheet_s}_color.png", f"kit_trim_{sheet_s}_normal.png", f"kit_trim_{sheet_s}_roughness.png"),
        (f"{sheet_s}_color.png", f"{sheet_s}_normal.png", f"{sheet_s}_roughness.png"),
        (f"{sheet_s}_Color.png", f"{sheet_s}_Normal.png", f"{sheet_s}_Roughness.png"),
    ])
    if sheet_s.lower() in ("hlod", "hlod_skyline", "skyline"):
        candidates.insert(0, ("hlod_skyline_atlas.png", "hlod_skyline_normal.png", "hlod_skyline_roughness.png"))

    for d in dirs:
        if not os.path.isdir(d):
            continue
        for c_fn, n_fn, r_fn in candidates:
            cp = os.path.join(d, c_fn)
            if os.path.isfile(cp):
                out = {"color": cp.replace(os.sep, "/")}
                np_ = os.path.join(d, n_fn)
                rp_ = os.path.join(d, r_fn)
                if os.path.isfile(np_):
                    out["normal"] = np_.replace(os.sep, "/")
                if os.path.isfile(rp_):
                    out["roughness"] = rp_.replace(os.sep, "/")
                return out
        # Fallback: arch_<any_style>_<sheet>_color.png in dir
        matches = sorted(glob.glob(os.path.join(d, f"arch_*_{sheet_s}_color.png")))
        if matches:
            cp = matches[0]
            prefix = cp[:-len("_color.png")]
            out = {"color": cp.replace(os.sep, "/")}
            for channel in ("normal", "roughness"):
                p = f"{prefix}_{channel}.png"
                if os.path.isfile(p):
                    out[channel] = p.replace(os.sep, "/")
            return out
    return None


def resolve_mesh_source(mesh_name, search_dirs, reg=None, hlod_manifest=None, style=None):
    """Resolve a mesh identifier to an FBX template, arch_kit OBJ + PBR trim maps, or hlod_baker proxy OBJ.

    Pure-Python helper importable and testable outside Blender.
    """
    dirs = [search_dirs] if isinstance(search_dirs, str) else [d for d in (search_dirs or []) if d]
    reg_entry = (reg or {}).get(mesh_name, {}) if isinstance(reg, dict) else {}

    # 1. Check HLOD manifest descriptors (hlod_baker.py proxy .obj meshes)
    if isinstance(hlod_manifest, dict):
        hm = hlod_manifest.get("manifest") if isinstance(hlod_manifest.get("manifest"), dict) else hlod_manifest
        descs = hm.get("descriptors") or []
        for desc in descs:
            if not isinstance(desc, dict):
                continue
            if mesh_name in (desc.get("Name"), desc.get("cell_key"), f"HLOD_{desc.get('cell_key')}"):
                obj_rel = desc.get("obj")
                obj_path = None
                if obj_rel and os.path.isfile(obj_rel):
                    obj_path = obj_rel
                elif obj_rel:
                    for d in dirs:
                        cand = os.path.join(d, os.path.basename(obj_rel))
                        if os.path.isfile(cand):
                            obj_path = cand
                            break
                if obj_path:
                    atlases = hm.get("atlases") or {}
                    pbr = {}
                    for ch, fallback_key in (("color", "atlas"), ("normal", "atlas_normal"), ("roughness", "atlas_roughness")):
                        p = atlases.get(ch) or hm.get(fallback_key)
                        if p and os.path.isfile(p):
                            pbr[ch] = p.replace(os.sep, "/")
                        elif p:
                            for d in dirs + [os.path.dirname(obj_path)]:
                                cand = os.path.join(d, os.path.basename(p))
                                if os.path.isfile(cand):
                                    pbr[ch] = cand.replace(os.sep, "/")
                                    break
                    if not pbr.get("color"):
                        pbr = resolve_trim_maps([os.path.dirname(obj_path)] + dirs, "hlod_skyline") or {}
                    size_v = ((desc.get("Properties") or {}).get("Size") or {}).get("Vector3")
                    if not size_v:
                        b = parse_obj_bounds(obj_path)
                        size_v = b["size"] if b else None
                    return {
                        "name": mesh_name,
                        "format": "obj",
                        "kind": "hlod",
                        "path": obj_path.replace(os.sep, "/"),
                        "native_size": list(size_v) if size_v else None,
                        "pre_turned": False,
                        "pbr_maps": pbr or None,
                        "texture": None,
                        "foliage": False,
                    }

    # 2. Check explicit file path or directory matches for .fbx or .obj
    explicit_path = reg_entry.get("obj") or reg_entry.get("path") or (mesh_name if os.path.isfile(mesh_name) else None)
    found_path = explicit_path if (explicit_path and os.path.isfile(explicit_path)) else None
    found_fmt = os.path.splitext(found_path)[1].lstrip(".").lower() if found_path else None
    found_dir = os.path.dirname(found_path) if found_path else None

    if not found_path:
        for d in dirs:
            if not os.path.isdir(d):
                continue
            for ext in ("fbx", "obj"):
                cand = os.path.join(d, f"{mesh_name}.{ext}")
                if os.path.isfile(cand):
                    found_path, found_fmt, found_dir = cand, ext, d
                    break
            if found_path:
                break

    if not found_path or found_fmt not in ("fbx", "obj"):
        return None

    # Resolve native_size from .mesh.json, registry, or OBJ vertices
    native_size = None
    mj_path = os.path.join(found_dir or ".", f"{mesh_name}.mesh.json")
    if os.path.isfile(mj_path):
        with open(mj_path, encoding="utf-8-sig") as fh:
            mj = json.load(fh)
        if isinstance(mj.get("min"), list) and isinstance(mj.get("max"), list):
            native_size = [mj["max"][i] - mj["min"][i] for i in range(3)]
    if native_size is None and isinstance(reg_entry.get("size"), list):
        native_size = list(reg_entry["size"])
    if native_size is None and found_fmt == "obj":
        bounds = parse_obj_bounds(found_path)
        if bounds:
            native_size = bounds["size"]

    # Resolve full 5-channel PBR maps (`maps` dict from import_blender.py), trim sheet maps, or single texture
    tex_file = reg_entry.get("texture")
    tex_path = None
    map_dirs = ([found_dir] if found_dir else []) + dirs
    if tex_file:
        for d in map_dirs:
            cand = os.path.join(d, tex_file)
            if os.path.isfile(cand):
                tex_path = cand.replace(os.sep, "/")
                break
    trim_sheet = reg_entry.get("trim") or reg_entry.get("sheet")
    mod_style = reg_entry.get("style") or style
    pbr_maps = None
    reg_maps = reg_entry.get("maps")
    if isinstance(reg_maps, dict) and reg_maps:
        resolved_maps = {}
        for ch in ("color", "normal", "roughness", "metallic", "emissive"):
            mf = reg_maps.get(ch)
            if not mf:
                continue
            if os.path.isfile(mf):
                resolved_maps[ch] = mf.replace(os.sep, "/")
            else:
                for d in map_dirs:
                    cand = os.path.join(d, mf)
                    if os.path.isfile(cand):
                        resolved_maps[ch] = cand.replace(os.sep, "/")
                        break
        if resolved_maps:
            pbr_maps = resolved_maps
    if pbr_maps is None and isinstance(trim_sheet, str):
        pbr_maps = resolve_trim_maps(map_dirs, trim_sheet, style=mod_style)
    elif pbr_maps is None and isinstance(reg_entry.get("scan"), str):
        scan_found = resolve_part_scan_maps(None, overrides={None: reg_entry["scan"]})
        if scan_found:
            pbr_maps = {k: scan_found[k] for k in ("color", "normal", "roughness") if scan_found.get(k)}
    elif pbr_maps is None and found_fmt == "obj":
        # Auto-detect arch_kit primary/secondary trim sheet or hlod skyline atlas beside OBJ
        is_hlod = mesh_name.lower().startswith(("hlod_", "cell_", "horizon_"))
        if is_hlod:
            pbr_maps = resolve_trim_maps(map_dirs, "hlod_skyline")
        else:
            pbr_maps = resolve_trim_maps(map_dirs, "primary", style=mod_style) or resolve_trim_maps(map_dirs, "secondary", style=mod_style)

    kind = "fbx" if found_fmt == "fbx" else ("hlod" if mesh_name.lower().startswith(("hlod_", "cell_", "horizon_")) else "arch_kit")
    return {
        "name": mesh_name,
        "format": found_fmt,
        "kind": kind,
        "path": found_path.replace(os.sep, "/"),
        "native_size": native_size,
        "pre_turned": found_fmt == "fbx",
        "pbr_maps": pbr_maps,
        "texture": tex_path,
        "emissive": bool(reg_entry.get("emissive", False)),
        "foliage": bool(reg_entry.get("foliage", False)),
    }


def _load_image_cached(path, non_color=False):
    key = os.path.abspath(path)
    for im in bpy.data.images:
        if im.filepath and os.path.abspath(bpy.path.abspath(im.filepath)) == key:
            if non_color:
                im.colorspace_settings.name = "Non-Color"
            return im
    im = bpy.data.images.load(path)
    if non_color:
        im.colorspace_settings.name = "Non-Color"
    return im


def _wire_triplanar_scan_shader(nt, bsdf, col, mat_name, scan_maps):
    """Attach Box-projected world-scale CC0 PBR scan maps + palette tint + AO crevice darkening."""
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    tile = max(1.0, float(scan_maps.get("tile_studs", 12.0)))
    mp.inputs["Scale"].default_value = (1.0 / tile, 1.0 / tile, 1.0 / tile)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])

    # Base color: multiply/mix scan albedo with palette tint + Ambient Occlusion crevices
    base_src = None
    if scan_maps.get("color") and os.path.isfile(scan_maps["color"]):
        c_tex = nt.nodes.new("ShaderNodeTexImage")
        c_tex.image = _load_image_cached(scan_maps["color"], non_color=False)
        c_tex.projection = "BOX"
        c_tex.projection_blend = 0.25
        nt.links.new(mp.outputs["Vector"], c_tex.inputs["Vector"])
        tint = nt.nodes.new("ShaderNodeMix")
        tint.data_type = "RGBA"
        tint.blend_type = "MULTIPLY"
        tint.inputs["Factor"].default_value = float(scan_maps.get("tint_mix", 0.65))
        # Normalize scan brightness slightly so tinted dark materials don't crush to black
        bright = nt.nodes.new("ShaderNodeBrightContrast")
        bright.inputs["Bright"].default_value = 0.14
        nt.links.new(c_tex.outputs["Color"], bright.inputs["Color"])
        a_in = next(i for i in tint.inputs if i.name == "A" and i.type == "RGBA")
        b_in = next(i for i in tint.inputs if i.name == "B" and i.type == "RGBA")
        out_c = next(o for o in tint.outputs if o.type == "RGBA")
        nt.links.new(bright.outputs["Color"], a_in)
        b_in.default_value = col
        # Blend 45% straight palette color + 55% multiplied scan so palette hues stay accurate
        hue_mix = nt.nodes.new("ShaderNodeMix")
        hue_mix.data_type = "RGBA"
        hue_mix.inputs["Factor"].default_value = 0.68
        ha = next(i for i in hue_mix.inputs if i.name == "A" and i.type == "RGBA")
        hb = next(i for i in hue_mix.inputs if i.name == "B" and i.type == "RGBA")
        hout = next(o for o in hue_mix.outputs if o.type == "RGBA")
        ha.default_value = col
        nt.links.new(out_c, hb)
        base_src = hout

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 3.5
    if base_src is not None:
        nt.links.new(base_src, ao.inputs["Color"])
    else:
        ao.inputs["Color"].default_value = col
    ao_mix = nt.nodes.new("ShaderNodeMix")
    ao_mix.data_type = "RGBA"
    ao_mix.blend_type = "MULTIPLY"
    ao_mix.inputs["Factor"].default_value = 0.42
    aa = next(i for i in ao_mix.inputs if i.name == "A" and i.type == "RGBA")
    ab = next(i for i in ao_mix.inputs if i.name == "B" and i.type == "RGBA")
    aout = next(o for o in ao_mix.outputs if o.type == "RGBA")
    if base_src is not None:
        nt.links.new(base_src, aa)
    else:
        aa.default_value = col
    nt.links.new(ao.outputs["Color"], ab)
    nt.links.new(aout, bsdf.inputs["Base Color"])

    # Roughness scan map
    if scan_maps.get("roughness") and os.path.isfile(scan_maps["roughness"]):
        r_tex = nt.nodes.new("ShaderNodeTexImage")
        r_tex.image = _load_image_cached(scan_maps["roughness"], non_color=True)
        r_tex.projection = "BOX"
        r_tex.projection_blend = 0.25
        nt.links.new(mp.outputs["Vector"], r_tex.inputs["Vector"])
        r_range = nt.nodes.new("ShaderNodeMapRange")
        base_r = ROUGH.get(mat_name, 0.6)
        r_range.inputs["To Min"].default_value = max(0.08, base_r * 0.55)
        r_range.inputs["To Max"].default_value = min(0.98, base_r * 1.18)
        nt.links.new(r_tex.outputs["Color"], r_range.inputs["Value"])
        nt.links.new(r_range.outputs["Result"], bsdf.inputs["Roughness"])

    # Normal scan map
    if scan_maps.get("normal") and os.path.isfile(scan_maps["normal"]):
        n_tex = nt.nodes.new("ShaderNodeTexImage")
        n_tex.image = _load_image_cached(scan_maps["normal"], non_color=True)
        n_tex.projection = "BOX"
        n_tex.projection_blend = 0.25
        nt.links.new(mp.outputs["Vector"], n_tex.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = float(scan_maps.get("normal_strength", 0.85))
        nt.links.new(n_tex.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])


def _wire_procedural_pbr_shader(nt, bsdf, col, mat_name):
    """Offline fallback micro-surface shader: multi-scale Noise bump + roughness breakup + AO crevices."""
    tc = nt.nodes.new("ShaderNodeTexCoord")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 2.4 if mat_name in ("Slate", "Basalt", "Rock", "Concrete") else 5.0
    noise.inputs["Detail"].default_value = 8.0
    noise.inputs["Roughness"].default_value = 0.62
    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])

    # Subtle albedo breakup + AO
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 3.0
    ao.inputs["Color"].default_value = col
    ao_mix = nt.nodes.new("ShaderNodeMix")
    ao_mix.data_type = "RGBA"
    ao_mix.blend_type = "MULTIPLY"
    ao_mix.inputs["Factor"].default_value = 0.35
    aa = next(i for i in ao_mix.inputs if i.name == "A" and i.type == "RGBA")
    ab = next(i for i in ao_mix.inputs if i.name == "B" and i.type == "RGBA")
    aout = next(o for o in ao_mix.outputs if o.type == "RGBA")
    aa.default_value = col
    nt.links.new(ao.outputs["Color"], ab)
    nt.links.new(aout, bsdf.inputs["Base Color"])

    r_range = nt.nodes.new("ShaderNodeMapRange")
    base_r = ROUGH.get(mat_name, 0.6)
    r_range.inputs["To Min"].default_value = max(0.08, base_r - 0.14)
    r_range.inputs["To Max"].default_value = min(0.98, base_r + 0.12)
    nt.links.new(noise.outputs["Fac"], r_range.inputs["Value"])
    nt.links.new(r_range.outputs["Result"], bsdf.inputs["Roughness"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.32 if mat_name in ("Slate", "Basalt", "Rock", "Concrete") else 0.14
    bump.inputs["Distance"].default_value = 0.12
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])


def material(name, rgb, mat, transparency, scan_overrides=None):
    nm_low = str(name or "").lower()
    is_water = any(tok in nm_low for tok in ("water", "ocean", "gulf", "sea", "lagoon", "waterfall", "river", "pool")) and mat in ("Glass", "Water", "Neon")
    kind_tag = "water" if is_water else str(mat)
    key = f"{kind_tag}_{rgb}_{round(float(transparency or 0), 2)}"
    m = bpy.data.materials.get(key)
    if m:
        return m
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    col = [srgb_to_linear(c) for c in rgb] + [1.0]
    bsdf.inputs["Base Color"].default_value = col
    bsdf.inputs["Roughness"].default_value = ROUGH.get(mat, 0.6)

    if mat == "Neon":
        for key2 in ("Emission Color", "Emission"):
            if key2 in bsdf.inputs:
                bsdf.inputs[key2].default_value = col
                break
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = 3.2
        if transparency and transparency > 0:
            bsdf.inputs["Alpha"].default_value = max(0.05, 1.0 - transparency)
        return m

    if is_water:
        # Scale-invariant multi-octave displaced ocean / lagoon / pool waves using World Position!
        # Link wave bump to BOTH Base Normal and Coat Normal so clearcoat never flattens the swells into a mirror.
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        n_swell = nt.nodes.new("ShaderNodeTexNoise")
        n_swell.inputs["Scale"].default_value = 0.055 if "waterfall" not in nm_low else 1.4
        n_swell.inputs["Detail"].default_value = 6.0
        n_swell.inputs["Roughness"].default_value = 0.58
        nt.links.new(geo.outputs["Position"], n_swell.inputs["Vector"])

        n_chop = nt.nodes.new("ShaderNodeTexNoise")
        n_chop.inputs["Scale"].default_value = 0.28 if "waterfall" not in nm_low else 3.2
        n_chop.inputs["Detail"].default_value = 8.0
        n_chop.inputs["Roughness"].default_value = 0.62
        nt.links.new(geo.outputs["Position"], n_chop.inputs["Vector"])

        mix_w = nt.nodes.new("ShaderNodeMath")
        mix_w.operation = "ADD"
        mul_s = nt.nodes.new("ShaderNodeMath")
        mul_s.operation = "MULTIPLY"
        mul_s.inputs[1].default_value = 0.62
        mul_c = nt.nodes.new("ShaderNodeMath")
        mul_c.operation = "MULTIPLY"
        mul_c.inputs[1].default_value = 0.38
        nt.links.new(n_swell.outputs["Fac"], mul_s.inputs[0])
        nt.links.new(n_chop.outputs["Fac"], mul_c.inputs[0])
        nt.links.new(mul_s.outputs["Value"], mix_w.inputs[0])
        nt.links.new(mul_c.outputs["Value"], mix_w.inputs[1])

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.56 if "waterfall" not in nm_low else 0.72
        bump.inputs["Distance"].default_value = 0.90
        nt.links.new(mix_w.outputs["Value"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        bsdf.inputs["Roughness"].default_value = 0.045 if "waterfall" not in nm_low else 0.16
        bsdf.inputs["IOR"].default_value = 1.333
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = 0.65
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.03
        if "Coat Normal" in bsdf.inputs:
            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Coat Normal"])
        if "Transmission Weight" in bsdf.inputs:
            bsdf.inputs["Transmission Weight"].default_value = 0.18 if "waterfall" not in nm_low else 0.65
        elif transparency and transparency > 0:
            bsdf.inputs["Alpha"].default_value = max(0.2, 1.0 - transparency)
        return m

    if mat == "Glass" or (transparency and transparency >= 0.25):
        # Clean ArchViz thin glass: crystal-clear Transparent BSDF + crisp Fresnel Glossy reflections
        # + Shadow Ray bypass (zero cloudy double-refraction haze, zero EEVEE dither noise, zero black shadows!)
        tr = float(transparency or 0.72)
        if out_node is not None:
            fresnel = nt.nodes.new("ShaderNodeFresnel")
            fresnel.inputs["IOR"].default_value = 1.46
            # Subtle tint on transmitted light so interior subjects (e.g. vitrines, rooms) remain razor-clear
            tint_r = 0.86 + 0.14 * col[0]
            tint_g = 0.90 + 0.10 * col[1]
            tint_b = 0.92 + 0.08 * col[2]
            transp = nt.nodes.new("ShaderNodeBsdfTransparent")
            transp.inputs["Color"].default_value = (tint_r, tint_g, tint_b, 1.0)
            glossy = nt.nodes.new("ShaderNodeBsdfGlossy")
            glossy.inputs["Color"].default_value = (
                min(1.0, 0.72 + 0.28 * col[0]),
                min(1.0, 0.78 + 0.22 * col[1]),
                min(1.0, 0.84 + 0.16 * col[2]),
                1.0,
            )
            glossy.inputs["Roughness"].default_value = 0.03
            # Scale Fresnel reflection strength gently so glass catches highlights without hiding interiors
            mul_f = nt.nodes.new("ShaderNodeMath")
            mul_f.operation = "MULTIPLY"
            mul_f.inputs[1].default_value = max(0.18, min(0.55, 1.0 - tr * 0.65))
            nt.links.new(fresnel.outputs["Fac"], mul_f.inputs[0])
            glass_mix = nt.nodes.new("ShaderNodeMixShader")
            nt.links.new(mul_f.outputs["Value"], glass_mix.inputs["Fac"])
            nt.links.new(transp.outputs["BSDF"], glass_mix.inputs[1])
            nt.links.new(glossy.outputs["BSDF"], glass_mix.inputs[2])

            lp = nt.nodes.new("ShaderNodeLightPath")
            shadow_transp = nt.nodes.new("ShaderNodeBsdfTransparent")
            shadow_transp.inputs["Color"].default_value = (0.95, 0.97, 1.0, 1.0)
            final_mix = nt.nodes.new("ShaderNodeMixShader")
            nt.links.new(lp.outputs["Is Shadow Ray"], final_mix.inputs["Fac"])
            nt.links.new(glass_mix.outputs["Shader"], final_mix.inputs[1])
            nt.links.new(shadow_transp.outputs["BSDF"], final_mix.inputs[2])
            nt.links.new(final_mix.outputs["Shader"], out_node.inputs["Surface"])
        return m

    if mat in ("Metal", "DiamondPlate"):
        bsdf.inputs["Metallic"].default_value = 0.84

    scan_maps = resolve_part_scan_maps(mat, overrides=scan_overrides)
    if scan_maps:
        _wire_triplanar_scan_shader(nt, bsdf, col, mat, scan_maps)
    elif mat not in ("SmoothPlastic", "Plastic", "Ice"):
        _wire_procedural_pbr_shader(nt, bsdf, col, mat)

    if transparency and transparency > 0:
        bsdf.inputs["Alpha"].default_value = max(0.0, 1.0 - transparency)
    return m


def add_part(p):
    shape = p.get("shape") or "Block"
    sx, sy, sz = p["size"]
    if p.get("class") == "WedgePart":
        # Roblox wedge: full height at the back (+Z local), sloping to the front (-Z): profile in local y-z
        hx, hy, hz = sx / 2, sy / 2, sz / 2
        verts = [(-hx, -hy, -hz), (-hx, -hy, hz), (-hx, hy, hz), (hx, -hy, -hz), (hx, -hy, hz), (hx, hy, hz)]
        faces = [(0, 1, 2), (3, 5, 4), (0, 3, 4, 1), (1, 4, 5, 2), (0, 2, 5, 3)]
        mesh = bpy.data.meshes.new(p["name"])
        mesh.from_pydata(verts, [], faces)
        obj = bpy.data.objects.new(p["name"], mesh)
        bpy.context.collection.objects.link(obj)
        local_scale = Matrix.Identity(3)
    else:
        if shape == "Ball":
            bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=0.5)
            local_scale = Matrix.Diagonal((min(sx, sy, sz),) * 3)
        elif shape == "Cylinder":
            bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.5, depth=1.0)
            obj = bpy.context.active_object
            # Roblox cylinders lie along local X: rotate the mesh's Z axis onto X
            obj.data.transform(Matrix.Rotation(math.radians(90), 4, "Y"))
            local_scale = Matrix.Diagonal((sx, min(sy, sz), min(sy, sz)))
        else:
            bpy.ops.mesh.primitive_cube_add(size=1.0)
            local_scale = Matrix.Diagonal((sx, sy, sz))
        obj = bpy.context.active_object
        obj.name = p["name"]
    if p.get("class") == "WedgePart":
        pass
    r = Matrix(p.get("rot") or ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
    m3 = C @ r @ local_scale @ C.inverted() if p.get("class") != "WedgePart" else C @ r @ C.inverted()
    if p.get("class") == "WedgePart":
        # the wedge's verts are already in local studs (rbx local axes): map them through C as well
        obj.data.transform(C.to_4x4())
    else:
        obj.data.transform(C.to_4x4())
    mw = m3.to_4x4()
    mw.translation = to_b(p["pos"])
    obj.matrix_world = mw
    obj.data.materials.append(material(p["name"], tuple(p.get("color") or (163, 162, 165)), p.get("material") or "Plastic", p.get("transparency") or 0))
    if any(ch.get("kind") == "light" for ch in (p.get("children") or [])) and hasattr(obj, "visible_shadow"):
        obj.visible_shadow = False  # (a lamp's head holds its own light: in Roblox its own part never blocks it)
    if float(p.get("transparency") or 0) >= 0.99:
        obj.hide_render = True
    return obj


def _apply_texture(objs, tex_path, alpha_clip=False, emissive=False):
    """Replace every material on the given objects with one that uses tex_path as the base-colour
    image texture. For foliage (alpha_clip=True) the material uses alpha-clip blend so leaf quads
    cut out correctly. For screens/consoles (emissive=True) it wires tex_path to Emission too."""
    img = _load_image_cached(tex_path, non_color=False)
    for obj in objs:
        mat = bpy.data.materials.new(obj.name + "_tex")
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        tex_node.image = img
        nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
        if emissive:
            for ek in ("Emission Color", "Emission"):
                if ek in bsdf.inputs:
                    nt.links.new(tex_node.outputs["Color"], bsdf.inputs[ek])
                    break
            if "Emission Strength" in bsdf.inputs:
                bsdf.inputs["Emission Strength"].default_value = 2.4
            bsdf.inputs["Roughness"].default_value = 0.18
        if alpha_clip:
            nt.links.new(tex_node.outputs["Alpha"], bsdf.inputs["Alpha"])
            try:
                mat.blend_method = "CLIP"
                mat.shadow_method = "CLIP"
            except AttributeError:
                pass
        obj.data.materials.clear()
        obj.data.materials.append(mat)


def _apply_pbr_maps(objs, mat_name, maps, emissive_from_color=False, alpha_clip=False):
    """Wire full 5-channel PBR maps (Color / Normal / Roughness / Metallic / Emissive) into Principled BSDF."""
    if not isinstance(maps, dict) or not any(maps.get(k) and os.path.isfile(maps[k]) for k in ("color", "normal", "roughness", "metallic", "emissive")):
        return False
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(mat_name)
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        color_node = None
        for m in ("color", "normal", "roughness", "metallic", "emissive"):
            p = maps.get(m)
            if not p or not os.path.isfile(p):
                continue
            node = nt.nodes.new("ShaderNodeTexImage")
            node.image = _load_image_cached(p, non_color=(m not in ("color", "emissive")))
            if m == "color":
                color_node = node
                nt.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
                if alpha_clip:
                    nt.links.new(node.outputs["Alpha"], bsdf.inputs["Alpha"])
            elif m == "roughness":
                nt.links.new(node.outputs["Color"], bsdf.inputs["Roughness"])
            elif m == "metallic":
                nt.links.new(node.outputs["Color"], bsdf.inputs["Metallic"])
            elif m == "normal":
                nm = nt.nodes.new("ShaderNodeNormalMap")
                nt.links.new(node.outputs["Color"], nm.inputs["Color"])
                nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
            elif m == "emissive":
                for ek in ("Emission Color", "Emission"):
                    if ek in bsdf.inputs:
                        nt.links.new(node.outputs["Color"], bsdf.inputs[ek])
                        break
                if "Emission Strength" in bsdf.inputs:
                    bsdf.inputs["Emission Strength"].default_value = 2.8
        if emissive_from_color and color_node is not None and not maps.get("emissive"):
            for ek in ("Emission Color", "Emission"):
                if ek in bsdf.inputs:
                    nt.links.new(color_node.outputs["Color"], bsdf.inputs[ek])
                    break
            if "Emission Strength" in bsdf.inputs:
                bsdf.inputs["Emission Strength"].default_value = 2.4
    for obj in objs:
        obj.data.materials.clear()
        obj.data.materials.append(mat)
    return True


def _apply_trim(objs, worldmeshes_dir, sheet, style=None):
    """Apply a shared trim sheet's Color + Normal + Roughness PNGs to objects."""
    maps = resolve_trim_maps(worldmeshes_dir, sheet, style=style)
    if not maps or not all(ch in maps for ch in ("color", "normal", "roughness")):
        return False
    mat_name = f"arch_{style}_{sheet}" if style else f"kit_trim_{sheet}"
    return _apply_pbr_maps(objs, mat_name, maps)


def _clear_to_grey(objs):
    """Remove any materials that might show as magenta (broken image reference) and replace with
    a neutral stone grey Principled BSDF."""
    for obj in objs:
        has_broken = False
        for mat in (obj.data.materials or []):
            if mat and mat.use_nodes:
                for node in mat.node_tree.nodes:
                    if node.type == "TEX_IMAGE" and (node.image is None or not os.path.isfile(node.image.filepath)):
                        has_broken = True
                        break
        if has_broken or not obj.data.materials:
            m = bpy.data.materials.new(obj.name + "_grey")
            m.use_nodes = True
            m.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = (0.42, 0.40, 0.37, 1.0)
            obj.data.materials.clear()
            obj.data.materials.append(m)


def _fbx_import(path):
    """Import an FBX and return the imported mesh objects.  The FBXes were exported with
    axis_forward='-Z', axis_up='Y' and a 180-deg pre-turn about Z (see meshes_blender.py export_fbx).
    Importing with the same axis settings undoes the coordinate mapping and brings geometry back
    to Blender Z-up space, correctly oriented."""
    before = set(bpy.data.objects)
    try:
        bpy.ops.import_scene.fbx(filepath=path, axis_forward="-Z", axis_up="Y", use_manual_orientation=True)
    except Exception:
        # older Blender: try without use_manual_orientation
        bpy.ops.import_scene.fbx(filepath=path, axis_forward="-Z", axis_up="Y")
    return [o for o in bpy.data.objects if o not in before and o.type == "MESH"]


def _obj_import(path):
    """Import a Wavefront OBJ (arch_kit module or hlod_baker proxy) in Roblox Y-up space -> Blender Z-up space."""
    before = set(bpy.data.objects)
    try:
        bpy.ops.wm.obj_import(filepath=path, forward_axis="NEGATIVE_Z", up_axis="Y")
    except Exception:
        try:
            bpy.ops.wm.obj_import(filepath=path)
        except Exception:
            bpy.ops.import_scene.obj(filepath=path, axis_forward="-Z", axis_up="Y")
    return [o for o in bpy.data.objects if o not in before and o.type == "MESH"]


def load_mesh_templates(worldmeshes_dir, mesh_names, extra_dirs=None, hlod_manifest=None, style=None):
    """Import each distinct FBX or OBJ (arch_kit / hlod_baker) once into a hidden template collection.
    Returns:
      templates: dict name -> (list of objects, native_size_rbx [sx, sy, sz], textured_bool, pre_turned_bool)
      missing:   set of names whose source mesh was not found
    """
    search_dirs = [d for d in ([worldmeshes_dir] + list(extra_dirs or [])) if d and os.path.isdir(d)]
    reg_path = os.path.join(worldmeshes_dir, "meshes.json") if worldmeshes_dir else ""
    reg = {}
    if reg_path and os.path.isfile(reg_path):
        with open(reg_path, encoding="utf-8-sig") as fh:
            reg = json.load(fh)

    tmpl_coll = bpy.data.collections.new("_MeshTemplates")
    bpy.context.scene.collection.children.link(tmpl_coll)
    tmpl_coll.hide_viewport = True
    tmpl_coll.hide_render = True

    templates = {}
    missing = set()

    for name in sorted(set(mesh_names)):
        src = resolve_mesh_source(name, search_dirs, reg=reg, hlod_manifest=hlod_manifest, style=style)
        if not src or not src.get("native_size") or min(src["native_size"]) < 1e-6:
            missing.add(name)
            continue

        objs = _fbx_import(src["path"]) if src["format"] == "fbx" else _obj_import(src["path"])
        if not objs:
            missing.add(name)
            continue

        textured = False
        reg_entry = reg.get(name) if isinstance(reg.get(name), dict) else {}
        if reg_entry.get("glass"):
            glass_mat = material(f"glass_{name}", (175, 205, 225), "Glass", 0.72)
            for obj in objs:
                obj.data.materials.clear()
                obj.data.materials.append(glass_mat)
            textured = True
        elif reg_entry.get("tiling_pbr"):
            import arch_pbr  # noqa: PLC0415

            tmat = arch_pbr.build_cycles_tiling_material(
                f"archpbr_{name}",
                reg_entry["tiling_pbr"],
                load_img_fn=_load_image_cached,
            )
            for obj in objs:
                obj.data.materials.clear()
                obj.data.materials.append(tmat)
            textured = True
        elif isinstance(src.get("pbr_maps"), dict):
            # Prefer full multi-channel PBR maps (imported glTF/Poly Haven/TRELLIS.2 or arch_kit trim sheets)
            primary_maps = src["pbr_maps"]
            sec_maps = resolve_trim_maps(
                [os.path.dirname(src["path"])] + search_dirs, "secondary", style=style
            ) if src["kind"] == "arch_kit" else None
            if sec_maps and len(objs) > 1:
                for obj in objs:
                    if obj.name.lower().endswith("_secondary"):
                        _apply_pbr_maps([obj], f"pbr_{name}_secondary", sec_maps)
                    else:
                        _apply_pbr_maps([obj], f"pbr_{name}_primary", primary_maps)
                textured = True
            else:
                textured = _apply_pbr_maps(
                    objs,
                    f"pbr_{src['kind']}_{name}",
                    primary_maps,
                    emissive_from_color=bool(src.get("emissive")),
                    alpha_clip=bool(src.get("foliage")),
                )
        elif src.get("texture") and os.path.isfile(src["texture"]):
            _apply_texture(objs, src["texture"], alpha_clip=src.get("foliage", False), emissive=bool(src.get("emissive")))
            textured = True

        if not textured and name in reg and not reg[name].get("textured"):
            _clear_to_grey(objs)

        for obj in objs:
            for coll in list(obj.users_collection):
                coll.objects.unlink(obj)
            tmpl_coll.objects.link(obj)
            obj.hide_set(True)
            obj.hide_render = True

        if not textured:
            for obj in objs:
                if not obj.data.materials:
                    obj.data.materials.append(None)

        templates[name] = (objs, src["native_size"], bool(textured), bool(src.get("pre_turned", True)))

    return templates, missing


def place_mesh_part(p, templates):
    """Place linked duplicates of the mesh template for part p where Roblox puts the MeshPart: the mesh's own box
    fitted to the part's Size and centred on its CFrame. Returns the placed objects ([] = template missing: the
    caller keeps the primitive).

    The box is the template's own, as imported (Blender world space of the import): FBXes from export_fbx carry a
    180 deg pre-turn about Z (undone by ROT_Z_180), whereas arch_kit/hlod_baker OBJs are already un-turned.
    Axes: Blender X = Roblox X, Blender Y = Roblox -Z, Blender Z = Roblox Y (C)."""
    name = p.get("mesh")
    if name not in templates:
        return []
    tmpl = templates[name]
    objs, textured = tmpl[0], tmpl[2]
    pre_turned = tmpl[3] if len(tmpl) > 3 else True
    corners = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    lo = Vector([min(c[i] for c in corners) for i in range(3)])
    hi = Vector([max(c[i] for c in corners) for i in range(3)])
    ext, mid = hi - lo, (lo + hi) / 2
    sx, sy, sz = p["size"]  # Roblox [X, Y (height), Z] -> Blender X, Z, Y
    fit = Matrix.Diagonal(
        (
            sx / ext.x if ext.x > 1e-6 else 1.0,
            sz / ext.y if ext.y > 1e-6 else 1.0,
            sy / ext.z if ext.z > 1e-6 else 1.0,
            1.0,
        )
    )
    r_blender = C @ Matrix(p.get("rot") or ((1, 0, 0), (0, 1, 0), (0, 0, 1))) @ C.inverted()
    turn = ROT_Z_180 if pre_turned else Matrix.Identity(4)
    place = Matrix.Translation(to_b(p["pos"])) @ r_blender.to_4x4() @ turn @ fit @ Matrix.Translation(-mid)
    placed = []
    for tmpl_obj in objs:
        # linked duplicate: shared mesh data, its own transform
        new_obj = tmpl_obj.copy()
        if not textured:
            # as the game dresses it (src/kit/WorldMeshes.luau): an untextured mesh shows its part's Material and
            # Color - per object, the mesh data is shared
            m = material(name, tuple(p.get("color") or (163, 162, 165)), p.get("material") or "Plastic", 0)
            for slot in new_obj.material_slots:
                slot.link = "OBJECT"
                slot.material = m
        bpy.context.scene.collection.objects.link(new_obj)
        new_obj.hide_set(False)
        new_obj.hide_render = False
        new_obj.matrix_world = place @ tmpl_obj.matrix_world
        placed.append(new_obj)
    return placed


def placement_proof(placed):
    """The largest gap (studs) between a placed mesh's box, read back from Blender, and its part's box, both in the
    part's own frame: where Roblox puts the MeshPart. A look that moves a mesh is not evidence."""
    bpy.context.view_layer.update()
    worst = 0.0
    for objs, p in placed:
        r_inv = (C @ Matrix(p.get("rot") or ((1, 0, 0), (0, 1, 0), (0, 0, 1))) @ C.inverted()).inverted()
        centre = to_b(p["pos"])
        pts = [r_inv @ (o.matrix_world @ Vector(c) - centre) for o in objs for c in o.bound_box]
        sx, sy, sz = p["size"]
        half = (sx / 2, sz / 2, sy / 2)  # Blender X, Y, Z = Roblox X, Z, Y
        for i in range(3):
            worst = max(worst, abs(min(q[i] for q in pts) + half[i]), abs(max(q[i] for q in pts) - half[i]))
    return worst




def add_rig_figure(rig_kind, eye_b, target_b, terrain_z_at, scene=None, at=None, lateral_offset=0.0):
    """Build an accurate R6 (4x5x2 studs, eye 4.5) or R15 (4.5x5.5x2 studs, eye 5.0) scale reference figure."""
    spec = get_rig_spec(rig_kind)
    grey_mat = material(f"{spec['name'].upper()}ScaleRef", spec["color"], "SmoothPlastic", 0)

    fwd = target_b - eye_b
    fwd_xy = Vector((fwd.x, fwd.y, 0.0))
    if fwd_xy.length < 0.1:
        fwd_xy = Vector((1.0, 0.0, 0.0))
    fwd_xy = fwd_xy.normalized()
    right = Vector((-fwd_xy.y, fwd_xy.x, 0.0))

    dist = 10.0
    if scene is not None and at is None:
        hit, hit_loc, _, _, _, _ = scene.ray_cast(bpy.context.view_layer.depsgraph, eye_b, fwd_xy, distance=12.0)
        if hit:
            dist = max(4.0, min(10.0, (hit_loc - eye_b).length - 1.0))
    if at is not None:
        foot_bx = at.x + right.x * lateral_offset
        foot_by = at.y + right.y * lateral_offset
    else:
        foot_bx = eye_b.x + fwd_xy.x * dist + right.x * (2.5 + lateral_offset)
        foot_by = eye_b.y + fwd_xy.y * dist + right.y * (2.5 + lateral_offset)

    foot_bz = at.z if at is not None else None
    if scene is not None and at is None:
        hit_dn, hit_loc_dn, _, _, _, _ = scene.ray_cast(
            bpy.context.view_layer.depsgraph,
            Vector((foot_bx, foot_by, eye_b.z + 6.0)),
            Vector((0.0, 0.0, -1.0)),
            distance=200.0,
        )
        if hit_dn:
            foot_bz = hit_loc_dn.z
    if foot_bz is None:
        foot_bz = max(terrain_z_at(foot_bx, foot_by), eye_b.z - spec["eye_height"])

    face_dx = eye_b.x - foot_bx
    face_dy = eye_b.y - foot_by
    yaw = math.atan2(face_dy, face_dx) - math.pi / 2

    created = []
    for part_name, (sx, sy, sz), local_x_offset, bottom_z_offset in spec["parts"]:
        me = bpy.data.meshes.new(f"{spec['name'].upper()}_{part_name}")
        hx, hy, hz = sx / 2.0, sy / 2.0, sz / 2.0
        verts = [
            (-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
            (-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz),
        ]
        faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        me.from_pydata(verts, [], faces)
        me.update()
        obj = bpy.data.objects.new(f"{spec['name'].upper()}_{part_name}", me)
        bpy.context.scene.collection.objects.link(obj)
        cx = foot_bx + local_x_offset * math.cos(yaw)
        cy = foot_by + local_x_offset * math.sin(yaw)
        cz = foot_bz + bottom_z_offset + sz / 2.0
        obj.location = (cx, cy, cz)
        obj.rotation_euler = (0.0, 0.0, yaw)
        obj.data.materials.append(grey_mat)
        created.append(obj)
    return created


def add_r6_figure(eye_b, target_b, terrain_z_at, scene=None, at=None):
    """Backward-compatible wrapper placing an R6 scale reference figure."""
    return add_rig_figure("r6", eye_b, target_b, terrain_z_at, scene=scene, at=at)


def _terrain_height_lookup(terr):
    """Return a callable(bx, by) -> bz that approximates the terrain's Z at a Blender XY position,
    by sampling the nearest grid cell of every ground patch there and keeping the top one."""
    patches = (terr or {}).get("ground", [])
    if not patches:
        return lambda bx, by: 0.0

    def lookup(bx, by):
        # Blender: bx=Roblox X, by=Roblox-Z negated, bz=Roblox Y
        # Reverse: Roblox X = bx, Roblox Z = -by
        rx, rz = bx, -by
        best_z = None
        for g in patches:
            nx_g, nz_g, step = g["nx"], g["nz"], g["step"]
            x0, z0 = g["x0"], g["z0"]
            hs = g["heights"]
            ix = int(round((rx - x0) / step))
            iz = int(round((rz - z0) / step))
            if 0 <= ix < nx_g and 0 <= iz < nz_g:
                h = hs[ix * nz_g + iz]  # Roblox Y (height) -> Blender Z
                # keep the TOP patch when a far backdrop ring runs underneath the playable terrain
                best_z = h if best_z is None else max(best_z, h)
        return best_z if best_z is not None else 0.0

    return lookup


def night_sky(scene, L, clock):
    """Night as Roblox shows it (the compiled lighting, e.g. the "night" preset): the moon is the directional light
    (opposite the day sun, its height from the clock), the sky a deep gradient toward the atmosphere's colour, the
    shadows lit by the world's outdoor ambient (a Light Path mix: the camera sees the sky, surfaces get the ambient),
    the preset's exposure."""
    mclock = (clock + 12.0) % 24.0
    elev = max(8.0, 90 * (1 - abs(mclock - 12) / 6.5)) if 5.5 < mclock < 18.5 else 8.0
    tint = (L.get("colorCorrection") or {}).get("tint", (202, 216, 255))
    moon = bpy.data.objects.new("Moon", bpy.data.lights.new("Moon", "SUN"))
    scene.collection.objects.link(moon)
    moon.data.energy = 0.6 * float(L.get("brightness", 1))
    moon.data.color = [c / 255 for c in tint]
    moon.data.angle = math.radians(0.6)
    moon.rotation_euler = (math.radians(90 - elev), 0, math.radians(35 + 180))
    world = bpy.data.worlds.new("Night")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    bg = nt.nodes.get("Background")
    hor = [srgb_to_linear(c) * 0.55 for c in ((L.get("atmosphere") or {}).get("color", (62, 72, 102)))]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    nt.links.new(tc.outputs["Generated"], sep.inputs[0])
    nt.links.new(sep.outputs["Z"], ramp.inputs["Fac"])
    els = ramp.color_ramp.elements
    els[0].position, els[0].color = 0.0, (*hor, 1)
    els[1].position, els[1].color = 0.6, (0.004, 0.006, 0.014, 1)
    mid = els.new(0.15)
    mid.color = (hor[0] * 0.35, hor[1] * 0.35, hor[2] * 0.45, 1)
    amb = [srgb_to_linear(c) * 1.6 for c in L.get("outdoorAmbient", (44, 54, 84))]
    try:  # the camera sees the sky; diffuse light comes from the ambient
        lp = nt.nodes.new("ShaderNodeLightPath")
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        a = next(i for i in mix.inputs if i.name == "A" and i.type == "RGBA")
        b = next(i for i in mix.inputs if i.name == "B" and i.type == "RGBA")
        out = next(o for o in mix.outputs if o.type == "RGBA")
        a.default_value = (*amb, 1)
        nt.links.new(ramp.outputs["Color"], b)
        nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs["Factor"])
        nt.links.new(out, bg.inputs["Color"])
    except Exception:  # noqa: BLE001 - an older Blender: the gradient alone
        nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 1.0
    scene.view_settings.exposure = float(L.get("exposure", 0.0))


_FACE_DIRS_RBX = {
    "front": (0.0, 0.0, -1.0),
    "back": (0.0, 0.0, 1.0),
    "top": (0.0, 1.0, 0.0),
    "bottom": (0.0, -1.0, 0.0),
    "right": (1.0, 0.0, 0.0),
    "left": (-1.0, 0.0, 0.0),
}


def add_part_lights(p, is_cycles=False):
    """Convert Roblox PointLight / SpotLight / SurfaceLight children into matched Blender lights.
    Honors `shadows` (default True unless explicitly False), SpotLight cone angle + face aim,
    and SurfaceLight rectangular AREA light sizing."""
    n = 0
    sx, sy, sz = p.get("size") or (1.0, 1.0, 1.0)
    r_mat = Matrix(p.get("rot") or ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
    for ch in p.get("children") or []:
        if ch.get("kind") != "light":
            continue
        sp = ch.get("spec") or {}
        ltype = str(sp.get("type", "point")).strip().lower()
        rng = float(sp.get("range", 16))
        br = float(sp.get("brightness", 1))
        col = [c / 255.0 for c in sp.get("color", (255, 220, 180))]
        cast_sh = sp.get("shadows", True) is not False

        if ltype == "spot":
            ld = bpy.data.lights.new("PartSpot", "SPOT")
            ld.energy = math.pi * rng * rng * br * (1.35 if is_cycles else 1.2)
            ld.spot_size = math.radians(_clamp(float(sp.get("angle", 60.0)), 10.0, 170.0))
            ld.spot_blend = 0.38
            ld.shadow_soft_size = 0.45
        elif ltype == "surface":
            ld = bpy.data.lights.new("PartArea", "AREA")
            ld.shape = "RECTANGLE"
            face_key = str(sp.get("face", "Front")).strip().lower()
            if face_key in ("top", "bottom"):
                ld.size, ld.size_y = max(0.5, float(sx)), max(0.5, float(sz))
            elif face_key in ("left", "right"):
                ld.size, ld.size_y = max(0.5, float(sz)), max(0.5, float(sy))
            else:
                ld.size, ld.size_y = max(0.5, float(sx)), max(0.5, float(sy))
            ld.energy = math.pi * rng * rng * br * 0.85
            if hasattr(ld, "spread"):
                ld.spread = math.radians(_clamp(float(sp.get("angle", 105.0)), 20.0, 175.0))
        else:
            ld = bpy.data.lights.new("PartLight", "POINT")
            ld.energy = math.pi * rng * rng * br
            ld.shadow_soft_size = 0.45

        ld.color = col
        if hasattr(ld, "use_shadow"):
            ld.use_shadow = cast_sh
        if hasattr(ld, "use_custom_distance"):
            ld.use_custom_distance = True
            ld.cutoff_distance = rng

        lo = bpy.data.objects.new(ld.name, ld)
        lo.location = to_b(p["pos"])
        if ltype in ("spot", "surface"):
            face_key = str(sp.get("face", "Bottom" if ltype == "spot" else "Front")).strip().lower()
            local_dir = Vector(_FACE_DIRS_RBX.get(face_key, (0.0, -1.0, 0.0)))
            world_dir_rbx = r_mat @ local_dir
            world_dir_b = Vector((world_dir_rbx.x, -world_dir_rbx.z, world_dir_rbx.y))
            if world_dir_b.length > 1e-6:
                lo.rotation_euler = world_dir_b.normalized().to_track_quat("-Z", "Y").to_euler()
        bpy.context.scene.collection.objects.link(lo)
        n += 1
    return n


def write_labels(scene, cam, labels, path):
    """project the blueprint's labels ("at" in studs, Roblox axes) into this shot; a point off the picture or behind
    something (a ray-cast from the camera) is "not in view" - kit/world/frame_labels.py draws them"""
    from bpy_extras.object_utils import world_to_camera_view

    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    w_px, h_px = scene.render.resolution_x, scene.render.resolution_y
    out = []
    for lb in labels:
        if not isinstance(lb, dict) or "at" not in lb or "text" not in lb:
            continue
        p = to_b(lb["at"])
        v = world_to_camera_view(scene, cam, p)
        seen = v.z > 0 and 0.0 <= v.x <= 1.0 and 0.0 <= v.y <= 1.0
        if seen:
            d = p - cam.location
            hit, loc, _, _, _, _ = scene.ray_cast(dg, cam.location, d.normalized(), distance=d.length)
            seen = not hit or (loc - cam.location).length >= d.length - 1.0
        out.append({"text": str(lb["text"]), "px": [round(v.x * w_px, 1), round((1.0 - v.y) * h_px, 1)],
                    "seen": bool(seen)})
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"size": [w_px, h_px], "labels": out}, fh, indent=1)


def add_ground(g, mat, rock=None, rock_slope=38.0):
    nx, nz, step = g["nx"], g["nz"], g["step"]
    hs = g["heights"]
    verts, faces = [], []
    for ix in range(nx):
        for iz in range(nz):
            x, z = g["x0"] + ix * step, g["z0"] + iz * step
            verts.append(tuple(to_b((x, hs[ix * nz + iz], z))))
    for ix in range(nx - 1):
        for iz in range(nz - 1):
            a = ix * nz + iz
            faces.append((a, a + nz, a + nz + 1, a + 1))
    mesh = bpy.data.meshes.new("Ground")
    mesh.from_pydata(verts, [], faces)
    mesh.shade_smooth() if hasattr(mesh, "shade_smooth") else None
    obj = bpy.data.objects.new("Ground", mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    if rock is not None:
        # slopes steeper than rockSlope render as rock, as the game paints them (src/kit/Environment.luau)
        obj.data.materials.append(rock)
        limit = math.cos(math.radians(rock_slope))
        for poly in mesh.polygons:
            poly.material_index = 1 if abs(poly.normal.z) < limit else 0  # (the y/z flip makes faces point down)


def look_at(cam, target):
    d = (target - cam.location).normalized()
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def apply_world_atmosphere_and_grade(scene, converted, is_cycles=False, world_bounds=None, bloom=None):
    """Apply converted Atmosphere Volume Scatter (bounded volume cube in Cycles so infinite world rays
    never black out sky/sunlight!), AgX/ACES color management, Glare FOG_GLOW bloom, and Compositor grade."""
    atm_cfg = converted.get("atmosphere") or {}
    if atm_cfg.get("enabled"):
        dens = float(atm_cfg["density"])
        if is_cycles and world_bounds is not None:
            lo_b, hi_b = world_bounds
            pad = Vector((28.0, 28.0, 24.0))
            vmin, vmax = lo_b - pad, hi_b + pad
            ctr = (vmin + vmax) * 0.5
            ext = vmax - vmin
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=ctr)
            vbox = bpy.context.active_object
            vbox.name = "_KitAtmosphereVolume"
            vbox.scale = (max(ext.x, 40.0), max(ext.y, 40.0), max(ext.z, 30.0))
            vmat = bpy.data.materials.new("_KitAtmosphereMat")
            vmat.use_nodes = True
            vnt = vmat.node_tree
            vnt.nodes.clear()
            vout = vnt.nodes.new("ShaderNodeOutputMaterial")
            vs = vnt.nodes.new("ShaderNodeVolumeScatter")
            vs.inputs["Color"].default_value = (*atm_cfg["color_linear"], 1.0)
            # Gentle Cycles volumetric mist density so god-rays read cleanly without muddy noise
            vs.inputs["Density"].default_value = min(0.0045, dens * 0.45)
            if "Anisotropy" in vs.inputs:
                vs.inputs["Anisotropy"].default_value = float(atm_cfg.get("anisotropy", 0.55))
            vnt.links.new(vs.outputs["Volume"], vout.inputs["Volume"])
            vbox.data.materials.append(vmat)
            if hasattr(vbox, "visible_shadow"):
                vbox.visible_shadow = False
        elif not is_cycles and scene.world and scene.world.use_nodes:
            nt = scene.world.node_tree
            out_node = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None)
            if out_node is not None:
                vs = nt.nodes.new("ShaderNodeVolumeScatter")
                vs.inputs["Color"].default_value = (*atm_cfg["color_linear"], 1.0)
                vs.inputs["Density"].default_value = dens
                if "Anisotropy" in vs.inputs:
                    vs.inputs["Anisotropy"].default_value = float(atm_cfg["anisotropy"])
                nt.links.new(vs.outputs["Volume"], out_node.inputs["Volume"])

    cc_cfg = converted.get("color_correction") or {}
    available_vt = [i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items]
    for vt in cc_cfg.get("fallback_view_transforms", ["AgX", "ACES", "Filmic"]):
        if vt in available_vt:
            scene.view_settings.view_transform = vt
            break
    look_want = cc_cfg.get("look")
    if not look_want and scene.view_settings.view_transform == "AgX":
        look_want = "AgX - Medium High Contrast"
    if look_want and hasattr(scene.view_settings, "look"):
        try:
            avail_looks = [i.identifier for i in scene.view_settings.bl_rna.properties["look"].enum_items]
            if look_want in avail_looks:
                scene.view_settings.look = look_want
        except Exception:  # noqa: BLE001
            pass
    scene.view_settings.exposure = float(cc_cfg.get("exposure", 0.0))
    scene.view_settings.gamma = float(cc_cfg.get("gamma", 1.0))

    comp = cc_cfg.get("compositor") or {}
    bloom_on = isinstance(bloom, dict) and float(bloom.get("intensity", 0.0)) > 0.05
    if comp.get("use_nodes") or bloom_on:
        try:
            scene.use_nodes = True
            cnt = scene.node_tree
            rl = next((n for n in cnt.nodes if n.type == "R_LAYERS"), None)
            co = next((n for n in cnt.nodes if n.type == "COMPOSITE"), None)
            if rl and co:
                cur_out = rl.outputs["Image"]
                if comp.get("use_nodes"):
                    bc = cnt.nodes.new("CompositorNodeBrightContrast")
                    bc.inputs["Bright"].default_value = float(comp.get("brightness", 0.0)) * 50.0
                    bc.inputs["Contrast"].default_value = float(comp.get("contrast", 0.0))
                    hsv = cnt.nodes.new("CompositorNodeHueSat")
                    hsv.inputs["Saturation"].default_value = float(comp.get("saturation", 1.0))
                    cb = cnt.nodes.new("CompositorNodeColorBalance")
                    cb.correction_method = "LIFT_GAMMA_GAIN"
                    cb.gain = tuple(comp.get("tint_linear", [1.0, 1.0, 1.0]))
                    cnt.links.new(cur_out, bc.inputs["Image"])
                    cnt.links.new(bc.outputs["Image"], hsv.inputs["Image"])
                    cnt.links.new(hsv.outputs["Image"], cb.inputs["Image"])
                    cur_out = cb.outputs["Image"]
                if bloom_on:
                    gl = cnt.nodes.new("CompositorNodeGlare")
                    gl.glare_type = "FOG_GLOW"
                    gl.quality = "HIGH"
                    if hasattr(gl, "threshold"):
                        gl.threshold = float(bloom.get("threshold", 1.15))
                    if hasattr(gl, "mix"):
                        gl.mix = _clamp(-0.85 + float(bloom.get("intensity", 0.5)) * 0.45, -0.9, 0.0)
                    if hasattr(gl, "size"):
                        gl.size = 7
                    cnt.links.new(cur_out, gl.inputs["Image"])
                    cur_out = gl.outputs["Image"]
                cnt.links.new(cur_out, co.inputs["Image"])
        except Exception:  # noqa: BLE001
            pass


def apply_camera_dof(cam_data, dof_cfg):
    """Apply converted Roblox DepthOfFieldEffect settings to a Blender camera."""
    if not isinstance(dof_cfg, dict) or not hasattr(cam_data, "dof"):
        return
    cam_data.dof.use_dof = bool(dof_cfg.get("use_dof", False))
    if cam_data.dof.use_dof:
        cam_data.dof.focus_distance = float(dof_cfg.get("focus_distance", 65.0))
        cam_data.dof.aperture_fstop = float(dof_cfg.get("aperture_fstop", 4.0))
        if hasattr(cam_data.dof, "aperture_blades"):
            cam_data.dof.aperture_blades = int(dof_cfg.get("aperture_blades", 6))


def main(argv):
    # absolute: Blender resolves a relative render path against its own folder, not the project
    path, out_dir = os.path.abspath(argv[0]), os.path.abspath(argv[1])
    res = (1920, 1080)
    if "--res" in argv:
        w_px, h_px = argv[argv.index("--res") + 1].split("x")
        res = (int(w_px), int(h_px))
    rig_arg = argv[argv.index("--rig") + 1] if "--rig" in argv and argv.index("--rig") + 1 < len(argv) else "r6"
    rigs_to_place = parse_rig_mode(rig_arg)
    hlod_arg = argv[argv.index("--hlod") + 1] if "--hlod" in argv and argv.index("--hlod") + 1 < len(argv) else None
    engine_cfg = parse_engine_config(argv)
    with open(path, encoding="utf-8-sig") as fh:
        w = json.load(fh)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    engine_info = configure_render_engine(scene, engine_cfg)
    is_cycles = engine_info["engine"] == "CYCLES"
    scene.render.resolution_x, scene.render.resolution_y = res
    scene.render.film_transparent = False

    # --- real meshes: load FBX templates, arch_kit OBJs + PBR trims, and hlod_baker proxy OBJs ---
    # E.g. games/<Game>/build/worlds/<World>.json -> games/<Game>/build/worldmeshes/
    build_dir = os.path.dirname(os.path.dirname(path))
    worldmeshes_dir = os.path.join(build_dir, "worldmeshes")
    arch_dir = os.path.join(build_dir, "arch_kit")
    hlod_dir = os.path.join(build_dir, "hlod")
    hlod_manifest = None
    for cand_hlod in [hlod_arg, os.path.join(hlod_dir, "hlod_manifest.json"), os.path.join(os.path.dirname(path), "hlod_manifest.json")]:
        if cand_hlod and os.path.isfile(cand_hlod):
            with open(cand_hlod, encoding="utf-8-sig") as fh:
                hlod_manifest = json.load(fh)
            hlod_dir = os.path.dirname(os.path.abspath(cand_hlod))
            break

    all_parts = w["parts"]
    mesh_part_names = [p["mesh"] for p in all_parts if p.get("mesh")]
    extra_dirs = [d for d in (arch_dir, hlod_dir, os.path.dirname(path)) if os.path.isdir(d)]
    templates, missing_meshes = {}, set()
    if mesh_part_names and (os.path.isdir(worldmeshes_dir) or extra_dirs or hlod_manifest):
        templates, missing_meshes = load_mesh_templates(
            worldmeshes_dir,
            mesh_part_names,
            extra_dirs=extra_dirs,
            hlod_manifest=hlod_manifest,
            style=w.get("style"),
        )

    # --- place all parts ---
    meshes_placed = 0
    placeholders_primitive = 0
    placed_meshes = []  # (objects, part): the placement proof below
    # mesh placeholder parts have transparency=1 (the runtime replaces them with real MeshParts):
    # include them here so we can substitute the real FBX mesh.  Non-mesh parts at transparency=1
    # are still invisible and skipped.
    parts = [p for p in all_parts if (p.get("transparency") or 0) < 1 or p.get("mesh")]
    for p in parts:
        if p.get("mesh"):
            placed = place_mesh_part(p, templates)
            if placed:
                meshes_placed += 1
                placed_meshes.append((placed, p))
            else:
                placeholders_primitive += 1
                # the placeholder was invisible (transparency=1); only add a primitive if we have one
                if (p.get("transparency") or 0) < 1:
                    add_part(p)
        else:
            add_part(p)
    distinct_meshes = len(templates)
    lights_placed = sum(add_part_lights(p, is_cycles=is_cycles) for p in all_parts)
    # every placed mesh read back against its part's box (where Roblox puts the MeshPart): a look that moves a
    # mesh is not evidence
    placement_error = placement_proof(placed_meshes)
    if placement_error > 0.1:
        print(json.dumps({"status": "fail",
                          "summary": f"world look: a mesh sits {placement_error:.2f} studs off its part's box (where Roblox puts it)",
                          "next_action": "fix place_mesh_part in kit/world/look_blender.py before showing these renders"}))
        return 1

    terr = w.get("terrain") or {}
    grass = material("ground", (106, 127, 63), "Grass", 0)
    rock_mat = material("rockface", (112, 108, 102), "Slate", 0)
    for g in terr.get("ground", []):
        add_ground(g, grass, rock_mat if g.get("rock") else None, float(g.get("rockSlope") or 38))
    rock = material("rock", (102, 108, 111), "Slate", 0)
    for op in terr.get("solids", []):
        s = op["spec"]
        if op["kind"] == "ball":
            o = add_part({"name": "TerrainBall", "size": [2 * s["radius"]] * 3, "pos": s["center"], "shape": "Ball", "color": (102, 108, 111), "material": "Slate"})
        elif op["kind"] == "cylinder":
            bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=s["radius"], depth=s["height"], location=to_b(s["center"]))
            o = bpy.context.active_object
            o.data.materials.append(rock)
        elif op["kind"] == "block":
            add_part({"name": "TerrainBlock", "size": s["size"], "pos": s["center"], "color": (102, 108, 111), "material": "Slate"})
    water = material("water", (40, 90, 120), "Glass", 0.3)
    for wv in terr.get("water", []):
        add_part({"name": "Water", "size": wv["size"], "pos": wv["center"], "color": (40, 90, 120), "material": "Glass", "transparency": 0.3})
    _ = water
    # light from the compiled lighting (synced with lighting_compiler.luau)
    converted_lighting = convert_roblox_lighting(w)
    L = w.get("lighting") or {}
    clock = float(converted_lighting["lighting"]["clockTime"])
    night = bool(converted_lighting["sky"]["is_night"])
    elev = float(converted_lighting["sky"]["sun_elevation_deg"])
    atm = L.get("atmosphere") or {}
    if night:
        night_sky(scene, L, clock)
    sun_col = [c / 255 for c in atm.get("color", (255, 244, 230))]
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    if night:
        sun = None
    else:
        scene.collection.objects.link(sun)
    if not night:
        sun.data.energy = 2.2 * float(L.get("brightness", 2)) / 2
        sun.data.color = sun_col
        sun.data.angle = float(converted_lighting["sky"]["sun_size_rad"])
        sun.rotation_euler = (math.radians(90 - elev), 0, math.radians(35))
        world = bpy.data.worlds.new("Sky")
        scene.world = world
        world.use_nodes = True
        nt = world.node_tree
        bg = nt.nodes.get("Background")
        amb = L.get("outdoorAmbient", (128, 140, 160))
        sky = None
        try:
            sky = nt.nodes.new("ShaderNodeTexSky")
            types = [i.identifier for i in sky.bl_rna.properties["sky_type"].enum_items]
            for t in ("NISHITA", "MULTIPLE_SCATTERING", "SINGLE_SCATTERING", "HOSEK_WILKIE", "PREETHAM"):
                if t in types:
                    sky.sky_type = t
                    break
            if hasattr(sky, "sun_elevation"):
                sky.sun_elevation = math.radians(elev)
                sky.sun_rotation = math.radians(35)
            elif hasattr(sky, "sun_direction"):
                sky.sun_direction = (math.cos(math.radians(elev)) * math.sin(math.radians(35)), -math.cos(math.radians(elev)) * math.cos(math.radians(35)), math.sin(math.radians(elev)))
            if hasattr(sky, "sun_disc"):
                sky.sun_disc = False
            if hasattr(sky, "air_density") and elev < 24.0:
                sky.air_density = 1.45
            if hasattr(sky, "dust_density") and elev < 24.0:
                sky.dust_density = 1.85
            nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
            bg.inputs["Strength"].default_value = 0.42
        except Exception:  # noqa: BLE001 — an older Blender: the flat ambient colour, as before
            sky = None
        if sky is None:
            bg.inputs["Color"].default_value = [srgb_to_linear(c) for c in amb] + [1]
            bg.inputs["Strength"].default_value = 0.8
    # cameras & world bounds
    pts = [to_b(p["pos"]) for p in w["parts"] if not p.get("backdrop")]
    for g in [g for g in terr.get("ground", []) if not g.get("backdrop")]:  # the shot frames the terrain too, not just the parts
        hs = g["heights"]
        pts += [to_b((g["x0"], min(hs), g["z0"])), to_b((g["x0"] + (g["nx"] - 1) * g["step"], max(hs), g["z0"] + (g["nz"] - 1) * g["step"]))]
    lo = Vector((min(v.x for v in pts), min(v.y for v in pts), min(v.z for v in pts)))
    hi = Vector((max(v.x for v in pts), max(v.y for v in pts), max(v.z for v in pts)))
    centre = (lo + hi) / 2
    apply_world_atmosphere_and_grade(
        scene,
        converted_lighting,
        is_cycles=is_cycles,
        world_bounds=(lo, hi),
        bloom=L.get("bloom"),
    )
    objectives = w.get("objectives") or []
    target_r = objectives[0]["pos"] if objectives else None
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):  # (a last run's labels and unlabelled copies: this run writes its own)
        if f.endswith(".labels.json") or f.endswith(".raw.png"):
            os.remove(os.path.join(out_dir, f))
    renders = []
    stations = []  # every shot's camera in Roblox's own axes: kit world studio shoots the very same views in Studio

    def rbx(v):  # (Blender -> Roblox axes, studs)
        return [round(v.x, 3), round(v.z, 3), round(-v.y, 3)]

    # terrain height lookup for grounding the R6 figure
    terrain_z = _terrain_height_lookup(terr)

    def shoot(name, loc, target, fov=70, extra_labels=None, own_labels=None, kind="view", title=None, about=None,
              rig=None):
        base, k = name, 2
        while name in [s["name"] for s in stations]:  # (two views or objectives whose names come out the same
            name, k = f"{base}_{k}", k + 1           # as a file name: each keeps its own picture)
        cam_data = bpy.data.cameras.new(name)
        cam_data.sensor_fit = "VERTICAL"
        cam_data.angle_y = math.radians(fov)
        cam_data.clip_end = 5000
        apply_camera_dof(cam_data, converted_lighting.get("dof"))
        cam = bpy.data.objects.new(name, cam_data)
        scene.collection.objects.link(cam)
        cam.location = loc
        look_at(cam, target)
        scene.camera = cam
        scene.render.filepath = os.path.join(out_dir, name + ".png")
        bpy.ops.render.render(write_still=True)
        renders.append(os.path.relpath(scene.render.filepath).replace("\\", "/"))
        # the blueprint's plain-word labels for this shot (kit world look draws them); a named view carries its own
        labels = own_labels if own_labels is not None else (list(w["labels"]) + list(extra_labels or []) if w.get("labels") else [])
        if labels:
            write_labels(scene, cam, labels, os.path.join(out_dir, name + ".labels.json"))
        stations.append({"name": name, "kind": kind, "title": title or name, "about": about or "",
                         "file": name + ".png", "cam": rbx(cam.location), "target": rbx(target), "fov": fov,
                         "rig": rbx(rig) if rig is not None else None})

    spawns = [p for p in w["parts"] if p.get("spawn")]
    dg = bpy.context.evaluated_depsgraph_get()

    def behind_rig(name, feet, toward, kind, title, about):
        # what the player sees: Roblox's default camera, 12 studs behind the reference rig standing at `feet` and 7.5 up,
        # pulled in when a wall stands behind it
        primary_rig = get_rig_spec(rigs_to_place[0])
        head = feet + Vector((0, 0, primary_rig["eye_height"]))
        tgt = toward
        if (tgt - head).length < 4:
            tgt = head + Vector((0, 20, 0))
        fwd = Vector((tgt.x - feet.x, tgt.y - feet.y, 0.0))
        fwd = fwd.normalized() if fwd.length > 1e-6 else Vector((0.0, 1.0, 0.0))
        dist = 12.0
        hit, loc, _, _, _, _ = scene.ray_cast(dg, head, -fwd, distance=dist)
        if hit:
            dist = (loc - head).length - 0.6
        if dist < 2.0:
            eye = head + fwd * 0.4
            shoot(name, eye, eye + fwd * 40.0, kind=kind, title=title + " (through his eyes: a wall is at his back)",
                  about=about)
            return
        cam = feet - fwd * dist + Vector((0.0, 0.0, 7.5))
        # Roblox's camera stays level on the character: aim 40 studs ahead at 6 up so elevated terraces do not crop the rig
        tgt = feet + fwd * 40.0 + Vector((0.0, 0.0, 6.0))
        fig_objs = []
        if len(rigs_to_place) == 2:
            fig_objs.extend(add_rig_figure("r6", cam, tgt, terrain_z, scene=scene, at=feet, lateral_offset=-2.5))
            fig_objs.extend(add_rig_figure("r15", cam, tgt, terrain_z, scene=scene, at=feet, lateral_offset=2.5))
            rig_label = "scale rigs (R6 4x5x2 + R15 4.5x5.5x2)"
        else:
            fig_objs.extend(add_rig_figure(rigs_to_place[0], cam, tgt, terrain_z, scene=scene, at=feet))
            rig_label = f"you ({primary_rig['name'].upper()} rig, {primary_rig['height']:g} studs tall)"
        you = [{"at": [feet.x, feet.z + primary_rig["height"] + 0.6, -feet.y], "text": rig_label}]
        shoot(name, cam, tgt, extra_labels=you, kind=kind, title=title, about=about, rig=feet)
        for fo in fig_objs:
            bpy.data.objects.remove(fo, do_unlink=True)

    first_spawn = None
    for i, s in enumerate(spawns[:6]):
        feet = to_b((s["pos"][0], s["pos"][1] + s["size"][1] / 2, s["pos"][2]))
        first_spawn = feet if first_spawn is None else first_spawn
        if target_r:
            tgt = to_b((target_r[0], target_r[1] + 3, target_r[2]))
        else:
            tgt = Vector((centre.x, centre.y, feet.z + 4.5))
        toward = f"toward {objectives[0].get('name', 'the objective')}" if target_r else "toward the middle of the map"
        behind_rig(f"eye_{i + 1}", feet, tgt, "spawn", f"spawn {i + 1}",
                   f"what a player sees first at spawn {i + 1}: Roblox's own camera behind the R6 rig, looking {toward}")
    for v in w.get("views") or []:  # the blueprint's own camera views (inside a house, down a lane)
        if isinstance(v, dict) and v.get("at") and v.get("target"):
            nm = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in str(v.get("name", "view")))
            shoot(f"view_{nm}", to_b(v["at"]), to_b(v["target"]), fov=float(v.get("fov", 70)),
                  own_labels=list(v.get("labels") or []), kind="view",
                  title=str(v.get("name", "view")).replace("_", " "),
                  about=str(v.get("shows") or "a view the blueprint names (its \"views\")"))
    # AT each objective (the first two), looking back the way the player came: the web tour (kit world shots) has
    # always stood there; the eye-level look only ever looked AT it from the spawns
    for o in [o for o in objectives if isinstance(o, dict) and o.get("pos")][:2]:
        p = to_b(o["pos"])
        back = first_spawn if first_spawn is not None else Vector((centre.x, centre.y, p.z))
        # he stands 6 studs short of the objective on the way he came (an objective's point is often ON the thing -
        # against the wall, inside the shrine), on the first floor under that spot; no floor there (the step leaves
        # a ledge): on the objective's own spot
        way = Vector((back.x - p.x, back.y - p.y, 0.0))
        way = way.normalized() if way.length > 1e-6 else Vector((0.0, -1.0, 0.0))
        feet = None
        for spot in (p + way * 6.0, p):
            hit, loc, _, _, _, _ = scene.ray_cast(dg, spot + Vector((0.0, 0.0, 3.0)), Vector((0.0, 0.0, -1.0)), distance=12.0)
            if hit:
                feet = Vector((spot.x, spot.y, loc.z))
                break
        if feet is None:
            feet = Vector((p.x, p.y, max(terrain_z(p.x, p.y), p.z)))
        nm = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in str(o.get("name", "objective")))
        behind_rig(f"at_{nm}", feet, Vector((back.x, back.y, feet.z + 4.5)), "objective",
                   f"at {o.get('name', 'the objective')}",
                   f"standing at {o.get('name', 'the objective')}, looking back "
                   + ("toward spawn 1" if first_spawn is not None else "over the map"))
    span = max((hi - lo).x, (hi - lo).y, 40)
    shoot("over", Vector((lo.x - span * 0.25, lo.y - span * 0.25, hi.z + span * 0.55)), Vector((centre.x, centre.y, lo.z)), fov=50,
          kind="over", title="the whole place from above", about="an establishing shot from above one corner (no player here)")
    for f in os.listdir(out_dir):  # (a station a last run made and this one did not: its picture would lie)
        stem = f[:-4] if f.endswith(".png") and not f.endswith(".raw.png") else None
        if stem and stem.split("_")[0] in ("eye", "view", "at", "over") and stem not in [s["name"] for s in stations]:
            os.remove(os.path.join(out_dir, f))
    with open(os.path.join(out_dir, "stations.json"), "w", encoding="utf-8") as fh:
        json.dump({"world": w["name"], "res": list(res), "night": bool(night), "rig_mode": rig_arg,
                   "engine": engine_info,
                   "lit_by": f"Blender ({engine_info['engine']}/{engine_info['backend']}) from the world's compiled lighting + CC0 PBR materials",
                   "stations": stations}, fh, indent=1)
    print(json.dumps({"status": "pass",
                      "summary": f"{len(renders)} render(s) of {w['name']} [{engine_info['engine']}/{engine_info['backend']}]; {meshes_placed} mesh(es) placed ({distinct_meshes} distinct template(s)), {placeholders_primitive} primitive placeholder(s) (missing mesh); every mesh on its part's box to {placement_error:.3f} studs",
                      "next_action": f"look at {out_dir}",
                      "renders": renders,
                      "engine": engine_info,
                      "meshes_placed": meshes_placed,
                      "distinct_meshes": distinct_meshes,
                      "placeholders_primitive": placeholders_primitive,
                      "placement_error": round(placement_error, 4),
                      "rig_mode": rig_arg,
                      "lights": lights_placed, "night": bool(night),
                      "res": list(res), "stations": [s["name"] for s in stations]}))
    return 0


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    try:
        sys.exit(main(argv))
    except Exception as exc:  # noqa: BLE001 — one JSON verdict line, even on a crash
        import traceback

        traceback.print_exc()
        print(json.dumps({"status": "fail", "summary": f"look crashed: {exc}", "next_action": "read the traceback above"}))
        sys.exit(2)
