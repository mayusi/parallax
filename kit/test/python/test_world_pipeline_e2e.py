"""test_world_pipeline_e2e.py — True end-to-end integration test exercising Slices 1-4 together:
terrain.py (--protect + --stamp-spec) -> terrain_stamp (skirts/walls/tiling) -> arch_kit ->
interior_dresser -> nav_audit + worldcheck -> hlod_baker.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.join(HERE, "..", "..", "world")


def _load(name, fname):
    spec = importlib.util.spec_from_file_location(f"e2e_{name}", os.path.join(WORLD_DIR, fname))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


TS = _load("terrain_stamp", "terrain_stamp.py")
AK = _load("arch_kit", "arch_kit.py")
ID = _load("interior_dresser", "interior_dresser.py")
NA = _load("nav_audit", "nav_audit.py")
WC = _load("worldcheck", "worldcheck.py")
HB = _load("hlod_baker", "hlod_baker.py")

I3 = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


class WorldPipelineE2ETests(unittest.TestCase):
    def test_full_world_pipeline_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            # 1. Protected hillside terrain -> pad & road stamping -> skirts/retaining walls -> tiled manifest
            design_path = os.path.join(td, "design.json")
            spec_path = os.path.join(td, "stamp_spec.json")
            hm_path = os.path.join(td, "world.hm.json")
            with open(design_path, "w", encoding="utf-8") as fh:
                json.dump({
                    "noise": {"relief": 18, "scale": 100, "octaves": 4},
                    "shapes": [{"type": "plateau", "center": [0, 0], "radius": 65, "height": 42, "edge": 20, "keep": False}],
                }, fh)
            stamp_spec = {
                "zones": [{"center": [0, 0], "radius": 52, "margin": 12}],
                "pads": [{"name": "GuildHall", "center": [-32, -28], "size": [32, 24], "blend": 10, "height": 42.0}],
                "roads": [{"name": "HighStreet", "points": [[-60, 42, 0], [60, 42, 0]], "width": 16, "max_grade": 0.1}],
            }
            with open(spec_path, "w", encoding="utf-8") as fh:
                json.dump(stamp_spec, fh)

            tr = subprocess.run(
                [
                    sys.executable, os.path.join(WORLD_DIR, "terrain.py"), hm_path,
                    "--design", design_path, "--size", "256", "--step", "4",
                    "--stream", "30", "--erosion", "8000", "--thermal", "8",
                    "--protect", spec_path, "--stamp-spec", spec_path, "--no-paint",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(tr.returncode, 0, tr.stderr + tr.stdout)
            with open(hm_path, encoding="utf-8") as fh:
                hm = json.load(fh)
            h_grid = np.array(hm["heights"]).reshape(int(hm["nx"]), int(hm["nz"]))
            terrace_pads = [{**stamp_spec["pads"][0], "height": float(np.max(h_grid)) + 4.0}]
            skirts = TS.generate_foundation_skirts(h_grid, float(hm["step"]), terrace_pads)
            walls = TS.generate_retaining_walls(h_grid, float(hm["step"]), terrace_pads)
            self.assertGreaterEqual(len(skirts), 1)
            self.assertGreaterEqual(len(walls), 1)

            tiles_dir = os.path.join(td, "tiles")
            manifest = TS.tile_heightmap(hm, tiles_dir, prefix="e2e", tile_studs=128.0, overlap=1)
            self.assertGreaterEqual(len(manifest["tiles"]), 4)

            # 2. Modular architectural kit + trim sheets + facade + OBJ
            trim_dir = os.path.join(td, "trims")
            trim_res = AK.compile_trim_sheets("japanese_timber", out_dir=trim_dir, size=256)
            self.assertEqual(trim_res["map_count"], 6)
            kit = AK.build_kit("japanese_timber")
            facade = AK.assemble_facade("japanese_timber", width_bays=4, floors=2, seed=2)
            self.assertGreater(len(facade["instances"]), 10)
            obj_file = AK.export_obj(kit["modules"]["portal_8"], os.path.join(td, "portal_8.obj"))
            self.assertTrue(os.path.isfile(obj_file))

            # 3. Semantic interior + intersecting street dressing
            tavern = ID.dress_room(
                {"name": "Inn", "role": "tavern", "center": [-32, 0, -28], "size": [32, 12, 24],
                 "doors": [{"side": "S", "offset": 0, "width": 5.0}]},
                style="japanese_timber", seed=7,
            )
            street = ID.dress_street(
                [{"name": "HighStreet", "from": [-60, 0], "to": [60, 0], "width": 24, "y": 0,
                  "doors": [{"pos": [-32, -16], "width": 5.0}]}],
                style="japanese_timber", seed=7, footpath_width=7.5,
            )
            self.assertTrue(tavern["clearance"]["passed"])
            self.assertTrue(street["clearance"]["passed"])

            # 4. Assemble playable world -> nav_audit + worldcheck
            floor = {"name": "TownFloor", "class": "Part", "pos": [0, -1, 0], "size": [140, 2, 120], "rot": I3, "collide": True}
            spawn0 = {"name": "Spawn0", "class": "Part", "pos": [-45, 0.5, 0], "size": [4, 1, 4], "rot": I3, "collide": True, "spawn": True}
            spawn1 = {"name": "Spawn1", "class": "Part", "pos": [45, 0.5, 0], "size": [4, 1, 4], "rot": I3, "collide": True, "spawn": True}
            ramp = {"name": "Ramp", "class": "WedgePart", "pos": [24, 3, 28], "size": [8, 6, 12], "rot": I3, "collide": True}
            steps = [
                {"name": "Step", "class": "Part", "pos": [-10 + k * 2.0, k * 0.5, 28], "size": [2.0, float(k), 6.0], "rot": I3, "collide": True}
                for k in range(1, 5)
            ]
            # Ground interior parts on y=0 TownFloor + skirts shifted outside Spawn/path area
            world_parts = [floor, spawn0, spawn1, ramp] + steps + tavern["parts"] + street["parts"]
            world = {"name": "E2EWorld", "parts": world_parts, "terrain": {"ground": [], "solids": [], "water": []}}

            na_rep = NA.run_audit(world)
            self.assertEqual(na_rep["status"], "pass", na_rep["errors"])
            self.assertTrue(na_rep["rig_capsule"]["passed"])
            self.assertEqual(na_rep["rig_capsule"]["checked"]["stairs"], 1)
            self.assertEqual(na_rep["rig_capsule"]["checked"]["ramps"], 1)

            world_file = os.path.join(td, "e2e_world.json")
            with open(world_file, "w", encoding="utf-8") as fh:
                json.dump(world, fh)
            wc_rep = WC.run(world_file, os.path.join(td, "checks"))
            self.assertEqual(wc_rep["status"], "pass", wc_rep.get("errors"))
            self.assertTrue(wc_rep["stats"]["rig_capsule"]["passed"])

            # 5. HLOD proxy + skyline atlas bake over assembled world
            hlod_rep = HB.bake_world_hlod(world, os.path.join(td, "hlod"), cell_size=256.0, max_tris=2000, atlas_size=256)
            m = hlod_rep["manifest"]
            self.assertGreaterEqual(m["proxy_cells"], 1)
            self.assertTrue(os.path.isfile(m["atlas"]))
            self.assertTrue(os.path.isfile(hlod_rep["manifest_file"]))
            for d in m["descriptors"]:
                self.assertLessEqual(d["tri_count"], 2000)
                self.assertTrue(os.path.isfile(d["obj"]))
                self.assertTrue(os.path.isfile(d["meshJson"]))


if __name__ == "__main__":
    unittest.main()
