"""Unit + Blender 5.2 integration tests for Track A5 (`kit/blender/topo_harmony.py`).

Tests pure-Python assembly family classification, harmonized segment planning,
bevel consistency scoring, and end-to-end Blender 5.2 multi-part harmonization
(mismatched screws, capacitors, heatsinks, and mating plates).
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import cad_check  # noqa: E402
import topo_harmony  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class TestTopoHarmonyPurePython(unittest.TestCase):
    def test_classify_assembly_families_groups_by_archetype_and_diameter(self):
        parts = [
            # Three M3 screws (~5.5 mm head diameter, short height) with mismatched segments
            {"name": "Screw_A", "dims_mm": [5.5, 5.5, 2.2], "is_cylindrical": True, "cylinder_segments": 32, "bevel_width_mm": 0.25},
            {"name": "Screw_B", "dims_mm": [5.6, 5.6, 2.3], "is_cylindrical": True, "cylinder_segments": 24, "bevel_width_mm": 0.24},
            {"name": "Screw_C", "dims_mm": [5.4, 5.4, 2.1], "is_cylindrical": True, "cylinder_segments": 16, "bevel_width_mm": 0.26},
            # Four 6.3 mm electrolytic capacitors (cylindrical, medium aspect) with erratic segments
            {"name": "Cap_01", "dims_mm": [6.3, 6.3, 11.0], "is_cylindrical": True, "cylinder_segments": 32},
            {"name": "Cap_02", "dims_mm": [6.3, 6.3, 11.2], "is_cylindrical": True, "cylinder_segments": 20},
            {"name": "Cap_03", "dims_mm": [6.4, 6.4, 10.9], "is_cylindrical": True, "cylinder_segments": 16},
            {"name": "Cap_04", "dims_mm": [6.2, 6.2, 11.1], "is_cylindrical": True, "cylinder_segments": 24},
            # Two large 10 mm capacitors (separate cylindrical family)
            {"name": "Cap_Big_1", "dims_mm": [10.0, 10.0, 16.0], "is_cylindrical": True, "cylinder_segments": 32},
            {"name": "Cap_Big_2", "dims_mm": [10.1, 10.1, 16.2], "is_cylindrical": True, "cylinder_segments": 24},
            # Two mating plates
            {"name": "Main_Plate", "dims_mm": [240.0, 200.0, 1.6], "has_holes": True, "bevel_width_mm": 0.30},
            {"name": "Back_Plate", "dims_mm": [235.0, 195.0, 1.5], "has_holes": True, "bevel_width_mm": 0.30},
            # One heatsink
            {"name": "VRM_Heatsink", "dims_mm": [80.0, 25.0, 18.0], "fin_count": 10},
        ]

        res = topo_harmony.classify_assembly_families(parts)
        self.assertEqual(res["total_parts"], len(parts))
        self.assertEqual(res["archetype_counts"]["fastener"], 3)
        self.assertEqual(res["archetype_counts"]["cylindrical"], 6)
        self.assertEqual(res["archetype_counts"]["mating_plate"], 2)
        self.assertEqual(res["archetype_counts"]["heatsink"], 1)

        # Verify all 3 M3 screws share one family, all 4 6.3mm caps share one family,
        # and the 10mm caps are in a distinct cylindrical family
        p2f = res["part_to_family"]
        self.assertEqual(p2f["Screw_A"], p2f["Screw_B"])
        self.assertEqual(p2f["Screw_B"], p2f["Screw_C"])
        self.assertEqual(p2f["Cap_01"], p2f["Cap_02"])
        self.assertEqual(p2f["Cap_02"], p2f["Cap_03"])
        self.assertEqual(p2f["Cap_03"], p2f["Cap_04"])
        self.assertEqual(p2f["Cap_Big_1"], p2f["Cap_Big_2"])
        self.assertNotEqual(p2f["Cap_01"], p2f["Cap_Big_1"])
        self.assertEqual(p2f["Main_Plate"], p2f["Back_Plate"])

    def test_plan_harmonized_segments_eliminates_variance(self):
        parts = [
            {"name": "S1", "dims_mm": [5.0, 5.0, 2.0], "is_cylindrical": True, "cylinder_segments": 32},
            {"name": "S2", "dims_mm": [5.0, 5.0, 2.0], "is_cylindrical": True, "cylinder_segments": 24},
            {"name": "S3", "dims_mm": [5.0, 5.0, 2.0], "is_cylindrical": True, "cylinder_segments": 16},
            {"name": "C1", "dims_mm": [10.0, 10.0, 18.0], "is_cylindrical": True, "cylinder_segments": 32},
            {"name": "C2", "dims_mm": [10.0, 10.0, 18.0], "is_cylindrical": True, "cylinder_segments": 20},
        ]
        fams = topo_harmony.classify_assembly_families(parts)
        plan = topo_harmony.plan_harmonized_segments(fams, tier="hero")

        self.assertGreater(plan["segment_variance_before"], 0.0)
        self.assertEqual(plan["segment_variance_planned"], 0.0)
        self.assertGreaterEqual(plan["harmonized_families_count"], 2)

        # Every member in the same family receives the exact same target segment count
        t_s1 = plan["part_targets"]["S1"]["target_segments"]
        self.assertEqual(t_s1, plan["part_targets"]["S2"]["target_segments"])
        self.assertEqual(t_s1, plan["part_targets"]["S3"]["target_segments"])
        self.assertEqual(t_s1, 12)  # hero tier for 5mm diameter -> 12

        t_c1 = plan["part_targets"]["C1"]["target_segments"]
        self.assertEqual(t_c1, plan["part_targets"]["C2"]["target_segments"])
        self.assertEqual(t_c1, 16)  # hero tier for 10mm diameter -> 16

    def test_tier_monotonicity_and_bevel_consistency_score(self):
        parts = [
            {"name": "Barrel_1", "dims_mm": [14.0, 14.0, 30.0], "is_cylindrical": True, "cylinder_segments": 32},
            {"name": "Barrel_2", "dims_mm": [14.0, 14.0, 30.0], "is_cylindrical": True, "cylinder_segments": 28},
        ]
        fams = topo_harmony.classify_assembly_families(parts)
        p_aaa = topo_harmony.plan_harmonized_segments(fams, tier="aaa")
        p_hero = topo_harmony.plan_harmonized_segments(fams, tier="hero")
        p_low = topo_harmony.plan_harmonized_segments(fams, tier="low")
        self.assertGreaterEqual(
            p_aaa["part_targets"]["Barrel_1"]["target_segments"],
            p_hero["part_targets"]["Barrel_1"]["target_segments"],
        )
        self.assertGreaterEqual(
            p_hero["part_targets"]["Barrel_1"]["target_segments"],
            p_low["part_targets"]["Barrel_1"]["target_segments"],
        )

        # Uniform bevels score 1.0, erratic bevels score lower
        s_uniform = topo_harmony.compute_bevel_consistency_score({"f1": [0.3, 0.3, 0.3]})
        s_erratic = topo_harmony.compute_bevel_consistency_score({"f1": [0.1, 0.8, 1.5]})
        self.assertEqual(s_uniform, 1.0)
        self.assertLess(s_erratic, 0.5)


_BLENDER_HARMONY_DRIVER = r"""
import json
import os
import sys

import bmesh
import bpy

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import topo_audit
import topo_harmony

bpy.ops.wm.read_factory_settings(use_empty=True)


def make_cyl(name, loc, radius, depth, segs):
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segs,
        radius1=radius,
        radius2=radius,
        depth=depth,
    )
    for e in bm.edges:
        # Mark cap rim sharp, keep side ribs smooth
        if len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            e.smooth = (n0.dot(n1) > 0.5)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_beveled_plate(name, loc, size_xyz, bevel_w):
    bm = bmesh.new()
    r = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=size_xyz, verts=r["verts"])
    bmesh.ops.bevel(bm, geom=bm.edges[:], offset=bevel_w, segments=1, affect="EDGES", clamp_overlap=True)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    bpy.context.scene.collection.objects.link(obj)
    return obj


# Build a multi-part assembly in meters:
# 4 M3-sized fasteners (diameter 6 mm) with wildly mismatched segments (32, 24, 20, 16)
# 3 electrolytic capacitors (diameter 10 mm, height 16 mm) with mismatched segments (32, 24, 20)
# 2 mating beveled plates with matching 0.3 mm chamfers
objs = [
    make_cyl("Fastener_1", (0.00, 0.00, 0.0), 0.003, 0.0025, 32),
    make_cyl("Fastener_2", (0.02, 0.00, 0.0), 0.003, 0.0025, 24),
    make_cyl("Fastener_3", (0.04, 0.00, 0.0), 0.003, 0.0025, 20),
    make_cyl("Fastener_4", (0.06, 0.00, 0.0), 0.003, 0.0025, 16),
    make_cyl("Cap_1", (0.00, 0.04, 0.0), 0.005, 0.016, 32),
    make_cyl("Cap_2", (0.02, 0.04, 0.0), 0.005, 0.016, 24),
    make_cyl("Cap_3", (0.04, 0.04, 0.0), 0.005, 0.016, 20),
    make_beveled_plate("Plate_A", (0.03, -0.05, 0.0), (0.12, 0.08, 0.004), 0.0004),
    make_beveled_plate("Plate_B", (0.03, -0.15, 0.0), (0.12, 0.08, 0.004), 0.0004),
]

report = topo_harmony.harmonize_assembly(objs, unit_scale="meters", tier="hero", align_chamfers=True)
ngons_total = 0
for o in objs:
    rep = topo_audit.audit_object(o, profile="hardsurface", unit_scale="meters")
    ngons_total += rep["arity"]["ngons"]

out = {
    "families_detected": report["families_detected"],
    "families_harmonized": report["families_harmonized"],
    "objects_stepped": report["objects_stepped"],
    "segment_variance_before": report["segment_variance_before"],
    "segment_variance_after": report["segment_variance_after"],
    "bevel_consistency_score": report["bevel_consistency_score"],
    "ngons_total": ngons_total,
    "metadata_set": all("parallax_target_bevel_mm" in o for o in objs),
}
print("HARMONY_RESULT " + json.dumps(out))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestTopoHarmonyBlender(unittest.TestCase):
    def test_harmonize_assembly_end_to_end_in_blender(self):
        with tempfile.TemporaryDirectory(prefix="test_topo_harmony_") as tmp:
            driver = os.path.join(tmp, "driver.py")
            with open(driver, "w", encoding="utf-8") as fh:
                fh.write(_BLENDER_HARMONY_DRIVER)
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
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("HARMONY_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (rc={proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        res = json.loads(line[len("HARMONY_RESULT ") :])
        self.assertGreaterEqual(res["families_harmonized"], 2)
        self.assertGreaterEqual(res["objects_stepped"], 5)
        self.assertGreater(res["segment_variance_before"], 10.0)
        self.assertEqual(res["segment_variance_after"], 0.0)
        self.assertGreaterEqual(res["bevel_consistency_score"], 0.95)
        self.assertEqual(res["ngons_total"], 0)
        self.assertTrue(res["metadata_set"])


if __name__ == "__main__":
    unittest.main()
