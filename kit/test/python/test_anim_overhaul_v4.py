"""Unit & contract tests for the Parallax R6 animation pipeline overhaul (Ideas 2, 5, 7, 8, 10a)."""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import r6_loco_synth as RLS  # noqa: E402
import r6_traj_opt as RTO  # noqa: E402
import structural_contracts as SC  # noqa: E402
import vlm_critic as VC  # noqa: E402


class TestAnimOverhaulV4(unittest.TestCase):
    def test_structural_contracts_blocks_weaponless_katana_and_hit_mismatch(self):
        hyb = os.path.join(ROOT, "build", "animations", "KatanaHybridCombo3.clip.json")
        if not os.path.isfile(hyb):
            self.skipTest("KatanaHybridCombo3.clip.json not present")
        res = SC.evaluate_contracts(
            hyb,
            brief="3-hit katana combo slash",
            dossier="sword_slash_set",
            category="combat",
            root=ROOT,
        )
        self.assertFalse(res["pass"])
        joined = " ".join(res["failures"])
        self.assertIn("MISSING_SWORD_TRACK", joined)
        self.assertIn("HIT_COUNT_MISMATCH", joined)

    def test_structural_contracts_passes_golden_sword_slash(self):
        sw1 = os.path.join(ROOT, "build", "animations", "SwordSlash1.clip.json")
        if not os.path.isfile(sw1):
            self.skipTest("SwordSlash1.clip.json not present")
        res = SC.evaluate_contracts(
            sw1,
            brief="two-handed katana diagonal kesa slash",
            dossier="sword_slash_set",
            category="combat",
            root=ROOT,
        )
        self.assertTrue(res["pass"], f"Expected SwordSlash1 to pass structural contracts, got: {res['failures']}")
        self.assertEqual(res["checks"]["in_hand"]["status"], "pass")
        self.assertLessEqual(res["checks"]["blade_body_max"], 0.25)
        self.assertEqual(res["checks"]["dossier_measure"]["status"], "pass")

    def test_vlm_critic_offline_passes_sheet_with_contracts(self):
        sw1 = os.path.join(ROOT, "build", "animations", "SwordSlash1.clip.json")
        sheet = os.path.join(ROOT, "build", "animations", "SwordSlash1.sheet", "pose_sheet.png")
        if not (os.path.isfile(sw1) and os.path.isfile(sheet)):
            self.skipTest("SwordSlash1 clip or pose_sheet not present")
        res = VC.evaluate_visual_sheet(
            sheet,
            brief="two-handed katana diagonal kesa slash",
            clip_path=sw1,
            dossier="sword_slash_set",
            category="combat",
            mode="offline",
            root=ROOT,
        )
        self.assertTrue(res["pass"], f"vlm_critic offline failed: {res}")
        self.assertTrue(res["image"]["exists"])
        self.assertTrue(res["contracts"]["pass"])

    def test_anime_timing_warp_is_monotonic_and_preserves_sword_track(self):
        sw1 = os.path.join(ROOT, "build", "animations", "SwordSlash1.clip.json")
        if not os.path.isfile(sw1):
            self.skipTest("SwordSlash1.clip.json not present")
        rig = C.load_rig("R6", root=ROOT)
        clip_data = C.load_clip(sw1)
        warped = RTO.apply_anime_timing_warp(clip_data, hit_frac=0.42, hold_frames=3, rig=rig)
        self.assertEqual(len(warped["times"]), len(clip_data["times"]))
        self.assertIn("sword", warped)
        self.assertEqual(len(warped["sword"]["tip"]), len(warped["times"]))
        # Times remain strictly increasing
        times = warped["times"]
        self.assertTrue(all(times[i + 1] > times[i] for i in range(len(times) - 1)))

    def test_trim_and_settle_acrobatic_roll_paces_and_grounds_exit(self):
        dr = os.path.join(ROOT, "build", "animations", "DodgeRollFull.clip.json")
        if not os.path.isfile(dr):
            self.skipTest("DodgeRollFull.clip.json not present")
        rig = C.load_rig("R6", root=ROOT)
        clip_data = C.load_clip(dr)
        trimmed = RTO.trim_and_settle_acrobatic_roll(clip_data, rig, target_dur_s=0.90, settle_frames=10)
        self.assertLessEqual(float(trimmed["duration"]), 1.00)
        self.assertGreaterEqual(float(trimmed["duration"]), 0.65)
        W = C.world_frames(trimmed, rig)
        # Upright exit and grounded soles at final frame
        self.assertGreaterEqual(float(W[-1]["Torso"][1, 1]), 0.95)
        sole_y = min(
            float((W[-1]["Right Leg"] @ [0.0, -1.0, 0.0, 1.0])[1]),
            float((W[-1]["Left Leg"] @ [0.0, -1.0, 0.0, 1.0])[1]),
        )
        self.assertAlmostEqual(sole_y, -3.0, delta=0.08)

    def test_r6_loco_synth_fast_sprint_angle_driven_fake_knee_no_obb_gap(self):
        rig = C.load_rig("R6", root=ROOT)
        clip_data = RLS.synthesize_locomotion("fast_sprint", name="TestFastSprint", root=ROOT)
        W = C.world_frames(clip_data, rig)
        diag = AV._compute_diagnostics(clip_data, rig, W)
        self.assertLess(float(diag["leg_obb_gap"]), 0.15)
        # Back-leg fake knee uses real down-back slide (non-zero slide below 0.95 studs)
        r_slides = [abs(float(fr[5])) for fr in clip_data["joints"]["Right Leg"]["frames"]]
        self.assertGreater(max(r_slides), 0.12)
        self.assertLessEqual(max(r_slides), 0.96)


if __name__ == "__main__":
    unittest.main()
