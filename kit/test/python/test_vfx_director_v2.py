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


class TestDirectorV4RulesAndCritique(unittest.TestCase):
    def test_director_v4_has_30_rules_and_all_new_lints_registered(self):
        rules_path = os.path.join(ROOT, "kit", "knowledge", "vault", "vfx", "director_rules.json")
        rules = json.load(open(rules_path, encoding="utf-8"))["rules"]
        self.assertEqual(len(rules), 30, f"Expected 30 rules in director_rules.json, got {len(rules)}")
        by_id = {r["id"]: r for r in rules}
        for rid, rtype in (
            ("light-palette-harmony", "light_palette_harmony"),
            ("actor-choreography-match", "actor_choreography_match"),
            ("cloth-peel-nonflat", "cloth_peel_nonflat"),
            ("prop-silhouette-craft", "prop_silhouette_craft"),
            ("dissolve-actor-anchor", "dissolve_actor_anchor"),
            ("anti-method-clutter", "anti_method_clutter"),
            ("no-flat-sticker-dissolve", "no_flat_sticker_dissolve"),
            ("visual-read-intent", "visual_read_intent"),
            ("banned-cliche-respected", "banned_cliche_respected"),
        ):
            self.assertIn(rid, by_id)
            self.assertEqual(by_id[rid]["type"], rtype)
            self.assertIn(rtype, director.LINTS)

    def test_v4_rules_catch_real_defects_and_pass_clean_cases(self):
        # 1. light-palette-harmony
        bad_light = {
            "version": 3,
            "vfx_category": "dissolve_stealth",
            "art_style": "anime_sakuga",
            "palette": {"indigo": [52, 20, 130], "violet": [130, 42, 210], "amber": [244, 148, 22]},
            "layers": [
                {"name": "cloak", "kind": "mesh", "shape": "cards", "color": "violet"},
                {"name": "shadow", "kind": "decal", "color": "indigo"},
                {"name": "orange_lamp", "kind": "light", "color": "amber", "brightness": 5.8},
            ],
        }
        good_light = json.loads(json.dumps(bad_light))
        good_light["layers"][2]["color"] = "violet"
        self.assertTrue(director.lint_light_palette_harmony(bad_light))
        self.assertEqual(director.lint_light_palette_harmony(good_light), [])

        # 2. actor-choreography-match
        bad_anim = {
            "version": 3,
            "vfx_category": "dissolve_stealth",
            "booth": {"stage": "combat"},
            "layers": [],
        }
        good_anim = {
            "version": 3,
            "vfx_category": "dissolve_stealth",
            "booth": {"stage": "combat", "actorAnim": "stealth_cloak"},
            "layers": [],
        }
        self.assertTrue(director.lint_actor_choreography_match(bad_anim))
        self.assertEqual(director.lint_actor_choreography_match(good_anim), [])

        # 3. cloth-peel-nonflat
        orig_seq = director._seq_doc
        try:
            import math as _m
            flat_pts = []
            curved_pts = []
            for r in range(6):
                v = r / 5.0
                for c in range(6):
                    x = -0.45 + 0.9 * (c / 5.0)
                    y = 0.1 + 0.55 * v
                    flat_pts.extend([x, y, 0.001])
                    curved_pts.extend([x, y, 0.30 * _m.cos(x * _m.pi / 0.45) + 0.14 * _m.sin(v * _m.pi * 2.0)])
            seqs = {
                "cloth_peel_flat": {"recipe": "cloth", "args": {"size": [9.0, 9.0]}, "frames": [flat_pts] * 8},
                "cloth_peel_curved": {"recipe": "cloth", "args": {"size": [9.0, 9.0]}, "frames": [curved_pts] * 8},
            }
            director._seq_doc = lambda k: seqs.get(k)
            bad_cloth = {
                "version": 3,
                "layers": [{"name": "peel", "kind": "mesh", "shape": "seq", "scale": 9.0, "params": {"seq": "cloth_peel_flat"}}],
            }
            good_cloth = {
                "version": 3,
                "layers": [{"name": "peel", "kind": "mesh", "shape": "seq", "scale": 9.0, "params": {"seq": "cloth_peel_curved"}}],
            }
            self.assertTrue(director.lint_cloth_peel_nonflat(bad_cloth))
            self.assertEqual(director.lint_cloth_peel_nonflat(good_cloth), [])
        finally:
            director._seq_doc = orig_seq

        # 4. prop-silhouette-craft
        bad_prop = {
            "version": 3,
            "vfx_category": "environmental",
            "layers": [
                {"name": "pedestal", "kind": "mesh", "shape": "tube", "material": "Metal", "params": {"segments": 16}},
                {"name": "bowl", "kind": "mesh", "shape": "cone", "material": "Metal", "params": {"segments": 16}},
            ],
        }
        good_prop = {
            "version": 3,
            "vfx_category": "environmental",
            "layers": [
                {"name": "censer", "kind": "mesh", "shape": "shell", "shell": "ornate_incense_censer", "material": "Metal"},
            ],
        }
        self.assertTrue(director.lint_prop_silhouette_craft(bad_prop))
        self.assertEqual(director.lint_prop_silhouette_craft(good_prop), [])

        # 5. dissolve-actor-anchor
        orig_spec = director.texture_spec
        try:
            director.texture_spec = lambda k: (
                {"recipe": "dissolve", "from": "plain", "dissolve": {"pattern": "dither", "mask": "silhouette"}}
                if k == "sil_dither"
                else None
            )
            bad_anchor = {
                "version": 3,
                "booth": {"stage": "combat"},
                "layers": [
                    {
                        "name": "double_head_sticker",
                        "kind": "mesh",
                        "shape": "cards",
                        "point": [0, 4.9, 0],
                        "texture": "sil_dither",
                        "params": {"height": 5.4},
                        "scale": 1.0,
                    }
                ],
            }
            good_anchor = {
                "version": 3,
                "booth": {"stage": "combat"},
                "layers": [
                    {
                        "name": "aligned_sil",
                        "kind": "mesh",
                        "shape": "cards",
                        "point": [0, 2.7, 0],
                        "texture": "sil_dither",
                        "params": {"height": 5.2},
                        "scale": 1.0,
                    }
                ],
            }
            self.assertTrue(director.lint_dissolve_actor_anchor(bad_anchor))
            self.assertEqual(director.lint_dissolve_actor_anchor(good_anchor), [])
        finally:
            director.texture_spec = orig_spec

    def test_critique_cli_scores_6_pillars_in_json_and_text_modes(self):
        tmp = tempfile.mkdtemp(prefix="director_critique_")
        try:
            clean = {
                "version": 3,
                "tier": "simple",
                "duration": 1.8,
                "vfx_category": "dissolve_stealth",
                "art_style": "anime_sakuga",
                "scale_tier": "small",
                "booth": {"stage": "combat", "actorAnim": "stealth_cloak"},
                "palette": {
                    "void": [20, 12, 38],
                    "indigo": [56, 24, 128],
                    "violet": [134, 52, 214],
                },
                "beats": {"anticipate": 0.1, "vanish": 0.65, "fade": 1.3},
                "layers": [
                    {
                        "name": "cloak_mesh",
                        "kind": "mesh",
                        "shape": "cards",
                        "material": "SmoothPlastic",
                        "texture": "woven_silk_drape",
                        "surface": 1,
                        "color": "violet",
                        "scale": [[0, [0.8, 0.9, 0.8]], [1, [1.1, 1.05, 1.1]]],
                        "transparency": [[0, 0.2], [1, 1.0]],
                    },
                    {
                        "name": "cloak_light",
                        "kind": "light",
                        "point": [0, 3.0, 0],
                        "color": "violet",
                        "brightness": [[0, 0.0], [0.5, 3.4], [1, 0.0]],
                    },
                ],
            }
            bad = json.loads(json.dumps(clean))
            del bad["booth"]["actorAnim"]
            bad["palette"]["amber_clash"] = [245, 145, 18]
            bad["layers"][1]["color"] = "amber_clash"
            bad["layers"][1]["brightness"] = 6.0

            clean_path = os.path.join(tmp, "clean_preset.json")
            bad_path = os.path.join(tmp, "bad_preset.json")
            json.dump(clean, open(clean_path, "w", encoding="utf-8"))
            json.dump(bad, open(bad_path, "w", encoding="utf-8"))

            proc_clean = subprocess.run(
                [sys.executable, DIRECTOR_PY, "critique", clean_path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc_clean.returncode, 0, proc_clean.stderr or proc_clean.stdout)
            res_clean = json.loads(proc_clean.stdout.strip().splitlines()[-1])
            expected_pillars = {
                "silhouette_craft",
                "color_light_harmony",
                "motion_pacing_arc",
                "material_shading",
                "actor_fx_integration",
                "method_authenticity",
            }
            self.assertEqual(set(res_clean["pillars"].keys()), expected_pillars)
            for val in res_clean["pillars"].values():
                self.assertGreaterEqual(val, 0)
                self.assertLessEqual(val, 100)
            self.assertIn(res_clean["grade"], ("S", "A", "B", "C", "D", "F"))
            self.assertGreaterEqual(res_clean["overall_score"], 90.0)
            self.assertIn("Creative Director v4 Critique", res_clean["text"])

            proc_bad = subprocess.run(
                [sys.executable, DIRECTOR_PY, "critique", bad_path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            res_bad = json.loads(proc_bad.stdout.strip().splitlines()[-1])
            self.assertLess(res_bad["overall_score"], res_clean["overall_score"])
            self.assertLess(res_bad["pillars"]["color_light_harmony"], 100)
            self.assertLess(res_bad["pillars"]["actor_fx_integration"], 100)
            self.assertTrue(res_bad["fixes"])

            proc_text = subprocess.run(
                [sys.executable, DIRECTOR_PY, "critique", clean_path, "--text"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc_text.returncode, 0, proc_text.stderr or proc_text.stdout)
            self.assertIn("silhouette_craft", proc_text.stdout)
            self.assertIn("Grade", proc_text.stdout)
            self.assertEqual(res_clean["technical_status"], "pass")
            self.assertEqual(res_clean["visual_verdict"], "requires_human_eye_test")
            self.assertIn("Technical gates passed — visual quality requires human eye test.", proc_text.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_clean_reset_restraint_rules_and_honest_verdict(self):
        # 1. anti-method-clutter catches >= 4 competing full-body focal overlays at origin within 0.5s
        cluttered = {
            "version": 3,
            "scale_tier": "small",
            "duration": 2.0,
            "layers": [
                {"name": "overlay_1", "kind": "mesh", "shape": "cards", "point": [0, 2.5, 0], "at": 0.4, "life": 0.8, "params": {"height": 4.0}, "scale": 1.0},
                {"name": "overlay_2", "kind": "mesh", "shape": "tube", "point": [0, 2.5, 0], "at": 0.5, "life": 0.8, "params": {"height": 5.0}, "scale": 1.0},
                {"name": "overlay_3", "kind": "mesh", "shape": "crown", "point": [0, 2.2, 0], "at": 0.55, "life": 0.8, "scale": 3.2},
                {"name": "overlay_4", "kind": "sprite", "point": [0, 2.6, 0], "at": 0.6, "life": 0.7, "size": 4.5, "flipbook": {"layout": "4x4", "mode": "OneShot"}},
            ],
        }
        focused = {
            "version": 3,
            "scale_tier": "small",
            "duration": 2.0,
            "layers": [
                {"name": "veil_3d", "kind": "mesh", "shape": "tube", "point": [0, 2.5, 0], "at": 0.3, "life": 1.0, "params": {"height": 5.0}, "scale": 1.0},
                {"name": "ground_pool", "kind": "mesh", "shape": "disc", "point": [0, 0.05, 0], "at": 0.0, "life": 1.8, "params": {"radius": 3.5}, "scale": 1.0},
                {"name": "wisps", "kind": "sprite", "point": [0, 2.2, 0], "at": 0.4, "life": 0.9, "size": 1.2, "count": 12},
            ],
        }
        self.assertTrue(director.lint_anti_method_clutter(cluttered))
        self.assertEqual(director.lint_anti_method_clutter(focused), [])

        # 2. no-flat-sticker-dissolve catches flat 2D dissolve_bayer_dither cards/sprites and allows 3D shader-eroded veils
        flat_sticker = {
            "version": 3,
            "booth": {"stage": "combat"},
            "layers": [
                {"name": "bayer_card", "kind": "mesh", "shape": "cards", "point": [0, 2.6, 0], "texture": "dissolve_bayer_dither", "surface": 1},
            ],
        }
        veil_3d = {
            "version": 3,
            "booth": {"stage": "combat"},
            "layers": [
                {
                    "name": "shadow_veil_3d",
                    "kind": "mesh",
                    "shape": "tube",
                    "point": [0, 2.6, 0],
                    "texture": "shader_erode_veil_fb",
                    "surface": 1,
                    "tipFade": 0.35,
                    "rootFade": 0.25,
                    "fresnelFade": 0.4,
                },
            ],
        }
        self.assertTrue(director.lint_no_flat_sticker_dissolve(flat_sticker))
        self.assertEqual(director.lint_no_flat_sticker_dissolve(veil_3d), [])

        # 3. visual-read-intent validates meta.visual_read >= 15 chars, shows prominently in critique/review, and passes parity_gate
        bad_vr = {"version": 3, "meta": {"visual_read": "too short"}, "layers": []}
        good_vr = {
            "version": 3,
            "tier": "simple",
            "duration": 1.8,
            "vfx_category": "dissolve_stealth",
            "art_style": "anime_sakuga",
            "scale_tier": "small",
            "meta": {"visual_read": "Fighter dissolves into a sleek 3D obsidian-violet shadow veil over a dark ink pool."},
            "booth": {"stage": "combat", "actorAnim": "stealth_cloak"},
            "palette": {"void": [20, 12, 38], "indigo": [56, 24, 128], "violet": [134, 52, 214]},
            "beats": {"pool": 0.1, "veil": 0.55, "resolve": 1.3},
            "layers": [
                {
                    "name": "shadow_veil_3d",
                    "kind": "mesh",
                    "shape": "tube",
                    "material": "SmoothPlastic",
                    "texture": "woven_silk_drape",
                    "surface": 1,
                    "tipFade": 0.35,
                    "rootFade": 0.25,
                    "fresnelFade": 0.4,
                    "color": "violet",
                    "scale": [[0, [0.9, 0.9, 0.9]], [1, [1.1, 1.05, 1.1]]],
                    "transparency": [[0, 0.2], [1, 1.0]],
                },
            ],
        }
        self.assertTrue(director.lint_visual_read_intent(bad_vr))
        self.assertEqual(director.lint_visual_read_intent(good_vr), [])
        self.assertEqual(parity_gate.check_preset(good_vr)["problems"], [])

        tmp = tempfile.mkdtemp(prefix="director_clean_reset_")
        try:
            p_path = os.path.join(tmp, "shadow_step.json")
            json.dump(good_vr, open(p_path, "w", encoding="utf-8"))
            proc_crit = subprocess.run(
                [sys.executable, DIRECTOR_PY, "critique", p_path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc_crit.returncode, 0, proc_crit.stderr or proc_crit.stdout)
            c_res = json.loads(proc_crit.stdout.strip().splitlines()[-1])
            self.assertEqual(c_res["technical_status"], "pass")
            self.assertEqual(c_res["visual_verdict"], "requires_human_eye_test")
            self.assertEqual(c_res["visual_read"], good_vr["meta"]["visual_read"])
            self.assertIn("Visual Read: Fighter dissolves into a sleek 3D obsidian-violet shadow veil", c_res["text"])
            self.assertIn("Technical gates passed — visual quality requires human eye test.", c_res["text"])

            proc_rev = subprocess.run(
                [sys.executable, DIRECTOR_PY, "review", "--v4", p_path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc_rev.returncode, 0, proc_rev.stderr or proc_rev.stdout)
            r_res = json.loads(proc_rev.stdout.strip().splitlines()[-1])
            self.assertEqual(r_res["technical_status"], "pass")
            self.assertEqual(r_res["visual_verdict"], "requires_human_eye_test")
            self.assertEqual(r_res["visual_read"], good_vr["meta"]["visual_read"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestCleanResetFamiliesAndRecipes(unittest.TestCase):
    def test_all_9_clean_reset_recipe_builders_are_restrained_and_director_clean(self):
        recipes_mod = _load_mod("vfx_recipes_clean_reset", os.path.join(ROOT, "kit", "vfx", "recipes.py"))
        expected_builders = (
            ("shader_looks", "shader_phase_veil"),
            ("water_liquid", "ocean_wave_arc"),
            ("mesh_silhouettes", "sculpted_vortex_lance"),
            ("anime_sakuga", "sakuga_ink_slash"),
            ("trails_character", "blade_combo_trail"),
            ("physics_daylight_pbr", "daylight_kinetic_shatter"),
            ("shield_parry", "aegis_hex_shield"),
            ("healing_support", "lotus_heal_sanctuary"),
            ("ice_crystallization", "glacial_spire_freeze"),
        )
        self.assertEqual(set(recipes_mod.CLEAN_RESET_FAMILY_BUILDERS.keys()), {fid for fid, _ in expected_builders})

        tmp = tempfile.mkdtemp(prefix="recipes_clean_reset_")
        try:
            for fid, fn_name in expected_builders:
                fn = getattr(recipes_mod, fn_name)
                preset = fn()
                self.assertEqual(preset["version"], 3)
                self.assertLessEqual(len(preset["layers"]), 22, f"{fn_name} exceeded 22 layers")
                self.assertGreaterEqual(len(preset["layers"]), 4, f"{fn_name} too sparse")
                self.assertEqual(preset["meta"]["clean_reset_family"], fid)
                self.assertGreaterEqual(len(preset["meta"]["visual_read"]), 15)
                self.assertNotIn('"erode"', json.dumps(preset))

                # Every textured mesh carries surface: 1
                for l in preset["layers"]:
                    if l.get("kind") == "mesh" and l.get("texture"):
                        self.assertEqual(l.get("surface"), 1, f"{fn_name}.{l.get('name')} missing surface: 1")

                # layers_only=True returns exact layer list
                layers_only = fn(layers_only=True)
                self.assertIsInstance(layers_only, list)
                self.assertEqual(len(layers_only), len(preset["layers"]))

                # Zero Director v4 hard or v4_warn findings!
                p_path = os.path.join(tmp, f"{fn_name}.json")
                with open(p_path, "w", encoding="utf-8") as fh:
                    json.dump(preset, fh)
                _p, hard, v4_warn = director.lint_all(p_path)
                self.assertEqual(hard, [], f"{fn_name} failed hard lint: {hard}")
                self.assertEqual(v4_warn, [], f"{fn_name} failed v4 lint: {v4_warn}")

                # Zero parity_gate problems/warnings (ignoring targetAnim if parity_spec is updated concurrently)
                chk = parity_gate.check_preset(preset)
                self.assertEqual(chk["problems"], [], f"{fn_name} failed parity_gate: {chk}")
                self.assertEqual(chk["warnings"], [], f"{fn_name} had parity_gate warnings: {chk}")

            # Verify duel targetAnim defaults on Shield & Ice builders
            aegis = recipes_mod.aegis_hex_shield()
            self.assertEqual(aegis["booth"]["stage"], "duel")
            self.assertEqual(aegis["booth"]["targetAnim"], "guard_brace")
            self.assertEqual(len(aegis["booth"]["targetAnimTimes"]), 4)
            frost = recipes_mod.glacial_spire_freeze()
            self.assertEqual(frost["booth"]["stage"], "duel")
            self.assertEqual(frost["booth"]["targetAnim"], "hit_stagger")
            self.assertEqual(len(frost["booth"]["targetAnimTimes"]), 4)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_director_families_cli_and_suggest_integration(self):
        proc = subprocess.run(
            [sys.executable, DIRECTOR_PY, "families"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(data["status"], "pass")
        self.assertEqual(data["total_families"], 9)
        by_id = {f["id"]: f for f in data["families"]}
        for fid in (
            "shader_looks",
            "water_liquid",
            "mesh_silhouettes",
            "anime_sakuga",
            "trails_character",
            "physics_daylight_pbr",
            "shield_parry",
            "healing_support",
            "ice_crystallization",
        ):
            self.assertIn(fid, by_id)
            self.assertTrue(by_id[fid]["recipe_builder"])
            self.assertTrue(by_id[fid]["bakers"])
        # Core 6 families already have restrained showcases in assets/effects/
        for fid in ("shader_looks", "water_liquid", "mesh_silhouettes", "anime_sakuga", "trails_character", "physics_daylight_pbr"):
            self.assertEqual(by_id[fid]["status"], "covered", by_id[fid])
            self.assertTrue(by_id[fid]["restrained_showcases"], by_id[fid])

        # Verify suggest also surfaces clean_reset_families & missing_restrained_families
        proc_s = subprocess.run(
            [sys.executable, DIRECTOR_PY, "suggest", "--count", "3"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc_s.returncode, 0, proc_s.stderr or proc_s.stdout)
        s_data = json.loads(proc_s.stdout.strip().splitlines()[-1])
        self.assertIn("clean_reset_families", s_data)
        self.assertIn("missing_restrained_families", s_data)
        self.assertEqual(len(s_data["clean_reset_families"]), 9)


class TestUniquenessOverhaulOriginalityAndBans(unittest.TestCase):
    def test_originality_detects_template_fatigue_and_concept_outputs_6_orthogonal_axes(self):
        # Synthetic portfolio where 4/5 presets repeat ground_up|decal+center_shell+sparks|standard_arc
        tmp = tempfile.mkdtemp(prefix="director_orig_")
        old_effects = director.EFFECTS
        try:
            rpg_tpl = {
                "version": 3,
                "duration": 2.0,
                "layers": [
                    {"name": "ground_seal", "kind": "decal", "point": [0, 0.04, 0], "texture": "heal_botanical_decal"},
                    {"name": "center_veil", "kind": "mesh", "shape": "tube", "point": [0, 2.5, 0], "texture": "heal_ribbon_flow", "surface": 1},
                    {"name": "glow_sparks", "kind": "sprite", "point": [0, 2.0, 0], "texture": "ember_spark_soft", "lightEmission": 0.9, "size": 0.3},
                ],
            }
            for i in range(4):
                json.dump(rpg_tpl, open(os.path.join(tmp, f"rpg_clone_{i}.json"), "w", encoding="utf-8"))
            glitch_unique = {
                "version": 3,
                "duration": 1.6,
                "meta": {
                    "uniqueness_brief": {
                        "metaphor": "vhs_rgb_reality_tear",
                        "spatial_origin": "screen_glitch",
                        "rhythm_mode": "digital_glitch",
                        "value_strategy": "rgb_chromatic",
                        "banned_cliches": ["no_ground_decal", "no_center_shell"],
                    }
                },
                "layers": [
                    {"name": "rgb_bar", "kind": "mesh", "shape": "cards", "point": [3.5, 2.6, -2.0], "texture": "glitch_rgb_slice_fb", "surface": 1},
                ],
            }
            json.dump(glitch_unique, open(os.path.join(tmp, "vhs_tear.json"), "w", encoding="utf-8"))

            director.EFFECTS = tmp
            orig = director.originality(quiet=True)
            self.assertEqual(orig["total_presets"], 5)
            self.assertEqual(orig["distinct_signatures"], 2)
            self.assertTrue(orig["template_fatigue"])
            self.assertAlmostEqual(orig["most_common_template_share"], 0.8, places=2)
            self.assertEqual(orig["most_common_template"], "ground_up|decal+center_shell+sparks|standard_arc")
            self.assertNotIn("ground_up", orig["underexplored_origins"][:2])

            brief_res = director.concept(seed=42, quiet=True)
            brief = brief_res["brief"]
            for axis in ("metaphor", "spatial_origin", "rhythm_mode", "value_strategy", "motion_physics", "banned_cliches"):
                self.assertIn(axis, brief)
                self.assertTrue(brief[axis], f"empty axis {axis}")
            self.assertNotEqual(brief["spatial_origin"], "ground_up")
            self.assertIn("no_ground_decal", brief["banned_cliches"])
        finally:
            director.EFFECTS = old_effects
            shutil.rmtree(tmp, ignore_errors=True)

        # CLI smoke test on real portfolio
        proc_o = subprocess.run(
            [sys.executable, DIRECTOR_PY, "originality"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc_o.returncode, 0, proc_o.stderr or proc_o.stdout)
        odata = json.loads(proc_o.stdout.strip().splitlines()[-1])
        self.assertGreaterEqual(odata["total_presets"], 50)
        self.assertIn("most_common_template_share", odata)
        self.assertIn("underexplored_origins", odata)

        proc_c = subprocess.run(
            [sys.executable, DIRECTOR_PY, "concept", "--seed", "7"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc_c.returncode, 0, proc_c.stderr or proc_c.stdout)
        cdata = json.loads(proc_c.stdout.strip().splitlines()[-1])
        self.assertEqual(len(cdata["brief"]), 6)

    def test_banned_cliche_respected_blocks_violations_and_displays_in_critique(self):
        violating = {
            "version": 3,
            "tier": "simple",
            "duration": 1.8,
            "vfx_category": "mesh_aura",
            "art_style": "avant_garde",
            "scale_tier": "small",
            "meta": {
                "visual_read": "Overhead puppet strings yank the target upward with zero ground decals or neon.",
                "uniqueness_brief": {
                    "metaphor": "marionette_sky_strings",
                    "spatial_origin": "top_down_sky",
                    "rhythm_mode": "multi_pulse",
                    "value_strategy": "matte_physical",
                    "banned_cliches": ["no_ground_decal", "no_center_shell", "no_neon", "no_glow_sparks"],
                },
            },
            "palette": {"crimson": [180, 32, 48], "silver": [210, 215, 224], "charcoal": [24, 24, 30]},
            "layers": [
                {"name": "bad_decal", "kind": "decal", "point": [0, 0.04, 0], "texture": "dust"},
                {"name": "bad_shell", "kind": "mesh", "shape": "tube", "material": "Neon", "point": [0, 2.5, 0], "texture": "glow", "surface": 1},
                {"name": "bad_sparks", "kind": "sprite", "point": [0, 2.0, 0], "texture": "ember_spark_soft", "lightEmission": 0.9, "size": 0.3},
            ],
        }
        hits = director.lint_banned_cliche_respected(violating)
        self.assertTrue(any("no_ground_decal" in h for h in hits), hits)
        self.assertTrue(any("no_center_shell" in h for h in hits), hits)
        self.assertTrue(any("no_neon" in h for h in hits), hits)
        self.assertTrue(any("no_glow_sparks" in h for h in hits), hits)

        clean = {
            "version": 3,
            "tier": "simple",
            "duration": 1.8,
            "vfx_category": "mesh_aura",
            "art_style": "avant_garde",
            "scale_tier": "small",
            "meta": violating["meta"],
            "palette": violating["palette"],
            "beats": {"drop": 0.1, "yank": 0.5, "snap": 1.4},
            "layers": [
                {
                    "name": "sky_thread",
                    "kind": "beam",
                    "from": [0.0, 14.0, -10.0],
                    "to": [0.0, 3.5, -10.0],
                    "width": [[0, 0.08], [1, 0.04]],
                    "color": "crimson",
                }
            ],
        }
        self.assertEqual(director.lint_banned_cliche_respected(clean), [])

        tmp = tempfile.mkdtemp(prefix="director_banned_")
        try:
            bad_p = os.path.join(tmp, "bad_cliche.json")
            good_p = os.path.join(tmp, "good_cliche.json")
            json.dump(violating, open(bad_p, "w", encoding="utf-8"))
            json.dump(clean, open(good_p, "w", encoding="utf-8"))

            # Strictly blocks in default lint_findings (severity == "error") AND review --v4
            _, found_bad = director.lint_findings(bad_p)
            self.assertTrue(any(f["rule"] == "banned-cliche-respected" for f in found_bad), found_bad)

            proc_crit = subprocess.run(
                [sys.executable, DIRECTOR_PY, "critique", good_p, "--text"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertIn("Uniqueness Brief: metaphor=marionette_sky_strings", proc_crit.stdout)
            self.assertIn("no_ground_decal", proc_crit.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_rule31_animation_craft_alive_advisory_and_living_pass(self):
        rules = director.load_rules()
        self.assertGreaterEqual(len(rules), 31)
        r31 = next((r for r in rules if r.get("id") == "animation-craft-alive"), None)
        self.assertIsNotNone(r31)
        self.assertEqual(r31.get("severity"), "warning")

        rigid_statue = {
            "version": 3,
            "tier": "simple",
            "duration": 2.0,
            "layers": [
                {
                    "name": "hero_a",
                    "kind": "mesh",
                    "shape": "ring",
                    "material": "SmoothPlastic",
                    "texture": "kintsugi_gold_veins",
                    "surface": 1,
                    "at": 0.0,
                    "life": 1.8,
                    "scale": [[0, 1.0], [1, 1.4]],
                    "rotate": [0, 0, 0],
                },
                {
                    "name": "hero_b",
                    "kind": "beam",
                    "at": 0.0,
                    "life": 1.8,
                    "from": [0, 1, 0],
                    "to": [0, 5, 0],
                    "width": [[0, 0.2], [1, 0.1]],
                },
            ],
        }
        hits_rigid = director.lint_animation_craft_alive(rigid_statue)
        self.assertEqual(len(hits_rigid), 3, hits_rigid)

        living_preset = {
            "version": 3,
            "tier": "simple",
            "duration": 2.4,
            "layers": [
                {
                    "name": "living_core",
                    "kind": "mesh",
                    "shape": "seq",
                    "material": "SmoothPlastic",
                    "texture": "kintsugi_gold_veins",
                    "surface": 1,
                    "at": 0.05,
                    "life": 2.1,
                    "scale": [[0, 0.2, "expoOut"], [0.45, 1.15, "backOut"], [1, 0.0, "cubicIn"]],
                    "rotate": [[0, [0, 0, 0], "cubicOut"], [1, [0, 120, 0]]],
                },
                {
                    "name": "dynamic_tendril",
                    "kind": "beam",
                    "at": 0.28,
                    "life": 1.7,
                    "from": [0, 2, 0],
                    "to": [2, 5, 0],
                    "curve": [[0, [0.4, -0.4], "quadOut"], [1, [1.8, -1.2]]],
                    "width": [[0, 0.12, "expoOut"], [1, 0.02]],
                },
            ],
        }
        self.assertEqual(director.lint_animation_craft_alive(living_preset), [])

        tmp = tempfile.mkdtemp(prefix="director_r31_")
        try:
            rigid_p = os.path.join(tmp, "rigid_statue.json")
            living_p = os.path.join(tmp, "living_motion.json")
            json.dump(rigid_statue, open(rigid_p, "w", encoding="utf-8"))
            json.dump(living_preset, open(living_p, "w", encoding="utf-8"))

            # Non-blocking on legacy/rigid presets: status stays 'pass', warnings carry Rule #31 advisories
            proc_rigid = subprocess.run(
                [sys.executable, DIRECTOR_PY, "lint", rigid_p],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc_rigid.returncode, 0, proc_rigid.stderr or proc_rigid.stdout)
            res_rigid = json.loads(proc_rigid.stdout.strip().splitlines()[-1])
            self.assertEqual(res_rigid["status"], "pass", res_rigid)
            self.assertEqual(res_rigid["rules_checked"], 35)
            self.assertTrue(any(w["rule"] == "animation-craft-alive" for w in res_rigid.get("warnings") or []), res_rigid)

            # Living preset passes 33/33 with 0 warnings!
            proc_living = subprocess.run(
                [sys.executable, DIRECTOR_PY, "lint", living_p],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc_living.returncode, 0, proc_living.stderr or proc_living.stdout)
            res_living = json.loads(proc_living.stdout.strip().splitlines()[-1])
            self.assertEqual(res_living["status"], "pass", res_living)
            self.assertEqual(res_living["rules_checked"], 35)
            self.assertEqual(res_living.get("warnings"), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_v4_complex_tier_and_rule32_multi_act_hierarchy_craft(self):
        rules = director.load_rules()
        self.assertEqual(len(rules), 35)
        r32 = next((r for r in rules if r.get("id") == "multi-act-hierarchy-craft"), None)
        self.assertIsNotNone(r32)
        self.assertEqual(r32.get("severity"), "warning")

        # Non-complex presets are untouched by Rule #32
        self.assertEqual(director.lint_multi_act_hierarchy_craft({"version": 3, "tier": "simple", "layers": []}), [])

        # Complex tier allows up to 44 curated layers + parented/chain children in anti-method-clutter
        complex_good = {
            "version": 3,
            "tier": "complex",
            "scale_tier": "medium",
            "duration": 4.0,
            "beats": {"act1_onset": 0.0, "act2_coil": 1.0, "act3_climax": 2.1, "act4_resolve": 3.2},
            "layers": [
                {
                    "name": "leviathan_head",
                    "kind": "mesh",
                    "shell": "leviathan_dragon_head",
                    "material": "SmoothPlastic",
                    "texture": "leviathan_scales_gold",
                    "surface": 1,
                    "at": 0.05,
                    "life": 3.6,
                    "scale": [[0, 0.3, "expoOut"], [0.5, 1.4, "backOut"], [1, 0.0, "cubicIn"]],
                    "spline": {"points": [[0, 2, 0], [4, 5, 2], [-3, 7, -2], [0, 4, 0]]},
                    "chain": {"count": 8, "lag": 0.07},
                },
                *[
                    {
                        "name": f"leviathan_head.seg{i}",
                        "kind": "mesh",
                        "shell": "leviathan_spine_seg",
                        "material": "SmoothPlastic",
                        "texture": "leviathan_scales_gold",
                        "surface": 1,
                        "at": 0.05 + i * 0.07,
                        "life": 3.2,
                        "scale": 3.0,
                    }
                    for i in range(1, 9)
                ],
                {
                    "name": "head_eye_glow",
                    "kind": "light",
                    "parent": "leviathan_head",
                    "at": 0.9,
                    "life": 2.4,
                    "brightness": 3.0,
                },
                {
                    "name": "whisker_trail",
                    "kind": "trail",
                    "target": "#leviathan_head",
                    "at": 1.8,
                    "life": 1.8,
                },
                {
                    "name": "resolve_beam",
                    "kind": "beam",
                    "from": "#leviathan_head",
                    "to": [0, 1.0, 0],
                    "at": 2.9,
                    "life": 0.9,
                    "curve": [[0, [0.5, -0.5], "expoOut"], [1, [0.0, 0.0]]],
                    "width": [[0, 0.2, "expoOut"], [1, 0.0]],
                },
            ],
        }
        self.assertEqual(director.lint_anti_method_clutter(complex_good), [])
        self.assertEqual(director.lint_multi_act_hierarchy_craft(complex_good), [])

        # Complex tier exceeding 44 curated layers is caught by anti-method-clutter
        too_many = {
            "version": 3,
            "tier": "complex",
            "duration": 4.0,
            "layers": [{"name": f"layer_{i}", "kind": "light", "at": 0.0, "life": 1.0} for i in range(46)],
        }
        clutter_hits = director.lint_anti_method_clutter(too_many)
        self.assertTrue(any("46 curated layers" in h for h in clutter_hits), clutter_hits)

        # Flat single-act complex preset triggers all 3 Rule #32 advisory findings
        complex_flat = {
            "version": 3,
            "tier": "complex",
            "duration": 4.0,
            "beats": {"only_act": 0.0},
            "layers": [
                {"name": "plain_a", "kind": "mesh", "shape": "ring", "at": 0.0, "life": 2.0, "scale": 1.0},
                {"name": "plain_b", "kind": "mesh", "shape": "ring", "at": 0.1, "life": 2.0, "scale": 1.2},
            ],
        }
        r32_hits = director.lint_multi_act_hierarchy_craft(complex_flat)
        self.assertEqual(len(r32_hits), 3, r32_hits)

    def test_v45_motion_plan_archetypes_and_rule33_causal_story_coherence(self):
        rules = director.load_rules()
        self.assertEqual(len(rules), 35)
        r33 = next((r for r in rules if r.get("id") == "causal-story-coherence"), None)
        self.assertIsNotNone(r33)
        self.assertEqual(r33.get("severity"), "warning")

        # 6 distinct Choreographic Motion Archetypes via CLI & API
        self.assertEqual(len(director.MOTION_ARCHETYPES), 6)
        proc_list = subprocess.run(
            [sys.executable, DIRECTOR_PY, "motion-plan", "--list"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc_list.returncode, 0, proc_list.stderr or proc_list.stdout)
        ldata = json.loads(proc_list.stdout.strip().splitlines()[-1])
        self.assertEqual(ldata["count"], 6)

        proc_arch = subprocess.run(
            [sys.executable, DIRECTOR_PY, "motion-plan", "--archetype", "predator_strike_recoil"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc_arch.returncode, 0, proc_arch.stderr or proc_arch.stdout)
        adata = json.loads(proc_arch.stdout.strip().splitlines()[-1])
        self.assertEqual(adata["archetype"], "predator_strike_recoil")
        self.assertEqual(len(adata["storyboard"]), 4)
        for act in adata["storyboard"]:
            for k in ("cause", "motion_intent", "focal_subject"):
                self.assertTrue(act.get(k), act)

        # Rule #33 returns [] on non-complex presets
        self.assertEqual(director.lint_causal_story_coherence({"version": 3, "tier": "simple", "layers": []}), [])

        # Missing storyboard + unmotivated orphan stationary hero prop flagged on complex tier
        bad_complex = {
            "version": 3,
            "tier": "complex",
            "duration": 4.0,
            "layers": [
                {"name": "orphan_totem_statue", "kind": "mesh", "shell": "orrery_armillary_rings", "scale": 3.0, "rotate": [0, 0, 0]},
            ],
        }
        r33_bad = director.lint_causal_story_coherence(bad_complex)
        self.assertTrue(any("meta.storyboard" in m for m in r33_bad), r33_bad)
        self.assertTrue(any("orphan_totem_statue" in m for m in r33_bad), r33_bad)

        # Clean complex preset with 4-act storyboard and motivated animated hero passes with 0 findings
        good_complex = {
            "version": 3,
            "tier": "complex",
            "duration": 4.2,
            "meta": {"storyboard": adata["storyboard"]},
            "layers": [
                {
                    "name": "leviathan_head",
                    "kind": "mesh",
                    "shell": "leviathan_dragon_head",
                    "scale": 2.4,
                    "move": [[0, [0, 2, 0], "expoOut"], [1, [0, 5, -4]]],
                    "rotate": [[0, [0, 0, 0], "quadOut"], [1, [15, 90, 0]]],
                },
                {"name": "head_trail", "kind": "trail", "target": "#leviathan_head"},
            ],
        }
        self.assertEqual(director.lint_causal_story_coherence(good_complex), [])

    def test_v50_rules_34_shader_flow_and_35_secondary_motion(self):
        rules = director.load_rules()
        self.assertEqual(len(rules), 35)
        r34 = next((r for r in rules if r.get("id") == "shader-flow-and-depth"), None)
        r35 = next((r for r in rules if r.get("id") == "secondary-motion-and-smear"), None)
        self.assertIsNotNone(r34)
        self.assertIsNotNone(r35)
        self.assertEqual(r34.get("severity"), "warning")
        self.assertEqual(r35.get("severity"), "warning")

        # Legacy pre-v5 complex presets stay 100% unaffected (0 findings from Rules #34 and #35)
        legacy_complex = {
            "version": 3,
            "tier": "complex",
            "duration": 4.0,
            "layers": [{"name": "old_mesh", "kind": "mesh", "shape": "ring", "at": 0.0, "life": 2.0}],
        }
        self.assertEqual(director.lint_shader_flow_and_depth(legacy_complex), [])
        self.assertEqual(director.lint_secondary_motion_and_smear(legacy_complex), [])

        # v5 complex preset missing shader/depth and secondary/smear triggers Rules #34 and #35
        bare_v5 = {
            "version": 3,
            "tier": "complex",
            "duration": 4.0,
            "meta": {"v5": True},
            "layers": [{"name": "flat_card", "kind": "mesh", "shape": "disc", "at": 0.0, "life": 2.0}],
        }
        r34_bad = director.lint_shader_flow_and_depth(bare_v5)
        r35_bad = director.lint_secondary_motion_and_smear(bare_v5)
        self.assertEqual(len(r34_bad), 2, r34_bad)
        self.assertEqual(len(r35_bad), 2, r35_bad)

        # Complete v5 complex preset passes both Rule #34 and Rule #35 with 0 findings
        good_v5 = {
            "version": 3,
            "tier": "complex",
            "duration": 4.2,
            "meta": {"v5": True},
            "layers": [
                {
                    "name": "hero_chain",
                    "kind": "mesh",
                    "shape": "links",
                    "shell": "chain_link_forged",
                    "uvDistort": {"map": "flow_curl_seamless", "strength": 0.08},
                    "depthFade": 1.2,
                    "spring": {"freq": 5.0, "damp": 0.45},
                },
                {
                    "name": "spark_burst",
                    "kind": "swarm",
                    "orientVelocity": True,
                    "stretch": 3.5,
                    "texture": "anisotropic_spark_streak",
                },
            ],
        }
        self.assertEqual(director.lint_shader_flow_and_depth(good_v5), [])
        self.assertEqual(director.lint_secondary_motion_and_smear(good_v5), [])


if __name__ == "__main__":
    unittest.main()
