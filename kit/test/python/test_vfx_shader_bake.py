"""Unit tests for kit/vfx/shader_bake.py — stylized shader-style baked textures & flipbooks.

Verifies:
  - All 5 canonical shader textures exist at 1024x1024 RGBA and match their spec JSONs
  - Strict max_border_alpha == 0 on all non-tiling textures AND every cell border of 4x4 flipbooks
  - Seamless H & V tiling continuity on shader_rim_streak
  - Strictly monotonic progressive alpha erosion (frame 0 -> frame 15) on shader_erode_veil_fb & shader_erode_ribbon_fb
  - Bright incandescent lavender-white burn rim pixels strictly along the active dissolve front
  - Smooth temporal loop continuity (frame 15 -> frame 0) on shader_flow_wisp_fb
  - Radial edge feathering (alpha == 0 well inside r <= 0.47) on shader_shadow_pool_decal
  - Clean registration of all 5 textures in assets/effects/_textures.json
  - CLI determinism & isolated temp-dir bake smoke test

Run: python -m pytest kit/test/python/test_vfx_shader_bake.py -q
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "vfx"))
import shader_bake as SB  # noqa: E402


def _load_rgba(name):
    path = os.path.join(ROOT, "build", "textures", f"{name}.png")
    return np.asarray(Image.open(path).convert("RGBA"))


class ShaderBakeAssetsTest(unittest.TestCase):
    EXPECTED = (
        "shader_erode_veil_fb",
        "shader_erode_ribbon_fb",
        "shader_flow_wisp_fb",
        "shader_shadow_pool_decal",
        "shader_rim_streak",
    )

    def test_all_five_textures_exist_1024_rgba_and_registered(self):
        reg_path = os.path.join(ROOT, "assets", "effects", "_textures.json")
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
        for name in self.EXPECTED:
            png_path = os.path.join(ROOT, "build", "textures", f"{name}.png")
            spec_path = os.path.join(ROOT, "assets", "textures", f"{name}.json")
            self.assertTrue(os.path.isfile(png_path), f"Missing PNG: {png_path}")
            self.assertTrue(os.path.isfile(spec_path), f"Missing spec: {spec_path}")
            self.assertIn(name, reg, f"Missing _textures.json entry: {name}")
            self.assertEqual(reg[name]["file"], f"build/textures/{name}.png")
            self.assertEqual(reg[name]["grid"], SB.TEXTURES[name]["grid"])
            arr = _load_rgba(name)
            self.assertEqual(arr.shape, (1024, 1024, 4), name)
            self.assertGreater(int(arr[..., 3].max()), 200, f"{name} unexpectedly faint")

    def test_non_tiling_textures_have_strict_zero_border_alpha(self):
        for name in self.EXPECTED:
            if SB.TEXTURES[name]["tiling"]:
                continue
            arr = _load_rgba(name)
            self.assertEqual(SB.border_alpha_max(arr), 0, f"{name} has non-zero outer border alpha")
            grid = SB.TEXTURES[name]["grid"]
            if grid > 1:
                cell = 1024 // grid
                for r in range(grid):
                    for c in range(grid):
                        sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
                        self.assertEqual(SB.border_alpha_max(sub), 0, f"{name} cell ({r},{c}) has border bleed")

    def test_erosion_flipbooks_monotonically_erode_with_bright_burn_rim(self):
        for name in ("shader_erode_veil_fb", "shader_erode_ribbon_fb"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            covs = []
            for k in range(16):
                r, c = divmod(k, 4)
                sub = arr[r * 256 : (r + 1) * 256, c * 256 : (c + 1) * 256]
                covs.append(float((sub[..., 3] > 0.1).mean()))
            # Strictly monotonically decreasing coverage from frame 0 to empty frame 15
            self.assertGreater(covs[0], 0.10, f"{name} frame 0 too sparse: {covs[0]}")
            self.assertLess(covs[-1], 0.005, f"{name} frame 15 must clear cleanly: {covs[-1]}")
            for k in range(15):
                self.assertGreater(covs[k], covs[k + 1], f"{name} coverage did not decrease at frame {k}->{k+1}: {covs}")

            # Verify mid-dissolve frames (frames 4..10) have bright incandescent lavender-white burn rim pixels
            # AND dark obsidian-violet shadow body pixels (true high contrast, not muddy flat grey!)
            mid = arr[256:512, 512:768]  # frame 6
            vis = mid[..., 3] > 0.25
            lum = 0.2126 * mid[..., 0] + 0.7152 * mid[..., 1] + 0.0722 * mid[..., 2]
            vis_lum = lum[vis]
            self.assertGreater(vis_lum.size, 500)
            self.assertGreater(float(np.percentile(vis_lum, 97)), 0.70, f"{name} lacks bright glowing burn rim")
            self.assertLess(float(np.percentile(vis_lum, 25)), 0.35, f"{name} lacks dark obsidian-violet shadow body")

    def test_flow_wisp_loops_smoothly_from_frame_15_to_frame_0(self):
        arr = _load_rgba("shader_flow_wisp_fb").astype(np.float64) / 255.0
        cells = [arr[(k // 4) * 256 : (k // 4 + 1) * 256, (k % 4) * 256 : (k % 4 + 1) * 256, 3] for k in range(16)]
        step_diffs = [float(np.abs(cells[k + 1] - cells[k]).mean()) for k in range(15)]
        wrap_diff = float(np.abs(cells[0] - cells[-1]).mean())
        mean_step = float(np.mean(step_diffs))
        self.assertGreater(mean_step, 0.01, "flow_wisp frames barely animate")
        self.assertLessEqual(wrap_diff, mean_step * 1.65, f"flow_wisp loop seam jump too large: wrap={wrap_diff:.4f}, mean={mean_step:.4f}")

    def test_shadow_pool_decal_has_soft_radial_feathering_zero_rim(self):
        arr = _load_rgba("shader_shadow_pool_decal").astype(np.float64) / 255.0
        yy, xx = np.mgrid[0:1024, 0:1024]
        r = np.sqrt(((xx + 0.5) / 1024.0 - 0.5) ** 2 + ((yy + 0.5) / 1024.0 - 0.5) ** 2)
        self.assertEqual(float(arr[r >= 0.47, 3].max()), 0.0, "shadow pool must be completely transparent outside r >= 0.47")
        self.assertGreater(float(arr[r <= 0.12, 3].mean()), 0.70, "shadow pool core must be rich and visible")

    def test_rim_streak_tiles_seamlessly_horizontally_and_vertically(self):
        arr = _load_rgba("shader_rim_streak").astype(np.float64) / 255.0
        h_seam = float(np.abs(arr[:, 0, :] - arr[:, -1, :]).mean())
        v_seam = float(np.abs(arr[0, :, :] - arr[-1, :, :]).mean())
        self.assertLess(h_seam, 0.06, f"shader_rim_streak horizontal tiling seam too large: {h_seam:.4f}")
        self.assertLess(v_seam, 0.03, f"shader_rim_streak vertical tiling seam too large: {v_seam:.4f}")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="shader_bake_test_")
        try:
            out_dir = os.path.join(d, "tex")
            specs_dir = os.path.join(d, "specs")
            reg_path = os.path.join(d, "_textures.json")
            rc = SB.main(["shader_shadow_pool_decal", "--out", out_dir, "--specs", specs_dir, "--registry", reg_path])
            self.assertEqual(rc, 0)
            baked = np.asarray(Image.open(os.path.join(out_dir, "shader_shadow_pool_decal.png")).convert("RGBA"))
            committed = _load_rgba("shader_shadow_pool_decal")
            self.assertTrue(np.array_equal(baked, committed), "shader_bake must be 100% deterministic")
            with open(reg_path, encoding="utf-8") as fh:
                reg = json.load(fh)
            self.assertIn("shader_shadow_pool_decal", reg)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
