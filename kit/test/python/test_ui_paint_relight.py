"""Tests for Parallax UI v9 Pillar 3: kit/ui/paint.py, kit/ui/decompose.py, kit/ui/relight.py."""

from __future__ import annotations

import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
KIT_UI = os.path.normpath(os.path.join(HERE, "..", "..", "ui"))


def _load_mod(name: str, filename: str):
    path = os.path.join(KIT_UI, filename)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


paint = _load_mod("kit_ui_paint", "paint.py")
decompose = _load_mod("kit_ui_decompose", "decompose.py")
relight = _load_mod("kit_ui_relight", "relight.py")


def _run_cli(script: str, args: list[str], extra_env: dict[str, str] | None = None) -> tuple[int, dict]:
    env = os.environ.copy()
    env["KIT_FORCE_CPU"] = "1"
    env["KIT_PAINT_NO_SIGLIP"] = "1"
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [sys.executable, os.path.join(KIT_UI, script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    assert lines, f"no JSON output from {script}: stderr={proc.stderr!r}"
    return proc.returncode, json.loads(lines[-1])


def _make_beveled_badge(
    size: int = 160,
    base_rgb: tuple[int, int, int] = (175, 138, 78),
    baked_light_angle: float | None = None,
) -> Image.Image:
    """Create a clean circular beveled UI medallion RGBA image with optional baked directional shading."""
    H = W = size
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    cx, cy = (W - 1) * 0.5, (H - 1) * 0.5
    radius = size * 0.40
    dist = np.hypot(xx - cx, yy - cy)
    # Anti-aliased alpha circle
    alpha = np.clip((radius - dist) * 1.5 + 0.5, 0.0, 1.0)
    alpha_u8 = np.round(alpha * 255.0).astype(np.uint8)

    # Spherical dome / beveled height profile for synthetic shading
    r_norm = np.clip(dist / max(radius, 1.0), 0.0, 1.0)
    nx = (xx - cx) / max(radius, 1.0)
    ny = (yy - cy) / max(radius, 1.0)
    nz = np.sqrt(np.clip(1.0 - np.minimum(0.95, r_norm * r_norm), 0.05, 1.0))
    n_len = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-8
    nx, ny, nz = nx / n_len, ny / n_len, nz / n_len

    rgb = np.zeros((H, W, 3), dtype=np.float32)
    base = np.array(base_rgb, dtype=np.float32) / 255.0
    if baked_light_angle is None:
        shade = np.full((H, W), 0.85, dtype=np.float32)
    else:
        L = relight.light_vector(baked_light_angle, 40.0)
        ndotl = np.clip(nx * L[0] + ny * L[1] + nz * L[2], 0.0, 1.0)
        shade = 0.22 + 0.92 * ndotl
    rgb[:] = np.clip(base[None, None, :] * shade[..., None], 0.0, 1.0)
    rgb = np.where(alpha_u8[..., None] > 0, rgb, 0.0)

    out = np.zeros((H, W, 4), dtype=np.uint8)
    out[..., :3] = np.round(rgb * 255.0).astype(np.uint8)
    out[..., 3] = alpha_u8
    return Image.fromarray(out, "RGBA")


def _make_multipart_ui_piece(size: int = 256) -> tuple[Image.Image, dict[str, tuple[int, int, int, int]]]:
    """Create a synthetic 4-part UI gauge/medallion (frame, well, glass, emblem) on transparent ground."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # 1. Outer brass frame (24..232)
    d.rounded_rectangle([24, 24, 231, 231], radius=24, fill=(168, 126, 62, 255))
    # 2. Dark recessed interior well (52..204, y=56..198)
    d.rounded_rectangle([52, 56, 203, 197], radius=12, fill=(18, 22, 30, 255))
    # 3. Bright cool glass specular strip inside top of well (64..190, y=68..96)
    d.rounded_rectangle([64, 68, 190, 96], radius=6, fill=(228, 244, 255, 255))
    # 4. Vivid crimson emblem medallion in lower center (96..160, y=116..180)
    d.ellipse([96, 116, 160, 180], fill=(226, 36, 52, 255))

    gt_boxes = {
        "frame": (24, 24, 208, 208),
        "well": (52, 56, 152, 142),
        "glass": (64, 68, 127, 29),
        "emblem": (96, 116, 65, 65),
    }
    return im, gt_boxes


class TestPaint(unittest.TestCase):
    def test_cli_rejects_blind_prompt_only(self):
        code, res = _run_cli("paint.py", ["reliquary/rose_window", "--prompt", "stained glass rose window"])
        self.assertEqual(code, 1)
        self.assertEqual(res["schema"], 1)
        self.assertEqual(res["status"], "fail")
        self.assertIn("--layout", res["summary"])
        self.assertIn("--layout", res["next_action"])

    def test_cli_rejects_bad_target_and_missing_layout(self):
        code, res = _run_cli("paint.py", ["no_slash_piece", "--prompt", "ornament", "--layout", "missing.png"])
        self.assertEqual(code, 1)
        self.assertEqual(res["status"], "fail")
        self.assertIn("<identity>/<piece>", res["summary"])

        code2, res2 = _run_cli("paint.py", ["id1/crest", "--prompt", "ornament", "--layout", "does_not_exist_123.png"])
        self.assertEqual(code2, 1)
        self.assertEqual(res2["status"], "fail")
        self.assertIn("not found", res2["summary"])

    def test_cli_dry_run_validates_inputs_and_wiring_without_gpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            id_dir = os.path.join(tmp, "identities")
            refs_dir = os.path.join(tmp, "refs")
            art_dir = os.path.join(tmp, "art")
            os.makedirs(id_dir)
            os.makedirs(refs_dir)
            with open(os.path.join(id_dir, "gothic.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "name": "gothic",
                        "material": "leaded stained glass and weathered iron",
                        "lighting": {"angle": -45},
                        "tokens": {"bg": "#14111a", "accent": "#d9a441", "danger": "#b8293d", "paper": "#efe6d5"},
                    },
                    fh,
                )
            layout_p = os.path.join(tmp, "layout.png")
            _make_beveled_badge(128).save(layout_p)
            ref_p = os.path.join(refs_dir, "ref1.png")
            Image.new("RGB", (64, 64), (217, 164, 65)).save(ref_p)

            code, res = _run_cli(
                "paint.py",
                [
                    "gothic/rose",
                    "--prompt",
                    "ornate cathedral rose frame",
                    "--layout",
                    layout_p,
                    "--style-refs",
                    refs_dir,
                    "--identities",
                    id_dir,
                    "--art",
                    art_dir,
                    "--engine",
                    "sdxl",
                    "--candidates",
                    "3",
                    "--size",
                    "512",
                    "--dry-run",
                ],
            )
            self.assertEqual(code, 0)
            self.assertEqual(res["status"], "pass")
            self.assertTrue(res["dry_run"])
            self.assertEqual(res["target"], "gothic/rose")
            self.assertEqual(len(res["layout_sha256"]), 64)
            self.assertIn("#d9a441", res["palette_tokens"])
            self.assertEqual(len(res["style_refs"]), 1)
            self.assertIn("#d9a441", res["effective_prompt"])
            self.assertEqual(res["seeds"], [1, 2, 3])

    def test_missing_cached_model_emits_clean_parallax_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_models = os.path.join(tmp, "empty_models")
            os.makedirs(empty_models)
            layout_p = os.path.join(tmp, "layout.png")
            _make_beveled_badge(96).save(layout_p)

            code, res = _run_cli(
                "paint.py",
                [
                    "demo/crest",
                    "--prompt",
                    "brass crest",
                    "--layout",
                    layout_p,
                    "--engine",
                    "flux",
                    "--models-dir",
                    empty_models,
                    "--art",
                    os.path.join(tmp, "art"),
                ],
            )
            self.assertEqual(code, 1)
            self.assertEqual(res["schema"], 1)
            self.assertEqual(res["status"], "fail")
            self.assertIn("flux2-klein-4b", res["missing_models"])
            self.assertIn("lune run kit vision setup flux2-klein-4b", res["next_action"])

    def test_lab_palette_distance_and_scoring_selects_best_candidate_and_writes_sidecar(self):
        palette = ["#c89b3c", "#1b202c", "#e8dcc4"]
        exact_img = Image.new("RGB", (96, 96), (200, 155, 60))
        off_img = Image.new("RGB", (96, 96), (30, 220, 235))

        d_exact = paint.palette_delta_e(exact_img, palette)
        d_off = paint.palette_delta_e(off_img, palette)
        self.assertLess(d_exact["mean_delta_e"], 0.5)
        self.assertGreater(d_exact["palette_score"], 0.98)
        self.assertGreater(d_off["mean_delta_e"], 45.0)
        self.assertLess(d_off["palette_score"], 0.45)

        with tempfile.TemporaryDirectory() as tmp:
            id_dir = os.path.join(tmp, "identities")
            art_dir = os.path.join(tmp, "art")
            os.makedirs(id_dir)
            with open(os.path.join(id_dir, "brass.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "brass", "tokens": {"gold": "#c89b3c", "bg": "#1b202c", "paper": "#e8dcc4"}}, fh)

            # Layout silhouette: circle centered in 128x128
            layout_img = _make_beveled_badge(128, base_rgb=(200, 155, 60))
            layout_p = os.path.join(tmp, "layout.png")
            layout_img.save(layout_p)

            ref_p = os.path.join(tmp, "style_ref.png")
            _make_beveled_badge(128, base_rgb=(200, 155, 60), baked_light_angle=-45).save(ref_p)

            # Candidate 0: off-palette neon cyan flat square
            c0 = Image.new("RGBA", (128, 128), (15, 240, 250, 255))
            # Candidate 1: exact palette + matching circular silhouette + matching style
            c1 = _make_beveled_badge(128, base_rgb=(200, 155, 60), baked_light_angle=-45)
            # Candidate 2: mismatched magenta block
            c2 = Image.new("RGBA", (128, 128), (230, 25, 210, 255))

            res = paint.paint_piece(
                target="brass/emblem",
                prompt="weathered brass emblem",
                layout_path=layout_p,
                engine="qwen",
                style_refs=[ref_p],
                identities_dir=id_dir,
                candidates=3,
                seed=10,
                art_root=art_dir,
                generator_fn=lambda _p, _g, _s: [c0, c1, c2],
                use_siglip=False,
            )
            self.assertEqual(res["status"], "pass")
            self.assertEqual(res["selected_index"], 1)
            self.assertTrue(os.path.isfile(res["out"]))
            self.assertTrue(os.path.isfile(res["contact_sheet"]))
            self.assertTrue(os.path.isfile(res["sidecar"]))

            with open(res["sidecar"], encoding="utf-8") as fh:
                side = json.load(fh)
            self.assertEqual(side["kind"], "paint")
            self.assertEqual(side["selected_index"], 1)
            self.assertEqual(side["selected_seed"], 11)
            self.assertEqual(len(side["layout_sha256"]), 64)
            self.assertEqual(len(side["candidates"]), 3)
            self.assertEqual(len(side["style_refs"]), 1)
            self.assertGreater(side["candidates"][1]["score"], side["candidates"][0]["score"])
            self.assertGreater(side["candidates"][1]["score"], side["candidates"][2]["score"])

            with Image.open(res["contact_sheet"]) as sheet:
                self.assertGreater(sheet.width, 320)
                self.assertGreater(sheet.height, 320)


class TestDecompose(unittest.TestCase):
    def test_heuristic_multipart_split_alpha_integrity_and_anchors_accuracy(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_img, gt = _make_multipart_ui_piece(256)
            src_p = os.path.join(tmp, "painted_gauge.png")
            src_img.save(src_p)
            art_dir = os.path.join(tmp, "art")

            code, res = _run_cli(
                "decompose.py",
                [
                    "reliquary/gauge",
                    "--from",
                    src_p,
                    "--parts",
                    "frame,glass,well,emblem",
                    "--backend",
                    "heuristic",
                    "--art",
                    art_dir,
                ],
            )
            self.assertEqual(code, 0)
            self.assertEqual(res["status"], "pass")
            self.assertEqual(res["backend"], "heuristic")
            self.assertEqual(res["found_count"], 4)
            self.assertTrue(os.path.isfile(res["anchors"]))
            self.assertTrue(os.path.isfile(res["sidecar"]))

            with open(res["anchors"], encoding="utf-8") as fh:
                anchors = json.load(fh)
            self.assertEqual(anchors["size"], [256, 256])

            src_arr = np.asarray(src_img)
            for part in ("frame", "glass", "well", "emblem"):
                info = anchors["parts"][part]
                self.assertTrue(info["found"], f"part {part} not found")
                p_path = os.path.join(art_dir, "reliquary", info["file"])
                self.assertTrue(os.path.isfile(p_path))

                # Verify normalized rect and centers strictly match pixel rect
                pr = info["pixel_rect"]
                nr = info["norm_rect"]
                self.assertAlmostEqual(nr["x"], pr["x"] / 256.0, places=4)
                self.assertAlmostEqual(nr["y"], pr["y"] / 256.0, places=4)
                self.assertAlmostEqual(nr["w"], pr["w"] / 256.0, places=4)
                self.assertAlmostEqual(nr["h"], pr["h"] / 256.0, places=4)
                self.assertAlmostEqual(info["pixel_center"][0], pr["x"] + pr["w"] * 0.5, places=1)
                self.assertAlmostEqual(info["pixel_center"][1], pr["y"] + pr["h"] * 0.5, places=1)
                self.assertAlmostEqual(info["norm_center"][0], info["pixel_center"][0] / 256.0, places=4)
                self.assertAlmostEqual(info["norm_center"][1], info["pixel_center"][1] / 256.0, places=4)

                # Verify tight bounding accuracy against ground-truth synthetic geometry
                gx, gy, gw, gh = gt[part]
                self.assertAlmostEqual(pr["x"], gx, delta=6, msg=f"{part} x mismatch")
                self.assertAlmostEqual(pr["y"], gy, delta=6, msg=f"{part} y mismatch")
                self.assertAlmostEqual(pr["w"], gw, delta=10, msg=f"{part} w mismatch")
                self.assertAlmostEqual(pr["h"], gh, delta=10, msg=f"{part} h mismatch")

                # Verify alpha integrity: zero leakage where source was transparent
                layer = np.asarray(Image.open(p_path).convert("RGBA"))
                self.assertEqual(layer.shape[:2], (pr["h"], pr["w"]))
                src_crop_alpha = src_arr[pr["y"] : pr["y"] + pr["h"], pr["x"] : pr["x"] + pr["w"], 3]
                self.assertTrue(np.all(layer[src_crop_alpha == 0, 3] == 0), f"alpha leaked in {part}")
                self.assertGreater(int((layer[..., 3] > 200).sum()), 100)

            with open(res["sidecar"], encoding="utf-8") as fh:
                side = json.load(fh)
            self.assertEqual(side["kind"], "decompose")
            self.assertEqual(side["found_count"], 4)
            self.assertEqual(len(side["from_sha256"]), 64)

    def test_boxes_and_inpaint_wells(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_img, _gt = _make_multipart_ui_piece(256)
            src_p = os.path.join(tmp, "gauge.png")
            src_img.save(src_p)
            boxes_p = os.path.join(tmp, "boxes.json")
            # Mix pixel box and normalized 0..1 box
            with open(boxes_p, "w", encoding="utf-8") as fh:
                json.dump({"well": [52, 56, 204, 198], "emblem": [0.375, 0.453125, 0.625, 0.703125]}, fh)

            art_dir = os.path.join(tmp, "art")
            code, res = _run_cli(
                "decompose.py",
                [
                    "brass/gauge",
                    "--from",
                    src_p,
                    "--parts",
                    "well,emblem",
                    "--boxes",
                    boxes_p,
                    "--inpaint-wells",
                    "--backend",
                    "heuristic",
                    "--art",
                    art_dir,
                ],
            )
            self.assertEqual(code, 0)
            self.assertEqual(res["status"], "pass")
            self.assertIsNotNone(res["inpainted_base"])
            self.assertTrue(os.path.isfile(res["inpainted_base"]))

            # Inpainted image must preserve exact source alpha
            inp = np.asarray(Image.open(res["inpainted_base"]).convert("RGBA"))
            src = np.asarray(src_img)
            self.assertTrue(np.array_equal(inp[..., 3], src[..., 3]))

    def test_sam3_missing_model_clean_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_p = os.path.join(tmp, "p.png")
            _make_beveled_badge(96).save(src_p)
            empty = os.path.join(tmp, "empty_models")
            os.makedirs(empty)
            code, res = _run_cli(
                "decompose.py",
                [
                    "demo/item",
                    "--from",
                    src_p,
                    "--parts",
                    "frame",
                    "--backend",
                    "sam3",
                    "--models-dir",
                    empty,
                    "--art",
                    os.path.join(tmp, "art"),
                ],
            )
            self.assertEqual(code, 1)
            self.assertEqual(res["status"], "fail")
            self.assertIn("setup sam3", res["next_action"])


class TestRelight(unittest.TestCase):
    def test_analytic_directional_shading_shift_and_alpha_preservation(self):
        badge = _make_beveled_badge(160, base_rgb=(175, 138, 78), baked_light_angle=None)
        arr = np.asarray(badge, dtype=np.uint8)
        H, W = arr.shape[:2]
        fg = arr[..., 3] > 200

        # Relight from top-left (-45 deg)
        out_tl, m_tl = relight.relight_rgba(arr, light_angle=-45.0, elevation=45.0, grain=0.0, strength=0.85)
        # Relight from bottom-right (+135 deg)
        out_br, m_br = relight.relight_rgba(arr, light_angle=135.0, elevation=45.0, grain=0.0, strength=0.85)

        # Exact alpha preservation
        self.assertTrue(np.array_equal(out_tl[..., 3], arr[..., 3]))
        self.assertTrue(np.array_equal(out_br[..., 3], arr[..., 3]))
        # Transparent exterior pixels stay strictly zero
        self.assertTrue(np.all(out_tl[arr[..., 3] == 0, :3] == 0))

        def quad_lum(img_u8: np.ndarray, top: bool, left: bool) -> float:
            y_sl = slice(0, H // 2) if top else slice(H // 2, H)
            x_sl = slice(0, W // 2) if left else slice(W // 2, W)
            sub = img_u8[y_sl, x_sl, :3].astype(np.float32) / 255.0
            m = fg[y_sl, x_sl]
            lum = 0.2126 * sub[..., 0] + 0.7152 * sub[..., 1] + 0.0722 * sub[..., 2]
            return float(np.mean(lum[m]))

        # Top-left light (-45): top-left brighter than bottom-right
        self.assertGreater(quad_lum(out_tl, top=True, left=True), quad_lum(out_tl, top=False, left=False) + 0.05)
        self.assertLess(abs(relight.angular_diff_deg(m_tl["after_angle_deg"], -45.0)), 20.0)

        # Bottom-right light (+135): bottom-right brighter than top-left
        self.assertGreater(quad_lum(out_br, top=False, left=False), quad_lum(out_br, top=True, left=True) + 0.05)
        self.assertLess(abs(relight.angular_diff_deg(m_br["after_angle_deg"], 135.0)), 20.0)

    def test_single_piece_cli_converges_opposite_lit_badge(self):
        with tempfile.TemporaryDirectory() as tmp:
            art_dir = os.path.join(tmp, "art")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(os.path.join(art_dir, "brass"))
            # Originally lit from bottom-right (+135 deg) — opposite of target (-45 deg)
            src_p = os.path.join(art_dir, "brass", "emblem.png")
            _make_beveled_badge(160, base_rgb=(180, 140, 82), baked_light_angle=135.0).save(src_p)

            code, res = _run_cli(
                "relight.py",
                [
                    "--piece",
                    "brass/emblem",
                    "--art",
                    art_dir,
                    "--out",
                    out_dir,
                    "--light-angle",
                    "-45",
                    "--elevation",
                    "45",
                    "--rim-color",
                    "#8ad8ff",
                    "--grain",
                    "0.03",
                    "--backend",
                    "analytic",
                ],
            )
            self.assertEqual(code, 0)
            self.assertEqual(res["status"], "pass")
            self.assertEqual(res["backend"], "analytic")
            self.assertGreater(res["angle_error_before_deg"], 120.0)
            self.assertLess(res["angle_error_after_deg"], 35.0)
            self.assertLess(res["angle_error_after_deg"], res["angle_error_before_deg"])
            self.assertTrue(os.path.isfile(res["out"]))
            self.assertTrue(os.path.isfile(res["sidecar"]))

    def test_screen_wide_harmonization_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            specs_dir = os.path.join(tmp, "specs")
            id_dir = os.path.join(tmp, "identities")
            art_dir = os.path.join(tmp, "art")
            out_dir = os.path.join(tmp, "relit")
            os.makedirs(specs_dir)
            os.makedirs(id_dir)
            os.makedirs(os.path.join(art_dir, "nautical"))

            with open(os.path.join(id_dir, "nautical.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "name": "nautical",
                        "lighting": {"angle": -45, "elevation": 45, "rim_color": "#90e0ef", "grain": 0.03},
                        "tokens": {"bg": "#0b192c", "accent": "#f4a261"},
                    },
                    fh,
                )

            # Create 3 pieces on one screen with wildly conflicting original lighting
            _make_beveled_badge(144, (190, 145, 80), baked_light_angle=135.0).save(
                os.path.join(art_dir, "nautical", "dial.png")
            )
            _make_beveled_badge(144, (140, 165, 185), baked_light_angle=-135.0).save(
                os.path.join(art_dir, "nautical", "badge.png")
            )
            _make_beveled_badge(144, (165, 120, 95), baked_light_angle=90.0).save(
                os.path.join(art_dir, "nautical", "crest.png")
            )

            spec = {
                "identity": "nautical",
                "root": {
                    "name": "Hud",
                    "type": "frame",
                    "children": [
                        {"name": "Dial", "type": "image", "image": "art:nautical/dial"},
                        {"name": "Badge", "type": "image", "image": "art:nautical/badge"},
                        {"name": "Crest", "type": "image", "image": "art:nautical/crest"},
                    ],
                },
            }
            with open(os.path.join(specs_dir, "BathysphereHud.json"), "w", encoding="utf-8") as fh:
                json.dump(spec, fh)

            code, res = _run_cli(
                "relight.py",
                [
                    "BathysphereHud",
                    "--specs",
                    specs_dir,
                    "--identities",
                    id_dir,
                    "--art",
                    art_dir,
                    "--out",
                    out_dir,
                    "--backend",
                    "analytic",
                ],
            )
            self.assertEqual(code, 0)
            self.assertEqual(res["status"], "pass")
            self.assertTrue(os.path.isfile(res["report"]))

            with open(res["report"], encoding="utf-8") as fh:
                rep = json.load(fh)
            self.assertEqual(rep["kind"], "relight_screen")
            self.assertEqual(rep["target_light_angle_deg"], -45.0)
            self.assertEqual(len(rep["pieces"]), 3)
            coh = rep["coherence"]
            self.assertTrue(coh["improved"])
            self.assertLess(coh["after_mean_error_deg"], coh["before_mean_error_deg"])
            self.assertLess(coh["after_mean_error_deg"], 35.0)
            self.assertLess(coh["after_angle_std_deg"], coh["before_angle_std_deg"])

            for p in rep["pieces"]:
                self.assertTrue(os.path.isfile(p["out"]))
                self.assertTrue(os.path.isfile(p["sidecar"]))

    def test_marigold_missing_models_clean_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            art_dir = os.path.join(tmp, "art")
            os.makedirs(os.path.join(art_dir, "demo"))
            _make_beveled_badge(96).save(os.path.join(art_dir, "demo", "orb.png"))
            empty = os.path.join(tmp, "empty_models")
            os.makedirs(empty)
            code, res = _run_cli(
                "relight.py",
                [
                    "--piece",
                    "demo/orb",
                    "--art",
                    art_dir,
                    "--backend",
                    "marigold",
                    "--models-dir",
                    empty,
                ],
            )
            self.assertEqual(code, 1)
            self.assertEqual(res["status"], "fail")
            self.assertIn("marigold-iid-appearance", res["missing_models"])
            self.assertIn("moge-2-vitl-normal", res["missing_models"])
            self.assertIn("lune run kit vision setup", res["next_action"])


if __name__ == "__main__":
    unittest.main()
