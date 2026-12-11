"""typecraft.py — material-native lettering engine (Parallax UI v9, Pillar 4): six physically grounded lettering
shaders so UI display words belong to their world's material instead of wearing one uniform black sticker outline.

    python kit/ui/typecraft.py <identity>/<piece> --text "RELIC" --material cathedral_foil
        [--font Antique] [--size 240] [--fill #d8b25c] [--ink #18120e] [--light-angle -45]
        [--arc 0] [--lean 0] [--track 0.02] [--weight 700] [--widen 1.0] [--shear 0.0]
        [--wobble 0.0] [--seed 1] [--art assets/ui/art]

Materials:
  woodblock_ink     organic brush edge displacement, ink bleed into paper tooth, woodgrain dry-brush knockout
  engraved_metal    height/normal-mapped deboss/emboss bevels, dark cavity shadow, directional metallic catch-light
  cathedral_foil    brushed antique gold-leaf specular gradient, micro-crinkle normal highlight, warm rim bloom, hairline ink keyline
  optical_phosphor  crisp thin etched strokes + dual tight/wide phosphor halation + subtle chromatic edge fringe
  painted_brush     dry-brush bristle alpha modulation + painterly tonal fill variation + wet-edge pooling
  scissor_cut       upgraded Persona cut lettering with cold-press paper tooth and micro-deckled card edges

Writes <art>/<identity>/<piece>.png + <piece>.typecraft.json (golden route). Also wired into `letter.py --material`.
"""
import argparse
import json
import math
import os
import random
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy.ndimage import distance_transform_edt, gaussian_filter, map_coordinates, sobel

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import fonts as F  # noqa: E402

MATERIALS = (
    "woodblock_ink",
    "engraved_metal",
    "cathedral_foil",
    "optical_phosphor",
    "painted_brush",
    "scissor_cut",
)

MATERIAL_DEFAULTS = {
    "woodblock_ink": {"fill": "#1c1816", "ink": "#0f0c0a"},
    "engraved_metal": {"fill": "#c8a355", "ink": "#1f1810"},
    "cathedral_foil": {"fill": "#dbb55e", "ink": "#1a130d"},
    "optical_phosphor": {"fill": "#6effa8", "ink": "#0a1c14"},
    "painted_brush": {"fill": "#c4382c", "ink": "#1b1210"},
    "scissor_cut": {"fill": "#f2efe8", "ink": "#111010"},
}


def emit(status, summary, next_action, **extra):
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def hex_rgb(s, default=(240, 240, 240)):
    if not isinstance(s, str) or not s.startswith("#") or len(s) != 7:
        return default
    return tuple(int(s[i:i + 2], 16) for i in (1, 3, 5))


def resolve_font_file(name):
    """Resolve a font family folder OR Roblox Enum.Font name through fonts.json -> path or None."""
    if not name:
        return None
    fdir = F.fonts_dir()

    def _pick_from_folder(folder):
        if not os.path.isdir(folder):
            return None
        files = sorted(f for f in os.listdir(folder) if f.lower().endswith((".ttf", ".otf")))
        if not files:
            return None
        files.sort(key=lambda f: (("italic" in f.lower()), ("[" in f), ("bold" not in f.lower()), f))
        return os.path.join(folder, files[0])

    # 1. Direct family folder match
    direct = _pick_from_folder(os.path.join(fdir, name.lower().replace(" ", "")))
    if direct:
        return direct

    # 2. Roblox Enum.Font mapping via fonts.json (exact or case-insensitive)
    man = F.manifest()
    fonts_map = man.get("fonts") or {}
    families_map = man.get("families") or {}
    enum_key = name if name in fonts_map else next((k for k in fonts_map if k.lower() == name.lower()), None)
    if enum_key:
        entry = fonts_map[enum_key]
        if entry.get("system"):
            r = F.resolve(enum_key)
            if r and r.get("path") and os.path.isfile(r["path"]):
                return r["path"]
        fam_key = entry.get("family")
        if fam_key and fam_key in families_map:
            fam_folder = families_map[fam_key].get("folder") or fam_key
            hit = _pick_from_folder(os.path.join(fdir, fam_folder))
            if hit:
                return hit

    # 3. Family manifest key match (case-insensitive)
    fam_key = name.lower().replace(" ", "")
    if fam_key in families_map:
        fam = families_map[fam_key]
        if fam.get("system"):
            for base in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/msttcorefonts", "/Library/Fonts"):
                p = os.path.join(base, f"{fam_key}.ttf")
                if os.path.isfile(p):
                    return p
        else:
            hit = _pick_from_folder(os.path.join(fdir, fam.get("folder") or fam_key))
            if hit:
                return hit
    return None


def _value_noise(h, w, scale, rng):
    """Smooth bilinear-upsampled coherent 2D value noise in [0, 1]."""
    gh = max(2, int(math.ceil(h / max(1.0, scale))) + 2)
    gw = max(2, int(math.ceil(w / max(1.0, scale))) + 2)
    grid = rng.random((gh, gw), dtype=np.float32)
    im = Image.fromarray((grid * 255.0).astype(np.uint8), "L").resize((w, h), Image.BICUBIC)
    return np.asarray(im, dtype=np.float32) / 255.0


def _fbm(h, w, scales, weights, rng):
    acc = np.zeros((h, w), dtype=np.float32)
    wsum = 0.0
    for sc, wt in zip(scales, weights):
        acc += _value_noise(h, w, sc, rng) * wt
        wsum += wt
    return acc / max(wsum, 1e-6)


def _aniso_noise(h, w, sx, sy, rng):
    """Directional stretched noise for brushed metal / woodgrain / paper fibers."""
    gh = max(2, int(math.ceil(h / max(1.0, sy))) + 2)
    gw = max(2, int(math.ceil(w / max(1.0, sx))) + 2)
    grid = rng.random((gh, gw), dtype=np.float32)
    im = Image.fromarray((grid * 255.0).astype(np.uint8), "L").resize((w, h), Image.BICUBIC)
    return np.asarray(im, dtype=np.float32) / 255.0


def _kern_pair_px(font, ff_path, prev_ch, ch, size):
    """OpenType kerning adjustment in px using FreeType pair advance delta (with fontTools fallback)."""
    try:
        pair = font.getlength(prev_ch + ch)
        single = font.getlength(prev_ch) + font.getlength(ch)
        return float(pair - single)
    except Exception:  # noqa: BLE001
        return 0.0


def _load_font(ff_path, size, weight=None):
    f = ImageFont.truetype(ff_path, size)
    if weight:
        try:
            axes = f.get_variation_axes()
            vals = []
            for ax in axes:
                nm = ax.get("name", b"")
                nm = nm.decode("latin-1") if isinstance(nm, bytes) else str(nm)
                if nm.lower() in ("weight", "wght"):
                    vals.append(max(ax["minimum"], min(ax["maximum"], weight)))
                else:
                    vals.append(ax["default"])
            f.set_variation_by_axes(vals)
        except Exception:  # noqa: BLE001
            pass
    return f


def layout_word_mask(text, ff_path, size_px, track=0.02, weight=None, arc=0.0, wobble=0.0,
                     widen=1.0, shear=0.0, lean=0.0, seed=1, ss=2, pad_em=0.45):
    """Rasterize word into a clean supersampled alpha mask + per-glyph boxes -> (alpha_f32, glyphs, ss_size)."""
    sz = max(16, int(round(size_px * ss)))
    font = _load_font(ff_path, sz, weight=weight)
    rnd = random.Random(seed)
    track_px = int(round(track * sz))

    glyphs = []
    x = 0.0
    prev_ch = None
    for ch in text:
        if ch == " ":
            x += sz * 0.30
            prev_ch = None
            continue
        if prev_ch is not None:
            x += _kern_pair_px(font, ff_path, prev_ch, ch, sz)
        box = font.getbbox(ch)
        if not box:
            prev_ch = ch
            continue
        gw = max(1, box[2] - box[0])
        rot = rnd.uniform(-wobble, wobble) if wobble else 0.0
        glyphs.append({"ch": ch, "x": int(round(x)), "box": box, "w": gw, "rot": rot, "dy": 0})
        x += gw + track_px
        prev_ch = ch

    if not glyphs:
        return None, [], sz

    total_w = max(1, int(round(x - track_px)))
    arc_room = 0
    if arc and total_w > 0:
        R = total_w / math.radians(arc)
        for g in glyphs:
            off = g["x"] + g["w"] / 2.0 - total_w / 2.0
            th = off / R
            g["x"] += int(round(R * math.sin(th) - off))
            g["dy"] += int(round(R * (1.0 - math.cos(th))))
            g["rot"] += -math.degrees(th)
        arc_room = int(abs(R) * (1.0 - math.cos(min(abs(math.radians(arc)) / 2.0, math.pi / 2.0)))) + 2

    asc, desc = font.getmetrics()
    line_h = max(1, asc + desc)
    margin = int(round(sz * pad_em)) + arc_room + 16
    W = total_w + 2 * margin
    H = line_h + 2 * margin
    mask = Image.new("L", (W, H), 0)
    dm = ImageDraw.Draw(mask)
    for g in glyphs:
        gx = margin + g["x"] - g["box"][0]
        gy = margin + g["dy"]
        if g["rot"]:
            rp = sz // 3 if abs(g["rot"]) < 15 else sz // 2
            tw = g["w"] + 2 * rp
            th_ = line_h + 2 * rp
            tmp = Image.new("L", (tw, th_), 0)
            ImageDraw.Draw(tmp).text((rp - g["box"][0], rp), g["ch"], font=font, fill=255)
            tmp = tmp.rotate(g["rot"], resample=Image.BICUBIC, expand=False)
            mask.paste(tmp, (gx - rp + g["box"][0], gy - rp), tmp)
        else:
            dm.text((gx, gy), g["ch"], font=font, fill=255)

    if shear:
        pad = int(abs(shear) * mask.height) + 2
        wide = Image.new("L", (mask.width + pad, mask.height), 0)
        wide.paste(mask, (0, 0))
        aff = (1, shear, -shear * wide.height if shear > 0 else 0, 0, 1, 0)
        mask = wide.transform(wide.size, Image.AFFINE, aff, resample=Image.BICUBIC)
    if widen and abs(widen - 1.0) > 1e-3:
        mask = mask.resize((max(1, int(round(mask.width * widen))), mask.height), Image.LANCZOS)
    if lean:
        mask = mask.rotate(lean, resample=Image.BICUBIC, expand=True)

    return np.asarray(mask, dtype=np.float32) / 255.0, glyphs, sz


def _light_vec(light_angle_deg):
    """Convert light angle in degrees (-45 = top-left in screen coords: x right, y down)."""
    rad = math.radians(light_angle_deg)
    # Screen convention: -45 deg -> light coming from top-left (-0.707, -0.707)
    # Wait: cos(-135)=-0.707, sin(-135)=-0.707. In Parallax identities, lighting.angle = -45 means top-left.
    # Let's map -45 to top-left: angle_screen = light_angle_deg - 90 so -45 -> -135 (top-left)!
    ang = math.radians(light_angle_deg - 90.0)
    lx, ly = math.cos(ang), math.sin(ang)
    lz = 0.65
    ln = math.sqrt(lx * lx + ly * ly + lz * lz)
    return lx / ln, ly / ln, lz / ln


# ---------------------------------------------------------------------------
# Six Material-Native Shaders
# ---------------------------------------------------------------------------

def shade_woodblock_ink(alpha, sz, fill_rgb, ink_rgb, light_angle, seed):
    """1. woodblock_ink: organic carved brush-edge displacement, ink bleed into cold-press paper tooth,
    light woodgrain dry-brush knockout, subtle ink pooling along stroke edges (NO cartoon outline)."""
    h, w = alpha.shape
    rng = np.random.default_rng(seed)

    # Organic hand-carved brush edge displacement
    disp_amp = max(1.2, sz * 0.014)
    dx = (_fbm(h, w, (sz * 0.14, sz * 0.05, sz * 0.02), (0.5, 0.35, 0.15), rng) - 0.5) * 2.0 * disp_amp
    dy = (_fbm(h, w, (sz * 0.14, sz * 0.05, sz * 0.02), (0.5, 0.35, 0.15), rng) - 0.5) * 2.0 * disp_amp
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    warped = np.clip(map_coordinates(alpha, [yy + dy, xx + dx], order=1, mode="constant", cval=0.0), 0.0, 1.0)

    # Distance inside/outside carved stroke
    inside = warped > 0.35
    dist_in = distance_transform_edt(inside).astype(np.float32)
    dist_out = distance_transform_edt(~inside).astype(np.float32)

    # Cold-press paper tooth + directional fiber bleed
    paper_fiber_h = _aniso_noise(h, w, max(6.0, sz * 0.08), max(1.8, sz * 0.012), rng)
    paper_fiber_v = _aniso_noise(h, w, max(1.8, sz * 0.012), max(6.0, sz * 0.08), rng)
    tooth = 0.6 * paper_fiber_h + 0.4 * paper_fiber_v

    bleed_r = max(2.0, sz * 0.024)
    bleed_field = np.clip(1.0 - dist_out / (bleed_r * (0.45 + 1.15 * tooth)), 0.0, 1.0)
    bleed_alpha = np.where(~inside, (bleed_field ** 1.7) * (0.28 + 0.32 * tooth), 0.0)

    # Woodgrain dry-brush knockout (fine horizontal cedar/cherry grain pressed by baren)
    grain_fine = _aniso_noise(h, w, max(18.0, sz * 0.32), max(1.5, sz * 0.010), rng)
    grain_med = _aniso_noise(h, w, max(35.0, sz * 0.60), max(3.0, sz * 0.025), rng)
    woodgrain = 0.65 * grain_fine + 0.35 * grain_med
    edge_zone = np.exp(-dist_in / max(3.0, sz * 0.045))
    # Stronger dry-brush tooth near edges, lighter subtle fiber texture inside broad strokes
    knockout = np.clip((woodgrain - 0.58) * (0.55 + 0.75 * edge_zone), 0.0, 0.48)
    body_alpha = np.clip(warped * (1.0 - knockout), 0.0, 1.0)

    # Sumi ink tonal pooling: slightly darker/richer where ink pools near stroke edge, slightly warmer/aged in thin bleed
    base = np.array(fill_rgb, dtype=np.float32)
    deep = np.array(ink_rgb, dtype=np.float32) * 0.7 + base * 0.3
    warm_bleed = np.clip(base * np.array([1.22, 1.10, 0.96], dtype=np.float32) + np.array([18.0, 12.0, 6.0], dtype=np.float32), 0, 255)

    pool = np.clip(np.exp(-dist_in / max(2.5, sz * 0.032)) * (0.6 + 0.4 * tooth), 0.0, 1.0)
    body_rgb = base[None, None, :] * (1.0 - 0.38 * pool[:, :, None]) + deep[None, None, :] * (0.38 * pool[:, :, None])
    # Subtle pigment mottling inside stroke
    mottle = (_fbm(h, w, (sz * 0.12, sz * 0.03), (0.6, 0.4), rng) - 0.5) * 22.0
    body_rgb = np.clip(body_rgb + mottle[:, :, None], 0, 255)

    out_a = np.clip(np.maximum(body_alpha, bleed_alpha), 0.0, 1.0)
    w_body = body_alpha / np.maximum(out_a, 1e-5)
    out_rgb = body_rgb * w_body[:, :, None] + warm_bleed[None, None, :] * (1.0 - w_body[:, :, None])

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = np.clip(out_a * 255.0, 0, 255).astype(np.uint8)
    return rgba


def shade_engraved_metal(alpha, sz, fill_rgb, ink_rgb, light_angle, seed):
    """2. engraved_metal: height/normal-mapped deboss/emboss bevels, dark recessed inner shadow,
    directional top-left metallic catch-light, anisotropic brushed brass/steel grain."""
    h, w = alpha.shape
    rng = np.random.default_rng(seed)
    lx, ly, lz = _light_vec(light_angle)

    inside = alpha > 0.4
    dist_in = distance_transform_edt(inside).astype(np.float32)
    dist_out = distance_transform_edt(~inside).astype(np.float32)

    # Chiseled bevel height field inside the glyph (smooth dome/bevel profile)
    bevel_px = max(3.5, sz * 0.055)
    height = np.clip(dist_in / bevel_px, 0.0, 1.0) ** 0.65
    height = gaussian_filter(height, sigma=max(0.8, sz * 0.006))

    # Brushed anisotropic metallic micro-grain (adds physical texture to normals & albedo)
    brush = _aniso_noise(h, w, max(20.0, sz * 0.35), max(1.4, sz * 0.008), rng)
    micro = _value_noise(h, w, max(2.0, sz * 0.015), rng)
    height_perturbed = height + (brush - 0.5) * 0.09 + (micro - 0.5) * 0.04

    # Surface normals via Sobel gradients of height field
    gx = sobel(height_perturbed, axis=1) * 1.8
    gy = sobel(height_perturbed, axis=0) * 1.8
    # Outward normal points away from ascending height
    nx, ny, nz = -gx, -gy, np.ones_like(gx) * 0.45
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
    nx, ny, nz = nx / nlen, ny / nlen, nz / nlen

    # Blinn-Phong diffuse + crisp directional metallic specular catch-light
    ndotl = np.clip(nx * lx + ny * ly + nz * lz, 0.0, 1.0)
    # Half-vector with viewer at (0, 0, 1)
    hx, hy, hz = lx, ly, lz + 1.0
    hlen = math.sqrt(hx * hx + hy * hy + hz * hz)
    hx, hy, hz = hx / hlen, hy / hlen, hz / hlen
    ndoth = np.clip(nx * hx + ny * hy + nz * hz, 0.0, 1.0)
    spec = (ndoth ** 18.0) * 1.15 + (ndoth ** 5.0) * 0.35

    # Directional inner recessed cavity shadow (shifted along light direction)
    sh_px = max(2, int(round(sz * 0.022)))
    sx = int(round(-lx * sh_px))
    sy = int(round(-ly * sh_px))
    shifted = np.roll(np.roll(alpha, sy, axis=0), sx, axis=1)
    inner_cav = np.clip(alpha - shifted, 0.0, 1.0)
    inner_cav = gaussian_filter(inner_cav, sigma=max(1.0, sz * 0.012)) * alpha

    # Directional top-left catch-light lip + opposite recessed rim
    base = np.array(fill_rgb, dtype=np.float32)
    shadow_col = np.array(ink_rgb, dtype=np.float32) * 0.7 + base * 0.12
    spec_col = np.clip(base * 0.45 + np.array([255.0, 246.0, 224.0], dtype=np.float32) * 0.55, 0, 255)

    # Subtle directional metallic gradient across the plaque face
    yy_n = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    xx_n = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    grad_l = np.clip(0.5 + 0.38 * (xx_n * lx + yy_n * ly), 0.15, 0.95)

    metal_albedo = base[None, None, :] * (0.68 + 0.24 * brush[:, :, None] + 0.18 * grad_l[:, :, None])
    lit = metal_albedo * (0.42 + 0.85 * ndotl[:, :, None]) + spec_col[None, None, :] * spec[:, :, None]
    # Darken recessed inner shadow cavity
    lit = lit * (1.0 - 0.65 * inner_cav[:, :, None]) + shadow_col[None, None, :] * (0.65 * inner_cav[:, :, None])

    # Crisp subtle outer cast shadow on opposite side of light + fine engraved outer rim
    cast_px = max(2, int(round(sz * 0.026)))
    cx = int(round(-lx * cast_px))
    cy = int(round(-ly * cast_px))
    cast_a = gaussian_filter(np.roll(np.roll(alpha, cy, axis=0), cx, axis=1), sigma=max(1.2, sz * 0.014)) * 0.62
    # Thin outer bevel catch-lip on lower-right opposite cavity
    lip_a = np.clip(1.0 - dist_out / max(1.5, sz * 0.014), 0.0, 1.0) * (1.0 - alpha)
    lip_dir = np.clip((-sobel(dist_out, axis=1) * lx - sobel(dist_out, axis=0) * ly), 0.0, 1.0)
    lip_mask = lip_a * np.clip(lip_dir * 1.4, 0.0, 1.0) * 0.55

    # Composite: cast shadow -> metal glyph -> subtle catch-lip
    out_a = np.clip(alpha + cast_a * (1.0 - alpha) + lip_mask * (1.0 - alpha), 0.0, 1.0)
    bg_rgb = shadow_col[None, None, :] * cast_a[:, :, None] + spec_col[None, None, :] * lip_mask[:, :, None]
    bg_w = np.maximum(cast_a + lip_mask, 1e-5)
    bg_rgb = bg_rgb / bg_w[:, :, None]
    out_rgb = lit * alpha[:, :, None] + bg_rgb * (1.0 - alpha[:, :, None])

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = np.clip(out_a * 255.0, 0, 255).astype(np.uint8)
    return rgba


def shade_cathedral_foil(alpha, sz, fill_rgb, ink_rgb, light_angle, seed):
    """3. cathedral_foil: brushed antique gold-leaf specular gradient, micro-crinkle normal highlight,
    warm rim bloom, hairline dark ink keyline (never muddy thick outlines)."""
    h, w = alpha.shape
    rng = np.random.default_rng(seed)
    lx, ly, lz = _light_vec(light_angle)

    inside = alpha > 0.45
    dist_in = distance_transform_edt(inside).astype(np.float32)
    dist_out = distance_transform_edt(~inside).astype(np.float32)

    # Brushed antique gold-leaf specular gradient (vertical + subtle diagonal sheen)
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    sheen_band = np.sin((yy * 2.2 + xx * 0.65) * math.pi) * 0.5 + 0.5
    brush = _aniso_noise(h, w, max(16.0, sz * 0.24), max(1.6, sz * 0.012), rng)

    base = np.array(fill_rgb, dtype=np.float32)
    champagne = np.clip(base * 1.28 + np.array([58.0, 52.0, 28.0], dtype=np.float32), 0, 255)
    antique_deep = np.clip(base * np.array([0.52, 0.43, 0.30], dtype=np.float32), 0, 255)

    # Micro-crinkle hammered gold-leaf normal map (ridged multi-octave foil crinkle)
    n1 = _value_noise(h, w, max(3.5, sz * 0.032), rng)
    n2 = _value_noise(h, w, max(1.8, sz * 0.014), rng)
    crinkle = 1.0 - np.abs(n1 * 2.0 - 1.0) * 0.65 - np.abs(n2 * 2.0 - 1.0) * 0.35
    bevel = np.clip(dist_in / max(3.0, sz * 0.038), 0.0, 1.0) ** 0.55
    surf = bevel * 0.72 + crinkle * 0.28 + (brush - 0.5) * 0.08

    gx = sobel(surf, axis=1) * 2.2
    gy = sobel(surf, axis=0) * 2.2
    nx, ny, nz = -gx, -gy, np.ones_like(gx) * 0.40
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
    nx, ny, nz = nx / nlen, ny / nlen, nz / nlen

    ndotl = np.clip(nx * lx + ny * ly + nz * lz, 0.0, 1.0)
    hx, hy, hz = lx, ly, lz + 1.0
    hlen = math.sqrt(hx * hx + hy * hy + hz * hz)
    spec = np.clip((nx * hx + ny * hy + nz * hz) / hlen, 0.0, 1.0) ** 14.0

    # Combine gold gradient + brushed reflection + crinkled specular highlights
    grad_k = np.clip(0.25 + 0.55 * sheen_band + 0.20 * brush, 0.0, 1.0)
    foil_rgb = antique_deep[None, None, :] * (1.0 - grad_k[:, :, None]) + base[None, None, :] * grad_k[:, :, None]
    foil_rgb = foil_rgb * (0.58 + 0.68 * ndotl[:, :, None]) + champagne[None, None, :] * (spec[:, :, None] * 0.95)
    # Subtle warm rim bevel highlight just inside the edge
    inner_rim = np.exp(-((dist_in - max(1.5, sz * 0.014)) ** 2) / max(2.0, (sz * 0.012) ** 2)) * alpha
    foil_rgb = np.clip(foil_rgb + champagne[None, None, :] * (inner_rim[:, :, None] * 0.28), 0, 255)

    # Hairline dark ink keyline hugging the outer edge (~1.5-2.5 px at SS)
    key_px = max(1.5, sz * 0.014)
    key_a = np.clip((key_px + 0.6 - dist_out) / 1.2, 0.0, 1.0) * (1.0 - alpha)
    key_col = np.array(ink_rgb, dtype=np.float32)

    # Warm amber rim bloom softly radiating behind the foil
    bloom_sigma = max(4.0, sz * 0.055)
    bloom_a = np.clip(gaussian_filter(alpha, sigma=bloom_sigma) * 0.52, 0.0, 0.58)
    bloom_col = np.clip(base * np.array([1.18, 0.96, 0.55], dtype=np.float32) + np.array([32.0, 16.0, 0.0], dtype=np.float32), 0, 255)

    # Composite back-to-front: warm bloom -> hairline dark keyline -> gold foil body
    out_a = bloom_a.copy()
    out_rgb = np.broadcast_to(bloom_col[None, None, :], (h, w, 3)).copy()

    # Over: hairline keyline
    a_k = key_a
    new_a = a_k + out_a * (1.0 - a_k)
    out_rgb = (key_col[None, None, :] * a_k[:, :, None] + out_rgb * (out_a * (1.0 - a_k))[:, :, None]) / np.maximum(new_a[:, :, None], 1e-5)
    out_a = new_a

    # Over: foil body
    a_f = alpha
    new_a = a_f + out_a * (1.0 - a_f)
    out_rgb = (foil_rgb * a_f[:, :, None] + out_rgb * (out_a * (1.0 - a_f))[:, :, None]) / np.maximum(new_a[:, :, None], 1e-5)
    out_a = new_a

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = np.clip(out_a * 255.0, 0, 255).astype(np.uint8)
    return rgba


def shade_optical_phosphor(alpha, sz, fill_rgb, ink_rgb, light_angle, seed):
    """4. optical_phosphor: crisp thin etched strokes + dual tight/wide phosphor halation
    + subtle chromatic edge fringe (optical HUD / rangefinder reticle aesthetic)."""
    h, w = alpha.shape
    inside = alpha > 0.35
    dist_in = distance_transform_edt(inside).astype(np.float32)

    # Crisp thin etched core: boost stroke boundary brightness, gently hollow thick stroke centers like etched glass
    etch_w = max(2.0, sz * 0.022)
    edge_band = np.clip(1.0 - np.maximum(0.0, dist_in - etch_w) / max(2.0, sz * 0.03), 0.52, 1.0)
    core = alpha * edge_band

    # Subtle optical micro-scanline modulation
    yy = np.arange(h, dtype=np.float32)[:, None]
    scan = 0.93 + 0.07 * np.sin(yy * (math.pi * 2.0 / max(3.0, sz * 0.022)))
    core_mod = core * scan

    # Dual tight + wide phosphor halation
    tight_sigma = max(2.0, sz * 0.022)
    wide_sigma = max(7.5, sz * 0.095)
    tight = gaussian_filter(core, sigma=tight_sigma)
    wide = gaussian_filter(core, sigma=wide_sigma)

    # Subtle lateral chromatic aberration fringe (R shifted +px, B shifted -px on optical glow)
    shift = max(1, int(round(sz * 0.012)))
    fringe_r = np.roll(tight * 0.75 + wide * 0.45, shift, axis=1)
    fringe_g = tight * 0.75 + wide * 0.45
    fringe_b = np.roll(tight * 0.75 + wide * 0.45, -shift, axis=1)

    base = np.array(fill_rgb, dtype=np.float32)
    hot_core = np.clip(base * 0.42 + np.array([255.0, 255.0, 255.0], dtype=np.float32) * 0.58, 0, 255)

    # Chromatic edge tint: slight warm red-shift right, cyan/blue-shift left on outer halation
    rgb = np.zeros((h, w, 3), dtype=np.float32)
    rgb[:, :, 0] = np.clip(hot_core[0] * core_mod + base[0] * fringe_r * 0.95 + 85.0 * np.maximum(0.0, fringe_r - fringe_g), 0, 255)
    rgb[:, :, 1] = np.clip(hot_core[1] * core_mod + base[1] * fringe_g * 0.95, 0, 255)
    rgb[:, :, 2] = np.clip(hot_core[2] * core_mod + base[2] * fringe_b * 0.95 + 95.0 * np.maximum(0.0, fringe_b - fringe_g), 0, 255)

    # Smooth translucent alpha combining crisp core + tight & wide halation
    glow_a = np.clip(tight * 0.68 + wide * 0.42 + np.maximum(fringe_r, fringe_b) * 0.25, 0.0, 0.88)
    out_a = np.clip(np.maximum(core_mod, glow_a), 0.0, 1.0)
    # Normalize premultiplied glow RGB for un-premultiplied RGBA PNG output
    norm_rgb = np.clip(rgb / np.maximum(out_a[:, :, None], 0.18), 0, 255)
    # Keep hot core crisp and saturated
    out_rgb = norm_rgb * (1.0 - core_mod[:, :, None]) + hot_core[None, None, :] * core_mod[:, :, None]

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = np.clip(out_a * 255.0, 0, 255).astype(np.uint8)
    return rgba


def shade_painted_brush(alpha, sz, fill_rgb, ink_rgb, light_angle, seed):
    """5. painted_brush: dry-brush bristle alpha modulation, hand-lettered organic edge displacement,
    painterly tonal fill variation, and subtle wet-edge pigment pooling."""
    h, w = alpha.shape
    rng = np.random.default_rng(seed)

    # Angled bristle noise (~20 deg brush stroke direction)
    bristle_1 = _aniso_noise(h, w, max(18.0, sz * 0.30), max(1.6, sz * 0.011), rng)
    bristle_2 = _aniso_noise(h, w, max(10.0, sz * 0.16), max(2.4, sz * 0.018), rng)
    bristle = 0.6 * bristle_1 + 0.4 * bristle_2

    # Organic hand-painted edge wobble along stroke axis
    disp = max(1.4, sz * 0.016)
    dx = (bristle - 0.5) * 2.4 * disp
    dy = (_fbm(h, w, (sz * 0.10, sz * 0.03), (0.65, 0.35), rng) - 0.5) * 1.6 * disp
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    warped = np.clip(map_coordinates(alpha, [yy + dy, xx + dx], order=1, mode="constant", cval=0.0), 0.0, 1.0)

    inside = warped > 0.30
    dist_in = distance_transform_edt(inside).astype(np.float32)

    # Dry-brush alpha modulation: bristle tracks thin out near stroke boundaries and right-trailing tails
    xx_n = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    edge_fade = np.exp(-dist_in / max(3.5, sz * 0.048))
    dry_cut = np.clip((0.55 - bristle) * (0.45 + 0.85 * edge_fade + 0.25 * xx_n), 0.0, 0.62)
    out_a = np.clip(warped * (1.0 - dry_cut), 0.0, 1.0)

    # Painterly pigment variation: warm/cool glaze shifts + darker wet-edge pigment accumulation
    base = np.array(fill_rgb, dtype=np.float32)
    dark_pigment = np.clip(base * 0.62 + np.array(ink_rgb, dtype=np.float32) * 0.25, 0, 255)
    light_glaze = np.clip(base * 1.18 + np.array([24.0, 18.0, 10.0], dtype=np.float32), 0, 255)

    wash = _fbm(h, w, (sz * 0.22, sz * 0.08, sz * 0.025), (0.5, 0.35, 0.15), rng)
    wet_edge = np.exp(-((dist_in - max(1.5, sz * 0.018)) ** 2) / max(3.0, (sz * 0.022) ** 2)) * (warped > 0.25)

    paint_rgb = base[None, None, :] * (0.72 + 0.38 * wash[:, :, None]) + light_glaze[None, None, :] * ((bristle - 0.5).clip(0, 1)[:, :, None] * 0.35)
    paint_rgb = paint_rgb * (1.0 - 0.42 * wet_edge[:, :, None]) + dark_pigment[None, None, :] * (0.42 * wet_edge[:, :, None])

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.clip(paint_rgb, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = np.clip(out_a * 255.0, 0, 255).astype(np.uint8)
    return rgba


def shade_scissor_cut(alpha, sz, fill_rgb, ink_rgb, light_angle, seed):
    """6. scissor_cut: upgraded Persona cut-paper lettering with crisp ink outline, sharp offset shadow,
    micro-deckled scissor edge texture, and tactile cold-press paper tooth across paper fills & rim."""
    h, w = alpha.shape
    rng = np.random.default_rng(seed)

    # Subtle scissor-cut micro-variation on edge (much sharper/straighter than woodblock)
    inside = alpha > 0.45
    dist_out = distance_transform_edt(~inside).astype(np.float32)

    # Crisp ink outline + outer cut-paper rim
    ol_px = max(3.0, sz * 0.055)
    rim_px = max(2.0, sz * 0.032)
    # Slight deckled paper-cut modulation on the outer rim
    cut_jit = (_fbm(h, w, (sz * 0.16, sz * 0.05), (0.65, 0.35), rng) - 0.5) * max(1.4, sz * 0.018)
    ink_a = np.clip((ol_px + 0.75 - dist_out) / 1.5, 0.0, 1.0)
    rim_a = np.clip((ol_px + rim_px + cut_jit + 0.75 - dist_out) / 1.5, 0.0, 1.0)

    # Cold-press paper tooth texture (fine fiber grain + tonal variation)
    tooth = _fbm(h, w, (max(4.0, sz * 0.045), max(1.8, sz * 0.016), max(1.0, sz * 0.007)), (0.45, 0.35, 0.20), rng)
    fiber = _aniso_noise(h, w, max(8.0, sz * 0.10), max(1.5, sz * 0.010), rng)
    paper_tex = (0.65 * tooth + 0.35 * fiber - 0.5) * 26.0

    fill_col = np.array(fill_rgb, dtype=np.float32)
    ink_col = np.array(ink_rgb, dtype=np.float32)
    # Paper fill with authentic tooth grain (never flat constant RGB)
    paper_fill = np.clip(fill_col[None, None, :] + paper_tex[:, :, None], 0, 255)
    # Subtle off-white deckled card rim with tooth
    rim_col = np.clip(np.array([238.0, 234.0, 224.0], dtype=np.float32)[None, None, :] + paper_tex[:, :, None] * 1.15, 0, 255)
    # Ink with faint matte printing tooth
    ink_surf = np.clip(ink_col[None, None, :] + (tooth[:, :, None] - 0.5) * 14.0, 0, 255)

    # Hard offset cut-paper drop shadow
    sh_px = max(3, int(round(sz * 0.055)))
    sh_a = np.roll(np.roll(ink_a, sh_px, axis=0), sh_px, axis=1)

    # Composite back-to-front: shadow -> paper rim -> crisp ink outline -> textured letter fill
    out_a = sh_a * 0.92
    out_rgb = ink_surf.copy()

    for layer_rgb, layer_a in ((rim_col, rim_a), (ink_surf, ink_a), (paper_fill, alpha)):
        new_a = layer_a + out_a * (1.0 - layer_a)
        out_rgb = (layer_rgb * layer_a[:, :, None] + out_rgb * (out_a * (1.0 - layer_a))[:, :, None]) / np.maximum(new_a[:, :, None], 1e-5)
        out_a = new_a

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = np.clip(out_a * 255.0, 0, 255).astype(np.uint8)
    return rgba


SHADERS = {
    "woodblock_ink": shade_woodblock_ink,
    "engraved_metal": shade_engraved_metal,
    "cathedral_foil": shade_cathedral_foil,
    "optical_phosphor": shade_optical_phosphor,
    "painted_brush": shade_painted_brush,
    "scissor_cut": shade_scissor_cut,
}


def render_material(text, material, font="Antique", size=200, fill=None, ink=None, light_angle=-45.0,
                    arc=0.0, lean=None, track=0.02, weight=None, widen=1.0, shear=0.0, wobble=0.0,
                    seed=1, no_crop=False):
    """Render a word with one of the 6 material-native shaders -> (PIL.Image RGBA, meta dict) or (None, error_str)."""
    if material not in SHADERS:
        return None, f"unknown material '{material}' (choose: {', '.join(MATERIALS)})"
    ff = resolve_font_file(font)
    if not ff:
        return None, f"no pinned font '{font}' in {F.fonts_dir()}"
    if lean is None:
        lean = 0.0 if arc else (-4.0 if material == "scissor_cut" else 0.0)
    defaults = MATERIAL_DEFAULTS[material]
    fill_hex = fill or defaults["fill"]
    ink_hex = ink or defaults["ink"]
    fill_rgb = hex_rgb(fill_hex, hex_rgb(defaults["fill"]))
    ink_rgb = hex_rgb(ink_hex, hex_rgb(defaults["ink"]))

    ss = 2 if size >= 140 else 3
    pad_em = 0.55 if material in ("optical_phosphor", "cathedral_foil") else 0.42
    alpha, glyphs, sz = layout_word_mask(
        text, ff, size, track=track, weight=weight, arc=arc, wobble=wobble,
        widen=widen, shear=shear, lean=lean, seed=seed, ss=ss, pad_em=pad_em,
    )
    if alpha is None or not glyphs:
        return None, "no glyphs drawn (check --text)"

    rgba_ss = SHADERS[material](alpha, sz, fill_rgb, ink_rgb, light_angle, seed)
    im = Image.fromarray(rgba_ss, "RGBA")
    if not no_crop:
        bb = im.getchannel("A").point(lambda v: 255 if v > 4 else 0).getbbox()
        if bb:
            im = im.crop((max(0, bb[0] - 4), max(0, bb[1] - 4), min(im.width, bb[2] + 4), min(im.height, bb[3] + 4)))
    out = im.resize((max(1, im.width // ss), max(1, im.height // ss)), Image.LANCZOS)
    meta = {
        "schema": 1,
        "kind": "typecraft",
        "material": material,
        "text": text,
        "font": font,
        "font_file": os.path.basename(ff),
        "size": size,
        "fill": fill_hex,
        "ink": ink_hex,
        "light_angle": light_angle,
        "arc": arc,
        "lean": lean,
        "track": track,
        "weight": weight,
        "widen": widen,
        "shear": shear,
        "wobble": wobble,
        "seed": seed,
        "out": [out.width, out.height],
        "about": f"typecraft {material} lettering '{text}' in {font} (light {light_angle} deg, arc {arc}, lean {lean})",
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return out, meta


def parser():
    ap = argparse.ArgumentParser()
    ap.add_argument("target")
    ap.add_argument("--text", required=True)
    ap.add_argument("--material", required=True, choices=list(MATERIALS))
    ap.add_argument("--font", default="Antique")
    ap.add_argument("--size", type=int, default=240)
    ap.add_argument("--fill", default=None)
    ap.add_argument("--ink", default=None)
    ap.add_argument("--light-angle", type=float, default=-45.0)
    ap.add_argument("--arc", type=float, default=0.0)
    ap.add_argument("--lean", type=float, default=None)
    ap.add_argument("--track", type=float, default=0.02)
    ap.add_argument("--weight", type=int, default=None)
    ap.add_argument("--widen", type=float, default=1.0)
    ap.add_argument("--shear", type=float, default=0.0)
    ap.add_argument("--wobble", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--no-crop", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--art", default="assets/ui/art")
    return ap


def main(argv=None):
    argv = list(argv) if argv is not None else sys.argv[1:]
    a = parser().parse_args(argv)
    if "/" not in a.target:
        return emit("fail", "typecraft: name the piece as <identity>/<name>",
                    'python kit/ui/typecraft.py reliquary/title --text "RELIQUARY" --material cathedral_foil --font Antique')
    ident, piece = a.target.split("/", 1)
    out, meta = render_material(
        text=a.text, material=a.material, font=a.font, size=a.size, fill=a.fill, ink=a.ink,
        light_angle=a.light_angle, arc=a.arc, lean=a.lean, track=a.track, weight=a.weight,
        widen=a.widen, shear=a.shear, wobble=a.wobble, seed=a.seed, no_crop=a.no_crop,
    )
    if out is None:
        return emit("fail", f"typecraft: {meta}", "check --font (lune run kit ui fonts fetch) and --material")
    out_dir = os.path.join(a.art, ident)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{piece}.png")
    side_path = os.path.join(out_dir, f"{piece}.typecraft.json")
    out.save(out_path)
    with open(side_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(meta, fh, indent=1)
    return emit(
        "pass",
        f"typecraft: {ident}/{piece}.png {out.width}x{out.height} — {a.material} '{a.text}' in {a.font}",
        f"use it as art:{ident}/{piece}; LOOK at it on the field it sits on",
        out=out_path.replace("\\", "/"),
        sidecar=side_path.replace("\\", "/"),
        material=a.material,
    )


if __name__ == "__main__":
    raise SystemExit(main())
