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
    if not maps.get("color") and cfg.get("scan"):
        maps = dict(arch_pbr.resolve_scan_maps(str(cfg["scan"])) or {})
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


def generate_graphic_textures(out_dir: str, force: bool = False) -> dict[str, str]:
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
    if (not force) and all(os.path.isfile(p) and os.path.getsize(p) > 0 for p in expected.values()):
        return expected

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
    sheen_w = float(cfg.get("sheen", 0.0))
    sheen_rough = float(cfg.get("sheen_roughness", 0.62))
    spec_ior_lvl = cfg.get("specular_ior_level")
    canvas_weave_bump = float(cfg.get("canvas_weave_bump", 0.0))
    micro_bump = float(cfg.get("micro_bump", 0.0))
    rough_var = float(cfg.get("rough_var", 0.0))
    splash_damp = float(cfg.get("splash_damp", 0.0))
    rain_streaks = float(cfg.get("rain_streaks", 0.0))

    if style_mode == "stylized_aaa":
        norm_str *= 0.48
        macro_var *= 0.65
        rough_mul = max(0.55, rough_mul * 1.12)
        disp_scale = 0.0
        canvas_weave_bump *= 0.45
        micro_bump *= 0.45
        rough_var *= 0.50
        splash_damp *= 0.45
        rain_streaks *= 0.45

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
    sep_xyz = None
    if grime_amt > 0.01 or splash_damp > 0.01:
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

    nt.links.new(col_out, bsdf.inputs["Base Color"])
    nt.links.new(rough_out, bsdf.inputs["Roughness"])

    # Fabric Sheen & Specular IOR Level (makes woven awning canvas read like matte cloth without washing out dark hues!)
    if sheen_w > 0.001:
        if "Sheen Weight" in bsdf.inputs:
            bsdf.inputs["Sheen Weight"].default_value = sheen_w
        elif "Sheen" in bsdf.inputs:
            bsdf.inputs["Sheen"].default_value = sheen_w
        if "Sheen Roughness" in bsdf.inputs:
            bsdf.inputs["Sheen Roughness"].default_value = sheen_rough
        if "Sheen Tint" in bsdf.inputs and getattr(bsdf.inputs["Sheen Tint"], "type", "") == "RGBA":
            bsdf.inputs["Sheen Tint"].default_value = (*tint, 1.0)
    if spec_ior_lvl is not None and "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = float(spec_ior_lvl)

    # Metallic
    if maps.get("metallic") and metal_val > 0.05:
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
):
    """Build backlit translucent alpha-cutout foliage shader with per-instance & world-space hue/value
    variation, subtle leaf cuticle specular sheen, vein micro-bump, and sunlit Translucent BSDF glow."""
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

    # Per-instance + dual-scale world-space variation (mixes warm sunlit yellow-green tips with deep emerald canopy!)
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
    nt.links.new(tex.outputs["Color"], hsv.inputs["Color"])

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

    # Warm chlorophyll backlit Translucent BSDF glow so golden-hour sun filters softly through leaves!
    hsv_tl = nt.nodes.new("ShaderNodeHueSaturation")
    hsv_tl.inputs["Hue"].default_value = 0.478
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
