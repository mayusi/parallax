"""anim_vision.py — Multi-Modal Pro-R6 AI Animation Vision Engine (pure code, 0-VRAM, calibration-backed).

Gives AI agents genuine multi-modal visual & biomechanical perception of Roblox R6 (and R15)
animations WITHOUT relying on R15-mimicry bias or grade-inflated single metrics:

1. Multi-Camera Part-ID Semantic Silhouette Vision (`rear_3q`, `side`, `front_3q`, `top_down`):
   - Depth-sorted Part-ID rasterization (Torso, Head, R-Arm, L-Arm, R-Leg, L-Leg, Blade).
   - Anti-blob silhouette concavity (`1 - area / convex_hull_area`), true limb extension outside
     core (`arm_clear`, `leg_clear`), cross-beat visual contrast (`1 - IoU`), and gameplay-camera
     blade visibility.
2. Pose Craft & Line of Action (`pose_craft`):
   - Head->support-foot line-of-action energy & anticipation-to-impact lean reversal.
   - Counterbalance asymmetry (off-hand/off-leg separation) & held-frame CoM balance.
3. Pro-R6 Calibration Band Comparison (`r6_vocabulary`):
   - Compares directly against owner-loved Roblox R6 statistics in
     ``assets/animations/calibration/{r6_vocab,pose_appeal,strike_style}.json``:
     limb slides (fake-knee drive), angular ranges, moving-frame fraction, torso/limb whip deg/s,
     and hand/blade sweep breadth.
4. Battlegrounds Dynamics & Footwork (`dynamics`, `footwork`):
   - Velocity contrast, torso snap deg/s, hitstop hold frames, weighted recovery share,
     dynamic step travel, stance width, foot pivot, kick apex height, and 3D blade arc sweep.
5. Hard Physical Hygiene & Self-Clip Audit (`hygiene`):
   - Planted foot slide, ground penetration, non-strike pops (exempting intentional strike whip
     frames per anim.md #37), hip/shoulder socket detach, Frame-0 launch velocity continuity,
     and 3D leg-on-leg / arm-in-torso self-clipping detection.
6. Multi-Modal Comparison & Actionable Repairs (`compare_clips`, `compare_to_reference`, `repairs`):
   - Pairwise multi-axis comparison + cross-rig reference energy/beat alignment (never penalizing
     R6 stylistic exaggeration) + per-beat structured repair hints consumed by ``action_director.py``.
7. Rich Diagnostic Vision Sheet (`render_vision_sheet`):
   - Color-coded Part-ID 3-view silhouettes + convex-hull negative-space wireframes + 2D motion
     trails + multi-channel kinematic curves + 6-axis score breakdown chart.

CLI:
    python kit/anim/anim_vision.py score <clip.json> [--vs <ref.json>] [--sheet <out.png>] [--json <out.json>]
    python kit/anim/anim_vision.py compare <clip_a.json> <clip_b.json> [--sheet <out.png>] [--json <out.json>]
    python kit/anim/anim_vision.py rank <clip1.json> <clip2.json> ... [--json <out.json>]
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import owner_faults as OF  # noqa: E402
import silhouette_gate as SG  # noqa: E402

SOLES_LOC = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
TOPS_LOC = np.array([0.0, 1.0, 0.0, 1.0], dtype=float)

# 4 semantic inspection cameras (3 gameplay/animator + top-down sweep view)
VISION_CAMERAS = (
    ("rear_3q", 32.0, 14.0),
    ("side", 90.0, 6.0),
    ("front_3q", 145.0, 10.0),
    ("top_down", 0.0, 80.0),
)

# Part-ID palette (RGB uint8) for semantic silhouette visualization
PART_IDS: dict[str, int] = {
    "Torso": 1,
    "LowerTorso": 1,
    "UpperTorso": 1,
    "Head": 2,
    "Right Arm": 3,
    "RightUpperArm": 3,
    "RightLowerArm": 3,
    "RightHand": 3,
    "Left Arm": 4,
    "LeftUpperArm": 4,
    "LeftLowerArm": 4,
    "LeftHand": 4,
    "Right Leg": 5,
    "RightUpperLeg": 5,
    "RightLowerLeg": 5,
    "RightFoot": 5,
    "Left Leg": 6,
    "LeftUpperLeg": 6,
    "LeftLowerLeg": 6,
    "LeftFoot": 6,
    "Blade": 7,
}

PART_COLORS = np.array(
    [
        [244, 246, 250],  # 0: background
        [34, 42, 58],     # 1: Torso (dark slate)
        [72, 86, 112],    # 2: Head (steel)
        [235, 87, 87],    # 3: Right Arm (coral red)
        [47, 128, 237],   # 4: Left Arm (vivid blue)
        [39, 174, 96],    # 5: Right Leg (emerald)
        [242, 153, 74],   # 6: Left Leg (amber)
        [155, 81, 224],   # 7: Blade (violet)
    ],
    dtype=np.uint8,
)

_CALIB_CACHE: dict[str, Any] | None = None


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


_FLOOR_ROLL_TOKEN_RE = re.compile(r"(?:^|[^a-z])roll(?:$|[^a-z])")


def _has_floor_roll_kw(text: str) -> bool:
    return any(
        w in text
        for w in ("dodgeroll", "dodge_roll", "dodge roll", "parkour_roll", "parkour roll", "parkourroll", "tumble")
    ) or bool(_FLOOR_ROLL_TOKEN_RE.search(text))


def _clip_for_metrics(clip: dict[str, Any], n: int) -> dict[str, Any]:
    sw = clip.get("sword")
    if not isinstance(sw, dict) or not sw.get("tip"):
        return clip
    tips = sw.get("tip")
    if isinstance(tips, (list, tuple)) and len(tips) == n and not any(x is None for x in tips):
        try:
            arr = np.asarray(tips, dtype=float)
            if arr.ndim == 2 and arr.shape == (n, 3) and bool(np.all(np.isfinite(arr))):
                return clip
        except (TypeError, ValueError):
            pass
    c_safe = dict(clip)
    c_safe.pop("sword", None)
    return c_safe


def _safe_metrics(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
) -> tuple[dict[str, Any], list[str]]:
    """Run locked `clip.metrics` while guarding stationary `ev['by']` effectors against empty-min crashes."""
    n = len(frames)
    c_m = _clip_for_metrics(clip, n)
    extra_flags: list[str] = []
    if n > 1 and isinstance(c_m.get("events"), list):
        times = np.asarray(c_m["times"], dtype=float)
        dt = np.maximum(np.diff(times), 1e-9)
        tracks: dict[str, np.ndarray] = {
            e: np.asarray([frames[i][e][:3, 3] for i in range(n)], dtype=float)
            for e in C.effectors_of(rig)
            if e in frames[0]
        }
        sw = c_m.get("sword")
        if isinstance(sw, dict) and sw.get("tip") and len(sw["tip"]) == n:
            tips = np.asarray(sw["tip"], dtype=float)
            rt = c_m.get("root")
            if isinstance(rt, list) and len(rt) == n:
                tips = np.asarray(
                    [C.quat_mat(r[:4]) @ tips[i] + np.asarray(r[4:7], dtype=float) for i, r in enumerate(rt)],
                    dtype=float,
                )
            tracks["Blade"] = tips
        peak_speed: dict[str, float] = {}
        for eff, pos in tracks.items():
            sp = np.linalg.norm(np.diff(pos, axis=0), axis=1) / dt
            peak_speed[eff] = float(sp.max()) if len(sp) else 0.0
        fastest_sp = max(peak_speed.values(), default=0.0)
        if fastest_sp > 0.5:
            bad_indices: set[int] = set()
            for idx, ev in enumerate(c_m["events"]):
                if not isinstance(ev, dict):
                    continue
                by = ev.get("by")
                if isinstance(by, str) and by in peak_speed and peak_speed[by] < 0.5:
                    bad_indices.add(idx)
                    flag = "INVALID_SWORD" if by == "Blade" else f"STATIC_STRIKER({by})"
                    if flag not in extra_flags:
                        extra_flags.append(flag)
            if bad_indices:
                c_clean = copy.deepcopy(c_m)
                for idx in bad_indices:
                    c_clean["events"][idx].pop("by", None)
                c_m = c_clean
    try:
        m = C.metrics(c_m, rig)
    except (ValueError, TypeError, OverflowError) as exc:
        extra_flags.append(f"METRICS_ERROR({exc})")
        m = {"feet": {}, "pops": [], "problems": [str(exc)]}
    return m, extra_flags


_CATEGORY_ALIASES: dict[str, str] = {
    "combat": "combat",
    "melee": "combat",
    "strike": "combat",
    "attack": "combat",
    "locomotion": "locomotion",
    "loco": "locomotion",
    "walk": "locomotion",
    "run": "locomotion",
    "sprint": "locomotion",
    "jog": "locomotion",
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


def _normalize_category(
    category: str | None,
    clip: dict[str, Any],
    clip_name: str | None = None,
    frames: list[dict[str, np.ndarray]] | None = None,
) -> str:
    """Normalize or infer animation category in {'combat', 'locomotion', 'acrobatic', 'idle_emote'}."""
    if category is not None:
        key = str(category).strip().lower().replace("-", "_").replace(" ", "_")
        if key in _CATEGORY_ALIASES:
            return _CATEGORY_ALIASES[key]
        raise ValueError(f"Unknown anim_vision category: {category!r}")

    src = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    for raw_cat in (clip.get("category"), src.get("category")):
        if raw_cat:
            key = str(raw_cat).strip().lower().replace("-", "_").replace(" ", "_")
            if key in _CATEGORY_ALIASES:
                return _CATEGORY_ALIASES[key]

    intent = src.get("intent") if isinstance(src.get("intent"), dict) else {}
    arch = str(intent.get("archetype") or src.get("archetype") or "").lower()
    up_meta = src.get("upstream") if isinstance(src.get("upstream"), dict) else {}
    name_low = " ".join(
        str(x or "")
        for x in (clip_name, clip.get("name"), src.get("prompt"), arch, src.get("kind"), up_meta.get("kind"))
    ).lower()

    if arch == "dodge_dash" or "dodge_dash" in name_low:
        return "combat"

    min_up_y = 1.0
    if frames:
        torso_key = "Torso" if "Torso" in frames[0] else ("UpperTorso" if "UpperTorso" in frames[0] else None)
        if torso_key:
            min_up_y = min(float(f[torso_key][1, 1]) for f in frames)

    acro_kws = ("dodgeroll", "dodge_roll", "dodge roll", "parkourroll", "parkour_roll", "parkour roll", "somersault", "cartwheel", "tumble", "backflip", "frontflip", "acrobatic")
    if bool(src.get("full3d_tumble")) or min_up_y < -0.15 or any(w in name_low for w in acro_kws) or (_FLOOR_ROLL_TOKEN_RE.search(name_low) and "dodge_dash" not in name_low) or ("flip" in name_low):
        return "acrobatic"

    has_sword = isinstance(clip.get("sword"), dict) and bool(clip["sword"].get("tip"))
    ev_list = clip.get("events") if isinstance(clip.get("events"), list) else []
    has_hit = any(isinstance(e, dict) and str(e.get("name", "")).lower() in C.HIT_NAMES for e in ev_list)
    idle_kws = ("idle", "emote", "dance", "floss", "taunt", "wave", "breath", "stand", "eat", "drink", "sit", "talk", "laugh", "sleep")
    if not has_sword and not has_hit and any(w in name_low for w in idle_kws):
        return "idle_emote"

    if _is_locomotion_clip(clip):
        return "locomotion"
    return "combat"


def _is_library_import(clip: dict[str, Any]) -> bool:
    src = clip.get("source")
    return isinstance(src, dict) and str(src.get("kind") or "").lower() == "import"


from validate_r6 import _air_phase_kind  # noqa: E402, F401


def _is_aerial_flip(clip: dict[str, Any], diag: dict[str, Any]) -> bool:
    src = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    intent = src.get("intent") if isinstance(src.get("intent"), dict) else {}
    loco = clip.get("locomotion") if isinstance(clip.get("locomotion"), dict) else {}
    kind = str(loco.get("kind") or "").lower()
    name_low = (
        f"{clip.get('name', '')} {src.get('prompt', '')} {src.get('archetype', '')} "
        f"{intent.get('archetype', '')} {src.get('clip', '')} {src.get('sequence', '')}"
    ).lower()
    if _has_floor_roll_kw(name_low):
        return False
    mid_ty = float(diag.get("mid_roll_torso_y", -2.0))
    if mid_ty <= 0.35:
        return False
    aerial_kw = (kind in ("jump", "aerial")) or any(
        w in name_low for w in ("flip", "aerial", "backflip", "frontflip", "somersault", "jump")
    )
    max_ty = float(diag.get("max_torso_y", 0.0))
    sole_sc = diag.get("sole_coverage") or {}
    ground = float(diag.get("ground_y", -3.0))
    grounded_ends = (
        float(sole_sc.get("entry_y", 0.0)) <= ground + 0.15
        and float(sole_sc.get("exit_y", 0.0)) <= ground + 0.15
    )
    return (aerial_kw and max_ty >= 0.20) or (max_ty >= 0.75 and grounded_ends)


def _compute_diagnostics(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
) -> dict[str, Any]:
    """Compute unified R6 biomechanical diagnostics (sockets, sole coverage, SO(3) rate, tail, splay, facing)."""
    n = len(frames)
    times = np.asarray(clip.get("times") or [i / 60.0 for i in range(n)], dtype=float)
    dt = np.maximum(np.diff(times), 1e-6) if n > 1 else np.array([1.0 / 60.0])
    torso_key = "Torso" if "Torso" in frames[0] else ("UpperTorso" if "UpperTorso" in frames[0] else "LowerTorso")
    leg_names = ("Right Leg", "Left Leg") if "Right Leg" in frames[0] else ("RightFoot", "LeftFoot")
    arm_names = ("Right Arm", "Left Arm") if "Right Arm" in frames[0] else ("RightHand", "LeftHand")
    is_r6 = str(clip.get("rig", "R6")).upper() == "R6"

    ground = float(C.rest_ground(rig, [p for p in leg_names if p in frames[0]]) or -3.0)
    thresh_strict = ground + 0.06

    # Sole positions & coverage
    off_sole = SOLES_LOC if is_r6 else np.array([0.0, 0.0, 0.0, 1.0], dtype=float)
    r_sole_y = np.array([float((f[leg_names[0]] @ off_sole)[1]) for f in frames], dtype=float) if leg_names[0] in frames[0] else np.full(n, ground)
    l_sole_y = np.array([float((f[leg_names[1]] @ off_sole)[1]) for f in frames], dtype=float) if leg_names[1] in frames[0] else np.full(n, ground)
    r_on = r_sole_y <= thresh_strict
    l_on = l_sole_y <= thresh_strict
    r_cov = int(np.sum(r_on))
    l_cov = int(np.sum(l_on))
    any_cov = int(np.sum(r_on | l_on))
    both_cov = int(np.sum(r_on & l_on))
    entry_k = max(1, min(6, n // 8))
    entry_sole_y = float(min(np.min(r_sole_y[:entry_k]), np.min(l_sole_y[:entry_k])))
    exit_sole_y = float(min(np.min(r_sole_y[-entry_k:]), np.min(l_sole_y[-entry_k:])))

    # Torso kinematics, inversion, facing drift, SO(3) rate
    up_ys = np.array([float(f[torso_key][1, 1]) if torso_key in f else 1.0 for f in frames], dtype=float)
    torso_ys = np.array([float(f[torso_key][1, 3]) if torso_key in f else 0.0 for f in frames], dtype=float)
    min_up_y = float(np.min(up_ys)) if n else 1.0
    min_torso_y = float(np.min(torso_ys)) if n else 0.0
    max_torso_y = float(np.max(torso_ys)) if n else 0.0
    inv_mask = up_ys < 0.0
    mean_inv_torso_y = float(np.mean(torso_ys[inv_mask])) if np.any(inv_mask) else min_torso_y

    def _yaw_err_deg(f: dict[str, np.ndarray]) -> float:
        if torso_key not in f:
            return 0.0
        fwd = f[torso_key][:3, :3] @ np.array([0.0, 0.0, -1.0], dtype=float)
        return math.degrees(math.atan2(abs(float(fwd[0])), float(-fwd[2])))

    entry_yaw_err = _yaw_err_deg(frames[0]) if n else 0.0
    exit_yaw_err = _yaw_err_deg(frames[-1]) if n else 0.0

    if n > 1 and torso_key in frames[0]:
        R_t = np.asarray([f[torso_key][:3, :3] for f in frames], dtype=float)
        dR = np.einsum("nji,njk->nik", R_t[:-1], R_t[1:])
        tr = np.clip((dR[:, 0, 0] + dR[:, 1, 1] + dR[:, 2, 2] - 1.0) * 0.5, -1.0, 1.0)
        so3_deg_s = np.degrees(np.arccos(tr)) / dt
        torso_so3_peak_deg_s = float(so3_deg_s.max())
        torso_so3_series = np.r_[so3_deg_s, so3_deg_s[-1]]
    else:
        torso_so3_peak_deg_s = 0.0
        torso_so3_series = np.zeros(n, dtype=float)

    # Dead-tail ratio: combined SO(3) rotational + part linear velocity trailing quiet frames
    parts = [p for p in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg",
                         "LowerTorso", "UpperTorso", "RightUpperArm", "LeftUpperArm", "RightUpperLeg", "LeftUpperLeg") if p in frames[0]]
    k_tail = 0
    k_freeze = 0
    freeze_open = True
    for i in range(n - 2, -1, -1):
        max_deg_s = 0.0
        max_st_s = 0.0
        for p in parts:
            dR_p = frames[i][p][:3, :3].T @ frames[i + 1][p][:3, :3]
            tr_p = max(-1.0, min(1.0, (float(dR_p[0, 0] + dR_p[1, 1] + dR_p[2, 2]) - 1.0) * 0.5))
            max_deg_s = max(max_deg_s, math.degrees(math.acos(tr_p)) / float(dt[i]))
            max_st_s = max(max_st_s, float(np.linalg.norm(frames[i + 1][p][:3, 3] - frames[i][p][:3, 3])) / float(dt[i]))
        if freeze_open and max_deg_s <= 10.0 and max_st_s <= 0.15:
            k_freeze += 1
        else:
            freeze_open = False
        if max_deg_s <= 210.0 and max_st_s <= 4.8:
            k_tail += 1
        else:
            break
    dead_tail_ratio = float(k_tail) / float(max(1, n))
    freeze_tail_ratio = float(k_freeze) / float(max(1, n))

    active_frames = 0
    for i in range(n - 1):
        step_deg_s = 0.0
        step_st_s = 0.0
        for p in parts:
            dR_p = frames[i][p][:3, :3].T @ frames[i + 1][p][:3, :3]
            tr_p = max(-1.0, min(1.0, (float(dR_p[0, 0] + dR_p[1, 1] + dR_p[2, 2]) - 1.0) * 0.5))
            step_deg_s = max(step_deg_s, math.degrees(math.acos(tr_p)) / float(dt[i]))
            step_st_s = max(step_st_s, float(np.linalg.norm(frames[i + 1][p][:3, 3] - frames[i][p][:3, 3])) / float(dt[i]))
        if step_deg_s > 1.0 or step_st_s > 0.03:
            active_frames += 1
    active_motion_share = float(active_frames) / float(max(1, n - 1))

    # Socket detachment, inward tuck, OBB gaps (R6), leg splay, hand elevation
    raw_hip_gap = 0.0
    outward_hip_gap = 0.0
    upright_hip_gap = 0.0
    raw_arm_detach = 0.0
    outward_arm_detach = 0.0
    same_side_arm_detach = 0.0
    arm_obb_gap = 0.0
    leg_obb_gap = 0.0
    tuck_frames = 0
    inv_arm_center_x_min = 9.9
    inv_frames_n = 0
    max_leg_splay = 0.0
    max_inv_leg_splay = 0.0
    min_hand_y = 99.0
    min_non_foot_y = 99.0
    non_foot_pen_outside_roll = False

    is_lib_import = _is_library_import(clip)
    torso_half = np.array(rig.get("sizes", {}).get("Torso", [2.0, 2.0, 1.0]), dtype=float) * 0.5
    obb_pts_cache: dict[str, np.ndarray] = {}

    def _obb_gap(T_inv: np.ndarray, M_limb: np.ndarray, limb_name: str) -> float:
        sz = rig.get("sizes", {}).get(limb_name)
        if not sz:
            return 0.0
        pts = obb_pts_cache.get(limb_name)
        if pts is None:
            hx, hy, hz = float(sz[0]) * 0.5, float(sz[1]) * 0.5, float(sz[2]) * 0.5
            pts = np.array(
                [[x, y, z, 1.0] for x in (-hx, 0.0, hx) for y in (-hy, -hy * 0.5, 0.0, hy * 0.5, hy) for z in (-hz, 0.0, hz)],
                dtype=float,
            )
            obb_pts_cache[limb_name] = pts
        pts_t = (T_inv @ (M_limb @ pts.T)).T[:, :3]
        excess = np.maximum(0.0, np.abs(pts_t) - torso_half[None, :])
        return float(np.linalg.norm(excess, axis=1).min())

    for fi, f in enumerate(frames):
        # Non-foot lowest Y and hand lowest Y
        for p in rig.get("sizes", {}):
            if p not in f or p == rig.get("root"):
                continue
            low_p = float(C.lowest(rig, p, f[p]))
            if p in arm_names:
                min_hand_y = min(min_hand_y, low_p)
            if p not in leg_names:
                min_non_foot_y = min(min_non_foot_y, low_p)
                if low_p < ground - 0.08:
                    if not (up_ys[fi] < 0.72 or torso_ys[fi] < -1.10) or low_p < ground - 1.75:
                        non_foot_pen_outside_roll = True

        if not is_r6 or "Torso" not in f:
            continue
        T = f["Torso"]
        Rt = T[:3, :3]
        T_inv = np.linalg.inv(T)
        sole_fi = min(float(r_sole_y[fi]), float(l_sole_y[fi]))
        frame_tucked = False

        for leg, side, hx in (("Right Leg", 1.0, 0.5), ("Left Leg", -1.0, -0.5)):
            if leg not in f:
                continue
            hip_w = (T @ np.array([hx, -1.0, 0.0, 1.0]))[:3]
            top_w = (f[leg] @ np.array([0.0, 1.0, 0.0, 1.0]))[:3]
            foot_w = (f[leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
            d_raw = float(np.linalg.norm(top_w - hip_w))
            dl = Rt.T @ (top_w - hip_w)
            d_out = math.hypot(max(0.0, side * float(dl[0])), max(0.0, float(-dl[1])), max(0.0, float(dl[2])))
            raw_hip_gap = max(raw_hip_gap, d_raw)
            outward_hip_gap = max(outward_hip_gap, d_out)
            if up_ys[fi] >= 0.70 and sole_fi > ground + 0.20:
                upright_hip_gap = max(upright_hip_gap, d_raw)
            if float(dl[1]) > 0.12 and float(dl[2]) < -0.12 and side * float(dl[0]) <= 0.20:
                frame_tucked = True
            if d_raw > 0.50:
                leg_obb_gap = max(leg_obb_gap, _obb_gap(T_inv, f[leg], leg))

            d_leg = Rt.T @ (foot_w - top_w)
            splay_deg = math.degrees(math.asin(min(1.0, abs(float(d_leg[0])) / max(1e-9, float(np.linalg.norm(d_leg))))))
            max_leg_splay = max(max_leg_splay, splay_deg)
            if up_ys[fi] < 0.20:
                max_inv_leg_splay = max(max_inv_leg_splay, splay_deg)

        if up_ys[fi] < 0.35:
            inv_frames_n += 1
        for arm, side, sx in (("Right Arm", 1.0, 1.0), ("Left Arm", -1.0, -1.0)):
            if arm not in f:
                continue
            sh_w = (T @ np.array([sx, 0.5, 0.0, 1.0]))[:3]
            top_w = (f[arm] @ np.array([-0.5 * side, 0.5, 0.0, 1.0]))[:3]
            d_raw = float(np.linalg.norm(top_w - sh_w))
            dl = Rt.T @ (top_w - sh_w)
            ctr_x = float((T_inv @ np.append(f[arm][:3, 3], 1.0))[0])
            if abs(ctr_x) <= 1.05 and float(dl[2]) < -0.25:
                frame_tucked = True
            if up_ys[fi] < 0.35:
                inv_arm_center_x_min = min(inv_arm_center_x_min, abs(ctr_x))
            same_out = (side * ctr_x > 1.15)
            out_y = abs(float(dl[1])) if (same_out and float(dl[1]) < -0.25) else max(0.0, float(dl[1]))
            d_out = math.hypot(max(0.0, side * float(dl[0])), out_y, max(0.0, float(dl[2])))
            raw_arm_detach = max(raw_arm_detach, d_raw)
            outward_arm_detach = max(outward_arm_detach, d_out)
            if same_out:
                same_side_arm_detach = max(same_side_arm_detach, d_raw)
            # Exempt cross-chest blade grip and deep inward ball-tuck from visual OBB gap
            if d_raw > 0.50 and side * ctr_x >= -0.05 and not (abs(ctr_x) <= 1.05 and float(dl[2]) < -0.25):
                arm_obb_gap = max(arm_obb_gap, _obb_gap(T_inv, f[arm], arm))

        if frame_tucked:
            tuck_frames += 1

    max_rot_range_deg = 0.0
    max_pos_span_studs = 0.0
    for jd in (clip.get("joints") or {}).values():
        jfr = (jd or {}).get("frames") or []
        if len(jfr) >= 2:
            qs = np.asarray([fr[:4] for fr in jfr], dtype=float)
            qs = qs / np.maximum(np.linalg.norm(qs, axis=1, keepdims=True), 1e-9)
            angs = np.degrees(2.0 * np.arccos(np.clip(np.abs(qs @ qs[0]), 0.0, 1.0)))
            max_rot_range_deg = max(max_rot_range_deg, float(angs.max() - angs.min()))
            pos = np.asarray([fr[4:7] for fr in jfr], dtype=float)
            max_pos_span_studs = max(max_pos_span_studs, float(np.linalg.norm(pos.max(axis=0) - pos.min(axis=0))))
    hand_span_studs = 0.0
    for arm_jn in arm_names:
        if arm_jn in frames[0]:
            hpts = np.asarray([(fr[arm_jn] @ off_sole)[:3] for fr in frames], dtype=float)
            hand_span_studs = max(hand_span_studs, float(np.linalg.norm(hpts.max(axis=0) - hpts.min(axis=0))))

    return {
        "ground_y": round(ground, 3),
        "raw_hip_gap": round(raw_hip_gap, 3),
        "outward_hip_gap": round(outward_hip_gap, 3),
        "upright_hip_gap": round(upright_hip_gap, 3),
        "raw_arm_detach": round(raw_arm_detach, 3),
        "outward_arm_detach": round(outward_arm_detach, 3),
        "same_side_arm_detach": round(same_side_arm_detach, 3),
        "arm_obb_gap": round(arm_obb_gap, 3),
        "leg_obb_gap": round(leg_obb_gap, 3),
        "inward_tuck_ratio": round(float(tuck_frames) / float(max(1, n)), 3),
        "inv_arm_center_x_min": round(inv_arm_center_x_min if inv_frames_n else 0.0, 3),
        "sole_coverage": {
            "right": r_cov,
            "left": l_cov,
            "any": any_cov,
            "both": both_cov,
            "entry_y": round(entry_sole_y, 3),
            "exit_y": round(exit_sole_y, 3),
        },
        "dead_tail_ratio": round(dead_tail_ratio, 3),
        "freeze_tail_ratio": round(freeze_tail_ratio, 3),
        "leg_splay_deg": round(max_leg_splay, 1),
        "inv_leg_splay_deg": round(max_inv_leg_splay, 1),
        "facing_drift_deg": {
            "entry": round(entry_yaw_err, 2),
            "exit": round(exit_yaw_err, 2),
            "max": round(max(entry_yaw_err, exit_yaw_err), 2),
        },
        "mid_roll_torso_y": round(mean_inv_torso_y, 3),
        "min_torso_y": round(min_torso_y, 3),
        "max_torso_y": round(max_torso_y, 3),
        "min_up_y": round(min_up_y, 3),
        "min_hand_y": round(min_hand_y, 3),
        "min_non_foot_y": round(min_non_foot_y, 3),
        "non_foot_pen_outside_roll": bool(non_foot_pen_outside_roll),
        "torso_so3_peak_deg_s": round(torso_so3_peak_deg_s, 1),
        "max_rot_range_deg": round(max_rot_range_deg, 2),
        "max_pos_span_studs": round(max_pos_span_studs, 3),
        "hand_span_studs": round(hand_span_studs, 3),
        "active_motion_share": round(active_motion_share, 3),
        "_torso_so3_series": torso_so3_series,
    }


def _load_calibration(root: str | None = None) -> dict[str, Any]:
    """Load owner-loved Pro-R6 calibration distributions from assets/animations/calibration."""
    global _CALIB_CACHE
    if _CALIB_CACHE is not None and root is None:
        return _CALIB_CACHE
    base = root or ROOT
    cal_dir = os.path.join(base, "assets", "animations", "calibration")
    out: dict[str, Any] = {}
    for key in ("r6_vocab", "pose_appeal", "strike_style"):
        p = os.path.join(cal_dir, f"{key}.json")
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as fh:
                    out[key] = json.load(fh)
            except (OSError, json.JSONDecodeError):
                pass
    if root is None:
        _CALIB_CACHE = out
    return out


def _load_rig(rig_name: str, root: str | None = None) -> dict[str, Any]:
    base = root or ROOT
    if os.path.isfile(C.rig_path(rig_name, base)):
        return C.load_rig(rig_name, root=base)
    return C.load_rig(rig_name, root=ROOT)


def _detect_key_indices(clip: dict[str, Any], frames: list[dict[str, np.ndarray]]) -> tuple[list[int], np.ndarray]:
    """Select 6 semantic beat frames (guard, windup, snap, hit, follow, recovery) + striker speed."""
    n = len(frames)
    times = np.asarray(clip["times"], dtype=float)
    dt = np.maximum(np.diff(times), 1e-6) if n > 1 else np.array([1.0 / 60.0])

    sw = clip.get("sword")
    pts = None
    if (
        isinstance(sw, dict)
        and isinstance(sw.get("tip"), list)
        and isinstance(sw.get("grip_path"), list)
        and len(sw["tip"]) == n
        and len(sw["grip_path"]) == n
    ):
        segs = [SG._sword_world_segment(clip, i) for i in range(n)]
        if all(seg is not None for seg in segs):
            pts = np.asarray([seg[1] for seg in segs], dtype=float)
    if pts is None:
        best_p, best_amp = "Right Arm", -1.0
        for p in ("Right Arm", "Left Arm", "Right Leg", "Left Leg", "RightHand", "LeftHand", "RightFoot", "LeftFoot"):
            if p not in frames[0]:
                continue
            off = SOLES_LOC if p in ("Right Arm", "Left Arm", "Right Leg", "Left Leg") else np.array([0.0, 0.0, 0.0, 1.0])
            arr = np.asarray([(f[p] @ off)[:3] for f in frames], dtype=float)
            amp = float(np.linalg.norm(arr - arr[0], axis=1).max())
            if amp > best_amp:
                best_amp = amp
                best_p = p
        off = SOLES_LOC if best_p in ("Right Arm", "Left Arm", "Right Leg", "Left Leg") else np.array([0.0, 0.0, 0.0, 1.0])
        pts = np.asarray([(f[best_p] @ off)[:3] for f in frames], dtype=float)

    sp = np.linalg.norm(np.diff(pts, axis=0), axis=1) / dt if n > 1 else np.zeros(1)
    sp_full = np.r_[sp, sp[-1]] if len(sp) else np.zeros(n)

    hit_ts = [float(e["t"]) for e in (clip.get("events") or []) if str(e.get("name", "")).lower() in C.HIT_NAMES]
    if hit_ts:
        hit_idxs = sorted({int(np.argmin(np.abs(times - ht))) for ht in hit_ts})
        hit_i = hit_idxs[0]
    elif len(sp):
        hit_i = min(n - 1, int(np.argmax(sp)) + 1)
        hit_idxs = [hit_i]
    else:
        hit_i = n // 2
        hit_idxs = [hit_i]

    if bool(clip.get("loop")) and not hit_ts and n >= 6:
        # Locomotion loops: evenly sample the full stride cycle
        picks = sorted({int(round(k * (n - 1) / 5.0)) for k in range(6)})
        return picks, sp_full

    fps = max(1.0, float(C.clip_fps(clip)))
    if len(hit_idxs) >= 2:
        # Multi-hit combos: include guard, pre-combo windup, every hit apex, follow-through, and recovery
        wind_i = max(1, min(hit_idxs[0] - 2, int(round(hit_idxs[0] * 0.6))))
        last_h = hit_idxs[-1]
        follow_i = min(n - 1, last_h + max(4, int(round(0.10 * fps))))
        rec_i = min(n - 1, max(follow_i + 1, int(round(0.84 * (n - 1)))))
        cand = sorted({0, wind_i, *hit_idxs, follow_i, rec_i})
        # Cap to 6 cleanest semantic beats while preserving all Hit indices
        if len(cand) > 6:
            keep = [0] + hit_idxs[:3] + [follow_i, rec_i]
            cand = sorted(set(keep))[:6]
        return cand, sp_full

    wind_i = max(1, min(hit_i - 2, int(round(hit_i * 0.65))))
    if hit_i >= 4:
        lo_w = max(1, hit_i - max(6, int(round(0.32 * fps))))
        # Pick slowest coil trough shortly before peak strike (skip frame 0)
        wind_i = lo_w + int(np.argmin(sp_full[lo_w:hit_i]))
    snap_i = max(wind_i + 1, hit_i - 2) if hit_i - wind_i >= 3 else max(0, hit_i - 1)
    follow_i = min(n - 1, hit_i + max(4, int(round(0.12 * fps))))
    rec_i = min(n - 1, max(follow_i + 1, int(round(0.80 * (n - 1)))))
    picks = sorted({0, wind_i, snap_i, hit_i, follow_i, rec_i})
    return picks, sp_full


def render_part_id_masks(
    rig: dict[str, Any],
    frame_transforms: dict[str, np.ndarray],
    camera: tuple[str, float, float] = SG.GAMEPLAY_CAMERAS[0],
    sword_seg: tuple[np.ndarray, np.ndarray] | None = None,
    grid_size: int = 96,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Depth-sorted Part-ID semantic rasterizer.

    Returns ``(part_id_grid, full_mask, core_mask, arm_mask, leg_mask)`` where
    ``part_id_grid`` has uint8 IDs in ``PART_IDS`` (0 = background, 1..7 = parts).
    """
    _, yaw, pitch = camera
    Rcam = SG._cam_proj_matrix(yaw, pitch)
    bounds = (-4.8, 4.8, -4.0, 5.4)

    # Center camera horizontally on character torso so travelling/lunging clips never clip edge
    torso_key = "Torso" if "Torso" in frame_transforms else ("LowerTorso" if "LowerTorso" in frame_transforms else None)
    center = frame_transforms[torso_key][:3, 3].copy() if torso_key else np.zeros(3, dtype=float)
    center[1] = 0.0

    part_id_grid = np.zeros((grid_size, grid_size), dtype=np.uint8)
    core_mask = np.zeros((grid_size, grid_size), dtype=bool)
    arm_mask = np.zeros((grid_size, grid_size), dtype=bool)
    leg_mask = np.zeros((grid_size, grid_size), dtype=bool)
    blade_mask = np.zeros((grid_size, grid_size), dtype=bool)

    draw_items: list[tuple[float, int, np.ndarray, str]] = []
    for part in rig["order"]:
        if part not in frame_transforms or part not in rig.get("sizes", {}):
            continue
        pts_3d = C.corners(rig, part, frame_transforms[part]) - center[None, :]
        proj = (Rcam @ pts_3d.T).T
        depth = float(proj[:, 2].mean())
        poly = SG._hull_2d(proj[:, :2])
        pid = PART_IDS.get(part, 1)
        draw_items.append((depth, pid, poly, part))

    # Painter's sort: draw farthest first, nearest last (camera looks along -Z in view space -> larger Z is nearer)
    draw_items.sort(key=lambda item: item[0])

    for _, pid, poly, part in draw_items:
        tmp = np.zeros((grid_size, grid_size), dtype=bool)
        SG._rasterize_poly(tmp, poly, bounds)
        part_id_grid[tmp] = pid
        if pid in (1, 2):
            core_mask |= tmp
        elif pid in (3, 4):
            arm_mask |= tmp
        elif pid in (5, 6):
            leg_mask |= tmp

    if sword_seg is not None and sword_seg[0] is not None and sword_seg[1] is not None:
        g_arr = np.asarray(sword_seg[0], dtype=float)
        t_arr = np.asarray(sword_seg[1], dtype=float)
        if g_arr.shape == (3,) and t_arr.shape == (3,) and np.all(np.isfinite(g_arr)) and np.all(np.isfinite(t_arr)):
            g_proj = Rcam @ (g_arr - center)
            t_proj = Rcam @ (t_arr - center)
            SG._rasterize_segment(blade_mask, g_proj[:2], t_proj[:2], 0.14, bounds)
            # Draw blade over background or if closer than core average
            part_id_grid[blade_mask & ((part_id_grid == 0) | (~core_mask))] = 7
            arm_mask |= blade_mask

    full_mask = part_id_grid > 0
    return part_id_grid, full_mask, core_mask, arm_mask, leg_mask


def _mask_solidity_and_hull(mask: np.ndarray) -> tuple[float, np.ndarray]:
    """Compute silhouette solidity (area / convex_hull_area) and convex hull pixel vertices."""
    ys, xs = np.where(mask)
    if len(xs) < 6:
        return 1.0, np.zeros((0, 2), dtype=float)
    pts = np.column_stack([xs.astype(float), ys.astype(float)])
    hull = SG._hull_2d(pts)
    if len(hull) < 3:
        return 1.0, hull
    # Shoelace formula for convex hull area
    x = hull[:, 0]
    y = hull[:, 1]
    hull_area = 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))
    if hull_area < 1.0:
        return 1.0, hull
    solidity = min(1.0, float(mask.sum()) / hull_area)
    return solidity, hull


def _silhouette_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    key_idxs: list[int],
) -> dict[str, Any]:
    """Measure anti-blob 2D silhouette readability across gameplay cameras."""
    grid = 96
    cam_arm_clear: dict[str, float] = {}
    cam_leg_clear: dict[str, float] = {}
    cam_concavity: dict[str, float] = {}
    cam_strike_concavity: dict[str, float] = {}
    cam_beat_contrast: dict[str, float] = {}
    cam_blade_vis: dict[str, float] = {}
    areas: list[float] = []
    aspect_widths: list[int] = []
    limbs_out_samples: list[float] = []

    has_sword = isinstance(clip.get("sword"), dict) and bool(clip["sword"].get("tip"))
    is_kick_like = ("kick" in str(clip.get("name", "")).lower())
    is_loop = bool(clip.get("loop"))
    # Exclude F0 guard and final recovery frame when auditing active strike silhouette anti-blob quality
    active_pos = set(range(1, max(2, len(key_idxs) - 1))) if (not is_loop and len(key_idxs) >= 4) else set(range(len(key_idxs)))

    for cam in SG.GAMEPLAY_CAMERAS:
        arm_clears, leg_clears, concavities, strike_concs, bvis = [], [], [], [], []
        beat_masks: list[np.ndarray] = []
        _, yaw, pitch = cam
        Rcam = SG._cam_proj_matrix(yaw, pitch)
        bounds = (-4.8, 4.8, -4.0, 5.4)

        for k_pos, idx in enumerate(key_idxs):
            seg = SG._sword_world_segment(clip, idx)
            _, full, core, arm_m, leg_m = render_part_id_masks(rig, frames[idx], cam, seg, grid_size=grid)
            beat_masks.append(full)

            arm_px = int(arm_m.sum())
            leg_px = int(leg_m.sum())
            arm_c = int((arm_m & ~core).sum()) / float(max(1, arm_px))
            leg_c = int((leg_m & ~core).sum()) / float(max(1, leg_px))
            all_limb = arm_m | leg_m
            all_c = int((all_limb & ~core).sum()) / float(max(1, int(all_limb.sum())))
            arm_clears.append(arm_c)
            leg_clears.append(leg_c)
            limbs_out_samples.append(all_c * 100.0)

            sol, _ = _mask_solidity_and_hull(full)
            conc_val = max(0.0, 1.0 - sol)
            concavities.append(conc_val)
            if k_pos in active_pos:
                strike_concs.append(conc_val)

            areas.append(float(full.sum()) / float(grid * grid))
            _, xs = np.where(full)
            if len(xs):
                aspect_widths.append(int(xs.max() - xs.min() + 1))

            if has_sword and seg is not None:
                torso_key = "Torso" if "Torso" in frames[idx] else ("LowerTorso" if "LowerTorso" in frames[idx] else None)
                center = frames[idx][torso_key][:3, 3].copy() if torso_key else np.zeros(3, dtype=float)
                center[1] = 0.0
                blade_only = np.zeros((grid, grid), dtype=bool)
                g2 = (Rcam @ (np.asarray(seg[0], dtype=float) - center))[:2]
                t2 = (Rcam @ (np.asarray(seg[1], dtype=float) - center))[:2]
                SG._rasterize_segment(blade_only, g2, t2, 0.14, bounds)
                bpx = int(blade_only.sum())
                bvis.append(int((blade_only & ~core).sum()) / float(max(1, bpx)) if bpx else 0.0)

        # Cross-beat visual contrast (1 - IoU between consecutive key silhouettes)
        ious = []
        for a, b in zip(beat_masks, beat_masks[1:]):
            union = int((a | b).sum())
            if union > 0:
                ious.append(1.0 - int((a & b).sum()) / float(union))
        cam_beat_contrast[cam[0]] = round(float(np.mean(ious)) if ious else 0.0, 4)

        # Use top-2 beat mean rather than lucky single-frame max so clips must read across action
        top_arm = sorted(arm_clears, reverse=True)[: min(2, len(arm_clears))]
        top_leg = sorted(leg_clears, reverse=True)[: min(2, len(leg_clears))]
        top_conc = sorted(concavities, reverse=True)[: min(2, len(concavities))]
        top_strike_conc = sorted(strike_concs or concavities, reverse=True)[: min(2, len(strike_concs or concavities))]
        cam_arm_clear[cam[0]] = round(float(np.mean(top_arm)) if top_arm else 0.0, 4)
        cam_leg_clear[cam[0]] = round(float(np.mean(top_leg)) if top_leg else 0.0, 4)
        cam_concavity[cam[0]] = round(float(np.mean(top_conc)) if top_conc else 0.0, 4)
        cam_strike_concavity[cam[0]] = round(float(np.mean(top_strike_conc)) if top_strike_conc else 0.0, 4)
        if bvis:
            cam_blade_vis[cam[0]] = round(float(np.mean(bvis)), 4)

    best_arm = max(cam_arm_clear.values()) if cam_arm_clear else 0.0
    mean_arm = float(np.mean(list(cam_arm_clear.values()))) if cam_arm_clear else 0.0
    best_leg = max(cam_leg_clear.values()) if cam_leg_clear else 0.0
    mean_concavity = float(np.mean(list(cam_concavity.values()))) if cam_concavity else 0.0
    peak_concavity = max(cam_concavity.values()) if cam_concavity else 0.0
    strike_peak_concavity = max(cam_strike_concavity.values()) if cam_strike_concavity else peak_concavity
    mean_contrast = float(np.mean(list(cam_beat_contrast.values()))) if cam_beat_contrast else 0.0
    limbs_out_p75 = float(np.percentile(limbs_out_samples, 75)) if limbs_out_samples else 0.0
    area_expand = (max(areas) / max(min(areas), 1e-4)) if areas else 1.0
    width_span = (max(aspect_widths) - min(aspect_widths)) / float(grid) if aspect_widths else 0.0
    rear_blade = cam_blade_vis.get("rear_3q", 1.0 if not has_sword else 0.0)

    # Anti-blob calibrated scoring:
    # - Pro-R6 pose_appeal.json p50 limbs_out = 61.4%, p75 = 70.9%
    # - Square blobs have concavity <= 0.16; crisp expressive silhouettes have concavity 0.24..0.42
    s_arm = 0.55 * _clamp01((best_arm - 0.30) / 0.45) + 0.45 * _clamp01((mean_arm - 0.24) / 0.42)
    s_concav = 0.55 * _clamp01((strike_peak_concavity - 0.16) / 0.24) + 0.45 * _clamp01((mean_concavity - 0.13) / 0.22)
    s_limbs = _clamp01((limbs_out_p75 - 42.0) / 34.0)
    s_contrast = _clamp01((mean_contrast - 0.18) / 0.34)
    s_leg = _clamp01((best_leg - 0.45) / 0.40) if is_kick_like else _clamp01((area_expand - 1.12) / 0.48)
    s_blade = _clamp01((rear_blade - 0.40) / 0.45) if has_sword else 1.0

    score = 100.0 * (
        0.26 * s_arm
        + 0.24 * s_concav
        + 0.18 * s_limbs
        + 0.14 * s_contrast
        + 0.10 * s_leg
        + 0.08 * s_blade
    )

    return {
        "score": round(score, 2),
        "best_arm_clear": round(best_arm, 4),
        "mean_arm_clear": round(mean_arm, 4),
        "best_leg_clear": round(best_leg, 4),
        "mean_concavity": round(mean_concavity, 4),
        "peak_concavity": round(peak_concavity, 4),
        "strike_peak_concavity": round(strike_peak_concavity, 4),
        "limbs_out_p75_pct": round(limbs_out_p75, 1),
        "beat_contrast_iou": round(mean_contrast, 4),
        "area_expansion": round(area_expand, 3),
        "width_span": round(width_span, 3),
        "rear_3q_blade_vis": round(rear_blade, 4) if has_sword else None,
        "camera_best": cam_arm_clear,
        "camera_concavity": cam_concavity,
    }


def _pose_craft_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    key_idxs: list[int],
    cat: str = "combat",
    diag: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate Line of Action, anticipation->impact lean contrast, counterbalance, and held balance."""
    torso_key = "Torso" if "Torso" in frames[0] else ("UpperTorso" if "UpperTorso" in frames[0] else None)
    head_key = "Head" if "Head" in frames[0] else torso_key
    r_leg = "Right Leg" if "Right Leg" in frames[0] else ("RightFoot" if "RightFoot" in frames[0] else None)
    l_leg = "Left Leg" if "Left Leg" in frames[0] else ("LeftFoot" if "LeftFoot" in frames[0] else None)
    r_arm = "Right Arm" if "Right Arm" in frames[0] else ("RightHand" if "RightHand" in frames[0] else None)
    l_arm = "Left Arm" if "Left Arm" in frames[0] else ("LeftHand" if "LeftHand" in frames[0] else None)

    ground = C.rest_ground(rig, [p for p in (r_leg, l_leg) if p]) or -3.0
    loa_degs: list[float] = []
    torso_pitches: list[float] = []
    torso_rolls: list[float] = []
    arm_spreads: list[float] = []
    upright_deviations: list[float] = []

    for i in range(len(frames)):
        f = frames[i]
        up_y = float(f[torso_key][1, 1]) if torso_key in f else 1.0
        torso_y = float(f[torso_key][1, 3]) if torso_key in f else 0.0
        if torso_key in f:
            up_v = f[torso_key][:3, :3] @ np.array([0.0, 1.0, 0.0])
            fwd_v = f[torso_key][:3, :3] @ np.array([0.0, 0.0, -1.0])
            # Forward lean angle (positive = leaning forward in torso facing plane)
            torso_pitches.append(math.degrees(math.atan2(float(-fwd_v[1]), max(1e-6, math.hypot(float(fwd_v[0]), float(fwd_v[2]))))))
            # Side counterbalance tilt (roll from vertical)
            side_v = f[torso_key][:3, :3] @ np.array([1.0, 0.0, 0.0])
            torso_rolls.append(math.degrees(math.asin(max(-1.0, min(1.0, float(side_v[1]))))))
            upright_deviations.append(math.degrees(math.acos(max(-1.0, min(1.0, up_y)))))

        if i in key_idxs and head_key in f and r_leg in f and l_leg in f:
            head_p = f[head_key][:3, 3]
            off = SOLES_LOC if r_leg == "Right Leg" else np.array([0.0, 0.0, 0.0, 1.0])
            rf = (f[r_leg] @ off)[:3]
            lf = (f[l_leg] @ off)[:3]
            down = [p for p in (rf, lf) if p[1] < ground + 0.35]
            sup = 0.5 * (down[0] + down[1]) if len(down) == 2 else (down[0] if down else min((rf, lf), key=lambda p: p[1]))
            v = head_p - sup
            loa = math.degrees(math.acos(max(-1.0, min(1.0, float(v[1]) / max(float(np.linalg.norm(v)), 1e-6)))))
            min_sole_y = min(float(rf[1]), float(lf[1]))
            if (up_y < 0.0 or float(v[1]) <= 0.0) and min_sole_y > ground + 0.35:
                loa = min(loa, 55.0 if (cat == "acrobatic" and torso_y <= -1.35) else 48.0)
            loa_degs.append(loa)

        if r_arm in f and l_arm in f:
            off_a = SOLES_LOC if r_arm == "Right Arm" else np.array([0.0, 0.0, 0.0, 1.0])
            rh = (f[r_arm] @ off_a)[:3]
            lh = (f[l_arm] @ off_a)[:3]
            arm_spreads.append(float(np.linalg.norm(rh - lh)))

    max_loa = max(loa_degs) if loa_degs else 0.0
    loa_span = (max(loa_degs) - min(loa_degs)) if loa_degs else 0.0
    pitch_range = (max(torso_pitches) - min(torso_pitches)) if torso_pitches else 0.0
    roll_range = (max(torso_rolls) - min(torso_rolls)) if torso_rolls else 0.0
    max_arm_spread = max(arm_spreads) if arm_spreads else 0.0
    is_two_hand = bool(clip.get("two_hand"))
    is_loop = bool(clip.get("loop"))

    if cat == "idle_emote":
        max_dev = max(upright_deviations) if upright_deviations else 0.0
        s_balance = 1.0 - _clamp01((max_dev - 45.0) / 45.0)
        sole_any = int((diag or {}).get("sole_coverage", {}).get("any", 0))
        s_ground = 1.0 if sole_any >= 2 else 0.25
        s_posture = _clamp01((max_arm_spread - 0.8) / 1.4)
        score = 100.0 * (0.45 * s_balance + 0.35 * s_ground + 0.20 * s_posture)
    elif cat == "acrobatic":
        d = diag or {}
        air_phase = _air_phase_kind(clip)
        is_aerial_flip = _is_aerial_flip(clip, d)
        inv_drop = max(0.0, -float(d.get("mid_roll_torso_y", 0.0)))
        s_loa = _clamp01((max_loa - 10.0) / 26.0)
        if air_phase in ("jump", "land"):
            vert_span = max(0.0, float(d.get("max_torso_y", 0.0)) - float(d.get("min_torso_y", 0.0)))
            s_loa = max(s_loa, _clamp01((max_loa - 5.0) / 16.0))
            s_drop = max(
                _clamp01((vert_span - 0.25) / 0.50),
                _clamp01((max(pitch_range, roll_range) - 10.0) / 26.0),
            )
            s_tuck = 0.90
        elif air_phase == "fall":
            s_loa = max(s_loa, _clamp01((max_loa - 4.0) / 14.0))
            s_drop = max(0.75, _clamp01((max(pitch_range, roll_range) - 4.0) / 18.0))
            s_tuck = 0.85
        elif is_aerial_flip:
            s_drop = max(
                _clamp01((float(d.get("max_torso_y", 0.0)) - 0.35) / 0.85),
                _clamp01((max(pitch_range, roll_range) - 12.0) / 38.0),
            )
            s_tuck = max(0.85, _clamp01(float(d.get("inward_tuck_ratio", 0.0)) / 0.15))
        else:
            s_drop = _clamp01((inv_drop - 0.85) / 0.75) if float(d.get("min_up_y", 1.0)) < 0.0 else _clamp01((max(pitch_range, roll_range) - 12.0) / 38.0)
            s_tuck = _clamp01(float(d.get("inward_tuck_ratio", 0.0)) / 0.15) if float(d.get("min_up_y", 1.0)) < 0.0 else 0.85
        sole_sc = d.get("sole_coverage") or {}
        g_y = float(d.get("ground_y", -3.0))
        need_g_entry = air_phase not in ("fall", "land")
        need_g_exit = air_phase not in ("fall", "jump")
        entry_ok = (not need_g_entry) or (float(sole_sc.get("entry_y", 0.0)) <= g_y + 0.12)
        exit_ok = (not need_g_exit) or (float(sole_sc.get("exit_y", 0.0)) <= g_y + 0.12)
        s_recover = 1.0 if (entry_ok and exit_ok) else 0.20
        score = 100.0 * (0.25 * s_loa + 0.35 * s_drop + 0.20 * s_tuck + 0.20 * s_recover)
    else:
        s_loa = _clamp01((max_loa - 10.0) / 22.0)
        s_arc_body = _clamp01((max(pitch_range, roll_range) - 12.0) / 38.0) if not is_loop else _clamp01((max(abs(min(torso_pitches, default=0.0)), abs(max(torso_pitches, default=0.0))) - 6.0) / 14.0)
        s_loa_var = _clamp01((loa_span - 5.0) / 18.0) if not is_loop else 0.85
        s_spread = 1.0 if is_two_hand else _clamp01((max_arm_spread - 2.1) / 1.7)
        score = 100.0 * (0.34 * s_loa + 0.30 * s_arc_body + 0.16 * s_loa_var + 0.20 * s_spread)

    return {
        "score": round(score, 2),
        "max_line_of_action_deg": round(max_loa, 1),
        "loa_span_deg": round(loa_span, 1),
        "torso_pitch_range_deg": round(pitch_range, 1),
        "torso_roll_range_deg": round(roll_range, 1),
        "max_hand_spread_studs": round(max_arm_spread, 3),
    }


def _r6_vocabulary_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    calib: dict[str, Any],
    cat_override: str | None = None,
) -> dict[str, Any]:
    """Compare clip's joint dynamics & limb slides against owner-loved R6 calibration bands."""
    n = len(frames)
    times = np.asarray(clip["times"], dtype=float)
    dt = np.maximum(np.diff(times), 1e-6) if n > 1 else np.array([1.0 / 60.0])
    joints = clip.get("joints") or {}
    is_r6 = str(clip.get("rig", "R6")).upper() == "R6"
    is_loop = bool(clip.get("loop"))

    limb_names = ("Right Arm", "Left Arm", "Right Leg", "Left Leg") if is_r6 else (
        "RightUpperArm", "LeftUpperArm", "RightUpperLeg", "LeftUpperLeg"
    )
    torso_name = "Torso" if is_r6 else "LowerTorso"

    rot_ranges: dict[str, float] = {}
    slide_p95s: dict[str, float] = {}
    moving_shares: dict[str, float] = {}
    peak_ang_speeds: dict[str, float] = {}

    for jn in (torso_name,) + limb_names:
        fr = (joints.get(jn) or {}).get("frames") or []
        if len(fr) != n or n < 2:
            continue
        qs = np.asarray([f[:4] for f in fr], dtype=float)
        norms = np.maximum(np.linalg.norm(qs, axis=1, keepdims=True), 1e-9)
        qs = qs / norms
        # Hemisphere align
        for i in range(1, n):
            if float(np.dot(qs[i], qs[i - 1])) < 0.0:
                qs[i] = -qs[i]
        # Angular speed (deg/s)
        dots = np.clip(np.abs(np.sum(qs[:-1] * qs[1:], axis=1)), 0.0, 1.0)
        ang_sp = np.degrees(2.0 * np.arccos(dots)) / dt
        peak_ang_speeds[jn] = round(float(np.percentile(ang_sp, 99)), 1)
        moving_shares[jn] = round(float(np.mean(ang_sp > 25.0)), 3)

        qmean = qs.mean(axis=0)
        qmean /= max(float(np.linalg.norm(qmean)), 1e-9)
        ang_from_mean = np.degrees(2.0 * np.arccos(np.clip(np.abs(qs @ qmean), 0.0, 1.0)))
        rot_ranges[jn] = round(float(np.percentile(ang_from_mean, 95) - np.percentile(ang_from_mean, 5)), 1)

        pos = np.asarray([f[4:7] for f in fr], dtype=float)
        slide_p95s[jn] = round(float(np.percentile(np.linalg.norm(pos, axis=1), 95)), 3)

    # Pull target medians from calibration files (fallback to measured loved medians)
    voc = (calib.get("r6_vocab") or {}).get("categories") or {}
    cat = cat_override or ("locomotion" if is_loop else "combat")
    voc_lookup = "locomotion" if cat == "locomotion" else ("dance_emote" if cat == "idle_emote" else "combat")
    cat_voc = voc.get(voc_lookup) or {}

    arm_rot_target = float((cat_voc.get("Right Arm") or {}).get("rot_range", {}).get("p50", 55.0))
    leg_rot_target = float((cat_voc.get("Right Leg") or {}).get("rot_range", {}).get("p50", 30.0))

    arm_rots = [rot_ranges.get(a, 0.0) for a in limb_names[:2] if a in rot_ranges]
    leg_rots = [rot_ranges.get(l, 0.0) for l in limb_names[2:] if l in rot_ranges]
    arm_movs = [moving_shares.get(a, 0.0) for a in limb_names[:2] if a in moving_shares]
    limb_slides = [slide_p95s.get(l, 0.0) for l in limb_names if l in slide_p95s]
    max_arm_rot = max(arm_rots, default=0.0)
    max_leg_rot = max(leg_rots, default=0.0)
    min_arm_mov = min(arm_movs, default=0.0)
    max_limb_slide = max(limb_slides, default=0.0)
    torso_peak = peak_ang_speeds.get(torso_name, 0.0)

    # Hand sweep breadth in character/torso frame (anim.md #67: loved R6 sword sweeps 4.5-5.5 st)
    hand_pts = [
        np.asarray([(f[a] @ SOLES_LOC)[:3] for f in frames], dtype=float)
        for a in ("Right Arm", "Left Arm")
        if a in frames[0]
    ]
    hand_span = max(
        (float(np.linalg.norm(h.max(axis=0) - h.min(axis=0))) for h in hand_pts),
        default=0.0,
    )

    if cat == "idle_emote" or _air_phase_kind(clip) == "fall":
        max_any_rot = max(rot_ranges.values(), default=0.0)
        s_life = _clamp01((max_any_rot - 1.0) / 8.0) if max_any_rot < 18.0 else 1.0
        s_sweep = _clamp01((hand_span - 0.04) / 0.65)
        s_slide = _clamp01(max_limb_slide / 0.20) if (is_r6 and max_limb_slide > 0.02) else 0.85
        s_ctrl = 1.0 - _clamp01((torso_peak - 360.0) / 500.0)
        score = 100.0 * (0.35 * s_life + 0.30 * s_sweep + 0.15 * s_slide + 0.20 * s_ctrl)
        return {
            "score": round(score, 2),
            "category": cat,
            "rot_range_deg": rot_ranges,
            "slide_p95_studs": slide_p95s,
            "moving_share": moving_shares,
            "peak_ang_speed_deg_s": peak_ang_speeds,
            "hand_bbox_span_studs": round(hand_span, 3),
            "calibration_loaded": bool(calib),
        }

    if cat == "locomotion":
        loco_sp = float((clip.get("locomotion") or {}).get("speed") or 16.0)
        gait_k = max(0.50, min(1.0, loco_sp / 15.0))
        s_arm_rot = _clamp01((max_arm_rot - 16.0 * gait_k) / max(32.0, arm_rot_target * gait_k))
        s_leg_rot = _clamp01((max_leg_rot - 12.0 * gait_k) / max(22.0, leg_rot_target * gait_k))
        s_alive = _clamp01((min_arm_mov - 0.18 * gait_k) / 0.45)
        s_slide = _clamp01((max_limb_slide - 0.08 * gait_k) / 0.40) if is_r6 else 1.0
        s_sweep = _clamp01((hand_span - 0.9 * gait_k) / (1.8 * gait_k))
        s_whip = 0.90
    else:
        s_arm_rot = _clamp01((max_arm_rot - 22.0) / max(arm_rot_target, 35.0))
        s_leg_rot = _clamp01((max_leg_rot - 14.0) / max(leg_rot_target, 25.0))
        s_alive = _clamp01((min_arm_mov - 0.25) / 0.50)
        s_slide = _clamp01((max_limb_slide - 0.15) / 0.55) if is_r6 else 1.0
        s_sweep = _clamp01((hand_span - 1.6) / 2.6)
        s_whip = _clamp01((torso_peak - 140.0) / 900.0)

    score = 100.0 * (
        0.22 * s_arm_rot
        + 0.18 * s_leg_rot
        + 0.15 * s_alive
        + 0.15 * s_slide
        + 0.18 * s_sweep
        + 0.12 * s_whip
    )
    return {
        "score": round(score, 2),
        "category": cat,
        "rot_range_deg": rot_ranges,
        "slide_p95_studs": slide_p95s,
        "moving_share": moving_shares,
        "peak_ang_speed_deg_s": peak_ang_speeds,
        "hand_bbox_span_studs": round(hand_span, 3),
        "calibration_loaded": bool(calib),
    }


def _is_locomotion_clip(clip: dict[str, Any]) -> bool:
    if bool(clip.get("loop")) or bool(clip.get("locomotion")):
        return True
    src = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    up = src.get("upstream") if isinstance(src.get("upstream"), dict) else {}
    if "loco" in str(up.get("kind", "")).lower() or "loco" in str(src.get("kind", "")).lower():
        return True
    has_sword = isinstance(clip.get("sword"), dict) and bool(clip["sword"].get("tip"))
    ev_list = clip.get("events") if isinstance(clip.get("events"), list) else []
    has_hit = any(isinstance(e, dict) and str(e.get("name", "")).lower() in C.HIT_NAMES for e in ev_list)
    if has_sword or has_hit:
        return False
    name_low = str(clip.get("name", "")).lower()
    return any(w in name_low for w in ("loco_", "walk", "run", "idle", "jump", "land")) and not any(
        w in name_low for w in ("kick", "cleave", "slash", "boxing", "punch", "strike", "thrust", "parry", "uppercut")
    )


def _strike_peak_alignment(clip: dict[str, Any], sp_full: np.ndarray) -> tuple[int, float, float]:
    """Return (primary_strike_idx, strike_window_peak, windup_to_strike_ratio).

    Anchors dynamics analysis to actual Hit windows when Hit events exist, and detects
    windup/retraction velocity spikes that outpace the actual strike.
    """
    n = len(sp_full)
    if n == 0:
        return 0, 0.0, 0.0
    times = np.asarray(clip["times"], dtype=float)
    fps = max(1.0, float(C.clip_fps(clip)))
    hit_ts = [float(e["t"]) for e in (clip.get("events") or []) if str(e.get("name", "")).lower() in C.HIT_NAMES]
    if not hit_ts:
        pk = int(np.argmax(sp_full))
        return pk, float(sp_full[pk]), 0.0

    hit_mask = np.zeros(n, dtype=bool)
    win_back = max(3, int(round(0.075 * fps)))
    win_fwd = max(2, int(round(0.05 * fps)))
    for ht in hit_ts:
        hi = int(np.argmin(np.abs(times - ht)))
        hit_mask[max(0, hi - win_back) : min(n, hi + win_fwd + 1)] = True

    strike_vals = sp_full[hit_mask]
    strike_peak = float(strike_vals.max()) if len(strike_vals) else float(sp_full.max())
    strike_idxs = np.where(hit_mask)[0]
    pk_i = int(strike_idxs[int(np.argmax(sp_full[strike_idxs]))]) if len(strike_idxs) else int(np.argmax(sp_full))

    non_hit = sp_full[~hit_mask]
    non_hit_peak = float(non_hit.max()) if len(non_hit) else 0.0
    ratio = non_hit_peak / max(strike_peak, 1e-4)
    return pk_i, strike_peak, ratio


def _dynamics_and_footwork_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    sp_full: np.ndarray,
    cat: str = "combat",
    diag: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Score Battlegrounds timing contrast/whip/hitstop AND dynamic footwork/extension separately."""
    n = len(frames)
    times = np.asarray(clip["times"], dtype=float)
    dt = np.maximum(np.diff(times), 1e-6) if n > 1 else np.array([1.0 / 60.0])
    fps = max(1.0, float(C.clip_fps(clip)))

    active_sp = sp_full[sp_full > 0.2]
    med_sp = float(np.median(active_sp)) if len(active_sp) else float(np.median(sp_full))
    pk_i, strike_peak_sp, windup_spike_ratio = _strike_peak_alignment(clip, sp_full)
    peak_sp = strike_peak_sp
    vel_contrast = peak_sp / max(med_sp, 0.25)
    f0_speed = float(sp_full[0]) if len(sp_full) else 0.0

    torso_name = "Torso" if "Torso" in frames[0] else ("UpperTorso" if "UpperTorso" in frames[0] else "LowerTorso")
    if diag is not None and "_torso_so3_series" in diag:
        torso_so3_peak_deg_s = float(diag["torso_so3_peak_deg_s"])
    elif n > 1 and torso_name in frames[0]:
        R_t = np.asarray([f[torso_name][:3, :3] for f in frames], dtype=float)
        dR = np.einsum("nji,njk->nik", R_t[:-1], R_t[1:])
        tr = np.clip((dR[:, 0, 0] + dR[:, 1, 1] + dR[:, 2, 2] - 1.0) * 0.5, -1.0, 1.0)
        torso_so3_peak_deg_s = float((np.degrees(np.arccos(tr)) / dt).max())
    else:
        torso_so3_peak_deg_s = 0.0

    up_yaws = [SG._yaw_from_mat(f[torso_name]) for f in frames if float(f[torso_name][1, 1]) > 0.35]
    if len(up_yaws) >= 2:
        yaws_u = np.unwrap(up_yaws)
        torso_yaw_range = float(np.degrees(yaws_u.max() - yaws_u.min()))
    else:
        torso_yaw_range = 0.0
    if cat == "acrobatic" and n > 1 and torso_name in frames[0]:
        R0 = frames[0][torso_name][:3, :3]
        so3_exc = max(
            math.degrees(math.acos(max(-1.0, min(1.0, (float(np.trace(R0.T @ f[torso_name][:3, :3])) - 1.0) * 0.5))))
            for f in frames
        )
        torso_yaw_range = max(torso_yaw_range, float(so3_exc))
    torso_peak_deg_s = torso_so3_peak_deg_s

    post_win = sp_full[pk_i : min(n, pk_i + max(3, int(round(0.14 * fps))))]
    slow_holds = int(np.sum(post_win <= 0.24 * max(peak_sp, 1e-4)))
    recovery_share = float(max(0, n - 1 - pk_i)) / float(max(1, n - 1))

    # Footwork metrics
    leg_names = ("Right Leg", "Left Leg") if "Right Leg" in frames[0] else ("RightFoot", "LeftFoot")
    off_f = SOLES_LOC if leg_names[0] == "Right Leg" else np.array([0.0, 0.0, 0.0, 1.0])
    soles = {leg: np.asarray([(f[leg] @ off_f)[:3] for f in frames], dtype=float) for leg in leg_names if leg in frames[0]}
    stance_widths = [
        float(np.linalg.norm((soles[leg_names[0]][i] - soles[leg_names[1]][i])[[0, 2]]))
        for i in range(n)
    ] if len(soles) == 2 else [0.0]
    max_stance = max(stance_widths)
    foot_travels = [float(np.linalg.norm(arr - arr[0], axis=1).max()) for arr in soles.values()]
    max_foot_travel = max(foot_travels) if foot_travels else 0.0
    foot_yaws = [
        float(np.degrees(np.ptp(np.unwrap([SG._yaw_from_mat(f[leg]) for f in frames if float(f[leg][1, 1]) > 0.25]))))
        if sum(1 for f in frames if float(f[leg][1, 1]) > 0.25) >= 2 else 0.0
        for leg in leg_names if leg in frames[0]
    ]
    max_foot_pivot = max(foot_yaws) if foot_yaws else 0.0

    has_sword = isinstance(clip.get("sword"), dict) and bool(clip["sword"].get("tip"))
    max_sole_y = max((float(arr[:, 1].max()) for arr in soles.values()), default=-3.0)
    ground_y = C.rest_ground(rig, list(soles.keys())) or -3.0
    kick_height_above_floor = max_sole_y - ground_y
    is_kick_like = (cat == "combat") and (("kick" in str(clip.get("name", "")).lower()) or (kick_height_above_floor > 1.25 and not has_sword))
    hand_names = ("Right Arm", "Left Arm") if "Right Arm" in frames[0] else ("RightHand", "LeftHand")
    off_h = SOLES_LOC if hand_names[0] == "Right Arm" else np.array([0.0, 0.0, 0.0, 1.0])
    hand_pts = [np.asarray([(f[a] @ off_h)[:3] for f in frames], dtype=float) for a in hand_names if a in frames[0]]
    hand_sweep = max((float(np.linalg.norm(h - h[0], axis=1).max()) for h in hand_pts), default=0.0)
    arc = SG.check_blade_arc(clip) if has_sword else {"applicable": False, "arc_sweep_deg": 0.0}

    is_loco = (cat == "locomotion")
    loco_k = max(0.48, min(1.0, float((clip.get("locomotion") or {}).get("speed") or 16.0) / 15.0)) if is_loco else 1.0
    sole_sc = (diag or {}).get("sole_coverage") or {}
    any_cov = int(sole_sc.get("any", 1))
    dead_tail = float((diag or {}).get("dead_tail_ratio", 0.0))
    freeze_tail = float((diag or {}).get("freeze_tail_ratio", 0.0))
    air_phase = _air_phase_kind(clip)

    if cat == "idle_emote" or (cat == "acrobatic" and air_phase == "fall"):
        s_smooth = 1.0 - _clamp01((f0_speed - 18.0) / 35.0)
        s_life = 1.0 if (hand_sweep >= 0.05 or torso_yaw_range >= 1.5) else 0.35
        s_ctrl = 1.0 - _clamp01((torso_so3_peak_deg_s - 420.0) / 600.0)
        dyn_score = 100.0 * (0.40 * s_smooth + 0.35 * s_life + 0.25 * s_ctrl)
        if air_phase == "fall":
            s_footwork = 0.55 * _clamp01((max_foot_travel - 0.12) / 0.55) + 0.45 * _clamp01((max_stance - 0.90) / 0.65)
        else:
            r_cov = int(sole_sc.get("right", 0))
            l_cov = int(sole_sc.get("left", 0))
            s_footwork = 0.50 * _clamp01(r_cov / 4.0) + 0.50 * _clamp01(l_cov / 4.0)
    else:
        if is_loco:
            s_timing = 0.50 * _clamp01((peak_sp - 3.0 * loco_k) / (14.0 * loco_k)) + 0.50 * _clamp01((torso_yaw_range - 6.0 * loco_k) / (24.0 * loco_k))
        elif cat == "acrobatic":
            s_contrast = _clamp01((vel_contrast - 1.5) / 3.5)
            if air_phase in ("jump", "land"):
                s_torso_sp = _clamp01((torso_so3_peak_deg_s - 60.0) / 220.0)
                eff_tail = freeze_tail
                s_tail = 1.0 - _clamp01((eff_tail - 0.18) / 0.20)
            else:
                s_torso_sp = _clamp01((torso_so3_peak_deg_s - 220.0) / 1100.0)
                eff_tail = dead_tail
                s_tail = 1.0 - _clamp01((eff_tail - 0.12) / 0.22)
            s_f0 = 1.0 - _clamp01((f0_speed - 16.0) / 35.0)
            s_timing = 0.25 * s_contrast + 0.35 * s_torso_sp + 0.15 * s_f0 + 0.25 * s_tail
        else:
            s_contrast = _clamp01((vel_contrast - 2.0) / 4.2)
            s_torso_sp = _clamp01((torso_so3_peak_deg_s - 220.0) / 1100.0)
            s_hold = _clamp01(slow_holds / 2.5)
            s_rec = _clamp01((recovery_share - 0.32) / 0.28)
            s_f0 = 1.0 - _clamp01((f0_speed - 14.0) / 35.0)
            s_align = 1.0 - _clamp01((windup_spike_ratio - 1.15) / 0.45)
            s_timing = 0.26 * s_contrast + 0.24 * s_torso_sp + 0.14 * s_hold + 0.14 * s_rec + 0.10 * s_f0 + 0.12 * s_align

        if has_sword:
            s_ext = 0.50 * _clamp01((hand_sweep - 1.5) / 2.2) + 0.50 * _clamp01((arc.get("arc_sweep_deg", 0.0) - 65.0) / 105.0)
        elif is_kick_like:
            s_ext = 0.65 * _clamp01((kick_height_above_floor - 1.6) / 1.8) + 0.35 * _clamp01((torso_yaw_range - 50.0) / 180.0)
        elif is_loco:
            s_ext = 0.55 * _clamp01((hand_sweep - 0.9 * loco_k) / (1.8 * loco_k)) + 0.45 * _clamp01((torso_yaw_range - 10.0 * loco_k) / (28.0 * loco_k))
        elif cat == "acrobatic" and air_phase in ("jump", "land"):
            vert_span = max(0.0, float((diag or {}).get("max_torso_y", 0.0)) - float((diag or {}).get("min_torso_y", 0.0)))
            s_ext = 0.55 * _clamp01((hand_sweep - 1.0) / 1.6) + 0.45 * _clamp01((vert_span - 0.25) / 0.50)
        else:
            s_ext = 0.55 * _clamp01((hand_sweep - 1.3) / 1.8) + 0.45 * _clamp01((torso_yaw_range - 35.0) / 75.0)

        dyn_score = 100.0 * (0.62 * s_timing + 0.38 * s_ext)

        if any_cov == 0 and cat in ("acrobatic", "locomotion"):
            s_footwork = 0.0
        else:
            s_footwork = (
                0.38 * _clamp01((max_foot_travel - 0.20) / 0.85)
                + 0.37 * _clamp01((max_stance - 1.05) / 0.95)
                + 0.25 * _clamp01((max_foot_pivot - 12.0) / 55.0)
            )
            if is_kick_like:
                s_footwork = 0.50 * s_footwork + 0.50 * _clamp01((kick_height_above_floor - 1.6) / 1.8)
            elif cat == "acrobatic":
                entry_ok = float(sole_sc.get("entry_y", 0.0)) <= ground_y + 0.12
                exit_ok = float(sole_sc.get("exit_y", 0.0)) <= ground_y + 0.12
                if air_phase == "jump":
                    s_plant = 1.0 if entry_ok else 0.0
                elif air_phase == "land":
                    s_plant = 1.0 if exit_ok else 0.0
                else:
                    s_plant = (0.5 if entry_ok else 0.0) + (0.5 if exit_ok else 0.0)
                s_footwork = 0.50 * s_footwork + 0.50 * s_plant

    dyn = {
        "score": round(dyn_score, 2),
        "vel_contrast": round(vel_contrast, 2),
        "peak_striker_studs_s": round(peak_sp, 2),
        "windup_to_strike_ratio": round(windup_spike_ratio, 3),
        "f0_speed_studs_s": round(f0_speed, 2),
        "torso_yaw_range_deg": round(torso_yaw_range, 1),
        "torso_peak_deg_s": round(torso_peak_deg_s, 1),
        "hitstop_frames": int(slow_holds),
        "recovery_share": round(recovery_share, 3),
        "max_stance_width": round(max_stance, 3),
        "max_foot_travel": round(max_foot_travel, 3),
        "max_foot_pivot_deg": round(max_foot_pivot, 1),
        "max_sole_y": round(max_sole_y, 3),
        "kick_height_above_floor": round(kick_height_above_floor, 3),
        "hand_sweep_studs": round(hand_sweep, 3),
        "blade_arc_sweep_deg": arc.get("arc_sweep_deg") if has_sword else None,
    }
    footwork = {
        "score": round(100.0 * s_footwork, 2),
        "max_stance_width": round(max_stance, 3),
        "max_foot_travel": round(max_foot_travel, 3),
        "max_foot_pivot_deg": round(max_foot_pivot, 1),
        "kick_height_above_floor": round(kick_height_above_floor, 3),
    }
    return dyn, footwork


def _leg_self_clip_depth(rig: dict[str, Any], frames: list[dict[str, np.ndarray]]) -> tuple[float, int]:
    """Detect visible 3D OBB mid/lower-leg self-intersection (crossed R6 legs clipping through each other)."""
    if "Right Leg" not in frames[0] or "Left Leg" not in frames[0]:
        return 0.0, 0
    max_pen = 0.0
    clip_frames = 0
    sx, sy, sz = (float(v) * 0.5 for v in rig["sizes"]["Right Leg"])
    half = np.array([sx, sy, sz], dtype=float)
    # Sample lower-leg/shin box corners + interior centerline (catches both partial & 100%-coincident overlap)
    loc_pts = np.array(
        [[x, y, z, 1.0] for x in (-sx, sx) for y in (-sy, -0.55) for z in (-sz, sz)]
        + [[0.0, -0.70, 0.0, 1.0], [0.0, -0.95, 0.0, 1.0]],
        dtype=float,
    )
    for f in frames:
        pen = 0.0
        for a, b in (("Right Leg", "Left Leg"), ("Left Leg", "Right Leg")):
            pts_w = (f[a] @ loc_pts.T).T[:, :3]
            M_inv = np.linalg.inv(f[b])
            pts_b = (M_inv @ np.c_[pts_w, np.ones(len(pts_w))].T).T[:, :3]
            margin = half - np.abs(pts_b)
            inside = np.all(margin > 0.0, axis=1)
            if np.any(inside):
                pen = max(pen, float(np.min(margin[inside], axis=1).max()))
        if pen > 0.12:
            clip_frames += 1
            max_pen = max(max_pen, pen)
    return round(max_pen, 3), clip_frames


def _torso_limb_clip_depth(rig: dict[str, Any], frames: list[dict[str, np.ndarray]]) -> tuple[float, int]:
    """Detect R6 legs stabbing up through the Torso OBB (high fake-knee tuck penetrating torso)."""
    if "Torso" not in frames[0] or "Torso" not in rig.get("sizes", {}):
        return 0.0, 0
    tx, ty, tz = (float(v) * 0.5 for v in rig["sizes"]["Torso"])
    torso_half = np.array([tx, ty, tz], dtype=float)
    legs = [j for j in ("Right Leg", "Left Leg") if j in frames[0]]
    if not legs:
        return 0.0, 0

    leg_pts = np.array(
        [[0.0, y, 0.0, 1.0] for y in (-0.75, -0.35, 0.0, 0.30)],
        dtype=float,
    )
    max_pen = 0.0
    clip_frames = 0
    for f in frames:
        M_t_inv = np.linalg.inv(f["Torso"])
        pen = 0.0
        for j in legs:
            pts_w = (f[j] @ leg_pts.T).T[:, :3]
            pts_t = (M_t_inv @ np.c_[pts_w, np.ones(len(pts_w))].T).T[:, :3]
            margin = torso_half - np.abs(pts_t)
            inside = np.all(margin > 0.0, axis=1)
            if np.any(inside):
                pen = max(pen, float(np.min(margin[inside], axis=1).max()))
        if pen > 0.22:
            clip_frames += 1
            max_pen = max(max_pen, pen)
    return round(max_pen, 3), clip_frames


def _arm_splay_metric(frames: list[dict[str, np.ndarray]]) -> tuple[float, float]:
    """Measure outward lateral arm splay in Torso space (catches 'chicken-wing' locomotion arms)."""
    if "Torso" not in frames[0]:
        return 0.0, 0.0
    splays: list[float] = []
    down = np.array([0.0, -1.0, 0.0], dtype=float)
    for f in frames:
        R_t_inv = f["Torso"][:3, :3].T
        for arm, side in (("Right Arm", 1.0), ("Left Arm", -1.0)):
            if arm in f:
                d_loc = R_t_inv @ (f[arm][:3, :3] @ down)
                splays.append(max(0.0, float(side * d_loc[0])))
    if not splays:
        return 0.0, 0.0
    return round(float(max(splays)), 3), round(float(np.percentile(splays, 75)), 3)


def _hygiene_score(
    clip: dict[str, Any],
    rig: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    sp_full: np.ndarray,
    cat: str = "combat",
    diag: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit foot slide, ground penetration, non-strike pops, socket detach, F0 launch, windup spike, and leg self-clip."""
    diag = diag or _compute_diagnostics(clip, rig, frames)
    m, metrics_flags = _safe_metrics(clip, rig, frames)
    feet_m = m.get("feet") or {}
    if feet_m.get("ground_speed") is not None:
        # In-place treadmill locomotion: measure actual skate/skid residual, not treadmill floor speed
        slide_max = max(
            float(feet_m.get("skate_max_studs_frame", 0.0)),
            float(feet_m.get("skid_max_studs_frame", 0.0)),
        )
    else:
        slide_max = float(feet_m.get("slide_max_studs_frame", 0.0))
    pen_max = float(feet_m.get("penetration_max_studs", 0.0))

    ground = float(diag.get("ground_y", -3.0))
    sole_sc = diag.get("sole_coverage") or {}
    is_lib_import = _is_library_import(clip)
    # Exempt genuine loved_lib acrobatic floor-roll contact & uncurl sole slides
    if is_lib_import and cat == "acrobatic":
        if float(sole_sc.get("entry_y", 0.0)) <= ground + 0.12 and float(sole_sc.get("exit_y", 0.0)) <= ground + 0.12 and not clip.get("root"):
            slide_max = 0.0
        if not diag.get("non_foot_pen_outside_roll", False):
            pen_max = 0.0

    pk_i, _, windup_spike_ratio = _strike_peak_alignment(clip, sp_full)
    exempt = set(range(max(0, pk_i - 4), min(len(frames), pk_i + 3)))
    times = np.asarray(clip["times"], dtype=float)
    for ev in clip.get("events") or []:
        if str(ev.get("name", "")).lower() in C.HIT_NAMES:
            hi = int(np.argmin(np.abs(times - float(ev["t"]))))
            exempt.update(range(max(0, hi - 5), min(len(frames), hi + 3)))

    non_strike_pops = []
    for p in m.get("pops") or []:
        if not isinstance(p, dict) or int(p.get("frame", -99)) in exempt:
            continue
        if is_lib_import and cat == "acrobatic":
            deg_val = float(p.get("deg") or p.get("angle") or 0.0)
            if deg_val <= 125.0 and "Arm" in str(p.get("part", "")):
                continue
        non_strike_pops.append(p)

    # Unified visual OBB detachment check for both library and generated R6 clips:
    # authentic R6 cross-chest / fake-knee slides keep zero visual air-gap (obb_gap == 0),
    # whereas genuinely floating limbs separate visibly from the Torso OBB.
    max_arm_detach = float(diag.get("arm_obb_gap", 0.0))
    max_detach = max(max_arm_detach, float(diag.get("leg_obb_gap", 0.0)))

    leg_clip_pen, leg_clip_frames = _leg_self_clip_depth(rig, frames)
    torso_clip_pen, torso_clip_frames = _torso_limb_clip_depth(rig, frames)
    max_arm_splay, p75_arm_splay = _arm_splay_metric(frames)
    max_hip_gap = float(diag.get("outward_hip_gap", 0.0))

    f0_speed = float(sp_full[0]) if len(sp_full) else 0.0
    is_loco = (cat == "locomotion")

    src = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    loco = clip.get("locomotion") if isinstance(clip.get("locomotion"), dict) else {}
    kind = str(loco.get("kind") or "").lower()
    name_low = f"{clip.get('name', '')} {src.get('prompt', '')} {src.get('archetype', '')} {src.get('clip', '')} {src.get('sequence', '')}".lower()
    air_phase = _air_phase_kind(clip)
    is_aerial = (kind in ("jump", "aerial")) or ("jump" in name_low) or ("aerial" in name_low) or (air_phase in ("jump", "fall"))
    if is_lib_import and any(w in name_low for w in ("swim", "fall", "fly", "glide", "climb", "wall", "airborne", "float", "hover")):
        is_aerial = True

    faults = OF.audit(clip, rig) if hasattr(OF, "audit") else {"problems": []}
    fault_probs = list(faults.get("problems") or [])

    score = 100.0
    flags: list[str] = list(metrics_flags)
    if metrics_flags:
        score -= 40.0
    feet_probs = [str(p) for p in (m.get("problems") or []) if str(p).startswith("feet: ")]
    if feet_probs:
        score -= min(35.0, 25.0 * len(feet_probs))
        for fp in feet_probs:
            slide_flag = "INVALID_SLIDES" if "cannot be read" in fp else "SLIDE_FAULT"
            if slide_flag not in flags:
                flags.append(slide_flag)
    if slide_max > 0.10:
        score -= min(35.0, (slide_max - 0.10) * 140.0)
        flags.append(f"FOOT_SLIDE({slide_max:.3f})")
    if pen_max > 0.04:
        score -= min(25.0, (pen_max - 0.04) * 350.0)
        flags.append(f"GROUND_PEN({pen_max:.3f})")
    if non_strike_pops:
        score -= min(30.0, 15.0 * len(non_strike_pops))
        flags.append(f"POP_FAULT({len(non_strike_pops)})")

    acro_detach = (cat == "acrobatic") and (
        float(diag.get("outward_hip_gap", 0.0)) > 0.50 or float(diag.get("upright_hip_gap", 0.0)) > 0.55
    )
    if max_detach > 0.72 or max_arm_detach > 0.70 or acro_detach:
        pen_det = max(max_detach - 0.72, max_arm_detach - 0.70, (float(diag.get("upright_hip_gap", 0.0)) - 0.55) if acro_detach else 0.0)
        score -= min(30.0, max(0.05, pen_det) * 38.0)
        det_val = max(
            max_detach,
            max_arm_detach,
            float(diag.get("outward_hip_gap", 0.0)) if acro_detach else 0.0,
            float(diag.get("upright_hip_gap", 0.0)) if acro_detach else 0.0,
        )
        flags.append(f"SOCKET_DETACH({det_val:.2f})")

    if (leg_clip_pen > 0.12 and leg_clip_frames >= 2) or leg_clip_pen > 0.18:
        score -= min(24.0, (leg_clip_pen - 0.08) * 55.0)
        flags.append(f"LEG_SELF_CLIP({leg_clip_pen:.2f})")
    if torso_clip_pen > 0.28 or (torso_clip_pen > 0.22 and torso_clip_frames >= 2):
        score -= min(24.0, (torso_clip_pen - 0.16) * 55.0)
        flags.append(f"TORSO_LIMB_CLIP({torso_clip_pen:.2f})")

    if cat != "idle_emote":
        splay_p75_bar = 0.34 if is_loco else 0.78
        splay_max_bar = 0.52 if is_loco else 1.05
        if p75_arm_splay > splay_p75_bar or (is_loco and max_arm_splay > splay_max_bar) or max_arm_splay > splay_max_bar:
            splay_val = max(p75_arm_splay, max_arm_splay * (0.72 if is_loco else 0.55))
            score -= min(24.0, max(0.0, splay_val - 0.28) * 48.0)
            flags.append(f"ARM_SPLAY({max_arm_splay:.2f})")

    leg_obb_gap = float(diag.get("leg_obb_gap", 0.0))
    raw_hip_gap = float(diag.get("raw_hip_gap", 0.0))
    if is_loco and (leg_obb_gap > 0.25 or (raw_hip_gap > 1.25 and torso_clip_pen > 0.15)):
        hip_val = leg_obb_gap if leg_obb_gap > 0.25 else raw_hip_gap
        score -= min(22.0, max(0.05, hip_val - 0.18) * 45.0)
        flags.append(f"HIP_HINGE_GAP({hip_val:.2f})")
    if cat == "combat" and f0_speed > 26.0:
        score -= min(14.0, (f0_speed - 26.0) * 0.25)
        flags.append(f"F0_VELOCITY_SPIKE({f0_speed:.1f})")
    if cat == "combat" and windup_spike_ratio > 1.25:
        score -= min(16.0, (windup_spike_ratio - 1.25) * 28.0)
        flags.append(f"WINDUP_VELOCITY_SPIKE({windup_spike_ratio:.2f}x)")

    # Explicit ground contact, acrobatic roll posture, facing, and dead-tail checks
    if not is_aerial and int(sole_sc.get("any", 0)) == 0:
        score -= 32.0
        flags.append("NO_GROUND_CONTACT")
    if cat == "acrobatic":
        exit_y = float(sole_sc.get("exit_y", ground))
        entry_y = float(sole_sc.get("entry_y", ground))
        need_grounded_entry = air_phase not in ("fall", "land")
        need_grounded_exit = air_phase not in ("fall", "jump")
        bad_entry = need_grounded_entry and (entry_y > ground + 0.15)
        bad_exit = need_grounded_exit and (exit_y > ground + 0.15)
        if bad_exit or bad_entry:
            score -= 22.0
            off_y = max([v for ok, v in ((bad_entry, entry_y), (bad_exit, exit_y)) if ok])
            flags.append(f"FLOATING_RECOVERY({off_y:.2f})")
        floor_roll_kw = _has_floor_roll_kw(name_low)
        is_handstand_cartwheel = ("cartwheel" in name_low or "handstand" in name_low) and not floor_roll_kw
        is_aerial_flip = _is_aerial_flip(clip, diag)
        if float(diag.get("min_up_y", 1.0)) < 0.0 and not is_handstand_cartwheel and not is_aerial_flip:
            if float(diag.get("mid_roll_torso_y", -2.0)) > -1.30 or float(diag.get("min_torso_y", -2.0)) > -1.45:
                score -= 24.0
                flags.append(f"HOVER_INVERSION({diag['mid_roll_torso_y']:.2f})")
            if float(diag.get("inv_leg_splay_deg", 0.0)) > 9.0:
                score -= 14.0
                flags.append(f"LEG_SPLAY_INVERSION({diag['inv_leg_splay_deg']:.1f})")
            if float(diag.get("inv_arm_center_x_min", 0.0)) > 1.15 and float(diag.get("raw_arm_detach", 0.0)) > 0.45:
                score -= 18.0
                flags.append("UNTUCKED_ROLL")

    if cat == "acrobatic" or (is_loco and "strafe" not in name_low and not is_lib_import):
        max_yaw_err = float((diag.get("facing_drift_deg") or {}).get("max", 0.0))
        if max_yaw_err > 32.0:
            score -= min(24.0, (max_yaw_err - 32.0) * 0.75)
            flags.append(f"FACING_DRIFT({max_yaw_err:.1f})")

    dead_tail = float(diag.get("dead_tail_ratio", 0.0))
    freeze_tail = float(diag.get("freeze_tail_ratio", 0.0))
    if cat == "acrobatic" and air_phase == "fall":
        pass  # mid-air looping cycle has no tail; FROZEN_POSE enforces liveness
    elif cat == "acrobatic" and air_phase in ("jump", "land"):
        if freeze_tail > 0.35:
            score -= min(22.0, (freeze_tail - 0.25) * 45.0)
            flags.append(f"DEAD_TAIL({freeze_tail:.2f})")
    elif (cat in ("acrobatic", "locomotion") and dead_tail > 0.20) or (cat == "combat" and dead_tail > 0.45):
        score -= min(22.0, (dead_tail - 0.15) * 45.0)
        flags.append(f"DEAD_TAIL({dead_tail:.2f})")

    if (
        float(diag.get("max_rot_range_deg", 0.0)) < 1.5
        and float(diag.get("max_pos_span_studs", 0.0)) < 0.05
        and float(diag.get("hand_span_studs", 0.0)) < 0.05
    ) or float(diag.get("active_motion_share", 1.0)) < 0.12:
        score -= 40.0
        flags.append("FROZEN_POSE")

    if fault_probs:
        score -= min(20.0, 10.0 * len(fault_probs))
        flags.append("OWNER_FAULT")

    return {
        "score": round(max(0.0, score), 2),
        "slide_max": round(slide_max, 4),
        "ground_pen_max": round(pen_max, 4),
        "non_strike_pops": len(non_strike_pops),
        "max_detach_studs": round(max_detach, 3),
        "max_arm_detach_studs": round(max_arm_detach, 3),
        "leg_self_clip_depth": leg_clip_pen,
        "leg_self_clip_frames": leg_clip_frames,
        "torso_limb_clip_depth": torso_clip_pen,
        "torso_limb_clip_frames": torso_clip_frames,
        "max_arm_splay": max_arm_splay,
        "p75_arm_splay": p75_arm_splay,
        "max_hip_gap": round(max_hip_gap, 3),
        "f0_speed_studs_s": round(f0_speed, 2),
        "windup_to_strike_ratio": round(windup_spike_ratio, 3),
        "owner_faults": len(fault_probs),
        "flags": flags,
    }


def compare_to_reference(
    r6_clip: dict[str, Any],
    ref_clip: dict[str, Any],
    rig_r6: dict[str, Any] | None = None,
    rig_ref: dict[str, Any] | None = None,
    root: str | None = None,
) -> dict[str, Any]:
    """Cross-rig semantic alignment comparator (R6 vs R15/SOMA reference).

    Compares normalized velocity energy curves, beat timing alignment, and primary strike
    height/direction WITHOUT ever penalizing R6 for exaggerating poses beyond R15.
    """
    base_root = root or ROOT
    r6_flags, r6_repairs, _ = _validate_clip_inputs(r6_clip, rig=rig_r6, root=base_root)
    ref_for_val = ref_clip
    if (
        isinstance(ref_clip, dict)
        and rig_ref is None
        and "rig" not in ref_clip
        and isinstance(ref_clip.get("joints"), dict)
        and "LowerTorso" in ref_clip["joints"]
        and "Torso" not in ref_clip["joints"]
    ):
        ref_for_val = {**ref_clip, "rig": "R15"}
    ref_flags, ref_repairs, _ = _validate_clip_inputs(ref_for_val, rig=rig_ref, root=base_root)

    def _invalid_cmp(flags_r6: list[str], flags_ref: list[str], msg: str) -> dict[str, Any]:
        all_flags = list(dict.fromkeys([*flags_r6, *flags_ref]))
        return {
            "score": 0.0,
            "status": "fail",
            "valid": False,
            "flags": all_flags,
            "r6_flags": flags_r6,
            "ref_flags": flags_ref,
            "error": msg,
            "reference_name": ref_clip.get("name", "reference") if isinstance(ref_clip, dict) else "reference",
            "reference_rig": ref_clip.get("rig", "R15") if isinstance(ref_clip, dict) else "R15",
            "energy_correlation": 0.0,
            "peak_phase_r6": 0.0,
            "peak_phase_ref": 0.0,
            "beat_phase_delta": 1.0,
            "tempo_ratio": 0.0,
        }

    if r6_flags or ref_flags:
        err_msgs = [r["fix"] for r in [*r6_repairs, *ref_repairs] if r.get("fix")]
        return _invalid_cmp(r6_flags, ref_flags, "; ".join(err_msgs) if err_msgs else "invalid clip input")

    eff_r6_name, _ = _resolve_clip_rig_name(r6_clip, rig=rig_r6, root=base_root)
    eff_ref_name, _ = _resolve_clip_rig_name(ref_for_val, rig=rig_ref, root=base_root)
    r_r6 = rig_r6 or _load_rig(eff_r6_name or "R6", root=base_root)
    r_ref = rig_ref or _load_rig(eff_ref_name or "R15", root=base_root)
    r6_eval = r6_clip if r6_clip.get("rig") == r_r6["rig"] else {**r6_clip, "rig": r_r6["rig"]}
    ref_eval = ref_for_val if ref_for_val.get("rig") == r_ref["rig"] else {**ref_for_val, "rig": r_ref["rig"]}
    f_r6 = C.world_frames(r6_eval, r_r6)
    f_ref = C.world_frames(ref_eval, r_ref)
    if len(f_r6) < 2 or len(f_ref) < 2:
        return _invalid_cmp(
            ["TOO_SHORT"] if len(f_r6) < 2 else [],
            ["TOO_SHORT"] if len(f_ref) < 2 else [],
            "provide >= 2 animation frames for both clips",
        )
    _, sp_r6 = _detect_key_indices(r6_eval, f_r6)
    _, sp_ref = _detect_key_indices(ref_eval, f_ref)

    grid = np.linspace(0.0, 1.0, 32)
    e_r6 = np.interp(grid, np.linspace(0.0, 1.0, len(sp_r6)), sp_r6)
    e_ref = np.interp(grid, np.linspace(0.0, 1.0, len(sp_ref)), sp_ref)
    e_r6_n = e_r6 / max(float(e_r6.max()), 1e-6)
    e_ref_n = e_ref / max(float(e_ref.max()), 1e-6)

    if float(np.std(e_r6_n)) > 1e-6 and float(np.std(e_ref_n)) > 1e-6:
        energy_corr = float(np.corrcoef(e_r6_n, e_ref_n)[0, 1])
    else:
        energy_corr = 0.0

    pk_r6 = float(np.argmax(e_r6_n)) / 31.0
    pk_ref = float(np.argmax(e_ref_n)) / 31.0
    beat_phase_delta = abs(pk_r6 - pk_ref)

    dur_r6 = float(r6_clip["times"][-1]) if len(r6_clip.get("times") or []) > 1 else 1.0
    dur_ref = float(ref_clip["times"][-1]) if len(ref_clip.get("times") or []) > 1 else 1.0
    tempo_ratio = dur_r6 / max(dur_ref, 1e-4)

    align_score = 100.0 * (
        0.45 * _clamp01((energy_corr + 0.1) / 0.85)
        + 0.35 * _clamp01(1.0 - beat_phase_delta / 0.35)
        + 0.20 * _clamp01(1.0 - abs(tempo_ratio - 1.0) / 0.65)
    )
    return {
        "score": round(align_score, 2),
        "reference_name": ref_clip.get("name", "reference"),
        "reference_rig": ref_clip.get("rig", "R15"),
        "energy_correlation": round(energy_corr, 3),
        "peak_phase_r6": round(pk_r6, 3),
        "peak_phase_ref": round(pk_ref, 3),
        "beat_phase_delta": round(beat_phase_delta, 3),
        "tempo_ratio": round(tempo_ratio, 3),
    }


def _build_repairs(
    flags: list[str],
    sil: dict[str, Any],
    pose: dict[str, Any],
    dyn: dict[str, Any],
    voc: dict[str, Any],
    hyg: dict[str, Any],
) -> list[dict[str, str]]:
    """Generate structured, deterministic per-beat repair hints for closed-loop Action Director."""
    repairs: list[dict[str, str]] = []
    flag_set = {f.split("(")[0] for f in flags}
    if "BLOB_SILHOUETTE" in flag_set or sil["peak_concavity"] < 0.20:
        repairs.append({
            "flag": "BLOB_SILHOUETTE",
            "severity": "high",
            "beat": "impact",
            "fix": "widen arm counterbalance & extend striking limb clearly outside torso negative space",
        })
    if "CRAMPED_SILHOUETTE" in flag_set:
        repairs.append({
            "flag": "CRAMPED_SILHOUETTE",
            "severity": "high",
            "beat": "windup_and_impact",
            "fix": "push hand targets further from torso and open torso yaw toward gameplay cameras",
        })
    if "LOW_LINE_OF_ACTION" in flag_set:
        repairs.append({
            "flag": "LOW_LINE_OF_ACTION",
            "severity": "medium",
            "beat": "anticipation_and_impact",
            "fix": "increase anticipation lean-back / tilt counterbalance and lunge lean-in on strike",
        })
    if "WEAK_KICK" in flag_set:
        repairs.append({
            "flag": "WEAK_KICK",
            "severity": "high",
            "beat": "impact",
            "fix": "raise kicking foot apex >= 2.8 studs above floor and increase torso away-tilt counterbalance",
        })
    if "STATIC_FEET" in flag_set:
        repairs.append({
            "flag": "STATIC_FEET",
            "severity": "high",
            "beat": "step_plant",
            "fix": "add dynamic single-foot forward lunge step landing 2 frames before impact and rear foot pivot",
        })
    if "F0_VELOCITY_SPIKE" in flag_set:
        repairs.append({
            "flag": "F0_VELOCITY_SPIKE",
            "severity": "medium",
            "beat": "start",
            "fix": "change frame-0 ease from cubic_out to cubic_inout so clip accelerates smoothly from rest",
        })
    if "WINDUP_VELOCITY_SPIKE" in flag_set:
        repairs.append({
            "flag": "WINDUP_VELOCITY_SPIKE",
            "severity": "high",
            "beat": "windup_to_strike",
            "fix": "replace abrupt mid-windup cubic_out/short coils with smooth acceleration so peak velocity lands on Hit",
        })
    if "LEG_SELF_CLIP" in flag_set:
        repairs.append({
            "flag": "LEG_SELF_CLIP",
            "severity": "high",
            "beat": "stride",
            "fix": "enforce >= 0.48 stud lateral foot separation from torso midline so R6 legs never cross-clip",
        })
    if "TORSO_LIMB_CLIP" in flag_set:
        repairs.append({
            "flag": "TORSO_LIMB_CLIP",
            "severity": "high",
            "beat": "stride_and_swing",
            "fix": "limit leg swing lift/forward slide so upper leg shafts stay hinged below the torso instead of stabbing through it",
        })
    if "ARM_SPLAY" in flag_set:
        repairs.append({
            "flag": "ARM_SPLAY",
            "severity": "medium",
            "beat": "arm_pump",
            "fix": "build locomotion arm pitch in the world sagittal plane and cap roll <= 6 deg to eliminate chicken-wing splay",
        })
    if "HIP_HINGE_GAP" in flag_set:
        repairs.append({
            "flag": "HIP_HINGE_GAP",
            "severity": "high",
            "beat": "stride",
            "fix": "keep leg top-center hinged tightly at the Torso hip socket (<= 0.35 stud offset)",
        })
    if "ARM_ONLY_SWING" in flag_set:
        repairs.append({
            "flag": "ARM_ONLY_SWING",
            "severity": "high",
            "beat": "windup_and_impact",
            "fix": "amplify torso yaw coil (+40 deg windup to -45 deg follow-through) driving the strike",
        })
    if "UNIFORM_TIMING" in flag_set:
        repairs.append({
            "flag": "UNIFORM_TIMING",
            "severity": "medium",
            "beat": "active_snap",
            "fix": "compress active strike to 2-4 frames with quint_in/quart_in ease and 3-frame hitstop hold",
        })
    if "NO_GROUND_CONTACT" in flag_set or "FLOATING_RECOVERY" in flag_set:
        repairs.append({
            "flag": "NO_GROUND_CONTACT",
            "severity": "high",
            "beat": "entry_and_recovery",
            "fix": "ground entry and recovery soles at floor level (y <= ground + 0.06) instead of hovering midair",
        })
    if "HOVER_INVERSION" in flag_set or "UNTUCKED_ROLL" in flag_set:
        repairs.append({
            "flag": "HOVER_INVERSION",
            "severity": "high",
            "beat": "mid_roll",
            "fix": "drop Torso y during shoulder roll (mean <= -1.35 st) and tuck arms/legs inward via Motor6D slides",
        })
    if "FACING_DRIFT" in flag_set:
        repairs.append({
            "flag": "FACING_DRIFT",
            "severity": "high",
            "beat": "entry_and_exit",
            "fix": "align character root/Torso entry and exit heading along -Z within 15 deg",
        })
    if "DEAD_TAIL" in flag_set:
        repairs.append({
            "flag": "DEAD_TAIL",
            "severity": "high",
            "beat": "recovery_tail",
            "fix": "trim frozen/sluggish trailing frames where SO(3) joint motion and linear travel stall",
        })
    if "FROZEN_POSE" in flag_set:
        repairs.append({
            "flag": "FROZEN_POSE",
            "severity": "high",
            "beat": "full_clip",
            "fix": "add breathing, weight shift, and expressive limb motion instead of a completely frozen statue pose",
        })
    if "INVALID_SLIDES" in flag_set or "SLIDE_FAULT" in flag_set:
        repairs.append({
            "flag": "INVALID_SLIDES" if "INVALID_SLIDES" in flag_set else "SLIDE_FAULT",
            "severity": "high",
            "beat": "feet",
            "fix": "fix or remove invalid/stale clip['slides'] declarations so foot modes match actual floor contact",
        })
    return repairs


def _invalid_score_report(
    name: Any,
    rig_name: Any,
    cat: str,
    n_frames: int,
    flags: list[str],
    repairs: list[dict[str, str]],
) -> dict[str, Any]:
    axes_zero = {
        "silhouette": 0.0,
        "pose_craft": 0.0,
        "r6_vocabulary": 0.0,
        "dynamics": 0.0,
        "footwork": 0.0,
        "hygiene": 0.0,
    }
    return {
        "schema": 2,
        "name": name,
        "rig": rig_name,
        "category": cat,
        "frames": n_frames,
        "overall": 0.0,
        "gate": "FAIL",
        "flags": list(flags),
        "repairs": list(repairs),
        "axes": axes_zero,
        "diagnostics": {
            "raw_hip_gap": 0.0,
            "outward_hip_gap": 0.0,
            "upright_hip_gap": 0.0,
            "raw_arm_detach": 0.0,
            "outward_arm_detach": 0.0,
            "sole_coverage": {"right": 0, "left": 0, "any": 0, "both": 0, "entry_y": 0.0, "exit_y": 0.0},
            "dead_tail_ratio": 0.0,
            "leg_splay_deg": 0.0,
            "inv_leg_splay_deg": 0.0,
            "facing_drift_deg": {"entry": 0.0, "exit": 0.0, "max": 0.0},
            "mid_roll_torso_y": 0.0,
            "min_torso_y": 0.0,
            "max_torso_y": 0.0,
            "torso_so3_peak_deg_s": 0.0,
            "active_motion_share": 0.0,
        },
        "silhouette": {"score": 0.0},
        "pose_craft": {"score": 0.0},
        "r6_vocabulary": {"score": 0.0, "category": cat},
        "dynamics": {"score": 0.0},
        "footwork": {"score": 0.0},
        "hygiene": {"score": 0.0, "flags": list(flags)},
        "key_frames": [],
    }


def _resolve_clip_rig_name(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    root: str | None = None,
) -> tuple[str | None, str | None]:
    """Resolve rig name from clip/rig arg, returning (rig_name, error_msg)."""
    if "rig" in clip:
        raw_rig = clip["rig"]
        if raw_rig is None or not isinstance(raw_rig, str):
            return None, f"'rig' must be a valid rig string such as 'R6' or 'R15' (got {raw_rig!r})"
        eff = raw_rig.strip()
        if not eff:
            eff = str(rig.get("rig") or "R6") if isinstance(rig, dict) else "R6"
    else:
        eff = str(rig.get("rig") or "R6") if isinstance(rig, dict) else "R6"

    if isinstance(rig, dict):
        rig_id = str(rig.get("rig") or "").strip()
        if eff.upper() != rig_id.upper():
            return None, f"clip rig {eff!r} does not match provided rig {rig_id!r}"
        return rig_id or eff, None

    if not re.fullmatch(r"[A-Za-z0-9_-]+", eff):
        return None, f"unknown or invalid rig name {eff!r}"
    base = root or ROOT
    if not (os.path.isfile(C.rig_path(eff, base)) or os.path.isfile(C.rig_path(eff, ROOT))):
        return None, f"unknown or missing rig {eff!r}"
    return eff, None


def _validate_clip_inputs(
    clip: Any,
    rig: dict[str, Any] | None = None,
    root: str | None = None,
) -> tuple[list[str], list[dict[str, str]], int]:
    """Validate structural, numeric, and finite-value invariants before world FK or metrics."""
    flags: list[str] = []
    repairs: list[dict[str, str]] = []

    def _add(flag: str, fix: str) -> None:
        if flag not in flags:
            flags.append(flag)
            repairs.append({"flag": flag, "severity": "high", "beat": "full_clip", "fix": fix})

    if not isinstance(clip, dict):
        _add("INVALID_CLIP", "provide a valid animation clip dict")
        return flags, repairs, 0

    eff_rig_name, rig_err = _resolve_clip_rig_name(clip, rig=rig, root=root)
    if rig_err is not None:
        _add("INVALID_RIG", rig_err)

    joints = clip.get("joints")
    if not isinstance(joints, dict) or len(joints) == 0:
        _add("INVALID_JOINTS", "provide a non-empty 'joints' dict with frame tracks")
    elif eff_rig_name is not None:
        req_joints: tuple[str, ...] = ()
        if eff_rig_name.upper() == "R6":
            req_joints = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
        elif eff_rig_name.upper() == "R15":
            req_joints = (
                "LowerTorso",
                "UpperTorso",
                "Head",
                "RightUpperArm",
                "LeftUpperArm",
                "RightUpperLeg",
                "LeftUpperLeg",
            )
        missing_j = [jn for jn in req_joints if jn not in joints]
        if missing_j:
            _add("INVALID_JOINTS", f"missing required {eff_rig_name.upper()} joint(s): {', '.join(missing_j)}")

    if "locomotion" in clip and clip["locomotion"] is not None:
        loco = clip["locomotion"]
        if not isinstance(loco, dict):
            _add("INVALID_LOCOMOTION", "'locomotion' must be a dict when present")
        else:
            if "speed" in loco and loco["speed"] is not None:
                sp_v = loco["speed"]
                if (
                    isinstance(sp_v, (bool, np.bool_))
                    or not isinstance(sp_v, (int, float, np.integer, np.floating))
                    or not math.isfinite(float(sp_v))
                    or float(sp_v) < 0.0
                ):
                    _add("INVALID_LOCOMOTION", "'locomotion.speed' must be a finite non-negative numeric value")
            if "direction" in loco and loco["direction"] is not None:
                dv = loco["direction"]
                if (
                    not isinstance(dv, (list, tuple))
                    or len(dv) != 3
                    or any(
                        isinstance(c, (bool, np.bool_))
                        or not isinstance(c, (int, float, np.integer, np.floating))
                        or not math.isfinite(float(c))
                        for c in dv
                    )
                ):
                    _add("INVALID_LOCOMOTION", "'locomotion.direction' must be a 3-element finite numeric vector")

    if "gate" in clip and clip["gate"] is not None:
        g_v = clip["gate"]
        if not isinstance(g_v, dict):
            _add("INVALID_CLIP", "'gate' must be a dict when present")
        else:
            for gk, gv in g_v.items():
                if (
                    not isinstance(gk, str)
                    or isinstance(gv, (bool, np.bool_))
                    or not isinstance(gv, (int, float, np.integer, np.floating))
                    or not math.isfinite(float(gv))
                ):
                    _add("INVALID_CLIP", f"'gate[{gk!r}]' must be a finite numeric value (not bool)")
                    break

    times = clip.get("times")
    n_times = 0
    times_valid = True
    if not isinstance(times, list):
        times_valid = False
        _add("INVALID_TIMES", "provide 'times' as a list of >= 2 strictly increasing finite non-negative timestamps")
    else:
        n_times = len(times)
        parsed_times: list[float] = []
        for tv in times:
            if isinstance(tv, (bool, np.bool_)) or not isinstance(tv, (int, float, np.integer, np.floating)):
                times_valid = False
                _add("INVALID_TIMES", "all 'times' entries must be finite non-negative numbers (not bool)")
                break
            tf = float(tv)
            if not math.isfinite(tf) or tf < 0.0:
                times_valid = False
                _add("INVALID_TIMES", "all 'times' entries must be finite and >= 0.0")
                break
            if parsed_times and tf <= parsed_times[-1]:
                times_valid = False
                _add("INVALID_TIMES", "'times' must be strictly increasing")
                break
            parsed_times.append(tf)
        if times_valid and n_times < 2:
            _add("TOO_SHORT", "provide >= 2 animation frames")

    if "sword" in clip and clip["sword"] is not None:
        sw_v = clip["sword"]
        if not isinstance(sw_v, dict):
            _add("INVALID_SWORD", "'sword' must be a dict when present")
        else:
            for sw_k in ("tip", "grip_path", "edge"):
                if sw_k in sw_v and sw_v[sw_k] is not None:
                    sw_tr = sw_v[sw_k]
                    if not isinstance(sw_tr, (list, tuple)) or (times_valid and n_times >= 2 and len(sw_tr) != n_times):
                        _add("INVALID_SWORD", f"'sword.{sw_k}' must be a list of length {n_times}")
                        break
                    bad_pt = False
                    for pt in sw_tr:
                        if pt is None:
                            continue
                        if not isinstance(pt, (list, tuple)) or len(pt) != 3:
                            bad_pt = True
                            break
                        if any(
                            isinstance(c, (bool, np.bool_))
                            or not isinstance(c, (int, float, np.integer, np.floating))
                            or not math.isfinite(float(c))
                            for c in pt
                        ):
                            bad_pt = True
                            break
                    if bad_pt:
                        _add("INVALID_SWORD", f"'sword.{sw_k}' entries must be 3-element finite numeric vectors")
                        break

    if "fps" in clip and clip["fps"] is not None:
        fps_v = clip["fps"]
        if (
            isinstance(fps_v, (bool, np.bool_))
            or not isinstance(fps_v, (int, float, np.integer, np.floating))
            or not math.isfinite(float(fps_v))
            or float(fps_v) <= 0.0
            or float(fps_v) > 10000.0
        ):
            _add("INVALID_FPS", "'fps' must be a finite numeric value in (0, 10000]")

    if "events" in clip and clip["events"] is not None:
        evs = clip["events"]
        if not isinstance(evs, list):
            _add("INVALID_EVENTS", "'events' must be a list of dicts when present")
        else:
            for ev in evs:
                if not isinstance(ev, dict):
                    _add("INVALID_EVENTS", "each event in 'events' must be a dict")
                    break
                tv = ev.get("t")
                if (
                    isinstance(tv, (bool, np.bool_))
                    or not isinstance(tv, (int, float, np.integer, np.floating))
                    or not math.isfinite(float(tv))
                    or float(tv) < 0.0
                ):
                    _add("INVALID_EVENTS", "each event must have a finite non-negative numeric 't' timestamp")
                    break
                if "by" in ev and ev["by"] is not None and not isinstance(ev["by"], str):
                    _add("INVALID_EVENTS", "each event 'by' field must be a string when present")
                    break

    if "stepped" in clip and clip["stepped"] is not None:
        stp = clip["stepped"]
        if not isinstance(stp, list):
            _add("INVALID_STEPPED", "'stepped' must be a list of [t0, t1, on] windows when present")
        else:
            fps_raw = clip.get("fps")
            eff_fps_for_step = (
                float(fps_raw)
                if (
                    not isinstance(fps_raw, (bool, np.bool_))
                    and isinstance(fps_raw, (int, float, np.integer, np.floating))
                    and math.isfinite(float(fps_raw))
                    and 0.0 < float(fps_raw) <= 10000.0
                )
                else 30.0
            )
            max_step_span = max(n_times * 4, 100000)
            for item in stp:
                if not isinstance(item, (list, tuple)) or len(item) != 3:
                    _add("INVALID_STEPPED", "each stepped entry must be a 3-item [t0, t1, on] sequence")
                    break
                if any(
                    isinstance(v, (bool, np.bool_))
                    or not isinstance(v, (int, float, np.integer, np.floating))
                    or not math.isfinite(float(v))
                    for v in item
                ):
                    _add("INVALID_STEPPED", "stepped windows must contain finite numeric values")
                    break
                t0, t1, on = float(item[0]), float(item[1]), float(item[2])
                if t0 < 0.0 or t1 < t0 or int(on) < 1:
                    _add("INVALID_STEPPED", "stepped windows require 0 <= t0 <= t1 and stride >= 1")
                    break
                p0, p1 = t0 * eff_fps_for_step, t1 * eff_fps_for_step
                if not (math.isfinite(p0) and math.isfinite(p1)) or (int(round(p1)) - int(round(p0))) > max_step_span:
                    _add("INVALID_STEPPED", "stepped window frame span is non-finite or exceeds safe bounds")
                    break

    if isinstance(joints, dict) and len(joints) > 0:
        for jdata in joints.values():
            if not isinstance(jdata, dict) or not isinstance(jdata.get("frames"), list):
                _add("INVALID_FRAMES", "every joint in 'joints' must be a dict with a 'frames' list")
                break
            fr_list = jdata["frames"]
            if times_valid and n_times >= 2 and len(fr_list) != n_times:
                _add("INVALID_FRAMES", "every joint frame list must match len(times)")
                break
            bad_fr = False
            for fr in fr_list:
                if not isinstance(fr, (list, tuple)) or len(fr) < 7:
                    bad_fr = True
                    break
                vals: list[float] = []
                for v in fr:
                    if isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, float, np.integer, np.floating)):
                        bad_fr = True
                        break
                    vf = float(v)
                    if not math.isfinite(vf):
                        bad_fr = True
                        break
                    vals.append(vf)
                if bad_fr or sum(vals[k] * vals[k] for k in range(4)) <= 1e-12:
                    bad_fr = True
                    break
            if bad_fr:
                _add("INVALID_FRAMES", "every joint frame must have >= 7 finite numbers and non-zero quaternion")
                break

    if "root" in clip and clip["root"] is not None:
        rt = clip["root"]
        if not isinstance(rt, list) or (times_valid and n_times >= 2 and len(rt) != n_times):
            _add("INVALID_ROOT", "'root' must be a list matching len(times) when present")
        else:
            for fr in rt:
                if not isinstance(fr, (list, tuple)) or len(fr) < 7:
                    _add("INVALID_ROOT", "every root frame must have >= 7 finite numbers and non-zero quaternion")
                    break
                bad_rt = False
                vals_r: list[float] = []
                for v in fr:
                    if isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, float, np.integer, np.floating)):
                        bad_rt = True
                        break
                    vf = float(v)
                    if not math.isfinite(vf):
                        bad_rt = True
                        break
                    vals_r.append(vf)
                if bad_rt or sum(vals_r[k] * vals_r[k] for k in range(4)) <= 1e-12:
                    _add("INVALID_ROOT", "every root frame must have >= 7 finite numbers and non-zero quaternion")
                    break

    return flags, repairs, n_times


def score_clip(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    ref_clip: dict[str, Any] | None = None,
    root: str | None = None,
    category: str | None = None,
    clip_name: str | None = None,
) -> dict[str, Any]:
    """Multi-modal Pro-R6 vision scoring across Silhouette, Pose Craft, R6 Vocab, Dynamics, Footwork, Hygiene."""
    if category is not None:
        key_cat = str(category).strip().lower().replace("-", "_").replace(" ", "_")
        if key_cat not in _CATEGORY_ALIASES:
            raise ValueError(f"Unknown anim_vision category: {category!r}")
        cat_early = _CATEGORY_ALIASES[key_cat]
    elif isinstance(clip, dict):
        cat_early = _normalize_category(None, clip, clip_name=clip_name, frames=None)
    else:
        cat_early = "combat"

    invalid_flags, invalid_repairs, n_times = _validate_clip_inputs(clip, rig=rig, root=root)
    if invalid_flags:
        return _invalid_score_report(
            name=clip_name or (clip.get("name", "clip") if isinstance(clip, dict) else "clip"),
            rig_name=(clip.get("rig", "R6") if isinstance(clip, dict) else "R6"),
            cat=cat_early,
            n_frames=n_times,
            flags=invalid_flags,
            repairs=invalid_repairs,
        )

    eff_rig_name, _ = _resolve_clip_rig_name(clip, rig=rig, root=root)
    rig_obj = rig or _load_rig(eff_rig_name or "R6", root=root)
    clip_eval = clip if clip.get("rig") == rig_obj["rig"] else {**clip, "rig": rig_obj["rig"]}
    calib = _load_calibration(root)
    frames = C.world_frames(clip_eval, rig_obj)
    cat = _normalize_category(category, clip_eval, clip_name=clip_name, frames=frames)
    if len(frames) < 2:
        return _invalid_score_report(
            name=clip_name or clip_eval.get("name", "clip"),
            rig_name=rig_obj["rig"],
            cat=cat,
            n_frames=len(frames),
            flags=["TOO_SHORT"],
            repairs=[{"flag": "TOO_SHORT", "severity": "high", "beat": "full_clip", "fix": "provide >= 2 animation frames"}],
        )
    key_idxs, sp_full = _detect_key_indices(clip_eval, frames)
    diag = _compute_diagnostics(clip_eval, rig_obj, frames)

    sil = _silhouette_score(clip_eval, rig_obj, frames, key_idxs)
    if cat == "idle_emote":
        # Balanced standing silhouette floor for idles/emotes without combat blob bias
        sil["score"] = round(max(float(sil["score"]), 72.0 * (0.5 + 0.5 * _clamp01(sil["best_arm_clear"] / 0.35))), 2)
    pose = _pose_craft_score(clip_eval, rig_obj, frames, key_idxs, cat=cat, diag=diag)
    voc = _r6_vocabulary_score(clip_eval, rig_obj, frames, calib, cat_override=cat)
    dyn, footwork = _dynamics_and_footwork_score(clip_eval, rig_obj, frames, sp_full, cat=cat, diag=diag)
    hyg = _hygiene_score(clip_eval, rig_obj, frames, sp_full, cat=cat, diag=diag)

    flags = list(hyg["flags"])
    is_loco = (cat == "locomotion")
    is_acro_roll = (cat == "acrobatic") and (
        float(diag.get("min_up_y", 1.0)) < 0.35
        or _has_floor_roll_kw(str(clip_eval.get("name", "")).lower())
        or "flip" in str(clip_eval.get("name", "")).lower()
    )

    if cat == "combat":
        if dyn["max_foot_travel"] < 0.10 and dyn["max_foot_pivot_deg"] < 8.0:
            flags.append("STATIC_FEET")
        if ("kick" in str(clip.get("name", "")).lower()) and dyn["kick_height_above_floor"] < 2.2:
            flags.append("WEAK_KICK")
        if sil["best_arm_clear"] < 0.25:
            flags.append("CRAMPED_SILHOUETTE")
        if sil["strike_peak_concavity"] < 0.175:
            flags.append("BLOB_SILHOUETTE")
        if sil["beat_contrast_iou"] < 0.16:
            flags.append("LOW_BEAT_CONTRAST")
        if pose["max_line_of_action_deg"] < 12.0 and max(pose["torso_pitch_range_deg"], pose["torso_roll_range_deg"]) < 18.0:
            flags.append("LOW_LINE_OF_ACTION")
        if dyn["torso_yaw_range_deg"] < 22.0:
            flags.append("ARM_ONLY_SWING")
        if dyn["vel_contrast"] < 1.8:
            flags.append("UNIFORM_TIMING")
    elif cat == "acrobatic":
        if sil["peak_concavity"] < 0.12:
            flags.append("BLOB_SILHOUETTE")
        if not is_acro_roll:
            if dyn["max_foot_travel"] < 0.10 and dyn["max_foot_pivot_deg"] < 8.0:
                flags.append("STATIC_FEET")
            if sil["best_arm_clear"] < 0.22:
                flags.append("CRAMPED_SILHOUETTE")
    elif is_loco:
        if sil["peak_concavity"] < 0.14:
            flags.append("BLOB_SILHOUETTE")

    # Weighted 6-axis Pro-R6 overall score
    if cat == "idle_emote":
        overall = (
            0.16 * sil["score"]
            + 0.22 * pose["score"]
            + 0.18 * voc["score"]
            + 0.14 * dyn["score"]
            + 0.12 * footwork["score"]
            + 0.18 * hyg["score"]
        )
    else:
        overall = (
            0.24 * sil["score"]
            + 0.14 * pose["score"]
            + 0.16 * voc["score"]
            + 0.18 * dyn["score"]
            + 0.10 * footwork["score"]
            + 0.18 * hyg["score"]
        )

    severe = {
        "STATIC_FEET",
        "WEAK_KICK",
        "CRAMPED_SILHOUETTE",
        "BLOB_SILHOUETTE",
        "LEG_SELF_CLIP",
        "TORSO_LIMB_CLIP",
        "ARM_SPLAY",
        "HIP_HINGE_GAP",
        "WINDUP_VELOCITY_SPIKE",
        "SOCKET_DETACH",
        "FLOATING_RECOVERY",
        "HOVER_INVERSION",
        "LEG_SPLAY_INVERSION",
        "FACING_DRIFT",
        "DEAD_TAIL",
        "UNTUCKED_ROLL",
        "FROZEN_POSE",
    }
    if any(f.split("(")[0] in severe for f in flags):
        overall = min(overall, 66.0)

    # Hard-FAIL conditions (< 54.0)
    flag_heads = {f.split("(")[0] for f in flags}
    sole_sc = diag["sole_coverage"]
    ground = float(diag["ground_y"])
    is_lib_import = _is_library_import(clip)
    hard_fail_count = 0
    if "NO_GROUND_CONTACT" in flag_heads:
        hard_fail_count += 1
    if "FROZEN_POSE" in flag_heads:
        hard_fail_count += 1
    if any(f in flag_heads for f in ("INVALID_SWORD", "STATIC_STRIKER", "METRICS_ERROR", "INVALID_SLIDES", "SLIDE_FAULT")):
        hard_fail_count += 1
    if hyg.get("max_arm_detach_studs", 0.0) > 0.75:
        hard_fail_count += 1
    if cat not in ("locomotion", "idle_emote") and hyg.get("p75_arm_splay", 0.0) > 0.80:
        hard_fail_count += 1
    air_phase = _air_phase_kind(clip_eval)
    if cat == "acrobatic":
        need_grounded_entry = air_phase not in ("fall", "land")
        need_grounded_exit = air_phase not in ("fall", "jump")
        bad_float_end = (
            (need_grounded_entry and float(sole_sc["entry_y"]) > ground + 0.25)
            or (need_grounded_exit and float(sole_sc["exit_y"]) > ground + 0.25)
        )
        if "FLOATING_RECOVERY" in flag_heads and (bad_float_end or int(sole_sc["any"]) == 0):
            hard_fail_count += 1
        if "HOVER_INVERSION" in flag_heads and float(diag["mid_roll_torso_y"]) > -1.25:
            hard_fail_count += 1
        if "FACING_DRIFT" in flag_heads and float(diag["facing_drift_deg"]["max"]) > 40.0:
            hard_fail_count += 1
        if not is_lib_import and float(diag["upright_hip_gap"]) > 0.70:
            hard_fail_count += 1
    eff_dead_tail = (
        float(diag.get("freeze_tail_ratio", 0.0))
        if (cat == "acrobatic" and air_phase in ("jump", "land"))
        else float(diag["dead_tail_ratio"])
    )
    dead_tail_hard_bar = 0.35 if (cat == "acrobatic" and air_phase in ("jump", "land")) else 0.25
    if cat in ("acrobatic", "locomotion") and "DEAD_TAIL" in flag_heads and (
        eff_dead_tail > dead_tail_hard_bar
        or (air_phase not in ("jump", "fall") and eff_dead_tail > 0.22 and float(sole_sc["exit_y"]) > ground + 0.15)
    ):
        hard_fail_count += 1
    if hard_fail_count >= 3:
        overall = min(overall, 42.0)
    elif hard_fail_count >= 1:
        overall = min(overall, 52.0)

    gate = "PASS" if overall >= 72.0 and not flags else ("WARN" if overall >= 54.0 else "FAIL")
    repairs = _build_repairs(flags, sil, pose, dyn, voc, hyg)

    diag_out = {k: v for k, v in diag.items() if not k.startswith("_")}
    axes = {
        "silhouette": sil["score"],
        "pose_craft": pose["score"],
        "r6_vocabulary": voc["score"],
        "dynamics": dyn["score"],
        "footwork": footwork["score"],
        "hygiene": hyg["score"],
    }

    report: dict[str, Any] = {
        "schema": 2,
        "name": clip_name or clip_eval.get("name", "clip"),
        "rig": rig_obj["rig"],
        "category": cat,
        "frames": len(frames),
        "overall": round(overall, 2),
        "gate": gate,
        "flags": flags,
        "repairs": repairs,
        "axes": axes,
        "diagnostics": diag_out,
        "silhouette": sil,
        "pose_craft": pose,
        "r6_vocabulary": voc,
        "dynamics": dyn,
        "footwork": footwork,
        "hygiene": hyg,
        "key_frames": key_idxs,
    }
    if ref_clip is not None:
        ref_align = compare_to_reference(clip_eval, ref_clip, rig_r6=rig_obj, root=root)
        report["reference_alignment"] = ref_align
        if ref_align.get("status") == "fail":
            for rf in ref_align.get("ref_flags") or ref_align.get("flags") or ["INVALID_REFERENCE"]:
                if rf not in report["flags"]:
                    report["flags"].append(rf)
            if "INVALID_REFERENCE" not in report["flags"]:
                report["flags"].append("INVALID_REFERENCE")
            report["repairs"].append({
                "flag": "INVALID_REFERENCE",
                "severity": "high",
                "beat": "full_clip",
                "fix": str(ref_align.get("error") or "provide a valid reference clip"),
            })
            report["overall"] = 0.0
            report["gate"] = "FAIL"
    return report


def compare_clips(
    clip_a: dict[str, Any],
    clip_b: dict[str, Any],
    rig: dict[str, Any] | None = None,
    root: str | None = None,
) -> dict[str, Any]:
    """Multi-modal head-to-head comparison between two clips across all 6 Pro-R6 vision axes."""
    rep_a = score_clip(clip_a, rig=rig, root=root)
    rep_b = score_clip(clip_b, rig=rig, root=root)
    axes = ("silhouette", "pose_craft", "r6_vocabulary", "dynamics", "footwork", "hygiene")
    deltas = {ax: round(float(rep_a[ax]["score"]) - float(rep_b[ax]["score"]), 2) for ax in axes}
    overall_delta = round(float(rep_a["overall"]) - float(rep_b["overall"]), 2)
    winner = rep_a["name"] if overall_delta > 0.5 else (rep_b["name"] if overall_delta < -0.5 else "TIE")
    align = compare_to_reference(clip_a, clip_b, rig_r6=rig, rig_ref=rig, root=root)
    res: dict[str, Any] = {
        "schema": 2,
        "winner": winner,
        "overall_delta": overall_delta,
        "axis_deltas": deltas,
        "a": rep_a,
        "b": rep_b,
        "alignment": align,
    }
    if align.get("status") == "fail":
        res["status"] = "fail"
        res["error"] = align.get("error")
    return res


def render_vision_sheet(
    clip: dict[str, Any],
    report: dict[str, Any],
    out_png: str,
    rig: dict[str, Any] | None = None,
    root: str | None = None,
) -> str:
    """Render a multi-modal Pro-R6 Vision Sheet: Part-ID silhouettes + convex hull + motion trails + curves + radar bars."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rig_obj = rig or _load_rig(clip.get("rig", "R6"), root=root)
    frames = C.world_frames(clip, rig_obj)
    key_idxs = report.get("key_frames") or [0]
    _, sp_full = _detect_key_indices(clip, frames)
    n = len(frames)

    cams = SG.GAMEPLAY_CAMERAS
    ncols = max(1, len(key_idxs))
    nrows = len(cams) + 1
    fig = plt.figure(figsize=(2.35 * ncols, 2.05 * len(cams) + 2.65), facecolor="#111318")
    gs = fig.add_gridspec(nrows, ncols, height_ratios=[1.0] * len(cams) + [1.05], hspace=0.26, wspace=0.08)

    grid = 112
    for r_idx, cam in enumerate(cams):
        for c_idx, fi in enumerate(key_idxs):
            ax = fig.add_subplot(gs[r_idx, c_idx], facecolor="#f4f6fa")
            seg = SG._sword_world_segment(clip, fi)
            pid, full, _, _, _ = render_part_id_masks(rig_obj, frames[fi], cam, seg, grid_size=grid)
            img = PART_COLORS[pid[::-1]].astype(float)

            # Overlay subtle 2-frame motion trail ghosts behind current pose so AI/human sees arc & speed
            for lag, alpha in ((4, 0.16), (2, 0.28)):
                gi = fi - lag
                if gi >= 0:
                    g_seg = SG._sword_world_segment(clip, gi)
                    _, g_full, _, _, _ = render_part_id_masks(rig_obj, frames[gi], cam, g_seg, grid_size=grid)
                    ghost = g_full[::-1] & (~full[::-1])
                    img[ghost] = (1.0 - alpha) * img[ghost] + alpha * np.array([70.0, 190.0, 210.0])

            ax.imshow(np.clip(img, 0, 255).astype(np.uint8))

            # Draw convex hull outline to visualize silhouette negative space vs blob
            sol, hull = _mask_solidity_and_hull(full[::-1])
            if len(hull) >= 3:
                hx = np.r_[hull[:, 0], hull[0, 0]]
                hy = np.r_[hull[:, 1], hull[0, 1]]
                ax.plot(hx, hy, color="#ff6b6b" if (1.0 - sol) < 0.18 else "#27ae60", linewidth=0.9, linestyle="--", alpha=0.8)

            ax.set_xticks([])
            ax.set_yticks([])
            if r_idx == 0:
                ax.set_title(f"F{fi} (c={1.0 - sol:.2f})", color="#eef2f7", fontsize=8.5, fontweight="bold")
            if c_idx == 0:
                ax.set_ylabel(cam[0], color="#cfd6e0", fontsize=8.5, fontweight="bold")

    # Bottom-left: Multi-channel kinematic curves (Striker speed + Torso SO(3) angular rate)
    split_c = max(1, ncols - 2)
    ax_curve = fig.add_subplot(gs[-1, :split_c], facecolor="#181b22")
    ts = np.asarray(clip["times"], dtype=float)
    dt = np.maximum(np.diff(ts), 1e-6) if n > 1 else np.array([1.0 / 60.0])
    torso_name = "Torso" if "Torso" in frames[0] else ("UpperTorso" if "UpperTorso" in frames[0] else "LowerTorso")
    if n > 1 and torso_name in frames[0]:
        R_t = np.asarray([f[torso_name][:3, :3] for f in frames], dtype=float)
        dR = np.einsum("nji,njk->nik", R_t[:-1], R_t[1:])
        tr = np.clip((dR[:, 0, 0] + dR[:, 1, 1] + dR[:, 2, 2] - 1.0) * 0.5, -1.0, 1.0)
        t_rate = np.r_[np.degrees(np.arccos(tr)) / dt, 0.0]
    else:
        t_rate = np.zeros(n)

    ax_curve.plot(ts, sp_full, color="#4dd0e1", linewidth=2.0, label="Striker (st/s)")
    ax_curve.plot(ts, t_rate / 15.0, color="#ff8a65", linewidth=1.4, alpha=0.85, label="Torso SO(3) (deg/s ÷15)")
    for fi in key_idxs:
        if fi < len(ts):
            ax_curve.axvline(ts[fi], color="#ffab40", linestyle="--", alpha=0.55, linewidth=0.9)
    ax_curve.legend(loc="upper right", fontsize=7, facecolor="#181b22", edgecolor="#303644", labelcolor="#e2e8f0")
    ax_curve.set_ylabel("Speed", color="#cfd6e0", fontsize=8)
    ax_curve.tick_params(colors="#cfd6e0", labelsize=7)
    ax_curve.set_title(
        f"{report['name']} | Overall {report['overall']} ({report['gate']}) | Flags: {report['flags'] or 'NONE'}",
        color="#ffffff",
        fontsize=9,
        fontweight="bold",
    )

    # Bottom-right: 6-Axis Pro-R6 Vision Score Bar Chart
    ax_bar = fig.add_subplot(gs[-1, split_c:], facecolor="#181b22")
    axes_labels = ["Silh", "Pose", "Vocab", "Dyn", "Foot", "Hyg"]
    axes_vals = [
        report["silhouette"]["score"],
        report["pose_craft"]["score"],
        report["r6_vocabulary"]["score"],
        report["dynamics"]["score"],
        report["footwork"]["score"],
        report["hygiene"]["score"],
    ]
    bar_colors = ["#27ae60" if v >= 78 else ("#f2c94c" if v >= 60 else "#eb5757") for v in axes_vals]
    bars = ax_bar.barh(axes_labels[::-1], axes_vals[::-1], color=bar_colors[::-1], height=0.62)
    ax_bar.set_xlim(0, 108)
    ax_bar.tick_params(colors="#cfd6e0", labelsize=7.5)
    ax_bar.set_title("6-Axis Pro-R6 Vision", color="#eef2f7", fontsize=8.5, fontweight="bold")
    for b, v in zip(bars, axes_vals[::-1]):
        ax_bar.text(min(104, v + 1.5), b.get_y() + b.get_height() / 2.0, f"{v:.0f}", va="center", color="#eef2f7", fontsize=7.5)

    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    fig.savefig(out_png, dpi=125, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_png


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or args[0] not in ("score", "compare", "rank"):
        print(__doc__)
        return 2
    cmd = args[0]

    def _opt(flag: str) -> str | None:
        if flag not in args:
            return None
        idx = args.index(flag)
        if idx + 1 >= len(args):
            return ""
        return args[idx + 1]

    sheet_path = _opt("--sheet")
    json_path = _opt("--json")
    vs_path = _opt("--vs")
    cat_arg = _opt("--category")
    if "" in (sheet_path, json_path, vs_path, cat_arg):
        print(__doc__)
        return 2

    files = []
    skip_next = False
    for a in args[1:]:
        if skip_next:
            skip_next = False
            continue
        if a in ("--sheet", "--json", "--vs", "--category"):
            skip_next = True
            continue
        files.append(a)

    if not files:
        print(__doc__)
        return 2

    if cmd == "score":
        clip = C.load_clip(files[0])
        ref = C.load_clip(vs_path) if vs_path else None
        try:
            rep = score_clip(clip, ref_clip=ref, root=ROOT, category=cat_arg)
        except ValueError as exc:
            err_rep = {"schema": 2, "status": "fail", "gate": "FAIL", "error": str(exc)}
            if json_path:
                os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
                with open(json_path, "w", encoding="utf-8") as fh:
                    json.dump(err_rep, fh, indent=1)
            print(json.dumps(err_rep))
            return 2
        clip_invalid = bool(_validate_clip_inputs(clip, root=ROOT)[0]) or not rep.get("key_frames")
        if sheet_path and not clip_invalid:
            render_vision_sheet(clip, rep, sheet_path, root=ROOT)
            rep["sheet"] = sheet_path
        if json_path:
            os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
            with open(json_path, "w", encoding="utf-8") as fh:
                json.dump(rep, fh, indent=1)
        print(json.dumps(rep, indent=1))
        return 0 if rep["gate"] != "FAIL" else 1

    if cmd == "compare":
        if len(files) < 2:
            print(__doc__)
            return 2
        clip_a = C.load_clip(files[0])
        clip_b = C.load_clip(files[1])
        res = compare_clips(clip_a, clip_b, root=ROOT)
        clip_a_invalid = bool(_validate_clip_inputs(clip_a, root=ROOT)[0]) or not (res.get("a") or {}).get("key_frames")
        clip_b_invalid = bool(_validate_clip_inputs(clip_b, root=ROOT)[0]) or not (res.get("b") or {}).get("key_frames")
        if sheet_path and not clip_a_invalid:
            render_vision_sheet(clip_a, res["a"], sheet_path, root=ROOT)
            res["sheet"] = sheet_path
        if json_path:
            os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
            with open(json_path, "w", encoding="utf-8") as fh:
                json.dump(res, fh, indent=1)
        print(json.dumps(res, indent=1))
        return 1 if (clip_a_invalid or clip_b_invalid or (res.get("alignment") or {}).get("status") == "fail") else 0

    rows = []
    for p in files:
        rep = score_clip(C.load_clip(p), root=ROOT)
        rep["path"] = p
        rows.append(rep)
    rows.sort(key=lambda r: r["overall"], reverse=True)
    out = {"schema": 2, "ranked": rows}
    if json_path:
        os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
