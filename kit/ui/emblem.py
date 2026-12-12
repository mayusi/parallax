"""emblem.py — Parallax UI v11 AAA Heraldry, Rank-Badge, Faction Crest & Wax-Seal Lab.

Three clean rendering engines (``--engine auto|hybrid|cycles|svg``):
  - ``hybrid`` (AAA Painted Master + Cohesive Qwen Tier Evolution): generates a clean
    internal silhouette/depth blueprint mask, paints an AAA sculpted crest via ``paint.py``
    (``FLUX.2 Klein 4B`` or ``SDXL + ControlNet-Depth``), cuts out cleanly with ``BiRefNet``,
    upscales via ``Real-ESRGAN x4plus``, evolves multi-tier ladders cohesively via
    structure-locked ``Qwen-Image-Edit-2511`` (``kit/gen/qwen_edit.py``), and finishes with
    ``typecraft.py`` curved metallic ribbon lettering + ``comp.py`` optical bloom & rim catchlight.
  - ``cycles`` (Sculpted 3D Relief): invokes headless Blender Cycles (``emblem_blender.py``)
    to sculpt true multi-layer 3D beveled shields, fullered swords, faceted octahedral gems in
    metallic prongs, curved 3D laurels & swept feathered wings shaded with ``lookdev.py``,
    finished with ``typecraft.py`` ribbon lettering + ``comp.py`` optical bloom.
  - ``svg`` (Fast Blueprint / CI Legacy Fallback): legacy cubic-Bezier SVG + ``surface.py``
    path kept 100% backwards compatible when ``--engine svg`` or legacy ``--backend`` flags
    are explicitly passed; recorded as ``"engine": "svg"`` in ``<piece>.emblem.json``.

CLI:
    python kit/ui/emblem.py <identity>/<piece>
        [--engine auto|hybrid|cycles|svg]
        [--recipe <emblem.json>]
        [--backing shield|rosette|octagon|wax_seal|wreath|wings]
        [--border riveted|filigree|rope|bevel]
        [--charge <svg_or_png_or_star|sword|crown|skull|rose|compass>]
        [--ribbon "<text>"]
        [--stars 0..5]
        [--color #hex]
        [--accent #hex]
        [--tiers bronze,silver,gold,crimson,mythic]
        [--size 512]
        [--samples 48]
        [--dry-run]
        [--backend auto|chromium|python]
        [--art assets/ui/art]
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
ROOT = os.path.dirname(KIT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if KIT not in sys.path:
    sys.path.insert(0, KIT)

import comp as COMP  # noqa: E402
import paint as PAINT  # noqa: E402
import surface as S  # noqa: E402
import svg_render as SR  # noqa: E402
import typecraft as TC  # noqa: E402
from blender_path import find_blender  # noqa: E402

BACKINGS = ("shield", "rosette", "octagon", "wax_seal", "wreath", "wings")
BORDERS = ("riveted", "filigree", "rope", "bevel")
CHARGES = ("star", "sword", "crown", "skull", "rose", "compass")
KNOWN_TIERS = ("bronze", "silver", "gold", "platinum", "crimson", "mythic")
ENGINES = ("auto", "hybrid", "cycles", "svg")
MASTER_PAINTERS = ("auto", "flux", "sdxl", "qwen")

# Escalating tier definitions — each tier advances material richness, jewel count,
# outer flourishes (laurel sprigs, swept wings, astral rays), specular intensity, and sheen.
TIER_PRESETS: dict[str, dict[str, Any]] = {
    "bronze": {
        "rank": 1,
        "label": "BRONZE",
        "metal": "#b07240",
        "metal_hi": "#e4b27c",
        "metal_lo": "#4a2a14",
        "enamel": "#2d1a10",
        "enamel_hi": "#54301d",
        "accent": "#d99b52",
        "gem": "#d4843a",
        "surface": "brass",
        "surface_strength": 0.62,
        "typecraft_material": "engraved_metal",
        "gems": 0,
        "laurel": False,
        "wings": False,
        "aura": False,
        "holofoil": 0.0,
        "specular_boost": 0.0,
        "crown_finial": False,
        "star_bonus": 0,
    },
    "silver": {
        "rank": 2,
        "label": "SILVER",
        "metal": "#bcc8d6",
        "metal_hi": "#f2f7fc",
        "metal_lo": "#465264",
        "enamel": "#182840",
        "enamel_hi": "#2d4c78",
        "accent": "#8cc2ff",
        "gem": "#52b6ff",
        "surface": "steel",
        "surface_strength": 0.58,
        "typecraft_material": "engraved_metal",
        "gems": 2,
        "laurel": False,
        "wings": False,
        "aura": False,
        "holofoil": 0.0,
        "specular_boost": 0.10,
        "crown_finial": False,
        "star_bonus": 0,
    },
    "gold": {
        "rank": 3,
        "label": "GOLD",
        "metal": "#d9a738",
        "metal_hi": "#fff0a8",
        "metal_lo": "#5e3d0c",
        "enamel": "#5c131e",
        "enamel_hi": "#962234",
        "accent": "#ffdf78",
        "gem": "#e62e45",
        "surface": "brass",
        "surface_strength": 0.56,
        "typecraft_material": "cathedral_foil",
        "gems": 4,
        "laurel": True,
        "wings": False,
        "aura": False,
        "holofoil": 0.08,
        "specular_boost": 0.18,
        "crown_finial": False,
        "star_bonus": 1,
    },
    "platinum": {
        "rank": 4,
        "label": "PLATINUM",
        "metal": "#d4e3f4",
        "metal_hi": "#ffffff",
        "metal_lo": "#4b627d",
        "enamel": "#122147",
        "enamel_hi": "#24478f",
        "accent": "#8ef0ff",
        "gem": "#3be8ff",
        "surface": "steel",
        "surface_strength": 0.52,
        "typecraft_material": "cathedral_foil",
        "gems": 6,
        "laurel": True,
        "wings": True,
        "aura": False,
        "holofoil": 0.18,
        "specular_boost": 0.24,
        "crown_finial": True,
        "star_bonus": 1,
    },
    "crimson": {
        "rank": 4,
        "label": "CRIMSON",
        "metal": "#cf2c3e",
        "metal_hi": "#ff8f7a",
        "metal_lo": "#4a0812",
        "enamel": "#1a070c",
        "enamel_hi": "#4d0f1d",
        "accent": "#f0c259",
        "gem": "#ff304f",
        "surface": "lacquer",
        "surface_strength": 0.58,
        "typecraft_material": "cathedral_foil",
        "gems": 6,
        "laurel": True,
        "wings": True,
        "aura": True,
        "holofoil": 0.16,
        "specular_boost": 0.26,
        "crown_finial": True,
        "star_bonus": 1,
    },
    "mythic": {
        "rank": 5,
        "label": "MYTHIC",
        "metal": "#e6b84c",
        "metal_hi": "#fff6cc",
        "metal_lo": "#4a246b",
        "enamel": "#140b2e",
        "enamel_hi": "#3c1d7a",
        "accent": "#6cf0ff",
        "gem": "#c45cff",
        "surface": "metal",
        "surface_strength": 0.50,
        "typecraft_material": "cathedral_foil",
        "gems": 8,
        "laurel": True,
        "wings": True,
        "aura": True,
        "holofoil": 0.42,
        "specular_boost": 0.36,
        "crown_finial": True,
        "star_bonus": 2,
    },
}


# --------------------------------------------------------------------------- color utilities
def _hex_rgb(val: Any, default: tuple[int, int, int] = (200, 165, 90)) -> tuple[int, int, int]:
    return SR._hex_rgb(val, default=default)


def _rgb_hex(rgb: tuple[int, int, int]) -> str:
    return SR._rgb_hex(rgb)


def _lighten(rgb: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return SR._lighten(rgb, k)


def _darken(rgb: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return SR._darken(rgb, k)


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return SR._mix(a, b, t)


def _emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def _resolve_palette(
    color_hex: str | None,
    accent_hex: str | None,
    backing: str,
    tier: str | None,
) -> dict[str, Any]:
    """Build cohesive metallic, enamel, gem, and surface parameters for a badge or tier."""
    if tier:
        tkey = tier.strip().lower()
        preset = TIER_PRESETS.get(tkey)
        if preset is None:
            # Deterministic custom tier fallback
            base = _hex_rgb(color_hex or "#c8a252")
            acc = _hex_rgb(accent_hex or "#e8d28c")
            preset = {
                "rank": 3,
                "label": tkey.upper(),
                "metal": _rgb_hex(base),
                "metal_hi": _rgb_hex(_lighten(base, 0.55)),
                "metal_lo": _rgb_hex(_darken(base, 0.58)),
                "enamel": _rgb_hex(_darken(acc, 0.65)),
                "enamel_hi": _rgb_hex(_darken(acc, 0.35)),
                "accent": _rgb_hex(acc),
                "gem": _rgb_hex(_lighten(acc, 0.2)),
                "surface": "metal",
                "surface_strength": 0.55,
                "typecraft_material": "engraved_metal",
                "gems": 2,
                "laurel": False,
                "wings": False,
                "aura": False,
                "holofoil": 0.0,
                "specular_boost": 0.1,
                "crown_finial": False,
                "star_bonus": 0,
            }
        pal = dict(preset)
        if backing == "wax_seal":
            # Wax seals keep rich translucent wax base while still shifting per tier
            wax_tint = {
                "bronze": "#8c3522",
                "silver": "#6e2a38",
                "gold": "#a8242c",
                "platinum": "#4f2a6e",
                "crimson": "#b81428",
                "mythic": "#5c188a",
            }.get(tkey, pal["metal"])
            wb = _hex_rgb(wax_tint)
            pal["enamel"] = _rgb_hex(_darken(wb, 0.25))
            pal["enamel_hi"] = _rgb_hex(_lighten(wb, 0.22))
            pal["surface"] = "lacquer"
        return pal

    # Non-tiered single emblem using caller --color / --accent
    is_wax = backing == "wax_seal"
    default_col = "#9e232b" if is_wax else "#c9a04c"
    default_acc = "#e6c36e" if is_wax else "#7b1d28"
    base = _hex_rgb(color_hex or default_col)
    acc = _hex_rgb(accent_hex or default_acc)
    if is_wax:
        metal = _mix(base, (220, 175, 110), 0.15)
        enamel = _darken(base, 0.22)
        enamel_hi = _lighten(base, 0.24)
        surf = "lacquer"
        tc_mat = "engraved_metal"
    else:
        metal = base
        enamel = _darken(acc, 0.35)
        enamel_hi = _lighten(acc, 0.12)
        # Pick metal vs brass vs steel based on warmth
        surf = "brass" if (base[0] >= base[2] + 22) else ("steel" if abs(base[0] - base[2]) < 24 else "metal")
        tc_mat = "cathedral_foil" if base[0] > 180 and base[1] > 130 else "engraved_metal"

    return {
        "rank": 2,
        "label": "",
        "metal": _rgb_hex(metal),
        "metal_hi": _rgb_hex(_lighten(metal, 0.56)),
        "metal_lo": _rgb_hex(_darken(metal, 0.58)),
        "enamel": _rgb_hex(enamel),
        "enamel_hi": _rgb_hex(enamel_hi),
        "accent": _rgb_hex(acc),
        "gem": _rgb_hex(_lighten(acc, 0.22)),
        "surface": surf,
        "surface_strength": 0.60,
        "typecraft_material": tc_mat,
        "gems": 0,
        "laurel": False,
        "wings": False,
        "aura": False,
        "holofoil": 0.0,
        "specular_boost": 0.08,
        "crown_finial": False,
        "star_bonus": 0,
    }


# --------------------------------------------------------------------------- SVG geometry primitives (512x512 canvas)
def _grad_xy(light_angle: float) -> tuple[str, str, str, str]:
    rad = math.radians(light_angle - 90.0)
    lx, ly = math.cos(rad), math.sin(rad)
    return (f"{50 + lx * 50:.1f}%", f"{50 + ly * 50:.1f}%", f"{50 - lx * 50:.1f}%", f"{50 - ly * 50:.1f}%")


def _svg_defs(pal: dict[str, Any], light_angle: float) -> str:
    x1, y1, x2, y2 = _grad_xy(light_angle)
    m = _hex_rgb(pal["metal"])
    m_hi = _hex_rgb(pal["metal_hi"])
    m_lo = _hex_rgb(pal["metal_lo"])
    m_mid = _mix(m, m_hi, 0.35)
    m_shd = _mix(m, m_lo, 0.55)
    en = _hex_rgb(pal["enamel"])
    en_hi = _hex_rgb(pal["enamel_hi"])
    en_lo = _darken(en, 0.55)
    acc = _hex_rgb(pal["accent"])
    gem = _hex_rgb(pal["gem"])
    gem_hi = _lighten(gem, 0.68)
    gem_lo = _darken(gem, 0.62)

    return (
        "<defs>"
        # Rich 5-stop metallic bevel gradient
        f'<linearGradient id="metalGrad" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">'
        f'<stop offset="0%" stop-color="{_rgb_hex(m_hi)}"/>'
        f'<stop offset="24%" stop-color="{_rgb_hex(m_mid)}"/>'
        f'<stop offset="52%" stop-color="{_rgb_hex(m)}"/>'
        f'<stop offset="78%" stop-color="{_rgb_hex(m_shd)}"/>'
        f'<stop offset="100%" stop-color="{_rgb_hex(m_lo)}"/>'
        "</linearGradient>"
        # Counter-angled inner bevel gradient for recessed steps
        f'<linearGradient id="metalInv" x1="{x2}" y1="{y2}" x2="{x1}" y2="{y1}">'
        f'<stop offset="0%" stop-color="{_rgb_hex(m_hi)}"/>'
        f'<stop offset="45%" stop-color="{_rgb_hex(m)}"/>'
        f'<stop offset="100%" stop-color="{_rgb_hex(m_lo)}"/>'
        "</linearGradient>"
        # High-contrast bright gold/accent gradient for charges & filigree
        f'<linearGradient id="chargeGrad" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">'
        f'<stop offset="0%" stop-color="{_rgb_hex(_lighten(m_hi, 0.25))}"/>'
        f'<stop offset="42%" stop-color="{_rgb_hex(_mix(m_hi, acc, 0.35))}"/>'
        f'<stop offset="76%" stop-color="{_rgb_hex(m)}"/>'
        f'<stop offset="100%" stop-color="{_rgb_hex(m_lo)}"/>'
        "</linearGradient>"
        # Deep jewel enamel well radial gradient
        '<radialGradient id="enamelWell" cx="42%" cy="34%" r="68%">'
        f'<stop offset="0%" stop-color="{_rgb_hex(en_hi)}"/>'
        f'<stop offset="55%" stop-color="{_rgb_hex(en)}"/>'
        f'<stop offset="100%" stop-color="{_rgb_hex(en_lo)}"/>'
        "</radialGradient>"
        # Wax subsurface warm radial gradient
        '<radialGradient id="waxBody" cx="38%" cy="32%" r="68%">'
        f'<stop offset="0%" stop-color="{_rgb_hex(_lighten(en_hi, 0.16))}"/>'
        f'<stop offset="58%" stop-color="{_rgb_hex(en_hi)}"/>'
        f'<stop offset="88%" stop-color="{_rgb_hex(en)}"/>'
        f'<stop offset="100%" stop-color="{_rgb_hex(en_lo)}"/>'
        "</radialGradient>"
        # Faceted cabochon gem gradient
        '<radialGradient id="gemGrad" cx="34%" cy="30%" r="65%">'
        f'<stop offset="0%" stop-color="#ffffff"/>'
        f'<stop offset="22%" stop-color="{_rgb_hex(gem_hi)}"/>'
        f'<stop offset="62%" stop-color="{_rgb_hex(gem)}"/>'
        f'<stop offset="100%" stop-color="{_rgb_hex(gem_lo)}"/>'
        "</radialGradient>"
        # Ribbon banner fabric/parchment gradient
        '<linearGradient id="ribbonGrad" x1="0%" y1="0%" x2="0%" y2="100%">'
        f'<stop offset="0%" stop-color="{_rgb_hex(_lighten(en_hi, 0.20))}"/>'
        f'<stop offset="45%" stop-color="{_rgb_hex(en)}"/>'
        f'<stop offset="100%" stop-color="{_rgb_hex(en_lo)}"/>'
        "</linearGradient>"
        # Radiant mythic aura radial glow
        '<radialGradient id="auraGrad" cx="50%" cy="50%" r="50%">'
        f'<stop offset="0%" stop-color="{_rgb_hex(_lighten(acc, 0.35))}" stop-opacity="0.82"/>'
        f'<stop offset="52%" stop-color="{_rgb_hex(acc)}" stop-opacity="0.32"/>'
        f'<stop offset="100%" stop-color="{_rgb_hex(acc)}" stop-opacity="0.0"/>'
        "</radialGradient>"
        # Soft drop shadow filter for layered relief
        '<filter id="reliefShadow" x="-15%" y="-15%" width="130%" height="130%">'
        '<feDropShadow dx="0" dy="5" stdDeviation="4.5" flood-color="#050406" flood-opacity="0.62"/>'
        "</filter>"
        '<filter id="innerGlow" x="-10%" y="-10%" width="120%" height="120%">'
        '<feDropShadow dx="0" dy="2" stdDeviation="2.2" flood-color="#050406" flood-opacity="0.55"/>'
        "</filter>"
        "</defs>"
    )


def _gem_svg(cx: float, cy: float, r: float, stroke_hex: str) -> str:
    """Draw a socketed cabochon jewel with metallic bezel and specular glint."""
    return (
        f'<g>'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 1.28:.1f}" fill="url(#metalInv)" stroke="{stroke_hex}" stroke-width="1.2"/>'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="url(#gemGrad)" stroke="{stroke_hex}" stroke-width="0.9"/>'
        f'<ellipse cx="{cx - r * 0.28:.1f}" cy="{cy - r * 0.30:.1f}" rx="{r * 0.32:.1f}" ry="{r * 0.20:.1f}" '
        f'fill="#ffffff" fill-opacity="0.78" transform="rotate(-28 {cx:.1f} {cy:.1f})"/>'
        f"</g>"
    )


def _rivet_svg(cx: float, cy: float, r: float, stroke_hex: str) -> str:
    """Draw an embossed dome rivet with recessed ring and catch-light."""
    return (
        f'<g>'
        f'<circle cx="{cx:.1f}" cy="{cy + 1.0:.1f}" r="{r * 1.15:.1f}" fill="#050404" fill-opacity="0.52"/>'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="url(#metalGrad)" stroke="{stroke_hex}" stroke-width="1.0"/>'
        f'<circle cx="{cx - r * 0.30:.1f}" cy="{cy - r * 0.30:.1f}" r="{r * 0.32:.1f}" fill="#ffffff" fill-opacity="0.65"/>'
        f"</g>"
    )


def _tier_flourishes_behind(pal: dict[str, Any], cx: float, cy: float) -> str:
    """Render escalating behind-backing flourishes: radiant aura rays, heraldic wings, laurel sprigs."""
    parts: list[str] = []
    m_lo = pal["metal_lo"]
    acc = pal["accent"]

    # 1. Radiant starburst aura (crimson & mythic)
    if pal.get("aura"):
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="228" fill="url(#auraGrad)"/>')
        rays: list[str] = []
        n_rays = 24 if pal.get("rank", 1) >= 5 else 16
        for i in range(n_rays):
            ang = i * (2.0 * math.pi / n_rays)
            r_out = 236.0 if (i % 2 == 0) else 198.0
            a1 = ang - 0.045
            a2 = ang + 0.045
            x0, y0 = cx + 115.0 * math.cos(a1), cy + 115.0 * math.sin(a1)
            xt, yt = cx + r_out * math.cos(ang), cy + r_out * math.sin(ang)
            x1, y1 = cx + 115.0 * math.cos(a2), cy + 115.0 * math.sin(a2)
            rays.append(f"M {x0:.1f} {y0:.1f} L {xt:.1f} {yt:.1f} L {x1:.1f} {y1:.1f} Z")
        parts.append(f'<path d="{" ".join(rays)}" fill="{acc}" fill-opacity="0.34"/>')

    # 2. Sweeping heraldic wings (platinum, crimson, mythic)
    if pal.get("wings"):
        wing_paths: list[str] = []
        for side in (-1, 1):
            # 5 primary curved flight feathers fanning upward and outward
            for k in range(5):
                y_base = cy - 42.0 + k * 24.0
                span = 228.0 - k * 14.0
                lift = -86.0 + k * 28.0
                x0 = cx + side * 88.0
                xt = cx + side * span
                yt = cy + lift
                c1x = cx + side * (135.0 - k * 4.0)
                c1y = y_base - 36.0
                c2x = cx + side * (span - 24.0)
                c2y = yt - 16.0
                b1x = cx + side * (span - 36.0)
                b1y = yt + 24.0
                b2x = cx + side * (128.0 - k * 5.0)
                b2y = y_base + 18.0
                d = (
                    f"M {x0:.1f} {y_base:.1f} "
                    f"C {c1x:.1f} {c1y:.1f}, {c2x:.1f} {c2y:.1f}, {xt:.1f} {yt:.1f} "
                    f"C {b1x:.1f} {b1y:.1f}, {b2x:.1f} {b2y:.1f}, {x0:.1f} {y_base + 16.0:.1f} Z"
                )
                wing_paths.append(
                    f'<path d="{d}" fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="2.0"/>'
                )
                # Inner quill vein highlight
                qd = f"M {x0 + side * 12:.1f} {y_base + 5:.1f} Q {c1x:.1f} {(y_base + yt) * 0.5:.1f} {xt - side * 14:.1f} {yt + 3:.1f}"
                wing_paths.append(
                    f'<path d="{qd}" fill="none" stroke="{pal["metal_hi"]}" stroke-width="1.3" stroke-opacity="0.72"/>'
                )
        parts.append(f'<g filter="url(#reliefShadow)">{"".join(wing_paths)}</g>')

    # 3. Outer golden laurel sprigs (gold, platinum, crimson, mythic)
    if pal.get("laurel"):
        laurel_parts: list[str] = []
        for side in (-1, 1):
            # Curved main stem hugging outer lower flank
            stem = (
                f"M {cx + side * 24:.1f} {cy + 182:.1f} "
                f"C {cx + side * 136:.1f} {cy + 165:.1f}, {cx + side * 192:.1f} {cy + 78:.1f}, {cx + side * 176:.1f} {cy - 44:.1f}"
            )
            laurel_parts.append(f'<path d="{stem}" fill="none" stroke="url(#chargeGrad)" stroke-width="4.5" stroke-linecap="round"/>')
            for i in range(7):
                t = 0.14 + i * 0.13
                ang = math.radians(108 - i * 18) if side == 1 else math.radians(72 + i * 18)
                px = cx + side * (56.0 + 124.0 * math.sin(t * math.pi * 0.85))
                py = cy + 166.0 - t * 210.0
                for flip in (-1, 1):
                    la = ang + flip * 0.55
                    lx = px + math.cos(la) * 28.0
                    ly = py - math.sin(la) * 28.0
                    mx = (px + lx) * 0.5 - math.sin(la) * 9.0 * flip
                    my = (py + ly) * 0.5 - math.cos(la) * 9.0 * flip
                    nx = (px + lx) * 0.5 + math.sin(la) * 7.0 * flip
                    ny = (py + ly) * 0.5 + math.cos(la) * 7.0 * flip
                    ld = f"M {px:.1f} {py:.1f} Q {mx:.1f} {my:.1f} {lx:.1f} {ly:.1f} Q {nx:.1f} {ny:.1f} {px:.1f} {py:.1f} Z"
                    laurel_parts.append(f'<path d="{ld}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.2"/>')
        parts.append(f'<g filter="url(#innerGlow)">{"".join(laurel_parts)}</g>')

    return "".join(parts)


def _crown_finial_svg(pal: dict[str, Any], cx: float, top_y: float) -> str:
    """Small imperial crest finial seated atop the emblem for high tiers."""
    m_lo = pal["metal_lo"]
    y0 = top_y
    d = (
        f"M {cx - 38:.1f} {y0 + 18:.1f} "
        f"C {cx - 42:.1f} {y0 + 2:.1f}, {cx - 46:.1f} {y0 - 12:.1f}, {cx - 44:.1f} {y0 - 18:.1f} "
        f"L {cx - 22:.1f} {y0 - 2:.1f} "
        f"L {cx:.1f} {y0 - 28:.1f} "
        f"L {cx + 22:.1f} {y0 - 2:.1f} "
        f"L {cx + 44:.1f} {y0 - 18:.1f} "
        f"C {cx + 46:.1f} {y0 - 12:.1f}, {cx + 42:.1f} {y0 + 2:.1f}, {cx + 38:.1f} {y0 + 18:.1f} Z"
    )
    return (
        f'<g filter="url(#innerGlow)">'
        f'<path d="{d}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="2.0" stroke-linejoin="round"/>'
        f'<rect x="{cx - 38:.1f}" y="{y0 + 12:.1f}" width="76" height="9" rx="3" fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="1.6"/>'
        f'{_gem_svg(cx, y0 + 16.5, 4.5, m_lo)}'
        f'<circle cx="{cx:.1f}" cy="{y0 - 30:.1f}" r="4.2" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.2"/>'
        f'<circle cx="{cx - 44:.1f}" cy="{y0 - 20:.1f}" r="3.2" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.1"/>'
        f'<circle cx="{cx + 44:.1f}" cy="{y0 - 20:.1f}" r="3.2" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.1"/>'
        f"</g>"
    )


# --------------------------------------------------------------------------- 6 Heraldic Backings
def _shield_path(cx: float, cy: float, sx: float, sy: float) -> str:
    """Classic Gothic heater shield cubic Bezier contour centered near (cx, cy)."""
    top = cy - 165 * sy
    bot = cy + 178 * sy
    w = 148 * sx
    return (
        f"M {cx:.1f} {top - 10 * sy:.1f} "
        f"C {cx + w * 0.44:.1f} {top - 10 * sy:.1f}, {cx + w * 0.86:.1f} {top + 4 * sy:.1f}, {cx + w:.1f} {top + 24 * sy:.1f} "
        f"C {cx + w * 1.03:.1f} {cy - 18 * sy:.1f}, {cx + w * 0.84:.1f} {cy + 98 * sy:.1f}, {cx:.1f} {bot:.1f} "
        f"C {cx - w * 0.84:.1f} {cy + 98 * sy:.1f}, {cx - w * 1.03:.1f} {cy - 18 * sy:.1f}, {cx - w:.1f} {top + 24 * sy:.1f} "
        f"C {cx - w * 0.86:.1f} {top + 4 * sy:.1f}, {cx - w * 0.44:.1f} {top - 10 * sy:.1f}, {cx:.1f} {top - 10 * sy:.1f} Z"
    )


def _rosette_path(cx: float, cy: float, r_outer: float, r_inner: float, lobes: int = 16) -> str:
    """Smooth cubic Bezier scalloped heraldic rosette."""
    pts: list[str] = []
    step = 2.0 * math.pi / lobes
    for i in range(lobes):
        a0 = i * step - math.pi * 0.5
        am = a0 + step * 0.5
        a1 = a0 + step
        p0x, p0y = cx + r_inner * math.cos(a0), cy + r_inner * math.sin(a0)
        p1x, p1y = cx + r_inner * math.cos(a1), cy + r_inner * math.sin(a1)
        c1x, c1y = cx + r_outer * math.cos(a0 + step * 0.25), cy + r_outer * math.sin(a0 + step * 0.25)
        c2x, c2y = cx + r_outer * math.cos(am + step * 0.25), cy + r_outer * math.sin(am + step * 0.25)
        if i == 0:
            pts.append(f"M {p0x:.1f} {p0y:.1f}")
        pts.append(f"C {c1x:.1f} {c1y:.1f}, {c2x:.1f} {c2y:.1f}, {p1x:.1f} {p1y:.1f}")
    pts.append("Z")
    return " ".join(pts)


def _octagon_path(cx: float, cy: float, r: float, chamfer: float = 0.42) -> str:
    """Chamfered heraldic octagon path."""
    c = r * chamfer
    verts = [
        (cx - c, cy - r), (cx + c, cy - r),
        (cx + r, cy - c), (cx + r, cy + c),
        (cx + c, cy + r), (cx - c, cy + r),
        (cx - r, cy + c), (cx - r, cy - c),
    ]
    return "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in verts) + " Z"


def _wax_puddle_path(cx: float, cy: float, r_base: float, seed: int) -> str:
    """Organic pressed molten sealing-wax puddle silhouette using smooth periodic cubic Beziers."""
    n = 18
    rng = np.random.default_rng(seed + 41)
    ph1, ph2, ph3 = rng.uniform(0, 2 * math.pi, size=3)
    radii = []
    for i in range(n):
        th = i * 2.0 * math.pi / n
        wob = (
            1.0
            + 0.075 * math.sin(3 * th + ph1)
            + 0.045 * math.cos(5 * th + ph2)
            + 0.032 * math.sin(7 * th + ph3)
            + rng.uniform(-0.02, 0.02)
        )
        radii.append(r_base * wob)
    coords = [(cx + radii[i] * math.cos(i * 2 * math.pi / n), cy + radii[i] * math.sin(i * 2 * math.pi / n)) for i in range(n)]
    # Smooth closed Catmull-Rom -> cubic Bezier conversion
    segs = [f"M {coords[0][0]:.1f} {coords[0][1]:.1f}"]
    for i in range(n):
        p0 = coords[(i - 1) % n]
        p1 = coords[i]
        p2 = coords[(i + 1) % n]
        p3 = coords[(i + 2) % n]
        c1x = p1[0] + (p2[0] - p0[0]) / 6.0
        c1y = p1[1] + (p2[1] - p0[1]) / 6.0
        c2x = p2[0] - (p3[0] - p1[0]) / 6.0
        c2y = p2[1] - (p3[1] - p1[1]) / 6.0
        segs.append(f"C {c1x:.1f} {c1y:.1f}, {c2x:.1f} {c2y:.1f}, {p2[0]:.1f} {p2[1]:.1f}")
    segs.append("Z")
    return " ".join(segs)


def _backing_svg(
    backing: str,
    pal: dict[str, Any],
    cx: float,
    cy: float,
    seed: int,
) -> tuple[str, list[tuple[float, float]], float]:
    """Return `(svg_fragment, perimeter_anchor_points, inner_charge_radius)`."""
    m_lo = pal["metal_lo"]
    m_hi = pal["metal_hi"]
    parts: list[str] = []
    anchors: list[tuple[float, float]] = []

    if backing == "shield":
        outer = _shield_path(cx, cy, 1.0, 1.0)
        mid = _shield_path(cx, cy, 0.87, 0.88)
        inner = _shield_path(cx, cy, 0.78, 0.80)
        parts.append(f'<path d="{outer}" fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="3.2" filter="url(#reliefShadow)"/>')
        parts.append(f'<path d="{mid}" fill="url(#metalInv)" stroke="{m_lo}" stroke-width="1.8"/>')
        parts.append(f'<path d="{inner}" fill="url(#enamelWell)" stroke="{m_hi}" stroke-width="1.4" stroke-opacity="0.65"/>')
        # Subtle heraldic party-per-pale left/right light facet on enamel well
        parts.append(
            f'<clipPath id="shieldWellClip"><path d="{inner}"/></clipPath>'
            f'<g clip-path="url(#shieldWellClip)">'
            f'<rect x="{cx - 160:.1f}" y="{cy - 180:.1f}" width="160" height="360" fill="#ffffff" fill-opacity="0.06"/>'
            f'<rect x="{cx:.1f}" y="{cy - 180:.1f}" width="160" height="360" fill="#000000" fill-opacity="0.08"/>'
            f'<line x1="{cx:.1f}" y1="{cy - 160:.1f}" x2="{cx:.1f}" y2="{cy + 160:.1f}" stroke="{m_hi}" stroke-width="1.0" stroke-opacity="0.22"/>'
            f"</g>"
        )
        # Perimeter rivet/gem anchors along shield rim
        anchors = [
            (cx, cy - 160), (cx - 64, cy - 154), (cx + 64, cy - 154),
            (cx - 128, cy - 134), (cx + 128, cy - 134),
            (cx - 135, cy - 48), (cx + 135, cy - 48),
            (cx - 118, cy + 36), (cx + 118, cy + 36),
            (cx - 72, cy + 108), (cx + 72, cy + 108),
            (cx, cy + 158),
        ]
        charge_r = 96.0

    elif backing == "rosette":
        outer = _rosette_path(cx, cy, 186.0, 152.0, lobes=16)
        inner_scallop = _rosette_path(cx, cy, 162.0, 140.0, lobes=16)
        parts.append(f'<path d="{outer}" fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="3.0" filter="url(#reliefShadow)"/>')
        # Radial petal flutes
        flutes = []
        for i in range(16):
            ang = i * (2.0 * math.pi / 16) - math.pi * 0.5
            x1, y1 = cx + 124 * math.cos(ang), cy + 124 * math.sin(ang)
            x2, y2 = cx + 152 * math.cos(ang), cy + 152 * math.sin(ang)
            flutes.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{m_lo}" stroke-width="2.0" stroke-opacity="0.65"/>')
        parts.append("".join(flutes))
        parts.append(f'<path d="{inner_scallop}" fill="none" stroke="{m_hi}" stroke-width="1.3" stroke-opacity="0.6"/>')
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="134" fill="url(#metalInv)" stroke="{m_lo}" stroke-width="2.4"/>')
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="118" fill="url(#enamelWell)" stroke="{m_hi}" stroke-width="1.5" stroke-opacity="0.72"/>')
        for i in range(12):
            a = i * (2.0 * math.pi / 12) - math.pi * 0.5
            anchors.append((cx + 126.0 * math.cos(a), cy + 126.0 * math.sin(a)))
        charge_r = 92.0

    elif backing == "octagon":
        outer = _octagon_path(cx, cy, 174.0, 0.42)
        step = _octagon_path(cx, cy, 154.0, 0.42)
        well = _octagon_path(cx, cy, 136.0, 0.42)
        parts.append(f'<path d="{outer}" fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="3.2" filter="url(#reliefShadow)"/>')
        parts.append(f'<path d="{step}" fill="url(#metalInv)" stroke="{m_lo}" stroke-width="2.0"/>')
        parts.append(f'<path d="{well}" fill="url(#enamelWell)" stroke="{m_hi}" stroke-width="1.5" stroke-opacity="0.68"/>')
        # Precision architectural corner sight-notches
        for i in range(8):
            a = i * (math.pi / 4.0) + math.pi / 8.0
            p1x, p1y = cx + 144.0 * math.cos(a), cy + 144.0 * math.sin(a)
            p2x, p2y = cx + 162.0 * math.cos(a), cy + 162.0 * math.sin(a)
            parts.append(f'<line x1="{p1x:.1f}" y1="{p1y:.1f}" x2="{p2x:.1f}" y2="{p2y:.1f}" stroke="{m_lo}" stroke-width="2.4"/>')
            anchors.append((cx + 150.0 * math.cos(a), cy + 150.0 * math.sin(a)))
        charge_r = 96.0

    elif backing == "wax_seal":
        puddle = _wax_puddle_path(cx, cy, 176.0, seed=seed)
        inner_lip = _wax_puddle_path(cx, cy, 158.0, seed=seed + 13)
        parts.append(f'<path d="{puddle}" fill="url(#waxBody)" stroke="{m_lo}" stroke-width="3.0" filter="url(#reliefShadow)"/>')
        # Thick molten raised collar around stamp impression
        parts.append(f'<path d="{inner_lip}" fill="none" stroke="{pal["enamel_hi"]}" stroke-width="11.0" stroke-opacity="0.62"/>')
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="134" fill="none" stroke="{m_lo}" stroke-width="5.5" stroke-opacity="0.55"/>')
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="128" fill="url(#waxBody)" stroke="{pal["enamel_hi"]}" stroke-width="2.4" stroke-opacity="0.72"/>')
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="114" fill="none" stroke="{m_lo}" stroke-width="2.0" stroke-dasharray="6 4" stroke-opacity="0.65"/>')
        # Glossy wax rim specular arc
        parts.append(
            f'<path d="M {cx - 118:.1f} {cy - 78:.1f} A 142 142 0 0 1 {cx + 76:.1f} {cy - 120:.1f}" '
            f'fill="none" stroke="#ffffff" stroke-width="4.5" stroke-linecap="round" stroke-opacity="0.34"/>'
        )
        for i in range(8):
            a = i * (2.0 * math.pi / 8) - math.pi * 0.5
            anchors.append((cx + 122.0 * math.cos(a), cy + 122.0 * math.sin(a)))
        charge_r = 88.0

    elif backing == "wreath":
        # Full lush paired heraldic laurel wreath encircling an inset central medallion
        w_parts: list[str] = []
        for side in (-1, 1):
            stem = (
                f"M {cx + side * 14:.1f} {cy + 166:.1f} "
                f"C {cx + side * 142:.1f} {cy + 158:.1f}, {cx + side * 194:.1f} {cy + 42:.1f}, "
                f"{cx + side * 156:.1f} {cy - 98:.1f} "
                f"C {cx + side * 138:.1f} {cy - 148:.1f}, {cx + side * 84:.1f} {cy - 178:.1f}, {cx + side * 34:.1f} {cy - 174:.1f}"
            )
            w_parts.append(f'<path d="{stem}" fill="none" stroke="url(#metalGrad)" stroke-width="6.0" stroke-linecap="round"/>')
            for i in range(9):
                ang = math.radians(102 - i * 21.5) if side == 1 else math.radians(78 + i * 21.5)
                rad_ring = 152.0
                px = cx + rad_ring * math.cos(ang - math.pi * 0.5) if side == 1 else cx - rad_ring * math.cos(math.pi - ang - math.pi * 0.5)
                # Cleaner parametric arc along wreath ring
                theta = math.radians(164 - i * 18.0) if side == 1 else math.radians(196 + i * 18.0)
                px = cx + 152.0 * math.sin(theta)
                py = cy - 152.0 * math.cos(theta)
                tangent = theta + (math.pi * 0.5 if side == 1 else -math.pi * 0.5)
                for spread in (-0.52, 0.42):
                    la = tangent + spread
                    lx = px + math.sin(la) * 34.0
                    ly = py - math.cos(la) * 34.0
                    nx = math.cos(la) * 11.0
                    ny = math.sin(la) * 11.0
                    mx, my = (px + lx) * 0.5, (py + ly) * 0.5
                    ld = f"M {px:.1f} {py:.1f} Q {mx + nx:.1f} {my + ny:.1f} {lx:.1f} {ly:.1f} Q {mx - nx:.1f} {my - ny:.1f} {px:.1f} {py:.1f} Z"
                    w_parts.append(f'<path d="{ld}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.4"/>')
                    w_parts.append(f'<line x1="{px:.1f}" y1="{py:.1f}" x2="{lx:.1f}" y2="{ly:.1f}" stroke="{m_hi}" stroke-width="0.9" stroke-opacity="0.6"/>')
        # Bottom ribbon tie bow
        w_parts.append(
            f'<path d="M {cx - 32:.1f} {cy + 158:.1f} Q {cx:.1f} {cy + 148:.1f} {cx + 32:.1f} {cy + 158:.1f} '
            f'L {cx + 42:.1f} {cy + 188:.1f} L {cx + 16:.1f} {cy + 178:.1f} L {cx:.1f} {cy + 168:.1f} '
            f'L {cx - 16:.1f} {cy + 178:.1f} L {cx - 42:.1f} {cy + 188:.1f} Z" '
            f'fill="url(#ribbonGrad)" stroke="{m_lo}" stroke-width="1.8"/>'
        )
        parts.append(f'<g filter="url(#reliefShadow)">{"".join(w_parts)}</g>')
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="118" fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="2.8" filter="url(#innerGlow)"/>')
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="103" fill="url(#enamelWell)" stroke="{m_hi}" stroke-width="1.5" stroke-opacity="0.72"/>')
        for i in range(8):
            a = i * (2.0 * math.pi / 8) - math.pi * 0.5
            anchors.append((cx + 110.5 * math.cos(a), cy + 110.5 * math.sin(a)))
        charge_r = 82.0

    else:  # wings
        wing_svg: list[str] = []
        for side in (-1, 1):
            # 3 layered banks of swept cubic Bezier feathers (primary, secondary, covert)
            for tier_idx, (count, span0, y_off, spread_y) in enumerate((
                (6, 232.0, -76.0, 26.0),
                (5, 194.0, -34.0, 23.0),
                (4, 152.0, -10.0, 20.0),
            )):
                grad_id = "metalGrad" if tier_idx == 0 else ("chargeGrad" if tier_idx == 1 else "metalInv")
                for k in range(count):
                    x0 = cx + side * (62.0 + tier_idx * 10.0)
                    y0 = cy + y_off + k * spread_y
                    xt = cx + side * (span0 - k * 15.0)
                    yt = cy + y_off - 42.0 + k * (spread_y + 6.0)
                    d = (
                        f"M {x0:.1f} {y0:.1f} "
                        f"C {x0 + side * 52:.1f} {y0 - 30:.1f}, {xt - side * 34:.1f} {yt - 14:.1f}, {xt:.1f} {yt:.1f} "
                        f"C {xt - side * 26:.1f} {yt + 22:.1f}, {x0 + side * 48:.1f} {y0 + 20:.1f}, {x0:.1f} {y0 + 18:.1f} Z"
                    )
                    wing_svg.append(f'<path d="{d}" fill="url(#{grad_id})" stroke="{m_lo}" stroke-width="1.8"/>')
        parts.append(f'<g filter="url(#reliefShadow)">{"".join(wing_svg)}</g>')
        # Central armored boss shield
        boss_o = _shield_path(cx, cy + 4, 0.72, 0.72)
        boss_i = _shield_path(cx, cy + 4, 0.58, 0.58)
        parts.append(f'<path d="{boss_o}" fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="3.0" filter="url(#innerGlow)"/>')
        parts.append(f'<path d="{boss_i}" fill="url(#enamelWell)" stroke="{m_hi}" stroke-width="1.5" stroke-opacity="0.72"/>')
        for i in range(6):
            a = i * (2.0 * math.pi / 6) - math.pi * 0.5
            anchors.append((cx + 96.0 * math.cos(a), cy + 4.0 + 104.0 * math.sin(a)))
        charge_r = 72.0

    return "".join(parts), anchors, charge_r


# --------------------------------------------------------------------------- 4 Border Ornament Styles
def _border_svg(
    border: str,
    backing: str,
    pal: dict[str, Any],
    anchors: list[tuple[float, float]],
    cx: float,
    cy: float,
) -> str:
    m_lo = pal["metal_lo"]
    m_hi = pal["metal_hi"]
    parts: list[str] = []

    if border == "riveted":
        for ax, ay in anchors:
            parts.append(_rivet_svg(ax, ay, 6.2, m_lo))

    elif border == "filigree":
        # Ornate cubic Bezier C-scroll flourishes hugging the backing rim
        r = (
            96.0 if backing == "wings"
            else (112.0 if backing == "wreath" else (128.0 if backing in ("rosette", "wax_seal") else 138.0))
        )
        n = 6 if backing == "wings" else 8
        for i in range(n):
            a = i * (2.0 * math.pi / n) - math.pi * 0.5
            da = 0.24
            p0 = (cx + r * math.cos(a - da), cy + r * math.sin(a - da))
            p1 = (cx + (r + 14) * math.cos(a - da * 0.5), cy + (r + 14) * math.sin(a - da * 0.5))
            p2 = (cx + (r - 12) * math.cos(a + da * 0.5), cy + (r - 12) * math.sin(a + da * 0.5))
            p3 = (cx + r * math.cos(a + da), cy + r * math.sin(a + da))
            d = f"M {p0[0]:.1f} {p0[1]:.1f} C {p1[0]:.1f} {p1[1]:.1f}, {p2[0]:.1f} {p2[1]:.1f}, {p3[0]:.1f} {p3[1]:.1f}"
            parts.append(f'<path d="{d}" fill="none" stroke="{m_lo}" stroke-width="4.2" stroke-linecap="round"/>')
            parts.append(f'<path d="{d}" fill="none" stroke="url(#chargeGrad)" stroke-width="2.4" stroke-linecap="round"/>')
            # Small bead curl at center of scroll
            bx, by = cx + (r + 4) * math.cos(a), cy + (r + 4) * math.sin(a)
            parts.append(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="3.0" fill="{m_hi}" stroke="{m_lo}" stroke-width="0.9"/>')

    elif border == "rope":
        # Twisted heraldic cable torus ring
        r = 126.0 if backing in ("rosette", "wax_seal") else (110.0 if backing == "wreath" else 134.0)
        if backing == "shield":
            # Trace rope notches along perimeter anchors
            n_seg = len(anchors)
            for i in range(n_seg):
                x0, y0 = anchors[i]
                x1, y1 = anchors[(i + 1) % n_seg]
                mx, my = (x0 + x1) * 0.5, (y0 + y1) * 0.5
                dx, dy = x1 - x0, y1 - y0
                ln = math.hypot(dx, dy) or 1.0
                nx, ny = -dy / ln * 5.0, dx / ln * 5.0
                d = f"M {x0 - nx:.1f} {y0 - ny:.1f} Q {mx + nx * 1.4:.1f} {my + ny * 1.4:.1f} {x1 + nx:.1f} {y1 + ny:.1f}"
                parts.append(f'<path d="{d}" fill="none" stroke="{m_lo}" stroke-width="5.5" stroke-linecap="round"/>')
                parts.append(f'<path d="{d}" fill="none" stroke="url(#metalGrad)" stroke-width="3.2" stroke-linecap="round"/>')
        else:
            n_twists = 36
            for i in range(n_twists):
                a0 = i * (2.0 * math.pi / n_twists)
                a1 = a0 + (2.0 * math.pi / n_twists) * 0.92
                p0x, p0y = cx + (r - 4.5) * math.cos(a0), cy + (r - 4.5) * math.sin(a0)
                p1x, p1y = cx + (r + 4.5) * math.cos(a1), cy + (r + 4.5) * math.sin(a1)
                mx, my = cx + (r + 1.0) * math.cos((a0 + a1) * 0.5), cy + (r + 1.0) * math.sin((a0 + a1) * 0.5)
                d = f"M {p0x:.1f} {p0y:.1f} Q {mx:.1f} {my:.1f} {p1x:.1f} {p1y:.1f}"
                parts.append(f'<path d="{d}" fill="none" stroke="{m_lo}" stroke-width="6.0" stroke-linecap="round"/>')
                parts.append(f'<path d="{d}" fill="none" stroke="url(#chargeGrad)" stroke-width="3.2" stroke-linecap="round"/>')

    else:  # bevel
        # Stepped crisp chamfer catch-light arc + dark opposite bevel
        r = 126.0 if backing in ("rosette", "wax_seal") else (110.0 if backing == "wreath" else 132.0)
        if backing == "shield":
            b1 = _shield_path(cx, cy, 0.93, 0.94)
            parts.append(f'<path d="{b1}" fill="none" stroke="{m_hi}" stroke-width="2.2" stroke-opacity="0.72"/>')
        elif backing == "octagon":
            b1 = _octagon_path(cx, cy, 164.0, 0.42)
            parts.append(f'<path d="{b1}" fill="none" stroke="{m_hi}" stroke-width="2.2" stroke-opacity="0.72"/>')
        else:
            parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="url(#metalGrad)" stroke-width="6.5"/>')
            parts.append(
                f'<path d="M {cx - r * 0.78:.1f} {cy - r * 0.62:.1f} A {r:.1f} {r:.1f} 0 0 1 {cx + r * 0.65:.1f} {cy - r * 0.76:.1f}" '
                f'fill="none" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round" stroke-opacity="0.75"/>'
            )

    # Escalating cabochon jewels for elevated tiers
    n_gems = int(pal.get("gems", 0))
    if n_gems > 0 and anchors:
        step = max(1, len(anchors) // min(n_gems, len(anchors)))
        chosen = [anchors[(i * step) % len(anchors)] for i in range(min(n_gems, len(anchors)))]
        for gx, gy in chosen:
            parts.append(_gem_svg(gx, gy, 7.2, m_lo))

    return "".join(parts)


# --------------------------------------------------------------------------- 6 Built-in Vector Charges
def _charge_svg(charge: str, pal: dict[str, Any], cx: float, cy: float, r: float) -> str:
    """Generate a sculpted, multi-faceted heraldic charge motif centered at (cx, cy)."""
    m_lo = pal["metal_lo"]
    m_hi = pal["metal_hi"]
    acc = pal["accent"]
    name = (charge or "star").strip().lower()

    if name == "star":
        # Faceted 8-point martial compass star with alternating bright/shadow bevel facets
        facets: list[str] = []
        n_pts = 8
        for i in range(n_pts):
            a_tip = i * (2.0 * math.pi / n_pts) - math.pi * 0.5
            r_tip = r * (1.02 if i % 2 == 0 else 0.74)
            a_l = a_tip - math.pi / n_pts
            a_r = a_tip + math.pi / n_pts
            r_in = r * 0.28
            tx, ty = cx + r_tip * math.cos(a_tip), cy + r_tip * math.sin(a_tip)
            lx, ly = cx + r_in * math.cos(a_l), cy + r_in * math.sin(a_l)
            rx, ry = cx + r_in * math.cos(a_r), cy + r_in * math.sin(a_r)
            facets.append(f'<polygon points="{cx:.1f},{cy:.1f} {lx:.1f},{ly:.1f} {tx:.1f},{ty:.1f}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.0"/>')
            facets.append(f'<polygon points="{cx:.1f},{cy:.1f} {tx:.1f},{ty:.1f} {rx:.1f},{ry:.1f}" fill="url(#metalInv)" stroke="{m_lo}" stroke-width="1.0"/>')
        facets.append(_gem_svg(cx, cy, r * 0.16, m_lo))
        return f'<g filter="url(#innerGlow)">{"".join(facets)}</g>'

    if name == "sword":
        # Sculpted double-edged heraldic broadsword with split-facet blade, curved quillons & pommel
        top = cy - r * 1.12
        guard_y = cy + r * 0.42
        bot = cy + r * 0.98
        bw = r * 0.16
        return (
            f'<g filter="url(#innerGlow)">'
            # Blade left (lit) and right (shaded) bevels
            f'<polygon points="{cx:.1f},{top:.1f} {cx - bw:.1f},{top + r * 0.26:.1f} {cx - bw * 0.85:.1f},{guard_y:.1f} {cx:.1f},{guard_y:.1f}" '
            f'fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.4"/>'
            f'<polygon points="{cx:.1f},{top:.1f} {cx:.1f},{guard_y:.1f} {cx + bw * 0.85:.1f},{guard_y:.1f} {cx + bw:.1f},{top + r * 0.26:.1f}" '
            f'fill="url(#metalInv)" stroke="{m_lo}" stroke-width="1.4"/>'
            # Central fuller groove
            f'<line x1="{cx:.1f}" y1="{top + r * 0.30:.1f}" x2="{cx:.1f}" y2="{guard_y - 6:.1f}" stroke="{m_hi}" stroke-width="2.2" stroke-opacity="0.8"/>'
            # Curved quillon crossguard
            f'<path d="M {cx - r * 0.64:.1f} {guard_y - r * 0.10:.1f} '
            f'C {cx - r * 0.36:.1f} {guard_y + r * 0.08:.1f}, {cx + r * 0.36:.1f} {guard_y + r * 0.08:.1f}, {cx + r * 0.64:.1f} {guard_y - r * 0.10:.1f} '
            f'L {cx + r * 0.56:.1f} {guard_y + r * 0.10:.1f} '
            f'C {cx + r * 0.28:.1f} {guard_y + r * 0.22:.1f}, {cx - r * 0.28:.1f} {guard_y + r * 0.22:.1f}, {cx - r * 0.56:.1f} {guard_y + r * 0.10:.1f} Z" '
            f'fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="1.8"/>'
            f'<circle cx="{cx - r * 0.64:.1f}" cy="{guard_y - r * 0.04:.1f}" r="{r * 0.075:.1f}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.2"/>'
            f'<circle cx="{cx + r * 0.64:.1f}" cy="{guard_y - r * 0.04:.1f}" r="{r * 0.075:.1f}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.2"/>'
            # Wire-wrapped grip
            f'<rect x="{cx - r * 0.09:.1f}" y="{guard_y + r * 0.12:.1f}" width="{r * 0.18:.1f}" height="{r * 0.38:.1f}" rx="3" '
            f'fill="{pal["enamel"]}" stroke="{m_lo}" stroke-width="1.6"/>'
            f'<line x1="{cx - r * 0.09:.1f}" y1="{guard_y + r * 0.22:.1f}" x2="{cx + r * 0.09:.1f}" y2="{guard_y + r * 0.28:.1f}" stroke="{m_hi}" stroke-width="1.8"/>'
            f'<line x1="{cx - r * 0.09:.1f}" y1="{guard_y + r * 0.34:.1f}" x2="{cx + r * 0.09:.1f}" y2="{guard_y + r * 0.40:.1f}" stroke="{m_hi}" stroke-width="1.8"/>'
            # Faceted pommel + guard jewel
            f'<polygon points="{cx:.1f},{bot - r * 0.12:.1f} {cx + r * 0.17:.1f},{bot:.1f} {cx:.1f},{bot + r * 0.14:.1f} {cx - r * 0.17:.1f},{bot:.1f}" '
            f'fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.6"/>'
            f'{_gem_svg(cx, guard_y + r * 0.05, r * 0.09, m_lo)}'
            f"</g>"
        )

    if name == "crown":
        y_base = cy + r * 0.46
        y_top = cy - r * 0.56
        w = r * 0.90
        body = (
            f"M {cx - w * 0.78:.1f} {y_base:.1f} "
            f"C {cx - w * 0.92:.1f} {cy + r * 0.04:.1f}, {cx - w * 0.98:.1f} {y_top + r * 0.12:.1f}, {cx - w * 0.92:.1f} {y_top + r * 0.08:.1f} "
            f"L {cx - w * 0.46:.1f} {cy + r * 0.06:.1f} "
            f"L {cx - w * 0.36:.1f} {y_top - r * 0.02:.1f} "
            f"L {cx - w * 0.14:.1f} {cy + r * 0.04:.1f} "
            f"L {cx:.1f} {y_top - r * 0.22:.1f} "
            f"L {cx + w * 0.14:.1f} {cy + r * 0.04:.1f} "
            f"L {cx + w * 0.36:.1f} {y_top - r * 0.02:.1f} "
            f"L {cx + w * 0.46:.1f} {cy + r * 0.06:.1f} "
            f"L {cx + w * 0.92:.1f} {y_top + r * 0.08:.1f} "
            f"C {cx + w * 0.98:.1f} {y_top + r * 0.12:.1f}, {cx + w * 0.92:.1f} {cy + r * 0.04:.1f}, {cx + w * 0.78:.1f} {y_base:.1f} Z"
        )
        return (
            f'<g filter="url(#innerGlow)">'
            # Velvet crown cap behind spires
            f'<ellipse cx="{cx:.1f}" cy="{cy + r * 0.10:.1f}" rx="{w * 0.66:.1f}" ry="{r * 0.36:.1f}" fill="{pal["enamel_hi"]}" stroke="{m_lo}" stroke-width="1.5"/>'
            f'<path d="{body}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="2.2" stroke-linejoin="round"/>'
            # Circlet band
            f'<path d="M {cx - w * 0.78:.1f} {y_base - r * 0.18:.1f} Q {cx:.1f} {y_base - r * 0.06:.1f} {cx + w * 0.78:.1f} {y_base - r * 0.18:.1f} '
            f'L {cx + w * 0.78:.1f} {y_base + r * 0.06:.1f} Q {cx:.1f} {y_base + r * 0.18:.1f} {cx - w * 0.78:.1f} {y_base + r * 0.06:.1f} Z" '
            f'fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="2.0"/>'
            # Spire finials + band jewels
            f'<circle cx="{cx:.1f}" cy="{y_top - r * 0.28:.1f}" r="{r * 0.085:.1f}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.4"/>'
            f'<circle cx="{cx - w * 0.36:.1f}" cy="{y_top - r * 0.07:.1f}" r="{r * 0.065:.1f}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.2"/>'
            f'<circle cx="{cx + w * 0.36:.1f}" cy="{y_top - r * 0.07:.1f}" r="{r * 0.065:.1f}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.2"/>'
            f'<circle cx="{cx - w * 0.92:.1f}" cy="{y_top + r * 0.04:.1f}" r="{r * 0.065:.1f}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.2"/>'
            f'<circle cx="{cx + w * 0.92:.1f}" cy="{y_top + r * 0.04:.1f}" r="{r * 0.065:.1f}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.2"/>'
            f'{_gem_svg(cx, y_base - r * 0.02, r * 0.09, m_lo)}'
            f'{_gem_svg(cx - w * 0.44, y_base - r * 0.05, r * 0.065, m_lo)}'
            f'{_gem_svg(cx + w * 0.44, y_base - r * 0.05, r * 0.065, m_lo)}'
            f"</g>"
        )

    if name == "skull":
        # Sculpted heraldic cranium with cheekbones, brow ridge, sockets & jaw teeth
        cran = (
            f"M {cx:.1f} {cy - r * 0.86:.1f} "
            f"C {cx + r * 0.66:.1f} {cy - r * 0.86:.1f}, {cx + r * 0.84:.1f} {cy - r * 0.36:.1f}, {cx + r * 0.72:.1f} {cy + r * 0.14:.1f} "
            f"C {cx + r * 0.66:.1f} {cy + r * 0.34:.1f}, {cx + r * 0.48:.1f} {cy + r * 0.42:.1f}, {cx + r * 0.40:.1f} {cy + r * 0.52:.1f} "
            f"L {cx + r * 0.34:.1f} {cy + r * 0.82:.1f} "
            f"C {cx + r * 0.16:.1f} {cy + r * 0.90:.1f}, {cx - r * 0.16:.1f} {cy + r * 0.90:.1f}, {cx - r * 0.34:.1f} {cy + r * 0.82:.1f} "
            f"L {cx - r * 0.40:.1f} {cy + r * 0.52:.1f} "
            f"C {cx - r * 0.48:.1f} {cy + r * 0.42:.1f}, {cx - r * 0.66:.1f} {cy + r * 0.34:.1f}, {cx - r * 0.72:.1f} {cy + r * 0.14:.1f} "
            f"C {cx - r * 0.84:.1f} {cy - r * 0.36:.1f}, {cx - r * 0.66:.1f} {cy - r * 0.86:.1f}, {cx:.1f} {cy - r * 0.86:.1f} Z"
        )
        teeth = "".join(
            f'<line x1="{cx + k * r * 0.13:.1f}" y1="{cy + r * 0.54:.1f}" x2="{cx + k * r * 0.13:.1f}" y2="{cy + r * 0.84:.1f}" stroke="{m_lo}" stroke-width="2.4"/>'
            for k in (-2, -1, 0, 1, 2)
        )
        return (
            f'<g filter="url(#innerGlow)">'
            f'<path d="{cran}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="2.4"/>'
            # Eye sockets
            f'<path d="M {cx - r * 0.48:.1f} {cy - r * 0.08:.1f} Q {cx - r * 0.28:.1f} {cy - r * 0.26:.1f} {cx - r * 0.11:.1f} {cy - r * 0.04:.1f} '
            f'Q {cx - r * 0.28:.1f} {cy + r * 0.22:.1f} {cx - r * 0.48:.1f} {cy - r * 0.08:.1f} Z" fill="{m_lo}"/>'
            f'<path d="M {cx + r * 0.48:.1f} {cy - r * 0.08:.1f} Q {cx + r * 0.28:.1f} {cy - r * 0.26:.1f} {cx + r * 0.11:.1f} {cy - r * 0.04:.1f} '
            f'Q {cx + r * 0.28:.1f} {cy + r * 0.22:.1f} {cx + r * 0.48:.1f} {cy - r * 0.08:.1f} Z" fill="{m_lo}"/>'
            # Nasal cavity
            f'<path d="M {cx:.1f} {cy + r * 0.06:.1f} L {cx + r * 0.11:.1f} {cy + r * 0.34:.1f} L {cx:.1f} {cy + r * 0.28:.1f} L {cx - r * 0.11:.1f} {cy + r * 0.34:.1f} Z" fill="{m_lo}"/>'
            # Cheekbone highlight arcs & brow ridge
            f'<path d="M {cx - r * 0.56:.1f} {cy - r * 0.22:.1f} Q {cx:.1f} {cy - r * 0.36:.1f} {cx + r * 0.56:.1f} {cy - r * 0.22:.1f}" '
            f'fill="none" stroke="{m_hi}" stroke-width="2.2" stroke-opacity="0.72"/>'
            f"{teeth}"
            f"</g>"
        )

    if name == "rose":
        # Tudor heraldic 5-petal double rose with sepals and beaded gold boss
        parts: list[str] = []
        # 5 pointed outer sepals
        for i in range(5):
            a = i * (2.0 * math.pi / 5) - math.pi * 0.5 + math.pi / 5
            x0, y0 = cx + r * 0.42 * math.cos(a - 0.22), cy + r * 0.42 * math.sin(a - 0.22)
            xt, yt = cx + r * 1.02 * math.cos(a), cy + r * 1.02 * math.sin(a)
            x1, y1 = cx + r * 0.42 * math.cos(a + 0.22), cy + r * 0.42 * math.sin(a + 0.22)
            parts.append(f'<polygon points="{x0:.1f},{y0:.1f} {xt:.1f},{yt:.1f} {x1:.1f},{y1:.1f}" fill="url(#metalInv)" stroke="{m_lo}" stroke-width="1.4"/>')
        # Outer 5 heart-notched petals
        for i in range(5):
            a = i * (2.0 * math.pi / 5) - math.pi * 0.5
            al, ar = a - 0.54, a + 0.54
            p0 = (cx + r * 0.20 * math.cos(al), cy + r * 0.20 * math.sin(al))
            c1 = (cx + r * 0.98 * math.cos(al + 0.08), cy + r * 0.98 * math.sin(al + 0.08))
            mid = (cx + r * 0.80 * math.cos(a), cy + r * 0.80 * math.sin(a))
            c2 = (cx + r * 0.98 * math.cos(ar - 0.08), cy + r * 0.98 * math.sin(ar - 0.08))
            p3 = (cx + r * 0.20 * math.cos(ar), cy + r * 0.20 * math.sin(ar))
            d = (
                f"M {cx:.1f} {cy:.1f} L {p0[0]:.1f} {p0[1]:.1f} "
                f"Q {c1[0]:.1f} {c1[1]:.1f} {mid[0]:.1f} {mid[1]:.1f} "
                f"Q {c2[0]:.1f} {c2[1]:.1f} {p3[0]:.1f} {p3[1]:.1f} Z"
            )
            parts.append(f'<path d="{d}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.8"/>')
        # Inner 5 cupped petals
        for i in range(5):
            a = i * (2.0 * math.pi / 5) - math.pi * 0.5 + math.pi / 5
            al, ar = a - 0.48, a + 0.48
            c1 = (cx + r * 0.62 * math.cos(al + 0.06), cy + r * 0.62 * math.sin(al + 0.06))
            mid = (cx + r * 0.52 * math.cos(a), cy + r * 0.52 * math.sin(a))
            c2 = (cx + r * 0.62 * math.cos(ar - 0.06), cy + r * 0.62 * math.sin(ar - 0.06))
            d = f"M {cx:.1f} {cy:.1f} Q {c1[0]:.1f} {c1[1]:.1f} {mid[0]:.1f} {mid[1]:.1f} Q {c2[0]:.1f} {c2[1]:.1f} {cx:.1f} {cy:.1f} Z"
            parts.append(f'<path d="{d}" fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="1.5"/>')
        parts.append(_gem_svg(cx, cy, r * 0.17, m_lo))
        return f'<g filter="url(#innerGlow)">{"".join(parts)}</g>'

    if name == "compass":
        # Celestial astrolabe compass rose with degree ring & split-facet cardinal needles
        parts = [
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.72:.1f}" fill="none" stroke="url(#metalGrad)" stroke-width="5.0"/>',
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.62:.1f}" fill="none" stroke="{m_hi}" stroke-width="1.2" stroke-opacity="0.72"/>',
        ]
        # Degree tick marks
        for i in range(24):
            a = i * (2.0 * math.pi / 24)
            r0 = r * (0.58 if i % 6 == 0 else 0.64)
            r1 = r * 0.72
            parts.append(
                f'<line x1="{cx + r0 * math.cos(a):.1f}" y1="{cy + r0 * math.sin(a):.1f}" '
                f'x2="{cx + r1 * math.cos(a):.1f}" y2="{cy + r1 * math.sin(a):.1f}" stroke="{m_lo}" stroke-width="1.4"/>'
            )
        # 4 ordinal darts
        for i in range(4):
            a = i * (math.pi * 0.5) + math.pi * 0.25
            tx, ty = cx + r * 0.80 * math.cos(a), cy + r * 0.80 * math.sin(a)
            lx, ly = cx + r * 0.16 * math.cos(a - math.pi * 0.25), cy + r * 0.16 * math.sin(a - math.pi * 0.25)
            rx, ry = cx + r * 0.16 * math.cos(a + math.pi * 0.25), cy + r * 0.16 * math.sin(a + math.pi * 0.25)
            parts.append(f'<polygon points="{cx:.1f},{cy:.1f} {lx:.1f},{ly:.1f} {tx:.1f},{ty:.1f}" fill="url(#metalGrad)" stroke="{m_lo}" stroke-width="1.0"/>')
            parts.append(f'<polygon points="{cx:.1f},{cy:.1f} {tx:.1f},{ty:.1f} {rx:.1f},{ry:.1f}" fill="{m_lo}" stroke="{m_lo}" stroke-width="1.0"/>')
        # 4 tall cardinal needles (North slightly longer & accented)
        for i in range(4):
            a = i * (math.pi * 0.5) - math.pi * 0.5
            r_len = r * (1.08 if i == 0 else 0.96)
            tx, ty = cx + r_len * math.cos(a), cy + r_len * math.sin(a)
            lx, ly = cx + r * 0.20 * math.cos(a - math.pi * 0.25), cy + r * 0.20 * math.sin(a - math.pi * 0.25)
            rx, ry = cx + r * 0.20 * math.cos(a + math.pi * 0.25), cy + r * 0.20 * math.sin(a + math.pi * 0.25)
            fill_l = acc if i == 0 else "url(#chargeGrad)"
            parts.append(f'<polygon points="{cx:.1f},{cy:.1f} {lx:.1f},{ly:.1f} {tx:.1f},{ty:.1f}" fill="{fill_l}" stroke="{m_lo}" stroke-width="1.2"/>')
            parts.append(f'<polygon points="{cx:.1f},{cy:.1f} {tx:.1f},{ty:.1f} {rx:.1f},{ry:.1f}" fill="url(#metalInv)" stroke="{m_lo}" stroke-width="1.2"/>')
        parts.append(_gem_svg(cx, cy, r * 0.15, m_lo))
        return f'<g filter="url(#innerGlow)">{"".join(parts)}</g>'

    # Fallback: clean geometric diamond medallion
    return (
        f'<g filter="url(#innerGlow)">'
        f'<polygon points="{cx:.1f},{cy - r:.1f} {cx + r * 0.72:.1f},{cy:.1f} {cx:.1f},{cy + r:.1f} {cx - r * 0.72:.1f},{cy:.1f}" '
        f'fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="2.0"/>'
        f"</g>"
    )


def _stars_svg(count: int, pal: dict[str, Any], cx: float, cy: float, radius: float = 176.0) -> str:
    """Render 1..5 faceted 5-point metallic rank stars arched along the upper crest."""
    count = max(0, min(5, int(count)))
    if count <= 0:
        return ""
    m_lo = pal["metal_lo"]
    parts: list[str] = []
    spread = min(56.0, 14.0 * (count - 1))
    for idx in range(count):
        t = 0.0 if count == 1 else (idx / (count - 1) - 0.5)
        ang = math.radians(-90.0 + t * spread * 2.0)
        sx = cx + radius * math.cos(ang)
        sy = cy + radius * math.sin(ang)
        sr = 18.5 if (count % 2 == 1 and idx == count // 2) else 15.0
        pts: list[str] = []
        for k in range(10):
            ka = k * math.pi / 5.0 - math.pi * 0.5
            kr = sr if k % 2 == 0 else sr * 0.44
            pts.append(f"{sx + kr * math.cos(ka):.1f},{sy + kr * math.sin(ka):.1f}")
        parts.append(
            f'<polygon points="{" ".join(pts)}" fill="url(#chargeGrad)" stroke="{m_lo}" stroke-width="1.6" filter="url(#innerGlow)"/>'
        )
    return "".join(parts)


def _ribbon_banner_svg(pal: dict[str, Any], cx: float, ry: float) -> str:
    """Draw a 3D folded curved heraldic scroll banner across the lower badge."""
    m_lo = pal["metal_lo"]
    m_hi = pal["metal_hi"]
    # Swallowtail back tails + dark fold triangles + arched front band
    left_tail = (
        f"M {cx - 196:.1f} {ry + 12:.1f} "
        f"L {cx - 224:.1f} {ry + 44:.1f} "
        f"L {cx - 194:.1f} {ry + 50:.1f} "
        f"L {cx - 216:.1f} {ry + 74:.1f} "
        f"L {cx - 142:.1f} {ry + 62:.1f} "
        f"L {cx - 142:.1f} {ry + 16:.1f} Z"
    )
    right_tail = (
        f"M {cx + 196:.1f} {ry + 12:.1f} "
        f"L {cx + 224:.1f} {ry + 44:.1f} "
        f"L {cx + 194:.1f} {ry + 50:.1f} "
        f"L {cx + 216:.1f} {ry + 74:.1f} "
        f"L {cx + 142:.1f} {ry + 62:.1f} "
        f"L {cx + 142:.1f} {ry + 16:.1f} Z"
    )
    left_fold = f"M {cx - 178:.1f} {ry + 28:.1f} L {cx - 142:.1f} {ry + 48:.1f} L {cx - 142:.1f} {ry + 16:.1f} Z"
    right_fold = f"M {cx + 178:.1f} {ry + 28:.1f} L {cx + 142:.1f} {ry + 48:.1f} L {cx + 142:.1f} {ry + 16:.1f} Z"
    front = (
        f"M {cx - 178:.1f} {ry - 6:.1f} "
        f"Q {cx:.1f} {ry - 34:.1f} {cx + 178:.1f} {ry - 6:.1f} "
        f"L {cx + 178:.1f} {ry + 42:.1f} "
        f"Q {cx:.1f} {ry + 14:.1f} {cx - 178:.1f} {ry + 42:.1f} Z"
    )
    trim_top = f"M {cx - 172:.1f} {ry:.1f} Q {cx:.1f} {ry - 27:.1f} {cx + 172:.1f} {ry:.1f}"
    trim_bot = f"M {cx - 172:.1f} {ry + 36:.1f} Q {cx:.1f} {ry + 9:.1f} {cx + 172:.1f} {ry + 36:.1f}"
    return (
        f'<g filter="url(#reliefShadow)">'
        f'<path d="{left_tail}" fill="url(#ribbonGrad)" stroke="{m_lo}" stroke-width="2.2" stroke-linejoin="round"/>'
        f'<path d="{right_tail}" fill="url(#ribbonGrad)" stroke="{m_lo}" stroke-width="2.2" stroke-linejoin="round"/>'
        f'<path d="{left_fold}" fill="{m_lo}" fill-opacity="0.82"/>'
        f'<path d="{right_fold}" fill="{m_lo}" fill-opacity="0.82"/>'
        f'<path d="{front}" fill="url(#ribbonGrad)" stroke="url(#metalGrad)" stroke-width="3.6" stroke-linejoin="round"/>'
        f'<path d="{trim_top}" fill="none" stroke="{m_hi}" stroke-width="1.3" stroke-opacity="0.78"/>'
        f'<path d="{trim_bot}" fill="none" stroke="{m_hi}" stroke-width="1.3" stroke-opacity="0.78"/>'
        f"</g>"
    )


def _embed_custom_svg_charge(svg_path: str, cx: float, cy: float, r: float) -> str:
    """Embed a custom external SVG file as a data-URI <image> (Chromium) or inline scaled <g>."""
    with open(svg_path, encoding="utf-8") as fh:
        raw = fh.read()
    b64 = base64.b64encode(raw.encode("utf-8")).decode("ascii")
    box = r * 1.72
    return (
        f'<image x="{cx - box * 0.5:.1f}" y="{cy - box * 0.5:.1f}" '
        f'width="{box:.1f}" height="{box:.1f}" preserveAspectRatio="xMidYMid meet" '
        f'href="data:image/svg+xml;base64,{b64}" filter="url(#innerGlow)"/>'
    )


# --------------------------------------------------------------------------- Public SVG Composer
def build_emblem_svg(
    recipe: dict[str, Any],
    tier: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Compile an emblem recipe + optional tier into `(svg_text, resolved_palette)` on a 512x512 canvas."""
    backing = str(recipe.get("backing") or "shield").strip().lower()
    if backing not in BACKINGS:
        raise ValueError(f"Unknown backing '{backing}' (expected one of {', '.join(BACKINGS)})")
    border = str(recipe.get("border") or "bevel").strip().lower()
    if border not in BORDERS:
        raise ValueError(f"Unknown border '{border}' (expected one of {', '.join(BORDERS)})")
    charge = str(recipe.get("charge") or "star").strip()
    ribbon = str(recipe.get("ribbon") or "").strip()
    stars_base = int(recipe.get("stars", 0) or 0)
    light_angle = float(recipe.get("light_angle", -45.0))
    seed = int(recipe.get("seed", 7))

    pal = _resolve_palette(recipe.get("color"), recipe.get("accent"), backing, tier)
    stars = min(5, stars_base + (int(pal.get("star_bonus", 0)) if tier and stars_base > 0 else 0))
    if tier and stars_base == 0 and pal.get("rank", 1) >= 3:
        # Escalate rank stars subtly on tier ladders even if recipe didn't pin stars
        stars = min(5, int(pal.get("rank", 1)) - 2)

    cx, cy = 256.0, 248.0 if ribbon else 256.0
    defs = _svg_defs(pal, light_angle)
    layers: list[str] = []

    # Layer 0: Tier-escalated flourishes behind backing
    if tier:
        layers.append(_tier_flourishes_behind(pal, cx, cy))

    # Layer 1: Backing geometry
    back_svg, anchors, charge_r = _backing_svg(backing, pal, cx, cy, seed=seed)
    layers.append(back_svg)

    # Layer 2: Border ornamentation (+ tier cabochon gems)
    layers.append(_border_svg(border, backing, pal, anchors, cx, cy))

    # Layer 3: Built-in vector charge (custom PNG/SVG handled cleanly; SVG embedded or composited post-render)
    charge_lower = charge.lower()
    is_custom_file = os.path.isfile(charge) or charge_lower.endswith((".png", ".svg", ".webp", ".jpg", ".jpeg"))
    if not is_custom_file:
        charge_cy = cy - 12.0 if ribbon else cy
        layers.append(_charge_svg(charge_lower, pal, cx, charge_cy, charge_r * 0.86))

    # Layer 4: Crown finial (high tiers) + Rank stars
    if pal.get("crown_finial") and stars == 0:
        layers.append(_crown_finial_svg(pal, cx, cy - 178.0))
    if stars > 0:
        star_r = 186.0 if backing in ("rosette", "octagon", "wax_seal") else 178.0
        layers.append(_stars_svg(stars, pal, cx, cy + 4.0, radius=star_r))

    # Layer 5: Curved scroll ribbon banner (text composited via typecraft.py post-render for tactile lettering)
    if ribbon:
        layers.append(_ribbon_banner_svg(pal, cx, cy + 128.0))

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">'
        f"{defs}{''.join(layers)}</svg>"
    )
    return svg, pal


# --------------------------------------------------------------------------- Post-render tactile finishing
def _apply_holofoil_sheen(img: Image.Image, strength: float, light_angle: float) -> Image.Image:
    """Add diagonal prismatic iridescent holofoil shimmer on high-luminance metallic highlights."""
    if strength <= 1e-3:
        return img
    arr = np.asarray(img.convert("RGBA"), dtype=np.float32) / 255.0
    h, w = arr.shape[:2]
    rgb = arr[..., :3]
    alpha = arr[..., 3]
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    rad = math.radians(light_angle)
    u = ((xx / max(1.0, w - 1) - 0.5) * math.cos(rad) + (yy / max(1.0, h - 1) - 0.5) * math.sin(rad))
    phase = u * 9.5
    irid = np.stack([
        0.5 + 0.5 * np.sin(phase),
        0.5 + 0.5 * np.sin(phase + 2.094),
        0.5 + 0.5 * np.sin(phase + 4.188),
    ], axis=-1)
    band = np.exp(-((u - 0.08) ** 2) / 0.12) + 0.65 * np.exp(-((u + 0.26) ** 2) / 0.08)
    mask = np.clip((luma - 0.32) / 0.68, 0.0, 1.0) * (alpha > 0.15)
    add = irid * (band * mask * strength * 0.48)[..., None]
    out_rgb = np.clip(rgb + add, 0.0, 1.0)
    merged = np.concatenate([out_rgb, alpha[..., None]], axis=-1)
    return Image.fromarray((merged * 255.0 + 0.5).astype(np.uint8), "RGBA")


def _apply_specular_and_shadow(img: Image.Image, specular_boost: float, light_angle: float) -> Image.Image:
    """Enhance metallic catch-light bloom & add a clean soft contact drop shadow."""
    rgba = img.convert("RGBA")
    arr = np.asarray(rgba, dtype=np.float32) / 255.0
    rgb = arr[..., :3]
    alpha = arr[..., 3]

    if specular_boost > 1e-3:
        luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
        hi = np.clip((luma - 0.68) / 0.32, 0.0, 1.0) * alpha
        glow = ndimage.gaussian_filter(hi, sigma=max(1.2, rgba.width / 128.0))
        rgb = np.clip(rgb + (glow * specular_boost * 0.45)[..., None], 0.0, 1.0)
        rgba = Image.fromarray(
            (np.concatenate([rgb, alpha[..., None]], axis=-1) * 255.0 + 0.5).astype(np.uint8),
            "RGBA",
        )

    # Soft directional drop shadow behind badge
    rad = math.radians(light_angle - 90.0)
    off_x = int(round(-math.cos(rad) * max(2, rgba.width // 64)))
    off_y = int(round(-math.sin(rad) * max(3, rgba.height // 52)))
    a_ch = rgba.getchannel("A")
    sh_a = a_ch.filter(ImageFilter.GaussianBlur(max(2.0, rgba.width / 64.0)))
    sh_a = sh_a.point(lambda v: int(v * 0.48))
    shadow = Image.new("RGBA", rgba.size, (6, 5, 8, 0))
    shadow.putalpha(sh_a)
    shifted = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    shifted.paste(shadow, (off_x, off_y))
    shifted.alpha_composite(rgba)
    return shifted


def _composite_custom_charge(
    base_img: Image.Image,
    charge_path: str,
    ribbon: bool,
    backend: str,
) -> Image.Image:
    """Composite a custom PNG or SVG charge cleanly into the center medallion well."""
    w, h = base_img.size
    box_px = max(16, int(round(min(w, h) * 0.34)))
    cx = w // 2
    cy = int(round(h * (0.455 if ribbon else 0.50)))

    if charge_path.lower().endswith(".svg"):
        with open(charge_path, encoding="utf-8") as fh:
            svg_text = fh.read()
        ch_im, _ = SR.render_svg(svg_text, size=(box_px, box_px), scale=1.0, backend=backend)
    else:
        with Image.open(charge_path) as raw_im:
            ch_im = raw_im.convert("RGBA")
        # Fit preserving aspect ratio
        scale = min(box_px / max(1, ch_im.width), box_px / max(1, ch_im.height))
        nw = max(1, int(round(ch_im.width * scale)))
        nh = max(1, int(round(ch_im.height * scale)))
        ch_im = ch_im.resize((nw, nh), Image.LANCZOS)

    # Subtle engraved drop shadow under custom charge
    sh_a = ch_im.getchannel("A").filter(ImageFilter.GaussianBlur(max(1.5, w / 160.0)))
    sh = Image.new("RGBA", ch_im.size, (5, 4, 6, 0))
    sh.putalpha(sh_a.point(lambda v: int(v * 0.60)))
    out = base_img.copy()
    px = cx - ch_im.width // 2
    py = cy - ch_im.height // 2
    out.alpha_composite(sh, (px, py + max(2, h // 140)))
    out.alpha_composite(ch_im, (px, py))
    return out


def _composite_ribbon_text(
    img: Image.Image,
    text: str,
    pal: dict[str, Any],
    font: str,
    light_angle: float,
    seed: int,
) -> Image.Image:
    """Render curved material lettering via ``typecraft.py`` onto the lower heraldic scroll ribbon."""
    if not text.strip():
        return img
    w, h = img.size
    tc_mat = pal.get("typecraft_material", "cathedral_foil")
    fill_hex = pal.get("metal_hi", "#f6e0a2")
    ink_hex = pal.get("metal_lo", "#1b140c")
    text_up = text.strip().upper()
    # Gentle upward arch matching the ribbon banner's quadratic curve
    arc_deg = min(22.0, max(6.0, len(text_up) * 1.4))
    render_sz = max(36, int(round(h * 0.11)))

    word_im, _meta = TC.render_material(
        text=text_up,
        material=tc_mat,
        font=font,
        size=render_sz,
        fill=fill_hex,
        ink=ink_hex,
        light_angle=light_angle,
        arc=arc_deg,
        lean=0.0,
        track=0.06,
        seed=seed,
    )
    if word_im is None:
        # Fallback to any available system font if requested font isn't cached
        for fb_font in ("Georgia", "Times", "Arial", "GothamBold"):
            word_im, _meta = TC.render_material(
                text=text_up,
                material=tc_mat,
                font=fb_font,
                size=render_sz,
                fill=fill_hex,
                ink=ink_hex,
                light_angle=light_angle,
                arc=arc_deg,
                lean=0.0,
                track=0.06,
                seed=seed,
            )
            if word_im is not None:
                break

    if word_im is None:
        # Last-resort PIL default draw (guarantees zero crash in minimal CI environments)
        tmp = Image.new("RGBA", (int(w * 0.64), int(h * 0.12)), (0, 0, 0, 0))
        dr = ImageDraw.Draw(tmp)
        fnt = ImageFont.load_default()
        dr.text((tmp.width // 2, tmp.height // 2), text_up, fill=_hex_rgb(fill_hex) + (255,), anchor="mm", font=fnt)
        word_im = tmp

    # Fit inside the front scroll ribbon span (width <= 58% of badge, height <= 8.5% of badge)
    max_w = int(round(w * 0.56))
    max_h = int(round(h * 0.082))
    sc = min(max_w / max(1, word_im.width), max_h / max(1, word_im.height))
    nw = max(1, int(round(word_im.width * sc)))
    nh = max(1, int(round(word_im.height * sc)))
    word_fit = word_im.resize((nw, nh), Image.LANCZOS)

    out = img.copy()
    px = (w - nw) // 2
    py = int(round(h * 0.745)) - nh // 2
    out.alpha_composite(word_fit, (px, py))
    return out


def _finish_emblem(
    raw_img: Image.Image,
    recipe: dict[str, Any],
    pal: dict[str, Any],
    backend: str,
) -> Image.Image:
    """Apply tactile surface finish, custom charge, curved ribbon text, holofoil & shadow."""
    light_angle = float(recipe.get("light_angle", -45.0))
    seed = int(recipe.get("seed", 7))
    ribbon = str(recipe.get("ribbon") or "").strip()
    charge = str(recipe.get("charge") or "star").strip()
    font = str(recipe.get("font") or "Antique")

    img = raw_img.convert("RGBA")
    if not recipe.get("no_surface", False):
        surf_mat = str(recipe.get("surface_material") or pal.get("surface") or "metal")
        surf_str = float(recipe.get("surface_strength", pal.get("surface_strength", 0.58)))
        img = S.apply_surface(img, material=surf_mat, light_angle=light_angle, strength=surf_str, seed=seed)

    if os.path.isfile(charge):
        img = _composite_custom_charge(img, charge, ribbon=bool(ribbon), backend=backend)

    if ribbon:
        img = _composite_ribbon_text(img, ribbon, pal, font=font, light_angle=light_angle, seed=seed)

    img = _apply_holofoil_sheen(img, float(pal.get("holofoil", 0.0)), light_angle=light_angle)
    img = _apply_specular_and_shadow(img, float(pal.get("specular_boost", 0.1)), light_angle=light_angle)
    return img


def render_emblem(
    recipe: dict[str, Any],
    size: int = 512,
    tier: str | None = None,
    backend: str = "auto",
    *,
    engine: str = "svg",
    samples: int = 48,
    world_env: str | None = None,
    master_engine: str = "auto",
    models_dir: str | None = None,
    no_upscale: bool = False,
) -> tuple[Image.Image, dict[str, Any]]:
    """Render a single emblem RGBA PIL Image and return `(image, metadata)`."""
    eng = (engine or "svg").strip().lower()
    if eng == "auto":
        eng = resolve_auto_engine(models_dir=models_dir)
    if eng == "cycles":
        return render_emblem_cycles(recipe, size=size, tier=tier, samples=samples, world_env=world_env, backend=backend)
    if eng == "hybrid":
        return render_emblem_hybrid(
            recipe,
            size=size,
            tier=tier,
            master_engine=master_engine,
            models_dir=models_dir,
            no_upscale=no_upscale,
            backend=backend,
        )
    if eng != "svg":
        raise ValueError(f"Unknown emblem engine '{engine}' (expected one of {', '.join(ENGINES)})")

    svg_text, pal = build_emblem_svg(recipe, tier=tier)
    scale = float(size) / 512.0
    raw_im, info = SR.render_svg(svg_text, size=(512, 512), scale=scale, backend=backend)
    if raw_im.size != (size, size):
        raw_im = raw_im.resize((size, size), Image.LANCZOS)
    final = _finish_emblem(raw_im, recipe, pal, backend=info["backend"])
    meta = {
        "engine": "svg",
        "tier": tier,
        "backend": info["backend"],
        "browser": info.get("browser"),
        "size": [final.width, final.height],
        "palette": {
            "metal": pal["metal"],
            "enamel": pal["enamel"],
            "accent": pal["accent"],
            "surface": pal["surface"],
        },
    }
    return final, meta


def render_emblem_tiers(
    recipe: dict[str, Any],
    tiers: list[str],
    size: int = 512,
    backend: str = "auto",
    *,
    engine: str = "svg",
    samples: int = 48,
    world_env: str | None = None,
    master_engine: str = "auto",
    models_dir: str | None = None,
    no_upscale: bool = False,
) -> tuple[dict[str, Image.Image], Image.Image, dict[str, Any]]:
    """Render an escalating rank ladder of emblems + a gallery contact sheet."""
    cleaned_tiers = [t.strip().lower() for t in tiers if t.strip()]
    if not cleaned_tiers:
        raise ValueError("tiers list cannot be empty")

    eng = (engine or "svg").strip().lower()
    if eng == "auto":
        eng = resolve_auto_engine(models_dir=models_dir)
    if eng == "cycles":
        return render_emblem_tiers_cycles(
            recipe, tiers=cleaned_tiers, size=size, samples=samples, world_env=world_env, backend=backend
        )
    if eng == "hybrid":
        return render_emblem_tiers_hybrid(
            recipe,
            tiers=cleaned_tiers,
            size=size,
            master_engine=master_engine,
            models_dir=models_dir,
            no_upscale=no_upscale,
            backend=backend,
        )
    if eng != "svg":
        raise ValueError(f"Unknown emblem engine '{engine}' (expected one of {', '.join(ENGINES)})")

    svgs: list[tuple[str, tuple[int, int]]] = []
    pals: list[dict[str, Any]] = []
    for t in cleaned_tiers:
        svg_text, pal = build_emblem_svg(recipe, tier=t)
        svgs.append((svg_text, (512, 512)))
        pals.append(pal)

    scale = float(size) / 512.0
    rendered = SR.render_svg_batch(svgs, scale=scale, backend=backend)

    tier_images: dict[str, Image.Image] = {}
    backend_used = "python"
    browser_used = None
    for t, pal, (raw_im, info) in zip(cleaned_tiers, pals, rendered):
        backend_used = info["backend"]
        browser_used = info.get("browser")
        if raw_im.size != (size, size):
            raw_im = raw_im.resize((size, size), Image.LANCZOS)
        tier_images[t] = _finish_emblem(raw_im, recipe, pal, backend=backend_used)

    sheet = build_tier_contact_sheet(tier_images)
    meta = {
        "engine": "svg",
        "tiers": cleaned_tiers,
        "backend": backend_used,
        "browser": browser_used,
        "size": [size, size],
        "contact_sheet_size": [sheet.width, sheet.height],
    }
    return tier_images, sheet, meta


# --------------------------------------------------------------------------- v11 AAA Prompt, Blueprint & Capability Helpers
_BACKING_PROMPTS: dict[str, str] = {
    "shield": "Gothic heater shield heraldic crest with stepped armored bevel frame and recessed enameled inner field",
    "rosette": "16-lobe scalloped medieval rosette medallion with fluted metallic petals and raised inner bezel",
    "octagon": "precision chamfered architectural octagonal crest with stepped beveled metal rim and enameled well",
    "wax_seal": "thick organic molten crimson sealing wax stamp with raised poured wax collar and pressed royal relief",
    "wreath": "braided sculpted metallic laurel wreath encircling a beveled circular central medallion",
    "wings": "swept layered feathered metallic wings flanking an armored central boss shield",
}

_BORDER_PROMPTS: dict[str, str] = {
    "riveted": "physical chamfered armor rivets studded around the beveled bezel rim",
    "filigree": "intricate carved baroque metallic scrollwork filigree hugging the rim",
    "rope": "braided twisted metallic cable molding framing the border",
    "bevel": "razor-crisp stepped double-chamfered metallic rim catching specular highlights",
}

_CHARGE_PROMPTS: dict[str, str] = {
    "sword": "raised 3D double-edged fullered broadsword centerpiece with curved quillon crossguard and jeweled hilt",
    "star": "sculpted 8-pointed faceted martial star centerpiece with raised beveled pyramid ridges and central gemstone",
    "crown": "sculpted imperial jeweled crown centerpiece with arched spiked spires and velvet cap relief",
    "skull": "sculpted chiseled relief heraldic skull centerpiece with deep brow ridge and recessed sockets",
    "rose": "layered 3D cupped Tudor heraldic rose centerpiece with pointed sepals and jeweled center boss",
    "compass": "precision sculpted celestial astrolabe compass rose with degree ring and faceted cardinal needles",
}

_TIER_MASTER_CUES: dict[str, str] = {
    "bronze": "weathered hammered dark bronze and scarred iron metalwork, deep umber enamel, subtle verdigris patina in crevices, humble matte finish, no wings",
    "silver": "brushed cold forged silver and blued steel metalwork, deep royal navy enamel well, inlaid silver rivets, two small faceted sapphire gems, crisp cool rim light",
    "gold": "royal hammered forged gold relief, deep crimson lacquer enamel well, four prong-set glowing ruby gemstones, sculpted golden laurel branches curving cleanly around both sides",
    "platinum": "luminous brushed platinum and pale silver-gold filigree, deep midnight sapphire enamel, six glowing aquamarine crystal gems, swept sculpted silver metallic wings and laurel accents, crown finial atop",
    "crimson": "blackened volcanic forged iron and lacquered blood-crimson enamel, glowing molten ember veins in crevices, six glowing crimson ruby crystals, sharp swept blackened-crimson steel wings and gold laurels, dark crown finial atop",
    "mythic": "celestial hammered gold and dark obsidian filigree, cosmic deep indigo enamel, eight radiant prismatic amethyst and cyan faceted gemstones, sweeping layered golden feathered wings and royal laurels, jeweled imperial crown finial atop, ethereal gold-cyan rim aura",
}

_TIER_EVOLUTION_INSTRUCTIONS: dict[str, str] = {
    "bronze": (
        "Keep the exact emblem crest silhouette, proportions, central charge, and centered pure black background. "
        "Transform the metalwork into weathered hammered dark bronze and scarred matte iron with subtle verdigris patina "
        "in the recesses, dark umber enamel well, no gemstones, no wings, no laurels, dramatic studio rim light, no text, "
        "AAA game rank emblem craft."
    ),
    "silver": (
        "Keep the exact emblem crest silhouette, proportions, central charge, and centered pure black background. "
        "Upgrade the metalwork to brushed cold forged silver and blued steel with deep royal navy enamel well, "
        "fine inlaid silver filigree rivets, and two faceted glowing sapphire gemstones seated in metal prongs on the bezel, "
        "crisp cool studio rim light, no text, AAA game rank emblem craft."
    ),
    "gold": (
        "Keep the exact emblem crest silhouette, proportions, central charge, and centered pure black background. "
        "Elevate the crest into royal hammered forged gold relief with deep crimson enamel well, four prong-set glowing "
        "ruby cabochon gemstones around the bezel, and sculpted golden metallic laurel branches curving gracefully up both outer flanks, "
        "dramatic warm studio rim light, no text, AAA game rank emblem craft."
    ),
    "platinum": (
        "Keep the exact emblem crest silhouette, proportions, central charge, and centered pure black background. "
        "Transform into luminous brushed platinum and pale champagne-silver filigree with deep midnight sapphire enamel, "
        "six faceted glowing aquamarine crystals in bezel prongs, swept sculpted platinum metallic wings and laurel accents flanking the sides, "
        "and a miniature imperial crown finial atop the crest, crisp studio rim light, no text, AAA game rank emblem craft."
    ),
    "crimson": (
        "Keep the exact emblem crest silhouette, proportions, central charge, and centered pure black background. "
        "Reforge into blackened volcanic iron and lacquered blood-crimson enamel with glowing molten ember veins inside the crevices, "
        "six glowing crimson ruby crystals in prongs, sharp swept blackened-crimson steel wings and antique gold laurel accents flanking the sides, "
        "and a dark spiked crown finial atop the crest, dramatic high-contrast rim lighting, no text, AAA game rank emblem craft."
    ),
    "mythic": (
        "Keep the exact emblem crest silhouette, proportions, central charge, and centered pure black background. "
        "Ascend into celestial hammered gold and dark obsidian filigree with cosmic indigo enamel, eight radiant prismatic "
        "amethyst and cyan faceted crystal gems in golden prongs, sweeping layered golden feathered metallic wings and royal laurels "
        "framing both sides, a jeweled imperial crown finial at the crown, and a subtle ethereal gold-cyan arcane rim aura, "
        "dramatic studio rim light, no text, AAA game rank emblem craft."
    ),
}


def check_hybrid_capabilities(models_dir: str | None = None) -> dict[str, Any]:
    """Inspect local Tier 4 model availability for ``--engine hybrid`` (FLUX.2, SDXL+Depth, Qwen, BiRefNet, Real-ESRGAN)."""
    mroot = PAINT.models_root(models_dir)
    flux_ok, flux_missing, _ = PAINT.check_engine_cached("flux", mroot=mroot)
    sdxl_ok, sdxl_missing, _ = PAINT.check_engine_cached("sdxl", mroot=mroot)
    qwen_ok, qwen_missing, _ = PAINT.check_engine_cached("qwen", mroot=mroot)
    birefnet_ok = PAINT._model_present("birefnet", mroot)
    esrgan_ok = PAINT._model_present("realesrgan-x4plus", mroot)

    preferred_master: str | None = None
    if flux_ok:
        preferred_master = "flux"
    elif sdxl_ok:
        preferred_master = "sdxl"
    elif qwen_ok:
        preferred_master = "qwen"

    return {
        "available": preferred_master is not None,
        "preferred_master": preferred_master,
        "flux_available": flux_ok,
        "sdxl_available": sdxl_ok,
        "qwen_available": qwen_ok,
        "birefnet_available": birefnet_ok,
        "esrgan_available": esrgan_ok,
        "models_root": mroot,
        "missing": {
            "flux": flux_missing,
            "sdxl": sdxl_missing,
            "qwen": qwen_missing,
        },
    }


def resolve_auto_engine(models_dir: str | None = None) -> str:
    """Resolve ``--engine auto``: prefer ``hybrid`` if Tier 4 models exist, else ``cycles`` if Blender exists, else ``svg``."""
    caps = check_hybrid_capabilities(models_dir=models_dir)
    if caps["available"]:
        return "hybrid"
    if find_blender() is not None:
        return "cycles"
    return "svg"


def build_master_prompt(
    recipe: dict[str, Any],
    tier: str | None = None,
    pal: dict[str, Any] | None = None,
) -> str:
    """Build rich AAA art-directed heraldry prompt for ``FLUX.2`` / ``SDXL+Depth`` master crest painting."""
    backing = str(recipe.get("backing") or "shield").strip().lower()
    border = str(recipe.get("border") or "bevel").strip().lower()
    charge = str(recipe.get("charge") or "star").strip().lower()
    is_custom = os.path.isfile(charge) or charge.endswith((".png", ".svg", ".webp", ".jpg", ".jpeg"))
    charge_desc = (
        "sculpted heraldic central relief insignia"
        if is_custom
        else _CHARGE_PROMPTS.get(charge, _CHARGE_PROMPTS["star"])
    )
    backing_desc = _BACKING_PROMPTS.get(backing, _BACKING_PROMPTS["shield"])
    border_desc = _BORDER_PROMPTS.get(border, _BORDER_PROMPTS["bevel"])

    tkey = (tier or "").strip().lower()
    if tkey in _TIER_MASTER_CUES:
        mat_desc = _TIER_MASTER_CUES[tkey]
    else:
        resolved = pal or _resolve_palette(recipe.get("color"), recipe.get("accent"), backing, tier)
        mat_desc = (
            f"forged antique metallic relief ({resolved['metal']}) with recessed jewel-enamel inner well ({resolved['enamel']}) "
            f"and polished highlight accents ({resolved['accent']})"
        )

    stars = int(recipe.get("stars", 0) or 0)
    star_clause = f", {stars} sculpted beveled metallic rank stars arched above the top crest" if stars > 0 else ""

    return (
        f"masterpiece hand-painted AAA game rank emblem crest, {backing_desc}, {border_desc}, "
        f"{charge_desc}{star_clause}, {mat_desc}, "
        "sculpted chiseled metal relief, beveled edges, subtle weathered patina, faceted glowing gemstones, "
        "dramatic studio rim light, front orthographic icon composition, centered on pure black background, "
        "no text, no letters, no watermark, Baldur's Gate 3 / League of Legends rank emblem craft"
    )


def build_tier_evolution_prompt(
    tier: str,
    recipe: dict[str, Any],
    pal: dict[str, Any] | None = None,
) -> str:
    """Build structure-preserving ``Qwen-Image-Edit-2511`` material & ornament tier evolution instruction."""
    tkey = tier.strip().lower()
    charge = str(recipe.get("charge") or "star").strip().lower()
    charge_hint = "" if os.path.isfile(charge) else f" Preserve the central {charge} relief emblem cleanly."
    base_inst = _TIER_EVOLUTION_INSTRUCTIONS.get(tkey)
    if base_inst:
        return base_inst + charge_hint
    resolved = pal or _resolve_palette(recipe.get("color"), recipe.get("accent"), str(recipe.get("backing") or "shield"), tkey)
    return (
        "Keep the exact emblem crest silhouette, proportions, central charge, and centered pure black background. "
        f"Transform the emblem finish into {tkey} tier forged metalwork ({resolved['metal']}) with recessed enamel ({resolved['enamel']}), "
        f"accented with {resolved['accent']} highlights and glowing faceted gemstones ({resolved['gem']}), "
        "dramatic studio rim light, no text, AAA game rank emblem craft." + charge_hint
    )


def build_blueprint_guide(
    recipe: dict[str, Any],
    tier: str | None = None,
    size: int = 512,
    backend: str = "python",
) -> Image.Image:
    """Generate an internal high-contrast grayscale depth/silhouette blueprint mask on pure black.

    Used strictly as structural conditioning for ``--engine hybrid`` (never shipped as final art).
    Omits ribbon text so the painter never hallucinates garbled typography.
    """
    guide_recipe = dict(recipe)
    guide_recipe["ribbon"] = ""
    svg_text, _pal = build_emblem_svg(guide_recipe, tier=tier)
    scale = float(size) / 512.0
    raw_im, _ = SR.render_svg(svg_text, size=(512, 512), scale=scale, backend=backend)
    if raw_im.size != (size, size):
        raw_im = raw_im.resize((size, size), Image.LANCZOS)

    rgba = np.asarray(raw_im.convert("RGBA"), dtype=np.float32)
    alpha = rgba[..., 3] / 255.0
    luma = (0.2126 * rgba[..., 0] + 0.7152 * rgba[..., 1] + 0.0722 * rgba[..., 2]) / 255.0
    mask = alpha > 0.15

    if np.any(mask):
        dist = ndimage.distance_transform_edt(mask).astype(np.float32)
        d_norm = np.clip(dist / max(float(dist.max()) * 0.42, 1.0), 0.0, 1.0)
        # Smooth bas-relief height map: bright domed bevel center + crisp relief luminance cue on pure black
        relief = np.where(mask, 0.28 + 0.44 * np.power(d_norm, 0.65) + 0.28 * luma, 0.0)
        relief = ndimage.gaussian_filter(relief, sigma=max(0.6, size / 512.0)) * np.clip(alpha * 1.4, 0.0, 1.0)
    else:
        relief = np.zeros_like(alpha)

    u8 = np.clip(np.round(relief * 255.0), 0, 255).astype(np.uint8)
    return Image.fromarray(np.stack([u8, u8, u8], axis=-1), "RGB")


def _clean_cutout_black_bg(raw_rgb: Image.Image) -> tuple[Image.Image, str]:
    """Run BiRefNet transparent cutout on a black-backed painted crest, with graceful black-key fallback."""
    try:
        rgba, _used = PAINT.apply_cutout(raw_rgb)
        method = "birefnet"
    except Exception:  # noqa: BLE001 — fallback only if BiRefNet is missing in minimal env
        arr = np.asarray(raw_rgb.convert("RGB"), dtype=np.float32) / 255.0
        lum = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
        sat = arr.max(axis=-1) - arr.min(axis=-1)
        fg = np.clip((np.maximum(lum, sat * 0.9) - 0.045) / 0.10, 0.0, 1.0)
        fg = ndimage.binary_fill_holes(fg > 0.35).astype(np.float32)
        fg = ndimage.gaussian_filter(fg, sigma=1.1)
        rgba = raw_rgb.convert("RGBA")
        rgba.putalpha(Image.fromarray(np.clip(fg * 255.0, 0, 255).astype(np.uint8), "L"))
        method = "luma_key_fallback"

    # Subtle edge de-fringe to eliminate pure-black halo pixels along soft alpha boundaries
    arr = np.asarray(rgba, dtype=np.float32) / 255.0
    rgb = arr[..., :3]
    alpha = arr[..., 3]
    # Zero out near-transparent dust and gently tighten feather edge
    alpha = np.where(alpha < 0.06, 0.0, np.clip((alpha - 0.06) / 0.94, 0.0, 1.0))
    rgb = np.where((alpha > 0.01)[..., None], rgb, 0.0)
    out = np.concatenate([np.clip(rgb, 0.0, 1.0), alpha[..., None]], axis=-1)
    return Image.fromarray(np.clip(np.round(out * 255.0), 0, 255).astype(np.uint8), "RGBA"), method


def _render_sculpted_ribbon_plate(
    pal: dict[str, Any],
    size: int,
    light_angle: float,
    seed: int,
    backend: str = "python",
) -> Image.Image:
    """Render a metallic-trimmed sculpted ribbon banner plate for ``hybrid`` crests when ``--ribbon`` is set."""
    defs = _svg_defs(pal, light_angle)
    banner_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">'
        f"{defs}{_ribbon_banner_svg(pal, 256.0, 376.0)}</svg>"
    )
    rib_im, _ = SR.render_svg(banner_svg, size=(512, 512), scale=float(size) / 512.0, backend=backend)
    if rib_im.size != (size, size):
        rib_im = rib_im.resize((size, size), Image.LANCZOS)
    return S.apply_surface(rib_im, material=str(pal.get("surface") or "brass"), light_angle=light_angle, strength=0.48, seed=seed)


def _apply_rim_catchlight(img: Image.Image, accent_hex: str, strength: float, light_angle: float) -> Image.Image:
    """Add a razor-clean directional optical rim catchlight along the upper-key edge of the emblem."""
    if strength <= 1e-4:
        return img
    arr = np.asarray(img.convert("RGBA"), dtype=np.float32) / 255.0
    rgb = arr[..., :3]
    a = arr[..., 3]
    inside = a > 0.12
    if not np.any(inside):
        return img

    dist_in = ndimage.distance_transform_edt(inside).astype(np.float32)
    rim = np.exp(-dist_in / max(1.4, img.width * 0.011)) * a
    # Directional normal gradient pointing toward key light
    gx = ndimage.sobel(a, axis=1)
    gy = ndimage.sobel(a, axis=0)
    ang = math.radians(light_angle - 90.0)
    lx, ly = math.cos(ang), math.sin(ang)
    dir_w = np.clip((gx * lx + gy * ly) * 1.4, 0.0, 1.0)
    catch = ndimage.gaussian_filter(rim * dir_w, sigma=max(0.8, img.width / 256.0))
    acc_rgb = np.array(_hex_rgb(accent_hex, (255, 232, 165)), dtype=np.float32) / 255.0
    tint = 0.55 * acc_rgb + 0.45 * np.array([1.0, 0.98, 0.94], dtype=np.float32)
    out_rgb = np.clip(rgb + catch[..., None] * tint[None, None, :] * float(strength), 0.0, 1.0)
    out_rgb = np.where((a > 1e-4)[..., None], out_rgb, 0.0)
    merged = np.concatenate([out_rgb, a[..., None]], axis=-1)
    return Image.fromarray(np.clip(np.round(merged * 255.0), 0, 255).astype(np.uint8), "RGBA")


def _finish_aaa_emblem(
    raw_rgba: Image.Image,
    recipe: dict[str, Any],
    pal: dict[str, Any],
    *,
    size: int,
    ribbon_drawn_in_3d: bool = False,
    backend: str = "python",
) -> Image.Image:
    """Finish a painted (hybrid) or 3D Cycles emblem with optional custom charge, ``typecraft.py`` ribbon & ``comp.py`` bloom."""
    light_angle = float(recipe.get("light_angle", -45.0))
    seed = int(recipe.get("seed", 7))
    ribbon = str(recipe.get("ribbon") or "").strip()
    charge = str(recipe.get("charge") or "star").strip()
    font = str(recipe.get("font") or "Antique")

    img = raw_rgba.convert("RGBA")
    if img.size != (size, size):
        img = img.resize((size, size), Image.LANCZOS)

    if os.path.isfile(charge):
        img = _composite_custom_charge(img, charge, ribbon=bool(ribbon), backend=backend)

    if ribbon:
        if not ribbon_drawn_in_3d:
            plate = _render_sculpted_ribbon_plate(pal, size=size, light_angle=light_angle, seed=seed, backend=backend)
            img = img.copy()
            img.alpha_composite(plate)
        img = _composite_ribbon_text(img, ribbon, pal, font=font, light_angle=light_angle, seed=seed)

    # Tier-calibrated comp.py optical bloom + directional rim catchlight + soft cast shadow
    rank = int(pal.get("rank", 2))
    bloom_strength = {1: 0.14, 2: 0.20, 3: 0.28, 4: 0.36, 5: 0.44}.get(rank, 0.24)
    bloom_rad = max(6.0, size * 0.028)
    bloom_thr = 0.72 if rank <= 3 else 0.64

    img = _apply_rim_catchlight(img, pal.get("accent", "#ffdf78"), strength=0.20 + 0.05 * rank, light_angle=light_angle)
    img = COMP.apply_optical_bloom(
        img,
        strength=bloom_strength,
        radius=bloom_rad,
        threshold=bloom_thr,
        halation=0.14 if rank >= 3 else 0.06,
        preserve_alpha=True,
    )
    if float(pal.get("holofoil", 0.0)) > 0.15:
        img = _apply_holofoil_sheen(img, float(pal["holofoil"]) * 0.45, light_angle=light_angle)

    # Subtle contact + cast shadow via comp.py while keeping outer corners strictly transparent
    img = COMP.apply_cast_shadow(
        img,
        None,
        angle=light_angle,
        distance=max(3.0, size * 0.014),
        blur=max(5.0, size * 0.024),
        opacity=0.42,
    )
    return img


# --------------------------------------------------------------------------- Engine 1: Blender Cycles 3D Relief
def _invoke_emblem_blender(
    recipe: dict[str, Any],
    pal: dict[str, Any],
    tier: str | None,
    size: int,
    samples: int,
    world_env: str | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    blender = find_blender()
    if not blender:
        raise RuntimeError("emblem --engine cycles requires Blender (set KIT_BLENDER or install Blender 4.x/5.x)")

    script_path = os.path.join(HERE, "emblem_blender.py")
    if not os.path.isfile(script_path):
        raise FileNotFoundError(f"emblem_blender.py not found at {script_path}")

    stars_base = int(recipe.get("stars", 0) or 0)
    stars = min(5, stars_base + (int(pal.get("star_bonus", 0)) if tier and stars_base > 0 else 0))
    if tier and stars_base == 0 and int(pal.get("rank", 1)) >= 3:
        stars = min(5, int(pal.get("rank", 1)) - 2)

    charge = str(recipe.get("charge") or "star").strip()
    is_custom_file = os.path.isfile(charge) or charge.lower().endswith((".png", ".svg", ".webp", ".jpg", ".jpeg"))
    ribbon = str(recipe.get("ribbon") or "").strip()

    tmp_dir = tempfile.mkdtemp(prefix="parallax_emblem_cycles_")
    try:
        out_png = os.path.join(tmp_dir, "cycles_raw.png")
        meta_json = os.path.join(tmp_dir, "cycles_meta.json")
        job_json = os.path.join(tmp_dir, "job.json")
        job = {
            "out": out_png,
            "meta_out": meta_json,
            "backing": str(recipe.get("backing") or "shield").strip().lower(),
            "border": str(recipe.get("border") or "bevel").strip().lower(),
            "charge": charge.lower() if not is_custom_file else "star",
            "custom_charge": is_custom_file,
            "tier": tier,
            "palette": pal,
            "stars": stars,
            "has_ribbon": bool(ribbon),
            "size": int(size),
            "samples": max(4, int(samples)),
            "light_angle": float(recipe.get("light_angle", -45.0)),
            "seed": int(recipe.get("seed", 7)),
            "world_env": world_env,
        }
        with open(job_json, "w", encoding="utf-8") as fh:
            json.dump(job, fh, indent=1)

        cmd = [
            blender,
            "-b",
            "--factory-startup",
            "--python-exit-code",
            "2",
            "-P",
            script_path,
            "--",
            "--job",
            job_json,
        ]
        res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0 or not os.path.isfile(out_png):
            tail = (res.stdout or "")[-500:] + "\n" + (res.stderr or "")[-500:]
            raise RuntimeError(f"emblem_blender.py failed (exit {res.returncode}): {tail.strip()}")

        with Image.open(out_png) as raw_im:
            loaded = raw_im.convert("RGBA")
        bl_meta: dict[str, Any] = {}
        if os.path.isfile(meta_json):
            with open(meta_json, encoding="utf-8") as fh:
                bl_meta = json.load(fh)
        return loaded, bl_meta
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_emblem_cycles(
    recipe: dict[str, Any],
    size: int = 512,
    tier: str | None = None,
    samples: int = 48,
    world_env: str | None = None,
    backend: str = "python",
) -> tuple[Image.Image, dict[str, Any]]:
    """Render a sculpted 3D Cycles relief emblem + ``typecraft.py`` ribbon + ``comp.py`` optical bloom."""
    backing = str(recipe.get("backing") or "shield").strip().lower()
    if backing not in BACKINGS:
        raise ValueError(f"Unknown backing '{backing}' (expected one of {', '.join(BACKINGS)})")
    border = str(recipe.get("border") or "bevel").strip().lower()
    if border not in BORDERS:
        raise ValueError(f"Unknown border '{border}' (expected one of {', '.join(BORDERS)})")

    pal = _resolve_palette(recipe.get("color"), recipe.get("accent"), backing, tier)
    raw_im, bl_meta = _invoke_emblem_blender(recipe, pal, tier=tier, size=size, samples=samples, world_env=world_env)
    final = _finish_aaa_emblem(raw_im, recipe, pal, size=size, ribbon_drawn_in_3d=True, backend=backend)
    meta = {
        "engine": "cycles",
        "tier": tier,
        "backend": "blender_cycles",
        "browser": None,
        "samples": int(samples),
        "mesh_count": bl_meta.get("mesh_count"),
        "triangle_count": bl_meta.get("triangle_count"),
        "render_seconds": bl_meta.get("render_seconds"),
        "size": [final.width, final.height],
        "palette": {
            "metal": pal["metal"],
            "enamel": pal["enamel"],
            "accent": pal["accent"],
            "surface": pal["surface"],
        },
    }
    return final, meta


def render_emblem_tiers_cycles(
    recipe: dict[str, Any],
    tiers: list[str],
    size: int = 512,
    samples: int = 48,
    world_env: str | None = None,
    backend: str = "python",
) -> tuple[dict[str, Image.Image], Image.Image, dict[str, Any]]:
    """Render a multi-tier 3D Cycles sculpted rank ladder + gallery contact sheet."""
    cleaned = [t.strip().lower() for t in tiers if t.strip()]
    tier_images: dict[str, Image.Image] = {}
    per_tier_meta: dict[str, Any] = {}
    for t in cleaned:
        im, tm = render_emblem_cycles(
            recipe, size=size, tier=t, samples=samples, world_env=world_env, backend=backend
        )
        tier_images[t] = im
        per_tier_meta[t] = {
            "mesh_count": tm.get("mesh_count"),
            "triangle_count": tm.get("triangle_count"),
            "render_seconds": tm.get("render_seconds"),
        }
    sheet = build_tier_contact_sheet(tier_images)
    meta = {
        "engine": "cycles",
        "tiers": cleaned,
        "backend": "blender_cycles",
        "browser": None,
        "samples": int(samples),
        "per_tier": per_tier_meta,
        "size": [size, size],
        "contact_sheet_size": [sheet.width, sheet.height],
    }
    return tier_images, sheet, meta


# --------------------------------------------------------------------------- Engine 2: Hybrid Painted Master + Qwen Tier Evolution
def _select_master_painter(master_engine: str, models_dir: str | None = None) -> tuple[str, dict[str, Any]]:
    caps = check_hybrid_capabilities(models_dir=models_dir)
    req = (master_engine or "auto").strip().lower()
    if req == "auto":
        chosen = caps["preferred_master"] or "flux"
    else:
        chosen = req
    return chosen, caps


def _paint_master_crest(
    blueprint_img: Image.Image,
    prompt: str,
    master_painter: str,
    seed: int,
    paint_size: int,
    tmp_dir: str,
    models_dir: str | None = None,
) -> Image.Image:
    """Paint the AAA master emblem crest via ``kit/ui/paint.py`` conditioned on the internal silhouette blueprint."""
    bp_path = os.path.join(tmp_dir, "blueprint_guide.png")
    blueprint_img.save(bp_path)
    art_tmp = os.path.join(tmp_dir, "paint_art")
    os.makedirs(art_tmp, exist_ok=True)
    res = PAINT.paint_piece(
        target="_emblem_tmp/master",
        prompt=prompt,
        layout_path=bp_path,
        engine=master_painter,
        candidates=1,
        seed=seed,
        strength=0.72,
        cutout=False,
        upscale=False,
        size=max(768, int(paint_size)),
        dry_run=False,
        art_root=art_tmp,
        models_dir=models_dir,
        use_siglip=False,
    )
    if res.get("status") != "pass":
        raise RuntimeError(res.get("summary") or f"paint.py ({master_painter}) failed")
    out_p = res["out"]
    with Image.open(out_p) as im:
        return im.convert("RGB")


def _evolve_tier_with_qwen(
    master_rgb: Image.Image,
    instruction: str,
    seed: int,
    res_px: int,
    tmp_dir: str,
    tier_name: str,
) -> Image.Image:
    """Evolve a painted master emblem into a specific rank tier via structure-locked ``kit/gen/qwen_edit.py``."""
    qwen_script = os.path.join(KIT, "gen", "qwen_edit.py")
    src_path = os.path.join(tmp_dir, "master_src.png")
    if not os.path.isfile(src_path):
        master_rgb.convert("RGB").save(src_path)
    out_png = os.path.join(tmp_dir, f"qwen_tier_{tier_name}.png")
    cmd = [
        sys.executable,
        qwen_script,
        "edit",
        src_path,
        "--prompt",
        instruction,
        "--seed",
        str(seed),
        "--res",
        str(max(512, int(res_px))),
        "-o",
        out_png,
    ]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not os.path.isfile(out_png):
        tail = (proc.stdout or "")[-400:] + " " + (proc.stderr or "")[-400:]
        raise RuntimeError(f"qwen_edit.py ({tier_name}) failed (exit {proc.returncode}): {tail.strip()}")
    with Image.open(out_png) as im:
        return im.convert("RGB")


def _postprocess_painted_crest(
    raw_rgb: Image.Image,
    recipe: dict[str, Any],
    pal: dict[str, Any],
    *,
    size: int,
    no_upscale: bool = False,
    backend: str = "python",
) -> tuple[Image.Image, dict[str, Any]]:
    """Run BiRefNet cutout -> Real-ESRGAN x4plus upscale -> sculpted ribbon + ``typecraft.py`` + ``comp.py`` bloom."""
    cut_rgba, cutout_method = _clean_cutout_black_bg(raw_rgb)
    upscaled = False
    if not no_upscale:
        try:
            up_im, _up_info = PAINT.apply_upscale(cut_rgba, factor=2)
            cut_rgba = up_im.convert("RGBA")
            upscaled = True
        except Exception:  # noqa: BLE001 — graceful fallback if Real-ESRGAN missing
            upscaled = False
    final = _finish_aaa_emblem(cut_rgba, recipe, pal, size=size, ribbon_drawn_in_3d=False, backend=backend)
    return final, {"cutout": cutout_method, "upscaled": upscaled}


def render_emblem_hybrid(
    recipe: dict[str, Any],
    size: int = 512,
    tier: str | None = None,
    master_engine: str = "auto",
    models_dir: str | None = None,
    no_upscale: bool = False,
    backend: str = "python",
) -> tuple[Image.Image, dict[str, Any]]:
    """Paint a single AAA emblem via internal blueprint -> ``FLUX.2``/``SDXL`` -> ``BiRefNet`` -> ``Real-ESRGAN`` -> ``comp.py``."""
    backing = str(recipe.get("backing") or "shield").strip().lower()
    pal = _resolve_palette(recipe.get("color"), recipe.get("accent"), backing, tier)
    painter, caps = _select_master_painter(master_engine, models_dir=models_dir)
    if not caps["available"]:
        raise RuntimeError(
            "emblem --engine hybrid requires cached flux2-klein-4b, sdxl-base-1.0+controlnet-depth-sdxl, or qwen-image-edit"
        )

    prompt = build_master_prompt(recipe, tier=tier, pal=pal)
    blueprint = build_blueprint_guide(recipe, tier=tier, size=max(512, size), backend=backend)
    tmp_dir = tempfile.mkdtemp(prefix="parallax_emblem_hybrid_")
    try:
        raw_rgb = _paint_master_crest(
            blueprint,
            prompt=prompt,
            master_painter=painter,
            seed=int(recipe.get("seed", 7)),
            paint_size=max(768, size),
            tmp_dir=tmp_dir,
            models_dir=models_dir,
        )
        final, pp = _postprocess_painted_crest(
            raw_rgb, recipe, pal, size=size, no_upscale=no_upscale, backend=backend
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    meta = {
        "engine": "hybrid",
        "tier": tier,
        "backend": f"hybrid:{painter}",
        "master_engine": painter,
        "browser": None,
        "master_prompt": prompt,
        "cutout": pp["cutout"],
        "upscaled": pp["upscaled"],
        "size": [final.width, final.height],
        "palette": {
            "metal": pal["metal"],
            "enamel": pal["enamel"],
            "accent": pal["accent"],
            "surface": pal["surface"],
        },
    }
    return final, meta


def render_emblem_tiers_hybrid(
    recipe: dict[str, Any],
    tiers: list[str],
    size: int = 512,
    master_engine: str = "auto",
    models_dir: str | None = None,
    no_upscale: bool = False,
    backend: str = "python",
) -> tuple[dict[str, Image.Image], Image.Image, dict[str, Any]]:
    """Paint one sculpted AAA master crest, then evolve every tier cohesively via ``Qwen-Image-Edit-2511``."""
    cleaned = [t.strip().lower() for t in tiers if t.strip()]
    if not cleaned:
        raise ValueError("tiers list cannot be empty")
    if len(cleaned) == 1:
        im, m = render_emblem_hybrid(
            recipe,
            size=size,
            tier=cleaned[0],
            master_engine=master_engine,
            models_dir=models_dir,
            no_upscale=no_upscale,
            backend=backend,
        )
        imgs = {cleaned[0]: im}
        sheet = build_tier_contact_sheet(imgs)
        return imgs, sheet, {
            "engine": "hybrid",
            "tiers": cleaned,
            "backend": m["backend"],
            "master_engine": m["master_engine"],
            "tier_evolver": None,
            "browser": None,
            "master_prompt": m["master_prompt"],
            "tier_prompts": {cleaned[0]: m["master_prompt"]},
            "size": [size, size],
            "contact_sheet_size": [sheet.width, sheet.height],
        }

    backing = str(recipe.get("backing") or "shield").strip().lower()
    painter, caps = _select_master_painter(master_engine, models_dir=models_dir)
    if not caps["available"]:
        raise RuntimeError(
            "emblem --engine hybrid requires cached flux2-klein-4b or sdxl-base-1.0+controlnet-depth-sdxl"
        )
    if not caps["qwen_available"]:
        raise RuntimeError(
            "emblem --engine hybrid --tiers requires cached qwen-image-edit + sd-cpp (lune run kit vision setup qwen-image-edit sd-cpp)"
        )

    # Anchor master silhouette on a neutral/silver sculpted base so Qwen evolves downward (bronze) & upward (gold/crimson/mythic)
    master_tier = "silver" if "silver" in cleaned else cleaned[0]
    master_pal = _resolve_palette(recipe.get("color"), recipe.get("accent"), backing, master_tier)
    master_prompt = build_master_prompt(recipe, tier=master_tier, pal=master_pal)
    blueprint = build_blueprint_guide(recipe, tier=None, size=max(512, size), backend=backend)
    seed_base = int(recipe.get("seed", 7))

    tier_images: dict[str, Image.Image] = {}
    tier_prompts: dict[str, str] = {}
    tier_pp: dict[str, Any] = {}

    tmp_dir = tempfile.mkdtemp(prefix="parallax_emblem_hybrid_tiers_")
    try:
        master_rgb = _paint_master_crest(
            blueprint,
            prompt=master_prompt,
            master_painter=painter,
            seed=seed_base,
            paint_size=max(768, size),
            tmp_dir=tmp_dir,
            models_dir=models_dir,
        )
        for idx, tname in enumerate(cleaned):
            tpal = _resolve_palette(recipe.get("color"), recipe.get("accent"), backing, tname)
            tprompt = build_tier_evolution_prompt(tname, recipe, pal=tpal)
            tier_prompts[tname] = tprompt
            evolved_rgb = _evolve_tier_with_qwen(
                master_rgb,
                instruction=tprompt,
                seed=seed_base + idx + 1,
                res_px=max(768, size),
                tmp_dir=tmp_dir,
                tier_name=tname,
            )
            final_im, pp = _postprocess_painted_crest(
                evolved_rgb, recipe, tpal, size=size, no_upscale=no_upscale, backend=backend
            )
            tier_images[tname] = final_im
            tier_pp[tname] = pp
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    sheet = build_tier_contact_sheet(tier_images)
    meta = {
        "engine": "hybrid",
        "tiers": cleaned,
        "backend": f"hybrid:{painter}+qwen_edit",
        "master_engine": painter,
        "master_tier": master_tier,
        "tier_evolver": "qwen-image-edit-2511",
        "browser": None,
        "master_prompt": master_prompt,
        "tier_prompts": tier_prompts,
        "postprocess": tier_pp,
        "size": [size, size],
        "contact_sheet_size": [sheet.width, sheet.height],
    }
    return tier_images, sheet, meta


def plan_emblem_dry_run(
    ident: str,
    piece: str,
    recipe: dict[str, Any],
    *,
    engine: str,
    tiers: list[str],
    size: int,
    samples: int,
    master_engine: str,
    out_dir: str,
    recipe_src: str | None = None,
    models_dir: str | None = None,
    no_upscale: bool = False,
) -> dict[str, Any]:
    """Validate blueprint generation, prompts, tier evolution wiring, cache state & sidecar schema without running GPU/Blender."""
    backing = str(recipe.get("backing") or "shield").strip().lower()
    if backing not in BACKINGS:
        raise ValueError(f"Unknown backing '{backing}' (expected one of {', '.join(BACKINGS)})")
    border = str(recipe.get("border") or "bevel").strip().lower()
    if border not in BORDERS:
        raise ValueError(f"Unknown border '{border}' (expected one of {', '.join(BORDERS)})")

    sidecar_path = os.path.join(out_dir, f"{piece}.emblem.json")
    blueprint = build_blueprint_guide(recipe, tier=None, size=min(256, max(128, size)), backend="python")
    bp_arr = np.asarray(blueprint, dtype=np.float32)
    bp_cov = round(float((bp_arr[..., 0] > 16).mean()), 4)

    caps = check_hybrid_capabilities(models_dir=models_dir)
    painter, _ = _select_master_painter(master_engine, models_dir=models_dir)
    blender_bin = find_blender()

    master_tier = ("silver" if "silver" in tiers else tiers[0]) if tiers else None
    master_pal = _resolve_palette(recipe.get("color"), recipe.get("accent"), backing, master_tier)
    master_prompt = build_master_prompt(recipe, tier=master_tier, pal=master_pal)
    tier_prompts = {
        t: build_tier_evolution_prompt(t, recipe, pal=_resolve_palette(recipe.get("color"), recipe.get("accent"), backing, t))
        for t in tiers
    }

    tier_files = {t: f"{piece}_{t}.png" for t in tiers}
    planned_sidecar: dict[str, Any] = {
        "schema": 1,
        "route": "emblem",
        "engine": engine,
        "kind": "emblem_tiers" if tiers else "emblem",
        "recipe_source": recipe_src,
        "backing": backing,
        "border": border,
        "charge": recipe["charge"],
        "ribbon": recipe.get("ribbon") or "",
        "stars": recipe["stars"],
        "color": recipe.get("color"),
        "accent": recipe.get("accent"),
        "light_angle": recipe["light_angle"],
        "seed": recipe["seed"],
        "size": [size, size],
        "backend": (
            f"hybrid:{painter}+qwen_edit"
            if (engine == "hybrid" and len(tiers) > 1)
            else (f"hybrid:{painter}" if engine == "hybrid" else ("blender_cycles" if engine == "cycles" else "python"))
        ),
        "browser": None,
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if tiers:
        planned_sidecar["tiers"] = tiers
        planned_sidecar["tier_files"] = tier_files
        planned_sidecar["contact_sheet"] = f"{piece}_tiers.png"
    else:
        planned_sidecar["palette"] = {
            "metal": master_pal["metal"],
            "enamel": master_pal["enamel"],
            "accent": master_pal["accent"],
            "surface": master_pal["surface"],
        }
    if engine == "hybrid":
        planned_sidecar["master_engine"] = painter
        planned_sidecar["master_prompt"] = master_prompt
        if tiers:
            planned_sidecar["tier_evolver"] = "qwen-image-edit-2511"
            planned_sidecar["tier_prompts"] = tier_prompts
    elif engine == "cycles":
        planned_sidecar["samples"] = int(samples)

    return {
        "dry_run": True,
        "engine": engine,
        "blueprint": {
            "size": [blueprint.width, blueprint.height],
            "coverage": bp_cov,
            "shipped_as_final_art": False,
        },
        "capabilities": {
            "hybrid": caps,
            "blender_found": blender_bin is not None,
            "blender_path": blender_bin,
        },
        "wiring": {
            "master_painter": painter if engine == "hybrid" else None,
            "paint_module": "kit/ui/paint.py" if engine == "hybrid" else None,
            "qwen_edit_script": "kit/gen/qwen_edit.py" if (engine == "hybrid" and len(tiers) > 1) else None,
            "cutout": "birefnet" if engine == "hybrid" else None,
            "upscale": None if (engine != "hybrid" or no_upscale) else "realesrgan-x4plus",
            "blender_script": "kit/ui/emblem_blender.py" if engine == "cycles" else None,
            "ribbon_lettering": "kit/ui/typecraft.py" if recipe.get("ribbon") else None,
            "post_fx": "kit/ui/comp.py" if engine in ("hybrid", "cycles") else "kit/ui/surface.py",
        },
        "master_prompt": master_prompt,
        "tier_prompts": tier_prompts,
        "planned_sidecar": planned_sidecar,
        "sidecar": sidecar_path,
        "tiers": tiers,
    }


def build_tier_contact_sheet(tier_images: dict[str, Image.Image]) -> Image.Image:
    """Compose a gallery-ready horizontal rank progression contact sheet with subtle labels."""
    items = list(tier_images.items())
    if not items:
        return Image.new("RGBA", (64, 64), (14, 14, 18, 255))
    cell = items[0][1].width
    pad = max(16, cell // 14)
    label_h = max(32, cell // 8)
    sheet_w = pad + len(items) * (cell + pad)
    sheet_h = pad * 2 + cell + label_h

    sheet = Image.new("RGBA", (sheet_w, sheet_h), (14, 14, 20, 255))
    draw = ImageDraw.Draw(sheet)

    # Try loading a clean font for labels
    label_font = None
    for fname in ("Georgia", "Antique", "Arial"):
        ff = TC.resolve_font_file(fname)
        if ff:
            try:
                label_font = ImageFont.truetype(ff, max(14, label_h // 2))
                break
            except Exception:  # noqa: BLE001
                pass
    if label_font is None:
        label_font = ImageFont.load_default()

    for idx, (tname, im) in enumerate(items):
        x = pad + idx * (cell + pad)
        y = pad
        # Subtle pedestal card behind each rank badge
        draw.rounded_rectangle(
            [x - pad // 3, y - pad // 3, x + cell + pad // 3, y + cell + label_h],
            radius=max(8, pad // 2),
            fill=(22, 22, 30, 255),
            outline=(52, 54, 68, 255),
            width=max(1, cell // 256),
        )
        sheet.alpha_composite(im, (x, y))
        lbl = tname.upper()
        col = _hex_rgb(TIER_PRESETS.get(tname, {}).get("metal_hi", "#e2dcc8")) + (255,)
        draw.text((x + cell // 2, y + cell + label_h // 2), lbl, fill=col, font=label_font, anchor="mm")

    return sheet


# --------------------------------------------------------------------------- CLI
def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Parallax UI v11 AAA Heraldry, Rank-Badge, Faction Crest & Wax-Seal Lab")
    ap.add_argument("target", help="<identity>/<piece>")
    ap.add_argument("--engine", default=None, choices=ENGINES, help="rendering engine: auto|hybrid|cycles|svg")
    ap.add_argument("--master-engine", default="auto", choices=MASTER_PAINTERS, help="master painter for --engine hybrid")
    ap.add_argument("--recipe", default=None, help="optional emblem.json recipe file")
    ap.add_argument("--backing", default=None, choices=BACKINGS, help="heraldic backing silhouette")
    ap.add_argument("--border", default=None, choices=BORDERS, help="border ornamentation style")
    ap.add_argument("--charge", default=None, help=f"built-in motif ({', '.join(CHARGES)}) or custom SVG/PNG path")
    ap.add_argument("--ribbon", default=None, help="optional curved scroll banner text")
    ap.add_argument("--stars", type=int, default=None, help="rank star count 0..5")
    ap.add_argument("--color", default=None, help="primary metallic/wax hex color (#rrggbb)")
    ap.add_argument("--accent", default=None, help="secondary enamel/accent hex color (#rrggbb)")
    ap.add_argument("--tiers", default=None, help="comma-separated rank progression (e.g. bronze,silver,gold,crimson,mythic)")
    ap.add_argument("--size", type=int, default=None, help="output square pixel size (default 512)")
    ap.add_argument("--samples", type=int, default=48, help="Blender Cycles samples for --engine cycles (default 48)")
    ap.add_argument("--world-env", default=None, help="optional world.png reflection map for --engine cycles")
    ap.add_argument("--no-upscale", action="store_true", help="skip Real-ESRGAN upscale in --engine hybrid")
    ap.add_argument("--dry-run", action="store_true", help="validate blueprint, prompts, wiring & sidecar without GPU/Blender")
    ap.add_argument("--models-dir", default=None, help="override Tier 4 local models cache directory")
    ap.add_argument("--font", default=None, help="font name for ribbon lettering (default Antique)")
    ap.add_argument("--light-angle", type=float, default=None, help="key light angle in degrees (default -45)")
    ap.add_argument("--seed", type=int, default=None, help="deterministic RNG seed (default 7)")
    ap.add_argument("--backend", choices=("auto", "chromium", "python"), default="auto")
    ap.add_argument("--art", default="assets/ui/art", help="root art output directory")
    return ap


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    a = _build_parser().parse_args(raw_argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    if "/" not in a.target:
        return _emit(
            "fail",
            "emblem: name the piece as <identity>/<piece>",
            "python kit/ui/emblem.py reliquary/seal --backing wax_seal --charge crown --ribbon 'VERITAS'",
        )
    ident, piece = a.target.split("/", 1)

    recipe: dict[str, Any] = {}
    recipe_src: str | None = None
    if a.recipe:
        if not os.path.isfile(a.recipe):
            return _emit("fail", f"emblem: recipe not found: {a.recipe}", "check --recipe path")
        with open(a.recipe, encoding="utf-8") as fh:
            recipe = json.load(fh)
        recipe_src = os.path.relpath(a.recipe, ROOT).replace("\\", "/") if os.path.exists(a.recipe) else a.recipe

    # CLI flags override recipe JSON fields
    if a.backing is not None:
        recipe["backing"] = a.backing
    recipe.setdefault("backing", "shield")
    if a.border is not None:
        recipe["border"] = a.border
    recipe.setdefault("border", "bevel")
    if a.charge is not None:
        recipe["charge"] = a.charge
    recipe.setdefault("charge", "star")
    if a.ribbon is not None:
        recipe["ribbon"] = a.ribbon
    if a.stars is not None:
        recipe["stars"] = max(0, min(5, a.stars))
    recipe.setdefault("stars", 0)
    if a.color is not None:
        recipe["color"] = a.color
    if a.accent is not None:
        recipe["accent"] = a.accent
    if a.font is not None:
        recipe["font"] = a.font
    recipe.setdefault("font", "Antique")
    if a.light_angle is not None:
        recipe["light_angle"] = a.light_angle
    recipe.setdefault("light_angle", -45.0)
    if a.seed is not None:
        recipe["seed"] = a.seed
    recipe.setdefault("seed", 7)

    size = int(a.size if a.size is not None else recipe.get("size", 512))
    tiers_raw = a.tiers if a.tiers is not None else recipe.get("tiers")
    tiers: list[str] = []
    if isinstance(tiers_raw, str) and tiers_raw.strip():
        tiers = [t.strip().lower() for t in tiers_raw.split(",") if t.strip()]
    elif isinstance(tiers_raw, (list, tuple)):
        tiers = [str(t).strip().lower() for t in tiers_raw if str(t).strip()]

    # Engine resolution: preserve legacy fast SVG path when --backend is explicitly passed without --engine
    backend_explicit = any(tok == "--backend" or tok.startswith("--backend=") for tok in raw_argv)
    req_engine = a.engine if a.engine is not None else ("svg" if backend_explicit else recipe.get("engine") or "auto")
    req_engine = str(req_engine).strip().lower()
    engine_used = resolve_auto_engine(models_dir=a.models_dir) if req_engine == "auto" else req_engine

    out_dir = os.path.join(a.art, ident) if os.path.isabs(a.art) else os.path.join(ROOT, a.art, ident)
    sidecar_path = os.path.join(out_dir, f"{piece}.emblem.json")
    t0 = time.time()

    try:
        if a.dry_run:
            plan = plan_emblem_dry_run(
                ident,
                piece,
                recipe,
                engine=engine_used,
                tiers=tiers,
                size=size,
                samples=a.samples,
                master_engine=a.master_engine,
                out_dir=out_dir,
                recipe_src=recipe_src,
                models_dir=a.models_dir,
                no_upscale=a.no_upscale,
            )
            return _emit(
                "pass",
                f"emblem dry-run OK: {ident}/{piece} via {engine_used} ({size}x{size}, "
                f"{len(tiers) if tiers else 1} crest(s), blueprint_cov={plan['blueprint']['coverage']:.2f})",
                f"re-run without --dry-run to render {ident}/{piece} via --engine {engine_used}",
                **plan,
            )

        os.makedirs(out_dir, exist_ok=True)

        if tiers:
            tier_imgs, sheet_im, meta = render_emblem_tiers(
                recipe,
                tiers=tiers,
                size=size,
                backend=a.backend,
                engine=engine_used,
                samples=a.samples,
                world_env=a.world_env,
                master_engine=a.master_engine,
                models_dir=a.models_dir,
                no_upscale=a.no_upscale,
            )
            tier_files: dict[str, str] = {}
            for tname, im in tier_imgs.items():
                fname = f"{piece}_{tname}.png"
                im.save(os.path.join(out_dir, fname))
                tier_files[tname] = fname
            sheet_name = f"{piece}_tiers.png"
            sheet_path = os.path.join(out_dir, sheet_name)
            sheet_im.save(sheet_path)

            sidecar: dict[str, Any] = {
                "schema": 1,
                "route": "emblem",
                "engine": meta["engine"],
                "kind": "emblem_tiers",
                "recipe_source": recipe_src,
                "backing": recipe["backing"],
                "border": recipe["border"],
                "charge": recipe["charge"],
                "ribbon": recipe.get("ribbon") or "",
                "stars": recipe["stars"],
                "color": recipe.get("color"),
                "accent": recipe.get("accent"),
                "light_angle": recipe["light_angle"],
                "seed": recipe["seed"],
                "size": [size, size],
                "backend": meta["backend"],
                "browser": meta.get("browser"),
                "tiers": tiers,
                "tier_files": tier_files,
                "contact_sheet": sheet_name,
                "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            if meta["engine"] == "cycles":
                sidecar["samples"] = meta.get("samples", a.samples)
                sidecar["per_tier"] = meta.get("per_tier", {})
            elif meta["engine"] == "hybrid":
                sidecar["master_engine"] = meta.get("master_engine")
                sidecar["tier_evolver"] = meta.get("tier_evolver")
                sidecar["master_prompt"] = meta.get("master_prompt")
                sidecar["tier_prompts"] = meta.get("tier_prompts", {})

            with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(sidecar, fh, indent=1)

            return _emit(
                "pass",
                f"emblem: {ident}/{piece} generated {len(tiers)} rank tiers ({', '.join(tiers)}) at {size}x{size} "
                f"via {meta['engine']}/{meta['backend']} + contact sheet ({time.time() - t0:.1f}s)",
                f"inspect {sheet_path}; use art:{ident}/{piece}_<tier>",
                outputs=[os.path.join(out_dir, f) for f in tier_files.values()],
                contact_sheet=sheet_path,
                sidecar=sidecar_path,
                tiers=tiers,
                engine=meta["engine"],
                backend=meta["backend"],
            )

        out_im, meta = render_emblem(
            recipe,
            size=size,
            tier=None,
            backend=a.backend,
            engine=engine_used,
            samples=a.samples,
            world_env=a.world_env,
            master_engine=a.master_engine,
            models_dir=a.models_dir,
            no_upscale=a.no_upscale,
        )
        out_png = os.path.join(out_dir, f"{piece}.png")
        out_im.save(out_png)
        sidecar = {
            "schema": 1,
            "route": "emblem",
            "engine": meta["engine"],
            "kind": "emblem",
            "recipe_source": recipe_src,
            "backing": recipe["backing"],
            "border": recipe["border"],
            "charge": recipe["charge"],
            "ribbon": recipe.get("ribbon") or "",
            "stars": recipe["stars"],
            "color": recipe.get("color"),
            "accent": recipe.get("accent"),
            "light_angle": recipe["light_angle"],
            "seed": recipe["seed"],
            "size": [out_im.width, out_im.height],
            "backend": meta["backend"],
            "browser": meta.get("browser"),
            "palette": meta["palette"],
            "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if meta["engine"] == "cycles":
            sidecar["samples"] = meta.get("samples", a.samples)
            sidecar["mesh_count"] = meta.get("mesh_count")
            sidecar["triangle_count"] = meta.get("triangle_count")
        elif meta["engine"] == "hybrid":
            sidecar["master_engine"] = meta.get("master_engine")
            sidecar["master_prompt"] = meta.get("master_prompt")
            sidecar["cutout"] = meta.get("cutout")
            sidecar["upscaled"] = meta.get("upscaled")

        with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(sidecar, fh, indent=1)

        return _emit(
            "pass",
            f"emblem: {ident}/{piece}.png {out_im.width}x{out_im.height} ({recipe['backing']}/{recipe['border']}/{os.path.basename(recipe['charge'])}) "
            f"via {meta['engine']}/{meta['backend']} ({time.time() - t0:.1f}s)",
            f"inspect {out_png}; use as art:{ident}/{piece}",
            output=out_png,
            sidecar=sidecar_path,
            engine=meta["engine"],
            backend=meta["backend"],
            size=[out_im.width, out_im.height],
        )
    except Exception as exc:  # noqa: BLE001
        return _emit("fail", f"emblem: {exc}", "verify backing, border, charge, engine, and recipe options")


if __name__ == "__main__":
    raise SystemExit(main())
