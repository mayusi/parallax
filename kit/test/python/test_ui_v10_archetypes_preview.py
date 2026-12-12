"""Parallax UI v10 Pillar D preview tests: compile a fixture screen containing all 6 new AAA UI archetypes
(radial, skilltree, card, drum, slider + draggable, inspect3d) via kit/lib/ui.luau and verify kit/ui/preview.py
renders crisp RGBA frames across desktop/tablet/phone with zero crashes and zero false-positive squeeze/offscreen
warnings on clipped drum strips."""

import importlib.util
import json
import os
import subprocess
import tempfile
import unittest

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))

_spec = importlib.util.spec_from_file_location("kit_ui_preview_v10", os.path.join(ROOT, "kit", "ui", "preview.py"))
preview = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(preview)


def _compile_fixture(spec_obj):
    """Compile a screen spec through kit/lib/ui.luau in Lune and return (model_dict, issues_list)."""
    build_dir = os.path.join(ROOT, "build")
    os.makedirs(build_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="_v10_arch_", dir=build_dir) as td:
        spec_path = os.path.join(td, "spec.json").replace("\\", "/")
        out_path = os.path.join(td, "out.json").replace("\\", "/")
        script_path = os.path.join(td, "compile.luau")
        with open(spec_path, "w", encoding="utf-8") as fh:
            json.dump(spec_obj, fh)
        luau_src = f"""
local fs = require("@lune/fs")
local serde = require("@lune/serde")
local UI = require("../../kit/lib/ui")
local spec = serde.decode("json", fs.readFile("{spec_path}"))
local model, issues = UI.compile(spec)
fs.writeFile("{out_path}", serde.encode("json", {{ model = model, issues = issues }}, true))
"""
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(luau_src)
        res = subprocess.run(["lune", "run", script_path], cwd=ROOT, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"lune compile failed ({res.returncode}):\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        with open(out_path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data["model"], data["issues"]


def _showcase_spec():
    """Fixture screen exercising all 6 v10 archetypes with clean phone/tablet scaling."""
    return {
        "name": "ArchetypesShowcase",
        "skin": "scifi",
        "kind": "menu",
        "scale": {"phone": 0.55, "tablet": 0.65},
        "root": {
            "type": "panel",
            "name": "Root",
            "size": ["100%", "100%"],
            "children": [
                {
                    "type": "radial",
                    "name": "WeaponWheel",
                    "pos": [40, 120],
                    "size": [340, 340],
                    "radius": 110,
                    "innerRadius": 44,
                    "active": 2,
                    "slices": [
                        {"name": "sword", "label": "Sword", "color": "#4fd8ff"},
                        {"name": "bow", "label": "Bow", "color": "#ffb547"},
                        {"name": "staff", "label": "Staff", "color": "#5cf2a0"},
                        {"name": "shield", "label": "Shield", "color": "#ff4d5e"},
                    ],
                },
                {
                    "type": "skilltree",
                    "name": "TalentTree",
                    "pos": [420, 120],
                    "size": [520, 340],
                    "panZoom": True,
                    "nodes": [
                        {"id": "core", "label": "Core", "pos": [90, 170], "state": "maxed"},
                        {"id": "flame", "label": "Flame", "pos": [260, 95], "state": "unlocked"},
                        {"id": "frost", "label": "Frost", "pos": [260, 245], "state": "available"},
                        {"id": "nova", "label": "Nova", "pos": [430, 95], "state": "locked"},
                    ],
                    "edges": [["core", "flame"], ["core", "frost"], ["flame", "nova"]],
                },
                {
                    "type": "card",
                    "name": "RelicCard",
                    "pos": [980, 120],
                    "size": [240, 340],
                    "maxTilt": 12,
                    "parallax": 10,
                    "rarity": "legendary",
                },
                {
                    "type": "inspect3d",
                    "name": "SwordInspect",
                    "pos": [1230, 120],
                    "size": [270, 340],
                    "model": "celestial_sword",
                    "fov": 35,
                    "orbit": True,
                    "turntable": 15,
                },
                {
                    "type": "drum",
                    "name": "DepthDrum",
                    "pos": [40, 520],
                    "digits": 4,
                    "value": 1420,
                    "textSize": 28,
                    "suffix": " M",
                },
                {
                    "type": "slider",
                    "name": "AudioSlider",
                    "pos": [300, 526],
                    "size": [280, 44],
                    "min": 0,
                    "max": 100,
                    "value": 68,
                    "step": 2,
                },
                {
                    "type": "draggable",
                    "name": "RelicSlot",
                    "pos": [640, 520],
                    "size": [160, 120],
                    "snapGroup": "relic_bar",
                },
            ],
        },
    }


class TestV10ArchetypesPreview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.issues = _compile_fixture(_showcase_spec())

    def test_fixture_compiles_with_zero_errors(self):
        errs = [i for i in self.issues if i.get("severity") == "error"]
        self.assertEqual(errs, [], f"unexpected compile errors: {errs}")
        self.assertEqual(self.model["ClassName"], "ScreenGui")

    def test_desktop_preview_renders_all_6_archetypes_as_clean_rgba(self):
        im, checks = preview.draw_viewport(self.model, 1920, 1080, "desktop")
        self.assertIsInstance(im, Image.Image)
        self.assertEqual(im.mode, "RGBA")
        self.assertEqual(im.size, (1920, 1080))
        # No offscreen, text_overflow, or empty_panel warnings on desktop
        bad = [c for c in checks if c[0] in ("offscreen", "text_overflow", "empty_panel")]
        self.assertEqual(bad, [], f"unexpected desktop checks: {bad}")

        # Verify each archetype's bounding region contains rich non-flat rendered pixels
        arr = np.asarray(im)
        for name in ("WeaponWheel", "TalentTree", "RelicCard", "SwordInspect", "DepthDrum", "AudioSlider", "RelicSlot"):
            box = preview.ALL_BOXES.get(f"Root.{name}")
            self.assertIsNotNone(box, f"missing layout box for {name}")
            x, y, w, h = (int(v) for v in box)
            crop = arr[max(0, y):min(1080, y + h), max(0, x):min(1920, x + w), :3]
            self.assertGreater(crop.size, 0, name)
            self.assertGreater(float(crop.std()), 6.0, f"{name} rendered flat/blank")

    def test_sheet_renders_all_viewports_with_zero_drum_squeeze_or_offscreen_warnings(self):
        with tempfile.TemporaryDirectory() as out_dir:
            res = preview.sheet("ArchetypesShowcase", self.model, out_dir)
            self.assertTrue(os.path.isfile(res["file"]))
            checks = res["checks"]
            squeeze_or_off = [c for c in checks if c["name"] in ("squeeze", "offscreen", "text_overflow")]
            self.assertEqual(squeeze_or_off, [], f"false-positive squeeze/offscreen warnings: {squeeze_or_off}")
            drum_warns = [c for c in checks if "DepthDrum" in c["path"]]
            self.assertEqual(drum_warns, [], f"unexpected drum warnings: {drum_warns}")


if __name__ == "__main__":
    unittest.main()
