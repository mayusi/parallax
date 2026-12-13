"""Unit + Blender 5.2 integration tests for `rbx_detail_craft.py` and `rbx_v4_api.py` wiring.

Verifies:
  - Pure-Python / Pure-NumPy helpers: `classify_bevel_tiers` (primary/secondary/micro
    separation + studs-vs-meters physical scale invariance), `bevel_tier_weights`,
    `knurl_grid_dimensions`, `resolve_detail_scale`, and `V4AuthoringMixin` exposure.
  - Blender 5.2 operators: `apply_bevel_hierarchy`, `add_shadow_gap_seam`,
    `add_counterbored_seat`, `add_mating_collar_gasket`, `add_machined_knurl_band`.
  - `rbx.Asset` v4 mixin integration (`a.bevel_hierarchy`, `a.shadow_gap`,
    `a.counterbore_seat`, `a.mating_collar`, `a.knurl_band`) with 100% `topo_audit`
    PASS (0 n-gons, < 0.5% slivers, 100% sharp/seam sync, pre-UV'd, WeightedNormal).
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
BLENDER_DIR = os.path.join(ROOT, "kit", "blender")
sys.path.insert(0, BLENDER_DIR)
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import cad_check  # noqa: E402
import rbx_detail_craft as DC  # noqa: E402
import rbx_v4_api  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"

DETAIL_MIXIN_METHODS = (
    "bevel_hierarchy",
    "shadow_gap",
    "counterbore_seat",
    "mating_collar",
    "knurl_band",
)


def _make_box_mesh(lx: float, ly: float, lz: float):
    hx, hy, hz = 0.5 * lx, 0.5 * ly, 0.5 * lz
    verts = np.array(
        [
            (-hx, -hy, -hz),
            (hx, -hy, -hz),
            (hx, hy, -hz),
            (-hx, hy, -hz),
            (-hx, -hy, hz),
            (hx, -hy, hz),
            (hx, hy, hz),
            (-hx, hy, hz),
        ],
        dtype=np.float64,
    )
    faces = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 0, 4, 7),
    ]
    return verts, faces


def _make_stepped_housing_mesh_mm():
    """Build a pure-NumPy L-stepped housing (mm) with primary outer edges, concave secondary step, and micro rib."""
    # Main 100 x 80 x 60 mm block with an L-step cutout on top-right + a tiny 2 mm micro-step strip.
    # Profile in XZ extruded along Y in [-40, +40]:
    # Counter-clockwise 2D polygon (x, z):
    prof = [
        (-50.0, -30.0),  # 0 bottom-left
        (50.0, -30.0),   # 1 bottom-right
        (50.0, 10.0),    # 2 right wall up to step
        (10.0, 10.0),    # 3 concave step inner corner (secondary!)
        (10.0, 28.0),    # 4 vertical riser up to micro-lip
        (8.0, 28.0),     # 5 tiny 2 mm micro-ledge (micro!)
        (8.0, 30.0),     # 6 top-right corner
        (-50.0, 30.0),   # 7 top-left
    ]
    n = len(prof)
    verts = []
    for y in (-40.0, 40.0):
        for x, z in prof:
            verts.append((x, y, z))
    verts = np.array(verts, dtype=np.float64)

    faces = []
    # Side quads along Y
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, j, n + j, n + i))
    # Front (y=-40) and Back (y=+40) faces (triangulated/quad split cleanly to stay planar)
    # Split profile into 3 clean rectangles:
    # Bottom rect: (-50..50, -30..10), Upper-left rect: (-50..10, 10..28), Top-cap: (-50..8, 28..30)
    # Using polygon caps directly (valid for classify_bevel_tiers normal/edge math)
    faces.append(tuple(reversed(range(n))))
    faces.append(tuple(range(n, 2 * n)))
    return verts, faces


def _run_blender_snippet(code: str, timeout: int = 180) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
        fh.write(code)
        script_path = fh.name
    try:
        proc = subprocess.run(
            [BLENDER, "-b", "--python-exit-code", "1", "-P", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"Blender exited with code {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        marker = "JSON_RESULT:"
        for line in reversed(proc.stdout.splitlines()):
            if line.startswith(marker):
                return json.loads(line[len(marker):])
        raise AssertionError(f"No JSON_RESULT line found in stdout:\n{proc.stdout}")
    finally:
        if os.path.isfile(script_path):
            os.remove(script_path)


class TestDetailCraftPure(unittest.TestCase):
    def test_classify_bevel_tiers_box_all_primary(self):
        verts, faces = _make_box_mesh(0.10, 0.08, 0.06)  # 100x80x60 mm in meters
        res = DC.classify_bevel_tiers(verts, faces, mm_per_unit=1000.0)
        self.assertEqual(res["counts"]["total_sharp"], 12)
        self.assertEqual(res["counts"]["primary"], 12)
        self.assertEqual(res["counts"]["secondary"], 0)
        self.assertEqual(res["counts"]["micro"], 0)
        self.assertAlmostEqual(res["diag_mm"], math.sqrt(100**2 + 80**2 + 60**2), places=2)

    def test_classify_bevel_tiers_three_tiers_and_scale_invariance(self):
        verts_mm, faces = _make_stepped_housing_mesh_mm()
        verts_meters = verts_mm / 1000.0
        verts_studs = verts_mm / 280.0

        res_m = DC.classify_bevel_tiers(verts_meters, faces, mm_per_unit=1000.0)
        res_s = DC.classify_bevel_tiers(verts_studs, faces, mm_per_unit=280.0)

        # Must separate into all 3 tiers: primary outer box, secondary concave step, micro 2 mm ledge
        self.assertGreater(res_m["counts"]["primary"], 0)
        self.assertGreater(res_m["counts"]["secondary"], 0)
        self.assertGreater(res_m["counts"]["micro"], 0)

        # Exact physical scale invariance between meters (1000 mm/u) and studs (280 mm/u)
        self.assertEqual(res_m["primary"], res_s["primary"])
        self.assertEqual(res_m["secondary"], res_s["secondary"])
        self.assertEqual(res_m["micro"], res_s["micro"])
        self.assertAlmostEqual(res_m["diag_mm"], res_s["diag_mm"], places=2)

    def test_parameter_scaling_and_validation(self):
        w = DC.bevel_tier_weights(primary_mm=2.0, secondary_mm=0.8, micro_mm=0.25)
        self.assertAlmostEqual(w["max_mm"], 2.0)
        self.assertAlmostEqual(w["primary"], 1.0)
        self.assertAlmostEqual(w["secondary"], 0.4)
        self.assertAlmostEqual(w["micro"], 0.125)

        self.assertAlmostEqual(DC.resolve_detail_scale("meters"), 1000.0)
        self.assertAlmostEqual(DC.resolve_detail_scale("studs"), 280.0)
        self.assertAlmostEqual(DC.resolve_detail_scale("cm"), 10.0)

        plan = DC.knurl_grid_dimensions(radius_mm=22.0, length_mm=14.0, pitch_mm=2.0, depth_mm=0.4)
        self.assertEqual(plan["nu"] % 4, 0)
        self.assertGreaterEqual(plan["nu"], 12)
        self.assertGreaterEqual(plan["nv"], 2)
        self.assertGreater(plan["safe_depth_mm"], 0.0)

        with self.assertRaises(ValueError):
            DC.bevel_tier_weights(primary_mm=0.0)
        with self.assertRaises(ValueError):
            DC.knurl_grid_dimensions(radius_mm=-5.0)

    def test_v4_api_wires_all_5_detail_craft_methods(self):
        for name in DETAIL_MIXIN_METHODS:
            self.assertIn(name, rbx_v4_api.V4_METHODS)
            self.assertTrue(callable(getattr(rbx_v4_api.V4AuthoringMixin, name, None)))
            self.assertTrue(callable(getattr(rbx_v4_api, name, None)))


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestDetailCraftBlender(unittest.TestCase):
    def test_all_5_operators_pass_topo_audit_in_blender_52(self):
        code = f"""
import json, math, sys
sys.path.insert(0, {BLENDER_DIR!r})
import bpy, bmesh
import rbx_detail_craft as DC
import topo_audit as TA

bpy.ops.wm.read_factory_settings(use_empty=True)

# 1. apply_bevel_hierarchy on a housing box
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
box = bpy.context.active_object
box.name = "HousingBox"
box.scale = (0.09, 0.06, 0.07)
bpy.ops.object.transform_apply(scale=True)
bev_res = DC.apply_bevel_hierarchy(box, primary_mm=2.0, secondary_mm=0.8, micro_mm=0.25, segments=2, unit_scale="meters")
bev_audit = TA.audit_object(box, unit_scale="meters")
has_bw_attr = "bevel_weight_edge" in box.data.attributes
bev_mod = next((m for m in box.modifiers if m.type == "BEVEL"), None)
wn_mod = next((m for m in box.modifiers if m.type == "WEIGHTED_NORMAL"), None)

# 2. add_shadow_gap_seam on a raw housing box
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.15, 0.0, 0.0))
gap_box = bpy.context.active_object
gap_box.name = "ShadowGapBox"
gap_box.scale = (0.09, 0.06, 0.07)
bpy.ops.object.transform_apply(scale=True)
gap_res = DC.add_shadow_gap_seam(gap_box, (0.15, 0.0, 0.0), (0.0, 1.0, 0.0), gap_mm=0.8, depth_mm=1.2, bevel_mm=0.2, unit_scale="meters")
gap_audit = TA.audit_object(gap_box, unit_scale="meters")

# 3. add_counterbored_seat (recessed_cut seat + second off-center seat on same face)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.30, 0.0, 0.0))
cb_box = bpy.context.active_object
cb_box.name = "CounterboreBox"
cb_box.scale = (0.09, 0.06, 0.07)
bpy.ops.object.transform_apply(scale=True)
cb1 = DC.add_counterbored_seat(cb_box, (0.30 - 0.014, 0.03, 0.010), (0.0, 1.0, 0.0), bolt_dia_mm=5.0, seat_depth_mm=2.5, chamfer_mm=0.5, unit_scale="meters")
cb2 = DC.add_counterbored_seat(cb_box, (0.30 + 0.028, 0.03, -0.018), (0.0, 1.0, 0.0), bolt_dia_mm=5.0, seat_depth_mm=2.5, chamfer_mm=0.5, unit_scale="meters")
cb_audit = TA.audit_object(cb_box, unit_scale="meters")

# 4. add_mating_collar_gasket along +Y axis
col_res = DC.add_mating_collar_gasket("LensCollar", (0.45, 0.0, 0.0), axis="Y", radius_mm=18.0, flange_width_mm=4.5, collar_height_mm=5.0, gasket_mm=1.2, bolts=6, unit_scale="meters")
col_audits = {{o.name: TA.audit_object(o, unit_scale="meters") for o in col_res["objects"]}}

# 5. add_machined_knurl_band
knurl = DC.add_machined_knurl_band("FocusKnurl", radius_mm=22.0, length_mm=14.0, pitch_mm=2.0, depth_mm=0.4, unit_scale="meters")
knurl_audit = TA.audit_object(knurl, unit_scale="meters")

out = {{
    "bev": {{
        "pass": bev_audit["pass"],
        "has_attr": has_bw_attr,
        "limit_method": bev_mod.limit_method if bev_mod else None,
        "clamp_overlap": bool(bev_mod.use_clamp_overlap) if bev_mod else False,
        "wn_keep_sharp": bool(wn_mod.keep_sharp) if wn_mod else False,
        "eval_ngons": bev_res["evaluated_arity"]["ngons"],
        "eval_quad_rate": bev_res["evaluated_arity"]["quad_rate"],
        "eval_faces": bev_res["evaluated_arity"]["total_faces"],
        "base_ngons": bev_audit["arity"]["ngons"],
        "base_slivers": bev_audit["slivers"]["share"],
        "base_sync": bev_audit["sharp_seam"]["sync_rate"],
    }},
    "gap": {{
        "pass": gap_audit["pass"],
        "groove_faces": gap_res["groove_faces"],
        "mat_idx": gap_res["material_index"],
        "quad_rate": gap_audit["arity"]["quad_rate"],
        "ngons": gap_audit["arity"]["ngons"],
        "slivers": gap_audit["slivers"]["share"],
        "sync": gap_audit["sharp_seam"]["sync_rate"],
        "has_wn": any(m.type == "WEIGHTED_NORMAL" and m.keep_sharp for m in gap_box.modifiers),
    }},
    "cb": {{
        "pass": cb_audit["pass"],
        "mode1": cb1["mode"],
        "mode2": cb2["mode"],
        "recess_y": round(cb1["surface_origin"][1] - cb1["seat_origin"][1], 6),
        "seat_normal": cb1["seat_normal"],
        "quad_rate": cb_audit["arity"]["quad_rate"],
        "ngons": cb_audit["arity"]["ngons"],
        "slivers": cb_audit["slivers"]["share"],
        "sync": cb_audit["sharp_seam"]["sync_rate"],
    }},
    "collar": {{
        "count": len(col_res["objects"]),
        "bolt_positions": len(col_res["bolt_positions"]),
        "all_pass": all(r["pass"] for r in col_audits.values()),
        "max_ngons": max(r["arity"]["ngons"] for r in col_audits.values()),
        "min_quad_rate": min(r["arity"]["quad_rate"] for r in col_audits.values()),
        "max_slivers": max(r["slivers"]["share"] for r in col_audits.values()),
        "min_sync": min(r["sharp_seam"]["sync_rate"] for r in col_audits.values()),
    }},
    "knurl": {{
        "pass": knurl_audit["pass"],
        "faces": knurl_audit["arity"]["total_faces"],
        "quad_rate": knurl_audit["arity"]["quad_rate"],
        "ngons": knurl_audit["arity"]["ngons"],
        "slivers": knurl_audit["slivers"]["share"],
        "star_poles": knurl_audit["poles"]["star_pole_count"],
        "sync": knurl_audit["sharp_seam"]["sync_rate"],
        "has_uv": knurl.data.uv_layers.active is not None,
        "has_wn": any(m.type == "WEIGHTED_NORMAL" and m.keep_sharp for m in knurl.modifiers),
    }},
}}
print("JSON_RESULT:" + json.dumps(out))
"""
        res = _run_blender_snippet(code)

        # 1. Bevel hierarchy
        self.assertTrue(res["bev"]["pass"])
        self.assertTrue(res["bev"]["has_attr"])
        self.assertEqual(res["bev"]["limit_method"], "WEIGHT")
        self.assertTrue(res["bev"]["clamp_overlap"])
        self.assertTrue(res["bev"]["wn_keep_sharp"])
        self.assertEqual(res["bev"]["eval_ngons"], 0)
        self.assertEqual(res["bev"]["eval_quad_rate"], 1.0)
        self.assertGreater(res["bev"]["eval_faces"], 6)
        self.assertEqual(res["bev"]["base_ngons"], 0)
        self.assertLess(res["bev"]["base_slivers"], 0.005)
        self.assertGreaterEqual(res["bev"]["base_sync"], 0.99)

        # 2. Shadow gap seam
        self.assertTrue(res["gap"]["pass"])
        self.assertGreater(res["gap"]["groove_faces"], 0)
        self.assertGreaterEqual(res["gap"]["mat_idx"], 1)
        self.assertEqual(res["gap"]["quad_rate"], 1.0)
        self.assertEqual(res["gap"]["ngons"], 0)
        self.assertLess(res["gap"]["slivers"], 0.005)
        self.assertGreaterEqual(res["gap"]["sync"], 0.99)
        self.assertTrue(res["gap"]["has_wn"])

        # 3. Counterbored seat
        self.assertTrue(res["cb"]["pass"])
        self.assertEqual(res["cb"]["mode1"], "recessed_cut")
        self.assertAlmostEqual(res["cb"]["recess_y"], 0.0025, places=4)
        self.assertAlmostEqual(res["cb"]["seat_normal"][1], 1.0, places=3)
        self.assertEqual(res["cb"]["quad_rate"], 1.0)
        self.assertEqual(res["cb"]["ngons"], 0)
        self.assertLess(res["cb"]["slivers"], 0.005)
        self.assertGreaterEqual(res["cb"]["sync"], 0.99)

        # 4. Mating collar + gasket + bolt ring
        self.assertEqual(res["collar"]["count"], 3)
        self.assertEqual(res["collar"]["bolt_positions"], 6)
        self.assertTrue(res["collar"]["all_pass"])
        self.assertEqual(res["collar"]["max_ngons"], 0)
        self.assertEqual(res["collar"]["min_quad_rate"], 1.0)
        self.assertLess(res["collar"]["max_slivers"], 0.005)
        self.assertGreaterEqual(res["collar"]["min_sync"], 0.99)

        # 5. Machined diamond knurl band
        self.assertTrue(res["knurl"]["pass"])
        self.assertGreater(res["knurl"]["faces"], 400)
        self.assertEqual(res["knurl"]["quad_rate"], 1.0)
        self.assertEqual(res["knurl"]["ngons"], 0)
        self.assertLess(res["knurl"]["slivers"], 0.005)
        self.assertEqual(res["knurl"]["star_poles"], 0)
        self.assertGreaterEqual(res["knurl"]["sync"], 0.99)
        self.assertTrue(res["knurl"]["has_uv"])
        self.assertTrue(res["knurl"]["has_wn"])

    def test_rbx_asset_mixin_detail_craft_end_to_end(self):
        code = f"""
import json, sys
sys.path.insert(0, {BLENDER_DIR!r})
import bpy, rbx

a = rbx.Asset("_selftest_detail_craft_mixin", wipe=True)
a.v4_unit_scale = "meters"
a.material("gunmetal", color=(0.18, 0.20, 0.23), metal=0.88, rough=0.30)
a.material("titanium", color=(0.60, 0.62, 0.65), metal=0.94, rough=0.22)

# Build a raw camera body box and upgrade it via all 5 V4AuthoringMixin detail craft methods
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
body = bpy.context.active_object
body.name = "OpticBody"
body.scale = (0.092, 0.058, 0.068)
bpy.ops.object.transform_apply(scale=True)
a._v4_register_part(body, mat="gunmetal")

gap = a.shadow_gap(body, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), gap_mm=0.8, depth_mm=1.2, bevel_mm=0.2)
seat = a.counterbore_seat(body, (0.030, 0.029, 0.020), (0.0, 1.0, 0.0), bolt_dia_mm=4.5, seat_depth_mm=2.2)
bev = a.bevel_hierarchy(body, primary_mm=2.0, secondary_mm=0.8, micro_mm=0.25, segments=2)

collar = a.mating_collar("LensMount", (0.0, 0.029, 0.0), axis="Y", radius_mm=18.0, flange_width_mm=4.5, collar_height_mm=5.0, gasket_mm=1.2, bolts=6, mat="titanium")
knurl = a.knurl_band("FocusGrip", radius_mm=20.0, length_mm=14.0, pitch_mm=2.0, depth_mm=0.45, mat="gunmetal", pos=(0.0, 0.048, 0.0), rot=(90.0, 0.0, 0.0))

audit = a.audit_topology()
out = {{
    "has_all_5": all(callable(getattr(a, m, None)) for m in {DETAIL_MIXIN_METHODS!r}),
    "part_count": audit["part_count"],
    "passed_parts": audit["passed_parts"],
    "failed_parts": audit["failed_parts"],
    "audit_pass": audit["pass"],
    "total_ngons": audit["summary"]["total_ngons"],
    "worst_sliver_rate": audit["summary"]["worst_sliver_rate"],
    "min_sharp_seam_sync": audit["summary"]["min_sharp_seam_sync"],
    "seat_mode": seat["mode"],
    "gap_faces": gap["groove_faces"],
    "bev_eval_ngons": bev["evaluated_arity"]["ngons"],
    "collar_objs": len(collar["objects"]),
    "knurl_name": knurl.name,
}}
print("JSON_RESULT:" + json.dumps(out))
"""
        res = _run_blender_snippet(code)
        self.assertTrue(res["has_all_5"])
        self.assertTrue(res["audit_pass"], f"Failed parts: {res['failed_parts']}")
        self.assertEqual(res["passed_parts"], res["part_count"])
        self.assertEqual(res["part_count"], 5)  # OpticBody + LensMount + LensMount_Gasket + LensMount_Bolts + FocusGrip
        self.assertEqual(res["total_ngons"], 0)
        self.assertLess(res["worst_sliver_rate"], 0.005)
        self.assertGreaterEqual(res["min_sharp_seam_sync"], 0.99)
        self.assertEqual(res["bev_eval_ngons"], 0)
        self.assertEqual(res["collar_objs"], 3)
        self.assertEqual(res["knurl_name"], "FocusGrip")


if __name__ == "__main__":
    unittest.main()
