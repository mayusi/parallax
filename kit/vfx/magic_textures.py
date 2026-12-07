"""magic_textures.py — Arcane Sovereign Magic Circles & Magic Skills Texture/Flipbook Pack generator.

Generates deterministic, high-contrast, pure-alpha RGBA PNG textures and 4x4 animated
flipbooks into build/textures/, matching recipe specs in assets/textures/, and registers
all entries in assets/effects/_textures.json.

Contents:
  1. Five ultra-crisp sacred-geometry / rune textures (2x supersampled):
     - magic_circle_celestial   (1024x1024, grid=1): Imperial Astrolabe / Celestial Orrery mandala
     - magic_circle_abyssal     (1024x1024, grid=1): Forbidden Eclipse Hexagram / Dark Ritual seal
     - magic_circle_tempest     (1024x1024, grid=1): High-Voltage Storm Array / Sky-Lock Octagram
     - magic_circle_solaris     (1024x1024, grid=1): Sacred Solar Cathedral Rose / Sun-Wheel mandala
     - magic_rune_pillar_band   (1024x512,  grid=1): Seamless H-tiling arcane light-curtain & glyph wall
  2. Four animated 4x4 flipbooks (16 frames, edge-clean, zero seam bleed):
     - magic_arcane_burst_fb    (1024x1024, grid=4, OneShot): Expanding starburst + arcane shock-ring + sparks
     - magic_fire_eruption_fb   (1024x1024, grid=4, OneShot) + 5-way lit variants (512x512)
     - magic_void_lightning_fb  (1024x1024, grid=4, Loop): Jagged branching high-voltage arcs
     - magic_shock_cloud_fb     (512x512,   grid=4, OneShot) + 5-way lit variants (512x512)

Usage:
  python kit/vfx/magic_textures.py [--out build/textures] [--specs assets/textures]
      [--registry assets/effects/_textures.json] [--sheet build/textures/magic_textures_sheet.png]
      [--no-register]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

TAU = math.pi * 2.0
LIT_SIDES: tuple[str, ...] = ("top", "left", "right", "back", "front")

FALLBACK_SPARKLES = "rbxasset://textures/particles/sparkles_main.dds"
FALLBACK_FIRE = "rbxasset://textures/particles/fire_main.dds"
FALLBACK_SMOKE = "rbxasset://textures/particles/smoke_main.dds"


# ---------------------------------------------------------------------------
# Shared geometry & compositing helpers
# ---------------------------------------------------------------------------

def _pol(cx: float, cy: float, r: float, ang: float) -> tuple[float, float]:
    return (cx + math.cos(ang) * r, cy + math.sin(ang) * r)


def _draw_ring(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, width: int, val: int = 255) -> None:
    bbox = (cx - r, cy - r, cx + r, cy + r)
    draw.ellipse(bbox, outline=val, width=max(1, width))


def _draw_arc_deg(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    start_deg: float,
    end_deg: float,
    width: int,
    val: int = 255,
) -> None:
    bbox = (cx - r, cy - r, cx + r, cy + r)
    draw.arc(bbox, start=start_deg, end=end_deg, fill=val, width=max(1, width))


def _draw_poly_ring(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    sides: int,
    rot: float,
    width: int,
    val: int = 255,
    step: int = 1,
) -> None:
    pts = [_pol(cx, cy, r, rot + (i * TAU) / sides) for i in range(sides)]
    for i in range(sides):
        p0 = pts[i]
        p1 = pts[(i + step) % sides]
        draw.line((p0, p1), fill=val, width=max(1, width))


def _draw_diamond(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    ang: float,
    val: int = 255,
    outline_w: int = 0,
) -> None:
    ca, sa = math.cos(ang), math.sin(ang)
    local = [(rx, 0.0), (0.0, ry), (-rx, 0.0), (0.0, -ry)]
    pts = [(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in local]
    if outline_w > 0:
        draw.polygon(pts, outline=val, width=outline_w)
    else:
        draw.polygon(pts, fill=val)


def _draw_rune_glyph(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    size: float,
    ang: float,
    glyph_id: int,
    width: int,
    val: int = 235,
) -> None:
    """Draw a crisp procedural geometric arcane rune centered at (cx, cy), rotated by ang."""
    ca, sa = math.cos(ang), math.sin(ang)

    def xform(x: float, y: float) -> tuple[float, float]:
        return (cx + (x * ca - y * sa) * size, cy + (x * sa + y * ca) * size)

    def seg(x0: float, y0: float, x1: float, y1: float) -> None:
        draw.line((xform(x0, y0), xform(x1, y1)), fill=val, width=max(1, width))

    g = glyph_id % 12
    # Vertical/radial spine shared by most arcane glyphs
    if g in (0, 1, 2, 3, 4, 6, 8, 10):
        seg(0.0, -0.85, 0.0, 0.85)
    if g == 0:  # Celestial spear-cross
        seg(-0.55, -0.25, 0.0, -0.85)
        seg(0.55, -0.25, 0.0, -0.85)
        seg(-0.5, 0.25, 0.5, 0.25)
    elif g == 1:  # Twin chevron rune
        seg(-0.55, -0.1, 0.0, -0.65)
        seg(0.55, -0.1, 0.0, -0.65)
        seg(-0.45, 0.55, 0.0, 0.05)
        seg(0.45, 0.55, 0.0, 0.05)
    elif g == 2:  # Diamond eye sigil
        seg(0.0, -0.55, 0.55, 0.0)
        seg(0.55, 0.0, 0.0, 0.55)
        seg(0.0, 0.55, -0.55, 0.0)
        seg(-0.55, 0.0, 0.0, -0.55)
    elif g == 3:  # Angular trident
        seg(-0.55, -0.8, -0.55, -0.1)
        seg(-0.55, -0.1, 0.55, -0.1)
        seg(0.55, -0.1, 0.55, -0.8)
        seg(-0.35, 0.5, 0.35, 0.5)
    elif g == 4:  # Diagonal slash rune
        seg(-0.55, -0.55, 0.55, 0.55)
        seg(-0.4, 0.45, 0.4, -0.45)
        seg(-0.45, -0.8, 0.45, -0.8)
    elif g == 5:  # Hourglass seal
        seg(-0.55, -0.8, 0.55, -0.8)
        seg(0.55, -0.8, -0.55, 0.8)
        seg(-0.55, 0.8, 0.55, 0.8)
        seg(0.55, 0.8, -0.55, -0.8)
    elif g == 6:  # Astral crescent-bar
        seg(-0.55, -0.5, 0.55, -0.5)
        seg(-0.45, 0.0, 0.45, 0.0)
        seg(0.0, 0.0, 0.55, 0.7)
        seg(0.0, 0.0, -0.55, 0.7)
    elif g == 7:  # Lightning Z-rune
        seg(-0.55, -0.75, 0.55, -0.75)
        seg(0.55, -0.75, -0.55, 0.05)
        seg(-0.55, 0.05, 0.55, 0.05)
        seg(0.55, 0.05, -0.35, 0.85)
    elif g == 8:  # Crowned diamond
        seg(-0.5, -0.75, 0.0, -0.3)
        seg(0.5, -0.75, 0.0, -0.3)
        seg(0.0, -0.3, 0.45, 0.25)
        seg(0.45, 0.25, 0.0, 0.8)
        seg(0.0, 0.8, -0.45, 0.25)
        seg(-0.45, 0.25, 0.0, -0.3)
    elif g == 9:  # Split hex-bracket
        seg(-0.55, -0.45, -0.15, -0.85)
        seg(-0.55, -0.45, -0.55, 0.45)
        seg(-0.55, 0.45, -0.15, 0.85)
        seg(0.55, -0.45, 0.15, -0.85)
        seg(0.55, -0.45, 0.55, 0.45)
        seg(0.55, 0.45, 0.15, 0.85)
        seg(-0.25, 0.0, 0.25, 0.0)
    elif g == 10:  # Double hook sigil
        seg(0.0, -0.8, 0.55, -0.35)
        seg(0.55, -0.35, 0.15, 0.0)
        seg(0.0, 0.8, -0.55, 0.35)
        seg(-0.55, 0.35, -0.15, 0.0)
    else:  # Solar triangle rune
        seg(0.0, -0.85, 0.6, 0.65)
        seg(0.6, 0.65, -0.6, 0.65)
        seg(-0.6, 0.65, 0.0, -0.85)
        seg(-0.35, 0.1, 0.35, 0.1)


def _finalize_monochrome_magic(
    core_l: Image.Image,
    out_size: tuple[int, int],
    glow_radius: float = 4.5,
    glow_strength: float = 0.48,
    radial_fade: bool = True,
) -> Image.Image:
    """Combine crisp supersampled line art + soft halo bloom into pure-alpha luminous RGBA."""
    # Downsample crisp vector lines via Lanczos for razor anti-aliasing
    crisp = core_l.resize(out_size, Image.Resampling.LANCZOS)
    halo_tight = crisp.filter(ImageFilter.GaussianBlur(radius=max(1.0, glow_radius * 0.45)))
    halo_wide = crisp.filter(ImageFilter.GaussianBlur(radius=max(2.0, glow_radius)))

    c_arr = np.asarray(crisp, dtype=np.float32) / 255.0
    ht_arr = np.asarray(halo_tight, dtype=np.float32) / 255.0
    hw_arr = np.asarray(halo_wide, dtype=np.float32) / 255.0

    # Combine sharp white core + layered luminous halo (keeps alpha cleanly 0 in negative space)
    alpha = np.clip(c_arr * 1.05 + ht_arr * glow_strength + hw_arr * (glow_strength * 0.42), 0.0, 1.0)
    # Luminance: pure crisp white on geometry lines, slightly cooler/softer on outer glow for high contrast
    lum = np.clip(0.68 + 0.32 * np.sqrt(np.clip(c_arr * 1.15, 0.0, 1.0)), 0.0, 1.0)

    if radial_fade:
        h, w = out_size[1], out_size[0]
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        rr = np.sqrt(((xx - (w - 1) * 0.5) / (w * 0.5)) ** 2 + ((yy - (h - 1) * 0.5) / (h * 0.5)) ** 2)
        edge = np.clip((0.995 - rr) / 0.035, 0.0, 1.0)
        alpha *= edge

    rgba = np.zeros((out_size[1], out_size[0], 4), dtype=np.uint8)
    rgb_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 0] = rgb_u8
    rgba[..., 1] = rgb_u8
    rgba[..., 2] = rgb_u8
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


# ---------------------------------------------------------------------------
# 1. Five Ultra-Crisp Ornate Magic Circle / Rune Textures
# ---------------------------------------------------------------------------

def gen_magic_circle_celestial(size: int = 1024) -> Image.Image:
    """Imperial Astrolabe / Celestial Orrery mandala (1024x1024, 2x SSAA)."""
    S = size * 2
    cx = cy = S * 0.5
    R = S * 0.47
    img = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(img)

    # Outer concentric precision astrolabe bezel
    _draw_ring(d, cx, cy, R * 0.99, 10, 255)
    _draw_ring(d, cx, cy, R * 0.955, 4, 215)
    _draw_ring(d, cx, cy, R * 0.855, 8, 255)
    _draw_ring(d, cx, cy, R * 0.835, 3, 195)

    # 72 precision astronomical degree ticks around bezel
    for i in range(72):
        ang = (i / 72.0) * TAU
        is_cardinal = (i % 9 == 0)
        is_major = (i % 3 == 0)
        r0 = R * (0.955 if not is_major else 0.94)
        r1 = R * (0.988 if not is_cardinal else 1.005)
        w = 6 if is_cardinal else (4 if is_major else 2)
        d.line((_pol(cx, cy, r0, ang), _pol(cx, cy, r1, ang)), fill=255 if is_major else 195, width=w)

    # Outer orbital rune band (24 astronomical / arcane glyphs)
    for i in range(24):
        ang = (i / 24.0) * TAU
        gx, gy = _pol(cx, cy, R * 0.905, ang)
        _draw_rune_glyph(d, gx, gy, R * 0.033, ang + math.pi * 0.5, i, width=4, val=240)
        # Tiny divider dots between runes
        dang = ((i + 0.5) / 24.0) * TAU
        dx, dy = _pol(cx, cy, R * 0.905, dang)
        d.ellipse((dx - 4, dy - 4, dx + 4, dy + 4), fill=185)

    # Twin rotated squares forming an imperial 8-point compass star (double-stroked)
    for rot in (0.0, math.pi / 4.0):
        _draw_poly_ring(d, cx, cy, R * 0.83, 4, rot, width=8, val=255)
        _draw_poly_ring(d, cx, cy, R * 0.785, 4, rot, width=3, val=200)

    # Nested 8-point slender compass needles
    for i in range(8):
        ang = (i / 8.0) * TAU
        tip = _pol(cx, cy, R * 0.83, ang)
        left = _pol(cx, cy, R * 0.24, ang - 0.14)
        right = _pol(cx, cy, R * 0.24, ang + 0.14)
        d.line((left, tip, right), fill=230 if i % 2 == 0 else 185, width=4 if i % 2 == 0 else 3)

    # Off-center astrolabe ecliptic rings & nested crescent moon arcs
    _draw_ring(d, cx, cy, R * 0.64, 5, 225)
    _draw_ring(d, cx, cy, R * 0.59, 3, 185)
    _draw_ring(d, cx + R * 0.07, cy - R * 0.05, R * 0.54, 3, 175)
    for i in range(4):
        ang = (i / 4.0) * TAU + math.pi / 4.0
        mx, my = _pol(cx, cy, R * 0.64, ang)
        cr = R * 0.09
        _draw_ring(d, mx, my, cr, 5, 245)
        # Crescent inner arc offset toward center
        ix, iy = _pol(mx, my, cr * 0.34, ang + math.pi)
        _draw_ring(d, ix, iy, cr * 0.72, 3, 210)
        _draw_diamond(d, mx, my, cr * 0.32, cr * 0.32, ang, val=255)

    # Inner geometric rune band (12 glyphs)
    _draw_ring(d, cx, cy, R * 0.50, 7, 255)
    _draw_ring(d, cx, cy, R * 0.39, 5, 230)
    for i in range(12):
        ang = (i / 12.0) * TAU
        gx, gy = _pol(cx, cy, R * 0.445, ang)
        _draw_rune_glyph(d, gx, gy, R * 0.032, ang + math.pi * 0.5, i * 2 + 1, width=4, val=235)

    # 8 glowing cardinal & intercardinal astrolabe nodes
    for i in range(8):
        ang = (i / 8.0) * TAU
        nx, ny = _pol(cx, cy, R * 0.835, ang)
        nr = R * (0.048 if i % 2 == 0 else 0.034)
        d.ellipse((nx - nr, ny - nr, nx + nr, ny + nr), fill=0, outline=255, width=6)
        _draw_diamond(d, nx, ny, nr * 0.55, nr * 0.55, ang, val=255)

    # Central sun-orrery core + negative space clarity
    _draw_ring(d, cx, cy, R * 0.24, 6, 255)
    _draw_ring(d, cx, cy, R * 0.16, 4, 220)
    for i in range(16):
        ang = (i / 16.0) * TAU
        r_out = R * (0.37 if i % 2 == 0 else 0.29)
        d.line((_pol(cx, cy, R * 0.16, ang), _pol(cx, cy, r_out, ang)), fill=240 if i % 2 == 0 else 175, width=4 if i % 2 == 0 else 2)
    _draw_diamond(d, cx, cy, R * 0.09, R * 0.09, 0.0, val=255)
    _draw_diamond(d, cx, cy, R * 0.06, R * 0.06, math.pi / 4.0, val=255)

    return _finalize_monochrome_magic(img, (size, size), glow_radius=4.0, glow_strength=0.45)


def gen_magic_circle_abyssal(size: int = 1024) -> Image.Image:
    """Forbidden Eclipse Hexagram / Dark Ritual seal (1024x1024, 2x SSAA)."""
    S = size * 2
    cx = cy = S * 0.5
    R = S * 0.465
    img = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(img)

    # 12 sharp outer inverted barbs / ritual fangs
    for i in range(12):
        ang = (i / 12.0) * TAU
        tip = _pol(cx, cy, R * (1.015 if i % 2 == 0 else 0.965), ang)
        b1 = _pol(cx, cy, R * 0.87, ang - 0.085)
        b2 = _pol(cx, cy, R * 0.87, ang + 0.085)
        d.polygon([tip, b1, _pol(cx, cy, R * 0.91, ang), b2], fill=245 if i % 2 == 0 else 200)

    # Cracked arcane containment double-rings (segmented with fracture gaps)
    gap_angles = [22, 88, 145, 208, 275, 332]
    for g0, g1 in zip(gap_angles, gap_angles[1:] + [gap_angles[0] + 360]):
        _draw_arc_deg(d, cx, cy, R * 0.885, g0 + 5, g1 - 5, width=10, val=255)
        _draw_arc_deg(d, cx, cy, R * 0.835, g0 + 2, g1 - 2, width=4, val=205)
        # Jagged fracture fissure across each break
        ang = math.radians(g0)
        p0 = _pol(cx, cy, R * 0.78, ang - 0.03)
        p1 = _pol(cx, cy, R * 0.85, ang + 0.025)
        p2 = _pol(cx, cy, R * 0.93, ang - 0.02)
        d.line((p0, p1, p2), fill=235, width=4)

    # Razor-sharp interlocking hexagram (two counter-rotated double-stroked triangles)
    for rot in (-math.pi / 2.0, math.pi / 2.0):
        _draw_poly_ring(d, cx, cy, R * 0.82, 3, rot, width=10, val=255)
        _draw_poly_ring(d, cx, cy, R * 0.75, 3, rot, width=4, val=210)

    # Secondary dark-ritual hexagon framing the rune band
    _draw_poly_ring(d, cx, cy, R * 0.76, 6, 0.0, width=4, val=185)
    _draw_ring(d, cx, cy, R * 0.62, 6, 240)
    _draw_ring(d, cx, cy, R * 0.56, 3, 180)

    # 18 angular ritual runes around the seal band
    for i in range(18):
        ang = (i / 18.0) * TAU
        gx, gy = _pol(cx, cy, R * 0.69, ang)
        _draw_rune_glyph(d, gx, gy, R * 0.036, ang + math.pi * 0.5, (i * 5 + 3) % 12, width=5, val=235)

    # 6 vertex seal medallions with barbed diamonds
    for i in range(6):
        ang = (i / 6.0) * TAU - math.pi / 2.0
        vx, vy = _pol(cx, cy, R * 0.82, ang)
        mr = R * 0.056
        d.ellipse((vx - mr, vy - mr, vx + mr, vy + mr), fill=0, outline=255, width=6)
        _draw_diamond(d, vx, vy, mr * 0.78, mr * 0.38, ang, val=255)
        _draw_diamond(d, vx, vy, mr * 0.38, mr * 0.78, ang, val=215)

    # Dramatic negative space moat (R*0.36..R*0.55) framing the forbidden eclipse core!
    # Clear the moat cleanly so the inner eclipse pops with stark contrast
    d.ellipse((cx - R * 0.54, cy - R * 0.54, cx + R * 0.54, cy + R * 0.54), fill=0)
    _draw_ring(d, cx, cy, R * 0.55, 6, 245)

    # Forbidden Eclipse Corona ring + razor spikes + crescent eclipse shadow
    _draw_ring(d, cx, cy, R * 0.32, 9, 255)
    _draw_ring(d, cx, cy, R * 0.285, 3, 210)
    for i in range(24):
        ang = (i / 24.0) * TAU
        r_tip = R * (0.45 if i % 4 == 0 else (0.39 if i % 2 == 0 else 0.355))
        tip = _pol(cx, cy, r_tip, ang)
        b1 = _pol(cx, cy, R * 0.315, ang - 0.045)
        b2 = _pol(cx, cy, R * 0.315, ang + 0.045)
        d.polygon([tip, b1, b2], fill=250 if i % 2 == 0 else 190)

    # Eclipse crescent flare inside core (bright crescent arc against dark void)
    d.ellipse((cx - R * 0.22, cy - R * 0.22, cx + R * 0.22, cy + R * 0.22), fill=250)
    d.ellipse((cx - R * 0.16, cy - R * 0.20, cx + R * 0.25, cy + R * 0.21), fill=0)
    _draw_ring(d, cx, cy, R * 0.22, 4, 240)

    return _finalize_monochrome_magic(img, (size, size), glow_radius=5.0, glow_strength=0.52)


def gen_magic_circle_tempest(size: int = 1024) -> Image.Image:
    """High-Voltage Storm Array / Sky-Lock Octagram (1024x1024, 2x SSAA)."""
    S = size * 2
    cx = cy = S * 0.5
    R = S * 0.47
    img = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(img)

    # 4 heavy outer orbital targeting brackets (60-deg lock arcs with corner notches)
    for i in range(4):
        base_deg = i * 90.0 - 30.0
        _draw_arc_deg(d, cx, cy, R * 0.985, base_deg, base_deg + 60.0, width=12, val=255)
        _draw_arc_deg(d, cx, cy, R * 0.94, base_deg + 4.0, base_deg + 56.0, width=4, val=205)
        for edge_deg in (base_deg, base_deg + 60.0):
            ang = math.radians(edge_deg)
            d.line((_pol(cx, cy, R * 0.91, ang), _pol(cx, cy, R * 1.005, ang)), fill=255, width=7)

    # Segmented capacitor arc rings + zigzag lightning bridges across the gaps
    for i in range(8):
        start_d = i * 45.0 + 6.0
        end_d = (i + 1) * 45.0 - 6.0
        _draw_arc_deg(d, cx, cy, R * 0.855, start_d, end_d, width=8, val=245)
        _draw_arc_deg(d, cx, cy, R * 0.79, start_d + 2.0, end_d - 2.0, width=4, val=195)
        # Gap spark bridge at i*45 deg
        g_ang = math.radians(i * 45.0)
        p0 = _pol(cx, cy, R * 0.855, g_ang - 0.11)
        p1 = _pol(cx, cy, R * 0.89, g_ang - 0.03)
        p2 = _pol(cx, cy, R * 0.815, g_ang + 0.03)
        p3 = _pol(cx, cy, R * 0.855, g_ang + 0.11)
        d.line((p0, p1, p2, p3), fill=255, width=5)

    # Angular 8-point lightning octagram (step=3 star polygon!)
    _draw_poly_ring(d, cx, cy, R * 0.785, 8, math.pi / 8.0, width=9, val=255, step=3)
    _draw_poly_ring(d, cx, cy, R * 0.725, 8, math.pi / 8.0, width=4, val=205, step=3)

    # 8 razor lightning prong chevrons at octagram vertices
    for i in range(8):
        ang = (i / 8.0) * TAU + math.pi / 8.0
        tip = _pol(cx, cy, R * 0.915, ang)
        w1 = _pol(cx, cy, R * 0.785, ang - 0.065)
        w2 = _pol(cx, cy, R * 0.785, ang + 0.065)
        d.line((w1, tip, w2), fill=255, width=6)

    # Sharp directional chevron rune band (16 alternating chevrons & voltage runes)
    _draw_ring(d, cx, cy, R * 0.62, 5, 225)
    _draw_ring(d, cx, cy, R * 0.50, 6, 245)
    for i in range(16):
        ang = (i / 16.0) * TAU
        gx, gy = _pol(cx, cy, R * 0.56, ang)
        if i % 2 == 0:
            # Double sharp storm chevron pointing tangentially
            for off in (-0.028, 0.028):
                a_c = ang + off
                p_tip = _pol(cx, cy, R * 0.56, a_c + 0.045)
                p_in = _pol(cx, cy, R * 0.525, a_c - 0.01)
                p_out = _pol(cx, cy, R * 0.595, a_c - 0.01)
                d.line((p_in, p_tip, p_out), fill=245, width=5)
        else:
            _draw_rune_glyph(d, gx, gy, R * 0.032, ang + math.pi * 0.5, 7 if i % 4 == 1 else 1, width=4, val=235)

    # Inner storm reticle + 4 diagonal discharge bolts + central high-voltage diamond core
    _draw_ring(d, cx, cy, R * 0.36, 7, 255)
    for i in range(4):
        ang = (i / 4.0) * TAU
        d.line((_pol(cx, cy, R * 0.22, ang), _pol(cx, cy, R * 0.49, ang)), fill=255, width=6)
        # Jagged diagonal bolt between inner core and ring
        bang = ang + math.pi / 4.0
        pts = [
            _pol(cx, cy, R * 0.16, bang),
            _pol(cx, cy, R * 0.24, bang + 0.09),
            _pol(cx, cy, R * 0.31, bang - 0.08),
            _pol(cx, cy, R * 0.39, bang + 0.07),
            _pol(cx, cy, R * 0.49, bang),
        ]
        d.line(pts, fill=240, width=5)

    _draw_diamond(d, cx, cy, R * 0.18, R * 0.18, 0.0, val=255, outline_w=7)
    _draw_diamond(d, cx, cy, R * 0.11, R * 0.11, math.pi / 4.0, val=255)

    return _finalize_monochrome_magic(img, (size, size), glow_radius=4.5, glow_strength=0.50)


def gen_magic_circle_solaris(size: int = 1024) -> Image.Image:
    """Sacred Solar Cathedral Rose / Sun-Wheel mandala (1024x1024, 2x SSAA)."""
    S = size * 2
    cx = cy = S * 0.5
    R = S * 0.47
    img = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(img)

    # Braided double-ring outer halo (two interwoven sine braids between outer rings)
    _draw_ring(d, cx, cy, R * 0.985, 9, 255)
    _draw_ring(d, cx, cy, R * 0.895, 7, 250)
    samples = 360
    r_mid = R * 0.94
    amp = R * 0.036
    for phase in (0.0, math.pi):
        pts = [
            _pol(cx, cy, r_mid + amp * math.sin(24.0 * (i / samples) * TAU + phase), (i / samples) * TAU)
            for i in range(samples + 1)
        ]
        d.line(pts, fill=230, width=5)

    # 16-ray alternating solar flame crown (8 curved flame tongues + 8 sharp straight lancets)
    for i in range(16):
        ang = (i / 16.0) * TAU
        if i % 2 == 0:
            # Straight lancet solar ray
            tip = _pol(cx, cy, R * 0.89, ang)
            b1 = _pol(cx, cy, R * 0.68, ang - 0.055)
            b2 = _pol(cx, cy, R * 0.68, ang + 0.055)
            d.polygon([tip, b1, _pol(cx, cy, R * 0.72, ang), b2], outline=255, fill=225)
            d.line((_pol(cx, cy, R * 0.68, ang), tip), fill=255, width=5)
        else:
            # Curved solar flame tongue
            pts_l = [
                _pol(cx, cy, R * (0.68 + 0.19 * t), ang + 0.045 * math.sin(t * math.pi * 1.6) - 0.045 * (1.0 - t))
                for t in np.linspace(0.0, 1.0, 12)
            ]
            pts_r = [
                _pol(cx, cy, R * (0.68 + 0.19 * t), ang + 0.045 * math.sin(t * math.pi * 1.6) + 0.045 * (1.0 - t))
                for t in np.linspace(1.0, 0.0, 12)
            ]
            d.polygon(pts_l + pts_r, outline=255, fill=195)

    # Gothic rose-window geometric petals (12 pointed cathedral arch petals)
    _draw_ring(d, cx, cy, R * 0.70, 8, 255)
    _draw_ring(d, cx, cy, R * 0.45, 7, 255)
    for i in range(12):
        ang = (i / 12.0) * TAU
        # Pointed vesica-piscis Gothic petal from r=0.45 to r=0.70
        p_base = _pol(cx, cy, R * 0.45, ang)
        p_tip = _pol(cx, cy, R * 0.70, ang)
        c1 = _pol(cx, cy, R * 0.58, ang - 0.12)
        c2 = _pol(cx, cy, R * 0.58, ang + 0.12)
        d.line((p_base, c1, p_tip, c2, p_base), fill=245, width=6)
        # Inner Gothic tracery rosette circle inside each petal
        rx, ry = _pol(cx, cy, R * 0.585, ang)
        _draw_ring(d, rx, ry, R * 0.042, 4, 225)
        # Solar rune glyph nestled in inner arch
        gx, gy = _pol(cx, cy, R * 0.505, ang)
        _draw_rune_glyph(d, gx, gy, R * 0.025, ang + math.pi * 0.5, i, width=3, val=220)

    # Inner solar wheel + 16 radiant sunbeams + cathedral core rose
    _draw_ring(d, cx, cy, R * 0.35, 5, 220)
    _draw_ring(d, cx, cy, R * 0.24, 7, 255)
    for i in range(16):
        ang = (i / 16.0) * TAU
        d.line((_pol(cx, cy, R * 0.12, ang), _pol(cx, cy, R * 0.44, ang)), fill=245 if i % 2 == 0 else 185, width=5 if i % 2 == 0 else 3)
    _draw_poly_ring(d, cx, cy, R * 0.24, 8, 0.0, width=5, val=250, step=3)
    _draw_diamond(d, cx, cy, R * 0.11, R * 0.11, 0.0, val=255)
    _draw_diamond(d, cx, cy, R * 0.08, R * 0.08, math.pi / 4.0, val=255)

    return _finalize_monochrome_magic(img, (size, size), glow_radius=4.5, glow_strength=0.48)


def gen_magic_rune_pillar_band(width: int = 1024, height: int = 512) -> Image.Image:
    """Seamless horizontally-tiling vertical arcane light-curtain & glyph wall (1024x512, 2x SSAA)."""
    W, H = width * 2, height * 2
    img = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(img)

    def draw_wrapped_line(x0: float, y0: float, x1: float, y1: float, fill: int, w: int) -> None:
        for shift in (-W, 0, W):
            d.line(((x0 + shift, y0), (x1 + shift, y1)), fill=fill, width=max(1, w))

    # Crisp vertical energy ribs (evenly tiled around circumference)
    rib_count = 16
    for i in range(rib_count):
        x = (i / rib_count) * W
        is_major = (i % 2 == 0)
        w_core = 8 if is_major else 4
        val = 250 if is_major else 185
        draw_wrapped_line(x, H * 0.06, x, H * 0.94, val, w_core)
        if is_major:
            draw_wrapped_line(x - 16, H * 0.12, x - 16, H * 0.88, 130, 3)
            draw_wrapped_line(x + 16, H * 0.12, x + 16, H * 0.88, 130, 3)

    # Horizontal framing arcane border bands at top & bottom of glyph curtain
    for y_frac in (0.20, 0.24, 0.76, 0.80):
        y = H * y_frac
        is_outer = y_frac in (0.20, 0.80)
        d.line(((0, y), (W, y)), fill=245 if is_outer else 190, width=7 if is_outer else 3)

    # Diamond studs tiled along framing bands (seamless X wrap)
    for i in range(32):
        x = ((i + 0.5) / 32.0) * W
        for y_frac in (0.22, 0.78):
            _draw_diamond(d, x, H * y_frac, 14.0, 14.0, 0.0, val=235)

    # Floating glowing rune columns between y=0.28..0.72 (2 staggered rows x 16 columns)
    for col in range(16):
        x = ((col + 0.5) / 16.0) * W
        for row_idx, y_frac in enumerate((0.38, 0.62)):
            y = H * y_frac
            _draw_rune_glyph(d, x, y, H * 0.078, 0.0, col + row_idx * 5, width=6, val=250)
            # Subtle vertical framing bracket around every other rune
            if (col + row_idx) % 2 == 0:
                draw_wrapped_line(x - 36, y - 54, x - 36, y + 54, 155, 3)
                draw_wrapped_line(x + 36, y - 54, x + 36, y + 54, 155, 3)

    # Rising subtle energy streak filaments between ribs (seamless periodic X)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    u = xx / width
    v = yy / height
    curtain = (
        0.5
        + 0.35 * np.sin(u * 16.0 * TAU) ** 2
        + 0.25 * np.sin(u * 32.0 * TAU + v * 4.0 * math.pi) ** 2
    ) * 0.28

    base = _finalize_monochrome_magic(img, (width, height), glow_radius=5.0, glow_strength=0.55, radial_fade=False)
    arr = np.asarray(base, dtype=np.float32) / 255.0

    # Vertical soft top/bottom alpha envelope so cylinder/pillar edges never clip harshly
    vert_env = np.clip(np.sin(math.pi * v), 0.0, 1.0) ** 0.85
    alpha = np.clip((arr[..., 3] + curtain * 0.55) * vert_env, 0.0, 1.0)
    lum = np.clip(np.maximum(arr[..., 0], 0.78), 0.0, 1.0)

    out = np.zeros((height, width, 4), dtype=np.uint8)
    l_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    out[..., 0] = l_u8
    out[..., 1] = l_u8
    out[..., 2] = l_u8
    out[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(out, mode="RGBA")


# ---------------------------------------------------------------------------
# 2. Four Animated 4x4 Flipbooks
# ---------------------------------------------------------------------------

def _pack_4x4(cells: list[np.ndarray], cell: int) -> Image.Image:
    sheet = np.zeros((cell * 4, cell * 4, 4), dtype=np.uint8)
    for idx, frame in enumerate(cells[:16]):
        r, c = divmod(idx, 4)
        sheet[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell] = frame
    return Image.fromarray(sheet, mode="RGBA")


def _cell_radial_fade(cell: int, inner: float = 0.76, outer: float = 0.96) -> np.ndarray:
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    half = (cell - 1) * 0.5
    rr = np.sqrt(((xx - half) / half) ** 2 + ((yy - half) / half) ** 2)
    return np.clip((outer - rr) / max(outer - inner, 1e-4), 0.0, 1.0) ** 1.4


def _value_noise_2d(
    x: np.ndarray,
    y: np.ndarray,
    seed: int = 1,
) -> np.ndarray:
    """Fast deterministic smooth 2D value noise in [0, 1]."""
    ix = np.floor(x).astype(np.int64)
    iy = np.floor(y).astype(np.int64)
    fx = (x - ix).astype(np.float32)
    fy = (y - iy).astype(np.float32)
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)

    def h2(px: np.ndarray, py: np.ndarray) -> np.ndarray:
        n = (px * np.int64(374761393) + py * np.int64(668265263) + np.int64(seed) * np.int64(1442695041)) & np.int64(0x7FFFFFFF)
        n = ((n ^ (n >> np.int64(13))) * np.int64(1274126177)) & np.int64(0x7FFFFFFF)
        n = (n ^ (n >> np.int64(16))) & np.int64(0x7FFFFFFF)
        return (n / np.float64(2147483647.0)).astype(np.float32)

    a = h2(ix, iy)
    b = h2(ix + 1, iy)
    c = h2(ix, iy + 1)
    d = h2(ix + 1, iy + 1)
    return a * (1.0 - ux) * (1.0 - uy) + b * ux * (1.0 - uy) + c * (1.0 - ux) * uy + d * ux * uy


def _fbm_2d(
    x: np.ndarray,
    y: np.ndarray,
    octaves: int = 4,
    seed: int = 1,
) -> np.ndarray:
    val = np.zeros_like(x, dtype=np.float32)
    amp = 0.5
    freq = 1.0
    norm = 0.0
    for o in range(octaves):
        val += amp * _value_noise_2d(x * freq + o * 17.3, y * freq - o * 11.7, seed=seed + o * 97)
        norm += amp
        amp *= 0.52
        freq *= 2.05
    return val / max(norm, 1e-6)


def gen_magic_arcane_burst_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 OneShot): high-contrast starburst + swirling arcane shock-rings + rune sparks."""
    cells: list[np.ndarray] = []
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    half = (cell - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    rr = np.sqrt(nx * nx + ny * ny) + 1e-6
    ang = np.arctan2(ny, nx)
    edge_mask = _cell_radial_fade(cell, 0.78, 0.96)
    rng = np.random.default_rng(4201)
    spark_angs = rng.uniform(0.0, TAU, size=32)
    spark_speeds = rng.uniform(0.55, 1.08, size=32)
    spark_sizes = rng.uniform(0.020, 0.042, size=32)

    for f in range(16):
        k = f / 15.0  # 0..1 OneShot lifecycle
        # Punchy ignition, sustained energy through frame 12, clean dissolve by frame 15
        rise = min(1.0, (f + 1.0) / 2.2)
        fade = 1.0 if f <= 9 else max(0.0, (15.0 - f) / 5.5) ** 1.25
        env = rise * fade
        if f == 15:
            env = 0.0

        # Domain-warped arcane plasma swirl
        fbm = _fbm_2d(nx * 3.8 + k * 2.2, ny * 3.8 - k * 1.8, octaves=3, seed=401)
        swirl_ang = ang + 2.8 * rr - k * 4.5 + (fbm - 0.5) * 1.1

        # Primary + secondary expanding shockwave rings
        ring1_r = 0.16 + 0.68 * (k ** 0.62)
        ring1_w = 0.095 * (1.0 - 0.35 * k)
        ripple = 0.45 + 0.75 * (0.5 + 0.5 * np.sin(8.0 * swirl_ang) * np.cos(6.0 * ang + k * 5.0))
        ring1 = np.exp(-((rr - ring1_r) / max(ring1_w, 0.025)) ** 2) * ripple

        ring2_r = 0.08 + 0.52 * (k ** 0.78)
        ring2 = np.exp(-((rr - ring2_r) / 0.055) ** 2) * (0.55 + 0.55 * fbm) * np.clip(1.2 - k, 0.0, 1.0)

        # Sharp 8-point anime geometric starburst core
        star_rot = ang + k * 1.6
        star_spokes = np.abs(np.cos(4.0 * star_rot)) ** 5.0
        star_sub = np.abs(np.cos(8.0 * star_rot + 0.4)) ** 8.0
        star_r = 0.36 + 0.52 * math.sin(min(1.0, k * 1.6) * math.pi * 0.5) * (1.0 - 0.25 * k)
        star = np.clip(1.0 - rr / max(star_r, 0.12), 0.0, 1.0) * (0.30 + 1.35 * star_spokes + 0.55 * star_sub)
        star *= np.clip(1.15 - k * 1.25, 0.0, 1.0)

        # Expanding nested geometric diamond rune frame (twin counter-rotating squares)
        sigil = np.zeros_like(rr)
        for sign, r_mul in ((1.0, 1.0), (-1.0, 0.76)):
            cr, sr = math.cos(sign * k * 2.1 + math.pi * 0.25 * (sign < 0)), math.sin(sign * k * 2.1 + math.pi * 0.25 * (sign < 0))
            box_d = np.maximum(np.abs(nx * cr - ny * sr), np.abs(nx * sr + ny * cr))
            sr_rad = (0.18 + 0.48 * (k ** 0.72)) * r_mul
            sigil += np.exp(-((box_d - sr_rad) / 0.024) ** 2)
        sigil *= np.clip(1.15 - k * 1.15, 0.0, 1.0)

        # Crisp flying rune spark motes (stay vivid into late frames 9..14!)
        sparks = np.zeros((cell, cell), dtype=np.float32)
        for idx_s, (sa, sp, sz) in enumerate(zip(spark_angs, spark_speeds, spark_sizes)):
            sr = 0.12 + 0.76 * (k ** 0.72) * sp
            if sr > 0.90:
                continue
            sx = math.cos(sa + k * 0.9) * sr
            sy = math.sin(sa + k * 0.9) * sr
            d2 = (nx - sx) ** 2 + (ny - sy) ** 2
            twinkle = 0.7 + 0.3 * math.sin(k * 18.0 + idx_s)
            sparks += np.exp(-d2 / (sz * sz)) * twinkle * (1.1 - 0.65 * k)

        # Crisp late-frame noise erosion so the burst shatters into wisps
        erode_thresh = max(0.0, (k - 0.45) / 0.55) * 0.78
        erode = np.clip((fbm - erode_thresh) / 0.26 + 0.35 * (1.0 - k), 0.0, 1.0)

        intensity = (ring1 * 1.35 + ring2 * 0.95 + star * 1.35 + sigil * 1.10) * erode * env + sparks * 1.25 * env
        core = np.clip((star * 0.95 + sigil * 0.85 + ring1 * 0.45 + sparks * 1.1) * env, 0.0, 1.6)

        # High-contrast arcane ramp: deep indigo/violet outer rim -> electric cyan/magenta -> incandescent white-gold core
        t = np.clip(intensity, 0.0, 1.35)
        c_hot = np.clip(core, 0.0, 1.0)
        r_ch = np.clip(0.38 * t + 0.58 * (t ** 2.0) + 0.62 * c_hot, 0.0, 1.0)
        g_ch = np.clip(0.24 * t + 0.68 * (t ** 1.3) + 0.58 * c_hot, 0.0, 1.0)
        b_ch = np.clip(0.75 * (t ** 0.65) + 0.35 * t + 0.38 * c_hot, 0.0, 1.0)
        alpha = np.clip(1.0 - np.exp(-intensity * 3.8), 0.0, 1.0) * edge_mask

        rgba = np.zeros((cell, cell, 4), dtype=np.uint8)
        rgba[..., 0] = np.clip(r_ch * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 1] = np.clip(g_ch * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 2] = np.clip(b_ch * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        cells.append(rgba)

    return _pack_4x4(cells, cell)


def _normals_from_2d(height: np.ndarray, alpha_2d: np.ndarray, strength: float = 3.2) -> np.ndarray:
    gy, gx = np.gradient(height)
    nz = np.ones_like(height) * 0.55
    nx, ny = -gx * strength, -gy * strength
    mag = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-8
    rgba = np.zeros((*height.shape, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(((nx / mag) * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(((ny / mag) * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(((nz / mag) * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha_2d * 255.0, 0, 255).astype(np.uint8)
    return rgba


def _directional_lit_factor(
    height: np.ndarray,
    side: str,
    strength: float = 3.8,
) -> np.ndarray:
    """Compute crisp 5-way directional illumination (top/left/right/back/front) from billowing cloud height."""
    gy, gx = np.gradient(height)
    nx = -gx * strength
    ny = -gy * strength
    nz = np.ones_like(height) * 0.55
    mag = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
    nx, ny, nz = nx / mag, ny / mag, nz / mag

    # Light direction in image space (+x right, +y down, +z toward camera)
    dirs = {
        "top": (0.0, -0.92, 0.39),
        "left": (-0.92, -0.15, 0.36),
        "right": (0.92, -0.15, 0.36),
        "front": (0.0, -0.18, 0.98),
        "back": (0.0, -0.25, -0.96),
    }
    lx, ly, lz = dirs.get(side, dirs["top"])
    ndotl = nx * lx + ny * ly + nz * lz

    if side == "back":
        # Backlit rim scatter: dark sculpted core + glowing silver-lining rim around billowing silhouettes
        rim = np.clip(1.0 - nz, 0.0, 1.0) ** 1.4
        thin = np.exp(-height * 2.2)
        return np.clip(0.24 + 1.35 * rim * (0.45 + 0.85 * thin), 0.16, 1.45)

    # Half-Lambert + crisp shadow crevice contrast + top skylight fill
    wrap = np.clip(ndotl * 0.65 + 0.35, 0.0, 1.0) ** 1.25
    crevice = np.clip(0.45 + 0.55 * height, 0.25, 1.15)
    top_fill = np.clip(-ny * 0.5 + 0.5, 0.0, 1.0) * 0.22
    return np.clip(0.18 + 1.12 * wrap * crevice + top_fill, 0.14, 1.35)


def _bake_turbulent_fire_frame(
    f: int,
    cell: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generate one stylized anime billowing solar fireball frame: (height, heat, alpha)."""
    k = f / 15.0
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    half = (cell - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    edge_mask = _cell_radial_fade(cell, 0.74, 0.96)

    # Rising turbulent curl warp (flame licks climb upward in -Y)
    t_scroll = k * 3.4
    wx = _fbm_2d(nx * 3.2 + 4.1, ny * 3.2 + t_scroll, octaves=4, seed=711) - 0.5
    wy = _fbm_2d(nx * 3.2 - 3.7, ny * 3.2 + t_scroll * 1.15, octaves=4, seed=733) - 0.5
    warp_amp = 0.24 + 0.22 * k
    px = nx + wx * warp_amp
    py = ny + wy * warp_amp

    # Multi-lobe rising anime fireball crown (7 curling flame puffs expanding & lifting)
    lobes = [
        (0.00, 0.26 - 0.42 * k, 0.34 + 0.34 * (k ** 0.7)),
        (-0.22 * (0.4 + k), 0.18 - 0.32 * k, 0.24 + 0.24 * (k ** 0.75)),
        (0.22 * (0.4 + k), 0.16 - 0.35 * k, 0.24 + 0.24 * (k ** 0.75)),
        (-0.14 * (0.5 + k), 0.02 - 0.48 * k, 0.20 + 0.22 * (k ** 0.8)),
        (0.15 * (0.5 + k), -0.02 - 0.50 * k, 0.20 + 0.22 * (k ** 0.8)),
        (0.00, -0.08 - 0.56 * k, 0.18 + 0.20 * (k ** 0.85)),
        (0.02, 0.38 - 0.18 * k, 0.22 + 0.14 * (k ** 0.6)),
    ]
    field = np.zeros_like(nx)
    for lx, ly, lr in lobes:
        d = np.sqrt((px - lx) ** 2 + (py - ly) ** 2)
        field = np.maximum(field, np.clip(1.0 - d / max(lr, 0.08), 0.0, 1.0))

    # Fine high-frequency anime flame tongues + billow detail
    detail = _fbm_2d(px * 6.5 + 1.5, py * 6.5 + t_scroll * 1.6, octaves=4, seed=757)
    billow = field * (0.62 + 0.72 * detail)

    # Progressive OneShot erosion: full explosive body frames 1..10, breaking into tongues/embers 11..14, 0 at 15
    erode_cut = 0.12 + (0.68 * (max(0.0, k - 0.45) / 0.55) ** 1.2)
    rise_env = min(1.0, (f + 0.9) / 2.0)
    tail_env = 1.0 if f < 12 else max(0.0, (15.0 - f) / 3.2)
    if f == 15:
        tail_env = 0.0

    density = np.clip((billow - erode_cut) / max(0.32, 1.0 - erode_cut), 0.0, 1.0) * rise_env * tail_env * edge_mask
    height = (density ** 0.75) * (0.65 + 0.55 * detail)
    # Heat stays hottest in the interior & early-mid frames, cooling at outer silhouette into charred soot rim
    heat_cool = np.clip(1.22 - k * 1.05, 0.12, 1.2)
    heat = np.clip((density ** 1.15) * (0.65 + 0.65 * detail) * heat_cool * 1.35, 0.0, 1.45)
    alpha = np.clip(density * 2.4, 0.0, 1.0) * edge_mask
    return height, heat, alpha


def _shade_fire_side(height: np.ndarray, heat: np.ndarray, alpha: np.ndarray, side: str) -> np.ndarray:
    lit = _directional_lit_factor(height, side, strength=4.2)
    # Dark charred soot outer shell (lit by 5-way directional light) + roaring anime crimson/orange/gold/white core
    soot_r = 0.20 * lit
    soot_g = 0.13 * lit
    soot_b = 0.12 * lit

    h = np.clip(heat, 0.0, 1.35)
    # Crisp anime stepped-smooth thermal ramp
    fire_r = np.clip(h * 1.75, 0.0, 1.0)
    fire_g = np.clip((h - 0.22) * 1.25, 0.0, 1.0) ** 1.15
    fire_b = np.clip((h - 0.72) * 1.45, 0.0, 1.0) ** 1.25

    hot_mix = np.clip((h - 0.10) * 1.85, 0.0, 1.0)
    # Keep slight directional modulation even on flame body so 5-way lit sheets clearly differentiate
    body_lit = 0.72 + 0.35 * lit
    r = np.clip(soot_r * (1.0 - hot_mix) + fire_r * hot_mix * body_lit, 0.0, 1.0)
    g = np.clip(soot_g * (1.0 - hot_mix) + fire_g * hot_mix * body_lit, 0.0, 1.0)
    b = np.clip(soot_b * (1.0 - hot_mix) + fire_b * hot_mix * body_lit, 0.0, 1.0)

    rgba = np.zeros((*height.shape, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return rgba


def gen_magic_fire_eruption_pack(
    main_cell: int = 256,
    lit_cell: int = 128,
) -> tuple[Image.Image, dict[str, Image.Image], Image.Image]:
    """Generate 1024x1024 OneShot anime fire eruption flipbook + 5x 512x512 lit variants + normal map."""
    main_cells: list[np.ndarray] = []
    lit_cells: dict[str, list[np.ndarray]] = {s: [] for s in LIT_SIDES}
    nrm_cells: list[np.ndarray] = []

    for f in range(16):
        h_hi, heat_hi, a_hi = _bake_turbulent_fire_frame(f, main_cell)
        main_cells.append(_shade_fire_side(h_hi, heat_hi, a_hi, "top"))

        h_lo, heat_lo, a_lo = _bake_turbulent_fire_frame(f, lit_cell)
        for side in LIT_SIDES:
            lit_cells[side].append(_shade_fire_side(h_lo, heat_lo, a_lo, side))
        nrm_cells.append(_normals_from_2d(h_lo, a_lo, strength=3.8))

    lit_sheets = {s: _pack_4x4(lit_cells[s], lit_cell) for s in LIT_SIDES}
    return _pack_4x4(main_cells, main_cell), lit_sheets, _pack_4x4(nrm_cells, lit_cell)


def _bake_shock_cloud_frame(
    f: int,
    cell: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate one multi-lobe billowing magical impact shockwave cloud frame: (height, alpha)."""
    k = f / 15.0
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    half = (cell - 1) * 0.5
    nx = (xx - half) / half
    ny = (yy - half) / half
    edge_mask = _cell_radial_fade(cell, 0.74, 0.96)

    # Radial swirling curl turbulence
    wx = _fbm_2d(nx * 3.4 + k * 1.4, ny * 3.4 - k * 1.2, octaves=4, seed=821) - 0.5
    wy = _fbm_2d(nx * 3.4 - k * 1.1 + 5.3, ny * 3.4 + k * 1.5, octaves=4, seed=853) - 0.5
    warp = 0.22 + 0.24 * k
    px = nx + wx * warp
    py = ny + wy * warp

    # Expanding cauliflower ring of 9 distinct billowing cloud lobes + dense center puff
    spread = 0.14 + 0.42 * (k ** 0.65)
    lobe_rad = 0.22 + 0.22 * (k ** 0.6)
    field = np.clip(1.0 - np.sqrt(px * px + py * py) / max(0.28 + 0.36 * (k ** 0.65), 0.1), 0.0, 1.0) * (1.0 - 0.35 * k)
    for i in range(9):
        ang = (i / 9.0) * TAU + 0.28 * k + (i % 3) * 0.14
        r_off = spread * (0.78 + 0.32 * ((i * 7) % 5) / 4.0)
        lx = math.cos(ang) * r_off
        ly = math.sin(ang) * r_off
        lr = lobe_rad * (0.82 + 0.30 * ((i * 3) % 4) / 3.0)
        d = np.sqrt((px - lx) ** 2 + (py - ly) ** 2)
        puff = np.clip(1.0 - d / max(lr, 0.08), 0.0, 1.0)
        # Smooth spherical puff dome per lobe so normals read as crisp sculpted cauliflower clouds
        field = np.maximum(field, puff ** 0.82)

    cauliflower = _fbm_2d(px * 6.0 + k * 1.8, py * 6.0 - k * 1.6, octaves=4, seed=887)
    sculpted = field * (0.58 + 0.68 * cauliflower)

    erode_cut = 0.14 + (0.64 * (max(0.0, k - 0.42) / 0.58) ** 1.2)
    rise_env = min(1.0, (f + 1.0) / 2.0)
    tail_env = 1.0 if f < 12 else max(0.0, (15.0 - f) / 3.2)
    if f == 15:
        tail_env = 0.0

    density = np.clip((sculpted - erode_cut) / max(0.30, 1.0 - erode_cut), 0.0, 1.0) * rise_env * tail_env * edge_mask
    height = (density ** 0.72) * (0.55 + 0.65 * cauliflower)
    alpha = np.clip(density * 2.35, 0.0, 1.0) * edge_mask
    return height, alpha


def _shade_shock_cloud_side(height: np.ndarray, alpha: np.ndarray, side: str) -> np.ndarray:
    lit = _directional_lit_factor(height, side, strength=4.8)
    # Crisp monochrome/cool-ivory billowing cloud shading (tints cleanly to any magic palette)
    r = np.clip(lit * 0.96, 0.0, 1.0)
    g = np.clip(lit * 0.97, 0.0, 1.0)
    b = np.clip(lit * 1.00, 0.0, 1.0)
    rgba = np.zeros((*height.shape, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return rgba


def gen_magic_shock_cloud_pack(
    cell: int = 128,
) -> tuple[Image.Image, dict[str, Image.Image], Image.Image]:
    """Generate 512x512 OneShot billowing shock cloud flipbook + 5x 512x512 lit variants + normal map."""
    lit_cells: dict[str, list[np.ndarray]] = {s: [] for s in LIT_SIDES}
    nrm_cells: list[np.ndarray] = []

    for f in range(16):
        h, a = _bake_shock_cloud_frame(f, cell)
        for side in LIT_SIDES:
            lit_cells[side].append(_shade_shock_cloud_side(h, a, side))
        nrm_cells.append(_normals_from_2d(h, a, strength=4.2))

    lit_sheets = {s: _pack_4x4(lit_cells[s], cell) for s in LIT_SIDES}
    return lit_sheets["top"].copy(), lit_sheets, _pack_4x4(nrm_cells, cell)


def _jagged_bolt_points(
    p0: tuple[float, float],
    p1: tuple[float, float],
    rng: np.random.Generator,
    depth: int = 4,
    disp: float = 28.0,
) -> list[tuple[float, float]]:
    pts = [p0, p1]
    cur_disp = disp
    for _ in range(depth):
        nxt = [pts[0]]
        for a, b in zip(pts[:-1], pts[1:]):
            mx, my = (a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5
            dx, dy = b[0] - a[0], b[1] - a[1]
            mag = math.hypot(dx, dy) + 1e-6
            nx, ny = -dy / mag, dx / mag
            off = float(rng.normal(0.0, cur_disp))
            nxt.append((mx + nx * off, my + ny * off))
            nxt.append(b)
        pts = nxt
        cur_disp *= 0.55
    return pts


def gen_magic_void_lightning_fb(cell: int = 256) -> Image.Image:
    """1024x1024 (4x4 Loop): jagged branching high-voltage forbidden lightning arcs, zero box clip."""
    cells: list[np.ndarray] = []
    edge_mask = _cell_radial_fade(cell, 0.70, 0.93)
    cx = cy = cell * 0.5
    max_r = cell * 0.39

    for f in range(16):
        rng = np.random.default_rng(9100 + f * 37)
        core_l = Image.new("L", (cell, cell), 0)
        glow_l = Image.new("L", (cell, cell), 0)
        dc = ImageDraw.Draw(core_l)
        dg = ImageDraw.Draw(glow_l)

        # 3 primary high-voltage crossing arcs + branching forks per frame
        base_rot = (f / 16.0) * TAU * 0.5
        for b in range(3):
            a0 = base_rot + b * (TAU / 3.0) + float(rng.uniform(-0.35, 0.35))
            a1 = a0 + math.pi + float(rng.uniform(-0.55, 0.55))
            r0 = max_r * float(rng.uniform(0.70, 0.96))
            r1 = max_r * float(rng.uniform(0.70, 0.96))
            p0 = _pol(cx, cy, r0, a0)
            p1 = _pol(cx, cy, r1, a1)
            pts = _jagged_bolt_points(p0, p1, rng, depth=4, disp=cell * 0.095)
            # Clamp points strictly inside safe circular radius
            clamped: list[tuple[float, float]] = []
            for px, py in pts:
                dx, dy = px - cx, py - cy
                d_r = math.hypot(dx, dy)
                if d_r > max_r:
                    px = cx + dx * (max_r / d_r)
                    py = cy + dy * (max_r / d_r)
                clamped.append((px, py))

            dg.line(clamped, fill=220, width=7)
            dc.line(clamped, fill=255, width=3)

            # Spawn 2-3 sharp secondary fork branches off intermediate nodes
            for _fork in range(3):
                idx = int(rng.integers(2, max(3, len(clamped) - 2)))
                fp0 = clamped[idx]
                fang = float(rng.uniform(0.0, TAU))
                flen = cell * float(rng.uniform(0.10, 0.22))
                fp1 = (
                    max(cell * 0.14, min(cell * 0.86, fp0[0] + math.cos(fang) * flen)),
                    max(cell * 0.14, min(cell * 0.86, fp0[1] + math.sin(fang) * flen)),
                )
                fpts = _jagged_bolt_points(fp0, fp1, rng, depth=3, disp=cell * 0.045)
                dg.line(fpts, fill=180, width=4)
                dc.line(fpts, fill=235, width=2)

        # Central crackling plasma node
        nr = cell * float(rng.uniform(0.035, 0.06))
        dg.ellipse((cx - nr * 1.8, cy - nr * 1.8, cx + nr * 1.8, cy + nr * 1.8), fill=230)
        dc.ellipse((cx - nr, cy - nr, cx + nr, cy + nr), fill=255)

        c_arr = np.asarray(core_l.filter(ImageFilter.GaussianBlur(radius=0.6)), dtype=np.float32) / 255.0
        g_tight = np.asarray(glow_l.filter(ImageFilter.GaussianBlur(radius=3.5)), dtype=np.float32) / 255.0
        g_wide = np.asarray(glow_l.filter(ImageFilter.GaussianBlur(radius=9.5)), dtype=np.float32) / 255.0

        # Forbidden violet/electric-cyan plasma corona + razor white-blue arc core
        r_ch = np.clip(0.55 * g_wide + 0.65 * g_tight + 0.95 * c_arr, 0.0, 1.0)
        g_ch = np.clip(0.28 * g_wide + 0.58 * g_tight + 0.98 * c_arr, 0.0, 1.0)
        b_ch = np.clip(0.98 * g_wide + 1.00 * g_tight + 1.00 * c_arr, 0.0, 1.0)
        alpha = np.clip(c_arr * 1.15 + g_tight * 0.85 + g_wide * 0.45, 0.0, 1.0) * edge_mask

        rgba = np.zeros((cell, cell, 4), dtype=np.uint8)
        rgba[..., 0] = np.clip(r_ch * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 1] = np.clip(g_ch * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 2] = np.clip(b_ch * 255.0, 0, 255).astype(np.uint8)
        rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        cells.append(rgba)

    return _pack_4x4(cells, cell)


# ---------------------------------------------------------------------------
# Contact Sheet Visual Inspection Builder
# ---------------------------------------------------------------------------

def build_contact_sheet(
    items: list[tuple[str, Image.Image]],
    out_path: str,
    tile: int = 384,
) -> str:
    """Composite all 9 primary baked magic textures onto a dark labeled 3x3 inspection sheet."""
    cols = 3
    rows = max(1, math.ceil(len(items) / cols))
    pad = 16
    label_h = 30
    w = cols * tile + (cols + 1) * pad
    h = rows * (tile + label_h) + (rows + 1) * pad

    sheet = Image.new("RGB", (w, h), (10, 12, 18))
    draw = ImageDraw.Draw(sheet)

    for idx, (label, img) in enumerate(items):
        r, c = divmod(idx, cols)
        x0 = pad + c * (tile + pad)
        y0 = pad + r * (tile + label_h + pad)

        # Dark subtle checkerboard background to prove alpha cleanliness
        bg = Image.new("RGBA", (tile, tile), (14, 16, 24, 255))
        bg_draw = ImageDraw.Draw(bg)
        sq = 24
        for by in range(0, tile, sq):
            for bx in range(0, tile, sq):
                if ((bx // sq) + (by // sq)) % 2 == 0:
                    bg_draw.rectangle((bx, by, bx + sq, by + sq), fill=(20, 23, 34, 255))

        # Fit aspect cleanly inside tile
        iw, ih = img.size
        scale = min(tile / iw, tile / ih)
        nw, nh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
        resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
        ox, oy = (tile - nw) // 2, (tile - nh) // 2
        bg.alpha_composite(resized, (ox, oy))
        sheet.paste(bg.convert("RGB"), (x0, y0))
        draw.rectangle((x0, y0, x0 + tile - 1, y0 + tile - 1), outline=(55, 65, 90), width=1)
        draw.text((x0 + 6, y0 + tile + 7), f"{label} ({iw}x{ih})", fill=(220, 232, 250))

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    sheet.save(out_path)
    return out_path


# ---------------------------------------------------------------------------
# Full Pack Bake & Registration
# ---------------------------------------------------------------------------

def bake_magic_pack(
    out_dir: str = os.path.join("build", "textures"),
    specs_dir: str = os.path.join("assets", "textures"),
    registry_path: str = os.path.join("assets", "effects", "_textures.json"),
    sheet_path: str | None = os.path.join("build", "textures", "magic_textures_sheet.png"),
    register: bool = True,
) -> dict[str, Any]:
    """Generate all 9 primary magic textures + 10 directional lit variants, recipes, and registry."""
    os.makedirs(out_dir, exist_ok=True)

    # 1. Bake 5 ornate static textures
    celestial = gen_magic_circle_celestial(1024)
    abyssal = gen_magic_circle_abyssal(1024)
    tempest = gen_magic_circle_tempest(1024)
    solaris = gen_magic_circle_solaris(1024)
    pillar_band = gen_magic_rune_pillar_band(1024, 512)

    # 2. Bake 4 animated 4x4 flipbooks (+ 5-way lit variants for fire eruption & shock cloud)
    arcane_burst = gen_magic_arcane_burst_fb(256)
    fire_main, fire_lits, fire_nrm = gen_magic_fire_eruption_pack(256, 128)
    void_lightning = gen_magic_void_lightning_fb(256)
    shock_main, shock_lits, shock_nrm = gen_magic_shock_cloud_pack(128)

    # Assemble all output textures + metadata
    textures_meta: dict[str, dict[str, Any]] = {}
    outputs_to_save: list[tuple[str, Image.Image, int, str, dict[str, Any]]] = [
        (
            "magic_circle_celestial",
            celestial,
            1,
            FALLBACK_SPARKLES,
            {"frames": 1, "mode": "Static", "about": "Imperial Astrolabe / Celestial Orrery mandala (1024x1024)"},
        ),
        (
            "magic_circle_abyssal",
            abyssal,
            1,
            FALLBACK_SPARKLES,
            {"frames": 1, "mode": "Static", "about": "Forbidden Eclipse Hexagram / Dark Ritual seal (1024x1024)"},
        ),
        (
            "magic_circle_tempest",
            tempest,
            1,
            FALLBACK_SPARKLES,
            {"frames": 1, "mode": "Static", "about": "High-Voltage Storm Array / Sky-Lock Octagram (1024x1024)"},
        ),
        (
            "magic_circle_solaris",
            solaris,
            1,
            FALLBACK_SPARKLES,
            {"frames": 1, "mode": "Static", "about": "Sacred Solar Cathedral Rose / Sun-Wheel mandala (1024x1024)"},
        ),
        (
            "magic_rune_pillar_band",
            pillar_band,
            1,
            FALLBACK_SPARKLES,
            {"frames": 1, "mode": "TileU", "about": "Seamless H-tiling arcane light-curtain & glyph wall (1024x512)"},
        ),
        (
            "magic_arcane_burst_fb",
            arcane_burst,
            4,
            FALLBACK_SPARKLES,
            {"frames": 16, "mode": "OneShot", "about": "4x4 OneShot expanding starburst + arcane shock-ring + sparks"},
        ),
        (
            "magic_fire_eruption_fb",
            fire_main,
            4,
            FALLBACK_FIRE,
            {
                "frames": 16,
                "mode": "OneShot",
                "lit": {s: f"magic_fire_eruption_fb_lit_{s}" for s in LIT_SIDES},
                "about": "4x4 OneShot stylized anime solar flame eruption with dark outer edge + 5-way lit variants",
            },
        ),
        (
            "magic_void_lightning_fb",
            void_lightning,
            4,
            FALLBACK_SPARKLES,
            {"frames": 16, "mode": "Loop", "about": "4x4 Loop jagged branching high-voltage forbidden lightning arcs"},
        ),
        (
            "magic_shock_cloud_fb",
            shock_main,
            4,
            FALLBACK_SMOKE,
            {
                "frames": 16,
                "mode": "OneShot",
                "lit": {s: f"magic_shock_cloud_fb_lit_{s}" for s in LIT_SIDES},
                "about": "4x4 OneShot billowing magical impact shockwave cloud + 5-way lit variants",
            },
        ),
    ]

    # Add 5-way directional lit variants for fire eruption & shock cloud
    for side in LIT_SIDES:
        outputs_to_save.append(
            (
                f"magic_fire_eruption_fb_lit_{side}",
                fire_lits[side],
                4,
                FALLBACK_FIRE,
                {"frames": 16, "mode": "OneShot", "of": "magic_fire_eruption_fb", "light": side},
            )
        )
        outputs_to_save.append(
            (
                f"magic_shock_cloud_fb_lit_{side}",
                shock_lits[side],
                4,
                FALLBACK_SMOKE,
                {"frames": 16, "mode": "OneShot", "of": "magic_shock_cloud_fb", "light": side},
            )
        )

    # Save normal maps alongside volumetric packs for Godot/Unreal/Unity/mesh usage
    fire_nrm.save(os.path.join(out_dir, "magic_fire_eruption_fb_normal.png"))
    shock_nrm.save(os.path.join(out_dir, "magic_shock_cloud_fb_normal.png"))

    for key, img, grid, fallback, extra in outputs_to_save:
        png_path = os.path.join(out_dir, f"{key}.png").replace("\\", "/")
        img.save(png_path)
        w, h = img.size
        textures_meta[key] = {
            "file": png_path,
            "width": w,
            "height": h,
            "grid": grid,
            "frames": extra["frames"],
            "mode": extra["mode"],
            "fallback": fallback,
            **({k: v for k, v in extra.items() if k in ("lit", "of", "light")}),
        }

    if register:
        os.makedirs(specs_dir, exist_ok=True)
        for key, info in textures_meta.items():
            recipe_doc: dict[str, Any] = {
                "engine": "fx",
                "recipe": "magic_textures",
                "generator": "kit/vfx/magic_textures.py",
                "frames": info["frames"],
                "grid": info["grid"],
                "size": [info["width"], info["height"]],
                "mode": info["mode"],
            }
            if "lit" in info:
                recipe_doc["lit"] = info["lit"]
            if "of" in info:
                recipe_doc["of"] = info["of"]
                recipe_doc["light"] = info["light"]
            spec_path = os.path.join(specs_dir, f"{key}.json")
            with open(spec_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(recipe_doc, fh, indent=1)
                fh.write("\n")

        # Merge cleanly into assets/effects/_textures.json preserving all existing entries
        reg_doc: dict[str, Any] = {}
        if os.path.isfile(registry_path):
            with open(registry_path, encoding="utf-8") as fh:
                reg_doc = json.load(fh)
        for key, info in textures_meta.items():
            prev_id = ""
            if isinstance(reg_doc.get(key), dict) and isinstance(reg_doc[key].get("id"), str):
                prev_id = reg_doc[key]["id"]
            reg_doc[key] = {
                "id": prev_id,
                "fallback": info["fallback"],
                "grid": info["grid"],
                "file": info["file"],
            }
        os.makedirs(os.path.dirname(registry_path) or ".", exist_ok=True)
        with open(registry_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(reg_doc, fh, indent=1)
            fh.write("\n")

    contact_out = None
    if sheet_path:
        contact_items = [
            ("magic_circle_celestial", celestial),
            ("magic_circle_abyssal", abyssal),
            ("magic_circle_tempest", tempest),
            ("magic_circle_solaris", solaris),
            ("magic_rune_pillar_band", pillar_band),
            ("magic_arcane_burst_fb (4x4)", arcane_burst),
            ("magic_fire_eruption_fb (4x4)", fire_main),
            ("magic_void_lightning_fb (4x4)", void_lightning),
            ("magic_shock_cloud_fb (4x4)", shock_main),
        ]
        contact_out = build_contact_sheet(contact_items, sheet_path)

    return {
        "schema": 1,
        "status": "pass",
        "summary": f"baked {len(textures_meta)} magic textures/flipbooks ({'registered' if register else 'raw only'})",
        "registered": register,
        "count": len(textures_meta),
        "contact_sheet": contact_out.replace("\\", "/") if contact_out else None,
        "textures": textures_meta,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="magic_textures.py")
    parser.add_argument("--out", default=os.path.join("build", "textures"))
    parser.add_argument("--specs", default=os.path.join("assets", "textures"))
    parser.add_argument("--registry", default=os.path.join("assets", "effects", "_textures.json"))
    parser.add_argument("--sheet", default=os.path.join("build", "textures", "magic_textures_sheet.png"))
    parser.add_argument("--no-register", action="store_true", help="Bake PNGs + contact sheet without touching assets/")
    ns = parser.parse_args(argv)

    res = bake_magic_pack(
        out_dir=ns.out,
        specs_dir=ns.specs,
        registry_path=ns.registry,
        sheet_path=ns.sheet,
        register=not ns.no_register,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
