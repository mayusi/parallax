"""uifx.py — Procedural Animated UI VFX & Shader Flipbook Forge (Parallax UI v10).

Renders high-craft, anti-aliased RGBA animated UI VFX frame sequences, optionally packs
them into Roblox-cap-compliant (<=1024x1024) spritesheets for `Ui.flipbook`, and writes
`<piece>.uifx.json` provenance sidecars compatible with `reel.py`'s `f{k:03d}` flipbook
and cycle macros.

Generators (`--kind`):
  1. fluid     (--variant liquid|plasma|lava, --fill 0..1)
               Multi-harmonic sloshing wave meniscus, back-wall depth wave, bright
               surface foam/rim highlight, seamlessly looping rising micro-bubbles,
               internal animated caustic light bands, and optional --mask clipping.
  2. holofoil  (--variant prismatic|gold_foil|cyber)
               Angle-driven spectral rainbow interference bands, brushed anisotropic
               foil grain, diagonal specular sweep, and twinkling 4-point micro-glints.
  3. dissolve  (--variant burn|ink|glitch|shatter)
               Progressive 0->1 dissolve/reveal with glowing hot ember edge (`burn`),
               organic spreading sumi bleed (`ink`), scanline block de-rez with chroma
               tears (`glitch`), or Voronoi crystal shard separation (`shatter`).
  4. impact    (--variant slash|starburst|shockwave|ink_burst)
               Tapered curved anime slash arc with trailing sparks, asymmetric multi-ray
               hit-confirm starburst, expanding shockwave ripple ring, or high-contrast
               sumi ink splash burst.
  5. glass_fx  (--variant condensation|frost|crack)
               Refractive water droplets with specular highlights (`condensation`),
               dendritic hexagonal frost creeping inward from edges (`frost`), or
               branching specular glass fracture propagation (`crack`).
  6. ambient   (--variant embers|dust|petals|plankton|snow)
               Seamlessly loopable depth-layered bokeh atmospheric particles with
               periodic phase & edge wrapping for subtle menu/HUD overlays.

CLI:
    python kit/ui/uifx.py <identity>/<piece>
        --kind fluid|holofoil|dissolve|impact|glass_fx|ambient
        [--variant <v>] [--frames 24] [--fps 20] [--size 256x256]
        [--color #hex] [--color2 #hex] [--mask <png>] [--fill 0.72]
        [--loop] [--sheet] [--sheet-max 1024] [--seed 7] [--art assets/ui/art]

Python API:
    from uifx import render_uifx, pack_spritesheet, save_uifx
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
from scipy.spatial import cKDTree

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(KIT)

KINDS: tuple[str, ...] = ("fluid", "holofoil", "dissolve", "impact", "glass_fx", "ambient")

VARIANTS: dict[str, tuple[str, ...]] = {
    "fluid": ("liquid", "plasma", "lava"),
    "holofoil": ("prismatic", "gold_foil", "cyber"),
    "dissolve": ("burn", "ink", "glitch", "shatter"),
    "impact": ("slash", "starburst", "shockwave", "ink_burst"),
    "glass_fx": ("condensation", "frost", "crack"),
    "ambient": ("embers", "dust", "petals", "plankton", "snow"),
}

DEFAULT_VARIANTS: dict[str, str] = {k: v[0] for k, v in VARIANTS.items()}

DEFAULT_COLORS: dict[tuple[str, str], tuple[str, str]] = {
    ("fluid", "liquid"): ("#24d8e8", "#08446c"),
    ("fluid", "plasma"): ("#c259ff", "#25105c"),
    ("fluid", "lava"): ("#ff7d1a", "#5c120b"),
    ("holofoil", "prismatic"): ("#66f0ff", "#ff66d9"),
    ("holofoil", "gold_foil"): ("#ffe484", "#9e6714"),
    ("holofoil", "cyber"): ("#00ffd5", "#7b2cff"),
    ("dissolve", "burn"): ("#ff6a1a", "#261d19"),
    ("dissolve", "ink"): ("#141218", "#4d4656"),
    ("dissolve", "glitch"): ("#00f5d4", "#ff2a6d"),
    ("dissolve", "shatter"): ("#e0f6ff", "#4d94bf"),
    ("impact", "slash"): ("#fff5d9", "#ff3358"),
    ("impact", "starburst"): ("#fff2ad", "#ff5e1a"),
    ("impact", "shockwave"): ("#7cf7ff", "#2a6bff"),
    ("impact", "ink_burst"): ("#141218", "#d62828"),
    ("glass_fx", "condensation"): ("#dff6ff", "#6aa8c4"),
    ("glass_fx", "frost"): ("#eafaff", "#67b8e8"),
    ("glass_fx", "crack"): ("#f2fcff", "#7ac8e8"),
    ("ambient", "embers"): ("#ff7e21", "#ffe078"),
    ("ambient", "dust"): ("#ffedc7", "#b89c6e"),
    ("ambient", "petals"): ("#ffbdd3", "#ff6699"),
    ("ambient", "plankton"): ("#32ffe0", "#1a78ff"),
    ("ambient", "snow"): ("#f5fcff", "#b0d7f0"),
}


# --------------------------------------------------------------------------- color / geometry / noise utilities
def parse_hex_color(value: str | tuple[int, int, int] | list[int]) -> tuple[np.ndarray, str]:
    """Parse '#rgb', '#rrggbb', or (r, g, b) 0..255 into (float32[3] in 0..1, '#rrggbb')."""
    if isinstance(value, (tuple, list)):
        if len(value) < 3:
            raise ValueError(f"color tuple must have 3 elements, got {value!r}")
        r, g, b = (int(max(0, min(255, round(float(c))))) for c in value[:3])
        return np.array([r / 255.0, g / 255.0, b / 255.0], dtype=np.float32), f"#{r:02x}{g:02x}{b:02x}"
    s = str(value).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        raise ValueError(f"invalid hex color: {value!r}")
    r = int(s[0:2], 16)
    g = int(s[2:4], 16)
    b = int(s[4:6], 16)
    return np.array([r / 255.0, g / 255.0, b / 255.0], dtype=np.float32), f"#{r:02x}{g:02x}{b:02x}"


def parse_size(size: str | tuple[int, int] | list[int]) -> tuple[int, int]:
    """Parse '256x256', '256', or (w, h) into positive integer (w, h)."""
    if isinstance(size, (tuple, list)):
        if len(size) != 2:
            raise ValueError(f"size must be (w, h), got {size!r}")
        w, h = int(size[0]), int(size[1])
    else:
        s = str(size).strip().lower()
        if "x" in s:
            pw, ph = s.split("x", 1)
            w, h = int(pw), int(ph)
        else:
            w = h = int(s)
    if w <= 0 or h <= 0:
        raise ValueError(f"size dimensions must be positive, got {w}x{h}")
    return w, h


def _smoothstep(edge0: float | np.ndarray, edge1: float | np.ndarray, x: np.ndarray | float) -> np.ndarray:
    diff = edge1 - edge0
    if isinstance(diff, np.ndarray):
        safe_diff = np.where(np.abs(diff) < 1e-7, np.where(diff < 0.0, -1e-7, 1e-7), diff)
    else:
        if abs(diff) < 1e-7:
            safe_diff = -1e-7 if diff < 0.0 else 1e-7
        else:
            safe_diff = diff
    t = np.clip((x - edge0) / safe_diff, 0.0, 1.0)
    return (t * t * (3.0 - 2.0 * t)).astype(np.float32)


def _tileable_fbm(
    h: int,
    w: int,
    rng: np.random.Generator,
    octaves: tuple[tuple[float, float], ...] = ((2.0, 0.45), (5.0, 0.35), (12.0, 0.20)),
    aniso: tuple[float, float] = (1.0, 1.0),
) -> np.ndarray:
    """Seamless periodic multi-octave Gaussian-filtered noise normalized to [0, 1]."""
    acc = np.zeros((h, w), dtype=np.float32)
    ay, ax = aniso
    scale_y = h / 256.0
    scale_x = w / 256.0
    for sigma, weight in octaves:
        raw = rng.standard_normal((h, w)).astype(np.float32)
        sy = max(0.5, sigma * ay * scale_y)
        sx = max(0.5, sigma * ax * scale_x)
        sm = ndimage.gaussian_filter(raw, sigma=(sy, sx), mode="wrap")
        std = float(np.std(sm))
        if std > 1e-6:
            sm = sm / std
        acc += sm * weight
    lo, hi = float(np.percentile(acc, 2)), float(np.percentile(acc, 98))
    return np.clip((acc - lo) / max(1e-6, hi - lo), 0.0, 1.0).astype(np.float32)


def _sample_wrap(field: np.ndarray, y_norm: np.ndarray, x_norm: np.ndarray) -> np.ndarray:
    """Bilinearly sample a tileable 2D field at normalized coords in (-inf, inf)."""
    h, w = field.shape
    yi = np.mod(y_norm, 1.0) * h
    xi = np.mod(x_norm, 1.0) * w
    return ndimage.map_coordinates(field, [yi, xi], order=1, mode="wrap").astype(np.float32)


def _load_mask(mask: Image.Image | np.ndarray | str | None, w: int, h: int) -> np.ndarray | None:
    """Load and normalize an optional alpha/luminance mask to float32[H, W] in [0, 1]."""
    if mask is None:
        return None
    if isinstance(mask, str):
        if not os.path.isfile(mask):
            raise FileNotFoundError(f"mask file not found: {mask}")
        im = Image.open(mask).convert("RGBA")
    elif isinstance(mask, Image.Image):
        im = mask.convert("RGBA")
    elif isinstance(mask, np.ndarray):
        arr = mask.astype(np.float32)
        if arr.ndim == 3:
            arr = arr[..., 3] if arr.shape[2] >= 4 else np.mean(arr[..., :3], axis=2)
        if arr.max() > 1.0:
            arr = arr / 255.0
        arr = np.clip(arr, 0.0, 1.0)
        if arr.shape != (h, w):
            im_l = Image.fromarray((arr * 255.0 + 0.5).astype(np.uint8), "L")
            im_l = im_l.resize((w, h), Image.Resampling.LANCZOS)
            arr = np.asarray(im_l, dtype=np.float32) / 255.0
        return arr.astype(np.float32)
    else:
        raise TypeError(f"unsupported mask type: {type(mask)!r}")

    if im.size != (w, h):
        im = im.resize((w, h), Image.Resampling.LANCZOS)
    rgba = np.asarray(im, dtype=np.float32) / 255.0
    a = rgba[..., 3]
    # If alpha channel carries actual shape cutout, prefer it; otherwise use luminance
    if float(a.min()) < 0.98:
        return np.clip(a, 0.0, 1.0).astype(np.float32)
    luma = 0.299 * rgba[..., 0] + 0.587 * rgba[..., 1] + 0.114 * rgba[..., 2]
    return np.clip(luma, 0.0, 1.0).astype(np.float32)


def _to_rgba_image(rgb: np.ndarray, alpha: np.ndarray, mask: np.ndarray | None = None) -> Image.Image:
    """Convert float32 RGB [H,W,3] and alpha [H,W] in 0..1 to anti-aliased RGBA PIL Image."""
    out_a = np.clip(alpha, 0.0, 1.0).astype(np.float32)
    out_rgb = np.clip(rgb, 0.0, 1.0).astype(np.float32)
    if mask is not None:
        out_a = out_a * mask
        clear = mask <= 1e-4
        out_a = np.where(clear, 0.0, out_a)
        out_rgb = np.where(clear[..., None], 0.0, out_rgb)
    zero = out_a <= 1e-4
    out_a = np.where(zero, 0.0, out_a)
    out_rgb = np.where(zero[..., None], 0.0, out_rgb)
    rgba = np.concatenate([out_rgb, out_a[..., None]], axis=-1)
    return Image.fromarray((rgba * 255.0 + 0.5).astype(np.uint8), "RGBA")


def _grid_coords(w: int, h: int) -> tuple[np.ndarray, np.ndarray]:
    """Return (xx, yy) normalized pixel-center coordinates in [0, 1]."""
    xs = (np.arange(w, dtype=np.float32) + 0.5) / float(w)
    ys = (np.arange(h, dtype=np.float32) + 0.5) / float(h)
    return np.meshgrid(xs, ys)


def _frame_times(n_frames: int, loop: bool, oneshot: bool = False) -> list[float]:
    """Compute normalized per-frame time t in [0, 1]."""
    if n_frames <= 1:
        return [0.5 if oneshot else 0.0]
    if loop:
        return [k / float(n_frames) for k in range(n_frames)]
    if oneshot:
        return [k / float(n_frames - 1) for k in range(n_frames)]
    return [k / float(n_frames) for k in range(n_frames)]


def _segment_dist_sq(
    xx: np.ndarray,
    yy: np.ndarray,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized squared distance and parameter s in [0, 1] from pixels to segment AB."""
    vx = bx - ax
    vy = by - ay
    denom = vx * vx + vy * vy + 1e-10
    s = np.clip(((xx - ax) * vx + (yy - ay) * vy) / denom, 0.0, 1.0)
    dx = xx - (ax + s * vx)
    dy = yy - (ay + s * vy)
    return (dx * dx + dy * dy).astype(np.float32), s.astype(np.float32)


def _screen_blend(base: np.ndarray, add: np.ndarray) -> np.ndarray:
    return 1.0 - (1.0 - np.clip(base, 0.0, 1.0)) * (1.0 - np.clip(add, 0.0, 1.0))


# --------------------------------------------------------------------------- 1. FLUID
def _render_fluid(
    variant: str,
    w: int,
    h: int,
    frames: int,
    c1: np.ndarray,
    c2: np.ndarray,
    fill: float,
    loop: bool,
    mask: np.ndarray | None,
    rng: np.random.Generator,
) -> list[Image.Image]:
    xx, yy = _grid_coords(w, h)
    fill_clamped = float(np.clip(fill, 0.05, 0.96))
    y_base = 1.0 - fill_clamped
    px_scale = float(min(w, h))

    # Precompute tileable caustic & turbulence textures for periodic advection
    n_caustic_a = _tileable_fbm(h, w, rng, octaves=((7.5, 0.45), (16.0, 0.35), (30.0, 0.20)))
    n_caustic_b = _tileable_fbm(h, w, rng, octaves=((6.5, 0.45), (14.0, 0.35), (26.0, 0.20)))

    # Optional inner container shading from mask edge distance
    if mask is not None and np.any(mask > 0.12):
        edge_dist = ndimage.distance_transform_edt(mask > 0.12).astype(np.float32)
        wall_norm = np.clip(edge_dist / max(4.0, px_scale * 0.14), 0.0, 1.0)
    else:
        wall_norm = np.clip(np.minimum(xx, 1.0 - xx) / 0.18, 0.0, 1.0)

    # Pre-generate seamlessly looping bubbles (integer vertical cycles & integer wobble freqs)
    n_bubbles = 34 if variant == "liquid" else (26 if variant == "plasma" else 18)
    bubbles = []
    for _ in range(n_bubbles):
        bx0 = float(rng.uniform(0.08, 0.92))
        by0 = float(rng.uniform(0.0, 1.0))
        rad = float(rng.uniform(0.011, 0.036) * (0.85 if variant == "lava" else 1.0))
        speed_int = int(rng.choice([1, 1, 2]))
        wobble_amp = float(rng.uniform(0.008, 0.028))
        wobble_freq = int(rng.choice([1, 2]))
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        bright = float(rng.uniform(0.65, 1.0))
        bubbles.append((bx0, by0, rad, speed_int, wobble_amp, wobble_freq, phase, bright))

    p1, p2, p3 = (float(rng.uniform(0.0, 2.0 * math.pi)) for _ in range(3))
    amp_scale = 0.034 if variant == "liquid" else (0.044 if variant == "plasma" else 0.022)
    hot_tint = np.array([1.0, 0.97, 0.88], dtype=np.float32)

    ts = _frame_times(frames, loop=True if loop else False, oneshot=False)
    out: list[Image.Image] = []

    for t in ts:
        phi = 2.0 * math.pi * t
        # Front multi-harmonic sloshing wave
        wave_f = (
            amp_scale * 0.62 * np.sin(2.0 * math.pi * xx + phi + p1)
            + amp_scale * 0.28 * np.sin(4.0 * math.pi * xx - 2.0 * phi + p2)
            + amp_scale * 0.14 * np.sin(8.0 * math.pi * xx + 3.0 * phi + p3)
        )
        # Back-wall wave slightly phase-shifted for cylindrical 3D depth
        wave_b = (
            amp_scale * 0.56 * np.sin(2.0 * math.pi * xx - phi + p1 + 1.9)
            + amp_scale * 0.24 * np.sin(4.0 * math.pi * xx + 2.0 * phi + p2 + 0.8)
        ) - amp_scale * 0.22

        y_front = y_base + wave_f
        y_back = y_base + wave_b

        # Anti-aliased front and back fluid fills
        sdf_f = (yy - y_front) * h
        sdf_b = (yy - y_back) * h
        body_f = _smoothstep(-1.3, 1.3, sdf_f)
        body_b = _smoothstep(-1.3, 1.3, sdf_b) * (1.0 - body_f)

        depth = np.clip((yy - y_front) / max(0.08, 1.0 - y_base + 0.05), 0.0, 1.0)
        # Base body color gradient (bright upper body -> rich deep base)
        body_col = c1[None, None, :] * (1.0 - depth[..., None] * 0.72) + c2[None, None, :] * (depth[..., None] * 0.72)

        # Cylindrical glass depth shading along container walls
        wall_shade = 0.68 + 0.32 * np.sqrt(wall_norm)
        body_col = body_col * wall_shade[..., None]

        # Periodic internal animated caustics (exact mod-1 advection!)
        ca = _sample_wrap(n_caustic_a, yy * 1.4 - t, xx * 1.4 + 0.18 * np.sin(phi + yy * 4.0))
        cb = _sample_wrap(n_caustic_b, yy * 1.6 + t, xx * 1.6 - 0.16 * np.cos(phi - yy * 3.0))

        if variant == "liquid":
            # Crisp bright caustic ribbons attenuated with depth
            ridge = np.exp(-((ca - cb) ** 2) / 0.016)
            caustic = ridge * (1.0 - 0.65 * depth) * 0.55
            body_col = body_col + (c1[None, None, :] * 0.55 + hot_tint[None, None, :] * 0.45) * caustic[..., None]
        elif variant == "plasma":
            # Electric swirling energy veins with bright lavender/white core
            arc1 = np.exp(-((ca - 0.5 + 0.18 * np.sin(2.0 * math.pi * yy + phi)) ** 2) / 0.008)
            arc2 = np.exp(-((cb - 0.5 - 0.16 * np.cos(2.0 * math.pi * xx - phi)) ** 2) / 0.010)
            vein = np.clip(arc1 * 0.85 + arc2 * 0.75, 0.0, 1.4)
            body_col = body_col * (0.85 + 0.25 * (1.0 - depth[..., None]))
            body_col = body_col + (c1[None, None, :] * 0.4 + hot_tint[None, None, :] * 0.6) * (vein * 0.68)[..., None]
        else:  # lava
            # Cooling dark basalt plates floating above incandescent glowing cracks
            crack_field = np.abs(ca - cb)
            crust = _smoothstep(0.11, 0.26, crack_field) * (0.35 + 0.65 * depth)
            glow = np.exp(-(crack_field ** 2) / 0.012)
            dark_rock = c2 * 0.32
            body_col = body_col * (1.0 - 0.62 * crust[..., None]) + dark_rock[None, None, :] * (0.62 * crust[..., None])
            body_col = body_col + (c1[None, None, :] * 0.65 + np.array([1.0, 0.92, 0.55], dtype=np.float32)[None, None, :] * 0.35) * (glow * 0.85)[..., None]

        # Back-wave translucent body (visible in wave troughs behind front surface)
        back_col = c1[None, None, :] * 0.42 + c2[None, None, :] * 0.58
        rgb = body_col * body_f[..., None] + back_col * body_b[..., None]
        alpha = np.clip(body_f * (0.86 + 0.11 * depth) + body_b * 0.52, 0.0, 1.0)

        # Rising micro-bubbles (strictly inside front fluid body, wrapping periodically)
        bubble_spec = np.zeros((h, w), dtype=np.float32)
        bubble_rim = np.zeros((h, w), dtype=np.float32)
        bubble_dark = np.zeros((h, w), dtype=np.float32)
        y_span = max(0.12, 1.0 - y_base)
        for bx0, by0, rad, speed_int, wobble_amp, wobble_freq, phase, bright in bubbles:
            # Periodic phase in [0, 1): rises bottom->top smoothly
            u_rise = (by0 + speed_int * t) % 1.0
            by = 1.02 - u_rise * (y_span + 0.08)
            bx = bx0 + wobble_amp * math.sin(2.0 * math.pi * wobble_freq * t + phase)
            # Smooth fade in at bottom and pop just beneath surface
            fade_bot = min(1.0, u_rise / 0.12)
            fade_top = min(1.0, max(0.0, (1.0 - u_rise) / 0.14))
            vis = fade_bot * fade_top * bright
            if vis <= 0.02:
                continue
            dx = (xx - bx) * (w / px_scale)
            dy = (yy - by) * (h / px_scale)
            r = np.sqrt(dx * dx + dy * dy) / max(1e-4, rad)
            ring = np.exp(-((r - 0.82) ** 2) / 0.055) * (r < 1.25)
            # Upper-left specular highlight inside bubble
            sp_dx = (dx + 0.28 * rad) / max(1e-4, rad * 0.38)
            sp_dy = (dy + 0.28 * rad) / max(1e-4, rad * 0.38)
            spec = np.exp(-(sp_dx * sp_dx + sp_dy * sp_dy))
            # Dark lower crescent for realistic glass-like bubble refraction
            sh = np.exp(-(((dx - 0.18 * rad) / max(1e-4, rad * 0.6)) ** 2 + ((dy - 0.22 * rad) / max(1e-4, rad * 0.6)) ** 2)) * (r < 1.0)
            bubble_rim = np.maximum(bubble_rim, ring * vis)
            bubble_spec = np.maximum(bubble_spec, spec * vis)
            bubble_dark = np.maximum(bubble_dark, sh * vis * 0.35)

        b_mask = body_f * _smoothstep(2.0, 8.0, sdf_f)
        rgb = rgb * (1.0 - bubble_dark[..., None] * b_mask[..., None])
        rgb = rgb + (c1[None, None, :] * 0.45 + hot_tint[None, None, :] * 0.55) * (bubble_rim * 0.48 * b_mask)[..., None]
        rgb = rgb + hot_tint[None, None, :] * (bubble_spec * 0.85 * b_mask)[..., None]

        # Bright surface foam / meniscus rim line + specular crest highlight
        foam_band = np.exp(-((sdf_f - 1.2) ** 2) / max(3.5, (h * 0.016) ** 2))
        crest_boost = 0.72 + 0.28 * np.clip(-wave_f / max(1e-4, amp_scale), -1.0, 1.0)
        foam_col = hot_tint * 0.78 + c1 * 0.22 if variant != "lava" else np.array([1.0, 0.94, 0.62], dtype=np.float32)
        foam_strength = foam_band * crest_boost * (0.88 if variant != "lava" else 0.75)
        rgb = rgb * (1.0 - 0.45 * foam_strength[..., None]) + foam_col[None, None, :] * foam_strength[..., None]
        alpha = np.clip(np.maximum(alpha, foam_band * 0.96), 0.0, 1.0)

        # Back meniscus subtle bright lip
        back_rim = np.exp(-((sdf_b - 0.8) ** 2) / max(2.2, (h * 0.011) ** 2)) * (1.0 - body_f)
        rgb = rgb + (c1[None, None, :] * 0.6 + hot_tint[None, None, :] * 0.4) * (back_rim * 0.42)[..., None]
        alpha = np.clip(np.maximum(alpha, back_rim * 0.62), 0.0, 1.0)

        # Subtle glass-tube inner edge catch-light when masked or along side borders
        edge_rim = np.exp(-((wall_norm - 0.08) ** 2) / 0.008) * body_f * 0.28
        rgb = rgb + (c1[None, None, :] * 0.5 + hot_tint[None, None, :] * 0.5) * edge_rim[..., None]

        out.append(_to_rgba_image(rgb, alpha, mask))

    return out


# --------------------------------------------------------------------------- 2. HOLOFOIL
def _render_holofoil(
    variant: str,
    w: int,
    h: int,
    frames: int,
    c1: np.ndarray,
    c2: np.ndarray,
    loop: bool,
    mask: np.ndarray | None,
    rng: np.random.Generator,
) -> list[Image.Image]:
    xx, yy = _grid_coords(w, h)
    px_scale = float(min(w, h))

    # Brushed anisotropic metallic micro-grain (rotated ~35 deg)
    grain_raw = _tileable_fbm(h, w, rng, octaves=((1.0, 0.6), (3.0, 0.4)), aniso=(0.45, 5.5))
    warp_field = _tileable_fbm(h, w, rng, octaves=((5.0, 0.55), (14.0, 0.45)))

    # Diagonal coordinate u in [0, 1] along 34-degree sweep axis
    ang = math.radians(34.0)
    ca, sa = math.cos(ang), math.sin(ang)
    u_diag = (xx - 0.5) * ca + (yy - 0.5) * sa + 0.5
    v_diag = -(xx - 0.5) * sa + (yy - 0.5) * ca + 0.5

    # Pre-generate 4-point micro-glint sparkles
    n_glints = 28 if variant != "cyber" else 22
    glints = []
    for _ in range(n_glints):
        gx = float(rng.uniform(0.06, 0.94))
        gy = float(rng.uniform(0.06, 0.94))
        gu = (gx - 0.5) * ca + (gy - 0.5) * sa + 0.5
        size = float(rng.uniform(0.022, 0.055))
        peak_t = float(gu % 1.0)
        rot = float(rng.uniform(0.0, math.pi * 0.25))
        glints.append((gx, gy, size, peak_t, rot))

    # Cyber micro-hex / scanline pattern
    cyber_grid = None
    if variant == "cyber":
        scan = 0.5 + 0.5 * np.sin(yy * h * 0.95)
        hex_a = np.abs(np.sin((xx * 14.0 + yy * 8.0) * math.pi))
        hex_b = np.abs(np.sin((xx * 14.0 - yy * 8.0) * math.pi))
        cyber_grid = (0.55 + 0.45 * scan) * (0.65 + 0.35 * np.minimum(hex_a, hex_b))

    ts = _frame_times(frames, loop=True if loop else False, oneshot=False)
    out: list[Image.Image] = []

    for t in ts:
        phi = 2.0 * math.pi * t
        # Periodic wrapped distance to primary & secondary diagonal highlight sweeps
        d1 = np.abs(((u_diag - t + 0.5) % 1.0) - 0.5)
        d2 = np.abs(((u_diag - t + 0.14 + 0.5) % 1.0) - 0.5)
        sweep_main = np.exp(-(d1 * d1) / 0.0085)
        sweep_wide = np.exp(-(d1 * d1) / 0.048)
        sweep_sec = np.exp(-(d2 * d2) / 0.0032) * 0.65

        # Subtle organic wave distortion of interference bands
        band_coord = u_diag * 2.2 + 0.18 * (warp_field - 0.5) + 0.08 * np.sin(2.0 * math.pi * v_diag + phi)

        if variant == "prismatic":
            # Thin-film spectral rainbow dispersion (periodic in t!)
            phase = 2.0 * math.pi * (band_coord - t)
            spec_r = 0.5 + 0.5 * np.cos(phase + 0.0)
            spec_g = 0.5 + 0.5 * np.cos(phase + 2.0943951)
            spec_b = 0.5 + 0.5 * np.cos(phase + 4.1887902)
            spectral = np.stack([spec_r, spec_g, spec_b], axis=-1).astype(np.float32)
            # Blend subtle palette anchor with full spectrum
            tint = c1[None, None, :] * (0.5 + 0.5 * np.sin(phase))[..., None] + c2[None, None, :] * (0.5 - 0.5 * np.sin(phase))[..., None]
            foil_col = spectral * 0.72 + tint * 0.28
        elif variant == "gold_foil":
            # Warm metallic gold / champagne / bronze anisotropic bands
            shimmer = 0.5 + 0.5 * np.cos(2.0 * math.pi * (band_coord * 1.4 - t))
            irid = 0.5 + 0.5 * np.cos(2.0 * math.pi * (band_coord * 3.0 - 2.0 * t))
            foil_col = (
                c2[None, None, :] * (1.0 - shimmer[..., None])
                + c1[None, None, :] * shimmer[..., None]
                + np.array([0.22, 0.16, 0.06], dtype=np.float32)[None, None, :] * irid[..., None]
            )
        else:  # cyber
            # High-contrast holographic cyan/violet dispersion + scanline ribs
            wave = 0.5 + 0.5 * np.cos(2.0 * math.pi * (band_coord * 1.8 - t))
            foil_col = c1[None, None, :] * wave[..., None] + c2[None, None, :] * (1.0 - wave[..., None])
            if cyber_grid is not None:
                foil_col = foil_col * (0.72 + 0.45 * cyber_grid[..., None])

        # Modulate with brushed anisotropic grain
        brush = 0.78 + 0.36 * grain_raw
        foil_col = foil_col * brush[..., None]

        # Composite diagonal specular sheen over interference base
        white_core = np.array([1.0, 0.99, 0.96], dtype=np.float32)
        rgb = foil_col * (0.55 + 0.65 * sweep_wide[..., None]) + white_core[None, None, :] * (
            sweep_main * 0.72 + sweep_sec * 0.48
        )[..., None]

        # Twinkling 4-point star micro-glints synchronized with specular sweep
        glint_layer = np.zeros((h, w), dtype=np.float32)
        for gx, gy, gsize, peak_t, rot in glints:
            twinkle = float(max(0.0, math.cos(math.pi * (((t - peak_t + 0.5) % 1.0) - 0.5))) ** 14)
            if twinkle < 0.03:
                continue
            dx = (xx - gx) * (w / px_scale)
            dy = (yy - gy) * (h / px_scale)
            cr, sr = math.cos(rot), math.sin(rot)
            rx = dx * cr - dy * sr
            ry = dx * sr + dy * cr
            arm_x = np.exp(-((rx / (gsize * 1.15)) ** 2 + (ry / (gsize * 0.14)) ** 2))
            arm_y = np.exp(-((ry / (gsize * 1.15)) ** 2 + (rx / (gsize * 0.14)) ** 2))
            core = np.exp(-((rx * rx + ry * ry) / ((gsize * 0.24) ** 2)))
            glint_layer = np.maximum(glint_layer, (0.75 * np.maximum(arm_x, arm_y) + 0.65 * core) * twinkle)

        rgb = rgb + white_core[None, None, :] * glint_layer[..., None]

        # Overlay-ready alpha: translucent ambient iridescence + bright specular peak + glints
        alpha = np.clip(
            0.22 + 0.46 * sweep_wide + 0.48 * sweep_main + 0.26 * sweep_sec + 0.85 * glint_layer,
            0.0,
            1.0,
        )
        if variant == "cyber" and cyber_grid is not None:
            alpha = np.clip(alpha * (0.76 + 0.28 * cyber_grid), 0.0, 1.0)

        out.append(_to_rgba_image(rgb, alpha, mask))

    return out


# --------------------------------------------------------------------------- 3. DISSOLVE
def _render_dissolve(
    variant: str,
    w: int,
    h: int,
    frames: int,
    c1: np.ndarray,
    c2: np.ndarray,
    loop: bool,
    mask: np.ndarray | None,
    rng: np.random.Generator,
) -> list[Image.Image]:
    xx, yy = _grid_coords(w, h)
    px_scale = float(min(w, h))

    ts_raw = _frame_times(frames, loop=loop, oneshot=not loop)
    # If loop=True, smoothly ping-pong 0 -> 1 -> 0; otherwise monotonic 0.06 -> 0.94 (always non-empty!)
    if loop:
        progresses = [0.08 + 0.82 * (0.5 - 0.5 * math.cos(2.0 * math.pi * t)) for t in ts_raw]
    else:
        progresses = [0.06 + 0.88 * t for t in ts_raw]

    out: list[Image.Image] = []

    if variant == "burn":
        fbm = _tileable_fbm(h, w, rng, octaves=((2.0, 0.35), (6.0, 0.35), (14.0, 0.30)))
        detail = _tileable_fbm(h, w, rng, octaves=((1.0, 0.6), (3.0, 0.4)))
        # Organic directional burn progression (corner/edge ignition)
        grad = 0.52 * (xx * 0.65 + yy * 0.35) + 0.48 * fbm
        lo, hi = float(grad.min()), float(grad.max())
        hfield = (grad - lo) / max(1e-6, hi - lo)

        # Floating detached ember sparks near the burn line
        n_sparks = 32
        sparks = [
            (
                float(rng.uniform(0.05, 0.95)),
                float(rng.uniform(0.05, 0.95)),
                float(rng.uniform(0.006, 0.018)),
                float(rng.uniform(-0.08, 0.04)),
                float(rng.uniform(-0.14, -0.04)),
            )
            for _ in range(n_sparks)
        ]

        hot_white = np.array([1.0, 0.96, 0.78], dtype=np.float32)
        for p in progresses:
            diff = hfield - p
            intact = _smoothstep(-0.018, 0.022, diff)
            # Charred edge darkening just ahead of flame front
            char_band = np.exp(-((np.maximum(0.0, diff) / 0.065) ** 2)) * intact
            # Hot ember ribbon straddling diff == 0
            ember_outer = np.exp(-((diff / 0.042) ** 2))
            ember_core = np.exp(-(((diff - 0.005) / 0.015) ** 2))
            # Subtle warm smoke haze just behind the burn front
            smoke = np.exp(-(((diff + 0.055) / 0.065) ** 2)) * (1.0 - intact) * (0.4 + 0.6 * detail)

            base_col = c2[None, None, :] * (0.85 + 0.25 * detail[..., None])
            base_col = base_col * (1.0 - 0.65 * char_band[..., None])
            ember_col = c1[None, None, :] * ember_outer[..., None] * 1.15 + hot_white[None, None, :] * ember_core[..., None] * 0.95
            smoke_col = (c2 * 0.55 + c1 * 0.25)[None, None, :] * (smoke * 0.42)[..., None]

            rgb = base_col * intact[..., None] + ember_col + smoke_col
            alpha = np.clip(np.maximum(intact * 0.95, np.maximum(ember_outer * 0.96, smoke * 0.45)), 0.0, 1.0)

            # Sparks popping off the burning edge
            for sx, sy, srad, vx, vy in sparks:
                sh = float(hfield[min(h - 1, int(sy * h)), min(w - 1, int(sx * w))])
                age = p - sh
                if 0.0 < age < 0.22:
                    k = age / 0.22
                    cx = sx + vx * k
                    cy = sy + vy * k
                    r2 = ((xx - cx) ** 2 + (yy - cy) ** 2) / (srad * srad)
                    sp = np.exp(-r2) * (1.0 - k)
                    rgb = rgb + (c1[None, None, :] * 0.5 + hot_white[None, None, :] * 0.5) * (sp * 1.1)[..., None]
                    alpha = np.clip(np.maximum(alpha, sp * 0.95), 0.0, 1.0)

            out.append(_to_rgba_image(rgb, alpha, mask))

    elif variant == "ink":
        fbm = _tileable_fbm(h, w, rng, octaves=((2.0, 0.3), (5.0, 0.35), (13.0, 0.35)))
        warp = _tileable_fbm(h, w, rng, octaves=((3.5, 0.5), (10.0, 0.5)))
        cx_dist = np.sqrt((xx - 0.5) ** 2 + (yy - 0.5) ** 2) * 1.35
        # Organic spreading sumi bleed from center outward with capillary tendrils
        hfield = np.clip(0.54 * cx_dist + 0.34 * fbm + 0.16 * warp, 0.0, 1.0)
        lo, hi = float(hfield.min()), float(hfield.max())
        hfield = (hfield - lo) / max(1e-6, hi - lo)
        paper_tooth = _tileable_fbm(h, w, rng, octaves=((0.9, 0.65), (2.5, 0.35)))

        for p in progresses:
            # Ink expands as p grows (reveal mask) with feathered capillary wash rim
            spread = p - hfield
            core_ink = _smoothstep(-0.025, 0.055, spread)
            wet_wash = _smoothstep(-0.095, 0.025, spread) * (1.0 - core_ink * 0.55)
            # Pooled darker ink ring right inside the wet edge (authentic sumi coffee-ring!)
            edge_pool = np.exp(-(((spread - 0.028) / 0.026) ** 2)) * core_ink
            bleed_tex = 0.78 + 0.32 * paper_tooth

            rgb = (
                c1[None, None, :] * (core_ink * (0.85 + 0.15 * edge_pool))[..., None]
                + c2[None, None, :] * (wet_wash * 0.85 * bleed_tex)[..., None]
            )
            alpha = np.clip(np.maximum(core_ink * 0.96, wet_wash * 0.62 * bleed_tex), 0.0, 1.0)
            out.append(_to_rgba_image(rgb, alpha, mask))

    elif variant == "glitch":
        # Horizontal scanline bands + digital de-rez block grid
        n_rows = 24
        n_cols = 16
        row_thresh = rng.uniform(0.0, 1.0, size=(n_rows, n_cols)).astype(np.float32)
        row_shift_dir = rng.choice([-1.0, 1.0], size=n_rows).astype(np.float32)
        row_jitter = rng.uniform(0.4, 1.0, size=n_rows).astype(np.float32)
        scanline = (0.78 + 0.22 * np.sin(yy * h * math.pi)).astype(np.float32)
        ry_idx = np.clip((yy * n_rows).astype(np.int32), 0, n_rows - 1)
        rx_idx = np.clip((xx * n_cols).astype(np.int32), 0, n_cols - 1)

        for f_idx, p in enumerate(progresses):
            # Subtle per-frame glitch pulse
            glitch_pulse = 0.06 * math.sin(f_idx * 2.1 + 0.4)
            # Horizontal displacement per scanline band as p approaches its threshold
            shift_row = row_shift_dir * row_jitter * (0.04 + 0.16 * p) * (
                np.sin(f_idx * 1.7 + np.arange(n_rows) * 0.9) > -0.15
            )
            dx_map = shift_row[ry_idx]
            shifted_x = np.clip(((xx + dx_map) * n_cols).astype(np.int32), 0, n_cols - 1)
            cell_t = row_thresh[ry_idx, shifted_x]

            alive = _smoothstep(-0.04, 0.04, cell_t - p + glitch_pulse)
            # Destabilized active frontier blocks get strong RGB chromatic split
            frontier = np.exp(-(((cell_t - p) / 0.14) ** 2))
            ch_off = max(2, int(round(w * (0.015 + 0.045 * p))))
            alive_l = np.roll(alive, -ch_off, axis=1)
            alive_r = np.roll(alive, ch_off, axis=1)

            # High-contrast scanline plate with cyan/magenta de-rez tears
            base_plate = (c1 * 0.35 + c2 * 0.35 + np.array([0.15, 0.18, 0.22], dtype=np.float32))[None, None, :] * (alive * 0.85)[..., None]
            tear_l = c1[None, None, :] * (np.maximum(0.0, alive_l - alive) + frontier * 0.65)[..., None]
            tear_r = c2[None, None, :] * (np.maximum(0.0, alive_r - alive) + frontier * 0.55)[..., None]
            flash_line = (frontier > 0.72).astype(np.float32) * 0.45

            rgb = (base_plate + tear_l + tear_r + flash_line[..., None]) * scanline[..., None]
            alpha = np.clip(np.maximum(alive * 0.92, np.maximum(np.abs(alive_l - alive_r) * 0.88, frontier * 0.85)), 0.0, 1.0)
            out.append(_to_rgba_image(rgb, alpha, mask))

    else:  # shatter (Voronoi crystal shard separation)
        # Jittered Voronoi crystal sites
        gx_n, gy_n = 5, 5
        sites = []
        for iy in range(gy_n):
            for ix in range(gx_n):
                sx = (ix + 0.5 + float(rng.uniform(-0.36, 0.36))) / gx_n
                sy = (iy + 0.5 + float(rng.uniform(-0.36, 0.36))) / gy_n
                sites.append((sx, sy))
        sites_arr = np.array(sites, dtype=np.float32)
        n_cells = len(sites_arr)

        # Compute exact Voronoi cell assignment + edge distance via cKDTree
        pts = np.stack([xx.ravel(), yy.ravel()], axis=-1)
        tree = cKDTree(sites_arr)
        dists, idxs = tree.query(pts, k=2)
        cell_id = idxs[:, 0].reshape(h, w)
        # Distance to nearest Voronoi ridge (crack seam)
        seam_dist = (dists[:, 1] - dists[:, 0]).reshape(h, w).astype(np.float32)

        # Per-cell burst trigger, outward velocity, facet brightness, and rotation
        cell_vecs = sites_arr - np.array([0.5, 0.5], dtype=np.float32)
        cell_r = np.sqrt(np.sum(cell_vecs * cell_vecs, axis=1))
        cell_dir = cell_vecs / np.maximum(1e-4, cell_r[:, None])
        cell_trigger = np.clip(0.10 + 0.55 * (1.0 - cell_r / max(1e-4, float(cell_r.max()))) + rng.uniform(-0.08, 0.08, size=n_cells), 0.05, 0.72)
        cell_speed = rng.uniform(0.18, 0.42, size=n_cells).astype(np.float32)
        cell_shade = rng.uniform(0.55, 1.05, size=n_cells).astype(np.float32)
        cell_spin = rng.uniform(-0.85, 0.85, size=n_cells).astype(np.float32)

        # Build base shard color & specular facet map once
        base_facet = (
            c2[None, None, :] * (0.55 + 0.45 * cell_shade[cell_id][..., None])
            + c1[None, None, :] * np.exp(-seam_dist / 0.022)[..., None] * 0.75
        )
        base_seam_glow = np.exp(-seam_dist / 0.012)

        # Precompute per-cell bounding masks for fast shard transforms
        cell_masks = [cell_id == cid for cid in range(n_cells)]

        for p in progresses:
            acc_rgb = np.zeros((h, w, 3), dtype=np.float32)
            acc_a = np.zeros((h, w), dtype=np.float32)

            for cid in range(n_cells):
                local_t = float(np.clip((p - float(cell_trigger[cid])) / 0.52, 0.0, 1.0))
                ease_t = local_t * local_t
                fade = float(1.0 - smoothstep_scalar(0.55, 1.0, local_t))
                if fade <= 0.02:
                    continue
                # Inverse transform pixel coords back to source shard space
                cx, cy = float(sites_arr[cid, 0]), float(sites_arr[cid, 1])
                ox = float(cell_dir[cid, 0] * cell_speed[cid] * ease_t)
                oy = float(cell_dir[cid, 1] * cell_speed[cid] * ease_t + 0.08 * ease_t)
                ang = float(cell_spin[cid] * ease_t)
                scale = 1.0 - 0.32 * ease_t
                inv_s = 1.0 / max(0.25, scale)
                ca, sa = math.cos(-ang), math.sin(-ang)

                # Work on tight bounding box for speed
                dx = xx - (cx + ox)
                dy = yy - (cy + oy)
                ux = (dx * ca - dy * sa) * inv_s + cx
                uy = (dx * sa + dy * ca) * inv_s + cy

                ix = np.round(ux * w - 0.5).astype(np.int32)
                iy = np.round(uy * h - 0.5).astype(np.int32)
                in_b = (ix >= 0) & (ix < w) & (iy >= 0) & (iy < h)
                ix_c = np.clip(ix, 0, w - 1)
                iy_c = np.clip(iy, 0, h - 1)

                hit = in_b & cell_masks[cid][iy_c, ix_c]
                if not np.any(hit):
                    continue
                sd = seam_dist[iy_c, ix_c]
                # Shrink shard edge slightly as it cracks open
                gap = 0.003 + 0.016 * min(1.0, local_t * 2.5)
                shard_a = _smoothstep(gap * 0.5, gap * 1.4 + 1.5 / px_scale, sd) * hit.astype(np.float32) * fade * 0.94
                # Crystal specular glint flashes as shard tilts
                glint = 0.25 + 0.75 * abs(math.sin(ang * 2.5 + cid))
                rim_spec = np.exp(-np.maximum(0.0, sd - gap) / 0.014) * hit.astype(np.float32) * glint
                col = base_facet[iy_c, ix_c] + c1[None, None, :] * (rim_spec * 0.85)[..., None]

                # Painter's alpha composite
                inv_old = 1.0 - acc_a
                acc_rgb = acc_rgb + col * (shard_a * inv_old)[..., None]
                acc_a = np.clip(acc_a + shard_a * inv_old, 0.0, 1.0)

            # Early crack glow before shards fully detach
            pre_crack = float(math.exp(-((p - 0.18) / 0.16) ** 2))
            if pre_crack > 0.02:
                acc_rgb = acc_rgb + c1[None, None, :] * (base_seam_glow * pre_crack * 0.85)[..., None]
                acc_a = np.clip(np.maximum(acc_a, base_seam_glow * pre_crack * 0.8), 0.0, 1.0)

            out.append(_to_rgba_image(acc_rgb, acc_a, mask))

    return out


def smoothstep_scalar(edge0: float, edge1: float, x: float) -> float:
    diff = edge1 - edge0
    if abs(diff) < 1e-7:
        diff = -1e-7 if diff < 0.0 else 1e-7
    t = max(0.0, min(1.0, (x - edge0) / diff))
    return t * t * (3.0 - 2.0 * t)


# --------------------------------------------------------------------------- 4. IMPACT
def _render_impact(
    variant: str,
    w: int,
    h: int,
    frames: int,
    c1: np.ndarray,
    c2: np.ndarray,
    loop: bool,
    mask: np.ndarray | None,
    rng: np.random.Generator,
) -> list[Image.Image]:
    xx, yy = _grid_coords(w, h)
    # Centered isotropic coords in [-1, 1]
    cx_n = (xx - 0.5) * 2.0
    cy_n = (yy - 0.5) * 2.0
    r_n = np.sqrt(cx_n * cx_n + cy_n * cy_n)
    ang_n = np.arctan2(cy_n, cx_n)

    ts_raw = _frame_times(frames, loop=loop, oneshot=not loop)
    if loop:
        ts = [0.06 + 0.88 * (0.5 - 0.5 * math.cos(2.0 * math.pi * t)) for t in ts_raw]
    else:
        ts = [0.05 + 0.90 * t for t in ts_raw]

    out: list[Image.Image] = []

    if variant == "slash":
        # Curved anime crescent slash arc sweeping boldly across center-diagonal
        arc_cx, arc_cy, arc_r = -0.10, 0.26, 0.80
        dx = cx_n - arc_cx
        dy = cy_n - arc_cy
        dist_r = np.sqrt(dx * dx + dy * dy)
        theta = np.arctan2(dy, dx)  # arc spans roughly -2.45 rad to 0.15 rad

        # Trailing sparks peeling off along the arc
        n_sparks = 18
        sparks = []
        for _ in range(n_sparks):
            sp_th = float(rng.uniform(-2.3, 0.05))
            sp_r0 = arc_r + float(rng.uniform(-0.08, 0.08))
            sp_spd = float(rng.uniform(0.20, 0.52))
            sp_ang_out = sp_th + float(rng.uniform(-0.35, 0.35))
            sp_size = float(rng.uniform(0.020, 0.048))
            sp_t0 = float((sp_th + 2.45) / 2.6)
            sparks.append((sp_th, sp_r0, sp_spd, sp_ang_out, sp_size, sp_t0))

        th_start, th_end = -2.45, 0.15
        for t in ts:
            # Fast swipe acceleration then lingering fade
            head_p = 1.0 - (1.0 - min(1.0, t * 1.45)) ** 2.4
            tail_p = max(0.0, (t - 0.14) / 0.86) ** 1.45
            th_head = th_start + (th_end - th_start) * head_p
            th_tail = th_start + (th_end - th_start) * min(head_p - 0.08, tail_p)

            # Normalized position along currently active arc [0 = tail, 1 = head]
            span = max(0.18, th_head - th_tail)
            u_arc = (theta - th_tail) / span
            in_arc = _smoothstep(-0.05, 0.12, u_arc) * _smoothstep(1.04, 0.86, u_arc)
            # Tapered blade width: razor thin at leading tip and tail, thick near 0.72
            u_clamped = np.clip(u_arc, 0.0, 1.0)
            taper = (np.maximum(0.0, np.sin(u_clamped * math.pi)) ** 0.75) * (0.35 + 0.65 * u_clamped)
            fade = float(1.0 - smoothstep_scalar(0.68, 1.0, t)) * 0.92 + 0.08

            half_w = (0.020 + 0.185 * taper) * (0.45 + 0.55 * fade)
            # Slight inner crescent scoop for razor anime edge
            radial_err = dist_r - (arc_r + 0.04 * (1.0 - taper))
            core = np.exp(-((radial_err / np.maximum(0.012, half_w * 0.42)) ** 2)) * in_arc
            blade = np.exp(-((radial_err / np.maximum(0.022, half_w)) ** 2)) * in_arc
            glow = np.exp(-((radial_err / np.maximum(0.05, half_w * 2.1)) ** 2)) * in_arc * 0.55

            rgb = (
                c2[None, None, :] * (blade * 0.95 + glow * 0.75)[..., None]
                + c1[None, None, :] * (core * 1.15)[..., None]
            ) * fade
            alpha = np.clip(np.maximum(blade * 0.96, glow * 0.72) * fade, 0.0, 1.0)

            # Trailing velocity sparks
            for sp_th, sp_r0, sp_spd, sp_ang_out, sp_size, sp_t0 in sparks:
                age = t - sp_t0 * 0.65
                if 0.0 < age < 0.55:
                    k = age / 0.55
                    sx = arc_cx + sp_r0 * math.cos(sp_th) + math.cos(sp_ang_out) * sp_spd * k
                    sy = arc_cy + sp_r0 * math.sin(sp_th) + math.sin(sp_ang_out) * sp_spd * k
                    # Elongated spark streak along flight direction
                    ddx = cx_n - sx
                    ddy = cy_n - sy
                    ca, sa = math.cos(-sp_ang_out), math.sin(-sp_ang_out)
                    lx = ddx * ca - ddy * sa
                    ly = ddx * sa + ddy * ca
                    sp = np.exp(-((lx / (sp_size * 2.6)) ** 2 + (ly / (sp_size * 0.45)) ** 2)) * (1.0 - k)
                    rgb = rgb + (c1[None, None, :] * 0.7 + c2[None, None, :] * 0.3) * (sp * 1.1)[..., None]
                    alpha = np.clip(np.maximum(alpha, sp * 0.92), 0.0, 1.0)

            out.append(_to_rgba_image(rgb, alpha, mask))

    elif variant == "starburst":
        # Asymmetric multi-ray anime hit-confirm starburst
        n_rays = 12
        base_angles = np.linspace(-math.pi, math.pi, n_rays, endpoint=False) + rng.uniform(-0.12, 0.12, size=n_rays)
        ray_lens = np.array([0.88 if i % 3 == 0 else (0.58 if i % 2 == 0 else 0.42) for i in range(n_rays)], dtype=np.float32)
        ray_lens *= rng.uniform(0.88, 1.08, size=n_rays).astype(np.float32)
        ray_widths = np.array([0.095 if i % 3 == 0 else 0.062 for i in range(n_rays)], dtype=np.float32)

        for t in ts:
            # Snappy impact pop with subtle overshoot then taper out
            expand = 1.0 - math.exp(-t * 6.5) * math.cos(t * 5.0)
            expand = max(0.18, min(1.12, expand))
            fade = float(1.0 - smoothstep_scalar(0.62, 1.0, t)) * 0.90 + 0.10
            rot = t * 0.24

            star_field = np.zeros((h, w), dtype=np.float32)
            for a0, rlen, rw in zip(base_angles, ray_lens, ray_widths):
                da = np.abs(((ang_n - (a0 + rot) + math.pi) % (2.0 * math.pi)) - math.pi)
                # Sharp triangular spike tapering with radius
                max_r = max(0.12, float(rlen) * expand)
                r_frac = np.clip(r_n / max_r, 0.0, 1.2)
                ang_w = float(rw) * np.maximum(0.08, 1.0 - r_frac * 0.92) * (0.45 + 0.55 * fade)
                spike = np.exp(-((da / np.maximum(0.008, ang_w)) ** 2)) * _smoothstep(1.05, 0.72, r_frac)
                star_field = np.maximum(star_field, spike)

            # Hot diamond core + crisp expanding hit ring
            core_r = 0.24 * (1.0 - 0.45 * t) * expand
            core = np.exp(-((r_n / max(0.04, core_r)) ** 2))
            ring_r = 0.14 + 0.68 * (t ** 0.7)
            ring = np.exp(-(((r_n - ring_r) / 0.032) ** 2)) * (1.0 - 0.7 * t)

            rgb = (
                c2[None, None, :] * (star_field * 0.95 + ring * 0.8)[..., None]
                + c1[None, None, :] * (core * 1.15 + star_field * star_field * 0.75 + ring * 0.4)[..., None]
            ) * fade
            alpha = np.clip(np.maximum(star_field * 0.95, np.maximum(core * 0.98, ring * 0.85)) * fade, 0.0, 1.0)
            out.append(_to_rgba_image(rgb, alpha, mask))

    elif variant == "shockwave":
        ripple_noise = _tileable_fbm(h, w, rng, octaves=((3.0, 0.5), (9.0, 0.5)))
        for t in ts:
            fade = float(1.0 - smoothstep_scalar(0.66, 1.0, t)) * 0.88 + 0.12
            r_wave = 0.12 + 0.76 * (t ** 0.68)
            r_echo = 0.06 + 0.52 * (t ** 0.85)
            # Subtle organic azimuthal energy modulation around the wavefront
            az_mod = 0.025 * np.sin(ang_n * 6.0 + t * 5.0) + 0.03 * (ripple_noise - 0.5)
            d_main = (r_n + az_mod) - r_wave
            d_echo = r_n - r_echo

            # Crisp leading wavefront + trailing wake behind ring
            w_lead = 0.038 + 0.025 * (1.0 - t)
            w_trail = 0.11 + 0.06 * (1.0 - t)
            ring_main = np.where(d_main >= 0.0, np.exp(-((d_main / w_lead) ** 2)), np.exp(-((d_main / w_trail) ** 2)))
            ring_core = np.exp(-((d_main / max(0.012, w_lead * 0.42)) ** 2))
            ring_echo = np.exp(-((d_echo / 0.030) ** 2)) * 0.55 * (1.0 - 0.45 * t)
            # Radial energy streaks inside wake
            streaks = (0.5 + 0.5 * np.cos(ang_n * 18.0 + t * 3.0)) ** 4 * np.exp(-(((r_n - r_wave * 0.85) / 0.12) ** 2)) * 0.45

            rgb = (
                c2[None, None, :] * (ring_main * 0.9 + ring_echo * 0.8 + streaks)[..., None]
                + c1[None, None, :] * (ring_core * 1.15 + ring_echo * 0.35)[..., None]
            ) * fade
            alpha = np.clip(np.maximum(ring_main * 0.94, np.maximum(ring_echo * 0.72, streaks * 0.6)) * fade, 0.0, 1.0)
            out.append(_to_rgba_image(rgb, alpha, mask))

    else:  # ink_burst
        warp = _tileable_fbm(h, w, rng, octaves=((2.5, 0.45), (7.0, 0.55)))
        n_drops = 22
        drops = [
            (
                float(rng.uniform(-math.pi, math.pi)),
                float(rng.uniform(0.35, 0.92)),
                float(rng.uniform(0.032, 0.082)),
                float(rng.uniform(1.4, 2.8)),
            )
            for _ in range(n_drops)
        ]

        for t in ts:
            expand = 0.18 + 0.82 * (1.0 - (1.0 - t) ** 2.2)
            fade = float(1.0 - smoothstep_scalar(0.75, 1.0, t)) * 0.88 + 0.12
            # Central organic ink splat core with radial brush tongues
            lobes = 0.24 + 0.16 * np.sin(ang_n * 7.0 + 0.6) + 0.11 * np.cos(ang_n * 11.0 - 1.1) + 0.22 * (warp - 0.5)
            core_r = np.maximum(0.08, lobes) * (0.48 + 0.45 * expand)
            ink_a = _smoothstep(core_r + 0.035, core_r - 0.025, r_n)

            # Accent vermilion/secondary flash inside early impact
            accent_flash = np.exp(-((r_n / (0.28 * expand + 0.06)) ** 2)) * (1.0 - 0.65 * t)

            # Flying elongated ink droplets & brush flicks
            for d_ang, d_dist, d_rad, stretch in drops:
                dist_now = d_dist * expand
                dx = cx_n - math.cos(d_ang) * dist_now
                dy = cy_n - math.sin(d_ang) * dist_now
                ca, sa = math.cos(-d_ang), math.sin(-d_ang)
                lx = dx * ca - dy * sa
                ly = dx * sa + dy * ca
                # Teardrop elongated radially
                dr = np.sqrt((lx / (d_rad * stretch)) ** 2 + (ly / d_rad) ** 2)
                drop = _smoothstep(1.12, 0.72, dr + 0.18 * (warp - 0.5))
                ink_a = np.maximum(ink_a, drop)

            rgb = c1[None, None, :] * (1.0 - accent_flash[..., None] * 0.75) + c2[None, None, :] * (accent_flash * 0.95)[..., None]
            alpha = np.clip(np.maximum(ink_a * 0.96, accent_flash * 0.75) * fade, 0.0, 1.0)
            out.append(_to_rgba_image(rgb, alpha, mask))

    return out


# --------------------------------------------------------------------------- 5. GLASS_FX
def _render_glass_fx(
    variant: str,
    w: int,
    h: int,
    frames: int,
    c1: np.ndarray,
    c2: np.ndarray,
    loop: bool,
    mask: np.ndarray | None,
    rng: np.random.Generator,
) -> list[Image.Image]:
    xx, yy = _grid_coords(w, h)
    px_scale = float(min(w, h))

    ts_raw = _frame_times(frames, loop=loop, oneshot=not loop)
    if loop:
        progresses = [0.12 + 0.84 * (0.5 - 0.5 * math.cos(2.0 * math.pi * t)) for t in ts_raw]
    else:
        progresses = [0.10 + 0.90 * t for t in ts_raw]

    out: list[Image.Image] = []

    if variant == "condensation":
        mist_noise = _tileable_fbm(h, w, rng, octaves=((4.0, 0.5), (12.0, 0.5)))
        # Pre-generate 48 organic water droplets with nucleation times & slow gravity beading
        n_drops = 48
        drops = []
        for i in range(n_drops):
            dx0 = float(rng.uniform(0.06, 0.94))
            dy0 = float(rng.uniform(0.06, 0.92))
            is_hero = i < 10
            rad_max = float(rng.uniform(0.032, 0.062) if is_hero else rng.uniform(0.012, 0.030))
            t_born = float(rng.uniform(0.0, 0.45))
            slide = float(rng.uniform(0.05, 0.14) if is_hero else rng.uniform(0.0, 0.02))
            aspect = float(rng.uniform(1.06, 1.24) if is_hero else rng.uniform(0.95, 1.12))
            drops.append((dx0, dy0, rad_max, t_born, slide, aspect))

        edge_mist_base = np.clip(1.0 - np.minimum(np.minimum(xx, 1.0 - xx), np.minimum(yy, 1.0 - yy)) / 0.34, 0.0, 1.0)
        white = np.array([1.0, 1.0, 1.0], dtype=np.float32)

        for p in progresses:
            # Soft condensation fog veil
            mist = (0.14 + 0.24 * edge_mist_base) * (0.65 + 0.35 * mist_noise) * (0.35 + 0.65 * p)
            rgb = (c2 * 0.45 + c1 * 0.55)[None, None, :] * mist[..., None]
            alpha = mist.copy()

            for dx0, dy0, rad_max, t_born, slide, aspect in drops:
                grow = float(np.clip((p - t_born) / max(0.15, 1.0 - t_born), 0.0, 1.0))
                if grow <= 0.04:
                    continue
                rad = rad_max * (0.28 + 0.72 * math.sqrt(grow))
                cy = dy0 + slide * (grow * grow)
                # Subtle teardrop elongation
                rx = (xx - dx0) * (w / px_scale) / rad
                ry = (yy - cy) * (h / px_scale) / (rad * aspect)
                # Slightly fuller bottom on larger beads
                rx = rx * (1.0 - 0.10 * np.clip(ry, -1.0, 1.0))
                r2 = rx * rx + ry * ry
                r = np.sqrt(r2)
                inside = _smoothstep(1.06, 0.88, r)
                if not np.any(inside > 0.01):
                    continue

                # Physically grounded droplet optics:
                # 1) Darkened lower rim shadow
                rim_shadow = np.exp(-(((rx - 0.18) ** 2 + (ry - 0.28) ** 2) / 0.42)) * inside * 0.48
                # 2) Crisp bright upper-left specular highlight
                spec_ul = np.exp(-(((rx + 0.34) ** 2 + (ry + 0.34) ** 2) / 0.075)) * inside
                # 3) Lower-right refracted caustic crescent
                caustic_lr = np.exp(-(((r - 0.72) ** 2) / 0.045)) * _smoothstep(-0.1, 0.65, (rx + ry) * 0.7) * inside
                # 4) Subtle perimeter meniscus ring
                outline = np.exp(-(((r - 0.92) ** 2) / 0.018)) * inside * 0.55

                drop_col = (
                    c2[None, None, :] * (0.38 + 0.25 * outline[..., None]) * (1.0 - rim_shadow[..., None])
                    + c1[None, None, :] * (caustic_lr * 0.85 + outline * 0.45)[..., None]
                    + white[None, None, :] * (spec_ul * 1.15)[..., None]
                )
                drop_a = np.clip((0.28 + 0.32 * rim_shadow + 0.58 * caustic_lr + 0.88 * spec_ul + 0.35 * outline) * inside, 0.0, 0.96)

                # Clear mist trail right behind sliding hero droplets
                if slide > 0.04:
                    trail = _smoothstep(rad * 0.95, rad * 0.4, np.abs((xx - dx0) * (w / px_scale))) * _smoothstep(dy0 - rad, dy0, yy) * _smoothstep(cy, cy - rad * 0.5, yy)
                    alpha = alpha * (1.0 - 0.55 * trail)

                rgb = rgb * (1.0 - drop_a[..., None]) + drop_col * drop_a[..., None]
                alpha = np.clip(alpha + drop_a * (1.0 - alpha), 0.0, 1.0)

            out.append(_to_rgba_image(rgb, alpha, mask))

    elif variant == "frost":
        # Distance inward from mask boundary or frame edges
        if mask is not None and np.any(mask > 0.12):
            ed = ndimage.distance_transform_edt(mask > 0.12).astype(np.float32)
            edge_dist = ed / max(1.0, float(ed.max()))
        else:
            edge_dist = np.minimum(np.minimum(xx, 1.0 - xx), np.minimum(yy, 1.0 - yy)) * 2.0

        # Feathery dendritic ice fronds + 60-degree crystalline facets
        n_macro = _tileable_fbm(h, w, rng, octaves=((8.0, 0.45), (18.0, 0.35), (34.0, 0.20)))
        n_fine = _tileable_fbm(h, w, rng, octaves=((2.5, 0.45), (6.0, 0.35), (14.0, 0.20)))
        ridge_macro = 1.0 - np.abs(n_macro * 2.0 - 1.0)
        ridge_fine = 1.0 - np.abs(n_fine * 2.0 - 1.0)
        # Radial feathery fronds from center/edges + 6-fold hexagonal crystal veins
        ang_c = np.arctan2(yy - 0.5, xx - 0.5)
        r_c = np.sqrt((xx - 0.5) ** 2 + (yy - 0.5) ** 2)
        fronds = (0.5 + 0.5 * np.cos(ang_c * 14.0 + n_macro * 5.2 + r_c * 6.0)) ** 1.6
        ang60 = math.pi / 3.0
        hex_a = np.abs(np.cos((xx * 9.0 + n_macro * 2.2) * math.pi))
        hex_b = np.abs(np.cos(((xx * math.cos(ang60) + yy * math.sin(ang60)) * 9.0 + n_fine * 2.2) * math.pi))
        hex_c = np.abs(np.cos(((xx * math.cos(-ang60) + yy * math.sin(-ang60)) * 9.0 - n_macro * 2.2) * math.pi))
        hex_veins = np.maximum(hex_a, np.maximum(hex_b, hex_c)) ** 2.2
        dendrite = np.clip(ridge_macro * 0.46 + fronds * 0.30 + ridge_fine * 0.14 + hex_veins * 0.18, 0.0, 1.0).astype(np.float32)
        crystal_glint = (dendrite ** 4.2) * (0.4 + 0.6 * ridge_fine)

        # Creeping arrival field: corners & edges freeze first, feathery fronds lead the front
        corner_bias = np.clip(1.0 - r_c * 1.15, 0.0, 1.0)
        arrival = np.clip(edge_dist * 0.56 + corner_bias * 0.18 + (1.0 - dendrite) * 0.34, 0.0, 1.0)
        lo, hi = float(arrival.min()), float(arrival.max())
        arrival = (arrival - lo) / max(1e-6, hi - lo)

        for p in progresses:
            # Frost covers up to ~74% inward at full progress so center remains legible for HUD glass
            reach = 0.08 + 0.68 * p
            frozen = _smoothstep(-0.075, 0.085, reach - arrival)
            front_edge = np.exp(-(((reach - arrival) / 0.065) ** 2)) * (0.35 + 0.65 * dendrite)

            ice_col = (
                c2[None, None, :] * (0.48 + 0.32 * (1.0 - dendrite[..., None]))
                + c1[None, None, :] * (0.52 + 0.48 * dendrite[..., None])
                + np.array([1.0, 1.0, 1.0], dtype=np.float32)[None, None, :] * (crystal_glint * 0.72 + front_edge * 0.58)[..., None]
            )
            alpha = np.clip(frozen * (0.30 + 0.60 * dendrite) + front_edge * 0.52, 0.0, 0.94)
            out.append(_to_rgba_image(ice_col, alpha, mask))

    else:  # crack (branching specular glass fracture propagation)
        # Impact epicenter slightly off-center for dramatic composition
        epic_x = float(rng.uniform(0.36, 0.64))
        epic_y = float(rng.uniform(0.36, 0.64))

        # Generate primary radial jagged rays + forked secondary branches + concentric cross-links
        segments: list[tuple[float, float, float, float, float, float, float]] = []
        # Each segment: (ax, ay, bx, by, t_start, t_end, width_px)
        n_rays = 8
        ray_pts: list[list[tuple[float, float, float]]] = []
        base_angs = np.linspace(0.0, 2.0 * math.pi, n_rays, endpoint=False) + rng.uniform(-0.22, 0.22, size=n_rays)

        for r_idx, a0 in enumerate(base_angs):
            cx, cy = epic_x, epic_y
            ang = float(a0)
            steps = 7
            step_len = float(rng.uniform(0.075, 0.115))
            pts_this = [(cx, cy, 0.0)]
            for s in range(steps):
                t0 = s / float(steps) * 0.86
                t1 = (s + 1) / float(steps) * 0.86
                ang += float(rng.uniform(-0.24, 0.24))
                nx = cx + math.cos(ang) * step_len
                ny = cy + math.sin(ang) * step_len
                w_px = max(1.1, 2.7 - s * 0.24)
                segments.append((cx, cy, nx, ny, t0, t1, w_px))
                pts_this.append((nx, ny, t1))

                # Fork secondary branch mid-way
                if s in (2, 4) and (r_idx + s) % 2 == 0:
                    b_ang = ang + float(rng.choice([-1.0, 1.0]) * rng.uniform(0.45, 0.85))
                    bx, by = nx, ny
                    for bs in range(3):
                        bt0 = min(0.95, t1 + bs * 0.08)
                        bt1 = min(1.0, bt0 + 0.08)
                        b_ang += float(rng.uniform(-0.22, 0.22))
                        bnx = bx + math.cos(b_ang) * (step_len * 0.72)
                        bny = by + math.sin(b_ang) * (step_len * 0.72)
                        segments.append((bx, by, bnx, bny, bt0, bt1, max(0.9, 1.7 - bs * 0.25)))
                        bx, by = bnx, bny

                cx, cy = nx, ny
            ray_pts.append(pts_this)

        # Concentric spiderweb cross-links connecting adjacent radial rays
        for ring_step in (1, 2, 3):
            for r_idx in range(n_rays):
                if (r_idx + ring_step) % 3 == 0:
                    continue
                p_a = ray_pts[r_idx][ring_step]
                p_b = ray_pts[(r_idx + 1) % n_rays][ring_step]
                ct0 = max(p_a[2], p_b[2]) + 0.04
                ct1 = min(1.0, ct0 + 0.12)
                segments.append((p_a[0], p_a[1], p_b[0], p_b[1], ct0, ct1, 1.15))

        # Precompute per-segment distance fields for ultra-fast frame assembly
        seg_data = []
        light_dx, light_dy = -0.7071 / w, -0.7071 / h
        for ax, ay, bx, by, t0, t1, w_px in segments:
            d2, s_param = _segment_dist_sq(xx, yy, ax, ay, bx, by)
            d_px = np.sqrt(d2) * px_scale
            # Offset sample for specular refraction bevel next to crack
            d2_off, _ = _segment_dist_sq(xx + light_dx * 1.6, yy + light_dy * 1.6, ax, ay, bx, by)
            d_off_px = np.sqrt(d2_off) * px_scale
            seg_data.append((d_px, d_off_px, s_param, t0, t1, w_px))

        epic_r = np.sqrt((xx - epic_x) ** 2 + (yy - epic_y) ** 2) * px_scale
        white = np.array([1.0, 1.0, 1.0], dtype=np.float32)

        for p in progresses:
            spec_line = np.zeros((h, w), dtype=np.float32)
            shadow_line = np.zeros((h, w), dtype=np.float32)
            refract_halo = np.zeros((h, w), dtype=np.float32)

            for d_px, d_off_px, s_param, t0, t1, w_px in seg_data:
                if p <= t0:
                    continue
                frac = float(min(1.0, (p - t0) / max(1e-4, t1 - t0)))
                tip_mask = _smoothstep(frac + 0.04, frac - 0.04, s_param)
                # Taper tip of growing crack
                local_w = w_px * (0.45 + 0.55 * _smoothstep(frac, max(0.0, frac - 0.35), s_param))
                core = np.exp(-((d_px / np.maximum(0.65, local_w * 0.55)) ** 2)) * tip_mask
                sh = np.exp(-((d_off_px / np.maximum(0.9, local_w * 0.72)) ** 2)) * tip_mask
                halo = np.exp(-((d_px / np.maximum(2.0, local_w * 2.4)) ** 2)) * tip_mask * 0.42
                spec_line = np.maximum(spec_line, core)
                shadow_line = np.maximum(shadow_line, sh)
                refract_halo = np.maximum(refract_halo, halo)

            # Crushed glass impact star at epicenter
            epic_core = np.exp(-((epic_r / max(2.5, px_scale * 0.022)) ** 2)) * (0.5 + 0.5 * min(1.0, p * 3.0))
            spec_line = np.maximum(spec_line, epic_core)

            rgb = (
                (c2 * 0.22)[None, None, :] * shadow_line[..., None]
                + c2[None, None, :] * refract_halo[..., None]
                + (c1 * 0.6 + white * 0.4)[None, None, :] * spec_line[..., None]
            )
            alpha = np.clip(np.maximum(spec_line * 0.96, np.maximum(shadow_line * 0.58, refract_halo * 0.52)), 0.0, 1.0)
            out.append(_to_rgba_image(rgb, alpha, mask))

    return out


# --------------------------------------------------------------------------- 6. AMBIENT
def _render_ambient(
    variant: str,
    w: int,
    h: int,
    frames: int,
    c1: np.ndarray,
    c2: np.ndarray,
    loop: bool,
    mask: np.ndarray | None,
    rng: np.random.Generator,
) -> list[Image.Image]:
    xx, yy = _grid_coords(w, h)
    px_scale = float(min(w, h))

    # Particle counts & depth-layer physics per variant
    counts = {"embers": 34, "dust": 40, "petals": 24, "plankton": 32, "snow": 44}
    n_parts = counts.get(variant, 34)

    particles = []
    for i in range(n_parts):
        # 3 depth layers: 0=far (small, soft bokeh), 1=mid (crisp), 2=near (large soft bokeh)
        layer = 0 if i < int(n_parts * 0.45) else (1 if i < int(n_parts * 0.82) else 2)
        x0 = float(rng.uniform(0.0, 1.0))
        y0 = float(rng.uniform(0.0, 1.0))
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        pulse_freq = int(rng.choice([1, 1, 2]))
        sway_freq = int(rng.choice([1, 2]))

        if variant == "embers":
            vx = int(rng.choice([0, 0, 1])) if loop else float(rng.uniform(-0.15, 0.25))
            vy = -(layer + 1) if loop else -float(rng.uniform(0.6, 1.6))
            rad = (0.012, 0.020, 0.032)[layer] * float(rng.uniform(0.75, 1.3))
            sway_x = float(rng.uniform(0.025, 0.065))
            sway_y = float(rng.uniform(0.005, 0.020))
            spin = int(rng.choice([-1, 1]))
        elif variant == "dust":
            vx = int(rng.choice([0, 1])) if loop else float(rng.uniform(-0.2, 0.3))
            vy = int(rng.choice([0, -1])) if loop else float(rng.uniform(-0.25, 0.25))
            rad = (0.015, 0.026, 0.048)[layer] * float(rng.uniform(0.75, 1.35))
            sway_x = float(rng.uniform(0.03, 0.08))
            sway_y = float(rng.uniform(0.025, 0.07))
            spin = 0
        elif variant == "petals":
            vx = 1 if loop else float(rng.uniform(0.35, 0.9))
            vy = (1 if layer == 0 else (1 if layer == 1 else 2)) if loop else float(rng.uniform(0.55, 1.3))
            rad = (0.018, 0.030, 0.046)[layer] * float(rng.uniform(0.8, 1.25))
            sway_x = float(rng.uniform(0.035, 0.08))
            sway_y = float(rng.uniform(0.015, 0.04))
            spin = int(rng.choice([-2, -1, 1, 2]))
        elif variant == "plankton":
            vx = int(rng.choice([-1, 0, 1])) if loop else float(rng.uniform(-0.35, 0.35))
            vy = int(rng.choice([-1, 0, 0])) if loop else float(rng.uniform(-0.35, 0.2))
            rad = (0.014, 0.024, 0.042)[layer] * float(rng.uniform(0.75, 1.3))
            sway_x = float(rng.uniform(0.04, 0.09))
            sway_y = float(rng.uniform(0.03, 0.08))
            spin = int(rng.choice([-1, 1]))
        else:  # snow
            vx = int(rng.choice([0, 1])) if loop else float(rng.uniform(0.1, 0.45))
            vy = (layer + 1) if loop else float(rng.uniform(0.65, 1.6))
            rad = (0.012, 0.022, 0.040)[layer] * float(rng.uniform(0.75, 1.3))
            sway_x = float(rng.uniform(0.025, 0.07))
            sway_y = float(rng.uniform(0.005, 0.015))
            spin = int(rng.choice([-1, 1]))

        tint_mix = float(rng.uniform(0.0, 1.0))
        particles.append((layer, x0, y0, vx, vy, rad, sway_x, sway_y, sway_freq, pulse_freq, phase, spin, tint_mix))

    # Subtle diagonal light shaft for cathedral dust motes
    dust_shaft = None
    if variant == "dust":
        u_shaft = (xx * 0.72 + yy * 0.69)
        dust_shaft = (0.55 + 0.45 * np.exp(-(((u_shaft - 0.52) / 0.28) ** 2))).astype(np.float32)

    ts = _frame_times(frames, loop=loop, oneshot=False)
    out: list[Image.Image] = []

    for t in ts:
        acc_rgb = np.zeros((h, w, 3), dtype=np.float32)
        acc_a = np.zeros((h, w), dtype=np.float32)

        for layer, x0, y0, vx, vy, rad, sway_x, sway_y, sway_freq, pulse_freq, phase, spin, tint_mix in particles:
            px = (x0 + vx * t + sway_x * math.sin(2.0 * math.pi * sway_freq * t + phase)) % 1.0
            py = (y0 + vy * t + sway_y * math.cos(2.0 * math.pi * sway_freq * t + phase * 1.3)) % 1.0

            # Periodic wrapped signed delta in [-0.5, 0.5] so particles wrap seamlessly across canvas edges!
            dx = (((xx - px) + 0.5) % 1.0) - 0.5
            dy = (((yy - py) + 0.5) % 1.0) - 0.5
            dx_iso = dx * (w / px_scale)
            dy_iso = dy * (h / px_scale)

            # Softness & opacity by depth layer
            soft = (2.1, 1.15, 2.6)[layer]
            layer_alpha = (0.48, 0.88, 0.58)[layer]
            pulse = 0.66 + 0.34 * math.sin(2.0 * math.pi * pulse_freq * t + phase)

            if variant == "petals":
                # Rotating curved petal silhouette with 3D tumble foreshortening
                ang = 2.0 * math.pi * spin * t + phase
                tumble = 0.38 + 0.62 * abs(math.cos(2.0 * math.pi * pulse_freq * t + phase * 0.7))
                ca, sa = math.cos(ang), math.sin(ang)
                lx = dx_iso * ca - dy_iso * sa
                ly = dx_iso * sa + dy_iso * ca
                # Organic teardrop petal curve
                p_rad_x = rad * 1.35
                p_rad_y = rad * 0.72 * tumble
                curve_y = ly - 0.16 * rad * ((lx / max(1e-4, p_rad_x)) ** 2)
                r = np.sqrt((lx / max(1e-4, p_rad_x)) ** 2 + (curve_y / max(1e-4, p_rad_y)) ** 2)
                if layer == 1:
                    shape = _smoothstep(1.12, 0.62, r)
                else:
                    shape = np.exp(-((r / (0.78 * soft * 0.65)) ** 2))
                col = c1 * (1.0 - tint_mix * 0.55) + c2 * (tint_mix * 0.55)
                # Subtle bright petal edge
                col_map = col[None, None, :] * (0.85 + 0.25 * (1.0 - np.clip(r, 0.0, 1.0))[..., None])
                p_a = shape * layer_alpha * (0.78 + 0.22 * pulse)
                acc_rgb = acc_rgb + col_map * (p_a * (1.0 - acc_a * 0.45))[..., None]
                acc_a = np.clip(acc_a + p_a * (1.0 - acc_a * 0.65), 0.0, 1.0)
            else:
                r = np.sqrt(dx_iso * dx_iso + dy_iso * dy_iso) / max(1e-4, rad)
                if variant == "embers":
                    # Slightly stretched vertically along rising heat current, white-hot center + fiery glow
                    r_el = np.sqrt((dx_iso / max(1e-4, rad * 0.82)) ** 2 + (dy_iso / max(1e-4, rad * 1.28)) ** 2)
                    core = np.exp(-((r_el / 0.48) ** 2))
                    halo = np.exp(-((r_el / (1.05 * soft * 0.65)) ** 2)) * 0.72
                    p_a = np.clip((core * 0.95 + halo * 0.62) * layer_alpha * pulse, 0.0, 1.0)
                    col_map = c1[None, None, :] * halo[..., None] + c2[None, None, :] * core[..., None]
                    acc_rgb = acc_rgb + col_map * (layer_alpha * pulse)
                    acc_a = np.clip(acc_a + p_a * (1.0 - acc_a * 0.5), 0.0, 1.0)
                elif variant == "plankton":
                    # Bioluminescent core + undulating aqua aura
                    core = np.exp(-((r / 0.42) ** 2))
                    halo = np.exp(-((r / (1.18 * soft * 0.7)) ** 2))
                    biolum = 0.42 + 0.58 * (pulse ** 2)
                    p_a = np.clip((core * 0.9 + halo * 0.55) * layer_alpha * biolum, 0.0, 1.0)
                    col_map = (c1 * (1.0 - tint_mix * 0.4) + c2 * (tint_mix * 0.4))[None, None, :] * halo[..., None] + np.array([0.85, 1.0, 0.98], dtype=np.float32)[None, None, :] * (core * 0.85)[..., None]
                    acc_rgb = acc_rgb + col_map * (layer_alpha * biolum)
                    acc_a = np.clip(acc_a + p_a * (1.0 - acc_a * 0.5), 0.0, 1.0)
                elif variant == "snow":
                    # Soft bokeh snow disc + delicate 6-point crystal glint on mid-layer flakes
                    disc = _smoothstep(1.15, 0.35, r / (0.72 * soft * 0.72)) if layer != 1 else np.exp(-((r / 0.68) ** 2.4))
                    glint = 0.0
                    if layer == 1:
                        ang_p = np.arctan2(dy_iso, dx_iso) + 2.0 * math.pi * spin * t
                        star6 = (0.5 + 0.5 * np.cos(ang_p * 6.0)) ** 3
                        glint = star6 * np.exp(-((r / 0.95) ** 2)) * 0.45
                    shape = np.clip(disc + glint, 0.0, 1.0)
                    col = c1 * (1.0 - tint_mix * 0.35) + c2 * (tint_mix * 0.35)
                    p_a = shape * layer_alpha * (0.8 + 0.2 * pulse)
                    acc_rgb = acc_rgb + col[None, None, :] * p_a[..., None]
                    acc_a = np.clip(acc_a + p_a * (1.0 - acc_a * 0.55), 0.0, 1.0)
                else:  # dust (warm bokeh motes with soft optical ring falloff)
                    bokeh = np.exp(-((r / (0.85 * soft * 0.68)) ** 2.2))
                    bokeh_ring = np.exp(-(((r - 0.62) / 0.22) ** 2)) * 0.25 if layer == 2 else 0.0
                    shape = np.clip(bokeh + bokeh_ring, 0.0, 1.0)
                    col = c1 * (1.0 - tint_mix * 0.45) + c2 * (tint_mix * 0.45)
                    p_a = shape * layer_alpha * pulse
                    if dust_shaft is not None:
                        p_a = p_a * dust_shaft
                    acc_rgb = acc_rgb + col[None, None, :] * p_a[..., None]
                    acc_a = np.clip(acc_a + p_a * (1.0 - acc_a * 0.5), 0.0, 1.0)

        out.append(_to_rgba_image(acc_rgb, acc_a, mask))

    return out


# --------------------------------------------------------------------------- Spritesheet packer
def pack_spritesheet(
    frames: list[Image.Image],
    sheet_max: int = 1024,
) -> tuple[Image.Image, dict[str, int]]:
    """Pack RGBA frames into a Roblox-cap-compliant (<= sheet_max x sheet_max) spritesheet.

    Selects (cols, rows, cell_w, cell_h) to maximize per-frame pixel area while strictly
    guaranteeing `cols * cell_w <= sheet_max` and `rows * cell_h <= sheet_max`.
    """
    if not frames:
        raise ValueError("frames must be non-empty")
    if sheet_max < 16:
        raise ValueError(f"sheet_max must be >= 16, got {sheet_max}")

    n = len(frames)
    fw, fh = frames[0].size
    best: tuple[tuple[int, int, int], int, int, int, int] | None = None

    for cols in range(1, n + 1):
        rows = math.ceil(n / cols)
        scale = min(1.0, sheet_max / float(cols * fw), sheet_max / float(rows * fh))
        cw = max(1, int(math.floor(fw * scale)))
        ch = max(1, int(math.floor(fh * scale)))
        while cols * cw > sheet_max and cw > 1:
            cw -= 1
        while rows * ch > sheet_max and ch > 1:
            ch -= 1
        if cols * cw > sheet_max or rows * ch > sheet_max:
            continue
        area = cw * ch
        wasted = cols * rows - n
        aspect_pen = abs(cols * cw - rows * ch)
        key = (area, -wasted, -aspect_pen, int(cols >= rows))
        if best is None or key > best[0]:
            best = (key, cols, rows, cw, ch)

    if best is None:
        raise ValueError(f"cannot pack {n} frames of {fw}x{fh} within {sheet_max}x{sheet_max}")

    _, cols, rows, cell_w, cell_h = best
    sheet_w = cols * cell_w
    sheet_h = rows * cell_h
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (0, 0, 0, 0))

    for i, im in enumerate(frames):
        cell = im if im.size == (cell_w, cell_h) else im.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
        x = (i % cols) * cell_w
        y = (i // cols) * cell_h
        sheet.paste(cell, (x, y))

    grid = {
        "cols": int(cols),
        "rows": int(rows),
        "cell_w": int(cell_w),
        "cell_h": int(cell_h),
        "sheet_w": int(sheet_w),
        "sheet_h": int(sheet_h),
    }
    return sheet, grid


# --------------------------------------------------------------------------- Public Python API
def render_uifx(
    kind: str,
    *,
    variant: str | None = None,
    frames: int = 24,
    fps: int = 20,
    size: tuple[int, int] | str = (256, 256),
    color: str | tuple[int, int, int] | None = None,
    color2: str | tuple[int, int, int] | None = None,
    mask: Image.Image | np.ndarray | str | None = None,
    fill: float = 0.72,
    loop: bool = False,
    sheet: bool = False,
    sheet_max: int = 1024,
    seed: int = 7,
) -> dict[str, Any]:
    """Render an animated UI VFX sequence and optional Roblox-compliant spritesheet.

    Returns a dictionary containing:
      kind, variant, frames (list[PIL.Image.Image]), frame_size ([w, h]), fps, loop,
      fill, color, color2, seed, sheet (PIL.Image.Image | None), grid (dict | None).
    """
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}; expected one of {', '.join(KINDS)}")
    resolved_variant = variant or DEFAULT_VARIANTS[kind]
    if resolved_variant not in VARIANTS[kind]:
        raise ValueError(
            f"unknown variant {resolved_variant!r} for kind {kind!r}; expected one of {', '.join(VARIANTS[kind])}"
        )
    if frames < 1:
        raise ValueError(f"frames must be >= 1, got {frames}")
    if fps < 1:
        raise ValueError(f"fps must be >= 1, got {fps}")

    w, h = parse_size(size)
    def_c1, def_c2 = DEFAULT_COLORS[(kind, resolved_variant)]
    c1, c1_hex = parse_hex_color(color if color is not None else def_c1)
    c2, c2_hex = parse_hex_color(color2 if color2 is not None else def_c2)
    mask_arr = _load_mask(mask, w, h)
    rng = np.random.default_rng(int(seed))

    if kind == "fluid":
        imgs = _render_fluid(resolved_variant, w, h, frames, c1, c2, fill, loop, mask_arr, rng)
    elif kind == "holofoil":
        imgs = _render_holofoil(resolved_variant, w, h, frames, c1, c2, loop, mask_arr, rng)
    elif kind == "dissolve":
        imgs = _render_dissolve(resolved_variant, w, h, frames, c1, c2, loop, mask_arr, rng)
    elif kind == "impact":
        imgs = _render_impact(resolved_variant, w, h, frames, c1, c2, loop, mask_arr, rng)
    elif kind == "glass_fx":
        imgs = _render_glass_fx(resolved_variant, w, h, frames, c1, c2, loop, mask_arr, rng)
    else:  # ambient
        imgs = _render_ambient(resolved_variant, w, h, frames, c1, c2, loop, mask_arr, rng)

    sheet_img: Image.Image | None = None
    grid: dict[str, int] | None = None
    if sheet:
        sheet_img, grid = pack_spritesheet(imgs, sheet_max=int(sheet_max))

    return {
        "kind": kind,
        "variant": resolved_variant,
        "frames": imgs,
        "frame_size": [w, h],
        "fps": int(fps),
        "loop": bool(loop),
        "fill": float(fill),
        "color": c1_hex,
        "color2": c2_hex,
        "seed": int(seed),
        "sheet": sheet_img,
        "grid": grid,
    }


def save_uifx(
    target: str,
    result: dict[str, Any],
    art_root: str = "assets/ui/art",
    mask_path: str | None = None,
) -> dict[str, Any]:
    """Write rendered frames (`<piece>_f000.png`..), optional `<piece>_sheet.png`, and `<piece>.uifx.json`."""
    if "/" not in target:
        raise ValueError(f"target must be <identity>/<piece>, got {target!r}")
    ident, piece = target.split("/", 1)
    out_dir = os.path.join(art_root, ident) if os.path.isabs(art_root) else os.path.join(ROOT, art_root, ident)
    os.makedirs(out_dir, exist_ok=True)

    # Remove stale frames from previous runs with a higher frame count
    prefix = f"{piece}_f"
    for existing in os.listdir(out_dir):
        if existing.startswith(prefix) and existing.endswith(".png"):
            suffix = existing[len(prefix):-4]
            if suffix.isdigit():
                os.remove(os.path.join(out_dir, existing))

    frame_paths: list[str] = []
    frame_files: list[str] = []
    for idx, im in enumerate(result["frames"]):
        fname = f"{piece}_f{idx:03d}.png"
        fpath = os.path.join(out_dir, fname)
        im.save(fpath)
        frame_paths.append(fpath)
        frame_files.append(fname)

    sheet_path: str | None = None
    sheet_file: str | None = None
    if result.get("sheet") is not None:
        sheet_file = f"{piece}_sheet.png"
        sheet_path = os.path.join(out_dir, sheet_file)
        result["sheet"].save(sheet_path)

    n_frames = len(frame_files)
    fps = int(result["fps"])
    loop = bool(result["loop"])
    frame_template = f"{ident}/{piece}_f{{k:03d}}"
    if loop:
        reel_macro: dict[str, Any] = {
            "macro": "cycle",
            "frames": frame_template,
            "count": n_frames,
            "fps": fps,
        }
    else:
        reel_macro = {
            "macro": "flipbook",
            "frames": frame_template,
            "count": n_frames,
            "from": 0.0,
            "to": round(n_frames / float(max(1, fps)), 4),
        }

    rel_mask: str | None = None
    if mask_path:
        rel_mask = os.path.relpath(mask_path, ROOT).replace("\\", "/") if os.path.exists(mask_path) else mask_path

    sidecar = {
        "schema": 1,
        "generator": "uifx",
        "kind": result["kind"],
        "variant": result["variant"],
        "target": target,
        "frames": n_frames,
        "fps": fps,
        "loop": loop,
        "frame_size": list(result["frame_size"]),
        "frame_template": frame_template,
        "frame_files": frame_files,
        "fill": result["fill"],
        "color": result["color"],
        "color2": result["color2"],
        "seed": result["seed"],
        "mask": rel_mask,
        "sheet": sheet_file,
        "grid": result.get("grid"),
        "reel_macro": reel_macro,
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    sidecar_path = os.path.join(out_dir, f"{piece}.uifx.json")
    with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sidecar, fh, indent=1)

    return {
        "frame_paths": frame_paths,
        "frame_template": frame_template,
        "sheet_path": sheet_path,
        "grid": result.get("grid"),
        "sidecar_path": sidecar_path,
        "sidecar": sidecar,
    }


# --------------------------------------------------------------------------- CLI
def _emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Procedural Animated UI VFX & Shader Flipbook Forge (Parallax UI v10)")
    ap.add_argument("target", help="<identity>/<piece>")
    ap.add_argument("--kind", required=True, choices=KINDS, help="animated VFX generator class")
    ap.add_argument("--variant", default=None, help="variant for the chosen --kind")
    ap.add_argument("--frames", type=int, default=24, help="number of frames to generate (default 24)")
    ap.add_argument("--fps", type=int, default=20, help="playback framerate metadata (default 20)")
    ap.add_argument("--size", default="256x256", help="frame dimensions WxH (default 256x256)")
    ap.add_argument("--color", default=None, help="primary #rrggbb color")
    ap.add_argument("--color2", default=None, help="secondary #rrggbb color")
    ap.add_argument("--mask", default=None, help="optional PNG alpha/luminance clipping mask")
    ap.add_argument("--fill", type=float, default=0.72, help="fluid fill level 0..1 (default 0.72)")
    ap.add_argument("--loop", action="store_true", help="enforce seamless periodic loop wrapping")
    ap.add_argument("--sheet", action="store_true", help="pack Roblox-cap-compliant spritesheet (<piece>_sheet.png)")
    ap.add_argument("--sheet-max", type=int, default=1024, help="max spritesheet side in px (default 1024)")
    ap.add_argument("--seed", type=int, default=7, help="deterministic RNG seed (default 7)")
    ap.add_argument("--art", default="assets/ui/art", help="root art output directory")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    if "/" not in a.target:
        return _emit(
            "fail",
            "uifx: name the piece as <identity>/<piece>",
            "python kit/ui/uifx.py demo/tube_fluid --kind fluid --variant liquid --loop --sheet",
        )
    if a.mask and not os.path.isfile(a.mask):
        return _emit(
            "fail",
            f"uifx: mask file not found: {a.mask}",
            "provide a valid PNG path to --mask",
        )

    try:
        result = render_uifx(
            a.kind,
            variant=a.variant,
            frames=a.frames,
            fps=a.fps,
            size=a.size,
            color=a.color,
            color2=a.color2,
            mask=a.mask,
            fill=a.fill,
            loop=a.loop,
            sheet=a.sheet,
            sheet_max=a.sheet_max,
            seed=a.seed,
        )
        saved = save_uifx(a.target, result, art_root=a.art, mask_path=a.mask)
    except Exception as exc:  # noqa: BLE001
        return _emit("fail", f"uifx failed: {exc}", "verify --kind, --variant, --size, --color, and --mask options")

    fw, fh = result["frame_size"]
    grid = saved["grid"]
    grid_desc = (
        f", sheet {grid['cols']}x{grid['rows']} ({grid['sheet_w']}x{grid['sheet_h']}, cell {grid['cell_w']}x{grid['cell_h']})"
        if grid
        else ""
    )
    next_act = (
        f"inspect {saved['sheet_path']} or drive via reel macro {saved['frame_template']}"
        if saved["sheet_path"]
        else f"drive via reel macro {saved['frame_template']} (add --sheet for Ui.flipbook)"
    )
    return _emit(
        "pass",
        f"uifx: {a.target} -> {len(saved['frame_paths'])} {result['kind']}/{result['variant']} frames ({fw}x{fh}, {a.fps}fps{' loop' if a.loop else ''}){grid_desc}",
        next_act,
        kind=result["kind"],
        variant=result["variant"],
        fps=result["fps"],
        loop=result["loop"],
        sheet=saved["sheet_path"],
        grid=grid,
        frames=saved["frame_paths"],
        frame_template=saved["frame_template"],
        sidecar=saved["sidecar_path"],
    )


if __name__ == "__main__":
    raise SystemExit(main())
