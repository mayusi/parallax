"""rbx_lookdev.py — how a built asset is SHOWN to the owner (the 3D crafts plan, S0; board card macm).

The owner judges 3D in Blender itself, in Material Preview under its default forest HDRI ("the pictures don't do it
enough justice"). Every full build's .blend is saved dressed for that:
  owner_view()      every 3D viewport opens in Material Preview, forest HDRI, scene lights and world off (his view);
  light_rig(...)    a world + light that are a ROBLOX LOOK: a place's Lighting (kit/blender/roblox_looks.json, read from
                    his place in Studio) mapped to EEVEE;
  dress(scene, game) his view + two more scenes of the same file, "Roblox look - day" / "- as read" (the build's meshes
                    linked, each with its own Roblox look): the Scene list -> a Roblox look, then Z -> Rendered. The
                    build's own scene is never changed; undo() after the save removes the two scenes.

Roblox Lighting -> Blender, approximate (the owner's eye calibrates SUN_PER_BRIGHTNESS and MOON_SHARE):
  the key light: the place's MOON when its sun is below the horizon (Roblox's own GetMoonDirection), else its sun;
    a "day" variant puts a midday sun at DAY_ELEVATION instead (not measured: the place's clock is never changed);
  strength = Brightness * SUN_PER_BRIGHTNESS (* MOON_SHARE for the moon) * 2^ExposureCompensation;
  colour = white tinted halfway to ColorShift_Top (the hue on surfaces facing the sun or moon);
  softness: ShadowSoftness -> the light's angle;
  the sky light: a gradient, ground = Ambient, horizon = OutdoorAmbient, zenith = OutdoorAmbient tinted by
    ColorShift_Top, at strength (0.5 + 0.5 * EnvironmentDiffuseScale) * 2^ExposureCompensation;
  Roblox axes (Y up, -Z front) -> Blender (Z up, front +Y): (x, y, z) -> (x, -z, y).
  Not carried: bloom, colour grading, atmosphere haze, sun rays, depth of field, the skybox picture.
"""

import json
import math
import os

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
LOOKS = os.path.join(HERE, "roblox_looks.json")
SUN_PER_BRIGHTNESS = 3.5   # Blender sun W/m2 per unit of Roblox Brightness (AgX view; assumed, not measured)
MOON_SHARE = 0.15          # the moon's light against the sun's at the same Brightness (assumed, not measured)
DAY_ELEVATION = 50.0       # the "day" variant's sun height, degrees (assumed)
DEFAULT_PRESET = "Default"   # a typical daylight place: the light for every piece no game preset names
OWNER_HDRI = "forest.exr"  # Blender's default Material Preview world, the owner's own view


def srgb_to_linear(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def lin3(rgb):
    return [srgb_to_linear(float(v)) for v in rgb]


def presets():
    with open(LOOKS, encoding="utf-8") as fh:
        return {k: v for k, v in json.load(fh).items() if not k.startswith("_")}


_CAL = []   # (read once a process: a build never mixes two calibrations, nor a half-written file's)


def _has_transform(name):
    """is this colour curve in this Blender (the view transforms come from its colour configuration)"""
    try:
        vs = bpy.context.scene.view_settings
    except AttributeError:
        return True
    was = vs.view_transform
    try:
        vs.view_transform = name
        vs.view_transform = was
        return True
    except TypeError:
        return False


def calibration():
    """the rig FITTED to Roblox Studio (roblox_looks.json "_calibration", written by kit/tools/studio_calibrate.py fit
    from a grey sphere shot in Studio under several Lighting states) -> its numbers, or None (the assumed rig below).
    None too when this Blender lacks the fitted colour curve: the numbers were solved under it, and under another
    curve they are several grey levels off (review 2026-11-18) - the assumed rig is then used, and said"""
    if not _CAL:
        cal = None
        try:
            with open(LOOKS, encoding="utf-8") as fh:
                cal = json.load(fh).get("_calibration")
        except (OSError, ValueError):
            cal = None
        need = ("view_transform", "sun_per_brightness", "ambient_strength", "sky_strength", "sky_colour")
        if not (isinstance(cal, dict) and all(k in cal for k in need)):
            cal = None
        elif not _has_transform(cal["view_transform"]):
            print(f"[rbx_lookdev] this Blender has no '{cal['view_transform']}' colour curve: the ASSUMED Roblox "
                  "look is used, not the one fitted to Studio")
            cal = None
        _CAL.append(cal)
    return _CAL[0]


def roblox_view(scene):
    """the picture's colour curve of a Roblox look: the fitted one (Roblox squeezes bright light; AgX and Standard
    fit it worse - measured), else the scene's own. -> restore(): puts the scene's curve AND look back"""
    vs = scene.view_settings
    was, look = vs.view_transform, vs.look
    cal = calibration()
    if cal:
        vs.view_transform = cal["view_transform"]
        vs.look = "None"

    def restore():
        vs.view_transform = was
        try:
            vs.look = look
        except TypeError:
            pass

    return restore


def preset_for(game):
    """the place's look for a game (its own preset when there is one), else the default preset"""
    ps = presets()
    return (game if game in ps else DEFAULT_PRESET), ps.get(game) or ps[DEFAULT_PRESET]


def game_of_build():
    """the game a build is for, from KIT_BUILD (games/<Name>/build), else None (the kit home)"""
    kb = (os.environ.get("KIT_BUILD") or "").replace("\\", "/").rstrip("/")
    parts = kb.split("/")
    if len(parts) >= 3 and parts[-1] == "build" and parts[-3] == "games":
        return parts[-2]
    return None


def to_blender(v):
    return Vector((v[0], -v[2], v[1]))


def fitted_light(p, cal, variant="as_read"):
    """THE fitted rule - one formula, used by the rig (calibrated_rig) and by the fit that solved its numbers
    (kit/blender/studio_fit.py), so the two can never drift apart: a place's Lighting `p` and the fitted numbers
    `cal` -> (direction TO the key light in Blender space, its strength W/m2, the world's even colour (linear RGB),
    what the key is). Measured 2026-11-18 on a grey sphere in Studio:
      by day the sun, white, Brightness x sun_per_brightness;
      at night the moon at moon_share of that, plus the night sky's light along the moon (EnvironmentDiffuseScale x
        night_sky_key - the default night sky is bright toward the moon, near black away); no key light when the moon
        is below the ground too;
      the world: the larger of Ambient and OutdoorAmbient x ambient_strength, plus EnvironmentDiffuseScale x the
        default sky's colour x sky_strength (x night_sky at night); everything x 2^ExposureCompensation."""
    gain = 2.0 ** float(p.get("ExposureCompensation", 0.0))
    eds = float(p.get("EnvironmentDiffuseScale", 0.0))
    sun_power = float(p.get("Brightness", 2.0)) * float(cal["sun_per_brightness"]) * gain
    night = False
    if variant == "day":
        e = math.radians(DAY_ELEVATION)
        d = Vector((-0.55, 0.83, 0.0)).normalized() * math.cos(e) + Vector((0, 0, math.sin(e)))
        energy, what = sun_power, f"a midday sun at {DAY_ELEVATION:g} deg (assumed)"
    else:
        d = to_blender(p.get("SunDirection") or (0.0, 1.0, 0.0))
        if d.z > 0.02:
            energy, what = sun_power, "the place's sun (as read)"
        else:
            night = True
            d = to_blender(p.get("MoonDirection") or (0.0, 1.0, 0.0))
            if d.z <= 0.0:
                energy, what = 0.0, "no key light (the sun and the moon are both below the horizon)"
            else:
                energy = sun_power * float(cal.get("moon_share", MOON_SHARE)) + eds * float(
                    cal.get("night_sky_key", 0.0)) * gain
                what = "the place's moon and the night sky round it (as read)"
    amb = [max(a, b) for a, b in zip(lin3(p.get("Ambient", (0, 0, 0))), lin3(p.get("OutdoorAmbient", (0, 0, 0))))]
    sky = eds * float(cal["sky_strength"]) * (float(cal.get("night_sky", 1.0)) if night else 1.0)
    col = [(a * float(cal["ambient_strength"]) + sky * float(c)) * gain for a, c in zip(amb, cal["sky_colour"])]
    return d.normalized(), energy, col, what


def key_light(p, variant):
    """(direction TO the light in Blender space, strength, what it is)"""
    gain = 2.0 ** float(p.get("ExposureCompensation", 0.0))
    cal = calibration()
    if cal:
        d, energy, _, what = fitted_light(p, cal, variant)
        return d, energy, what
    base = float(p.get("Brightness", 2.0)) * SUN_PER_BRIGHTNESS * gain
    if variant == "day":
        e = math.radians(DAY_ELEVATION)
        d = Vector((-0.55, 0.83, 0.0)).normalized() * math.cos(e) + Vector((0, 0, math.sin(e)))
        return d.normalized(), base, f"a midday sun at {DAY_ELEVATION:g} deg (assumed)"
    sun = to_blender(p.get("SunDirection") or (0.0, 1.0, 0.0))
    if sun.z > 0.02:
        return sun.normalized(), base, "the place's sun (as read)"
    moon = to_blender(p.get("MoonDirection") or (0.0, 1.0, 0.0))
    return moon.normalized(), base * MOON_SHARE, "the place's moon (as read; its sun is below the horizon)"


def light_rig(scene, name, p, variant="as_read"):
    """a world + key light for the preset -> (made datablocks, label); the scene's world is set to it. FITTED to
    Studio when roblox_looks.json has a "_calibration" (calibrated_rig), else the assumed mapping below"""
    if calibration():
        return calibrated_rig(scene, name, p, variant)
    made = []
    tint = [min(1.0, c) for c in lin3(p.get("ColorShift_Top", (255, 255, 255)))]
    peak = max(tint) or 1.0
    tint = [c / peak for c in tint]
    colour = [1.0 + 0.5 * (c - 1.0) for c in tint]
    d, strength, what = key_light(p, variant)
    light = bpy.data.lights.new("Roblox key light", "SUN")
    light.energy = strength
    light.color = colour
    light.angle = math.radians(1.0 + 30.0 * float(p.get("ShadowSoftness", 0.2)))
    if hasattr(light, "use_shadow"):
        light.use_shadow = True
    obj = bpy.data.objects.new("Roblox key light", light)
    scene.collection.objects.link(obj)
    obj.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
    made += [obj, light]
    label = f"Roblox look: {name}" + (" (day)" if variant == "day" else "")
    world = bpy.data.worlds.new(label)
    if hasattr(world, "use_nodes") and not world.node_tree:
        world.use_nodes = True
    nt = world.node_tree
    bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None) or nt.nodes.new("ShaderNodeBackground")
    out = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None) or nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    rng = nt.nodes.new("ShaderNodeMapRange")
    rng.inputs["From Min"].default_value, rng.inputs["From Max"].default_value = -1.0, 1.0
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ground, horizon = lin3(p.get("Ambient", (0, 0, 0))), lin3(p.get("OutdoorAmbient", (127, 127, 127)))
    zenith = [h * (0.5 + 0.5 * t) for h, t in zip(horizon, tint)]
    els = ramp.color_ramp.elements
    els[0].position, els[0].color = 0.0, (*ground, 1.0)
    els[1].position, els[1].color = 1.0, (*zenith, 1.0)
    mid = els.new(0.5)
    mid.color = (*horizon, 1.0)
    nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], rng.inputs["Value"])
    nt.links.new(rng.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    gain = 2.0 ** float(p.get("ExposureCompensation", 0.0))
    bg.inputs["Strength"].default_value = (0.5 + 0.5 * float(p.get("EnvironmentDiffuseScale", 1.0))) * gain
    scene.world = world
    made.append(world)
    return made, f"{label} — key: {what}, {strength:.1f} W/m2"


def calibrated_rig(scene, name, p, variant="as_read"):
    """the rig as Studio was MEASURED to light a grey sphere (2026-11-18, kit/tools/studio_calibrate.py):
      the sun white (ColorShift_Top black or white changed nothing), Brightness x sun_per_brightness x 2^Exposure;
      the ambient ONE even colour - the larger of Ambient and OutdoorAmbient (either alone lit it the same, both
        together no more) x ambient_strength - plus the sky's own light (EnvironmentDiffuseScale x its colour x its
        strength), all x 2^Exposure; at night the moon (Brightness x the sun's number x moon_share) plus the night
        sky's light along the moon (EnvironmentDiffuseScale x night_sky_key), and the sky's even glow at night_sky of
        its daylight. The sky is Roblox's DEFAULT sky's: a place's own Sky was not measured. Call
        roblox_view(scene) for the fitted colour curve.
    -> (made datablocks, label)"""
    cal = calibration()
    made = []
    d, strength, col, what = fitted_light(p, cal, variant)
    light = bpy.data.lights.new("Roblox key light", "SUN")
    light.energy = strength
    light.color = (1.0, 1.0, 1.0)
    light.angle = math.radians(1.0 + 30.0 * float(p.get("ShadowSoftness", 0.2)))
    if hasattr(light, "use_shadow"):
        light.use_shadow = True
    obj = bpy.data.objects.new("Roblox key light", light)
    scene.collection.objects.link(obj)
    obj.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
    made += [obj, light]
    label = f"Roblox look: {name}" + (" (day)" if variant == "day" else "") + " (fitted to Studio)"
    world = bpy.data.worlds.new(label)
    if hasattr(world, "use_nodes") and not world.node_tree:
        world.use_nodes = True
    nt = world.node_tree
    bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None) or nt.nodes.new("ShaderNodeBackground")
    out = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None) or nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    bg.inputs["Color"].default_value = (*col, 1.0)
    bg.inputs["Strength"].default_value = 1.0
    scene.world = world
    made.append(world)
    return made, f"{label} — key: {what}, {strength:.1f} W/m2"


def eevee(scene, samples=32):
    scene.render.engine = "BLENDER_EEVEE"
    ev = scene.eevee
    for attr, val in (("taa_render_samples", samples), ("use_raytracing", True), ("use_shadows", True)):
        if hasattr(ev, attr):
            try:
                setattr(ev, attr, val)
            except (AttributeError, TypeError):
                pass


def owner_view(hdri=OWNER_HDRI):
    """every 3D viewport of the saved file: Material Preview under the forest HDRI, scene lights/world off (Rendered
    mode keeps them on: Z -> Rendered shows the Roblox look) -> how many viewports were set"""
    n = 0
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            for space in area.spaces:
                if space.type != "VIEW_3D":
                    continue
                sh = space.shading
                sh.type = "MATERIAL"
                for attr, val in (("use_scene_lights", False), ("use_scene_world", False),
                                  ("use_scene_lights_render", True), ("use_scene_world_render", True)):
                    if hasattr(sh, attr):
                        setattr(sh, attr, val)
                try:
                    sh.studio_light = hdri
                except (TypeError, ValueError):
                    pass
                n += 1
    return n


def dress(scene, game=None):
    """the saved .blend's look for the owner: his view in every viewport, and the game's Roblox look as TWO more
    scenes of the same file ("Roblox look - day", "Roblox look - as read": the build's own meshes LINKED, each with its
    world, its light and EEVEE). The build's own scene keeps its world, engine and lights untouched, so every tool that
    opens the .blend (kit look closeup / lookdev / edges / zebra, game_fidelity, kit optimize) renders it as before.
    The owner: the Scene list at the top -> a Roblox look, then Z -> Rendered.
    Returns (undo, facts): undo() removes the two scenes and what they made."""
    name, p = preset_for(game)
    first = "as_read" if game == name else "day"   # (a kit-home piece: the place's light at midday comes first)
    meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_render]
    looks, made, labels = [], [], {}
    for variant in (first, "day" if first == "as_read" else "as_read"):
        look = bpy.data.scenes.new("Roblox look - " + ("day" if variant == "day" else "as read"))
        for o in meshes:
            look.collection.objects.link(o)
        made_, labels[variant] = light_rig(look, name, p, variant)
        eevee(look)
        look.view_settings.view_transform = scene.view_settings.view_transform
        roblox_view(look)                           # (the fitted colour curve, when there is one)
        looks.append(look)
        made += made_
    views = owner_view()

    def undo():
        for d in made:
            try:
                if isinstance(d, bpy.types.Object):
                    bpy.data.objects.remove(d, do_unlink=True)
                elif isinstance(d, bpy.types.Light):
                    bpy.data.lights.remove(d)
                elif isinstance(d, bpy.types.World):
                    bpy.data.worlds.remove(d)
            except ReferenceError:
                pass
        for lk in looks:
            try:
                bpy.data.scenes.remove(lk)
            except ReferenceError:
                pass

    return undo, {"roblox_look": labels[first], "roblox_looks": [lk.name for lk in looks], "preset": name,
                  "owner_view": f"Material Preview, {OWNER_HDRI}", "viewports": views, "source": p.get("source")}


# ---------------------------------------------------------------------------
# Marmoset-Grade AgX HDRI Studio Lookdev Rig (Tier 0-1 CPU Local, Zero Cloud)
# ---------------------------------------------------------------------------

STUDIO_HDRI_PRESETS = {
    "studio_hdri": {
        "label": "Studio HDRI (Neutral Product Lookdev)",
        "hdri_candidates": ("studio.exr", "interior.exr", "city.exr"),
        "hdri_rotation_deg": 35.0,
        "world_strength": 1.15,
        "agx_looks": ("AgX - Medium High Contrast", "AgX - Punchy", "None"),
        "backdrop_horizon": (0.048, 0.052, 0.062),
        "backdrop_zenith": (0.018, 0.021, 0.028),
        "backdrop_strength": 1.0,
        "floor_color": (0.032, 0.035, 0.042),
        "lights": (
            # Soft warm-neutral key softbox + crisp cool studio rim
            {"name": "Lookdev_Key_Warm", "dir": (1.4, -1.6, 1.5), "energy": 28.0, "color": (1.0, 0.96, 0.90), "size": 1.4, "size_y": 0.9},
            {"name": "Lookdev_Rim_Cool", "dir": (-1.5, 1.4, 1.15), "energy": 22.0, "color": (0.76, 0.88, 1.0), "size": 1.1, "size_y": 0.55},
        ),
    },
    "forest_hdri": {
        "label": "Forest HDRI (Natural PBR Material Preview)",
        "hdri_candidates": ("forest.exr", "courtyard.exr", "studio.exr"),
        "hdri_rotation_deg": 20.0,
        "world_strength": 1.10,
        "agx_looks": ("AgX - Medium High Contrast", "AgX - Base Contrast", "None"),
        "backdrop_horizon": (0.042, 0.050, 0.058),
        "backdrop_zenith": (0.018, 0.024, 0.032),
        "backdrop_strength": 1.0,
        "floor_color": (0.030, 0.035, 0.038),
        "lights": (
            {"name": "Lookdev_Sun_Rim", "dir": (1.3, -1.3, 1.8), "energy": 18.0, "color": (1.0, 0.95, 0.86), "size": 1.2, "size_y": 1.2},
            {"name": "Lookdev_Sky_Fill", "dir": (-1.6, 1.2, 1.1), "energy": 12.0, "color": (0.72, 0.86, 1.0), "size": 1.6, "size_y": 0.8},
        ),
    },
    "dark_showcase": {
        "label": "Dark Showcase (Marmoset Hero Turntable)",
        "hdri_candidates": ("studio.exr", "city.exr", "interior.exr"),
        "hdri_rotation_deg": 62.0,
        "world_strength": 0.78,
        "agx_looks": ("AgX - High Contrast", "AgX - Medium High Contrast", "AgX - Punchy", "None"),
        "backdrop_horizon": (0.020, 0.023, 0.031),
        "backdrop_zenith": (0.006, 0.008, 0.013),
        "backdrop_strength": 1.0,
        "floor_color": (0.014, 0.016, 0.021),
        "lights": (
            # Dramatic warm hero key + crisp cool electric-slate rim + low subtle bounce
            {"name": "Lookdev_Hero_Key", "dir": (1.35, -1.55, 1.35), "energy": 52.0, "color": (1.0, 0.91, 0.78), "size": 1.05, "size_y": 0.70},
            {"name": "Lookdev_Hero_Rim", "dir": (-1.45, 1.35, 1.10), "energy": 44.0, "color": (0.56, 0.78, 1.0), "size": 0.90, "size_y": 0.45},
            {"name": "Lookdev_Hero_Kick", "dir": (-1.35, -1.10, 0.45), "energy": 11.0, "color": (0.82, 0.88, 0.98), "size": 1.25, "size_y": 0.65},
        ),
    },
}


def find_builtin_hdri(filename):
    """Locate a Blender built-in studiolight world HDRI EXR file on disk, or return None."""
    roots = []
    try:
        for scope in ("LOCAL", "SYSTEM", "USER"):
            rp = bpy.utils.resource_path(scope)
            if rp:
                roots.append(rp)
    except Exception:
        pass
    try:
        bin_path = getattr(bpy.app, "binary_path", "") or ""
        if bin_path:
            bdir = os.path.dirname(os.path.abspath(bin_path))
            ver = getattr(bpy.app, "version", (5, 2, 0))
            roots.append(os.path.join(bdir, f"{ver[0]}.{ver[1]}"))
            roots.append(bdir)
    except Exception:
        pass

    seen = set()
    for root in roots:
        if not root or root in seen:
            continue
        seen.add(root)
        cand = os.path.join(root, "datafiles", "studiolights", "world", filename)
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return None


def _apply_agx_color_management(scene, preferred_looks, exposure=0.0):
    """Configure AgX tone mapping and contrast look gracefully across Blender 4.x / 5.2."""
    vs = scene.view_settings
    for tfm in ("AgX", "Filmic", "Standard"):
        if _has_transform(tfm):
            try:
                vs.view_transform = tfm
                break
            except TypeError:
                continue

    for lk in preferred_looks:
        try:
            vs.look = lk
            break
        except TypeError:
            continue

    try:
        vs.exposure = float(exposure)
    except Exception:
        pass
    try:
        vs.gamma = 1.0
    except Exception:
        pass


def _build_procedural_softbox_world(nt, env_bg, rot_rad=0.0):
    """Build a pure-procedural 3-softbox studio HDRI world shader (zero external files)."""
    nodes = nt.nodes
    links = nt.links

    tc = nodes.new("ShaderNodeTexCoord")
    tc.location = (-980, 120)
    mapping = nodes.new("ShaderNodeMapping")
    mapping.location = (-780, 120)
    mapping.inputs["Rotation"].default_value = (0.0, 0.0, float(rot_rad))
    links.new(tc.outputs["Generated"], mapping.inputs["Vector"])

    # Normalize direction vector
    norm = nodes.new("ShaderNodeVectorMath")
    norm.location = (-580, 120)
    norm.operation = "NORMALIZE"
    links.new(mapping.outputs["Vector"], norm.inputs[0])

    def _softbox_lobe(y_loc, direction, sharpness, color_rgb, intensity):
        d = Vector(direction).normalized()
        dot = nodes.new("ShaderNodeVectorMath")
        dot.location = (-380, y_loc)
        dot.operation = "DOT_PRODUCT"
        dot.inputs[1].default_value = (d.x, d.y, d.z)
        links.new(norm.outputs["Vector"], dot.inputs[0])

        mr = nodes.new("ShaderNodeMapRange")
        mr.location = (-200, y_loc)
        mr.clamp = True
        mr.inputs["From Min"].default_value = max(0.0, 1.0 - float(sharpness))
        mr.inputs["From Max"].default_value = 1.0
        mr.inputs["To Min"].default_value = 0.0
        mr.inputs["To Max"].default_value = float(intensity)
        links.new(dot.outputs["Value"], mr.inputs["Value"])

        col = nodes.new("ShaderNodeMix")
        col.data_type = "RGBA"
        col.location = (-20, y_loc)
        col.inputs["A"].default_value = (0.0, 0.0, 0.0, 1.0)
        col.inputs["B"].default_value = (*color_rgb, 1.0)
        links.new(mr.outputs["Result"], col.inputs["Factor"])
        return col.outputs["Result"]

    # 3 studio softboxes: warm top-right key, cool back-left strip, neutral overhead cyclorama fill
    s1 = _softbox_lobe(340, (0.65, -0.55, 0.55), 0.32, (1.0, 0.94, 0.84), 1.0)
    s2 = _softbox_lobe(120, (-0.70, 0.55, 0.45), 0.28, (0.68, 0.84, 1.0), 0.92)
    s3 = _softbox_lobe(-100, (0.0, 0.15, 0.98), 0.55, (0.42, 0.44, 0.48), 0.65)

    add1 = nodes.new("ShaderNodeMix")
    add1.data_type = "RGBA"
    add1.blend_type = "ADD"
    add1.location = (180, 220)
    add1.inputs["Factor"].default_value = 1.0
    links.new(s1, add1.inputs["A"])
    links.new(s2, add1.inputs["B"])

    add2 = nodes.new("ShaderNodeMix")
    add2.data_type = "RGBA"
    add2.blend_type = "ADD"
    add2.location = (360, 140)
    add2.inputs["Factor"].default_value = 1.0
    links.new(add1.outputs["Result"], add2.inputs["A"])
    links.new(s3, add2.inputs["B"])

    # Add subtle neutral ambient floor/cyclorama base so dark metals never clip to dead black
    add_base = nodes.new("ShaderNodeMix")
    add_base.data_type = "RGBA"
    add_base.blend_type = "ADD"
    add_base.location = (520, 140)
    add_base.inputs["Factor"].default_value = 1.0
    add_base.inputs["B"].default_value = (0.09, 0.095, 0.11, 1.0)
    links.new(add2.outputs["Result"], add_base.inputs["A"])
    links.new(add_base.outputs["Result"], env_bg.inputs["Color"])


def _build_camera_gradient_bg(nt, horizon_rgb, zenith_rgb, strength=1.0):
    """Create a smooth subtle studio gradient Background shader visible to camera rays only."""
    nodes = nt.nodes
    links = nt.links

    tc = nodes.new("ShaderNodeTexCoord")
    tc.location = (-680, -340)
    sep = nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-480, -340)
    links.new(tc.outputs["Generated"], sep.inputs["Vector"])

    mr = nodes.new("ShaderNodeMapRange")
    mr.location = (-280, -340)
    mr.clamp = True
    mr.inputs["From Min"].default_value = -0.15
    mr.inputs["From Max"].default_value = 0.75
    links.new(sep.outputs["Z"], mr.inputs["Value"])

    mix_col = nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.location = (-60, -340)
    mix_col.inputs["A"].default_value = (*horizon_rgb, 1.0)
    mix_col.inputs["B"].default_value = (*zenith_rgb, 1.0)
    links.new(mr.outputs["Result"], mix_col.inputs["Factor"])

    cam_bg = nodes.new("ShaderNodeBackground")
    cam_bg.location = (180, -340)
    cam_bg.inputs["Strength"].default_value = float(strength)
    links.new(mix_col.outputs["Result"], cam_bg.inputs["Color"])
    return cam_bg


def _create_studio_area_light(scene, name, location, target, energy, color, size=1.0, size_y=0.6):
    """Create and aim a softbox Area light inside ``scene``."""
    ld = bpy.data.lights.new(name=name, type="AREA")
    ld.shape = "RECTANGLE"
    ld.size = float(size)
    ld.size_y = float(size_y)
    ld.energy = float(energy)
    ld.color = tuple(float(c) for c in color[:3])
    if hasattr(ld, "use_shadow"):
        ld.use_shadow = True
    obj = bpy.data.objects.new(name=name, object_data=ld)
    scene.collection.objects.link(obj)
    obj.location = Vector(location)
    direction = Vector(target) - Vector(location)
    if direction.length > 1e-6:
        obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    obj["rbx_lookdev_rig"] = True
    return obj


def _create_turntable_floor(scene, floor_z=0.0, radius=4.5, floor_color=(0.025, 0.028, 0.035), shadow_catcher=True):
    """Create a smooth circular matte shadow-catching studio turntable floor at ``z = floor_z``."""
    import bmesh  # noqa: PLC0415

    mesh = bpy.data.meshes.new("Lookdev_Studio_Floor_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_circle(bm, cap_ends=True, cap_tris=False, segments=64, radius=float(radius))
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Lookdev_Studio_Floor", mesh)
    scene.collection.objects.link(obj)
    obj.location = (0.0, 0.0, float(floor_z))
    obj["rbx_lookdev_rig"] = True

    mat = bpy.data.materials.new("Lookdev_Studio_Floor_Mat")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (*floor_color[:3], 1.0)
        bsdf.inputs["Roughness"].default_value = 0.78
        if "Metallic" in bsdf.inputs:
            bsdf.inputs["Metallic"].default_value = 0.0
        for sock_name in ("Specular IOR Level", "Specular"):
            if sock_name in bsdf.inputs:
                bsdf.inputs[sock_name].default_value = 0.25
                break
    obj.data.materials.append(mat)

    if shadow_catcher and hasattr(obj, "is_shadow_catcher"):
        obj.is_shadow_catcher = True
    return obj


def _clear_existing_studio_rig(scene):
    """Remove previously created ``setup_studio_hdri_rig`` lights and floor objects from ``scene``."""
    to_remove = [o for o in list(scene.objects) if o.get("rbx_lookdev_rig")]
    for obj in to_remove:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and getattr(data, "users", 0) == 0:
            if isinstance(data, bpy.types.Light):
                bpy.data.lights.remove(data)
            elif isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)


def setup_studio_hdri_rig(
    scene,
    preset="studio_hdri",
    exposure=0.0,
    bg_strength=1.0,
    turntable_floor=True,
    floor_z=0.0,
    hdri_rotation_deg=None,
    target_radius=0.35,
    camera_backdrop=True,
    force_procedural=False,
):
    """Configure a Marmoset-grade AgX HDRI studio lookdev rig in Blender (Tier 0-1 CPU local).

    Automatically locates Blender's built-in studiolights world EXRs (``studio.exr``,
    ``forest.exr``, ``interior.exr``, ``city.exr``) and wires:
      - ``ShaderNodeTexCoord`` -> ``ShaderNodeMapping`` (Z rotation) -> ``ShaderNodeTexEnvironment``
        (with automatic pure-procedural 3-softbox studio HDRI fallback if no EXR is found)
      - ``ShaderNodeLightPath (Is Camera Ray)`` studio gradient backdrop so metals reflect the full
        HDRI cleanly while the camera sees a seamless neutral/dark studio sweep
      - Calibrated warm/cool studio softbox Area lights scaled to ``target_radius``
      - **AgX** tone mapping (``AgX - Medium High Contrast`` / ``AgX - High Contrast``)
      - Optional smooth circular matte shadow-catcher turntable floor at ``z = floor_z``

    Presets:
      - ``"studio_hdri"``: clean neutral product-render reflections (``studio.exr``)
      - ``"forest_hdri"``: natural outdoor PBR lookdev matching Blender Material Preview (``forest.exr``)
      - ``"dark_showcase"``: high-contrast Marmoset-style hero turntable with warm key + cool rim

    Returns a metadata dict describing the active world, HDRI path/source, color management,
    created lights, and floor object.
    """
    key = str(preset or "studio_hdri").strip().lower()
    if key not in STUDIO_HDRI_PRESETS:
        raise ValueError(
            f"Unknown studio lookdev preset {preset!r}; expected one of: {', '.join(STUDIO_HDRI_PRESETS.keys())}"
        )
    cfg = STUDIO_HDRI_PRESETS[key]
    _clear_existing_studio_rig(scene)

    rot_deg = float(cfg["hdri_rotation_deg"] if hdri_rotation_deg is None else hdri_rotation_deg)
    rot_rad = math.radians(rot_deg)
    world_strength = float(cfg["world_strength"]) * float(bg_strength)

    # Locate built-in Blender HDRI EXR (unless procedural fallback explicitly requested)
    hdri_path = None
    if not force_procedural:
        for fname in cfg["hdri_candidates"]:
            found = find_builtin_hdri(fname)
            if found:
                hdri_path = found
                break

    world = bpy.data.worlds.new(f"Lookdev_{key}")
    if hasattr(world, "use_nodes") and not world.node_tree:
        world.use_nodes = True
    nt = world.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputWorld")
    out.location = (940, 0)
    env_bg = nodes.new("ShaderNodeBackground")
    env_bg.location = (420, 140)
    env_bg.inputs["Strength"].default_value = world_strength

    if hdri_path is not None:
        tc = nodes.new("ShaderNodeTexCoord")
        tc.location = (-560, 140)
        mapping = nodes.new("ShaderNodeMapping")
        mapping.location = (-340, 140)
        mapping.inputs["Rotation"].default_value = (0.0, 0.0, rot_rad)
        links.new(tc.outputs["Generated"], mapping.inputs["Vector"])

        env_tex = nodes.new("ShaderNodeTexEnvironment")
        env_tex.location = (-60, 140)
        env_tex.image = bpy.data.images.load(hdri_path, check_existing=True)
        links.new(mapping.outputs["Vector"], env_tex.inputs["Vector"])
        links.new(env_tex.outputs["Color"], env_bg.inputs["Color"])
        hdri_source = "builtin_exr"
    else:
        _build_procedural_softbox_world(nt, env_bg, rot_rad=rot_rad)
        hdri_source = "procedural_softbox"

    if camera_backdrop:
        cam_bg = _build_camera_gradient_bg(
            nt,
            horizon_rgb=cfg["backdrop_horizon"],
            zenith_rgb=cfg["backdrop_zenith"],
            strength=float(cfg["backdrop_strength"]),
        )
        lp = nodes.new("ShaderNodeLightPath")
        lp.location = (420, 380)
        mix_sh = nodes.new("ShaderNodeMixShader")
        mix_sh.location = (700, 40)
        links.new(lp.outputs["Is Camera Ray"], mix_sh.inputs["Fac"])
        links.new(env_bg.outputs["Background"], mix_sh.inputs[1])
        links.new(cam_bg.outputs["Background"], mix_sh.inputs[2])
        links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    else:
        links.new(env_bg.outputs["Background"], out.inputs["Surface"])

    scene.world = world

    # Configure AgX color management
    _apply_agx_color_management(scene, cfg["agx_looks"], exposure=exposure)

    # Create subtle studio rim/key area softboxes scaled around target_radius
    rad = max(0.10, float(target_radius))
    dist_scale = rad / 0.35
    energy_scale = dist_scale * dist_scale
    target = (0.0, 0.0, float(floor_z) + rad * 0.45)

    light_objs = []
    for lspec in cfg["lights"]:
        dx, dy, dz = lspec["dir"]
        loc = (dx * dist_scale, dy * dist_scale, float(floor_z) + dz * dist_scale)
        lo = _create_studio_area_light(
            scene,
            name=lspec["name"],
            location=loc,
            target=target,
            energy=float(lspec["energy"]) * energy_scale,
            color=lspec["color"],
            size=float(lspec["size"]) * dist_scale,
            size_y=float(lspec["size_y"]) * dist_scale,
        )
        light_objs.append(lo)

    floor_obj = None
    if turntable_floor:
        floor_obj = _create_turntable_floor(
            scene,
            floor_z=float(floor_z),
            radius=max(3.5, rad * 16.0),
            floor_color=cfg["floor_color"],
            shadow_catcher=True,
        )

    created_objs = list(light_objs) + ([floor_obj] if floor_obj is not None else [])
    return {
        "preset": key,
        "label": cfg["label"],
        "hdri_path": hdri_path,
        "hdri_source": hdri_source,
        "hdri_rotation_deg": rot_deg,
        "world_name": world.name,
        "view_transform": scene.view_settings.view_transform,
        "look": scene.view_settings.look,
        "exposure": float(scene.view_settings.exposure),
        "bg_strength": float(bg_strength),
        "lights": [o.name for o in light_objs],
        "floor": floor_obj.name if floor_obj is not None else None,
        "objects": [o.name for o in created_objs],
    }
