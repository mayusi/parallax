"""End-to-end unit + Blender 5.2 verification tests for `kit/examples/hero_exosuit_gauntlet.py` (Hero #3).

Verifies the complete Parallax v4.1 showcase pipeline on the Articulated Tactical Exosuit Gauntlet:
  - 100% `topo_audit` PASS across all hard-surface, kitbash, deformable, and organic parts
  - 18-bone Armature skin weight audit (`<= 4` influences, `0` leaks, `0` unnormalized, `0` zero-weight)
  - 3-loop wrist deformation zone audit (`100%` quads, `0` valence >= 5 poles)
  - Multi-pose rig deformation proof across `0 deg Open`, `60 deg Tactical Grip`, and `120 deg Clenched Fist`
    (`0` inverted faces, `0` self-collapse, `>= 0.85` volume retention)
  - Organic sculpted palm pad retopology (`retopo_organic` v2) & zero-gap datum seating (`seat_part_on_datum`)
  - Skew-free multi-channel baking (`bake_cage` v2) + Smart PBR synthesis (`pbr_smart_materials`)
  - Multi-LOD chain (`LOD0..LOD3`) + convex collision hulls + Lit PBR perceptual parity (`SSIM >= 0.95`)
  - Simultaneous multi-engine export to Godot 4, Unreal Engine 5, and Unity (`kit/engines.emit_asset("all", ...)`)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
EXAMPLES_DIR = os.path.join(ROOT, "kit", "examples")
TOOLS_DIR = os.path.join(ROOT, "kit", "tools")
for _p in (EXAMPLES_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cad_check  # noqa: E402
import hero_exosuit_gauntlet as HERO3  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _run_blender_snippet(code: str, timeout: int = 240) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
        fh.write(code)
        script_path = fh.name
    try:
        proc = subprocess.run(
            [BLENDER, "-b", "--python-exit-code", "1", "-P", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"Blender exited with code {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        marker = "JSON_RESULT:"
        for line in reversed(proc.stdout.splitlines()):
            if line.startswith(marker):
                return json.loads(line[len(marker):])
        raise AssertionError(f"No JSON_RESULT line found in stdout:\n{proc.stdout}")
    finally:
        if os.path.isfile(script_path):
            os.remove(script_path)


class TestHeroExosuitGauntletPure(unittest.TestCase):
    def test_anatomical_finger_and_ring_geometry_invariants(self):
        self.assertEqual(len(HERO3.FINGER_SPECS), 4)
        self.assertEqual([f["name"] for f in HERO3.FINGER_SPECS], ["Index", "Middle", "Ring", "Pinky"])
        # Middle finger should be the longest digit; pinky the shortest
        lens = [sum(f["lengths"]) for f in HERO3.FINGER_SPECS]
        self.assertEqual(lens.index(max(lens)), 1)
        self.assertEqual(lens.index(min(lens)), 3)

        ring = HERO3._ring_26_coords(0.05, 0.04, 0.02, 0.018, squareness=0.5)
        self.assertEqual(len(ring), 26)
        # Ulnar mid (12) at -rx, radial mid (25) at +rx
        self.assertAlmostEqual(ring[12][0], -0.04, places=5)
        self.assertAlmostEqual(ring[25][0], 0.04, places=5)


class TestHeroExosuitGauntletBlender(unittest.TestCase):
    def test_full_hero3_build_audit_deformation_and_multi_engine_export(self):
        if not os.path.isfile(BLENDER):
            self.skipTest(f"Blender binary not found at {BLENDER}")

        with tempfile.TemporaryDirectory() as tmp:
            snippet = f"""
import json, os, sys
sys.path.insert(0, {EXAMPLES_DIR!r})
import hero_exosuit_gauntlet as HERO3

summary = HERO3.build_hero_exosuit_gauntlet(
    {tmp!r},
    render_sheet=False,
    bake_res=256,
    bake_samples=4,
    parity_res=192,
    parity_samples=12,
    parity_views=4,
    export_engines=True,
)
print("JSON_RESULT:" + json.dumps(summary))
"""
            res = _run_blender_snippet(snippet, timeout=240)
            metrics = res["metrics"]

            # 1. Overall & 100% Topology Audit PASS
            failed_parts = {k: v["issues"] for k, v in res["topo_audit"].items() if not v["pass"]}
            self.assertEqual(failed_parts, {}, f"Topo audit failures: {failed_parts}")
            self.assertEqual(metrics["parts_passed"], metrics["parts_total"])
            self.assertGreaterEqual(metrics["parts_total"], 25)
            for pname, trep in res["topo_audit"].items():
                self.assertEqual(trep["ngon_rate"], 0.0, f"N-gons found on {pname}")

            # 2. Skin Weights & Wrist 3-Loop Joint Zone Audit
            sw = res["skin_weights"]
            self.assertTrue(sw["pass"], f"Skin weight audit failed: {sw['issues']}")
            self.assertLessEqual(sw["max_influences_found"], 4)
            self.assertEqual(len(sw["detached_leak_verts"]), 0)
            self.assertEqual(len(sw["unnormalized_verts"]), 0)
            self.assertEqual(len(sw["zero_weight_verts"]), 0)

            wz = res["wrist_zone_audit"]
            self.assertTrue(wz["pass"], f"Wrist deformation zone failed: {wz['issues']}")
            self.assertEqual(wz["quad_ratio"], 1.0)
            self.assertEqual(wz["pole_ge5_count"], 0)

            # 3. Multi-Pose Rig Deformation Proof (0 / 60 / 120 deg)
            mp = res["multi_pose_deformation"]
            self.assertTrue(mp["pass"], f"Multi-pose deformation failed: {mp}")
            self.assertEqual(mp["total_inverted_faces"], 0)
            self.assertEqual(mp["total_collapsed_faces"], 0)
            self.assertGreaterEqual(mp["min_volume_retention"], 0.85)
            for pose_k in ("open_0deg", "tactical_grip_60deg", "clenched_fist_120deg"):
                self.assertTrue(mp["poses"][pose_k]["pass"])
                self.assertGreaterEqual(mp["poses"][pose_k]["volume_retention"], 0.85)
            self.assertTrue(res["wrist_bend_test"]["pass"])

            # 4. Organic Palm Pad Retopo + Datum Seating
            self.assertTrue(res["palm_retopo"]["seated_ok"])
            self.assertLessEqual(res["palm_retopo"]["gap_after_mm"], 0.10)
            self.assertLess(res["palm_retopo"]["max_dev_mm"], 0.25)

            # 5. Skew-Free Baking + Smart PBR Map Synthesis
            self.assertEqual(set(res["bake_v2"]["channels"]), {"ao", "bent_normal", "curvature", "normal"})
            self.assertTrue(res["smart_pbr_saved"]["ok"])
            self.assertLess(metrics["smart_pbr_sec"], 0.50)

            # 6. LODs, Collisions, and Lit PBR Perceptual Parity
            self.assertEqual(metrics["lod_count"], 4)
            self.assertTrue(res["collision"]["ok"])
            self.assertGreaterEqual(res["collision"]["hull_count"], 1)
            self.assertTrue(res["lit_pbr_parity"]["pass"], f"Lit PBR parity failed: {res['lit_pbr_parity']}")
            self.assertGreaterEqual(res["lit_pbr_parity"]["mean_ssim"], 0.95)

            # 7. Simultaneous Multi-Engine Export (Godot 4, Unreal 5, Unity)
            self.assertTrue(res["engine_exports"]["ok"])
            for eng in ("godot4", "unreal5", "unity"):
                self.assertGreater(res["engine_exports"]["sizes_bytes"].get(eng, 0), 1024)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "engine_exports", "godot4", "ExosuitGauntlet.glb")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "engine_exports", "godot4", "ExosuitGauntlet.tscn")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "engine_exports", "unreal5", "ExosuitGauntlet.fbx")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "engine_exports", "unreal5", "ExosuitGauntlet_ue5_manifest.json")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "engine_exports", "unity", "ExosuitGauntlet.fbx")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "engine_exports", "unity", "ExosuitGauntlet.prefab")))

            self.assertEqual(res["status"], "pass")
            self.assertTrue(metrics["all_pass"])


if __name__ == "__main__":
    unittest.main()
