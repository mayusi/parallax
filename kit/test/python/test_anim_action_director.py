"""Unit tests for kit/anim/action_director.py (closed-loop self-refining action director)."""

from __future__ import annotations

import os
import sys

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT_DIR, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import action_director as AD  # noqa: E402
import silhouette_gate as SG  # noqa: E402


def test_parse_intent_routes_prompts_cleanly():
    p1 = AD.parse_intent("heavy overhead greatsword cleave")
    assert p1["archetype"] == "overhead_cleave"
    assert p1["style"] == "heavy"
    assert p1["two_hand"] is True

    p2 = AD.parse_intent("fast aggressive spinning roundhouse kick")
    assert p2["archetype"] == "roundhouse_kick"
    assert p2["style"] == "aggressive"
    assert p2["weapon"] is None


@pytest.mark.parametrize(
    "prompt",
    [
        "aggressive katana diagonal kesa",
        "heavy overhead greatsword cleave",
        "wide horizontal sweep slash",
        "fast rising slash",
        "explosive katana thrust lunge",
        "parry counter riposte",
        "heavy uppercut punch",
        "aggressive boxing jab hook combo",
        "spinning roundhouse kick",
    ],
)
def test_all_combat_archetypes_pass_first_pass_on_r6(prompt):
    res = AD.direct_move(prompt, rig="R6", r6_backend="cpu", root=ROOT_DIR)
    assert res["status"] == "pass", f"{prompt} failed: {res['report']['problems']}"
    assert res["report"]["pass"] is True
    assert res["clip"]["rig"] == "R6"


def test_native_r6_cleave_has_dynamic_step_and_kick_lifts_high():
    cleave = AD.direct_move("heavy overhead greatsword cleave", rig="R6", r6_backend="cpu", root=ROOT_DIR)["clip"]
    frames = cleavage_frames = AD.C.world_frames(cleave, AD.C.load_rig("r6", ROOT_DIR))
    l_pos = [f["Left Leg"][:3, 3] for f in frames]
    step_span_z = max(p[2] for p in l_pos) - min(p[2] for p in l_pos)
    assert step_span_z > 0.30, f"cleave feet still static (z span={step_span_z:.3f})"

    kick = AD.direct_move("spinning roundhouse kick", rig="R6", r6_backend="cpu", root=ROOT_DIR)["clip"]
    k_frames = AD.C.world_frames(kick, AD.C.load_rig("r6", ROOT_DIR))
    sole_loc = AD.np.array([0.0, -1.0, 0.0, 1.0])
    r_sole_y = [float((f["Right Leg"] @ sole_loc)[1]) for f in k_frames]
    assert max(r_sole_y) > -0.8, f"kick leg never kicked high (max sole y={max(r_sole_y):.3f})"


def test_r15_action_director_cleave_and_kick_pass():
    for prompt in (
        "heavy overhead greatsword cleave",
        "aggressive katana diagonal kesa",
        "spinning roundhouse kick",
        "aggressive boxing jab hook combo",
    ):
        res = AD.direct_move(prompt, rig="R15", root=ROOT_DIR)
        assert res["status"] == "pass", f"R15 {prompt} failed: {res['report']['problems']}"
        assert res["clip"]["rig"] == "R15"
        assert len(res["clip"]["joints"]) == 15
        assert res["report"]["vision"] is not None
        if "kick" in prompt:
            assert "root" in res["clip"], "R15 spinning kick should preserve root_turn track"


def test_r6_two_hand_sword_preserves_two_hand_flag():
    res = AD.direct_move("heavy overhead greatsword cleave", rig="R6", r6_backend="cpu", root=ROOT_DIR)
    assert res["clip"].get("two_hand") is True


def test_closed_loop_refiner_repairs_sabotaged_arm_only_stilt_spec():
    intent = AD.parse_intent("aggressive katana diagonal kesa")
    sabotaged = AD.build_pose_spec(intent)
    # Sabotage: remove torso twist & remove crouch depth ("arm-only stilts")
    for k in sabotaged["keys"]:
        k["body"]["turn"] = 0.0
        k["body"]["pos"][1] = 0.0

    res = AD.direct_move(intent, pose_spec_override=sabotaged, rig="R6", r6_backend="cpu", max_iters=5, root=ROOT_DIR)
    assert res["status"] == "pass", f"Refiner failed to recover sabotaged spec: {res['report']['problems']}"
    assert res["iterations"] >= 2
    assert len(res["fixes_applied"]) >= 1


def test_different_archetypes_yield_diverse_silhouettes():
    c1 = AD.direct_move("heavy overhead greatsword cleave", rig="R6", r6_backend="cpu", root=ROOT_DIR)["clip"]
    c2 = AD.direct_move("wide horizontal sweep slash", rig="R6", r6_backend="cpu", root=ROOT_DIR)["clip"]
    c3 = AD.direct_move("fast rising slash", rig="R6", r6_backend="cpu", root=ROOT_DIR)["clip"]
    div = SG.check_candidate_diversity([c1, c2, c3], rig="R6")
    assert div["status"] == "pass", f"Diversity failed: {div['problems']}"
