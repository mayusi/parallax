"""Tests for kit/world/studio_look.py: lighting payload compilation, Edit Mode snippet generation, and Studio-vs-Refs comparison."""

import json
import os
import shutil
import sys
import tempfile
import unittest

from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "world"))
import studio_look as sl  # noqa: E402


class StudioLookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="parallax_studio_look_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_compile_lighting_payload_applies_refs_and_preserves_overrides(self):
        bp = {
            "name": "TestWorld",
            "lighting": {"preset": "noon", "clockTime": 16.5, "atmosphere": {"glare": 0.42}},
            "dof": {"farIntensity": 0.22, "focusDistance": 60, "inFocusRadius": 40, "nearIntensity": 0.0},
        }
        ident = {
            "world": "TestWorld",
            "haze": 0.7,
            "values": {"sky": 0.8, "far": 0.55, "mid": 0.35, "near": 0.25},
            "saturation": {"near": 0.15},
            "palette": [{"rgb": [220, 175, 130], "share": 0.6}],
        }
        payload = sl.compile_lighting_payload(bp, ident)
        self.assertEqual(payload["clockTime"], 16.5)
        self.assertEqual(payload["atmosphere"]["glare"], 0.42)
        self.assertAlmostEqual(payload["atmosphere"]["density"], 0.18 + 0.7 * 0.44, places=3)
        self.assertAlmostEqual(payload["atmosphere"]["haze"], 0.5 + 0.7 * 3.5, places=3)
        self.assertLess(payload["exposure"], 0.0)
        self.assertLess(payload["colorCorrection"]["saturation"], 0.0)
        self.assertEqual(payload["depthOfField"]["farIntensity"], 0.22)

    def test_build_snippet_injects_lighting_and_preserves_scratch_guard(self):
        stations = [
            {"name": "spawn", "cam": [0, 8, -20], "target": [0, 4, 0], "fov": 70, "rig": [0, 0, 0]},
            {"name": "vista", "cam": [40, 22, -60], "target": [0, 10, 40], "fov": 65},
        ]
        payload = sl.compile_lighting_payload(
            {"lighting": "golden", "sky": {"SkyboxFt": "rbxassetid://555"}}
        )
        code = sl.build_snippet(stations, "Arena", build="b123", lighting_payload=payload)
        self.assertIn('local WORLD, BUILD, ASPECT, MARGIN = "Arena", "b123"', code)
        self.assertIn("KitAtmosphere", code)
        self.assertIn("KitBloom", code)
        self.assertIn("KitGrade", code)
        self.assertIn("KitSunRays", code)
        self.assertIn("KitClouds", code)
        self.assertIn("KitSky", code)
        self.assertIn("rbxassetid://555", code)

    def test_compare_stations_to_refs_ranks_worst_station_and_gives_roblox_edit(self):
        shots_dir = os.path.join(self.tmp, "shots")
        os.makedirs(shots_dir, exist_ok=True)
        # Create two synthetic station renders: one dark/washed out vs warm bright reference identity
        dark = Image.new("RGB", (320, 180), (15, 18, 22))
        dark.paste(Image.new("RGB", (320, 90), (20, 24, 30)), (0, 90))
        dark.save(os.path.join(shots_dir, "alley.png"))

        bright = Image.new("RGB", (320, 180), (210, 220, 235))
        bright.paste(Image.new("RGB", (320, 90), (140, 150, 120)), (0, 90))
        bright.save(os.path.join(shots_dir, "plaza.png"))

        ident_path = os.path.join(self.tmp, "identity.json")
        with open(ident_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "world": "TestWorld",
                    "horizon_pct": 50.0,
                    "horizon_spread": 5.0,
                    "haze": 0.45,
                    "haze_spread": 0.08,
                    "values": {"sky": 0.82, "far": 0.6, "mid": 0.45, "near": 0.5},
                    "saturation": {"near": 0.32},
                },
                fh,
            )

        rep = sl.compare_stations_to_refs(shots_dir, ident_path)
        self.assertEqual(rep["status"], "pass")
        self.assertEqual(rep["worst_station"], "alley")
        self.assertIn("alley", rep["stations"])
        self.assertIn("plaza", rep["stations"])
        self.assertTrue(rep["stations"]["alley"]["differences"])
        self.assertIn("ONE Studio edit", rep["next_action"])

    def test_cli_snippet_and_compare_json_output(self):
        stations_path = os.path.join(self.tmp, "stations.json")
        out_luau = os.path.join(self.tmp, "capture.luau")
        bp_path = os.path.join(self.tmp, "Arena.json")
        with open(stations_path, "w", encoding="utf-8") as fh:
            json.dump({"stations": [{"name": "eye", "cam": [0, 5, -10], "target": [0, 4, 0], "fov": 70}]}, fh)
        with open(bp_path, "w", encoding="utf-8") as fh:
            json.dump({"name": "Arena", "lighting": "storm"}, fh)

        rc = sl.main(["snippet", stations_path, out_luau, "--world", "Arena", "--build", "k1", "--blueprint", bp_path])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(out_luau))
        txt = open(out_luau, encoding="utf-8").read()
        self.assertIn("KitAtmosphere", txt)
        self.assertIn("ClockTime = 16", txt)


if __name__ == "__main__":
    unittest.main()
