"""smpl_retarget.py — Shared SMPL-22 / SMPL-H to Roblox R6/R15 retargeter.

Serves both Pillar 1 (HY-Motion 1.0 Lite text-to-motion NPZ/JSON) and Pillar 2
(GVHMR / ExMR world-grounded video mocap `.pt`/`.npz`) without requiring gated
SMPL `.pkl` shape files for neutral skeleton FK.

Pipeline:
    SMPL params (`global_orient`, `body_pose`, `transl`) OR 3D joint positions
    -> Pure-NumPy Rodrigues FK -> (T, 22, 3) world positions & rotations
    -> Calibrated SOMA-30 bridge -> `R6_IK.blend` (or CPU SoftIK) / R15 2-bone IK
    -> R6 shoulder socket clamp (`<= 0.24` studs) + grounded zero-skate soles.

CLI:
    python kit/anim/smpl_retarget.py <in.pt|npz|json> --out <clip.json>
        [--rig R6|R15] [--fps 30] [--name SMPLClip] [--cpu]
"""

from __future__ import annotations

import json
import math
import os
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import motionbricks_bridge as MB  # noqa: E402

# Standard 22-joint SMPL / SMPL-H body kinematic tree (Y-up, +Z forward, +X character-left)
SMPL22_JOINTS: tuple[str, ...] = (
    "Pelvis",          # 0
    "L_Hip",           # 1
    "R_Hip",           # 2
    "Spine1",          # 3
    "L_Knee",          # 4
    "R_Knee",          # 5
    "Spine2",          # 6
    "L_Ankle",         # 7
    "R_Ankle",         # 8
    "Spine3",          # 9
    "L_Foot",          # 10
    "R_Foot",          # 11
    "Neck",            # 12
    "L_Collar",        # 13
    "R_Collar",        # 14
    "Head",            # 15
    "L_Shoulder",      # 16
    "R_Shoulder",      # 17
    "L_Elbow",         # 18
    "R_Elbow",         # 19
    "L_Wrist",         # 20
    "R_Wrist",         # 21
)

SMPL22_INDEX: dict[str, int] = {name: i for i, name in enumerate(SMPL22_JOINTS)}

SMPL22_PARENTS: tuple[int, ...] = (
    -1,  # 0  Pelvis
    0,   # 1  L_Hip
    0,   # 2  R_Hip
    0,   # 3  Spine1
    1,   # 4  L_Knee
    2,   # 5  R_Knee
    3,   # 6  Spine2
    4,   # 7  L_Ankle
    5,   # 8  R_Ankle
    6,   # 9  Spine3
    7,   # 10 L_Foot
    8,   # 11 R_Foot
    9,   # 12 Neck
    9,   # 13 L_Collar
    9,   # 14 R_Collar
    12,  # 15 Head
    13,  # 16 L_Shoulder
    14,  # 17 R_Shoulder
    16,  # 18 L_Elbow
    17,  # 19 R_Elbow
    18,  # 20 L_Wrist
    19,  # 21 R_Wrist
)

# Parent-relative neutral human bone offsets in meters (Y-up, +Z forward, +X left)
SMPL22_REST_OFFSETS_M = np.array(
    [
        [0.0, 0.0, 0.0],          # 0  Pelvis
        [0.095, -0.085, 0.0],     # 1  L_Hip
        [-0.095, -0.085, 0.0],    # 2  R_Hip
        [0.0, 0.105, -0.015],     # 3  Spine1
        [0.005, -0.415, 0.0],     # 4  L_Knee
        [-0.005, -0.415, 0.0],    # 5  R_Knee
        [0.0, 0.135, 0.005],      # 6  Spine2
        [0.0, -0.410, -0.025],    # 7  L_Ankle
        [0.0, -0.410, -0.025],    # 8  R_Ankle
        [0.0, 0.095, 0.005],      # 9  Spine3 (Chest)
        [0.0, -0.055, 0.130],     # 10 L_Foot (Toe)
        [0.0, -0.055, 0.130],     # 11 R_Foot (Toe)
        [0.0, 0.185, 0.0],        # 12 Neck
        [0.065, 0.115, 0.0],      # 13 L_Collar
        [-0.065, 0.115, 0.0],     # 14 R_Collar
        [0.0, 0.105, 0.020],      # 15 Head
        [0.115, 0.030, -0.015],   # 16 L_Shoulder
        [-0.115, 0.030, -0.015],  # 17 R_Shoulder
        [0.275, -0.015, 0.0],     # 18 L_Elbow
        [-0.275, -0.015, 0.0],    # 19 R_Elbow
        [0.260, 0.0, 0.0],        # 20 L_Wrist
        [-0.260, 0.0, 0.0],       # 21 R_Wrist
    ],
    dtype=float,
)


def _rodrigues(axis_angle: np.ndarray) -> np.ndarray:
    """Convert a 3D axis-angle vector (radians) into a 3x3 rotation matrix."""
    v = np.asarray(axis_angle, dtype=float).reshape(3)
    theta = float(np.linalg.norm(v))
    if theta < 1e-8:
        return np.eye(3, dtype=float)
    k = v / theta
    kx, ky, kz = float(k[0]), float(k[1]), float(k[2])
    K = np.array([[0.0, -kz, ky], [kz, 0.0, -kx], [-ky, kx, 0.0]], dtype=float)
    return np.eye(3, dtype=float) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def rot6d_to_rotmat(r6: np.ndarray) -> np.ndarray:
    """Convert HY-Motion 6D rotation representation ``(..., 6)`` -> ``(..., 3, 3)`` rotation matrices.

    Matches ``hymotion.utils.geometry.rot6d_to_rotation_matrix`` (interleaved ``(..., 3, 2)`` columns).
    """
    arr = np.asarray(r6, dtype=float)
    x = arr.reshape(*arr.shape[:-1], 3, 2)
    a1 = x[..., 0]
    a2 = x[..., 1]
    b1 = a1 / np.maximum(np.linalg.norm(a1, axis=-1, keepdims=True), 1e-9)
    dot = np.sum(b1 * a2, axis=-1, keepdims=True)
    b2 = a2 - dot * b1
    b2 = b2 / np.maximum(np.linalg.norm(b2, axis=-1, keepdims=True), 1e-9)
    b3 = np.cross(b1, b2)
    return np.stack([b1, b2, b3], axis=-1)


def smpl_params_to_world_joints(
    global_orient: np.ndarray,
    body_pose: np.ndarray,
    transl: np.ndarray | None = None,
    bone_offsets_m: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Run pure-NumPy SMPL-22 forward kinematics from axis-angle params.

    Args:
        global_orient: ``(T, 3)`` or ``(T, 1, 3)`` root axis-angle in radians.
        body_pose: ``(T, 21, 3)``, ``(T, 63)``, or ``(T, 69)`` axis-angle poses.
        transl: optional ``(T, 3)`` pelvis translation in meters.
    Returns:
        ``(positions (T, 22, 3), world_rotations (T, 22, 3, 3))`` in SMPL space.
    """
    g_arr = np.asarray(global_orient, dtype=float).reshape(-1, 3)
    t_len = len(g_arr)
    bp_arr = np.asarray(body_pose, dtype=float).reshape(t_len, -1)
    if bp_arr.shape[1] < 63:
        raise ValueError(f"Expected body_pose with >= 63 channels, got shape {bp_arr.shape}")
    bp_aa = bp_arr[:, :63].reshape(t_len, 21, 3)

    if transl is None:
        tr_arr = np.zeros((t_len, 3), dtype=float)
        tr_arr[:, 1] = 0.96
    else:
        tr_arr = np.asarray(transl, dtype=float).reshape(t_len, 3)

    offs = SMPL22_REST_OFFSETS_M if bone_offsets_m is None else np.asarray(bone_offsets_m, dtype=float)
    pos_all = np.zeros((t_len, 22, 3), dtype=float)
    rot_all = np.zeros((t_len, 22, 3, 3), dtype=float)

    for t in range(t_len):
        rot_all[t, 0] = _rodrigues(g_arr[t])
        pos_all[t, 0] = tr_arr[t]
        for j in range(1, 22):
            p = SMPL22_PARENTS[j]
            R_loc = _rodrigues(bp_aa[t, j - 1])
            rot_all[t, j] = rot_all[t, p] @ R_loc
            pos_all[t, j] = pos_all[t, p] + rot_all[t, p] @ offs[j]

    return pos_all, rot_all


def _to_numpy(val: Any) -> np.ndarray | None:
    if val is None:
        return None
    if hasattr(val, "detach"):
        return val.detach().cpu().numpy()
    return np.asarray(val)


def _extract_rotations_from_raw(raw: dict[str, Any], expected_len: int) -> np.ndarray | None:
    """Decode world SMPL-22 rotations (T, 22, 3, 3) when rot6d/rotations/poses/body_pose exist alongside keypoints3d."""
    if "rot6d" in raw or "rotations" in raw:
        rot_key = "rot6d" if "rot6d" in raw else "rotations"
        r6 = np.asarray(_to_numpy(raw[rot_key]), dtype=float)
        if r6.ndim == 4 and r6.shape[0] == 1:
            r6 = r6[0]
        if len(r6) == expected_len and r6.ndim >= 3:
            if r6.shape[-1] == 6:
                rmats = rot6d_to_rotmat(r6[:, :22, :])
            elif r6.shape[-2:] == (3, 3):
                rmats = r6[:, :22, :, :]
            else:
                rmats = None
            if rmats is not None and rmats.shape[1] >= 22:
                rot_all = np.zeros((expected_len, 22, 3, 3), dtype=float)
                for t in range(expected_len):
                    rot_all[t, 0] = rmats[t, 0]
                    for j in range(1, 22):
                        p = SMPL22_PARENTS[j]
                        rot_all[t, j] = rot_all[t, p] @ rmats[t, j]
                return rot_all
    if "poses" in raw and raw["poses"] is not None:
        poses = np.asarray(_to_numpy(raw["poses"]), dtype=float)
        if poses.ndim == 3:
            poses = poses.reshape(poses.shape[0], -1)
        if len(poses) == expected_len and poses.shape[1] >= 66:
            _, rot_22 = smpl_params_to_world_joints(poses[:, :3], poses[:, 3:66], _to_numpy(raw.get("transl", raw.get("trans"))))
            return rot_22
    if "body_pose" in raw and "global_orient" in raw:
        g_or = np.asarray(_to_numpy(raw["global_orient"]), dtype=float)
        b_pose = np.asarray(_to_numpy(raw["body_pose"]), dtype=float)
        if g_or.ndim == 3 and g_or.shape[0] == 1:
            g_or = g_or[0]
        if b_pose.ndim == 4 and b_pose.shape[0] == 1:
            b_pose = b_pose[0]
        if len(g_or) == expected_len and len(b_pose) == expected_len:
            _, rot_22 = smpl_params_to_world_joints(g_or, b_pose, _to_numpy(raw.get("transl", raw.get("trans"))))
            return rot_22
    return None


def load_smpl_motion(path: str) -> dict[str, Any]:
    """Load SMPL-22 / SMPL-H motion from GVHMR `.pt`, HY-Motion `.npz`, or `.json`."""
    ext = os.path.splitext(path)[1].lower()
    raw: dict[str, Any] = {}
    if ext == ".pt":
        try:
            import torch  # noqa: PLC0415
        except ImportError as exc:
            raise RuntimeError("PyTorch is required to read .pt GVHMR results") from exc
        blob = torch.load(path, map_location="cpu", weights_only=False)
        if isinstance(blob, dict):
            if isinstance(blob.get("smpl_params_global"), dict):
                raw = dict(blob["smpl_params_global"])
                if "fps" in blob:
                    raw["fps"] = blob["fps"]
            else:
                raw = dict(blob)
        else:
            raise ValueError(f"Unsupported .pt payload type {type(blob).__name__}")
    elif ext == ".npz":
        with np.load(path, allow_pickle=True) as zf:
            raw = {k: zf[k] for k in zf.files}
    elif ext == ".json":
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    else:
        raise ValueError(f"Unsupported SMPL motion file extension: {ext!r}")

    fps = float(raw.get("fps", 30.0)) if not hasattr(raw.get("fps", 30.0), "__len__") else float(np.asarray(raw["fps"]).item())

    # 1. Explicit 3D joint positions array (HY-Motion keypoints3d or converted outputs)
    #    Preserve rot6d / SMPL rotations when present alongside keypoints3d!
    for k in ("positions", "joints_3d", "joints", "keypoints3d"):
        if k in raw and raw[k] is not None:
            pts = np.asarray(_to_numpy(raw[k]), dtype=float)
            if pts.ndim == 4 and pts.shape[0] == 1:
                pts = pts[0]
            if pts.ndim == 3 and pts.shape[1] >= 22 and pts.shape[2] == 3:
                rot_22 = _extract_rotations_from_raw(raw, len(pts))
                return {
                    "schema": 1,
                    "fps": fps,
                    "positions_22": pts[:, :22, :].copy(),
                    "rotations_22": rot_22,
                    "source": {"kind": "smpl_joints", "file": os.path.basename(path)},
                }

    # 2. Combined SMPL / SMPL-H poses tensor (T, 66+) or (T, 22+, 3)
    if "poses" in raw and raw["poses"] is not None:
        poses = np.asarray(_to_numpy(raw["poses"]), dtype=float)
        if poses.ndim == 3:
            poses = poses.reshape(poses.shape[0], -1)
        g_or = poses[:, :3]
        b_pose = poses[:, 3:66]
        transl = _to_numpy(raw.get("transl", raw.get("trans")))
        pos_22, rot_22 = smpl_params_to_world_joints(g_or, b_pose, transl)
        return {
            "schema": 1,
            "fps": fps,
            "positions_22": pos_22,
            "rotations_22": rot_22,
            "source": {"kind": "smpl_poses", "file": os.path.basename(path)},
        }

    # 3. Separate global_orient + body_pose + transl (GVHMR / SMPL-X format)
    if "body_pose" in raw and "global_orient" in raw:
        g_or = np.asarray(_to_numpy(raw["global_orient"]), dtype=float)
        b_pose = np.asarray(_to_numpy(raw["body_pose"]), dtype=float)
        transl = _to_numpy(raw.get("transl", raw.get("trans")))
        if g_or.ndim == 3 and g_or.shape[0] == 1:
            g_or = g_or[0]
        if b_pose.ndim == 4 and b_pose.shape[0] == 1:
            b_pose = b_pose[0]
        if transl is not None and transl.ndim == 3 and transl.shape[0] == 1:
            transl = transl[0]
        pos_22, rot_22 = smpl_params_to_world_joints(g_or, b_pose, transl)
        return {
            "schema": 1,
            "fps": fps,
            "positions_22": pos_22,
            "rotations_22": rot_22,
            "source": {"kind": "gvhmr_smpl", "file": os.path.basename(path)},
        }

    # 4. HY-Motion 6D rotation + root_trans format (`rot6d` or `rotations` + `trans`)
    if ("rot6d" in raw or "rotations" in raw) and ("trans" in raw or "transl" in raw):
        rot_key = "rot6d" if "rot6d" in raw else "rotations"
        r6 = np.asarray(_to_numpy(raw[rot_key]), dtype=float)
        if r6.ndim == 4 and r6.shape[0] == 1:
            r6 = r6[0]
        transl = np.asarray(_to_numpy(raw.get("trans", raw.get("transl"))), dtype=float)
        if transl.ndim == 3 and transl.shape[0] == 1:
            transl = transl[0]
        if r6.shape[-1] == 6:
            rmats = rot6d_to_rotmat(r6[:, :22, :])
        elif r6.shape[-2:] == (3, 3):
            rmats = r6[:, :22, :, :]
        else:
            raise ValueError(f"Unsupported rotation shape {r6.shape}")
        t_len = len(rmats)
        pos_all = np.zeros((t_len, 22, 3), dtype=float)
        rot_all = np.zeros((t_len, 22, 3, 3), dtype=float)
        for t in range(t_len):
            rot_all[t, 0] = rmats[t, 0]
            pos_all[t, 0] = transl[t]
            for j in range(1, 22):
                p = SMPL22_PARENTS[j]
                rot_all[t, j] = rot_all[t, p] @ rmats[t, j]
                pos_all[t, j] = pos_all[t, p] + rot_all[t, p] @ SMPL22_REST_OFFSETS_M[j]
        return {
            "schema": 1,
            "fps": fps,
            "positions_22": pos_all,
            "rotations_22": rot_all,
            "source": {"kind": "hymotion_rot6d", "file": os.path.basename(path)},
        }

    raise ValueError(f"Could not find supported SMPL/positions keys in {path}; keys={sorted(raw.keys())}")


def smpl22_to_soma30_sequence(
    positions_22: np.ndarray,
    rotations_22: np.ndarray | None = None,
    fps: float = 30.0,
    source: dict[str, Any] | None = None,
    is_r6_aim: bool = False,
) -> dict[str, Any]:
    """Map SMPL-22 world positions/rotations into Parallax's calibrated SOMA-30 structure."""
    pos22 = np.asarray(positions_22, dtype=float).copy()
    t_len = len(pos22)
    if t_len < 2:
        raise ValueError("Need >= 2 frames for SMPL retargeting")

    # Normalize floor to y = 0 using the 5th percentile of foot/ankle lowest Y
    foot_min_y = float(
        np.percentile(
            np.minimum(
                np.minimum(pos22[:, 7, 1], pos22[:, 8, 1]),
                np.minimum(pos22[:, 10, 1], pos22[:, 11, 1]),
            ),
            5,
        )
    )
    pos22[:, :, 1] -= foot_min_y

    # Measure actor leg length and scale to canonical SOMA leg length (~0.854 m) for clean R6 proportions
    l_leg_len = float(np.median(np.linalg.norm(pos22[:, 1] - pos22[:, 7], axis=1)))
    r_leg_len = float(np.median(np.linalg.norm(pos22[:, 2] - pos22[:, 8], axis=1)))
    mean_leg = max(0.35, 0.5 * (l_leg_len + r_leg_len))
    norm_scale = float(MB.SOMA_REST_LEG_LENGTH_M / mean_leg)
    if abs(norm_scale - 1.0) > 0.04:
        root0 = pos22[0, 0].copy()
        root0[1] = 0.0
        pos22 = root0[None, None, :] + (pos22 - root0[None, None, :]) * norm_scale

    n_j = len(MB.SOMA_JOINTS)
    pos_soma = np.zeros((t_len, n_j, 3), dtype=float)
    rot_soma = np.zeros((t_len, n_j, 3, 3), dtype=float)
    rot_soma[:] = np.eye(3, dtype=float)

    direct_map = (
        ("Hips", 0),
        ("LeftLeg", 1),
        ("RightLeg", 2),
        ("Spine1", 3),
        ("LeftShin", 4),
        ("RightShin", 5),
        ("Spine2", 6),
        ("LeftFoot", 7),
        ("RightFoot", 8),
        ("Chest", 9),
        ("LeftToeBase", 10),
        ("RightToeBase", 11),
        ("Neck1", 12),
        ("LeftShoulder", 13),
        ("RightShoulder", 14),
        ("Head", 15),
        ("LeftArm", 16),
        ("RightArm", 17),
        ("LeftForeArm", 18),
        ("RightForeArm", 19),
        ("LeftHand", 20),
        ("RightHand", 21),
    )
    for s_name, smpl_i in direct_map:
        si = MB.SOMA_INDEX[s_name]
        pos_soma[:, si] = pos22[:, smpl_i]
        if rotations_22 is not None:
            rot_soma[:, si] = rotations_22[:, smpl_i]

    pos_soma[:, MB.SOMA_INDEX["Neck2"]] = 0.45 * pos22[:, 12] + 0.55 * pos22[:, 15]
    # Approximate eyes using chest forward direction so head look stays valid
    for t in range(t_len):
        sh_vec = pos22[t, 16] - pos22[t, 17]  # +X character-left in SMPL
        up_vec = np.array([0.0, 1.0, 0.0], dtype=float)
        fwd = np.cross(up_vec, sh_vec)
        fn = float(np.linalg.norm(fwd))
        fwd = fwd / fn if fn > 1e-6 else np.array([0.0, 0.0, 1.0], dtype=float)
        sh_u = sh_vec / max(float(np.linalg.norm(sh_vec)), 1e-6)
        hc = pos22[t, 15] + np.array([0.0, 0.05, 0.0]) + fwd * 0.08
        pos_soma[t, MB.SOMA_INDEX["LeftEye"]] = hc + 0.032 * sh_u
        pos_soma[t, MB.SOMA_INDEX["RightEye"]] = hc - 0.032 * sh_u
        pos_soma[t, MB.SOMA_INDEX["Jaw"]] = pos22[t, 15] + fwd * 0.04

        if is_r6_aim:
            # Rigid 1-bone R6 arm retarget: blend bent-arm guard toward forward chest/elbow line so
            # cheek-height boxing hands never flip R6 shoulders overhead, while full-reach strikes aim wrist.
            for sh_smpl, elb_smpl, wr_smpl, arm_s_idx in (
                (16, 18, 20, MB.SOMA_INDEX["LeftHand"]),
                (17, 19, 21, MB.SOMA_INDEX["RightHand"]),
            ):
                p_sh = pos22[t, sh_smpl]
                p_el = pos22[t, elb_smpl]
                p_wr = pos22[t, wr_smpl]
                l_arm = float(np.linalg.norm(p_el - p_sh)) + float(np.linalg.norm(p_wr - p_el))
                reach = float(np.linalg.norm(p_wr - p_sh))
                ext = reach / max(l_arm, 1e-6)
                if ext < 0.80:
                    w_wr = float(np.clip((ext - 0.45) / 0.35, 0.35, 1.0))
                    bent_aim = (1.0 - w_wr) * p_el + w_wr * p_wr + fwd * (0.08 * (1.0 - w_wr))
                    # Re-normalize distance from shoulder to match perceived forward arm direction
                    pos_soma[t, arm_s_idx] = p_sh + (bent_aim - p_sh)

    # Estimate robust foot contact masks from sole height + horizontal speed
    dt = 1.0 / max(fps, 1.0)
    contacts = np.zeros((t_len, 4), dtype=float)
    for side_idx, ankle_i, toe_i in ((0, 7, 10), (2, 8, 11)):
        foot_y = np.minimum(pos22[:, ankle_i, 1], pos22[:, toe_i, 1])
        y_floor = float(np.percentile(foot_y, 8))
        xz = 0.5 * (pos22[:, ankle_i, [0, 2]] + pos22[:, toe_i, [0, 2]])
        sp = np.zeros(t_len, dtype=float)
        if t_len > 1:
            sp[1:] = np.linalg.norm(np.diff(xz, axis=0), axis=1) / dt
            sp[0] = sp[1]
        planted = (foot_y <= y_floor + 0.065) & (sp <= 0.60)
        contacts[:, side_idx] = planted.astype(float)
        contacts[:, side_idx + 1] = planted.astype(float)

    return {
        "schema": 1,
        "fps": int(round(fps)),
        "joint_names": list(MB.SOMA_JOINTS),
        "positions": pos_soma,
        "rotations": rot_soma,
        "root_pos": pos_soma[:, 0].copy(),
        "foot_contacts": contacts,
        "source": source or {"kind": "smpl22_retarget"},
    }


def clamp_r6_arm_sockets(clip: dict[str, Any], rig: dict[str, Any] | None = None, max_detach: float = 0.24) -> int:
    """Clamp R6 Right/Left Arm socket offsets so arms NEVER detach beyond `max_detach` studs."""
    rig = rig or C.load_rig(clip.get("rig", "R6"), root=ROOT)
    if rig.get("rig", "R6").upper() != "R6":
        return 0
    joints = clip.get("joints") or {}
    times = clip.get("times") or []
    n = len(times)
    if n < 1 or "Torso" not in joints:
        return 0
    frames = C.world_frames(clip, rig)
    piv_map = {"Right Arm": np.array([1.0, 0.5, 0.0]), "Left Arm": np.array([-1.0, 0.5, 0.0])}
    top_map = {"Right Arm": np.array([-0.5, 0.5, 0.0, 1.0]), "Left Arm": np.array([0.5, 0.5, 0.0, 1.0])}
    fixed = 0
    for arm in ("Right Arm", "Left Arm"):
        if arm not in joints or len(joints[arm].get("frames", [])) != n:
            continue
        fr_list = joints[arm]["frames"]
        for i in range(n):
            fr_w = frames[i]
            if "Torso" not in fr_w or arm not in fr_w:
                continue
            T = fr_w["Torso"]
            A = fr_w[arm]
            sh_w = (T @ np.append(piv_map[arm], 1.0))[:3]
            top_w = (A @ top_map[arm])[:3]
            diff_w = top_w - sh_w
            dist = float(np.linalg.norm(diff_w))
            if dist > max_detach and dist > 1e-6:
                pull_w = -diff_w * ((dist - max_detach) / dist)
                pull_loc = T[:3, :3].T @ pull_w
                fr_list[i][4] = round(float(fr_list[i][4]) + float(pull_loc[0]), 5)
                fr_list[i][5] = round(float(fr_list[i][5]) + float(pull_loc[1]), 5)
                fr_list[i][6] = round(float(fr_list[i][6]) + float(pull_loc[2]), 5)
                fixed += 1
    return fixed


def clamp_r6_leg_sockets(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    max_detach: float = 0.50,
) -> int:
    """Pull stretched R6 legs inside `max_detach` studs of hip sockets without breaking ground pins."""
    rig = rig or C.load_rig(clip.get("rig", "R6"), root=ROOT)
    if rig.get("rig", "R6").upper() != "R6":
        return 0
    joints = clip.get("joints") or {}
    times = clip.get("times") or []
    n = len(times)
    if n < 1 or "Torso" not in joints:
        return 0
    feet = [f for f in ("Right Leg", "Left Leg") if f in joints and len(joints[f].get("frames", [])) == n]
    if not feet:
        return 0

    ground = C.rest_ground(rig, feet)
    if ground is None:
        ground = -3.0
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    piv_map = {"Right Leg": np.array([0.5, -1.0, 0.0]), "Left Leg": np.array([-0.5, -1.0, 0.0])}
    top_loc = np.array([0.0, 1.0, 0.0, 1.0], dtype=float)
    root_arr = clip.get("root")

    frames = C.world_frames(clip, rig)
    torso_fr = joints["Torso"]["frames"]
    fixed = 0

    # First pass: if a planted leg exceeds max_detach, lower/shift Torso slightly toward planted hip anchor
    # while keeping planted soles pinned at exact world positions.
    for i in range(n):
        fr_w = frames[i]
        T = fr_w["Torso"]
        planted_legs = []
        max_excess_vec = np.zeros(3, dtype=float)
        best_excess = 0.0
        for leg in feet:
            L = fr_w[leg]
            sole_w = (L @ sole_loc)[:3]
            is_pl = float(sole_w[1]) <= float(ground) + C.CONTACT + 0.08
            if not is_pl:
                continue
            planted_legs.append(leg)
            hip_w = (T @ np.append(piv_map[leg], 1.0))[:3]
            top_w = (L @ top_loc)[:3]
            diff = top_w - hip_w  # vector from hip socket to leg top
            dist = float(np.linalg.norm(diff))
            if dist > max_detach and dist > 1e-6:
                ex = dist - max_detach
                if ex > best_excess:
                    best_excess = ex
                    max_excess_vec = diff * (ex / dist)
        if best_excess > 1e-4:
            # Move Torso toward the stretched planted leg's top (keeping bottom of Torso safely above floor)
            R_root = C.quat_mat(root_arr[i][:4]) if (isinstance(root_arr, list) and i < len(root_arr)) else np.eye(3, dtype=float)
            d_torso_loc = R_root.T @ max_excess_vec
            torso_fr[i][4] = round(float(torso_fr[i][4]) + float(d_torso_loc[0]), 5)
            torso_fr[i][5] = round(float(torso_fr[i][5]) + float(d_torso_loc[1]), 5)
            torso_fr[i][6] = round(float(torso_fr[i][6]) + float(d_torso_loc[2]), 5)
            # Counter-compensate planted leg offsets in Torso space so planted soles stay locked on floor
            for leg in planted_legs:
                d_leg_loc = -T[:3, :3].T @ max_excess_vec
                l_fr = joints[leg]["frames"]
                l_fr[i][4] = round(float(l_fr[i][4]) + float(d_leg_loc[0]), 5)
                l_fr[i][5] = round(float(l_fr[i][5]) + float(d_leg_loc[1]), 5)
                l_fr[i][6] = round(float(l_fr[i][6]) + float(d_leg_loc[2]), 5)
            fixed += 1

    # Second pass: only pull UNPLANTED swing legs directly so planted feet NEVER slide in XZ
    frames = C.world_frames(clip, rig)
    for leg in feet:
        fr_list = joints[leg]["frames"]
        for i in range(n):
            fr_w = frames[i]
            T = fr_w["Torso"]
            L = fr_w[leg]
            sole_w = (L @ sole_loc)[:3]
            if float(sole_w[1]) <= float(ground) + C.CONTACT + 0.08:
                continue
            hip_w = (T @ np.append(piv_map[leg], 1.0))[:3]
            top_w = (L @ top_loc)[:3]
            diff = top_w - hip_w
            dist = float(np.linalg.norm(diff))
            if dist > max_detach and dist > 1e-6:
                pull_w = -diff * ((dist - max_detach) / dist)
                sole_y_after = float(sole_w[1]) + float(pull_w[1])
                if sole_y_after < float(ground) + 0.04:
                    pull_w[1] += (float(ground) + 0.04) - sole_y_after
                pull_loc = T[:3, :3].T @ pull_w
                fr_list[i][4] = round(float(fr_list[i][4]) + float(pull_loc[0]), 5)
                fr_list[i][5] = round(float(fr_list[i][5]) + float(pull_loc[1]), 5)
                fr_list[i][6] = round(float(fr_list[i][6]) + float(pull_loc[2]), 5)
                fixed += 1
    return fixed


def resample_clip_fps(clip: dict[str, Any], target_fps: float = 60.0) -> dict[str, Any]:
    """Smoothly SLERP/linear resample a lower-FPS clip (e.g. 30 Hz SMPL) to `target_fps` (60 Hz)."""
    import copy  # noqa: PLC0415

    src_times = np.asarray(clip.get("times") or [], dtype=float)
    n_src = len(src_times)
    cur_fps = float(clip.get("fps") or 30.0)
    if n_src < 2 or abs(cur_fps - target_fps) < 1.0:
        return clip

    dur = float(src_times[-1])
    n_out = max(2, int(round(dur * float(target_fps))) + 1)
    out_times = np.linspace(0.0, dur, n_out)

    def _interp_track(frames: list[list[float]]) -> list[list[float]]:
        res: list[list[float]] = []
        for t in out_times:
            hi = int(np.searchsorted(src_times, t, side="right"))
            if hi <= 0:
                res.append(list(frames[0]))
            elif hi >= n_src:
                res.append(list(frames[-1]))
            else:
                lo = hi - 1
                span = max(float(src_times[hi] - src_times[lo]), 1e-9)
                w = float(np.clip((t - src_times[lo]) / span, 0.0, 1.0))
                fa, fb = frames[lo], frames[hi]
                q = C.slerp(fa[:4], fb[:4], w)
                p = [round(float(fa[k]) * (1.0 - w) + float(fb[k]) * w, 5) for k in range(4, 7)]
                res.append([round(float(v), 6) for v in q] + p)
        return res

    out = copy.deepcopy(clip)
    out["fps"] = float(target_fps)
    out["times"] = [round(float(t), 6) for t in out_times]
    out["duration"] = out["times"][-1]
    for jdata in (out.get("joints") or {}).values():
        fr = jdata.get("frames") or []
        if len(fr) == n_src:
            jdata["frames"] = _interp_track(fr)
    if isinstance(out.get("root"), list) and len(out["root"]) == n_src:
        out["root"] = _interp_track(out["root"])
    return out


def _quat_angle_deg(qa: list[float], qb: list[float]) -> float:
    dot = abs(sum(float(qa[k]) * float(qb[k]) for k in range(4)))
    dot = min(1.0, max(-1.0, dot))
    return math.degrees(2.0 * math.acos(dot))


def despike_clip_rotations(
    clip: dict[str, Any],
    max_core_deg: float = 14.0,
    max_arm_deg: float = 38.0,
    passes: int = 3,
    rig: dict[str, Any] | None = None,
) -> int:
    """Smooth 1-frame quaternion roll flips / jitter spikes via neighbor SLERP while locking planted feet."""
    joints = clip.get("joints") or {}
    n = len(clip.get("times") or [])
    if n < 3:
        return 0
    rig_obj = rig or C.load_rig(clip.get("rig", "R6"), root=ROOT)
    feet = [f for f in C.feet_of(rig_obj) if f in joints and len(joints[f].get("frames", [])) == n]
    ground = C.rest_ground(rig_obj, feet) if feet else None
    pre_frames = C.world_frames(clip, rig_obj) if (feet and ground is not None) else None
    planted_anchors: dict[str, list[np.ndarray | None]] = {}
    planted_world_rot: dict[str, list[np.ndarray | None]] = {}
    if pre_frames and ground is not None:
        for leg in feet:
            sole_loc = np.array([0.0, -rig_obj["sizes"][leg][1] / 2.0, 0.0, 1.0], dtype=float)
            anc: list[np.ndarray | None] = []
            wrot: list[np.ndarray | None] = []
            for i in range(n):
                sw = (pre_frames[i][leg] @ sole_loc)[:3]
                if float(sw[1]) <= float(ground) + C.CONTACT:
                    anc.append(sw)
                    wrot.append(pre_frames[i][leg][:3, :3].copy())
                else:
                    anc.append(None)
                    wrot.append(None)
            planted_anchors[leg] = anc
            planted_world_rot[leg] = wrot

    fixed = 0
    core_joints = {"Torso", "Head", "Right Leg", "Left Leg", "LowerTorso", "UpperTorso"}
    for _ in range(passes):
        for jname, jdata in joints.items():
            fr = jdata.get("frames") or []
            if len(fr) != n:
                continue
            lim = max_core_deg if jname in core_joints else max_arm_deg
            anc_leg = planted_anchors.get(jname)
            new_q = [list(f[:4]) for f in fr]
            # 1-frame isolated spike repair (neighbors return close to each other; genuine multi-frame turns pass untouched)
            for i in range(1, n - 1):
                if anc_leg is not None and anc_leg[i] is not None:
                    continue  # Never disturb planted foot orientation
                d_prev = _quat_angle_deg(fr[i - 1][:4], fr[i][:4])
                d_next = _quat_angle_deg(fr[i][:4], fr[i + 1][:4])
                d_span = _quat_angle_deg(fr[i - 1][:4], fr[i + 1][:4])
                if (d_prev > lim and d_next > lim) and (d_span < max(lim * 1.45, 0.72 * (d_prev + d_next))):
                    new_q[i] = [round(float(x), 6) for x in C.slerp(fr[i - 1][:4], fr[i + 1][:4], 0.5)]
                    fixed += 1
            # 2-frame isolated spike repair
            for i in range(1, n - 2):
                if anc_leg is not None and (anc_leg[i] is not None or anc_leg[i + 1] is not None):
                    continue
                d_in = _quat_angle_deg(new_q[i - 1], new_q[i])
                d_out = _quat_angle_deg(new_q[i + 1], new_q[i + 2])
                d_2span = _quat_angle_deg(new_q[i - 1], new_q[i + 2])
                if (d_in > lim and d_out > lim) and (d_2span < max(lim * 1.45, 0.65 * (d_in + d_out))):
                    new_q[i] = [round(float(x), 6) for x in C.slerp(new_q[i - 1], new_q[i + 2], 1.0 / 3.0)]
                    new_q[i + 1] = [round(float(x), 6) for x in C.slerp(new_q[i - 1], new_q[i + 2], 2.0 / 3.0)]
                    fixed += 1
            for i in range(n):
                fr[i][:4] = new_q[i]

    # Catastrophic single-frame antipodal glitch guard only (never clamps genuine 14-38 deg/f rapid turns)
    hard_cap = 55.0
    for jname, jdata in joints.items():
        fr = jdata.get("frames") or []
        if len(fr) != n:
            continue
        anc_leg = planted_anchors.get(jname)
        for i in range(1, n):
            if anc_leg is not None and anc_leg[i] is not None:
                continue
            ang = _quat_angle_deg(fr[i - 1][:4], fr[i][:4])
            if ang > hard_cap and ang > 1e-6:
                fr[i][:4] = [round(float(x), 6) for x in C.slerp(fr[i - 1][:4], fr[i][:4], hard_cap / ang)]
                fixed += 1

    # Re-pin planted feet exactly onto their pre-despike world orientations & sole coordinates
    if pre_frames and ground is not None and fixed > 0:
        for leg in feet:
            parent = rig_obj["joints"][leg]["parent"]
            fr_list = joints[leg]["frames"]
            post_rot = C.world_frames(clip, rig_obj)
            for i in range(n):
                wrot_i = planted_world_rot[leg][i]
                if wrot_i is not None and parent in post_rot[i]:
                    R_par = post_rot[i][parent][:3, :3]
                    fr_list[i][:4] = [round(float(v), 6) for v in C.mat_quat(R_par.T @ wrot_i)]
        post_pos = C.world_frames(clip, rig_obj)
        for leg in feet:
            parent = rig_obj["joints"][leg]["parent"]
            sole_loc = np.array([0.0, -rig_obj["sizes"][leg][1] / 2.0, 0.0, 1.0], dtype=float)
            fr_list = joints[leg]["frames"]
            for i in range(n):
                anc_i = planted_anchors[leg][i]
                if anc_i is not None and parent in post_pos[i]:
                    cur_s = (post_pos[i][leg] @ sole_loc)[:3]
                    d_w = anc_i - cur_s
                    d_loc = post_pos[i][parent][:3, :3].T @ d_w
                    fr_list[i][4] = round(float(fr_list[i][4]) + float(d_loc[0]), 5)
                    fr_list[i][5] = round(float(fr_list[i][5]) + float(d_loc[1]), 5)
                    fr_list[i][6] = round(float(fr_list[i][6]) + float(d_loc[2]), 5)
    return fixed


def sync_hit_marker_to_peak(clip: dict[str, Any], rig: dict[str, Any] | None = None) -> None:
    """Align ``Hit`` combat markers to the actual fastest effector velocity peak in ``clip``."""
    rig = rig or C.load_rig(clip.get("rig", "R6"), root=ROOT)
    times = clip.get("times") or []
    if len(times) < 4:
        return
    m = C.metrics(clip, rig)
    eff = m.get("effectors") or {}
    fastest = m.get("fastest")
    if not fastest or fastest not in eff:
        return
    has_sword = isinstance(clip.get("sword"), dict) and bool((clip.get("sword") or {}).get("tip"))
    hit_by = "Blade" if has_sword else str(fastest)
    pk_t = round(float(eff[fastest].get("peak_t", times[len(times) // 2])), 4)
    events = [ev for ev in (clip.get("events") or []) if str(ev.get("name", "")).lower() not in ("hit", "activestart", "activeend")]
    fps = max(1.0, float(clip.get("fps") or 60.0))
    events.append({"name": "ActiveStart", "t": round(max(0.0, pk_t - 2.0 / fps), 4)})
    events.append({"name": "Hit", "t": pk_t, "by": hit_by})
    events.append({"name": "ActiveEnd", "t": round(min(float(times[-1]), pk_t + 3.0 / fps), 4)})
    events.sort(key=lambda e: float(e.get("t", 0.0)))
    clip["events"] = events


def _is_acrobatic_or_tumble(positions_22: np.ndarray) -> bool:
    """Return True if SMPL torso tilts beyond +/-56 deg or inverts (rolls, flips, cartwheels)."""
    pos22 = np.asarray(positions_22, dtype=float)
    if len(pos22) < 2:
        return False
    spine = pos22[:, 9] - pos22[:, 0]  # Pelvis -> Chest (Spine3)
    norms = np.maximum(np.linalg.norm(spine, axis=1), 1e-6)
    up_cos = spine[:, 1] / norms
    return float(up_cos.min()) < 0.55


def _vec_unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else np.zeros_like(v)


def _clamp_unit_lateral(d: np.ndarray, min_lat: float, max_lat: float, side_s: float) -> np.ndarray:
    """Soft-clamp signed lateral X component of unit direction `d` without radial (y, z) pole blow-up."""
    u = _vec_unit(d)
    if float(np.linalg.norm(u)) < 1e-6:
        return np.array([0.0, -1.0, 0.0], dtype=float)
    lat = float(side_s * u[0])
    clamped_lat = float(np.clip(lat, min_lat, max_lat))
    if abs(clamped_lat - lat) < 1e-6:
        return u
    nx = side_s * clamped_lat
    rem = math.sqrt(max(0.0, 1.0 - nx * nx))
    yzn = math.hypot(float(u[1]), float(u[2]))
    if yzn > 1e-6:
        uy, uz = float(u[1]) / yzn, float(u[2]) / yzn
    else:
        uy, uz = -1.0, 0.0
    # Smoothly damp polar (y, z) azimuth whip when |u_x| approaches +/-1 (small yzn), preserving u[1] sign
    w_az = _smoothstep(0.05, 0.35, yzn)
    y_fb = 1.0 if float(u[1]) >= 0.0 else -1.0
    by = w_az * uy + (1.0 - w_az) * y_fb
    bz = w_az * uz
    bn = math.hypot(by, bz)
    if bn > 1e-6:
        by /= bn
        bz /= bn
    else:
        by, bz = -1.0, 0.0
    return np.array([nx, rem * by, rem * bz], dtype=float)


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if abs(edge1 - edge0) < 1e-9:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _rot_y_mat(angle_rad: float) -> np.ndarray:
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=float)


def _rot_arc(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Shortest 3x3 rotation matrix aligning unit direction a onto unit direction b."""
    ua = _vec_unit(np.asarray(a, dtype=float))
    ub = _vec_unit(np.asarray(b, dtype=float))
    if float(np.linalg.norm(ua)) < 1e-9 or float(np.linalg.norm(ub)) < 1e-9:
        return np.eye(3, dtype=float)
    v = np.cross(ua, ub)
    s = float(np.linalg.norm(v))
    c = float(np.clip(np.dot(ua, ub), -1.0, 1.0))
    if s < 1e-8:
        if c > 0.0:
            return np.eye(3, dtype=float)
        perp = np.cross(ua, np.array([1.0, 0.0, 0.0]) if abs(ua[0]) < 0.9 else np.array([0.0, 0.0, 1.0]))
        return _rodrigues(_vec_unit(perp) * math.pi)
    ang = math.atan2(s, c)
    return _rodrigues((v / s) * ang)


def _orthonormal_frame(
    primary_vec: np.ndarray,
    primary_is_pos_y: bool,
    sec_vec: np.ndarray,
    sec_is_pos_z: bool,
    prev_R: np.ndarray | None = None,
) -> np.ndarray:
    """Construct a right-handed 3x3 SO(3) frame from primary (+Y/-Y) and secondary (+Z/-Z) pole vectors."""
    pv = _vec_unit(np.asarray(primary_vec, dtype=float))
    if float(np.linalg.norm(pv)) < 1e-6:
        return prev_R.copy() if prev_R is not None else np.eye(3, dtype=float)
    y_col = pv if primary_is_pos_y else -pv

    sv = np.asarray(sec_vec, dtype=float)
    s_perp = sv - float(np.dot(sv, y_col)) * y_col
    if float(np.linalg.norm(s_perp)) < 1e-4 and prev_R is not None:
        prev_s = prev_R[:, 2] if sec_is_pos_z else -prev_R[:, 2]
        s_perp = prev_s - float(np.dot(prev_s, y_col)) * y_col
    if float(np.linalg.norm(s_perp)) < 1e-4:
        ref = np.array([0.0, 0.0, 1.0], dtype=float) if abs(y_col[2]) < 0.85 else np.array([1.0, 0.0, 0.0], dtype=float)
        s_perp = ref - float(np.dot(ref, y_col)) * y_col

    s_u = _vec_unit(s_perp)
    z_col = s_u if sec_is_pos_z else -s_u
    x_col = _vec_unit(np.cross(y_col, z_col))
    if float(np.linalg.norm(x_col)) < 1e-6:
        return prev_R.copy() if prev_R is not None else np.eye(3, dtype=float)
    z_col = _vec_unit(np.cross(x_col, y_col))
    return np.column_stack([x_col, y_col, z_col])


def _align_smpl22_heading_to_neg_z(
    p_ch: np.ndarray,
    R_ch: np.ndarray | None = None,
    is_tumble: bool = False,
    loop: bool = False,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Align entry chest heading to -Z and remove subtle exit yaw drift without flattening intentional turns.

    Operates in Roblox character space (+X right, +Y up, -Z forward).
    """
    p_out = np.asarray(p_ch, dtype=float).copy()
    r_out = np.asarray(R_ch, dtype=float).copy() if R_ch is not None else None
    t_len = len(p_out)
    if t_len < 1:
        return p_out, r_out

    def _chest_fwd_and_up(arr: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        sp = arr[:, 9] - arr[:, 0]
        sp_n = np.maximum(np.linalg.norm(sp, axis=1), 1e-6)
        up_y = sp[:, 1] / sp_n
        r_sh = arr[:, 17] - arr[:, 16]
        r_hp = arr[:, 2] - arr[:, 1]
        r_vec = 0.65 * r_sh + 0.35 * r_hp
        # (+Y) x (+X_right) = -Z_fwd -> fx = right_z, fz = -right_x
        fx = r_vec[:, 2]
        fz = -r_vec[:, 0]
        r_xz = np.hypot(r_vec[:, 0], r_vec[:, 2])
        return up_y, fx, fz, r_xz

    def _rot_vec_world_y(dR: np.ndarray) -> float:
        tr = max(-1.0, min(1.0, 0.5 * (float(np.trace(dR)) - 1.0)))
        th = math.acos(tr)
        if th < 1e-6:
            return 0.0
        if th > math.pi - 1e-4:
            return 0.0
        s2 = 2.0 * math.sin(th)
        wy = (float(dR[0, 2]) - float(dR[2, 0])) / s2
        return th * wy

    up_y, fx, fz, r_xz = _chest_fwd_and_up(p_out)
    r_xz_ref = max(1e-4, float(np.median(r_xz)))
    r_xz_rel = r_xz / r_xz_ref
    upright = [i for i in range(t_len) if up_y[i] >= 0.65 and r_xz_rel[i] > 0.45]
    fx0, fz0 = 0.0, -1.0
    if up_y[0] >= 0.55 and r_xz_rel[0] > 0.35:
        d0x, d0z = float(fx[0] / r_xz[0]), float(fz[0] / r_xz[0])
        if t_len >= 2 and up_y[1] >= 0.55 and r_xz_rel[1] > 0.35:
            d1x, d1z = float(fx[1] / r_xz[1]), float(fz[1] / r_xz[1])
            dyaw01 = abs(math.atan2(d0x * d1z - d0z * d1x, d0x * d1x + d0z * d1z))
            if dyaw01 < math.radians(8.0):
                bx, bz = 0.7 * d0x + 0.3 * d1x, 0.7 * d0z + 0.3 * d1z
                bn = math.hypot(bx, bz)
                if bn > 1e-5:
                    fx0, fz0 = bx / bn, bz / bn
                else:
                    fx0, fz0 = d0x, d0z
            else:
                fx0, fz0 = d0x, d0z
        else:
            fx0, fz0 = d0x, d0z
    elif upright:
        i0 = upright[0]
        fx0, fz0 = float(fx[i0] / r_xz[i0]), float(fz[i0] / r_xz[i0])
    else:
        dx = float(p_out[-1, 0, 0] - p_out[0, 0, 0])
        dz = float(p_out[-1, 0, 2] - p_out[0, 0, 2])
        dn = math.hypot(dx, dz)
        if dn > 0.5:
            fx0, fz0 = dx / dn, dz / dn

    # Rotate around +Y so (fx0, fz0) -> (0, -1): cos_0 = -fz0, sin_0 = fx0
    cos_0, sin_0 = -fz0, fx0
    R_y0 = np.array([[cos_0, 0.0, sin_0], [0.0, 1.0, 0.0], [-sin_0, 0.0, cos_0]], dtype=float)
    piv0 = np.array([p_out[0, 0, 0], 0.0, p_out[0, 0, 2]], dtype=float)
    p_out = piv0[None, None, :] + np.einsum("ab,tjb->tja", R_y0, p_out - piv0[None, None, :])
    if r_out is not None:
        r_out = np.einsum("ab,tjbc->tjac", R_y0, r_out)

    # Step 2: Full-sequence continuous chest yaw tracking (alias-free across inversions) & drift removal
    if t_len >= 4:
        up_y, fx, fz, r_xz = _chest_fwd_and_up(p_out)
        r_xz_rel = r_xz / max(1e-4, float(np.median(r_xz)))
        R_seq: list[np.ndarray] = []
        prev_Rt = np.eye(3, dtype=float)
        for i in range(t_len):
            pi = p_out[i]
            y_ax = _vec_unit(pi[9] - pi[0])
            if float(np.linalg.norm(y_ax)) < 1e-6:
                y_ax = prev_Rt[:, 1]
            x_raw = _vec_unit(0.65 * (pi[17] - pi[16]) + 0.35 * (pi[2] - pi[1]))
            if float(np.linalg.norm(x_raw)) < 1e-6:
                x_raw = prev_Rt[:, 0]
            z_raw = np.cross(x_raw, y_ax)
            if float(np.linalg.norm(z_raw)) < 1e-5:
                z_raw = prev_Rt[:, 2]
            z_ax = _vec_unit(z_raw)
            x_ax = _vec_unit(np.cross(y_ax, z_ax))
            Rt = np.column_stack([x_ax, y_ax, z_ax])
            prev_Rt = Rt
            R_seq.append(Rt)

        yaw_cont = np.zeros(t_len, dtype=float)
        yaw_cont[0] = math.atan2(float(fx[0]), float(-fz[0])) if (up_y[0] >= 0.55 and r_xz_rel[0] > 0.35) else 0.0
        for i in range(1, t_len):
            wy = _rot_vec_world_y(R_seq[i] @ R_seq[i - 1].T)
            # _rot_vec_world_y(R_y(+a)) = +a, whereas atan2(fx, -fz) = -a; integrate -wy for sign consistency.
            yaw_cont[i] = yaw_cont[i - 1] - wy
            if up_y[i] >= 0.70 and r_xz_rel[i] > 0.50:
                yaw_st = math.atan2(float(fx[i]), float(-fz[i]))
                k_br = round((yaw_cont[i] - yaw_st) / (2.0 * math.pi))
                yaw_snap = yaw_st + k_br * (2.0 * math.pi)
                if abs(yaw_snap - yaw_cont[i]) < math.radians(20.0):
                    yaw_cont[i] = yaw_snap

        valid_end = [i for i in range(max(0, t_len - 6), t_len) if up_y[i] >= 0.65 and r_xz_rel[i] > 0.50]
        if valid_end or (up_y[-1] >= 0.55 and r_xz_rel[-1] > 0.35):
            exit_yaw = float(np.median([yaw_cont[i] for i in valid_end])) if valid_end else float(yaw_cont[-1])
            peak_abs_yaw = float(np.max(np.abs(yaw_cont)))
            int_abs_dyaw = float(np.sum(np.abs(np.diff(yaw_cont))))
            if is_tumble:
                should_correct = (
                    (0.03 < abs(exit_yaw) <= math.radians(35.0))
                    and (peak_abs_yaw <= math.radians(45.0))
                    and (int_abs_dyaw <= math.radians(150.0))
                )
            else:
                should_correct = (0.03 < abs(exit_yaw) <= math.radians(32.0)) and (peak_abs_yaw <= math.radians(36.0))
            if should_correct:
                w = np.zeros(t_len, dtype=float)
                if is_tumble:
                    t_frames = [i for i in range(t_len) if up_y[i] < 0.72]
                    if t_frames:
                        s_i = max(0, t_frames[0] - 2)
                        e_i = min(t_len - 1, t_frames[-1] + 8)
                    else:
                        s_i, e_i = 0, t_len - 1
                    for i in range(t_len):
                        if i <= s_i:
                            w[i] = 0.0
                        elif i >= e_i:
                            w[i] = 1.0
                        else:
                            w[i] = _smoothstep(float(s_i), float(e_i), float(i))
                else:
                    for i in range(t_len):
                        w[i] = _smoothstep(0.0, float(max(1, t_len - 1)), float(i))
                for i in range(t_len):
                    if w[i] <= 1e-6:
                        continue
                    R_yi = _rot_y_mat(exit_yaw * float(w[i]))
                    pivi = np.array([p_out[i, 0, 0], 0.0, p_out[i, 0, 2]], dtype=float)
                    p_out[i] = pivi[None, :] + (p_out[i] - pivi[None, :]) @ R_yi.T
                    if r_out is not None:
                        r_out[i] = np.einsum("ab,jbc->jac", R_yi, r_out[i])
    return p_out, r_out


def _enforce_quat_hemisphere_continuity(clip: dict[str, Any]) -> None:
    """Flip consecutive quaternion signs when dot < 0 so SLERP/playback never takes the long arc."""
    for jdata in (clip.get("joints") or {}).values():
        fr = jdata.get("frames") or []
        for i in range(1, len(fr)):
            if sum(float(fr[i - 1][k]) * float(fr[i][k]) for k in range(4)) < 0.0:
                for k in range(4):
                    fr[i][k] = -float(fr[i][k])
    rt = clip.get("root")
    if isinstance(rt, list):
        for i in range(1, len(rt)):
            if sum(float(rt[i - 1][k]) * float(rt[i][k]) for k in range(4)) < 0.0:
                for k in range(4):
                    rt[i][k] = -float(rt[i][k])


def _pin_planted_r6_feet(
    clip: dict[str, Any],
    r6_rig: dict[str, Any],
    smpl_foot_y_src: dict[str, np.ndarray],
    smpl_foot_sp_src: dict[str, np.ndarray],
    tuck_src: np.ndarray,
    ground: float,
    up_pin_min: float = 0.72,
) -> None:
    """Lock planted upright R6 feet onto floor XZ anchors and lift stepping/swinging soles off the floor."""
    joints = clip.get("joints") or {}
    times = clip.get("times") or []
    n_out = len(times)
    if n_out < 3 or "Torso" not in joints:
        return
    wf = C.world_frames(clip, r6_rig)
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    root_arr = clip.get("root")

    t_src = len(tuck_src)
    fy_out: dict[str, np.ndarray] = {}
    sp_out: dict[str, np.ndarray] = {}
    mask_out: dict[str, np.ndarray] = {}
    tuck_out = np.zeros(n_out, dtype=float)
    for k in range(n_out):
        idx_s = min(t_src - 1, max(0, int(round(k * (t_src - 1) / max(1, n_out - 1)))))
        tuck_out[k] = float(tuck_src[idx_s])

    for leg in ("Right Leg", "Left Leg"):
        if leg not in joints or leg not in smpl_foot_y_src:
            continue
        fy_s = smpl_foot_y_src[leg]
        sp_s = smpl_foot_sp_src[leg]
        fy_arr = np.zeros(n_out, dtype=float)
        sp_arr = np.zeros(n_out, dtype=float)
        m_arr = np.zeros(n_out, dtype=bool)
        for k in range(n_out):
            idx_s = min(t_src - 1, max(0, int(round(k * (t_src - 1) / max(1, n_out - 1)))))
            fy_arr[k] = float(fy_s[idx_s])
            sp_arr[k] = float(sp_s[idx_s])
            up_y_k = float(wf[k]["Torso"][1, 1])
            sole_y_k = float((wf[k][leg] @ sole_loc)[1])
            m_arr[k] = (
                up_y_k >= up_pin_min
                and tuck_out[k] < 0.12
                and fy_arr[k] <= 0.16
                and sp_arr[k] <= 0.075
                and sole_y_k <= ground + C.CONTACT + 0.18
            )
        for k in range(1, n_out - 1):
            if m_arr[k - 1] == m_arr[k + 1] and m_arr[k] != m_arr[k - 1]:
                m_arr[k] = m_arr[k - 1]
        # Bridge short micro-unpin gaps (<= 6 frames) between planted runs when foot stays near floor
        k_g = 0
        while k_g < n_out:
            if m_arr[k_g]:
                k_g += 1
                continue
            g_start = k_g
            while k_g < n_out and not m_arr[k_g]:
                k_g += 1
            g_end = k_g - 1
            g_len = g_end - g_start + 1
            if g_start > 0 and k_g < n_out and g_len <= 6:
                can_bridge = all(
                    float(wf[idx]["Torso"][1, 1]) >= up_pin_min
                    and tuck_out[idx] < 0.12
                    and fy_arr[idx] <= 0.26
                    and float((wf[idx][leg] @ sole_loc)[1]) <= ground + C.CONTACT + 0.24
                    for idx in range(g_start, g_end + 1)
                )
                if can_bridge:
                    m_arr[g_start : g_end + 1] = True
        fy_out[leg] = fy_arr
        sp_out[leg] = sp_arr
        mask_out[leg] = m_arr

    # First pass: collect planted spans & adjust root XZ slightly on single-support sprint frames if hip overstretches
    spans_by_leg: dict[str, list[tuple[int, int]]] = {}
    anchors_by_leg: dict[str, dict[int, np.ndarray]] = {}
    for leg, side_s in (("Right Leg", 1.0), ("Left Leg", -1.0)):
        if leg not in mask_out:
            continue
        m_arr = mask_out[leg]
        spans: list[tuple[int, int]] = []
        i = 0
        while i < n_out:
            if m_arr[i]:
                j = i
                while j + 1 < n_out and m_arr[j + 1]:
                    j += 1
                if j - i + 1 >= 2:
                    spans.append((i, j))
                else:
                    m_arr[i] = False
                i = j + 1
            else:
                i += 1
        spans_by_leg[leg] = spans
        anc_map: dict[int, np.ndarray] = {}
        for a, b in spans:
            soles_span = np.array([(wf[k][leg] @ sole_loc)[:3] for k in range(a, b + 1)], dtype=float)
            anc_xz = np.median(soles_span[:, [0, 2]], axis=0)
            anc_w = np.array([float(anc_xz[0]), float(ground), float(anc_xz[1])], dtype=float)
            for k in range(a, b + 1):
                anc_map[k] = anc_w
        anchors_by_leg[leg] = anc_map

    # If single-support planted span stretches hip > 2.34 st, pull root XZ smoothly so hip stays <= 0.36 st
    if isinstance(root_arr, list) and len(root_arr) == n_out:
        root_dxz = np.zeros((n_out, 2), dtype=float)
        for k in range(n_out):
            r_in = k in anchors_by_leg.get("Right Leg", {})
            l_in = k in anchors_by_leg.get("Left Leg", {})
            if r_in ^ l_in:
                leg = "Right Leg" if r_in else "Left Leg"
                side_s = 1.0 if r_in else -1.0
                anc_w = anchors_by_leg[leg][k]
                hip_w = (wf[k]["Torso"] @ np.array([side_s * 0.5, -1.0, 0.0, 1.0]))[:3]
                vec = anc_w - hip_w
                dist = float(np.linalg.norm(vec))
                if dist > 2.32:
                    pull = (dist - 2.32) / dist
                    root_dxz[k, 0] = float(vec[0]) * pull
                    root_dxz[k, 1] = float(vec[2]) * pull
        if float(np.max(np.abs(root_dxz))) > 1e-4:
            if n_out >= 5:
                ker = np.array([0.2, 0.6, 0.2], dtype=float)
                root_dxz[:, 0] = np.convolve(np.pad(root_dxz[:, 0], (1, 1), mode="edge"), ker, mode="valid")
                root_dxz[:, 1] = np.convolve(np.pad(root_dxz[:, 1], (1, 1), mode="edge"), ker, mode="valid")
            for k in range(n_out):
                root_arr[k][4] = round(float(root_arr[k][4]) + float(root_dxz[k, 0]), 5)
                root_arr[k][6] = round(float(root_arr[k][6]) + float(root_dxz[k, 1]), 5)
            wf = C.world_frames(clip, r6_rig)

    # Second pass: pin planted spans and lift any stepping/swinging soles off the floor
    for leg, side_s in (("Right Leg", 1.0), ("Left Leg", -1.0)):
        if leg not in mask_out:
            continue
        leg_fr = joints[leg]["frames"]
        c0p = np.array([side_s * 1.0, -1.0, 0.0], dtype=float)
        c1p = np.array([side_s * 0.5, 1.0, 0.0], dtype=float)
        hip_sock_t = np.array([side_s * 0.5, -1.0, 0.0], dtype=float)

        m_arr = mask_out[leg]
        fy_arr = fy_out[leg]
        spans = spans_by_leg[leg]
        anc_map = anchors_by_leg[leg]

        desired_slides = np.array([[fr[4], fr[5], fr[6]] for fr in leg_fr], dtype=float)
        desired_rots = [C.quat_mat(fr[:4]) for fr in leg_fr]
        blend_w = np.zeros(n_out, dtype=float)

        for a, b in spans:
            anc_w = anc_map[a]
            for k in range(a, b + 1):
                T_w = wf[k]["Torso"]
                R_t = T_w[:3, :3]
                hip_w = (T_w @ np.append(hip_sock_t, 1.0))[:3]
                vec_t = R_t.T @ (anc_w - hip_w)
                dist = float(np.linalg.norm(vec_t))
                if dist < 1e-5:
                    continue
                d_aim = _clamp_unit_lateral(vec_t / dist, 0.02, 0.35, side_s)
                y_col = -d_aim
                orig_fwd = -desired_rots[k][:, 2]
                fwd_tp = orig_fwd - float(np.dot(orig_fwd, y_col)) * y_col
                if float(np.linalg.norm(fwd_tp)) < 0.20:
                    fwd_tp = np.cross(y_col, np.array([1.0, 0.0, 0.0], dtype=float))
                R_l = _orthonormal_frame(d_aim, False, _vec_unit(fwd_tp), False, prev_R=desired_rots[k])
                anc_t = R_t.T @ (anc_w - T_w[:3, 3])
                c_sole = anc_t + R_l @ np.array([0.0, 1.0, 0.0], dtype=float)
                p_need = c_sole - c0p + R_l @ c1p
                leg_top_t = c0p + p_need + R_l @ (np.array([0.0, 1.0, 0.0]) - c1p)
                gap = leg_top_t - hip_sock_t
                gn = float(np.linalg.norm(gap))
                if gn > 0.40:
                    p_need = p_need - gap * ((gn - 0.40) / gn)
                desired_rots[k] = R_l
                desired_slides[k] = p_need
                blend_w[k] = 1.0

        # Smooth 4-frame feather into/out of planted spans so lift-off & touchdown never pop
        for a, b in spans:
            for d_f in range(1, 5):
                ka = a - d_f
                if ka >= 0 and blend_w[ka] < 0.99:
                    w = _smoothstep(5.0, 0.0, float(d_f))
                    if w > blend_w[ka]:
                        blend_w[ka] = w
                        desired_rots[ka] = desired_rots[a]
                        desired_slides[ka] = desired_slides[a]
                kb = b + d_f
                if kb < n_out and blend_w[kb] < 0.99:
                    w = _smoothstep(5.0, 0.0, float(d_f))
                    if w > blend_w[kb]:
                        blend_w[kb] = w
                        desired_rots[kb] = desired_rots[b]
                        desired_slides[kb] = desired_slides[b]

        for k in range(n_out):
            w = float(blend_w[k])
            if w > 1e-4:
                q_orig = leg_fr[k][:4]
                q_des = C.mat_quat(desired_rots[k])
                q_fin = q_des if w >= 0.999 else C.slerp(q_orig, q_des, w)
                p_orig = np.array(leg_fr[k][4:7], dtype=float)
                p_fin = (1.0 - w) * p_orig + w * desired_slides[k]
                leg_fr[k][:4] = [round(float(v), 6) for v in q_fin]
                leg_fr[k][4:7] = [round(float(v), 5) for v in p_fin]

        # Smoothly lift unplanted upright stepping/swinging soles above ground + C.CONTACT so they never scrape
        wf_cur = C.world_frames(clip, r6_rig)
        lift_vals = np.zeros(n_out, dtype=float)
        for k in range(n_out):
            if m_arr[k] or tuck_out[k] >= 0.12:
                continue
            up_y_k = float(wf_cur[k]["Torso"][1, 1])
            if up_y_k < up_pin_min:
                continue
            sole_y_k = float((wf_cur[k][leg] @ sole_loc)[1])
            if sole_y_k <= ground + C.CONTACT + 0.06:
                target_y = float(ground) + C.CONTACT + 0.08 + min(0.22, 0.40 * max(0.0, fy_arr[k] - 0.10))
                lift_vals[k] = max(0.0, target_y - sole_y_k)
        if float(np.max(lift_vals)) > 1e-4:
            if n_out >= 5:
                lker = np.array([0.2, 0.6, 0.2], dtype=float)
                sm_l = np.convolve(np.pad(lift_vals, (1, 1), mode="edge"), lker, mode="valid")
                lift_vals = np.where(m_arr, 0.0, np.maximum(lift_vals, sm_l))
            for k in range(n_out):
                if lift_vals[k] > 1e-4:
                    R_t = wf_cur[k]["Torso"][:3, :3]
                    R_l = C.quat_mat(leg_fr[k][:4])
                    p_cur = np.array(leg_fr[k][4:7], dtype=float)
                    dp_t = R_t.T @ np.array([0.0, float(lift_vals[k]), 0.0], dtype=float)
                    p_new = p_cur + dp_t
                    leg_top_t = c0p + p_new + R_l @ (np.array([0.0, 1.0, 0.0]) - c1p)
                    gap = leg_top_t - hip_sock_t
                    gn = float(np.linalg.norm(gap))
                    if gn > 0.42:
                        p_new = p_new - gap * ((gn - 0.42) / gn)
                    leg_fr[k][4:7] = [round(float(v), 5) for v in p_new]


def _trim_dead_tail(
    clip: dict[str, Any],
    r6_rig: dict[str, Any],
    is_tumble: bool,
    last_roll: int = -1,
) -> None:
    """Trim frozen trailing statue frames using combined angular + linear speed while preserving settle holds."""
    if clip.get("loop"):
        return
    times = clip.get("times") or []
    n_out = len(times)
    if n_out < 24:
        return
    fps = max(1.0, float(clip.get("fps") or 60.0))
    scale_fps = 60.0 / fps
    active_j = [
        j for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
        if (clip.get("joints") or {}).get(j, {}).get("frames")
    ]
    if not active_j:
        return
    wf = C.world_frames(clip, r6_rig)

    dq = np.zeros(n_out, dtype=float)
    dp = np.zeros(n_out, dtype=float)
    for k in range(1, n_out):
        max_a = 0.0
        max_p = 0.0
        for j in active_j:
            jfr = clip["joints"][j]["frames"]
            ang_d = _quat_angle_deg(jfr[k - 1][:4], jfr[k][:4])
            if ang_d > max_a:
                max_a = ang_d
            if j in wf[k] and j in wf[k - 1]:
                dist_p = float(np.linalg.norm(wf[k][j][:3, 3] - wf[k - 1][j][:3, 3]))
                if dist_p > max_p:
                    max_p = dist_p
        dq[k] = max_a
        dp[k] = max_p

    # Idle guard: do not trim low-energy breathing/idle clips
    if float(dq.max()) < 3.0 * scale_fps and float(dp.max()) < 0.08 * scale_fps:
        return

    dq_active_thr = 2.8 * scale_fps
    dp_active_thr = 0.08 * scale_fps
    active_idxs = [k for k in range(1, n_out) if dq[k] >= dq_active_thr or dp[k] >= dp_active_thr]
    last_active = active_idxs[-1] if active_idxs else 0
    if is_tumble and last_roll >= 0:
        last_active = max(last_active, last_roll + 8)

    dq_quiet_thr = 2.4 * scale_fps
    dp_quiet_thr = 0.06 * scale_fps
    quiet_run = 0
    trim_end = n_out
    min_keep = max(18, last_active)
    for k in range(n_out - 1, min_keep - 1, -1):
        if dq[k] < dq_quiet_thr and dp[k] < dp_quiet_thr:
            quiet_run += 1
        else:
            if quiet_run >= 12:
                trim_end = min(n_out, max(18, k + 6))
            break
    else:
        if quiet_run >= 12:
            trim_end = min(n_out, max(18, min_keep + 6))

    if trim_end < n_out:
        clip["times"] = [round(float(t), 6) for t in times[:trim_end]]
        clip["duration"] = clip["times"][-1]
        if clip.get("root"):
            clip["root"] = clip["root"][:trim_end]
        for jdata in (clip.get("joints") or {}).values():
            if isinstance(jdata, dict) and isinstance(jdata.get("frames"), list):
                jdata["frames"] = jdata["frames"][:trim_end]
        dur = float(clip["duration"])
        if clip.get("events"):
            clip["events"] = [ev for ev in clip["events"] if float(ev.get("t", 0.0)) <= dur + 1e-6]


def _retarget_smpl22_r6_direct(
    positions_22: np.ndarray,
    rotations_22: np.ndarray | None = None,
    fps: float = 30.0,
    name: str = "SMPLDirectR6",
    loop: bool = False,
    keep_root_motion: bool = True,
    source: dict[str, Any] | None = None,
    root: str = ROOT,
) -> dict[str, Any]:
    """Twist-controlled, OBB-aware Direct SO(3) SMPL-22 -> R6 retargeter for all categories."""
    pos22 = np.asarray(positions_22, dtype=float).copy()
    t_len = len(pos22)
    if t_len < 2:
        raise ValueError("Need >= 2 frames for SMPL retargeting")
    r6_rig = C.load_rig("R6", root=root or ROOT)
    ground = C.rest_ground(r6_rig, ["Right Leg", "Left Leg"]) or -3.0
    is_tumble = _is_acrobatic_or_tumble(pos22)

    # Measure SMPL human leg length and map meters -> Roblox studs (Y-up, +X right, -Z forward)
    l_leg = float(np.median(np.linalg.norm(pos22[:, 1] - pos22[:, 7], axis=1)))
    r_leg = float(np.median(np.linalg.norm(pos22[:, 2] - pos22[:, 8], axis=1)))
    scale = 2.0 / max(0.35, 0.5 * (l_leg + r_leg))
    p_ch = np.stack([-pos22[..., 0], pos22[..., 1], -pos22[..., 2]], axis=-1) * scale

    R_ch: np.ndarray | None = None
    if rotations_22 is not None:
        r22 = np.asarray(rotations_22, dtype=float)
        if r22.shape[:2] == (t_len, 22) and r22.shape[2:] == (3, 3):
            P = np.diag([-1.0, 1.0, -1.0])
            R_ch = np.einsum("ab,tjbc,cd->tjad", P, r22, P)

    foot_floor = float(np.percentile(np.minimum(p_ch[:, 7, 1], p_ch[:, 8, 1]), 5))
    p_ch[:, :, 1] -= foot_floor

    # Fix 1: -Z entry & exit chest heading alignment (preserves intentional turns, zero added foot slide)
    p_ch, R_ch = _align_smpl22_heading_to_neg_z(p_ch, R_ch, is_tumble=is_tumble, loop=loop)

    # Detect SMPL foot contact masks & normalized foot heights/speeds (studs/frame @60Hz eq)
    smpl_foot_y_src: dict[str, np.ndarray] = {}
    smpl_foot_sp_src: dict[str, np.ndarray] = {}
    sp_scale_60 = min(1.0, 60.0 / max(float(fps), 1.0))
    for leg_name, ankle_i, toe_i in (("Left Leg", 7, 10), ("Right Leg", 8, 11)):
        foot_y = np.minimum(p_ch[:, ankle_i, 1], p_ch[:, toe_i, 1])
        y_fl = float(np.percentile(foot_y, 8))
        fy_rel = foot_y - y_fl
        smpl_foot_y_src[leg_name] = fy_rel
        xz = 0.5 * (p_ch[:, ankle_i, [0, 2]] + p_ch[:, toe_i, [0, 2]])
        sp_f = np.zeros(t_len, dtype=float)
        if t_len > 1:
            sp_f[1:] = np.linalg.norm(np.diff(xz, axis=0), axis=1) / max(1.0, 60.0 / max(float(fps), 1.0))
            sp_f[0] = sp_f[1]
        smpl_foot_sp_src[leg_name] = sp_f

    pelvis0_y = float(np.percentile(p_ch[: min(5, t_len), 0, 1], 50))
    root0_xz = p_ch[0, 0, [0, 2]].copy()

    # Pre-compute Torso frames & orientation/phase-coupled tuck schedule
    R_t_seq: list[np.ndarray] = []
    up_y_seq = np.zeros(t_len, dtype=float)
    ty_seq = np.zeros(t_len, dtype=float)
    prev_R_t = np.eye(3, dtype=float)
    for i in range(t_len):
        pi = p_ch[i]
        y_ax = _vec_unit(pi[9] - pi[0])
        if float(np.linalg.norm(y_ax)) < 1e-6:
            y_ax = prev_R_t[:, 1]
        x_sh = _vec_unit(pi[17] - pi[16])
        x_hp = _vec_unit(pi[2] - pi[1])
        x_raw = _vec_unit(0.65 * x_sh + 0.35 * x_hp)
        if float(np.linalg.norm(x_raw)) < 1e-6:
            x_raw = prev_R_t[:, 0]
        z_raw = np.cross(x_raw, y_ax)
        if float(np.linalg.norm(z_raw)) < 1e-5:
            z_raw = prev_R_t[:, 2]
        z_ax = _vec_unit(z_raw)
        x_ax = _vec_unit(np.cross(y_ax, z_ax))
        R_t = np.column_stack([x_ax, y_ax, z_ax])
        prev_R_t = R_t
        R_t_seq.append(R_t)
        up_y_seq[i] = float(R_t[1, 1])
        ty_seq[i] = float(pi[0, 1] - pelvis0_y)

    orient_tuck = np.zeros(t_len, dtype=float)
    crouch_gate = np.zeros(t_len, dtype=float)
    tuck_seq = np.zeros(t_len, dtype=float)
    if is_tumble:
        for i in range(t_len):
            orient_tuck[i] = _smoothstep(0.90, 0.30, float(up_y_seq[i]))
            crouch_gate[i] = _smoothstep(0.28, 1.15, float(-ty_seq[i]))
            pi = p_ch[i]
            l_ex = []
            for hp_i, kn_i, an_i in ((2, 5, 8), (1, 4, 7)):
                lt = float(np.linalg.norm(pi[kn_i] - pi[hp_i])) + float(np.linalg.norm(pi[an_i] - pi[kn_i]))
                l_ex.append(float(np.linalg.norm(pi[an_i] - pi[hp_i])) / max(lt, 1e-6))
            leg_ext_i = min(l_ex)
            smpl_bend = float(np.clip((0.92 - leg_ext_i) / 0.42, 0.0, 1.0))
            tuck_seq[i] = float(
                np.clip(max(orient_tuck[i], 0.75 * orient_tuck[i] + 0.25 * smpl_bend * max(orient_tuck[i], crouch_gate[i])), 0.0, 1.0)
            )
        if t_len >= 5:
            t_ker = np.array([0.1, 0.2, 0.4, 0.2, 0.1], dtype=float)
            tuck_seq = np.convolve(np.pad(tuck_seq, (2, 2), mode="edge"), t_ker, mode="valid")
        for i in range(t_len):
            if up_y_seq[i] >= 0.92 and crouch_gate[i] < 0.02:
                tuck_seq[i] = 0.0

    joints: dict[str, list[list[float]]] = {
        k: [] for k in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
    }
    root_track: list[list[float]] = []

    prev_R_h: np.ndarray | None = None
    prev_R_a: dict[str, np.ndarray | None] = {"Right Arm": None, "Left Arm": None}
    prev_R_l: dict[str, np.ndarray | None] = {"Right Leg": None, "Left Leg": None}

    hd_tuck_dir = _vec_unit(np.array([0.0, 0.12, -0.993], dtype=float))  # ~83 deg chin-to-chest roll tuck
    torso_half_safe = np.array([0.96, 0.96, 0.48], dtype=float)

    for i in range(t_len):
        pi = p_ch[i]
        R_t = R_t_seq[i]
        up_y = float(up_y_seq[i])
        o_tuck = float(orient_tuck[i])
        tuck_i = float(tuck_seq[i])

        rx = float(pi[0, 0] - root0_xz[0]) if keep_root_motion else 0.0
        rz = float(pi[0, 2] - root0_xz[1]) if keep_root_motion else 0.0
        ty = float(ty_seq[i])
        root_track.append([0.0, 0.0, 0.0, 1.0, round(rx, 5), 0.0, round(rz, 5)])
        joints["Torso"].append([round(float(v), 6) for v in C.mat_quat(R_t)] + [0.0, round(ty, 5), 0.0])

        # Head: 3-DOF frame with chin-to-chest roll tuck, right-ear cross fallback & prev_R_h parallel-transport damping
        hd_raw = R_t.T @ _vec_unit(pi[15] - pi[12])
        if float(np.linalg.norm(hd_raw)) < 1e-6:
            hd_raw = np.array([0.0, 1.0, 0.0], dtype=float)
        if o_tuck > 0.05:
            w_ht = min(1.0, 0.90 * o_tuck)
            hd_loc = _vec_unit((1.0 - w_ht) * hd_raw + w_ht * hd_tuck_dir)
        else:
            hd_loc = hd_raw
        sag_hb = np.cross(np.array([1.0, 0.0, 0.0], dtype=float), hd_loc)
        sag_hbn = float(np.linalg.norm(sag_hb))
        sag_hb_u = (sag_hb / sag_hbn) if sag_hbn > 1e-5 else np.array([0.0, 0.0, 1.0], dtype=float)
        hb_zn = 1.0
        if R_ch is not None:
            hb_z = R_t.T @ R_ch[i, 15, :, 2]
            hb_z_perp = hb_z - float(np.dot(hb_z, hd_loc)) * hd_loc
            hb_zn = float(np.linalg.norm(hb_z_perp))
            h_right = R_t.T @ R_ch[i, 15, :, 0]
            hb_r = np.cross(h_right, hd_loc)
            hb_rn = float(np.linalg.norm(hb_r))
            hb_r_u = (hb_r / hb_rn) if hb_rn > 0.20 else sag_hb_u
            w_hz = _smoothstep(0.55, 0.82, hb_zn)
            hb_z_u = (hb_z_perp / hb_zn) if hb_zn > 1e-4 else hb_r_u
            if float(np.dot(hb_z_u, hb_r_u)) < -0.20 and w_hz < 0.65:
                z_anat = hb_r_u
            else:
                z_blend = w_hz * hb_z_u + (1.0 - w_hz) * hb_r_u
                z_anat = _vec_unit(z_blend) if float(np.linalg.norm(z_blend)) > 1e-4 else hb_r_u
            if o_tuck > 0.10:
                w_ot = 0.85 * o_tuck
                z_anat = _vec_unit((1.0 - w_ot) * z_anat + w_ot * sag_hb_u)
        else:
            z_anat = sag_hb_u
        if prev_R_h is not None:
            prev_hb = prev_R_h[:, 2]
            back_tp_h = prev_hb - float(np.dot(prev_hb, hd_loc)) * hd_loc
            bt_n = float(np.linalg.norm(back_tp_h))
            if bt_n > 1e-4:
                back_tp_u = back_tp_h / bt_n
                if float(np.dot(z_anat, back_tp_u)) < 0.0:
                    head_back = back_tp_u
                else:
                    w_tp = 0.45 if (R_ch is None or hb_zn >= 0.72) else 0.60
                    head_back = _vec_unit(w_tp * back_tp_u + (1.0 - w_tp) * z_anat)
            else:
                head_back = z_anat
        else:
            head_back = z_anat
        R_h_loc = _orthonormal_frame(hd_loc, True, head_back, True, prev_R=prev_R_h)
        prev_R_h = R_h_loc
        p_h = [0.0, round(-0.44 * o_tuck, 5), round(-0.38 * o_tuck, 5)] if o_tuck > 0.05 else [0.0, 0.0, 0.0]
        joints["Head"].append([round(float(v), 6) for v in C.mat_quat(R_h_loc)] + p_h)

        # Arms: 3-DOF elbow-pole twist-controlled frame + chest-guard roll tuck
        for sh_i, el_i, wr_i, jname, side_s in (
            (17, 19, 21, "Right Arm", 1.0),
            (16, 18, 20, "Left Arm", -1.0),
        ):
            v_arm = pi[wr_i] - pi[sh_i]
            l_tot = float(np.linalg.norm(pi[el_i] - pi[sh_i])) + float(np.linalg.norm(pi[wr_i] - pi[el_i]))
            ext = float(np.linalg.norm(v_arm)) / max(l_tot, 1e-6)
            if ext < 0.80:
                w_wr = float(np.clip((ext - 0.40) / 0.40, 0.35, 1.0))
                aim_w = (1.0 - w_wr) * (pi[el_i] - pi[sh_i]) + w_wr * v_arm
            else:
                aim_w = v_arm
            d_raw_a = R_t.T @ _vec_unit(aim_w)
            if float(np.linalg.norm(d_raw_a)) < 1e-6:
                d_raw_a = np.array([0.0, -1.0, 0.0], dtype=float)
            d_loc = d_raw_a.copy()

            if o_tuck > 0.05:
                d_arm_tuck = _vec_unit(np.array([-side_s * 0.22, -0.65, -0.73], dtype=float))
                w_at = _smoothstep(0.05, 0.45, o_tuck)
                d_tucked = _clamp_unit_lateral(_vec_unit((1.0 - w_at) * d_loc + w_at * d_arm_tuck), -0.45, 0.22, side_s)
                d_loc = _vec_unit((1.0 - w_at) * d_loc + w_at * d_tucked)
            else:
                # Upright / aerial: smooth lateral compression only on downward hanging swings (prevents locomotion chicken-wing)
                # while keeping wide lateral/overhead raises smooth & preserving full abduction on aerial tumbles.
                lat = side_s * float(d_loc[0])
                if (not is_tumble) and lat > 0.28 and float(d_loc[1]) < 0.15:
                    k_x = 1.0 - 0.72 * _smoothstep(0.15, -0.25, float(d_loc[1]))
                    d_loc = _vec_unit(np.array([k_x * float(d_loc[0]), float(d_loc[1]), float(d_loc[2])], dtype=float))
                elif lat < -0.18 and float(d_loc[1]) < 0.35 and abs(float(d_loc[2])) < 0.55:
                    in_obb = (
                        _smoothstep(0.35, 0.0, float(d_loc[1]))
                        * _smoothstep(-0.18, -0.55, lat)
                        * _smoothstep(0.55, 0.20, abs(float(d_loc[2])))
                    )
                    d_front = _vec_unit(np.array([0.35 * float(d_loc[0]), float(d_loc[1]), -0.85], dtype=float))
                    d_loc = _vec_unit((1.0 - in_obb) * d_loc + in_obb * d_front)

            y_col = -d_loc
            e_loc = R_t.T @ _vec_unit(pi[el_i] - pi[sh_i])
            e_perp_raw = e_loc - float(np.dot(e_loc, d_raw_a)) * d_raw_a
            e_perp = _rot_arc(d_raw_a, d_loc) @ e_perp_raw
            sag_cross = np.cross(np.array([1.0, 0.0, 0.0], dtype=float), y_col)
            sc_n = float(np.linalg.norm(sag_cross))
            ref_b_raw = prev_R_a[jname][:, 2] if prev_R_a[jname] is not None else np.array([0.0, 0.0, 1.0], dtype=float)
            ref_b = _vec_unit(ref_b_raw - float(np.dot(ref_b_raw, y_col)) * y_col)
            if float(np.linalg.norm(ref_b)) < 1e-4:
                ref_b = np.array([0.0, 0.0, 1.0], dtype=float)
            w_sc = _smoothstep(0.05, 0.35, sc_n)
            sag_u = (sag_cross / sc_n) if sc_n > 1e-6 else ref_b
            sag_back = _vec_unit(w_sc * sag_u + (1.0 - w_sc) * ref_b)
            e_norm = float(np.linalg.norm(e_perp))
            w_elb = _smoothstep(0.06, 0.22, e_norm) * _smoothstep(0.98, 0.90, ext)
            z_anat = _vec_unit((1.0 - w_elb) * sag_back + w_elb * (_vec_unit(e_perp) if w_elb > 0.0 else sag_back))
            if o_tuck > 0.10:
                w_r = 0.65 * o_tuck
                z_anat = _vec_unit((1.0 - w_r) * z_anat + w_r * sag_back)
            if prev_R_a[jname] is not None:
                prev_back = prev_R_a[jname][:, 2]
                back_tp = _vec_unit(prev_back - float(np.dot(prev_back, y_col)) * y_col)
                if float(np.linalg.norm(back_tp)) > 1e-4:
                    if float(np.dot(z_anat, back_tp)) < 0.0:
                        z_des = back_tp
                    else:
                        z_des = _vec_unit(0.55 * back_tp + 0.45 * z_anat)
                else:
                    z_des = z_anat
            else:
                z_des = z_anat
            R_a_loc = _orthonormal_frame(d_loc, False, z_des, True, prev_R=prev_R_a[jname])
            prev_R_a[jname] = R_a_loc

            bend = float(np.clip((0.90 - ext) / 0.45, 0.0, 1.0)) if ext < 0.90 else 0.0
            if is_tumble:
                arm_tuck = max(o_tuck, 0.5 * bend * float(crouch_gate[i]))
                p_tuck_a = np.array([-side_s * 0.24, -0.32, -0.24], dtype=float)
                p_up_a = np.array([-side_s * 0.14 * bend * 0.35, 0.12 * bend * 0.35, -0.22 * bend * 0.35], dtype=float)
                p_a = (1.0 - arm_tuck) * p_up_a + arm_tuck * p_tuck_a
            else:
                bend_up = float(np.clip((0.95 - ext) / 0.45, 0.0, 1.0)) * 0.55
                p_a = np.array([-side_s * 0.14 * bend_up, 0.12 * bend_up, -0.24 * bend_up], dtype=float)
            joints[jname].append([round(float(v), 6) for v in C.mat_quat(R_a_loc)] + [round(float(p_a[ax]), 5) for ax in range(3)])

        # Legs: 3-DOF knee-pole twist-controlled frame + OBB-safe ball-tuck & c0/c1 corner-pivot compensation
        for hp_i, kn_i, an_i, jname, side_s in (
            (2, 5, 8, "Right Leg", 1.0),
            (1, 4, 7, "Left Leg", -1.0),
        ):
            v_knee = _vec_unit(pi[kn_i] - pi[hp_i])
            v_ankle = _vec_unit(pi[an_i] - pi[hp_i])
            l_leg_tot = float(np.linalg.norm(pi[kn_i] - pi[hp_i])) + float(np.linalg.norm(pi[an_i] - pi[kn_i]))
            leg_ext = float(np.linalg.norm(pi[an_i] - pi[hp_i])) / max(l_leg_tot, 1e-6)

            if is_tumble and tuck_i > 0.02:
                d_raw_l = R_t.T @ _vec_unit(0.65 * v_knee + 0.35 * v_ankle)
                if float(np.linalg.norm(d_raw_l)) < 1e-6:
                    d_raw_l = np.array([0.0, -1.0, 0.0], dtype=float)
                d_tuck = _vec_unit(np.array([side_s * 0.04, -0.84, 0.54], dtype=float))
                w_dt = min(1.0, 0.88 * o_tuck + 0.35 * tuck_i * (1.0 - o_tuck))
                d_loc = _vec_unit((1.0 - w_dt) * d_raw_l + w_dt * d_tuck)
                d_loc = _clamp_unit_lateral(d_loc, 0.02, 0.12, side_s)
            else:
                d_raw_l = R_t.T @ _vec_unit(0.85 * v_ankle + 0.15 * v_knee)
                if float(np.linalg.norm(d_raw_l)) < 1e-6:
                    d_raw_l = np.array([0.0, -1.0, 0.0], dtype=float)
                d_loc = _clamp_unit_lateral(d_raw_l, 0.02, 0.24, side_s)

            y_col = -d_loc
            k_loc = R_t.T @ v_knee
            k_perp_raw = k_loc - float(np.dot(k_loc, d_raw_l)) * d_raw_l
            k_perp = _rot_arc(d_raw_l, d_loc) @ k_perp_raw
            sag_cross_l = np.cross(y_col, np.array([1.0, 0.0, 0.0], dtype=float))
            sc_nl = float(np.linalg.norm(sag_cross_l))
            ref_f_raw = -prev_R_l[jname][:, 2] if prev_R_l[jname] is not None else np.array([0.0, 0.0, -1.0], dtype=float)
            ref_f = _vec_unit(ref_f_raw - float(np.dot(ref_f_raw, y_col)) * y_col)
            if float(np.linalg.norm(ref_f)) < 1e-4:
                ref_f = np.array([0.0, 0.0, -1.0], dtype=float)
            w_scl = _smoothstep(0.05, 0.35, sc_nl)
            sag_ul = (sag_cross_l / sc_nl) if sc_nl > 1e-6 else ref_f
            sag_fwd = _vec_unit(w_scl * sag_ul + (1.0 - w_scl) * ref_f)
            k_norm = float(np.linalg.norm(k_perp))
            w_knee = _smoothstep(0.06, 0.22, k_norm) if (k_norm > 1e-6 and float(np.dot(k_perp / k_norm, sag_fwd)) > -0.15) else 0.0
            fwd_anat = _vec_unit((1.0 - w_knee) * sag_fwd + w_knee * (_vec_unit(k_perp) if w_knee > 0.0 else sag_fwd))
            if o_tuck > 0.10:
                w_rk = 0.70 * o_tuck
                fwd_anat = _vec_unit((1.0 - w_rk) * fwd_anat + w_rk * sag_fwd)
            if prev_R_l[jname] is not None:
                prev_fwd = -prev_R_l[jname][:, 2]
                fwd_tp = _vec_unit(prev_fwd - float(np.dot(prev_fwd, y_col)) * y_col)
                if float(np.linalg.norm(fwd_tp)) > 1e-4:
                    if float(np.dot(fwd_anat, fwd_tp)) < 0.0:
                        fwd_des = fwd_tp
                    else:
                        fwd_des = _vec_unit(0.55 * fwd_tp + 0.45 * fwd_anat)
                else:
                    fwd_des = fwd_anat
            else:
                fwd_des = fwd_anat
            R_l_loc = _orthonormal_frame(d_loc, False, fwd_des, False, prev_R=prev_R_l[jname])
            prev_R_l[jname] = R_l_loc

            c0p = np.array([side_s * 1.0, -1.0, 0.0], dtype=float)
            c1p = np.array([side_s * 0.5, 1.0, 0.0], dtype=float)
            c_hinge = c0p - R_l_loc @ c1p
            # Corner-pivot compensation keeping leg top centered on hip socket [+-0.5, -1, 0]
            hip_sock = np.array([side_s * 0.5, -1.0, 0.0], dtype=float)
            p_top_0 = c0p + R_l_loc @ np.array([-side_s * 0.5, 0.0, 0.0], dtype=float)
            gap_t = hip_sock - p_top_0
            gn = float(np.linalg.norm(gap_t))
            if gn > 0.42:
                gap_t = gap_t * (0.42 / gn)

            if is_tumble and tuck_i > 0.02:
                c_tuck = np.array([side_s * 0.52, -1.16, -0.28], dtype=float)
                c_des = (1.0 - tuck_i) * (c_hinge + gap_t) + tuck_i * c_tuck
                p_l = c_des - c0p + R_l_loc @ c1p
                # Analytic Torso-OBB clearance push so legs never clip Torso during ball-tuck
                push_dir = _vec_unit(np.array([0.0, -0.45, -0.893], dtype=float))
                for _ in range(3):
                    c_cur = c0p + p_l - R_l_loc @ c1p
                    hit = False
                    for ys in (-0.85, -0.45, 0.0, 0.45, 0.85):
                        pt = c_cur + ys * R_l_loc[:, 1]
                        if abs(pt[0]) < torso_half_safe[0] and abs(pt[1]) < torso_half_safe[1] and abs(pt[2]) < torso_half_safe[2]:
                            hit = True
                            break
                    if not hit:
                        break
                    p_l = p_l + 0.06 * push_dir
                c_cur = c0p + p_l - R_l_loc @ c1p
                if side_s * c_cur[0] < 0.51:
                    p_l[0] += side_s * (0.51 - side_s * c_cur[0])
                # Keep raw leg hip-top center within dodgeroll & E2E limit (< 0.68 st from hip anchor)
                leg_top_center = c0p + p_l + R_l_loc @ np.array([-side_s * 0.5, 0.0, 0.0], dtype=float)
                hip_err = leg_top_center - hip_sock
                hip_dist = float(np.linalg.norm(hip_err))
                if hip_dist > 0.62:
                    p_l = p_l - hip_err * ((hip_dist - 0.62) / hip_dist)
                c_cur = c0p + p_l - R_l_loc @ c1p
                if side_s * c_cur[0] < 0.51:
                    p_l[0] += side_s * (0.51 - side_s * c_cur[0])
            else:
                # Subtle upright knee-lift slide on high-knee swings + corner-pivot lock
                knee_up = float(np.clip((0.86 - leg_ext) / 0.40, 0.0, 1.0)) * 0.14
                p_l = gap_t + np.array([0.0, knee_up, -0.6 * knee_up], dtype=float)
                c_cur = c0p + p_l - R_l_loc @ c1p
                if side_s * c_cur[0] < 0.51:
                    p_l[0] += side_s * (0.51 - side_s * c_cur[0])
            joints[jname].append([round(float(v), 6) for v in C.mat_quat(R_l_loc)] + [round(float(p_l[ax]), 5) for ax in range(3)])

    times = [round(i / float(fps), 6) for i in range(t_len)]
    clip: dict[str, Any] = {
        "schema": 1,
        "name": name,
        "rig": "R6",
        "fps": float(fps),
        "duration": times[-1],
        "loop": bool(loop),
        "priority": "Action",
        "joints": {k: {"frames": v} for k, v in joints.items()},
        "times": times,
        "root": root_track,
        "events": [],
        "source": {
            "kind": "smpl22_full3d_r6" if is_tumble else "smpl22_direct_r6",
            "full3d_tumble": bool(is_tumble),
            "retarget": "smpl22",
            "upstream": source or {"kind": "smpl22"},
        },
    }

    if float(fps) < 55.0:
        clip = resample_clip_fps(clip, 60.0)
    _enforce_quat_hemisphere_continuity(clip)
    despike_clip_rotations(
        clip,
        max_core_deg=20.0 if is_tumble else 14.0,
        max_arm_deg=42.0 if is_tumble else 38.0,
        rig=r6_rig,
    )

    # Smooth Motor6D limb & head tuck slides to eliminate slide jitter (sjit)
    slide_ker = np.array([0.25, 0.5, 0.25], dtype=float)
    for jname in ("Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        jfr = (clip["joints"].get(jname) or {}).get("frames") or []
        if len(jfr) >= 5:
            arr = np.array([[fr[4], fr[5], fr[6]] for fr in jfr], dtype=float)
            for ax_i in range(3):
                sm_p = np.convolve(np.pad(arr[:, ax_i], (1, 1), mode="edge"), slide_ker, mode="valid")
                for idx_k in range(len(jfr)):
                    jfr[idx_k][4 + ax_i] = round(float(sm_p[idx_k]), 5)

    # Fix 4B: Continuous smoothstep Torso/shoulder capsule floor-roll solver + upright foot grounding
    wf = C.world_frames(clip, r6_rig)
    t_fr = clip["joints"]["Torso"]["frames"]
    n_out = len(wf)
    upper_parts = [p for p in ("Torso", "Head", "Right Arm", "Left Arm") if p in wf[0]]
    leg_parts = [p for p in ("Right Leg", "Left Leg") if p in wf[0]]
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)

    leg_min_y = np.array(
        [min(float((wf[k][lp] @ sole_loc)[1]) for lp in leg_parts) if leg_parts else float(ground) for k in range(n_out)],
        dtype=float,
    )
    upper_min_y = np.array(
        [min(C.lowest(r6_rig, p, wf[k][p]) for p in upper_parts) if upper_parts else float(ground) for k in range(n_out)],
        dtype=float,
    )
    all_min_y = np.minimum(leg_min_y, upper_min_y)

    smpl_foot_y = np.minimum(np.minimum(p_ch[:, 7, 1], p_ch[:, 8, 1]), np.minimum(p_ch[:, 10, 1], p_ch[:, 11, 1])).astype(float)
    up_src = np.interp(np.arange(t_len), np.linspace(0.0, t_len - 1, n_out), np.array([float(wf[k]["Torso"][1, 1]) for k in range(n_out)]))
    upright_mask = up_src >= 0.72
    if int(upright_mask.sum()) >= 2:
        foot_floor_rel = float(np.percentile(smpl_foot_y[upright_mask], 10))
    else:
        foot_floor_rel = float(np.percentile(smpl_foot_y, 5))
    smpl_foot_y_rel = smpl_foot_y - foot_floor_rel
    upper_smpl_idx = (3, 6, 9, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21)
    smpl_upper_y_rel = p_ch[:, upper_smpl_idx, 1].min(axis=1).astype(float) - foot_floor_rel
    min_smpl_foot = np.interp(np.linspace(0.0, t_len - 1, n_out), np.arange(t_len), smpl_foot_y_rel)
    min_smpl_upper = np.interp(np.linspace(0.0, t_len - 1, n_out), np.arange(t_len), smpl_upper_y_rel)
    is_floor_roll = bool(is_tumble and (float(ty_seq.max()) - float(ty_seq[0])) < 0.32)

    dy_corr = np.zeros(n_out, dtype=float)
    for k in range(n_out):
        up_k = float(wf[k]["Torso"][1, 1])
        w_foot = _smoothstep(0.55, 0.12, float(min_smpl_foot[k])) * _smoothstep(-0.05, 0.45, up_k)
        if is_floor_roll:
            # Non-aerial floor rolls never hover upright: keep entry/exit crouch & recovery grounded cleanly
            w_foot = max(w_foot, _smoothstep(0.55, 0.82, up_k))
        w_inv = _smoothstep(0.72, 0.25, up_k)
        w_roll = w_inv if is_floor_roll else _smoothstep(0.68, 0.14, float(min_smpl_upper[k])) * w_inv
        d_foot = max(float(ground) - float(leg_min_y[k]), (float(ground) - 0.015) - float(upper_min_y[k]))
        d_roll = max(float(ground) - float(upper_min_y[k]), (float(ground) - 0.015) - float(leg_min_y[k]))
        w_sum = w_foot + w_roll
        if w_sum > 1e-6:
            w_tot = min(1.0, w_sum)
            dy_corr[k] = w_tot * ((w_foot * d_foot + w_roll * d_roll) / w_sum)

    if n_out >= 9:
        g_ker = np.array([1.0, 6.0, 15.0, 20.0, 15.0, 6.0, 1.0], dtype=float) / 64.0
        sm = np.convolve(np.pad(dy_corr, (3, 3), mode="edge"), g_ker, mode="valid")
        sm = np.convolve(np.pad(sm, (3, 3), mode="edge"), g_ker, mode="valid")
        dy_corr = sm
    elif n_out >= 5:
        ker = np.array([0.2, 0.6, 0.2], dtype=float)
        dy_corr = np.convolve(np.pad(dy_corr, (1, 1), mode="edge"), ker, mode="valid")

    for k in range(n_out):
        if float(all_min_y[k]) + float(dy_corr[k]) < float(ground) - 0.015:
            dy_corr[k] = (float(ground) - 0.015) - float(all_min_y[k])
        t_fr[k][5] = round(float(t_fr[k][5]) + float(dy_corr[k]), 5)

    # Planted-foot pinning on upright stance phases & swing-leg sole clearance
    up_pin_min = 0.55 if not is_tumble else 0.72
    _pin_planted_r6_feet(clip, r6_rig, smpl_foot_y_src, smpl_foot_sp_src, tuck_seq, float(ground), up_pin_min=up_pin_min)
    despike_clip_rotations(
        clip,
        max_core_deg=18.0 if is_tumble else 14.0,
        max_arm_deg=38.0,
        rig=r6_rig,
    )

    # Fix 5: Combined angular + linear dead-tail trimmer on non-looping clips
    wf_post = C.world_frames(clip, r6_rig)
    roll_frames = [k for k in range(n_out) if float(wf_post[k]["Torso"][1, 1]) < 0.72]
    last_roll = roll_frames[-1] if roll_frames else -1
    _trim_dead_tail(clip, r6_rig, is_tumble=is_tumble, last_roll=last_roll)
    n_out = len(clip["times"])
    t_arr = clip["times"]

    # Socket guard before loop feathering & final floor clamp
    clamp_r6_arm_sockets(clip, r6_rig, max_detach=0.46 if is_tumble else 0.24)
    if not is_tumble:
        clamp_r6_leg_sockets(clip, r6_rig, max_detach=0.44)

    # Seamless loop feathering BEFORE upright step-lift pass & final floor non-penetration clamp
    # so loop=True never introduces post-pin foot slide or floor penetration.
    if loop and n_out >= 8:
        feather = min(4, n_out // 4)
        for jname, jdata in clip["joints"].items():
            fr = jdata.get("frames") or []
            if len(fr) != n_out:
                continue
            for idx_b in range(feather):
                k = n_out - feather + idx_b
                w = (idx_b + 1) / float(feather)
                q_s = C.slerp(fr[k][:4], fr[0][:4], w)
                p_s = [(1.0 - w) * float(fr[k][4 + a]) + w * float(fr[0][4 + a]) for a in range(3)]
                fr[k][:4] = [round(float(x), 6) for x in q_s]
                fr[k][4:7] = [round(float(x), 5) for x in p_s]

    # Upright step-lift pass: if any unplanted upright transition/step frame slides > 0.085 st/f on floor,
    # lift that leg's sole slightly above ground + C.CONTACT so stepping transitions never register as skating.
    # Always verify the opposite foot remains planted on the floor so both feet never hover simultaneously.
    wf_fin = C.world_frames(clip, r6_rig)
    soles_by_leg = {
        leg_n: np.array([(wf_fin[k][leg_n] @ sole_loc)[:3] for k in range(n_out)], dtype=float)
        for leg_n in ("Right Leg", "Left Leg")
        if leg_n in clip["joints"]
    }
    lifted_by_pass: set[int] = set()
    for leg, side_s in (("Right Leg", 1.0), ("Left Leg", -1.0)):
        if leg not in clip["joints"]:
            continue
        leg_fr = clip["joints"][leg]["frames"]
        c0p = np.array([side_s * 1.0, -1.0, 0.0], dtype=float)
        c1p = np.array([side_s * 0.5, 1.0, 0.0], dtype=float)
        hip_sock_t = np.array([side_s * 0.5, -1.0, 0.0], dtype=float)
        soles = soles_by_leg[leg]
        on_fl = soles[:, 1] <= float(ground) + C.CONTACT + 0.015
        for k in range(1, n_out):
            if on_fl[k - 1] and on_fl[k]:
                step_xz = math.hypot(float(soles[k, 0] - soles[k - 1, 0]), float(soles[k, 2] - soles[k - 1, 2]))
                if step_xz > 0.085 and float(wf_fin[k]["Torso"][1, 1]) >= up_pin_min:
                    prev_step = math.hypot(float(soles[k - 1, 0] - soles[max(0, k - 2), 0]), float(soles[k - 1, 2] - soles[max(0, k - 2), 2])) if k >= 2 else step_xz
                    lift_idx = k if (k == n_out - 1 or prev_step <= 0.04) else k - 1
                    if loop and lift_idx == n_out - 1:
                        lift_idx = k - 1
                    if lift_idx in lifted_by_pass:
                        continue
                    R_t = wf_fin[lift_idx]["Torso"][:3, :3]
                    R_l = C.quat_mat(leg_fr[lift_idx][:4])
                    need_y = (float(ground) + C.CONTACT + 0.04) - float(soles[lift_idx, 1])
                    if need_y > 1e-4:
                        p_old = np.array(leg_fr[lift_idx][4:7], dtype=float)
                        p_new = p_old + R_t.T @ np.array([0.0, need_y, 0.0], dtype=float)
                        leg_top_t = c0p + p_new + R_l @ (np.array([0.0, 1.0, 0.0]) - c1p)
                        gap = leg_top_t - hip_sock_t
                        gn = float(np.linalg.norm(gap))
                        max_g = 0.44 if not is_tumble else 0.50
                        if gn > max_g:
                            p_new = p_new - gap * ((gn - max_g) / gn)
                        leg_fr[lift_idx][4:7] = [round(float(v), 5) for v in p_new]
                        dp_w = R_t @ (p_new - p_old)
                        soles[lift_idx] += dp_w
                        on_fl[lift_idx] = float(soles[lift_idx, 1]) <= float(ground) + C.CONTACT + 0.015
                        if not on_fl[lift_idx]:
                            lifted_by_pass.add(lift_idx)

    # Strict final floor non-penetration clamp across all frames (after sockets & loop feathering)
    wf_post = C.world_frames(clip, r6_rig)
    t_fr = clip["joints"]["Torso"]["frames"]
    for k in range(n_out):
        l_y = min(float((wf_post[k][lp] @ sole_loc)[1]) for lp in leg_parts) if leg_parts else float(ground)
        u_y = min(C.lowest(r6_rig, p, wf_post[k][p]) for p in upper_parts) if upper_parts else float(ground)
        m_y = min(l_y, u_y)
        if m_y < float(ground) - 0.015:
            t_fr[k][5] = round(float(t_fr[k][5]) + (float(ground) - 0.015 - m_y), 5)
        elif is_floor_roll and float(wf_post[k]["Torso"][1, 1]) >= 0.88 and m_y > float(ground) + 0.14:
            # Ground clearly floating upright entry/recovery frames (>0.14 st off floor) without slamming mid-stride steps
            kp = max(0, k - 1)
            kn = min(n_out - 1, k + 1)
            xz_step = max(
                (max(
                    math.hypot(float((wf_post[k][lp] @ sole_loc)[0] - (wf_post[kp][lp] @ sole_loc)[0]), float((wf_post[k][lp] @ sole_loc)[2] - (wf_post[kp][lp] @ sole_loc)[2])),
                    math.hypot(float((wf_post[kn][lp] @ sole_loc)[0] - (wf_post[k][lp] @ sole_loc)[0]), float((wf_post[kn][lp] @ sole_loc)[2] - (wf_post[k][lp] @ sole_loc)[2])),
                ) for lp in leg_parts),
                default=0.0,
            )
            if xz_step < 0.08 or k <= 2 or k >= n_out - 3:
                t_fr[k][5] = round(float(t_fr[k][5]) + (float(ground) - m_y), 5)
    if loop and n_out >= 2:
        for jdata in clip["joints"].values():
            fr = jdata.get("frames") or []
            if len(fr) == n_out:
                fr[-1] = list(fr[0])
    wf_post = C.world_frames(clip, r6_rig)

    _enforce_quat_hemisphere_continuity(clip)

    # Declare intentional roll slides when C.metrics detects a floor slide on or adjacent (<=2f) to a roll frame
    if is_tumble:
        m_raw = C.metrics(clip, r6_rig)
        modes = (m_raw.get("feet") or {}).get("modes") or {}
        slides: list[dict[str, Any]] = []
        for leg in ("Right Leg", "Left Leg"):
            for span in modes.get(leg, ()):
                if span.get("mode") != "slide":
                    continue
                s_f = max(0, int(span.get("from", 0)))
                e_f = min(n_out - 1, int(span.get("to", 0)))
                if e_f <= s_f or t_arr[e_f] <= t_arr[s_f]:
                    continue
                if any(float(wf_post[k]["Torso"][1, 1]) < 0.72 for k in range(max(0, s_f - 2), min(n_out, e_f + 3))):
                    slides.append({"foot": leg, "from": round(float(t_arr[s_f]), 4), "to": round(float(t_arr[e_f]), 4), "kind": "roll"})
        if slides:
            clip["slides"] = slides

    return clip


def _retarget_smpl22_r6_full3d(
    positions_22: np.ndarray,
    fps: float = 30.0,
    name: str = "SMPLFull3DR6",
    loop: bool = False,
    source: dict[str, Any] | None = None,
    root: str = ".",
    rotations_22: np.ndarray | None = None,
    keep_root_motion: bool = True,
) -> dict[str, Any]:
    """Backward-compatible wrapper around the upgraded Direct R6 retargeter."""
    return _retarget_smpl22_r6_direct(
        positions_22=positions_22,
        rotations_22=rotations_22,
        fps=fps,
        name=name,
        loop=loop,
        keep_root_motion=keep_root_motion,
        source=source,
        root=root,
    )


def retarget_smpl_to_clip(
    motion_data: dict[str, Any],
    rig: str = "R6",
    fps: float = 30.0,
    name: str = "SMPLClip",
    loop: bool = False,
    keep_root_motion: bool = True,
    backend: str = "auto",
    root: str = ROOT,
) -> dict[str, Any]:
    """Retarget loaded SMPL motion dict onto Parallax R6 or R15 `.clip.json`."""
    base_root = root or ROOT
    pos22_in = np.asarray(motion_data["positions_22"], dtype=float)
    if pos22_in.ndim < 2 or pos22_in.shape[0] < 2:
        raise ValueError("Need >= 2 frames for SMPL retargeting")
    use_fps = float(motion_data.get("fps", fps))
    rig_u = str(rig or "R6").upper()
    if rig_u == "R6":
        return _retarget_smpl22_r6_direct(
            motion_data["positions_22"],
            rotations_22=motion_data.get("rotations_22"),
            fps=use_fps,
            name=name,
            loop=loop,
            keep_root_motion=keep_root_motion,
            source=motion_data.get("source"),
            root=base_root,
        )

    # R15 path: align SMPL heading to -Z (Roblox forward) before SOMA conversion
    pos22 = np.asarray(motion_data["positions_22"], dtype=float)
    rot22 = motion_data.get("rotations_22")
    p_ch = np.stack([-pos22[..., 0], pos22[..., 1], -pos22[..., 2]], axis=-1)
    r_ch = None
    if rot22 is not None:
        P = np.diag([-1.0, 1.0, -1.0])
        r_ch = np.einsum("ab,tjbc,cd->tjad", P, np.asarray(rot22, dtype=float), P)
    p_ch, r_ch = _align_smpl22_heading_to_neg_z(p_ch, r_ch, is_tumble=_is_acrobatic_or_tumble(pos22), loop=loop)
    pos_aligned = np.stack([-p_ch[..., 0], p_ch[..., 1], -p_ch[..., 2]], axis=-1)
    rot_aligned = np.einsum("ab,tjbc,cd->tjad", np.diag([-1.0, 1.0, -1.0]), r_ch, np.diag([-1.0, 1.0, -1.0])) if r_ch is not None else None

    soma_seq = smpl22_to_soma30_sequence(
        pos_aligned,
        rotations_22=rot_aligned,
        fps=use_fps,
        source=motion_data.get("source"),
        is_r6_aim=False,
    )
    clip = MB.soma_to_r15_clip(
        soma_seq,
        name=name,
        loop=loop,
        keep_root_motion=keep_root_motion,
        root=base_root,
    )
    if use_fps < 55.0:
        clip = resample_clip_fps(clip, 60.0)
    clip["source"] = {
        **(clip.get("source") or {}),
        "retarget": "smpl22",
        "upstream": motion_data.get("source", {"kind": "smpl22"}),
    }
    return clip


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--help" in args or "-h" in args or "--out" not in args:
        print(__doc__)
        return 0 if ("--help" in args or "-h" in args) else 2

    in_path = args[0]
    out_path = args[args.index("--out") + 1]
    rig = args[args.index("--rig") + 1] if "--rig" in args else "R6"
    fps = float(args[args.index("--fps") + 1]) if "--fps" in args else 30.0
    name = args[args.index("--name") + 1] if "--name" in args else os.path.splitext(os.path.basename(out_path))[0].replace(".clip", "")
    backend = "cpu" if "--cpu" in args else "auto"
    loop = "--loop" in args

    motion = load_smpl_motion(in_path)
    clip = retarget_smpl_to_clip(motion, rig=rig, fps=fps, name=name, loop=loop, backend=backend)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(clip, fh, indent=1)
    print(json.dumps({
        "schema": 1,
        "status": "pass",
        "out": out_path,
        "rig": clip.get("rig", rig),
        "frames": len(clip.get("times") or []),
        "retarget": "smpl22",
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
