"""Unit + Blender 5.2 integration tests for Phase 2.3 (`kit/blender/topo_boolean.py`).

Tests pure-numpy sharp junction detection & local sliver thresholds plus Blender 5.2
Boolean DIFFERENCE/UNION cleanup on both:
  1. Flat hard-surface block with circular pocket/through-hole cut (sharp + chamfered).
  2. Curved cylindrical receiver with intersecting cross-bore & slot cuts (sharp 1-ring
     support loop + machined chamfer + WeightedNormal(keep_sharp=True)).
"""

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

import cad_check  # noqa: E402
import topo_boolean  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class TestTopoBooleanPurePython(unittest.TestCase):
    def test_detect_sharp_junction_edges_cube(self):
        verts = np.array(
            [(x, y, z) for x in (0.0, 1.0) for y in (0.0, 1.0) for z in (0.0, 1.0)],
            dtype=np.float64,
        )
        polys = [
            (0, 2, 3, 1),
            (4, 5, 7, 6),
            (0, 1, 5, 4),
            (2, 6, 7, 3),
            (0, 4, 6, 2),
            (1, 3, 7, 5),
        ]
        sharp = topo_boolean.detect_sharp_junction_edges(verts, polys, sharp_deg=30.0)
        self.assertEqual(len(sharp), 12)

    def test_compute_local_sliver_threshold(self):
        verts = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0], [3, 0, 0]], dtype=np.float64)
        edges = [(0, 1), (1, 2), (2, 3)]
        thr = topo_boolean.compute_local_sliver_threshold(verts, edges, sliver_ratio=0.15)
        self.assertAlmostEqual(thr, 0.15, places=6)


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import topo_audit
import topo_boolean


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_box(name, dims, loc=(0.0, 0.0, 0.0)):
    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=dims, verts=ret["verts"])
    bmesh.ops.translate(bm, verts=bm.verts[:], vec=loc)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_cyl(name, radius, depth, segments=24, loc=(0.0, 0.0, 0.0), rot_axis=None, rot_deg=0.0):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segments, radius1=radius, radius2=radius, depth=depth)
    if rot_axis is not None and abs(rot_deg) > 1e-6:
        bmesh.ops.rotate(bm, verts=bm.verts[:], cent=(0.0, 0.0, 0.0), matrix=Matrix.Rotation(math.radians(rot_deg), 3, rot_axis))
    bmesh.ops.translate(bm, verts=bm.verts[:], vec=loc)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _manifold_counts(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    open_e = sum(1 for e in bm.edges if e.is_boundary)
    non_man = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    bm.free()
    return open_e, non_man


clear_scene()
out = {}

# Case 1: Flat block with cylindrical Boolean DIFFERENCE (1-ring offset support loop)
block = make_box("FlatBlock", (1.2, 0.8, 0.35))
cutter1 = make_cyl("HoleCutter", radius=0.18, depth=0.8, segments=20, loc=(0.02, -0.01, 0.0))
res_flat = topo_boolean.boolean_clean(
    block, cutter1, operation="DIFFERENCE", chamfer_mm=0.0, unit_scale="studs", weighted_normal=True
)
oe1, nm1 = _manifold_counts(block)
out["flat_block"] = {
    "raw_ngons": res_flat["raw_boolean_audit"]["arity"]["ngons"],
    "after_ngons": res_flat["ngons_after"],
    "after_slivers": res_flat["slivers_after"],
    "after_sliver_share": res_flat["audit"]["slivers"]["share"],
    "after_quad_rate": res_flat["audit"]["arity"]["quad_rate"],
    "sharp_seam_sync": res_flat["audit"]["sharp_seam"]["sync_rate"],
    "seam_edges": res_flat["seam_edges_detected"],
    "offset_loop": res_flat["offset_loop_applied"],
    "weighted_normal": res_flat["weighted_normal_applied"],
    "open_edges": oe1,
    "non_manifold": nm1,
}

# Case 2: Curved cylinder receiver with cross-bore cylinder cut (sharp + support loop)
recv = make_cyl("CurvedReceiver", radius=0.35, depth=1.6, segments=32, rot_axis="Y", rot_deg=90.0)
# Slightly off-center cutter to deliberately induce grazing Boolean slivers!
cross_cut = make_cyl("CrossBore", radius=0.14, depth=1.2, segments=20, loc=(0.008, 0.0, 0.0))
res_cyl = topo_boolean.boolean_clean(
    recv, cross_cut, operation="DIFFERENCE", chamfer_mm=0.0, unit_scale="studs", weighted_normal=True
)
oe2, nm2 = _manifold_counts(recv)
out["curved_receiver"] = {
    "raw_ngons": res_cyl["raw_boolean_audit"]["arity"]["ngons"],
    "raw_slivers": res_cyl["raw_boolean_audit"]["slivers"]["count"],
    "after_ngons": res_cyl["ngons_after"],
    "after_slivers": res_cyl["slivers_after"],
    "after_sliver_share": res_cyl["audit"]["slivers"]["share"],
    "after_quad_rate": res_cyl["audit"]["arity"]["quad_rate"],
    "sharp_seam_sync": res_cyl["audit"]["sharp_seam"]["sync_rate"],
    "seam_edges": res_cyl["seam_edges_detected"],
    "slivers_merged": res_cyl["slivers_merged"],
    "offset_loop": res_cyl["offset_loop_applied"],
    "weighted_normal": res_cyl["weighted_normal_applied"],
    "open_edges": oe2,
    "non_manifold": nm2,
}

# Case 3: Curved cylinder receiver with machined chamfer (`chamfer_mm=2.5`)
recv_ch = make_cyl("CurvedReceiverChamfer", radius=0.35, depth=1.6, segments=32, rot_axis="Y", rot_deg=90.0)
slot_cut = make_box("SlotCutter", (0.45, 0.24, 0.8), loc=(0.0, 0.0, 0.25))
res_ch = topo_boolean.boolean_clean(
    recv_ch, slot_cut, operation="DIFFERENCE", chamfer_mm=2.5, unit_scale="studs", weighted_normal=True
)
oe3, nm3 = _manifold_counts(recv_ch)
out["curved_chamfer"] = {
    "after_ngons": res_ch["ngons_after"],
    "after_sliver_share": res_ch["audit"]["slivers"]["share"],
    "sharp_seam_sync": res_ch["audit"]["sharp_seam"]["sync_rate"],
    "chamfer_applied": res_ch["chamfer_applied"],
    "weighted_normal": res_ch["weighted_normal_applied"],
    "open_edges": oe3,
    "non_manifold": nm3,
}

# Case 4: Standalone `clean_boolean_junction(obj, seam_edge_indices=None)` on raw Boolean mesh
raw_blk = make_box("StandaloneBlock", (1.0, 1.0, 0.4))
mod = raw_blk.modifiers.new("raw_bool", "BOOLEAN")
mod.operation = "DIFFERENCE"
mod.object = cutter1
mod.solver = "EXACT"
bpy.ops.object.select_all(action="DESELECT")
raw_blk.select_set(True)
bpy.context.view_layer.objects.active = raw_blk
with bpy.context.temp_override(object=raw_blk, active_object=raw_blk, selected_objects=[raw_blk]):
    bpy.ops.object.modifier_apply(modifier=mod.name)
res_sa = topo_boolean.clean_boolean_junction(raw_blk, seam_edge_indices=None, sliver_ratio=0.15, offset_loop=True)
out["standalone"] = {
    "seam_edges": res_sa["seam_edges_detected"],
    "after_ngons": res_sa["ngons_after"],
    "after_sliver_share": res_sa["audit"]["slivers"]["share"],
    "sharp_seam_sync": res_sa["audit"]["sharp_seam"]["sync_rate"],
}

# Case 5 (Wave C): Multi-segment machined cut-rim chamfer + outer bevel + strict 0-ngon & 100% seam sync
blk_v3 = make_box("WaveCBlock", (0.20, 0.16, 0.06))
cut_v3 = make_box("WaveCSlot", (0.08, 0.05, 0.10), loc=(0.0, 0.0, 0.0))
res_v3 = topo_boolean.boolean_clean(
    blk_v3,
    cut_v3,
    operation="DIFFERENCE",
    chamfer_mm=1.2,
    chamfer_segments=2,
    bevel_outer_mm=1.0,
    unit_scale="meters",
    weighted_normal=True,
)
seam_v3 = topo_boolean.enforce_sharp_seams(blk_v3, sharp_deg=30.0)
aud_v3 = topo_audit.audit_object(blk_v3, profile="hardsurface", unit_scale="meters")
out["wave_c_chamfer"] = {
    "after_ngons": aud_v3["arity"]["ngons"],
    "after_sliver_share": aud_v3["slivers"]["share"],
    "sharp_seam_sync": aud_v3["sharp_seam"]["sync_rate"],
    "chamfer_applied": res_v3["chamfer_applied"],
    "outer_bevel_applied": res_v3["outer_bevel_applied"],
    "weighted_normal": res_v3["weighted_normal_applied"],
    "enforce_sync": seam_v3["sync_rate"],
}

print("TOPO_BOOL_RESULT " + json.dumps(out))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestTopoBooleanBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="test_topo_bool_") as tmp:
            driver = os.path.join(tmp, "driver.py")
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
                timeout=300,
            )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("TOPO_BOOL_RESULT ")), None)
        if line is None:
            raise AssertionError(f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}")
        cls.data = json.loads(line[len("TOPO_BOOL_RESULT "):])

    def test_flat_block_boolean_clean(self):
        d = self.data["flat_block"]
        self.assertGreater(d["seam_edges"], 0)
        self.assertTrue(d["offset_loop"])
        self.assertTrue(d["weighted_normal"])
        self.assertEqual(d["after_ngons"], 0)
        self.assertLess(d["after_sliver_share"], 0.01)
        self.assertGreaterEqual(d["sharp_seam_sync"], 0.99)
        self.assertEqual(d["open_edges"], 0)
        self.assertEqual(d["non_manifold"], 0)

    def test_curved_receiver_boolean_clean(self):
        d = self.data["curved_receiver"]
        self.assertGreater(d["seam_edges"], 0)
        self.assertTrue(d["offset_loop"])
        self.assertTrue(d["weighted_normal"])
        self.assertEqual(d["after_ngons"], 0)
        self.assertLess(d["after_sliver_share"], 0.01)
        self.assertGreaterEqual(d["sharp_seam_sync"], 0.99)
        self.assertEqual(d["open_edges"], 0)
        self.assertEqual(d["non_manifold"], 0)

    def test_curved_receiver_chamfer(self):
        d = self.data["curved_chamfer"]
        self.assertTrue(d["chamfer_applied"])
        self.assertTrue(d["weighted_normal"])
        self.assertEqual(d["after_ngons"], 0)
        self.assertLess(d["after_sliver_share"], 0.01)
        self.assertGreaterEqual(d["sharp_seam_sync"], 0.99)
        self.assertEqual(d["open_edges"], 0)

    def test_standalone_clean_boolean_junction(self):
        d = self.data["standalone"]
        self.assertGreater(d["seam_edges"], 0)
        self.assertEqual(d["after_ngons"], 0)
        self.assertLess(d["after_sliver_share"], 0.01)
        self.assertGreaterEqual(d["sharp_seam_sync"], 0.99)

    def test_wave_c_strict_ngon_elimination_and_seam_sync(self):
        d = self.data["wave_c_chamfer"]
        self.assertTrue(d["chamfer_applied"])
        self.assertTrue(d["outer_bevel_applied"])
        self.assertTrue(d["weighted_normal"])
        self.assertEqual(d["after_ngons"], 0)
        self.assertLess(d["after_sliver_share"], 0.01)
        self.assertEqual(d["sharp_seam_sync"], 1.0)
        self.assertEqual(d["enforce_sync"], 1.0)


if __name__ == "__main__":
    unittest.main()
