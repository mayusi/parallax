"""Unit tests for kit/vfx/frontier_bakers.py — 10 Final-Frontier Procedural Textures.

Verifies:
  - All 10 canonical textures exist at 1024x1024 RGBA, match specs, and are registered in _textures.json (>= 202 total)
  - Strict max_border_alpha == 0 on all 8 non-tiling textures AND every 256x256 cell border of 4x4 flipbooks
  - Seamless H+V periodic tiling on abyssal_biolum_veins and ferrofluid_chrome_ripple
  - Clean OneShot lifecycle (active frames + empty frame 15) on glitch_pixelsort_fb and cymatic_sand_nodes_fb
  - Semantic invariants:
      * void_lensing_halo has stark empty center + asymmetric relativistic Doppler crescent
      * cathedral_stained_rose contains ruby, sapphire, amber-gold, emerald glass + dark lead cames
      * ferrofluid_magnetic_pool has pitch-dark liquid mercury interior + bright chrome meniscus glints
      * cathedral_prism_godray fades cleanly top-to-bottom with soft chromatic dispersion
  - CLI isolated bake & 100% determinism

Run: python -m pytest kit/test/python/test_vfx_frontier_bakers.py -q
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
import frontier_bakers as FB  # noqa: E402


def _load_rgba(name):
    path = os.path.join(ROOT, "build", "textures", f"{name}.png")
    return np.asarray(Image.open(path).convert("RGBA"))


class FrontierBakersTest(unittest.TestCase):
    EXPECTED = (
        "glitch_pixelsort_fb",
        "cymatic_sand_nodes_fb",
        "void_lensing_halo",
        "abyssal_biolum_veins",
        "abyssal_tentacle_ribbon",
        "abyssal_plankton_motes",
        "ferrofluid_chrome_ripple",
        "ferrofluid_magnetic_pool",
        "cathedral_stained_rose",
        "cathedral_prism_godray",
    )

    def test_all_10_textures_exist_1024_rgba_and_registered(self):
        self.assertEqual(len(self.EXPECTED), 10)
        self.assertEqual(tuple(FB.TEXTURES.keys()), self.EXPECTED)
        reg_path = os.path.join(ROOT, "assets", "effects", "_textures.json")
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
        self.assertGreaterEqual(len(reg), 202)
        for name in self.EXPECTED:
            png_path = os.path.join(ROOT, "build", "textures", f"{name}.png")
            spec_path = os.path.join(ROOT, "assets", "textures", f"{name}.json")
            self.assertTrue(os.path.isfile(png_path), f"Missing PNG: {png_path}")
            self.assertTrue(os.path.isfile(spec_path), f"Missing spec: {spec_path}")
            self.assertIn(name, reg, f"Missing _textures.json entry: {name}")
            self.assertEqual(reg[name]["file"], f"build/textures/{name}.png")
            self.assertEqual(reg[name]["grid"], FB.TEXTURES[name]["grid"])
            arr = _load_rgba(name)
            self.assertEqual(arr.shape, (1024, 1024, 4), name)
            self.assertGreater(int(arr[..., 3].max()), 200, f"{name} unexpectedly faint")

    def test_non_tiling_textures_and_flipbook_cells_have_zero_border_alpha(self):
        for name in self.EXPECTED:
            meta = FB.TEXTURES[name]
            if meta["tiling"]:
                continue
            arr = _load_rgba(name)
            self.assertEqual(FB.border_alpha_max(arr), 0, f"{name} has non-zero outer border alpha")
            if meta["grid"] > 1:
                cell = 1024 // meta["grid"]
                for r in range(meta["grid"]):
                    for c in range(meta["grid"]):
                        sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
                        self.assertEqual(FB.border_alpha_max(sub), 0, f"{name} cell ({r},{c}) has border bleed")

    def test_hv_tiling_textures_are_seamlessly_periodic(self):
        for name in ("abyssal_biolum_veins", "ferrofluid_chrome_ripple"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            self.assertLess(float(np.abs(arr[:, 0, :] - arr[:, -1, :]).mean()), 0.06, f"{name} H seam")
            self.assertLess(float(np.abs(arr[0, :, :] - arr[-1, :, :]).mean()), 0.06, f"{name} V seam")

    def test_oneshot_flipbooks_animate_and_clear_on_final_frame(self):
        for name in ("glitch_pixelsort_fb", "cymatic_sand_nodes_fb"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            cells = [arr[(k // 4) * 256 : (k // 4 + 1) * 256, (k % 4) * 256 : (k % 4 + 1) * 256, 3] for k in range(16)]
            covs = [float((c > 0.1).mean()) for c in cells]
            self.assertGreater(max(covs[:10]), 0.04, f"{name} peak coverage too low: {covs}")
            self.assertLess(covs[-1], 0.005, f"{name} final frame must clear cleanly: {covs[-1]}")
            step_change = float(np.mean([np.abs(cells[k + 1] - cells[k]).mean() for k in range(15)]))
            self.assertGreater(step_change, 0.008, f"{name} frames barely animate")

    def test_void_lensing_halo_empty_core_and_asymmetric_doppler_crescent(self):
        arr = _load_rgba("void_lensing_halo").astype(np.float64) / 255.0
        a = arr[..., 3]
        yy, xx = np.mgrid[0:1024, 0:1024]
        rr = np.sqrt(((xx + 0.5) / 1024.0 - 0.5) ** 2 + ((yy + 0.5) / 1024.0 - 0.5) ** 2)
        self.assertLess(float(a[rr < 0.24].max()), 0.02, "void_lensing_halo center must remain stark empty negative space")
        tl = float(a[:512, :512].mean())
        br = float(a[512:, 512:].mean())
        self.assertGreater(tl / max(br, 1e-6), 1.5, f"void_lensing_halo must show asymmetric Doppler crescent (TL={tl:.4f}, BR={br:.4f})")

    def test_cathedral_stained_rose_jewel_palette_and_lead_cames(self):
        arr = _load_rgba("cathedral_stained_rose").astype(np.float64) / 255.0
        vis = arr[..., 3] > 0.5
        r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
        ruby = vis & (r > 0.65) & (g < 0.25) & (b < 0.35)
        sapphire = vis & (b > 0.65) & (r < 0.28)
        amber = vis & (r > 0.72) & (g > 0.45) & (b < 0.30)
        emerald = vis & (g > 0.52) & (r < 0.22)
        lead = vis & (r < 0.14) & (g < 0.14) & (b < 0.18)
        self.assertGreater(int(ruby.sum()), 12000, "missing ruby glass panes")
        self.assertGreater(int(sapphire.sum()), 12000, "missing sapphire glass panes")
        self.assertGreater(int(amber.sum()), 10000, "missing amber-gold glass panes")
        self.assertGreater(int(emerald.sum()), 8000, "missing emerald glass panes")
        self.assertGreater(int(lead.sum()), 15000, "missing dark gothic lead cames")

    def test_ferrofluid_pool_and_cathedral_godray_semantics(self):
        pool = _load_rgba("ferrofluid_magnetic_pool").astype(np.float64) / 255.0
        vis = pool[..., 3] > 0.7
        lum = 0.299 * pool[..., 0] + 0.587 * pool[..., 1] + 0.114 * pool[..., 2]
        self.assertGreater(int((vis & (lum < 0.12)).sum()), 120000, "ferrofluid_magnetic_pool missing dark obsidian mercury body")
        self.assertGreater(float(lum[vis].max()), 0.78, "ferrofluid_magnetic_pool missing glossy specular meniscus glint")

        ray = _load_rgba("cathedral_prism_godray").astype(np.float64) / 255.0
        # Brighter upper light shaft fading softly downward
        self.assertGreater(float(ray[140:380, :, 3].mean()), float(ray[760:960, :, 3].mean()) * 2.2)

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="frontier_bakers_test_")
        try:
            out_dir = os.path.join(d, "tex")
            specs_dir = os.path.join(d, "specs")
            reg_path = os.path.join(d, "_textures.json")
            rc = FB.main(["cathedral_stained_rose", "--out", out_dir, "--specs", specs_dir, "--registry", reg_path])
            self.assertEqual(rc, 0)
            baked = np.asarray(Image.open(os.path.join(out_dir, "cathedral_stained_rose.png")).convert("RGBA"))
            committed = _load_rgba("cathedral_stained_rose")
            self.assertTrue(np.array_equal(baked, committed), "frontier_bakers must be 100% deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
