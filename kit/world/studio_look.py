"""studio_look.py — Studio-native lighting compilation, station capture snippets, LightingZone walkthroughs, and Refs/Colorscript comparison.

    python kit/world/studio_look.py snippet <stations.json> <out.luau> --world <Name> [--build <key>]
                                   [--blueprint <bp.json>] [--refs <identity.json>] [--colorscript <zones.json>]
    python kit/world/studio_look.py walkthrough <zones_or_world.json> <out.luau> --world <Name> [--build <key>]
                                   [--blueprint <bp.json>] [--colorscript <targets.json>] [--stations-out <stations.json>]
    python kit/world/studio_look.py score-zones <shots_dir_or_swatches.json> <colorscript.json> [--max-delta-e 18] [--max-rgb-dist 45]
    python kit/world/studio_look.py compare <shots_dir> <identity.json>
    python kit/world/studio_look.py watch   <shots_dir> --match <scratch_name> [--stations a,b,c] [--world <Name>] [--wait 240]

Builds on kit/world/studio_shots.py and kit/world/refs.py so Roblox Studio station captures run under real
compiled Roblox Lighting, Atmosphere, Clouds, Sky, Bloom, ColorCorrection, SunRays, and DepthOfField (plus
native MeshParts), step cleanly across LightingZone crossfade boundaries, and score captured Studio PNGs /
swatches directly against REFS.md / identity.json and colorscript targets.
Prints one JSON line: {status, summary, next_action, ...}.
"""

import copy
import glob
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import refs as refs_mod  # noqa: E402
import studio_shots as ss  # noqa: E402


# Core preset table mirroring kit/lib/environment.luau + kit/lib/worldlight.luau for offline Python snippet parity
PRESETS = {
    "noon": {
        "clockTime": 13.0, "brightness": 3.0, "ambient": [40, 44, 52], "outdoorAmbient": [128, 132, 140],
        "exposure": 0.0, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.25, "offset": 0.2, "color": [199, 215, 235], "decay": [106, 112, 125], "glare": 0.2, "haze": 0.8},
        "bloom": {"intensity": 0.4, "size": 24, "threshold": 1.5},
        "sunRays": {"intensity": 0.08, "spread": 0.5},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.05, "saturation": 0.08, "tint": [255, 255, 255]},
        "clouds": {"cover": 0.5, "density": 0.55, "color": [255, 255, 255]},
    },
    "golden": {
        "clockTime": 17.2, "brightness": 2.5, "ambient": [46, 40, 48], "outdoorAmbient": [125, 108, 98],
        "exposure": 0.1, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.35, "offset": 0.25, "color": [255, 212, 172], "decay": [122, 82, 72], "glare": 0.4, "haze": 1.8},
        "bloom": {"intensity": 0.6, "size": 30, "threshold": 1.3},
        "sunRays": {"intensity": 0.12, "spread": 0.6},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.08, "saturation": 0.12, "tint": [255, 246, 236]},
        "clouds": {"cover": 0.55, "density": 0.6, "color": [255, 232, 212]},
    },
    "overcast": {
        "clockTime": 14.0, "brightness": 1.6, "ambient": [60, 62, 66], "outdoorAmbient": [120, 122, 126],
        "exposure": 0.1, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.45, "offset": 0.1, "color": [182, 186, 192], "decay": [110, 112, 118], "glare": 0.0, "haze": 2.5},
        "bloom": {"intensity": 0.3, "size": 24, "threshold": 1.6},
        "sunRays": {"intensity": 0.0, "spread": 0.5},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.06, "saturation": -0.15, "tint": [245, 248, 255]},
        "clouds": {"cover": 0.9, "density": 0.8, "color": [150, 152, 158]},
    },
    "storm": {
        "clockTime": 16.0, "brightness": 1.3, "ambient": [38, 42, 52], "outdoorAmbient": [92, 98, 112],
        "exposure": 0.15, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.48, "offset": 0.15, "color": [122, 132, 148], "decay": [58, 64, 80], "glare": 0.1, "haze": 2.8},
        "bloom": {"intensity": 0.8, "size": 34, "threshold": 1.2},
        "sunRays": {"intensity": 0.05, "spread": 0.5},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.12, "saturation": -0.22, "tint": [212, 222, 238]},
        "clouds": {"cover": 0.95, "density": 0.95, "color": [72, 77, 88]},
    },
    "night": {
        "clockTime": 0.5, "brightness": 1.0, "ambient": [22, 26, 42], "outdoorAmbient": [44, 54, 84],
        "exposure": 0.2, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.3, "offset": 0.1, "color": [62, 72, 102], "decay": [30, 34, 52], "glare": 0.0, "haze": 1.0},
        "bloom": {"intensity": 1.0, "size": 30, "threshold": 1.0},
        "sunRays": {"intensity": 0.0, "spread": 0.5},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.1, "saturation": -0.05, "tint": [202, 216, 255]},
        "clouds": {"cover": 0.4, "density": 0.5, "color": [62, 67, 82]},
    },
    "jungle": {
        "clockTime": 9.6, "brightness": 2.5, "ambient": [48, 60, 40], "outdoorAmbient": [108, 130, 92],
        "exposure": 0.15, "geographicLatitude": 8.0, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.5, "offset": 0.28, "color": [182, 200, 156], "decay": [120, 140, 96], "glare": 0.35, "haze": 2.8},
        "bloom": {"intensity": 0.8, "size": 30, "threshold": 1.1},
        "sunRays": {"intensity": 0.26, "spread": 0.85},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.12, "saturation": 0.12, "tint": [240, 255, 232]},
        "clouds": {"cover": 0.5, "density": 0.5, "color": [236, 244, 230]},
    },
    "desert": {
        "clockTime": 17.3, "brightness": 3.2, "ambient": [70, 52, 40], "outdoorAmbient": [160, 118, 86],
        "exposure": 0.2, "geographicLatitude": 28.0, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.36, "offset": 0.3, "color": [238, 182, 128], "decay": [186, 112, 74], "glare": 0.7, "haze": 2.6},
        "bloom": {"intensity": 1.0, "size": 40, "threshold": 1.0},
        "sunRays": {"intensity": 0.2, "spread": 0.8},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.14, "saturation": 0.12, "tint": [255, 236, 214]},
        "clouds": {"cover": 0.35, "density": 0.4, "color": [255, 214, 176]},
    },
    "frost": {
        "clockTime": 14.2, "brightness": 2.2, "ambient": [40, 48, 62], "outdoorAmbient": [104, 122, 150],
        "exposure": 0.1, "geographicLatitude": 62.0, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.38, "offset": 0.25, "color": [196, 212, 230], "decay": [112, 128, 156], "glare": 0.25, "haze": 2.0},
        "bloom": {"intensity": 0.6, "size": 30, "threshold": 1.2},
        "sunRays": {"intensity": 0.08, "spread": 0.6},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.1, "saturation": -0.12, "tint": [232, 240, 255]},
        "clouds": {"cover": 0.55, "density": 0.45, "color": [232, 238, 248]},
    },
    "scifi_dusk": {
        "clockTime": 18.3, "brightness": 2.0, "ambient": [42, 34, 60], "outdoorAmbient": [110, 92, 140],
        "exposure": 0.1, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.38, "offset": 0.2, "color": [172, 150, 222], "decay": [92, 60, 142], "glare": 0.5, "haze": 2.0},
        "bloom": {"intensity": 0.9, "size": 32, "threshold": 1.15},
        "sunRays": {"intensity": 0.15, "spread": 0.7},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.1, "saturation": 0.2, "tint": [236, 230, 255]},
        "clouds": {"cover": 0.6, "density": 0.65, "color": [202, 172, 232]},
    },
    "gothic_moonlit": {
        "clockTime": 0.2, "brightness": 1.6, "ambient": [26, 30, 44], "outdoorAmbient": [58, 66, 92],
        "exposure": 0.35, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.32, "offset": 0.08, "color": [70, 80, 110], "decay": [34, 38, 58], "glare": 0.0, "haze": 1.2},
        "bloom": {"intensity": 0.9, "size": 28, "threshold": 1.1},
        "sunRays": {"intensity": 0.0, "spread": 0.5},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.14, "saturation": -0.12, "tint": [206, 218, 255]},
        "clouds": {"cover": 0.35, "density": 0.45, "color": [64, 70, 88]},
    },
    "gothic_dusk": {
        "clockTime": 18.2, "brightness": 2.2, "ambient": [40, 34, 44], "outdoorAmbient": [104, 86, 96],
        "exposure": 0.1, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.4, "offset": 0.18, "color": [182, 132, 118], "decay": [96, 58, 70], "glare": 0.4, "haze": 2.2},
        "bloom": {"intensity": 0.8, "size": 30, "threshold": 1.15},
        "sunRays": {"intensity": 0.12, "spread": 0.7},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.12, "saturation": -0.04, "tint": [255, 236, 226]},
        "clouds": {"cover": 0.55, "density": 0.6, "color": [180, 130, 130]},
    },
    "gothic_fog": {
        "clockTime": 23.4, "brightness": 1.2, "ambient": [34, 36, 42], "outdoorAmbient": [74, 78, 88],
        "exposure": 0.4, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.62, "offset": 0.0, "color": [96, 100, 110], "decay": [60, 62, 70], "glare": 0.0, "haze": 2.6},
        "bloom": {"intensity": 1.1, "size": 36, "threshold": 1.0},
        "sunRays": {"intensity": 0.0, "spread": 0.5},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.08, "saturation": -0.2, "tint": [224, 228, 240]},
        "clouds": {"cover": 0.8, "density": 0.7, "color": [70, 72, 80]},
    },
    "gothic_storm": {
        "clockTime": 21.5, "brightness": 1.0, "ambient": [28, 32, 34], "outdoorAmbient": [60, 70, 72],
        "exposure": 0.3, "geographicLatitude": 41.7, "lightingStyle": "Realistic", "prioritizeQuality": True,
        "atmosphere": {"density": 0.48, "offset": 0.1, "color": [68, 78, 82], "decay": [40, 46, 52], "glare": 0.0, "haze": 2.2},
        "bloom": {"intensity": 0.8, "size": 32, "threshold": 1.15},
        "sunRays": {"intensity": 0.0, "spread": 0.5},
        "colorCorrection": {"brightness": 0.0, "contrast": 0.14, "saturation": -0.24, "tint": [196, 212, 214]},
        "clouds": {"cover": 0.95, "density": 0.95, "color": [48, 52, 58]},
    },
}


def _clamp(v, lo, hi):
    return max(lo, min(hi, float(v)))


def _deep_merge(base, over):
    if not isinstance(base, dict) or not isinstance(over, dict):
        return copy.deepcopy(over if over is not None else base)
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _deep_merge(out.get(k), v)
    return out


def _lerp_rgb(a, b, t):
    k = _clamp(t, 0.0, 1.0)
    return [round(a[i] + (b[i] - a[i]) * k, 2) for i in range(3)]


def _load_json(path_or_obj):
    if path_or_obj is None:
        return None
    if isinstance(path_or_obj, (dict, list)):
        return path_or_obj
    if isinstance(path_or_obj, str) and os.path.isfile(path_or_obj):
        with open(path_or_obj, encoding="utf-8") as fh:
            return json.load(fh)
    return None


def compile_lighting_payload(bp_or_path, refs_identity=None, colorscript_zones=None):
    """Compile blueprint lighting + identity.json + colorscript zones into a Roblox Studio lighting payload."""
    bp = _load_json(bp_or_path) or {}
    ident = _load_json(refs_identity)
    zones_in = _load_json(colorscript_zones)

    raw = bp.get("lighting")
    preset_name = raw if isinstance(raw, str) else (raw.get("preset") if isinstance(raw, dict) else None)
    base = PRESETS.get(preset_name or "noon", PRESETS["noon"])
    spec = _deep_merge(base, raw) if isinstance(raw, dict) else copy.deepcopy(base)
    spec.pop("preset", None)

    user_has = raw if isinstance(raw, dict) else {}
    user_atm = user_has.get("atmosphere") if isinstance(user_has.get("atmosphere"), dict) else {}
    user_cc = user_has.get("colorCorrection") if isinstance(user_has.get("colorCorrection"), dict) else {}

    if isinstance(ident, dict):
        hz = ident.get("haze")
        if isinstance(hz, (int, float)):
            hz = _clamp(hz, 0.0, 1.0)
            if "density" not in user_atm:
                spec["atmosphere"]["density"] = _clamp(0.18 + hz * 0.44, 0.12, 0.72)
            if "haze" not in user_atm:
                spec["atmosphere"]["haze"] = _clamp(0.5 + hz * 3.5, 0.0, 10.0)
        vals = ident.get("values") if isinstance(ident.get("values"), dict) else {}
        sats = ident.get("saturation") if isinstance(ident.get("saturation"), dict) else {}
        if isinstance(vals.get("near"), (int, float)) and "exposure" not in user_has:
            spec["exposure"] = _clamp(spec.get("exposure", 0.0) + (vals["near"] - 0.35) * 0.8, -0.75, 0.75)
        if isinstance(sats.get("near"), (int, float)) and "saturation" not in user_cc:
            spec["colorCorrection"]["saturation"] = _clamp((sats["near"] - 0.35) * 0.65, -0.5, 0.45)
        pal = ident.get("palette") if isinstance(ident.get("palette"), list) else []
        if pal and isinstance(pal[0], dict) and isinstance(pal[0].get("rgb"), list) and len(pal[0]["rgb"]) >= 3:
            dom = pal[0]["rgb"]
            if "color" not in user_atm:
                spec["atmosphere"]["color"] = _lerp_rgb(spec["atmosphere"]["color"], dom, 0.35)
            if "outdoorAmbient" not in user_has:
                spec["outdoorAmbient"] = _lerp_rgb(spec["outdoorAmbient"], dom, 0.25)
            if "tint" not in user_cc:
                spec["colorCorrection"]["tint"] = _lerp_rgb(spec["colorCorrection"]["tint"], dom, 0.15)
        if isinstance(vals.get("far"), (int, float)) and "decay" not in user_atm:
            scale = _clamp(0.45 + vals["far"] * 0.8, 0.25, 1.1)
            spec["atmosphere"]["decay"] = [round(_clamp(c * scale, 10, 255)) for c in spec["atmosphere"]["decay"]]

    if isinstance(bp.get("sky"), dict):
        spec["sky"] = copy.deepcopy(bp["sky"])
    if isinstance(bp.get("dof"), dict):
        spec["depthOfField"] = copy.deepcopy(bp["dof"])
    elif isinstance(ident, dict) and isinstance(ident.get("haze"), (int, float)) and ident["haze"] >= 0.45 and "depthOfField" not in spec:
        spec["depthOfField"] = {
            "enabled": True,
            "farIntensity": _clamp(ident["haze"] * 0.28, 0.05, 0.35),
            "focusDistance": 85.0,
            "inFocusRadius": 55.0,
            "nearIntensity": 0.0,
        }
    if isinstance(zones_in, list):
        spec["zones"] = copy.deepcopy(zones_in)
    return spec


def _lua_lighting_block(payload):
    if not isinstance(payload, dict):
        return ""

    def c3(rgb):
        return "Color3.fromRGB(%d, %d, %d)" % (int(round(rgb[0])), int(round(rgb[1])), int(round(rgb[2])))

    lines = [
        "\t\t-- Compiled Studio lighting / atmosphere / clouds / sky / post-FX (kit/world/studio_look.py)",
        "\t\tlocal Lighting = game:GetService('Lighting')",
        "\t\tlocal function ensureLightChild(parent, className, name)",
        "\t\t\tlocal found = parent:FindFirstChild(name)",
        "\t\t\tif found and found.ClassName == className then return found end",
        "\t\t\tif className == 'Atmosphere' or className == 'Clouds' or className == 'Sky' then",
        "\t\t\t\tlocal existing = parent:FindFirstChildOfClass(className)",
        "\t\t\t\tif existing then existing:Destroy() end",
        "\t\t\tend",
        "\t\t\tlocal inst = Instance.new(className)",
        "\t\t\tinst.Name = name",
        "\t\t\tinst.Parent = parent",
        "\t\t\treturn inst",
        "\t\tend",
        "\t\tpcall(function() (Lighting :: any).Technology = Enum.Technology.Future end)",
        f"\t\tpcall(function() (Lighting :: any).LightingStyle = (Enum :: any).LightingStyle[{ss.lua_str(str(payload.get('lightingStyle', 'Realistic')))}] end)",
        f"\t\tpcall(function() (Lighting :: any).PrioritizeLightingQuality = {'true' if payload.get('prioritizeQuality', True) else 'false'} end)",
        f"\t\tLighting.ClockTime = {ss._num(payload.get('clockTime', 13))}",
        f"\t\tLighting.Brightness = {ss._num(payload.get('brightness', 2.5))}",
        f"\t\tLighting.ExposureCompensation = {ss._num(payload.get('exposure', 0))}",
        f"\t\tLighting.GeographicLatitude = {ss._num(payload.get('geographicLatitude', 41.7))}",
        f"\t\tLighting.Ambient = {c3(payload.get('ambient', [40, 44, 52]))}",
        f"\t\tLighting.OutdoorAmbient = {c3(payload.get('outdoorAmbient', [128, 132, 140]))}",
        "\t\tLighting.EnvironmentDiffuseScale = 1",
        "\t\tLighting.EnvironmentSpecularScale = 1",
        "\t\tLighting.GlobalShadows = true",
    ]
    atm = payload.get("atmosphere")
    if isinstance(atm, dict):
        lines += [
            "\t\tlocal atm = ensureLightChild(Lighting, 'Atmosphere', 'KitAtmosphere')",
            f"\t\tatm.Density = {ss._num(atm.get('density', 0.35))}",
            f"\t\tatm.Offset = {ss._num(atm.get('offset', 0.2))}",
            f"\t\tatm.Color = {c3(atm.get('color', [199, 215, 235]))}",
            f"\t\tatm.Decay = {c3(atm.get('decay', [106, 112, 125]))}",
            f"\t\tatm.Glare = {ss._num(atm.get('glare', 0.2))}",
            f"\t\tatm.Haze = {ss._num(atm.get('haze', 1.2))}",
        ]
    bl = payload.get("bloom")
    if isinstance(bl, dict):
        lines += [
            "\t\tlocal bloom = ensureLightChild(Lighting, 'BloomEffect', 'KitBloom')",
            f"\t\tbloom.Intensity = {ss._num(bl.get('intensity', 0.5))}",
            f"\t\tbloom.Size = {ss._num(bl.get('size', 24))}",
            f"\t\tbloom.Threshold = {ss._num(bl.get('threshold', 1.2))}",
        ]
    sr = payload.get("sunRays")
    if isinstance(sr, dict):
        lines += [
            "\t\tlocal rays = ensureLightChild(Lighting, 'SunRaysEffect', 'KitSunRays')",
            f"\t\trays.Intensity = {ss._num(sr.get('intensity', 0.1))}",
            f"\t\trays.Spread = {ss._num(sr.get('spread', 0.5))}",
        ]
    cc = payload.get("colorCorrection")
    if isinstance(cc, dict):
        lines += [
            "\t\tlocal grade = ensureLightChild(Lighting, 'ColorCorrectionEffect', 'KitGrade')",
            f"\t\tgrade.Brightness = {ss._num(cc.get('brightness', 0))}",
            f"\t\tgrade.Contrast = {ss._num(cc.get('contrast', 0))}",
            f"\t\tgrade.Saturation = {ss._num(cc.get('saturation', 0))}",
            f"\t\tgrade.TintColor = {c3(cc.get('tint', [255, 255, 255]))}",
        ]
    dof = payload.get("depthOfField")
    if isinstance(dof, dict):
        lines += [
            "\t\tlocal dof = ensureLightChild(Lighting, 'DepthOfFieldEffect', 'KitDepthOfField')",
            f"\t\tdof.Enabled = {'true' if dof.get('enabled', True) else 'false'}",
            f"\t\tdof.FarIntensity = {ss._num(dof.get('farIntensity', 0.15))}",
            f"\t\tdof.FocusDistance = {ss._num(dof.get('focusDistance', 65))}",
            f"\t\tdof.InFocusRadius = {ss._num(dof.get('inFocusRadius', 45))}",
            f"\t\tdof.NearIntensity = {ss._num(dof.get('nearIntensity', 0))}",
        ]
    cl = payload.get("clouds")
    if isinstance(cl, dict):
        lines += [
            "\t\tlocal clouds = ensureLightChild(Workspace.Terrain, 'Clouds', 'KitClouds')",
            f"\t\tclouds.Cover = {ss._num(cl.get('cover', 0.5))}",
            f"\t\tclouds.Density = {ss._num(cl.get('density', 0.5))}",
            f"\t\tclouds.Color = {c3(cl.get('color', [255, 255, 255]))}",
        ]
    sky = payload.get("sky")
    if isinstance(sky, dict):
        faces = sky.get("faces") if isinstance(sky.get("faces"), dict) else sky
        sky_lines = ["\t\tlocal sky = ensureLightChild(Lighting, 'Sky', 'KitSky')"]
        wrote_sky = False
        for face in ("SkyboxBk", "SkyboxDn", "SkyboxFt", "SkyboxLf", "SkyboxRt", "SkyboxUp"):
            val = faces.get(face)
            if isinstance(val, str) and val:
                sky_lines.append(f"\t\t(sky :: any).{face} = {ss.lua_str(val)}")
                wrote_sky = True
        if wrote_sky:
            lines += sky_lines
    return "\n".join(lines) + "\n"


def build_snippet(stations, world, build=None, lighting_payload=None):
    """Build Studio Edit Mode Luau capture snippet applying compiled Roblox lighting before station capture."""
    code = ss.snippet(stations, world, build=build)
    block = _lua_lighting_block(lighting_payload)
    if block:
        marker = 'marker:SetAttribute("Environment", if okEnv then "applied to " .. tostring(got) .. " world(s)" else "NOT applied: " .. tostring(got))'
        if marker in code:
            code = code.replace(marker, marker + "\n" + block, 1)
    if any(isinstance(s, dict) and isinstance(s.get("blended_lighting"), dict) for s in stations):
        code = _inject_zone_transitions_luau(code, stations)
    return code


def _slug(name):
    s = "".join(ch.lower() if ch.isalnum() else "_" for ch in str(name or "zone"))
    while "__" in s:
        s = s.replace("__", "_")
    return s.strip("_") or "zone"


def _zone_center_xyz(center):
    if not isinstance(center, (list, tuple)):
        return None
    if len(center) == 2:
        return [float(center[0]), 0.0, float(center[1])]
    if len(center) >= 3:
        return [float(center[0]), float(center[1]), float(center[2])]
    return None


def zone_weights_at(lighting_zones, x, z):
    """Compute smooth radial weights in [0, 1] matching src/kit/ZoneMood.luau ZoneMood.zoneWeights."""
    out = {}
    if not isinstance(lighting_zones, list):
        return out
    for zone in lighting_zones:
        if not isinstance(zone, dict) or not zone.get("name"):
            continue
        ctr = _zone_center_xyz(zone.get("center"))
        radius = zone.get("radius")
        if ctr is None or not isinstance(radius, (int, float)) or float(radius) <= 0:
            continue
        r = float(radius)
        fade_raw = zone.get("fade")
        fade = float(fade_raw) if isinstance(fade_raw, (int, float)) and float(fade_raw) > 0 else max(16.0, r * 0.35)
        dist = math.hypot(float(x) - ctr[0], float(z) - ctr[2])
        if dist <= r:
            out[str(zone["name"])] = 1.0
        elif dist < r + fade:
            t = 1.0 - (dist - r) / fade
            out[str(zone["name"])] = round(t * t * (3.0 - 2.0 * t), 6)
    return out


def blend_lighting_zones(lighting_zones, weights, base_lighting=None):
    """Blend LightingZone descriptors by weights, matching src/kit/ZoneMood.luau ZoneMood.blendLightingZones."""
    active = []
    total = 0.0
    for zone in (lighting_zones or []):
        if not isinstance(zone, dict):
            continue
        w = (weights or {}).get(zone.get("name"))
        if w is None and isinstance(zone.get("kind"), str):
            w = (weights or {}).get(zone["kind"])
        if isinstance(w, (int, float)) and float(w) > 0:
            wf = float(w)
            total += wf
            active.append((zone, wf))

    if total <= 0.0:
        if isinstance(base_lighting, dict):
            return {
                "atmosphere": copy.deepcopy(base_lighting.get("atmosphere") or {"density": 0.3, "offset": 0.2, "glare": 0.2, "haze": 1.2, "color": [199, 215, 235], "decay": [106, 112, 125]}),
                "colorCorrection": copy.deepcopy(base_lighting.get("colorCorrection") or {"brightness": 0.0, "contrast": 0.05, "saturation": 0.0, "tint": [255, 255, 255]}),
                "bloom": copy.deepcopy(base_lighting.get("bloom") or {"intensity": 0.5, "size": 24, "threshold": 1.2}),
                "depthOfField": copy.deepcopy(base_lighting.get("depthOfField")),
            }
        return None

    atm_col, atm_dec = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    atm_den = atm_off = atm_glr = atm_hz = 0.0
    cc_tint = [0.0, 0.0, 0.0]
    cc_bri = cc_con = cc_sat = 0.0
    bl_int = bl_sz = bl_thr = 0.0
    dof_far = dof_foc = dof_rad = dof_near = dof_w = 0.0

    def accum_rgb(acc, src, w, fallback):
        vals = src if isinstance(src, (list, tuple)) and len(src) >= 3 else fallback
        for idx in range(3):
            acc[idx] += float(vals[idx]) * w

    for z, raw_w in active:
        w = raw_w / total
        a = z.get("atmosphere") if isinstance(z.get("atmosphere"), dict) else {}
        atm_den += float(a.get("density", 0.3)) * w
        atm_off += float(a.get("offset", 0.2)) * w
        atm_glr += float(a.get("glare", 0.2)) * w
        atm_hz += float(a.get("haze", 1.5)) * w
        accum_rgb(atm_col, a.get("color"), w, [200, 210, 225])
        accum_rgb(atm_dec, a.get("decay"), w, [110, 115, 130])

        cc = z.get("colorCorrection") if isinstance(z.get("colorCorrection"), dict) else {}
        cc_bri += float(cc.get("brightness", 0.0)) * w
        cc_con += float(cc.get("contrast", 0.0)) * w
        cc_sat += float(cc.get("saturation", 0.0)) * w
        accum_rgb(cc_tint, cc.get("tint"), w, [255, 255, 255])

        bl = z.get("bloom") if isinstance(z.get("bloom"), dict) else {}
        bl_int += float(bl.get("intensity", 0.6)) * w
        bl_sz += float(bl.get("size", 24.0)) * w
        bl_thr += float(bl.get("threshold", 1.2)) * w

        dof = z.get("depthOfField")
        if isinstance(dof, dict):
            dof_far += float(dof.get("farIntensity", 0.0)) * w
            dof_foc += float(dof.get("focusDistance", 65.0)) * w
            dof_rad += float(dof.get("inFocusRadius", 45.0)) * w
            dof_near += float(dof.get("nearIntensity", 0.0)) * w
            dof_w += w

    out = {
        "atmosphere": {
            "density": round(atm_den, 4),
            "offset": round(atm_off, 4),
            "glare": round(atm_glr, 4),
            "haze": round(atm_hz, 4),
            "color": [round(v, 2) for v in atm_col],
            "decay": [round(v, 2) for v in atm_dec],
        },
        "colorCorrection": {
            "brightness": round(cc_bri, 4),
            "contrast": round(cc_con, 4),
            "saturation": round(cc_sat, 4),
            "tint": [round(v, 2) for v in cc_tint],
        },
        "bloom": {
            "intensity": round(bl_int, 4),
            "size": round(bl_sz, 2),
            "threshold": round(bl_thr, 4),
        },
        "depthOfField": None,
    }
    if dof_w > 0.0:
        out["depthOfField"] = {
            "enabled": True,
            "farIntensity": round(dof_far / dof_w, 4),
            "focusDistance": round(dof_foc / dof_w, 3),
            "inFocusRadius": round(dof_rad / dof_w, 3),
            "nearIntensity": round(dof_near / dof_w, 4),
        }
    return out


def derive_zone_swatch_rgb(zone_or_blended):
    """Derive a representative 0..255 RGB mood swatch from a zone/colorscript target or blended lighting table."""
    if not isinstance(zone_or_blended, dict):
        return [180.0, 180.0, 180.0]
    for key in ("target_rgb", "targetRgb", "swatch", "rgb"):
        val = zone_or_blended.get(key)
        if isinstance(val, (list, tuple)) and len(val) >= 3:
            return [round(_clamp(val[i], 0.0, 255.0), 2) for i in range(3)]
    pal = zone_or_blended.get("palette")
    if isinstance(pal, list) and pal:
        first = pal[0]
        if isinstance(first, dict) and isinstance(first.get("rgb"), (list, tuple)) and len(first["rgb"]) >= 3:
            return [round(_clamp(first["rgb"][i], 0.0, 255.0), 2) for i in range(3)]
        if isinstance(first, (list, tuple)) and len(first) >= 3:
            return [round(_clamp(first[i], 0.0, 255.0), 2) for i in range(3)]
    atm = zone_or_blended.get("atmosphere") if isinstance(zone_or_blended.get("atmosphere"), dict) else {}
    cc = zone_or_blended.get("colorCorrection") if isinstance(zone_or_blended.get("colorCorrection"), dict) else {}
    acol = atm.get("color") if isinstance(atm.get("color"), (list, tuple)) and len(atm.get("color")) >= 3 else [200.0, 210.0, 225.0]
    tint = cc.get("tint") if isinstance(cc.get("tint"), (list, tuple)) and len(cc.get("tint")) >= 3 else [255.0, 255.0, 255.0]
    bri = float(cc.get("brightness", 0.0))
    sat = float(cc.get("saturation", 0.0))
    rgb = [float(acol[i]) * (float(tint[i]) / 255.0) + bri * 255.0 for i in range(3)]
    luma = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    sat_k = _clamp(1.0 + sat, 0.0, 2.0)
    rgb = [_clamp(luma + (rgb[i] - luma) * sat_k, 0.0, 255.0) for i in range(3)]
    return [round(v, 2) for v in rgb]


def _extract_zones_and_base(zones_input, base_lighting=None):
    zones = []
    base = copy.deepcopy(base_lighting) if isinstance(base_lighting, dict) else None
    if isinstance(zones_input, list):
        zones = list(zones_input)
    elif isinstance(zones_input, dict):
        if isinstance(zones_input.get("lightingZones"), list):
            zones = list(zones_input["lightingZones"])
        elif isinstance(zones_input.get("zones"), list):
            zones = list(zones_input["zones"])
        elif isinstance(zones_input.get("lighting"), dict) and isinstance(zones_input["lighting"].get("zones"), list):
            zones = list(zones_input["lighting"]["zones"])
        if base is None and isinstance(zones_input.get("lighting"), dict):
            base = copy.deepcopy(zones_input["lighting"])
    return zones, base


def _index_colorscript_targets(colorscript):
    """Map normalized zone names -> target [r, g, b] swatches."""
    targets = {}
    if isinstance(colorscript, dict):
        if isinstance(colorscript.get("zones"), (list, dict)):
            return _index_colorscript_targets(colorscript["zones"])
        for k, v in colorscript.items():
            if isinstance(v, (list, tuple)) and len(v) >= 3:
                targets[_slug(k)] = [round(_clamp(v[i], 0.0, 255.0), 2) for i in range(3)]
            elif isinstance(v, dict):
                targets[_slug(k)] = derive_zone_swatch_rgb(v)
    elif isinstance(colorscript, list):
        for entry in colorscript:
            if not isinstance(entry, dict):
                continue
            nm = entry.get("name") or entry.get("piece") or entry.get("zone")
            if nm:
                targets[_slug(nm)] = derive_zone_swatch_rgb(entry)
    return targets


def generate_lighting_zone_walkthrough(lighting_zones, base_lighting=None, colorscript=None, eye_height=6.0, look_ahead=24.0, fov=70.0):
    """Generate deterministic walkthrough camera stations crossing compiled LightingZone boundaries.

    Returns `{stations: [...], transitions: [...], zones: [...]}` where each station is directly usable
    by `build_zone_walkthrough_snippet` and `studio_shots.snippet`.
    """
    zones, base = _extract_zones_and_base(lighting_zones, base_lighting)
    spatial = []
    for z in zones:
        if not isinstance(z, dict) or not z.get("name"):
            continue
        ctr = _zone_center_xyz(z.get("center"))
        rad = z.get("radius")
        if ctr is not None and isinstance(rad, (int, float)) and float(rad) > 0:
            fade_raw = z.get("fade")
            fade = float(fade_raw) if isinstance(fade_raw, (int, float)) and float(fade_raw) > 0 else max(16.0, float(rad) * 0.35)
            spatial.append({"zone": z, "name": str(z["name"]), "slug": _slug(z["name"]), "center": ctr, "radius": float(rad), "fade": fade})

    cs_targets = _index_colorscript_targets(colorscript)
    stations = []
    transitions = []

    def make_station(st_name, pos_xyz, dir_xz, zone_name, phase):
        dx, dz = float(dir_xz[0]), float(dir_xz[1])
        dlen = math.hypot(dx, dz)
        if dlen < 1e-6:
            dx, dz = 1.0, 0.0
        else:
            dx, dz = dx / dlen, dz / dlen
        cam = [round(pos_xyz[0], 3), round(pos_xyz[1] + float(eye_height), 3), round(pos_xyz[2], 3)]
        tgt = [round(pos_xyz[0] + dx * float(look_ahead), 3), round(pos_xyz[1] + float(eye_height), 3), round(pos_xyz[2] + dz * float(look_ahead), 3)]
        rig = [round(pos_xyz[0], 3), round(pos_xyz[1], 3), round(pos_xyz[2], 3)]
        weights = zone_weights_at(zones, pos_xyz[0], pos_xyz[2])
        blended = blend_lighting_zones(zones, weights, base_lighting=base)
        expected_rgb = derive_zone_swatch_rgb(blended)
        target_rgb = cs_targets.get(_slug(zone_name)) if phase == "inside" else None
        if target_rgb is None and phase == "inside":
            src_z = next((z for z in zones if z.get("name") == zone_name), None)
            if src_z is not None:
                target_rgb = derive_zone_swatch_rgb(src_z)
        return {
            "name": st_name,
            "kind": "lighting_zone",
            "zone_name": zone_name,
            "phase": phase,
            "cam": cam,
            "target": tgt,
            "fov": float(fov),
            "rig": rig,
            "zone_weights": weights,
            "blended_lighting": blended,
            "expected_swatch_rgb": expected_rgb,
            "target_swatch_rgb": target_rgb,
        }

    if len(spatial) == 1:
        a = spatial[0]
        cx, cy, cz = a["center"]
        stations.append(make_station(f"zone_{a['slug']}_inside", [cx, cy, cz], (1.0, 0.0), a["name"], "inside"))
        stations.append(make_station(f"zone_{a['slug']}_edge", [cx + a["radius"], cy, cz], (1.0, 0.0), a["name"], "edge"))
        stations.append(make_station(f"zone_{a['slug']}_mid", [cx + a["radius"] + a["fade"] * 0.5, cy, cz], (1.0, 0.0), a["name"], "transition"))
        stations.append(make_station(f"zone_{a['slug']}_outside", [cx + a["radius"] + a["fade"] + 8.0, cy, cz], (1.0, 0.0), a["name"], "outside"))
        transitions.append({"from": a["name"], "to": "outside", "stations": [s["name"] for s in stations]})
    else:
        for i, a in enumerate(spatial):
            if i + 1 < len(spatial):
                b = spatial[i + 1]
                dx = b["center"][0] - a["center"][0]
                dy = b["center"][1] - a["center"][1]
                dz = b["center"][2] - a["center"][2]
                seg = math.hypot(dx, dz)
                ux, uz = (dx / seg, dz / seg) if seg > 1e-6 else (1.0, 0.0)
                st_in = make_station(f"zone_{a['slug']}_inside", a["center"], (ux, uz), a["name"], "inside")
                stations.append(st_in)

                edge_d = min(a["radius"], seg * 0.4) if seg > 1e-6 else a["radius"]
                mid_d = min(a["radius"] + a["fade"] * 0.5, seg * 0.55) if seg > 1e-6 else a["radius"] + a["fade"] * 0.5
                t_edge = edge_d / seg if seg > 1e-6 else 0.0
                t_mid = mid_d / seg if seg > 1e-6 else 0.0
                edge_pos = [a["center"][0] + ux * edge_d, a["center"][1] + dy * t_edge, a["center"][2] + uz * edge_d]
                mid_pos = [a["center"][0] + ux * mid_d, a["center"][1] + dy * t_mid, a["center"][2] + uz * mid_d]

                st_edge = make_station(f"zone_{a['slug']}_to_{b['slug']}_edge", edge_pos, (ux, uz), a["name"], "edge")
                st_mid = make_station(f"zone_{a['slug']}_to_{b['slug']}_mid", mid_pos, (ux, uz), f"{a['name']}->{b['name']}", "transition")
                stations.extend([st_edge, st_mid])
                transitions.append({
                    "from": a["name"],
                    "to": b["name"],
                    "distance": round(seg, 2),
                    "stations": [st_in["name"], st_edge["name"], st_mid["name"], f"zone_{b['slug']}_inside"],
                })
            else:
                prev = spatial[i - 1]
                dx = a["center"][0] - prev["center"][0]
                dz = a["center"][2] - prev["center"][2]
                stations.append(make_station(f"zone_{a['slug']}_inside", a["center"], (dx, dz), a["name"], "inside"))

    return {
        "stations": stations,
        "transitions": transitions,
        "zones": [s["name"] for s in spatial],
    }


def _lua_transition_table(stations):
    def c3(rgb):
        return "Color3.fromRGB(%d, %d, %d)" % (int(round(rgb[0])), int(round(rgb[1])), int(round(rgb[2])))

    entries = []
    for s in stations:
        bl = s.get("blended_lighting") if isinstance(s, dict) else None
        if not isinstance(bl, dict):
            continue
        fields = []
        atm = bl.get("atmosphere")
        if isinstance(atm, dict):
            fields.append(
                "atmosphere = { density = %s, offset = %s, glare = %s, haze = %s, color = %s, decay = %s }"
                % (
                    ss._num(atm.get("density", 0.3)),
                    ss._num(atm.get("offset", 0.2)),
                    ss._num(atm.get("glare", 0.2)),
                    ss._num(atm.get("haze", 1.2)),
                    c3(atm.get("color", [199, 215, 235])),
                    c3(atm.get("decay", [106, 112, 125])),
                )
            )
        cc = bl.get("colorCorrection")
        if isinstance(cc, dict):
            fields.append(
                "colorCorrection = { brightness = %s, contrast = %s, saturation = %s, tint = %s }"
                % (
                    ss._num(cc.get("brightness", 0.0)),
                    ss._num(cc.get("contrast", 0.0)),
                    ss._num(cc.get("saturation", 0.0)),
                    c3(cc.get("tint", [255, 255, 255])),
                )
            )
        bloom = bl.get("bloom")
        if isinstance(bloom, dict):
            fields.append(
                "bloom = { intensity = %s, size = %s, threshold = %s }"
                % (
                    ss._num(bloom.get("intensity", 0.6)),
                    ss._num(bloom.get("size", 24.0)),
                    ss._num(bloom.get("threshold", 1.2)),
                )
            )
        dof = bl.get("depthOfField")
        if isinstance(dof, dict):
            fields.append(
                "depthOfField = { enabled = %s, farIntensity = %s, focusDistance = %s, inFocusRadius = %s, nearIntensity = %s }"
                % (
                    "true" if dof.get("enabled", True) else "false",
                    ss._num(dof.get("farIntensity", 0.15)),
                    ss._num(dof.get("focusDistance", 65.0)),
                    ss._num(dof.get("inFocusRadius", 45.0)),
                    ss._num(dof.get("nearIntensity", 0.0)),
                )
            )
        if fields:
            entries.append(f"\t[{ss.lua_str(s['name'])}] = {{ {', '.join(fields)} }},")
    return "local ZONE_TRANSITIONS = {\n" + "\n".join(entries) + "\n}\n"


def _inject_zone_transitions_luau(code, stations):
    tbl = _lua_transition_table(stations)
    helper = (
        "\t\tlocal function applyZoneTransition(tr)\n"
        "\t\t\tif type(tr) ~= 'table' then return end\n"
        "\t\t\tlocal L = game:GetService('Lighting')\n"
        "\t\t\tlocal function getOrMake(cls, nm)\n"
        "\t\t\t\tlocal f = L:FindFirstChild(nm)\n"
        "\t\t\t\tif f and f.ClassName == cls then return f end\n"
        "\t\t\t\tlocal inst = Instance.new(cls)\n"
        "\t\t\t\tinst.Name = nm\n"
        "\t\t\t\tinst.Parent = L\n"
        "\t\t\t\treturn inst\n"
        "\t\t\tend\n"
        "\t\t\tif tr.atmosphere then\n"
        "\t\t\t\tlocal a = getOrMake('Atmosphere', 'KitAtmosphere')\n"
        "\t\t\t\ta.Density, a.Offset, a.Glare, a.Haze = tr.atmosphere.density, tr.atmosphere.offset, tr.atmosphere.glare, tr.atmosphere.haze\n"
        "\t\t\t\ta.Color, a.Decay = tr.atmosphere.color, tr.atmosphere.decay\n"
        "\t\t\tend\n"
        "\t\t\tif tr.colorCorrection then\n"
        "\t\t\t\tlocal g = getOrMake('ColorCorrectionEffect', 'KitGrade')\n"
        "\t\t\t\tg.Brightness, g.Contrast, g.Saturation, g.TintColor = tr.colorCorrection.brightness, tr.colorCorrection.contrast, tr.colorCorrection.saturation, tr.colorCorrection.tint\n"
        "\t\t\tend\n"
        "\t\t\tif tr.bloom then\n"
        "\t\t\t\tlocal b = getOrMake('BloomEffect', 'KitBloom')\n"
        "\t\t\t\tb.Intensity, b.Size, b.Threshold = tr.bloom.intensity, tr.bloom.size, tr.bloom.threshold\n"
        "\t\t\tend\n"
        "\t\t\tif tr.depthOfField then\n"
        "\t\t\t\tlocal d = getOrMake('DepthOfFieldEffect', 'KitDepthOfField')\n"
        "\t\t\t\td.Enabled, d.FarIntensity, d.FocusDistance, d.InFocusRadius, d.NearIntensity = tr.depthOfField.enabled, tr.depthOfField.farIntensity, tr.depthOfField.focusDistance, tr.depthOfField.inFocusRadius, tr.depthOfField.nearIntensity\n"
        "\t\t\tend\n"
        "\t\tend\n"
    )
    anchor_tbl = "local STATIONS = {"
    if anchor_tbl in code:
        code = code.replace(anchor_tbl, tbl + anchor_tbl, 1)
    anchor_loop = "\t\tfor i, s in STATIONS do"
    if anchor_loop in code:
        code = code.replace(anchor_loop, helper + anchor_loop, 1)
    anchor_move = "\t\t\tcamera.FieldOfView = fov"
    if anchor_move in code:
        code = code.replace(anchor_move, anchor_move + "\n\t\t\tapplyZoneTransition(ZONE_TRANSITIONS[s.name])", 1)
    return code


def build_zone_walkthrough_snippet(lighting_zones, world, build=None, lighting_payload=None, colorscript=None, stations=None):
    """Generate walkthrough stations (if not supplied) and emit a Studio Edit Mode Luau script
    that steps across every LightingZone boundary and applies each transition's compiled lighting."""
    if stations is None:
        walk = generate_lighting_zone_walkthrough(lighting_zones, base_lighting=lighting_payload, colorscript=colorscript)
        stations = walk["stations"]
    else:
        walk = {"stations": stations, "transitions": [], "zones": []}
    code = build_snippet(stations, world, build=build, lighting_payload=lighting_payload)
    return code, walk


def rgb_to_lab(rgb):
    """Convert 0..255 sRGB triplet to CIE L*a*b* (D65 illuminant)."""
    def srgb_lin(v):
        c = _clamp(v, 0.0, 255.0) / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = srgb_lin(rgb[0]), srgb_lin(rgb[1]), srgb_lin(rgb[2])
    x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
    y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750) / 1.00000
    z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883

    def f(t):
        return t ** (1.0 / 3.0) if t > 0.008856 else (7.787 * t + 16.0 / 116.0)

    fx, fy, fz = f(x), f(y), f(z)
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def delta_e_cie76(rgb_a, rgb_b):
    """Compute perceptual CIE76 Delta-E between two 0..255 sRGB colors."""
    la, aa, ba = rgb_to_lab(rgb_a)
    lb, ab, bb = rgb_to_lab(rgb_b)
    return math.sqrt((la - lb) ** 2 + (aa - ab) ** 2 + (ba - bb) ** 2)


def rgb_distance(rgb_a, rgb_b):
    """Compute Euclidean distance between two 0..255 RGB triplets."""
    return math.sqrt(sum((float(rgb_a[i]) - float(rgb_b[i])) ** 2 for i in range(3)))


def sample_image_swatch_rgb(image_path):
    """Extract mean RGB swatch [r, g, b] from a captured Studio station PNG."""
    from PIL import Image, ImageStat

    img = Image.open(image_path).convert("RGB")
    mean = ImageStat.Stat(img).mean
    return [round(float(v), 2) for v in mean[:3]]


def score_zone_swatches(samples, colorscript_targets, max_delta_e=18.0, max_rgb_dist=45.0):
    """Score captured or simulated zone RGB swatches against colorscript target swatches.

    `samples` may be:
      - a directory of captured `<station>.png` images
      - a dict `{zone_or_station_name: [r, g, b]}`
      - a list of dicts `[{"name": ..., "rgb": [r, g, b]}]` (or walkthrough stations with `expected_swatch_rgb`)
    Returns `{status: "pass"|"fail", summary, next_action, max_delta_e, mean_delta_e, max_rgb_distance,
    passed_count, total_count, worst_zone, zones: {...}}`.
    """
    targets_raw = _load_json(colorscript_targets) if isinstance(colorscript_targets, str) else colorscript_targets
    targets = _index_colorscript_targets(targets_raw)
    if not targets:
        return {
            "status": "fail",
            "summary": "no colorscript target swatches provided",
            "next_action": "supply colorscript targets mapping zone names to target RGB swatches",
            "zones": {},
            "passed_count": 0,
            "total_count": 0,
        }

    measured = {}
    if isinstance(samples, str) and os.path.isdir(samples):
        for path in sorted(glob.glob(os.path.join(samples, "*.png"))):
            stem = os.path.splitext(os.path.basename(path))[0]
            measured[stem] = sample_image_swatch_rgb(path)
    else:
        loaded = _load_json(samples) if isinstance(samples, str) else samples
        if isinstance(loaded, dict):
            for k, v in loaded.items():
                if isinstance(v, (list, tuple)) and len(v) >= 3:
                    measured[str(k)] = [round(float(v[i]), 2) for i in range(3)]
                elif isinstance(v, dict):
                    measured[str(k)] = derive_zone_swatch_rgb(v)
        elif isinstance(loaded, list):
            for item in loaded:
                if not isinstance(item, dict):
                    continue
                nm = item.get("zone_name") or item.get("name")
                rgb = item.get("rgb") or item.get("captured_rgb") or item.get("expected_swatch_rgb")
                if nm and isinstance(rgb, (list, tuple)) and len(rgb) >= 3:
                    measured[str(nm)] = [round(float(rgb[i]), 2) for i in range(3)]

    def match_target(sample_name):
        sk = _slug(sample_name)
        if sk in targets:
            return sk, targets[sk]
        for tk, trgb in targets.items():
            if sk == f"zone_{tk}_inside" or sk.endswith(f"_{tk}") or sk.startswith(f"{tk}_"):
                return tk, trgb
        return None, None

    scored = {}
    deltas = []
    rgb_dists = []
    worst_zone = None
    worst_de = -1.0
    passed_count = 0

    for sname, srgb in sorted(measured.items()):
        tkey, trgb = match_target(sname)
        if trgb is None:
            continue
        de = round(delta_e_cie76(srgb, trgb), 3)
        rd = round(rgb_distance(srgb, trgb), 3)
        ok = (de <= float(max_delta_e)) and (rd <= float(max_rgb_dist))
        if ok:
            passed_count += 1
        deltas.append(de)
        rgb_dists.append(rd)
        scored[sname] = {
            "target_zone": tkey,
            "captured_rgb": srgb,
            "target_rgb": trgb,
            "delta_e": de,
            "rgb_distance": rd,
            "passed": ok,
        }
        if de > worst_de:
            worst_de = de
            worst_zone = sname

    total = len(scored)
    if total == 0:
        return {
            "status": "fail",
            "summary": "no captured/simulated swatches matched any colorscript zone target",
            "next_action": "ensure zone station names match colorscript zone names",
            "zones": {},
            "passed_count": 0,
            "total_count": 0,
            "max_delta_e": None,
            "mean_delta_e": None,
            "max_rgb_distance": None,
            "worst_zone": None,
        }

    all_pass = passed_count == total
    max_de = round(max(deltas), 3)
    mean_de = round(sum(deltas) / total, 3)
    max_rd = round(max(rgb_dists), 3)
    summary = (
        f"LightingZone swatches: {passed_count}/{total} passed "
        f"(mean deltaE {mean_de:.2f}, max deltaE {max_de:.2f} at {worst_zone}, max RGB dist {max_rd:.1f})"
    )
    nxt = (
        "zone colorscript targets match captured lighting"
        if all_pass
        else f"tune LightingZone atmosphere.color / colorCorrection.tint on {worst_zone} (deltaE {worst_de:.2f} > {max_delta_e:g})"
    )
    return {
        "status": "pass" if all_pass else "fail",
        "summary": summary,
        "next_action": nxt,
        "max_delta_e": max_de,
        "mean_delta_e": mean_de,
        "max_rgb_distance": max_rd,
        "thresholds": {"max_delta_e": float(max_delta_e), "max_rgb_dist": float(max_rgb_dist)},
        "passed_count": passed_count,
        "total_count": total,
        "worst_zone": worst_zone,
        "zones": scored,
    }


def compare_stations_to_refs(shots_dir, identity_json):
    """Compare captured Studio station PNGs directly against REFS.md / identity.json."""
    ident = _load_json(identity_json)
    if not isinstance(ident, dict):
        return {
            "status": "fail",
            "summary": f"missing or invalid identity JSON: {identity_json}",
            "next_action": "measure references first: lune run kit world refs <Name>",
            "stations": {},
        }
    pngs = sorted(glob.glob(os.path.join(shots_dir, "*.png")))
    if not pngs:
        return {
            "status": "fail",
            "summary": f"no Studio station PNGs in {shots_dir}",
            "next_action": "capture Studio stations first: lune run kit world studio <Name> --capture",
            "stations": {},
        }
    stations = {}
    worst = None
    worst_gap = -1.0
    for path in pngs:
        name = os.path.splitext(os.path.basename(path))[0]
        measured, diffs = refs_mod.compare(path, ident)
        top_gap = diffs[0][0] if diffs else 0.0
        stations[name] = {
            "file": os.path.basename(path),
            "max_gap": round(float(top_gap), 3),
            "differences": [d[2] for d in diffs],
            "edit": diffs[0][3] if diffs else None,
            "measured": measured,
        }
        if top_gap > worst_gap:
            worst_gap = top_gap
            worst = name
    if worst and stations[worst]["edit"]:
        edit = stations[worst]["edit"]
        summary = f"Studio vs refs ({len(stations)} station(s)): {worst} has {stations[worst]['differences'][0]}"
        next_action = f"ONE Studio edit ({worst}): {edit}"
    else:
        summary = f"Studio vs refs ({len(stations)} station(s)): all stations inside reference spreads"
        next_action = "show Studio shots to the owner"
    return {
        "status": "pass",
        "summary": summary,
        "worst_station": worst,
        "stations": stations,
        "next_action": next_action,
    }


def _flag(argv, name):
    if name in argv:
        idx = argv.index(name)
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return None


def main(argv):
    if not argv:
        print(json.dumps({"status": "fail", "summary": "usage: studio_look.py snippet|compare|watch ...", "next_action": "see kit/world/studio_look.py"}))
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "snippet":
        if len(rest) < 2:
            print(json.dumps({"status": "fail", "summary": "usage: snippet <stations.json> <out.luau> --world <Name>", "next_action": "pass stations.json and out path"}))
            return 2
        stations_path, out_path = rest[0], rest[1]
        world = _flag(rest, "--world") or "World"
        build = _flag(rest, "--build") or ""
        bp_path = _flag(rest, "--blueprint")
        refs_path = _flag(rest, "--refs")
        cs_path = _flag(rest, "--colorscript")
        data = json.load(open(stations_path, encoding="utf-8"))
        stations = data.get("stations") or []
        payload = compile_lighting_payload(bp_path, refs_path, cs_path) if (bp_path or refs_path or cs_path) else None
        code = build_snippet(stations, world, build=build, lighting_payload=payload)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(code)
        secs = int(math.ceil(ss.walk_seconds(len(stations))))
        print(json.dumps({
            "status": "pass",
            "summary": f"wrote Studio look snippet ({len(stations)} stations, ~{secs} s) -> {out_path}",
            "next_action": f"execute {out_path} in Studio Edit mode",
            "seconds": secs,
            "lighting_applied": payload is not None,
        }))
        return 0
    if cmd == "walkthrough":
        if len(rest) < 2:
            print(json.dumps({"status": "fail", "summary": "usage: walkthrough <zones_or_world.json> <out.luau> --world <Name>", "next_action": "pass zones JSON and output Luau path"}))
            return 2
        zones_path, out_path = rest[0], rest[1]
        world = _flag(rest, "--world") or "World"
        build = _flag(rest, "--build") or ""
        bp_path = _flag(rest, "--blueprint")
        cs_path = _flag(rest, "--colorscript")
        st_out = _flag(rest, "--stations-out")
        zones_data = _load_json(zones_path)
        payload = compile_lighting_payload(bp_path, None, cs_path) if (bp_path or cs_path) else (
            compile_lighting_payload(zones_data) if isinstance(zones_data, dict) and zones_data.get("lighting") else None
        )
        cs_data = _load_json(cs_path) if cs_path else None
        code, walk = build_zone_walkthrough_snippet(zones_data, world, build=build, lighting_payload=payload, colorscript=cs_data)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(code)
        if st_out:
            os.makedirs(os.path.dirname(os.path.abspath(st_out)), exist_ok=True)
            with open(st_out, "w", encoding="utf-8", newline="\n") as fh:
                json.dump({"world": world, **walk}, fh, indent=2)
        secs = int(math.ceil(ss.walk_seconds(len(walk["stations"]))))
        print(json.dumps({
            "status": "pass",
            "summary": f"wrote LightingZone walkthrough ({len(walk['stations'])} stations across {len(walk['zones'])} zone(s), ~{secs} s) -> {out_path}",
            "next_action": f"execute {out_path} in Studio Edit mode",
            "stations": [s["name"] for s in walk["stations"]],
            "zones": walk["zones"],
            "seconds": secs,
        }))
        return 0
    if cmd == "score-zones":
        if len(rest) < 2:
            print(json.dumps({"status": "fail", "summary": "usage: score-zones <shots_dir_or_swatches.json> <colorscript.json>", "next_action": "pass samples and colorscript JSON"}))
            return 2
        max_de = float(_flag(rest, "--max-delta-e") or 18.0)
        max_rd = float(_flag(rest, "--max-rgb-dist") or 45.0)
        rep = score_zone_swatches(rest[0], rest[1], max_delta_e=max_de, max_rgb_dist=max_rd)
        print(json.dumps(rep))
        return 0 if rep["status"] == "pass" else 1
    if cmd == "compare":
        if len(rest) < 2:
            print(json.dumps({"status": "fail", "summary": "usage: compare <shots_dir> <identity.json>", "next_action": "pass shots dir and identity.json"}))
            return 2
        rep = compare_stations_to_refs(rest[0], rest[1])
        print(json.dumps(rep))
        return 0 if rep["status"] == "pass" else 1
    if cmd == "watch":
        return ss.main(["watch"] + rest)
    return ss.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
