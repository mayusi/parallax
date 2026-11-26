"""Blender integration + visual verification tests for Slice 1 (topo_audit.py + retopo_hardsurface.py)."""

import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))
import cad_check  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
OUT_DIR = os.path.join(ROOT, "build", "_verify_slice1")


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import rbx_optimize as O
import retopo_hardsurface as RHS
import topo_audit as TA


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    world = bpy.data.worlds.new("World")
    bpy.context.scene.world = world


def build_cad_fixture(name="CAD_Assembly", include_buried_core=True):
    bm = bmesh.new()

    # 1. Subdivided main chassis box (heavy redundant planar grid faces)
    ret_box = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(2.4, 1.2, 0.7), verts=ret_box["verts"])
    box_edges = list({e for v in ret_box["verts"] for e in v.link_edges})
    bmesh.ops.subdivide_edges(bm, edges=box_edges, cuts=5, use_grid_fill=True)

    # 2. 64-segment over-tessellated barrel cylinder along X
    ret_cyl = bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=True, segments=64, radius1=0.18, radius2=0.18, depth=1.8
    )
    bmesh.ops.rotate(
        bm,
        verts=ret_cyl["verts"],
        cent=(0.0, 0.0, 0.0),
        matrix=Matrix.Rotation(math.radians(90.0), 3, "Y"),
    )
    bmesh.ops.translate(bm, verts=ret_cyl["verts"], vec=(1.4, 0.0, 0.05))

    # 3. Two 48-segment tiny fastener bolts on top
    for bx in (-0.7, 0.7):
        ret_bolt = bmesh.ops.create_cone(
            bm, cap_ends=True, cap_tris=True, segments=48, radius1=0.045, radius2=0.045, depth=0.12
        )
        bmesh.ops.translate(bm, verts=ret_bolt["verts"], vec=(bx, 0.35, 0.38))

    # 4. Completely buried internal core cube (100% occluded inside chassis)
    if include_buried_core:
        ret_core = bmesh.ops.create_cube(bm, size=0.45)
        for v in ret_core["verts"]:
            for f in v.link_faces:
                f.material_index = 1

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()

    mat0 = bpy.data.materials.new("Steel")
    mat1 = bpy.data.materials.new("Core")
    me.materials.append(mat0)
    me.materials.append(mat1)

    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_organic_fixture(name="Organic_Proxy"):
    bm = bmesh.new()
    # Start from subdivided cube (all-quad sphere) and displace symmetrically across X.
    ret = bmesh.ops.create_cube(bm, size=1.0)
    edges = list({e for v in ret["verts"] for e in v.link_edges})
    bmesh.ops.subdivide_edges(bm, edges=edges, cuts=6, use_grid_fill=True)
    for v in bm.verts:
        p = v.co.normalized()
        lobe = 1.0 + 0.14 * math.cos(3.0 * p.y) + 0.10 * math.sin(2.0 * p.z) + 0.08 * math.cos(4.0 * p.x)
        v.co = p * (0.9 * lobe)
    for f in bm.faces:
        f.smooth = True
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


clear_scene()
cad = build_cad_fixture(include_buried_core=True)
shell_master = build_cad_fixture(name="CAD_Shell_Master", include_buried_core=False)
shell_master.hide_render = True

# Copy for testing rbx_optimize.reduce(..., mode="hardsurface") too
cad_via_reduce = cad.copy()
cad_via_reduce.data = cad.data.copy()
cad_via_reduce.name = "CAD_Via_Reduce"
bpy.context.scene.collection.objects.link(cad_via_reduce)
cad_via_reduce.hide_render = True

before_audit = TA.audit_object(cad, profile="hardsurface")
before_renders = TA.render_topology_sheet(cad, OUT_DIR, "cad_before", res=768)

opt_res = RHS.optimize_hardsurface(cad, target_tris=500, cull_occluded=True, step_cylinders=True, bevel_width=0.015)
after_audit = opt_res["audit"]
after_renders = TA.render_topology_sheet(cad, OUT_DIR, "cad_after", res=768)

clear_only_core_dev = O.deviation(shell_master, cad, mm_per_stud=280.0, count=8000)

# Test rbx_optimize.reduce(..., mode="hardsurface")
cad_via_reduce.hide_render = False
tris_reduced = O.reduce(cad_via_reduce, 500, mode="hardsurface", bevel_width=0.015)

# Organic baseline audit & renders
organic = build_organic_fixture()
organic_audit = TA.audit_object(organic, profile="organic")
organic_renders = TA.render_topology_sheet(organic, OUT_DIR, "organic_baseline", res=768)

payload = {
    "status": "ok",
    "cad_before": before_audit,
    "cad_after": after_audit,
    "opt_res": {
        "tris_before": opt_res["tris_before"],
        "tris_after": opt_res["tris_after"],
        "occluded_removed": opt_res["occluded_removed"],
        "cylinders_stepped": opt_res["cylinders_stepped"],
        "edges_dissolved": opt_res["edges_dissolved"],
        "normals": opt_res["normals"],
    },
    "reduce_mode_tris": tris_reduced,
    "reduce_mode_method": cad_via_reduce.get("kit_reduce"),
    "organic_audit": organic_audit,
    "renders": {
        "cad_before": before_renders,
        "cad_after": after_renders,
        "organic": organic_renders,
    },
    "raw_dev_mm": clear_only_core_dev,
}
print("SLICE1_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestRetopoHardsurfaceBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(OUT_DIR, exist_ok=True)
        driver_path = os.path.join(OUT_DIR, "_slice1_driver.py")
        with open(driver_path, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
        proc = subprocess.run(
            [
                BLENDER,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "-P",
                driver_path,
                "--",
                ROOT,
                OUT_DIR,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        cls.proc = proc
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("SLICE1_RESULT ")), None)
        if line is None:
            raise AssertionError(f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}")
        cls.data = json.loads(line[len("SLICE1_RESULT "):])

    def test_hardsurface_topology_improvements_and_gates(self):
        before = self.data["cad_before"]
        after = self.data["cad_after"]
        opt = self.data["opt_res"]

        self.assertGreater(opt["occluded_removed"], 0)
        self.assertGreaterEqual(opt["cylinders_stepped"], 1)
        self.assertLess(opt["tris_after"], opt["tris_before"])

        self.assertEqual(after["arity"]["ngons"], 0)
        self.assertEqual(after["poles"]["star_pole_count"], 0)
        self.assertLessEqual(after["slivers"]["share"], 0.005)
        self.assertGreaterEqual(after["sharp_seam"]["sync_rate"], 0.99)
        self.assertLess(after["flat_waste"]["share"], before["flat_waste"]["share"])
        self.assertLessEqual(after["flat_waste"]["share"], 0.10)
        self.assertTrue(after["pass"], after["issues"])
        self.assertTrue(opt["normals"]["bevel_applied"])
        self.assertTrue(opt["normals"]["weighted_normal_applied"])

    def test_rbx_optimize_reduce_hardsurface_mode(self):
        self.assertEqual(self.data["reduce_mode_method"], "hardsurface")
        self.assertLess(self.data["reduce_mode_tris"], self.data["opt_res"]["tris_before"])

    def test_organic_proxy_audit_passes_clean_quads(self):
        org = self.data["organic_audit"]
        self.assertEqual(org["arity"]["ngons"], 0)
        self.assertGreaterEqual(org["arity"]["quad_rate"], 0.99)
        self.assertGreaterEqual(org["symmetry"]["rate"], 0.99)
        self.assertEqual(org["slivers"]["count"], 0)

    def test_before_after_renders_generated(self):
        for group in ("cad_before", "cad_after", "organic"):
            for kind in ("wireframe", "shaded", "heatmap"):
                p = self.data["renders"][group][kind]
                self.assertTrue(os.path.isfile(p), f"Missing render {p}")
                self.assertGreater(os.path.getsize(p), 2048, f"Empty render {p}")


if __name__ == "__main__":
    unittest.main()
