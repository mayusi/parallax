"""scene_composer.py -- Master Blender-Native World v4 Scene Composer & Cycles OptiX Renderer.

Builds live, inspectable `.blend` environments and renders 1080p/4K Cycles OptiX views using:
  - Real 4K CC0 Poly Haven HDRIs + aligned directional sunlight + bounded Cycles volumetric haze
  - Multi-layer weathered PBR shaders (anti-tiling macro breakup, wet asphalt rain puddles, micro-displacement)
  - Molded 3D architecture (`arch_molded.py`), botanical branching trees & wall ivy (`foliage_gn.py`)
  - Real CC0 Poly Haven photogrammetry 3D models & local GPU Tier-2 assets (`asset_forge.py`)
  - 3-Ring Horizon Framing (Hero Block -> Midground Street Canyon -> Distant Skyline Silhouettes)
  - 3 Art Direction Modes: `cinema_blender`, `photoreal_roblox`, `stylized_aaa`
  - First-class Enterable POI markers (`KitPoiDoor`, `KitPoiSwitch`, `KitPoiTerminal`, `KitPoiSeat`, `KitPoiArea`)

Usage (headless Blender):
    blender -b --factory-startup --python-exit-code 2 -P kit/world/v4/scene_composer.py -- <scene_v4.json>
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
REPO_ROOT = os.path.abspath(os.path.join(WORLD_DIR, "..", ".."))
for _p in (HERE, WORLD_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import arch_molded  # noqa: E402
import env_materials  # noqa: E402
import foliage_gn  # noqa: E402
import placement_audit  # noqa: E402
import polyhaven_catalog as PH  # noqa: E402
try:
    import asset_forge  # noqa: E402
except Exception:
    asset_forge = None
try:
    import hero_props  # noqa: E402
except Exception:
    hero_props = None
try:
    import terrain_sculpt  # noqa: E402
except Exception:
    terrain_sculpt = None
try:
    import micro_detail_engine  # noqa: E402
except Exception:
    micro_detail_engine = None
try:
    import vignette_dresser  # noqa: E402
except Exception:
    vignette_dresser = None

DISALLOWED_AI3D_SOURCES = frozenset({"gpu", "trellis2", "hunyuan3d21", "partcrafter", "triposr", "instantmesh", "ai3d", "gen3d"})


def validate_scene_no_ai3d(spec: dict[str, Any]) -> None:
    """Fail-fast guard enforcing World v4 Zero-AI-3D policy before any scene work begins."""
    disallowed = getattr(asset_forge, "DISALLOWED_GENERATIVE_3D_SOURCES", DISALLOWED_AI3D_SOURCES)
    for p_cfg in spec.get("props") or []:
        src = str(p_cfg.get("source") or "").strip().lower()
        if src in disallowed:
            raise ValueError(
                f"Generative 3D AI model synthesis ('{src}') is disabled in Parallax World v4 "
                f"(prop '{p_cfg.get('name') or p_cfg.get('asset')}'); use Tier-1 'polyhaven', Tier-2 'cad', or vetted 'local' meshes."
            )
        p_path = p_cfg.get("path")
        if p_path:
            if asset_forge is not None and hasattr(asset_forge, "is_disallowed_ai3d_path"):
                is_bad = bool(asset_forge.is_disallowed_ai3d_path(str(p_path)))
            else:
                norm_p = str(p_path).replace("\\", "/").lower()
                is_bad = "build/worldprops/make/" in norm_p or any(
                    tok in norm_p for tok in (".trellis.", ".hunyuan.", ".partcrafter.", ".triposr.", ".instantmesh.")
                )
            if is_bad:
                raise ValueError(
                    f"Disallowed generative AI-3D mesh path '{p_path}' on prop '{p_cfg.get('name') or p_cfg.get('asset')}'; "
                    "use Tier-1 'polyhaven' CC0 scans or Tier-2 'cad' Blender assemblies."
                )


STUD_PER_METER = 1.0 / 0.28  # 3.57142857 studs per real meter


def _configure_cycles_optix(scene, samples: int = 96, res_x: int = 1920, res_y: int = 1080, style_mode: str = "cinema_blender"):
    import bpy

    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons.get("cycles")
    gpu_ok = False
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
    scene.cycles.samples = int(samples)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.015
    scene.cycles.use_denoising = True
    try:
        scene.cycles.denoiser = "OPTIX" if gpu_ok else "OPENIMAGEDENOISE"
    except Exception:
        pass
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 4
    scene.cycles.transmission_bounces = 6
    scene.cycles.transparent_max_bounces = 12
    scene.cycles.volume_bounces = 0
    if hasattr(scene.cycles, "volume_step_rate"):
        scene.cycles.volume_step_rate = 2.0
    if hasattr(scene.cycles, "volume_preview_step_rate"):
        scene.cycles.volume_preview_step_rate = 2.0
    scene.cycles.sample_clamp_indirect = 10.0

    scene.render.resolution_x = int(res_x)
    scene.render.resolution_y = int(res_y)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"

    # Filmic AgX color management
    avail = [i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items]
    if "AgX" in avail:
        scene.view_settings.view_transform = "AgX"
        try:
            scene.view_settings.look = "AgX - Medium High Contrast" if style_mode != "stylized_aaa" else "AgX - High Contrast"
        except Exception:
            pass
    elif "Filmic" in avail:
        scene.view_settings.view_transform = "Filmic"


def _setup_hdri_and_atmosphere(scene, cfg: dict[str, Any], style_mode: str, lighting_mood: str = "golden_hour"):
    import bpy

    mood = str(lighting_mood or "golden_hour").strip().lower()
    mood_defaults = {
        "coastal_sun": {
            "hdri": "qwantani_late_afternoon_puresky",
            "hdri_rot_deg": 65.0,
            "hdri_strength": 1.65,
            "exposure": 0.10,
            "volumetric_density": 0.00045,
            "haze_color": (0.94, 0.96, 1.0),
        },
        "twilight_neon": {
            "hdri": "modern_evening_street",
            "hdri_rot_deg": 180.0,
            "hdri_strength": 0.72,
            "exposure": 0.35,
            "volumetric_density": 0.0014,
            "haze_color": (0.58, 0.68, 0.90),
        },
        "venetian_twilight": {
            "hdri": "venice_sunset",
            "hdri_rot_deg": 42.0,
            "hdri_strength": 1.18,
            "exposure": 0.05,
            "volumetric_density": 0.00105,
            "haze_color": (1.0, 0.85, 0.65),
        },
        "exoplanet_dark": {
            "hdri": "rogland_clear_night",
            "hdri_rot_deg": 18.0,
            "hdri_strength": 0.48,
            "hdri_tint": (0.14, 0.20, 0.36),
            "exposure": 0.22,
            "volumetric_density": 0.00028,
            "haze_color": (0.10, 0.18, 0.34),
        },
        "solstice_golden": {
            "hdri": "qwantani_late_afternoon_puresky",
            "hdri_rot_deg": 118.0,
            "hdri_strength": 1.32,
            "exposure": -0.10,
            "volumetric_density": 0.00042,
            "haze_color": (1.0, 0.90, 0.72),
        },
        "solstice_cathedral": {
            "hdri": "qwantani_late_afternoon_puresky",
            "hdri_rot_deg": 118.0,
            "hdri_strength": 1.32,
            "exposure": -0.10,
            "volumetric_density": 0.00042,
            "haze_color": (1.0, 0.90, 0.72),
        },
    }.get(mood, {})

    hdri_id = str(cfg.get("hdri") or mood_defaults.get("hdri") or "belfast_sunset_puresky")
    hdri_rot = float(cfg.get("hdri_rot_deg", mood_defaults.get("hdri_rot_deg", 125.0)))
    hdri_strength = float(cfg.get("hdri_strength", mood_defaults.get("hdri_strength", 1.15)))
    exposure = float(cfg.get("exposure", mood_defaults.get("exposure", -0.35)))
    scene.view_settings.exposure = exposure

    world = bpy.data.worlds.new("WorldV4")
    world.use_nodes = True
    scene.world = world
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = hdri_strength

    # Locate cached HDRI (offline-first, live fetch fallback)
    hdri_path = None
    for cand_res in ("4k", "2k"):
        for ext in ("hdr", "exr"):
            p = os.path.join(PH.hdri_dir(), f"{hdri_id}_{cand_res}.{ext}")
            if os.path.isfile(p):
                hdri_path = p
                break
        if hdri_path:
            break
    if not hdri_path:
        try:
            hdri_path = PH.fetch_hdri(hdri_id, res="4k")
        except Exception:
            hdri_path = None

    if hdri_path and os.path.isfile(hdri_path):
        tc = nt.nodes.new("ShaderNodeTexCoord")
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(hdri_rot))
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(hdri_path, check_existing=True)
        nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
        nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
        hdri_tint = cfg.get("hdri_tint") or mood_defaults.get("hdri_tint")
        if hdri_tint is not None:
            mx = nt.nodes.new("ShaderNodeMix")
            mx.data_type = "RGBA"
            mx.blend_type = "MULTIPLY"
            mx.inputs["Factor"].default_value = 1.0
            mx.inputs["B"].default_value = (float(hdri_tint[0]), float(hdri_tint[1]), float(hdri_tint[2]), 1.0)
            nt.links.new(env.outputs["Color"], mx.inputs["A"])
            nt.links.new(mx.outputs["Result"], bg.inputs["Color"])
        else:
            nt.links.new(env.outputs["Color"], bg.inputs["Color"])
    else:
        sky = nt.nodes.new("ShaderNodeTexSky")
        sky.sky_type = "NISHITA"
        sky.sun_elevation = math.radians(14.0)
        sky.sun_rotation = math.radians(hdri_rot)
        nt.links.new(sky.outputs["Color"], bg.inputs["Color"])

    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    # Matched directional golden raking sun lamp for razor-sharp shadows & puddle glints
    sun_cfg = cfg.get("sun") or {}
    if sun_cfg.get("enabled", True):
        sun_d = bpy.data.lights.new("V4_KeySun", type="SUN")
        sun_d.energy = float(sun_cfg.get("energy", 3.8 if style_mode != "stylized_aaa" else 4.6))
        sun_d.color = tuple(sun_cfg.get("color", (1.0, 0.80, 0.56)))
        sun_d.angle = math.radians(float(sun_cfg.get("angle_deg", 1.2)))
        sun_o = bpy.data.objects.new("V4_KeySun", sun_d)
        elev = float(sun_cfg.get("elevation_deg", 19.0))
        azim = float(sun_cfg.get("azimuth_deg", 232.0))
        sun_o.rotation_euler = (math.radians(90.0 - elev), 0.0, math.radians(azim))
        scene.collection.objects.link(sun_o)

    # Gentle bounded volumetric atmosphere box (never blacks out distant HDRI sky!)
    default_vol = mood_defaults.get("volumetric_density", 0.0012 if style_mode != "photoreal_roblox" else 0.0007)
    vol_dens = float(cfg.get("volumetric_density", default_vol))
    if vol_dens > 1e-5:
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -20.0, 48.0))
        vbox = bpy.context.active_object
        vbox.name = "V4_AtmosphereVolume"
        vbox.scale = (340.0, 340.0, 120.0)
        vmat = bpy.data.materials.new("V4_AtmosphereMat")
        vmat.use_nodes = True
        vnt = vmat.node_tree
        vnt.nodes.clear()
        vout = vnt.nodes.new("ShaderNodeOutputMaterial")
        vs = vnt.nodes.new("ShaderNodeVolumeScatter")
        vs.inputs["Color"].default_value = tuple(cfg.get("haze_color", mood_defaults.get("haze_color", (1.0, 0.88, 0.74)))) + (1.0,)
        vs.inputs["Density"].default_value = vol_dens
        if "Anisotropy" in vs.inputs:
            vs.inputs["Anisotropy"].default_value = 0.65
        vnt.links.new(vs.outputs["Volume"], vout.inputs["Volume"])
        vbox.data.materials.append(vmat)
        if hasattr(vbox, "visible_shadow"):
            vbox.visible_shadow = False


def _setup_compositor(scene, style_mode: str):
    """Add subtle warm optical bloom (Glare FOG_GLOW) + ultra-gentle filmic edge vignette (0.90..1.0)."""
    try:
        scene.use_nodes = True
        nt = getattr(scene, "node_tree", None)
        if nt is None:
            return
        rl = next((n for n in nt.nodes if n.type == "R_LAYERS"), None)
        co = next((n for n in nt.nodes if n.type == "COMPOSITE"), None)
        if rl is None or co is None:
            return
        gl = nt.nodes.new("CompositorNodeGlare")
        gl.glare_type = "FOG_GLOW"
        gl.quality = "HIGH"
        gl.mix = 0.0
        gl.threshold = 1.45 if style_mode != "stylized_aaa" else 1.15
        gl.size = 7
        nt.links.new(rl.outputs["Image"], gl.inputs["Image"])
        out_sock = gl.outputs["Image"]

        # Ultra-gentle filmic radial edge vignette (multiplier strictly 0.90..1.0, never dark corners!)
        if style_mode == "cinema_blender":
            try:
                em = nt.nodes.new("CompositorNodeEllipseMask")
                em.width = 0.88
                em.height = 0.88
                bl = nt.nodes.new("CompositorNodeBlur")
                bl.filter_type = "FAST_GAUSS"
                bl.use_relative = True
                bl.factor_x = 22.0
                bl.factor_y = 22.0
                mr = nt.nodes.new("CompositorNodeMapRange")
                mr.use_clamp = True
                mr.inputs["From Min"].default_value = 0.0
                mr.inputs["From Max"].default_value = 1.0
                mr.inputs["To Min"].default_value = 0.91
                mr.inputs["To Max"].default_value = 1.0
                mx = nt.nodes.new("CompositorNodeMixRGB")
                mx.blend_type = "MULTIPLY"
                mx.inputs["Fac"].default_value = 1.0
                nt.links.new(em.outputs["Mask"], bl.inputs["Image"])
                nt.links.new(bl.outputs["Image"], mr.inputs["Value"])
                nt.links.new(out_sock, mx.inputs[1])
                nt.links.new(mr.outputs["Value"], mx.inputs[2])
                out_sock = mx.outputs["Image"]
            except Exception:
                out_sock = gl.outputs["Image"]

        nt.links.new(out_sock, co.inputs["Image"])
    except Exception:
        pass


class _AssetLibrary:
    """Imports each CC0 Poly Haven glTF / local GLB ONCE, normalizes pivot to bottom-center in studs,
    and cleanly instances it anywhere in the Blender scene with zero duplicate texture bloat."""

    def __init__(self, target_collection):
        import bpy

        self.target_col = target_collection
        self.proto_col = bpy.data.collections.new("_V4_AssetPrototypes")
        bpy.context.scene.collection.children.link(self.proto_col)
        self.proto_col.hide_viewport = True
        self.proto_col.hide_render = True
        self.cache: dict[str, dict[str, Any]] = {}

    def _find_gltf(self, asset_id: str) -> str | None:
        mdir = os.path.join(PH.cache_root(), "polyhaven", asset_id)
        if os.path.isdir(mdir):
            for pref in (f"{asset_id}_2k.gltf", f"{asset_id}_1k.gltf", f"{asset_id}.gltf"):
                p = os.path.join(mdir, pref)
                if os.path.isfile(p):
                    return p
            for fn in sorted(os.listdir(mdir)):
                if fn.lower().endswith((".gltf", ".glb")):
                    return os.path.join(mdir, fn)
        return None

    def load_prototype(self, asset_id: str, custom_path: str | None = None) -> dict[str, Any] | None:
        import bpy
        from mathutils import Vector

        if asset_id in self.cache:
            return self.cache[asset_id]
        if custom_path and not os.path.isabs(custom_path):
            cand_rel = os.path.join(REPO_ROOT, custom_path)
            if os.path.isfile(cand_rel):
                custom_path = cand_rel
        path = custom_path or self._find_gltf(asset_id)
        if not path or not os.path.isfile(path):
            print(f"[v4] WARN: missing asset '{asset_id}' (skipped)")
            self.cache[asset_id] = None
            return None

        before = set(bpy.data.objects)
        try:
            if path.lower().endswith((".gltf", ".glb")):
                bpy.ops.import_scene.gltf(filepath=path)
            elif path.lower().endswith(".fbx"):
                bpy.ops.import_scene.fbx(filepath=path)
            else:
                return None
        except Exception as exc:
            print(f"[v4] WARN: failed importing '{asset_id}': {exc}")
            self.cache[asset_id] = None
            return None

        added = [o for o in bpy.data.objects if o not in before]
        meshes = [o for o in added if o.type == "MESH" and len(o.data.vertices) > 0]
        if not meshes:
            for o in added:
                bpy.data.objects.remove(o, do_unlink=True)
            self.cache[asset_id] = None
            return None

        added_names = [o.name for o in added]
        # Unparent all imported glTF meshes keeping exact world transform BEFORE applying transforms & joining!
        # Make multi-user mesh data-blocks single-user first so multi-variant Poly Haven glTFs never abort transform_apply!
        bpy.ops.object.select_all(action="DESELECT")
        for o in meshes:
            if o.data is not None and o.data.users > 1:
                o.data = o.data.copy()
            o.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

        # Deduplicate Poly Haven multi-variant packs (e.g. clean + aged/rusted fire hydrants, trash cans,
        # AC units, or multi-variant fern/shrub sheets) without splitting multi-part assemblies (cabinets,
        # power box + hinged door, laptops, potted plants, table sets)!
        if (
            len(meshes) > 1
            and "set" not in asset_id.lower()
            and "cart" not in asset_id.lower()
            and "table" not in asset_id.lower()
            and "lamp" not in asset_id.lower()
            and "pipe" not in asset_id.lower()
        ):
            import re

            def _mesh_aabb(obj):
                vs = obj.data.vertices
                if not vs:
                    return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
                xs = [v.co.x for v in vs]
                ys = [v.co.y for v in vs]
                zs = [v.co.z for v in vs]
                return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))

            def _group_dist2(group):
                x0 = min(aabbs[o][0] for o in group)
                x1 = max(aabbs[o][1] for o in group)
                y0 = min(aabbs[o][2] for o in group)
                y1 = max(aabbs[o][3] for o in group)
                cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
                return cx * cx + cy * cy

            aabbs = {o: _mesh_aabb(o) for o in meshes}
            kept = None

            # 1) Explicit variant token split (_aged, _rusted, _rust) or lettered sheet (_a, _b, _c, _d)
            variant_groups: dict[str, list] = {}
            has_explicit_variants = False
            for o in meshes:
                nm = o.name.lower()
                if re.search(r"(?:^|_)(aged|rusted|rust)(?:_|$)", nm):
                    tok = re.search(r"(?:^|_)(aged|rusted|rust)(?:_|$)", nm).group(1)
                    variant_groups.setdefault(tok, []).append(o)
                else:
                    variant_groups.setdefault("base", []).append(o)
            if len(variant_groups) > 1 and "base" in variant_groups:
                has_explicit_variants = True
            else:
                letter_groups: dict[str, list] = {}
                for o in meshes:
                    m = re.match(r"^(.+)_([a-z])$", o.name.lower())
                    if m:
                        letter_groups.setdefault(m.group(2), []).append(o)
                if len(letter_groups) >= 2 and sum(len(v) for v in letter_groups.values()) == len(meshes):
                    variant_groups = letter_groups
                    has_explicit_variants = True

            if has_explicit_variants:
                best_key = min(variant_groups.keys(), key=lambda k: (_group_dist2(variant_groups[k]), k))
                kept = variant_groups[best_key]
            else:
                # 2) Connected components by padded 3D AABB overlap (keeps multi-part assemblies intact!)
                pad = 0.04
                parent = list(range(len(meshes)))

                def _find(i):
                    while parent[i] != i:
                        parent[i] = parent[parent[i]]
                        i = parent[i]
                    return i

                for i in range(len(meshes)):
                    ai = aabbs[meshes[i]]
                    for j in range(i + 1, len(meshes)):
                        aj = aabbs[meshes[j]]
                        if (
                            ai[0] <= aj[1] + pad
                            and aj[0] <= ai[1] + pad
                            and ai[2] <= aj[3] + pad
                            and aj[2] <= ai[3] + pad
                            and ai[4] <= aj[5] + pad
                            and aj[4] <= ai[5] + pad
                        ):
                            ri, rj = _find(i), _find(j)
                            if ri != rj:
                                parent[rj] = ri
                comps: dict[int, list] = {}
                for i, o in enumerate(meshes):
                    comps.setdefault(_find(i), []).append(o)
                if len(comps) > 1:
                    kept = min(comps.values(), key=_group_dist2)

            if kept and len(kept) < len(meshes):
                for o in meshes:
                    if o not in kept:
                        try:
                            bpy.data.objects.remove(o, do_unlink=True)
                        except Exception:
                            pass
                meshes = kept

        bpy.ops.object.select_all(action="DESELECT")
        for o in meshes:
            o.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        if len(meshes) > 1:
            bpy.ops.object.join()
        merged = bpy.context.view_layer.objects.active
        merged_name = merged.name
        # Remove leftover empties from glTF hierarchy cleanly by name
        for oname in added_names:
            if oname != merged_name:
                ob_rem = bpy.data.objects.get(oname)
                if ob_rem is not None:
                    try:
                        bpy.data.objects.remove(ob_rem, do_unlink=True)
                    except Exception:
                        pass

        # Compute exact vertex-level bounding box directly from mesh vertices (guaranteed zero pivot drift!)
        verts = merged.data.vertices
        xs = [v.co.x for v in verts]
        ys = [v.co.y for v in verts]
        zs = [v.co.z for v in verts]
        cx, cy, z0 = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), min(zs)
        for v in verts:
            v.co.x -= cx
            v.co.y -= cy
            v.co.z -= z0
        merged.data.update()
        # Fix Poly Haven glTF picture-frame / clock glass panes that import opaque (Transmission=0, Alpha=1)
        # so the real framed artwork & clock faces show cleanly through subtle reflective thin glass!
        if any(tok in asset_id.lower() for tok in ("frame", "clock")):
            clear_glass = env_materials.build_glass_material("v4_arch_glass")
            for mi, mat in enumerate(merged.data.materials):
                if mat is not None and "glass" in mat.name.lower():
                    merged.data.materials[mi] = clear_glass
        merged.location = (0.0, 0.0, 0.0)
        merged.rotation_euler = (0.0, 0.0, 0.0)
        merged.scale = (1.0, 1.0, 1.0)
        merged.name = f"Proto_{asset_id}"

        # Move prototype strictly into hidden prototype collection
        for col in list(merged.users_collection):
            col.objects.unlink(merged)
        self.proto_col.objects.link(merged)

        raw_h_m = max(1e-4, max(zs) - z0)
        info = {
            "id": asset_id,
            "mesh": merged.data,
            "raw_height_m": raw_h_m,
            "raw_size_m": (max(xs) - min(xs), max(ys) - min(ys), raw_h_m),
        }
        self.cache[asset_id] = info
        return info

    def place(
        self,
        asset_id: str,
        location: tuple[float, float, float],
        yaw_deg: float = 0.0,
        height_studs: float | None = None,
        scale_mul: float = 1.0,
        name: str | None = None,
        pitch_deg: float = 0.0,
        roll_deg: float = 0.0,
        custom_path: str | None = None,
        collection=None,
    ):
        import bpy

        proto = self.load_prototype(asset_id, custom_path=custom_path)
        if not proto:
            return None
        ob = bpy.data.objects.new(name or f"Inst_{asset_id}", proto["mesh"])
        ob.location = location
        ob.rotation_euler = (math.radians(pitch_deg), math.radians(roll_deg), math.radians(yaw_deg))
        if height_studs is not None and height_studs > 0:
            sc = (float(height_studs) / proto["raw_height_m"]) * scale_mul
        else:
            sc = STUD_PER_METER * scale_mul
        ob.scale = (sc, sc, sc)
        (collection or self.target_col).objects.link(ob)
        return ob


def _build_sculpted_street_and_alley(mats: dict[str, Any], collection):
    """Build crowned wet asphalt roadway, beveled modular granite curbstones, cast-iron storm-drain grates,
    flagstone sidewalks with recessed iron tree pits, weathered crosswalk stripes, and wet brick alley!"""
    import bmesh
    import bpy

    # 1. Crowned Wet Asphalt Roadway (gently arched +0.16 stud road crown sloping to gutters!)
    bm_road = bmesh.new()
    nx, ny = 24, 16
    x0, x1 = -135.0, 145.0
    y0, y1 = -44.0, -18.0
    grid = []
    for iy in range(ny + 1):
        ty = iy / ny
        y = y0 + (y1 - y0) * ty
        # Parabolic road crown peaking at center of avenue (ty = 0.5)
        crown = 0.16 * (1.0 - (2.0 * ty - 1.0) ** 2)
        row = []
        for ix in range(nx + 1):
            tx = ix / nx
            x = x0 + (x1 - x0) * tx
            row.append(bm_road.verts.new((x, y, crown)))
        grid.append(row)
    for r0, r1 in zip(grid[:-1], grid[1:]):
        for c in range(nx):
            bm_road.faces.new((r0[c], r0[c + 1], r1[c + 1], r1[c]))
    bmesh.ops.recalc_face_normals(bm_road, faces=bm_road.faces)
    arch_molded._assign_box_uvs(bm_road)
    me_road = bpy.data.meshes.new("Street_WetAsphalt")
    bm_road.to_mesh(me_road)
    bm_road.free()
    me_road.materials.append(mats["asphalt"])
    ob_road = bpy.data.objects.new("Street_WetAsphalt", me_road)
    collection.objects.link(ob_road)

    # 2. Sidewalk Flagstone Slabs, Beveled Modular Granite Curbstones, Recessed Storm Drains & Tree Pits!
    g_sw = arch_molded._BMGroup("Street_Sidewalk", mats["sidewalk"])
    g_curb = arch_molded._BMGroup("Street_GraniteCurbs", mats["curb"])
    g_alley = arch_molded._BMGroup("Street_AlleyBrick", mats["alley_brick"])
    g_iron = arch_molded._BMGroup("Street_IronGrates", mats["iron"])
    g_paint = arch_molded._BMGroup("Street_CrosswalkPaint", mats["trim_cream"])

    # North sidewalk (hero block side, Y = -18.0 .. +18.0, leaving clean brick alley gap X = +15.0 .. +29.5!)
    g_sw.box(-120.0, 15.2, -17.4, 24.0, -0.4, 0.52, bevel=0.03)
    g_sw.box(29.2, 130.0, -17.4, 24.0, -0.4, 0.52, bevel=0.03)
    # South sidewalk (across the wet avenue, Y = -62.0 .. -44.6)
    g_sw.box(-120.0, 130.0, -68.0, -44.6, -0.4, 0.52, bevel=0.03)
    # Wet cobblestone/brick side alley between Hero Cafe (X=+15) and East Warehouse (X=+29.5)!
    g_alley.box(15.0, 29.4, -17.8, 34.0, -0.35, 0.44, bevel=0.02)

    # Modular beveled granite curbstones (individual 6-stud stones with subtle bevel seams!)
    cx = -102.0
    while cx < 110.0:
        # Leave dipped driveway apron at alley mouth (X = 16.5..27.5)
        if not (16.2 <= cx <= 27.2):
            g_curb.box(cx, cx + 5.88, -18.08, -17.32, -0.15, 0.62, bevel=0.06)
        g_curb.box(cx, cx + 5.88, -44.68, -43.92, -0.15, 0.62, bevel=0.06)
        cx += 6.0

    # Recessed cast-iron storm-drain grates along gutter beside the curb!
    for gx in (-15.5, 13.8, 32.5):
        g_iron.box(gx - 1.35, gx + 1.35, -19.25, -18.12, -0.02, 0.05, bevel=0.01)
        for sl in range(7):
            sx = gx - 1.1 + sl * 0.36
            g_iron.box(sx - 0.06, sx + 0.06, -19.15, -18.22, 0.04, 0.09)

    # Weathered pedestrian crosswalk stripes conformed tightly to the parabolic road crown!
    # (Zero floating concrete slabs above the sloped gutter!)
    def _road_crown_z(y_val: float) -> float:
        ty = max(0.0, min(1.0, (y_val - y0) / (y1 - y0)))
        return 0.16 * (1.0 - (2.0 * ty - 1.0) ** 2)

    bm_paint = g_paint.bm
    for i in range(6):
        cy = -40.5 + i * 3.8
        for sx0, sx1 in ((-26.0, -18.2), (16.0, 23.8)):
            sy_steps = 4
            y_vals = [cy - 0.85 + 1.70 * (k / sy_steps) for k in range(sy_steps + 1)]
            rows = []
            for yv in y_vals:
                zv = _road_crown_z(yv) + 0.012
                rows.append((bm_paint.verts.new((sx0, yv, zv)), bm_paint.verts.new((sx1, yv, zv))))
            for r0, r1 in zip(rows[:-1], rows[1:]):
                try:
                    bm_paint.faces.new((r0[0], r0[1], r1[1], r1[0]))
                except ValueError:
                    pass

    for grp in (g_sw, g_curb, g_alley, g_iron, g_paint):
        grp.finalize(collection)


def _build_coastal_waterfront_ground(mats: dict[str, Any], col_street, col_arch, spec: dict[str, Any]):
    """Build sunlit coastal waterfront terrain: turquoise ocean horizon plane, gently sloped golden sand beach,
    beveled travertine seawall coping, wide travertine promenade, recessed cedar boardwalk deck,
    flanking coastal terrace pergolas, and distant sunlit headland/island silhouettes (zero void!)."""
    import bmesh
    import bpy

    prom_z = float(spec.get("promenade_z", 1.60))
    m_trav = mats.get("travertine") or mats["limestone"]
    m_sand = mats.get("coastal_sand") or mats["sidewalk"]
    m_cedar = mats.get("cedar_slats") or mats["floor"]
    m_bronze = mats.get("bronze") or mats["iron"]
    m_ocean = mats.get("coastal_ocean") or mats["glass"]

    # 1. Sunlit Turquoise Ocean Plane (named *Ocean* so placement_audit never treats water as solid floor!)
    bm_sea = bmesh.new()
    nx, ny = 40, 32
    x0, x1 = -620.0, 620.0
    y_near, y_far = -24.5, -620.0
    grid = []
    for iy in range(ny + 1):
        ty = (iy / ny) ** 1.65  # denser mesh near shoreline, sweeping cleanly to horizon
        y = y_near + (y_far - y_near) * ty
        row = []
        for ix in range(nx + 1):
            tx = ix / nx
            x = x0 + (x1 - x0) * tx
            row.append(bm_sea.verts.new((x, y, 0.0)))
        grid.append(row)
    for r0, r1 in zip(grid[:-1], grid[1:]):
        for c in range(nx):
            bm_sea.faces.new((r0[c], r0[c + 1], r1[c + 1], r1[c]))
    bmesh.ops.recalc_face_normals(bm_sea, faces=bm_sea.faces)
    arch_molded._assign_box_uvs(bm_sea)
    me_sea = bpy.data.meshes.new("Coastal_OceanWater")
    bm_sea.to_mesh(me_sea)
    bm_sea.free()
    me_sea.materials.append(m_ocean)
    ob_sea = bpy.data.objects.new("Coastal_OceanWater", me_sea)
    col_street.objects.link(ob_sea)

    # 2. Gently Sloped Golden Beach Sand Berm (seawall base Y=-22.2 down through shoreline Y=-28.0 under ocean!)
    bm_sand = bmesh.new()
    snx, sny = 48, 14
    sx0, sx1 = -240.0, 240.0
    sy0, sy1 = -21.8, -46.0
    s_grid = []
    for iy in range(sny + 1):
        ty = iy / sny
        y = sy0 + (sy1 - sy0) * ty
        # Smooth beach slope: Z = +0.96 at seawall -> 0.0 at Y ≈ -28.0 -> -1.35 offshore seabed
        z_base = 0.96 * (1.0 - ty * 2.42)
        if y < -29.0:
            z_base = min(z_base, -0.05 - 0.085 * (-29.0 - y))
        row = []
        for ix in range(snx + 1):
            tx = ix / snx
            x = sx0 + (sx1 - sx0) * tx
            dune = 0.09 * math.sin(x * 0.075 + 0.5) * math.sin(ty * math.pi)
            row.append(bm_sand.verts.new((x, y, z_base + dune)))
        s_grid.append(row)
    for r0, r1 in zip(s_grid[:-1], s_grid[1:]):
        for c in range(snx):
            bm_sand.faces.new((r0[c], r0[c + 1], r1[c + 1], r1[c]))
    bmesh.ops.recalc_face_normals(bm_sand, faces=bm_sand.faces)
    arch_molded._assign_box_uvs(bm_sand)
    me_sand = bpy.data.meshes.new("Coastal_BeachSand")
    bm_sand.to_mesh(me_sand)
    bm_sand.free()
    me_sand.materials.append(m_sand)
    ob_sand = bpy.data.objects.new("Coastal_BeachSand", me_sand)
    ob_sand["v4_support_role"] = "ground"
    col_street.objects.link(ob_sand)

    # 3. Wide Travertine Waterfront Promenade + Recessed Cedar Boardwalk Deck + Beveled Seawall Coping!
    g_prom = arch_molded._BMGroup("Coastal_Promenade", m_trav)
    g_deck = arch_molded._BMGroup("Coastal_Boardwalk", m_cedar)
    g_wall = arch_molded._BMGroup("Coastal_Seawall", m_trav)
    g_trim = arch_molded._BMGroup("Coastal_SeawallBronze", m_bronze)

    # Main travertine promenade plaza (behind boardwalk: Y = -15.8 .. +44.0)
    g_prom.box(-140.0, 140.0, -15.8, 44.0, -0.6, prom_z, bevel=0.04)
    # Recessed warm cedar timber boardwalk promenade strip overlooking the ocean (Y = -21.2 .. -15.8)
    g_prom.box(-140.0, 140.0, -21.4, -15.8, -0.6, prom_z - 0.08)
    plank_w = 0.86
    py = -21.05
    while py < -15.9:
        g_deck.box(-136.0, 136.0, py, min(-15.82, py + plank_w - 0.04), prom_z - 0.09, prom_z + 0.015, bevel=0.015)
        py += plank_w

    # Segmented beveled travertine seawall coping along the beach edge (Y = -22.6 .. -21.2)
    sx = -132.0
    while sx < 132.0:
        # Leave two wide coastal beach-access stair breaks at X = -34..-26 and X = +26..+34
        in_stairs = (-34.0 <= sx <= -28.0) or (26.0 <= sx <= 32.0)
        if not in_stairs:
            g_wall.box(sx, sx + 5.90, -22.55, -21.15, -0.5, prom_z + 0.16, bevel=0.05)
        else:
            # 3 stepped travertine beach stairs descending smoothly onto the golden sand!
            for si in range(3):
                sz_t = prom_z - (si + 1) * 0.28
                sy_f = -22.55 - (si + 1) * 1.15
                g_prom.box(sx, sx + 5.95, sy_f, sy_f + 1.25, -0.5, sz_t, bevel=0.03)
        sx += 6.0

    # Sleek bronze waterfront bollard posts along the seawall edge (framing the ocean view!)
    for bx in (-42.0, -24.5, -14.5, -5.0, 5.0, 14.5, 24.5, 42.0):
        g_trim.cyl_z(bx, -21.75, prom_z + 0.14, prom_z + 2.10, 0.14, segs=12)
        g_trim.cyl_z(bx, -21.75, prom_z + 2.02, prom_z + 2.20, 0.17, segs=12)

    # Low coastal rear travertine garden wall + flanking sunlit Mediterranean villas (Y = +24 .. +52, zero void behind!)
    g_wall.box(-120.0, 120.0, 25.5, 27.5, prom_z, prom_z + 3.4, bevel=0.05)
    g_prom.box(-120.0, 120.0, 25.2, 27.8, prom_z + 3.35, prom_z + 3.68, bevel=0.04)

    for grp, role_k, role_v in (
        (g_prom, "v4_support_role", "promenade"),
        (g_deck, "v4_support_role", "boardwalk"),
        (g_wall, "v4_wall_role", "wall"),
        (g_trim, None, None),
    ):
        ob = grp.finalize(col_street)
        if ob is not None and role_k:
            ob[role_k] = role_v

    # 4. Distant Organic Coastal Peninsulas (far left/right so center ocean -220..+220 stays 100% open!) + Rear Villas
    g_far_villas = arch_molded._BMGroup("Coastal_DistantVillas", m_trav)
    g_far_wood = arch_molded._BMGroup("Coastal_DistantVillaTrim", m_cedar)
    rear_villas = [
        (-78, 52, 42, 24, 24),
        (-26, 62, 44, 26, 28),
        (28, 60, 44, 26, 26),
        (82, 54, 42, 24, 24),
        (-110, 12, 34, 32, 22),
        (110, 12, 34, 32, 22),
    ]
    for hx, hy, hw, hd, hh in rear_villas:
        g_far_villas.box(hx - hw * 0.5, hx + hw * 0.5, hy - hd * 0.5, hy + hd * 0.5, -1.0, hh, bevel=0.8)
        g_far_wood.box(hx - hw * 0.46, hx + hw * 0.46, hy - hd * 0.52, hy - hd * 0.44, hh * 0.45, hh * 0.52)
    g_far_villas.finalize(col_arch)
    g_far_wood.finalize(col_arch)

    # Low sculpted organic distant headlands pushed far left (X < -280) & far right (X > +280) in muted slate-olive tone
    bm_hl = bmesh.new()
    peninsulas = [
        (-390.0, -390.0, 145.0, 75.0, 20.0),
        (-510.0, -320.0, 130.0, 80.0, 26.0),
        (395.0, -405.0, 150.0, 78.0, 22.0),
        (520.0, -335.0, 135.0, 82.0, 28.0),
    ]
    for cx, cy, rx, ry, h_peak in peninsulas:
        gn_x, gn_y = 14, 10
        h_grid = []
        for iy in range(gn_y + 1):
            vy = -1.0 + 2.0 * (iy / gn_y)
            row = []
            for ix in range(gn_x + 1):
                vx = -1.0 + 2.0 * (ix / gn_x)
                r2 = vx * vx + vy * vy
                falloff = max(0.0, 1.0 - r2)
                ridge = (falloff ** 1.65) * h_peak * (0.85 + 0.15 * math.sin(vx * 3.8 + cy * 0.02))
                row.append(bm_hl.verts.new((cx + vx * rx, cy + vy * ry, -1.2 + ridge)))
            h_grid.append(row)
        for r0, r1 in zip(h_grid[:-1], h_grid[1:]):
            for c in range(gn_x):
                f = bm_hl.faces.new((r0[c], r0[c + 1], r1[c + 1], r1[c]))
                f.smooth = True
    bmesh.ops.recalc_face_normals(bm_hl, faces=bm_hl.faces)
    arch_molded._assign_box_uvs(bm_hl)
    me_hl = bpy.data.meshes.new("Coastal_DistantHeadlands")
    bm_hl.to_mesh(me_hl)
    bm_hl.free()
    me_hl.materials.append(mats.get("roof_tile") or mats["cornice"])
    ob_hl = bpy.data.objects.new("Coastal_DistantHeadlands", me_hl)
    col_arch.objects.link(ob_hl)


def _build_twilight_alley_ground(mats: dict[str, Any], col_street, col_arch, spec: dict[str, Any]):
    """Build rain-slick twilight Japanese lantern alley (`Kurogane Yokocho`): dark glossy cobblestone pavers,
    recessed center cast-iron drainage trench with granite edging, flanking stone curbs, and moody
    blue-hour distant urban skyline silhouettes with warm apartment windows."""
    alley_z = float(spec.get("alley_z", 0.44))
    m_cobble = mats.get("wet_alley_cobble") or mats["alley_brick"]
    m_curb = mats["curb"]
    m_iron = mats["iron"]

    g_cobble = arch_molded._BMGroup("AlleyCobble_Ground", m_cobble)
    g_curb = arch_molded._BMGroup("Yokocho_SideCurbs", m_curb)
    g_drain = arch_molded._BMGroup("Yokocho_DrainChannel", m_iron)

    # Rain-slick dark cobblestone pedestrian alley & courtyard apron
    g_cobble.box(-46.0, 46.0, -54.0, 48.0, -0.45, alley_z, bevel=0.02)

    # Recessed cast-iron center drainage channel down the lantern canyon (X = -0.58 .. +0.58, Y = -46 .. +12.2)
    g_curb.box(-0.78, -0.56, -46.0, 12.2, alley_z - 0.05, alley_z + 0.025, bevel=0.012)
    g_curb.box(0.56, 0.78, -46.0, 12.2, alley_z - 0.05, alley_z + 0.025, bevel=0.012)
    g_drain.box(-0.56, 0.56, -46.0, 12.2, alley_z - 0.06, alley_z + 0.005)
    gy = -45.5
    while gy < 12.0:
        g_drain.box(-0.52, 0.52, gy, gy + 0.14, alley_z + 0.002, alley_z + 0.028)
        gy += 0.36

    # Low dressed-stone curb edging flanking both shophouse frontages (X = ±8.05)
    for sx in (-8.15, 7.65):
        g_curb.box(sx, sx + 0.50, -44.0, 12.5, alley_z - 0.04, alley_z + 0.10, bevel=0.025)

    for grp, role_v in ((g_cobble, "ground"), (g_curb, "ground"), (g_drain, "ground")):
        ob = grp.finalize(col_street)
        if ob is not None:
            ob["v4_support_role"] = role_v

    # Moody dark twilight urban canyon skyline ring (closing every sightline with warm distant windows!)
    g_sky_a = arch_molded._BMGroup("Skyline_TwilightDark", mats.get("dark_cedar") or mats["brick_aged"])
    g_sky_b = arch_molded._BMGroup("Skyline_TwilightSlate", mats.get("roof_tile") or mats["limestone"])
    g_win = arch_molded._BMGroup("Skyline_WarmWindows", mats["bulb"])
    g_crimson = arch_molded._BMGroup("Skyline_NeonAccents", mats.get("lantern_crimson") or mats["bulb"])

    skyline = [
        # North behind Kurogane Ramen courtyard (visible down the main alley!)
        (-28, 66, 30, 24, 58, 0),
        (2, 74, 34, 24, 72, 1),
        (34, 68, 30, 24, 62, 0),
        (-54, 52, 28, 26, 52, 1),
        (56, 52, 28, 26, 54, 1),
        # South behind camera (for reflections in wet cobblestone puddles!)
        (-26, -72, 32, 24, 60, 1),
        (8, -78, 36, 24, 70, 0),
        (42, -70, 30, 24, 56, 1),
        # East & West flanks
        (-56, -8, 26, 68, 54, 0),
        (56, -8, 26, 68, 58, 1),
    ]
    for idx, (bx, by, bw, bd, bh, kind) in enumerate(skyline):
        tgt = g_sky_a if kind == 0 else g_sky_b
        tgt.box(bx - bw * 0.5, bx + bw * 0.5, by - bd * 0.5, by + bd * 0.5, 0.0, bh)
        for fl in range(2, int(bh // 10)):
            wz = fl * 10.0 + 3.0
            for wi in range(-2, 3):
                if (idx * 5 + fl * 7 + wi * 3) % 4 == 0:
                    wx = bx + wi * (bw * 0.17)
                    g_win.box(wx - 1.1, wx + 1.1, by - bd * 0.5 - 0.18, by + bd * 0.5 + 0.18, wz, wz + 3.4)
        # Subtle vertical Japanese neon sign accent strip on select twilight towers
        if idx in (0, 1, 2):
            nx = bx + (bw * 0.24 if idx % 2 == 0 else -bw * 0.24)
            g_crimson.box(nx - 0.45, nx + 0.45, by - bd * 0.5 - 0.25, by - bd * 0.5 + 0.05, 28.0, 44.0)

    for grp in (g_sky_a, g_sky_b, g_win, g_crimson):
        grp.finalize(col_arch)


def _add_catenary_lantern_string(
    name: str,
    p_start: tuple[float, float, float],
    p_end: tuple[float, float, float],
    sag: float,
    spacing: float,
    wire_mat,
    warm_mat,
    crimson_mat,
    collection,
    add_point_lights: bool = True,
):
    """Build sagging overhead Japanese paper-lantern (`chochin`) string crossing a twilight alley!"""
    import bmesh
    import bpy
    from mathutils import Vector

    a, b = Vector(p_start), Vector(p_end)
    dist = (b - a).length
    n_seg = max(12, int(dist / 1.1))
    pts = []
    for i in range(n_seg + 1):
        t = i / n_seg
        p = a.lerp(b, t)
        p.z -= sag * 4.0 * t * (1.0 - t)
        pts.append((p.x, p.y, p.z))

    gw = arch_molded._BMGroup(f"{name}_Wire", wire_mat)
    gw.tube_pts(pts, r=0.045, segs=6)

    bm_warm = bmesh.new()
    bm_crim = bmesh.new()

    def _add_ovoid_lantern(bm, cx: float, cy: float, z_top: float, h: float = 1.28, r_max: float = 0.44):
        n_rings = 9
        segs = 14
        rings = []
        for ri in range(n_rings + 1):
            t = ri / n_rings
            z = z_top - t * h
            # Classic ribbed Japanese chochin ovoid silhouette
            env = math.sin(t * math.pi)
            rib = 1.0 + 0.035 * math.sin(t * math.pi * 10.0)
            rad = max(0.16, r_max * (0.35 + 0.65 * (env ** 0.72)) * rib)
            ring = [
                bm.verts.new((cx + math.cos(2.0 * math.pi * s / segs) * rad, cy + math.sin(2.0 * math.pi * s / segs) * rad, z))
                for s in range(segs)
            ]
            rings.append(ring)
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                    f.smooth = True
                except ValueError:
                    pass
        # Top & bottom dark iron lantern collars
        gw.cyl_z(cx, cy, z_top - 0.08, z_top + 0.08, r_max * 0.44, segs=12)
        gw.cyl_z(cx, cy, z_top - h - 0.08, z_top - h + 0.08, r_max * 0.40, segs=12)

    n_lanterns = max(3, int(dist / max(2.2, spacing)))
    light_objs = []
    for k in range(1, n_lanterns):
        t = k / n_lanterns
        p = a.lerp(b, t)
        p.z -= sag * 4.0 * t * (1.0 - t)
        gw.cyl_z(p.x, p.y, p.z - 0.45, p.z, 0.03, segs=6)
        is_crimson = (k % 2 == 0)
        _add_ovoid_lantern(bm_crim if is_crimson else bm_warm, p.x, p.y, p.z - 0.45)
        if add_point_lights and k % 2 == 1:
            ld = bpy.data.lights.new(f"{name}_Lt_{k}", type="POINT")
            ld.energy = 190.0
            ld.color = (1.0, 0.42, 0.22) if is_crimson else (1.0, 0.70, 0.34)
            ld.shadow_soft_size = 0.50
            lo = bpy.data.objects.new(f"{name}_Lt_{k}", ld)
            lo.location = (p.x, p.y, p.z - 1.15)
            if hasattr(lo, "visible_glossy"):
                lo.visible_glossy = False
            collection.objects.link(lo)
            light_objs.append(lo)

    created = []
    ow = gw.finalize(collection)
    if ow:
        created.append(ow)
    for bmesh_l, suffix, mat_l in ((bm_warm, "LanternsWarm", warm_mat), (bm_crim, "LanternsCrimson", crimson_mat)):
        if len(bmesh_l.faces) > 0:
            bmesh.ops.recalc_face_normals(bmesh_l, faces=bmesh_l.faces)
            arch_molded._assign_box_uvs(bmesh_l)
            me = bpy.data.meshes.new(f"{name}_{suffix}")
            bmesh_l.to_mesh(me)
            me.materials.append(mat_l)
            ob = bpy.data.objects.new(f"{name}_{suffix}", me)
            collection.objects.link(ob)
            created.append(ob)
        bmesh_l.free()
    created.extend(light_objs)
    return created


def _build_venetian_canal_ground(mats: dict[str, Any], col_street, col_arch, spec: dict[str, Any]):
    """Build sunken Venetian Grand Canal (`X in [-13, +13]`), mossy Istrian stone canal embankment quays,
    stepped water landings (`riva`), dark wet-sheen Venetian `masegni` piazza flagstones with geometric
    Istrian stone `listoni` inlay bands, and Ring-3 twilight Venetian skyline palazzi + Baroque dome!"""
    import bmesh
    import bpy

    canal_hw = float(spec.get("canal_half_width", 13.0))
    water_z = float(spec.get("water_z", 0.0))
    quay_z = float(spec.get("quay_z", 2.60))

    m_canal = mats.get("venetian_canal") or mats.get("coastal_ocean") or mats["glass"]
    m_paver = mats.get("venetian_piazza_pavers") or mats["sidewalk"]
    m_stone = mats.get("venetian_istrian_stone") or mats.get("travertine") or mats["cornice"]
    m_plaster_t = mats.get("venetian_terracotta_plaster") or mats["exterior"]
    m_plaster_o = mats.get("venetian_ochre_plaster") or mats["limestone"]
    m_plaster_c = mats.get("venetian_cream_plaster") or mats["limestone"]
    m_roof = mats.get("terracotta_roof_tile") or mats["roof"]
    m_win = mats.get("venetian_window_warm") or mats.get("shoji") or mats.get("venetian_lantern_glass") or mats["bulb"]
    m_bed = mats.get("wet_alley_cobble") or mats["asphalt"]

    # 1. Subdivided Rippled Venetian Canal Water Surface (`Z = water_z`)
    bm_w = bmesh.new()
    nx, ny = 24, 68
    wx0, wx1 = -(canal_hw + 0.45), (canal_hw + 0.45)
    wy0, wy1 = -125.0, 155.0
    grid = []
    for iy in range(ny + 1):
        ty = iy / ny
        y = wy0 + (wy1 - wy0) * ty
        row = []
        for ix in range(nx + 1):
            tx = ix / nx
            x = wx0 + (wx1 - wx0) * tx
            row.append(bm_w.verts.new((x, y, water_z)))
        grid.append(row)
    for r0, r1 in zip(grid[:-1], grid[1:]):
        for c in range(nx):
            f = bm_w.faces.new((r0[c], r0[c + 1], r1[c + 1], r1[c]))
            f.smooth = True
    bmesh.ops.recalc_face_normals(bm_w, faces=bm_w.faces)
    arch_molded._assign_box_uvs(bm_w)
    me_w = bpy.data.meshes.new("Venetian_CanalWater")
    bm_w.to_mesh(me_w)
    bm_w.free()
    me_w.materials.append(m_canal)
    ob_w = bpy.data.objects.new("Venetian_CanalWater", me_w)
    col_street.objects.link(ob_w)

    # 2. Dark Mossy Underwater Canal Bed (`Z = water_z - 3.2`)
    g_bed = arch_molded._BMGroup("Venetian_CanalBed", m_bed)
    g_bed.box(-canal_hw - 1.5, canal_hw + 1.5, wy0, wy1, water_z - 3.6, water_z - 3.0)
    g_bed.finalize(col_street)

    # 3. West & East Piazza / Canal Quay Flagstone Decks (`masegni` dark wet trachyte stones)
    g_piazza = arch_molded._BMGroup("Venetian_PiazzaFloor", m_paver)
    g_piazza.box(-76.0, -canal_hw - 0.55, -118.0, 165.0, quay_z - 0.70, quay_z)
    g_piazza.box(canal_hw + 0.55, 76.0, -118.0, 165.0, quay_z - 0.70, quay_z)
    # Far North canal island plaza closing distant vista cleanly under Campanile & North Palazzi
    g_piazza.box(-76.0, 76.0, 105.0, 165.0, quay_z - 0.70, quay_z)
    ob_piazza = g_piazza.finalize(col_street)
    if ob_piazza is not None:
        ob_piazza["v4_support_role"] = "piazza"

    # 4. Mossy Istrian-Stone Canal Quay Embankment Walls, Beveled Coping & Stepped Water Landings (`Riva`)
    g_quay = arch_molded._BMGroup("Venetian_QuayWalls", m_stone)
    for sgn in (-1.0, 1.0):
        # Battered stone quay wall plunging into dark canal water
        qx_in = sgn * canal_hw
        qx_out = sgn * (canal_hw + 1.85)
        g_quay.box(min(qx_in, qx_out), max(qx_in, qx_out), -118.0, 106.5, water_z - 3.2, quay_z - 0.24, bevel=0.04)
        # Projecting beveled Istrian-stone coping curb flush with piazza flagstones
        cx0 = sgn * (canal_hw - 0.14)
        cx1 = sgn * (canal_hw + 1.35)
        g_quay.box(min(cx0, cx1), max(cx0, cx1), -118.0, 106.5, quay_z - 0.26, quay_z + 0.02, bevel=0.04)
        # Periodic stone drainage pilasters & vertical quay buttresses along waterline
        yp = -64.0
        while yp <= 96.0:
            bx0 = sgn * (canal_hw - 0.24)
            bx1 = sgn * (canal_hw + 0.18)
            g_quay.box(min(bx0, bx1), max(bx0, bx1), yp - 0.42, yp + 0.42, water_z - 2.6, quay_z - 0.24, bevel=0.02)
            yp += 12.0

    # Solid mossy Istrian-stone North Canal Island Embankment Wall plunging into dark canal water
    # (seats Campanile_SanLorenzo & North Vista Palazzi rock-solid with ZERO floating waterline gap!)
    g_quay.box(-76.0, 76.0, 104.2, 165.0, water_z - 3.2, quay_z - 0.24, bevel=0.04)
    g_quay.box(-canal_hw - 1.5, canal_hw + 1.5, 103.85, 105.6, quay_z - 0.26, quay_z + 0.02, bevel=0.04)
    # Matching stepped stone water landing on North Campanile island embankment
    for si in range(3):
        sz_top = quay_z - (si + 1) * 0.62
        g_quay.box(-6.5, 6.5, 103.85 - (si + 1) * 0.56, 103.85 - si * 0.50, water_z - 2.4, sz_top, bevel=0.03)

    # Stepped Istrian-stone water landings (`Riva`) on East & West quays for gondolier boarding!
    for sgn, y_r0, y_r1 in ((1.0, -21.0, -11.0), (-1.0, -24.0, -15.5), (1.0, 22.0, 30.0)):
        for si in range(4):
            sz_top = quay_z - (si + 1) * 0.56
            sx0 = sgn * (canal_hw - 0.15 - si * 0.52)
            sx1 = sgn * (canal_hw - 0.15 - (si + 1) * 0.58)
            g_quay.box(min(sx0, sx1), max(sx0, sx1), y_r0, y_r1, water_z - 2.4, sz_top, bevel=0.03)

    # Geometric Venetian `listoni` cream Istrian-stone inlay strips framing Piazza San Lorenzo!
    for ix in (-34.5, -24.8, -15.2):
        g_quay.box(ix - 0.36, ix + 0.36, -14.0, 22.0, quay_z - 0.05, quay_z + 0.008, bevel=0.01)
    for iy in (-12.5, -1.5, 9.5, 20.5):
        g_quay.box(-35.0, -14.8, iy - 0.36, iy + 0.36, quay_z - 0.05, quay_z + 0.008, bevel=0.01)

    ob_quay = g_quay.finalize(col_street)
    if ob_quay is not None:
        ob_quay["v4_support_role"] = "quay"

    # 5. Ring-3 Distant Venetian Skyline Palazzi & Baroque Lagoon Dome (closing EVERY horizon sightline!)
    g_far_t = arch_molded._BMGroup("Venetian_SkylineTerracotta", m_plaster_t)
    g_far_o = arch_molded._BMGroup("Venetian_SkylineOchre", m_plaster_o)
    g_far_c = arch_molded._BMGroup("Venetian_SkylineCream", m_plaster_c)
    g_far_st = arch_molded._BMGroup("Venetian_SkylineStone", m_stone)
    g_far_rf = arch_molded._BMGroup("Venetian_SkylineRoofs", m_roof)
    g_far_wn = arch_molded._BMGroup("Venetian_SkylineWindows", m_win)

    far_blocks = [
        # Distant North Canal Closing Palazzi behind Campanile (Y = +154 .. +170, cleanly behind Campanile at Y=142!)
        (-54, 154, 34, 20, 34, 0),
        (-20, 160, 34, 20, 36, 2),
        (28, 160, 34, 20, 36, 1),
        (60, 152, 32, 20, 32, 0),
        # Distant South Canal Closing Palazzi behind camera 01 (for water reflections & reverse shots!)
        (-46, -86, 36, 22, 36, 1),
        (-6, -94, 38, 22, 34, 2),
        (36, -88, 36, 22, 38, 0),
        (-74, 10, 24, 78, 36, 1),
        (74, 10, 24, 78, 34, 0),
    ]
    for idx, (bx, by, bw, bd, bh, tone_k) in enumerate(far_blocks):
        tgt = (g_far_t, g_far_o, g_far_c)[tone_k % 3]
        tgt.box(bx - bw * 0.5, bx + bw * 0.5, by - bd * 0.5, by + bd * 0.5, quay_z, quay_z + bh)
        g_far_st.box(bx - bw * 0.5 - 0.5, bx + bw * 0.5 + 0.5, by - bd * 0.5 - 0.5, by + bd * 0.5 + 0.5, quay_z + bh - 0.9, quay_z + bh + 0.4)
        g_far_rf.box(bx - bw * 0.46, bx + bw * 0.46, by - bd * 0.46, by + bd * 0.46, quay_z + bh + 0.4, quay_z + bh + 2.8)
        for fl in range(1, 3):
            wz = quay_z + fl * 11.2 + 2.5
            for wi in range(-2, 3):
                if (idx * 5 + fl * 3 + wi) % 2 == 0:
                    wx = bx + wi * (bw * 0.17)
                    g_far_wn.box(wx - 1.1, wx + 1.1, by - bd * 0.5 - 0.14, by + bd * 0.5 + 0.14, wz, wz + 4.4)

    # Distant Baroque Venetian Church Dome (Salute-inspired cupola rising left of the Campanile in twilight mist!)
    dx_d, dy_d, dz_d = -36.0, 146.0, quay_z + 28.0
    g_far_st.cyl_z(dx_d, dy_d, quay_z, dz_d, 13.5, segs=16)
    g_far_st.lathe_z(
        dx_d,
        dy_d,
        [
            (13.2, dz_d),
            (13.0, dz_d + 4.5),
            (11.6, dz_d + 10.5),
            (8.6, dz_d + 15.8),
            (4.5, dz_d + 19.2),
            (2.2, dz_d + 20.6),
            (2.4, dz_d + 25.0),
            (1.6, dz_d + 27.6),
            (0.25, dz_d + 31.5),
        ],
        segs=16,
    )

    for grp in (g_far_t, g_far_o, g_far_c, g_far_st, g_far_rf, g_far_wn):
        grp.finalize(col_arch)


def _build_venetian_mooring_poles(poles_cfg: list[dict[str, Any]], mats: dict[str, Any], collection):
    """Build iconic Venetian spiral-striped wooden mooring poles (`pali da casada`) rising out of the canal."""
    import bmesh
    import bpy
    from mathutils import Matrix

    if not poles_cfg:
        return []

    m_white = mats.get("venetian_istrian_stone") or mats["trim_cream"]
    m_red = mats.get("crimson_velvet") or mats["awning_burg"]
    m_gold = mats.get("brass") or mats.get("verdigris_bronze")
    m_base = mats.get("gondola_mahogany") or mats["wood_dark"]

    bm = bmesh.new()
    used_mats = [m_base, m_white, m_red, m_gold]

    for idx, p in enumerate(poles_cfg):
        px, py = float(p["location"][0]), float(p["location"][1])
        wz = float(p.get("water_z", 0.0))
        top_z = float(p.get("top_z", 7.8))
        rad = float(p.get("radius", 0.34))
        tilt_x = math.radians(float(p.get("tilt_x", 1.2 if idx % 2 == 0 else -1.0)))
        tilt_y = math.radians(float(p.get("tilt_y", -0.8 if idx % 3 == 0 else 1.1)))
        xf = Matrix.Translation((px, py, wz)) @ Matrix.Rotation(tilt_x, 4, "X") @ Matrix.Rotation(tilt_y, 4, "Y")

        # Wet timber lower shaft below/near waterline (`-3.2 .. +0.65`)
        segs = 12
        n_bands = 14
        z_s0 = 0.60
        z_s1 = top_z - 0.55

        def _add_ring_tube(z0_l: float, z1_l: float, r0_l: float, r1_l: float, mat_idx: int, phase_twist: float = 0.0):
            ring0 = []
            ring1 = []
            for s in range(segs):
                a0 = 2.0 * math.pi * (s / segs) + phase_twist
                a1 = 2.0 * math.pi * (s / segs) + phase_twist + 0.35
                ring0.append(bm.verts.new(xf @ Matrix.Translation((math.cos(a0) * r0_l, math.sin(a0) * r0_l, z0_l)).to_translation()))
                ring1.append(bm.verts.new(xf @ Matrix.Translation((math.cos(a1) * r1_l, math.sin(a1) * r1_l, z1_l)).to_translation()))
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    f = bm.faces.new((ring0[s], ring0[sn], ring1[sn], ring1[s]))
                    f.material_index = mat_idx
                    f.smooth = True
                except ValueError:
                    pass

        _add_ring_tube(-3.2, z_s0, rad * 1.06, rad * 1.02, 0)
        # Iconic helical Venetian candy-stripe bands (`crimson` & `ivory white`)
        dz = (z_s1 - z_s0) / n_bands
        for bi in range(n_bands):
            zb0 = z_s0 + bi * dz
            zb1 = zb0 + dz
            r_b0 = rad * (1.02 - 0.10 * (bi / n_bands))
            r_b1 = rad * (1.02 - 0.10 * ((bi + 1) / n_bands))
            ring0 = []
            ring1 = []
            for s in range(segs):
                a = 2.0 * math.pi * (s / segs)
                ring0.append(bm.verts.new(xf @ Matrix.Translation((math.cos(a) * r_b0, math.sin(a) * r_b0, zb0)).to_translation()))
                ring1.append(bm.verts.new(xf @ Matrix.Translation((math.cos(a) * r_b1, math.sin(a) * r_b1, zb1)).to_translation()))
            for s in range(segs):
                sn = (s + 1) % segs
                # Diagonal helical stripe phase
                stripe_idx = ((s + bi) // 2) % 2
                mi = 2 if stripe_idx == 0 else 1
                try:
                    f = bm.faces.new((ring0[s], ring0[sn], ring1[sn], ring1[s]))
                    f.material_index = mi
                    f.smooth = True
                except ValueError:
                    pass

        # Turned gilded finial knob crowning the pole!
        fin_prof = [
            (rad * 0.96, z_s1),
            (rad * 1.16, z_s1 + 0.12),
            (rad * 0.72, z_s1 + 0.24),
            (rad * 1.18, z_s1 + 0.56),
            (rad * 0.92, z_s1 + 0.84),
            (rad * 0.20, z_s1 + 0.98),
        ]
        prev_r = None
        for rf, zf in fin_prof:
            cur_r = [
                bm.verts.new(xf @ Matrix.Translation((math.cos(2.0 * math.pi * s / segs) * rf, math.sin(2.0 * math.pi * s / segs) * rf, zf)).to_translation())
                for s in range(segs)
            ]
            if prev_r is not None:
                for s in range(segs):
                    sn = (s + 1) % segs
                    try:
                        f = bm.faces.new((prev_r[s], prev_r[sn], cur_r[sn], cur_r[s]))
                        f.material_index = 3
                        f.smooth = True
                    except ValueError:
                        pass
            prev_r = cur_r

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    arch_molded._assign_box_uvs(bm)
    me = bpy.data.meshes.new("Venetian_MooringPoles")
    bm.to_mesh(me)
    bm.free()
    for m in used_mats:
        me.materials.append(m)
    ob = bpy.data.objects.new("Venetian_MooringPoles", me)
    collection.objects.link(ob)
    return [ob]


def _build_venetian_quay_lamps(lamps_cfg: list[dict[str, Any]], mats: dict[str, Any], col_arch, col_lights):
    """Build ornate classic cast-iron Venetian globe streetlamps along the piazza & canal quays."""
    if not lamps_cfg:
        return []

    m_stone = mats.get("venetian_istrian_stone") or mats["curb"]
    m_iron = mats["iron"]
    m_glass = mats.get("venetian_lantern_glass") or mats["bulb"]

    g_plinth = arch_molded._BMGroup("Venetian_QuayLampPlinths", m_stone)
    g_iron = arch_molded._BMGroup("Venetian_QuayLampIron", m_iron)
    g_glass = arch_molded._BMGroup("Venetian_QuayLampGlass", m_glass)
    lights = []

    for idx, lp in enumerate(lamps_cfg):
        lx, ly, lz = float(lp["location"][0]), float(lp["location"][1]), float(lp["location"][2])
        h = float(lp.get("height", 11.4))
        # Carved octagonal Istrian stone plinth + fluted cast-iron column
        g_plinth.cyl_z(lx, ly, lz - 0.04, lz + 1.05, 0.56, segs=8)
        g_plinth.cyl_z(lx, ly, lz + 1.02, lz + 1.24, 0.44, segs=8)
        g_iron.lathe_z(
            lx,
            ly,
            [
                (0.38, lz + 1.22),
                (0.24, lz + 2.0),
                (0.16, lz + 3.2),
                (0.11, lz + h - 2.6),
                (0.20, lz + h - 2.2),
                (0.14, lz + h - 1.9),
            ],
            segs=10,
        )
        # Ornate globe lantern head via arch_molded helper (or inline fallback)
        if hasattr(arch_molded, "_add_venetian_globe_lantern"):
            gx, gy, gz = arch_molded._add_venetian_globe_lantern(g_iron, g_glass, lx, ly, lz + h - 2.0, scale=1.08, hanging=False)
        else:
            gx, gy, gz = lx, ly, lz + h - 0.8
            g_glass.cyl_z(lx, ly, gz - 0.55, gz + 0.55, 0.44, segs=12)

        if lp.get("emit_light", True):
            lights.append(
                _add_point_light(
                    f"Venetian_QuayLampLt_{idx}",
                    (gx, gy, gz - 0.15),
                    energy=float(lp.get("energy", 340.0)),
                    color=(1.0, 0.74, 0.36),
                    radius=0.55,
                    collection=col_lights,
                )
            )

    created = []
    for grp in (g_plinth, g_iron, g_glass):
        ob = grp.finalize(col_arch)
        if ob is not None:
            created.append(ob)
    created.extend(lights)
    return created


def _build_procedural_prop(p_cfg: dict[str, Any], mats: dict[str, Any], collection):
    """Build crisp procedural interior/cafe storytelling props (`proc:*`) with local bottom at Z=0.

    Supported asset kinds:
      - `proc:cafe_mug`        -- glazed ceramic coffee mug with turned foot, espresso fill & curved handle
      - `proc:coffee_canister` -- matte enamel artisan coffee tin with stepped brass lid & knob
      - `proc:book_stack`      -- staggered stack of 3 beveled hardcover books with recessed cream pages
      - `proc:glass_carafe`    -- slender pour-over glass carafe with brass neck collar & espresso base
      - `proc:wood_shelving`   -- warm espresso-oak 5-tier open cafe display bookcase (`v4_support_role="shelf"`)
    """
    import bmesh
    import bpy
    from mathutils import Matrix

    asset_id = str(p_cfg.get("asset") or "")
    kind = asset_id.split(":", 1)[1].strip().lower() if ":" in asset_id else asset_id.strip().lower()
    name = str(p_cfg.get("name") or f"Proc_{kind}")
    loc = tuple(float(v) for v in p_cfg.get("location", (0.0, 0.0, 0.0)))
    yaw_deg = float(p_cfg.get("yaw", 0.0))
    tone = str(p_cfg.get("tone") or "cream").strip().lower()

    tone_mat_map = {
        "cream": mats["trim_cream"],
        "forest": mats["awning"],
        "burgundy": mats["awning_burg"],
        "espresso": mats["wood_dark"],
        "brass": mats["brass"],
        "iron": mats["iron"],
        "plaster": mats["interior"],
    }
    primary_mat = tone_mat_map.get(tone, mats["trim_cream"])

    bm = bmesh.new()
    used_mats: list[Any] = []

    def _mat_idx(m) -> int:
        if m not in used_mats:
            used_mats.append(m)
        return used_mats.index(m)

    def _add_box(x0, x1, y0, y1, z0, z1, mat, bevel=0.0, rot_z=0.0):
        sx, sy, sz = abs(x1 - x0), abs(y1 - y0), abs(z1 - z0)
        if sx < 1e-4 or sy < 1e-4 or sz < 1e-4:
            return
        cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
        m = (
            Matrix.Translation((cx, cy, cz))
            @ Matrix.Rotation(math.radians(rot_z), 4, "Z")
            @ Matrix.Diagonal((sx, sy, sz, 1.0))
        )
        ret = bmesh.ops.create_cube(bm, size=1.0, matrix=m)
        verts = set(ret["verts"])
        if bevel > 0.002:
            edges = [e for e in bm.edges if e.verts[0] in verts and e.verts[1] in verts]
            bev = bmesh.ops.bevel(
                bm,
                geom=edges,
                offset=min(bevel, min(sx, sy, sz) * 0.22),
                segments=2,
                affect="EDGES",
                clamp_overlap=True,
            )
            verts |= set(bev.get("verts", []))
        mi = _mat_idx(mat)
        for f in {f for v in verts if v.is_valid for f in v.link_faces}:
            f.material_index = mi

    def _add_cyl(cx, cy, z0, z1, r1, r2, mat, segs=18):
        h = abs(z1 - z0)
        if h < 1e-4:
            return
        ret = bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=segs,
            radius1=r1,
            radius2=r2,
            depth=h,
            matrix=Matrix.Translation((cx, cy, 0.5 * (z0 + z1))),
        )
        mi = _mat_idx(mat)
        for f in {f for v in ret["verts"] if v.is_valid for f in v.link_faces}:
            f.material_index = mi
            f.smooth = True

    if kind == "cafe_mug":
        h = float(p_cfg.get("height", 0.42))
        r = h * 0.40
        _add_cyl(0.0, 0.0, 0.0, h * 0.10, r * 0.86, r * 0.94, primary_mat, segs=20)
        _add_cyl(0.0, 0.0, h * 0.08, h, r * 0.94, r * 1.02, primary_mat, segs=20)
        # Warm dark espresso coffee top inset
        _add_cyl(0.0, 0.0, h * 0.92, h * 1.005, r * 0.80, r * 0.80, mats["wood_dark"], segs=18)
        # Sculpted C-handle
        _add_box(r * 0.85, r * 1.50, -r * 0.14, r * 0.14, h * 0.68, h * 0.82, primary_mat, bevel=0.012)
        _add_box(r * 0.85, r * 1.50, -r * 0.14, r * 0.14, h * 0.22, h * 0.36, primary_mat, bevel=0.012)
        _add_box(r * 1.32, r * 1.54, -r * 0.14, r * 0.14, h * 0.22, h * 0.82, primary_mat, bevel=0.015)

    elif kind == "coffee_canister":
        h = float(p_cfg.get("height", 0.92))
        r = h * 0.32
        _add_cyl(0.0, 0.0, 0.0, h * 0.84, r, r * 1.01, primary_mat, segs=22)
        # Subtle brass accent band + stepped brass lid & knob
        _add_cyl(0.0, 0.0, h * 0.78, h * 0.86, r * 1.03, r * 1.03, mats["brass"], segs=22)
        _add_cyl(0.0, 0.0, h * 0.85, h * 0.93, r * 0.98, r * 0.92, mats["brass"], segs=22)
        _add_cyl(0.0, 0.0, h * 0.92, h, r * 0.22, r * 0.28, mats["brass"], segs=14)

    elif kind == "book_stack":
        h_total = float(p_cfg.get("height", 0.56))
        bw = float(p_cfg.get("width", 1.02))
        bd = float(p_cfg.get("depth", 0.74))
        books = [
            (bw, bd, h_total * 0.36, 0.0, mats["awning"]),
            (bw * 0.93, bd * 0.92, h_total * 0.34, 7.5, mats["awning_burg"]),
            (bw * 0.84, bd * 0.86, h_total * 0.30, -11.0, mats["wood_dark"]),
        ]
        z_cur = 0.0
        for w_i, d_i, h_i, rot_i, cover_m in books:
            # Cover slabs + spine
            _add_box(-w_i * 0.5, w_i * 0.5, -d_i * 0.5, d_i * 0.5, z_cur, z_cur + h_i * 0.16, cover_m, bevel=0.008, rot_z=rot_i)
            _add_box(-w_i * 0.5, w_i * 0.5, -d_i * 0.5, d_i * 0.5, z_cur + h_i * 0.84, z_cur + h_i, cover_m, bevel=0.008, rot_z=rot_i)
            _add_box(-w_i * 0.5, -w_i * 0.42, -d_i * 0.5, d_i * 0.5, z_cur, z_cur + h_i, cover_m, bevel=0.008, rot_z=rot_i)
            # Cream recessed page block
            _add_box(-w_i * 0.43, w_i * 0.46, -d_i * 0.46, d_i * 0.46, z_cur + h_i * 0.14, z_cur + h_i * 0.86, mats["trim_cream"], bevel=0.004, rot_z=rot_i)
            z_cur += h_i

    elif kind == "glass_carafe":
        h = float(p_cfg.get("height", 1.15))
        r = h * 0.24
        # Base dark espresso fill + tapered glass body + brass neck collar + flared lip
        _add_cyl(0.0, 0.0, 0.0, h * 0.36, r * 0.94, r * 1.0, mats["wood_dark"], segs=20)
        _add_cyl(0.0, 0.0, h * 0.34, h * 0.72, r * 1.0, r * 0.44, mats["glass"], segs=20)
        _add_cyl(0.0, 0.0, h * 0.66, h * 0.78, r * 0.48, r * 0.46, mats["brass"], segs=18)
        _add_cyl(0.0, 0.0, h * 0.77, h, r * 0.44, r * 0.56, mats["glass"], segs=20)

    elif kind == "wood_shelving":
        w = float(p_cfg.get("width", 3.6))
        d = float(p_cfg.get("depth", 1.16))
        h = float(p_cfg.get("height", 7.6))
        hw, hd = w * 0.5, d * 0.5
        t_side = 0.16
        t_plank = 0.14
        # Plinth base + crown top cap + side uprights + warm back panel
        _add_box(-hw, hw, -hd, hd, 0.0, 0.36, mats["wood_dark"], bevel=0.02)
        _add_box(-hw - 0.06, hw + 0.06, -hd - 0.06, hd + 0.02, h - 0.22, h, mats["wood_dark"], bevel=0.025)
        _add_box(-hw, -hw + t_side, -hd, hd, 0.34, h - 0.20, mats["wood_dark"], bevel=0.015)
        _add_box(hw - t_side, hw, -hd, hd, 0.34, h - 0.20, mats["wood_dark"], bevel=0.015)
        _add_box(-hw + t_side * 0.5, hw - t_side * 0.5, hd - 0.10, hd, 0.34, h - 0.20, mats["floor"], bevel=0.005)
        # 4 interior oak display shelves (top Zs: 1.80, 3.25, 4.70, 6.15 above base!)
        for sz in (1.80, 3.25, 4.70, 6.15):
            if sz < h - 0.4:
                _add_box(-hw + t_side, hw - t_side, -hd + 0.02, hd - 0.08, sz - t_plank, sz, mats["floor"], bevel=0.015)
                # Subtle brass shelf pin accents
                for sx in (-hw + t_side + 0.06, hw - t_side - 0.06):
                    _add_box(sx - 0.04, sx + 0.04, -hd + 0.18, -hd + 0.26, sz - t_plank - 0.06, sz - t_plank, mats["brass"])

    elif kind == "alley_conduit_pipes":
        # Continuous bolted industrial iron utility risers + T-manifold + brick wall clamps + AC conduits + valve wheel!
        # Local +Y is the brick wall mounting plane (y_wall = +0.34); local -Y projects into the alley.
        from mathutils import Vector

        y_wall = 0.34

        def _add_tube(pts: list[tuple[float, float, float]], r: float, mat, segs: int = 14):
            vecs = [Vector(p) for p in pts]
            if len(vecs) < 2:
                return
            rings = []
            for idx, p in enumerate(vecs):
                if idx == 0:
                    t = (vecs[1] - vecs[0]).normalized()
                elif idx == len(vecs) - 1:
                    t = (vecs[-1] - vecs[-2]).normalized()
                else:
                    t = (vecs[idx + 1] - vecs[idx - 1]).normalized()
                up = Vector((0.0, 0.0, 1.0)) if abs(t.z) < 0.92 else Vector((1.0, 0.0, 0.0))
                u = t.cross(up).normalized()
                v = t.cross(u).normalized()
                ring = [bm.verts.new(p + (u * math.cos(2.0 * math.pi * s / segs) + v * math.sin(2.0 * math.pi * s / segs)) * r) for s in range(segs)]
                rings.append(ring)
            mi = _mat_idx(mat)
            for r0, r1 in zip(rings[:-1], rings[1:]):
                for s in range(segs):
                    sn = (s + 1) % segs
                    try:
                        f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                        f.material_index = mi
                        f.smooth = True
                    except ValueError:
                        pass
            for cap in (list(reversed(rings[0])), rings[-1]):
                try:
                    f = bm.faces.new(cap)
                    f.material_index = mi
                except ValueError:
                    pass

        def _add_elbow_pts(p0, p_corner, p1, n_arc: int = 6):
            v0, vc, v1 = Vector(p0), Vector(p_corner), Vector(p1)
            out = []
            for k in range(n_arc + 1):
                t = k / n_arc
                p = ((1 - t) ** 2) * v0 + 2 * (1 - t) * t * vc + (t ** 2) * v1
                out.append((p.x, p.y, p.z))
            return out

        def _add_flange_z(cx, cy, cz, r_flange, h_flange=0.14):
            _add_cyl(cx, cy, cz - h_flange * 0.5, cz + h_flange * 0.5, r_flange, r_flange, mats["iron"], segs=18)
            for bi in range(6):
                a = 2.0 * math.pi * (bi / 6.0)
                bx, by = cx + math.cos(a) * (r_flange * 0.80), cy + math.sin(a) * (r_flange * 0.80)
                _add_cyl(bx, by, cz - h_flange * 0.72, cz + h_flange * 0.72, 0.028, 0.028, mats["brass"], segs=6)

        def _add_wall_clamp(cx, cy, cz, r_pipe):
            # Collar hugging pipe + rear standoff neck + bolted square brick mounting plate flush at y_wall
            _add_cyl(cx, cy, cz - 0.08, cz + 0.08, r_pipe + 0.045, r_pipe + 0.045, mats["iron"], segs=16)
            _add_box(cx - 0.08, cx + 0.08, cy + r_pipe * 0.5, y_wall - 0.05, cz - 0.08, cz + 0.08, mats["iron"], bevel=0.01)
            pw = max(0.32, r_pipe * 1.8)
            _add_box(cx - pw, cx + pw, y_wall - 0.06, y_wall, cz - 0.16, cz + 0.16, mats["iron"], bevel=0.015)
            for sx in (-pw * 0.65, pw * 0.65):
                _add_box(cx + sx - 0.035, cx + sx + 0.035, y_wall - 0.095, y_wall - 0.04, cz - 0.035, cz + 0.035, mats["brass"])

        def _add_wall_escutcheon(cx, cz, r_esc):
            # Circular brick-mounted flange collar where a pipe elbows cleanly into the masonry
            pts_c = [(cx, y_wall - 0.07, cz), (cx, y_wall, cz)]
            _add_tube(pts_c, r_esc, mats["iron"], segs=18)

        # 1. Main 6-inch Vertical Cast-Iron Riser (x = +0.55, y = -0.10, z = 0.0 .. 12.6 -> elbows cleanly into brick wall)
        x1, y1, r1 = 0.55, -0.10, 0.24
        main_pts = [(x1, y1, 0.0), (x1, y1, 11.95)] + _add_elbow_pts((x1, y1, 11.95), (x1, y1, 12.55), (x1, y_wall, 12.55), n_arc=6)[1:]
        _add_tube(main_pts, r1, mats["iron"], segs=16)
        _add_flange_z(x1, y1, 0.10, r1 + 0.12, h_flange=0.20)
        for fz in (3.1, 6.8, 10.3):
            _add_flange_z(x1, y1, fz, r1 + 0.10, h_flange=0.14)
        for cz in (1.8, 5.1, 8.6, 11.5):
            _add_wall_clamp(x1, y1, cz, r1)
        _add_wall_escutcheon(x1, 12.55, r1 + 0.12)

        # 2. Secondary 4-inch Parallel Vertical Utility Pipe (x = -0.68, y = -0.04, z = 0.0 .. 11.7 -> elbows into brick wall)
        x2, y2, r2 = -0.68, -0.04, 0.17
        sec_pts = [(x2, y2, 0.0), (x2, y2, 11.15)] + _add_elbow_pts((x2, y2, 11.15), (x2, y2, 11.68), (x2, y_wall, 11.68), n_arc=6)[1:]
        _add_tube(sec_pts, r2, mats["iron"], segs=14)
        _add_flange_z(x2, y2, 0.09, r2 + 0.10, h_flange=0.18)
        for fz in (3.9, 8.2):
            _add_flange_z(x2, y2, fz, r2 + 0.08, h_flange=0.12)
        for cz in (2.2, 6.2, 9.8):
            _add_wall_clamp(x2, y2, cz, r2)
        _add_wall_escutcheon(x2, 11.68, r2 + 0.10)

        # 3. Connected Horizontal T-Manifold Cross-Pipe joining Main Riser (x1) <-> Secondary Pipe (x2) at z = 5.6
        z_t = 5.6
        _add_tube([(x2, y2, z_t), (x1, y1, z_t)], 0.15, mats["iron"], segs=12)
        # Molded T-junction collars at both pipe intersections
        _add_cyl(x1, y1, z_t - 0.24, z_t + 0.24, r1 + 0.06, r1 + 0.06, mats["iron"], segs=16)
        _add_cyl(x2, y2, z_t - 0.22, z_t + 0.22, r2 + 0.055, r2 + 0.055, mats["iron"], segs=14)

        # 4. Industrial Shutoff Gate-Valve Handwheel mounted cleanly onto Main Riser at z = 4.15
        z_v = 4.15
        y_wheel = y1 - r1 - 0.42
        _add_cyl(x1, y1, z_v - 0.18, z_v + 0.18, r1 + 0.065, r1 + 0.065, mats["iron"], segs=16)
        _add_tube([(x1, y1 - r1 + 0.04, z_v), (x1, y_wheel - 0.04, z_v)], 0.055, mats["brass"], segs=10)
        # Circular burgundy/crimson cast-iron valve rim + 4 spokes
        r_wh = 0.44
        n_wh = 18
        rim_pts = [(x1 + math.cos(2.0 * math.pi * k / n_wh) * r_wh, y_wheel, z_v + math.sin(2.0 * math.pi * k / n_wh) * r_wh) for k in range(n_wh + 1)]
        _add_tube(rim_pts, 0.042, mats["awning_burg"], segs=8)
        for sp in range(4):
            a = sp * (math.pi * 0.5)
            _add_tube(
                [(x1, y_wheel, z_v), (x1 + math.cos(a) * r_wh, y_wheel, z_v + math.sin(a) * r_wh)],
                0.032,
                mats["awning_burg"],
                segs=8,
            )

        # 5. Slender Continuous AC Condensate / Refrigerant Conduits connecting smoothly behind AC_Unit_1 & AC_Unit_2!
        r_c = 0.072
        y_c = y_wall - 0.15
        # South conduit (local +X -> World -Y toward Alley_AC_Unit_1 at Y=-2.5 / local x=+4.0, Z=9.64 / local z=9.2)
        c1_pts = (
            [(1.32, y_c, 0.0), (1.32, y_c, 9.05)]
            + _add_elbow_pts((1.32, y_c, 9.05), (1.32, y_c, 9.48), (1.78, y_c, 9.48), n_arc=5)[1:]
            + [(2.75, y_c, 9.48)]
            + _add_elbow_pts((2.75, y_c, 9.48), (3.12, y_c, 9.48), (3.12, y_wall, 9.48), n_arc=4)[1:]
        )
        _add_tube(c1_pts, r_c, mats["iron"], segs=10)
        for cz in (1.6, 4.4, 7.2):
            _add_wall_clamp(1.32, y_c, cz, r_c)
        _add_wall_escutcheon(3.12, 9.48, r_c + 0.07)

        # North conduit (local -X -> World +Y toward Alley_AC_Unit_2 at Y=+4.5 / local x=-3.0, Z=9.64 / local z=9.2)
        c2_pts = (
            [(-1.38, y_c, 0.0), (-1.38, y_c, 9.05)]
            + _add_elbow_pts((-1.38, y_c, 9.05), (-1.38, y_c, 9.48), (-1.82, y_c, 9.48), n_arc=5)[1:]
            + [(-2.35, y_c, 9.48)]
            + _add_elbow_pts((-2.35, y_c, 9.48), (-2.68, y_c, 9.48), (-2.68, y_wall, 9.48), n_arc=4)[1:]
        )
        _add_tube(c2_pts, r_c, mats["iron"], segs=10)
        for cz in (1.6, 4.4, 7.2):
            _add_wall_clamp(-1.38, y_c, cz, r_c)
        _add_wall_escutcheon(-2.68, 9.48, r_c + 0.07)

    elif kind == "ramen_bowl":
        # Traditional black-and-vermilion lacquered Japanese ramen bowl with warm broth & cypress chopsticks!
        h = float(p_cfg.get("height", 0.42))
        r_top = h * 1.15
        r_foot = r_top * 0.52
        m_lacq = mats["awning_burg"] if tone == "burgundy" else mats["iron"]
        _add_cyl(0.0, 0.0, 0.0, h * 0.16, r_foot, r_foot * 1.05, m_lacq, segs=22)
        _add_cyl(0.0, 0.0, h * 0.14, h * 0.62, r_foot * 1.04, r_top * 0.88, m_lacq, segs=22)
        _add_cyl(0.0, 0.0, h * 0.60, h, r_top * 0.88, r_top, m_lacq, segs=22)
        # Warm golden tonkotsu broth surface + cream narutomaki / green garnish accents
        _add_cyl(0.0, 0.0, h * 0.84, h * 0.90, r_top * 0.86, r_top * 0.86, mats.get("cedar_slats") or mats["floor"], segs=20)
        _add_cyl(-r_top * 0.25, r_top * 0.15, h * 0.88, h * 0.94, r_top * 0.18, r_top * 0.18, mats["trim_cream"], segs=14)
        _add_cyl(r_top * 0.20, -r_top * 0.18, h * 0.88, h * 0.93, r_top * 0.20, r_top * 0.20, mats["awning"], segs=12)
        # Pair of tapered cypress chopsticks resting cleanly across the bowl rim
        m_chop = mats.get("cedar_slats") or mats["trim_cream"]
        _add_box(-r_top * 1.25, r_top * 1.30, r_top * 0.36, r_top * 0.43, h, h + 0.05, m_chop, bevel=0.008, rot_z=6.0)
        _add_box(-r_top * 1.25, r_top * 1.30, r_top * 0.48, r_top * 0.55, h, h + 0.05, m_chop, bevel=0.008, rot_z=9.0)

    elif kind == "sake_set":
        # Ceramic tokkuri carafe + 2 tiny ochoko sake cups on a dark-cedar serving tray!
        h = float(p_cfg.get("height", 0.78))
        m_tray = mats.get("dark_cedar") or mats["wood_dark"]
        m_cer = primary_mat
        _add_box(-0.52, 0.52, -0.34, 0.34, 0.0, 0.06, m_tray, bevel=0.012)
        # Tokkuri bottle
        _add_cyl(-0.18, 0.0, 0.06, h * 0.56, 0.15, 0.21, m_cer, segs=18)
        _add_cyl(-0.18, 0.0, h * 0.54, h * 0.84, 0.21, 0.08, m_cer, segs=18)
        _add_cyl(-0.18, 0.0, h * 0.82, h, 0.08, 0.11, m_cer, segs=18)
        # Two tiny ochoko cups
        for cx_c, cy_c in ((0.22, -0.11), (0.24, 0.13)):
            _add_cyl(cx_c, cy_c, 0.06, 0.26, 0.075, 0.105, m_cer, segs=16)

    elif kind == "venetian_menu_easel":
        # Dark walnut & brass A-frame Venetian cafe menu chalkboard displaying `chalkboard_san_lorenzo.png`!
        h = float(p_cfg.get("height", 3.6))
        w = h * 0.56
        m_fr = mats.get("gondola_mahogany") or mats["wood_dark"]
        m_br = mats["brass"]
        m_slate = mats.get("chalkboard_san_lorenzo") or mats.get("chalk_mat") or mats["iron"]
        tilt = math.radians(11.0)
        # Front & back angled A-frame stiles
        for side_s in (-1.0, 1.0):
            # Front leg (sloping back from y=-0.42 at z=0 to y=-0.04 at z=h)
            _add_box(side_s * (w * 0.46) - 0.07, side_s * (w * 0.46) + 0.07, -0.44, -0.30, 0.0, h * 0.96, m_fr, bevel=0.01)
            # Rear leg angled back
            _add_box(side_s * (w * 0.46) - 0.07, side_s * (w * 0.46) + 0.07, 0.26, 0.40, 0.0, h * 0.94, m_fr, bevel=0.01)
            # Brass side stay bar
            _add_box(side_s * (w * 0.46) - 0.02, side_s * (w * 0.46) + 0.02, -0.34, 0.30, h * 0.34, h * 0.39, m_br)
        # Top cap rail & bottom slate rail
        _add_box(-w * 0.52, w * 0.52, -0.45, 0.41, h * 0.92, h, m_fr, bevel=0.015)
        _add_box(-w * 0.50, w * 0.50, -0.46, -0.26, h * 0.18, h * 0.26, m_fr, bevel=0.012)
        # Recessed wooden backing board
        _add_box(-w * 0.46, w * 0.46, -0.40, -0.28, h * 0.24, h * 0.93, m_fr, bevel=0.008)
        # Finish mesh with dedicated textured UV quad facing -Y for crisp readable Italian menu!
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        arch_molded._assign_box_uvs(bm)
        # Add clean UV-mapped front slate face at y = -0.415
        uv_layer = bm.loops.layers.uv.verify()
        mi_sl = _mat_idx(m_slate)
        v0 = bm.verts.new((-w * 0.41, -0.415, h * 0.27))
        v1 = bm.verts.new((w * 0.41, -0.415, h * 0.27))
        v2 = bm.verts.new((w * 0.41, -0.415, h * 0.90))
        v3 = bm.verts.new((-w * 0.41, -0.415, h * 0.90))
        f_sl = bm.faces.new((v0, v1, v2, v3))
        f_sl.material_index = mi_sl
        for lp, uv_c in zip(f_sl.loops, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
            lp[uv_layer].uv = uv_c
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        me.update()
        for m in used_mats:
            me.materials.append(m)
        ob = bpy.data.objects.new(name, me)
        ob.location = loc
        ob.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
        collection.objects.link(ob)
        return ob

    elif kind == "spritz_glass":
        # Venetian Aperol Spritz stemmed wine glass with translucent ruby-orange Aperol liquid (zero emission)!
        h = float(p_cfg.get("height", 0.62))
        m_gl = mats["glass"]
        m_spritz = bpy.data.materials.get("v4_aperol_spritz_liquid")
        if m_spritz is None:
            m_spritz = bpy.data.materials.new("v4_aperol_spritz_liquid")
            m_spritz.use_nodes = True
            bsdf = m_spritz.node_tree.nodes.get("Principled BSDF")
            if bsdf is not None:
                bsdf.inputs["Base Color"].default_value = (0.95, 0.26, 0.04, 1.0)
                bsdf.inputs["Roughness"].default_value = 0.04
                if "IOR" in bsdf.inputs:
                    bsdf.inputs["IOR"].default_value = 1.34
                if "Transmission Weight" in bsdf.inputs:
                    bsdf.inputs["Transmission Weight"].default_value = 0.65
                if "Coat Weight" in bsdf.inputs:
                    bsdf.inputs["Coat Weight"].default_value = 0.45
                if "Emission Strength" in bsdf.inputs:
                    bsdf.inputs["Emission Strength"].default_value = 0.0
        _add_cyl(0.0, 0.0, 0.0, 0.025, 0.14, 0.13, m_gl, segs=18)
        _add_cyl(0.0, 0.0, 0.02, h * 0.44, 0.022, 0.020, m_gl, segs=12)
        _add_cyl(0.0, 0.0, h * 0.42, h * 0.68, 0.04, 0.16, m_gl, segs=18)
        _add_cyl(0.0, 0.0, h * 0.68, h, 0.16, 0.135, m_gl, segs=18)
        _add_cyl(0.0, 0.0, h * 0.48, h * 0.84, 0.06, 0.138, m_spritz, segs=16)

    elif kind == "espresso_cup":
        # Italian white porcelain espresso demitasse cup on fluted saucer with brass demitasse spoon!
        h = float(p_cfg.get("height", 0.34))
        m_porc = mats["trim_cream"]
        _add_cyl(0.0, 0.0, 0.0, 0.04, 0.18, 0.24, m_porc, segs=20)
        _add_cyl(0.0, 0.0, 0.035, h * 0.35, 0.085, 0.115, m_porc, segs=18)
        _add_cyl(0.0, 0.0, h * 0.35, h, 0.115, 0.145, m_porc, segs=18)
        _add_cyl(0.0, 0.0, h * 0.82, h * 0.88, 0.125, 0.125, mats["wood_dark"], segs=16)
        _add_box(0.12, 0.22, -0.025, 0.025, h * 0.34, h * 0.82, m_porc, bevel=0.01)
        _add_box(-0.20, 0.22, 0.14, 0.18, 0.038, 0.055, mats["brass"], bevel=0.005, rot_z=18.0)

    else:
        return None

    if len(bm.faces) == 0:
        bm.free()
        return None
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    arch_molded._assign_box_uvs(bm)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    for m in used_mats:
        me.materials.append(m)
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    ob.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    if kind == "wood_shelving":
        ob["v4_support_role"] = "shelf"
    collection.objects.link(ob)
    return ob


def _build_distant_skyline_ring(mats: dict[str, Any], collection):
    """Ring 3: Layered distant mid-rise & high-rise city skyline buildings closing off EVERY street sightline
    so no camera angle ever sees an empty grey horizon void!"""
    g_far_a = arch_molded._BMGroup("Skyline_BrickRing", mats["brick_aged"])
    g_far_b = arch_molded._BMGroup("Skyline_StoneRing", mats["limestone"])
    g_far_c = arch_molded._BMGroup("Skyline_RoofCap", mats["cornice"])
    g_win = arch_molded._BMGroup("Skyline_WarmWindows", mats["bulb"])

    skyline_blocks = [
        # Behind opposing south block (Y = -105 .. -155)
        (-85, -118, 34, 24, 58, 0),
        (-46, -128, 30, 26, 76, 1),
        (-8, -116, 36, 22, 64, 0),
        (32, -134, 34, 28, 92, 1),
        (74, -120, 32, 24, 68, 0),
        (114, -110, 38, 26, 54, 1),
        # Far West & East Avenue Closing Blocks (visible down the long street corridor!)
        (-102, -31, 24, 52, 48, 1),
        (-124, -12, 26, 44, 66, 0),
        (106, -31, 24, 52, 52, 0),
        (128, -10, 28, 46, 74, 1),
        # Behind the alley looking North (+Y = +96 .. +135, clear behind courtyard townhouse!)
        (22, 108, 42, 24, 62, 0),
        (-24, 114, 38, 26, 72, 1),
        (68, 112, 38, 24, 68, 1),
    ]
    for idx, (bx, by, bw, bd, bh, kind) in enumerate(skyline_blocks):
        target = g_far_a if kind == 0 else g_far_b
        target.box(bx - bw * 0.5, bx + bw * 0.5, by - bd * 0.5, by + bd * 0.5, 0.0, bh)
        g_far_c.box(bx - bw * 0.5 - 0.5, bx + bw * 0.5 + 0.5, by - bd * 0.5 - 0.5, by + bd * 0.5 + 0.5, bh - 0.8, bh + 0.6)
        # Scattered warm glowing apartment windows on distant towers
        for fl in range(2, int(bh // 11)):
            wz = fl * 11.0 + 3.0
            for wi in range(-2, 3):
                if (idx * 7 + fl * 5 + wi * 3) % 4 == 0:
                    wx = bx + wi * (bw * 0.17)
                    g_win.box(wx - 1.2, wx + 1.2, by - bd * 0.5 - 0.15, by + bd * 0.5 + 0.15, wz, wz + 4.2)

    for grp in (g_far_a, g_far_b, g_far_c, g_win):
        grp.finalize(collection)


def _add_point_light(name: str, loc: tuple[float, float, float], energy: float, color=(1.0, 0.78, 0.48), radius: float = 0.55, collection=None):
    import bpy

    ld = bpy.data.lights.new(name, type="POINT")
    ld.energy = float(energy)
    ld.color = color
    ld.shadow_soft_size = float(radius)
    lo = bpy.data.objects.new(name, ld)
    lo.location = loc
    # Prevent soft point-light spheres from creating fake white reflection orbs in storefront glass!
    if hasattr(lo, "visible_glossy"):
        lo.visible_glossy = False
    (collection or bpy.context.scene.collection).objects.link(lo)
    return lo


def _add_spot_light(name: str, loc, target, energy: float, color=(1.0, 0.80, 0.50), spot_deg: float = 65.0, blend: float = 0.55, collection=None):
    import bpy
    from mathutils import Vector

    ld = bpy.data.lights.new(name, type="SPOT")
    ld.energy = float(energy)
    ld.color = color
    ld.spot_size = math.radians(spot_deg)
    ld.spot_blend = blend
    ld.shadow_soft_size = 0.35
    lo = bpy.data.objects.new(name, ld)
    lo.location = loc
    if hasattr(lo, "visible_glossy"):
        lo.visible_glossy = False
    d = Vector(target) - Vector(loc)
    lo.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    (collection or bpy.context.scene.collection).objects.link(lo)
    return lo


def _build_volumetric_light_shafts(light_shafts: list[dict[str, Any]], col_lights) -> list[Any]:
    """Build bounded Cycles volumetric god-ray frustums (`v4_light_shaft=True`) + paired sunbeam spots.

    Uses soft Object-space radial + longitudinal density feathering inside `ShaderNodeVolumeScatter`
    (`anisotropy ~0.68`, `density ~0.018..0.035`) with `visible_shadow = False` so dramatic colored
    stained-glass sunbeams slice through interiors onto hero centerpieces with zero hard box edges
    and zero shadow occlusion!
    """
    import bmesh
    import bpy
    from mathutils import Vector

    created: list[Any] = []
    for idx, ls in enumerate(light_shafts or []):
        sname = str(ls.get("name") or f"LightShaft_{idx:02d}")
        p0 = Vector(tuple(ls.get("origin") or ls.get("location") or (0.0, 0.0, 12.0)))
        if ls.get("target") is not None:
            p1 = Vector(tuple(ls["target"]))
        else:
            d_raw = Vector(tuple(ls.get("direction") or (0.0, 1.0, -0.5)))
            if d_raw.length < 1e-6:
                d_raw = Vector((0.0, 1.0, -0.5))
            p1 = p0 + d_raw.normalized() * float(ls.get("length", 22.0))
        vec = p1 - p0
        length = max(1.0, float(vec.length))
        r0 = max(0.35, float(ls.get("radius_start", ls.get("width", 3.6) * 0.5)))
        r1 = max(0.55, float(ls.get("radius_end", r0 * 1.65)))
        density = max(0.001, float(ls.get("density", 0.024)))
        aniso = float(ls.get("anisotropy", 0.68))
        tint = tuple(float(c) for c in (ls.get("color") or (1.0, 0.80, 0.44)))[:3]
        shape = str(ls.get("shape") or "cone").strip().lower()

        bm = bmesh.new()
        if shape == "box":
            w0 = float(ls.get("width", r0 * 2.0)) * 0.5
            h0 = float(ls.get("height", r0 * 2.0)) * 0.5
            w1 = float(ls.get("end_width", r1 * 2.0)) * 0.5
            h1 = float(ls.get("end_height", r1 * 2.0)) * 0.5
            ring0 = [
                bm.verts.new((-w0, -h0, 0.0)),
                bm.verts.new((w0, -h0, 0.0)),
                bm.verts.new((w0, h0, 0.0)),
                bm.verts.new((-w0, h0, 0.0)),
            ]
            ring1 = [
                bm.verts.new((-w1, -h1, length)),
                bm.verts.new((w1, -h1, length)),
                bm.verts.new((w1, h1, length)),
                bm.verts.new((-w1, h1, length)),
            ]
        else:
            segs = 24
            ring0 = [
                bm.verts.new((r0 * math.cos(2.0 * math.pi * k / segs), r0 * math.sin(2.0 * math.pi * k / segs), 0.0))
                for k in range(segs)
            ]
            ring1 = [
                bm.verts.new((r1 * math.cos(2.0 * math.pi * k / segs), r1 * math.sin(2.0 * math.pi * k / segs), length))
                for k in range(segs)
            ]
        n_r = len(ring0)
        for k in range(n_r):
            kn = (k + 1) % n_r
            bm.faces.new((ring0[k], ring0[kn], ring1[kn], ring1[k]))
        bm.faces.new(list(reversed(ring0)))
        bm.faces.new(ring1)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        me = bpy.data.meshes.new(sname)
        bm.to_mesh(me)
        bm.free()
        me.update()

        # Soft-feathered bounded Volume Scatter shader (radial + longitudinal fade -> zero hard prism walls!)
        vmat = bpy.data.materials.new(f"Mat_{sname}")
        vmat.use_nodes = True
        nt = vmat.node_tree
        nt.nodes.clear()
        vout = nt.nodes.new("ShaderNodeOutputMaterial")
        vs = nt.nodes.new("ShaderNodeVolumeScatter")
        vs.inputs["Color"].default_value = (*tint, 1.0)
        if "Anisotropy" in vs.inputs:
            vs.inputs["Anisotropy"].default_value = aniso

        tc = nt.nodes.new("ShaderNodeTexCoord")
        sep = nt.nodes.new("ShaderNodeSeparateXYZ")
        nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])

        # dx = (X - 0.5)*2, dy = (Y - 0.5)*2 -> r2 = dx^2 + dy^2 -> radial = clamp(1 - r2)^2
        sub_x = nt.nodes.new("ShaderNodeMath")
        sub_x.operation = "SUBTRACT"
        sub_x.inputs[1].default_value = 0.5
        mul_x = nt.nodes.new("ShaderNodeMath")
        mul_x.operation = "MULTIPLY"
        mul_x.inputs[1].default_value = 2.0
        sq_x = nt.nodes.new("ShaderNodeMath")
        sq_x.operation = "MULTIPLY"
        nt.links.new(sep.outputs["X"], sub_x.inputs[0])
        nt.links.new(sub_x.outputs["Value"], mul_x.inputs[0])
        nt.links.new(mul_x.outputs["Value"], sq_x.inputs[0])
        nt.links.new(mul_x.outputs["Value"], sq_x.inputs[1])

        sub_y = nt.nodes.new("ShaderNodeMath")
        sub_y.operation = "SUBTRACT"
        sub_y.inputs[1].default_value = 0.5
        mul_y = nt.nodes.new("ShaderNodeMath")
        mul_y.operation = "MULTIPLY"
        mul_y.inputs[1].default_value = 2.0
        sq_y = nt.nodes.new("ShaderNodeMath")
        sq_y.operation = "MULTIPLY"
        nt.links.new(sep.outputs["Y"], sub_y.inputs[0])
        nt.links.new(sub_y.outputs["Value"], mul_y.inputs[0])
        nt.links.new(mul_y.outputs["Value"], sq_y.inputs[0])
        nt.links.new(mul_y.outputs["Value"], sq_y.inputs[1])

        r2 = nt.nodes.new("ShaderNodeMath")
        r2.operation = "ADD"
        nt.links.new(sq_x.outputs["Value"], r2.inputs[0])
        nt.links.new(sq_y.outputs["Value"], r2.inputs[1])

        inv_r = nt.nodes.new("ShaderNodeMath")
        inv_r.operation = "SUBTRACT"
        inv_r.use_clamp = True
        inv_r.inputs[0].default_value = 1.0
        nt.links.new(r2.outputs["Value"], inv_r.inputs[1])

        rad_soft = nt.nodes.new("ShaderNodeMath")
        rad_soft.operation = "MULTIPLY"
        nt.links.new(inv_r.outputs["Value"], rad_soft.inputs[0])
        nt.links.new(inv_r.outputs["Value"], rad_soft.inputs[1])

        # Longitudinal soft fade: peak near source (z~0.15..0.65), tapering smoothly toward floor end (z->1)
        z_fade = nt.nodes.new("ShaderNodeMapRange")
        z_fade.clamp = True
        z_fade.inputs["From Min"].default_value = 0.0
        z_fade.inputs["From Max"].default_value = 1.0
        z_fade.inputs["To Min"].default_value = 1.0
        z_fade.inputs["To Max"].default_value = 0.18
        nt.links.new(sep.outputs["Z"], z_fade.inputs["Value"])

        comb = nt.nodes.new("ShaderNodeMath")
        comb.operation = "MULTIPLY"
        nt.links.new(rad_soft.outputs["Value"], comb.inputs[0])
        nt.links.new(z_fade.outputs["Result"], comb.inputs[1])

        dens_mul = nt.nodes.new("ShaderNodeMath")
        dens_mul.operation = "MULTIPLY"
        dens_mul.inputs[1].default_value = density
        nt.links.new(comb.outputs["Value"], dens_mul.inputs[0])
        nt.links.new(dens_mul.outputs["Value"], vs.inputs["Density"])
        nt.links.new(vs.outputs["Volume"], vout.inputs["Volume"])
        me.materials.append(vmat)

        ob = bpy.data.objects.new(sname, me)
        ob.location = p0
        ob.rotation_euler = vec.to_track_quat("Z", "Y").to_euler()
        if hasattr(ob, "visible_shadow"):
            ob.visible_shadow = False
        if hasattr(ob, "visible_diffuse"):
            ob.visible_diffuse = False
        if hasattr(ob, "visible_glossy"):
            ob.visible_glossy = False
        ob["v4_light_shaft"] = True
        col_lights.objects.link(ob)
        created.append(ob)

        if bool(ls.get("emit_spot", True)):
            backoff = float(ls.get("spot_backoff", 1.2))
            spot_loc = p0 - vec.normalized() * backoff
            spot_col = tuple(float(c) for c in (ls.get("spot_color") or tint))[:3]
            _add_spot_light(
                f"{sname}_BeamSpot",
                tuple(spot_loc),
                tuple(p1),
                energy=float(ls.get("spot_energy", 8500.0)),
                color=spot_col,
                spot_deg=float(ls.get("spot_deg", 36.0)),
                blend=float(ls.get("spot_blend", 0.55)),
                collection=col_lights,
            )

    return created


def build_and_render_scene(spec: dict[str, Any]) -> dict[str, Any]:
    """Build a complete World v4 Blender scene from `spec`, save `<Name>.blend`, and render all views."""
    import bpy
    from mathutils import Vector

    validate_scene_no_ai3d(spec)
    t0 = time.time()
    name = str(spec.get("name") or "WorldV4Scene")
    style_mode = str(spec.get("style_mode") or "cinema_blender")
    biome = str(spec.get("biome") or "urban_bistro")
    ground_mode = str(spec.get("ground_mode") or "urban_street")
    lighting_mood = str(spec.get("lighting_mood") or "golden_hour")
    out_dir = os.path.abspath(str(spec.get("out_dir") or os.path.join(REPO_ROOT, "build", "worlds_v4", name)))
    os.makedirs(out_dir, exist_ok=True)
    renders_dir = os.path.join(out_dir, f"renders_{style_mode}")
    os.makedirs(renders_dir, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    res = spec.get("resolution") or [1920, 1080]
    samples = int(spec.get("samples", 96))
    _configure_cycles_optix(scene, samples=samples, res_x=res[0], res_y=res[1], style_mode=style_mode)
    _setup_hdri_and_atmosphere(scene, spec.get("atmosphere") or {}, style_mode=style_mode, lighting_mood=lighting_mood)
    _setup_compositor(scene, style_mode=style_mode)

    # Create organized scene collections (cleanly mapped to Roblox export groups!)
    col_arch = bpy.data.collections.new("Architecture")
    col_street = bpy.data.collections.new("Street_And_Alley")
    col_foliage = bpy.data.collections.new("Botanical_Foliage")
    col_props = bpy.data.collections.new("Hero_Props_And_Clutter")
    col_lights = bpy.data.collections.new("Practical_Lights")
    for c in (col_arch, col_street, col_foliage, col_props, col_lights):
        scene.collection.children.link(c)

    # Generate crisp graphic storytelling textures (signboard, chalkboard, wall art, leaf sprig, biome signage!)
    gfx_dir = os.path.join(out_dir, "graphics")
    gfx_paths = None
    try:
        import importlib.util
        import inspect

        gfx_sig = inspect.signature(env_materials.generate_graphic_textures).parameters
        gfx_kw: dict[str, Any] = {}
        if "biome" in gfx_sig:
            gfx_kw["biome"] = biome
        if "sign_title" in gfx_sig and spec.get("sign_title"):
            gfx_kw["sign_title"] = str(spec["sign_title"])
        if "sign_subtitle" in gfx_sig and spec.get("sign_subtitle"):
            gfx_kw["sign_subtitle"] = str(spec["sign_subtitle"])
        if importlib.util.find_spec("PIL") is not None and "force" in gfx_sig:
            gfx_kw["force"] = True
        gfx_paths = env_materials.generate_graphic_textures(gfx_dir, **gfx_kw)
    except Exception:
        gfx_paths = None
    if gfx_paths is None:
        gfx_paths = env_materials.generate_graphic_textures(gfx_dir)

    # Build multi-layer v4 architectural & street PBR materials
    mats = {
        "exterior": env_materials.build_v4_material("v4_brick_heritage", "brick_heritage", style_mode=style_mode),
        "brick_aged": env_materials.build_v4_material("v4_brick_aged", "brick_aged_brown", style_mode=style_mode),
        "limestone": env_materials.build_v4_material("v4_limestone", "limestone_facade", style_mode=style_mode),
        "plinth": env_materials.build_v4_material("v4_granite_plinth", "granite_curb", style_mode=style_mode),
        "curb": env_materials.build_v4_material("v4_granite_curb", "granite_curb", style_mode=style_mode),
        "cornice": env_materials.build_v4_material("v4_stone_cornice", "stone_cornice", style_mode=style_mode),
        "iron": env_materials.build_v4_material("v4_iron", "iron_architectural", style_mode=style_mode),
        "brass": env_materials.build_v4_material("v4_brass", "brass_hardware", style_mode=style_mode),
        "interior": env_materials.build_v4_material("v4_plaster_warm", "plaster_cafe_warm", style_mode=style_mode),
        "plaster_sage": env_materials.build_v4_material("v4_plaster_sage", "plaster_sage", style_mode=style_mode),
        "trim_cream": env_materials.build_v4_material("v4_trim_cream", "wood_trim_cream", style_mode=style_mode),
        "wood_dark": env_materials.build_v4_material("v4_wood_espresso", "wood_trim_espresso", style_mode=style_mode),
        "floor": env_materials.build_v4_material("v4_hardwood_oak", "hardwood_oak", style_mode=style_mode),
        "roof": env_materials.build_v4_material("v4_slate_roof", "slate_roof_tiles", style_mode=style_mode),
        "awning": env_materials.build_v4_material("v4_awning_forest", "awning_forest_canvas", style_mode=style_mode),
        "awning_burg": env_materials.build_v4_material("v4_awning_burg", "awning_burgundy_canvas", style_mode=style_mode),
        "asphalt": env_materials.build_v4_material("v4_asphalt_wet", "asphalt_wet", style_mode=style_mode),
        "sidewalk": env_materials.build_v4_material("v4_sidewalk_paver", "sidewalk_paver", style_mode=style_mode),
        "alley_brick": env_materials.build_v4_material("v4_alley_brick", "alley_brick_paver", style_mode=style_mode),
        "glass": env_materials.build_glass_material("v4_arch_glass"),
        "bulb": env_materials.build_emissive_filament_material("v4_edison_warm", (1.0, 0.72, 0.34), strength=16.0),
    }

    # Register multi-biome PBR roles & coastal/twilight/venetian shaders when available in env_materials
    v4_roles = getattr(env_materials, "V4_TEXTURE_ROLES", {})
    for m_key, m_name, m_role in (
        ("travertine", "v4_travertine_stone", "travertine_stone"),
        ("coastal_sand", "v4_coastal_sand", "coastal_sand"),
        ("cedar_slats", "v4_cedar_slats", "cedar_slats"),
        ("dark_cedar", "v4_dark_cedar_yakisugi", "dark_cedar_yakisugi"),
        ("roof_tile", "v4_roof_tile_slate", "roof_tile_slate"),
        ("wet_alley_cobble", "v4_wet_alley_cobble", "wet_alley_cobble"),
        ("bronze", "v4_bronze_arch", "bronze_arch"),
        ("shoji", "v4_shoji_screen_warm", "shoji_screen_warm"),
        ("istrian", "v4_venetian_istrian_stone", "venetian_istrian_stone"),
        ("terracotta", "v4_venetian_terracotta_plaster", "venetian_terracotta_plaster"),
        ("ochre", "v4_venetian_ochre_plaster", "venetian_ochre_plaster"),
        ("cream", "v4_venetian_cream_plaster", "venetian_cream_plaster"),
        ("marble_floor", "v4_carrara_marble_check", "carrara_marble_check"),
        ("piazza_pavers", "v4_venetian_piazza_pavers", "venetian_piazza_pavers"),
        ("verdigris_bronze", "v4_verdigris_bronze", "verdigris_bronze"),
        ("gondola_mahogany", "v4_gondola_mahogany", "gondola_mahogany"),
        ("crimson_velvet", "v4_crimson_velvet", "crimson_velvet"),
        ("terracotta_roof", "v4_terracotta_roof_tile", "terracotta_roof_tile"),
        ("lantern_glass", "v4_venetian_lantern_glass", "venetian_lantern_glass"),
        ("venetian_window_warm", "v4_venetian_window_warm", "venetian_window_warm"),
        ("obsidian_basalt_terrain", "v4_obsidian_basalt_terrain", "obsidian_basalt_terrain"),
        ("magma_fissure_glow", "v4_magma_fissure", "magma_fissure_glow"),
        ("titanium_hull_dark", "v4_titanium_hull_dark", "titanium_hull_dark"),
        ("titanium_trim_light", "v4_titanium_trim_light", "titanium_trim_light"),
        ("grated_steel_catwalk", "v4_grated_steel_catwalk", "grated_steel_catwalk"),
        ("cantina_warm_oak", "v4_cantina_warm_oak", "cantina_warm_oak"),
        ("biolum_crystal_cyan", "v4_biolum_crystal_cyan", "biolum_crystal_cyan"),
        ("biolum_crystal_amethyst", "v4_biolum_crystal_amethyst", "biolum_crystal_amethyst"),
        ("holo_cyan_display", "v4_holo_cyan_display", "holo_cyan_display"),
        ("beacon_amber_strip", "v4_beacon_amber_strip", "beacon_amber_strip"),
        ("reactor_core_cyan", "v4_reactor_core_cyan", "reactor_core_cyan"),
        ("tungsten_interior_strip", "v4_tungsten_interior_strip", "tungsten_interior_strip"),
        ("rubber_tire_tread", "v4_rubber_tire_tread", "rubber_tire_tread"),
        ("alloy_wheel_metal", "v4_alloy_wheel_metal", "alloy_wheel_metal"),
        ("gothic_limestone_mossy", "v4_gothic_limestone_mossy", "gothic_limestone_mossy"),
        ("gothic_ashlar_stone", "v4_gothic_ashlar_stone", "gothic_ashlar_stone"),
        ("wrought_iron_verdigris", "v4_wrought_iron_verdigris", "wrought_iron_verdigris"),
        ("antique_brass_burnished", "v4_antique_brass_burnished", "antique_brass_burnished"),
        ("dark_oak_library", "v4_dark_oak_library", "dark_oak_library"),
    ):
        if m_role in v4_roles:
            built = env_materials.build_v4_material(m_name, m_role, style_mode=style_mode)
            mats[m_key] = built
            mats[m_role] = built
    if "travertine" in mats:
        mats.setdefault("travertine_floor", mats["travertine"])
    if "istrian" in mats:
        mats.setdefault("istrian_limestone", mats["istrian"])
    if hasattr(env_materials, "build_multilayer_terrain_material"):
        t_spec_cfg = spec.get("terrain") or {}
        wp_cfg = t_spec_cfg.get("waterfall_pool") or {}
        g_terrain_mat = env_materials.build_multilayer_terrain_material(
            "v4_gothic_valley_terrain",
            style_mode=style_mode,
            water_z=float(wp_cfg.get("water_z", 0.0)),
            ridge_z=float(t_spec_cfg.get("ridge_z", 16.0)),
        )
        mats["gothic_valley_terrain"] = g_terrain_mat
        mats["v4_gothic_valley_terrain"] = g_terrain_mat
    if hasattr(env_materials, "build_aqueduct_pool_water_material"):
        t_spec_cfg = spec.get("terrain") or {}
        wp_cfg = t_spec_cfg.get("waterfall_pool") or {}
        wfs = spec.get("waterfalls") or []
        splash_xy = (
            (float(wfs[0]["p_bottom"][0]), float(wfs[0]["p_bottom"][1]))
            if wfs and isinstance(wfs[0].get("p_bottom"), (list, tuple)) and len(wfs[0]["p_bottom"]) >= 2
            else (23.8, -14.0)
        )
        pool_c = (float(wp_cfg.get("cx", 18.0)), float(wp_cfg.get("cy", -15.0)))
        aq_water_mat = env_materials.build_aqueduct_pool_water_material(
            "v4_aqueduct_pool_water",
            style_mode=style_mode,
            pool_center=pool_c,
            splash_pos=splash_xy,
        )
        mats["aqueduct_pool_water"] = aq_water_mat
        mats["v4_aqueduct_pool_water"] = aq_water_mat
    if hasattr(env_materials, "build_waterfall_foam_material"):
        wf_mat = env_materials.build_waterfall_foam_material("v4_waterfall_foam_water", style_mode=style_mode)
        mats["waterfall_foam_water"] = wf_mat
        mats["v4_waterfall_foam_water"] = wf_mat
    if hasattr(env_materials, "build_coastal_ocean_material"):
        mats["coastal_ocean"] = env_materials.build_coastal_ocean_material(
            "v4_coastal_ocean",
            style_mode=style_mode,
            shoreline_y=float(spec.get("shoreline_y", -27.5)),
        )
    if hasattr(env_materials, "build_venetian_canal_water"):
        canal_mat = env_materials.build_venetian_canal_water(
            "v4_venetian_canal",
            style_mode=style_mode,
            canal_half_width=float(spec.get("canal_half_width", 13.0)),
        )
        mats["venetian_canal"] = canal_mat
        mats["v4_venetian_canal"] = canal_mat
        mats["canal_water"] = canal_mat
    if hasattr(env_materials, "build_emissive_lantern_material"):
        l_img = gfx_paths.get("lantern_kanji") if isinstance(gfx_paths, dict) else None
        mats["lantern_warm"] = env_materials.build_emissive_lantern_material(
            "v4_lantern_warm", color=(1.0, 0.74, 0.36), strength=5.4, image_path=l_img, style_mode=style_mode
        )
        mats["lantern_crimson"] = env_materials.build_emissive_lantern_material(
            "v4_lantern_crimson", color=(0.98, 0.24, 0.14), strength=5.0, image_path=l_img, style_mode=style_mode
        )
        mats["paper_lantern_warm"] = mats["lantern_warm"]
        mats["paper_lantern_crimson"] = mats["lantern_crimson"]

    gfx_mats = {
        "sign_mat": env_materials.build_image_material("v4_sign_roast_bloom", gfx_paths["sign_storefront"], roughness=0.28),
        "chalk_mat": env_materials.build_image_material("v4_chalkboard", gfx_paths["chalkboard_menu"], roughness=0.78),
        "art1_mat": env_materials.build_image_material("v4_art1", gfx_paths["wall_art_1"], roughness=0.55),
        "art2_mat": env_materials.build_image_material("v4_art2", gfx_paths["wall_art_2"], roughness=0.55),
    }
    if gfx_paths.get("sign_azure_sail") and os.path.isfile(gfx_paths["sign_azure_sail"]):
        gfx_mats["sign_azure_sail"] = env_materials.build_image_material(
            "v4_sign_azure_sail", gfx_paths["sign_azure_sail"], roughness=0.26
        )
    if gfx_paths.get("sign_kurogane_ramen") and os.path.isfile(gfx_paths["sign_kurogane_ramen"]):
        gfx_mats["sign_kurogane"] = env_materials.build_image_material(
            "v4_sign_kurogane_ramen", gfx_paths["sign_kurogane_ramen"], roughness=0.32, emit_strength=1.1
        )
    if gfx_paths.get("noren_kurogane") and os.path.isfile(gfx_paths["noren_kurogane"]):
        gfx_mats["noren_kurogane"] = env_materials.build_image_material(
            "v4_noren_kurogane", gfx_paths["noren_kurogane"], roughness=0.84
        )
        gfx_mats["noren_mat"] = gfx_mats["noren_kurogane"]
    if gfx_paths.get("sign_san_lorenzo") and os.path.isfile(gfx_paths["sign_san_lorenzo"]):
        gfx_mats["sign_san_lorenzo"] = env_materials.build_image_material(
            "v4_sign_san_lorenzo", gfx_paths["sign_san_lorenzo"], roughness=0.24, emit_strength=0.35
        )
    if gfx_paths.get("chalkboard_san_lorenzo") and os.path.isfile(gfx_paths["chalkboard_san_lorenzo"]):
        gfx_mats["chalkboard_san_lorenzo"] = env_materials.build_image_material(
            "v4_chalkboard_san_lorenzo", gfx_paths["chalkboard_san_lorenzo"], roughness=0.76
        )
        mats["chalkboard_san_lorenzo"] = gfx_mats["chalkboard_san_lorenzo"]
    if gfx_paths.get("chalkboard_kurogane") and os.path.isfile(gfx_paths["chalkboard_kurogane"]):
        gfx_mats["chalkboard_kurogane"] = env_materials.build_image_material(
            "v4_chalkboard_kurogane", gfx_paths["chalkboard_kurogane"], roughness=0.76
        )
        mats["chalkboard_kurogane"] = gfx_mats["chalkboard_kurogane"]
    if gfx_paths.get("sign_erebus_outpost") and os.path.isfile(gfx_paths["sign_erebus_outpost"]):
        gfx_mats["sign_erebus_outpost"] = env_materials.build_image_material(
            "v4_sign_erebus_outpost", gfx_paths["sign_erebus_outpost"], roughness=0.26, emit_strength=1.45
        )
        mats["sign_erebus_outpost"] = gfx_mats["sign_erebus_outpost"]
    if gfx_paths.get("holo_planet_map") and os.path.isfile(gfx_paths["holo_planet_map"]):
        gfx_mats["holo_planet_map"] = env_materials.build_image_material(
            "v4_holo_planet_map", gfx_paths["holo_planet_map"], roughness=0.14, emit_strength=1.85
        )
        mats["holo_planet_map"] = gfx_mats["holo_planet_map"]
    if gfx_paths.get("panel_telemetry") and os.path.isfile(gfx_paths["panel_telemetry"]):
        gfx_mats["panel_telemetry"] = env_materials.build_image_material(
            "v4_panel_telemetry", gfx_paths["panel_telemetry"], roughness=0.22, emit_strength=1.25
        )
        mats["panel_telemetry"] = gfx_mats["panel_telemetry"]
    if gfx_paths.get("decal_airlock_warning") and os.path.isfile(gfx_paths["decal_airlock_warning"]):
        gfx_mats["decal_airlock_warning"] = env_materials.build_image_material(
            "v4_decal_airlock_warning", gfx_paths["decal_airlock_warning"], roughness=0.45, emit_strength=0.28
        )
        mats["decal_airlock_warning"] = gfx_mats["decal_airlock_warning"]
    if gfx_paths.get("stained_glass_rose") and os.path.isfile(gfx_paths["stained_glass_rose"]):
        if hasattr(env_materials, "build_stained_glass_rose_material"):
            rose_mat = env_materials.build_stained_glass_rose_material(
                gfx_paths["stained_glass_rose"],
                mat_name="v4_stained_glass_rose",
                strength=float(spec.get("rose_window_strength", 2.4)),
                style_mode=style_mode,
            )
        else:
            rose_mat = env_materials.build_image_material(
                "v4_stained_glass_rose", gfx_paths["stained_glass_rose"], roughness=0.14, emit_strength=2.2
            )
        gfx_mats["stained_glass_rose"] = rose_mat
        mats["stained_glass_rose"] = rose_mat
    if gfx_paths.get("sign_solstice_conservatory") and os.path.isfile(gfx_paths["sign_solstice_conservatory"]):
        sign_sc = env_materials.build_image_material(
            "v4_sign_solstice_conservatory", gfx_paths["sign_solstice_conservatory"], roughness=0.30, emit_strength=0.18
        )
        gfx_mats["sign_solstice_conservatory"] = sign_sc
        gfx_mats["sign_biome"] = sign_sc
        mats["sign_solstice_conservatory"] = sign_sc
        mats["sign_biome"] = sign_sc
    mats["chalk_mat"] = gfx_mats["chalk_mat"]

    # Auto-generate World v4.5 weathering & narrative RGBA decal PNGs (if PIL available or pre-generated on disk!)
    decal_dir = os.path.join(out_dir, "decals")
    decal_paths: dict[str, str] = {}
    if hasattr(env_materials, "generate_decal_textures"):
        try:
            import importlib.util

            if importlib.util.find_spec("PIL") is not None:
                decal_paths = env_materials.generate_decal_textures(decal_dir, force=False) or {}
            elif os.path.isdir(decal_dir):
                for dk in ("grime_streak", "moss_patch", "hazard_stripe", "rust_stain", "poster_sheet"):
                    cand_dp = os.path.join(decal_dir, f"decal_{dk}.png")
                    if os.path.isfile(cand_dp):
                        decal_paths[dk] = cand_dp
        except Exception:
            decal_paths = {}
    if decal_paths:
        mats["decal_paths"] = dict(decal_paths)
        if hasattr(env_materials, "build_decal_material"):
            for dk, dp in decal_paths.items():
                if dp and os.path.isfile(dp):
                    dk_short = dk[len("decal_") :] if dk.startswith("decal_") else dk
                    mats[f"decal_{dk_short}_path"] = dp
                    mats[f"decal_{dk_short}"] = env_materials.build_decal_material(dp, kind=dk_short, opacity=0.78)

    # 1. Multi-Biome Sculpted Ground & Horizon Framing!
    col_terrain = None
    terrain_objs: list[Any] = []
    terrain_sample_fn = None
    if ground_mode == "coastal_waterfront":
        _build_coastal_waterfront_ground(mats, col_street, col_arch, spec)
    elif ground_mode == "twilight_alley":
        _build_twilight_alley_ground(mats, col_street, col_arch, spec)
    elif ground_mode == "venetian_canal":
        _build_venetian_canal_ground(mats, col_street, col_arch, spec)
    elif ground_mode == "dark_exoplanet" and terrain_sculpt is not None:
        col_terrain = bpy.data.collections.new("Terrain")
        scene.collection.children.link(col_terrain)
        terrain_cfg = spec.get("terrain")
        t_res = terrain_sculpt.build_planetary_terrain(name, terrain_cfg, mats, col_terrain)
        terrain_objs = list(t_res.get("terrain_objs") or [])
        terrain_sample_fn = t_res.get("sample_height")
        terrain_sculpt.build_planetary_sky_backdrop(name, terrain_cfg, col_arch)
    elif ground_mode == "gothic_cliff_cloister" and terrain_sculpt is not None:
        col_terrain = bpy.data.collections.new("Terrain")
        scene.collection.children.link(col_terrain)
        base_sol = (
            terrain_sculpt.default_solstice_config()
            if hasattr(terrain_sculpt, "default_solstice_config")
            else {"biome_profile": "gothic_cliff_valley"}
        )
        terrain_cfg = dict(base_sol)
        if isinstance(spec.get("terrain"), dict):
            terrain_cfg.update(spec["terrain"])
        terrain_cfg.setdefault("biome_profile", "gothic_cliff_valley")
        builder_fn = getattr(terrain_sculpt, "build_biome_terrain", terrain_sculpt.build_planetary_terrain)
        t_res = builder_fn(name, terrain_cfg, mats, col_terrain)
        terrain_objs = list(t_res.get("terrain_objs") or [])
        terrain_sample_fn = t_res.get("sample_height")
    else:
        _build_sculpted_street_and_alley(mats, col_street)
        _build_distant_skyline_ring(mats, col_arch)

    # 2. Build All Molded Architectural Buildings from Spec
    buildings_meta = {}
    rooms_meta: list[dict[str, Any]] = [dict(r) for r in (spec.get("rooms") or [])]
    foundation_objs: list[Any] = []
    for b_cfg in spec.get("buildings") or []:
        bmats = dict(mats)
        if b_cfg.get("exterior_mat") in mats:
            bmats["exterior"] = mats[b_cfg["exterior_mat"]]
        if b_cfg.get("awning_mat") in mats:
            bmats["awning"] = mats[b_cfg["awning_mat"]]
        if b_cfg.get("interior_mat") in mats:
            bmats["interior"] = mats[b_cfg["interior_mat"]]

        b_style = str(b_cfg.get("style") or "heritage_brick").strip().lower()
        if b_style == "coastal_pavilion" and hasattr(arch_molded, "build_coastal_pavilion"):
            bmats.update(gfx_mats)
            if "sign_azure_sail" in gfx_mats:
                bmats["sign_mat"] = gfx_mats["sign_azure_sail"]
            meta = arch_molded.build_coastal_pavilion(
                name=b_cfg["name"],
                center=tuple(b_cfg.get("location", (0.0, 0.0, 1.60))),
                width=float(b_cfg.get("width", 32.0)),
                depth=float(b_cfg.get("depth", 20.0)),
                height=float(b_cfg.get("height", 13.5)),
                mats=bmats,
                collection=col_arch,
                spec=b_cfg,
            )
        elif b_style == "timber_shophouse" and hasattr(arch_molded, "build_timber_shophouse"):
            bmats.update(gfx_mats)
            if "sign_kurogane" in gfx_mats:
                bmats["sign_mat"] = gfx_mats["sign_kurogane"]
            meta = arch_molded.build_timber_shophouse(
                name=b_cfg["name"],
                center=tuple(b_cfg.get("location", (0.0, 0.0, 0.44))),
                width=float(b_cfg.get("width", 18.0)),
                depth=float(b_cfg.get("depth", 15.0)),
                floors=int(b_cfg.get("floors", 2)),
                floor_h=float(b_cfg.get("floor_height", 11.5)),
                mats=bmats,
                collection=col_arch,
                hero_detail=bool(b_cfg.get("hero_detail", True)),
                facing=str(b_cfg.get("facing") or "front"),
                spec=b_cfg,
            )
            # Emit soft practical glow lights from shophouse hanging paper lanterns so wet cobbles reflect warmly!
            if b_cfg.get("emit_lantern_lights", True):
                for li, lp in enumerate(meta.get("lantern_positions") or []):
                    wpos = lp.get("world")
                    if wpos:
                        is_red = str(lp.get("color") or "") == "crimson"
                        _add_point_light(
                            f"{b_cfg['name']}_LanternLt_{li}",
                            (float(wpos[0]), float(wpos[1]), float(wpos[2]) - 0.65),
                            energy=float(b_cfg.get("lantern_energy", 220.0)),
                            color=(1.0, 0.40, 0.22) if is_red else (1.0, 0.72, 0.36),
                            radius=0.55,
                            collection=col_lights,
                        )
        elif b_style == "venetian_palazzo" and hasattr(arch_molded, "build_venetian_palazzo"):
            bmats.update(gfx_mats)
            if "sign_san_lorenzo" in gfx_mats:
                bmats["sign_mat"] = gfx_mats["sign_san_lorenzo"]
            meta = arch_molded.build_venetian_palazzo(
                name=b_cfg["name"],
                center=tuple(b_cfg.get("location", (0.0, 0.0, 2.60))),
                width=float(b_cfg.get("width", 36.0)),
                depth=float(b_cfg.get("depth", 20.0)),
                floors=int(b_cfg.get("floors", 2)),
                floor_h=float(b_cfg.get("floor_height", 13.0)),
                mats=bmats,
                collection=col_arch,
                hero_detail=bool(b_cfg.get("hero_detail", True)),
                facing=str(b_cfg.get("facing") or "front"),
                spec=b_cfg,
            )
            if b_cfg.get("emit_lantern_lights", True):
                for li, lp in enumerate(meta.get("lantern_positions") or []):
                    wpos = lp.get("world")
                    if wpos:
                        is_chand = str(lp.get("zone") or "") == "chandelier"
                        _add_point_light(
                            f"{b_cfg['name']}_LanternLt_{li}",
                            (float(wpos[0]), float(wpos[1]), float(wpos[2]) - (0.35 if is_chand else 0.45)),
                            energy=float(b_cfg.get("chandelier_energy", 620.0) if is_chand else b_cfg.get("lantern_energy", 290.0)),
                            color=(1.0, 0.78, 0.46) if is_chand else (1.0, 0.72, 0.36),
                            radius=0.75 if is_chand else 0.55,
                            collection=col_lights,
                        )
        elif b_style == "exoplanet_biodome" and hasattr(arch_molded, "build_exoplanet_biodome"):
            bmats.update(gfx_mats)
            if "sign_erebus_outpost" in gfx_mats:
                bmats["sign_mat"] = gfx_mats["sign_erebus_outpost"]
            loc_b = tuple(b_cfg.get("location", (1.0, 19.0, 1.6)))
            meta = arch_molded.build_exoplanet_biodome(
                name=b_cfg["name"],
                center=loc_b,
                radius=float(b_cfg.get("radius", 15.0)),
                base_z=float(b_cfg.get("base_z", loc_b[2])),
                mats=bmats,
                collection=col_arch,
                spec=b_cfg,
            )
        elif b_style == "exoplanet_rover_bay" and hasattr(arch_molded, "build_exoplanet_rover_bay"):
            bmats.update(gfx_mats)
            loc_b = tuple(b_cfg.get("location", (0.0, -18.2, 0.8)))
            meta = arch_molded.build_exoplanet_rover_bay(
                name=b_cfg["name"],
                center=loc_b,
                width=float(b_cfg.get("width", 28.0)),
                depth=float(b_cfg.get("depth", 23.0)),
                base_z=float(b_cfg.get("base_z", loc_b[2])),
                mats=bmats,
                collection=col_arch,
                spec=b_cfg,
            )
        elif b_style == "exoplanet_cantina" and hasattr(arch_molded, "build_exoplanet_cantina"):
            bmats.update(gfx_mats)
            loc_b = tuple(b_cfg.get("location", (-36.0, 19.0, 1.6)))
            meta = arch_molded.build_exoplanet_cantina(
                name=b_cfg["name"],
                center=loc_b,
                width=float(b_cfg.get("width", 24.0)),
                depth=float(b_cfg.get("depth", 20.0)),
                base_z=float(b_cfg.get("base_z", loc_b[2])),
                mats=bmats,
                collection=col_arch,
                spec=b_cfg,
            )
        elif b_style == "gothic_conservatory" and hasattr(arch_molded, "build_gothic_conservatory"):
            bmats.update(gfx_mats)
            if "sign_solstice_conservatory" in gfx_mats:
                bmats["sign_mat"] = gfx_mats["sign_solstice_conservatory"]
            loc_b = tuple(b_cfg.get("location", (0.0, 26.5, 5.8)))
            b_spec = dict(b_cfg)
            b_spec["graphics"] = dict(gfx_mats)
            meta = arch_molded.build_gothic_conservatory(
                name=b_cfg["name"],
                center=loc_b,
                width=float(b_cfg.get("width", 34.0)),
                depth=float(b_cfg.get("depth", 28.0)),
                base_z=float(b_cfg.get("base_z", loc_b[2])),
                mats=bmats,
                collection=col_arch,
                spec=b_spec,
            )
        elif b_style == "cloister_arcade" and hasattr(arch_molded, "build_cloister_arcade"):
            bmats.update(gfx_mats)
            loc_b = tuple(b_cfg.get("location", (-16.0, -20.5, 1.0)))
            meta = arch_molded.build_cloister_arcade(
                name=b_cfg["name"],
                center=loc_b,
                width=float(b_cfg.get("width", 28.0)),
                depth=float(b_cfg.get("depth", 10.0)),
                base_z=float(b_cfg.get("base_z", loc_b[2])),
                mats=bmats,
                collection=col_arch,
                spec=b_cfg,
            )
            if b_cfg.get("emit_lantern_lights", True):
                for li, lp in enumerate(meta.get("lantern_positions") or []):
                    wpos = lp.get("world") if isinstance(lp, dict) else lp
                    if wpos and len(wpos) >= 3:
                        _add_point_light(
                            f"{b_cfg['name']}_LanternLt_{li}",
                            (float(wpos[0]), float(wpos[1]), float(wpos[2]) - 0.35),
                            energy=float(b_cfg.get("lantern_energy", 240.0)),
                            color=(1.0, 0.78, 0.44),
                            radius=0.50,
                            collection=col_lights,
                        )
        else:
            meta = arch_molded.build_molded_building(
                name=b_cfg["name"],
                spec=b_cfg,
                mats=bmats,
                collection=col_arch,
                location=tuple(b_cfg.get("location", (0.0, 0.0, 0.52))),
                yaw_deg=float(b_cfg.get("yaw", 0.0)),
                graphics=gfx_mats if b_cfg.get("hero_detail", False) else None,
                hero_detail=bool(b_cfg.get("hero_detail", False)),
            )
        buildings_meta[b_cfg["name"]] = meta
        if isinstance(meta, dict):
            if meta.get("rooms"):
                rooms_meta.extend(meta["rooms"])
            if meta.get("foundation_objs"):
                foundation_objs.extend(meta["foundation_objs"])

    # 2c. Optional Exoplanet Industrial Catwalk Bridges & Pressurized Glass Airlock Sky-Tunnels
    for cb_cfg in spec.get("catwalk_bridges") or []:
        if hasattr(arch_molded, "build_exoplanet_catwalk_bridge"):
            cb_meta = arch_molded.build_exoplanet_catwalk_bridge(
                name=cb_cfg["name"],
                p0=tuple(cb_cfg["p0"]),
                p1=tuple(cb_cfg["p1"]),
                width=float(cb_cfg.get("width", 7.5)),
                deck_z=float(cb_cfg.get("deck_z", 1.25)),
                pier_bottom_z=float(cb_cfg.get("pier_bottom_z", -6.8)),
                mats=mats,
                collection=col_arch,
            )
            if isinstance(cb_meta, dict) and cb_meta.get("foundation_objs"):
                foundation_objs.extend(cb_meta["foundation_objs"])
    for tn_cfg in spec.get("airlock_tunnels") or []:
        if hasattr(arch_molded, "build_exoplanet_airlock_tunnel"):
            tn_meta = arch_molded.build_exoplanet_airlock_tunnel(
                name=tn_cfg["name"],
                p0=tuple(tn_cfg["p0"]),
                p1=tuple(tn_cfg["p1"]),
                width=float(tn_cfg.get("width", 7.4)),
                height=float(tn_cfg.get("height", 8.2)),
                floor_z=float(tn_cfg.get("floor_z", 2.05)),
                mats=mats,
                collection=col_arch,
            )
            if isinstance(tn_meta, dict) and tn_meta.get("foundation_objs"):
                foundation_objs.extend(tn_meta["foundation_objs"])

    # 2d. Optional Gothic-Romanesque Stone Aqueducts & Cascading Waterfalls (World v4.5!)
    for aq_cfg in spec.get("aqueducts") or []:
        if hasattr(arch_molded, "build_stone_aqueduct"):
            aq_meta = arch_molded.build_stone_aqueduct(
                name=aq_cfg["name"],
                p0=tuple(aq_cfg["p0"]),
                p1=tuple(aq_cfg["p1"]),
                deck_z=float(aq_cfg.get("deck_z", 11.2)),
                pier_bottom_z=float(aq_cfg.get("pier_bottom_z", -3.2)),
                mats=mats,
                collection=col_arch,
            )
            if isinstance(aq_meta, dict):
                buildings_meta[aq_cfg["name"]] = aq_meta
                if aq_meta.get("foundation_objs"):
                    foundation_objs.extend(aq_meta["foundation_objs"])
    for wf_cfg in spec.get("waterfalls") or []:
        if terrain_sculpt is not None and hasattr(terrain_sculpt, "build_cascading_waterfall"):
            terrain_sculpt.build_cascading_waterfall(
                name=wf_cfg["name"],
                p_top=tuple(wf_cfg["p_top"]),
                p_bottom=tuple(wf_cfg["p_bottom"]),
                width=float(wf_cfg.get("width", 3.8)),
                mats=mats,
                collection=col_terrain or col_street,
            )

    # 2b. Optional Venetian Architectural Landmarks (Curved Bridges, Fountains, Gondolas, Campaniles, Mooring Poles, Quay Lamps)
    for br_cfg in spec.get("bridges") or []:
        if hasattr(arch_molded, "build_venetian_bridge"):
            br_meta = arch_molded.build_venetian_bridge(
                name=br_cfg["name"],
                center=tuple(br_cfg.get("location", (0.0, 0.0, 0.0))),
                span_x=float(br_cfg.get("span_x", 26.4)),
                width_y=float(br_cfg.get("width_y", 9.6)),
                water_z=float(br_cfg.get("water_z", 0.0)),
                quay_z=float(br_cfg.get("quay_z", 2.60)),
                arch_rise=float(br_cfg.get("arch_rise", 5.2)),
                mats=mats,
                collection=col_arch,
            )
            if br_cfg.get("emit_lantern_lights", True):
                for li, lp in enumerate(br_meta.get("lantern_positions") or []):
                    wpos = lp.get("world")
                    if wpos:
                        _add_point_light(
                            f"{br_cfg['name']}_LanternLt_{li}",
                            (float(wpos[0]), float(wpos[1]), float(wpos[2]) + 0.05),
                            energy=float(br_cfg.get("lantern_energy", 340.0)),
                            color=(1.0, 0.74, 0.36),
                            radius=0.55,
                            collection=col_lights,
                        )
    for ft_cfg in spec.get("fountains") or []:
        if hasattr(arch_molded, "build_venetian_fountain"):
            arch_molded.build_venetian_fountain(
                name=ft_cfg["name"],
                center=tuple(ft_cfg["location"]),
                radius=float(ft_cfg.get("radius", 4.5)),
                base_z=float(ft_cfg.get("base_z", ft_cfg["location"][2])),
                mats=mats,
                collection=col_arch,
            )
    for gn_cfg in spec.get("gondolas") or []:
        if hasattr(arch_molded, "build_venetian_gondola"):
            arch_molded.build_venetian_gondola(
                name=gn_cfg["name"],
                center=tuple(gn_cfg["location"]),
                yaw_deg=float(gn_cfg.get("yaw", 0.0)),
                water_z=float(gn_cfg.get("water_z", 0.0)),
                mats=mats,
                collection=col_props,
            )
            if gn_cfg.get("emit_lantern_light", True):
                yaw_r = math.radians(float(gn_cfg.get("yaw", 0.0)))
                gx = float(gn_cfg["location"][0]) - math.sin(yaw_r) * 6.2
                gy = float(gn_cfg["location"][1]) + math.cos(yaw_r) * 6.2
                _add_point_light(
                    f"{gn_cfg['name']}_BowLt",
                    (gx, gy, float(gn_cfg.get("water_z", 0.0)) + 2.35),
                    energy=float(gn_cfg.get("lantern_energy", 120.0)),
                    color=(1.0, 0.72, 0.34),
                    radius=0.35,
                    collection=col_lights,
                )
    for cp_cfg in spec.get("campaniles") or []:
        if hasattr(arch_molded, "build_venetian_campanile"):
            arch_molded.build_venetian_campanile(
                name=cp_cfg["name"],
                center=tuple(cp_cfg["location"]),
                width=float(cp_cfg.get("width", 15.0)),
                height=float(cp_cfg.get("height", 104.0)),
                base_z=float(cp_cfg.get("base_z", cp_cfg["location"][2])),
                mats=mats,
                collection=col_arch,
            )
    if spec.get("mooring_poles"):
        _build_venetian_mooring_poles(spec["mooring_poles"], mats, col_street)
    if spec.get("quay_lamps"):
        _build_venetian_quay_lamps(spec["quay_lamps"], mats, col_arch, col_lights)

    # 3. Overhead Catenary Warm Edison String Lights OR Twilight Paper Lantern Strings!
    for sl in spec.get("string_lights") or []:
        if str(sl.get("kind") or "edison").strip().lower() == "lantern":
            _add_catenary_lantern_string(
                name=sl["name"],
                p_start=tuple(sl["start"]),
                p_end=tuple(sl["end"]),
                sag=float(sl.get("sag", 1.8)),
                spacing=float(sl.get("spacing", 3.2)),
                wire_mat=mats["iron"],
                warm_mat=mats.get("lantern_warm") or mats["bulb"],
                crimson_mat=mats.get("lantern_crimson") or mats["bulb"],
                collection=col_lights,
                add_point_lights=bool(sl.get("emit_lights", True)),
            )
        else:
            arch_molded.add_catenary_string_lights(
                name=sl["name"],
                p_start=tuple(sl["start"]),
                p_end=tuple(sl["end"]),
                sag=float(sl.get("sag", 2.2)),
                bulb_spacing=float(sl.get("spacing", 2.6)),
                wire_mat=mats["iron"],
                bulb_mat=mats["bulb"],
                collection=col_lights,
                add_point_lights=bool(sl.get("emit_lights", True)),
            )

    # 4. Real Botanical Branching Street Trees (broadleaf | palm | japanese_maple) + Wall Ivy + Curb Flora!
    import inspect

    bark_mat = foliage_gn.build_bark_material(style_mode=style_mode)
    if hasattr(env_materials, "build_botanical_leaf_material"):
        leaf_mat = env_materials.build_botanical_leaf_material(gfx_paths["leaf_sprig"], style_mode=style_mode)
    else:
        leaf_mat = foliage_gn.build_leaf_material(gfx_paths["leaf_sprig"], style_mode=style_mode)

    tree_sig = inspect.signature(foliage_gn.build_botanical_tree).parameters
    for t_cfg in spec.get("trees") or []:
        t_kind = str(t_cfg.get("kind") or "broadleaf").strip().lower()
        if t_kind == "palm" and hasattr(foliage_gn, "build_coastal_palm"):
            foliage_gn.build_coastal_palm(
                name=t_cfg["name"],
                origin=tuple(t_cfg["location"]),
                height=float(t_cfg.get("height", 24.0)),
                collection=col_foliage,
                pit_mat=mats.get("travertine") or mats["curb"],
                seed=int(t_cfg.get("seed", 17)),
                add_planter=bool(t_cfg.get("add_planter", True)),
                style_mode=style_mode,
            )
        elif t_kind == "japanese_maple" and hasattr(foliage_gn, "build_japanese_maple"):
            foliage_gn.build_japanese_maple(
                name=t_cfg["name"],
                origin=tuple(t_cfg["location"]),
                height=float(t_cfg.get("height", 14.5)),
                collection=col_foliage,
                bark_mat=bark_mat,
                curb_mat=mats["curb"],
                seed=int(t_cfg.get("seed", 23)),
                add_planter=bool(t_cfg.get("add_planter", True)),
                style_mode=style_mode,
            )
        elif t_kind == "olive" and hasattr(foliage_gn, "build_olive_tree"):
            foliage_gn.build_olive_tree(
                name=t_cfg["name"],
                origin=tuple(t_cfg["location"]),
                height=float(t_cfg.get("height", 10.5)),
                collection=col_foliage,
                urn_mat=mats.get("venetian_istrian_stone") or mats.get("travertine") or mats["curb"],
                seed=int(t_cfg.get("seed", 41)),
                add_planter=bool(t_cfg.get("add_planter", True)),
                style_mode=style_mode,
            )
        elif t_kind == "alien_luminescent" and hasattr(foliage_gn, "build_alien_luminescent_tree"):
            loc_t = list(t_cfg["location"])
            if (len(loc_t) < 3 or loc_t[2] is None or loc_t[2] == "auto") and terrain_sample_fn is not None:
                tz = float(terrain_sample_fn(float(loc_t[0]), float(loc_t[1])))
            else:
                tz = float(loc_t[2])
            foliage_gn.build_alien_luminescent_tree(
                name=t_cfg["name"],
                origin=(float(loc_t[0]), float(loc_t[1]), tz),
                height=float(t_cfg.get("height", 12.0)),
                collection=col_foliage,
                rock_mat=mats.get("obsidian_basalt_terrain") or mats["curb"],
                seed=int(t_cfg.get("seed", 71)),
                style_mode=style_mode,
            )
        elif t_kind == "weeping_courtyard" and hasattr(foliage_gn, "build_weeping_courtyard_tree"):
            loc_t = list(t_cfg["location"])
            if (len(loc_t) < 3 or loc_t[2] is None or loc_t[2] == "auto") and terrain_sample_fn is not None:
                tz = float(terrain_sample_fn(float(loc_t[0]), float(loc_t[1])))
            else:
                tz = float(loc_t[2])
            foliage_gn.build_weeping_courtyard_tree(
                name=t_cfg["name"],
                origin=(float(loc_t[0]), float(loc_t[1]), tz),
                height=float(t_cfg.get("height", 16.0)),
                collection=col_foliage,
                bark_mat=bark_mat,
                rock_mat=mats.get("gothic_limestone_mossy") or mats["curb"],
                seed=int(t_cfg.get("seed", 91)),
                style_mode=style_mode,
            )
        elif t_kind == "conservatory_fern" and hasattr(foliage_gn, "build_conservatory_fern_and_monstera"):
            loc_t = list(t_cfg["location"])
            if (len(loc_t) < 3 or loc_t[2] is None or loc_t[2] == "auto") and terrain_sample_fn is not None:
                tz = float(terrain_sample_fn(float(loc_t[0]), float(loc_t[1])))
            else:
                tz = float(loc_t[2])
            foliage_gn.build_conservatory_fern_and_monstera(
                name=t_cfg["name"],
                origin=(float(loc_t[0]), float(loc_t[1]), tz),
                scale=float(t_cfg.get("scale", 1.0)),
                collection=col_foliage,
                urn_mat=mats.get("wrought_iron_verdigris") or mats.get("terracotta") or None,
                seed=int(t_cfg.get("seed", 97)),
                style_mode=style_mode,
            )
        else:
            t_kwargs: dict[str, Any] = {
                "name": t_cfg["name"],
                "location": tuple(t_cfg["location"]),
                "height": float(t_cfg.get("height", 24.0)),
                "bark_mat": bark_mat,
                "leaf_mat": leaf_mat,
                "collection": col_foliage,
                "seed": int(t_cfg.get("seed", 7)),
            }
            if "add_tree_pit" in tree_sig:
                t_kwargs["add_tree_pit"] = bool(t_cfg.get("add_tree_pit", True))
            if "add_tree_grate" in tree_sig:
                t_kwargs["add_tree_grate"] = bool(t_cfg.get("add_tree_grate", True))
            if "pit_size" in tree_sig and t_cfg.get("pit_size") is not None:
                t_kwargs["pit_size"] = float(t_cfg["pit_size"])
            if "curb_mat" in tree_sig:
                t_kwargs["curb_mat"] = mats["curb"]
            foliage_gn.build_botanical_tree(**t_kwargs)

    ivy_sig = inspect.signature(foliage_gn.scatter_wall_ivy).parameters
    for iv in spec.get("ivy") or []:
        iv_kwargs: dict[str, Any] = {
            "name": iv["name"],
            "wall_origin": tuple(iv["origin"]),
            "wall_normal": tuple(iv["normal"]),
            "width": float(iv.get("width", 7.0)),
            "height": float(iv.get("height", 16.0)),
            "leaf_mat": leaf_mat,
            "collection": col_foliage,
            "count": int(iv.get("count", 90)),
            "seed": int(iv.get("seed", 17)),
        }
        if "bark_mat" in ivy_sig:
            iv_kwargs["bark_mat"] = bark_mat
        foliage_gn.scatter_wall_ivy(**iv_kwargs)

    if spec.get("crystals") and hasattr(foliage_gn, "build_crystal_mineral_cluster"):
        for cr in spec["crystals"]:
            loc_c = list(cr["location"])
            if (len(loc_c) < 3 or loc_c[2] is None or loc_c[2] == "auto") and terrain_sample_fn is not None:
                cz_c = float(terrain_sample_fn(float(loc_c[0]), float(loc_c[1])))
            else:
                cz_c = float(loc_c[2])
            c_kind = str(cr.get("kind") or "").strip().lower()
            c_mat = mats.get(f"biolum_crystal_{c_kind}") if c_kind in ("cyan", "amethyst") else None
            foliage_gn.build_crystal_mineral_cluster(
                name=cr["name"],
                origin=(float(loc_c[0]), float(loc_c[1]), cz_c),
                scale=float(cr.get("scale", 1.25)),
                collection=col_foliage,
                crystal_mat=c_mat,
                rock_mat=mats.get("obsidian_basalt_terrain") or mats["curb"],
                seed=int(cr.get("seed", 83)),
                style_mode=style_mode,
            )

    if spec.get("balcony_flowers") and hasattr(foliage_gn, "build_balcony_flowers"):
        for bf in spec["balcony_flowers"]:
            foliage_gn.build_balcony_flowers(
                name=bf["name"],
                origin=tuple(bf["location"]),
                length=float(bf.get("length", 4.6)),
                facing_normal=tuple(bf.get("normal", (1.0, 0.0, 0.0))),
                collection=col_foliage,
                seed=int(bf.get("seed", 53)),
                style_mode=style_mode,
            )

    if spec.get("curb_foliage") and hasattr(foliage_gn, "scatter_curb_weeds_and_leaves"):
        foliage_gn.scatter_curb_weeds_and_leaves(
            name=f"{name}_CurbFlora",
            zones=spec["curb_foliage"],
            collection=col_foliage,
            seed=31,
            style_mode=style_mode,
        )

    # 5. Warm Interior Woven Floor Rugs (placed BEFORE props so furniture BVH-snaps cleanly on top of rugs!)
    for rug in spec.get("rugs") or []:
        rmat = env_materials.build_v4_material(
            f"v4_rug_{rug['name']}",
            "awning_burgundy_canvas" if rug.get("tone") == "burgundy" else "awning_forest_canvas",
            style_mode=style_mode,
        )
        gr = arch_molded._BMGroup(f"Rug_{rug['name']}", rmat)
        rx, ry, rz = rug["location"]
        rw, rd = rug["size"]
        gr.box(rx - rw * 0.5, rx + rw * 0.5, ry - rd * 0.5, ry + rd * 0.5, rz, rz + 0.08, bevel=0.02)
        rug_ob = gr.finalize(col_props)
        if rug_ob is not None:
            rug_ob["v4_support_role"] = "floor"

    # 6. Place Dense Real CC0 Poly Haven Photogrammetry Models, Tier-2 Blender CAD Hero Assemblies & Procedural Props!
    lib = _AssetLibrary(col_props)
    placed_props = 0
    prop_entries: list[dict[str, Any]] = []
    arch_shelving_entries: list[dict[str, Any]] = []

    raw_props_list = list(spec.get("props") or [])
    if spec.get("vignettes") and not spec.get("vignettes_expanded", False) and vignette_dresser is not None:
        expanded_v = vignette_dresser.expand_vignettes(
            spec["vignettes"],
            default_seed=int(spec.get("vignette_seed", 101)),
        )
        validate_scene_no_ai3d({"props": expanded_v})
        raw_props_list.extend(expanded_v)

    for p_cfg in raw_props_list:
        asset_str = str(p_cfg.get("asset") or "")
        src_str = str(p_cfg.get("source") or "").strip().lower()
        is_arch_shelving = asset_str == "proc:wood_shelving"
        if src_str == "cad" or asset_str.startswith("cad:"):
            if hero_props is None:
                raise RuntimeError("Tier-2 CAD prop requested but kit/world/v4/hero_props.py failed to import")
            cad_kind = asset_str.split(":", 1)[1].strip() if ":" in asset_str else asset_str.strip()
            cad_name = str(p_cfg.get("name") or f"CAD_{cad_kind}")
            cad_objs = hero_props.build_cad_hero_prop(
                kind=cad_kind,
                name=cad_name,
                location=tuple(p_cfg["location"]),
                yaw_deg=float(p_cfg.get("yaw", 0.0)),
                mats=mats,
                collection=col_props,
                scale=float(p_cfg.get("scale", 1.0)),
            )
            ob = None
            cad_meshes = [o for o in (cad_objs or []) if o is not None and o.type == "MESH"]
            if len(cad_meshes) == 1:
                ob = cad_meshes[0]
                ob.name = cad_name
            elif len(cad_meshes) > 1:
                # Join multi-material CAD assembly into one cohesive Mesh object (all <= 18k tris)
                # so BVH contact snapping, room-density counting, and sibling-overlap checks treat it as one rigid hero!
                bpy.ops.object.select_all(action="DESELECT")
                for co in cad_meshes:
                    co.select_set(True)
                bpy.context.view_layer.objects.active = cad_meshes[0]
                bpy.ops.object.join()
                ob = bpy.context.view_layer.objects.active
                ob.name = cad_name
        elif asset_str.startswith("proc:") or p_cfg.get("procedural"):
            ob = _build_procedural_prop(p_cfg, mats, col_arch if is_arch_shelving else col_props)
        else:
            ob = lib.place(
                asset_id=asset_str,
                location=tuple(p_cfg["location"]),
                yaw_deg=float(p_cfg.get("yaw", 0.0)),
                height_studs=p_cfg.get("height"),
                scale_mul=float(p_cfg.get("scale", 1.0)),
                name=p_cfg.get("name"),
                pitch_deg=float(p_cfg.get("pitch", 0.0)),
                roll_deg=float(p_cfg.get("roll", 0.0)),
                custom_path=p_cfg.get("path"),
            )
        if ob is not None:
            placed_props += 1
            mount = placement_audit.infer_prop_mount(p_cfg)
            wall_axis = p_cfg.get("wall_snap_axis") or p_cfg.get("wall_axis")
            rec = {
                "name": str(p_cfg.get("name") or ob.name),
                "obj": ob,
                "cfg": p_cfg,
                "mount": mount,
                "wall_snap_axis": wall_axis,
                "ignore_overlap": bool(p_cfg.get("ignore_overlap", False)),
                "init_z": float(p_cfg["location"][2]),
                "snapped": None,
            }
            if is_arch_shelving:
                arch_shelving_entries.append(rec)
            else:
                prop_entries.append(rec)

    # 6b. Automated Blender BVH Contact Grounding & Scene Contact Audit (`placement_audit.py`)!
    bvh_cache = placement_audit.BVHCache()
    scene_mesh_objs = list(col_arch.objects) + list(col_street.objects) + list(col_props.objects)
    if col_terrain is not None:
        scene_mesh_objs.extend(list(col_terrain.objects))
    support_prop_objs = [e["obj"] for e in prop_entries if e["mount"] not in ("wall", "ceiling", "inset", "water")]
    support_objs, wall_objs = placement_audit.classify_scene_objects(scene_mesh_objs, prop_objs=support_prop_objs)

    # First snap architectural built-in bookcases cleanly onto floor & clear of walls so stocked items land on them!
    for entry in arch_shelving_entries:
        cfg = entry["cfg"]
        res_snap = placement_audit.snap_prop_to_support(
            entry["obj"],
            support_objs,
            max_search_up=float(cfg.get("snap_up", 1.8)),
            max_search_down=float(cfg.get("snap_down", 3.5)),
            wall_objs=wall_objs if cfg.get("wall_push", True) else None,
            wall_clearance=float(cfg.get("wall_clearance", 0.02)),
            bvh_cache=bvh_cache,
        )
        entry["snapped"] = res_snap
        bvh_cache.invalidate(entry["obj"])

    # Snap bottom-to-top by initial Z so tables/shelves/crates land first, then tabletop/shelf items land on them!
    for entry in sorted(prop_entries, key=lambda e: e["init_z"]):
        cfg = entry["cfg"]
        snap_to = str(cfg.get("snap_to") or "").strip().lower()
        mount = entry["mount"]
        if snap_to == "none" or mount in ("ceiling", "water"):
            continue
        if snap_to == "wall" or (mount == "wall" and entry["wall_snap_axis"]):
            if entry["wall_snap_axis"]:
                res_snap = placement_audit.snap_prop_to_support(
                    entry["obj"],
                    support_objs,
                    wall_objs=wall_objs,
                    wall_snap_axis=entry["wall_snap_axis"],
                    bvh_cache=bvh_cache,
                )
                entry["snapped"] = res_snap
                bvh_cache.invalidate(entry["obj"])
        elif snap_to == "support" or mount not in ("wall", "ceiling", "inset"):
            res_snap = placement_audit.snap_prop_to_support(
                entry["obj"],
                support_objs,
                max_search_up=float(cfg.get("snap_up", 1.8)),
                max_search_down=float(cfg.get("snap_down", 3.5)),
                wall_objs=wall_objs if (cfg.get("wall_push", True) and mount != "inset") else None,
                wall_clearance=float(cfg.get("wall_clearance", 0.02)),
                bvh_cache=bvh_cache,
            )
            entry["snapped"] = res_snap
            bvh_cache.invalidate(entry["obj"])

    # 6c. World v4.5 Micro-Details (BVH-projected weathering decals, terrain foundation skirts & wall conduits/cables)
    col_micro = None
    if micro_detail_engine is not None and (
        spec.get("decals") or spec.get("foundation_skirts") or spec.get("cables")
    ):
        col_micro = bpy.data.collections.new("Micro_Details")
        scene.collection.children.link(col_micro)
        if spec.get("decals"):
            decal_targets = list(col_arch.objects) + list(col_street.objects) + list(terrain_objs)
            micro_detail_engine.project_surface_decals(
                spec["decals"],
                target_objs=decal_targets,
                mats=mats,
                collection=col_micro,
                bvh_cache=bvh_cache,
            )
        if spec.get("foundation_skirts"):
            skirt_targets = list(terrain_objs) if terrain_objs else list(col_street.objects)
            micro_detail_engine.build_foundation_transition_skirts(
                spec["foundation_skirts"],
                terrain_objs=skirt_targets,
                mats=mats,
                collection=col_micro,
                bvh_cache=bvh_cache,
            )
        if spec.get("cables"):
            cable_walls = list(wall_objs) if wall_objs else list(col_arch.objects)
            micro_detail_engine.route_cables_and_conduits(
                spec["cables"],
                wall_objs=cable_walls,
                mats=mats,
                collection=col_micro,
                bvh_cache=bvh_cache,
            )

    # 6d. World v4.5 Bounded Volumetric God-Ray Light Shafts (tagged `v4_light_shaft=True`, excluded from occlusion)
    if spec.get("light_shafts"):
        _build_volumetric_light_shafts(spec["light_shafts"], col_lights)

    # 6e. Pre-Render Contact, Interior-Density, Terrain-Grounding & Camera-Framing Gate!
    all_cameras: list[dict[str, Any]] = list(spec.get("views") or [])
    if not spec.get("skip_audit_cameras", False):
        all_cameras.extend(list(spec.get("audit_cameras") or []))
    all_scene_mesh_objs = (
        list(col_arch.objects)
        + list(col_street.objects)
        + list(col_foliage.objects)
        + list(col_props.objects)
        + list(terrain_objs)
        + (list(col_micro.objects) if col_micro is not None else [])
    )

    contact_audit_path = os.path.join(out_dir, "contact_audit.json")
    audit_sig = inspect.signature(placement_audit.audit_scene_contacts).parameters
    audit_kwargs: dict[str, Any] = {
        "prop_records": prop_entries,
        "support_objs": support_objs,
        "wall_objs": wall_objs,
        "output_json": contact_audit_path,
        "bvh_cache": bvh_cache,
        "include_props_as_supports": False,
    }
    if "rooms_meta" in audit_sig and rooms_meta:
        audit_kwargs["rooms_meta"] = rooms_meta
    if "foundation_objs" in audit_sig and foundation_objs:
        audit_kwargs["foundation_objs"] = foundation_objs
    if "terrain_objs" in audit_sig and terrain_objs:
        audit_kwargs["terrain_objs"] = terrain_objs
    if "cameras_spec" in audit_sig and all_cameras:
        audit_kwargs["cameras_spec"] = all_cameras
    if "scene_objs" in audit_sig and all_scene_mesh_objs:
        audit_kwargs["scene_objs"] = all_scene_mesh_objs
    audit_report = placement_audit.audit_scene_contacts(**audit_kwargs)
    # Mirror contact_audit.json into renders_dir so visual_critic.py auto-discovers it in either folder!
    try:
        with open(os.path.join(renders_dir, "contact_audit.json"), "w", encoding="utf-8") as fh:
            json.dump(audit_report, fh, indent=2)
    except Exception:
        pass
    cf_rep = audit_report.get("camera_framing") or {}
    print(
        f"[v4] contact_audit: passed={audit_report['passed']} "
        f"errors={audit_report['error_count']} warnings={audit_report['warning_count']} "
        f"checked={audit_report['checked_props']} "
        f"cam_framing={cf_rep.get('passed', True)}({cf_rep.get('error_count', 0)} err)"
    )

    for lt in spec.get("lights") or []:
        lt_type = str(lt.get("type") or "point").strip().lower()
        if lt_type == "spot":
            _add_spot_light(
                lt["name"],
                tuple(lt["location"]),
                tuple(lt["target"]),
                energy=float(lt.get("energy", 350.0)),
                color=tuple(lt.get("color", (1.0, 0.78, 0.44))),
                spot_deg=float(lt.get("spot_deg", 62.0)),
                collection=col_lights,
            )
        elif lt_type == "area":
            ld = bpy.data.lights.new(lt["name"], type="AREA")
            ld.energy = float(lt.get("energy", 650.0))
            ld.color = tuple(lt.get("color", (0.94, 0.96, 1.0)))
            ld.shape = "RECTANGLE"
            ld.size = float(lt.get("size_x", 5.0))
            ld.size_y = float(lt.get("size_y", 3.5))
            lo = bpy.data.objects.new(lt["name"], ld)
            lo.location = tuple(lt["location"])
            if hasattr(lo, "visible_glossy"):
                lo.visible_glossy = False
            if lt.get("target"):
                d_vec = Vector(lt["target"]) - Vector(lt["location"])
                lo.rotation_euler = d_vec.to_track_quat("-Z", "Y").to_euler()
            col_lights.objects.link(lo)
        else:
            _add_point_light(
                lt["name"],
                tuple(lt["location"]),
                energy=float(lt.get("energy", 420.0)),
                color=tuple(lt.get("color", (1.0, 0.78, 0.46))),
                radius=float(lt.get("radius", 0.65)),
                collection=col_lights,
            )

    # Save live editable `.blend` file!
    blend_path = os.path.join(out_dir, f"{name}_{style_mode}.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)

    # 7. Render Every Curated Hero Camera Station + Optional Forensic Close-Up Audit Cameras!
    def _render_cam(view: dict[str, Any]) -> str:
        vname = view["name"]
        cam_d = bpy.data.cameras.new(f"Cam_{vname}")
        cam_d.lens_unit = "FOV"
        cam_d.angle = math.radians(float(view.get("fov", 48.0)))
        cam_d.clip_start = 0.2
        cam_d.clip_end = 1500.0
        if view.get("dof_fstop") and style_mode == "cinema_blender":
            cam_d.dof.use_dof = True
            cam_d.dof.aperture_fstop = float(view["dof_fstop"])
            if view.get("dof_focus_distance") is not None:
                cam_d.dof.focus_distance = float(view["dof_focus_distance"])
            elif view.get("dof_focus_target") is not None:
                cam_d.dof.focus_distance = (Vector(view["dof_focus_target"]) - Vector(view["at"])).length
            else:
                cam_d.dof.focus_distance = (Vector(view["target"]) - Vector(view["at"])).length
        cam_o = bpy.data.objects.new(f"Cam_{vname}", cam_d)
        cam_o.location = tuple(view["at"])
        direction = Vector(view["target"]) - Vector(view["at"])
        cam_o.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(cam_o)
        scene.camera = cam_o

        orig_rx, orig_ry = scene.render.resolution_x, scene.render.resolution_y
        if view.get("resolution"):
            scene.render.resolution_x = int(view["resolution"][0])
            scene.render.resolution_y = int(view["resolution"][1])
        out_png = os.path.join(renders_dir, f"{vname}.png")
        scene.render.filepath = out_png
        bpy.ops.render.render(write_still=True)
        scene.render.resolution_x, scene.render.resolution_y = orig_rx, orig_ry
        return out_png

    cam_filter_raw = spec.get("cam_filter")
    cam_filter = {c.strip() for c in cam_filter_raw if c.strip()} if cam_filter_raw else None

    rendered_paths = {}
    audit_rendered_paths = {}
    if not spec.get("skip_render", False):
        for view in spec.get("views") or []:
            if cam_filter is not None and view["name"] not in cam_filter:
                continue
            rendered_paths[view["name"]] = _render_cam(view)

        if not spec.get("skip_audit_cameras", False):
            for aview in spec.get("audit_cameras") or []:
                if cam_filter is not None and aview["name"] not in cam_filter:
                    continue
                audit_rendered_paths[aview["name"]] = _render_cam(aview)

    summary = {
        "status": "pass",
        "name": name,
        "style_mode": style_mode,
        "blend": blend_path.replace("\\", "/"),
        "placed_props": placed_props,
        "contact_audit": {
            "passed": audit_report["passed"],
            "error_count": audit_report["error_count"],
            "warning_count": audit_report["warning_count"],
            "checked_props": audit_report["checked_props"],
            "path": contact_audit_path.replace("\\", "/"),
        },
        "renders": {k: v.replace("\\", "/") for k, v in rendered_paths.items()},
        "audit_renders": {k: v.replace("\\", "/") for k, v in audit_rendered_paths.items()},
        "time_s": round(time.time() - t0, 2),
    }
    meta_out = os.path.join(out_dir, f"build_{style_mode}.json")
    with open(meta_out, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps(summary))
    return summary


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    if not argv:
        print(json.dumps({"status": "fail", "summary": "usage: scene_composer.py -- <scene_v4.json>"}))
        sys.exit(1)
    with open(argv[0], encoding="utf-8") as fh:
        spec = json.load(fh)
    if "--style" in argv:
        spec["style_mode"] = argv[argv.index("--style") + 1]
    if "--samples" in argv:
        spec["samples"] = int(argv[argv.index("--samples") + 1])
    if "--no-audit-cams" in argv:
        spec["skip_audit_cameras"] = True
    if "--no-render" in argv:
        spec["skip_render"] = True
    if "--cams" in argv:
        raw_cams = argv[argv.index("--cams") + 1]
        spec["cam_filter"] = [c.strip() for c in raw_cams.split(",") if c.strip()]
    build_and_render_scene(spec)
