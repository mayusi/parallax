"""Unit & Blender 5.2 integration tests for kit/blender/collision_build.py (Phase 6.2)."""

import math
import os
import sys
import tempfile
import time
import unittest

import numpy as np

_KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_BLENDER_DIR = os.path.join(_KIT_DIR, "blender")
if _BLENDER_DIR not in sys.path:
    sys.path.insert(0, _BLENDER_DIR)

import collision_build as cb  # noqa: E402

try:
    import bpy  # type: ignore
except ImportError:
    bpy = None


def _make_l_bracket_mesh(arm_len=2.0, thickness=0.45, depth=0.6):
    """Build a watertight concave L-bracket mesh (closed solid from two fused boxes)."""
    # L-shape polygon in XY extruded along Z in [0, depth]:
    # (0,0) -> (arm_len, 0) -> (arm_len, thickness) -> (thickness, thickness) -> (thickness, arm_len) -> (0, arm_len)
    poly_xy = [
        (0.0, 0.0),
        (arm_len, 0.0),
        (arm_len, thickness),
        (thickness, thickness),
        (thickness, arm_len),
        (0.0, arm_len),
    ]
    n = len(poly_xy)
    verts = []
    for x, y in poly_xy:
        verts.append((x, y, 0.0))
    for x, y in poly_xy:
        verts.append((x, y, depth))
    verts = np.asarray(verts, dtype=np.float64)

    # Bottom cap (z=0, normal -Z) split cleanly at inner corner idx 3:
    # quads (0,1,2,3) and (0,3,4,5) -> clockwise for -Z
    tris = [
        # Bottom (-Z)
        (0, 2, 1), (0, 3, 2),
        (0, 4, 3), (0, 5, 4),
        # Top (+Z, counter-clockwise)
        (n + 0, n + 1, n + 2), (n + 0, n + 2, n + 3),
        (n + 0, n + 3, n + 4), (n + 0, n + 4, n + 5),
    ]
    # Side walls (outward normals)
    for k in range(n):
        kn = (k + 1) % n
        tris.append((k, kn, n + kn))
        tris.append((k, n + kn, n + k))
    return verts, np.asarray(tris, dtype=np.int64)


def _make_u_channel_mesh(width=2.4, height=1.6, wall=0.4, depth=0.6):
    """Build a watertight concave U-channel mesh in XY extruded along Z."""
    poly_xy = [
        (0.0, 0.0),
        (width, 0.0),
        (width, height),
        (width - wall, height),
        (width - wall, wall),
        (wall, wall),
        (wall, height),
        (0.0, height),
    ]
    n = len(poly_xy)
    verts = np.asarray([(x, y, 0.0) for x, y in poly_xy] + [(x, y, depth) for x, y in poly_xy], dtype=np.float64)
    # Triangulate U-shape into 3 convex rectangles:
    # Bottom bar: (0,1,4,5) -> wait: use explicit triangles (0,1,4),(0,4,5); left leg (0,5,6,7); right leg (1,2,3,4)
    cap_tris = [
        (0, 1, 4), (0, 4, 5),
        (0, 5, 6), (0, 6, 7),
        (1, 2, 3), (1, 3, 4),
    ]
    tris = []
    for a, b, c in cap_tris:
        tris.append((a, c, b))              # Bottom (-Z)
        tris.append((n + a, n + b, n + c))  # Top (+Z)
    for k in range(n):
        kn = (k + 1) % n
        tris.append((k, kn, n + kn))
        tris.append((k, n + kn, n + k))
    return verts, np.asarray(tris, dtype=np.int64)


def _subdivide_mesh(verts, tris, rounds=4):
    """Midpoint-subdivide a closed triangle mesh ``rounds`` times (each round 4x tris)."""
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int64)
    for _ in range(int(rounds)):
        edge_mid = {}
        v_list = v.tolist()
        new_t = []
        for a, b, c in t.tolist():
            mids = []
            for u, w in ((a, b), (b, c), (c, a)):
                key = (u, w) if u < w else (w, u)
                idx = edge_mid.get(key)
                if idx is None:
                    idx = len(v_list)
                    pu, pw = v_list[u], v_list[w]
                    v_list.append([0.5 * (pu[0] + pw[0]), 0.5 * (pu[1] + pw[1]), 0.5 * (pu[2] + pw[2])])
                    edge_mid[key] = idx
                mids.append(idx)
            m0, m1, m2 = mids
            new_t.extend([(a, m0, m2), (m0, b, m1), (m2, m1, c), (m0, m1, m2)])
        v = np.asarray(v_list, dtype=np.float64)
        t = np.asarray(new_t, dtype=np.int64)
    return v, t


class TestPureNumpyCollisionBuild(unittest.TestCase):
    def test_primitive_fit_box_cylinder_capsule(self):
        # 1. Axis-aligned box
        bv, bt = cb._make_box_mesh(np.array([1.0, 2.0, 0.5]), np.eye(3), np.array([0.8, 0.4, 0.3]))
        res_box = cb.fit_primitive_collider(bv, source_tris=bt)
        self.assertTrue(res_box["use_primitive"])
        self.assertEqual(res_box["kind"], "box")
        self.assertLessEqual(res_box["excess_vs_hull"], 0.02)

        # 2. Rotated box (35 deg around Z)
        ang = math.radians(35.0)
        rot = np.array([
            [math.cos(ang), -math.sin(ang), 0.0],
            [math.sin(ang), math.cos(ang), 0.0],
            [0.0, 0.0, 1.0],
        ])
        rbv, rbt = cb._make_box_mesh(np.zeros(3), rot, np.array([1.2, 0.5, 0.25]))
        res_rbox = cb.fit_primitive_collider(rbv, source_tris=rbt)
        self.assertTrue(res_rbox["use_primitive"])
        self.assertEqual(res_rbox["kind"], "box")
        self.assertLessEqual(res_rbox["excess_vs_hull"], 0.05)

        # 3. Cylinder
        cv, ct = cb._make_cylinder_mesh(np.zeros(3), np.eye(3), radius=0.5, half_len=1.2, axis_idx=2, segs=32)
        res_cyl = cb.fit_primitive_collider(cv, source_tris=ct)
        self.assertTrue(res_cyl["use_primitive"])
        self.assertEqual(res_cyl["kind"], "cylinder")
        self.assertLessEqual(res_cyl["excess_vs_hull"], 0.10)

        # 4. Capsule
        pv, pt = cb._make_capsule_mesh(np.zeros(3), np.eye(3), radius=0.45, half_cyl=0.8, axis_idx=2, segs=24, cap_rings=6)
        res_cap = cb.fit_primitive_collider(pv, source_tris=pt)
        self.assertTrue(res_cap["use_primitive"])
        self.assertEqual(res_cap["kind"], "capsule")
        self.assertLessEqual(res_cap["excess_vs_hull"], 0.10)

    def test_concave_l_bracket_and_u_channel_pure_decomposition_and_audit(self):
        lv, lt = _make_l_bracket_mesh()
        prim = cb.fit_primitive_collider(lv, source_tris=lt)
        self.assertFalse(prim["use_primitive"])
        self.assertEqual(prim["kind"], "convex_decomposition")

        hulls = cb.decompose_convex_hulls_pure(lv, lt, max_hulls=8, max_excess_volume=0.35)
        self.assertGreaterEqual(len(hulls), 2)
        self.assertLessEqual(len(hulls), 4)

        audit = cb.audit_collision_fit(lv, hulls, source_tris=lt)
        self.assertTrue(audit["ok"], f"L-bracket audit failed: {audit}")
        self.assertGreaterEqual(audit["coverage"], 0.99)
        self.assertLessEqual(audit["excess_volume"], 0.10)

        # U-channel concave mesh
        uv, ut = _make_u_channel_mesh()
        u_hulls = cb.decompose_convex_hulls_pure(uv, ut, max_hulls=8, max_excess_volume=0.35)
        self.assertGreaterEqual(len(u_hulls), 3)
        u_audit = cb.audit_collision_fit(uv, u_hulls, source_tris=ut)
        self.assertTrue(u_audit["ok"], f"U-channel audit failed: {u_audit}")
        self.assertGreaterEqual(u_audit["coverage"], 0.99)
        self.assertLessEqual(u_audit["excess_volume"], 0.15)

    def test_extreme_point_prefilter_and_5000_tri_concave_speed_accuracy_benchmark(self):
        # Build a 7,168-triangle curved concave U-channel (>5,000 tris)
        uv, ut = _make_u_channel_mesh(width=2.4, height=1.6, wall=0.4, depth=0.6)
        v_dense, t_dense = _subdivide_mesh(uv, ut, rounds=4)
        self.assertGreaterEqual(len(t_dense), 5000)

        # Add smooth non-coplanar curvature along Z so the hull is non-trivial
        v_curved = v_dense.copy()
        v_curved[:, 2] += 0.08 * np.sin(math.pi * v_curved[:, 0] / 2.4) * np.sin(math.pi * v_curved[:, 1] / 1.6)

        # Verify extreme-point prefilter reduces large point cloud <= max_pts deterministically
        pref = cb._extreme_point_prefilter(v_curved, max_pts=256)
        self.assertLessEqual(len(pref), 256)
        self.assertGreaterEqual(len(pref), 8)

        # Benchmark pure-NumPy CPU concave decomposition (no scipy, no coacd, no Blender)
        orig_ch = cb.convex_hull_3d
        try:
            cb.convex_hull_3d = lambda pts, tol=1e-8, **kw: orig_ch(
                pts, tol=tol, use_blender=False, use_scipy=False, **kw
            )
            t0 = time.perf_counter()
            hulls = cb.decompose_convex_hulls_pure(
                v_curved, t_dense, max_hulls=8, max_excess_volume=0.35
            )
            elapsed = time.perf_counter() - t0
        finally:
            cb.convex_hull_3d = orig_ch

        self.assertLess(elapsed, 1.5, f"5,000+ tri concave decomposition too slow on CPU: {elapsed:.3f}s")
        self.assertGreaterEqual(len(hulls), 3)

        audit = cb.audit_collision_fit(v_curved, hulls, source_tris=t_dense)
        self.assertTrue(audit["ok"], f"5,000+ tri curved concave audit failed: {audit}")
        self.assertGreaterEqual(audit["coverage"], 0.99)
        self.assertLessEqual(audit["excess_volume"], 0.35)


@unittest.skipIf(bpy is None, "Blender bpy not available")
class TestBlenderCollisionBuild(unittest.TestCase):
    def test_blender_bmesh_convex_hull_fast_path(self):
        lv, lt = _make_l_bracket_mesh()
        v_dense, t_dense = _subdivide_mesh(lv, lt, rounds=4)  # 5,120 tris
        self.assertGreaterEqual(len(t_dense), 5000)

        t0 = time.perf_counter()
        hv, ht = cb._blender_convex_hull_3d(v_dense)
        dt_hull = time.perf_counter() - t0
        self.assertGreaterEqual(len(hv), 8)
        self.assertGreaterEqual(len(ht), 12)
        self.assertLess(dt_hull, 0.5)

        t1 = time.perf_counter()
        hulls = cb.decompose_convex_hulls_pure(v_dense, t_dense, max_hulls=8, max_excess_volume=0.35)
        dt_decomp = time.perf_counter() - t1
        self.assertLess(dt_decomp, 1.5, f"Blender bmesh 5,000+ tri decomposition too slow: {dt_decomp:.3f}s")
        audit = cb.audit_collision_fit(v_dense, hulls, source_tris=t_dense)
        self.assertTrue(audit["ok"], f"Blender bmesh concave audit failed: {audit}")
        self.assertGreaterEqual(audit["coverage"], 0.99)
    def test_build_collision_hulls_profiles_and_wireframe_preview(self):
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.delete()

        lv, lt = _make_l_bracket_mesh(arm_len=2.2, thickness=0.5, depth=0.65)
        me = bpy.data.meshes.new("LBracket")
        me.from_pydata(lv.tolist(), [], lt.tolist())
        me.update()
        obj = bpy.data.objects.new("LBracket", me)
        bpy.context.scene.collection.objects.link(obj)

        # Unreal 5 naming (UCX_LBracket_01, UCX_LBracket_02)
        res_ue = cb.build_collision_hulls(obj, profile="unreal5", max_hulls=8, use_coacd=False)
        self.assertTrue(res_ue["ok"], f"Blender L-bracket collision failed: {res_ue['audit']}")
        self.assertGreaterEqual(res_ue["hull_count"], 2)
        self.assertTrue(all(n.startswith("UCX_LBracket_") for n in res_ue["collider_names"]))

        # Render wireframe-over-shaded visual proof
        proof_override = os.environ.get("PARALLAX_COLLISION_PROOF_PATH")
        with tempfile.TemporaryDirectory() as tmp:
            out_png = proof_override or os.path.join(tmp, "collision_hull_proof.png")
            saved = cb.render_collision_preview(
                obj,
                res_ue["collider_objects"],
                out_png,
                res=768,
                title="COLLISION BUILD: CONCAVE L-BRACKET (UNREAL5 UCX_)",
                audit=res_ue["audit"],
            )
            self.assertTrue(os.path.isfile(saved))
            self.assertGreater(os.path.getsize(saved), 4096)

        # Godot 4 naming (-col) & Roblox naming (_Col)
        res_gd = cb.build_collision_hulls(obj, profile="godot4", max_hulls=8, use_coacd=False)
        self.assertTrue(all(n.endswith("-col") for n in res_gd["collider_names"]))

        res_rbx = cb.build_collision_hulls(obj, profile="roblox", max_hulls=8, use_coacd=False)
        self.assertTrue(all("_Col_" in n for n in res_rbx["collider_names"]))


if __name__ == "__main__":
    if bpy is not None:
        res = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
        sys.exit(0 if res.result.wasSuccessful() else 1)
    unittest.main()
