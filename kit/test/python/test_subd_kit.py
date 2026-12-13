"""Pure-Python + Blender 5.2 tests for kit/blender/rbx_subd_kit.py (Phase 3.1)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import rbx_subd_kit as SK  # noqa: E402

BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class TestSubdKitPure(unittest.TestCase):
    def test_adaptive_segments_monotonic_and_bounded(self):
        small = SK.adaptive_segments(6.0, tier="hero", min_seg=8, max_seg=64)
        med = SK.adaptive_segments(60.0, tier="hero", min_seg=8, max_seg=64)
        large = SK.adaptive_segments(300.0, tier="hero", min_seg=8, max_seg=64)
        huge = SK.adaptive_segments(2000.0, tier="hero", min_seg=8, max_seg=64)

        self.assertGreaterEqual(small, 8)
        self.assertLessEqual(huge, 64)
        self.assertLessEqual(small, med)
        self.assertLessEqual(med, large)
        self.assertLessEqual(large, huge)
        for seg in (small, med, large, huge):
            self.assertEqual(seg % 4, 0)

        # Tier ordering: hero >= standard >= background
        s_hero = SK.adaptive_segments(180.0, tier="hero")
        s_std = SK.adaptive_segments(180.0, tier="standard")
        s_bg = SK.adaptive_segments(180.0, tier="background")
        self.assertGreaterEqual(s_hero, s_std)
        self.assertGreaterEqual(s_std, s_bg)

    def test_mm_to_units(self):
        self.assertAlmostEqual(SK.mm_to_units(280.0, "studs"), 1.0, places=6)
        self.assertAlmostEqual(SK.mm_to_units(1000.0, "meters"), 1.0, places=6)
        self.assertAlmostEqual(SK.mm_to_units(10.0, "mm"), 10.0, places=6)
        self.assertAlmostEqual(SK.mm_to_units(50.0, 100.0), 0.5, places=6)

    def test_coons_quad_grid_all_quads(self):
        outline = [(0.1, 0.1), (0.8, 0.15), (0.75, 0.85), (0.15, 0.8)]
        grid, uv, faces = SK.coons_quad_grid(outline, nu=6, nv=5)
        self.assertEqual(grid.shape, (6, 7, 2))
        self.assertEqual(uv.shape, (6, 7, 2))
        self.assertEqual(len(faces), 30)
        self.assertTrue(all(len(f) == 4 for f in faces))

        # 6-sided polygon also maps to 100% quads
        hex_pts = [(np.cos(a), np.sin(a)) for a in np.linspace(0, 2 * np.pi, 6, endpoint=False)]
        _g2, _u2, faces2 = SK.coons_quad_grid(hex_pts, nu=4, nv=4)
        self.assertEqual(len(faces2), 16)
        self.assertTrue(all(len(f) == 4 for f in faces2))

    def test_ribbon_geometry_pure(self):
        t = np.linspace(0.0, 1.0, 12)
        spine = np.stack([0.2 * np.sin(np.pi * t), t, 0.15 * np.cos(np.pi * t)], axis=1)
        verts, uvs, faces = SK.ribbon_geometry(spine, widths=(0.12, 0.04), twist_deg=45.0, across=2)
        self.assertEqual(verts.shape, (12 * 3, 3))
        self.assertEqual(uvs.shape, (12 * 3, 2))
        self.assertEqual(len(faces), 11 * 2)
        self.assertTrue(all(len(f) == 4 for f in faces))
        self.assertAlmostEqual(float(uvs[:, 1].min()), 0.0, places=5)
        self.assertAlmostEqual(float(uvs[:, 1].max()), 1.0, places=5)


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_JSON = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import rbx_subd_kit as SK
import topo_audit as TA

bpy.ops.wm.read_factory_settings(use_empty=True)

# 1. patch_loft: compound-curved helmet / armor dome (closed_u=True, subdiv_levels=1)
sections = []
ring_n = SK.adaptive_segments(220.0, tier="standard", min_seg=16, max_seg=32)
z_levels = [0.0, 0.18, 0.42, 0.68, 0.90, 1.04]
rx_levels = [0.52, 0.62, 0.60, 0.48, 0.28, 0.08]
ry_levels = [0.66, 0.76, 0.72, 0.56, 0.34, 0.10]
for z, rx, ry in zip(z_levels, rx_levels, ry_levels):
    ring = []
    for k in range(ring_n):
        ang = 2.0 * math.pi * k / ring_n
        ring.append((rx * math.cos(ang), ry * math.sin(ang), z))
    sections.append(ring)

guide_dome = SK.patch_loft("GuideDome", sections, closed_u=True, closed_v=False, subdiv_levels=1)
loft_audit = TA.audit_object(guide_dome, profile="hardsurface")

# 2. panel_on_guide_shell: two compound-curved armor plates on the guide dome (UV outline + 3D outline)
panel_uv = SK.panel_on_guide_shell(
    "ArmorPlate_UV",
    guide_dome,
    outline_3d_or_uv=((0.10, 0.18), (0.42, 0.78)),
    thickness_mm=14.0,
    bevel_mm=2.5,
    unit_scale="studs",
    gap_mm=3.0,
    grid_res=8,
)
panel_uv_audit = TA.audit_object(panel_uv, profile="hardsurface")

# 3D outline panel on the opposite side of the dome
panel_3d = SK.panel_on_guide_shell(
    "ArmorPlate_3D",
    guide_dome,
    outline_3d_or_uv=[
        (-0.56, -0.35, 0.22),
        (-0.56, 0.35, 0.22),
        (-0.34, 0.26, 0.80),
        (-0.34, -0.26, 0.80),
    ],
    thickness_mm=14.0,
    bevel_mm=2.5,
    unit_scale="studs",
    gap_mm=3.0,
    grid_res=8,
)
panel_3d_audit = TA.audit_object(panel_3d, profile="hardsurface")

# 3. tapered_ribbon: curved armor strap / trim ribbon
spine = [
    (0.0, -0.75 + 1.5 * (i / 10.0), 0.25 + 0.45 * math.sin(math.pi * i / 10.0))
    for i in range(11)
]
ribbon = SK.tapered_ribbon("ArmorStrap", spine, widths=(0.14, 0.06), twist_deg=35.0, across=2)
ribbon_audit = TA.audit_object(ribbon, profile="hardsurface")

# 4. insert_holding_loops on a sharp hard-surface box cage + verify SubD cage stays 100% quad
bm_box = bmesh.new()
bmesh.ops.create_cube(bm_box, size=0.6)
me_box = bpy.data.meshes.new("HoldingCage")
bm_box.to_mesh(me_box)
bm_box.free()
box_obj = bpy.data.objects.new("HoldingCage", me_box)
bpy.context.scene.collection.objects.link(box_obj)
hold_info = SK.insert_holding_loops(box_obj, angle_deg=35.0, offset_mm=12.0, unit_scale="studs")
hold_audit = TA.audit_object(box_obj, profile="hardsurface")

payload = {
    "loft": {
        "faces": len(guide_dome.data.polygons),
        "has_uv": guide_dome.data.uv_layers.active is not None,
        "audit": loft_audit,
    },
    "panel_uv": {
        "faces": len(panel_uv.data.polygons),
        "has_uv": panel_uv.data.uv_layers.active is not None,
        "has_wn_mod": any(m.type == "WEIGHTED_NORMAL" and m.keep_sharp for m in panel_uv.modifiers),
        "audit": panel_uv_audit,
    },
    "panel_3d": {
        "faces": len(panel_3d.data.polygons),
        "has_uv": panel_3d.data.uv_layers.active is not None,
        "has_wn_mod": any(m.type == "WEIGHTED_NORMAL" and m.keep_sharp for m in panel_3d.modifiers),
        "audit": panel_3d_audit,
    },
    "ribbon": {
        "faces": len(ribbon.data.polygons),
        "has_uv": ribbon.data.uv_layers.active is not None,
        "audit": ribbon_audit,
    },
    "holding": {
        "info": hold_info,
        "audit": hold_audit,
    },
}
with open(OUT_JSON, "w", encoding="utf-8") as fh:
    json.dump(payload, fh, indent=2)
"""


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestSubdKitBlender(unittest.TestCase):
    def test_blender_subd_primitives_and_topo_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver_py = os.path.join(tmp, "driver_subd.py")
            out_json = os.path.join(tmp, "out_subd.json")
            with open(driver_py, "w", encoding="utf-8") as fh:
                fh.write(_BLENDER_DRIVER)

            proc = subprocess.run(
                [BLENDER, "-b", "--factory-startup", "-P", driver_py, "--", ROOT, out_json],
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 0, f"Blender failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            with open(out_json, encoding="utf-8") as fh:
                res = json.load(fh)

            # 1. patch_loft: 100% quads, UVs present, topo_audit pass
            self.assertTrue(res["loft"]["has_uv"])
            self.assertEqual(res["loft"]["audit"]["arity"]["quad_rate"], 1.0)
            self.assertEqual(res["loft"]["audit"]["arity"]["ngons"], 0)
            self.assertTrue(res["loft"]["audit"]["pass"], res["loft"]["audit"]["issues"])

            # 2. panel_on_guide_shell (both UV and 3D outlines): pass topo_audit + WeightedNormal(keep_sharp=True)
            for key in ("panel_uv", "panel_3d"):
                p = res[key]
                self.assertTrue(p["has_uv"], key)
                self.assertTrue(p["has_wn_mod"], f"{key} missing WeightedNormal(keep_sharp=True)")
                self.assertEqual(p["audit"]["arity"]["ngons"], 0, key)
                self.assertGreaterEqual(p["audit"]["arity"]["quad_rate"], 0.95, key)
                self.assertEqual(p["audit"]["sharp_seam"]["sync_rate"], 1.0, key)
                self.assertTrue(p["audit"]["pass"], f"{key} failed topo_audit: {p['audit']['issues']}")

            # 3. tapered_ribbon: 100% quads, UVs present, topo_audit pass
            self.assertTrue(res["ribbon"]["has_uv"])
            self.assertEqual(res["ribbon"]["audit"]["arity"]["quad_rate"], 1.0)
            self.assertTrue(res["ribbon"]["audit"]["pass"], res["ribbon"]["audit"]["issues"])

            # 4. insert_holding_loops: real 2-segment profile=1.0 holding loops, 100% quad cage
            h = res["holding"]["info"]
            self.assertEqual(h["sharp_edges_found"], 12)
            self.assertEqual(h["segments"], 2)
            self.assertEqual(h["profile"], 1.0)
            self.assertGreater(h["after_faces"], h["before_faces"])
            self.assertEqual(h["ngons"], 0)
            self.assertEqual(h["quad_rate"], 1.0)
            self.assertEqual(res["holding"]["audit"]["arity"]["ngons"], 0)


if __name__ == "__main__":
    unittest.main()
