"""Blender 5.2 end-to-end verification test for Gauntlet Model #6 (Modular Industrial Airlock Bulkhead)."""

import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import cad_check  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
SCRIPT = os.path.join(ROOT, "kit", "examples", "gauntlet", "flow6_airlock_bulkhead_trim.py")


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestGauntlet6AirlockBulkhead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        proc = subprocess.run(
            [
                BLENDER,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "-P",
                SCRIPT,
                "--",
                "--trim-res",
                "2048",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        marker = "GAUNTLET6_RESULT "
        idx = proc.stdout.find(marker)
        if proc.returncode != 0 or idx < 0:
            raise AssertionError(
                f"Gauntlet #6 failed (code {proc.returncode}):\n{proc.stdout[-2000:]}\n{proc.stderr[-1500:]}"
            )
        # Extract JSON block starting after marker
        raw_tail = proc.stdout[idx + len(marker) :]
        dec = json.JSONDecoder()
        cls.data, _ = dec.raw_decode(raw_tail.lstrip())

    def test_dimensions_and_single_2k_trim_atlas(self):
        dims = self.data["dimensions_m"]
        # Modular Industrial Airlock Bulkhead ~ 2.2 m wide x 2.4 m tall
        self.assertGreaterEqual(dims[0], 2.0)
        self.assertLessEqual(dims[0], 2.45)
        self.assertGreaterEqual(dims[2], 2.25)
        self.assertLessEqual(dims[2], 2.55)

        # Single 2K trim atlas only (zero unique per-part bakes!)
        self.assertTrue(self.data["single_atlas_verified"])
        self.assertEqual(self.data["atlas"]["res"], 2048)
        self.assertEqual(self.data["atlas"]["band_count"], 8)
        self.assertLess(self.data["atlas"]["elapsed_s"], 3.0)

        tuv = self.data["trim_uv"]
        self.assertTrue(tuv["ok"])
        self.assertEqual(tuv["max_v_bleed"], 0.0)
        # Verify all 8 bands of the trim atlas are actively utilized on the bulkhead door!
        self.assertEqual(len(tuv["band_assignments"]), 8)

    def test_topo_audit_100pct_and_craft_audit_a_grade(self):
        ta = self.data["topo_audit"]
        self.assertTrue(ta["pass"], ta)
        self.assertEqual(ta["passed_parts"], ta["part_count"])
        self.assertEqual(ta["total_ngons"], 0)
        self.assertLess(ta["worst_sliver_rate"], 0.003)
        self.assertEqual(ta["min_sharp_seam_sync"], 1.0)
        self.assertGreaterEqual(ta["quad_rate"], 0.99)

        ca = self.data["craft_audit"]
        self.assertGreaterEqual(ca["craft_score"], 88.0, ca)
        self.assertIn(ca["grade"], ("A+", "A", "A-"), ca)

        # Craft Audit v2 Dual-UV Trim Grounding & UV Distortion checks
        diag = ca.get("diagnostics", {})
        self.assertEqual(diag.get("trim_grounding", {}).get("score"), 100.0, diag)
        self.assertEqual(diag.get("trim_grounding", {}).get("ungrounded_count"), 0, diag)
        self.assertGreaterEqual(diag.get("uv_distortion", {}).get("score", 0.0), 90.0, diag)

        gnd = self.data.get("dual_uv_grounding", {})
        self.assertTrue(gnd.get("ok"), gnd)
        self.assertTrue(gnd.get("uv0_preserved"), gnd)
        self.assertGreater(gnd.get("uv1_islands", 0), 0, gnd)


if __name__ == "__main__":
    unittest.main()
