"""Unit tests for kit/anim/motionbricks_bridge.py."""

from __future__ import annotations

import os
import sys

import numpy as np
import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT_DIR, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import clip as C  # noqa: E402
import motionbricks_bridge as MB  # noqa: E402
import rig_schema as RS  # noqa: E402


def test_check_environment_and_soma_contract():
    env = MB.check_environment(root=ROOT_DIR)
    assert env["schema"] == 1
    assert "CPUExecutionProvider" in env["providers"] or env["onnxruntime_available"] is False
    assert env["tier0_fallback"] == "synthesize_soma_inbetween"
    assert len(MB.SOMA_JOINTS) == 30
    assert len(MB.SOMA_PARENTS) == 30
    assert MB.SOMA_JOINTS[0] == "Hips" and MB.SOMA_PARENTS[0] == -1
    assert MB.SOMA_FOOT_CONTACT_JOINTS == ("LeftFoot", "LeftToeBase", "RightFoot", "RightToeBase")


def test_onnx_runner_encode_decode_with_mock_session():
    ctx_p = np.zeros((4, 30, 3), dtype=float)
    ctx_r = np.zeros((4, 30, 3, 3), dtype=float)
    tgt_p = np.zeros((2, 30, 3), dtype=float)
    tgt_r = np.zeros((2, 30, 3, 3), dtype=float)
    base_p, base_r = MB._soma_pose_from_angles()
    for i in range(4):
        ctx_p[i] = base_p + np.array([0.0, 0.0, 0.03 * i])
        ctx_r[i] = base_r
    for i in range(2):
        tgt_p[i] = base_p + np.array([0.0, 0.0, 0.8 + 0.03 * i])
        tgt_r[i] = base_r

    pred = np.zeros((1, 64, 366), dtype=np.float32)
    pred[0, :, 0:3] = np.column_stack([np.zeros(64), np.full(64, MB.SOMA_REST_HIPS_HEIGHT_M), 0.03 * np.arange(64)])
    rot_off = 5 + 3 * (30 - 1)
    for j in range(30):
        pred[0, :, rot_off + 6 * j : rot_off + 6 * j + 6] = [1, 0, 0, 0, 1, 0]
    pred[0, :, -4:] = [1.0, 1.0, 0.0, 0.0]

    captured = {}

    class _MockSession:
        def run(self, names, feed):
            captured["names"] = names
            captured["feed"] = feed
            return [pred, np.array([8], dtype=np.int32)]

    runner = MB.MotionBricksONNXRunner(session=_MockSession())
    seq = runner.infer_segment(ctx_p, ctx_r, tgt_p, tgt_r, allowed_tokens=(8,))

    feed = captured["feed"]
    assert feed["global_root_values"].shape == (1, 8, 5)
    assert feed["has_global_root_values"].dtype == np.int32
    assert feed["local_root_values"].shape == (1, 8, 4)
    assert feed["local_poses"].shape == (1, 8, 267)
    assert feed["allowed_pred_num_tokens"].shape == (1, 11)
    # Tokens=8 -> 32 raw frames -> 32 - 6 boundary frames = 26 valid frames
    assert seq["positions"].shape == (26, 30, 3)
    assert seq["rotations"].shape == (26, 30, 3, 3)
    assert seq["foot_contacts"].shape == (26, 4)
    assert np.allclose(seq["foot_contacts"][0], [1.0, 1.0, 0.0, 0.0])


def test_soma_to_r6_and_r15_retargeting_passes_gates():
    seq = MB.synthesize_soma_inbetween({"kind": "walk"}, fps=30)
    r6_rig = C.load_rig("R6", root=ROOT_DIR)
    r15_rig = C.load_rig("R15", root=ROOT_DIR)

    clip_r6 = MB.soma_to_r6_controllers(
        seq, name="MbWalkR6", loop=True, priority="Movement", in_place_speed=8.0, backend="cpu", root=ROOT_DIR
    )
    m6 = C.metrics(clip_r6, r6_rig)
    assert m6["problems"] == [], f"R6 metrics problems: {m6['problems']}"
    assert clip_r6["rig"] == "R6"
    import validate_r6 as VR
    import anim_vision as AV
    vr6 = VR.validate_clip(clip_r6, rig=r6_rig, category="locomotion")
    assert vr6["pass"], f"R6 validate_r6 problems: {vr6.get('problems')}"
    av6 = AV.score_clip(clip_r6, rig=r6_rig, category="locomotion")
    assert av6["gate"] == "PASS", f"R6 anim_vision gate={av6['gate']} flags={av6.get('flags')}"

    clip_r15 = MB.soma_to_r15_clip(
        seq, name="MbWalkR15", loop=True, priority="Movement", in_place_speed=8.0, root=ROOT_DIR
    )
    m15 = C.metrics(clip_r15, r15_rig)
    assert m15["problems"] == [], f"R15 metrics problems: {m15['problems']}"
    assert len(clip_r15["joints"]) == 15


def test_soma_to_custom_fabrik_retargeting():
    seq = MB.synthesize_soma_inbetween({"kind": "pivot"}, fps=30)
    # Build a synthetic multi-link creature rig with a 3-bone right arm chain
    custom_rig = {
        "rig": "Creature",
        "root": "HumanoidRootPart",
        "order": ["Torso", "RightArm1", "RightArm2", "RightArm3"],
        "sizes": {
            "HumanoidRootPart": [2, 2, 2],
            "Torso": [2, 2, 2],
            "RightArm1": [0.6, 1.2, 0.6],
            "RightArm2": [0.5, 1.2, 0.5],
            "RightArm3": [0.4, 0.6, 0.4],
        },
        "joints": {
            "Torso": {"parent": "HumanoidRootPart", "c0": [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1], "c1": [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
            "RightArm1": {"parent": "Torso", "c0": [1, 0.5, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1], "c1": [0, 0.6, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
            "RightArm2": {"parent": "RightArm1", "c0": [0, -0.6, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1], "c1": [0, 0.6, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
            "RightArm3": {"parent": "RightArm2", "c0": [0, -0.6, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1], "c1": [0, 0.3, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
        },
    }
    schema = RS.load_schema(custom_rig)
    first_chain = next(iter(schema.chains))
    clip = MB.soma_to_custom_clip(seq, custom_rig, name="CreaturePivot", chain_targets={first_chain: "RightHand"})
    assert clip["rig"] == "Creature"
    assert len(clip["joints"]["RightArm1"]["frames"]) == len(clip["times"])


@pytest.mark.skipif(not MB.check_environment(root=ROOT_DIR)["ready"], reason="MotionBricks ONNX weights not installed")
def test_real_motionbricks_onnx_inference_and_retarget():
    runner = MB.MotionBricksONNXRunner(root=ROOT_DIR)
    walk_seq = MB.synthesize_soma_inbetween({"kind": "walk"}, fps=30)
    run_seq = MB.synthesize_soma_inbetween({"kind": "run"}, fps=30)
    # 4 context frames from walk -> 2 target frames from shifted run
    ctx_p = walk_seq["positions"][:4].copy()
    ctx_r = walk_seq["rotations"][:4].copy()
    tgt_p = run_seq["positions"][:2].copy() + np.array([0.0, 0.0, 0.9])
    tgt_r = run_seq["rotations"][:2].copy()

    seq = runner.infer_segment(ctx_p, ctx_r, tgt_p, tgt_r, allowed_tokens=(8,))
    assert 18 <= len(seq["positions"]) <= 58
    assert seq["positions"].shape[1:] == (30, 3)
    assert np.all(np.isfinite(seq["positions"]))
    assert np.all((seq["foot_contacts"] >= 0.0) & (seq["foot_contacts"] <= 1.0))

    r6_clip = MB.soma_to_r6_controllers(seq, name="RealMbTransitionR6", loop=False, backend="cpu", root=ROOT_DIR)
    m6 = C.metrics(r6_clip, C.load_rig("R6", root=ROOT_DIR))
    assert isinstance(m6["problems"], list)
    assert len(r6_clip["times"]) == len(seq["positions"])

    r15_clip = MB.soma_to_r15_clip(seq, name="RealMbTransitionR15", loop=False, root=ROOT_DIR)
    assert len(r15_clip["joints"]) == 15
