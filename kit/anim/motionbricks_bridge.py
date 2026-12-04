"""motionbricks_bridge.py — NVIDIA MotionBricks (SOMA 30-joint) bridge and canonical retargeters.

Connects NVIDIA MotionBricks (``NVlabs/motionbricks`` / Hugging Face ``nvidia/MotionBricks``,
Apache-2.0 software + NVIDIA Open Model Agreement weights) to Parallax's unified rig/IK stack:
- Enforces the exact SOMA (``NovaSkeleton30``) 30-joint hierarchy and ONNX tensor contract
  (``global_root_values [N,8,5]``, ``local_root_values [N,8,4]``, ``local_poses [N,8,267]``,
  ``allowed_pred_num_tokens [N,11]`` -> ``pred_global_motions [N,64,366]``, ``pred_num_tokens``).
- Provides ``MotionBricksONNXRunner`` for real local ONNX inference (FP32 / mixed FP16 via
  ``onnxruntime``) with boundary-frame stripping (18..58 valid frames at 30 Hz), endpoint
  continuity smoothing, and segment chaining.
- Provides a Tier 0 offline SOMA synthesizer (``synthesize_soma_inbetween``) when ONNX weights
  are not downloaded yet.
- Retargets SOMA 30-joint motion cleanly onto:
  * **R6 (canonical)**: ``assets/rigs/R6_IK.blend`` controller layer (``Body``, ``Head.001``,
    ``Arm.R/L``, ``Foot.R/L`` with SoftIK floor pinning) via ``ik_solver.solve_r6_blend``
    (or calibrated Tier 0 ``ik_solver.solve_r6_softik_cpu``).
  * **R15**: ``kit/anim/rigs/r15.json`` via ``ik_solver.solve_two_bone_ik`` with pole vectors
    and ``foot_floor_y`` contact pinning.
  * **Custom / creature rigs**: multi-link chains via ``ik_solver.solve_fabrik``.

CLI:
    python kit/anim/motionbricks_bridge.py check
    python kit/anim/motionbricks_bridge.py retarget <in.json|npz> --rig R6|R15 --out <clip.json>
    python kit/anim/motionbricks_bridge.py inbetween <spec.json> --rig R6|R15 --out <clip.json>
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
import ik_solver as IK  # noqa: E402
import rig_schema as RS  # noqa: E402


def _rig_root(root: str | None, rig_name: str = "R6") -> str:
    base = root or ROOT
    return base if os.path.isfile(C.rig_path(rig_name, base)) else ROOT


def _blend_root(root: str | None) -> str:
    base = root or ROOT
    return base if os.path.isfile(os.path.join(base, "assets", "rigs", "R6_IK.blend")) else ROOT

try:  # optional at import time; checked by check_environment()
    import onnxruntime as ort
except ImportError:  # pragma: no cover
    ort = None

try:  # optional GPU availability probe
    import torch
except ImportError:  # pragma: no cover
    torch = None

# ---------------------------------------------------------------------------
# Official SOMA (NovaSkeleton30) Model Contract
# ---------------------------------------------------------------------------

SOMA_FPS = 30
SOMA_FRAMES_PER_TOKEN = 4
SOMA_CONTEXT_FRAMES = 4
SOMA_TARGET_CAPACITY = 4
SOMA_MIN_TOKENS = 6
SOMA_MAX_TOKENS = 16
SOMA_BOUNDARY_FRAMES = 3
SOMA_MAX_VALID_FRAMES = SOMA_MAX_TOKENS * SOMA_FRAMES_PER_TOKEN - 2 * SOMA_BOUNDARY_FRAMES  # 58
SOMA_FEATURE_DIM_IN = 267
SOMA_FEATURE_DIM_OUT = 366

SOMA_JOINTS: tuple[str, ...] = (
    "Hips",
    "Spine1",
    "Spine2",
    "Chest",
    "Neck1",
    "Neck2",
    "Head",
    "Jaw",
    "LeftEye",
    "RightEye",
    "LeftShoulder",
    "LeftArm",
    "LeftForeArm",
    "LeftHand",
    "LeftHandThumbEnd",
    "LeftHandMiddleEnd",
    "RightShoulder",
    "RightArm",
    "RightForeArm",
    "RightHand",
    "RightHandThumbEnd",
    "RightHandMiddleEnd",
    "LeftLeg",
    "LeftShin",
    "LeftFoot",
    "LeftToeBase",
    "RightLeg",
    "RightShin",
    "RightFoot",
    "RightToeBase",
)

SOMA_INDEX: dict[str, int] = {name: i for i, name in enumerate(SOMA_JOINTS)}

SOMA_PARENTS: tuple[int, ...] = (
    -1,  # 0  Hips
    0,   # 1  Spine1
    1,   # 2  Spine2
    2,   # 3  Chest
    3,   # 4  Neck1
    4,   # 5  Neck2
    5,   # 6  Head
    6,   # 7  Jaw
    6,   # 8  LeftEye
    6,   # 9  RightEye
    3,   # 10 LeftShoulder
    10,  # 11 LeftArm
    11,  # 12 LeftForeArm
    12,  # 13 LeftHand
    13,  # 14 LeftHandThumbEnd
    13,  # 15 LeftHandMiddleEnd
    3,   # 16 RightShoulder
    16,  # 17 RightArm
    17,  # 18 RightForeArm
    18,  # 19 RightHand
    19,  # 20 RightHandThumbEnd
    19,  # 21 RightHandMiddleEnd
    0,   # 22 LeftLeg
    22,  # 23 LeftShin
    23,  # 24 LeftFoot
    24,  # 25 LeftToeBase
    0,   # 26 RightLeg
    26,  # 27 RightShin
    27,  # 28 RightFoot
    29 if False else 28,  # 29 RightToeBase -> RightFoot
)

SOMA_FOOT_CONTACT_JOINTS: tuple[str, ...] = (
    "LeftFoot",
    "LeftToeBase",
    "RightFoot",
    "RightToeBase",
)
SOMA_HEADING_JOINTS: tuple[str, str] = ("RightLeg", "LeftLeg")

# Rest positions relative to Hips in meters (Y-up, +Z forward, +X character-left),
# from official nvidia/MotionBricks SOMA skeleton/joints.npy.
SOMA_REST_LOCAL_POS_M = np.array(
    [
        [0.0, 0.0, 0.0],
        [-0.00014, 0.05004, -0.00054],
        [-0.00014, 0.12129, -0.00084],
        [-0.00014, 0.19679, -0.00900],
        [-0.00195, 0.45990, -0.01453],
        [-0.00195, 0.53700, 0.00850],
        [-0.00195, 0.59829, 0.02803],
        [-0.00193, 0.60304, 0.05898],
        [0.03011, 0.65209, 0.10390],
        [-0.03418, 0.65191, 0.10362],
        [0.01608, 0.42916, 0.04214],
        [0.16528, 0.42916, -0.01288],
        [0.45267, 0.42916, -0.01291],
        [0.72361, 0.42916, -0.01288],
        [0.84630, 0.39696, 0.03545],
        [0.91373, 0.42603, -0.01322],
        [-0.01394, 0.42859, 0.04315],
        [-0.16431, 0.42859, -0.01231],
        [-0.45168, 0.42859, -0.01234],
        [-0.72301, 0.42859, -0.01231],
        [-0.84566, 0.39648, 0.03573],
        [-0.91302, 0.42553, -0.01263],
        [0.10043, -0.08435, 0.02596],
        [0.10043, -0.51656, 0.01793],
        [0.10043, -0.93811, -0.01689],
        [0.10043, -0.98871, 0.11543],
        [-0.10047, -0.08295, 0.02620],
        [-0.10047, -0.51657, 0.01815],
        [-0.10047, -0.93775, -0.01664],
        [-0.10047, -0.98854, 0.11621],
    ],
    dtype=float,
)

# Floor is at y=0; at rest Hips stands ~0.9887 m high.
SOMA_REST_HIPS_HEIGHT_M = float(-min(SOMA_REST_LOCAL_POS_M[25, 1], SOMA_REST_LOCAL_POS_M[29, 1]))
SOMA_REST_LEG_LENGTH_M = float(abs(SOMA_REST_LOCAL_POS_M[24, 1] - SOMA_REST_LOCAL_POS_M[22, 1]))  # ~0.854 m
# Calibrated scale converting SOMA human leg length (~0.90m ankle-to-hip) -> ~2.0 studs on R6/R15
SOMA_TO_ROBLOX_SCALE = 2.0 / 0.905

# Parent-relative rest bone offsets in meters
SOMA_BONE_OFFSETS_M = np.zeros_like(SOMA_REST_LOCAL_POS_M)
for _j, _p in enumerate(SOMA_PARENTS):
    if _p >= 0:
        SOMA_BONE_OFFSETS_M[_j] = SOMA_REST_LOCAL_POS_M[_j] - SOMA_REST_LOCAL_POS_M[_p]

# Proper 180-deg Y rotation mapping SOMA (+X left, +Y up, +Z fwd) <-> Roblox char (+X right, +Y up, -Z fwd)
P_SOMA_TO_CHAR = np.diag([-1.0, 1.0, -1.0])


# ---------------------------------------------------------------------------
# Math & Coordinate Helpers
# ---------------------------------------------------------------------------

def _unit(v: np.ndarray | list[float]) -> np.ndarray:
    a = np.asarray(v, dtype=float)
    n = float(np.linalg.norm(a))
    return a / n if n > 1e-9 else np.zeros_like(a)


def _rot_x(deg: float) -> np.ndarray:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=float)


def _rot_y(deg: float) -> np.ndarray:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=float)


def _rot_z(deg: float) -> np.ndarray:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=float)


def _rot_axis(axis: np.ndarray | list[float], deg: float) -> np.ndarray:
    ax = _unit(axis)
    if float(np.linalg.norm(ax)) < 1e-9:
        return np.eye(3, dtype=float)
    a = math.radians(deg)
    x, y, z = ax
    c, s, t = math.cos(a), math.sin(a), 1.0 - math.cos(a)
    return np.array(
        [
            [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
            [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
            [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
        ],
        dtype=float,
    )


def rot6d_to_matrix(v6: np.ndarray) -> np.ndarray:
    """Decode SOMA 6D rotation [x_raw(3), y_raw(3)] matching ``kernels._rotation_from_6d``."""
    arr = np.asarray(v6, dtype=float)
    lead_shape = arr.shape[:-1]
    v = arr.reshape(-1, 6)
    x = v[:, :3]
    x_norm = np.linalg.norm(x, axis=-1, keepdims=True)
    x_axis = np.where(x_norm > 1e-8, x / np.maximum(x_norm, 1e-8), np.array([1.0, 0.0, 0.0]))
    y_raw = v[:, 3:6]
    z = np.cross(x_axis, y_raw)
    z_norm = np.linalg.norm(z, axis=-1, keepdims=True)
    z_axis = np.where(z_norm > 1e-8, z / np.maximum(z_norm, 1e-8), np.array([0.0, 0.0, 1.0]))
    y_axis = np.cross(z_axis, x_axis)
    return np.stack([x_axis, y_axis, z_axis], axis=-1).reshape(*lead_shape, 3, 3)


def matrix_to_rot6d(R: np.ndarray) -> np.ndarray:
    """Encode 3x3 rotation matrix -> SOMA 6D rotation [col0(3), col1(3)]."""
    mat = np.asarray(R, dtype=float)
    return np.concatenate([mat[..., :, 0], mat[..., :, 1]], axis=-1)


def heading_from_hip_positions(right_leg: np.ndarray, left_leg: np.ndarray) -> float:
    """Mirror ``kernels._heading_from_hip_positions`` in SOMA space (+Y up, +Z fwd)."""
    across = np.array([right_leg[0] - left_leg[0], 0.0, right_leg[2] - left_leg[2]], dtype=float)
    length = float(np.linalg.norm(across))
    if length <= 1e-6:
        return 0.0
    across /= length
    fwd = np.cross(np.array([0.0, 1.0, 0.0], dtype=float), across)
    return float(math.atan2(fwd[0], fwd[2]))


def soma_pos_to_stage(p_m: np.ndarray, scale: float = SOMA_TO_ROBLOX_SCALE) -> np.ndarray:
    """Convert SOMA meters (+X left, +Y up, +Z fwd) -> stage studs (+X right, +Y up, +Z fwd)."""
    p = np.asarray(p_m, dtype=float)
    out = p * float(scale)
    out[..., 0] = -out[..., 0]
    return out


def soma_pos_to_char(p_m: np.ndarray, scale: float = SOMA_TO_ROBLOX_SCALE) -> np.ndarray:
    """Convert SOMA meters (+X left, +Y up, +Z fwd) -> Roblox char studs (+X right, +Y up, -Z fwd)."""
    p = np.asarray(p_m, dtype=float)
    out = p * float(scale)
    out[..., 0] = -out[..., 0]
    out[..., 2] = -out[..., 2]
    return out


def soma_rot_to_char(R_soma: np.ndarray) -> np.ndarray:
    """Convert SOMA 3x3 rotation(s) -> Roblox character space via proper rotation diag(-1, 1, -1)."""
    return P_SOMA_TO_CHAR @ np.asarray(R_soma, dtype=float) @ P_SOMA_TO_CHAR


# ---------------------------------------------------------------------------
# Environment Probe & ONNX Runtime Backend
# ---------------------------------------------------------------------------

def find_soma_onnx(root: str = ROOT) -> str | None:
    """Locate MotionBricks SOMA ONNX file if installed locally."""
    env = os.environ.get("PARALLAX_MOTIONBRICKS_ONNX")
    if env and os.path.isfile(env):
        return env
    base = root or ROOT
    home_cache = os.path.join(os.path.expanduser("~"), ".cache", "parallax", "motionbricks")
    candidates = [
        os.path.join(base, "assets", "onnx", "soma", "mmm_v6_soma_fp32.onnx"),
        os.path.join(base, "assets", "onnx", "soma", "mmm_v6_soma_fp16.onnx"),
        os.path.join(base, "kit", "anim", "onnx", "soma", "mmm_v6_soma_fp32.onnx"),
        os.path.join(home_cache, "mmm_v6_soma_fp32.onnx"),
        os.path.join(home_cache, "mmm_v6_soma_fp16.onnx"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def check_environment(root: str = ROOT) -> dict[str, Any]:
    """Report ONNX Runtime, CUDA, and SOMA ONNX model readiness."""
    providers = list(ort.get_available_providers()) if ort is not None else []
    cuda_available = bool(torch is not None and torch.cuda.is_available())
    model_path = find_soma_onnx(root=root or ROOT)
    return {
        "schema": 1,
        "onnxruntime_available": ort is not None,
        "providers": providers,
        "cuda_available": cuda_available,
        "gpu_name": torch.cuda.get_device_name(0) if cuda_available else None,
        "model_path": model_path,
        "ready": bool(ort is not None and model_path is not None),
        "tier0_fallback": "synthesize_soma_inbetween",
        "license": {
            "software": "Apache-2.0 (NVlabs/motionbricks)",
            "weights": "NVIDIA Open Model Agreement (nvidia/MotionBricks)",
        },
        "install_hint": (
            "Place mmm_v6_soma_fp32.onnx under ~/.cache/parallax/motionbricks/ "
            "or set PARALLAX_MOTIONBRICKS_ONNX=<path>"
        ),
    }


def _pad_pose_token(poses_pos: np.ndarray, poses_rot: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """Pad [K, 30, ...] (1 <= K <= 4) up to [4, 30, ...] by repeating the last pose."""
    k = len(poses_pos)
    if not 1 <= k <= SOMA_TARGET_CAPACITY:
        raise ValueError(f"Expected 1..{SOMA_TARGET_CAPACITY} poses per token, got {k}")
    out_p = np.zeros((SOMA_TARGET_CAPACITY, len(SOMA_JOINTS), 3), dtype=np.float32)
    out_r = np.zeros((SOMA_TARGET_CAPACITY, len(SOMA_JOINTS), 3, 3), dtype=np.float32)
    for i in range(SOMA_TARGET_CAPACITY):
        src = min(i, k - 1)
        out_p[i] = poses_pos[src]
        out_r[i] = poses_rot[src]
    return out_p, out_r, k


class MotionBricksONNXRunner:
    """CPU/CUDA ONNX Runtime runner conforming to NVlabs/motionbricks ``soma_n1.json``."""

    def __init__(self, model_path: str | None = None, session: Any = None, root: str = ROOT) -> None:
        self.model_path = model_path or find_soma_onnx(root=root or ROOT)
        self._session = session

    @property
    def session(self) -> Any:
        if self._session is not None:
            return self._session
        if ort is None:
            raise RuntimeError("onnxruntime is not installed")
        if not self.model_path or not os.path.isfile(self.model_path):
            raise FileNotFoundError(
                "SOMA ONNX weights not found; set PARALLAX_MOTIONBRICKS_ONNX or use tier-0 fallback"
            )
        providers = []
        avail = ort.get_available_providers()
        if "CUDAExecutionProvider" in avail:
            providers.append("CUDAExecutionProvider")
        providers.append("CPUExecutionProvider")
        self._session = ort.InferenceSession(self.model_path, providers=providers)
        return self._session

    @staticmethod
    def build_inputs(
        context_pos: np.ndarray,
        context_rot: np.ndarray,
        target_pos: np.ndarray,
        target_rot: np.ndarray,
        allowed_tokens: tuple[int, ...] | list[int] | None = None,
        desired_heading: tuple[float, float] = (0.0, 1.0),
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        """Encode 4 context poses + 1..4 target poses into the 7 SOMA ONNX input tensors."""
        ctx_p, ctx_r, _ = _pad_pose_token(np.asarray(context_pos, float), np.asarray(context_rot, float))
        tgt_p, tgt_r, n_tgt = _pad_pose_token(np.asarray(target_pos, float), np.asarray(target_rot, float))

        world_p = np.concatenate([ctx_p, tgt_p], axis=0)  # [8, 30, 3]
        world_r = np.concatenate([ctx_r, tgt_r], axis=0)  # [8, 30, 3, 3]

        last_ctx = SOMA_CONTEXT_FRAMES - 1
        hips_last = world_p[last_ctx, 0]
        r_leg_i = SOMA_INDEX["RightLeg"]
        l_leg_i = SOMA_INDEX["LeftLeg"]
        cur_ang = heading_from_hip_positions(world_p[last_ctx, r_leg_i], world_p[last_ctx, l_leg_i])
        des_ang = math.atan2(float(desired_heading[0]), float(desired_heading[1]))
        align_p = np.array([hips_last[0], 0.0, hips_last[2]], dtype=float)
        align_y_deg = math.degrees(cur_ang - des_ang)
        R_align = _rot_y(align_y_deg)
        R_align_inv = R_align.T

        def aligned_pos(p: np.ndarray) -> np.ndarray:
            return (p - align_p) @ R_align_inv.T

        global_root = np.zeros((1, 8, 5), dtype=np.float32)
        local_root = np.zeros((1, 8, 4), dtype=np.float32)
        local_poses = np.zeros((1, 8, SOMA_FEATURE_DIM_IN), dtype=np.float32)

        n_j = len(SOMA_JOINTS)
        for f in range(8):
            nxt = f if f == SOMA_CONTEXT_FRAMES - 1 else min(f + 1, 7)
            cur_hips = aligned_pos(world_p[f, 0])
            nxt_hips = aligned_pos(world_p[nxt, 0])
            cur_rl = aligned_pos(world_p[f, r_leg_i])
            cur_ll = aligned_pos(world_p[f, l_leg_i])
            nxt_rl = aligned_pos(world_p[nxt, r_leg_i])
            nxt_ll = aligned_pos(world_p[nxt, l_leg_i])

            h_cur = heading_from_hip_positions(cur_rl, cur_ll)
            h_nxt = heading_from_hip_positions(nxt_rl, nxt_ll)
            dh = math.atan2(math.sin(h_nxt - h_cur), math.cos(h_nxt - h_cur))

            global_root[0, f] = [cur_hips[0], cur_hips[1], cur_hips[2], math.cos(h_cur), math.sin(h_cur)]
            local_root[0, f] = [
                dh * SOMA_FPS,
                (nxt_hips[0] - cur_hips[0]) * SOMA_FPS,
                (nxt_hips[2] - cur_hips[2]) * SOMA_FPS,
                cur_hips[1],
            ]

            root_ground = np.array([cur_hips[0], 0.0, cur_hips[2]], dtype=float)
            pos_al = aligned_pos(world_p[f])  # [30, 3]
            local_poses[0, f, : 3 * (n_j - 1)] = (pos_al[1:] - root_ground).reshape(-1)
            rot_al = R_align_inv @ world_r[f]  # [30, 3, 3]
            local_poses[0, f, 3 * (n_j - 1) :] = matrix_to_rot6d(rot_al).reshape(-1)

        has_flag = np.array([[1, 1, 1, 1] + [1 if i < n_tgt else 0 for i in range(4)]], dtype=np.int32)
        tokens = tuple(allowed_tokens) if allowed_tokens else tuple(range(SOMA_MIN_TOKENS, SOMA_MAX_TOKENS + 1))
        allowed = np.zeros((1, SOMA_MAX_TOKENS - SOMA_MIN_TOKENS + 1), dtype=np.int32)
        for tok in tokens:
            if SOMA_MIN_TOKENS <= int(tok) <= SOMA_MAX_TOKENS:
                allowed[0, int(tok) - SOMA_MIN_TOKENS] = 1
        if int(allowed.sum()) == 0:
            raise ValueError("allowed_tokens must include at least one integer in 6..16")

        tensors = {
            "global_root_values": global_root,
            "has_global_root_values": has_flag.copy(),
            "local_root_values": local_root,
            "has_local_root_values": has_flag.copy(),
            "local_poses": local_poses,
            "has_local_poses": has_flag.copy(),
            "allowed_pred_num_tokens": allowed,
        }
        alignment = {"p": align_p, "R": R_align}
        return tensors, alignment

    @staticmethod
    def decode_outputs(
        pred_global_motions: np.ndarray,
        pred_num_tokens: np.ndarray | int,
        alignment: dict[str, np.ndarray] | None = None,
    ) -> dict[str, Any]:
        """Decode ``pred_global_motions [1, 64, 366]`` -> SOMA sequence dict (boundary trimmed)."""
        motions = np.asarray(pred_global_motions, dtype=float)
        if motions.ndim == 3:
            motions = motions[0]
        tokens = int(np.asarray(pred_num_tokens).reshape(-1)[0])
        raw_count = max(0, min(tokens * SOMA_FRAMES_PER_TOKEN, motions.shape[0]))
        valid_count = max(0, raw_count - 2 * SOMA_BOUNDARY_FRAMES)
        if valid_count == 0:
            raise ValueError(f"Invalid pred_num_tokens={tokens}: yields 0 valid frames")

        n_j = len(SOMA_JOINTS)
        pos_off = 5
        rot_off = pos_off + 3 * (n_j - 1)  # 92
        contact_off = motions.shape[1] - 4  # 362

        sl = motions[SOMA_BOUNDARY_FRAMES : SOMA_BOUNDARY_FRAMES + valid_count]
        hips_aligned = sl[:, 0:3]
        rot6d = sl[:, rot_off : rot_off + 6 * n_j].reshape(valid_count, n_j, 6)
        rots_aligned = rot6d_to_matrix(rot6d)
        contacts = np.clip(sl[:, contact_off : contact_off + 4], 0.0, 1.0)

        align_p = alignment["p"] if alignment else np.zeros(3, dtype=float)
        align_R = alignment["R"] if alignment else np.eye(3, dtype=float)

        world_rot = align_R @ rots_aligned
        pred_rel = sl[:, pos_off : rot_off].reshape(valid_count, n_j - 1, 3)
        if float(np.linalg.norm(pred_rel)) > 1e-4:
            root_ground = np.stack([hips_aligned[:, 0], np.zeros(valid_count, dtype=float), hips_aligned[:, 2]], axis=1)
            pos_al = np.zeros((valid_count, n_j, 3), dtype=float)
            pos_al[:, 0] = hips_aligned
            pos_al[:, 1:] = pred_rel + root_ground[:, None, :]
            world_pos = pos_al @ align_R.T + align_p
        else:
            world_pos = np.zeros((valid_count, n_j, 3), dtype=float)
            world_pos[:, 0] = hips_aligned @ align_R.T + align_p

            # Forward kinematics fallback when pred_rel is absent (e.g. minimal mock tensors)
            for j in range(1, n_j):
                p = SOMA_PARENTS[j]
                world_pos[:, j] = world_pos[:, p] + np.einsum("tij,j->ti", world_rot[:, p], SOMA_BONE_OFFSETS_M[j])

        headings = np.array(
            [
                heading_from_hip_positions(
                    world_pos[t, SOMA_INDEX["RightLeg"]],
                    world_pos[t, SOMA_INDEX["LeftLeg"]],
                )
                for t in range(valid_count)
            ],
            dtype=float,
        )
        return {
            "schema": 1,
            "fps": SOMA_FPS,
            "joint_names": list(SOMA_JOINTS),
            "positions": world_pos,
            "rotations": world_rot,
            "root_pos": world_pos[:, 0].copy(),
            "root_heading": headings,
            "foot_contacts": contacts,
            "num_tokens": tokens,
            "source": {"kind": "motionbricks_onnx"},
        }

    def infer_segment(
        self,
        context_pos: np.ndarray,
        context_rot: np.ndarray,
        target_pos: np.ndarray,
        target_rot: np.ndarray,
        allowed_tokens: tuple[int, ...] | list[int] | None = None,
    ) -> dict[str, Any]:
        """Run one SOMA ONNX in-betweening inference call."""
        inputs, align = self.build_inputs(
            context_pos, context_rot, target_pos, target_rot, allowed_tokens=allowed_tokens
        )
        outputs = self.session.run(["pred_global_motions", "pred_num_tokens"], inputs)
        return self.decode_outputs(outputs[0], outputs[1], alignment=align)

    def chain_segments(
        self,
        initial_context_pos: np.ndarray,
        initial_context_rot: np.ndarray,
        targets: list[tuple[np.ndarray, np.ndarray]],
        allowed_tokens: tuple[int, ...] | list[int] | None = None,
    ) -> dict[str, Any]:
        """Chain multiple target waypoints by feeding trailing 4 frames forward as context."""
        ctx_p, ctx_r = np.asarray(initial_context_pos, float), np.asarray(initial_context_rot, float)
        pos_parts, rot_parts, con_parts = [], [], []
        for tgt_p, tgt_r in targets:
            seg = self.infer_segment(ctx_p, ctx_r, tgt_p, tgt_r, allowed_tokens=allowed_tokens)
            pos_parts.append(seg["positions"])
            rot_parts.append(seg["rotations"])
            con_parts.append(seg["foot_contacts"])
            tail = min(SOMA_CONTEXT_FRAMES, len(seg["positions"]))
            ctx_p = seg["positions"][-tail:]
            ctx_r = seg["rotations"][-tail:]

        all_pos = np.concatenate(pos_parts, axis=0)
        all_rot = np.concatenate(rot_parts, axis=0)
        all_con = np.concatenate(con_parts, axis=0)
        return {
            "schema": 1,
            "fps": SOMA_FPS,
            "joint_names": list(SOMA_JOINTS),
            "positions": all_pos,
            "rotations": all_rot,
            "root_pos": all_pos[:, 0].copy(),
            "root_heading": np.array(
                [
                    heading_from_hip_positions(all_pos[t, SOMA_INDEX["RightLeg"]], all_pos[t, SOMA_INDEX["LeftLeg"]])
                    for t in range(len(all_pos))
                ],
                dtype=float,
            ),
            "foot_contacts": all_con,
            "source": {"kind": "motionbricks_onnx_chained", "segments": len(targets)},
        }


# ---------------------------------------------------------------------------
# Tier 0 / Offline SOMA Sequence Synthesizer & File Loader
# ---------------------------------------------------------------------------

def _fk_soma_frame(local_rots: dict[str, np.ndarray], hips_pos: np.ndarray, hips_rot: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Forward kinematics for one SOMA 30-joint frame in meters."""
    n_j = len(SOMA_JOINTS)
    pos = np.zeros((n_j, 3), dtype=float)
    rot = np.zeros((n_j, 3, 3), dtype=float)
    pos[0] = hips_pos
    rot[0] = hips_rot
    for j in range(1, n_j):
        p = SOMA_PARENTS[j]
        R_loc = local_rots.get(SOMA_JOINTS[j], np.eye(3, dtype=float))
        rot[j] = rot[p] @ R_loc
        pos[j] = pos[p] + rot[p] @ SOMA_BONE_OFFSETS_M[j]
    return pos, rot


def _soma_pose_from_angles(
    *,
    hips_pos: np.ndarray | None = None,
    pelvis_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
    spine_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
    head_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
    r_arm_pitch: float = 0.0,
    r_arm_abduct: float = 10.0,
    r_elbow: float = 15.0,
    l_arm_pitch: float = 0.0,
    l_arm_abduct: float = 10.0,
    l_elbow: float = 15.0,
    r_hip_pitch: float = 0.0,
    r_hip_out: float = 0.0,
    r_knee: float = 4.0,
    r_ankle: float = 0.0,
    l_hip_pitch: float = 0.0,
    l_hip_out: float = 0.0,
    l_knee: float = 4.0,
    l_ankle: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Build an articulated 30-joint SOMA pose in Y-up meters (+X left, +Z fwd)."""
    hp = np.array([0.0, SOMA_REST_HIPS_HEIGHT_M, 0.0], dtype=float) if hips_pos is None else np.asarray(hips_pos, float)
    px, py, pz = pelvis_euler
    hips_rot = _rot_y(py) @ _rot_x(px) @ _rot_z(pz)

    sx, sy, sz = spine_euler
    sp_frac = (_rot_y(sy * 0.35) @ _rot_x(sx * 0.35) @ _rot_z(sz * 0.35))
    ch_frac = (_rot_y(sy * 0.65) @ _rot_x(sx * 0.65) @ _rot_z(sz * 0.65))
    hx, hy, hz = head_euler
    head_rot = _rot_y(hy) @ _rot_x(hx) @ _rot_z(hz)

    # SOMA T-pose arms extend outward along +X (LeftArm) / -X (RightArm).
    # Rotate down to resting hang (~75-85 deg around Z), then apply sagittal pitch around X and elbow flex.
    local: dict[str, np.ndarray] = {
        "Spine1": sp_frac,
        "Spine2": sp_frac,
        "Chest": ch_frac,
        "Head": head_rot,
        # RightArm rests along -X: positive Z rotation lowers hand down, negative Z brings toward T
        "RightArm": _rot_x(-r_arm_pitch) @ _rot_z(82.0 - r_arm_abduct),
        "RightForeArm": _rot_y(-max(0.0, r_elbow)),
        # LeftArm rests along +X: negative Z rotation lowers hand down
        "LeftArm": _rot_x(-l_arm_pitch) @ _rot_z(-82.0 + l_arm_abduct),
        "LeftForeArm": _rot_y(max(0.0, l_elbow)),
        # SOMA legs point down -Y, +Z is forward -> negative X rotation swings thigh forward (+Z),
        # positive X rotation on Shin bends knee backward (-Z)
        "RightLeg": _rot_z(-r_hip_out) @ _rot_x(-r_hip_pitch),
        "RightShin": _rot_x(max(0.0, r_knee)),
        "RightFoot": _rot_x(r_ankle),
        "LeftLeg": _rot_z(l_hip_out) @ _rot_x(-l_hip_pitch),
        "LeftShin": _rot_x(max(0.0, l_knee)),
        "LeftFoot": _rot_x(l_ankle),
    }
    return _fk_soma_frame(local, hp, hips_rot)


def load_soma_sequence(path: str) -> dict[str, Any]:
    """Load a pre-generated SOMA ``.json`` or ``.npz`` trajectory."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".npz":
        z = np.load(path, allow_pickle=True)
        pos = np.asarray(z["positions"], dtype=float)
        rot = np.asarray(z["rotations"], dtype=float)
        contacts = np.asarray(z["foot_contacts"], dtype=float) if "foot_contacts" in z else np.ones((len(pos), 4))
        fps = int(z["fps"]) if "fps" in z else SOMA_FPS
        return {
            "schema": 1,
            "fps": fps,
            "joint_names": list(SOMA_JOINTS),
            "positions": pos,
            "rotations": rot,
            "root_pos": pos[:, 0].copy(),
            "foot_contacts": contacts,
            "source": {"kind": "soma_file", "path": path},
        }
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if "pred_global_motions" in data:
        return MotionBricksONNXRunner.decode_outputs(
            np.asarray(data["pred_global_motions"], dtype=float),
            data.get("pred_num_tokens", 8),
        )
    pos = np.asarray(data["positions"], dtype=float)
    rot = np.asarray(data["rotations"], dtype=float) if "rotations" in data else np.broadcast_to(np.eye(3), (len(pos), len(SOMA_JOINTS), 3, 3)).copy()
    contacts = np.asarray(data.get("foot_contacts", np.ones((len(pos), 4))), dtype=float)
    return {
        "schema": 1,
        "fps": int(data.get("fps", SOMA_FPS)),
        "joint_names": list(SOMA_JOINTS),
        "positions": pos,
        "rotations": rot,
        "root_pos": pos[:, 0].copy(),
        "foot_contacts": contacts,
        "source": {"kind": "soma_file", "path": path},
    }


def synthesize_soma_inbetween(spec: dict[str, Any], fps: int = SOMA_FPS) -> dict[str, Any]:
    """Tier-0 offline SOMA 30-joint synthesizer & keyframe in-betweener.

    Supports either:
    - ``{"kind": "idle"|"walk"|"run"|"start"|"stop"|"pivot"|"turnLeft"|"turnRight"|"jump"|"land", ...}``
    - ``{"keys": [{"t": 0.0, "pelvis_pos": [...], "pelvis_euler": [...], ...}, ...]}``
    """
    kind = str(spec.get("kind", "")).lower()
    if kind in ("idle", "walk", "run", "start", "stop", "pivot", "turnleft", "turnright", "jump", "land"):
        return _synthesize_soma_locomotion(kind, spec, fps=fps)

    keys = sorted(spec.get("keys") or [{"t": 0.0}, {"t": float(spec.get("duration", 0.6))}], key=lambda k: float(k.get("t", 0.0)))
    dur = float(spec.get("duration") or keys[-1].get("t", 0.6))
    n = max(2, int(round(dur * fps)) + 1)
    times = np.linspace(0.0, dur, n)

    pos_all = np.zeros((n, len(SOMA_JOINTS), 3), dtype=float)
    rot_all = np.zeros((n, len(SOMA_JOINTS), 3, 3), dtype=float)
    contacts = np.zeros((n, 4), dtype=float)

    def _smooth(u: float) -> float:
        u = min(1.0, max(0.0, u))
        return u * u * (3.0 - 2.0 * u)

    def _lerp_key(a: dict[str, Any], b: dict[str, Any], w: float) -> dict[str, Any]:
        scalar_keys = (
            "r_arm_pitch", "r_arm_abduct", "r_elbow",
            "l_arm_pitch", "l_arm_abduct", "l_elbow",
            "r_hip_pitch", "r_hip_out", "r_knee", "r_ankle",
            "l_hip_pitch", "l_hip_out", "l_knee", "l_ankle",
            "left_contact", "right_contact",
        )
        out: dict[str, Any] = {}
        for k in scalar_keys:
            va = float(a.get(k, 10.0 if "abduct" in k else (15.0 if "elbow" in k else (4.0 if "knee" in k else (1.0 if "contact" in k else 0.0)))))
            vb = float(b.get(k, va))
            out[k] = va * (1.0 - w) + vb * w
        for vk, default in (("hips_pos", [0.0, SOMA_REST_HIPS_HEIGHT_M, 0.0]), ("pelvis_euler", [0.0, 0.0, 0.0]), ("spine_euler", [0.0, 0.0, 0.0]), ("head_euler", [0.0, 0.0, 0.0])):
            va = np.asarray(a.get(vk, default), dtype=float)
            vb = np.asarray(b.get(vk, va), dtype=float)
            out[vk] = va * (1.0 - w) + vb * w
        return out

    for i, t in enumerate(times):
        idx = 0
        while idx + 1 < len(keys) and float(keys[idx + 1].get("t", 0.0)) < t - 1e-9:
            idx += 1
        a = keys[idx]
        b = keys[min(idx + 1, len(keys) - 1)]
        span = max(float(b.get("t", 0.0)) - float(a.get("t", 0.0)), 1e-6)
        w = _smooth((t - float(a.get("t", 0.0))) / span) if a is not b else 0.0
        cur = _lerp_key(a, b, w)
        lc = float(cur.pop("left_contact"))
        rc = float(cur.pop("right_contact"))
        pos_all[i], rot_all[i] = _soma_pose_from_angles(**cur)
        contacts[i] = [1.0 if lc >= 0.5 else 0.0, 1.0 if lc >= 0.5 else 0.0, 1.0 if rc >= 0.5 else 0.0, 1.0 if rc >= 0.5 else 0.0]

    return {
        "schema": 1,
        "fps": fps,
        "joint_names": list(SOMA_JOINTS),
        "positions": pos_all,
        "rotations": rot_all,
        "root_pos": pos_all[:, 0].copy(),
        "foot_contacts": contacts,
        "source": {
            "kind": "motionbricks_tier0",
            "engine": "motionbricks",
            "quality_tier": "tier0_offline_fallback",
            "onnx_used": False,
            "fallback_warning": "MotionBricks ONNX weights not used; generated by simpler Tier-0 offline SOMA synthesizer",
        },
    }


def _synthesize_soma_locomotion(kind: str, spec: dict[str, Any], fps: int = SOMA_FPS) -> dict[str, Any]:
    """Generate rich, phase-accurate SOMA 30-joint locomotion clips (all 10 actions)."""
    defaults = {
        "idle":      {"dur": 2.4, "speed": 0.0},
        "walk":      {"dur": 0.80, "speed": 8.0},
        "run":       {"dur": 0.60, "speed": 16.0},
        "start":     {"dur": 0.40, "speed": 12.0},
        "stop":      {"dur": 0.45, "speed": 12.0},
        "pivot":     {"dur": 0.60, "speed": 0.0},
        "turnleft":  {"dur": 0.40, "speed": 0.0},
        "turnright": {"dur": 0.40, "speed": 0.0},
        "jump":      {"dur": 0.50, "speed": 4.0},
        "land":      {"dur": 0.40, "speed": 2.0},
    }
    cfg = defaults[kind]
    dur = float(spec.get("duration", cfg["dur"]))
    n = max(4, int(round(dur * fps)) + 1)
    times = np.linspace(0.0, dur, n)
    n_j = len(SOMA_JOINTS)
    pos_all = np.zeros((n, n_j, 3), dtype=float)
    rot_all = np.zeros((n, n_j, 3, 3), dtype=float)
    contacts = np.zeros((n, 4), dtype=float)

    for i, t in enumerate(times):
        u = min(1.0, max(0.0, t / max(dur, 1e-6)))
        if kind in ("idle", "walk", "run") and i == n - 1:
            u_cyc = 0.0
        else:
            u_cyc = u % 1.0
        ph = 2.0 * math.pi * u_cyc

        hips_pos = np.array([0.0, SOMA_REST_HIPS_HEIGHT_M, 0.0], dtype=float)
        pelvis_euler = (0.0, 0.0, 0.0)
        spine_euler = (0.0, 0.0, 0.0)
        head_euler = (0.0, 0.0, 0.0)
        r_arm_pitch = l_arm_pitch = 0.0
        r_arm_ab = l_arm_ab = 12.0
        r_elb = l_elb = 18.0
        r_hip = l_hip = r_knee = l_knee = r_ank = l_ank = 0.0
        r_out = l_out = 0.0
        lc = rc = 1.0

        if kind == "idle":
            br = math.sin(ph)
            sh = math.sin(ph * 0.5)
            hips_pos = np.array([0.02 * sh, SOMA_REST_HIPS_HEIGHT_M - 0.015 + 0.010 * br, 0.0])
            pelvis_euler = (2.0, 2.5 * sh, 1.5 * sh)
            spine_euler = (2.0 + 1.5 * br, -2.5 * sh, -1.0 * sh)
            head_euler = (-1.5 * br, 3.0 * math.sin(ph), 0.0)
            r_arm_pitch = 3.0 * br + 2.0
            l_arm_pitch = -3.0 * br + 2.0
            r_arm_ab = l_arm_ab = 14.0 + 1.5 * br
            r_elb = l_elb = 18.0 + 2.0 * br
            r_knee = l_knee = 6.0
        elif kind == "walk":
            s = math.sin(ph)
            c = math.cos(ph)
            bob = 0.025 * math.cos(2.0 * ph)
            hips_pos = np.array([0.03 * s, SOMA_REST_HIPS_HEIGHT_M - 0.035 + bob, 0.0])
            pelvis_euler = (5.0, -7.0 * c, 3.0 * s)
            spine_euler = (4.0, 14.0 * c, -2.0 * s)
            head_euler = (-6.0, -7.0 * c, -0.5 * s)
            r_arm_pitch = -28.0 * c + 4.0
            l_arm_pitch = 28.0 * c + 4.0
            r_arm_ab = l_arm_ab = 15.0
            r_elb = 24.0 + 14.0 * max(0.0, -c)
            l_elb = 24.0 + 14.0 * max(0.0, c)
            r_hip = 32.0 * c
            l_hip = -32.0 * c
            r_knee = 45.0 * max(0.0, -s) + 8.0 * max(0.0, s) + 6.0
            l_knee = 45.0 * max(0.0, s) + 8.0 * max(0.0, -s) + 6.0
            rc = 1.0 if (0.0 <= u_cyc <= 0.56) else 0.0
            lc = 1.0 if (u_cyc >= 0.50 or u_cyc <= 0.06) else 0.0
        elif kind == "run":
            s = math.sin(ph)
            c = math.cos(ph)
            bob = 0.045 * (-math.cos(2.0 * ph))
            hips_pos = np.array([0.025 * s, SOMA_REST_HIPS_HEIGHT_M - 0.075 + bob, 0.0])
            pelvis_euler = (11.0, -14.0 * c, 4.0 * s)
            spine_euler = (9.0, 26.0 * c, -3.0 * s)
            head_euler = (-16.0, -12.0 * c, 0.0)
            r_arm_pitch = -62.0 * c + 12.0
            l_arm_pitch = 62.0 * c + 12.0
            r_arm_ab = l_arm_ab = 20.0
            r_elb = 80.0 + 20.0 * max(0.0, -c)
            l_elb = 80.0 + 20.0 * max(0.0, c)
            r_hip = 48.0 * c + 5.0
            l_hip = -48.0 * c + 5.0
            r_knee = 78.0 * max(0.0, -s) + 18.0
            l_knee = 78.0 * max(0.0, s) + 18.0
            rc = 1.0 if (0.0 <= u_cyc <= 0.34) else 0.0
            lc = 1.0 if (0.50 <= u_cyc <= 0.84) else 0.0
        elif kind == "start":
            # Crouch anticipation -> forward drive (smooth ease, clear arm abduction)
            drive = 0.5 * (1.0 - math.cos(math.pi * min(1.0, u / 0.85)))
            crouch = math.sin(math.pi * min(1.0, u * 1.25))
            travel_m = 0.45 * (float(spec.get("speed", cfg["speed"])) * 0.28) * dur * (u ** 1.4)
            hips_pos = np.array([0.0, SOMA_REST_HIPS_HEIGHT_M - 0.10 * crouch - 0.03 * drive, travel_m])
            pelvis_euler = (16.0 * drive, -10.0 * drive, 2.0 * drive)
            spine_euler = (14.0 * drive, 18.0 * drive, 0.0)
            head_euler = (-20.0 * drive, -8.0 * drive, 0.0)
            r_arm_pitch = -48.0 * drive
            l_arm_pitch = 56.0 * drive
            r_arm_ab = l_arm_ab = 20.0 + 6.0 * drive
            r_elb = l_elb = 68.0 * drive + 22.0
            r_hip = -26.0 * drive
            l_hip = 42.0 * drive
            r_knee = 24.0 + 16.0 * crouch
            l_knee = 50.0 * drive + 10.0
            rc = 1.0 if u < 0.72 else 0.0
            lc = 1.0 if u < 0.28 else 0.0
        elif kind == "stop":
            # Forward momentum decelerates cleanly into braced two-foot plant
            brake = 0.5 * (1.0 - math.cos(math.pi * u))
            settle = max(0.0, 1.0 - max(0.0, u - 0.6) / 0.4)
            travel_m = (float(spec.get("speed", cfg["speed"])) * 0.28) * dur * (u - 0.45 * u * u) * 0.6
            hips_pos = np.array([0.0, SOMA_REST_HIPS_HEIGHT_M - 0.09 * math.sin(math.pi * min(1.0, u * 1.05)), travel_m])
            pelvis_euler = (10.0 * settle - 4.0 * math.sin(math.pi * u), 10.0 * settle, 0.0)
            spine_euler = (8.0 * settle, -12.0 * settle, 0.0)
            head_euler = (-10.0 * settle, 0.0, 0.0)
            r_arm_pitch = 32.0 * (1.0 - brake) - 8.0 * settle
            l_arm_pitch = -26.0 * (1.0 - brake) - 8.0 * settle
            r_arm_ab = l_arm_ab = 18.0
            r_elb = l_elb = 42.0 * settle + 18.0
            r_hip = 28.0 * brake
            l_hip = -14.0 * settle
            r_knee = 28.0 * math.sin(math.pi * u) + 8.0
            l_knee = 18.0 * math.sin(math.pi * u) + 8.0
            rc = 1.0 if u >= 0.25 else 0.0
            lc = 1.0
        elif kind == "pivot":
            # 145-deg plant-and-turn: hip leads -> torso whips through -> settle cleanly without foot skate
            yaw = 145.0 * (u * u * (3.0 - 2.0 * u))
            coil = math.sin(math.pi * u)
            hips_pos = np.array([0.0, SOMA_REST_HIPS_HEIGHT_M - 0.05 * coil, 0.0])
            pelvis_euler = (6.0 * coil, yaw, 3.0 * coil)
            spine_euler = (6.0 * coil, -18.0 * math.sin(2.0 * math.pi * u), 0.0)
            head_euler = (-6.0 * coil, 14.0 * math.sin(2.0 * math.pi * u), 0.0)
            r_arm_pitch = -30.0 * coil + 12.0
            l_arm_pitch = 32.0 * coil + 12.0
            r_arm_ab = l_arm_ab = 24.0 + 8.0 * coil
            r_elb = l_elb = 42.0 * coil + 24.0
            r_hip = 12.0 * coil
            l_hip = 18.0 * coil
            r_knee = 22.0 * coil + 10.0
            l_knee = 36.0 * coil + 12.0
            rc = 1.0
            lc = 1.0 if (u < 0.16 or u > 0.84) else 0.0
        elif kind in ("turnleft", "turnright"):
            sign = 1.0 if kind == "turnleft" else -1.0
            yaw = sign * 90.0 * (u * u * (3.0 - 2.0 * u))
            step = math.sin(math.pi * u)
            hips_pos = np.array([sign * 0.02 * step, SOMA_REST_HIPS_HEIGHT_M - 0.04 * step, 0.0])
            pelvis_euler = (4.0 * step, yaw, 2.5 * sign * step)
            spine_euler = (4.0 * step, sign * 10.0 * math.sin(2.0 * math.pi * u), 0.0)
            head_euler = (0.0, -sign * 8.0 * math.sin(2.0 * math.pi * u), 0.0)
            r_arm_pitch = -18.0 * sign * step + 6.0
            l_arm_pitch = 18.0 * sign * step + 6.0
            r_arm_ab = l_arm_ab = 18.0 + 4.0 * step
            r_elb = l_elb = 25.0 + 10.0 * step
            r_knee = l_knee = 14.0 * step + 6.0
            rc = 1.0 if (kind == "turnleft" or u < 0.25 or u > 0.75) else 0.0
            lc = 1.0 if (kind == "turnright" or u < 0.25 or u > 0.75) else 0.0
        elif kind == "jump":
            # 0..0.32 crouch anticipation, 0.32..1.0 takeoff & tucked flight apex
            if u < 0.32:
                k = math.sin(math.pi * (u / 0.32))
                hips_pos = np.array([0.0, SOMA_REST_HIPS_HEIGHT_M - 0.11 * k, 0.0])
                pelvis_euler = (14.0 * k, -6.0 * k, 0.0)
                spine_euler = (12.0 * k, 8.0 * k, 0.0)
                r_arm_pitch = l_arm_pitch = -32.0 * k + 10.0
                r_arm_ab = l_arm_ab = 18.0 + 8.0 * k
                r_elb = l_elb = 40.0 * k + 20.0
                r_hip = l_hip = 22.0 * k
                r_knee = l_knee = 42.0 * k + 10.0
                rc = lc = 1.0
            else:
                f_u = (u - 0.32) / 0.68
                arc = math.sin(0.65 * math.pi * f_u)
                hips_pos = np.array([0.0, SOMA_REST_HIPS_HEIGHT_M + 0.45 * arc, 0.25 * f_u])
                pelvis_euler = (8.0 * arc, 0.0, 0.0)
                spine_euler = (6.0 * arc, 0.0, 0.0)
                r_arm_pitch = 90.0 * arc + 10.0
                l_arm_pitch = 78.0 * arc + 10.0
                r_arm_ab = l_arm_ab = 24.0 * arc + 18.0
                r_elb = l_elb = 50.0 * arc + 20.0
                r_hip = 45.0 * arc
                l_hip = 22.0 * arc
                r_knee = 78.0 * arc + 10.0
                l_knee = 50.0 * arc + 10.0
                rc = lc = 0.0
        elif kind == "land":
            # 0..0.40 deep impact absorb -> 0.40..1.0 spring upright settle
            impact = math.sin(math.pi * min(1.0, u / 0.75)) if u < 0.75 else 0.0
            air = max(0.0, 1.0 - u / 0.14)
            hips_pos = np.array([0.0, SOMA_REST_HIPS_HEIGHT_M + 0.12 * air - 0.12 * impact, 0.0])
            pelvis_euler = (12.0 * impact, 0.0, 0.0)
            spine_euler = (10.0 * impact, 0.0, 0.0)
            head_euler = (-8.0 * impact, 0.0, 0.0)
            r_arm_pitch = -32.0 * impact + 20.0 * air + 8.0
            l_arm_pitch = -32.0 * impact + 20.0 * air + 8.0
            r_arm_ab = l_arm_ab = 24.0 * impact + 18.0
            r_elb = l_elb = 38.0 * impact + 18.0
            r_hip = 18.0 * impact
            l_hip = 14.0 * impact
            r_knee = 46.0 * impact + 8.0
            l_knee = 42.0 * impact + 8.0
            rc = 1.0 if u >= 0.10 else 0.0
            lc = 1.0 if u >= 0.10 else 0.0

        pos_all[i], rot_all[i] = _soma_pose_from_angles(
            hips_pos=hips_pos,
            pelvis_euler=pelvis_euler,
            spine_euler=spine_euler,
            head_euler=head_euler,
            r_arm_pitch=r_arm_pitch,
            r_arm_abduct=r_arm_ab,
            r_elbow=r_elb,
            l_arm_pitch=l_arm_pitch,
            l_arm_abduct=l_arm_ab,
            l_elbow=l_elb,
            r_hip_pitch=r_hip,
            r_hip_out=r_out,
            r_knee=r_knee,
            r_ankle=r_ank,
            l_hip_pitch=l_hip,
            l_hip_out=l_out,
            l_knee=l_knee,
            l_ankle=l_ank,
        )
        contacts[i] = [lc, lc, rc, rc]

    return {
        "schema": 1,
        "fps": fps,
        "joint_names": list(SOMA_JOINTS),
        "positions": pos_all,
        "rotations": rot_all,
        "root_pos": pos_all[:, 0].copy(),
        "foot_contacts": contacts,
        "source": {
            "kind": "motionbricks_tier0_loco",
            "engine": "motionbricks",
            "loco_kind": kind,
            "quality_tier": "tier0_offline_fallback",
            "onnx_used": False,
            "fallback_warning": "MotionBricks ONNX weights not used; generated by simpler Tier-0 offline locomotion synthesizer",
        },
        "meta": {"kind": kind, "speed": float(spec.get("speed", cfg["speed"]))},
    }


# ---------------------------------------------------------------------------
# Canonical Retargeters: SOMA 30 -> R6 (R6_IK.blend) / R15 / Custom
# ---------------------------------------------------------------------------

def _body_angles_from_soma(pos_f: np.ndarray, scale: float) -> tuple[float, float, float]:
    """Extract (lean_deg, turn_deg, tilt_deg) in R6 stage convention from a SOMA frame."""
    p_hips = soma_pos_to_stage(pos_f[SOMA_INDEX["Hips"]], scale)
    p_chest = soma_pos_to_stage(pos_f[SOMA_INDEX["Chest"]], scale)
    r_sh = soma_pos_to_stage(pos_f[SOMA_INDEX["RightArm"]], scale)
    l_sh = soma_pos_to_stage(pos_f[SOMA_INDEX["LeftArm"]], scale)
    r_hip = soma_pos_to_stage(pos_f[SOMA_INDEX["RightLeg"]], scale)
    l_hip = soma_pos_to_stage(pos_f[SOMA_INDEX["LeftLeg"]], scale)

    across = 0.65 * (r_sh - l_sh) + 0.35 * (r_hip - l_hip)
    turn = math.degrees(math.atan2(-across[2], across[0])) if math.hypot(across[0], across[2]) > 1e-4 else 0.0
    spine = _rot_y(turn) @ (p_chest - p_hips)
    lean = math.degrees(math.atan2(spine[2], max(spine[1], 1e-4)))
    r_sh_loc = _rot_y(turn) @ (r_sh - l_sh)
    tilt = math.degrees(math.atan2(-r_sh_loc[1], max(abs(r_sh_loc[0]), 1e-4)))
    return (
        float(np.clip(lean, -48.0, 50.0)),
        float(turn),
        float(np.clip(tilt, -38.0, 38.0)),
    )


def _body_angles_sequence(pos: np.ndarray, scale: float) -> list[tuple[float, float, float]]:
    """Compute unwrapped (lean_deg, turn_deg, tilt_deg) across all frames."""
    raw = [_body_angles_from_soma(pos[i], scale) for i in range(len(pos))]
    turns = np.degrees(np.unwrap(np.radians([r[1] for r in raw])))
    return [(raw[i][0], float(turns[i]), raw[i][2]) for i in range(len(pos))]


def _stabilize_foot_targets(
    n: int,
    fps: int,
    pos_foot_stage: np.ndarray,
    rot_foot: np.ndarray | None,
    con_arr: np.ndarray,
    rest_x: float,
    loop: bool,
    in_place_speed: float,
    keep_root_motion: bool,
    body_turns: list[float] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute wrap-safe foot XZ (``at``), floor-cleared height (``lift``), and yaw (``turn``)."""
    con_arr = np.asarray(con_arr, dtype=bool).copy()
    for k in range(1, max(0, n - 1)):
        if con_arr[k - 1] == con_arr[k + 1] and con_arr[k] != con_arr[k - 1]:
            con_arr[k] = con_arr[k - 1]
    min_foot_y = float(np.percentile(pos_foot_stage[:, 1], 5))
    xz = pos_foot_stage[:, [0, 2]].copy()
    xz[:, 0] = np.clip(xz[:, 0], -1.6, 1.6)
    raw_lift = np.maximum(0.0, pos_foot_stage[:, 1] - min_foot_y)

    if in_place_speed > 0.0 and loop:
        m = max(1, n - 1)
        con_cyc = con_arr[:m]
        xz_out = xz.copy()
        lift_out = raw_lift.copy()
        if not np.any(con_cyc) or np.all(con_cyc):
            xz_out[:, 0] = rest_x
            xz_out[:, 1] = 0.0
            lift_out[:] = 0.0 if np.all(con_cyc) else np.maximum(lift_out, 0.08)
        else:
            shifts = np.flatnonzero((~con_cyc) & np.roll(con_cyc, -1))
            if len(shifts):
                st = int((shifts[0] + 1) % m)
                ln = 0
                while ln < m and con_cyc[(st + ln) % m]:
                    ln += 1
            else:
                st = int(np.flatnonzero(con_cyc)[0])
                ln = int(con_cyc.sum())
            # Keep treadmill stance half-span within R6 2-stud leg reach (prevents >0.65 stud hip socket detach)
            max_z_front = 1.44
            max_ln = max(2, int(math.floor(max_z_front * 2.0 * max(fps, 1) / float(in_place_speed))) + 1)
            if ln > max_ln:
                st = (st + (ln - max_ln) // 2) % m
                ln = max_ln
            z_front = float(in_place_speed) * (0.5 * max(ln - 1, 0) / max(fps, 1))
            z_back = -z_front
            for off in range(ln):
                idx = (st + off) % m
                dt_mid = (off - 0.5 * (ln - 1)) / max(fps, 1)
                xz_out[idx, 0] = rest_x
                xz_out[idx, 1] = -float(in_place_speed) * dt_mid
                lift_out[idx] = 0.0
            swing_n = m - ln
            if swing_n > 0:
                for k in range(swing_n):
                    idx = (st + ln + k) % m
                    u = (k + 1) / (swing_n + 1)
                    s = 0.5 * (1.0 - math.cos(math.pi * u))
                    xz_out[idx, 0] = rest_x
                    xz_out[idx, 1] = z_back + (z_front - z_back) * s
                    lift_out[idx] = max(0.06, min(0.85, 0.42 * math.sin(math.pi * u)))
            if n > 1:
                xz_out[-1] = xz_out[0]
                lift_out[-1] = lift_out[0]
        xz, lift_arr = xz_out, lift_out
    else:
        if not in_place_speed and not keep_root_motion:
            xz[:, 1] -= xz[0, 1]
        lift_arr = np.where(con_arr, 0.0, np.clip(raw_lift, 0.05, 1.5))
        # Collect contiguous planted spans first, anchor each span cleanly
        spans: list[tuple[int, int]] = []
        i = 0
        while i < n:
            if con_arr[i]:
                j = i
                while j + 1 < n and con_arr[j + 1]:
                    j += 1
                anchor = np.median(xz[i : j + 1], axis=0)
                xz[i : j + 1] = anchor
                spans.append((i, j))
                i = j + 1
            else:
                i += 1
        # Smooth unplanted spans (xz + lift) across transition boundaries so lift-off / touchdown never pops
        unplanted_starts = [k for k in range(n) if not con_arr[k] and (k == 0 or con_arr[k - 1])]
        for s_idx in unplanted_starts:
            e_idx = s_idx
            while e_idx + 1 < n and not con_arr[e_idx + 1]:
                e_idx += 1
            has_prev = s_idx > 0 and con_arr[s_idx - 1]
            has_next = e_idx + 1 < n and con_arr[e_idx + 1]
            prev_xz = xz[s_idx - 1].copy() if has_prev else xz[s_idx].copy()
            next_xz = xz[e_idx + 1].copy() if has_next else xz[e_idx].copy()
            span_len = e_idx - s_idx + 1
            for k in range(span_len):
                fk = s_idx + k
                if has_prev and has_next:
                    u = (k + 1) / (span_len + 1)
                    xz[fk] = prev_xz * (1.0 - u) + next_xz * u
                    lift_arr[fk] = max(0.05, float(lift_arr[fk])) * math.sin(math.pi * u)
                elif has_prev:
                    ramp = min(1.0, (k + 1) / min(3.0, float(span_len + 1)))
                    xz[fk] = prev_xz * (1.0 - ramp) + xz[fk] * ramp
                    lift_arr[fk] = float(lift_arr[fk]) * math.sin(0.5 * math.pi * ramp)
                elif has_next:
                    ramp = min(1.0, (span_len - k) / min(3.0, float(span_len + 1)))
                    xz[fk] = next_xz * (1.0 - ramp) + xz[fk] * ramp
                    lift_arr[fk] = float(lift_arr[fk]) * math.sin(0.5 * math.pi * ramp)
        for fk in range(n):
            if not con_arr[fk]:
                step_d = 0.0
                if fk > 0:
                    step_d = max(step_d, float(np.linalg.norm(xz[fk] - xz[fk - 1])))
                if fk + 1 < n:
                    step_d = max(step_d, float(np.linalg.norm(xz[fk + 1] - xz[fk])))
                if step_d > 0.07:
                    lift_arr[fk] = max(float(lift_arr[fk]), 0.11)
        if loop and n >= 2:
            xz[-1] = xz[0]
            lift_arr[-1] = lift_arr[0]

    # Derive foot heading cleanly from bone orientation lateral axis (or body turn), never knee-bent toes
    turns = np.zeros(n, dtype=float)
    if rot_foot is not None and len(rot_foot) == n:
        raw_yaw = []
        for k in range(n):
            # Foot +X in stage points character-left -> negated stage X-axis (-col0) points character-right
            rx_st = np.array([-rot_foot[k, 0, 0], rot_foot[k, 1, 0], rot_foot[k, 2, 0]], dtype=float)
            h_len = math.hypot(-rx_st[0], rx_st[2])
            if h_len > 1e-3:
                raw_yaw.append(math.atan2(rx_st[2], -rx_st[0]))
            else:
                raw_yaw.append(math.radians(body_turns[k]) if body_turns else 0.0)
        turns = np.degrees(np.unwrap(raw_yaw))
    elif body_turns is not None:
        turns = np.asarray(body_turns, dtype=float)
    return xz, lift_arr, turns


def soma_to_r6_pose_spec(
    soma_seq: dict[str, Any],
    name: str = "MotionBricksR6",
    loop: bool = False,
    priority: str = "Movement",
    in_place_speed: float = 0.0,
    keep_root_motion: bool = True,
) -> dict[str, Any]:
    """Convert a SOMA 30-joint sequence into an ``R6_IK.blend`` controller spec."""
    pos = np.asarray(soma_seq["positions"], dtype=float)
    rot = soma_seq.get("rotations")
    contacts = np.asarray(soma_seq.get("foot_contacts", np.ones((len(pos), 4))), dtype=float)
    fps = int(soma_seq.get("fps", SOMA_FPS))
    n = len(pos)
    scale = SOMA_TO_ROBLOX_SCALE

    l_con = np.maximum(contacts[:, 0], contacts[:, 1]) >= 0.5
    r_con = np.maximum(contacts[:, 2], contacts[:, 3]) >= 0.5
    angles_seq = _body_angles_sequence(pos, scale)
    body_turns = [a[1] for a in angles_seq]

    hips_stage = soma_pos_to_stage(pos[:, SOMA_INDEX["Hips"]], scale)
    base_hips_y = SOMA_REST_HIPS_HEIGHT_M * scale

    feet_at: dict[str, list[list[float]]] = {"right": [], "left": []}
    feet_lift: dict[str, list[float]] = {"right": [], "left": []}
    feet_turn: dict[str, list[float]] = {"right": [], "left": []}

    is_onnx_src = str((soma_seq.get("source") or {}).get("kind", "")).startswith("motionbricks_onnx")
    is_in_place_turn = (
        in_place_speed <= 0.0
        and not keep_root_motion
        and len(body_turns) >= 2
        and abs(body_turns[-1] - body_turns[0]) > 45.0
    )

    turn_pivot_side: str | None = None
    turn_pivot_xz = np.zeros(2, dtype=float)
    if is_in_place_turn:
        # Pivot cleanly around whichever foot bears weight longest; orbit the stepping foot outside at >=1.22 st
        turn_pivot_side = "right" if int(r_con.sum()) >= int(l_con.sum()) else "left"
        piv_sign = 1.0 if turn_pivot_side == "right" else -1.0
        step_side = "left" if turn_pivot_side == "right" else "right"
        step_con = l_con if step_side == "left" else r_con
        t0_rad = math.radians(body_turns[0])
        # Stage +X right / +Z fwd: _rot_y(+turn) aligns with R6_IK.blend Body yaw convention
        init_off = _rot_y(body_turns[0]) @ np.array([piv_sign * 0.56, 0.0, 0.0], dtype=float)
        turn_pivot_xz = np.array([float(init_off[0]), float(init_off[2])], dtype=float)
        # Find stepping window (unplanted frames, or smooth middle 15..85% arc if both feet read planted)
        unpl = [k for k in range(n) if not step_con[k]]
        if unpl and unpl[0] > 0 and unpl[-1] < n - 1:
            s0, s1 = unpl[0], unpl[-1]
        else:
            s0 = max(1, int(round(0.15 * (n - 1))))
            s1 = min(n - 2, max(s0 + 1, int(round(0.85 * (n - 1)))))
        orbit_r = 1.28
        for k in range(n):
            bt = body_turns[k]
            feet_at[turn_pivot_side].append([round(float(turn_pivot_xz[0]), 4), round(float(turn_pivot_xz[1]), 4)])
            feet_lift[turn_pivot_side].append(0.0)
            feet_turn[turn_pivot_side].append(round(float(bt), 2))
            if k < s0:
                ang_deg = body_turns[0]
                lift_s = 0.0
            elif k > s1:
                ang_deg = body_turns[-1]
                lift_s = 0.0
            else:
                u_s = (k - s0 + 1) / float(s1 - s0 + 2)
                s_ease = 0.5 * (1.0 - math.cos(math.pi * u_s))
                ang_deg = body_turns[0] + (body_turns[-1] - body_turns[0]) * s_ease
                lift_s = 0.24 * math.sin(math.pi * u_s)
            off_v = _rot_y(ang_deg) @ np.array([-piv_sign * orbit_r, 0.0, 0.0], dtype=float)
            feet_at[step_side].append(
                [round(float(turn_pivot_xz[0] + off_v[0]), 4), round(float(turn_pivot_xz[1] + off_v[2]), 4)]
            )
            feet_lift[step_side].append(round(float(lift_s), 4))
            feet_turn[step_side].append(round(float(ang_deg), 2))
    else:
        for side, foot_idx, con_arr, rest_x in (
            ("right", SOMA_INDEX["RightFoot"], r_con, 0.56),
            ("left", SOMA_INDEX["LeftFoot"], l_con, -0.56),
        ):
            f_st = soma_pos_to_stage(pos[:, foot_idx], scale).copy()
            # Prevent 1-stud-wide R6 leg blocks from cross-clipping when human SOMA footsteps narrow near midline
            sign_x = 1.0 if side == "right" else -1.0
            min_lat = 0.64
            for k in range(n):
                R_inv = _rot_y(body_turns[k])
                rel = R_inv @ (f_st[k] - hips_stage[k])
                if sign_x * float(rel[0]) < min_lat:
                    rel[0] = sign_x * min_lat
                    f_st[k] = hips_stage[k] + _rot_y(-body_turns[k]) @ rel
            f_rot = None if is_onnx_src else (np.asarray(rot[:, foot_idx], dtype=float) if rot is not None else None)
            xz, lift_arr, turns = _stabilize_foot_targets(
                n, fps, f_st, f_rot, con_arr, rest_x, loop, in_place_speed, keep_root_motion, body_turns=body_turns
            )
            for k in range(n):
                feet_at[side].append([round(float(xz[k, 0]), 4), round(float(xz[k, 1]), 4)])
                feet_lift[side].append(round(float(lift_arr[k]), 4))
                feet_turn[side].append(round(float(turns[k]), 2))

    # Extract per-frame root travel when keep_root_motion and in_place_speed == 0
    root_origin = hips_stage[0, [0, 2]].copy()
    keys: list[dict[str, Any]] = []
    root_stage_xz: list[list[float]] = []
    for k in range(n):
        idx = 0 if (loop and k == n - 1) else k
        pf = pos[idx]
        lean, turn, tilt = angles_seq[idx]

        h_st = hips_stage[idx]
        if is_in_place_turn and turn_pivot_side is not None:
            rx, rz = 0.0, 0.0
            piv_sign = 1.0 if turn_pivot_side == "right" else -1.0
            hip_off = _rot_y(turn) @ np.array([piv_sign * 0.50, 0.0, 0.0], dtype=float)
            bdx = float(turn_pivot_xz[0] - hip_off[0])
            bdz = float(turn_pivot_xz[1] - hip_off[2])
            r_turn = 0.0
        elif in_place_speed > 0.0 or not keep_root_motion:
            rx, rz = 0.0, 0.0
            bdx = float(np.clip(h_st[0] - root_origin[0], -1.2, 1.2))
            bdz = 0.0 if in_place_speed > 0.0 else float(np.clip(h_st[2] - root_origin[1], -1.2, 1.2))
            r_turn = 0.0
        else:
            # Store world travel on clip["root"]; solve pose_r6 in root-relative coords so
            # world_frames(clip, r6) composes root * local cleanly without double-translating.
            rx = float(h_st[0] - root_origin[0])
            rz = float(h_st[2] - root_origin[1])
            bdx, bdz = 0.0, 0.0
            r_turn = 0.0
        root_stage_xz.append([round(rx, 5), round(rz, 5)])

        bdy = float(np.clip(h_st[1] - base_hips_y, -0.9, 1.4))

        # Head look direction (ONNX SOMA eye-head ~1cm Z noise can flip gaze across Z=0; use heading gaze)
        head_st = soma_pos_to_stage(pf[SOMA_INDEX["Head"]], scale)
        eye_mid = 0.5 * (soma_pos_to_stage(pf[SOMA_INDEX["LeftEye"]], scale) + soma_pos_to_stage(pf[SOMA_INDEX["RightEye"]], scale))
        look_v = _unit(eye_mid - head_st)
        if is_onnx_src or float(np.linalg.norm(look_v)) < 1e-4 or abs(float(look_v[1])) > 0.7:
            look_v = _unit(_rot_y(-(turn + r_turn)) @ np.array([0.0, -0.04, 1.0], dtype=float))

        # R6 arm hand targets scaled from shoulder -> hand in root-relative stage space
        r_sh_st = soma_pos_to_stage(pf[SOMA_INDEX["RightArm"]], scale)
        l_sh_st = soma_pos_to_stage(pf[SOMA_INDEX["LeftArm"]], scale)
        r_hd_st = soma_pos_to_stage(pf[SOMA_INDEX["RightHand"]], scale)
        l_hd_st = soma_pos_to_stage(pf[SOMA_INDEX["LeftHand"]], scale)

        R_body_yaw = _rot_y(-(turn + r_turn))
        R_body_inv = R_body_yaw.T
        r6_r_sh = np.array([bdx, 3.5 + bdy, bdz]) + R_body_yaw @ np.array([1.0, 0.0, 0.0])
        r6_l_sh = np.array([bdx, 3.5 + bdy, bdz]) + R_body_yaw @ np.array([-1.0, 0.0, 0.0])
        r_hand = r6_r_sh + _unit(r_hd_st - r_sh_st) * min(1.85, float(np.linalg.norm(r_hd_st - r_sh_st)) * 0.78)
        l_hand = r6_l_sh + _unit(l_hd_st - l_sh_st) * min(1.85, float(np.linalg.norm(l_hd_st - l_sh_st)) * 0.78)
        # Keep R6 arms clear of the 2-stud torso box laterally so runs read cleanly instead of clipping ribs
        torso_c = np.array([bdx, 3.0 + bdy, bdz])
        rh_loc = R_body_inv @ (r_hand - torso_c)
        if abs(float(rh_loc[2])) < 0.75 and float(rh_loc[0]) < 1.24:
            rh_loc[0] = 1.24
            r_hand = torso_c + R_body_yaw @ rh_loc
        lh_loc = R_body_inv @ (l_hand - torso_c)
        if abs(float(lh_loc[2])) < 0.75 and float(lh_loc[0]) > -1.24:
            lh_loc[0] = -1.24
            l_hand = torso_c + R_body_yaw @ lh_loc

        rf_rel = [round(feet_at["right"][idx][0] - (root_origin[0] + rx), 4), round(feet_at["right"][idx][1] - (root_origin[1] + rz), 4)] if (keep_root_motion and in_place_speed <= 0.0) else feet_at["right"][idx]
        lf_rel = [round(feet_at["left"][idx][0] - (root_origin[0] + rx), 4), round(feet_at["left"][idx][1] - (root_origin[1] + rz), 4)] if (keep_root_motion and in_place_speed <= 0.0) else feet_at["left"][idx]

        keys.append(
            {
                "f": k,
                "ease": "linear",
                "root": {"pos": [0.0, 0.0, 0.0], "turn": 0.0},
                "body": {
                    "pos": [round(bdx, 4), round(bdy, 4), round(bdz, 4)],
                    "lean": round(lean, 2),
                    "turn": round(turn + r_turn, 2),
                    "tilt": round(tilt, 2),
                },
                "head": {"look": [round(float(v), 4) for v in look_v], "tilt": 0.0},
                "right_arm": {"hand": [round(float(v), 4) for v in r_hand]},
                "left_arm": {"hand": [round(float(v), 4) for v in l_hand]},
                "right_foot": {
                    "at": rf_rel,
                    "lift": feet_lift["right"][idx],
                    "turn": feet_turn["right"][idx],
                },
                "left_foot": {
                    "at": lf_rel,
                    "lift": feet_lift["left"][idx],
                    "turn": feet_turn["left"][idx],
                },
            }
        )

    return {
        "schema": 1,
        "name": name,
        "fps": fps,
        "loop": bool(loop),
        "priority": priority,
        "legs": "ik",
        "arm_stretch": 0.6,
        "keys": keys,
        "events": [],
        "_root_stage_xz": root_stage_xz,
        "source": soma_seq.get("source", {"kind": "motionbricks_r6"}),
    }


def soma_to_r6_controllers(
    soma_seq: dict[str, Any],
    name: str = "MotionBricksR6",
    loop: bool = False,
    priority: str = "Movement",
    in_place_speed: float = 0.0,
    keep_root_motion: bool = True,
    backend: str = "auto",
    save_blend_path: str | None = None,
    root: str = ROOT,
) -> dict[str, Any]:
    """Retarget SOMA 30-joint motion onto canonical ``assets/rigs/R6_IK.blend`` and bake R6 clip."""
    # For in-place walking/running, clip.py checks world_frames() against locomotion.speed;
    # keeping root static and sweeping stance feet backward matches clip.py's in-place contract.
    use_root_motion = bool(keep_root_motion and in_place_speed <= 0.0)
    spec = soma_to_r6_pose_spec(
        soma_seq,
        name=name,
        loop=loop,
        priority=priority,
        in_place_speed=in_place_speed,
        keep_root_motion=use_root_motion,
    )

    rig_root = _rig_root(root, "R6")
    blend_root = _blend_root(root)
    bl = IK.find_blender() if backend in ("auto", "blender") else None
    blend_exists = os.path.isfile(os.path.join(blend_root, "assets", "rigs", "R6_IK.blend"))
    if backend == "blender" and (bl is None or not blend_exists):
        raise FileNotFoundError("Blender or assets/rigs/R6_IK.blend not found for backend='blender'")
    if bl is not None and blend_exists and backend != "cpu":
        clip = IK.solve_r6_blend(spec, save_blend_path=save_blend_path, root=blend_root, blender_bin=bl)
    else:
        clip = IK.solve_r6_softik_cpu(spec, root=rig_root)

    clip["name"] = name
    clip["loop"] = bool(loop)
    clip["priority"] = priority
    clip["source"] = {
        **(clip.get("source") or {}),
        "approach": "motionbricks",
        "upstream": soma_seq.get("source", {"kind": "motionbricks"}),
        "r6_rig": "assets/rigs/R6_IK.blend",
    }

    if use_root_motion:
        root_track: list[list[float]] = []
        for rx, rz in spec.get("_root_stage_xz", []):
            p_ch = RS.stage_to_char([rx, 0.0, rz])
            root_track.append([0.0, 0.0, 0.0, 1.0, round(float(p_ch[0]), 5), 0.0, round(float(p_ch[2]), 5)])
        clip["root"] = root_track

    if in_place_speed > 0.0:
        clip["locomotion"] = {
            "speed": round(float(in_place_speed), 3),
            "direction": [0.0, 0.0, -1.0],
            "cycle": round(float(clip["duration"]), 4),
        }

    r6_rig = C.load_rig("R6", root=rig_root)
    import smpl_retarget as SR  # noqa: PLC0415
    SR.clamp_r6_arm_sockets(clip, r6_rig, max_detach=0.26)
    _enforce_r6_leg_clearance(clip, r6_rig)
    SR.clamp_r6_leg_sockets(clip, r6_rig, max_detach=0.40)
    # Final floor non-penetration clamp + flatten slight stance-leg corner tilt + loop seam lock
    wf_mb = C.world_frames(clip, r6_rig)
    ground_mb = C.rest_ground(r6_rig, C.feet_of(r6_rig)) or -3.0
    t_mb = (clip.get("joints") or {}).get("Torso", {}).get("frames") or []
    parts_mb = [p for p in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg") if p in wf_mb[0]]
    sole_loc_mb = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    leg_mb = [p for p in ("Right Leg", "Left Leg") if p in wf_mb[0]]
    ey_w = np.array([0.0, 1.0, 0.0], dtype=float)
    if in_place_speed <= 0.0:
        for k_i in range(len(t_mb)):
            R_t_w = wf_mb[k_i]["Torso"][:3, :3]
            for lp in leg_mb:
                sole_y = float((wf_mb[k_i][lp] @ sole_loc_mb)[1])
                low_l = C.lowest(r6_rig, lp, wf_mb[k_i][lp])
                if sole_y <= ground_mb + C.CONTACT + 0.14 and low_l < ground_mb - 0.02:
                    R_l_w = wf_mb[k_i][lp][:3, :3]
                    u_l = R_l_w[:, 1]
                    dot_y = float(np.clip(u_l[1], -1.0, 1.0))
                    if dot_y > 0.84:
                        alpha = min(1.0, max(0.0, (dot_y - 0.84) / 0.14))
                        u_des = u_l * (1.0 - alpha) + ey_w * alpha
                        u_des = u_des / max(float(np.linalg.norm(u_des)), 1e-9)
                        ax = np.cross(u_l, u_des)
                        ax_n = float(np.linalg.norm(ax))
                        if ax_n > 1e-6:
                            ang = math.atan2(ax_n, float(np.clip(np.dot(u_l, u_des), -1.0, 1.0)))
                            K_ax = ax / ax_n
                            K_mat = np.array([[0.0, -K_ax[2], K_ax[1]], [K_ax[2], 0.0, -K_ax[0]], [-K_ax[1], K_ax[0], 0.0]], dtype=float)
                            R_al = np.eye(3) + math.sin(ang) * K_mat + (1.0 - math.cos(ang)) * (K_mat @ K_mat)
                            q_new = C.mat_quat(R_t_w.T @ (R_al @ R_l_w))
                            clip["joints"][lp]["frames"][k_i][:4] = [round(float(x), 6) for x in q_new]
        wf_mb = C.world_frames(clip, r6_rig)
        SR.clamp_r6_leg_sockets(clip, r6_rig, max_detach=0.40)
        wf_mb = C.world_frames(clip, r6_rig)
    min_soles_mb = [min(float((wf_mb[k_i][lp] @ sole_loc_mb)[1]) for lp in leg_mb) for k_i in range(len(t_mb))] if (t_mb and leg_mb) else []
    is_non_aerial_mb = in_place_speed <= 0.0 and bool(min_soles_mb) and max(min_soles_mb) < ground_mb + 0.35
    for k_i in range(len(t_mb)):
        m_y = min(
            float((wf_mb[k_i][p] @ sole_loc_mb)[1])
            if p in ("Right Leg", "Left Leg")
            else C.lowest(r6_rig, p, wf_mb[k_i][p])
            for p in parts_mb
        )
        if m_y < ground_mb - 0.03:
            t_mb[k_i][5] = round(float(t_mb[k_i][5]) + (ground_mb - 0.025 - m_y), 5)
        elif is_non_aerial_mb and min_soles_mb[k_i] > ground_mb + 0.02:
            drop_mb = ground_mb - min_soles_mb[k_i]
            if m_y + drop_mb < ground_mb - 0.025:
                drop_mb = (ground_mb - 0.025) - m_y
            t_mb[k_i][5] = round(float(t_mb[k_i][5]) + drop_mb, 5)
    if loop and len(clip.get("times") or []) >= 2:
        for jd in (clip.get("joints") or {}).values():
            fr = jd.get("frames") or []
            if len(fr) == len(clip["times"]):
                fr[-1] = list(fr[0])
    return clip


def _enforce_r6_leg_clearance(clip: dict[str, Any], rig: dict[str, Any]) -> None:
    """Eliminate residual 3D lower-leg OBB self-clipping on R6 clips without sliding planted feet."""
    joints = clip.get("joints") or {}
    if "Right Leg" not in joints or "Left Leg" not in joints:
        return
    r_fr = joints["Right Leg"].get("frames") or []
    l_fr = joints["Left Leg"].get("frames") or []
    n = len(r_fr)
    if n < 2 or len(l_fr) != n:
        return

    frames = C.world_frames(clip, rig)
    ground = C.rest_ground(rig, ["Right Leg", "Left Leg"]) or -3.0
    sx, sy, sz = (float(v) * 0.5 for v in rig["sizes"]["Right Leg"])
    half = np.array([sx, sy, sz], dtype=float)
    sole_loc = np.array([0.0, -sy, 0.0, 1.0], dtype=float)
    loc_pts = np.array(
        [[x, y, z, 1.0] for x in (-sx, sx) for y in (-sy, -0.55) for z in (-sz, sz)]
        + [[0.0, -0.70, 0.0, 1.0], [0.0, -0.95, 0.0, 1.0]],
        dtype=float,
    )

    r_push = np.zeros(n, dtype=float)
    l_push = np.zeros(n, dtype=float)
    r_planted = np.array([float((frames[i]["Right Leg"] @ sole_loc)[1]) <= ground + C.CONTACT for i in range(n)])
    l_planted = np.array([float((frames[i]["Left Leg"] @ sole_loc)[1]) <= ground + C.CONTACT for i in range(n)])

    for i in range(n):
        f = frames[i]
        pen = 0.0
        for a, b in (("Right Leg", "Left Leg"), ("Left Leg", "Right Leg")):
            pts_w = (f[a] @ loc_pts.T).T[:, :3]
            pts_b = (np.linalg.inv(f[b]) @ np.c_[pts_w, np.ones(len(pts_w))].T).T[:, :3]
            margin = half - np.abs(pts_b)
            inside = np.all(margin > 0.0, axis=1)
            if np.any(inside):
                pen = max(pen, float(np.min(margin[inside], axis=1).max()))
        if pen > 0.04:
            need = min(0.42, pen + 0.05)
            if not r_planted[i] and l_planted[i]:
                r_push[i] = need
            elif not l_planted[i] and r_planted[i]:
                l_push[i] = need
            else:
                r_push[i] = 0.55 * need
                l_push[i] = 0.55 * need

    # Feather pushes into immediate unplanted neighbors so swing legs never pop laterally
    r_smooth = r_push.copy()
    l_smooth = l_push.copy()
    for i in range(n):
        for off in (-1, 1):
            j = i + off
            if 0 <= j < n:
                if not r_planted[j]:
                    r_smooth[j] = max(r_smooth[j], 0.45 * r_push[i])
                if not l_planted[j]:
                    l_smooth[j] = max(l_smooth[j], 0.45 * l_push[i])

    if bool(clip.get("loop")) and n >= 2:
        r_smooth[-1] = r_smooth[0]
        l_smooth[-1] = l_smooth[0]

    for i in range(n):
        # Convert any push beyond safe hip-socket room (0.34 st) into outward Z-roll abduction so hip_gap stays <= 0.40 st
        for fr_leg, amt, side_s in ((r_fr, float(r_smooth[i]), 1.0), (l_fr, float(l_smooth[i]), -1.0)):
            if amt <= 1e-4:
                continue
            p_cur = np.asarray(fr_leg[i][4:7], dtype=float)
            x_lim = 0.28
            p_x_room = max(0.0, x_lim - side_s * float(p_cur[0]))
            tx = min(float(amt), p_x_room)
            rem_a = float(amt) - tx
            fr_leg[i][4] = float(round(float(p_cur[0]) + side_s * tx, 5))
            if rem_a > 1e-3:
                abd_deg = min(14.0, rem_a * 42.0)
                R_l = C.quat_mat(fr_leg[i][:4])
                R_new = R_l @ C.euler_mat((0.0, 0.0, side_s * abd_deg))
                fr_leg[i][:4] = [round(float(v), 6) for v in C.mat_quat(R_new)]


def soma_to_r15_clip(
    soma_seq: dict[str, Any],
    name: str = "MotionBricksR15",
    loop: bool = False,
    priority: str = "Movement",
    in_place_speed: float = 0.0,
    keep_root_motion: bool = True,
    root: str = ROOT,
) -> dict[str, Any]:
    """Retarget SOMA 30-joint motion onto R15 via analytic 2-bone IK + foot-contact pinning."""
    pos = np.asarray(soma_seq["positions"], dtype=float)
    rot = soma_seq.get("rotations")
    contacts = np.asarray(soma_seq.get("foot_contacts", np.ones((len(pos), 4))), dtype=float)
    fps = int(soma_seq.get("fps", SOMA_FPS))
    n = len(pos)
    times = [round(i / fps, 6) for i in range(n)]
    scale = SOMA_TO_ROBLOX_SCALE

    r15_root = _rig_root(root, "R15")
    schema = RS.load_schema("R15", root=r15_root)
    down = np.array([0.0, -1.0, 0.0], dtype=float)
    hrp_y = schema.hrp_height

    l_con = np.maximum(contacts[:, 0], contacts[:, 1]) >= 0.5
    r_con = np.maximum(contacts[:, 2], contacts[:, 3]) >= 0.5
    angles_seq = _body_angles_sequence(pos, scale)
    body_turns = [a[1] for a in angles_seq]

    hips_st = soma_pos_to_stage(pos[:, SOMA_INDEX["Hips"]], scale)
    base_hips_y = SOMA_REST_HIPS_HEIGHT_M * scale

    use_root_motion = bool(keep_root_motion and in_place_speed <= 0.0)
    root_origin = hips_st[0, [0, 2]].copy()

    # Precompute foot XZ anchors in stage space (then map to character space via stage_to_char)
    foot_stage: dict[str, np.ndarray] = {}
    is_onnx_src = str((soma_seq.get("source") or {}).get("kind", "")).startswith("motionbricks_onnx")
    for side, foot_idx, con_arr, rest_x in (
        ("right", SOMA_INDEX["RightFoot"], r_con, 0.5),
        ("left", SOMA_INDEX["LeftFoot"], l_con, -0.5),
    ):
        f_st = soma_pos_to_stage(pos[:, foot_idx], scale)
        f_rot = None if is_onnx_src else (np.asarray(rot[:, foot_idx], dtype=float) if rot is not None else None)
        xz, lift_arr, _ = _stabilize_foot_targets(
            n, fps, f_st, f_rot, con_arr, rest_x, loop, in_place_speed, use_root_motion, body_turns=body_turns
        )
        st_arr = np.column_stack([xz[:, 0], lift_arr, xz[:, 1]])
        foot_stage[side] = st_arr

    r15_joints = (
        "LowerTorso",
        "UpperTorso",
        "Head",
        "RightUpperArm",
        "RightLowerArm",
        "RightHand",
        "LeftUpperArm",
        "LeftLowerArm",
        "LeftHand",
        "RightUpperLeg",
        "RightLowerLeg",
        "RightFoot",
        "LeftUpperLeg",
        "LeftLowerLeg",
        "LeftFoot",
    )
    frames: dict[str, list[list[float]]] = {j: [] for j in r15_joints}
    root_track: list[list[float]] = []

    ankle_to_sole = abs(schema.ground_y - schema.chains["right_leg"].rest_pivots[2][1])
    is_rotation_turn = abs(body_turns[-1] - body_turns[0]) > 45.0 if body_turns else False

    arm_vecs: dict[str, np.ndarray] = {}
    for ch_key, sh_soma, wr_soma in (("right_arm", "RightArm", "RightHand"), ("left_arm", "LeftArm", "LeftHand")):
        raw_v = np.array(
            [pos[0 if (loop and k == n - 1) else k, SOMA_INDEX[wr_soma]] - pos[0 if (loop and k == n - 1) else k, SOMA_INDEX[sh_soma]] for k in range(n)],
            dtype=float,
        )
        if is_onnx_src and not loop and n >= 3:
            sm = raw_v.copy()
            sm[0] = 0.65 * raw_v[0] + 0.35 * raw_v[1]
            sm[-1] = 0.35 * raw_v[-2] + 0.65 * raw_v[-1]
            sm[1:-1] = 0.25 * raw_v[:-2] + 0.50 * raw_v[1:-1] + 0.25 * raw_v[2:]
            raw_v = sm
        arm_vecs[ch_key] = raw_v
    prev_arm_pole: dict[str, np.ndarray] = {}

    for i in range(n):
        idx = 0 if (loop and i == n - 1) else i
        pf = pos[idx]
        lean, turn, tilt = angles_seq[idx]

        # Clamp crouch depth on R15 so blocky 1.3x0.97 calf boxes stay clear of the floor line
        dy = float(np.clip(hips_st[idx, 1] - base_hips_y, -0.02 if is_rotation_turn else -0.08, 1.4))
        if use_root_motion:
            rx_st = float(hips_st[idx, 0] - root_origin[0])
            rz_st = float(hips_st[idx, 2] - root_origin[1])
            rx_ch, _, rz_ch = RS.stage_to_char([rx_st, 0.0, rz_st])
            root_track.append([0.0, 0.0, 0.0, 1.0, round(float(rx_ch), 5), 0.0, round(float(rz_ch), 5)])
            dx_ch, dz_ch = 0.0, 0.0
            foot_off_st = np.array([rx_st, 0.0, rz_st], dtype=float)
        else:
            dx_ch, dz_ch = 0.0, 0.0
            foot_off_st = np.zeros(3, dtype=float)

        R_torso = C.euler_mat((-lean * 0.45, -turn, -tilt * 0.45))
        R_upper = C.euler_mat((-lean * 0.55, 0.0, -tilt * 0.55))
        R_head = C.euler_mat((lean * 0.4, turn * 0.15, tilt * 0.4))
        frames["LowerTorso"].append(C.mat_quat(R_torso) + [round(dx_ch, 5), round(dy, 5), round(dz_ch, 5)])
        frames["UpperTorso"].append(C.mat_quat(R_upper) + [0.0, 0.0, 0.0])
        frames["Head"].append(C.mat_quat(R_head) + [0.0, 0.0, 0.0])

        R_chest = R_torso @ R_upper
        pelvis_ch = np.array([dx_ch, schema.rest_pos["LowerTorso"][1] + dy, dz_ch], dtype=float)
        chest_ch = pelvis_ch + R_torso @ (schema.rest_pos["UpperTorso"] - schema.rest_pos["LowerTorso"])

        # Arms 2-bone IK (parallel-transported elbow pole eliminates single-frame pole flips)
        for ch_key, u_name, l_name, h_name, sign_x in (
            ("right_arm", "RightUpperArm", "RightLowerArm", "RightHand", 1.0),
            ("left_arm", "LeftUpperArm", "LeftLowerArm", "LeftHand", -1.0),
        ):
            ch = schema.chains[ch_key]
            sh_piv = chest_ch + R_chest @ (ch.rest_pivots[0] - schema.rest_pos["UpperTorso"])
            arm_dir = soma_pos_to_char(arm_vecs[ch_key][i], scale)
            arm_loc = R_chest.T @ arm_dir
            if sign_x > 0.0:
                arm_loc[0] = max(0.20, float(arm_loc[0]))
            else:
                arm_loc[0] = min(-0.20, float(arm_loc[0]))
            u_loc = _unit(arm_loc)
            if loop:
                p_perp = np.array([0.95 * sign_x, -0.20, 0.30], dtype=float)
            else:
                base_pole = np.array([0.85 * sign_x, -0.20, 0.48], dtype=float)
                base_perp = base_pole - float(np.dot(base_pole, u_loc)) * u_loc
                if ch_key not in prev_arm_pole:
                    if float(np.linalg.norm(base_perp)) < 0.35:
                        fb_pole = np.array([0.0, -0.35, 0.94], dtype=float)
                        base_perp = fb_pole - float(np.dot(fb_pole, u_loc)) * u_loc
                    p_perp = _unit(base_perp)
                else:
                    prev_p = prev_arm_pole[ch_key]
                    p_perp = _unit(prev_p - float(np.dot(prev_p, u_loc)) * u_loc)
                    bp_norm = float(np.linalg.norm(base_perp))
                    if bp_norm >= 0.45:
                        bp_u = base_perp / bp_norm
                        if float(np.dot(bp_u, p_perp)) > 0.2:
                            p_perp = _unit(0.75 * p_perp + 0.25 * bp_u)
                prev_arm_pole[ch_key] = p_perp
            arm_dir = R_chest @ arm_loc
            reach = sum(ch.bone_lengths) * 0.96
            tgt = sh_piv + _unit(arm_dir) * min(reach, max(0.45, float(np.linalg.norm(arm_dir)) * 0.88))
            sol = IK.solve_two_bone_ik(
                sh_piv,
                tgt,
                ch.bone_lengths[0],
                ch.bone_lengths[1],
                pole_vec=R_chest @ p_perp,
                rest_upper_dir=down,
                rest_lower_dir=down,
            )
            frames[u_name].append(C.mat_quat(R_chest.T @ sol["R_upper"]) + [0.0, 0.0, 0.0])
            frames[l_name].append(C.mat_quat(sol["R_upper"].T @ sol["R_lower"]) + [0.0, 0.0, 0.0])
            frames[h_name].append([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])

        # Legs 2-bone IK with floor lock (knees point forward -Z in char space)
        net_turn = body_turns[-1] - body_turns[0] if body_turns else 0.0
        foot_yaw = body_turns[0] + net_turn * (i / max(n - 1, 1)) if is_rotation_turn else turn
        fy_rad = math.radians(foot_yaw)
        c_t, s_t = math.cos(fy_rad), math.sin(fy_rad)
        for side, ch_key, u_name, l_name, f_name, rest_x in (
            ("right", "right_leg", "RightUpperLeg", "RightLowerLeg", "RightFoot", 0.5),
            ("left", "left_leg", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot", -0.5),
        ):
            ch = schema.chains[ch_key]
            hip_piv = pelvis_ch + R_torso @ (ch.rest_pivots[0] - schema.rest_pos["LowerTorso"])
            f_rel_st = foot_stage[side][idx] - foot_off_st
            if is_rotation_turn and not use_root_motion:
                # Constant-rate turn keeps every planted foot < 0.08 studs/frame with zero diagonal calf clip
                f_rel_st = np.array([rest_x * c_t, foot_stage[side][idx, 1], -rest_x * s_t], dtype=float)
            ankle_st = np.array([f_rel_st[0], f_rel_st[1] + ankle_to_sole, f_rel_st[2]], dtype=float)
            sol = IK.solve_two_bone_ik(
                hip_piv,
                RS.stage_to_char(ankle_st, hrp_y=hrp_y),
                ch.bone_lengths[0],
                ch.bone_lengths[1],
                pole_vec=R_torso @ np.array([0.0, 0.0, -1.0], dtype=float),
                rest_upper_dir=down,
                rest_lower_dir=down,
                foot_floor_y=schema.ground_y + ankle_to_sole,
            )
            frames[u_name].append(C.mat_quat(R_torso.T @ sol["R_upper"]) + [0.0, 0.0, 0.0])
            frames[l_name].append(C.mat_quat(sol["R_upper"].T @ sol["R_lower"]) + [0.0, 0.0, 0.0])
            R_foot_world = C.euler_mat((0.0, -turn, 0.0)) if in_place_speed <= 0.0 else np.eye(3, dtype=float)
            frames[f_name].append(C.mat_quat(sol["R_lower"].T @ R_foot_world) + [0.0, 0.0, 0.0])

    clip: dict[str, Any] = {
        "schema": 1,
        "name": name,
        "rig": "R15",
        "fps": fps,
        "duration": times[-1],
        "loop": bool(loop),
        "priority": priority,
        "joints": {k: {"frames": v} for k, v in frames.items()},
        "times": times,
        "events": [],
        "source": {
            "kind": "motionbricks_r15",
            "upstream": soma_seq.get("source", {"kind": "motionbricks"}),
        },
    }
    if use_root_motion:
        clip["root"] = root_track
    if in_place_speed > 0.0:
        clip["locomotion"] = {
            "speed": round(float(in_place_speed), 3),
            "direction": [0.0, 0.0, -1.0],
            "cycle": round(float(times[-1]), 4),
        }

    # Guard against calf-box ground penetration when bent R15 legs dip past thin R15 feet
    rig_r15 = C.load_rig("R15", root=r15_root)
    root_arr = clip.get("root")
    for _pass in range(2):
        chk_frames = C.world_frames(clip, rig_r15)
        min_allowed = schema.ground_y - 0.025
        lifts = np.zeros(n, dtype=float)
        for i in range(n):
            low_calf = min(
                C.lowest(rig_r15, "RightLowerLeg", chk_frames[i]["RightLowerLeg"]),
                C.lowest(rig_r15, "LeftLowerLeg", chk_frames[i]["LeftLowerLeg"]),
            )
            if low_calf < min_allowed:
                lifts[i] = (min_allowed - low_calf) + 0.005
        max_lift = float(lifts.max())
        if max_lift <= 0.0:
            break
        if max_lift <= 0.12 and not loop:
            lifts[:] = max_lift
        else:
            for _ in range(3):
                for i in range(n):
                    prev_l = lifts[i - 1] if i > 0 else 0.0
                    next_l = lifts[i + 1] if i + 1 < n else 0.0
                    lifts[i] = max(lifts[i], 0.65 * prev_l, 0.65 * next_l)
            if loop and n >= 2:
                edge = max(lifts[0], lifts[-1])
                lifts[0] = lifts[-1] = edge
        for i in range(n):
            if lifts[i] > 1e-5:
                lt_fr = clip["joints"]["LowerTorso"]["frames"][i]
                lt_fr[5] = round(float(lt_fr[5]) + float(lifts[i]), 5)
        out_frames = C.world_frames(clip, rig_r15)
        net_turn = body_turns[-1] - body_turns[0] if body_turns else 0.0
        for i in range(n):
            idx = 0 if (loop and i == n - 1) else i
            _, turn, _ = angles_seq[idx]
            R_inv_root = C.quat_mat(root_arr[i][:4]).T if isinstance(root_arr, list) and i < len(root_arr) else np.eye(3, dtype=float)
            p_root = np.asarray(root_arr[i][4:7], dtype=float) if isinstance(root_arr, list) and i < len(root_arr) else np.zeros(3, dtype=float)
            M_lt_ch = np.eye(4, dtype=float)
            M_lt_ch[:3, :3] = R_inv_root @ out_frames[i]["LowerTorso"][:3, :3]
            M_lt_ch[:3, 3] = R_inv_root @ (out_frames[i]["LowerTorso"][:3, 3] - p_root)
            R_torso = M_lt_ch[:3, :3]
            pelvis_ch = M_lt_ch[:3, 3]
            if use_root_motion:
                foot_off_st = np.array([float(hips_st[idx, 0] - root_origin[0]), 0.0, float(hips_st[idx, 2] - root_origin[1])], dtype=float)
            else:
                foot_off_st = np.zeros(3, dtype=float)
            foot_yaw = body_turns[0] + net_turn * (i / max(n - 1, 1)) if is_rotation_turn else turn
            fy_rad = math.radians(foot_yaw)
            c_t, s_t = math.cos(fy_rad), math.sin(fy_rad)
            for side, ch_key, u_name, l_name, f_name, rest_x in (
                ("right", "right_leg", "RightUpperLeg", "RightLowerLeg", "RightFoot", 0.5),
                ("left", "left_leg", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot", -0.5),
            ):
                ch = schema.chains[ch_key]
                hip_piv = pelvis_ch + R_torso @ (ch.rest_pivots[0] - schema.rest_pos["LowerTorso"])
                f_rel_st = foot_stage[side][idx] - foot_off_st
                if is_rotation_turn and not use_root_motion:
                    f_rel_st = np.array([rest_x * c_t, foot_stage[side][idx, 1], -rest_x * s_t], dtype=float)
                ankle_st = np.array([f_rel_st[0], f_rel_st[1] + ankle_to_sole, f_rel_st[2]], dtype=float)
                sol = IK.solve_two_bone_ik(
                    hip_piv,
                    RS.stage_to_char(ankle_st, hrp_y=hrp_y),
                    ch.bone_lengths[0],
                    ch.bone_lengths[1],
                    pole_vec=R_torso @ np.array([0.0, 0.0, -1.0], dtype=float),
                    rest_upper_dir=down,
                    rest_lower_dir=down,
                    foot_floor_y=schema.ground_y + ankle_to_sole,
                )
                clip["joints"][u_name]["frames"][i] = C.mat_quat(R_torso.T @ sol["R_upper"]) + [0.0, 0.0, 0.0]
                clip["joints"][l_name]["frames"][i] = C.mat_quat(sol["R_upper"].T @ sol["R_lower"]) + [0.0, 0.0, 0.0]
                R_foot_world = C.euler_mat((0.0, -turn, 0.0)) if in_place_speed <= 0.0 else np.eye(3, dtype=float)
                clip["joints"][f_name]["frames"][i] = C.mat_quat(sol["R_lower"].T @ R_foot_world) + [0.0, 0.0, 0.0]

    # Soften any sharp 1-frame knee-extension snap (e.g. 30fps run toe-off kink > 14 deg)
    # without disturbing loop closure or planted foot contacts.
    if n >= 5:
        for knee_j in ("RightLowerLeg", "LeftLowerLeg"):
            k_fr = clip["joints"][knee_j]["frames"]
            for _sm in range(3):
                changed = False
                for i in range(1, n - 1):
                    q_prev = np.asarray(k_fr[i - 1][:4], dtype=float)
                    q_cur = np.asarray(k_fr[i][:4], dtype=float)
                    q_next = np.asarray(k_fr[i + 1][:4], dtype=float)
                    if float(np.dot(q_prev, q_cur)) < 0.0:
                        q_cur = -q_cur
                    if float(np.dot(q_cur, q_next)) < 0.0:
                        q_next = -q_next
                    q_mid = C.slerp(q_prev, q_next, 0.5)
                    dot_m = abs(float(np.dot(q_cur, q_mid)))
                    snap_deg = math.degrees(2.0 * math.acos(min(1.0, max(-1.0, dot_m))))
                    if snap_deg > 7.0:
                        q_bl = C.slerp(q_cur, q_mid, 0.35)
                        k_fr[i] = [round(float(v), 6) for v in q_bl] + list(k_fr[i][4:7])
                        changed = True
                if loop and n >= 3:
                    k_fr[-1] = list(k_fr[0])
                if not changed:
                    break
    return clip


def soma_to_custom_clip(
    soma_seq: dict[str, Any],
    rig: str | dict[str, Any],
    name: str = "MotionBricksCustom",
    chain_targets: dict[str, str] | None = None,
    root: str = ROOT,
) -> dict[str, Any]:
    """Retarget SOMA end-effectors onto arbitrary custom/creature FABRIK chains."""
    schema_root = _rig_root(root, rig) if isinstance(rig, str) else (root or ROOT)
    schema = RS.load_schema(rig, root=schema_root)
    pos = np.asarray(soma_seq["positions"], dtype=float)
    fps = int(soma_seq.get("fps", SOMA_FPS))
    n = len(pos)
    times = [round(i / fps, 6) for i in range(n)]
    scale = SOMA_TO_ROBLOX_SCALE

    default_map = chain_targets or {
        "right_arm": "RightHand",
        "left_arm": "LeftHand",
        "right_leg": "RightFoot",
        "left_leg": "LeftFoot",
        "tail": "Hips",
    }
    frames: dict[str, list[list[float]]] = {}
    for ch_name, ch in schema.chains.items():
        soma_j = default_map.get(ch_name, "RightHand")
        s_idx = SOMA_INDEX.get(soma_j, SOMA_INDEX["RightHand"])
        for j in ch.joints[:-1]:
            frames.setdefault(j, [])
        for i in range(n):
            tgt = soma_pos_to_char(pos[i, s_idx] - pos[i, 0], scale) + schema.rest_pos.get(schema.root, np.zeros(3))
            res = IK.solve_fabrik(ch.rest_pivots, tgt, ch.bone_lengths, pole_vec=ch.pole)
            R_parent = np.eye(3, dtype=float)
            for j_idx, j_name in enumerate(ch.joints[:-1]):
                R_world = res["rotations"][j_idx]
                R_loc = R_parent.T @ R_world
                frames[j_name].append(C.mat_quat(R_loc) + [0.0, 0.0, 0.0])
                R_parent = R_world

    return {
        "schema": 1,
        "name": name,
        "rig": schema.name,
        "fps": fps,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "joints": {k: {"frames": v} for k, v in frames.items()},
        "times": times,
        "events": [],
        "source": {"kind": "motionbricks_custom_fabrik", "chains": sorted(schema.chains)},
    }


# ---------------------------------------------------------------------------
# High-Level R6 <-> SOMA Neural In-Betweening & Transition Synthesis (v3.4)
# ---------------------------------------------------------------------------

_R6_JOINTS: tuple[str, ...] = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
_RUNNER_CACHE: dict[str, MotionBricksONNXRunner] = {}


def _get_cached_runner(root: str = ROOT, model_path: str | None = None) -> MotionBricksONNXRunner | None:
    """Return a cached MotionBricksONNXRunner if onnxruntime and local SOMA weights exist."""
    if ort is None:
        return None
    path = model_path or find_soma_onnx(root=root or ROOT)
    if not path or not os.path.isfile(path):
        return None
    key = os.path.abspath(path)
    runner = _RUNNER_CACHE.get(key)
    if runner is None:
        runner = MotionBricksONNXRunner(model_path=key, root=root or ROOT)
        _RUNNER_CACHE[key] = runner
    return runner


def _rot_to_euler_yxz_deg(R: np.ndarray) -> tuple[float, float, float]:
    """Decompose a 3x3 rotation matrix into approximate (pitch_x, yaw_y, roll_z) degrees."""
    r = np.asarray(R, dtype=float)
    sy = float(np.clip(-r[1, 2], -1.0, 1.0))
    pitch = math.degrees(math.asin(sy))
    yaw = math.degrees(math.atan2(r[0, 2], r[2, 2]))
    roll = math.degrees(math.atan2(r[1, 0], r[1, 1]))
    return pitch, yaw, roll


def _r6_frame_to_soma(W_frame: dict[str, np.ndarray], ground_y: float = -3.0) -> tuple[np.ndarray, np.ndarray]:
    """Encode one R6 world-frame pose dict into an anatomically valid SOMA 30-joint frame (meters)."""
    inv_scale = 1.0 / SOMA_TO_ROBLOX_SCALE
    M_t = np.asarray(W_frame["Torso"], dtype=float)
    R_t_char = M_t[:3, :3]
    p_t_char = M_t[:3, 3]

    # Hip midpoint sits at local [0, -1, 0] on Torso
    p_hips_char = (M_t @ np.array([0.0, -1.0, 0.0, 1.0], dtype=float))[:3]
    hips_y_m = max(0.35, float(p_hips_char[1] - ground_y) * inv_scale)
    # Character (+X right, +Y up, -Z fwd) -> SOMA (+X left, +Y up, +Z fwd)
    hips_pos = np.array([-float(p_hips_char[0]) * inv_scale, hips_y_m, -float(p_hips_char[2]) * inv_scale], dtype=float)

    # Convert Torso orientation to SOMA frame: R_soma = P * R_char * P
    R_t_soma = P_SOMA_TO_CHAR @ R_t_char @ P_SOMA_TO_CHAR
    t_pitch, t_yaw, t_roll = _rot_to_euler_yxz_deg(R_t_soma)
    pelvis_euler = (float(np.clip(t_pitch * 0.55, -55.0, 55.0)), float(t_yaw), float(np.clip(t_roll * 0.55, -45.0, 45.0)))
    spine_euler = (float(np.clip(t_pitch * 0.45, -45.0, 45.0)), 0.0, float(np.clip(t_roll * 0.45, -35.0, 35.0)))

    # Head relative rotation
    head_euler = (0.0, 0.0, 0.0)
    if "Head" in W_frame:
        R_h_loc = R_t_char.T @ np.asarray(W_frame["Head"], dtype=float)[:3, :3]
        R_h_soma = P_SOMA_TO_CHAR @ R_h_loc @ P_SOMA_TO_CHAR
        hp, hy, hr = _rot_to_euler_yxz_deg(R_h_soma)
        head_euler = (float(np.clip(hp, -45.0, 45.0)), float(np.clip(hy, -65.0, 65.0)), float(np.clip(hr, -35.0, 35.0)))

    def _arm_angles(part_name: str, sign_x: float) -> tuple[float, float, float]:
        if part_name not in W_frame:
            return 0.0, 12.0, 18.0
        M_a = np.asarray(W_frame[part_name], dtype=float)
        # Limb down direction (-Y) in Torso-local char frame
        d_char = R_t_char.T @ (-M_a[:3, 1])
        # Forward is -Z in char space, outward is sign_x * X, down is -Y
        fwd = float(-d_char[2])
        out = float(sign_x * d_char[0])
        down_c = float(-d_char[1])
        pitch = math.degrees(math.atan2(fwd, max(math.hypot(out, down_c), 1e-4) * (1.0 if down_c >= 0 else -1.0)))
        abduct = math.degrees(math.atan2(max(0.0, out), max(abs(down_c), 0.15)))
        # Infer elbow bend if R6 arm is tucked/slid inward toward Torso
        hand_loc = R_t_char.T @ ((M_a @ np.array([0.0, -1.0, 0.0, 1.0]))[:3] - p_t_char)
        sh_loc = np.array([sign_x * 1.5, 0.5, 0.0], dtype=float)
        reach = float(np.linalg.norm(hand_loc - sh_loc))
        elbow = float(np.clip((1.85 - reach) * 70.0 + 16.0, 10.0, 115.0))
        return float(np.clip(pitch, -140.0, 155.0)), float(np.clip(abduct, 5.0, 95.0)), elbow

    def _leg_angles(part_name: str, sign_x: float) -> tuple[float, float, float]:
        if part_name not in W_frame:
            return 0.0, 0.0, 6.0
        M_l = np.asarray(W_frame[part_name], dtype=float)
        d_char = R_t_char.T @ (-M_l[:3, 1])
        fwd = float(-d_char[2])
        out = float(sign_x * d_char[0])
        down_c = float(-d_char[1])
        hip_pitch = math.degrees(math.atan2(fwd, max(down_c, 0.05)))
        hip_out = math.degrees(math.atan2(out, max(abs(down_c), 0.15)))
        # Infer knee bend from leg upward tuck relative to torso hip socket
        sole_loc = R_t_char.T @ ((M_l @ np.array([0.0, -1.0, 0.0, 1.0]))[:3] - p_t_char)
        hip_loc = np.array([sign_x * 0.5, -1.0, 0.0], dtype=float)
        leg_dist = float(np.linalg.norm(sole_loc - hip_loc))
        knee = float(np.clip((2.0 - leg_dist) * 95.0 + 6.0, 4.0, 120.0))
        return float(np.clip(hip_pitch, -75.0, 115.0)), float(np.clip(hip_out, -25.0, 55.0)), knee

    r_ap, r_ab, r_el = _arm_angles("Right Arm", 1.0)
    l_ap, l_ab, l_el = _arm_angles("Left Arm", -1.0)
    r_hp, r_ho, r_kn = _leg_angles("Right Leg", 1.0)
    l_hp, l_ho, l_kn = _leg_angles("Left Leg", -1.0)

    return _soma_pose_from_angles(
        hips_pos=hips_pos,
        pelvis_euler=pelvis_euler,
        spine_euler=spine_euler,
        head_euler=head_euler,
        r_arm_pitch=r_ap,
        r_arm_abduct=r_ab,
        r_elbow=r_el,
        l_arm_pitch=l_ap,
        l_arm_abduct=l_ab,
        l_elbow=l_el,
        r_hip_pitch=r_hp,
        r_hip_out=r_ho,
        r_knee=r_kn,
        l_hip_pitch=l_hp,
        l_hip_out=l_ho,
        l_knee=l_kn,
    )


def r6_clip_frames_to_soma(
    clip: dict[str, Any],
    frame_indices: list[int],
    rig: dict[str, Any] | None = None,
    root: str = ROOT,
) -> tuple[np.ndarray, np.ndarray]:
    """Convert selected frames of an R6 clip into SOMA 30-joint (positions [K,30,3], rotations [K,30,3,3])."""
    r6_rig = rig or C.load_rig("R6", root=_rig_root(root, "R6"))
    W = C.world_frames(clip, r6_rig)
    ground_y = float(C.rest_ground(r6_rig, C.feet_of(r6_rig)) or -3.0)
    n = len(W)
    pos_list, rot_list = [], []
    for raw_i in frame_indices:
        idx = max(0, min(n - 1, int(raw_i)))
        p_f, r_f = _r6_frame_to_soma(W[idx], ground_y=ground_y)
        pos_list.append(p_f)
        rot_list.append(r_f)
    return np.stack(pos_list, axis=0), np.stack(rot_list, axis=0)


def _sample_r6_indices_at_30hz(clip: dict[str, Any], count: int, from_end: bool) -> list[int]:
    """Pick ``count`` frame indices spaced at ~30 Hz from the tail or head of an R6 clip."""
    n = len(clip.get("times") or [])
    if n <= 1:
        return [0] * count
    fps = float(clip.get("fps") or 60.0)
    step = max(1.0, fps / float(SOMA_FPS))
    if from_end:
        idxs = [max(0, min(n - 1, int(round((n - 1) - (count - 1 - k) * step)))) for k in range(count)]
    else:
        idxs = [max(0, min(n - 1, int(round(k * step)))) for k in range(count)]
    return idxs


def _resample_r6_clip_frames(clip: dict[str, Any], n_frames: int, fps: int = 60) -> dict[str, Any]:
    """Resample an R6 clip to an exact frame count at ``fps`` via SLERP + linear position interp."""
    n_out = max(2, int(n_frames))
    fps_i = max(1, int(fps))
    out = dict(clip)
    out["fps"] = fps_i
    out["times"] = [round(i / float(fps_i), 6) for i in range(n_out)]
    out["duration"] = out["times"][-1]
    joints_in = clip.get("joints") or {}
    joints_out: dict[str, dict[str, list[list[float]]]] = {}
    rest_f = np.array([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0], dtype=float)
    for j in sorted(set(_R6_JOINTS) | set(joints_in.keys())):
        raw = joints_in.get(j, {}).get("frames") or []
        if not raw:
            joints_out[j] = {"frames": [rest_f.tolist() for _ in range(n_out)]}
            continue
        arr = np.asarray(raw, dtype=float)
        src_n = len(arr)
        frames_j: list[list[float]] = []
        prev_q: np.ndarray | None = None
        for i in range(n_out):
            u = (i / float(n_out - 1)) * (src_n - 1) if src_n > 1 else 0.0
            i0 = min(int(math.floor(u)), max(0, src_n - 2))
            i1 = min(i0 + 1, src_n - 1)
            w = u - i0
            q = np.asarray(C.slerp(arr[i0, :4], arr[i1, :4], w), dtype=float)
            qn = float(np.linalg.norm(q))
            q = q / qn if qn > 1e-9 else np.array([0.0, 0.0, 0.0, 1.0])
            if prev_q is not None and float(np.dot(q, prev_q)) < 0.0:
                q = -q
            prev_q = q
            p = arr[i0, 4:7] * (1.0 - w) + arr[i1, 4:7] * w
            frames_j.append([round(float(v), 6) for v in q] + [round(float(v), 5) for v in p])
        joints_out[j] = {"frames": frames_j}
    out["joints"] = joints_out
    out.pop("root", None)
    return out


def _blend_r6_endpoints(
    trans_clip: dict[str, Any],
    clip_a: dict[str, Any],
    clip_b: dict[str, Any],
    blend_edges: int = 3,
) -> dict[str, Any]:
    """Smoothly anchor transition frame 0 to ``clip_a[-1]`` and frame -1 to ``clip_b[0]``."""
    n = len(trans_clip.get("times") or [])
    if n < 2 or blend_edges <= 0:
        return trans_clip
    k_edge = min(int(blend_edges), max(1, n // 3))
    for j in _R6_JOINTS:
        fr = trans_clip["joints"].get(j, {}).get("frames")
        fa = (clip_a.get("joints") or {}).get(j, {}).get("frames")
        fb = (clip_b.get("joints") or {}).get(j, {}).get("frames")
        if not fr or not fa or not fb:
            continue
        arr = np.asarray(fr, dtype=float)
        start_pose = np.asarray(fa[-1], dtype=float)
        end_pose = np.asarray(fb[0], dtype=float)
        for i in range(k_edge):
            u = i / float(k_edge)
            w = 1.0 - u * u * (3.0 - 2.0 * u)
            arr[i, :4] = C.slerp(arr[i, :4], start_pose[:4], w)
            arr[i, 4:7] = arr[i, 4:7] * (1.0 - w) + start_pose[4:7] * w
        for i in range(k_edge):
            idx = n - k_edge + i
            u = (i + 1) / float(k_edge)
            w = u * u * (3.0 - 2.0 * u)
            arr[idx, :4] = C.slerp(arr[idx, :4], end_pose[:4], w)
            arr[idx, 4:7] = arr[idx, 4:7] * (1.0 - w) + end_pose[4:7] * w
        arr[0] = start_pose
        arr[-1] = end_pose
        # Keep hemisphere continuity across entire track
        for i in range(1, n):
            if float(np.dot(arr[i, :4], arr[i - 1, :4])) < 0.0:
                arr[i, :4] = -arr[i, :4]
        trans_clip["joints"][j]["frames"] = [
            [round(float(v), 6) for v in row[:4]] + [round(float(v), 5) for v in row[4:7]]
            for row in arr
        ]
    return trans_clip


def inbetween_r6_clips(
    clip_a: dict[str, Any],
    clip_b: dict[str, Any],
    n_frames: int = 24,
    root: str = ROOT,
    *,
    name: str | None = None,
    fps: int = 60,
    backend: str = "cpu",
    blend_edges: int = 3,
    runner: MotionBricksONNXRunner | None = None,
) -> dict[str, Any]:
    """Generate a dense 60Hz R6 transition between ``clip_a`` and ``clip_b`` using real MotionBricks ONNX.

    Invokes ``MotionBricksONNXRunner`` on ``mmm_v6_soma_fp32.onnx`` when available (setting
    ``source["onnx_used"] = True`` and ``source["quality_tier"] = "tier2_local_neural"``),
    upsamples SOMA 30Hz -> 60Hz cleanly, and anchors both endpoints onto ``clip_a[-1]`` / ``clip_b[0]``.
    """
    rig_root = _rig_root(root, "R6")
    r6_rig = C.load_rig("R6", root=rig_root)
    n_out = max(4, int(n_frames))
    fps_i = max(30, int(fps))

    ctx_idx = _sample_r6_indices_at_30hz(clip_a, SOMA_CONTEXT_FRAMES, from_end=True)
    tgt_idx = _sample_r6_indices_at_30hz(clip_b, 2, from_end=False)
    ctx_p, ctx_r = r6_clip_frames_to_soma(clip_a, ctx_idx, rig=r6_rig, root=rig_root)
    tgt_p, tgt_r = r6_clip_frames_to_soma(clip_b, tgt_idx, rig=r6_rig, root=rig_root)

    # Map desired 60Hz frame count to SOMA 30Hz token count (4*tok - 6 valid frames)
    target_30 = max(18, min(SOMA_MAX_VALID_FRAMES, int(round(n_out * (float(SOMA_FPS) / float(fps_i))))))
    tok_center = max(SOMA_MIN_TOKENS, min(SOMA_MAX_TOKENS, int(round((target_30 + 2 * SOMA_BOUNDARY_FRAMES) / float(SOMA_FRAMES_PER_TOKEN)))))
    allowed_tokens = sorted({max(SOMA_MIN_TOKENS, tok_center - 1), tok_center, min(SOMA_MAX_TOKENS, tok_center + 1)})

    active_runner = runner if runner is not None else _get_cached_runner(root=root or ROOT)
    onnx_used = False
    pred_tokens = tok_center
    model_path = None
    if active_runner is not None:
        soma_seq = active_runner.infer_segment(ctx_p, ctx_r, tgt_p, tgt_r, allowed_tokens=allowed_tokens)
        onnx_used = True
        pred_tokens = int(soma_seq.get("num_tokens", tok_center))
        model_path = active_runner.model_path
    else:
        # Tier-0 offline fallback only when local ONNX weights are absent
        n_fb = max(6, target_30)
        pos_fb = np.zeros((n_fb, len(SOMA_JOINTS), 3), dtype=float)
        rot_fb = np.zeros((n_fb, len(SOMA_JOINTS), 3, 3), dtype=float)
        for i in range(n_fb):
            u = i / float(max(n_fb - 1, 1))
            w = u * u * (3.0 - 2.0 * u)
            pos_fb[i] = ctx_p[-1] * (1.0 - w) + tgt_p[0] * w
            for j in range(len(SOMA_JOINTS)):
                qa = C.mat_quat(ctx_r[-1, j])
                qb = C.mat_quat(tgt_r[0, j])
                rot_fb[i, j] = C.quat_mat(C.slerp(qa, qb, w))
        soma_seq = {
            "schema": 1,
            "fps": SOMA_FPS,
            "joint_names": list(SOMA_JOINTS),
            "positions": pos_fb,
            "rotations": rot_fb,
            "root_pos": pos_fb[:, 0].copy(),
            "foot_contacts": np.ones((n_fb, 4), dtype=float),
            "source": {"kind": "motionbricks_tier0_inbetween"},
        }

    trans_name = name or f"{clip_a.get('name', 'ClipA')}_to_{clip_b.get('name', 'ClipB')}"
    raw_r6 = soma_to_r6_controllers(
        soma_seq,
        name=trans_name,
        loop=False,
        priority=str(clip_a.get("priority") or "Action"),
        in_place_speed=0.0,
        keep_root_motion=False,
        backend=backend,
        root=rig_root,
    )
    trans_60 = _resample_r6_clip_frames(raw_r6, n_frames=n_out, fps=fps_i)
    _blend_r6_endpoints(trans_60, clip_a, clip_b, blend_edges=blend_edges)

    trans_60["schema"] = 1
    trans_60["name"] = trans_name
    trans_60["rig"] = "R6"
    trans_60["loop"] = False
    trans_60["events"] = []
    trans_60["source"] = {
        "kind": "motionbricks_onnx_inbetween" if onnx_used else "motionbricks_tier0_inbetween",
        "engine": "motionbricks",
        "onnx_used": bool(onnx_used),
        "quality_tier": "tier2_local_neural" if onnx_used else "tier0_offline_fallback",
        "model_path": model_path,
        "pred_num_tokens": int(pred_tokens),
        "soma_frames_30hz": int(len(soma_seq["positions"])),
        "n_frames": int(n_out),
        "fps": int(fps_i),
        "from_clip": str(clip_a.get("name") or ""),
        "to_clip": str(clip_b.get("name") or ""),
    }
    return trans_60


def synthesize_r6_transition(
    clip_a: dict[str, Any],
    clip_b: dict[str, Any],
    n_frames: int = 24,
    name: str | None = None,
    chain: bool = True,
    fps: int = 60,
    backend: str = "cpu",
    root: str = ROOT,
    runner: MotionBricksONNXRunner | None = None,
) -> dict[str, Any]:
    """Synthesize a neural MotionBricks R6 transition, optionally chaining ``clip_a + trans + clip_b``."""
    trans = inbetween_r6_clips(
        clip_a,
        clip_b,
        n_frames=n_frames,
        root=root,
        name=name,
        fps=fps,
        backend=backend,
        runner=runner,
    )
    if not chain:
        return trans

    fps_i = max(30, int(fps))
    n_a = max(2, int(round(float((clip_a.get("times") or [0.0])[-1]) * fps_i)) + 1)
    n_b = max(2, int(round(float((clip_b.get("times") or [0.0])[-1]) * fps_i)) + 1)
    ca = _resample_r6_clip_frames(clip_a, n_frames=n_a, fps=fps_i)
    cb = _resample_r6_clip_frames(clip_b, n_frames=n_b, fps=fps_i)

    # Drop duplicate boundary frames at seams (trans[0] == ca[-1], trans[-1] == cb[0])
    trans_inner_n = max(0, len(trans["times"]) - 2)
    total_n = n_a + trans_inner_n + n_b
    times = [round(i / float(fps_i), 6) for i in range(total_n)]

    joints: dict[str, dict[str, list[list[float]]]] = {}
    for j in _R6_JOINTS:
        fa = ca["joints"][j]["frames"]
        ft = trans["joints"][j]["frames"][1:-1] if trans_inner_n > 0 else []
        fb = cb["joints"][j]["frames"]
        seq = [list(r) for r in fa] + [list(r) for r in ft] + [list(r) for r in fb]
        # Ensure quaternion hemisphere continuity across seams
        for i in range(1, len(seq)):
            if sum(seq[i][c] * seq[i - 1][c] for c in range(4)) < 0.0:
                seq[i][:4] = [-seq[i][c] for c in range(4)]
        joints[j] = {"frames": seq}

    events: list[dict[str, Any]] = []
    for ev in clip_a.get("events") or []:
        if isinstance(ev, dict):
            events.append(dict(ev))
    b_offset_s = (n_a + trans_inner_n) / float(fps_i)
    for ev in clip_b.get("events") or []:
        if isinstance(ev, dict):
            ev2 = dict(ev)
            if "t" in ev2:
                ev2["t"] = round(float(ev2["t"]) + b_offset_s, 4)
            events.append(ev2)

    out_name = name or f"{clip_a.get('name', 'ClipA')}_{clip_b.get('name', 'ClipB')}_Chained"
    return {
        "schema": 1,
        "name": out_name,
        "rig": "R6",
        "fps": fps_i,
        "duration": times[-1],
        "loop": False,
        "priority": str(clip_a.get("priority") or "Action"),
        "joints": joints,
        "times": times,
        "events": events,
        "source": {
            **trans["source"],
            "kind": "motionbricks_onnx_chained" if trans["source"]["onnx_used"] else "motionbricks_tier0_chained",
            "chained": True,
            "clip_a_frames": n_a,
            "transition_frames": int(n_frames),
            "clip_b_frames": n_b,
        },
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] == "check":
        print(json.dumps(check_environment(), indent=1))
        return 0

    cmd = args[0]
    if cmd == "inbetween-r6":
        if len(args) < 3 or "--out" not in args:
            print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: motionbricks_bridge.py inbetween-r6 <clip_a.json> <clip_b.json> --out <clip.json> [--frames 24] [--chain]"}))
            return 2
        with open(args[1], encoding="utf-8") as fh:
            ca = json.load(fh)
        with open(args[2], encoding="utf-8") as fh:
            cb = json.load(fh)
        out_path = args[args.index("--out") + 1]
        n_frames = int(args[args.index("--frames") + 1]) if "--frames" in args else 24
        name = args[args.index("--name") + 1] if "--name" in args else os.path.splitext(os.path.basename(out_path))[0].split(".")[0]
        chain = "--chain" in args
        clip = synthesize_r6_transition(ca, cb, n_frames=n_frames, name=name, chain=chain)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(clip, fh, indent=1)
        print(json.dumps({
            "schema": 1,
            "status": "pass",
            "out": out_path,
            "rig": clip["rig"],
            "frames": len(clip["times"]),
            "onnx_used": clip["source"]["onnx_used"],
            "quality_tier": clip["source"]["quality_tier"],
        }))
        return 0

    if cmd not in ("retarget", "inbetween") or len(args) < 2 or "--out" not in args:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: motionbricks_bridge.py check | retarget <in> --rig R6|R15 --out <clip.json> | inbetween <spec.json> --rig R6|R15 --out <clip.json> | inbetween-r6 <a.json> <b.json> --out <clip.json>"}))
        return 2

    src = args[1]
    out_path = args[args.index("--out") + 1]
    rig = args[args.index("--rig") + 1] if "--rig" in args else "R6"
    name = args[args.index("--name") + 1] if "--name" in args else os.path.splitext(os.path.basename(out_path))[0].split(".")[0]
    backend = "cpu" if "--cpu" in args else "auto"

    if cmd == "retarget":
        seq = load_soma_sequence(src)
    else:
        with open(src, encoding="utf-8") as fh:
            spec = json.load(fh)
        seq = synthesize_soma_inbetween(spec)

    if rig.upper() == "R15":
        clip = soma_to_r15_clip(seq, name=name)
    elif rig.upper() == "R6":
        clip = soma_to_r6_controllers(seq, name=name, backend=backend)
    else:
        clip = soma_to_custom_clip(seq, rig=rig, name=name)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(clip, fh, indent=1)
    print(json.dumps({"schema": 1, "status": "pass", "out": out_path, "rig": clip["rig"], "frames": len(clip["times"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
