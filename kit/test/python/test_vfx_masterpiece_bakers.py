"""Unit tests for kit/vfx/masterpiece_bakers.py — 12 Masterpiece Collection Procedural Textures.

Verifies:
  - All 12 canonical textures exist at 1024x1024 RGBA, match specs, and are registered in _textures.json (>= 214 total)
  - Strict max_border_alpha == 0 on all 8 non-tiling textures AND every 256x256 cell border of 4x4 flipbooks
  - Seamless H+V tiling on orrery_brass_engravings, kintsugi_gold_veins, basalt_volcanic_crust
  - Seamless H-tiling + strict top/bottom alpha == 0 on aurora_shimmer_curtain
  - Clean OneShot lifecycle (active frames + empty frame 15) on kintsugi_crack_glow_fb and magma_crust_veins_fb
  - Semantic invariants:
      * aurora_shimmer_curtain transitions emerald base -> cyan mid -> violet-magenta top
      * butterfly_filigree_opal is left-right symmetrical with iridescent cyan panes & bronze filigree
      * kintsugi_gold_veins combines light celadon-ivory porcelain with 24k gold seams
      * basalt_volcanic_crust combines matte dark charcoal basalt with incandescent cherry-orange crevices
      * mycelium_gill_glow transitions warm amber-gold core to electric-teal outer fluted gills
  - CLI isolated bake & 100% determinism

Run: python -m pytest kit/test/python/test_vfx_masterpiece_bakers.py -q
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
import masterpiece_bakers as MB  # noqa: E402


def _load_rgba(name):
    path = os.path.join(ROOT, "build", "textures", f"{name}.png")
    return np.asarray(Image.open(path).convert("RGBA"))


class MasterpieceBakersTest(unittest.TestCase):
    EXPECTED = (
        "orrery_brass_engravings",
        "orrery_star_chart_lines",
        "kintsugi_gold_veins",
        "kintsugi_crack_glow_fb",
        "aurora_shimmer_curtain",
        "aurora_star_dust",
        "butterfly_filigree_opal",
        "butterfly_gold_pollen",
        "basalt_volcanic_crust",
        "magma_crust_veins_fb",
        "mycelium_neural_veins",
        "mycelium_gill_glow",
    )

    def test_all_12_textures_exist_1024_rgba_and_registered(self):
        self.assertEqual(len(self.EXPECTED), 12)
        self.assertEqual(tuple(MB.TEXTURES.keys()), self.EXPECTED)
        reg_path = os.path.join(ROOT, "assets", "effects", "_textures.json")
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
        self.assertGreaterEqual(len(reg), 214)
        for name in self.EXPECTED:
            png_path = os.path.join(ROOT, "build", "textures", f"{name}.png")
            spec_path = os.path.join(ROOT, "assets", "textures", f"{name}.json")
            self.assertTrue(os.path.isfile(png_path), f"Missing PNG: {png_path}")
            self.assertTrue(os.path.isfile(spec_path), f"Missing spec: {spec_path}")
            self.assertIn(name, reg, f"Missing _textures.json entry: {name}")
            self.assertEqual(reg[name]["file"], f"build/textures/{name}.png")
            self.assertEqual(reg[name]["grid"], MB.TEXTURES[name]["grid"])
            arr = _load_rgba(name)
            self.assertEqual(arr.shape, (1024, 1024, 4), name)
            self.assertGreater(int(arr[..., 3].max()), 200, f"{name} unexpectedly faint")

    def test_non_tiling_textures_and_flipbook_cells_have_zero_border_alpha(self):
        for name in self.EXPECTED:
            meta = MB.TEXTURES[name]
            if meta["tiling"]:
                continue
            arr = _load_rgba(name)
            self.assertEqual(MB.border_alpha_max(arr), 0, f"{name} has non-zero outer border alpha")
            if meta["grid"] > 1:
                cell = 1024 // meta["grid"]
                for r in range(meta["grid"]):
                    for c in range(meta["grid"]):
                        sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
                        self.assertEqual(MB.border_alpha_max(sub), 0, f"{name} cell ({r},{c}) has border bleed")

    def test_hv_tiling_textures_are_seamlessly_periodic(self):
        for name in ("orrery_brass_engravings", "kintsugi_gold_veins", "basalt_volcanic_crust"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            self.assertLess(float(np.abs(arr[:, 0, :] - arr[:, -1, :]).mean()), 0.06, f"{name} H seam")
            self.assertLess(float(np.abs(arr[0, :, :] - arr[-1, :, :]).mean()), 0.06, f"{name} V seam")

    def test_aurora_curtain_is_h_seamless_with_zero_top_bottom_edges_and_spectral_gradient(self):
        arr = _load_rgba("aurora_shimmer_curtain")
        self.assertEqual(int(arr[0, :, 3].max()), 0, "aurora_shimmer_curtain top border must be alpha=0")
        self.assertEqual(int(arr[-1, :, 3].max()), 0, "aurora_shimmer_curtain bottom border must be alpha=0")
        f = arr.astype(np.float64) / 255.0
        self.assertLess(float(np.abs(f[:, 0, :] - f[:, -1, :]).mean()), 0.06, "aurora_shimmer_curtain H seam")
        # Lower curtain hem (emerald) has stronger green vs blue than upper violet-magenta region
        lower = f[640:860, :, :]
        upper = f[140:380, :, :]
        l_vis = lower[..., 3] > 0.25
        u_vis = upper[..., 3] > 0.12
        self.assertGreater(float((lower[..., 1][l_vis] - lower[..., 2][l_vis]).mean()), 0.05)
        self.assertGreater(float((upper[..., 2][u_vis] - upper[..., 1][u_vis]).mean()), 0.05)

    def test_oneshot_flipbooks_animate_and_clear_on_final_frame(self):
        for name in ("kintsugi_crack_glow_fb", "magma_crust_veins_fb"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            cells = [arr[(k // 4) * 256 : (k // 4 + 1) * 256, (k % 4) * 256 : (k % 4 + 1) * 256, 3] for k in range(16)]
            covs = [float((c > 0.1).mean()) for c in cells]
            self.assertGreater(max(covs[:11]), 0.05, f"{name} peak coverage too low: {covs}")
            self.assertLess(covs[-1], 0.005, f"{name} final frame must clear cleanly: {covs[-1]}")
            step_change = float(np.mean([np.abs(cells[k + 1] - cells[k]).mean() for k in range(15)]))
            self.assertGreater(step_change, 0.006, f"{name} frames barely animate")

    def test_butterfly_kintsugi_basalt_and_mycelium_semantics(self):
        bf = _load_rgba("butterfly_filigree_opal").astype(np.float64) / 255.0
        # Symmetrical swallowtail wing art
        sym_err = float(np.abs(bf - bf[:, ::-1, :]).mean())
        self.assertLess(sym_err, 0.03, f"butterfly_filigree_opal must be symmetric: {sym_err:.4f}")
        vis = bf[..., 3] > 0.5
        cyan_px = vis & (bf[..., 2] > 0.55) & (bf[..., 1] > 0.45)
        gold_px = vis & (bf[..., 0] > 0.58) & (bf[..., 1] > 0.42) & (bf[..., 0] > bf[..., 2] + 0.14)
        self.assertGreater(int(cyan_px.sum()), 40000, "butterfly_filigree_opal missing morpho-cyan panes")
        self.assertGreater(int(gold_px.sum()), 15000, "butterfly_filigree_opal missing antique bronze filigree")

        kin = _load_rgba("kintsugi_gold_veins").astype(np.float64) / 255.0
        porcelain = (kin[..., 0] > 0.72) & (kin[..., 1] > 0.75) & (kin[..., 2] > 0.72)
        gold_seam = (kin[..., 0] > 0.78) & (kin[..., 1] > 0.55) & (kin[..., 2] < 0.42)
        self.assertGreater(int(porcelain.sum()), 450000, "kintsugi_gold_veins missing celadon-ivory porcelain body")
        self.assertGreater(int(gold_seam.sum()), 35000, "kintsugi_gold_veins missing 24k gold seams")

        bas = _load_rgba("basalt_volcanic_crust").astype(np.float64) / 255.0
        dark_rock = (bas[..., 0] < 0.28) & (bas[..., 1] < 0.28) & (bas[..., 2] < 0.32)
        ember = (bas[..., 0] > 0.65) & (bas[..., 0] - bas[..., 2] > 0.40)
        self.assertGreater(int(dark_rock.sum()), 600000, "basalt_volcanic_crust missing matte charcoal basalt")
        self.assertGreater(int(ember.sum()), 25000, "basalt_volcanic_crust missing incandescent crevices")

        gill = _load_rgba("mycelium_gill_glow").astype(np.float64) / 255.0
        g_vis = gill[..., 3] > 0.4
        amber = g_vis & (gill[..., 0] > 0.62) & (gill[..., 1] > 0.48) & (gill[..., 0] > gill[..., 2] + 0.12)
        teal = g_vis & (gill[..., 1] > 0.55) & (gill[..., 2] > 0.55) & (gill[..., 0] < 0.45)
        self.assertGreater(int(amber.sum()), 12000, "mycelium_gill_glow missing warm amber core gills")
        self.assertGreater(int(teal.sum()), 40000, "mycelium_gill_glow missing electric-teal outer gills")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="masterpiece_bakers_test_")
        try:
            out_dir = os.path.join(d, "tex")
            specs_dir = os.path.join(d, "specs")
            reg_path = os.path.join(d, "_textures.json")
            rc = MB.main(["butterfly_filigree_opal", "--out", out_dir, "--specs", specs_dir, "--registry", reg_path])
            self.assertEqual(rc, 0)
            baked = np.asarray(Image.open(os.path.join(out_dir, "butterfly_filigree_opal.png")).convert("RGBA"))
            committed = _load_rgba("butterfly_filigree_opal")
            self.assertTrue(np.array_equal(baked, committed), "masterpiece_bakers must be 100% deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
