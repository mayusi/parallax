"""test_interior_dresser.py — Tests for semantic interior furnishing, doorway/walk-lane
keepout compliance, clustered street vignettes, and >= 7.5-stud footpath preservation.
"""

import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DRESS_PATH = os.path.join(HERE, "..", "..", "world", "interior_dresser.py")

_spec = importlib.util.spec_from_file_location("kit_world_interior_dresser_test", DRESS_PATH)
ID = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ID)


class InteriorDresserTests(unittest.TestCase):
    def test_rooms_across_roles_and_styles_keep_doors_and_walk_lanes_clear(self):
        specs = [
            ("tavern", "medieval_stone", [{"side": "S", "offset": 0.0, "width": 5.0}, {"side": "E", "offset": 2.0, "width": 5.0}]),
            ("bedroom", "japanese_timber", [{"side": "W", "offset": -2.0, "width": 5.0}]),
            ("smithy", "medieval_stone", [{"side": "S", "offset": 0.0, "width": 5.0}]),
            ("office", "cyberpunk_concrete", [{"side": "N", "offset": 0.0, "width": 5.5}]),
            ("shrine", "desert_sandstone", [{"side": "S", "offset": 0.0, "width": 5.0}]),
        ]
        for role, style, doors in specs:
            room = {
                "name": f"Test_{role}",
                "role": role,
                "center": [0.0, 0.0, 0.0],
                "size": [32.0, 12.0, 28.0],
                "doors": doors,
            }
            out = ID.dress_room(room, style=style, seed=3)
            self.assertGreaterEqual(len(out["parts"]), 4, (role, style))
            self.assertTrue(out["clearance"]["passed"], (role, style, out["clearance"]["violations"]))
            # Non-colliding clutter (rug/candle) must disable shadow + query/collide overhead
            clutter = [p for p in out["parts"] if p.get("role") == "decor_clutter"]
            self.assertTrue(all((not c["collide"]) and (not c["castShadow"]) for c in clutter))

    def test_verify_clearance_catches_blocked_walk_lane(self):
        room = {"center": [0.0, 0.0, 0.0], "size": [24.0, 12.0, 24.0], "doors": [{"side": "S", "offset": 0.0, "width": 5.0}]}
        keepouts = ID.build_room_keepouts(room)
        blocker = {"name": "BlockedCrate", "pos": [0.0, 1.5, 9.0], "size": [3.0, 3.0, 3.0], "collide": True}
        rep = ID.verify_clearance([blocker], keepouts)
        self.assertFalse(rep["passed"])
        self.assertEqual(rep["violations"][0]["part"], "BlockedCrate")

    def test_street_dressing_reserves_wide_central_footpath_and_clusters_props(self):
        segments = [
            {
                "name": "MarketAvenue",
                "from": [-60.0, 0.0],
                "to": [60.0, 0.0],
                "width": 24.0,
                "y": 0.0,
                "doors": [{"pos": [-20.0, -12.0], "width": 5.0}],
            },
            {
                "name": "CrossLane",
                "from": [0.0, -40.0],
                "to": [0.0, 40.0],
                "width": 22.0,
                "y": 0.0,
            },
        ]
        res = ID.dress_street(segments, style="modern_urban", seed=5, footpath_width=7.5)
        self.assertTrue(res["clearance"]["passed"], res["clearance"]["violations"])
        self.assertGreater(len(res["parts"]), 2)
        # Ensure colliding props sit outside +-3.75 stud central footpath of MarketAvenue along x
        col_x_seg = [p for p in res["parts"] if p["collide"] and abs(p["pos"][0]) > 15.0]
        self.assertTrue(all(abs(p["pos"][2]) > 3.75 for p in col_x_seg))


if __name__ == "__main__":
    unittest.main()
