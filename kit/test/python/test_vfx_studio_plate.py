"""Tests for kit/vfx/studio_plate.py and showcase.py --studio / --orbit integration."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
STUDIO_PLATE_PY = os.path.join(ROOT, "kit", "vfx", "studio_plate.py")
SHOWCASE_PY = os.path.join(ROOT, "kit", "vfx", "showcase.py")


def _load_mod(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


SP = _load_mod("vfx_studio_plate_test", STUDIO_PLATE_PY)
SC = _load_mod("vfx_showcase_studio_test", SHOWCASE_PY)


def _make_studio_frame(
    path: str,
    bg: tuple[int, int, int] = (12, 15, 22),
    blobs: list[tuple[int, int, int, tuple[int, int, int]]] | None = None,
    size: tuple[int, int] = (640, 360),
) -> str:
    """Create a synthetic 16:9 studio VFX frame with clean cyclorama backdrop and glowing accents."""
    img = Image.new("RGB", size, bg)
    draw = ImageDraw.Draw(img)
    for cx, cy, r, col in (blobs or []):
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, format="PNG")
    return path


class TestStudioPlate(unittest.TestCase):
    def test_extract_palette_swatches_dark_cyclorama_ignores_background(self):
        with tempfile.TemporaryDirectory(prefix="sp_pal_") as tmp:
            hero = _make_studio_frame(
                os.path.join(tmp, "hero.png"),
                bg=(11, 13, 19),
                blobs=[
                    (220, 175, 42, (255, 195, 45)),   # gold
                    (320, 180, 46, (35, 220, 245)),   # cyan
                    (420, 175, 40, (230, 55, 150)),   # magenta
                    (280, 120, 34, (130, 75, 245)),   # violet
                    (370, 230, 34, (245, 70, 45)),    # crimson
                ],
            )
            swatches = SP.extract_palette_swatches(hero, count=5)
            self.assertEqual(len(swatches), 5)
            for sw in swatches:
                self.assertRegex(sw["hex"], r"^#[0-9A-F]{6}$")
                r, g, b = sw["rgb"]
                # None of the swatches should collapse to near-black obsidian cyclorama background.
                bg_dist = ((r - 11) ** 2 + (g - 13) ** 2 + (b - 19) ** 2) ** 0.5
                self.assertGreater(bg_dist, 40.0, f"swatch too close to dark cyclorama: {sw}")

    def test_extract_palette_swatches_light_cyclorama_and_monochrome_fallback(self):
        with tempfile.TemporaryDirectory(prefix="sp_pal_mono_") as tmp:
            light_hero = _make_studio_frame(
                os.path.join(tmp, "light_hero.png"),
                bg=(198, 195, 190),
                blobs=[
                    (300, 180, 50, (25, 90, 210)),
                    (360, 170, 36, (235, 85, 30)),
                ],
            )
            sw_light = SP.extract_palette_swatches(light_hero, count=5)
            self.assertEqual(len(sw_light), 5)
            self.assertTrue(any(sw["rgb"][2] > 150 and sw["rgb"][0] < 90 for sw in sw_light), sw_light)

            mono_hero = _make_studio_frame(
                os.path.join(tmp, "mono_hero.png"),
                bg=(10, 11, 15),
                blobs=[(320, 180, 24, (220, 224, 232))],
            )
            sw_mono = SP.extract_palette_swatches(mono_hero, count=5)
            self.assertEqual(len(sw_mono), 5)
            for sw in sw_mono:
                self.assertRegex(sw["hex"], r"^#[0-9A-F]{6}$")

    def test_build_studio_hero_gif_borderless_960x540_loop0(self):
        with tempfile.TemporaryDirectory(prefix="sp_gif_") as tmp:
            frames = []
            for i in range(8):
                p = _make_studio_frame(
                    os.path.join(tmp, f"hero_{i + 1:03d}.png"),
                    bg=(10, 12, 18),
                    blobs=[(200 + i * 30, 180, 28 + i * 3, (40, 210, 240))],
                )
                frames.append(p)
            out_gif = os.path.join(tmp, "test_studio_hero.gif")
            res = SP.build_studio_hero_gif(frames, out_gif, size=(960, 540), fps=24)
            self.assertTrue(res["ok"], res)
            self.assertEqual((res["width"], res["height"]), (960, 540))
            self.assertEqual(res["frames"], 8)
            self.assertTrue(os.path.isfile(out_gif))

            with Image.open(out_gif) as gif:
                self.assertEqual(gif.size, (960, 540))
                self.assertEqual(gif.n_frames, 8)
                self.assertEqual(gif.info.get("loop"), 0)
                # Zero overlaid HUD badges in top-left / top-right corners (must stay dark backdrop).
                rgb0 = gif.convert("RGB")
                for cx, cy in ((20, 20), (940, 20), (20, 520), (940, 520)):
                    r, g, b = rgb0.getpixel((cx, cy))
                    self.assertLess(max(r, g, b), 45, f"unexpected overlay pixel at {(cx, cy)}: {(r, g, b)}")

    def test_build_studio_plate_2400x1350_matte_clean_hero_and_bottom_captions(self):
        with tempfile.TemporaryDirectory(prefix="sp_plate_") as tmp:
            onset = _make_studio_frame(os.path.join(tmp, "b1.png"), blobs=[(320, 180, 22, (60, 190, 240))])
            climax = _make_studio_frame(
                os.path.join(tmp, "b2.png"),
                blobs=[
                    (320, 180, 58, (35, 225, 245)),
                    (320, 180, 26, (255, 205, 70)),
                    (385, 160, 20, (235, 65, 155)),
                ],
            )
            resolve = _make_studio_frame(os.path.join(tmp, "b3.png"), blobs=[(320, 180, 32, (95, 120, 220))])
            light = _make_studio_frame(
                os.path.join(tmp, "light.png"),
                bg=(208, 206, 202),
                blobs=[(320, 180, 56, (20, 140, 195)), (320, 180, 24, (235, 155, 30))],
            )

            out_png = os.path.join(tmp, "my_effect_studio_plate.png")
            res = SP.build_studio_plate(
                hero_path=climax,
                beat_paths=[onset, climax, resolve],
                light_path=light,
                out_png=out_png,
                title="ASTRAL CONVERGENCE",
                subtitle="Arcane Burst · Pure-VFX Studio Breakdown · Parallax",
                metrics_line="DUR 2.40s · 14 LAYERS · 58 FRAMES @ 24 FPS · ORBIT 14° · ROBLOX PARITY",
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual((res["width"], res["height"]), (2400, 1350))
            self.assertEqual(len(res["swatches"]), 5)
            self.assertEqual(res["labels"], ["01 · ONSET", "02 · CLIMAX", "03 · RESOLVE", "04 · STUDIO LIGHT"])
            # Captions MUST sit strictly below the strip images (never overlaid on artwork).
            self.assertGreater(res["caption_y"], res["strip_y"] + res["strip_tile_size"][1])

            with Image.open(out_png) as plate:
                self.assertEqual(plate.size, (2400, 1350))
                # Outer 44px matte corners must be exact #090b10.
                for pt in ((10, 10), (2390, 10), (10, 1340), (2390, 1340)):
                    self.assertEqual(plate.getpixel(pt), SP.MATTE_BG)
                # Hero panel must have ZERO overlaid text/badges: corners of hero panel stay clean studio backdrop.
                hx0, hy0, hx1, hy1 = res["hero_box"]
                for pt in ((hx0 + 18, hy0 + 18), (hx1 - 18, hy0 + 18), (hx0 + 18, hy1 - 18)):
                    r, g, b = plate.getpixel(pt)
                    self.assertLess(max(r, g, b), 35, f"overlay detected inside hero panel at {pt}: {(r, g, b)}")

    def test_build_gallery_sheet_2400x1500_clean_cards(self):
        with tempfile.TemporaryDirectory(prefix="sp_gal_") as tmp:
            items = []
            colors = [
                (40, 210, 240),
                (250, 175, 40),
                (230, 65, 145),
                (110, 235, 130),
                (145, 95, 245),
                (245, 90, 55),
            ]
            for i, col in enumerate(colors):
                p = _make_studio_frame(
                    os.path.join(tmp, f"item_{i}.png"),
                    bg=(11, 14, 21),
                    blobs=[(320, 180, 55, col)],
                )
                items.append({"image": p, "title": f"EFFECT {i + 1:02d}", "subtitle": "Studio Dark · Roblox Parity"})

            out_png = os.path.join(tmp, "gallery_sheet.png")
            res = SP.build_gallery_sheet(
                items,
                out_png,
                cols=3,
                title="PARALLAX VFX — STUDIO SHOWCASE",
                subtitle="6 Pure-VFX Captures · Zero HUD Overlays",
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual((res["width"], res["height"]), (2400, 1500))
            self.assertEqual(res["count"], 6)
            self.assertEqual((res["cols"], res["rows"]), (3, 2))
            for card in res["cards"]:
                self.assertGreater(card["caption_y"], card["image_box"][3])

            with Image.open(out_png) as img:
                self.assertEqual(img.size, (2400, 1500))
                self.assertEqual(img.getpixel((12, 12)), SP.MATTE_BG)

    def test_export_mp4_if_available_graceful_when_ffmpeg_missing(self):
        with tempfile.TemporaryDirectory(prefix="sp_mp4_") as tmp:
            f0 = _make_studio_frame(os.path.join(tmp, "f0.png"), blobs=[(320, 180, 30, (80, 200, 240))])
            out_mp4 = os.path.join(tmp, "out.mp4")
            with mock.patch.object(SP.shutil, "which", return_value=None):
                res = SP.export_mp4_if_available([f0], out_mp4, fps=24)
            self.assertFalse(res["ok"])
            self.assertTrue(res["skipped"])
            self.assertFalse(os.path.isfile(out_mp4))


class TestShowcaseStudioWiring(unittest.TestCase):
    def test_build_record_url_studio_and_backward_compat(self):
        url_dark = SC.build_record_url(
            "solar_bloom",
            ["hero"],
            port=8111,
            fps=24,
            clean=True,
            sky="studio_dark",
            studio=True,
            noactor=True,
            orbit=14.0,
        )
        self.assertIn("studio=1", url_dark)
        self.assertIn("noactor=1", url_dark)
        self.assertIn("clean=1", url_dark)
        self.assertIn("sky=studio_dark", url_dark)
        self.assertIn("orbit=14", url_dark)

        url_light = SC.build_record_url(
            "solar_bloom",
            ["hero"],
            port=8111,
            fps=24,
            clean=True,
            sky="studio_light",
            studio=True,
            noactor=True,
            orbit=0.0,
        )
        self.assertIn("studio=1", url_light)
        self.assertIn("noactor=1", url_light)
        self.assertIn("clean=1", url_light)
        self.assertIn("sky=studio_light", url_light)
        self.assertIn("orbit=0", url_light)

        url_legacy = SC.build_record_url("solar_bloom", ["hero", "side"], port=8111, fps=24)
        self.assertNotIn("studio=", url_legacy)
        self.assertNotIn("noactor=", url_legacy)
        self.assertNotIn("orbit=", url_legacy)
        self.assertEqual(
            url_legacy,
            "http://127.0.0.1:8111/lib/index.html?name=solar_bloom&view=hero&record=1&views=hero,side&fps=24",
        )

    def test_run_showcase_studio_skip_record_end_to_end(self):
        with tempfile.TemporaryDirectory(prefix="sc_studio_") as tmp:
            effects_dir = os.path.join(tmp, "effects")
            booth_dir = os.path.join(tmp, "booth")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(effects_dir, exist_ok=True)

            preset = {
                "version": 3,
                "name": "studio_demo_fx",
                "category": "energy_burst",
                "duration": 1.0,
                "booth": {"views": ["hero"], "sky": "studio_dark", "stage": "studio"},
                "layers": [
                    {
                        "id": "core_ring",
                        "kind": "mesh",
                        "shape": "ring_band",
                        "at": 0.1,
                        "life": 0.7,
                        "color": [0.2, 0.85, 0.98],
                        "opacity": 0.85,
                    }
                ],
            }
            preset_path = os.path.join(effects_dir, "studio_demo_fx.json")
            with open(preset_path, "w", encoding="utf-8") as fh:
                json.dump(preset, fh)

            dark_dir = os.path.join(booth_dir, "studio_demo_fx_studio_dark_play")
            light_dir = os.path.join(booth_dir, "studio_demo_fx_studio_light_play")
            for i in range(1, 13):
                # Smooth onset -> climax (frame 6) -> resolve envelope with rich contrast & zero whiteout
                env = max(0.15, 1.0 - abs(i - 6) / 6.5)
                r_main = int(round(18 + 48 * env))
                _make_studio_frame(
                    os.path.join(dark_dir, f"hero_{i:03d}.png"),
                    bg=(10, 12, 18),
                    blobs=[
                        (320, 180, r_main, (25, int(175 * env + 40), int(215 * env + 30))),
                        (320, 180, max(6, r_main // 3), (235, int(155 * env + 40), 35)),
                    ],
                )
                # Realistic studio_light cyclorama has soft architectural gradient + dark-rimmed VFX silhouette
                light_img = Image.new("RGB", (640, 360), (206, 204, 200))
                ldraw = ImageDraw.Draw(light_img)
                # Subtle architectural floor/cyclorama tonal gradient
                for y in range(360):
                    shade = int(round(196 + 22 * (1.0 - abs(y - 165) / 195.0)))
                    ldraw.line([(0, y), (639, y)], fill=(shade, shade - 2, shade - 5))
                if i > 1:
                    r_outer = int(round(48 + 76 * env))
                    r_inner = max(14, r_outer // 2)
                    ldraw.ellipse([320 - r_outer, 180 - r_outer, 320 + r_outer, 180 + r_outer], fill=(18, 42, 78))
                    ldraw.ellipse([320 - r_inner, 180 - r_inner, 320 + r_inner, 180 + r_inner], fill=(225, 118, 22))
                os.makedirs(light_dir, exist_ok=True)
                light_img.save(os.path.join(light_dir, f"hero_{i:03d}.png"), format="PNG")

            fake_cg = {"status": "pass", "problems": [], "warnings": [], "metrics": {}, "summary": "pass"}
            with (
                mock.patch.object(SC.PG, "check_preset", return_value={"problems": [], "warnings": []}),
                mock.patch.object(SC, "_run_lune_expand", side_effect=[(True, "ok"), (True, json.dumps(preset))]),
                mock.patch.object(SC, "_run_director_lint", return_value=(True, {"summary": "pass"})),
                mock.patch.object(SC.CG, "evaluate", return_value=fake_cg),
                mock.patch.object(SC.SP.shutil, "which", return_value=None),
            ):
                res = SC.run_showcase(
                    "studio_demo_fx",
                    out_dir=out_dir,
                    fps=24,
                    skip_record=True,
                    effects_dir=effects_dir,
                    booth_dir=booth_dir,
                    studio=True,
                )

            self.assertEqual(res["status"], "pass", res)
            self.assertTrue(res["studio"])
            self.assertEqual(res["orbit"], 14.0)
            self.assertEqual(res["gif_duration_ms"], 30)
            self.assertAlmostEqual(res["studio_fps"], 33.333, places=2)
            self.assertIn("studio_hero_gif", res["outputs"])
            self.assertIn("studio_plate_png", res["outputs"])
            self.assertIn("motion_strip_png", res["outputs"])
            self.assertIn("craft_report", res["outputs"])
            self.assertTrue(os.path.isfile(res["outputs"]["studio_hero_gif"]))
            self.assertTrue(os.path.isfile(res["outputs"]["studio_plate_png"]))
            self.assertTrue(os.path.isfile(res["outputs"]["motion_strip_png"]))

            with Image.open(res["outputs"]["studio_hero_gif"]) as gif:
                self.assertEqual(gif.size, (960, 540))
                self.assertEqual(gif.n_frames, 12)
                self.assertEqual(gif.info.get("duration"), 30)
            with Image.open(res["outputs"]["studio_plate_png"]) as plate:
                self.assertEqual(plate.size, (2400, 1350))
            with Image.open(res["outputs"]["motion_strip_png"]) as mstrip:
                self.assertEqual(mstrip.size[0], 2400)

    def test_cli_main_studio_and_orbit_flags(self):
        captured: dict[str, object] = {}

        def _fake_run_showcase(**kwargs):
            captured.update(kwargs)
            return {"schema": 1, "status": "pass", "summary": "ok"}

        with mock.patch.object(SC, "run_showcase", side_effect=_fake_run_showcase):
            rc = SC.main(["demo_fx", "--studio", "--orbit", "20", "--skip-record"])
        self.assertEqual(rc, 0)
        self.assertTrue(captured["studio"])
        self.assertEqual(captured["orbit"], 20.0)
        self.assertTrue(captured["skip_record"])

        captured.clear()
        with mock.patch.object(SC, "run_showcase", side_effect=_fake_run_showcase):
            rc2 = SC.main(["demo_fx", "--studio"])
        self.assertEqual(rc2, 0)
        self.assertTrue(captured["studio"])
        self.assertIsNone(captured["orbit"])  # run_showcase defaults None -> 14.0 when studio=True

    def test_metaphor_subtitle_rendering_and_dim_grey_swatch_skip(self):
        preset_with_metaphor = {
            "version": 3,
            "name": "celestial_orrery",
            "duration": 2.4,
            "layers": [{"id": "a", "kind": "mesh"}],
            "meta": {
                "uniqueness_brief": {
                    "metaphor": "Clockwork Brass Astronomical Orrery & Star-Chart Orbit",
                }
            },
        }
        title, sub, _ = SC._studio_plate_copy("celestial_orrery", preset_with_metaphor, 58, 24, 14.0)
        self.assertEqual(title, "CELESTIAL ORRERY")
        self.assertIn("Clockwork Brass Astronomical Orrery & Star-Chart Orbit", sub)
        self.assertNotIn("Real Time Vfx", sub)

        # Fallback without metaphor still avoids ugly "Real Time Vfx"
        _, sub_fallback, _ = SC._studio_plate_copy("minimal_fx", {"version": 3, "duration": 1.0, "layers": []}, 24, 24, 14.0)
        self.assertNotIn("Real Time Vfx", sub_fallback)
        self.assertIn("Pure-VFX Studio Breakdown", sub_fallback)

        with tempfile.TemporaryDirectory(prefix="sp_meta_sw_") as tmp:
            # Frame with dark obsidian backdrop + large dim grey floor patch + vivid gold/cyan/ruby accents
            img = Image.new("RGB", (640, 360), (9, 11, 16))
            draw = ImageDraw.Draw(img)
            draw.rectangle([0, 220, 640, 360], fill=(34, 37, 44))  # dim dark-grey studio floor shadow
            draw.ellipse([180, 110, 290, 220], fill=(248, 192, 48))  # antique gold
            draw.ellipse([280, 110, 390, 220], fill=(32, 215, 240))  # electric cyan
            draw.ellipse([380, 110, 490, 220], fill=(228, 52, 118))  # ruby magenta
            hero_p = os.path.join(tmp, "hero.png")
            img.save(hero_p, format="PNG")

            swatches = SP.extract_palette_swatches(hero_p, count=5)
            self.assertEqual(len(swatches), 5)
            for sw in swatches:
                r, g, b = sw["rgb"]
                # Verify dim grey floor shadow (34, 37, 44) is NOT emitted as a swatch
                grey_dist = ((r - 34) ** 2 + (g - 37) ** 2 + (b - 44) ** 2) ** 0.5
                self.assertGreater(grey_dist, 30.0, f"dim grey background leaked into swatches: {swatches}")

            out_plate = os.path.join(tmp, "celestial_orrery_studio_plate.png")
            res = SP.build_studio_plate(
                hero_path=hero_p,
                beat_paths=[hero_p, hero_p, hero_p],
                light_path=hero_p,
                out_png=out_plate,
                title="CELESTIAL ORRERY",
                subtitle="",
                preset_doc=preset_with_metaphor,
            )
            self.assertTrue(res["ok"], res)
            self.assertIn("Clockwork Brass Astronomical Orrery & Star-Chart Orbit", res["subtitle"])

    def test_builtin_studio_plate_gallery_cli_3x2_and_3x3_and_showcase_flag(self):
        with tempfile.TemporaryDirectory(prefix="sp_gal_cli_") as tmp:
            effects_dir = os.path.join(tmp, "effects")
            os.makedirs(effects_dir, exist_ok=True)
            plate_dirs = []
            palette = [
                (245, 190, 45),
                (40, 220, 240),
                (225, 65, 140),
                (80, 230, 130),
                (150, 90, 245),
                (240, 95, 45),
                (110, 200, 250),
                (235, 220, 90),
                (195, 85, 235),
            ]
            for idx, col in enumerate(palette):
                stem = f"masterpiece_{idx + 1:02d}"
                with open(os.path.join(effects_dir, f"{stem}.json"), "w", encoding="utf-8") as fh:
                    json.dump(
                        {
                            "version": 3,
                            "name": stem,
                            "meta": {"uniqueness_brief": {"metaphor": f"Sculpted Metaphor {idx + 1:02d}"}},
                        },
                        fh,
                    )
                pdir = os.path.join(tmp, f"dir_{idx + 1:02d}")
                os.makedirs(pdir, exist_ok=True)
                frame = _make_studio_frame(os.path.join(pdir, "raw_hero.png"), bg=(11, 14, 21), blobs=[(320, 180, 75, col)])
                plate_out = os.path.join(pdir, f"{stem}_studio_plate.png")
                SP.build_studio_plate(
                    hero_path=frame,
                    beat_paths=[frame, frame, frame],
                    light_path=frame,
                    out_png=plate_out,
                    title=stem.upper(),
                    subtitle=f"Sculpted Metaphor {idx + 1:02d}",
                )
                plate_dirs.append(pdir)

            # 1. 6-item 3x2 via studio_plate.py gallery CLI -> auto 2400x1080
            out_3x2 = os.path.join(tmp, "gallery_3x2.png")
            rc_3x2 = SP.main(
                [
                    "gallery",
                    "--inputs",
                    *plate_dirs[:6],
                    "--out",
                    out_3x2,
                    "--cols",
                    "3",
                    "--title",
                    "MASTERPIECE 3x2",
                    "--subtitle",
                    "6 Pure-VFX Studio Captures",
                    "--effects",
                    effects_dir,
                ]
            )
            self.assertEqual(rc_3x2, 0)
            self.assertTrue(os.path.isfile(out_3x2))
            with Image.open(out_3x2) as im3x2:
                self.assertEqual(im3x2.size, (2400, 1080))
                self.assertEqual(im3x2.getpixel((10, 10)), SP.MATTE_BG)

            # 2. 9-item 3x3 via studio_plate.py gallery CLI -> auto 2400x1500
            out_3x3 = os.path.join(tmp, "gallery_3x3.png")
            rc_3x3 = SP.main(
                [
                    "gallery",
                    "--inputs",
                    *plate_dirs,
                    "--out",
                    out_3x3,
                    "--cols",
                    "3",
                    "--effects",
                    effects_dir,
                ]
            )
            self.assertEqual(rc_3x3, 0)
            with Image.open(out_3x3) as im3x3:
                self.assertEqual(im3x3.size, (2400, 1500))

            # 3. showcase.py --studio-gallery end-to-end (comma-separated + direct PNG --out)
            out_sc = os.path.join(tmp, "showcase_gallery_3x2.png")
            rc_sc = SC.main(
                [
                    "--studio-gallery",
                    ",".join(plate_dirs[:6]),
                    "--gallery-cols",
                    "3",
                    "--gallery-title",
                    "PARALLAX MASTERPIECE COLLECTION",
                    "--out",
                    out_sc,
                    "--effects",
                    effects_dir,
                ]
            )
            self.assertEqual(rc_sc, 0)
            self.assertTrue(os.path.isfile(out_sc))
            with Image.open(out_sc) as imsc:
                self.assertEqual(imsc.size, (2400, 1080))

    def test_zero_stutter_30ms_gif_motion_strip_and_studio_fps_cli(self):
        with tempfile.TemporaryDirectory(prefix="sp_30ms_") as tmp:
            frames = [
                _make_studio_frame(
                    os.path.join(tmp, f"hero_{i + 1:03d}.png"),
                    bg=(10, 12, 18),
                    blobs=[(160 + i * 32, 180, 30 + i * 2, (40, 210, 240))],
                )
                for i in range(12)
            ]
            out_gif = os.path.join(tmp, "hero_30ms.gif")
            res_gif = SP.build_studio_hero_gif(frames, out_gif)
            self.assertTrue(res_gif["ok"], res_gif)
            self.assertEqual(res_gif["duration_ms"], 30)
            self.assertAlmostEqual(res_gif["fps"], 33.333, places=2)
            with Image.open(out_gif) as g:
                self.assertEqual(g.info.get("duration"), 30)
                self.assertEqual(g.info.get("loop"), 0)

            out_strip = os.path.join(tmp, "hero_motion_strip.png")
            res_strip = SP.build_motion_strip(frames, out_strip, count=8, title="LIVING MOTION STRIP", fps=33.333)
            self.assertTrue(res_strip["ok"], res_strip)
            self.assertEqual(res_strip["width"], 2400)
            self.assertEqual(res_strip["count"], 8)
            self.assertEqual(len(res_strip["labels"]), 8)
            self.assertTrue(res_strip["labels"][0].startswith("01 · t=0.00s"))
            with Image.open(out_strip) as img:
                self.assertEqual(img.size, (2400, res_strip["height"]))
                self.assertEqual(img.getpixel((10, 10)), SP.MATTE_BG)

        captured: dict[str, object] = {}
        with mock.patch.object(SC, "run_showcase", side_effect=lambda **kw: (captured.update(kw) or {"schema": 1, "status": "pass"})):
            rc = SC.main(["demo_fx", "--studio", "--studio-fps", "30"])
        self.assertEqual(rc, 0)
        self.assertEqual(captured["studio_fps"], 30.0)
        self.assertEqual(captured["fps"], 24)  # legacy non-studio --fps untouched

    def test_studio_dynamic_camera_path_sets_orbit_zero_unless_explicit(self):
        with_path = {
            "version": 3,
            "name": "cam_path_fx",
            "duration": 1.0,
            "booth": {
                "views": ["hero"],
                "sky": "studio_dark",
                "stage": "studio",
                "viewDefs": {
                    "hero": {
                        "pos": [12, 6, 12],
                        "look": [0, 3, 0],
                        "path": [
                            {"t": 0.0, "pos": [12, 6, 12], "look": [0, 3, 0]},
                            {"t": 1.0, "pos": [18, 8, 16], "look": [0, 4, 0]},
                        ],
                    }
                },
            },
            "layers": [{"id": "core", "kind": "mesh", "shape": "ring_band", "at": 0.1, "life": 0.7, "color": [0.2, 0.85, 0.98]}],
        }
        self.assertTrue(SC._has_hero_camera_path(with_path, "hero"))
        self.assertFalse(SC._has_hero_camera_path({"booth": {"viewDefs": {"hero": {"pos": [10, 5, 10]}}}}, "hero"))

        with tempfile.TemporaryDirectory(prefix="sc_campath_") as tmp:
            effects_dir = os.path.join(tmp, "effects")
            booth_dir = os.path.join(tmp, "booth")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(effects_dir, exist_ok=True)
            with open(os.path.join(effects_dir, "cam_path_fx.json"), "w", encoding="utf-8") as fh:
                json.dump(with_path, fh)

            dark_dir = os.path.join(booth_dir, "cam_path_fx_studio_dark_play")
            for i in range(1, 13):
                env = max(0.15, 1.0 - abs(i - 6) / 6.5)
                r_main = int(round(18 + 48 * env))
                _make_studio_frame(
                    os.path.join(dark_dir, f"hero_{i:03d}.png"),
                    bg=(10, 12, 18),
                    blobs=[
                        (320, 180, r_main, (25, int(175 * env + 40), int(215 * env + 30))),
                        (320, 180, max(6, r_main // 3), (235, int(155 * env + 40), 35)),
                    ],
                )

            fake_cg = {"status": "pass", "problems": [], "warnings": [], "metrics": {}, "summary": "pass"}
            with (
                mock.patch.object(SC.PG, "check_preset", return_value={"problems": [], "warnings": []}),
                mock.patch.object(SC, "_run_lune_expand", side_effect=[(True, "ok"), (True, json.dumps(with_path))]),
                mock.patch.object(SC, "_run_director_lint", return_value=(True, {"summary": "pass"})),
                mock.patch.object(SC.CG, "evaluate", return_value=fake_cg),
                mock.patch.object(SC.SP.shutil, "which", return_value=None),
            ):
                res_auto = SC.run_showcase(
                    "cam_path_fx",
                    out_dir=out_dir,
                    skip_record=True,
                    effects_dir=effects_dir,
                    booth_dir=booth_dir,
                    studio=True,
                )
            self.assertEqual(res_auto["status"], "pass", res_auto)
            self.assertTrue(res_auto["camera_path_active"])
            self.assertEqual(res_auto["orbit"], 0.0)

            # Explicit --orbit override still honored even when camera path is defined
            with (
                mock.patch.object(SC.PG, "check_preset", return_value={"problems": [], "warnings": []}),
                mock.patch.object(SC, "_run_lune_expand", side_effect=[(True, "ok"), (True, json.dumps(with_path))]),
                mock.patch.object(SC, "_run_director_lint", return_value=(True, {"summary": "pass"})),
                mock.patch.object(SC.CG, "evaluate", return_value=fake_cg),
                mock.patch.object(SC.SP.shutil, "which", return_value=None),
            ):
                res_override = SC.run_showcase(
                    "cam_path_fx",
                    out_dir=out_dir,
                    skip_record=True,
                    effects_dir=effects_dir,
                    booth_dir=booth_dir,
                    studio=True,
                    orbit=10.0,
                )
            self.assertEqual(res_override["status"], "pass", res_override)
            self.assertEqual(res_override["orbit"], 10.0)

    def test_build_play_bundle_wires_pbr_normal_and_roughness_urls(self):
        with tempfile.TemporaryDirectory(prefix="sc_pbr_bundle_") as tmp:
            effects_dir = os.path.join(tmp, "effects")
            build_root = os.path.join(tmp, "build")
            play_dir = os.path.join(build_root, "vfx", "play")
            tex_dir = os.path.join(build_root, "textures")
            os.makedirs(effects_dir, exist_ok=True)
            os.makedirs(tex_dir, exist_ok=True)

            # Create companion PBR maps for hero_scales, omit for missing_maps
            _make_studio_frame(os.path.join(tex_dir, "hero_scales_n.png"), bg=(128, 128, 255), size=(32, 32))
            _make_studio_frame(os.path.join(tex_dir, "hero_scales_r.png"), bg=(160, 160, 160), size=(32, 32))

            reg = {
                "hero_scales": {
                    "grid": 1,
                    "normal_file": "hero_scales_n.png",
                    "roughness_file": "build/textures/hero_scales_r.png",
                },
                "missing_maps": {
                    "grid": 1,
                    "normal_file": "does_not_exist_n.png",
                    "roughness_file": "does_not_exist_r.png",
                },
            }
            with open(os.path.join(effects_dir, "_textures.json"), "w", encoding="utf-8") as fh:
                json.dump(reg, fh)

            preset = {"version": 3, "name": "pbr_demo", "duration": 1.0, "layers": []}
            bundle_path = SC.build_play_bundle(
                "pbr_demo",
                preset,
                effects_dir=effects_dir,
                play_dir=play_dir,
                build_root=build_root,
            )
            with open(bundle_path, encoding="utf-8") as fh:
                bundle = json.load(fh)

            hs = bundle["textures"]["hero_scales"]
            self.assertEqual(hs["url"], "/textures/hero_scales.png")
            self.assertEqual(hs["normalUrl"], "/textures/hero_scales_n.png")
            self.assertEqual(hs["roughnessUrl"], "/textures/hero_scales_r.png")

            mm = bundle["textures"]["missing_maps"]
            self.assertEqual(mm["url"], "/textures/missing_maps.png")
            self.assertNotIn("normalUrl", mm)
            self.assertNotIn("roughnessUrl", mm)

    def test_v5_subframes_shutter_url_and_uvdistort_links_bundle(self):
        url_mb = SC.build_record_url(
            "crimson_chain_sovereign",
            ["hero"],
            port=8111,
            fps=33,
            clean=True,
            sky="studio_dark",
            studio=True,
            noactor=True,
            orbit=0.0,
            subframes=4,
            shutter=0.5,
        )
        self.assertIn("&subframes=4&shutter=0.5", url_mb)

        url_no_mb = SC.build_record_url("crimson_chain_sovereign", ["hero"], port=8111, fps=24, subframes=1, shutter=0.5)
        self.assertNotIn("subframes=", url_no_mb)
        self.assertNotIn("shutter=", url_no_mb)

        with tempfile.TemporaryDirectory(prefix="sc_v5_bundle_") as tmp:
            effects_dir = os.path.join(tmp, "effects")
            seq_dir = os.path.join(effects_dir, "seq")
            build_root = os.path.join(tmp, "build")
            play_dir = os.path.join(build_root, "vfx", "play")
            tex_dir = os.path.join(build_root, "textures")
            os.makedirs(seq_dir, exist_ok=True)
            os.makedirs(tex_dir, exist_ok=True)

            _make_studio_frame(os.path.join(tex_dir, "custom_flow_map.png"), bg=(128, 128, 128), size=(32, 32))
            with open(os.path.join(seq_dir, "chain_whip_spine.json"), "w", encoding="utf-8") as fh:
                json.dump({"frames": [[[0, 0, 0], [0, 1, 0]]]}, fh)

            preset = {
                "version": 3,
                "name": "v5_links_demo",
                "duration": 2.0,
                "layers": [
                    {
                        "name": "whip_links",
                        "kind": "mesh",
                        "shape": "links",
                        "params": {"seq": "chain_whip_spine"},
                        "uvDistort": {"map": "custom_flow_map", "strength": 0.12},
                    }
                ],
            }
            bundle_path = SC.build_play_bundle(
                "v5_links_demo",
                preset,
                effects_dir=effects_dir,
                play_dir=play_dir,
                build_root=build_root,
                strict=True,
            )
            with open(bundle_path, encoding="utf-8") as fh:
                bundle = json.load(fh)
            self.assertIn("custom_flow_map", bundle["textures"])
            self.assertEqual(bundle["textures"]["custom_flow_map"]["url"], "/textures/custom_flow_map.png")
            self.assertIn("chain_whip_spine", bundle["seq"])

    def test_climax_aware_hero_selector_prefers_act3_over_calm_act1(self):
        with tempfile.TemporaryDirectory(prefix="sp_climax_") as tmp:
            fmap = {}
            # 20 frames across 4.0s (5 fps): Act I (f2-f4) has a bright calm static disc;
            # Act III (f13-f15, t=2.4-2.8s) has dynamic expanding climax energy.
            for i in range(1, 21):
                p = os.path.join(tmp, f"hero_{i:03d}.png")
                if i == 1:
                    _make_studio_frame(p, bg=(10, 12, 18), blobs=[])
                elif 2 <= i <= 4:
                    # Static calm opening prop (same radius every frame -> low motion)
                    _make_studio_frame(p, bg=(10, 12, 18), blobs=[(320, 180, 62, (205, 165, 80))])
                elif 12 <= i <= 16:
                    # Dynamic climax burst changing every frame
                    r = 45 + (i - 12) * 14
                    _make_studio_frame(
                        p,
                        bg=(10, 12, 18),
                        blobs=[
                            (320, 180, r, (240, 110, 35)),
                            (320 + (i - 14) * 18, 180, max(16, r // 2), (75, 185, 250)),
                        ],
                    )
                else:
                    _make_studio_frame(p, bg=(10, 12, 18), blobs=[(320, 180, 22, (60, 80, 110))])
                fmap[i] = p

            preset_doc = {
                "version": 3,
                "duration": 4.0,
                "beats": {"act1_omen": 0.2, "act2_rise": 1.2, "act3_climax_strike": 2.4, "act4_resolve": 3.4},
                "meta": {
                    "storyboard": [
                        {"act": "act1", "cause": "a", "motion_intent": "b", "focal_subject": "c"},
                        {"act": "act2", "cause": "a", "motion_intent": "b", "focal_subject": "c"},
                        {"act": "act3", "cause": "a", "motion_intent": "b", "focal_subject": "c"},
                        {"act": "act4", "cause": "a", "motion_intent": "b", "focal_subject": "c"},
                    ]
                },
            }
            pick = SP.select_climax_hero_frame(fmap, preset_doc=preset_doc, fps=5.0)
            self.assertIsNotNone(pick)
            best_idx, _best_path = pick
            self.assertGreaterEqual(best_idx, 12)
            self.assertLessEqual(best_idx, 16)

    def test_studio_plate_compare_subcommand_builds_side_by_side_plate(self):
        with tempfile.TemporaryDirectory(prefix="sp_cmp_") as tmp:
            before_png = _make_studio_frame(os.path.join(tmp, "demo_v45.png"), blobs=[(320, 180, 50, (190, 140, 60))])
            after_png = _make_studio_frame(os.path.join(tmp, "demo_v50.png"), blobs=[(320, 180, 75, (250, 160, 40)), (350, 170, 35, (60, 195, 255))])
            out_cmp = os.path.join(tmp, "comparison.png")

            proc = subprocess.run(
                [
                    sys.executable,
                    STUDIO_PLATE_PY,
                    "compare",
                    "--before",
                    before_png,
                    "--after",
                    after_png,
                    "--out",
                    out_cmp,
                    "--left-label",
                    "v4.5",
                    "--right-label",
                    "v5.0",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            verdict = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(verdict["status"], "pass")
            self.assertEqual(verdict["count"], 1)
            self.assertTrue(os.path.isfile(out_cmp))
            with Image.open(out_cmp) as im:
                self.assertEqual(im.size, (2400, 920))
                self.assertEqual(im.getpixel((10, 10)), SP.MATTE_BG)


if __name__ == "__main__":
    unittest.main()
