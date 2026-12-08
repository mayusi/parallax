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
        "tile_studs": 3.5,
        "tint": (0.14, 0.30, 0.24),
        "rough_mul": 1.05,
        "normal_str": 0.95,
        "disp_scale": 0.01,
        "grime": 0.14,
        "macro_var": 0.18,
    },
    "awning_burgundy_canvas": {
        "ph": None,
        "fallback": "fabric_awning",
        "tile_studs": 3.5,
        "tint": (0.42, 0.14, 0.15),
        "rough_mul": 1.05,
        "normal_str": 0.95,
        "disp_scale": 0.01,
        "grime": 0.14,
        "macro_var": 0.18,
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
    if not maps.get("color"):
        fb = arch_pbr.resolve_role_spec(str(cfg.get("fallback") or "concrete_weathered"))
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


def generate_graphic_textures(out_dir: str) -> dict[str, str]:
    """Generate crisp, authentic graphic storytelling textures (storefront signboard, chalkboard menu,
    interior menu board, framed wall art paintings, and botanical leaf alpha sprite)."""
    os.makedirs(out_dir, exist_ok=True)
    expected = {
        "sign_storefront": os.path.join(out_dir, "sign_roast_bloom.png"),
        "chalkboard_menu": os.path.join(out_dir, "chalkboard_menu.png"),
        "wall_art_1": os.path.join(out_dir, "wall_art_1.png"),
        "wall_art_2": os.path.join(out_dir, "wall_art_2.png"),
        "leaf_sprig": os.path.join(out_dir, "botanical_leaf_sprig.png"),
    }
    if all(os.path.isfile(p) and os.path.getsize(p) > 0 for p in expected.values()):
        return expected

    from PIL import Image, ImageDraw, ImageFilter

    out: dict[str, str] = {}

    # 1. Storefront Fascia Signboard: "ROAST & BLOOM" in warm brushed gold on deep forest enamel!
    sign_path = os.path.join(out_dir, "sign_roast_bloom.png")
    img = Image.new("RGB", (1536, 384), (20, 42, 34))
    draw = ImageDraw.Draw(img)
    # Subtle vintage enamel grain & border molding
    rng = random.Random(42)
    for _ in range(1800):
        x, y = rng.randrange(1536), rng.randrange(384)
        v = rng.randint(-6, 6)
        draw.point((x, y), fill=(max(0, 20 + v), max(0, 42 + v), max(0, 34 + v)))
    draw.rectangle([18, 18, 1518, 366], outline=(212, 174, 98), width=5)
    draw.rectangle([30, 30, 1506, 354], outline=(168, 134, 72), width=2)
    f_big = _load_font(128, bold=True)
    f_sub = _load_font(44, bold=False)
    draw.text((768, 148), "ROAST & BLOOM", fill=(238, 204, 128), font=f_big, anchor="mm")
    draw.text((768, 286), "ARTISAN ESPRESSO  •  BAKERY  •  EST. 1928", fill=(214, 198, 164), font=f_sub, anchor="mm")
    img.save(sign_path)
    out["sign_storefront"] = sign_path

    # 2. Sidewalk A-Frame Chalkboard Menu
    chalk_path = os.path.join(out_dir, "chalkboard_menu.png")
    ch = Image.new("RGB", (768, 1024), (28, 31, 33))
    d2 = ImageDraw.Draw(ch)
    for _ in range(3000):
        x, y = rng.randrange(768), rng.randrange(1024)
        v = rng.randint(24, 42)
        d2.point((x, y), fill=(v, v + 2, v + 3))
    d2.rectangle([28, 28, 740, 996], outline=(228, 224, 210), width=4)
    d2.text((384, 120), "FRESH BREWED", fill=(246, 216, 136), font=_load_font(68, bold=True), anchor="mm")
    d2.text((384, 196), "DAILY SPECIALS", fill=(232, 232, 226), font=_load_font(42, bold=False), anchor="mm")
    d2.line([(120, 244), (648, 244)], fill=(210, 205, 192), width=3)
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
        d2.text((84, yy), label, fill=(236, 234, 226), font=f_it, anchor="lm")
        d2.text((684, yy), price, fill=(242, 208, 134), font=f_it, anchor="rm")
    d2.text((384, 922), "COME ON IN — OPEN TIL 9PM", fill=(182, 218, 186), font=_load_font(34, bold=True), anchor="mm")
    ch.save(chalk_path)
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

    # 4. Crisp Botanical Leaf Sprig Alpha Sprite (512x512 RGBA for Geometry Nodes street trees & ivy!)
    leaf_path = os.path.join(out_dir, "botanical_leaf_sprig.png")
    lf = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    dl = ImageDraw.Draw(lf)
    # Woody central twig
    dl.line([(256, 498), (256, 72)], fill=(78, 58, 38, 255), width=9)
    # 9 overlapping organic botanical leaves with midrib veins & subtle hue variation
    leaf_specs = [
        (256, 92, 0.0, 62, 118, (64, 118, 46)),
        (178, 168, -42.0, 56, 112, (56, 108, 42)),
        (334, 168, 42.0, 56, 112, (70, 124, 50)),
        (158, 266, -54.0, 62, 122, (52, 102, 38)),
        (354, 266, 54.0, 62, 122, (66, 118, 46)),
        (174, 368, -46.0, 54, 108, (48, 96, 36)),
        (338, 368, 46.0, 54, 108, (60, 110, 44)),
        (210, 212, -22.0, 46, 94, (74, 130, 52)),
        (302, 314, 24.0, 48, 96, (58, 112, 44)),
    ]
    for cx, cy, ang_deg, rw, rh, col in leaf_specs:
        sub = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ds = ImageDraw.Draw(sub)
        # Pointed oval leaf silhouette
        pts = []
        for k in range(28):
            th = 2.0 * math.pi * (k / 28.0)
            px = 128 + math.sin(th) * rw * (0.85 + 0.15 * math.cos(th))
            py = 128 - math.cos(th) * rh * 0.5
            pts.append((px, py))
        ds.polygon(pts, fill=(*col, 255))
        # Lighter midrib + side veins
        vein = (min(255, col[0] + 24), min(255, col[1] + 28), min(255, col[2] + 16), 220)
        ds.line([(128, 128 + rh * 0.45), (128, 128 - rh * 0.42)], fill=vein, width=3)
        rot = sub.rotate(-ang_deg, resample=Image.BICUBIC, expand=False)
        lf.alpha_composite(rot, dest=(int(cx - 128), int(cy - 128)))
    lf.save(leaf_path)
    out["leaf_sprig"] = leaf_path

    return out


# ------------------------------------------------------------------ Blender Cycles Multi-Layer Shader Builders
def build_v4_material(
    mat_name: str,
    role: str,
    style_mode: str = "cinema_blender",
    uv_mode: str = "uv",
    overrides: dict[str, Any] | None = None,
):
    """Build a multi-layer anti-tiling weathered PBR material in Blender Cycles with 3-style support."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    cfg, maps = resolve_v4_maps(role)
    if overrides:
        cfg.update(overrides)

    tile_studs = max(0.5, float(cfg.get("tile_studs", 7.0)))
    tint = tuple(float(c) for c in (cfg.get("tint") or (1.0, 1.0, 1.0))[:3])
    rough_mul = float(cfg.get("rough_mul", 1.0))
    metal_val = float(cfg.get("metal", 0.0))
    norm_str = float(cfg.get("normal_str", 1.0))
    disp_scale = float(cfg.get("disp_scale", 0.02))
    grime_amt = float(cfg.get("grime", 0.20))
    macro_var = float(cfg.get("macro_var", 0.20))
    wetness = float(cfg.get("wetness", 0.0))

    if style_mode == "stylized_aaa":
        norm_str *= 0.48
        macro_var *= 0.65
        rough_mul = max(0.55, rough_mul * 1.12)
        disp_scale = 0.0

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

    use_box = uv_mode == "box"
    tc = nt.nodes.new("ShaderNodeTexCoord")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.0 / tile_studs, 1.0 / tile_studs, 1.0 / tile_studs)
    if use_box:
        nt.links.new(geo.outputs["Position"], mp.inputs["Vector"])
    else:
        nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    def _tex(path: str, non_color: bool):
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = _load(path, non_color=non_color)
        if use_box:
            tn.projection = "BOX"
            tn.projection_blend = 0.25
        nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
        return tn

    # 1. Base Albedo + Tint + Scan AO + Dual-Scale Macro Grunge Breakup (kills visible brick/stone tiling!)
    if maps.get("color"):
        t_col = _tex(maps["color"], non_color=False)
        col_out = t_col.outputs["Color"]

        if style_mode == "stylized_aaa":
            hsv = nt.nodes.new("ShaderNodeHueSaturation")
            hsv.inputs["Saturation"].default_value = 1.24
            hsv.inputs["Value"].default_value = 1.06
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

    # Dual-scale low-frequency world-space macro weathering variation (breaks repeating patterns!)
    if macro_var > 0.01:
        n_mac = nt.nodes.new("ShaderNodeTexNoise")
        n_mac.inputs["Scale"].default_value = 0.09
        n_mac.inputs["Detail"].default_value = 5.0
        n_mac.inputs["Roughness"].default_value = 0.62
        nt.links.new(geo.outputs["Position"], n_mac.inputs["Vector"])
        ramp_m = nt.nodes.new("ShaderNodeValToRGB")
        ramp_m.color_ramp.elements[0].position = 0.28
        ramp_m.color_ramp.elements[0].color = (0.70, 0.68, 0.64, 1.0)
        ramp_m.color_ramp.elements[1].position = 0.76
        ramp_m.color_ramp.elements[1].color = (1.06, 1.04, 1.02, 1.0)
        nt.links.new(n_mac.outputs["Fac"], ramp_m.inputs["Fac"])
        mix_mac = nt.nodes.new("ShaderNodeMix")
        mix_mac.data_type = "RGBA"
        mix_mac.blend_type = "MULTIPLY"
        mix_mac.inputs["Factor"].default_value = macro_var
        nt.links.new(col_out, mix_mac.inputs[6])
        nt.links.new(ramp_m.outputs["Color"], mix_mac.inputs[7])
        col_out = mix_mac.outputs[2]

    # Geometric Cycles crevice AO (darkens corners, cornice undersides, window reveals!)
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 2.6
    nt.links.new(col_out, ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.48 if style_mode != "stylized_aaa" else 0.35
    nt.links.new(col_out, mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    col_out = mix_ao.outputs[2]

    # World-Z base-of-wall rising dampness / sidewalk splash grime
    if grime_amt > 0.01:
        sep = nt.nodes.new("ShaderNodeSeparateXYZ")
        nt.links.new(geo.outputs["Position"], sep.inputs["Vector"])
        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.inputs["From Min"].default_value = 0.2
        mr.inputs["From Max"].default_value = 3.8
        mr.inputs["To Min"].default_value = grime_amt
        mr.inputs["To Max"].default_value = 0.0
        nt.links.new(sep.outputs["Z"], mr.inputs["Value"])
        mix_g = nt.nodes.new("ShaderNodeMix")
        mix_g.data_type = "RGBA"
        mix_g.blend_type = "MULTIPLY"
        mix_g.inputs[7].default_value = (0.36, 0.34, 0.31, 1.0)
        nt.links.new(mr.outputs["Result"], mix_g.inputs["Factor"])
        nt.links.new(col_out, mix_g.inputs[6])
        col_out = mix_g.outputs[2]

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

    puddle_mask = None
    if wetness > 0.05 and style_mode != "stylized_aaa":
        n_pud = nt.nodes.new("ShaderNodeTexNoise")
        n_pud.inputs["Scale"].default_value = 0.075
        n_pud.inputs["Detail"].default_value = 5.0
        n_pud.inputs["Roughness"].default_value = 0.55
        nt.links.new(geo.outputs["Position"], n_pud.inputs["Vector"])
        ramp_p = nt.nodes.new("ShaderNodeValToRGB")
        lo_t = max(0.28, 0.64 - wetness * 0.30)
        ramp_p.color_ramp.elements[0].position = lo_t
        ramp_p.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        ramp_p.color_ramp.elements[1].position = min(0.95, lo_t + 0.10)
        ramp_p.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        nt.links.new(n_pud.outputs["Fac"], ramp_p.inputs["Fac"])
        puddle_mask = ramp_p.outputs["Color"]

        # Darken wet asphalt/stone albedo inside puddles (realistic wet absorption!)
        mix_wc = nt.nodes.new("ShaderNodeMix")
        mix_wc.data_type = "RGBA"
        mix_wc.blend_type = "MULTIPLY"
        mix_wc.inputs[7].default_value = (0.44, 0.45, 0.48, 1.0)
        nt.links.new(puddle_mask, mix_wc.inputs["Factor"])
        nt.links.new(col_out, mix_wc.inputs[6])
        col_out = mix_wc.outputs[2]

        # Drop puddle roughness to 0.025 mirror sheen!
        mix_wr = nt.nodes.new("ShaderNodeMix")
        mix_wr.data_type = "FLOAT"
        mix_wr.inputs["B"].default_value = 0.025
        nt.links.new(puddle_mask, mix_wr.inputs["Factor"])
        nt.links.new(rough_out, mix_wr.inputs["A"])
        rough_out = mix_wr.outputs["Result"]

        if "Coat Weight" in bsdf.inputs:
            nt.links.new(puddle_mask, bsdf.inputs["Coat Weight"])
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.015

    nt.links.new(col_out, bsdf.inputs["Base Color"])
    nt.links.new(rough_out, bsdf.inputs["Roughness"])

    # Metallic
    if maps.get("metallic") and metal_val > 0.05:
        t_m = _tex(maps["metallic"], non_color=True)
        nt.links.new(t_m.outputs["Color"], bsdf.inputs["Metallic"])
    else:
        bsdf.inputs["Metallic"].default_value = metal_val

    # 3. Normal Map (flattened cleanly inside mirror rain puddles!)
    if maps.get("normal"):
        t_n = _tex(maps["normal"], non_color=True)
        nm = nt.nodes.new("ShaderNodeNormalMap")
        if puddle_mask is not None:
            inv_p = nt.nodes.new("ShaderNodeMath")
            inv_p.operation = "SUBTRACT"
            inv_p.inputs[0].default_value = 1.0
            nt.links.new(puddle_mask, inv_p.inputs[1])
            mul_ns = nt.nodes.new("ShaderNodeMath")
            mul_ns.operation = "MULTIPLY"
            mul_ns.inputs[1].default_value = norm_str
            nt.links.new(inv_p.outputs["Value"], mul_ns.inputs[0])
            nt.links.new(mul_ns.outputs["Value"], nm.inputs["Strength"])
        else:
            nm.inputs["Strength"].default_value = norm_str
        nt.links.new(t_n.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    # 4. Subtle Cycles Bump/Displacement relief in cinema_blender mode
    if maps.get("displacement") and style_mode == "cinema_blender" and disp_scale > 0.002:
        t_d = _tex(maps["displacement"], non_color=True)
        disp = nt.nodes.new("ShaderNodeDisplacement")
        disp.inputs["Midlevel"].default_value = 0.5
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
    bsdf.inputs["Roughness"].default_value = roughness
    if emit_strength > 0.0 and "Emission Color" in bsdf.inputs:
        nt.links.new(tn.outputs["Color"], bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = emit_strength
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
