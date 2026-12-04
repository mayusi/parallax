"""video_mocap.py — Automated video -> 3D pose lifting -> extremal keys & foot contacts
-> canonical retargeting onto assets/rigs/R6_IK.blend (and R15).

Supports:
- Automated video 3D pose lifting using the vetted Apache-2.0 MediaPipe Pose Landmarker
  (``pose_landmarker_full.task``, VETLOG 2026-10-16) for metric 33-joint world landmarks.
- Pre-extracted 3D landmark sequences (MediaPipe 33-joint or H36M 17-joint arrays)
  from offline captures or optional Tier 3 3D lifters (GVHMR / MotionBERT).
- Temporal smoothing, foot-contact detection (zero-skate grounding), extremal key-pose
  extraction (windup coils, strike peaks, foot plants), and clean retargeting onto:
  - ``assets/rigs/R6_IK.blend`` controllers (primary R6 path, or Tier 0 CPU fallback)
  - ``kit/anim/rigs/r15.json`` via analytic 2-bone IK (`ik_solver.solve_two_bone_ik`).

CLI:
    python kit/anim/video_mocap.py <video_or_landmarks_or_hmr4d_pt> --out <clip.json>
        [--rig R6|R15] [--lifter auto|gvhmr|mediapipe] [--pose-out <Name>.pose.json]
        [--blend-out <Name>.r6.blend] [--cpu]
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

# MediaPipe 33 landmark indices
MP = {
    "nose": 0,
    "l_ear": 7,
    "r_ear": 8,
    "l_shoulder": 11,
    "r_shoulder": 12,
    "l_elbow": 13,
    "r_elbow": 14,
    "l_wrist": 15,
    "r_wrist": 16,
    "l_hip": 23,
    "r_hip": 24,
    "l_knee": 25,
    "r_knee": 26,
    "l_ankle": 27,
    "r_ankle": 28,
    "l_heel": 29,
    "r_heel": 30,
    "l_foot": 31,
    "r_foot": 32,
}

# H36M 17-joint mapping -> MediaPipe-equivalent canonical indices
H36M_TO_MP = {
    "nose": 10,
    "l_shoulder": 11,
    "r_shoulder": 14,
    "l_elbow": 12,
    "r_elbow": 15,
    "l_wrist": 13,
    "r_wrist": 16,
    "l_hip": 4,
    "r_hip": 1,
    "l_knee": 5,
    "r_knee": 2,
    "l_ankle": 6,
    "r_ankle": 3,
}


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else np.zeros_like(v)


def _rot_y(deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=float)


def _normalize_landmarks_array(raw: Any) -> np.ndarray:
    """Convert raw list/dict frames of 33 (MediaPipe) or 17 (H36M) 3D joints -> (T, 33, 3)."""
    if isinstance(raw, dict):
        if "frames" in raw:
            frames = raw["frames"]
        elif "tracks" in raw and raw["tracks"]:
            frames = raw["tracks"][0]["frames"]
        elif "joints_3d" in raw:
            frames = raw["joints_3d"]
        else:
            raise ValueError("landmark dict missing 'frames', 'tracks', or 'joints_3d'")
    else:
        frames = raw

    # Fill missing None frames by linear interpolation from valid neighbors
    valid_idx = [i for i, f in enumerate(frames) if f is not None]
    if not valid_idx:
        raise ValueError("no valid 3D pose frames found")
    first = np.asarray(frames[valid_idx[0]], dtype=float)
    n_joints = first.shape[0]
    arr = np.zeros((len(frames), n_joints, 3), dtype=float)
    for i, f in enumerate(frames):
        if f is not None:
            arr[i] = np.asarray(f, dtype=float)
    # Interpolate gaps
    all_idx = np.arange(len(frames))
    for j in range(n_joints):
        for c in range(3):
            arr[:, j, c] = np.interp(all_idx, valid_idx, arr[valid_idx, j, c])

    if n_joints == 33:
        return arr
    if n_joints == 17:
        out = np.zeros((len(frames), 33, 3), dtype=float)
        for name, h_idx in H36M_TO_MP.items():
            out[:, MP[name]] = arr[:, h_idx]
        # Approximate heel/foot from ankle + forward hip/shoulder direction
        out[:, MP["l_heel"]] = out[:, MP["l_ankle"]]
        out[:, MP["r_heel"]] = out[:, MP["r_ankle"]]
        out[:, MP["l_foot"]] = out[:, MP["l_ankle"]] + np.array([0.0, 0.0, 0.12])
        out[:, MP["r_foot"]] = out[:, MP["r_ankle"]] + np.array([0.0, 0.0, 0.12])
        out[:, MP["l_ear"]] = out[:, MP["nose"]] + np.array([-0.06, 0.0, 0.0])
        out[:, MP["r_ear"]] = out[:, MP["nose"]] + np.array([0.06, 0.0, 0.0])
        return out
    raise ValueError(f"unsupported joint count {n_joints}; expected 33 (MediaPipe) or 17 (H36M)")


def smooth_landmarks(world_3d: np.ndarray, fps: float = 30.0, window_s: float = 0.10) -> np.ndarray:
    """Apply zero-phase triangular temporal smoothing to suppress monocular pose jitter."""
    pts = np.asarray(world_3d, dtype=float).copy()
    t_len = len(pts)
    if t_len < 5:
        return pts
    half = max(1, int(round(0.5 * window_s * fps)))
    weights = np.array([half + 1 - abs(k) for k in range(-half, half + 1)], dtype=float)
    weights /= weights.sum()
    padded = np.pad(pts, ((half, half), (0, 0), (0, 0)), mode="edge")
    out = np.zeros_like(pts)
    for k, w in enumerate(weights):
        out += w * padded[k : k + t_len]
    return out


def one_euro_smooth(
    world_3d: np.ndarray,
    fps: float = 30.0,
    min_cutoff: float = 1.6,
    beta: float = 0.08,
    d_cutoff: float = 1.0,
) -> np.ndarray:
    """Adaptive One-Euro filter (Casiez et al.): smooths jittery holds while keeping fast snaps sharp."""
    pts = np.asarray(world_3d, dtype=float).copy()
    t_len = len(pts)
    if t_len < 3:
        return pts
    dt = 1.0 / max(float(fps), 1.0)

    def _alpha(cutoff: np.ndarray | float) -> np.ndarray | float:
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    out = np.empty_like(pts)
    out[0] = pts[0]
    dx_hat = np.zeros_like(pts[0])
    a_d = float(_alpha(d_cutoff))
    for i in range(1, t_len):
        dx = (pts[i] - out[i - 1]) / dt
        dx_hat = a_d * dx + (1.0 - a_d) * dx_hat
        cutoff = float(min_cutoff) + float(beta) * np.abs(dx_hat)
        a = _alpha(cutoff)
        out[i] = a * pts[i] + (1.0 - a) * out[i - 1]
    return out


def stabilize_hip_depth(world_3d: np.ndarray, max_step_m: float = 0.12) -> np.ndarray:
    """Clamp monocular hip-midpoint depth spikes during spins/lunges while keeping natural root flow."""
    pts = np.asarray(world_3d, dtype=float).copy()
    if len(pts) < 3:
        return pts
    pelvis = 0.5 * (pts[:, MP["l_hip"]] + pts[:, MP["r_hip"]])
    med_z = float(np.median(pelvis[:, 2]))
    z_clean = pelvis[:, 2].copy()
    for i in range(1, len(z_clean)):
        dz = z_clean[i] - z_clean[i - 1]
        if abs(dz) > max_step_m:
            z_clean[i] = z_clean[i - 1] + math.copysign(max_step_m, dz)
    # Remove spurious global Z bias while keeping local forward lunge
    z_shift = z_clean - pelvis[:, 2]
    pts[:, :, 2] += z_shift[:, None]
    # Ensure pelvis Z stays centered near median rest depth
    pts[:, :, 2] -= (z_clean[0] - med_z) * 0.25
    return pts


def estimate_weapon_axis(stage_pts: np.ndarray, idx: int) -> np.ndarray:
    """Estimate weapon/strike axis from right-hand/forearm & 2-hand wrist vector."""
    pf = stage_pts[idx]
    fore = _unit(pf[MP["r_wrist"]] - pf[MP["r_elbow"]])
    arm_v = _unit(pf[MP["r_wrist"]] - pf[MP["r_shoulder"]])
    two_h = pf[MP["r_wrist"]] - pf[MP["l_wrist"]]
    if float(np.linalg.norm(two_h)) < 0.85:
        return _unit(fore * 0.5 + arm_v * 0.3 + _unit(two_h) * 0.2)
    return _unit(fore * 0.65 + arm_v * 0.35)


def extract_blocking_keys(
    world_3d: np.ndarray,
    fps: float = 30.0,
    max_keys: int = 7,
) -> dict[str, Any]:
    """Extract 5-7 semantic blocking beats (guard, windup, strike peak, follow, recovery) + foot spans."""
    arr = stabilize_hip_depth(one_euro_smooth(_normalize_landmarks_array(world_3d), fps=fps))
    stage_pts, scale = align_and_scale_to_stage(arr)
    contacts = extract_foot_contacts(stage_pts, fps=fps)
    idxs = extract_extremal_keys(stage_pts, fps=fps, max_keys=max_keys, contacts=contacts)
    w_vel = np.linalg.norm(np.diff(stage_pts[:, [MP["r_wrist"], MP["l_wrist"]]], axis=0), axis=2).max(axis=1) * fps
    f_vel = np.linalg.norm(np.diff(stage_pts[:, [MP["r_ankle"], MP["l_ankle"]]], axis=0), axis=2).max(axis=1) * fps
    r_wrist_y_max = float(stage_pts[:, MP["r_wrist"], 1].max())
    ankle_y_max = float(max(stage_pts[:, MP["r_ankle"], 1].max(), stage_pts[:, MP["l_ankle"], 1].max()))
    pelvis_y = float(np.median(0.5 * (stage_pts[:, MP["l_hip"], 1] + stage_pts[:, MP["r_hip"], 1])))
    return {
        "key_indices": idxs,
        "duration_s": round((len(stage_pts) - 1) / max(fps, 1.0), 4),
        "scale": round(scale, 4),
        "is_kick": ankle_y_max > pelvis_y - 0.15 and float(f_vel.max()) >= float(w_vel.max()) * 0.75,
        "is_overhead": r_wrist_y_max > pelvis_y + 1.85,
        "contacts": contacts,
        "stage_pts": stage_pts,
    }


def align_and_scale_to_stage(world_3d: np.ndarray) -> tuple[np.ndarray, float]:
    """Rotate frame-0 character facing to stage +Z, scale human leg length -> 2.0 studs, and ground floor at y=0."""
    pts = np.asarray(world_3d, dtype=float).copy()
    # Compute median leg length (hip->knee + knee->ankle)
    l_leg = (
        np.linalg.norm(pts[:, MP["l_hip"]] - pts[:, MP["l_knee"]], axis=1)
        + np.linalg.norm(pts[:, MP["l_knee"]] - pts[:, MP["l_ankle"]], axis=1)
    )
    r_leg = (
        np.linalg.norm(pts[:, MP["r_hip"]] - pts[:, MP["r_knee"]], axis=1)
        + np.linalg.norm(pts[:, MP["r_knee"]] - pts[:, MP["r_ankle"]], axis=1)
    )
    leg_len = float(np.median(0.5 * (l_leg + r_leg)))
    scale = 2.0 / max(leg_len, 0.25)
    pts *= scale

    # Align frame-0 torso right vector (r_hip - l_hip) with +X so forward faces stage +Z
    r_vec = (pts[0, MP["r_hip"]] - pts[0, MP["l_hip"]]) + 0.5 * (pts[0, MP["r_shoulder"]] - pts[0, MP["l_shoulder"]])
    r_xz = np.array([r_vec[0], 0.0, r_vec[2]], dtype=float)
    if float(np.linalg.norm(r_xz)) > 1e-6:
        r_xz = _unit(r_xz)
        # In stage (+X right, +Y up, +Z fwd), right_dir = [cos, 0, -sin] -> yaw
        yaw_deg = math.degrees(math.atan2(r_xz[2], r_xz[0]))
        R = _rot_y(yaw_deg)
        pts = pts @ R.T

    # Shift floor so the lowest foot/ankle/heel sits at y = 0.0
    foot_y = np.minimum(
        np.minimum(pts[:, MP["l_ankle"], 1], pts[:, MP["r_ankle"], 1]),
        np.minimum(pts[:, MP["l_heel"], 1], pts[:, MP["r_heel"], 1]),
    )
    floor_y = float(np.percentile(foot_y, 2))
    pts[:, :, 1] -= floor_y
    return pts, scale


def extract_foot_contacts(
    stage_pts: np.ndarray,
    fps: float = 30.0,
    vel_thr: float = 0.8,
    height_margin: float = 0.25,
) -> dict[str, dict[str, Any]]:
    """Detect ground contact spans and pinned XZ anchors for right and left feet (in studs)."""
    n = len(stage_pts)
    out: dict[str, dict[str, Any]] = {}
    for side, ankle_k, heel_k, toe_k in (
        ("right", MP["r_ankle"], MP["r_heel"], MP["r_foot"]),
        ("left", MP["l_ankle"], MP["l_heel"], MP["l_foot"]),
    ):
        ankles = stage_pts[:, ankle_k]
        heels = stage_pts[:, heel_k]
        toes = stage_pts[:, toe_k]
        base_y = np.minimum(ankles[:, 1], heels[:, 1])
        min_y = float(np.percentile(base_y, 5))
        if n > 1:
            xz_step = np.linalg.norm(np.diff(ankles[:, [0, 2]], axis=0), axis=1) * fps
            vel_xz = np.r_[xz_step[0], xz_step]
        else:
            vel_xz = np.zeros(n, dtype=float)
        planted = (base_y <= min_y + height_margin) & (vel_xz <= vel_thr)

        # Build continuous pinned XZ positions per frame
        xz = ankles[:, [0, 2]].copy()
        i = 0
        while i < n:
            if planted[i]:
                j = i
                while j + 1 < n and planted[j + 1]:
                    j += 1
                anchor = np.median(xz[i : j + 1], axis=0)
                xz[i : j + 1] = anchor
                i = j + 1
            else:
                i += 1
        lift = np.where(planted, 0.0, np.clip(base_y - min_y, 0.0, 1.5))

        # Foot yaw (stage: turn + = character's right)
        fwd = toes[:, [0, 2]] - heels[:, [0, 2]]
        turns = np.array(
            [math.degrees(math.atan2(f[0], f[1])) if float(np.linalg.norm(f)) > 1e-4 else 0.0 for f in fwd],
            dtype=float,
        )
        out[side] = {
            "planted": planted.tolist(),
            "at": [[round(float(p[0]), 4), round(float(p[1]), 4)] for p in xz],
            "lift": [round(float(h), 4) for h in lift],
            "turn": [round(float(t), 2) for t in turns],
        }
    return out


def extract_extremal_keys(
    stage_pts: np.ndarray,
    fps: float = 30.0,
    max_keys: int = 12,
    min_gap_f: int = 4,
    contacts: dict[str, dict[str, Any]] | None = None,
) -> list[int]:
    """Extract extremal key-frame indices (start, end, strike peaks, coils, contact transitions)."""
    n = len(stage_pts)
    if n <= 3:
        return list(range(n))

    # Combined kinematic energy (wrists + ankles + shoulders)
    key_joints = [MP["l_wrist"], MP["r_wrist"], MP["l_ankle"], MP["r_ankle"], MP["l_shoulder"], MP["r_shoulder"]]
    vel = np.linalg.norm(np.diff(stage_pts[:, key_joints], axis=0), axis=2).sum(axis=1) * fps
    vel = np.r_[vel[0], vel]

    # Torso yaw curve
    sh = stage_pts[:, MP["r_shoulder"]] - stage_pts[:, MP["l_shoulder"]]
    yaw = np.unwrap([math.atan2(-v[2], v[0]) for v in sh])

    scores = np.zeros(n, dtype=float)
    for i in range(1, n - 1):
        # Local velocity peaks (strike snaps) and troughs (coils / moving holds)
        if vel[i] >= vel[i - 1] and vel[i] > vel[i + 1]:
            scores[i] += vel[i]
        elif vel[i] <= vel[i - 1] and vel[i] < vel[i + 1]:
            scores[i] += 0.6 * float(vel.max() - vel[i])
        # Torso yaw extrema
        if (yaw[i] - yaw[i - 1]) * (yaw[i + 1] - yaw[i]) <= 0:
            scores[i] += 0.5 * float(vel.max())

    if contacts is not None:
        for side in ("right", "left"):
            pl = contacts[side]["planted"]
            for i in range(1, n):
                if pl[i] != pl[i - 1]:
                    scores[i] += 0.8 * float(vel.max() or 1.0)

    chosen = [0, n - 1]
    order = sorted(range(1, n - 1), key=lambda idx: scores[idx], reverse=True)
    for idx in order:
        if len(chosen) >= max_keys:
            break
        if all(abs(idx - c) >= min_gap_f for c in chosen):
            chosen.append(idx)
    return sorted(chosen)


def _body_angles_from_frame(pts_f: np.ndarray) -> tuple[float, float, float]:
    """Compute (lean_deg, turn_deg, tilt_deg) in R6 stage convention from one frame."""
    pelvis = 0.5 * (pts_f[MP["l_hip"]] + pts_f[MP["r_hip"]])
    shoulders = 0.5 * (pts_f[MP["l_shoulder"]] + pts_f[MP["r_shoulder"]])
    r_vec = pts_f[MP["r_shoulder"]] - pts_f[MP["l_shoulder"]]

    turn = math.degrees(math.atan2(-r_vec[2], r_vec[0])) if math.hypot(r_vec[0], r_vec[2]) > 1e-4 else 0.0
    # Rotate spine into body-unturned frame to measure sagittal lean & lateral tilt
    spine = _rot_y(turn) @ (shoulders - pelvis)
    lean = math.degrees(math.atan2(spine[2], max(spine[1], 1e-4)))
    r_local = _rot_y(turn) @ r_vec
    tilt = math.degrees(math.atan2(-r_local[1], max(abs(r_local[0]), 1e-4)))
    return (
        float(np.clip(lean, -50.0, 55.0)),
        float(np.clip(turn, -175.0, 175.0)),
        float(np.clip(tilt, -40.0, 40.0)),
    )


def landmarks_to_r6_pose_spec(
    world_3d: np.ndarray | dict[str, Any] | list[Any],
    fps: float = 30.0,
    name: str = "MocapR6",
    key_indices: list[int] | None = None,
    sword: dict[str, Any] | None = None,
    two_hand: bool = False,
    legs: str = "ik",
    smooth_s: float = 0.10,
) -> dict[str, Any]:
    """Convert 3D world landmarks into a canonical ``R6_IK.blend`` pose spec (``<Name>.pose.json``)."""
    arr = _normalize_landmarks_array(world_3d)
    arr = smooth_landmarks(arr, fps=fps, window_s=smooth_s)
    stage_pts, _ = align_and_scale_to_stage(arr)
    contacts = extract_foot_contacts(stage_pts, fps=fps)
    if key_indices is None:
        key_indices = extract_extremal_keys(stage_pts, fps=fps, contacts=contacts)

    pelvis_arr = 0.5 * (stage_pts[:, MP["l_hip"]] + stage_pts[:, MP["r_hip"]])
    rest_pelvis = pelvis_arr[0].copy()
    # Base R6 hip height is 2.0 studs above floor
    rest_pelvis_y = max(1.6, min(2.2, float(np.percentile(pelvis_arr[:, 1], 90))))

    # Scale hand positions around shoulders to match R6 reach (1.581..2.1 studs)
    r6_sh = {"Right Arm": np.array([1.0, 3.5, 0.0]), "Left Arm": np.array([-1.0, 3.5, 0.0])}
    sh_arr = 0.5 * (stage_pts[:, MP["l_shoulder"]] + stage_pts[:, MP["r_shoulder"]])
    sh_spans = np.linalg.norm(stage_pts[:, MP["r_wrist"]] - stage_pts[:, MP["r_shoulder"]], axis=1)
    human_arm_len = max(float(np.percentile(sh_spans, 90)), 0.4)
    arm_scale = 1.65 / human_arm_len

    # Detect peak wrist speed frame for Hit event if sword or fast punch present
    wrist_sp = np.linalg.norm(np.diff(stage_pts[:, MP["r_wrist"]], axis=0), axis=1) * fps if len(stage_pts) > 1 else np.zeros(1)
    peak_i = int(np.argmax(wrist_sp)) + 1 if len(wrist_sp) else 0
    events = []
    if len(wrist_sp) and float(wrist_sp.max()) > 4.0:
        events.append({"name": "Hit", "f": min(len(stage_pts) - 1, peak_i + 1)})

    keys = []
    for fi in key_indices:
        pf = stage_pts[fi]
        pel = pelvis_arr[fi]
        lean, turn, tilt = _body_angles_from_frame(pf)
        # Body pos relative to rest [0, 3, 0]
        body_dx = float(np.clip(pel[0] - rest_pelvis[0], -1.5, 1.5))
        body_dy = float(np.clip(pel[1] - rest_pelvis_y, -0.75, 0.5))
        body_dz = float(np.clip(pel[2] - rest_pelvis[2], -1.5, 1.5))

        # Head look direction
        head_vec = pf[MP["nose"]] - sh_arr[fi]
        look_dir = _unit(np.array([head_vec[0], max(-0.5, head_vec[1] - 0.15), max(0.25, head_vec[2])], dtype=float))

        # R6 arm hand targets in stage space
        r_arm_dir = (pf[MP["r_wrist"]] - pf[MP["r_shoulder"]]) * arm_scale
        l_arm_dir = (pf[MP["l_wrist"]] - pf[MP["l_shoulder"]]) * arm_scale
        # Add body shoulder transform approximation for stage hand position
        body_R = (
            _rot_y(-turn)
        )
        r_sh_stage = np.array([body_dx, 3.0 + body_dy, body_dz]) + body_R @ np.array([1.0, 0.5, 0.0])
        l_sh_stage = np.array([body_dx, 3.0 + body_dy, body_dz]) + body_R @ np.array([-1.0, 0.5, 0.0])
        r_hand = r_sh_stage + r_arm_dir
        l_hand = l_sh_stage + l_arm_dir

        right_arm_entry: dict[str, Any] = {"hand": [round(float(v), 3) for v in r_hand]}
        if sword is not None:
            # Estimate blade direction directly from forearm/arm sweep so full cut arc is preserved
            fore = _unit(pf[MP["r_wrist"]] - pf[MP["r_elbow"]])
            arm_v = _unit(pf[MP["r_wrist"]] - pf[MP["r_shoulder"]])
            blade_v = _unit(fore * 0.6 + arm_v * 0.4)
            right_arm_entry["blade"] = [round(float(v), 3) for v in blade_v]

        left_arm_entry: Any = "hilt" if (sword is not None and two_hand) else {"hand": [round(float(v), 3) for v in l_hand]}

        # Foot clamp to keep planted soles aligned cleanly under the shifted body
        rf_at = contacts["right"]["at"][fi]
        lf_at = contacts["left"]["at"][fi]
        keys.append(
            {
                "f": int(fi),
                "ease": "bezier",
                "body": {
                    "pos": [round(body_dx, 3), round(body_dy, 3), round(body_dz, 3)],
                    "lean": round(lean, 2),
                    "turn": round(turn, 2),
                    "tilt": round(tilt, 2),
                },
                "head": {"look": [round(float(v), 3) for v in look_dir], "tilt": 0.0},
                "right_arm": right_arm_entry,
                "left_arm": left_arm_entry,
                "right_foot": {
                    "at": [round(rf_at[0], 3), round(rf_at[1], 3)],
                    "lift": contacts["right"]["lift"][fi],
                    "turn": contacts["right"]["turn"][fi],
                },
                "left_foot": {
                    "at": [round(lf_at[0], 3), round(lf_at[1], 3)],
                    "lift": contacts["left"]["lift"][fi],
                    "turn": contacts["left"]["turn"][fi],
                },
            }
        )

    spec: dict[str, Any] = {
        "name": name,
        "fps": int(round(fps)),
        "loop": False,
        "legs": legs,
        "arm_stretch": 1.4 if two_hand else 0.8,
        "keys": keys,
        "events": events,
        "source": {"kind": "video_mocap", "key_count": len(keys), "frames": len(stage_pts)},
    }
    if sword is not None:
        spec["sword"] = sword
    return spec


def retarget_to_r15_clip(
    world_3d: np.ndarray | dict[str, Any] | list[Any],
    fps: float = 30.0,
    name: str = "MocapR15",
    root: str = ROOT,
    smooth_s: float = 0.10,
) -> dict[str, Any]:
    """Retarget 3D world landmarks directly onto ``kit/anim/rigs/r15.json`` via 2-bone IK."""
    arr = smooth_landmarks(_normalize_landmarks_array(world_3d), fps=fps, window_s=smooth_s)
    stage_pts, _ = align_and_scale_to_stage(arr)
    contacts = extract_foot_contacts(stage_pts, fps=fps)
    schema = RS.load_schema("R15", root=_rig_root(root, "R15"))
    r15 = schema.engine_rig

    n = len(stage_pts)
    fps_i = int(round(fps))
    times = [round(i / fps_i, 6) for i in range(n)]
    pelvis_arr = 0.5 * (stage_pts[:, MP["l_hip"]] + stage_pts[:, MP["r_hip"]])
    rest_pelvis_y = float(np.percentile(pelvis_arr[:, 1], 90))
    hrp_y = schema.hrp_height

    # Convert stage -> character space helper
    def st2ch(v: np.ndarray) -> np.ndarray:
        return RS.stage_to_char(v, hrp_y=hrp_y)

    # Rest directions for R15 limbs (all hang down along -Y)
    down = np.array([0.0, -1.0, 0.0], dtype=float)
    joint_names = [
        "LowerTorso",
        "UpperTorso",
        "Head",
        "RightUpperArm",
        "RightLowerArm",
        "LeftUpperArm",
        "LeftLowerArm",
        "RightUpperLeg",
        "RightLowerLeg",
        "LeftUpperLeg",
        "LeftLowerLeg",
    ]
    frames: dict[str, list[list[float]]] = {j: [] for j in joint_names}

    for i in range(n):
        pf = stage_pts[i]
        lean, turn, tilt = _body_angles_from_frame(pf)
        R_torso = C.euler_mat((-lean * 0.5, -turn, -tilt * 0.5))
        R_upper = C.euler_mat((-lean * 0.5, 0.0, -tilt * 0.5))
        dy = float(np.clip(pelvis_arr[i, 1] - rest_pelvis_y, -0.7, 0.4))
        dx = float(np.clip(pelvis_arr[i, 0] - pelvis_arr[0, 0], -1.0, 1.0))
        dz = float(np.clip(-(pelvis_arr[i, 2] - pelvis_arr[0, 2]), -1.0, 1.0))
        frames["LowerTorso"].append(C.mat_quat(R_torso) + [round(dx, 5), round(dy, 5), round(dz, 5)])
        frames["UpperTorso"].append(C.mat_quat(R_upper) + [0.0, 0.0, 0.0])
        frames["Head"].append([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])

        R_chest = R_torso @ R_upper
        pelvis_ch = np.array([dx, schema.rest_pos["LowerTorso"][1] + dy, dz], dtype=float)
        chest_ch = pelvis_ch + R_torso @ (schema.rest_pos["UpperTorso"] - schema.rest_pos["LowerTorso"])

        # Arms 2-bone IK
        for side, ch_key, sh_mp, wr_mp, u_name, l_name, pole in (
            ("right", "right_arm", MP["r_shoulder"], MP["r_wrist"], "RightUpperArm", "RightLowerArm", [0.2, -0.2, 1.0]),
            ("left", "left_arm", MP["l_shoulder"], MP["l_wrist"], "LeftUpperArm", "LeftLowerArm", [-0.2, -0.2, 1.0]),
        ):
            ch = schema.chains[ch_key]
            sh_piv = chest_ch + R_chest @ (ch.rest_pivots[0] - schema.rest_pos["UpperTorso"])
            arm_dir = st2ch(pf[wr_mp]) - st2ch(pf[sh_mp])
            tgt = sh_piv + _unit(arm_dir) * min(sum(ch.bone_lengths) * 0.96, float(np.linalg.norm(arm_dir)) * 0.85)
            sol = IK.solve_two_bone_ik(
                sh_piv, tgt, ch.bone_lengths[0], ch.bone_lengths[1], pole_vec=R_chest @ np.asarray(pole), rest_upper_dir=down, rest_lower_dir=down
            )
            R_u_loc = R_chest.T @ sol["R_upper"]
            R_l_loc = sol["R_upper"].T @ sol["R_lower"]
            frames[u_name].append(C.mat_quat(R_u_loc) + [0.0, 0.0, 0.0])
            frames[l_name].append(C.mat_quat(R_l_loc) + [0.0, 0.0, 0.0])

        # Legs 2-bone IK with floor lock
        for side, ch_key, u_name, l_name, pole in (
            ("right", "right_leg", "RightUpperLeg", "RightLowerLeg", [0.0, 0.0, -1.0]),
            ("left", "left_leg", "LeftUpperLeg", "LeftLowerLeg", [0.0, 0.0, -1.0]),
        ):
            ch = schema.chains[ch_key]
            hip_piv = pelvis_ch + R_torso @ (ch.rest_pivots[0] - schema.rest_pos["LowerTorso"])
            fx, fz = contacts[side]["at"][i]
            fy = contacts[side]["lift"][i]
            foot_stage = np.array([fx, fy + 0.3, fz], dtype=float)
            sol = IK.solve_two_bone_ik(
                hip_piv,
                st2ch(foot_stage),
                ch.bone_lengths[0],
                ch.bone_lengths[1],
                pole_vec=R_torso @ np.asarray(pole),
                rest_upper_dir=down,
                rest_lower_dir=down,
                foot_floor_y=schema.ground_y + 0.15,
            )
            R_u_loc = R_torso.T @ sol["R_upper"]
            R_l_loc = sol["R_upper"].T @ sol["R_lower"]
            frames[u_name].append(C.mat_quat(R_u_loc) + [0.0, 0.0, 0.0])
            frames[l_name].append(C.mat_quat(R_l_loc) + [0.0, 0.0, 0.0])

    return {
        "schema": 1,
        "name": name,
        "rig": "R15",
        "fps": fps_i,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "joints": {k: {"frames": v} for k, v in frames.items()},
        "times": times,
        "events": [],
        "source": {"kind": "video_mocap_r15", "frames": n},
    }


def lift_video_to_landmarks(video_path: str, start: float = 0.0, end: float | None = None) -> tuple[np.ndarray, float]:
    """Extract 3D world landmarks from a video file using vetted MediaPipe PoseLandmarker."""
    import footage_landmarks as FL  # noqa: PLC0415

    data = FL.extract(video_path, start=start, end=end, poses=1)
    return _normalize_landmarks_array(data), float(data.get("fps", 30.0))


def mocap_to_clip(
    source: str | np.ndarray | dict[str, Any],
    rig: str = "R6",
    name: str = "MocapMove",
    fps: float = 30.0,
    use_blender: bool = True,
    save_blend: str | None = None,
    pose_out: str | None = None,
    sword: dict[str, Any] | None = None,
    two_hand: bool = False,
    use_native_r6: bool = False,
    lifter: str = "auto",
    root: str = ROOT,
) -> dict[str, Any]:
    """End-to-end automated pipeline: video/hmr4d.pt/landmarks -> 3D lift -> R6_IK.blend or R15 clip."""
    import shutil  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    import smpl_retarget as SR  # noqa: PLC0415

    lifter_mode = str(lifter or "auto").lower()
    if lifter_mode not in ("auto", "gvhmr", "mediapipe"):
        raise ValueError(f"Unknown --lifter {lifter!r}; expected auto|gvhmr|mediapipe")

    # Direct SMPL / GVHMR `.pt` or SMPL-parameter `.npz`/`.json` path
    if isinstance(source, str):
        ext = os.path.splitext(source)[1].lower()
        if ext == ".pt":
            motion = SR.load_smpl_motion(source)
            return SR.retarget_smpl_to_clip(
                motion, rig=rig, fps=float(motion.get("fps", fps)), name=name, backend="auto" if use_blender else "cpu", root=root
            )
        if ext == ".npz":
            z = np.load(source, allow_pickle=True)
            if any(k in z.files for k in ("body_pose", "global_orient", "poses", "rot6d")):
                motion = SR.load_smpl_motion(source)
                return SR.retarget_smpl_to_clip(
                    motion, rig=rig, fps=float(motion.get("fps", fps)), name=name, backend="auto" if use_blender else "cpu", root=root
                )
        if ext == ".json":
            with open(source, encoding="utf-8") as fh:
                jdata = json.load(fh)
            if isinstance(jdata, dict) and any(k in jdata for k in ("body_pose", "global_orient", "poses", "rot6d", "positions_22")):
                motion = SR.load_smpl_motion(source)
                return SR.retarget_smpl_to_clip(
                    motion, rig=rig, fps=float(motion.get("fps", fps)), name=name, backend="auto" if use_blender else "cpu", root=root
                )
        if ext not in (".json", ".npz") and lifter_mode in ("auto", "gvhmr"):
            import gvhmr_bridge as GB  # noqa: PLC0415

            g_env = GB.check_environment()
            if g_env.get("ready"):
                tmp_g = tempfile.mkdtemp(prefix="vm_gvhmr_")
                try:
                    g_res = GB.run_gvhmr_video(source, tmp_g)
                    if g_res.get("status") == "pass" and g_res.get("pt_path"):
                        motion = SR.load_smpl_motion(g_res["pt_path"])
                        return SR.retarget_smpl_to_clip(
                            motion, rig=rig, fps=float(motion.get("fps", fps)), name=name, backend="auto" if use_blender else "cpu", root=root
                        )
                    if lifter_mode == "gvhmr":
                        raise RuntimeError(f"GVHMR failed: {g_res.get('reason')}")
                finally:
                    shutil.rmtree(tmp_g, ignore_errors=True)
            elif lifter_mode == "gvhmr":
                raise RuntimeError(f"GVHMR requested via --lifter gvhmr but not installed/ready: missing {g_env.get('missing_checkpoints')}")

    if isinstance(source, str):
        ext = os.path.splitext(source)[1].lower()
        if ext in (".json", ".npz"):
            if ext == ".npz":
                z = np.load(source)
                arr = _normalize_landmarks_array(z["frames"] if "frames" in z else z[z.files[0]])
                src_fps = float(z["fps"]) if "fps" in z else fps
            else:
                with open(source, encoding="utf-8") as fh:
                    data = json.load(fh)
                src_fps = float(data.get("fps", fps)) if isinstance(data, dict) else fps
                arr = _normalize_landmarks_array(data)
        else:
            arr, src_fps = lift_video_to_landmarks(source)
    else:
        src_fps = fps
        arr = _normalize_landmarks_array(source)

    if str(rig).upper() == "R15":
        return retarget_to_r15_clip(arr, fps=src_fps, name=name, root=root)

    if use_native_r6:
        import r6_native_synth as RNS  # noqa: PLC0415

        blk = extract_blocking_keys(arr, fps=src_fps)
        arch = "spinning_kick" if blk["is_kick"] else (
            "overhead_cleave" if (sword is not None and blk["is_overhead"]) else (
                "diagonal_kesa" if sword is not None else "boxing_combo"
            )
        )
        res = RNS.synthesize_native_r6(
            arch,
            name=name,
            style="heavy" if arch == "overhead_cleave" else "aggressive",
            duration_s=max(0.65, min(1.35, float(blk["duration_s"]))),
            weapon=sword,
            two_hand=two_hand if sword is not None else False,
            r6_backend="auto" if use_blender else "cpu",
            save_blend_path=save_blend,
            root=root,
        )
        if pose_out:
            os.makedirs(os.path.dirname(os.path.abspath(pose_out)), exist_ok=True)
            with open(pose_out, "w", encoding="utf-8") as fh:
                json.dump(res["pose_spec"], fh, indent=1)
        res["clip"]["source"] = {**(res["clip"].get("source") or {}), "mocap_blocking_keys": blk["key_indices"]}
        SR.clamp_r6_arm_sockets(res["clip"], C.load_rig("R6", root=_rig_root(root, "R6")), max_detach=0.28)
        return res["clip"]

    arr_clean = stabilize_hip_depth(one_euro_smooth(arr, fps=src_fps))
    spec = landmarks_to_r6_pose_spec(arr_clean, fps=src_fps, name=name, sword=sword, two_hand=two_hand, smooth_s=0.05)
    if pose_out:
        os.makedirs(os.path.dirname(os.path.abspath(pose_out)), exist_ok=True)
        with open(pose_out, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, indent=1)

    bl = IK.find_blender() if use_blender else None
    blend_root = _blend_root(root)
    rig_root = _rig_root(root, "R6")
    blend_exists = os.path.isfile(os.path.join(blend_root, "assets", "rigs", "R6_IK.blend"))
    if bl is not None and blend_exists:
        out_clip = IK.solve_r6_blend(spec, save_blend_path=save_blend, root=blend_root, blender_bin=bl)
    else:
        out_clip = IK.solve_r6_softik_cpu(spec, root=rig_root)
    src_prev = dict(out_clip.get("source") or {})
    solver_kind = str(src_prev.get("kind") or "")
    out_clip["source"] = {
        **src_prev,
        **spec["source"],
        "engine": "video_mocap",
        **({"solver": solver_kind} if solver_kind else {}),
        **({"kind": solver_kind} if solver_kind == "pose" else {"kind": "video_mocap"}),
    }
    SR.clamp_r6_arm_sockets(out_clip, C.load_rig("R6", root=rig_root), max_detach=0.28)
    return out_clip


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--out" not in args:
        print(__doc__)
        return 2
    src = args[0]
    out_path = args[args.index("--out") + 1]
    rig = args[args.index("--rig") + 1] if "--rig" in args else "R6"
    name = args[args.index("--name") + 1] if "--name" in args else os.path.splitext(os.path.basename(out_path))[0].split(".")[0]
    pose_out = args[args.index("--pose-out") + 1] if "--pose-out" in args else None
    blend_out = args[args.index("--blend-out") + 1] if "--blend-out" in args else None
    blocking_out = args[args.index("--blocking-out") + 1] if "--blocking-out" in args else None
    lifter = args[args.index("--lifter") + 1] if "--lifter" in args else "auto"
    use_blender = "--cpu" not in args
    use_native_r6 = "--native-r6" in args

    clip = mocap_to_clip(
        src,
        rig=rig,
        name=name,
        use_blender=use_blender,
        save_blend=blend_out,
        pose_out=pose_out,
        use_native_r6=use_native_r6,
        lifter=lifter,
    )
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(clip, fh, indent=1)
    if blocking_out:
        import r6_native_synth as RNS  # noqa: PLC0415

        kf = (clip.get("source") or {}).get("mocap_blocking_keys")
        if not kf:
            n = len(clip.get("times") or [])
            kf = sorted({int(round(k * max(0, n - 1) / 5.0)) for k in range(6)})
        blk = RNS.clip_to_stepped_blocking(clip, kf)
        os.makedirs(os.path.dirname(os.path.abspath(blocking_out)), exist_ok=True)
        with open(blocking_out, "w", encoding="utf-8") as fh:
            json.dump(blk, fh, indent=1)
    print(json.dumps({"schema": 1, "status": "pass", "out": out_path, "rig": clip["rig"], "frames": len(clip["times"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
