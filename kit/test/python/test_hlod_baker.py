"""test_hlod_baker.py — Tests for per-cell HLOD proxy MeshPart merging, triangle
cap decimation, <= 2048-stud cell span enforcement, and baked skyline texture atlas.
"""

import importlib.util
import json
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BAKER_PATH = os.path.join(HERE, "..", "..", "world", "hlod_baker.py")

_spec = importlib.util.spec_from_file_location("kit_world_hlod_baker_test", BAKER_PATH)
HB = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(HB)

I3 = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


class HlodBakerTests(unittest.TestCase):
    def test_dense_city_bakes_into_decimated_proxies_and_skyline_atlas(self):
        parts = []
        # Populate 4 spatial cells (256x256 each) with > 600 parts -> > 7200 source tris
        rng_colors = ([165, 145, 120], [110, 96, 86], [76, 84, 96], [190, 160, 120])
        for cell_x in (0, 1):
            for cell_z in (0, 1):
                bx = cell_x * 256.0 + 20.0
                bz = cell_z * 256.0 + 20.0
                for i in range(160):
                    ox = (i % 16) * 12.0
                    oz = (i // 16) * 18.0
                    h = 14.0 + (i % 5) * 6.0
                    parts.append({
                        "name": f"Block_{cell_x}_{cell_z}_{i}",
                        "class": "WedgePart" if i % 9 == 0 else "Part",
                        "pos": [bx + ox, h * 0.5, bz + oz],
                        "size": [6.0, h, 8.0],
                        "rot": I3,
                        "color": rng_colors[(cell_x + cell_z + i) % len(rng_colors)],
                    })
        # Tiny pebble below min_part_size and invisible marker should be excluded
        parts.append({"name": "Pebble", "pos": [10, 0.2, 10], "size": [0.5, 0.4, 0.5], "rot": I3})
        parts.append({"name": "Trigger", "pos": [10, 2, 10], "size": [20, 4, 20], "transparency": 1.0, "rot": I3})

        world = {"name": "DenseCity", "parts": parts}
        max_tris = 400
        with tempfile.TemporaryDirectory() as td:
            res = HB.bake_world_hlod(world, td, cell_size=256.0, max_tris=max_tris, atlas_size=256)
            m = res["manifest"]
            self.assertEqual(m["proxy_cells"], 4)
            self.assertEqual(m["source_parts"], 640)
            self.assertGreater(m["source_tris"], 6000)
            self.assertGreater(m["reduction_ratio"], 2.0)

            atlas_path = m["atlas"]
            self.assertTrue(os.path.isfile(atlas_path))
            with open(atlas_path, "rb") as fh:
                self.assertEqual(fh.read(8), b"\x89PNG\r\n\x1a\n")

            for desc, proxy in zip(m["descriptors"], res["proxies"]):
                self.assertLessEqual(proxy["tri_count"], max_tris)
                self.assertGreater(proxy["tri_count"], 0)
                for axis in proxy["size"]:
                    self.assertLessEqual(axis, HB.MAX_MESH_SIDE)
                self.assertEqual(desc["ClassName"], "MeshPart")
                props = desc["Properties"]
                self.assertFalse(props["CanCollide"])
                self.assertFalse(props["CanQuery"])
                self.assertFalse(props["CanTouch"])
                self.assertFalse(props["CastShadow"])
                self.assertEqual(props["RenderFidelity"], "Performance")
                self.assertTrue(os.path.isfile(desc["obj"]))
                self.assertTrue(os.path.isfile(desc["meshJson"]))

                # Every UV stays cleanly inside its cell's allocated skyline atlas rectangle
                u0, v0, u1, v1 = proxy["uv_rect"]
                for u, v in proxy["uvs"]:
                    self.assertTrue(u0 <= u <= u1 and v0 <= v <= v1, (u, v, proxy["uv_rect"]))

            # Verify manifest written to disk cleanly
            with open(res["manifest_file"], encoding="utf-8") as fh:
                disk_m = json.load(fh)
            self.assertEqual(disk_m["proxy_cells"], 4)


if __name__ == "__main__":
    unittest.main()
