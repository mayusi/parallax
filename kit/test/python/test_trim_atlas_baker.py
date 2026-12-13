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
            # Rivet/bolt seam & louver vent must have deep crevice/cavity AO
            self.assertLess(res["band_stats"]["rivet_bolt_seam"]["ao_min"], 0.20)
            self.assertLess(res["band_stats"]["louver_vent"]["ao_min"], 0.35)
            self.assertGreater(res["band_stats"]["louver_vent"]["normal_tilt_rms"], 0.20)
            # Hazard stencil must have bold yellow/black albedo contrast & exact integer chevron metadata
            self.assertGreater(res["band_stats"]["hazard_stencil"]["albedo_std"], 0.12)
            self.assertIn(res["band_stats"]["hazard_stencil"]["chevron_count"], (16, 24))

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

    def test_v3_band0_clean_low_yellow_bleed_and_band7_exact_integer_chevrons(self):
        for res_px in (512, 2048):
            res = TAB.build_industrial_trim_atlas(res=res_px, out_dir=None, wear=0.45, grime=0.35, seed=42)
            alb = res["maps"]["albedo"]
            nrm = res["maps"]["normal_gl"]

            # Band 0 (armor_bevel): flat steel interior must have ZERO loud yellow/beige primer smears
            b0_r0, b0_r1 = res["band_stats"]["armor_bevel"]["rows"]
            b0_h = b0_r1 - b0_r0
            pad_y = max(2, int(round(b0_h * 0.10)))
            b0_flat = alb[b0_r0 + pad_y : b0_r1 - pad_y, :, :]
            # Cool battleship steel has B >= R; loud yellow primer would push R - B >> 0.08
            yellow_bleed = b0_flat[..., 0] - b0_flat[..., 2]
            self.assertLess(float(np.mean(yellow_bleed)), 0.02, f"Band 0 flat mean yellow bleed too high at {res_px}")
            self.assertLess(float(np.percentile(yellow_bleed, 99)), 0.05, f"Band 0 flat p99 yellow bleed too high at {res_px}")
            self.assertLess(float(np.std(b0_flat)), 0.05, f"Band 0 flat plate should stay clean/uniform at {res_px}")

            # Band 0 hairline chamfer (bevel_frac=0.035): outer edge rows carry stronger normal tilt than flat center
            b0_nrm = nrm[b0_r0:b0_r1, :, :]
            ny_dev = np.abs(b0_nrm[..., 1] - 0.5)
            edge_tilt = float(np.mean(ny_dev[: max(2, int(b0_h * 0.04))]))
            center_tilt = float(np.mean(ny_dev[int(b0_h * 0.25) : int(b0_h * 0.75)]))
            self.assertGreater(edge_tilt, center_tilt * 3.0, f"Band 0 hairline edge chamfer not localized at {res_px}")

            # Band 7 (hazard_stencil): exact integer repeat count (16 or 24) across full U=0..1 + dark framing borders!
            b7_r0, b7_r1 = res["band_stats"]["hazard_stencil"]["rows"]
            b7_h = b7_r1 - b7_r0
            expected_n = int(res["band_stats"]["hazard_stencil"]["chevron_count"])
            self.assertIn(expected_n, (16, 24))

            # Top & bottom dark framing borders (outer 10%) must be dark charcoal (no yellow spill)
            border_px = max(2, int(b7_h * 0.10))
            top_border = alb[b7_r0 : b7_r0 + border_px]
            bot_border = alb[b7_r1 - border_px : b7_r1]
            self.assertLess(float(np.mean(top_border[..., 0] - top_border[..., 2])), 0.05)
            self.assertLess(float(np.mean(bot_border[..., 0] - bot_border[..., 2])), 0.05)

            # Count exact yellow stripe cycles across multiple interior horizontal scanlines (U=0..1)
            for frac in (0.35, 0.50, 0.65):
                row_idx = b7_r0 + int(round(b7_h * frac))
                row = alb[row_idx]
                is_yellow = (row[:, 0] - row[:, 2]) > 0.35
                # Count circular rising edges across periodic U=0..1
                rises = int(np.sum((~is_yellow[:-1]) & is_yellow[1:])) + int((not is_yellow[-1]) and is_yellow[0])
                self.assertEqual(
                    rises,
                    expected_n,
                    f"Band 7 scanline {frac} at {res_px}px had {rises} chevrons, expected exact integer {expected_n}",
                )

            # Verify exact periodic tiling with period = res_px // expected_n (zero mid-chevron clipping!)
            period_px = res_px // expected_n
            mid_band = alb[b7_r0 + int(b7_h * 0.25) : b7_r1 - int(b7_h * 0.25)]
            yellow_mask = (mid_band[..., 0] - mid_band[..., 2]) > 0.35
            shifted = np.roll(yellow_mask, period_px, axis=1)
            match_rate = float(np.mean(yellow_mask == shifted))
            self.assertGreater(match_rate, 0.99, f"Band 7 chevron periodicity broken at {res_px}px: {match_rate}")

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
