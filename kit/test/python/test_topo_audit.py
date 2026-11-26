"""Unit tests for pure-numpy topology metrics in kit/blender/topo_audit.py and pure helpers in retopo_hardsurface.py."""

import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import retopo_hardsurface as RHS  # noqa: E402
import topo_audit as TA  # noqa: E402


def make_quad_grid(nx=4, nz=4, center_x=True):
    """Symmetric quad grid in the XZ plane centered at X=0."""
    x0 = -nx / 2.0 if center_x else 0.0
    verts = np.array([(x0 + x, 0.0, float(z)) for z in range(nz + 1) for x in range(nx + 1)], dtype=float)
    polys = []
    for z in range(nz):
        for x in range(nx):
            a = z * (nx + 1) + x
            polys.append((a, a + 1, a + nx + 2, a + nx + 1))
    return verts, polys


def make_cube(size=1.0):
    """Unit-ish cube centered at origin with 6 quads and 12 sharp edges."""
    h = size / 2.0
    verts = np.array(
        [
            (-h, -h, -h),
            (h, -h, -h),
            (h, h, -h),
            (-h, h, -h),
            (-h, -h, h),
            (h, -h, h),
            (h, h, h),
            (-h, h, h),
        ],
        dtype=float,
    )
    polys = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 0, 4, 7),
    ]
    return verts, polys


class TestTopoAuditPure(unittest.TestCase):
    def test_clean_quad_grid_metrics(self):
        verts, polys = make_quad_grid(4, 4)
        rep = TA.audit_mesh_data(verts, polys, profile="hardsurface")
        self.assertEqual(rep["arity"]["ngons"], 0)
        self.assertEqual(rep["arity"]["quad_rate"], 1.0)
        self.assertEqual(rep["slivers"]["count"], 0)
        self.assertEqual(rep["poles"]["star_pole_count"], 0)
        self.assertEqual(rep["poles"]["max_valence"], 4)
        self.assertEqual(rep["symmetry"]["rate"], 1.0)
        # Note: flat interior grid has redundant flat vertices (flat_waste > 0.10)
        self.assertGreater(rep["flat_waste"]["verts"], 0)

    def test_clean_cube_passes_all_hardsurface_gates_with_seams(self):
        verts, polys = make_cube(2.0)
        # Collect all 12 cube edges as seams
        all_edges = []
        for p in polys:
            for k in range(4):
                u, v = p[k], p[(k + 1) % 4]
                all_edges.append((min(u, v), max(u, v)))
        seams = sorted(set(all_edges))
        rep = TA.audit_mesh_data(verts, polys, seam_edges=seams, profile="hardsurface")
        self.assertTrue(rep["pass"], rep["issues"])
        self.assertEqual(rep["arity"]["quad_rate"], 1.0)
        self.assertEqual(rep["sharp_seam"]["sync_rate"], 1.0)
        self.assertEqual(rep["flat_waste"]["verts"], 0)

    def test_ngon_detected_and_fails_gate(self):
        verts = np.array(
            [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.5, 0.8, 0.0), (0.5, 1.4, 0.0), (-0.5, 0.8, 0.0)],
            dtype=float,
        )
        polys = [(0, 1, 2, 3, 4)]
        rep = TA.audit_mesh_data(verts, polys, profile="hardsurface")
        self.assertEqual(rep["arity"]["ngons"], 1)
        self.assertEqual(rep["arity"]["ngon_rate"], 1.0)
        self.assertFalse(rep["gates"]["ngons"]["ok"])
        self.assertFalse(rep["pass"])

    def test_sliver_triangle_detected_and_normal_tri_passes(self):
        verts = np.array(
            [
                (0.0, 0.0, 0.0),
                (1.0, 0.0, 0.0),
                (0.5, 0.866, 0.0),
                (10.0, 0.0, 0.0),
                (5.0, 0.05, 0.0),
            ],
            dtype=float,
        )
        tris = np.array([[0, 1, 2], [0, 3, 4]], dtype=int)
        sliv = TA.sliver_triangles(verts, tris)
        self.assertEqual(sliv["count"], 1)
        self.assertEqual(sliv["mask"].tolist(), [False, True])
        self.assertGreater(sliv["worst_aspect"], 20.0)
        self.assertLess(sliv["min_angle_deg"], 8.0)

    def test_star_pole_valence_6_on_curved_surface_only(self):
        def fan(n, lift):
            pts = [(0.0, 0.0, lift)] + [
                (np.cos(2 * np.pi * i / n), np.sin(2 * np.pi * i / n), 0.0) for i in range(n)
            ]
            polys = [(0, 1 + i, 1 + (i + 1) % n) for i in range(n)]
            return np.array(pts, dtype=float), polys

        pts_cone, polys_cone = fan(8, 1.0)
        p_cone = TA.pole_valence(pts_cone, polys_cone, min_valence=6)
        self.assertEqual(p_cone["star_poles"], [0])
        self.assertEqual(p_cone["max_valence"], 8)

        # Flat cap center (valence 8, coplanar) is NOT a shading star pole.
        pts_flat, polys_flat = fan(8, 0.0)
        p_flat = TA.pole_valence(pts_flat, polys_flat, min_valence=6)
        self.assertEqual(p_flat["star_poles"], [])

    def test_symmetry_coherence(self):
        verts, _polys = make_quad_grid(4, 4, center_x=True)
        sym_ok = TA.symmetry_coherence(verts, axis="X", tol=1e-4, center_on_origin=True)
        self.assertEqual(sym_ok["rate"], 1.0)

        verts_asym = verts.copy()
        verts_asym[0, 0] -= 0.35
        sym_bad = TA.symmetry_coherence(verts_asym, axis="X", tol=1e-4)
        self.assertLess(sym_bad["rate"], 1.0)
        self.assertGreater(sym_bad["max_error"], 0.3)

    def test_sharp_edge_uv_seam_sync(self):
        verts, polys = make_cube(1.0)
        all_edges = sorted({tuple(sorted((p[k], p[(k + 1) % 4]))) for p in polys for k in range(4)})
        self.assertEqual(len(all_edges), 12)
        partial_seams = all_edges[:-1]  # miss 1 sharp edge
        sync = TA.sharp_seam_sync(verts, polys, seam_edges=partial_seams, sharp_deg=30.0)
        self.assertEqual(sync["sharp_count"], 12)
        self.assertEqual(sync["sharp_without_seam"], 1)
        self.assertAlmostEqual(sync["sync_rate"], 11 / 12, places=5)

    def test_target_cylinder_segments_scaling(self):
        self.assertEqual(RHS.target_cylinder_segments(0.03), 8)
        self.assertEqual(RHS.target_cylinder_segments(0.10), 12)
        self.assertEqual(RHS.target_cylinder_segments(0.25), 16)
        self.assertEqual(RHS.target_cylinder_segments(0.75), 24)
        self.assertEqual(RHS.target_cylinder_segments(1.80), 32)


if __name__ == "__main__":
    unittest.main()
