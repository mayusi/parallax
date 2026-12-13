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


def _make_cloth_grid(
    mode: str,
    n_frames: int = 12,
    cols: int = 8,
    rows: int = 8,
    puncture: bool = False,
) -> dict:
    """Create deterministic unit-normalized synthetic cloth seq frames for testing."""
    frames = []
    xs = np.linspace(-0.45, 0.45, cols + 1)
    vs = np.linspace(0.0, 1.0, rows + 1)
    for fi in range(n_frames):
        pts = []
        phase = fi * 0.35
        for v in vs:
            for x in xs:
                if mode == "flat_vertical":
                    y = 0.08 + 0.56 * v
                    z = 0.002 * np.sin(x * 3.0 + phase)  # nearly planar stiff card
                elif mode == "curved_vertical":
                    y = 0.08 + 0.56 * v
                    # Deep 3D C-billow + wave fold across X and V (guaranteed planarity > 0.08 on every frame)
                    z = 0.28 * np.cos(x * np.pi / 0.45) + 0.14 * np.sin(v * np.pi * 2.0 + phase)
                elif mode == "floor_collapse":
                    y = 0.01 + 0.025 * v  # height = 0.025 * 9 = 0.225 studs (< 0.8)
                    z = (v - 0.5) * 0.9
                elif mode == "drape":
                    # Centered at (0, 0) scaled by 9.0 -> torso y in [1.2, 4.8] => unit y in [0.13, 0.53]
                    theta = (x / 0.45) * np.pi
                    r_unit = 0.02 if (puncture and 0.2 <= v <= 0.6 and abs(x) < 0.15) else (0.14 + 0.03 * np.sin(3.0 * theta + phase))
                    y = 0.12 + 0.48 * v
                    px = r_unit * np.cos(theta)
                    pz = r_unit * np.sin(theta)
                    pts.extend([float(px), float(y), float(pz)])
                    continue
                else:
                    raise ValueError(mode)
                pts.extend([float(x), float(y), float(z)])
        frames.append(pts)
    return {
        "recipe": "cloth",
        "args": {"size": [9.0, 9.0], "fps": 24, "collide": "body" if mode == "drape" else "none"},
        "cols": cols,
        "rows": rows,
        "frames": frames,
    }


class TestCraftGateV2GeometryAndPalette(unittest.TestCase):
    def test_seq_flatness_catches_rigid_card_and_allows_curved_and_floor_collapse(self):
        seqs = {
            "cloth_peel_flat": _make_cloth_grid("flat_vertical"),
            "cloth_peel_curved": _make_cloth_grid("curved_vertical"),
            "cloth_floor_rest": _make_cloth_grid("floor_collapse"),
        }
        loader = lambda name: seqs.get(name)

        def _preset(seq_name: str) -> dict:
            return {
                "version": 3,
                "duration": 2.0,
                "layers": [
                    {
                        "name": "silk_layer",
                        "kind": "mesh",
                        "shape": "seq",
                        "scale": 9.0,
                        "params": {"seq": seq_name, "fps": 24},
                    }
                ],
            }

        ok_bad, probs_bad, info_bad = craft_gate.check_seq_flatness(_preset("cloth_peel_flat"), seq_loader=loader)
        self.assertFalse(ok_bad, info_bad)
        self.assertTrue(probs_bad)
        self.assertGreaterEqual(info_bad["max_flat_vertical_frac"], 0.25)

        ok_good, probs_good, info_good = craft_gate.check_seq_flatness(_preset("cloth_peel_curved"), seq_loader=loader)
        self.assertTrue(ok_good, (probs_good, info_good))
        self.assertEqual(probs_good, [])

        ok_floor, probs_floor, info_floor = craft_gate.check_seq_flatness(_preset("cloth_floor_rest"), seq_loader=loader)
        self.assertTrue(ok_floor, (probs_floor, info_floor))
        self.assertEqual(info_floor["details"][0]["vertical_frames"], 0)
        self.assertGreater(info_floor["details"][0]["floor_collapse_frames"], 0)

    def test_mesh_actor_puncture_catches_torso_hit_and_allows_clear_drape(self):
        seqs = {
            "cloth_body_drape_bad": _make_cloth_grid("drape", puncture=True),
            "cloth_body_drape_clean": _make_cloth_grid("drape", puncture=False),
        }
        loader = lambda name: seqs.get(name)

        def _preset(seq_name: str) -> dict:
            return {
                "version": 3,
                "duration": 2.0,
                "booth": {"stage": "duel"},
                "layers": [
                    {
                        "name": "body_silk",
                        "kind": "mesh",
                        "shape": "seq",
                        "point": [0.0, 0.2, 0.0],
                        "scale": 9.0,
                        "params": {"seq": seq_name, "fps": 24},
                    }
                ],
            }

        ok_bad, probs_bad, info_bad = craft_gate.check_mesh_actor_puncture(_preset("cloth_body_drape_bad"), seq_loader=loader)
        self.assertFalse(ok_bad, info_bad)
        self.assertGreater(info_bad["total_penetrations"], 0)
        self.assertTrue(probs_bad)

        ok_clean, probs_clean, info_clean = craft_gate.check_mesh_actor_puncture(_preset("cloth_body_drape_clean"), seq_loader=loader)
        self.assertTrue(ok_clean, (probs_clean, info_clean))
        self.assertEqual(info_clean["total_penetrations"], 0)

    def test_palette_clash_catches_orange_light_on_purple_stealth_and_allows_harmonious_or_prism(self):
        base_palette = {
            "deep_indigo": [58, 22, 128],
            "phantom_violet": [126, 38, 206],
            "amber_orange": [245, 140, 20],
        }
        bad = {
            "version": 3,
            "vfx_category": "dissolve_stealth",
            "art_style": "anime_sakuga",
            "palette": base_palette,
            "layers": [
                {"name": "cloak_mesh", "kind": "mesh", "shape": "cards", "color": "phantom_violet"},
                {"name": "shadow_decal", "kind": "decal", "color": "deep_indigo"},
                {"name": "clashing_light", "kind": "light", "color": "amber_orange", "brightness": 5.5},
            ],
        }
        ok_bad, probs_bad, warns_bad, info_bad = craft_gate.check_palette_clash(bad)
        self.assertFalse(ok_bad, info_bad)
        self.assertTrue(probs_bad)
        self.assertEqual(warns_bad, [])

        avant_warn = dict(bad, art_style="avant_garde")
        ok_av, probs_av, warns_av, _ = craft_gate.check_palette_clash(avant_warn)
        self.assertTrue(ok_av)
        self.assertEqual(probs_av, [])
        self.assertTrue(warns_av)

        clean = {
            "version": 3,
            "vfx_category": "dissolve_stealth",
            "art_style": "anime_sakuga",
            "palette": base_palette,
            "layers": [
                {"name": "cloak_mesh", "kind": "mesh", "shape": "cards", "color": "phantom_violet"},
                {"name": "shadow_decal", "kind": "decal", "color": "deep_indigo"},
                {"name": "violet_light", "kind": "light", "color": "phantom_violet", "brightness": 4.2},
            ],
        }
        ok_clean, probs_clean, warns_clean, _ = craft_gate.check_palette_clash(clean)
        self.assertTrue(ok_clean)
        self.assertEqual(probs_clean, [])
        self.assertEqual(warns_clean, [])

        prism = dict(bad, vfx_category="prism_refraction")
        ok_prism, probs_prism, warns_prism, info_prism = craft_gate.check_palette_clash(prism)
        self.assertTrue(ok_prism)
        self.assertTrue(info_prism["skipped"])
        self.assertEqual(probs_prism, [])
        self.assertEqual(warns_prism, [])

    def test_dissolve_alignment_catches_floating_silhouette_and_allows_actor_envelope(self):
        tex_specs = {
            "dissolve_sil": {"recipe": "dissolve", "from": "plain", "dissolve": {"pattern": "dither", "mask": "silhouette"}},
        }
        tloader = lambda key: tex_specs.get(key)

        bad_floating = {
            "version": 3,
            "booth": {"stage": "combat"},
            "points": {"too_high": [0.0, 4.7, 0.0]},
            "layers": [
                {
                    "name": "floating_sticker",
                    "kind": "mesh",
                    "shape": "cards",
                    "point": "too_high",
                    "texture": "dissolve_sil",
                    "params": {"width": 5.0, "height": 8.0},
                    "scale": 1.0,
                }
            ],
        }
        ok_bad, probs_bad, info_bad = craft_gate.check_dissolve_alignment(bad_floating, tex_loader=tloader)
        self.assertFalse(ok_bad, info_bad)
        self.assertTrue(probs_bad)

        good_aligned = {
            "version": 3,
            "booth": {"stage": "combat"},
            "points": {"fighter_mid": [0.0, 2.75, 0.0]},
            "layers": [
                {
                    "name": "aligned_silhouette",
                    "kind": "mesh",
                    "shape": "cards",
                    "point": "fighter_mid",
                    "texture": "dissolve_sil",
                    "params": {"width": 4.6, "height": 5.4},
                    "scale": [[0, [0.9, 0.9, 0.9]], [1, [1.05, 1.05, 1.05]]],
                }
            ],
        }
        ok_good, probs_good, info_good = craft_gate.check_dissolve_alignment(good_aligned, tex_loader=tloader)
        self.assertTrue(ok_good, (probs_good, info_good))
        self.assertEqual(probs_good, [])

    def test_craft_report_includes_all_v2_checks_and_review_v4_cli(self):
        bg = _blank_bg()
        frames = [(0.0, bg)] + [(i / 24.0, _organic_wisp_frame(i)) for i in range(1, 13)]
        tmp = tempfile.mkdtemp(prefix="craft_v2_report_")
        try:
            rep_path = os.path.join(tmp, "v2_craft_report.json")
            good_preset = {
                "version": 3,
                "tier": "simple",
                "duration": 1.6,
                "vfx_category": "dissolve_stealth",
                "art_style": "anime_sakuga",
                "scale_tier": "small",
                "booth": {"stage": "combat", "actorAnim": "stealth_cloak"},
                "palette": {
                    "void_dark": [24, 14, 42],
                    "deep_indigo": [58, 22, 128],
                    "phantom_violet": [132, 48, 212],
                },
                "beats": {"anticipate": 0.1, "vanish": 0.6, "fade": 1.2},
                "layers": [
                    {
                        "name": "cloak_aura",
                        "kind": "mesh",
                        "shape": "cards",
                        "material": "SmoothPlastic",
                        "texture": "woven_silk_drape",
                        "surface": 1,
                        "color": "phantom_violet",
                        "scale": [[0, [0.8, 0.9, 0.8]], [1, [1.1, 1.05, 1.1]]],
                        "transparency": [[0, 0.2], [1, 1.0]],
                    },
                    {
                        "name": "cloak_light",
                        "kind": "light",
                        "point": [0, 3.0, 0],
                        "color": "phantom_violet",
                        "brightness": [[0, 0.0], [0.5, 3.2], [1, 0.0]],
                    },
                ],
            }
            res = craft_gate.evaluate(good_preset, frame_arrays=frames, report_out=rep_path)
            self.assertEqual(res["status"], "pass", res)
            check_names = {c["name"] for c in res["checks"]}
            for expected in (
                "hard_rect_edge",
                "opaque_smooth_blob",
                "beat_evolution",
                "floating_island_check",
                "seq_flatness_check",
                "mesh_actor_puncture_check",
                "palette_clash_check",
                "dissolve_alignment_check",
            ):
                self.assertIn(expected, check_names)

            good_path = os.path.join(tmp, "clean_stealth.json")
            with open(good_path, "w", encoding="utf-8") as fh:
                json.dump(good_preset, fh)
            proc_ok = subprocess.run(
                [sys.executable, DIRECTOR_PY, "review", "--v4", good_path, "--craft-report", rep_path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr or proc_ok.stdout)
            verdict_ok = json.loads(proc_ok.stdout.strip().splitlines()[-1])
            self.assertEqual(verdict_ok["status"], "pass")
            self.assertEqual(verdict_ok["director_version"], 4)
            self.assertEqual(len(verdict_ok["rubric"]), 6)
            self.assertEqual(verdict_ok["failed_axes"], [])

            bad_preset = json.loads(json.dumps(good_preset))
            del bad_preset["booth"]["actorAnim"]
            bad_preset["palette"]["amber_clash"] = [245, 145, 20]
            bad_preset["layers"][1]["color"] = "amber_clash"
            bad_preset["layers"][1]["brightness"] = 5.8
            bad_path = os.path.join(tmp, "bad_stealth.json")
            with open(bad_path, "w", encoding="utf-8") as fh:
                json.dump(bad_preset, fh)
            proc_bad = subprocess.run(
                [sys.executable, DIRECTOR_PY, "review", "--v4", bad_path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertNotEqual(proc_bad.returncode, 0)
            verdict_bad = json.loads(proc_bad.stdout.strip().splitlines()[-1])
            self.assertEqual(verdict_bad["status"], "fail")
            self.assertIn("color_light_harmony", verdict_bad["failed_axes"])
            self.assertIn("actor_fx_integration", verdict_bad["failed_axes"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_artistic_intent_awareness_for_digital_glitch_and_negative_space_void(self):
        # 1. Hard rectangular RGB slice fails normally, but is cleanly exempted for rgb_chromatic / digital_glitch
        bg = _blank_bg()
        rect_frames = [(0.0, bg)]
        for i in range(1, 13):
            f = _blank_bg()
            x0 = 100 + i * 3
            f[50:120, x0 : x0 + 90, :] = [0.0, 240.0, 255.0]
            rect_frames.append((i / 24.0, f))

        normal_ok, normal_probs, _ = craft_gate.check_hard_rect_edge(rect_frames, {"version": 3, "layers": []})
        self.assertFalse(normal_ok)
        self.assertTrue(normal_probs)

        glitch_preset = {
            "version": 3,
            "meta": {"uniqueness_brief": {"value_strategy": "rgb_chromatic", "rhythm_mode": "digital_glitch"}},
            "layers": [],
        }
        glitch_ok, glitch_probs, glitch_info = craft_gate.check_hard_rect_edge(rect_frames, glitch_preset)
        self.assertTrue(glitch_ok, glitch_info)
        self.assertEqual(glitch_probs, [])
        self.assertTrue(glitch_info.get("skipped"))

        # 2. Pitch-black void singularity orb (against bright/daylight backdrop) exempted under negative_space_void,
        # while bright turquoise smooth egg is STILL caught!
        day_bg = _blank_bg(val=(175, 165, 150))
        yy, xx = np.mgrid[0:180, 0:320].astype(np.float64)
        void_frames = [(0.0, day_bg)]
        egg_frames = [(0.0, _blank_bg())]
        for i in range(1, 13):
            cx = 160.0 + i * 1.5
            orb = ((xx - cx) / 36.0) ** 2 + ((yy - 90.0) / 36.0) ** 2 <= 1.0
            vf = day_bg.copy()
            vf[orb] = [4.0, 3.0, 8.0]  # pitch-black void singularity core
            void_frames.append((i / 24.0, vf))

            ef = _blank_bg()
            ef[orb] = [55.0, 175.0, 190.0]  # opaque turquoise plastic egg
            egg_frames.append((i / 24.0, ef))

        void_preset = {
            "version": 3,
            "meta": {"uniqueness_brief": {"value_strategy": "negative_space_void"}},
            "layers": [],
        }
        ok_void, probs_void, info_void = craft_gate.check_opaque_smooth_blob(void_frames, void_preset)
        self.assertTrue(ok_void, (probs_void, info_void))
        self.assertGreater(info_void.get("void_singularity_exempted", 0), 0)

        ok_egg, probs_egg, _ = craft_gate.check_opaque_smooth_blob(egg_frames, void_preset)
        self.assertFalse(ok_egg)
        self.assertTrue(probs_egg)

    def test_craft_gate_v3_animation_dynamics_warns_on_linear_statue_and_passes_living_motion(self):
        # 1. Flat uniform linear ramp (identical pixel delta every frame -> velocity_contrast_ratio == 1.0 < 1.8)
        #    with zero eased curves, zero seq deformation, zero animated rotate -> emits advisory warning, keeps ok=True!
        flat_frames = [
            (i / 24.0, np.full((180, 320, 3), float(10 + i * 4), dtype=np.float64))
            for i in range(12)
        ]
        statue_preset = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {
                    "name": "rigid_shell",
                    "kind": "mesh",
                    "shape": "ring",
                    "scale": [[0, 1.0], [1, 1.5]],
                    "rotate": [0, 0, 0],
                }
            ],
        }
        ok_flat, warn_flat, info_flat = craft_gate.check_animation_dynamics(flat_frames, statue_preset)
        self.assertTrue(ok_flat)
        self.assertTrue(warn_flat, info_flat)
        self.assertLess(info_flat["velocity_contrast_ratio"], 1.8)
        self.assertFalse(info_flat["has_eased_curve"])
        self.assertFalse(info_flat["has_seq_deform"])
        self.assertFalse(info_flat["has_animated_rotate"])

        # 2. Living preset with 3-element eased keyframes + seq + animated rotate passes cleanly with 0 warnings
        living_preset = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {
                    "name": "living_mesh",
                    "kind": "mesh",
                    "shape": "seq",
                    "scale": [[0, 0.2, "expoOut"], [0.4, 1.2, "backOut"], [1, 0.0, "cubicIn"]],
                    "rotate": [[0, [0, 0, 0], "cubicOut"], [1, [0, 90, 0]]],
                }
            ],
        }
        ok_liv, warn_liv, info_liv = craft_gate.check_animation_dynamics(flat_frames, living_preset)
        self.assertTrue(ok_liv)
        self.assertEqual(warn_liv, [])
        self.assertTrue(info_liv["has_eased_curve"])
        self.assertTrue(info_liv["has_seq_deform"])
        self.assertTrue(info_liv["has_animated_rotate"])

        # 3. Snapped burst dynamics (sharp onset jump + slow drift) achieves high velocity_contrast_ratio >= 1.8
        snapped_vals = [10, 10, 85, 92, 95, 97, 98, 99, 100, 101, 102, 103]
        snapped_frames = [
            (i / 24.0, np.full((180, 320, 3), float(v), dtype=np.float64))
            for i, v in enumerate(snapped_vals)
        ]
        ok_snap, warn_snap, info_snap = craft_gate.check_animation_dynamics(snapped_frames, statue_preset)
        self.assertTrue(ok_snap)
        self.assertEqual(warn_snap, [])
        self.assertGreaterEqual(info_snap["velocity_contrast_ratio"], 1.8)
        self.assertGreater(info_snap["onset_snap_energy"], 0.2)

        # 4. Full evaluate() exposes animation_dynamics check and metrics cleanly
        bg = _blank_bg()
        organic_frames = [(0.0, bg)] + [(i / 24.0, _organic_wisp_frame(i)) for i in range(1, 13)]
        ev = craft_gate.evaluate(living_preset, frame_arrays=organic_frames, view="hero", fps=33.333)
        chk_names = {c["name"] for c in ev["checks"]}
        self.assertIn("animation_dynamics", chk_names)
        self.assertIn("velocity_contrast_ratio", ev["metrics"])
        self.assertIn("peak_motion_delta", ev["metrics"])
        self.assertIn("onset_snap_energy", ev["metrics"])
        for k in ("has_parent_hierarchy", "has_spline_or_chain", "has_erode_edge", "has_swarm_shell"):
            self.assertIn(k, ev["metrics"])

    def test_craft_gate_v4_complex_hierarchy_signals(self):
        v4_preset = {
            "version": 3,
            "tier": "complex",
            "duration": 3.5,
            "layers": [
                {
                    "name": "leviathan_head",
                    "kind": "mesh",
                    "shell": "leviathan_dragon_head",
                    "spline": {"points": [[0, 2, 0], [4, 5, 2], [-3, 7, -2], [0, 4, 0]], "keys": 24},
                    "chain": {"count": 6, "lag": 0.08},
                    "erodeEdge": {"width": 0.08, "progress": [[0, 0.0], [0.8, 0.0], [1, 1.0]]},
                },
                {
                    "name": "whisker_trail",
                    "kind": "trail",
                    "target": "#leviathan_head",
                    "span": [[0, 0.2, 0], [0, -0.2, 0]],
                },
                {
                    "name": "shard_swarm",
                    "kind": "swarm",
                    "shell": "glacial_crystal_cluster",
                    "count": 24,
                },
            ],
        }
        bg = _blank_bg()
        frames = [(0.0, bg)] + [(i / 33.0, _organic_wisp_frame(i)) for i in range(1, 13)]
        ok_dyn, warn_dyn, info_dyn = craft_gate.check_animation_dynamics(frames, v4_preset)
        self.assertTrue(ok_dyn)
        self.assertEqual(warn_dyn, [])
        self.assertTrue(info_dyn["has_parent_hierarchy"])
        self.assertTrue(info_dyn["has_spline_or_chain"])
        self.assertTrue(info_dyn["has_erode_edge"])
        self.assertTrue(info_dyn["has_swarm_shell"])

        ev = craft_gate.evaluate(v4_preset, frame_arrays=frames, view="hero", fps=33.0)
        self.assertTrue(ev["metrics"]["has_parent_hierarchy"])
        self.assertTrue(ev["metrics"]["has_spline_or_chain"])
        self.assertTrue(ev["metrics"]["has_erode_edge"])
        self.assertTrue(ev["metrics"]["has_swarm_shell"])


if __name__ == "__main__":
    unittest.main()
