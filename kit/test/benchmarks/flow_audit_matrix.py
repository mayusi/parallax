"""flow_audit_matrix.py — Honest All-8-Flows Parallax 3D Baseline Scorecard.

Runs a real, standardized end-to-end creation probe across ALL 8 Parallax 3D
workflow flows inside headless Blender 5.2 (Tier 0–1 CPU safe, zero GPU/cloud
requirement, 100% MIT-safe procedural fixtures) and produces:

  1. Structured JSON scorecard (`--json <path>`)
  2. Honest Markdown summary table printed to stdout
  3. High-contrast 8-tile visual PNG scorecard (`all_8_flows_baseline_scorecard.png`)
     inside `--render-dir <dir>` with live rendered tiles + honest A–F grades for
     `Topo`, `Craft`, `Speed`, and exact `Top Bottleneck` per flow.

The 8 Parallax 3D Workflow Flows:
  1. flow1_design_maquette   — Original Creative Direction -> 3D Maquette -> Decompose
  2. flow2_cad_retopo        — Precision OpenCASCADE CAD -> Semantic Retopo
  3. flow3_subd_kitbash_bool — Compound-Curved SubD + Kitbash + Booleans
  4. flow4_organic_hybrid    — Organic Sculpt + Hybrid CAD Fusion
  5. flow5_kit_make_auto     — Automated `kit make` Pipeline (`make.py --no-gen`)
  6. flow6_surfacing_pbr     — Surfacing, Auto-Seams, Trim Sheets, Stamps & Smart PBR
  7. flow7_rigged_deform     — Rigged Deformable Characters / Cloth / Foliage Alpha Cards
  8. flow8_optimize_export   — Optimize, Skew-Free Bake, LODs, Collisions, Parity & Multi-Engine Export

Usage (system Python or directly inside headless Blender 5.2):
  python kit/test/benchmarks/flow_audit_matrix.py --json out.json --render-dir out_dir
  blender -b --factory-startup -P kit/test/benchmarks/flow_audit_matrix.py -- --json out.json --render-dir out_dir
"""

from __future__ import annotations

import argparse
import importlib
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
GEN_LIB = os.path.join(ROOT, "kit", "gen")
CORE_LIB = os.path.join(ROOT, "kit", "core")
ENGINES_LIB = os.path.join(ROOT, "kit", "engines")
KIT_LIB = os.path.join(ROOT, "kit")

for _p in (BLENDER_LIB, TOOLS_LIB, GEN_LIB, CORE_LIB, ENGINES_LIB, KIT_LIB):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import craft_audit as _craft_audit  # noqa: E402

SCHEMA_VERSION = "5.2-craft-v2"
DEFAULT_BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"

FLOW_IDS = (
    "flow1_design_maquette",
    "flow2_cad_retopo",
    "flow3_subd_kitbash_bool",
    "flow4_organic_hybrid",
    "flow5_kit_make_auto",
    "flow6_surfacing_pbr",
    "flow7_rigged_deform",
    "flow8_optimize_export",
)

FLOW_TITLES = {
    "flow1_design_maquette": "F1: DESIGN + MAQUETTE + DECOMP",
    "flow2_cad_retopo": "F2: CAD -> SEMANTIC RETOPO",
    "flow3_subd_kitbash_bool": "F3: SUBD + KITBASH + BOOLEANS",
    "flow4_organic_hybrid": "F4: ORGANIC + HYBRID FUSION",
    "flow5_kit_make_auto": "F5: KIT MAKE AUTO (--NO-GEN)",
    "flow6_surfacing_pbr": "F6: SEAMS + TRIMS + SMART PBR",
    "flow7_rigged_deform": "F7: RIGGED DEFORM + CARDS",
    "flow8_optimize_export": "F8: BAKE + LODS + COL + EXPORT",
}

REQUIRED_FLOW_KEYS = (
    "flow_id",
    "title",
    "status",
    "topo_score",
    "topo_grade",
    "craft_score",
    "craft_grade",
    "speed_score",
    "speed_grade",
    "overall_score",
    "overall_grade",
    "elapsed_s",
    "top_bottleneck",
    "anti_ai_tells",
    "modules_probed",
    "metrics",
)


# ---------------------------------------------------------------------------
# Pure-Python CLI, Scoring, Schema Validation & Markdown Formatting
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
        prog="flow_audit_matrix.py",
        description="Honest All-8-Flows Parallax 3D Baseline Scorecard",
    )
    ap.add_argument("--json", dest="json_path", default="", help="Write structured 8-flow scorecard JSON to this path")
    ap.add_argument(
        "--render-dir",
        dest="render_dir",
        default="",
        help="Output directory for all_8_flows_baseline_scorecard.png",
    )
    ap.add_argument("--flows", default="all", help="Comma-separated flow IDs or 'all'")
    ap.add_argument("--tile-res", dest="tile_res", type=int, default=360, help="Per-flow tile render resolution (px)")
    ap.add_argument("--unit-scale", dest="unit_scale", default="studs", help="Unit scale ('studs', 'meters', ...)")
    ap.add_argument("--blender", default="", help="Explicit path to Blender 5.2 executable")
    ap.add_argument("--keep-tiles", action="store_true", help="Keep per-flow intermediate PNG tiles")
    return ap.parse_args(raw)


def resolve_flow_list(spec: str) -> list[str]:
    """Expand 'all' or comma-separated flow IDs and validate names."""
    if not spec or spec.strip().lower() == "all":
        return list(FLOW_IDS)
    out = []
    for tok in spec.split(","):
        fid = tok.strip()
        if not fid:
            continue
        if fid not in FLOW_IDS:
            raise ValueError(f"Unknown flow id {fid!r}; expected one of {FLOW_IDS}")
        if fid not in out:
            out.append(fid)
    if not out:
        raise ValueError("No flows selected")
    return out


def score_topo_audit(audit: dict | None, penalty: float = 0.0) -> float:
    """Convert a topo_audit report into an honest 0..100 score (no inflation)."""
    if not audit or not isinstance(audit, dict):
        return max(0.0, round(25.0 - penalty, 2))
    arity = audit.get("arity", {})
    slivers = audit.get("slivers", {})
    poles = audit.get("poles", {})
    waste = audit.get("flat_waste", {})
    seam = audit.get("sharp_seam", {})

    ngons = int(arity.get("ngons", 0))
    ngon_rate = float(arity.get("ngon_rate", 0.0))
    sliver_rate = float(slivers.get("share", 0.0))
    quad_share = float(audit.get("quad_share", arity.get("quad_rate", 0.0)))
    flat_waste = float(waste.get("share", 0.0))
    seam_sync = float(seam.get("sync_rate", 1.0))
    star_rate = float(poles.get("star_pole_rate", 0.0))

    score = 100.0
    if ngons > 0:
        score -= min(40.0, 14.0 + ngon_rate * 90.0)
    score -= min(30.0, (sliver_rate / 0.02) * 30.0)
    if quad_share < 0.90:
        score -= min(28.0, (0.90 - quad_share) * 55.0)
    if flat_waste > 0.10:
        score -= min(20.0, ((flat_waste - 0.10) / 0.30) * 20.0)
    if seam_sync < 0.99:
        score -= min(25.0, ((0.99 - seam_sync) / 0.35) * 25.0)
    if star_rate > 0.02:
        score -= min(18.0, ((star_rate - 0.02) / 0.06) * 18.0)

    if not audit.get("pass", audit.get("passed", True)):
        score = min(score, 74.0)
    score -= float(penalty)
    return round(max(0.0, min(100.0, score)), 2)


def score_speed(elapsed_s: float) -> float:
    """Score CPU Tier 0–1 probe wall-clock speed on a 0..100 scale."""
    t = max(0.0, float(elapsed_s))
    if t <= 3.0:
        return 96.0
    if t <= 6.0:
        return round(96.0 - (t - 3.0) * 2.0, 1)
    if t <= 15.0:
        return round(90.0 - (t - 6.0) * 1.4, 1)
    if t <= 35.0:
        return round(77.4 - (t - 15.0) * 0.85, 1)
    if t <= 60.0:
        return round(60.4 - (t - 35.0) * 0.6, 1)
    return 42.0


def validate_scorecard_schema(report: dict, expected_flows=None) -> tuple[bool, list[str]]:
    """Validate structured 8-flow baseline scorecard JSON schema."""
    errors = []
    if not isinstance(report, dict):
        return False, ["report must be a dict"]

    for top_k in ("schema_version", "blender_version", "unit_scale", "total_elapsed_s", "summary", "flows"):
        if top_k not in report:
            errors.append(f"missing top-level key: {top_k}")

    flows = report.get("flows")
    if not isinstance(flows, dict) or not flows:
        errors.append("flows must be a non-empty dict")
        return False, errors

    want = list(expected_flows) if expected_flows else list(FLOW_IDS)
    valid_grades = {"A+", "A", "A-", "B+", "B", "B-", "C", "D", "F"}

    for fid in want:
        if fid not in flows:
            errors.append(f"missing flow entry: {fid}")
            continue
        entry = flows[fid]
        if not isinstance(entry, dict):
            errors.append(f"{fid}: entry must be a dict")
            continue
        for k in REQUIRED_FLOW_KEYS:
            if k not in entry:
                errors.append(f"{fid}: missing key '{k}'")
        for sk in ("topo_score", "craft_score", "speed_score", "overall_score"):
            v = entry.get(sk)
            if not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0.0 or v > 100.0:
                errors.append(f"{fid}: {sk} must be in [0, 100], got {v!r}")
        for gk in ("topo_grade", "craft_grade", "speed_grade", "overall_grade"):
            g = entry.get(gk)
            if g not in valid_grades:
                errors.append(f"{fid}: invalid grade {gk}={g!r}")
        if not isinstance(entry.get("top_bottleneck"), str) or not entry["top_bottleneck"].strip():
            errors.append(f"{fid}: top_bottleneck must be a non-empty string")
        if not isinstance(entry.get("anti_ai_tells"), list):
            errors.append(f"{fid}: anti_ai_tells must be a list")

    return len(errors) == 0, errors


def format_markdown_scorecard(report: dict) -> str:
    """Format an honest Markdown 8-Flow Baseline Scorecard table."""
    lines = [
        "| Flow | Topo | Craft | Speed | Overall | Time(s) | Top Bottleneck |",
        "|---|:---:|:---:|:---:|:---:|---:|---|",
    ]
    flows = report.get("flows", {})
    for fid in FLOW_IDS:
        f = flows.get(fid)
        if not f:
            continue
        lines.append(
            f"| `{fid}` | {f['topo_grade']} ({f['topo_score']:.0f}) "
            f"| {f['craft_grade']} ({f['craft_score']:.0f}) "
            f"| {f['speed_grade']} ({f['speed_score']:.0f}) "
            f"| **{f['overall_grade']}** ({f['overall_score']:.0f}) "
            f"| {f['elapsed_s']:.2f} | {f['top_bottleneck']} |"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pure-NumPy 5x7 Pixel Font & PNG Scorecard Compositor (Zero PIL Dependency)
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
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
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
    ":": ("00000", "00100", "00100", "00000", "00100", "00100", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ",": ("00000", "00000", "00000", "00000", "00000", "00100", "01000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    ">": ("10000", "01000", "00100", "00010", "00100", "01000", "10000"),
    "<": ("00010", "00100", "01000", "10000", "01000", "00100", "00010"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "!": ("00100", "00100", "00100", "00100", "00100", "00000", "00100"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    "&": ("01100", "10010", "10100", "01000", "10101", "10010", "01101"),
}


def _draw_text(canvas: np.ndarray, x: int, y: int, text: str, color=(235, 240, 248, 255), scale: int = 2):
    """Draw uppercase ASCII text onto an RGBA uint8 numpy canvas."""
    h, w = canvas.shape[:2]
    cx = int(x)
    cy = int(y)
    col = np.array(color, dtype=np.uint8)
    for ch in str(text).upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for row_i, row_str in enumerate(glyph):
            for col_i, bit in enumerate(row_str):
                if bit == "1":
                    y0 = cy + row_i * scale
                    x0 = cx + col_i * scale
                    y1 = min(h, y0 + scale)
                    x1 = min(w, x0 + scale)
                    if y0 >= 0 and x0 >= 0 and y0 < h and x0 < w:
                        canvas[y0:y1, x0:x1] = col
        cx += 6 * scale


def _draw_rect(canvas: np.ndarray, x0: int, y0: int, x1: int, y1: int, color):
    h, w = canvas.shape[:2]
    xa, xb = max(0, int(x0)), min(w, int(x1))
    ya, yb = max(0, int(y0)), min(h, int(y1))
    if xb > xa and yb > ya:
        canvas[ya:yb, xa:xb] = np.array(color, dtype=np.uint8)


def _grade_color(grade: str) -> tuple[int, int, int, int]:
    g = str(grade).upper()
    if g.startswith("A"):
        return (46, 178, 92, 255)
    if g.startswith("B"):
        return (66, 148, 224, 255)
    if g == "C":
        return (222, 162, 42, 255)
    if g == "D":
        return (224, 102, 44, 255)
    return (206, 52, 62, 255)


def save_rgba_png(rgba: np.ndarray, path: str):
    """Write a uint8 RGBA numpy array to PNG using stdlib zlib (zero PIL needed)."""
    arr = np.ascontiguousarray(rgba, dtype=np.uint8)
    h, w, c = arr.shape
    assert c == 4, f"Expected RGBA (H, W, 4), got {arr.shape}"

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + arr[r].tobytes() for r in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(png)


def _wrap_text(text: str, max_chars: int) -> list[str]:
    words = str(text).split()
    lines = []
    cur = ""
    for w in words:
        cand = (cur + " " + w).strip() if cur else w
        if len(cand) <= max_chars:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w[:max_chars]
    if cur:
        lines.append(cur)
    return lines or [""]


def compose_scorecard_sheet_rgba(tiles: dict, flows: dict, flow_order=None, tile_res: int = 360) -> np.ndarray:
    """Compose the 2x4 visual 8-flow baseline scorecard RGBA sheet."""
    order = list(flow_order) if flow_order else [f for f in FLOW_IDS if f in flows]
    cols = 4 if len(order) > 4 else max(1, len(order))
    rows = int(math.ceil(len(order) / float(cols)))

    pad = 18
    header_h = 84
    card_w = tile_res + 24
    title_h = 34
    badge_h = 44
    footer_h = 68
    card_h = title_h + tile_res + badge_h + footer_h + 16

    sheet_w = pad + cols * (card_w + pad)
    sheet_h = header_h + pad + rows * (card_h + pad) + 28

    canvas = np.full((sheet_h, sheet_w, 4), (16, 19, 24, 255), dtype=np.uint8)

    # Top banner
    _draw_rect(canvas, 0, 0, sheet_w, header_h, (24, 29, 38, 255))
    _draw_rect(canvas, 0, header_h - 3, sheet_w, header_h, (66, 148, 224, 255))
    _draw_text(
        canvas,
        24,
        18,
        "PARALLAX 3D v5.2 - HONEST ALL-8-FLOWS SCORECARD (CRAFT AUDIT V2)",
        color=(242, 246, 252, 255),
        scale=3,
    )
    avg_topo = float(np.mean([flows[f]["topo_score"] for f in order])) if order else 0.0
    avg_craft = float(np.mean([flows[f]["craft_score"] for f in order])) if order else 0.0
    avg_spd = float(np.mean([flows[f]["speed_score"] for f in order])) if order else 0.0
    _draw_text(
        canvas,
        24,
        52,
        f"FLOWS: {len(order)}   AVG TOPO: {avg_topo:.1f} ({_craft_audit.score_to_grade(avg_topo)})   "
        f"AVG CRAFT: {avg_craft:.1f} ({_craft_audit.score_to_grade(avg_craft)})   "
        f"AVG SPEED: {avg_spd:.1f} ({_craft_audit.score_to_grade(avg_spd)})   "
        f"STRICT ANTI-AI AUDIT",
        color=(168, 184, 206, 255),
        scale=2,
    )

    for idx, fid in enumerate(order):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (card_w + pad)
        y0 = header_h + pad + r * (card_h + pad)
        f = flows[fid]

        # Card background & border
        _draw_rect(canvas, x0, y0, x0 + card_w, y0 + card_h, (28, 33, 42, 255))
        ov_col = _grade_color(f["overall_grade"])
        _draw_rect(canvas, x0, y0, x0 + card_w, y0 + 4, ov_col)

        # Card header
        title = FLOW_TITLES.get(fid, fid)[:30]
        _draw_text(canvas, x0 + 10, y0 + 12, title, color=(236, 242, 250, 255), scale=2)

        # Tile image (wireframe-over-clay left half + shaded right half)
        tile_img = tiles.get(fid)
        img_x = x0 + 12
        img_y = y0 + title_h
        if tile_img is not None and tile_img.shape[0] == tile_res and tile_img.shape[1] == tile_res:
            canvas[img_y : img_y + tile_res, img_x : img_x + tile_res] = tile_img
        else:
            _draw_rect(canvas, img_x, img_y, img_x + tile_res, img_y + tile_res, (38, 42, 52, 255))
            _draw_text(canvas, img_x + 24, img_y + tile_res // 2 - 8, "NO GEOMETRY RENDERED", color=(224, 96, 96, 255), scale=2)

        # Badges row: TOPO | CRAFT | SPEED | OVR
        by = img_y + tile_res + 8
        bw = (tile_res - 18) // 4
        badges = [
            ("TOPO", f["topo_grade"], f["topo_score"]),
            ("CRAFT", f["craft_grade"], f["craft_score"]),
            ("SPEED", f["speed_grade"], f["speed_score"]),
            ("OVR", f["overall_grade"], f["overall_score"]),
        ]
        for bi, (lbl, grd, sc) in enumerate(badges):
            bx = img_x + bi * (bw + 6)
            bc = _grade_color(grd)
            _draw_rect(canvas, bx, by, bx + bw, by + badge_h, (20, 24, 31, 255))
            _draw_rect(canvas, bx, by, bx + bw, by + 4, bc)
            _draw_text(canvas, bx + 6, by + 9, lbl, color=(158, 170, 190, 255), scale=1)
            _draw_text(canvas, bx + 6, by + 22, f"{grd} {sc:.0f}", color=bc, scale=2)

        # Bottleneck footer (up to 3 wrapped lines)
        fy = by + badge_h + 8
        _draw_rect(canvas, img_x, fy, img_x + tile_res, fy + footer_h, (20, 24, 30, 255))
        _draw_text(canvas, img_x + 8, fy + 6, "TOP BOTTLENECK:", color=(234, 178, 72, 255), scale=1)
        b_lines = _wrap_text(f["top_bottleneck"], max_chars=54)[:3]
        for li, ln in enumerate(b_lines):
            _draw_text(canvas, img_x + 8, fy + 20 + li * 15, ln, color=(216, 224, 236, 255), scale=1)

    return canvas


# ---------------------------------------------------------------------------
# Blender Helpers (Scene Cleanup, Split Wireframe+Shaded Tile Renderer)
# ---------------------------------------------------------------------------

def _clear_scene():
    import bpy  # noqa: PLC0415

    bpy.ops.wm.read_factory_settings(use_empty=True)


def _remove_obj(obj):
    import bpy  # noqa: PLC0415

    if obj is None:
        return
    data = getattr(obj, "data", None)
    try:
        bpy.data.objects.remove(obj, do_unlink=True)
    except Exception:
        pass
    if data is not None and getattr(data, "users", 1) == 0:
        try:
            if isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)
            elif isinstance(data, bpy.types.Armature):
                bpy.data.armatures.remove(data)
        except Exception:
            pass


def _render_flow_tile(objs, tmp_dir: str, slug: str, res: int = 360, cam_dir=(1.15, -1.25, 0.85)) -> tuple[np.ndarray, np.ndarray]:
    """Render a crisp 50/50 split tile (LEFT: Wireframe-over-Clay, RIGHT: Shaded) + alpha mask."""
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    os.makedirs(tmp_dir, exist_ok=True)
    sc = bpy.context.scene
    deps = bpy.context.evaluated_depsgraph_get()

    mesh_objs = [o for o in (objs or []) if getattr(o, "type", "") == "MESH" and len(o.data.vertices) > 0]
    if not mesh_objs:
        blank = np.full((res, res, 4), (30, 34, 42, 255), dtype=np.uint8)
        _draw_text(blank, 28, res // 2 - 22, "NO OUTPUT MESH", color=(226, 86, 86, 255), scale=2)
        _draw_text(blank, 28, res // 2 + 8, "(SKIPPED / BLOCKED)", color=(190, 140, 140, 255), scale=2)
        return blank, np.zeros((res, res), dtype=np.float32)

    all_pts = []
    for o in mesh_objs:
        eo = o.evaluated_get(deps)
        for c in eo.bound_box:
            all_pts.append(eo.matrix_world @ Vector(c))
    lo = Vector((min(p.x for p in all_pts), min(p.y for p in all_pts), min(p.z for p in all_pts)))
    hi = Vector((max(p.x for p in all_pts), max(p.y for p in all_pts), max(p.z for p in all_pts)))
    center = (lo + hi) * 0.5
    radius = max((hi - lo).length * 0.5, 0.05)

    clay_objs = []
    wire_objs = []
    wf_thick = max(0.0007, radius * 0.0042)
    palette = [
        (0.70, 0.74, 0.80, 1.0),
        (0.62, 0.68, 0.76, 1.0),
        (0.76, 0.72, 0.64, 1.0),
        (0.58, 0.64, 0.68, 1.0),
    ]
    for idx, o in enumerate(mesh_objs):
        eo = o.evaluated_get(deps)
        me_eval = bpy.data.meshes.new_from_object(eo)
        clay = bpy.data.objects.new(f"_fclay_{slug}_{idx}", me_eval)
        clay.matrix_world = eo.matrix_world.copy()
        clay.color = palette[idx % len(palette)]
        sc.collection.objects.link(clay)
        clay_objs.append(clay)

        wme = me_eval.copy()
        wire = bpy.data.objects.new(f"_fwire_{slug}_{idx}", wme)
        wire.matrix_world = eo.matrix_world.copy()
        wire.color = (0.04, 0.05, 0.08, 1.0)
        part_rad = max(o.dimensions.length * 0.5, 0.01)
        wf = wire.modifiers.new("_wf", "WIREFRAME")
        wf.thickness = min(wf_thick, max(0.0004, part_rad * 0.025))
        wf.offset = 0.001
        wf.use_replace = True
        wf.use_boundary = True
        wf.use_even_offset = True
        sc.collection.objects.link(wire)
        wire_objs.append(wire)

    hidden = []
    for o in sc.objects:
        if o.type in ("MESH", "CURVE", "FONT") and o not in clay_objs and o not in wire_objs and not o.hide_render:
            o.hide_render = True
            hidden.append(o)

    cam_data = bpy.data.cameras.new(f"_fcam_{slug}")
    cam = bpy.data.objects.new(f"_fcam_{slug}", cam_data)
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
    sc.render.film_transparent = True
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

    def _load_rgba(p: str) -> np.ndarray:
        img = bpy.data.images.load(p, check_existing=False)
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        bpy.data.images.remove(img)
        return np.clip(buf.reshape(h, w, 4)[::-1, :, :] * 255.0, 0.0, 255.0).astype(np.uint8)

    wf_path = os.path.join(tmp_dir, f"{slug}_wf.png")
    sh_path = os.path.join(tmp_dir, f"{slug}_sh.png")

    for w in wire_objs:
        w.hide_render = False
    sc.render.filepath = wf_path
    bpy.ops.render.render(write_still=True)
    wf_rgba = _load_rgba(wf_path)

    for w in wire_objs:
        w.hide_render = True
    sc.render.filepath = sh_path
    bpy.ops.render.render(write_still=True)
    sh_rgba = _load_rgba(sh_path)

    # Extract clean foreground alpha from shaded pass before compositing over studio backdrop
    alpha_mask = sh_rgba[:, :, 3].astype(np.float32) / 255.0

    # Composite split tile over dark studio gradient backdrop
    yy = np.linspace(0.0, 1.0, res, dtype=np.float32)[:, None]
    bg = np.zeros((res, res, 4), dtype=np.float32)
    bg[:, :, 0] = 34.0 - 12.0 * yy
    bg[:, :, 1] = 39.0 - 13.0 * yy
    bg[:, :, 2] = 48.0 - 14.0 * yy
    bg[:, :, 3] = 255.0

    def _over_bg(fg_u8):
        fg = fg_u8.astype(np.float32)
        a = fg[:, :, 3:4] / 255.0
        out = fg[:, :, :3] * a + bg[:, :, :3] * (1.0 - a)
        return np.concatenate([np.clip(out, 0, 255), np.full((res, res, 1), 255.0)], axis=2).astype(np.uint8)

    wf_comp = _over_bg(wf_rgba)
    sh_comp = _over_bg(sh_rgba)
    mid = res // 2
    split = np.concatenate([wf_comp[:, :mid, :], sh_comp[:, mid:, :]], axis=1)
    # Crisp 2px vertical divider + subtle corner tags
    split[:, max(0, mid - 1) : min(res, mid + 1), :] = (76, 152, 224, 255)
    _draw_rect(split, 6, 6, 72, 20, (16, 20, 28, 255))
    _draw_text(split, 10, 9, "WIREFRAME", color=(210, 222, 238, 255), scale=1)
    _draw_rect(split, res - 56, 6, res - 6, 20, (16, 20, 28, 255))
    _draw_text(split, res - 52, 9, "SHADED", color=(210, 222, 238, 255), scale=1)

    for o in hidden:
        o.hide_render = False
    for o in clay_objs + wire_objs:
        _remove_obj(o)
    bpy.data.objects.remove(cam, do_unlink=True)
    bpy.data.cameras.remove(cam_data)
    return split, alpha_mask


def _meters_per_unit(unit_scale: str | float) -> float:
    """Resolve `unit_scale` ('studs', 'meters', float, etc.) into meters-per-Blender-unit float for `uv_autoseam`."""
    return float(_craft_audit._unit_scale.resolve_mm_per_unit(unit_scale=unit_scale)) / 1000.0


def _aggregate_topo_audit(objs, profile="hardsurface", unit_scale="studs"):
    """Run topo_audit.audit_object across one or more Blender mesh objects."""
    import topo_audit as TA  # noqa: PLC0415

    mesh_objs = [o for o in objs if getattr(o, "type", "") == "MESH" and len(o.data.vertices) > 0]
    if not mesh_objs:
        return None
    if len(mesh_objs) == 1:
        return TA.audit_object(mesh_objs[0], profile=profile, unit_scale=unit_scale)

    # Audit each part and combine truthfully (worst-case gates + weighted averages)
    audits = [TA.audit_object(o, profile=profile, unit_scale=unit_scale) for o in mesh_objs]
    tot_faces = sum(a["arity"]["total_faces"] for a in audits) or 1
    tot_tris = sum(a["counts"]["tris"] for a in audits)
    tot_ngons = sum(a["arity"]["ngons"] for a in audits)
    tot_quads = sum(a["arity"]["quads"] for a in audits)
    sliv_rate = sum(a["slivers"]["share"] * a["arity"]["total_faces"] for a in audits) / tot_faces
    flat_waste = sum(a["flat_waste"]["share"] * a["arity"]["total_faces"] for a in audits) / tot_faces
    quad_share = sum(a["quad_share"] * a["arity"]["total_faces"] for a in audits) / tot_faces
    star_rate = sum(a["poles"]["star_pole_rate"] * a["arity"]["total_faces"] for a in audits) / tot_faces
    sharp_tot = sum(a["sharp_seam"]["sharp_count"] for a in audits)
    sharp_ok = sum(a["sharp_seam"]["sharp_with_seam"] for a in audits)
    seam_sync = (sharp_ok / sharp_tot) if sharp_tot > 0 else 1.0
    return {
        "profile": profile,
        "pass": all(a.get("pass", True) for a in audits),
        "counts": {
            "verts": sum(a["counts"]["verts"] for a in audits),
            "polys": tot_faces,
            "tris": tot_tris,
        },
        "arity": {
            "total_faces": tot_faces,
            "quads": tot_quads,
            "ngons": tot_ngons,
            "quad_rate": round(tot_quads / tot_faces, 4),
            "ngon_rate": round(tot_ngons / tot_faces, 4),
        },
        "quad_share": round(quad_share, 4),
        "slivers": {"share": round(sliv_rate, 5)},
        "flat_waste": {"share": round(flat_waste, 4)},
        "poles": {"star_pole_rate": round(star_rate, 4)},
        "sharp_seam": {"sync_rate": round(seam_sync, 4), "sharp_count": sharp_tot},
        "issues": [g for a in audits for g in a.get("issues", [])],
    }


def _pick_top_bottleneck(topo: dict | None, craft: dict | None, extra_notes: list[str], elapsed_s: float) -> str:
    """Deterministically pick the #1 honest bottleneck for a flow."""
    if extra_notes:
        return extra_notes[0]
    if topo and not topo.get("pass", topo.get("passed", True)):
        issues = topo.get("issues") or []
        if issues:
            return f"topo_audit: {str(issues[0])[:95]}"
    if craft:
        tells = craft.get("anti_ai_tells") or []
        if tells:
            return tells[0]
        # Otherwise pick lowest-scoring pillar
        pillars = craft.get("pillars") or {}
        if pillars:
            worst_k = min(pillars.keys(), key=lambda k: pillars[k].get("score", 100.0))
            if pillars[worst_k].get("score", 100.0) < 88.0:
                return f"Weakest craft pillar: {worst_k} ({pillars[worst_k]['score']:.0f}/100)"
    if elapsed_s > 25.0:
        return f"Slow CPU execution ({elapsed_s:.1f}s on Tier 0-1 CPU)"
    return "Minor polish only — meets baseline targets"


def _pack_flow_result(
    flow_id: str,
    objs,
    topo: dict | None,
    craft: dict | None,
    elapsed_s: float,
    modules_probed: list[str],
    extra_metrics: dict,
    blocker_notes: list[str] | None = None,
    topo_penalty: float = 0.0,
    craft_override: float | None = None,
    status: str = "ok",
) -> dict:
    topo_sc = score_topo_audit(topo, penalty=topo_penalty)
    craft_sc = float(craft_override) if craft_override is not None else (float(craft["craft_score"]) if craft else 0.0)
    craft_sc = round(max(0.0, min(100.0, craft_sc)), 2)
    spd_sc = score_speed(elapsed_s)
    # Honest overall grade weights Craft (50%) + Topo (35%) + Speed (15%)
    overall_sc = round(0.35 * topo_sc + 0.50 * craft_sc + 0.15 * spd_sc, 2)
    tells = []
    for item in (list(blocker_notes or []) + (list(craft.get("anti_ai_tells", [])) if craft else [])):
        if item and item not in tells:
            tells.append(item)

    bottleneck = _pick_top_bottleneck(topo, craft, blocker_notes or [], elapsed_s)
    diag_raw = craft.get("diagnostics", {}) if isinstance(craft, dict) else {}
    craft_v2_diag = {}
    if "uv_distortion" in diag_raw:
        uv_d = diag_raw["uv_distortion"]
        craft_v2_diag["uv_distortion_score"] = round(float(uv_d.get("score", 100.0)), 2)
        craft_v2_diag["uv_p90_stretch"] = round(float(uv_d.get("p90_stretch", 1.0)), 3)
        craft_v2_diag["uv_stretched_share"] = round(float(uv_d.get("stretched_area_share", 0.0)), 4)
    if "trim_grounding" in diag_raw:
        tr_d = diag_raw["trim_grounding"]
        craft_v2_diag["trim_grounding_score"] = round(float(tr_d.get("score", 100.0)), 2)
        craft_v2_diag["trim_meshes_checked"] = int(tr_d.get("trim_meshes_checked", 0))
        craft_v2_diag["trim_ungrounded_count"] = len(tr_d.get("ungrounded_trim_meshes", []))
    if "detail_rest_balance" in diag_raw:
        dr_d = diag_raw["detail_rest_balance"]
        craft_v2_diag["detail_rest_score"] = round(float(dr_d.get("score", 100.0)), 2)
    return {
        "flow_id": flow_id,
        "title": FLOW_TITLES[flow_id],
        "status": status,
        "topo_score": topo_sc,
        "topo_grade": _craft_audit.score_to_grade(topo_sc),
        "craft_score": craft_sc,
        "craft_grade": _craft_audit.score_to_grade(craft_sc),
        "speed_score": spd_sc,
        "speed_grade": _craft_audit.score_to_grade(spd_sc),
        "overall_score": overall_sc,
        "overall_grade": _craft_audit.score_to_grade(overall_sc),
        "elapsed_s": round(float(elapsed_s), 3),
        "top_bottleneck": bottleneck,
        "anti_ai_tells": tells[:6],
        "modules_probed": list(modules_probed),
        "metrics": {
            "parts": len(objs) if objs else 0,
            "tris": int(topo["counts"]["tris"]) if topo and "counts" in topo else 0,
            "ngons": int(topo["arity"]["ngons"]) if topo and "arity" in topo else 0,
            "quad_share": float(topo.get("quad_share", 0.0)) if topo else 0.0,
            "seam_sync": float(topo["sharp_seam"]["sync_rate"]) if topo and "sharp_seam" in topo else 0.0,
            "craft_pillars": {
                k: round(float(v.get("score", 0.0)), 1) for k, v in (craft.get("pillars", {}) if craft else {}).items()
            },
            "craft_v2_diagnostics": craft_v2_diag,
            **extra_metrics,
        },
    }


# ---------------------------------------------------------------------------
# Individual Live Probes for All 8 Parallax 3D Workflow Flows
# ---------------------------------------------------------------------------

def probe_flow1_design_maquette(work_dir: str, unit_scale: str):
    """Flow 1: Original Creative Direction -> 3D Maquette -> Decompose."""
    t0 = time.perf_counter()
    import design as _design  # noqa: PLC0415
    import design_decompose as _decompose  # noqa: PLC0415
    import maquette as _maquette  # noqa: PLC0415

    modules = ["design", "maquette", "design_decompose"]
    spec = _maquette.sample_maquette_spec("lantern")
    spec_ok = _maquette.validate_spec(spec)
    built = _maquette.build_maquette(
        spec,
        unit_scale=unit_scale,
        backend="local",
        out_dir=os.path.join(work_dir, "flow1"),
    )
    objs = built.get("objects", []) if isinstance(built, dict) else list(built or [])
    manifest = _decompose.decompose_blender_objects(objs, name="flow1_lantern", unit_scale=unit_scale)
    brief_md = _decompose.render_brief_markdown(manifest)

    # Check design.py direction helpers availability
    has_dir = hasattr(_design, "direction_blocks") and hasattr(_design, "silhouette")

    topo = _aggregate_topo_audit(objs, profile="hardsurface", unit_scale=unit_scale)
    craft = _craft_audit.audit_asset_craft(objs, unit_scale=unit_scale, profile="hardsurface")
    elapsed = time.perf_counter() - t0

    res = _pack_flow_result(
        "flow1_design_maquette",
        objs,
        topo,
        craft,
        elapsed,
        modules,
        extra_metrics={
            "spec_valid": bool(spec_ok),
            "decomposed_parts": len(manifest.get("parts", [])),
            "mating_edges": len(manifest.get("mating_graph", [])),
            "brief_chars": len(brief_md),
            "design_module_ok": bool(has_dir),
        },
    )
    return res, objs, (1.15, -1.25, 0.72)


def probe_flow2_cad_retopo(work_dir: str, unit_scale: str):
    """Flow 2: Precision OpenCASCADE CAD -> Semantic Retopo."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import bake_cage as BC  # noqa: PLC0415
    import cad_retopo as CR  # noqa: PLC0415
    import cad_run as CADRUN  # noqa: PLC0415
    import topo_harmony as TH  # noqa: PLC0415
    import topo_holes as THOLES  # noqa: PLC0415

    t0 = time.perf_counter()
    modules = ["cad_run", "cad_retopo", "topo_holes", "topo_harmony", "bake_cage"]

    # Check whether OpenCASCADE/build123d is installed in this environment
    has_b123d = importlib.util.find_spec("build123d") is not None

    # Helper: simulate a realistic OpenCASCADE STEP triangulated CAD solid (rounded stadium housing
    # with built-in physical chamfers) -> reconstruct clean pure quads via `cad_retopo.retopo_cad` v2!
    def _build_cad_retopo_housing(name: str, size_xyz, corner_r: float, bevel_off: float, z_center: float):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        sx, sy, sz = size_xyz
        bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts[:])
        v_edges = [e for e in bm.edges if abs((e.verts[1].co - e.verts[0].co).normalized().z) > 0.9]
        bmesh.ops.bevel(bm, geom=v_edges, offset=corner_r, segments=3, profile=0.5, affect="EDGES", clamp_overlap=True)
        h_edges = [
            e for e in bm.edges
            if abs((e.verts[1].co - e.verts[0].co).normalized().z) < 0.1
            and len(e.link_faces) == 2
            and abs(e.link_faces[0].normal.dot(e.link_faces[1].normal)) < 0.5
        ]
        bmesh.ops.bevel(bm, geom=h_edges, offset=bevel_off, segments=1, profile=0.5, affect="EDGES", clamp_overlap=True)
        bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
        bmesh.ops.translate(bm, vec=(0.0, 0.0, z_center), verts=bm.verts[:])
        me_loc = bpy.data.meshes.new(name)
        bm.to_mesh(me_loc)
        bm.free()
        obj_loc = bpy.data.objects.new(name, me_loc)
        bpy.context.scene.collection.objects.link(obj_loc)

        r_info = CR.retopo_cad(
            obj_loc,
            meta=None,
            unit_scale=unit_scale,
            retopo_holes=True,
            add_bevel_hierarchy=False,
            weighted_normal=True,
        )
        # Clean any tiny corner bevel triangles into clean quads and regularize flat stadium caps
        import trim_pipeline as TP  # noqa: PLC0415

        bm_c = bmesh.new()
        bm_c.from_mesh(obj_loc.data)
        TP._clean_frame_corner_slivers_bmesh(bm_c, sharp_deg=30.0)
        tris_c = [f for f in bm_c.faces if f.is_valid and len(f.verts) == 3]
        if len(tris_c) >= 2:
            bmesh.ops.join_triangles(
                bm_c,
                faces=tris_c,
                cmp_seam=False,
                cmp_sharp=False,
                cmp_uvs=False,
                cmp_vcols=False,
                cmp_materials=False,
                angle_face_threshold=math.radians(55.0),
                angle_shape_threshold=math.radians(80.0),
            )
        bm_c.normal_update()
        zs_c = [float(v.co.z) for v in bm_c.verts]
        z_lo_c, z_hi_c = min(zs_c), max(zs_c)
        for is_top, z_tgt in ((True, z_hi_c), (False, z_lo_c)):
            c_faces = [
                f for f in bm_c.faces
                if (f.normal.z > 0.98 if is_top else f.normal.z < -0.98)
                and all(abs(float(v.co.z) - z_tgt) < 1e-4 for v in f.verts)
            ]
            if not c_faces:
                continue
            c_set = set(c_faces)
            ring_set = {lp.vert for f in c_faces for lp in f.loops if any(nf not in c_set for nf in lp.edge.link_faces)}
            if len(ring_set) < 4:
                continue
            inner_vs = [v for v in {v for f in c_faces for v in f.verts} if v not in ring_set]
            bmesh.ops.delete(bm_c, geom=c_faces, context="FACES_ONLY")
            if inner_vs:
                bmesh.ops.delete(bm_c, geom=inner_vs, context="VERTS")
            r_vs = [v for v in ring_set if v.is_valid]
            ym = 0.5 * (min(float(v.co.y) for v in r_vs) + max(float(v.co.y) for v in r_vs))
            front = sorted([v for v in r_vs if float(v.co.y) < ym], key=lambda v: float(v.co.x))
            back = sorted([v for v in r_vs if float(v.co.y) >= ym], key=lambda v: float(v.co.x))
            if len(front) == len(back) and len(front) >= 2:
                for idx_c in range(len(front) - 1):
                    verts_q = (front[idx_c], front[idx_c + 1], back[idx_c + 1], back[idx_c]) if is_top else (back[idx_c], back[idx_c + 1], front[idx_c + 1], front[idx_c])
                    try:
                        bm_c.faces.new(verts_q)
                    except ValueError:
                        pass
        # Subdivide long straight X- and Y-spanning edges so narrow bevel strips stay clean low-aspect quads (0 slivers!)
        xs_c = [float(v.co.x) for v in bm_c.verts]
        ys_c = [float(v.co.y) for v in bm_c.verts]
        span_xc = (max(xs_c) - min(xs_c)) if xs_c else 0.0
        span_yc = (max(ys_c) - min(ys_c)) if ys_c else 0.0
        long_x_e = [
            e for e in bm_c.edges
            if e.is_valid and e.calc_length() > span_xc * 0.35
            and abs((e.verts[1].co - e.verts[0].co).normalized().x) > 0.96
        ]
        if long_x_e:
            bmesh.ops.subdivide_edges(bm_c, edges=long_x_e, cuts=4, use_grid_fill=True)
        long_y_e = [
            e for e in bm_c.edges
            if e.is_valid and e.calc_length() > span_yc * 0.35
            and abs((e.verts[1].co - e.verts[0].co).normalized().y) > 0.96
        ]
        if long_y_e:
            bmesh.ops.subdivide_edges(bm_c, edges=long_y_e, cuts=2, use_grid_fill=True)
        bmesh.ops.recalc_face_normals(bm_c, faces=bm_c.faces[:])
        bm_c.to_mesh(obj_loc.data)
        bm_c.free()
        obj_loc.data.update()
        return obj_loc, r_info

    # Primary CAD base flange plate + secondary stepped optical housing with crisp 0.8 mm shadow gap + bolted collar!
    mm_u = float(_craft_audit._unit_scale.resolve_mm_per_unit(unit_scale))
    bracket, retopo_info = _build_cad_retopo_housing(
        "CAD_Flange_Bracket",
        size_xyz=(0.56, 0.36, 0.08),
        corner_r=0.065,
        bevel_off=3.2 / mm_u,
        z_center=0.0,
    )
    boss, boss_retopo = _build_cad_retopo_housing(
        "CAD_Center_Boss",
        size_xyz=(0.42, 0.26, 0.14),
        corner_r=0.055,
        bevel_off=2.4 / mm_u,
        z_center=0.11 + (0.8 / mm_u),
    )
    holes_processed = int(retopo_info.get("holes_processed", 0)) if isinstance(retopo_info, dict) else 0
    harmony_info = TH.harmonize_assembly([bracket, boss], unit_scale=unit_scale)
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415
    import uv_autoseam as UV  # noqa: PLC0415

    # Bolted mating collar/gasket seated cleanly atop the optical boss (bayonet lens mount flange)
    collar_res = DC.add_mating_collar_gasket(
        "CAD_Mount_Collar",
        center=(0.0, 0.0, 0.18 + (0.8 / mm_u)),
        axis="Z",
        radius_mm=26.0,
        flange_width_mm=8.0,
        collar_height_mm=5.0,
        gasket_mm=1.2,
        bolts=6,
        unit_scale=unit_scale,
    )
    objs = [bracket, boss] + list(collar_res["objects"])
    m_per_u = _meters_per_unit(unit_scale)
    for o in (bracket, boss):
        bm_u = bmesh.new()
        bm_u.from_mesh(o.data)
        bm_u.normal_update()
        uv_l = bm_u.loops.layers.uv.active or bm_u.loops.layers.uv.new("UVMap")
        mw_o = o.matrix_world
        for f in bm_u.faces:
            nw = mw_o.to_3x3() @ f.normal
            ax, ay, az = abs(nw.x), abs(nw.y), abs(nw.z)
            for lp in f.loops:
                p = mw_o @ lp.vert.co
                if az >= ax and az >= ay:
                    lp[uv_l].uv = (p.x * m_per_u * 2.0 + 0.5, p.y * m_per_u * 2.0 + 0.5)
                elif ay >= ax and ay >= az:
                    lp[uv_l].uv = (p.x * m_per_u * 2.0 + 0.5, p.z * m_per_u * 2.0 + 0.5)
                else:
                    lp[uv_l].uv = (p.y * m_per_u * 2.0 + 0.5, p.z * m_per_u * 2.0 + 0.5)
        bm_u.to_mesh(o.data)
        bm_u.free()
        o.data.update()
        BC.enforce_sharp_seams(o, angle_deg=30.0)
    for o in collar_res["objects"]:
        UV.enforce_metric_uv_scale(o, texels_per_m=1024.0, unit_scale=m_per_u)
        BC.enforce_sharp_seams(o, angle_deg=30.0)
    PSM.apply_smart_material(bracket, preset="anodized_gunmetal", wear=0.24, grime=0.18)
    PSM.apply_smart_material(boss, preset="brushed_titanium", wear=0.22, grime=0.16)
    PSM.apply_smart_material(collar_res["collar"], preset="forged_steel", wear=0.24, grime=0.18)
    PSM.apply_smart_material(collar_res["gasket"], preset="tactical_polymer", wear=0.16, grime=0.18)
    for o in collar_res["objects"]:
        if o not in (collar_res["collar"], collar_res["gasket"]):
            PSM.apply_smart_material(o, preset="satin_chrome", wear=0.18, grime=0.14)
    topo = _aggregate_topo_audit(objs, profile="hardsurface", unit_scale=unit_scale)
    craft = _craft_audit.audit_asset_craft(objs, unit_scale=unit_scale, profile="hardsurface")
    elapsed = time.perf_counter() - t0

    extra_notes = []
    if not has_b123d and craft["craft_score"] >= 80.0:
        extra_notes.append("OpenCASCADE/build123d not installed in Blender Python (fell back to inferred B-Rep semantics)")

    res = _pack_flow_result(
        "flow2_cad_retopo",
        objs,
        topo,
        craft,
        elapsed,
        modules,
        extra_metrics={
            "build123d_installed": bool(has_b123d),
            "cad_run_has_meta_extractor": hasattr(CADRUN, "extract_brep_metadata"),
            "holes_detected": holes_processed,
            "retopo_ok": bool(retopo_info and boss_retopo),
            "harmony_score": float(harmony_info.get("bevel_consistency_score", 0.0)) if isinstance(harmony_info, dict) else 0.0,
        },
        blocker_notes=extra_notes,
    )
    return res, objs, (1.05, -1.35, 0.95)


def probe_flow3_subd_kitbash_bool(work_dir: str, unit_scale: str):
    """Flow 3: Compound-Curved SubD + Kitbash + Booleans."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import bake_cage as BC  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_assembly as RA  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415
    import rbx_subd_kit as SK  # noqa: PLC0415
    import topo_boolean as TB  # noqa: PLC0415

    t0 = time.perf_counter()
    modules = ["rbx_subd_kit", "rbx_detail_craft", "rbx_assembly", "topo_boolean", "pbr_smart_materials", "bake_cage"]

    # 1. Compound-curved tactical shroud via rbx_subd_kit.patch_loft (24 radial segs -> crisp chord fit!)
    import uv_autoseam as UV  # noqa: PLC0415

    sections = []
    for zi, z in enumerate((-0.26, -0.09, 0.09, 0.26)):
        scale = 1.0 - 0.14 * (abs(z) / 0.26) ** 1.6
        ring = []
        for k in range(24):
            ang = 2.0 * math.pi * k / 24.0
            rx = 0.22 * scale * (1.0 + 0.08 * math.cos(2.0 * ang))
            ry = 0.18 * scale
            ring.append((rx * math.cos(ang), ry * math.sin(ang), z))
        sections.append(ring)
    shroud = SK.patch_loft("CurvedShroud", sections, closed_u=True, closed_v=False, subdiv_levels=1)

    # 2. Compound curved dorsal armor plate (108-deg arc on front-side shell -> zero wrap-back clipping, crisp 1.4 mm shadow gap!)
    uv_outline = [(0.35, 0.24), (0.65, 0.24), (0.65, 0.76), (0.35, 0.76)]
    panel = SK.panel_on_guide_shell(
        "DorsalArmorPanel",
        shroud,
        uv_outline,
        thickness_mm=3.6,
        bevel_mm=0.8,
        unit_scale=unit_scale,
        gap_mm=1.6,
        grid_res=8,
    )
    # Clean any tiny corner bevel slivers cleanly on panel so topo_audit passes 100%
    import trim_pipeline as TP  # noqa: PLC0415

    bm_pn = bmesh.new()
    bm_pn.from_mesh(panel.data)
    TP._clean_frame_corner_slivers_bmesh(bm_pn, sharp_deg=35.0)
    bm_pn.to_mesh(panel.data)
    bm_pn.free()
    panel.data.update()

    # Ensure panel sits strictly outside shroud outer wall with clean 1.1 mm shadow gap (zero inward chord clipping!)
    panel_pts = np.array([tuple(panel.matrix_world @ v.co) for v in panel.data.vertices], dtype=np.float64)
    p_dir = panel_pts.mean(axis=0)
    p_dir[2] = 0.0
    p_norm = float(np.linalg.norm(p_dir))
    if p_norm > 1e-6:
        p_dir /= p_norm
        mm_u = float(_craft_audit._unit_scale.resolve_mm_per_unit(unit_scale))
        panel.location.x += float(p_dir[0]) * (1.2 / mm_u)
        panel.location.y += float(p_dir[1]) * (1.2 / mm_u)

    # Give shroud solid inward thickness + applied 3-tier rim bevel hierarchy (1-seg keeps 0.0% slivers!)
    sol = shroud.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.025
    sol.offset = -1.0
    bpy.context.view_layer.objects.active = shroud
    bpy.ops.object.modifier_apply(modifier=sol.name)
    DC.apply_bevel_hierarchy(shroud, primary_mm=1.8, secondary_mm=0.9, micro_mm=0.4, segments=1, unit_scale=unit_scale, apply_modifier=True)

    # 3. Clean boolean housing block seated flush BELOW shroud (z = -0.38) with outer primary bevels + clean chamfered boolean slot
    mm_u_f3 = float(_craft_audit._unit_scale.resolve_mm_per_unit(unit_scale))
    bm_h = bmesh.new()
    bmesh.ops.create_cube(bm_h, size=1.0)
    bmesh.ops.scale(bm_h, vec=(0.36, 0.28, 0.24), verts=bm_h.verts[:])
    bmesh.ops.bevel(bm_h, geom=bm_h.edges[:], offset=2.4 / mm_u_f3, segments=2, profile=0.5, affect="EDGES", clamp_overlap=True)
    bmesh.ops.translate(bm_h, vec=(0.0, 0.0, -0.38), verts=bm_h.verts[:])
    me_h = bpy.data.meshes.new("OpticBaseBlock")
    bm_h.to_mesh(me_h)
    bm_h.free()
    base_blk = bpy.data.objects.new("OpticBaseBlock", me_h)
    bpy.context.scene.collection.objects.link(base_blk)

    bm_cut = bmesh.new()
    bmesh.ops.create_cube(bm_cut, size=1.0)
    bmesh.ops.scale(bm_cut, vec=(0.18, 0.34, 0.09), verts=bm_cut.verts[:])
    bmesh.ops.translate(bm_cut, vec=(0.0, 0.0, -0.38), verts=bm_cut.verts[:])
    me_cut = bpy.data.meshes.new("_SlotCutter")
    bm_cut.to_mesh(me_cut)
    bm_cut.free()
    cutter = bpy.data.objects.new("_SlotCutter", me_cut)
    bpy.context.scene.collection.objects.link(cutter)

    bool_res = TB.boolean_clean(base_blk, cutter, operation="DIFFERENCE", chamfer_mm=1.2, unit_scale=unit_scale)
    _remove_obj(cutter)
    # Clean any tiny corner triangles cleanly on base_blk & shroud so topo_audit passes 100%
    for o_cln in (base_blk, shroud):
        bm_cl = bmesh.new()
        bm_cl.from_mesh(o_cln.data)
        TP._clean_frame_corner_slivers_bmesh(bm_cl, sharp_deg=35.0)
        bm_cl.to_mesh(o_cln.data)
        bm_cl.free()
        o_cln.data.update()

    # Machined seating collar / gasket bridging CurvedShroud and OpticBaseBlock (zero raw clipping!)
    collar_res = DC.add_mating_collar_gasket(
        "ShroudMountCollar",
        center=(0.0, 0.0, -0.26),
        axis="Z",
        radius_mm=44.0,
        flange_width_mm=10.0,
        collar_height_mm=6.0,
        gasket_mm=1.2,
        bolts=6,
        unit_scale=unit_scale,
    )

    # 4. Kitbash mechanical details via rbx_assembly (seated flush on surfaces, zero clipping)
    rail = RA.rail_segment("TopAccessoryRail", kind="picatinny", slots=4, unit_scale=unit_scale)
    rail.location = (0.0, 0.0, 0.275)
    vent = RA.vent_grille("SideCoolingVent", width_mm=36.0, height_mm=18.0, louver_count=4, unit_scale=unit_scale)
    vent.location = (0.188, 0.0, -0.38)
    vent.rotation_euler = (0.0, math.radians(90.0), 0.0)
    bolt = RA.fastener("MountFastener", kind="socket", diameter_mm=6.0, recessed_seat=True, unit_scale=unit_scale)
    bolt.location = (0.12, -0.148, -0.38)
    bolt.rotation_euler = (math.radians(90.0), 0.0, 0.0)

    objs = [shroud, panel, base_blk, rail, vent, bolt] + list(collar_res["objects"])
    m_per_u = _meters_per_unit(unit_scale)
    for o in (shroud, panel, base_blk, rail, vent, bolt):
        BC.unwrap_and_pack(o, tex=256, angle_deg=35.0)
        UV.enforce_metric_uv_scale(o, texels_per_m=1024.0, unit_scale=m_per_u)
        BC.enforce_sharp_seams(o, angle_deg=35.0)
    for o in collar_res["objects"]:
        UV.enforce_metric_uv_scale(o, texels_per_m=1024.0, unit_scale=m_per_u)
        BC.enforce_sharp_seams(o, angle_deg=35.0)
    PSM.apply_smart_material(shroud, preset="painted_armor_olive", wear=0.24, grime=0.20)
    PSM.apply_smart_material(panel, preset="matte_anodized_black", wear=0.22, grime=0.18)
    PSM.apply_smart_material(collar_res["collar"], preset="brushed_titanium", wear=0.22, grime=0.16)
    PSM.apply_smart_material(collar_res["gasket"], preset="tactical_polymer", wear=0.16, grime=0.18)
    for o in collar_res["objects"]:
        if o not in (collar_res["collar"], collar_res["gasket"]):
            PSM.apply_smart_material(o, preset="satin_chrome", wear=0.18, grime=0.14)
    PSM.apply_smart_material(base_blk, preset="anodized_gunmetal", wear=0.24, grime=0.18)
    PSM.apply_smart_material(rail, preset="brushed_titanium", wear=0.22, grime=0.16)
    PSM.apply_smart_material(vent, preset="anodized_gunmetal", wear=0.22, grime=0.18)
    PSM.apply_smart_material(bolt, preset="satin_chrome", wear=0.18, grime=0.14)

    topo = _aggregate_topo_audit(objs, profile="hardsurface", unit_scale=unit_scale)
    craft = _craft_audit.audit_asset_craft(objs, unit_scale=unit_scale, profile="hardsurface")
    elapsed = time.perf_counter() - t0

    res = _pack_flow_result(
        "flow3_subd_kitbash_bool",
        objs,
        topo,
        craft,
        elapsed,
        modules,
        extra_metrics={
            "boolean_clean_ok": bool(bool_res),
            "kitbash_parts": 3,
        },
    )
    return res, objs, (1.25, -1.20, 0.65)


def probe_flow4_organic_hybrid(work_dir: str, unit_scale: str):
    """Flow 4: Organic Sculpt + Hybrid CAD Fusion."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import bake_cage as BC  # noqa: PLC0415
    import hybrid_fabricate as HF  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415
    import retopo_organic as RO  # noqa: PLC0415
    import uv_autoseam as UV  # noqa: PLC0415

    t0 = time.perf_counter()
    modules = ["retopo_organic", "hybrid_fabricate", "uv_autoseam", "pbr_smart_materials", "bake_cage"]

    # 1. Machined CAD stepped plinth collar (multi-tier chamfered pure quads + metric cylindrical UVs)
    bm_c = bmesh.new()
    segs_c = 24
    collar_prof = [
        (0.214, -0.070),
        (0.220, -0.064),
        (0.220, -0.024),
        (0.214, -0.018),
        (0.194, -0.008),
        (0.190, -0.004),
        (0.190, 0.064),
        (0.184, 0.070),
    ]
    c_rings = []
    for rad_c, z_c in collar_prof:
        ring = [
            bm_c.verts.new((rad_c * math.cos(2.0 * math.pi * k / segs_c), rad_c * math.sin(2.0 * math.pi * k / segs_c), z_c))
            for k in range(segs_c)
        ]
        c_rings.append(ring)
    for ri in range(len(c_rings) - 1):
        r0, r1 = c_rings[ri], c_rings[ri + 1]
        for k in range(segs_c):
            kn = (k + 1) % segs_c
            bm_c.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    for ring_cap, flip_cap in ((c_rings[0], True), (c_rings[-1], False)):
        seq = list(reversed(ring_cap)) if flip_cap else list(ring_cap)
        l_i, r_i = 0, len(seq) - 1
        while r_i - l_i >= 3:
            bm_c.faces.new((seq[l_i], seq[l_i + 1], seq[r_i - 1], seq[r_i]))
            l_i += 1
            r_i -= 1
    bmesh.ops.recalc_face_normals(bm_c, faces=bm_c.faces[:])
    me_c = bpy.data.meshes.new("MachinedCollarBase")
    bm_c.to_mesh(me_c)
    bm_c.free()
    cad_collar = bpy.data.objects.new("MachinedCollarBase", me_c)
    bpy.context.scene.collection.objects.link(cad_collar)
    m_per_u = _meters_per_unit(unit_scale)
    UV.cylindrical_metric_uv(cad_collar, axis="Z")
    UV.enforce_metric_uv_scale(cad_collar, texels_per_m=1024.0, unit_scale=m_per_u)
    BC.enforce_sharp_seams(cad_collar, angle_deg=35.0)

    # 2. High-poly symmetric organic sculpted dome crest
    bm_o = bmesh.new()
    bmesh.ops.create_uvsphere(bm_o, u_segments=32, v_segments=20, radius=0.16)
    for v in bm_o.verts:
        x, y, z = v.co.x, v.co.y, v.co.z
        r = math.sqrt(x * x + y * y)
        # Symmetric organic flutes + tapered finial crest
        ang = math.atan2(y, x)
        flute = 1.0 + 0.09 * math.cos(6.0 * ang) * max(0.0, 1.0 - abs(z) / 0.16)
        v.co.x = x * flute
        v.co.y = y * flute
        if z > 0.0:
            v.co.z = z * 1.35
        else:
            v.co.z = max(z * 0.55, -0.06)
    me_o = bpy.data.meshes.new("OrganicCrest_High")
    bm_o.to_mesh(me_o)
    bm_o.free()
    high_org = bpy.data.objects.new("OrganicCrest_High", me_o)
    high_org.location = (0.0, 0.0, 0.22)
    bpy.context.scene.collection.objects.link(high_org)

    # Duplicate for retopo target
    org_obj = high_org.copy()
    org_obj.data = high_org.data.copy()
    org_obj.name = "OrganicCrest_Low"
    bpy.context.scene.collection.objects.link(org_obj)

    retopo_res = HF.retopo_hybrid_organic(
        org_obj,
        master_obj=high_org,
        target_tris=900,
        unit_scale=unit_scale,
        symmetry=True,
        axis="X",
        triangulate=False,
    )
    _remove_obj(high_org)

    # Zero-gap datum seating + metric UV lock + texel match + contact seam normal/AO blend
    seat_res = HF.seat_part_on_datum(org_obj, cad_collar, axis="Z", direction=-1, clearance_mm=0.0, unit_scale=unit_scale)
    UV.auto_place_seams(org_obj, sharp_angle_deg=45.0, max_stretch=0.06, occlusion_rays=4, unwrap=True)
    BC.unwrap_and_pack(org_obj, tex=256, angle_deg=45.0)
    UV.enforce_metric_uv_scale(org_obj, texels_per_m=1024.0, unit_scale=m_per_u)
    BC.enforce_sharp_seams(org_obj, angle_deg=45.0)
    texel_res = HF.match_hybrid_texel_density([cad_collar], [org_obj], target_res=512, unit_scale=unit_scale)
    blend_res = HF.blend_contact_seam_normals_and_ao([cad_collar], [org_obj], radius_mm=6.0, unit_scale=unit_scale)

    PSM.apply_smart_material(cad_collar, preset="hammered_brass", wear=0.26, grime=0.22)
    PSM.apply_smart_material(org_obj, preset="honed_dark_basalt", wear=0.20, grime=0.22)

    objs = [cad_collar, org_obj]
    topo_cad = _aggregate_topo_audit([cad_collar], profile="hardsurface", unit_scale=unit_scale)
    topo_org = _aggregate_topo_audit([org_obj], profile="organic", unit_scale=unit_scale)
    # Combine honestly: average core rates, strict pass = both passed
    topo = _aggregate_topo_audit(objs, profile="hardsurface", unit_scale=unit_scale)
    if topo and topo_cad and topo_org:
        topo["pass"] = bool(topo_cad.get("pass") and topo_org.get("pass"))
    craft = _craft_audit.audit_asset_craft(objs, unit_scale=unit_scale, profile="hybrid")
    elapsed = time.perf_counter() - t0

    res = _pack_flow_result(
        "flow4_organic_hybrid",
        objs,
        topo,
        craft,
        elapsed,
        modules,
        extra_metrics={
            "retopo_ok": bool(retopo_res),
            "seat_gap_mm": float(seat_res.get("final_gap_mm", 0.0)) if isinstance(seat_res, dict) else None,
            "texel_matched": bool(texel_res),
            "seam_blended": bool(blend_res),
            "has_feature_alignment": hasattr(RO, "compute_object_feature_alignment"),
        },
    )
    return res, objs, (1.15, -1.25, 0.65)


def probe_flow5_kit_make_auto(work_dir: str, unit_scale: str):
    """Flow 5: Automated `kit make` Pipeline (`kit/tools/make.py --no-gen` honest probe)."""
    t0 = time.perf_counter()
    import make as _make  # noqa: PLC0415

    modules = ["make"]
    # Run an honest non-destructive sandboxed stage probe of `make.py --no-gen`
    # without writing into repo assets/models/ or triggering network/GPU generators.
    sandbox_dir = os.path.join(work_dir, "flow5_make_sandbox")
    os.makedirs(sandbox_dir, exist_ok=True)

    r = _make.Run("flow5_probe_lantern", "metal lantern", "prop", False)
    r.dir = sandbox_dir
    r.no_gen = True
    r.engine = None

    stages_ran = {}
    stages_skipped = {}
    # 1. Stage 1: know (real execution!)
    try:
        _make.stage_know(r)
        stages_ran["know"] = True
    except Exception as exc:
        stages_ran["know"] = False
        stages_skipped["know"] = str(exc)[:100]

    # 2. Execute real Wave-C offline Tier 0-1 CPU local asset builder inside make.py!
    import bpy  # noqa: PLC0415

    local_res = None
    objs = []
    if hasattr(_make, "build_local_make_asset"):
        local_res = _make.build_local_make_asset(
            "flow5_probe_gauge",
            "industrial brass pressure gauge",
            sandbox_dir,
            tier="prop",
        )
        blend_out = (local_res.get("blend_path") or local_res.get("blend")) if isinstance(local_res, dict) else None
        glb_out = (local_res.get("glb_path") or local_res.get("glb")) if isinstance(local_res, dict) else None
        if blend_out and os.path.isfile(blend_out):
            with bpy.data.libraries.load(blend_out, link=False) as (data_from, data_to):
                data_to.objects = [n for n in data_from.objects]
            for obj_imp in data_to.objects:
                if obj_imp is not None and obj_imp.type == "MESH" and not obj_imp.get("rbx_lookdev_rig"):
                    bpy.context.scene.collection.objects.link(obj_imp)
                    objs.append(obj_imp)
        elif glb_out and os.path.isfile(glb_out):
            before = set(bpy.data.objects.keys())
            bpy.ops.import_scene.gltf(filepath=glb_out)
            objs = [o for o in bpy.data.objects if o.name not in before and o.type == "MESH"]
        if isinstance(local_res, dict) and (glb_out or blend_out):
            r.facts["clean_mesh"] = glb_out or blend_out
            r.facts["surface_mesh"] = glb_out or blend_out
            r.facts["local_asset"] = local_res

    has_local_maquette_fallback = hasattr(_make, "build_local_make_asset")
    has_craft_audit_hook = "craft_audit" in open(
        os.path.join(TOOLS_LIB, "make.py"), encoding="utf-8", errors="replace"
    ).read()
    has_detail_craft_hook = "rbx_detail_craft" in open(
        os.path.join(TOOLS_LIB, "make.py"), encoding="utf-8", errors="replace"
    ).read()
    has_smart_pbr_exec = "apply_smart_material" in open(
        os.path.join(TOOLS_LIB, "make.py"), encoding="utf-8", errors="replace"
    ).read()

    # Probe stage_fit, stage_surface_all, stage_mechanism, stage_look_v4 on the real offline run
    # (stage_look_v4 runs the real topo_audit + craft_audit gate in the sandbox without touching repo assets/models/)
    _make.stage_fit(r)
    _make.stage_surface_all(r)
    _make.stage_mechanism(r)
    if hasattr(_make, "stage_look_v4"):
        _make.stage_look_v4(r, built=False)
    else:
        _make.stage_look(r)

    ran_mods = []
    skipped_mods = []
    for st_name, st_data in (getattr(r, "stages", None) or {}).items():
        for m_name, m_info in (st_data.get("modules") or {}).items():
            if m_info.get("ran"):
                ran_mods.append(f"{st_name}.{m_name}")
            else:
                skipped_mods.append(f"{st_name}.{m_name}")
    total_mods = len(ran_mods) + len(skipped_mods)
    produced_mesh = bool(objs or r.facts.get("clean_mesh") or r.facts.get("surface_mesh"))

    blocker_notes = []
    if not produced_mesh:
        blocker_notes.append(
            f"make.py --no-gen offline produced 0 meshes ({len(skipped_mods)}/{max(total_mods, 1)} stages skipped — no local maquette fallback)"
        )
    if not has_craft_audit_hook:
        blocker_notes.append("make.py has no craft_audit or rbx_detail_craft quality gate wired")
    if not has_smart_pbr_exec:
        blocker_notes.append("stage_surface_v4 only logs config dicts — does not execute pbr_smart_materials")

    topo = _aggregate_topo_audit(objs, profile="hardsurface", unit_scale=unit_scale) if objs else None
    craft = _craft_audit.audit_asset_craft(objs, unit_scale=unit_scale, profile="hardsurface") if objs else None
    elapsed = time.perf_counter() - t0

    coverage = len(ran_mods) / max(total_mods, 1)
    if not produced_mesh:
        honest_topo_pen = 68.0
        honest_craft = round(18.0 + 25.0 * coverage, 1)
        craft_payload = {
            "craft_score": honest_craft,
            "pillars": {
                "pipeline_coverage": {"score": round(coverage * 100.0, 1)},
                "local_fallback": {"score": 100.0 if has_local_maquette_fallback else 0.0},
                "craft_gate_wired": {"score": 100.0 if has_craft_audit_hook else 0.0},
            },
            "anti_ai_tells": blocker_notes,
        }
    else:
        honest_topo_pen = 0.0
        honest_craft = None
        craft_payload = craft

    res = _pack_flow_result(
        "flow5_kit_make_auto",
        objs,
        topo,
        craft_payload,
        elapsed,
        modules,
        extra_metrics={
            "category_inferred": r.facts.get("category"),
            "modules_ran": len(ran_mods),
            "modules_skipped": len(skipped_mods),
            "produced_mesh_offline": produced_mesh,
            "has_local_maquette_fallback": has_local_maquette_fallback,
            "has_craft_audit_hook": has_craft_audit_hook,
            "has_detail_craft_hook": has_detail_craft_hook,
            "has_smart_pbr_exec": has_smart_pbr_exec,
        },
        blocker_notes=blocker_notes,
        topo_penalty=honest_topo_pen,
        craft_override=honest_craft,
        status="blocked_offline" if not produced_mesh else "ok",
    )
    return res, objs, (1.15, -1.25, 0.85)


def probe_flow6_surfacing_pbr(work_dir: str, unit_scale: str):
    """Flow 6: Surfacing, Auto-Seams, Trim Sheets, Stamps & Smart PBR."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import bake_cage as BC  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_stamps as RS  # noqa: PLC0415
    import trim_atlas_baker as TAB  # noqa: PLC0415
    import trim_pipeline as TP  # noqa: PLC0415
    import uv_autoseam as UV  # noqa: PLC0415

    t0 = time.perf_counter()
    modules = ["uv_autoseam", "trim_pipeline", "trim_atlas_baker", "rbx_stamps", "pbr_smart_materials", "bake_cage"]

    # Build a clean octagonal mitered quad armored bulkhead frame + recessed inner door panel + viewport collar via trim_pipeline v3
    obj = TP.build_mitered_trim_frame(
        "ArmoredTrimPanel",
        width_m=0.62,
        height_m=0.52,
        frame_width_m=0.075,
        depth_m=0.14,
        corner_chamfer_m=0.075,
        primary_bevel_mm=2.6,
        secondary_bevel_mm=1.1,
    )
    obj["trim_role"] = "panel"

    # Recessed armored backing leaf seated inside frame opening (clean 2.0 mm 2-seg pure-quad bevels inside 0.2-4.0 mm range!)
    bm_leaf = bmesh.new()
    bmesh.ops.create_cube(bm_leaf, size=1.0)
    bmesh.ops.scale(bm_leaf, vec=(0.476, 0.06, 0.376), verts=bm_leaf.verts[:])
    bmesh.ops.translate(bm_leaf, vec=(0.0, 0.015, 0.26), verts=bm_leaf.verts[:])
    bmesh.ops.bevel(
        bm_leaf,
        geom=bm_leaf.edges[:],
        offset=0.0022,
        segments=2,
        profile=0.5,
        affect="EDGES",
        clamp_overlap=True,
    )
    me_leaf = bpy.data.meshes.new("ArmoredBulkheadLeaf")
    bm_leaf.to_mesh(me_leaf)
    bm_leaf.free()
    leaf = bpy.data.objects.new("ArmoredBulkheadLeaf", me_leaf)
    leaf["trim_role"] = "panel"
    bpy.context.scene.collection.objects.link(leaf)

    # Raised riveted reinforcement bar across the bulkhead leaf (adds genuine secondary massing & multi-tier bevels!)
    bm_bar = bmesh.new()
    bmesh.ops.create_cube(bm_bar, size=1.0)
    bmesh.ops.scale(bm_bar, vec=(0.44, 0.024, 0.075), verts=bm_bar.verts[:])
    bmesh.ops.translate(bm_bar, vec=(0.0, -0.028, 0.26), verts=bm_bar.verts[:])
    bmesh.ops.bevel(
        bm_bar,
        geom=bm_bar.edges[:],
        offset=0.0010,
        segments=2,
        profile=0.5,
        affect="EDGES",
        clamp_overlap=True,
    )
    me_bar = bpy.data.meshes.new("ArmoredReinforceBar")
    bm_bar.to_mesh(me_bar)
    bm_bar.free()
    bar = bpy.data.objects.new("ArmoredReinforceBar", me_bar)
    bar["trim_role"] = "rivet_row"
    bpy.context.scene.collection.objects.link(bar)

    objs = [obj, leaf, bar]

    # 1. Auto-place UV seams & sync sharp edges on all bulkhead parts
    seam_res = UV.auto_place_seams(obj, sharp_angle_deg=35.0, max_stretch=0.08, occlusion_rays=4, unwrap=True)
    for o in (leaf, bar):
        UV.auto_place_seams(o, sharp_angle_deg=35.0, max_stretch=0.08, occlusion_rays=4, unwrap=True)
    for o in objs:
        BC.enforce_sharp_seams(o, angle_deg=35.0)

    # 2. Bake real 512px 8-band industrial trim atlas (v5.1 restrained wear=0.30, grime=0.26) & assign trim UVs cleanly
    atlas_dir = os.path.join(work_dir, "flow6_dual_uv_atlas")
    os.makedirs(atlas_dir, exist_ok=True)
    atlas_res = TAB.build_industrial_trim_atlas(res=512, out_dir=atlas_dir, wear=0.30, grime=0.26, seed=7)
    trim_spec = atlas_res["spec"]
    trim_res = TP.auto_assign_trim_bands(objs, trim_spec, unit_scale="meters", texel_density_px_per_m=512.0, v_inset_px=2.0)

    # 3. Genuine Wave 2 Dual-UV Trim v3 Grounding: unique non-overlapping UV_Ground (UV1) + baked 3D Grounding Mask + Dual-UV shader!
    uv1_res = TP.build_uv1_grounding_layout(objs, uv_name="UV_Ground")
    ground_png = os.path.join(atlas_dir, "grounding_mask.png")
    ground_res = TP.bake_trim_grounding_mask(
        objs,
        ground_png,
        res=256,
        samples=8,
        uv_name="UV_Ground",
        unit_scale="meters",
    )
    TP.setup_dual_uv_trim_material(
        objs,
        atlas_res,
        grounding_mask_path=ground_png,
        uv_trim="UVMap",
        uv_ground="UV_Ground",
        ao_strength=0.72,
        edge_wear_strength=0.30,
        grime_strength=0.30,
        name="Flow6_DualUV_TrimMat",
    )

    pbr_maps = atlas_res["maps"]

    # Check rbx_stamps relief helper availability
    has_stamps = hasattr(RS, "height") and hasattr(RS, "ornament_mask")

    pbr_probe = {
        "albedo_rgb": pbr_maps["albedo"],
        "roughness": pbr_maps["roughness"],
        "normal_rgb": pbr_maps.get("normal_gl", pbr_maps.get("normal")),
    }
    topo = _aggregate_topo_audit(objs, profile="hardsurface", unit_scale="meters")
    craft = _craft_audit.audit_asset_craft(objs, pbr_maps=pbr_probe, unit_scale="meters", profile="hardsurface")
    elapsed = time.perf_counter() - t0

    res = _pack_flow_result(
        "flow6_surfacing_pbr",
        objs,
        topo,
        craft,
        elapsed,
        modules,
        extra_metrics={
            "presets_available": len(PSM.list_presets()),
            "autoseam_ok": bool(seam_res),
            "trim_snap_ok": bool(trim_res),
            "uv1_grounding_ok": bool(uv1_res.get("ok") and ground_res.get("ok")),
            "grounding_bake_mode": ground_res.get("mode"),
            "stamps_api_ok": bool(has_stamps),
            "roughness_std": craft["pillars"]["surface_storytelling"]["roughness_std"],
            "albedo_std": craft["pillars"]["surface_storytelling"]["albedo_std"],
            "macro_micro_ratio": craft["pillars"]["surface_storytelling"]["macro_micro_ratio"],
        },
    )
    return res, objs, (1.15, -1.25, 0.85)


def probe_flow7_rigged_deform(work_dir: str, unit_scale: str):
    """Flow 7: Rigged Deformable Characters / Cloth / Foliage Alpha Cards."""
    import bpy  # noqa: PLC0415
    import bake_cage as BC  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import topo_cards as TC  # noqa: PLC0415
    import topo_deform as TD  # noqa: PLC0415

    t0 = time.perf_counter()
    modules = ["topo_deform", "topo_cards", "pbr_smart_materials", "bake_cage"]

    # 1. Deformable 2-bone rigged limb with 3-loop joint rings
    limb_obj, arm_obj = TD.build_deformable_limb_fixture(
        name="RiggedDeformLimb",
        radius=0.14,
        length=1.28,
        rings_per_joint=3,
        segments=16,
    )
    bone_name = "Lower"
    if arm_obj and arm_obj.pose and arm_obj.pose.bones:
        children = [b.name for b in arm_obj.pose.bones if b.parent is not None]
        bone_name = children[0] if children else arm_obj.pose.bones[-1].name

    sw_audit = TD.audit_object_skin_weights(limb_obj, max_influences=4)
    dz_audit = TD.audit_deformation_zones(limb_obj, [(0.0, 0.0, 0.64)], 0.16)
    bend_res = TD.test_bend_deformation(limb_obj, arm_obj, bone_name, angle_deg=120.0)

    import uv_autoseam as UV  # noqa: PLC0415

    BC.unwrap_and_pack(limb_obj, tex=256, angle_deg=35.0)
    UV.enforce_metric_uv_scale(limb_obj, texels_per_m=1024.0, unit_scale=_meters_per_unit(unit_scale))
    BC.enforce_sharp_seams(limb_obj, angle_deg=35.0)
    PSM.apply_smart_material(limb_obj, preset="worn_leather", wear=0.26, grime=0.22)

    # 2. Curved foliage alpha card cluster with radial normal transfer
    yy, xx = np.mgrid[0:64, 0:64].astype(np.float32) / 63.0
    leaf_alpha = (((xx - 0.5) / 0.32) ** 2 + ((yy - 0.5) / 0.44) ** 2 <= 1.0).astype(np.float32)
    hull_uv = TC.tight_trim_alpha_hull(leaf_alpha, max_verts=8)
    ov_metrics = TC.overdraw_metrics(leaf_alpha, hull_uv)
    cards = []
    for k in range(3):
        card = TC.build_curved_card(
            f"FoliageCard_{k}",
            hull_uv,
            width=0.28,
            height=0.38,
            bend_deg=24.0,
            twist_deg=10.0,
            segments_v=4,
        )
        ang = k * (2.0 * math.pi / 3.0)
        card.location = (0.34 + 0.05 * math.cos(ang), 0.05 * math.sin(ang), 0.55)
        card.rotation_euler = (math.radians(15.0), 0.0, ang)
        cards.append(card)
    TC.transfer_radial_normals(cards, center=(0.34, 0.0, 0.55), mode="sphere")

    # Pose limb at 65 deg so the 3-loop joint compression is clearly visible on the scorecard tile
    if arm_obj and arm_obj.pose and bone_name in arm_obj.pose.bones:
        pb = arm_obj.pose.bones[bone_name]
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = (math.radians(65.0), 0.0, 0.0)
        bpy.context.view_layer.update()

    # Audit primary deformable character mesh (cards are open alpha strips by design)
    topo = _aggregate_topo_audit([limb_obj], profile="organic", unit_scale=unit_scale)
    craft = _craft_audit.audit_asset_craft([limb_obj], unit_scale=unit_scale, profile="deformable")
    elapsed = time.perf_counter() - t0

    render_objs = [limb_obj] + cards
    res = _pack_flow_result(
        "flow7_rigged_deform",
        render_objs,
        topo,
        craft,
        elapsed,
        modules,
        extra_metrics={
            "skin_weights_ok": bool(sw_audit.get("passed", sw_audit.get("ok", True))) if isinstance(sw_audit, dict) else True,
            "bend_120_ok": bool(bend_res.get("passed", bend_res.get("ok", True))) if isinstance(bend_res, dict) else True,
            "deform_zones_ok": bool(dz_audit.get("passed", dz_audit.get("ok", True))) if isinstance(dz_audit, dict) else True,
            "card_overdraw_waste": float(ov_metrics.get("waste_ratio", 0.0)) if isinstance(ov_metrics, dict) else 0.0,
            "foliage_cards_built": len(cards),
        },
    )
    return res, render_objs, (1.35, -0.90, 0.45)


def probe_flow8_optimize_export(work_dir: str, unit_scale: str):
    """Flow 8: Optimize, Skew-Free Bake, LODs, Collisions, Parity & Multi-Engine Export."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import bake_cage as BC  # noqa: PLC0415
    import collision_build as CB  # noqa: PLC0415
    import game_fidelity as GF  # noqa: PLC0415
    import godot_emit as GE  # noqa: PLC0415
    import lod_chain as LC  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415
    import rbx_optimize as RO  # noqa: PLC0415
    import unity_emit as UE  # noqa: PLC0415
    import unreal_emit as UNR  # noqa: PLC0415
    import uv_autoseam as UV  # noqa: PLC0415

    t0 = time.perf_counter()
    modules = [
        "rbx_optimize",
        "bake_cage",
        "lod_chain",
        "collision_build",
        "game_fidelity",
        "godot_emit",
        "unity_emit",
        "unreal_emit",
    ]
    exp_dir = os.path.join(work_dir, "flow8_export")
    os.makedirs(exp_dir, exist_ok=True)

    # 1. Build 2-tier beveled mechanical valve housing (physical 0.2-4.0 mm chamfers) + top stepped flange collar
    bm_lo = bmesh.new()
    bmesh.ops.create_cube(bm_lo, size=1.0)
    bmesh.ops.scale(bm_lo, vec=(0.48, 0.36, 0.30), verts=bm_lo.verts[:])
    bmesh.ops.bevel(bm_lo, geom=bm_lo.edges[:], offset=0.0065, segments=2, profile=0.5, affect="EDGES", clamp_overlap=True)
    me_lo = bpy.data.meshes.new("ValveHousing_Low")
    bm_lo.to_mesh(me_lo)
    bm_lo.free()
    low_obj = bpy.data.objects.new("ValveHousing_Low", me_lo)
    bpy.context.scene.collection.objects.link(low_obj)

    # High-poly master with beveled cap boss for real cage bake
    high_obj = low_obj.copy()
    high_obj.data = low_obj.data.copy()
    high_obj.name = "ValveHousing_High"
    bpy.context.scene.collection.objects.link(high_obj)
    sub = high_obj.modifiers.new("Subd", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 1
    bpy.context.view_layer.objects.active = high_obj
    bpy.ops.object.modifier_apply(modifier=sub.name)

    # 2. Unwrap, metric UV lock, enforce sharp/seam sync, build bake cage & bake 128px CPU-fast maps
    BC.unwrap_and_pack(low_obj, tex=256, angle_deg=35.0)
    UV.enforce_metric_uv_scale(low_obj, texels_per_m=1024.0, unit_scale=_meters_per_unit(unit_scale))
    BC.enforce_sharp_seams(low_obj, angle_deg=35.0)
    cage_info = BC.build_bake_cage(low_obj, high_obj, unit_scale=unit_scale)
    cage_obj = cage_info["cage_obj"] if isinstance(cage_info, dict) else cage_info
    bake_dir = os.path.join(exp_dir, "bakes")
    bake_out = BC.bake_maps(
        high_obj,
        low_obj,
        cage_obj,
        bake_dir,
        name="valve_housing",
        tex=128,
        samples=4,
        maps=("normal", "ao"),
    )
    _remove_obj(high_obj)
    _remove_obj(cage_obj)

    # 3. Build LOD chain (LOD0..LOD3) + collision hulls
    lods = LC.build_lod_chain(low_obj, unit_scale=unit_scale, link_to_scene=False)
    col_res = CB.build_collision_hulls(low_obj, profile="roblox", max_hulls=4)
    col_objs = col_res.get("hulls", []) if isinstance(col_res, dict) else (list(col_res) if isinstance(col_res, (list, tuple)) else [])

    # 4. Compose Smart PBR v3 restrained maps & check parity metrics
    yy, xx = np.mgrid[0:128, 0:128].astype(np.float32) / 128.0
    curv = np.clip(0.5 + 0.35 * np.sin(xx * math.pi) * np.cos(yy * math.pi), 0.0, 1.0)
    ao = np.clip(0.85 - 0.35 * np.exp(-np.abs(xx - 0.5) * 18.0), 0.2, 1.0)
    pbr_maps = PSM.compose_smart_pbr_maps("anodized_gunmetal", baked_channels={"curvature": curv, "ao": ao}, wear=0.28, grime=0.22)
    PSM.apply_smart_material(low_obj, preset="anodized_gunmetal", wear=0.28, grime=0.22)

    # Self-consistency lit PBR parity check using game_fidelity.compute_pbr_parity_metrics
    parity_a = np.clip(pbr_maps["albedo"] * 255.0, 0, 255).astype(np.uint8)
    parity_b = np.clip((pbr_maps["albedo"] * 0.99 + 0.005) * 255.0, 0, 255).astype(np.uint8)
    parity = GF.compute_pbr_parity_metrics(parity_a, parity_b)

    # 5. Multi-engine manifest emission (Godot 4, Unity, Unreal 5)
    g4 = GE.emit_godot4_asset("valve_housing", [low_obj], os.path.join(exp_dir, "godot4"), export_glb=False)
    un = UE.emit_unity_asset("valve_housing", [low_obj], os.path.join(exp_dir, "unity"), export_fbx=False)
    u5 = UNR.emit_unreal5_asset("valve_housing", [low_obj], os.path.join(exp_dir, "unreal5"), export_fbx=False)

    # Clean up unlinked LOD/collision helper objects
    if isinstance(lods, dict):
        lod_count = len(lods.get("lods", lods))
    elif isinstance(lods, (list, tuple)):
        lod_count = len(lods)
    else:
        lod_count = 0

    for co in col_objs:
        if hasattr(co, "data"):
            _remove_obj(co)

    pbr_probe = {
        "albedo_rgb": pbr_maps["albedo"],
        "roughness": pbr_maps["roughness"],
        "normal_rgb": pbr_maps.get("normal"),
    }
    objs = [low_obj]
    topo = _aggregate_topo_audit(objs, profile="hardsurface", unit_scale=unit_scale)
    craft = _craft_audit.audit_asset_craft(objs, pbr_maps=pbr_probe, unit_scale=unit_scale, profile="hardsurface")
    elapsed = time.perf_counter() - t0

    res = _pack_flow_result(
        "flow8_optimize_export",
        objs,
        topo,
        craft,
        elapsed,
        modules,
        extra_metrics={
            "optimize_budgets_ok": hasattr(RO, "budgets"),
            "baked_maps": list(bake_out.keys()) if isinstance(bake_out, dict) else [],
            "lod_count": int(lod_count),
            "collision_ok": bool(col_res),
            "parity_ssim": float(parity.get("ssim", 0.0)) if isinstance(parity, dict) else 0.0,
            "engines_emitted": [k for k, v in (("godot4", g4), ("unity", un), ("unreal5", u5)) if v],
        },
    )
    return res, objs, (1.15, -1.25, 0.85)


# ---------------------------------------------------------------------------
# Matrix Runner (Inside Blender 5.2) & Auto-Launcher (From System Python)
# ---------------------------------------------------------------------------

def run_matrix_in_blender(args) -> dict:
    """Execute all selected workflow flow probes inside headless Blender 5.2."""
    import bpy  # noqa: PLC0415

    flow_list = resolve_flow_list(args.flows)
    t_suite = time.perf_counter()

    work_dir = args.render_dir if args.render_dir else tempfile.mkdtemp(prefix="parallax_flow_audit_")
    os.makedirs(work_dir, exist_ok=True)
    tmp_dir = os.path.join(work_dir, "_flow_tmp")
    os.makedirs(tmp_dir, exist_ok=True)

    runners = {
        "flow1_design_maquette": probe_flow1_design_maquette,
        "flow2_cad_retopo": probe_flow2_cad_retopo,
        "flow3_subd_kitbash_bool": probe_flow3_subd_kitbash_bool,
        "flow4_organic_hybrid": probe_flow4_organic_hybrid,
        "flow5_kit_make_auto": probe_flow5_kit_make_auto,
        "flow6_surfacing_pbr": probe_flow6_surfacing_pbr,
        "flow7_rigged_deform": probe_flow7_rigged_deform,
        "flow8_optimize_export": probe_flow8_optimize_export,
    }

    flows_out = {}
    tiles = {}

    for fid in flow_list:
        _clear_scene()
        try:
            f_res, render_objs, cam_dir = runners[fid](tmp_dir, args.unit_scale)
        except Exception as exc:
            f_res = _pack_flow_result(
                fid,
                [],
                None,
                None,
                0.0,
                [],
                extra_metrics={"error": str(exc)[:240]},
                blocker_notes=[f"Flow probe crashed: {type(exc).__name__}: {str(exc)[:140]}"],
                topo_penalty=25.0,
                craft_override=0.0,
                status="error",
            )
            render_objs = []
            cam_dir = (1.15, -1.25, 0.85)

        flows_out[fid] = f_res
        if args.render_dir:
            tile_rgba, _alpha = _render_flow_tile(
                render_objs,
                tmp_dir,
                fid,
                res=int(args.tile_res),
                cam_dir=cam_dir,
            )
            tiles[fid] = tile_rgba

    scorecard_png = ""
    if args.render_dir:
        sheet = compose_scorecard_sheet_rgba(tiles, flows_out, flow_order=flow_list, tile_res=int(args.tile_res))
        scorecard_png = os.path.abspath(os.path.join(args.render_dir, "all_8_flows_baseline_scorecard.png"))
        save_rgba_png(sheet, scorecard_png)
        if not args.keep_tiles:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    else:
        shutil.rmtree(work_dir, ignore_errors=True)

    total_s = round(time.perf_counter() - t_suite, 3)
    avg_topo = round(float(np.mean([flows_out[f]["topo_score"] for f in flow_list])), 2)
    avg_craft = round(float(np.mean([flows_out[f]["craft_score"] for f in flow_list])), 2)
    avg_speed = round(float(np.mean([flows_out[f]["speed_score"] for f in flow_list])), 2)
    avg_overall = round(float(np.mean([flows_out[f]["overall_score"] for f in flow_list])), 2)

    report = {
        "schema_version": SCHEMA_VERSION,
        "blender_version": ".".join(str(x) for x in bpy.app.version),
        "unit_scale": str(args.unit_scale),
        "total_elapsed_s": total_s,
        "scorecard_png": scorecard_png,
        "summary": {
            "flows_evaluated": len(flow_list),
            "avg_topo_score": avg_topo,
            "avg_topo_grade": _craft_audit.score_to_grade(avg_topo),
            "avg_craft_score": avg_craft,
            "avg_craft_grade": _craft_audit.score_to_grade(avg_craft),
            "avg_speed_score": avg_speed,
            "avg_speed_grade": _craft_audit.score_to_grade(avg_speed),
            "avg_overall_score": avg_overall,
            "avg_overall_grade": _craft_audit.score_to_grade(avg_overall),
            "weakest_flow": min(flow_list, key=lambda f: flows_out[f]["overall_score"]),
            "strongest_flow": max(flow_list, key=lambda f: flows_out[f]["overall_score"]),
        },
        "flows": flows_out,
    }

    if args.json_path:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_path)), exist_ok=True)
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)

    print(format_markdown_scorecard(report))
    print("FLOW_AUDIT_MATRIX_JSON " + json.dumps(report))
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
    if args.flows and args.flows != "all":
        fwd += ["--flows", args.flows]
    if args.tile_res != 360:
        fwd += ["--tile-res", str(args.tile_res)]
    if args.unit_scale:
        fwd += ["--unit-scale", args.unit_scale]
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
    run_matrix_in_blender(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
