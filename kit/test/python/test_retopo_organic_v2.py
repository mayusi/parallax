"""Pure-Python + Blender 5.2 unit & integration tests for retopo_organic.py v2 (Track A4).

Verifies:
  1. Pure-numpy feature-curve extraction (sharp crease loops, high-curvature ridge/valley
     chains, caller 3D landmark polylines) and feature_alignment_score metric.
  2. Landmark-guided organic retopology in Blender 5.2 on a sculpted symmetric visor/creature
     head: significant feature_alignment_score gain over unguided QuadriFlow, 0 n-gons,
     100% watertight bilateral symmetry, <= 0.005 sliver rate, and < 0.2 mm adherence.
"""

import json
import math
import os
import subprocess
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import cad_check  # noqa: E402
import retopo_organic as RO  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
OUT_DIR = os.path.join(ROOT, "build", "_verify_retopo_org_v2")


def _make_creased_grid(nx=8, ny=8, ridge_height=0.35):
    """Build a pure-numpy quad grid with a sharp central roof ridge along x=0."""
    xs = np.linspace(-1.0, 1.0, nx + 1)
    ys = np.linspace(-1.0, 1.0, ny + 1)
    verts = []
    for y in ys:
        for x in xs:
            z = ridge_height * (1.0 - abs(x))
            verts.append((float(x), float(y), float(z)))
    polys = []
    stride = nx + 1
    for j in range(ny):
        for i in range(nx):
            v0 = j * stride + i
            polys.append((v0, v0 + 1, v0 + stride + 1, v0 + stride))
    return np.asarray(verts, dtype=np.float64), polys


class TestRetopoOrganicV2Pure(unittest.TestCase):
    def test_extract_feature_curves_detects_sharp_ridge_and_merges_guides(self):
        verts, polys = _make_creased_grid(nx=8, ny=8, ridge_height=0.55)
        custom_guide = np.array([[-0.5, -0.8, 0.275], [-0.5, 0.0, 0.275], [-0.5, 0.8, 0.275]], dtype=np.float64)
        res = RO.extract_feature_curves_from_mesh_data(
            verts,
            polys,
            angle_deg=28.0,
            curvature_pct=85.0,
            min_chain_edges=3,
            guide_curves=[custom_guide],
        )
        # Central ridge along x=0 has dihedral ~ 57.6 deg > 28 deg -> 8 sharp edges traced into >= 1 chain!
        self.assertGreaterEqual(len(res["sharp_edges"]), 8)
        self.assertGreaterEqual(len(res["auto_curves"]), 1)
        self.assertEqual(len(res["guide_curves"]), 1)
        self.assertEqual(len(res["curves"]), len(res["auto_curves"]) + 1)
        # Extracted auto ridge curve should lie along x ~= 0
        ridge_c = res["auto_curves"][0]
        self.assertLess(float(np.abs(ridge_c[:, 0]).max()), 1e-6)

    def test_compute_feature_alignment_score_aligned_vs_diagonal(self):
        verts, polys = _make_creased_grid(nx=8, ny=8, ridge_height=0.0)
        # Curve aligned directly on grid line x = 0.0
        aligned_curve = np.array([[0.0, -0.9, 0.0], [0.0, 0.0, 0.0], [0.0, 0.9, 0.0]], dtype=np.float64)
        # Diagonal curve at 45 deg across axis-aligned quads
        diag_curve = np.array([[-0.85, -0.85, 0.0], [0.0, 0.0, 0.0], [0.85, 0.85, 0.0]], dtype=np.float64)

        sc_aligned = RO.compute_feature_alignment_score(verts, polys, [aligned_curve], angle_tol_deg=20.0)
        sc_diag = RO.compute_feature_alignment_score(verts, polys, [diag_curve], angle_tol_deg=20.0)
        self.assertGreaterEqual(sc_aligned["score"], 0.98)
        self.assertLess(sc_aligned["mean_angle_deg"], 2.0)
        self.assertLessEqual(sc_diag["score"], 0.15)
        self.assertGreater(sc_diag["mean_angle_deg"], 40.0)

    def test_count_unpaired_poles_pure_grid(self):
        verts, polys = _make_creased_grid(nx=6, ny=6, ridge_height=0.0)
        stats = RO.count_unpaired_poles(verts, polys)
        self.assertEqual(stats["unpaired_total"], 0)
        self.assertEqual(stats["poles_6p"], 0)


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import retopo_organic as RO
import topo_audit as TA


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def build_sculpted_visor_head(name="VisorHead_High"):
    # Build a symmetric organic helmet/creature head with visor recess, brow ridge, and crown crest.
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=5, radius=0.9)
    for v in bm.verts:
        p = v.co.normalized()
        # Base organic cranial silhouette (slightly elongated Y front-back, tapered jaw -Z)
        r = 0.85
        r += 0.08 * math.cos(2.0 * p.y)
        r += 0.05 * math.sin(2.0 * p.z)
        # Sculpted visor recess on front (+Y > 0.35) inside elliptical visor contour
        if p.y > 0.25:
            u = p.x / 0.56
            w = (p.z - 0.10) / 0.24
            d_vis = math.sqrt(u * u + w * w)
            # Soft inward step inside visor + raised rim along d_vis == 1.0
            rim = math.exp(-((d_vis - 1.0) / 0.11) ** 2)
            r += 0.045 * rim
            if d_vis < 1.0:
                r -= 0.055 * (1.0 - d_vis * d_vis) ** 0.75
        # Sculpted brow ridge just above visor
        if p.y > 0.15:
            brow_d = abs(p.z - (0.38 - 0.12 * (p.x ** 2)))
            r += 0.04 * math.exp(-((brow_d) / 0.07) ** 2) * max(0.0, min(1.0, (p.y - 0.15) * 2.5))
        # Sculpted dorsal crown crest along X=0 over top/back
        if p.z > 0.20:
            crest = math.exp(-(abs(p.x) / 0.08) ** 2) * max(0.0, min(1.0, (p.z - 0.20) * 2.0))
            r += 0.055 * crest
        v.co = Vector((p.x * r * 0.92, p.y * r * 1.08, p.z * r * 1.05))
    for f in bm.faces:
        f.smooth = True
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    # Mirror +X half cleanly so the high-poly sculpt itself has exact bilateral X symmetry
    RO._apply_modifier(obj, "MIRROR", use_axis=(True, False, False), use_bisect_axis=(True, False, False), use_clip=True, merge_threshold=1e-4)
    return obj


def build_head_landmarks(high_obj):
    # Build 3D landmark polylines projected cleanly onto VisorHead_High.
    bvh = BVHTree.FromPolygons(
        [v.co for v in high_obj.data.vertices],
        [tuple(p.vertices) for p in high_obj.data.polygons],
        epsilon=1e-6,
    )

    def proj_dir(dx, dy, dz, lock_x0=False):
        d = Vector((dx, dy, dz)).normalized()
        orig = Vector((1e-5 if lock_x0 else 0.0, 0.0, 0.0))
        loc, _n, _i, _dist = bvh.ray_cast(orig, d)
        if loc is None:
            loc, _n, _i, _dist = bvh.find_nearest(d * 0.95)
        return [0.0 if lock_x0 else float(loc.x), float(loc.y), float(loc.z)]

    # 1. Closed bilateral visor rim loop on front (+Y)
    visor_loop = []
    for k in range(49):
        ang = 2.0 * math.pi * (k / 48.0)
        vx = 0.56 * math.cos(ang)
        vz = 0.10 + 0.24 * math.sin(ang)
        vy = math.sqrt(max(0.04, 1.0 - vx * vx - vz * vz))
        visor_loop.append(proj_dir(vx, vy, vz))

    # 2. Sweeping diagonal brow / cheek contour arc across front
    brow_arc = []
    for k in range(25):
        tx = -0.62 + 1.24 * (k / 24.0)
        tz = 0.42 - 0.30 * (tx * tx)
        ty = math.sqrt(max(0.04, 1.0 - tx * tx - tz * tz))
        brow_arc.append(proj_dir(tx, ty, tz))

    # 3. Symmetric jawline / cheek contour sweeping diagonally down toward chin
    jaw_arc = []
    for k in range(25):
        tx = -0.68 + 1.36 * (k / 24.0)
        tz = -0.44 + 0.36 * abs(tx)
        ty = math.sqrt(max(0.04, 1.0 - tx * tx - tz * tz))
        jaw_arc.append(proj_dir(tx, ty, tz))

    return [visor_loop, brow_arc, jaw_arc]


def watertight_stats(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    res = {
        "boundary_edges": sum(1 for e in bm.edges if e.is_boundary),
        "non_manifold_edges": sum(1 for e in bm.edges if not e.is_manifold),
    }
    bm.free()
    return res


def vert_p95_dev_mm(low_obj, high_obj, mm_per_unit=280.0):
    bvh = BVHTree.FromPolygons(
        [v.co for v in high_obj.data.vertices],
        [tuple(p.vertices) for p in high_obj.data.polygons],
        epsilon=1e-6,
    )
    dists = sorted((bvh.find_nearest(v.co)[3] or 0.0) * mm_per_unit for v in low_obj.data.vertices)
    return round(float(dists[min(len(dists) - 1, int(0.95 * len(dists)))]), 4) if dists else 0.0


clear_scene()
high_obj = build_sculpted_visor_head()
landmarks = build_head_landmarks(high_obj)

# Verify extract_feature_curves on the sculpted Blender mesh
feat = RO.extract_feature_curves(high_obj, angle_deg=28.0, curvature_pct=85.0, guide_curves=landmarks)

# A. Unguided baseline retopo
low_unguided = high_obj.copy()
low_unguided.data = high_obj.data.copy()
low_unguided.name = "VisorHead_Unguided"
bpy.context.scene.collection.objects.link(low_unguided)
res_unguided = RO.retopo_organic(
    low_unguided,
    high_obj,
    target_tris=2200,
    symmetry="auto",
    axis="X",
    mm_per_stud=280.0,
    use_feature_guides=False,
    align_landmarks=False,
)
align_unguided = RO.compute_object_feature_alignment(low_unguided, landmarks)

# B. Landmark-guided v2 retopo
low_guided = high_obj.copy()
low_guided.data = high_obj.data.copy()
low_guided.name = "VisorHead_Guided"
bpy.context.scene.collection.objects.link(low_guided)
res_guided = RO.retopo_organic(
    low_guided,
    high_obj,
    target_tris=2200,
    symmetry="auto",
    axis="X",
    mm_per_stud=280.0,
    guide_curves=landmarks,
    use_feature_guides=True,
    align_landmarks=True,
)
align_guided = RO.compute_object_feature_alignment(low_guided, landmarks)
wt_guided = watertight_stats(low_guided)
p95_mm_guided = vert_p95_dev_mm(low_guided, high_obj, mm_per_unit=280.0)

payload = {
    "extracted": {
        "total_curves": len(feat["curves"]),
        "auto_curves": len(feat["auto_curves"]),
        "guide_curves": len(feat["guide_curves"]),
        "feature_edge_count": feat["feature_edge_count"],
    },
    "unguided": {
        "ok": res_unguided["ok"],
        "tris_after": res_unguided["tris_after"],
        "alignment": align_unguided,
    },
    "guided": {
        "ok": res_guided["ok"],
        "symmetric": res_guided["symmetric"],
        "tris_before": res_guided["tris_before"],
        "tris_after": res_guided["tris_after"],
        "feature_alignment_score": res_guided["feature_alignment_score"],
        "alignment": align_guided,
        "landmark_alignment": res_guided["landmark_alignment"],
        "watertight": wt_guided,
        "vert_p95_mm": p95_mm_guided,
        "unpaired_poles_cleanup": res_guided.get("unpaired_poles_cleanup"),
        "sharp_seam_sync_info": res_guided.get("sharp_seam_sync"),
        "audit": res_guided["audit"],
    },
}
print("ORG_V2_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestRetopoOrganicV2Blender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(OUT_DIR, exist_ok=True)
        driver_path = os.path.join(OUT_DIR, "_retopo_org_v2_driver.py")
        with open(driver_path, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
        proc = subprocess.run(
            [
                BLENDER,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "-P",
                driver_path,
                "--",
                ROOT,
                OUT_DIR,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        cls.proc = proc
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("ORG_V2_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("ORG_V2_RESULT ") :])

    def test_feature_extraction_and_guided_alignment_improvement(self):
        ext = self.data["extracted"]
        self.assertEqual(ext["guide_curves"], 3)
        self.assertGreaterEqual(ext["total_curves"], 3)

        ung = self.data["unguided"]["alignment"]
        gld = self.data["guided"]["alignment"]
        la = self.data["guided"]["landmark_alignment"]
        self.assertIsNotNone(la)
        self.assertGreater(la["chains_snapped"], 0)
        self.assertGreater(la["score_after"], la["score_before"])
        # Guided v2 dramatically beats unguided QuadriFlow on landmark loop alignment!
        self.assertGreater(gld["score"], ung["score"] + 0.15, f"Unguided={ung}, Guided={gld}")
        self.assertGreaterEqual(gld["score"], 0.78, f"Guided alignment score too low: {gld}")
        self.assertLess(gld["mean_dist"], ung["mean_dist"])
        self.assertLess(gld["mean_angle_deg"], ung["mean_angle_deg"])

    def test_guided_retopo_preserves_watertight_quads_symmetry_and_adherence(self):
        g = self.data["guided"]
        audit = g["audit"]
        wt = g["watertight"]
        self.assertTrue(g["ok"])
        self.assertTrue(g["symmetric"])
        self.assertLess(g["tris_after"], g["tris_before"])
        self.assertEqual(wt["boundary_edges"], 0)
        self.assertEqual(wt["non_manifold_edges"], 0)
        self.assertEqual(audit["arity"]["ngons"], 0)
        self.assertGreaterEqual(audit["arity"]["quad_rate"], 0.90)
        self.assertGreaterEqual(audit["symmetry"]["rate"], 0.99)
        self.assertLessEqual(audit["slivers"]["share"], 0.005)
        self.assertGreaterEqual(audit["sharp_seam"]["sync_rate"], 0.99)
        self.assertLessEqual(g["vert_p95_mm"], 0.20, f"Vertex p95 deviation too high: {g['vert_p95_mm']} mm")
        self.assertIsNotNone(g["unpaired_poles_cleanup"])
        self.assertLessEqual(
            g["unpaired_poles_cleanup"]["unpaired_after"],
            g["unpaired_poles_cleanup"]["unpaired_before"],
        )


if __name__ == "__main__":
    unittest.main()
