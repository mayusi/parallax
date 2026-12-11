"""Unit + Blender 5.2 tests for `kit/blender/pbr_smart_materials.py` (v3).

Verifies:
  - All 24 curated MIT-safe production presets exist with physically plausible PBR values.
  - Pure-NumPy analytic SDF vector stroke font (`_sdf_segment_2d`, `_sdf_arc_2d`, `_rasterize_stencil_text`)
    renders A-Z, a-z, 0-9, and technical symbols (`- / . : + _ ( ) % ° ± × µ Ω`) with proportional
    kerning, smooth 1.0px analytic AA, and zero 5x7 staircase blockiness at macro zoom.
  - `scale_ring` supports both `mode="circular"` and `circular=True` with `arc_deg` & `start_deg`.
  - New woven canvas (`grain_type="weave"`) and carved limestone (`grain_type="stone"`) micro-grains
    synthesize in < 0.5s at 1024x1024 on CPU.
  - `compute_wear_mask` produces strictly stronger wear on convex edges (>0.53 curvature)
    than flat faces, keeps flat regions < 5% wear, respects AO cavity shielding, and is deterministic.
  - `compute_grime_mask` produces strictly stronger grime inside concave cavities (low AO)
    than open flats and accumulates dust on upward-facing bent normals.
  - `compose_smart_pbr_maps` synthesizes pixel-aligned albedo, roughness, metalness,
    +Y OpenGL normal, ao, wear_mask, and grime_mask in < 0.5s at 1024x1024 on CPU.
  - Optical glass (`optical_glass`, `ar_optical_glass`) stays crystal clear across flat apertures
    with Thin Film AR coating sockets, and `apply_optical_baffle_material` builds ultra-dark matte black.
  - `brush_mode` ('auto'|'uv'|'radial_lathe'|'triplanar') routes concentric lathe coordinates on
    turned cylinders and UV coordinates on wrapped/flat parts.
  - `compose_multi_id_smart_pbr` composites multiple smart presets cleanly across both
    integer label maps and RGB Material-ID atlases.
  - `save_smart_pbr_set(..., engine="all")` writes verified Roblox separate maps,
    Godot 4 ORM (+Y normal), Unreal 5 ORM (-Y DirectX normal), and Unity RGBA
    MetallicSmoothness/MaskMap via `kit/core/export_profiles.py`.
  - Blender 5.2 `apply_smart_material` builds valid live Cycles Principled BSDF node graphs
    (both procedural AO/Bevel/Voronoi mode and baked-texture mode) and renders cleanly.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BLENDER_DIR = os.path.join(ROOT, "kit", "blender")
CORE_DIR = os.path.join(ROOT, "kit", "core")
TOOLS_DIR = os.path.join(ROOT, "kit", "tools")
for _p in (BLENDER_DIR, CORE_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cad_check  # noqa: E402
import pbr_smart_materials as PSM  # noqa: E402
import rbx_stamps  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _make_synthetic_channels(size: int = 256) -> dict[str, np.ndarray]:
    """Build deterministic beveled-panel synthetic baked maps with convex border & concave recess."""
    h = w = int(size)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32) / float(max(1, size - 1))

    # Flat panel = 0.50; beveled outer edge ring = convex (~0.84); recessed center groove = concave (~0.18)
    curvature = np.full((h, w), 0.50, dtype=np.float32)
    edge_band = (
        ((xx >= 0.08) & (xx <= 0.14))
        | ((xx >= 0.86) & (xx <= 0.92))
        | ((yy >= 0.08) & (yy <= 0.14))
        | ((yy >= 0.86) & (yy <= 0.92))
    )
    curvature[edge_band] = 0.86
    groove = (xx >= 0.42) & (xx <= 0.58) & (yy >= 0.35) & (yy <= 0.65)
    curvature[groove] = 0.18

    # AO: open panel = 0.96, deep groove = 0.18
    ao = np.full((h, w), 0.96, dtype=np.float32)
    ao[groove] = 0.18

    # Bent normal: upper half upward-facing (0.5, 0.5, 0.96), lower half vertical/sideways (0.5, 0.9, 0.50)
    bent_normal = np.zeros((h, w, 3), dtype=np.float32)
    bent_normal[..., 0] = 0.5
    bent_normal[: h // 2, :, 1] = 0.5
    bent_normal[: h // 2, :, 2] = 0.96
    bent_normal[h // 2 :, :, 1] = 0.90
    bent_normal[h // 2 :, :, 2] = 0.50

    # Tangent-space normal (+Y OpenGL) with distinct non-0.5 G channel to verify Y-swizzle
    normal = np.zeros((h, w, 3), dtype=np.float32)
    normal[..., 0] = 0.50
    normal[..., 1] = 0.72
    normal[..., 2] = 0.96

    height = np.full((h, w), 0.50, dtype=np.float32)
    height[groove] = 0.20
    height[edge_band] = 0.72

    return {
        "ao": ao,
        "curvature": curvature,
        "bent_normal": bent_normal,
        "normal": normal,
        "height": height,
        "edge_band": edge_band,
        "groove": groove,
    }


def _run_blender_snippet(code: str, timeout: int = 120) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
        fh.write(code)
        script_path = fh.name
    try:
        proc = subprocess.run(
            [BLENDER, "-b", "--python-exit-code", "1", "-P", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"Blender exited with code {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        marker = "JSON_RESULT:"
        for line in reversed(proc.stdout.splitlines()):
            if line.startswith(marker):
                return json.loads(line[len(marker):])
        raise AssertionError(f"No JSON_RESULT line found in stdout:\n{proc.stdout}")
    finally:
        if os.path.isfile(script_path):
            os.remove(script_path)


class TestPbrSmartMaterialsPure(unittest.TestCase):
    EXPECTED_PRESETS = (
        "anodized_gunmetal",
        "brushed_titanium",
        "hammered_brass",
        "forged_steel",
        "tactical_polymer",
        "worn_leather",
        "varnished_walnut",
        "painted_armor_olive",
        "pcb_soldermask",
        "optical_glass",
        "satin_chrome",
        "vulcanite_leatherette",
        "matte_anodized_black",
        "baked_enamel_cream",
        "ar_optical_glass",
        "honed_dark_basalt",
        "weathered_oak",
        "carved_limestone",
        "glazed_ceramic",
        "waxed_canvas",
        "wrought_iron_rust",
        "amber_apothecary_glass",
        "industrial_yellow_enamel",
        "polished_blade_steel",
        "sand_cast_iron",
        "urushi_lacquer_armor",
        "flaky_pine_bark",
        "chiseled_ashlar_stone",
        "woven_silk_odoshi",
    )

    def test_all_twenty_nine_presets_present_and_physically_plausible(self):
        self.assertEqual(len(PSM.SMART_PRESETS), 29)
        self.assertEqual(tuple(PSM.list_presets()), self.EXPECTED_PRESETS)

        required_keys = (
            "base_color",
            "metallic",
            "roughness",
            "wear_color",
            "wear_metallic",
            "wear_roughness",
            "grime_color",
            "grime_roughness",
            "micro_grain_scale",
            "bump_strength",
        )
        for name in self.EXPECTED_PRESETS:
            cfg = PSM.get_preset(name)
            for k in required_keys:
                self.assertIn(k, cfg, f"Missing key {k!r} in preset {name!r}")
            for ckey in ("base_color", "wear_color", "grime_color"):
                rgb = cfg[ckey]
                self.assertEqual(len(rgb), 3)
                for ch in rgb:
                    self.assertGreaterEqual(ch, 0.0)
                    self.assertLessEqual(ch, 1.0)
            for skey in ("metallic", "roughness", "wear_metallic", "wear_roughness", "grime_roughness"):
                self.assertGreaterEqual(cfg[skey], 0.0)
                self.assertLessEqual(cfg[skey], 1.0)
            self.assertGreater(cfg["micro_grain_scale"], 0.0)
            self.assertGreaterEqual(cfg["bump_strength"], 0.0)

        with self.assertRaises(KeyError):
            PSM.get_preset("nonexistent_material_preset")

    def test_wear_mask_convex_edges_exceed_flat_and_respect_ao(self):
        syn = _make_synthetic_channels(256)
        wear = PSM.compute_wear_mask(
            syn["curvature"],
            ao=syn["ao"],
            noise_seed=42,
            edge_strength=0.80,
            wear_amount=0.55,
        )
        self.assertEqual(wear.shape, (256, 256))
        self.assertEqual(wear.dtype, np.float32)
        self.assertGreaterEqual(float(wear.min()), 0.0)
        self.assertLessEqual(float(wear.max()), 1.0)

        flat_mask = (~syn["edge_band"]) & (~syn["groove"])
        convex_mean = float(wear[syn["edge_band"]].mean())
        flat_mean = float(wear[flat_mask].mean())
        cavity_mean = float(wear[syn["groove"]].mean())

        self.assertGreater(convex_mean, flat_mean * 4.0)
        self.assertGreater(convex_mean, 0.30)
        self.assertLess(cavity_mean, flat_mean + 0.02)

        # Deterministic seeding + zero wear produces exact zeros
        wear_again = PSM.compute_wear_mask(
            syn["curvature"], ao=syn["ao"], noise_seed=42, edge_strength=0.80, wear_amount=0.55
        )
        np.testing.assert_allclose(wear, wear_again, atol=1e-6)
        wear_zero = PSM.compute_wear_mask(syn["curvature"], ao=syn["ao"], wear_amount=0.0)
        self.assertEqual(float(wear_zero.max()), 0.0)

    def test_grime_mask_cavities_and_upward_dust_exceed_flat(self):
        syn = _make_synthetic_channels(256)
        grime_no_dust = PSM.compute_grime_mask(
            syn["ao"],
            bent_normal=None,
            cavity_strength=0.85,
            dust_up_strength=0.35,
        )
        flat_mask = (~syn["edge_band"]) & (~syn["groove"])
        cavity_mean = float(grime_no_dust[syn["groove"]].mean())
        flat_mean = float(grime_no_dust[flat_mask].mean())

        self.assertGreater(cavity_mean, flat_mean * 5.0)
        self.assertGreater(cavity_mean, 0.45)

        # Adding bent_normal should deposit extra dust on upward-facing top half vs vertical bottom half
        grime_dust = PSM.compute_grime_mask(
            syn["ao"],
            bent_normal=syn["bent_normal"],
            cavity_strength=0.85,
            dust_up_strength=0.40,
        )
        top_open = flat_mask.copy()
        top_open[128:, :] = False
        bot_open = flat_mask.copy()
        bot_open[:128, :] = False
        self.assertGreater(float(grime_dust[top_open].mean()), float(grime_dust[bot_open].mean()) + 0.15)

    def test_compose_smart_pbr_maps_all_presets_and_physical_behavior(self):
        syn = _make_synthetic_channels(128)
        channels = {k: syn[k] for k in ("ao", "curvature", "bent_normal", "normal", "height")}
        expected_keys = {"albedo", "roughness", "metalness", "normal", "ao", "wear_mask", "grime_mask"}

        for pname in self.EXPECTED_PRESETS:
            maps = PSM.compose_smart_pbr_maps(pname, channels, wear=0.55, grime=0.40, seed=7)
            self.assertEqual(set(maps.keys()), expected_keys)
            self.assertEqual(maps["albedo"].shape, (128, 128, 3))
            self.assertEqual(maps["normal"].shape, (128, 128, 3))
            for k in ("roughness", "metalness", "ao", "wear_mask", "grime_mask"):
                self.assertEqual(maps[k].shape, (128, 128))
            for k, arr in maps.items():
                self.assertTrue(np.isfinite(arr).all(), f"Non-finite values in {pname}.{k}")
                self.assertGreaterEqual(float(arr.min()), 0.0)
                self.assertLessEqual(float(arr.max()), 1.0)
            # Tangent-space normal must point outward (+Z > 0.5)
            self.assertGreater(float(maps["normal"][..., 2].mean()), 0.85)

        # Coated painted armor: convex edge wear must expose bare metal (higher metallic, lower roughness)
        armor = PSM.compose_smart_pbr_maps("painted_armor_olive", channels, wear=0.70, grime=0.35, seed=3)
        flat_mask = (~syn["edge_band"]) & (~syn["groove"])
        self.assertGreater(float(armor["metalness"][syn["edge_band"]].mean()), float(armor["metalness"][flat_mask].mean()) + 0.25)
        self.assertLess(float(armor["roughness"][syn["edge_band"]].mean()), float(armor["roughness"][flat_mask].mean()) - 0.05)
        # Concave groove must be rougher and darker than open flat
        self.assertGreater(float(armor["roughness"][syn["groove"]].mean()), float(armor["roughness"][flat_mask].mean()) + 0.10)
        self.assertLess(float(armor["albedo"][syn["groove"]].mean()), float(armor["albedo"][flat_mask].mean()))

        # Custom dict preset works seamlessly
        custom = PSM.compose_smart_pbr_maps(
            {"base_preset": "brushed_titanium", "base_color": (0.2, 0.4, 0.8), "roughness": 0.22},
            channels,
            wear=0.30,
            grime=0.20,
        )
        self.assertGreater(float(custom["albedo"][flat_mask, 2].mean()), float(custom["albedo"][flat_mask, 0].mean()))

    def test_compose_multi_id_smart_pbr_integer_and_rgb_maps(self):
        syn = _make_synthetic_channels(128)
        channels = {k: syn[k] for k in ("ao", "curvature", "bent_normal", "normal")}

        # 1. Integer ID map with 4 quadrants
        id_int = np.zeros((128, 128), dtype=np.int32)
        id_int[:64, :64] = 0  # painted_armor_olive (low metallic on flat)
        id_int[:64, 64:] = 1  # brushed_titanium (high metallic)
        id_int[64:, :64] = 2  # worn_leather (0 metallic, brown)
        id_int[64:, 64:] = 3  # hammered_brass (high metallic, gold)

        comp_int = PSM.compose_multi_id_smart_pbr(
            id_int,
            {
                0: "painted_armor_olive",
                1: "brushed_titanium",
                2: "worn_leather",
                3: {"preset": "hammered_brass", "wear": 0.6, "grime": 0.25},
            },
            channels,
            wear=0.45,
            grime=0.30,
        )
        # Check distinct material signatures per quadrant
        self.assertGreater(float(comp_int["metalness"][16:48, 80:112].mean()), 0.80)  # titanium
        self.assertLess(float(comp_int["metalness"][80:112, 16:48].mean()), 0.05)     # leather
        # Brass quadrant should have R > B
        brass_rgb = comp_int["albedo"][80:112, 80:112]
        self.assertGreater(float(brass_rgb[..., 0].mean()), float(brass_rgb[..., 2].mean()) + 0.20)

        # 2. RGB Material-ID map (like bake_cage material_id output)
        id_rgb = np.zeros((128, 128, 3), dtype=np.float32)
        id_rgb[:, :64] = (0.90, 0.22, 0.21)
        id_rgb[:, 64:] = (0.18, 0.65, 0.90)
        comp_rgb = PSM.compose_multi_id_smart_pbr(
            id_rgb,
            {
                (0.90, 0.22, 0.21): "worn_leather",
                (0.18, 0.65, 0.90): "brushed_titanium",
            },
            channels,
            wear=0.35,
            grime=0.25,
        )
        self.assertLess(float(comp_rgb["metalness"][20:100, 20:50].mean()), 0.05)
        self.assertGreater(float(comp_rgb["metalness"][20:100, 78:108].mean()), 0.80)

    def test_cpu_speed_under_half_second_at_1024px(self):
        syn = _make_synthetic_channels(1024)
        channels = {k: syn[k] for k in ("ao", "curvature", "bent_normal", "normal", "height")}

        # Warm-up one tiny call to avoid first-import JIT/cache skew
        PSM.compose_smart_pbr_maps("painted_armor_olive", {"ao": np.ones((16, 16), np.float32), "curvature": np.full((16, 16), 0.5, np.float32)})

        t0 = time.perf_counter()
        maps = PSM.compose_smart_pbr_maps("painted_armor_olive", channels, wear=0.50, grime=0.35, seed=11)
        elapsed = time.perf_counter() - t0

        self.assertEqual(maps["albedo"].shape, (1024, 1024, 3))
        self.assertLess(elapsed, 0.50, f"1024px smart PBR composition took {elapsed:.3f}s (budget < 0.50s)")

        # Verify ALL 5 new v7 presets stay strictly under 0.35s at 1024px on CPU
        for pname in (
            "waxed_canvas",
            "carved_limestone",
            "sand_cast_iron",
            "urushi_lacquer_armor",
            "flaky_pine_bark",
            "chiseled_ashlar_stone",
            "woven_silk_odoshi",
        ):
            t1 = time.perf_counter()
            m_new = PSM.compose_smart_pbr_maps(pname, channels, wear=0.40, grime=0.30, seed=11)
            dt_new = time.perf_counter() - t1
            self.assertEqual(m_new["albedo"].shape, (1024, 1024, 3))
            self.assertLess(dt_new, 0.35, f"1024px {pname} composition took {dt_new:.3f}s (budget < 0.35s)")

    def test_save_smart_pbr_set_all_engines_channel_contracts(self):
        syn = _make_synthetic_channels(64)
        channels = {k: syn[k] for k in ("ao", "curvature", "bent_normal", "normal")}
        maps = PSM.compose_smart_pbr_maps("painted_armor_olive", channels, wear=0.55, grime=0.35, seed=5)

        with tempfile.TemporaryDirectory() as tmp:
            res = PSM.save_smart_pbr_set(maps, tmp, "ExosuitPlate", engine="all")
            self.assertTrue(res["ok"])
            self.assertEqual(set(res["engines"].keys()), {"roblox", "godot4", "unreal5", "unity"})

            # Roblox: separate maps
            rbx_files = res["engines"]["roblox"]["files"]
            for k in ("albedo", "normal", "roughness", "metalness", "ao"):
                self.assertTrue(os.path.isfile(rbx_files[k]))

            # Godot 4 vs Unreal 5: ORM identical, normal green channel inverted (-Y DirectX)
            g_nrm = PSM._read_image_array(res["engines"]["godot4"]["files"]["normal"])
            u_nrm = PSM._read_image_array(res["engines"]["unreal5"]["files"]["normal"])
            np.testing.assert_array_equal(g_nrm[..., 0], u_nrm[..., 0])
            np.testing.assert_array_equal(g_nrm[..., 2], u_nrm[..., 2])
            np.testing.assert_array_equal(g_nrm[..., 1].astype(np.int32) + u_nrm[..., 1].astype(np.int32), 255)

            g_orm = PSM._read_image_array(res["engines"]["godot4"]["files"]["orm"])
            self.assertEqual(g_orm.shape, (64, 64, 3))
            ao_u8 = np.clip(np.rint(maps["ao"] * 255.0), 0, 255).astype(np.uint8)
            r_u8 = np.clip(np.rint(maps["roughness"] * 255.0), 0, 255).astype(np.uint8)
            m_u8 = np.clip(np.rint(maps["metalness"] * 255.0), 0, 255).astype(np.uint8)
            np.testing.assert_array_equal(g_orm[..., 0], ao_u8)
            np.testing.assert_array_equal(g_orm[..., 1], r_u8)
            np.testing.assert_array_equal(g_orm[..., 2], m_u8)

            # Unity: RGBA MaskMap / MetallicSmoothness (R=Metal, G=AO, B=255, A=255-Roughness)
            uni_ms = PSM._read_image_array(res["engines"]["unity"]["files"]["metallic_smoothness"])
            self.assertEqual(uni_ms.shape, (64, 64, 4))
            np.testing.assert_array_equal(uni_ms[..., 0], m_u8)
            np.testing.assert_array_equal(uni_ms[..., 1], ao_u8)
            self.assertTrue((uni_ms[..., 2] == 255).all())
            np.testing.assert_allclose(uni_ms[..., 3].astype(np.int32), 255 - r_u8.astype(np.int32), atol=1)

    def test_apply_detail_stamps_projects_rbx_stamps_into_normal_ao_and_curvature(self):
        h = w = 256
        base_maps = {
            "albedo": np.full((h, w, 3), 0.45, dtype=np.float32),
            "roughness": np.full((h, w), 0.45, dtype=np.float32),
            "metalness": np.full((h, w), 0.20, dtype=np.float32),
            "normal": np.dstack([
                np.full((h, w), 0.5, dtype=np.float32),
                np.full((h, w), 0.5, dtype=np.float32),
                np.full((h, w), 1.0, dtype=np.float32),
            ]),
            "ao": np.ones((h, w), dtype=np.float32),
            "curvature": np.full((h, w), 0.5, dtype=np.float32),
        }

        specs = [
            {"kind": "knurl", "uv_box": (0.04, 0.54, 0.46, 0.94), "opts": {"pitch_mm": 3.0, "depth_mm": 0.9}, "normal_strength": 1.2, "ao_depth": 0.50},
            {"kind": "panel_line", "uv_box": (0.52, 0.54, 0.96, 0.94), "opts": {"width_mm": 2.0, "depth_mm": 1.2}, "normal_strength": 1.1, "ao_depth": 0.60},
            {"kind": "stitches", "uv_box": (0.04, 0.30, 0.46, 0.48), "opts": {"pitch_mm": 5.0, "thread_mm": 1.4}, "normal_strength": 1.0, "ao_depth": 0.45},
            {"kind": "rivets", "uv_box": (0.52, 0.30, 0.96, 0.48), "opts": {"count": 4, "radius_mm": 2.6}, "normal_strength": 1.0, "ao_depth": 0.45},
            {"kind": "nameplate", "uv_box": (0.04, 0.04, 0.46, 0.24), "opts": {"height_mm": 1.2}, "normal_strength": 1.0, "ao_depth": 0.45},
            {"kind": "hammered", "uv_box": (0.52, 0.04, 0.96, 0.24), "opts": {"pitch_mm": 6.0, "depth_mm": 0.5}, "normal_strength": 1.0, "ao_depth": 0.50},
        ]

        stamped = PSM.apply_detail_stamps_to_maps(base_maps, specs, tex_size_mm=(120.0, 120.0))
        for k in ("normal", "ao", "curvature", "albedo", "roughness"):
            self.assertTrue(np.isfinite(stamped[k]).all(), f"Non-finite values in {k}")
            self.assertGreaterEqual(float(stamped[k].min()), 0.0)
            self.assertLessEqual(float(stamped[k].max()), 1.0)

        # Verify measurable non-zero tangent normal tilt in every stamped UV box
        for sp in specs:
            y0, y1, x0, x1 = PSM._uv_box_to_slices(sp["uv_box"], (h, w), uv_space=True)
            n_patch = stamped["normal"][y0:y1, x0:x1]
            tilt = np.hypot(n_patch[..., 0] - 0.5, n_patch[..., 1] - 0.5)
            self.assertGreater(float(tilt.max()), 0.08, f"Stamp {sp['kind']} produced negligible normal tilt")

        # Recessed stamps (knurl, panel_line) must darken AO & albedo inside their boxes
        for kind_name, box in (("knurl", specs[0]["uv_box"]), ("panel_line", specs[1]["uv_box"])):
            y0, y1, x0, x1 = PSM._uv_box_to_slices(box, (h, w), uv_space=True)
            self.assertLess(float(stamped["ao"][y0:y1, x0:x1].min()), 0.72, f"{kind_name} did not darken AO")
            self.assertLess(float(stamped["albedo"][y0:y1, x0:x1].min()), 0.42, f"{kind_name} did not darken albedo")

        # Proud convex stamps (rivets, nameplate) must lift curvature above 0.5 and slightly burnish roughness
        for kind_name, box in (("rivets", specs[3]["uv_box"]), ("nameplate", specs[4]["uv_box"])):
            y0, y1, x0, x1 = PSM._uv_box_to_slices(box, (h, w), uv_space=True)
            self.assertGreater(float(stamped["curvature"][y0:y1, x0:x1].max()), 0.72, f"{kind_name} did not lift curvature")
            self.assertLess(float(stamped["roughness"][y0:y1, x0:x1].min()), 0.42, f"{kind_name} did not burnish roughness")

        # OPEN_KINDS ('hammered') must NOT darken AO cavities
        y0, y1, x0, x1 = PSM._uv_box_to_slices(specs[5]["uv_box"], (h, w), uv_space=True)
        self.assertAlmostEqual(float(stamped["ao"][y0:y1, x0:x1].min()), 1.0, places=5)

        # Smoke test ALL 21 procedural rbx_stamps.KINDS cleanly
        tiny = {
            "albedo": np.full((64, 64, 3), 0.5, dtype=np.float32),
            "normal": np.dstack([np.full((64, 64), 0.5, np.float32), np.full((64, 64), 0.5, np.float32), np.ones((64, 64), np.float32)]),
            "ao": np.ones((64, 64), dtype=np.float32),
            "roughness": np.full((64, 64), 0.5, dtype=np.float32),
        }
        for kname in rbx_stamps.KINDS:
            res_k = PSM.apply_detail_stamps_to_maps(tiny, [{"kind": kname, "uv_box": (0.1, 0.1, 0.9, 0.9)}], tex_size_mm=(40.0, 40.0))
            self.assertTrue(np.isfinite(res_k["normal"]).all(), f"Non-finite normal for kind {kname}")
            tilt = np.hypot(res_k["normal"][..., 0] - 0.5, res_k["normal"][..., 1] - 0.5)
            self.assertGreater(float(tilt.max()), 0.01, f"Zero normal tilt for kind {kname}")

    def test_three_layer_paint_wear_produces_topcoat_primer_and_bare_metal_zones(self):
        # Smooth horizontal ramp of curvature from flat (0.50) to sharp convex edge (0.90)
        h = w = 128
        ramp = np.linspace(0.48, 0.90, w, dtype=np.float32)[None, :]
        curvature = np.broadcast_to(ramp, (h, w)).copy()
        ao = np.ones((h, w), dtype=np.float32)

        maps = PSM.compose_smart_pbr_maps(
            "painted_armor_olive",
            {"ao": ao, "curvature": curvature},
            wear=0.75,
            grime=0.0,
            seed=9,
        )
        top_m, primer_m, bare_m = PSM.compute_three_layer_wear_masks(
            maps["wear_mask"],
            primer_width=PSM.get_preset("painted_armor_olive")["primer_width"],
        )

        top_zone = top_m > 0.85
        primer_zone = primer_m > 0.55
        bare_zone = bare_m > 0.85
        self.assertGreater(int(top_zone.sum()), 200)
        self.assertGreater(int(primer_zone.sum()), 100)
        self.assertGreater(int(bare_zone.sum()), 200)

        # Layer 1 (Topcoat): olive paint (G > R, low metalness, matte-satin roughness ~0.48)
        top_rgb = maps["albedo"][top_zone].mean(axis=0)
        self.assertGreater(float(top_rgb[1]), float(top_rgb[0]))
        self.assertLess(float(maps["metalness"][top_zone].mean()), 0.15)

        # Layer 2 (Primer Halo): realistic muted zinc-oxide undercoat (lighter than olive topcoat,
        # warm-neutral not loud yellow mustard, low metalness, rougher than bare metal)
        pri_rgb = maps["albedo"][primer_zone].mean(axis=0)
        self.assertGreater(float(pri_rgb[0]), float(top_rgb[0]) + 0.10)
        self.assertGreater(float(pri_rgb[0]), float(pri_rgb[2]))
        self.assertLess(float(pri_rgb[0]) - float(pri_rgb[2]), 0.12, "Primer should be muted zinc-oxide, not loud mustard")
        self.assertLess(float(maps["metalness"][primer_zone].mean()), 0.35)
        self.assertGreater(float(maps["roughness"][primer_zone].mean()), float(maps["roughness"][bare_zone].mean()) + 0.15)

        # Verify custom caller primer_width widens the primer halo as requested
        _, primer_narrow, _ = PSM.compute_three_layer_wear_masks(maps["wear_mask"], primer_width=0.08)
        _, primer_wide, _ = PSM.compute_three_layer_wear_masks(maps["wear_mask"], primer_width=0.24)
        self.assertGreater(float(primer_wide.mean()), float(primer_narrow.mean()) * 1.6)

        # Layer 3 (Exposed Bare Metal): bright silver-steel (high metalness >= 0.85, low roughness ~0.24)
        self.assertGreaterEqual(float(maps["metalness"][bare_zone].mean()), 0.85)
        self.assertLess(float(maps["roughness"][bare_zone].mean()), 0.34)
        bare_rgb = maps["albedo"][bare_zone].mean(axis=0)
        self.assertGreater(float(bare_rgb.mean()), float(top_rgb.mean()) + 0.30)

        # Verify custom preset with primer_color also activates 3-layer stack
        custom = PSM.compose_smart_pbr_maps(
            {
                "base_preset": "tactical_polymer",
                "base_color": (0.12, 0.14, 0.20),
                "primer_color": (0.85, 0.25, 0.15),  # red oxide primer
                "wear_color": (0.78, 0.80, 0.82),
                "wear_metallic": 0.95,
                "wear_roughness": 0.22,
            },
            {"ao": ao, "curvature": curvature},
            wear=0.75,
            grime=0.0,
            seed=9,
        )
        _, p_custom, b_custom = PSM.compute_three_layer_wear_masks(custom["wear_mask"])
        c_pri_rgb = custom["albedo"][p_custom > 0.55].mean(axis=0)
        self.assertGreater(float(c_pri_rgb[0]), float(c_pri_rgb[2]) + 0.25)
        self.assertGreaterEqual(float(custom["metalness"][b_custom > 0.85].mean()), 0.85)

    def test_anisotropic_brushed_metal_and_organic_micro_grain(self):
        syn = _make_synthetic_channels(256)
        flat_channels = {"ao": np.ones((256, 256), np.float32), "curvature": np.full((256, 256), 0.5, np.float32)}

        # Brushed titanium along U should vary much more across Y (rows) than along X (cols)
        ti_u = PSM.compose_smart_pbr_maps("brushed_titanium", flat_channels, wear=0.0, grime=0.0, seed=5)
        dy_u = float(np.abs(np.diff(ti_u["roughness"], axis=0)).mean())
        dx_u = float(np.abs(np.diff(ti_u["roughness"], axis=1)).mean())
        self.assertGreater(dy_u, dx_u * 2.5, f"Expected U-brushed anisotropy (dy={dy_u:.4f} vs dx={dx_u:.4f})")

        # Brushed along V flips the anisotropy axis cleanly
        ti_v = PSM.compose_smart_pbr_maps(
            {"base_preset": "brushed_titanium", "brush_axis": "v"},
            flat_channels,
            wear=0.0,
            grime=0.0,
            seed=5,
        )
        dy_v = float(np.abs(np.diff(ti_v["roughness"], axis=0)).mean())
        dx_v = float(np.abs(np.diff(ti_v["roughness"], axis=1)).mean())
        self.assertGreater(dx_v, dy_v * 2.5, f"Expected V-brushed anisotropy (dx={dx_v:.4f} vs dy={dy_v:.4f})")

        # Worn leather pebble grain and walnut wood cathedral grain both produce real micro-roughness & normal detail
        leather = PSM.compose_smart_pbr_maps("worn_leather", flat_channels, wear=0.0, grime=0.0, seed=5)
        walnut = PSM.compose_smart_pbr_maps("varnished_walnut", flat_channels, wear=0.0, grime=0.0, seed=5)
        self.assertGreater(float(leather["roughness"].std()), 0.03)
        self.assertGreater(float(walnut["albedo"].std()), 0.015)

    def test_stamp_technical_decal_stencils_scales_chevrons_and_wear_chipping(self):
        h = w = 256
        # Left half clean (wear=0), right half heavily worn (wear=0.95)
        wear_mask = np.zeros((h, w), dtype=np.float32)
        wear_mask[:, w // 2 :] = 0.95
        base = {
            "albedo": np.full((h, w, 3), 0.15, dtype=np.float32),
            "roughness": np.full((h, w), 0.50, dtype=np.float32),
            "metalness": np.full((h, w), 0.10, dtype=np.float32),
            "normal": np.dstack([np.full((h, w), 0.5, np.float32), np.full((h, w), 0.5, np.float32), np.ones((h, w), np.float32)]),
            "ao": np.ones((h, w), dtype=np.float32),
            "wear_mask": wear_mask,
        }

        out = PSM.stamp_technical_decal(
            base,
            kind="serial_text",
            uv_box=(0.05, 0.72, 0.95, 0.94),
            text="OPT-042",
            color=(0.94, 0.92, 0.86),
            wear_chipping=0.85,
            engrave_depth=-0.45,
            opts={"frame": True},
        )
        out = PSM.stamp_technical_decal(
            out,
            kind="scale_ring",
            uv_box=(0.05, 0.48, 0.95, 0.66),
            color=(0.95, 0.95, 0.92),
            wear_chipping=0.0,
            opts={"mode": "linear", "major_ticks": 6, "minor_per_major": 4},
        )
        out = PSM.stamp_technical_decal(
            out,
            kind="hazard_chevrons",
            uv_box=(0.05, 0.24, 0.48, 0.42),
            color=(0.92, 0.72, 0.12),
            wear_chipping=0.0,
            opts={"stripes": 6},
        )
        out = PSM.stamp_technical_decal(
            out,
            kind="reticle",
            uv_box=(0.54, 0.04, 0.94, 0.44),
            color=(0.90, 0.95, 0.90),
            wear_chipping=0.0,
        )
        out = PSM.stamp_technical_decal(
            out,
            kind="warning_arrow",
            uv_box=(0.05, 0.04, 0.48, 0.20),
            color=(0.90, 0.24, 0.18),
            wear_chipping=0.0,
            opts={"direction": "right"},
        )

        self.assertIn("stencil_mask", out)
        # Check wear chipping on serial_text box: unworn left half retains much stronger stencil alpha than worn right half
        y0, y1, x0, x1 = PSM._uv_box_to_slices((0.05, 0.72, 0.95, 0.94), (h, w), uv_space=True)
        mid = (x0 + x1) // 2
        left_mean = float(out["stencil_mask"][y0:y1, x0:mid].mean())
        right_mean = float(out["stencil_mask"][y0:y1, mid:x1].mean())
        self.assertGreater(left_mean, 0.12)
        self.assertGreater(left_mean, right_mean * 2.5, f"Wear chipping failed: left={left_mean:.3f}, right={right_mean:.3f}")

        # Engraved serial text must perturb tangent normals inside its box
        n_box = out["normal"][y0:y1, x0:x1]
        tilt = np.hypot(n_box[..., 0] - 0.5, n_box[..., 1] - 0.5)
        self.assertGreater(float(tilt.max()), 0.10)

        # Each decal box must paint crisp non-zero stencil mask
        for box in ((0.05, 0.48, 0.95, 0.66), (0.05, 0.24, 0.48, 0.42), (0.54, 0.04, 0.94, 0.44), (0.05, 0.04, 0.48, 0.20)):
            by0, by1, bx0, bx1 = PSM._uv_box_to_slices(box, (h, w), uv_space=True)
            self.assertGreater(float(out["stencil_mask"][by0:by1, bx0:bx1].max()), 0.75)

    def test_sharp_edge_wear_locality_flat_regions_under_5_percent(self):
        syn = _make_synthetic_channels(256)
        channels = {k: syn[k] for k in ("ao", "curvature", "bent_normal", "normal")}
        flat_mask = (~syn["edge_band"]) & (~syn["groove"])

        # Default restrained factory-used wear/grime (wear=0.30, grime=0.25)
        maps = PSM.compose_smart_pbr_maps("painted_armor_olive", channels, seed=13)
        flat_wear = maps["wear_mask"][flat_mask]
        edge_wear = maps["wear_mask"][syn["edge_band"]]

        # Flat panel regions must stay strictly < 5% wear (both mean and fraction > 0.05)
        self.assertLess(float(flat_wear.mean()), 0.02)
        self.assertLess(float((flat_wear > 0.05).mean()), 0.05)
        # Sharp convex bevels still receive crisp localized wear
        self.assertGreater(float(edge_wear.mean()), 0.12)
        self.assertGreater(float(edge_wear.mean()), float(flat_wear.mean()) * 15.0)

        # Restrained defaults on preset config
        olive = PSM.get_preset("painted_armor_olive")
        self.assertAlmostEqual(float(olive["primer_width"]), 0.08, places=4)
        self.assertAlmostEqual(float(olive["primer_color"][0]), 0.38, places=3)
        self.assertAlmostEqual(float(olive["primer_color"][1]), 0.39, places=3)
        self.assertAlmostEqual(float(olive["primer_color"][2]), 0.34, places=3)

    def test_studio_presets_and_optical_glass_clean_aperture(self):
        syn = _make_synthetic_channels(128)
        channels = {k: syn[k] for k in ("ao", "curvature", "bent_normal", "normal")}
        flat_mask = (~syn["edge_band"]) & (~syn["groove"])

        # Optical glass & AR optical glass: spotless center aperture, zero upward dust, low roughness
        for gname, expected_ior in (("optical_glass", 1.52), ("ar_optical_glass", 1.20)):
            gcfg = PSM.get_preset(gname)
            self.assertEqual(float(gcfg["dust_up_strength"]), 0.0)
            self.assertEqual(float(gcfg["coat_weight"]), 1.0)
            self.assertAlmostEqual(float(gcfg["coat_roughness"]), 0.008, places=4)
            self.assertAlmostEqual(float(gcfg["ior"]), expected_ior, places=3)
            self.assertAlmostEqual(float(gcfg["thin_film_thickness"]), 380.0, places=2)
            self.assertAlmostEqual(float(gcfg["thin_film_ior"]), 1.38, places=3)

            gmaps = PSM.compose_smart_pbr_maps(gname, channels, wear=0.35, grime=0.35, seed=4)
            self.assertLess(float(gmaps["roughness"][flat_mask].mean()), 0.022, f"{gname} center aperture frosted!")

        # Satin chrome: bright silver metal, roughness ~0.20, zero blotches (very low roughness std)
        sc = PSM.compose_smart_pbr_maps("satin_chrome", channels, wear=0.30, grime=0.20, seed=5)
        self.assertGreater(float(sc["metalness"][flat_mask].mean()), 0.95)
        self.assertAlmostEqual(float(sc["roughness"][flat_mask].mean()), 0.20, delta=0.04)
        self.assertLess(float(sc["roughness"][flat_mask].std()), 0.03)

        # Vulcanite leatherette: dark charcoal dielectric with crisp Voronoi pebbled bump & ~0.52 roughness
        vl = PSM.compose_smart_pbr_maps("vulcanite_leatherette", channels, wear=0.20, grime=0.20, seed=5)
        self.assertLess(float(vl["metalness"][flat_mask].mean()), 0.02)
        self.assertLess(float(vl["albedo"][flat_mask].mean()), 0.10)
        self.assertAlmostEqual(float(vl["roughness"][flat_mask].mean()), 0.52, delta=0.06)
        n_tilt = np.hypot(vl["normal"][flat_mask, 0] - 0.5, vl["normal"][flat_mask, 1] - 0.5)
        self.assertGreater(float(n_tilt.max()), 0.12)

        # Matte anodized black: dark anodized CNC metal with bright aluminum edge catch
        mab = PSM.compose_smart_pbr_maps("matte_anodized_black", channels, wear=0.55, grime=0.20, seed=5)
        self.assertLess(float(mab["albedo"][flat_mask].mean()), 0.08)
        self.assertGreater(float(mab["albedo"][syn["edge_band"]].mean()), float(mab["albedo"][flat_mask].mean()) + 0.15)

        # Baked enamel cream: bright warm dial enamel with satin coat
        bec = PSM.compose_smart_pbr_maps("baked_enamel_cream", channels, wear=0.20, grime=0.20, seed=5)
        self.assertGreater(float(bec["albedo"][flat_mask].mean()), 0.72)
        self.assertLess(float(bec["metalness"][flat_mask].mean()), 0.05)

        # Honed dark basalt: matte dark volcanic stone, zero plastic shine
        basalt_cfg = PSM.get_preset("honed_dark_basalt")
        self.assertEqual(float(basalt_cfg["coat_weight"]), 0.0)
        self.assertLessEqual(float(basalt_cfg["specular_ior_level"]), 0.30)
        basalt = PSM.compose_smart_pbr_maps("honed_dark_basalt", channels, wear=0.20, grime=0.20, seed=5)
        self.assertGreater(float(basalt["roughness"][flat_mask].mean()), 0.72)
        self.assertLess(float(basalt["metalness"][flat_mask].mean()), 0.02)

    def test_eight_new_organic_and_architectural_presets_and_grains(self):
        syn = _make_synthetic_channels(128)
        channels = {k: syn[k] for k in ("ao", "curvature", "bent_normal", "normal")}
        flat_mask = (~syn["edge_band"]) & (~syn["groove"])

        # 1. weathered_oak: matte timber (roughness ~0.68, metallic 0, wood cathedral grain, silvered edge wear)
        oak_cfg = PSM.get_preset("weathered_oak")
        self.assertAlmostEqual(float(oak_cfg["roughness"]), 0.68, places=2)
        self.assertEqual(float(oak_cfg["metallic"]), 0.0)
        self.assertEqual(oak_cfg["grain_type"], "wood")
        oak = PSM.compose_smart_pbr_maps("weathered_oak", channels, wear=0.55, grime=0.35, seed=3)
        self.assertGreater(float(oak["albedo"][syn["edge_band"]].mean()), float(oak["albedo"][flat_mask].mean()) + 0.04)
        self.assertLess(float(oak["albedo"][syn["groove"]].mean()), float(oak["albedo"][flat_mask].mean()) - 0.05)

        # 2. carved_limestone: stone micro-grain, roughness 0.78, subtle green-olive cavity moss patina
        lime_cfg = PSM.get_preset("carved_limestone")
        self.assertAlmostEqual(float(lime_cfg["roughness"]), 0.78, places=2)
        self.assertEqual(float(lime_cfg["metallic"]), 0.0)
        self.assertEqual(lime_cfg["grain_type"], "stone")
        lime = PSM.compose_smart_pbr_maps("carved_limestone", channels, wear=0.35, grime=0.55, seed=3)
        groove_rgb = lime["albedo"][syn["groove"]].mean(axis=0)
        self.assertGreater(float(groove_rgb[1]), float(groove_rgb[2]) + 0.02, "Expected green-olive moss cavity patina")
        self.assertGreater(float(lime["roughness"][flat_mask].mean()), 0.70)

        # 3. glazed_ceramic: glossy clearcoat (roughness 0.14, coat_weight 0.85) + matte terracotta edge chips
        cer_cfg = PSM.get_preset("glazed_ceramic")
        self.assertAlmostEqual(float(cer_cfg["roughness"]), 0.14, places=2)
        self.assertAlmostEqual(float(cer_cfg["coat_weight"]), 0.85, places=2)
        cer = PSM.compose_smart_pbr_maps("glazed_ceramic", channels, wear=0.75, grime=0.10, seed=3)
        self.assertLess(float(cer["roughness"][flat_mask].mean()), 0.22)
        self.assertGreater(float(cer["roughness"][syn["edge_band"]].mean()), float(cer["roughness"][flat_mask].mean()) + 0.20)
        edge_rgb = cer["albedo"][syn["edge_band"]].mean(axis=0)
        self.assertGreater(float(edge_rgb[0]), float(edge_rgb[2]) + 0.08, "Expected warm terracotta chip underlayer")

        # 4. waxed_canvas: woven cross-hatch micro-grain, matte roughness 0.82
        can_cfg = PSM.get_preset("waxed_canvas")
        self.assertEqual(can_cfg["grain_type"], "weave")
        self.assertAlmostEqual(float(can_cfg["roughness"]), 0.82, places=2)
        weave_g = PSM._woven_fabric_grain((128, 128), seed=7, base_freq=32)
        self.assertEqual(weave_g.shape, (128, 128))
        self.assertGreater(float(weave_g.std()), 0.12)
        can = PSM.compose_smart_pbr_maps("waxed_canvas", channels, wear=0.40, grime=0.30, seed=3)
        self.assertGreater(float(can["roughness"][flat_mask].mean()), 0.74)

        # 5. wrought_iron_rust: forged dark iron (metallic 0.86, roughness 0.50) + rust-oxide crevice accents
        iron_cfg = PSM.get_preset("wrought_iron_rust")
        self.assertAlmostEqual(float(iron_cfg["metallic"]), 0.86, places=2)
        self.assertAlmostEqual(float(iron_cfg["roughness"]), 0.50, places=2)
        iron = PSM.compose_smart_pbr_maps("wrought_iron_rust", channels, wear=0.45, grime=0.60, seed=3)
        iron_groove_rgb = iron["albedo"][syn["groove"]].mean(axis=0)
        self.assertGreater(float(iron_groove_rgb[0]), float(iron_groove_rgb[2]) + 0.08, "Expected warm rust-oxide crevice tint")

        # 6. amber_apothecary_glass: transmission 0.90, roughness 0.02, IOR 1.52, warm amber tint
        amb_cfg = PSM.get_preset("amber_apothecary_glass")
        self.assertAlmostEqual(float(amb_cfg["transmission"]), 0.90, places=2)
        self.assertAlmostEqual(float(amb_cfg["roughness"]), 0.02, places=3)
        self.assertAlmostEqual(float(amb_cfg["ior"]), 1.52, places=2)
        amb = PSM.compose_smart_pbr_maps("amber_apothecary_glass", channels, wear=0.30, grime=0.30, seed=3)
        self.assertLess(float(amb["roughness"][flat_mask].mean()), 0.04)
        amb_flat = amb["albedo"][flat_mask].mean(axis=0)
        self.assertGreater(float(amb_flat[0]), float(amb_flat[2]) + 0.35)

        # 7. industrial_yellow_enamel: base_color (0.82, 0.60, 0.07), coat_weight 0.35, 3-layer primer+steel chips
        yel_cfg = PSM.get_preset("industrial_yellow_enamel")
        self.assertAlmostEqual(float(yel_cfg["base_color"][0]), 0.82, places=2)
        self.assertAlmostEqual(float(yel_cfg["base_color"][1]), 0.60, places=2)
        self.assertAlmostEqual(float(yel_cfg["base_color"][2]), 0.07, places=2)
        self.assertAlmostEqual(float(yel_cfg["coat_weight"]), 0.35, places=2)
        self.assertIsNotNone(yel_cfg.get("primer_color"))
        yel = PSM.compose_smart_pbr_maps("industrial_yellow_enamel", channels, wear=0.70, grime=0.25, seed=3)
        self.assertGreater(float(yel["metalness"][syn["edge_band"]].mean()), float(yel["metalness"][flat_mask].mean()) + 0.25)

        # 8. polished_blade_steel: metallic 0.98, roughness 0.16, longitudinal directional polish
        blade_cfg = PSM.get_preset("polished_blade_steel")
        self.assertAlmostEqual(float(blade_cfg["metallic"]), 0.98, places=2)
        self.assertAlmostEqual(float(blade_cfg["roughness"]), 0.16, places=2)
        blade = PSM.compose_smart_pbr_maps("polished_blade_steel", channels, wear=0.45, grime=0.15, seed=3)
        self.assertGreater(float(blade["metalness"][flat_mask].mean()), 0.94)
        self.assertLess(float(blade["roughness"][flat_mask].mean()), 0.22)

    def test_analytic_sdf_vector_font_smoothness_coverage_and_kerning(self):
        # 1. Exact analytic SDF primitive sanity checks
        gx = np.array([[0.0, 0.5, 1.0, 2.0]], dtype=np.float32)
        gy = np.array([[0.0, 0.0, 0.0, 0.0]], dtype=np.float32)
        d_seg = PSM._sdf_segment_2d(gx, gy, 0.0, 0.0, 1.0, 0.0)
        np.testing.assert_allclose(d_seg, [[0.0, 0.0, 0.0, 1.0]], atol=1e-5)

        # Full-circle and partial-arc SDF checks
        d_circ = PSM._sdf_arc_2d(np.array([[1.0, 0.0, 2.0]], dtype=np.float32), np.zeros((1, 3), dtype=np.float32), 0.0, 0.0, 1.0, 0.0, 360.0)
        np.testing.assert_allclose(d_circ, [[0.0, 1.0, 1.0]], atol=1e-5)
        # Upper semicircle (180..360 deg): top (0, -1) is on arc (d=0), bottom (0, +1) is sqrt(2) from endpoints (+-1, 0)
        d_semi = PSM._sdf_arc_2d(np.array([[0.0, 0.0]], dtype=np.float32), np.array([[-1.0, 1.0]], dtype=np.float32), 0.0, 0.0, 1.0, 180.0, 360.0)
        np.testing.assert_allclose(d_semi, [[0.0, np.sqrt(2.0)]], atol=1e-4)

        # 2. Full required glyph coverage (A-Z, a-z, 0-9, technical symbols)
        all_chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-/.:+_()%°±×µΩ"
        for ch in all_chars:
            mask = PSM._rasterize_stencil_text(ch, 48, 48, padding=0.14)
            self.assertEqual(mask.shape, (48, 48))
            self.assertEqual(mask.dtype, np.float32)
            self.assertGreater(float(mask.max()), 0.90, f"Glyph {ch!r} failed to render solid ink")
            aa_px = int(((mask > 0.05) & (mask < 0.95)).sum())
            self.assertGreater(aa_px, 4, f"Glyph {ch!r} lacked smooth analytic anti-aliasing")

        # 3. Zero 5x7 staircasing at macro zoom: diagonal '/' centroid must follow a smooth sub-pixel line (RMS < 0.35 px)
        slash = PSM._rasterize_stencil_text("/", 160, 120, padding=0.14)
        rows = []
        xs_c = []
        x_idx = np.arange(slash.shape[1], dtype=np.float64)
        for r in range(34, 126):
            row = slash[r].astype(np.float64)
            s_w = row.sum()
            if s_w > 2.0:
                rows.append(float(r))
                xs_c.append(float((row * x_idx).sum() / s_w))
        self.assertGreater(len(rows), 70)
        coeffs = np.polyfit(np.array(rows), np.array(xs_c), 1)
        fit = np.polyval(coeffs, np.array(rows))
        rms_err = float(np.sqrt(np.mean((np.array(xs_c) - fit) ** 2)))
        self.assertLess(rms_err, 0.25, f"Diagonal '/' showed staircase jitter (RMS={rms_err:.3f}px)")

        # Verify smooth circular curve on 'O' has rich fractional AA edge transition
        o_mask = PSM._rasterize_stencil_text("O", 128, 128, padding=0.14)
        o_aa = int(((o_mask > 0.05) & (o_mask < 0.95)).sum())
        self.assertGreater(o_aa, 120)

        # 4. Proportional widths: "IIIII" ink bbox is strictly narrower than "WWWWW"
        m_i = PSM._rasterize_stencil_text("IIIII", 64, 320, padding=0.14)
        m_w = PSM._rasterize_stencil_text("WWWWW", 64, 320, padding=0.14)
        w_i = int((m_i > 0.5).any(axis=0).sum())
        w_w = int((m_w > 0.5).any(axis=0).sum())
        self.assertLess(w_i, w_w * 0.65, f"Expected proportional width: IIIII={w_i}px vs WWWWW={w_w}px")

        # 5. Optional TTF fast-path cleanly falls back to SDF if ttf_path does not exist
        m_fb = PSM._rasterize_stencil_text("PG-160", 64, 220, opts={"use_ttf": True, "ttf_path": "/nonexistent_font_xyz.ttf"})
        self.assertGreater(float(m_fb.max()), 0.90)

    def test_scale_ring_circular_dial_opts_and_270_degree_sweep(self):
        # make.py passes opts={"circular": True, "arc_deg": 270.0, "start_deg": 135.0, ...}
        opts_bool = {"circular": True, "major_ticks": 12, "minor_per_major": 4, "arc_deg": 270.0, "start_deg": 135.0}
        opts_mode = {"mode": "circular", "major_ticks": 12, "minor_per_major": 4, "arc_deg": 270.0, "start_deg": 135.0}
        dial_bool = PSM._rasterize_scale_ring(256, 256, opts_bool)
        dial_mode = PSM._rasterize_scale_ring(256, 256, opts_mode)

        # Both circular=True and mode="circular" must produce identical 270-deg dials
        np.testing.assert_allclose(dial_bool, dial_mode, atol=1e-6)

        # Center hub must stay empty (not a linear bar running across center)
        self.assertLess(float(dial_bool[100:156, 100:156].max()), 0.01)

        # Top (12 o'clock), Left (9 o'clock), Right (3 o'clock) must have crisp ticks/ring
        self.assertGreater(float(dial_bool[4:48, 112:144].max()), 0.85)
        self.assertGreater(float(dial_bool[112:144, 4:48].max()), 0.85)
        self.assertGreater(float(dial_bool[112:144, 208:252].max()), 0.85)

        # Bottom opening gap (6 o'clock, outside 135..405 deg sweep) must remain clean & empty!
        self.assertLess(float(dial_bool[212:254, 108:148].max()), 0.01)

        # Full 360-deg dial DOES draw ticks at 6 o'clock
        dial_360 = PSM._rasterize_scale_ring(256, 256, {"circular": True, "major_ticks": 12, "minor_per_major": 4, "arc_deg": 360.0})
        self.assertGreater(float(dial_360[212:254, 108:148].max()), 0.85)

        # bezel_ring=False omits the outer bezel arc while keeping radial ticks
        dial_no_ring = PSM._rasterize_scale_ring(256, 256, {**opts_bool, "bezel_ring": False})
        self.assertGreater(float(dial_no_ring.max()), 0.85)
        self.assertLess(float(dial_no_ring.mean()), float(dial_bool.mean()))

    def test_v7_five_new_presets_and_domain_warped_stone_periodicity_reduction(self):
        syn = _make_synthetic_channels(256)
        channels = {k: syn[k] for k in ("ao", "curvature", "bent_normal", "normal")}
        flat_mask = (~syn["edge_band"]) & (~syn["groove"])

        # 1. Domain-warped _stone_mineral_grain eliminates uniform horizontal ashlar striping
        stone_g = PSM._stone_mineral_grain((256, 256), seed=911, base_freq=40)
        self.assertEqual(stone_g.shape, (256, 256))
        self.assertEqual(stone_g.dtype, np.float32)
        self.assertGreater(float(stone_g.std()), 0.08, "Stone grain lost micro-relief contrast")
        # Compare horizontal row-mean energy ratio against an unwarped horizontal-stripe baseline
        unwarped_stripe = PSM._tileable_fbm_noise((256, 256), seed=911, octaves=((18, 4, 0.70), (36, 12, 0.30)))
        stripe_ratio_old = float(unwarped_stripe.mean(axis=1).std() / max(float(unwarped_stripe.std()), 1e-6))
        stripe_ratio_new = float(stone_g.mean(axis=1).std() / max(float(stone_g.std()), 1e-6))
        self.assertLess(
            stripe_ratio_new,
            stripe_ratio_old * 0.55,
            f"Domain-warped stone still too horizontally striped: new={stripe_ratio_new:.3f} vs old={stripe_ratio_old:.3f}",
        )
        self.assertLess(stripe_ratio_new, 0.16)

        # 2. sand_cast_iron: roughness=0.72, metallic=0.82, porous matte foundry cast grain
        sci_cfg = PSM.get_preset("sand_cast_iron")
        self.assertAlmostEqual(float(sci_cfg["roughness"]), 0.72, places=2)
        self.assertAlmostEqual(float(sci_cfg["metallic"]), 0.82, places=2)
        self.assertEqual(sci_cfg["grain_type"], "cast_iron")
        sci = PSM.compose_smart_pbr_maps("sand_cast_iron", channels, wear=0.45, grime=0.35, seed=7)
        self.assertGreater(float(sci["roughness"][flat_mask].mean()), 0.65)
        self.assertGreater(float(sci["metalness"][flat_mask].mean()), 0.72)

        # 3. urushi_lacquer_armor: deep dark semi-gloss lacquer roughness=0.24 + worn brass edge reveal
        uru_cfg = PSM.get_preset("urushi_lacquer_armor")
        self.assertAlmostEqual(float(uru_cfg["roughness"]), 0.24, places=2)
        self.assertGreaterEqual(float(uru_cfg["coat_weight"]), 0.75)
        uru = PSM.compose_smart_pbr_maps("urushi_lacquer_armor", channels, wear=0.70, grime=0.15, seed=7)
        self.assertLess(float(uru["albedo"][flat_mask].mean()), 0.08)
        self.assertLess(float(uru["roughness"][flat_mask].mean()), 0.30)
        # Worn convex edge reveals metallic brass (higher metalness & warm R > B)
        self.assertGreater(float(uru["metalness"][syn["edge_band"]].mean()), float(uru["metalness"][flat_mask].mean()) + 0.25)
        edge_rgb = uru["albedo"][syn["edge_band"]].mean(axis=0)
        self.assertGreater(float(edge_rgb[0]), float(edge_rgb[2]) + 0.15)

        # 4. flaky_pine_bark: deep vertical fissured bark + warm amber crevices + olive lichen dust
        bark_cfg = PSM.get_preset("flaky_pine_bark")
        self.assertEqual(bark_cfg["grain_type"], "pine_bark")
        self.assertEqual(float(bark_cfg["metallic"]), 0.0)
        self.assertGreaterEqual(float(bark_cfg["roughness"]), 0.80)
        bark_g = PSM._pine_bark_grain((256, 256), seed=19, base_freq=32, axis="v")
        # Vertical fissures vary more across X (columns) than along Y (rows)
        dx_b = float(np.abs(np.diff(bark_g, axis=1)).mean())
        dy_b = float(np.abs(np.diff(bark_g, axis=0)).mean())
        self.assertGreater(dx_b, dy_b * 1.4, f"Expected vertical pine bark fissures (dx={dx_b:.4f} vs dy={dy_b:.4f})")
        bark = PSM.compose_smart_pbr_maps("flaky_pine_bark", channels, wear=0.35, grime=0.55, seed=7)
        # Warm amber crevices (R > B)
        bark_grv = bark["albedo"][syn["groove"]].mean(axis=0)
        self.assertGreater(float(bark_grv[0]), float(bark_grv[2]) + 0.08)

        # 5. chiseled_ashlar_stone: domain-warped dressed limestone + mortar dust
        ash_cfg = PSM.get_preset("chiseled_ashlar_stone")
        self.assertEqual(ash_cfg["grain_type"], "stone")
        self.assertEqual(float(ash_cfg["metallic"]), 0.0)
        self.assertGreaterEqual(float(ash_cfg["roughness"]), 0.78)
        ash = PSM.compose_smart_pbr_maps("chiseled_ashlar_stone", channels, wear=0.35, grime=0.40, seed=7)
        self.assertGreater(float(ash["roughness"][flat_mask].mean()), 0.72)

        # 6. woven_silk_odoshi: high-frequency diagonal silk twill cord texture
        silk_cfg = PSM.get_preset("woven_silk_odoshi")
        self.assertEqual(silk_cfg["grain_type"], "silk_twill")
        silk_g = PSM._silk_twill_grain((256, 256), seed=13, base_freq=64)
        self.assertGreater(float(silk_g.std()), 0.14)
        silk = PSM.compose_smart_pbr_maps("woven_silk_odoshi", channels, wear=0.30, grime=0.25, seed=7)
        # Deep indigo silk cord (B > R) with lustrous silk sheen roughness ~0.44
        silk_flat = silk["albedo"][flat_mask].mean(axis=0)
        self.assertGreater(float(silk_flat[2]), float(silk_flat[0]) + 0.08)
        self.assertAlmostEqual(float(silk["roughness"][flat_mask].mean()), 0.44, delta=0.10)


class TestPbrSmartMaterialsBlender(unittest.TestCase):
    def test_blender_apply_smart_material_procedural_and_baked(self):
        if not os.path.isfile(BLENDER):
            self.skipTest(f"Blender binary not found at {BLENDER}")

        with tempfile.TemporaryDirectory() as tmp:
            # Save a composed texture set to verify Mode 1 (baked_paths) alongside Mode 3 (live procedural)
            syn = _make_synthetic_channels(64)
            maps = PSM.compose_smart_pbr_maps(
                "painted_armor_olive",
                {k: syn[k] for k in ("ao", "curvature", "bent_normal", "normal")},
                wear=0.60,
                grime=0.35,
            )
            saved = PSM.save_smart_pbr_set(maps, tmp, "PlateBaked", engine="godot4")
            baked_paths = saved["files"]

            snippet = f"""
import json, os, sys
import bpy, bmesh
import numpy as np

sys.path.insert(0, {BLENDER_DIR!r})
import pbr_smart_materials as PSM

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene

# Build a beveled cube for procedural Cycles live smart shader
bpy.ops.mesh.primitive_cube_add(size=0.25, location=(0, 0, 0))
obj_proc = bpy.context.active_object
obj_proc.name = "ProcPlate"
bev = obj_proc.modifiers.new("Bevel", "BEVEL")
bev.width = 0.015
bev.segments = 2
bev.use_clamp_overlap = True
bpy.ops.object.modifier_apply(modifier=bev.name)

mat_proc = PSM.apply_smart_material(obj_proc, "painted_armor_olive", wear=0.60, grime=0.40)
node_types_proc = sorted({{n.type for n in mat_proc.node_tree.nodes}})

# Build second cube using baked_paths (Mode 1)
bpy.ops.mesh.primitive_cube_add(size=0.25, location=(0.35, 0, 0))
obj_baked = bpy.context.active_object
obj_baked.name = "BakedPlate"
mat_baked = PSM.apply_smart_material(obj_baked, "painted_armor_olive", baked_paths={baked_paths!r})
node_types_baked = sorted({{n.type for n in mat_baked.node_tree.nodes}})

# Verify all 29 presets build without error in Blender 5.2
all_presets_ok = True
for pname in PSM.list_presets():
    m = PSM.apply_smart_material(None, pname, wear=0.30, grime=0.25)
    if not m.use_nodes or not any(n.type == "BSDF_PRINCIPLED" for n in m.node_tree.nodes):
        all_presets_ok = False

# Inspect tightened Bevel/Pointiness/Voronoi parameters on mat_proc
bevel_nodes = [n for n in mat_proc.node_tree.nodes if n.type == "BEVEL"]
bevel_radius = float(bevel_nodes[0].inputs["Radius"].default_value) if bevel_nodes else -1.0
map_ranges = [n for n in mat_proc.node_tree.nodes if n.type == "MAP_RANGE"]
inv_dot_from_min = next((float(n.inputs["From Min"].default_value) for n in map_ranges if abs(float(n.inputs["From Min"].default_value) - 0.91) < 1e-4), -1.0)
pt_from_min = next((float(n.inputs["From Min"].default_value) for n in map_ranges if abs(float(n.inputs["From Min"].default_value) - 0.548) < 1e-4), -1.0)
has_voronoi_chip = any(n.type == "TEX_VORONOI" for n in mat_proc.node_tree.nodes)

# Verify optical_glass + ar_optical_glass Thin Film AR sockets & apply_optical_baffle_material
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.04, location=(-0.30, 0, 0))
lens_obj = bpy.context.active_object
lens_obj.name = "LensMeniscus"
mat_ar = PSM.apply_smart_material(lens_obj, "ar_optical_glass", wear=0.30, grime=0.25)
ar_bsdf = next(n for n in mat_ar.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
ar_thin_film = float(ar_bsdf.inputs["Thin Film Thickness"].default_value) if "Thin Film Thickness" in ar_bsdf.inputs else -1.0
ar_thin_ior = float(ar_bsdf.inputs["Thin Film IOR"].default_value) if "Thin Film IOR" in ar_bsdf.inputs else -1.0
ar_coat = float(ar_bsdf.inputs["Coat Weight"].default_value) if "Coat Weight" in ar_bsdf.inputs else -1.0
ar_ior = float(ar_bsdf.inputs["IOR"].default_value) if "IOR" in ar_bsdf.inputs else -1.0
ar_node_types = sorted({{n.type for n in mat_ar.node_tree.nodes}})

# Verify build_gradient_emissive_material (LayerWeight Facing falloff)
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.03, location=(-0.18, 0, 0.14))
lantern_obj = bpy.context.active_object
lantern_obj.name = "LanternCore"
mat_em = PSM.build_gradient_emissive_material("LanternGlow", core_rgb=(1.0, 0.85, 0.55), edge_rgb=(0.95, 0.38, 0.08), strength=7.5, obj=lantern_obj)
em_node_types = sorted({{n.type for n in mat_em.node_tree.nodes}})

# Verify apply_per_island_material_jitter + apply_smart_pbr_material Col_BlockJitter integration
import trim_atlas_baker as TAB
bm_wall = bmesh.new()
for bi in range(4):
    res_b = bmesh.ops.create_cube(bm_wall, size=0.06)
    bmesh.ops.translate(bm_wall, verts=res_b["verts"], vec=(bi * 0.07 - 0.10, 0.30, 0.0))
me_wall = bpy.data.meshes.new("AshlarBlocks")
bm_wall.to_mesh(me_wall)
bm_wall.free()
wall_obj = bpy.data.objects.new("AshlarBlocks", me_wall)
sc.collection.objects.link(wall_obj)
jitter_rep = TAB.apply_per_island_material_jitter(wall_obj, value_jitter=0.06, hue_jitter=0.02, rough_jitter=0.05, seed=42)
jitter_rep_2 = TAB.apply_per_island_material_jitter(wall_obj, value_jitter=0.06, hue_jitter=0.02, rough_jitter=0.05, seed=42)
mat_ashlar = PSM.apply_smart_pbr_material(wall_obj, "chiseled_ashlar_stone", wear=0.30, grime=0.25)
ashlar_has_jitter_node = any(n.type == "ATTRIBUTE" and n.attribute_name == "Col_BlockJitter" for n in mat_ashlar.node_tree.nodes)
col_attr = wall_obj.data.color_attributes.get("Col_BlockJitter")
jitter_buf = np.empty(len(wall_obj.data.loops) * 4, dtype=np.float32)
col_attr.data.foreach_get("color", jitter_buf)
jitter_rgba = jitter_buf.reshape(-1, 4)
jitter_unique_r = len({{round(float(v), 5) for v in jitter_rgba[:, 0]}})

bpy.ops.mesh.primitive_cylinder_add(radius=0.05, depth=0.08, location=(-0.45, 0, 0))
baffle_obj = bpy.context.active_object
baffle_obj.name = "LensBaffle"
mat_baffle = PSM.apply_optical_baffle_material(baffle_obj)
baf_bsdf = next(n for n in mat_baffle.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
baf_col = float(baf_bsdf.inputs["Base Color"].default_value[0])
baf_rough = float(baf_bsdf.inputs["Roughness"].default_value)
baf_spec = float(baf_bsdf.inputs["Specular IOR Level"].default_value) if "Specular IOR Level" in baf_bsdf.inputs else float(baf_bsdf.inputs["Specular"].default_value)

# Verify brush_mode routing: turned lens cylinder -> radial_lathe, UV cube -> uv, explicit triplanar -> triplanar
bpy.ops.mesh.primitive_cylinder_add(radius=0.04, depth=0.10, location=(0.65, 0, 0))
cyl_obj = bpy.context.active_object
cyl_obj.name = "LensBarrel"
mat_lathe = PSM.apply_smart_material(cyl_obj, "brushed_titanium", brush_mode="auto")
lathe_mode = str(mat_lathe.get("pbr_brush_mode", ""))
lathe_has_atan2 = any(n.type == "MATH" and n.operation == "ARCTAN2" for n in mat_lathe.node_tree.nodes)

mat_uv = PSM.apply_smart_material(obj_proc, "vulcanite_leatherette", brush_mode="uv")
uv_mode = str(mat_uv.get("pbr_brush_mode", ""))
mat_tp = PSM.apply_smart_material(obj_proc, "brushed_titanium", brush_mode="triplanar")
tp_mode = str(mat_tp.get("pbr_brush_mode", ""))
# Restore mat_proc onto obj_proc for render check
obj_proc.data.materials.clear()
obj_proc.data.materials.append(mat_proc)

# Fast 64x64 Cycles render check to verify valid shading output
cam_d = bpy.data.cameras.new("Cam")
cam = bpy.data.objects.new("Cam", cam_d)
sc.collection.objects.link(cam)
cam.location = (0.18, -0.65, 0.35)
from mathutils import Vector
cam.rotation_euler = (Vector((0.18, 0.0, 0.0)) - cam.location).to_track_quat("-Z", "Y").to_euler()
sc.camera = cam

ld = bpy.data.lights.new("Sun", "SUN")
ld.energy = 3.0
lo = bpy.data.objects.new("Sun", ld)
sc.collection.objects.link(lo)
lo.rotation_euler = (0.7, 0.2, 0.5)

sc.render.engine = "CYCLES"
sc.cycles.device = "CPU"
sc.cycles.samples = 4
sc.cycles.use_denoising = False
sc.render.resolution_x = 64
sc.render.resolution_y = 64
out_png = os.path.join({tmp!r}, "render_check.png")
sc.render.filepath = out_png
bpy.ops.render.render(write_still=True)

img = bpy.data.images.load(out_png)
px = np.empty(64 * 64 * 4, dtype=np.float32)
img.pixels.foreach_get(px)
rgb = px.reshape(64, 64, 4)[..., :3]

res = {{
    "proc_assigned": obj_proc.data.materials[0].name == mat_proc.name,
    "baked_assigned": obj_baked.data.materials[0].name == mat_baked.name,
    "node_types_proc": node_types_proc,
    "node_types_baked": node_types_baked,
    "all_presets_ok": all_presets_ok,
    "preset_count": len(PSM.list_presets()),
    "bevel_radius": round(bevel_radius, 6),
    "inv_dot_from_min": inv_dot_from_min,
    "pt_from_min": pt_from_min,
    "has_voronoi_chip": has_voronoi_chip,
    "ar_thin_film": ar_thin_film,
    "ar_thin_ior": ar_thin_ior,
    "ar_coat": ar_coat,
    "ar_ior": round(ar_ior, 4),
    "ar_node_types": ar_node_types,
    "em_node_types": em_node_types,
    "em_assigned": lantern_obj.data.materials[0].name == mat_em.name,
    "jitter_rep": jitter_rep,
    "jitter_deterministic": jitter_rep["val_mult_range"] == jitter_rep_2["val_mult_range"],
    "jitter_unique_r": jitter_unique_r,
    "ashlar_has_jitter_node": ashlar_has_jitter_node,
    "ashlar_has_block_jitter_flag": bool(mat_ashlar.get("has_block_jitter", False)),
    "baffle_assigned": baffle_obj.data.materials[0].name == mat_baffle.name,
    "baf_col": round(baf_col, 4),
    "baf_rough": round(baf_rough, 4),
    "baf_spec": round(baf_spec, 4),
    "lathe_mode": lathe_mode,
    "lathe_has_atan2": lathe_has_atan2,
    "uv_mode": uv_mode,
    "tp_mode": tp_mode,
    "render_exists": os.path.isfile(out_png),
    "render_mean": round(float(rgb.mean()), 4),
    "render_std": round(float(rgb.std()), 4),
}}
print("JSON_RESULT:" + json.dumps(res))
"""
            res = _run_blender_snippet(snippet, timeout=120)
            self.assertTrue(res["proc_assigned"])
            self.assertTrue(res["baked_assigned"])
            self.assertTrue(res["all_presets_ok"])
            self.assertEqual(res["preset_count"], 29)
            self.assertIn("BSDF_PRINCIPLED", res["node_types_proc"])
            self.assertIn("AMBIENT_OCCLUSION", res["node_types_proc"])
            self.assertIn("BEVEL", res["node_types_proc"])
            self.assertIn("BUMP", res["node_types_proc"])
            self.assertIn("TEX_VORONOI", res["node_types_proc"])
            self.assertIn("TEX_IMAGE", res["node_types_baked"])
            self.assertIn("NORMAL_MAP", res["node_types_baked"])
            self.assertGreaterEqual(res["bevel_radius"], 0.0004)
            self.assertLessEqual(res["bevel_radius"], 0.0025)
            self.assertAlmostEqual(res["inv_dot_from_min"], 0.91, places=3)
            self.assertAlmostEqual(res["pt_from_min"], 0.548, places=3)
            self.assertTrue(res["has_voronoi_chip"])
            self.assertAlmostEqual(res["ar_thin_film"], 380.0, places=1)
            self.assertAlmostEqual(res["ar_thin_ior"], 1.38, places=2)
            self.assertAlmostEqual(res["ar_coat"], 1.0, places=2)
            self.assertAlmostEqual(res["ar_ior"], 1.20, places=2)
            self.assertIn("LAYER_WEIGHT", res["ar_node_types"])
            self.assertIn("LIGHT_PATH", res["ar_node_types"])
            self.assertIn("BSDF_TRANSPARENT", res["ar_node_types"])
            self.assertIn("BSDF_GLOSSY", res["ar_node_types"])
            self.assertTrue(res["em_assigned"])
            self.assertIn("LAYER_WEIGHT", res["em_node_types"])
            self.assertIn("EMISSION", res["em_node_types"])
            self.assertTrue(res["jitter_rep"]["ok"])
            self.assertEqual(res["jitter_rep"]["island_count"], 4)
            self.assertEqual(res["jitter_rep"]["domain"], "CORNER")
            self.assertTrue(res["jitter_deterministic"])
            self.assertEqual(res["jitter_unique_r"], 4)
            self.assertTrue(res["ashlar_has_jitter_node"])
            self.assertTrue(res["ashlar_has_block_jitter_flag"])
            self.assertTrue(res["baffle_assigned"])
            self.assertAlmostEqual(res["baf_col"], 0.012, places=3)
            self.assertAlmostEqual(res["baf_rough"], 0.94, places=2)
            self.assertAlmostEqual(res["baf_spec"], 0.08, places=2)
            self.assertEqual(res["lathe_mode"], "radial_lathe")
            self.assertTrue(res["lathe_has_atan2"])
            self.assertEqual(res["uv_mode"], "uv")
            self.assertEqual(res["tp_mode"], "triplanar")
            self.assertTrue(res["render_exists"])
            self.assertGreater(res["render_mean"], 0.02)
            self.assertGreater(res["render_std"], 0.01)

    def test_blender_rbx_lookdev_setup_studio_hdri_rig_and_agx(self):
        if not os.path.isfile(BLENDER):
            self.skipTest(f"Blender binary not found at {BLENDER}")

        with tempfile.TemporaryDirectory() as tmp:
            snippet = f"""
import json, os, sys
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, {BLENDER_DIR!r})
import rbx_lookdev as LD
import pbr_smart_materials as PSM

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
sc.cycles.device = "CPU"
sc.cycles.samples = 4
sc.cycles.use_denoising = False
sc.render.resolution_x = 64
sc.render.resolution_y = 64

# Test all 3 studio presets + procedural fallback
preset_reports = {{}}
for pname in ("studio_hdri", "forest_hdri", "dark_showcase"):
    info = LD.setup_studio_hdri_rig(sc, preset=pname, exposure=0.1, bg_strength=1.0, turntable_floor=True, floor_z=0.0)
    w_types = sorted({{n.type for n in sc.world.node_tree.nodes}})
    preset_reports[pname] = {{
        "info": info,
        "world_node_types": w_types,
        "has_floor": info["floor"] in bpy.data.objects,
    }}

proc_info = LD.setup_studio_hdri_rig(sc, preset="studio_hdri", force_procedural=True, turntable_floor=False)
proc_types = sorted({{n.type for n in sc.world.node_tree.nodes}})

# Final render under dark_showcase with a beveled sphere
final_info = LD.setup_studio_hdri_rig(sc, preset="dark_showcase", exposure=0.0, bg_strength=1.0, turntable_floor=True, floor_z=0.0)
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.14, location=(0.0, 0.0, 0.14))
sph = bpy.context.active_object
PSM.apply_smart_material(sph, "brushed_titanium", wear=0.45, grime=0.25)

cam_d = bpy.data.cameras.new("Cam")
cam = bpy.data.objects.new("Cam", cam_d)
sc.collection.objects.link(cam)
cam.location = (0.45, -0.55, 0.34)
cam.rotation_euler = (Vector((0.0, 0.0, 0.14)) - cam.location).to_track_quat("-Z", "Y").to_euler()
sc.camera = cam

out_png = os.path.join({tmp!r}, "hdri_lookdev_check.png")
sc.render.filepath = out_png
bpy.ops.render.render(write_still=True)

img = bpy.data.images.load(out_png)
px = np.empty(64 * 64 * 4, dtype=np.float32)
img.pixels.foreach_get(px)
rgb = px.reshape(64, 64, 4)[..., :3]

res = {{
    "presets": preset_reports,
    "proc_info": proc_info,
    "proc_types": proc_types,
    "final_info": final_info,
    "render_exists": os.path.isfile(out_png),
    "render_mean": round(float(rgb.mean()), 4),
    "render_std": round(float(rgb.std()), 4),
}}
print("JSON_RESULT:" + json.dumps(res))
"""
            res = _run_blender_snippet(snippet, timeout=120)
            for pname in ("studio_hdri", "forest_hdri", "dark_showcase"):
                rep = res["presets"][pname]
                info = rep["info"]
                self.assertEqual(info["preset"], pname)
                self.assertEqual(info["view_transform"], "AgX")
                self.assertTrue(info["hdri_source"] == "builtin_exr", f"Expected builtin EXR for {pname}, got {info}")
                self.assertTrue(os.path.isfile(info["hdri_path"]))
                self.assertIn("TEX_ENVIRONMENT", rep["world_node_types"])
                self.assertIn("MAPPING", rep["world_node_types"])
                self.assertIn("LIGHT_PATH", rep["world_node_types"])
                self.assertGreaterEqual(len(info["lights"]), 2)
                self.assertTrue(rep["has_floor"])

            # Procedural 3-softbox fallback works without EXR
            self.assertEqual(res["proc_info"]["hdri_source"], "procedural_softbox")
            self.assertIsNone(res["proc_info"]["hdri_path"])
            self.assertNotIn("TEX_ENVIRONMENT", res["proc_types"])
            self.assertIsNone(res["proc_info"]["floor"])

            # Render succeeded cleanly with clear contrast
            self.assertTrue(res["render_exists"])
            self.assertGreater(res["render_mean"], 0.02)
            self.assertGreater(res["render_std"], 0.02)


if __name__ == "__main__":
    unittest.main()
