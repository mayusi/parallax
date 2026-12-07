"""Unit + Blender 5.2 tests for `kit/blender/pbr_smart_materials.py`.

Verifies:
  - All 10 curated MIT-safe production presets exist with physically plausible PBR values.
  - `compute_wear_mask` produces strictly stronger wear on convex edges (>0.52 curvature)
    than flat faces, respects AO cavity shielding, and is deterministic.
  - `compute_grime_mask` produces strictly stronger grime inside concave cavities (low AO)
    than open flats and accumulates dust on upward-facing bent normals.
  - `compose_smart_pbr_maps` synthesizes pixel-aligned albedo, roughness, metalness,
    +Y OpenGL normal, ao, wear_mask, and grime_mask in < 0.5s at 1024x1024 on CPU.
  - `compose_multi_id_smart_pbr` composites multiple smart presets cleanly across both
    integer label maps and RGB Material-ID atlases.
  - `save_smart_pbr_set(..., engine="all")` writes verified Roblox separate maps,
    Godot 4 ORM (+Y normal), Unreal 5 ORM (-Y DirectX normal), and Unity RGBA
    MetallicSmoothness/MaskMap via `kit/core/export_profiles.py`.
  - Blender 5.2 `apply_smart_material` builds valid live Cycles Principled BSDF node graphs
    (both procedural AO/Bevel mode and baked-texture mode) and renders cleanly.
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
    )

    def test_all_ten_presets_present_and_physically_plausible(self):
        self.assertEqual(len(PSM.SMART_PRESETS), 10)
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

# Verify all 10 presets build without error in Blender 5.2
all_presets_ok = True
for pname in PSM.list_presets():
    m = PSM.apply_smart_material(None, pname, wear=0.45, grime=0.35)
    if not m.use_nodes or not any(n.type == "BSDF_PRINCIPLED" for n in m.node_tree.nodes):
        all_presets_ok = False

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
            self.assertIn("BSDF_PRINCIPLED", res["node_types_proc"])
            self.assertIn("AMBIENT_OCCLUSION", res["node_types_proc"])
            self.assertIn("BEVEL", res["node_types_proc"])
            self.assertIn("BUMP", res["node_types_proc"])
            self.assertIn("TEX_IMAGE", res["node_types_baked"])
            self.assertIn("NORMAL_MAP", res["node_types_baked"])
            self.assertTrue(res["render_exists"])
            self.assertGreater(res["render_mean"], 0.02)
            self.assertGreater(res["render_std"], 0.01)


if __name__ == "__main__":
    unittest.main()
