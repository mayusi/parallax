"""Tests for kit/anim/silhouette_gate.py (rejecting arm-only, stilts, floppy blade, cousin clones)."""
import copy
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))

import ik_solver as IK  # noqa: E402
import silhouette_gate as SG  # noqa: E402


def _make_good_cut_clip():
    spec = {
        "name": "GoodDynamicKesa",
        "fps": 60,
        "sword": {"blade": 4.2, "grip_pitch": 0, "spacing": 0.75},
        "events": [{"name": "Hit", "f": 18}],
        "keys": [
            {
                "f": 0,
                "ease": "quad_in",
                "body": {"pos": [0.0, -0.35, 0.0], "lean": 10, "turn": -40, "tilt": 5},
                "right_arm": {"hand": [1.0, 4.1, 0.1], "blade": [0.8, 0.6, -0.2]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.35], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
            {
                "f": 18,
                "ease": "quad_out",
                "body": {"pos": [0.0, -0.45, 0.15], "lean": 22, "turn": 45, "tilt": -5},
                "right_arm": {"hand": [-0.3, 2.2, 1.3], "blade": [-0.7, -0.5, 0.6]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.35], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
            {
                "f": 32,
                "ease": "bezier",
                "body": {"pos": [0.0, -0.38, 0.1], "lean": 16, "turn": 35, "tilt": -3},
                "right_arm": {"hand": [-0.4, 2.1, 1.1], "blade": [-0.8, -0.3, 0.5]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.35], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
        ],
    }
    return IK.solve_r6_softik_cpu(spec, root=ROOT)


def test_good_cut_passes_silhouette_gate():
    clip = _make_good_cut_clip()
    res = SG.check_clip(clip)
    assert res["status"] == "pass", res["problems"]
    assert res["metrics"]["silhouette"]["best_arm_separation"] >= 0.18
    assert res["metrics"]["kinetic"]["torso_yaw_range_deg"] >= 45.0
    assert res["metrics"]["blade_arc"]["arc_sweep_deg"] >= 45.0


def test_arm_only_swing_fails():
    spec = {
        "name": "BadArmOnly",
        "fps": 60,
        "sword": {"blade": 4.2, "grip_pitch": 0, "spacing": 0.75},
        "events": [{"name": "Hit", "f": 14}],
        "keys": [
            {
                "f": 0,
                "body": {"pos": [0.0, -0.3, 0.0], "lean": 0, "turn": 0, "tilt": 0},
                "right_arm": {"hand": [0.9, 3.8, 0.5], "blade": [0.6, 0.7, 0.2]},
                "left_arm": "hilt",
            },
            {
                "f": 14,
                "body": {"pos": [0.0, -0.3, 0.0], "lean": 0, "turn": 2, "tilt": 0},
                "right_arm": {"hand": [0.4, 2.0, 1.2], "blade": [-0.4, -0.6, 0.7]},
                "left_arm": "hilt",
            },
        ],
    }
    clip = IK.solve_r6_softik_cpu(spec, root=ROOT)
    res = SG.check_clip(clip)
    assert res["status"] == "fail"
    assert any("arm-only" in p for p in res["problems"])


def test_stilts_dip_fails():
    spec = {
        "name": "BadStiltsDip",
        "fps": 60,
        "sword": {"blade": 4.2, "grip_pitch": 0, "spacing": 0.75},
        "events": [{"name": "Hit", "f": 15}],
        "keys": [
            {
                "f": 0,
                "body": {"pos": [0.0, 0.0, 0.0], "lean": 5, "turn": -35, "tilt": 0},
                "right_arm": {"hand": [0.9, 3.9, 0.4], "blade": [0.7, 0.6, 0.0]},
                "left_arm": "hilt",
            },
            {
                "f": 13,
                "body": {"pos": [0.0, 0.0, 0.0], "lean": 10, "turn": 10, "tilt": 0},
                "right_arm": {"hand": [0.2, 3.0, 1.2], "blade": [0.0, 0.2, 0.9]},
                "left_arm": "hilt",
            },
            {
                "f": 15,
                "body": {"pos": [0.0, -0.35, 0.1], "lean": 18, "turn": 40, "tilt": 0},
                "right_arm": {"hand": [-0.3, 2.1, 1.2], "blade": [-0.7, -0.4, 0.6]},
                "left_arm": "hilt",
            },
            {
                "f": 19,
                "body": {"pos": [0.0, 0.0, 0.0], "lean": 6, "turn": 35, "tilt": 0},
                "right_arm": {"hand": [-0.3, 2.3, 1.1], "blade": [-0.7, -0.2, 0.6]},
                "left_arm": "hilt",
            },
            {
                "f": 35,
                "body": {"pos": [0.0, 0.0, 0.0], "lean": 5, "turn": 35, "tilt": 0},
                "right_arm": {"hand": [-0.3, 2.3, 1.1], "blade": [-0.7, -0.2, 0.6]},
                "left_arm": "hilt",
            },
        ],
    }
    clip = IK.solve_r6_softik_cpu(spec, root=ROOT)
    res = SG.check_clip(clip)
    assert res["status"] == "fail"
    assert any("stilts" in p for p in res["problems"])


def test_floppy_blade_fails():
    import numpy as np
    clip = _make_good_cut_clip()
    # Compute cut-plane normal and corrupt blade tip out of that plane mid-strike
    dirs = np.asarray(clip["sword"]["tip"], dtype=float) - np.asarray(clip["sword"]["grip_path"], dtype=float)
    _, _, vt = np.linalg.svd(dirs, full_matrices=False)
    nrm = vt[-1] / np.linalg.norm(vt[-1])
    mid = len(clip["times"]) // 2
    for offset, sign in ((-2, 1.0), (0, -1.0), (2, 1.0)):
        idx = max(0, min(len(clip["times"]) - 1, mid + offset))
        p = np.asarray(clip["sword"]["tip"][idx], dtype=float) + nrm * (3.5 * sign)
        clip["sword"]["tip"][idx] = [float(x) for x in p]
    res = SG.check_clip(clip)
    assert res["status"] == "fail"
    assert any("blade arc" in p for p in res["problems"])


def test_cousin_clones_rejected_and_distinct_accepted():
    clip_a = _make_good_cut_clip()
    clip_clone = copy.deepcopy(clip_a)
    clip_clone["name"] = "GoodDynamicKesa_Clone"
    res_clone = SG.check_candidate_diversity([clip_a, clip_clone])
    assert res_clone["status"] == "fail"
    assert any("cousin_clone" in p for p in res_clone["problems"])

    # Distinct rising slash
    spec_b = {
        "name": "RisingCut",
        "fps": 60,
        "sword": {"blade": 4.2, "grip_pitch": 0, "spacing": 0.75},
        "events": [{"name": "Hit", "f": 18}],
        "keys": [
            {
                "f": 0,
                "body": {"pos": [0.0, -0.45, 0.0], "lean": 20, "turn": 40, "tilt": -5},
                "right_arm": {"hand": [-0.5, 1.8, 1.0], "blade": [-0.6, -0.8, 0.3]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.35], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
            {
                "f": 18,
                "body": {"pos": [0.0, -0.25, 0.15], "lean": -5, "turn": -35, "tilt": 8},
                "right_arm": {"hand": [0.6, 4.2, 1.1], "blade": [0.5, 0.8, 0.4]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.65, -0.35], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.35], "lift": 0.0, "turn": -15},
            },
        ],
    }
    clip_b = IK.solve_r6_softik_cpu(spec_b, root=ROOT)
    res_dist = SG.check_candidate_diversity([clip_a, clip_b])
    assert res_dist["status"] == "pass", res_dist
