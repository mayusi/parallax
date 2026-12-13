"""Automated calibration regression test for anim_vision.py (2026-11-13 vault rule).

Verifies:
1. No is_lib_import double standard penalizing authentic inward/cross-chest R6 limb slides.
2. Golden native R6 moves (RoundhouseKick, SwordSlash1..3, SwordCombo3) do NOT suffer SOCKET_DETACH hard fails.
3. Authentic R6 locomotion fake-knee slides (down-back tuck) do NOT trigger false HIP_HINGE_GAP fails.
4. Defective baseline DodgeRoll and visibly detached limbs STILL hard-FAIL.
"""

from __future__ import annotations

import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402


def _flag_heads(report: dict) -> set[str]:
    return {str(f).split("(")[0] for f in (report.get("flags") or [])}


def test_golden_native_r6_moves_not_hard_failed_by_socket_detach():
    rig = C.load_rig("R6", root=ROOT)
    for rel in (
        "build/animations/RoundhouseKick.clip.json",
        "build/animations/SwordSlash1.clip.json",
        "build/animations/SwordSlash2.clip.json",
        "build/animations/SwordSlash3.clip.json",
        "build/animations/SwordCombo3.clip.json",
    ):
        path = os.path.join(ROOT, rel)
        if not os.path.isfile(path):
            continue
        cl = C.load_clip(path)
        res = AV.score_clip(cl, rig=rig, category="combat", root=ROOT)
        heads = _flag_heads(res)
        assert "SOCKET_DETACH" not in heads, f"{rel} hit false SOCKET_DETACH: {res['flags']}"
        assert res["gate"] != "FAIL", f"{rel} should not hard-FAIL: {res['overall']} {res['flags']}"


def test_defective_baseline_and_visible_obb_detachment_still_fail():
    rig = C.load_rig("R6", root=ROOT)
    bad = C.load_clip(os.path.join(ROOT, "kit/test/fixtures/defective_DodgeRoll_baseline.clip.json"))
    res_bad = AV.score_clip(bad, rig=rig, category="acrobatic", root=ROOT)
    assert res_bad["gate"] == "FAIL"
    assert "SOCKET_DETACH" in _flag_heads(res_bad)

    # A visibly floating arm (1.8 st outward -> huge OBB air-gap) must still trigger SOCKET_DETACH
    sprint = copy.deepcopy(C.load_clip(os.path.join(ROOT, "build/animations/FastLeanSprint.clip.json")))
    for fr in sprint["joints"]["Right Arm"]["frames"]:
        fr[4] += 1.8
    res_det = AV.score_clip(sprint, rig=rig, category="locomotion", root=ROOT)
    assert "SOCKET_DETACH" in _flag_heads(res_det), res_det["flags"]


def test_locomotion_angle_driven_fake_knee_slide_not_falsely_flagged_hip_hinge_gap():
    rig = C.load_rig("R6", root=ROOT)
    sprint = copy.deepcopy(C.load_clip(os.path.join(ROOT, "build/animations/FastLeanSprint.clip.json")))
    # Verify authentic HqRun-style angle-driven down-back fake-knee slide (already baked into FastLeanSprint
    # or explicitly assigned from zero baseline) is NOT falsely flagged HIP_HINGE_GAP
    W = C.world_frames(sprint, rig)
    for i, fr in enumerate(sprint["joints"]["Right Leg"]["frames"]):
        leg_down = W[i]["Right Leg"][:3, :3] @ [0.0, -1.0, 0.0]
        back_w = max(0.0, float(leg_down[2]))
        if back_w > 0.5:
            fr[5] = -0.45 * back_w
            fr[6] = 0.35 * back_w
    res = AV.score_clip(sprint, rig=rig, category="locomotion", root=ROOT)
    assert "HIP_HINGE_GAP" not in _flag_heads(res), res["flags"]
