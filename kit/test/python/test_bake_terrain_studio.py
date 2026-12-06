"""Tests for kit/world/bake_terrain_studio.py: Studio edit-mode terrain baker snippet generation and CLI."""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "world"))
import bake_terrain_studio as bts  # noqa: E402


class BakeTerrainStudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="parallax_bake_terrain_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_4x4_manifest(self) -> str:
        tiles = []
        for r in range(4):
            for c in range(4):
                tiles.append(
                    {
                        "id": f"r{r}_c{c}",
                        "row": r,
                        "col": c,
                        "center": [-2048 + 1024 * (r + 0.5), 0, -2048 + 1024 * (c + 0.5)],
                        "size": [1024, 1024],
                        "file": f"world_r{r}_c{c}.hm.json",
                    }
                )
        manifest_path = os.path.join(self.tmp, "world.tiles.json")
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "tiled": True,
                    "size": [4096, 4096],
                    "center": [0, 0, 0],
                    "tiles": tiles,
                },
                fh,
            )
        return manifest_path

    def test_build_bake_snippet_contains_apply_all_stamp_and_summary(self):
        code = bts.build_bake_snippet(
            "OpenValley",
            tile_summary={"tile_count": 16, "estimated_columns": 1048576},
        )
        self.assertIn("RunService:IsRunning()", code)
        self.assertIn("Environment.applyAll()", code)
        self.assertIn('Workspace:FindFirstChild("KitWorld")', code)
        self.assertIn('root:SetAttribute("KitTerrainBaked", true)', code)
        self.assertIn('desc:SetAttribute("KitTerrainBaked", true)', code)
        self.assertIn("Workspace.Terrain:CountCells()", code)
        self.assertIn('local WORLD_LABEL = "OpenValley"', code)
        self.assertIn("local EXPECTED_TILES = 16", code)
        self.assertIn("local EXPECTED_COLUMNS = 1048576", code)
        self.assertIn("local CLEAR_EXISTING = false", code)
        self.assertIn("0 ms join-time", code)

    def test_build_bake_snippet_supports_clear_and_frame_budget_options(self):
        code = bts.build_bake_snippet(
            "MountainPass",
            clear_existing=True,
            max_ms_per_frame=12,
            stamp_descendants=False,
        )
        self.assertIn("local CLEAR_EXISTING = true", code)
        self.assertIn("local STAMP_DESCENDANTS = false", code)
        self.assertIn("Environment.applyAll({ bake = true, stream = false, maxMsPerFrame = 12 })", code)
        self.assertIn("Workspace.Terrain:Clear()", code)

    def test_inspect_blueprint_and_tiles_manifest(self):
        manifest_path = self._write_4x4_manifest()
        bp_path = os.path.join(self.tmp, "Highlands.json")
        with open(bp_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "name": "Highlands",
                    "terrain": [
                        {"tiled_heightmap": {"material": "Grass", "source": "world.tiles.json"}},
                        {"water": {"center": [0, -2, 0], "size": [512, 8, 512]}},
                    ],
                },
                fh,
            )

        manifest_info = bts.inspect_tiles_manifest(manifest_path)
        self.assertEqual(manifest_info["tile_count"], 16)
        self.assertEqual(manifest_info["estimated_columns"], 16 * (1024 // 4) * (1024 // 4))

        bp_info = bts.inspect_blueprint(bp_path)
        self.assertEqual(bp_info["world"], "Highlands")
        self.assertEqual(bp_info["op_count"], 2)
        self.assertEqual(bp_info["tile_count"], 16)
        self.assertEqual(bp_info["estimated_columns"], 1048576)

    def test_cli_generates_bake_terrain_luau_and_emits_json(self):
        manifest_path = self._write_4x4_manifest()
        out_luau = os.path.join(self.tmp, "out", "bake_terrain.luau")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = bts.main([out_luau, "--world", "Steppe", "--tiles", manifest_path, "--clear"])

        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(out_luau))
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["world"], "Steppe")
        self.assertEqual(payload["tile_count"], 16)
        self.assertEqual(payload["estimated_columns"], 1048576)
        self.assertTrue(payload["clear_existing"])

        written = open(out_luau, "r", encoding="utf-8").read()
        self.assertIn("Environment.applyAll()", written)
        self.assertIn('root:SetAttribute("KitTerrainBaked", true)', written)
        self.assertIn("local CLEAR_EXISTING = true", written)

    def test_cli_returns_nonzero_on_invalid_tiles_manifest(self):
        bad_manifest = os.path.join(self.tmp, "bad.tiles.json")
        with open(bad_manifest, "w", encoding="utf-8") as fh:
            json.dump({"tiled": False}, fh)
        out_luau = os.path.join(self.tmp, "bake_terrain.luau")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = bts.main([out_luau, "--tiles", bad_manifest])

        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(payload["status"], "error")


if __name__ == "__main__":
    unittest.main()
