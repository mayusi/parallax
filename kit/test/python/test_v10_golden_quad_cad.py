"""Unit + Live Blender 5.2 / build123d tests for the v10.0 Core CAD Human-Quad Engine.

Covers:
  1. Pure-Python test of ``topo_holes.build_2d_multi_hole_quad_layout`` on a curved ergonomic
     handle outline with 3 circular counterbore holes (0 n-gons, >= 85% quads, concentric
     quad collars around all 3 holes, exact area preservation, manifold half-edges).
  2. Pure-Python test of ``rbx_materials.calibrate_scan_relief`` organic wood relief calibration.
  3. Live Blender 5.2 + build123d CPU test of ``rbx.Asset(..., low=True, clean_cad_topo=True)``
     building a crowned walnut grip scale with 3 circular screw counterbores + 2 grip flutes:
     verifies spider-web Delaunay fans are eliminated (quad_rate >= 0.85, 0 n-gons, 0 non-manifold,
     p95_dev_mm < 0.08, clean_topo metrics recorded in ``a.design["cad"]``).
  4. Live ``rbx.Asset.build()`` + ``game_fidelity`` check confirming calibrated ``Wood066``
     passes strict ``game_fidelity <= 3`` close-up shading faults and preserves quads in ``.blend``.
  5. Safety rollback test verifying ``cad_retopo.retopo_cad_low_mesh(..., max_dev_mm=1e-6)``
     rolls back bit-for-bit cleanly with ``applied=False, rolled_back=True``.
"""

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import cad_check  # noqa: E402
import rbx_materials  # noqa: E402
import rbx_scans  # noqa: E402
import tools  # noqa: E402
import topo_holes  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
CAD_PY = tools.env_python("cad")
HAS_WOOD066 = "Wood066" in rbx_scans.available()


def _curved_handle_outline_ccw():
    """Generate a smooth curved ergonomic handle outline (60+ verts, CCW)."""
    top = np.array(
        [(-0.5, 17.8), (8.5, 21.2), (18.5, 22.8), (32.5, 21.2), (46.5, 17.6), (59.0, 11.8), (67.8, 5.2)],
        dtype=np.float64,
    )
    bot = np.array(
        [(66.2, -14.8), (55.5, -10.8), (43.5, -7.8), (31.5, -8.8), (19.5, -4.4), (6.8, -9.6), (-0.8, -7.2)],
        dtype=np.float64,
    )

    def _interp(pts, sub=4):
        out = []
        for i in range(len(pts) - 1):
            for k in range(sub):
                t = k / float(sub)
                out.append((1.0 - t) * pts[i] + t * pts[i + 1])
        out.append(pts[-1])
        return np.array(out, dtype=np.float64)

    c_top = _interp(top, 4)
    c_right = _interp(np.array([top[-1], (70.0, -4.5), bot[0]], dtype=np.float64), 4)[1:-1]
    c_bot = _interp(bot, 4)
    c_left = _interp(np.array([bot[-1], top[0]], dtype=np.float64), 5)[1:-1]
    outer = np.vstack([c_top, c_right, c_bot, c_left])
    if topo_holes._signed_area_2d(outer) < 0.0:
        outer = outer[::-1].copy()
    return outer


def _circle_cw(cx: float, cy: float, r: float, n: int = 20) -> np.ndarray:
    angs = np.linspace(0.0, -2.0 * math.pi, n, endpoint=False)
    return np.column_stack([cx + r * np.cos(angs), cy + r * np.sin(angs)])


class TestV10GoldenQuadPurePython(unittest.TestCase):
    def test_2d_multi_hole_quad_layout_curved_handle_3_counterbores(self):
        outer = _curved_handle_outline_ccw()
        holes = [
            _circle_cw(6.5, 8.2, 6.05, n=24),
            _circle_cw(32.5, 6.2, 3.75, n=18),
            _circle_cw(56.5, -2.0, 3.75, n=18),
        ]
        res = topo_holes.build_2d_multi_hole_quad_layout(outer, holes, ring_width_ratio=0.35)
        stats = res["stats"]

        self.assertEqual(stats["num_ngons"], 0)
        self.assertGreaterEqual(stats["quad_rate"], 0.85, f"Expected >=85% quads, got {stats}")
        self.assertEqual(stats["hole_count"], 3)
        self.assertEqual(len(res["hole_collar_rings"]), 3)
        for ring_vids, hole_pts in zip(res["hole_collar_rings"], holes):
            self.assertEqual(len(ring_vids), len(hole_pts))
        self.assertEqual(stats["collar_quads"], sum(len(h) for h in holes))

        verts = np.asarray(res["verts_2d"], dtype=np.float64)
        # Verify pinned outer & hole coordinates preserved at exact input indices
        np.testing.assert_allclose(verts[: len(outer)], outer, atol=1e-9)

        # Verify all faces are CCW positive-area quads/tris, exact area conservation, manifold half-edges
        all_faces = list(res["quads"]) + list(res["tris"])
        self.assertEqual(len(all_faces), stats["num_quads"] + stats["num_tris"])
        expected_area = topo_holes._signed_area_2d(outer) + sum(topo_holes._signed_area_2d(h) for h in holes)
        mesh_area = 0.0
        half_edges: dict[tuple[int, int], int] = {}
        for f in all_faces:
            self.assertIn(len(f), (3, 4))
            a_f = topo_holes._signed_area_2d(verts[list(f)])
            self.assertGreater(a_f, 0.0, f"Found inverted/degenerate face: {f}")
            mesh_area += a_f
            m = len(f)
            for k in range(m):
                he = (f[k], f[(k + 1) % m])
                half_edges[he] = half_edges.get(he, 0) + 1
        self.assertAlmostEqual(mesh_area, expected_area, places=4)
        self.assertTrue(all(cnt == 1 for cnt in half_edges.values()), "Duplicate directed half-edge detected")

    def test_organic_wood_scan_relief_calibration(self):
        self.assertTrue(rbx_materials.is_organic_wood_scan("Wood066"))
        self.assertTrue(rbx_materials.is_organic_wood_scan("wood049"))
        self.assertFalse(rbx_materials.is_organic_wood_scan("Metal008"))
        self.assertFalse(rbx_materials.is_organic_wood_scan(None))

        # Default organic wood scan relief is capped cleanly even when scan_mix is high
        r_wood_def = rbx_materials.calibrate_scan_relief("Wood066", scan_mix=0.78, relief=None)
        self.assertGreater(r_wood_def, 0.0)
        self.assertLessEqual(r_wood_def, rbx_materials.ORGANIC_WOOD_RELIEF_CAP)

        # Explicit caller relief override is honored; relief_cap still clamps if specified
        self.assertAlmostEqual(rbx_materials.calibrate_scan_relief("Wood066", scan_mix=0.78, relief=0.12), 0.12)
        self.assertAlmostEqual(
            rbx_materials.calibrate_scan_relief("Wood066", scan_mix=0.78, relief=0.12, relief_cap=0.04), 0.04
        )
        # Non-wood scans keep scan_mix default
        self.assertAlmostEqual(rbx_materials.calibrate_scan_relief("Metal008", scan_mix=0.35, relief=None), 0.35)


_BLENDER_DRIVER = r"""
import hashlib
import json
import math
import os
import sys

TMP = sys.argv[sys.argv.index("--") + 1]
ROOT = sys.argv[sys.argv.index("--") + 2]
RUN_BUILD = sys.argv[sys.argv.index("--") + 3] == "1"

os.environ["KIT_BUILD"] = os.path.join(TMP, "kit_build")
os.environ["KIT_CYCLES_DEVICE"] = "CPU"
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import bmesh
import bpy
import cad_retopo
import rbx

CAD_CROWNED_GRIP = r'''
import math

dcx, dcy, dcz = 52.0, 6.0, 33.0
drx, dry, drz = 60.8, 56.0, 105.0

def dome_x(z, y):
    dy = (y - dcy) / dry
    dz = (z - dcz) / drz
    return -dcx + drx * math.sqrt(max(0.05, 1.0 - dy * dy - dz * dz))

scale_top = [
    (-0.5, 17.8), (8.5, 21.2), (18.5, 22.8), (32.5, 21.2),
    (46.5, 17.6), (59.0, 11.8), (67.8, 5.2),
]
scale_bot = [
    (66.2, -14.8), (55.5, -10.8), (43.5, -7.8), (31.5, -8.8),
    (19.5, -4.4), (6.8, -9.6), (-0.8, -7.2),
]
pln_yz = Plane(origin=(0, 0, 0), x_dir=(0, 0, 1), y_dir=(0, 1, 0))
with BuildPart() as bp_blank:
    with BuildSketch(pln_yz):
        with BuildLine():
            Spline(scale_top)
            ThreePointArc(scale_top[-1], (70.0, -4.5), scale_bot[0])
            Spline(scale_bot)
            Line(scale_bot[-1], scale_top[0])
        make_face()
    extrude(amount=-12.0)

blank = Pos(2.05, 0.0, 0.0) * bp_blank.part
dome = Pos(-dcx, dcy, dcz) * scale(Sphere(1.0), (drx, dry, drz))
part = blank & dome

outer_edges = [e for e in part.edges() if e.center().X > 2.7]
if outer_edges:
    try:
        res = fillet(outer_edges, 1.25)
        if res is not None:
            part = res
    except Exception:
        pass

# 3 circular screw counterbores
for cz, cy, cr in ((6.5, 8.2, 5.8), (32.5, 6.2, 3.6), (56.5, -2.0, 3.6)):
    xc = dome_x(cz, cy)
    cb = Pos(xc - 1.7 + 4.0, cy, cz) * Rot(0, 90, 0) * Cylinder(cr, 8.0)
    part = part - cb

# 2 grip flutes
for fz in (21.0, 44.0):
    fy = 6.0 - 0.16 * (fz - 25.0)
    xf = dome_x(fz, fy)
    cyl = Pos(xf + 0.60, fy, fz) * Rot(68.0, 0.0, 0.0) * Cylinder(1.15, 22.0)
    part = part - cyl
'''


def _mesh_digest(obj):
    h = hashlib.sha256()
    verts = [(round(v.co.x, 7), round(v.co.y, 7), round(v.co.z, 7)) for v in obj.data.vertices]
    polys = [tuple(p.vertices) for p in obj.data.polygons]
    h.update(json.dumps({"v": verts, "p": polys}).encode("utf-8"))
    return h.hexdigest(), len(verts), len(polys)


out = {}

# 1. Live crowned 3-counterbore + 2-flute walnut grip scale via Asset(..., low=True, clean_cad_topo=True)
a = rbx.Asset(
    "v10_walnut_grip_test",
    ground=False,
    low=6000,
    clean_cad_topo=True,
    tex=512,
    quality="prop",
)
a.real_scale(140.0)
mat_kwargs = {
    "color": (0.145, 0.060, 0.020),
    "metal": 0.0,
    "rough": 0.38,
    "vary": 0.14,
    "life": "light",
}
if RUN_BUILD:
    mat_kwargs.update({"scan": "Wood066", "scan_mix": 0.78, "scan_m": 0.14})
a.material("walnut_grip", **mat_kwargs)

obj_low = a.cad(
    "GripScaleR",
    CAD_CROWNED_GRIP,
    "walnut_grip",
    group="main",
    tol=0.05,
    angle=6.0,
    low={"tol": 0.40, "angle": 15.0},
)
clean_entry = a.design["cad"][-1].get("clean_topo")
bm_chk = bmesh.new()
bm_chk.from_mesh(obj_low.data)
nf = len(bm_chk.faces)
nq = sum(1 for f in bm_chk.faces if len(f.verts) == 4)
nn = sum(1 for f in bm_chk.faces if len(f.verts) > 4)
nm = sum(1 for e in bm_chk.edges if not e.is_manifold)
bm_chk.free()

out["crowned_grip"] = {
    "clean_topo": clean_entry,
    "mat_relief": a.mats["walnut_grip"].get("relief"),
    "mesh_faces": nf,
    "mesh_quads": nq,
    "mesh_ngons": nn,
    "mesh_non_manifold": nm,
    "mesh_quad_rate": round(nq / max(nf, 1), 4),
}

# 2. Safety rollback test on a copy with impossibly tight max_dev_mm=1e-6
raw_copy = obj_low.copy()
raw_copy.data = obj_low.data.copy()
# Re-triangulate copy so retopo actually runs and hits deviation rollback gate
bm_t = bmesh.new()
bm_t.from_mesh(raw_copy.data)
bmesh.ops.triangulate(bm_t, faces=bm_t.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
bm_t.to_mesh(raw_copy.data)
bm_t.free()
raw_copy.data.update()

high_ref = next((o for o, _g in a._high_parts if o.name == "GripScaleR~high"), None)
dig_before, nv_before, np_before = _mesh_digest(raw_copy)
rb_res = cad_retopo.retopo_cad_low_mesh(raw_copy, high_obj=high_ref, max_dev_mm=1e-6, mm_per_unit=140.0)
dig_after, nv_after, np_after = _mesh_digest(raw_copy)
bpy.data.objects.remove(raw_copy, do_unlink=True)

out["rollback"] = {
    "res": rb_res,
    "bit_identical": (dig_before == dig_after) and (nv_before == nv_after) and (np_before == np_after),
    "nv_before": nv_before,
    "nv_after": nv_after,
    "np_before": np_before,
    "np_after": np_after,
}

# 3. Full build + game_fidelity verification with calibrated Wood066 + quad preservation in saved .blend
if RUN_BUILD:
    build_res = a.build()
    gf = (build_res.get("facts") or {}).get("game_fidelity") if isinstance(build_res, dict) else {}
    blend_path = os.path.join(os.environ["KIT_BUILD"], "models", "v10_walnut_grip_test.blend")
    bpy.ops.wm.open_mainfile(filepath=blend_path)
    saved_stats = {}
    for o in bpy.data.objects:
        if o.type == "MESH" and not o.hide_render:
            sf = len(o.data.polygons)
            sq = sum(1 for p in o.data.polygons if len(p.vertices) == 4)
            sn = sum(1 for p in o.data.polygons if len(p.vertices) > 4)
            saved_stats[o.name] = {
                "faces": sf,
                "quads": sq,
                "ngons": sn,
                "quad_rate": round(sq / max(sf, 1), 4),
            }
    close_info = (gf or {}).get("close") or {}
    out["build_fidelity"] = {
        "status": build_res.get("status") if isinstance(build_res, dict) else None,
        "close_faults": close_info.get("faults"),
        "close_limit": close_info.get("limit"),
        "close_pass": close_info.get("pass"),
        "normal_pass": ((gf or {}).get("normal") or {}).get("pass"),
        "normal_p95_deg": ((gf or {}).get("normal") or {}).get("p95"),
        "saved_blend_meshes": saved_stats,
    }

print("V10_GOLDEN_QUAD_RESULT " + json.dumps(out))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
@unittest.skipUnless(CAD_PY, "cad env not set up")
class TestV10GoldenQuadBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="test_v10_golden_quad_") as tmp:
            driver = os.path.join(tmp, "driver.py")
            with open(driver, "w", encoding="utf-8") as fh:
                fh.write(_BLENDER_DRIVER)
            proc = subprocess.run(
                [
                    BLENDER,
                    "-b",
                    "--factory-startup",
                    "--python-exit-code",
                    "2",
                    "-P",
                    driver,
                    "--",
                    tmp,
                    ROOT,
                    "1" if HAS_WOOD066 else "0",
                    "--no-preview",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("V10_GOLDEN_QUAD_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (code {proc.returncode}):\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}"
            )
        cls.data = json.loads(line[len("V10_GOLDEN_QUAD_RESULT ") :])

    def test_crowned_walnut_grip_3_counterbores_quad_retopo(self):
        g = self.data["crowned_grip"]
        ct = g["clean_topo"]
        self.assertIsNotNone(ct, "Expected clean_topo stats recorded in a.design['cad']")
        self.assertTrue(ct["applied"], ct)
        self.assertFalse(ct["rolled_back"], ct)
        self.assertGreaterEqual(ct["quad_rate_after"], 0.85, ct)
        self.assertGreater(ct["quad_rate_after"], ct["quad_rate_before"])
        self.assertEqual(ct["ngons_after"], 0)
        self.assertEqual(ct["non_manifold_after"], 0)
        self.assertLess(ct["p95_dev_mm"], 0.08, ct)
        self.assertGreaterEqual(ct["crowned_patches_retopod"], 1)
        self.assertEqual(g["mesh_ngons"], 0)
        self.assertEqual(g["mesh_non_manifold"], 0)
        self.assertGreaterEqual(g["mesh_quad_rate"], 0.85)

    def test_retopo_cad_low_mesh_safety_rollback_bit_exact(self):
        rb = self.data["rollback"]
        res = rb["res"]
        self.assertFalse(res["applied"], res)
        self.assertTrue(res["rolled_back"], res)
        self.assertTrue(res.get("reason"), res)
        self.assertTrue(rb["bit_identical"], "Rollback must restore mesh vertices and polygons bit-for-bit")

    @unittest.skipUnless(HAS_WOOD066, "Wood066 scan not present in local cache")
    def test_calibrated_wood066_game_fidelity_and_blend_quads(self):
        g = self.data["crowned_grip"]
        self.assertLessEqual(g["mat_relief"], rbx_materials.ORGANIC_WOOD_RELIEF_CAP)

        bf = self.data["build_fidelity"]
        self.assertEqual(bf["status"], "pass", bf)
        self.assertTrue(bf["close_pass"], bf)
        self.assertLessEqual(bf["close_faults"], 3, bf)
        self.assertTrue(bf["normal_pass"], bf)

        saved = bf["saved_blend_meshes"]
        self.assertTrue(saved, "Expected visible LOW mesh in saved .blend")
        for m_name, st in saved.items():
            self.assertEqual(st["ngons"], 0, f"{m_name} has n-gons in saved .blend: {st}")
            self.assertGreaterEqual(st["quad_rate"], 0.85, f"{m_name} lost quads in saved .blend: {st}")


if __name__ == "__main__":
    unittest.main()
