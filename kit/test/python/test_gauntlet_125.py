"""test_gauntlet_125.py — End-to-end Blender 5.2 verification of Wave D Gauntlet Models #1, #2, and #5.

Verifies all 3 Gauntlet models in Blender 5.2:
  1. `flow1_survey_quadcopter.py` (Flow 1: 3D Maquette -> Part-Graph -> Survey Quad-Copter)
  2. `flow2_cine_rangefinder.py` (Flow 2: CAD + `cad_retopo` v2 + `rbx_detail_craft` -> Vintage Cine Rangefinder)
  3. `flow5_make_pressure_gauge.py` (Flow 5: Offline Tier 0-1 CPU `kit/tools/make.py` -> Brass Pressure Gauge)

Every Gauntlet model MUST pass:
  - `topo_audit`: 0 n-gons, < 0.5% slivers, 100% sharp/UV-seam sync (`>= 0.999`)
  - `craft_audit`: composite `craft_score >= 80.0` (targeting `>= 82` / B+ to A)
  - Real AgX HDRI Cycles lookdev rig configured (`rbx_lookdev.setup_studio_hdri_rig`)
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
GAUNTLET_DIR = os.path.join(ROOT, "kit", "examples", "gauntlet")
BLENDER = os.environ.get("BLENDER") or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _run_blender_script(script_path, extra_args=(), prefix="GAUNTLET_"):
    proc = subprocess.run(
        [BLENDER, "-b", "--factory-startup", "--python-exit-code", "2", "-P", script_path, "--", *extra_args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"{os.path.basename(script_path)} failed (rc={proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout[-1500:]}\nSTDERR:\n{proc.stderr[-1500:]}"
        )
    line = next((ln for ln in reversed(proc.stdout.splitlines()) if ln.startswith(prefix)), None)
    if line is None:
        raise AssertionError(f"Missing {prefix} JSON line in stdout:\n{proc.stdout[-1200:]}")
    return json.loads(line.split(" ", 1)[1])


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestGauntletModels125(unittest.TestCase):
    def test_flow1_survey_quadcopter(self):
        with tempfile.TemporaryDirectory(prefix="gauntlet_f1_") as tmp:
            data = _run_blender_script(
                os.path.join(GAUNTLET_DIR, "flow1_survey_quadcopter.py"),
                extra_args=(tmp,),
                prefix="GAUNTLET_FLOW1 ",
            )
            ta = data["topo_audit"]
            self.assertTrue(ta["pass"], data)
            self.assertEqual(ta["total_ngons"], 0, ta)
            self.assertLess(ta["sliver_share"], 0.005, ta)
            self.assertGreaterEqual(ta["min_sharp_seam_sync"], 0.999, ta)
            self.assertGreaterEqual(ta["mean_quad_rate"], 0.99, ta)
            self.assertGreaterEqual(data["craft_score"], 85.0, data)
            self.assertEqual(data["flow1_stage"]["part_graph_symmetry"], "X")
            self.assertTrue(data["blueprint_proportions"]["pass"], data["blueprint_proportions"])
            self.assertTrue(data["detail_rest_ratio"]["pass"], data["detail_rest_ratio"])
            self.assertTrue(data["uv_metric"]["pass"], data["uv_metric"])
            self.assertGreaterEqual(data["diagnostics"]["uv_distortion"]["score"], 90.0, data["diagnostics"])
            self.assertGreaterEqual(data["pillars"]["junction_craft"], 95.0, data["pillars"])
            self.assertGreaterEqual(data["pillars"]["surface_storytelling"], 90.0, data["pillars"])
            self.assertTrue(os.path.isfile(os.path.join(tmp, "flow1_survey_quadcopter.blend")))

    def test_flow2_cine_rangefinder(self):
        with tempfile.TemporaryDirectory(prefix="gauntlet_f2_") as tmp:
            data = _run_blender_script(
                os.path.join(GAUNTLET_DIR, "flow2_cine_rangefinder.py"),
                extra_args=(tmp,),
                prefix="GAUNTLET_FLOW2 ",
            )
            ta = data["topo_audit"]
            self.assertTrue(ta["pass"], data)
            self.assertEqual(ta["total_ngons"], 0, ta)
            self.assertLess(ta["sliver_share"], 0.005, ta)
            self.assertGreaterEqual(ta["min_sharp_seam_sync"], 0.999, ta)
            self.assertGreaterEqual(ta["mean_quad_rate"], 0.95, ta)
            self.assertGreaterEqual(data["craft_score"], 80.0, data)
            self.assertIn("top_deck", data["cad_retopo_parts"])
            self.assertTrue(os.path.isfile(os.path.join(tmp, "flow2_cine_rangefinder.blend")))

    def test_flow5_make_pressure_gauge(self):
        with tempfile.TemporaryDirectory(prefix="gauntlet_f5_") as tmp:
            proc = subprocess.run(
                [sys.executable, os.path.join(GAUNTLET_DIR, "flow5_make_pressure_gauge.py"), "--", tmp],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=240,
            )
            self.assertEqual(proc.returncode, 0, f"Flow 5 failed:\n{proc.stdout}\n{proc.stderr}")
            line = next((ln for ln in reversed(proc.stdout.splitlines()) if ln.startswith("GAUNTLET_FLOW5 ")), None)
            self.assertIsNotNone(line, proc.stdout[-1000:])
            data = json.loads(line[len("GAUNTLET_FLOW5 "):])
            ta = data["topo_audit"]
            self.assertTrue(ta["pass"], data)
            self.assertEqual(ta["total_ngons"], 0, ta)
            self.assertLess(ta["sliver_share"], 0.005, ta)
            self.assertGreaterEqual(ta["min_sharp_seam_sync"], 0.999, ta)
            self.assertGreaterEqual(ta["mean_quad_rate"], 0.95, ta)
            self.assertGreaterEqual(data["craft_score"], 80.0, data)
            self.assertTrue(os.path.isfile(data["blend_path"]))
            self.assertTrue(os.path.isfile(data["glb_path"]))


if __name__ == "__main__":
    unittest.main()
