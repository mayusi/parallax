"""bench_3d_suite.py — Unified 5-Asset 3D Benchmark Regression Suite (Phase 6.4).

Builds, optimizes, audits, and renders 5 permanent, 100% MIT-safe procedural
3D benchmark assets inside headless Blender 5.2 on Tier 0-1 CPU hardware:

  1. cad_machined_bracket   — multi-hole chamfered machined mounting bracket
  2. electronics_mini_pcb   — compact multi-part PCB (6 mounting holes, 24 micro-SMDs, heatsink fins)
  3. curved_armor_shell     — compound-curved helmet/pauldron dome with inset panel seams
  4. organic_symmetric_bust — symmetric sculpted creature bust (retopo + symmetry + cage bake)
  5. rigged_deform_limb     — 2-bone rigged limb with 3-loop joint ring + 120-deg bend test

Usage (either directly via system Python or inside headless Blender 5.2):
  blender -b --factory-startup -P kit/test/benchmarks/bench_3d_suite.py -- \\
      --json build/bench/metrics.json --render-dir build/bench

  python kit/test/benchmarks/bench_3d_suite.py \\
      --json build/bench/metrics.json --render-dir build/bench
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BLENDER_LIB = os.path.join(ROOT, "kit", "blender")
TOOLS_LIB = os.path.join(ROOT, "kit", "tools")
CORE_LIB = os.path.join(ROOT, "kit", "core")

for _p in (BLENDER_LIB, TOOLS_LIB, CORE_LIB):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SCHEMA_VERSION = "3.2"
DEFAULT_BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"

ASSET_NAMES = (
    "cad_machined_bracket",
    "electronics_mini_pcb",
    "curved_armor_shell",
    "organic_symmetric_bust",
    "rigged_deform_limb",
)

ASSET_LABELS = {
    "cad_machined_bracket": "1. CAD BRACKET",
    "electronics_mini_pcb": "2. MINI PCB",
    "curved_armor_shell": "3. ARMOR SHELL",
    "organic_symmetric_bust": "4. ORGANIC BUST",
    "rigged_deform_limb": "5. RIGGED LIMB",
}

REQUIRED_METRIC_KEYS = (
    "before_tris",
    "after_tris",
    "tri_reduction_pct",
    "ngons",
    "sliver_rate",
    "quad_ratio",
    "flat_waste",
    "max_pole_valence",
    "sharp_seam_sync",
    "topo_audit_pass",
    "elapsed_s",
)

TRACKED_MODULES = (
    "topo_audit",
    "retopo_hardsurface",
    "retopo_organic",
    "bake_cage",
    "unit_scale",
    "lod_chain",
    "topo_deform",
    "topo_holes",
    "topo_boolean",
    "cad_retopo",
    "rbx_subd_kit",
    "uv_autoseam",
    "atlas_consolidate",
    "collision_build",
    "game_fidelity",
)

BASELINE_THRESHOLDS = {
    "cad_machined_bracket": {
        "max_ngons": 0,
        "max_sliver_rate": 0.01,
        "min_quad_ratio": 0.70,
        "max_flat_waste": 0.25,
        "min_sharp_seam_sync": 0.99,
        "min_tri_reduction_pct": 10.0,
    },
    "electronics_mini_pcb": {
        "max_ngons": 0,
        "max_sliver_rate": 0.01,
        "min_quad_ratio": 0.70,
        "max_flat_waste": 0.25,
        "min_sharp_seam_sync": 0.99,
        "min_tri_reduction_pct": 10.0,
    },
    "curved_armor_shell": {
        "max_ngons": 0,
        "max_sliver_rate": 0.01,
        "min_quad_ratio": 0.75,
        "max_flat_waste": 0.15,
        "min_sharp_seam_sync": 0.99,
        "min_tri_reduction_pct": 5.0,
    },
    "organic_symmetric_bust": {
        "max_ngons": 0,
        "max_sliver_rate": 0.01,
        "min_quad_ratio": 0.85,
        "max_flat_waste": 0.10,
        "min_sharp_seam_sync": 0.99,
        "min_tri_reduction_pct": 50.0,
    },
    "rigged_deform_limb": {
        "max_ngons": 0,
        "max_sliver_rate": 0.005,
        "min_quad_ratio": 0.95,
        "max_flat_waste": 0.10,
        "min_sharp_seam_sync": 0.99,
        "min_tri_reduction_pct": 20.0,
    },
}


# ---------------------------------------------------------------------------
# Pure-Python CLI, Schema Validation, Regression Evaluation & Formatting
# ---------------------------------------------------------------------------

def parse_args(argv=None):
    """Parse CLI args cleanly (stripping Blender args prior to '--')."""
    if argv is None:
        raw = sys.argv[1:]
        if "--" in raw:
            raw = raw[raw.index("--") + 1 :]
    else:
        raw = list(argv)
        if "--" in raw:
            raw = raw[raw.index("--") + 1 :]

    ap = argparse.ArgumentParser(
        prog="bench_3d_suite.py",
        description="Unified 5-Asset 3D Benchmark Regression Suite for Parallax v3.2+",
    )
    ap.add_argument("--json", dest="json_path", default="", help="Write structured benchmark metrics JSON to this path")
    ap.add_argument("--render-dir", dest="render_dir", default="", help="Directory for renders and benchmark_5asset_sheet.png")
    ap.add_argument("--assets", default="all", help="Comma-separated subset of asset names or 'all'")
    ap.add_argument("--unit-scale", dest="unit_scale", default="studs", help="Unit scale ('studs', 'meters', 'cm', 'mm')")
    ap.add_argument("--tile-res", dest="tile_res", type=int, default=420, help="Per-tile render resolution in pixels")
    ap.add_argument("--parity", action="store_true", help="Run optional Cycles lit PBR parity check when available")
    ap.add_argument("--blender", default="", help="Explicit path to Blender 5.2 executable (when launched via Python)")
    ap.add_argument("--keep-tiles", action="store_true", help="Keep intermediate per-asset tile PNGs in render-dir")
    return ap.parse_args(raw)


def resolve_asset_list(spec: str) -> list[str]:
    """Expand 'all' or comma-separated asset list and validate names."""
    if not spec or spec.strip().lower() == "all":
        return list(ASSET_NAMES)
    out = []
    for tok in spec.split(","):
        name = tok.strip()
        if not name:
            continue
        if name not in ASSET_NAMES:
            raise ValueError(f"Unknown benchmark asset {name!r}; expected one of {ASSET_NAMES}")
        if name not in out:
            out.append(name)
    if not out:
        raise ValueError("No benchmark assets selected")
    return out


def validate_report_schema(report: dict, expected_assets=None) -> tuple[bool, list[str]]:
    """Validate structured benchmark report JSON against the v3.2 schema."""
    errors = []
    if not isinstance(report, dict):
        return False, ["report must be a dict"]

    for top_key in ("schema_version", "blender_version", "unit_scale", "available_modules", "total_elapsed_s", "all_passed", "assets"):
        if top_key not in report:
            errors.append(f"missing top-level key: {top_key}")

    if not isinstance(report.get("available_modules"), dict):
        errors.append("available_modules must be a dict")

    assets = report.get("assets")
    if not isinstance(assets, dict) or not assets:
        errors.append("assets must be a non-empty dict")
        return False, errors

    want = list(expected_assets) if expected_assets else list(ASSET_NAMES)
    for name in want:
        if name not in assets:
            errors.append(f"missing asset entry: {name}")
            continue
        entry = assets[name]
        if not isinstance(entry, dict):
            errors.append(f"{name}: entry must be a dict")
            continue
        for k in REQUIRED_METRIC_KEYS:
            if k not in entry:
                errors.append(f"{name}: missing metric key '{k}'")
        if "before_tris" in entry and (not isinstance(entry["before_tris"], int) or entry["before_tris"] <= 0):
            errors.append(f"{name}: before_tris must be positive int")
        if "after_tris" in entry and (not isinstance(entry["after_tris"], int) or entry["after_tris"] <= 0):
            errors.append(f"{name}: after_tris must be positive int")
        if "ngons" in entry and (not isinstance(entry["ngons"], int) or entry["ngons"] < 0):
            errors.append(f"{name}: ngons must be non-negative int")
        for rate_key in ("sliver_rate", "quad_ratio", "flat_waste", "sharp_seam_sync"):
            val = entry.get(rate_key)
            if not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0.0 or val > 1.0001:
                errors.append(f"{name}: {rate_key} must be finite in [0, 1] (got {val!r})")
        if "max_pole_valence" in entry and (not isinstance(entry["max_pole_valence"], int) or entry["max_pole_valence"] < 0):
            errors.append(f"{name}: max_pole_valence must be non-negative int")
        if "topo_audit_pass" in entry and not isinstance(entry["topo_audit_pass"], bool):
            errors.append(f"{name}: topo_audit_pass must be bool")
        if "elapsed_s" in entry and (not isinstance(entry["elapsed_s"], (int, float)) or entry["elapsed_s"] < 0.0):
            errors.append(f"{name}: elapsed_s must be non-negative number")

    return len(errors) == 0, errors


def evaluate_regression(report: dict, thresholds: dict | None = None) -> dict:
    """Evaluate benchmark report against baseline regression thresholds."""
    bars = thresholds or BASELINE_THRESHOLDS
    assets = report.get("assets", {})
    per_asset = {}
    all_ok = True
    for name, m in assets.items():
        bar = bars.get(name, {})
        failures = []
        if "max_ngons" in bar and m["ngons"] > bar["max_ngons"]:
            failures.append(f"ngons={m['ngons']} > {bar['max_ngons']}")
        if "max_sliver_rate" in bar and m["sliver_rate"] > bar["max_sliver_rate"]:
            failures.append(f"sliver_rate={m['sliver_rate']} > {bar['max_sliver_rate']}")
        if "min_quad_ratio" in bar and m["quad_ratio"] < bar["min_quad_ratio"]:
            failures.append(f"quad_ratio={m['quad_ratio']} < {bar['min_quad_ratio']}")
        if "max_flat_waste" in bar and m["flat_waste"] > bar["max_flat_waste"]:
            failures.append(f"flat_waste={m['flat_waste']} > {bar['max_flat_waste']}")
        if "min_sharp_seam_sync" in bar and m["sharp_seam_sync"] < bar["min_sharp_seam_sync"]:
            failures.append(f"sharp_seam_sync={m['sharp_seam_sync']} < {bar['min_sharp_seam_sync']}")
        if "min_tri_reduction_pct" in bar and m["tri_reduction_pct"] < bar["min_tri_reduction_pct"]:
            failures.append(f"tri_reduction_pct={m['tri_reduction_pct']} < {bar['min_tri_reduction_pct']}")
        ok = len(failures) == 0
        if not ok:
            all_ok = False
        per_asset[name] = {"ok": ok, "failures": failures}
    return {"ok": all_ok, "assets": per_asset}


def format_markdown_table(report: dict) -> str:
    """Format a compact Markdown regression summary table for logs/reports."""
    lines = [
        "| Asset | Before Tris | After Tris | Red% | Ngons | Slivers | Quads | FlatWaste | MaxPole | SeamSync | Audit | Time(s) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|---:|",
    ]
    for name in ASSET_NAMES:
        m = report.get("assets", {}).get(name)
        if not m:
            continue
        audit_str = "PASS" if m["topo_audit_pass"] else "WARN"
        lines.append(
            f"| `{name}` | {m['before_tris']} | {m['after_tris']} | {m['tri_reduction_pct']:.1f}% "
            f"| {m['ngons']} | {m['sliver_rate']*100:.2f}% | {m['quad_ratio']*100:.1f}% "
            f"| {m['flat_waste']*100:.1f}% | {m['max_pole_valence']} | {m['sharp_seam_sync']*100:.1f}% "
            f"| {audit_str} | {m['elapsed_s']:.2f} |"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pure-Numpy 5x7 Pixel Font & Contact Sheet Compositor (Zero PIL Requirement)
# ---------------------------------------------------------------------------

_FONT_5X7 = {
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "11110", "10001", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ",": ("00000", "00000", "00000", "00000", "00100", "00100", "01000"),
    ":": ("00000", "00100", "00100", "00000", "00100", "00100", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    ">": ("10000", "01000", "00100", "00010", "00100", "01000", "10000"),
    "<": ("00001", "00010", "00100", "01000", "00100", "00010", "00001"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
}


def draw_text_rgba(canvas: np.ndarray, x: int, y: int, text: str, color=(235, 240, 248, 255), scale: int = 2):
    """Draw crisp bitmap ASCII text onto a top-to-bottom (H, W, 4) uint8 RGBA canvas."""
    h, w, _ = canvas.shape
    cx = int(x)
    cy = int(y)
    col = np.asarray(color, dtype=np.uint8)
    s = max(1, int(scale))
    for ch in str(text).upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for row_i, row_str in enumerate(glyph):
            for col_i, bit in enumerate(row_str):
                if bit == "1":
                    y0 = cy + row_i * s
                    x0 = cx + col_i * s
                    y1 = min(h, y0 + s)
                    x1 = min(w, x0 + s)
                    if y0 < h and x0 < w and y1 > 0 and x1 > 0:
                        canvas[max(0, y0) : y1, max(0, x0) : x1] = col
        cx += 6 * s


def compose_contact_sheet_rgba(
    tiles: dict[str, dict[str, np.ndarray]],
    asset_metrics: dict[str, dict],
    asset_order: list[str] | None = None,
    tile_res: int = 420,
    title: str = "PARALLAX V3.2 - 5-ASSET 3D BENCHMARK SUITE",
) -> np.ndarray:
    """Composite a 5-column x 2-row (wireframe / shaded) contact sheet -> (H, W, 4) uint8 RGBA."""
    order = list(asset_order) if asset_order else [n for n in ASSET_NAMES if n in tiles]
    n_cols = max(1, len(order))
    pad = 12
    header_h = 56
    subhdr_h = 28
    row_lbl_w = 34
    footer_h = 74

    sheet_w = row_lbl_w + pad + n_cols * (tile_res + pad)
    sheet_h = header_h + subhdr_h + 2 * (tile_res + pad) + footer_h + pad

    canvas = np.zeros((sheet_h, sheet_w, 4), dtype=np.uint8)
    canvas[:, :] = (20, 22, 27, 255)

    # Top header banner
    canvas[0:header_h, :] = (28, 32, 40, 255)
    canvas[header_h - 2 : header_h, :] = (65, 130, 210, 255)
    draw_text_rgba(canvas, 16, 16, title, color=(240, 245, 255, 255), scale=3)

    pass_count = sum(1 for n in order if asset_metrics.get(n, {}).get("topo_audit_pass"))
    summary_txt = f"AUDIT: {pass_count}/{len(order)} PASS"
    sum_col = (95, 225, 130, 255) if pass_count == len(order) else (245, 195, 75, 255)
    draw_text_rgba(canvas, max(16, sheet_w - len(summary_txt) * 12 - 20), 20, summary_txt, color=sum_col, scale=2)

    # Row side markers (WF / SH)
    y_row0 = header_h + subhdr_h
    y_row1 = y_row0 + tile_res + pad
    draw_text_rgba(canvas, 6, y_row0 + tile_res // 2 - 10, "WF", color=(145, 185, 235, 255), scale=2)
    draw_text_rgba(canvas, 6, y_row1 + tile_res // 2 - 10, "SH", color=(185, 210, 165, 255), scale=2)

    for col_idx, name in enumerate(order):
        x0 = row_lbl_w + pad + col_idx * (tile_res + pad)
        label = ASSET_LABELS.get(name, name)
        draw_text_rgba(canvas, x0 + 4, header_h + 7, label, color=(225, 232, 245, 255), scale=2)

        tpair = tiles.get(name, {})
        for row_idx, key in enumerate(("wireframe", "shaded")):
            y0 = y_row0 if row_idx == 0 else y_row1
            tile = tpair.get(key)
            if tile is not None and tile.shape[0] == tile_res and tile.shape[1] == tile_res:
                canvas[y0 : y0 + tile_res, x0 : x0 + tile_res] = tile
            else:
                canvas[y0 : y0 + tile_res, x0 : x0 + tile_res] = (38, 42, 50, 255)
            # 1px subtle border around each tile
            border_col = (60, 68, 82, 255)
            canvas[y0, x0 : x0 + tile_res] = border_col
            canvas[y0 + tile_res - 1, x0 : x0 + tile_res] = border_col
            canvas[y0 : y0 + tile_res, x0] = border_col
            canvas[y0 : y0 + tile_res, x0 + tile_res - 1] = border_col

            tag = "WIREFRAME" if row_idx == 0 else "SHADED"
            canvas[y0 + 4 : y0 + 20, x0 + 4 : x0 + 82] = (14, 16, 20, 220)
            draw_text_rgba(canvas, x0 + 8, y0 + 8, tag, color=(190, 205, 225, 255), scale=1)

        # Metrics footer card
        fy = y_row1 + tile_res + 8
        canvas[fy : fy + footer_h, x0 : x0 + tile_res] = (28, 32, 40, 255)
        m = asset_metrics.get(name, {})
        bt = m.get("before_tris", 0)
        at = m.get("after_tris", 0)
        red = m.get("tri_reduction_pct", 0.0)
        qr = m.get("quad_ratio", 0.0) * 100.0
        sr = m.get("sliver_rate", 0.0) * 100.0
        ng = m.get("ngons", 0)
        fw = m.get("flat_waste", 0.0) * 100.0
        ss = m.get("sharp_seam_sync", 0.0) * 100.0
        ok = bool(m.get("topo_audit_pass", False))

        badge_col = (42, 145, 78, 255) if ok else (185, 118, 30, 255)
        badge_txt = "PASS" if ok else "WARN"
        canvas[fy + 6 : fy + 24, x0 + tile_res - 58 : x0 + tile_res - 6] = badge_col
        draw_text_rgba(canvas, x0 + tile_res - 52, fy + 10, badge_txt, color=(255, 255, 255, 255), scale=1)

        draw_text_rgba(canvas, x0 + 8, fy + 8, f"TRIS: {bt}>{at} (-{red:.0f}%)", color=(235, 240, 250, 255), scale=2)
        draw_text_rgba(canvas, x0 + 8, fy + 32, f"QUAD:{qr:.0f}% SLIV:{sr:.1f}% NG:{ng}", color=(185, 205, 228, 255), scale=2)
        draw_text_rgba(canvas, x0 + 8, fy + 54, f"WASTE:{fw:.1f}% SEAM:{ss:.0f}%", color=(160, 178, 202, 255), scale=2)

    return canvas


def _write_png_pure_python(rgba: np.ndarray, path: str):
    """Minimal dependency-free RGBA PNG writer (fallback if neither bpy nor PIL is loaded)."""
    h, w, _ = rgba.shape
    raw_rows = b"".join(b"\x00" + rgba[y].tobytes() for y in range(h))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw_rows, 6)) + _chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(png)


def save_rgba_png(rgba: np.ndarray, path: str):
    """Save a top-to-bottom (H, W, 4) uint8 RGBA numpy array as PNG."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if "bpy" in sys.modules:
        import bpy  # noqa: PLC0415

        h, w, _ = rgba.shape
        img = bpy.data.images.new("_bench_sheet_out", width=w, height=h, alpha=True)
        img.colorspace_settings.name = "sRGB"
        # Blender image pixels are bottom-to-top float32 in [0, 1]
        flipped = np.ascontiguousarray(rgba[::-1, :, :], dtype=np.float32) / 255.0
        img.pixels.foreach_set(flipped.ravel())
        img.filepath_raw = os.path.abspath(path)
        img.file_format = "PNG"
        img.save()
        bpy.data.images.remove(img)
        return
    try:
        from PIL import Image  # noqa: PLC0415

        Image.fromarray(rgba, mode="RGBA").save(path)
    except ImportError:
        _write_png_pure_python(rgba, path)


# ---------------------------------------------------------------------------
# Dynamic Module Probing & Safe Helpers (Resilient Across Sibling Tracks)
# ---------------------------------------------------------------------------

def probe_modules() -> tuple[dict[str, bool], dict[str, object]]:
    """Safely probe core v3.2 and dynamically-added v3.2+ modules."""
    avail = {}
    loaded = {}
    for mod_name in TRACKED_MODULES:
        try:
            mod = importlib.import_module(mod_name)
            avail[mod_name] = True
            loaded[mod_name] = mod
        except Exception:
            avail[mod_name] = False
    return avail, loaded


def _call_compat(fn, *args, **kwargs):
    """Call `fn(*args, **filtered_kwargs)` keeping only kwargs accepted by `fn`."""
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return fn(*args, **kwargs)
        filtered = {k: v for k, v in kwargs.items() if k in params}
        return fn(*args, **filtered)
    except Exception:
        return fn(*args)


# ---------------------------------------------------------------------------
# Blender 5.2 Scene, Procedural Builders, Dynamic Module Exercise & Rendering
# ---------------------------------------------------------------------------

def _clear_scene():
    import bpy  # noqa: PLC0415

    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    world = bpy.data.worlds.new("BenchWorld")
    if world.node_tree is None:
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background") if world.node_tree else None
    if bg:
        bg.inputs[0].default_value = (0.14, 0.16, 0.19, 1.0)
        bg.inputs[1].default_value = 1.0
    sc.world = world


def _count_tris_objs(objs) -> int:
    total = 0
    for o in objs:
        if o and o.type == "MESH" and o.data:
            total += sum(max(0, len(p.vertices) - 2) for p in o.data.polygons)
    return int(total)


def _link_mesh_obj(name: str, bm, smooth: bool = False):
    import bpy  # noqa: PLC0415

    me = bpy.data.meshes.new(name)
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [bool(smooth)] * len(me.polygons))
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _duplicate_obj(obj, name: str):
    import bpy  # noqa: PLC0415

    cp = obj.copy()
    cp.data = obj.data.copy()
    cp.name = name
    bpy.context.scene.collection.objects.link(cp)
    return cp


def _remove_obj(obj):
    import bpy  # noqa: PLC0415

    if obj is None:
        return
    me = obj.data if obj.type == "MESH" else None
    try:
        bpy.data.objects.remove(obj, do_unlink=True)
    except Exception:
        pass
    if me is not None and me.users == 0:
        try:
            bpy.data.meshes.remove(me)
        except Exception:
            pass


def _join_copy_for_audit(objs, name="_audit_combined"):
    """Build a temporary world-space merged mesh copy of `objs` for unified topology auditing."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    if len(objs) == 1:
        return _duplicate_obj(objs[0], name)

    bm_out = bmesh.new()
    uv_out = bm_out.loops.layers.uv.new("UVMap")
    for o in objs:
        if o.type != "MESH" or not o.data or not len(o.data.polygons):
            continue
        bm_src = bmesh.new()
        bm_src.from_mesh(o.data)
        bmesh.ops.transform(bm_src, matrix=o.matrix_world, verts=bm_src.verts[:])
        uv_src = bm_src.loops.layers.uv.active

        vmap = {}
        for v in bm_src.verts:
            vmap[v] = bm_out.verts.new(v.co)
        edge_flags = {}
        for e in bm_src.edges:
            k = (e.verts[0], e.verts[1])
            edge_flags[k] = (e.smooth, e.seam)
            edge_flags[(e.verts[1], e.verts[0])] = (e.smooth, e.seam)

        for f in bm_src.faces:
            try:
                nf = bm_out.faces.new([vmap[v] for v in f.verts])
            except ValueError:
                continue
            nf.smooth = f.smooth
            nf.material_index = f.material_index
            if uv_src is not None:
                for l_src, l_dst in zip(f.loops, nf.loops):
                    l_dst[uv_out].uv = l_src[uv_src].uv
        bm_out.edges.ensure_lookup_table()
        for (sv0, sv1), (sm, se) in edge_flags.items():
            dv0, dv1 = vmap.get(sv0), vmap.get(sv1)
            if dv0 and dv1:
                de = bm_out.edges.get((dv0, dv1))
                if de is not None:
                    de.smooth = sm
                    de.seam = se
        bm_src.free()

    bm_out.normal_update()
    me = bpy.data.meshes.new(name)
    bm_out.to_mesh(me)
    bm_out.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _build_holed_plate_bmesh(
    width: float,
    depth: float,
    thickness: float,
    hole_specs: list[tuple[float, float, float]],
    nx: int = 12,
    ny: int = 8,
    hole_segs: int = 16,
    add_flat_noise_subdivs: bool = True,
):
    """Build a watertight plate with true circular through-holes (exact quad cells around holes).

    `hole_specs`: list of `(cx, cy, radius)` positioned cleanly inside plate bounds.
    To guarantee zero self-intersections and clean manifold holes, we build an explicit
    2D grid covering [-width/2, width/2] x [-depth/2, depth/2], carve circular cutouts
    at the grid cells closest to each hole center, extrude to `thickness`, and optionally
    subdivide flat cells so the 'before' mesh simulates over-tessellated CAD output.
    """
    import bmesh  # noqa: PLC0415

    # Determine grid cell boundaries so every hole sits centered inside its own square cell.
    # For clean parameterization, place holes on cell centers of a regular cell grid.
    bm = bmesh.new()
    dx = width / nx
    dy = depth / ny
    x0 = -0.5 * width
    y0 = -0.5 * depth
    z_bot = 0.0
    z_top = thickness

    hole_cells = {}
    for cx, cy, rad in hole_specs:
        ci = max(0, min(nx - 1, int(round((cx - x0) / dx - 0.5))))
        cj = max(0, min(ny - 1, int(round((cy - y0) / dy - 0.5))))
        max_r = 0.42 * min(dx, dy)
        hole_cells[(ci, cj)] = min(rad, max_r)

    # Create grid corner vertices on top & bottom planes
    top_grid = {}
    bot_grid = {}
    for i in range(nx + 1):
        for j in range(ny + 1):
            px = x0 + i * dx
            py = y0 + j * dy
            top_grid[(i, j)] = bm.verts.new((px, py, z_top))
            bot_grid[(i, j)] = bm.verts.new((px, py, z_bot))

    # Build each cell on top & bottom
    for i in range(nx):
        for j in range(ny):
            tl00, tl10, tl11, tl01 = top_grid[(i, j)], top_grid[(i + 1, j)], top_grid[(i + 1, j + 1)], top_grid[(i, j + 1)]
            bl00, bl10, bl11, bl01 = bot_grid[(i, j)], bot_grid[(i + 1, j)], bot_grid[(i + 1, j + 1)], bot_grid[(i, j + 1)]

            if (i, j) not in hole_cells:
                bm.faces.new((tl00, tl10, tl11, tl01))
                bm.faces.new((bl00, bl01, bl11, bl10))
            else:
                rad = hole_cells[(i, j)]
                cx = x0 + (i + 0.5) * dx
                cy = y0 + (j + 0.5) * dy
                # Build an 8-point outer ring around the cell perimeter matching the 4 corners + 4 midpoints
                # Wait: keeping 4 corners on the cell boundary ensures conformal T-free shared edges with neighbors!
                # Use 8-segment inner octagon or 12/16-segment circle via a nested concentric ring inside the cell
                # that transitions 4 outer corners -> 8 mid-ring -> 8 inner circle (zero T-junctions!).
                # Even cleaner: 4 outer corners connect to a 4-point inner square? No, 8-seg hole is crisp & circular,
                # and if we subdivide shared edges? Better: 1-to-2 quad transition inside the cell?
                # Wait: an octagon hole inside a 4-corner cell with 4 corner triangles + 4 quads has 0 T-junctions,
                # OR 8-segment circular hole with 4 quads + 4 edge quads? Let's check exact conformal topology:
                # 4 outer corners (0,1,2,3) -> 4 outer-edge points? No, outer edge can't be split without splitting neighbor.
                # Instead, split EVERY cell edge? Even simpler: an 8-vertex hole ring (angles 22.5 + k*45 deg) where:
                # Each cell side (e.g. bottom edge tl00->tl10) connects as a QUAD to two hole verts (h0, h1),
                # and each corner (tl00) forms a clean triangle with (h7, h0) — wait: that's 4 quads + 4 tris, 100% manifold,
                # zero T-junctions, 8-segment circular hole, AND 1 concentric ring!
                # Even better: add an intermediate 8-vertex support ring inside the cell, so the hole rim itself is 100% quads
                # (8 quads around the hole), and the outer transition has 4 quads + 4 corner tris!
                n_h = 8 if hole_segs <= 8 else 12
                # Use 8-seg for crisp quad-to-square alignment (2 hole verts per cell edge)
                n_h = 8
                outer_r = min(0.45 * min(dx, dy), rad * 1.38)
                t_inner = []
                b_inner = []
                t_mid = []
                b_mid = []
                for k in range(n_h):
                    # Order CCW starting at bottom-left-ish (-112.5 deg -> -67.5, -22.5, +22.5, +67.5, +112.5, +157.5, -157.5)
                    ang = math.radians(-112.5 + k * 45.0)
                    ca, sa = math.cos(ang), math.sin(ang)
                    t_inner.append(bm.verts.new((cx + rad * ca, cy + rad * sa, z_top)))
                    b_inner.append(bm.verts.new((cx + rad * ca, cy + rad * sa, z_bot)))
                    t_mid.append(bm.verts.new((cx + outer_r * ca, cy + outer_r * sa, z_top)))
                    b_mid.append(bm.verts.new((cx + outer_r * ca, cy + outer_r * sa, z_bot)))

                # Concentric quad ring around the hole (top & bottom) + cylindrical bore walls
                for k in range(n_h):
                    kn = (k + 1) % n_h
                    bm.faces.new((t_mid[k], t_mid[kn], t_inner[kn], t_inner[k]))
                    bm.faces.new((b_mid[k], b_inner[k], b_inner[kn], b_mid[kn]))
                    bm.faces.new((t_inner[k], t_inner[kn], b_inner[kn], b_inner[k]))

                # Connect 4 outer cell edges to mid ring (4 quads + 4 corner tris, zero T-junctions)
                # Bottom edge: tl00 -> tl10 maps to t_mid[0] -> t_mid[1]
                # Right edge:  tl10 -> tl11 maps to t_mid[2] -> t_mid[3]
                # Top edge:    tl11 -> tl01 maps to t_mid[4] -> t_mid[5]
                # Left edge:   tl01 -> tl00 maps to t_mid[6] -> t_mid[7]
                t_corners = (tl00, tl10, tl11, tl01)
                b_corners = (bl00, bl10, bl11, bl01)
                for side in range(4):
                    c0 = t_corners[side]
                    c1 = t_corners[(side + 1) % 4]
                    m0 = t_mid[2 * side]
                    m1 = t_mid[2 * side + 1]
                    m_prev = t_mid[(2 * side - 1) % 8]
                    bm.faces.new((c0, c1, m1, m0))
                    bm.faces.new((c0, m0, m_prev))

                    bc0 = b_corners[side]
                    bc1 = b_corners[(side + 1) % 4]
                    bm0 = b_mid[2 * side]
                    bm1 = b_mid[2 * side + 1]
                    bm_prev = b_mid[(2 * side - 1) % 8]
                    bm.faces.new((bc0, bm0, bm1, bc1))
                    bm.faces.new((bc0, bm_prev, bm0))

    # Perimeter walls (watertight!)
    for i in range(nx):
        # Front (j=0)
        bm.faces.new((bot_grid[(i, 0)], bot_grid[(i + 1, 0)], top_grid[(i + 1, 0)], top_grid[(i, 0)]))
        # Back (j=ny)
        bm.faces.new((bot_grid[(i + 1, ny)], bot_grid[(i, ny)], top_grid[(i, ny)], top_grid[(i + 1, ny)]))
    for j in range(ny):
        # Left (i=0)
        bm.faces.new((bot_grid[(0, j + 1)], bot_grid[(0, j)], top_grid[(0, j)], top_grid[(0, j + 1)]))
        # Right (i=nx)
        bm.faces.new((bot_grid[(nx, j)], bot_grid[(nx, j + 1)], top_grid[(nx, j + 1)], top_grid[(nx, j)]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])

    if add_flat_noise_subdivs:
        # Subdivide outer non-hole plate quads once so 'before_tris' reflects raw over-subdivided CAD
        flat_edges = [
            e
            for e in bm.edges
            if len(e.link_faces) == 2
            and abs(e.link_faces[0].normal.dot(e.link_faces[1].normal)) > 0.999
            and all(len(f.verts) == 4 for f in e.link_faces)
            and abs(e.link_faces[0].normal.z) > 0.99
        ]
        if flat_edges:
            bmesh.ops.subdivide_edges(bm, edges=flat_edges[: len(flat_edges) // 2], cuts=1, use_grid_fill=True)
            # Clean any ngons introduced by partial edge subdivision via beauty triangulation so 'before' is valid CAD tris
            ng = [f for f in bm.faces if len(f.verts) > 4]
            if ng:
                bmesh.ops.triangulate(bm, faces=ng, quad_method="BEAUTY", ngon_method="BEAUTY")

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def _try_optional_lod_chain(mods, obj, unit_scale: str, extra: dict, modules_used: list[str]):
    mod = mods.get("lod_chain")
    if mod is None or not hasattr(mod, "build_lod_chain"):
        return
    cp = _duplicate_obj(obj, f"{obj.name}_lod_probe")
    try:
        res = _call_compat(mod.build_lod_chain, cp, unit_scale=unit_scale, export_glb=False)
        modules_used.append("lod_chain")
        if isinstance(res, dict):
            # Clean up any created LOD objects in the scene so they don't pollute renders
            lods_info = []
            for k, v in res.items():
                if isinstance(v, list):
                    for item in v:
                        if isinstance(item, dict):
                            lo = item.get("obj") or item.get("object")
                            if lo is not None and lo != cp:
                                _remove_obj(lo)
                            lods_info.append({ik: iv for ik, iv in item.items() if isinstance(iv, (int, float, str, bool))})
                elif hasattr(v, "type") and v != cp:
                    _remove_obj(v)
            extra["lod_chain"] = {
                "ok": True,
                "levels": len(lods_info) if lods_info else len(res.get("lods", res.get("levels", []))),
            }
    except Exception as exc:
        extra["lod_chain"] = {"ok": False, "error": str(exc)[:160]}
    finally:
        _remove_obj(cp)


def _try_optional_collision(mods, obj, extra: dict, modules_used: list[str], max_hulls: int = 4, max_probe_tris: int = 450):
    mod = mods.get("collision_build")
    if mod is None or not hasattr(mod, "build_collision_hulls"):
        return
    cp = _duplicate_obj(obj, f"{obj.name}_col_probe")
    try:
        # Keep Tier 0-1 CPU collision decomposition fast when scipy/coacd are absent on dense meshes
        cur_t = _count_tris_objs([cp])
        if cur_t > int(max_probe_tris) and "retopo_hardsurface" in mods:
            mods["retopo_hardsurface"]._apply_modifier(
                cp, "DECIMATE", decimate_type="COLLAPSE", ratio=max(0.08, float(max_probe_tris) / float(cur_t))
            )
        res = _call_compat(mod.build_collision_hulls, cp, profile="roblox", max_hulls=int(max_hulls))
        modules_used.append("collision_build")
        if isinstance(res, dict):
            for key in ("collider_objects", "hulls", "colliders", "objects", "hull_objects"):
                vals = res.get(key)
                if isinstance(vals, list):
                    for h in vals:
                        if hasattr(h, "type"):
                            _remove_obj(h)
            extra["collision_build"] = {
                "ok": bool(res.get("audit", {}).get("ok", True)) if isinstance(res.get("audit"), dict) else True,
                "hull_count": int(res.get("hull_count", len(res.get("collider_objects", res.get("hulls", []))))),
                "strategy": str(res.get("strategy", res.get("kind", "convex"))),
                "coverage": res.get("audit", {}).get("coverage") if isinstance(res.get("audit"), dict) else None,
            }
    except Exception as exc:
        extra["collision_build"] = {"ok": False, "error": str(exc)[:160]}
    finally:
        _remove_obj(cp)


def _try_optional_topo_holes(mods, obj, unit_scale: str, extra: dict, modules_used: list[str]):
    mod = mods.get("topo_holes")
    if mod is None or not hasattr(mod, "retopo_planar_holes"):
        return
    backup = obj.data.copy()
    try:
        res = _call_compat(mod.retopo_planar_holes, obj, unit_scale=unit_scale)
        modules_used.append("topo_holes")
        extra["topo_holes"] = {
            k: v for k, v in (res.items() if isinstance(res, dict) else []) if isinstance(v, (int, float, str, bool))
        }
        import bpy  # noqa: PLC0415

        bpy.data.meshes.remove(backup)
    except Exception as exc:
        import bpy  # noqa: PLC0415

        old = obj.data
        obj.data = backup
        bpy.data.meshes.remove(old)
        extra["topo_holes"] = {"ok": False, "error": str(exc)[:160]}


def _try_optional_uv_autoseam(mods, obj, extra: dict, modules_used: list[str]):
    mod = mods.get("uv_autoseam")
    if mod is None or not hasattr(mod, "auto_place_seams"):
        return
    cp = _duplicate_obj(obj, f"{obj.name}_seam_probe")
    try:
        res = _call_compat(mod.auto_place_seams, cp, sharp_angle_deg=35.0, unwrap=True)
        modules_used.append("uv_autoseam")
        extra["uv_autoseam"] = {
            k: v for k, v in (res.items() if isinstance(res, dict) else []) if isinstance(v, (int, float, str, bool))
        }
    except Exception as exc:
        extra["uv_autoseam"] = {"ok": False, "error": str(exc)[:160]}
    finally:
        _remove_obj(cp)


def _pack_metrics(
    asset_name: str,
    profile: str,
    before_tris: int,
    after_tris: int,
    audit: dict,
    elapsed_s: float,
    modules_used: list[str],
    extra: dict,
) -> dict:
    red_pct = round(100.0 * (before_tris - after_tris) / max(before_tris, 1), 2)
    return {
        "asset": asset_name,
        "profile": profile,
        "before_tris": int(before_tris),
        "after_tris": int(after_tris),
        "tri_reduction_pct": float(red_pct),
        "ngons": int(audit["arity"]["ngons"]),
        "sliver_rate": round(float(audit["slivers"]["share"]), 6),
        "quad_ratio": round(float(audit["arity"]["quad_rate"]), 6),
        "flat_waste": round(float(audit["flat_waste"]["share"]), 6),
        "max_pole_valence": int(audit["poles"]["max_valence"]),
        "sharp_seam_sync": round(float(audit["sharp_seam"]["sync_rate"]), 6),
        "topo_audit_pass": bool(audit["pass"]),
        "elapsed_s": round(float(elapsed_s), 3),
        "modules_used": sorted(set(modules_used)),
        "audit_issues": list(audit.get("issues", [])),
        "extra": extra,
    }


# --- Asset 1: CAD Machined Bracket -----------------------------------------

def bench_cad_machined_bracket(mods: dict, work_dir: str, unit_scale: str):
    """Asset 1: Multi-hole chamfered machined L-bracket with cylindrical bosses."""
    import bmesh  # noqa: PLC0415
    from mathutils import Matrix  # noqa: PLC0415

    t0 = time.perf_counter()
    TA = mods["topo_audit"]
    RHS = mods["retopo_hardsurface"]
    BC = mods["bake_cage"]
    modules_used = ["topo_audit", "retopo_hardsurface", "bake_cage"]
    extra = {}

    # 1. Baseplate with 4 circular mounting holes
    bm_base = _build_holed_plate_bmesh(
        width=1.4,
        depth=0.9,
        thickness=0.10,
        hole_specs=[
            (-0.46, -0.22, 0.08),
            (0.46, -0.22, 0.08),
            (-0.46, 0.22, 0.08),
            (0.46, 0.22, 0.08),
        ],
        nx=6,
        ny=4,
        add_flat_noise_subdivs=True,
    )
    base_obj = _link_mesh_obj("CAD_Bracket_Base", bm_base)

    # 2. Vertical machined flange with 2 circular side bores
    bm_flange = _build_holed_plate_bmesh(
        width=1.4,
        depth=0.72,
        thickness=0.10,
        hole_specs=[(-0.35, 0.05, 0.09), (0.35, 0.05, 0.09)],
        nx=6,
        ny=3,
        add_flat_noise_subdivs=True,
    )
    bmesh.ops.rotate(bm_flange, cent=(0, 0, 0), matrix=Matrix.Rotation(math.radians(90.0), 3, "X"), verts=bm_flange.verts[:])
    bmesh.ops.translate(bm_flange, vec=(0.0, 0.45, 0.46), verts=bm_flange.verts[:])
    flange_obj = _link_mesh_obj("CAD_Bracket_Flange", bm_flange)

    # 3. Two over-tessellated 64-seg machined boss cylinders on the baseplate (for cylinder stepping!)
    bm_boss = bmesh.new()
    for bx in (-0.16, 0.16):
        ret = bmesh.ops.create_cone(
            bm_boss,
            cap_ends=True,
            cap_tris=False,
            segments=64,
            radius1=0.11,
            radius2=0.11,
            depth=0.18,
        )
        bmesh.ops.translate(bm_boss, vec=(bx, -0.04, 0.19), verts=ret["verts"])
    # Gusset ribs (clean machined wedges, initially subdivided to simulate raw CAD output)
    for gx in (-0.62, 0.62):
        ret_g = bmesh.ops.create_cube(bm_boss, size=1.0)
        bmesh.ops.scale(bm_boss, vec=(0.07, 0.36, 0.36), verts=ret_g["verts"])
        bmesh.ops.translate(bm_boss, vec=(gx, 0.22, 0.28), verts=ret_g["verts"])
        vset = set(ret_g["verts"])
        g_edges = [e for e in bm_boss.edges if e.verts[0] in vset and e.verts[1] in vset]
        bmesh.ops.subdivide_edges(bm_boss, edges=g_edges, cuts=2, use_grid_fill=True)
    boss_obj = _link_mesh_obj("CAD_Bracket_Bosses", bm_boss)

    parts = [base_obj, flange_obj, boss_obj]
    before_tris = _count_tris_objs(parts)

    # Optimize each machined sub-part with v3.2 hard-surface pipeline
    for p in parts:
        bevel_w = 0.006 if p == boss_obj else None
        _call_compat(
            RHS.optimize_hardsurface,
            p,
            target_tris=None,
            cull_occluded=False,
            step_cylinders=True,
            bevel_width=bevel_w,
            angle_deg=30.0,
            unit_scale=unit_scale,
        )

    # Run optional topo_holes AFTER clean_planar_quads so concentric hole support rings are preserved!
    _try_optional_topo_holes(mods, base_obj, unit_scale, extra, modules_used)
    _try_optional_topo_holes(mods, flange_obj, unit_scale, extra, modules_used)

    for p in parts:
        BC.enforce_sharp_seams(p, angle_deg=30.0)

    # Combined mesh for unified topology audit & optional LOD / collision checks
    combined = _join_copy_for_audit(parts, "CAD_Bracket_Combined")
    BC.unwrap_and_pack(combined, tex=512, angle_deg=30.0)
    _try_optional_uv_autoseam(mods, combined, extra, modules_used)
    _try_optional_lod_chain(mods, combined, unit_scale, extra, modules_used)
    _try_optional_collision(mods, combined, extra, modules_used)

    audit = _call_compat(TA.audit_object, combined, profile="hardsurface", sharp_deg=30.0, unit_scale=unit_scale)
    after_tris = _count_tris_objs(parts)
    _remove_obj(combined)

    metrics = _pack_metrics(
        "cad_machined_bracket",
        "hardsurface",
        before_tris,
        after_tris,
        audit,
        time.perf_counter() - t0,
        modules_used,
        extra,
    )
    return metrics, parts, (1.15, -1.25, 0.85)


# --- Asset 2: Electronics Mini PCB -----------------------------------------

def bench_electronics_mini_pcb(mods: dict, work_dir: str, unit_scale: str):
    """Asset 2: Multi-part PCB (6 mounting holes, 24 micro-SMDs, heatsink fins, 2 capacitors)."""
    import bmesh  # noqa: PLC0415

    t0 = time.perf_counter()
    TA = mods["topo_audit"]
    RHS = mods["retopo_hardsurface"]
    BC = mods["bake_cage"]
    modules_used = ["topo_audit", "retopo_hardsurface", "bake_cage"]
    extra = {}

    # 1. Main PCB board with 6 circular mounting holes (4 corners + 2 mid-edges)
    bm_pcb = _build_holed_plate_bmesh(
        width=1.50,
        depth=0.96,
        thickness=0.032,
        hole_specs=[
            (-0.62, -0.36, 0.045),
            (0.00, -0.36, 0.045),
            (0.62, -0.36, 0.045),
            (-0.62, 0.36, 0.045),
            (0.00, 0.36, 0.045),
            (0.62, 0.36, 0.045),
        ],
        nx=7,
        ny=4,
        add_flat_noise_subdivs=True,
    )
    pcb_obj = _link_mesh_obj("MiniPCB_Board", bm_pcb)

    # 2. 24 repeated identical micro-SMD components (3 banks x 8 SMDs)
    smd_objs = []
    smd_positions = []
    for row in range(3):
        for col in range(8):
            sx = -0.44 + col * 0.072
            sy = -0.20 + row * 0.085
            smd_positions.append((sx, sy))

    for idx, (sx, sy) in enumerate(smd_positions):
        bm_s = bmesh.new()
        bmesh.ops.create_cube(bm_s, size=1.0)
        bmesh.ops.scale(bm_s, vec=(0.042, 0.022, 0.016), verts=bm_s.verts[:])
        # Over-subdivide initial SMD boxes slightly so optimization shows real cleanup
        bmesh.ops.subdivide_edges(bm_s, edges=bm_s.edges[:], cuts=1, use_grid_fill=True)
        bmesh.ops.translate(bm_s, vec=(sx, sy, 0.040), verts=bm_s.verts[:])
        smd_objs.append(_link_mesh_obj(f"MiniPCB_SMD_{idx:02d}", bm_s))

    # 3. Machined heatsink base + 10 vertical cooling fins
    bm_hs = bmesh.new()
    ret_b = bmesh.ops.create_cube(bm_hs, size=1.0)
    bmesh.ops.scale(bm_hs, vec=(0.44, 0.42, 0.035), verts=ret_b["verts"])
    bmesh.ops.translate(bm_hs, vec=(0.34, 0.04, 0.050), verts=ret_b["verts"])
    for fin_i in range(10):
        fx = 0.145 + fin_i * 0.043
        ret_f = bmesh.ops.create_cube(bm_hs, size=1.0)
        bmesh.ops.scale(bm_hs, vec=(0.012, 0.40, 0.16), verts=ret_f["verts"])
        bmesh.ops.translate(bm_hs, vec=(fx, 0.04, 0.145), verts=ret_f["verts"])
    heatsink_obj = _link_mesh_obj("MiniPCB_Heatsink", bm_hs)

    # 4. Two cylindrical electrolytic capacitors (over-tessellated 40-seg before stepping)
    bm_cap = bmesh.new()
    for cy in (-0.12, 0.12):
        ret_c = bmesh.ops.create_cone(
            bm_cap,
            cap_ends=True,
            cap_tris=False,
            segments=40,
            radius1=0.062,
            radius2=0.062,
            depth=0.19,
        )
        bmesh.ops.translate(bm_cap, vec=(-0.56, cy, 0.127), verts=ret_c["verts"])
    caps_obj = _link_mesh_obj("MiniPCB_Capacitors", bm_cap)

    all_parts = [pcb_obj, heatsink_obj, caps_obj] + smd_objs
    before_tris = _count_tris_objs(all_parts)

    # Optimize PCB, heatsink, capacitors, and micro-SMDs
    _call_compat(
        RHS.optimize_hardsurface,
        pcb_obj,
        target_tris=None,
        cull_occluded=False,
        step_cylinders=False,
        bevel_width=None,
        angle_deg=30.0,
        unit_scale=unit_scale,
    )
    # Exercise topo_holes AFTER clean_planar_quads so concentric quad hole rings stay intact!
    _try_optional_topo_holes(mods, pcb_obj, unit_scale, extra, modules_used)
    _call_compat(
        RHS.optimize_hardsurface,
        heatsink_obj,
        target_tris=None,
        cull_occluded=False,
        step_cylinders=False,
        bevel_width=None,
        angle_deg=30.0,
        unit_scale=unit_scale,
    )
    _call_compat(
        RHS.optimize_hardsurface,
        caps_obj,
        target_tris=None,
        cull_occluded=False,
        step_cylinders=True,
        bevel_width=None,
        angle_deg=30.0,
        unit_scale=unit_scale,
    )
    for s in smd_objs:
        RHS.clean_planar_quads(s, angle_deg=1.0, preserve_sharp_deg=30.0)
        BC.enforce_sharp_seams(s, angle_deg=30.0)
    for p in (pcb_obj, heatsink_obj, caps_obj):
        BC.enforce_sharp_seams(p, angle_deg=30.0)

    # Dynamic: atlas_consolidate across the 24 identical micro-SMDs + hero parts
    atlas_mod = mods.get("atlas_consolidate")
    if atlas_mod is not None and hasattr(atlas_mod, "consolidate_atlas"):
        try:
            # Ensure every object has a UV map before consolidation
            for p in all_parts:
                if not p.data.uv_layers:
                    BC.unwrap_and_pack(p, tex=256, angle_deg=30.0)
            ares = _call_compat(
                atlas_mod.consolidate_atlas,
                all_parts,
                target_res=1024,
                share_instance_uvs=True,
            )
            modules_used.append("atlas_consolidate")
            if isinstance(ares, dict):
                extra["atlas_consolidate"] = {
                    k: v for k, v in ares.items() if isinstance(v, (int, float, str, bool))
                }
        except Exception as exc:
            extra["atlas_consolidate"] = {"ok": False, "error": str(exc)[:160]}

    # Dynamic: lod_chain micro-part clustering + proxy collapse for the 24 SMDs
    lod_mod = mods.get("lod_chain")
    if lod_mod is not None:
        try:
            if hasattr(lod_mod, "build_micro_proxy"):
                proxy = _call_compat(lod_mod.build_micro_proxy, smd_objs, name="SMD_MicroProxy", unit_scale=unit_scale)
                modules_used.append("lod_chain")
                if proxy is not None:
                    extra["micro_proxy_tris"] = _count_tris_objs([proxy])
                    extra["micro_smd_tris"] = _count_tris_objs(smd_objs)
                    _remove_obj(proxy)
        except Exception as exc:
            extra["micro_proxy_error"] = str(exc)[:160]

    # Combined audit copy
    combined = _join_copy_for_audit(all_parts, "MiniPCB_Combined")
    BC.enforce_sharp_seams(combined, angle_deg=30.0)
    _try_optional_lod_chain(mods, combined, unit_scale, extra, modules_used)
    # Build collider for the main PCB carrier board (real games collide the board envelope, not 24 micro-SMDs)
    _try_optional_collision(mods, pcb_obj, extra, modules_used, max_hulls=2)

    audit = _call_compat(TA.audit_object, combined, profile="hardsurface", sharp_deg=30.0, unit_scale=unit_scale)
    after_tris = _count_tris_objs(all_parts)
    _remove_obj(combined)

    extra["part_count"] = len(all_parts)
    extra["smd_count"] = len(smd_objs)
    extra["mounting_holes"] = 6

    metrics = _pack_metrics(
        "electronics_mini_pcb",
        "hardsurface",
        before_tris,
        after_tris,
        audit,
        time.perf_counter() - t0,
        modules_used,
        extra,
    )
    return metrics, all_parts, (0.95, -1.20, 1.15)


# --- Asset 3: Curved Armor Shell -------------------------------------------

def _build_armor_dome_sections(n_rings: int = 10, n_seg: int = 24, radius: float = 0.65):
    """Return nested profile rings [(x,y,z), ...] for a compound-curved helmet/pauldron dome."""
    sections = []
    for ri in range(n_rings):
        t = ri / max(n_rings - 1, 1)  # 0 at lower rim -> 1 near crown
        phi = math.radians(8.0 + t * 74.0)  # avoid degenerate single-point pole at 90 deg
        r_ring = radius * math.cos(phi)
        z_ring = radius * math.sin(phi) * 0.92
        ring = []
        for si in range(n_seg):
            theta = 2.0 * math.pi * si / n_seg
            # Compound curvature: slightly elongated front-to-back with swept cheek flare & subtle crown ridge
            rx = r_ring * (0.88 + 0.08 * (1.0 - t) * abs(math.sin(theta)))
            ry = r_ring * (1.12 - 0.06 * t)
            crest = 0.045 * (1.0 - abs(math.sin(theta))) * math.sin(t * math.pi) if math.cos(theta) > 0 else 0.0
            x = rx * math.sin(theta)
            y = ry * math.cos(theta)
            z = z_ring + crest
            ring.append((x, y, z))
        sections.append(ring)
    return sections


def _loft_closed_ring_bmesh(sections, cap_top: bool = True, thickness: float = 0.04):
    """Build a 100%-quad compound-curved dome shell with solid wall thickness."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    n_rings = len(sections)
    n_seg = len(sections[0])
    grid = []
    for ring in sections:
        grid.append([bm.verts.new(pt) for pt in ring])

    for r in range(n_rings - 1):
        for s in range(n_seg):
            sn = (s + 1) % n_seg
            bm.faces.new((grid[r][s], grid[r][sn], grid[r + 1][sn], grid[r + 1][s]))

    if cap_top and n_seg >= 6:
        # Clean quad-strip grid cap across top ring (zero star pole!)
        top = grid[-1]
        for k in range((n_seg - 2) // 2):
            a = top[k]
            b = top[k + 1]
            c = top[n_seg - 2 - k]
            d = top[n_seg - 1 - k]
            if len({a, b, c, d}) == 4:
                bm.faces.new((d, a, b, c))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    # Solidify inner shell cleanly
    if thickness > 0.0:
        ret = bmesh.ops.solidify(bm, geom=bm.faces[:], thickness=thickness)
        _ = ret
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def bench_curved_armor_shell(mods: dict, work_dir: str, unit_scale: str):
    """Asset 3: Compound-curved helmet/pauldron dome with inset panel seams."""
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    t0 = time.perf_counter()
    TA = mods["topo_audit"]
    RHS = mods["retopo_hardsurface"]
    BC = mods["bake_cage"]
    modules_used = ["topo_audit", "retopo_hardsurface", "bake_cage"]
    extra = {}

    # High-res subdivided reference count (representing pre-retopo dense SubD/sculpt cage)
    hi_sections = _build_armor_dome_sections(n_rings=18, n_seg=40, radius=0.65)
    bm_hi = _loft_closed_ring_bmesh(hi_sections, cap_top=True, thickness=0.035)
    hi_obj = _link_mesh_obj("Armor_High_Ref", bm_hi, smooth=True)
    before_tris = _count_tris_objs([hi_obj])
    _remove_obj(hi_obj)

    subd_mod = mods.get("rbx_subd_kit")
    parts = []
    if subd_mod is not None and hasattr(subd_mod, "patch_loft"):
        try:
            lo_sections = _build_armor_dome_sections(n_rings=9, n_seg=20, radius=0.65)
            dome_obj = _call_compat(
                subd_mod.patch_loft,
                "Armor_Dome_SubD",
                lo_sections,
                closed_u=True,
                closed_v=False,
                subdiv_levels=0,
            )
            modules_used.append("rbx_subd_kit")
            if dome_obj is not None and dome_obj.type == "MESH":
                # Cap the top crown ring with a clean quad-strip cap (zero star pole, watertight!)
                bm_cap = bmesh.new()
                bm_cap.from_mesh(dome_obj.data)
                bm_cap.verts.ensure_lookup_table()
                bm_cap.edges.ensure_lookup_table()
                top_z = max(v.co.z for v in bm_cap.verts)
                top_ring_edges = [
                    e for e in bm_cap.edges if e.is_boundary and all(v.co.z > top_z - 0.12 for v in e.verts)
                ]
                if top_ring_edges:
                    # Walk ordered ring vertices around the crown opening and quad-strip cap them
                    adj_r = {}
                    for e in top_ring_edges:
                        v0, v1 = e.verts[0], e.verts[1]
                        adj_r.setdefault(v0, []).append(v1)
                        adj_r.setdefault(v1, []).append(v0)
                    start_v = next(iter(adj_r))
                    ring_vs = [start_v]
                    prev_v = None
                    cur_v = start_v
                    for _ in range(len(adj_r) + 1):
                        nxts = [nv for nv in adj_r.get(cur_v, []) if nv != prev_v]
                        if not nxts or nxts[0] == start_v:
                            break
                        prev_v, cur_v = cur_v, nxts[0]
                        ring_vs.append(cur_v)
                    n_r = len(ring_vs)
                    if n_r >= 6:
                        for k in range((n_r - 2) // 2):
                            a, b, c, d = ring_vs[k], ring_vs[k + 1], ring_vs[n_r - 2 - k], ring_vs[n_r - 1 - k]
                            if len({a, b, c, d}) == 4:
                                try:
                                    f = bm_cap.faces.new((d, a, b, c))
                                    f.smooth = True
                                except ValueError:
                                    pass
                bmesh.ops.recalc_face_normals(bm_cap, faces=bm_cap.faces[:])
                bm_cap.to_mesh(dome_obj.data)
                dome_obj.data.update()
                bm_cap.free()

                # Project two symmetric compound-curved armor panels onto the guide shell using valid [0,1] UV bounds
                panels_created = []
                if hasattr(subd_mod, "panel_on_guide_shell"):
                    for pname, uv_box in (
                        ("Armor_Panel_L", ((0.08, 0.14), (0.42, 0.76))),
                        ("Armor_Panel_R", ((0.58, 0.14), (0.92, 0.76))),
                    ):
                        try:
                            panel = _call_compat(
                                subd_mod.panel_on_guide_shell,
                                pname,
                                dome_obj,
                                uv_box,
                                thickness_mm=5.0,
                                bevel_mm=1.0,
                                gap_mm=2.0,
                                grid_res=6,
                                unit_scale=unit_scale,
                            )
                            if panel is not None and panel.type == "MESH":
                                panels_created.append(panel)
                        except Exception as exc:
                            extra["rbx_subd_panel_err"] = str(exc)[:140]

                # Give the base dome clean solid thickness after projecting panels onto its outer surface
                RHS._apply_modifier(dome_obj, "SOLIDIFY", thickness=0.032, offset=-1.0)
                parts.append(dome_obj)
                parts.extend(panels_created)
                if panels_created:
                    extra["rbx_subd_panels"] = len(panels_created)
                if hasattr(subd_mod, "insert_holding_loops"):
                    try:
                        hl = _call_compat(subd_mod.insert_holding_loops, dome_obj, angle_deg=35.0, unit_scale=unit_scale)
                        extra["holding_loops"] = hl if isinstance(hl, dict) else {"ok": True}
                    except Exception:
                        pass
                extra["rbx_subd_kit"] = {"ok": True, "parts": len(parts)}
        except Exception as exc:
            extra["rbx_subd_kit"] = {"ok": False, "error": str(exc)[:160]}
            for p in parts:
                _remove_obj(p)
            parts = []

    if not parts:
        # Clean built-in quad compound-curved dome + raised overlapping cheek/brow armor plates
        lo_sections = _build_armor_dome_sections(n_rings=9, n_seg=20, radius=0.65)
        bm_dome = _loft_closed_ring_bmesh(lo_sections, cap_top=True, thickness=0.035)
        dome_obj = _link_mesh_obj("Armor_Dome", bm_dome, smooth=True)

        # Build two raised compound-curved inset panel plates hugging the dome's brow & side flanks
        bm_plates = bmesh.new()
        for side_sign in (-1.0, 1.0):
            patch_verts = []
            for ri in range(4):
                t = 0.14 + ri * 0.17
                phi = math.radians(8.0 + t * 74.0)
                r_ring = 0.668 * math.cos(phi)
                z_ring = 0.668 * math.sin(phi) * 0.92
                row_v = []
                for si in range(5):
                    u = -0.35 + si * 0.22
                    theta = side_sign * (0.48 + u * 0.65)
                    rx = r_ring * (0.88 + 0.08 * (1.0 - t) * abs(math.sin(theta)))
                    ry = r_ring * (1.12 - 0.06 * t)
                    row_v.append(bm_plates.verts.new((rx * math.sin(theta), ry * math.cos(theta), z_ring)))
                patch_verts.append(row_v)
            for ri in range(3):
                for si in range(4):
                    v00 = patch_verts[ri][si]
                    v10 = patch_verts[ri][si + 1]
                    v11 = patch_verts[ri + 1][si + 1]
                    v01 = patch_verts[ri + 1][si]
                    if side_sign > 0:
                        bm_plates.faces.new((v00, v10, v11, v01))
                    else:
                        bm_plates.faces.new((v00, v01, v11, v10))
        bmesh.ops.recalc_face_normals(bm_plates, faces=bm_plates.faces[:])
        bmesh.ops.solidify(bm_plates, geom=bm_plates.faces[:], thickness=0.022)
        bmesh.ops.recalc_face_normals(bm_plates, faces=bm_plates.faces[:])
        plates_obj = _link_mesh_obj("Armor_Panels", bm_plates, smooth=True)
        parts = [dome_obj, plates_obj]

    # Apply weighted normals + sharp/seam sync cleanly on all armor shell parts
    for p in parts:
        _call_compat(
            RHS.apply_chamfer_and_weighted_normals,
            p,
            bevel_width=None,
            angle_deg=35.0,
            unit_scale=unit_scale,
        )
        BC.enforce_sharp_seams(p, angle_deg=35.0)

    combined = _join_copy_for_audit(parts, "Armor_Shell_Combined")
    BC.unwrap_and_pack(combined, tex=512, angle_deg=35.0)
    _try_optional_uv_autoseam(mods, combined, extra, modules_used)
    _try_optional_lod_chain(mods, combined, unit_scale, extra, modules_used)
    _try_optional_collision(mods, combined, extra, modules_used)

    audit = _call_compat(TA.audit_object, combined, profile="hardsurface", sharp_deg=35.0, unit_scale=unit_scale)
    after_tris = _count_tris_objs(parts)
    _remove_obj(combined)

    metrics = _pack_metrics(
        "curved_armor_shell",
        "hardsurface",
        before_tris,
        after_tris,
        audit,
        time.perf_counter() - t0,
        modules_used,
        extra,
    )
    return metrics, parts, (1.10, -1.25, 0.72)


# --- Asset 4: Organic Symmetric Bust ---------------------------------------

def _build_organic_bust_high(name="OrganicBust_High"):
    """Build a dense X-symmetric procedural creature bust (~5,120 tris)."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=5, radius=0.80)
    for v in bm.verts:
        p = v.co.normalized()
        ax = abs(p.x)
        # Sculpted symmetric creature bust: cranium, brow ridge, snout, cheekbones, swept crest, neck taper
        cranium = 1.0 + 0.16 * math.exp(-((p.z - 0.35) ** 2) * 3.5)
        brow = 0.15 * math.exp(-((p.z - 0.22) ** 2) * 16.0) * max(0.0, -p.y)
        snout = 0.34 * math.exp(-((p.z + 0.12) ** 2) * 7.0) * math.exp(-(ax ** 2) * 4.2) * max(0.0, -p.y)
        cheek = 0.14 * math.exp(-((ax - 0.62) ** 2) * 9.0) * math.exp(-((p.z + 0.04) ** 2) * 8.0)
        horn_crest = 0.24 * math.exp(-((ax - 0.44) ** 2) * 14.0) * math.exp(-((p.z - 0.56) ** 2) * 10.0) * max(0.0, p.y + 0.35)
        neck_pinch = -0.26 * math.exp(-((p.z + 0.72) ** 2) * 8.0) * (1.0 - 0.3 * abs(p.y))
        scale = 0.78 * (cranium + brow + snout + cheek + horn_crest + neck_pinch)
        v.co.x = p.x * scale * 0.88
        v.co.y = p.y * scale * 1.06
        v.co.z = p.z * scale * 1.18
    for f in bm.faces:
        f.smooth = True
    return _link_mesh_obj(name, bm, smooth=True)


def bench_organic_symmetric_bust(mods: dict, work_dir: str, unit_scale: str, run_parity: bool = False):
    """Asset 4: Symmetric sculpted creature bust (organic retopo + symmetry + shrinkwrap + cage bake)."""
    t0 = time.perf_counter()
    TA = mods["topo_audit"]
    RO = mods["retopo_organic"]
    BC = mods["bake_cage"]
    modules_used = ["topo_audit", "retopo_organic", "bake_cage"]
    extra = {}

    high_obj = _build_organic_bust_high("OrganicBust_High")
    high_obj.hide_render = True
    low_obj = _duplicate_obj(high_obj, "OrganicBust_Low")
    low_obj.hide_render = False
    before_tris = _count_tris_objs([high_obj])

    retopo_res = _call_compat(
        RO.retopo_organic,
        low_obj,
        high_obj,
        target_tris=1200,
        symmetry="auto",
        axis="X",
        unit_scale=unit_scale,
        triangulate=False,
    )
    extra["symmetric"] = bool(retopo_res.get("symmetric", False))
    if isinstance(retopo_res.get("deviation"), dict):
        extra["deviation"] = {
            k: v for k, v in retopo_res["deviation"].items() if isinstance(v, (int, float, str, bool))
        }

    # Unwrap + mirrored UV packing + non-self-intersecting cage + fast CPU normal map validation
    pack_info = _call_compat(BC.unwrap_and_pack, low_obj, tex=256, angle_deg=35.0, mirror_stack=True, axis="X")
    extra["uv_pack"] = {
        "islands": pack_info.get("islands", 0),
        "stacked_pairs": pack_info.get("stacked_pairs", 0),
        "cover": pack_info.get("cover", 0.0),
    }

    cage_info = _call_compat(BC.build_bake_cage, low_obj, high_obj, unit_scale=unit_scale)
    cage_obj = cage_info["cage_obj"]
    cage_obj.hide_render = True
    bake_dir = os.path.join(work_dir, "_bake_bust")
    bake_res = BC.bake_maps(
        high_obj,
        low_obj,
        cage_obj,
        bake_dir,
        "organic_bust",
        tex=256,
        samples=4,
        maps=("normal",),
    )
    extra["bake_cage"] = {
        "self_intersections": int(cage_info.get("self_intersections", 0)),
        "max_depth_mm": float(cage_info.get("max_depth_mm", 0.0)),
        "normal_bake_ok": bool(bake_res.get("validation", {}).get("normal", {}).get("ok", False)),
    }

    _try_optional_uv_autoseam(mods, low_obj, extra, modules_used)
    _try_optional_lod_chain(mods, low_obj, unit_scale, extra, modules_used)

    # Optional game_fidelity pure-numpy or lit PBR parity check
    gf = mods.get("game_fidelity")
    if gf is not None and hasattr(gf, "compute_pbr_parity_metrics"):
        modules_used.append("game_fidelity")
        if run_parity and hasattr(gf, "check_lit_pbr_parity"):
            try:
                p_res = _call_compat(
                    gf.check_lit_pbr_parity,
                    [high_obj],
                    [low_obj],
                    os.path.join(work_dir, "_parity_bust"),
                    views=2,
                    res=192,
                    samples=8,
                )
                if isinstance(p_res, dict):
                    extra["lit_pbr_parity"] = {
                        k: v for k, v in p_res.items() if isinstance(v, (int, float, str, bool))
                    }
            except Exception as exc:
                extra["lit_pbr_parity"] = {"ok": False, "error": str(exc)[:140]}

    BC.enforce_sharp_seams(low_obj, angle_deg=30.0)
    audit = _call_compat(TA.audit_object, low_obj, profile="organic", axis="X", sharp_deg=30.0, unit_scale=unit_scale)
    after_tris = _count_tris_objs([low_obj])

    _remove_obj(cage_obj)
    _remove_obj(high_obj)

    metrics = _pack_metrics(
        "organic_symmetric_bust",
        "organic",
        before_tris,
        after_tris,
        audit,
        time.perf_counter() - t0,
        modules_used,
        extra,
    )
    return metrics, [low_obj], (0.95, -1.35, 0.35)


# --- Asset 5: Rigged Deform Limb -------------------------------------------

def _build_fallback_deform_limb(name="RiggedLimb", radius=0.14, length=1.28, segs=16):
    """Build a clean 100%-quad 2-segment limb with a 3-loop elbow/knee joint ring + 2-bone armature."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    # Z stations along the limb centered at joint Z=0 (3 concentric joint loops at -0.055, 0.0, +0.055)
    half = 0.5 * length
    z_levels = [
        -half,
        -0.78 * half,
        -0.52 * half,
        -0.28 * half,
        -0.085,
        -0.042,
        0.000,
        0.042,
        0.085,
        0.28 * half,
        0.52 * half,
        0.78 * half,
        half,
    ]
    bm = bmesh.new()
    rings = []
    for z in z_levels:
        # Subtle anatomical upper-arm / forearm taper + mild joint flare
        t = (z + half) / length
        r_loc = radius * (1.08 - 0.28 * t + 0.06 * math.exp(-((z) ** 2) / 0.02))
        ring = []
        for s in range(segs):
            ang = 2.0 * math.pi * s / segs
            ring.append(bm.verts.new((r_loc * math.cos(ang), r_loc * math.sin(ang), z)))
        rings.append(ring)

    for ri in range(len(rings) - 1):
        for s in range(segs):
            sn = (s + 1) % segs
            bm.faces.new((rings[ri][s], rings[ri][sn], rings[ri + 1][sn], rings[ri + 1][s]))

    # Clean quad caps (zero triangles, zero star poles!)
    for cap_ring, flip in ((rings[0], True), (rings[-1], False)):
        n = len(cap_ring)
        for k in range((n - 2) // 2):
            a, b, c, d = cap_ring[k], cap_ring[k + 1], cap_ring[n - 2 - k], cap_ring[n - 1 - k]
            verts_q = (c, b, a, d) if flip else (d, a, b, c)
            bm.faces.new(verts_q)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    mesh_obj = _link_mesh_obj(name, bm, smooth=True)

    # 2-bone Armature: Upper (-half..0) -> Lower (0..+half)
    arm_data = bpy.data.armatures.new(f"{name}_Arm")
    arm_obj = bpy.data.objects.new(f"{name}_Arm", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    b_up = arm_data.edit_bones.new("Upper")
    b_up.head = (0.0, 0.0, -half)
    b_up.tail = (0.0, 0.0, 0.0)
    b_lo = arm_data.edit_bones.new("Lower")
    b_lo.head = (0.0, 0.0, 0.0)
    b_lo.tail = (0.0, 0.0, half)
    b_lo.parent = b_up
    b_lo.use_connect = True
    bpy.ops.object.mode_set(mode="OBJECT")

    # Smooth linear-blended weights across joint band [-0.14, +0.14]
    vg_up = mesh_obj.vertex_groups.new(name="Upper")
    vg_lo = mesh_obj.vertex_groups.new(name="Lower")
    band = 0.14
    for v in mesh_obj.data.vertices:
        z = v.co.z
        w_lo = max(0.0, min(1.0, (z + band) / (2.0 * band)))
        w_up = 1.0 - w_lo
        if w_up > 1e-4:
            vg_up.add([v.index], w_up, "REPLACE")
        if w_lo > 1e-4:
            vg_lo.add([v.index], w_lo, "REPLACE")

    mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    mod.use_deform_preserve_volume = True
    return mesh_obj, arm_obj, "Lower"


def _evaluate_bend_fallback(mesh_obj, arm_obj, bone_name: str, angle_deg: float = 120.0) -> dict:
    """Pose `bone_name` at `angle_deg`, evaluate deformed mesh, and check volume & face integrity."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    deps = bpy.context.evaluated_depsgraph_get()
    # Rest volume
    bm_rest = bmesh.new()
    bm_rest.from_mesh(mesh_obj.data)
    rest_vol = abs(bm_rest.calc_volume())
    bm_rest.free()

    pb = arm_obj.pose.bones.get(bone_name)
    if pb is None:
        return {"ok": False, "error": f"bone {bone_name!r} not found"}
    pb.rotation_mode = "XYZ"
    prev_rot = tuple(pb.rotation_euler)
    pb.rotation_euler = (math.radians(float(angle_deg)), 0.0, 0.0)
    bpy.context.view_layer.update()

    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = mesh_obj.evaluated_get(deps)
    eval_me = eval_obj.to_mesh()
    bm_bent = bmesh.new()
    bm_bent.from_mesh(eval_me)
    bent_vol = abs(bm_bent.calc_volume())
    degenerate_faces = sum(1 for f in bm_bent.faces if f.calc_area() <= 1e-7)
    bm_bent.free()
    eval_obj.to_mesh_clear()

    # Restore rest pose
    pb.rotation_euler = prev_rot
    bpy.context.view_layer.update()

    vol_ratio = bent_vol / max(rest_vol, 1e-9)
    return {
        "ok": bool(degenerate_faces == 0 and vol_ratio >= 0.70),
        "angle_deg": float(angle_deg),
        "volume_retention": round(float(vol_ratio), 4),
        "degenerate_faces": int(degenerate_faces),
    }


def bench_rigged_deform_limb(mods: dict, work_dir: str, unit_scale: str):
    """Asset 5: 2-bone rigged limb with 3-loop joint ring + 120-deg bend verification."""
    import bmesh  # noqa: PLC0415

    t0 = time.perf_counter()
    TA = mods["topo_audit"]
    BC = mods["bake_cage"]
    modules_used = ["topo_audit", "bake_cage"]
    extra = {}

    # Unoptimized dense baseline cylinder tris for before_tris comparison (48 segs x 24 rings = ~2,300 tris)
    bm_raw = bmesh.new()
    bmesh.ops.create_cone(bm_raw, cap_ends=True, cap_tris=True, segments=48, radius1=0.14, radius2=0.11, depth=1.28)
    bmesh.ops.subdivide_edges(bm_raw, edges=bm_raw.edges[:], cuts=4, use_grid_fill=True)
    raw_obj = _link_mesh_obj("RiggedLimb_Raw_Ref", bm_raw)
    before_tris = _count_tris_objs([raw_obj])
    _remove_obj(raw_obj)

    deform_mod = mods.get("topo_deform")
    mesh_obj = None
    arm_obj = None
    bone_name = "Lower"

    if deform_mod is not None and hasattr(deform_mod, "build_deformable_limb_fixture"):
        try:
            limb_len = 1.28
            built = _call_compat(
                deform_mod.build_deformable_limb_fixture,
                name="RiggedLimb",
                radius=0.14,
                length=limb_len,
                rings_per_joint=3,
            )
            if isinstance(built, tuple) and len(built) >= 2:
                mesh_obj, arm_obj = built[0], built[1]
                modules_used.append("topo_deform")
                # Pick the child/lower bone for bend testing
                if arm_obj and arm_obj.pose and arm_obj.pose.bones:
                    child_bones = [b.name for b in arm_obj.pose.bones if b.parent is not None]
                    bone_name = child_bones[0] if child_bones else arm_obj.pose.bones[-1].name
                if hasattr(deform_mod, "audit_deformation_zones"):
                    dz = _call_compat(deform_mod.audit_deformation_zones, mesh_obj, [(0.0, 0.0, limb_len * 0.5)], 0.16)
                    if isinstance(dz, dict):
                        extra["deformation_zones"] = {
                            k: v for k, v in dz.items() if isinstance(v, (int, float, str, bool))
                        }
                if hasattr(deform_mod, "audit_object_skin_weights"):
                    sw = _call_compat(deform_mod.audit_object_skin_weights, mesh_obj, max_influences=4)
                    if isinstance(sw, dict):
                        extra["skin_weights"] = {
                            k: v for k, v in sw.items() if isinstance(v, (int, float, str, bool))
                        }
                if hasattr(deform_mod, "test_bend_deformation"):
                    bend_res = _call_compat(deform_mod.test_bend_deformation, mesh_obj, arm_obj, bone_name, angle_deg=120.0)
                    if isinstance(bend_res, dict):
                        extra["bend_120"] = {
                            k: v for k, v in bend_res.items() if isinstance(v, (int, float, str, bool))
                        }
        except Exception as exc:
            extra["topo_deform_err"] = str(exc)[:160]
            if mesh_obj is not None:
                _remove_obj(mesh_obj)
            mesh_obj = None
            arm_obj = None

    if mesh_obj is None:
        mesh_obj, arm_obj, bone_name = _build_fallback_deform_limb("RiggedLimb", radius=0.14, length=1.28, segs=16)
        extra["bend_120"] = _evaluate_bend_fallback(mesh_obj, arm_obj, bone_name, angle_deg=120.0)

    BC.unwrap_and_pack(mesh_obj, tex=256, angle_deg=30.0)
    BC.enforce_sharp_seams(mesh_obj, angle_deg=30.0)
    audit = _call_compat(TA.audit_object, mesh_obj, profile="organic", axis="X", sharp_deg=30.0, unit_scale=unit_scale)
    after_tris = _count_tris_objs([mesh_obj])

    # Pose limb at 75 deg for the visual contact sheet so the 3-loop joint compression is unmistakably visible!
    if arm_obj is not None and arm_obj.pose and bone_name in arm_obj.pose.bones:
        pb = arm_obj.pose.bones[bone_name]
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = (math.radians(75.0), 0.0, 0.0)
        import bpy  # noqa: PLC0415

        bpy.context.view_layer.update()

    metrics = _pack_metrics(
        "rigged_deform_limb",
        "organic",
        before_tris,
        after_tris,
        audit,
        time.perf_counter() - t0,
        modules_used,
        extra,
    )
    return metrics, [mesh_obj], (1.35, -0.75, 0.35)


# ---------------------------------------------------------------------------
# Workbench Tile Renderer (Multi-Object Safe, Crisp Wireframe + Shaded)
# ---------------------------------------------------------------------------

def _render_workbench_tile_pair(objs, tmp_dir: str, slug: str, res: int = 420, cam_dir=(1.15, -1.25, 0.85)):
    """Render wireframe-over-clay & smooth shaded PNG tiles for `objs`, returning uint8 RGBA arrays."""
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    os.makedirs(tmp_dir, exist_ok=True)
    sc = bpy.context.scene
    deps = bpy.context.evaluated_depsgraph_get()

    # Compute combined world-space AABB across evaluated meshes (captures posed armature too!)
    all_pts = []
    for o in objs:
        eo = o.evaluated_get(deps)
        for c in eo.bound_box:
            all_pts.append(eo.matrix_world @ Vector(c))
    if not all_pts:
        blank = np.full((res, res, 4), (36, 40, 48, 255), dtype=np.uint8)
        return {"wireframe": blank, "shaded": blank}

    lo = Vector((min(p.x for p in all_pts), min(p.y for p in all_pts), min(p.z for p in all_pts)))
    hi = Vector((max(p.x for p in all_pts), max(p.y for p in all_pts), max(p.z for p in all_pts)))
    center = (lo + hi) * 0.5
    radius = max((hi - lo).length * 0.5, 0.1)

    # Create baked evaluated mesh copies for crisp Workbench rendering & wireframe overlay
    clay_objs = []
    wire_objs = []
    wf_thick = max(0.0008, radius * 0.0042)
    for idx, o in enumerate(objs):
        eo = o.evaluated_get(deps)
        me_eval = bpy.data.meshes.new_from_object(eo)
        clay = bpy.data.objects.new(f"_ren_clay_{slug}_{idx}", me_eval)
        clay.matrix_world = eo.matrix_world.copy()
        clay.color = (0.72, 0.76, 0.82, 1.0)
        sc.collection.objects.link(clay)
        clay_objs.append(clay)

        wme = me_eval.copy()
        wire = bpy.data.objects.new(f"_ren_wire_{slug}_{idx}", wme)
        wire.matrix_world = eo.matrix_world.copy()
        wire.color = (0.04, 0.05, 0.08, 1.0)
        # Scale wire thickness down slightly for tiny micro-parts so they stay legible
        part_rad = max(o.dimensions.length * 0.5, 0.01)
        wf = wire.modifiers.new("_wf", "WIREFRAME")
        wf.thickness = min(wf_thick, max(0.0005, part_rad * 0.025))
        wf.offset = 0.001
        wf.use_replace = True
        wf.use_boundary = True
        wf.use_even_offset = True
        sc.collection.objects.link(wire)
        wire_objs.append(wire)

    # Hide original objects during tile capture
    for o in sc.objects:
        if o.type in ("MESH", "CURVE", "FONT") and o not in clay_objs and o not in wire_objs:
            o.hide_render = True

    cam_data = bpy.data.cameras.new(f"_bench_cam_{slug}")
    cam = bpy.data.objects.new(f"_bench_cam_{slug}", cam_data)
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.lens = 50.0
    vdir = Vector(cam_dir).normalized()
    dist = radius * 2.85
    cam.location = center + vdir * dist
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.clip_start = max(0.001, dist * 0.01)
    cam.data.clip_end = dist * 12.0 + 50.0

    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.resolution_x = int(res)
    sc.render.resolution_y = int(res)
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = False
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.view_settings.exposure = 0.0

    sh = sc.display.shading
    sh.light = "STUDIO"
    sh.color_type = "OBJECT"
    sh.show_cavity = True
    sh.cavity_type = "BOTH"
    sh.show_object_outline = True

    def _load_rgba(png_path: str) -> np.ndarray:
        img = bpy.data.images.load(png_path, check_existing=False)
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        bpy.data.images.remove(img)
        # Flip bottom-to-top -> top-to-bottom uint8 RGBA
        arr = np.clip(buf.reshape(h, w, 4)[::-1, :, :] * 255.0, 0.0, 255.0).astype(np.uint8)
        return arr

    wf_path = os.path.join(tmp_dir, f"{slug}_wireframe.png")
    sh_path = os.path.join(tmp_dir, f"{slug}_shaded.png")

    for w in wire_objs:
        w.hide_render = False
    sc.render.filepath = wf_path
    bpy.ops.render.render(write_still=True)
    wf_arr = _load_rgba(wf_path)

    for w in wire_objs:
        w.hide_render = True
    sc.render.filepath = sh_path
    bpy.ops.render.render(write_still=True)
    sh_arr = _load_rgba(sh_path)

    # Cleanup temporary render copies
    for o in clay_objs + wire_objs:
        _remove_obj(o)
    bpy.data.objects.remove(cam, do_unlink=True)
    bpy.data.cameras.remove(cam_data)
    return {"wireframe": wf_arr, "shaded": sh_arr}


# ---------------------------------------------------------------------------
# Suite Runner (Inside Blender 5.2) & Auto-Launcher (From System Python)
# ---------------------------------------------------------------------------

def run_suite_in_blender(args) -> dict:
    """Execute the full benchmark suite inside headless Blender 5.2."""
    import bpy  # noqa: PLC0415

    asset_list = resolve_asset_list(args.assets)
    avail, mods = probe_modules()
    for core_req in ("topo_audit", "retopo_hardsurface", "retopo_organic", "bake_cage"):
        if not avail.get(core_req):
            raise RuntimeError(f"Required core module '{core_req}' failed to import")

    suite_t0 = time.perf_counter()
    work_dir = args.render_dir if args.render_dir else tempfile.mkdtemp(prefix="parallax_bench_")
    os.makedirs(work_dir, exist_ok=True)
    tile_dir = os.path.join(work_dir, "_tiles") if args.render_dir else os.path.join(work_dir, "_tmp")
    os.makedirs(tile_dir, exist_ok=True)

    runners = {
        "cad_machined_bracket": lambda: bench_cad_machined_bracket(mods, tile_dir, args.unit_scale),
        "electronics_mini_pcb": lambda: bench_electronics_mini_pcb(mods, tile_dir, args.unit_scale),
        "curved_armor_shell": lambda: bench_curved_armor_shell(mods, tile_dir, args.unit_scale),
        "organic_symmetric_bust": lambda: bench_organic_symmetric_bust(mods, tile_dir, args.unit_scale, run_parity=args.parity),
        "rigged_deform_limb": lambda: bench_rigged_deform_limb(mods, tile_dir, args.unit_scale),
    }

    results = {}
    tiles = {}

    for name in asset_list:
        _clear_scene()
        metrics, render_objs, cam_dir = runners[name]()
        results[name] = metrics
        if args.render_dir:
            tiles[name] = _render_workbench_tile_pair(
                render_objs,
                tile_dir,
                name,
                res=int(args.tile_res),
                cam_dir=cam_dir,
            )

    contact_sheet_path = ""
    if args.render_dir:
        sheet_rgba = compose_contact_sheet_rgba(
            tiles,
            results,
            asset_order=asset_list,
            tile_res=int(args.tile_res),
        )
        contact_sheet_path = os.path.abspath(os.path.join(args.render_dir, "benchmark_5asset_sheet.png"))
        save_rgba_png(sheet_rgba, contact_sheet_path)
        if not args.keep_tiles:
            shutil.rmtree(tile_dir, ignore_errors=True)
    else:
        shutil.rmtree(work_dir, ignore_errors=True)

    total_s = round(time.perf_counter() - suite_t0, 3)
    report = {
        "schema_version": SCHEMA_VERSION,
        "blender_version": ".".join(str(x) for x in bpy.app.version),
        "unit_scale": str(args.unit_scale),
        "available_modules": avail,
        "total_elapsed_s": total_s,
        "all_passed": all(m["topo_audit_pass"] for m in results.values()),
        "assets": results,
        "contact_sheet": contact_sheet_path,
    }
    report["regression"] = evaluate_regression(report)

    if args.json_path:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_path)), exist_ok=True)
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)

    print(format_markdown_table(report))
    print("BENCH_3D_SUITE_JSON " + json.dumps(report))
    return report


def find_blender_executable(explicit: str = "") -> str:
    """Locate Blender 5.2 executable cleanly."""
    if explicit and os.path.isfile(explicit):
        return explicit
    try:
        import cad_check  # noqa: PLC0415

        found = cad_check.blender()
        if found and os.path.isfile(found):
            return found
    except Exception:
        pass
    if os.path.isfile(DEFAULT_BLENDER):
        return DEFAULT_BLENDER
    which = shutil.which("blender")
    if which:
        return which
    raise FileNotFoundError(f"Blender executable not found (checked {DEFAULT_BLENDER!r})")


def launch_in_blender(argv=None) -> int:
    """Re-launch this script inside headless Blender 5.2 when invoked from system Python."""
    args = parse_args(argv)
    blender_bin = find_blender_executable(args.blender)
    fwd = []
    if args.json_path:
        fwd += ["--json", args.json_path]
    if args.render_dir:
        fwd += ["--render-dir", args.render_dir]
    if args.assets and args.assets != "all":
        fwd += ["--assets", args.assets]
    if args.unit_scale:
        fwd += ["--unit-scale", args.unit_scale]
    if args.tile_res != 420:
        fwd += ["--tile-res", str(args.tile_res)]
    if args.parity:
        fwd += ["--parity"]
    if args.keep_tiles:
        fwd += ["--keep-tiles"]

    cmd = [
        blender_bin,
        "--background",
        "--factory-startup",
        "--python-exit-code",
        "2",
        "--python",
        os.path.abspath(__file__),
        "--",
    ] + fwd
    proc = subprocess.run(cmd, check=False)
    return int(proc.returncode)


def main(argv=None) -> int:
    if "bpy" not in sys.modules:
        return launch_in_blender(argv)
    args = parse_args(argv)
    run_suite_in_blender(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
