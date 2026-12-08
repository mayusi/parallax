"""End-to-end Blender 5.2 tests for Gauntlet Models #7a (Hero Oak Foliage) & #7b (Armored Bust + Cape + Flow 8)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

try:
    import cad_check  # noqa: E402

    _DETECTED_BLENDER = cad_check.blender()
except Exception:
    _DETECTED_BLENDER = None

BLENDER = _DETECTED_BLENDER or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


_GAUNTLET_7_DRIVER = r"""
import json
import os
import sys

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "examples", "gauntlet"))

import flow7a_hero_oak_foliage as F7A
import flow7b_armored_bust_cape_rig as F7B

res_7a = F7A.build_hero_oak_foliage(
    os.path.join(OUT_DIR, "flow7a"),
    render_panels=False,
    atlas_res=256,
    seed=42,
)
res_7b = F7B.build_armored_bust_cape_rig(
    os.path.join(OUT_DIR, "flow7b"),
    render_panels=False,
    export_engines=True,
    run_parity=True,
    parity_res=160,
    parity_views=2,
    parity_samples=12,
)

# Verify UE5 DirectX -Y normal map exists and Godot/Unity/Roblox outputs are non-empty
eng_dir = os.path.join(OUT_DIR, "flow7b", "engine_exports")
ue5_files = os.listdir(os.path.join(eng_dir, "unreal5")) if os.path.isdir(os.path.join(eng_dir, "unreal5")) else []
godot_files = os.listdir(os.path.join(eng_dir, "godot4")) if os.path.isdir(os.path.join(eng_dir, "godot4")) else []
unity_files = os.listdir(os.path.join(eng_dir, "unity")) if os.path.isdir(os.path.join(eng_dir, "unity")) else []
roblox_files = os.listdir(os.path.join(eng_dir, "roblox")) if os.path.isdir(os.path.join(eng_dir, "roblox")) else []

payload = {
    "flow7a": res_7a["metrics"],
    "flow7b": res_7b["metrics"],
    "flow7b_elbow": res_7b["elbow_poses"],
    "flow7b_cape_drape": res_7b["cape_drape"],
    "engine_files": {
        "roblox": sorted(roblox_files),
        "godot4": sorted(godot_files),
        "unreal5": sorted(ue5_files),
        "unity": sorted(unity_files),
    },
}
print("GAUNTLET7_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestGauntletFlow7(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="parallax_gauntlet7_test_")
        driver = os.path.join(cls._tmpdir.name, "_gauntlet7_driver.py")
        with open(driver, "w", encoding="utf-8") as fh:
            fh.write(_GAUNTLET_7_DRIVER)
        proc = subprocess.run(
            [
                BLENDER,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "-P",
                driver,
                "--",
                ROOT,
                cls._tmpdir.name,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("GAUNTLET7_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender gauntlet 7 test failed (code {proc.returncode}):\n"
                f"{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("GAUNTLET7_RESULT ") :])

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_flow7a_hero_oak_foliage_passes_all_gates(self):
        m = self.data["flow7a"]
        self.assertTrue(m["all_pass"], m)
        self.assertTrue(m["topo_pass"])
        self.assertEqual(m["trunk_quad_rate"], 1.0)
        self.assertEqual(m["trunk_sharp_seam_sync"], 1.0)
        self.assertEqual(m["trunk_ngons"], 0)
        self.assertEqual(m["trunk_slivers"], 0)
        self.assertEqual(m["canopy_ngons"], 0)
        self.assertGreater(m["overdraw_reduction_pct"], 80.0)
        self.assertGreaterEqual(m["mean_radial_alignment"], 0.99)
        self.assertGreaterEqual(m["craft_score"], 82.0)
        self.assertGreaterEqual(m["lod_count"], 4)

    def test_flow7b_armored_bust_cape_poses_and_4engine_export(self):
        m = self.data["flow7b"]
        self.assertTrue(m["all_pass"], m)
        self.assertTrue(m["topo_pass"])
        self.assertEqual(m["parts_passed"], m["parts_total"])
        self.assertGreaterEqual(m["craft_score"], 82.0)
        self.assertEqual(m["arm_zone_quad_ratio"], 1.0)
        self.assertEqual(m["arm_zone_poles_ge5"], 0)
        self.assertLessEqual(m["arm_max_influences"], 4)
        self.assertLessEqual(m["cape_max_influences"], 4)

        # Verify 0 / 60 / 120 deg elbow bends
        elbow = self.data["flow7b_elbow"]
        for key in ("0deg", "60deg", "120deg"):
            self.assertTrue(elbow[key]["pass"], elbow[key]["issues"])
            self.assertEqual(elbow[key]["inverted_faces"], 0)
            self.assertGreaterEqual(elbow[key]["volume_ratio"], 0.75)

        # Verify 0 / 35 / 70 deg cape drape
        drape = self.data["flow7b_cape_drape"]
        self.assertTrue(drape["pass"], drape["issues"])
        self.assertEqual(drape["total_inverted_faces"], 0)
        self.assertEqual(drape["total_severe_penetrations"], 0)

        # Verify Lit PBR parity SSIM >= 0.96
        self.assertIsNotNone(m["lit_ssim"])
        self.assertGreaterEqual(m["lit_ssim"], 0.96)
        self.assertGreaterEqual(m["lit_min_ssim"], 0.96)

        # Verify Flow 8 simultaneous 4-engine export (Roblox, Godot 4, Unreal 5, Unity)
        self.assertEqual(m["engines_exported"], ["godot4", "roblox", "unity", "unreal5"])
        ef = self.data["engine_files"]
        self.assertTrue(any(f.endswith(".glb") for f in ef["godot4"]), ef["godot4"])
        self.assertTrue(any(f.endswith(".tscn") for f in ef["godot4"]), ef["godot4"])
        self.assertTrue(any(f.endswith(".fbx") for f in ef["unreal5"]), ef["unreal5"])
        self.assertTrue(any("manifest" in f for f in ef["unreal5"]), ef["unreal5"])
        self.assertTrue(any(f.endswith(".fbx") for f in ef["unity"]), ef["unity"])
        self.assertTrue(any(f.endswith(".prefab") for f in ef["unity"]), ef["unity"])
        self.assertTrue(any(f.endswith(".fbx") for f in ef["roblox"]), ef["roblox"])
        self.assertTrue(any("manifest" in f for f in ef["roblox"]), ef["roblox"])


if __name__ == "__main__":
    unittest.main()
