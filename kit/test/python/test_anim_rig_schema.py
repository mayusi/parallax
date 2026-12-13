"""Tests for kit/anim/rig_schema.py."""
import os
import sys

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))

import rig_schema as RS  # noqa: E402


def test_coordinate_round_trips():
    pt_stage = np.array([0.8, 2.4, 1.3], dtype=float)
    pt_bl = RS.stage_to_blender(pt_stage)
    assert np.allclose(pt_bl, [0.8, 1.3, 2.4])
    assert np.allclose(RS.blender_to_stage(pt_bl), pt_stage)

    pt_char = RS.stage_to_char(pt_stage, hrp_y=3.0)
    assert np.allclose(pt_char, [0.8, -0.6, -1.3])
    assert np.allclose(RS.char_to_stage(pt_char, hrp_y=3.0), pt_stage)
    assert np.allclose(RS.char_to_blender(pt_char, hrp_y=3.0), pt_bl)
    assert np.allclose(RS.blender_to_char(pt_bl, hrp_y=3.0), pt_char)


def test_load_r6_canonical_schema():
    s = RS.load_schema("R6", root=ROOT)
    assert s.is_r6()
    assert s.ground_y == -3.0
    assert s.hrp_height == 3.0
    assert s.r6_ik_spec is not None
    assert "ik_knee_swing" in s.r6_ik_spec
    assert s.controllers == RS.R6_CONTROLLERS
    assert s.softik_bones == ("SoftIK.L", "SoftIK.R")
    assert abs(s.chains["right_arm"].bone_lengths[0] - RS.R6_ARM_REACH) < 1e-4


def test_load_r15_chains():
    s = RS.load_schema("R15", root=ROOT)
    assert s.is_r15()
    for name in ("right_arm", "left_arm", "right_leg", "left_leg"):
        ch = s.chains[name]
        assert len(ch.joints) == 3
        assert len(ch.bone_lengths) == 2
        assert all(l > 0.2 for l in ch.bone_lengths)


def test_load_custom_creature_schema():
    custom_rig = {
        "rig": "SpiderBoss",
        "root": "HumanoidRootPart",
        "order": ["Thorax", "LegA1", "LegA2", "LegA3"],
        "joints": {
            "Thorax": {"parent": "HumanoidRootPart", "c0": [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1], "c1": [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
            "LegA1": {"parent": "Thorax", "c0": [1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1], "c1": [-0.5, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
            "LegA2": {"parent": "LegA1", "c0": [1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1], "c1": [-0.5, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
            "LegA3": {"parent": "LegA2", "c0": [0.5, -1, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1], "c1": [0, 0.5, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
        },
        "sizes": {
            "HumanoidRootPart": [2, 2, 2],
            "Thorax": [2, 1, 2],
            "LegA1": [1, 0.4, 0.4],
            "LegA2": [1, 0.4, 0.4],
            "LegA3": [0.4, 1, 0.4],
        },
    }
    s = RS.load_schema(custom_rig)
    assert s.rig_type == "custom"
    assert "LegA3" in s.chains
    assert s.chains["LegA3"].joints == ["Thorax", "LegA1", "LegA2", "LegA3"]
    assert len(s.chains["LegA3"].bone_lengths) == 3
