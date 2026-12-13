"""Pure-Python + Blender 5.2 tests for kit/gen/maquette.py and kit/tools/design_decompose.py (Phase 4.1 + 4.3)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "gen"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import design_decompose as DD  # noqa: E402
import maquette as MQ  # noqa: E402

BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class TestDesignDecomposePure(unittest.TestCase):
    def test_sample_spec_validates_and_expands_symmetry(self):
        spec = MQ.sample_maquette_spec("recon_drone")
        self.assertEqual(MQ.validate_spec(spec), [])
        expanded = MQ.expand_spec_parts(spec)
        names = {p["name"] for p in expanded}
        self.assertIn("wing_pylon_L", names)
        self.assertIn("wing_pylon_R", names)
        self.assertIn("thruster_nacelle_L", names)
        self.assertIn("thruster_nacelle_R", names)
        self.assertIn("fuselage_hull", names)

    def test_backend_fallback_cpu_first_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = MQ.resolve_backend(backend="colab", glb_path=None, out_dir=tmp, fallback_local=True)
            self.assertEqual(info["requested"], "colab")
            self.assertEqual(info["active"], "local")
            self.assertTrue(os.path.isfile(info["handoff_manifest"]))

            t_info = MQ.resolve_backend(backend="trellis2", glb_path=None, fallback_local=True)
            self.assertEqual(t_info["active"], "local")

    def test_decompose_manifest_symmetry_routes_mating_and_texels(self):
        spec = MQ.sample_maquette_spec("recon_drone")
        manifest = DD.decompose_maquette_spec(spec)

        self.assertEqual(manifest["asset"], "recon_drone")
        self.assertGreaterEqual(manifest["part_count"], 15)
        # Global symmetry across X must be detected with high coherence
        self.assertEqual(manifest["symmetry"]["axis"], "X")
        self.assertGreaterEqual(manifest["symmetry"]["score"], 0.95)
        self.assertGreaterEqual(len(manifest["symmetry"]["mirrored_pairs"]), 5)

        # Routes must include cad, subd, and cards on the recon drone
        by_name = {p["name"]: p for p in manifest["parts"]}
        self.assertEqual(by_name["fuselage_hull"]["route"], "subd")
        self.assertEqual(by_name["canopy_dome"]["route"], "subd")
        self.assertEqual(by_name["chassis_spine"]["route"], "cad")
        self.assertEqual(by_name["optic_gimbal_housing"]["route"], "cad")
        self.assertEqual(by_name["tail_fin_L"]["route"], "cards")

        # All texel weights strictly within [0.5, 3.0], hero optic > landing skid
        for p in manifest["parts"]:
            self.assertGreaterEqual(p["texel_weight"], 0.5)
            self.assertLessEqual(p["texel_weight"], 3.0)
        self.assertGreater(by_name["optic_lens"]["texel_weight"], by_name["landing_skid_L"]["texel_weight"])

        # Mating contact graph must detect seated/touching assembly connections
        self.assertGreater(len(manifest["mating_graph"]), 8)
        pair_set = {frozenset((e["part_a"], e["part_b"])) for e in manifest["mating_graph"]}
        self.assertIn(frozenset(("fuselage_hull", "canopy_dome")), pair_set)
        self.assertIn(frozenset(("fuselage_hull", "chassis_spine")), pair_set)
        self.assertIn(frozenset(("wing_pylon_R", "thruster_nacelle_R")), pair_set)

        # Markdown brief and JSON file export
        with tempfile.TemporaryDirectory() as tmp:
            paths = DD.write_manifest_and_brief(manifest, tmp)
            self.assertTrue(os.path.isfile(paths["manifest_json"]))
            self.assertTrue(os.path.isfile(paths["brief_md"]))
            with open(paths["brief_md"], encoding="utf-8") as fh:
                md = fh.read()
            self.assertIn("Part-Graph Production Brief", md)
            self.assertIn("Mating Contact Graph", md)
            self.assertIn("fuselage_hull", md)

    def test_organic_route_and_disconnected_detection(self):
        parts = [
            {"name": "creature_bust", "primitive": "sculpt", "size": [200, 220, 260], "location": [0, 0, 130], "role": "hero"},
            {"name": "floating_orb", "primitive": "sphere", "size": [40, 40, 40], "location": [300, 0, 130], "role": "detail"},
        ]
        manifest = DD.decompose_parts(parts, name="sculpt_test")
        by_name = {p["name"]: p for p in manifest["parts"]}
        self.assertEqual(by_name["creature_bust"]["route"], "organic")
        self.assertEqual(by_name["floating_orb"]["route"], "subd")
        self.assertEqual(manifest["connectivity"]["component_count"], 2)
        self.assertIn("floating_orb", manifest["connectivity"]["disconnected_parts"])


_BLENDER_DRIVER = r"""
import json
import os
import sys

import bpy

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "gen"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import craft_audit as CA
import design_decompose as DD
import maquette as MQ
import topo_audit as TA

bpy.ops.wm.read_factory_settings(use_empty=True)
spec = MQ.sample_maquette_spec("aegis_recon_drone")
built = MQ.build_maquette(spec, unit_scale="mm", backend="local", out_dir=OUT_DIR)
rendered = MQ.render_maquette_views(
    built["objects"],
    out_dir=OUT_DIR,
    views=("front", "side", "top", "back", "three_quarter"),
    res=256,
    unit_scale="mm",
    title="AEGIS RECON DRONE",
)
manifest = DD.decompose_blender_objects(built["objects"], name=built["name"], unit_scale="mm")
written = DD.write_manifest_and_brief(manifest, OUT_DIR)

ngons = 0
slivers = 0
min_sync = 1.0
for o in built["objects"]:
    ta = TA.audit_object(o)
    ngons += int(ta["arity"]["ngons"])
    slivers += int(ta["slivers"]["count"])
    min_sync = min(min_sync, float(ta["sharp_seam"]["sync_rate"]))
craft = CA.audit_asset_craft(built["objects"], unit_scale="mm", profile="hardsurface")
smart_mat_parts = sum(1 for o in built["objects"] if o.data.materials and o.data.materials[0] is not None)

with open(os.path.join(OUT_DIR, "test_result.json"), "w", encoding="utf-8") as fh:
    json.dump(
        {
            "backend_used": built["backend_used"],
            "part_count": len(built["objects"]),
            "size_mm": built["size_mm"],
            "render": rendered,
            "manifest_symmetry": manifest["symmetry"],
            "manifest_routes": manifest["route_summary"],
            "written": written,
            "topo": {
                "total_ngons": ngons,
                "total_slivers": slivers,
                "min_sharp_seam_sync": round(min_sync, 6),
            },
            "craft": {
                "craft_score": float(craft["craft_score"]),
                "grade": craft["grade"],
                "junction_raw_clipping_pairs": len(craft["pillars"]["junction_craft"]["raw_clipping_pairs"]),
                "surface_score": float(craft["pillars"]["surface_storytelling"]["score"]),
            },
            "smart_material_parts": smart_mat_parts,
        },
        fh,
        indent=2,
    )
"""


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestMaquetteBlender(unittest.TestCase):
    def test_blender_local_cpu_maquette_and_ortho_consistency(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver_py = os.path.join(tmp, "driver_maquette.py")
            with open(driver_py, "w", encoding="utf-8") as fh:
                fh.write(_BLENDER_DRIVER)

            proc = subprocess.run(
                [BLENDER, "-b", "--factory-startup", "-P", driver_py, "--", ROOT, tmp],
                capture_output=True,
                text=True,
                timeout=180,
            )
            self.assertEqual(proc.returncode, 0, f"Blender failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            with open(os.path.join(tmp, "test_result.json"), encoding="utf-8") as fh:
                res = json.load(fh)

            self.assertEqual(res["backend_used"], "local")
            self.assertGreaterEqual(res["part_count"], 15)

            # All 5 views must produce beauty, depth, normal, and silhouette PNGs + combined sheet
            r = res["render"]
            self.assertTrue(os.path.isfile(r["sheet_path"]))
            for v in ("front", "side", "top", "back", "three_quarter"):
                self.assertIn(v, r["views"])
                for kind in ("beauty", "depth", "normal", "silhouette"):
                    self.assertTrue(os.path.isfile(r["views"][v][kind]), f"missing {v} {kind}")

            # Mathematical orthographic consistency across front/side/top (<= 2 px anti-aliasing tolerance!)
            cons = r["consistency"]
            self.assertLessEqual(cons["front_side_z_err_px"], 2, cons)
            self.assertLessEqual(cons["front_top_x_err_px"], 2, cons)
            self.assertLessEqual(cons["side_top_y_span_err_px"], 2, cons)

            # Live Blender decomposition must also detect X symmetry, multi-route split & write manifest + brief
            self.assertEqual(res["manifest_symmetry"]["axis"], "X")
            self.assertGreaterEqual(res["manifest_routes"]["cad"], 6)
            self.assertGreaterEqual(res["manifest_routes"]["subd"], 4)
            self.assertGreaterEqual(res["manifest_routes"]["cards"], 2)
            self.assertTrue(os.path.isfile(res["written"]["manifest_json"]))
            self.assertTrue(os.path.isfile(res["written"]["brief_md"]))

            # Flow 1 craft upgrade gates: 100% sharp/seam sync, 0 n-gons/slivers, 0 raw clipping pairs, smart PBR & A- craft!
            self.assertEqual(res["topo"]["total_ngons"], 0)
            self.assertEqual(res["topo"]["total_slivers"], 0)
            self.assertGreaterEqual(res["topo"]["min_sharp_seam_sync"], 0.999)
            self.assertEqual(res["craft"]["junction_raw_clipping_pairs"], 0)
            self.assertGreaterEqual(res["craft"]["craft_score"], 85.0, res["craft"])
            self.assertGreaterEqual(res["craft"]["surface_score"], 80.0, res["craft"])
            self.assertEqual(res["smart_material_parts"], res["part_count"])


if __name__ == "__main__":
    unittest.main()
