"""Pure-Python/numpy unit tests for Slice 2 (retopo_organic.py + bake_cage.py)."""

import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import bake_cage as BC  # noqa: E402
import retopo_organic as RO  # noqa: E402


class TestRetopoOrganicPure(unittest.TestCase):
    def test_should_use_symmetry_detects_bilateral_and_asymmetric(self):
        verts = np.array(
            [(-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (-0.5, 1.0, 0.5), (0.5, 1.0, 0.5), (0.0, 0.0, 1.0)],
            dtype=float,
        )
        self.assertTrue(RO.should_use_symmetry(verts, axis="X", tol=1e-4))

        asym = verts.copy()
        asym[0, 0] = -2.2
        self.assertFalse(RO.should_use_symmetry(asym, axis="X", tol=1e-4))

    def test_target_quad_count(self):
        self.assertEqual(RO.target_quad_count(1000, symmetric=False), 500)
        self.assertEqual(RO.target_quad_count(1000, symmetric=True), 250)
        self.assertEqual(RO.target_quad_count(40, symmetric=True), 32)


class TestBakeCagePure(unittest.TestCase):
    def test_mip_safe_padding_scales_with_resolution(self):
        self.assertEqual(BC.mip_safe_padding(512), 4)
        self.assertEqual(BC.mip_safe_padding(1024), 8)
        self.assertEqual(BC.mip_safe_padding(2048), 16)
        self.assertEqual(BC.mip_safe_padding(4096), 32)

    def test_scale_islands_by_importance_scales_area_linearly(self):
        uv_tri = np.array(
            [
                [[0.0, 0.0], [0.2, 0.0], [0.2, 0.2]],
                [[0.5, 0.5], [0.7, 0.5], [0.7, 0.7]],
            ],
            dtype=float,
        )
        isl = np.array([0, 1], dtype=int)
        scaled = BC.scale_islands_by_importance(uv_tri, isl, {0: 1.0, 1: 4.0})

        def _tri_area(t):
            e1, e2 = t[1] - t[0], t[2] - t[0]
            return 0.5 * abs(float(e1[0] * e2[1] - e1[1] * e2[0]))

        a0 = _tri_area(scaled[0])
        a1 = _tri_area(scaled[1])
        self.assertAlmostEqual(a1 / a0, 4.0, places=5)

    def test_find_symmetric_island_pairs_matches_lr_and_skips_center(self):
        tri_3d = np.array(
            [
                [[1.0, 0.0, 0.0], [1.5, 0.0, 0.0], [1.0, 0.5, 0.0]],   # +X island 0
                [[-1.0, 0.0, 0.0], [-1.5, 0.0, 0.0], [-1.0, 0.5, 0.0]],  # -X island 1
                [[-0.2, 1.0, 0.0], [0.2, 1.0, 0.0], [0.0, 1.4, 0.0]],   # centered island 2
            ],
            dtype=float,
        )
        isl = np.array([0, 1, 2], dtype=int)
        pairs = BC.find_symmetric_island_pairs(tri_3d, isl, axis="X", tol=1e-3)
        self.assertEqual(pairs, [(0, 1)])

    def test_validate_baked_normal_map(self):
        good = np.zeros((32, 32, 4), dtype=float)
        good[..., 0] = np.linspace(0.45, 0.55, 32)[None, :]
        good[..., 1] = 0.5
        good[..., 2] = 0.98
        good[..., 3] = 1.0
        res_good = BC.validate_baked_normal_map(good)
        self.assertTrue(res_good["ok"])
        self.assertGreater(res_good["mean_z"], 0.9)

        flipped = good.copy()
        flipped[..., 2] = 0.01
        res_flip = BC.validate_baked_normal_map(flipped)
        self.assertFalse(res_flip["ok"])

        nan_map = good.copy()
        nan_map[0, 0, 0] = np.nan
        self.assertFalse(BC.validate_baked_normal_map(nan_map)["ok"])


if __name__ == "__main__":
    unittest.main()
