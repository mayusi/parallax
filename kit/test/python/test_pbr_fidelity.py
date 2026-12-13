"""Unit & Blender 5.2 integration tests for Lit PBR Perceptual Parity (Phase 6.1).

Runs pure-numpy SSIM / CIE76 DeltaE / PBR parity gate tests in Python 3.11 AND
runs live Cycles lit Master-vs-Game parity verification in Blender 5.2.
"""

import math
import os
import sys
import tempfile
import unittest

import numpy as np

_KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_BLENDER_DIR = os.path.join(_KIT_DIR, "blender")
if _BLENDER_DIR not in sys.path:
    sys.path.insert(0, _BLENDER_DIR)

import game_fidelity as gf  # noqa: E402

try:
    import bpy  # type: ignore
except ImportError:
    bpy = None


def _make_gradient_rgba(h=64, w=64, tint=(0.75, 0.55, 0.35), highlight=True):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u = xx / max(w - 1, 1)
    v = yy / max(h - 1, 1)
    img = np.zeros((h, w, 4), dtype=np.float32)
    # Circular disc silhouette with realistic specular highlight
    cx, cy = 0.5, 0.5
    r = np.hypot(u - cx, v - cy)
    inside = r <= 0.42
    shade = np.clip(0.35 + 0.55 * (1.0 - r / 0.45) + 0.15 * (u - 0.5), 0.0, 1.0)
    spec = np.exp(-(((u - 0.38) ** 2 + (v - 0.36) ** 2) / 0.008)) * (0.45 if highlight else 0.0)
    for c in range(3):
        img[..., c] = np.where(inside, np.clip(shade * tint[c] + spec, 0.0, 1.0), 0.0)
    img[..., 3] = np.where(inside, 1.0, 0.0)
    return img


class TestPureNumpyPerceptualMetrics(unittest.TestCase):
    def test_ssim_identical_noisy_and_inverted(self):
        a = _make_gradient_rgba(64, 64)
        self.assertAlmostEqual(gf.compute_ssim(a, a), 1.0, places=5)

        # uint8 input produces identical result
        a_u8 = np.clip(np.rint(a * 255.0), 0, 255).astype(np.uint8)
        self.assertAlmostEqual(gf.compute_ssim(a_u8, a_u8), 1.0, places=5)

        # Subtle perturbation keeps SSIM high
        rng = np.random.default_rng(7)
        b_near = a.copy()
        b_near[..., :3] = np.clip(b_near[..., :3] + rng.normal(0.0, 0.006, b_near[..., :3].shape), 0.0, 1.0)
        s_near = gf.compute_ssim(a, b_near)
        self.assertGreater(s_near, 0.97)

        # Inverted luminance inside silhouette drops SSIM sharply
        b_inv = a.copy()
        b_inv[..., :3] = np.where(a[..., 3:4] > 0.5, 1.0 - a[..., :3], 0.0)
        s_inv = gf.compute_ssim(a, b_inv)
        self.assertLess(s_inv, 0.5)

    def test_delta_e_known_values_and_masking(self):
        black = np.zeros((16, 16, 3), dtype=np.float32)
        white = np.ones((16, 16, 3), dtype=np.float32)
        de_same = gf.compute_delta_e(white, white)
        self.assertEqual(de_same["mean"], 0.0)
        self.assertEqual(de_same["p95"], 0.0)
        self.assertEqual(de_same["pixels"], 256)

        # CIE76 DeltaE between pure black (L=0) and pure white (L=100) is 100.0
        de_bw = gf.compute_delta_e(black, white)
        self.assertAlmostEqual(de_bw["mean"], 100.0, places=2)
        self.assertAlmostEqual(de_bw["p95"], 100.0, places=2)

        # Background outside mask is excluded
        a = _make_gradient_rgba(48, 48)
        b = a.copy()
        b[a[..., 3] == 0.0, :3] = 1.0  # bright garbage in transparent background only
        de_masked = gf.compute_delta_e(a, b)
        self.assertEqual(de_masked["mean"], 0.0)
        self.assertEqual(de_masked["p95"], 0.0)

    def test_pbr_parity_gate_pass_and_fail(self):
        master = _make_gradient_rgba(64, 64, tint=(0.65, 0.50, 0.35), highlight=True)
        game_good = master.copy()
        game_good[..., :3] = np.clip(game_good[..., :3] * 0.985 + 0.005, 0.0, 1.0)
        res_ok = gf.compute_pbr_parity_metrics(master, game_good)
        self.assertTrue(res_ok["pass"])
        self.assertGreaterEqual(res_ok["ssim"], 0.94)
        self.assertLessEqual(res_ok["delta_e_p95"], 6.0)
        self.assertLess(res_ok["highlight_pinch_max_diff"], 0.05)

        # Wrong tint & missing specular highlight -> fails gate
        game_bad = _make_gradient_rgba(64, 64, tint=(0.25, 0.55, 0.78), highlight=False)
        res_bad = gf.compute_pbr_parity_metrics(master, game_bad)
        self.assertFalse(res_bad["pass"])
        self.assertGreater(res_bad["delta_e_p95"], 6.0)
        self.assertGreater(res_bad["highlight_pinch_max_diff"], 0.25)


@unittest.skipIf(bpy is None, "Blender bpy not available")
class TestBlenderLitPBRParity(unittest.TestCase):
    @staticmethod
    def _build_pbr_mat(name, base_color, metallic=0.65, roughness=0.28):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Base Color"].default_value = (*base_color, 1.0)
        bsdf.inputs["Metallic"].default_value = float(metallic)
        bsdf.inputs["Roughness"].default_value = float(roughness)
        return mat

    @staticmethod
    def _build_flanged_hub(name, segments=48, bevel_segs=3, mat=None):
        bpy.ops.mesh.primitive_cylinder_add(vertices=segments, radius=0.65, depth=0.32, location=(0, 0, 0))
        obj = bpy.context.active_object
        obj.name = name
        # Add clean chamfer bevel modifier so studio highlights catch edges nicely
        bev = obj.modifiers.new("Bevel", "BEVEL")
        bev.width = 0.045
        bev.segments = bevel_segs
        bev.use_clamp_overlap = True
        bpy.ops.object.modifier_apply(modifier=bev.name)

        # Add a raised central boss joined cleanly
        bpy.ops.mesh.primitive_cylinder_add(vertices=segments, radius=0.30, depth=0.52, location=(0, 0, 0.08))
        boss = bpy.context.active_object
        bev2 = boss.modifiers.new("Bevel", "BEVEL")
        bev2.width = 0.03
        bev2.segments = bevel_segs
        bev2.use_clamp_overlap = True
        bpy.ops.object.modifier_apply(modifier=bev2.name)

        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        boss.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.join()

        # Smooth shading for clean specular continuity
        for poly in obj.data.polygons:
            poly.use_smooth = True
        wn = obj.modifiers.new("WN", "WEIGHTED_NORMAL")
        wn.keep_sharp = True
        bpy.ops.object.modifier_apply(modifier=wn.name)
        if mat is not None:
            obj.data.materials.append(mat)
        return obj

    def test_cycles_lit_pbr_parity_pass_and_material_mismatch_fail(self):
        # Clear default startup scene objects
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.delete()

        mat_master = self._build_pbr_mat("BronzeMaster", (0.76, 0.50, 0.24), metallic=0.80, roughness=0.26)
        mat_game = self._build_pbr_mat("BronzeGame", (0.76, 0.50, 0.24), metallic=0.80, roughness=0.26)
        mat_wrong = self._build_pbr_mat("WrongCobalt", (0.14, 0.36, 0.78), metallic=0.10, roughness=0.72)

        master_obj = self._build_flanged_hub("Hub_Master", segments=48, bevel_segs=3, mat=mat_master)
        game_obj = self._build_flanged_hub("Hub_Game", segments=32, bevel_segs=2, mat=mat_game)

        proof_override = os.environ.get("PARALLAX_PBR_PROOF_PATH")
        with tempfile.TemporaryDirectory() as tmp:
            strip_target = proof_override or os.path.join(tmp, "lit_pbr_parity_strip.png")
            rep = gf.check_lit_pbr_parity(
                [master_obj],
                [game_obj],
                out_dir=tmp,
                views=4,
                res=256,
                samples=16,
                engine="CYCLES",
                prefer_gpu=True,
                strip_path=strip_target,
            )
            self.assertTrue(rep["pass"], f"Expected lit PBR parity PASS, got: {rep}")
            self.assertGreaterEqual(rep["min_ssim"], 0.94)
            self.assertLessEqual(rep["max_delta_e_p95"], 6.0)
            self.assertTrue(os.path.isfile(rep["strip_path"]))
            self.assertGreater(os.path.getsize(rep["strip_path"]), 4096)

            # Swap game material to mismatched diffuse blue -> MUST fail parity gate
            game_obj.data.materials[0] = mat_wrong
            rep_fail = gf.check_lit_pbr_parity(
                [master_obj],
                [game_obj],
                out_dir=os.path.join(tmp, "fail_case"),
                views=2,
                res=192,
                samples=8,
                engine="CYCLES",
                prefer_gpu=True,
            )
            self.assertFalse(rep_fail["pass"])
            self.assertGreater(rep_fail["max_delta_e_p95"], 6.0)


if __name__ == "__main__":
    if bpy is not None:
        res = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
        sys.exit(0 if res.result.wasSuccessful() else 1)
    unittest.main()
