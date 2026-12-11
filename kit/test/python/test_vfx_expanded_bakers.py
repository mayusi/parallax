"""Unit tests for kit/vfx/expanded_bakers.py — Families 7, 8 & 9 procedural textures.

Verifies:
  - All 9 canonical textures exist at 1024x1024 RGBA, match specs, and are registered in _textures.json (180 total)
  - Strict max_border_alpha == 0 on all non-tiling textures AND every cell border of 4x4 flipbooks
  - Seamless H+V tiling on shield_hex_grid_flow, heal_ribbon_flow, and frost_crystal_refract
  - Clean OneShot lifecycle (active peak frames + empty frame 15) on shield_hex_ripple_fb, parry_deflect_spark_fb, frost_mist_shard_fb
  - Smooth temporal loop continuity (frame 15 -> frame 0) on heal_petal_drift_fb
  - Feathered zero-rim outer falloff on heal_botanical_decal and frost_ground_rime_decal
  - CLI isolated bake & 100% determinism

Run: python -m pytest kit/test/python/test_vfx_expanded_bakers.py -q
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
import expanded_bakers as EB  # noqa: E402


def _load_rgba(name):
    path = os.path.join(ROOT, "build", "textures", f"{name}.png")
    return np.asarray(Image.open(path).convert("RGBA"))


class ExpandedBakersTest(unittest.TestCase):
    EXPECTED = (
        "shield_hex_grid_flow",
        "shield_hex_ripple_fb",
        "parry_deflect_spark_fb",
        "heal_petal_drift_fb",
        "heal_ribbon_flow",
        "heal_botanical_decal",
        "frost_crystal_refract",
        "frost_ground_rime_decal",
        "frost_mist_shard_fb",
    )

    def test_all_9_textures_exist_1024_rgba_and_registered(self):
        self.assertEqual(len(self.EXPECTED), 9)
        self.assertEqual(tuple(EB.TEXTURES.keys()), self.EXPECTED)
        reg_path = os.path.join(ROOT, "assets", "effects", "_textures.json")
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
        self.assertGreaterEqual(len(reg), 180)
        for name in self.EXPECTED:
            png_path = os.path.join(ROOT, "build", "textures", f"{name}.png")
            spec_path = os.path.join(ROOT, "assets", "textures", f"{name}.json")
            self.assertTrue(os.path.isfile(png_path), f"Missing PNG: {png_path}")
            self.assertTrue(os.path.isfile(spec_path), f"Missing spec: {spec_path}")
            self.assertIn(name, reg, f"Missing _textures.json entry: {name}")
            self.assertEqual(reg[name]["file"], f"build/textures/{name}.png")
            self.assertEqual(reg[name]["grid"], EB.TEXTURES[name]["grid"])
            arr = _load_rgba(name)
            self.assertEqual(arr.shape, (1024, 1024, 4), name)
            self.assertGreater(int(arr[..., 3].max()), 200, f"{name} unexpectedly faint")

    def test_non_tiling_textures_and_flipbook_cells_have_zero_border_alpha(self):
        for name in self.EXPECTED:
            meta = EB.TEXTURES[name]
            if meta["tiling"]:
                continue
            arr = _load_rgba(name)
            self.assertEqual(EB.border_alpha_max(arr), 0, f"{name} has non-zero outer border alpha")
            if meta["grid"] > 1:
                cell = 1024 // meta["grid"]
                for r in range(meta["grid"]):
                    for c in range(meta["grid"]):
                        sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
                        self.assertEqual(EB.border_alpha_max(sub), 0, f"{name} cell ({r},{c}) has border bleed")

    def test_tiling_textures_are_seamlessly_periodic(self):
        for name in ("shield_hex_grid_flow", "heal_ribbon_flow", "frost_crystal_refract"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            self.assertLess(float(np.abs(arr[:, 0, :] - arr[:, -1, :]).mean()), 0.06, f"{name} H seam")
            self.assertLess(float(np.abs(arr[0, :, :] - arr[-1, :, :]).mean()), 0.06, f"{name} V seam")

    def test_oneshot_flipbooks_animate_and_clear_on_final_frame(self):
        for name in ("shield_hex_ripple_fb", "parry_deflect_spark_fb", "frost_mist_shard_fb"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            cells = [arr[(k // 4) * 256 : (k // 4 + 1) * 256, (k % 4) * 256 : (k % 4 + 1) * 256, 3] for k in range(16)]
            covs = [float((c > 0.1).mean()) for c in cells]
            self.assertGreater(max(covs[:8]), 0.04, f"{name} peak coverage too low: {covs}")
            self.assertLess(covs[-1], 0.005, f"{name} final frame must clear cleanly: {covs[-1]}")
            step_change = float(np.mean([np.abs(cells[k + 1] - cells[k]).mean() for k in range(15)]))
            self.assertGreater(step_change, 0.005, f"{name} frames barely animate")

    def test_heal_petal_drift_loops_seamlessly(self):
        arr = _load_rgba("heal_petal_drift_fb").astype(np.float64) / 255.0
        cells = [arr[(k // 4) * 256 : (k // 4 + 1) * 256, (k % 4) * 256 : (k % 4 + 1) * 256, 3] for k in range(16)]
        step_diffs = [float(np.abs(cells[k + 1] - cells[k]).mean()) for k in range(15)]
        wrap_diff = float(np.abs(cells[0] - cells[-1]).mean())
        mean_step = float(np.mean(step_diffs))
        self.assertGreater(mean_step, 0.004, "heal_petal_drift_fb frames barely move")
        self.assertLessEqual(wrap_diff, mean_step * 1.65, f"heal_petal_drift_fb loop seam too large: wrap={wrap_diff:.4f}, mean={mean_step:.4f}")

    def test_ground_decals_feather_cleanly_inside_radius(self):
        yy, xx = np.mgrid[0:1024, 0:1024]
        r = np.sqrt(((xx + 0.5) / 1024.0 - 0.5) ** 2 + ((yy + 0.5) / 1024.0 - 0.5) ** 2)
        for name in ("heal_botanical_decal", "frost_ground_rime_decal"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            self.assertEqual(float(arr[r >= 0.47, 3].max()), 0.0, f"{name} must be transparent outside r >= 0.47")
            self.assertGreater(float(arr[r <= 0.35, 3].max()), 0.85, f"{name} core too faint")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="expanded_bakers_test_")
        try:
            out_dir = os.path.join(d, "tex")
            specs_dir = os.path.join(d, "specs")
            reg_path = os.path.join(d, "_textures.json")
            rc = EB.main(["heal_botanical_decal", "--out", out_dir, "--specs", specs_dir, "--registry", reg_path])
            self.assertEqual(rc, 0)
            baked = np.asarray(Image.open(os.path.join(out_dir, "heal_botanical_decal.png")).convert("RGBA"))
            committed = _load_rgba("heal_botanical_decal")
            self.assertTrue(np.array_equal(baked, committed), "expanded_bakers must be 100% deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
