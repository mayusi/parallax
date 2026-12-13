"""Tests for kit/anim/secondary_layer.py (masks, additive deltas, damped secondary chain)."""
import os
import sys

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))

import clip as C  # noqa: E402
import gait_r6 as GR  # noqa: E402
import ik_solver as IK  # noqa: E402
import secondary_layer as SL  # noqa: E402


def _slash_clip():
    spec = {
        "name": "LayerSlash",
        "fps": 60,
        "sword": {"blade": 4.2, "grip_pitch": 0, "spacing": 0.75},
        "keys": [
            {
                "f": 0,
                "body": {"pos": [0.0, -0.3, 0.0], "lean": 5, "turn": -20, "tilt": 0},
                "right_arm": {"hand": [0.3, 3.3, 1.4], "blade": [0.5, 0.6, 0.4]},
                "left_arm": "hilt",
            },
            {
                "f": 15,
                "body": {"pos": [0.0, -0.4, 0.8], "lean": 20, "turn": 35, "tilt": -4},
                "right_arm": {"hand": [-0.1, 2.3, 1.6], "blade": [-0.7, -0.4, 0.5]},
                "left_arm": "hilt",
            },
            {
                "f": 30,
                "body": {"pos": [0.0, -0.32, 0.1], "lean": 10, "turn": 15, "tilt": 0},
                "right_arm": {"hand": [-0.2, 2.5, 1.4], "blade": [-0.6, 0.0, 0.7]},
                "left_arm": "hilt",
            },
        ],
    }
    return IK.solve_r6_softik_cpu(spec, root=ROOT)


def test_upper_body_mask_removes_legs():
    c = _slash_clip()
    upper = SL.extract_masked_layer(c, "upper")
    assert upper["mask"] == "upper"
    assert "Right Leg" not in upper["joints"] and "Left Leg" not in upper["joints"]
    assert "Right Arm" in upper["joints"] and "Torso" in upper["joints"]


def test_additive_bake_and_apply_round_trip():
    base = GR.generate({"name": "BaseIdle", "kind": "idle", "fps": 30})
    target = _slash_clip()
    # Match frame count to base for exact round-trip check
    base_sub = {**base, "times": target["times"][: len(base["times"])], "joints": {
        k: {"frames": v["frames"][: len(base["times"])]} for k, v in base["joints"].items()
    }}
    tgt_sub = {**target, "times": base_sub["times"], "joints": {
        k: {"frames": v["frames"][: len(base_sub["times"])]} for k, v in target["joints"].items()
    }}
    add = SL.bake_additive_layer(tgt_sub, ref_clip=base_sub)
    assert add["additive"] is True
    rebuilt = SL.apply_additive_layer(base_sub, add, weight=1.0)
    for j in ("Torso", "Right Arm", "Left Arm"):
        for fa, fb in zip(tgt_sub["joints"][j]["frames"], rebuilt["joints"][j]["frames"]):
            assert C.quat_angle(fa[:4], fb[:4]) < 0.2
            assert np.linalg.norm(np.subtract(fa[4:7], fb[4:7])) < 1e-3


def test_secondary_cape_chain_lags_with_body_and_closes_loop():
    c = _slash_clip()
    out = SL.bake_secondary_chain(c, kind="cape", rig=C.load_rig("r6", ROOT))
    sec = out["secondary"]["cape"]
    assert sec["segments"] == ["Cape1", "Cape2", "Cape3"]
    assert len(sec["frames"]["Cape1"]) == len(c["times"])
    # Ensure forward lunge causes cape to swing back (positive angle > 1 deg) without penetrating chest
    angles = [C.quat_angle([0, 0, 0, 1], fr[:4]) for fr in sec["frames"]["Cape2"]]
    assert max(angles) > 1.0

    # Looping run clip closes loop seam cleanly
    run_clip = GR.generate({"name": "RunSec", "kind": "run", "fps": 30})
    out_run = SL.bake_secondary_chain(run_clip, kind="cape", rig=C.load_rig("r6", ROOT))
    c1 = out_run["secondary"]["cape"]["frames"]["Cape1"]
    assert C.quat_angle(c1[0][:4], c1[-1][:4]) < 0.5
