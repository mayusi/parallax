"""Pure-Python + headless Blender 5.2 tests for kit/blender/topo_deform.py."""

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

import topo_deform as TD  # noqa: E402

try:
    import cad_check  # noqa: E402

    _DETECTED_BLENDER = cad_check.blender()
except Exception:
    _DETECTED_BLENDER = None

BLENDER = _DETECTED_BLENDER or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class TestTopoDeformPure(unittest.TestCase):
    def test_clean_skin_weights_pass_all_formats(self):
        # 6-vertex connected strip smoothly weighted between bone 0 and bone 1
        edges = [(i, i + 1) for i in range(5)]
        mat = np.array(
            [
                [1.0, 0.0],
                [0.8, 0.2],
                [0.5, 0.5],
                [0.2, 0.8],
                [0.0, 1.0],
                [0.0, 1.0],
            ],
            dtype=np.float64,
        )
        rep = TD.audit_skin_weights(mat, max_influences=4, tol=1e-3, edges=edges)
        self.assertTrue(rep["pass"], rep["issues"])
        self.assertEqual(rep["vert_count"], 6)
        self.assertEqual(rep["max_influences_found"], 2)
        self.assertEqual(rep["over_influence_verts"], [])
        self.assertEqual(rep["unnormalized_verts"], [])
        self.assertEqual(rep["zero_weight_verts"], [])
        self.assertEqual(rep["detached_leak_verts"], [])

        # Dict representation
        dict_weights = [
            {"Upper": 1.0},
            {"Upper": 0.75, "Lower": 0.25},
            {"Upper": 0.25, "Lower": 0.75},
            {"Lower": 1.0},
        ]
        rep_d = TD.audit_skin_weights(dict_weights, edges=[(0, 1), (1, 2), (2, 3)])
        self.assertTrue(rep_d["pass"], rep_d["issues"])

        # Tuple-pair representation
        pair_weights = [[("Upper", 1.0)], [("Upper", 0.5), ("Lower", 0.5)], [("Lower", 1.0)]]
        rep_p = TD.audit_skin_weights(pair_weights, edges=[(0, 1), (1, 2)])
        self.assertTrue(rep_p["pass"], rep_p["issues"])

    def test_over_influence_limit_detected(self):
        mat = np.array(
            [
                [0.2, 0.2, 0.2, 0.2, 0.2],  # 5 influences > 4
                [0.5, 0.5, 0.0, 0.0, 0.0],
            ],
            dtype=np.float64,
        )
        rep = TD.audit_skin_weights(mat, max_influences=4)
        self.assertFalse(rep["pass"])
        self.assertEqual(rep["max_influences_found"], 5)
        self.assertEqual(rep["over_influence_verts"], [0])

    def test_unnormalized_and_zero_weight_detected(self):
        mat = np.array(
            [
                [1.0, 0.0],
                [0.4, 0.3],  # sum = 0.70 (unnormalized)
                [0.0, 0.0],  # zero weight
                [0.7, 0.6],  # sum = 1.30 (unnormalized)
            ],
            dtype=np.float64,
        )
        rep = TD.audit_skin_weights(mat, tol=1e-3)
        self.assertFalse(rep["pass"])
        self.assertEqual(rep["unnormalized_verts"], [1, 3])
        self.assertEqual(rep["zero_weight_verts"], [2])

    def test_detached_weight_leak_detected(self):
        # Chain 0-1-2-3-4-5-6-7:
        # Bone 0 legitimately owns verts 0..2, Bone 1 owns verts 3..7.
        # Vertex 7 has a detached stray weight leak (0.15) from Bone 0!
        edges = [(i, i + 1) for i in range(7)]
        mat = np.array(
            [
                [1.0, 0.0],
                [1.0, 0.0],
                [0.6, 0.4],
                [0.0, 1.0],
                [0.0, 1.0],
                [0.0, 1.0],
                [0.0, 1.0],
                [0.15, 0.85],  # detached leak from bone 0!
            ],
            dtype=np.float64,
        )
        rep = TD.audit_skin_weights(mat, edges=edges)
        self.assertFalse(rep["pass"])
        self.assertEqual(rep["detached_leak_verts"], [7])
        self.assertIn("0", rep["detached_leaks_by_bone"])
        self.assertEqual(rep["detached_leaks_by_bone"]["0"], [7])


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import topo_audit as TA
import topo_deform as TD


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def build_bare_quad_tube(name="BareTube", radius=0.12, length=1.2, segs=16):
    bm = bmesh.new()
    rings = []
    for z in (0.0, 0.25, 0.95, length):
        ring = []
        for k in range(segs):
            a = 2.0 * math.pi * k / segs
            ring.append(bm.verts.new((radius * math.cos(a), radius * math.sin(a), z)))
        rings.append(ring)
    for ri in range(len(rings) - 1):
        for k in range(segs):
            kn = (k + 1) % segs
            bm.faces.new((rings[ri][k], rings[ri][kn], rings[ri + 1][kn], rings[ri + 1][k]))
    bm.normal_update()
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


clear_scene()

# 1. Test insert_joint_loops on a bare quad tube with a wide gap across the elbow at z=0.6
tube = build_bare_quad_tube()
insert_res = TD.insert_joint_loops(tube, joint_centers=[(0.0, 0.0, 0.6)], axis="Z", band_radius=0.14, rings=3)
tube_zone = TD.audit_deformation_zones(tube, joint_centers=[(0.0, 0.0, 0.6)], band_radius=0.18)

# 2. Test full deformable limb fixture (mesh + 2-bone armature + 3-loop joint + smooth weights)
limb, arm = TD.build_deformable_limb_fixture(name="DeformLimb", radius=0.12, length=1.2, rings_per_joint=3)
limb_zone = TD.audit_deformation_zones(limb, joint_centers=[(0.0, 0.0, 0.6)], band_radius=0.18)
skin_audit = TD.audit_object_skin_weights(limb, max_influences=4, tol=1e-3)
bend_res = TD.test_bend_deformation(limb, arm, "Lower", angle_deg=120.0, axis="X")
limb_topo = TA.audit_object(limb, profile="organic")

payload = {
    "status": "ok",
    "insert_res": insert_res,
    "tube_zone": tube_zone,
    "limb_zone": limb_zone,
    "skin_audit": skin_audit,
    "bend_res": bend_res,
    "limb_topo": {
        "pass": bool(limb_topo["pass"]),
        "issues": limb_topo["issues"],
        "quad_rate": limb_topo["arity"]["quad_rate"],
        "ngons": limb_topo["arity"]["ngons"],
        "tris": limb_topo["arity"]["tris"],
        "slivers": limb_topo["slivers"]["count"],
        "star_poles": limb_topo["poles"]["star_pole_count"],
        "max_valence": limb_topo["poles"]["max_valence"],
        "sharp_seam_sync": limb_topo["sharp_seam"]["sync_rate"],
        "sharp_without_seam": limb_topo["sharp_seam"]["sharp_without_seam"],
    },
}
print("TOPO_DEFORM_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestTopoDeformBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="parallax_deform_test_")
        driver = os.path.join(cls._tmpdir.name, "_deform_driver.py")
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
        cls.proc = proc
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("TOPO_DEFORM_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender topo_deform test failed (code {proc.returncode}):\n"
                f"{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("TOPO_DEFORM_RESULT ") :])

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_insert_joint_loops_clean_quads(self):
        ins = self.data["insert_res"]
        self.assertEqual(ins["joints_processed"], 1)
        self.assertEqual(ins["rings_inserted"], 3)
        self.assertEqual(ins["tri_count"], 0)
        self.assertEqual(ins["ngon_count"], 0)

        tz = self.data["tube_zone"]
        self.assertTrue(tz["pass"], tz["issues"])
        self.assertEqual(tz["quad_ratio"], 1.0)
        self.assertEqual(tz["tris"], 0)
        self.assertEqual(tz["ngons"], 0)
        self.assertEqual(tz["pole_ge5_count"], 0)
        self.assertEqual(tz["max_valence"], 4)
        self.assertGreaterEqual(tz["zone_verts"], 48)  # 3 rings x 16 verts

    def test_deformable_limb_fixture_and_120deg_bend(self):
        lz = self.data["limb_zone"]
        self.assertTrue(lz["pass"], lz["issues"])
        self.assertEqual(lz["quad_ratio"], 1.0)
        self.assertEqual(lz["tris"], 0)
        self.assertEqual(lz["ngons"], 0)
        self.assertEqual(lz["pole_ge5_count"], 0)
        self.assertEqual(lz["max_valence"], 4)
        self.assertGreaterEqual(lz["zone_verts"], 48)

        skin = self.data["skin_audit"]
        self.assertTrue(skin["pass"], skin["issues"])
        self.assertLessEqual(skin["max_influences_found"], 2)
        self.assertEqual(skin["unnormalized_verts"], [])
        self.assertEqual(skin["zero_weight_verts"], [])
        self.assertEqual(skin["detached_leak_verts"], [])

        bend = self.data["bend_res"]
        self.assertTrue(bend["pass"], bend["issues"])
        self.assertGreaterEqual(bend["volume_ratio"], 0.75)
        self.assertEqual(bend["collapsed_faces"], 0)
        self.assertEqual(bend["inverted_faces"], 0)
        self.assertFalse(bend["self_collapse"])
        self.assertGreaterEqual(bend["min_radius_ratio"], 0.30)

        topo = self.data["limb_topo"]
        self.assertTrue(topo["pass"], topo["issues"])
        self.assertEqual(topo["quad_rate"], 1.0)
        self.assertEqual(topo["ngons"], 0)
        self.assertEqual(topo["tris"], 0)
        self.assertEqual(topo["slivers"], 0)
        self.assertEqual(topo["star_poles"], 0)
        self.assertLessEqual(topo["max_valence"], 4)
        self.assertEqual(topo["sharp_seam_sync"], 1.0)
        self.assertEqual(topo["sharp_without_seam"], 0)


if __name__ == "__main__":
    unittest.main()
