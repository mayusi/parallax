"""Unit tests for kit/vfx/recipes.py and 2-frame impactMode parity."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "vfx"))

import parity_gate as PG  # noqa: E402
import recipes as R  # noqa: E402

IMPACT_JS = os.path.join(ROOT, "kit", "vfx", "player", "layers", "impact.js")
POST_JS = os.path.join(ROOT, "kit", "vfx", "player", "post.js")


class TestVfxRecipes(unittest.TestCase):
    def _assert_zero_parity_issues(self, layers):
        self.assertIsInstance(layers, list)
        self.assertGreater(len(layers), 0)
        res = PG.check_preset({"version": 3, "duration": 4.0, "layers": layers})
        self.assertEqual(res["problems"], [], res)
        self.assertEqual(res["warnings"], [], res)

    def test_normalize_color(self):
        self.assertEqual(R.normalize_color("#FF2E63"), [255, 46, 99])
        self.assertEqual(R.normalize_color("#0f8"), [0, 255, 136])
        self.assertEqual(R.normalize_color((10, 20, 30)), [10, 20, 30])
        self.assertEqual(R.normalize_color("plasma"), "plasma")
        self.assertEqual(R.normalize_color([[0.0, "#fff"], [1.0, "#000"]]), [[0.0, [255, 255, 255]], [1.0, [0, 0, 0]]])
        with self.assertRaises(ValueError):
            R.normalize_color("#12345")

    def test_magic_circle_tier_with_and_without_pillar(self):
        basic = R.magic_circle_tier("circle_lo", "magic_circle_arcane", 0.2, 10.0, 0.0, 1.4, "#5CE1FF", spin=45.0)
        self.assertEqual(len(basic), 2)
        self._assert_zero_parity_issues(basic)
        self.assertEqual(basic[0]["surface"], 1)
        self.assertIn("edgeFade", basic[0])

        with_pillar = R.magic_circle_tier(
            "circle_hi", "magic_circle_arcane", 0.3, 12.0, 0.1, 1.6, "#8F5CFF",
            pillar_tex="magic_rune_pillar_band", pillar_height=14.0,
        )
        self.assertEqual(len(with_pillar), 3)
        self.assertEqual(with_pillar[2]["surface"], 1)
        self._assert_zero_parity_issues(with_pillar)

    def test_slash_arc_hit(self):
        layers = R.slash_arc_hit(
            "slash_1", "slash_crescent", "blade_slash_streak",
            at=0.8, life=0.45, scale=[14.0, 14.0, 14.0], rot=[15, 35, -18], color="#FF1E56",
        )
        self.assertEqual(len(layers), 3)
        self.assertEqual(layers[0]["surface"], 1)
        self.assertGreater(layers[0]["povTilt"], 0.0)
        self.assertGreater(layers[0]["edgeFade"], 0.0)
        self.assertEqual(layers[2]["orientation"], "VelocityParallel")
        self._assert_zero_parity_issues(layers)

    def test_advancing_ground_line(self):
        layers = R.advancing_ground_line(
            "glacier", "crystal_spire_cluster", "crystal_ice_facet",
            start_z=2.0, end_z=-26.0, count=5, start_at=0.4, step_dt=0.09, scale=[3.2, 6.5, 3.2],
            color="#6CEBFF", burst_tex="dissolve_ice_shatter_fb",
        )
        self.assertEqual(len(layers), 15)
        self.assertEqual(layers[0]["point"][2], 2.0)
        self.assertEqual(layers[-3]["point"][2], -26.0)
        self._assert_zero_parity_issues(layers)

    def test_sky_drop_barrage(self):
        layers = R.sky_drop_barrage(
            "meteor_rain", "meteor_boulder", None,
            count=4, radius=14.0, drop_height=24.0, start_at=0.5, step_dt=0.14, color="#FF6A00",
        )
        self.assertEqual(len(layers), 12)
        self.assertIn("move", layers[1])
        # Under rotate.x = 180, local +Y points downward, so start move must be -drop_height to fall from sky
        self.assertEqual(layers[1]["move"][0][1][1], -24.0)
        self.assertEqual(layers[1]["move"][1][1][1], 0.0)
        self.assertTrue(bool(layers[2].get("texture")))
        self.assertEqual(layers[2].get("surface"), 1)
        self._assert_zero_parity_issues(layers)

    def test_homing_missile_fan(self):
        layers = R.homing_missile_fan(
            "seeker", count=4, start_pos=[0.0, 6.0, 10.0], target_pos=[0.0, 3.5, -14.0],
            spread_x=16.0, arc_y=8.0, start_at=0.6, travel_s=0.5, color="#00E5FF",
        )
        self.assertEqual(len(layers), 12)
        self.assertEqual(layers[1]["kind"], "beam")
        self.assertEqual(layers[2]["shape"], "cards")
        self.assertEqual(layers[2]["surface"], 1)
        self._assert_zero_parity_issues(layers)

    def test_impact_choreo_beat_all_modes(self):
        for mode in ("bw_ink", "invert", "flash"):
            layers = R.impact_choreo_beat(f"hit_{mode}", at=1.2, mode=mode, color="#FFFFFF", shake=1.35)
            self.assertEqual(len(layers), 5)
            self.assertEqual(layers[0]["impactMode"], mode)
            self.assertLessEqual(layers[0]["life"], 0.085)
            self._assert_zero_parity_issues(layers)
        with self.assertRaises(ValueError):
            R.impact_choreo_beat("hit_bad", at=1.0, mode="sepia")

    def test_floating_rubble_ring_and_dissolve_burst_cards(self):
        rubble = R.floating_rubble_ring("caldera", at=1.0, life=1.8, radius=12.0, count=10)
        self.assertEqual(len(rubble), 4)
        self.assertEqual(rubble[3]["orientation"], "FacingCameraWorldUp")
        self.assertGreater(rubble[3]["groundLift"], 0.0)
        self._assert_zero_parity_issues(rubble)

        cards = R.dissolve_burst_cards("flame_burst", "dissolve_fire_lick_fb", at=1.2, life=0.6, pos=[0, 4, 0], scale=10.0, color="#FF6A00")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["shape"], "cards")
        self.assertEqual(cards[0]["surface"], 1)
        self.assertNotIn("erode", cards[0])
        self._assert_zero_parity_issues(cards)

    def test_composed_multi_recipe_preset_passes_strict_parity(self):
        layers = []
        layers += R.magic_circle_tier("c1", "magic_circle_arcane", 0.2, 11.0, 0.0, 1.5, "#6CEBFF", pillar_tex="magic_rune_pillar_band")
        layers += R.slash_arc_hit("s1", "slash_crescent", "blade_slash_streak", 0.7, 0.45, 13.0, [0, 30, 15], "#FF1E56")
        layers += R.advancing_ground_line("g1", "crystal_spire_cluster", "crystal_ice_facet", 0.0, -18.0, 4, 1.0, 0.08, [2.5, 5.0, 2.5], "#6CEBFF")
        layers += R.sky_drop_barrage("d1", "meteor_boulder", None, 3, 12.0, 20.0, 1.4, 0.12, "#FF6A00")
        layers += R.homing_missile_fan("m1", 3, [0, 5, 8], [0, 3, -12], 12.0, 6.0, 1.7, 0.45, "#00E5FF")
        layers += R.impact_choreo_beat("imp", 2.15, mode="bw_ink", color="#FFFFFF", shake=1.4)
        layers += R.floating_rubble_ring("rub", 2.15, 1.4, 10.0, 8)
        layers += R.dissolve_burst_cards("end", "dissolve_ink_shred_fb", 2.2, 0.8, [0, 4, 0], 11.0, "#FF1E56")
        self.assertGreaterEqual(len(layers), 40)
        self._assert_zero_parity_issues(layers)
        # Strict VfxValidate3 & director.py lint compliance: every mesh has glow <= 1.0,
        # and every Neon mesh has a texture + surface: 1 (zero untextured-neon-mesh warnings).
        for el in layers:
            if el.get("kind") == "mesh":
                g = el.get("glow")
                if isinstance(g, (int, float)):
                    self.assertLessEqual(g, 1.0, f"{el['name']} glow={g} > 1.0")
                if el.get("material", "Neon") == "Neon":
                    self.assertTrue(bool(el.get("texture")), f"{el['name']} untextured Neon mesh")
                    self.assertEqual(el.get("surface"), 1, f"{el['name']} missing surface: 1")


class TestImpactModeParityValidationAndShaders(unittest.TestCase):
    def test_parity_spec_and_gate_validate_impact_mode(self):
        spec = PG.load_spec()
        self.assertEqual(spec.get("impact_modes"), ["flash", "invert", "bw_ink", "slash_split"])

        good = {
            "layers": [
                {"name": "i1", "kind": "impact", "impactMode": "bw_ink", "at": 1.0, "life": 0.08},
                {"name": "s1", "kind": "screen", "impactMode": "invert", "at": 1.2, "life": 0.08},
                {"name": "s2", "kind": "screen", "impactMode": "flash", "at": 1.4, "life": 0.06},
            ]
        }
        checked = PG.check_preset(good, spec)
        self.assertEqual(checked["problems"], [], checked)
        self.assertEqual(checked["warnings"], [], checked)

        bad = {
            "layers": [
                {"name": "i_bad", "kind": "impact", "impactMode": "sepia", "at": 1.0, "life": 0.08},
                {"name": "m_bad", "kind": "mesh", "shape": "ring", "impactMode": "bw_ink", "at": 1.0, "life": 0.2},
            ]
        }
        problems = PG.validate_preset(bad, spec)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(any("unsupported impactMode" in p for p in problems), problems)
        self.assertTrue(any("only supported on 'screen' or 'impact'" in p for p in problems), problems)

    def test_js_impact_mode_cap_and_shader_wired(self):
        imp_src = open(IMPACT_JS, encoding="utf-8").read()
        post_src = open(POST_JS, encoding="utf-8").read()
        self.assertIn("MAX_IMPACT_MODE_SEC = 0.085", imp_src)
        self.assertIn('"bw_ink"', imp_src)
        self.assertIn('"invert"', imp_src)
        self.assertIn('"flash"', imp_src)
        self.assertIn("uniform float impactMode;", post_src)
        self.assertIn("uniform float impactAmt;", post_src)
        self.assertIn("u.impactMode.value", post_src)
        self.assertIn("1.0 + 1.8 * impactAmt", post_src)


if __name__ == "__main__":
    unittest.main()
