"""Unit tests for kit/vfx/original_bakers.py — 12 Bespoke Non-Elemental Concept Textures.

Verifies:
  - All 12 canonical textures exist at 1024x1024 RGBA, match specs, and are registered in _textures.json (>= 192 total)
  - Strict max_border_alpha == 0 on all non-tiling textures AND every 256x256 cell border of 4x4 flipbooks
  - V-seamless wrap + L/R alpha == 0 on marionette_thread_glow
  - Seamless H+V tiling on void_accretion_streak, time_mirror_glint, glitch_corrupt_grid
  - Clean OneShot lifecycle (active frames + empty frame 15) on void_suction_dust_fb, origami_burn_edge_fb, glitch_rgb_slice_fb
  - Semantic invariants:
      * void_suction_dust_fb contracts INWARD from outer rim to compressed center pinpoint
      * origami_burn_edge_fb progressively burns inward from corners to floating ash
      * origami_talisman_paper contains matte cream paper, black calligraphy ink, and vermilion red seal
      * cymatic_chladni_pattern produces crisp 4-fold symmetric mathematical nodal lines (not a blurry blob)
      * time_clockwork_fracture renders shattered dial arcs across all 4 quadrants
  - CLI isolated bake & 100% determinism

Run: python -m pytest kit/test/python/test_vfx_original_bakers.py -q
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
import original_bakers as OB  # noqa: E402


def _load_rgba(name):
    path = os.path.join(ROOT, "build", "textures", f"{name}.png")
    return np.asarray(Image.open(path).convert("RGBA"))


class OriginalBakersTest(unittest.TestCase):
    EXPECTED = (
        "marionette_thread_glow",
        "marionette_cross_anchor",
        "void_accretion_streak",
        "void_suction_dust_fb",
        "time_clockwork_fracture",
        "time_mirror_glint",
        "origami_talisman_paper",
        "origami_burn_edge_fb",
        "cymatic_chladni_pattern",
        "acoustic_pressure_ring",
        "glitch_rgb_slice_fb",
        "glitch_corrupt_grid",
    )

    def test_all_12_textures_exist_1024_rgba_and_registered(self):
        self.assertEqual(len(self.EXPECTED), 12)
        self.assertEqual(tuple(OB.TEXTURES.keys()), self.EXPECTED)
        reg_path = os.path.join(ROOT, "assets", "effects", "_textures.json")
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
        self.assertGreaterEqual(len(reg), 192)
        for name in self.EXPECTED:
            png_path = os.path.join(ROOT, "build", "textures", f"{name}.png")
            spec_path = os.path.join(ROOT, "assets", "textures", f"{name}.json")
            self.assertTrue(os.path.isfile(png_path), f"Missing PNG: {png_path}")
            self.assertTrue(os.path.isfile(spec_path), f"Missing spec: {spec_path}")
            self.assertIn(name, reg, f"Missing _textures.json entry: {name}")
            self.assertEqual(reg[name]["file"], f"build/textures/{name}.png")
            self.assertEqual(reg[name]["grid"], OB.TEXTURES[name]["grid"])
            arr = _load_rgba(name)
            self.assertEqual(arr.shape, (1024, 1024, 4), name)
            self.assertGreater(int(arr[..., 3].max()), 200, f"{name} unexpectedly faint")

    def test_non_tiling_textures_and_flipbook_cells_have_zero_border_alpha(self):
        for name in self.EXPECTED:
            meta = OB.TEXTURES[name]
            if meta["tiling"]:
                continue
            arr = _load_rgba(name)
            self.assertEqual(OB.border_alpha_max(arr), 0, f"{name} has non-zero outer border alpha")
            if meta["grid"] > 1:
                cell = 1024 // meta["grid"]
                for r in range(meta["grid"]):
                    for c in range(meta["grid"]):
                        sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
                        self.assertEqual(OB.border_alpha_max(sub), 0, f"{name} cell ({r},{c}) has border bleed")

    def test_marionette_thread_is_v_seamless_with_zero_lr_border(self):
        arr = _load_rgba("marionette_thread_glow")
        self.assertEqual(int(arr[:, 0, 3].max()), 0, "marionette_thread_glow left edge must be alpha=0")
        self.assertEqual(int(arr[:, -1, 3].max()), 0, "marionette_thread_glow right edge must be alpha=0")
        f = arr.astype(np.float64) / 255.0
        self.assertLess(float(np.abs(f[0, :, :] - f[-1, :, :]).mean()), 0.04, "marionette_thread_glow V seam")

    def test_hv_tiling_textures_are_seamlessly_periodic(self):
        for name in ("void_accretion_streak", "time_mirror_glint", "glitch_corrupt_grid"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            self.assertLess(float(np.abs(arr[:, 0, :] - arr[:, -1, :]).mean()), 0.06, f"{name} H seam")
            self.assertLess(float(np.abs(arr[0, :, :] - arr[-1, :, :]).mean()), 0.06, f"{name} V seam")

    def test_oneshot_flipbooks_animate_and_clear_on_final_frame(self):
        for name in ("void_suction_dust_fb", "origami_burn_edge_fb", "glitch_rgb_slice_fb"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            cells = [arr[(k // 4) * 256 : (k // 4 + 1) * 256, (k % 4) * 256 : (k % 4 + 1) * 256, 3] for k in range(16)]
            covs = [float((c > 0.1).mean()) for c in cells]
            self.assertGreater(max(covs[:8]), 0.04, f"{name} peak coverage too low: {covs}")
            self.assertLess(covs[-1], 0.005, f"{name} final frame must clear cleanly: {covs[-1]}")
            step_change = float(np.mean([np.abs(cells[k + 1] - cells[k]).mean() for k in range(15)]))
            self.assertGreater(step_change, 0.005, f"{name} frames barely animate")

    def test_void_suction_dust_contracts_inward_to_pinpoint(self):
        arr = _load_rgba("void_suction_dust_fb").astype(np.float64) / 255.0
        yy, xx = np.mgrid[0:256, 0:256]
        rr = np.sqrt(((xx + 0.5) / 256.0 - 0.5) ** 2 + ((yy + 0.5) / 256.0 - 0.5) ** 2)

        def mean_r(frame_idx):
            cell_a = arr[(frame_idx // 4) * 256 : (frame_idx // 4 + 1) * 256,
                         (frame_idx % 4) * 256 : (frame_idx % 4 + 1) * 256, 3]
            return float((cell_a * rr).sum() / max(cell_a.sum(), 1e-6))

        early_r = float(np.mean([mean_r(k) for k in (1, 2, 3)]))
        late_r = float(np.mean([mean_r(k) for k in (11, 12, 13)]))
        self.assertGreater(early_r - late_r, 0.15, f"void_suction_dust_fb must contract inward: early={early_r:.3f}, late={late_r:.3f}")
        self.assertLess(late_r, 0.12, f"void_suction_dust_fb late radius must pinch near center: {late_r:.3f}")

    def test_origami_talisman_and_burn_edge_semantics(self):
        paper = _load_rgba("origami_talisman_paper").astype(np.float64) / 255.0
        opaque = paper[..., 3] > 0.8
        # Matte cream paper pixels
        cream = opaque & (paper[..., 0] > 0.85) & (paper[..., 1] > 0.80) & (paper[..., 2] > 0.70)
        # Black calligraphy ink pixels
        ink = opaque & (paper[..., 0] < 0.25) & (paper[..., 1] < 0.25) & (paper[..., 2] < 0.25)
        # Vermilion red stamp seal pixels
        seal = opaque & (paper[..., 0] > 0.65) & (paper[..., 1] < 0.30) & (paper[..., 2] < 0.30)
        self.assertGreater(int(cream.sum()), 200000, "origami_talisman_paper missing cream rice paper body")
        self.assertGreater(int(ink.sum()), 15000, "origami_talisman_paper missing dark calligraphy ink")
        self.assertGreater(int(seal.sum()), 4000, "origami_talisman_paper missing vermilion square seal")

        burn = _load_rgba("origami_burn_edge_fb").astype(np.float64) / 255.0
        cov = [float((burn[(k // 4) * 256 : (k // 4 + 1) * 256, (k % 4) * 256 : (k % 4 + 1) * 256, 3] > 0.5).mean()) for k in range(16)]
        self.assertGreater(cov[0], 0.35, "origami_burn_edge_fb frame 0 should show intact talisman")
        self.assertGreater(cov[0] - cov[10], 0.22, f"origami_burn_edge_fb should progressively burn inward: {cov}")

    def test_cymatic_chladni_and_time_clockwork_semantics(self):
        chladni = _load_rgba("cymatic_chladni_pattern").astype(np.float64) / 255.0
        a = chladni[..., 3]
        self.assertGreater(float(a.max()), 0.92, "cymatic_chladni_pattern peak contrast too faint")
        self.assertLess(float((a > 0.35).mean()), 0.20, "cymatic_chladni_pattern should be crisp nodal lines, not a solid disc")
        # 90-degree rotational symmetry of Chladni nodal plate
        sym_err = float(np.abs(a - np.rot90(a)).mean())
        self.assertLess(sym_err, 0.06, f"cymatic_chladni_pattern should exhibit 4-fold standing-wave symmetry: {sym_err:.4f}")

        clock = _load_rgba("time_clockwork_fracture").astype(np.float64) / 255.0
        ca = clock[..., 3]
        for q_name, sub in (
            ("TL", ca[:512, :512]),
            ("TR", ca[:512, 512:]),
            ("BL", ca[512:, :512]),
            ("BR", ca[512:, 512:]),
        ):
            self.assertGreater(float((sub > 0.5).mean()), 0.025, f"time_clockwork_fracture quadrant {q_name} too sparse")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="original_bakers_test_")
        try:
            out_dir = os.path.join(d, "tex")
            specs_dir = os.path.join(d, "specs")
            reg_path = os.path.join(d, "_textures.json")
            rc = OB.main(["cymatic_chladni_pattern", "--out", out_dir, "--specs", specs_dir, "--registry", reg_path])
            self.assertEqual(rc, 0)
            baked = np.asarray(Image.open(os.path.join(out_dir, "cymatic_chladni_pattern.png")).convert("RGBA"))
            committed = _load_rgba("cymatic_chladni_pattern")
            self.assertTrue(np.array_equal(baked, committed), "original_bakers must be 100% deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
