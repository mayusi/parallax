"""Pure-Python + Blender 5.2 tests for kit/blender/uv_autoseam.py (Phase 5.1)."""

import json
import math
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

import cad_check  # noqa: E402
import uv_autoseam as UA  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class TestUVAutoSeamPure(unittest.TestCase):
    def test_seam_costs_prefer_sharp_concave_underside_and_occluded(self):
        # Build 4 edge pairs with identical edge lengths (1.0):
        # e0: smooth front-facing (-Y) hero edge
        # e1: sharp 90-deg convex edge on front
        # e2: smooth underside (-Z) edge
        # e3: concave 90-deg crease facing front
        # e4: smooth front-facing edge with high ambient occlusion (0.95)
        verts = np.array(
            [
                # e0: smooth front (-Y)
                [0.0, 0.0, 0.0], [0.0, 0.0, 1.0], [-1.0, 0.0, 0.5], [1.0, 0.0, 0.5],
                # e1: sharp 90-deg convex corner
                [5.0, 0.0, 0.0], [5.0, 0.0, 1.0], [4.0, 0.0, 0.5], [5.0, 1.0, 0.5],
                # e2: smooth underside (-Z)
                [10.0, 0.0, 0.0], [11.0, 0.0, 0.0], [10.5, 1.0, 0.0], [10.5, -1.0, 0.0],
                # e3: concave 90-deg groove
                [15.0, 0.0, 0.0], [15.0, 0.0, 1.0], [14.0, 0.0, 0.5], [15.0, -1.0, 0.5],
                # e4: smooth front (-Y) but heavily occluded
                [20.0, 0.0, 0.0], [20.0, 0.0, 1.0], [19.0, 0.0, 0.5], [21.0, 0.0, 0.5],
            ],
            dtype=np.float64,
        )
        faces = [
            # e0: both normals (0, -1, 0)
            (0, 1, 2), (1, 0, 3),
            # e1: n0=(0,-1,0), n1=(1,0,0) -> convex sharp
            (4, 5, 6), (5, 4, 7),
            # e2: both normals (0, 0, -1) (true underside)
            (8, 10, 9), (9, 11, 8),
            # e3: n0=(0,-1,0), n1=(-1,0,0) -> concave (c1=(15,-0.33,0.5) has -y so (c1-c0).n0 > 0)
            (12, 13, 14), (12, 15, 13),
            # e4: both normals (0, -1, 0)
            (16, 17, 18), (17, 16, 19),
        ]
        edges = np.array([[0, 1], [4, 5], [8, 9], [12, 13], [16, 17]], dtype=np.int64)
        edge_faces = [(0, 1), (2, 3), (4, 5), (6, 7), (8, 9)]
        occlusion = np.zeros(len(verts), dtype=np.float64)
        occlusion[16:20] = 0.95

        costs = UA.compute_edge_seam_costs(verts, faces, edges, edge_faces, occlusion=occlusion)
        self.assertEqual(costs.shape, (5,))
        self.assertTrue(np.all(costs > 0.0))

        c_front_smooth, c_sharp, c_under, c_concave, c_occluded = costs
        self.assertLess(c_sharp, c_front_smooth * 0.25)
        self.assertLess(c_under, c_front_smooth * 0.15)
        self.assertLess(c_concave, c_sharp)
        self.assertLess(c_occluded, c_front_smooth * 0.40)

    def test_route_dijkstra_seam_avoids_high_cost_front(self):
        # Diamond graph from v0 to v3:
        # Short direct front edge e0: (0, 3) cost 8.0
        # Back/underside 3-edge route e1:(0,1)=0.3, e2:(1,2)=0.3, e3:(2,3)=0.3 (total 0.9)
        edges = np.array([[0, 3], [0, 1], [1, 2], [2, 3]], dtype=np.int64)
        adj = UA.build_vertex_adjacency(4, edges)
        costs = np.array([8.0, 0.3, 0.3, 0.3], dtype=np.float64)

        path = UA.route_dijkstra_seam(adj, costs, 0, 3)
        self.assertEqual(path, [1, 2, 3])

        # Multi-target Dijkstra stops at cheapest goal
        path_multi = UA.route_dijkstra_seam(adj, costs, 0, {2, 3})
        self.assertEqual(path_multi, [1, 2])

        # Same start & goal returns empty
        self.assertEqual(UA.route_dijkstra_seam(adj, costs, 1, 1), [])

        # Disconnected vertex returns empty
        adj_disc = UA.build_vertex_adjacency(5, edges)
        self.assertEqual(UA.route_dijkstra_seam(adj_disc, costs, 0, 4), [])

    def test_measure_uv_stretch_isometric_vs_stretched_vs_crushed(self):
        # Unit square quad in XY
        verts = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], dtype=np.float64)
        faces = [(0, 1, 2, 3)]

        # 1. Exact isometric UV
        uv_iso = [np.array([[0.0, 0.0], [0.5, 0.0], [0.5, 0.5], [0.0, 0.5]])]
        m_iso = UA.measure_uv_stretch(verts, faces, uv_iso)
        self.assertAlmostEqual(m_iso["area_stretch"], 0.0, places=5)
        self.assertAlmostEqual(m_iso["angle_stretch"], 0.0, places=5)
        self.assertAlmostEqual(m_iso["max_stretch"], 0.0, places=5)
        self.assertEqual(m_iso["crushed_share"], 0.0)

        # 2. 2:1 aspect ratio stretch
        uv_st = [np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 0.5], [0.0, 0.5]])]
        m_st = UA.measure_uv_stretch(verts, faces, uv_st)
        self.assertAlmostEqual(m_st["angle_stretch"], 0.5, places=3)
        self.assertGreater(m_st["max_stretch"], 0.45)

        # 3. Crushed zero-area UV
        uv_crush = [np.array([[0.2, 0.2], [0.2, 0.2], [0.2, 0.2], [0.2, 0.2]])]
        m_cr = UA.measure_uv_stretch(verts, faces, uv_crush)
        self.assertEqual(m_cr["crushed_share"], 1.0)
        self.assertEqual(m_cr["max_stretch"], 1.0)


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import uv_autoseam as UA


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_capsule(name="Capsule"):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=16, radius=0.4)
    for v in bm.verts:
        if v.co.z > 0.0:
            v.co.z += 0.45
        elif v.co.z < 0.0:
            v.co.z -= 0.45
    for f in bm.faces:
        f.smooth = True
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_torus(name="Torus"):
    bpy.ops.mesh.primitive_torus_add(
        major_segments=32,
        minor_segments=16,
        major_radius=0.8,
        minor_radius=0.25,
    )
    obj = bpy.context.active_object
    obj.name = name
    for p in obj.data.polygons:
        p.use_smooth = True
    return obj


def make_beveled_cylinder(name="BeveledCyl"):
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=24,
        radius1=0.45,
        radius2=0.45,
        depth=1.2,
    )
    for f in bm.faces:
        f.smooth = True
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    # Apply subtle bevel so caps have chamfered/sharp rim transitions
    mod = obj.modifiers.new("Bevel", "BEVEL")
    mod.width = 0.03
    mod.segments = 1
    mod.limit_method = "ANGLE"
    mod.angle_limit = math.radians(35.0)
    mod.use_clamp_overlap = True
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=mod.name)
    return obj


def seam_y_bias(obj):
    # Compute mean Y of non-sharp Dijkstra seam midpoints (+Y is back, -Y is hero front)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    ys = []
    zs = []
    for e in bm.edges:
        if e.seam and e.smooth:
            mid = 0.5 * (e.verts[0].co + e.verts[1].co)
            ys.append(float(mid.y))
            zs.append(float(mid.z))
    bm.free()
    return {
        "mean_y": round(sum(ys) / len(ys), 4) if ys else 0.0,
        "mean_z": round(sum(zs) / len(zs), 4) if zs else 0.0,
        "count": len(ys),
    }


clear_scene()
results = {}

for label, builder in (
    ("capsule", make_capsule),
    ("torus", make_torus),
    ("beveled_cylinder", make_beveled_cylinder),
):
    obj = builder()
    res = UA.auto_place_seams(
        obj,
        sharp_angle_deg=35.0,
        max_stretch=0.05,
        occlusion_rays=8,
        unwrap=True,
    )
    bias = seam_y_bias(obj)
    results[label] = {"report": res, "seam_bias": bias}

print("UV_AUTOSEAM_RESULT " + json.dumps(results))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestUVAutoSeamBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
            cls.driver_path = fh.name
        try:
            proc = subprocess.run(
                [
                    BLENDER,
                    "-b",
                    "--factory-startup",
                    "--python-exit-code",
                    "2",
                    "-P",
                    cls.driver_path,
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
        finally:
            if os.path.isfile(cls.driver_path):
                os.remove(cls.driver_path)
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("UV_AUTOSEAM_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("UV_AUTOSEAM_RESULT "):])

    def test_capsule_hides_seam_and_meets_stretch_target(self):
        rep = self.data["capsule"]["report"]
        bias = self.data["capsule"]["seam_bias"]
        self.assertGreater(rep["dijkstra_seams"], 0, rep)
        self.assertLessEqual(rep["max_stretch"], 0.05, rep)
        self.assertEqual(rep["crushed_share"], 0.0, rep)
        # Smooth Dijkstra seams avoid hero front (-Y): mean Y should be >= 0 (back side)
        self.assertGreaterEqual(bias["mean_y"], 0.0, bias)
        self.assertGreaterEqual(rep["hidden_seam_share"], 0.60, rep)

    def test_torus_opens_genus_one_cleanly(self):
        rep = self.data["torus"]["report"]
        bias = self.data["torus"]["seam_bias"]
        self.assertGreater(rep["dijkstra_seams"], 0, rep)
        self.assertLessEqual(rep["max_stretch"], 0.05, rep)
        self.assertEqual(rep["crushed_share"], 0.0, rep)
        # Torus seams favor underside (-Z) or back (+Y)
        self.assertTrue(bias["mean_z"] <= 0.05 or bias["mean_y"] >= -0.05, bias)

    def test_beveled_cylinder_syncs_sharp_and_opens_tube(self):
        rep = self.data["beveled_cylinder"]["report"]
        bias = self.data["beveled_cylinder"]["seam_bias"]
        self.assertGreater(rep["sharp_seams"], 0, rep)
        self.assertGreater(rep["dijkstra_seams"], 0, rep)
        self.assertLessEqual(rep["max_stretch"], 0.05, rep)
        self.assertEqual(rep["crushed_share"], 0.0, rep)
        self.assertGreaterEqual(bias["mean_y"], 0.0, bias)


if __name__ == "__main__":
    unittest.main()
