"""Pure-Python + Blender 5.2 tests for kit/blender/atlas_consolidate.py (Phase 5.2)."""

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

import atlas_consolidate as AC  # noqa: E402
import cad_check  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _make_prism(radius=0.05, height=0.08, sides=6):
    verts = []
    for z in (-height * 0.5, height * 0.5):
        for k in range(sides):
            ang = 2.0 * math.pi * k / sides
            verts.append([radius * math.cos(ang), radius * math.sin(ang), z])
    verts = np.array(verts, dtype=np.float64)
    faces = [tuple(range(sides - 1, -1, -1)), tuple(range(sides, 2 * sides))]
    for k in range(sides):
        kn = (k + 1) % sides
        faces.append((k, kn, sides + kn, sides + k))
    return verts, faces


def _rot_matrix(rx, ry, rz):
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return Rz @ Ry @ Rx


class TestAtlasConsolidatePure(unittest.TestCase):
    def test_canonical_signature_rigid_invariance_and_shape_sensitivity(self):
        v0, f0 = _make_prism(radius=0.05, height=0.08, sides=6)
        sig0 = AC.canonical_mesh_signature(v0, f0, tol=1e-3)

        # Arbitrary 3D rotation + translation -> identical signature
        R = _rot_matrix(0.73, 1.42, 2.19)
        v_rot = v0 @ R.T + np.array([12.5, -4.2, 8.9])
        sig_rot = AC.canonical_mesh_signature(v_rot, f0, tol=1e-3)
        self.assertEqual(sig0, sig_rot)

        # Vertex permutation -> identical signature
        perm = np.array([3, 7, 1, 9, 0, 11, 2, 5, 8, 4, 10, 6])
        inv_perm = np.argsort(perm)
        v_perm = v_rot[perm]
        f_perm = [tuple(int(inv_perm[i]) for i in face) for face in f0]
        sig_perm = AC.canonical_mesh_signature(v_perm, f_perm, tol=1e-3)
        self.assertEqual(sig0, sig_perm)

        # Different scale -> different signature
        sig_scaled = AC.canonical_mesh_signature(v0 * 1.15, f0, tol=1e-3)
        self.assertNotEqual(sig0, sig_scaled)

        # Different topology (octagon) -> different signature
        v_oct, f_oct = _make_prism(radius=0.05, height=0.08, sides=8)
        sig_oct = AC.canonical_mesh_signature(v_oct, f_oct, tol=1e-3)
        self.assertNotEqual(sig0, sig_oct)

    def test_detect_shared_instances_bolts_and_plates(self):
        v_bolt, f_bolt = _make_prism(radius=0.04, height=0.06, sides=6)
        records = []
        for i in range(40):
            R = _rot_matrix(0.17 * i, 0.31 * i, 0.53 * i)
            t = np.array([0.2 * (i % 8), 0.2 * (i // 8), 0.1])
            records.append(
                {"name": f"Bolt_{i:02d}", "verts": v_bolt @ R.T + t, "faces": f_bolt, "material": "Steel"}
            )
        for p in range(3):
            v_pl, f_pl = _make_prism(radius=0.5 + 0.2 * p, height=0.05 + 0.02 * p, sides=4)
            records.append({"name": f"Plate_{p}", "verts": v_pl, "faces": f_pl, "material": "Steel"})

        shared = AC.detect_shared_instances(records)
        self.assertEqual(len(shared), 1)
        self.assertEqual(len(shared[0]), 40)

        all_groups = AC.detect_shared_instances(records, include_singletons=True)
        self.assertEqual(len(all_groups), 4)

    def test_cluster_draw_calls_respects_caps_and_materials(self):
        records = []
        # 50 Steel parts of 1,000 tris each = 50,000 tris -> 3 groups under 20k cap
        for i in range(50):
            records.append(
                {
                    "name": f"SteelPart_{i:02d}",
                    "tris": 1000,
                    "material": "Steel",
                    "centroid": [float(i % 10), float(i // 10), 0.0],
                }
            )
        # 10 Polymer parts of 1,500 tris each = 15,000 tris -> 1 group under 20k cap
        for i in range(10):
            records.append(
                {"name": f"PolyPart_{i:02d}", "tris": 1500, "material": "Polymer", "centroid": [0.0, 0.0, float(i)]}
            )

        g_rbx = AC.cluster_draw_calls(records, max_tris_per_group=20000, group_by_material=True)
        self.assertEqual(len(g_rbx), 4)
        for g in g_rbx:
            self.assertLessEqual(g["tris"], 20000)
            self.assertFalse(g["exceeds_cap"])
        self.assertEqual(sum(g["part_count"] for g in g_rbx), 60)

        # Godot/UE5 higher budget packs into just 2 groups (1 per material)
        g_ue = AC.cluster_draw_calls(records, max_tris_per_group=65535, group_by_material=True)
        self.assertEqual(len(g_ue), 2)

        # Oversized single part is flagged cleanly
        g_over = AC.cluster_draw_calls([{"name": "GiantHero", "tris": 25000, "material": "M"}], max_tris_per_group=20000)
        self.assertEqual(len(g_over), 1)
        self.assertTrue(g_over[0]["exceeds_cap"])


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import atlas_consolidate as AC


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_bolt(name, loc, rot, mat):
    bm = bmesh.new()
    # Hex head + washer flange (distinct bolt geometry)
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=6, radius1=0.045, radius2=0.045, depth=0.03)
    ret = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12, radius1=0.06, radius2=0.06, depth=0.008)
    bmesh.ops.translate(bm, verts=ret["verts"], vec=(0.0, 0.0, -0.019))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    obj.rotation_euler = rot
    obj.data.materials.append(mat)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_plate(name, size_xyz, loc, mat):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=size_xyz, verts=bm.verts[:])
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    obj.data.materials.append(mat)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_assembly():
    clear_scene()
    mat_steel = bpy.data.materials.new("Mat_Steel")
    mat_plate = bpy.data.materials.new("Mat_Chassis")
    objs = []
    # 3 distinct hero plates
    objs.append(make_plate("HeroPlate_Main", (1.8, 1.1, 0.08), (0.0, 0.0, 0.0), mat_plate))
    objs.append(make_plate("HeroPlate_Bracket", (0.7, 0.45, 0.12), (0.0, 0.65, 0.08), mat_plate))
    objs.append(make_plate("HeroPlate_Cover", (0.55, 0.35, 0.06), (0.45, -0.25, 0.09), mat_plate))
    # 40 repeated bolts placed across a grid with varied rotations
    for i in range(40):
        row, col = divmod(i, 8)
        loc = (-0.75 + col * 0.21, -0.42 + row * 0.21, 0.06)
        rot = (0.0, 0.0, 0.35 * i)
        objs.append(make_bolt(f"Bolt_{i:02d}", loc, rot, mat_steel))
    bpy.context.view_layer.update()
    return objs


# 1. Naive packing (no instance UV sharing)
objs_naive = build_assembly()
rep_naive = AC.consolidate_atlas(
    objs_naive,
    target_res=1024,
    max_tris_per_group=20000,
    share_instance_uvs=False,
)

# 2. Shared-instance atlas consolidation
objs_shared = build_assembly()
rep_shared = AC.consolidate_atlas(
    objs_shared,
    target_res=1024,
    max_tris_per_group=20000,
    share_instance_uvs=True,
    importance_weights={"HeroPlate_Main": 1.5},
)

# Verify every duplicate bolt UV matches Bolt_00 identically and stays in [0, 1]
bolts = [o for o in objs_shared if o.name.startswith("Bolt_")]
ref_uv = np.empty(len(bolts[0].data.loops) * 2, dtype=np.float64)
bolts[0].data.uv_layers.active.data.foreach_get("uv", ref_uv)
max_dup_diff = 0.0
for b in bolts[1:]:
    cur_uv = np.empty(len(b.data.loops) * 2, dtype=np.float64)
    b.data.uv_layers.active.data.foreach_get("uv", cur_uv)
    max_dup_diff = max(max_dup_diff, float(np.abs(cur_uv - ref_uv).max()))

uv_min, uv_max = 1.0, 0.0
for o in objs_shared:
    buf = np.empty(len(o.data.loops) * 2, dtype=np.float64)
    o.data.uv_layers.active.data.foreach_get("uv", buf)
    uv_min = min(uv_min, float(buf.min()))
    uv_max = max(uv_max, float(buf.max()))

payload = {
    "naive": rep_naive,
    "shared": rep_shared,
    "max_dup_uv_diff": round(max_dup_diff, 8),
    "uv_bounds": [round(uv_min, 5), round(uv_max, 5)],
}
print("ATLAS_CONSOL_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestAtlasConsolidateBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
            cls.driver_path = fh.name
        try:
            proc = subprocess.run(
                [
                    BLENDER,
                    "-b",
                    "--factory-startup",
                    "--python-exit-code",
                    "2",
                    "-P",
                    cls.driver_path,
                    "--",
                    ROOT,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
        finally:
            if os.path.isfile(cls.driver_path):
                os.remove(cls.driver_path)
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("ATLAS_CONSOL_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("ATLAS_CONSOL_RESULT "):])

    def test_40_bolts_plus_3_plates_shared_uv_savings_and_draw_calls(self):
        sh = self.data["shared"]
        nv = self.data["naive"]
        self.assertEqual(sh["before_objects"], 43)
        self.assertEqual(sh["after_groups"], 2)  # 2 materials -> 2 draw calls instead of 43!
        self.assertEqual(sh["deduplicated_objects"], 39)
        self.assertGreaterEqual(sh["instanced_uv_savings_pct"], 60.0, sh)
        self.assertLess(sh["unique_uv_islands"], nv["unique_uv_islands"])
        self.assertGreater(sh["uv_coverage"], 0.35, sh)
        self.assertGreater(sh["pack_scale"], nv["pack_scale"], (sh["pack_scale"], nv["pack_scale"]))
        self.assertLess(self.data["max_dup_uv_diff"], 1e-6)
        self.assertGreaterEqual(self.data["uv_bounds"][0], -1e-4)
        self.assertLessEqual(self.data["uv_bounds"][1], 1.0 + 1e-4)


if __name__ == "__main__":
    unittest.main()
