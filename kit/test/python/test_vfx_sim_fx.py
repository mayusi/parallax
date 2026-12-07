"""Unit tests for kit/vfx/sim_fx.py dual-engine volumetric smoke/fire, water spray, and 3D liquid splash."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "vfx"))
import liquid as LQ  # noqa: E402
import sim_fx as SF  # noqa: E402
import water as WT  # noqa: E402


class TestSimFx(unittest.TestCase):
    def test_smoke_and_fire_bake_normal_and_five_way_lit_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ("smoke", "fire"):
                res = SF.bake_smoke_fire(mode, f"test_{mode}", tmp, frames=8, cell=32, grid_res=16)
                c_path = res["outputs"]["color_sheet"]
                n_path = res["outputs"]["normal_sheet"]
                meta_path = res["outputs"]["meta"]
                lit_map = res["outputs"]["lit_variants"]

                self.assertTrue(os.path.isfile(c_path))
                self.assertTrue(os.path.isfile(n_path))
                self.assertTrue(os.path.isfile(meta_path))
                self.assertEqual(set(lit_map.keys()), set(SF.LIT_SIDES))

                c_img = np.asarray(Image.open(c_path))
                n_img = np.asarray(Image.open(n_path))
                self.assertEqual(c_img.shape, n_img.shape)
                self.assertGreater(res["metrics"]["mean_alpha"], 0.01)
                self.assertGreater(res["metrics"]["directional_variance"], 0.5)
                self.assertGreater(res["metrics"]["lit_variant_spread"], 0.5)
                self.assertEqual(res["metrics"]["backend"], "cpu")

                for side, path in lit_map.items():
                    self.assertTrue(os.path.isfile(path), side)
                    s_img = np.asarray(Image.open(path))
                    self.assertEqual(s_img.shape, c_img.shape)

                with open(meta_path, encoding="utf-8") as fh:
                    meta = json.load(fh)
                self.assertEqual(set(meta["roblox_lit_manifest"].keys()), set(SF.LIT_SIDES))
                self.assertEqual(meta["normal_sheet"], n_path)

    def test_smoke_gpu_flag_falls_back_cleanly_when_cuda_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(SF, "_try_gpu_smoke_fire", return_value=None):
                res = SF.bake_smoke_fire("smoke", "gpu_fallback_smoke", tmp, frames=6, cell=24, grid_res=16, use_gpu=True)
                self.assertEqual(res["metrics"]["backend"], "cpu_fallback")
                self.assertEqual(set(res["outputs"]["lit_variants"].keys()), set(SF.LIT_SIDES))

    def test_smoke_gpu_flag_uses_gpu_bridge_when_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            cell = 24
            frames = 4
            fake_frame = np.full((cell, cell, 4), 180, dtype=np.uint8)
            fake_lit = {side: [fake_frame.copy() for _ in range(frames)] for side in SF.LIT_SIDES}
            # Differentiate left/right to verify spread calculation works on GPU path
            fake_lit["left"] = [np.full((cell, cell, 4), 210, dtype=np.uint8) for _ in range(frames)]
            fake_lit["right"] = [np.full((cell, cell, 4), 130, dtype=np.uint8) for _ in range(frames)]
            fake_nrm = [np.full((cell, cell, 4), 128, dtype=np.uint8) for _ in range(frames)]
            with mock.patch.object(SF, "_try_gpu_smoke_fire", return_value=(fake_lit, fake_nrm)):
                res = SF.bake_smoke_fire("fire", "gpu_fire", tmp, frames=frames, cell=cell, grid_res=16, use_gpu=True)
                self.assertEqual(res["metrics"]["backend"], "gpu_cuda")
                self.assertGreater(res["metrics"]["lit_variant_spread"], 10.0)

    def test_water_spray_generates_smooth_fresnel_frames_and_four_yaw_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = SF.bake_water_spray("crest_wave", tmp, frames=8, cell=32)
            self.assertTrue(os.path.isfile(res["outputs"]["seq"]))
            self.assertTrue(os.path.isfile(res["outputs"]["spray_sheet"]))
            self.assertTrue(os.path.isfile(res["outputs"]["meta"]))
            self.assertGreater(res["metrics"]["breakaway_droplets"], 0)
            self.assertGreater(res["metrics"]["max_foam"], 0.0)
            self.assertEqual(res["metrics"]["renderer"], "cpu_fresnel")

            views = res["outputs"]["views"]
            self.assertEqual(set(views.keys()), {"0", "90", "180", "270"})
            for deg, path in views.items():
                self.assertTrue(os.path.isfile(path), deg)

            img = np.asarray(Image.open(res["outputs"]["spray_sheet"]))
            # Verify smooth radial/Fresnel alpha gradient (not binary flat dots)
            alpha = img[..., 3]
            soft_pixels = int(((alpha > 10) & (alpha < 245)).sum())
            self.assertGreater(soft_pixels, 20)

    def test_liquid_splash_3d_has_z_depth_fresnel_shading_and_multi_angle_impostors(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = SF.bake_liquid_splash_3d("crown_splash", tmp, frames=8, cell=40)
            self.assertTrue(os.path.isfile(res["outputs"]["seq"]))
            self.assertTrue(os.path.isfile(res["outputs"]["flipbook"]))
            self.assertTrue(os.path.isfile(res["outputs"]["meta"]))
            self.assertGreater(res["metrics"]["z_depth_span"], 0.5)
            self.assertEqual(res["metrics"]["view_count"], 4)
            self.assertGreater(res["metrics"]["yaw_view_delta"], 0.1)

            views = res["outputs"]["views"]
            self.assertEqual(set(views.keys()), {"0", "90", "180", "270"})
            for path in views.values():
                self.assertTrue(os.path.isfile(path))

            with open(res["outputs"]["seq"], encoding="utf-8") as fh:
                seq = json.load(fh)
            self.assertEqual(len(seq["frames"]), 8)
            self.assertEqual(len(seq["frames"][0]), res["metrics"]["vertices_per_frame"] * 3)

            with open(res["outputs"]["meta"], encoding="utf-8") as fh:
                meta = json.load(fh)
            self.assertEqual(meta["shading"], "fresnel_specular")
            self.assertEqual(set(meta["roblox_views_manifest"].keys()), {"0", "90", "180", "270"})

    def test_liquid_blender_cycles_hook_fallback_and_mocked_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(SF, "_try_blender_cycles_liquid", return_value=None):
                res = SF.bake_liquid_splash_3d("cycles_fb", tmp, frames=4, cell=24, use_blender=True)
                self.assertEqual(res["metrics"]["renderer"], "cpu_fresnel_fallback")

            def fake_cycles(seq_p, out_d, nm, cell, views, blender_exe=None):
                out = {}
                arr = np.full((cell * 2, cell * 2, 4), 200, dtype=np.uint8)
                for y in views:
                    p = os.path.join(out_d, f"{nm}_view_{y}.png").replace("\\", "/")
                    Image.fromarray(arr).save(p)
                    out[str(y)] = p
                return out

            with mock.patch.object(SF, "_try_blender_cycles_liquid", side_effect=fake_cycles):
                res2 = SF.bake_water_spray("cycles_ok", tmp, frames=4, cell=24, use_blender=True)
                self.assertEqual(res2["metrics"]["renderer"], "blender_cycles")
                self.assertTrue(os.path.isfile(res2["outputs"]["spray_sheet"]))

    def test_water_and_liquid_v3_3d_delegation_hooks(self):
        with tempfile.TemporaryDirectory() as tmp:
            w_dir = os.path.join(tmp, "water")
            w_res = WT.bake_v3_spray("wave_crest", out_dir=w_dir, frames=6, cell=24)
            self.assertGreater(w_res["metrics"]["breakaway_droplets"], 0)
            self.assertEqual(set(w_res["outputs"]["views"].keys()), {"0", "90", "180", "270"})
            self.assertEqual(WT.main(["wave_cli", "--v3", "--out-dir", w_dir, "--frames", "6", "--cell", "24"]), 0)
            self.assertTrue(os.path.isfile(os.path.join(w_dir, "wave_cli_spray.png")))

            l_dir = os.path.join(tmp, "liquid")
            l_res = LQ.bake_v3_crown_3d("splash_crown", out_dir=l_dir, frames=6, cell=24)
            self.assertGreater(l_res["metrics"]["z_depth_span"], 0.5)
            self.assertEqual(set(l_res["outputs"]["views"].keys()), {"0", "90", "180", "270"})
            self.assertEqual(LQ.main(["crown_cli", "--v3", "--out-dir", l_dir, "--frames", "6", "--cell", "24"]), 0)
            self.assertTrue(os.path.isfile(os.path.join(l_dir, "crown_cli.seq.json")))


if __name__ == "__main__":
    unittest.main()
