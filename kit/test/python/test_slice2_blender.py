"""Blender 5.2 integration + visual verification tests for Slice 2 (retopo_organic.py + bake_cage.py)."""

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
OUT_DIR = os.path.join(ROOT, "build", "_verify_slice2")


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

import bake_cage as BC
import rbx_optimize as O
import retopo_hardsurface as RHS
import retopo_organic as RO
import topo_audit as TA


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (1.0, 1.0, 1.0, 1.0)
        bg.inputs[1].default_value = 1.0
    bpy.context.scene.world = world


def build_organic_sculpt(name="Organic_High"):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=5, radius=0.9)
    for v in bm.verts:
        p = v.co.normalized()
        # Symmetric organic creature/armor-like sculpted form across X=0
        lobe = (
            1.0
            + 0.18 * math.cos(3.0 * p.y)
            + 0.14 * math.sin(2.5 * p.z)
            + 0.10 * math.cos(4.0 * abs(p.x))
            + 0.03 * math.sin(9.0 * p.y) * math.cos(8.0 * p.z)
        )
        v.co = p * (0.85 * lobe)
    for f in bm.faces:
        f.smooth = True
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_cad_bake_pair():
    # High-poly CAD with beveled housing + proud embossed bolts & recessed groove
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(1.6, 1.0, 0.5), verts=bm.verts[:])
    # Embossed bolts proud on top (+Z = 0.25)
    for bx in (-0.45, 0.45):
        for by in (-0.25, 0.25):
            ret = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=24, radius1=0.07, radius2=0.06, depth=0.05)
            bmesh.ops.translate(bm, verts=ret["verts"], vec=(bx, by, 0.265))
    # Center ridge
    ret_r = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(0.25, 0.8, 0.04), verts=ret_r["verts"])
    bmesh.ops.translate(bm, verts=ret_r["verts"], vec=(0.0, 0.0, 0.26))
    me_hi = bpy.data.meshes.new("CAD_High")
    bm.to_mesh(me_hi)
    bm.free()
    cad_high = bpy.data.objects.new("CAD_High", me_hi)
    bpy.context.scene.collection.objects.link(cad_high)

    # Low-poly CAD base (no bolts — baked into normal/AO/curvature!)
    bm_lo = bmesh.new()
    bmesh.ops.create_cube(bm_lo, size=1.0)
    bmesh.ops.scale(bm_lo, vec=(1.6, 1.0, 0.5), verts=bm_lo.verts[:])
    me_lo = bpy.data.meshes.new("CAD_Low")
    bm_lo.to_mesh(me_lo)
    bm_lo.free()
    cad_low = bpy.data.objects.new("CAD_Low", me_lo)
    bpy.context.scene.collection.objects.link(cad_low)
    RHS.apply_chamfer_and_weighted_normals(cad_low, bevel_width=0.02, angle_deg=30.0)
    return cad_high, cad_low


clear_scene()

# --- 1. Organic Retopo Test ---
org_high = build_organic_sculpt()
org_high.hide_render = True
org_low = org_high.copy()
org_low.data = org_high.data.copy()
org_low.name = "Organic_Low"
bpy.context.scene.collection.objects.link(org_low)
org_low.hide_render = False

org_before_audit = TA.audit_object(org_low, profile="organic", axis="X")
org_before_renders = TA.render_topology_sheet(org_low, OUT_DIR, "organic_before", res=768)

quads_blend = os.path.join(OUT_DIR, "organic_game_quads.blend")
org_res = RO.retopo_organic(
    org_low,
    org_high,
    target_tris=1800,
    symmetry="auto",
    axis="X",
    mm_per_stud=280.0,
    quads_blend_path=quads_blend,
    triangulate=False,
)
_bm_chk = bmesh.new()
_bm_chk.from_mesh(org_low.data)
org_watertight = {
    "boundary_edges": sum(1 for e in _bm_chk.edges if e.is_boundary),
    "non_manifold_edges": sum(1 for e in _bm_chk.edges if not e.is_manifold),
}
_bm_chk.free()
from mathutils.bvhtree import BVHTree  # noqa: E402
_bvh_hi = BVHTree.FromPolygons([v.co for v in org_high.data.vertices], [tuple(p.vertices) for p in org_high.data.polygons])
_v_dists = sorted((_bvh_hi.find_nearest(v.co)[3] or 0.0) * 280.0 for v in org_low.data.vertices)
_v_dists_pos = sorted((_bvh_hi.find_nearest(v.co)[3] or 0.0) * 280.0 for v in org_low.data.vertices if v.co.x >= -1e-4)
vert_shrinkwrap_p95_mm = _v_dists[min(len(_v_dists) - 1, int(0.95 * len(_v_dists)))] if _v_dists else 0.0
vert_shrinkwrap_pos_p95_mm = _v_dists_pos[min(len(_v_dists_pos) - 1, int(0.95 * len(_v_dists_pos)))] if _v_dists_pos else 0.0
org_after_renders = TA.render_topology_sheet(org_low, OUT_DIR, "organic_after", res=768)

# Test rbx_optimize.reduce(..., mode="organic")
org_via_reduce = org_high.copy()
org_via_reduce.data = org_high.data.copy()
org_via_reduce.name = "Organic_Via_Reduce"
bpy.context.scene.collection.objects.link(org_via_reduce)
org_via_reduce.hide_render = True
reduce_tris = O.reduce(org_via_reduce, 1800, mode="organic", symmetry="auto", triangulate=False)
reduce_method = org_via_reduce.get("kit_reduce")

# Test deterministic export triangulation on org_low
tri_after_export = RO.triangulate_for_export(org_low)
tri_audit = TA.audit_object(org_low, profile="organic", axis="X")

# Verify saved quads .blend loads cleanly and has pure quads
with bpy.data.libraries.load(quads_blend, link=False) as (data_from, data_to):
    loaded_names = list(data_from.objects)
    data_to.objects = loaded_names
loaded_obj = data_to.objects[0]
loaded_quad_audit = TA.audit_object(loaded_obj, profile="organic", axis="X")

# --- 2. Bake Cage & Synced Baking Test ---
org_high.hide_render = True
org_low.hide_render = True
cad_high, cad_low = build_cad_bake_pair()
pack_info = BC.unwrap_and_pack(cad_low, tex=512, angle_deg=30.0, mirror_stack=False)
cad_audit = TA.audit_object(cad_low, profile="hardsurface")

# Also verify mirror_stack=True on a symmetric multi-island mesh
bm_sym = bmesh.new()
for sx in (-1.0, 1.0):
    ret = bmesh.ops.create_cube(bm_sym, size=0.4)
    bmesh.ops.translate(bm_sym, verts=ret["verts"], vec=(sx * 0.8, 0.0, 0.0))
me_sym = bpy.data.meshes.new("Sym_Boxes")
bm_sym.to_mesh(me_sym)
bm_sym.free()
sym_obj = bpy.data.objects.new("Sym_Boxes", me_sym)
bpy.context.scene.collection.objects.link(sym_obj)
sym_pack = BC.unwrap_and_pack(sym_obj, tex=256, mirror_stack=True, axis="X")
sym_obj.hide_render = True

cage_info = BC.build_bake_cage(cad_low, cad_high, mm_per_stud=280.0)
cage_obj = cage_info["cage_obj"]
bake_res = BC.bake_maps(
    cad_high,
    cad_low,
    cage_obj,
    OUT_DIR,
    "cad_baked",
    tex=512,
    samples=8,
    maps=("normal", "ao", "curvature"),
)

payload = {
    "status": "ok",
    "org_before": org_before_audit,
    "org_watertight": org_watertight,
    "vert_shrinkwrap_p95_mm": round(vert_shrinkwrap_p95_mm, 4),
    "vert_shrinkwrap_pos_p95_mm": round(vert_shrinkwrap_pos_p95_mm, 4),
    "org_res": {
        "ok": org_res["ok"],
        "tris_before": org_res["tris_before"],
        "tris_after": org_res["tris_after"],
        "symmetric": org_res["symmetric"],
        "deviation": org_res["deviation"],
        "poles_cleanup": org_res["poles_cleanup"],
        "audit": org_res["audit"],
    },
    "loaded_quad_audit": loaded_quad_audit,
    "tri_after_export": tri_after_export,
    "tri_audit_ngons": tri_audit["arity"]["ngons"],
    "reduce_organic": {"tris": reduce_tris, "method": reduce_method},
    "pack_info": pack_info,
    "cad_sharp_seam_sync": cad_audit["sharp_seam"]["sync_rate"],
    "sym_pack_stacked_pairs": sym_pack["stacked_pairs"],
    "cage_info": {
        "self_intersections": cage_info["self_intersections"],
        "low_verts": len(cad_low.data.vertices),
        "cage_verts": len(cage_obj.data.vertices),
        "min_depth_mm": cage_info["min_depth_mm"],
        "max_depth_mm": cage_info["max_depth_mm"],
    },
    "bake_res": bake_res,
    "org_renders": {"before": org_before_renders, "after": org_after_renders},
}
print("SLICE2_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestSlice2Blender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(OUT_DIR, exist_ok=True)
        driver_path = os.path.join(OUT_DIR, "_slice2_driver.py")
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
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("SLICE2_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("SLICE2_RESULT "):])

    def test_organic_symmetry_quad_retopo_and_quad_blend(self):
        res = self.data["org_res"]
        audit = res["audit"]
        wt = self.data["org_watertight"]
        self.assertTrue(res["ok"])
        self.assertTrue(res["symmetric"])
        self.assertEqual(wt["boundary_edges"], 0)
        self.assertEqual(wt["non_manifold_edges"], 0)
        self.assertLess(res["tris_after"], res["tris_before"])
        self.assertEqual(audit["arity"]["ngons"], 0)
        self.assertGreaterEqual(audit["arity"]["quad_rate"], 0.90)
        self.assertGreaterEqual(audit["symmetry"]["rate"], 0.99)
        self.assertLessEqual(audit["slivers"]["share"], 0.005)
        self.assertLessEqual(self.data["vert_shrinkwrap_pos_p95_mm"], 0.2)
        self.assertLessEqual(self.data["vert_shrinkwrap_p95_mm"], 0.35)
        self.assertLessEqual(res["deviation"]["mean_mm"], 2.0)

        loaded = self.data["loaded_quad_audit"]
        self.assertEqual(loaded["arity"]["ngons"], 0)
        self.assertGreaterEqual(loaded["arity"]["quad_rate"], 0.90)
        self.assertEqual(self.data["tri_audit_ngons"], 0)
        self.assertEqual(
            self.data["tri_after_export"],
            2 * audit["arity"]["quads"] + audit["arity"]["tris"],
        )

    def test_rbx_optimize_reduce_organic_mode(self):
        self.assertEqual(self.data["reduce_organic"]["method"], "organic")
        self.assertLess(self.data["reduce_organic"]["tris"], self.data["org_res"]["tris_before"])

    def test_uv_seam_sync_mirror_stack_and_non_self_intersecting_cage(self):
        self.assertGreaterEqual(self.data["cad_sharp_seam_sync"], 0.99)
        self.assertGreater(self.data["pack_info"]["cover"], 0.30)
        self.assertGreater(self.data["sym_pack_stacked_pairs"], 0)

        cage = self.data["cage_info"]
        self.assertEqual(cage["self_intersections"], 0)
        self.assertEqual(cage["cage_verts"], cage["low_verts"])
        self.assertGreater(cage["max_depth_mm"], 10.0)

    def test_baked_normal_ao_curvature_maps_valid(self):
        val = self.data["bake_res"]["validation"]
        self.assertTrue(val["normal"]["ok"], val["normal"])
        self.assertGreaterEqual(val["normal"]["mean_z"], 0.85)
        self.assertTrue(val["ao"]["ok"], val["ao"])
        self.assertTrue(val["curvature"]["ok"], val["curvature"])

        for k in ("normal", "ao", "curvature"):
            p = self.data["bake_res"]["paths"][k]
            self.assertTrue(os.path.isfile(p), p)
            self.assertGreater(os.path.getsize(p), 2048, p)

        for grp in ("before", "after"):
            for k in ("wireframe", "shaded", "heatmap"):
                p = self.data["org_renders"][grp][k]
                self.assertTrue(os.path.isfile(p), p)
                self.assertGreater(os.path.getsize(p), 2048, p)


if __name__ == "__main__":
    unittest.main()
