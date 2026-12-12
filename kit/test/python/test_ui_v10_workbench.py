"""Tests for Parallax UI v10 Wave 3 / Pillar G1 Workbench:
  - kit/ui/artboard.py : self-contained interactive HTML artboard, viewport switcher, CVD SVG filters,
                         diagnostics, clickable hotspots, state previews, reel + foley embedding, CLI JSON
  - kit/ui/atlas.py    : MaxRects BSSF packer, configurable max_side up to 512, bleed-safe 2px extruded
                         edge padding pixel verification, pack_flipbook_sheet <= 1024x1024
  - kit/ui/budget.py   : uncompressed RGBA VRAM (4 B/px * 1.33 mipmap), atlas deduplication, flipbook
                         footprint, CanvasGroup mobile GPU risk, EditableImage/ViewportFrame counts,
                         tier caps & oversized texture failure
  - kit/ui/rate.py     : Elo pairwise math, side-by-side diffmap embedding, --pair A B page,
                         --record-pair persistence, --calibrate taste_weights.json export
"""

import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
import wave

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
UI_DIR = os.path.normpath(os.path.join(HERE, "..", "..", "ui"))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(UI_DIR, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


artboard = _load("kit_ui_artboard_v10", "artboard.py")
atlas = _load("kit_ui_atlas_v10", "atlas.py")
budget = _load("kit_ui_budget_v10", "budget.py")
rate = _load("kit_ui_rate_v10", "rate.py")


def _write_tiny_wav(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * 400)


def _sample_screen_model(name="TestHud", identity="brass", extra_children=None):
    children = [
        {
            "Name": "Root",
            "ClassName": "Frame",
            "Properties": {
                "Size": {"UDim2": [[1, 0], [1, 0]]},
                "Position": {"UDim2": [[0, 0], [0, 0]]},
                "BackgroundTransparency": 1.0,
            },
            "Children": [
                {
                    "Name": "HeroPanel",
                    "ClassName": "ImageLabel",
                    "Properties": {
                        "Size": {"UDim2": [[0, 420], [0, 260]]},
                        "Position": {"UDim2": [[0, 120], [0, 120]]},
                        "BackgroundColor3": {"Color3": [0.1, 0.12, 0.16]},
                        "Image": f"art:{identity}/panel_bg",
                        "Attributes": {
                            "Attributes": {
                                "KitArt": {"String": f"{identity}/panel_bg"},
                                "Kit_SafeInset": {"String": "[12, 12, 12, 12]"},
                            }
                        },
                    },
                    "Children": [],
                },
                {
                    "Name": "ActionBtn",
                    "ClassName": "TextButton",
                    "Properties": {
                        "Size": {"UDim2": [[0, 220], [0, 64]]},
                        "Position": {"UDim2": [[0, 180], [0, 420]]},
                        "BackgroundColor3": {"Color3": [0.22, 0.18, 0.11]},
                        "Text": "CONFIRM",
                        "TextColor3": {"Color3": [0.95, 0.88, 0.72]},
                        "TextSize": 22,
                        "Attributes": {
                            "Attributes": {
                                "Kit_States": {"String": "hover,press,selected,disabled"},
                                "Kit_State_hover": {"String": json.dumps({"color": "#44361d", "textColor": "#ffffff"})},
                                "Kit_State_press": {"String": json.dumps({"color": "#1a140a"})},
                                "Kit_State_selected": {"String": json.dumps({"color": "#6b5224"})},
                                "Kit_State_disabled": {"String": json.dumps({"transparency": 0.6})},
                            }
                        },
                    },
                    "Children": [],
                },
            ] + (extra_children or []),
        }
    ]
    return {
        "Name": name,
        "ClassName": "ScreenGui",
        "Properties": {
            "IgnoreGuiInset": True,
            "Attributes": {
                "Attributes": {
                    "Kit_Identity": {"String": identity},
                }
            },
        },
        "Children": children,
    }


class TestAtlasV10(unittest.TestCase):
    def test_maxrects_512_support_and_bleed_extruded_padding_pixels(self):
        with tempfile.TemporaryDirectory() as d:
            # Piece A: distinct colors on each edge & corner to verify exact 2px bleed extrusion
            w, h = 64, 48
            im_a = Image.new("RGBA", (w, h), (100, 100, 100, 255))
            top_c = (250, 10, 20, 255)
            bot_c = (10, 240, 30, 255)
            left_c = (20, 40, 250, 255)
            right_c = (240, 220, 15, 255)
            tl_c = (255, 0, 255, 255)
            tr_c = (0, 255, 255, 255)
            bl_c = (128, 255, 0, 255)
            br_c = (255, 128, 0, 255)
            for x in range(w):
                im_a.putpixel((x, 0), top_c)
                im_a.putpixel((x, h - 1), bot_c)
            for y in range(h):
                im_a.putpixel((0, y), left_c)
                im_a.putpixel((w - 1, y), right_c)
            im_a.putpixel((0, 0), tl_c)
            im_a.putpixel((w - 1, 0), tr_c)
            im_a.putpixel((0, h - 1), bl_c)
            im_a.putpixel((w - 1, h - 1), br_c)
            im_a.save(os.path.join(d, "edged.png"))

            # Piece B: 384x384 large icon (excluded at default max_side=256, included at max_side=512)
            Image.new("RGBA", (384, 384), (60, 120, 180, 255)).save(os.path.join(d, "large_icon.png"))
            Image.new("RGBA", (128, 96), (90, 60, 140, 255)).save(os.path.join(d, "mid_icon.png"))

            meta_default = {
                "edged": {"size": [w, h], "slice": None},
                "large_icon": {"size": [384, 384], "slice": None},
                "mid_icon": {"size": [128, 96], "slice": None},
            }
            atlas.pack(d, meta_default)
            self.assertIn("atlas", meta_default["edged"])
            self.assertIn("atlas", meta_default["mid_icon"])
            self.assertNotIn("atlas", meta_default["large_icon"])

            meta_512 = {
                "edged": {"size": [w, h], "slice": None},
                "large_icon": {"size": [384, 384], "slice": None},
                "mid_icon": {"size": [128, 96], "slice": None},
            }
            made = atlas.pack(d, meta_512, max_side=512)
            self.assertEqual(len(made), 1)
            self.assertIn("atlas", meta_512["large_icon"])

            sheet_name, sx, sy, sw, sh = meta_512["edged"]["atlas"]
            with Image.open(os.path.join(d, f"{sheet_name}.png")) as sh_im:
                rgba = sh_im.convert("RGBA")
                # Check 1px and 2px extruded edges
                self.assertEqual(rgba.getpixel((sx + sw // 2, sy - 1)), top_c)
                self.assertEqual(rgba.getpixel((sx + sw // 2, sy - 2)), top_c)
                self.assertEqual(rgba.getpixel((sx + sw // 2, sy + sh)), bot_c)
                self.assertEqual(rgba.getpixel((sx + sw // 2, sy + sh + 1)), bot_c)
                self.assertEqual(rgba.getpixel((sx - 1, sy + sh // 2)), left_c)
                self.assertEqual(rgba.getpixel((sx - 2, sy + sh // 2)), left_c)
                self.assertEqual(rgba.getpixel((sx + sw, sy + sh // 2)), right_c)
                self.assertEqual(rgba.getpixel((sx + sw + 1, sy + sh // 2)), right_c)
                # Check all 4 extruded corner blocks
                self.assertEqual(rgba.getpixel((sx - 2, sy - 2)), tl_c)
                self.assertEqual(rgba.getpixel((sx + sw + 1, sy - 2)), tr_c)
                self.assertEqual(rgba.getpixel((sx - 2, sy + sh + 1)), bl_c)
                self.assertEqual(rgba.getpixel((sx + sw + 1, sy + sh + 1)), br_c)

    def test_pack_flipbook_sheet_stays_within_1024_and_returns_exact_grid(self):
        with tempfile.TemporaryDirectory() as d:
            frames = [
                Image.new("RGBA", (256, 256), ((i * 17) % 255, 90, 210, 255))
                for i in range(24)
            ]
            out_png = os.path.join(d, "fx_sheet.png")
            grid = atlas.pack_flipbook_sheet(frames, out_png, max_sheet=1024, pad=2)
            self.assertTrue(os.path.isfile(out_png))
            self.assertLessEqual(grid["sheet_size"][0], 1024)
            self.assertLessEqual(grid["sheet_size"][1], 1024)
            self.assertEqual(grid["frames"], 24)
            self.assertGreaterEqual(grid["cols"] * grid["rows"], 24)
            self.assertEqual(len(grid["rects"]), 24)
            with Image.open(out_png) as sh:
                self.assertEqual(list(sh.size), grid["sheet_size"])
                # Verify first frame's center pixel and extruded border match frame 0 color
                x0, y0, cw, ch = grid["rects"][0]
                self.assertEqual(sh.convert("RGBA").getpixel((x0 + cw // 2, y0 + ch // 2)), (0, 90, 210, 255))
                self.assertEqual(sh.convert("RGBA").getpixel((x0 - 1, y0 - 1)), (0, 90, 210, 255))


class TestBudgetV10(unittest.TestCase):
    def test_vram_formula_atlas_dedup_and_canvas_group_warnings(self):
        with tempfile.TemporaryDirectory() as d:
            models_dir = os.path.join(d, "models")
            art_dir = os.path.join(d, "art")
            out_dir = os.path.join(d, "out")
            os.makedirs(models_dir)
            os.makedirs(os.path.join(art_dir, "brass"))

            # Two pieces packed into one 512x512 atlas + one standalone 512x512 texture + one flipbook sheet
            Image.new("RGBA", (512, 512), (20, 30, 40, 255)).save(os.path.join(art_dir, "brass", "atlas_0.png"))
            Image.new("RGBA", (512, 512), (80, 90, 100, 255)).save(os.path.join(art_dir, "brass", "panel_bg.png"))
            Image.new("RGBA", (1024, 512), (10, 200, 220, 255)).save(os.path.join(art_dir, "brass", "fluid_sheet.png"))
            with open(os.path.join(art_dir, "brass", "art.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "panel_bg": {"size": [512, 512]},
                        "icon_a": {"size": [64, 64], "atlas": ["atlas_0", 2, 2, 64, 64]},
                        "icon_b": {"size": [64, 64], "atlas": ["atlas_0", 70, 2, 64, 64]},
                        "atlas_0": {"size": 512, "atlas_sheet": True},
                        "fluid_sheet": {"size": [1024, 512]},
                    },
                    fh,
                )

            extra = [
                {"Name": f"CG_{i}", "ClassName": "CanvasGroup", "Properties": {"GroupTransparency": 0.0}, "Children": []}
                for i in range(5)
            ] + [
                {"Name": "IconA", "ClassName": "ImageLabel", "Properties": {"Image": "art:brass/icon_a"}, "Children": []},
                {"Name": "IconB", "ClassName": "ImageLabel", "Properties": {"Image": "art:brass/icon_b"}, "Children": []},
                {"Name": "FluidFx", "ClassName": "ImageLabel", "Properties": {"Image": "art:brass/fluid_sheet"}, "Children": []},
                {"Name": "Inspect", "ClassName": "ViewportFrame", "Properties": {}, "Children": []},
                {
                    "Name": "LiveShader",
                    "ClassName": "ImageLabel",
                    "Properties": {"Attributes": {"Attributes": {"Kit_CanvasFx": {"String": "fluid"}}}},
                    "Children": [],
                },
            ]
            model = _sample_screen_model("HudTest", "brass", extra_children=extra)
            with open(os.path.join(models_dir, "HudTest.model.json"), "w", encoding="utf-8") as fh:
                json.dump(model, fh)

            # On desktop tier: 5 CanvasGroups triggers mobile GPU risk warning, VRAM passes
            rep_desk = budget.audit_budget("HudTest", models=models_dir, art=art_dir, specs=d, tier="desktop", out=out_dir)
            self.assertEqual(rep_desk["status"], "warn")
            self.assertEqual(rep_desk["unique_textures"], 3)  # panel_bg + shared atlas_0 + fluid_sheet
            self.assertEqual(rep_desk["active_canvas_groups"], 5)
            self.assertEqual(rep_desk["viewport_frames"], 1)
            self.assertEqual(rep_desk["editable_images"], 1)
            self.assertTrue(any("CanvasGroup" in w for w in rep_desk["warnings"]))
            expected_tex_mb = (
                budget.rgba_vram_mb(512, 512)
                + budget.rgba_vram_mb(512, 512)
                + budget.rgba_vram_mb(1024, 512)
            )
            self.assertAlmostEqual(rep_desk["texture_vram_mb"], expected_tex_mb, places=3)
            self.assertAlmostEqual(rep_desk["flipbook_vram_mb"], budget.rgba_vram_mb(1024, 512), places=3)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "HudTest.budget.json")))

            # On mobile tier: 5 active CanvasGroups fails mobile <= 4 cap
            rep_mob = budget.audit_budget("HudTest", models=models_dir, art=art_dir, specs=d, tier="mobile", out=out_dir)
            self.assertEqual(rep_mob["status"], "fail")
            self.assertTrue(any("CanvasGroup" in f for f in rep_mob["failures"]))

    def test_oversized_mock_texture_fails_mobile_tier_cli(self):
        with tempfile.TemporaryDirectory() as d:
            models_dir = os.path.join(d, "models")
            art_dir = os.path.join(d, "art")
            out_dir = os.path.join(d, "out")
            os.makedirs(models_dir)
            os.makedirs(os.path.join(art_dir, "heavy"))

            # 6 x 1024x1024 textures -> 6 * 5.32 MB = 31.92 MB > 24 MB mobile cap
            manifest = {}
            extra = []
            for i in range(6):
                nm = f"giant_{i}"
                manifest[nm] = {"size": [1024, 1024]}
                extra.append({"Name": f"Img_{i}", "ClassName": "ImageLabel", "Properties": {"Image": f"art:heavy/{nm}"}, "Children": []})
            with open(os.path.join(art_dir, "heavy", "art.json"), "w", encoding="utf-8") as fh:
                json.dump(manifest, fh)
            model = _sample_screen_model("HeavyHud", "heavy", extra_children=extra)
            with open(os.path.join(models_dir, "HeavyHud.model.json"), "w", encoding="utf-8") as fh:
                json.dump(model, fh)

            proc = subprocess.run(
                [
                    sys.executable,
                    os.path.join(UI_DIR, "budget.py"),
                    "HeavyHud",
                    "--models", models_dir,
                    "--art", art_dir,
                    "--specs", d,
                    "--tier", "mobile",
                    "--out", out_dir,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(payload["schema"], 1)
            self.assertEqual(payload["status"], "fail")
            self.assertGreater(payload["vram_mb"], 24.0)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "HeavyHud.budget.json")))


class TestArtboardV10(unittest.TestCase):
    def test_build_artboard_and_cli_json_html_features(self):
        with tempfile.TemporaryDirectory() as d:
            specs_dir = os.path.join(d, "specs")
            models_dir = os.path.join(d, "models")
            ui_dir = os.path.join(d, "ui")
            art_dir = os.path.join(ui_dir, "art", "brass")
            reels_dir = os.path.join(ui_dir, "reels")
            sounds_dir = os.path.join(ui_dir, "sounds", "brass")
            out_dir = os.path.join(ui_dir, "artboard")
            for p in (specs_dir, models_dir, art_dir, reels_dir, sounds_dir):
                os.makedirs(p, exist_ok=True)

            Image.new("RGBA", (128, 128), (40, 50, 70, 255)).save(os.path.join(art_dir, "panel_bg.png"))
            with open(os.path.join(art_dir, "art.json"), "w", encoding="utf-8") as fh:
                json.dump({"panel_bg": {"size": [128, 128], "safe_inset": [12, 12, 12, 12]}}, fh)

            with open(os.path.join(specs_dir, "RelicHud.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "RelicHud", "identity": "brass"}, fh)
            with open(os.path.join(models_dir, "RelicHud.model.json"), "w", encoding="utf-8") as fh:
                json.dump(_sample_screen_model("RelicHud", "brass"), fh)

            # Create mock diffmap, reel GIF, and foley WAVs
            Image.new("RGB", (160, 90), (200, 60, 40)).save(os.path.join(ui_dir, "RelicHud.diffmap.png"))
            Image.new("RGB", (64, 36), (30, 120, 180)).save(os.path.join(reels_dir, "RelicHud.gif"), format="GIF")
            _write_tiny_wav(os.path.join(sounds_dir, "hover.wav"))
            _write_tiny_wav(os.path.join(sounds_dir, "confirm.wav"))

            proc = subprocess.run(
                [
                    sys.executable,
                    os.path.join(UI_DIR, "artboard.py"),
                    "RelicHud",
                    "--specs", specs_dir,
                    "--models", models_dir,
                    "--ui", ui_dir,
                    "--out", out_dir,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out_json = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(out_json["schema"], 1)
            self.assertEqual(out_json["status"], "pass")
            self.assertTrue(out_json["has_reel"])
            self.assertEqual(out_json["foley_count"], 2)
            self.assertIn("diffmap", out_json["overlays"])
            self.assertEqual(out_json["viewports"], ["desktop", "tablet", "phone"])

            html_path = out_json["html"]
            self.assertTrue(os.path.isfile(html_path))
            with open(html_path, encoding="utf-8") as fh:
                doc = fh.read()

            # Viewport switcher & CVD SVG color-matrix filters
            self.assertIn("Desktop 1920x1080", doc)
            self.assertIn("Tablet 1024x768", doc)
            self.assertIn("Phone 844x390", doc)
            self.assertIn("id=\"cvd-protanopia\"", doc)
            self.assertIn("id=\"cvd-deuteranopia\"", doc)
            self.assertIn("id=\"cvd-tritanopia\"", doc)
            self.assertIn("feColorMatrix", doc)
            # Diagnostics, interactive widgets, embedded data URIs (preview, reel, foley, diffmap)
            self.assertIn("Roblox TopBar 260x58", doc)
            self.assertIn("safe_inset", doc)
            self.assertIn("lab-slider", doc)
            self.assertIn("lab-radial", doc)
            self.assertIn("lab-foil-card", doc)
            self.assertIn("data:image/png;base64,", doc)
            self.assertIn("data:image/gif;base64,", doc)
            self.assertIn("data:audio/wav;base64,", doc)
            self.assertIn("Root.ActionBtn", doc)


class TestRateV10(unittest.TestCase):
    def test_elo_update_math(self):
        # Equal ratings: winner gains +16, loser drops -16 with K=32
        ra, rb = rate.elo_update(1500, 1500, "a", k=32)
        self.assertEqual((ra, rb), (1516.0, 1484.0))
        # Tie at equal ratings keeps both unchanged
        self.assertEqual(rate.elo_update(1500, 1500, "tie", k=32), (1500.0, 1500.0))
        # Upset (lower-rated B beats higher-rated A) produces larger swing than expected win
        ra_up, rb_up = rate.elo_update(1700, 1300, "b", k=32)
        self.assertLess(ra_up, 1672.0)
        self.assertGreater(rb_up, 1328.0)
        self.assertAlmostEqual(ra_up + rb_up, 3000.0, places=2)

    def test_diffmap_pair_page_record_pair_and_calibrate_cli(self):
        with tempfile.TemporaryDirectory() as d:
            ui_dir = os.path.join(d, "ui")
            os.makedirs(ui_dir)
            Image.new("RGB", (32, 18), (20, 40, 60)).save(os.path.join(ui_dir, "ScreenA.png"))
            Image.new("RGB", (32, 18), (90, 30, 30)).save(os.path.join(ui_dir, "ScreenA.diffmap.png"))
            Image.new("RGB", (32, 18), (40, 80, 50)).save(os.path.join(ui_dir, "ScreenB.png"))
            Image.new("RGB", (32, 18), (120, 80, 20)).save(os.path.join(ui_dir, "ScreenB.diffmap.png"))

            # Coherence reports so --calibrate learns meaningful signal from pairs
            with open(os.path.join(ui_dir, "ScreenA.coherence.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "style": {"lab_distance": 0.08, "texture_distance": 0.12, "ml_similarity": {"mean_cosine": 0.88}},
                        "lighting": {"max_spread_deg": 12.0},
                        "pil_results": [{"pil_score": 0.10}],
                    },
                    fh,
                )
            with open(os.path.join(ui_dir, "ScreenB.coherence.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "style": {"lab_distance": 0.42, "texture_distance": 0.35, "ml_similarity": {"mean_cosine": 0.52}},
                        "lighting": {"max_spread_deg": 65.0},
                        "pil_results": [{"pil_score": 0.70}],
                    },
                    fh,
                )

            # Single-screen page includes coherence diffmap when present
            single_html = rate.page("ScreenA", ui_dir)
            self.assertIn("style diffmap (coherence)", single_html)
            self.assertEqual(single_html.count("data:image/png;base64,"), 2)

            # CLI --pair generates side-by-side HTML with both previews + diffmaps
            pair_html_path = os.path.join(d, "ab.html")
            p_pair = subprocess.run(
                [sys.executable, os.path.join(UI_DIR, "rate.py"), "--pair", "ScreenA", "ScreenB", "--ui", ui_dir, "--out", pair_html_path],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_pair.returncode, 0, p_pair.stderr + p_pair.stdout)
            self.assertTrue(os.path.isfile(pair_html_path))
            with open(pair_html_path, encoding="utf-8") as fh:
                ab_doc = fh.read()
            self.assertIn("Coherence Diffmap", ab_doc)
            self.assertEqual(ab_doc.count("data:image/png;base64,"), 4)

            # CLI --record-pair persists pair and updates Elo ratings
            pairs_json = os.path.join(ui_dir, "elo_pairs.json")
            p_rec = subprocess.run(
                [sys.executable, os.path.join(UI_DIR, "rate.py"), "--record-pair", "ScreenA", "ScreenB", "ScreenA", "--margin", "2", "--out", pairs_json],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_rec.returncode, 0, p_rec.stderr + p_rec.stdout)
            rec_out = json.loads(p_rec.stdout.strip().splitlines()[-1])
            self.assertEqual(rec_out["status"], "pass")
            self.assertGreater(rec_out["elo"]["ScreenA"], rec_out["elo"]["ScreenB"])
            self.assertTrue(os.path.isfile(pairs_json))

            # CLI --calibrate exports normalized taste_weights.json
            weights_path = os.path.join(ui_dir, "taste_weights.json")
            p_cal = subprocess.run(
                [sys.executable, os.path.join(UI_DIR, "rate.py"), "--calibrate", "--pairs", pairs_json, "--ui", ui_dir, "--out", weights_path],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_cal.returncode, 0, p_cal.stderr + p_cal.stdout)
            cal_out = json.loads(p_cal.stdout.strip().splitlines()[-1])
            self.assertEqual(cal_out["status"], "pass")
            self.assertTrue(os.path.isfile(weights_path))
            with open(weights_path, encoding="utf-8") as fh:
                tw = json.load(fh)
            self.assertEqual(tw["pairs_used"], 1)
            self.assertAlmostEqual(sum(tw["weights"].values()), 1.0, places=3)
            self.assertEqual(tw["agreement"], 1.0)


if __name__ == "__main__":
    unittest.main()
