"""test_nav_audit.py — Tests for triangle-accurate WedgePart raycasts, 3D R6+R15
capsule sweeps (stairs/ramps/doorways), per-cell Roblox perf budgeting, and worldcheck hook.
"""

import importlib.util
import json
import math
import os
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
NAV_PATH = os.path.join(HERE, "..", "..", "world", "nav_audit.py")
WC_PATH = os.path.join(HERE, "..", "..", "world", "worldcheck.py")

_spec_na = importlib.util.spec_from_file_location("kit_world_nav_audit_test", NAV_PATH)
NA = importlib.util.module_from_spec(_spec_na)
_spec_na.loader.exec_module(NA)

_spec_wc = importlib.util.spec_from_file_location("kit_world_check_nav_test", WC_PATH)
WC = importlib.util.module_from_spec(_spec_wc)
_spec_wc.loader.exec_module(WC)

I3 = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


class TriangleRaycastTests(unittest.TestCase):
    def test_wedge_part_sightline_clears_open_upper_front_and_hits_slope(self):
        # WedgePart centered at (0, 5, 0) with size (10, 10, 10):
        # full height y=10 at +Z (+5), slopes linearly down to y=0 at -Z (-5).
        wedge = {"name": "Ramp", "class": "WedgePart", "pos": [0, 5, 0], "size": [10, 10, 10], "rot": I3, "collide": True}

        # Sightline across open upper-front quadrant (-4 <= z <= 0, y = 7.5: strictly above slope y<=5)
        self.assertTrue(NA.los_exact([wedge], [-12.0, 7.5, -2.5], [12.0, 7.5, -2.5]))

        # Sightline across lower-back solid half (z = +3, y = 4.0 < slope y=8.0) is occluded
        self.assertFalse(NA.los_exact([wedge], [-12.0, 4.0, 3.0], [12.0, 4.0, 3.0]))

        # Downward raycast hits exact sloped face at (0, 5.0, 0) with normal (0, 1/sqrt2, -1/sqrt2)
        hit = NA.raycast_parts([wedge], [0.0, 12.0, 0.0], [0.0, -1.0, 0.0], 20.0)
        self.assertTrue(hit["hit"])
        self.assertAlmostEqual(hit["dist"], 7.0, places=5)
        self.assertAlmostEqual(hit["point"][1], 5.0, places=5)
        s2 = 1.0 / math.sqrt(2.0)
        self.assertAlmostEqual(hit["normal"][1], s2, places=5)
        self.assertAlmostEqual(hit["normal"][2], -s2, places=5)


class CapsuleSweepTests(unittest.TestCase):
    def test_stairs_clear_and_low_lintel_caught(self):
        steps = []
        for k in range(1, 6):
            h = float(k)
            steps.append({"name": "Step", "class": "Part", "pos": [k * 2.0 - 1.0, h / 2.0, 0.0], "size": [2.0, h, 6.0], "rot": I3, "collide": True})
        w_ok = {"name": "StairsOK", "parts": steps}
        rep_ok = NA.audit_stairs_ramps_doorways(w_ok)
        self.assertTrue(rep_ok["passed"], rep_ok["failures"])
        self.assertEqual(rep_ok["checked"]["stairs"], 1)

        # Hang a low header over tread 4 (tread top at y=4.0, header bottom at y=8.2 -> clear 4.2 < R6 5.0)
        lintel = {"name": "LowHeader", "class": "Part", "pos": [7.0, 9.2, 0.0], "size": [4.0, 2.0, 8.0], "rot": I3, "collide": True}
        w_bad = {"name": "StairsLow", "parts": steps + [lintel]}
        rep_bad = NA.audit_stairs_ramps_doorways(w_bad)
        self.assertFalse(rep_bad["passed"])
        self.assertTrue(any(f["rig"] == "r6" and f["kind"] == "stairs" for f in rep_bad["failures"]))
        self.assertTrue(any(f["rig"] == "r15" and f["kind"] == "stairs" for f in rep_bad["failures"]))

    def test_doorway_differentiates_r6_and_r15_width_and_headroom(self):
        # Clear opening width = 2.10 studs (jamb inner edges at x = +-1.05): passes R6 (radius 1.0), fails R15 (1.1)
        jamb_l = {"name": "JambL", "class": "Part", "pos": [-2.55, 4.0, 0.0], "size": [3.0, 8.0, 2.0], "rot": I3, "collide": True}
        jamb_r = {"name": "JambR", "class": "Part", "pos": [2.55, 4.0, 0.0], "size": [3.0, 8.0, 2.0], "rot": I3, "collide": True}
        door = {"name": "TightDoor", "from": [0.0, 0.0, -4.0], "to": [0.0, 0.0, 4.0]}
        rep = NA.audit_stairs_ramps_doorways({"parts": [jamb_l, jamb_r], "doorways": [door]})
        self.assertTrue(rep["rigs"]["r6"]["passed"], rep["rigs"]["r6"]["failures"])
        self.assertFalse(rep["rigs"]["r15"]["passed"])

        # Lintel bottom at y=5.2: passes R6 (height 5.0), fails R15 (height 5.5)
        lintel = {"name": "DoorLintel", "class": "Part", "pos": [0.0, 6.2, 0.0], "size": [8.0, 2.0, 2.0], "rot": I3, "collide": True}
        rep2 = NA.audit_stairs_ramps_doorways({"parts": [lintel], "doorways": [door]})
        self.assertTrue(rep2["rigs"]["r6"]["passed"])
        self.assertFalse(rep2["rigs"]["r15"]["passed"])

    def test_wedge_ramp_slope_threshold(self):
        gentle = {"name": "GentleRamp", "class": "WedgePart", "pos": [0.0, 3.0, 0.0], "size": [8.0, 6.0, 12.0], "rot": I3, "collide": True}
        steep = {"name": "SteepRamp", "class": "WedgePart", "pos": [20.0, 7.0, 0.0], "size": [8.0, 14.0, 10.0], "rot": I3, "collide": True}
        rep_ok = NA.audit_stairs_ramps_doorways({"parts": [gentle]})
        self.assertTrue(rep_ok["passed"], rep_ok["failures"])
        rep_steep = NA.audit_stairs_ramps_doorways({"parts": [steep]})
        self.assertFalse(rep_steep["passed"])
        self.assertTrue(any(f["kind"] == "ramp" for f in rep_steep["failures"]))


class PerfBudgeterTests(unittest.TestCase):
    def test_per_cell_budgets_identify_hotspots(self):
        parts = []
        # 10 shadow lights inside cell (0, 0) -> exceeds shadow_lights=8 budget
        for i in range(10):
            parts.append({
                "name": f"Torch{i}",
                "pos": [10.0 + i * 2.0, 4.0, 10.0],
                "size": [1, 2, 1],
                "rot": I3,
                "class": "Part",
                "material": "Metal",
                "color": [200, 120, 40],
                "children": [{"kind": "light", "spec": {"shadows": True}}],
            })
        # Sparse clean part in cell (2, 0)
        parts.append({"name": "Pillar", "pos": [600.0, 5.0, 20.0], "size": [4, 10, 4], "rot": I3, "class": "Part"})

        rep = NA.audit_perf_cells({"parts": parts}, cell_size=256.0)
        self.assertEqual(rep["cell_count"], 2)
        self.assertFalse(rep["passed"])
        self.assertEqual(len(rep["over_budget_cells"]), 1)
        self.assertEqual(rep["over_budget_cells"][0]["cell"], [0, 0])
        self.assertEqual(rep["over_budget_cells"][0]["shadow_lights"], 10)
        self.assertTrue(any("shadow_lights 10 > 8" in w for w in rep["warnings"]))

    def test_worldcheck_integration_attaches_rig_and_perf_stats(self):
        floor = {"name": "Floor", "pos": [0, -1, 0], "size": [60, 2, 60], "rot": I3, "collide": True, "class": "Part"}
        spawn = {"name": "Spawn0", "pos": [0, 0.5, -18], "size": [4, 1, 4], "rot": I3, "collide": True, "class": "Part", "spawn": True}
        ramp = {"name": "Ramp", "class": "WedgePart", "pos": [0, 3, 10], "size": [8, 6, 12], "rot": I3, "collide": True}
        w = {"name": "NavCheckTest", "parts": [floor, spawn, ramp], "terrain": {"ground": [], "solids": [], "water": []}}

        with tempfile.TemporaryDirectory() as td:
            wp = os.path.join(td, "w.json")
            with open(wp, "w", encoding="utf-8") as fh:
                json.dump(w, fh)
            res = WC.run(wp, td)
            self.assertEqual(res["status"], "pass")
            self.assertIn("rig_capsule", res["stats"])
            self.assertTrue(res["stats"]["rig_capsule"]["passed"])
            self.assertEqual(res["stats"]["rig_capsule"]["checked"]["ramps"], 1)
            self.assertIn("perf_cells", res["stats"])
            self.assertEqual(res["stats"]["perf_cells"]["over_budget_count"], 0)


if __name__ == "__main__":
    unittest.main()
