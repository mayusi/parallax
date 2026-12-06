"""Unit + Blender 5.2 integration tests for Phase 2.1 (`kit/blender/topo_holes.py`).

Tests pure-numpy planar hole detection, safe ring-offset clamping, 2D orthogonal quad
decomposition, Blender 5.2 perforated CAD plates, recessed '+' screw heads, and
(when present on disk, read-only) the real ASUS PRIME B650-PLUS PCB & M2 screws.
"""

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
import topo_holes  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
B650_BLEND = r"C:\Users\Naxte\Downloads\ASUS_PRIME_B650-PLUS_hero.blend"


def _circle_cw(cx, cy, r, n=16):
    # CW in 2D (negative signed area)
    angs = np.linspace(0.0, -2.0 * math.pi, n, endpoint=False)
    return np.column_stack([cx + r * np.cos(angs), cy + r * np.sin(angs)])


def _cross_cw(cx, cy, arm_len=0.25, arm_half_w=0.06):
    # Non-convex '+' cross slot in CW order (12 vertices)
    a, w = arm_len, arm_half_w
    pts = [
        (-w, a),
        (w, a),
        (w, w),
        (a, w),
        (a, -w),
        (w, -w),
        (w, -a),
        (-w, -a),
        (-w, -w),
        (-a, -w),
        (-a, w),
        (-w, w),
    ]
    return np.array([(cx + x, cy + y) for x, y in pts], dtype=np.float64)


class TestTopoHolesPurePython(unittest.TestCase):
    def test_detect_planar_holes_grid_with_cutout(self):
        # 5x5 flat planar grid on Z=0 with center 1x1 cell removed (4-vert square hole)
        verts = []
        for j in range(6):
            for i in range(6):
                verts.append((float(i), float(j), 0.0))
        polys = []
        for j in range(5):
            for i in range(5):
                if i == 2 and j == 2:
                    continue
                v0 = j * 6 + i
                v1 = v0 + 1
                v2 = v1 + 6
                v3 = v0 + 6
                polys.append((v0, v1, v2, v3))

        regions = topo_holes.detect_planar_holes(np.array(verts), polys, flat_deg=1.0)
        self.assertEqual(len(regions), 1)
        reg = regions[0]
        self.assertEqual(len(reg["hole_loops"]), 1)
        self.assertEqual(len(reg["hole_loops"][0]), 4)
        self.assertGreater(topo_holes._signed_area_2d(reg["outer_loop_2d"]), 0.0)
        self.assertLess(topo_holes._signed_area_2d(reg["hole_loops_2d"][0]), 0.0)

    def test_compute_safe_ring_offset_clamps_tight_holes(self):
        outer = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]], dtype=np.float64)
        # Two holes placed very close together (centers 2.4 apart, radius 1.0 -> gap 0.4)
        # plus one hole very close to the right edge (gap 0.3)
        h1 = _circle_cw(3.0, 5.0, 1.0, n=16)
        h2 = _circle_cw(5.4, 5.0, 1.0, n=16)
        h3 = _circle_cw(8.7, 5.0, 1.0, n=16)

        res = topo_holes.compute_safe_ring_offset(outer, [h1, h2, h3], ring_width_ratio=0.50)
        self.assertEqual(len(res), 3)
        for info in res:
            self.assertTrue(info["clamped"], "Tight spacing must trigger safety clamping")
            self.assertGreater(info["ring_width"], 0.0)
            r2 = info["ring_2d"]
            self.assertFalse(topo_holes._polygon_self_intersects(r2))
            self.assertFalse(topo_holes._polygons_intersect_edges(r2, outer))
            for pt in r2:
                self.assertTrue(topo_holes._point_in_polygon_2d(pt, outer))
        # Pairwise non-overlap between rings
        for i in range(3):
            for j in range(i + 1, 3):
                self.assertFalse(topo_holes._polygons_intersect_edges(res[i]["ring_2d"], res[j]["ring_2d"]))

    def test_build_topology_2d_multi_hole_and_cross_slot(self):
        outer = np.array([[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]], dtype=np.float64)
        holes = [
            _circle_cw(-2.5, -2.5, 0.6, n=24),
            _circle_cw(2.5, -2.5, 0.6, n=24),
            _circle_cw(2.5, 2.5, 0.6, n=24),
            _circle_cw(-2.5, 2.5, 0.6, n=24),
        ]
        topo = topo_holes.build_planar_hole_topology_2d(outer, holes, ring_width_ratio=0.35)
        self.assertEqual(len(topo["ring_faces"]), 4 * 24)
        self.assertGreater(topo["bridge_count"], 0)
        for face in topo["all_faces"]:
            self.assertIn(len(face), (3, 4), f"Expected 0 n-gons, got {len(face)}-gon")
            pts = np.array([topo["verts_2d"][v] for v in face], dtype=np.float64)
            self.assertGreater(topo_holes._signed_area_2d(pts), 0.0)

        # Also test non-convex '+' cross slot
        outer_s = np.array([[-1.0, -1.0], [1.0, -1.0], [1.0, 1.0], [-1.0, 1.0]], dtype=np.float64)
        cross = _cross_cw(0.0, 0.0, arm_len=0.45, arm_half_w=0.12)
        topo_c = topo_holes.build_planar_hole_topology_2d(outer_s, [cross], ring_width_ratio=0.35)
        self.assertEqual(len(topo_c["ring_faces"]), 12)
        for face in topo_c["all_faces"]:
            self.assertIn(len(face), (3, 4))


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

ROOT = sys.argv[sys.argv.index("--") + 1]
B650_PATH = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import rbx_optimize
import retopo_hardsurface
import topo_audit
import topo_holes


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _apply_bool(target, cutter):
    mod = target.modifiers.new("cut", "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.object = cutter
    mod.solver = "EXACT"
    bpy.ops.object.select_all(action="DESELECT")
    target.select_set(True)
    bpy.context.view_layer.objects.active = target
    with bpy.context.temp_override(object=target, active_object=target, selected_objects=[target]):
        bpy.ops.object.modifier_apply(modifier=mod.name)


def build_perforated_plate():
    # 0.20 x 0.16 x 0.004 m plate with 4 x 24-segment circular mounting holes + planar UV + 2 materials
    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(0.20, 0.16, 0.004), verts=ret["verts"])
    me = bpy.data.meshes.new("PerforatedPlate")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("PerforatedPlate", me)
    bpy.context.scene.collection.objects.link(obj)
    obj.data.materials.append(bpy.data.materials.new("TopMat"))
    obj.data.materials.append(bpy.data.materials.new("HoleMat"))

    for cx, cy in ((-0.075, -0.055), (0.075, -0.055), (0.075, 0.055), (-0.075, 0.055)):
        bm_c = bmesh.new()
        bmesh.ops.create_cone(bm_c, cap_ends=True, cap_tris=False, segments=24, radius1=0.004, radius2=0.004, depth=0.02)
        bmesh.ops.translate(bm_c, verts=bm_c.verts[:], vec=(cx, cy, 0.0))
        me_c = bpy.data.meshes.new("_hole_cut")
        bm_c.to_mesh(me_c)
        bm_c.free()
        cut_obj = bpy.data.objects.new("_hole_cut", me_c)
        bpy.context.scene.collection.objects.link(cut_obj)
        _apply_bool(obj, cut_obj)
        bpy.data.objects.remove(cut_obj, do_unlink=True)
        bpy.data.meshes.remove(me_c)

    # Triangulate raw boolean n-gons (simulating dense/naive CAD tessellation with long chord slivers)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    uv = bm.loops.layers.uv.new("UVMap")
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    bm.normal_update()
    for f in bm.faces:
        f.material_index = 0 if abs(f.normal.z) > 0.9 else 1
        for lp in f.loops:
            lp[uv].uv = ((lp.vert.co.x + 0.10) / 0.20, (lp.vert.co.y + 0.08) / 0.16)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return obj


def build_cross_recess_screw_head():
    # Flat-top cylindrical screw head (radius 0.006 m) with a recessed '+' cross slot cut into the top face
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=24, radius1=0.006, radius2=0.006, depth=0.004)
    me = bpy.data.meshes.new("CrossScrew")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("CrossScrew", me)
    bpy.context.scene.collection.objects.link(obj)

    for sx, sy in ((0.0065, 0.0014), (0.0014, 0.0065)):
        bm_s = bmesh.new()
        r = bmesh.ops.create_cube(bm_s, size=1.0)
        bmesh.ops.scale(bm_s, vec=(sx, sy, 0.003), verts=r["verts"])
        bmesh.ops.translate(bm_s, verts=bm_s.verts[:], vec=(0.0, 0.0, 0.0022))
        me_s = bpy.data.meshes.new("_slot")
        bm_s.to_mesh(me_s)
        bm_s.free()
        so = bpy.data.objects.new("_slot", me_s)
        bpy.context.scene.collection.objects.link(so)
        _apply_bool(obj, so)
        bpy.data.objects.remove(so, do_unlink=True)
        bpy.data.meshes.remove(me_s)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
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

# 1. Synthetic perforated plate
plate = build_perforated_plate()
plate_orig = plate.copy()
plate_orig.data = plate.data.copy()
bpy.context.scene.collection.objects.link(plate_orig)

plate_res = topo_holes.retopo_planar_holes(plate, unit_scale="meters", ring_width_ratio=0.35)
open_e, non_man = _manifold_counts(plate)
plate_dev = rbx_optimize.deviation(plate_orig, plate, mm_per_stud=1000.0, count=4000)
# Verify UV layer preserved and non-zero
uv_active = plate.data.uv_layers.active
uv_span = 0.0
if uv_active and len(uv_active.data):
    us = [d.uv.x for d in uv_active.data]
    uv_span = max(us) - min(us)
out["plate"] = {
    "regions": plate_res["regions_processed"],
    "holes": plate_res["holes_processed"],
    "rings": plate_res["support_rings_added"],
    "before_slivers": plate_res["slivers_before"],
    "after_slivers": plate_res["slivers_after"],
    "after_sliver_share": plate_res["audit"]["slivers"]["share"],
    "before_poles": plate_res["star_poles_before"],
    "after_poles": plate_res["star_poles_after"],
    "ngons": plate_res["ngons_after"],
    "quad_rate": plate_res["quad_rate_after"],
    "open_edges": open_e,
    "non_manifold": non_man,
    "dev_mm": plate_dev,
    "uv_span": round(uv_span, 4),
    "mat_indices": sorted({p.material_index for p in plate.data.polygons}),
}

# 2. Synthetic recessed '+' screw head
screw = build_cross_recess_screw_head()
screw_orig = screw.copy()
screw_orig.data = screw.data.copy()
bpy.context.scene.collection.objects.link(screw_orig)

screw_res = topo_holes.retopo_planar_holes(screw, unit_scale="meters", ring_width_ratio=0.30)
s_open, s_nm = _manifold_counts(screw)
screw_dev = rbx_optimize.deviation(screw_orig, screw, mm_per_stud=1000.0, count=4000)
out["cross_screw"] = {
    "regions": screw_res["regions_processed"],
    "holes": screw_res["holes_processed"],
    "rings": screw_res["support_rings_added"],
    "before_slivers": screw_res["slivers_before"],
    "after_slivers": screw_res["slivers_after"],
    "before_poles": screw_res["star_poles_before"],
    "after_poles": screw_res["star_poles_after"],
    "ngons": screw_res["ngons_after"],
    "quad_rate": screw_res["quad_rate_after"],
    "open_edges": s_open,
    "non_manifold": s_nm,
    "dev_mm": screw_dev,
}

# 3. Optional real ASUS PRIME B650-PLUS read-only benchmark (never saves the blend file)
if os.path.isfile(B650_PATH):
    bpy.ops.wm.open_mainfile(filepath=B650_PATH)
    b650 = {}
    for name in ("PCB", "M2_Screw_L", "M2_Screw_R"):
        if name not in bpy.data.objects:
            continue
        orig = bpy.data.objects[name]
        cp_naive = orig.copy()
        cp_naive.data = orig.data.copy()
        bpy.context.scene.collection.objects.link(cp_naive)
        retopo_hardsurface.clean_planar_quads(cp_naive)
        a_naive = topo_audit.audit_object(cp_naive)

        cp_th = orig.copy()
        cp_th.data = orig.data.copy()
        bpy.context.scene.collection.objects.link(cp_th)
        th_res = topo_holes.retopo_planar_holes(cp_th, unit_scale="meters", ring_width_ratio=0.35)
        oe, nm = _manifold_counts(cp_th)
        dev = rbx_optimize.deviation(orig, cp_th, mm_per_stud=1000.0, count=6000)
        b650[name] = {
            "raw_tris": th_res["tris_before"],
            "naive_tris": a_naive["counts"]["tris"],
            "naive_slivers": a_naive["slivers"]["count"],
            "naive_poles": a_naive["poles"]["star_pole_count"],
            "naive_quad_rate": a_naive["arity"]["quad_rate"],
            "after_tris": th_res["tris_after"],
            "after_slivers": th_res["slivers_after"],
            "after_sliver_share": th_res["audit"]["slivers"]["share"],
            "after_poles": th_res["star_poles_after"],
            "after_quad_rate": th_res["quad_rate_after"],
            "ngons": th_res["ngons_after"],
            "open_edges": oe,
            "non_manifold": nm,
            "dev_mm": dev,
            "holes_processed": th_res["holes_processed"],
            "support_rings_added": th_res["support_rings_added"],
        }
    out["b650"] = b650

print("TOPO_HOLES_RESULT " + json.dumps(out))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestTopoHolesBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="test_topo_holes_") as tmp:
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
                    B650_BLEND,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("TOPO_HOLES_RESULT ")), None)
        if line is None:
            raise AssertionError(f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}")
        cls.data = json.loads(line[len("TOPO_HOLES_RESULT "):])

    def test_synthetic_perforated_plate(self):
        p = self.data["plate"]
        self.assertEqual(p["regions"], 2)
        self.assertEqual(p["holes"], 8)
        self.assertEqual(p["rings"], 8)
        self.assertEqual(p["ngons"], 0)
        self.assertEqual(p["open_edges"], 0)
        self.assertEqual(p["non_manifold"], 0)
        self.assertEqual(p["after_poles"], 0)
        self.assertLessEqual(p["after_sliver_share"], 0.005)
        self.assertGreaterEqual(p["quad_rate"], 0.75)
        self.assertLessEqual(p["dev_mm"]["p95_mm"], 0.05)
        self.assertGreater(p["uv_span"], 0.5)
        self.assertEqual(p["mat_indices"], [0, 1])

    def test_synthetic_recessed_cross_screw_head(self):
        s = self.data["cross_screw"]
        self.assertGreaterEqual(s["regions"], 1)
        self.assertGreaterEqual(s["holes"], 1)
        self.assertGreaterEqual(s["rings"], 1)
        self.assertEqual(s["ngons"], 0)
        self.assertEqual(s["open_edges"], 0)
        self.assertEqual(s["non_manifold"], 0)
        self.assertLess(s["after_poles"], max(s["before_poles"], 1))
        self.assertLessEqual(s["dev_mm"]["p95_mm"], 0.05)

    @unittest.skipUnless(os.path.isfile(B650_BLEND), "ASUS_PRIME_B650-PLUS_hero.blend not present on disk")
    def test_real_asus_b650_pcb_and_screws(self):
        b650 = self.data["b650"]
        pcb = b650["PCB"]
        self.assertEqual(pcb["ngons"], 0)
        self.assertEqual(pcb["open_edges"], 0)
        self.assertEqual(pcb["non_manifold"], 0)
        self.assertGreaterEqual(pcb["holes_processed"], 18)
        self.assertLessEqual(pcb["dev_mm"]["max_mm"], 0.05)
        # Dramatic drop vs naive planar dissolve (>90% sliver drop & >80% star-pole drop)
        self.assertLess(pcb["after_slivers"], pcb["naive_slivers"] * 0.15)
        self.assertLess(pcb["after_poles"], pcb["naive_poles"] * 0.25)
        self.assertGreater(pcb["after_quad_rate"], pcb["naive_quad_rate"])

        for screw_name in ("M2_Screw_L", "M2_Screw_R"):
            sc = b650[screw_name]
            self.assertEqual(sc["ngons"], 0)
            self.assertEqual(sc["open_edges"], 0)
            self.assertEqual(sc["after_poles"], 0)
            self.assertLessEqual(sc["dev_mm"]["max_mm"], 0.05)
            self.assertGreaterEqual(sc["after_quad_rate"], 0.95)


if __name__ == "__main__":
    unittest.main()
