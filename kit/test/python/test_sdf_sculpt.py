"""Unit and headless Blender 5.2 tests for kit/blender/sdf_sculpt.py."""

from __future__ import annotations

from collections import Counter
import json
import math
import os
import subprocess
import sys
import time
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BLENDER_LIB = os.path.join(ROOT, "kit", "blender")
TOOLS_LIB = os.path.join(ROOT, "kit", "tools")

for _p in (BLENDER_LIB, TOOLS_LIB):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import sdf_sculpt as SDF  # noqa: E402

DEFAULT_BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
try:
    import cad_check  # noqa: E402

    BLENDER = cad_check.blender() or DEFAULT_BLENDER
except Exception:
    BLENDER = DEFAULT_BLENDER


def _edge_counts(quads: np.ndarray) -> Counter:
    ec: Counter = Counter()
    for f in quads:
        a, b, c, d = int(f[0]), int(f[1]), int(f[2]), int(f[3])
        for u, v in ((a, b), (b, c), (c, d), (d, a)):
            ec[(u, v) if u < v else (v, u)] += 1
    return ec


def _max_x_symmetry_error(verts: np.ndarray) -> float:
    """Exact nearest-neighbor distance from every mirrored vertex ``(-x, y, z)`` to ``verts``."""
    v = np.asarray(verts, dtype=np.float64)
    # Sort by z so nearest-neighbor search only compares nearby z-slices (fast & exact)
    order = np.argsort(v[:, 2])
    vs = v[order]
    z = vs[:, 2]
    vm = vs.copy()
    vm[:, 0] = -vm[:, 0]
    tol = 1e-3
    lo = np.searchsorted(z, z - tol, side="left")
    hi = np.searchsorted(z, z + tol, side="right")
    max_err = 0.0
    for i in range(len(vs)):
        cand = vs[lo[i] : hi[i]]
        if len(cand) == 0:
            d = float(np.min(np.linalg.norm(vs - vm[i], axis=1)))
        else:
            d = float(np.min(np.linalg.norm(cand - vm[i], axis=1)))
        if d > max_err:
            max_err = d
    return max_err


class TestSdfSculptPure(unittest.TestCase):
    """Fast pure-NumPy tests for SDF primitives, CSG, Surface Nets, and anatomical bust SDF."""

    def test_primitives_exact_values(self):
        pts = np.array(
            [
                [0.0, 0.0, 0.0],
                [1.0, 0.0, 0.0],
                [0.0, 2.0, 0.0],
                [0.0, 0.0, 3.0],
                [-1.5, 0.25, -0.5],
            ],
            dtype=np.float32,
        )

        # sym_x mirrors negative X onto +X cleanly
        ps = SDF.sym_x(pts)
        self.assertTrue(np.all(ps[:, 0] >= 0.0))
        self.assertAlmostEqual(float(ps[4, 0]), 1.5, places=6)
        self.assertAlmostEqual(float(pts[4, 0]), -1.5, places=6)  # input untouched

        # Ellipsoid (unit sphere special case)
        d_sph = SDF.sdf_ellipsoid(pts, (0, 0, 0), (1.0, 1.0, 1.0))
        self.assertAlmostEqual(float(d_sph[0]), -1.0, places=5)
        self.assertAlmostEqual(float(d_sph[1]), 0.0, places=5)
        self.assertAlmostEqual(float(d_sph[2]), 1.0, places=5)

        # Capsule along Z from (0,0,0) to (0,0,2) radius 0.5
        d_cap = SDF.sdf_capsule(pts, (0, 0, 0), (0, 0, 2), 0.5)
        self.assertAlmostEqual(float(d_cap[0]), -0.5, places=5)
        self.assertAlmostEqual(float(d_cap[1]), 0.5, places=5)
        self.assertAlmostEqual(float(d_cap[3]), 0.5, places=5)

        # Rounded box
        d_box = SDF.sdf_rounded_box(pts, (0, 0, 0), (1.0, 1.0, 1.0), 0.1)
        self.assertAlmostEqual(float(d_box[0]), -1.0, places=5)
        self.assertAlmostEqual(float(d_box[1]), 0.0, places=5)
        self.assertAlmostEqual(float(d_box[2]), 1.0, places=5)

        # Cone frustum (cylinder special case r1=r2=1, z in [0, 2])
        d_cone = SDF.sdf_cone_frustum(pts, (0, 0, 0), (0, 0, 2), 1.0, 1.0)
        self.assertLessEqual(float(d_cone[0]), 1e-5)
        self.assertAlmostEqual(float(d_cone[1]), 0.0, places=4)
        self.assertAlmostEqual(float(d_cone[3]), 1.0, places=4)

        # Torus on Z, X, Y axes
        d_tz = SDF.sdf_torus(np.array([[1.0, 0.0, 0.0], [1.25, 0.0, 0.0]]), (0, 0, 0), 1.0, 0.25, axis="Z")
        self.assertAlmostEqual(float(d_tz[0]), -0.25, places=5)
        self.assertAlmostEqual(float(d_tz[1]), 0.0, places=5)
        d_tx = SDF.sdf_torus(np.array([[0.0, 1.0, 0.0], [0.25, 1.0, 0.0]]), (0, 0, 0), 1.0, 0.25, axis="X")
        self.assertAlmostEqual(float(d_tx[0]), -0.25, places=5)
        self.assertAlmostEqual(float(d_tx[1]), 0.0, places=5)
        d_ty = SDF.sdf_torus(np.array([[0.0, 0.0, 1.0], [0.0, 0.25, 1.0]]), (0, 0, 0), 1.0, 0.25, axis="Y")
        self.assertAlmostEqual(float(d_ty[0]), -0.25, places=5)
        self.assertAlmostEqual(float(d_ty[1]), 0.0, places=5)

        # Plane
        d_pl = SDF.sdf_plane(pts, (0, 0, 1.0), (0, 0, 1.0))
        self.assertAlmostEqual(float(d_pl[0]), -1.0, places=5)
        self.assertAlmostEqual(float(d_pl[3]), 2.0, places=5)

        # Smooth CSG combinators
        a = np.array([-0.5, 0.0, 0.5], dtype=np.float32)
        b = np.array([0.5, 0.0, -0.5], dtype=np.float32)
        u = SDF.smin(a, b, 0.2)
        self.assertLess(float(u[1]), 0.0)  # smooth union rounds inward at seam
        sub = SDF.smax_sub(np.array([-1.0, -1.0]), np.array([-1.0, 1.0]), 0.05)
        self.assertGreater(float(sub[0]), 0.0)  # inside cut -> carved out
        self.assertLess(float(sub[1]), 0.0)  # outside cut -> stays inside
        inter = SDF.smax_inter(a, b, 0.2)
        self.assertGreater(float(inter[1]), 0.0)

    def test_surface_nets_watertight_quad_sphere_and_symmetry(self):
        bmin = np.array([-1.3, -1.3, -1.3], dtype=np.float64)
        bmax = np.array([1.3, 1.3, 1.3], dtype=np.float64)

        def fn(p):
            ps = SDF.sym_x(p)
            d1 = SDF.sdf_ellipsoid(ps, (0.0, 0.0, 0.0), (0.85, 0.85, 0.85))
            d2 = SDF.sdf_ellipsoid(ps, (0.45, -0.55, 0.15), (0.28, 0.28, 0.28))
            return SDF.smax_sub(d1, d2, 0.06)

        t0 = time.perf_counter()
        field = SDF.evaluate_sdf_grid(fn, bmin, bmax, res=64)
        verts, quads = SDF.extract_surface_nets_numpy(field, bmin, bmax, iso=0.0, smooth_iters=1, project_iters=2)
        dt = time.perf_counter() - t0

        self.assertLess(dt, 1.5, f"Surface Nets at 64^3 took too long: {dt:.3f}s")
        self.assertGreater(len(verts), 1000)
        self.assertEqual(quads.shape[1], 4)

        # Every single edge shared by exactly 2 quads -> watertight 2-manifold!
        ec = _edge_counts(quads)
        non_manifold = [e for e, c in ec.items() if c != 2]
        self.assertEqual(len(non_manifold), 0, f"Found {len(non_manifold)} boundary/non-manifold edges")

        # Outward normals: signed volume must be strictly positive
        p0 = verts[quads[:, 0]]
        p1 = verts[quads[:, 1]]
        p2 = verts[quads[:, 2]]
        p3 = verts[quads[:, 3]]
        vol = (
            np.sum(np.einsum("ij,ij->i", p0, np.cross(p1, p2)))
            + np.sum(np.einsum("ij,ij->i", p0, np.cross(p2, p3)))
        ) / 6.0
        self.assertGreater(float(vol), 1.5)

        # Exact bilateral X-symmetry
        sym_err = _max_x_symmetry_error(verts)
        self.assertLess(sym_err, 1e-5, f"Bilateral X-symmetry drifted: {sym_err}")

    def test_anatomical_bust_pure_numpy_speed_watertight_and_proportions(self):
        t0 = time.perf_counter()
        fn, bmin, bmax, lm = SDF.make_anatomical_bust_sdf_fn(height_m=0.28, style="heroic_armored")
        field = SDF.evaluate_sdf_grid(fn, bmin, bmax, res=76)
        verts, quads = SDF.extract_surface_nets_numpy(field, bmin, bmax, iso=0.0, smooth_iters=2, project_iters=2)
        dt = time.perf_counter() - t0

        self.assertLess(dt, 2.5, f"Bust SDF + Surface Nets exceeded 2.5s budget: {dt:.3f}s")
        self.assertGreater(len(verts), 5000)
        self.assertGreater(len(quads), 5000)

        # 100% strictly 2-manifold watertight quads
        ec = _edge_counts(quads)
        self.assertTrue(all(c == 2 for c in ec.values()), f"Edge count distribution not 100% manifold: {Counter(ec.values())}")

        # Exact bilateral X-symmetry
        self.assertLess(_max_x_symmetry_error(verts), 1e-5)

        # Flat plinth sits cleanly at Z = 0, total height close to 0.28 m
        self.assertAlmostEqual(float(verts[:, 2].min()), 0.0, delta=0.005)
        self.assertAlmostEqual(float(verts[:, 2].max()), 0.28, delta=0.015)

        # Verify recessed eye sockets exist relative to brow & nose bridge
        # Nose tip projects forward (-Y) further than eye sockets
        self.assertLess(lm["nose_tip"][1], lm["eye_socket_left"][1])
        self.assertLess(lm["glabella"][1], lm["eye_socket_left"][1])


class TestSdfSculptBlender(unittest.TestCase):
    """Live Blender 5.2 integration test for sdf_to_blender_object & build_anatomical_bust_sdf."""

    @unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 executable not available")
    def test_build_anatomical_bust_sdf_in_blender(self):
        script = f"""
import json, sys
sys.path.insert(0, r"{BLENDER_LIB}")
import bpy, bmesh
import numpy as np
import sdf_sculpt as SDF

bpy.ops.wm.read_factory_settings(use_empty=True)
res = SDF.build_anatomical_bust_sdf(
    name="GuardianBust_High",
    height_m=0.28,
    res=76,
    style="heroic_armored",
)
obj = res["object"]
bm = bmesh.new()
bm.from_mesh(obj.data)
boundary_e = sum(1 for e in bm.edges if e.is_boundary)
non_manifold_e = sum(1 for e in bm.edges if not e.is_manifold)
non_quad_f = sum(1 for f in bm.faces if len(f.verts) != 4)
zs = [v.co.z for v in bm.verts]
xs = [v.co.x for v in bm.verts]
bm.free()

out = {{
    "name": obj.name,
    "verts": res["verts"],
    "quads": res["quads"],
    "total_faces": res["total_faces"],
    "elapsed_s": res["elapsed_s"],
    "boundary_edges": boundary_e,
    "non_manifold_edges": non_manifold_e,
    "non_quad_faces": non_quad_f,
    "z_min": min(zs),
    "z_max": max(zs),
    "x_min": min(xs),
    "x_max": max(xs),
    "has_landmarks": "nose_tip" in res["landmarks"] and "chin" in res["landmarks"],
}}
print("SDF_TEST_JSON " + json.dumps(out))
"""
        proc = subprocess.run(
            [BLENDER, "--background", "--factory-startup", "--python-exit-code", "2", "--python-expr", script],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Blender sdf_sculpt test failed:\n{proc.stderr}\n{proc.stdout}")
        line = next((l for l in proc.stdout.splitlines() if l.startswith("SDF_TEST_JSON ")), None)
        self.assertIsNotNone(line, f"Missing SDF_TEST_JSON in output:\n{proc.stdout}")
        data = json.loads(line.split("SDF_TEST_JSON ", 1)[1])

        self.assertEqual(data["name"], "GuardianBust_High")
        self.assertLess(data["elapsed_s"], 2.5, f"Blender SDF bust exceeded 2.5s budget: {data['elapsed_s']}s")
        self.assertGreater(data["verts"], 5000)
        self.assertEqual(data["quads"], data["total_faces"])
        self.assertEqual(data["non_quad_faces"], 0)
        self.assertEqual(data["boundary_edges"], 0)
        self.assertEqual(data["non_manifold_edges"], 0)
        self.assertAlmostEqual(data["z_min"], 0.0, delta=0.005)
        self.assertAlmostEqual(data["z_max"], 0.28, delta=0.015)
        self.assertAlmostEqual(data["x_min"] + data["x_max"], 0.0, delta=1e-4)
        self.assertTrue(data["has_landmarks"])


if __name__ == "__main__":
    unittest.main()
