"""Tests for kit/anim/ik_solver.py (R6_IK.blend parity, R15 2-bone IK, FABRIK, 2H grip)."""
import math
import os
import sys

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))

import clip as C  # noqa: E402
import ik_solver as IK  # noqa: E402
import rig_schema as RS  # noqa: E402


def _sample_slash_pose_spec():
    return {
        "name": "TestKesaParity",
        "fps": 60,
        "loop": False,
        "arm_stretch": 1.6,
        "sword": {"blade": 4.2, "grip_pitch": 0, "spacing": 0.75},
        "keys": [
            {
                "f": 0,
                "ease": "bezier",
                "body": {"pos": [0.0, -0.32, 0.0], "lean": 12, "turn": -35, "tilt": 4},
                "head": {"look": [0.0, 0.0, 1.0], "tilt": 0},
                "right_arm": {"hand": [0.25, 3.3, 1.7], "blade": [0.6, 0.7, -0.2]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.3], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
            {
                "f": 12,
                "ease": "bezier",
                "body": {"pos": [0.0, -0.45, 0.15], "lean": 22, "turn": 40, "tilt": -6},
                "head": {"look": [0.0, 0.0, 1.0], "tilt": 0},
                "right_arm": {"hand": [-0.1, 2.3, 1.7], "blade": [-0.75, -0.45, 0.35]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.3], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.45], "lift": 0.15, "turn": -10},
            },
        ],
    }


def test_r6_softik_cpu_produces_valid_planted_clip():
    spec = _sample_slash_pose_spec()
    clip = IK.solve_r6_softik_cpu(spec, root=ROOT)
    r6 = C.load_rig("r6", ROOT)
    m = C.metrics(clip, r6)
    assert m["feet"]["slide_max_studs_frame"] <= 0.1, m["feet"]
    assert clip["sword"]["tip"] and clip["sword"]["grip_path"]
    # Two-handed grip holds constant spacing
    frames = C.world_frames(clip, r6)
    for fr in frames:
        hr = (fr["Right Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
        hl = (fr["Left Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
        assert abs(float(np.linalg.norm(hr - hl)) - 0.75) < 0.25


def test_r6_cpu_matches_real_blender_r6_ik_rig():
    bl = IK.find_blender()
    if bl is None or not os.path.isfile(os.path.join(ROOT, "assets", "rigs", "R6_IK.blend")):
        pytest.skip("Blender or R6_IK.blend not available")
    spec = _sample_slash_pose_spec()
    clip_bl = IK.solve_r6_blend(spec, root=ROOT, blender_bin=bl)
    clip_cpu = IK.solve_r6_softik_cpu(spec, root=ROOT)
    r6 = C.load_rig("r6", ROOT)

    f_bl = C.world_frames(clip_bl, r6)
    f_cpu = C.world_frames(clip_cpu, r6)
    assert len(f_bl) == len(f_cpu)

    # Check key poses (frame 0 and final frame) match within tight calibration tolerances
    for fi in (0, len(f_bl) - 1):
        for part in ("Torso", "Right Leg", "Left Leg", "Right Arm", "Left Arm"):
            pos_err = float(np.linalg.norm(f_bl[fi][part][:3, 3] - f_cpu[fi][part][:3, 3]))
            assert pos_err < 0.05, f"frame {fi} {part} pos_err={pos_err:.4f}"
        # Planted foot soles at frame 0 must match within 0.01 studs
        if fi == 0:
            for leg in ("Right Leg", "Left Leg"):
                s_bl = (f_bl[fi][leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
                s_cpu = (f_cpu[fi][leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
                assert float(np.linalg.norm(s_bl - s_cpu)) < 0.01


def test_r15_two_bone_ik_pole_and_floor_lock():
    s = RS.load_schema("R15", root=ROOT)
    leg = s.chains["right_leg"]
    hip = leg.rest_pivots[0]
    target = hip + np.array([0.1, -1.25, -0.35])
    res = IK.solve_two_bone_ik(
        hip,
        target,
        leg.bone_lengths[0],
        leg.bone_lengths[1],
        pole_vec=np.array([0.0, 0.0, -1.0]),
        foot_floor_y=hip[1] - 1.2,
    )
    # Foot floor lock clamped y
    assert res["end_pos"][1] >= hip[1] - 1.2 - 1e-6
    # Knee pole points forward (-Z in character space)
    assert res["mid_pos"][2] < hip[2]


def test_custom_fabrik_convergence_and_cone_limits():
    joints = np.array([[0.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 2.0, 0.0], [0.0, 3.0, 0.0]], dtype=float)
    target = np.array([1.2, 1.8, -0.8], dtype=float)
    res = IK.solve_fabrik(joints, target, max_iters=30, tol=1e-4, pole_vec=[0.0, 0.0, -1.0])
    assert res["residual"] < 1e-3
    # Segment lengths preserved
    pts = res["positions"]
    for i in range(len(pts) - 1):
        assert abs(float(np.linalg.norm(pts[i + 1] - pts[i])) - 1.0) < 1e-5

    # Tight cone limit restricts bend
    res_cone = IK.solve_fabrik(joints, [2.5, 0.2, 0.0], cone_limits_deg=[25.0, 25.0, 25.0])
    d0 = res_cone["positions"][1] - res_cone["positions"][0]
    d1 = res_cone["positions"][2] - res_cone["positions"][1]
    ang = math.degrees(math.acos(np.clip(float(np.dot(d0, d1)), -1.0, 1.0)))
    assert ang <= 25.5


def test_unified_two_hand_grip_r6_and_r15():
    torso = np.eye(4, dtype=float)
    r6_res = IK.solve_two_hand_grip(
        "R6",
        torso,
        primary_target=[0.5, -0.1, -1.2],
        blade_dir=[-0.7, 0.4, -0.6],
        spacing=0.75,
        arm_slide_max=0.6,
    )
    assert r6_res["blade_err_deg"] < 1.0
    assert abs(float(np.linalg.norm(r6_res["primary_hand"] - r6_res["secondary_hand"])) - 0.75) < 0.25

    r15_res = IK.solve_two_hand_grip(
        "R15",
        torso,
        primary_target=[0.1, 0.1, -0.85],
        blade_dir=[0.0, 0.8, -0.6],
        spacing=0.5,
    )
    assert "right_arm" in r15_res and "left_arm" in r15_res
    assert r15_res["hilt_gap"] < 0.15
