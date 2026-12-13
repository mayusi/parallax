"""Unit + Blender 5.2 integration tests for `rbx_v4_api.py` (`V4AuthoringMixin`) and `hero_recon_optic.py`.

Verifies:
  - Pure-Python API contract: `V4AuthoringMixin` exposes all 14 v4 authoring methods,
    and `rbx.Asset` inherits `V4AuthoringMixin` while preserving legacy mixins & AST hooks.
  - Blender 5.2 integration: exercises v4 methods directly on `rbx.Asset` (`patch_loft`,
    `panel_on_shell`, `tapered_ribbon`, `holding_loops`, `boolean_clean`, `retopo_holes`,
    `auto_seams`, `trim_snap`, `make_lods`, `make_collision`, `atlas_consolidate`,
    `audit_topology`, `kitbash`, plus `check_pbr_parity` presence).
  - Full Hero #1 (`kit/examples/hero_recon_optic.py`) end-to-end verification in Blender 5.2:
    100% `topo_audit` PASS across all parts, 0 n-gons, < 0.5% slivers, 100% sharp/seam sync,
    8 instanced socket fasteners deduplicated via `atlas_consolidate`, LOD0->LOD3 chain,
    and convex collision hull coverage.
"""

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BLENDER_DIR = os.path.join(ROOT, "kit", "blender")
EXAMPLES_DIR = os.path.join(ROOT, "kit", "examples")
sys.path.insert(0, BLENDER_DIR)
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import cad_check  # noqa: E402
import rbx_v4_api  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"

EXPECTED_V4_METHODS = (
    "patch_loft",
    "panel_on_shell",
    "tapered_ribbon",
    "holding_loops",
    "boolean_clean",
    "retopo_holes",
    "auto_seams",
    "trim_snap",
    "make_lods",
    "make_collision",
    "atlas_consolidate",
    "audit_topology",
    "check_pbr_parity",
    "kitbash",
)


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


class TestV4AuthoringApiPure(unittest.TestCase):
    def test_v4_mixin_exposes_all_14_methods(self):
        self.assertTrue(hasattr(rbx_v4_api, "V4AuthoringMixin"))
        self.assertTrue(hasattr(rbx_v4_api, "__all__"))
        for method_name in EXPECTED_V4_METHODS:
            self.assertTrue(
                callable(getattr(rbx_v4_api.V4AuthoringMixin, method_name, None)),
                f"Missing V4AuthoringMixin.{method_name}",
            )
            self.assertTrue(
                callable(getattr(rbx_v4_api, method_name, None)),
                f"Missing module-level rbx_v4_api.{method_name}",
            )

    def test_rbx_py_wires_v4_mixin_into_asset(self):
        with open(os.path.join(BLENDER_DIR, "rbx.py"), encoding="utf-8") as fh:
            src = fh.read()
        tree = ast.parse(src)
        asset_cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Asset")
        bases = [ast.unparse(b) for b in asset_cls.bases]
        self.assertIn("rbx_v4_api.V4AuthoringMixin", bases)
        self.assertIn("rbx_cad_bridge.CadBridgeMixin", bases)
        self.assertIn("rbx_bake.BakeMixin", bases)
        self.assertIn("rbx_export.ExportMixin", bases)
        self.assertIn("from rbx_v4_api import V4AuthoringMixin", src)


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestV4AuthoringApiBlender(unittest.TestCase):
    def test_v4_methods_work_directly_on_rbx_asset(self):
        code = f"""
import json, math, sys
sys.path.insert(0, {BLENDER_DIR!r})
import bpy, rbx, trim_pipeline as TP

a = rbx.Asset("_selftest_v4_api", wipe=True)
a.v4_unit_scale = "meters"
a.material("steel", color=(0.55, 0.57, 0.60), metal=0.9, rough=0.3)

# 1. patch_loft
secs = [
    [(0.04 * math.cos(t), -0.05, 0.04 * math.sin(t)) for t in [i * 2 * math.pi / 12 for i in range(12)]],
    [(0.05 * math.cos(t),  0.00, 0.05 * math.sin(t)) for t in [i * 2 * math.pi / 12 for i in range(12)]],
    [(0.04 * math.cos(t),  0.05, 0.04 * math.sin(t)) for t in [i * 2 * math.pi / 12 for i in range(12)]],
]
hull = a.patch_loft("TestHull", secs, closed_u=True, mat="steel")

# 2. panel_on_shell
panel = a.panel_on_shell("TestPanel", hull, ((0.10, 0.15), (0.40, 0.85)), mat="steel", thickness_mm=3.0, bevel_mm=0.6, gap_mm=1.0, grid_res=4)

# 3. tapered_ribbon
ribbon = a.tapered_ribbon("TestRibbon", [(0.06, -0.04, 0.0), (0.07, 0.0, 0.01), (0.06, 0.04, 0.0)], widths=[0.008, 0.012, 0.008], mat="steel")

# 4. kitbash (v4 parametric dispatch via rbx.Asset.kitbash)
bolt1 = a.kitbash("fastener", "TestBolt1", kind="socket", diameter_mm=6.0, mat="steel", pos=(0.10, 0.0, 0.0))
bolt2 = a.kitbash("fastener", "TestBolt2", kind="socket", diameter_mm=6.0, mat="steel", pos=(0.14, 0.0, 0.0))

# 5. holding_loops on a simple box
bpy.ops.mesh.primitive_cube_add(size=0.06, location=(-0.12, 0.0, 0.0))
box_obj = bpy.context.active_object
box_obj.name = "TestHoldBox"
a._v4_register_part(box_obj, mat="steel")
hl_res = a.holding_loops(box_obj, angle_deg=35.0, offset_mm=2.0)

# 6. boolean_clean + retopo_holes on a separate plate
bpy.ops.mesh.primitive_cube_add(size=0.08, location=(-0.12, 0.12, 0.0))
plate = bpy.context.active_object
plate.name = "TestPlate"
plate.scale = (1.0, 1.0, 0.25)
bpy.ops.object.transform_apply(scale=True)
a._v4_register_part(plate, mat="steel")

bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.014, depth=0.08, location=(-0.12, 0.12, 0.0))
cutter = bpy.context.active_object
cutter.name = "TestCutter"
bool_res = a.boolean_clean(plate, cutter, operation="DIFFERENCE", remove_cutter=True)
hole_res = a.retopo_holes(plate)

# 7. auto_seams
seam_res = a.auto_seams(hull, unwrap=True)

# 8. trim_snap
band = TP.TrimBand(name="bevel_band", v0=0.25, v1=0.50, material_role="bevel")
trim_res = a.trim_snap(ribbon, list(range(len(ribbon.data.polygons))), band)

# 9. make_lods & make_collision
lod_res = a.make_lods(panel, link_to_scene=False)
col_res = a.make_collision(panel, profile="roblox")

# 10. atlas_consolidate & audit_topology
atlas_res = a.atlas_consolidate(objs=[bolt1, bolt2, panel, ribbon])
audit_single = a.audit_topology(bolt1)
audit_all = a.audit_topology()

out = {{
    "has_all_methods": all(callable(getattr(a, m, None)) for m in {EXPECTED_V4_METHODS!r}),
    "registered_count": len(a.parts),
    "holding_after_faces": hl_res["after_faces"],
    "bool_ngons": bool_res.get("after", {{}}).get("ngons", 0),
    "hole_ok": isinstance(hole_res, dict),
    "seam_ok": isinstance(seam_res, dict),
    "trim_faces": trim_res.get("faces_snapped", trim_res.get("face_count", len(ribbon.data.polygons))),
    "lod_levels": len(lod_res.get("levels", [])),
    "col_hulls": col_res.get("hull_count", len(col_res.get("collider_objects", []))),
    "atlas_dedup": atlas_res.get("deduplicated_objects", 0),
    "audit_bolt_pass": bool(audit_single["pass"]),
    "audit_all_count": audit_all["part_count"],
}}
print("JSON_RESULT:" + json.dumps(out))
"""
        res = _run_blender_snippet(code)
        self.assertTrue(res["has_all_methods"])
        self.assertGreaterEqual(res["registered_count"], 7)
        self.assertGreater(res["holding_after_faces"], 6)
        self.assertEqual(res["bool_ngons"], 0)
        self.assertTrue(res["hole_ok"])
        self.assertTrue(res["seam_ok"])
        self.assertGreaterEqual(res["lod_levels"], 3)
        self.assertGreaterEqual(res["col_hulls"], 1)
        self.assertGreaterEqual(res["atlas_dedup"], 1)
        self.assertTrue(res["audit_bolt_pass"])
        self.assertGreaterEqual(res["audit_all_count"], 7)

    def test_hero_recon_optic_end_to_end_pipeline(self):
        code = f"""
import json, sys
sys.path.insert(0, {BLENDER_DIR!r})
sys.path.insert(0, {EXAMPLES_DIR!r})
import hero_recon_optic as HRO

res = HRO.build_hero_recon_optic(run_pipeline=True, render_sheet_path=None)
printable = {{
    "part_count": res["part_count"],
    "bolt_count": res["bolt_count"],
    "audit_pass": res["audit"]["pass"],
    "passed_parts": res["audit"]["passed_parts"],
    "failed_parts": res["audit"]["failed_parts"],
    "summary": res["audit"]["summary"],
    "atlas_before": res["atlas"]["before_objects"],
    "atlas_after_groups": res["atlas"]["after_groups"],
    "atlas_dedup": res["atlas"]["deduplicated_objects"],
    "atlas_uv_savings_pct": res["atlas"]["instanced_uv_savings_pct"],
    "atlas_shared_groups": res["atlas"]["shared_instance_groups"],
    "lods": res["lods"],
    "collision": res["collision"],
}}
print("JSON_RESULT:" + json.dumps(printable))
"""
        res = _run_blender_snippet(code, timeout=180)
        self.assertTrue(res["audit_pass"], f"Failed parts: {res['failed_parts']}")
        self.assertEqual(res["passed_parts"], res["part_count"])
        self.assertEqual(res["summary"]["total_ngons"], 0)
        self.assertLess(res["summary"]["worst_sliver_rate"], 0.005)
        self.assertGreaterEqual(res["summary"]["min_sharp_seam_sync"], 0.99)
        # 8 identical socket bolts must collapse into 1 shared UV group
        self.assertEqual(res["bolt_count"], 8)
        bolt_groups = [g for g in res["atlas_shared_groups"] if len(g) == 8 and all(n.startswith("Bolt_") for n in g)]
        self.assertEqual(len(bolt_groups), 1, f"Expected 1 shared group of 8 bolts, got {res['atlas_shared_groups']}")
        self.assertGreater(res["atlas_uv_savings_pct"], 15.0)
        self.assertLess(res["atlas_after_groups"], res["atlas_before"])
        # LOD chain monotonicity
        self.assertGreaterEqual(res["lods"]["lod_count"], 3)
        tris = [t["tris"] for t in res["lods"]["tiers"]]
        self.assertGreater(tris[0], tris[-1])
        # Collision coverage
        self.assertGreaterEqual(res["collision"]["hull_count"], 1)
        self.assertGreaterEqual(res["collision"]["coverage"], 0.90)


if __name__ == "__main__":
    unittest.main()
