"""Parallax UI v10 Wave 1 / Pillar A tests:
- routes.py & routes.json (v9/v10 sidecars, Cycles AOVs, decompose sub-layers, golden routes)
- comp.py (light-wrap rim shift, cast shadow, optical bloom, god-rays, chromatic, all 6 LUTs, alpha integrity, CLI + .comp.json)
- patterns.py (all 13 seamless tileable patterns & dissolve masks + periodic seam continuity + CLI + .pattern.json)
- art.py (14 legacy + 10 v10 GFX primitives = 24 pieces + CLI)
- content.luau Wave 1 CLI wiring check
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
UI_DIR = os.path.join(ROOT, "kit", "ui")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"kit_ui_v10_{name}", os.path.join(UI_DIR, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


routes = _load("routes")
comp = _load("comp")
patterns = _load("patterns")
art = _load("art")


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


class TestRoutesV10(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_ui_v10_routes_")
        self.art_dir = os.path.join(self.tmp, "demo")
        os.makedirs(self.art_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_v9_and_v10_sidecars_resolve(self):
        expected = {
            "ornament": ("svg.json", "svg"),
            "hero_card": ("paint.json", "paint"),
            "banner_title": ("typecraft.json", "typecraft"),
            "brass_plate": ("surface.json", "surface"),
            "gauge_split": ("decompose.json", "decompose"),
            "relit_icon": ("relight.json", "relight"),
            "hero_comp": ("comp.json", "comp"),
            "vial_fluid": ("uifx.json", "uifx"),
            "rank_gold": ("emblem.json", "emblem"),
            "knight_bust": ("portrait.json", "portrait"),
            "washi_tile": ("pattern.json", "pattern"),
        }
        for piece, (ext, route_name) in expected.items():
            _write(os.path.join(self.art_dir, f"{piece}.{ext}"), "{}")
            got, why = routes.route_of("demo", piece, self.tmp, {})
            self.assertEqual(got, route_name, f"{piece}.{ext} -> {got} ({why})")

    def test_cycles_aov_and_decompose_sublayers(self):
        _write(os.path.join(self.art_dir, "reliquary_orb.render.json"), "{}")
        for suffix in ("base", "glass", "shadow", "emissive"):
            r, why = routes.route_of("demo", f"reliquary_orb_{suffix}", self.tmp, {})
            self.assertEqual(r, "render", f"AOV _{suffix} failed: {r} ({why})")
            self.assertIn("reliquary_orb.render.json", why)

        _write(os.path.join(self.art_dir, "bathy_gauge.decompose.json"), "{}")
        for part in ("frame", "glass", "fill_well", "emblem"):
            r, why = routes.route_of("demo", f"bathy_gauge_{part}", self.tmp, {})
            self.assertIn(r, ("decompose", "paint"))
            self.assertIn("bathy_gauge.decompose.json", why)

        _write(os.path.join(self.art_dir, "slosh.uifx.json"), "{}")
        self.assertEqual(routes.route_of("demo", "slosh_sheet", self.tmp, {})[0], "uifx")
        self.assertEqual(routes.route_of("demo", "slosh_f04", self.tmp, {})[0], "uifx")

    def test_routes_json_registers_v10_golden_routes(self):
        tab = routes.table()
        for r in ("comp", "uifx", "emblem", "portrait"):
            self.assertIn(r, tab)
            self.assertEqual(tab[r]["status"], "golden")
        # Every route mapped by SIDECARS must have an entry in routes.json
        for _ext, r in routes.SIDECARS:
            self.assertIn(r, tab, f"SIDECARS route '{r}' missing from routes.json")


class TestCompV10(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_ui_v10_comp_")
        # Dark slate circular hero cutout on transparent canvas
        self.fg = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        d = ImageDraw.Draw(self.fg)
        d.ellipse([32, 32, 96, 96], fill=(55, 60, 72, 255))
        # Bright warm amber-gold cathedral backdrop
        self.bg = Image.new("RGBA", (128, 128), (245, 175, 65, 255))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_light_wrap_shifts_rim_and_preserves_alpha(self):
        wrapped = comp.apply_light_wrap(self.fg, self.bg, strength=0.65, radius=12.0)
        fg_arr = np.asarray(self.fg, dtype=np.float32)
        wr_arr = np.asarray(wrapped, dtype=np.float32)

        # Alpha preserved strictly bit-for-bit
        self.assertTrue(np.array_equal(fg_arr[..., 3], wr_arr[..., 3]))

        # Rim pixel near disc boundary (x=35, y=64) should warm up significantly more than center (x=64, y=64)
        rim_delta_r = float(wr_arr[64, 35, 0] - fg_arr[64, 35, 0])
        ctr_delta_r = float(wr_arr[64, 64, 0] - fg_arr[64, 64, 0])
        self.assertGreater(rim_delta_r, 35.0, f"expected strong rim light-wrap, got {rim_delta_r}")
        self.assertGreater(rim_delta_r, ctr_delta_r * 3.0)

    def test_cast_shadow_directional_and_fg_only(self):
        neutral_bg = Image.new("RGBA", (128, 128), (200, 200, 200, 255))
        out = comp.apply_cast_shadow(self.fg, neutral_bg, angle=-45.0, distance=18.0, blur=16.0, opacity=0.65)
        arr = np.asarray(out, dtype=np.float32)
        # Light from top-left (-45 deg) casts shadow toward bottom-right (+x, +y):
        # Compare backdrop patch outside bottom-right of disc (88..102) vs opposite top-left (26..40)
        br_luma = float(np.mean(arr[88:102, 88:102, :3]))
        tl_luma = float(np.mean(arr[26:40, 26:40, :3]))
        self.assertLess(br_luma, tl_luma - 18.0, f"expected bottom-right cast shadow: br={br_luma}, tl={tl_luma}")

        # Transparent fg_only cast shadow produces soft dark shadow alpha outside bottom-right edge
        fg_sh = comp.apply_cast_shadow(self.fg, None, angle=-45.0, distance=16.0, blur=14.0, opacity=0.60)
        sh_arr = np.asarray(fg_sh, dtype=np.float32)
        self.assertGreater(float(np.mean(sh_arr[88:100, 88:100, 3])), 25.0)
        self.assertLess(float(np.mean(sh_arr[12:24, 12:24, 3])), 5.0)

    def test_optical_bloom_expands_hdr_core_only(self):
        # Bright HDR spot on dark opaque backdrop
        img = Image.new("RGBA", (128, 128), (18, 20, 26, 255))
        ImageDraw.Draw(img).ellipse([56, 56, 72, 72], fill=(255, 250, 240, 255))
        bloomed = comp.apply_optical_bloom(img, strength=0.65, radius=14.0, threshold=0.72, halation=0.25)
        src_arr = np.asarray(img, dtype=np.float32)
        out_arr = np.asarray(bloomed, dtype=np.float32)
        # Halo ring around bright core (x=78..88, y=64) must gain clear glow
        ring_gain = float(np.mean(out_arr[60:68, 76:86, :3] - src_arr[60:68, 76:86, :3]))
        self.assertGreater(ring_gain, 12.0, f"expected bloom halo gain, got {ring_gain}")
        # Red-shift halation biases outer glow delta so R_gain > B_gain
        delta = out_arr - src_arr
        self.assertGreater(float(np.mean(delta[60:68, 78:90, 0])), float(np.mean(delta[60:68, 78:90, 2])))

    def test_god_rays_streak_along_key_light(self):
        img = Image.new("RGBA", (128, 128), (12, 14, 18, 255))
        ImageDraw.Draw(img).ellipse([36, 36, 56, 56], fill=(255, 245, 210, 255))
        rayed = comp.apply_god_rays(img, strength=0.6, angle=-45.0)
        arr = np.asarray(rayed, dtype=np.float32)
        # -45 deg (top-left light) streaks down-right into (62..82, 62..82) vs up-left (10..30, 10..30)
        downstream = float(np.mean(arr[62:82, 62:82, :3]))
        upstream = float(np.mean(arr[10:30, 10:30, :3]))
        self.assertGreater(downstream, upstream + 8.0, f"expected downstream god-ray streak: {downstream} vs {upstream}")

    def test_all_six_luts_and_alpha_integrity(self):
        # Mid-tone varied gradient test image with partial alpha
        arr = np.zeros((64, 64, 4), dtype=np.uint8)
        for y in range(64):
            for x in range(64):
                arr[y, x] = (x * 4, y * 4, 140, 0 if x < 10 else 255)
        src = Image.fromarray(arr, "RGBA")

        noop = comp.apply_lut(src, "none")
        self.assertTrue(np.array_equal(np.asarray(src), np.asarray(noop)))

        seen = {}
        for name in comp.LUTS:
            if name == "none":
                continue
            graded = comp.apply_lut(src, name)
            g_arr = np.asarray(graded)
            # Alpha preserved bit-for-bit
            self.assertTrue(np.array_equal(arr[..., 3], g_arr[..., 3]), f"LUT {name} modified alpha")
            # Zero RGB in fully transparent strip
            self.assertEqual(int(g_arr[:, :10, :3].max()), 0)
            sig = tuple(np.round(g_arr[:, 16:, :3].mean(axis=(0, 1)), 2))
            seen[name] = sig
            self.assertFalse(np.array_equal(arr[:, 16:, :3], g_arr[:, 16:, :3]), f"LUT {name} was a no-op")
        # All 6 LUTs produce distinct color palettes
        self.assertEqual(len(set(seen.values())), 6, f"LUTs not distinct: {seen}")

    def test_cli_merged_and_fg_only_sidecar(self):
        fg_path = os.path.join(self.tmp, "hero_fg.png")
        bg_path = os.path.join(self.tmp, "hero_bg.png")
        art_out = os.path.join(self.tmp, "art")
        self.fg.save(fg_path)
        self.bg.save(bg_path)

        cmd = [
            sys.executable,
            os.path.join(UI_DIR, "comp.py"),
            "cathedral/archangel_comp",
            "--fg",
            fg_path,
            "--bg",
            bg_path,
            "--light-wrap",
            "0.4",
            "--light-wrap-radius",
            "12",
            "--cast-shadow",
            "-45,14,18,0.55",
            "--bloom",
            "0.35,14,0.72",
            "--god-rays",
            "0.25,-45",
            "--chromatic",
            "1.5",
            "--lut",
            "warm_cathedral",
            "--vignette",
            "0.2",
            "--mode",
            "merged",
            "--art",
            art_out,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        payload = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["schema"], 1)
        self.assertEqual(payload["status"], "pass")
        self.assertTrue(os.path.isfile(os.path.join(art_out, "cathedral", "archangel_comp.png")))
        sidecar_path = os.path.join(art_out, "cathedral", "archangel_comp.comp.json")
        self.assertTrue(os.path.isfile(sidecar_path))
        sidecar = json.load(open(sidecar_path, encoding="utf-8"))
        self.assertEqual(sidecar["kind"], "comp")
        self.assertEqual(sidecar["mode"], "merged")
        self.assertEqual(sidecar["effects"]["lut"]["name"], "warm_cathedral")
        # Route resolves cleanly to golden "comp"
        self.assertEqual(routes.route_of("cathedral", "archangel_comp", art_out, {})[0], "comp")

        # Also verify fg_only mode preserves transparent exterior when no shadow/bloom requested
        fg_only = comp.composite_gfx(
            self.fg,
            self.bg,
            light_wrap=0.4,
            chromatic=1.0,
            lut="abyssal_teal",
            vignette=0.15,
            mode="fg_only",
        )
        self.assertTrue(np.array_equal(np.asarray(self.fg)[..., 3], np.asarray(fg_only)[..., 3]))


class TestPatternsV10(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_ui_v10_patterns_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all_13_patterns_generate_and_tile_seamlessly(self):
        self.assertEqual(len(patterns.PATTERNS), 13)
        for name in patterns.PATTERNS:
            img = patterns.generate_pattern(name, size=128, color="#e8d8b0", scale=1.0, seed=7)
            self.assertEqual(img.mode, "RGBA")
            self.assertEqual(img.size, (128, 128))
            arr = np.asarray(img, dtype=np.float32)
            # Ensure non-trivial content (neither completely flat nor blank)
            self.assertGreater(float(np.std(arr)), 8.0, f"pattern '{name}' looks flat/blank")

            # Verify periodic wrap continuity across opposite edges (left-right and top-bottom)
            seam = patterns.check_seam_continuity(img)
            # Opposite-edge delta must stay small and close to adjacent-interior pixel gradient!
            self.assertLess(
                seam["edge_mean"],
                max(0.08, seam["interior_mean"] * 2.2),
                f"pattern '{name}' failed periodic seam check: {seam}",
            )

            # Determinism check
            img2 = patterns.generate_pattern(name, size=128, color="#e8d8b0", scale=1.0, seed=7)
            self.assertTrue(np.array_equal(np.asarray(img), np.asarray(img2)), f"pattern '{name}' non-deterministic")

    def test_cli_writes_png_and_pattern_sidecar(self):
        art_out = os.path.join(self.tmp, "art")
        res = subprocess.run(
            [
                sys.executable,
                os.path.join(UI_DIR, "patterns.py"),
                "deco/fan_tile",
                "--pattern",
                "art_deco_fan",
                "--size",
                "128",
                "--color",
                "#d4af37",
                "--bg",
                "#11141c",
                "--scale",
                "1.0",
                "--seed",
                "11",
                "--art",
                art_out,
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        payload = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["status"], "pass")
        png = os.path.join(art_out, "deco", "fan_tile.png")
        sidecar_path = os.path.join(art_out, "deco", "fan_tile.pattern.json")
        self.assertTrue(os.path.isfile(png))
        self.assertTrue(os.path.isfile(sidecar_path))
        sidecar = json.load(open(sidecar_path, encoding="utf-8"))
        self.assertTrue(sidecar["seamless"])
        self.assertEqual(sidecar["roblox"]["ScaleType"], "Tile")
        self.assertEqual(routes.route_of("deco", "fan_tile", art_out, {})[0], "pattern")


class TestArtV10(unittest.TestCase):
    LEGACY_14 = (
        "ring",
        "disc",
        "glow",
        "vignette",
        "scope_mask",
        "reticle",
        "panel",
        "panel_line",
        "corner",
        "keycap",
        "gradient_v",
        "stripes",
        "spark",
        "shard",
    )
    NEW_10 = (
        "starburst",
        "slash_arc",
        "shockwave_ring",
        "bokeh_orb",
        "dust_mote",
        "ember_flake",
        "ink_splat",
        "glass_crack",
        "lens_flare_streak",
        "condensation_drops",
    )

    def test_all_24_art_pieces_build_cleanly(self):
        self.assertEqual(len(art.ART), 24)
        for name in self.LEGACY_14 + self.NEW_10:
            self.assertIn(name, art.ART)
            fn, size, _sl = art.ART[name]
            # Use compact size for fast unit test of 1024px pieces, exact size for all v10 primitives
            test_size = 128 if size >= 512 else size
            im = fn(test_size)
            self.assertEqual(im.mode, "RGBA")
            self.assertEqual(im.size, (test_size, test_size))
            a = np.asarray(im)[..., 3]
            self.assertGreater(int(a.max()), 120, f"art piece '{name}' is too faint/empty")
            self.assertGreater(float(np.std(a)), 5.0, f"art piece '{name}' has flat alpha")

    def test_art_cli_generates_all_24_and_manifest(self):
        tmp = tempfile.mkdtemp(prefix="test_ui_v10_art_")
        try:
            res = subprocess.run(
                [sys.executable, os.path.join(UI_DIR, "art.py"), "--out", tmp],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            payload = json.loads(res.stdout.strip().splitlines()[-1])
            self.assertEqual(payload["status"], "pass")
            self.assertIn("24 piece(s)", payload["summary"])
            meta = json.load(open(os.path.join(tmp, "art.json"), encoding="utf-8"))
            self.assertEqual(len(meta), 24)
            for name in self.LEGACY_14 + self.NEW_10:
                self.assertTrue(os.path.isfile(os.path.join(tmp, f"{name}.png")), f"missing {name}.png")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestContentLuauCliWiring(unittest.TestCase):
    def test_wave1_subcommands_wired(self):
        with open(os.path.join(ROOT, "kit", "cmd", "content.luau"), encoding="utf-8") as fh:
            src = fh.read()
        for sub, script in (
            ("comp", "kit/ui/comp.py"),
            ("patterns", "kit/ui/patterns.py"),
            ("uifx", "kit/ui/uifx.py"),
            ("emblem", "kit/ui/emblem.py"),
            ("portrait", "kit/ui/portrait.py"),
        ):
            self.assertIn(f'sub == "{sub}"', src)
            self.assertIn(f'{sub} = "{script}"', src)


if __name__ == "__main__":
    unittest.main()
