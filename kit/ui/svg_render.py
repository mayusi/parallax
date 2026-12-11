"""svg_render.py — Parallax UI v9 Vector/SVG & Architectural Ornament Craft Engine.

Renders authored `.svg` or declarative `.craft.json` vector recipes into crisp 2x/4x RGBA PNGs
plus `<piece>.svg.json` provenance sidecars and optional `<piece>.anchors.json` bounds extracted
from `<g data-anchor="...">` elements or craft anchor definitions.

Uses headless Chromium (Edge / Chrome / Chromium auto-detected on Windows, macOS, and Linux) for
full SVG 1.1/2 filter stacks (`feTurbulence`, `feDisplacementMap`, `feSpecularLighting`,
`feDiffuseLighting`, `feGaussianBlur`), cubic Bezier filigree, calligraphic tapered paths, and
CSS blend modes (`multiply`, `overlay`, `screen`, `color-burn`), with a deterministic pure-Python
`PIL` + `numpy` + `scipy` fallback when no browser binary is installed (e.g. headless CI).

    python kit/ui/svg_render.py <identity>/<piece> --svg <file.svg> [--size WxH] [--scale 2] [--art assets/ui/art]
    python kit/ui/svg_render.py <identity>/<piece> --craft <file.craft.json> [--size WxH] [--scale 2] [--art assets/ui/art]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

try:
    from scipy import ndimage as _ndimage
except ImportError:  # pragma: no cover
    _ndimage = None

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(KIT)

ARCHITECTURAL_FAMILIES = (
    "riveted_brass",
    "deckled_washi",
    "leaded_gothic",
    "optical_etched",
    "lacquer_wood",
    "carved_stone",
)

ARCHITECTURAL_PIECES = (
    "frame",
    "frame_line",
    "slot",
    "keycap",
    "ribbon",
    "card",
    "divider",
    "corner",
    "ornament",
    "cap",
    "ring",
    "track",
)

DEFAULT_PALETTE = {
    "line": "#c8b273",
    "line2": "#5a4a26",
    "fill": "#0b0a09",
    "fill_alpha": 0.90,
    "glow": "#e8d7a0",
    "accent": "#d9a441",
    "card": "#f4ead5",
    "width": 2.0,
}


# --------------------------------------------------------------------------- color & geometry helpers
def _hex_rgb(s: Any, default: tuple[int, int, int] = (200, 178, 115)) -> tuple[int, int, int]:
    if isinstance(s, (list, tuple)) and len(s) >= 3:
        return (int(s[0]), int(s[1]), int(s[2]))
    if not isinstance(s, str):
        return default
    s = s.strip()
    if s.startswith("#"):
        h = s[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) == 6:
            try:
                return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
            except ValueError:
                return default
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", s, re.I)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    named = {
        "white": (255, 255, 255),
        "black": (0, 0, 0),
        "red": (220, 40, 40),
        "gold": (212, 175, 55),
        "silver": (192, 192, 192),
        "none": default,
        "transparent": default,
    }
    return named.get(s.lower(), default)


def _rgb_hex(c: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(
        max(0, min(255, int(round(c[0])))),
        max(0, min(255, int(round(c[1])))),
        max(0, min(255, int(round(c[2])))),
    )


def _lighten(c: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return tuple(min(255, int(round(v + (255 - v) * k))) for v in c)  # type: ignore[return-value]


def _darken(c: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return tuple(max(0, int(round(v * (1.0 - k)))) for v in c)  # type: ignore[return-value]


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(a[0] * (1.0 - t) + b[0] * t)),
        int(round(a[1] * (1.0 - t) + b[1] * t)),
        int(round(a[2] * (1.0 - t) + b[2] * t)),
    )


def _light_vec(light_angle: float) -> tuple[float, float]:
    rad = math.radians(light_angle)
    return (math.cos(rad), math.sin(rad))


def _grad_endpoints(light_angle: float) -> tuple[str, str, str, str]:
    lx, ly = _light_vec(light_angle)
    x1 = 50.0 + lx * 50.0
    y1 = 50.0 + ly * 50.0
    x2 = 50.0 - lx * 50.0
    y2 = 50.0 - ly * 50.0
    return (f"{x1:.1f}%", f"{y1:.1f}%", f"{x2:.1f}%", f"{y2:.1f}%")


def _eval_cubic(p0, p1, p2, p3, t: float) -> tuple[float, float]:
    mt = 1.0 - t
    x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
    y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
    return (x, y)


def _eval_quad(p0, p1, p2, t: float) -> tuple[float, float]:
    mt = 1.0 - t
    x = mt**2 * p0[0] + 2 * mt * t * p1[0] + t**2 * p2[0]
    y = mt**2 * p0[1] + 2 * mt * t * p1[1] + t**2 * p2[1]
    return (x, y)


def tapered_bezier_svg_path(
    points: list[tuple[float, float]],
    widths: list[float] | tuple[float, ...],
    closed: bool = False,
) -> str:
    """Build a closed SVG path representing a variable-width calligraphic/tapered stroke ribbon.

    `points`: sampled polyline or control points along the spine (at least 2).
    `widths`: pressure widths interpolated along the stroke (e.g. [0.4, 2.8, 1.2, 0.3]).
    """
    if len(points) < 2:
        return ""
    n = len(points)
    w_arr = list(widths) if widths else [2.0]
    if len(w_arr) == 1:
        w_arr = [w_arr[0], w_arr[0]]

    def width_at(u: float) -> float:
        pos = max(0.0, min(1.0, u)) * (len(w_arr) - 1)
        i = min(len(w_arr) - 2, int(pos))
        f = pos - i
        return w_arr[i] * (1.0 - f) + w_arr[i + 1] * f

    left_pts: list[tuple[float, float]] = []
    right_pts: list[tuple[float, float]] = []
    for i, (px, py) in enumerate(points):
        if i == 0:
            tx, ty = points[1][0] - px, points[1][1] - py
        elif i == n - 1:
            tx, ty = px - points[i - 1][0], py - points[i - 1][1]
        else:
            tx, ty = points[i + 1][0] - points[i - 1][0], points[i + 1][1] - points[i - 1][1]
        ln = math.hypot(tx, ty) or 1e-6
        nx, ny = -ty / ln, tx / ln
        hw = width_at(i / max(1, n - 1)) * 0.5
        left_pts.append((px + nx * hw, py + ny * hw))
        right_pts.append((px - nx * hw, py - ny * hw))

    contour = left_pts + list(reversed(right_pts))
    parts = [f"M {contour[0][0]:.2f} {contour[0][1]:.2f}"]
    for x, y in contour[1:]:
        parts.append(f"L {x:.2f} {y:.2f}")
    parts.append("Z")
    return " ".join(parts)


def sample_cubic_chain(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    steps: int = 18,
) -> list[tuple[float, float]]:
    return [_eval_cubic(p0, p1, p2, p3, i / steps) for i in range(steps + 1)]


# --------------------------------------------------------------------------- Chromium detection & rendering
def find_chromium(explicit: str | None = None) -> str | None:
    """Auto-detect an installed Chromium-based browser (Edge / Chrome / Chromium)."""
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env_bin = os.environ.get("PARALLAX_CHROMIUM")
    if env_bin:
        candidates.append(env_bin)

    if sys.platform.startswith("win"):
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        la = os.environ.get("LOCALAPPDATA", "")
        candidates.extend([
            os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(la, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(la, "Google", "Chrome", "Application", "chrome.exe"),
        ])
    elif sys.platform == "darwin":
        candidates.extend([
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ])

    for name in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            candidates.append(found)

    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _parse_svg_size(svg_text: str) -> tuple[float, float, tuple[float, float, float, float]]:
    """Return (width, height, (vx, vy, vw, vh)) from an SVG string."""
    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError:
        return (256.0, 256.0, (0.0, 0.0, 256.0, 256.0))

    def _num(val: str | None) -> float | None:
        if not val:
            return None
        m = re.match(r"\s*([+-]?\d+(?:\.\d+)?)", val)
        return float(m.group(1)) if m else None

    vb = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    vx, vy, vw, vh = 0.0, 0.0, 0.0, 0.0
    if vb:
        nums = [float(x) for x in re.findall(r"[+-]?\d+(?:\.\d+)?", vb)]
        if len(nums) >= 4:
            vx, vy, vw, vh = nums[0], nums[1], nums[2], nums[3]

    w = _num(root.attrib.get("width")) or (vw if vw > 0 else 256.0)
    h = _num(root.attrib.get("height")) or (vh if vh > 0 else 256.0)
    if vw <= 0 or vh <= 0:
        vw, vh = w, h
    return (w, h, (vx, vy, vw, vh))


def _prepare_svg_for_viewport(svg_text: str, width: int, height: int) -> str:
    """Ensure the root <svg> has explicit width/height/viewBox and xmlns for browser rendering."""
    raw = svg_text.strip()
    if raw.startswith("<?xml"):
        idx = raw.find("?>")
        if idx >= 0:
            raw = raw[idx + 2:].strip()
    w0, h0, (vx, vy, vw, vh) = _parse_svg_size(raw)

    def repl(match: re.Match[str]) -> str:
        tag = match.group(0)
        if "xmlns=" not in tag:
            tag = tag.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
        if "viewBox=" not in tag and "viewbox=" not in tag:
            tag = tag[:-1] + f' viewBox="{vx:g} {vy:g} {vw:g} {vh:g}">'
        tag = re.sub(r'\swidth="[^"]*"', "", tag)
        tag = re.sub(r'\sheight="[^"]*"', "", tag)
        tag = tag[:-1] + f' width="{width}" height="{height}">'
        return tag

    return re.sub(r"<svg\b[^>]*>", repl, raw, count=1)


# --------------------------------------------------------------------------- SVG transform & path parsing
def _mul_mat(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    # 2D affine matrix (a, b, c, d, e, f): x' = a*x + c*y + e, y' = b*x + d*y + f
    a1, b1, c1, d1, e1, f1 = a
    a2, b2, c2, d2, e2, f2 = b
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _apply_mat(m: tuple[float, ...], x: float, y: float) -> tuple[float, float]:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _parse_transform(attr: str | None) -> tuple[float, ...]:
    mat = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not attr:
        return mat
    for name, args_str in re.findall(r"([a-zA-Z]+)\s*\(([^)]*)\)", attr):
        vals = [float(v) for v in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", args_str)]
        op = name.lower()
        if op == "translate":
            tx = vals[0] if len(vals) >= 1 else 0.0
            ty = vals[1] if len(vals) >= 2 else 0.0
            m = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif op == "scale":
            sx = vals[0] if len(vals) >= 1 else 1.0
            sy = vals[1] if len(vals) >= 2 else sx
            m = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif op == "rotate":
            ang = math.radians(vals[0] if vals else 0.0)
            ca, sa = math.cos(ang), math.sin(ang)
            if len(vals) >= 3:
                cx, cy = vals[1], vals[2]
                m = _mul_mat((1, 0, 0, 1, cx, cy), _mul_mat((ca, sa, -sa, ca, 0, 0), (1, 0, 0, 1, -cx, -cy)))
            else:
                m = (ca, sa, -sa, ca, 0.0, 0.0)
        elif op == "matrix" and len(vals) >= 6:
            m = tuple(vals[:6])
        else:
            continue
        mat = _mul_mat(mat, m)
    return mat


_PATH_TOKEN_RE = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _parse_svg_path_subpaths(d: str, steps: int = 16) -> list[tuple[list[tuple[float, float]], bool]]:
    """Parse an SVG path `d` attribute into sampled polylines [(points, closed), ...]."""
    tokens = _PATH_TOKEN_RE.findall(d or "")
    subpaths: list[tuple[list[tuple[float, float]], bool]] = []
    pts: list[tuple[float, float]] = []
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    last_ctrl: tuple[float, float] | None = None
    last_cmd = ""
    i = 0

    def is_cmd(tok: str) -> bool:
        return len(tok) == 1 and tok.isalpha()

    def next_f() -> float:
        nonlocal i
        v = float(tokens[i])
        i += 1
        return v

    cmd = ""
    while i < len(tokens):
        if is_cmd(tokens[i]):
            cmd = tokens[i]
            i += 1
        elif cmd == "M":
            cmd = "L"
        elif cmd == "m":
            cmd = "l"
        elif not cmd:
            break

        if cmd in ("M", "m"):
            if pts:
                subpaths.append((pts, False))
            x, y = next_f(), next_f()
            if cmd == "m":
                x, y = cx + x, cy + y
            cx, cy = x, y
            sx, sy = x, y
            pts = [(cx, cy)]
            last_ctrl = None
        elif cmd in ("L", "l"):
            x, y = next_f(), next_f()
            if cmd == "l":
                x, y = cx + x, cy + y
            cx, cy = x, y
            pts.append((cx, cy))
            last_ctrl = None
        elif cmd in ("H", "h"):
            x = next_f()
            cx = cx + x if cmd == "h" else x
            pts.append((cx, cy))
            last_ctrl = None
        elif cmd in ("V", "v"):
            y = next_f()
            cy = cy + y if cmd == "v" else y
            pts.append((cx, cy))
            last_ctrl = None
        elif cmd in ("C", "c"):
            x1, y1, x2, y2, x, y = next_f(), next_f(), next_f(), next_f(), next_f(), next_f()
            if cmd == "c":
                x1, y1 = cx + x1, cy + y1
                x2, y2 = cx + x2, cy + y2
                x, y = cx + x, cy + y
            p0 = (cx, cy)
            for k in range(1, steps + 1):
                pts.append(_eval_cubic(p0, (x1, y1), (x2, y2), (x, y), k / steps))
            last_ctrl = (x2, y2)
            cx, cy = x, y
        elif cmd in ("S", "s"):
            x2, y2, x, y = next_f(), next_f(), next_f(), next_f()
            if cmd == "s":
                x2, y2 = cx + x2, cy + y2
                x, y = cx + x, cy + y
            if last_cmd in ("C", "c", "S", "s") and last_ctrl is not None:
                x1, y1 = 2 * cx - last_ctrl[0], 2 * cy - last_ctrl[1]
            else:
                x1, y1 = cx, cy
            p0 = (cx, cy)
            for k in range(1, steps + 1):
                pts.append(_eval_cubic(p0, (x1, y1), (x2, y2), (x, y), k / steps))
            last_ctrl = (x2, y2)
            cx, cy = x, y
        elif cmd in ("Q", "q"):
            x1, y1, x, y = next_f(), next_f(), next_f(), next_f()
            if cmd == "q":
                x1, y1 = cx + x1, cy + y1
                x, y = cx + x, cy + y
            p0 = (cx, cy)
            for k in range(1, steps + 1):
                pts.append(_eval_quad(p0, (x1, y1), (x, y), k / steps))
            last_ctrl = (x1, y1)
            cx, cy = x, y
        elif cmd in ("T", "t"):
            x, y = next_f(), next_f()
            if cmd == "t":
                x, y = cx + x, cy + y
            if last_cmd in ("Q", "q", "T", "t") and last_ctrl is not None:
                x1, y1 = 2 * cx - last_ctrl[0], 2 * cy - last_ctrl[1]
            else:
                x1, y1 = cx, cy
            p0 = (cx, cy)
            for k in range(1, steps + 1):
                pts.append(_eval_quad(p0, (x1, y1), (x, y), k / steps))
            last_ctrl = (x1, y1)
            cx, cy = x, y
        elif cmd in ("A", "a"):
            rx, ry, rot = abs(next_f()), abs(next_f()), math.radians(next_f())
            large_arc, sweep = int(next_f()), int(next_f())
            x, y = next_f(), next_f()
            if cmd == "a":
                x, y = cx + x, cy + y
            if rx < 1e-6 or ry < 1e-6:
                pts.append((x, y))
            else:
                # SVG endpoint-to-center arc parameterization
                dx2, dy2 = (cx - x) * 0.5, (cy - y) * 0.5
                ca, sa = math.cos(rot), math.sin(rot)
                x1p = ca * dx2 + sa * dy2
                y1p = -sa * dx2 + ca * dy2
                lam = (x1p**2) / (rx**2) + (y1p**2) / (ry**2)
                if lam > 1.0:
                    s_lam = math.sqrt(lam)
                    rx *= s_lam
                    ry *= s_lam
                num = max(0.0, rx**2 * ry**2 - rx**2 * y1p**2 - ry**2 * x1p**2)
                den = max(1e-9, rx**2 * y1p**2 + ry**2 * x1p**2)
                coef = math.sqrt(num / den) * (-1.0 if large_arc == sweep else 1.0)
                cxp = coef * (rx * y1p / ry)
                cyp = coef * (-ry * x1p / rx)
                acx = ca * cxp - sa * cyp + (cx + x) * 0.5
                acy = sa * cxp + ca * cyp + (cy + y) * 0.5

                def _vec_ang(ux, uy, vx_, vy_):
                    dot = ux * vx_ + uy * vy_
                    ln = max(1e-9, math.hypot(ux, uy) * math.hypot(vx_, vy_))
                    ang = math.acos(max(-1.0, min(1.0, dot / ln)))
                    return -ang if (ux * vy_ - uy * vx_) < 0 else ang

                t1 = _vec_ang(1.0, 0.0, (x1p - cxp) / rx, (y1p - cyp) / ry)
                dt = _vec_ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
                if not sweep and dt > 0:
                    dt -= 2 * math.pi
                elif sweep and dt < 0:
                    dt += 2 * math.pi
                for k in range(1, steps + 1):
                    th = t1 + dt * (k / steps)
                    px = rx * math.cos(th)
                    py = ry * math.sin(th)
                    pts.append((ca * px - sa * py + acx, sa * px + ca * py + acy))
            cx, cy = x, y
            last_ctrl = None
        elif cmd in ("Z", "z"):
            if pts:
                subpaths.append((pts, True))
                pts = []
            cx, cy = sx, sy
            last_ctrl = None
        else:
            break
        last_cmd = cmd

    if pts:
        subpaths.append((pts, False))
    return subpaths


def _elem_tag(elem: ET.Element) -> str:
    return elem.tag.split("}", 1)[-1].lower()


def _element_points(elem: ET.Element, mat: tuple[float, ...]) -> list[tuple[float, float]]:
    """Collect transformed geometry vertices of an SVG element (and descendants for <g>)."""
    tag = _elem_tag(elem)
    local_mat = _mul_mat(mat, _parse_transform(elem.attrib.get("transform")))
    pts: list[tuple[float, float]] = []

    def _f(k: str, default: float = 0.0) -> float:
        v = elem.attrib.get(k)
        if not v:
            return default
        m = re.match(r"\s*([+-]?\d+(?:\.\d+)?)", v)
        return float(m.group(1)) if m else default

    if tag == "rect":
        x, y, w, h = _f("x"), _f("y"), _f("width"), _f("height")
        for px, py in ((x, y), (x + w, y), (x + w, y + h), (x, y + h)):
            pts.append(_apply_mat(local_mat, px, py))
    elif tag == "circle":
        cx, cy, r = _f("cx"), _f("cy"), _f("r")
        for px, py in ((cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)):
            pts.append(_apply_mat(local_mat, px, py))
    elif tag == "ellipse":
        cx, cy, rx, ry = _f("cx"), _f("cy"), _f("rx"), _f("ry")
        for px, py in ((cx - rx, cy - ry), (cx + rx, cy - ry), (cx + rx, cy + ry), (cx - rx, cy + ry)):
            pts.append(_apply_mat(local_mat, px, py))
    elif tag == "line":
        pts.append(_apply_mat(local_mat, _f("x1"), _f("y1")))
        pts.append(_apply_mat(local_mat, _f("x2"), _f("y2")))
    elif tag in ("polygon", "polyline"):
        nums = [float(v) for v in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)", elem.attrib.get("points", ""))]
        for k in range(0, len(nums) - 1, 2):
            pts.append(_apply_mat(local_mat, nums[k], nums[k + 1]))
    elif tag == "path":
        for sp, _ in _parse_svg_path_subpaths(elem.attrib.get("d", ""), steps=10):
            for px, py in sp:
                pts.append(_apply_mat(local_mat, px, py))
    elif tag in ("g", "svg"):
        for child in elem:
            pts.extend(_element_points(child, local_mat))
    return pts


def extract_svg_anchors(
    svg_text: str,
    out_size: tuple[int, int],
) -> dict[str, dict[str, int]]:
    """Extract `{anchor_name: {x, y, w, h}}` in output pixel coords from any element with `data-anchor`."""
    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError:
        return {}
    _, _, (vx, vy, vw, vh) = _parse_svg_size(svg_text)
    sx = out_size[0] / max(1e-6, vw)
    sy = out_size[1] / max(1e-6, vh)
    anchors: dict[str, dict[str, int]] = {}

    def walk(elem: ET.Element, parent_mat: tuple[float, ...]):
        tag = _elem_tag(elem)
        if tag == "defs":
            return
        name = elem.attrib.get("data-anchor")
        if name:
            pts = _element_points(elem, parent_mat)
            if pts:
                xs = [(p[0] - vx) * sx for p in pts]
                ys = [(p[1] - vy) * sy for p in pts]
                x0 = int(round(min(xs)))
                y0 = int(round(min(ys)))
                x1 = int(round(max(xs)))
                y1 = int(round(max(ys)))
                anchors[name] = {
                    "x": max(0, x0),
                    "y": max(0, y0),
                    "w": max(1, x1 - x0),
                    "h": max(1, y1 - y0),
                }
        cur_mat = _mul_mat(parent_mat, _parse_transform(elem.attrib.get("transform")))
        for child in elem:
            walk(child, cur_mat)

    walk(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    return anchors


# --------------------------------------------------------------------------- Chromium headless rasterizer
def _chromium_render_html(
    html_text: str,
    viewport_w: int,
    viewport_h: int,
    scale: float,
    chromium_path: str,
    timeout: int = 45,
) -> Image.Image:
    """Render an HTML document with transparent background via headless Chromium."""
    with tempfile.TemporaryDirectory(prefix="parallax_svg_") as tmp:
        html_path = os.path.join(tmp, "scene.html")
        png_path = os.path.join(tmp, "out.png")
        prof_dir = os.path.join(tmp, "prof")
        with open(html_path, "w", encoding="utf-8") as fh:
            fh.write(html_text)
        url = "file:///" + html_path.replace("\\", "/")
        cmd = [
            chromium_path,
            "--headless=new",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--disable-default-apps",
            "--hide-scrollbars",
            "--default-background-color=00000000",
            f"--user-data-dir={prof_dir}",
            f"--window-size={viewport_w},{viewport_h}",
            f"--force-device-scale-factor={scale:g}",
            f"--screenshot={png_path}",
            url,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0 or not os.path.isfile(png_path):
            raise RuntimeError(f"Chromium headless failed (rc={proc.returncode}): {(proc.stderr or '')[:300]}")
        with Image.open(png_path) as im:
            img = im.convert("RGBA")
        target_w = max(1, int(round(viewport_w * scale)))
        target_h = max(1, int(round(viewport_h * scale)))
        if img.size[0] >= target_w and img.size[1] >= target_h and img.size != (target_w, target_h):
            img = img.crop((0, 0, target_w, target_h))
        elif img.size != (target_w, target_h):
            img = img.resize((target_w, target_h), Image.LANCZOS)
        return img


def render_svg_batch(
    items: list[tuple[str, tuple[int, int] | None]],
    scale: float = 2.0,
    backend: str = "auto",
    chromium_path: str | None = None,
) -> list[tuple[Image.Image, dict[str, Any]]]:
    """Render a batch of `(svg_text, size_or_None)` items efficiently.

    Uses a single shelf-packed Chromium headless screenshot per chunk (<= 2048 CSS px wide) when
    Chromium is available, avoiding repeated browser cold-starts.
    """
    if not items:
        return []

    resolved: list[tuple[str, int, int]] = []
    for svg_text, sz in items:
        w0, h0, _ = _parse_svg_size(svg_text)
        w = int(round(sz[0])) if sz else max(1, int(round(w0)))
        h = int(round(sz[1])) if sz else max(1, int(round(h0)))
        resolved.append((svg_text, w, h))

    exe = None if backend == "python" else find_chromium(chromium_path)
    if exe is None:
        if backend == "chromium":
            raise RuntimeError("No Chromium/Edge/Chrome binary found for --backend chromium")
        return [
            render_svg_python(svg_text, (w, h), scale=scale)
            for svg_text, w, h in resolved
        ]

    # Shelf-pack into chunks <= 2000 CSS px wide so scale=2 stays <= 4000px
    pad = 12
    max_sheet_w = max(2000, max(w for _, w, _ in resolved) + pad * 2)
    chunks: list[tuple[int, int, list[tuple[int, int, int, int, int, str]]]] = []
    cur: list[tuple[int, int, int, int, int, str]] = []
    cx, cy, shelf_h, used_w = pad, pad, 0, pad

    for idx, (svg_text, w, h) in enumerate(resolved):
        if cur and cx + w + pad > max_sheet_w:
            cx = pad
            cy += shelf_h + pad
            shelf_h = 0
        if cur and cy + h + pad > 2000:
            chunks.append((used_w, cy + shelf_h + pad, cur))
            cur = []
            cx, cy, shelf_h, used_w = pad, pad, 0, pad
        cur.append((idx, cx, cy, w, h, svg_text))
        cx += w + pad
        used_w = max(used_w, cx)
        shelf_h = max(shelf_h, h)
    if cur:
        chunks.append((used_w, cy + shelf_h + pad, cur))

    results: list[tuple[Image.Image, dict[str, Any]] | None] = [None] * len(resolved)
    browser_name = os.path.basename(exe)

    for sheet_w, sheet_h, placements in chunks:
        divs = []
        for idx, x, y, w, h, svg_text in placements:
            # Namespace gradient/filter IDs per tile so multiple SVGs in one DOM never collide!
            prefix = f"t{idx}_"
            scoped = _scope_svg_ids(_prepare_svg_for_viewport(svg_text, w, h), prefix)
            divs.append(
                f'<div class="tile" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;">{scoped}</div>'
            )
        html = (
            "<!doctype html><html><head><meta charset='utf-8'><style>"
            f"html,body{{margin:0;padding:0;background:transparent;overflow:hidden;width:{sheet_w}px;height:{sheet_h}px;}}"
            ".tile{position:absolute;overflow:hidden;} .tile>svg{display:block;}"
            "</style></head><body>" + "".join(divs) + "</body></html>"
        )
        try:
            sheet_img = _chromium_render_html(html, sheet_w, sheet_h, scale, exe)
        except Exception:
            if backend == "chromium":
                raise
            for idx, _, _, w, h, svg_text in placements:
                results[idx] = render_svg_python(svg_text, (w, h), scale=scale)
            continue

        for idx, x, y, w, h, svg_text in placements:
            x0 = int(round(x * scale))
            y0 = int(round(y * scale))
            tw = max(1, int(round(w * scale)))
            th = max(1, int(round(h * scale)))
            tile = sheet_img.crop((x0, y0, x0 + tw, y0 + th))
            if tile.size != (tw, th):
                tile = tile.resize((tw, th), Image.LANCZOS)
            anchors = extract_svg_anchors(svg_text, (tw, th))
            results[idx] = (
                tile,
                {
                    "backend": "chromium",
                    "browser": browser_name,
                    "scale": scale,
                    "size": [tw, th],
                    "anchors": anchors,
                },
            )

    return [r for r in results if r is not None]


def _scope_svg_ids(svg_text: str, prefix: str) -> str:
    """Prefix all `id="..."` and matching `url(#...)` / `href="#..."` references inside one SVG."""
    ids = set(re.findall(r'\bid="([^"]+)"', svg_text))
    if not ids:
        return svg_text
    out = svg_text
    for orig in sorted(ids, key=len, reverse=True):
        new_id = prefix + orig
        out = out.replace(f'id="{orig}"', f'id="{new_id}"')
        out = out.replace(f"url(#{orig})", f"url(#{new_id})")
        out = out.replace(f'href="#{orig}"', f'href="#{new_id}"')
    return out


# --------------------------------------------------------------------------- Pure-Python SVG fallback rasterizer
def _parse_style_dict(elem: ET.Element) -> dict[str, str]:
    st: dict[str, str] = {}
    for k in (
        "fill", "fill-opacity", "stroke", "stroke-width", "stroke-opacity",
        "stroke-linecap", "stroke-linejoin", "opacity", "filter", "mix-blend-mode",
    ):
        if k in elem.attrib:
            st[k] = elem.attrib[k]
    raw_style = elem.attrib.get("style", "")
    for part in raw_style.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            st[k.strip().lower()] = v.strip()
    return st


def _parse_defs(root: ET.Element) -> tuple[dict[str, dict[str, Any]], dict[str, ET.Element]]:
    gradients: dict[str, dict[str, Any]] = {}
    filters: dict[str, ET.Element] = {}
    for elem in root.iter():
        tag = _elem_tag(elem)
        eid = elem.attrib.get("id")
        if not eid:
            continue
        if tag in ("lineargradient", "radialgradient"):
            stops = []
            for child in elem:
                if _elem_tag(child) == "stop":
                    st = _parse_style_dict(child)
                    off_s = child.attrib.get("offset", "0").strip()
                    off = float(off_s[:-1]) / 100.0 if off_s.endswith("%") else float(off_s)
                    col = _hex_rgb(child.attrib.get("stop-color") or st.get("stop-color", "#ffffff"))
                    op = float(child.attrib.get("stop-opacity") or st.get("stop-opacity", "1"))
                    stops.append((max(0.0, min(1.0, off)), col, max(0.0, min(1.0, op))))
            stops.sort(key=lambda s: s[0])
            gradients[eid] = {"kind": tag, "attrib": dict(elem.attrib), "stops": stops}
        elif tag == "filter":
            filters[eid] = elem
    return gradients, filters


def _make_gradient_fill(grad: dict[str, Any], w: int, h: int, bbox: tuple[int, int, int, int]) -> Image.Image:
    stops = grad.get("stops") or [(0.0, (255, 255, 255), 1.0)]
    x0, y0, x1, y1 = bbox
    bw, bh = max(1, x1 - x0), max(1, y1 - y0)
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)

    def _pct(val: str | None, default: float) -> float:
        if not val:
            return default
        s = val.strip()
        return float(s[:-1]) / 100.0 if s.endswith("%") else float(s)

    attrib = grad["attrib"]
    if grad["kind"] == "lineargradient":
        gx1 = x0 + _pct(attrib.get("x1"), 0.0) * bw
        gy1 = y0 + _pct(attrib.get("y1"), 0.0) * bh
        gx2 = x0 + _pct(attrib.get("x2"), 1.0) * bw
        gy2 = y0 + _pct(attrib.get("y2"), 0.0) * bh
        dx, dy = gx2 - gx1, gy2 - gy1
        den = max(1e-6, dx * dx + dy * dy)
        t = np.clip(((xx - gx1) * dx + (yy - gy1) * dy) / den, 0.0, 1.0)
    else:
        cx = x0 + _pct(attrib.get("cx"), 0.5) * bw
        cy = y0 + _pct(attrib.get("cy"), 0.5) * bh
        r = max(1e-6, _pct(attrib.get("r"), 0.5) * max(bw, bh))
        t = np.clip(np.hypot(xx - cx, yy - cy) / r, 0.0, 1.0)

    offs = np.array([s[0] for s in stops], dtype=np.float32)
    rs = np.array([s[1][0] for s in stops], dtype=np.float32)
    gs = np.array([s[1][1] for s in stops], dtype=np.float32)
    bs = np.array([s[1][2] for s in stops], dtype=np.float32)
    as_ = np.array([s[2] * 255.0 for s in stops], dtype=np.float32)

    out = np.zeros((bh, bw, 4), dtype=np.uint8)
    out[..., 0] = np.clip(np.interp(t, offs, rs), 0, 255).astype(np.uint8)
    out[..., 1] = np.clip(np.interp(t, offs, gs), 0, 255).astype(np.uint8)
    out[..., 2] = np.clip(np.interp(t, offs, bs), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.interp(t, offs, as_), 0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def _blend_rgba(base: Image.Image, layer: Image.Image, mode: str) -> Image.Image:
    if not mode or mode == "normal":
        return Image.alpha_composite(base, layer)
    b = np.asarray(base, dtype=np.float32) / 255.0
    s = np.asarray(layer, dtype=np.float32) / 255.0
    sa = s[..., 3:4]
    ba = b[..., 3:4]
    sr, br = s[..., :3], b[..., :3]
    if mode == "multiply":
        blended = br * sr
    elif mode == "screen":
        blended = 1.0 - (1.0 - br) * (1.0 - sr)
    elif mode == "overlay":
        blended = np.where(br < 0.5, 2.0 * br * sr, 1.0 - 2.0 * (1.0 - br) * (1.0 - sr))
    elif mode == "color-burn":
        blended = np.where(sr <= 1e-5, 0.0, 1.0 - np.minimum(1.0, (1.0 - br) / np.maximum(sr, 1e-5)))
    else:
        blended = sr
    out_a = sa + ba * (1.0 - sa)
    safe_a = np.maximum(out_a, 1e-6)
    out_rgb = (sa * ((1.0 - ba) * sr + ba * blended) + ba * (1.0 - sa) * br) / safe_a
    res = np.concatenate([np.clip(out_rgb, 0.0, 1.0), np.clip(out_a, 0.0, 1.0)], axis=-1)
    return Image.fromarray((res * 255.0).astype(np.uint8), "RGBA")


def _apply_svg_filter_python(img: Image.Image, flt: ET.Element, ss: int) -> Image.Image:
    """Approximate key SVG filter primitives (`feGaussianBlur`, `feDisplacementMap`, `feSpecularLighting`)."""
    arr = np.asarray(img, dtype=np.float32)
    h, w = arr.shape[:2]
    has_turb = False
    turb_freq = 0.04
    disp_scale = 0.0
    blur_sigma = 0.0
    specular = False

    for child in flt:
        t = _elem_tag(child)
        if t == "fegaussianblur":
            sd = child.attrib.get("stdDeviation", "1").split()[0]
            blur_sigma = max(blur_sigma, float(sd) * ss)
        elif t == "feturbulence":
            has_turb = True
            bf = child.attrib.get("baseFrequency", "0.04").split()[0]
            turb_freq = float(bf)
        elif t == "fedisplacementmap":
            disp_scale = float(child.attrib.get("scale", "2")) * ss
        elif t in ("fespecularlighting", "fediffuselighting"):
            specular = True

    if has_turb and disp_scale > 0.1 and _ndimage is not None:
        rng = np.random.default_rng(17)
        sigma = max(1.0, 0.35 / max(0.005, turb_freq) * (ss / 2.0))
        nx = _ndimage.gaussian_filter(rng.standard_normal((h, w)).astype(np.float32), sigma=sigma)
        ny = _ndimage.gaussian_filter(rng.standard_normal((h, w)).astype(np.float32), sigma=sigma)
        nx /= max(1e-6, float(np.std(nx)))
        ny /= max(1e-6, float(np.std(ny)))
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        coords = np.array([
            np.clip(yy + ny * disp_scale * 0.35, 0, h - 1),
            np.clip(xx + nx * disp_scale * 0.35, 0, w - 1),
        ])
        out = np.empty_like(arr)
        for ch in range(4):
            out[..., ch] = _ndimage.map_coordinates(arr[..., ch], coords, order=1, mode="nearest")
        arr = out

    if specular and _ndimage is not None:
        alpha = arr[..., 3] / 255.0
        gx = _ndimage.sobel(alpha, axis=1)
        gy = _ndimage.sobel(alpha, axis=0)
        spec = np.clip((-gx * 0.707 - gy * 0.707) * 0.55, -0.3, 0.6)
        mask = (alpha > 0.05).astype(np.float32)
        arr[..., :3] = np.clip(arr[..., :3] + (spec * 75.0 * mask)[..., None], 0, 255)

    res = Image.fromarray(arr.astype(np.uint8), "RGBA")
    if blur_sigma > 0.1:
        res = res.filter(ImageFilter.GaussianBlur(radius=blur_sigma))
    return res


def render_svg_python(
    svg_text: str,
    size: tuple[int, int] | None = None,
    scale: float = 2.0,
) -> tuple[Image.Image, dict[str, Any]]:
    """Deterministic pure-Python fallback SVG rasterizer (`PIL` + `numpy` + `scipy`)."""
    w0, h0, (vx, vy, vw, vh) = _parse_svg_size(svg_text)
    base_w = int(round(size[0])) if size else max(1, int(round(w0)))
    base_h = int(round(size[1])) if size else max(1, int(round(h0)))
    tw = max(1, int(round(base_w * scale)))
    th = max(1, int(round(base_h * scale)))
    ss = 2  # internal supersample over output pixels
    W, H = tw * ss, th * ss
    sx = W / max(1e-6, vw)
    sy = H / max(1e-6, vh)
    root_mat = (sx, 0.0, 0.0, sy, -vx * sx, -vy * sy)

    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid SVG XML: {exc}") from exc

    gradients, filters = _parse_defs(root)

    def _draw_node(elem: ET.Element, parent_mat: tuple[float, ...], inherited: dict[str, str]) -> Image.Image:
        tag = _elem_tag(elem)
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if tag in ("defs", "title", "desc", "metadata"):
            return canvas

        style = dict(inherited)
        style.update(_parse_style_dict(elem))
        mat = _mul_mat(parent_mat, _parse_transform(elem.attrib.get("transform")))
        opacity = float(style.get("opacity", "1") or 1.0)
        blend = style.get("mix-blend-mode", "normal")

        if tag in ("svg", "g"):
            for child in elem:
                child_st = {k: v for k, v in style.items() if k not in ("opacity", "filter", "mix-blend-mode")}
                c_img = _draw_node(child, mat, child_st)
                c_blend = _parse_style_dict(child).get("mix-blend-mode", "normal")
                canvas = _blend_rgba(canvas, c_img, c_blend)
        else:
            fill_spec = style.get("fill", "#000000")
            fill_op = float(style.get("fill-opacity", "1") or 1.0)
            stroke_spec = style.get("stroke", "none")
            stroke_op = float(style.get("stroke-opacity", "1") or 1.0)
            sw_raw = style.get("stroke-width", "1")
            sw_val = float(re.match(r"\s*([+-]?\d+(?:\.\d+)?)", sw_raw).group(1)) if re.match(r"\s*([+-]?\d+(?:\.\d+)?)", sw_raw) else 1.0
            scale_avg = 0.5 * (math.hypot(mat[0], mat[1]) + math.hypot(mat[2], mat[3]))
            sw = max(1, int(round(sw_val * scale_avg)))

            def _f(k: str, default: float = 0.0) -> float:
                v = elem.attrib.get(k)
                if not v:
                    return default
                m = re.match(r"\s*([+-]?\d+(?:\.\d+)?)", v)
                return float(m.group(1)) if m else default

            subpaths: list[tuple[list[tuple[float, float]], bool]] = []
            if tag == "rect":
                x, y, rw, rh = _f("x"), _f("y"), _f("width"), _f("height")
                rx = min(rw * 0.5, _f("rx", _f("ry", 0.0)))
                ry = min(rh * 0.5, _f("ry", rx))
                if rx > 0.1 or ry > 0.1:
                    pts_r: list[tuple[float, float]] = []
                    arcs = [
                        (x + rw - rx, y + ry, -math.pi / 2, 0.0),
                        (x + rw - rx, y + rh - ry, 0.0, math.pi / 2),
                        (x + rx, y + rh - ry, math.pi / 2, math.pi),
                        (x + rx, y + ry, math.pi, 1.5 * math.pi),
                    ]
                    for acx, acy, a0, a1 in arcs:
                        for k in range(7):
                            th = a0 + (a1 - a0) * (k / 6)
                            pts_r.append(_apply_mat(mat, acx + rx * math.cos(th), acy + ry * math.sin(th)))
                    subpaths.append((pts_r, True))
                else:
                    subpaths.append(([
                        _apply_mat(mat, x, y),
                        _apply_mat(mat, x + rw, y),
                        _apply_mat(mat, x + rw, y + rh),
                        _apply_mat(mat, x, y + rh),
                    ], True))
            elif tag in ("circle", "ellipse"):
                cx, cy = _f("cx"), _f("cy")
                rx = _f("r") if tag == "circle" else _f("rx")
                ry = rx if tag == "circle" else _f("ry")
                pts_c = [
                    _apply_mat(mat, cx + rx * math.cos(2 * math.pi * k / 48), cy + ry * math.sin(2 * math.pi * k / 48))
                    for k in range(48)
                ]
                subpaths.append((pts_c, True))
            elif tag == "line":
                subpaths.append(([_apply_mat(mat, _f("x1"), _f("y1")), _apply_mat(mat, _f("x2"), _f("y2"))], False))
            elif tag in ("polygon", "polyline"):
                nums = [float(v) for v in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)", elem.attrib.get("points", ""))]
                pts_p = [_apply_mat(mat, nums[k], nums[k + 1]) for k in range(0, len(nums) - 1, 2)]
                if pts_p:
                    subpaths.append((pts_p, tag == "polygon"))
            elif tag == "path":
                for sp, closed in _parse_svg_path_subpaths(elem.attrib.get("d", ""), steps=16):
                    subpaths.append(([_apply_mat(mat, px, py) for px, py in sp], closed))

            # Fill pass (supports fill-rule="evenodd" for hollow frames/rings)
            if fill_spec and fill_spec.lower() not in ("none", "transparent") and subpaths:
                fill_rule = (elem.attrib.get("fill-rule") or style.get("fill-rule") or "nonzero").strip().lower()
                mask = Image.new("L", (W, H), 0)
                if fill_rule == "evenodd" and len(subpaths) > 1:
                    for sp, _ in subpaths:
                        if len(sp) >= 3:
                            sub_m = Image.new("L", (W, H), 0)
                            ImageDraw.Draw(sub_m).polygon(sp, fill=255)
                            mask = ImageChops.difference(mask, sub_m)
                else:
                    md = ImageDraw.Draw(mask)
                    for sp, _ in subpaths:
                        if len(sp) >= 3:
                            md.polygon(sp, fill=255)
                bbox = mask.getbbox()
                if bbox:
                    grad_m = re.match(r"url\(#([^)]+)\)", fill_spec.strip())
                    if grad_m and grad_m.group(1) in gradients:
                        g_img = _make_gradient_fill(gradients[grad_m.group(1)], W, H, bbox)
                        m_crop = mask.crop(bbox)
                        if fill_op < 0.999:
                            m_crop = m_crop.point(lambda v: int(round(v * fill_op)))
                        ga = ImageChops.multiply(g_img.getchannel("A"), m_crop)
                        g_img.putalpha(ga)
                        canvas.alpha_composite(g_img, (bbox[0], bbox[1]))
                    else:
                        rgb = _hex_rgb(fill_spec)
                        m_crop = mask.crop(bbox)
                        if fill_op < 0.999:
                            m_crop = m_crop.point(lambda v: int(round(v * fill_op)))
                        solid = Image.new("RGBA", m_crop.size, rgb + (255,))
                        solid.putalpha(m_crop)
                        canvas.alpha_composite(solid, (bbox[0], bbox[1]))

            # Stroke pass
            if stroke_spec and stroke_spec.lower() not in ("none", "transparent") and subpaths:
                grad_m = re.match(r"url\(#([^)]+)\)", stroke_spec.strip())
                if grad_m and grad_m.group(1) in gradients:
                    stops = gradients[grad_m.group(1)].get("stops") or [(0.0, (255, 255, 255), 1.0)]
                    rgb = stops[len(stops) // 2][1]
                else:
                    rgb = _hex_rgb(stroke_spec)
                col = rgb + (int(round(255 * max(0.0, min(1.0, stroke_op)))),)
                d = ImageDraw.Draw(canvas)
                for sp, closed in subpaths:
                    if len(sp) >= 2:
                        pts_draw = sp + [sp[0]] if closed else sp
                        d.line(pts_draw, fill=col, width=sw, joint="curve")

        # Filter pass
        flt_spec = style.get("filter", "")
        flt_m = re.match(r"url\(#([^)]+)\)", flt_spec.strip())
        if flt_m and flt_m.group(1) in filters:
            canvas = _apply_svg_filter_python(canvas, filters[flt_m.group(1)], ss)

        if opacity < 0.999:
            a = canvas.getchannel("A").point(lambda v: int(round(v * max(0.0, min(1.0, opacity)))))
            canvas.putalpha(a)

        return canvas

    full = _draw_node(root, root_mat, {})
    out_img = full.resize((tw, th), Image.LANCZOS)
    anchors = extract_svg_anchors(svg_text, (tw, th))
    return out_img, {
        "backend": "python",
        "browser": None,
        "scale": scale,
        "size": [tw, th],
        "anchors": anchors,
    }


def render_svg(
    svg_text: str,
    size: tuple[int, int] | None = None,
    scale: float = 2.0,
    backend: str = "auto",
    chromium_path: str | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """Render an SVG string into an RGBA PIL Image + metadata dict."""
    return render_svg_batch([(svg_text, size)], scale=scale, backend=backend, chromium_path=chromium_path)[0]


# --------------------------------------------------------------------------- Architectural Ornament SVG Generators
def _resolve_palette(palette: dict[str, Any] | None) -> dict[str, Any]:
    pal = dict(DEFAULT_PALETTE)
    if palette:
        pal.update(palette)
    line = _hex_rgb(pal.get("line"), (200, 178, 115))
    line2 = _hex_rgb(pal.get("line2"), _darken(line, 0.45))
    fill = _hex_rgb(pal.get("fill"), (14, 13, 12))
    glow = _hex_rgb(pal.get("glow"), _lighten(line, 0.35))
    accent = _hex_rgb(pal.get("accent") or pal.get("glow") or pal.get("line"), _lighten(line, 0.15))
    card = _hex_rgb(pal.get("card") or pal.get("fill"), (240, 230, 208))
    return {
        "line": line,
        "line_hi": _lighten(line, 0.42),
        "line_lo": _darken(line, 0.38),
        "line2": line2,
        "fill": fill,
        "fill_hi": _lighten(fill, 0.18),
        "fill_lo": _darken(fill, 0.35),
        "fill_alpha": float(pal.get("fill_alpha", 0.90)),
        "glow": glow,
        "accent": accent,
        "card": card,
        "width": float(pal.get("width", 2.0)),
    }


def _rivet_svg(cx: float, cy: float, r: float, light_angle: float, pal: dict[str, Any], gid: str) -> str:
    lx, ly = _light_vec(light_angle)
    hx, hy = cx + lx * r * 0.35, cy + ly * r * 0.35
    sx, sy = cx - lx * r * 0.3, cy - ly * r * 0.3
    slot_ang = light_angle + 25.0
    sr = math.radians(slot_ang)
    dx, dy = math.cos(sr) * r * 0.62, math.sin(sr) * r * 0.62
    return (
        f'<g>'
        f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="{r * 1.12:.1f}" fill="#000000" fill-opacity="0.48"/>'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="url(#{gid})" stroke="{_rgb_hex(pal["line2"])}" stroke-width="0.9"/>'
        f'<line x1="{cx - dx:.1f}" y1="{cy - dy:.1f}" x2="{cx + dx:.1f}" y2="{cy + dy:.1f}" stroke="{_rgb_hex(pal["line2"])}" stroke-width="{max(0.9, r * 0.28):.1f}" stroke-linecap="round"/>'
        f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="{r * 0.26:.1f}" fill="#ffffff" fill-opacity="0.68"/>'
        f'</g>'
    )


def _gen_riveted_brass(piece: str, w: int, h: int, pal: dict[str, Any], light_angle: float, seed: int) -> str:
    x1, y1, x2, y2 = _grad_endpoints(light_angle)
    lx, ly = _light_vec(light_angle)
    lh, lm, ll, l2 = _rgb_hex(pal["line_hi"]), _rgb_hex(pal["line"]), _rgb_hex(pal["line_lo"]), _rgb_hex(pal["line2"])
    fh, fm, fl = _rgb_hex(pal["fill_hi"]), _rgb_hex(pal["fill"]), _rgb_hex(pal["fill_lo"])
    fa = pal["fill_alpha"]
    sw = max(1.4, pal["width"])

    defs = f"""<defs>
      <linearGradient id="brassMetal" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{lh}"/>
        <stop offset="32%" stop-color="{lm}"/>
        <stop offset="72%" stop-color="{ll}"/>
        <stop offset="100%" stop-color="{l2}"/>
      </linearGradient>
      <linearGradient id="brassWell" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{fl}"/>
        <stop offset="55%" stop-color="{fm}"/>
        <stop offset="100%" stop-color="{fh}"/>
      </linearGradient>
      <radialGradient id="rivetGrad" cx="{50 + lx * 28:.0f}%" cy="{50 + ly * 28:.0f}%" r="65%">
        <stop offset="0%" stop-color="{lh}"/>
        <stop offset="55%" stop-color="{lm}"/>
        <stop offset="100%" stop-color="{l2}"/>
      </radialGradient>
      <filter id="brassRelief" x="-5%" y="-5%" width="110%" height="110%">
        <feTurbulence type="fractalNoise" baseFrequency="0.06 0.25" numOctaves="2" seed="{seed}" result="n"/>
        <feDiffuseLighting in="n" surfaceScale="1.2" diffuseConstant="0.9" lighting-color="{lh}" result="lit">
          <feDistantLight azimuth="{(light_angle + 180) % 360:.0f}" elevation="52"/>
        </feDiffuseLighting>
        <feComposite in="lit" in2="SourceAlpha" operator="in" result="masked"/>
        <feBlend in="SourceGraphic" in2="masked" mode="overlay"/>
      </filter>
    </defs>"""

    body: list[str] = []
    if piece in ("frame", "frame_line", "slot", "keycap", "card"):
        m = 10 if piece in ("slot", "keycap") else 12
        ch = 11 if piece in ("frame", "frame_line") else (8 if piece == "card" else 6)
        bw = 10 if piece in ("frame", "frame_line") else (8 if piece == "card" else 6)
        # Outer chamfered octagon path
        ox0, oy0, ox1, oy1 = m, m, w - m, h - m
        outer_d = (
            f"M {ox0 + ch} {oy0} L {ox1 - ch} {oy0} L {ox1} {oy0 + ch} L {ox1} {oy1 - ch} "
            f"L {ox1 - ch} {oy1} L {ox0 + ch} {oy1} L {ox0} {oy1 - ch} L {ox0} {oy0 + ch} Z"
        )
        ix0, iy0, ix1, iy1 = ox0 + bw, oy0 + bw, ox1 - bw, oy1 - bw
        ich = max(3, ch - 4)
        inner_d = (
            f"M {ix0 + ich} {iy0} L {ix1 - ich} {iy0} L {ix1} {iy0 + ich} L {ix1} {iy1 - ich} "
            f"L {ix1 - ich} {iy1} L {ix0 + ich} {iy1} L {ix0} {iy1 - ich} L {ix0} {iy0 + ich} Z"
        )
        # Cast drop shadow (hollow ring for frame_line so center stays strictly transparent)
        shadow_d = f"{outer_d} {inner_d}" if piece == "frame_line" else outer_d
        shadow_rule = ' fill-rule="evenodd"' if piece == "frame_line" else ""
        body.append(
            f'<path d="{shadow_d}"{shadow_rule} transform="translate({-lx * 3:.1f},{-ly * 3:.1f})" fill="#000000" fill-opacity="0.38"/>'
        )
        # Heavy machined brass flange ring (even-odd if frame_line, else solid plate + recessed well)
        if piece == "frame_line":
            body.append(
                f'<path d="{outer_d} {inner_d}" fill-rule="evenodd" fill="url(#brassMetal)" stroke="{l2}" stroke-width="1.2" filter="url(#brassRelief)"/>'
            )
        else:
            body.append(
                f'<path d="{outer_d}" fill="url(#brassMetal)" stroke="{l2}" stroke-width="1.4" filter="url(#brassRelief)"/>'
            )
            well_fill = _rgb_hex(pal["card"]) if piece == "card" else "url(#brassWell)"
            body.append(f'<g data-anchor="well"><path d="{inner_d}" fill="{well_fill}" fill-opacity="{fa:.2f}"/></g>')
            # Recessed inner shadow bevel + catch-light rim
            body.append(f'<path d="{inner_d}" fill="none" stroke="#000000" stroke-opacity="0.55" stroke-width="2.4"/>')
            body.append(f'<path d="{inner_d}" fill="none" stroke="{lh}" stroke-opacity="0.45" stroke-width="0.9"/>')
            if piece == "card":
                hh = int((iy1 - iy0) * 0.22)
                body.append(
                    f'<rect x="{ix0 + 2}" y="{iy0 + 2}" width="{ix1 - ix0 - 4}" height="{hh}" rx="3" '
                    f'fill="url(#brassMetal)" fill-opacity="0.32" stroke="{lm}" stroke-width="0.8"/>'
                )
        # Engraved hairline channel around flange
        mx0, my0, mx1, my1 = ox0 + bw * 0.45, oy0 + bw * 0.45, ox1 - bw * 0.45, oy1 - bw * 0.45
        mch = max(2, ch - 2)
        mid_d = (
            f"M {mx0 + mch:.1f} {my0:.1f} L {mx1 - mch:.1f} {my0:.1f} L {mx1:.1f} {my0 + mch:.1f} L {mx1:.1f} {my1 - mch:.1f} "
            f"L {mx1 - mch:.1f} {my1:.1f} L {mx0 + mch:.1f} {my1:.1f} L {mx0:.1f} {my1 - mch:.1f} L {mx0:.1f} {my0 + mch:.1f} Z"
        )
        body.append(f'<path d="{mid_d}" fill="none" stroke="{l2}" stroke-opacity="0.65" stroke-width="0.9"/>')
        # Corner bolted gusset plates with Bézier inner curves + slotted rivets
        g_len = min(28, int(min(w, h) * 0.22))
        rr = 3.2 if min(w, h) >= 120 else 2.2
        for sx, sy, cx0, cy0 in ((1, 1, ox0, oy0), (-1, 1, ox1, oy0), (-1, -1, ox1, oy1), (1, -1, ox0, oy1)):
            gp = (
                f"M {cx0 + sx * ch:.1f} {cy0:.1f} L {cx0 + sx * g_len:.1f} {cy0:.1f} "
                f"L {cx0 + sx * g_len:.1f} {cy0 + sy * (bw + 2):.1f} "
                f"C {cx0 + sx * (bw + 6):.1f} {cy0 + sy * (bw + 2):.1f}, "
                f"{cx0 + sx * (bw + 2):.1f} {cy0 + sy * (bw + 6):.1f}, "
                f"{cx0 + sx * (bw + 2):.1f} {cy0 + sy * g_len:.1f} "
                f"L {cx0:.1f} {cy0 + sy * g_len:.1f} L {cx0:.1f} {cy0 + sy * ch:.1f} Z"
            )
            body.append(f'<path d="{gp}" fill="url(#brassMetal)" stroke="{l2}" stroke-width="1.0"/>')
            body.append(_rivet_svg(cx0 + sx * (bw + 1.5), cy0 + sy * (bw + 1.5), rr, light_angle, pal, "rivetGrad"))
            if g_len >= 22:
                body.append(_rivet_svg(cx0 + sx * (g_len - 5), cy0 + sy * (bw * 0.55), rr * 0.72, light_angle, pal, "rivetGrad"))
                body.append(_rivet_svg(cx0 + sx * (bw * 0.55), cy0 + sy * (g_len - 5), rr * 0.72, light_angle, pal, "rivetGrad"))
    elif piece == "ribbon":
        m, notch = 8, 30
        pts = f"{m + notch},{m} {w - m - notch},{m} {w - m},{h / 2:.1f} {w - m - notch},{h - m} {m + notch},{h - m} {m},{h / 2:.1f}"
        body.append(f'<polygon points="{pts}" fill="url(#brassWell)" fill-opacity="{fa:.2f}" stroke="url(#brassMetal)" stroke-width="5"/>')
        body.append(f'<polygon points="{pts}" fill="none" stroke="{l2}" stroke-width="1.2"/>')
        for rx in (m + notch + 14, w - m - notch - 14):
            body.append(_rivet_svg(rx, m + 10, 3.2, light_angle, pal, "rivetGrad"))
            body.append(_rivet_svg(rx, h - m - 10, 3.2, light_angle, pal, "rivetGrad"))
    elif piece == "divider":
        cy = h / 2.0
        body.append(
            f'<path d="M 8 {cy:.1f} C {w * 0.25:.1f} {cy - 2:.1f}, {w * 0.75:.1f} {cy - 2:.1f}, {w - 8} {cy:.1f}" '
            f'fill="none" stroke="url(#brassMetal)" stroke-width="{sw + 1.2:.1f}" stroke-linecap="round"/>'
        )
        body.append(f'<line x1="24" y1="{cy + 2.5:.1f}" x2="{w - 24}" y2="{cy + 2.5:.1f}" stroke="{l2}" stroke-width="0.9"/>')
        body.append(
            f'<path d="M {w/2 - 18:.1f} {cy:.1f} L {w/2:.1f} {cy - 8:.1f} L {w/2 + 18:.1f} {cy:.1f} L {w/2:.1f} {cy + 8:.1f} Z" '
            f'fill="url(#brassMetal)" stroke="{l2}" stroke-width="1.0"/>'
        )
        body.append(_rivet_svg(w / 2.0, cy, 3.8, light_angle, pal, "rivetGrad"))
    elif piece == "corner":
        p = (
            f"M 10 22 L 22 10 L {w - 10} 10 L {w - 14} 24 "
            f"C {w * 0.45:.1f} 24, 24 {h * 0.45:.1f}, 24 {h - 14} L 10 {h - 10} Z"
        )
        body.append(f'<path d="{p}" fill="url(#brassMetal)" stroke="{l2}" stroke-width="1.3"/>')
        body.append(_rivet_svg(24, 24, 4.2, light_angle, pal, "rivetGrad"))
        body.append(_rivet_svg(w - 24, 17, 2.8, light_angle, pal, "rivetGrad"))
        body.append(_rivet_svg(17, h - 24, 2.8, light_angle, pal, "rivetGrad"))
    elif piece == "ring":
        cx, cy = w / 2.0, h / 2.0
        r = min(w, h) * 0.43
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="url(#brassMetal)" stroke-width="10"/>')
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r + 5:.1f}" fill="none" stroke="{l2}" stroke-width="1.2"/>')
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r - 5:.1f}" fill="none" stroke="{l2}" stroke-width="1.2"/>')
        for k in range(8):
            a = k * math.pi / 4.0
            body.append(_rivet_svg(cx + math.cos(a) * r, cy + math.sin(a) * r, 3.0, light_angle, pal, "rivetGrad"))
    elif piece == "track":
        m = 6
        body.append(f'<rect x="{m}" y="{m}" width="{w - 2*m}" height="{h - 2*m}" rx="4" fill="url(#brassWell)" stroke="url(#brassMetal)" stroke-width="3.5"/>')
        body.append(f'<rect x="{m + 3}" y="{m + 3}" width="{w - 2*m - 6}" height="{h - 2*m - 6}" rx="2" fill="none" stroke="#000000" stroke-opacity="0.55" stroke-width="2"/>')
    else:  # ornament, cap
        cx, cy = w / 2.0, h / 2.0
        r = min(w, h) * 0.34
        body.append(
            f'<path d="M {cx:.1f} {cy - r:.1f} C {cx + r * 0.55:.1f} {cy - r * 0.55:.1f}, {cx + r * 0.55:.1f} {cy - r * 0.55:.1f}, {cx + r:.1f} {cy:.1f} '
            f'C {cx + r * 0.55:.1f} {cy + r * 0.55:.1f}, {cx + r * 0.55:.1f} {cy + r * 0.55:.1f}, {cx:.1f} {cy + r:.1f} '
            f'C {cx - r * 0.55:.1f} {cy + r * 0.55:.1f}, {cx - r * 0.55:.1f} {cy + r * 0.55:.1f}, {cx - r:.1f} {cy:.1f} Z" '
            f'fill="url(#brassMetal)" stroke="{l2}" stroke-width="1.4"/>'
        )
        body.append(_rivet_svg(cx, cy, max(3.0, r * 0.28), light_angle, pal, "rivetGrad"))

    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{defs}{"".join(body)}</svg>'


def _gen_deckled_washi(piece: str, w: int, h: int, pal: dict[str, Any], light_angle: float, seed: int) -> str:
    x1, y1, x2, y2 = _grad_endpoints(light_angle)
    lh, lm, l2 = _rgb_hex(pal["line_hi"]), _rgb_hex(pal["line"]), _rgb_hex(pal["line2"])
    fh, fm, fl = _rgb_hex(pal["fill_hi"]), _rgb_hex(pal["fill"]), _rgb_hex(pal["fill_lo"])
    acc = _rgb_hex(pal["accent"])
    fa = pal["fill_alpha"]

    defs = f"""<defs>
      <linearGradient id="washiFill" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{fh}"/>
        <stop offset="55%" stop-color="{fm}"/>
        <stop offset="100%" stop-color="{fl}"/>
      </linearGradient>
      <filter id="washiDeckle" x="-8%" y="-8%" width="116%" height="116%">
        <feTurbulence type="fractalNoise" baseFrequency="0.045" numOctaves="3" seed="{seed}" result="n"/>
        <feDisplacementMap in="SourceGraphic" in2="n" scale="4.2" xChannelSelector="R" yChannelSelector="G"/>
      </filter>
      <filter id="inkWobble" x="-6%" y="-6%" width="112%" height="112%">
        <feTurbulence type="fractalNoise" baseFrequency="0.08" numOctaves="2" seed="{seed + 3}" result="n"/>
        <feDisplacementMap in="SourceGraphic" in2="n" scale="1.6" xChannelSelector="R" yChannelSelector="G"/>
      </filter>
    </defs>"""

    body: list[str] = []
    if piece in ("frame", "frame_line", "slot", "keycap", "card"):
        m = 11 if piece in ("slot", "keycap") else 14
        ox0, oy0, ox1, oy1 = m, m, w - m, h - m
        if piece != "frame_line":
            body.append(
                f'<rect x="{ox0 + 2}" y="{oy0 + 3}" width="{ox1 - ox0}" height="{oy1 - oy0}" rx="3" '
                f'fill="#000000" fill-opacity="0.22" filter="url(#washiDeckle)"/>'
            )
            body.append(
                f'<rect x="{ox0}" y="{oy0}" width="{ox1 - ox0}" height="{oy1 - oy0}" rx="2" '
                f'fill="url(#washiFill)" fill-opacity="{fa:.2f}" filter="url(#washiDeckle)"/>'
            )
            body.append(
                f'<g data-anchor="well"><rect x="{ox0 + 10}" y="{oy0 + 10}" width="{ox1 - ox0 - 20}" height="{oy1 - oy0 - 20}" fill="none"/></g>'
            )
        # Calligraphic variable-width sumi-ink borders on all 4 rails
        in_m = m + 5
        rails = [
            ([(in_m, in_m), (w * 0.5, in_m - 0.6), (w - in_m, in_m)], [1.1, 2.7, 2.2, 1.0]),
            ([(w - in_m, in_m), (w - in_m + 0.5, h * 0.5), (w - in_m, h - in_m)], [1.0, 2.4, 2.8, 1.1]),
            ([(w - in_m, h - in_m), (w * 0.5, h - in_m + 0.6), (in_m, h - in_m)], [1.1, 2.6, 2.1, 1.0]),
            ([(in_m, h - in_m), (in_m - 0.5, h * 0.5), (in_m, in_m)], [1.0, 2.3, 2.6, 1.2]),
        ]
        ink_parts = []
        for pts, ws in rails:
            sp = sample_cubic_chain(pts[0], pts[1], pts[1], pts[2], steps=14)
            ink_parts.append(f'<path d="{tapered_bezier_svg_path(sp, ws)}" fill="{lm}"/>')
        # Inner hairline sumi rule
        ink_parts.append(
            f'<rect x="{in_m + 4}" y="{in_m + 4}" width="{w - 2 * (in_m + 4)}" height="{h - 2 * (in_m + 4)}" '
            f'fill="none" stroke="{l2}" stroke-width="0.9" stroke-opacity="0.78"/>'
        )
        # Traditional curved corner woodblock knots (cubic Bézier curls)
        curl = min(18.0, min(w, h) * 0.14)
        for sx, sy, cx0, cy0 in ((1, 1, in_m + 4, in_m + 4), (-1, 1, w - in_m - 4, in_m + 4),
                                 (-1, -1, w - in_m - 4, h - in_m - 4), (1, -1, in_m + 4, h - in_m - 4)):
            p_curl = sample_cubic_chain(
                (cx0 + sx * curl, cy0),
                (cx0 + sx * (curl * 0.3), cy0 + sy * (curl * 0.15)),
                (cx0 + sx * (curl * 0.15), cy0 + sy * (curl * 0.3)),
                (cx0, cy0 + sy * curl),
                steps=12,
            )
            ink_parts.append(f'<path d="{tapered_bezier_svg_path(p_curl, [0.8, 2.4, 2.4, 0.8])}" fill="{lm}"/>')
        body.append(f'<g filter="url(#inkWobble)">{"".join(ink_parts)}</g>')
        # Small vermilion hanko stamp accent in bottom-right corner on frame/card
        if piece in ("frame", "card") and min(w, h) >= 128:
            hx, hy = w - in_m - 15, h - in_m - 15
            body.append(
                f'<rect x="{hx}" y="{hy}" width="9" height="9" rx="1.5" fill="{acc}" fill-opacity="0.82" '
                f'stroke="{acc}" stroke-width="0.8" filter="url(#inkWobble)"/>'
            )
    elif piece == "ribbon":
        m, notch = 10, 26
        pts = f"{m + notch},{m} {w - m - notch},{m} {w - m},{h / 2:.1f} {w - m - notch},{h - m} {m + notch},{h - m} {m},{h / 2:.1f}"
        body.append(f'<polygon points="{pts}" fill="url(#washiFill)" fill-opacity="{fa:.2f}" stroke="{lm}" stroke-width="2.4" filter="url(#washiDeckle)"/>')
        body.append(f'<line x1="{m + notch + 8}" y1="{m + 5}" x2="{w - m - notch - 8}" y2="{m + 5}" stroke="{l2}" stroke-width="1.0" filter="url(#inkWobble)"/>')
        body.append(f'<line x1="{m + notch + 8}" y1="{h - m - 5}" x2="{w - m - notch - 8}" y2="{h - m - 5}" stroke="{l2}" stroke-width="1.0" filter="url(#inkWobble)"/>')
    elif piece == "divider":
        cy = h / 2.0
        sp = sample_cubic_chain((10, cy), (w * 0.33, cy - 2.0), (w * 0.66, cy + 2.0), (w - 10, cy), steps=24)
        body.append(f'<path d="{tapered_bezier_svg_path(sp, [0.4, 2.6, 3.2, 2.6, 0.4])}" fill="{lm}" filter="url(#inkWobble)"/>')
        body.append(f'<circle cx="{w / 2:.1f}" cy="{cy:.1f}" r="5.5" fill="{acc}" stroke="{lm}" stroke-width="1.2" filter="url(#inkWobble)"/>')
    elif piece == "corner":
        p1 = sample_cubic_chain((14, 14), (w * 0.4, 12), (w * 0.7, 16), (w - 10, 14), steps=14)
        p2 = sample_cubic_chain((14, 14), (12, h * 0.4), (16, h * 0.7), (14, h - 10), steps=14)
        p3 = sample_cubic_chain((40, 16), (22, 18), (18, 22), (16, 40), steps=12)
        body.append(
            f'<g filter="url(#inkWobble)">'
            f'<path d="{tapered_bezier_svg_path(p1, [3.2, 2.4, 1.4, 0.4])}" fill="{lm}"/>'
            f'<path d="{tapered_bezier_svg_path(p2, [3.2, 2.4, 1.4, 0.4])}" fill="{lm}"/>'
            f'<path d="{tapered_bezier_svg_path(p3, [0.8, 2.4, 0.8])}" fill="{l2}"/>'
            f'<circle cx="20" cy="20" r="3.2" fill="{acc}"/></g>'
        )
    elif piece == "ring":
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.41
        # Enso-inspired variable width ink circle
        pts_e = [(cx + r * math.cos(a), cy + r * math.sin(a)) for a in [k * 2 * math.pi / 44 for k in range(44)]]
        body.append(f'<path d="{tapered_bezier_svg_path(pts_e, [1.5, 5.2, 3.8, 6.0, 2.2, 1.2])}" fill="{lm}" filter="url(#inkWobble)"/>')
    elif piece == "track":
        m = 7
        body.append(f'<rect x="{m}" y="{m}" width="{w - 2*m}" height="{h - 2*m}" rx="2" fill="url(#washiFill)" stroke="{lm}" stroke-width="2.0" filter="url(#inkWobble)"/>')
    else:  # ornament, cap
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.34
        petals = []
        for k in range(5):
            a = k * 2 * math.pi / 5 - math.pi / 2
            px, py = cx + math.cos(a) * r * 0.55, cy + math.sin(a) * r * 0.55
            petals.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{r * 0.36:.1f}" fill="{lm}" fill-opacity="0.85" stroke="{l2}" stroke-width="1"/>')
        petals.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.24:.1f}" fill="{acc}"/>')
        body.append(f'<g filter="url(#inkWobble)">{"".join(petals)}</g>')

    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{defs}{"".join(body)}</svg>'


def _gen_leaded_gothic(piece: str, w: int, h: int, pal: dict[str, Any], light_angle: float, seed: int) -> str:
    x1, y1, x2, y2 = _grad_endpoints(light_angle)
    lh, lm, ll, l2 = _rgb_hex(pal["line_hi"]), _rgb_hex(pal["line"]), _rgb_hex(pal["line_lo"]), _rgb_hex(pal["line2"])
    fh, fm, fl = _rgb_hex(pal["fill_hi"]), _rgb_hex(pal["fill"]), _rgb_hex(pal["fill_lo"])
    glow = _rgb_hex(pal["glow"])
    acc = _rgb_hex(pal["accent"])
    fa = pal["fill_alpha"]

    defs = f"""<defs>
      <linearGradient id="gothicLead" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{lh}"/>
        <stop offset="38%" stop-color="{lm}"/>
        <stop offset="100%" stop-color="{l2}"/>
      </linearGradient>
      <radialGradient id="stainedGlass" cx="50%" cy="38%" r="65%">
        <stop offset="0%" stop-color="{glow}" stop-opacity="0.45"/>
        <stop offset="55%" stop-color="{acc}" stop-opacity="0.28"/>
        <stop offset="100%" stop-color="{fl}" stop-opacity="0.88"/>
      </radialGradient>
      <linearGradient id="velvetWell" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{fh}"/>
        <stop offset="50%" stop-color="{fm}"/>
        <stop offset="100%" stop-color="{fl}"/>
      </linearGradient>
      <filter id="glassGlow" x="-15%" y="-15%" width="130%" height="130%">
        <feGaussianBlur stdDeviation="2.2" result="b"/>
        <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
      </filter>
    </defs>"""

    body: list[str] = []
    if piece in ("frame", "frame_line", "slot", "keycap", "card"):
        m = 10 if piece in ("slot", "keycap") else 13
        ox0, oy0, ox1, oy1 = m, m, w - m, h - m
        if piece != "frame_line":
            body.append(
                f'<rect x="{ox0}" y="{oy0}" width="{ox1 - ox0}" height="{oy1 - oy0}" rx="4" '
                f'fill="url(#velvetWell)" fill-opacity="{fa:.2f}"/>'
            )
            body.append(
                f'<g data-anchor="well"><rect x="{ox0 + 11}" y="{oy0 + 11}" width="{ox1 - ox0 - 22}" height="{oy1 - oy0 - 22}" fill="none"/></g>'
            )
        # Double leaded-came outer mullions
        body.append(
            f'<rect x="{ox0}" y="{oy0}" width="{ox1 - ox0}" height="{oy1 - oy0}" rx="3" '
            f'fill="none" stroke="url(#gothicLead)" stroke-width="4.2"/>'
        )
        body.append(
            f'<rect x="{ox0 + 6}" y="{oy0 + 6}" width="{ox1 - ox0 - 12}" height="{oy1 - oy0 - 12}" rx="2" '
            f'fill="none" stroke="{l2}" stroke-width="1.6"/>'
        )
        body.append(
            f'<rect x="{ox0 + 8}" y="{oy0 + 8}" width="{ox1 - ox0 - 16}" height="{oy1 - oy0 - 16}" rx="1" '
            f'fill="none" stroke="{lh}" stroke-opacity="0.55" stroke-width="0.8"/>'
        )
        # Gothic trefoil / ogive spandrel tracery in all 4 corners
        sp = min(30.0, min(w, h) * 0.24)
        for sx, sy, cx0, cy0 in ((1, 1, ox0 + 2, oy0 + 2), (-1, 1, ox1 - 2, oy0 + 2),
                                 (-1, -1, ox1 - 2, oy1 - 2), (1, -1, ox0 + 2, oy1 - 2)):
            # Luminous stained-glass triangular spandrel pane behind iron tracery
            spandrel = (
                f"M {cx0:.1f} {cy0:.1f} L {cx0 + sx * sp:.1f} {cy0:.1f} "
                f"C {cx0 + sx * sp * 0.55:.1f} {cy0 + sy * sp * 0.2:.1f}, "
                f"{cx0 + sx * sp * 0.2:.1f} {cy0 + sy * sp * 0.55:.1f}, "
                f"{cx0:.1f} {cy0 + sy * sp:.1f} Z"
            )
            body.append(f'<path d="{spandrel}" fill="url(#stainedGlass)" style="mix-blend-mode:screen"/>')
            body.append(f'<path d="{spandrel}" fill="none" stroke="url(#gothicLead)" stroke-width="2.0"/>')
            # Pointed Gothic cusp rib + gilded trefoil bead
            cusp = (
                f"M {cx0 + sx * sp * 0.88:.1f} {cy0:.1f} "
                f"C {cx0 + sx * sp * 0.45:.1f} {cy0 + sy * sp * 0.42:.1f}, "
                f"{cx0 + sx * sp * 0.42:.1f} {cy0 + sy * sp * 0.45:.1f}, "
                f"{cx0:.1f} {cy0 + sy * sp * 0.88:.1f}"
            )
            body.append(f'<path d="{cusp}" fill="none" stroke="{lh}" stroke-width="1.2"/>')
            body.append(
                f'<circle cx="{cx0 + sx * sp * 0.28:.1f}" cy="{cy0 + sy * sp * 0.28:.1f}" r="{max(2.0, sp * 0.12):.1f}" '
                f'fill="{glow}" stroke="{l2}" stroke-width="0.9" filter="url(#glassGlow)"/>'
            )
    elif piece == "ribbon":
        m, notch = 8, 32
        d = (
            f"M {m + notch} {m} L {w - m - notch} {m} "
            f"Q {w - m - notch * 0.4:.1f} {h * 0.28:.1f}, {w - m} {h / 2:.1f} "
            f"Q {w - m - notch * 0.4:.1f} {h * 0.72:.1f}, {w - m - notch} {h - m} "
            f"L {m + notch} {h - m} "
            f"Q {m + notch * 0.4:.1f} {h * 0.72:.1f}, {m} {h / 2:.1f} "
            f"Q {m + notch * 0.4:.1f} {h * 0.28:.1f}, {m + notch} {m} Z"
        )
        body.append(f'<path d="{d}" fill="url(#velvetWell)" fill-opacity="{fa:.2f}" stroke="url(#gothicLead)" stroke-width="3.6"/>')
        body.append(f'<path d="{d}" fill="url(#stainedGlass)" fill-opacity="0.35" style="mix-blend-mode:overlay"/>')
    elif piece == "divider":
        cy = h / 2.0
        body.append(f'<line x1="12" y1="{cy:.1f}" x2="{w - 12}" y2="{cy:.1f}" stroke="url(#gothicLead)" stroke-width="2.0"/>')
        # Pointed Gothic quatrefoil center
        cx = w / 2.0
        q = (
            f"M {cx - 22:.1f} {cy:.1f} Q {cx - 6:.1f} {cy - 3:.1f}, {cx:.1f} {cy - 9:.1f} "
            f"Q {cx + 6:.1f} {cy - 3:.1f}, {cx + 22:.1f} {cy:.1f} "
            f"Q {cx + 6:.1f} {cy + 3:.1f}, {cx:.1f} {cy + 9:.1f} "
            f"Q {cx - 6:.1f} {cy + 3:.1f}, {cx - 22:.1f} {cy:.1f} Z"
        )
        body.append(f'<path d="{q}" fill="url(#stainedGlass)" stroke="url(#gothicLead)" stroke-width="1.6"/>')
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="2.8" fill="{glow}" filter="url(#glassGlow)"/>')
    elif piece == "corner":
        d = (
            f"M 10 10 L {w - 10} 10 C {w * 0.55:.1f} 16, 16 {h * 0.55:.1f}, 10 {h - 10} Z"
        )
        body.append(f'<path d="{d}" fill="url(#stainedGlass)" stroke="url(#gothicLead)" stroke-width="2.6"/>')
        body.append(f'<circle cx="24" cy="24" r="6" fill="{glow}" fill-opacity="0.7" stroke="{l2}" stroke-width="1.4"/>')
    elif piece == "ring":
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.42
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="url(#gothicLead)" stroke-width="5"/>')
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r - 9:.1f}" fill="none" stroke="{l2}" stroke-width="1.6"/>')
        for k in range(12):
            a = k * 2 * math.pi / 12
            x0, y0 = cx + math.cos(a) * (r - 9), cy + math.sin(a) * (r - 9)
            x1_, y1_ = cx + math.cos(a) * r, cy + math.sin(a) * r
            body.append(f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1_:.1f}" y2="{y1_:.1f}" stroke="{lh}" stroke-width="1.3"/>')
    elif piece == "track":
        m = 6
        body.append(f'<rect x="{m}" y="{m}" width="{w - 2*m}" height="{h - 2*m}" rx="2" fill="url(#velvetWell)" stroke="url(#gothicLead)" stroke-width="2.6"/>')
    else:  # ornament, cap
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.36
        # Rose-window Gothic quatrefoil
        for k in range(4):
            a = k * math.pi / 2
            px, py = cx + math.cos(a) * r * 0.45, cy + math.sin(a) * r * 0.45
            body.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{r * 0.42:.1f}" fill="url(#stainedGlass)" stroke="url(#gothicLead)" stroke-width="1.8"/>')
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.22:.1f}" fill="{glow}" stroke="{l2}" stroke-width="1.2" filter="url(#glassGlow)"/>')

    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{defs}{"".join(body)}</svg>'


def _gen_optical_etched(piece: str, w: int, h: int, pal: dict[str, Any], light_angle: float, seed: int) -> str:
    x1, y1, x2, y2 = _grad_endpoints(light_angle)
    lh, lm, l2 = _rgb_hex(pal["line_hi"]), _rgb_hex(pal["line"]), _rgb_hex(pal["line2"])
    fh, fm, fl = _rgb_hex(pal["fill_hi"]), _rgb_hex(pal["fill"]), _rgb_hex(pal["fill_lo"])
    glow = _rgb_hex(pal["glow"])
    fa = pal["fill_alpha"]

    defs = f"""<defs>
      <linearGradient id="glassPane" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{fh}" stop-opacity="{min(1.0, fa * 0.92):.2f}"/>
        <stop offset="48%" stop-color="{fm}" stop-opacity="{fa:.2f}"/>
        <stop offset="100%" stop-color="{fl}" stop-opacity="{min(1.0, fa * 1.05):.2f}"/>
      </linearGradient>
      <linearGradient id="glassSheen" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#ffffff" stop-opacity="0.16"/>
        <stop offset="35%" stop-color="#ffffff" stop-opacity="0.03"/>
        <stop offset="100%" stop-color="#ffffff" stop-opacity="0.0"/>
      </linearGradient>
      <filter id="phosphorGlow" x="-20%" y="-20%" width="140%" height="140%">
        <feGaussianBlur stdDeviation="2.0" result="b1"/>
        <feGaussianBlur stdDeviation="0.6" result="b2"/>
        <feMerge>
          <feMergeNode in="b1"/>
          <feMergeNode in="b2"/>
          <feMergeNode in="SourceGraphic"/>
        </feMerge>
      </filter>
    </defs>"""

    body: list[str] = []
    if piece in ("frame", "frame_line", "slot", "keycap", "card"):
        m = 10 if piece in ("slot", "keycap") else 12
        ch = 10 if piece in ("frame", "frame_line") else 6
        ox0, oy0, ox1, oy1 = m, m, w - m, h - m
        poly = (
            f"M {ox0 + ch} {oy0} L {ox1 - ch} {oy0} L {ox1} {oy0 + ch} L {ox1} {oy1 - ch} "
            f"L {ox1 - ch} {oy1} L {ox0 + ch} {oy1} L {ox0} {oy1 - ch} L {ox0} {oy0 + ch} Z"
        )
        if piece != "frame_line":
            body.append(f'<g data-anchor="well"><path d="{poly}" fill="url(#glassPane)"/></g>')
            body.append(f'<path d="{poly}" fill="url(#glassSheen)" style="mix-blend-mode:screen"/>')
        # Hairline etched outer & inner reticle boundary
        body.append(f'<path d="{poly}" fill="none" stroke="{lm}" stroke-width="1.3" filter="url(#phosphorGlow)"/>')
        in_o = 5
        ip = (
            f"M {ox0 + ch + 2} {oy0 + in_o} L {ox1 - ch - 2} {oy0 + in_o} "
            f"L {ox1 - in_o} {oy0 + ch + 2} L {ox1 - in_o} {oy1 - ch - 2} "
            f"L {ox1 - ch - 2} {oy1 - in_o} L {ox0 + ch + 2} {oy1 - in_o} "
            f"L {ox0 + in_o} {oy1 - ch - 2} L {ox0 + in_o} {oy0 + ch + 2} Z"
        )
        body.append(f'<path d="{ip}" fill="none" stroke="{l2}" stroke-opacity="0.72" stroke-width="0.75"/>')
        # Precision corner optical L-brackets + vernier ticks
        blen = min(22, int(min(w, h) * 0.2))
        for sx, sy, cx0, cy0 in ((1, 1, ox0, oy0), (-1, 1, ox1, oy0), (-1, -1, ox1, oy1), (1, -1, ox0, oy1)):
            body.append(
                f'<path d="M {cx0 + sx * blen} {cy0} L {cx0 + sx * ch} {cy0} L {cx0} {cy0 + sy * ch} L {cx0} {cy0 + sy * blen}" '
                f'fill="none" stroke="{glow}" stroke-width="2.1" filter="url(#phosphorGlow)"/>'
            )
            body.append(f'<circle cx="{cx0 + sx * (ch + 3):.1f}" cy="{cy0 + sy * (ch + 3):.1f}" r="1.4" fill="{glow}"/>')
        # Vernier tick marks along top and bottom rails (center region)
        mid_x0, mid_x1 = int(w * 0.34), int(w * 0.66)
        step = max(6, (mid_x1 - mid_x0) // 6)
        for idx, tx in enumerate(range(mid_x0, mid_x1 + 1, step)):
            tlen = 4.5 if idx % 2 == 0 else 2.5
            body.append(f'<line x1="{tx}" y1="{oy0}" x2="{tx}" y2="{oy0 + tlen:.1f}" stroke="{lh}" stroke-opacity="0.85" stroke-width="0.9"/>')
            body.append(f'<line x1="{tx}" y1="{oy1}" x2="{tx}" y2="{oy1 - tlen:.1f}" stroke="{lh}" stroke-opacity="0.85" stroke-width="0.9"/>')
    elif piece == "ribbon":
        m, notch = 8, 28
        pts = f"{m + notch},{m} {w - m - notch},{m} {w - m},{h / 2:.1f} {w - m - notch},{h - m} {m + notch},{h - m} {m},{h / 2:.1f}"
        body.append(f'<polygon points="{pts}" fill="url(#glassPane)" stroke="{lm}" stroke-width="1.4" filter="url(#phosphorGlow)"/>')
        for tx in range(m + notch + 16, w - m - notch - 12, 18):
            body.append(f'<line x1="{tx}" y1="{m}" x2="{tx}" y2="{m + 4}" stroke="{glow}" stroke-width="0.9"/>')
    elif piece == "divider":
        cy = h / 2.0
        body.append(f'<line x1="10" y1="{cy:.1f}" x2="{w / 2 - 14:.1f}" y2="{cy:.1f}" stroke="{lm}" stroke-width="1.1" filter="url(#phosphorGlow)"/>')
        body.append(f'<line x1="{w / 2 + 14:.1f}" y1="{cy:.1f}" x2="{w - 10}" y2="{cy:.1f}" stroke="{lm}" stroke-width="1.1" filter="url(#phosphorGlow)"/>')
        body.append(f'<circle cx="{w / 2:.1f}" cy="{cy:.1f}" r="5" fill="none" stroke="{glow}" stroke-width="1.2" filter="url(#phosphorGlow)"/>')
        body.append(f'<circle cx="{w / 2:.1f}" cy="{cy:.1f}" r="1.5" fill="{glow}"/>')
    elif piece == "corner":
        body.append(
            f'<path d="M 10 {h - 12} L 10 20 L 20 10 L {w - 12} 10" fill="none" stroke="{glow}" stroke-width="2.2" filter="url(#phosphorGlow)"/>'
        )
        body.append(f'<line x1="18" y1="18" x2="34" y2="18" stroke="{lm}" stroke-width="1.0"/>')
        body.append(f'<line x1="18" y1="18" x2="18" y2="34" stroke="{lm}" stroke-width="1.0"/>')
    elif piece == "ring":
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.42
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="{lm}" stroke-width="1.5" filter="url(#phosphorGlow)"/>')
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r - 8:.1f}" fill="none" stroke="{l2}" stroke-width="0.9"/>')
        for k in range(36):
            a = k * 2 * math.pi / 36
            tl = 8.0 if k % 3 == 0 else 4.0
            body.append(
                f'<line x1="{cx + math.cos(a) * (r - tl):.1f}" y1="{cy + math.sin(a) * (r - tl):.1f}" '
                f'x2="{cx + math.cos(a) * r:.1f}" y2="{cy + math.sin(a) * r:.1f}" stroke="{glow}" stroke-width="{1.2 if k % 3 == 0 else 0.7}"/>'
            )
    elif piece == "track":
        m = 6
        body.append(f'<rect x="{m}" y="{m}" width="{w - 2*m}" height="{h - 2*m}" fill="url(#glassPane)" stroke="{lm}" stroke-width="1.2"/>')
    else:  # ornament, cap
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.32
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="{glow}" stroke-width="1.5" filter="url(#phosphorGlow)"/>')
        body.append(f'<line x1="{cx - r * 1.4:.1f}" y1="{cy:.1f}" x2="{cx + r * 1.4:.1f}" y2="{cy:.1f}" stroke="{lm}" stroke-width="1.0"/>')
        body.append(f'<line x1="{cx:.1f}" y1="{cy - r * 1.4:.1f}" x2="{cx:.1f}" y2="{cy + r * 1.4:.1f}" stroke="{lm}" stroke-width="1.0"/>')

    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{defs}{"".join(body)}</svg>'


def _gen_lacquer_wood(piece: str, w: int, h: int, pal: dict[str, Any], light_angle: float, seed: int) -> str:
    x1, y1, x2, y2 = _grad_endpoints(light_angle)
    lh, lm, ll, l2 = _rgb_hex(pal["line_hi"]), _rgb_hex(pal["line"]), _rgb_hex(pal["line_lo"]), _rgb_hex(pal["line2"])
    fh, fm, fl = _rgb_hex(pal["fill_hi"]), _rgb_hex(pal["fill"]), _rgb_hex(pal["fill_lo"])
    fa = pal["fill_alpha"]

    defs = f"""<defs>
      <linearGradient id="lacquerBody" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{fh}"/>
        <stop offset="42%" stop-color="{fm}"/>
        <stop offset="100%" stop-color="{fl}"/>
      </linearGradient>
      <linearGradient id="goldInlay" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{lh}"/>
        <stop offset="50%" stop-color="{lm}"/>
        <stop offset="100%" stop-color="{ll}"/>
      </linearGradient>
      <linearGradient id="lacquerGloss" x1="0%" y1="0%" x2="0%" y2="100%">
        <stop offset="0%" stop-color="#ffffff" stop-opacity="0.18"/>
        <stop offset="28%" stop-color="#ffffff" stop-opacity="0.02"/>
        <stop offset="100%" stop-color="#000000" stop-opacity="0.18"/>
      </linearGradient>
    </defs>"""

    body: list[str] = []
    if piece in ("frame", "frame_line", "slot", "keycap", "card"):
        m = 10 if piece in ("slot", "keycap") else 13
        ox0, oy0, ox1, oy1 = m, m, w - m, h - m
        if piece != "frame_line":
            body.append(
                f'<rect x="{ox0}" y="{oy0}" width="{ox1 - ox0}" height="{oy1 - oy0}" rx="6" '
                f'fill="url(#lacquerBody)" fill-opacity="{fa:.2f}"/>'
            )
            body.append(
                f'<rect x="{ox0 + 2}" y="{oy0 + 2}" width="{ox1 - ox0 - 4}" height="{oy1 - oy0 - 4}" rx="5" '
                f'fill="url(#lacquerGloss)" style="mix-blend-mode:overlay"/>'
            )
            body.append(
                f'<g data-anchor="well"><rect x="{ox0 + 11}" y="{oy0 + 11}" width="{ox1 - ox0 - 22}" height="{oy1 - oy0 - 22}" fill="none"/></g>'
            )
        # Outer lacquered lip + gold maki-e double inlay
        body.append(
            f'<rect x="{ox0}" y="{oy0}" width="{ox1 - ox0}" height="{oy1 - oy0}" rx="6" '
            f'fill="none" stroke="{l2}" stroke-width="5.2"/>'
        )
        body.append(
            f'<rect x="{ox0 + 2.5:.1f}" y="{oy0 + 2.5:.1f}" width="{ox1 - ox0 - 5}" height="{oy1 - oy0 - 5}" rx="4.5" '
            f'fill="none" stroke="url(#goldInlay)" stroke-width="2.0"/>'
        )
        body.append(
            f'<rect x="{ox0 + 7.5:.1f}" y="{oy0 + 7.5:.1f}" width="{ox1 - ox0 - 15}" height="{oy1 - oy0 - 15}" rx="2.5" '
            f'fill="none" stroke="url(#goldInlay)" stroke-opacity="0.72" stroke-width="1.0"/>'
        )
        # Mitered joinery corner lines + gold maki-e Bézier scrollwork
        sc = min(22.0, min(w, h) * 0.18)
        for sx, sy, cx0, cy0 in ((1, 1, ox0 + 3, oy0 + 3), (-1, 1, ox1 - 3, oy0 + 3),
                                 (-1, -1, ox1 - 3, oy1 - 3), (1, -1, ox0 + 3, oy1 - 3)):
            body.append(
                f'<line x1="{cx0 - sx * 2:.1f}" y1="{cy0 - sy * 2:.1f}" x2="{cx0 + sx * 6:.1f}" y2="{cy0 + sy * 6:.1f}" '
                f'stroke="{l2}" stroke-width="1.2"/>'
            )
            sp = sample_cubic_chain(
                (cx0 + sx * sc, cy0 + sy * 4.5),
                (cx0 + sx * sc * 0.45, cy0 + sy * 4.5),
                (cx0 + sx * 4.5, cy0 + sy * sc * 0.45),
                (cx0 + sx * 4.5, cy0 + sy * sc),
                steps=14,
            )
            body.append(f'<path d="{tapered_bezier_svg_path(sp, [0.7, 2.2, 2.6, 2.2, 0.7])}" fill="url(#goldInlay)"/>')
    elif piece == "ribbon":
        m, notch = 8, 28
        pts = f"{m + notch},{m} {w - m - notch},{m} {w - m},{h / 2:.1f} {w - m - notch},{h - m} {m + notch},{h - m} {m},{h / 2:.1f}"
        body.append(f'<polygon points="{pts}" fill="url(#lacquerBody)" fill-opacity="{fa:.2f}" stroke="{l2}" stroke-width="4.5"/>')
        body.append(f'<polygon points="{pts}" fill="none" stroke="url(#goldInlay)" stroke-width="1.8"/>')
    elif piece == "divider":
        cy = h / 2.0
        sp = sample_cubic_chain((12, cy), (w * 0.35, cy), (w * 0.65, cy), (w - 12, cy), steps=20)
        body.append(f'<path d="{tapered_bezier_svg_path(sp, [0.5, 2.4, 3.0, 2.4, 0.5])}" fill="url(#goldInlay)"/>')
        body.append(f'<ellipse cx="{w / 2:.1f}" cy="{cy:.1f}" rx="12" ry="5.5" fill="url(#lacquerBody)" stroke="url(#goldInlay)" stroke-width="1.6"/>')
    elif piece == "corner":
        sp = sample_cubic_chain((w - 12, 16), (24, 16), (16, 24), (16, h - 12), steps=18)
        body.append(f'<path d="{tapered_bezier_svg_path(sp, [1.2, 4.2, 5.2, 4.2, 1.2])}" fill="url(#goldInlay)"/>')
    elif piece == "ring":
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.42
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="{l2}" stroke-width="7"/>')
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="url(#goldInlay)" stroke-width="2.6"/>')
    elif piece == "track":
        m = 6
        body.append(f'<rect x="{m}" y="{m}" width="{w - 2*m}" height="{h - 2*m}" rx="4" fill="url(#lacquerBody)" stroke="url(#goldInlay)" stroke-width="2.2"/>')
    else:  # ornament, cap
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.34
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="url(#lacquerBody)" stroke="url(#goldInlay)" stroke-width="2.8"/>')
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.55:.1f}" fill="none" stroke="{lh}" stroke-width="1.3"/>')

    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{defs}{"".join(body)}</svg>'


def _gen_carved_stone(piece: str, w: int, h: int, pal: dict[str, Any], light_angle: float, seed: int) -> str:
    x1, y1, x2, y2 = _grad_endpoints(light_angle)
    lh, lm, ll, l2 = _rgb_hex(pal["line_hi"]), _rgb_hex(pal["line"]), _rgb_hex(pal["line_lo"]), _rgb_hex(pal["line2"])
    fh, fm, fl = _rgb_hex(pal["fill_hi"]), _rgb_hex(pal["fill"]), _rgb_hex(pal["fill_lo"])
    fa = pal["fill_alpha"]

    defs = f"""<defs>
      <linearGradient id="stoneBevel" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{lh}"/>
        <stop offset="48%" stop-color="{lm}"/>
        <stop offset="100%" stop-color="{l2}"/>
      </linearGradient>
      <linearGradient id="stoneWell" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
        <stop offset="0%" stop-color="{fl}"/>
        <stop offset="55%" stop-color="{fm}"/>
        <stop offset="100%" stop-color="{fh}"/>
      </linearGradient>
      <filter id="chiselEdge" x="-6%" y="-6%" width="112%" height="112%">
        <feTurbulence type="fractalNoise" baseFrequency="0.06" numOctaves="3" seed="{seed}" result="n"/>
        <feDisplacementMap in="SourceGraphic" in2="n" scale="2.2" xChannelSelector="R" yChannelSelector="G"/>
      </filter>
    </defs>"""

    body: list[str] = []
    if piece in ("frame", "frame_line", "slot", "keycap", "card"):
        m = 10 if piece in ("slot", "keycap") else 12
        bw = 11 if piece in ("frame", "frame_line") else 8
        ox0, oy0, ox1, oy1 = m, m, w - m, h - m
        ix0, iy0, ix1, iy1 = ox0 + bw, oy0 + bw, ox1 - bw, oy1 - bw
        outer_d = f"M {ox0 + 6} {oy0} L {ox1 - 6} {oy0} L {ox1} {oy0 + 6} L {ox1} {oy1 - 6} L {ox1 - 6} {oy1} L {ox0 + 6} {oy1} L {ox0} {oy1 - 6} L {ox0} {oy0 + 6} Z"
        inner_d = f"M {ix0 + 3} {iy0} L {ix1 - 3} {iy0} L {ix1} {iy0 + 3} L {ix1} {iy1 - 3} L {ix1 - 3} {iy1} L {ix0 + 3} {iy1} L {ix0} {iy1 - 3} L {ix0} {iy0 + 3} Z"
        if piece == "frame_line":
            body.append(
                f'<path d="{outer_d} {inner_d}" fill-rule="evenodd" fill="url(#stoneBevel)" stroke="{l2}" stroke-width="1.5" filter="url(#chiselEdge)"/>'
            )
        else:
            body.append(f'<path d="{outer_d}" fill="url(#stoneBevel)" stroke="{l2}" stroke-width="1.6" filter="url(#chiselEdge)"/>')
            body.append(f'<g data-anchor="well"><path d="{inner_d}" fill="url(#stoneWell)" fill-opacity="{fa:.2f}"/></g>')
            body.append(f'<path d="{inner_d}" fill="none" stroke="#000000" stroke-opacity="0.58" stroke-width="2.6"/>')
            body.append(f'<path d="{inner_d}" fill="none" stroke="{lh}" stroke-opacity="0.45" stroke-width="1.0"/>')
        # Chiseled V-groove ashlar corner quoins + carved meander relief
        q = min(26, int(min(w, h) * 0.2))
        for sx, sy, cx0, cy0 in ((1, 1, ox0, oy0), (-1, 1, ox1, oy0), (-1, -1, ox1, oy1), (1, -1, ox0, oy1)):
            body.append(f'<line x1="{cx0 + sx * q}" y1="{cy0}" x2="{cx0 + sx * q}" y2="{cy0 + sy * bw}" stroke="{l2}" stroke-width="1.5"/>')
            body.append(f'<line x1="{cx0 + sx * (q + 1.5):.1f}" y1="{cy0}" x2="{cx0 + sx * (q + 1.5):.1f}" y2="{cy0 + sy * bw}" stroke="{lh}" stroke-opacity="0.55" stroke-width="0.9"/>')
            body.append(f'<line x1="{cx0}" y1="{cy0 + sy * q}" x2="{cx0 + sx * bw}" y2="{cy0 + sy * q}" stroke="{l2}" stroke-width="1.5"/>')
            body.append(f'<line x1="{cx0}" y1="{cy0 + sy * (q + 1.5):.1f}" x2="{cx0 + sx * bw}" y2="{cy0 + sy * (q + 1.5):.1f}" stroke="{lh}" stroke-opacity="0.55" stroke-width="0.9"/>')
            # Carved corner diamond relief
            dx, dy = cx0 + sx * (bw * 0.52), cy0 + sy * (bw * 0.52)
            r = max(2.5, bw * 0.28)
            body.append(
                f'<polygon points="{dx:.1f},{dy - r:.1f} {dx + r:.1f},{dy:.1f} {dx:.1f},{dy + r:.1f} {dx - r:.1f},{dy:.1f}" '
                f'fill="{lh}" stroke="{l2}" stroke-width="1.0"/>'
            )
    elif piece == "ribbon":
        m, notch = 8, 28
        pts = f"{m + notch},{m} {w - m - notch},{m} {w - m},{h / 2:.1f} {w - m - notch},{h - m} {m + notch},{h - m} {m},{h / 2:.1f}"
        body.append(f'<polygon points="{pts}" fill="url(#stoneWell)" fill-opacity="{fa:.2f}" stroke="url(#stoneBevel)" stroke-width="5.5" filter="url(#chiselEdge)"/>')
    elif piece == "divider":
        cy = h / 2.0
        body.append(f'<line x1="12" y1="{cy:.1f}" x2="{w - 12}" y2="{cy:.1f}" stroke="url(#stoneBevel)" stroke-width="3.2" filter="url(#chiselEdge)"/>')
        cx = w / 2.0
        body.append(f'<polygon points="{cx - 14:.1f},{cy:.1f} {cx:.1f},{cy - 8:.1f} {cx + 14:.1f},{cy:.1f} {cx:.1f},{cy + 8:.1f}" fill="url(#stoneBevel)" stroke="{l2}" stroke-width="1.3"/>')
    elif piece == "corner":
        d = f"M 10 16 L 16 10 L {w - 10} 10 L {w - 10} 24 L 24 24 L 24 {h - 10} L 10 {h - 10} Z"
        body.append(f'<path d="{d}" fill="url(#stoneBevel)" stroke="{l2}" stroke-width="1.6" filter="url(#chiselEdge)"/>')
    elif piece == "ring":
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.42
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="url(#stoneBevel)" stroke-width="9" filter="url(#chiselEdge)"/>')
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r + 4.5:.1f}" fill="none" stroke="{l2}" stroke-width="1.2"/>')
    elif piece == "track":
        m = 6
        body.append(f'<rect x="{m}" y="{m}" width="{w - 2*m}" height="{h - 2*m}" rx="2" fill="url(#stoneWell)" stroke="url(#stoneBevel)" stroke-width="3.6" filter="url(#chiselEdge)"/>')
    else:  # ornament, cap
        cx, cy, r = w / 2.0, h / 2.0, min(w, h) * 0.35
        pts = " ".join(f"{cx + r * math.cos(k * math.pi / 4):.1f},{cy + r * math.sin(k * math.pi / 4):.1f}" for k in range(8))
        body.append(f'<polygon points="{pts}" fill="url(#stoneBevel)" stroke="{l2}" stroke-width="1.6" filter="url(#chiselEdge)"/>')

    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{defs}{"".join(body)}</svg>'


_FAMILY_GENERATORS = {
    "riveted_brass": _gen_riveted_brass,
    "deckled_washi": _gen_deckled_washi,
    "leaded_gothic": _gen_leaded_gothic,
    "optical_etched": _gen_optical_etched,
    "lacquer_wood": _gen_lacquer_wood,
    "carved_stone": _gen_carved_stone,
}


def build_architectural_svg(
    family: str,
    piece: str = "frame",
    size: tuple[int, int] = (192, 192),
    palette: dict[str, Any] | None = None,
    light_angle: float = -45.0,
    seed: int = 7,
) -> str:
    """Generate a high-craft architectural ornament SVG for one of the 6 built-in families."""
    fam = family.strip().lower()
    if fam not in _FAMILY_GENERATORS:
        raise ValueError(f"Unknown architectural family '{family}' (expected one of {', '.join(ARCHITECTURAL_FAMILIES)})")
    pal = _resolve_palette(palette)
    return _FAMILY_GENERATORS[fam](piece, int(size[0]), int(size[1]), pal, float(light_angle), int(seed))


# --------------------------------------------------------------------------- Declarative .craft.json compiler
def craft_to_svg(spec: dict[str, Any]) -> tuple[str, tuple[int, int], dict[str, Any]]:
    """Compile a declarative `.craft.json` recipe into `(svg_text, (w, h), explicit_anchors)`."""
    sz = spec.get("size") or [256, 256]
    w, h = (int(sz), int(sz)) if isinstance(sz, (int, float)) else (int(sz[0]), int(sz[1]))
    explicit_anchors = dict(spec.get("anchors") or {})

    if "generator" in spec:
        svg = build_architectural_svg(
            family=spec["generator"],
            piece=spec.get("piece", "frame"),
            size=(w, h),
            palette=spec.get("palette") or spec.get("shape"),
            light_angle=float(spec.get("light_angle", -45.0)),
            seed=int(spec.get("seed", 7)),
        )
        return svg, (w, h), explicit_anchors

    defs_parts: list[str] = []
    for flt in spec.get("filters") or []:
        fid = flt.get("id", "f0")
        kind = flt.get("kind", "blur")
        if kind == "blur":
            defs_parts.append(f'<filter id="{fid}"><feGaussianBlur stdDeviation="{float(flt.get("sigma", 2.0))}"/></filter>')
        elif kind == "wobble":
            defs_parts.append(
                f'<filter id="{fid}"><feTurbulence type="fractalNoise" baseFrequency="{float(flt.get("freq", 0.05))}" '
                f'numOctaves="{int(flt.get("octaves", 2))}" seed="{int(flt.get("seed", 7))}" result="n"/>'
                f'<feDisplacementMap in="SourceGraphic" in2="n" scale="{float(flt.get("scale", 3.0))}"/></filter>'
            )
        elif kind == "bevel":
            defs_parts.append(
                f'<filter id="{fid}"><feTurbulence type="fractalNoise" baseFrequency="{float(flt.get("freq", 0.05))}" '
                f'numOctaves="2" seed="{int(flt.get("seed", 7))}" result="n"/>'
                f'<feSpecularLighting in="n" surfaceScale="1.5" specularConstant="0.7" specularExponent="20" lighting-color="#ffffff" result="s">'
                f'<feDistantLight azimuth="135" elevation="50"/></feSpecularLighting>'
                f'<feComposite in="s" in2="SourceAlpha" operator="in" result="m"/>'
                f'<feBlend in="SourceGraphic" in2="m" mode="screen"/></filter>'
            )

    layer_parts: list[str] = []
    for layer in spec.get("layers") or []:
        kind = layer.get("kind", "path")
        attrs = []
        if layer.get("anchor"):
            attrs.append(f'data-anchor="{layer["anchor"]}"')
        if layer.get("opacity") is not None:
            attrs.append(f'opacity="{float(layer["opacity"]):.3f}"')
        if layer.get("filter"):
            attrs.append(f'filter="url(#{layer["filter"]})"')
        if layer.get("blend_mode"):
            attrs.append(f'style="mix-blend-mode:{layer["blend_mode"]}"')
        g_open = f'<g {" ".join(attrs)}>' if attrs else "<g>"

        fill = layer.get("fill", "none")
        stroke = layer.get("stroke", "none")
        sw = float(layer.get("stroke_width", 2.0))

        if kind == "rect":
            x, y, rw, rh = layer.get("x", 0), layer.get("y", 0), layer.get("w", w), layer.get("h", h)
            rx = layer.get("rx", 0)
            el = f'<rect x="{x}" y="{y}" width="{rw}" height="{rh}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        elif kind == "circle":
            el = f'<circle cx="{layer["cx"]}" cy="{layer["cy"]}" r="{layer["r"]}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        elif kind == "bezier":
            pts = layer.get("points") or []
            if len(pts) >= 4:
                d = f"M {pts[0][0]} {pts[0][1]} C {pts[1][0]} {pts[1][1]}, {pts[2][0]} {pts[2][1]}, {pts[3][0]} {pts[3][1]}"
            else:
                d = layer.get("d", "")
            el = f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
        elif kind == "tapered_stroke":
            pts = [tuple(p) for p in (layer.get("points") or [])]
            if len(pts) == 4 and layer.get("cubic", True):
                pts = sample_cubic_chain(pts[0], pts[1], pts[2], pts[3], steps=int(layer.get("steps", 20)))
            widths = layer.get("widths") or [0.5, 4.0, 0.5]
            d = tapered_bezier_svg_path(pts, widths)
            el = f'<path d="{d}" fill="{fill if fill != "none" else stroke}"/>'
        elif kind == "path":
            el = f'<path d="{layer.get("d", "")}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        else:
            continue
        layer_parts.append(f"{g_open}{el}</g>")

    defs_xml = f"<defs>{''.join(defs_parts)}</defs>" if defs_parts else ""
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{defs_xml}{"".join(layer_parts)}</svg>'
    return svg, (w, h), explicit_anchors


# --------------------------------------------------------------------------- CLI
def _emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def _parse_size_arg(raw: str | None) -> tuple[int, int] | None:
    if not raw:
        return None
    m = re.match(r"^\s*(\d+)\s*[xX,]\s*(\d+)\s*$", raw)
    if not m:
        raise ValueError(f"Invalid --size '{raw}' (expected WxH, e.g. 256x256)")
    return (int(m.group(1)), int(m.group(2)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render SVG or .craft.json into RGBA PNG + sidecars")
    ap.add_argument("target", help="<identity>/<piece>")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--svg", help="path to input .svg file")
    src.add_argument("--craft", help="path to input .craft.json recipe")
    ap.add_argument("--size", default=None, help="override logical size WxH (e.g. 256x128)")
    ap.add_argument("--scale", type=float, default=2.0, help="rasterization scale factor (default 2)")
    ap.add_argument("--backend", choices=("auto", "chromium", "python"), default="auto")
    ap.add_argument("--art", default="assets/ui/art", help="root art output directory")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    if "/" not in a.target:
        return _emit("fail", "name the piece as <identity>/<piece>", "python kit/ui/svg_render.py <id>/<piece> --svg file.svg")
    ident, piece = a.target.split("/", 1)

    try:
        size_override = _parse_size_arg(a.size)
    except ValueError as exc:
        return _emit("fail", str(exc), "pass --size WxH such as 256x256")

    explicit_anchors: dict[str, Any] = {}
    generator_name: str | None = None
    source_path: str

    if a.svg:
        source_path = a.svg
        if not os.path.isfile(source_path):
            return _emit("fail", f"SVG file not found: {source_path}", "check the --svg path")
        with open(source_path, encoding="utf-8") as fh:
            svg_text = fh.read()
        size = size_override
    else:
        source_path = a.craft
        if not os.path.isfile(source_path):
            return _emit("fail", f"craft recipe not found: {source_path}", "check the --craft path")
        with open(source_path, encoding="utf-8") as fh:
            craft_spec = json.load(fh)
        generator_name = craft_spec.get("generator")
        svg_text, craft_size, explicit_anchors = craft_to_svg(craft_spec)
        size = size_override or craft_size

    try:
        img, info = render_svg(svg_text, size=size, scale=a.scale, backend=a.backend)
    except Exception as exc:  # noqa: BLE001
        return _emit("fail", f"SVG render failed: {exc}", "verify the SVG syntax or try --backend python")

    out_dir = os.path.join(a.art, ident) if os.path.isabs(a.art) else os.path.join(ROOT, a.art, ident)
    os.makedirs(out_dir, exist_ok=True)
    out_png = os.path.join(out_dir, f"{piece}.png")
    img.save(out_png)

    # Merge explicit craft anchors (scaled to output pixels) with SVG data-anchor extractions
    anchors_map = dict(info.get("anchors") or {})
    for aname, aval in explicit_anchors.items():
        if isinstance(aval, dict) and all(k in aval for k in ("x", "y", "w", "h")):
            anchors_map[aname] = {
                "x": int(round(aval["x"] * a.scale)),
                "y": int(round(aval["y"] * a.scale)),
                "w": max(1, int(round(aval["w"] * a.scale))),
                "h": max(1, int(round(aval["h"] * a.scale))),
            }
        else:
            anchors_map[aname] = aval

    anchors_file: str | None = None
    if anchors_map:
        anchors_file = f"{piece}.anchors.json"
        anchors_doc = {"schema": 1, "size": list(img.size), "anchors": anchors_map}
        with open(os.path.join(out_dir, anchors_file), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(anchors_doc, fh, indent=1)

    rel_src = os.path.relpath(source_path, ROOT).replace("\\", "/") if os.path.exists(source_path) else source_path
    sidecar = {
        "schema": 1,
        "route": "svg",
        "source": rel_src,
        "kind": "craft" if a.craft else "svg",
        "generator": generator_name,
        "backend": info["backend"],
        "browser": info["browser"],
        "scale": a.scale,
        "size": list(img.size),
        "anchors_file": anchors_file,
    }
    sidecar_path = os.path.join(out_dir, f"{piece}.svg.json")
    with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sidecar, fh, indent=1)

    return _emit(
        "pass",
        f"{ident}/{piece}: rendered {img.width}x{img.height} RGBA via {info['backend']}"
        + (f" ({info['browser']})" if info["browser"] else "")
        + (f", {len(anchors_map)} anchor(s)" if anchors_map else ""),
        f"inspect {os.path.relpath(out_png, ROOT) if not os.path.isabs(a.art) else out_png}; use as art:{ident}/{piece}",
        output=out_png,
        sidecar=sidecar_path,
        backend=info["backend"],
        size=list(img.size),
        anchors=list(anchors_map.keys()),
    )


if __name__ == "__main__":
    raise SystemExit(main())
