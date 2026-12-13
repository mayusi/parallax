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


_V4_REGRESSION_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import retopo_hardsurface as RHS
import topo_audit as TA
import topo_holes as TH


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def max_dev_mm(me_orig, me_opt, mm_per_unit=1000.0):
    bm0 = bmesh.new()
    bm0.from_mesh(me_orig)
    bvh0 = BVHTree.FromBMesh(bm0)
    bm1 = bmesh.new()
    bm1.from_mesh(me_opt)
    bvh1 = BVHTree.FromBMesh(bm1)
    dmax = 0.0
    for v in bm1.verts:
        _loc, _n, _i, dist = bvh0.find_nearest(v.co)
        if dist is not None and dist > dmax:
            dmax = dist
    for v in bm0.verts:
        _loc, _n, _i, dist = bvh1.find_nearest(v.co)
        if dist is not None and dist > dmax:
            dmax = dist
    bm0.free()
    bm1.free()
    return round(dmax * mm_per_unit, 4)


def open_edge_count(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    cnt = sum(1 for e in bm.edges if e.is_boundary)
    bm.free()
    return cnt


def build_stepped_heatsink_fixture():
    # Crisp stepped finned heatsink in meters (50mm x 20mm x 16mm) with subdivided coplanar fin walls.
    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(0.050, 0.020, 0.006), verts=ret["verts"])
    edges = list({e for v in ret["verts"] for e in v.link_edges})
    bmesh.ops.subdivide_edges(bm, edges=edges, cuts=5, use_grid_fill=True)
    # Extrude two crisp vertical cooling fins upward in 3 stacked steps (clean quad loops on fin walls)
    bm.normal_update()
    fin_faces = [
        f for f in bm.faces
        if f.normal.z > 0.9 and (f.calc_center_median().x < -0.008 or f.calc_center_median().x > 0.008)
    ]
    cur_faces = fin_faces
    for _ in range(3):
        ext = bmesh.ops.extrude_face_region(bm, geom=cur_faces)
        ext_verts = [g for g in ext["geom"] if isinstance(g, bmesh.types.BMVert)]
        bmesh.ops.translate(bm, verts=ext_verts, vec=(0.0, 0.0, 0.0035))
        bmesh.ops.delete(bm, geom=cur_faces, context="FACES_ONLY")
        bm.normal_update()
        cur_faces = [
            g for g in ext["geom"]
            if isinstance(g, bmesh.types.BMFace) and g.is_valid and abs(g.normal.z) > 0.9
        ]
    loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    me = bpy.data.meshes.new("Stepped_Heatsink")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("Stepped_Heatsink", me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_rounded_rect_pad(name, width_m, height_m, radius_m, depth_m):
    # Extruded rounded-rectangle metallic contact pad with 3-segment corner fillets & dense CAD cap triangulation.
    bm = bmesh.new()
    hw = 0.5 * width_m - radius_m
    hh = 0.5 * height_m - radius_m
    corners = [
        (hw, hh, 0.0, 0.5 * math.pi),
        (-hw, hh, 0.5 * math.pi, math.pi),
        (-hw, -hh, math.pi, 1.5 * math.pi),
        (hw, -hh, 1.5 * math.pi, 2.0 * math.pi),
    ]
    pts = []
    for cx, cy, a0, a1 in corners:
        for k in range(4):
            ang = a0 + (a1 - a0) * (k / 3.0)
            pts.append((cx + radius_m * math.cos(ang), cy + radius_m * math.sin(ang)))
    bot_vs = [bm.verts.new((x, y, -0.5 * depth_m)) for x, y in pts]
    top_vs = [bm.verts.new((x, y, 0.5 * depth_m)) for x, y in pts]
    n = len(pts)
    f_bot = bm.faces.new(list(reversed(bot_vs)))
    f_top = bm.faces.new(top_vs)
    for i in range(n):
        bm.faces.new((bot_vs[i], bot_vs[(i + 1) % n], top_vs[(i + 1) % n], top_vs[i]))
    # Poke + subdivide cap interiors to mimic dense CAD triangulation with redundant interior vertices
    bmesh.ops.poke(bm, faces=[f_bot, f_top])
    bm.normal_update()
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_grazing_bevel_sliver_fixture():
    # Closed triangulated block (20mm x 10mm x 5mm) with an intentional microscopic grazing corner sliver (<0.015mm).
    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(0.020, 0.010, 0.005), verts=ret["verts"])
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    # Split one long top edge very close (0.012mm) to a corner to create a microscopic grazing sliver triangle
    bm.edges.ensure_lookup_table()
    target_e = max(bm.edges, key=lambda e: e.calc_length())
    v_a = target_e.verts[0]
    frac = 0.000012 / max(target_e.calc_length(), 1e-9)
    bmesh.utils.edge_split(target_e, v_a, min(0.05, max(1e-5, frac)))
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    bm.normal_update()
    me = bpy.data.meshes.new("Grazing_Bevel_Pad")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("Grazing_Bevel_Pad", me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_domed_fastener_fixture():
    # Over-tessellated 64-segment domed cylindrical fastener ring (radius 2.5mm, inner socket bore 0.9mm)
    # with dense smooth dome rings (< 1 deg local dihedral, triggering flat_waste).
    bm = bmesh.new()
    segs = 64
    rings = []
    # Closed cross-section profile (outer cylinder -> smooth dome -> inner bore -> flat bottom -> back to outer)
    profile = []
    # Outer vertical wall (5 bands)
    for k in range(5):
        profile.append((0.00250, 0.00020 * k))
    # Gently domed top shoulder (12 smooth bands)
    for k in range(1, 13):
        t = k / 12.0
        r = 0.00250 * (1.0 - t) + 0.00090 * t
        z = 0.00080 + 0.00045 * math.sin(0.5 * math.pi * t)
        profile.append((r, z))
    # Inner recessed bore wall (3 bands down)
    for k in range(1, 4):
        profile.append((0.00090, 0.00125 - 0.00041 * k))
    # Flat bottom washer face (3 bands outward)
    for k in range(1, 4):
        t = k / 4.0
        profile.append((0.00090 + 0.00160 * t, 0.0))

    for r, z in profile:
        ring = []
        for k in range(segs):
            a = 2.0 * math.pi * k / segs
            ring.append(bm.verts.new((r * math.cos(a), r * math.sin(a), z)))
        rings.append(ring)
    n_p = len(rings)
    for ri in range(n_p):
        r0, r1 = rings[ri], rings[(ri + 1) % n_p]
        for k in range(segs):
            bm.faces.new((r0[k], r0[(k + 1) % segs], r1[(k + 1) % segs], r1[k]))
    bm.normal_update()
    me = bpy.data.meshes.new("Domed_Fastener")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("Domed_Fastener", me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


clear_scene()
res = {}

# 1. Stepped heatsink coplanar island & pole cleanup
hs = build_stepped_heatsink_fixture()
hs_orig = hs.data.copy()
hs_before = TA.audit_object(hs, profile="hardsurface", unit_scale="meters")
TH.clean_planar_islands_and_poles(
    hs, flat_deg=0.95, sharp_deg=30.0, unit_scale="meters", max_dev_mm=0.025, loops_first=True
)
hs_after = TA.audit_object(hs, profile="hardsurface", unit_scale="meters")
res["heatsink"] = {
    "before": hs_before,
    "after": hs_after,
    "open_edges": open_edge_count(hs.data),
    "max_dev_mm": max_dev_mm(hs_orig, hs.data),
}

# 2a. Rounded-rectangle metallic pads (Mode B moderate aspect + Mode C extreme aspect)
for label, w, h, r, d in (
    ("pad_mode_b", 0.014, 0.022, 0.0015, 0.001),
    ("pad_mode_c", 0.040, 0.040, 0.0018, 0.001),
):
    pad = build_rounded_rect_pad(label, w, h, r, d)
    pad_orig = pad.data.copy()
    RHS.clean_planar_quads(pad, angle_deg=1.0, preserve_sharp_deg=30.0, preserve_uvs=True)
    pad_after = TA.audit_object(pad, profile="hardsurface", unit_scale="meters")
    res[label] = {
        "after": pad_after,
        "open_edges": open_edge_count(pad.data),
        "max_dev_mm": max_dev_mm(pad_orig, pad.data),
    }

# 2b. Microscopic grazing bevel sliver collapse
gpad = build_grazing_bevel_sliver_fixture()
gpad_orig = gpad.data.copy()
gpad_before = TA.audit_object(gpad, profile="hardsurface", unit_scale="meters")
gcol = RHS.collapse_grazing_bevel_slivers(gpad, min_angle_deg=8.0, max_disp_mm=0.03, unit_scale="meters")
gpad_after = TA.audit_object(gpad, profile="hardsurface", unit_scale="meters")
res["grazing_bevel"] = {
    "before_slivers": gpad_before["slivers"]["count"],
    "after_slivers": gpad_after["slivers"]["count"],
    "collapsed": gcol["edges_collapsed"],
    "open_edges": open_edge_count(gpad.data),
    "max_dev_mm": max_dev_mm(gpad_orig, gpad.data),
}

# 3. Over-tessellated domed fastener head coarsening + cap clean
fast = build_domed_fastener_fixture()
fast_orig = fast.data.copy()
fast_before = TA.audit_object(fast, profile="hardsurface", unit_scale="meters")
RHS.coarsen_smooth_quad_loops(fast, max_disp_mm=0.035, unit_scale="meters", sharp_deg=30.0, max_passes=12)
TH.clean_quad_strips_and_caps(fast, flat_deg=1.0, sharp_deg=30.0, preserve_uvs=True, sync_seams=True)
fast_after = TA.audit_object(fast, profile="hardsurface", unit_scale="meters")
res["domed_fastener"] = {
    "before": fast_before,
    "after": fast_after,
    "open_edges": open_edge_count(fast.data),
    "max_dev_mm": max_dev_mm(fast_orig, fast.data),
}

print("V4_REGRESSION_RESULT " + json.dumps(res))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestRetopoHardsurfaceV4Regressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(OUT_DIR, exist_ok=True)
        driver_path = os.path.join(OUT_DIR, "_v4_regression_driver.py")
        with open(driver_path, "w", encoding="utf-8") as fh:
            fh.write(_V4_REGRESSION_DRIVER)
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
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("V4_REGRESSION_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender regression driver failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.res = json.loads(line[len("V4_REGRESSION_RESULT ") :])

    def test_stepped_heatsink_coplanar_cleanup(self):
        hs = self.res["heatsink"]
        after = hs["after"]
        self.assertTrue(after["pass"], after["issues"])
        self.assertEqual(after["arity"]["ngons"], 0)
        self.assertEqual(after["slivers"]["count"], 0)
        self.assertEqual(hs["open_edges"], 0)
        self.assertLessEqual(after["flat_waste"]["share"], 0.10)
        self.assertGreaterEqual(after["arity"]["quad_rate"], 0.75)
        self.assertLessEqual(hs["max_dev_mm"], 0.05)
        self.assertLess(after["counts"]["tris"], hs["before"]["counts"]["tris"])

    def test_rounded_rect_contact_pads_sliver_free(self):
        for key in ("pad_mode_b", "pad_mode_c"):
            pad = self.res[key]
            after = pad["after"]
            self.assertTrue(after["pass"], f"{key}: {after['issues']}")
            self.assertEqual(after["slivers"]["count"], 0)
            self.assertEqual(after["arity"]["ngons"], 0)
            self.assertEqual(pad["open_edges"], 0)
            self.assertGreaterEqual(after["arity"]["quad_rate"], 0.75)
            self.assertLessEqual(after["flat_waste"]["share"], 0.10)
            self.assertLessEqual(pad["max_dev_mm"], 0.01)

    def test_grazing_bevel_sliver_collapse_watertight(self):
        gb = self.res["grazing_bevel"]
        self.assertGreater(gb["before_slivers"], 0)
        self.assertGreaterEqual(gb["collapsed"], 1)
        self.assertEqual(gb["after_slivers"], 0)
        self.assertEqual(gb["open_edges"], 0)
        self.assertLessEqual(gb["max_dev_mm"], 0.03)

    def test_domed_fastener_coarsening_and_cap_cleanup(self):
        fast = self.res["domed_fastener"]
        after = fast["after"]
        self.assertTrue(after["pass"], after["issues"])
        self.assertEqual(after["arity"]["ngons"], 0)
        self.assertEqual(after["slivers"]["count"], 0)
        self.assertEqual(after["poles"]["star_pole_count"], 0)
        self.assertEqual(fast["open_edges"], 0)
        self.assertLessEqual(after["flat_waste"]["share"], 0.10)
        self.assertLess(after["counts"]["tris"], fast["before"]["counts"]["tris"] * 0.5)
        self.assertLessEqual(fast["max_dev_mm"], 0.05)


_WAVE_B_V3_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import retopo_hardsurface as RHS
import topo_audit as TA
import topo_holes as TH


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def max_dev_mm(me_orig, me_opt, mm_per_unit=1000.0):
    bm0 = bmesh.new()
    bm0.from_mesh(me_orig)
    bvh0 = BVHTree.FromBMesh(bm0)
    bm1 = bmesh.new()
    bm1.from_mesh(me_opt)
    bvh1 = BVHTree.FromBMesh(bm1)
    dmax = 0.0
    for v in bm1.verts:
        _loc, _n, _i, dist = bvh0.find_nearest(v.co)
        if dist is not None and dist > dmax:
            dmax = dist
    for v in bm0.verts:
        _loc, _n, _i, dist = bvh1.find_nearest(v.co)
        if dist is not None and dist > dmax:
            dmax = dist
    bm0.free()
    bm1.free()
    return round(dmax * mm_per_unit, 5)


def edge_jump_mean(bm):
    ratios = []
    for v in bm.verts:
        if not v.is_valid or v.is_boundary or len(v.link_edges) < 3:
            continue
        ls = [e.calc_length() for e in v.link_edges if e.calc_length() > 1e-12]
        if len(ls) >= 2:
            ratios.append(max(ls) / min(ls))
    return float(np.mean(ratios)) if ratios else 1.0


def radial_ring_uniformity_dome(bm, z_min_m=0.00105):
    # Measure radial consistency across dome interior vertices (group into radial bands -> 1 - mean CV)
    pts = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts if v.co.z > z_min_m], dtype=np.float64)
    if len(pts) < 12:
        return 0.0
    rs = np.linalg.norm(pts[:, :2], axis=1)
    # Cluster into 4 radial quantile bands and check local radial spread + neighbor edge consistency
    qs = np.quantile(rs, [0.0, 0.25, 0.50, 0.75, 1.0])
    cvs = []
    for k in range(4):
        band = rs[(rs >= qs[k] - 1e-9) & (rs <= qs[k + 1] + 1e-9)]
        if len(band) >= 4 and band.mean() > 1e-9:
            cvs.append(float(band.std() / band.mean()))
    return round(max(0.0, 1.0 - (float(np.mean(cvs)) if cvs else 1.0)), 5)


def build_jagged_domed_recessed_fastener():
    # 32-seg pan-head domed fastener (r=2.5mm, dome rise 0.60mm) with a central recessed '+' cross slot
    # and deliberately uneven jagged intermediate radial rings (mimicking algorithmic auto-retopo!).
    bm = bmesh.new()
    segs = 32
    r_out = 0.00250
    h_cyl = 0.00100
    h_dome = 0.00060

    def dome_z(x, y):
        # Smooth spherical pan-head dome cap (gentle ~24 deg slope at rim -> realistic fastener head!)
        r2 = min(x * x + y * y, r_out * r_out)
        return h_cyl + h_dome * (1.0 - r2 / (r_out * r_out))

    # Outer cylinder wall (bottom z=0 -> rim z=h_cyl)
    bot_ring = []
    rim_ring = []
    for k in range(segs):
        a = 2.0 * math.pi * k / segs
        x, y = r_out * math.cos(a), r_out * math.sin(a)
        bot_ring.append(bm.verts.new((x, y, 0.0)))
        rim_ring.append(bm.verts.new((x, y, h_cyl)))
    for k in range(segs):
        k1 = (k + 1) % segs
        bm.faces.new((bot_ring[k], bot_ring[k1], rim_ring[k1], rim_ring[k]))
    # Clean bottom cap (concentric all-quad 32 -> 16 -> 8 cap, 0 slivers!)
    bot_2d = np.array([[v.co.x, v.co.y] for v in bot_ring], dtype=np.float64)
    bot_cap = TH.build_concentric_polar_cap_2d(bot_2d, inner_loop_2d=None, min_inner_segs=8)
    bot_vmap = {i: bot_ring[i] for i in range(segs)}
    for vid in range(segs, len(bot_cap["verts_2d"])):
        p2 = bot_cap["verts_2d"][vid]
        bot_vmap[vid] = bm.verts.new((float(p2[0]), float(p2[1]), 0.0))
    for fp in bot_cap["faces"]:
        bm.faces.new([bot_vmap[i] for i in reversed(fp)])

    # Central recessed '+' cross slot (12 verts in CCW order starting near angle 0 deg -> valid manifold dome!)
    a_arm, w_arm = 0.00085, 0.00024
    cross_pts_ccw = [
        (a_arm, -w_arm), (a_arm, w_arm), (w_arm, w_arm), (w_arm, a_arm),
        (-w_arm, a_arm), (-w_arm, w_arm), (-a_arm, w_arm), (-a_arm, -w_arm),
        (-w_arm, -w_arm), (-w_arm, -a_arm), (w_arm, -a_arm), (w_arm, -w_arm),
    ]
    slot_top = [bm.verts.new((x, y, dome_z(x, y))) for x, y in cross_pts_ccw]
    slot_bot = [bm.verts.new((x, y, 0.00065)) for x, y in cross_pts_ccw]
    nc = len(slot_top)
    for k in range(nc):
        k1 = (k + 1) % nc
        bm.faces.new((slot_top[k], slot_top[k1], slot_bot[k1], slot_bot[k]))
    # Cap slot floor cleanly (star-quad around 1 center vert -> 0 slivers on floor!)
    c_fl = bm.verts.new((0.0, 0.0, 0.00065))
    for k in range(0, nc, 2):
        bm.faces.new((c_fl, slot_bot[k], slot_bot[(k + 1) % nc], slot_bot[(k + 2) % nc]))

    # Build deliberately jagged/uneven radial dome rings between rim_ring (32) and slot_top (12)
    rings = [rim_ring]
    for ri, base_r in enumerate((0.00215, 0.00175, 0.00135)):
        ring_v = []
        for k in range(segs):
            # Intentional radial & angular jaggedness!
            jitter_r = 1.0 + (0.10 if (k + ri) % 2 == 0 else -0.09)
            jitter_a = (0.03 if (k % 3 == 0) else -0.025)
            a = 2.0 * math.pi * k / segs + jitter_a
            rr = max(0.00110, min(r_out - 0.00012, base_r * jitter_r))
            x, y = rr * math.cos(a), rr * math.sin(a)
            ring_v.append(bm.verts.new((x, y, dome_z(x, y))))
        rings.append(ring_v)

    for r_idx in range(len(rings) - 1):
        ra, rb = rings[r_idx], rings[r_idx + 1]
        for k in range(segs):
            k1 = (k + 1) % segs
            bm.faces.new((ra[k], ra[k1], rb[k1], rb[k]))

    # Bridge innermost jagged ring (32) to slot_top (12) monotonically by actual azimuth (0 creases!)
    in_r = rings[-1]
    anchors = [31, 1, 4, 7, 9, 12, 15, 17, 20, 23, 25, 28]
    for k in range(nc):
        i0, i1 = anchors[k], anchors[(k + 1) % nc]
        chain = [in_r[i0]]
        idx = i0
        while idx != i1:
            idx = (idx + 1) % segs
            chain.append(in_r[idx])
        c0, c1 = slot_top[k], slot_top[(k + 1) % nc]
        if len(chain) == 2:
            bm.faces.new((chain[0], chain[1], c1, c0))
        else:
            mid = (len(chain) - 1) // 2
            for j in range(mid):
                bm.faces.new((chain[j], chain[j + 1], c0))
            bm.faces.new((chain[mid], c1, c0))
            for j in range(mid, len(chain) - 1):
                bm.faces.new((chain[j], chain[j + 1], c1))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    me = bpy.data.meshes.new("Jagged_Domed_Fastener")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("Jagged_Domed_Fastener", me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_fan_endcap_heatsink():
    # Stepped beveled heatsink top/end-cap with 2 long parallel rails (12 rungs) + 45-deg corner chamfers
    # whose planar cap is deliberately filled with ugly diagonal radial fan triangles/quads!
    bm = bmesh.new()
    # Outline in XY (50mm x 14mm beveled rail cap, depth 8mm along Z)
    pts = []
    # Bottom rail y = -0.007, x from -0.021 -> +0.021 (13 verts)
    for k in range(13):
        pts.append((-0.021 + 0.042 * k / 12.0, -0.007))
    # Right 45-deg chamfer + short right end
    pts.append((0.025, -0.003))
    pts.append((0.025, 0.003))
    # Top rail y = +0.007, x from +0.021 -> -0.021 (13 verts)
    for k in range(13):
        pts.append((0.021 - 0.042 * k / 12.0, 0.007))
    # Left 45-deg chamfer + short left end
    pts.append((-0.025, 0.003))
    pts.append((-0.025, -0.003))

    n = len(pts)
    bot_vs = [bm.verts.new((x, y, 0.0)) for x, y in pts]
    top_vs = [bm.verts.new((x, y, 0.008)) for x, y in pts]
    for i in range(n):
        i1 = (i + 1) % n
        bm.faces.new((bot_vs[i], bot_vs[i1], top_vs[i1], top_vs[i]))

    # Bottom face: clean normal n-gon -> triangulate
    f_bot = bm.faces.new(list(reversed(bot_vs)))
    bmesh.ops.triangulate(bm, faces=[f_bot])
    # Top face: DELIBERATELY poke with an off-center fan hub -> ugly diagonal fan tris/quads (0 degenerate faces!)
    f_top = bm.faces.new(top_vs)
    res_poke = bmesh.ops.poke(bm, faces=[f_top])
    for v_c in res_poke.get("verts", []):
        v_c.co.x += 0.004
        v_c.co.y -= 0.002
    bm.normal_update()
    # Pair every other fan tri into skewed diagonal fan quads so we have BOTH diagonal fan quads & tris!
    top_tris = [f for f in bm.faces if f.normal.z > 0.9 and len(f.verts) == 3]
    bmesh.ops.join_triangles(
        bm, faces=top_tris, angle_face_threshold=math.radians(5.0), angle_shape_threshold=math.radians(85.0)
    )
    bm.normal_update()
    me = bpy.data.meshes.new("Fan_Endcap_Heatsink")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("Fan_Endcap_Heatsink", me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_jittered_curved_quad_shell():
    # Smooth curved spherical dome quad grid (20mm radius) with deliberate tangential auto-retopo jitter!
    bm = bmesh.new()
    nx, ny = 10, 10
    R = 0.080
    grid = []
    for j in range(ny + 1):
        row = []
        for i in range(nx + 1):
            u = -0.010 + 0.020 * (i / nx)
            v = -0.010 + 0.020 * (j / ny)
            # Add tangential jitter ONLY on interior vertices (leaving boundary fixed!)
            if 0 < i < nx and 0 < j < ny:
                du = (0.00042 if (i + j) % 2 == 0 else -0.00038)
                dv = (-0.00036 if (i % 2 == 0) else 0.00034)
                u += du
                v += dv
            z = math.sqrt(max(1e-6, R * R - u * u - v * v)) - R * 0.85
            row.append(bm.verts.new((u, v, z)))
        grid.append(row)
    for j in range(ny):
        for i in range(nx):
            bm.faces.new((grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i]))
    bm.normal_update()
    me = bpy.data.meshes.new("Jittered_Quad_Shell")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("Jittered_Quad_Shell", me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


clear_scene()
out = {}

# Test 1: rebuild_concentric_dome_cap on jagged domed recessed fastener
fast = build_jagged_domed_recessed_fastener()
fast_orig = fast.data.copy()
bm1 = bmesh.new()
bm1.from_mesh(fast.data)
bm1.normal_update()
TH._mark_sharp_and_seams(bm1, sharp_deg=30.0)
dome_ej_before = edge_jump_mean(bm1)
dome_unif_before = radial_ring_uniformity_dome(bm1)
dome_res = TH.rebuild_concentric_dome_cap(bm1, sharp_deg=30.0, max_dev_mm=0.025, unit_scale="meters")
TH._mark_sharp_and_seams(bm1, sharp_deg=30.0)
dome_ej_after = edge_jump_mean(bm1)
dome_unif_after = radial_ring_uniformity_dome(bm1)
dome_open = sum(1 for e in bm1.edges if e.is_boundary)
bm1.to_mesh(fast.data)
bm1.free()
fast.data.update()
dome_audit = TA.audit_object(fast, profile="hardsurface", unit_scale="meters")
out["dome_cap"] = {
    "res": dome_res,
    "edge_jump_before": round(dome_ej_before, 4),
    "edge_jump_after": round(dome_ej_after, 4),
    "uniformity_before": dome_unif_before,
    "uniformity_after": dome_unif_after,
    "open_edges": dome_open,
    "max_dev_mm": max_dev_mm(fast_orig, fast.data),
    "audit": dome_audit,
}

# Test 2: align_bevel_endcap_loops on stepped beveled heatsink with diagonal fan quads
hs = build_fan_endcap_heatsink()
hs_orig = hs.data.copy()
bm2 = bmesh.new()
bm2.from_mesh(hs.data)
bm2.normal_update()
RHS._mark_sharp_and_seams(bm2, sharp_deg=30.0)
ec_res = RHS.align_bevel_endcap_loops(bm2, flat_deg=1.0, sharp_deg=30.0, max_dev_mm=0.025, unit_scale="meters")
RHS._mark_sharp_and_seams(bm2, sharp_deg=30.0)
ec_open = sum(1 for e in bm2.edges if e.is_boundary)
bm2.to_mesh(hs.data)
bm2.free()
hs.data.update()
ec_audit = TA.audit_object(hs, profile="hardsurface", unit_scale="meters")
out["endcap_align"] = {
    "res": ec_res,
    "open_edges": ec_open,
    "max_dev_mm": max_dev_mm(hs_orig, hs.data),
    "audit": ec_audit,
}

# Test 3: relax_quad_flow_tangential on jittered curved quad shell
sh = build_jittered_curved_quad_shell()
sh_orig = sh.data.copy()
bm3 = bmesh.new()
bm3.from_mesh(sh.data)
bm3.normal_update()
bvh3 = BVHTree.FromBMesh(bm3)
rx_res = RHS.relax_quad_flow_tangential(bm3, bvh=bvh3, iters=4, max_dev_mm=0.02, unit_scale="meters")
del bvh3
bm3.to_mesh(sh.data)
bm3.free()
sh.data.update()
rx_audit = TA.audit_object(sh, profile="hardsurface", unit_scale="meters")
out["quad_relax"] = {
    "res": rx_res,
    "max_dev_mm": max_dev_mm(sh_orig, sh.data),
    "audit": rx_audit,
}

print("WAVE_B_V3_RESULT " + json.dumps(out))
"""


class TestWaveBHumanFlowPurePython(unittest.TestCase):
    """Fast pure-NumPy tests for Wave-B v3 concentric polar-to-quad step-downs."""

    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
        import topo_holes as TH  # noqa: PLC0415

        self.TH = TH

    def test_concentric_polar_cap_32_16_8_all_quad_stepdown(self):
        import math  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415

        angs = np.linspace(0.0, 2.0 * math.pi, 32, endpoint=False)
        outer = np.column_stack([2.5 * np.cos(angs), 2.5 * np.sin(angs)])
        res = self.TH.build_concentric_polar_cap_2d(outer, inner_loop_2d=None, min_inner_segs=8)

        self.assertEqual(res["step_downs"], 2)
        self.assertEqual([len(r) for r in res["ring_loops"]], [32, 16, 8])
        self.assertEqual(res["quad_rate"], 1.0)
        self.assertGreaterEqual(res["radial_uniformity"], 0.99)
        for fp in res["faces"]:
            self.assertEqual(len(fp), 4)
            pts = np.array([res["verts_2d"][i] for i in fp], dtype=np.float64)
            self.assertGreater(self.TH._signed_area_2d(pts), 0.0)
        # Verify zero valence-6 star poles among all interior vertices
        edges = set()
        for fp in res["faces"]:
            for k in range(len(fp)):
                a, b = fp[k], fp[(k + 1) % len(fp)]
                edges.add((a, b) if a < b else (b, a))
        deg = {}
        for a, b in edges:
            deg[a] = deg.get(a, 0) + 1
            deg[b] = deg.get(b, 0) + 1
        max_int_val = max(v for k, v in deg.items() if k >= 32)
        self.assertLessEqual(max_int_val, 5)

    def test_concentric_polar_cap_recessed_cross_and_hex_collar(self):
        import math  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415

        angs = np.linspace(0.0, 2.0 * math.pi, 32, endpoint=False)
        outer = np.column_stack([2.5 * np.cos(angs), 2.5 * np.sin(angs)])
        # CW 12-vert '+' cross slot
        a, w = 0.85, 0.22
        cross_cw = np.array(
            [
                (-w, a), (w, a), (w, w), (a, w), (a, -w), (w, -w),
                (w, -a), (-w, -a), (-w, -w), (-a, -w), (-a, w), (-w, w),
            ],
            dtype=np.float64,
        )
        res_c = self.TH.build_concentric_polar_cap_2d(outer, inner_loop_2d=cross_cw, min_inner_segs=8)
        self.assertEqual(len(res_c["collar_loop"]), 12)
        self.assertGreaterEqual(res_c["step_downs"], 1)
        self.assertGreaterEqual(res_c["quad_rate"], 0.80)
        for fp in res_c["faces"]:
            self.assertIn(len(fp), (3, 4))
            pts = np.array([res_c["verts_2d"][i] for i in fp], dtype=np.float64)
            self.assertGreater(self.TH._signed_area_2d(pts), 0.0)

        # CW 6-vert hex socket
        h_angs = np.linspace(0.0, -2.0 * math.pi, 6, endpoint=False)
        hex_cw = np.column_stack([0.8 * np.cos(h_angs), 0.8 * np.sin(h_angs)])
        res_h = self.TH.build_concentric_polar_cap_2d(outer, inner_loop_2d=hex_cw, min_inner_segs=8)
        self.assertEqual(len(res_h["collar_loop"]), 6)
        self.assertGreaterEqual(res_h["step_downs"], 2)
        for fp in res_h["faces"]:
            self.assertIn(len(fp), (3, 4))
            pts = np.array([res_h["verts_2d"][i] for i in fp], dtype=np.float64)
            self.assertGreater(self.TH._signed_area_2d(pts), 0.0)


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestWaveBHumanFlowBlender(unittest.TestCase):
    """Blender 5.2 regression tests for Wave-B v3 human-artist wireframe rhythm polish."""

    @classmethod
    def setUpClass(cls):
        os.makedirs(OUT_DIR, exist_ok=True)
        driver_path = os.path.join(OUT_DIR, "_wave_b_v3_driver.py")
        with open(driver_path, "w", encoding="utf-8") as fh:
            fh.write(_WAVE_B_V3_DRIVER)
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
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("WAVE_B_V3_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Wave-B v3 Blender driver failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.wb = json.loads(line[len("WAVE_B_V3_RESULT ") :])

    def test_rebuild_concentric_dome_cap_uniformity_and_accuracy(self):
        d = self.wb["dome_cap"]
        self.assertGreaterEqual(d["res"]["caps_rebuilt"], 1)
        self.assertEqual(d["audit"]["arity"]["ngons"], 0)
        self.assertEqual(d["audit"]["slivers"]["count"], 0)
        self.assertEqual(d["open_edges"], 0)
        self.assertLessEqual(d["max_dev_mm"], 0.025)
        self.assertLess(d["edge_jump_after"], d["edge_jump_before"])
        self.assertGreater(d["uniformity_after"], d["uniformity_before"])

    def test_align_bevel_endcap_loops_eliminates_diagonal_fan_quads(self):
        e = self.wb["endcap_align"]
        self.assertGreaterEqual(e["res"]["endcaps_aligned"], 1)
        self.assertLess(e["res"]["diagonal_edges_after"], e["res"]["diagonal_edges_before"])
        self.assertEqual(e["audit"]["arity"]["ngons"], 0)
        self.assertEqual(e["audit"]["slivers"]["count"], 0)
        self.assertEqual(e["open_edges"], 0)
        self.assertLessEqual(e["max_dev_mm"], 0.025)

    def test_relax_quad_flow_tangential_reduces_edge_jump_ratio(self):
        r = self.wb["quad_relax"]
        self.assertGreater(r["res"]["verts_relaxed"], 0)
        self.assertLess(r["res"]["edge_ratio_after"], r["res"]["edge_ratio_before"])
        self.assertEqual(r["res"]["folded_quads"], 0)
        self.assertLessEqual(r["res"]["max_dev_mm"], 0.02)
        self.assertLessEqual(r["max_dev_mm"], 0.02)
        self.assertEqual(r["audit"]["arity"]["ngons"], 0)
        self.assertEqual(r["audit"]["slivers"]["count"], 0)


if __name__ == "__main__":
    unittest.main()
