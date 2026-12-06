"""studio_look.py — Studio-native lighting compilation, station capture snippets, and Refs-vs-Studio comparison.

    python kit/world/studio_look.py snippet <stations.json> <out.luau> --world <Name> [--build <key>]
                                   [--blueprint <bp.json>] [--refs <identity.json>] [--colorscript <zones.json>]
    python kit/world/studio_look.py compare <shots_dir> <identity.json>
    python kit/world/studio_look.py watch   <shots_dir> --match <scratch_name> [--stations a,b,c] [--world <Name>] [--wait 240]

Builds on kit/world/studio_shots.py and kit/world/refs.py so Roblox Studio station captures run under real
compiled Roblox Lighting, Atmosphere, Clouds, Sky, Bloom, ColorCorrection, SunRays, and DepthOfField (plus
native MeshParts), and measures captured Studio PNGs directly against REFS.md / identity.json.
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
    return code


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
