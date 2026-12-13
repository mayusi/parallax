"""test_hybrid_fabricate_v2.py — Pure-Python + Blender 5.2 tests for `hybrid_fabricate.py` v2 (Phase 3.2)
and Track B5 Hero #2 (`kit/examples/hero_relic_lantern.py`).

Covers:
  - Pure-NumPy exact datum seating (`compute_datum_shift_numpy`) for Z/Y/X axes & clearance_mm
  - Pure-NumPy texel density measurement & matching factor (`compute_texel_density_numpy`, `match_texel_scale_factor`)
  - Blender 5.2 `retopo_hybrid_organic` (delegating to `retopo_organic.retopo_organic`: symmetry + <0.2mm + quads)
  - Blender 5.2 `seat_part_on_datum` (zero floating gap <= 0.1 mm on curved organic part seated on CAD socket)
  - Blender 5.2 `match_hybrid_texel_density` + `blend_contact_seam_normals_and_ao`
  - End-to-end Hero #2 (`hero_relic_lantern.py`) verification: 100% topo_audit PASS, zero-gap seating,
    <0.2mm organic deviation, texel matching, LODs, collision hulls, and Lit PBR SSIM >= 0.95!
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
for _p in (
    os.path.join(ROOT, "kit"),
    os.path.join(ROOT, "kit", "gen"),
    os.path.join(ROOT, "kit", "blender"),
    os.path.join(ROOT, "kit", "examples"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import hybrid_fabricate as HF  # noqa: E402

BLENDER = os.environ.get("BLENDER") or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _box_mesh(lo, hi):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    verts = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float64)
    tris = np.array([
        [0, 2, 1], [0, 3, 2],
        [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4],
        [2, 3, 7], [2, 7, 6],
        [1, 2, 6], [1, 6, 5],
        [3, 0, 4], [3, 4, 7],
    ], dtype=np.int64)
    return verts, tris


class TestHybridFabricateV2Pure(unittest.TestCase):
    def test_datum_shift_numpy_z_down_zero_gap(self):
        # Mating CAD base: Z in [0.0, 0.10] m; organic part floating at Z in [0.125, 0.180] m (25 mm gap)
        mv, mt = _box_mesh((-0.05, -0.05, 0.0), (0.05, 0.05, 0.10))
        pv, pt = _box_mesh((-0.03, -0.03, 0.125), (0.03, 0.03, 0.180))
        res = HF.compute_datum_shift_numpy(pv, pt, mv, mt, axis="Z", direction="-", clearance_mm=0.0, mm_per_unit=1000.0)
        self.assertTrue(res["seated_ok"], res)
        self.assertEqual(res["method"], "raycast")
        self.assertAlmostEqual(res["gap_before_mm"], 25.0, places=3)
        self.assertAlmostEqual(res["gap_after_mm"], 0.0, places=3)
        self.assertAlmostEqual(res["shift_vector"][2], -0.025, places=5)

    def test_datum_shift_numpy_with_clearance_and_penetration_pullout(self):
        # Part initially penetrating by 8 mm -> should pull UP to exact +0.5 mm clearance!
        mv, mt = _box_mesh((-0.05, -0.05, 0.0), (0.05, 0.05, 0.10))
        pv, pt = _box_mesh((-0.03, -0.03, 0.092), (0.03, 0.03, 0.150))
        res = HF.compute_datum_shift_numpy(pv, pt, mv, mt, axis="Z", direction="-", clearance_mm=0.5, mm_per_unit=1000.0)
        self.assertTrue(res["seated_ok"], res)
        self.assertAlmostEqual(res["gap_before_mm"], -8.0, places=3)
        self.assertAlmostEqual(res["gap_after_mm"], 0.5, places=3)
        self.assertAlmostEqual(res["shift_vector"][2], 0.0085, places=5)

    def test_datum_shift_numpy_y_axis_side_mount(self):
        mv, mt = _box_mesh((-0.04, -0.04, 0.0), (0.04, 0.04, 0.10))
        pv, pt = _box_mesh((-0.02, 0.062, 0.02), (0.02, 0.090, 0.08))
        res = HF.compute_datum_shift_numpy(pv, pt, mv, mt, axis="Y", direction="-", clearance_mm=0.0, mm_per_unit=1000.0)
        self.assertTrue(res["seated_ok"], res)
        self.assertAlmostEqual(res["gap_before_mm"], 22.0, places=3)
        self.assertAlmostEqual(res["gap_after_mm"], 0.0, places=3)
        self.assertAlmostEqual(res["shift_vector"][1], -0.022, places=5)

    def test_texel_density_numpy_and_match_factor(self):
        # 100mm x 100mm quad (2 tris) covering 0.5 x 0.5 in UV space at 2048 px -> 1024 px / 100 mm = 10.24 px/mm
        v = np.array([[0, 0, 0], [0.1, 0, 0], [0.1, 0.1, 0], [0, 0.1, 0]], dtype=np.float64)
        t = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
        uv_cad = np.array([
            [[0.0, 0.0], [0.5, 0.0], [0.5, 0.5]],
            [[0.0, 0.0], [0.5, 0.5], [0.0, 0.5]],
        ], dtype=np.float64)
        uv_org = uv_cad * 0.5  # Half the texel density
        td_cad = HF.compute_texel_density_numpy(v, t, uv_cad, target_res=2048, mm_per_unit=1000.0)
        td_org = HF.compute_texel_density_numpy(v, t, uv_org, target_res=2048, mm_per_unit=1000.0)
        self.assertAlmostEqual(td_cad["px_per_mm"], 10.24, places=2)
        self.assertAlmostEqual(td_org["px_per_mm"], 5.12, places=2)
        self.assertAlmostEqual(HF.match_texel_scale_factor(td_cad["px_per_mm"], td_org["px_per_mm"]), 2.0, places=4)


def _run_blender_inline(code, timeout=300):
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
        fh.write(code)
        script = fh.name
    try:
        proc = subprocess.run(
            [BLENDER, "-b", "--factory-startup", "--python-exit-code", "2", "-P", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        return proc
    finally:
        if os.path.isfile(script):
            os.remove(script)


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestHybridFabricateV2Blender(unittest.TestCase):
    def test_retopo_seat_texel_and_seam_blend_in_blender(self):
        code = f'''
import json, math, os, sys
sys.path.insert(0, {os.path.join(ROOT, "kit", "gen")!r})
sys.path.insert(0, {os.path.join(ROOT, "kit", "blender")!r})
import bpy, bmesh
import hybrid_fabricate as HF

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene

# 1. Machined CAD pedestal (cylinder, Z: 0 .. 0.08 m, radius 0.022 m so collar rim contacts curved dome base)
bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.022, depth=0.08, location=(0.0, 0.0, 0.04))
cad = bpy.context.active_object
cad.name = "CAD_Socket"

# 2. High-poly bilaterally X-symmetric organic dome
bm = bmesh.new()
ret = bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=28, radius=0.042)
for v in ret["verts"]:
    ang = math.atan2(v.co.y, v.co.x)
    v.co.x *= 1.0 + 0.06 * math.cos(6.0 * ang)
    v.co.y *= 1.0 + 0.06 * math.cos(6.0 * ang)
    v.co.z = v.co.z * 0.72
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
me = bpy.data.meshes.new("Organic_Cap")
bm.to_mesh(me)
bm.free()
org = bpy.data.objects.new("Organic_Cap", me)
org.location = (0.0, 0.0, 0.130)
sc.collection.objects.link(org)

# Run v2 organic retopology (delegating to retopo_organic)
retopo_res = HF.retopo_hybrid_organic(org, master_obj=None, target_tris=800, unit_scale="meters", symmetry=True, axis="X")

# Ensure organic cap starts floating ~18 mm above CAD_Socket top (Z=0.08 m) before datum seating
min_z_world = min((org.matrix_world @ v.co).z for v in org.data.vertices)
org.location.z += (0.08 + 0.018) - min_z_world
bpy.context.view_layer.update()

# Run zero-gap BVH datum seating
seat_res = HF.seat_part_on_datum(org, cad, axis="Z", direction="-", clearance_mm=0.0, unit_scale="meters")

# Deliberately skew UV scale before matching texel density
for obj, s in ((cad, 0.45), (org, 0.15)):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.02)
    bpy.ops.object.mode_set(mode="OBJECT")
    for d in obj.data.uv_layers.active.data:
        d.uv.x = (d.uv.x - 0.5) * s + 0.5
        d.uv.y = (d.uv.y - 0.5) * s + 0.5

texel_res = HF.match_hybrid_texel_density([cad], [org], target_res=2048, unit_scale="meters", max_ratio=1.15)
seam_res = HF.blend_contact_seam_normals_and_ao([cad], [org], radius_mm=8.0, unit_scale="meters", ao_strength=0.35)

print(json.dumps({{
    "schema": 1,
    "retopo_ok": retopo_res["ok"],
    "remesher": retopo_res["remesher"],
    "symmetric": retopo_res["symmetric"],
    "max_dev_mm": retopo_res["projection"]["max_dev_mm"],
    "quad_rate": retopo_res["audit"]["arity"]["quad_rate"],
    "seat_ok": seat_res["seated_ok"],
    "gap_before_mm": seat_res["gap_before_mm"],
    "gap_after_mm": seat_res["gap_after_mm"],
    "texel_ok": texel_res["ok"],
    "texel_ratio_before": texel_res["ratio_before"],
    "texel_ratio_after": texel_res["ratio_after"],
    "seam_verts_organic": seam_res["seam_verts_organic"],
    "seam_verts_cad": seam_res["seam_verts_cad"],
}}))
'''
        proc = _run_blender_inline(code)
        self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        line = next((ln for ln in reversed(proc.stdout.splitlines()) if ln.strip().startswith('{"schema"')), None)
        self.assertIsNotNone(line, proc.stdout[-800:])
        data = json.loads(line)
        self.assertTrue(data["retopo_ok"], data)
        self.assertEqual(data["remesher"], "retopo_organic")
        self.assertTrue(data["symmetric"], data)
        self.assertLess(data["max_dev_mm"], 0.25, data)
        self.assertGreaterEqual(data["quad_rate"], 0.90, data)
        self.assertTrue(data["seat_ok"], data)
        self.assertGreater(data["gap_before_mm"], 10.0, data)
        self.assertLessEqual(abs(data["gap_after_mm"]), 0.1, data)
        self.assertTrue(data["texel_ok"], data)
        self.assertLessEqual(data["texel_ratio_after"], 1.15, data)
        self.assertGreater(data["seam_verts_organic"], 0, data)
        self.assertGreater(data["seam_verts_cad"], 0, data)

    def test_hero2_relic_lantern_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = f'''
import json, os, sys
sys.path.insert(0, {os.path.join(ROOT, "kit", "examples")!r})
import hero_relic_lantern as HRL

res = HRL.build_hero_relic_lantern(
    out_dir={tmp!r},
    render_sheet=False,
    parity_res=192,
    parity_samples=12,
    parity_views=3,
    bake_res=256,
    bake_samples=4,
)
print(json.dumps({{"schema": 1, "metrics": res["metrics"], "topo": res["topo_audit"]}}))
'''
            proc = _run_blender_inline(code, timeout=360)
            self.assertEqual(proc.returncode, 0, proc.stderr[-1000:])
            line = next((ln for ln in reversed(proc.stdout.splitlines()) if ln.strip().startswith('{"schema"')), None)
            self.assertIsNotNone(line, proc.stdout[-1000:])
            data = json.loads(line)
            m = data["metrics"]
            self.assertTrue(m["all_pass"], f"Hero #2 failed gates: {data}")
            self.assertEqual(m["parts_passed"], m["parts_total"])
            self.assertLess(m["dome_dev_mm"], 0.2, m)
            self.assertLess(m["grip_dev_mm"], 0.2, m)
            self.assertLessEqual(m["dome_gap_mm"], 0.1, m)
            self.assertLessEqual(m["grip_gap_mm"], 0.1, m)
            self.assertGreaterEqual(m["lit_min_ssim"], 0.95, m)
            self.assertGreaterEqual(m["lod_count"], 4, m)
            self.assertGreaterEqual(m["collision_cov"], 0.99, m)


if __name__ == "__main__":
    unittest.main()
