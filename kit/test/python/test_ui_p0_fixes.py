"""Regression tests for Parallax UI v9 Pillar 0 fixes:
- default.project.json StarterGui optional src/ui mapping & content.luau v9 subcommand wiring
- refs.py: Windows SSL curl fallback, compliant Wikimedia UA, 429 retry/backoff, --wiki skips Steam
- direct.py: draft_identity schema (motion.enter object, resolved #rrggbb shape colors, contrast sanity) & line x1/y1/x2/y2
- fuzz.py: number cells capacity check with Kit_DigitCells / pre-allocated cells
- vault.py: strip .png extension from PROVENANCE.md table cells and headings
- preview.py: UIFlexItem grow widths, opaque parent frame plate mask in busy_contrast, clipped children in offscreen,
  invisible/transparent containers skipped in squint, and safe_inset border_clip enforcement
"""
import importlib.util
import io
import json
import os
import ssl
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
UI_DIR = os.path.join(REPO, "kit", "ui")
if UI_DIR not in sys.path:
    sys.path.insert(0, UI_DIR)


def _load(mod_name, filename):
    spec = importlib.util.spec_from_file_location(mod_name, os.path.join(UI_DIR, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


refs = _load("p0_refs", "refs.py")
direct = _load("p0_direct", "direct.py")
fuzz = _load("p0_fuzz", "fuzz.py")
vault = _load("p0_vault", "vault.py")
preview = _load("p0_preview", "preview.py")


class TestProjectAndCliWiring(unittest.TestCase):
    def test_default_project_maps_startergui_to_optional_src_ui(self):
        with open(os.path.join(REPO, "default.project.json"), encoding="utf-8") as fh:
            proj = json.load(fh)
        sg = proj["tree"].get("StarterGui")
        self.assertIsInstance(sg, dict)
        self.assertEqual(sg.get("$className"), "StarterGui")
        path = sg.get("$path")
        self.assertTrue(path == "src/ui" or path == {"optional": "src/ui"}, sg)

    def test_content_luau_wires_v9_ui_subcommands(self):
        with open(os.path.join(REPO, "kit", "cmd", "content.luau"), encoding="utf-8") as fh:
            src = fh.read()
        expected = {
            "align": "kit/ui/align.py",
            "svg": "kit/ui/svg_render.py",
            "surface": "kit/ui/surface.py",
            "paint": "kit/ui/paint.py",
            "decompose": "kit/ui/decompose.py",
            "relight": "kit/ui/relight.py",
            "coherence": "kit/ui/coherence.py",
            "typecraft": "kit/ui/typecraft.py",
        }
        for sub, script in expected.items():
            self.assertIn(f'sub == "{sub}"', src, f"missing subcommand branch for {sub}")
            self.assertIn(f'{sub} = "{script}"', src, f"missing dispatch entry for {sub} -> {script}")


class TestRefsFixes(unittest.TestCase):
    def test_wikimedia_compliant_user_agent(self):
        ua = refs.UA["User-Agent"]
        self.assertIn("ParallaxUIKit/", ua)
        self.assertIn("http", ua)
        self.assertNotIn("Mozilla/5.0 (roblox-kit", ua)

    def test_ssl_error_falls_back_to_curl_schannel(self):
        ssl_err = urllib.error.URLError(ssl.SSLCertVerificationError("CERTIFICATE_VERIFY_FAILED"))
        with mock.patch.object(refs.urllib.request, "urlopen", side_effect=ssl_err), \
             mock.patch.object(refs, "_fetch_via_curl", return_value=(b'{"ok": true}', 200)) as m_curl:
            data = refs.fetch_json("https://commons.wikimedia.org/w/api.php?action=query")
            self.assertEqual(data, {"ok": True})
            m_curl.assert_called_once()

    def test_http_429_retries_with_polite_backoff(self):
        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"retried": 1}'

        err_429 = urllib.error.HTTPError(
            "https://commons.wikimedia.org/w/api.php",
            429,
            "Too Many Requests",
            {"Retry-After": "0.1"},
            io.BytesIO(b""),
        )
        with mock.patch.object(refs.urllib.request, "urlopen", side_effect=[err_429, err_429, _Resp()]) as m_open, \
             mock.patch.object(refs.time, "sleep") as m_sleep:
            data = refs.fetch_json("https://commons.wikimedia.org/w/api.php")
            self.assertEqual(data, {"retried": 1})
            self.assertEqual(m_open.call_count, 3)
            self.assertEqual(m_sleep.call_count, 2)

    def test_wiki_flag_skips_steam_search_unless_steam_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_path = os.path.join(tmp, "sample.png")
            Image.new("RGB", (1920, 1080), (40, 60, 80)).save(img_path)
            with mock.patch.object(refs, "steam_candidates", return_value=([], "steam skipped")) as m_steam, \
                 mock.patch.object(refs, "wiki_candidates", return_value=([
                     {"source": "wiki:commons.wikimedia.org", "title": "File:Gauge.png",
                      "url": "https://upload.wikimedia.org/gauge.png", "size": [1920, 1080],
                      "page": "https://commons.wikimedia.org/wiki/File:Gauge.png"}
                 ], "wiki ok")) as m_wiki, \
                 mock.patch.object(refs, "fetch_bytes", return_value=open(img_path, "rb").read()), \
                 mock.patch.object(sys, "argv", [
                     "refs.py", "brass", "Bourdon gauge", "pressure dial",
                     "--wiki", "commons.wikimedia.org", "--refs", tmp,
                 ]):
                rc = refs.main()
            self.assertEqual(rc, 0)
            m_steam.assert_not_called()
            m_wiki.assert_called()


class TestDirectFixes(unittest.TestCase):
    def test_draft_identity_emits_valid_motion_shape_and_contrast(self):
        d = {"name": "manifold", "game": None, "context": {"pitch": "deep sea brass diving bell"}}
        x = {
            "key": "A",
            "title": "Brass Manifold",
            "big_idea": "the HUD IS a riveted naval-brass pressure manifold",
            "axes": {"space": "hybrid", "volume": "quiet", "material": "metal", "voice": "world"},
            "verb": "pressurizes and snaps needles to redline",
            "signature_moment": {"name": "Hull Crush", "beats": [["0.00", "needle trembles"]]},
            "type_voice": {"display": "Oswald", "body": "RobotoCondensed"},
            # Deliberately give a low-contrast support color (#182228 on #0d181c) to test contrast sanity!
            "palette": {"ground": "#0d181c", "ink": "#f2e8cf", "accent": "#d94b34", "support": "#182228", "why": "deep hull brass"},
            "shape": {"line": "accent", "line2": "support", "fill": "ground", "glow": 0, "corner": 0, "width": 2},
            "not": ["not neon", "not flat"],
            "sources": [{"what": "Mark V diving gauge", "kind": "instrument", "look_for": "brass bezel"}],
        }
        ident = direct.draft_identity(d, x, "bathysphere")
        # 1) motion.enter must be {type, duration, ease}
        enter = ident["motion"]["enter"]
        self.assertIsInstance(enter, dict)
        self.assertIn(enter["type"], ("fade", "rise", "pop", "slam", "swell", "drop", "wipe", "sweep", "typewriter"))
        self.assertIsInstance(enter["duration"], (int, float))
        self.assertIn(enter["ease"], ("quad", "sine", "back", "expo", "linear", "elastic"))
        # 2) shape color keys must ALL be #rrggbb hex strings (never token names or ints)
        for key in ("line", "line2", "fill", "glow"):
            val = ident["shape"][key]
            self.assertIsInstance(val, str, f"shape.{key} must be str, got {val!r}")
            self.assertIsNotNone(direct.hex_rgb(val), f"shape.{key} is not valid #rrggbb: {val!r}")
        self.assertIsInstance(ident["shape"]["corner"], str)
        # 3) muted / danger / good contrast sanity against bg
        bg = direct.hex_rgb(ident["tokens"]["bg"])
        self.assertGreaterEqual(direct._wcag_contrast(direct.hex_rgb(ident["tokens"]["muted"]), bg), 4.5)
        self.assertGreaterEqual(direct._wcag_contrast(direct.hex_rgb(ident["tokens"]["danger"]), bg), 3.0)
        self.assertGreaterEqual(direct._wcag_contrast(direct.hex_rgb(ident["tokens"]["good"]), bg), 3.0)

    def test_line_element_supports_both_points_and_x1_y1_x2_y2(self):
        pal = {"ink": "#ffffff", "accent": "#ff4422"}
        im_pts = direct.draw_element({"kind": "line", "points": [[100, 100], [500, 100]], "color": "ink", "width": 4}, pal, {})
        im_xy = direct.draw_element({"kind": "line", "x1": 100, "y1": 100, "x2": 500, "y2": 100, "color": "ink", "width": 4}, pal, {})
        self.assertIsNotNone(im_pts.getbbox())
        self.assertEqual(im_pts.tobytes(), im_xy.tobytes())


class TestFuzzAndVaultFixes(unittest.TestCase):
    def test_fuzz_respects_allocated_number_cells(self):
        def _n(name, cls, attrs=None, kids=()):
            return {"Name": name, "ClassName": cls, "Properties": {"Attributes": {"Attributes": attrs or {}}}, "Children": list(kids)}

        # Allocated capacity via Kit_DigitCells + hidden pre-allocated cells C1..C7 for "46959" (5 chars -> needs 7)
        enough = _n(
            "Depth",
            "Frame",
            attrs={"Kit_Digits": {"String": "brass/dg"}, "Kit_Number": {"String": "46959"}, "Kit_DigitCells": {"Float64": 7}},
            kids=[_n(f"C{i}", "ImageLabel") for i in range(1, 8)],
        )
        # Already at 7-digit max ("9,999,999") with 9 cells -> passes without requiring 11
        at_max = _n(
            "MaxVal",
            "Frame",
            attrs={"Kit_Digits": {"String": "brass/dg"}, "Kit_Number": {"String": "9,999,999"}},
            kids=[_n(f"C{i}", "ImageLabel") for i in range(1, 10)],
        )
        # Under-allocated (only 5 cells for "46959") -> still flagged
        short = _n(
            "Short",
            "Frame",
            attrs={"Kit_Digits": {"String": "brass/dg"}, "Kit_Number": {"String": "46959"}},
            kids=[_n(f"C{i}", "ImageLabel") for i in range(1, 6)],
        )
        model = {"Children": [_n("Hud", "Frame", kids=[enough, at_max, short])]}
        _, narrow = fuzz.edge(model, "max")
        self.assertEqual([p for p, _ in narrow], ["Hud.Short"])

    def test_vault_strips_png_extension_in_provenance_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "PROVENANCE.md"), "w", encoding="utf-8") as fh:
                fh.write(
                    "| piece | source |\n"
                    "| --- | --- |\n"
                    "| `badge.png` | hand crafted emblem |\n"
                    "| seal.PNG | woodblock stamp |\n"
                    "| frame_0.png..frame_2.png | flipbook frames |\n\n"
                    "## crest.png\n"
                    "description: sculpted brass crest\n"
                )
            rows = vault.provenance(tmp)
            self.assertEqual(rows.get("badge"), "hand crafted emblem")
            self.assertEqual(rows.get("seal"), "woodblock stamp")
            self.assertEqual(rows.get("frame_0"), "flipbook frames")
            self.assertEqual(rows.get("frame_2"), "flipbook frames")
            self.assertIn("sculpted brass crest", rows.get("crest", ""))


class TestPreviewFixes(unittest.TestCase):
    def test_uiflexitem_grow_expands_widths_in_horizontal_list(self):
        model = {
            "ClassName": "ScreenGui",
            "Properties": {},
            "Children": [{
                "ClassName": "Frame",
                "Name": "Row",
                "Properties": {"Size": {"UDim2": [[0, 600], [0, 60]]}, "Position": {"UDim2": [[0, 0], [0, 0]]}},
                "Children": [
                    {"ClassName": "UIListLayout", "Name": "Layout",
                     "Properties": {"FillDirection": "Horizontal", "Padding": {"UDim": [0, 10]}}},
                    {"ClassName": "Frame", "Name": "Icon",
                     "Properties": {"Size": {"UDim2": [[0, 50], [0, 40]]}, "LayoutOrder": 1}},
                    {"ClassName": "Frame", "Name": "GrowA",
                     "Properties": {"Size": {"UDim2": [[0, 100], [0, 40]]}, "LayoutOrder": 2},
                     "Children": [{"ClassName": "UIFlexItem", "Name": "Flex", "Properties": {"FlexMode": "Grow"}}]},
                    {"ClassName": "Frame", "Name": "GrowB",
                     "Properties": {"Size": {"UDim2": [[0, 100], [0, 40]]}, "LayoutOrder": 3},
                     "Children": [{"ClassName": "UIFlexItem", "Name": "Flex",
                                   "Properties": {"FlexMode": "Custom", "GrowRatio": 2, "ShrinkRatio": 0}}]},
                ],
            }],
        }
        lay = preview.layout_screen(model, 1920, 1080)
        rects = {path: box for _inst, box, _clip, path in lay.order}
        # Spare = 600 - (50 + 100 + 100) - 2*10 = 330 -> GrowA gets +110 (210), GrowB gets +220 (320)
        self.assertAlmostEqual(rects["Row.Icon"][2], 50, delta=0.5)
        self.assertAlmostEqual(rects["Row.GrowA"][2], 210, delta=0.5)
        self.assertAlmostEqual(rects["Row.GrowB"][2], 320, delta=0.5)

    def test_opaque_parent_frame_plate_masks_busy_contrast(self):
        with tempfile.TemporaryDirectory() as art:
            os.makedirs(os.path.join(art, "demo"))
            # Textured opaque plate (high contrast grain so raw lum.std() >= 0.04, fully opaque alpha=255)
            plate_im = Image.new("RGBA", (120, 80), (22, 22, 26, 255))
            d = ImageDraw.Draw(plate_im)
            for x in range(0, 120, 6):
                d.line([(x, 0), (x, 80)], fill=(120, 120, 130, 255), width=2)
            plate_im.save(os.path.join(art, "demo", "frame.png"))
            old_art = preview.ART_DIR
            preview.ART_DIR = art
            preview._art_cache.clear()
            preview._art_meta_cache.clear()
            try:
                model = {
                    "ClassName": "ScreenGui",
                    "Properties": {},
                    "Children": [{
                        "ClassName": "Frame",
                        "Name": "Card",
                        "Properties": {"BackgroundTransparency": 1, "Size": {"UDim2": [[0, 300], [0, 120]]},
                                       "Position": {"UDim2": [[0, 100], [0, 100]]}},
                        "Children": [
                            {"ClassName": "ImageLabel", "Name": "Plate",
                             "Properties": {"Size": {"UDim2": [[1, 0], [1, 0]]}, "BackgroundTransparency": 1,
                                            "ImageTransparency": 0, "ZIndex": 1,
                                            "Attributes": {"Attributes": {"KitArt": {"String": "demo/frame"}}}}},
                            {"ClassName": "TextLabel", "Name": "Title",
                             "Properties": {"Size": {"UDim2": [[0, 220], [0, 40]]}, "Position": {"UDim2": [[0, 40], [0, 40]]},
                                            "BackgroundTransparency": 1, "Text": "MANIFOLD", "TextSize": 22,
                                            "TextColor3": {"Color3": [0.95, 0.92, 0.86]}, "ZIndex": 2}},
                        ],
                    }],
                }
                _, checks = preview.draw_screen(model, 1920, 1080)
                self.assertFalse(any(c[0] == "busy_contrast" and c[1] == "Card.Title" for c in checks), checks)
            finally:
                preview.ART_DIR = old_art
                preview._art_cache.clear()
                preview._art_meta_cache.clear()

    def test_clipped_children_inside_clip_true_are_not_flagged_offscreen(self):
        model = {
            "ClassName": "ScreenGui",
            "Properties": {},
            "Children": [{
                "ClassName": "Frame",
                "Name": "Compass",
                "Properties": {"ClipsDescendants": True, "BackgroundTransparency": 1,
                               "Size": {"UDim2": [[0, 600], [0, 44]]},
                               "Position": {"UDim2": [[0, 660], [0, 24]]}},
                "Children": [{
                    "ClassName": "Frame",
                    "Name": "Strip",
                    "Properties": {"BackgroundTransparency": 1,
                                   "Size": {"UDim2": [[0, 2400], [0, 44]]},
                                   "Position": {"UDim2": [[0, -900], [0, 0]]}},
                    "Children": [
                        {"ClassName": "TextLabel", "Name": "L0",
                         "Properties": {"BackgroundTransparency": 1, "Text": "N", "TextSize": 18,
                                        "Size": {"UDim2": [[0, 48], [0, 24]]}, "Position": {"UDim2": [[0, 0], [0, 2]]}}},
                        {"ClassName": "TextLabel", "Name": "L360",
                         "Properties": {"BackgroundTransparency": 1, "Text": "N", "TextSize": 18,
                                        "Size": {"UDim2": [[0, 48], [0, 24]]}, "Position": {"UDim2": [[0, 1176], [0, 2]]}}},
                    ],
                }],
            }],
        }
        _, checks = preview.draw_screen(model, 1920, 1080)
        self.assertFalse(any(c[0] == "offscreen" for c in checks), checks)

    def test_invisible_transparent_damage_container_skipped_in_squint(self):
        model = {
            "ClassName": "ScreenGui",
            "Properties": {},
            "Children": [{
                "ClassName": "Frame",
                "Name": "Root",
                "Properties": {"BackgroundTransparency": 1, "Size": {"UDim2": [[1, 0], [1, 0]]}},
                "Children": [
                    {"ClassName": "Frame", "Name": "Damage",
                     "Properties": {"BackgroundTransparency": 1, "Size": {"UDim2": [[0, 300], [0, 300]]},
                                    "Position": {"UDim2": [[0.5, -150], [0.5, -150]]}},
                     "Children": [{"ClassName": "Frame", "Name": "Wedge",
                                   "Properties": {"Visible": False, "BackgroundTransparency": 0,
                                                  "Size": {"UDim2": [[0, 300], [0, 300]]}}}]},
                    {"ClassName": "TextLabel", "Name": "FocusReadout",
                     "Properties": {"BackgroundTransparency": 0, "BackgroundColor3": {"Color3": [0.1, 0.1, 0.1]},
                                    "Text": "1200M", "TextSize": 36, "Size": {"UDim2": [[0, 180], [0, 60]]},
                                    "Position": {"UDim2": [[0, 40], [0, 960]]}}},
                ],
            }],
        }
        boxes = {
            "Root": (0, 0, 1920, 1080),
            "Root.Damage": (810, 390, 300, 300),
            "Root.FocusReadout": (40, 960, 180, 60),
        }
        filtered = preview.visible_squint_boxes(model, boxes, "Root.FocusReadout")
        self.assertNotIn("Root.Damage", filtered)
        self.assertIn("Root.FocusReadout", filtered)

    def test_safe_inset_flags_border_clip_and_passes_inset_child(self):
        with tempfile.TemporaryDirectory() as art:
            os.makedirs(os.path.join(art, "brass"))
            Image.new("RGBA", (64, 64), (40, 35, 25, 255)).save(os.path.join(art, "brass", "frame.png"))
            with open(os.path.join(art, "brass", "art.json"), "w", encoding="utf-8") as fh:
                json.dump({"frame": {"size": [64, 64], "slice": [20, 20, 44, 44], "safe_inset": [20, 16, 20, 16]}}, fh)
            old_art = preview.ART_DIR
            preview.ART_DIR = art
            preview._art_cache.clear()
            preview._art_meta_cache.clear()
            try:
                def make_screen(child_x, child_y):
                    return {
                        "ClassName": "ScreenGui",
                        "Properties": {},
                        "Children": [{
                            "ClassName": "Frame",
                            "Name": "Odometer",
                            "Properties": {"BackgroundTransparency": 1, "Size": {"UDim2": [[0, 240], [0, 80]]},
                                           "Position": {"UDim2": [[0, 200], [0, 200]]}},
                            "Children": [
                                {"ClassName": "ImageLabel", "Name": "Plate",
                                 "Properties": {"Size": {"UDim2": [[1, 0], [1, 0]]}, "BackgroundTransparency": 1,
                                                "ScaleType": "Slice", "SliceCenter": {"Rect": [[20, 20], [44, 44]]},
                                                "ZIndex": 1,
                                                "Attributes": {"Attributes": {"KitArt": {"String": "brass/frame"}}}}},
                                {"ClassName": "TextLabel", "Name": "Depth",
                                 "Properties": {"Size": {"UDim2": [[0, 140], [0, 32]]},
                                                "Position": {"UDim2": [[0, child_x], [0, child_y]]},
                                                "BackgroundTransparency": 1, "Text": "4,200 M", "TextSize": 24,
                                                "TextXAlignment": "Left",
                                                "TextColor3": {"Color3": [1, 1, 1]}, "ZIndex": 2}},
                            ],
                        }],
                    }

                # Child at x=4 encroaches into safe_inset left=20 -> border_clip!
                _, bad_checks = preview.draw_screen(make_screen(4, 24), 1920, 1080)
                self.assertTrue(any(c[0] == "border_clip" and c[1] == "Odometer.Depth" for c in bad_checks), bad_checks)
                # Child at x=28, y=24 sits cleanly inside safe_inset [20, 16, 20, 16] -> no border_clip!
                _, good_checks = preview.draw_screen(make_screen(28, 24), 1920, 1080)
                self.assertFalse(any(c[0] == "border_clip" for c in good_checks), good_checks)
            finally:
                preview.ART_DIR = old_art
                preview._art_cache.clear()
                preview._art_meta_cache.clear()


if __name__ == "__main__":
    unittest.main()
