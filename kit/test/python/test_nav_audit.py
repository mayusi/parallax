"""test_nav_audit.py — Tests for triangle-accurate WedgePart/.mesh.json raycasts, 3D R6+R15
capsule sweeps (stairs/ramps/explicit & auto-detected doorways), per-cell Roblox perf budgeting,
worldcheck WedgePart/meshCollide LOS refinement, and modular worldcheck backwards-compatibility.
"""

import base64
import importlib.util
import json
import math
import os
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.join(HERE, "..", "..", "world")


def _load_mod(alias, filename):
    spec = importlib.util.spec_from_file_location(alias, os.path.join(WORLD_DIR, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


NA = _load_mod("kit_world_nav_audit_test", "nav_audit.py")
WC = _load_mod("kit_world_check_nav_test", "worldcheck.py")
CV = _load_mod("kit_world_check_voxels_test", "check_voxels.py")
CL = _load_mod("kit_world_check_lints_test", "check_lints.py")
CTR = _load_mod("kit_world_check_terrain_route_test", "check_terrain_route.py")

I3 = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


def _box_mesh_verts_tris(x0, x1, y0, y1, z0, z1, base_idx=0):
    verts = [
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ]
    faces = [
        (0, 3, 2), (0, 2, 1),  # -Z
        (4, 5, 6), (4, 6, 7),  # +Z
        (0, 1, 5), (0, 5, 4),  # -Y
        (3, 7, 6), (3, 6, 2),  # +Y
        (0, 4, 7), (0, 7, 3),  # -X
        (1, 2, 6), (1, 6, 5),  # +X
    ]
    tris = [[a + base_idx, b + base_idx, c + base_idx] for a, b, c in faces]
    return verts, tris


def _arch_mesh_data():
    """Build a 10x10x4 arch mesh with a 6x8 clear central opening (x in [-3, 3], y in [0, 8])."""
    verts, tris = [], []
    # Left pillar: x in [-5, -3], y in [0, 10], z in [-2, 2]
    v, t = _box_mesh_verts_tris(-5.0, -3.0, 0.0, 10.0, -2.0, 2.0, len(verts))
    verts += v
    tris += t
    # Right pillar: x in [3, 5], y in [0, 10], z in [-2, 2]
    v, t = _box_mesh_verts_tris(3.0, 5.0, 0.0, 10.0, -2.0, 2.0, len(verts))
    verts += v
    tris += t
    # Top lintel: x in [-5, 5], y in [8, 10], z in [-2, 2]
    v, t = _box_mesh_verts_tris(-5.0, 5.0, 8.0, 10.0, -2.0, 2.0, len(verts))
    verts += v
    tris += t
    return verts, tris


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

    def test_mesh_json_arch_exact_raycast_and_capsule_sweep(self):
        verts, tris = _arch_mesh_data()
        with tempfile.TemporaryDirectory() as td:
            # 1. verts/tris schema via meshFile
            arch_path = os.path.join(td, "stone_arch.mesh.json")
            with open(arch_path, "w", encoding="utf-8") as fh:
                json.dump({"verts": verts, "tris": tris}, fh)

            arch = {
                "name": "StoneArch",
                "class": "MeshPart",
                "meshFile": arch_path,
                "pos": [0.0, 5.0, 0.0],
                "size": [10.0, 10.0, 4.0],
                "rot": I3,
                "meshCollide": True,
            }
            # Ray straight through the open archway (an AABB approximation would falsely block this!)
            self.assertTrue(NA.los_exact([arch], [0.0, 4.0, -6.0], [0.0, 4.0, 6.0]))
            # Ray hitting left pillar and top lintel
            self.assertFalse(NA.los_exact([arch], [-4.0, 4.0, -6.0], [-4.0, 4.0, 6.0]))
            self.assertFalse(NA.los_exact([arch], [0.0, 9.0, -6.0], [0.0, 9.0, 6.0]))

            # Capsule sweep through arch opening passes BOTH R6 and R15
            for rig_name in ("r6", "r15"):
                sw_ok = NA.sweep_capsule_path([[0.0, 0.0, -5.0], [0.0, 0.0, 5.0]], rig_name, [arch])
                self.assertTrue(sw_ok["passed"], (rig_name, sw_ok["failures"]))
                # Sweeping into the left pillar fails cleanly
                sw_hit = NA.sweep_capsule_path([[-3.5, 0.0, -5.0], [-3.5, 0.0, 5.0]], rig_name, [arch])
                self.assertFalse(sw_hit["passed"], rig_name)

            # 2. vertices/faces schema + 90-degree Y rotation + scaling via meshPath
            faces_path = os.path.join(td, "arch_faces.mesh.json")
            with open(faces_path, "w", encoding="utf-8") as fh:
                json.dump({"vertices": verts, "faces": tris}, fh)

            rot_y90 = [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]
            arch_rot = {
                "name": "RotatedArch",
                "meshPath": faces_path,
                "pos": [20.0, 10.0, 0.0],
                "size": [20.0, 20.0, 8.0],  # 2x scale: opening is now 12 wide along Z, 16 tall
                "rot": rot_y90,
                "collide": True,
            }
            # Now opening runs along X through (20, 6, 0)
            self.assertTrue(NA.los_exact([arch_rot], [10.0, 6.0, 0.0], [30.0, 6.0, 0.0]))
            # Top lintel is at y in [16, 20]
            self.assertFalse(NA.los_exact([arch_rot], [10.0, 18.0, 0.0], [30.0, 18.0, 0.0]))

            # 3. Missing .mesh.json falls back cleanly to AABB box without error
            missing_part = {
                "name": "MissingMesh",
                "meshFile": os.path.join(td, "does_not_exist.mesh.json"),
                "pos": [0.0, 5.0, 0.0],
                "size": [4.0, 10.0, 4.0],
                "rot": I3,
                "meshCollide": True,
            }
            self.assertFalse(NA.los_exact([missing_part], [0.0, 5.0, -6.0], [0.0, 5.0, 6.0]))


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

    def test_auto_doorway_jamb_pair_detection_and_rig_sweeps(self):
        floor = {"name": "Floor", "class": "Part", "pos": [0.0, -1.0, 0.0], "size": [40.0, 2.0, 40.0], "rot": I3, "collide": True}

        # 1. Wide tall doorway (gap=5.0, lintel bottom at y=8.0) -> auto-detected and passes R6 + R15
        wall_l = {"name": "WallLeft", "class": "Part", "pos": [-6.5, 5.0, 0.0], "size": [8.0, 10.0, 1.5], "rot": I3, "collide": True}
        wall_r = {"name": "WallRight", "class": "Part", "pos": [6.5, 5.0, 0.0], "size": [8.0, 10.0, 1.5], "rot": I3, "collide": True}
        tall_lintel = {"name": "TallLintel", "class": "Part", "pos": [0.0, 9.0, 0.0], "size": [6.0, 2.0, 1.5], "rot": I3, "collide": True}
        detected_ok = NA.detect_doorways([floor, wall_l, wall_r, tall_lintel])
        self.assertEqual(len(detected_ok), 1)
        self.assertAlmostEqual(detected_ok[0]["width"], 5.0, places=2)
        self.assertAlmostEqual(detected_ok[0]["height"], 8.0, places=2)
        rep_ok = NA.audit_stairs_ramps_doorways({"parts": [floor, wall_l, wall_r, tall_lintel]})
        self.assertTrue(rep_ok["passed"], rep_ok["failures"])
        self.assertEqual(rep_ok["checked"]["auto_doorways"], 1)

        # 2. Tight R15-only narrow wall opening (gap=2.10, no explicit doorways list) -> R6 passes, R15 fails
        narrow_l = {"name": "NarrowWallL", "class": "Part", "pos": [-5.05, 5.0, 0.0], "size": [8.0, 10.0, 1.5], "rot": I3, "collide": True}
        narrow_r = {"name": "NarrowWallR", "class": "Part", "pos": [5.05, 5.0, 0.0], "size": [8.0, 10.0, 1.5], "rot": I3, "collide": True}
        rep_narrow = NA.audit_stairs_ramps_doorways({"parts": [floor, narrow_l, narrow_r]})
        self.assertEqual(rep_narrow["checked"]["auto_doorways"], 1)
        self.assertTrue(rep_narrow["rigs"]["r6"]["passed"], rep_narrow["rigs"]["r6"]["failures"])
        self.assertFalse(rep_narrow["rigs"]["r15"]["passed"])
        self.assertTrue(any(f["rig"] == "r15" and f["source"] == "auto" for f in rep_narrow["failures"]))

        # 3. Low-lintel opening (gap=4.0, lintel bottom at y=5.2) -> R6 passes (5.0), R15 fails (5.5)
        low_l = {"name": "GateWallL", "class": "Part", "pos": [-6.0, 5.0, 0.0], "size": [8.0, 10.0, 1.5], "rot": I3, "collide": True}
        low_r = {"name": "GateWallR", "class": "Part", "pos": [6.0, 5.0, 0.0], "size": [8.0, 10.0, 1.5], "rot": I3, "collide": True}
        low_lintel = {"name": "LowLintel", "class": "Part", "pos": [0.0, 6.2, 0.0], "size": [5.0, 2.0, 1.5], "rot": I3, "collide": True}
        rep_low = NA.audit_stairs_ramps_doorways({"parts": [floor, low_l, low_r, low_lintel]})
        self.assertEqual(rep_low["checked"]["auto_doorways"], 1)
        self.assertTrue(rep_low["rigs"]["r6"]["passed"], rep_low["rigs"]["r6"]["failures"])
        self.assertFalse(rep_low["rigs"]["r15"]["passed"])
        self.assertTrue(any(f["issue"] == "low_lintel" and f["rig"] == "r15" for f in rep_low["failures"]))

        # 4. Window with sill filling lower band y=0..3.5 must NOT be misclassified as a doorway
        sill = {"name": "WindowSill", "class": "Part", "pos": [0.0, 1.75, 0.0], "size": [5.0, 3.5, 1.5], "rot": I3, "collide": True}
        self.assertEqual(NA.detect_doorways([floor, wall_l, wall_r, tall_lintel, sill]), [])

    def test_wedge_ramp_slope_threshold(self):
        gentle = {"name": "GentleRamp", "class": "WedgePart", "pos": [0.0, 3.0, 0.0], "size": [8.0, 6.0, 12.0], "rot": I3, "collide": True}
        steep = {"name": "SteepRamp", "class": "WedgePart", "pos": [20.0, 7.0, 0.0], "size": [8.0, 14.0, 10.0], "rot": I3, "collide": True}
        rep_ok = NA.audit_stairs_ramps_doorways({"parts": [gentle]})
        self.assertTrue(rep_ok["passed"], rep_ok["failures"])
        rep_steep = NA.audit_stairs_ramps_doorways({"parts": [steep]})
        self.assertFalse(rep_steep["passed"])
        self.assertTrue(any(f["kind"] == "ramp" for f in rep_steep["failures"]))


class VoxelLosRefinementTests(unittest.TestCase):
    def test_worldcheck_wedge_los_refinement_eliminates_voxel_bloat_false_occlusion(self):
        floor = {"name": "Floor", "class": "Part", "pos": [0.0, -1.0, 0.0], "size": [40.0, 2.0, 40.0], "rot": I3, "collide": True}
        # WedgePart centered at (0, 5, 0), size (10, 10, 10): slope is y = z + 5.
        wedge = {"name": "RoofSlope", "class": "WedgePart", "pos": [0.0, 5.0, 0.0], "size": [10.0, 10.0, 10.0], "rot": I3, "collide": True}
        wall = {"name": "SolidWall", "class": "Part", "pos": [0.0, 5.0, 12.0], "size": [20.0, 10.0, 2.0], "rot": I3, "collide": True}

        # Coarse res=2.0 grid fills voxel [y=4..6, z=0..2] because centre (y=5.0, z=1.0) is inside wedge.
        g = WC.Grid([-20.0, -2.0, -20.0], [20.0, 16.0, 20.0], 2.0)
        g.fill_part(floor)
        g.fill_part(wedge)
        g.fill_part(wall)

        # Ray at y=5.8, z=0.1 is 0.7 studs ABOVE true slope (y=5.1), yet passes through occupied wedge voxel [4..6, 0..2]!
        a_clear = np.array([[-12.0, 5.8, 0.1]])
        b_clear = np.array([[12.0, 5.8, 0.1]])
        self.assertFalse(bool(WC.los_mask(g, a_clear, b_clear, step=0.5, refine_exact=False)[0]))
        self.assertTrue(bool(WC.los_mask(g, a_clear, b_clear, step=0.5, refine_exact=True)[0]))

        # Ray through solid lower half of wedge (y=4.0, z=3.0, below slope y=8.0) stays occluded
        a_solid = np.array([[-12.0, 4.0, 3.0]])
        b_solid = np.array([[12.0, 4.0, 3.0]])
        self.assertFalse(bool(WC.los_mask(g, a_solid, b_solid, step=0.5, refine_exact=True)[0]))

        # Ray that passes over wedge AND hits SolidWall behind it must stay occluded (base voxel hit)
        a_wall = np.array([[0.0, 5.8, -8.0]])
        b_wall = np.array([[0.0, 5.8, 16.0]])
        self.assertFalse(bool(WC.los_mask(g, a_wall, b_wall, step=0.5, refine_exact=True)[0]))

    def test_worldcheck_mesh_collide_los_refinement_sees_through_arch(self):
        # Arch with threshold sill (y=0..0.2) and keystone-split lintel (y=8..10) so vertices exist
        # at both bottom and top of the central column x=0 (closing the arch under column-fill voxels).
        verts, tris = _arch_mesh_data()
        for box in (
            (-5.0, 0.0, 0.0, 0.2, -2.0, 2.0),
            (0.0, 5.0, 0.0, 0.2, -2.0, 2.0),
            (-5.0, 0.0, 8.0, 10.0, -2.0, 2.0),
            (0.0, 5.0, 8.0, 10.0, -2.0, 2.0),
        ):
            v, t = _box_mesh_verts_tris(*box, len(verts))
            verts += v
            tris += t
        flat_tris = [verts[idx] for tri in tris for idx in tri]
        buf = base64.b64encode(np.array(flat_tris, "<f4").tobytes()).decode("ascii")
        with tempfile.TemporaryDirectory() as td:
            mpath = os.path.join(td, "arch_hull.mesh.json")
            with open(mpath, "w", encoding="utf-8") as fh:
                json.dump({"tris": len(tris), "min": [-5, 0, -2], "max": [5, 10, 2], "position": buf}, fh)
            part = {
                "name": "ArchMesh",
                "mesh": "arch_hull",
                "meshCollide": True,
                "pos": [0.0, 5.0, 0.0],
                "size": [10.0, 10.0, 4.0],
                "rot": I3,
            }
            w = {"parts": [part]}
            WC.mesh_hulls(w, td)
            g = WC.Grid([-12.0, -2.0, -12.0], [12.0, 14.0, 12.0], 1.0)
            g.fill_part(part)

            # Column-fill voxels close the archway opening; exact nav_audit refinement opens it!
            a = np.array([[0.2, 4.0, -8.0]])
            b = np.array([[0.2, 4.0, 8.0]])
            self.assertFalse(bool(WC.los_mask(g, a, b, step=0.5, refine_exact=False)[0]))
            self.assertTrue(bool(WC.los_mask(g, a, b, step=0.5, refine_exact=True, mesh_dirs=td)[0]))
            # Pillar column remains solid after exact refinement
            self.assertFalse(bool(WC.los_mask(g, np.array([[-4.8, 4.0, -8.0]]), np.array([[-4.8, 4.0, 8.0]]), step=0.5, refine_exact=True, mesh_dirs=td)[0]))


class BackwardsCompatDecompositionTests(unittest.TestCase):
    def test_worldcheck_reexports_all_extracted_module_symbols(self):
        for sym in ("Grid", "standable_levels", "build_graph", "fine_walk", "fine_reach", "fine_trap", "los_mask", "Lane", "mesh_hulls", "mesh_points"):
            self.assertTrue(hasattr(CV, sym), f"check_voxels missing {sym}")
            self.assertTrue(hasattr(WC, sym), f"worldcheck missing re-export {sym}")
        for sym in ("scale_check", "look_lint", "fixture_lint", "footpath_lint", "zfight_lint", "design_lint", "lamp_density", "steep_lint"):
            self.assertTrue(hasattr(CL, sym), f"check_lints missing {sym}")
            self.assertTrue(hasattr(WC, sym), f"worldcheck missing re-export {sym}")
        for sym in ("terrain_route", "_remake", "_heights_hash", "ROUTE_TOLERANCE", "RIVER_EFFECT_MIN", "DEM_FOLLOW_MIN"):
            self.assertTrue(hasattr(CTR, sym), f"check_terrain_route missing {sym}")
            self.assertTrue(hasattr(WC, sym), f"worldcheck missing re-export {sym}")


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
