"""Unit tests for kit/vfx/pbr_maps.py — Procedural Sobel Normal & Micro-Roughness PBR Maps.

Verifies:
  - All 6 hero PBR textures have `build/textures/<key>_n.png` and `<key>_r.png` at 1024x1024 RGB
  - `assets/effects/_textures.json` records `"normal_file": "<key>_n.png"` and `"roughness_file": "<key>_r.png"`
  - Normal maps are valid tangent-space OpenGL normal maps (+Z dominant blue channel > 128, real XY relief)
  - Tiling normal & roughness maps wrap seamlessly across H+V borders
  - Roughness maps have real material contrast (glossy metallic highlights vs matte grooves/rock)
  - CLI isolated bake & 100% determinism

Run: python -m pytest kit/test/python/test_vfx_pbr_maps.py -q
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
import pbr_maps as PM  # noqa: E402


class PbrMapsTest(unittest.TestCase):
    EXPECTED = (
        "leviathan_scales_gold",
        "forged_ember_chain",
        "basalt_volcanic_crust",
        "kintsugi_gold_veins",
        "orrery_brass_engravings",
        "stained_shatter_glass",
    )

    def test_all_6_pbr_pairs_exist_registered_and_valid(self):
        self.assertEqual(tuple(PM.HERO_PBR_SPECS.keys()), self.EXPECTED)
        reg_path = os.path.join(ROOT, "assets", "effects", "_textures.json")
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
        self.assertGreaterEqual(len(reg), 222)

        for key in self.EXPECTED:
            spec = PM.HERO_PBR_SPECS[key]
            self.assertIn(key, reg)
            self.assertEqual(reg[key].get("normal_file"), f"{key}_n.png")
            self.assertEqual(reg[key].get("roughness_file"), f"{key}_r.png")

            n_path = os.path.join(ROOT, "build", "textures", f"{key}_n.png")
            r_path = os.path.join(ROOT, "build", "textures", f"{key}_r.png")
            self.assertTrue(os.path.isfile(n_path), f"Missing normal map: {n_path}")
            self.assertTrue(os.path.isfile(r_path), f"Missing roughness map: {r_path}")

            n_arr = np.asarray(Image.open(n_path).convert("RGB"), dtype=np.float64) / 255.0
            r_arr = np.asarray(Image.open(r_path).convert("RGB"), dtype=np.float64) / 255.0
            self.assertEqual(n_arr.shape, (1024, 1024, 3))
            self.assertEqual(r_arr.shape, (1024, 1024, 3))

            # Tangent-space normal map checks: +Z blue channel dominant (> 0.55) and real XY slope variance
            self.assertGreater(float(n_arr[..., 2].mean()), 0.80, f"{key}_n blue Z channel too weak")
            self.assertGreater(float(n_arr[..., 0].std()), 0.03, f"{key}_n flat (no X normal relief)")
            self.assertGreater(float(n_arr[..., 1].std()), 0.03, f"{key}_n flat (no Y normal relief)")

            # Roughness map has real material contrast
            self.assertGreater(float(r_arr[..., 0].max() - r_arr[..., 0].min()), 0.10, f"{key}_r has no roughness contrast")

            if spec["tiling"]:
                self.assertLess(float(np.abs(n_arr[:, 0, :] - n_arr[:, -1, :]).mean()), 0.06, f"{key}_n H seam")
                self.assertLess(float(np.abs(n_arr[0, :, :] - n_arr[-1, :, :]).mean()), 0.06, f"{key}_n V seam")
                self.assertLess(float(np.abs(r_arr[:, 0, :] - r_arr[:, -1, :]).mean()), 0.06, f"{key}_r H seam")
                self.assertLess(float(np.abs(r_arr[0, :, :] - r_arr[-1, :, :]).mean()), 0.06, f"{key}_r V seam")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="pbr_maps_test_")
        try:
            tex_dir = os.path.join(d, "tex")
            os.makedirs(tex_dir, exist_ok=True)
            shutil.copy2(os.path.join(ROOT, "build", "textures", "orrery_brass_engravings.png"), os.path.join(tex_dir, "orrery_brass_engravings.png"))
            reg_p = os.path.join(d, "_textures.json")
            with open(reg_p, "w", encoding="utf-8") as fh:
                json.dump({"orrery_brass_engravings": {"id": "", "file": "build/textures/orrery_brass_engravings.png", "grid": 1}}, fh)
            rc = PM.main(["orrery_brass_engravings", "--textures", tex_dir, "--registry", reg_p])
            self.assertEqual(rc, 0)
            for suf in ("_n.png", "_r.png"):
                a = np.asarray(Image.open(os.path.join(tex_dir, f"orrery_brass_engravings{suf}")))
                b = np.asarray(Image.open(os.path.join(ROOT, "build", "textures", f"orrery_brass_engravings{suf}")))
                self.assertTrue(np.array_equal(a, b), f"pbr_maps {suf} must be 100% deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
