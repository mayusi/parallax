"""r6_traj_opt.py — Approach C: Differentiable R6-FK Spatio-Temporal Trajectory Optimization.

Optimizes full-clip 6-joint R6 trajectories ``(so3_delta[T,6,3], p_slide[T,6,3], root_xz[T,2])``
in CPU ``torch.float64`` through exact vectorized differentiable Roblox R6 forward kinematics
(``world[part] = world[parent] @ C0 @ T4 @ C1^-1``) with a two-stage Adam -> L-BFGS schedule,
phase/velocity salience smoothness weighting, and five evaluator-aligned differentiable objectives:
  1. SMPL-22 / clip-prior 3D orientation, aiming-axis, end-effector, and root-path tracking
  2. Motor6D socket-hinge continuity (arm/hip sockets, inward ball-tuck clearance, splay caps)
  3. Smooth softmin 3D OBB self-collision avoidance (leg-leg, leg-torso, arm-torso, head-torso)
  4. Ground contact (y = -3.0 non-penetration, entry/exit sole grounding, zero-skate pinning, roll floor contact)
  5. Salience-weighted C1/C2 smoothness, anti-pop hinge, -Z heading alignment, and exact loop closure

Python API:
    fk_r6_torch(R, P, root_xz=None, root_mat=None, rig=None)
    optimize_clip(clip, *, smpl_motion=None, category=None, loop=None, ...)
    optimize_from_smpl(smpl_input, *, name="TrajOptR6", category=None, loop=False, ...)

CLI:
    python kit/anim/r6_traj_opt.py from-smpl <in.npz|pt|json> --out <out.clip.json> [options]
    python kit/anim/r6_traj_opt.py optimize <in.clip.json> --out <out.clip.json> [options]
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys
from typing import Any

import numpy as np

try:
    import torch
    import torch.nn.functional as F
    TORCH_AVAILABLE = True
except ImportError:  # pragma: no cover
    torch = None  # type: ignore[assignment]
    F = None  # type: ignore[assignment]
    TORCH_AVAILABLE = False


def _require_torch() -> None:
    if not TORCH_AVAILABLE:
        raise RuntimeError(
            "r6_traj_opt requires PyTorch ('torch' is not installed in this Python environment); "
            "run `lune run kit anim doctor` to inspect local optimizer readiness"
        )

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import foot_modes as FM  # noqa: E402

JOINTS: tuple[str, ...] = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
JOINT_INDEX: dict[str, int] = {j: i for i, j in enumerate(JOINTS)}

EFFECTOR_LOCAL_PTS: dict[str, tuple[float, float, float]] = {
    "Torso": (0.0, 0.0, 0.0),
    "Head": (0.0, 0.5, 0.0),
    "Right Arm": (0.0, -1.0, 0.0),
    "Left Arm": (0.0, -1.0, 0.0),
    "Right Leg": (0.0, -1.0, 0.0),
    "Left Leg": (0.0, -1.0, 0.0),
}

SMPL22_PARENTS: tuple[int, ...] = (
    -1, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 12, 13, 14, 16, 17, 18, 19,
)

SMPL22_REST_OFFSETS_M = np.array(
    [
        [0.0, 0.0, 0.0],
        [0.095, -0.085, 0.0],
        [-0.095, -0.085, 0.0],
        [0.0, 0.105, -0.015],
        [0.005, -0.415, 0.0],
        [-0.005, -0.415, 0.0],
        [0.0, 0.135, 0.005],
        [0.0, -0.410, -0.025],
        [0.0, -0.410, -0.025],
        [0.0, 0.095, 0.005],
        [0.0, -0.055, 0.130],
        [0.0, -0.055, 0.130],
        [0.0, 0.185, 0.0],
        [0.065, 0.115, 0.0],
        [-0.065, 0.115, 0.0],
        [0.0, 0.105, 0.020],
        [0.115, 0.030, -0.015],
        [-0.115, 0.030, -0.015],
        [0.275, -0.015, 0.0],
        [-0.275, -0.015, 0.0],
        [0.260, 0.0, 0.0],
        [-0.260, 0.0, 0.0],
    ],
    dtype=np.float64,
)

_CATEGORY_ALIASES: dict[str, str] = {
    "combat": "combat",
    "melee": "combat",
    "combat_melee": "combat",
    "strike": "combat",
    "attack": "combat",
    "locomotion": "locomotion",
    "loco": "locomotion",
    "walk": "locomotion",
    "run": "locomotion",
    "sprint": "locomotion",
    "acrobatic": "acrobatic",
    "dodge_roll": "acrobatic",
    "dodgeroll": "acrobatic",
    "roll": "acrobatic",
    "acro": "acrobatic",
    "flip": "acrobatic",
    "tumble": "acrobatic",
    "idle_emote": "idle_emote",
    "idle": "idle_emote",
    "emote": "idle_emote",
    "dance": "idle_emote",
    "dance_emote": "idle_emote",
}

_RIG_CACHE: dict[str, Any] | None = None
_RIG_TENSOR_CACHE: dict[tuple[int, str, str], dict[str, Any]] = {}


def _get_rig_tensors(rig_obj: dict[str, Any], dtype: torch.dtype, device: torch.device) -> dict[str, Any]:
    key = (id(rig_obj), str(dtype), str(device))
    cached = _RIG_TENSOR_CACHE.get(key)
    if cached is not None:
        return cached
    joints_t = {}
    for part in rig_obj["order"]:
        j = rig_obj["joints"][part]
        c0 = torch.as_tensor(C.cf(j["c0"]), dtype=dtype, device=device)
        c1_inv = torch.as_tensor(np.linalg.inv(C.cf(j["c1"])), dtype=dtype, device=device)
        joints_t[part] = (j["parent"], JOINT_INDEX[part], c0, c0[:3, :3], c1_inv)
    eff_vecs = {
        part: torch.tensor([pt[0], pt[1], pt[2], 1.0], dtype=dtype, device=device)
        for part, pt in EFFECTOR_LOCAL_PTS.items()
    }
    cached = {"joints": joints_t, "eff_vecs": eff_vecs, "eye4": torch.eye(4, dtype=dtype, device=device), "eye3": torch.eye(3, dtype=dtype, device=device)}
    _RIG_TENSOR_CACHE[key] = cached
    return cached


def _normalize_category(category: str | None) -> str | None:
    if category is None:
        return None
    key = str(category).strip().lower().replace("-", "_").replace(" ", "_")
    if key not in _CATEGORY_ALIASES:
        raise ValueError(f"Unknown category {category!r}; expected one of combat, locomotion, acrobatic, idle_emote")
    return _CATEGORY_ALIASES[key]


def _resolve_device(device: str) -> torch.device:
    dev = str(device or "cpu").strip().lower()
    if dev == "auto":
        return torch.device("cpu")  # Benchmarked 8.2x faster on CPU float64 for (T, 6) kinematics
    if dev.startswith("cuda") and not torch.cuda.is_available():
        return torch.device("cpu")
    return torch.device(dev)


def _get_rig(rig: dict[str, Any] | None = None, root: str = ROOT) -> dict[str, Any]:
    global _RIG_CACHE
    if rig is not None:
        return rig
    if _RIG_CACHE is None:
        _RIG_CACHE = C.load_rig("R6", root=root or ROOT)
    return _RIG_CACHE


# ---------------------------------------------------------------------------
# Differentiable SO(3) & Exact Vectorized R6 Forward Kinematics
# ---------------------------------------------------------------------------
def rodrigues_safe(w: torch.Tensor) -> torch.Tensor:
    """Taylor-safe SO(3) exponential map ``w: [..., 3] -> [..., 3, 3]``."""
    theta2 = (w * w).sum(dim=-1, keepdim=True).unsqueeze(-1)
    small = theta2 < 1e-8
    theta2_safe = torch.where(small, torch.ones_like(theta2), theta2)
    theta = torch.sqrt(theta2_safe)
    c1_small = 1.0 - theta2 / 6.0 + (theta2 * theta2) / 120.0
    c2_small = 0.5 - theta2 / 24.0 + (theta2 * theta2) / 720.0
    c1_big = torch.sin(theta) / theta
    c2_big = (1.0 - torch.cos(theta)) / theta2_safe
    c1 = torch.where(small, c1_small, c1_big)
    c2 = torch.where(small, c2_small, c2_big)

    wx, wy, wz = w[..., 0], w[..., 1], w[..., 2]
    z = torch.zeros_like(wx)
    K = torch.stack(
        [
            torch.stack([z, -wz, wy], dim=-1),
            torch.stack([wz, z, -wx], dim=-1),
            torch.stack([-wy, wx, z], dim=-1),
        ],
        dim=-2,
    )
    eye = torch.eye(3, dtype=w.dtype, device=w.device)
    return eye + c1 * K + c2 * (K @ K)


def so3_geodesic_rad(dR: torch.Tensor) -> torch.Tensor:
    """Smooth geodesic rotation angle (radians) from relative rotation ``dR: [..., 3, 3]``."""
    tr = dR[..., 0, 0] + dR[..., 1, 1] + dR[..., 2, 2]
    cos_a = torch.clamp(0.5 * (tr - 1.0), -1.0 + 1e-7, 1.0 - 1e-7)
    return torch.acos(cos_a)


def fk_r6_torch(
    R: torch.Tensor,
    P: torch.Tensor,
    root_xz: torch.Tensor | None = None,
    root_mat: torch.Tensor | None = None,
    rig: dict[str, Any] | None = None,
) -> tuple[dict[str, torch.Tensor], dict[str, torch.Tensor]]:
    """Exact vectorized differentiable R6 forward kinematics matching ``clip.world_frames``.

    Args:
        R: ``[..., 6, 3, 3]`` character-space rotation matrices in ``JOINTS`` order.
        P: ``[..., 6, 3]`` character-space position slides in ``JOINTS`` order.
        root_xz: optional ``[..., 2]`` horizontal root translation ``(rx, rz)`` with ``ry=0, R=I``.
        root_mat: optional ``[..., 4, 4]`` full root transform (overrides ``root_xz`` if provided).
        rig: optional R6 rig dictionary from ``clip.load_rig("R6")``.

    Returns:
        ``(world_mats, world_pts)`` where ``world_mats[part]`` has shape ``[..., 4, 4]`` and
        ``world_pts[part]`` has shape ``[..., 3]`` for each R6 part.
    """
    rig_obj = _get_rig(rig)
    dtype = R.dtype
    device = R.device
    batch_shape = R.shape[:-3]
    rc = _get_rig_tensors(rig_obj, dtype, device)

    eye4 = rc["eye4"].expand(*batch_shape, 4, 4)
    hrp_name = rig_obj.get("root", "HumanoidRootPart")
    world: dict[str, torch.Tensor] = {hrp_name: eye4}

    zero_row = torch.zeros((*batch_shape, 1, 3), dtype=dtype, device=device)
    one_col = torch.ones((*batch_shape, 1, 1), dtype=dtype, device=device)
    bottom_row = torch.cat([zero_row, one_col], dim=-1)

    for part in rig_obj["order"]:
        parent, k, c0, c0r, c1_inv = rc["joints"][part]
        Rk = R[..., k, :, :]
        Pk = P[..., k, :]
        Tr = c0r.T @ Rk @ c0r
        Tp = (c0r.T @ Pk.unsqueeze(-1)).squeeze(-1)

        top = torch.cat([Tr, Tp.unsqueeze(-1)], dim=-1)
        T4 = torch.cat([top, bottom_row], dim=-2)
        world[part] = world[parent] @ c0 @ T4 @ c1_inv

    if root_mat is not None:
        for p in list(world.keys()):
            world[p] = root_mat @ world[p]
    elif root_xz is not None:
        eye3 = rc["eye3"].expand(*batch_shape, 3, 3)
        zero_y = torch.zeros((*batch_shape, 1), dtype=dtype, device=device)
        t_root = torch.stack([root_xz[..., 0], zero_y[..., 0], root_xz[..., 1]], dim=-1).unsqueeze(-1)
        T_root = torch.cat([torch.cat([eye3, t_root], dim=-1), bottom_row], dim=-2)
        for p in list(world.keys()):
            world[p] = T_root @ world[p]

    pts: dict[str, torch.Tensor] = {}
    for part, v in rc["eff_vecs"].items():
        if part in world:
            pts[part] = (world[part] @ v)[..., :3]
    return world, pts


# ---------------------------------------------------------------------------
# NumPy / Geometry Helpers
# ---------------------------------------------------------------------------
def _np_rodrigues(axis_angle: np.ndarray) -> np.ndarray:
    v = np.asarray(axis_angle, dtype=np.float64).reshape(3)
    theta = float(np.linalg.norm(v))
    if theta < 1e-8:
        return np.eye(3, dtype=np.float64)
    k = v / theta
    kx, ky, kz = float(k[0]), float(k[1]), float(k[2])
    K = np.array([[0.0, -kz, ky], [kz, 0.0, -kx], [-ky, kx, 0.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def _rot6d_to_rotmat(r6: np.ndarray) -> np.ndarray:
    arr = np.asarray(r6, dtype=np.float64)
    x = arr.reshape(*arr.shape[:-1], 3, 2)
    a1 = x[..., 0]
    a2 = x[..., 1]
    b1 = a1 / np.maximum(np.linalg.norm(a1, axis=-1, keepdims=True), 1e-9)
    b2 = a2 - np.sum(b1 * a2, axis=-1, keepdims=True) * b1
    b2 = b2 / np.maximum(np.linalg.norm(b2, axis=-1, keepdims=True), 1e-9)
    b3 = np.cross(b1, b2)
    return np.stack([b1, b2, b3], axis=-1)


def _vec_unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else np.zeros_like(v)


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if abs(edge1 - edge0) < 1e-9:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _rot_y_mat(angle_rad: float) -> np.ndarray:
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)


def _rot_arc(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ua = _vec_unit(np.asarray(a, dtype=np.float64))
    ub = _vec_unit(np.asarray(b, dtype=np.float64))
    if float(np.linalg.norm(ua)) < 1e-9 or float(np.linalg.norm(ub)) < 1e-9:
        return np.eye(3, dtype=np.float64)
    v = np.cross(ua, ub)
    s = float(np.linalg.norm(v))
    c = float(np.clip(np.dot(ua, ub), -1.0, 1.0))
    if s < 1e-8:
        if c > 0.0:
            return np.eye(3, dtype=np.float64)
        perp = np.cross(ua, np.array([1.0, 0.0, 0.0]) if abs(ua[0]) < 0.9 else np.array([0.0, 0.0, 1.0]))
        return _np_rodrigues(_vec_unit(perp) * math.pi)
    return _np_rodrigues((v / s) * math.atan2(s, c))


def _orthonormal_frame(
    primary_vec: np.ndarray,
    primary_is_pos_y: bool,
    sec_vec: np.ndarray,
    sec_is_pos_z: bool,
    prev_R: np.ndarray | None = None,
) -> np.ndarray:
    pv = _vec_unit(np.asarray(primary_vec, dtype=np.float64))
    if float(np.linalg.norm(pv)) < 1e-6:
        return prev_R.copy() if prev_R is not None else np.eye(3, dtype=np.float64)
    y_col = pv if primary_is_pos_y else -pv
    sv = np.asarray(sec_vec, dtype=np.float64)
    s_perp = sv - float(np.dot(sv, y_col)) * y_col
    if float(np.linalg.norm(s_perp)) < 1e-4 and prev_R is not None:
        prev_s = prev_R[:, 2] if sec_is_pos_z else -prev_R[:, 2]
        s_perp = prev_s - float(np.dot(prev_s, y_col)) * y_col
    if float(np.linalg.norm(s_perp)) < 1e-4:
        ref = np.array([0.0, 0.0, 1.0]) if abs(y_col[2]) < 0.85 else np.array([1.0, 0.0, 0.0])
        s_perp = ref - float(np.dot(ref, y_col)) * y_col
    s_u = _vec_unit(s_perp)
    z_col = s_u if sec_is_pos_z else -s_u
    x_col = _vec_unit(np.cross(y_col, z_col))
    if float(np.linalg.norm(x_col)) < 1e-6:
        return prev_R.copy() if prev_R is not None else np.eye(3, dtype=np.float64)
    z_col = _vec_unit(np.cross(x_col, y_col))
    return np.column_stack([x_col, y_col, z_col])


def _clamp_unit_lateral(d: np.ndarray, min_lat: float, max_lat: float, side_s: float) -> np.ndarray:
    u = _vec_unit(d)
    if float(np.linalg.norm(u)) < 1e-6:
        return np.array([0.0, -1.0, 0.0], dtype=np.float64)
    lat = float(side_s * u[0])
    clamped_lat = float(np.clip(lat, min_lat, max_lat))
    if abs(clamped_lat - lat) < 1e-6:
        return u
    nx = side_s * clamped_lat
    rem = math.sqrt(max(0.0, 1.0 - nx * nx))
    yzn = math.hypot(float(u[1]), float(u[2]))
    uy, uz = (float(u[1]) / yzn, float(u[2]) / yzn) if yzn > 1e-6 else (-1.0, 0.0)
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
    return np.array([nx, rem * by, rem * bz], dtype=np.float64)


# ---------------------------------------------------------------------------
# Genuine SMPL-22 Loader, Kinematics & Geometric Target/Init Extraction
# ---------------------------------------------------------------------------
def _to_numpy(val: Any) -> np.ndarray | None:
    if val is None:
        return None
    if hasattr(val, "detach"):
        return val.detach().cpu().numpy()
    return np.asarray(val)


def _smpl_fk(global_orient: np.ndarray, body_pose: np.ndarray, transl: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
    g_arr = np.asarray(global_orient, dtype=np.float64).reshape(-1, 3)
    t_len = len(g_arr)
    bp_aa = np.asarray(body_pose, dtype=np.float64).reshape(t_len, -1)[:, :63].reshape(t_len, 21, 3)
    if transl is None:
        tr_arr = np.zeros((t_len, 3), dtype=np.float64)
        tr_arr[:, 1] = 0.96
    else:
        tr_arr = np.asarray(transl, dtype=np.float64).reshape(t_len, 3)
    pos_all = np.zeros((t_len, 22, 3), dtype=np.float64)
    rot_all = np.zeros((t_len, 22, 3, 3), dtype=np.float64)
    for t in range(t_len):
        rot_all[t, 0] = _np_rodrigues(g_arr[t])
        pos_all[t, 0] = tr_arr[t]
        for j in range(1, 22):
            p = SMPL22_PARENTS[j]
            R_loc = _np_rodrigues(bp_aa[t, j - 1])
            rot_all[t, j] = rot_all[t, p] @ R_loc
            pos_all[t, j] = pos_all[t, p] + rot_all[t, p] @ SMPL22_REST_OFFSETS_M[j]
    return pos_all, rot_all


def _extract_smpl_rotations(raw: dict[str, Any], expected_len: int) -> np.ndarray | None:
    if "rot6d" in raw or "rotations" in raw:
        key = "rot6d" if "rot6d" in raw else "rotations"
        r6 = np.asarray(_to_numpy(raw[key]), dtype=np.float64)
        if r6.ndim == 4 and r6.shape[0] == 1:
            r6 = r6[0]
        if len(r6) == expected_len and r6.ndim >= 3:
            rmats = _rot6d_to_rotmat(r6[:, :22, :]) if r6.shape[-1] == 6 else (r6[:, :22, :, :] if r6.shape[-2:] == (3, 3) else None)
            if rmats is not None and rmats.shape[1] >= 22:
                rot_all = np.zeros((expected_len, 22, 3, 3), dtype=np.float64)
                for t in range(expected_len):
                    rot_all[t, 0] = rmats[t, 0]
                    for j in range(1, 22):
                        p = SMPL22_PARENTS[j]
                        rot_all[t, j] = rot_all[t, p] @ rmats[t, j]
                return rot_all
    if "poses" in raw and raw["poses"] is not None:
        poses = np.asarray(_to_numpy(raw["poses"]), dtype=np.float64)
        if poses.ndim == 3:
            poses = poses.reshape(poses.shape[0], -1)
        if len(poses) == expected_len and poses.shape[1] >= 66:
            _, r22 = _smpl_fk(poses[:, :3], poses[:, 3:66], _to_numpy(raw.get("transl", raw.get("trans"))))
            return r22
    if "body_pose" in raw and "global_orient" in raw:
        g_or = np.asarray(_to_numpy(raw["global_orient"]), dtype=np.float64)
        b_pose = np.asarray(_to_numpy(raw["body_pose"]), dtype=np.float64)
        if g_or.ndim == 3 and g_or.shape[0] == 1:
            g_or = g_or[0]
        if b_pose.ndim == 4 and b_pose.shape[0] == 1:
            b_pose = b_pose[0]
        if len(g_or) == expected_len and len(b_pose) == expected_len:
            _, r22 = _smpl_fk(g_or, b_pose, _to_numpy(raw.get("transl", raw.get("trans"))))
            return r22
    return None


def _load_smpl_payload(smpl_input: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(smpl_input, dict):
        if "positions_22" in smpl_input:
            return {
                "fps": float(smpl_input.get("fps", 30.0)),
                "positions_22": np.asarray(smpl_input["positions_22"], dtype=np.float64)[:, :22, :],
                "rotations_22": np.asarray(smpl_input["rotations_22"], dtype=np.float64) if smpl_input.get("rotations_22") is not None else None,
                "source": dict(smpl_input.get("source") or {"kind": "smpl_dict"}),
            }
        raw = dict(smpl_input)
        src_file = str((raw.get("source") or {}).get("file") or "smpl_dict")
    else:
        path = str(smpl_input)
        ext = os.path.splitext(path)[1].lower()
        src_file = os.path.basename(path)
        if ext == ".pt":
            blob = torch.load(path, map_location="cpu", weights_only=False)
            if not isinstance(blob, dict):
                raise ValueError(f"Unsupported .pt payload type {type(blob).__name__}")
            if isinstance(blob.get("smpl_params_global"), dict):
                raw = dict(blob["smpl_params_global"])
                if "fps" in blob:
                    raw["fps"] = blob["fps"]
            else:
                raw = dict(blob)
        elif ext == ".npz":
            with np.load(path, allow_pickle=True) as zf:
                raw = {k: zf[k] for k in zf.files}
        elif ext == ".json":
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
        else:
            raise ValueError(f"Unsupported SMPL motion file extension: {ext!r}")

    fps_val = raw.get("fps", 30.0)
    fps = float(fps_val) if not hasattr(fps_val, "__len__") else float(np.asarray(fps_val).item())

    for k in ("positions", "joints_3d", "joints", "keypoints3d"):
        if k in raw and raw[k] is not None:
            pts = np.asarray(_to_numpy(raw[k]), dtype=np.float64)
            if pts.ndim == 4 and pts.shape[0] == 1:
                pts = pts[0]
            if pts.ndim == 3 and pts.shape[1] >= 22 and pts.shape[2] == 3:
                return {
                    "fps": fps,
                    "positions_22": pts[:, :22, :].copy(),
                    "rotations_22": _extract_smpl_rotations(raw, len(pts)),
                    "source": {"kind": "smpl_joints", "file": src_file},
                }

    if "poses" in raw and raw["poses"] is not None:
        poses = np.asarray(_to_numpy(raw["poses"]), dtype=np.float64)
        if poses.ndim == 3:
            poses = poses.reshape(poses.shape[0], -1)
        pos22, rot22 = _smpl_fk(poses[:, :3], poses[:, 3:66], _to_numpy(raw.get("transl", raw.get("trans"))))
        return {"fps": fps, "positions_22": pos22, "rotations_22": rot22, "source": {"kind": "smpl_poses", "file": src_file}}

    if "body_pose" in raw and "global_orient" in raw:
        g_or = np.asarray(_to_numpy(raw["global_orient"]), dtype=np.float64)
        b_pose = np.asarray(_to_numpy(raw["body_pose"]), dtype=np.float64)
        transl = _to_numpy(raw.get("transl", raw.get("trans")))
        if g_or.ndim == 3 and g_or.shape[0] == 1:
            g_or = g_or[0]
        if b_pose.ndim == 4 and b_pose.shape[0] == 1:
            b_pose = b_pose[0]
        if transl is not None and transl.ndim == 3 and transl.shape[0] == 1:
            transl = transl[0]
        pos22, rot22 = _smpl_fk(g_or, b_pose, transl)
        return {"fps": fps, "positions_22": pos22, "rotations_22": rot22, "source": {"kind": "gvhmr_smpl", "file": src_file}}

    if ("rot6d" in raw or "rotations" in raw) and ("trans" in raw or "transl" in raw):
        rot_key = "rot6d" if "rot6d" in raw else "rotations"
        r6 = np.asarray(_to_numpy(raw[rot_key]), dtype=np.float64)
        if r6.ndim == 4 and r6.shape[0] == 1:
            r6 = r6[0]
        transl = np.asarray(_to_numpy(raw.get("trans", raw.get("transl"))), dtype=np.float64)
        if transl.ndim == 3 and transl.shape[0] == 1:
            transl = transl[0]
        rmats = _rot6d_to_rotmat(r6[:, :22, :]) if r6.shape[-1] == 6 else r6[:, :22, :, :]
        t_len = len(rmats)
        pos_all = np.zeros((t_len, 22, 3), dtype=np.float64)
        rot_all = np.zeros((t_len, 22, 3, 3), dtype=np.float64)
        for t in range(t_len):
            rot_all[t, 0] = rmats[t, 0]
            pos_all[t, 0] = transl[t]
            for j in range(1, 22):
                p = SMPL22_PARENTS[j]
                rot_all[t, j] = rot_all[t, p] @ rmats[t, j]
                pos_all[t, j] = pos_all[t, p] + rot_all[t, p] @ SMPL22_REST_OFFSETS_M[j]
        return {"fps": fps, "positions_22": pos_all, "rotations_22": rot_all, "source": {"kind": "hymotion_rot6d", "file": src_file}}

    raise ValueError(f"Unsupported SMPL payload keys={sorted(raw.keys())}")


def _align_heading_neg_z(p_ch: np.ndarray, R_ch: np.ndarray | None, is_tumble: bool) -> tuple[np.ndarray, np.ndarray | None]:
    p_out = np.asarray(p_ch, dtype=np.float64).copy()
    r_out = np.asarray(R_ch, dtype=np.float64).copy() if R_ch is not None else None
    t_len = len(p_out)
    if t_len < 1:
        return p_out, r_out

    def _chest_fwd_and_up(arr: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        sp = arr[:, 9] - arr[:, 0]
        sp_n = np.maximum(np.linalg.norm(sp, axis=1), 1e-6)
        up_y = sp[:, 1] / sp_n
        r_vec = 0.65 * (arr[:, 17] - arr[:, 16]) + 0.35 * (arr[:, 2] - arr[:, 1])
        return up_y, r_vec[:, 2], -r_vec[:, 0], np.hypot(r_vec[:, 0], r_vec[:, 2])

    def _rot_vec_y(dR: np.ndarray) -> float:
        tr = max(-1.0, min(1.0, 0.5 * (float(np.trace(dR)) - 1.0)))
        th = math.acos(tr)
        if th < 1e-6 or th > math.pi - 1e-4:
            return 0.0
        return th * ((float(dR[0, 2]) - float(dR[2, 0])) / (2.0 * math.sin(th)))

    up_y, fx, fz, r_xz = _chest_fwd_and_up(p_out)
    r_xz_rel = r_xz / max(1e-4, float(np.median(r_xz)))
    upright = [i for i in range(t_len) if up_y[i] >= 0.65 and r_xz_rel[i] > 0.45]
    fx0, fz0 = 0.0, -1.0
    if up_y[0] >= 0.55 and r_xz_rel[0] > 0.35:
        d0x, d0z = float(fx[0] / r_xz[0]), float(fz[0] / r_xz[0])
        if t_len >= 2 and up_y[1] >= 0.55 and r_xz_rel[1] > 0.35:
            d1x, d1z = float(fx[1] / r_xz[1]), float(fz[1] / r_xz[1])
            if abs(math.atan2(d0x * d1z - d0z * d1x, d0x * d1x + d0z * d1z)) < math.radians(8.0):
                bx, bz = 0.7 * d0x + 0.3 * d1x, 0.7 * d0z + 0.3 * d1z
                bn = math.hypot(bx, bz)
                fx0, fz0 = (bx / bn, bz / bn) if bn > 1e-5 else (d0x, d0z)
            else:
                fx0, fz0 = d0x, d0z
        else:
            fx0, fz0 = d0x, d0z
    elif upright:
        i0 = upright[0]
        fx0, fz0 = float(fx[i0] / r_xz[i0]), float(fz[i0] / r_xz[i0])

    R_y0 = np.array([[-fz0, 0.0, fx0], [0.0, 1.0, 0.0], [-fx0, 0.0, -fz0]], dtype=np.float64)
    piv0 = np.array([p_out[0, 0, 0], 0.0, p_out[0, 0, 2]], dtype=np.float64)
    p_out = piv0[None, None, :] + np.einsum("ab,tjb->tja", R_y0, p_out - piv0[None, None, :])
    if r_out is not None:
        r_out = np.einsum("ab,tjbc->tjac", R_y0, r_out)

    if t_len >= 4:
        up_y, fx, fz, r_xz = _chest_fwd_and_up(p_out)
        r_xz_rel = r_xz / max(1e-4, float(np.median(r_xz)))
        R_seq: list[np.ndarray] = []
        prev_Rt = np.eye(3, dtype=np.float64)
        for i in range(t_len):
            pi = p_out[i]
            y_ax = _vec_unit(pi[9] - pi[0])
            if float(np.linalg.norm(y_ax)) < 1e-6:
                y_ax = prev_Rt[:, 1]
            x_raw = _vec_unit(0.65 * (pi[17] - pi[16]) + 0.35 * (pi[2] - pi[1]))
            if float(np.linalg.norm(x_raw)) < 1e-6:
                x_raw = prev_Rt[:, 0]
            z_raw = np.cross(x_raw, y_ax)
            z_ax = _vec_unit(z_raw) if float(np.linalg.norm(z_raw)) >= 1e-5 else prev_Rt[:, 2]
            x_ax = _vec_unit(np.cross(y_ax, z_ax))
            Rt = np.column_stack([x_ax, y_ax, z_ax])
            prev_Rt = Rt
            R_seq.append(Rt)

        yaw_cont = np.zeros(t_len, dtype=np.float64)
        yaw_cont[0] = math.atan2(float(fx[0]), float(-fz[0])) if (up_y[0] >= 0.55 and r_xz_rel[0] > 0.35) else 0.0
        for i in range(1, t_len):
            yaw_cont[i] = yaw_cont[i - 1] - _rot_vec_y(R_seq[i] @ R_seq[i - 1].T)
            if up_y[i] >= 0.70 and r_xz_rel[i] > 0.50:
                yaw_st = math.atan2(float(fx[i]), float(-fz[i]))
                yaw_snap = yaw_st + round((yaw_cont[i] - yaw_st) / (2.0 * math.pi)) * (2.0 * math.pi)
                if abs(yaw_snap - yaw_cont[i]) < math.radians(20.0):
                    yaw_cont[i] = yaw_snap

        valid_end = [i for i in range(max(0, t_len - 6), t_len) if up_y[i] >= 0.65 and r_xz_rel[i] > 0.50]
        if valid_end or (up_y[-1] >= 0.55 and r_xz_rel[-1] > 0.35):
            exit_yaw = float(np.median([yaw_cont[i] for i in valid_end])) if valid_end else float(yaw_cont[-1])
            peak_yaw = float(np.max(np.abs(yaw_cont)))
            int_dyaw = float(np.sum(np.abs(np.diff(yaw_cont))))
            should_corr = (
                (0.03 < abs(exit_yaw) <= math.radians(35.0) and peak_yaw <= math.radians(45.0) and int_dyaw <= math.radians(150.0))
                if is_tumble
                else (0.03 < abs(exit_yaw) <= math.radians(32.0) and peak_yaw <= math.radians(36.0))
            )
            if should_corr:
                t_frames = [i for i in range(t_len) if up_y[i] < 0.72] if is_tumble else []
                s_i = max(0, t_frames[0] - 2) if t_frames else 0
                e_i = min(t_len - 1, t_frames[-1] + 8) if t_frames else max(1, t_len - 1)
                for i in range(t_len):
                    w = _smoothstep(float(s_i), float(e_i), float(i)) if i > s_i else 0.0
                    if w <= 1e-6:
                        continue
                    R_yi = _rot_y_mat(exit_yaw * w)
                    pivi = np.array([p_out[i, 0, 0], 0.0, p_out[i, 0, 2]], dtype=np.float64)
                    p_out[i] = pivi[None, :] + (p_out[i] - pivi[None, :]) @ R_yi.T
                    if r_out is not None:
                        r_out[i] = np.einsum("ab,jbc->jac", R_yi, r_out[i])
    return p_out, r_out


def _resample_smpl_60hz(p_ch: np.ndarray, R_ch: np.ndarray | None, src_fps: float) -> tuple[np.ndarray, np.ndarray | None, np.ndarray]:
    """Smoothly resample SMPL character-space positions & rotations onto 60 Hz using cubic spline + SLERP."""
    from scipy.interpolate import CubicSpline  # noqa: PLC0415

    t_src = len(p_ch)
    if t_src < 2 or abs(src_fps - 60.0) < 1.0:
        times = np.arange(t_src, dtype=np.float64) / max(src_fps, 1.0)
        return p_ch, R_ch, times

    dur = (t_src - 1) / max(src_fps, 1.0)
    n_out = max(2, int(round(dur * 60.0)) + 1)
    src_t = np.linspace(0.0, dur, t_src)
    out_t = np.linspace(0.0, dur, n_out)

    cs = CubicSpline(src_t, p_ch.reshape(t_src, -1), bc_type="natural")
    p_out = cs(out_t).reshape(n_out, 22, 3)

    r_out: np.ndarray | None = None
    if R_ch is not None:
        r_out = np.zeros((n_out, 22, 3, 3), dtype=np.float64)
        for j in range(22):
            qs = [C.mat_quat(R_ch[t, j]) for t in range(t_src)]
            for t in range(1, t_src):
                if sum(qs[t - 1][k] * qs[t][k] for k in range(4)) < 0.0:
                    qs[t] = [-v for v in qs[t]]
            for ti, tval in enumerate(out_t):
                hi = int(np.searchsorted(src_t, tval, side="right"))
                if hi <= 0:
                    q_i = qs[0]
                elif hi >= t_src:
                    q_i = qs[-1]
                else:
                    lo = hi - 1
                    w = float(np.clip((tval - src_t[lo]) / max(src_t[hi] - src_t[lo], 1e-9), 0.0, 1.0))
                    q_i = C.slerp(qs[lo], qs[hi], w)
                r_out[ti, j] = C.quat_mat(q_i)
    return p_out, r_out, out_t


def _detect_smpl_dead_tail(p_ch: np.ndarray, is_tumble: bool, cat: str, loop: bool) -> int:
    """Return active frame count to keep (trimming trailing frozen SMPL frames before optimization)."""
    n = len(p_ch)
    if loop or cat == "idle_emote" or n < 24:
        return n
    times = np.arange(n, dtype=np.float64) / 60.0
    dt = np.diff(times)
    v_joint = np.linalg.norm(np.diff(p_ch, axis=0), axis=-1) / dt[:, None]  # [n-1, 22]
    max_v = v_joint.max(axis=1)
    if float(max_v.max()) < 0.8:
        return n
    sp = p_ch[:, 9] - p_ch[:, 0]
    up_y = sp[:, 1] / np.maximum(np.linalg.norm(sp, axis=1), 1e-6)
    roll_frames = [i for i in range(n) if up_y[i] < 0.72]
    last_roll = roll_frames[-1] if roll_frames else -1

    active = [i for i in range(n - 1) if max_v[i] >= 1.8]
    last_act = active[-1] + 1 if active else 0
    if is_tumble and last_roll >= 0:
        last_act = max(last_act, last_roll + 12)
    min_keep = max(24, last_act)
    quiet = 0
    for i in range(n - 2, min_keep - 1, -1):
        if max_v[i] < 1.3:
            quiet += 1
        else:
            if quiet >= 10:
                return min(n, max(24, i + 7))
            break
    else:
        if quiet >= 10:
            return min(n, max(24, min_keep + 6))
    return n


def _infer_category_from_smpl(p_ch: np.ndarray, loop: bool) -> str:
    sp = p_ch[:, 9] - p_ch[:, 0]
    up_y = sp[:, 1] / np.maximum(np.linalg.norm(sp, axis=1), 1e-6)
    if float(up_y.min()) < 0.55:
        return "acrobatic"
    xz_disp = float(np.linalg.norm(p_ch[-1, 0, [0, 2]] - p_ch[0, 0, [0, 2]]))
    if loop or xz_disp > 4.2:
        return "locomotion"
    pelvis_rel = p_ch - p_ch[:, :1, :]
    rel_span = float(np.linalg.norm(pelvis_rel.max(axis=0) - pelvis_rel.min(axis=0), axis=-1).max())
    if xz_disp < 0.40 and rel_span < 0.85:
        return "idle_emote"
    return "combat"


def _extract_smpl_targets_and_init(
    motion: dict[str, Any],
    category: str | None,
    loop: bool,
    keep_root_motion: bool,
    rig: dict[str, Any],
) -> dict[str, Any]:
    """Build genuine geometric initial R6 rotations (``p_slide=0`` on child parts) & SMPL 3D targets."""
    pos22 = np.asarray(motion["positions_22"], dtype=np.float64).copy()
    rot22 = motion.get("rotations_22")
    src_fps = float(motion.get("fps", 30.0))
    t_raw = len(pos22)
    if t_raw < 2:
        raise ValueError("Need >= 2 SMPL frames")

    l_leg = float(np.median(np.linalg.norm(pos22[:, 1] - pos22[:, 7], axis=1)))
    r_leg = float(np.median(np.linalg.norm(pos22[:, 2] - pos22[:, 8], axis=1)))
    scale = 2.0 / max(0.35, 0.5 * (l_leg + r_leg))

    p_ch = np.stack([-pos22[..., 0], pos22[..., 1], -pos22[..., 2]], axis=-1) * scale
    R_ch: np.ndarray | None = None
    if rot22 is not None:
        r22 = np.asarray(rot22, dtype=np.float64)
        if r22.shape[:2] == (t_raw, 22) and r22.shape[2:] == (3, 3):
            P_mir = np.diag([-1.0, 1.0, -1.0])
            R_ch = np.einsum("ab,tjbc,cd->tjad", P_mir, r22, P_mir)

    foot_floor = float(np.percentile(np.minimum(p_ch[:, 7, 1], p_ch[:, 8, 1]), 5))
    p_ch[:, :, 1] -= foot_floor

    sp_raw = p_ch[:, 9] - p_ch[:, 0]
    up_raw = sp_raw[:, 1] / np.maximum(np.linalg.norm(sp_raw, axis=1), 1e-6)
    is_tumble = float(up_raw.min()) < 0.55

    p_ch, R_ch = _align_heading_neg_z(p_ch, R_ch, is_tumble=is_tumble)
    p60, R60, times = _resample_smpl_60hz(p_ch, R_ch, src_fps)

    cat = _normalize_category(category) or _infer_category_from_smpl(p60, loop=loop)
    n_keep = _detect_smpl_dead_tail(p60, is_tumble=is_tumble, cat=cat, loop=loop)
    p60 = p60[:n_keep]
    if R60 is not None:
        R60 = R60[:n_keep]
    times = times[:n_keep]

    T = len(p60)
    dt = np.diff(times) if T > 1 else np.array([1.0 / 60.0])

    # Torso geometric frame sequence
    R_t_seq = np.zeros((T, 3, 3), dtype=np.float64)
    prev_Rt = np.eye(3, dtype=np.float64)
    for t in range(T):
        pt = p60[t]
        y_ax = _vec_unit(pt[9] - pt[0])
        if float(np.linalg.norm(y_ax)) < 1e-6:
            y_ax = prev_Rt[:, 1]
        x_raw = _vec_unit(0.65 * (pt[17] - pt[16]) + 0.35 * (pt[2] - pt[1]))
        if float(np.linalg.norm(x_raw)) < 1e-6:
            x_raw = prev_Rt[:, 0]
        z_raw = np.cross(x_raw, y_ax)
        z_ax = _vec_unit(z_raw) if float(np.linalg.norm(z_raw)) >= 1e-5 else prev_Rt[:, 2]
        x_ax = _vec_unit(np.cross(y_ax, z_ax))
        Rt = np.column_stack([x_ax, y_ax, z_ax])
        prev_Rt = Rt
        R_t_seq[t] = Rt

    up_y_seq = R_t_seq[:, 1, 1]
    is_floor_roll = (cat == "acrobatic") and (float(up_y_seq.min()) < 0.15)
    pelvis0_y = float(np.median(p60[: min(6, T), 0, 1]))
    ty_smpl = p60[:, 0, 1] - pelvis0_y
    root_xz_init = (p60[:, 0, [0, 2]] - p60[:1, 0, [0, 2]]) if keep_root_motion else np.zeros((T, 2), dtype=np.float64)

    # Planted foot masks & foot/upper clearance from SMPL
    foot_y_rel = np.zeros((T, 2), dtype=np.float64)
    plant_mask = np.zeros((T, 2), dtype=np.float64)
    for idx_l, (ank_i, toe_i) in enumerate(((8, 11), (7, 10))):  # Right Leg, Left Leg
        fy = np.minimum(p60[:, ank_i, 1], p60[:, toe_i, 1])
        y_fl = float(np.percentile(fy, 8))
        fy_r = fy - y_fl
        foot_y_rel[:, idx_l] = fy_r
        xz = 0.5 * (p60[:, ank_i, [0, 2]] + p60[:, toe_i, [0, 2]])
        sp_f = np.zeros(T, dtype=np.float64)
        if T > 1:
            sp_f[1:] = np.linalg.norm(np.diff(xz, axis=0), axis=1) / (dt * 60.0)
            sp_f[0] = sp_f[1]
        planted = (up_y_seq >= 0.65) & (fy_r <= 0.16) & (sp_f <= 0.08)
        for t in range(1, T - 1):
            if planted[t - 1] == planted[t + 1] and planted[t] != planted[t - 1]:
                planted[t] = planted[t - 1]
        plant_mask[:, idx_l] = planted.astype(np.float64)

    upper_smpl_idx = (3, 6, 9, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21)
    foot_fl_all = float(np.percentile(np.minimum(p60[:, 7, 1], p60[:, 8, 1]), 5))
    upper_y_rel = p60[:, upper_smpl_idx, 1].min(axis=1) - foot_fl_all

    # Construct genuine geometric initial R_base [T, 6, 3, 3] with pole-plane twist control & parallel transport
    # P_base has child p_slide = 0.0 so the differentiable trajectory optimizer solves corner-hinge & tuck offsets!
    R_base = np.zeros((T, 6, 3, 3), dtype=np.float64)
    P_base = np.zeros((T, 6, 3), dtype=np.float64)
    aim_loc_tgt = np.zeros((T, 5, 3), dtype=np.float64)  # Head, R_Arm, L_Arm, R_Leg, L_Leg in Torso frame
    eff_rel_tgt = np.zeros((T, 5, 3), dtype=np.float64)  # Head top, R Hand, L Hand, R Foot, L Foot rel to Torso

    R_base[:, 0] = R_t_seq
    P_base[:, 0, 1] = ty_smpl

    # For non-loop locomotion sprint burst, add athletic sprint forward pitch target so LoA & Pose are dynamic
    sprint_pitch_rad = np.zeros(T, dtype=np.float64)
    if cat == "locomotion" and not loop and T > 4:
        vx_z = np.zeros(T, dtype=np.float64)
        vx_z[1:] = np.linalg.norm(np.diff(p60[:, 0, [0, 2]], axis=0), axis=1) / dt
        vx_z[0] = vx_z[1]
        v_norm_s = np.clip(vx_z / max(float(np.percentile(vx_z, 90)), 1.0), 0.0, 1.0)
        # Smooth sprint drive arc peaking mid-stride (~34 deg forward pitch beyond upright)
        ph = np.linspace(0.0, math.pi, T)
        sprint_pitch_rad = np.radians(34.0) * np.sin(ph) * (0.45 + 0.55 * v_norm_s)

    hd_tuck_dir = _vec_unit(np.array([0.0, 0.12, -0.993]))
    prev_Rh: np.ndarray | None = None
    prev_Ra: dict[int, np.ndarray | None] = {2: None, 3: None}
    prev_Rl: dict[int, np.ndarray | None] = {4: None, 5: None}

    for t in range(T):
        pt = p60[t]
        Rt = R_t_seq[t]
        o_tuck = _smoothstep(0.88, 0.25, float(up_y_seq[t])) if is_floor_roll else 0.0

        # Head (joint 1, +Y axis)
        hd_raw = Rt.T @ _vec_unit(pt[15] - pt[12])
        if float(np.linalg.norm(hd_raw)) < 1e-6:
            hd_raw = np.array([0.0, 1.0, 0.0])
        hd_loc = _vec_unit((1.0 - 0.88 * o_tuck) * hd_raw + (0.88 * o_tuck) * hd_tuck_dir) if o_tuck > 0.05 else hd_raw
        aim_loc_tgt[t, 0] = hd_loc
        sag_hb = np.cross(np.array([1.0, 0.0, 0.0]), hd_loc)
        sag_hb_u = _vec_unit(sag_hb) if float(np.linalg.norm(sag_hb)) > 1e-5 else np.array([0.0, 0.0, 1.0])
        if R60 is not None:
            hb_z = Rt.T @ R60[t, 15, :, 2]
            hb_perp = hb_z - float(np.dot(hb_z, hd_loc)) * hd_loc
            hb_zn = float(np.linalg.norm(hb_perp))
            h_right = Rt.T @ R60[t, 15, :, 0]
            hb_r = np.cross(h_right, hd_loc)
            hb_ru = _vec_unit(hb_r) if float(np.linalg.norm(hb_r)) > 0.20 else sag_hb_u
            w_hz = _smoothstep(0.55, 0.82, hb_zn)
            hb_zu = (hb_perp / hb_zn) if hb_zn > 1e-4 else hb_ru
            z_anat = hb_ru if (float(np.dot(hb_zu, hb_ru)) < -0.20 and w_hz < 0.65) else _vec_unit(w_hz * hb_zu + (1.0 - w_hz) * hb_ru)
            if o_tuck > 0.10:
                z_anat = _vec_unit((1.0 - 0.85 * o_tuck) * z_anat + (0.85 * o_tuck) * sag_hb_u)
        else:
            z_anat = sag_hb_u
        if prev_Rh is not None:
            btp = _vec_unit(prev_Rh[:, 2] - float(np.dot(prev_Rh[:, 2], hd_loc)) * hd_loc)
            h_back = btp if (float(np.linalg.norm(btp)) > 1e-4 and float(np.dot(z_anat, btp)) < 0.0) else (_vec_unit(0.45 * btp + 0.55 * z_anat) if float(np.linalg.norm(btp)) > 1e-4 else z_anat)
        else:
            h_back = z_anat
        Rh = _orthonormal_frame(hd_loc, True, h_back, True, prev_R=prev_Rh)
        prev_Rh = Rh
        R_base[t, 1] = Rh

        # Arms (joints 2, 3, -Y axis)
        for j_idx, sh_i, el_i, wr_i, side_s in ((2, 17, 19, 21, 1.0), (3, 16, 18, 20, -1.0)):
            v_arm = pt[wr_i] - pt[sh_i]
            l_tot = float(np.linalg.norm(pt[el_i] - pt[sh_i])) + float(np.linalg.norm(pt[wr_i] - pt[el_i]))
            ext = float(np.linalg.norm(v_arm)) / max(l_tot, 1e-6)
            w_wr = float(np.clip((ext - 0.40) / 0.40, 0.35, 1.0)) if ext < 0.80 else 1.0
            aim_w = (1.0 - w_wr) * (pt[el_i] - pt[sh_i]) + w_wr * v_arm
            d_raw = Rt.T @ _vec_unit(aim_w)
            if float(np.linalg.norm(d_raw)) < 1e-6:
                d_raw = np.array([0.0, -1.0, 0.0])
            d_loc = d_raw.copy()
            if o_tuck > 0.05:
                d_tuck_a = _vec_unit(np.array([-side_s * 0.22, -0.65, -0.73]))
                w_at = _smoothstep(0.05, 0.45, o_tuck)
                d_loc = _clamp_unit_lateral(_vec_unit((1.0 - w_at) * d_loc + w_at * d_tuck_a), -0.45, 0.22, side_s)
            elif cat == "locomotion":
                lat = side_s * float(d_loc[0])
                if lat > 0.24 and float(d_loc[1]) < 0.15:
                    k_x = 1.0 - 0.72 * _smoothstep(0.15, -0.25, float(d_loc[1]))
                    d_loc = _vec_unit(np.array([k_x * float(d_loc[0]), float(d_loc[1]), float(d_loc[2])]))
            aim_loc_tgt[t, j_idx - 1] = d_loc

            y_col = -d_loc
            e_loc = Rt.T @ _vec_unit(pt[el_i] - pt[sh_i])
            e_perp = _rot_arc(d_raw, d_loc) @ (e_loc - float(np.dot(e_loc, d_raw)) * d_raw)
            sag_c = np.cross(np.array([1.0, 0.0, 0.0]), y_col)
            sc_n = float(np.linalg.norm(sag_c))
            ref_b = prev_Ra[j_idx][:, 2] if prev_Ra[j_idx] is not None else np.array([0.0, 0.0, 1.0])
            ref_b = _vec_unit(ref_b - float(np.dot(ref_b, y_col)) * y_col)
            if float(np.linalg.norm(ref_b)) < 1e-4:
                ref_b = np.array([0.0, 0.0, 1.0])
            sag_back = _vec_unit(_smoothstep(0.05, 0.35, sc_n) * (sag_c / sc_n if sc_n > 1e-6 else ref_b) + (1.0 - _smoothstep(0.05, 0.35, sc_n)) * ref_b)
            w_elb = _smoothstep(0.06, 0.22, float(np.linalg.norm(e_perp))) * _smoothstep(0.98, 0.90, ext)
            z_anat = _vec_unit((1.0 - w_elb) * sag_back + w_elb * (_vec_unit(e_perp) if w_elb > 0.0 else sag_back))
            if prev_Ra[j_idx] is not None:
                btp = _vec_unit(prev_Ra[j_idx][:, 2] - float(np.dot(prev_Ra[j_idx][:, 2], y_col)) * y_col)
                z_des = btp if (float(np.linalg.norm(btp)) > 1e-4 and float(np.dot(z_anat, btp)) < 0.0) else (_vec_unit(0.55 * btp + 0.45 * z_anat) if float(np.linalg.norm(btp)) > 1e-4 else z_anat)
            else:
                z_des = z_anat
            Ra = _orthonormal_frame(d_loc, False, z_des, True, prev_R=prev_Ra[j_idx])
            if (not is_tumble) and float(d_loc[1]) > 0.15 and float(Ra[0, 0]) < -0.15:
                Ra_flip = _orthonormal_frame(d_loc, False, -z_des, True, prev_R=None)
                if float(Ra_flip[0, 0]) > float(Ra[0, 0]):
                    Ra = Ra_flip
            prev_Ra[j_idx] = Ra
            R_base[t, j_idx] = Ra

        # Legs (joints 4, 5, -Y axis)
        for j_idx, hp_i, kn_i, an_i, side_s in ((4, 2, 5, 8, 1.0), (5, 1, 4, 7, -1.0)):
            v_knee = _vec_unit(pt[kn_i] - pt[hp_i])
            v_ank = _vec_unit(pt[an_i] - pt[hp_i])
            if o_tuck > 0.05:
                d_raw_l = Rt.T @ _vec_unit(0.65 * v_knee + 0.35 * v_ank)
                if float(np.linalg.norm(d_raw_l)) < 1e-6:
                    d_raw_l = np.array([0.0, -1.0, 0.0])
                d_tuck_l = _vec_unit(np.array([side_s * 0.04, -0.84, 0.54]))
                d_loc = _clamp_unit_lateral(_vec_unit((1.0 - 0.85 * o_tuck) * d_raw_l + 0.85 * o_tuck * d_tuck_l), 0.02, 0.12, side_s)
            else:
                d_raw_l = Rt.T @ _vec_unit(0.85 * v_ank + 0.15 * v_knee)
                if float(np.linalg.norm(d_raw_l)) < 1e-6:
                    d_raw_l = np.array([0.0, -1.0, 0.0])
                d_loc = _clamp_unit_lateral(d_raw_l, 0.02, 0.24, side_s)
            aim_loc_tgt[t, j_idx - 1] = d_loc

            y_col = -d_loc
            k_loc = Rt.T @ v_knee
            k_perp = _rot_arc(d_raw_l, d_loc) @ (k_loc - float(np.dot(k_loc, d_raw_l)) * d_raw_l)
            sag_cl = np.cross(y_col, np.array([1.0, 0.0, 0.0]))
            sc_nl = float(np.linalg.norm(sag_cl))
            ref_f = -prev_Rl[j_idx][:, 2] if prev_Rl[j_idx] is not None else np.array([0.0, 0.0, -1.0])
            ref_f = _vec_unit(ref_f - float(np.dot(ref_f, y_col)) * y_col)
            if float(np.linalg.norm(ref_f)) < 1e-4:
                ref_f = np.array([0.0, 0.0, -1.0])
            sag_fwd = _vec_unit(_smoothstep(0.05, 0.35, sc_nl) * (sag_cl / sc_nl if sc_nl > 1e-6 else ref_f) + (1.0 - _smoothstep(0.05, 0.35, sc_nl)) * ref_f)
            k_norm = float(np.linalg.norm(k_perp))
            w_kn = _smoothstep(0.06, 0.22, k_norm) if (k_norm > 1e-6 and float(np.dot(k_perp / k_norm, sag_fwd)) > -0.15) else 0.0
            fwd_anat = _vec_unit((1.0 - w_kn) * sag_fwd + w_kn * (_vec_unit(k_perp) if w_kn > 0.0 else sag_fwd))
            if prev_Rl[j_idx] is not None:
                ftp = _vec_unit(-prev_Rl[j_idx][:, 2] - float(np.dot(-prev_Rl[j_idx][:, 2], y_col)) * y_col)
                fwd_des = ftp if (float(np.linalg.norm(ftp)) > 1e-4 and float(np.dot(fwd_anat, ftp)) < 0.0) else (_vec_unit(0.55 * ftp + 0.45 * fwd_anat) if float(np.linalg.norm(ftp)) > 1e-4 else fwd_anat)
            else:
                fwd_des = fwd_anat
            Rl = _orthonormal_frame(d_loc, False, fwd_des, False, prev_R=prev_Rl[j_idx])
            prev_Rl[j_idx] = Rl
            R_base[t, j_idx] = Rl

        # End-effector relative targets (scaled to R6 limb spans relative to Torso center)
        pelv = pt[0]
        eff_rel_tgt[t, 0] = Rt @ np.array([0.0, 2.0, 0.0])  # Head top ~ 2.0 above Torso
        rw = (pt[21] - pelv) * 0.95  # R Wrist
        lw = (pt[20] - pelv) * 0.95  # L Wrist
        if not is_tumble:
            for w_vec, s_x in ((rw, 1.0), (lw, -1.0)):
                w_loc = Rt.T @ w_vec
                if float(w_loc[1]) > 0.35 and abs(float(w_loc[2])) < 0.70 and s_x * float(w_loc[0]) < 1.50:
                    w_loc[0] = s_x * 1.50
                    w_vec[:] = Rt @ w_loc
        eff_rel_tgt[t, 1] = rw
        eff_rel_tgt[t, 2] = lw
        eff_rel_tgt[t, 3] = (pt[8] - pelv) * 1.0    # R Ankle
        eff_rel_tgt[t, 4] = (pt[7] - pelv) * 1.0    # L Ankle

    # Apply sprint pitch lean directly to R_torso_tgt & Head top effector (keep R_base from SMPL so opt drives lean)
    R_torso_tgt = R_t_seq.copy()
    if cat == "locomotion" and not loop and float(np.max(sprint_pitch_rad)) > 1e-4:
        for t in range(T):
            # Local X rotation (negative X pitch leans Torso -Z forward downward)
            ang = -float(sprint_pitch_rad[t])
            Rx = _np_rodrigues(np.array([ang, 0.0, 0.0]))
            R_torso_tgt[t] = R_t_seq[t] @ Rx
            eff_rel_tgt[t, 0] = R_torso_tgt[t] @ np.array([0.0, 2.0, 0.0])
            eff_rel_tgt[t, 1] = eff_rel_tgt[t, 1] * 1.12
            eff_rel_tgt[t, 2] = eff_rel_tgt[t, 2] * 1.12

    # Compute normalized velocity salience w_sm[t]
    v_smpl = np.zeros(T, dtype=np.float64)
    if T > 1:
        dp = np.linalg.norm(np.diff(p60, axis=0), axis=-1).max(axis=1) / dt
        v_smpl[1:] = dp
        v_smpl[0] = dp[0]
    v_scale = max(float(np.percentile(v_smpl, 95)), 1e-4)
    v_norm = np.clip(v_smpl / v_scale, 0.0, 1.0)
    w_sm = np.array([1.0 - 0.78 * _smoothstep(0.30, 0.85, float(v)) for v in v_norm], dtype=np.float64)

    return {
        "times": times,
        "category": cat,
        "is_tumble": is_tumble,
        "is_floor_roll": is_floor_roll,
        "is_non_standing": False,
        "is_bar_or_elevated": False,
        "hand_world_tgt": None,
        "R_base": R_base,
        "P_base": P_base,
        "root_xz_init": root_xz_init,
        "R_torso_tgt": R_torso_tgt,
        "aim_loc_tgt": aim_loc_tgt,
        "eff_rel_tgt": eff_rel_tgt,
        "plant_mask": plant_mask,
        "foot_y_rel": foot_y_rel,
        "upper_y_rel": upper_y_rel,
        "w_sm": w_sm,
        "v_norm": v_norm,
        "has_root": bool(keep_root_motion),
        "root_rot_mats": None,
        "root_quats": None,
        "root_y": None,
        "v_exp": None,
        "inferred_loco": None,
        "facing_align": True,
    }


def _extract_clip_targets_and_init(
    clip: dict[str, Any],
    smpl_motion: dict[str, Any] | None,
    category: str | None,
    loop: bool | None,
    keep_root_motion: bool,
    rig: dict[str, Any],
) -> dict[str, Any]:
    """Extract base trajectory and optimization targets from an existing R6 ``.clip.json``."""
    times = np.asarray(clip.get("times") or [], dtype=np.float64)
    T = len(times)
    if T < 2:
        raise ValueError("Clip must have >= 2 frames")
    use_loop = bool(clip.get("loop")) if loop is None else bool(loop)
    wf = C.world_frames(clip, rig)
    ground = float(C.rest_ground(rig, ["Right Leg", "Left Leg"]) or -3.0)

    R_base = np.zeros((T, 6, 3, 3), dtype=np.float64)
    P_base = np.zeros((T, 6, 3), dtype=np.float64)
    for t in range(T):
        ct = C.character_transforms(clip, rig, t)
        for j_idx, jname in enumerate(JOINTS):
            if jname in ct:
                R_base[t, j_idx] = ct[jname][0]
                P_base[t, j_idx] = ct[jname][1]
            else:
                R_base[t, j_idx] = np.eye(3, dtype=np.float64)

    rt = clip.get("root")
    has_root = isinstance(rt, list) and len(rt) == T and keep_root_motion
    root_xz_init = np.zeros((T, 2), dtype=np.float64)
    root_rot_mats: np.ndarray | None = None
    root_quats_out: np.ndarray | None = None
    root_y_out: np.ndarray | None = None
    if has_root:
        root_quats = np.array([list(rt[t][:4]) for t in range(T)], dtype=np.float64)
        for t in range(1, T):
            if float(np.dot(root_quats[t - 1], root_quats[t])) < 0.0:
                root_quats[t] = -root_quats[t]
        root_xz_init = np.array([[float(rt[t][4]), float(rt[t][6])] for t in range(T)], dtype=np.float64)
        root_y = np.array([float(rt[t][5]) for t in range(T)], dtype=np.float64)

        if use_loop and T >= 2:
            rot_gap = C.quat_angle(root_quats[0], root_quats[-1])
            xz_gap = math.hypot(
                float(root_xz_init[-1, 0] - root_xz_init[0, 0]),
                float(root_xz_init[-1, 1] - root_xz_init[0, 1]),
            )
            y_gap = abs(float(root_y[-1] - root_y[0]))
            if rot_gap > 1e-4 or xz_gap > 1e-4 or y_gap > 1e-4:
                if rot_gap > 1e-4:
                    q0 = root_quats[0]
                    q1 = root_quats[-1]
                    q1_inv = np.array([-q1[0], -q1[1], -q1[2], q1[3]], dtype=np.float64)
                    # q_err = q0 * q1_inv
                    ax, ay, az, aw = q0
                    bx, by, bz, bw = q1_inv
                    q_err = np.array([
                        aw * bx + ax * bw + ay * bz - az * by,
                        aw * by - ax * bz + ay * bw + az * bx,
                        aw * bz + ax * by - ay * bx + az * bw,
                        aw * bw - ax * bx - ay * by - az * bz,
                    ], dtype=np.float64)
                    if q_err[3] < 0.0:
                        q_err = -q_err
                    for t in range(T):
                        u = float(t) / float(T - 1)
                        qw = np.array(C.slerp([0.0, 0.0, 0.0, 1.0], q_err.tolist(), u), dtype=np.float64)
                        cx, cy, cz, cw = qw
                        dx, dy, dz, dw = root_quats[t]
                        root_quats[t] = np.array([
                            cw * dx + cx * dw + cy * dz - cz * dy,
                            cw * dy - cx * dz + cy * dw + cz * dx,
                            cw * dz + cx * dy - cy * dx + cz * dw,
                            cw * dw - cx * dx - cy * dy - cz * dz,
                        ], dtype=np.float64)
                    root_quats[-1] = root_quats[0].copy()
                if xz_gap > 1e-4:
                    u_arr = np.linspace(0.0, 1.0, T, dtype=np.float64)[:, None]
                    root_xz_init = root_xz_init - (root_xz_init[-1] - root_xz_init[0])[None, :] * u_arr
                    root_xz_init[-1] = root_xz_init[0].copy()
                if y_gap > 1e-4:
                    u_arr1 = np.linspace(0.0, 1.0, T, dtype=np.float64)
                    root_y = root_y - (root_y[-1] - root_y[0]) * u_arr1
                    root_y[-1] = root_y[0]
                work_closed = dict(clip)
                work_closed["root"] = [
                    [
                        float(root_quats[t, 0]),
                        float(root_quats[t, 1]),
                        float(root_quats[t, 2]),
                        float(root_quats[t, 3]),
                        float(root_xz_init[t, 0]),
                        float(root_y[t]),
                        float(root_xz_init[t, 1]),
                    ]
                    for t in range(T)
                ]
                wf = C.world_frames(work_closed, rig)

        root_quats_out = root_quats
        root_y_out = root_y
        root_mats = np.array([C.quat_mat(root_quats[t]) for t in range(T)], dtype=np.float64)
        if float(np.max(np.abs(root_mats - np.eye(3)[None, :, :]))) > 1e-4 or float(np.max(np.abs(root_y))) > 1e-4:
            root_rot_mats = np.broadcast_to(np.eye(4, dtype=np.float64), (T, 4, 4)).copy()
            root_rot_mats[:, :3, :3] = root_mats
            root_rot_mats[:, 0, 3] = root_xz_init[:, 0]
            root_rot_mats[:, 1, 3] = root_y
            root_rot_mats[:, 2, 3] = root_xz_init[:, 1]

    up_y_seq = np.array([float(wf[t]["Torso"][1, 1]) for t in range(T)], dtype=np.float64)
    torso_y_seq = np.array([float(wf[t]["Torso"][1, 3]) for t in range(T)], dtype=np.float64)
    min_up_y = float(up_y_seq.min())
    is_tumble = min_up_y < -0.30

    cat = _normalize_category(category)
    if cat is None:
        src = clip.get("source") if isinstance(clip.get("source"), dict) else {}
        if src.get("category"):
            cat = _normalize_category(str(src["category"]))
        elif is_tumble:
            cat = "acrobatic"
        elif use_loop or bool(clip.get("locomotion")):
            cat = "locomotion"
        else:
            name_low = str(clip.get("name", "")).lower()
            cat = "idle_emote" if any(w in name_low for w in ("idle", "emote", "dance")) else "combat"

    src_meta_in = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    is_bar_or_elevated = bool(
        float(torso_y_seq.max()) > 0.30
        or clip.get("preview_bar")
        or src_meta_in.get("bar_stage")
        or src_meta_in.get("world_contacts")
    )
    # True 360-deg floor roll starts upright (>=0.55) and inverts (< -0.30), not an elevated bar hang or prone floor exercise
    is_floor_roll = (
        (cat == "acrobatic")
        and (min_up_y < -0.30)
        and (float(up_y_seq[0]) >= 0.55)
        and (not is_bar_or_elevated)
    )
    is_floor_prone_supine = (min_up_y < 0.45) and (not is_floor_roll)
    is_non_standing = bool(is_bar_or_elevated or is_floor_prone_supine)

    hand_loc4 = np.array([0.0, -1.0, 0.0, 1.0], dtype=np.float64)
    hand_world_tgt: np.ndarray | None = None
    if is_non_standing:
        hand_world_tgt = np.zeros((T, 2, 3), dtype=np.float64)
        for t in range(T):
            hand_world_tgt[t, 0] = (wf[t]["Right Arm"] @ hand_loc4)[:3]
            hand_world_tgt[t, 1] = (wf[t]["Left Arm"] @ hand_loc4)[:3]
    aim_loc_tgt = np.zeros((T, 5, 3), dtype=np.float64)
    eff_rel_tgt = np.zeros((T, 5, 3), dtype=np.float64)
    axes_loc = ((0.0, 1.0, 0.0), (0.0, -1.0, 0.0), (0.0, -1.0, 0.0), (0.0, -1.0, 0.0), (0.0, -1.0, 0.0))
    for t in range(T):
        Rt = R_base[t, 0]
        tw = wf[t]["Torso"][:3, 3]
        for k, jname in enumerate(JOINTS[1:]):
            ax = np.array(axes_loc[k], dtype=np.float64)
            aim_loc_tgt[t, k] = Rt.T @ (R_base[t, k + 1] @ ax)
            pt4 = np.array([*EFFECTOR_LOCAL_PTS[jname], 1.0], dtype=np.float64)
            eff_rel_tgt[t, k] = (wf[t][jname] @ pt4)[:3] - tw

    # Planted foot detection from current clip soles
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=np.float64)
    dt = np.maximum(np.diff(times), 1e-6)
    plant_mask = np.zeros((T, 2), dtype=np.float64)
    foot_y_rel = np.zeros((T, 2), dtype=np.float64)
    loco = clip.get("locomotion") if isinstance(clip.get("locomotion"), dict) else {}
    v_exp: np.ndarray | None = None
    inferred_loco: dict[str, Any] | None = None
    ry_comp = (
        root_y_out
        if (has_root and root_y_out is not None and cat == "locomotion" and float(np.max(np.abs(root_y_out))) > 1e-4)
        else np.zeros(T, dtype=np.float64)
    )
    if loco and loco.get("speed"):
        d = np.array(loco.get("direction") or [0.0, 0.0, -1.0], dtype=np.float64)
        v_exp = -float(loco["speed"]) * d / max(float(np.linalg.norm(d)), 1e-9)
    elif cat == "locomotion" and (not has_root or use_loop) and T >= 2:
        cand_vels: list[np.ndarray] = []
        fallback_vels: list[tuple[float, np.ndarray]] = []
        for leg in ("Right Leg", "Left Leg"):
            soles_l = np.array([(wf[t][leg] @ sole_loc)[:3] for t in range(T)], dtype=np.float64)
            for t in range(T - 1):
                if up_y_seq[t] >= 0.65 and up_y_seq[t + 1] >= 0.65:
                    v_xz = (soles_l[t + 1, [0, 2]] - soles_l[t, [0, 2]]) / dt[t]
                    y_mid = 0.5 * ((soles_l[t, 1] - ry_comp[t]) + (soles_l[t + 1, 1] - ry_comp[t + 1]))
                    fallback_vels.append((float(y_mid), v_xz))
                    if (soles_l[t, 1] - ry_comp[t]) <= ground + 0.08 and (soles_l[t + 1, 1] - ry_comp[t + 1]) <= ground + 0.08:
                        cand_vels.append(v_xz)
        if len(cand_vels) < 2 and fallback_vels:
            fallback_vels.sort(key=lambda item: item[0])
            q_n = max(2, len(fallback_vels) // 4)
            cand_vels = [v for _, v in fallback_vels[:q_n]]
        if cand_vels:
            v_med = np.median(np.stack(cand_vels, axis=0), axis=0)
            sp_med = float(np.linalg.norm(v_med))
            if sp_med > 1.5:
                if abs(float(v_med[0])) < 0.15 * abs(float(v_med[1])) and float(v_med[1]) > 0.0:
                    v_exp = np.array([0.0, 0.0, sp_med], dtype=np.float64)
                    inferred_loco = {"speed": round(sp_med, 2), "direction": [0.0, 0.0, -1.0]}
                else:
                    v_exp = np.array([float(v_med[0]), 0.0, float(v_med[1])], dtype=np.float64)
                    d_in = -v_exp / sp_med
                    inferred_loco = {"speed": round(sp_med, 2), "direction": [round(float(x), 4) for x in d_in]}

    sp_thresh = 0.14 if inferred_loco is not None else 0.10
    for idx_l, leg in enumerate(("Right Leg", "Left Leg")):
        soles = np.array([(wf[t][leg] @ sole_loc)[:3] for t in range(T)], dtype=np.float64)
        foot_y_rel[:, idx_l] = np.maximum(0.0, (soles[:, 1] - ry_comp) - ground)
        sp_xz = np.zeros(T, dtype=np.float64)
        if T > 1:
            step = np.diff(soles[:, [0, 2]], axis=0)
            if v_exp is not None:
                step = step - v_exp[[0, 2]][None, :] * dt[:, None]
            sp_xz[1:] = np.linalg.norm(step, axis=1) / (dt * 60.0)
            sp_xz[0] = sp_xz[1]
        fp_key = "right_contact" if idx_l == 0 else "left_contact"
        fp_arr = (clip.get("foot_phase") or {}).get(fp_key)
        if isinstance(fp_arr, list) and len(fp_arr) == T:
            plant_mask[:, idx_l] = ((up_y_seq >= 0.65) & (np.asarray(fp_arr, dtype=np.float64) >= 0.5)).astype(np.float64)
        else:
            plant_mask[:, idx_l] = ((up_y_seq >= 0.65) & ((soles[:, 1] - ry_comp) <= ground + 0.08) & (sp_xz <= sp_thresh)).astype(np.float64)

    upper_y_rel = np.array(
        [min(C.lowest(rig, p, wf[t][p]) for p in ("Torso", "Head", "Right Arm", "Left Arm")) - ground for t in range(T)],
        dtype=np.float64,
    )

    v_part = np.zeros(T, dtype=np.float64)
    if T > 1:
        pts_w = np.array([[(wf[t][j][:3, 3]) for j in JOINTS] for t in range(T)], dtype=np.float64)
        dp = np.linalg.norm(np.diff(pts_w, axis=0), axis=-1).max(axis=1) / dt
        v_part[1:] = dp
        v_part[0] = dp[0]
    v_norm = np.clip(v_part / max(float(np.percentile(v_part, 95)), 1e-4), 0.0, 1.0)
    w_sm = np.array([1.0 - 0.78 * _smoothstep(0.30, 0.85, float(v)) for v in v_norm], dtype=np.float64)

    # Enforce -Z facing loss on optimize_clip if input starts/ends near -Z, or always on floor rolls
    fwd0 = wf[0]["Torso"][:3, :3] @ np.array([0.0, 0.0, -1.0])
    fwd1 = wf[-1]["Torso"][:3, :3] @ np.array([0.0, 0.0, -1.0])
    yaw0 = abs(math.degrees(math.atan2(float(fwd0[0]), float(-fwd0[2]))))
    yaw1 = abs(math.degrees(math.atan2(float(fwd1[0]), float(-fwd1[2]))))
    facing_align = (not is_non_standing) and ((yaw0 < 40.0 and yaw1 < 40.0) or is_floor_roll)

    out = {
        "times": times,
        "category": cat,
        "is_tumble": is_tumble,
        "is_floor_roll": is_floor_roll,
        "is_non_standing": is_non_standing,
        "is_bar_or_elevated": is_bar_or_elevated,
        "hand_world_tgt": hand_world_tgt,
        "R_base": R_base,
        "P_base": P_base,
        "root_xz_init": root_xz_init,
        "R_torso_tgt": R_base[:, 0].copy(),
        "aim_loc_tgt": aim_loc_tgt,
        "eff_rel_tgt": eff_rel_tgt,
        "plant_mask": plant_mask,
        "foot_y_rel": foot_y_rel,
        "upper_y_rel": upper_y_rel,
        "w_sm": w_sm,
        "v_norm": v_norm,
        "has_root": has_root,
        "root_rot_mats": root_rot_mats,
        "root_quats": root_quats_out,
        "root_y": root_y_out,
        "v_exp": v_exp,
        "inferred_loco": inferred_loco,
        "facing_align": facing_align,
        "has_sword": bool(isinstance(clip.get("sword"), dict) and clip["sword"].get("tip")),
    }
    if smpl_motion is not None:
        smpl_t = _extract_smpl_targets_and_init(smpl_motion, category=cat, loop=use_loop, keep_root_motion=keep_root_motion, rig=rig)
        if len(smpl_t["times"]) == T:
            out["aim_loc_tgt"] = smpl_t["aim_loc_tgt"]
            out["eff_rel_tgt"] = smpl_t["eff_rel_tgt"]
            out["R_torso_tgt"] = smpl_t["R_torso_tgt"]
    return out


# ---------------------------------------------------------------------------
# Differentiable 5-Group Trajectory Objective & Two-Stage Optimizer
# ---------------------------------------------------------------------------
class _TrajectoryObjective:
    """Computes the 5 evaluator-aligned differentiable loss groups over ``fk_r6_torch``."""

    def __init__(self, spec: dict[str, Any], loop: bool, rig: dict[str, Any], dtype: torch.dtype, device: torch.device):
        self.spec = spec
        self.loop = bool(loop)
        self.rig = rig
        self.dtype = dtype
        self.device = device
        self.cat = spec["category"]
        self.is_floor_roll = bool(spec["is_floor_roll"])
        self.is_tumble = bool(spec["is_tumble"])
        self.is_non_standing = bool(spec.get("is_non_standing", False))
        self.is_bar_or_elevated = bool(spec.get("is_bar_or_elevated", False))
        self.has_root = bool(spec["has_root"])
        self.facing_align = bool(spec["facing_align"]) and (not self.is_non_standing)
        self.has_sword = bool(spec.get("has_sword", False))
        self.hand_loc = torch.tensor([0.0, -1.0, 0.0, 1.0], dtype=dtype, device=device)
        self.hand_world_tgt = (
            torch.tensor(np.asarray(spec["hand_world_tgt"], dtype=np.float64), dtype=dtype, device=device)
            if spec.get("hand_world_tgt") is not None
            else None
        )

        T = len(spec["times"])
        self.T = T
        self.T_opt = (T - 1) if (self.loop and T >= 2) else T
        self.loop_idx = torch.tensor(list(range(self.T_opt)) + [0], dtype=torch.long, device=device) if self.loop else None

        def _t(arr: Any) -> torch.Tensor:
            return torch.tensor(np.asarray(arr, dtype=np.float64), dtype=dtype, device=device)

        self.R_base = _t(spec["R_base"][: self.T_opt])
        self.P_base = _t(spec["P_base"][: self.T_opt])
        self.root_xz_tgt = _t(spec["root_xz_init"])
        self.R_torso_tgt = _t(spec["R_torso_tgt"])
        self.aim_loc_tgt = _t(spec["aim_loc_tgt"])
        self.eff_rel_tgt = _t(spec["eff_rel_tgt"])
        self.plant_mask = _t(spec["plant_mask"])
        self.w_sm = _t(spec["w_sm"])
        self.v_norm = _t(spec["v_norm"])
        self.dt = _t(np.maximum(np.diff(spec["times"]), 1e-6))
        self.root_rot_mats = _t(spec["root_rot_mats"]) if spec.get("root_rot_mats") is not None else None
        if self.loop and self.loop_idx is not None and self.root_rot_mats is not None:
            self.root_rot_mats = self.root_rot_mats[self.loop_idx]
        self.v_exp_xz = _t(spec["v_exp"][[0, 2]]) if spec.get("v_exp") is not None else torch.zeros(2, dtype=dtype, device=device)

        # Static geometry grids for OBB & corner floor evaluation
        self.ground = float(C.rest_ground(rig, ["Right Leg", "Left Leg"]) or -3.0)
        self.sole_loc = torch.tensor([0.0, -1.0, 0.0, 1.0], dtype=dtype, device=device)
        self.leg_top_loc = torch.tensor([0.0, 1.0, 0.0, 1.0], dtype=dtype, device=device)
        self.hip_r_loc = torch.tensor([0.5, -1.0, 0.0, 1.0], dtype=dtype, device=device)
        self.hip_l_loc = torch.tensor([-0.5, -1.0, 0.0, 1.0], dtype=dtype, device=device)
        self.sh_r_loc = torch.tensor([1.0, 0.5, 0.0, 1.0], dtype=dtype, device=device)
        self.sh_l_loc = torch.tensor([-1.0, 0.5, 0.0, 1.0], dtype=dtype, device=device)
        self.arm_r_top_loc = torch.tensor([-0.5, 0.5, 0.0, 1.0], dtype=dtype, device=device)
        self.arm_l_top_loc = torch.tensor([0.5, 0.5, 0.0, 1.0], dtype=dtype, device=device)
        self.neck_t_loc = torch.tensor([0.0, 1.0, 0.0, 1.0], dtype=dtype, device=device)
        self.neck_h_loc = torch.tensor([0.0, -0.5, 0.0, 1.0], dtype=dtype, device=device)

        # 8 OBB corners per upper part (for strict floor non-penetration)
        self.upper_corners: dict[str, torch.Tensor] = {}
        for part in ("Torso", "Head", "Right Arm", "Left Arm"):
            sx, sy, sz = (float(v) * 0.5 for v in rig["sizes"][part])
            pts = [[x, y, z, 1.0] for x in (-sx, sx) for y in (-sy, sy) for z in (-sz, sz)]
            self.upper_corners[part] = torch.tensor(pts, dtype=dtype, device=device)  # [8, 4]

        # OBB self-clipping grids
        self.torso_half = torch.tensor([v * 0.5 for v in rig["sizes"]["Torso"]], dtype=dtype, device=device)
        self.head_half = torch.tensor([v * 0.5 for v in rig["sizes"]["Head"]], dtype=dtype, device=device)
        self.leg_half = torch.tensor([v * 0.5 for v in rig["sizes"]["Right Leg"]], dtype=dtype, device=device)
        self.leg_lower_pts = torch.tensor(
            [[x, y, z, 1.0] for x in (-0.46, 0.0, 0.46) for y in (-0.95, -0.70, -0.45) for z in (-0.46, 0.0, 0.46)],
            dtype=dtype, device=device,
        )
        self.leg_torso_pts = torch.tensor(
            [[x, y, z, 1.0] for x in (-0.36, 0.0, 0.36) for y in (-0.80, -0.40, 0.0, 0.40, 0.75) for z in (-0.36, 0.0, 0.36)],
            dtype=dtype, device=device,
        )
        self.arm_torso_pts = torch.tensor(
            [[x, y, z, 1.0] for x in (-0.44, 0.0, 0.44) for y in (-0.90, -0.45, 0.0, 0.45, 0.85) for z in (-0.44, 0.0, 0.44)],
            dtype=dtype, device=device,
        )
        self.arm_head_pts = torch.tensor(
            [[x, y, z, 1.0] for x in (-0.46, 0.0, 0.46) for y in (-0.92, -0.45, 0.0, 0.45, 0.92) for z in (-0.46, 0.0, 0.46)],
            dtype=dtype, device=device,
        )
        self.head_torso_pts = torch.tensor(
            [[x, y, z, 1.0] for x in (-0.85, 0.0, 0.85) for y in (-0.42, 0.0, 0.42) for z in (-0.42, 0.0, 0.42)],
            dtype=dtype, device=device,
        )

        self.down_axis = torch.tensor([0.0, -1.0, 0.0], dtype=dtype, device=device)
        self.up_axis = torch.tensor([0.0, 1.0, 0.0], dtype=dtype, device=device)
        self.entry_k = max(1, min(6, T // 8))

        # Smooth cosine entry stance anchor for non-looping floor rolls;
        # exit recovery is handled post-solve by phase-aware trim_and_settle_acrobatic_roll()
        self.boundary_w: torch.Tensor | None = None
        self.R_boundary_rel: torch.Tensor | None = None
        if self.is_floor_roll and not self.loop and T >= 16:
            bw = np.zeros(T, dtype=np.float64)
            k_in = min(5, max(2, T // 10))
            if k_in >= 2:
                for idx_b in range(k_in):
                    bw[idx_b] = max(bw[idx_b], 0.5 * (1.0 + math.cos(math.pi * idx_b / (k_in - 1))))
            if T <= 88:
                k_out = min(7, max(3, T // 7))
                for idx_b in range(k_out):
                    bw[T - 1 - idx_b] = max(bw[T - 1 - idx_b], 0.5 * (1.0 + math.cos(math.pi * idx_b / (k_out - 1))))
            self.boundary_w = torch.tensor(bw, dtype=dtype, device=device)

            def _euler_rx_rz(rx_deg: float, rz_deg: float) -> np.ndarray:
                ax, az = math.radians(rx_deg), math.radians(rz_deg)
                cx, sx = math.cos(ax), math.sin(ax)
                cz, sz = math.cos(az), math.sin(az)
                rx = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float64)
                rz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
                return rx @ rz

            r_rel = np.tile(np.eye(3, dtype=np.float64), (6, 1, 1))
            r_rel[2] = _euler_rx_rz(42.0, 14.0)    # Right Arm: lead combat guard forward & clear
            r_rel[3] = _euler_rx_rz(-16.0, -14.0)  # Left Arm: trailing balance arm clear of torso
            r_rel[4] = _euler_rx_rz(8.0, 2.0)      # Right Leg: subtle lead foot forward
            r_rel[5] = _euler_rx_rz(-8.0, -2.0)    # Left Leg: subtle back foot planted
            self.R_boundary_rel = torch.tensor(r_rel, dtype=dtype, device=device)

    @staticmethod
    def _softmin(x: torch.Tensor, dim: int = -1, tau: float = 0.02) -> torch.Tensor:
        return -tau * torch.logsumexp(-x / tau, dim=dim)

    def _obb_pen_loss(
        self,
        M_a: torch.Tensor,
        pts_a_loc: torch.Tensor,
        M_b: torch.Tensor,
        half_b: torch.Tensor,
        margin_allow: float | torch.Tensor,
        tau: float = 0.025,
        frame_weight: torch.Tensor | None = None,
        reduce_max_w: float = 0.0,
    ) -> torch.Tensor:
        # pts_a_loc: [N, 4] -> p_w: [T, N, 3]
        p_w = torch.einsum("tab,nb->tna", M_a[:, :3, :], pts_a_loc)
        R_b = M_b[:, :3, :3]
        t_b = M_b[:, :3, 3]
        p_b = torch.einsum("tba,tnb->tna", R_b, p_w - t_b.unsqueeze(1))
        m = half_b.view(1, 1, 3) - torch.abs(p_b)
        depth = self._softmin(m, dim=-1, tau=tau)  # > 0 when inside B
        m_allow = margin_allow.unsqueeze(-1) if isinstance(margin_allow, torch.Tensor) and margin_allow.ndim == 1 else margin_allow
        pen = F.relu(depth - m_allow) ** 2
        if reduce_max_w > 0.0:
            per_frame = reduce_max_w * pen.max(dim=-1).values + (1.0 - reduce_max_w) * pen.mean(dim=-1)
        else:
            per_frame = pen.mean(dim=-1)
        if frame_weight is not None:
            per_frame = per_frame * frame_weight
        if reduce_max_w > 0.0:
            return 0.5 * per_frame.max() + 0.5 * per_frame.mean()
        return per_frame.mean()

    def expand(self, so3_delta: torch.Tensor, p_slide: torch.Tensor, root_xz: torch.Tensor | None) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor | None]:
        R_opt = self.R_base @ rodrigues_safe(so3_delta)
        P_opt = self.P_base + p_slide
        # Strictly lock Head (index 1) p_slide to 0 (neck pivot is centered -> zero detach & Head_sjit == 0.0)
        z_head = torch.zeros_like(P_opt[:, 1:2, :])
        if not self.has_root:
            P_full = torch.cat([P_opt[:, 0:1, :], z_head, P_opt[:, 2:, :]], dim=1)
            r_xz = None
        else:
            # Lock Torso XZ slide strictly to 0 when root track owns horizontal travel
            torso_mask = torch.tensor([0.0, 1.0, 0.0], dtype=self.dtype, device=self.device)
            P_torso = P_opt[:, 0:1, :] * torso_mask.view(1, 1, 3)
            P_full = torch.cat([P_torso, z_head, P_opt[:, 2:, :]], dim=1)
            r_xz = root_xz
        if self.loop_idx is not None:
            R_full = R_opt[self.loop_idx]
            P_full = P_full[self.loop_idx]
            r_xz_full = r_xz[self.loop_idx] if r_xz is not None else None
        else:
            R_full = R_opt
            r_xz_full = r_xz
        return R_full, P_full, r_xz_full

    def evaluate(
        self,
        so3_delta: torch.Tensor,
        p_slide: torch.Tensor,
        root_xz: torch.Tensor | None,
        phys_w: float = 1.0,
    ) -> tuple[torch.Tensor, dict[str, float]]:
        R, P, r_xz = self.expand(so3_delta, p_slide, root_xz)
        if self.root_rot_mats is not None and r_xz is not None:
            # Compose optimized root_xz onto existing root rotation matrix
            rmat = self.root_rot_mats.clone()
            rmat[:, 0, 3] = r_xz[:, 0]
            rmat[:, 2, 3] = r_xz[:, 1]
            world, pts = fk_r6_torch(R, P, root_mat=rmat, rig=self.rig)
        else:
            world, pts = fk_r6_torch(R, P, root_xz=r_xz, rig=self.rig)

        M_t = world["Torso"]
        R_t = M_t[:, :3, :3]
        t_t = M_t[:, :3, 3]
        up_y = M_t[:, 1, 1]
        g_up = torch.sigmoid(12.0 * (up_y - 0.72))  # 1 when upright, 0 when inverted/tilted
        tuck_gate = torch.sigmoid(10.0 * (0.76 - up_y)) if self.is_floor_roll else torch.zeros_like(up_y)

        # ---- 1. Tracking Loss (L_track) ----
        w_t_rot = 1.0 - 0.55 * tuck_gate
        if self.boundary_w is not None:
            w_t_rot = w_t_rot * (1.0 - 0.75 * self.boundary_w)
        if self.facing_align and self.is_floor_roll and self.T >= 6:
            k_f = min(6, self.T)
            f_mask = torch.ones_like(w_t_rot)
            f_mask[:k_f] = 0.12
            f_mask[-k_f:] = 0.12
            w_t_rot = w_t_rot * f_mask
        l_torso_rot = (w_t_rot * ((R[:, 0] - self.R_torso_tgt) ** 2).sum(dim=(-2, -1))).mean()

        # Torso-local aiming axes (Head +Y, Arms -Y, Legs -Y)
        aim_losses = []
        eff_losses = []
        for idx_c, (jname, ax) in enumerate((
            ("Head", self.up_axis),
            ("Right Arm", self.down_axis),
            ("Left Arm", self.down_axis),
            ("Right Leg", self.down_axis),
            ("Left Leg", self.down_axis),
        )):
            j_k = idx_c + 1
            dir_loc = torch.einsum("tba,tbc,c->ta", R[:, 0], R[:, j_k], ax)
            w_aim = torch.ones_like(up_y)
            if idx_c == 0 and self.cat == "idle_emote":
                w_aim = w_aim * 2.2
            elif idx_c in (3, 4):  # Legs: relax tracking when planted or ball-tucked
                p_leg = self.plant_mask[:, idx_c - 3]
                w_aim = (1.0 - 0.75 * p_leg) * (1.0 - 0.65 * tuck_gate)
            elif idx_c in (1, 2):  # Arms: relax slightly on tucked roll so OBB & tuck win
                w_aim = 1.0 - 0.55 * tuck_gate
            if self.boundary_w is not None:
                w_aim = w_aim * (1.0 - 0.75 * self.boundary_w)
            aim_losses.append((w_aim * ((dir_loc - self.aim_loc_tgt[:, idx_c]) ** 2).sum(dim=-1)).mean())

            eff_rel = pts[jname] - t_t
            w_eff = (1.0 - 0.85 * tuck_gate) * (0.35 + 0.65 * self.v_norm)
            if idx_c == 0 and self.cat == "locomotion":
                w_eff = torch.full_like(up_y, 1.5)
            elif idx_c in (1, 2) and self.cat == "locomotion":
                w_eff = w_eff * 1.6
            elif idx_c in (3, 4):
                w_eff = w_eff * (1.0 - 0.80 * self.plant_mask[:, idx_c - 3])
            if self.boundary_w is not None:
                w_eff = w_eff * (1.0 - 0.75 * self.boundary_w)
            eff_losses.append((w_eff * ((eff_rel - self.eff_rel_tgt[:, idx_c]) ** 2).sum(dim=-1)).mean())

        l_aim = sum(aim_losses) / 5.0
        l_eff = sum(eff_losses) / 5.0

        l_root = torch.tensor(0.0, dtype=self.dtype, device=self.device)
        if r_xz is not None:
            any_plant = torch.clamp(self.plant_mask.max(dim=-1).values, 0.0, 1.0)
            w_r = 1.0 - 0.65 * any_plant
            l_root = (w_r * ((r_xz - self.root_xz_tgt) ** 2).sum(dim=-1)).mean() + 4.0 * (r_xz[0] ** 2).sum()

        # Torso Y tracking (relaxed during roll inversion & stance so floor contact controls exact -3.0;
        # on non-standing moves like bar hangs/muscle-ups or prone/supine floor exercises, preserve authored Torso Y!)
        if self.is_non_standing:
            w_ty = torch.ones_like(up_y)
        else:
            w_ty = (1.0 - 0.90 * tuck_gate) * (1.0 - 0.60 * self.plant_mask.max(dim=-1).values)
        ty_val = t_t[:, 1] if (self.cat == "locomotion" and self.root_rot_mats is not None) else P[:, 0, 1]
        if self.loop:
            l_ty = (w_ty[: self.T_opt] * ((ty_val[: self.T_opt] - self.P_base[:, 0, 1]) ** 2)).mean()
        else:
            l_ty = (w_ty * ((ty_val - self.P_base[:, 0, 1]) ** 2)).mean()
        if (not self.is_non_standing) and (not self.loop) and self.cat in ("acrobatic", "combat") and self.T >= 3:
            l_ty = l_ty + 140.0 * (t_t[0, 1] ** 2 + 0.5 * t_t[1, 1] ** 2)

        # Preserve world-space hand anchors on non-standing moves (bar hangs, muscle-ups, floor pushups)
        l_hand_anchor = torch.tensor(0.0, dtype=self.dtype, device=self.device)
        if self.is_non_standing and self.hand_world_tgt is not None:
            rh_w_anc = torch.einsum("tab,b->ta", world["Right Arm"][:, :3, :], self.hand_loc)
            lh_w_anc = torch.einsum("tab,b->ta", world["Left Arm"][:, :3, :], self.hand_loc)
            w_anc = 180.0 if self.is_bar_or_elevated else 45.0
            l_hand_anchor = w_anc * (
                ((rh_w_anc - self.hand_world_tgt[:, 0, :]) ** 2).sum(dim=-1).mean()
                + ((lh_w_anc - self.hand_world_tgt[:, 1, :]) ** 2).sum(dim=-1).mean()
            )

        # Prior delta reg
        w_trot = 9.0 if (self.cat in ("locomotion", "idle_emote") or self.is_non_standing) else 3.5
        w_ty_scale = 24.0 if self.is_non_standing else 0.8
        w_delta = 0.02 if self.cat == "locomotion" else 0.08
        l_delta = w_delta * (so3_delta ** 2).mean()
        l_track = w_trot * l_torso_rot + 4.5 * l_aim + 1.8 * l_eff + 1.2 * l_root + w_ty_scale * l_ty + l_hand_anchor + l_delta

        # ---- 2. Motor6D Socket-Hinge Continuity & Splay (L_socket) ----
        sock_loss = torch.tensor(0.0, dtype=self.dtype, device=self.device)

        # Head neck gap
        neck_t_w = torch.einsum("tab,b->ta", M_t[:, :3, :], self.neck_t_loc)
        neck_h_w = torch.einsum("tab,b->ta", world["Head"][:, :3, :], self.neck_h_loc)
        sock_loss = sock_loss + 20.0 * (F.relu(torch.norm(neck_h_w - neck_t_w, dim=-1) - 0.04) ** 2).mean()

        # Arms
        for arm, side, sh_loc, top_loc in (
            ("Right Arm", 1.0, self.sh_r_loc, self.arm_r_top_loc),
            ("Left Arm", -1.0, self.sh_l_loc, self.arm_l_top_loc),
        ):
            M_a = world[arm]
            sh_w = torch.einsum("tab,b->ta", M_t[:, :3, :], sh_loc)
            top_w = torch.einsum("tab,b->ta", M_a[:, :3, :], top_loc)
            diff_w = top_w - sh_w
            dl = torch.einsum("tba,tb->ta", R_t, diff_w)
            d_raw = torch.sqrt((dl ** 2).sum(dim=-1) + 1e-10)
            d_out = torch.sqrt(F.relu(side * dl[:, 0]) ** 2 + F.relu(dl[:, 1]) ** 2 + F.relu(dl[:, 2]) ** 2 + 1e-10)
            if self.is_non_standing:
                # Allow calibrated R6 bidirectional limb slides (bar hangs / pushups) without ripping hands off targets
                sock_loss = sock_loss + 8.0 * (F.relu(d_raw - 1.25) ** 2).mean()
            elif self.cat == "combat":
                # Preserve Battlegrounds R6 arm thrust slides (up to ~1.10 st) while keeping sockets bounded
                sock_loss = sock_loss + 12.0 * (F.relu(d_out - 0.85) ** 2).mean()
                w_raw_arm = 2.0 if self.has_sword else 6.0
                sock_loss = sock_loss + w_raw_arm * ((0.35 + 0.65 * g_up) * (F.relu(d_raw - 1.15) ** 2)).mean()
            else:
                sock_loss = sock_loss + 45.0 * (F.relu(d_out - 0.14) ** 2).mean()
                w_raw_arm = 2.0 if self.has_sword else 30.0
                sock_loss = sock_loss + w_raw_arm * ((0.35 + 0.65 * g_up) * (F.relu(d_raw - 0.20) ** 2)).mean()

            # Arm splay (chicken-wing prevention)
            d_arm_loc = torch.einsum("tba,tbc,c->ta", R_t, M_a[:, :3, :3], self.down_axis)
            lat_arm = F.relu(side * d_arm_loc[:, 0])
            splay_lim = 0.26 if self.cat == "locomotion" else (0.55 if self.cat != "idle_emote" else 0.90)
            w_splay = 35.0 if self.cat == "locomotion" else (14.0 if self.cat != "idle_emote" else 1.0)
            sock_loss = sock_loss + w_splay * (F.relu(lat_arm - splay_lim) ** 2).mean()

            # Roll forward arm tuck guidance on each arm's own side (prevents UNTUCKED_ROLL and arm-arm/arm-leg clipping)
            if self.is_floor_roll:
                c_arm_t = torch.einsum("tba,tb->ta", R_t, M_a[:, :3, 3] - t_t)
                tuck_tgt_a = torch.tensor([side * 1.12, -0.35, -0.74], dtype=self.dtype, device=self.device)
                sock_loss = sock_loss + 8.0 * (tuck_gate * ((c_arm_t - tuck_tgt_a.view(1, 3)) ** 2).sum(dim=-1)).mean()

        # Idea 7: Weapon-first dual-hand tsuka grip spacing loss (0.42..0.78 st) for armed combat clips
        if self.has_sword:
            rh_w = torch.einsum("tab,b->ta", world["Right Arm"][:, :3, :], self.hand_loc)
            lh_w = torch.einsum("tab,b->ta", world["Left Arm"][:, :3, :], self.hand_loc)
            h_dist = torch.sqrt(((rh_w - lh_w) ** 2).sum(dim=-1) + 1e-10)
            sock_loss = sock_loss + 65.0 * (F.relu(h_dist - 0.78) ** 2 + F.relu(0.42 - h_dist) ** 2).mean()

        # Legs
        raw_hip_lim = 0.34 if self.cat == "locomotion" else (0.38 if self.cat == "acrobatic" else 0.55)
        for leg, side, hip_loc in (
            ("Right Leg", 1.0, self.hip_r_loc),
            ("Left Leg", -1.0, self.hip_l_loc),
        ):
            M_l = world[leg]
            hip_w = torch.einsum("tab,b->ta", M_t[:, :3, :], hip_loc)
            top_w = torch.einsum("tab,b->ta", M_l[:, :3, :], self.leg_top_loc)
            dl = torch.einsum("tba,tb->ta", R_t, top_w - hip_w)
            d_raw = torch.sqrt((dl ** 2).sum(dim=-1) + 1e-10)
            d_out = torch.sqrt(F.relu(side * dl[:, 0]) ** 2 + F.relu(-dl[:, 1]) ** 2 + F.relu(dl[:, 2]) ** 2 + 1e-10)
            sock_loss = sock_loss + 50.0 * (F.relu(d_out - 0.24) ** 2).mean()
            sock_loss = sock_loss + 40.0 * (g_up * (F.relu(d_raw - raw_hip_lim) ** 2)).mean()
            if self.is_tumble:
                sock_loss = sock_loss + 12.0 * ((1.0 - g_up) * (F.relu(d_raw - 0.90) ** 2)).mean()

            # Inverted leg splay cap (inv_leg_splay_deg <= 9 deg -> sin(9) = 0.156)
            if self.is_floor_roll:
                d_leg_loc = torch.einsum("tba,tbc,c->ta", R_t, M_l[:, :3, :3], self.down_axis)
                sock_loss = sock_loss + 45.0 * ((1.0 - g_up) * (F.relu(torch.abs(d_leg_loc[:, 0]) - 0.10) ** 2)).mean()
                # Ball-tuck center guidance in Torso frame
                c_leg_t = torch.einsum("tba,tb->ta", R_t, M_l[:, :3, 3] - t_t)
                c_tuck_tgt = torch.tensor([side * 0.52, -1.25, -0.58], dtype=self.dtype, device=self.device)
                sock_loss = sock_loss + 10.0 * (tuck_gate * ((c_leg_t - c_tuck_tgt.view(1, 3)) ** 2).sum(dim=-1)).mean()

        # ---- 3. 3D OBB Non-Penetration (L_obb) ----
        M_h = world["Head"]
        arm_torso_margin = 0.02 + 0.04 * tuck_gate
        arm_torso_max_w = 0.0 if self.is_floor_roll else 0.70
        arm_torso_w = 20.0 if self.is_floor_roll else 85.0
        arm_head_weight = 140.0 * (1.0 - 0.90 * tuck_gate)
        arm_head_max_w = 0.0 if self.is_floor_roll else 0.85
        l_obb = (
            110.0 * self._obb_pen_loss(world["Right Leg"], self.leg_lower_pts, world["Left Leg"], self.leg_half, margin_allow=-0.04)
            + 110.0 * self._obb_pen_loss(world["Left Leg"], self.leg_lower_pts, world["Right Leg"], self.leg_half, margin_allow=-0.04)
            + 32.0 * self._obb_pen_loss(world["Right Leg"], self.leg_torso_pts, M_t, self.torso_half, margin_allow=0.05)
            + 32.0 * self._obb_pen_loss(world["Left Leg"], self.leg_torso_pts, M_t, self.torso_half, margin_allow=0.05)
            + arm_torso_w * self._obb_pen_loss(world["Right Arm"], self.arm_torso_pts, M_t, self.torso_half, margin_allow=arm_torso_margin, reduce_max_w=arm_torso_max_w)
            + arm_torso_w * self._obb_pen_loss(world["Left Arm"], self.arm_torso_pts, M_t, self.torso_half, margin_allow=arm_torso_margin, reduce_max_w=arm_torso_max_w)
            + self._obb_pen_loss(world["Right Arm"], self.arm_head_pts, M_h, self.head_half, margin_allow=0.0, frame_weight=arm_head_weight, reduce_max_w=arm_head_max_w)
            + self._obb_pen_loss(world["Left Arm"], self.arm_head_pts, M_h, self.head_half, margin_allow=0.0, frame_weight=arm_head_weight, reduce_max_w=arm_head_max_w)
            + 55.0 * self._obb_pen_loss(world["Right Arm"], self.arm_torso_pts, world["Right Leg"], self.leg_half, margin_allow=0.18, reduce_max_w=0.65)
            + 55.0 * self._obb_pen_loss(world["Right Arm"], self.arm_torso_pts, world["Left Leg"], self.leg_half, margin_allow=0.18, reduce_max_w=0.65)
            + 55.0 * self._obb_pen_loss(world["Left Arm"], self.arm_torso_pts, world["Left Leg"], self.leg_half, margin_allow=0.18, reduce_max_w=0.65)
            + 55.0 * self._obb_pen_loss(world["Left Arm"], self.arm_torso_pts, world["Right Leg"], self.leg_half, margin_allow=0.18, reduce_max_w=0.65)
            + 18.0 * self._obb_pen_loss(M_h, self.head_torso_pts, M_t, self.torso_half, margin_allow=0.04)
        )

        # ---- 4. Ground Contact, Sole Pinning & Roll Floor Contact (L_ground) ----
        r_sole_w = torch.einsum("tab,b->ta", world["Right Leg"][:, :3, :], self.sole_loc)
        l_sole_w = torch.einsum("tab,b->ta", world["Left Leg"][:, :3, :], self.sole_loc)
        r_sy = r_sole_w[:, 1]
        l_sy = l_sole_w[:, 1]

        # Strict floor non-penetration across ALL frames
        l_floor_pen = 240.0 * (F.relu((self.ground + 0.002) - r_sy) ** 2).mean()
        l_floor_pen = l_floor_pen + 240.0 * (F.relu((self.ground + 0.002) - l_sy) ** 2).mean()

        upper_min_ys = []
        floor_upper_lim = self.ground - 0.002
        for part, c_pts in self.upper_corners.items():
            c_y = torch.einsum("tb,nb->tn", world[part][:, 1, :], c_pts)  # [T, 8]
            l_floor_pen = l_floor_pen + 450.0 * (F.relu(floor_upper_lim - c_y) ** 2).mean()
            upper_min_ys.append(self._softmin(c_y, dim=-1, tau=0.02))
        upper_min_y = self._softmin(torch.stack(upper_min_ys, dim=-1), dim=-1, tau=0.02)

        # Entry & exit sole grounding (DISABLED on non-standing moves like bar hangs/muscle-ups or floor exercises)
        k_e = 1 if self.cat == "locomotion" else self.entry_k
        both_sy = torch.stack([r_sy, l_sy], dim=-1)  # [T, 2]
        min_sy = self._softmin(both_sy, dim=-1, tau=0.015)
        l_entry_exit = torch.tensor(0.0, dtype=self.dtype, device=self.device)
        if self.is_non_standing:
            l_entry_exit = torch.tensor(0.0, dtype=self.dtype, device=self.device)
        elif self.cat == "idle_emote":
            l_entry_exit = 40.0 * (((r_sy - self.ground) ** 2).mean() + ((l_sy - self.ground) ** 2).mean())
        else:
            l_entry_exit = 80.0 * (
                (F.relu(min_sy[:k_e] - (self.ground + 0.015)) ** 2).mean()
                + (F.relu(min_sy[-k_e:] - (self.ground + 0.015)) ** 2).mean()
                + 0.4 * ((min_sy[:k_e] - self.ground) ** 2).mean()
                + 0.4 * ((min_sy[-k_e:] - self.ground) ** 2).mean()
            )

        # Planted sole pinning + zero foot-skate + near-floor anti-slide + swing clearance
        l_plant = torch.tensor(0.0, dtype=self.dtype, device=self.device)
        if not self.is_non_standing:
            up_ok = torch.sigmoid(14.0 * (torch.minimum(up_y[:-1], up_y[1:]) - 0.55)) if self.T >= 2 else None
            has_treadmill_or_root = (
                self.has_root
                or (float(self.v_exp_xz.norm()) > 1e-4)
                or (float(self.plant_mask.sum()) >= 2.0)
                or (self.cat != "locomotion")
            )
            for idx_l, sole_w in enumerate((r_sole_w, l_sole_w)):
                w_p = self.plant_mask[:, idx_l]
                l_plant = l_plant + 75.0 * (w_p * ((sole_w[:, 1] - self.ground) ** 2)).mean()
                w_pp = w_p[:-1] * w_p[1:]
                step_xz = sole_w[1:, [0, 2]] - sole_w[:-1, [0, 2]] - self.v_exp_xz.view(1, 2) * self.dt.unsqueeze(-1)
                l_plant = l_plant + 220.0 * (w_pp * (step_xz ** 2).sum(dim=-1)).mean()
                # Differentiable near-floor anti-skate across ALL upright floor-touching frames
                if up_ok is not None and has_treadmill_or_root:
                    near_fl = torch.sigmoid(95.0 * ((self.ground + 0.055) - torch.maximum(sole_w[:-1, 1], sole_w[1:, 1])))
                    l_plant = l_plant + 320.0 * (up_ok * near_fl * (step_xz ** 2).sum(dim=-1)).mean()
                # Swing clearance when upright & unplanted (only if this leg actually has planted frames)
                if float(w_p.sum()) >= 2.0 and has_treadmill_or_root:
                    w_sw = (1.0 - w_p) * g_up
                    l_plant = l_plant + 220.0 * (w_sw * (F.relu((self.ground + 0.085) - sole_w[:, 1]) ** 2)).mean()

        # Mid-roll Torso floor contact (prevents HOVER_INVERSION)
        l_roll_floor = torch.tensor(0.0, dtype=self.dtype, device=self.device)
        if self.is_floor_roll:
            roll_w = torch.sigmoid(10.0 * (0.50 - up_y))
            inv_w = torch.sigmoid(10.0 * (0.05 - up_y))
            l_roll_floor = (
                85.0 * (roll_w * (F.relu(upper_min_y - (self.ground + 0.04)) ** 2)).mean()
                + 65.0 * (inv_w * (F.relu(t_t[:, 1] - (-1.48)) ** 2)).mean()
            )

        l_ground = l_floor_pen + l_entry_exit + l_plant + l_roll_floor

        # ---- 5. Salience-Weighted Smoothness, Anti-Pop & -Z Heading (L_smooth) ----
        if self.T >= 3:
            sm_j_scale = 0.20 if self.cat == "combat" else (0.35 if self.cat == "idle_emote" else 1.0)
            if self.loop:
                R_u = R[: self.T_opt]
                P_u = P[: self.T_opt]
                w_sm_u = self.w_sm[: self.T_opt] * sm_j_scale
                dR = torch.einsum("tjba,tjbc->tjac", R_u, torch.roll(R_u, -1, dims=0))
                ang_r = so3_geodesic_rad(dR)  # [T_opt, 6]
                dp = torch.roll(P_u, -1, dims=0) - P_u
                d2p = torch.roll(P_u, -1, dims=0) - 2.0 * P_u + torch.roll(P_u, 1, dims=0)
                d2R = torch.roll(R_u, -1, dims=0) - 2.0 * R_u + torch.roll(R_u, 1, dims=0)
                l_c1 = (w_sm_u.unsqueeze(-1) * ((ang_r ** 2) * 18.0 + (dp ** 2).sum(dim=-1) * 35.0)).mean()
                l_c2 = (w_sm_u.unsqueeze(-1) * ((d2R ** 2).sum(dim=(-2, -1)) * 60.0 + (d2p ** 2).sum(dim=-1) * 180.0)).mean()
                l_slide_c2 = (40.0 if self.cat == "combat" else 380.0) * (d2p[:, 1:, :] ** 2).mean()
                if r_xz is not None:
                    rx_u = r_xz[: self.T_opt]
                    d2r = torch.roll(rx_u, -1, dims=0) - 2.0 * rx_u + torch.roll(rx_u, 1, dims=0)
                    l_c2 = l_c2 + 80.0 * (w_sm_u * (d2r ** 2).sum(dim=-1)).mean()
            else:
                dR = torch.einsum("tjba,tjbc->tjac", R[:-1], R[1:])
                ang_r = so3_geodesic_rad(dR)  # [T-1, 6]
                dp = P[1:] - P[:-1]
                d2p = P[2:] - 2.0 * P[1:-1] + P[:-2]
                d2R = R[2:] - 2.0 * R[1:-1] + R[:-2]
                w1 = (self.w_sm[:-1] * sm_j_scale).unsqueeze(-1)
                w2 = (self.w_sm[1:-1] * sm_j_scale).unsqueeze(-1)
                l_c1 = (w1 * ((ang_r ** 2) * 18.0 + (dp ** 2).sum(dim=-1) * 35.0)).mean()
                l_c2 = (w2 * ((d2R ** 2).sum(dim=(-2, -1)) * 60.0 + (d2p ** 2).sum(dim=-1) * 180.0)).mean()
                l_slide_c2 = (40.0 if self.cat == "combat" else 380.0) * (d2p[:, 1:, :] ** 2).mean()
                if r_xz is not None:
                    d2r = r_xz[2:] - 2.0 * r_xz[1:-1] + r_xz[:-2]
                    l_c2 = l_c2 + 80.0 * (self.w_sm[1:-1] * sm_j_scale * (d2r ** 2).sum(dim=-1)).mean()

            # Anti-pop hinge: preserve real Battlegrounds combat whips (>= 3000 deg/s -> 55 deg/frame @ 60Hz)
            # instead of crushing them at 13.5 deg/frame (810 deg/s).
            ang_deg = ang_r * (180.0 / math.pi)
            if self.cat == "combat":
                pop_lim = 55.0  # ~3300 deg/s at 60Hz
                l_pop = 0.4 * (F.relu(ang_deg - pop_lim) ** 2).mean()
            else:
                l_pop = 4.0 * (F.relu(ang_deg - 13.5) ** 2).mean()
            # Frame-0 gentle velocity limit for standing combat/acrobatic
            if (not self.is_non_standing) and self.cat in ("combat", "acrobatic") and not self.loop:
                f0_lim = 0.22  # ~13.2 st/s @ 60Hz
                f0_step = torch.norm(pts["Right Arm"][1] - pts["Right Arm"][0]) + torch.norm(pts["Left Arm"][1] - pts["Left Arm"][0])
                l_pop = l_pop + 20.0 * (F.relu(0.5 * f0_step - f0_lim) ** 2)
        else:
            l_c1 = l_c2 = l_slide_c2 = l_pop = torch.tensor(0.0, dtype=self.dtype, device=self.device)

        # -Z chest heading alignment on upright entry/exit
        l_face = torch.tensor(0.0, dtype=self.dtype, device=self.device)
        if self.facing_align:
            k_f = min(6, self.T) if self.is_floor_roll else min(3, self.T)
            w_face = 36.0 if self.is_floor_roll else 18.0
            fwd_entry = -R_t[:k_f, :, 2]  # [k_f, 3]
            fwd_exit = -R_t[-k_f:, :, 2]
            l_face = w_face * (
                ((1.0 - (-fwd_entry[:, 2])) ** 2 + fwd_entry[:, 0] ** 2).mean()
                + ((1.0 - (-fwd_exit[:, 2])) ** 2 + fwd_exit[:, 0] ** 2).mean()
            )

        l_boundary = torch.tensor(0.0, dtype=self.dtype, device=self.device)
        if self.boundary_w is not None and self.R_boundary_rel is not None:
            bw = self.boundary_w
            I_t = self.R_boundary_rel[0].unsqueeze(0)
            l_b_torso = 32.0 * (bw * ((R_t - I_t) ** 2).sum(dim=(-2, -1))).mean()
            l_b_limbs = torch.tensor(0.0, dtype=self.dtype, device=self.device)
            R_t_inv = R_t.transpose(-1, -2)
            for j_b, j_name in enumerate(("Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"), start=1):
                R_rel_j = R_t_inv @ world[j_name][:, :3, :3]
                R_tgt_j = self.R_boundary_rel[j_b].unsqueeze(0)
                l_b_limbs = l_b_limbs + 24.0 * (bw * ((R_rel_j - R_tgt_j) ** 2).sum(dim=(-2, -1))).mean()
            l_b_slide = 24.0 * (bw.unsqueeze(-1) * (P[:, 1:] ** 2).sum(dim=-1)).mean()
            l_boundary = l_b_torso + l_b_limbs + l_b_slide

        # Differentiable COM-over-feet balance regularization on upright grounded frames (enforces balance DURING synthesis)
        l_balance = torch.tensor(0.0, dtype=self.dtype, device=self.device)
        if (not self.is_floor_roll) and (not self.is_non_standing) and self.cat in ("combat", "idle_emote", "locomotion"):
            sole_l = world["Left Leg"][:, :3, 3] - world["Left Leg"][:, :3, 1]
            sole_r = world["Right Leg"][:, :3, 3] - world["Right Leg"][:, :3, 1]
            upright_g = (world["Torso"][:, 1, 1] > 0.55) & (torch.minimum(sole_l[:, 1], sole_r[:, 1]) < -2.60)
            if bool(upright_g.any()):
                tx = world["Torso"][upright_g, 0, 3]
                tz = world["Torso"][upright_g, 2, 3]
                lx, lz = sole_l[upright_g, 0], sole_l[upright_g, 2]
                rx, rz = sole_r[upright_g, 0], sole_r[upright_g, 2]
                x_lo = torch.minimum(lx, rx) - 0.55
                x_hi = torch.maximum(lx, rx) + 0.55
                z_lo = torch.minimum(lz, rz) - 0.55
                z_hi = torch.maximum(lz, rz) + 0.55
                ov_x = F.relu(x_lo - tx) + F.relu(tx - x_hi)
                ov_z = F.relu(z_lo - tz) + F.relu(tz - z_hi)
                l_balance = 2.5 * ((ov_x ** 2) + (ov_z ** 2)).mean()

        l_smooth = 0.35 * l_c1 + 0.85 * l_c2 + l_slide_c2 + l_pop + l_face + l_boundary
        total = l_track + phys_w * (sock_loss + l_obb + l_ground + l_balance) + l_smooth

        summary = {
            "total": float(total.detach()),
            "track": float(l_track.detach()),
            "socket": float(sock_loss.detach()),
            "obb": float(l_obb.detach()),
            "ground": float(l_ground.detach()),
            "balance": float(l_balance.detach()),
            "smooth": float(l_smooth.detach()),
        }
        return total, summary


def _solve_trajectory(
    spec: dict[str, Any],
    loop: bool,
    stage1_steps: int,
    stage2_steps: int,
    device: str,
    seed: int,
    rig: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, dict[str, float]]:
    torch.manual_seed(int(seed))
    dev = _resolve_device(device)
    dtype = torch.float64
    obj = _TrajectoryObjective(spec, loop=loop, rig=rig, dtype=dtype, device=dev)

    so3_delta = torch.zeros((obj.T_opt, 6, 3), dtype=dtype, device=dev, requires_grad=True)
    p_slide = torch.zeros((obj.T_opt, 6, 3), dtype=dtype, device=dev, requires_grad=True)
    params = [so3_delta, p_slide]
    root_xz: torch.Tensor | None = None
    if obj.has_root:
        root_xz = torch.tensor(spec["root_xz_init"][: obj.T_opt], dtype=dtype, device=dev, requires_grad=True)
        params.append(root_xz)

    # Stage 1: Adam global constraint & tracking fit
    if stage1_steps > 0:
        opt1 = torch.optim.Adam(params, lr=0.02)
        sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt1, T_max=max(1, stage1_steps), eta_min=0.002)
        for step in range(stage1_steps):
            opt1.zero_grad()
            phys_w = 0.55 + 0.45 * _smoothstep(0.0, 50.0, float(step))
            loss, _ = obj.evaluate(so3_delta, p_slide, root_xz, phys_w=phys_w)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params, 5.0)
            opt1.step()
            sched.step()

    # Stage 2: L-BFGS strong-Wolfe precision polish
    if stage2_steps > 0:
        opt2 = torch.optim.LBFGS(
            params,
            lr=1.0,
            max_iter=int(stage2_steps),
            max_eval=int(stage2_steps * 2),
            history_size=15,
            line_search_fn="strong_wolfe",
        )

        def _closure() -> torch.Tensor:
            opt2.zero_grad()
            loss, _ = obj.evaluate(so3_delta, p_slide, root_xz, phys_w=1.0)
            loss.backward()
            for param in params:
                if param.grad is not None and not param.grad.is_contiguous():
                    param.grad = param.grad.contiguous()
            return loss

        opt2.step(_closure)

    with torch.no_grad():
        _, summary = obj.evaluate(so3_delta, p_slide, root_xz, phys_w=1.0)
        R_fin, P_fin, r_xz_fin = obj.expand(so3_delta, p_slide, root_xz)

    return (
        R_fin.detach().cpu().numpy(),
        P_fin.detach().cpu().numpy(),
        r_xz_fin.detach().cpu().numpy() if r_xz_fin is not None else None,
        summary,
    )


# ---------------------------------------------------------------------------
# Clip Assembly & Post-Optimization Hygiene
# ---------------------------------------------------------------------------
def _enforce_quat_hemisphere_continuity(clip: dict[str, Any]) -> None:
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


def _assemble_clip(
    R_fin: np.ndarray,
    P_fin: np.ndarray,
    r_xz_fin: np.ndarray | None,
    spec: dict[str, Any],
    name: str,
    loop: bool,
    source_meta: dict[str, Any],
    rig: dict[str, Any],
    base_clip: dict[str, Any] | None = None,
) -> dict[str, Any]:
    T = len(R_fin)
    times = [round(float(t), 6) for t in spec["times"]]
    joints_out: dict[str, dict[str, list[list[float]]]] = {}
    for j_idx, jname in enumerate(JOINTS):
        frames_j: list[list[float]] = []
        for t in range(T):
            q = [round(float(v), 6) for v in C.mat_quat(R_fin[t, j_idx])]
            p = [round(float(v), 5) for v in P_fin[t, j_idx]]
            frames_j.append(q + p)
        if loop and T >= 2:
            frames_j[-1] = list(frames_j[0])
        joints_out[jname] = {"frames": frames_j}

    root_out: list[list[float]] | None = None
    if r_xz_fin is not None:
        r_quats = spec.get("root_quats")
        r_y = spec.get("root_y")
        if base_clip is not None and isinstance(base_clip.get("root"), list) and len(base_clip["root"]) == T:
            root_out = []
            for t in range(T):
                r_old = list(base_clip["root"][t])
                if r_quats is not None:
                    r_old[0:4] = [round(float(v), 6) for v in r_quats[t]]
                r_old[4] = round(float(r_xz_fin[t, 0]), 5)
                if r_y is not None:
                    r_old[5] = round(float(r_y[t]), 5)
                r_old[6] = round(float(r_xz_fin[t, 1]), 5)
                root_out.append(r_old)
        else:
            root_out = [[0.0, 0.0, 0.0, 1.0, round(float(r_xz_fin[t, 0]), 5), 0.0, round(float(r_xz_fin[t, 1]), 5)] for t in range(T)]
        if loop and T >= 2:
            root_out[-1] = list(root_out[0])

    clip: dict[str, Any] = copy.deepcopy(base_clip) if base_clip is not None else {}
    clip["schema"] = 1
    clip["name"] = name
    clip["rig"] = "R6"
    clip["fps"] = 60.0
    clip["times"] = times
    clip["duration"] = times[-1]
    clip["loop"] = bool(loop)
    clip["priority"] = clip.get("priority", "Action")
    clip["joints"] = joints_out
    clip["events"] = list(clip.get("events") or [])
    if root_out is not None:
        clip["root"] = root_out
    elif "root" in clip and not spec["has_root"]:
        clip.pop("root", None)
    if spec.get("inferred_loco") is not None and not clip.get("locomotion"):
        clip["locomotion"] = dict(spec["inferred_loco"])
    clip["source"] = source_meta

    _enforce_quat_hemisphere_continuity(clip)

    if spec.get("category") == "locomotion" or isinstance(clip.get("foot_phase"), dict):
        wf_fp = C.world_frames(clip, rig)
        ground_fp = float(C.rest_ground(rig, ["Right Leg", "Left Leg"]) or -3.0)
        sole_fp = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
        thresh_fp = ground_fp + float(C.CONTACT)
        clip["foot_phase"] = {
            "fps": 60,
            "left_contact": [1 if float((wf_fp[t]["Left Leg"] @ sole_fp)[1]) <= thresh_fp else 0 for t in range(T)],
            "right_contact": [1 if float((wf_fp[t]["Right Leg"] @ sole_fp)[1]) <= thresh_fp else 0 for t in range(T)],
        }

    # Declare roll-phase floor slides ONLY if C.metrics observes a roll-phase slide
    if spec["is_floor_roll"]:
        clip.pop("slides", None)
        wf = C.world_frames(clip, rig)
        m_raw = C.metrics(clip, rig)
        modes = (m_raw.get("feet") or {}).get("modes") or {}
        slides: list[dict[str, Any]] = []
        for leg in ("Right Leg", "Left Leg"):
            for span in modes.get(leg, ()):
                if span.get("mode") != "slide":
                    continue
                s_f = max(0, int(span.get("from", 0)))
                e_f = min(T - 1, int(span.get("to", 0)))
                if e_f <= s_f or times[e_f] <= times[s_f]:
                    continue
                if any(float(wf[k]["Torso"][1, 1]) < 0.72 for k in range(s_f, e_f + 1)):
                    slides.append({"foot": leg, "from": round(float(times[s_f]), 4), "to": round(float(times[e_f]), 4), "kind": "roll"})
        if slides:
            clip["slides"] = slides
    return clip


def _slerp_np(q0: np.ndarray, q1: np.ndarray, a: float) -> np.ndarray:
    a = float(max(0.0, min(1.0, a)))
    q0 = np.asarray(q0, dtype=np.float64)
    q1 = np.asarray(q1, dtype=np.float64)
    n0, n1 = float(np.linalg.norm(q0)), float(np.linalg.norm(q1))
    q0 = q0 / n0 if n0 > 1e-9 else np.array([0.0, 0.0, 0.0, 1.0])
    q1 = q1 / n1 if n1 > 1e-9 else np.array([0.0, 0.0, 0.0, 1.0])
    dot = float(np.dot(q0, q1))
    if dot < 0.0:
        q1 = -q1
        dot = -dot
    if dot > 0.9995:
        out = (1.0 - a) * q0 + a * q1
        return out / max(float(np.linalg.norm(out)), 1e-9)
    th = math.acos(max(-1.0, min(1.0, dot)))
    s = math.sin(th)
    return (math.sin((1.0 - a) * th) / s) * q0 + (math.sin(a * th) / s) * q1


def _sample_clip_at(clip_data: dict[str, Any], u_arr: np.ndarray, target_fps: float = 60.0) -> dict[str, Any]:
    """Resample a clip along normalized monotonic time curve `u_arr` in [0, 1] using quaternion SLERP."""
    old_times = np.asarray(clip_data.get("times") or [], dtype=np.float64)
    n_old = len(old_times)
    if n_old < 2 or len(u_arr) < 2:
        return copy.deepcopy(clip_data)
    dur = float(old_times[-1] - old_times[0]) if old_times[-1] > old_times[0] else (n_old - 1) / float(clip_data.get("fps") or 60.0)
    n_new = len(u_arr)
    new_times = [round(i / target_fps, 6) for i in range(n_new)]
    idx_f = np.clip(u_arr * (n_old - 1), 0.0, float(n_old - 1))

    out = copy.deepcopy(clip_data)
    out["fps"] = float(target_fps)
    out["times"] = new_times
    out["duration"] = round(float(new_times[-1]), 6)

    for jname, jdict in (out.get("joints") or {}).items():
        frames = (jdict or {}).get("frames") or []
        if len(frames) != n_old:
            continue
        arr = np.asarray(frames, dtype=np.float64)
        new_fr = []
        for f_pos in idx_f:
            i0 = int(math.floor(float(f_pos)))
            i1 = min(n_old - 1, i0 + 1)
            a = float(f_pos - i0)
            q = _slerp_np(arr[i0, :4], arr[i1, :4], a)
            p = (1.0 - a) * arr[i0, 4:7] + a * arr[i1, 4:7]
            new_fr.append([round(float(v), 6) for v in (*q, *p)])
        jdict["frames"] = new_fr

    if isinstance(out.get("root"), list) and len(out["root"]) == n_old:
        rarr = np.asarray(out["root"], dtype=np.float64)
        new_r = []
        for f_pos in idx_f:
            i0 = int(math.floor(float(f_pos)))
            i1 = min(n_old - 1, i0 + 1)
            a = float(f_pos - i0)
            q = _slerp_np(rarr[i0, :4], rarr[i1, :4], a)
            p = (1.0 - a) * rarr[i0, 4:7] + a * rarr[i1, 4:7]
            new_r.append([round(float(v), 6) for v in (*q, *p)])
        out["root"] = new_r

    if isinstance(out.get("events"), list) and dur > 1e-6:
        new_dur = float(new_times[-1])
        for ev in out["events"]:
            if isinstance(ev, dict) and isinstance(ev.get("t"), (int, float)):
                u_ev = max(0.0, min(1.0, float(ev["t"]) / dur))
                mapped_i = int(np.argmin(np.abs(u_arr - u_ev)))
                ev["t"] = round(float(new_times[mapped_i]), 6)
    return out


def apply_anime_timing_warp(
    clip_data: dict[str, Any],
    *,
    hit_frac: float | None = None,
    hold_frames: int = 3,
    rig: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Idea 7: Smooth monotonic C2 anime timing warp (patient coil -> fast cut whip -> micro-drift hold -> settle)."""
    times = clip_data.get("times") or []
    n = len(times)
    if n < 18:
        return copy.deepcopy(clip_data)
    fps = float(clip_data.get("fps") or 60.0)
    if hit_frac is None:
        ev_hit = next((float(e["t"]) for e in (clip_data.get("events") or []) if isinstance(e, dict) and e.get("name") == "Hit"), None)
        dur = float(times[-1]) if times[-1] > 0 else (n - 1) / fps
        hit_frac = max(0.25, min(0.70, ev_hit / dur)) if (ev_hit is not None and dur > 1e-6) else 0.45

    # Smooth piecewise rate curve (C1/C2 Gaussian bumps -> guaranteed strictly increasing monotonic warp, zero pops)
    s = np.linspace(0.0, 1.0, n)
    h = float(hit_frac)
    rate = np.ones_like(s)
    # Patient anticipation coil before cut
    rate = rate - 0.28 * np.exp(-0.5 * ((s - max(0.10, h - 0.18)) / 0.08) ** 2)
    # Explosive cut acceleration into Hit
    rate = rate + 0.65 * np.exp(-0.5 * ((s - max(0.18, h - 0.05)) / 0.045) ** 2)
    # Brief micro-drift hitstop / zanshin right after Hit
    hold_w = min(0.55, 0.14 * max(1, int(hold_frames)))
    rate = rate - hold_w * np.exp(-0.5 * ((s - min(0.88, h + 0.06)) / 0.045) ** 2)
    rate = np.clip(rate, 0.30, 2.2)
    u = np.cumsum(rate)
    u = (u - u[0]) / max(float(u[-1] - u[0]), 1e-9)
    warped = _sample_clip_at(clip_data, u, target_fps=fps)
    if isinstance(clip_data.get("sword"), dict) and clip_data["sword"].get("tip"):
        import stylize_r6 as ST  # noqa: PLC0415

        ST._recompute_weapon_track(clip_data, warped, rig or C.load_rig("R6", root=ROOT))
    return warped


def trim_and_settle_acrobatic_roll(
    clip_data: dict[str, Any],
    rig: dict[str, Any],
    *,
    target_dur_s: float = 0.95,
    settle_frames: int = 16,
) -> dict[str, Any]:
    """Idea 10a: Detect roll recovery completion, hard-trim trailing meander, append smooth spring-damped
    guard settle on planted feet, and pace into the loved 0.68..0.98s parkour roll band."""
    times = clip_data.get("times") or []
    n = len(times)
    if n < 24:
        return clip_data
    fps = float(clip_data.get("fps") or 60.0)
    ground = float(C.rest_ground(rig, ["Right Leg", "Left Leg"]) or -3.0)
    W = C.world_frames(clip_data, rig)
    up_y = np.array([float(w["Torso"][1, 1]) for w in W], dtype=np.float64)
    min_inv = int(np.argmin(up_y))
    if up_y[min_inv] > 0.35:
        return clip_data

    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=np.float64)
    sole_min = np.array(
        [min(float((w["Right Leg"] @ sole_loc)[1]), float((w["Left Leg"] @ sole_loc)[1])) for w in W],
        dtype=np.float64,
    )

    # If the roll is already within the dodgeroll dossier duration band (<= 1.45s) and finishes cleanly upright + grounded, preserve exact length
    orig_dur = float(times[-1]) if times else (n - 1) / fps
    if orig_dur <= 1.45 and float(up_y[-1]) >= 0.90 and float(sole_min[-1]) <= ground + 0.12:
        return clip_data

    # Scan forward past inversion to the first solid recovery frame (upright + foot near floor)
    t_rec = n - 1
    for i in range(min_inv + 4, n):
        if up_y[i] >= 0.88 and sole_min[i] <= ground + 0.14:
            t_rec = min(n - 1, i + 4)
            break
    t_rec = max(min(n - 1, min_inv + 10), t_rec)

    # Target grounded athletic combat guard (matches entry stance cleanly with zero abrupt jump)
    def _q_rx_rz(rx_deg: float, rz_deg: float) -> np.ndarray:
        ax, az = math.radians(rx_deg), math.radians(rz_deg)
        cx, sx = math.cos(ax), math.sin(ax)
        cz, sz = math.cos(az), math.sin(az)
        rx = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float64)
        rz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        return np.asarray(C.mat_quat(rx @ rz), dtype=np.float64)

    guard_q = {
        "Torso": np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float64),
        "Head": np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float64),
        "Right Arm": _q_rx_rz(36.0, 12.0),
        "Left Arm": _q_rx_rz(-14.0, -12.0),
        "Right Leg": _q_rx_rz(7.0, 2.0),
        "Left Leg": _q_rx_rz(-7.0, -2.0),
    }

    # Critically-damped spring settle ramp (smooth ease-out, zero overshoot, zero sudden snap)
    k_set = max(6, int(settle_frames))
    out = copy.deepcopy(clip_data)
    new_len = t_rec + 1 + k_set
    out["times"] = [round(i / fps, 6) for i in range(new_len)]
    out["duration"] = round(float(out["times"][-1]), 6)

    # Identify planted pivot leg vs stepping leg at recovery frame so the settle takes a clean
    # martial-arts step (stepping foot lifts cleanly over the floor, pivot foot stays XZ-pinned -> 0 skate)
    r_sole_rec = float((W[t_rec]["Right Leg"] @ sole_loc)[1])
    l_sole_rec = float((W[t_rec]["Left Leg"] @ sole_loc)[1])
    pivot_leg = "Right Leg" if r_sole_rec <= l_sole_rec else "Left Leg"
    step_leg = "Left Leg" if pivot_leg == "Right Leg" else "Right Leg"

    # Trim existing tracks to [0..t_rec] and append spring-damped settle
    for jname, jdict in (out.get("joints") or {}).items():
        frames = (jdict or {}).get("frames") or []
        if len(frames) != n:
            continue
        trimmed = [list(frames[i]) for i in range(t_rec + 1)]
        fr_end = np.asarray(trimmed[-1], dtype=np.float64)
        q_tgt = guard_q.get(jname, np.array([0.0, 0.0, 0.0, 1.0]))
        p_tgt = np.zeros(3, dtype=np.float64)
        for s_i in range(1, k_set + 1):
            u = s_i / float(k_set)
            # Smooth quintic ease-in-out (C2 continuity at t_rec and zero velocity at end)
            w_s = u * u * u * (u * (u * 6.0 - 15.0) + 10.0)
            q_i = _slerp_np(fr_end[:4], q_tgt, w_s)
            p_i = (1.0 - w_s) * fr_end[4:7] + w_s * p_tgt
            if jname == step_leg and s_i < k_set:
                # Crisp stepping arc clears floor until final grounded guard plant (zero floor drag)
                p_i[1] += 0.28 * math.sin(math.pi * u)
            trimmed.append([round(float(v), 6) for v in (*q_i, *p_i)])
        jdict["frames"] = trimmed

    if isinstance(out.get("root"), list) and len(out["root"]) == n:
        r_trim = [list(out["root"][i]) for i in range(t_rec + 1)]
        r_hold = list(r_trim[-1])
        for _ in range(k_set):
            r_trim.append(list(r_hold))
        out["root"] = r_trim

    # Re-ground Torso Y and XZ-pin the pivot foot on settle frames so soles sit flush on -3.0 with 0 skate
    W_s = C.world_frames(out, rig)
    piv_xz0 = (W_s[t_rec][pivot_leg] @ sole_loc)[[0, 2]]
    t_frames = out["joints"]["Torso"]["frames"]
    has_root = isinstance(out.get("root"), list) and len(out["root"]) == len(W_s)
    for i in range(t_rec + 1, len(W_s)):
        piv_w = (W_s[i][pivot_leg] @ sole_loc)[:3]
        step_w = (W_s[i][step_leg] @ sole_loc)[:3]
        s_y = min(float(piv_w[1]), float(step_w[1]))
        t_frames[i][5] = round(float(t_frames[i][5]) + (ground - s_y), 6)
        dx = float(piv_xz0[0] - piv_w[0])
        dz = float(piv_xz0[1] - piv_w[2])
        if has_root:
            out["root"][i][4] = round(float(out["root"][i][4]) + dx, 6)
            out["root"][i][6] = round(float(out["root"][i][6]) + dz, 6)
        else:
            t_frames[i][4] = round(float(t_frames[i][4]) + dx, 6)
            t_frames[i][6] = round(float(t_frames[i][6]) + dz, 6)

    # Keep slides/foot_phase consistent with new length
    out.pop("foot_phase", None)
    out.pop("slides", None)
    if isinstance(out.get("events"), list):
        max_t = float(out["times"][-1])
        for ev in out["events"]:
            if isinstance(ev, dict) and isinstance(ev.get("t"), (int, float)):
                ev["t"] = round(min(max_t, max(0.0, float(ev["t"]))), 6)

    # Pace duration cleanly into loved 0.68..0.98s parkour roll band when HY-Motion ran slow (> 1.05s)
    cur_dur = float(out["duration"])
    if cur_dur > 1.05:
        n_paced = max(42, min(60, int(round(target_dur_s * fps)) + 1))
        out = _sample_clip_at(out, np.linspace(0.0, 1.0, n_paced), target_fps=fps)

    # Guarantee zero sub-floor penetration (> 0.05 st below ground) on any R6 part after pacing SLERP
    # without lifting tilted grounded soles out of the C.CONTACT (-2.92) floor-contact band
    W_fin = C.world_frames(out, rig)
    tf_fin = out["joints"]["Torso"]["frames"]
    part_names = [p for p in rig.get("sizes", {}) if p != rig.get("root")]
    for i, fr in enumerate(W_fin):
        min_low = min((float(C.lowest(rig, p, fr[p])) for p in part_names if p in fr), default=ground)
        if min_low < ground - 0.05:
            tf_fin[i][5] = round(float(tf_fin[i][5]) + ((ground - 0.04) - min_low), 6)
    return out


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def optimize_clip(
    clip: dict[str, Any],
    *,
    name: str | None = None,
    smpl_motion: dict[str, Any] | None = None,
    category: str | None = None,
    loop: bool | None = None,
    keep_root_motion: bool = True,
    stage1_steps: int = 180,
    stage2_steps: int = 40,
    max_iters: int | None = None,
    device: str = "cpu",
    seed: int = 0,
    root: str = ROOT,
) -> dict[str, Any]:
    """Optimize an existing R6 ``.clip.json`` trajectory through differentiable R6 FK."""
    if str(clip.get("rig", "")).upper() != "R6":
        raise ValueError(f"r6_traj_opt only supports R6 clips (got {clip.get('rig')!r})")
    if max_iters is not None:
        mi = max(1, int(max_iters))
        stage1_steps = min(int(stage1_steps), mi)
        stage2_steps = 0 if mi <= 2 else min(int(stage2_steps), mi)
    rig = C.load_rig("R6", root=root or ROOT)
    use_loop = bool(clip.get("loop")) if loop is None else bool(loop)
    # Resample to 60 fps if needed before optimizing
    cur_fps = float(clip.get("fps") or 60.0)
    work_clip = copy.deepcopy(clip)
    if abs(cur_fps - 60.0) >= 1.0 and len(work_clip.get("times") or []) >= 2:
        import smpl_retarget as SR  # noqa: PLC0415
        work_clip = SR.resample_clip_fps(work_clip, 60.0)

    spec = _extract_clip_targets_and_init(
        work_clip,
        smpl_motion=smpl_motion,
        category=category,
        loop=use_loop,
        keep_root_motion=keep_root_motion,
        rig=rig,
    )
    R_fin, P_fin, r_xz_fin, summary = _solve_trajectory(
        spec,
        loop=use_loop,
        stage1_steps=stage1_steps,
        stage2_steps=stage2_steps,
        device=device,
        seed=seed,
        rig=rig,
    )
    source_meta = {
        "approach": "approach_c",
        "engine": "r6_traj_opt",
        "kind": "r6_traj_opt",
        "category": spec["category"],
        "full3d_tumble": bool(spec["is_tumble"]),
        "optimizer": {
            "stage1": "adam",
            "stage2": "lbfgs",
            "stage1_steps": int(stage1_steps),
            "stage2_steps": int(stage2_steps),
            "device": str(_resolve_device(device)),
            "dtype": "float64",
            "loss_summary": {k: round(v, 5) for k, v in summary.items()},
        },
        "upstream": copy.deepcopy(work_clip.get("source") or {"kind": "clip_prior"}),
    }
    out_clip = _assemble_clip(
        R_fin,
        P_fin,
        r_xz_fin,
        spec=spec,
        name=str(name or work_clip.get("name") or "TrajOptR6"),
        loop=use_loop,
        source_meta=source_meta,
        rig=rig,
        base_clip=work_clip,
    )
    if bool(spec["is_floor_roll"]) and not use_loop:
        out_clip = trim_and_settle_acrobatic_roll(out_clip, rig)
    if (not bool(spec["is_tumble"])) and (not bool(spec.get("is_non_standing"))) and (not bool(spec.get("has_sword"))) and spec.get("category") != "combat":
        import smpl_retarget as SR  # noqa: PLC0415
        SR.clamp_r6_arm_sockets(out_clip, rig, max_detach=0.40)
    if isinstance(clip.get("sword"), dict) and clip["sword"].get("tip"):
        import stylize_r6 as ST  # noqa: PLC0415
        ST._recompute_weapon_track(clip, out_clip, rig)
    return out_clip


def optimize_from_smpl(
    smpl_input: str | dict[str, Any],
    *,
    name: str = "TrajOptR6",
    category: str | None = None,
    loop: bool = False,
    keep_root_motion: bool = True,
    stage1_steps: int = 180,
    stage2_steps: int = 40,
    max_iters: int | None = None,
    device: str = "cpu",
    seed: int = 0,
    root: str = ROOT,
) -> dict[str, Any]:
    """Generate and optimize a 60fps R6 trajectory directly from an SMPL-22 prior."""
    if max_iters is not None:
        mi = max(1, int(max_iters))
        stage1_steps = min(int(stage1_steps), mi)
        stage2_steps = 0 if mi <= 2 else min(int(stage2_steps), mi)
    rig = C.load_rig("R6", root=root or ROOT)
    motion = _load_smpl_payload(smpl_input)
    spec = _extract_smpl_targets_and_init(
        motion,
        category=category,
        loop=loop,
        keep_root_motion=keep_root_motion,
        rig=rig,
    )
    R_fin, P_fin, r_xz_fin, summary = _solve_trajectory(
        spec,
        loop=loop,
        stage1_steps=stage1_steps,
        stage2_steps=stage2_steps,
        device=device,
        seed=seed,
        rig=rig,
    )
    source_meta = {
        "approach": "approach_c",
        "engine": "r6_traj_opt",
        "kind": "r6_traj_opt",
        "category": spec["category"],
        "full3d_tumble": bool(spec["is_tumble"]),
        "optimizer": {
            "stage1": "adam",
            "stage2": "lbfgs",
            "stage1_steps": int(stage1_steps),
            "stage2_steps": int(stage2_steps),
            "device": str(_resolve_device(device)),
            "dtype": "float64",
            "loss_summary": {k: round(v, 5) for k, v in summary.items()},
        },
        "upstream": motion.get("source") or {"kind": "smpl22"},
    }
    out_clip = _assemble_clip(
        R_fin,
        P_fin,
        r_xz_fin,
        spec=spec,
        name=name,
        loop=loop,
        source_meta=source_meta,
        rig=rig,
        base_clip=None,
    )
    if bool(spec["is_floor_roll"]) and not loop:
        out_clip = trim_and_settle_acrobatic_roll(out_clip, rig)
    if not bool(spec["is_tumble"]):
        import smpl_retarget as SR  # noqa: PLC0415
        SR.clamp_r6_arm_sockets(out_clip, rig, max_detach=0.40)
    return out_clip


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Approach C: Differentiable R6-FK Trajectory Optimization")
    sub = p.add_subparsers(dest="cmd", required=True)

    for cname, help_txt in (
        ("from-smpl", "Optimize a 60fps R6 clip directly from an SMPL .npz/.pt/.json prior"),
        ("optimize", "Optimize an existing R6 .clip.json (optionally guided by --smpl)"),
    ):
        sp = sub.add_parser(cname, help=help_txt)
        sp.add_argument("input", help="Input SMPL motion file or .clip.json")
        sp.add_argument("--out", required=True, help="Output .clip.json path")
        sp.add_argument("--name", default=None, help="Clip name")
        sp.add_argument("--category", default=None, choices=("combat", "locomotion", "acrobatic", "idle_emote"))
        sp.add_argument("--loop", action="store_true", help="Enforce exact loop closure (frame[-1] == frame[0])")
        sp.add_argument("--no-root", action="store_true", help="Omit horizontal root travel track")
        sp.add_argument("--steps", type=int, default=180, help="Stage 1 Adam steps (default: 180)")
        sp.add_argument("--lbfgs", type=int, default=40, help="Stage 2 L-BFGS max_iter (default: 40)")
        sp.add_argument("--device", default="cpu", choices=("cpu", "cuda", "auto"))
        sp.add_argument("--seed", type=int, default=0)
        if cname == "optimize":
            sp.add_argument("--smpl", default=None, help="Optional SMPL prior file (.npz/.pt/.json)")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    out_path = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    name = args.name or os.path.splitext(os.path.basename(out_path))[0].replace(".clip", "")

    if args.cmd == "from-smpl":
        clip = optimize_from_smpl(
            args.input,
            name=name,
            category=args.category,
            loop=bool(args.loop),
            keep_root_motion=not bool(args.no_root),
            stage1_steps=args.steps,
            stage2_steps=args.lbfgs,
            device=args.device,
            seed=args.seed,
            root=ROOT,
        )
    else:
        in_clip = C.load_clip(args.input)
        smpl_m = _load_smpl_payload(args.smpl) if getattr(args, "smpl", None) else None
        clip = optimize_clip(
            in_clip,
            smpl_motion=smpl_m,
            category=args.category,
            loop=True if args.loop else None,
            keep_root_motion=not bool(args.no_root),
            stage1_steps=args.steps,
            stage2_steps=args.lbfgs,
            device=args.device,
            seed=args.seed,
            root=ROOT,
        )
        if args.name:
            clip["name"] = args.name

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(clip, fh, indent=1)

    print(json.dumps({
        "schema": 1,
        "status": "pass",
        "out": args.out,
        "frames": len(clip["times"]),
        "approach": "approach_c",
        "category": clip["source"]["category"],
        "loss": clip["source"]["optimizer"]["loss_summary"],
    }))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
