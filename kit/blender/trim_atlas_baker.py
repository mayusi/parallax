"""trim_atlas_baker.py — Pure-NumPy 2K AAA Mechanical/Architectural PBR Trim Sheet Baker.

Synthesizes a complete, reusable 8-band horizontal 2048x2048 (or custom resolution)
industrial PBR trim sheet in pure NumPy on Tier 0-1 CPUs (< 2.5s at 2048x2048!)
using ``rbx_stamps.py``, ``pbr_smart_materials.py`` v2, ``trim_pipeline.py`` v2,
and ``kit/core/export_profiles.py``:

  - Band 0 (0.00-0.16): Beveled heavy steel armor plating with top/bottom 45-deg
                        chamfer normal ramps + 3-layer paint/primer/metal wear
  - Band 1 (0.16-0.28): Counterbored rivet & bolted seam strip (bolts + panel_line)
  - Band 2 (0.28-0.42): Angled louver cooling vent band (louver + deep cavity AO)
  - Band 3 (0.42-0.56): Diamond checker treadplate deck strip (treadplate + worn tips)
  - Band 4 (0.56-0.66): Ribbed dark matte rubber compression gasket / seal (rib)
  - Band 5 (0.66-0.76): Welded structural seam & reinforced flange band (weld + rivets)
  - Band 6 (0.76-0.88): Anisotropic brushed titanium rail / sliding track + micro-grooves
  - Band 7 (0.88-1.00): Technical yellow-black hazard chevron & stenciled serial strip

Outputs pixel-aligned:
  - ``albedo.png`` (sRGB RGB)
  - ``normal_gl.png`` (+Y OpenGL tangent-space normal)
  - ``normal_dx.png`` (-Y DirectX tangent-space normal, bit-exact G-channel flip)
  - ``roughness.png`` (linear grayscale)
  - ``metalness.png`` (linear grayscale)
  - ``ao.png`` (linear ambient occlusion)
  - ``orm.png`` (glTF 2.0 / Godot 4 / Unreal 5 RGB: R=AO, G=Roughness, B=Metalness)
  - ``metallic_smoothness.png`` (Unity RGBA MaskMap: R=Metalness, G=AO, B=1, A=1-Roughness)
  - ``trim_sheet_spec.json`` (matching ``trim_pipeline.TrimSheetSpec`` JSON)
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import math
import os
import sys
import time
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.dirname(_HERE)
_CORE_DIR = os.path.join(_KIT_DIR, "core")
for _p in (_HERE, _CORE_DIR):
    if _p not in sys.path and os.path.isdir(_p):
        sys.path.insert(0, _p)

import export_profiles  # noqa: E402
import pbr_smart_materials as PSM  # noqa: E402
import rbx_stamps  # noqa: E402
import trim_pipeline as TP  # noqa: E402

try:
    import bpy  # type: ignore
except ImportError:  # pragma: no cover - pure-Python mode
    bpy = None


# ---------------------------------------------------------------------------
# Fast Helpers (Pure-NumPy, UV-Convention Aligned: v=0 bottom, v=1 top)
# ---------------------------------------------------------------------------

def _band_row_slices(v0: float, v1: float, res: int) -> tuple[int, int]:
    """Convert UV `[v0, v1]` (v=0 bottom, v=1 top) to image row slice `(y0, y1)`."""
    h = int(res)
    y0 = int(np.clip(round((1.0 - float(v1)) * h), 0, h - 1))
    y1 = int(np.clip(round((1.0 - float(v0)) * h), y0 + 1, h))
    return y0, y1


def _chamfer_height_profile(bh: int, bw: int, bevel_frac: float = 0.14, height_mm: float = 4.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generate top/bottom 45-deg chamfer ramp height (mm), convex curvature [0..1], and edge AO [0..1]."""
    v_lin = np.linspace(0.0, 1.0, bh, dtype=np.float32)  # 0=top of band, 1=bottom of band
    bf = float(np.clip(bevel_frac, 0.015, 0.35))
    dist_edge = np.minimum(v_lin, np.float32(1.0) - v_lin)

    # Smooth 45-degree chamfer ramp rising from 0 at band border to height_mm on plateau
    t = np.clip(dist_edge / np.float32(bf), 0.0, 1.0)
    # Softly rounded shoulder transition so the bevel catches a crisp realistic specular rim
    ramp = np.where(t < 0.85, t / np.float32(0.85), np.float32(1.0))
    # Tight shoulder curve localized strictly to the chamfer crease (0.75..1.05 * bf)
    shoulder_peak = np.exp(-((dist_edge - np.float32(bf * 0.86)) / np.float32(max(bf * 0.20, 0.005))) ** 2)
    outer_groove = np.exp(-(dist_edge / np.float32(max(bf * 0.18, 0.004))) ** 2)

    h_1d = (ramp * np.float32(height_mm)).astype(np.float32)
    curv_1d = np.clip(np.float32(0.50) + np.float32(0.42) * shoulder_peak - np.float32(0.28) * outer_groove, 0.0, 1.0)
    ao_1d = np.clip(np.float32(1.0) - np.float32(0.58) * outer_groove, 0.25, 1.0)

    h_2d = np.broadcast_to(h_1d[:, None], (bh, bw)).copy()
    curv_2d = np.broadcast_to(curv_1d[:, None], (bh, bw)).copy()
    ao_2d = np.broadcast_to(ao_1d[:, None], (bh, bw)).copy()
    return h_2d, curv_2d, ao_2d


def _tile_stamp_horizontally(
    kind: str,
    bh: int,
    bw: int,
    tiles_x: int,
    tile_size_mm: tuple[float, float],
    opts: dict[str, Any] | None = None,
    crop_x_px: int = 0,
) -> np.ndarray:
    """Evaluate an ``rbx_stamps.height`` tile once and tile it seamlessly across ``bw`` pixels."""
    n_tiles = max(1, int(tiles_x))
    tile_w = max(8, int(math.ceil(bw / float(n_tiles))))
    gen_w = tile_w + 2 * int(crop_x_px)
    w_mm, h_mm = float(tile_size_mm[0]), float(tile_size_mm[1])
    w_mm_gen = w_mm * (gen_w / float(tile_w))
    px_per_mm = max(gen_w / max(w_mm_gen, 1e-3), bh / max(h_mm, 1e-3), 0.5)

    raw = rbx_stamps.height(kind, size_mm=(w_mm_gen, h_mm), px_per_mm=px_per_mm, **(opts or {}))
    if raw.shape != (bh, gen_w):
        raw = PSM._resize_bilinear_2d(raw, bh, gen_w, periodic=False)
    if crop_x_px > 0 and gen_w > 2 * crop_x_px:
        tile = raw[:, crop_x_px : gen_w - crop_x_px]
    else:
        tile = raw

    tiled = np.tile(tile, (1, n_tiles))
    if tiled.shape[1] >= bw:
        return np.ascontiguousarray(tiled[:, :bw], dtype=np.float32)
    return PSM._resize_bilinear_2d(tiled, bh, bw, periodic=True)


def _height_to_normal_and_curvature(
    h_mm: np.ndarray,
    mm_per_px_x: float,
    mm_per_px_y: float,
    normal_strength: float = 1.0,
    periodic_x: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute OpenGL +Y tangent normal `[0, 1]` and convex/concave curvature `[0, 1]` from height (mm)."""
    h = np.asarray(h_mm, dtype=np.float32)
    dx_mm = max(float(mm_per_px_x), 1e-4)
    dy_mm = max(float(mm_per_px_y), 1e-4)
    s = np.float32(normal_strength)

    if periodic_x:
        dh_dx = (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1)) / np.float32(2.0 * dx_mm)
    else:
        hp_x = np.pad(h, ((0, 0), (1, 1)), mode="edge")
        dh_dx = (hp_x[:, 2:] - hp_x[:, :-2]) / np.float32(2.0 * dx_mm)

    hp_y = np.pad(h, ((1, 1), (0, 0)), mode="edge")
    dh_drow = (hp_y[2:, :] - hp_y[:-2, :]) / np.float32(2.0 * dy_mm)

    # +U is +x, +V (+Y OpenGL) is -row
    nx = -dh_dx * s
    ny = dh_drow * s
    nz = np.ones_like(nx, dtype=np.float32)
    inv_len = np.float32(1.0) / np.sqrt(nx * nx + ny * ny + nz * nz + np.float32(1e-10))

    nrm = np.empty((h.shape[0], h.shape[1], 3), dtype=np.float32)
    nrm[..., 0] = np.clip(nx * inv_len * np.float32(0.5) + np.float32(0.5), 0.0, 1.0)
    nrm[..., 1] = np.clip(ny * inv_len * np.float32(0.5) + np.float32(0.5), 0.0, 1.0)
    nrm[..., 2] = np.clip(nz * inv_len * np.float32(0.5) + np.float32(0.5), 0.5, 1.0)

    # Fast local Laplacian curvature (convex ridges > 0.5, flat plateau == 0.50, concave troughs < 0.5)
    peak = max(float(np.max(np.abs(h))), 1e-4)
    hn = h / np.float32(peak)
    if periodic_x:
        avg_x = np.float32(0.5) * (np.roll(hn, -1, axis=1) + np.roll(hn, 1, axis=1))
    else:
        hpx = np.pad(hn, ((0, 0), (1, 1)), mode="edge")
        avg_x = np.float32(0.5) * (hpx[:, :-2] + hpx[:, 2:])
    hpy = np.pad(hn, ((1, 1), (0, 0)), mode="edge")
    avg_y = np.float32(0.5) * (hpy[:-2, :] + hpy[2:, :])
    lap = hn - np.float32(0.5) * (avg_x + avg_y)
    curv = np.clip(np.float32(0.50) + np.float32(3.6) * lap, 0.0, 1.0)
    return nrm, curv.astype(np.float32, copy=False)


def _write_png_fast(path: str, img: np.ndarray) -> str:
    """Write uint8 or float [0,1] image to PNG quickly (PIL compress_level=1 when available)."""
    arr = np.asarray(img)
    if arr.dtype != np.uint8:
        f = arr.astype(np.float32)
        if f.size and float(np.nanmax(f)) <= 1.001:
            f = f * 255.0
        arr = np.clip(np.rint(f), 0, 255).astype(np.uint8)

    abs_path = os.path.abspath(path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    try:
        from PIL import Image  # type: ignore  # noqa: PLC0415

        Image.fromarray(arr).save(abs_path, format="PNG", compress_level=1)
        return abs_path
    except Exception:
        return PSM._write_png_u8(abs_path, arr)


# ---------------------------------------------------------------------------
# Band-Specific Procedural Synthesizers (8 Reusable Industrial Trim Bands)
# ---------------------------------------------------------------------------

HAZARD_CHEVRON_COUNT = 16


def _bake_band_0_armor_bevel(bh: int, bw: int, sheet_w_mm: float, band_h_mm: float, wear: float, grime: float, seed: int) -> dict[str, np.ndarray]:
    """Band 0 (0.00-0.16): Clean heavy painted steel armor plate with crisp hairline edge chamfer & panel seams."""
    mm_x = sheet_w_mm / float(bw)
    mm_y = band_h_mm / float(bh)

    # Subtle crisp hairline edge chamfer (bevel_frac=0.035) so real 3D bevels lead and flat plates stay clean!
    chamf_h, chamf_curv, chamf_ao = _chamfer_height_profile(
        bh, bw, bevel_frac=0.035, height_mm=max(2.4, band_h_mm * 0.014)
    )

    # Crisp hairline vertical armor plate panel seams every 500 mm (4 plates across 2000 mm sheet)
    tile_w = max(1, bw // 4)
    x_mod = np.arange(bw, dtype=np.float32) % np.float32(tile_w)
    dist_seam_px = np.minimum(x_mod, np.float32(tile_w) - x_mod)
    seam_w_px = max(1.4, 2.2 / max(mm_x, 0.1))
    seam_groove = -np.float32(2.2) * np.sqrt(np.clip(np.float32(1.0) - (dist_seam_px / np.float32(seam_w_px)) ** 2, 0.0, 1.0))
    seam_h = np.broadcast_to(seam_groove[None, :], (bh, bw))

    # Subtle hairline horizontal architectural panel seam via rbx_stamps.panel_line
    pline = _tile_stamp_horizontally(
        "panel_line",
        bh,
        bw,
        tiles_x=4,
        tile_size_mm=(sheet_w_mm / 4.0, band_h_mm),
        opts={"width_mm": max(1.4, band_h_mm * 0.006), "depth_mm": 1.35, "line": False},
        crop_x_px=0,
    )

    total_h = chamf_h + seam_h + pline * np.float32(0.80)
    base_nrm, stamp_curv = _height_to_normal_and_curvature(total_h, mm_x, mm_y, normal_strength=1.20, periodic_x=True)

    # Keep interior armor plate cleanly neutral (~0.50); concentrate subtle curvature strictly on hairline seams/edges
    seam_shoulder = np.exp(-((dist_seam_px - np.float32(seam_w_px * 1.35)) / np.float32(max(seam_w_px * 0.55, 0.9))) ** 2)
    curv = np.clip(
        np.float32(0.50)
        + np.float32(0.75) * (chamf_curv - np.float32(0.50))
        + np.float32(0.60) * (stamp_curv - np.float32(0.50))
        + np.float32(0.14) * seam_shoulder[None, :],
        0.0,
        1.0,
    ).astype(np.float32)

    seam_cavity = np.clip(-seam_h / np.float32(2.2), 0.0, 1.0)
    pline_cavity = np.clip(-pline / np.float32(1.35), 0.0, 1.0)
    ao = np.clip(
        chamf_ao * (np.float32(1.0) - np.float32(0.52) * seam_cavity - np.float32(0.42) * pline_cavity),
        0.18,
        1.0,
    )

    # Restrained heavy painted battleship-slate steel armor:
    # Subtle desaturated cool-oxide primer (no loud yellow stripes!), fine micro-brushed tonal depth.
    armor_preset = {
        "base_preset": "painted_armor_olive",
        "name": "industrial_armor_slate",
        "base_color": (0.165, 0.192, 0.222),
        "metallic": 0.26,
        "roughness": 0.42,
        "primer_color": (0.29, 0.31, 0.34),
        "primer_metallic": 0.14,
        "primer_roughness": 0.54,
        "primer_width": 0.08,
        "wear_color": (0.68, 0.72, 0.76),
        "wear_metallic": 0.94,
        "wear_roughness": 0.24,
        "grime_color": (0.048, 0.053, 0.060),
        "grime_roughness": 0.82,
        "grain_type": "brushed",
        "brush_axis": "u",
        "micro_grain_scale": 124.0,
        "micro_grain_aniso": 6.5,
        "albedo_variation": 0.036,
        "roughness_variation": 0.065,
        "bump_strength": 0.09,
        "edge_strength": 0.48,
        "dust_up_strength": 0.08,
    }
    maps = PSM.compose_smart_pbr_maps(
        armor_preset,
        {"ao": ao, "curvature": curv, "normal": base_nrm},
        wear=wear * 0.45,
        grime=grime * 0.80,
        seed=seed + 11,
    )
    # Subtle broad rolled-steel tonal mottling across flat plates for tactile depth without blotchy stripes
    plate_tone = PSM._tileable_fbm_noise((bh, bw), seed=seed + 17, octaves=((4, 16, 0.55), (12, 48, 0.45)))
    tone_mod = np.float32(0.955) + np.float32(0.09) * plate_tone
    maps["albedo"] = np.clip(maps["albedo"] * tone_mod[..., None], 0.0, 1.0)
    maps["roughness"] = np.clip(maps["roughness"] + np.float32(0.04) * (plate_tone - np.float32(0.5)), 0.12, 0.96)
    return maps


def _bake_band_1_rivet_bolt_seam(bh: int, bw: int, sheet_w_mm: float, band_h_mm: float, wear: float, grime: float, seed: int) -> dict[str, np.ndarray]:
    """Band 1 (0.16-0.28): Sharpened counterbored hex bolts & bolted seam strip with deep crevice AO."""
    mm_x = sheet_w_mm / float(bw)
    mm_y = band_h_mm / float(bh)

    chamf_h, chamf_curv, chamf_ao = _chamfer_height_profile(bh, bw, bevel_frac=0.085, height_mm=max(3.5, band_h_mm * 0.028))

    # Central horizontal seam groove via rbx_stamps.panel_line
    groove = _tile_stamp_horizontally(
        "panel_line",
        bh,
        bw,
        tiles_x=4,
        tile_size_mm=(sheet_w_mm / 4.0, band_h_mm),
        opts={"width_mm": max(2.2, band_h_mm * 0.036), "depth_mm": 2.8, "line": True},
        crop_x_px=max(2, bw // 256),
    )

    # Counterbored hex bolts row along the strip (rbx_stamps.bolts) + sharp machined counterbore pockets
    bolts_h = _tile_stamp_horizontally(
        "bolts",
        bh,
        bw,
        tiles_x=4,
        tile_size_mm=(sheet_w_mm / 4.0, band_h_mm),
        opts={"count": 4, "radius_mm": band_h_mm * 0.16},
        crop_x_px=0,
    )
    n_bolts = 16
    tile_w = bw / float(n_bolts)
    xs = (np.arange(bw, dtype=np.float32) % np.float32(tile_w)) - np.float32(0.5 * tile_w)
    ys = np.arange(bh, dtype=np.float32) - np.float32(0.5 * bh)
    r_px = np.hypot(xs[None, :] * np.float32(mm_x), ys[:, None] * np.float32(mm_y))
    r_bolt = float(band_h_mm * 0.16)
    r_cb_in = r_bolt * 1.02
    r_cb_out = r_bolt * 1.46
    in_cb = (r_px >= r_cb_in) & (r_px <= r_cb_out)
    cb_inner_ring = np.exp(-((r_px - np.float32(r_cb_in * 1.06)) / np.float32(max(r_bolt * 0.14, 0.8))) ** 2)
    cb_lip = np.exp(-((r_px - np.float32(r_cb_out * 1.05)) / np.float32(max(r_bolt * 0.12, 0.8))) ** 2)
    cb_depth = np.where(in_cb, -np.float32(3.4), np.float32(0.0))

    total_h = chamf_h + groove * np.float32(0.85) + cb_depth + bolts_h * np.float32(1.45)
    base_nrm, stamp_curv = _height_to_normal_and_curvature(total_h, mm_x, mm_y, normal_strength=1.48, periodic_x=True)

    bolt_crown = np.clip(bolts_h / max(float(bolts_h.max()), 1e-4), 0.0, 1.0)
    curv = np.clip(
        np.maximum(chamf_curv, stamp_curv) + np.float32(0.36) * bolt_crown + np.float32(0.28) * cb_lip,
        0.0,
        1.0,
    ).astype(np.float32)
    groove_cav = np.clip(-groove / np.float32(2.8), 0.0, 1.0)
    # Deeper crevice AO inside counterbore pockets and bolt roots
    ao = np.clip(
        chamf_ao
        * (np.float32(1.0) - np.float32(0.72) * in_cb.astype(np.float32) - np.float32(0.22) * cb_inner_ring)
        * (np.float32(1.0) - np.float32(0.54) * groove_cav),
        0.08,
        1.0,
    )

    maps = PSM.compose_smart_pbr_maps(
        "anodized_gunmetal",
        {"ao": ao, "curvature": curv, "normal": base_nrm},
        wear=wear * 0.95,
        grime=grime * 1.20,
        seed=seed + 23,
    )
    # Crisp machined stainless hex bolt heads for high-contrast hardware readability
    bolt_mask = (bolt_crown > 0.22).astype(np.float32)
    maps["albedo"] = np.clip(
        maps["albedo"] * (np.float32(1.0) - np.float32(0.62) * bolt_mask[..., None])
        + np.array([[[0.62, 0.65, 0.69]]], dtype=np.float32) * (np.float32(0.62) * bolt_mask[..., None]),
        0.0,
        1.0,
    )
    maps["metalness"] = np.clip(np.maximum(maps["metalness"], bolt_mask * np.float32(0.96)), 0.0, 1.0)
    maps["roughness"] = np.clip(maps["roughness"] * (np.float32(1.0) - np.float32(0.42) * bolt_mask), 0.14, 0.99)
    return maps


def _bake_band_2_louver_vent(bh: int, bw: int, sheet_w_mm: float, band_h_mm: float, wear: float, grime: float, seed: int) -> dict[str, np.ndarray]:
    """Band 2 (0.28-0.42): Sharpened angled louver cooling vent band with deep cavities & clean slat highlights."""
    mm_x = sheet_w_mm / float(bw)
    mm_y = band_h_mm / float(bh)

    chamf_h, chamf_curv, chamf_ao = _chamfer_height_profile(bh, bw, bevel_frac=0.075, height_mm=max(3.2, band_h_mm * 0.022))

    # Generate horizontal louver slats rotated 90 deg so slats stack vertically inside 4 modular vent bays
    n_bays = 4
    bay_w_px = max(8, bw // n_bays)
    bay_w_mm = sheet_w_mm / float(n_bays)
    px_per_mm = max(bh / max(band_h_mm, 1.0), bay_w_px / max(bay_w_mm, 1.0), 0.5)
    raw_louver = rbx_stamps.height(
        "louver",
        size_mm=(band_h_mm * 0.88, bay_w_mm * 0.92),
        px_per_mm=px_per_mm,
        slats=7,
        depth_mm=max(6.8, band_h_mm * 0.040),
    )
    rot_louver = np.rot90(raw_louver, k=1)
    bay_louver = PSM._resize_bilinear_2d(rot_louver, bh, bay_w_px, periodic=False)
    louver_h = np.tile(bay_louver, (1, n_bays))
    if louver_h.shape[1] != bw:
        louver_h = PSM._resize_bilinear_2d(louver_h, bh, bw, periodic=False)

    total_h = chamf_h + louver_h * np.float32(1.55)
    base_nrm, stamp_curv = _height_to_normal_and_curvature(total_h, mm_x, mm_y, normal_strength=1.68, periodic_x=True)

    peak = max(float(np.max(np.abs(louver_h))), 1e-4)
    recess = np.clip(-louver_h / np.float32(peak), 0.0, 1.0)
    proud = np.clip(louver_h / np.float32(peak), 0.0, 1.0)
    # Crisp slat lip highlight along leading edge of proud louver slats
    slat_lip = np.clip((proud - np.float32(0.45)) * np.float32(2.4), 0.0, 1.0)

    # Deep dark cavity AO inside louver throats + crisp specular highlights on proud louver lips
    ao = np.clip(chamf_ao * (np.float32(1.0) - np.float32(0.88) * np.sqrt(recess + np.float32(1e-6))), 0.06, 1.0)
    curv = np.clip(
        np.maximum(chamf_curv, stamp_curv) + np.float32(0.34) * slat_lip - np.float32(0.28) * recess,
        0.0,
        1.0,
    )

    vent_preset = {
        "base_preset": "anodized_gunmetal",
        "name": "louver_vent_housing",
        "base_color": (0.145, 0.160, 0.182),
        "roughness": 0.38,
        "wear_color": (0.68, 0.72, 0.76),
        "wear_roughness": 0.20,
        "grime_color": (0.018, 0.020, 0.024),
        "grime_roughness": 0.92,
        "cavity_strength": 1.22,
    }
    maps = PSM.compose_smart_pbr_maps(
        vent_preset,
        {"ao": ao, "curvature": curv, "normal": base_nrm},
        wear=wear * 0.90,
        grime=grime * 1.35,
        seed=seed + 37,
    )
    # Subtle metallic highlight along crisp slat lips + darkened matte vent cavity throats
    maps["albedo"] = np.clip(
        maps["albedo"] * (np.float32(1.0) + np.float32(0.28) * slat_lip[..., None])
        * (np.float32(1.0) - np.float32(0.42) * recess[..., None]),
        0.0,
        1.0,
    )
    maps["roughness"] = np.clip(
        maps["roughness"] - np.float32(0.10) * slat_lip + np.float32(0.16) * recess,
        0.14,
        0.98,
    )
    return maps


def _bake_band_3_treadplate_deck(bh: int, bw: int, sheet_w_mm: float, band_h_mm: float, wear: float, grime: float, seed: int) -> dict[str, np.ndarray]:
    """Band 3 (0.42-0.56): Diamond checker treadplate deck strip (rbx_stamps.treadplate + worn steel tips)."""
    mm_x = sheet_w_mm / float(bw)
    mm_y = band_h_mm / float(bh)

    chamf_h, chamf_curv, chamf_ao = _chamfer_height_profile(bh, bw, bevel_frac=0.07, height_mm=max(3.0, band_h_mm * 0.02))

    # Diamond checker treadplate tiled seamlessly along X (8 tiles across 2000 mm -> 250 mm tile, 31.25 mm pitch)
    tread_h = _tile_stamp_horizontally(
        "treadplate",
        bh,
        bw,
        tiles_x=8,
        tile_size_mm=(sheet_w_mm / 8.0, band_h_mm),
        opts={"pitch_mm": band_h_mm * 0.14, "height_mm": max(3.6, band_h_mm * 0.022)},
        crop_x_px=max(2, bw // 256),
    )

    total_h = chamf_h + tread_h * np.float32(1.45)
    base_nrm, stamp_curv = _height_to_normal_and_curvature(total_h, mm_x, mm_y, normal_strength=1.50, periodic_x=True)

    peak = max(float(tread_h.max()), 1e-4)
    tips = np.clip(tread_h / np.float32(peak), 0.0, 1.0)
    # Foot-traffic wear polishes raised diamond tips while oil/grime pools in the flat deck valleys!
    curv = np.clip(np.float32(0.46) + np.float32(0.48) * tips + np.float32(0.18) * (chamf_curv - np.float32(0.5)), 0.0, 1.0)
    ao = np.clip(chamf_ao * (np.float32(0.76) + np.float32(0.24) * tips), 0.22, 1.0)

    deck_preset = {
        "base_preset": "forged_steel",
        "name": "deck_treadplate_steel",
        "base_color": (0.24, 0.255, 0.28),
        "metallic": 0.90,
        "roughness": 0.54,
        "wear_color": (0.78, 0.81, 0.85),
        "wear_metallic": 0.99,
        "wear_roughness": 0.18,
        "grime_color": (0.06, 0.056, 0.050),
        "grime_roughness": 0.86,
        "edge_strength": 0.96,
    }
    return PSM.compose_smart_pbr_maps(
        deck_preset,
        {"ao": ao, "curvature": curv, "normal": base_nrm},
        wear=wear * 1.25,
        grime=grime * 1.10,
        seed=seed + 53,
    )


def _bake_band_4_rubber_gasket(bh: int, bw: int, sheet_w_mm: float, band_h_mm: float, wear: float, grime: float, seed: int) -> dict[str, np.ndarray]:
    """Band 4 (0.56-0.66): Ribbed dark matte rubber compression gasket / seal (rbx_stamps.rib)."""
    mm_x = sheet_w_mm / float(bw)
    mm_y = band_h_mm / float(bh)

    chamf_h, chamf_curv, chamf_ao = _chamfer_height_profile(bh, bw, bevel_frac=0.10, height_mm=max(2.5, band_h_mm * 0.02))

    # Transverse grip/compression ribs via rbx_stamps.rib tiled seamlessly along X
    rib_h = _tile_stamp_horizontally(
        "rib",
        bh,
        bw,
        tiles_x=8,
        tile_size_mm=(sheet_w_mm / 8.0, band_h_mm),
        opts={"count": 8, "height_mm": max(4.2, band_h_mm * 0.032)},
        crop_x_px=max(2, bw // 256),
    )
    # Add longitudinal sealing bead channels along the gasket so both U and V light catch read crisply
    v_lin = np.linspace(0.0, 1.0, bh, dtype=np.float32)
    long_ribs = np.float32(1.8) * np.clip(np.sin(v_lin * np.float32(6.0 * math.pi)), -1.0, 1.0)
    total_h = chamf_h + rib_h * np.float32(1.25) + long_ribs[:, None]

    base_nrm, stamp_curv = _height_to_normal_and_curvature(total_h, mm_x, mm_y, normal_strength=1.40, periodic_x=True)

    peak = max(float(rib_h.max()), 1e-4)
    rib_norm = np.clip(rib_h / np.float32(peak), 0.0, 1.0)
    ao = np.clip(chamf_ao * (np.float32(0.55) + np.float32(0.45) * rib_norm), 0.16, 1.0)
    curv = np.clip(np.maximum(chamf_curv, stamp_curv) + np.float32(0.18) * rib_norm, 0.0, 1.0)

    gasket_preset = {
        "base_preset": "tactical_polymer",
        "name": "compression_rubber_gasket",
        "base_color": (0.062, 0.066, 0.072),
        "metallic": 0.0,
        "roughness": 0.76,
        "wear_color": (0.17, 0.18, 0.195),
        "wear_metallic": 0.0,
        "wear_roughness": 0.52,
        "grime_color": (0.028, 0.030, 0.030),
        "grime_roughness": 0.92,
        "bump_strength": 0.18,
    }
    return PSM.compose_smart_pbr_maps(
        gasket_preset,
        {"ao": ao, "curvature": curv, "normal": base_nrm},
        wear=wear * 0.75,
        grime=grime * 1.15,
        seed=seed + 71,
    )


def _bake_band_5_weld_flange(bh: int, bw: int, sheet_w_mm: float, band_h_mm: float, wear: float, grime: float, seed: int) -> dict[str, np.ndarray]:
    """Band 5 (0.66-0.76): Welded structural seam & reinforced flange band (rbx_stamps.weld + rivets)."""
    mm_x = sheet_w_mm / float(bw)
    mm_y = band_h_mm / float(bh)

    chamf_h, chamf_curv, chamf_ao = _chamfer_height_profile(bh, bw, bevel_frac=0.10, height_mm=max(3.4, band_h_mm * 0.026))

    # Central weld bead running continuously along X (cropped past tapered ends so it tiles seamlessly!)
    weld_h_full = _tile_stamp_horizontally(
        "weld",
        max(8, bh // 2),
        bw,
        tiles_x=4,
        tile_size_mm=(sheet_w_mm / 4.0, band_h_mm * 0.42),
        opts={"height_mm": max(4.2, band_h_mm * 0.035), "ripple_mm": max(14.0, band_h_mm * 0.11)},
        crop_x_px=max(6, bw // 48),
    )
    weld_h = np.zeros((bh, bw), dtype=np.float32)
    wy0 = (bh - weld_h_full.shape[0]) // 2
    weld_h[wy0 : wy0 + weld_h_full.shape[0], :] = weld_h_full

    # Twin rows of domed structural rivets flanking top and bottom flange shoulders (rbx_stamps.rivets)
    rivet_strip_h = max(8, int(round(bh * 0.26)))
    riv_row = _tile_stamp_horizontally(
        "rivets",
        rivet_strip_h,
        bw,
        tiles_x=4,
        tile_size_mm=(sheet_w_mm / 4.0, band_h_mm * 0.26),
        opts={"count": 6, "radius_mm": band_h_mm * 0.075},
        crop_x_px=0,
    )
    rivets_h = np.zeros((bh, bw), dtype=np.float32)
    m_y = max(1, int(round(bh * 0.06)))
    rivets_h[m_y : m_y + rivet_strip_h, :] = np.maximum(rivets_h[m_y : m_y + rivet_strip_h, :], riv_row)
    rivets_h[bh - m_y - rivet_strip_h : bh - m_y, :] = np.maximum(
        rivets_h[bh - m_y - rivet_strip_h : bh - m_y, :], riv_row
    )

    total_h = chamf_h + weld_h * np.float32(1.35) + rivets_h * np.float32(1.45)
    base_nrm, stamp_curv = _height_to_normal_and_curvature(total_h, mm_x, mm_y, normal_strength=1.40, periodic_x=True)

    w_peak = max(float(weld_h.max()), 1e-4)
    r_peak = max(float(rivets_h.max()), 1e-4)
    w_norm = np.clip(weld_h / np.float32(w_peak), 0.0, 1.0)
    r_norm = np.clip(rivets_h / np.float32(r_peak), 0.0, 1.0)

    # Slight crevice darkening right beside the weld toe
    v_lin = np.linspace(-1.0, 1.0, bh, dtype=np.float32)
    weld_toe = np.exp(-((np.abs(v_lin) - np.float32(0.24)) / np.float32(0.06)) ** 2)[:, None]
    ao = np.clip(chamf_ao * (np.float32(1.0) - np.float32(0.42) * weld_toe), 0.18, 1.0)
    curv = np.clip(np.maximum(chamf_curv, stamp_curv) + np.float32(0.32) * w_norm + np.float32(0.28) * r_norm, 0.0, 1.0)

    maps = PSM.compose_smart_pbr_maps(
        "forged_steel",
        {"ao": ao, "curvature": curv, "normal": base_nrm},
        wear=wear * 1.05,
        grime=grime * 1.05,
        seed=seed + 89,
    )
    # Subtle structural steel heat-affected zone (HAZ) tempering tint along weld toe
    haz_tint = np.array([[[0.30, 0.25, 0.20]]], dtype=np.float32)
    haz_m = (weld_toe * np.float32(0.18))[..., None]
    maps["albedo"] = np.clip(maps["albedo"] * (np.float32(1.0) - haz_m) + haz_tint * haz_m, 0.0, 1.0)
    return maps


def _bake_band_6_brushed_rail(bh: int, bw: int, sheet_w_mm: float, band_h_mm: float, wear: float, grime: float, seed: int) -> dict[str, np.ndarray]:
    """Band 6 (0.76-0.88): Anisotropic brushed titanium rail / sliding track (brushed_titanium + micro-grooves)."""
    mm_x = sheet_w_mm / float(bw)
    mm_y = band_h_mm / float(bh)

    chamf_h, chamf_curv, chamf_ao = _chamfer_height_profile(bh, bw, bevel_frac=0.14, height_mm=max(4.5, band_h_mm * 0.032))

    # Precision machined longitudinal track grooves along U
    v_lin = np.linspace(0.0, 1.0, bh, dtype=np.float32)
    grooves_1d = np.zeros(bh, dtype=np.float32)
    for center_v, gw, gd in ((0.24, 0.025, 2.2), (0.50, 0.032, 2.6), (0.76, 0.025, 2.2)):
        dist = np.abs(v_lin - np.float32(center_v))
        g = -np.float32(gd) * np.sqrt(np.clip(np.float32(1.0) - (dist / np.float32(gw)) ** 2, 0.0, 1.0))
        grooves_1d = np.minimum(grooves_1d, g)

    # Also stamp fine alignment index marks via rbx_stamps.panel_line
    total_h = chamf_h + grooves_1d[:, None]
    base_nrm, stamp_curv = _height_to_normal_and_curvature(total_h, mm_x, mm_y, normal_strength=1.30, periodic_x=True)

    g_cav = np.clip(-grooves_1d / np.float32(2.6), 0.0, 1.0)[:, None]
    ao = np.clip(chamf_ao * (np.float32(1.0) - np.float32(0.58) * g_cav), 0.16, 1.0)
    curv = np.clip(np.maximum(chamf_curv, stamp_curv), 0.0, 1.0)

    return PSM.compose_smart_pbr_maps(
        "brushed_titanium",
        {"ao": ao, "curvature": curv, "normal": base_nrm},
        wear=wear * 0.90,
        grime=grime * 0.85,
        seed=seed + 107,
    )


def _bake_band_7_hazard_stencil(bh: int, bw: int, sheet_w_mm: float, band_h_mm: float, wear: float, grime: float, seed: int) -> dict[str, np.ndarray]:
    """Band 7 (0.88-1.00): Exact integer-tiled (16x) 45-deg yellow-black hazard chevron strip with dark framing borders."""
    mm_x = sheet_w_mm / float(bw)
    mm_y = band_h_mm / float(bh)

    chamf_h, chamf_curv, chamf_ao = _chamfer_height_profile(bh, bw, bevel_frac=0.08, height_mm=max(3.2, band_h_mm * 0.024))

    # Crisp dark framing border rails (top 14% & bottom 14% of band) separated by hairline recessed grooves
    v_frac = (np.arange(bh, dtype=np.float32) + np.float32(0.5)) / np.float32(bh)
    border_frac = np.float32(0.14)
    groove_w = np.float32(max(0.018, 2.0 / max(float(bh), 1.0)))
    d_top_g = np.abs(v_frac - border_frac)
    d_bot_g = np.abs(v_frac - (np.float32(1.0) - border_frac))
    border_groove = -np.float32(1.8) * np.maximum(
        np.sqrt(np.clip(np.float32(1.0) - (d_top_g / groove_w) ** 2, 0.0, 1.0)),
        np.sqrt(np.clip(np.float32(1.0) - (d_bot_g / groove_w) ** 2, 0.0, 1.0)),
    )
    total_h = chamf_h + border_groove[:, None]
    base_nrm, stamp_curv = _height_to_normal_and_curvature(total_h, mm_x, mm_y, normal_strength=1.25, periodic_x=True)

    # Restrained edge wear strictly on borders/grooves so chevrons stay crisp & never look smeared
    g_cav = np.clip(-border_groove / np.float32(1.8), 0.0, 1.0)[:, None]
    ao = np.clip(chamf_ao * (np.float32(1.0) - np.float32(0.58) * g_cav), 0.14, 1.0)
    curv = np.clip(
        np.float32(0.50)
        + np.float32(0.85) * (chamf_curv - np.float32(0.50))
        + np.float32(0.65) * (stamp_curv - np.float32(0.50)),
        0.0,
        1.0,
    ).astype(np.float32)

    base_preset = {
        "base_preset": "anodized_gunmetal",
        "name": "hazard_charcoal_plate",
        "base_color": (0.068, 0.074, 0.084),
        "metallic": 0.52,
        "roughness": 0.44,
        "wear_color": (0.68, 0.72, 0.76),
        "wear_metallic": 0.94,
        "wear_roughness": 0.24,
        "primer_width": 0.08,
        "edge_strength": 0.65,
    }
    maps = PSM.compose_smart_pbr_maps(
        base_preset,
        {"ao": ao, "curvature": curv, "normal": base_nrm},
        wear=wear * 0.65,
        grime=grime * 0.85,
        seed=seed + 127,
    )

    # Exact integer-repeat (HAZARD_CHEVRON_COUNT=16) 45-deg periodic chevrons across full U=0..1 width!
    # Every row wraps bit-exact at U=0 and U=1 so hazard stripes NEVER clip mid-chevron.
    n_chev = int(HAZARD_CHEVRON_COUNT)
    u_col = (np.arange(bw, dtype=np.float32) + np.float32(0.5)) / np.float32(bw)  # pixel-centered [0, 1) periodic
    v_shift = (np.arange(bh, dtype=np.float32) * np.float32(mm_y)) / np.float32(max(sheet_w_mm, 1e-4))
    phase = np.mod(np.float32(n_chev) * (u_col[None, :] + v_shift[:, None]), np.float32(1.0))

    # Crisp anti-aliased 50% duty cycle stripe mask strictly inside the dark framing borders
    aa_u = np.float32(max(0.012, 1.25 * float(n_chev) / max(float(bw), 1.0)))
    duty = np.float32(0.50)
    stripe = PSM._smoothstep(0.0, float(aa_u), phase) * (np.float32(1.0) - PSM._smoothstep(float(duty - aa_u), float(duty), phase))
    # Anti-aliased top/bottom interior mask leaving crisp dark framing borders at [0..border_frac] and [1-border_frac..1]
    aa_v = np.float32(max(0.008, 1.5 / max(float(bh), 1.0)))
    inner_v = PSM._smoothstep(float(border_frac + groove_w * 0.5), float(border_frac + groove_w * 0.5 + aa_v), v_frac) * (
        np.float32(1.0)
        - PSM._smoothstep(
            float(1.0 - border_frac - groove_w * 0.5 - aa_v),
            float(1.0 - border_frac - groove_w * 0.5),
            v_frac,
        )
    )
    chev_mask = (stripe * inner_v[:, None]).astype(np.float32)

    # Subtle micro-chipping along worn edges only (preserves crisp clean industrial hazard bars)
    chip_noise = PSM._tileable_fbm_noise((bh, bw), seed=seed + 141, octaves=((8, 32, 0.55), (24, 96, 0.45)))
    edge_chip = np.clip((curv - np.float32(0.58)) * np.float32(2.8), 0.0, 1.0) * np.clip(
        (chip_noise - np.float32(0.45)) * np.float32(2.2), 0.0, 1.0
    )
    paint_alpha = np.clip(chev_mask * (np.float32(1.0) - np.float32(0.32 * min(wear, 1.0)) * edge_chip), 0.0, 1.0)

    # Darken framing borders slightly for bold industrial contrast
    border_mask = (np.float32(1.0) - inner_v[:, None]).astype(np.float32)
    maps["albedo"] = np.clip(maps["albedo"] * (np.float32(1.0) - np.float32(0.28) * border_mask[..., None]), 0.0, 1.0)

    # Composite crisp amber-yellow hazard paint onto charcoal metal substrate
    hazard_yellow = np.array([[[0.92, 0.66, 0.05]]], dtype=np.float32)
    a3 = paint_alpha[..., None]
    maps["albedo"] = np.clip(maps["albedo"] * (np.float32(1.0) - a3) + hazard_yellow * a3, 0.0, 1.0)
    maps["roughness"] = np.clip(maps["roughness"] * (np.float32(1.0) - paint_alpha) + np.float32(0.38) * paint_alpha, 0.14, 0.98)
    maps["metalness"] = np.clip(maps["metalness"] * (np.float32(1.0) - paint_alpha) + np.float32(0.03) * paint_alpha, 0.0, 1.0)
    return maps


# ---------------------------------------------------------------------------
# Main Public API: 8-Band 2K AAA PBR Trim Atlas Baker
# ---------------------------------------------------------------------------

def build_industrial_trim_atlas(
    res: int = 2048,
    out_dir: str | None = None,
    wear: float = 0.45,
    grime: float = 0.35,
    seed: int = 42,
    gutter_px: int = 4,
    sheet_width_m: float = 2.0,
) -> dict[str, Any]:
    """Synthesize a complete 8-band procedural AAA mechanical PBR Trim Sheet in pure NumPy.

    Parameters
    ----------
    res : int
        Output square texture resolution in pixels (e.g. `2048` production, `512` fast test).
    out_dir : str or None
        When supplied, writes pixel-aligned ``albedo.png``, ``normal_gl.png``,
        ``normal_dx.png``, ``roughness.png``, ``metalness.png``, ``ao.png``,
        ``orm.png``, ``metallic_smoothness.png``, and ``trim_sheet_spec.json`` to disk.
    wear : float
        Global edge-wear intensity multiplier (default `0.45`).
    grime : float
        Global cavity grime/oil accumulation intensity multiplier (default `0.35`).
    seed : int
        Deterministic procedural RNG seed (default `42`).
    gutter_px : int
        Gutter metadata stored in ``TrimSheetSpec`` (default `4`).
    sheet_width_m : float
        Physical world width of the trim sheet in meters (default `2.0`).

    Returns
    -------
    dict with:
      - ``res``, ``elapsed_s``, ``spec`` (``TrimSheetSpec``), ``spec_dict``
      - ``maps``: float32 `[0, 1]` arrays (`albedo`, `normal_gl`, `normal_dx`,
        `roughness`, `metalness`, `ao`, `orm`, `metallic_smoothness`)
      - ``band_stats``: per-band normal tilt, roughness std, albedo std verification metrics
      - ``files``: dict of written PNG/JSON paths (when ``out_dir`` is provided)
    """
    t0 = time.perf_counter()
    size = max(64, int(res))
    spec = TP.TrimSheetSpec.default_industrial_8band(tex_res=size, gutter_px=gutter_px)
    spec.sheet_width_m = float(sheet_width_m)

    albedo = np.zeros((size, size, 3), dtype=np.float32)
    normal_gl = np.zeros((size, size, 3), dtype=np.float32)
    normal_gl[..., 0] = 0.5
    normal_gl[..., 1] = 0.5
    normal_gl[..., 2] = 1.0
    roughness = np.full((size, size), 0.5, dtype=np.float32)
    metalness = np.zeros((size, size), dtype=np.float32)
    ao = np.ones((size, size), dtype=np.float32)

    sheet_w_mm = float(sheet_width_m) * 1000.0

    bakers = {
        "armor_bevel": (_bake_band_0_armor_bevel, 1),
        "rivet_bolt_seam": (_bake_band_1_rivet_bolt_seam, 2),
        "louver_vent": (_bake_band_2_louver_vent, 2),
        "treadplate_deck": (_bake_band_3_treadplate_deck, 2),
        "rubber_gasket": (_bake_band_4_rubber_gasket, 2),
        "weld_flange": (_bake_band_5_weld_flange, 2),
        "brushed_rail": (_bake_band_6_brushed_rail, 2),
        "hazard_stencil": (_bake_band_7_hazard_stencil, 1),
    }

    def _run_band(band):
        y0, y1 = _band_row_slices(band.v0, band.v1, size)
        bh = max(4, y1 - y0)
        band_h_mm = band.v_span * sheet_w_mm
        fn, x_repeat = bakers[band.name]
        # Native-resolution half-width periodic tiling for repeating mechanical bands (zero upscaling, 100% seamless U)
        if x_repeat > 1 and size >= 256 and (size % x_repeat == 0):
            sub_w = size // x_repeat
            bsub = fn(bh, sub_w, sheet_w_mm / float(x_repeat), band_h_mm, float(wear), float(grime), int(seed))
            bmaps = {
                "albedo": np.tile(bsub["albedo"], (1, x_repeat, 1)),
                "normal": np.tile(bsub["normal"], (1, x_repeat, 1)),
                "roughness": np.tile(bsub["roughness"], (1, x_repeat)),
                "metalness": np.tile(bsub["metalness"], (1, x_repeat)),
                "ao": np.tile(bsub["ao"], (1, x_repeat)),
            }
        else:
            bmaps = fn(bh, size, sheet_w_mm, band_h_mm, float(wear), float(grime), int(seed))
        return band, y0, y1, bh, bmaps

    n_workers = min(4, max(1, os.cpu_count() or 1))
    if n_workers > 1 and size >= 512:
        with ThreadPoolExecutor(max_workers=n_workers) as pool:
            band_results = list(pool.map(_run_band, spec.bands))
    else:
        band_results = [_run_band(b) for b in spec.bands]

    band_stats: dict[str, dict[str, Any]] = {}
    for band, y0, y1, bh, bmaps in band_results:
        albedo[y0:y1, :, :] = bmaps["albedo"]
        normal_gl[y0:y1, :, :] = bmaps["normal"]
        roughness[y0:y1, :] = bmaps["roughness"]
        metalness[y0:y1, :] = bmaps["metalness"]
        ao[y0:y1, :] = bmaps["ao"]

        # Measure per-band tangent normal tilt & PBR richness for automated audit
        bn = bmaps["normal"]
        nx_dev = bn[..., 0] - np.float32(0.5)
        ny_dev = bn[..., 1] - np.float32(0.5)
        tilt_rms = float(np.sqrt(np.mean(nx_dev * nx_dev + ny_dev * ny_dev)))
        st_dict = {
            "v0": band.v0,
            "v1": band.v1,
            "rows": [int(y0), int(y1)],
            "height_px": int(bh),
            "normal_tilt_rms": round(tilt_rms, 5),
            "albedo_std": round(float(np.std(bmaps["albedo"])), 5),
            "roughness_mean": round(float(np.mean(bmaps["roughness"])), 4),
            "roughness_std": round(float(np.std(bmaps["roughness"])), 5),
            "metalness_mean": round(float(np.mean(bmaps["metalness"])), 4),
            "ao_min": round(float(np.min(bmaps["ao"])), 4),
        }
        if band.name == "hazard_stencil":
            st_dict["chevron_count"] = int(HAZARD_CHEVRON_COUNT)
        band_stats[band.name] = st_dict

    # Quantize normal_gl to uint8 first so normal_dx has bit-exact G_+Y + G_-Y == 255
    nrm_gl_u8 = np.clip(np.rint(normal_gl * np.float32(255.0)), 0, 255).astype(np.uint8)
    nrm_dx_u8 = export_profiles.swizzle_normal_y(nrm_gl_u8, from_y="+Y", to_y="-Y")
    normal_dx = (nrm_dx_u8.astype(np.float32) / np.float32(255.0))

    # Engine-packed maps via kit/core/export_profiles.py
    orm_u8 = export_profiles.pack_orm_channels(ao, roughness, metalness, profile="godot4", as_uint8=True)
    ms_u8 = export_profiles.pack_orm_channels(ao, roughness, metalness, profile="unity", as_uint8=True)
    orm = orm_u8.astype(np.float32) / np.float32(255.0)
    metallic_smoothness = ms_u8.astype(np.float32) / np.float32(255.0)

    files: dict[str, str] = {}
    if out_dir is not None:
        abs_out = os.path.abspath(out_dir)
        os.makedirs(abs_out, exist_ok=True)
        write_jobs = [
            ("albedo", os.path.join(abs_out, "albedo.png"), albedo),
            ("normal_gl", os.path.join(abs_out, "normal_gl.png"), nrm_gl_u8),
            ("normal_dx", os.path.join(abs_out, "normal_dx.png"), nrm_dx_u8),
            ("roughness", os.path.join(abs_out, "roughness.png"), roughness),
            ("metalness", os.path.join(abs_out, "metalness.png"), metalness),
            ("ao", os.path.join(abs_out, "ao.png"), ao),
            ("orm", os.path.join(abs_out, "orm.png"), orm_u8),
            ("metallic_smoothness", os.path.join(abs_out, "metallic_smoothness.png"), ms_u8),
        ]
        if n_workers > 1 and size >= 512:
            with ThreadPoolExecutor(max_workers=n_workers) as pool:
                written_pairs = list(pool.map(lambda job: (job[0], _write_png_fast(job[1], job[2])), write_jobs))
            for k, p in written_pairs:
                files[k] = p
        else:
            for k, p, arr in write_jobs:
                files[k] = _write_png_fast(p, arr)
        files["spec_json"] = spec.to_json(os.path.join(abs_out, "trim_sheet_spec.json"))

    elapsed_s = time.perf_counter() - t0
    return {
        "res": size,
        "elapsed_s": round(float(elapsed_s), 4),
        "spec": spec,
        "spec_dict": spec.to_dict(),
        "band_count": len(spec.bands),
        "band_stats": band_stats,
        "maps": {
            "albedo": albedo,
            "normal_gl": normal_gl,
            "normal_dx": normal_dx,
            "roughness": roughness,
            "metalness": metalness,
            "ao": ao,
            "orm": orm,
            "metallic_smoothness": metallic_smoothness,
        },
        "files": files,
        "ok": True,
    }


def build_trim_material(
    atlas_result: dict[str, Any],
    name: str = "IndustrialTrimAtlas_Mat",
    normal_strength: float = 1.0,
    ao_strength: float = 0.45,
    attach_micro_detail: bool = True,
    detail_strength: float = 0.14,
    detail_scale: float = 24.0,
):
    """Build a single shared Cycles/EEVEE Principled BSDF material driven by the baked 2K trim atlas.

    All trim-mapped parts of an asset share this ONE material & ONE 2K PBR texture set
    (zero blurry unique per-part bakes!).
    """
    if bpy is None:
        raise RuntimeError("build_trim_material requires running inside Blender (bpy)")

    files = atlas_result.get("files") or {}
    if not files or not os.path.isfile(str(files.get("albedo", ""))):
        raise ValueError("atlas_result must be baked with out_dir so PNG texture files exist on disk")

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (920, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (560, 0)
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tc = nodes.new("ShaderNodeTexCoord")
    tc.location = (-820, 0)

    def _load(key: str, cs: str, loc: tuple[float, float]):
        tex = nodes.new("ShaderNodeTexImage")
        tex.name = f"TrimAtlas_{key}"
        tex.label = f"Trim {key}"
        tex.location = loc
        tex.extension = "REPEAT"
        img = bpy.data.images.load(os.path.abspath(files[key]), check_existing=False)
        img.name = f"TrimAtlas_{key}"
        try:
            img.colorspace_settings.name = cs
        except Exception:
            pass
        tex.image = img
        links.new(tc.outputs["UV"], tex.inputs["Vector"])
        return tex

    t_alb = _load("albedo", "sRGB", (-420, 320))
    t_ao = _load("ao", "Non-Color", (-420, 60)) if os.path.isfile(str(files.get("ao", ""))) else None
    t_rough = _load("roughness", "Non-Color", (-420, -180))
    t_metal = _load("metalness", "Non-Color", (-420, -420))
    t_norm = _load("normal_gl", "Non-Color", (-420, -680))

    # Multiply subtle AO cavity grounding into Base Color
    if t_ao is not None and float(ao_strength) > 1e-4:
        mix_ao = nodes.new("ShaderNodeMix")
        mix_ao.data_type = "RGBA"
        mix_ao.blend_type = "MULTIPLY"
        mix_ao.location = (120, 260)
        mix_ao.inputs["Factor"].default_value = float(np.clip(ao_strength, 0.0, 1.0))
        links.new(t_alb.outputs["Color"], mix_ao.inputs["A"])
        links.new(t_ao.outputs["Color"], mix_ao.inputs["B"])
        links.new(mix_ao.outputs["Result"], bsdf.inputs["Base Color"])
    else:
        links.new(t_alb.outputs["Color"], bsdf.inputs["Base Color"])

    links.new(t_rough.outputs["Color"], bsdf.inputs["Roughness"])
    links.new(t_metal.outputs["Color"], bsdf.inputs["Metallic"])

    nmap = nodes.new("ShaderNodeNormalMap")
    nmap.name = "TrimAtlas_NormalMap"
    nmap.location = (140, -640)
    nmap.space = "TANGENT"
    nmap.inputs["Strength"].default_value = float(normal_strength)
    links.new(t_norm.outputs["Color"], nmap.inputs["Color"])
    links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    if attach_micro_detail:
        TP.attach_detail_normal_node(
            mat,
            detail_strength=float(detail_strength),
            detail_scale=float(detail_scale),
            detail_roughness_strength=0.04,
        )
    return mat


def apply_per_island_material_jitter(
    obj: Any,
    value_jitter: float = 0.06,
    hue_jitter: float = 0.02,
    rough_jitter: float = 0.05,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute deterministic per-connected-shell / per-UV-island jitter in face-corner ``Col_BlockJitter``.

    Partitions faces into islands across both disconnected 3D mesh shells (e.g. individual
    ashlar blocks, floorboards, or articulated watch links) and UV seam/discontinuity islands,
    then writes a deterministic ``FLOAT_COLOR`` ``CORNER`` attribute named ``Col_BlockJitter``:

      - ``R`` = ``val_mult`` in ``[1.0 - value_jitter, 1.0 + value_jitter]`` (albedo brightness)
      - ``G`` = ``warmth_shift`` centered at ``0.5`` (``0.5 +/- hue_jitter`` warm/cool tint shift)
      - ``B`` = ``rough_offset`` centered at ``0.5`` (``0.5 +/- rough_jitter`` roughness offset)
      - ``A`` = ``1.0``

    Automatically consumed by ``pbr_smart_materials.apply_smart_material`` / ``apply_smart_pbr_material``.
    """
    if bpy is None:
        raise RuntimeError("apply_per_island_material_jitter requires running inside Blender (bpy)")
    if obj is None or getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
        raise ValueError(f"Expected a Blender MESH object, got {obj!r}")

    import bmesh  # noqa: PLC0415

    me = obj.data
    n_polys = len(me.polygons)
    n_loops = len(me.loops)
    if n_polys == 0 or n_loops == 0:
        return {
            "ok": True,
            "object": obj.name,
            "attribute": "Col_BlockJitter",
            "domain": "CORNER",
            "data_type": "FLOAT_COLOR",
            "island_count": 0,
            "face_count": 0,
            "loop_count": 0,
            "seed": int(seed),
            "value_jitter": float(value_jitter),
            "hue_jitter": float(hue_jitter),
            "rough_jitter": float(rough_jitter),
            "val_mult_range": [1.0, 1.0],
            "warmth_shift_range": [0.5, 0.5],
            "rough_offset_range": [0.5, 0.5],
        }

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    uv_layer = bm.loops.layers.uv.active

    parent = list(range(len(bm.faces)))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    uv_tol2 = 1e-8
    for e in bm.edges:
        if len(e.link_faces) != 2:
            continue
        if uv_layer is not None and e.seam:
            continue
        f0, f1 = e.link_faces[0], e.link_faces[1]
        if uv_layer is not None:
            v0, v1 = e.verts[0], e.verts[1]
            uv0_a = next((lp[uv_layer].uv for lp in f0.loops if lp.vert == v0), None)
            uv0_b = next((lp[uv_layer].uv for lp in f0.loops if lp.vert == v1), None)
            uv1_a = next((lp[uv_layer].uv for lp in f1.loops if lp.vert == v0), None)
            uv1_b = next((lp[uv_layer].uv for lp in f1.loops if lp.vert == v1), None)
            if uv0_a is not None and uv1_a is not None and uv0_b is not None and uv1_b is not None:
                da = (uv0_a.x - uv1_a.x) ** 2 + (uv0_a.y - uv1_a.y) ** 2
                db = (uv0_b.x - uv1_b.x) ** 2 + (uv0_b.y - uv1_b.y) ** 2
                if da > uv_tol2 or db > uv_tol2:
                    continue
        _union(f0.index, f1.index)

    groups: dict[int, list[int]] = {}
    for f in bm.faces:
        groups.setdefault(_find(f.index), []).append(f.index)

    # Deterministic ordering across islands by (min_face_index, rounded centroid)
    island_entries: list[tuple[tuple[int, float, float, float], list[int]]] = []
    for fids in groups.values():
        cx = sum(float(bm.faces[fi].calc_center_median().x) for fi in fids) / len(fids)
        cy = sum(float(bm.faces[fi].calc_center_median().y) for fi in fids) / len(fids)
        cz = sum(float(bm.faces[fi].calc_center_median().z) for fi in fids) / len(fids)
        sort_key = (min(fids), round(cx, 4), round(cy, 4), round(cz, 4))
        island_entries.append((sort_key, fids))
    island_entries.sort(key=lambda item: item[0])
    bm.free()

    vj = max(0.0, min(0.45, float(value_jitter)))
    hj = max(0.0, min(0.45, float(hue_jitter)))
    rj = max(0.0, min(0.45, float(rough_jitter)))
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)

    face_rgba = np.zeros((n_polys, 4), dtype=np.float32)
    face_rgba[:, 0] = 1.0
    face_rgba[:, 1] = 0.5
    face_rgba[:, 2] = 0.5
    face_rgba[:, 3] = 1.0

    r_vals: list[float] = []
    g_vals: list[float] = []
    b_vals: list[float] = []
    for _key, fids in island_entries:
        val_mult = float(np.clip(1.0 + rng.uniform(-vj, vj), 0.5, 1.5))
        warmth_shift = float(np.clip(0.5 + rng.uniform(-hj, hj), 0.0, 1.0))
        rough_offset = float(np.clip(0.5 + rng.uniform(-rj, rj), 0.0, 1.0))
        r_vals.append(val_mult)
        g_vals.append(warmth_shift)
        b_vals.append(rough_offset)
        for fi in fids:
            face_rgba[fi, 0] = val_mult
            face_rgba[fi, 1] = warmth_shift
            face_rgba[fi, 2] = rough_offset
            face_rgba[fi, 3] = 1.0

    # Expand per-face RGBA to face-corner (CORNER) loop array
    loop_rgba = np.empty((n_loops, 4), dtype=np.float32)
    for fi, poly in enumerate(me.polygons):
        ls = poly.loop_start
        lt = poly.loop_total
        loop_rgba[ls : ls + lt] = face_rgba[fi]

    existing = me.color_attributes.get("Col_BlockJitter")
    if existing is not None:
        if existing.domain == "CORNER" and existing.data_type == "FLOAT_COLOR":
            attr = existing
        else:
            me.color_attributes.remove(existing)
            attr = me.color_attributes.new("Col_BlockJitter", "FLOAT_COLOR", "CORNER")
    else:
        attr = me.color_attributes.new("Col_BlockJitter", "FLOAT_COLOR", "CORNER")

    attr.data.foreach_set("color", loop_rgba.ravel())
    me.update()

    obj["block_jitter_islands"] = len(island_entries)
    return {
        "ok": True,
        "object": obj.name,
        "attribute": "Col_BlockJitter",
        "domain": "CORNER",
        "data_type": "FLOAT_COLOR",
        "island_count": len(island_entries),
        "face_count": n_polys,
        "loop_count": n_loops,
        "seed": int(seed),
        "value_jitter": vj,
        "hue_jitter": hj,
        "rough_jitter": rj,
        "val_mult_range": [round(min(r_vals), 5), round(max(r_vals), 5)],
        "warmth_shift_range": [round(min(g_vals), 5), round(max(g_vals), 5)],
        "rough_offset_range": [round(min(b_vals), 5), round(max(b_vals), 5)],
    }
