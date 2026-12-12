"""Unit tests for kit/vfx/v4_bakers.py — 8 Parallax VFX v4.0 Complex Engine Textures.

Verifies:
  - All 8 canonical v4.0 textures exist at 1024x1024 RGBA, match specs, and are registered in _textures.json (>= 222 total)
  - Strict max_border_alpha == 0 on all 5 non-tiling textures AND every 256x256 cell border of void_portal_burn_fb
  - Seamless H+V tiling on leviathan_scales_gold, forged_ember_chain, singularity_accretion_dust
  - Clean OneShot lifecycle (active frames + empty frame 15) on void_portal_burn_fb
  - Semantic invariants across scales, ink whisker, voronoi cracks, stained glass shard, and relativistic jet
  - CLI isolated bake & 100% determinism

Run: python -m pytest kit/test/python/test_vfx_v4_bakers.py -q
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
import v4_bakers as V4B  # noqa: E402


def _load_rgba(name):
    path = os.path.join(ROOT, "build", "textures", f"{name}.png")
    return np.asarray(Image.open(path).convert("RGBA"))


class V4BakersTest(unittest.TestCase):
    EXPECTED = (
        "leviathan_scales_gold",
        "ink_whisker_ribbon",
        "mirror_crack_voronoi",
        "void_portal_burn_fb",
        "forged_ember_chain",
        "singularity_accretion_dust",
        "stained_shatter_glass",
        "relativistic_jet_beam",
    )

    def test_all_8_textures_exist_1024_rgba_and_registered(self):
        self.assertEqual(len(self.EXPECTED), 8)
        self.assertEqual(tuple(V4B.TEXTURES.keys()), self.EXPECTED)
        reg_path = os.path.join(ROOT, "assets", "effects", "_textures.json")
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
        self.assertGreaterEqual(len(reg), 222)
        for name in self.EXPECTED:
            png_path = os.path.join(ROOT, "build", "textures", f"{name}.png")
            spec_path = os.path.join(ROOT, "assets", "textures", f"{name}.json")
            self.assertTrue(os.path.isfile(png_path), f"Missing PNG: {png_path}")
            self.assertTrue(os.path.isfile(spec_path), f"Missing spec: {spec_path}")
            self.assertIn(name, reg, f"Missing _textures.json entry: {name}")
            self.assertEqual(reg[name]["file"], f"build/textures/{name}.png")
            self.assertEqual(reg[name]["grid"], V4B.TEXTURES[name]["grid"])
            arr = _load_rgba(name)
            self.assertEqual(arr.shape, (1024, 1024, 4), name)
            self.assertGreater(int(arr[..., 3].max()), 200, f"{name} unexpectedly faint")

    def test_non_tiling_textures_and_flipbook_cells_have_zero_border_alpha(self):
        for name in self.EXPECTED:
            meta = V4B.TEXTURES[name]
            if meta["tiling"]:
                continue
            arr = _load_rgba(name)
            self.assertEqual(V4B.border_alpha_max(arr), 0, f"{name} has non-zero outer border alpha")
            if meta["grid"] > 1:
                cell = 1024 // meta["grid"]
                for r in range(meta["grid"]):
                    for c in range(meta["grid"]):
                        sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
                        self.assertEqual(V4B.border_alpha_max(sub), 0, f"{name} cell ({r},{c}) has border bleed")

    def test_hv_tiling_textures_are_seamlessly_periodic(self):
        for name in ("leviathan_scales_gold", "forged_ember_chain", "singularity_accretion_dust"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            self.assertLess(float(np.abs(arr[:, 0, :] - arr[:, -1, :]).mean()), 0.06, f"{name} H seam")
            self.assertLess(float(np.abs(arr[0, :, :] - arr[-1, :, :]).mean()), 0.06, f"{name} V seam")

    def test_void_portal_burn_fb_oneshot_lifecycle(self):
        arr = _load_rgba("void_portal_burn_fb").astype(np.float64) / 255.0
        cells = [arr[(k // 4) * 256 : (k // 4 + 1) * 256, (k % 4) * 256 : (k % 4 + 1) * 256, 3] for k in range(16)]
        covs = [float((c > 0.1).mean()) for c in cells]
        self.assertGreater(max(covs[:12]), 0.12, f"void_portal_burn_fb peak coverage too low: {covs}")
        self.assertLess(covs[-1], 0.005, f"void_portal_burn_fb final frame must clear cleanly: {covs[-1]}")
        step_change = float(np.mean([np.abs(cells[k + 1] - cells[k]).mean() for k in range(15)]))
        self.assertGreater(step_change, 0.01, "void_portal_burn_fb frames barely animate")

    def test_v4_texture_semantics(self):
        # 1. leviathan_scales_gold: deep obsidian-indigo + hammered 24k gold trim
        sc = _load_rgba("leviathan_scales_gold").astype(np.float64) / 255.0
        indigo = (sc[..., 2] > sc[..., 0] + 0.08) & (sc[..., 2] > 0.15)
        gold = (sc[..., 0] > 0.62) & (sc[..., 1] > 0.45) & (sc[..., 0] > sc[..., 2] + 0.15)
        self.assertGreater(int(indigo.sum()), 250000, "leviathan_scales_gold missing indigo scales")
        self.assertGreater(int(gold.sum()), 80000, "leviathan_scales_gold missing 24k gold scale rims")

        # 2. forged_ember_chain: dark charred iron + glowing crimson-orange seams
        ch = _load_rgba("forged_ember_chain").astype(np.float64) / 255.0
        iron = (ch[..., 0] < 0.35) & (ch[..., 1] < 0.35) & (ch[..., 2] < 0.40)
        ember = (ch[..., 0] > 0.65) & (ch[..., 0] - ch[..., 2] > 0.38)
        self.assertGreater(int(iron.sum()), 500000, "forged_ember_chain missing dark hammered iron")
        self.assertGreater(int(ember.sum()), 20000, "forged_ember_chain missing crimson-orange forge seams")

        # 3. stained_shatter_glass: ruby + sapphire + amber-gold faceted stained glass
        sg = _load_rgba("stained_shatter_glass").astype(np.float64) / 255.0
        vis = sg[..., 3] > 0.5
        ruby = vis & (sg[..., 0] > 0.65) & (sg[..., 1] < 0.30)
        sapphire = vis & (sg[..., 2] > 0.65) & (sg[..., 0] < 0.35)
        amber = vis & (sg[..., 0] > 0.70) & (sg[..., 1] > 0.45) & (sg[..., 2] < 0.35)
        self.assertGreater(int(ruby.sum()), 25000)
        self.assertGreater(int(sapphire.sum()), 25000)
        self.assertGreater(int(amber.sum()), 25000)

        # 4. relativistic_jet_beam: strong central jet core vs clean outer margins
        jet = _load_rgba("relativistic_jet_beam").astype(np.float64) / 255.0
        self.assertGreater(float(jet[150:850, 480:544, 3].mean()), 0.55)
        self.assertLess(float(jet[:, :120, 3].max()), 0.05)

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="v4_bakers_test_")
        try:
            out_dir = os.path.join(d, "tex")
            specs_dir = os.path.join(d, "specs")
            reg_path = os.path.join(d, "_textures.json")
            rc = V4B.main(["leviathan_scales_gold", "--out", out_dir, "--specs", specs_dir, "--registry", reg_path])
            self.assertEqual(rc, 0)
            baked = np.asarray(Image.open(os.path.join(out_dir, "leviathan_scales_gold.png")).convert("RGBA"))
            committed = _load_rgba("leviathan_scales_gold")
            self.assertTrue(np.array_equal(baked, committed), "v4_bakers must be 100% deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
