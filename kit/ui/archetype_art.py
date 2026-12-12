"""archetype_art.py — Authored Art-Kit Generator for Parallax UI v11 (Pillar 3).

Generates genuine, cohesive, material-authentic UI widget art kits for all 6 AAA UI
archetypes so hero screens never fall back to bare wireframe boxes:

  - radial    : radial_ring.png (sculpted concentric beveled bezel with clear center),
                radial_wedge.png (translucent curved sector wedge highlight),
                radial_hub.png (central engraved medallion hub).
  - skilltree : node_locked.png, node_available.png, node_unlocked.png, node_maxed.png
                (recessed luminous metal/rune sockets across all 4 progression states).
  - card      : card_frame.png (sculpted ornate border with transparent center window),
                card_vignette.png (clean dark figure-ground radial studio vignette backing).
  - drum      : drum_housing.png (physical recessed metallic odometer aperture with clear window),
                drum_glass.png (specular curved glass cover strip with cylindrical depth shade).
  - slider    : slider_track.png (recessed grooved detent rail with chamfered endcaps),
                slider_knob.png (physical knurled/beveled metallic knob with center pip).
  - inspect3d : stage_pedestal.png (atmospheric dark studio spotlight pedestal with elliptical
                floor reflection/contact shadow and clean corner reticle ticks).

Uses ``svg_render.py`` (Edge Chromium + pure-Python fallback) + ``surface.py`` tactile
material synthesis + ``comp.py`` optical bloom/finishing, with optional Blender Cycles
3D beveled lookdev via ``lookdev.py`` when ``--engine cycles`` is selected.

CLI:
    python kit/ui/archetype_art.py <identity>
        --archetype radial|skilltree|card|drum|slider|inspect3d|all
        [--style brass|gothic|paper|tactical|neon]
        [--engine surface|cycles]
        [--size 512]
        [--backend auto|chromium|python]
        [--seed 7]
        [--art assets/ui/art]

Python API:
    from archetype_art import generate_archetype_art, ARCHETYPES, STYLES, ARCHETYPE_PIECES
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
ROOT = os.path.dirname(KIT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if KIT not in sys.path:
    sys.path.insert(0, KIT)

import comp as C  # noqa: E402
import surface as S  # noqa: E402
import svg_render as SR  # noqa: E402

try:
    from blender_path import find_blender
except ImportError:  # pragma: no cover
    def find_blender() -> str | None:
        return None


ARCHETYPES: tuple[str, ...] = ("radial", "skilltree", "card", "drum", "slider", "inspect3d")
STYLES: tuple[str, ...] = ("brass", "gothic", "paper", "tactical", "neon")
ENGINES: tuple[str, ...] = ("surface", "cycles")

ARCHETYPE_PIECES: dict[str, tuple[str, ...]] = {
    "radial": ("radial_ring", "radial_wedge", "radial_hub"),
    "skilltree": ("node_locked", "node_available", "node_unlocked", "node_maxed"),
    "card": ("card_frame", "card_vignette"),
    "drum": ("drum_housing", "drum_glass"),
    "slider": ("slider_track", "slider_knob"),
    "inspect3d": ("stage_pedestal",),
}

STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "brass": {
        "metal": "#c49a45",
        "metal_hi": "#f7df99",
        "metal_lo": "#443013",
        "dark": "#12100e",
        "well": "#0c0a08",
        "accent": "#ff9e3d",
        "accent2": "#ffd97d",
        "muted": "#6e5d46",
        "glow": "#ffb84d",
        "surface": "brass",
        "surface_strength": 0.56,
        "lookdev": "aged_brass",
        "lut": "warm_cathedral",
        "light_angle": -45.0,
    },
    "gothic": {
        "metal": "#878d99",
        "metal_hi": "#dde3ee",
        "metal_lo": "#262830",
        "dark": "#0d0b10",
        "well": "#08060a",
        "accent": "#d93248",
        "accent2": "#e6b85c",
        "muted": "#595563",
        "glow": "#ff475e",
        "surface": "steel",
        "surface_strength": 0.60,
        "lookdev": "cathedral_iron",
        "lut": "warm_cathedral",
        "light_angle": -50.0,
    },
    "paper": {
        "metal": "#cbb68c",
        "metal_hi": "#f4ebd7",
        "metal_lo": "#5b4a34",
        "dark": "#1d1814",
        "well": "#14100d",
        "accent": "#c93f2b",
        "accent2": "#e09f3e",
        "muted": "#7a6d5a",
        "glow": "#e86443",
        "surface": "washi",
        "surface_strength": 0.52,
        "lookdev": "aged_brass",
        "lut": "sumi_print",
        "light_angle": -40.0,
    },
    "tactical": {
        "metal": "#687685",
        "metal_hi": "#c0cfde",
        "metal_lo": "#1f2630",
        "dark": "#0d1218",
        "well": "#080c11",
        "accent": "#4fd8ff",
        "accent2": "#ffb547",
        "muted": "#4d5c6b",
        "glow": "#5ce1ff",
        "surface": "steel",
        "surface_strength": 0.54,
        "lookdev": "gunmetal",
        "lut": "tactical_nvg",
        "light_angle": -45.0,
    },
    "neon": {
        "metal": "#4e5c78",
        "metal_hi": "#9fc5ff",
        "metal_lo": "#181d2c",
        "dark": "#090b14",
        "well": "#05070e",
        "accent": "#3bf0ff",
        "accent2": "#ff4fd8",
        "muted": "#4b5470",
        "glow": "#4df4ff",
        "surface": "optical",
        "surface_strength": 0.48,
        "lookdev": "blued_steel",
        "lut": "neon_arcade",
        "light_angle": -45.0,
    },
}


# --------------------------------------------------------------------------- color & geometry helpers
def _hex_rgb(val: str, default: tuple[int, int, int] = (200, 160, 75)) -> tuple[int, int, int]:
    s = str(val or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) >= 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except ValueError:
            pass
    return default


def _rgb_hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(
        max(0, min(255, int(round(rgb[0])))),
        max(0, min(255, int(round(rgb[1])))),
        max(0, min(255, int(round(rgb[2])))),
    )


def _mix_hex(a: str, b: str, t: float) -> str:
    ca, cb = _hex_rgb(a), _hex_rgb(b)
    t = max(0.0, min(1.0, float(t)))
    return _rgb_hex((
        int(round(ca[0] * (1.0 - t) + cb[0] * t)),
        int(round(ca[1] * (1.0 - t) + cb[1] * t)),
        int(round(ca[2] * (1.0 - t) + cb[2] * t)),
    ))


def _annular_sector_path(cx: float, cy: float, r_in: float, r_out: float, a0_deg: float, a1_deg: float) -> str:
    """Closed SVG path for an annular sector from a0_deg to a1_deg (SVG degrees, 0=right, -90=top)."""
    r0, r1 = math.radians(a0_deg), math.radians(a1_deg)
    ox0, oy0 = cx + r_out * math.cos(r0), cy + r_out * math.sin(r0)
    ox1, oy1 = cx + r_out * math.cos(r1), cy + r_out * math.sin(r1)
    ix1, iy1 = cx + r_in * math.cos(r1), cy + r_in * math.sin(r1)
    ix0, iy0 = cx + r_in * math.cos(r0), cy + r_in * math.sin(r0)
    large = 1 if abs(a1_deg - a0_deg) > 180.0 else 0
    return (
        f"M {ox0:.2f} {oy0:.2f} "
        f"A {r_out:.2f} {r_out:.2f} 0 {large} 1 {ox1:.2f} {oy1:.2f} "
        f"L {ix1:.2f} {iy1:.2f} "
        f"A {r_in:.2f} {r_in:.2f} 0 {large} 0 {ix0:.2f} {iy0:.2f} Z"
    )


def _merge_palette(style: str, palette: dict[str, Any] | None = None) -> dict[str, Any]:
    pal = dict(STYLE_PRESETS[style])
    if isinstance(palette, dict):
        for k, v in palette.items():
            if v is not None:
                pal[k] = v
    return pal


# --------------------------------------------------------------------------- 1. RADIAL SVG builders
def _svg_radial_ring(pal: dict[str, Any], n: int = 512) -> str:
    """Sculpted concentric beveled outer ring bezel with transparent center & radial degree ticks."""
    cx = cy = n * 0.5
    r_outer = n * 0.465
    r_mid_out = n * 0.432
    r_mid_in = n * 0.252
    r_inner = n * 0.224
    r_tick_out = n * 0.422
    r_tick_in = n * 0.402

    # Ring annulus as evenodd path (clean transparent center hole!)
    def _ring_evenodd(ro: float, ri: float) -> str:
        return (
            f"M {cx - ro:.2f} {cy:.2f} A {ro:.2f} {ro:.2f} 0 1 0 {cx + ro:.2f} {cy:.2f} "
            f"A {ro:.2f} {ro:.2f} 0 1 0 {cx - ro:.2f} {cy:.2f} Z "
            f"M {cx - ri:.2f} {cy:.2f} A {ri:.2f} {ri:.2f} 0 1 1 {cx + ri:.2f} {cy:.2f} "
            f"A {ri:.2f} {ri:.2f} 0 1 1 {cx - ri:.2f} {cy:.2f} Z"
        )

    ticks: list[str] = []
    for deg in range(0, 360, 10):
        rad = math.radians(deg)
        major = (deg % 45 == 0)
        ti = r_tick_in - (n * 0.014 if major else 0.0)
        x1, y1 = cx + ti * math.cos(rad), cy + ti * math.sin(rad)
        x2, y2 = cx + r_tick_out * math.cos(rad), cy + r_tick_out * math.sin(rad)
        sw = max(1.2, n * (0.0042 if major else 0.0020))
        op = "0.78" if major else "0.38"
        ticks.append(
            f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
            f'stroke="{pal["metal_hi"]}" stroke-width="{sw:.2f}" stroke-opacity="{op}" stroke-linecap="round"/>'
        )

    studs: list[str] = []
    r_stud = (r_outer + r_mid_out) * 0.5
    sr = max(2.2, n * 0.0085)
    for i in range(8):
        rad = math.radians(i * 45.0 - 90.0)
        sx, sy = cx + r_stud * math.cos(rad), cy + r_stud * math.sin(rad)
        studs.append(
            f'<circle cx="{sx:.2f}" cy="{sy:.2f}" r="{sr * 1.25:.2f}" fill="{pal["metal_lo"]}" fill-opacity="0.88"/>'
            f'<circle cx="{sx:.2f}" cy="{sy:.2f}" r="{sr:.2f}" fill="url(#studGrad)"/>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n}" height="{n}">
  <defs>
    <linearGradient id="rimGrad" x1="12%" y1="8%" x2="88%" y2="92%">
      <stop offset="0%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="32%" stop-color="{pal["metal"]}"/>
      <stop offset="70%" stop-color="{pal["metal_lo"]}"/>
      <stop offset="100%" stop-color="{pal["metal"]}"/>
    </linearGradient>
    <linearGradient id="rimInner" x1="88%" y1="90%" x2="12%" y2="10%">
      <stop offset="0%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="48%" stop-color="{pal["metal"]}"/>
      <stop offset="100%" stop-color="{pal["metal_lo"]}"/>
    </linearGradient>
    <radialGradient id="channelGrad" cx="50%" cy="46%" r="52%">
      <stop offset="42%" stop-color="{pal["well"]}" stop-opacity="0.82"/>
      <stop offset="76%" stop-color="{pal["dark"]}" stop-opacity="0.72"/>
      <stop offset="100%" stop-color="{pal["well"]}" stop-opacity="0.90"/>
    </radialGradient>
    <radialGradient id="studGrad" cx="35%" cy="32%" r="65%">
      <stop offset="0%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="65%" stop-color="{pal["metal"]}"/>
      <stop offset="100%" stop-color="{pal["metal_lo"]}"/>
    </radialGradient>
  </defs>
  <!-- Recessed translucent wheel channel -->
  <path d="{_ring_evenodd(r_mid_out, r_mid_in)}" fill="url(#channelGrad)" fill-rule="evenodd"/>
  <!-- Sculpted outer metallic collar -->
  <path d="{_ring_evenodd(r_outer, r_mid_out)}" fill="url(#rimGrad)" fill-rule="evenodd" stroke="{pal["metal_lo"]}" stroke-width="{n * 0.004:.2f}"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_outer - n * 0.005:.2f}" fill="none" stroke="{pal["metal_hi"]}" stroke-width="{n * 0.003:.2f}" stroke-opacity="0.75"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_mid_out:.2f}" fill="none" stroke="{pal["metal_lo"]}" stroke-width="{n * 0.005:.2f}" stroke-opacity="0.85"/>
  <!-- Sculpted inner hub collar -->
  <path d="{_ring_evenodd(r_mid_in, r_inner)}" fill="url(#rimInner)" fill-rule="evenodd" stroke="{pal["metal_lo"]}" stroke-width="{n * 0.0035:.2f}"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_mid_in:.2f}" fill="none" stroke="{pal["accent"]}" stroke-width="{n * 0.0028:.2f}" stroke-opacity="0.55"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_inner + n * 0.003:.2f}" fill="none" stroke="{pal["metal_hi"]}" stroke-width="{n * 0.0025:.2f}" stroke-opacity="0.65"/>
  <!-- Fine engraved concentric track guides -->
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{(r_mid_out + r_mid_in) * 0.5:.2f}" fill="none" stroke="{pal["metal"]}" stroke-width="{n * 0.002:.2f}" stroke-opacity="0.32" stroke-dasharray="{n * 0.018:.1f} {n * 0.012:.1f}"/>
  {"".join(ticks)}
  {"".join(studs)}
</svg>'''


def _svg_radial_wedge(pal: dict[str, Any], n: int = 512) -> str:
    """Translucent curved sector wedge highlight centered at top (-90 deg) for active slice."""
    cx = cy = n * 0.5
    r_out = n * 0.432
    r_in = n * 0.254
    span = 58.0
    a0, a1 = -90.0 - span * 0.5, -90.0 + span * 0.5
    sector = _annular_sector_path(cx, cy, r_in, r_out, a0, a1)
    outer_rim = _annular_sector_path(cx, cy, r_out - n * 0.016, r_out, a0 + 1.0, a1 - 1.0)
    inner_rim = _annular_sector_path(cx, cy, r_in, r_in + n * 0.009, a0 + 2.0, a1 - 2.0)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n}" height="{n}">
  <defs>
    <radialGradient id="wedgeFill" cx="50%" cy="50%" r="48%">
      <stop offset="48%" stop-color="{pal["accent"]}" stop-opacity="0.16"/>
      <stop offset="76%" stop-color="{pal["accent"]}" stop-opacity="0.44"/>
      <stop offset="94%" stop-color="{pal["accent2"]}" stop-opacity="0.68"/>
      <stop offset="100%" stop-color="{pal["metal_hi"]}" stop-opacity="0.82"/>
    </radialGradient>
    <linearGradient id="arcRim" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{pal["accent"]}" stop-opacity="0.20"/>
      <stop offset="50%" stop-color="{pal["metal_hi"]}" stop-opacity="0.96"/>
      <stop offset="100%" stop-color="{pal["accent"]}" stop-opacity="0.20"/>
    </linearGradient>
  </defs>
  <path d="{sector}" fill="url(#wedgeFill)" stroke="{pal["accent2"]}" stroke-width="{n * 0.0035:.2f}" stroke-opacity="0.80"/>
  <path d="{outer_rim}" fill="url(#arcRim)"/>
  <path d="{inner_rim}" fill="{pal["accent2"]}" fill-opacity="0.48"/>
</svg>'''


def _svg_radial_hub(pal: dict[str, Any], n: int = 256) -> str:
    """Central engraved medallion hub with chamfered metallic collar and dark enamel well."""
    cx = cy = n * 0.5
    r_out = n * 0.455
    r_bevel = n * 0.395
    r_well = n * 0.345

    marks: list[str] = []
    for i in range(4):
        rad = math.radians(i * 90.0)
        x1, y1 = cx + r_bevel * 0.92 * math.cos(rad), cy + r_bevel * 0.92 * math.sin(rad)
        x2, y2 = cx + r_out * 0.96 * math.cos(rad), cy + r_out * 0.96 * math.sin(rad)
        marks.append(
            f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
            f'stroke="{pal["accent2"]}" stroke-width="{n * 0.012:.2f}" stroke-linecap="round"/>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n}" height="{n}">
  <defs>
    <linearGradient id="hubMetal" x1="15%" y1="10%" x2="85%" y2="90%">
      <stop offset="0%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="40%" stop-color="{pal["metal"]}"/>
      <stop offset="100%" stop-color="{pal["metal_lo"]}"/>
    </linearGradient>
    <radialGradient id="hubWell" cx="46%" cy="38%" r="60%">
      <stop offset="0%" stop-color="{_mix_hex(pal["dark"], pal["metal"], 0.16)}"/>
      <stop offset="72%" stop-color="{pal["dark"]}"/>
      <stop offset="100%" stop-color="{pal["well"]}"/>
    </radialGradient>
  </defs>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_out:.2f}" fill="url(#hubMetal)" stroke="{pal["metal_lo"]}" stroke-width="{n * 0.012:.2f}"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_bevel:.2f}" fill="{pal["metal_lo"]}" fill-opacity="0.82"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_well:.2f}" fill="url(#hubWell)" stroke="{pal["metal"]}" stroke-width="{n * 0.009:.2f}"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_well * 0.84:.2f}" fill="none" stroke="{pal["accent"]}" stroke-width="{n * 0.006:.2f}" stroke-opacity="0.45"/>
  {"".join(marks)}
</svg>'''


# --------------------------------------------------------------------------- 2. SKILLTREE SVG builders
def _svg_skill_node(pal: dict[str, Any], state: str, n: int = 256) -> str:
    """Recessed luminous metal/rune socket for one of the 4 states: locked, available, unlocked, maxed."""
    cx = cy = n * 0.5
    r_out = n * 0.42
    r_inner = n * 0.335
    r_well = n * 0.295

    if state == "locked":
        rim_hi = _mix_hex(pal["muted"], "#ffffff", 0.15)
        rim_mid = pal["muted"]
        rim_lo = pal["well"]
        ring_col = pal["muted"]
        ring_op = 0.35
        well_c = pal["well"]
        jewels = 0
        crown = False
    elif state == "available":
        rim_hi = pal["metal_hi"]
        rim_mid = pal["metal"]
        rim_lo = pal["metal_lo"]
        ring_col = pal["accent2"]
        ring_op = 0.85
        well_c = _mix_hex(pal["dark"], pal["accent2"], 0.16)
        jewels = 2
        crown = False
    elif state == "unlocked":
        rim_hi = _mix_hex(pal["metal_hi"], pal["accent"], 0.25)
        rim_mid = pal["metal"]
        rim_lo = pal["metal_lo"]
        ring_col = pal["accent"]
        ring_op = 0.95
        well_c = _mix_hex(pal["dark"], pal["accent"], 0.28)
        jewels = 4
        crown = False
    else:  # maxed
        rim_hi = "#fff6d6"
        rim_mid = pal["accent2"]
        rim_lo = pal["metal_lo"]
        ring_col = pal["glow"]
        ring_op = 1.0
        well_c = _mix_hex(pal["dark"], pal["glow"], 0.36)
        jewels = 4
        crown = True

    extras: list[str] = []
    # Engraved cardinal notches on the outer collar
    for i in range(4):
        deg = i * 90.0 - 90.0
        rad = math.radians(deg)
        x1, y1 = cx + r_inner * math.cos(rad), cy + r_inner * math.sin(rad)
        x2, y2 = cx + r_out * math.cos(rad), cy + r_out * math.sin(rad)
        extras.append(
            f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
            f'stroke="{rim_lo}" stroke-width="{n * 0.016:.2f}"/>'
        )

    if jewels > 0:
        angles = [-90.0, 90.0] if jewels == 2 else [-90.0, 0.0, 90.0, 180.0]
        jr = n * 0.032 if crown else n * 0.025
        for deg in angles:
            rad = math.radians(deg)
            jx = cx + (r_out - n * 0.012) * math.cos(rad)
            jy = cy + (r_out - n * 0.012) * math.sin(rad)
            pts = f"{jx:.1f},{jy - jr:.1f} {jx + jr:.1f},{jy:.1f} {jx:.1f},{jy + jr:.1f} {jx - jr:.1f},{jy:.1f}"
            extras.append(
                f'<polygon points="{pts}" fill="{ring_col}" stroke="{rim_hi}" stroke-width="{n * 0.007:.2f}"/>'
            )

    if crown:
        # Outer radiant filigree crest for maxed mastery nodes
        ro2 = n * 0.468
        pts_star: list[str] = []
        for k in range(16):
            rad = math.radians(k * 22.5 - 90.0)
            rr = ro2 if (k % 2 == 0) else (r_out + n * 0.010)
            pts_star.append(f"{cx + rr * math.cos(rad):.1f},{cy + rr * math.sin(rad):.1f}")
        extras.insert(
            0,
            f'<polygon points="{" ".join(pts_star)}" fill="url(#bezelGrad)" fill-opacity="0.88" '
            f'stroke="{rim_hi}" stroke-width="{n * 0.008:.2f}"/>',
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n}" height="{n}">
  <defs>
    <linearGradient id="bezelGrad" x1="12%" y1="10%" x2="88%" y2="90%">
      <stop offset="0%" stop-color="{rim_hi}"/>
      <stop offset="42%" stop-color="{rim_mid}"/>
      <stop offset="100%" stop-color="{rim_lo}"/>
    </linearGradient>
    <radialGradient id="wellGrad" cx="48%" cy="40%" r="58%">
      <stop offset="0%" stop-color="{well_c}"/>
      <stop offset="76%" stop-color="{pal["dark"]}"/>
      <stop offset="100%" stop-color="{pal["well"]}"/>
    </radialGradient>
    <radialGradient id="haloGrad" cx="50%" cy="50%" r="50%">
      <stop offset="65%" stop-color="{ring_col}" stop-opacity="{ring_op * 0.55:.2f}"/>
      <stop offset="100%" stop-color="{ring_col}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{n * 0.48:.2f}" fill="url(#haloGrad)"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_out:.2f}" fill="url(#bezelGrad)" stroke="{rim_lo}" stroke-width="{n * 0.014:.2f}"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_inner:.2f}" fill="{pal["well"]}" stroke="{rim_hi}" stroke-width="{n * 0.008:.2f}" stroke-opacity="0.72"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_well:.2f}" fill="url(#wellGrad)" stroke="{ring_col}" stroke-width="{n * 0.014:.2f}" stroke-opacity="{ring_op:.2f}"/>
  {"".join(extras)}
</svg>'''


# --------------------------------------------------------------------------- 3. CARD SVG builders
def _svg_card_frame(pal: dict[str, Any], w: int, h: int) -> str:
    """Sculpted ornate card border with COMPLETELY CLEAR center window."""
    m = max(6.0, min(w, h) * 0.028)
    bw = max(14.0, min(w, h) * 0.068)
    ch = max(12.0, min(w, h) * 0.065)

    # Outer octagonal chamfered silhouette + inner cutout using evenodd -> guaranteed transparent center!
    def _chamfer_rect(x0: float, y0: float, x1: float, y1: float, c: float) -> str:
        return (
            f"M {x0 + c:.2f} {y0:.2f} L {x1 - c:.2f} {y0:.2f} L {x1:.2f} {y0 + c:.2f} "
            f"L {x1:.2f} {y1 - c:.2f} L {x1 - c:.2f} {y1:.2f} L {x0 + c:.2f} {y1:.2f} "
            f"L {x0:.2f} {y1 - c:.2f} L {x0:.2f} {y0 + c:.2f} Z"
        )

    outer_p = _chamfer_rect(m, m, w - m, h - m, ch)
    inner_p = _chamfer_rect(m + bw, m + bw, w - m - bw, h - m - bw, ch * 0.65)
    trim_p = _chamfer_rect(m + bw * 0.5, m + bw * 0.5, w - m - bw * 0.5, h - m - bw * 0.5, ch * 0.82)

    # Corner ornate brackets & diamond finials
    finials: list[str] = []
    d = bw * 0.55
    for cx, cy in (
        (w * 0.5, m + bw * 0.5),
        (w * 0.5, h - m - bw * 0.5),
        (m + bw * 0.5, h * 0.5),
        (w - m - bw * 0.5, h * 0.5),
    ):
        pts = f"{cx:.1f},{cy - d:.1f} {cx + d * 1.15:.1f},{cy:.1f} {cx:.1f},{cy + d:.1f} {cx - d * 1.15:.1f},{cy:.1f}"
        finials.append(
            f'<polygon points="{pts}" fill="url(#cardMetal)" stroke="{pal["metal_lo"]}" stroke-width="2"/>'
            f'<polygon points="{cx:.1f},{cy - d * 0.48:.1f} {cx + d * 0.55:.1f},{cy:.1f} {cx:.1f},{cy + d * 0.48:.1f} {cx - d * 0.55:.1f},{cy:.1f}" fill="{pal["accent"]}"/>'
        )

    # Corner studs
    sr = max(2.8, bw * 0.17)
    for sx, sy in (
        (m + ch * 0.82, m + ch * 0.82),
        (w - m - ch * 0.82, m + ch * 0.82),
        (m + ch * 0.82, h - m - ch * 0.82),
        (w - m - ch * 0.82, h - m - ch * 0.82),
    ):
        finials.append(
            f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="{sr * 1.3:.1f}" fill="{pal["metal_lo"]}"/>'
            f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="{sr:.1f}" fill="{pal["metal_hi"]}"/>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">
  <defs>
    <linearGradient id="cardMetal" x1="8%" y1="6%" x2="92%" y2="94%">
      <stop offset="0%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="28%" stop-color="{pal["metal"]}"/>
      <stop offset="68%" stop-color="{pal["metal_lo"]}"/>
      <stop offset="100%" stop-color="{pal["metal"]}"/>
    </linearGradient>
    <linearGradient id="cardEdge" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="50%" stop-color="{pal["accent2"]}" stop-opacity="0.72"/>
      <stop offset="100%" stop-color="{pal["metal_lo"]}"/>
    </linearGradient>
  </defs>
  <path d="{outer_p} {inner_p}" fill="url(#cardMetal)" fill-rule="evenodd" stroke="{pal["metal_lo"]}" stroke-width="2.5"/>
  <path d="{trim_p}" fill="none" stroke="url(#cardEdge)" stroke-width="2.0"/>
  <path d="{inner_p}" fill="none" stroke="{pal["metal_hi"]}" stroke-width="1.6" stroke-opacity="0.75"/>
  {"".join(finials)}
</svg>'''


def _gen_card_vignette(pal: dict[str, Any], w: int, h: int) -> Image.Image:
    """Clean dark figure-ground radial studio vignette backing so hero art pops crisply."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = (xx / max(1.0, w - 1) - 0.5) * 2.0
    ny = (yy / max(1.0, h - 1) - 0.44) * 2.0
    r = np.hypot(nx * 0.92, ny * 0.78)

    well = np.array(_hex_rgb(pal["well"]), dtype=np.float32) / 255.0
    dark = np.array(_hex_rgb(pal["dark"]), dtype=np.float32) / 255.0
    accent = np.array(_hex_rgb(pal["accent"]), dtype=np.float32) / 255.0

    # Soft dark studio key halo behind center subject fading cleanly into deep dark corners
    center_glow = np.exp(-(r ** 2) / 0.42)
    rgb = (
        well[None, None, :] * (1.0 - center_glow[..., None])
        + (dark * 1.45 + accent * 0.14)[None, None, :] * center_glow[..., None]
    )
    # Subtle top spotlight falloff + edge dark framing
    edge_dark = np.clip((r - 0.55) / 0.85, 0.0, 1.0) ** 1.5
    rgb = rgb * (1.0 - edge_dark[..., None] * 0.62)
    # Very subtle radial alpha feather right at extreme corners (mostly opaque dark backing)
    alpha = np.full((h, w), 0.94, dtype=np.float32)
    merged = np.concatenate([np.clip(rgb, 0.0, 1.0), alpha[..., None]], axis=-1)
    return Image.fromarray(np.clip(np.round(merged * 255.0), 0, 255).astype(np.uint8), "RGBA")


# --------------------------------------------------------------------------- 4. DRUM SVG & glass builders
def _svg_drum_housing(pal: dict[str, Any], w: int, h: int, cols: int = 4) -> str:
    """Physical recessed metallic mechanical odometer window aperture with beveled vertical dividers."""
    m = max(4.0, h * 0.05)
    bw = max(10.0, h * 0.14)
    rx = max(6.0, h * 0.11)

    outer = f"M {m + rx:.1f} {m:.1f} H {w - m - rx:.1f} Q {w - m:.1f} {m:.1f} {w - m:.1f} {m + rx:.1f} V {h - m - rx:.1f} Q {w - m:.1f} {h - m:.1f} {w - m - rx:.1f} {h - m:.1f} H {m + rx:.1f} Q {m:.1f} {h - m:.1f} {m:.1f} {h - m - rx:.1f} V {m + rx:.1f} Q {m:.1f} {m:.1f} {m + rx:.1f} {m:.1f} Z"
    ix0, iy0, ix1, iy1 = m + bw, m + bw, w - m - bw, h - m - bw
    irx = max(3.0, rx * 0.45)
    inner = f"M {ix0 + irx:.1f} {iy0:.1f} H {ix1 - irx:.1f} Q {ix1:.1f} {iy0:.1f} {ix1:.1f} {iy0 + irx:.1f} V {iy1 - irx:.1f} Q {ix1:.1f} {iy1:.1f} {ix1 - irx:.1f} {iy1:.1f} H {ix0 + irx:.1f} Q {ix0:.1f} {iy1:.1f} {ix0:.1f} {iy1 - irx:.1f} V {iy0 + irx:.1f} Q {ix0:.1f} {iy0:.1f} {ix0 + irx:.1f} {iy0:.1f} Z"

    dividers: list[str] = []
    inner_w = ix1 - ix0
    for i in range(1, cols):
        dx = ix0 + inner_w * (i / cols)
        dividers.append(
            f'<rect x="{dx - 2.4:.1f}" y="{iy0:.1f}" width="4.8" height="{iy1 - iy0:.1f}" fill="url(#divMetal)"/>'
            f'<line x1="{dx - 2.4:.1f}" y1="{iy0:.1f}" x2="{dx - 2.4:.1f}" y2="{iy1:.1f}" stroke="{pal["well"]}" stroke-width="1.2"/>'
            f'<line x1="{dx + 2.4:.1f}" y1="{iy0:.1f}" x2="{dx + 2.4:.1f}" y2="{iy1:.1f}" stroke="{pal["metal_hi"]}" stroke-width="1.0" stroke-opacity="0.6"/>'
        )

    rivets: list[str] = []
    rr = max(2.2, bw * 0.22)
    for rxp, ryp in (
        (m + bw * 0.5, m + bw * 0.5),
        (w - m - bw * 0.5, m + bw * 0.5),
        (m + bw * 0.5, h - m - bw * 0.5),
        (w - m - bw * 0.5, h - m - bw * 0.5),
    ):
        rivets.append(
            f'<circle cx="{rxp:.1f}" cy="{ryp:.1f}" r="{rr * 1.35:.1f}" fill="{pal["metal_lo"]}"/>'
            f'<circle cx="{rxp:.1f}" cy="{ryp:.1f}" r="{rr:.1f}" fill="{pal["metal_hi"]}"/>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">
  <defs>
    <linearGradient id="drumBezel" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="22%" stop-color="{pal["metal"]}"/>
      <stop offset="78%" stop-color="{pal["metal_lo"]}"/>
      <stop offset="100%" stop-color="{pal["metal"]}"/>
    </linearGradient>
    <linearGradient id="divMetal" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{pal["metal_lo"]}"/>
      <stop offset="45%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="100%" stop-color="{pal["metal_lo"]}"/>
    </linearGradient>
  </defs>
  <path d="{outer} {inner}" fill="url(#drumBezel)" fill-rule="evenodd" stroke="{pal["metal_lo"]}" stroke-width="2.2"/>
  <path d="{inner}" fill="none" stroke="{pal["well"]}" stroke-width="3.2"/>
  <path d="{inner}" fill="none" stroke="{pal["metal_hi"]}" stroke-width="1.2" stroke-opacity="0.55"/>
  {"".join(dividers)}
  {"".join(rivets)}
</svg>'''


def _gen_drum_glass(pal: dict[str, Any], w: int, h: int) -> Image.Image:
    """Specular curved glass cover strip with subtle Fresnel sheen and top/bottom cylindrical shadow."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    ny = yy / max(1.0, h - 1)
    nx = xx / max(1.0, w - 1)

    rgb = np.zeros((h, w, 3), dtype=np.float32)
    alpha = np.zeros((h, w), dtype=np.float32)

    # Top & bottom cylindrical curvature shadows
    top_sh = np.clip((0.26 - ny) / 0.26, 0.0, 1.0) ** 1.7 * 0.56
    bot_sh = np.clip((ny - 0.74) / 0.26, 0.0, 1.0) ** 1.7 * 0.62
    cyl = np.maximum(top_sh, bot_sh)

    # Crisp specular horizontal highlight band across upper curve of the cylinder glass
    spec_band = np.exp(-((ny - 0.20) / 0.065) ** 2) * 0.42
    # Diagonal soft glass reflection streak
    diag = np.exp(-(((nx - 0.32) + (ny - 0.5) * 0.35) / 0.10) ** 2) * 0.22 * (1.0 - cyl)
    glint = np.clip(spec_band + diag, 0.0, 0.72)

    hi_col = np.array(_hex_rgb(pal["metal_hi"]), dtype=np.float32) / 255.0
    spec_col = hi_col * 0.35 + np.array([0.65, 0.68, 0.72], dtype=np.float32)

    # Composite specular light over dark cylindrical shadow
    out_a = glint + cyl * (1.0 - glint)
    num = spec_col[None, None, :] * glint[..., None]
    out_rgb = np.where(out_a[..., None] > 1e-5, num / np.maximum(out_a[..., None], 1e-5), 0.0)

    # Soft inset mask so glass sits cleanly inside housing bezel
    mx = np.clip(np.minimum(nx, 1.0 - nx) / 0.03, 0.0, 1.0)
    my = np.clip(np.minimum(ny, 1.0 - ny) / 0.08, 0.0, 1.0)
    alpha = np.clip(out_a * mx * my, 0.0, 0.88)

    merged = np.concatenate([np.clip(out_rgb, 0.0, 1.0), alpha[..., None]], axis=-1)
    return Image.fromarray(np.clip(np.round(merged * 255.0), 0, 255).astype(np.uint8), "RGBA")


# --------------------------------------------------------------------------- 5. SLIDER SVG builders
def _svg_slider_track(pal: dict[str, Any], w: int, h: int) -> str:
    """Recessed grooved detent rail with chamfered metallic endcaps and subtle ticks."""
    pad_x = max(8.0, h * 0.18)
    pad_y = max(4.0, h * 0.18)
    rh = h - pad_y * 2
    rw = w - pad_x * 2
    r = rh * 0.5
    inner_h = rh * 0.44
    inner_y = (h - inner_h) * 0.5

    ticks: list[str] = []
    n_ticks = 9
    for i in range(n_ticks):
        tx = pad_x + r + (rw - 2 * r) * (i / (n_ticks - 1))
        major = (i % 2 == 0)
        th = rh * (0.22 if major else 0.13)
        ticks.append(
            f'<line x1="{tx:.1f}" y1="{pad_y + 2:.1f}" x2="{tx:.1f}" y2="{pad_y + 2 + th:.1f}" '
            f'stroke="{pal["metal_hi"]}" stroke-width="{1.6 if major else 1.0}" stroke-opacity="0.55"/>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">
  <defs>
    <linearGradient id="railBody" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="{pal["metal_lo"]}"/>
      <stop offset="30%" stop-color="{pal["metal"]}"/>
      <stop offset="72%" stop-color="{pal["metal_lo"]}"/>
      <stop offset="100%" stop-color="{pal["metal_hi"]}"/>
    </linearGradient>
    <linearGradient id="grooveGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#040405"/>
      <stop offset="55%" stop-color="{pal["well"]}"/>
      <stop offset="100%" stop-color="{pal["dark"]}"/>
    </linearGradient>
  </defs>
  <rect x="{pad_x:.1f}" y="{pad_y:.1f}" width="{rw:.1f}" height="{rh:.1f}" rx="{r:.1f}" fill="url(#railBody)" stroke="{pal["metal_lo"]}" stroke-width="2"/>
  <rect x="{pad_x + rh * 0.25:.1f}" y="{inner_y:.1f}" width="{rw - rh * 0.5:.1f}" height="{inner_h:.1f}" rx="{inner_h * 0.5:.1f}" fill="url(#grooveGrad)" stroke="{pal["metal_hi"]}" stroke-width="1" stroke-opacity="0.40"/>
  {"".join(ticks)}
</svg>'''


def _svg_slider_knob(pal: dict[str, Any], n: int = 256) -> str:
    """Physical knurled/beveled metallic knob with radial grip notches and luminous center pip."""
    cx = cy = n * 0.5
    r_outer = n * 0.44
    r_grip = n * 0.40
    r_cap = n * 0.31
    r_pip = n * 0.085

    knurls: list[str] = []
    count = 24
    for i in range(count):
        rad = math.radians(i * (360.0 / count))
        x1, y1 = cx + r_grip * math.cos(rad), cy + r_grip * math.sin(rad)
        x2, y2 = cx + r_outer * math.cos(rad), cy + r_outer * math.sin(rad)
        col = pal["metal_hi"] if (i % 2 == 0) else pal["metal_lo"]
        knurls.append(
            f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
            f'stroke="{col}" stroke-width="{n * 0.018:.2f}" stroke-linecap="round"/>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n}" height="{n}">
  <defs>
    <linearGradient id="knobRim" x1="15%" y1="10%" x2="85%" y2="90%">
      <stop offset="0%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="45%" stop-color="{pal["metal"]}"/>
      <stop offset="100%" stop-color="{pal["metal_lo"]}"/>
    </linearGradient>
    <radialGradient id="knobCap" cx="38%" cy="34%" r="65%">
      <stop offset="0%" stop-color="{pal["metal_hi"]}"/>
      <stop offset="52%" stop-color="{pal["metal"]}"/>
      <stop offset="100%" stop-color="{pal["metal_lo"]}"/>
    </radialGradient>
    <radialGradient id="pipGlow" cx="42%" cy="38%" r="62%">
      <stop offset="0%" stop-color="#ffffff"/>
      <stop offset="45%" stop-color="{pal["accent2"]}"/>
      <stop offset="100%" stop-color="{pal["accent"]}"/>
    </radialGradient>
  </defs>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_outer:.2f}" fill="url(#knobRim)" stroke="{pal["metal_lo"]}" stroke-width="{n * 0.016:.2f}"/>
  {"".join(knurls)}
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_grip:.2f}" fill="{pal["metal_lo"]}" fill-opacity="0.72"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_cap:.2f}" fill="url(#knobCap)" stroke="{pal["metal_hi"]}" stroke-width="{n * 0.010:.2f}" stroke-opacity="0.82"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_cap * 0.72:.2f}" fill="none" stroke="{pal["metal_lo"]}" stroke-width="{n * 0.007:.2f}" stroke-opacity="0.55"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_pip * 1.35:.2f}" fill="{pal["well"]}"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_pip:.2f}" fill="url(#pipGlow)"/>
</svg>'''


# --------------------------------------------------------------------------- 6. INSPECT3D pedestal builder
def _gen_stage_pedestal(pal: dict[str, Any], n: int = 512) -> Image.Image:
    """Atmospheric dark studio spotlight pedestal with soft elliptical floor reflection/contact shadow
    and clean subtle corner reticle ticks — zero loud wallpaper."""
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
    u = xx / max(1.0, n - 1)
    v = yy / max(1.0, n - 1)

    accent = np.array(_hex_rgb(pal["accent"]), dtype=np.float32) / 255.0
    metal = np.array(_hex_rgb(pal["metal"]), dtype=np.float32) / 255.0
    hi = np.array(_hex_rgb(pal["metal_hi"]), dtype=np.float32) / 255.0

    # 1. Soft overhead studio spotlight cone (very subtle atmospheric glow fading softly to transparent edges)
    dx = u - 0.5
    cone_w = 0.14 + 0.30 * v
    cone = np.exp(-((dx / np.maximum(cone_w, 0.05)) ** 2)) * np.clip(1.0 - np.abs(v - 0.44) / 0.50, 0.0, 1.0) ** 1.4
    cone_a = cone * 0.20

    # 2. Elliptical pedestal floor disc + soft floor reflection & contact shadow near lower third (v ~ 0.76)
    py = 0.77
    rx, ry = 0.34, 0.088
    er = np.hypot((u - 0.5) / rx, (v - py) / ry)

    # Soft outer floor contact shadow around/under pedestal
    contact_shadow = np.exp(-((er / 1.18) ** 2.4)) * 0.55
    # Pedestal top surface disc
    disc_mask = np.clip((1.0 - er) / 0.04, 0.0, 1.0)
    # Specular radial reflection across the brushed pedestal disc
    disc_reflect = np.exp(-(((u - 0.5) / 0.18) ** 2 + ((v - py) / 0.042) ** 2)) * 0.42
    # Crisp metallic beveled rim ellipse around pedestal perimeter
    rim_outer = np.exp(-(((er - 0.96) / 0.045) ** 2)) * 0.85
    rim_inner = np.exp(-(((er - 0.72) / 0.025) ** 2)) * 0.40

    rgb = np.zeros((n, n, 3), dtype=np.float32)
    alpha = np.zeros((n, n), dtype=np.float32)

    def _over(src_rgb: np.ndarray, src_a: np.ndarray):
        nonlocal rgb, alpha
        sa = np.clip(src_a, 0.0, 1.0)
        out_a = sa + alpha * (1.0 - sa)
        num = src_rgb * sa[..., None] + rgb * (alpha * (1.0 - sa))[..., None]
        rgb = np.where(out_a[..., None] > 1e-5, num / np.maximum(out_a[..., None], 1e-5), 0.0)
        alpha = np.clip(out_a, 0.0, 1.0)

    # Layer 1: subtle studio spotlight haze
    spot_col = hi * 0.55 + accent * 0.45
    _over(np.broadcast_to(spot_col, (n, n, 3)), cone_a)

    # Layer 2: dark soft contact shadow beneath pedestal
    _over(np.zeros((n, n, 3), dtype=np.float32), contact_shadow)

    # Layer 3: sculpted dark studio turntable disc with elliptical highlight reflection
    disc_base = np.array(_hex_rgb(pal["dark"]), dtype=np.float32) / 255.0
    disc_rgb = disc_base[None, None, :] * 1.25 + (metal * 0.35 + accent * 0.25)[None, None, :] * disc_reflect[..., None]
    _over(disc_rgb, disc_mask * 0.82)

    # Layer 4: outer & inner metallic turntable bevel rings
    rim_col = hi * 0.65 + metal * 0.35
    _over(np.broadcast_to(rim_col, (n, n, 3)), rim_outer)
    _over(np.broadcast_to(accent, (n, n, 3)), rim_inner)

    img = Image.fromarray(
        np.clip(np.round(np.concatenate([np.clip(rgb, 0.0, 1.0), alpha[..., None]], axis=-1) * 255.0), 0, 255).astype(np.uint8),
        "RGBA",
    )

    # Layer 5: clean delicate corner reticle ticks (architectural framing, zero boxes!)
    d = ImageDraw.Draw(img)
    pad = max(12, int(n * 0.045))
    tick = max(14, int(n * 0.055))
    lw = max(1, int(round(n * 0.004)))
    tcol = _hex_rgb(pal["metal_hi"]) + (145,)
    acol = _hex_rgb(pal["accent"]) + (185,)
    for (x0, y0, sx, sy) in (
        (pad, pad, 1, 1),
        (n - 1 - pad, pad, -1, 1),
        (pad, n - 1 - pad, 1, -1),
        (n - 1 - pad, n - 1 - pad, -1, -1),
    ):
        d.line([(x0, y0), (x0 + sx * tick, y0)], fill=tcol, width=lw)
        d.line([(x0, y0), (x0, y0 + sy * tick)], fill=tcol, width=lw)
        d.ellipse([x0 - lw, y0 - lw, x0 + lw, y0 + lw], fill=acol)
    return img


# --------------------------------------------------------------------------- Optional Cycles Lookdev Engine
def _try_cycles_render(
    piece: str,
    archetype: str,
    pal: dict[str, Any],
    out_size: tuple[int, int],
) -> Image.Image | None:
    """Optionally render true 3D beveled metallic geometry via Blender Cycles + kit/ui/lookdev.py."""
    exe = find_blender()
    if not exe:
        return None
    w, h = out_size
    preset_name = pal.get("lookdev", "aged_brass")
    accent_rgb = [c / 255.0 for c in _hex_rgb(pal["accent"])]
    script = f'''
import math, os, sys
import bpy
sys.path.insert(0, {HERE!r})
import lookdev

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 24
scene.cycles.use_denoising = True
scene.render.film_transparent = True
scene.render.resolution_x = {w}
scene.render.resolution_y = {h}
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"

# Clean studio orthographic camera
cam_data = bpy.data.cameras.new("Cam")
cam_data.type = "ORTHO"
cam_data.ortho_scale = 2.2
cam = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam)
cam.location = (0.0, 0.0, 4.0)
cam.rotation_euler = (0.0, 0.0, 0.0)
scene.camera = cam

# Three-point studio rig
for name, loc, energy, size in (
    ("Key", (-2.2, 2.0, 3.2), 180.0, 2.0),
    ("Fill", (2.4, -1.6, 2.6), 65.0, 2.8),
    ("Rim", (0.0, 2.8, 1.5), 110.0, 1.6),
):
    ld = bpy.data.lights.new(name, "AREA")
    ld.energy = energy
    ld.size = size
    lo = bpy.data.objects.new(name, ld)
    scene.collection.objects.link(lo)
    lo.location = loc
    direction = (-loc[0], -loc[1], -loc[2])
    from mathutils import Vector
    lo.rotation_euler = Vector(direction).to_track_quat("-Z", "Y").to_euler()

mat = lookdev.build_wear_material("Mat", {preset_name!r})
piece = {piece!r}

if piece == "radial_ring":
    bpy.ops.mesh.primitive_torus_add(major_radius=0.86, minor_radius=0.075, major_segments=64, minor_segments=24)
    obj = bpy.context.active_object
    obj.scale = (1.0, 1.0, 0.45)
    obj.data.materials.append(mat)
    bpy.ops.mesh.primitive_torus_add(major_radius=0.47, minor_radius=0.042, major_segments=64, minor_segments=20)
    obj2 = bpy.context.active_object
    obj2.scale = (1.0, 1.0, 0.45)
    obj2.data.materials.append(mat)
elif piece in ("radial_hub", "slider_knob") or piece.startswith("node_"):
    bpy.ops.mesh.primitive_torus_add(major_radius=0.72, minor_radius=0.12, major_segments=64, minor_segments=24)
    ring = bpy.context.active_object
    ring.scale = (1.0, 1.0, 0.5)
    ring.data.materials.append(mat)
    bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=0.62, depth=0.08, location=(0, 0, -0.02))
    well = bpy.context.active_object
    wmat = lookdev.build_wear_material("Well", "enamel_obsidian")
    well.data.materials.append(wmat)
elif piece in ("card_frame", "drum_housing"):
    aspect = float({w}) / max(1.0, float({h}))
    sx, sy = (1.0, 1.0 / aspect) if aspect >= 1.0 else (aspect, 1.0)
    cam_data.ortho_scale = max(sx, sy) * 2.15
    thick = 0.085
    for loc, sc in (
        ((0, sy - thick * 0.5, 0), (sx, thick * 0.5, 0.06)),
        ((0, -sy + thick * 0.5, 0), (sx, thick * 0.5, 0.06)),
        ((-sx + thick * 0.5, 0, 0), (thick * 0.5, sy, 0.06)),
        ((sx - thick * 0.5, 0, 0), (thick * 0.5, sy, 0.06)),
    ):
        bpy.ops.mesh.primitive_cube_add(size=2.0, location=loc)
        bar = bpy.context.active_object
        bar.scale = sc
        bpy.ops.object.transform_apply(scale=True)
        bev = bar.modifiers.new("Bevel", "BEVEL")
        bev.width = 0.018
        bev.segments = 3
        bar.data.materials.append(mat)
else:
    sys.exit(3)

scene.render.filepath = sys.argv[-1]
bpy.ops.render.render(write_still=True)
print("CYCLES_ARCHETYPE_DONE")
'''
    try:
        with tempfile.TemporaryDirectory(prefix="parallax_arch_cycles_") as tmp:
            sc_path = os.path.join(tmp, "render_piece.py")
            out_png = os.path.join(tmp, f"{piece}.png")
            with open(sc_path, "w", encoding="utf-8") as fh:
                fh.write(script)
            proc = subprocess.run(
                [exe, "-b", "--factory-startup", "--python-exit-code", "2", "-P", sc_path, "--", out_png],
                capture_output=True,
                text=True,
                timeout=90,
            )
            if proc.returncode == 0 and os.path.isfile(out_png) and "CYCLES_ARCHETYPE_DONE" in proc.stdout:
                with Image.open(out_png) as im:
                    return im.convert("RGBA")
    except Exception:
        return None
    return None


# --------------------------------------------------------------------------- Material & optical post-pass
def _finish_piece(
    img: Image.Image,
    piece: str,
    pal: dict[str, Any],
    seed: int,
) -> Image.Image:
    """Apply physically grounded surface finish (surface.py) and optical bloom (comp.py)."""
    surf_mat = str(pal.get("surface", "brass"))
    surf_str = float(pal.get("surface_strength", 0.54))
    light_ang = float(pal.get("light_angle", -45.0))

    # Material-tactile surface synthesis on structural hardware pieces (skip clean optical vignettes/glass)
    if piece not in ("card_vignette", "drum_glass", "stage_pedestal", "radial_wedge"):
        img = S.apply_surface(
            img,
            material=surf_mat,
            light_angle=light_ang,
            strength=surf_str,
            seed=seed,
            deckle=False,  # preserve clean geometric silhouettes for UI hardware sockets/rings/frames
        )

    # Optical HDR bloom on luminous pieces
    if piece in ("radial_wedge", "node_unlocked", "node_maxed"):
        bloom_strength = 0.42 if piece == "node_maxed" else 0.28
        img = C.apply_optical_bloom(img, strength=bloom_strength, radius=10.0, threshold=0.62)
    elif piece == "node_available":
        img = C.apply_optical_bloom(img, strength=0.18, radius=8.0, threshold=0.68)

    return img


# --------------------------------------------------------------------------- Core generator API
def _collect_archetype_specs(
    archetype: str,
    pal: dict[str, Any],
    size: int,
) -> tuple[list[tuple[str, str, tuple[int, int]]], dict[str, Image.Image]]:
    """Collect (svg_items, direct_imgs) for one archetype so multi-archetype runs share ONE browser batch."""
    svg_items: list[tuple[str, str, tuple[int, int]]] = []
    direct_imgs: dict[str, Image.Image] = {}

    if archetype == "radial":
        svg_items.append(("radial_ring", _svg_radial_ring(pal, size), (size, size)))
        svg_items.append(("radial_wedge", _svg_radial_wedge(pal, size), (size, size)))
        hub_sz = max(128, size // 2)
        svg_items.append(("radial_hub", _svg_radial_hub(pal, hub_sz), (hub_sz, hub_sz)))
    elif archetype == "skilltree":
        node_sz = max(128, size // 2)
        for st in ("locked", "available", "unlocked", "maxed"):
            svg_items.append((f"node_{st}", _svg_skill_node(pal, st, node_sz), (node_sz, node_sz)))
    elif archetype == "card":
        cw = max(128, int(round(size * 0.72)))
        ch = size
        svg_items.append(("card_frame", _svg_card_frame(pal, cw, ch), (cw, ch)))
        direct_imgs["card_vignette"] = _gen_card_vignette(pal, cw, ch)
    elif archetype == "drum":
        dw = size
        dh = max(96, int(round(size * 0.36)))
        svg_items.append(("drum_housing", _svg_drum_housing(pal, dw, dh, cols=4), (dw, dh)))
        direct_imgs["drum_glass"] = _gen_drum_glass(pal, dw, dh)
    elif archetype == "slider":
        tw = size
        th = max(48, int(round(size * 0.14)))
        kw = max(96, size // 2)
        svg_items.append(("slider_track", _svg_slider_track(pal, tw, th), (tw, th)))
        svg_items.append(("slider_knob", _svg_slider_knob(pal, kw), (kw, kw)))
    elif archetype == "inspect3d":
        direct_imgs["stage_pedestal"] = _gen_stage_pedestal(pal, size)
    else:
        raise ValueError(f"Unknown archetype: {archetype}")

    return svg_items, direct_imgs


def generate_archetype_art(
    identity: str,
    archetype: str = "all",
    style: str = "brass",
    engine: str = "surface",
    size: int = 512,
    art_dir: str = "assets/ui/art",
    backend: str = "auto",
    seed: int = 7,
    palette: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate authored art-kit PNGs and `<piece>.archetype.json` provenance sidecars.

    Returns a structured manifest dict with generated file paths, piece names, and sidecars.
    """
    if "/" in identity:
        ident, prefix = identity.split("/", 1)
        prefix = prefix.strip("/") + "_" if prefix.strip("/") else ""
    else:
        ident, prefix = identity.strip(), ""
    if not ident:
        raise ValueError("identity must be a non-empty string")
    if style not in STYLES:
        raise ValueError(f"style must be one of {STYLES}, got {style!r}")
    if engine not in ENGINES:
        raise ValueError(f"engine must be one of {ENGINES}, got {engine!r}")
    if archetype != "all" and archetype not in ARCHETYPES:
        raise ValueError(f"archetype must be 'all' or one of {ARCHETYPES}, got {archetype!r}")
    size = max(64, min(2048, int(size)))

    pal = _merge_palette(style, palette)
    targets = list(ARCHETYPES) if archetype == "all" else [archetype]
    out_dir = os.path.join(art_dir, ident) if os.path.isabs(art_dir) else os.path.join(ROOT, art_dir, ident)
    os.makedirs(out_dir, exist_ok=True)

    # Collect all SVG & procedural pieces across all requested archetypes so Chromium launches ONCE!
    rendered_by_arch: dict[str, dict[str, Image.Image]] = {a: {} for a in targets}
    engine_by_arch: dict[str, str] = {a: "surface" for a in targets}
    batched_svg: list[tuple[str, str, str, tuple[int, int]]] = []

    for arch in targets:
        svg_items, direct_imgs = _collect_archetype_specs(arch, pal, size)
        rendered_by_arch[arch].update(direct_imgs)
        for pname, svg_txt, dims in svg_items:
            if engine == "cycles" and (
                pname in ("radial_ring", "radial_hub", "card_frame", "drum_housing", "slider_knob")
                or pname.startswith("node_")
            ):
                cyc = _try_cycles_render(pname, arch, pal, dims)
                if cyc is not None:
                    rendered_by_arch[arch][pname] = cyc
                    engine_by_arch[arch] = "cycles"
                    continue
            batched_svg.append((arch, pname, svg_txt, dims))

    svg_backend = "python"
    if batched_svg:
        outs = SR.render_svg_batch(
            [(svg_txt, dims) for _, _, svg_txt, dims in batched_svg],
            scale=1.0,
            backend=backend,
        )
        for (arch, pname, _, _), (im, meta) in zip(batched_svg, outs):
            rendered_by_arch[arch][pname] = im
            svg_backend = meta.get("backend", svg_backend)

    outputs: list[str] = []
    sidecars: list[str] = []
    kits: dict[str, dict[str, Any]] = {}
    all_pieces: list[str] = []
    engines_used: set[str] = set()

    for arch_idx, arch in enumerate(targets):
        eng_used = engine_by_arch[arch]
        engines_used.add(eng_used)
        kit_piece_names = [f"{prefix}{p}" for p in ARCHETYPE_PIECES[arch]]
        kit_files: dict[str, str] = {}

        for idx, base_piece in enumerate(ARCHETYPE_PIECES[arch]):
            full_piece = f"{prefix}{base_piece}"
            im = _finish_piece(
                rendered_by_arch[arch][base_piece],
                base_piece,
                pal,
                seed=seed + arch_idx * 101 + idx * 17,
            )
            png_path = os.path.join(out_dir, f"{full_piece}.png")
            im.save(png_path)
            outputs.append(png_path)
            all_pieces.append(full_piece)
            kit_files[base_piece] = png_path

            sidecar = {
                "schema": 1,
                "route": "archetype_art",
                "kind": "archetype_art",
                "identity": ident,
                "archetype": arch,
                "style": style,
                "engine": eng_used,
                "engine_requested": engine,
                "svg_backend": svg_backend,
                "piece": full_piece,
                "role": base_piece,
                "size": [im.width, im.height],
                "pieces": kit_piece_names,
                "art_ref": f"art:{ident}/{full_piece}",
            }
            sc_path = os.path.join(out_dir, f"{full_piece}.archetype.json")
            with open(sc_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(sidecar, fh, indent=1)
            sidecars.append(sc_path)

        kits[arch] = {
            "archetype": arch,
            "style": style,
            "engine": eng_used,
            "pieces": kit_piece_names,
            "files": kit_files,
        }

    return {
        "identity": ident,
        "archetypes": targets,
        "style": style,
        "engine": next(iter(engines_used)) if len(engines_used) == 1 else sorted(engines_used),
        "svg_backend": svg_backend,
        "out_dir": out_dir,
        "pieces": all_pieces,
        "outputs": outputs,
        "sidecars": sidecars,
        "kits": kits,
    }


# --------------------------------------------------------------------------- CLI
def _emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate authored material-authentic art kits for the 6 UI archetypes")
    ap.add_argument("identity", help="identity name (or <identity>/<prefix>)")
    ap.add_argument(
        "--archetype",
        choices=(*ARCHETYPES, "all"),
        default="all",
        help="archetype kit to generate (default: all)",
    )
    ap.add_argument("--style", choices=STYLES, default="brass", help="material aesthetic preset")
    ap.add_argument("--engine", choices=ENGINES, default="surface", help="surface (SVG+material) or cycles (Blender 3D)")
    ap.add_argument("--size", type=int, default=512, help="base pixel resolution (default: 512)")
    ap.add_argument("--backend", choices=("auto", "chromium", "python"), default="auto", help="SVG rasterizer backend")
    ap.add_argument("--seed", type=int, default=7, help="deterministic material noise seed")
    ap.add_argument("--art", default="assets/ui/art", help="root art output directory")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    t0 = time.time()
    try:
        res = generate_archetype_art(
            identity=a.identity,
            archetype=a.archetype,
            style=a.style,
            engine=a.engine,
            size=a.size,
            art_dir=a.art,
            backend=a.backend,
            seed=a.seed,
        )
    except Exception as exc:  # noqa: BLE001
        return _emit("fail", f"archetype-art failed: {exc}", "check --archetype, --style, and identity arguments")

    elapsed = round(time.time() - t0, 2)
    return _emit(
        "pass",
        f"archetype-art {res['identity']}: generated {len(res['pieces'])} piece(s) for "
        f"{', '.join(res['archetypes'])} ({a.style}, {res['engine']}, {elapsed}s)",
        f"wire art:{res['identity']}/<piece> into your screen's archetype slots (ringArt, nodeArt, frameArt, housingArt, trackArt, pedestalArt)",
        identity=res["identity"],
        archetypes=res["archetypes"],
        style=res["style"],
        engine=res["engine"],
        pieces=res["pieces"],
        outputs=res["outputs"],
        sidecars=res["sidecars"],
    )


if __name__ == "__main__":
    raise SystemExit(main())
