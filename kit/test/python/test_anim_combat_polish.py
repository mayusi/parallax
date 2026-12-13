"""Tests for kit/anim/combat_polish.py (spacing, hitstop, smear arcs, foot pins)."""
import os
import sys

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))

import clip as C  # noqa: E402
import combat_polish as CP  # noqa: E402
import ik_solver as IK  # noqa: E402


def _linear_cut_clip():
    spec = {
        "name": "LinearKesa",
        "fps": 60,
        "arm_stretch": 1.6,
        "sword": {"blade": 4.2, "grip_pitch": 0, "spacing": 0.75},
        "events": [{"name": "Hit", "f": 26}],
        "keys": [
            {
                "f": 0,
                "ease": "linear",
                "body": {"pos": [0.0, -0.32, 0.0], "lean": 8, "turn": -20, "tilt": 2},
                "right_arm": {"hand": [0.25, 3.2, 1.65], "blade": [0.4, 0.7, 0.5]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.35], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
            {
                "f": 12,
                "ease": "linear",
                "body": {"pos": [0.0, -0.38, 0.0], "lean": 10, "turn": -40, "tilt": 5},
                "right_arm": {"hand": [0.35, 3.5, 1.65], "blade": [0.65, 0.65, 0.25]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.35], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
            {
                "f": 26,
                "ease": "linear",
                "body": {"pos": [0.0, -0.45, 0.15], "lean": 22, "turn": 45, "tilt": -5},
                "right_arm": {"hand": [-0.05, 2.3, 1.7], "blade": [-0.75, -0.45, 0.35]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.35], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
            {
                "f": 40,
                "ease": "linear",
                "body": {"pos": [0.0, -0.38, 0.1], "lean": 16, "turn": 35, "tilt": -3},
                "right_arm": {"hand": [-0.15, 2.2, 1.6], "blade": [-0.8, -0.3, 0.35]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.35], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
        ],
    }
    return IK.solve_r6_softik_cpu(spec, root=ROOT)


def test_combat_polish_adds_hitstop_smears_and_markers():
    raw = _linear_cut_clip()
    polished = CP.retime_combat(raw, {"weight": "heavy"})

    ev_names = {e["name"] for e in polished["events"]}
    assert {"Swing", "ActiveStart", "Hit", "HitstopStart", "HitstopEnd", "ActiveEnd", "Smear"} <= ev_names

    hs = polished["combat_polish"]["hitstop_window"]
    assert hs[1] > hs[0]
    assert polished["smear_arcs"], "expected smear_arcs metadata"
    arc = polished["smear_arcs"][0]
    assert len(arc["outer_arc"]) == len(arc["inner_arc"])
    assert len(arc["opacity_curve"]) == len(arc["outer_arc"])

    # Peak blade speed must increase after explosive snap retiming
    raw_tip = np.asarray(raw["sword"]["tip"], dtype=float)
    pol_tip = np.asarray(polished["sword"]["tip"], dtype=float)
    raw_peak = float(np.linalg.norm(np.diff(raw_tip, axis=0), axis=1).max())
    pol_peak = float(np.linalg.norm(np.diff(pol_tip, axis=0), axis=1).max())
    assert pol_peak > raw_peak


def test_combat_polish_preserves_planted_feet_and_two_hand_grip():
    raw = _linear_cut_clip()
    polished = CP.retime_combat(raw, {"weight": "medium"})
    r6 = C.load_rig("r6", ROOT)
    m = C.metrics(polished, r6)
    assert m["feet"]["slide_max_studs_frame"] <= 0.12, m["feet"]
    # Ground penetration check
    assert not any("ground penetration" in p for p in m["problems"]), m["problems"]
    # Two-hand grip remains locked
    frames = C.world_frames(polished, r6)
    for fr in frames:
        hr = (fr["Right Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
        hl = (fr["Left Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
        assert abs(float(np.linalg.norm(hr - hl)) - 0.75) < 0.25
