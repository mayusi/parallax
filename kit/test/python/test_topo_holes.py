"""Unit + Blender 5.2 integration tests for Phase 2.1 (`kit/blender/topo_holes.py`).

Tests pure-numpy planar hole detection, safe ring-offset clamping, 2D orthogonal quad
decomposition, Blender 5.2 perforated CAD plates, recessed '+' screw heads, and
when `PARALLAX_REAL_PCB_BLEND` is set to a real multi-hole motherboard `.blend`.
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
B650_BLEND = os.environ.get("PARALLAX_REAL_PCB_BLEND", "")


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


def _filleted_rect_ccw(w, h, r, arc_segs=6):
    """CCW rounded/filleted rectangle centered at origin with radius `r` corners."""
    hw, hh = 0.5 * w, 0.5 * h
    corners = [
        (hw - r, -hh + r, -0.5 * math.pi, 0.0),       # BR
        (hw - r, hh - r, 0.0, 0.5 * math.pi),         # TR
        (-hw + r, hh - r, 0.5 * math.pi, math.pi),    # TL
        (-hw + r, -hh + r, math.pi, 1.5 * math.pi),   # BL
    ]
    pts = []
    for cx, cy, a0, a1 in corners:
        for k in range(arc_segs + 1):
            ang = a0 + (a1 - a0) * (k / arc_segs)
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return np.array(pts, dtype=np.float64)


def _stadium_cw(cx, cy, straight_len, radius, arc_segs=8):
    """CW elongated stadium/oblong slot centered at (cx, cy) aligned along U."""
    hs = 0.5 * straight_len
    pts = []
    # Right semicircle CW: +90 deg -> -90 deg
    for k in range(arc_segs + 1):
        ang = 0.5 * math.pi - math.pi * (k / arc_segs)
        pts.append((cx + hs + radius * math.cos(ang), cy + radius * math.sin(ang)))
    # Left semicircle CW: -90 deg -> -270 deg
    for k in range(arc_segs + 1):
        ang = -0.5 * math.pi - math.pi * (k / arc_segs)
        pts.append((cx - hs + radius * math.cos(ang), cy + radius * math.sin(ang)))
    return np.array(pts, dtype=np.float64)


def _l_shape_cw(cx, cy, w=1.2, h=1.2, t=0.4):
    """CW non-convex L-shaped cutout centered near (cx, cy)."""
    pts = [
        (cx - 0.5 * w, cy - 0.5 * h),
        (cx - 0.5 * w, cy + 0.5 * h),
        (cx - 0.5 * w + t, cy + 0.5 * h),
        (cx - 0.5 * w + t, cy - 0.5 * h + t),
        (cx + 0.5 * w, cy - 0.5 * h + t),
        (cx + 0.5 * w, cy - 0.5 * h),
    ]
    return np.array(pts, dtype=np.float64)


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

    def test_v2_filleted_corner_pcb_zero_slivers_and_zero_rim_poles(self):
        import topo_audit  # noqa: PLC0415

        # 0.24 x 0.30 m PCB with 6 mm rounded corners + 4 x 32-vert mounting holes near corners
        outer = _filleted_rect_ccw(0.24, 0.30, r=0.006, arc_segs=6)
        holes = [
            _circle_cw(-0.105, -0.135, 0.002, n=32),
            _circle_cw(0.105, -0.135, 0.002, n=32),
            _circle_cw(0.105, 0.135, 0.002, n=32),
            _circle_cw(-0.105, 0.135, 0.002, n=32),
        ]
        topo = topo_holes.build_planar_hole_topology_2d(outer, holes, ring_width_ratio=0.35)
        v3 = np.column_stack([np.array(topo["verts_2d"], dtype=np.float64), np.zeros(len(topo["verts_2d"]))])
        faces = topo["all_faces"]
        for face in faces:
            self.assertIn(len(face), (3, 4))
            self.assertGreater(topo_holes._signed_area_2d(v3[list(face), :2]), 0.0)
        tris, owners = topo_audit._fan_polys(faces)
        sliv = topo_audit.sliver_triangles(v3, tris)
        good_q = topo_audit._good_quad_polys(v3, faces)
        bad_slivers = [int(owners[i]) for i in np.flatnonzero(sliv["mask"]) if int(owners[i]) not in good_q]
        sliver_share = len(bad_slivers) / max(len(tris), 1)
        quad_rate = sum(len(f) == 4 for f in faces) / max(len(faces), 1)
        self.assertLess(sliver_share, 0.0015, f"Expected <0.15% slivers on filleted PCB, got {len(bad_slivers)} ({sliver_share:.4%})")
        self.assertGreaterEqual(quad_rate, 0.94)
        # Verify zero curved outer corner vertices exceed 2D planar face count >= 4 (valence <= 5 in 3D)
        for ov in range(len(outer)):
            inc_faces = sum(1 for f in faces if ov in f)
            self.assertLessEqual(inc_faces, 4, f"Outer filleted corner vert {ov} has too many planar faces ({inc_faces})")

    def test_v2_stadium_slot_and_l_shaped_cutout(self):
        outer = np.array([[-0.05, -0.04], [0.05, -0.04], [0.05, 0.04], [-0.05, 0.04]], dtype=np.float64)
        stadium = _stadium_cw(-0.018, 0.0, straight_len=0.016, radius=0.004, arc_segs=8)
        l_cut = _l_shape_cw(0.020, 0.0, w=0.016, h=0.016, t=0.005)
        topo = topo_holes.build_planar_hole_topology_2d(outer, [stadium, l_cut], ring_width_ratio=0.30)
        self.assertEqual(topo["ring_info"][0]["hole_shape"], "stadium")
        self.assertEqual(topo["ring_info"][1]["hole_shape"], "concave")
        for face in topo["all_faces"]:
            self.assertIn(len(face), (3, 4))
            pts = np.array([topo["verts_2d"][v] for v in face], dtype=np.float64)
            self.assertGreater(topo_holes._signed_area_2d(pts), 0.0)
        # Verify the two support rings do not intersect
        r0 = topo["ring_info"][0]["ring_2d"]
        r1 = topo["ring_info"][1]["ring_2d"]
        self.assertFalse(topo_holes._polygons_intersect_edges(r0, r1))

    def test_v2_tight_pin_header_hole_array_254mm_pitch(self):
        # 2x6 pin-header hole array at 2.54 mm pitch (0.00254 m) with 1.0 mm diameter holes (r=0.0005 m)
        pitch = 0.00254
        outer = np.array([[-0.012, -0.006], [0.012, -0.006], [0.012, 0.006], [-0.012, 0.006]], dtype=np.float64)
        holes = []
        for row in (-0.5 * pitch, 0.5 * pitch):
            for col in range(-2, 4):
                holes.append(_circle_cw(col * pitch - 0.5 * pitch, row, 0.0005, n=12))
        topo = topo_holes.build_planar_hole_topology_2d(outer, holes, ring_width_ratio=0.35)
        self.assertEqual(len(topo["ring_info"]), 12)
        # Verify ZERO colliding support rings across all 12 tight holes
        rings = [ri["ring_2d"] for ri in topo["ring_info"]]
        for i in range(len(rings)):
            self.assertFalse(topo_holes._polygon_self_intersects(rings[i]))
            for j in range(i + 1, len(rings)):
                self.assertFalse(topo_holes._polygons_intersect_edges(rings[i], rings[j]))
        for face in topo["all_faces"]:
            self.assertIn(len(face), (3, 4))
            pts = np.array([topo["verts_2d"][v] for v in face], dtype=np.float64)
            self.assertGreater(topo_holes._signed_area_2d(pts), 0.0)
        # Verify no vertex exceeds valence 6 in the tight header array
        edges = set()
        for f in topo["all_faces"]:
            m = len(f)
            for k in range(m):
                a, b = f[k], f[(k + 1) % m]
                edges.add((a, b) if a < b else (b, a))
        deg = {}
        for a, b in edges:
            deg[a] = deg.get(a, 0) + 1
            deg[b] = deg.get(b, 0) + 1
        self.assertLess(max(deg.values()), 7, f"Expected max valence < 7 in tight pin array, got {max(deg.values())}")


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


def build_filleted_pcb_plate():
    # 0.24 x 0.18 x 0.002 m PCB with 4 rounded/filleted outer corners (8 segs each) + 4 x 32-seg corner mounting holes
    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(0.24, 0.18, 0.002), verts=ret["verts"])
    vert_edges = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 0.001]
    bmesh.ops.bevel(bm, geom=vert_edges, offset=0.006, segments=6, affect="EDGES", clamp_overlap=True)
    me = bpy.data.meshes.new("FilletedPCB")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("FilletedPCB", me)
    bpy.context.scene.collection.objects.link(obj)

    for cx, cy in ((-0.106, -0.076), (0.106, -0.076), (0.106, 0.076), (-0.106, 0.076)):
        bm_c = bmesh.new()
        bmesh.ops.create_cone(bm_c, cap_ends=True, cap_tris=False, segments=32, radius1=0.0022, radius2=0.0022, depth=0.01)
        bmesh.ops.translate(bm_c, verts=bm_c.verts[:], vec=(cx, cy, 0.0))
        me_c = bpy.data.meshes.new("_fhole")
        bm_c.to_mesh(me_c)
        bm_c.free()
        co = bpy.data.objects.new("_fhole", me_c)
        bpy.context.scene.collection.objects.link(co)
        _apply_bool(obj, co)
        bpy.data.objects.remove(co, do_unlink=True)
        bpy.data.meshes.remove(me_c)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return obj


def build_stadium_and_pin_plate():
    # Plate with a stadium cutout + 2x3 tight 2.54 mm pitch pin-header hole array
    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(0.040, 0.024, 0.002), verts=ret["verts"])
    me = bpy.data.meshes.new("StadiumPinPlate")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("StadiumPinPlate", me)
    bpy.context.scene.collection.objects.link(obj)

    # Stadium cutout on left (-0.010, 0)
    bm_s = bmesh.new()
    rs = bmesh.ops.create_cube(bm_s, size=1.0)
    bmesh.ops.scale(bm_s, vec=(0.010, 0.004, 0.01), verts=rs["verts"])
    ve_s = [e for e in bm_s.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 0.005]
    bmesh.ops.bevel(bm_s, geom=ve_s, offset=0.00195, segments=4, affect="EDGES", clamp_overlap=True)
    bmesh.ops.translate(bm_s, verts=bm_s.verts[:], vec=(-0.009, 0.0, 0.0))
    me_s = bpy.data.meshes.new("_stad")
    bm_s.to_mesh(me_s)
    bm_s.free()
    so = bpy.data.objects.new("_stad", me_s)
    bpy.context.scene.collection.objects.link(so)
    _apply_bool(obj, so)
    bpy.data.objects.remove(so, do_unlink=True)
    bpy.data.meshes.remove(me_s)

    # 2x3 pin-header array on right at 2.54 mm pitch
    pitch = 0.00254
    for row in (-0.5 * pitch, 0.5 * pitch):
        for col in range(3):
            bm_p = bmesh.new()
            bmesh.ops.create_cone(bm_p, cap_ends=True, cap_tris=False, segments=12, radius1=0.0005, radius2=0.0005, depth=0.01)
            bmesh.ops.translate(bm_p, verts=bm_p.verts[:], vec=(0.006 + col * pitch, row, 0.0))
            me_p = bpy.data.meshes.new("_pinh")
            bm_p.to_mesh(me_p)
            bm_p.free()
            po = bpy.data.objects.new("_pinh", me_p)
            bpy.context.scene.collection.objects.link(po)
            _apply_bool(obj, po)
            bpy.data.objects.remove(po, do_unlink=True)
            bpy.data.meshes.remove(me_p)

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

# 2b. Synthetic v2 filleted-corner PCB plate
fpcb = build_filleted_pcb_plate()
fpcb_orig = fpcb.copy()
fpcb_orig.data = fpcb.data.copy()
bpy.context.scene.collection.objects.link(fpcb_orig)
fpcb_res = topo_holes.retopo_planar_holes(fpcb, unit_scale="meters", ring_width_ratio=0.35)
f_open, f_nm = _manifold_counts(fpcb)
fpcb_dev = rbx_optimize.deviation(fpcb_orig, fpcb, mm_per_stud=1000.0, count=4000)
out["filleted_pcb"] = {
    "regions": fpcb_res["regions_processed"],
    "holes": fpcb_res["holes_processed"],
    "after_slivers": fpcb_res["slivers_after"],
    "after_sliver_share": fpcb_res["audit"]["slivers"]["share"],
    "after_poles": fpcb_res["star_poles_after"],
    "ngons": fpcb_res["ngons_after"],
    "quad_rate": fpcb_res["quad_rate_after"],
    "open_edges": f_open,
    "non_manifold": f_nm,
    "dev_mm": fpcb_dev,
}

# 2c. Synthetic v2 stadium slot + 2.54 mm pin-header array plate
sp = build_stadium_and_pin_plate()
sp_orig = sp.copy()
sp_orig.data = sp.data.copy()
bpy.context.scene.collection.objects.link(sp_orig)
sp_res = topo_holes.retopo_planar_holes(sp, unit_scale="meters", ring_width_ratio=0.35)
sp_open, sp_nm = _manifold_counts(sp)
sp_dev = rbx_optimize.deviation(sp_orig, sp, mm_per_stud=1000.0, count=4000)
# Verify 0 hole-rim / stadium-rim star poles (all interior cutout rim verts valence < 7)
bm_sp = bmesh.new()
bm_sp.from_mesh(sp.data)
hole_rim_poles = sum(
    1
    for v in bm_sp.verts
    if abs(v.co.x) < 0.0195
    and abs(v.co.y) < 0.0115
    and any(not e.smooth for e in v.link_edges)
    and len(v.link_edges) >= 7
)
bm_sp.free()
out["stadium_pin_plate"] = {
    "regions": sp_res["regions_processed"],
    "holes": sp_res["holes_processed"],
    "rings": sp_res["support_rings_added"],
    "after_slivers": sp_res["slivers_after"],
    "after_sliver_share": sp_res["audit"]["slivers"]["share"],
    "after_poles": sp_res["star_poles_after"],
    "hole_rim_poles": hole_rim_poles,
    "ngons": sp_res["ngons_after"],
    "quad_rate": sp_res["quad_rate_after"],
    "open_edges": sp_open,
    "non_manifold": sp_nm,
    "dev_mm": sp_dev,
}

# 3. Optional real multi-hole PCB read-only benchmark (never saves the blend file)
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

    def test_synthetic_v2_filleted_pcb_and_stadium_pin_plate(self):
        fp = self.data["filleted_pcb"]
        self.assertEqual(fp["regions"], 2)
        self.assertEqual(fp["holes"], 8)
        self.assertEqual(fp["ngons"], 0)
        self.assertEqual(fp["open_edges"], 0)
        self.assertEqual(fp["non_manifold"], 0)
        self.assertEqual(fp["after_poles"], 0)
        self.assertLessEqual(fp["after_sliver_share"], 0.0015)
        self.assertGreaterEqual(fp["quad_rate"], 0.90)
        self.assertLessEqual(fp["dev_mm"]["max_mm"], 0.05)

        sp = self.data["stadium_pin_plate"]
        self.assertEqual(sp["regions"], 2)
        self.assertEqual(sp["holes"], 14)
        self.assertEqual(sp["rings"], 14)
        self.assertEqual(sp["ngons"], 0)
        self.assertEqual(sp["open_edges"], 0)
        self.assertEqual(sp["non_manifold"], 0)
        self.assertEqual(sp["hole_rim_poles"], 0)
        self.assertGreaterEqual(sp["quad_rate"], 0.80)
        self.assertLessEqual(sp["dev_mm"]["max_mm"], 0.05)

    @unittest.skipUnless(bool(B650_BLEND) and os.path.isfile(B650_BLEND), "PARALLAX_REAL_PCB_BLEND not set")
    def test_real_pcb_and_screws(self):
        b650 = self.data["b650"]
        pcb = b650["PCB"]
        self.assertEqual(pcb["ngons"], 0)
        self.assertEqual(pcb["open_edges"], 0)
        self.assertEqual(pcb["non_manifold"], 0)
        self.assertGreaterEqual(pcb["holes_processed"], 18)
        self.assertLessEqual(pcb["dev_mm"]["max_mm"], 0.05)
        # v2 strict real-PCB targets: < 5 slivers / < 0.15%, > 96% quads
        self.assertLess(pcb["after_slivers"], 5)
        self.assertLess(pcb["after_sliver_share"], 0.0015)
        self.assertGreater(pcb["after_quad_rate"], 0.96)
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
