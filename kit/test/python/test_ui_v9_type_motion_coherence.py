"""Comprehensive tests for Parallax UI v9 Pillars 4 & 5:
- fonts.json SpecialElite fix
- letter.py Enum.Font resolution (Antique -> cinzel), --arc default lean 0.0, clean JSON fail in glyph_set, --material hook
- typecraft.py all 6 material-native lettering shaders (distinctness + physical shader signatures)
- ink.py identity tokens.accent lookup, vtracer --vector icon mode, --taper cel mode
- smear.py --curve arc warp, --painterly brush streak, --chroma split
- reel.py frame_names {k:03d}, tactile easing presets, parallel + cached frame rendering speed & determinism
- coherence.py anti-PIL detector, cross-piece lighting direction coherence, Lab style distance + diffmap
- routes.json & plan.py v9 golden sidecars (.svg.json, .paint.json, .typecraft.json) + coherence status
"""
import contextlib
import importlib.util
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.abspath(os.path.join(HERE, "..", "..", "ui"))
if UI not in sys.path:
    sys.path.insert(0, UI)


def _load(name):
    spec = importlib.util.spec_from_file_location(f"kit_ui_v9_{name}", os.path.join(UI, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fonts = _load("fonts")
letter = _load("letter")
typecraft = _load("typecraft")
ink = _load("ink")
smear = _load("smear")
reel = _load("reel")
coherence = _load("coherence")
plan = _load("plan")
routes = _load("routes")
refsdb = _load("refsdb")


def _any_cached_font():
    for candidate in ("Antique", "cinzel", "oswald", "luckiestguy", "montserrat", "Arial"):
        if letter.font_file(candidate):
            return candidate
    return None


def _shaded_orb(size=180, light_dir=(-0.707, -0.707), base_rgb=(195, 160, 95), noise_amp=14.0, seed=1):
    """Render a smoothly shaded + micro-textured orb lit from `light_dir` (screen coords: +x right, +y down)."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    cx = cy = size / 2.0
    r = size * 0.40
    nx = (xx - cx) / r
    ny = (yy - cy) / r
    r2 = nx * nx + ny * ny
    inside = r2 <= 1.0
    nz = np.sqrt(np.clip(1.0 - r2, 0.0, 1.0))

    lx, ly = light_dir
    lz = 0.55
    ln = math.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / ln, ly / ln, lz / ln

    ndotl = np.clip(nx * lx + ny * ly + nz * lz, 0.0, 1.0)
    hx, hy, hz = lx, ly, lz + 1.0
    hl = math.sqrt(hx * hx + hy * hy + hz * hz)
    spec = np.clip((nx * hx + ny * hy + nz * hz) / hl, 0.0, 1.0) ** 16

    grain = rng.normal(0.0, noise_amp, (size, size, 1)).astype(np.float32)
    base = np.array(base_rgb, dtype=np.float32)[None, None, :]
    rgb = base * (0.22 + 0.85 * ndotl[:, :, None]) + 185.0 * spec[:, :, None] + grain
    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = np.where(inside, 255, 0).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


def _flat_pil_art(size=180):
    """Generate sterile flat-fill uniform-line PIL programmer art."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle([18, 18, size - 18, size - 18], fill=(45, 70, 120, 255), outline=(220, 190, 80, 255), width=2)
    d.polygon([(size // 2, 32), (size - 32, size // 2), (size // 2, size - 32), (32, size // 2)],
              fill=(180, 50, 60, 255), outline=(240, 240, 240, 255), width=2)
    d.line([(24, size // 2), (size - 24, size // 2)], fill=(240, 240, 240, 255), width=2)
    return im


class TestFontsAndLetterFixes(unittest.TestCase):
    def test_specialelite_uses_apache_licence_path(self):
        m = fonts.manifest()
        se = m["families"]["specialelite"]
        self.assertEqual(se["licence"], "apache")
        self.assertEqual(se["folder"], "specialelite")

    def test_letter_resolves_roblox_enum_font_through_fonts_json(self):
        with tempfile.TemporaryDirectory() as d:
            cinzel_dir = os.path.join(d, "cinzel")
            os.makedirs(cinzel_dir)
            dummy_ttf = os.path.join(cinzel_dir, "Cinzel-Bold.ttf")
            open(dummy_ttf, "wb").close()
            old = letter.F.fonts_dir
            letter.F.fonts_dir = lambda: d
            try:
                resolved = letter.font_file("Antique")
                self.assertIsNotNone(resolved)
                self.assertEqual(os.path.basename(resolved), "Cinzel-Bold.ttf")
                self.assertEqual(os.path.basename(os.path.dirname(resolved)), "cinzel")
            finally:
                letter.F.fonts_dir = old

    def test_glyph_set_emits_clean_json_fail_on_missing_font(self):
        with tempfile.TemporaryDirectory() as d:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = letter.main(["t/dg", "--text", "0", "--font", "nonexistent_font_xyz", "--glyphs", "012", "--art", d])
            self.assertEqual(rc, 1)
            payload = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["status"], "fail")
            self.assertIn("nonexistent_font_xyz", payload["summary"])

    def test_arc_defaults_lean_to_zero_unless_explicitly_passed(self):
        font = _any_cached_font()
        if not font:
            self.skipTest("no font available")
        with tempfile.TemporaryDirectory() as d:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc1 = letter.main(["t/arc_auto", "--text", "ARC", "--font", font, "--size", "72", "--arc", "30", "--art", d])
                rc2 = letter.main(["t/arc_exp", "--text", "ARC", "--font", font, "--size", "72", "--arc", "30", "--lean", "-7", "--art", d])
                rc3 = letter.main(["t/straight", "--text", "ARC", "--font", font, "--size", "72", "--art", d])
            self.assertEqual((rc1, rc2, rc3), (0, 0, 0))
            s1 = json.load(open(os.path.join(d, "t", "arc_auto.letter.json"), encoding="utf-8"))
            s2 = json.load(open(os.path.join(d, "t", "arc_exp.letter.json"), encoding="utf-8"))
            s3 = json.load(open(os.path.join(d, "t", "straight.letter.json"), encoding="utf-8"))
            self.assertEqual(s1["lean"], 0.0)
            self.assertEqual(s2["lean"], -7.0)
            self.assertEqual(s3["lean"], -6.0)


class TestTypecraftMaterials(unittest.TestCase):
    def test_all_six_materials_render_distinctly_with_material_signatures(self):
        font = _any_cached_font()
        if not font:
            self.skipTest("no font available")
        with tempfile.TemporaryDirectory() as d:
            imgs = {}
            arrays = {}
            for mat in typecraft.MATERIALS:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = typecraft.main([f"tc/{mat}", "--text", "RELIC", "--material", mat, "--font", font, "--size", "96", "--art", d])
                self.assertEqual(rc, 0, f"{mat} failed: {buf.getvalue()}")
                png = os.path.join(d, "tc", f"{mat}.png")
                side = os.path.join(d, "tc", f"{mat}.typecraft.json")
                self.assertTrue(os.path.isfile(png))
                self.assertTrue(os.path.isfile(side))
                meta = json.load(open(side, encoding="utf-8"))
                self.assertEqual(meta["kind"], "typecraft")
                self.assertEqual(meta["material"], mat)
                im = Image.open(png).convert("RGBA")
                imgs[mat] = im
                arrays[mat] = np.asarray(im, dtype=np.float32)
                self.assertGreater((arrays[mat][:, :, 3] > 128).sum(), 200)

            # Verify every pair of the 6 materials is genuinely distinct
            mats = list(typecraft.MATERIALS)
            for i in range(len(mats)):
                for j in range(i + 1, len(mats)):
                    a_im = imgs[mats[i]].resize((160, 64), Image.LANCZOS)
                    b_im = imgs[mats[j]].resize((160, 64), Image.LANCZOS)
                    diff = float(np.abs(np.asarray(a_im, np.float32) - np.asarray(b_im, np.float32)).mean())
                    self.assertGreater(diff, 8.0, f"{mats[i]} vs {mats[j]} too similar (diff={diff:.2f})")

            # Signature checks:
            # 1. optical_phosphor: wide soft translucent halation pixels + R vs B horizontal chromatic shift
            ph = arrays["optical_phosphor"]
            soft_halo = ((ph[:, :, 3] > 8) & (ph[:, :, 3] < 180)).sum()
            self.assertGreater(int(soft_halo), 400)
            r_cx = float(np.average(np.arange(ph.shape[1]), weights=np.maximum(1e-3, (ph[:, :, 0] * ph[:, :, 3]).sum(axis=0))))
            b_cx = float(np.average(np.arange(ph.shape[1]), weights=np.maximum(1e-3, (ph[:, :, 2] * ph[:, :, 3]).sum(axis=0))))
            self.assertGreater(r_cx, b_cx + 0.15)  # R shifted right relative to B

            # 2. engraved_metal: directional lighting changes when light-angle flips 180 deg
            em_tl, _ = typecraft.render_material("O", "engraved_metal", font=font, size=110, light_angle=-45.0, seed=1)
            em_br, _ = typecraft.render_material("O", "engraved_metal", font=font, size=110, light_angle=135.0, seed=1)
            tl_a = np.asarray(em_tl.resize((100, 100), Image.LANCZOS), np.float32)
            br_a = np.asarray(em_br.resize((100, 100), Image.LANCZOS), np.float32)
            self.assertGreater(float(np.abs(tl_a[:, :, :3] - br_a[:, :, :3]).mean()), 6.0)

            # 3. scissor_cut: has real paper tooth texture variance inside bright paper fill (not flat RGB)
            sc = arrays["scissor_cut"]
            bright = (sc[:, :, 3] > 230) & (sc[:, :, :3].mean(axis=-1) > 180)
            self.assertGreater(int(bright.sum()), 100)
            self.assertGreater(float(sc[:, :, :3][bright].std()), 2.0)

            # 4. letter.py --material delegates cleanly to typecraft
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = letter.main(["tc/via_letter", "--text", "GOLD", "--material", "cathedral_foil", "--font", font, "--size", "80", "--art", d])
            self.assertEqual(rc, 0, buf.getvalue())
            self.assertTrue(os.path.isfile(os.path.join(d, "tc", "via_letter.typecraft.json")))


class TestInkV9Upgrades(unittest.TestCase):
    def test_palette_identity_reads_real_tokens_accent(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "identities"))
            os.makedirs(os.path.join(d, "art"))
            # Distinct teal-amber accent (NOT #a24dff!)
            with open(os.path.join(d, "identities", "brass.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "brass", "tokens": {"accent": "#22cc88"}}, fh)
            # Transparent-bordered mid-grey subject (maps into the accent band under cel identity palette)
            src = os.path.join(d, "subj.png")
            im = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
            ImageDraw.Draw(im).ellipse([24, 24, 104, 104], fill=(130, 130, 130, 255))
            im.save(src)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = ink.main(["brass/orb", "--from", src, "--mode", "cel", "--palette", "identity",
                               "--lines", "none", "--rim", "0", "--size", "128", "--art", os.path.join(d, "art")])
            self.assertEqual(rc, 0, buf.getvalue())
            side = json.load(open(os.path.join(d, "art", "brass", "orb.ink.json"), encoding="utf-8"))
            self.assertEqual(side["accent"], "#22cc88")
            out = np.asarray(Image.open(os.path.join(d, "art", "brass", "orb.png")).convert("RGBA"))
            # Green channel dominates red & blue on the accent-mapped orb
            center = out[out.shape[0] // 2, out.shape[1] // 2]
            self.assertGreater(int(center[1]), int(center[0]) + 40)
            self.assertGreater(int(center[1]), int(center[2]) + 20)

    def test_icon_vector_mode_uses_vtracer(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "sword.png")
            im = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
            dr = ImageDraw.Draw(im)
            # Clean weapon silhouette with interior dark fuller
            dr.polygon([(90, 16), (112, 50), (108, 128), (132, 128), (132, 142), (98, 142), (98, 166),
                        (82, 166), (82, 142), (48, 142), (48, 128), (72, 128), (68, 50)], fill=(195, 200, 210, 255))
            dr.rectangle([86, 48, 94, 122], fill=(45, 50, 55, 255))
            im.save(src)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = ink.main(["wpn/blade", "--from", src, "--mode", "icon", "--vector",
                               "--outline-px", "3", "--size", "180", "--art", d])
            self.assertEqual(rc, 0, buf.getvalue())
            out_png = os.path.join(d, "wpn", "blade.png")
            out_svg = os.path.join(d, "wpn", "blade.svg")
            side = json.load(open(os.path.join(d, "wpn", "blade.ink.json"), encoding="utf-8"))
            self.assertTrue(os.path.isfile(out_png))
            self.assertTrue(os.path.isfile(out_svg))
            self.assertTrue(side["vector"])
            self.assertGreater(side["svg_paths"], 0)
            svg_text = open(out_svg, encoding="utf-8").read()
            self.assertIn("<path", svg_text)
            arr = np.asarray(Image.open(out_png).convert("RGBA"))
            self.assertGreater((arr[:, :, 3] > 200).sum(), 200)

    def test_cel_taper_mode_produces_bilateral_tapered_contours(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "orb.png")
            _shaded_orb(160, light_dir=(-0.707, -0.707), base_rgb=(210, 130, 90), noise_amp=5.0).save(src)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = ink.main(["t/cel_taper", "--from", src, "--mode", "cel", "--taper", "--lines", "none",
                               "--line-px", "3", "--rim", "0", "--size", "160", "--art", d])
            self.assertEqual(rc, 0, buf.getvalue())
            side = json.load(open(os.path.join(d, "t", "cel_taper.ink.json"), encoding="utf-8"))
            self.assertTrue(side["taper"])
            arr = np.asarray(Image.open(os.path.join(d, "t", "cel_taper.png")).convert("RGBA"))
            # Shadow-side (bottom-right quadrant) has more dark ink contour pixels than highlight-side (top-left)
            h, w, _ = arr.shape
            ink_px = (arr[:, :, 3] > 200) & (arr[:, :, :3].sum(axis=-1) < 30)
            tl_ink = int(ink_px[: h // 2, : w // 2].sum())
            br_ink = int(ink_px[h // 2 :, w // 2 :].sum())
            self.assertGreater(br_ink, tl_ink)


class TestSmearV9Upgrades(unittest.TestCase):
    def test_curved_painterly_chroma_smear(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "fig.png")
            im = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
            ImageDraw.Draw(im).ellipse([20, 20, 100, 100], fill=(240, 80, 60, 255))
            im.save(src)

            common = ["--from", src, "--angle", "180", "--length", "140", "--size", "100",
                      "--echoes", "2", "--echo-gap", "35", "--lines", "6", "--no-crop", "--pad", "180", "--art", d]
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc1 = smear.main(["s/straight"] + common)
                rc2 = smear.main(["s/curved"] + common + ["--curve", "32", "--painterly", "--chroma", "4"])
            self.assertEqual((rc1, rc2), (0, 0), buf.getvalue())
            side = json.load(open(os.path.join(d, "s", "curved.smear.json"), encoding="utf-8"))
            self.assertEqual(side["curve"], 32.0)
            self.assertTrue(side["painterly"])
            self.assertEqual(side["chroma"], 4.0)

            a_str = np.asarray(Image.open(os.path.join(d, "s", "straight.png")).convert("RGBA"), np.float32)
            a_crv = np.asarray(Image.open(os.path.join(d, "s", "curved.png")).convert("RGBA"), np.float32)
            # Far-left trail should curve upward (smaller mean y than straight trail!)
            far_x = slice(20, 150)
            y_idx = np.arange(a_str.shape[0], dtype=np.float32)[:, None]
            w_str = a_str[:, far_x, 3]
            w_crv = a_crv[:, far_x, 3]
            self.assertGreater(float(w_crv.sum()), 100.0)
            y_mean_str = float((y_idx * w_str).sum() / w_str.sum())
            y_mean_crv = float((y_idx * w_crv).sum() / w_crv.sum())
            self.assertLess(y_mean_crv, y_mean_str - 6.0)

            # Chroma split produces horizontal R vs B channel separation
            trail_slice = a_crv[:, far_x, :]
            diff_rb = float(np.abs(trail_slice[:, :, 0] - trail_slice[:, :, 2]).mean())
            self.assertGreater(diff_rb, 1.0)


class TestReelV9Upgrades(unittest.TestCase):
    def test_frame_names_supports_zero_padded_format_spec(self):
        self.assertEqual(
            reel.frame_names({"frames": "relic/card_spin_f{k:03d}", "count": 4}),
            ["relic/card_spin_f000", "relic/card_spin_f001", "relic/card_spin_f002", "relic/card_spin_f003"],
        )
        self.assertEqual(
            reel.frame_names({"frames": "s/spin_f{k}", "count": 3}),
            ["s/spin_f0", "s/spin_f1", "s/spin_f2"],
        )

    def test_tactile_easing_presets_and_critic_recognition(self):
        for kind in ("overshoot", "snap_back", "spring_settle"):
            self.assertAlmostEqual(reel.ease(kind, 0.0), 0.0, places=5)
            self.assertAlmostEqual(reel.ease(kind, 1.0), 1.0, places=5)
            samples = [reel.ease(kind, i / 40.0) for i in range(41)]
            self.assertGreater(max(samples), 1.03, f"{kind} must overshoot target")
        # snap_back specifically pulls back below 0 during anticipation
        self.assertLess(min(reel.ease("snap_back", i / 40.0) for i in range(20)), -0.02)
        # Critic recognizes tactile presets as self-overshooting hero curves
        for kind in ("overshoot", "snap_back", "spring_settle"):
            tr = [{"node": "Hud.Hero", "prop": "scale", "ease": kind, "keys": [[0, 0.3], [0.35, 1.0]]}]
            notes = reel.critique(tr, 2.0, 24, ["Hud.Hero"])
            self.assertFalse(any("overshoot" in n["note"] for n in notes), (kind, notes))

    def test_parallel_and_cached_reel_rendering_matches_sequential_and_is_fast(self):
        # Minimal valid compiled ScreenGui model
        model = {
            "Name": "Bench",
            "ClassName": "ScreenGui",
            "Properties": {},
            "Children": [
                {
                    "Name": "Root",
                    "ClassName": "Frame",
                    "Properties": {
                        "Size": {"UDim2": [[0, 320], [0, 120]]},
                        "Position": {"UDim2": [[0, 100], [0, 100]]},
                        "BackgroundColor3": {"Color3": [0.15, 0.25, 0.45]},
                        "BackgroundTransparency": 0.0,
                    },
                    "Children": [],
                }
            ],
        }
        tracks = [
            {"node": "Root", "prop": "dx", "ease": "spring_settle", "keys": [[0.0, -80.0], [1.0, 0.0], [3.0, 0.0]]},
        ]
        # Compare 1-worker vs 4-worker deterministic output + benchmark 60 frames via CLI subprocess (real ProcessPoolExecutor)
        t0 = time.perf_counter()
        f_seq, _ = reel.render_frames(model, tracks, 12, 12, 640, 360, "desktop", [0, 0, 640, 360], 0.5, "", workers=1)
        f_par, _ = reel.render_frames(model, tracks, 12, 12, 640, 360, "desktop", [0, 0, 640, 360], 0.5, "", workers=4)
        self.assertEqual(len(f_seq), len(f_par))
        for (ts, ims), (tp, imp) in zip(f_seq, f_par):
            self.assertAlmostEqual(ts, tp, places=6)
            self.assertEqual(ims.tobytes(), imp.tobytes())

        # Subprocess CLI 60-frame benchmark (exercises full ProcessPoolExecutor path)
        with tempfile.TemporaryDirectory() as d:
            ui_dir, mod_dir, out_dir = os.path.join(d, "ui"), os.path.join(d, "models"), os.path.join(d, "out")
            os.makedirs(ui_dir)
            os.makedirs(mod_dir)
            with open(os.path.join(mod_dir, "Bench.model.json"), "w", encoding="utf-8") as fh:
                json.dump(model, fh)
            with open(os.path.join(ui_dir, "Bench.reel.json"), "w", encoding="utf-8") as fh:
                json.dump({"duration": 3.0, "fps": 20, "viewport": "phone", "scale": 0.5, "tracks": tracks}, fh)
            t1 = time.perf_counter()
            r = subprocess.run(
                [sys.executable, os.path.join(UI, "reel.py"), "Bench", "--ui", ui_dir, "--models", mod_dir, "--out", out_dir, "--art", os.path.join(d, "art")],
                capture_output=True, text=True, check=False,
            )
            dt = time.perf_counter() - t1
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "Bench.gif")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "Bench.reel.png")))
            self.assertLess(dt, 25.0, f"60-frame reel took {dt:.1f}s (expected fast parallel render)")


class TestCoherenceRoutesAndPlanGates(unittest.TestCase):
    def test_anti_pil_detector_flags_flat_geometry_and_passes_textured_art(self):
        flat = coherence.detect_flat_primitive(_flat_pil_art(180))
        crafted = coherence.detect_flat_primitive(_shaded_orb(180, light_dir=(-0.707, -0.707), noise_amp=14.0))
        self.assertTrue(flat["flagged"], flat)
        self.assertGreaterEqual(flat["pil_score"], coherence.PIL_FLAG_THRESHOLD)
        self.assertFalse(crafted["flagged"], crafted)
        self.assertLess(crafted["pil_score"], flat["pil_score"] - 0.3)

    def test_lighting_coherence_passes_aligned_and_flags_conflicting_lights(self):
        tl_a = _shaded_orb(160, light_dir=(-0.707, -0.707), seed=1)
        tl_b = _shaded_orb(160, light_dir=(-0.60, -0.80), base_rgb=(120, 165, 200), seed=2)
        br_c = _shaded_orb(160, light_dir=(0.707, 0.707), base_rgb=(200, 120, 120), seed=3)

        ok = coherence.check_lighting_coherence([("a", tl_a), ("b", tl_b)])
        self.assertTrue(ok["coherent"], ok)
        self.assertLess(ok["max_spread_deg"], 40.0)

        bad = coherence.check_lighting_coherence([("a", tl_a), ("c", br_c)])
        self.assertFalse(bad["coherent"], bad)
        self.assertGreater(bad["max_spread_deg"], 75.0)
        self.assertGreaterEqual(len(bad["conflicts"]), 1)

    def test_coherence_cli_writes_report_and_diffmap(self):
        with tempfile.TemporaryDirectory() as d:
            specs = os.path.join(d, "specs")
            art = os.path.join(specs, "art", "relic")
            refs = os.path.join(specs, "refs", "relic")
            ui = os.path.join(d, "build")
            os.makedirs(os.path.join(specs, "identities"))
            os.makedirs(art)
            os.makedirs(refs)
            os.makedirs(ui)

            # Save a reference still and matching desktop render
            ref_path = os.path.join(refs, "ref1.png")
            _shaded_orb(220, light_dir=(-0.707, -0.707), base_rgb=(180, 140, 80)).convert("RGB").save(ref_path)
            _shaded_orb(220, light_dir=(-0.707, -0.707), base_rgb=(175, 138, 82)).convert("RGB").save(os.path.join(ui, "RelicHud.desktop.png"))

            # Two pieces: one good top-left orb, one conflicting bottom-right flat PIL piece
            _shaded_orb(180, light_dir=(-0.707, -0.707), seed=1).save(os.path.join(art, "orb_good.png"))
            _flat_pil_art(180).save(os.path.join(art, "pil_bad.png"))

            with open(os.path.join(specs, "identities", "relic.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "relic", "references": [{"image": ref_path.replace("\\", "/")}]}, fh)
            spec = {
                "name": "RelicHud", "kind": "hud", "quality": "hero", "identity": "relic", "focus": "Root.Bad",
                "root": {"type": "panel", "name": "Root", "children": [
                    {"type": "image", "name": "Good", "art": "art:relic/orb_good"},
                    {"type": "image", "name": "Bad", "art": "art:relic/pil_bad"},
                ]},
            }
            with open(os.path.join(specs, "RelicHud.json"), "w", encoding="utf-8") as fh:
                json.dump(spec, fh)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = coherence.main(["RelicHud", "--specs", specs, "--art", os.path.join(specs, "art"), "--ui", ui, "--no-ml"])
            self.assertEqual(rc, 1)  # pil_bad triggers anti-PIL failure
            payload = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["status"], "fail")
            self.assertGreaterEqual(payload["pil_flags"], 1)
            self.assertTrue(os.path.isfile(os.path.join(ui, "RelicHud.diffmap.png")))
            self.assertTrue(os.path.isfile(os.path.join(ui, "RelicHud.coherence.json")))

    def test_routes_json_and_plan_v9_sidecars_and_coherence_gate(self):
        tab = routes.table()
        for rname in ("svg", "paint", "typecraft"):
            self.assertIn(rname, tab)
            self.assertEqual(tab[rname]["status"], "golden")
        self.assertTrue(tab["drawn"].get("hero_banned"))

        with tempfile.TemporaryDirectory() as root:
            specs = os.path.join(root, "ui")
            refs = os.path.join(specs, "refs", "g")
            art = os.path.join(specs, "art", "g")
            ui_out = os.path.join(root, "build")
            os.makedirs(os.path.join(specs, "identities"))
            os.makedirs(refs)
            os.makedirs(art)
            os.makedirs(ui_out)
            for f in ("a.png", "b.png"):
                Image.new("RGB", (1920, 1080)).save(os.path.join(refs, f))
            man = refsdb.index(refs)
            for s in man["stills"]:
                s.update({"kind": "hud", "typed": "tag"})
            refsdb.save_manifest(refs, man)
            open(os.path.join(refs, "REFS.md"), "w", encoding="utf-8").write("# refs\n")
            with open(os.path.join(specs, "identities", "g.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "g", "fonts": {"font": "Oswald"}, "shape": {"line": "#000000"}, "bans": ["x"],
                           "minimums": {"text": 14}, "references": [{"image": os.path.join(refs, "a.png").replace("\\", "/")}]}, fh)

            # Test all three v9 sidecars (.svg.json, .paint.json, .typecraft.json)
            for ext, route_name in (("svg.json", "svg"), ("paint.json", "paint"), ("typecraft.json", "typecraft")):
                stem = f"hero_{route_name}"
                Image.new("RGBA", (64, 64), (200, 180, 100, 255)).save(os.path.join(art, f"{stem}.png"))
                open(os.path.join(art, f"{stem}.{ext}"), "w", encoding="utf-8").write("{}")
                spec = {
                    "name": "Scr", "kind": "hud", "quality": "hero", "identity": "g", "focus": "Root.Hero",
                    "root": {"type": "panel", "name": "Root", "children": [{"type": "image", "name": "Hero", "art": f"art:g/{stem}"}]},
                }
                with open(os.path.join(specs, "Scr.json"), "w", encoding="utf-8") as fh:
                    json.dump(spec, fh)
                stages, _ = plan.plan("Scr", specs, os.path.join(root, "models"), ui_out, os.path.join(root, "starter"),
                                      os.path.join(root, "v.json"), os.path.join(specs, "refs").replace("\\", "/"))
                st = {s["stage"]: s for s in stages}
                p_checks = {c["check"]: c for c in st["pieces"]["checks"]}
                self.assertTrue(p_checks["hero piece"]["done"], (route_name, p_checks["hero piece"]))
                self.assertIn(route_name, p_checks["hero piece"]["detail"])
                self.assertTrue(p_checks["medium"]["done"])
                # Coherence status surfaced in assemble stage
                a_checks = {c["check"]: c for c in st["assemble"]["checks"]}
                self.assertIn("coherence", a_checks)
                self.assertFalse(a_checks["coherence"]["done"])

            # Write passing coherence report -> assemble coherence check passes
            with open(os.path.join(ui_out, "Scr.coherence.json"), "w", encoding="utf-8") as fh:
                json.dump({"schema": 1, "status": "pass", "pieces_checked": 1, "pil_flags": [], "lighting": {"max_spread_deg": 5.0}}, fh)
            stages, _ = plan.plan("Scr", specs, os.path.join(root, "models"), ui_out, os.path.join(root, "starter"),
                                  os.path.join(root, "v.json"), os.path.join(specs, "refs").replace("\\", "/"))
            st = {s["stage"]: s for s in stages}
            a_checks = {c["check"]: c for c in st["assemble"]["checks"]}
            self.assertTrue(a_checks["coherence"]["done"])


if __name__ == "__main__":
    unittest.main()
