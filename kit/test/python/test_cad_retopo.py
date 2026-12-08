"""Unit + CAD + Blender 5.2 integration tests for Phase 2.2 (`cad_run.py --meta` + `cad_retopo.py`).

Verifies:
  1. Pure-Python metadata loading, validation, summary, and fallback semantic inference
     (planar, cylinder with fitted axis/radius, fillet strip) when metadata is absent.
  2. Real OpenCASCADE / build123d `--meta <path.json>` emission from `kit/tools/cad_run.py`
     (when the cad env is present) without breaking existing `.npz` / JSON verdict format.
  3. Blender 5.2 `cad_retopo.retopo_cad(...)` on:
     - Over-tessellated cylindrical boss (radius-matched uniform quad rings),
     - Filleted block with curved fillet ribbons (clean uniform quad ribbons),
     - Holed planar CAD bracket (delegated to `topo_holes.retopo_planar_holes`),
     - Both WITH explicit B-rep metadata JSON AND WITHOUT metadata (inferred mode).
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
import cad_retopo  # noqa: E402
import tools  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
CAD_PY = tools.env_python("cad")
CAD_RUNNER = os.path.join(ROOT, "kit", "tools", "cad_run.py")


def _make_cylinder_mesh_data(radius=10.0, height=20.0, segs=32):
    verts = []
    for z in (-height * 0.5, height * 0.5):
        for k in range(segs):
            ang = 2.0 * math.pi * k / segs
            verts.append((radius * math.cos(ang), radius * math.sin(ang), z))
    polys = []
    # Side wall quads (triangulated into CAD triangles)
    for k in range(segs):
        k1 = (k + 1) % segs
        a, b = k, k1
        c, d = segs + k1, segs + k
        polys.append((a, b, c))
        polys.append((a, c, d))
    # Bottom and top caps
    c_bot = len(verts)
    verts.append((0.0, 0.0, -height * 0.5))
    c_top = len(verts)
    verts.append((0.0, 0.0, height * 0.5))
    for k in range(segs):
        k1 = (k + 1) % segs
        polys.append((c_bot, k1, k))
        polys.append((c_top, segs + k, segs + k1))
    return np.array(verts, dtype=np.float64), polys


class TestCadRetopoPurePython(unittest.TestCase):
    def test_load_and_summarize_metadata(self):
        sample = {
            "schema": 1,
            "units": "mm",
            "face_count": 3,
            "faces": [
                {"face_id": 0, "geom_type": "planar", "semantic": "planar", "tri_start": 0, "tri_end": 10, "tri_count": 10},
                {"face_id": 1, "geom_type": "cylinder", "semantic": "cylinder", "tri_start": 10, "tri_end": 74, "tri_count": 64, "radius_mm": 8.0},
                {"face_id": 2, "geom_type": "torus", "semantic": "fillet", "tri_start": 74, "tri_end": 122, "tri_count": 48, "radius_mm": 1.5},
            ],
            "sharp_face_pairs": [[0, 1]],
            "sharp_vertex_pairs": [[0, 1]],
        }
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "meta.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(sample, fh)
            loaded = cad_retopo.load_brep_metadata(p)
            self.assertEqual(loaded["face_count"], 3)
            summ = cad_retopo.summarize_metadata(loaded)
            self.assertEqual(summ["face_counts"], {"planar": 1, "cylinder": 1, "fillet": 1})
            self.assertEqual(summ["tri_counts"]["cylinder"], 64)

    def test_infer_face_semantics_cylinder_and_caps(self):
        verts, polys = _make_cylinder_mesh_data(radius=12.0, height=30.0, segs=32)
        inferred = cad_retopo.infer_face_semantics(verts, polys, sharp_deg=30.0, mm_per_unit=1.0)
        self.assertEqual(inferred["source"], "inferred")
        summ = cad_retopo.summarize_metadata(inferred)
        self.assertEqual(summ["face_counts"].get("cylinder"), 1)
        self.assertEqual(summ["face_counts"].get("planar"), 2)
        cyl_rec = next(f for f in inferred["faces"] if f["semantic"] == "cylinder")
        self.assertAlmostEqual(cyl_rec["radius_mm"], 12.0, delta=0.15)
        self.assertAlmostEqual(abs(cyl_rec["axis_dir"][2]), 1.0, delta=0.05)


@unittest.skipUnless(CAD_PY, "cad env not set up")
class TestCadRunMetadataEmission(unittest.TestCase):
    def test_cad_run_emits_brep_metadata_json(self):
        code = (
            "with BuildPart() as part:\n"
            "    Box(40, 30, 10)\n"
            "    fillet(part.edges().filter_by(Axis.Z), 3.0)\n"
            "    with Locations((0, 0, 0)):\n"
            "        Cylinder(5, 20, mode=Mode.SUBTRACT)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "bracket.py")
            out_npz = os.path.join(tmp, "bracket.npz")
            out_meta = os.path.join(tmp, "bracket_meta.json")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write(code)
            proc = subprocess.run(
                [CAD_PY, CAD_RUNNER, src, "--out", out_npz, "--meta", out_meta, "--tol", "0.05", "--angle", "12"],
                capture_output=True,
                text=True,
                timeout=180,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            verdict = json.loads([ln for ln in proc.stdout.splitlines() if ln.startswith("{")][-1])
            self.assertEqual(verdict["status"], "pass")
            self.assertEqual(verdict["meta_path"], out_meta)
            self.assertTrue(os.path.isfile(out_meta))
            with open(out_meta, encoding="utf-8") as fh:
                meta = json.load(fh)
            self.assertEqual(meta["schema"], 1)
            self.assertEqual(meta["tri_count"], verdict["triangles"])
            sems = {f["semantic"] for f in meta["faces"]}
            self.assertIn("planar", sems)
            self.assertIn("cylinder", sems)
            self.assertIn("fillet", sems)
            self.assertGreater(len(meta["sharp_face_pairs"]), 0)
            self.assertGreater(len(meta["sharp_vertex_pairs"]), 0)
            cyl = next(f for f in meta["faces"] if f["semantic"] == "cylinder")
            self.assertAlmostEqual(cyl["radius_mm"], 5.0, delta=0.05)


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

ROOT = sys.argv[sys.argv.index("--") + 1]
NPZ_PATH = sys.argv[sys.argv.index("--") + 2]
META_PATH = sys.argv[sys.argv.index("--") + 3]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import cad_retopo
import craft_audit
import pbr_smart_materials
import topo_audit


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def build_triangulated_cylinder_and_fillet_fixture():
    # Build a 48-seg triangulated cylinder + filleted block with hole (no metadata -> inferred path)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=True, segments=48, radius1=0.14, radius2=0.14, depth=0.9)
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    me = bpy.data.meshes.new("TriCylinder")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("TriCylinder", me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_filleted_block_fixture():
    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(0.8, 0.5, 0.25), verts=ret["verts"])
    # Bevel 4 vertical edges with 4 smooth segments (quarter-cylinder fillet ribbons)
    v_edges = [e for e in bm.edges if abs((e.verts[1].co - e.verts[0].co).normalized().z) > 0.9]
    bmesh.ops.bevel(bm, geom=v_edges, offset=0.08, offset_type="OFFSET", segments=4, profile=0.5, affect="EDGES", clamp_overlap=True)
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    me = bpy.data.meshes.new("FilletBlock")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("FilletBlock", me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def import_npz_mesh(name, npz_path, scale=1.0 / 280.0):
    with np.load(npz_path) as d:
        verts = (d["verts"].astype(np.float64) * scale).tolist()
        tris = d["tris"].astype(np.int64).tolist()
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], tris)
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


clear_scene()
out = {}

# 1. Over-tessellated triangulated cylinder (inferred mode)
cyl = build_triangulated_cylinder_and_fillet_fixture()
res_cyl = cad_retopo.retopo_cad(cyl, meta=None, unit_scale="studs", weighted_normal=True)
out["cylinder_inferred"] = {
    "source": res_cyl["metadata_source"],
    "tris_before": res_cyl["tris_before"],
    "tris_after": res_cyl["tris_after"],
    "cyl_quads_joined": res_cyl["cyl_quads_joined"],
    "cylinders_stepped": res_cyl["cylinders_stepped"],
    "ngons": res_cyl["ngons_after"],
    "quad_rate": res_cyl["audit"]["arity"]["quad_rate"],
    "sliver_share": res_cyl["audit"]["slivers"]["share"],
    "sharp_seam_sync": res_cyl["audit"]["sharp_seam"]["sync_rate"],
    "weighted_normal": res_cyl["weighted_normal_applied"],
}

# 2. Filleted block (inferred fillet ribbons -> uniform quad ribbons)
fb = build_filleted_block_fixture()
res_fb = cad_retopo.retopo_cad(fb, meta=None, unit_scale="studs", weighted_normal=True)
out["fillet_inferred"] = {
    "source": res_fb["metadata_source"],
    "fillet_patches": res_fb["fillet_patches_processed"],
    "fillet_quads": res_fb["fillet_quads_joined"],
    "ngons": res_fb["ngons_after"],
    "quad_rate": res_fb["audit"]["arity"]["quad_rate"],
    "sliver_share": res_fb["audit"]["slivers"]["share"],
    "sharp_seam_sync": res_fb["audit"]["sharp_seam"]["sync_rate"],
    "weighted_normal": res_fb["weighted_normal_applied"],
}

# 3. Real CAD B-rep .npz + --meta JSON (filleted bracket with circular through-hole)
if NPZ_PATH and os.path.isfile(NPZ_PATH) and META_PATH and os.path.isfile(META_PATH):
    cad_obj = import_npz_mesh("CadBracket", NPZ_PATH, scale=1.0 / 280.0)
    res_cad = cad_retopo.retopo_cad(cad_obj, meta=META_PATH, unit_scale="studs", weighted_normal=True)
    out["cad_with_meta"] = {
        "source": res_cad["metadata_source"],
        "semantic_summary": res_cad["semantic_summary"],
        "cyl_quads_joined": res_cad["cyl_quads_joined"],
        "fillet_patches": res_cad["fillet_patches_processed"],
        "fillet_quads": res_cad["fillet_quads_joined"],
        "holes_processed": res_cad["holes_processed"],
        "support_rings": res_cad["support_rings_added"],
        "ngons": res_cad["ngons_after"],
        "quad_rate": res_cad["audit"]["arity"]["quad_rate"],
        "sliver_share": res_cad["audit"]["slivers"]["share"],
        "star_poles": res_cad["audit"]["poles"]["star_pole_count"],
        "star_pole_rate": res_cad["audit"]["poles"]["star_pole_rate"],
        "sharp_seam_sync": res_cad["audit"]["sharp_seam"]["sync_rate"],
        "weighted_normal": res_cad["weighted_normal_applied"],
    }

# 4. Flow 2 v2: cad_retopo with add_bevel_hierarchy=True + craft_audit >= 80 & 0 cap fan hubs
cyl_v2 = build_triangulated_cylinder_and_fillet_fixture()
cyl_v2.name = "TriCylinderV2"
res_v2 = cad_retopo.retopo_cad(
    cyl_v2,
    meta=None,
    unit_scale="studs",
    add_bevel_hierarchy=True,
    weighted_normal=True,
)
pbr_smart_materials.apply_smart_material(cyl_v2, "brushed_titanium", wear=0.45, grime=0.35, name="CadRetopoV2_Ti")
ca_v2 = craft_audit.audit_asset_craft([cyl_v2], unit_scale="studs", profile="hardsurface")
out["cylinder_v2_bevel_craft"] = {
    "ngons": res_v2["ngons_after"],
    "quad_rate": res_v2["audit"]["arity"]["quad_rate"],
    "sliver_share": res_v2["audit"]["slivers"]["share"],
    "sharp_seam_sync": res_v2["audit"]["sharp_seam"]["sync_rate"],
    "radial_fan_hubs": int(ca_v2["pillars"]["wireframe_rhythm"]["radial_fan_hubs"]),
    "wireframe_score": float(ca_v2["pillars"]["wireframe_rhythm"]["score"]),
    "bevel_score": float(ca_v2["pillars"]["bevel_hierarchy"]["score"]),
    "craft_score": float(ca_v2["craft_score"]),
}

print("CAD_RETOPO_RESULT " + json.dumps(out))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestCadRetopoBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="test_cad_retopo_") as tmp:
            npz_path = ""
            meta_path = ""
            if CAD_PY:
                src = os.path.join(tmp, "bracket.py")
                npz_path = os.path.join(tmp, "bracket.npz")
                meta_path = os.path.join(tmp, "bracket_meta.json")
                with open(src, "w", encoding="utf-8") as fh:
                    fh.write(
                        "with BuildPart() as part:\n"
                        "    Box(60, 40, 8)\n"
                        "    fillet(part.edges().filter_by(Axis.Z), 4.0)\n"
                        "    with Locations((0, 0, 0)):\n"
                        "        Cylinder(6, 20, mode=Mode.SUBTRACT)\n"
                    )
                cproc = subprocess.run(
                    [CAD_PY, CAD_RUNNER, src, "--out", npz_path, "--meta", meta_path, "--tol", "0.05", "--angle", "12"],
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                if cproc.returncode != 0:
                    raise AssertionError(f"cad_run failed: {cproc.stdout}\n{cproc.stderr}")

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
                    ROOT,
                    npz_path,
                    meta_path,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("CAD_RETOPO_RESULT ")), None)
        if line is None:
            raise AssertionError(f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}")
        cls.data = json.loads(line[len("CAD_RETOPO_RESULT "):])

    def test_cylinder_ring_reconstruction(self):
        d = self.data["cylinder_inferred"]
        self.assertEqual(d["source"], "inferred")
        self.assertGreater(d["cyl_quads_joined"], 0)
        self.assertGreaterEqual(d["cylinders_stepped"], 1)
        self.assertLess(d["tris_after"], d["tris_before"])
        self.assertEqual(d["ngons"], 0)
        self.assertGreaterEqual(d["quad_rate"], 0.85)
        self.assertLessEqual(d["sliver_share"], 0.005)
        self.assertGreaterEqual(d["sharp_seam_sync"], 0.99)
        self.assertTrue(d["weighted_normal"])

    def test_fillet_ribbon_reconstruction(self):
        d = self.data["fillet_inferred"]
        self.assertGreaterEqual(d["fillet_patches"], 4)
        self.assertGreater(d["fillet_quads"], 0)
        self.assertEqual(d["ngons"], 0)
        self.assertGreaterEqual(d["quad_rate"], 0.80)
        self.assertLessEqual(d["sliver_share"], 0.005)
        self.assertGreaterEqual(d["sharp_seam_sync"], 0.99)
        self.assertTrue(d["weighted_normal"])

    @unittest.skipUnless(CAD_PY, "cad env not set up")
    def test_real_cad_brep_with_metadata(self):
        d = self.data["cad_with_meta"]
        self.assertEqual(d["source"], "brep_json")
        self.assertGreater(d["fillet_patches"], 0)
        self.assertGreater(d["fillet_quads"], 0)
        self.assertGreaterEqual(d["holes_processed"], 2)
        self.assertGreaterEqual(d["support_rings"], 2)
        self.assertEqual(d["ngons"], 0)
        self.assertLessEqual(d["star_pole_rate"], 0.02)
        self.assertLessEqual(d["star_poles"], 4)
        self.assertGreaterEqual(d["quad_rate"], 0.75)
        self.assertGreaterEqual(d["sharp_seam_sync"], 0.99)
        self.assertTrue(d["weighted_normal"])

    def test_cad_retopo_v2_bevel_hierarchy_and_craft_audit(self):
        d = self.data["cylinder_v2_bevel_craft"]
        self.assertEqual(d["ngons"], 0)
        self.assertGreaterEqual(d["quad_rate"], 0.85)
        self.assertEqual(d["sliver_share"], 0.0)
        self.assertGreaterEqual(d["sharp_seam_sync"], 0.999)
        self.assertEqual(d["radial_fan_hubs"], 0)
        self.assertGreaterEqual(d["bevel_score"], 85.0)
        self.assertGreaterEqual(d["craft_score"], 80.0, d)


if __name__ == "__main__":
    unittest.main()
