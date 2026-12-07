"""Tests for anti-explosion pipeline discipline (director.py, director_rules.json, look_gate.py).

Verifies:
  1. `no_unwanted_explosion` rejects craters, shockwave domes, ground_fissure/real_scorch_decal/magic_circle
     textures, and (on pure_slash/spatial_fold/dissolve_stealth/liquid_water/organic_strand) debris, while
     allowing them on `impact_explosion`.
  2. `thin-stack` celebrates focused 2-5 kind non-explosion presets (<= 75% sprites) while still rejecting
     sprite-soup (> 75% sprites) and keeping full rules on explosion/untyped presets.
  3. `director.py coverage` and `suggest` integrate `kit/vfx/methods.py` and report `owner_methods_proven`,
     `owner_methods_total`, and `unused_owner_methods`.
  4. `look_gate.py` applies subtle contrast thresholds (`min_dyn_req = 0.18`, `min_sep_req = 0.10`) for
     quiet/eerie/razor-clean non-explosion categories while keeping strict defaults for explosions.

Run:
  python -m pytest kit/test/python/test_vfx_anti_explosion.py -q
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DIRECTOR_PY = os.path.join(ROOT, "kit", "vfx", "director.py")
LOOK_GATE_PY = os.path.join(ROOT, "kit", "vfx", "look_gate.py")
DIRECTOR_RULES = os.path.join(ROOT, "kit", "knowledge", "vault", "vfx", "director_rules.json")


def _load_mod(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


director = _load_mod("vfx_director_anti_exp", DIRECTOR_PY)
look_gate = _load_mod("vfx_look_gate_anti_exp", LOOK_GATE_PY)


class TestNoUnwantedExplosionLint(unittest.TestCase):
    def test_categories_and_rule_registered(self):
        self.assertEqual(
            director.VFX_CATEGORIES,
            (
                "pure_slash",
                "spatial_fold",
                "mesh_aura",
                "liquid_water",
                "dissolve_stealth",
                "organic_strand",
                "curse_debuff",
                "optical_refraction",
                "environmental",
                "impact_explosion",
            ),
        )
        self.assertIn("no_unwanted_explosion", director.LINTS)
        rules = json.load(open(DIRECTOR_RULES, encoding="utf-8"))["rules"]
        ids = {r["id"]: r for r in rules}
        self.assertIn("no-unwanted-explosion", ids)
        self.assertEqual(ids["no-unwanted-explosion"]["type"], "no_unwanted_explosion")

    def test_rejects_explosion_boilerplate_on_non_explosion_categories(self):
        bad_slash = {
            "version": 3,
            "vfx_category": "pure_slash",
            "layers": [
                {"name": "ground_crater", "kind": "crater", "at": 0.2, "life": 1.0, "radius": 4},
                {"name": "blast_dome", "kind": "mesh", "shell": "shockwave_dome", "at": 0.2, "life": 0.6},
                {"name": "shockwave_cap", "kind": "mesh", "shape": "dome", "at": 0.2, "life": 0.6},
                {"name": "fissure_floor", "kind": "decal", "texture": "ground_fissure_mono", "at": 0.2, "life": 0.8},
                {"name": "scorch_mark", "kind": "decal", "texture": "real_scorch_decal", "at": 0.2, "life": 0.8},
                {"name": "seal_ring", "kind": "mesh", "shape": "disc", "texture": "magic_circle_celestial", "surface": 1},
                {"name": "rocks", "kind": "debris", "count": 12, "at": 0.2, "life": 0.8},
            ],
        }
        findings = director.lint_no_unwanted_explosion(bad_slash)
        joined = "\n".join(findings)
        self.assertGreaterEqual(len(findings), 7, findings)
        self.assertIn("crater", joined)
        self.assertIn("shockwave dome", joined)
        self.assertIn("ground_fissure_mono", joined)
        self.assertIn("real_scorch_decal", joined)
        self.assertIn("magic_circle_celestial", joined)
        self.assertIn("debris", joined)

        # curse_debuff also forbids magic_circle_* (bespoke geometry, not magic circles)
        bad_curse = {
            "version": 3,
            "vfx_category": "curse_debuff",
            "layers": [
                {"name": "curse_seal", "kind": "mesh", "shape": "disc", "texture": "magic_circle_abyssal", "surface": 1},
            ],
        }
        curse_findings = director.lint_no_unwanted_explosion(bad_curse)
        self.assertTrue(any("magic_circle_abyssal" in f for f in curse_findings), curse_findings)

        # Clean pure_slash passes cleanly
        clean_slash = {
            "version": 3,
            "vfx_category": "pure_slash",
            "layers": [
                {"name": "arc_cut", "kind": "mesh", "shape": "arc", "texture": "blade_slash_streak", "surface": 1},
                {"name": "edge_sparks", "kind": "sprite", "texture": "real_spark_streak", "count": 16},
                {"name": "cut_sfx", "kind": "sound", "sound": "blade_slash", "at": 0.05},
            ],
        }
        self.assertEqual(director.lint_no_unwanted_explosion(clean_slash), [])

    def test_allows_explosion_elements_on_impact_explosion_and_omitted_category(self):
        explosion = {
            "version": 3,
            "vfx_category": "impact_explosion",
            "layers": [
                {"name": "ground_crater", "kind": "crater", "at": 0.2, "life": 1.0, "radius": 6},
                {"name": "blast_dome", "kind": "mesh", "shell": "shockwave_dome", "at": 0.2, "life": 0.6},
                {"name": "scorch", "kind": "decal", "texture": "real_scorch_decal", "at": 0.2, "life": 0.8},
                {"name": "chunks", "kind": "debris", "count": 18, "at": 0.2, "life": 1.0},
            ],
        }
        self.assertEqual(director.lint_no_unwanted_explosion(explosion), [])
        untyped = dict(explosion)
        untyped.pop("vfx_category")
        self.assertEqual(director.lint_no_unwanted_explosion(untyped), [])


class TestThinStackNonExplosionRefinement(unittest.TestCase):
    def test_allows_focused_non_explosion_stack_but_rejects_sprite_soup(self):
        rule = {"max_kinds": 5, "max_sprite_share": 0.75}
        focused_slash = {
            "version": 3,
            "scene": {"original": "clean_katana_draw"},
            "vfx_category": "pure_slash",
            "layers": [
                {"name": "arc_1", "kind": "mesh", "shape": "arc"},
                {"name": "arc_2", "kind": "mesh", "shape": "arc"},
                {"name": "sparks", "kind": "sprite"},
                {"name": "sfx", "kind": "sound"},
            ],
        }
        self.assertEqual(director.lint_thin_stack(focused_slash, rule), [])

        focused_spatial = {
            "version": 3,
            "scene": {"original": "quiet_fold"},
            "vfx_category": "spatial_fold",
            "layers": [
                {"name": "cloth_veil", "kind": "mesh", "shape": "seq"},
                {"name": "mirror_slice", "kind": "mesh", "shape": "seq"},
                {"name": "fold_sound", "kind": "sound"},
            ],
        }
        self.assertEqual(director.lint_thin_stack(focused_spatial, rule), [])

        # Sprite-soup (>75% sprites) is STILL rejected even on a non-explosion category
        sprite_soup = {
            "version": 3,
            "scene": {"original": "bad_slash"},
            "vfx_category": "pure_slash",
            "layers": [{"name": f"sp_{i}", "kind": "sprite"} for i in range(9)] + [{"name": "arc", "kind": "mesh"}],
        }
        self.assertTrue(director.lint_thin_stack(sprite_soup, rule))

        # Untyped / explosion preset with 3 kinds STILL fails thin-stack
        untyped_thin = {
            "version": 3,
            "scene": {"original": "thin_boom"},
            "layers": [
                {"name": "m1", "kind": "mesh"},
                {"name": "s1", "kind": "sprite"},
                {"name": "l1", "kind": "light"},
            ],
        }
        self.assertTrue(director.lint_thin_stack(untyped_thin, rule))


class TestOwnerMethodsCoverageIntegration(unittest.TestCase):
    def test_coverage_and_suggest_report_owner_methods(self):
        proc = subprocess.run(
            [sys.executable, DIRECTOR_PY, "coverage"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        cov = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(cov["status"], "pass")
        self.assertIn("owner_methods_proven", cov)
        self.assertIn("owner_methods_total", cov)
        self.assertIn("unused_owner_methods", cov)
        self.assertIsInstance(cov["owner_methods_proven"], int)
        self.assertIsInstance(cov["owner_methods_total"], int)
        self.assertGreater(cov["owner_methods_total"], 50)
        self.assertGreater(cov["owner_methods_proven"], 20)
        self.assertEqual(
            cov["owner_methods_proven"] + len(cov["unused_owner_methods"]),
            cov["owner_methods_total"],
        )

        proc_s = subprocess.run(
            [sys.executable, DIRECTOR_PY, "suggest", "--count", "3"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        self.assertEqual(proc_s.returncode, 0, proc_s.stderr or proc_s.stdout)
        sug = json.loads(proc_s.stdout.strip().splitlines()[-1])
        self.assertEqual(sug["status"], "pass")
        self.assertIn("unused_owner_methods", sug)
        self.assertEqual(sug["unused_owner_methods"], cov["unused_owner_methods"])


class TestLookGateSubtleCategories(unittest.TestCase):
    def test_subtle_non_explosion_thresholds_pass_quiet_contrast(self):
        # Quiet, eerie frame: dark background (~18/255 = 0.07) with subtle foreground (~72/255 = 0.28)
        # over 15% of pixels -> p95-p10 ~= 0.21 (>= 0.18, < 0.28) and fg-bg ~= 0.21 (>= 0.10)
        # Also test even quieter fg (~54/255 = 0.21) -> dyn_range ~= 0.19, sep ~= 0.14 (< 0.15 explosion floor)
        frame = np.full((60, 80, 3), 18.0, dtype=np.float64)
        frame[15:45, 20:52, :] = [50.0, 68.0, 80.0]  # ~20% area, luma ~= 0.251 -> p95-p10 ~= 0.181, sep ~= 0.14..0.18
        # Make a second band to put dyn_range right in [0.19, 0.24] and sep in [0.11, 0.14]
        quiet = np.full((60, 80, 3), 24.0, dtype=np.float64)
        quiet[20:40, 28:48, :] = [68.0, 74.0, 82.0]  # 400 / 4800 = 8.3% pixels -> p95 hits it!
        # Let's verify exact p95-p10 and fg-bg:
        # 8.3% pixels at luma 0.288, 91.7% pixels at luma 0.094:
        # p10 = 0.094, p95 = 0.288 -> dyn_range = 0.194 (in [0.18, 0.28))
        # bg_mean = 0.094, top 15% has 8.3% at 0.288 and 6.7% at 0.094 -> fg_mean = 0.201 -> sep = 0.107 (in [0.10, 0.15))
        frames = [(0.0, np.full((60, 80, 3), 24.0, dtype=np.float64)), (0.5, quiet)]

        subtle_preset = {"version": 3, "duration": 1.8, "scale_tier": "medium", "vfx_category": "spatial_fold", "layers": []}
        ok_s, probs_s, info_s = look_gate.check_contrast(frames, subtle_preset)
        self.assertTrue(ok_s, f"subtle spatial_fold should pass: {probs_s} {info_s}")
        self.assertEqual(info_s["vfx_category"], "spatial_fold")

        explosion_preset = {"version": 3, "duration": 1.8, "scale_tier": "medium", "vfx_category": "impact_explosion", "layers": []}
        ok_e, probs_e, info_e = look_gate.check_contrast(frames, explosion_preset)
        self.assertFalse(ok_e, f"impact_explosion should still reject quiet contrast: {info_e}")
        self.assertTrue(any("0.28" in p for p in probs_e), probs_e)


if __name__ == "__main__":
    unittest.main()
