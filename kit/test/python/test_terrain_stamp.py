"""test_terrain_stamp.py — Tests for SDF building pads, skirts/retaining walls,
roadbeds, erosion-protected town masks, and seamless tiled heightmaps.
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
STAMP_PATH = os.path.join(HERE, "..", "..", "world", "terrain_stamp.py")
TERRAIN_PATH = os.path.join(HERE, "..", "..", "world", "terrain.py")

_spec_ts = importlib.util.spec_from_file_location("kit_world_terrain_stamp_test", STAMP_PATH)
TS = importlib.util.module_from_spec(_spec_ts)
_spec_ts.loader.exec_module(TS)


class SdfAndMaskTests(unittest.TestCase):
    def test_sd_obb_2d_exact_and_rotated(self):
        xs = np.array([[0.0, 10.0, 25.0]])
        zs = np.array([[0.0, 0.0, 0.0]])
        d = TS.sd_obb_2d(xs, zs, 0.0, 0.0, 10.0, 5.0, 0.0)
        self.assertLess(d[0, 0], 0.0)
        self.assertAlmostEqual(float(d[0, 0]), -5.0, places=5)
        self.assertAlmostEqual(float(d[0, 1]), 0.0, places=5)
        self.assertAlmostEqual(float(d[0, 2]), 15.0, places=5)

        # 45-deg rotated 20x10 box: (7, 7) along diagonal is ~9.90 from center < hx=10
        d45 = TS.sd_obb_2d(np.array([7.0, 12.0]), np.array([-7.0, 12.0]), 0.0, 0.0, 10.0, 5.0, 45.0)
        self.assertLess(float(d45[0]), 0.0)
        self.assertGreater(float(d45[1]), 5.0)

    def test_stamp_building_pads_flattens_footprint_and_blends_smoothly(self):
        n, cell = 129, 4.0
        gx, gz = TS._grid_xz(n, cell)
        hillside = 20.0 + 0.15 * gx + 0.05 * gz
        pads = [{"name": "Keep", "center": [0.0, 0.0], "size": [40.0, 32.0], "yaw": 30.0, "blend": 16.0, "height": 28.0}]
        stamped, reports = TS.stamp_building_pads(hillside, cell, pads)

        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["height"], 28.0)

        sd = TS.sd_obb_2d(gx, gz, 0.0, 0.0, 20.0, 16.0, 30.0)
        inside = sd <= 0.0
        far_out = sd >= 16.5
        self.assertTrue(inside.any() and far_out.any())
        self.assertAlmostEqual(float(np.max(np.abs(stamped[inside] - 28.0))), 0.0, places=6)
        self.assertAlmostEqual(float(np.max(np.abs(stamped[far_out] - hillside[far_out]))), 0.0, places=6)

    def test_foundation_skirts_and_retaining_walls_hillside_vs_flat(self):
        n, cell = 65, 4.0
        gx, _ = TS._grid_xz(n, cell)
        slope = 10.0 + 0.3 * gx  # drops steeply to -X
        pad = [{"name": "Hall", "center": [0.0, 0.0], "size": [32.0, 24.0], "yaw": 0.0, "height": 14.0}]

        skirts = TS.generate_foundation_skirts(slope, cell, pad)
        walls = TS.generate_retaining_walls(slope, cell, pad)
        self.assertEqual(len(skirts), 1)
        self.assertTrue(skirts[0]["collide"])
        self.assertEqual(skirts[0]["role"], "foundation_skirt")
        # Lowest edge is at x=-16 -> 10 - 4.8 = 5.2 -> top=14, bot=5.2-4=1.2
        self.assertGreater(skirts[0]["size"][1], 12.0)

        # Downhill side is West (-X): retains West edge + optional coping
        wall_names = [w["name"] for w in walls]
        self.assertTrue(any("WestRetainingWall" in nm for nm in wall_names))
        self.assertTrue(any("WestRetainingCoping" in nm for nm in wall_names))
        self.assertFalse(any("EastRetainingWall" in nm for nm in wall_names))

        # Completely flat ground at pad height produces neither skirts nor retaining walls
        flat = np.full((n, n), 14.0)
        self.assertEqual(TS.generate_foundation_skirts(flat, cell, pad), [])
        self.assertEqual(TS.generate_retaining_walls(flat, cell, pad), [])

    def test_roadbed_cross_flatness_and_grade_clamp(self):
        n, cell = 97, 4.0
        gx, gz = TS._grid_xz(n, cell)
        # Tilted cross-slope in Z + steep bump along X
        h = 20.0 + 0.35 * gz + 18.0 * np.exp(-((gx - 0.0) ** 2) / (2 * 18.0 ** 2))
        road = {
            "name": "KingRoad",
            "points": [[-120.0, 20.0, 0.0], [0.0, 32.0, 0.0], [120.0, 20.0, 0.0]],
            "width": 16.0,
            "shoulder": 12.0,
            "max_grade": 0.08,
            "smooth_passes": 4,
        }
        stamped, reps = TS.stamp_roadbeds(h, cell, [road])
        self.assertEqual(len(reps), 1)
        self.assertLessEqual(reps[0]["max_grade"], 0.081)

        # Inside roadway width (-8 <= z <= 8), cross-slope along Z at x=0 must be eliminated
        ix0 = int(np.argmin(np.abs(gx[:, 0] - 0.0)))
        in_z = np.abs(gz[ix0, :]) <= 8.0
        self.assertLess(float(np.ptp(stamped[ix0, in_z])), 0.05)

    def test_erosion_protect_mask_preserves_town_plateau_in_terrain_py(self):
        with tempfile.TemporaryDirectory() as td:
            design_path = os.path.join(td, "design.json")
            spec_path = os.path.join(td, "protect.json")
            out_prot = os.path.join(td, "prot.hm.json")
            out_open = os.path.join(td, "open.hm.json")

            design = {
                "noise": {"relief": 20, "scale": 100, "octaves": 4},
                "shapes": [
                    {"type": "plateau", "center": [0, 0], "radius": 60, "height": 50, "edge": 20, "keep": False},
                ],
            }
            protect_spec = {
                "zones": [{"center": [0, 0], "radius": 45, "margin": 12}],
                "pads": [{"center": [0, 0], "size": [32, 32]}],
                "roads": [],
            }
            with open(design_path, "w", encoding="utf-8") as fh:
                json.dump(design, fh)
            with open(spec_path, "w", encoding="utf-8") as fh:
                json.dump(protect_spec, fh)

            common = ["--design", design_path, "--size", "256", "--step", "4", "--stream", "45", "--erosion", "15000", "--thermal", "12", "--no-paint"]
            r1 = subprocess.run([sys.executable, TERRAIN_PATH, out_prot, *common, "--protect", spec_path, "--stamp-spec", spec_path],
                                capture_output=True, text=True, check=False)
            r2 = subprocess.run([sys.executable, TERRAIN_PATH, out_open, *common],
                                capture_output=True, text=True, check=False)
            self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
            self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)

            with open(out_prot, encoding="utf-8") as fh:
                hp = np.array(json.load(fh)["heights"]).reshape(65, 65)
            with open(out_open, encoding="utf-8") as fh:
                ho = np.array(json.load(fh)["heights"]).reshape(65, 65)

            gx, gz = TS._grid_xz(65, 4.0)
            inside_pad = (np.abs(gx) <= 14.0) & (np.abs(gz) <= 14.0)
            # Protected pad is flat and sits higher than the unprotected river/droplet eroded center
            self.assertLess(float(np.ptp(hp[inside_pad])), 0.05)
            self.assertGreater(float(np.mean(hp[inside_pad])), float(np.mean(ho[inside_pad])))

    def test_tile_heightmap_over_2000_studs_is_seamless_and_under_250k_per_tile(self):
        # 513 x 513 at step 8 = 4096 x 4096 studs (263,169 samples > 250k threshold!)
        nx = nz = 513
        step = 8.0
        xs = np.linspace(-2048.0, 2048.0, nx)
        zs = np.linspace(-2048.0, 2048.0, nz)
        gx, gz = np.meshgrid(xs, zs, indexing="ij")
        h = 30.0 + 18.0 * np.sin(gx / 420.0) * np.cos(gz / 380.0)
        paint = "0" * (nx * nz)
        hm = {"nx": nx, "nz": nz, "step": step, "seed": 7, "roles": ["meadow"], "paint": paint, "heights": h.ravel().tolist()}

        with tempfile.TemporaryDirectory() as td:
            manifest = TS.tile_heightmap(hm, td, prefix="bigworld", tile_studs=1024.0, overlap=1)
            self.assertTrue(manifest["tiled"])
            self.assertGreater(len(manifest["tiles"]), 1)
            self.assertEqual(manifest["size"], [4096.0, 4096.0])

            loaded = {}
            for t in manifest["tiles"]:
                # Every tile stays well below Roblox's 250,000 ground columns cap
                cols = (t["size"][0] / 4.0) * (t["size"][1] / 4.0)
                self.assertLessEqual(cols, 250000)
                with open(os.path.join(td, t["file"]), encoding="utf-8") as fh:
                    th = json.load(fh)
                loaded[(t["row"], t["col"])] = (t, np.array(th["heights"]).reshape(t["nx"], t["nz"]))

            # Adjacent horizontal & vertical tile boundaries must share exact heights in overlap columns
            max_r = max(k[0] for k in loaded)
            max_c = max(k[1] for k in loaded)
            for r in range(max_r + 1):
                for c in range(max_c):
                    t_a, h_a = loaded[(r, c)]
                    t_b, h_b = loaded[(r, c + 1)]
                    ov_z = t_a["iz1"] - t_b["iz0"] + 1
                    self.assertGreaterEqual(ov_z, 2)
                    np.testing.assert_allclose(h_a[:, -ov_z:], h_b[:, :ov_z], atol=1e-6)
            for r in range(max_r):
                for c in range(max_c + 1):
                    t_a, h_a = loaded[(r, c)]
                    t_b, h_b = loaded[(r + 1, c)]
                    ov_x = t_a["ix1"] - t_b["ix0"] + 1
                    self.assertGreaterEqual(ov_x, 2)
                    np.testing.assert_allclose(h_a[-ov_x:, :], h_b[:ov_x, :], atol=1e-6)


if __name__ == "__main__":
    unittest.main()
