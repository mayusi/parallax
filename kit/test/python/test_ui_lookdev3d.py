"""Tests for Pillar 2 3D UI Look-Dev (`kit/ui/lookdev.py`, upgraded `render.py` & `spin_blender.py`).

Includes fast pure-Python unit tests (material presets, `physicallybased.json` lookup, `world.png` discovery,
AOV paths, gauge profile validation) plus low-sample headless Blender Cycles smoke tests verifying RGBA output,
`.anchors.json`, all 5 gauge profiles, `glass_dome` + `glass_cover`, AOV layer export (`_base`, `_shadow`,
`_glass`, `_emissive`), and `spin_blender.py` lookdev foil/world_env rendering.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.abspath(os.path.join(HERE, "..", ".."))
UI_DIR = os.path.join(KIT, "ui")
if KIT not in sys.path:
    sys.path.insert(0, KIT)
if UI_DIR not in sys.path:
    sys.path.insert(0, UI_DIR)

from blender_path import find_blender  # noqa: E402
import lookdev  # noqa: E402


def _load_render_module():
    sys.modules.setdefault("bpy", types.ModuleType("bpy"))
    spec = importlib.util.spec_from_file_location("kit_ui_render_ldtest", os.path.join(UI_DIR, "render.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_world_png(path, size=(128, 64)):
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    # Warm amber horizon over deep oceanic teal — gives distinctive colored reflections on brass & glass
    arr[:, :, 0] = np.clip(30 + 185 * (1.0 - yy / max(1, h - 1)), 0, 255).astype(np.uint8)
    arr[:, :, 1] = np.clip(75 + 110 * (xx / max(1, w - 1)), 0, 255).astype(np.uint8)
    arr[:, :, 2] = np.clip(110 + 95 * (yy / max(1, h - 1)), 0, 255).astype(np.uint8)
    Image.fromarray(arr, "RGB").save(path)
    return path


class TestLookdevPure(unittest.TestCase):
    def test_physically_based_catalog_loads_and_matches(self):
        entries = lookdev.load_physically_based()
        self.assertGreater(len(entries), 40)
        for name in ("Brass", "Gold", "Iron", "Glass", "Stainless Steel", "Copper"):
            hit = lookdev.lookup_physically_based(name)
            self.assertIsNotNone(hit, f"expected {name} in physicallybased.json")
            self.assertIn("color", hit)
            self.assertEqual(len(hit["color"]), 3)
        # Case-insensitive & tag lookup
        self.assertEqual(lookdev.lookup_physically_based("chrome")["name"], "Chromium")

    def test_all_curated_presets_resolve(self):
        required = (
            "aged_brass",
            "gunmetal",
            "hammered_gold",
            "blued_steel",
            "cathedral_iron",
            "enamel_obsidian",
            "smoked_glass",
            "crystal_glass",
        )
        for preset in required:
            cfg = lookdev.resolve_material_spec(preset)
            self.assertEqual(cfg["name"], preset)
            self.assertIsNotNone(cfg["source_pbr"], f"{preset} should map to a physicallybased.json entry")
            self.assertEqual(len(cfg["base"]), 3)
            self.assertTrue(all(0.0 <= c <= 1.0 for c in cfg["base"]))
            self.assertTrue(lookdev.is_lookdev_preset(preset))

        brass = lookdev.resolve_material_spec("aged_brass")
        self.assertGreater(brass["metallic"], 0.85)
        self.assertGreater(brass["wear_edge"], 0.5)
        self.assertGreater(brass["patina"], 0.5)
        self.assertFalse(brass["is_glass"])

        glass = lookdev.resolve_material_spec("crystal_glass")
        self.assertTrue(glass["is_glass"])
        self.assertGreater(glass["transmission"], 0.85)
        self.assertAlmostEqual(glass["ior"], 1.52, places=2)

        smoked = lookdev.resolve_material_spec("smoked_glass")
        self.assertTrue(smoked["is_glass"])
        self.assertLess(smoked["base"][0], glass["base"][0])

    def test_legacy_pbr_hex_and_overrides(self):
        for legacy in ("chrome_gold", "chrome_silver", "chrome_red", "black_steel", "gold", "chrome", "enamel", "silver"):
            cfg = lookdev.resolve_material_spec(legacy)
            self.assertEqual(cfg["name"], legacy)
            self.assertFalse(lookdev.is_lookdev_preset(legacy))

        copper = lookdev.resolve_material_spec("Copper")
        self.assertEqual(copper["source_pbr"], "Copper")
        self.assertGreater(copper["metallic"], 0.9)

        hex_cfg = lookdev.resolve_material_spec("#ff8800", overrides={"wear_edge": 0.65, "patina": 0.4})
        self.assertAlmostEqual(hex_cfg["wear_edge"], 0.65)
        self.assertAlmostEqual(hex_cfg["patina"], 0.4)
        self.assertGreater(hex_cfg["base"][0], hex_cfg["base"][2])

        custom = lookdev.resolve_material_spec({"preset": "aged_brass", "patina": 0.9}, overrides={"condensation": 0.3})
        self.assertAlmostEqual(custom["patina"], 0.9)
        self.assertAlmostEqual(custom["condensation"], 0.3)

        with self.assertRaises(ValueError):
            lookdev.resolve_material_spec("not_a_real_material_xyz")

    def test_discover_world_env(self):
        tmp = tempfile.mkdtemp()
        try:
            art_dir = os.path.join(tmp, "assets", "ui", "art", "bathy")
            os.makedirs(art_dir)
            world_png = _make_world_png(os.path.join(art_dir, "world.png"))
            spec_p = os.path.join(art_dir, "gauge.render.json")

            self.assertEqual(lookdev.discover_world_env(explicit=world_png), os.path.abspath(world_png))
            self.assertIsNone(lookdev.discover_world_env(explicit=False, spec_path=spec_p))
            self.assertIsNone(lookdev.discover_world_env(explicit="none", spec_path=spec_p))
            self.assertEqual(lookdev.discover_world_env(spec_path=spec_p), os.path.abspath(world_png))
            self.assertEqual(
                lookdev.discover_world_env(identity="bathy", art_root=os.path.join(tmp, "assets", "ui", "art")),
                os.path.abspath(world_png),
            )
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_aov_output_paths(self):
        paths = lookdev.aov_output_paths(os.path.join("tmp", "pressure_hud.png"))
        self.assertEqual(set(paths.keys()), {"base", "shadow", "glass", "emissive"})
        self.assertTrue(paths["base"].endswith("pressure_hud_base.png"))
        self.assertTrue(paths["shadow"].endswith("pressure_hud_shadow.png"))
        self.assertTrue(paths["glass"].endswith("pressure_hud_glass.png"))
        self.assertTrue(paths["emissive"].endswith("pressure_hud_emissive.png"))

    def test_render_gauge_profile_validation(self):
        render = _load_render_module()
        self.assertEqual(render.resolve_gauge_profile({}), "spike")
        for prof in ("spike", "straight_riveted", "curved_arch", "segmented_tube", "beveled_drum"):
            self.assertEqual(render.resolve_gauge_profile({"profile": prof}), prof)
        with self.assertRaises(ValueError):
            render.resolve_gauge_profile({"profile": "hex_bogus"})


@unittest.skipUnless(find_blender(), "Blender executable not installed")
class TestLookdevBlenderCycles(unittest.TestCase):
    def setUp(self):
        self.blender = find_blender()
        self.tmp = tempfile.mkdtemp(prefix="test_lookdev3d_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_render(self, spec_dict, out_name="out.png"):
        spec_path = os.path.join(self.tmp, "spec.render.json")
        out_path = os.path.join(self.tmp, out_name)
        with open(spec_path, "w", encoding="utf-8") as fh:
            json.dump(spec_dict, fh)
        cmd = [
            self.blender, "-b", "--factory-startup", "--python-exit-code", "2",
            "-P", os.path.join(UI_DIR, "render.py"),
            "--", "--spec", spec_path, "--out", out_path,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        self.assertEqual(res.returncode, 0, f"Blender render.py failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        payload = None
        for line in reversed(res.stdout.splitlines()):
            line = line.strip()
            if line.startswith("{") and '"status"' in line:
                payload = json.loads(line)
                break
        self.assertIsNotNone(payload, f"missing JSON summary in stdout:\n{res.stdout}")
        return out_path, payload

    def test_aged_brass_straight_riveted_gauge_and_glass_dome_dial_with_aov(self):
        world_png = _make_world_png(os.path.join(self.tmp, "world.png"))
        spec = {
            "size": [256, 256],
            "samples": 8,
            "material": "aged_brass",
            "world_env": world_png,
            "aov": True,
            "despeckle": False,
            "exposure": 0.65,
            "items": [
                {
                    "gauge": True,
                    "profile": "straight_riveted",
                    "frame": "aged_brass",
                    "rivets": True,
                    "glass_cover": True,
                    "condensation": 0.2,
                    "x": -1.15,
                    "y": 1.35,
                    "rows": [{"cells": 4, "length": 2.3}],
                },
                {
                    "dial": True,
                    "bezel": "aged_brass",
                    "rivets": True,
                    "glass_dome": True,
                    "condensation": 0.25,
                    "radius": 0.85,
                    "x": 0.0,
                    "y": -0.35,
                    "majors": 6,
                    "minors": 2,
                },
            ],
        }
        out_path, payload = self._run_render(spec, "brass_hud.png")
        self.assertEqual(payload["status"], "pass")
        self.assertIn("aov", payload)
        self.assertEqual(payload.get("world_env"), os.path.abspath(world_png))

        # Verify main merged PNG is valid non-empty RGBA
        self.assertTrue(os.path.isfile(out_path))
        im = Image.open(out_path)
        self.assertEqual(im.mode, "RGBA")
        self.assertEqual(im.size, (256, 256))
        arr = np.array(im)
        opaque = int((arr[:, :, 3] > 200).sum())
        transparent = int((arr[:, :, 3] < 10).sum())
        self.assertGreater(opaque, 5000, "merged render should have substantial opaque UI hardware")
        self.assertGreater(transparent, 1000, "merged render should preserve transparent background")

        # Verify .anchors.json contains both gauge rows and dial info
        anchors_path = os.path.splitext(out_path)[0] + ".anchors.json"
        self.assertTrue(os.path.isfile(anchors_path))
        with open(anchors_path, encoding="utf-8") as fh:
            anchors = json.load(fh)
        self.assertEqual(anchors["size"], [256, 256])
        self.assertIn("rows", anchors)
        self.assertEqual(len(anchors["rows"]), 1)
        self.assertEqual(len(anchors["rows"][0]["cells"]), 4)
        for cell in anchors["rows"][0]["cells"]:
            self.assertGreater(cell["w"], 5.0)
            self.assertGreater(cell["h"], 3.0)
        self.assertIn("dial", anchors)
        self.assertGreater(anchors["dial"]["track_r_px"], 10.0)
        self.assertGreater(anchors["dial"]["radius_px"], 15.0)

        # Verify all 4 composable AOV layers exist and have non-empty RGBA signal
        expected_aov = lookdev.aov_output_paths(out_path)
        for key, path in expected_aov.items():
            self.assertTrue(os.path.isfile(path), f"missing AOV layer {key}: {path}")
            aim = Image.open(path)
            self.assertEqual(aim.mode, "RGBA")
            self.assertEqual(aim.size, (256, 256))
            a_arr = np.array(aim)
            non_empty = int((a_arr[:, :, 3] > 8).sum())
            self.assertGreater(non_empty, 50, f"AOV layer {key} should have non-empty alpha pixels")

        # Glass overlay must stay semi-transparent so live needles/bars remain visible underneath it
        glass_arr = np.array(Image.open(expected_aov["glass"]))
        self.assertLess(int((glass_arr[:, :, 3] >= 250).sum()), 2000, "_glass.png should be semi-transparent, not solid opaque")

    def test_remaining_gauge_profiles_smoke(self):
        spec = {
            "size": [224, 192],
            "samples": 4,
            "material": "gunmetal",
            "despeckle": False,
            "exposure": 0.7,
            "items": [
                {"gauge": True, "profile": "curved_arch", "frame": "gunmetal", "rivets": True, "y": 1.1, "rows": [{"cells": 4}]},
                {"gauge": True, "profile": "segmented_tube", "frame": "blued_steel", "glass_cover": True, "y": 0.2, "rows": [{"cells": 4}]},
                {"gauge": True, "profile": "beveled_drum", "frame": "cathedral_iron", "rivets": True, "y": -0.7, "rows": [{"cells": 3}]},
            ],
        }
        out_path, payload = self._run_render(spec, "profiles.png")
        self.assertEqual(payload["status"], "pass")
        arr = np.array(Image.open(out_path).convert("RGBA"))
        self.assertGreater(int((arr[:, :, 3] > 200).sum()), 3000)
        with open(os.path.splitext(out_path)[0] + ".anchors.json", encoding="utf-8") as fh:
            anchors = json.load(fh)
        self.assertEqual(len(anchors["rows"]), 3)

    def test_spin_blender_lookdev_foil_and_world_env(self):
        art_path = os.path.join(self.tmp, "badge.png")
        im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse([8, 8, 56, 56], fill=(210, 165, 65, 255))
        d.rectangle([24, 24, 40, 40], fill=(180, 40, 35, 255))
        im.save(art_path)
        world_png = _make_world_png(os.path.join(self.tmp, "world.png"))
        frames_dir = os.path.join(self.tmp, "frames")

        # Octagonal silhouette in image pixels
        poly = [(32 + 24 * np.cos(a), 32 + 24 * np.sin(a)) for a in np.linspace(0, 2 * np.pi, 16, endpoint=False)]
        job = {
            "polys": [[[float(x), float(y)] for x, y in poly]],
            "image": art_path,
            "size": [64, 64],
            "material": "hammered_gold",
            "wear_edge": 0.7,
            "patina": 0.5,
            "foil": 0.6,
            "world_env": world_png,
            "face": True,
            "depth": 0.14,
            "bevel": 0.03,
            "frames": 1,
            "res": 96,
            "samples": 4,
            "motion": "spin",
            "out": frames_dir,
        }
        job_path = os.path.join(self.tmp, "spin.job.json")
        with open(job_path, "w", encoding="utf-8") as fh:
            json.dump(job, fh)

        cmd = [
            self.blender, "-b", "--factory-startup", "--python-exit-code", "2",
            "-P", os.path.join(UI_DIR, "spin_blender.py"),
            "--", "--job", job_path,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        self.assertEqual(res.returncode, 0, f"spin_blender.py failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertIn("SPIN_DONE 1", res.stdout)
        frame0 = os.path.join(frames_dir, "f_000.png")
        self.assertTrue(os.path.isfile(frame0))
        arr = np.array(Image.open(frame0))
        self.assertEqual(arr.shape, (96, 96, 4))
        self.assertGreater(int((arr[:, :, 3] > 200).sum()), 500)


if __name__ == "__main__":
    unittest.main()
