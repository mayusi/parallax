"""Parallax UI v11 Pillar 4 tests — Anti-Box-Slop Composition Gate, North Star Visual Target
Fidelity, Bare-Archetype Hero Ban, SVG-Emblem Demotion & Stage 3/4 Plan Integration.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import math
import os
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.abspath(os.path.join(HERE, "..", "..", "ui"))
if UI not in sys.path:
    sys.path.insert(0, UI)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"kit_ui_v11_{name}", os.path.join(UI, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


coherence = _load("coherence")
routes = _load("routes")
plan = _load("plan")
refsdb = _load("refsdb")


def _shaded_orb(size=180, light_dir=(-0.707, -0.707), base_rgb=(195, 160, 95), noise_amp=14.0, seed=1):
    """Render a smoothly shaded + micro-textured orb lit from `light_dir` (passes anti-PIL)."""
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


def _make_north_star_scene(size=(640, 360), variant="forge_left"):
    """Synthesize a directional dark-forge concept scene or an unrelated bright-teal right-heavy scene."""
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    if variant == "forge_left":
        # Deep obsidian forge with a warm glowing amber/gold monumental hero focal mass on center-left
        img = np.zeros((h, w, 3), dtype=np.float32)
        img[:, :, 0] = 16.0
        img[:, :, 1] = 14.0
        img[:, :, 2] = 20.0
        dx = (xx - w * 0.34) / (w * 0.22)
        dy = (yy - h * 0.50) / (h * 0.36)
        glow = np.exp(-(dx * dx + dy * dy))
        img[:, :, 0] += glow * 225.0
        img[:, :, 1] += glow * 145.0
        img[:, :, 2] += glow * 45.0
        return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")
    if variant == "forge_left_match":
        # Slightly varied compiled preview matching the same palette & center-left hero glow
        img = np.zeros((h, w, 3), dtype=np.float32)
        img[:, :, 0] = 20.0
        img[:, :, 1] = 17.0
        img[:, :, 2] = 24.0
        dx = (xx - w * 0.36) / (w * 0.24)
        dy = (yy - h * 0.52) / (h * 0.34)
        glow = np.exp(-(dx * dx + dy * dy))
        img[:, :, 0] += glow * 212.0
        img[:, :, 1] += glow * 138.0
        img[:, :, 2] += glow * 52.0
        return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")
    # Unrelated bright icy-cyan scene with focal mass pushed to the far bottom-right
    img = np.zeros((h, w, 3), dtype=np.float32)
    img[:, :, 0] = 185.0
    img[:, :, 1] = 225.0
    img[:, :, 2] = 242.0
    dx = (xx - w * 0.85) / (w * 0.16)
    dy = (yy - h * 0.80) / (h * 0.20)
    spot = np.exp(-(dx * dx + dy * dy))
    img[:, :, 0] -= spot * 150.0
    img[:, :, 1] -= spot * 40.0
    img[:, :, 2] += spot * 10.0
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


def _arsenal_hub_dashboard_spec():
    """5-box equal-grid debug dashboard with bare wireframe archetypes (like v10 ArsenalHub)."""
    return {
        "name": "ArsenalHub",
        "kind": "menu",
        "quality": "hero",
        "identity": "forge",
        "focus": "Root.OuterWindow.Box1",
        "root": {
            "type": "panel",
            "name": "Root",
            "size": ["100%", "100%"],
            "color": "#0b0d12",
            "children": [
                {
                    "type": "panel",
                    "name": "OuterWindow",
                    "size": [1860, 1020],
                    "pos": [30, 30],
                    "color": "#111520",
                    "stroke": "#445066",
                    "strokeWidth": 2,
                    "children": [
                        {
                            "type": "panel",
                            "name": "Box1",
                            "size": [580, 470],
                            "pos": [20, 20],
                            "color": "#161b26",
                            "stroke": "#3b475c",
                            "strokeWidth": 2,
                            "children": [
                                {"type": "radial", "name": "WeaponWheel", "pos": [120, 60], "size": [340, 340], "radius": 110}
                            ],
                        },
                        {
                            "type": "panel",
                            "name": "Box2",
                            "size": [580, 470],
                            "pos": [630, 20],
                            "color": "#161b26",
                            "stroke": "#3b475c",
                            "strokeWidth": 2,
                            "children": [
                                {"type": "skilltree", "name": "TalentTree", "pos": [30, 60], "size": [520, 340]}
                            ],
                        },
                        {
                            "type": "panel",
                            "name": "Box3",
                            "size": [580, 470],
                            "pos": [1240, 20],
                            "color": "#161b26",
                            "stroke": "#3b475c",
                            "strokeWidth": 2,
                            "children": [
                                {"type": "inspect3d", "name": "SwordInspect", "pos": [140, 40], "size": [300, 380], "model": "greatsword"}
                            ],
                        },
                        {
                            "type": "panel",
                            "name": "Box4",
                            "size": [580, 470],
                            "pos": [20, 520],
                            "color": "#161b26",
                            "stroke": "#3b475c",
                            "strokeWidth": 2,
                            "children": [
                                {"type": "card", "name": "RelicCard", "pos": [170, 60], "size": [240, 340], "rarity": "legendary"}
                            ],
                        },
                        {
                            "type": "panel",
                            "name": "Box5",
                            "size": [580, 470],
                            "pos": [630, 520],
                            "color": "#161b26",
                            "stroke": "#3b475c",
                            "strokeWidth": 2,
                            "children": [
                                {"type": "drum", "name": "PowerDrum", "pos": [40, 60], "digits": 4, "value": 1420},
                                {"type": "slider", "name": "TemperSlider", "pos": [40, 180], "size": [320, 44]},
                            ],
                        },
                    ],
                }
            ],
        },
    }


def _arsenal_sanctum_hero_spec():
    """Borderless hero-stage spec with monumental focal dominance, >= 22% breathing space, and authored art slots."""
    return {
        "name": "ArsenalSanctum",
        "kind": "menu",
        "quality": "hero",
        "identity": "forge",
        "focus": "Root.HeroStage.SwordStage",
        "root": {
            "type": "panel",
            "name": "Root",
            "size": ["100%", "100%"],
            "color": "#0b0d12",
            "children": [
                {
                    "type": "image",
                    "name": "ForgeBackdrop",
                    "size": ["100%", "100%"],
                    "pos": [0, 0],
                    "image": "art:forge/forge_bg",
                },
                {
                    "type": "panel",
                    "name": "HeroStage",
                    "size": [780, 720],
                    "pos": [120, 170],
                    "transparency": 1.0,
                    "children": [
                        {
                            "type": "inspect3d",
                            "name": "SwordStage",
                            "pos": [0, 0],
                            "size": [760, 700],
                            "model": "greatsword",
                            "chrome": "none",
                            "pedestalArt": "art:forge/stage_pedestal",
                        }
                    ],
                },
                {
                    "type": "radial",
                    "name": "OrbitalRing",
                    "pos": [960, 260],
                    "size": [340, 340],
                    "radius": 130,
                    "chrome": "minimal",
                    "ringArt": "art:forge/radial_ring",
                    "wedgeArt": "art:forge/radial_wedge",
                    "hubArt": "art:forge/radial_hub",
                },
                {
                    "type": "panel",
                    "name": "TelemetryRail",
                    "size": [320, 360],
                    "pos": [1460, 260],
                    "transparency": 1.0,
                    "children": [
                        {
                            "type": "label",
                            "name": "Title",
                            "text": "IRON ORDER",
                            "pos": [0, 0],
                            "size": [300, 48],
                            "textSize": 32,
                        },
                        {
                            "type": "drum",
                            "name": "PowerCounter",
                            "pos": [0, 72],
                            "size": [220, 64],
                            "digits": 4,
                            "value": 2450,
                            "housingArt": "art:forge/drum_housing",
                        },
                        {
                            "type": "slider",
                            "name": "HeatSlider",
                            "pos": [0, 168],
                            "size": [260, 44],
                            "trackArt": "art:forge/slider_track",
                            "knobArt": "art:forge/slider_knob",
                        },
                    ],
                },
            ],
        },
    }


class TestV11CompositionCraftGates(unittest.TestCase):
    def test_five_box_dashboard_fails_box_slop_and_bare_archetype(self):
        spec = _arsenal_hub_dashboard_spec()
        res = coherence.check_composition_craft(spec, use_ml=False)
        self.assertFalse(res["passed"], res)
        # 1. Box-slop: 1 outer + 5 sub-panels = 6 bordered boxes
        self.assertFalse(res["box_slop"]["passed"], res["box_slop"])
        self.assertGreaterEqual(res["box_slop"]["bordered_count"], 5)
        # 2. Focal dominance: 5 equal 580x470 boxes -> ratio == 1.0 < 1.35
        self.assertFalse(res["focal_dominance"]["passed"], res["focal_dominance"])
        self.assertLess(res["focal_dominance"]["ratio"], 1.35)
        # 3. Breathing space: outer 1860x1020 bordered window covers ~91% -> < 0.22
        self.assertFalse(res["breathing_space"]["passed"], res["breathing_space"])
        self.assertLess(res["breathing_space"]["breathing_space"], 0.22)
        # 4. Bare-archetype hero ban: all 6 bare archetypes flagged with exact fix commands
        self.assertFalse(res["bare_archetype"]["passed"], res["bare_archetype"])
        viols = res["bare_archetype"]["violations"]
        found_types = {v["type"] for v in viols}
        self.assertEqual(found_types, {"radial", "skilltree", "inspect3d", "card", "drum", "slider"})
        for v in viols:
            self.assertEqual(v["fix"], f"lune run kit ui archetype-art forge --archetype {v['type']}")

    def test_bordered_nesting_depth_over_two_fails_box_slop(self):
        spec = {
            "name": "DeepBoxes",
            "kind": "menu",
            "quality": "hero",
            "identity": "forge",
            "root": {
                "type": "panel",
                "name": "Root",
                "size": ["100%", "100%"],
                "children": [
                    {
                        "type": "panel",
                        "name": "Level1",
                        "size": [800, 600],
                        "pos": [100, 100],
                        "stroke": "#ffffff",
                        "children": [
                            {
                                "type": "panel",
                                "name": "Level2",
                                "size": [600, 420],
                                "pos": [40, 40],
                                "stroke": "#ffffff",
                                "children": [
                                    {
                                        "type": "panel",
                                        "name": "Level3",
                                        "size": [400, 260],
                                        "pos": [40, 40],
                                        "stroke": "#ffffff",
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
        }
        res = coherence.check_composition_craft(spec, use_ml=False)
        self.assertFalse(res["box_slop"]["passed"])
        self.assertEqual(res["box_slop"]["max_nesting_depth"], 3)

    def test_inventory_and_shop_grid_exempt_from_box_slop(self):
        spec = _arsenal_hub_dashboard_spec()
        spec["screen_type"] = "inventory"
        # Supply art slots so bare_archetype passes, verifying inventory exemption on box_slop
        for box in spec["root"]["children"][0]["children"]:
            for child in box["children"]:
                child["art"] = "art:forge/slot_art"
        res = coherence.check_composition_craft(spec, use_ml=False)
        self.assertTrue(res["box_slop"]["passed"])
        self.assertTrue(res["box_slop"]["exempt_inventory"])
        self.assertTrue(res["passed"])

    def test_borderless_hero_stage_with_authored_archetypes_passes(self):
        spec = _arsenal_sanctum_hero_spec()
        res = coherence.check_composition_craft(spec, use_ml=False)
        self.assertTrue(res["passed"], res)
        self.assertTrue(res["box_slop"]["passed"])
        self.assertEqual(res["box_slop"]["bordered_count"], 0)
        self.assertTrue(res["focal_dominance"]["passed"])
        self.assertGreaterEqual(res["focal_dominance"]["ratio"], 1.35)
        self.assertTrue(res["breathing_space"]["passed"])
        self.assertGreaterEqual(res["breathing_space"]["breathing_space"], 0.22)
        self.assertTrue(res["bare_archetype"]["passed"])
        self.assertEqual(res["bare_archetype"]["archetypes_checked"], 4)
        self.assertEqual(len(res["bare_archetype"]["violations"]), 0)

    def test_coherence_cli_fails_dashboard_and_passes_hero_stage(self):
        with tempfile.TemporaryDirectory() as d:
            specs = os.path.join(d, "specs")
            art = os.path.join(specs, "art", "forge")
            ui = os.path.join(d, "build")
            os.makedirs(os.path.join(specs, "identities"))
            os.makedirs(art)
            os.makedirs(ui)

            # Create North Star visual target and matching desktop preview
            target_path = os.path.join(d, "forge_north_star.concept.png")
            _make_north_star_scene(variant="forge_left").save(target_path)
            _make_north_star_scene(variant="forge_left_match").save(os.path.join(ui, "ArsenalSanctum.desktop.png"))
            _make_north_star_scene(variant="cyan_right").save(os.path.join(ui, "ArsenalHub.desktop.png"))

            # Textured top-left lit art pieces so anti-PIL & lighting pass cleanly
            for idx, piece in enumerate(("forge_bg", "stage_pedestal", "radial_ring", "radial_wedge", "radial_hub",
                                         "drum_housing", "slider_track", "slider_knob")):
                _shaded_orb(180, light_dir=(-0.707, -0.707), base_rgb=(190, 145, 85), seed=idx + 1).save(
                    os.path.join(art, f"{piece}.png")
                )

            with open(os.path.join(specs, "identities", "forge.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "name": "forge",
                    "direction": {"visual_target": target_path.replace("\\", "/")},
                }, fh)
            with open(os.path.join(specs, "ArsenalHub.json"), "w", encoding="utf-8") as fh:
                json.dump(_arsenal_hub_dashboard_spec(), fh)
            with open(os.path.join(specs, "ArsenalSanctum.json"), "w", encoding="utf-8") as fh:
                json.dump(_arsenal_sanctum_hero_spec(), fh)

            # 1. Dashboard fails coherence CLI
            buf_fail = io.StringIO()
            with contextlib.redirect_stdout(buf_fail):
                rc_fail = coherence.main(["ArsenalHub", "--specs", specs, "--art", os.path.join(specs, "art"), "--ui", ui, "--no-ml"])
            self.assertEqual(rc_fail, 1, buf_fail.getvalue())
            p_fail = json.loads(buf_fail.getvalue().strip().splitlines()[-1])
            self.assertEqual(p_fail["status"], "fail")
            self.assertTrue(p_fail["box_slop"])
            self.assertEqual(p_fail["bare_archetypes"], 6)
            self.assertIn("lune run kit ui archetype-art forge --archetype", p_fail["next_action"])

            # 2. Borderless hero-stage passes coherence CLI and writes target_diff.png
            buf_pass = io.StringIO()
            with contextlib.redirect_stdout(buf_pass):
                rc_pass = coherence.main(["ArsenalSanctum", "--specs", specs, "--art", os.path.join(specs, "art"), "--ui", ui, "--no-ml"])
            self.assertEqual(rc_pass, 0, buf_pass.getvalue())
            p_pass = json.loads(buf_pass.getvalue().strip().splitlines()[-1])
            self.assertEqual(p_pass["status"], "pass")
            self.assertFalse(p_pass["box_slop"])
            self.assertEqual(p_pass["bare_archetypes"], 0)
            self.assertIsNotNone(p_pass["target_fidelity"])
            self.assertGreater(p_pass["target_fidelity"], p_fail["target_fidelity"] + 0.25)
            tdiff = os.path.join(ui, "ArsenalSanctum.target_diff.png")
            self.assertTrue(os.path.isfile(tdiff))
            with Image.open(tdiff) as im:
                self.assertEqual(im.mode, "RGB")
                self.assertGreater(im.width, 900)


class TestV11TargetFidelity(unittest.TestCase):
    def test_matching_preview_scores_higher_than_unrelated_and_writes_diff(self):
        with tempfile.TemporaryDirectory() as d:
            target_path = os.path.join(d, "atelier.concept.png")
            match_path = os.path.join(d, "match.desktop.png")
            unrelated_path = os.path.join(d, "unrelated.desktop.png")
            diff_match = os.path.join(d, "Screen.target_diff.png")

            _make_north_star_scene(variant="forge_left").save(target_path)
            _make_north_star_scene(variant="forge_left_match").save(match_path)
            _make_north_star_scene(variant="cyan_right").save(unrelated_path)

            ident = {"name": "forge", "direction": {"visual_target": target_path}}
            spec = _arsenal_sanctum_hero_spec()

            r_match = coherence.check_composition_craft(
                spec, desktop_img=match_path, identity=ident, target_diff_out=diff_match, use_ml=False
            )["target_fidelity"]
            r_unrel = coherence.check_composition_craft(
                spec, desktop_img=unrelated_path, identity=ident, use_ml=False
            )["target_fidelity"]

            self.assertTrue(r_match["available"])
            self.assertTrue(r_unrel["available"])
            self.assertGreaterEqual(r_match["score"], 0.80)
            self.assertLessEqual(r_unrel["score"], 0.55)
            self.assertGreater(r_match["score"], r_unrel["score"] + 0.30)
            self.assertGreater(r_match["lab_similarity"], r_unrel["lab_similarity"] + 0.30)
            self.assertGreater(r_match["spatial_correlation"], r_unrel["spatial_correlation"] + 0.20)
            self.assertTrue(os.path.isfile(diff_match))
            self.assertEqual(r_match["target_diff"], diff_match.replace("\\", "/"))


class TestV11RoutesAndPlanGates(unittest.TestCase):
    def test_routes_demotes_emblem_svg_and_promotes_hybrid_cycles_and_archetype_art(self):
        tab = routes.table()
        # routes.json entries
        self.assertIn("emblem_svg", tab)
        self.assertEqual(tab["emblem_svg"]["status"], "caution")
        self.assertTrue(tab["emblem_svg"].get("hero_banned"))
        self.assertIn("2026-12-13", tab["emblem_svg"]["evidence"])

        self.assertIn("archetype_art", tab)
        self.assertEqual(tab["archetype_art"]["status"], "golden")
        self.assertEqual(tab["emblem"]["status"], "golden")

        with tempfile.TemporaryDirectory() as art_root:
            d = os.path.join(art_root, "forge")
            os.makedirs(d)

            # 1. emblem.json with engine="svg" -> emblem_svg (both main and tiered sub-files)
            with open(os.path.join(d, "old_crest.emblem.json"), "w", encoding="utf-8") as fh:
                json.dump({"kind": "emblem", "engine": "svg"}, fh)
            self.assertEqual(routes.route_of("forge", "old_crest", art_root, {})[0], "emblem_svg")
            for tier in ("bronze", "silver", "gold", "platinum", "crimson", "mythic", "tiers"):
                self.assertEqual(routes.route_of("forge", f"old_crest_{tier}", art_root, {})[0], "emblem_svg")

            # 2. emblem.json with engine="hybrid", "cycles", "paint", or omitted -> emblem (golden)
            for stem, payload in (
                ("hyb_crest", {"engine": "hybrid"}),
                ("cyc_crest", {"engine": "cycles"}),
                ("pnt_crest", {"engine": "paint"}),
                ("leg_crest", {}),
            ):
                with open(os.path.join(d, f"{stem}.emblem.json"), "w", encoding="utf-8") as fh:
                    json.dump(payload, fh)
                self.assertEqual(routes.route_of("forge", stem, art_root, {})[0], "emblem", stem)
                self.assertEqual(routes.route_of("forge", f"{stem}_gold", art_root, {})[0], "emblem", stem)

            # 3. Direct <piece>.archetype.json and sibling pieces listed in *.archetype.json -> archetype_art (golden)
            with open(os.path.join(d, "radial_kit.archetype.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "kind": "archetype_art",
                    "archetype": "radial",
                    "pieces": ["radial_ring", "art:forge/radial_wedge", "radial_hub.png"],
                }, fh)
            self.assertEqual(routes.route_of("forge", "radial_kit", art_root, {})[0], "archetype_art")
            for piece in ("radial_ring", "radial_wedge", "radial_hub"):
                r, why = routes.route_of("forge", piece, art_root, {})
                self.assertEqual(r, "archetype_art", (piece, r, why))
                self.assertIn("radial_kit.archetype.json", why)

    def test_plan_blocks_emblem_svg_accepts_archetype_art_and_surfaces_box_slop_and_bare_archetype(self):
        with tempfile.TemporaryDirectory() as root:
            specs = os.path.join(root, "ui")
            refs = os.path.join(specs, "refs", "forge")
            art = os.path.join(specs, "art", "forge")
            ui_out = os.path.join(root, "build")
            os.makedirs(os.path.join(specs, "identities"))
            os.makedirs(refs)
            os.makedirs(art)
            os.makedirs(ui_out)

            for f in ("a.png", "b.png"):
                Image.new("RGB", (1920, 1080)).save(os.path.join(refs, f))
            man = refsdb.index(refs)
            for s in man["stills"]:
                s.update({"kind": "menu", "typed": "tag"})
            refsdb.save_manifest(refs, man)
            with open(os.path.join(refs, "REFS.md"), "w", encoding="utf-8") as fh:
                fh.write("# forge refs\n")
            with open(os.path.join(specs, "identities", "forge.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "name": "forge",
                    "fonts": {"font": "Cinzel"},
                    "shape": {"line": "#000000"},
                    "bans": ["boxed-dashboard"],
                    "minimums": {"text": 14},
                    "references": [{"image": os.path.join(refs, "a.png").replace("\\", "/")}],
                }, fh)

            # Case A: hero emblem uses engine="svg" -> Stage 3 pieces MUST fail with exact --engine hybrid fix
            Image.new("RGBA", (64, 64), (200, 160, 80, 255)).save(os.path.join(art, "crest.png"))
            with open(os.path.join(art, "crest.emblem.json"), "w", encoding="utf-8") as fh:
                json.dump({"engine": "svg"}, fh)
            spec_svg = {
                "name": "RankBadge", "kind": "menu", "quality": "hero", "identity": "forge", "focus": "Root.Hero",
                "root": {"type": "panel", "name": "Root", "children": [
                    {"type": "image", "name": "Hero", "art": "art:forge/crest"},
                ]},
            }
            with open(os.path.join(specs, "RankBadge.json"), "w", encoding="utf-8") as fh:
                json.dump(spec_svg, fh)

            stages, nxt = plan.plan(
                "RankBadge", specs, os.path.join(root, "models"), ui_out,
                os.path.join(root, "starter"), os.path.join(root, "v.json"),
                os.path.join(specs, "refs").replace("\\", "/"),
            )
            st = {s["stage"]: s for s in stages}
            p_checks = {c["check"]: c for c in st["pieces"]["checks"]}
            self.assertFalse(p_checks["hero piece"]["done"], p_checks["hero piece"])
            self.assertIn("emblem_svg", p_checks["hero piece"]["detail"])
            self.assertFalse(p_checks["medium"]["done"])
            self.assertIn("lune run kit ui emblem forge/crest --engine hybrid", nxt)

            # Case B: upgrade crest to engine="hybrid" AND test .archetype.json hero piece -> Stage 3 passes!
            Image.new("RGBA", (64, 64), (200, 160, 80, 255)).save(os.path.join(art, "radial_ring.png"))
            with open(os.path.join(art, "radial_ring.archetype.json"), "w", encoding="utf-8") as fh:
                json.dump({"kind": "archetype_art", "archetype": "radial", "pieces": ["radial_ring"]}, fh)
            spec_arch = {
                "name": "Sanctum", "kind": "menu", "quality": "hero", "identity": "forge", "focus": "Root.Wheel",
                "root": {"type": "panel", "name": "Root", "children": [
                    {"type": "radial", "name": "Wheel", "ringArt": "art:forge/radial_ring"},
                ]},
            }
            with open(os.path.join(specs, "Sanctum.json"), "w", encoding="utf-8") as fh:
                json.dump(spec_arch, fh)

            # Write failing coherence.json with box_slop + bare_archetype -> Stage 4 assemble surfaces both cleanly
            dash_report = coherence.check_composition_craft(_arsenal_hub_dashboard_spec(), use_ml=False)
            with open(os.path.join(ui_out, "Sanctum.coherence.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "schema": 1,
                    "status": "fail",
                    "pieces_checked": 1,
                    "pil_flags": [],
                    "lighting": {"coherent": True, "max_spread_deg": 4.0},
                    "composition": dash_report,
                }, fh)

            stages2, _ = plan.plan(
                "Sanctum", specs, os.path.join(root, "models"), ui_out,
                os.path.join(root, "starter"), os.path.join(root, "v.json"),
                os.path.join(specs, "refs").replace("\\", "/"),
            )
            st2 = {s["stage"]: s for s in stages2}
            p_checks2 = {c["check"]: c for c in st2["pieces"]["checks"]}
            self.assertTrue(p_checks2["hero piece"]["done"], p_checks2["hero piece"])
            self.assertIn("archetype_art", p_checks2["hero piece"]["detail"])
            self.assertTrue(p_checks2["medium"]["done"])

            a_checks = {c["check"]: c for c in st2["assemble"]["checks"]}
            self.assertFalse(a_checks["coherence"]["done"])
            self.assertIn("box_slop", a_checks["coherence"]["detail"])
            self.assertIn("bare_archetype", a_checks["coherence"]["detail"])
            self.assertIn("box_slop", a_checks)
            self.assertFalse(a_checks["box_slop"]["done"])
            self.assertIn("bare_archetype", a_checks)
            self.assertFalse(a_checks["bare_archetype"]["done"])
            self.assertTrue(
                any("lune run kit ui archetype-art forge --archetype" in c for c in st2["assemble"]["cmds"]),
                st2["assemble"]["cmds"],
            )


if __name__ == "__main__":
    unittest.main()
