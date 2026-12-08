"""Pure-Python + headless Blender 5.2 tests for foliage_builder.py and cloth_deform.py."""

from __future__ import annotations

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
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import cloth_deform as CD  # noqa: E402
import foliage_builder as FB  # noqa: E402
import topo_deform as TD  # noqa: E402

try:
    import cad_check  # noqa: E402

    _DETECTED_BLENDER = cad_check.blender()
except Exception:
    _DETECTED_BLENDER = None

BLENDER = _DETECTED_BLENDER or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class TestFoliageClothPure(unittest.TestCase):
    def test_oak_and_pine_leaf_atlas_synthesis_and_overdraw(self):
        oak = FB.synthesize_leaf_cluster_atlas(res=256, species="oak", seed=42)
        self.assertEqual(oak["species"], "oak")
        self.assertEqual(oak["albedo"].shape, (256, 256, 3))
        self.assertEqual(oak["alpha"].shape, (256, 256))
        self.assertEqual(oak["normal"].shape, (256, 256, 3))
        self.assertEqual(oak["roughness"].shape, (256, 256))
        self.assertEqual(oak["subsurface"].shape, (256, 256))
        # Tight-trimmed alpha hull cuts > 80% of transparent corner overdraw with 100% opaque coverage
        self.assertGreater(oak["overdraw"]["overdraw_reduction_pct"], 80.0)
        self.assertGreaterEqual(oak["overdraw"]["opaque_coverage_pct"], 99.5)
        self.assertGreater(float(oak["subsurface"][oak["alpha"] > 0.5].mean()), 0.45)

        pine = FB.synthesize_leaf_cluster_atlas(res=256, species="pine", seed=42)
        self.assertEqual(pine["species"], "pine")
        self.assertGreater(pine["overdraw"]["overdraw_reduction_pct"], 80.0)
        self.assertGreaterEqual(pine["overdraw"]["opaque_coverage_pct"], 99.5)

    def test_branch_skeleton_plan_deterministic(self):
        p1 = FB.plan_branch_skeleton(height_m=3.2, trunk_radius_m=0.18, levels=3, seed=42)
        p2 = FB.plan_branch_skeleton(height_m=3.2, trunk_radius_m=0.18, levels=3, seed=42)
        self.assertEqual(len(p1["branches"]), len(p2["branches"]))
        self.assertEqual(len(p1["twig_tips"]), len(p2["twig_tips"]))
        self.assertGreaterEqual(len(p1["branches"]), 15)
        self.assertGreaterEqual(len(p1["twig_tips"]), 25)
        self.assertEqual(p1["twig_tips"][0]["position"], p2["twig_tips"][0]["position"])

    def test_cape_surface_symmetry_and_skin_weights(self):
        surf = CD.evaluate_cape_surface_grid(shoulder_width_m=0.44, length_m=0.85, u_segs=18, v_segs=22)
        pts = surf["pts"]
        # Exact bilateral symmetry across X=0
        err_x = np.abs(pts[:, :, 0] + pts[:, ::-1, 0]).max()
        err_y = np.abs(pts[:, :, 1] - pts[:, ::-1, 1]).max()
        err_z = np.abs(pts[:, :, 2] - pts[:, ::-1, 2]).max()
        self.assertLess(err_x, 1e-9)
        self.assertLess(err_y, 1e-9)
        self.assertLess(err_z, 1e-9)

        # Skin weights pass audit_skin_weights cleanly
        v_flat = surf["V"].ravel()
        w_mat = CD.compute_cape_bone_weights(v_flat)
        edges = []
        nv1, nu1 = surf["V"].shape
        for j in range(nv1):
            for i in range(nu1):
                cur = j * nu1 + i
                if i + 1 < nu1:
                    edges.append((cur, cur + 1))
                if j + 1 < nv1:
                    edges.append((cur, cur + nu1))
        rep = TD.audit_skin_weights(w_mat, max_influences=4, tol=1e-3, edges=edges)
        self.assertTrue(rep["pass"], rep["issues"])
        self.assertLessEqual(rep["max_influences_found"], 2)
        self.assertEqual(rep["detached_leak_verts"], [])


_BLENDER_DRIVER = r"""
import json
import os
import sys

import bmesh
import bpy

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import cloth_deform as CD
import foliage_builder as FB
import topo_audit as TA
import topo_deform as TD

bpy.ops.wm.read_factory_settings(use_empty=True)

# 1. Foliage Skeleton + Volumetric Canopy
trunk, tips = FB.build_quad_branch_skeleton("TestOak", height_m=3.2, trunk_radius_m=0.18, levels=3, seed=42)
atlas = FB.synthesize_leaf_cluster_atlas(res=256, species="oak", seed=42)
canopy = FB.populate_volumetric_canopy(trunk, tips, atlas, cards_per_tip=4, seed=42)

trunk_topo = TA.audit_object(trunk, profile="hardsurface", unit_scale="meters")
canopy_topo = TA.audit_object(canopy, profile="hardsurface", unit_scale="meters")
has_wind_attr = canopy.data.color_attributes.get("wind_weight") is not None

# 2. Draped Cape + Armature + Torso Body Proxy + Multi-Pose Verification
# Create a smooth torso cylinder centered at (0, +0.06, -0.35), radius 0.12 (front of cape at y=-0.11)
bm_body = bmesh.new()
bmesh.ops.create_icosphere(bm_body, subdivisions=2, radius=0.11)
for v in bm_body.verts:
    v.co.x *= 1.45
    v.co.y *= 0.90
    v.co.z = v.co.z * 2.6 - 0.36
    v.co.y += 0.05
me_body = bpy.data.meshes.new("TorsoProxy")
bm_body.to_mesh(me_body)
bm_body.free()
body_obj = bpy.data.objects.new("TorsoProxy", me_body)
bpy.context.scene.collection.objects.link(body_obj)

cape = CD.build_draped_cape("TestCape", shoulder_width_m=0.44, length_m=0.85, u_segs=18, v_segs=22, hem_thickness_mm=3.0)
arm = CD.build_cape_armature("TestCapeRig", cape_obj=cape, length_m=0.85)

cape_topo = TA.audit_object(cape, profile="organic", axis="X", unit_scale="meters")
cape_skin = TD.audit_object_skin_weights(cape, max_influences=4, tol=1e-3)
drape_res = CD.verify_cloth_pose_drape(cape, arm, body_obj=body_obj, poses_deg=(0.0, 35.0, 70.0))

# Check hem moved further back (-Y) at 70 deg vs 0 deg
p0_y = float(min(v.co.y for v in cape.data.vertices))
# Pose to 70 deg briefly to verify wind sweeps outward (-Y)
for pb in arm.pose.bones:
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = (-0.30, 0.0, 0.0)
bpy.context.view_layer.update()
dg = bpy.context.evaluated_depsgraph_get()
ev = cape.evaluated_get(dg)
em = ev.to_mesh()
p70_y = float(min((ev.matrix_world @ v.co).y for v in em.vertices))
ev.to_mesh_clear()

payload = {
    "trunk_topo": {
        "pass": bool(trunk_topo["pass"]),
        "issues": trunk_topo["issues"],
        "quad_rate": trunk_topo["arity"]["quad_rate"],
        "ngons": trunk_topo["arity"]["ngons"],
        "slivers": trunk_topo["slivers"]["count"],
        "star_poles": trunk_topo["poles"]["star_pole_count"],
        "sharp_seam_sync": trunk_topo["sharp_seam"]["sync_rate"],
    },
    "canopy": {
        "pass": bool(canopy_topo["pass"]),
        "issues": canopy_topo["issues"],
        "ngons": canopy_topo["arity"]["ngons"],
        "card_count": int(canopy["card_count"]),
        "overdraw_reduction_pct": float(canopy["overdraw_reduction_pct"]),
        "mean_radial_alignment": float(canopy["mean_radial_alignment"]),
        "has_wind_attr": bool(has_wind_attr),
    },
    "cape_topo": {
        "pass": bool(cape_topo["pass"]),
        "issues": cape_topo["issues"],
        "quad_rate": cape_topo["arity"]["quad_rate"],
        "ngons": cape_topo["arity"]["ngons"],
        "slivers": cape_topo["slivers"]["count"],
        "star_poles": cape_topo["poles"]["star_pole_count"],
        "sharp_seam_sync": cape_topo["sharp_seam"]["sync_rate"],
        "symmetry": cape_topo["symmetry"]["rate"],
    },
    "cape_skin": cape_skin,
    "drape_res": drape_res,
    "p0_min_y": round(p0_y, 4),
    "p70_min_y": round(p70_y, 4),
}
print("FOLIAGE_CLOTH_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestFoliageClothBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="parallax_folcloth_test_")
        driver = os.path.join(cls._tmpdir.name, "_folcloth_driver.py")
        with open(driver, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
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
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("FOLIAGE_CLOTH_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender foliage/cloth test failed (code {proc.returncode}):\n"
                f"{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("FOLIAGE_CLOTH_RESULT ") :])

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_branch_skeleton_and_volumetric_canopy_blender(self):
        tt = self.data["trunk_topo"]
        self.assertTrue(tt["pass"], tt["issues"])
        self.assertEqual(tt["quad_rate"], 1.0)
        self.assertEqual(tt["ngons"], 0)
        self.assertEqual(tt["slivers"], 0)
        self.assertEqual(tt["star_poles"], 0)
        self.assertEqual(tt["sharp_seam_sync"], 1.0)

        cn = self.data["canopy"]
        self.assertTrue(cn["pass"], cn["issues"])
        self.assertEqual(cn["ngons"], 0)
        self.assertGreaterEqual(cn["card_count"], 100)
        self.assertGreater(cn["overdraw_reduction_pct"], 80.0)
        self.assertGreaterEqual(cn["mean_radial_alignment"], 0.99)
        self.assertTrue(cn["has_wind_attr"])

    def test_draped_cape_topology_skin_and_multipose_drape(self):
        ct = self.data["cape_topo"]
        self.assertTrue(ct["pass"], ct["issues"])
        self.assertEqual(ct["quad_rate"], 1.0)
        self.assertEqual(ct["ngons"], 0)
        self.assertEqual(ct["slivers"], 0)
        self.assertEqual(ct["star_poles"], 0)
        self.assertEqual(ct["sharp_seam_sync"], 1.0)
        self.assertGreaterEqual(ct["symmetry"], 0.99)

        skin = self.data["cape_skin"]
        self.assertTrue(skin["pass"], skin["issues"])
        self.assertLessEqual(skin["max_influences_found"], 4)
        self.assertEqual(skin["detached_leak_verts"], [])
        self.assertEqual(skin["unnormalized_verts"], [])

        drape = self.data["drape_res"]
        self.assertTrue(drape["pass"], drape["issues"])
        self.assertEqual(drape["total_inverted_faces"], 0)
        self.assertEqual(drape["total_collapsed_faces"], 0)
        self.assertEqual(drape["total_severe_penetrations"], 0)
        self.assertLess(self.data["p70_min_y"], self.data["p0_min_y"])


if __name__ == "__main__":
    unittest.main()
