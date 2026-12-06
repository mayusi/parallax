"""Tests for Phase 7A/7B/7D preview & Studio parity upgrades:
- kit/world/look_blender.py (bpy-guarded lighting conversion, OBJ + PBR trims + HLOD proxies, R6/R15 rigs)
- kit/world/web.py + web_template.html (multi-tile tiled_heightmap stitching, WedgePart, nav_audit & HLOD overlays)
- kit/world/studio_look.py (LightingZone walkthrough stations, Luau capture snippets, colorscript swatch scoring)
- Hygiene scrub of stale/private references across terrain.py, look_blender.py, web.py, studio_look.py
"""

import base64
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
WORLD_DIR = os.path.join(REPO_ROOT, "kit", "world")
if WORLD_DIR not in sys.path:
    sys.path.insert(0, WORLD_DIR)

import arch_kit  # noqa: E402
import hlod_baker  # noqa: E402
import look_blender as lb  # noqa: E402
import nav_audit  # noqa: E402
import studio_look as sl  # noqa: E402
import terrain_stamp as ts  # noqa: E402
import web  # noqa: E402


def _extract_embedded_world(html_text):
    m = re.search(r"const WORLD = (\{.*?\});\s*</script>", html_text, re.S)
    assert m is not None, "Could not locate embedded WORLD JSON in generated HTML"
    return json.loads(m.group(1))


class LookBlenderParityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="parallax_preview_lb_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_lighting_conversion_environment_spec_and_rojo_service_parity(self):
        env_spec = {
            "clockTime": 17.2,
            "brightness": 2.5,
            "exposure": 0.1,
            "ambient": [46, 40, 48],
            "outdoorAmbient": [125, 108, 98],
            "atmosphere": {
                "density": 0.42,
                "offset": 0.25,
                "color": [255, 212, 172],
                "decay": [122, 82, 72],
                "glare": 0.5,
                "haze": 2.2,
            },
            "sky": {
                "faces": {"SkyboxFt": "rbxassetid://101", "SkyboxUp": "rbxassetid://102"},
                "tint": [255, 240, 220],
                "sunAngularSize": 14.0,
            },
            "depthOfField": {
                "enabled": True,
                "focusDistance": 60.0,
                "inFocusRadius": 30.0,
                "farIntensity": 0.45,
                "nearIntensity": 0.0,
            },
            "colorCorrection": {
                "brightness": 0.05,
                "contrast": 0.15,
                "saturation": -0.2,
                "tint": [245, 230, 210],
            },
        }
        # Mirror kit/engines/roblox/world/lighting_compiler.luau Rojo output shape (0..1 colors)
        rojo_service = {
            "$className": "Lighting",
            "$properties": {
                "ClockTime": 17.2,
                "Brightness": 2.5,
                "ExposureCompensation": 0.1,
                "Ambient": [46 / 255, 40 / 255, 48 / 255],
                "OutdoorAmbient": [125 / 255, 108 / 255, 98 / 255],
                "LightingStyle": "Realistic",
            },
            "KitAtmosphere": {
                "$className": "Atmosphere",
                "$properties": {
                    "Density": 0.42,
                    "Offset": 0.25,
                    "Color": [255 / 255, 212 / 255, 172 / 255],
                    "Decay": [122 / 255, 82 / 255, 72 / 255],
                    "Glare": 0.5,
                    "Haze": 2.2,
                },
            },
            "KitSky": {
                "$className": "Sky",
                "$properties": {
                    "SkyboxFt": "rbxassetid://101",
                    "SkyboxUp": "rbxassetid://102",
                    "SunAngularSize": 14.0,
                    "Tint": [255 / 255, 240 / 255, 220 / 255],
                },
            },
            "KitDepthOfField": {
                "$className": "DepthOfFieldEffect",
                "$properties": {
                    "Enabled": True,
                    "FocusDistance": 60.0,
                    "InFocusRadius": 30.0,
                    "FarIntensity": 0.45,
                    "NearIntensity": 0.0,
                },
            },
            "KitColorCorrection": {
                "$className": "ColorCorrectionEffect",
                "$properties": {
                    "Brightness": 0.05,
                    "Contrast": 0.15,
                    "Saturation": -0.2,
                    "TintColor": [245 / 255, 230 / 255, 210 / 255],
                },
            },
        }

        conv_env = lb.convert_roblox_lighting(env_spec)
        conv_rojo = lb.convert_roblox_lighting(rojo_service)

        # Atmosphere -> Volume Scatter
        self.assertTrue(conv_env["atmosphere"]["enabled"])
        self.assertEqual(conv_env["atmosphere"]["node_type"], "ShaderNodeVolumeScatter")
        self.assertAlmostEqual(conv_env["atmosphere"]["density"], conv_rojo["atmosphere"]["density"], places=5)
        self.assertGreater(conv_env["atmosphere"]["density"], 0.0)
        self.assertGreater(conv_env["atmosphere"]["anisotropy"], 0.0)
        clear_atm = lb.roblox_atmosphere_to_blender({"density": 0.0, "haze": 0.0})
        self.assertFalse(clear_atm["enabled"])
        self.assertEqual(clear_atm["density"], 0.0)

        # Sky cubemap & tint
        self.assertTrue(conv_env["sky"]["has_cubemap"])
        self.assertEqual(conv_env["sky"]["faces"]["SkyboxFt"], "rbxassetid://101")
        self.assertEqual(conv_env["sky"]["faces"], conv_rojo["sky"]["faces"])
        self.assertAlmostEqual(conv_env["sky"]["sun_elevation_deg"], conv_rojo["sky"]["sun_elevation_deg"], places=3)
        self.assertFalse(conv_env["sky"]["is_night"])
        night_sky = lb.roblox_sky_to_blender({}, clock_time=1.0)
        self.assertTrue(night_sky["is_night"])

        # DoF monotonicity: higher FarIntensity -> smaller f-stop; larger InFocusRadius -> larger f-stop
        self.assertTrue(conv_env["dof"]["use_dof"])
        self.assertEqual(conv_env["dof"]["focus_distance"], 60.0)
        self.assertAlmostEqual(conv_env["dof"]["aperture_fstop"], conv_rojo["dof"]["aperture_fstop"], places=3)
        dof_shallow = lb.roblox_dof_to_blender({"enabled": True, "focusDistance": 60, "inFocusRadius": 20, "farIntensity": 0.85})
        dof_deep = lb.roblox_dof_to_blender({"enabled": True, "focusDistance": 60, "inFocusRadius": 80, "farIntensity": 0.15})
        self.assertLess(dof_shallow["aperture_fstop"], dof_deep["aperture_fstop"])
        dof_off = lb.roblox_dof_to_blender({"enabled": False, "focusDistance": 50, "farIntensity": 0.6})
        self.assertFalse(dof_off["use_dof"])

        # ColorCorrection -> AgX + compositor settings
        cc_out = conv_env["color_correction"]
        self.assertEqual(cc_out["view_transform"], "AgX")
        self.assertIn("High Contrast", cc_out["look"])
        self.assertAlmostEqual(cc_out["exposure"], conv_rojo["color_correction"]["exposure"], places=4)
        self.assertAlmostEqual(cc_out["compositor"]["saturation"], 0.8, places=4)
        self.assertAlmostEqual(cc_out["compositor"]["contrast"], 15.0, places=3)

    def test_r6_and_r15_rig_specs_and_cli_flag_parser(self):
        r6 = lb.get_rig_spec("r6")
        r15 = lb.get_rig_spec("r15")
        self.assertEqual(r6["size"], [4.0, 5.0, 2.0])
        self.assertEqual(r6["eye_height"], 4.5)
        self.assertEqual(r15["size"], [4.5, 5.5, 2.0])
        self.assertEqual(r15["eye_height"], 5.0)
        self.assertEqual(lb.parse_rig_mode("r6"), ("r6",))
        self.assertEqual(lb.parse_rig_mode("r15"), ("r15",))
        self.assertEqual(lb.parse_rig_mode("both"), ("r6", "r15"))
        with self.assertRaises(ValueError):
            lb.parse_rig_mode("r99")

    def test_arch_kit_obj_with_pbr_trims_and_hlod_proxy_resolution(self):
        # 1. Real arch_kit OBJ + PBR trim PNGs
        arch_dir = os.path.join(self.tmp, "arch_kit")
        pack = arch_kit.load_style("medieval_stone")
        arch_kit.compile_trim_sheets(pack, out_dir=arch_dir, size=128)
        kit = arch_kit.build_kit(pack, sheet_px=128)
        obj_path = os.path.join(arch_dir, "wall_4.obj")
        arch_kit.export_obj(kit["modules"]["wall_4"], obj_path)

        res_arch = lb.resolve_mesh_source("wall_4", [arch_dir], style="medieval_stone")
        self.assertIsNotNone(res_arch)
        self.assertEqual(res_arch["format"], "obj")
        self.assertEqual(res_arch["kind"], "arch_kit")
        self.assertFalse(res_arch["pre_turned"])
        self.assertIsNotNone(res_arch["native_size"])
        self.assertGreater(res_arch["native_size"][0], 3.0)
        self.assertGreater(res_arch["native_size"][1], 10.0)
        self.assertIn("color", res_arch["pbr_maps"])
        self.assertIn("normal", res_arch["pbr_maps"])
        self.assertIn("roughness", res_arch["pbr_maps"])
        for p in res_arch["pbr_maps"].values():
            self.assertTrue(os.path.isfile(p))

        # 2. Real hlod_baker proxy OBJ + skyline PBR atlas resolution
        hlod_dir = os.path.join(self.tmp, "hlod")
        world_stub = {
            "name": "Keep",
            "parts": [
                {"name": "Tower", "pos": [20, 20, 20], "size": [14, 40, 14], "color": [130, 125, 118], "material": "Slate"},
                {"name": "Roof", "class": "WedgePart", "pos": [20, 44, 20], "size": [14, 8, 14], "color": [90, 60, 50], "material": "Slate"},
            ],
        }
        baked = hlod_baker.bake_world_hlod(world_stub, hlod_dir, cell_size=128.0, atlas_size=128)
        manifest = baked["manifest"]
        first_desc = manifest["descriptors"][0]
        res_hlod = lb.resolve_mesh_source(first_desc["Name"], [hlod_dir], hlod_manifest=manifest)
        self.assertIsNotNone(res_hlod)
        self.assertEqual(res_hlod["format"], "obj")
        self.assertEqual(res_hlod["kind"], "hlod")
        self.assertFalse(res_hlod["pre_turned"])
        self.assertTrue(os.path.isfile(res_hlod["path"]))
        self.assertIn("color", res_hlod["pbr_maps"])
        self.assertIn("normal", res_hlod["pbr_maps"])
        self.assertIn("roughness", res_hlod["pbr_maps"])


class WebPreviewUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="parallax_preview_web_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_multi_tile_tiled_heightmap_stitching_and_payload_cap(self):
        nx, nz, step = 33, 33, 4.0
        xs = np.arange(nx)[:, None]
        zs = np.arange(nz)[None, :]
        grid = 10.0 + 4.0 * np.sin(xs * 0.25) + 3.0 * np.cos(zs * 0.2)
        hm_data = {
            "nx": nx,
            "nz": nz,
            "step": step,
            "seed": 42,
            "heights": [round(float(v), 2) for v in grid.ravel()],
        }
        tile_dir = os.path.join(self.tmp, "tiles")
        manifest = ts.tile_heightmap(hm_data, tile_dir, prefix="harbor", tile_studs=64.0, overlap=1, center=[0.0, 0.0, 0.0])
        self.assertGreaterEqual(len(manifest["tiles"]), 4)

        world = {
            "name": "TiledHarbor",
            "terrain": {"tiled_heightmap": manifest["manifest_file"]},
            "parts": [
                {"name": "Ramp", "class": "WedgePart", "pos": [0, 14, 0], "size": [10, 6, 12], "color": [150, 145, 138], "material": "Cobblestone"},
                {"name": "Corner", "class": "CornerWedgePart", "pos": [16, 14, 0], "size": [6, 6, 6], "color": [140, 130, 120], "material": "Slate"},
            ],
            "lighting": {"clockTime": 16.0},
        }
        data, count, _, _, _, notes = web.pack(world, base_dir=self.tmp)
        self.assertEqual(count, 2)
        g = data["ground"]
        self.assertEqual(g["nx"], nx)
        self.assertEqual(g["nz"], nz)
        self.assertEqual(g["stitchedTiles"]["tileCount"], len(manifest["tiles"]))
        self.assertFalse(g["stitchedTiles"]["downsampled"])

        # Decode Uint16 heights and verify zero seam error against original heightmap
        raw = base64.b64decode(g["heights"])
        u16 = struct.unpack(f"<{nx * nz}H", raw)
        decoded = np.array([g["lo"] + v / g["scale"] for v in u16]).reshape(nx, nz)
        max_err = float(np.max(np.abs(decoded - grid)))
        self.assertLess(max_err, 0.05)

        # Verify WedgePart packed as shape 3 and CornerWedgePart packed as shape 4
        pu = base64.b64decode(data["parts"]["u"])
        self.assertEqual(pu[0], 3)
        self.assertEqual(pu[8], 4)

        # Verify payload-limit downsampling cap works cleanly
        data_cap, _, _, _, _, _ = web.pack(world, base_dir=self.tmp, max_grid=17)
        self.assertLessEqual(data_cap["ground"]["nx"], 17)
        self.assertLessEqual(data_cap["ground"]["nz"], 17)
        self.assertTrue(data_cap["ground"]["stitchedTiles"]["downsampled"])

    def test_web_cli_packs_nav_audit_hlod_and_wedge_overlays_in_html(self):
        # Build a world with a walkable WedgePart, a steep WedgePart (failure marker), and varied cell density
        world = {
            "name": "OverlayKeep",
            "terrain": {
                "ground": [
                    {"x0": -64, "z0": -64, "step": 16, "nx": 9, "nz": 9, "heights": [0.0] * 81, "material": "Grass", "rock": "Rock", "rockSlope": 42},
                ]
            },
            "parts": [
                {"name": "GentleRamp", "class": "WedgePart", "pos": [10, 2, 10], "size": [8, 4, 12], "color": [140, 130, 120], "material": "Cobblestone"},
                {"name": "SteepRamp", "class": "WedgePart", "pos": [30, 6, 10], "size": [6, 12, 6], "color": [160, 120, 110], "material": "Slate"},
                {"name": "KeepWall", "pos": [-30, 10, -20], "size": [20, 20, 4], "color": [120, 120, 125], "material": "Concrete"},
            ],
            "lighting": {"clockTime": 14.5},
        }
        world_path = os.path.join(self.tmp, "OverlayKeep.json")
        with open(world_path, "w", encoding="utf-8") as fh:
            json.dump(world, fh)

        # Generate real nav_audit report with green/amber/red cells + capsule failure markers
        rep = nav_audit.run_audit(world, cell_size=64.0, budgets={"parts": 2, "tris": 150000, "shadow_casters": 600, "lights": 24, "shadow_lights": 8, "draw_calls_est": 250})
        # Add an explicit amber cell entry to ensure all 3 heat levels are exercised
        rep["perf_cells"]["hotspots"].append({
            "cell": [2, 2],
            "bounds": [128.0, 128.0, 192.0, 192.0],
            "parts": 2,
            "tris": 120000,
            "lights": 0,
            "draw_calls_est": 2,
        })
        nav_path = os.path.join(self.tmp, "OverlayKeep.nav_audit.json")
        with open(nav_path, "w", encoding="utf-8") as fh:
            json.dump(rep, fh)

        # Generate real hlod_manifest.json
        hlod_dir = os.path.join(self.tmp, "hlod")
        hlod_baker.bake_world_hlod(world, hlod_dir, cell_size=64.0, atlas_size=128)
        hlod_path = os.path.join(hlod_dir, "hlod_manifest.json")

        # 1. Explicit CLI flags
        out_html = os.path.join(self.tmp, "overlay.html")
        rc = web.main(["web.py", world_path, out_html, "--nav-audit", nav_path, "--hlod", hlod_path])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(out_html))
        html = open(out_html, encoding="utf-8").read()

        # Verify template UI checkboxes & Three.js wedge + overlay constructs
        self.assertIn('id="tNavHeatmap"', html)
        self.assertIn('id="tNavMarkers"', html)
        self.assertIn('id="tHlodBounds"', html)
        self.assertIn("function wedgeGeometry()", html)
        self.assertIn("function cornerWedgeGeometry()", html)
        self.assertIn("NavAuditHeatmap", html)
        self.assertIn("NavAuditMarkers", html)
        self.assertIn("HlodBounds", html)

        embedded = _extract_embedded_world(html)
        self.assertIsNotNone(embedded["navAudit"])
        statuses = {c["status"] for c in embedded["navAudit"]["cells"]}
        self.assertIn("amber", statuses)
        self.assertTrue("green" in statuses or "red" in statuses)
        self.assertGreaterEqual(len(embedded["navAudit"]["failures"]), 1)
        self.assertIsNotNone(embedded["hlod"])
        self.assertGreaterEqual(len(embedded["hlod"]["cells"]), 1)

        # 2. Sibling auto-detection without explicit flags
        out_auto = os.path.join(self.tmp, "overlay_auto.html")
        rc_auto = web.main(["web.py", world_path, out_auto])
        self.assertEqual(rc_auto, 0)
        embedded_auto = _extract_embedded_world(open(out_auto, encoding="utf-8").read())
        self.assertIsNotNone(embedded_auto["navAudit"])
        self.assertIsNotNone(embedded_auto["hlod"])


class StudioLookLightingZoneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="parallax_preview_sl_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _sample_zones(self):
        return [
            {
                "name": "SunlitPlaza",
                "center": [0, 0, 0],
                "radius": 40,
                "fade": 20,
                "atmosphere": {"density": 0.28, "offset": 0.25, "glare": 0.4, "haze": 1.2, "color": [245, 205, 160], "decay": [140, 100, 80]},
                "colorCorrection": {"brightness": 0.04, "contrast": 0.08, "saturation": 0.1, "tint": [255, 244, 224]},
                "bloom": {"intensity": 0.7, "size": 28, "threshold": 1.2},
            },
            {
                "name": "MistyCavern",
                "center": [100, 0, 0],
                "radius": 35,
                "fade": 20,
                "atmosphere": {"density": 0.58, "offset": 0.1, "glare": 0.0, "haze": 2.8, "color": [95, 125, 165], "decay": [55, 68, 92]},
                "colorCorrection": {"brightness": -0.06, "contrast": 0.12, "saturation": -0.15, "tint": [210, 225, 255]},
                "bloom": {"intensity": 0.45, "size": 24, "threshold": 1.4},
                "depthOfField": {"enabled": True, "focusDistance": 45, "inFocusRadius": 30, "farIntensity": 0.3, "nearIntensity": 0.0},
            },
        ]

    def test_walkthrough_station_generation_and_luau_validity(self):
        zones = self._sample_zones()
        walk = sl.generate_lighting_zone_walkthrough(zones, base_lighting=sl.PRESETS["golden"])
        stations = walk["stations"]
        names = [s["name"] for s in stations]
        self.assertEqual(names, [
            "zone_sunlitplaza_inside",
            "zone_sunlitplaza_to_mistycavern_edge",
            "zone_sunlitplaza_to_mistycavern_mid",
            "zone_mistycavern_inside",
        ])

        # Verify smoothstep zone weights at inside, boundary edge, and transition midpoint
        self.assertEqual(stations[0]["zone_weights"].get("SunlitPlaza"), 1.0)
        self.assertEqual(stations[1]["zone_weights"].get("SunlitPlaza"), 1.0)
        mid_w = stations[2]["zone_weights"].get("SunlitPlaza", 0.0)
        self.assertGreater(mid_w, 0.0)
        self.assertLess(mid_w, 1.0)
        self.assertEqual(stations[3]["zone_weights"].get("MistyCavern"), 1.0)

        # Deterministic repeat check
        walk2 = sl.generate_lighting_zone_walkthrough(zones, base_lighting=sl.PRESETS["golden"])
        self.assertEqual(walk, walk2)

        # Emit Studio Luau walkthrough snippet and check structural validity
        payload = sl.compile_lighting_payload({"lighting": "golden"})
        code, _ = sl.build_zone_walkthrough_snippet(zones, "HarborKeep", build="b42", lighting_payload=payload)
        self.assertIn("KitWorldScratch", code)
        self.assertIn("ZONE_TRANSITIONS", code)
        self.assertIn("applyZoneTransition", code)
        self.assertIn("KitAtmosphere", code)
        self.assertIn("KitGrade", code)
        self.assertIn("KitBloom", code)
        self.assertIn("KitDepthOfField", code)
        for nm in names:
            self.assertIn(nm, code)

        # Check Luau block balance (openers: function/if..then/for..do vs end)
        clean_lines = [re.sub(r"--.*$", "", ln) for ln in code.splitlines()]
        clean = "\n".join(clean_lines)
        # Remove inline `if ... then ... else ...` expressions (no matching `end`)
        block_if = len(re.findall(r"^\s*if\b.*\bthen\s*$", clean, re.M))
        inline_then_end = len(re.findall(r"^\s*if\b.*\bthen\b.*\bend\s*$", clean, re.M))
        funcs = len(re.findall(r"\bfunction\s*[A-Za-z0-9_.:]*\s*\(", clean))
        fors = len(re.findall(r"^\s*for\b.*\bdo\s*$", clean, re.M))
        ends = len(re.findall(r"\bend\b", clean))
        self.assertEqual(block_if + inline_then_end + funcs + fors, ends)

    def test_swatch_scoring_pass_fail_and_png_directory(self):
        targets = {
            "SunlitPlaza": [235, 195, 145],
            "MistyCavern": [85, 112, 150],
        }
        # 1. Passing simulated swatches
        good_samples = {
            "zone_sunlitplaza_inside": [232, 192, 148],
            "zone_mistycavern_inside": [88, 110, 148],
        }
        rep_pass = sl.score_zone_swatches(good_samples, targets, max_delta_e=18.0, max_rgb_dist=45.0)
        self.assertEqual(rep_pass["status"], "pass")
        self.assertEqual(rep_pass["passed_count"], 2)
        self.assertLess(rep_pass["max_delta_e"], 5.0)

        # 2. Failing swatch (wrong color in MistyCavern)
        bad_samples = {
            "SunlitPlaza": [235, 195, 145],
            "MistyCavern": [240, 40, 30],
        }
        rep_fail = sl.score_zone_swatches(bad_samples, targets, max_delta_e=18.0, max_rgb_dist=45.0)
        self.assertEqual(rep_fail["status"], "fail")
        self.assertEqual(rep_fail["worst_zone"], "MistyCavern")
        self.assertFalse(rep_fail["zones"]["MistyCavern"]["passed"])
        self.assertGreater(rep_fail["zones"]["MistyCavern"]["delta_e"], 40.0)
        self.assertGreater(rep_fail["zones"]["MistyCavern"]["rgb_distance"], 150.0)

        # 3. Captured PNG directory scoring via CLI `score-zones`
        shots_dir = os.path.join(self.tmp, "zone_shots")
        os.makedirs(shots_dir, exist_ok=True)
        Image.new("RGB", (64, 36), (234, 194, 146)).save(os.path.join(shots_dir, "zone_sunlitplaza_inside.png"))
        Image.new("RGB", (64, 36), (86, 114, 152)).save(os.path.join(shots_dir, "zone_mistycavern_inside.png"))
        cs_path = os.path.join(self.tmp, "colorscript.json")
        with open(cs_path, "w", encoding="utf-8") as fh:
            json.dump(targets, fh)
        rc = sl.main(["score-zones", shots_dir, cs_path])
        self.assertEqual(rc, 0)

        # 4. CLI `walkthrough` end-to-end
        zones_path = os.path.join(self.tmp, "zones.json")
        out_luau = os.path.join(self.tmp, "walkthrough.luau")
        st_out = os.path.join(self.tmp, "walk_stations.json")
        with open(zones_path, "w", encoding="utf-8") as fh:
            json.dump({"lighting": "golden", "lightingZones": self._sample_zones()}, fh)
        rc_w = sl.main(["walkthrough", zones_path, out_luau, "--world", "HarborKeep", "--build", "k9", "--stations-out", st_out])
        self.assertEqual(rc_w, 0)
        self.assertTrue(os.path.isfile(out_luau))
        self.assertTrue(os.path.isfile(st_out))


class HygieneScrubTests(unittest.TestCase):
    def test_zero_stale_or_private_references(self):
        forbidden = ("SampleRegion", "SamplePeak", "GothicCourtyard", "board/plans/archive")
        files = [
            os.path.join(WORLD_DIR, "terrain.py"),
            os.path.join(WORLD_DIR, "look_blender.py"),
            os.path.join(WORLD_DIR, "web.py"),
            os.path.join(WORLD_DIR, "studio_look.py"),
        ]
        for path in files:
            text = open(path, encoding="utf-8").read()
            for token in forbidden:
                self.assertNotIn(token, text, f"Found stale reference {token!r} in {os.path.basename(path)}")


if __name__ == "__main__":
    unittest.main()
