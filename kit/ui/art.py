"""art.py — the UI art every game needs, drawn in code (Pillow), white-on-transparent so ImageColor3 tints it.

    python kit/ui/art.py --out build/ui/art

Writes build/ui/art/<name>.png + art.json ({name: {size, slice}}). `kit upload` puts them on Roblox (ids.ui.<name>);
screen specs reference them as "image": "art:<name>" (the compiler resolves the id; the preview draws the PNG).

    ring        thick circle outline              cooldown rings (two-half gradient trick), selection circles
    disc        soft-edged filled circle          dots, pips, radial glows behind icons
    glow        radial falloff                    behind buttons / pickups / crosshair bloom
    vignette    dark edges, clear middle          damage flash, low health, focus
    scope_mask  black with a clear circular lens  sniper scopes (stretch to the screen; ScaleType Fit keeps it round)
    reticle     mil-dot crosshair with stadia     sniper reticle (drawn on a transparent 1024 canvas)
    panel       rounded rect, top highlight       9-slice panels/buttons (slice centre given in art.json)
    panel_line  rounded rect OUTLINE only         9-slice frames / sci-fi borders
    corner      L-shaped bracket                  sci-fi corner brackets (rotate 0/90/180/270)
    keycap      rounded key with a bottom lip     key hints: [E] Interact, [RMB] Scope
    gradient_v  white -> transparent, vertical    fades, light sweeps, panel sheen
    stripes     diagonal hazard stripes           warning bars, locked slots
    spark       four-point star                   UI particles (Ui.burst presets)
    shard       a sharp sliver                    UI particles: a hit's flying flecks
Everything is supersampled 4x then downscaled: anti-aliased edges, no jaggies.
"""

import argparse
import json
import math
import os
import sys

from PIL import Image, ImageDraw, ImageFilter
import numpy as np
from scipy import ndimage

SS = 4  # supersampling


def canvas(n):
    return Image.new("RGBA", (n * SS, n * SS), (255, 255, 255, 0))


def down(img, n):
    return img.resize((n, n), Image.LANCZOS)


def ring(n=256, width=0.12):
    img = canvas(n)
    d = ImageDraw.Draw(img)
    pad = 2 * SS
    w = int(n * SS * width)
    d.ellipse([pad, pad, n * SS - pad, n * SS - pad], outline=(255, 255, 255, 255), width=w)
    return down(img, n)


def disc(n=128, soft=0.18):
    img = canvas(n)
    d = ImageDraw.Draw(img)
    pad = int(n * SS * soft * 0.5)
    d.ellipse([pad, pad, n * SS - pad, n * SS - pad], fill=(255, 255, 255, 255))
    return down(img.filter(ImageFilter.GaussianBlur(n * SS * soft * 0.25)), n)


def radial(n, fn):
    img = Image.new("RGBA", (n, n), (255, 255, 255, 0))
    px = img.load()
    c = (n - 1) / 2
    for y in range(n):
        for x in range(n):
            r = math.hypot(x - c, y - c) / c
            px[x, y] = (255, 255, 255, max(0, min(255, int(255 * fn(r)))))
    return img


def glow(n=256):
    return radial(n, lambda r: (1 - min(r, 1)) ** 2.2)


def vignette(n=512):
    return radial(n, lambda r: max(0.0, (r - 0.55) / 0.6) ** 1.6 * 0.95)


def scope_mask(n=1024):
    # opaque black outside a circle, a soft dark rim inside the lens; tint with ImageColor3 (keep black)
    def fn(r):
        if r > 0.94:
            return 1.0
        if r > 0.86:
            return 0.55 + (r - 0.86) / 0.08 * 0.45  # the dark tube rim
        return max(0.0, (r - 0.62) / 0.24) ** 2 * 0.5  # lens edge darkening
    img = radial(n, fn)
    return Image.merge("RGBA", (*(Image.new("L", (n, n), 0),) * 3, img.getchannel("A")))


def reticle(n=1024):
    img = canvas(n)
    d = ImageDraw.Draw(img)
    S = n * SS
    c = S / 2
    thin, thick = max(2, int(S * 0.0016)), max(4, int(S * 0.0055))
    gap = S * 0.012
    # thick posts from the edge, thin wires in the middle
    for a, b in (((0, c), (S * 0.30, c)), ((S, c), (S * 0.70, c)), ((c, S), (c, S * 0.70))):
        d.line([a, b], fill=(255, 255, 255, 255), width=thick)
    d.line([(c, 0), (c, S * 0.30)], fill=(255, 255, 255, 255), width=thick)
    for a, b in (((S * 0.30, c), (c - gap, c)), ((c + gap, c), (S * 0.70, c)), ((c, S * 0.30), (c, c - gap)), ((c, c + gap), (c, S * 0.70))):
        d.line([a, b], fill=(255, 255, 255, 255), width=thin)
    # mil dots
    for k in range(1, 5):
        off = k * S * 0.04
        rr = S * 0.0045
        for (x, y) in ((c + off, c), (c - off, c), (c, c + off), (c, c - off)):
            d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=(255, 255, 255, 255))
    # bullet-drop stadia below the centre
    for k in range(1, 4):
        y = c + k * S * 0.05
        hw = S * (0.03 - k * 0.006)
        d.line([(c - hw, y), (c + hw, y)], fill=(255, 255, 255, 255), width=thin)
    rr = S * 0.003
    d.ellipse([c - rr, c - rr, c + rr, c + rr], fill=(255, 255, 255, 255))
    return down(img, n)


def panel(n=128, radius=0.22):
    img = canvas(n)
    d = ImageDraw.Draw(img)
    S = n * SS
    r = int(S * radius)
    d.rounded_rectangle([0, 0, S - 1, S - 1], radius=r, fill=(255, 255, 255, 255))
    # top highlight band (lighter) — reads as a lit surface once tinted
    hl = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(hl).rounded_rectangle([SS * 2, SS * 2, S - SS * 2, S * 0.5], radius=r, fill=(255, 255, 255, 40))
    out = down(img, n)
    # darken the lower half slightly (multiply) for a subtle gradient
    px = out.load()
    for y in range(n):
        k = 1 - 0.18 * (y / n)
        for x in range(n):
            p = px[x, y]
            px[x, y] = (int(p[0] * k), int(p[1] * k), int(p[2] * k), p[3])
    return out


def panel_line(n=128, radius=0.22, width=0.05):
    img = canvas(n)
    d = ImageDraw.Draw(img)
    S = n * SS
    d.rounded_rectangle([SS, SS, S - SS, S - SS], radius=int(S * radius), outline=(255, 255, 255, 255), width=int(S * width))
    return down(img, n)


def corner(n=64, width=0.14, length=0.8):
    img = canvas(n)
    d = ImageDraw.Draw(img)
    S = n * SS
    w = int(S * width)
    d.rectangle([0, 0, int(S * length), w], fill=(255, 255, 255, 255))
    d.rectangle([0, 0, w, int(S * length)], fill=(255, 255, 255, 255))
    return down(img, n)


def keycap(n=128):
    img = canvas(n)
    d = ImageDraw.Draw(img)
    S = n * SS
    r = int(S * 0.2)
    d.rounded_rectangle([0, int(S * 0.06), S - 1, S - 1], radius=r, fill=(150, 150, 150, 255))  # lip (darker)
    d.rounded_rectangle([0, 0, S - 1, int(S * 0.9)], radius=r, fill=(255, 255, 255, 255))
    return down(img, n)


def gradient_v(n=256):
    img = Image.new("RGBA", (n, n), (255, 255, 255, 0))
    px = img.load()
    for y in range(n):
        a = int(255 * (1 - y / (n - 1)))
        for x in range(n):
            px[x, y] = (255, 255, 255, a)
    return img


def stripes(n=128):
    img = canvas(n)
    d = ImageDraw.Draw(img)
    S = n * SS
    step = S // 4
    for k in range(-4, 9):
        x = k * step
        d.polygon([(x, S), (x + step // 2, S), (x + step // 2 + S, 0), (x + S, 0)], fill=(255, 255, 255, 255))
    return down(img, n)


# name -> (builder, size, 9-slice centre [left, top, right, bottom] in pixels or None)
def spark(n=64):
    """a four-point star with a hot core: the UI particle (Ui.burst presets tint it)"""
    img = canvas(n)
    d = ImageDraw.Draw(img)
    c, r, w = n * SS / 2, n * SS / 2 - SS, n * SS * 0.11
    d.polygon([(c, c - r), (c + w, c - w), (c + r, c), (c + w, c + w), (c, c + r), (c - w, c + w), (c - r, c), (c - w, c - w)],
              fill=(255, 255, 255, 255))
    return down(img, n)


def shard(n=64):
    """a sharp sliver (a comic hit's flying fleck): long, thin, pointed at both ends"""
    img = canvas(n)
    d = ImageDraw.Draw(img)
    c = n * SS / 2
    d.polygon([(c, SS), (c + n * SS * 0.13, c), (c, n * SS - SS), (c - n * SS * 0.13, c)], fill=(255, 255, 255, 255))
    return down(img, n)


# --------------------------------------------------------------------------- v10 High-Craft GFX Primitives
def _norm_grid(n):
    g = np.linspace(-1.0, 1.0, n, dtype=np.float32)
    xx, yy = np.meshgrid(g, g)
    return xx, yy


def _alpha_to_white_rgba(alpha, lum=None):
    a = np.clip(alpha, 0.0, 1.0).astype(np.float32)
    v = np.ones_like(a) if lum is None else np.clip(lum, 0.0, 1.0).astype(np.float32)
    v = np.where(a > (0.5 / 255.0), v, 0.0)
    rgba = np.stack([v, v, v, a], axis=-1)
    return Image.fromarray(np.clip(np.round(rgba * 255.0), 0, 255).astype(np.uint8), "RGBA")


def starburst(n=256):
    """sharp multi-ray anime/fighting-game hit-confirm starburst with hot radial core"""
    xx, yy = _norm_grid(n)
    r = np.hypot(xx, yy)
    ang = np.arctan2(yy, xx)
    # 8 long primary tapered spikes + 8 shorter secondary offset spikes
    sp1 = np.power(np.clip(np.cos(4.0 * ang) ** 2, 0.0, 1.0), 14.0) * np.clip(1.0 - r / 0.96, 0.0, 1.0) ** 1.4
    sp2 = np.power(np.clip(np.sin(4.0 * ang) ** 2, 0.0, 1.0), 18.0) * np.clip(1.0 - r / 0.68, 0.0, 1.0) ** 1.3 * 0.78
    # Fine micro-needles for high-energy hit flash
    sp3 = np.power(np.clip(np.cos(8.0 * ang + 0.39) ** 2, 0.0, 1.0), 26.0) * np.clip(1.0 - r / 0.54, 0.0, 1.0) * 0.55
    core = np.exp(-(r * r) / 0.028)
    halo = np.exp(-(r * r) / 0.14) * 0.35
    alpha = np.clip(core + halo + (sp1 + sp2 + sp3) * 1.35, 0.0, 1.0)
    alpha *= np.clip((1.0 - r) / 0.06, 0.0, 1.0)
    return _alpha_to_white_rgba(alpha)


def slash_arc(n=256):
    """tapered crescent katana/energy slash arc with razor leading edge and soft motion wake"""
    xx, yy = _norm_grid(n)
    # Shift pivot slightly so the crescent sweeps diagonally across the canvas
    px, py = xx + 0.18, yy + 0.18
    r = np.hypot(px, py)
    ang = np.arctan2(py, px)
    # Center sweep around -45 deg (upper-left to lower-right crescent), spanning ~150 deg
    rel = ((ang - (-math.pi * 0.25) + math.pi) % (2.0 * math.pi)) - math.pi
    span = math.pi * 0.44
    t_ang = np.clip(1.0 - (rel / span) ** 2, 0.0, 1.0)
    taper = np.power(t_ang, 1.35)

    r_outer = 0.86
    width = 0.26 * taper + 0.008
    # Razor-sharp outer leading edge, feathered inner trailing wake
    lead = 1.0 - np.clip((r - r_outer) / 0.018, 0.0, 1.0)
    trail = np.clip((r - (r_outer - width)) / np.maximum(width, 0.02), 0.0, 1.0)
    trail = np.power(trail, 1.8)
    crescent = lead * trail * (taper > 0.01)

    # Hot specular ridge right behind the razor edge
    ridge = np.exp(-((r - (r_outer - width * 0.22)) / np.maximum(width * 0.20, 0.012)) ** 2) * taper
    alpha = np.clip(crescent * 0.92 + ridge * 0.65, 0.0, 1.0) * np.clip(t_ang * 4.0, 0.0, 1.0)
    return _alpha_to_white_rgba(alpha)


def shockwave_ring(n=256):
    """expanding pressure shockwave ring with crisp outer crest and trailing inner dissipation"""
    xx, yy = _norm_grid(n)
    r = np.hypot(xx, yy)
    ang = np.arctan2(yy, xx)
    # Subtle azimuthal energy turbulence on the shock crest
    turb = 0.012 * np.sin(7.0 * ang) + 0.008 * np.cos(13.0 * ang + 1.1) + 0.005 * np.sin(23.0 * ang)
    r0 = 0.78 + turb
    # Crisp outer front + soft trailing inner gradient
    outer_cut = 1.0 - np.clip((r - r0) / 0.032, 0.0, 1.0)
    inner_wake = np.where(r <= r0, np.exp(-(np.maximum(0.0, r0 - r) / 0.14) ** 1.4), np.exp(-((r - r0) / 0.035) ** 2))
    crest = np.exp(-((r - (r0 - 0.015)) / 0.026) ** 2)
    az_mod = 0.85 + 0.15 * np.cos(5.0 * ang - 0.6)
    alpha = np.clip((outer_cut * inner_wake * 0.85 + crest * 0.60) * az_mod, 0.0, 1.0)
    alpha *= np.clip((1.0 - r) / 0.05, 0.0, 1.0)
    return _alpha_to_white_rgba(alpha)


def bokeh_orb(n=128):
    """photographic out-of-focus bokeh lens disc with subtle bright Fresnel rim"""
    xx, yy = _norm_grid(n)
    r = np.hypot(xx, yy)
    # Soft circular lens disc with gentle edge feather
    body = 1.0 - np.clip((r - 0.80) / 0.08, 0.0, 1.0)
    body = body * body * (3.0 - 2.0 * body)
    # Classic optical spherical-aberration bright outer rim + soft inner veil
    fresnel = np.exp(-((r - 0.74) / 0.10) ** 2) * 0.55
    center_soft = 0.34 + 0.14 * np.exp(-(r * r) / 0.25)
    alpha = np.clip(body * (center_soft + fresnel), 0.0, 1.0)
    return _alpha_to_white_rgba(alpha)


def dust_mote(n=64):
    """soft organic atmospheric dust speck with bright pinpoint center and airy halo"""
    xx, yy = _norm_grid(n)
    # Slightly elongated diagonal organic silhouette
    u = xx * 0.88 + yy * 0.48
    v = -xx * 0.48 + yy * 0.88
    r = np.hypot(u * 1.15, v * 0.90)
    core = np.exp(-(r * r) / 0.055)
    halo = np.exp(-(r * r) / 0.24) * 0.48
    alpha = np.clip(core + halo, 0.0, 1.0) * np.clip((0.95 - r) / 0.15, 0.0, 1.0)
    return _alpha_to_white_rgba(alpha)


def ember_flake(n=64):
    """irregular glowing cinder/ember flake with angular silhouette and hot white core"""
    xx, yy = _norm_grid(n)
    r = np.hypot(xx * 1.35, yy * 0.82)
    ang = np.arctan2(yy, xx)
    # Angular faceted cinder profile
    edge = 0.62 + 0.16 * np.cos(3.0 * ang + 0.5) + 0.10 * np.sin(5.0 * ang - 0.3) + 0.06 * np.cos(7.0 * ang)
    flake = 1.0 - np.clip((r - edge) / 0.10, 0.0, 1.0)
    flake = flake * flake * (3.0 - 2.0 * flake)
    core = np.exp(-(r * r) / 0.09)
    glow = np.exp(-(r * r) / 0.28) * 0.32
    alpha = np.clip(flake * 0.90 + core * 0.45 + glow, 0.0, 1.0) * np.clip((0.98 - np.hypot(xx, yy)) / 0.08, 0.0, 1.0)
    lum = np.clip(0.75 + 0.25 * core, 0.0, 1.0)
    return _alpha_to_white_rgba(alpha, lum=lum)


def ink_splat(n=256):
    """organic sumi ink splash with central burst, radiating tapered tendrils, and satellite droplets"""
    rng = np.random.default_rng(42)
    xx, yy = _norm_grid(n)
    r = np.hypot(xx, yy)
    ang = np.arctan2(yy, xx)

    # Organic lobed central body
    lobe = (
        0.34
        + 0.08 * np.sin(3.0 * ang + 0.7)
        + 0.06 * np.cos(5.0 * ang - 1.1)
        + 0.05 * np.sin(8.0 * ang + 0.4)
        + 0.03 * np.cos(13.0 * ang)
    )
    field = 1.0 - np.clip((r - lobe) / 0.025, 0.0, 1.0)

    # Radiating tapered ink streaks & teardrop tendrils
    n_rays = 11
    for i in range(n_rays):
        a0 = (i / n_rays) * 2.0 * math.pi + rng.uniform(-0.18, 0.18)
        length = rng.uniform(0.46, 0.88)
        w0 = rng.uniform(0.025, 0.055)
        ca, sa = math.cos(a0), math.sin(a0)
        along = xx * ca + yy * sa
        perp = np.abs(-xx * sa + yy * ca)
        t = np.clip(along / length, 0.0, 1.0)
        # Narrow neck widening into droplet tip
        w_prof = w0 * (1.0 - 0.65 * t + 0.45 * np.exp(-((t - 0.92) / 0.12) ** 2))
        in_ray = (along >= 0.0) & (along <= length)
        ray_a = np.where(in_ray, 1.0 - np.clip((perp - w_prof) / 0.014, 0.0, 1.0), 0.0)
        field = np.maximum(field, ray_a)

    # Detached satellite ink droplets
    for _ in range(18):
        da = rng.uniform(0.0, 2.0 * math.pi)
        dr = rng.uniform(0.42, 0.90)
        rad = rng.uniform(0.014, 0.046)
        dx = xx - math.cos(da) * dr
        dy = yy - math.sin(da) * dr
        d = np.hypot(dx, dy)
        drop = 1.0 - np.clip((d - rad) / 0.012, 0.0, 1.0)
        field = np.maximum(field, drop)

    # Subtle edge roughening via deterministic high-frequency noise
    noise = ndimage.gaussian_filter(rng.standard_normal((n, n)).astype(np.float32), sigma=1.4)
    noise /= max(1e-5, float(np.std(noise)))
    alpha = np.clip(field + noise * 0.06 * (field > 0.05) * (field < 0.95), 0.0, 1.0)
    alpha *= np.clip((0.99 - r) / 0.03, 0.0, 1.0)
    return _alpha_to_white_rgba(alpha)


def glass_crack(n=256):
    """radiating impact glass fracture spiderweb with crisp branching shards & concentric stress rings"""
    rng = np.random.default_rng(19)
    S = n * SS
    img = canvas(n)
    d = ImageDraw.Draw(img)
    cx, cy = S * 0.5, S * 0.5
    max_r = S * 0.47

    # 9 jagged radial primary fracture rays with forks
    n_rays = 9
    ray_pts = []
    for i in range(n_rays):
        base_a = (i / n_rays) * 2.0 * math.pi + rng.uniform(-0.15, 0.15)
        pts = [(cx, cy)]
        a = base_a
        segs = 7
        for s in range(1, segs + 1):
            a += rng.uniform(-0.12, 0.12)
            rr = max_r * (s / segs) * rng.uniform(0.92, 1.05)
            pts.append((cx + math.cos(a) * rr, cy + math.sin(a) * rr))
        ray_pts.append(pts)
        for s in range(len(pts) - 1):
            w = max(2, int(SS * (2.6 - 1.9 * (s / segs))))
            alpha_v = int(255 * (1.0 - 0.55 * (s / segs)))
            d.line([pts[s], pts[s + 1]], fill=(255, 255, 255, alpha_v), width=w)
            # Occasional jagged secondary branch fork
            if s in (2, 4) and rng.random() < 0.7:
                fa = base_a + rng.choice([-1.0, 1.0]) * rng.uniform(0.35, 0.72)
                flen = max_r * rng.uniform(0.14, 0.28)
                x0, y0 = pts[s]
                x1, y1 = x0 + math.cos(fa) * flen, y0 + math.sin(fa) * flen
                d.line([(x0, y0), (x1, y1)], fill=(255, 255, 255, int(alpha_v * 0.78)), width=max(1, w - 1))

    # Concentric polygonal spiderweb stress rings bridging adjacent radial cracks
    for ring_idx in (1, 2, 4):
        for i in range(n_rays):
            p0 = ray_pts[i][ring_idx]
            p1 = ray_pts[(i + 1) % n_rays][ring_idx]
            if rng.random() < 0.82:
                w = max(1, int(SS * (1.5 - 0.22 * ring_idx)))
                av = int(225 - 32 * ring_idx)
                d.line([p0, p1], fill=(255, 255, 255, av), width=w)

    # Impact epicenter crushed core glow
    cr = S * 0.038
    d.ellipse([cx - cr, cy - cr, cx + cr, cy + cr], fill=(255, 255, 255, 240))
    out = down(img, n)
    # Soft specular refraction bloom around the fracture lines
    glow_layer = out.filter(ImageFilter.GaussianBlur(radius=max(1.0, n / 96.0)))
    a_main = np.asarray(out, dtype=np.float32)[..., 3] / 255.0
    a_glow = np.asarray(glow_layer, dtype=np.float32)[..., 3] / 255.0
    return _alpha_to_white_rgba(np.clip(a_main + a_glow * 0.45, 0.0, 1.0))


def lens_flare_streak(n=256):
    """anamorphic horizontal optical lens flare streak with intense core pinch and halo ring"""
    xx, yy = _norm_grid(n)
    r = np.hypot(xx, yy)
    # Primary razor-thin anamorphic horizontal streak
    h_main = np.exp(-((yy / 0.032) ** 2)) * np.exp(-((xx / 0.78) ** 2))
    # Secondary wide soft horizontal optical veil
    h_wide = np.exp(-((yy / 0.11) ** 2)) * np.exp(-((xx / 0.62) ** 2)) * 0.42
    # Subtle vertical cross pinch
    v_pinch = np.exp(-((xx / 0.045) ** 2)) * np.exp(-((yy / 0.34) ** 2)) * 0.48
    # Hot starburst center core + subtle secondary circular optical ghost ring
    core = np.exp(-(r * r) / 0.016)
    ghost_ring = np.exp(-((r - 0.42) / 0.035) ** 2) * 0.24
    alpha = np.clip(h_main * 0.95 + h_wide + v_pinch + core + ghost_ring, 0.0, 1.0)
    # Smooth border taper so edge never clips against quad bounds
    border = np.clip((1.0 - np.abs(xx)) / 0.08, 0.0, 1.0) * np.clip((1.0 - np.abs(yy)) / 0.08, 0.0, 1.0)
    return _alpha_to_white_rgba(alpha * border)


def condensation_drops(n=256):
    """cluster of translucent glass condensation droplets with refractive dome rim & specular catch-dots"""
    rng = np.random.default_rng(73)
    xx, yy = _norm_grid(n)
    alpha = np.zeros((n, n), dtype=np.float32)
    lum = np.zeros((n, n), dtype=np.float32)

    # Mix of larger gravity-stretched beads and fine mist micro-droplets
    drops = []
    for _ in range(10):
        drops.append((rng.uniform(-0.76, 0.76), rng.uniform(-0.76, 0.76), rng.uniform(0.08, 0.15), rng.uniform(1.05, 1.25)))
    for _ in range(28):
        drops.append((rng.uniform(-0.86, 0.86), rng.uniform(-0.86, 0.86), rng.uniform(0.025, 0.065), rng.uniform(0.95, 1.12)))

    for cx, cy, rad, stretch_y in drops:
        dx = (xx - cx) / rad
        dy = (yy - cy) / (rad * stretch_y)
        r = np.hypot(dx, dy)
        inside = 1.0 - np.clip((r - 0.92) / 0.12, 0.0, 1.0)
        inside = inside * inside * (3.0 - 2.0 * inside)
        if not np.any(inside > 1e-4):
            continue
        # Refractive dome rim + bottom caustic crescent + crisp top-left specular catch-dot
        rim = np.exp(-((r - 0.84) / 0.14) ** 2) * 0.65
        caustic = np.exp(-((r - 0.66) / 0.18) ** 2) * np.clip(dy * 0.8 + 0.3, 0.0, 1.0) * 0.55
        spec = np.exp(-(((dx + 0.34) ** 2 + (dy + 0.34) ** 2) / 0.055)) * 1.15
        drop_a = inside * np.clip(0.18 + rim * 0.72 + caustic * 0.50 + spec * 0.90, 0.0, 1.0)
        # Underside slightly darker grey, catch-dot pure white
        drop_l = np.clip(0.62 + 0.25 * (-dy) + 0.38 * spec + 0.20 * caustic, 0.45, 1.0)

        take = drop_a > alpha
        lum = np.where(take, drop_l, lum)
        alpha = np.maximum(alpha, drop_a)

    return _alpha_to_white_rgba(alpha, lum=lum)


ART = {
    "ring": (ring, 256, None),
    "disc": (disc, 128, None),
    "glow": (glow, 256, None),
    "vignette": (vignette, 512, None),
    "scope_mask": (scope_mask, 1024, None),
    "reticle": (reticle, 1024, None),
    "panel": (panel, 128, [32, 32, 96, 96]),
    "panel_line": (panel_line, 128, [32, 32, 96, 96]),
    "corner": (corner, 64, None),
    "keycap": (keycap, 128, [30, 30, 98, 90]),
    "gradient_v": (gradient_v, 256, None),
    "stripes": (stripes, 128, None),
    "spark": (spark, 64, None),
    "shard": (shard, 64, None),
    # v10 high-craft GFX primitives
    "starburst": (starburst, 256, None),
    "slash_arc": (slash_arc, 256, None),
    "shockwave_ring": (shockwave_ring, 256, None),
    "bokeh_orb": (bokeh_orb, 128, None),
    "dust_mote": (dust_mote, 64, None),
    "ember_flake": (ember_flake, 64, None),
    "ink_splat": (ink_splat, 256, None),
    "glass_crack": (glass_crack, 256, None),
    "lens_flare_streak": (lens_flare_streak, 256, None),
    "condensation_drops": (condensation_drops, 256, None),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    made = 0
    meta = {}
    for name, (fn, size, sl) in ART.items():
        path = os.path.join(a.out, f"{name}.png")
        meta[name] = {"size": size, "slice": sl}
        if os.path.isfile(path) and not a.force:
            continue
        fn(size).save(path)
        made += 1
    with open(os.path.join(a.out, "art.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1)
    print(json.dumps({"schema": 1, "status": "pass", "summary": f"ui art: {len(ART)} piece(s), {made} drawn", "next_action": "none — proceed"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
