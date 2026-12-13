"""Tests for kit/anim/video_mocap.py (3D pose lifting -> R6_IK.blend & R15 retargeting)."""
import math
import os
import sys

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))

import clip as C  # noqa: E402
import ik_solver as IK  # noqa: E402
import video_mocap as VM  # noqa: E402


def _synthetic_slash_landmarks(n_frames: int = 36, fps: float = 60.0) -> np.ndarray:
    """Create a realistic 33-joint 3D martial slash capture (meters, +Y up, +Z fwd)."""
    pts = np.zeros((n_frames, 33, 3), dtype=float)
    for f in range(n_frames):
        u = f / max(1, n_frames - 1)
        # Yaw coils back -35 deg around u=0.35, then snaps to +40 deg by u=0.72
        if u < 0.35:
            yaw = math.radians(-35.0 * math.sin(math.pi * u / 0.7))
        elif u < 0.72:
            t = (u - 0.35) / 0.37
            s = t * t * (3.0 - 2.0 * t)
            yaw = math.radians(-35.0 + 75.0 * s)
        else:
            t = (u - 0.72) / 0.28
            yaw = math.radians(40.0 - 8.0 * t)
        c, s = math.cos(yaw), math.sin(yaw)

        def rot_y(v):
            return np.array([v[0] * c + v[2] * s, v[1], -v[0] * s + v[2] * c], dtype=float)

        # Planted feet on ground y = -0.85 m, pelvis dips slightly during strike
        dip = 0.12 * math.sin(math.pi * min(1.0, u / 0.8))
        pelvis = np.array([0.0, -dip, 0.0], dtype=float)
        chest = pelvis + rot_y(np.array([0.0, 0.45, 0.08 * math.sin(math.pi * u)]))

        pts[f, VM.MP["l_hip"]] = pelvis + rot_y(np.array([-0.14, 0.0, 0.0]))
        pts[f, VM.MP["r_hip"]] = pelvis + rot_y(np.array([0.14, 0.0, 0.0]))
        pts[f, VM.MP["l_knee"]] = np.array([-0.20, -0.42 - 0.04 * dip, 0.14])
        pts[f, VM.MP["r_knee"]] = np.array([0.22, -0.42 - 0.04 * dip, -0.10])
        pts[f, VM.MP["l_ankle"]] = np.array([-0.22, -0.85, 0.15])
        pts[f, VM.MP["r_ankle"]] = np.array([0.24, -0.85, -0.12])
        pts[f, VM.MP["l_heel"]] = pts[f, VM.MP["l_ankle"]] + np.array([0.0, -0.02, -0.04])
        pts[f, VM.MP["r_heel"]] = pts[f, VM.MP["r_ankle"]] + np.array([0.0, -0.02, -0.04])
        pts[f, VM.MP["l_foot"]] = pts[f, VM.MP["l_ankle"]] + np.array([0.0, -0.02, 0.14])
        pts[f, VM.MP["r_foot"]] = pts[f, VM.MP["r_ankle"]] + np.array([0.0, -0.02, 0.14])

        l_sh = chest + rot_y(np.array([-0.20, 0.0, 0.0]))
        r_sh = chest + rot_y(np.array([0.20, 0.0, 0.0]))
        pts[f, VM.MP["l_shoulder"]] = l_sh
        pts[f, VM.MP["r_shoulder"]] = r_sh
        pts[f, VM.MP["nose"]] = chest + rot_y(np.array([0.0, 0.22, 0.12]))
        pts[f, VM.MP["l_ear"]] = pts[f, VM.MP["nose"]] + np.array([-0.07, 0.0, -0.05])
        pts[f, VM.MP["r_ear"]] = pts[f, VM.MP["nose"]] + np.array([0.07, 0.0, -0.05])

        # Circular slash arc from high-right -> low-left across front
        slash_t = max(0.0, min(1.0, (u - 0.30) / 0.42))
        ang = math.radians(65.0 - 150.0 * slash_t)
        r_wrist = r_sh + np.array([0.45 * math.sin(ang), 0.45 * math.cos(ang), 0.48])
        r_elbow = 0.5 * (r_sh + r_wrist) + np.array([0.05, -0.05, -0.22])
        l_wrist = r_wrist + np.array([-0.14, -0.14, -0.06])
        l_elbow = 0.5 * (l_sh + l_wrist) + np.array([-0.08, -0.08, -0.06])

        pts[f, VM.MP["r_elbow"]] = r_elbow
        pts[f, VM.MP["r_wrist"]] = r_wrist
        pts[f, VM.MP["l_elbow"]] = l_elbow
        pts[f, VM.MP["l_wrist"]] = l_wrist
    return pts


def test_foot_contacts_and_extremal_keys_extracted():
    pts = _synthetic_slash_landmarks(36, 60.0)
    stage_pts, scale = VM.align_and_scale_to_stage(pts)
    assert 1.8 < scale < 3.0
    contacts = VM.extract_foot_contacts(stage_pts, fps=60.0)
    assert all(contacts["right"]["planted"])
    assert all(contacts["left"]["planted"])
    keys = VM.extract_extremal_keys(stage_pts, fps=60.0, max_keys=8, contacts=contacts)
    assert keys[0] == 0 and keys[-1] == 35
    assert 3 <= len(keys) <= 8


def test_mocap_retargets_to_r6_cpu_and_r15():
    pts = _synthetic_slash_landmarks(36, 60.0)
    spec = VM.landmarks_to_r6_pose_spec(
        pts,
        fps=60.0,
        name="MocapSlashTest",
        sword={"blade": 4.2, "kind": "katana", "grip_pitch": 0, "spacing": 0.75},
        two_hand=True,
    )
    assert len(spec["keys"]) >= 3
    clip_r6 = VM.mocap_to_clip(pts, rig="R6", name="MocapSlashR6", fps=60.0, use_blender=False, root=ROOT)
    r6 = C.load_rig("r6", ROOT)
    m6 = C.metrics(clip_r6, r6)
    assert m6["feet"]["slide_max_studs_frame"] <= 0.1, m6["feet"]
    assert not any("ground penetration" in p for p in m6["problems"]), m6["problems"]

    clip_r15 = VM.mocap_to_clip(pts, rig="R15", name="MocapSlashR15", fps=60.0, root=ROOT)
    assert clip_r15["rig"] == "R15"
    assert "RightUpperArm" in clip_r15["joints"] and "RightLowerLeg" in clip_r15["joints"]
    assert len(clip_r15["times"]) == 36


def test_mocap_h36m_17_joint_and_blender_r6_ik_retarget():
    pts33 = _synthetic_slash_landmarks(24, 60.0)
    # Build 17-joint H36M input to verify Tier 3 lifter compatibility
    pts17 = np.zeros((24, 17, 3), dtype=float)
    for name, h_idx in VM.H36M_TO_MP.items():
        pts17[:, h_idx] = pts33[:, VM.MP[name]]
    pts17[:, 0] = 0.5 * (pts17[:, 1] + pts17[:, 4])

    bl = IK.find_blender()
    if bl is None or not os.path.isfile(os.path.join(ROOT, "assets", "rigs", "R6_IK.blend")):
        pytest.skip("Blender or R6_IK.blend not available")
    clip_bl = VM.mocap_to_clip(
        pts17,
        rig="R6",
        name="MocapH36MR6",
        fps=60.0,
        use_blender=True,
        sword={"blade": 4.2, "kind": "katana", "grip_pitch": 0, "spacing": 0.75},
        two_hand=True,
        root=ROOT,
    )
    r6 = C.load_rig("r6", ROOT)
    m = C.metrics(clip_bl, r6)
    assert m["feet"]["slide_max_studs_frame"] <= 0.1, m["feet"]
    assert clip_bl["source"]["kind"] == "pose"


def test_one_euro_stabilizer_and_native_r6_blocking_mode():
    pts = _synthetic_slash_landmarks(36, 60.0).copy()
    rng = np.random.default_rng(7)
    noisy = pts + rng.normal(0.0, 0.015, size=pts.shape)
    noisy[18, :, 2] += 0.35  # monocular Z-depth spike

    clean = VM.stabilize_hip_depth(VM.one_euro_smooth(noisy, fps=60.0))
    assert float(np.std(clean[:, :, 2] - pts[:, :, 2])) < float(np.std(noisy[:, :, 2] - pts[:, :, 2]))

    blk = VM.extract_blocking_keys(clean, fps=60.0)
    assert 3 <= len(blk["key_indices"]) <= 7
    axis = VM.estimate_weapon_axis(blk["stage_pts"], blk["key_indices"][len(blk["key_indices"]) // 2])
    assert abs(float(np.linalg.norm(axis)) - 1.0) < 1e-4

    native_clip = VM.mocap_to_clip(
        noisy,
        rig="R6",
        name="MocapNativeSlash",
        fps=60.0,
        use_blender=False,
        sword={"blade": 4.2, "kind": "katana", "grip_pitch": 52.0, "spacing": 0.74},
        two_hand=True,
        use_native_r6=True,
        root=ROOT,
    )
    assert native_clip["rig"] == "R6"
    assert native_clip["source"]["kind"] == "r6_native_synth"
    r6 = C.load_rig("r6", ROOT)
    assert C.metrics(native_clip, r6)["problems"] == []


def test_video_mocap_cli_writes_blocking_out(tmp_path):
    import json  # noqa: PLC0415

    pts = _synthetic_slash_landmarks(24, 30.0)
    lm_path = tmp_path / "lm.json"
    lm_path.write_text(json.dumps({"fps": 30, "frames": pts.tolist()}), encoding="utf-8")
    out_clip = tmp_path / "mocap.clip.json"
    out_blk = tmp_path / "mocap.blocking.json"
    rc = VM.main([str(lm_path), "--out", str(out_clip), "--rig", "R6", "--native-r6", "--cpu", "--blocking-out", str(out_blk)])
    assert rc == 0
    assert out_clip.is_file()
    assert out_blk.is_file()
    blk_data = json.loads(out_blk.read_text(encoding="utf-8"))
    assert blk_data.get("stepped") is True
