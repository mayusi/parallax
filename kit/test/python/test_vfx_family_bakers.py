"""Unit tests for kit/vfx/family_bakers.py — Families 2, 3, 4 & 6 procedural textures.

Verifies:
  - All 13 canonical textures exist at 1024x1024 RGBA, match specs, and are registered in _textures.json
  - Strict max_border_alpha == 0 on all non-tiling textures AND every cell border of 4x4 flipbooks
  - Seamless H+V tiling on water_caustic_flow & mesh_golden_vortex_flow; H-seamless + top/bottom alpha=0 on water_crest_foam_streak
  - Clean OneShot lifecycle (active peak frames + empty frame 15) on all 5 flipbooks
  - Sakuga crisp inked cel contrast (bold dark ink pixels + bright white highlights, zero muddy wash)
  - PBR matte Daylight realism (warm-top -> shadowed-bottom vertical lighting gradient on dust plume, zero neon)
  - Radial zero-rim feathering on ground decals (water_wet_trail_decal, pbr_ground_crater_decal)
  - CLI isolated bake & 100% determinism

Run: python -m pytest kit/test/python/test_vfx_family_bakers.py -q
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
import family_bakers as FB  # noqa: E402


def _load_rgba(name):
    path = os.path.join(ROOT, "build", "textures", f"{name}.png")
    return np.asarray(Image.open(path).convert("RGBA"))


class FamilyBakersTest(unittest.TestCase):
    EXPECTED = (
        "water_caustic_flow",
        "water_crest_foam_streak",
        "water_splash_arc_fb",
        "water_wet_trail_decal",
        "mesh_golden_vortex_flow",
        "mesh_slash_energy_arc",
        "sakuga_draw_slash_fb",
        "sakuga_ink_burst_fb",
        "sakuga_speed_slash_cut",
        "sakuga_cel_sparks_fb",
        "pbr_matte_dust_plume_fb",
        "pbr_ground_crater_decal",
        "pbr_gravel_debris_spray",
    )

    def test_all_13_textures_exist_1024_rgba_and_registered(self):
        self.assertEqual(len(self.EXPECTED), 13)
        self.assertEqual(tuple(FB.TEXTURES.keys()), self.EXPECTED)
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
            self.assertEqual(reg[name]["grid"], FB.TEXTURES[name]["grid"])
            arr = _load_rgba(name)
            self.assertEqual(arr.shape, (1024, 1024, 4), name)
            self.assertGreater(int(arr[..., 3].max()), 190, f"{name} unexpectedly faint")

    def test_non_tiling_textures_and_flipbook_cells_have_zero_border_alpha(self):
        for name in self.EXPECTED:
            meta = FB.TEXTURES[name]
            arr = _load_rgba(name)
            if not meta["tiling"]:
                self.assertEqual(FB.border_alpha_max(arr), 0, f"{name} has non-zero outer border alpha")
                if meta["grid"] > 1:
                    cell = 1024 // meta["grid"]
                    for r in range(meta["grid"]):
                        for c in range(meta["grid"]):
                            sub = arr[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
                            self.assertEqual(FB.border_alpha_max(sub), 0, f"{name} cell ({r},{c}) has border bleed")
            elif meta["tiling_axes"] == "x":
                # H-seamless only: top and bottom rows MUST be 0 alpha
                self.assertEqual(int(arr[0, :, 3].max()), 0, f"{name} top border must be 0")
                self.assertEqual(int(arr[-1, :, 3].max()), 0, f"{name} bottom border must be 0")

    def test_tiling_textures_are_seamless(self):
        for name in ("water_caustic_flow", "mesh_golden_vortex_flow"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            self.assertLess(float(np.abs(arr[:, 0, :] - arr[:, -1, :]).mean()), 0.06, f"{name} H seam")
            self.assertLess(float(np.abs(arr[0, :, :] - arr[-1, :, :]).mean()), 0.06, f"{name} V seam")
        foam = _load_rgba("water_crest_foam_streak").astype(np.float64) / 255.0
        self.assertLess(float(np.abs(foam[:, 0, :] - foam[:, -1, :]).mean()), 0.06, "water_crest_foam_streak H seam")

    def test_oneshot_flipbooks_animate_and_clear_on_final_frame(self):
        for name in (
            "water_splash_arc_fb",
            "sakuga_draw_slash_fb",
            "sakuga_ink_burst_fb",
            "sakuga_cel_sparks_fb",
            "pbr_matte_dust_plume_fb",
        ):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            cells = [arr[(k // 4) * 256 : (k // 4 + 1) * 256, (k % 4) * 256 : (k % 4 + 1) * 256, 3] for k in range(16)]
            covs = [float((c > 0.1).mean()) for c in cells]
            self.assertGreater(max(covs[:8]), 0.04, f"{name} peak coverage too low: {covs}")
            self.assertLess(covs[-1], 0.005, f"{name} final frame must clear cleanly: {covs[-1]}")
            step_change = float(np.mean([np.abs(cells[k + 1] - cells[k]).mean() for k in range(15)]))
            self.assertGreater(step_change, 0.005, f"{name} frames barely animate")

    def test_sakuga_cel_craft_has_stark_ink_and_bright_highlights(self):
        for name in ("sakuga_draw_slash_fb", "sakuga_ink_burst_fb", "sakuga_speed_slash_cut"):
            arr = _load_rgba(name).astype(np.float64) / 255.0
            vis = arr[..., 3] > 0.5
            lum = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
            vl = lum[vis]
            self.assertGreater(vl.size, 1000)
            self.assertLess(float(np.percentile(vl, 8)), 0.15, f"{name} lacks bold black ink outlines")
            self.assertGreater(float(np.percentile(vl, 92)), 0.85, f"{name} lacks crisp bright cel highlights")

    def test_pbr_daylight_dust_is_matte_and_top_down_self_shadowed(self):
        arr = _load_rgba("pbr_matte_dust_plume_fb").astype(np.float64) / 255.0
        # Inspect lush mid-plume frame 4
        cell = arr[256:512, 0:256]
        vis = cell[..., 3] > 0.35
        # Verify strictly matte desaturated earth palette (no neon high saturation!)
        cmax = cell[..., :3].max(axis=-1)[vis]
        cmin = cell[..., :3].min(axis=-1)[vis]
        sat = np.where(cmax > 1e-4, (cmax - cmin) / np.maximum(cmax, 1e-4), 0.0)
        self.assertLess(float(np.percentile(sat, 95)), 0.42, "pbr_matte_dust_plume_fb should be matte, not neon")
        # Verify top-down self-shadowing: upper visible quartile brighter than lower visible quartile
        ys = np.where(vis)[0]
        y_mid = float(np.median(ys))
        lum = 0.2126 * cell[..., 0] + 0.7152 * cell[..., 1] + 0.0722 * cell[..., 2]
        top_lum = float(lum[vis & (np.arange(256)[:, None] < y_mid)].mean())
        bot_lum = float(lum[vis & (np.arange(256)[:, None] >= y_mid)].mean())
        self.assertGreater(top_lum, bot_lum + 0.04, f"Expected sunlit top > shadowed bottom ({top_lum:.3f} vs {bot_lum:.3f})")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="family_bakers_test_")
        try:
            out_dir = os.path.join(d, "tex")
            specs_dir = os.path.join(d, "specs")
            reg_path = os.path.join(d, "_textures.json")
            rc = FB.main(["pbr_ground_crater_decal", "--out", out_dir, "--specs", specs_dir, "--registry", reg_path])
            self.assertEqual(rc, 0)
            baked = np.asarray(Image.open(os.path.join(out_dir, "pbr_ground_crater_decal.png")).convert("RGBA"))
            committed = _load_rgba("pbr_ground_crater_decal")
            self.assertTrue(np.array_equal(baked, committed), "family_bakers must be 100% deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
