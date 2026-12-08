"""Tests for Creative Director v3 design-time rules, rendered-frame craft_gate.py, showcase 1:1 details, and review --v3.

Run:
  python -m pytest kit/test/python/test_vfx_craft_gate.py -q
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
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DIRECTOR_PY = os.path.join(ROOT, "kit", "vfx", "director.py")
CRAFT_GATE_PY = os.path.join(ROOT, "kit", "vfx", "craft_gate.py")
SHOWCASE_PY = os.path.join(ROOT, "kit", "vfx", "showcase.py")
DIRECTOR_RULES = os.path.join(ROOT, "kit", "knowledge", "vault", "vfx", "director_rules.json")


def _load_mod(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


director = _load_mod("vfx_director_v3_test", DIRECTOR_PY)
craft_gate = _load_mod("vfx_craft_gate_test", CRAFT_GATE_PY)
showcase = _load_mod("vfx_showcase_v3_test", SHOWCASE_PY)


def _blank_bg(h: int = 180, w: int = 320, val: tuple[int, int, int] = (18, 20, 28)) -> np.ndarray:
    arr = np.zeros((h, w, 3), dtype=np.float64)
    arr[..., 0], arr[..., 1], arr[..., 2] = val
    return arr


def _organic_wisp_frame(
    t_idx: int,
    h: int = 180,
    w: int = 320,
    cx: float = 160.0,
    cy: float = 95.0,
) -> np.ndarray:
    """Render an organic, feathered, multi-band animated wisp silhouette that evolves over time."""
    arr = _blank_bg(h, w)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    shift_x = cx + 18.0 * np.sin(t_idx * 0.45)
    shift_y = cy - 12.0 * np.cos(t_idx * 0.35)
    dx = (xx - shift_x) / (34.0 + 4.0 * np.sin(t_idx * 0.6))
    dy = (yy - shift_y) / (46.0 + 5.0 * np.cos(t_idx * 0.5))
    theta = np.arctan2(dy, dx)
    r = np.sqrt(dx * dx + dy * dy)
    # Multi-lobe jagged organic boundary (not a square, not a smooth circle)
    lobe = 0.72 + 0.34 * np.sin(5.0 * theta + t_idx * 0.5) + 0.22 * np.cos(8.0 * theta - t_idx * 0.8)
    dist = r / np.maximum(lobe, 0.2)
    alpha = np.clip(1.0 - dist, 0.0, 1.0) ** 1.4
    # Rich multi-band internal texture energy (high local_std + 4 luminance bands)
    stripes = 0.5 + 0.5 * np.sin(0.42 * xx + 0.31 * yy + t_idx * 1.1) * np.cos(0.37 * yy - 0.25 * xx)
    core = np.clip(1.0 - dist * 1.6, 0.0, 1.0)
    r_col = 40.0 + 170.0 * stripes + 45.0 * core
    g_col = 30.0 + 120.0 * (1.0 - stripes) + 95.0 * core
    b_col = 85.0 + 135.0 * stripes + 35.0 * core
    arr[..., 0] = arr[..., 0] * (1.0 - alpha) + np.clip(r_col, 0, 245) * alpha
    arr[..., 1] = arr[..., 1] * (1.0 - alpha) + np.clip(g_col, 0, 245) * alpha
    arr[..., 2] = arr[..., 2] * (1.0 - alpha) + np.clip(b_col, 0, 245) * alpha
    return arr


class TestDirectorV3MethodQualityRules(unittest.TestCase):
    def test_rules_registered_in_json_and_lints(self):
        rules = json.load(open(DIRECTOR_RULES, encoding="utf-8"))["rules"]
        by_id = {r["id"]: r for r in rules}
        for rid, rtype in (
            ("plain-square-dissolve-card", "plain_square_dissolve_card"),
            ("opaque-haze-blob", "opaque_haze_blob"),
            ("square-water-tile", "square_water_tile"),
            ("mismatched-cloth-skin", "mismatched_cloth_skin"),
        ):
            self.assertIn(rid, by_id)
            self.assertEqual(by_id[rid]["type"], rtype)
            self.assertIn(rtype, director.LINTS)

    def test_plain_square_dissolve_card_catches_plain_and_allows_masked(self):
        orig_spec = director.texture_spec
        try:
            specs = {
                "bad_plain_dither": {
                    "recipe": "dissolve",
                    "from": "plain",
                    "dissolve": {"pattern": "dither", "cells": 16},
                },
                "good_silhouette_dither": {
                    "recipe": "dissolve",
                    "from": "plain",
                    "dissolve": {"pattern": "dither", "mask": "silhouette", "cells": 16},
                },
            }
            director.texture_spec = lambda k: specs.get(k)
            bad = {
                "version": 3,
                "layers": [
                    {"name": "dither_card", "kind": "mesh", "shape": "cards", "texture": "bad_plain_dither", "surface": 1}
                ],
            }
            good = {
                "version": 3,
                "layers": [
                    {"name": "dither_card", "kind": "mesh", "shape": "cards", "texture": "good_silhouette_dither", "surface": 1}
                ],
            }
            self.assertTrue(director.lint_plain_square_dissolve_card(bad))
            self.assertEqual(director.lint_plain_square_dissolve_card(good), [])
        finally:
            director.texture_spec = orig_spec

    def test_opaque_haze_blob_catches_egg_and_allows_clear_shimmer(self):
        bad_egg = {
            "version": 3,
            "layers": [
                {
                    "name": "haze_egg",
                    "kind": "mesh",
                    "shape": "sphere",
                    "material": "Glass",
                    "haze": {"scale": 1.15, "strength": 0.6},
                    "scale": [[0, [2.0, 3.0, 2.0]], [0.5, [4.8, 6.4, 4.8]]],
                    "transparency": [[0, 0.80], [0.25, 0.66], [1, 1.0]],
                }
            ],
        }
        good_shimmer = {
            "version": 3,
            "layers": [
                {
                    "name": "haze_shimmer",
                    "kind": "mesh",
                    "shape": "sphere",
                    "material": "Glass",
                    "haze": {"scale": 1.15, "strength": 0.6},
                    "scale": [[0, [2.0, 3.0, 2.0]], [0.5, [4.8, 6.4, 4.8]]],
                    "transparency": [[0, 0.96], [0.25, 0.94], [1, 1.0]],
                }
            ],
        }
        self.assertTrue(director.lint_opaque_haze_blob(bad_egg))
        self.assertEqual(director.lint_opaque_haze_blob(good_shimmer), [])

        # Also verify expanded form where VfxTech strips `haze` and creates `<host>_haze`
        expanded_bad = {
            "version": 3,
            "layers": [
                {
                    "name": "haze_egg",
                    "kind": "mesh",
                    "shape": "sphere",
                    "material": "Glass",
                    "scale": [4.8, 6.4, 4.8],
                    "transparency": [[0, 0.80], [0.25, 0.66], [1, 1.0]],
                },
                {
                    "name": "haze_egg_haze",
                    "kind": "mesh",
                    "shape": "sphere",
                    "material": "Glass",
                    "scale": [5.5, 7.3, 5.5],
                    "transparency": [[0, 0.99], [0.25, 0.97], [1, 1.0]],
                },
            ],
        }
        self.assertTrue(director.lint_opaque_haze_blob(expanded_bad))

    def test_square_water_tile_catches_opaque_square_and_allows_disc_or_glass(self):
        orig_seq = director._seq_doc
        try:
            seqs = {
                "sq_water": {"sim": "water", "args": {"recipe": "surge", "depth": 0.12, "damp": 0.4}},
                "disc_water": {"sim": "water", "args": {"recipe": "surge", "shape": "disc", "depth": 0.12, "damp": 0.4}},
            }
            director._seq_doc = lambda k: seqs.get(k)
            bad = {
                "version": 3,
                "layers": [
                    {
                        "name": "water_tank",
                        "kind": "mesh",
                        "shape": "seq",
                        "material": "SmoothPlastic",
                        "texture": "flow_water_caustic_fb",
                        "params": {"seq": "sq_water"},
                        "transparency": [[0, 0.04], [1, 1.0]],
                    }
                ],
            }
            good_disc = {
                "version": 3,
                "layers": [
                    {
                        "name": "water_disc",
                        "kind": "mesh",
                        "shape": "seq",
                        "material": "SmoothPlastic",
                        "texture": "flow_water_caustic_fb",
                        "params": {"seq": "disc_water"},
                        "transparency": [[0, 0.04], [1, 1.0]],
                    }
                ],
            }
            good_glass = {
                "version": 3,
                "layers": [
                    {
                        "name": "water_glass",
                        "kind": "mesh",
                        "shape": "seq",
                        "material": "Glass",
                        "texture": "flow_water_caustic_fb",
                        "params": {"seq": "sq_water"},
                        "transparency": [[0, 0.25], [1, 1.0]],
                    }
                ],
            }
            self.assertTrue(director.lint_square_water_tile(bad))
            self.assertEqual(director.lint_square_water_tile(good_disc), [])
            self.assertEqual(director.lint_square_water_tile(good_glass), [])
        finally:
            director._seq_doc = orig_seq

    def test_mismatched_cloth_skin_catches_prism_frame_and_allows_woven_silk(self):
        bad = {
            "version": 3,
            "layers": [
                {
                    "name": "cloth_shroud",
                    "kind": "mesh",
                    "shape": "seq",
                    "material": "SmoothPlastic",
                    "texture": "dimension_rift_mirror",
                    "params": {"seq": "cloth_flag_drop"},
                }
            ],
        }
        good = {
            "version": 3,
            "layers": [
                {
                    "name": "cloth_shroud",
                    "kind": "mesh",
                    "shape": "seq",
                    "material": "SmoothPlastic",
                    "texture": "woven_silk_drape",
                    "params": {"seq": "cloth_body_drape"},
                }
            ],
        }
        self.assertTrue(director.lint_mismatched_cloth_skin(bad))
        self.assertEqual(director.lint_mismatched_cloth_skin(good), [])


class TestCraftGateDetectors(unittest.TestCase):
    def test_catches_hard_rectangular_card_box(self):
        bg = _blank_bg()
        frames = [(0.0, bg)]
        for i in range(1, 13):
            f = _blank_bg()
            # Draw a hard-edged bright square card moving slightly
            x0 = 110 + i * 2
            f[45:125, x0 : x0 + 80, :] = [190.0, 210.0, 240.0]
            frames.append((i / 24.0, f))
        res = craft_gate.evaluate({"version": 3, "duration": 1.0, "layers": []}, frame_arrays=frames)
        self.assertEqual(res["status"], "fail")
        chk = {c["name"]: c for c in res["checks"]}
        self.assertFalse(chk["hard_rect_edge"]["ok"], res)
        self.assertGreaterEqual(chk["hard_rect_edge"]["max_bbox_fill"], 0.86)
        self.assertGreaterEqual(chk["hard_rect_edge"]["max_straight_frac"], 0.55)

    def test_catches_opaque_smooth_turquoise_egg(self):
        bg = _blank_bg()
        yy, xx = np.mgrid[0:180, 0:320].astype(np.float64)
        frames = [(0.0, bg)]
        for i in range(1, 13):
            f = _blank_bg()
            cx = 155.0 + i * 2.0
            egg = ((xx - cx) / 36.0) ** 2 + ((yy - 92.0) / 50.0) ** 2 <= 1.0
            f[egg] = [55.0, 170.0, 185.0]  # flat smooth opaque turquoise egg
            frames.append((i / 24.0, f))
        res = craft_gate.evaluate({"version": 3, "duration": 1.0, "layers": []}, frame_arrays=frames)
        self.assertEqual(res["status"], "fail")
        chk = {c["name"]: c for c in res["checks"]}
        self.assertFalse(chk["opaque_smooth_blob"]["ok"], res)

    def test_catches_static_frozen_effect(self):
        bg = _blank_bg()
        still = _organic_wisp_frame(3)
        frames = [(0.0, bg)] + [(i / 24.0, still.copy()) for i in range(1, 17)]
        res = craft_gate.evaluate({"version": 3, "duration": 1.0, "layers": []}, frame_arrays=frames)
        self.assertEqual(res["status"], "fail")
        chk = {c["name"]: c for c in res["checks"]}
        self.assertFalse(chk["beat_evolution"]["ok"], res)

    def test_passes_feathered_organic_animated_silhouette_and_writes_report(self):
        bg = _blank_bg()
        frames = [(0.0, bg)] + [(i / 24.0, _organic_wisp_frame(i)) for i in range(1, 17)]
        tmp = tempfile.mkdtemp(prefix="craft_gate_pass_")
        try:
            rep_path = os.path.join(tmp, "sample_craft_report.json")
            res = craft_gate.evaluate(
                {"version": 3, "duration": 1.0, "vfx_category": "mesh_aura", "layers": []},
                frame_arrays=frames,
                report_out=rep_path,
            )
            self.assertEqual(res["status"], "pass", res)
            self.assertTrue(os.path.isfile(rep_path))
            saved = json.load(open(rep_path, encoding="utf-8"))
            self.assertEqual(saved["status"], "pass")
            self.assertEqual(len(saved["beats"]), 4)
            self.assertIn("motion_energy", saved["metrics"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_showcase_build_details_1to1_and_director_review_v3(self):
        tmp = tempfile.mkdtemp(prefix="craft_details_")
        try:
            frames_dir = os.path.join(tmp, "frames")
            os.makedirs(frames_dir, exist_ok=True)
            for i in range(1, 13):
                arr = _blank_bg() if i == 1 else _organic_wisp_frame(i)
                Image.fromarray(arr.astype(np.uint8)).save(os.path.join(frames_dir, f"hero_{i:03d}.jpg"))
            out_png = os.path.join(tmp, "sample_details_1to1.png")
            res = showcase.build_details_1to1(frames_dir, {"version": 3, "duration": 1.0}, out_png, view="hero", fps=24.0, cell=320)
            self.assertTrue(res["ok"], res)
            self.assertTrue(os.path.isfile(out_png))

            rep_path = os.path.join(tmp, "sample_craft_report.json")
            craft_gate.evaluate({"version": 3, "duration": 1.0, "layers": []}, frames_dir=frames_dir, report_out=rep_path)
            preset_path = os.path.join(tmp, "sample_v3.json")
            with open(preset_path, "w", encoding="utf-8") as fh:
                json.dump({"version": 3, "duration": 1.0, "vfx_category": "pure_slash", "layers": []}, fh)
            proc = subprocess.run(
                [sys.executable, DIRECTOR_PY, "review", "--v3", preset_path, "--craft-report", rep_path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            verdict = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(len(verdict["rubric"]), 5)
            self.assertEqual(verdict["failed_axes"], [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
