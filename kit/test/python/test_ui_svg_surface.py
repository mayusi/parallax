"""Tests for Parallax UI v9 Pillar 1:
  - kit/ui/svg_render.py (real Chromium/Edge headless render, pure-Python fallback,
    tapered Bezier paths, SVG filters, blend modes, .anchors.json, .svg.json, 6 architectural families)
  - kit/ui/surface.py (all material classes, micro-texture / non-flat verification,
    deterministic seeding, key-light directional response, CLI & sidecar)
  - kit/ui/plates.py (safe_inset accuracy for every 9-slice plate, 6 architectural families,
    surface material integration, per-plate overrides, full backwards compatibility)
"""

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


def _load_mod(alias, filename):
    spec = importlib.util.spec_from_file_location(alias, os.path.join(UI_DIR, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


svg_render = _load_mod("kit_ui_svg_render", "svg_render.py")
surface = _load_mod("kit_ui_surface", "surface.py")
plates = _load_mod("kit_ui_plates", "plates.py")


SAMPLE_FILTER_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 120" width="200" height="120">
  <defs>
    <linearGradient id="goldGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#f2d98b"/>
      <stop offset="50%" stop-color="#b58d3d"/>
      <stop offset="100%" stop-color="#4e3b17"/>
    </linearGradient>
    <filter id="wobble" x="-10%" y="-10%" width="120%" height="120%">
      <feTurbulence type="fractalNoise" baseFrequency="0.05" numOctaves="2" seed="7" result="n"/>
      <feDisplacementMap in="SourceGraphic" in2="n" scale="3.0" xChannelSelector="R" yChannelSelector="G"/>
    </filter>
    <filter id="glow" x="-20%" y="-20%" width="140%" height="140%">
      <feGaussianBlur stdDeviation="2.0" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>
  <rect x="14" y="14" width="172" height="92" rx="10" fill="#141312" fill-opacity="0.92" stroke="url(#goldGrad)" stroke-width="4" filter="url(#wobble)"/>
  <g data-anchor="well_main">
    <rect x="28" y="28" width="144" height="64" rx="4" fill="#1e242b" fill-opacity="0.85"/>
  </g>
  <g data-anchor="crest_badge">
    <circle cx="100" cy="60" r="18" fill="url(#goldGrad)" style="mix-blend-mode:screen" filter="url(#glow)"/>
  </g>
  <path d="M 24 60 C 60 18, 140 102, 176 60" fill="none" stroke="#f2d98b" stroke-width="2.5"/>
</svg>"""


def _make_flat_plate(w=160, h=120, margin=14, fill=(138, 114, 72, 245)):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([margin, margin, w - margin - 1, h - margin - 1], radius=10, fill=fill)
    return im


class TestSvgRender(unittest.TestCase):
    def test_tapered_bezier_path_is_closed_and_nonempty(self):
        pts = svg_render.sample_cubic_chain((10, 50), (40, 10), (120, 90), (160, 50), steps=16)
        d = svg_render.tapered_bezier_svg_path(pts, [0.5, 4.0, 1.5, 0.4])
        self.assertTrue(d.startswith("M "))
        self.assertTrue(d.endswith("Z"))
        subpaths = svg_render._parse_svg_path_subpaths(d)
        self.assertEqual(len(subpaths), 1)
        self.assertTrue(subpaths[0][1])
        self.assertGreater(len(subpaths[0][0]), 20)

    def test_python_fallback_renders_transparent_rgba_and_anchors_deterministically(self):
        im1, info1 = svg_render.render_svg(SAMPLE_FILTER_SVG, size=(200, 120), scale=2.0, backend="python")
        im2, info2 = svg_render.render_svg(SAMPLE_FILTER_SVG, size=(200, 120), scale=2.0, backend="python")
        self.assertEqual(info1["backend"], "python")
        self.assertEqual(im1.mode, "RGBA")
        self.assertEqual(im1.size, (400, 240))
        self.assertEqual(im1.getpixel((0, 0))[3], 0)
        self.assertGreater(im1.getpixel((200, 120))[3], 200)
        self.assertEqual(im1.tobytes(), im2.tobytes())
        self.assertIn("well_main", info1["anchors"])
        self.assertIn("crest_badge", info1["anchors"])
        w_box = info1["anchors"]["well_main"]
        self.assertEqual((w_box["x"], w_box["y"], w_box["w"], w_box["h"]), (56, 56, 288, 128))
        self.assertEqual(info1["anchors"], info2["anchors"])

    def test_real_chromium_headless_render_and_cli_sidecars(self):
        exe = svg_render.find_chromium()
        if not exe:
            self.skipTest("No Chromium/Edge/Chrome binary installed in this environment")
        with tempfile.TemporaryDirectory() as tmp:
            svg_path = os.path.join(tmp, "ornate.svg")
            with open(svg_path, "w", encoding="utf-8") as fh:
                fh.write(SAMPLE_FILTER_SVG)
            art_dir = os.path.join(tmp, "art")
            cmd = [
                sys.executable,
                os.path.join(UI_DIR, "svg_render.py"),
                "demo/ornate_panel",
                "--svg",
                svg_path,
                "--scale",
                "2",
                "--backend",
                "chromium",
                "--art",
                art_dir,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(payload["schema"], 1)
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["backend"], "chromium")
            self.assertIn("summary", payload)
            self.assertIn("next_action", payload)

            out_png = os.path.join(art_dir, "demo", "ornate_panel.png")
            out_sidecar = os.path.join(art_dir, "demo", "ornate_panel.svg.json")
            out_anchors = os.path.join(art_dir, "demo", "ornate_panel.anchors.json")
            self.assertTrue(os.path.isfile(out_png))
            self.assertTrue(os.path.isfile(out_sidecar))
            self.assertTrue(os.path.isfile(out_anchors))

            with Image.open(out_png) as im:
                im = im.convert("RGBA")
                self.assertEqual(im.size, (400, 240))
                # Corner is truly transparent (not opaque white!)
                self.assertEqual(im.getpixel((0, 0))[3], 0)
                self.assertEqual(im.getpixel((399, 239))[3], 0)
                arr = np.asarray(im)
                self.assertGreater(int(np.sum(arr[..., 3] > 200)), 50000)

            with open(out_sidecar, encoding="utf-8") as fh:
                sc = json.load(fh)
            self.assertEqual(sc["route"], "svg")
            self.assertEqual(sc["backend"], "chromium")
            self.assertEqual(sc["size"], [400, 240])
            self.assertEqual(sc["anchors_file"], "ornate_panel.anchors.json")

            with open(out_anchors, encoding="utf-8") as fh:
                an = json.load(fh)
            self.assertEqual(an["schema"], 1)
            self.assertEqual(an["size"], [400, 240])
            self.assertIn("well_main", an["anchors"])
            self.assertIn("crest_badge", an["anchors"])

    def test_craft_json_cli_with_tapered_layers_and_anchors(self):
        with tempfile.TemporaryDirectory() as tmp:
            craft = {
                "size": [180, 100],
                "filters": [{"id": "f1", "kind": "wobble", "freq": 0.06, "scale": 2.0, "seed": 9}],
                "layers": [
                    {"kind": "rect", "x": 10, "y": 10, "w": 160, "h": 80, "rx": 8, "fill": "#141210", "stroke": "#c8a962", "stroke_width": 3, "anchor": "frame_body"},
                    {"kind": "tapered_stroke", "points": [[20, 50], [60, 20], [120, 80], [160, 50]], "widths": [0.5, 4.5, 4.5, 0.5], "fill": "#e8cf86", "filter": "f1"},
                ],
                "anchors": {"custom_slot": {"x": 30, "y": 25, "w": 120, "h": 50}},
            }
            craft_path = os.path.join(tmp, "badge.craft.json")
            with open(craft_path, "w", encoding="utf-8") as fh:
                json.dump(craft, fh)
            art_dir = os.path.join(tmp, "art")
            rc = svg_render.main(["demo/badge", "--craft", craft_path, "--scale", "2", "--backend", "python", "--art", art_dir])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(os.path.join(art_dir, "demo", "badge.png")))
            with open(os.path.join(art_dir, "demo", "badge.anchors.json"), encoding="utf-8") as fh:
                an = json.load(fh)
            self.assertIn("frame_body", an["anchors"])
            self.assertIn("custom_slot", an["anchors"])
            self.assertEqual(an["anchors"]["custom_slot"], {"x": 60, "y": 50, "w": 240, "h": 100})

    def test_all_six_architectural_families_render_distinctly_in_batch(self):
        palette = {"line": "#c9a453", "line2": "#483618", "fill": "#131518", "glow": "#f0d488", "accent": "#b83b3b"}
        jobs = [
            (svg_render.build_architectural_svg(fam, "frame", (160, 160), palette, light_angle=-45, seed=7), (160, 160))
            for fam in svg_render.ARCHITECTURAL_FAMILIES
        ]
        # Uses Chromium if available (single batched screenshot!), else Python fallback
        results = svg_render.render_svg_batch(jobs, scale=1.0, backend="auto")
        self.assertEqual(len(results), 6)
        arrays = []
        for fam, (im, info) in zip(svg_render.ARCHITECTURAL_FAMILIES, results):
            self.assertEqual(im.size, (160, 160), fam)
            self.assertEqual(im.mode, "RGBA", fam)
            arr = np.asarray(im, dtype=np.float32)
            # Transparent corner outside plate + painted interior
            self.assertEqual(int(arr[0, 0, 3]), 0, fam)
            self.assertGreater(int(np.sum(arr[..., 3] > 180)), 8000, fam)
            arrays.append((fam, arr))
        # Every pair of architectural families must be visually distinct
        for i in range(len(arrays)):
            for j in range(i + 1, len(arrays)):
                diff = float(np.mean(np.abs(arrays[i][1] - arrays[j][1])))
                self.assertGreater(diff, 2.0, f"{arrays[i][0]} vs {arrays[j][0]} too similar (diff={diff:.2f})")

    def test_cli_reports_clean_json_failure_on_bad_target(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(UI_DIR, "svg_render.py"), "badtarget", "--svg", "nope.svg"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["schema"], 1)
        self.assertEqual(payload["status"], "fail")


class TestSurfaceSynthesizer(unittest.TestCase):
    def test_all_materials_add_real_micro_texture_and_preserve_transparency(self):
        base = _make_flat_plate()
        base_arr = np.asarray(base)
        interior_mask = base_arr[..., 3] > 240
        bg_mask = base_arr[..., 3] == 0
        # Sanity check: input plate interior is completely flat spatially (per-channel spatial std == 0)
        self.assertEqual(float(np.mean(np.std(base_arr[interior_mask, :3], axis=0))), 0.0)

        for mat in surface.MATERIALS:
            out = surface.apply_surface(base, mat, light_angle=-45.0, strength=0.65, seed=7)
            self.assertEqual(out.mode, "RGBA", mat)
            self.assertEqual(out.size, base.size, mat)
            arr = np.asarray(out, dtype=np.float32)
            # Background transparency strictly preserved
            self.assertEqual(int(np.max(arr[bg_mask, 3])), 0, f"{mat}: leaked alpha into transparent bg")
            # Interior is no longer flat: real spatial variance & histogram richness
            interior_rgb = arr[interior_mask, :3]
            std = float(np.mean(np.std(interior_rgb, axis=0)))
            self.assertGreater(std, 2.5, f"{mat}: surface looks flat (spatial std={std:.2f})")
            uniq_luma = len(np.unique(np.round(interior_rgb.mean(axis=-1)).astype(np.uint8)))
            self.assertGreater(uniq_luma, 12, f"{mat}: histogram too quantized ({uniq_luma} bins)")

    def test_deterministic_seeding_and_seed_variation(self):
        base = _make_flat_plate(128, 96)
        a1 = surface.apply_surface(base, "washi", light_angle=-45.0, strength=0.6, seed=42)
        a2 = surface.apply_surface(base, "washi", light_angle=-45.0, strength=0.6, seed=42)
        b1 = surface.apply_surface(base, "washi", light_angle=-45.0, strength=0.6, seed=99)
        self.assertEqual(a1.tobytes(), a2.tobytes())
        self.assertNotEqual(a1.tobytes(), b1.tobytes())

    def test_strength_zero_is_noop(self):
        base = _make_flat_plate(96, 96)
        out = surface.apply_surface(base, "brass", strength=0.0, seed=7)
        self.assertEqual(out.tobytes(), base.tobytes())

    def test_light_angle_flips_bevel_catch_light_direction(self):
        base = _make_flat_plate(140, 140, margin=16, fill=(130, 110, 70, 255))
        lit_a = np.asarray(surface.apply_surface(base, "brass", light_angle=-45.0, strength=0.8, seed=7), dtype=np.float32)
        lit_b = np.asarray(surface.apply_surface(base, "brass", light_angle=135.0, strength=0.8, seed=7), dtype=np.float32)
        # Compare top-right vs bottom-left border strip luminance shift when key light rotates 180 deg
        tr_diff = float(np.mean(lit_a[17:24, 100:122, :3]) - np.mean(lit_b[17:24, 100:122, :3]))
        bl_diff = float(np.mean(lit_a[116:123, 18:40, :3]) - np.mean(lit_b[116:123, 18:40, :3]))
        self.assertGreater(abs(tr_diff - bl_diff), 6.0, f"light_angle shift too weak: tr={tr_diff:.2f}, bl={bl_diff:.2f}")

    def test_washi_deckle_modulates_edge_alpha_without_eating_interior(self):
        base = _make_flat_plate(128, 128, margin=12, fill=(230, 222, 204, 255))
        deckled = np.asarray(surface.apply_surface(base, "washi", strength=0.8, seed=7, deckle=True))
        # Center stays fully opaque
        self.assertEqual(int(deckled[64, 64, 3]), 255)
        # Outer rim pixels gain organic variation (<255)
        rim_alphas = deckled[12:15, 30:98, 3]
        self.assertLess(int(np.min(rim_alphas)), 245)

    def test_surface_cli_writes_png_and_provenance_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_png = os.path.join(tmp, "raw.png")
            _make_flat_plate(128, 96).save(src_png)
            art_dir = os.path.join(tmp, "art")
            cmd = [
                sys.executable,
                os.path.join(UI_DIR, "surface.py"),
                "nautical/plate_a",
                "--from",
                src_png,
                "--material",
                "brass",
                "--light-angle",
                "-45",
                "--strength",
                "0.6",
                "--seed",
                "7",
                "--art",
                art_dir,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(payload["schema"], 1)
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["material"], "brass")
            self.assertTrue(os.path.isfile(os.path.join(art_dir, "nautical", "plate_a.png")))
            sc_path = os.path.join(art_dir, "nautical", "plate_a.surface.json")
            self.assertTrue(os.path.isfile(sc_path))
            with open(sc_path, encoding="utf-8") as fh:
                sc = json.load(fh)
            self.assertEqual(sc["material"], "brass")
            self.assertEqual(sc["light_angle"], -45.0)
            self.assertEqual(sc["seed"], 7)


class TestUpgradedPlates(unittest.TestCase):
    def test_classic_identity_exports_accurate_safe_inset_for_all_nine_slice_plates(self):
        ident = {
            "name": "classic",
            "shape": {"line": "#9a8350", "line2": "#3e3219", "fill": "#0a0908", "fill_alpha": 0.9, "width": 2, "corner": "flourish"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            meta = plates.draw_identity(ident, tmp)
            with open(os.path.join(tmp, "art.json"), encoding="utf-8") as fh:
                art_json = json.load(fh)

            for name, (_, size, slice_) in plates.PLATES.items():
                if slice_ is None:
                    self.assertNotIn("safe_inset", art_json[name], name)
                    continue
                self.assertIn("safe_inset", art_json[name], f"{name} missing safe_inset in art.json")
                inset = art_json[name]["safe_inset"]
                self.assertEqual(len(inset), 4, name)
                l, t, r, b = inset
                w, h = size
                self.assertTrue(0 < l < w // 2 and 0 < r < w // 2, f"{name}: bad horiz inset {inset}")
                self.assertTrue(0 < t < h // 2 and 0 < b < h // 2, f"{name}: bad vert inset {inset}")

            # Verify safe_inset on frame_line strictly clears the opaque border (no clipping!)
            fl_im = np.asarray(Image.open(os.path.join(tmp, "frame_line.png")).convert("RGBA"))
            l, t, r, b = meta["frame_line"]["safe_inset"]
            w, h = fl_im.shape[1], fl_im.shape[0]
            # Inside safe box, border alpha is clear (0)
            self.assertLess(int(np.max(fl_im[t:h - b, l:w - r, 3])), 24)
            # Just outside safe box (where margin=14 border lives), opaque border pixels exist
            self.assertGreater(int(np.max(fl_im[h // 2, :l, 3])), 200)
            # Keycap bottom lip (+4px) is reflected in bottom > top safe_inset
            kl, kt, kr, kb = meta["keycap"]["safe_inset"]
            self.assertGreater(kb, kt)

    def test_architectural_family_riveted_brass_uses_svg_and_surface_and_honors_overrides(self):
        ident = {
            "name": "bathy",
            "lighting": {"angle": -45},
            "shape": {
                "family": "riveted_brass",
                "line": "#c9a252",
                "line2": "#463518",
                "fill": "#121518",
                "fill_alpha": 0.92,
                "surface_strength": 0.65,
            },
            "plates": {
                "slot": {"line": "#00d8ff"},
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            meta = plates.draw_identity(ident, tmp)
            # Every plate exists at exact manifest size
            for name, (_, size, slice_) in plates.PLATES.items():
                p = os.path.join(tmp, f"{name}.png")
                self.assertTrue(os.path.isfile(p), name)
                with Image.open(p) as im:
                    self.assertEqual(im.mode, "RGBA", name)
                    self.assertEqual(im.size, tuple(size), name)
                if slice_ is not None:
                    self.assertIn("safe_inset", meta[name], name)
                    l, t, r, b = meta[name]["safe_inset"]
                    self.assertTrue(14 <= l <= 45 and 14 <= r <= 45 if name == "frame" else l > 0, f"{name}: {meta[name]['safe_inset']}")

            # Verify non-flat tactile surface texture inside the frame's well (anti-PIL flatness check)
            frame_arr = np.asarray(Image.open(os.path.join(tmp, "frame.png")).convert("RGBA"), dtype=np.float32)
            center_patch = frame_arr[64:128, 64:128, :3].reshape(-1, 3)
            self.assertGreater(float(np.mean(np.std(center_patch, axis=0))), 2.0, "riveted_brass frame interior should have tactile micro-texture")

            # Verify per-plate override reached slot and did not leak into frame
            slot_arr = np.asarray(Image.open(os.path.join(tmp, "slot.png")).convert("RGBA"))
            has_cyan_slot = bool(np.any((slot_arr[..., 2] > 180) & (slot_arr[..., 1] > 150) & (slot_arr[..., 0] < 95) & (slot_arr[..., 3] > 180)))
            has_cyan_frame = bool(np.any((frame_arr[..., 2] > 180) & (frame_arr[..., 1] > 150) & (frame_arr[..., 0] < 95) & (frame_arr[..., 3] > 180)))
            self.assertTrue(has_cyan_slot, "slot override did not tint riveted_brass slot")
            self.assertFalse(has_cyan_frame, "slot override leaked into frame")

    def test_all_six_families_and_material_only_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Verify all 6 architectural families generate valid frames + safe_insets (fast python backend)
            for fam in plates.ARCHITECTURAL_FAMILIES:
                out_dir = os.path.join(tmp, fam)
                ident = {
                    "name": fam,
                    "shape": {
                        "family": fam,
                        "line": "#c8aa64",
                        "line2": "#44361a",
                        "fill": "#14161a",
                        "fill_alpha": 0.9,
                        "light_angle": -45,
                        "svg_backend": "python",
                    },
                }
                meta = plates.draw_identity(ident, out_dir)
                self.assertIn("safe_inset", meta["frame"], fam)
                l, t, r, b = meta["frame"]["safe_inset"]
                self.assertTrue(8 <= l <= 55 and 8 <= t <= 55 and 8 <= r <= 55 and 8 <= b <= 55, f"{fam}: {meta['frame']['safe_inset']}")

            # Verify material-only mode (no family) adds paper texture to classic frame
            plain_dir = os.path.join(tmp, "plain")
            paper_dir = os.path.join(tmp, "paper")
            base_shape = {"line": "#443322", "line2": "#221810", "fill": "#efe6d2", "fill_alpha": 0.96, "corner": "none"}
            plates.draw_identity({"name": "plain", "shape": dict(base_shape)}, plain_dir)
            plates.draw_identity({"name": "paper", "shape": dict(base_shape, material="paper", surface_strength=0.7)}, paper_dir)
            plain_core = np.asarray(Image.open(os.path.join(plain_dir, "frame.png")).convert("RGBA"), dtype=np.float32)[64:128, 64:128, :3].reshape(-1, 3)
            paper_core = np.asarray(Image.open(os.path.join(paper_dir, "frame.png")).convert("RGBA"), dtype=np.float32)[64:128, 64:128, :3].reshape(-1, 3)
            self.assertLess(float(np.mean(np.std(plain_core, axis=0))), 0.5)
            self.assertGreater(float(np.mean(np.std(paper_core, axis=0))), 2.5)

    def test_unknown_family_raises_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                plates.draw_identity({"name": "bad", "shape": {"family": "nonexistent_style"}}, tmp)


if __name__ == "__main__":
    unittest.main()
