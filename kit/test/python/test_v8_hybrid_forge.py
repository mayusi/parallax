"""test_v8_hybrid_forge.py — Parallax 3D v8.0 Honest Craft Gates, Weapon Sub-Assembly Rigging & CPU CAD Tests.

Verifies all v8.0 Components 2, 3 & 4 on Tier 0-1 CPU (pure-Python + Blender 5.2 + build123d):
  1. Honest Anti-Brick Craft Gate (`craft_audit.audit_anti_brick_craft`):
     - Catches flat-slab wedge/plank ergonomic parts (`grip`, `handle`, `pistol_grip`, `stock`, `handguard`, `hilt`, `foregrip`)
       and excessive unmerged part fragmentation (`> 40` loose parts, e.g. 120 parts) -> refuses `B+`!
     - Passes contoured multi-station superellipse grips & consolidated <= 8-part assemblies cleanly.
  2. Reference Silhouette IoU Gate (`craft_audit.audit_reference_silhouette`):
     - Pure-NumPy/zlib PNG cutout reader (works in Blender 5.2 Python 3.13 with NO PIL!).
     - Matching orthographic silhouette scores `IoU >= 0.85` PASS.
     - Mismatched brick silhouette (`IoU < 0.55`) hard-capped `<= 50.0 (D)`; moderate drift (`< 0.72`) capped `<= 62.0 (C)`.
  3. Weapon Animation Sub-Assembly Consolidation & Roblox `.rbxmx` Rigging (`roblox_emit`):
     - `consolidate_weapon_subassemblies` collapses 115 loose weapon parts (including bolts/screws/rail-teeth)
       into `<= 8` clean riggable animation sub-assemblies (`Receiver_Frame`, `Barrel_Muzzle`,
       `Magazine_Ammo`, `Bolt_Slide_Action`, `Cylinder_Drum`, `Hammer_Trigger`, `Optic_Sight`, `Stock_Grip`).
     - `emit_roblox_rbxmx` automatically emits valid `<roblox version="4">` XML with `Motor6D` joints &
       `Attachment` pivots connecting moving sub-assemblies to `Receiver_Frame`.
     - Live Blender 5.2 `join_weapon_subassemblies_blender` + `emit_roblox_asset(..., consolidate_weapon=True)`.
  4. Live `build123d` CPU CAD (`cad_parts.loft_sections` + `cad_parts.screw` + `cad_parts.pin`):
     - Builds a valid watertight ergonomic superellipse grip + ISO socket screw + chamfered dowel pin on CPU in `< 10s`,
       and verifies the tessellated superellipse grip passes `audit_anti_brick_craft`!
"""

from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
KIT_DIR = os.path.join(ROOT, "kit")
BLENDER_DIR = os.path.join(KIT_DIR, "blender")
CORE_DIR = os.path.join(KIT_DIR, "core")
ENGINES_DIR = os.path.join(KIT_DIR, "engines")
TOOLS_DIR = os.path.join(KIT_DIR, "tools")

for _p in (KIT_DIR, BLENDER_DIR, CORE_DIR, ENGINES_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import craft_audit as CA  # noqa: E402
import godot_emit as GDT  # noqa: E402
import roblox_emit as RBX  # noqa: E402
import weapon_forge as WF  # noqa: E402
from blender_path import find_blender  # noqa: E402

BLENDER = find_blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
CAD_PYTHON = os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit", "envs", "cad", "Scripts", "python.exe")


# ---------------------------------------------------------------------------
# Pure-NumPy Synthetic Fixtures
# ---------------------------------------------------------------------------

def _make_chamfered_box(cx=0.0, cy=0.0, cz=0.0, sx=0.4, sy=0.2, sz=0.2, bev=0.005):
    """Chamfered 6-direction flat-slab box (catches bevel-only bypasses!)."""
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    b = min(bev, hx * 0.2, hy * 0.2, hz * 0.2)
    ix, iy, iz = hx - b, hy - b, hz - b
    verts = []
    faces = []

    def _add_quad(pts4):
        base = len(verts)
        verts.extend(pts4)
        faces.append((base, base + 1, base + 2, base + 3))
        return (base, base + 1, base + 2, base + 3)

    pz = _add_quad([(-ix, -iy, hz), (ix, -iy, hz), (ix, iy, hz), (-ix, iy, hz)])
    nz = _add_quad([(-ix, iy, -hz), (ix, iy, -hz), (ix, -iy, -hz), (-ix, -iy, -hz)])
    px = _add_quad([(hx, -iy, -iz), (hx, iy, -iz), (hx, iy, iz), (hx, -iy, iz)])
    nx = _add_quad([(-hx, iy, -iz), (-hx, -iy, -iz), (-hx, -iy, iz), (-hx, iy, iz)])
    py = _add_quad([(ix, hy, -iz), (-ix, hy, -iz), (-ix, hy, iz), (ix, hy, iz)])
    ny = _add_quad([(-ix, -hy, -iz), (ix, -hy, -iz), (ix, -hy, iz), (-ix, -hy, iz)])

    faces.extend([
        (pz[0], pz[1], ny[2], ny[3]),
        (pz[1], pz[2], px[2], px[3]),
        (pz[2], pz[3], py[2], py[3]),
        (pz[3], pz[0], nx[2], nx[3]),
        (nz[2], nz[3], ny[0], ny[1]),
        (nz[1], nz[2], px[0], px[1]),
        (nz[0], nz[1], py[0], py[1]),
        (nz[3], nz[0], nx[0], nx[1]),
        (ny[1], ny[2], px[3], px[0]),
        (px[1], px[2], py[3], py[0]),
        (py[1], py[2], nx[3], nx[0]),
        (nx[1], nx[2], ny[3], ny[0]),
        (pz[0], ny[3], nx[2]),
        (pz[1], px[3], ny[2]),
        (pz[2], py[3], px[2]),
        (pz[3], nx[3], py[2]),
        (nz[3], nx[1], ny[0]),
        (nz[2], ny[1], px[0]),
        (nz[1], px[1], py[0]),
        (nz[0], py[1], nx[0]),
    ])

    arr_v = np.asarray(verts, dtype=np.float64)
    fixed = []
    for f in faces:
        p = arr_v[np.asarray(f, dtype=np.int64)]
        c = p.mean(axis=0)
        n = np.cross(p[1] - p[0], p[2] - p[0])
        fixed.append(tuple(reversed(f)) if float(np.dot(n, c)) < 0.0 else f)
    arr_v = arr_v + np.array([cx, cy, cz], dtype=np.float64)
    return arr_v, fixed


def _make_angled_flat_wedge_grip(cx=0.0, cy=0.0, cz=-0.12, tilt_deg=18.0):
    """Flat extruded plank pistol grip (slightly beveled, tilted 18 deg) -> must be caught as flat-slab!"""
    v, f = _make_chamfered_box(0.0, 0.0, 0.0, sx=0.14, sy=0.09, sz=0.34, bev=0.004)
    rad = math.radians(tilt_deg)
    c, s = math.cos(rad), math.sin(rad)
    rot = np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)
    v = (v @ rot.T) + np.array([cx, cy, cz], dtype=np.float64)
    return v, f


def _make_contoured_superellipse_grip(cx=0.0, cy=0.0, cz=-0.12, segs=24, rings=6):
    """Ergonomic lofted superellipse pistol grip with palm swell & rounded backstrap."""
    verts = []
    faces = []
    stations = [
        (-0.16, 0.058, 0.088, 2.3, 3.8, -0.03),
        (-0.10, 0.062, 0.096, 2.1, 3.6, -0.02),
        (-0.03, 0.068, 0.104, 2.0, 3.5, -0.005),  # Palm swell
        (0.04, 0.064, 0.098, 2.1, 3.7, 0.008),
        (0.10, 0.056, 0.086, 2.4, 4.0, 0.020),
        (0.16, 0.052, 0.080, 2.5, 4.2, 0.030),
    ][:rings]

    for z_at, rx, ry, sq_back, sq_front, x_off in stations:
        e_b = 2.0 / sq_back
        e_f = 2.0 / sq_front
        for k in range(segs):
            t = 2.0 * math.pi * k / segs
            ct, st = math.cos(t), math.sin(t)
            e = e_f if ct > 0.0 else e_b
            px = cx + x_off + math.copysign(abs(ct) ** e, ct) * ry
            py = cy + math.copysign(abs(st) ** e, st) * rx
            pz = cz + z_at
            verts.append((px, py, pz))

    for r in range(len(stations) - 1):
        base0 = r * segs
        base1 = (r + 1) * segs
        for k in range(segs):
            nk = (k + 1) % segs
            faces.append((base0 + k, base0 + nk, base1 + nk, base1 + k))

    # Bottom & top caps (quad grid-style pairs to avoid huge n-gon)
    bot_c = len(verts)
    verts.append((cx + stations[0][5], cy, cz + stations[0][0]))
    top_c = len(verts)
    verts.append((cx + stations[-1][5], cy, cz + stations[-1][0]))
    top_base = (len(stations) - 1) * segs
    for k in range(segs):
        nk = (k + 1) % segs
        faces.append((bot_c, nk, k))
        faces.append((top_c, top_base + k, top_base + nk))

    return np.asarray(verts, dtype=np.float64), faces


def _make_rich_pbr_maps():
    rng = np.random.default_rng(17)
    yy, xx = np.mgrid[0:128, 0:128].astype(np.float32) / 128.0
    macro = 0.14 * np.sin(2.0 * math.pi * xx) * np.cos(2.0 * math.pi * yy)
    micro = rng.normal(0.0, 0.02, (128, 128)).astype(np.float32)
    return {
        "albedo_rgb": np.stack([np.clip(0.40 + macro + micro, 0.05, 0.95)] * 3, axis=-1),
        "roughness": np.clip(0.48 - macro + micro, 0.08, 0.95),
    }


def _make_contoured_stock(cx=-0.80, cy=0.0, cz=-0.02, segs=20):
    """Ergonomic contoured buttstock with rounded cheek weld & tapered shoulder pad."""
    verts = []
    faces = []
    # Loft along X from rear buttpad to front receiver tang
    stations = [
        (-0.36, 0.062, 0.135, 2.3),
        (-0.18, 0.058, 0.118, 2.2),
        (0.05,  0.052, 0.095, 2.2),
        (0.36,  0.046, 0.072, 2.4),
    ]
    for x_at, ry, rz, sq in stations:
        e = 2.0 / sq
        for k in range(segs):
            t = 2.0 * math.pi * k / segs
            ct, st = math.cos(t), math.sin(t)
            verts.append((
                cx + x_at,
                cy + math.copysign(abs(ct) ** e, ct) * ry,
                cz + math.copysign(abs(st) ** e, st) * rz,
            ))
    for r in range(len(stations) - 1):
        b0 = r * segs
        b1 = (r + 1) * segs
        for k in range(segs):
            nk = (k + 1) % segs
            faces.append((b0 + k, b0 + nk, b1 + nk, b1 + k))
    bot_c = len(verts)
    verts.append((cx + stations[0][0], cy, cz))
    top_c = len(verts)
    verts.append((cx + stations[-1][0], cy, cz))
    tb = (len(stations) - 1) * segs
    for k in range(segs):
        nk = (k + 1) % segs
        faces.append((bot_c, nk, k))
        faces.append((top_c, tb + k, tb + nk))
    return np.asarray(verts, dtype=np.float64), faces


def _make_rifle_silhouette_parts():
    """Multi-part rifle mesh with unmistakable side profile (receiver, barrel, contoured stock, mag, contoured grip, optic)."""
    parts = []
    specs = [
        ("Receiver_Frame", 0.0, 0.0, 0.0, 0.90, 0.14, 0.22),
        ("Barrel_Muzzle", 0.90, 0.0, 0.03, 0.95, 0.07, 0.07),
        ("Magazine_Ammo", 0.18, 0.0, -0.34, 0.18, 0.09, 0.48),
        ("Optic_Sight", 0.02, 0.0, 0.20, 0.36, 0.10, 0.16),
    ]
    for nm, cx, cy, cz, sx, sy, sz in specs:
        v, f = _make_chamfered_box(cx, cy, cz, sx, sy, sz, bev=0.005)
        parts.append({"name": nm, "verts": v, "faces": f})
    vs, fs = _make_contoured_stock(cx=-0.80, cy=0.0, cz=-0.02, segs=20)
    parts.append({"name": "Stock_Rear", "verts": vs, "faces": fs})
    vg, fg = _make_contoured_superellipse_grip(cx=-0.22, cy=0.0, cz=-0.24, segs=20, rings=5)
    parts.append({"name": "PistolGrip", "verts": vg, "faces": fg})
    return parts


def _build_115_weapon_part_records():
    """Generate 115 realistic fragmented weapon part records (mirroring W3/W6 111-149 part counts)."""
    records = [
        {"name": "UpperReceiver", "tris": 1800, "size_studs": [0.30, 0.25, 1.40], "center_studs": [0.0, 0.10, 0.0]},
        {"name": "LowerReceiver", "tris": 1600, "size_studs": [0.28, 0.22, 1.15], "center_studs": [0.0, -0.08, 0.05]},
        {"name": "TriggerGuard", "tris": 240, "size_studs": [0.08, 0.12, 0.28], "center_studs": [0.0, -0.22, 0.25]},
        {"name": "MagWellFlange", "tris": 220, "size_studs": [0.18, 0.16, 0.28], "center_studs": [0.0, -0.20, -0.20]},
        {"name": "FlutedBarrel", "tris": 1400, "size_studs": [0.12, 0.12, 1.85], "center_studs": [0.0, 0.12, -1.50]},
        {"name": "MuzzleCompensator", "tris": 560, "size_studs": [0.16, 0.16, 0.30], "center_studs": [0.0, 0.12, -2.52]},
        {"name": "MLokHandguard", "tris": 1200, "size_studs": [0.24, 0.26, 1.30], "center_studs": [0.0, 0.10, -1.25]},
        {"name": "GasBlock", "tris": 220, "size_studs": [0.10, 0.18, 0.16], "center_studs": [0.0, 0.16, -1.75]},
        {"name": "MagazineBody", "tris": 820, "size_studs": [0.14, 0.65, 0.28], "center_studs": [0.0, -0.45, -0.20]},
        {"name": "MagazineBaseplate", "tris": 160, "size_studs": [0.16, 0.06, 0.30], "center_studs": [0.0, -0.78, -0.20]},
        {"name": "CartridgeRim_01", "tris": 120, "size_studs": [0.06, 0.08, 0.18], "center_studs": [0.0, -0.18, -0.20]},
        {"name": "BoltCarrierGroup", "tris": 640, "size_studs": [0.12, 0.14, 0.62], "center_studs": [0.0, 0.14, 0.02]},
        {"name": "ChargingHandle", "tris": 260, "size_studs": [0.22, 0.08, 0.20], "center_studs": [0.0, 0.18, 0.62]},
        {"name": "EjectionDustCover", "tris": 140, "size_studs": [0.04, 0.12, 0.34], "center_studs": [0.14, 0.12, -0.05]},
        {"name": "RotaryCylinderDrum", "tris": 1100, "size_studs": [0.36, 0.36, 0.42], "center_studs": [0.0, 0.04, -0.18]},
        {"name": "DrumRatchetRing", "tris": 320, "size_studs": [0.20, 0.20, 0.06], "center_studs": [0.0, 0.04, 0.05]},
        {"name": "SpurHammer", "tris": 280, "size_studs": [0.06, 0.18, 0.14], "center_studs": [0.0, 0.08, 0.56]},
        {"name": "CurvedTrigger", "tris": 190, "size_studs": [0.05, 0.14, 0.09], "center_studs": [0.0, -0.20, 0.24]},
        {"name": "FireSelectorLever", "tris": 110, "size_studs": [0.04, 0.08, 0.12], "center_studs": [-0.14, -0.06, 0.44]},
        {"name": "RedDotOpticBody", "tris": 620, "size_studs": [0.22, 0.26, 0.44], "center_studs": [0.0, 0.36, 0.02]},
        {"name": "OpticLensFront", "tris": 120, "size_studs": [0.16, 0.16, 0.04], "center_studs": [0.0, 0.36, -0.18]},
        {"name": "TritiumFrontSight", "tris": 140, "size_studs": [0.08, 0.14, 0.10], "center_studs": [0.0, 0.28, -2.05]},
        {"name": "ErgonomicPistolGrip", "tris": 780, "size_studs": [0.16, 0.48, 0.24], "center_studs": [0.0, -0.34, 0.56]},
        {"name": "TacticalButtstock", "tris": 860, "size_studs": [0.22, 0.42, 0.85], "center_studs": [0.0, 0.02, 1.25]},
        {"name": "RecoilPad", "tris": 220, "size_studs": [0.20, 0.40, 0.10], "center_studs": [0.0, 0.02, 1.70]},
    ]
    # Add 28 Picatinny rail teeth
    for i in range(28):
        records.append({
            "name": f"PicatinnyRailTooth_{i + 1:02d}",
            "tris": 24,
            "size_studs": [0.08, 0.03, 0.04],
            "center_studs": [0.0, 0.24, -1.6 + i * 0.08],
        })
    # Add 42 hex bolts / socket screws / pins
    for i in range(42):
        kind = ("HexBolt", "M3SocketScrew", "ReceiverPin")[i % 3]
        records.append({
            "name": f"{kind}_{i + 1:02d}",
            "tris": 32,
            "size_studs": [0.03, 0.03, 0.04],
            "center_studs": [0.14 if i % 2 == 0 else -0.14, 0.05, -0.8 + i * 0.04],
        })
    # Add 20 miscellaneous barrel/grip/receiver detail rivets & collars to reach exactly 115 parts
    for i in range(20):
        prefix = ("BarrelCollar", "GripMedallion", "HazardPlaqueRivet", "SightMountScrew")[i % 4]
        records.append({
            "name": f"{prefix}_{i + 1:02d}",
            "tris": 28,
            "size_studs": [0.04, 0.04, 0.04],
            "center_studs": [0.0, 0.08, -0.5 + i * 0.06],
        })
    assert len(records) == 115
    return records


def _triangulate_faces(faces):
    tris = []
    for f in faces:
        for i in range(1, len(f) - 1):
            tris.append((int(f[0]), int(f[i]), int(f[i + 1])))
    return np.asarray(tris, dtype=np.int64)


def _write_synthetic_glb(path, verts, tris):
    """Write a minimal valid glTF 2.0 binary (.glb) for pure-Python geometry verification tests."""
    v32 = np.asarray(verts, dtype=np.float32).reshape(-1, 3)
    i32 = np.asarray(tris, dtype=np.uint32).reshape(-1)
    v_bytes = v32.tobytes()
    i_bytes = i32.tobytes()
    v_pad = (4 - (len(v_bytes) % 4)) % 4
    i_pad = (4 - (len(i_bytes) % 4)) % 4
    bin_chunk = v_bytes + (b"\x00" * v_pad) + i_bytes + (b"\x00" * i_pad)
    gltf = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(v_bytes)},
            {"buffer": 0, "byteOffset": len(v_bytes) + v_pad, "byteLength": len(i_bytes)},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": int(len(v32)),
                "type": "VEC3",
                "min": [float(x) for x in v32.min(axis=0)],
                "max": [float(x) for x in v32.max(axis=0)],
            },
            {
                "bufferView": 1,
                "componentType": 5125,
                "count": int(len(i32)),
                "type": "SCALAR",
            },
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
        "scene": 0,
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    j_pad = (4 - (len(json_bytes) % 4)) % 4
    json_chunk = json_bytes + (b" " * j_pad)
    total_len = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    with open(path, "wb") as fh:
        fh.write(header)
        fh.write(struct.pack("<II", len(json_chunk), 0x4E4F534A))
        fh.write(json_chunk)
        fh.write(struct.pack("<II", len(bin_chunk), 0x004E4942))
        fh.write(bin_chunk)
    return path


# ---------------------------------------------------------------------------
# 1. Pure-Python Unit Tests (Components 2 & 3)
# ---------------------------------------------------------------------------

class TestV8HonestGatesAndRbxPure(unittest.TestCase):
    """Fast pure-Python tests for anti-brick craft gate, reference silhouette IoU, and weapon sub-assembly consolidation."""

    def test_anti_brick_catches_flat_slab_pistol_grip_and_120_part_fragmentation(self):
        pbr = _make_rich_pbr_maps()
        v_recv, f_recv = _make_chamfered_box(0.0, 0.0, 0.05, sx=0.55, sy=0.22, sz=0.22, bev=0.006)
        v_flat_grip, f_flat_grip = _make_angled_flat_wedge_grip(cx=-0.12, cy=0.0, cz=-0.18, tilt_deg=18.0)

        # Case A: Flat-slab wedge pistol grip alone (only 2 parts) -> caught & refused B+!
        ab_grip = CA.audit_anti_brick_craft(
            [
                {"name": "ReceiverHousing", "verts": v_recv, "faces": f_recv},
                {"name": "PistolGrip", "verts": v_flat_grip, "faces": f_flat_grip},
            ],
            asset_kind="weapon",
        )
        self.assertFalse(ab_grip["passed"])
        self.assertEqual(ab_grip["flat_slab_count"], 1)
        self.assertEqual(ab_grip["flat_slab_parts"][0]["name"], "PistolGrip")
        self.assertGreater(ab_grip["flat_slab_parts"][0]["top6_normal_area_share"], 0.85)
        self.assertFalse(ab_grip["excessive_fragmentation"])
        self.assertLessEqual(ab_grip["hard_cap"], 76.0)

        craft_flat = CA.audit_asset_craft(
            [
                {"name": "ReceiverHousing", "verts": v_recv, "faces": f_recv},
                {"name": "PistolGrip", "verts": v_flat_grip, "faces": f_flat_grip},
            ],
            pbr_maps=pbr,
            unit_scale="studs",
            profile="hardsurface",
            asset_kind="weapon",
        )
        self.assertLess(craft_flat["craft_score"], 82.0, f"Flat-slab pistol grip must NEVER get B+: {craft_flat}")
        self.assertNotIn(craft_flat["grade"], ("A+", "A", "A-", "B+"))
        self.assertTrue(any("flat-slab" in t.lower() for t in craft_flat["anti_ai_tells"]))

        # Case B: 120-part fragmented weapon WITH flat-slab wedge pistol grip -> caught & decisively capped!
        frag_parts = [
            {"name": "ReceiverHousing", "verts": v_recv, "faces": f_recv},
            {"name": "PistolGrip", "verts": v_flat_grip, "faces": f_flat_grip},
        ]
        for i in range(118):
            vb, fb = _make_chamfered_box(cx=-0.2 + (i % 20) * 0.025, cy=0.12, cz=0.06 + (i // 20) * 0.02, sx=0.02, sy=0.02, sz=0.02, bev=0.002)
            frag_parts.append({"name": f"HexBolt_{i + 1:03d}", "verts": vb, "faces": fb})
        self.assertEqual(len(frag_parts), 120)

        ab_frag = CA.audit_anti_brick_craft(frag_parts, asset_kind="weapon")
        self.assertFalse(ab_frag["passed"])
        self.assertEqual(ab_frag["part_count"], 120)
        self.assertTrue(ab_frag["excessive_fragmentation"])
        self.assertGreaterEqual(ab_frag["part_fragmentation_penalty"], 20.0)
        self.assertEqual(ab_frag["flat_slab_count"], 1)
        self.assertLessEqual(ab_frag["hard_cap"], 68.0)

        craft_frag = CA.audit_asset_craft(
            frag_parts,
            pbr_maps=pbr,
            unit_scale="studs",
            profile="hardsurface",
            asset_kind="weapon",
        )
        self.assertLessEqual(craft_frag["craft_score"], 68.0)
        self.assertNotIn(craft_frag["grade"], ("A+", "A", "A-", "B+", "B", "B-"))
        self.assertTrue(any("fragmentation" in t.lower() for t in craft_frag["anti_ai_tells"]))

        # Case C: Contoured superellipse ergonomic grip + clean 6-part weapon -> PASS!
        rifle_parts = _make_rifle_silhouette_parts()
        ab_good = CA.audit_anti_brick_craft(rifle_parts, asset_kind="weapon")
        self.assertTrue(ab_good["passed"], ab_good)
        self.assertEqual(ab_good["flat_slab_count"], 0)
        self.assertFalse(ab_good["excessive_fragmentation"])
        self.assertEqual(ab_good["part_fragmentation_penalty"], 0.0)
        self.assertEqual(ab_good["score"], 100.0)
        self.assertIn("PistolGrip", ab_good["ergonomic_parts_checked"])

        # Case D: Flat-slab plank stock and flat brick handguard MUST still be caught!
        v_plank_stock, f_plank_stock = _make_chamfered_box(-0.65, 0.0, 0.0, sx=0.55, sy=0.10, sz=0.22, bev=0.004)
        v_brick_hg, f_brick_hg = _make_chamfered_box(0.55, 0.0, 0.03, sx=0.52, sy=0.14, sz=0.16, bev=0.004)
        ab_stock_hg = CA.audit_anti_brick_craft(
            [
                {"name": "ReceiverHousing", "verts": v_recv, "faces": f_recv},
                {"name": "ButtStock", "verts": v_plank_stock, "faces": f_plank_stock},
                {"name": "MLokHandguard", "verts": v_brick_hg, "faces": f_brick_hg},
            ],
            asset_kind="weapon",
        )
        self.assertFalse(ab_stock_hg["passed"], ab_stock_hg)
        self.assertEqual(ab_stock_hg["flat_slab_count"], 2)
        self.assertEqual(
            {p["name"] for p in ab_stock_hg["flat_slab_parts"]},
            {"ButtStock", "MLokHandguard"},
        )

        # Case E: Small hardware bosses/collars/rings & tiny (<6% area) sub-parts must NOT be falsely flagged!
        v_boss, f_boss = _make_chamfered_box(0.0, 0.0, 0.16, sx=0.06, sy=0.04, sz=0.03, bev=0.002)
        v_tiny_grip_tag, f_tiny_grip_tag = _make_chamfered_box(-0.22, 0.06, -0.20, sx=0.03, sy=0.02, sz=0.03, bev=0.001)
        hw_parts = list(rifle_parts) + [
            {"name": "Sword_Guard_Boss", "verts": v_boss, "faces": f_boss},
            {"name": "Sword_Grip_Ring_1", "verts": v_boss, "faces": f_boss},
            {"name": "Grip_Collar", "verts": v_boss, "faces": f_boss},
            {"name": "Grip_Inlay", "verts": v_tiny_grip_tag, "faces": f_tiny_grip_tag},
        ]
        ab_hw = CA.audit_anti_brick_craft(hw_parts, asset_kind="weapon")
        self.assertTrue(ab_hw["passed"], ab_hw)
        self.assertEqual(ab_hw["flat_slab_count"], 0)
        for skipped in ("Sword_Guard_Boss", "Sword_Grip_Ring_1", "Grip_Collar", "Grip_Inlay"):
            self.assertNotIn(skipped, ab_hw["ergonomic_parts_checked"])

    def test_reference_silhouette_matching_pass_vs_mismatched_brick_hard_cap(self):
        rifle_parts = _make_rifle_silhouette_parts()
        pbr = _make_rich_pbr_maps()

        # Rasterize ground-truth side silhouette of the rifle and write it as a real RGBA cutout PNG
        # offset & scaled inside a 256x192 canvas to verify scale + translation centering!
        ortho = CA._rasterize_canonical_ortho_views(rifle_parts, res=160)
        rifle_side_mask = ortho[0] > 0.5  # Front/Side XZ profile (long axis X, up Z)
        self.assertGreater(int(rifle_side_mask.sum()), 200)

        ref_rgba = np.zeros((192, 256, 4), dtype=np.uint8)
        # Paste off-center inside the 256x192 PNG
        ref_rgba[20:180, 64:224, 0] = np.where(rifle_side_mask, 90, 0)
        ref_rgba[20:180, 64:224, 1] = np.where(rifle_side_mask, 96, 0)
        ref_rgba[20:180, 64:224, 2] = np.where(rifle_side_mask, 104, 0)
        ref_rgba[20:180, 64:224, 3] = np.where(rifle_side_mask, 255, 0)

        with tempfile.TemporaryDirectory(prefix="v8_sil_") as td:
            ref_png = os.path.join(td, "rifle_ref_cutout.png")
            GDT._write_png_u8(ref_png, ref_rgba)

            # Verify pure-NumPy/zlib PNG reader works even when PIL is hidden
            decoded = CA._read_png_rgba_pure(ref_png)
            self.assertEqual(decoded.shape, ref_rgba.shape)
            self.assertTrue(np.array_equal(decoded, ref_rgba))

            # 1. Matching 3D rifle silhouette -> IoU >= 0.85 PASS!
            res_match = CA.audit_reference_silhouette(rifle_parts, ref_png)
            self.assertTrue(res_match["passed"], res_match)
            self.assertGreaterEqual(res_match["silhouette_iou"], 0.85, res_match)
            self.assertGreaterEqual(res_match["aspect_ratio_parity"], 0.85, res_match)
            self.assertIsNone(res_match["hard_cap"])
            self.assertGreaterEqual(res_match["score"], 85.0)

            # 2. Mismatched ugly brick silhouette -> IoU < 0.55 AND capped <= 50.0 (D)!
            v_brick, f_brick = _make_chamfered_box(0.0, 0.0, 0.0, sx=0.50, sy=0.50, sz=0.50, bev=0.008)
            brick_parts = [{"name": "UglyBrickHousing", "verts": v_brick, "faces": f_brick}]
            res_brick = CA.audit_reference_silhouette(brick_parts, ref_png)
            self.assertFalse(res_brick["passed"], res_brick)
            self.assertLess(res_brick["silhouette_iou"], 0.55, res_brick)
            self.assertEqual(res_brick["hard_cap"], 50.0)
            self.assertLessEqual(res_brick["score"], 50.0)

            craft_brick = CA.audit_asset_craft(
                brick_parts,
                pbr_maps=pbr,
                unit_scale="studs",
                profile="hardsurface",
                ref_rgba_path=ref_png,
            )
            self.assertLessEqual(craft_brick["craft_score"], 50.0, f"Brick must be capped <= 50.0 D: {craft_brick}")
            self.assertIn(craft_brick["grade"], ("D", "F"))
            self.assertTrue(any("silhouette" in t.lower() for t in craft_brick["anti_ai_tells"]))

            # 3. Moderate silhouette drift (0.55 <= IoU < 0.72) -> capped <= 62.0 (C)!
            mod_mask = rifle_side_mask.copy()
            # Chop off a chunk of the barrel & fill negative space under stock to create ~0.62 IoU
            ys, xs = np.nonzero(mod_mask)
            x_cut = int(xs.min() + 0.68 * (xs.max() - xs.min()))
            mod_mask[:, x_cut:] = False
            res_mod = CA.audit_reference_silhouette(mod_mask, ref_png)
            self.assertFalse(res_mod["passed"], res_mod)
            self.assertLess(res_mod["silhouette_iou"], 0.72, res_mod)
            if res_mod["silhouette_iou"] >= 0.55:
                self.assertEqual(res_mod["hard_cap"], 62.0)

    def test_consolidate_weapon_subassemblies_115_parts_and_rbxmx_motor6d(self):
        parts_115 = _build_115_weapon_part_records()
        total_tris_in = sum(p["tris"] for p in parts_115)

        groups = RBX.consolidate_weapon_subassemblies(parts_115, max_groups=8)
        self.assertGreaterEqual(len(groups), 4)
        self.assertLessEqual(len(groups), 8)
        self.assertEqual(groups[0]["name"], "Receiver_Frame")
        self.assertTrue(groups[0]["is_root"])
        self.assertEqual(sum(g["tris"] for g in groups), total_tris_in)
        self.assertEqual(sum(g["source_part_count"] for g in groups), 115)

        by_name = {g["name"]: g for g in groups}
        # Verify loose bolts/screws/rail-teeth did NOT pollute Bolt_Slide_Action!
        self.assertIn("HexBolt_01", by_name["Receiver_Frame"]["source_parts"])
        self.assertIn("PicatinnyRailTooth_01", by_name["Receiver_Frame"]["source_parts"])
        self.assertNotIn("HexBolt_01", by_name["Bolt_Slide_Action"]["source_parts"])
        self.assertIn("BoltCarrierGroup", by_name["Bolt_Slide_Action"]["source_parts"])
        self.assertIn("ChargingHandle", by_name["Bolt_Slide_Action"]["source_parts"])

        # All 4 moving animation groups must be present and flagged animated=True
        for anim_grp in ("Magazine_Ammo", "Bolt_Slide_Action", "Cylinder_Drum", "Hammer_Trigger"):
            self.assertIn(anim_grp, by_name, f"Missing moving sub-assembly {anim_grp}")
            self.assertTrue(by_name[anim_grp]["animated"])
            self.assertEqual(by_name[anim_grp]["parent_subassembly"], "Receiver_Frame")

        with tempfile.TemporaryDirectory(prefix="v8_rbx_") as tmp:
            tex_map = {
                "ColorMap": "textures/V8Rifle_ColorMap.png",
                "NormalMap": "textures/V8Rifle_NormalMap.png",
                "RoughnessMap": "textures/V8Rifle_RoughnessMap.png",
                "MetalnessMap": "textures/V8Rifle_MetalnessMap.png",
            }
            rbxmx_path = RBX.emit_roblox_rbxmx("V8Rifle", groups, tex_map, tmp)
            self.assertTrue(os.path.isfile(rbxmx_path))

            root = ET.parse(rbxmx_path).getroot()
            self.assertEqual(root.tag, "roblox")
            self.assertEqual(root.attrib.get("version"), "4")

            model = root.find("Item[@class='Model']")
            self.assertIsNotNone(model)
            meshparts = [el for el in model.findall("Item") if el.attrib.get("class") == "MeshPart"]
            self.assertEqual(len(meshparts), len(groups))
            self.assertLessEqual(len(meshparts), 8)

            mp_by_name = {
                mp.find("./Properties/string[@name='Name']").text: mp
                for mp in meshparts
            }
            recv_ref = mp_by_name["Receiver_Frame"].attrib["referent"]
            self.assertEqual(model.find("./Properties/Ref[@name='PrimaryPart']").text, recv_ref)

            # Verify Motor6D joints & Attachment pivots connect all 4 moving sub-assemblies to Receiver_Frame
            motors = model.findall(".//Item[@class='Motor6D']")
            atts = model.findall(".//Item[@class='Attachment']")
            self.assertEqual(len(motors), 4)
            self.assertEqual(len(atts), 4)

            motor_targets = {}
            for m6d in motors:
                props = m6d.find("Properties")
                m_name = props.find("string[@name='Name']").text
                p0 = props.find("Ref[@name='Part0']").text
                p1 = props.find("Ref[@name='Part1']").text
                self.assertEqual(p0, recv_ref, f"{m_name} Part0 must be Receiver_Frame")
                self.assertEqual(props.find("bool[@name='Enabled']").text, "true")
                self.assertIsNotNone(props.find("CoordinateFrame[@name='C0']"))
                self.assertIsNotNone(props.find("CoordinateFrame[@name='C1']"))
                motor_targets[m_name] = p1

            for anim_grp in ("Magazine_Ammo", "Bolt_Slide_Action", "Cylinder_Drum", "Hammer_Trigger"):
                self.assertIn(f"{anim_grp}_Motor6D", motor_targets)
                self.assertEqual(motor_targets[f"{anim_grp}_Motor6D"], mp_by_name[anim_grp].attrib["referent"])
                # Moving sub-assemblies must be unanchored so Roblox Motor6D can animate them
                self.assertEqual(mp_by_name[anim_grp].find("./Properties/bool[@name='Anchored']").text, "false")

            # Also verify consolidate_weapon=True directly inside emit_roblox_rbxmx on raw 115 parts
            rbxmx_direct = RBX.emit_roblox_rbxmx(
                "V8RifleDirect",
                parts_115,
                tex_map,
                tmp,
                consolidate_weapon=True,
                max_weapon_groups=8,
            )
            direct_root = ET.parse(rbxmx_direct).getroot()
            self.assertLessEqual(len(direct_root.findall(".//Item[@class='MeshPart']")), 8)
            self.assertEqual(len(direct_root.findall(".//Item[@class='Motor6D']")), 4)

    def test_single_blob_ai_soup_catches_18k_tri_soup_while_multi_material_golden_passes(self):
        # Build a 1-object, 1-material 18,000-triangle decimated triangle-soup tube (0% quads)
        nx, ny = 90, 100  # 90 * 100 * 2 = 18,000 triangles
        thetas = np.linspace(0.0, 2.0 * math.pi, nx, endpoint=False)
        xs = np.linspace(-0.40, 0.40, ny + 1)
        verts_list = []
        for j, xval in enumerate(xs):
            rad = 0.055 + 0.008 * math.sin(j * 0.25)
            for th in thetas:
                verts_list.append((float(xval), float(rad * math.cos(th)), float(rad * math.sin(th))))
        v_soup = np.asarray(verts_list, dtype=np.float64)
        f_soup = []
        for j in range(ny):
            r0 = j * nx
            r1 = (j + 1) * nx
            for i in range(nx):
                ni = (i + 1) % nx
                f_soup.append((r0 + i, r0 + ni, r1 + ni))
                f_soup.append((r0 + i, r1 + ni, r1 + i))
        self.assertEqual(len(f_soup), 18000)

        soup_part = [{
            "name": "MeltedCarbineBlob",
            "verts": v_soup,
            "faces": f_soup,
            "materials": ["SingleBakedAI_Mat"],
        }]
        ab_soup = CA.audit_anti_brick_craft(soup_part, asset_kind="weapon")
        self.assertTrue(ab_soup["single_blob_ai_soup"], ab_soup)
        self.assertFalse(ab_soup["passed"], ab_soup)
        self.assertEqual(ab_soup["total_tris"], 18000)
        self.assertLess(ab_soup["quad_rate"], 0.15)
        self.assertEqual(ab_soup["unique_material_slots"], 1)
        self.assertIsNotNone(ab_soup["hard_cap"])
        self.assertLessEqual(ab_soup["hard_cap"], 52.0)
        self.assertLessEqual(ab_soup["score"], 52.0)
        self.assertIn(
            "Whole-asset single-material decimated triangle soup detected (melted AI blob route)",
            ab_soup["tells"],
        )

        # Composite craft_audit MUST hard-cap melted 18k AI soup <= 52.0 (Grade D or F)
        pbr = _make_rich_pbr_maps()
        craft_soup = CA.audit_asset_craft(
            soup_part,
            pbr_maps=pbr,
            unit_scale="meters",
            profile="hardsurface",
            asset_kind="weapon",
        )
        self.assertLessEqual(craft_soup["craft_score"], 52.0, craft_soup)
        self.assertIn(craft_soup["grade"], ("D", "F"))
        self.assertTrue(craft_soup["diagnostics"]["anti_brick_craft"]["single_blob_ai_soup"])
        self.assertTrue(
            any("melted ai blob" in t.lower() for t in craft_soup["anti_ai_tells"]),
            craft_soup["anti_ai_tells"],
        )

        # Clean multi-material rbx.Asset(low=True)-style weapon passes cleanly!
        golden_parts = _make_rifle_silhouette_parts()
        group_mats = ["flats", "bevel", "flats", "hardware", "grip", "grip"]
        for p, m in zip(golden_parts, group_mats):
            p["materials"] = [m]
        ab_golden = CA.audit_anti_brick_craft(golden_parts, asset_kind="weapon")
        self.assertFalse(ab_golden["single_blob_ai_soup"], ab_golden)
        self.assertTrue(ab_golden["passed"], ab_golden)
        self.assertGreaterEqual(ab_golden["unique_material_slots"], 3)
        self.assertIsNone(ab_golden["hard_cap"])
        self.assertEqual(ab_golden["score"], 100.0)

    def test_weapon_forge_trellis_graveyard_refuses_hardsurface_whole_unless_overridden(self):
        with tempfile.TemporaryDirectory(prefix="v9_graveyard_") as td:
            concept_png = os.path.join(td, "rifle_concept.png")
            rgba = np.zeros((64, 64, 4), dtype=np.uint8)
            rgba[16:48, 10:54, :3] = (90, 95, 100)
            rgba[16:48, 10:54, 3] = 255
            GDT._write_png_u8(concept_png, rgba)

            # 1. Default allow_whole_hardsurface=False MUST refuse whole-gun AI generation
            with self.assertRaises(ValueError) as ctx:
                WF.run_trellis_to_game_asset(
                    concept_png,
                    os.path.join(td, "refused_out"),
                    "BadWholeGun",
                    part_kind="hardsurface_whole",
                )
            msg = str(ctx.exception)
            self.assertIn("Graveyard", msg)
            self.assertIn("run_golden_asset_pipeline", msg)
            self.assertIn("rbx.Asset", msg)

            # 2. CLI trellis --part-kind hardsurface_whole also refuses cleanly (rc=1)
            rc = WF.main([
                "trellis",
                concept_png,
                "--out",
                os.path.join(td, "cli_refused"),
                "--name",
                "BadWholeGunCLI",
                "--part-kind",
                "hardsurface_whole",
            ])
            self.assertEqual(rc, 1)

            # 3. Explicit allow_whole_hardsurface=True override proceeds cleanly (Colab bundle, zero GPU)
            over = WF.run_trellis_to_game_asset(
                concept_png,
                os.path.join(td, "override_out"),
                "OverrideExperiment",
                use_colab=True,
                part_kind="hardsurface_whole",
                allow_whole_hardsurface=True,
            )
            self.assertEqual(over["status"], "colab_bundle_ready")
            self.assertEqual(over["part_kind"], "hardsurface_whole")

            # 4. Default part_kind="organic_ornament" proceeds cleanly without refusal
            org = WF.run_trellis_to_game_asset(
                concept_png,
                os.path.join(td, "ornament_out"),
                "SkullOrnament",
                use_colab=True,
            )
            self.assertEqual(org["status"], "colab_bundle_ready")
            self.assertEqual(org["part_kind"], "organic_ornament")

    def test_weapon_forge_golden_cli_exposes_clean_cad_topo_default_true(self):
        # 1. Verify CLI `weapon_forge.py golden --help` exposes both --clean-cad-topo and --no-clean-cad-topo
        proc = subprocess.run(
            [sys.executable, os.path.join(TOOLS_DIR, "weapon_forge.py"), "golden", "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--clean-cad-topo", proc.stdout)
        self.assertIn("--no-clean-cad-topo", proc.stdout)

        # 2. Verify parser defaults clean_cad_topo=True and toggles cleanly
        ap = WF.build_parser()
        args_default = ap.parse_args(["golden", "build.py", "--out", "out_dir", "--name", "Demo"])
        self.assertTrue(args_default.clean_cad_topo)

        args_on = ap.parse_args(["golden", "build.py", "--out", "out_dir", "--name", "Demo", "--clean-cad-topo"])
        self.assertTrue(args_on.clean_cad_topo)

        args_off = ap.parse_args(["golden", "build.py", "--out", "out_dir", "--name", "Demo", "--no-clean-cad-topo"])
        self.assertFalse(args_off.clean_cad_topo)

    def test_run_golden_asset_pipeline_propagates_clean_cad_topo_env_and_report(self):
        with tempfile.TemporaryDirectory(prefix="v10_golden_env_") as td:
            script_path = os.path.join(td, "mock_golden_build.py")
            with open(script_path, "w", encoding="utf-8") as fh:
                fh.write("# mock rbx.Asset build script\n")
            fake_blender = os.path.join(td, "fake_blender.exe")
            with open(fake_blender, "wb") as fh:
                fh.write(b"MZ")

            for expected_flag, expected_env in ((True, "1"), (False, "0")):
                out_dir = os.path.join(td, f"out_{expected_env}")
                captured_envs = []

                def _fake_run(cmd, *args, **kwargs):
                    env = kwargs.get("env") or {}
                    captured_envs.append((list(cmd), dict(env)))
                    if script_path in cmd:
                        models_dir = os.path.join(env["KIT_BUILD"], "models")
                        os.makedirs(models_dir, exist_ok=True)
                        with open(os.path.join(models_dir, "MockAsset.blend"), "wb") as bfh:
                            bfh.write(b"BLENDER")
                        with open(os.path.join(models_dir, "MockAsset.manifest.json"), "w", encoding="utf-8") as mfh:
                            json.dump({"asset": "MockAsset", "groups": {"flats": {"textures": {}}}}, mfh)
                        stdout = json.dumps({"schema": 1, "status": "pass", "asset": "MockAsset", "summary": "ok"}) + "\n"
                        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

                    # Downstream Blender worker call
                    cfg_path = cmd[-1]
                    with open(cfg_path, encoding="utf-8") as cfh:
                        cfg = json.load(cfh)
                    self.assertEqual(cfg["clean_cad_topo"], expected_flag)
                    glb_p = os.path.join(out_dir, "MockAsset.glb")
                    blend_p = os.path.join(out_dir, "MockAsset.blend")
                    with open(glb_p, "wb") as gfh:
                        gfh.write(b"glTF")
                    with open(blend_p, "wb") as bfh:
                        bfh.write(b"BLENDER")
                    payload = {
                        "ok": True,
                        "mode": "golden",
                        "game_tris": 512,
                        "quad_rate": 0.92,
                        "part_count": 2,
                        "unique_material_slots": 2,
                        "materials": ["flats", "hardware"],
                        "preserved_images": [],
                        "topo_audit": {},
                        "craft_audit": {},
                        "lod_chain": {},
                        "exports": {},
                        "rbxmx_raw_path": None,
                        "blend_path": blend_p,
                        "glb_path": glb_p,
                        "blender_seconds": 0.1,
                    }
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout="WEAPON_FORGE_GOLDEN_OK " + json.dumps(payload) + "\n",
                        stderr="",
                    )

                with mock.patch.object(WF, "find_blender_exe", return_value=fake_blender), mock.patch.object(
                    WF.subprocess, "run", side_effect=_fake_run
                ):
                    kwargs = {"preview": False, "run_lods": False, "blender_bin": fake_blender}
                    if not expected_flag:
                        kwargs["clean_cad_topo"] = False
                    res = WF.run_golden_asset_pipeline(script_path, out_dir, "MockAsset", **kwargs)

                self.assertEqual(len(captured_envs), 2)
                for _cmd, child_env in captured_envs:
                    self.assertEqual(child_env.get("PARALLAX_CLEAN_CAD_TOPO"), expected_env)
                self.assertIs(res["clean_cad_topo"], expected_flag)
                with open(os.path.join(out_dir, "MockAsset_summary.json"), encoding="utf-8") as sfh:
                    saved = json.load(sfh)
                self.assertIs(saved["clean_cad_topo"], expected_flag)

    def test_sharpen_part_handoff_and_mesh_sanity_verification(self):
        v_box, f_box = _make_chamfered_box(0.0, 0.0, 0.0, sx=0.30, sy=0.30, sz=0.30, bev=0.02)
        t_box = _triangulate_faces(f_box)

        # 1. Clean single-shell watertight solid passes mesh sanity check cleanly
        ok_stats = WF.verify_sharpened_mesh(verts=v_box, tris=t_box)
        self.assertTrue(ok_stats["watertight"], ok_stats)
        self.assertEqual(ok_stats["open_edges"], 0)
        self.assertEqual(ok_stats["non_manifold_edges"], 0)
        self.assertEqual(ok_stats["flipped_edges"], 0)
        self.assertEqual(ok_stats["connected_components"], 1)
        self.assertEqual(ok_stats["nested_inner_shells"], 0)
        self.assertTrue(ok_stats["inner_wall_stripped"])
        self.assertTrue(ok_stats["sharpen_verified"])
        self.assertEqual(ok_stats["issues"], [])

        # 2. Unstripped double-walled hollow crust (outer shell + inward nested inner shell) fails inner-wall check
        v_inner = v_box * 0.84
        t_inner_inward = t_box[:, ::-1] + len(v_box)
        v_dbl = np.vstack([v_box, v_inner])
        t_dbl = np.vstack([t_box, t_inner_inward])
        dbl_stats = WF.verify_sharpened_mesh(verts=v_dbl, tris=t_dbl)
        self.assertEqual(dbl_stats["connected_components"], 2)
        self.assertEqual(dbl_stats["nested_inner_shells"], 1)
        self.assertFalse(dbl_stats["inner_wall_stripped"])
        self.assertFalse(dbl_stats["sharpen_verified"])

        # 3. Open hole (non-manifold boundary) and flipped triangle winding are caught
        open_stats = WF.verify_sharpened_mesh(verts=v_box, tris=t_box[:-1])
        self.assertGreater(open_stats["open_edges"], 0)
        self.assertGreater(open_stats["non_manifold_edges"], 0)
        self.assertFalse(open_stats["watertight"])
        self.assertFalse(open_stats["sharpen_verified"])

        t_flipped = t_box.copy()
        t_flipped[0] = t_flipped[0][::-1]
        flip_stats = WF.verify_sharpened_mesh(verts=v_box, tris=t_flipped)
        self.assertGreater(flip_stats["flipped_edges"], 0)
        self.assertFalse(flip_stats["watertight"])
        self.assertFalse(flip_stats["sharpen_verified"])

        # 4. Hardened _run_sharpen_part end-to-end with mocked Blender subprocess writing real synthetic .glb
        with tempfile.TemporaryDirectory(prefix="v10_sharpen_") as td:
            raw_glb = _write_synthetic_glb(os.path.join(td, "skull_raw.glb"), v_dbl, t_dbl)
            out_dir = os.path.join(td, "ornament_out")
            os.makedirs(out_dir, exist_ok=True)
            fake_blender = os.path.join(td, "fake_blender.exe")
            with open(fake_blender, "wb") as fh:
                fh.write(b"MZ")

            invoked_steps = []

            def _mock_sharpen_run(cmd, *args, **kwargs):
                sep = cmd.index("--")
                step = cmd[sep + 1]
                invoked_steps.append(step)
                if step == "prep":
                    work_dir = cmd[sep + 3]
                    prep_payload = {
                        "schema": 1,
                        "status": "pass",
                        "summary": (
                            f"sharpen prep: a new skin of {len(t_box):,} triangles (0 open, 0 pinched, 0 wound the other way), "
                            "made solid: 88% of it was a thin wall with a hollow behind (the generator's crust has gaps), "
                            "its inner wall of 12,400 faces removed and the gaps closed - 1% now; its colour map at 2048 px"
                        ),
                        "next_action": "render the first view",
                        "work": work_dir.replace("\\", "/"),
                    }
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(prep_payload) + "\n", stderr="")
                if step == "final":
                    dst_glb = cmd[sep + 3]
                    _write_synthetic_glb(dst_glb, v_box, t_box)
                    final_payload = {
                        "schema": 1,
                        "status": "pass",
                        "summary": f"sharpen: {dst_glb} - 0 view(s); open edges 0 -> 0",
                        "next_action": "a.import_mesh(...) with no mat= keeps these maps",
                        "out": dst_glb.replace("\\", "/"),
                        "views": [],
                        "open_edges": 0,
                    }
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(final_payload) + "\n", stderr="")
                raise AssertionError(f"Unexpected sharpen step: {step}")

            with mock.patch.object(WF, "find_blender_exe", return_value=fake_blender), mock.patch.object(
                WF.subprocess, "run", side_effect=_mock_sharpen_run
            ):
                sharpened_path, sinfo = WF._run_sharpen_part(raw_glb, out_dir, "SkullMedallion", blender_bin=fake_blender)

            self.assertEqual(invoked_steps, ["prep", "final"])
            expected_out = os.path.abspath(os.path.join(out_dir, "SkullMedallion_sharpened.glb"))
            self.assertEqual(sharpened_path, expected_out)
            self.assertTrue(os.path.isfile(sharpened_path))
            self.assertTrue(sinfo["ran"])
            self.assertTrue(sinfo["applied"])
            self.assertTrue(sinfo["inner_wall_stripped"])
            self.assertTrue(sinfo["sharpen_verified"])
            self.assertTrue(sinfo["mesh_stats"]["mesh_inspected"])
            self.assertEqual(sinfo["mesh_stats"]["non_manifold_edges"], 0)
            self.assertEqual(sinfo["mesh_stats"]["flipped_edges"], 0)
            self.assertEqual(sinfo["mesh_stats"]["inner_faces_removed"], 12400)

            handoff = sinfo["ornament_handoff"]
            self.assertEqual(handoff["mesh_path"], expected_out)
            self.assertEqual(handoff["recommended_group"], "sculpt")
            self.assertIn("a.import_mesh(", handoff["import_snippet"])
            self.assertIn("group='sculpt'", handoff["import_snippet"])
            self.assertIn("clean_cad_topo=True", handoff["golden_asset_hint"])
            self.assertTrue(handoff["inner_wall_stripped"])
            self.assertTrue(handoff["sharpen_verified"])
            self.assertTrue(handoff["watertight"])

            # 5. Safe error fallback when sharpen prep fails (never crashes caller)
            def _mock_sharpen_fail(cmd, *args, **kwargs):
                fail_payload = {"schema": 1, "status": "fail", "summary": "sharpen: no colour map", "next_action": "retry"}
                return subprocess.CompletedProcess(cmd, 2, stdout=json.dumps(fail_payload) + "\n", stderr="err")

            with mock.patch.object(WF, "find_blender_exe", return_value=fake_blender), mock.patch.object(
                WF.subprocess, "run", side_effect=_mock_sharpen_fail
            ):
                fb_path, fb_info = WF._run_sharpen_part(raw_glb, out_dir, "FailedSkull", blender_bin=fake_blender)
            self.assertEqual(fb_path, raw_glb)
            self.assertTrue(fb_info["ran"])
            self.assertFalse(fb_info["applied"])
            self.assertFalse(fb_info["sharpen_verified"])
            self.assertFalse(fb_info["inner_wall_stripped"])
            self.assertIn("no colour map", fb_info["reason"])
            self.assertEqual(fb_info["ornament_handoff"]["recommended_group"], "sculpt")

            # 6. run_trellis_to_game_asset(..., part_kind="organic_ornament", run_sharpen=True) emits top-level ornament_handoff
            concept_png = os.path.join(td, "skull_concept.png")
            rgba = np.zeros((64, 64, 4), dtype=np.uint8)
            rgba[14:50, 14:50, :3] = (180, 165, 130)
            rgba[14:50, 14:50, 3] = 255
            GDT._write_png_u8(concept_png, rgba)
            trellis_out = os.path.join(td, "trellis_ornament_out")
            with mock.patch.object(WF, "find_blender_exe", return_value=fake_blender), mock.patch.object(
                WF, "cutout_concept_birefnet", return_value=concept_png
            ), mock.patch.object(WF.subprocess, "run", side_effect=_mock_sharpen_run), mock.patch.object(
                WF,
                "retopo_and_bake_glb",
                return_value={
                    "status": "pass",
                    "mode": "trellis",
                    "name": "SkullMedallion",
                    "raw_tris": len(t_box),
                    "game_tris": len(t_box),
                    "quad_rate": 0.85,
                    "silhouette_retention": 0.98,
                    "glb_path": os.path.join(trellis_out, "SkullMedallion.glb"),
                    "timings": {},
                },
            ) as mock_retopo:
                t_res = WF.run_trellis_to_game_asset(
                    concept_png,
                    trellis_out,
                    "SkullMedallion",
                    raw_glb=raw_glb,
                    part_kind="organic_ornament",
                    run_sharpen=True,
                    blender_bin=fake_blender,
                )
            self.assertEqual(t_res["part_kind"], "organic_ornament")
            self.assertTrue(t_res["sharpen"]["sharpen_verified"])
            self.assertEqual(t_res["ornament_handoff"]["recommended_group"], "sculpt")
            self.assertTrue(t_res["ornament_handoff"]["inner_wall_stripped"])
            self.assertTrue(t_res["ornament_handoff"]["sharpen_verified"])
            self.assertTrue(mock_retopo.call_args.kwargs["raw_glb"].endswith("SkullMedallion_sharpened.glb"))


# ---------------------------------------------------------------------------
# 2. Live Blender 5.2 Integration Test (NO PIL in Blender Python 3.13!)
# ---------------------------------------------------------------------------

_BLENDER_V8_DRIVER = r"""
import json
import os
import sys
import xml.etree.ElementTree as ET

import bmesh
import bpy
import numpy as np

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]
REF_PNG = sys.argv[sys.argv.index("--") + 3]

for sub in ("kit", "kit/blender", "kit/core", "kit/engines", "kit/tools"):
    p = os.path.join(ROOT, sub)
    if p not in sys.path:
        sys.path.insert(0, p)

import craft_audit as CA
import pbr_smart_materials as PSM
import roblox_emit as RBX

bpy.ops.wm.read_factory_settings(use_empty=True)


def _mk_box(name, loc, dims):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=dims, verts=bm.verts[:])
    bmesh.ops.bevel(bm, geom=bm.edges[:], offset=min(dims) * 0.08, segments=1, profile=0.5, affect="EDGES", clamp_overlap=True)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    bpy.context.scene.collection.objects.link(obj)
    return obj


# 1. Verify Blender 5.2 (Python 3.13 without PIL) runs audit_asset_craft with ref_rgba_path PNG cleanly!
brick = _mk_box("BeveledBrick", (0.0, 0.0, 0.0), (0.35, 0.35, 0.35))
PSM.apply_smart_material(brick, preset="anodized_gunmetal")
brick_audit = CA.audit_asset_craft([brick], unit_scale="meters", profile="hardsurface", ref_rgba_path=REF_PNG)

# 2. Build 55 loose weapon parts in Blender -> join_weapon_subassemblies_blender + emit_roblox_asset(consolidate_weapon=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
weapon_objs = [
    _mk_box("UpperReceiver", (0.0, 0.0, 0.05), (0.06, 0.32, 0.07)),
    _mk_box("LowerReceiver", (0.0, 0.02, -0.01), (0.055, 0.24, 0.06)),
    _mk_box("FlutedBarrel", (0.0, -0.35, 0.05), (0.025, 0.42, 0.025)),
    _mk_box("MuzzleBrake", (0.0, -0.58, 0.05), (0.032, 0.06, 0.032)),
    _mk_box("MagazineBody", (0.0, -0.05, -0.14), (0.03, 0.07, 0.18)),
    _mk_box("BoltCarrier", (0.0, 0.0, 0.06), (0.028, 0.14, 0.03)),
    _mk_box("SpurHammer", (0.0, 0.12, 0.04), (0.016, 0.03, 0.04)),
    _mk_box("CurvedTrigger", (0.0, 0.06, -0.06), (0.014, 0.025, 0.04)),
    _mk_box("RedDotSight", (0.0, 0.0, 0.12), (0.045, 0.10, 0.05)),
    _mk_box("PistolGrip", (0.0, 0.13, -0.11), (0.036, 0.06, 0.13)),
    _mk_box("ButtStock", (0.0, 0.30, 0.02), (0.045, 0.24, 0.11)),
]
for i in range(44):
    nm = f"HexBolt_{i + 1:02d}" if i % 2 == 0 else f"PicatinnyRailTooth_{i + 1:02d}"
    weapon_objs.append(_mk_box(nm, (0.03, -0.15 + i * 0.008, 0.09), (0.008, 0.006, 0.008)))

assert len(weapon_objs) == 55

# Test non-destructive emit_roblox_asset with consolidate_weapon=True
albedo = np.full((64, 64, 3), (120, 126, 132), dtype=np.uint8)
nrm = np.full((64, 64, 3), (128, 128, 255), dtype=np.uint8)
rough = np.full((64, 64), 96, dtype=np.uint8)
metal = np.full((64, 64), 210, dtype=np.uint8)

rbx_out = os.path.join(OUT_DIR, "weapon_rbx")
rbx_res = RBX.emit_roblox_asset(
    "HybridCarbine",
    weapon_objs,
    rbx_out,
    textures={"albedo": albedo, "normal": nrm, "roughness": rough, "metalness": metal},
    source_unit_scale="meters",
    consolidate_weapon=True,
    max_weapon_groups=8,
)

xml_root = ET.parse(rbx_res["rbxmx_path"]).getroot()
mp_names = [mp.find("./Properties/string[@name='Name']").text for mp in xml_root.findall(".//Item[@class='MeshPart']")]
m6d_names = [m.find("./Properties/string[@name='Name']").text for m in xml_root.findall(".//Item[@class='Motor6D']")]
att_names = [a.find("./Properties/string[@name='Name']").text for a in xml_root.findall(".//Item[@class='Attachment']")]

# Also directly verify join_weapon_subassemblies_blender(keep_originals=True)
joined_direct = RBX.join_weapon_subassemblies_blender(weapon_objs, max_groups=8, keep_originals=True)

payload = {
    "brick_craft_score": brick_audit["craft_score"],
    "brick_grade": brick_audit["grade"],
    "brick_ref_iou": brick_audit["diagnostics"]["reference_silhouette"]["silhouette_iou"],
    "rbx_ok": bool(rbx_res["ok"]),
    "rbx_meshparts": mp_names,
    "rbx_motor6ds": m6d_names,
    "rbx_attachments": att_names,
    "joined_direct_count": len(joined_direct),
    "joined_direct_names": [o.name for o in joined_direct],
    "originals_preserved": len([o for o in weapon_objs if o.name in bpy.data.objects]),
}
print("V8_BLENDER_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 executable not available")
class TestV8HybridForgeBlender(unittest.TestCase):
    """Live Blender 5.2 tests (Python 3.13 without PIL) for PNG silhouette gate & weapon sub-assembly join/emit."""

    def test_blender_no_pil_silhouette_cap_and_weapon_subassembly_consolidation(self):
        rifle_parts = _make_rifle_silhouette_parts()
        ortho = CA._rasterize_canonical_ortho_views(rifle_parts, res=160)
        mask = ortho[0] > 0.5
        rgba = np.zeros((160, 160, 4), dtype=np.uint8)
        rgba[..., 0] = np.where(mask, 85, 0)
        rgba[..., 1] = np.where(mask, 90, 0)
        rgba[..., 2] = np.where(mask, 95, 0)
        rgba[..., 3] = np.where(mask, 255, 0)

        with tempfile.TemporaryDirectory(prefix="parallax_v8_bl_") as td:
            ref_png = os.path.join(td, "ref_rifle.png")
            GDT._write_png_u8(ref_png, rgba)
            driver = os.path.join(td, "_v8_driver.py")
            with open(driver, "w", encoding="utf-8") as fh:
                fh.write(_BLENDER_V8_DRIVER)

            proc = subprocess.run(
                [
                    BLENDER,
                    "-b",
                    "--factory-startup",
                    "--python-exit-code",
                    "2",
                    "-P",
                    driver,
                    "--",
                    ROOT,
                    td,
                    ref_png,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
            line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("V8_BLENDER_RESULT ")), None)
            self.assertIsNotNone(
                line,
                f"Blender v8 driver failed (code {proc.returncode}):\nSTDOUT:\n{proc.stdout[-2500:]}\nSTDERR:\n{proc.stderr[-2500:]}",
            )
            data = json.loads(line[len("V8_BLENDER_RESULT ") :])

            # 1. Pure-NumPy PNG silhouette gate worked inside Blender Python 3.13 (no PIL) & capped brick <= 50.0 D
            self.assertLess(data["brick_ref_iou"], 0.55)
            self.assertLessEqual(data["brick_craft_score"], 50.0)
            self.assertIn(data["brick_grade"], ("D", "F"))

            # 2. 55 weapon Blender meshes consolidated to <= 8 MeshParts with Motor6D joints
            self.assertTrue(data["rbx_ok"])
            self.assertGreaterEqual(len(data["rbx_meshparts"]), 4)
            self.assertLessEqual(len(data["rbx_meshparts"]), 8)
            self.assertEqual(data["rbx_meshparts"][0], "Receiver_Frame")
            self.assertIn("Magazine_Ammo_Motor6D", data["rbx_motor6ds"])
            self.assertIn("Bolt_Slide_Action_Motor6D", data["rbx_motor6ds"])
            self.assertIn("Hammer_Trigger_Motor6D", data["rbx_motor6ds"])
            self.assertEqual(len(data["rbx_attachments"]), len(data["rbx_motor6ds"]))

            # 3. Direct join_weapon_subassemblies_blender(keep_originals=True) preserves all 55 originals
            self.assertLessEqual(data["joined_direct_count"], 8)
            self.assertEqual(data["originals_preserved"], 55)

    def test_weapon_forge_golden_asset_pipeline_end_to_end(self):
        golden_script_src = (
            "import os, sys\n"
            f"sys.path.insert(0, {os.path.join(ROOT, 'kit', 'blender')!r})\n"
            "import rbx\n"
            'a = rbx.Asset("_selftest_v9_golden_blade", tex=256, low=True, ground=False)\n'
            'a.material("flats", **rbx.finish("gunmetal_parkerized"), wear=0.25)\n'
            'a.material("brass", **rbx.real("Brass"), wear=0.20)\n'
            'a.box("BladeBody", size=(0.18, 0.45, 2.2), pos=(0, 0.3, 0), mat="flats", bevel=0.02, group="flats")\n'
            'a.cylinder("PivotCollar", radius=0.18, length=0.26, pos=(0, 0.3, 1.15), mat="brass", axis="X", group="hardware")\n'
            'a.joint("PivotJoint", "hardware", "hinge", axis=(1, 0, 0), pivot=(0, 0.3, 1.15), min=-25, max=25, parent="flats")\n'
            "a.build()\n"
        )
        with tempfile.TemporaryDirectory(prefix="parallax_v9_golden_") as td:
            script_path = os.path.join(td, "build_v9_golden_blade.py")
            with open(script_path, "w", encoding="utf-8") as fh:
                fh.write(golden_script_src)
            out_dir = os.path.join(td, "golden_out")

            res = WF.run_golden_asset_pipeline(
                script_path,
                out_dir,
                "GoldenTestBlade",
                engines="roblox",
                preview=True,
                run_lods=True,
                blender_bin=BLENDER,
            )
            self.assertEqual(res["status"], "pass", res)
            self.assertEqual(res["mode"], "golden")
            self.assertTrue(res["clean_cad_topo"])
            self.assertGreaterEqual(res["game_tris"], 24)
            self.assertGreaterEqual(len(res["rbx_groups"]), 2)
            self.assertIn("flats", res["rbx_groups"])
            self.assertIn("hardware", res["rbx_groups"])
            self.assertGreaterEqual(res["unique_material_slots"], 2)

            # 1. Valid binary GLB output
            glb_path = res["glb_path"]
            self.assertTrue(glb_path and os.path.isfile(glb_path), res)
            with open(glb_path, "rb") as fh:
                self.assertEqual(fh.read(4), b"glTF")

            # 2. Valid Roblox Studio .rbxmx with per-material SurfaceAppearance maps preserved + Motor6D joint
            rbxmx_path = res["rbxmx_path"]
            self.assertTrue(rbxmx_path and os.path.isfile(rbxmx_path), res)
            xml_root = ET.parse(rbxmx_path).getroot()
            self.assertEqual(xml_root.tag, "roblox")
            self.assertEqual(xml_root.attrib.get("version"), "4")
            meshparts = xml_root.findall(".//Item[@class='MeshPart']")
            self.assertGreaterEqual(len(meshparts), 2)

            color_urls = set()
            for mp in meshparts:
                sa = mp.find("Item[@class='SurfaceAppearance']")
                self.assertIsNotNone(sa)
                cm = sa.find("./Properties/Content[@name='ColorMap']/url")
                self.assertIsNotNone(cm)
                self.assertTrue(cm.text)
                color_urls.add(cm.text)
                # Verify preserved per-material texture PNG exists on disk next to .rbxmx
                self.assertTrue(os.path.isfile(os.path.join(out_dir, cm.text)), f"Missing preserved map {cm.text}")
            self.assertGreaterEqual(
                len(color_urls),
                2,
                f"Per-material PBR maps must stay distinct across groups, got {color_urls}",
            )

            motors = xml_root.findall(".//Item[@class='Motor6D']")
            self.assertGreaterEqual(len(motors), 1, "rbx.Asset a.joint must emit Motor6D in .rbxmx")

            # 3. Valid interactive preview.html with embedded GLB payload
            preview_html = res["preview_html"]
            self.assertTrue(preview_html and os.path.isfile(preview_html), res)
            with open(preview_html, encoding="utf-8") as fh:
                html_text = fh.read()
            self.assertIn("__PARALLAX_PREVIEW__", html_text)
            self.assertIn("data:model/gltf-binary;base64,", html_text)

            # 4. LOD chain generated & anti-brick single_blob_ai_soup is False
            self.assertGreaterEqual(len(res["lod_chain"]), 2)
            self.assertFalse(res["craft_audit"]["diagnostics"]["anti_brick_craft"]["single_blob_ai_soup"])


# ---------------------------------------------------------------------------
# 3. Live build123d CPU CAD Test
# ---------------------------------------------------------------------------

_CAD_V8_DRIVER = r"""
import json
import sys
import time

TOOLS_DIR = sys.argv[1]
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

t_imp0 = time.perf_counter()
import build123d as bd
import cad_parts as cp
import_s = time.perf_counter() - t_imp0

# Measure geometry build + tessellation time after OpenCASCADE DLL import
t0 = time.perf_counter()

# Build ergonomic contoured superellipse pistol grip (boxy front strap, rounded palm backstrap)
stations = [
    {"at": 0.0,  "width": 28.0, "depth": 46.0, "squareness": 2.3, "squareness_front": 4.2, "centre": (0.0, 0.0)},
    {"at": 32.0, "width": 31.5, "depth": 50.0, "squareness": 2.1, "squareness_front": 3.8, "centre": (0.0, -5.0)},
    {"at": 68.0, "width": 33.0, "depth": 52.0, "squareness": 2.0, "squareness_front": 3.6, "centre": (0.0, -10.5)},
    {"at": 102.0,"width": 27.5, "depth": 44.0, "squareness": 2.4, "squareness_front": 4.2, "centre": (0.0, -16.0)},
]
grip = cp.loft_sections(stations, axis="y")
screw = cp.screw("M3-0.5", 10.0, head="socket", threads=False)
pin = cp.pin(4.0, 22.0)

# Tessellate grip & weld B-Rep per-face seam vertices to verify watertight closed mesh
verts_raw, tris_raw = grip.tessellate(0.35)
verts_welded = []
key_to_idx = {}
remap = []
for v in verts_raw:
    key = (round(float(v.X), 4), round(float(v.Y), 4), round(float(v.Z), 4))
    idx = key_to_idx.get(key)
    if idx is None:
        idx = len(verts_welded)
        key_to_idx[key] = idx
        verts_welded.append([float(v.X), float(v.Y), float(v.Z)])
    remap.append(idx)

tris = []
for a, b, c in tris_raw:
    ia, ib, ic = remap[int(a)], remap[int(b)], remap[int(c)]
    if ia != ib and ib != ic and ic != ia:
        tris.append([ia, ib, ic])

# Check manifold watertightness of welded tessellation (every undirected edge shared by exactly 2 triangles)
edge_counts = {}
for a, b, c in tris:
    for u, v in ((a, b), (b, c), (c, a)):
        k = (u, v) if u < v else (v, u)
        edge_counts[k] = edge_counts.get(k, 0) + 1
open_edges = sum(1 for cnt in edge_counts.values() if cnt != 2)

geom_s = time.perf_counter() - t0
payload = {
    "import_s": round(import_s, 3),
    "geom_s": round(geom_s, 3),
    "elapsed_s": round(geom_s, 3),
    "grip_valid": bool(grip.is_valid),
    "grip_volume_mm3": round(float(grip.volume), 2),
    "grip_solids": len(grip.solids()),
    "screw_valid": bool(screw.is_valid),
    "screw_volume_mm3": round(float(screw.volume), 2),
    "pin_valid": bool(pin.is_valid),
    "pin_volume_mm3": round(float(pin.volume), 2),
    "tess_verts": len(verts_welded),
    "tess_tris": len(tris),
    "tess_open_edges": int(open_edges),
    "verts": verts_welded,
    "tris": tris,
}
print("V8_CAD_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(os.path.isfile(CAD_PYTHON), "build123d CAD venv not available")
class TestV8Build123dCpuCad(unittest.TestCase):
    """Live Tier 0-1 CPU build123d test verifying cad_parts ergonomic loft + screw + pin in < 10s."""

    def test_build123d_ergonomic_superellipse_grip_screw_pin_watertight_under_10s(self):
        with tempfile.TemporaryDirectory(prefix="parallax_v8_cad_") as td:
            driver = os.path.join(td, "_cad_driver.py")
            with open(driver, "w", encoding="utf-8") as fh:
                fh.write(_CAD_V8_DRIVER)

            t_wall0 = time.perf_counter()
            proc = subprocess.run(
                [CAD_PYTHON, driver, TOOLS_DIR],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            wall_s = time.perf_counter() - t_wall0
            line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("V8_CAD_RESULT ")), None)
            self.assertIsNotNone(
                line,
                f"build123d CPU CAD driver failed (code {proc.returncode}):\nSTDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
            )
            data = json.loads(line[len("V8_CAD_RESULT ") :])

            # Valid watertight solids built on CPU in < 10s (excluding cold OpenCASCADE DLL import)
            self.assertLess(
                data["geom_s"],
                10.0,
                f"CAD geometry build too slow: {data['geom_s']}s (import={data['import_s']}s, wall={wall_s:.2f}s)",
            )
            self.assertTrue(data["grip_valid"])
            self.assertGreater(data["grip_volume_mm3"], 50000.0)
            self.assertEqual(data["grip_solids"], 1)
            self.assertTrue(data["screw_valid"])
            self.assertGreater(data["screw_volume_mm3"], 20.0)
            self.assertTrue(data["pin_valid"])
            self.assertGreater(data["pin_volume_mm3"], 100.0)
            self.assertEqual(data["tess_open_edges"], 0, "Lofted superellipse grip tessellation must be watertight!")

            # Real build123d ergonomic superellipse grip MUST pass our anti-brick craft gate!
            ab = CA.audit_anti_brick_craft(
                [{"name": "PistolGrip", "verts": data["verts"], "faces": data["tris"]}],
                asset_kind="weapon",
            )
            self.assertTrue(ab["passed"], f"Contoured build123d superellipse grip should pass anti-brick gate: {ab}")
            self.assertEqual(ab["flat_slab_count"], 0)
            self.assertEqual(ab["score"], 100.0)


if __name__ == "__main__":
    unittest.main()
