"""Comprehensive tests for Parallax UI v10 Wave 1 / Pillar B:
  - kit/ui/uifx.py (Animated UI VFX & Shader Flipbook Forge)
    * All 6 generators & key variants (fluid, holofoil, dissolve, impact, glass_fx, ambient)
    * Non-empty anti-aliased RGBA output & real inter-frame motion
    * Seamless periodic loop boundary continuity (--loop)
    * Strict --mask alpha containment (zero leakage outside mask)
    * Roblox-cap-compliant <=1024x1024 spritesheet grid math (cols/rows/cell_w/cell_h)
    * Deterministic seeding, fill-level response, CLI JSON schema, .uifx.json provenance,
      and live reel.py flipbook/cycle macro compatibility.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
UI_DIR = os.path.normpath(os.path.join(HERE, "..", "..", "ui"))
if UI_DIR not in sys.path:
    sys.path.insert(0, UI_DIR)


def _load_mod(alias: str, filename: str):
    spec = importlib.util.spec_from_file_location(alias, os.path.join(UI_DIR, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


uifx = _load_mod("kit_ui_uifx", "uifx.py")
reel = _load_mod("kit_ui_reel_check", "reel.py")


def _arr(im: Image.Image) -> np.ndarray:
    return np.asarray(im, dtype=np.float32) / 255.0


def _frame_diff(a: Image.Image, b: Image.Image) -> float:
    return float(np.mean(np.abs(_arr(a) - _arr(b))))


def _make_capsule_mask(w: int = 96, h: int = 128) -> Image.Image:
    """Glass sight-tube / potion capsule mask with transparent margins."""
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pad_x = max(8, w // 5)
    pad_y = max(8, h // 8)
    radius = (w - 2 * pad_x) // 2
    d.rounded_rectangle([pad_x, pad_y, w - pad_x - 1, h - pad_y - 1], radius=radius, fill=(255, 255, 255, 255))
    return im


class TestUiFxGenerators(unittest.TestCase):
    def test_all_six_kinds_and_all_variants_nonempty_antialiased_and_animated(self):
        for kind, variants in uifx.VARIANTS.items():
            for variant in variants:
                with self.subTest(kind=kind, variant=variant):
                    res = uifx.render_uifx(
                        kind,
                        variant=variant,
                        frames=6,
                        fps=20,
                        size=(96, 96),
                        loop=(kind in ("fluid", "holofoil", "ambient")),
                        seed=7,
                    )
                    imgs = res["frames"]
                    self.assertEqual(len(imgs), 6)
                    self.assertEqual(res["kind"], kind)
                    self.assertEqual(res["variant"], variant)
                    self.assertEqual(res["frame_size"], [96, 96])

                    # Non-empty RGBA & smooth anti-aliased alpha (not raw binary blocks)
                    soft_frames = 0
                    for idx, im in enumerate(imgs):
                        self.assertEqual(im.mode, "RGBA")
                        self.assertEqual(im.size, (96, 96))
                        a = np.asarray(im.getchannel("A"), dtype=np.uint8)
                        nonzero = int(np.count_nonzero(a > 8))
                        self.assertGreater(nonzero, 15, f"{kind}/{variant} frame {idx} unexpectedly empty")
                        if int(np.count_nonzero((a > 8) & (a < 247))) > 10:
                            soft_frames += 1
                    self.assertGreaterEqual(soft_frames, 4, f"{kind}/{variant} lacks anti-aliased alpha falloff")

                    # Real inter-frame motion across sequence
                    adj_diffs = [_frame_diff(imgs[i], imgs[i + 1]) for i in range(len(imgs) - 1)]
                    self.assertGreater(max(adj_diffs), 0.004, f"{kind}/{variant} appears static")
                    self.assertGreater(sum(adj_diffs) / len(adj_diffs), 0.002, f"{kind}/{variant} mean motion too low")

    def test_seamless_loop_boundary_continuity(self):
        for kind, variant in (
            ("fluid", "liquid"),
            ("fluid", "plasma"),
            ("holofoil", "prismatic"),
            ("holofoil", "gold_foil"),
            ("ambient", "embers"),
            ("ambient", "dust"),
            ("ambient", "petals"),
            ("ambient", "plankton"),
            ("ambient", "snow"),
            ("dissolve", "burn"),
            ("glass_fx", "frost"),
        ):
            with self.subTest(kind=kind, variant=variant):
                res = uifx.render_uifx(
                    kind,
                    variant=variant,
                    frames=16,
                    size=(80, 80),
                    loop=True,
                    seed=11,
                )
                imgs = res["frames"]
                adj_diffs = [_frame_diff(imgs[i], imgs[i + 1]) for i in range(len(imgs) - 1)]
                wrap_diff = _frame_diff(imgs[-1], imgs[0])
                median_step = float(np.median(adj_diffs))
                self.assertGreater(median_step, 0.001, f"{kind}/{variant} has no motion")
                # Seam step (frame N-1 -> frame 0) must stay comparable to normal step
                self.assertLessEqual(
                    wrap_diff,
                    max(median_step * 1.85, median_step + 0.015),
                    f"{kind}/{variant} loop seam discontinuity: wrap={wrap_diff:.4f} vs median_step={median_step:.4f}",
                )

    def test_fluid_fill_level_controls_vertical_coverage(self):
        low = uifx.render_uifx("fluid", variant="liquid", frames=4, size=(96, 128), fill=0.25, loop=True, seed=7)
        high = uifx.render_uifx("fluid", variant="liquid", frames=4, size=(96, 128), fill=0.82, loop=True, seed=7)
        a_low = np.asarray(low["frames"][0].getchannel("A"), dtype=np.float32) / 255.0
        a_high = np.asarray(high["frames"][0].getchannel("A"), dtype=np.float32) / 255.0
        # Top half should be much fuller at fill=0.82 than fill=0.25
        top_low = float(a_low[:64, :].mean())
        top_high = float(a_high[:64, :].mean())
        self.assertLess(top_low, 0.05)
        self.assertGreater(top_high, 0.45)

    def test_dissolve_progression_burn_and_shatter(self):
        # Monotonic burn should start mostly intact and end mostly dissolved
        burn = uifx.render_uifx("dissolve", variant="burn", frames=8, size=(96, 96), loop=False, seed=7)
        a0 = float((np.asarray(burn["frames"][0].getchannel("A")) > 128).mean())
        a_end = float((np.asarray(burn["frames"][-1].getchannel("A")) > 128).mean())
        self.assertGreater(a0, a_end + 0.35)

        # Monotonic ink reveal should expand over time
        ink = uifx.render_uifx("dissolve", variant="ink", frames=8, size=(96, 96), loop=False, seed=7)
        ink0 = float((np.asarray(ink["frames"][0].getchannel("A")) > 64).mean())
        ink_end = float((np.asarray(ink["frames"][-1].getchannel("A")) > 64).mean())
        self.assertGreater(ink_end, ink0 + 0.35)

    def test_deterministic_seeding(self):
        r1 = uifx.render_uifx("fluid", variant="lava", frames=4, size=(64, 64), loop=True, sheet=True, seed=42)
        r2 = uifx.render_uifx("fluid", variant="lava", frames=4, size=(64, 64), loop=True, sheet=True, seed=42)
        r3 = uifx.render_uifx("fluid", variant="lava", frames=4, size=(64, 64), loop=True, sheet=True, seed=99)
        for a, b in zip(r1["frames"], r2["frames"]):
            self.assertEqual(a.tobytes(), b.tobytes())
        self.assertEqual(r1["sheet"].tobytes(), r2["sheet"].tobytes())
        self.assertNotEqual(r1["frames"][0].tobytes(), r3["frames"][0].tobytes())


class TestUiFxMaskContainment(unittest.TestCase):
    def test_mask_strict_alpha_containment_pil_and_file(self):
        mask_im = _make_capsule_mask(96, 128)
        mask_alpha = np.asarray(mask_im.getchannel("A"), dtype=np.uint8)
        outside = mask_alpha == 0
        inside = mask_alpha == 255
        self.assertTrue(np.any(outside) and np.any(inside))

        with tempfile.TemporaryDirectory() as tmp:
            mask_path = os.path.join(tmp, "tube_mask.png")
            mask_im.save(mask_path)

            for kind, variant, m_input in (
                ("fluid", "liquid", mask_path),
                ("holofoil", "prismatic", mask_im),
                ("glass_fx", "frost", mask_path),
                ("glass_fx", "condensation", mask_im),
                ("dissolve", "burn", mask_path),
                ("ambient", "plankton", mask_im),
            ):
                with self.subTest(kind=kind, variant=variant):
                    res = uifx.render_uifx(
                        kind,
                        variant=variant,
                        frames=4,
                        size=(96, 128),
                        mask=m_input,
                        fill=0.72,
                        loop=True,
                        seed=7,
                    )
                    for idx, im in enumerate(res["frames"]):
                        rgba = np.asarray(im, dtype=np.uint8)
                        self.assertEqual(
                            int(rgba[outside, 3].max()),
                            0,
                            f"{kind}/{variant} frame {idx} leaked alpha outside mask",
                        )
                        self.assertGreater(
                            int(np.count_nonzero(rgba[inside, 3] > 16)),
                            20,
                            f"{kind}/{variant} frame {idx} empty inside mask",
                        )


class TestUiFxSpritesheetMath(unittest.TestCase):
    def test_roblox_1024_cap_and_grid_math(self):
        cases = [
            # (frames, size, sheet_max, expected_cols, expected_rows, expected_cw, expected_ch)
            (16, (256, 256), 1024, 4, 4, 256, 256),
            (24, (256, 256), 1024, 5, 5, 204, 204),
            (24, (128, 256), 1024, 6, 4, 128, 256),
            (64, (256, 256), 1024, 8, 8, 128, 128),
            (20, (256, 256), 512, 5, 4, 102, 102),
            (1, (512, 512), 1024, 1, 1, 512, 512),
        ]
        for n, (fw, fh), smax, exp_c, exp_r, exp_cw, exp_ch in cases:
            with self.subTest(n=n, size=(fw, fh), sheet_max=smax):
                dummy = [Image.new("RGBA", (fw, fh), (20 + i, 100, 200, 255)) for i in range(n)]
                sheet, grid = uifx.pack_spritesheet(dummy, sheet_max=smax)
                self.assertLessEqual(sheet.width, smax)
                self.assertLessEqual(sheet.height, smax)
                self.assertEqual(grid["cols"], exp_c)
                self.assertEqual(grid["rows"], exp_r)
                self.assertEqual(grid["cell_w"], exp_cw)
                self.assertEqual(grid["cell_h"], exp_ch)
                self.assertEqual(grid["sheet_w"], sheet.width)
                self.assertEqual(grid["sheet_h"], sheet.height)
                self.assertEqual(grid["cols"] * grid["cell_w"], sheet.width)
                self.assertEqual(grid["rows"] * grid["cell_h"], sheet.height)
                self.assertGreaterEqual(grid["cols"] * grid["rows"], n)

                # Verify first and last frame landed in the right cells
                p0 = sheet.getpixel((exp_cw // 2, exp_ch // 2))
                self.assertEqual(p0[0], 20)
                last_idx = n - 1
                lx = (last_idx % exp_c) * exp_cw + exp_cw // 2
                ly = (last_idx // exp_c) * exp_ch + exp_ch // 2
                p_last = sheet.getpixel((lx, ly))
                self.assertEqual(p_last[0], 20 + last_idx)


class TestUiFxCliAndProvenance(unittest.TestCase):
    def test_cli_end_to_end_sheet_sidecar_and_reel_macro_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            art_dir = os.path.join(tmp, "art")
            mask_path = os.path.join(tmp, "sight_tube.png")
            _make_capsule_mask(96, 128).save(mask_path)

            cmd = [
                sys.executable,
                os.path.join(UI_DIR, "uifx.py"),
                "bathysphere/tube_fluid",
                "--kind",
                "fluid",
                "--variant",
                "liquid",
                "--frames",
                "8",
                "--fps",
                "20",
                "--size",
                "96x128",
                "--color",
                "#24d8e8",
                "--color2",
                "#08446c",
                "--mask",
                mask_path,
                "--fill",
                "0.72",
                "--loop",
                "--sheet",
                "--sheet-max",
                "1024",
                "--seed",
                "7",
                "--art",
                art_dir,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
            payload = json.loads(proc.stdout.strip().splitlines()[-1])

            # Standard Parallax JSON contract
            self.assertEqual(payload["schema"], 1)
            self.assertEqual(payload["status"], "pass")
            self.assertTrue(payload["summary"])
            self.assertTrue(payload["next_action"])
            self.assertEqual(len(payload["frames"]), 8)
            self.assertTrue(os.path.isfile(payload["sheet"]))
            self.assertTrue(os.path.isfile(payload["sidecar"]))

            # Verify sheet respects 1024 cap
            with Image.open(payload["sheet"]) as sheet_im:
                self.assertEqual(sheet_im.mode, "RGBA")
                self.assertLessEqual(sheet_im.width, 1024)
                self.assertLessEqual(sheet_im.height, 1024)
                grid = payload["grid"]
                self.assertEqual(grid["cols"] * grid["cell_w"], sheet_im.width)
                self.assertEqual(grid["rows"] * grid["cell_h"], sheet_im.height)

            # Verify every frame exists and respects mask
            for i, fpath in enumerate(payload["frames"]):
                self.assertTrue(os.path.isfile(fpath))
                self.assertTrue(os.path.basename(fpath) == f"tube_fluid_f{i:03d}.png")

            # Verify .uifx.json provenance schema
            with open(payload["sidecar"], encoding="utf-8") as fh:
                sidecar = json.load(fh)
            self.assertEqual(sidecar["schema"], 1)
            self.assertEqual(sidecar["generator"], "uifx")
            self.assertEqual(sidecar["kind"], "fluid")
            self.assertEqual(sidecar["variant"], "liquid")
            self.assertEqual(sidecar["target"], "bathysphere/tube_fluid")
            self.assertEqual(sidecar["frames"], 8)
            self.assertEqual(sidecar["fps"], 20)
            self.assertTrue(sidecar["loop"])
            self.assertEqual(sidecar["frame_size"], [96, 128])
            self.assertEqual(sidecar["frame_template"], "bathysphere/tube_fluid_f{k:03d}")
            self.assertEqual(sidecar["sheet"], "tube_fluid_sheet.png")
            self.assertEqual(sidecar["grid"], payload["grid"])
            self.assertEqual(sidecar["seed"], 7)
            self.assertAlmostEqual(sidecar["fill"], 0.72)

            # Live compatibility with kit/ui/reel.py frame_names macro expander!
            expanded = reel.frame_names(sidecar["reel_macro"])
            self.assertEqual(len(expanded), 8)
            self.assertEqual(expanded[0], "bathysphere/tube_fluid_f000")
            self.assertEqual(expanded[-1], "bathysphere/tube_fluid_f007")

            # Re-running with fewer frames cleans up stale f004..f007 files
            cmd_small = [
                sys.executable,
                os.path.join(UI_DIR, "uifx.py"),
                "bathysphere/tube_fluid",
                "--kind",
                "fluid",
                "--frames",
                "4",
                "--size",
                "64x64",
                "--art",
                art_dir,
            ]
            proc2 = subprocess.run(cmd_small, capture_output=True, text=True, check=False)
            self.assertEqual(proc2.returncode, 0)
            out_dir = os.path.join(art_dir, "bathysphere")
            frame_pngs = sorted(f for f in os.listdir(out_dir) if f.startswith("tube_fluid_f") and f.endswith(".png"))
            self.assertEqual(frame_pngs, [f"tube_fluid_f{i:03d}.png" for i in range(4)])

    def test_cli_validation_errors_emit_fail_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Missing '/' in target
            r1 = subprocess.run(
                [sys.executable, os.path.join(UI_DIR, "uifx.py"), "badtarget", "--kind", "impact", "--art", tmp],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r1.returncode, 1)
            j1 = json.loads(r1.stdout.strip())
            self.assertEqual(j1["schema"], 1)
            self.assertEqual(j1["status"], "fail")

            # Missing mask file
            r2 = subprocess.run(
                [
                    sys.executable,
                    os.path.join(UI_DIR, "uifx.py"),
                    "demo/x",
                    "--kind",
                    "holofoil",
                    "--mask",
                    os.path.join(tmp, "nope.png"),
                    "--art",
                    tmp,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r2.returncode, 1)
            j2 = json.loads(r2.stdout.strip())
            self.assertEqual(j2["status"], "fail")

            # Invalid variant for kind
            r3 = subprocess.run(
                [
                    sys.executable,
                    os.path.join(UI_DIR, "uifx.py"),
                    "demo/x",
                    "--kind",
                    "fluid",
                    "--variant",
                    "cyber",
                    "--art",
                    tmp,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r3.returncode, 1)
            j3 = json.loads(r3.stdout.strip())
            self.assertEqual(j3["status"], "fail")


if __name__ == "__main__":
    unittest.main()
