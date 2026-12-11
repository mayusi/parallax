"""Pure-Python + headless Blender 5.2 tests for kit/blender/lod_chain.py."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import lod_chain as LC  # noqa: E402

try:
    import cad_check  # noqa: E402

    _DETECTED_BLENDER = cad_check.blender()
except Exception:
    _DETECTED_BLENDER = None

BLENDER = _DETECTED_BLENDER or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class TestLodChainPure(unittest.TestCase):
    def test_screen_error_px_physics(self):
        self.assertEqual(LC.screen_error_px(0.0, 14000.0), 0.0)
        # v7.0 C5 fix: zero or sub-1e-5 mm BVH precision noise at dist=0 must yield 0.0, never Infinity
        self.assertEqual(LC.screen_error_px(0.0, 0.0), 0.0)
        self.assertEqual(LC.screen_error_px(1e-6, 0.0), 0.0)
        self.assertEqual(LC.screen_error_px(1e-5, 0.0), 0.0)
        self.assertTrue(math.isinf(LC.screen_error_px(2.0, 0.0)))

        # At 150 studs (42000 mm), fov=50 deg, 1080p: frustum_h = 2*42000*tan(25 deg) ~= 39169.84 mm
        err = LC.screen_error_px(10.0, 42000.0, fov_deg=50.0, viewport_h=1080)
        expected = (10.0 / (2.0 * 42000.0 * math.tan(math.radians(25.0)))) * 1080.0
        self.assertAlmostEqual(err, expected, places=6)

        # Monotonicity: larger deviation -> larger error; farther distance -> smaller error
        self.assertGreater(LC.screen_error_px(20.0, 42000.0), err)
        self.assertLess(LC.screen_error_px(10.0, 98000.0), err)

        # Round-trip with inverse helper
        max_dev = LC.max_dev_mm_for_screen_error(1.0, 42000.0, fov_deg=50.0, viewport_h=1080)
        self.assertAlmostEqual(LC.screen_error_px(max_dev, 42000.0, fov_deg=50.0, viewport_h=1080), 1.0, places=6)

        with self.assertRaises(ValueError):
            LC.screen_error_px(1.0, -5.0)
        with self.assertRaises(ValueError):
            LC.screen_error_px(1.0, 1000.0, fov_deg=0.0)
        with self.assertRaises(ValueError):
            LC.screen_error_px(1.0, 1000.0, viewport_h=0)

    def test_default_lod_specs_studs_and_meters(self):
        hero_studs = LC.default_lod_specs(tier="hero", unit_scale="studs")
        self.assertEqual(len(hero_studs), 4)
        self.assertEqual([s["name"] for s in hero_studs], ["LOD0", "LOD1", "LOD2", "LOD3"])
        self.assertEqual([s["ratio"] for s in hero_studs], [1.0, 0.5, 0.22, 0.08])
        self.assertEqual([s["distance_studs"] for s in hero_studs], [50.0, 150.0, 350.0, 700.0])
        self.assertEqual([s["distance_mm"] for s in hero_studs], [14000.0, 42000.0, 98000.0, 196000.0])
        self.assertEqual([s["distance_units"] for s in hero_studs], [50.0, 150.0, 350.0, 700.0])
        for s in hero_studs:
            self.assertLessEqual(s["max_screen_err_px"], 1.0)
            self.assertGreater(s["max_screen_err_px"], 0.0)

        hero_m = LC.default_lod_specs(tier="hero", unit_scale="meters")
        self.assertEqual([s["distance_mm"] for s in hero_m], [14000.0, 42000.0, 98000.0, 196000.0])
        self.assertEqual([s["distance_units"] for s in hero_m], [14.0, 42.0, 98.0, 196.0])

        with self.assertRaises(ValueError):
            LC.default_lod_specs(tier="nonexistent_tier")

    def test_cluster_micro_parts_groups_smds_and_bolts_without_board(self):
        boxes = [
            # Index 0: Large hero PCB plate (240mm x 180mm x 2mm) -> NOT micro
            ((0.0, 0.0, 0.0), (240.0, 180.0, 2.0)),
            # Indices 1..4: Dense 0603 SMD row spaced 3mm apart (gap <= 6mm)
            ((10.0, 10.0, 2.0), (12.0, 11.0, 2.8)),
            ((15.0, 10.0, 2.0), (17.0, 11.0, 2.8)),
            ((20.0, 10.0, 2.0), (22.0, 11.0, 2.8)),
            ((25.0, 10.0, 2.0), (27.0, 11.0, 2.8)),
            # Index 5: Isolated single bolt far away -> ignored with default min_cluster_size=2
            ((200.0, 150.0, 2.0), (204.0, 154.0, 6.0)),
            # Indices 6..8: Separate cooling fin / bolt cluster at Y=100
            {"min": (50.0, 100.0, 2.0), "max": (55.0, 102.0, 8.0)},
            {"min": (58.0, 100.0, 2.0), "max": (63.0, 102.0, 8.0)},
            {"min": (66.0, 100.0, 2.0), "max": (71.0, 102.0, 8.0)},
        ]
        clusters = LC.cluster_micro_parts(boxes, min_size_mm=8.0, cluster_gap_mm=6.0)
        self.assertEqual(clusters, [[1, 2, 3, 4], [6, 7, 8]])

        # Also check 6-tuple flat box format
        flat_boxes = [(0, 0, 0, 2, 2, 2), (4, 0, 0, 6, 2, 2)]
        self.assertEqual(LC.cluster_micro_parts(flat_boxes, min_size_mm=8.0, cluster_gap_mm=6.0), [[0, 1]])
        self.assertEqual(LC.cluster_micro_parts([]), [])


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import lod_chain as LC
import topo_audit as TA


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def build_hero_mesh(name="HeroProp"):
    bm = bmesh.new()
    # Symmetric beveled dome + flanged cylinder body (~4,000+ tris) with clean UVs & seams
    ret_body = bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=24, radius=1.0)
    bmesh.ops.scale(bm, vec=(1.0, 0.75, 0.65), verts=ret_body["verts"])

    ret_flange = bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=48, radius1=0.65, radius2=0.52, depth=0.9
    )
    bmesh.ops.translate(bm, verts=ret_flange["verts"], vec=(0.0, 0.0, 0.75))

    # Triangulate only n-gon caps (> 4 verts)
    ngons = [f for f in bm.faces if len(f.verts) > 4]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")

    bm.normal_update()
    cos_sharp = math.cos(math.radians(35.0))
    for e in bm.edges:
        if len(e.link_faces) == 2 and e.link_faces[0].normal.dot(e.link_faces[1].normal) < cos_sharp:
            e.smooth = False
            e.seam = True
        else:
            e.smooth = True
    # Also mark an explicit X=0 UV seam
    for e in bm.edges:
        if abs(e.verts[0].co.x) < 1e-4 and abs(e.verts[1].co.x) < 1e-4 and e.verts[0].co.y < 0.0:
            e.seam = True

    uv_layer = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for loop in f.loops:
            co = loop.vert.co
            u = (math.atan2(co.y, co.x) / (2.0 * math.pi)) % 1.0
            v = max(0.0, min(1.0, (co.z + 1.0) * 0.45))
            loop[uv_layer].uv = (u, v)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    mat = bpy.data.materials.new("HeroMat")
    me.materials.append(mat)
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_smd_cluster(count=24, unit_scale="studs"):
    objs = []
    mat = bpy.data.materials.new("SMDMat")
    # Each micro SMD is ~3mm x 2mm x 1.5mm in studs (3 / 280 ~= 0.0107 studs), subdivided for realistic micro tris
    sx, sy, sz = 3.0 / 280.0, 2.0 / 280.0, 1.5 / 280.0
    step_x = 5.0 / 280.0  # 2mm gap <= 6mm
    step_y = 4.0 / 280.0
    for i in range(count):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True)
        bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts[:])
        me = bpy.data.meshes.new(f"SMD_{i:02d}")
        bm.to_mesh(me)
        bm.free()
        me.materials.append(mat)
        o = bpy.data.objects.new(f"SMD_{i:02d}", me)
        col = i % 6
        row = i // 6
        o.location = (col * step_x, row * step_y, 0.02)
        bpy.context.scene.collection.objects.link(o)
        objs.append(o)
    bpy.context.view_layer.update()
    return objs


clear_scene()
hero = build_hero_mesh()
glb_dir = os.path.join(OUT_DIR, "glb")
chain = LC.build_lod_chain(
    hero,
    unit_scale="studs",
    lock_uv_seams=True,
    lock_symmetry=True,
    out_dir=glb_dir,
    export_glb=True,
)

# Also verify metric scale LOD chain runs cleanly
chain_m = LC.build_lod_chain(
    hero,
    unit_scale="meters",
    lock_uv_seams=True,
    lock_symmetry=True,
    export_glb=False,
)

# Also verify LOD0 dist=0.0 produces err_px=0.0 and all_pass_screen_error=True (v7.0 C5 fix)
zero_dist_tiers = [
    {"name": "LOD0", "ratio": 1.0, "distance_mm": 0.0, "max_screen_err_px": 0.5},
    {"name": "LOD1", "ratio": 0.5, "distance_mm": 42000.0, "max_screen_err_px": 0.75},
    {"name": "LOD2", "ratio": 0.22, "distance_mm": 98000.0, "max_screen_err_px": 0.9},
]
chain_zero_dist = LC.build_lod_chain(
    hero,
    tiers=zero_dist_tiers,
    unit_scale="studs",
    lock_uv_seams=True,
    lock_symmetry=True,
    export_glb=False,
)

# Verify GLB magic headers
glb_headers = {}
for lv in chain["levels"]:
    p = lv["glb_path"]
    with open(p, "rb") as fh:
        glb_headers[lv["name"]] = fh.read(4).decode("ascii", errors="replace")

# Test micro-part clustering + proxy collapse
smds = build_smd_cluster(count=24, unit_scale="studs")
boxes_mm = LC.object_boxes_mm(smds, unit_scale="studs")
clusters = LC.cluster_micro_parts(boxes_mm, min_size_mm=8.0, cluster_gap_mm=6.0)
proxy = LC.build_micro_proxy(smds, name="SMD_Cluster_Proxy", unit_scale="studs", max_tris=24)
proxy_audit = TA.audit_object(proxy, profile="hardsurface")

# Also test card mode (max_tris=4)
card_proxy = LC.build_micro_proxy(smds, name="SMD_Card_Proxy", unit_scale="studs", max_tris=4)

payload = {
    "status": "ok",
    "base_tris": chain["base_tris"],
    "symmetry_detected": chain["symmetry_detected"],
    "symmetry_axis": chain["symmetry_axis"],
    "all_pass_screen_error": chain["all_pass_screen_error"],
    "levels": [
        {k: v for k, v in lv.items() if k != "object"}
        for lv in chain["levels"]
    ],
    "glb_headers": glb_headers,
    "metric_mm_per_unit": chain_m["mm_per_unit"],
    "metric_levels_count": len(chain_m["levels"]),
    "zero_dist_lod0_err_px": chain_zero_dist["levels"][0]["screen_error_px"],
    "zero_dist_all_pass": chain_zero_dist["all_pass_screen_error"],
    "micro_clusters": clusters,
    "proxy": {
        "name": proxy.name,
        "source_count": int(proxy["kit_source_count"]),
        "source_tris": int(proxy["kit_source_tris"]),
        "proxy_tris": int(proxy["kit_proxy_tris"]),
        "has_uvs": bool(proxy.data.uv_layers),
        "ngons": proxy_audit["arity"]["ngons"],
        "quad_rate": proxy_audit["arity"]["quad_rate"],
        "sharp_seam_sync": proxy_audit["sharp_seam"]["sync_rate"],
    },
    "card_proxy_tris": int(card_proxy["kit_proxy_tris"]),
}
print("LOD_CHAIN_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestLodChainBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="parallax_lod_test_")
        out_dir = cls._tmpdir.name
        driver = os.path.join(out_dir, "_lod_driver.py")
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
                ROOT,
                out_dir,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        cls.proc = proc
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("LOD_CHAIN_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender LOD test failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("LOD_CHAIN_RESULT ") :])

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_lod_levels_generated_with_monotonic_reduction_and_uv_lock(self):
        levels = self.data["levels"]
        self.assertEqual(len(levels), 4)
        self.assertEqual([lv["name"] for lv in levels], ["LOD0", "LOD1", "LOD2", "LOD3"])
        self.assertTrue(self.data["symmetry_detected"])
        self.assertTrue(self.data["all_pass_screen_error"])

        tris = [lv["tris"] for lv in levels]
        self.assertEqual(tris[0], self.data["base_tris"])
        self.assertGreater(tris[0], tris[1])
        self.assertGreater(tris[1], tris[2])
        self.assertGreater(tris[2], tris[3])

        for lv in levels:
            self.assertEqual(lv["ngons"], 0)
            self.assertTrue(lv["has_uvs"])
            self.assertTrue(lv["uv_seams_locked"])
            self.assertTrue(lv["pass_screen_error"], f"{lv['name']} failed screen error: {lv}")
            self.assertLessEqual(lv["screen_error_px"], lv["max_screen_err_px"] + 1e-6)
            self.assertIsNotNone(lv["glb_path"])
            self.assertGreater(lv["glb_bytes"], 100)
            self.assertEqual(self.data["glb_headers"][lv["name"]], "glTF")

        self.assertEqual(self.data["metric_mm_per_unit"], 1000.0)
        self.assertEqual(self.data["metric_levels_count"], 4)
        self.assertEqual(self.data["zero_dist_lod0_err_px"], 0.0)
        self.assertTrue(self.data["zero_dist_all_pass"])

    def test_micro_part_proxy_reduction(self):
        self.assertEqual(self.data["micro_clusters"], [list(range(24))])
        px = self.data["proxy"]
        self.assertEqual(px["source_count"], 24)
        self.assertGreater(px["source_tris"], 1000)
        self.assertLessEqual(px["proxy_tris"], 24)
        self.assertEqual(px["proxy_tris"], 12)
        self.assertTrue(px["has_uvs"])
        self.assertEqual(px["ngons"], 0)
        self.assertEqual(px["quad_rate"], 1.0)
        self.assertEqual(px["sharp_seam_sync"], 1.0)
        self.assertEqual(self.data["card_proxy_tris"], 2)


if __name__ == "__main__":
    unittest.main()
