"""Tests for Creative Director v2 (kit/vfx/director.py) and parity-safe kit/vfx/animepass.py.

Verifies:
  1. SCALE_TIERS, ART_STYLES, GAMEPLAY_ROLES, and updated TECH_KEYS (no banned `erode`; modern v3.2+ keys present).
  2. `director.py coverage` reports scale_tiers, art_styles, gameplay_roles alongside all existing coverage keys.
  3. `director.py suggest` recommends concrete next (scale_tier, art_style, gameplay_role, unused_methods) combos
     prioritizing zero-count gaps.
  4. `director.py lint` enforces realistic_pbr guards (>= 40% Neon meshes or magic_circle_* textures) while keeping
     all existing assets/effects/*.json presets 100% clean.
  5. `animepass.py` produces 0 `erode` keys, sets `step`, `toon`, `outline` (preserving Glass), sets
     `art_style: "anime_sakuga"`, supports `--dissolve-tex`, and passes `parity_gate.check_preset` with 0 problems.

Run: python -m pytest kit/test/python/test_vfx_director_v2.py -q
"""

from __future__ import annotations

import glob
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DIRECTOR_PY = os.path.join(ROOT, "kit", "vfx", "director.py")
ANIMEPASS_PY = os.path.join(ROOT, "kit", "vfx", "animepass.py")
PARITY_PY = os.path.join(ROOT, "kit", "vfx", "parity_gate.py")


def _load_mod(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


director = _load_mod("vfx_director_v2", DIRECTOR_PY)
animepass = _load_mod("vfx_animepass", ANIMEPASS_PY)
parity_gate = _load_mod("vfx_parity_gate_check", PARITY_PY)


class TestDirectorV2TaxonomiesAndCoverage(unittest.TestCase):
    def test_taxonomies_and_modern_tech_keys(self):
        self.assertEqual(set(director.SCALE_TIERS.keys()), {"micro", "small", "medium", "large", "colossal"})
        self.assertEqual(
            set(director.ART_STYLES),
            {"realistic_pbr", "anime_sakuga", "sumi_ink", "scifi_holo", "avant_garde"},
        )
        self.assertEqual(
            set(director.GAMEPLAY_ROLES),
            {
                "parry",
                "muzzle",
                "melee_combo",
                "projectile",
                "mobility_dash",
                "shield_counter",
                "heal_buff",
                "aura_loop",
                "tactical_breach",
                "line_advance",
                "sky_barrage",
                "colossal_ultimate",
                "ambient_weather",
                "physics_sim",
            },
        )
        self.assertNotIn("erode", director.TECH_KEYS)
        for key in ("edgeFade", "povTilt", "groundLift", "impactMode", "yutapon", "flowbake", "fracture", "inkgrammar"):
            self.assertIn(key, director.TECH_KEYS)

    def test_coverage_cli_includes_existing_and_v2_taxonomies(self):
        proc = subprocess.run(
            [sys.executable, DIRECTOR_PY, "coverage"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(data["status"], "pass")
        for key in ("effects", "keys", "kinds", "mesh_shapes", "parts", "scale_tiers", "art_styles", "gameplay_roles"):
            self.assertIn(key, data)
        self.assertGreaterEqual(data["effects"], 13)
        self.assertEqual(set(data["scale_tiers"].keys()), set(director.SCALE_TIERS.keys()))
        self.assertEqual(set(data["art_styles"].keys()), set(director.ART_STYLES))
        self.assertEqual(set(data["gameplay_roles"].keys()), set(director.GAMEPLAY_ROLES))
        self.assertGreaterEqual(data["keys"]["split"], 1)
        self.assertGreaterEqual(data["keys"]["slash"], 1)

    def test_coverage_credits_split_and_slash_for_slash_split_impact_mode(self):
        tmp = tempfile.mkdtemp(prefix="director_cov_")
        old_effects = director.EFFECTS
        try:
            preset = {
                "version": 3,
                "duration": 1.2,
                "scale_tier": "small",
                "art_style": "anime_sakuga",
                "gameplay_role": "physics_sim",
                "layers": [
                    {"name": "cut", "kind": "impact", "at": 0.4, "life": 0.08, "impactMode": "slash_split"},
                ],
            }
            with open(os.path.join(tmp, "sample_slash_split.json"), "w", encoding="utf-8") as fh:
                json.dump(preset, fh)
            director.EFFECTS = tmp
            cov = director.coverage(quiet=True)
            self.assertEqual(cov["keys"]["impactMode"], 1)
            self.assertEqual(cov["keys"]["split"], 1)
            self.assertEqual(cov["keys"]["slash"], 1)
            self.assertEqual(cov["gameplay_roles"]["physics_sim"], 1)
            self.assertEqual(cov["gameplay_roles"]["ambient_weather"], 0)
        finally:
            director.EFFECTS = old_effects
            shutil.rmtree(tmp, ignore_errors=True)

    def test_suggest_cli_prioritizes_zero_count_gaps(self):
        proc = subprocess.run(
            [sys.executable, DIRECTOR_PY, "suggest", "--count", "4"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(data["status"], "pass")
        self.assertEqual(len(data["suggestions"]), 4)
        top = data["suggestions"][0]
        for field in ("scale_tier", "duration_range", "layer_range", "art_style", "gameplay_role", "unused_methods"):
            self.assertIn(field, top)
        if data["zero_scale_tiers"]:
            self.assertIn(top["scale_tier"], data["zero_scale_tiers"])
        if data["zero_art_styles"]:
            self.assertIn(top["art_style"], data["zero_art_styles"])
        if data["zero_gameplay_roles"]:
            self.assertIn(top["gameplay_role"], data["zero_gameplay_roles"])
            # All remaining zero-count roles (up to count) should be prioritized ahead of non-zero roles
            suggested_roles = [s["gameplay_role"] for s in data["suggestions"][: len(data["zero_gameplay_roles"])]]
            self.assertTrue(all(r in data["zero_gameplay_roles"] for r in suggested_roles), suggested_roles)


class TestDirectorV2RealisticPbrLint(unittest.TestCase):
    def test_realistic_pbr_flags_high_neon_share_and_magic_circles(self):
        bad_neon = {
            "version": 3,
            "art_style": "realistic_pbr",
            "layers": [
                {"name": "m1", "kind": "mesh", "shape": "ring", "material": "Neon", "texture": "glow", "surface": 1},
                {"name": "m2", "kind": "mesh", "shape": "ring", "material": "Neon", "texture": "glow", "surface": 1},
                {"name": "m3", "kind": "mesh", "shape": "disc", "material": "SmoothPlastic", "texture": "ground_scorch_fissure", "surface": 1},
            ],
        }
        findings = director.lint_realistic_pbr_style(bad_neon)
        self.assertTrue(any("Neon" in f for f in findings), findings)

        bad_circle = {
            "version": 3,
            "art_style": "realistic_pbr",
            "layers": [
                {"name": "seal", "kind": "mesh", "shape": "disc", "material": "SmoothPlastic", "texture": "magic_circle_celestial", "surface": 1},
            ],
        }
        findings2 = director.lint_realistic_pbr_style(bad_circle)
        self.assertTrue(any("magic_circle_celestial" in f for f in findings2), findings2)

        good_pbr = {
            "version": 3,
            "art_style": "realistic_pbr",
            "layers": [
                {"name": "blast_dome", "kind": "mesh", "shape": "dome", "material": "Glass"},
                {"name": "crater", "kind": "mesh", "shape": "disc", "material": "SmoothPlastic", "texture": "ground_scorch_fissure", "surface": 1},
                {"name": "smoke", "kind": "sprite", "texture": "sim_pyroclastic_smoke_fb", "count": 6, "lifetime": 1.0},
            ],
        }
        self.assertEqual(director.lint_realistic_pbr_style(good_pbr), [])

    def test_all_existing_effects_still_pass_director_lint(self):
        old_cwd = os.getcwd()
        os.chdir(ROOT)
        try:
            preset_paths = sorted(
                p for p in glob.glob(os.path.join(ROOT, "assets", "effects", "*.json")) if not os.path.basename(p).startswith("_")
            )
            self.assertGreaterEqual(len(preset_paths), 13)
            for path in preset_paths:
                p, found = director.lint_findings(path)
                self.assertIsNotNone(p, f"failed to load {path}")
                self.assertEqual(found, [], f"{os.path.basename(path)} unexpectedly broke director lint: {found}")
        finally:
            os.chdir(old_cwd)


class TestParitySafeAnimepass(unittest.TestCase):
    def test_animepass_emits_zero_erode_preserves_glass_and_passes_parity_gate(self):
        sample = {
            "version": 3,
            "tier": "simple",
            "duration": 1.6,
            "layers": [
                {
                    "name": "solid_arc",
                    "kind": "mesh",
                    "shape": "arc",
                    "material": "SmoothPlastic",
                    "texture": "blade_slash_streak",
                    "surface": 1,
                    "erode": [0.5, 1.0, 0.2],
                    "at": 0.1,
                    "life": 0.6,
                    "transparency": [[0, 0.0], [0.5, 0.0], [1, 1.0]],
                },
                {
                    "name": "refract_dome",
                    "kind": "mesh",
                    "shape": "dome",
                    "material": "Glass",
                    "at": 0.2,
                    "life": 0.5,
                    "transparency": [[0, 0.2], [1, 1.0]],
                },
                {
                    "name": "fade_cards",
                    "kind": "mesh",
                    "shape": "cards",
                    "material": "Neon",
                    "texture": "glow",
                    "surface": 1,
                    "uvScroll": [0.2, 0.0],
                    "at": 0.2,
                    "life": 0.8,
                    "transparency": [[0, 0.1], [0.4, 0.1], [1, 1.0]],
                },
                {
                    "name": "fade_sparks",
                    "kind": "sprite",
                    "texture": "spark",
                    "count": 12,
                    "at": 0.2,
                    "lifetime": [0.3, 0.5],
                    "transparency": [[0, 0.0], [0.5, 0.2], [1, 1.0]],
                },
            ],
        }
        out, stats = animepass.apply_anime_pass(sample, step=12, dissolve_tex="dissolve_smoke_curl_fb")
        self.assertEqual(out["art_style"], "anime_sakuga")
        self.assertEqual(stats["erode_removed"], 1)
        self.assertGreaterEqual(stats["stepped"], 3)
        self.assertEqual(stats["tooned"], 1)
        self.assertEqual(stats["outlined"], 1)
        self.assertEqual(stats["dissolved"], 2)

        # Zero banned erode anywhere in output
        self.assertNotIn('"erode"', json.dumps(out))
        solid = out["layers"][0]
        self.assertEqual(solid["step"], 12)
        self.assertTrue(solid["toon"])
        self.assertIsInstance(solid["outline"], list)
        # Glass untouched for toon/outline
        glass = out["layers"][1]
        self.assertNotIn("toon", glass)
        self.assertNotIn("outline", glass)
        # Cards swapped to baked dissolve flipbook with surface=1 and no uvScroll
        cards = out["layers"][2]
        self.assertEqual(cards["texture"], "dissolve_smoke_curl_fb")
        self.assertEqual(cards["surface"], 1)
        self.assertNotIn("uvScroll", cards)
        self.assertEqual(cards["flipbook"]["layout"], "4x4")
        # Parity gate: 0 problems, 0 warnings!
        chk = parity_gate.check_preset(out)
        self.assertEqual(chk["problems"], [], chk)
        self.assertEqual(chk["warnings"], [], chk)

    def test_animepass_cli_on_real_preset_passes_parity_gate(self):
        tmp = tempfile.mkdtemp(prefix="animepass_cli_")
        try:
            src_src = os.path.join(ROOT, "assets", "effects", "pulsar_star.json")
            dst_src = os.path.join(tmp, "pulsar_star.json")
            shutil.copyfile(src_src, dst_src)
            proc = subprocess.run(
                [
                    sys.executable,
                    ANIMEPASS_PY,
                    "pulsar_star",
                    "--as",
                    "pulsar_star_sakuga",
                    "--step",
                    "12",
                    "--dissolve-tex",
                    "dissolve_smoke_curl_fb",
                    "--effects",
                    tmp,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            verdict = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(verdict["status"], "pass")
            out_path = os.path.join(tmp, "pulsar_star_sakuga.json")
            out_preset = json.load(open(out_path, encoding="utf-8"))
            self.assertEqual(out_preset.get("art_style"), "anime_sakuga")
            self.assertNotIn('"erode"', json.dumps(out_preset))
            chk = parity_gate.check_preset(out_preset)
            self.assertEqual(chk["problems"], [], chk)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
