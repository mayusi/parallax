"""Unit tests for kit/vfx/impact_choreo.py AAA impact choreography planner."""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(HERE, "..", "..", "vfx"))
import impact_choreo as IC  # noqa: E402
import parity_gate as PG  # noqa: E402
from kit.core.vfx import ir as core_ir  # noqa: E402
from kit.engines.godot.vfx import compiler as godot_compiler  # noqa: E402


class TestImpactChoreo(unittest.TestCase):
    def test_project_hit_to_screen_center_and_behind_camera(self):
        u, v, vis = IC.project_hit_to_screen((0.0, 2.0, -10.0), (0.0, 2.0, 0.0), (0.0, 2.0, -5.0))
        self.assertTrue(vis)
        self.assertAlmostEqual(u, 0.5, places=3)
        self.assertAlmostEqual(v, 0.5, places=3)

        _, _, behind = IC.project_hit_to_screen((0.0, 2.0, 10.0), (0.0, 2.0, 0.0), (0.0, 2.0, -5.0))
        self.assertFalse(behind)

    def test_plan_and_v3_layers_pass_validation_and_parity_gate(self):
        for style in IC.STYLES:
            plan = IC.plan_impact(hit_point=(1.5, 3.0, -2.0), normal=(0.0, 1.0, 0.0), intensity=1.4, style=style)
            self.assertEqual(IC.validate_choreography(plan), [])
            self.assertLessEqual(plan["flash"]["frames"], 2)
            self.assertEqual(plan["distortion"]["material"], "Glass")
            layers = IC.to_v3_layers(plan, at=0.5)
            self.assertEqual(PG.validate_preset({"version": 3, "duration": 2.0, "layers": layers}), [])

    def test_rejects_excessive_flash_or_non_glass_distortion(self):
        bad = IC.plan_impact()
        bad["flash"]["frames"] = 5
        bad["distortion"]["material"] = "Neon"
        probs = IC.validate_choreography(bad)
        self.assertTrue(any("flash.frames" in p for p in probs), probs)
        self.assertTrue(any("Glass" in p for p in probs), probs)

    def test_impact_layers_compile_to_neutral_ir_and_godot_refraction_scene(self):
        plan = IC.plan_impact(hit_point=(0.0, 2.0, 0.0), intensity=1.5, style="heavy_crush")
        preset = {"version": 3, "duration": 1.0, "layers": IC.to_v3_layers(plan, at=0.05)}
        shells_path = os.path.join(ROOT, "assets", "effects", "_shells.json")
        ir_doc = core_ir.compile_preset_to_ir(preset, name="heavy_crush_impact", shells=shells_path)
        self.assertEqual(core_ir.validate_ir(ir_doc), [])
        mesh_layers = [l for l in ir_doc["layers"] if l["node_type"] == "mesh_shell"]
        self.assertEqual(len(mesh_layers), 1)
        self.assertEqual(mesh_layers[0]["appearance"]["shading_model"], "refraction")

        compiled = godot_compiler.compile_ir_to_godot(ir_doc)
        self.assertEqual(godot_compiler.validate_godot_tscn(compiled["tscn"]), [])
        for mtext in compiled["materials"].values():
            self.assertEqual(godot_compiler.validate_godot_tres(mtext), [])
            self.assertIn("hint_screen_texture", mtext)

    def test_cli_plan_writes_output_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_file = os.path.join(tmp, "impact.json")
            rc = IC.main(["plan", "--style", "blade_cleave", "--intensity", "1.3", "--out", out_file])
            self.assertEqual(rc, 0)
            with open(out_file, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual(doc["plan"]["style"], "blade_cleave")
            self.assertGreaterEqual(len(doc["layers"]), 3)


if __name__ == "__main__":
    unittest.main()
