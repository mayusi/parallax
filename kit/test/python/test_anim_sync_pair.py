"""Tests for kit/anim/sync_pair.py (shared-timeline attacker + victim paired moves)."""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))

import sync_pair as SP  # noqa: E402


def _riposte_pair_spec():
    attacker = {
        "name": "RiposteAttacker",
        "fps": 60,
        "arm_stretch": 1.4,
        "sword": {"blade": 4.2, "grip_pitch": 0, "spacing": 0.75},
        "keys": [
            {
                "f": 0,
                "ease": "quad_in",
                "body": {"pos": [0.0, -0.30, 0.0], "lean": 10, "turn": -35, "tilt": 3},
                "right_arm": {"hand": [0.35, 3.3, 1.45], "blade": [0.6, 0.6, 0.35]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.6, -0.3], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.3], "lift": 0.0, "turn": -15},
            },
            {
                "f": 18,
                "body": {"pos": [0.0, -0.40, 0.45], "lean": 22, "turn": 25, "tilt": -4},
                "right_arm": {"hand": [0.0, 2.9, 1.9], "blade": [-0.55, -0.05, 0.82]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.6, -0.3], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.3], "lift": 0.0, "turn": -15},
            },
            {
                "f": 32,
                "body": {"pos": [0.0, -0.36, 0.35], "lean": 18, "turn": 22, "tilt": -3},
                "right_arm": {"hand": [-0.05, 2.85, 1.8], "blade": [-0.58, -0.08, 0.80]},
                "left_arm": "hilt",
                "right_foot": {"at": [0.6, -0.3], "lift": 0.0, "turn": 15},
                "left_foot": {"at": [-0.55, 0.3], "lift": 0.0, "turn": -15},
            },
        ],
    }
    victim = {
        "name": "RiposteVictim",
        "fps": 60,
        "keys": [
            {
                "f": 0,
                "body": {"pos": [0.0, -0.25, 0.0], "lean": 5, "turn": 0, "tilt": 0},
                "right_arm": {"aim": [0.4, -0.5, 0.7]},
                "left_arm": {"aim": [-0.4, -0.5, 0.7]},
                "right_foot": {"at": [0.55, 0.0], "lift": 0.0, "turn": 0},
                "left_foot": {"at": [-0.55, 0.0], "lift": 0.0, "turn": 0},
            },
            {
                "f": 18,
                "body": {"pos": [0.0, -0.35, -0.25], "lean": -20, "turn": 15, "tilt": 6},
                "right_arm": {"aim": [0.7, 0.2, -0.4]},
                "left_arm": {"aim": [-0.7, 0.2, -0.4]},
                "right_foot": {"at": [0.55, 0.0], "lift": 0.0, "turn": 0},
                "left_foot": {"at": [-0.55, 0.0], "lift": 0.0, "turn": 0},
            },
            {
                "f": 32,
                "body": {"pos": [0.0, -0.30, -0.35], "lean": -12, "turn": 10, "tilt": 3},
                "right_arm": {"aim": [0.5, -0.4, -0.2]},
                "left_arm": {"aim": [-0.5, -0.4, -0.2]},
                "right_foot": {"at": [0.55, 0.0], "lift": 0.0, "turn": 0},
                "left_foot": {"at": [-0.55, 0.0], "lift": 0.0, "turn": 0},
            },
        ],
    }
    return {
        "name": "TestRiposte",
        "kind": "finisher",
        "fps": 60,
        "spacing": 4.2,
        "commit_t": 0.25,
        "attacker": attacker,
        "victim": victim,
        "sync_contacts": [
            {"label": "Hit", "t": 0.305, "attacker_part": "BladeTip", "victim_part": "Torso", "max_dist": 2.5}
        ],
    }


def test_build_and_verify_paired_finisher():
    bundle = SP.build_pair(_riposte_pair_spec(), use_blender=False, root=ROOT)
    ver = SP.verify_pair(bundle, root=ROOT)
    assert ver["status"] == "pass", ver["problems"]
    assert bundle["rule"]["commit"] == 0.25
    assert bundle["rule"]["fatal"] == {"victim": True}
    assert bundle["attacker_clip"]["times"] == bundle["victim_clip"]["times"]
    assert {e["name"] for e in bundle["attacker_clip"]["events"]} >= {"PairStart", "Hit", "Commit", "PairEnd"}
    assert ver["min_core_distance"] >= 1.1


def test_verify_pair_catches_overlap_and_contact_miss():
    spec = _riposte_pair_spec()
    spec["spacing"] = 0.4  # way too close -> torso collision
    spec["sync_contacts"][0]["max_dist"] = 0.05
    bundle = SP.build_pair(spec, use_blender=False, root=ROOT)
    ver = SP.verify_pair(bundle, root=ROOT)
    assert ver["status"] == "fail"
    assert any("overlap" in p for p in ver["problems"])
    assert any("contact" in p for p in ver["problems"])
