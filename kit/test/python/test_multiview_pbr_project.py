"""Unit + Blender 5.2 integration tests for `kit/blender/multiview_pbr_project.py`.

Verifies:
  - Canonical `DEFAULT_PROJECTION_VIEWS` (front, right, back, left) + optional `top_34`.
  - Pure-NumPy angle-weighted (`max(0, dot(n, -view_dir))^p`) multi-view back-projection
    accuracy, coverage mask, 45-degree feather blending, 6px UV gutter dilation, and
    < 1.0s CPU performance at 512x512.
  - Pure-NumPy `harmonize_projected_pbr_maps` physical Roughness / Metalness / Normal / AO
    decomposition and seamless fallback on zero-confidence regions.
  - Real Blender 5.2 CPU `render_conditioning_views` (Depth + World Normal + Clay +
    Silhouette Alpha PNGs + exact `cameras.json`) and end-to-end `project_multiview_to_pbr`
    with `pbr_smart_materials` v3 harmonization and multi-engine PBR export.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.abspath(os.path.join(_HERE, "..", ".."))
_BLENDER_DIR = os.path.join(_KIT_DIR, "blender")
_CORE_DIR = os.path.join(_KIT_DIR, "core")
for _p in (_KIT_DIR, _BLENDER_DIR, _CORE_DIR):
    if _p not in sys.path and os.path.isdir(_p):
        sys.path.insert(0, _p)

import blender_path  # noqa: E402
import multiview_pbr_project as MVP  # noqa: E402
import pbr_smart_materials as PSM  # noqa: E402


def _make_uv_mapped_unit_cube():
    """Return a unit cube `[-0.5, 0.5]^3` with 6 quad faces on 6 non-overlapping UV islands."""
    verts = np.array(
        [
            [-0.5, -0.5, -0.5],  # 0
            [0.5, -0.5, -0.5],   # 1
            [0.5, 0.5, -0.5],    # 2
            [-0.5, 0.5, -0.5],   # 3
            [-0.5, -0.5, 0.5],   # 4
            [0.5, -0.5, 0.5],    # 5
            [0.5, 0.5, 0.5],     # 6
            [-0.5, 0.5, 0.5],    # 7
        ],
        dtype=np.float64,
    )
    # Outward CCW quad faces: front (-Y), right (+X), back (+Y), left (-X), top (+Z), bottom (-Z)
    faces = [
        (0, 1, 5, 4),  # 0: front  n=(0, -1, 0)
        (1, 2, 6, 5),  # 1: right  n=(1,  0, 0)
        (2, 3, 7, 6),  # 2: back   n=(0,  1, 0)
        (3, 0, 4, 7),  # 3: left   n=(-1, 0, 0)
        (4, 5, 6, 7),  # 4: top    n=(0,  0, 1)
        (3, 2, 1, 0),  # 5: bottom n=(0,  0, -1)
    ]
    face_normals = np.array(
        [
            [0.0, -1.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [-1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0],
            [0.0, 0.0, -1.0],
        ],
        dtype=np.float64,
    )
    # 3x2 grid of well-separated UV islands (generous 0.08 gutter between islands)
    boxes = [
        (0.05, 0.28, 0.55, 0.92),  # 0: front
        (0.38, 0.61, 0.55, 0.92),  # 1: right
        (0.71, 0.94, 0.55, 0.92),  # 2: back
        (0.05, 0.28, 0.08, 0.45),  # 3: left
        (0.38, 0.61, 0.08, 0.45),  # 4: top
        (0.71, 0.94, 0.08, 0.45),  # 5: bottom
    ]
    face_uvs = [
        np.array([[u0, v0], [u1, v0], [u1, v1], [u0, v1]], dtype=np.float64)
        for (u0, u1, v0, v1) in boxes
    ]
    return verts, faces, face_uvs, face_normals, boxes


def _sample_uv_box_interior(img: np.ndarray, uv_box: tuple[float, float, float, float]) -> np.ndarray:
    """Slice the interior of a UV box `(u0, u1, v0, v1)` from an image `(H, W, ...)`."""
    h, w = img.shape[:2]
    u0, u1, v0, v1 = uv_box
    x0 = int(round((u0 + 0.03) * w))
    x1 = int(round((u1 - 0.03) * w))
    y0 = int(round((1.0 - v1 + 0.03) * h))
    y1 = int(round((1.0 - v0 - 0.03) * h))
    return img[y0:y1, x0:x1]


class TestMultiviewProjectionNumpy(unittest.TestCase):
    def test_default_and_optional_views_defined(self):
        self.assertEqual(tuple(MVP.DEFAULT_PROJECTION_VIEWS.keys()), ("front", "right", "back", "left"))
        self.assertIn("top_34", MVP.OPTIONAL_PROJECTION_VIEWS)
        self.assertIn("top_34", MVP.ALL_PROJECTION_VIEWS)
        for vname, spec in MVP.ALL_PROJECTION_VIEWS.items():
            self.assertEqual(len(spec["direction"]), 3, msg=vname)
            self.assertEqual(len(spec["up"]), 3, msg=vname)

    def test_angle_weighted_backprojection_accuracy_and_coverage(self):
        verts, faces, face_uvs, face_normals, boxes = _make_uv_mapped_unit_cube()
        center = (0.0, 0.0, 0.0)
        extents = (1.0, 1.0, 1.0)

        view_colors = {
            "front": (0.90, 0.10, 0.10),
            "right": (0.10, 0.90, 0.10),
            "back": (0.10, 0.10, 0.90),
            "left": (0.90, 0.90, 0.10),
        }
        view_cameras = {}
        view_images = {}
        for vname, rgb in view_colors.items():
            spec = MVP.DEFAULT_PROJECTION_VIEWS[vname]
            view_cameras[vname] = MVP.build_ortho_camera_spec(
                vname, center, extents, spec["direction"], spec["up"], res=128
            )
            img = np.zeros((128, 128, 4), dtype=np.float32)
            img[..., 0] = rgb[0]
            img[..., 1] = rgb[1]
            img[..., 2] = rgb[2]
            img[..., 3] = 1.0
            view_images[vname] = img

        res = MVP.project_multiview_to_uv_numpy(
            verts, faces, face_uvs, face_normals, view_images, view_cameras, tex_res=256, feather_power=3.0
        )
        alb = res["albedo"]
        conf = res["confidence"]
        self.assertEqual(alb.shape, (256, 256, 3))
        self.assertEqual(conf.shape, (256, 256))
        self.assertEqual(set(res["views_used"]), {"front", "right", "back", "left"})

        # Each of the 4 side faces should match its exact camera color with near-1.0 confidence
        for idx, vname in enumerate(("front", "right", "back", "left")):
            patch = _sample_uv_box_interior(alb, boxes[idx])
            c_patch = _sample_uv_box_interior(conf, boxes[idx])
            expected = np.array(view_colors[vname], dtype=np.float32)
            mean_rgb = patch.mean(axis=(0, 1))
            self.assertTrue(
                np.allclose(mean_rgb, expected, atol=0.02),
                f"{vname} projected color {mean_rgb} != {expected}",
            )
            self.assertGreater(float(c_patch.mean()), 0.95)

        # Top and bottom faces are perpendicular to all 4 side views -> confidence == 0
        self.assertAlmostEqual(float(_sample_uv_box_interior(conf, boxes[4]).mean()), 0.0, places=4)
        self.assertAlmostEqual(float(_sample_uv_box_interior(conf, boxes[5]).mean()), 0.0, places=4)
        self.assertAlmostEqual(res["coverage_ratio"], 4.0 / 6.0, delta=0.03)

        # Adding top_34 view should cover the top face (+Z) cleanly
        top_spec = MVP.OPTIONAL_PROJECTION_VIEWS["top_34"]
        view_cameras["top_34"] = MVP.build_ortho_camera_spec(
            "top_34", center, extents, top_spec["direction"], top_spec["up"], res=128
        )
        top_img = np.zeros((128, 128, 4), dtype=np.float32)
        top_img[..., :3] = (0.20, 0.85, 0.85)
        top_img[..., 3] = 1.0
        view_images["top_34"] = top_img

        res5 = MVP.project_multiview_to_uv_numpy(
            verts, faces, face_uvs, face_normals, view_images, view_cameras, tex_res=256, feather_power=3.0
        )
        self.assertGreater(float(_sample_uv_box_interior(res5["confidence"], boxes[4]).mean()), 0.30)
        self.assertGreater(res5["coverage_ratio"], 0.80)

    def test_feather_blend_on_45deg_angled_surface(self):
        # Single quad facing (+1/sqrt(2), -1/sqrt(2), 0) — 45 deg between front and right cameras
        s = math.sqrt(0.5)
        verts = np.array(
            [
                [-0.25, -0.25, -0.25],
                [0.25, 0.25, -0.25],
                [0.25, 0.25, 0.25],
                [-0.25, -0.25, 0.25],
            ],
            dtype=np.float64,
        )
        faces = [(0, 1, 2, 3)]
        face_uvs = [np.array([[0.15, 0.15], [0.85, 0.15], [0.85, 0.85], [0.15, 0.85]], dtype=np.float64)]
        face_normals = np.array([[s, -s, 0.0]], dtype=np.float64)

        cams = {
            "front": MVP.build_ortho_camera_spec("front", (0, 0, 0), (1, 1, 1), (0, -1, 0), (0, 0, 1), res=64),
            "right": MVP.build_ortho_camera_spec("right", (0, 0, 0), (1, 1, 1), (1, 0, 0), (0, 0, 1), res=64),
        }
        img_f = np.zeros((64, 64, 4), dtype=np.float32)
        img_f[..., 0] = 1.0
        img_f[..., 3] = 1.0
        img_r = np.zeros((64, 64, 4), dtype=np.float32)
        img_r[..., 2] = 1.0
        img_r[..., 3] = 1.0

        res = MVP.project_multiview_to_uv_numpy(
            verts, faces, face_uvs, face_normals, {"front": img_f, "right": img_r}, cams, tex_res=128, feather_power=3.0
        )
        center_rgb = res["albedo"][64, 64]
        self.assertTrue(np.allclose(center_rgb, [0.5, 0.0, 0.5], atol=0.03), f"got {center_rgb}")

    def test_6px_gutter_dilation_fills_border_gutters(self):
        verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        faces = [(0, 1, 2, 3)]
        # Island sits strictly inside [0.25, 0.75] -> pixels [32..96] at 128px
        face_uvs = [np.array([[0.25, 0.25], [0.75, 0.25], [0.75, 0.75], [0.25, 0.75]], dtype=np.float64)]
        face_normals = np.array([[0.0, -1.0, 0.0]], dtype=np.float64)
        cam = MVP.build_ortho_camera_spec("front", (0.5, 0.0, 0.5), (1.0, 0.2, 1.0), (0, -1, 0), (0, 0, 1), res=64)
        img = np.zeros((64, 64, 4), dtype=np.float32)
        img[..., :3] = (0.8, 0.4, 0.2)
        img[..., 3] = 1.0

        res = MVP.project_multiview_to_uv_numpy(
            verts, faces, face_uvs, face_normals, {"front": img}, {"front": cam}, tex_res=128, gutter_px=6
        )
        alb = res["albedo"]
        # 3 pixels outside left border of island (col=29, row=64) must be dilated to island color
        self.assertTrue(np.allclose(alb[64, 29], [0.8, 0.4, 0.2], atol=0.03))
        # Far outside gutter (col=5, row=64) remains 0
        self.assertTrue(np.allclose(alb[64, 5], [0.0, 0.0, 0.0], atol=1e-4))

    def test_512px_cpu_projection_runs_under_1s(self):
        verts, faces, face_uvs, face_normals, _ = _make_uv_mapped_unit_cube()
        cams = {
            vn: MVP.build_ortho_camera_spec(vn, (0, 0, 0), (1, 1, 1), spec["direction"], spec["up"], res=256)
            for vn, spec in MVP.DEFAULT_PROJECTION_VIEWS.items()
        }
        imgs = {vn: np.full((256, 256, 4), 0.65, dtype=np.float32) for vn in cams}

        t0 = time.perf_counter()
        res = MVP.project_multiview_to_uv_numpy(
            verts, faces, face_uvs, face_normals, imgs, cams, tex_res=512, feather_power=3.0
        )
        elapsed = time.perf_counter() - t0
        self.assertEqual(res["albedo"].shape, (512, 512, 3))
        self.assertLess(elapsed, 1.0, f"512px projection took {elapsed:.3f}s (expected < 1.0s)")

    def test_harmonize_projected_pbr_maps_physical_channels(self):
        h = w = 128
        proj_alb = np.full((h, w, 3), 0.55, dtype=np.float32)
        # Bright saturated red decal stripe in upper band -> should drop metalness vs neutral metal lower band
        proj_alb[16:48, :, 0] = 0.88
        proj_alb[16:48, :, 1] = 0.10
        proj_alb[16:48, :, 2] = 0.08
        # Zero confidence in bottom quarter -> should smoothly inherit smart PBR preset (no black holes)
        conf = np.ones((h, w), dtype=np.float32)
        conf[96:, :] = 0.0

        ao = np.full((h, w), 0.92, dtype=np.float32)
        ao[60:68, :] = 0.25
        curv = np.full((h, w), 0.50, dtype=np.float32)
        curv[60:68, :] = 0.85

        maps = MVP.harmonize_projected_pbr_maps(
            proj_alb,
            conf,
            baked_channels={"ao": ao, "curvature": curv},
            preset="anodized_gunmetal",
            blend_smart_pbr=0.35,
        )
        for key in ("albedo", "roughness", "metalness", "normal", "ao"):
            self.assertIn(key, maps)
            self.assertEqual(maps[key].dtype, np.float32)
            self.assertGreaterEqual(float(maps[key].min()), 0.0)
            self.assertLessEqual(float(maps[key].max()), 1.0)

        # Roughness must have real physical variation (not a flat pasted photo)
        self.assertGreater(float(maps["roughness"].std()), 0.01)
        # Metallic separation: neutral gunmetal band more metallic than bright saturated red painted stripe
        metal_stripe = float(maps["metalness"][24:40, :].mean())
        metal_neutral = float(maps["metalness"][72:90, :].mean())
        self.assertGreater(metal_neutral, metal_stripe + 0.15)
        # Tangent normal (+Y OpenGL) points predominantly outward (+Z)
        self.assertGreater(float(maps["normal"][..., 2].mean()), 0.85)
        # Zero-confidence underside receives smart preset albedo (non-black!)
        self.assertGreater(float(maps["albedo"][104:120, :].mean()), 0.05)


class TestMultiviewProjectionBlender52(unittest.TestCase):
    def test_render_conditioning_views_and_project_multiview_to_pbr_e2e(self):
        blender_exe = blender_path.find_blender()
        if not blender_exe or not os.path.isfile(blender_exe):
            self.skipTest("Blender 5.2 executable not found on this machine")

        with tempfile.TemporaryDirectory(prefix="parallax_mvp_test_") as tmp:
            cond_dir = os.path.join(tmp, "conditioning")
            pbr_dir = os.path.join(tmp, "pbr_out")
            script_path = os.path.join(tmp, "run_mvp_e2e.py")

            script_src = f'''import json, math, os, sys
for _p in ({_BLENDER_DIR!r}, {_CORE_DIR!r}):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bpy
import numpy as np
import multiview_pbr_project as MVP
import pbr_smart_materials as PSM

# Build a clean beveled cube with metric UVMap
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1.2, location=(0.0, 0.0, 0.6))
obj = bpy.context.active_object
obj.name = "HeroCrate"
mod = obj.modifiers.new("Bevel", "BEVEL")
mod.width = 0.06
mod.segments = 2
bpy.ops.object.modifier_apply(modifier="Bevel")

# Clean Smart UV Project so all faces have non-overlapping UV islands
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.04)
bpy.ops.object.mode_set(mode="OBJECT")

# 1. Render all 4 canonical + optional top_34 conditioning passes on CPU
cond = MVP.render_conditioning_views(
    obj,
    {cond_dir!r},
    res=128,
    views=["front", "right", "back", "left", "top_34"],
    clay_samples=4,
)
assert cond["ok"], "render_conditioning_views failed"
assert os.path.isfile(cond["cameras_json"])

# 2. Create synthetic painted concept views aligned pixel-for-pixel using the rendered alpha silhouettes
palette = {{
    "front": (0.72, 0.28, 0.22),
    "right": (0.28, 0.52, 0.68),
    "back": (0.36, 0.44, 0.34),
    "left": (0.68, 0.56, 0.26),
    "top_34": (0.48, 0.50, 0.54),
}}
painted_map = {{}}
for vname, tint in palette.items():
    clay_path = cond["views"][vname]["paths"]["clay"]
    rgb, alpha = MVP._to_rgba_f32(clay_path)
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    painted = np.zeros((rgb.shape[0], rgb.shape[1], 4), dtype=np.float32)
    painted[..., 0] = np.clip(tint[0] * (0.6 + 0.7 * luma), 0.0, 1.0)
    painted[..., 1] = np.clip(tint[1] * (0.6 + 0.7 * luma), 0.0, 1.0)
    painted[..., 2] = np.clip(tint[2] * (0.6 + 0.7 * luma), 0.0, 1.0)
    painted[..., 3] = alpha
    p_path = os.path.join({cond_dir!r}, f"painted_{{vname}}.png")
    PSM._write_png_u8(p_path, painted)
    painted_map[vname] = p_path

# 3. Run full offline CPU project_multiview_to_pbr with Smart PBR v3 harmonization & all-engine export
res = MVP.project_multiview_to_pbr(
    obj,
    view_images_map=painted_map,
    cameras_meta=cond["cameras_json"],
    out_dir={pbr_dir!r},
    tex_res=256,
    preset="anodized_gunmetal",
    blend_smart_pbr=0.35,
    engine="all",
)
summary = {{k: v for k, v in res.items() if k != "maps"}}
print("MVP_E2E_JSON:", json.dumps(summary))
'''
            with open(script_path, "w", encoding="utf-8") as fh:
                fh.write(script_src)

            proc = subprocess.run(
                [blender_exe, "--background", "--factory-startup", "--python", script_path],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"Blender E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")

            # Verify conditioning views & cameras.json
            cams_json = os.path.join(cond_dir, "cameras.json")
            self.assertTrue(os.path.isfile(cams_json))
            with open(cams_json, encoding="utf-8") as fh:
                cams = json.load(fh)
            for vname in ("front", "right", "back", "left", "top_34"):
                self.assertIn(vname, cams["views"])
                for pkind in ("clay", "normal", "depth", "alpha"):
                    fpath = os.path.join(cond_dir, f"{vname}_{pkind}.png")
                    self.assertTrue(os.path.isfile(fpath), f"Missing conditioning pass: {fpath}")
                    arr = PSM._read_image_array(fpath)
                    self.assertEqual(arr.shape[:2], (128, 128))
                    # Ensure actual foreground signal exists (not blank image)
                    self.assertGreater(float(arr.max()), 10.0)

            # Verify PBR projection report & all 4 engine exports
            report_path = os.path.join(pbr_dir, "projection_report.json")
            self.assertTrue(os.path.isfile(report_path))
            with open(report_path, encoding="utf-8") as fh:
                rep = json.load(fh)
            self.assertTrue(rep["ok"])
            self.assertGreater(rep["coverage_ratio"], 0.70)
            self.assertGreater(rep["mean_confidence"], 0.30)
            self.assertTrue(os.path.isfile(rep["confidence_path"]))

            engines = rep["pbr_export"]["engines"]
            for eng in ("roblox", "godot4", "unreal5", "unity"):
                self.assertIn(eng, engines)
                for fpath in engines[eng]["files"].values():
                    self.assertTrue(os.path.isfile(fpath), f"Missing {eng} PBR map: {fpath}")

            # Verify Unreal DirectX -Y vs Godot OpenGL +Y normal swizzle bit-exactness
            n_gl = PSM._read_image_array(engines["godot4"]["files"]["normal"])
            n_dx = PSM._read_image_array(engines["unreal5"]["files"]["normal"])
            self.assertTrue(np.array_equal(n_gl[..., 1].astype(np.int32) + n_dx[..., 1].astype(np.int32), np.full_like(n_gl[..., 1], 255, dtype=np.int32)))


if __name__ == "__main__":
    if "blender" in os.path.basename(sys.argv[0]).lower():
        res = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
        sys.exit(0 if res.result.wasSuccessful() else 1)
    unittest.main()
