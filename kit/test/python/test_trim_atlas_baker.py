"""Pure-NumPy unit tests for kit/blender/trim_atlas_baker.py (2K 8-Band PBR Trim Sheet Baker)."""

import json
import os
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "core"))

import trim_atlas_baker as TAB  # noqa: E402
import trim_pipeline as TP  # noqa: E402


class TestTrimAtlasBaker(unittest.TestCase):
    def test_512px_8band_synthesis_normal_tilt_orm_and_dx_flip(self):
        with tempfile.TemporaryDirectory() as td:
            res = TAB.build_industrial_trim_atlas(res=512, out_dir=td, wear=0.45, grime=0.35, seed=42)
            self.assertTrue(res["ok"])
            self.assertEqual(res["res"], 512)
            self.assertEqual(res["band_count"], 8)

            maps = res["maps"]
            self.assertEqual(maps["albedo"].shape, (512, 512, 3))
            self.assertEqual(maps["normal_gl"].shape, (512, 512, 3))
            self.assertEqual(maps["normal_dx"].shape, (512, 512, 3))
            self.assertEqual(maps["roughness"].shape, (512, 512))
            self.assertEqual(maps["metalness"].shape, (512, 512))
            self.assertEqual(maps["ao"].shape, (512, 512))
            self.assertEqual(maps["orm"].shape, (512, 512, 3))
            self.assertEqual(maps["metallic_smoothness"].shape, (512, 512, 4))

            # Verify every single one of the 8 bands has real tangent-space normal tilt!
            expected_bands = (
                "armor_bevel",
                "rivet_bolt_seam",
                "louver_vent",
                "treadplate_deck",
                "rubber_gasket",
                "weld_flange",
                "brushed_rail",
                "hazard_stencil",
            )
            for bname in expected_bands:
                self.assertIn(bname, res["band_stats"])
                st = res["band_stats"][bname]
                self.assertGreater(st["normal_tilt_rms"], 0.03, f"Band {bname} normal is too flat: {st}")

            # Verify physical material differentiation across bands:
            # Rubber gasket must be dielectric & matte; brushed rail must be metallic & sleek
            self.assertLess(res["band_stats"]["rubber_gasket"]["metalness_mean"], 0.05)
            self.assertGreater(res["band_stats"]["rubber_gasket"]["roughness_mean"], 0.60)
            self.assertGreater(res["band_stats"]["brushed_rail"]["metalness_mean"], 0.85)
            self.assertLess(res["band_stats"]["brushed_rail"]["roughness_mean"], 0.35)
            # Louver vent must have real deep cavity AO
            self.assertLess(res["band_stats"]["louver_vent"]["ao_min"], 0.45)
            # Hazard stencil must have bold yellow/black albedo contrast
            self.assertGreater(res["band_stats"]["hazard_stencil"]["albedo_std"], 0.12)

            # Verify bit-exact DirectX -Y normal flip (G_+Y + G_-Y == 255 in uint8)
            gl_u8 = np.clip(np.rint(maps["normal_gl"] * 255.0), 0, 255).astype(np.int32)
            dx_u8 = np.clip(np.rint(maps["normal_dx"] * 255.0), 0, 255).astype(np.int32)
            self.assertTrue(np.array_equal(gl_u8[..., 0], dx_u8[..., 0]))
            self.assertTrue(np.array_equal(gl_u8[..., 2], dx_u8[..., 2]))
            self.assertTrue(np.array_equal(gl_u8[..., 1] + dx_u8[..., 1], np.full((512, 512), 255, dtype=np.int32)))

            # Verify ORM packing (R=AO, G=Roughness, B=Metalness)
            self.assertLess(float(np.max(np.abs(maps["orm"][..., 0] - maps["ao"]))), 0.01)
            self.assertLess(float(np.max(np.abs(maps["orm"][..., 1] - maps["roughness"]))), 0.01)
            self.assertLess(float(np.max(np.abs(maps["orm"][..., 2] - maps["metalness"]))), 0.01)

            # Verify Unity MetallicSmoothness packing (R=Metal, G=AO, B=1.0, A=1-Rough)
            ms = maps["metallic_smoothness"]
            self.assertLess(float(np.max(np.abs(ms[..., 0] - maps["metalness"]))), 0.01)
            self.assertLess(float(np.max(np.abs(ms[..., 1] - maps["ao"]))), 0.01)
            self.assertLess(float(np.max(np.abs(ms[..., 3] - (1.0 - maps["roughness"])))), 0.01)

            # Verify all expected PNG + JSON outputs exist on disk
            for key in (
                "albedo",
                "normal_gl",
                "normal_dx",
                "roughness",
                "metalness",
                "ao",
                "orm",
                "metallic_smoothness",
                "spec_json",
            ):
                self.assertIn(key, res["files"])
                self.assertTrue(os.path.isfile(res["files"][key]), f"Missing file {key}")

            # Verify JSON spec loads back identically via TrimSheetSpec.from_json
            loaded_spec = TP.TrimSheetSpec.from_json(res["files"]["spec_json"])
            self.assertEqual(len(loaded_spec.bands), 8)
            self.assertTrue(loaded_spec.validate()["ok"])
            with open(res["files"]["spec_json"], "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            self.assertEqual(raw["tex_res"], 512)

    def test_2k_cpu_speed_and_integrity(self):
        with tempfile.TemporaryDirectory() as td:
            res = TAB.build_industrial_trim_atlas(res=2048, out_dir=td, wear=0.45, grime=0.35, seed=42)
            self.assertTrue(res["ok"])
            self.assertEqual(res["res"], 2048)
            self.assertEqual(res["maps"]["albedo"].shape, (2048, 2048, 3))
            # Tier 0-1 CPU speed budget: < 2.5s at 2048x2048!
            self.assertLess(res["elapsed_s"], 2.5, f"2K trim atlas bake took {res['elapsed_s']:.3f}s (>= 2.5s)")
            for bname, st in res["band_stats"].items():
                self.assertGreater(st["normal_tilt_rms"], 0.03, bname)


if __name__ == "__main__":
    unittest.main()
