"""patterns.py — Seamless Tileable Micro-Patterns & Dissolve Alpha Masks for Parallax UI v10 (Pillar A).

Generates 13 mathematically periodic tileable textures & dissolve masks designed for Roblox
`ScaleType = Tile`, `UIGradient` wipes, and `uifx.py` / `flow.py` shader dissolves:

  Decorative Micro-Patterns (9):
    - guilloche         : intricate banknote/horological overlapping sinusoidal ribbon weave
    - seigaiha          : traditional Japanese concentric scalloped wave arcs
    - asanoha           : traditional Japanese hemp-leaf 6-point star tessellation
    - kikko             : traditional Japanese nested tortoiseshell hexagon lattice
    - art_deco_fan      : Gatsby/BioShock layered scalloped fan ribs with radiating spokes
    - topo_contour      : topographic elevation map with major/minor isoline contours
    - tactical_hex      : crisp sci-fi honeycomb hex lattice with micro-chamfers & pips
    - halftone_rosette  : 45-degree rotated periodic print halftone dot rosette
    - crt_subpixel      : RGB phosphor aperture-grille subpixel triads & scanlines

  Dissolve Alpha Masks (4):
    - ink_wash_mask     : organic sumi-e ink-bleed domain-warped dissolve mask
    - burn_dissolve_mask: charred turbulent ridge burn dissolve mask
    - shatter_voronoi_mask: toroidal Voronoi crystalline shard fracture dissolve mask
    - radial_wipe_mask  : periodic radial iris/shutter wipe mask

CLI:
    python kit/ui/patterns.py <identity>/<piece> --pattern <name>
        [--size 256] [--color #hex] [--bg #hex] [--scale 1.0] [--seed 7] [--art assets/ui/art]

Python API:
    from patterns import generate_pattern, check_seam_continuity, PATTERNS
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from typing import Any

import numpy as np
from PIL import Image
from scipy import ndimage

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(KIT)

TILE_PATTERNS = (
    "guilloche",
    "seigaiha",
    "asanoha",
    "kikko",
    "art_deco_fan",
    "topo_contour",
    "tactical_hex",
    "halftone_rosette",
    "crt_subpixel",
)

DISSOLVE_MASKS = (
    "ink_wash_mask",
    "burn_dissolve_mask",
    "shatter_voronoi_mask",
    "radial_wipe_mask",
)

PATTERNS = TILE_PATTERNS + DISSOLVE_MASKS


# --------------------------------------------------------------------------- Color & periodic utilities
def _parse_hex_rgba(color: str | None, default: tuple[float, float, float, float]) -> np.ndarray:
    if not isinstance(color, str):
        return np.array(default, dtype=np.float32)
    s = color.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s) + "ff"
    elif len(s) == 4:
        s = "".join(c * 2 for c in s)
    elif len(s) == 6:
        s = s + "ff"
    if len(s) == 8:
        try:
            return np.array(
                [int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0, int(s[6:8], 16) / 255.0],
                dtype=np.float32,
            )
        except ValueError:
            pass
    return np.array(default, dtype=np.float32)


def _coords(size: int) -> tuple[np.ndarray, np.ndarray]:
    """Periodic pixel-center coordinates (u, v) in (0, 1) with exact wrap step 1/size."""
    g = (np.arange(size, dtype=np.float32) + 0.5) / float(size)
    u, v = np.meshgrid(g, g)
    return u, v


def _smoothstep(edge0: float | np.ndarray, edge1: float | np.ndarray, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / np.maximum(1e-6, edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _aa_line(dist: np.ndarray, half_width: float, aa: float) -> np.ndarray:
    """Anti-aliased stroke coverage in [0, 1] from unsigned distance field."""
    return 1.0 - _smoothstep(max(0.0, half_width - aa), half_width + aa, np.abs(dist))


def _periodic_fbm(
    size: int,
    rng: np.random.Generator,
    octaves: tuple[tuple[float, float], ...],
) -> np.ndarray:
    """Zero-mean, unit-std strictly periodic (toroidal) fractal noise via wrapped Gaussian filters."""
    acc = np.zeros((size, size), dtype=np.float32)
    for sigma, weight in octaves:
        raw = rng.standard_normal((size, size)).astype(np.float32)
        sm = ndimage.gaussian_filter(raw, sigma=max(0.6, float(sigma)), mode="wrap")
        std = float(np.std(sm))
        if std > 1e-6:
            sm /= std
        acc += sm * float(weight)
    std = float(np.std(acc))
    if std > 1e-6:
        acc /= std
    return acc


def _centered_hex_lattice(u: np.ndarray, v: np.ndarray, scale: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute local offset (lx, ly) to nearest regular hex center on a strictly periodic square torus.

    Returns (lx, ly, d1, d2) where (lx, ly) is in hex-spacing units (nearest neighbor distance = 1.0),
    d1 is Euclidean distance to nearest center, and d2 is distance to second-nearest center.
    """
    # Regular hex lattice has aspect ratio H_2 / W_h = sqrt(3); pick integer (nx, ny) matching sqrt(3)
    ny = max(2, int(round(3.5 * max(0.25, scale))))
    nx = max(3, int(round(ny * math.sqrt(3.0))))
    # Aspect ratio of the periodic box in hex-spacing units
    sx = float(nx)
    sy = float(ny) * math.sqrt(3.0)
    px = u * sx
    py = v * sy

    # Centered rectangular lattice = Union of Grid A (i, j*sqrt(3)) and Grid B (i+0.5, (j+0.5)*sqrt(3))
    r3 = math.sqrt(3.0)
    # Candidate nearest center on Grid A
    ax = np.round(px)
    ay = np.round(py / r3) * r3
    dx_a = px - ax
    dy_a = py - ay
    da = np.hypot(dx_a, dy_a)

    # Candidate nearest center on Grid B
    bx = np.floor(px) + 0.5
    by = (np.floor(py / r3) + 0.5) * r3
    # Check nearest among (bx +/- 0/1) not needed because floor+0.5 is exact nearest half-integer!
    dx_b = px - bx
    dy_b = py - by
    db = np.hypot(dx_b, dy_b)

    use_a = da <= db
    lx = np.where(use_a, dx_a, dx_b).astype(np.float32)
    ly = np.where(use_a, dy_a, dy_b).astype(np.float32)

    # Compute exact distance to nearest and second-nearest lattice center for crisp hex boundary SDF
    # Neighbor offsets around the winning center: (0,0) plus 6 hex neighbors at radius 1.0
    nbrs = (
        (1.0, 0.0),
        (-1.0, 0.0),
        (0.5, 0.5 * r3),
        (-0.5, 0.5 * r3),
        (0.5, -0.5 * r3),
        (-0.5, -0.5 * r3),
    )
    d1 = np.hypot(lx, ly).astype(np.float32)
    d2 = np.full_like(d1, 1e6, dtype=np.float32)
    for ox, oy in nbrs:
        dn = np.hypot(lx - ox, ly - oy)
        d2 = np.minimum(d2, dn)
    return lx, ly, d1, d2


def _hex_apothem_radius(lx: np.ndarray, ly: np.ndarray) -> np.ndarray:
    """Normalized hexagonal radius in [0, 1] (0 at center, 1.0 on the 6 flat hex edges)."""
    ax = np.abs(lx)
    ay = np.abs(ly)
    # Hex with flat sides along x = +/-0.5 and tilted sides at 60 deg
    h = np.maximum(ax, 0.5 * ax + (math.sqrt(3.0) * 0.5) * ay)
    return (h * 2.0).astype(np.float32)


def _blend_pattern(
    field: np.ndarray,
    fg_rgba: np.ndarray,
    bg_rgba: np.ndarray,
) -> Image.Image:
    """Composite a scalar coverage field in [0, 1] using straight-alpha blend of fg over bg."""
    t = np.clip(field, 0.0, 1.0).astype(np.float32)
    out_a = bg_rgba[3] * (1.0 - t) + fg_rgba[3] * t
    num = bg_rgba[:3] * bg_rgba[3] * (1.0 - t)[..., None] + fg_rgba[:3] * fg_rgba[3] * t[..., None]
    out_rgb = np.where(out_a[..., None] > 1e-5, num / np.maximum(out_a[..., None], 1e-5), 0.0)
    merged = np.concatenate([np.clip(out_rgb, 0.0, 1.0), np.clip(out_a, 0.0, 1.0)[..., None]], axis=-1)
    return Image.fromarray(np.clip(np.round(merged * 255.0), 0, 255).astype(np.uint8), "RGBA")


# --------------------------------------------------------------------------- 9 Decorative Micro-Patterns
def _gen_guilloche(size: int, scale: float, seed: int) -> np.ndarray:
    u, v = _coords(size)
    k = max(2, int(round(4 * max(0.25, scale))))
    m = max(2, int(round(3 * max(0.25, scale))))
    tau = 2.0 * math.pi
    px = 1.0 / float(size)
    cov = np.zeros((size, size), dtype=np.float32)

    # Layered intertwining spirograph/banknote sinusoidal ribbons
    for phase_i in range(4):
        ph = phase_i * (math.pi * 0.25) + (seed % 7) * 0.08
        wave1 = np.sin(tau * (k * u + 0.18 * np.sin(tau * m * v + ph)))
        wave2 = np.sin(tau * (k * u - 0.18 * np.sin(tau * m * v - ph) + 0.5))
        # Fine line around zero-crossings normalized by analytical gradient magnitude
        d1 = np.abs(wave1) / (tau * k * px * 1.35)
        d2 = np.abs(wave2) / (tau * k * px * 1.35)
        s1 = _aa_line(d1, 0.75, 0.75) * (0.65 if phase_i % 2 == 0 else 0.42)
        s2 = _aa_line(d2, 0.75, 0.75) * (0.65 if phase_i % 2 == 0 else 0.42)
        cov = np.maximum(cov, np.maximum(s1, s2))

    # Secondary cross-weave harmonic rosettes
    ros = np.sin(tau * (m * v + 0.14 * np.cos(tau * k * u)))
    d_ros = np.abs(ros) / (tau * m * px * 1.45)
    cov = np.maximum(cov, _aa_line(d_ros, 0.65, 0.75) * 0.55)
    return np.clip(cov, 0.0, 1.0)


def _gen_seigaiha(size: int, scale: float, _seed: int) -> np.ndarray:
    u, v = _coords(size)
    nx = max(2, int(round(4 * max(0.25, scale))))
    # Even number of half-rows guarantees exact half-drop periodic wrap
    ny_half = max(4, int(round(8 * max(0.25, scale))))
    if ny_half % 2 != 0:
        ny_half += 1

    # Evaluate overlapping scalloped circles from back (top) to front (bottom) on the torus
    # Each wave row j has centers at x = (i + 0.5*(j%2))/nx, y = j/ny_half
    # Circle radius in tile units: R = 0.5 / nx in X; keep isotropic in pixel space!
    # So express coordinates in nx-units: x in [0, nx), y in [0, ny_half * 0.5)
    # Wait: to keep circles round while tiling periodically, match row spacing = 0.5/nx -> ny_half = 2*nx!
    ny_half = 2 * nx
    px_u = 1.0 / float(size)
    # Radius of outer scallop = 0.54 / nx
    rad = 0.54 / float(nx)
    stroke_w = max(px_u * 1.25, rad * 0.085)
    aa = px_u * 1.15

    # Only rows near v (j from floor(v*ny_half) - 2 to floor(v*ny_half) + 2) can overlap pixel v!
    # Loop from back-to-front relative to v so lower rows occlude upper rows cleanly
    row_base = np.floor(v * ny_half).astype(np.int32)
    cov = np.zeros((size, size), dtype=np.float32)

    for dj in (-2, -1, 0, 1, 2):
        j = row_base + dj
        j_mod = j % ny_half
        cy = (j.astype(np.float32) + 0.5) / float(ny_half)
        shift_x = np.where((j_mod % 2) == 1, 0.5, 0.0).astype(np.float32)
        # Nearest column center in this row (periodic in u)
        col = np.floor(u * nx - shift_x + 0.5)
        cx = (col + shift_x) / float(nx)
        dx = u - cx
        dx = dx - np.round(dx)  # toroidal wrap
        dy = v - cy
        r = np.hypot(dx, dy)

        inside = 1.0 - _smoothstep(rad - aa, rad + aa, r)
        # 4 concentric wave rings inside each scallop
        rings = np.zeros_like(r)
        for frac in (1.0, 0.76, 0.52, 0.28):
            rings = np.maximum(rings, _aa_line(r - rad * frac, stroke_w * 0.5, aa))
        # Subtle core dot
        rings = np.maximum(rings, (1.0 - _smoothstep(rad * 0.10 - aa, rad * 0.10 + aa, r)) * 0.75)

        # Back-to-front occlusion: the closer scallop masks out everything behind it
        cov = cov * (1.0 - inside) + rings * inside

    return np.clip(cov, 0.0, 1.0)


def _gen_asanoha(size: int, scale: float, _seed: int) -> np.ndarray:
    u, v = _coords(size)
    lx, ly, d1, d2 = _centered_hex_lattice(u, v, scale)
    px_scale = max(2, int(round(3.5 * max(0.25, scale)))) * math.sqrt(3.0) / float(size)
    aa = max(0.010, px_scale * 1.2)
    w_outer = max(0.022, px_scale * 1.1)
    w_inner = max(0.015, px_scale * 0.85)

    # 1. Outer hexagon border
    border = _aa_line(d2 - d1, w_outer, aa)

    # 2. 6 primary spokes from center to vertices (every 60 deg starting at 30 deg)
    #    and 6 secondary spokes from center to edge midpoints (every 60 deg starting at 0 deg)
    # Distance from point (lx, ly) to line at angle theta is |lx*sin(theta) - ly*cos(theta)|
    spokes = np.zeros_like(d1)
    for k in range(6):
        ang_v = math.radians(30.0 + k * 60.0)
        d_line = np.abs(lx * math.sin(ang_v) - ly * math.cos(ang_v))
        spokes = np.maximum(spokes, _aa_line(d_line, w_outer * 0.72, aa))

        ang_m = math.radians(k * 60.0)
        d_mid = np.abs(lx * math.sin(ang_m) - ly * math.cos(ang_m))
        spokes = np.maximum(spokes, _aa_line(d_mid, w_inner * 0.65, aa) * 0.80)

    # 3. Connecting kite facets (triangle edges from hex vertices to inner midpoint star)
    # In each 60-degree wedge, fold polar angle into [-30, 30] deg
    theta = np.arctan2(ly, lx)
    wedge = ((theta + math.pi / 6.0) % (math.pi / 3.0)) - (math.pi / 6.0)
    wx = d1 * np.cos(wedge)
    wy = np.abs(d1 * np.sin(wedge))
    # Vertex is at (0.5 / cos(30), 0.5 * tan(30)) = (0.57735, 0.28868)? Wait: flat side is at x = 0.5!
    # Edge midpoint is at (0.5, 0), vertex is at (0.5, 0.5*tan(30)=0.28868).
    # Inner star ridge runs from vertex (0.5, 0.28868) to inner point (0.28868, 0) (classic asanoha facet!)
    ax0, ay0 = 0.5, 0.5 / math.sqrt(3.0)
    bx0, by0 = 0.26, 0.0
    vx, vy = bx0 - ax0, by0 - ay0
    seg_len = math.hypot(vx, vy)
    t_proj = np.clip(((wx - ax0) * vx + (wy - ay0) * vy) / (seg_len * seg_len), 0.0, 1.0)
    d_kite = np.hypot(wx - (ax0 + t_proj * vx), wy - (ay0 + t_proj * vy))
    kite = _aa_line(d_kite, w_inner * 0.72, aa) * 0.85

    return np.clip(np.maximum(np.maximum(border, spokes), kite), 0.0, 1.0)


def _gen_kikko(size: int, scale: float, _seed: int) -> np.ndarray:
    u, v = _coords(size)
    lx, ly, d1, d2 = _centered_hex_lattice(u, v, scale)
    hr = _hex_apothem_radius(lx, ly)
    px_scale = max(2, int(round(3.5 * max(0.25, scale)))) * math.sqrt(3.0) / float(size)
    aa = max(0.014, px_scale * 1.8)

    # Outer tortoiseshell hex frame + two nested concentric hex bevels
    r_outer = _aa_line(1.0 - hr, max(0.055, px_scale * 2.1), aa)
    r_mid = _aa_line(hr - 0.72, max(0.036, px_scale * 1.5), aa) * 0.82
    r_inner = _aa_line(hr - 0.44, max(0.028, px_scale * 1.2), aa) * 0.65
    # Subtle inner core hex pip
    core = (1.0 - _smoothstep(0.14 - aa, 0.14 + aa, hr)) * 0.45
    return np.clip(np.maximum(np.maximum(r_outer, r_mid), np.maximum(r_inner, core)), 0.0, 1.0)


def _gen_art_deco_fan(size: int, scale: float, _seed: int) -> np.ndarray:
    u, v = _coords(size)
    nx = max(2, int(round(4 * max(0.25, scale))))
    ny_half = 2 * nx
    px_u = 1.0 / float(size)
    rad = 0.56 / float(nx)
    aa = px_u * 1.15
    stroke_w = max(px_u * 1.2, rad * 0.065)

    row_base = np.floor(v * ny_half).astype(np.int32)
    cov = np.zeros((size, size), dtype=np.float32)

    for dj in (-2, -1, 0, 1, 2):
        j = row_base + dj
        j_mod = j % ny_half
        cy = (j.astype(np.float32) + 0.72) / float(ny_half)
        shift_x = np.where((j_mod % 2) == 1, 0.5, 0.0).astype(np.float32)
        col = np.floor(u * nx - shift_x + 0.5)
        cx = (col + shift_x) / float(nx)
        dx = u - cx
        dx = dx - np.round(dx)
        dy = v - cy
        r = np.hypot(dx, dy)
        ang = np.arctan2(-dy, dx)  # fan opens upward: angle in [0, pi]

        # Upper semicircle fan mask
        in_fan = (1.0 - _smoothstep(rad - aa, rad + aa, r)) * _smoothstep(-0.02, 0.02, -dy)

        # Outer double rim + stepped inner art-deco arch
        rim = np.maximum(
            _aa_line(r - rad * 0.98, stroke_w * 0.55, aa),
            _aa_line(r - rad * 0.84, stroke_w * 0.42, aa) * 0.85,
        )
        rim = np.maximum(rim, _aa_line(r - rad * 0.42, stroke_w * 0.40, aa) * 0.75)

        # 7 radiating Deco sunburst spokes inside the fan (between r=0.22*rad and r=0.98*rad)
        spokes = np.zeros_like(r)
        for k in range(7):
            a_sp = math.pi * (0.12 + 0.76 * (k / 6.0))
            d_sp = np.abs(dx * math.sin(a_sp) + dy * math.cos(a_sp))
            spokes = np.maximum(spokes, _aa_line(d_sp, stroke_w * 0.36, aa))
        spokes *= _smoothstep(rad * 0.16, rad * 0.24, r) * (1.0 - _smoothstep(rad * 0.94, rad * 0.99, r))

        # Subtle sunburst keystone jewel at fan base
        base_arch = (1.0 - _smoothstep(rad * 0.20 - aa, rad * 0.20 + aa, r)) * 0.65

        pat = np.maximum(np.maximum(rim, spokes * 0.88), base_arch)
        cov = cov * (1.0 - in_fan) + pat * in_fan

    return np.clip(cov, 0.0, 1.0)


def _gen_topo_contour(size: int, scale: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(int(seed))
    s = max(0.35, float(scale))
    base_sig = max(4.0, (size / 14.0) / s)
    h = _periodic_fbm(
        size,
        rng,
        octaves=((base_sig * 2.2, 0.58), (base_sig * 0.95, 0.30), (base_sig * 0.42, 0.12)),
    )
    h = (h - float(h.min())) / max(1e-5, float(h.max() - h.min()))

    levels = max(6.0, 11.0 * s)
    # Gradient magnitude normalizes contour line width uniformly regardless of slope!
    gx = 0.5 * (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1))
    gy = 0.5 * (np.roll(h, -1, axis=0) - np.roll(h, 1, axis=0))
    grad = np.hypot(gx, gy) * levels + 1e-4

    phase = h * levels
    dist_minor = np.abs(phase - np.round(phase)) / grad
    minor = _aa_line(dist_minor, 0.55, 0.75) * 0.65

    phase_maj = h * (levels / 4.0)
    dist_major = np.abs(phase_maj - np.round(phase_maj)) / (grad * 0.25)
    major = _aa_line(dist_major, 1.05, 0.85) * 0.98

    # Very subtle elevation fill hint
    fill = h * 0.08
    return np.clip(np.maximum(np.maximum(minor, major), fill), 0.0, 1.0)


def _gen_tactical_hex(size: int, scale: float, _seed: int) -> np.ndarray:
    u, v = _coords(size)
    lx, ly, d1, d2 = _centered_hex_lattice(u, v, scale)
    hr = _hex_apothem_radius(lx, ly)
    px_scale = max(2, int(round(3.5 * max(0.25, scale)))) * math.sqrt(3.0) / float(size)
    aa = max(0.012, px_scale * 1.4)

    # Crisp primary honeycomb wall
    wall = _aa_line(d2 - d1, max(0.024, px_scale * 1.15), aa)
    # Inner chamfered tech bezel ring
    bezel = _aa_line(hr - 0.80, max(0.014, px_scale * 0.70), aa) * 0.42
    # Subtle micro-reticle center dot
    pip = (1.0 - _smoothstep(0.065 - aa, 0.065 + aa, d1)) * 0.55
    # Subtle shaded fill toward edges (tactical depth)
    edge_shade = _smoothstep(0.62, 0.98, hr) * 0.14
    return np.clip(np.maximum(np.maximum(wall, bezel), np.maximum(pip, edge_shade)), 0.0, 1.0)


def _gen_halftone_rosette(size: int, scale: float, _seed: int) -> np.ndarray:
    u, v = _coords(size)
    # 45-degree rotated periodic square lattice: (u+v)*n and (u-v)*n wrap by integer n on torus!
    n = max(4, int(round(12 * max(0.25, scale))))
    a = (u + v) * n
    b = (u - v) * n
    da = (a - np.floor(a)) - 0.5
    db = (b - np.floor(b)) - 0.5
    r1 = np.hypot(da, db)

    # Secondary interleaved halftone rosette offset by half cell
    a2 = a + 0.5
    b2 = b + 0.5
    r2 = np.hypot((a2 - np.floor(a2)) - 0.5, (b2 - np.floor(b2)) - 0.5)

    # Gentle periodic wave modulating dot radius for authentic print rosette rhythm
    tau = 2.0 * math.pi
    mod = 0.24 + 0.08 * np.cos(tau * u * 2.0) * np.cos(tau * v * 2.0)
    aa = max(0.025, (n * math.sqrt(2.0)) / float(size) * 0.85)
    d1 = 1.0 - _smoothstep(mod - aa, mod + aa, r1)
    d2 = (1.0 - _smoothstep(mod * 0.72 - aa, mod * 0.72 + aa, r2)) * 0.62
    return np.clip(np.maximum(d1, d2), 0.0, 1.0)


def _gen_crt_subpixel(
    size: int,
    scale: float,
    fg_rgba: np.ndarray,
    bg_rgba: np.ndarray,
) -> Image.Image:
    """RGB aperture-grille phosphor triads with horizontal scanline gaps (strictly periodic)."""
    u, v = _coords(size)
    nx = max(4, int(round((size / 9.0) * max(0.25, scale))))
    ny = max(4, int(round((size / 5.0) * max(0.25, scale))))

    fx = (u * nx) % 1.0
    fy = (v * ny) % 1.0

    # Smooth vertical phosphor bars for R (0..0.33), G (0.33..0.66), B (0.66..1.0) with dark grille seams
    def bar(x: np.ndarray, c: float, hw: float = 0.115) -> np.ndarray:
        return 1.0 - _smoothstep(hw - 0.03, hw + 0.03, np.abs(x - c))

    # Horizontal scanline glow profile (bright center, soft dark scanline trough)
    scan = 1.0 - _smoothstep(0.32, 0.46, np.abs(fy - 0.5))
    r_ch = bar(fx, 1.0 / 6.0) * scan
    g_ch = bar(fx, 3.0 / 6.0) * scan
    b_ch = bar(fx, 5.0 / 6.0) * scan

    phosphor_rgb = np.stack([r_ch, g_ch, b_ch], axis=-1).astype(np.float32) * fg_rgba[:3][None, None, :]
    cov = np.clip(np.maximum(np.maximum(r_ch, g_ch), b_ch), 0.0, 1.0)

    out_a = bg_rgba[3] * (1.0 - cov) + fg_rgba[3] * cov
    num = bg_rgba[:3] * bg_rgba[3] * (1.0 - cov)[..., None] + phosphor_rgb * fg_rgba[3]
    out_rgb = np.where(out_a[..., None] > 1e-5, num / np.maximum(out_a[..., None], 1e-5), 0.0)
    merged = np.concatenate([np.clip(out_rgb, 0.0, 1.0), np.clip(out_a, 0.0, 1.0)[..., None]], axis=-1)
    return Image.fromarray(np.clip(np.round(merged * 255.0), 0, 255).astype(np.uint8), "RGBA")


# --------------------------------------------------------------------------- 4 Dissolve Alpha Masks
def _gen_ink_wash_mask(size: int, scale: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(int(seed))
    s = max(0.35, float(scale))
    base = max(3.0, (size / 12.0) / s)
    # Periodic domain warp creates organic bleeding sumi-e ink tendrils
    wx = _periodic_fbm(size, rng, ((base * 1.4, 0.65), (base * 0.5, 0.35)))
    wy = _periodic_fbm(size, rng, ((base * 1.4, 0.65), (base * 0.5, 0.35)))
    raw = _periodic_fbm(size, rng, ((base * 2.0, 0.52), (base * 0.85, 0.28), (base * 0.32, 0.14), (1.1, 0.06)))

    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    warp_px = max(2.0, size * 0.055 / s)
    sy = (yy + wy * warp_px) % size
    sx = (xx + wx * warp_px) % size
    warped = ndimage.map_coordinates(raw, [sy, sx], order=1, mode="wrap")

    # Fine cotton/washi capillary fiber bleed
    fibers = _periodic_fbm(size, rng, ((1.2, 0.6), (3.0, 0.4)))
    field = warped * 0.86 + fibers * 0.14
    lo, hi = float(np.percentile(field, 1.5)), float(np.percentile(field, 98.5))
    return np.clip((field - lo) / max(1e-5, hi - lo), 0.0, 1.0).astype(np.float32)


def _gen_burn_dissolve_mask(size: int, scale: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(int(seed))
    s = max(0.35, float(scale))
    base = max(3.0, (size / 11.0) / s)
    broad = _periodic_fbm(size, rng, ((base * 2.4, 0.65), (base * 1.0, 0.35)))
    # Ridged fractal turbulence gives crisp charred/crackling flame edges
    r1 = 1.0 - np.abs(_periodic_fbm(size, rng, ((base * 0.7, 1.0),)))
    r2 = 1.0 - np.abs(_periodic_fbm(size, rng, ((base * 0.25, 0.7), (1.0, 0.3))))
    field = broad * 0.52 + r1 * 0.30 + r2 * 0.18
    lo, hi = float(np.percentile(field, 1.5)), float(np.percentile(field, 98.5))
    return np.clip((field - lo) / max(1e-5, hi - lo), 0.0, 1.0).astype(np.float32)


def _gen_shatter_voronoi_mask(size: int, scale: float, seed: int) -> np.ndarray:
    u, v = _coords(size)
    rng = np.random.default_rng(int(seed))
    n_pts = max(8, min(96, int(round(24 * max(0.35, scale) ** 2))))
    pts_x = rng.random(n_pts).astype(np.float32)
    pts_y = rng.random(n_pts).astype(np.float32)
    shard_vals = np.linspace(0.10, 0.96, n_pts, dtype=np.float32)
    rng.shuffle(shard_vals)

    d1 = np.full((size, size), 1e6, dtype=np.float32)
    d2 = np.full((size, size), 1e6, dtype=np.float32)
    cell_val = np.zeros((size, size), dtype=np.float32)

    # Toroidal Voronoi metric: wraps seamlessly across all 4 borders!
    for idx in range(n_pts):
        dx = np.abs(u - pts_x[idx])
        dx = np.minimum(dx, 1.0 - dx)
        dy = np.abs(v - pts_y[idx])
        dy = np.minimum(dy, 1.0 - dy)
        dist = np.hypot(dx, dy)
        closer = dist < d1
        d2 = np.where(closer, d1, np.minimum(d2, dist))
        d1 = np.where(closer, dist, d1)
        cell_val = np.where(closer, shard_vals[idx], cell_val)

    # Subtle internal bevel gradient + crisp dark fracture seams along cell boundaries
    seam_w = max(1.5 / float(size), 0.008 / math.sqrt(max(0.35, scale)))
    seam = _smoothstep(0.0, seam_w, d2 - d1)
    field = cell_val * (0.35 + 0.65 * seam)
    return np.clip(field, 0.0, 1.0).astype(np.float32)


def _gen_radial_wipe_mask(size: int, scale: float, _seed: int) -> np.ndarray:
    """Periodic radial iris/shutter dissolve mask (0 at center -> 1 at perimeter, exact opposite-edge wrap)."""
    u, v = _coords(size)
    # Toroidal sine-distance metric: 0 at center (0.5, 0.5), identical along opposite edges u=0/1 and v=0/1!
    sx = np.sin(math.pi * (u - 0.5))
    sy = np.sin(math.pi * (v - 0.5))
    r = np.hypot(sx, sy) / math.sqrt(2.0)

    # Subtle periodic iris-blade flute modulation that vanishes smoothly at r=0 and preserves exact edge symmetry
    petals = max(4, int(round(6 * max(0.5, scale))))
    ang = np.arctan2(np.sin(2.0 * math.pi * (v - 0.5)), np.sin(2.0 * math.pi * (u - 0.5)))
    flute = 0.035 * np.cos(petals * ang) * np.sin(math.pi * np.clip(r, 0.0, 1.0))
    return np.clip(r + flute, 0.0, 1.0).astype(np.float32)


# --------------------------------------------------------------------------- Seam Verification & Public API
def check_seam_continuity(img: Image.Image) -> dict[str, float]:
    """Measure opposite-edge seam delta vs. adjacent interior pixel delta (0..1 scale)."""
    arr = np.asarray(img.convert("RGBA"), dtype=np.float32) / 255.0
    lr_edge = np.abs(arr[:, 0, :] - arr[:, -1, :])
    tb_edge = np.abs(arr[0, :, :] - arr[-1, :, :])
    lr_int = np.abs(arr[:, 1:, :] - arr[:, :-1, :])
    tb_int = np.abs(arr[1:, :, :] - arr[:-1, :, :])

    edge_mean = float(0.5 * (np.mean(lr_edge) + np.mean(tb_edge)))
    edge_max = float(max(np.max(lr_edge), np.max(tb_edge)))
    interior_mean = float(0.5 * (np.mean(lr_int) + np.mean(tb_int)))
    return {
        "edge_mean": round(edge_mean, 5),
        "edge_max": round(edge_max, 5),
        "interior_mean": round(interior_mean, 5),
        "ratio": round(edge_mean / max(interior_mean, 1e-4), 3),
    }


def generate_pattern(
    pattern: str,
    size: int = 256,
    color: str = "#ffffff",
    bg: str | None = None,
    scale: float = 1.0,
    seed: int = 7,
) -> Image.Image:
    """Generate a seamless tileable UI micro-pattern or dissolve alpha mask as an RGBA PIL Image."""
    key = (pattern or "").strip().lower()
    if key not in PATTERNS:
        raise ValueError(f"Unknown pattern '{pattern}' (supported: {', '.join(PATTERNS)})")
    sz = max(16, int(size))
    sc = max(0.15, float(scale))
    sd = int(seed)

    is_mask = key in DISSOLVE_MASKS
    fg_rgba = _parse_hex_rgba(color, (1.0, 1.0, 1.0, 1.0))
    default_bg = (0.0, 0.0, 0.0, 1.0) if is_mask else (0.0, 0.0, 0.0, 0.0)
    bg_rgba = _parse_hex_rgba(bg, default_bg)

    if key == "crt_subpixel":
        return _gen_crt_subpixel(sz, sc, fg_rgba, bg_rgba)

    builders = {
        "guilloche": _gen_guilloche,
        "seigaiha": _gen_seigaiha,
        "asanoha": _gen_asanoha,
        "kikko": _gen_kikko,
        "art_deco_fan": _gen_art_deco_fan,
        "topo_contour": _gen_topo_contour,
        "tactical_hex": _gen_tactical_hex,
        "halftone_rosette": _gen_halftone_rosette,
        "ink_wash_mask": _gen_ink_wash_mask,
        "burn_dissolve_mask": _gen_burn_dissolve_mask,
        "shatter_voronoi_mask": _gen_shatter_voronoi_mask,
        "radial_wipe_mask": _gen_radial_wipe_mask,
    }
    field = builders[key](sz, sc, sd)
    return _blend_pattern(field, fg_rgba, bg_rgba)


# --------------------------------------------------------------------------- CLI
def _emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Parallax UI v10 Seamless Tileable Patterns & Dissolve Masks")
    ap.add_argument("target", help="<identity>/<piece>")
    ap.add_argument("--pattern", required=True, choices=PATTERNS, help="pattern or dissolve mask generator")
    ap.add_argument("--size", type=int, default=256, help="tile square resolution in pixels (default 256)")
    ap.add_argument("--color", default="#ffffff", help="foreground stroke/mask hex color (default #ffffff)")
    ap.add_argument("--bg", default=None, help="optional background hex color (#RRGGBB or #RRGGBBAA)")
    ap.add_argument("--scale", type=float, default=1.0, help="pattern density/frequency scale (default 1.0)")
    ap.add_argument("--seed", type=int, default=7, help="deterministic RNG seed (default 7)")
    ap.add_argument("--art", default="assets/ui/art", help="root art output directory")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    if "/" not in a.target:
        return _emit(
            "fail",
            "patterns: target must be <identity>/<piece>",
            "python kit/ui/patterns.py <id>/<piece> --pattern guilloche",
        )
    ident, piece = a.target.split("/", 1)
    t0 = time.time()
    try:
        img = generate_pattern(
            a.pattern,
            size=a.size,
            color=a.color,
            bg=a.bg,
            scale=a.scale,
            seed=a.seed,
        )
    except Exception as exc:  # noqa: BLE001
        return _emit("fail", f"patterns: generation failed: {exc}", "verify --pattern and flags")

    seam = check_seam_continuity(img)
    out_dir = os.path.join(a.art, ident) if os.path.isabs(a.art) else os.path.join(ROOT, a.art, ident)
    os.makedirs(out_dir, exist_ok=True)
    out_png = os.path.join(out_dir, f"{piece}.png")
    img.save(out_png)

    is_mask = a.pattern in DISSOLVE_MASKS
    eff_bg = a.bg if a.bg is not None else ("#000000ff" if is_mask else "#00000000")
    sidecar = {
        "schema": 1,
        "kind": "pattern",
        "identity": ident,
        "piece": piece,
        "pattern": a.pattern,
        "category": "dissolve_mask" if is_mask else "tile",
        "size": [img.width, img.height],
        "color": a.color,
        "bg": eff_bg,
        "scale": a.scale,
        "seed": a.seed,
        "seamless": True,
        "seam_continuity": seam,
        "roblox": {
            "ScaleType": "Tile",
            "TileSize": [img.width, img.height],
        },
        "seconds": round(time.time() - t0, 3),
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    sidecar_path = os.path.join(out_dir, f"{piece}.pattern.json")
    with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sidecar, fh, indent=1)

    return _emit(
        "pass",
        f"patterns {ident}/{piece}: '{a.pattern}' ({img.width}x{img.height}, seam_mean={seam['edge_mean']:.4f}, {sidecar['seconds']:.2f}s)",
        f"inspect {out_png.replace(os.sep, '/')}",
        output=out_png.replace("\\", "/"),
        sidecar=sidecar_path.replace("\\", "/"),
        pattern=a.pattern,
        size=[img.width, img.height],
        seam_continuity=seam,
    )


if __name__ == "__main__":
    raise SystemExit(main())
