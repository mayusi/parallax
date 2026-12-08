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
import polyhaven_catalog as PH  # noqa: E402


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
    scene.cycles.volume_bounces = 1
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


def _setup_hdri_and_atmosphere(scene, cfg: dict[str, Any], style_mode: str):
    import bpy

    hdri_id = str(cfg.get("hdri") or "belfast_sunset_puresky")
    hdri_rot = float(cfg.get("hdri_rot_deg", 125.0))
    hdri_strength = float(cfg.get("hdri_strength", 1.15))
    exposure = float(cfg.get("exposure", -0.35))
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
    vol_dens = float(cfg.get("volumetric_density", 0.0012 if style_mode != "photoreal_roblox" else 0.0007))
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
        vs.inputs["Color"].default_value = tuple(cfg.get("haze_color", (1.0, 0.88, 0.74))) + (1.0,)
        vs.inputs["Density"].default_value = vol_dens
        if "Anisotropy" in vs.inputs:
            vs.inputs["Anisotropy"].default_value = 0.65
        vnt.links.new(vs.outputs["Volume"], vout.inputs["Volume"])
        vbox.data.materials.append(vmat)
        if hasattr(vbox, "visible_shadow"):
            vbox.visible_shadow = False


def _setup_compositor(scene, style_mode: str):
    """Add subtle optical bloom (Glare FOG_GLOW) around Edison bulbs & sunlit wet reflections."""
    try:
        scene.use_nodes = True
        nt = scene.node_tree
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
        nt.links.new(gl.outputs["Image"], co.inputs["Image"])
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
        bpy.ops.object.select_all(action="DESELECT")
        for o in meshes:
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

    # Cast-iron sidewalk tree pit collars & grates (for our botanical street trees!)
    for tx, ty in ((-19.5, -15.4), (35.5, -15.4), (-14.0, -46.8), (24.0, -46.8)):
        g_curb.box(tx - 2.4, tx + 2.4, ty - 2.1, ty + 2.1, 0.45, 0.64, bevel=0.05)
        g_iron.box(tx - 2.1, tx + 2.1, ty - 1.8, ty + 1.8, 0.56, 0.62, bevel=0.01)

    # Weathered pedestrian crosswalk stripes across the wet avenue
    for i in range(6):
        cy = -40.5 + i * 3.8
        g_paint.box(-26.0, -18.2, cy - 0.85, cy + 0.85, 0.08, 0.14)
        g_paint.box(16.0, 23.8, cy - 0.85, cy + 0.85, 0.08, 0.14)

    for grp in (g_sw, g_curb, g_alley, g_iron, g_paint):
        grp.finalize(collection)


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


def build_and_render_scene(spec: dict[str, Any]) -> dict[str, Any]:
    """Build a complete World v4 Blender scene from `spec`, save `<Name>.blend`, and render all views."""
    import bpy
    from mathutils import Vector

    t0 = time.time()
    name = str(spec.get("name") or "WorldV4Scene")
    style_mode = str(spec.get("style_mode") or "cinema_blender")
    out_dir = os.path.abspath(str(spec.get("out_dir") or os.path.join(REPO_ROOT, "build", "worlds_v4", name)))
    os.makedirs(out_dir, exist_ok=True)
    renders_dir = os.path.join(out_dir, f"renders_{style_mode}")
    os.makedirs(renders_dir, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    res = spec.get("resolution") or [1920, 1080]
    samples = int(spec.get("samples", 96))
    _configure_cycles_optix(scene, samples=samples, res_x=res[0], res_y=res[1], style_mode=style_mode)
    _setup_hdri_and_atmosphere(scene, spec.get("atmosphere") or {}, style_mode=style_mode)
    _setup_compositor(scene, style_mode=style_mode)

    # Create organized scene collections (cleanly mapped to Roblox export groups!)
    col_arch = bpy.data.collections.new("Architecture")
    col_street = bpy.data.collections.new("Street_And_Alley")
    col_foliage = bpy.data.collections.new("Botanical_Foliage")
    col_props = bpy.data.collections.new("Hero_Props_And_Clutter")
    col_lights = bpy.data.collections.new("Practical_Lights")
    for c in (col_arch, col_street, col_foliage, col_props, col_lights):
        scene.collection.children.link(c)

    # Generate crisp graphic storytelling textures (signboard, chalkboard, wall art, leaf sprig)
    gfx_dir = os.path.join(out_dir, "graphics")
    gfx_paths = None
    try:
        import importlib.util
        import inspect

        if (
            importlib.util.find_spec("PIL") is not None
            and "force" in inspect.signature(env_materials.generate_graphic_textures).parameters
        ):
            gfx_paths = env_materials.generate_graphic_textures(gfx_dir, force=True)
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
    gfx_mats = {
        "sign_mat": env_materials.build_image_material("v4_sign_roast_bloom", gfx_paths["sign_storefront"], roughness=0.28),
        "chalk_mat": env_materials.build_image_material("v4_chalkboard", gfx_paths["chalkboard_menu"], roughness=0.78),
        "art1_mat": env_materials.build_image_material("v4_art1", gfx_paths["wall_art_1"], roughness=0.55),
        "art2_mat": env_materials.build_image_material("v4_art2", gfx_paths["wall_art_2"], roughness=0.55),
    }

    # 1. Sculpted Wet Street, Curbs, Storm Drains, Tree Pits, Alley & Distant Skyline Ring!
    _build_sculpted_street_and_alley(mats, col_street)
    _build_distant_skyline_ring(mats, col_arch)

    # 2. Build All Molded Architectural Buildings from Spec
    buildings_meta = {}
    for b_cfg in spec.get("buildings") or []:
        bmats = dict(mats)
        if b_cfg.get("exterior_mat") in mats:
            bmats["exterior"] = mats[b_cfg["exterior_mat"]]
        if b_cfg.get("awning_mat") in mats:
            bmats["awning"] = mats[b_cfg["awning_mat"]]
        if b_cfg.get("interior_mat") in mats:
            bmats["interior"] = mats[b_cfg["interior_mat"]]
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

    # 3. Overhead Catenary Warm Edison String Lights across the Brick Alley & Storefront!
    for sl in spec.get("string_lights") or []:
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

    # 4. Real Botanical Branching Street Trees + Creeping Wall Ivy!
    bark_mat = foliage_gn.build_bark_material(style_mode=style_mode)
    leaf_mat = foliage_gn.build_leaf_material(gfx_paths["leaf_sprig"], style_mode=style_mode)
    for t_cfg in spec.get("trees") or []:
        foliage_gn.build_botanical_tree(
            name=t_cfg["name"],
            location=tuple(t_cfg["location"]),
            height=float(t_cfg.get("height", 24.0)),
            bark_mat=bark_mat,
            leaf_mat=leaf_mat,
            collection=col_foliage,
            seed=int(t_cfg.get("seed", 7)),
        )
    for iv in spec.get("ivy") or []:
        foliage_gn.scatter_wall_ivy(
            name=iv["name"],
            wall_origin=tuple(iv["origin"]),
            wall_normal=tuple(iv["normal"]),
            width=float(iv.get("width", 7.0)),
            height=float(iv.get("height", 16.0)),
            leaf_mat=leaf_mat,
            collection=col_foliage,
            count=int(iv.get("count", 90)),
            seed=int(iv.get("seed", 17)),
        )

    # 5. Place Dense Real CC0 Poly Haven Photogrammetry Models & Local Props!
    lib = _AssetLibrary(col_props)
    placed_props = 0
    for p_cfg in spec.get("props") or []:
        ob = lib.place(
            asset_id=p_cfg["asset"],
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

    # 6. Warm Interior Woven Floor Rugs & Practical Lights!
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
        gr.finalize(col_props)

    for lt in spec.get("lights") or []:
        if lt.get("type") == "spot":
            _add_spot_light(
                lt["name"],
                tuple(lt["location"]),
                tuple(lt["target"]),
                energy=float(lt.get("energy", 350.0)),
                color=tuple(lt.get("color", (1.0, 0.78, 0.44))),
                spot_deg=float(lt.get("spot_deg", 62.0)),
                collection=col_lights,
            )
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

    # 7. Render Every Curated Camera Station at 1080p Cycles OptiX!
    rendered_paths = {}
    for view in spec.get("views") or []:
        vname = view["name"]
        cam_d = bpy.data.cameras.new(f"Cam_{vname}")
        cam_d.lens_unit = "FOV"
        cam_d.angle = math.radians(float(view.get("fov", 48.0)))
        cam_d.clip_start = 0.2
        cam_d.clip_end = 1500.0
        if view.get("dof_fstop") and style_mode == "cinema_blender":
            cam_d.dof.use_dof = True
            cam_d.dof.aperture_fstop = float(view["dof_fstop"])
            cam_d.dof.focus_distance = (Vector(view["target"]) - Vector(view["at"])).length
        cam_o = bpy.data.objects.new(f"Cam_{vname}", cam_d)
        cam_o.location = tuple(view["at"])
        direction = Vector(view["target"]) - Vector(view["at"])
        cam_o.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(cam_o)
        scene.camera = cam_o

        out_png = os.path.join(renders_dir, f"{vname}.png")
        scene.render.filepath = out_png
        bpy.ops.render.render(write_still=True)
        rendered_paths[vname] = out_png

    summary = {
        "status": "pass",
        "name": name,
        "style_mode": style_mode,
        "blend": blend_path.replace("\\", "/"),
        "placed_props": placed_props,
        "renders": {k: v.replace("\\", "/") for k, v in rendered_paths.items()},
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
    build_and_render_scene(spec)
