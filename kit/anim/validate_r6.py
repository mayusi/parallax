"""validate_r6.py — Unified final-output validator for Parallax R6 animation clips.

Runs strictly AFTER all solving, polishing, stylizing, and root/event post-processing:
  1. Engine motion metrics (``clip.metrics``)
  2. Explicit hip-socket attachment gap (Torso [+-0.5, -1.0, 0.0] vs Leg [0, +1.0, 0])
  3. Sole-contact coverage & planted-foot drift per foot (rejects false "0 skate" when
     a locomotion loop/transition has < 2 grounded contact samples per foot)
  4. In-hand weapon fidelity (``in_hand.read``) on armed R6 clips
  5. Event attribution (``Hit`` must name ``by``) and root-motion presence on travel moves

CLI:
    python kit/anim/validate_r6.py <clip.json> [--category <combat|locomotion|acrobatic|idle_emote>]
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
import in_hand as IH  # noqa: E402

_CAT_MAP = {
    "combat": "combat",
    "melee": "combat",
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

_FLOOR_ROLL_TOKEN_RE = re.compile(r"(?:^|[^a-z])roll(?:$|[^a-z])")


def _has_floor_roll_kw(text: str) -> bool:
    return any(
        w in text
        for w in ("dodgeroll", "dodge_roll", "dodge roll", "parkour_roll", "parkour roll", "parkourroll", "tumble")
    ) or bool(_FLOOR_ROLL_TOKEN_RE.search(text))


_AIR_EXCLUDE_TOKENS = frozenset({
    "roll", "rolling", "dodgeroll", "parkourroll",
    "flip", "backflip", "frontflip", "sideflip", "somersault", "cartwheel", "tumble", "handstand", "handspring",
    "dive", "diving", "slam", "attack", "kick", "slash", "strike", "punch", "thrust", "cut",
    "vault", "climb", "wall", "dodge", "dash", "spin", "combo", "smash", "stomp",
    "dropkick", "uppercut", "parry", "counter", "recoil", "stagger", "death", "knockdown",
})


def _split_air_tokens(text: str) -> list[str]:
    """Split CamelCase and delimiter-separated identifiers into lowercase alpha tokens."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    return re.findall(r"[a-z]+", spaced.lower())


def _air_phase_kind(clip: dict[str, Any]) -> str | None:
    """Return 'jump', 'fall', or 'land' only for single-phase airborne primitives (never floor rolls, flips, or compound moves)."""
    src = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    air_k = str(src.get("air_kind") or "").strip().lower()
    if air_k in ("jump", "fall", "land"):
        return air_k
    if air_k in ("backflip", "frontflip", "back_flip", "front_flip") or src.get("flip"):
        return None
    loco = clip.get("locomotion") if isinstance(clip.get("locomotion"), dict) else {}
    loco_k = str(loco.get("kind") or "").strip().lower()
    intent = src.get("intent") if isinstance(src.get("intent"), dict) else {}
    raw_text = (
        f"{clip.get('name', '')} {src.get('prompt', '')} {src.get('archetype', '')} "
        f"{intent.get('archetype', '')} {src.get('clip', '')} {src.get('sequence', '')}"
    )
    name_low = raw_text.lower()
    tokens = _split_air_tokens(raw_text)
    token_set = set(tokens)
    if _has_floor_roll_kw(name_low) or (token_set & _AIR_EXCLUDE_TOKENS) or any(
        w in name_low for w in ("flip", "somersault", "cartwheel", "tumble")
    ):
        return None
    if loco_k in ("jump", "fall", "land"):
        return loco_k
    has_jump = bool(token_set & {"jump", "jumping"})
    has_fall = bool(token_set & {"fall", "falling", "freefall"})
    has_land = bool(token_set & {"land", "landing"})
    if int(has_jump) + int(has_fall) + int(has_land) != 1:
        return None
    if has_fall:
        return "fall" if bool(clip.get("loop")) else None
    if has_jump:
        return "jump"
    if has_land:
        return "land"
    return None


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
    rig_obj: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
) -> dict[str, Any]:
    """Run locked `clip.metrics` while guarding stationary `ev['by']` effectors against empty-min crashes."""
    n = len(frames)
    c_m = _clip_for_metrics(clip, n)
    extra_problems: list[str] = []
    if n > 1 and isinstance(c_m.get("events"), list):
        times = np.asarray(c_m["times"], dtype=float)
        dt = np.maximum(np.diff(times), 1e-9)
        tracks: dict[str, np.ndarray] = {
            e: np.asarray([frames[i][e][:3, 3] for i in range(n)], dtype=float)
            for e in C.effectors_of(rig_obj)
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
                    extra_problems.append(
                        f"{ev.get('name', 'Event')}: striker {by!r} is stationary (peak {peak_speed[by]:.2f} < 0.50 studs/s)"
                    )
            if bad_indices:
                c_clean = copy.deepcopy(c_m)
                for idx in bad_indices:
                    c_clean["events"][idx].pop("by", None)
                c_m = c_clean
    try:
        m = C.metrics(c_m, rig_obj)
    except (ValueError, TypeError, OverflowError) as exc:
        m = {"feet": {}, "pops": [], "problems": [f"metrics: {exc}"]}
    if extra_problems:
        m = {**m, "problems": list(m.get("problems") or []) + extra_problems}
    return m


def _infer_category(clip: dict[str, Any], category: str | None, frames: list[dict[str, np.ndarray]]) -> str:
    if category is not None:
        key = str(category).strip().lower().replace("-", "_").replace(" ", "_")
        if key in _CAT_MAP:
            return _CAT_MAP[key]
        raise ValueError(f"Unknown validate_r6 category: {category!r}")
    src = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    for raw_cat in (clip.get("category"), src.get("category")):
        if raw_cat:
            key = str(raw_cat).strip().lower().replace("-", "_").replace(" ", "_")
            if key in _CAT_MAP:
                return _CAT_MAP[key]
    intent = src.get("intent") if isinstance(src.get("intent"), dict) else {}
    arch = str(intent.get("archetype") or src.get("archetype") or "").lower()
    name_low = f"{clip.get('name', '')} {src.get('prompt', '')} {arch} {src.get('kind', '')}".lower()
    if arch == "dodge_dash" or "dodge_dash" in name_low:
        return "combat"
    min_up_y = min((float(f["Torso"][1, 1]) for f in frames if "Torso" in f), default=1.0)
    if bool(src.get("full3d_tumble")) or min_up_y < -0.15 or _has_floor_roll_kw(name_low) or any(
        w in name_low for w in ("flip", "cartwheel")
    ):
        return "acrobatic"
    has_sword = isinstance(clip.get("sword"), dict) and bool(clip["sword"].get("tip"))
    ev_list = clip.get("events") if isinstance(clip.get("events"), list) else []
    has_hit = any(isinstance(e, dict) and str(e.get("name", "")).lower() in C.HIT_NAMES for e in ev_list)
    if not has_sword and not has_hit and any(w in name_low for w in ("idle", "emote", "dance", "floss", "taunt", "wave")):
        return "idle_emote"
    loco = clip.get("locomotion") if isinstance(clip.get("locomotion"), dict) else {}
    if bool(loco) or bool(clip.get("loop")) or src.get("generator") in ("loco_pack.py", "r6_loco_synth") or "loco" in name_low:
        return "locomotion"
    return "combat"


def _measure_hip_gaps(frames: list[dict[str, np.ndarray]]) -> tuple[float, float, float]:
    """Return (max_gap, right_max_gap, left_max_gap) in studs between Torso sockets and Leg tops."""
    sock_r = np.array([0.5, -1.0, 0.0, 1.0], dtype=float)
    sock_l = np.array([-0.5, -1.0, 0.0, 1.0], dtype=float)
    leg_top = np.array([0.0, 1.0, 0.0, 1.0], dtype=float)
    r_gaps, l_gaps = [], []
    for fr in frames:
        if "Torso" not in fr:
            continue
        if "Right Leg" in fr:
            sr = (fr["Torso"] @ sock_r)[:3]
            tr = (fr["Right Leg"] @ leg_top)[:3]
            r_gaps.append(float(np.linalg.norm(tr - sr)))
        if "Left Leg" in fr:
            sl = (fr["Torso"] @ sock_l)[:3]
            tl = (fr["Left Leg"] @ leg_top)[:3]
            l_gaps.append(float(np.linalg.norm(tl - sl)))
    rmax = max(r_gaps) if r_gaps else 0.0
    lmax = max(l_gaps) if l_gaps else 0.0
    return max(rmax, lmax), rmax, lmax


def _measure_sole_coverage(
    clip: dict[str, Any], rig_obj: dict[str, Any], frames: list[dict[str, np.ndarray]]
) -> dict[str, Any]:
    """Measure per-foot sole-contact sample counts, plant drift, and foot_phase consistency."""
    ground = float(C.rest_ground(rig_obj, ["Right Leg", "Left Leg"]) or -3.0)
    thresh = ground + float(C.CONTACT)
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    loco = clip.get("locomotion") if isinstance(clip.get("locomotion"), dict) else {}
    in_place_v = float(loco.get("speed") or 0.0) if clip.get("loop") and float(loco.get("speed") or 0.0) > 0.0 else 0.0
    times = np.asarray(clip.get("times") or [], dtype=float)
    dt = float(times[1] - times[0]) if len(times) > 1 else 1.0 / 60.0

    stats: dict[str, Any] = {}
    for leg, fp_key in (("Left Leg", "left_contact"), ("Right Leg", "right_contact")):
        if leg not in frames[0]:
            continue
        soles = np.asarray([(fr[leg] @ sole_loc)[:3] for fr in frames], dtype=float)
        on_floor = soles[:, 1] <= thresh
        count = int(np.sum(on_floor))
        max_drift_st = 0.0
        max_skate_st_s = 0.0
        for i in range(1, len(soles)):
            if on_floor[i] and on_floor[i - 1]:
                dx = float(soles[i, 0] - soles[i - 1, 0])
                # In-place locomotion sweeps planted sole back along +Z at in_place_v
                dz = float(soles[i, 2] - soles[i - 1, 2]) - in_place_v * dt
                step_err = float(np.hypot(dx, dz))
                max_drift_st = max(max_drift_st, step_err)
                max_skate_st_s = max(max_skate_st_s, step_err / max(dt, 1e-6))

        fp = clip.get("foot_phase") if isinstance(clip.get("foot_phase"), dict) else None
        phase_mismatch = 0
        if fp and isinstance(fp.get(fp_key), list) and len(fp[fp_key]) == len(soles):
            for i, cval in enumerate(fp[fp_key]):
                if float(cval) >= 0.5 and float(soles[i, 1]) > thresh + 0.03:
                    phase_mismatch += 1

        stats[leg] = {
            "contact_frames": count,
            "max_step_drift_studs": round(max_drift_st, 4),
            "max_skate_studs_s": round(max_skate_st_s, 3),
            "foot_phase_air_mismatches": phase_mismatch,
        }
    return stats


def _measure_hip_details(
    frames: list[dict[str, np.ndarray]], ground: float
) -> tuple[float, float, float]:
    """Return (outward_hip_gap, upright_hip_gap, mean_inv_torso_y)."""
    sock_r = np.array([0.5, -1.0, 0.0, 1.0], dtype=float)
    sock_l = np.array([-0.5, -1.0, 0.0, 1.0], dtype=float)
    leg_top = np.array([0.0, 1.0, 0.0, 1.0], dtype=float)
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    outward_max = 0.0
    upright_max = 0.0
    inv_tys: list[float] = []
    for fr in frames:
        if "Torso" not in fr:
            continue
        T = fr["Torso"]
        Rt = T[:3, :3]
        up_y = float(T[1, 1])
        if up_y < 0.0:
            inv_tys.append(float(T[1, 3]))
        sole_y = min(
            float((fr[lg] @ sole_loc)[1]) for lg in ("Right Leg", "Left Leg") if lg in fr
        ) if ("Right Leg" in fr or "Left Leg" in fr) else ground
        for leg, side, sock in (("Right Leg", 1.0, sock_r), ("Left Leg", -1.0, sock_l)):
            if leg not in fr:
                continue
            hip_w = (T @ sock)[:3]
            top_w = (fr[leg] @ leg_top)[:3]
            d_raw = float(np.linalg.norm(top_w - hip_w))
            dl = Rt.T @ (top_w - hip_w)
            d_out = math.hypot(max(0.0, side * float(dl[0])), max(0.0, float(-dl[1])), max(0.0, float(dl[2])))
            outward_max = max(outward_max, d_out)
            if up_y >= 0.70 and sole_y > ground + 0.20:
                upright_max = max(upright_max, d_raw)
    mean_inv_ty = float(np.mean(inv_tys)) if inv_tys else 0.0
    return outward_max, upright_max, mean_inv_ty


def _measure_arm_details(frames: list[dict[str, np.ndarray]]) -> tuple[float, float, float]:
    """Return (raw_arm_detach, outward_arm_detach, same_side_arm_detach) distinguishing inward ball-tuck & cross-chest grips."""
    raw_arm_detach = 0.0
    outward_arm_detach = 0.0
    same_side_arm_detach = 0.0
    for fr in frames:
        if "Torso" not in fr:
            continue
        T = fr["Torso"]
        Rt = T[:3, :3]
        T_inv = np.linalg.inv(T)
        for arm, side, sx in (("Right Arm", 1.0, 1.0), ("Left Arm", -1.0, -1.0)):
            if arm not in fr:
                continue
            sh_w = (T @ np.array([sx, 0.5, 0.0, 1.0]))[:3]
            top_w = (fr[arm] @ np.array([-0.5 * side, 0.5, 0.0, 1.0]))[:3]
            d_raw = float(np.linalg.norm(top_w - sh_w))
            dl = Rt.T @ (top_w - sh_w)
            ctr_x = float((T_inv @ np.append(fr[arm][:3, 3], 1.0))[0])
            same_out = (side * ctr_x > 1.15)
            out_y = abs(float(dl[1])) if (same_out and float(dl[1]) < -0.25) else max(0.0, float(dl[1]))
            d_out = math.hypot(max(0.0, side * float(dl[0])), out_y, max(0.0, float(dl[2])))
            raw_arm_detach = max(raw_arm_detach, d_raw)
            outward_arm_detach = max(outward_arm_detach, d_out)
            if same_out:
                same_side_arm_detach = max(same_side_arm_detach, d_raw)
    return raw_arm_detach, outward_arm_detach, same_side_arm_detach


def _measure_inv_leg_splay_deg(frames: list[dict[str, np.ndarray]]) -> float:
    """Return max Torso-local lateral leg splay angle (deg) across inverted frames (Torso[1,1] < 0.20)."""
    max_inv_splay = 0.0
    for fr in frames:
        if "Torso" not in fr or float(fr["Torso"][1, 1]) >= 0.20:
            continue
        Rt = fr["Torso"][:3, :3]
        for leg in ("Right Leg", "Left Leg"):
            if leg not in fr:
                continue
            top_w = (fr[leg] @ np.array([0.0, 1.0, 0.0, 1.0]))[:3]
            foot_w = (fr[leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
            d_leg = Rt.T @ (foot_w - top_w)
            splay_deg = math.degrees(math.asin(min(1.0, abs(float(d_leg[0])) / max(1e-9, float(np.linalg.norm(d_leg))))))
            max_inv_splay = max(max_inv_splay, splay_deg)
    return max_inv_splay


def _measure_dead_tail_ratio(
    clip: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    *,
    deg_s_thresh: float = 210.0,
    st_s_thresh: float = 4.8,
) -> float:
    """Return trailing quiet-frame fraction matching anim_vision SO(3) + linear velocity thresholds."""
    n = len(frames)
    if n < 2:
        return 0.0
    times = np.asarray(clip.get("times") or [i / 60.0 for i in range(n)], dtype=float)
    dt = np.maximum(np.diff(times), 1e-6)
    parts = [p for p in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg") if p in frames[0]]
    k_tail = 0
    for i in range(n - 2, -1, -1):
        max_deg_s = 0.0
        max_st_s = 0.0
        for p in parts:
            dR_p = frames[i][p][:3, :3].T @ frames[i + 1][p][:3, :3]
            tr_p = max(-1.0, min(1.0, (float(dR_p[0, 0] + dR_p[1, 1] + dR_p[2, 2]) - 1.0) * 0.5))
            max_deg_s = max(max_deg_s, math.degrees(math.acos(tr_p)) / float(dt[i]))
            max_st_s = max(max_st_s, float(np.linalg.norm(frames[i + 1][p][:3, 3] - frames[i][p][:3, 3])) / float(dt[i]))
        if max_deg_s <= deg_s_thresh and max_st_s <= st_s_thresh:
            k_tail += 1
        else:
            break
    return float(k_tail) / float(n)


def _early_fail(
    clip: dict[str, Any] | Any,
    category: str | None,
    problems: list[str],
) -> dict[str, Any]:
    cat_early = "combat"
    if category is not None:
        key_c = str(category).strip().lower().replace("-", "_").replace(" ", "_")
        if key_c not in _CAT_MAP:
            raise ValueError(f"Unknown validate_r6 category: {category!r}")
        cat_early = _CAT_MAP[key_c]
    elif isinstance(clip, dict):
        cat_early = _infer_category(clip, None, [])
    return {
        "schema": 1,
        "status": "fail",
        "pass": False,
        "name": clip.get("name") if isinstance(clip, dict) else None,
        "category": cat_early,
        "problems": problems,
        "hip_gap_studs": {"max": 0.0, "right": 0.0, "left": 0.0, "outward": 0.0},
        "arm_gap_studs": {"raw": 0.0, "outward": 0.0, "same_side": 0.0},
        "sole_coverage": {},
        "in_hand_worst": None,
        "has_root": isinstance(clip.get("root"), list) if isinstance(clip, dict) else False,
    }


def validate_clip(
    clip: dict[str, Any],
    rig: dict[str, Any] | str | None = None,
    root: str = ROOT,
    category: str | None = None,
) -> dict[str, Any]:
    """Run unified final-output R6 geometry, contact, weapon, root, and event validation."""
    if not isinstance(clip, dict):
        return _early_fail(clip, category, [f"clip: expected dict, got {type(clip).__name__}"])

    base = root or ROOT
    if "rig" in clip:
        raw_clip_rig = clip["rig"]
        if raw_clip_rig is None or not isinstance(raw_clip_rig, str):
            return _early_fail(clip, category, [f"rig: invalid rig {raw_clip_rig!r}"])
        clip_rig_name = raw_clip_rig.strip() or "R6"
    else:
        clip_rig_name = "R6"

    if isinstance(rig, dict):
        rig_obj = rig
        if str(rig_obj.get("rig") or "").upper() != "R6":
            raise ValueError(f"validate_r6 only validates R6 clips (got {rig_obj.get('rig')})")
        if clip_rig_name.upper() != "R6":
            if clip_rig_name.upper() == "R15":
                raise ValueError(f"validate_r6 only validates R6 clips (got {clip_rig_name})")
            return _early_fail(clip, category, [f"rig: clip rig {clip_rig_name!r} does not match R6"])
    else:
        if rig is not None:
            if not isinstance(rig, str) or not rig.strip():
                return _early_fail(clip, category, [f"rig: invalid rig {rig!r}"])
            rig_name = rig.strip()
        else:
            rig_name = clip_rig_name

        if not re.fullmatch(r"[A-Za-z0-9_-]+", rig_name):
            return _early_fail(clip, category, [f"rig: invalid rig name {rig_name!r}"])
        rig_path_cand = C.rig_path(rig_name, base)
        rig_root_cand = C.rig_path(rig_name, ROOT)
        if not (os.path.isfile(rig_path_cand) or os.path.isfile(rig_root_cand)):
            return _early_fail(clip, category, [f"rig: unknown or missing rig {rig_name!r}"])
        rig_obj = C.load_rig(rig_name, root=base if os.path.isfile(rig_path_cand) else ROOT)
        if str(rig_obj.get("rig") or "").upper() != "R6":
            raise ValueError(f"validate_r6 only validates R6 clips (got {rig_obj.get('rig')})")

    times = clip.get("times")
    raw_joints = clip.get("joints")
    joints = raw_joints if isinstance(raw_joints, dict) else {}
    n_times = len(times) if isinstance(times, list) else 0
    if n_times < 2:
        return _early_fail(clip, category, [f"frames: need >= 2 frames for R6 validation (got {n_times})"])

    quat_problems: list[str] = []
    has_non_finite = False
    has_structural_err = False
    has_bad_quat = False
    parsed_times: list[float] = []
    for ti, tv in enumerate(times):
        if isinstance(tv, (bool, np.bool_)) or not isinstance(tv, (int, float, np.integer, np.floating)):
            has_structural_err = True
            quat_problems.append(f"times: non-numeric timestamp at [{ti}] ({tv!r})")
            break
        tf = float(tv)
        if not math.isfinite(tf):
            has_non_finite = True
            quat_problems.append(f"times: non-finite timestamp at [{ti}] ({tv!r})")
            break
        if tf < 0.0:
            has_structural_err = True
            quat_problems.append(f"times: negative timestamp at [{ti}] ({tf})")
            break
        if parsed_times and tf <= parsed_times[-1]:
            has_structural_err = True
            quat_problems.append(
                f"times: timestamps must be strictly increasing (times[{ti - 1}]={parsed_times[-1]}, times[{ti}]={tf})"
            )
            break
        parsed_times.append(tf)

    if "fps" in clip and clip["fps"] is not None:
        fps_v = clip["fps"]
        if isinstance(fps_v, (bool, np.bool_)) or not isinstance(fps_v, (int, float, np.integer, np.floating)):
            has_structural_err = True
            quat_problems.append(f"fps: non-numeric fps ({fps_v!r})")
        else:
            fps_f = float(fps_v)
            if not math.isfinite(fps_f) or fps_f <= 0.0 or fps_f > 10000.0:
                has_non_finite = True
                quat_problems.append(f"fps: must be finite and in (0, 10000] (got {fps_v!r})")

    if "events" in clip and clip["events"] is not None:
        evs = clip["events"]
        if not isinstance(evs, list):
            has_structural_err = True
            quat_problems.append("events: must be a list when present")
        else:
            for ei, ev in enumerate(evs):
                if not isinstance(ev, dict):
                    has_structural_err = True
                    quat_problems.append(f"events: event[{ei}] must be a dict")
                    break
                tv = ev.get("t")
                if isinstance(tv, (bool, np.bool_)) or not isinstance(tv, (int, float, np.integer, np.floating)):
                    has_structural_err = True
                    quat_problems.append(f"events: non-numeric timestamp 't' in event[{ei}] ({tv!r})")
                    break
                tf = float(tv)
                if not math.isfinite(tf) or tf < 0.0:
                    has_non_finite = True
                    quat_problems.append(f"events: invalid timestamp 't' in event[{ei}] ({tv!r})")
                    break
                if "by" in ev and ev["by"] is not None and not isinstance(ev["by"], str):
                    has_structural_err = True
                    quat_problems.append(
                        f"events: 'by' in event[{ei}] must be a string when present (got {type(ev['by']).__name__})"
                    )
                    break

    if "stepped" in clip and clip["stepped"] is not None:
        stp = clip["stepped"]
        if not isinstance(stp, list):
            has_structural_err = True
            quat_problems.append("stepped: must be a list when present")
        else:
            fps_raw_step = clip.get("fps")
            eff_fps_for_step = (
                float(fps_raw_step)
                if (
                    not isinstance(fps_raw_step, (bool, np.bool_))
                    and isinstance(fps_raw_step, (int, float, np.integer, np.floating))
                    and math.isfinite(float(fps_raw_step))
                    and 0.0 < float(fps_raw_step) <= 10000.0
                )
                else 30.0
            )
            max_step_span = max(n_times * 4, 100000)
            for si, item in enumerate(stp):
                if not isinstance(item, (list, tuple)) or len(item) != 3:
                    has_structural_err = True
                    quat_problems.append(f"stepped: window[{si}] must be a 3-item [t0, t1, on] sequence")
                    break
                bad_val = False
                for v in item:
                    if isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, float, np.integer, np.floating)):
                        has_structural_err = True
                        quat_problems.append(f"stepped: non-numeric value in window[{si}] ({item!r})")
                        bad_val = True
                        break
                    if not math.isfinite(float(v)):
                        has_non_finite = True
                        quat_problems.append(f"stepped: non-finite value in window[{si}] ({item!r})")
                        bad_val = True
                        break
                if bad_val:
                    break
                t0, t1, on = float(item[0]), float(item[1]), float(item[2])
                if t0 < 0.0 or t1 < t0 or int(on) < 1:
                    has_structural_err = True
                    quat_problems.append(f"stepped: invalid window bounds/stride in window[{si}] ({item!r})")
                    break
                p0, p1 = t0 * eff_fps_for_step, t1 * eff_fps_for_step
                if not (math.isfinite(p0) and math.isfinite(p1)) or (int(round(p1)) - int(round(p0))) > max_step_span:
                    has_structural_err = True
                    quat_problems.append(
                        f"stepped: window[{si}] frame span is non-finite or exceeds safe bounds ({item!r})"
                    )
                    break

    if "locomotion" in clip and clip["locomotion"] is not None:
        loco_v = clip["locomotion"]
        if not isinstance(loco_v, dict):
            has_structural_err = True
            quat_problems.append("locomotion: must be a dict when present")
        else:
            if "speed" in loco_v and loco_v["speed"] is not None:
                sp_v = loco_v["speed"]
                if (
                    isinstance(sp_v, (bool, np.bool_))
                    or not isinstance(sp_v, (int, float, np.integer, np.floating))
                    or not math.isfinite(float(sp_v))
                    or float(sp_v) < 0.0
                ):
                    has_structural_err = True
                    quat_problems.append(f"locomotion: 'speed' must be a finite non-negative number (got {sp_v!r})")
            if "direction" in loco_v and loco_v["direction"] is not None:
                dv = loco_v["direction"]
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
                    has_structural_err = True
                    quat_problems.append("locomotion: 'direction' must be a 3-element finite numeric vector")

    if "foot_phase" in clip and clip["foot_phase"] is not None:
        fp_v = clip["foot_phase"]
        if not isinstance(fp_v, dict):
            has_structural_err = True
            quat_problems.append("foot_phase: must be a dict when present")
        else:
            for fp_k in ("left_contact", "right_contact", "phase"):
                if fp_k in fp_v and fp_v[fp_k] is not None:
                    tr_v = fp_v[fp_k]
                    if not isinstance(tr_v, list) or len(tr_v) != n_times:
                        has_structural_err = True
                        quat_problems.append(f"foot_phase: '{fp_k}' must be a list of length {n_times}")
                        break
                    if any(
                        isinstance(v, (bool, np.bool_))
                        or not isinstance(v, (int, float, np.integer, np.floating))
                        or not math.isfinite(float(v))
                        for v in tr_v
                    ):
                        has_structural_err = True
                        quat_problems.append(f"foot_phase: '{fp_k}' entries must be finite numbers (not bool)")
                        break

    if "sword" in clip and clip["sword"] is not None:
        sw_v = clip["sword"]
        if not isinstance(sw_v, dict):
            has_structural_err = True
            quat_problems.append("sword: must be a dict when present")
        else:
            for sw_k in ("tip", "grip_path", "edge"):
                if sw_k in sw_v and sw_v[sw_k] is not None:
                    sw_tr = sw_v[sw_k]
                    if not isinstance(sw_tr, (list, tuple)) or len(sw_tr) != n_times:
                        has_structural_err = True
                        quat_problems.append(f"sword: '{sw_k}' must be a list of length {n_times}")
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
                        has_structural_err = True
                        quat_problems.append(f"sword: '{sw_k}' entries must be 3-element finite numeric vectors")
                        break

    if "gate" in clip and clip["gate"] is not None:
        g_v = clip["gate"]
        if not isinstance(g_v, dict):
            has_structural_err = True
            quat_problems.append("gate: must be a dict when present")
        else:
            for gk, gv in g_v.items():
                if (
                    not isinstance(gk, str)
                    or isinstance(gv, (bool, np.bool_))
                    or not isinstance(gv, (int, float, np.integer, np.floating))
                    or not math.isfinite(float(gv))
                ):
                    has_structural_err = True
                    quat_problems.append(f"gate: gate[{gk!r}] must be a finite numeric value (got {gv!r})")
                    break

    if "hands" in clip and clip["hands"] is not None:
        try:
            IH.hands_of(clip)
        except ValueError as exc:
            has_structural_err = True
            quat_problems.append(f"hands: {exc}")

    if "on_blade" in clip and clip["on_blade"] is not None:
        fps_raw = clip.get("fps")
        fps_safe = (
            float(fps_raw)
            if (
                not isinstance(fps_raw, (bool, np.bool_))
                and isinstance(fps_raw, (int, float, np.integer, np.floating))
                and math.isfinite(float(fps_raw))
                and float(fps_raw) > 0.0
            )
            else 30.0
        )
        try:
            IH.on_blade_said(clip, n_times, fps_safe)
        except (ValueError, OverflowError) as exc:
            has_structural_err = True
            quat_problems.append(f"on_blade: {exc}")

    if not isinstance(raw_joints, dict):
        has_structural_err = True
        quat_problems.append(f"joints: expected dict, got {type(raw_joints).__name__}")

    for r6_j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        if r6_j not in joints or not isinstance(joints.get(r6_j), dict):
            has_structural_err = True
            quat_problems.append(f"joints: missing required R6 joint {r6_j!r}")
        elif not isinstance(joints[r6_j].get("frames"), list):
            has_structural_err = True
            quat_problems.append(f"frames: {r6_j} missing 'frames' list")

    for jname, jdata in joints.items():
        fr_list = jdata.get("frames") if isinstance(jdata, dict) else None
        if not isinstance(fr_list, list):
            has_structural_err = True
            quat_problems.append(f"frames: {jname} has non-list 'frames'")
            continue
        if len(fr_list) != n_times:
            has_structural_err = True
            quat_problems.append(f"frames: {jname} has {len(fr_list)} frame(s), expected {n_times}")
        for fi, fr in enumerate(fr_list):
            if not isinstance(fr, (list, tuple)) or len(fr) < 7:
                has_structural_err = True
                quat_problems.append(f"quat: malformed frame in {jname}[{fi}]")
                break
            if any(isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, float, np.integer, np.floating)) for v in fr):
                has_non_finite = True
                quat_problems.append(f"quat: non-numeric value in {jname}[{fi}]")
                break
            vals = [float(v) for v in fr]
            if not all(math.isfinite(v) for v in vals):
                has_non_finite = True
                quat_problems.append(f"quat: non-finite value in {jname}[{fi}]")
                break
            qn = math.sqrt(sum(vals[k] * vals[k] for k in range(4)))
            if abs(qn - 1.0) > 0.05:
                has_bad_quat = True
                quat_problems.append(f"quat: non-unit quaternion in {jname}[{fi}] (||q||={qn:.4f})")
                break

    if "root" in clip and clip.get("root") is not None:
        rt = clip.get("root")
        if not isinstance(rt, list):
            has_structural_err = True
            quat_problems.append("frames: root must be a list when present")
        else:
            if len(rt) != n_times:
                has_structural_err = True
                quat_problems.append(f"frames: root has {len(rt)} frame(s), expected {n_times}")
            for fi, fr in enumerate(rt):
                if not isinstance(fr, (list, tuple)) or len(fr) < 7:
                    has_structural_err = True
                    quat_problems.append(f"quat: malformed root frame [{fi}]")
                    break
                if any(isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, float, np.integer, np.floating)) for v in fr):
                    has_non_finite = True
                    quat_problems.append(f"quat: non-numeric value in root[{fi}]")
                    break
                vals = [float(v) for v in fr]
                if not all(math.isfinite(v) for v in vals):
                    has_non_finite = True
                    quat_problems.append(f"quat: non-finite value in root[{fi}]")
                    break
                qn = math.sqrt(sum(vals[k] * vals[k] for k in range(4)))
                if abs(qn - 1.0) > 0.05:
                    has_bad_quat = True
                    quat_problems.append(f"quat: non-unit quaternion in root[{fi}] (||q||={qn:.4f})")
                    break

    if has_non_finite or has_structural_err or has_bad_quat:
        cat_nf = _infer_category(clip, category, [])
        return {
            "schema": 1,
            "status": "fail",
            "pass": False,
            "name": clip.get("name"),
            "category": cat_nf,
            "problems": quat_problems,
            "hip_gap_studs": {"max": 0.0, "right": 0.0, "left": 0.0, "outward": 0.0},
            "arm_gap_studs": {"raw": 0.0, "outward": 0.0, "same_side": 0.0},
            "sole_coverage": {},
            "in_hand_worst": None,
            "has_root": isinstance(clip.get("root"), list),
        }

    clip_eval = clip if clip.get("rig") == rig_obj["rig"] else {**clip, "rig": rig_obj["rig"]}
    frames = C.world_frames(clip_eval, rig_obj)
    n = len(frames)
    if n < 2:
        cat_early = _infer_category(clip_eval, category, frames)
        return {
            "schema": 1,
            "status": "fail",
            "pass": False,
            "name": clip_eval.get("name"),
            "category": cat_early,
            "problems": quat_problems + [f"frames: need >= 2 frames for R6 validation (got {n})"],
            "hip_gap_studs": {"max": 0.0, "right": 0.0, "left": 0.0, "outward": 0.0},
            "arm_gap_studs": {"raw": 0.0, "outward": 0.0, "same_side": 0.0},
            "sole_coverage": {},
            "in_hand_worst": None,
            "has_root": isinstance(clip_eval.get("root"), list),
        }
    m = _safe_metrics(clip_eval, rig_obj, frames)
    cat = _infer_category(clip, category, frames)
    ground = float(C.rest_ground(rig_obj, ["Right Leg", "Left Leg"]) or -3.0)
    src = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    is_lib_import = isinstance(src, dict) and str(src.get("kind") or "").lower() == "import"

    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    r_soles = np.array([float((fr["Right Leg"] @ sole_loc)[1]) for fr in frames]) if "Right Leg" in frames[0] else np.full(n, ground)
    l_soles = np.array([float((fr["Left Leg"] @ sole_loc)[1]) for fr in frames]) if "Left Leg" in frames[0] else np.full(n, ground)
    entry_k = max(1, min(6, n // 8))
    entry_sole = float(min(np.min(r_soles[:entry_k]), np.min(l_soles[:entry_k])))
    exit_sole = float(min(np.min(r_soles[-entry_k:]), np.min(l_soles[-entry_k:])))

    problems = quat_problems + list(m.get("problems") or [])

    # Enforce non-static joint motion floor (rot_span >= 1.2 deg for idle_emote, >= 3.0 deg otherwise)
    max_rot_span = 0.0
    for jn in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        fr_j = (joints.get(jn) or {}).get("frames") or []
        if len(fr_j) >= 2:
            qs = np.asarray([f[:4] for f in fr_j], dtype=float)
            qnorms = np.linalg.norm(qs, axis=-1, keepdims=True)
            qs = np.where(qnorms > 1e-9, qs / np.maximum(qnorms, 1e-9), np.array([0.0, 0.0, 0.0, 1.0]))
            dots = np.clip(np.abs(qs @ qs[0]), -1.0, 1.0)
            span_deg = float(np.degrees(2.0 * np.arccos(dots)).max())
            max_rot_span = max(max_rot_span, span_deg)
    min_rot_span = 1.2 if cat == "idle_emote" else 3.0
    if max_rot_span < min_rot_span:
        problems.append(f"static_pose: max joint rotation span {max_rot_span:.2f} deg < {min_rot_span:.1f} deg floor")
    if cat == "acrobatic" and is_lib_import:
        # Check if non-foot ground penetrations are genuine shoulder/body roll contacts >= ground - 1.75
        bad_non_foot = False
        min_up = min((float(fr["Torso"][1, 1]) for fr in frames if "Torso" in fr), default=1.0)
        for fr in frames:
            up_y = float(fr["Torso"][1, 1]) if "Torso" in fr else 1.0
            ty = float(fr["Torso"][1, 3]) if "Torso" in fr else 0.0
            for p in rig_obj.get("sizes", {}):
                if p in ("Right Leg", "Left Leg") or p == rig_obj.get("root") or p not in fr:
                    continue
                low_y = float(C.lowest(rig_obj, p, fr[p]))
                if low_y < ground - 0.08:
                    if not (up_y < 0.72 or ty < -1.10) or low_y < ground - 1.75:
                        bad_non_foot = True
        filtered: list[str] = []
        for prob in problems:
            if prob.startswith("ground penetration:") and not bad_non_foot:
                continue
            if prob.startswith("foot slide") and entry_sole <= ground + 0.12 and exit_sole <= ground + 0.12 and not clip.get("root") and min_up < 0.35:
                continue
            if prob.startswith("pops:"):
                # Exempt library-roll single-frame arm pops <= 125 deg
                pops_list = m.get("pops") or []
                non_exempt = [
                    p for p in pops_list
                    if not ("Arm" in str(p.get("part", "")) and float(p.get("deg") or p.get("angle") or 0.0) <= 125.0)
                ]
                if not non_exempt:
                    continue
            filtered.append(prob)
        problems = filtered

    max_gap, r_gap, l_gap = _measure_hip_gaps(frames)
    outward_gap, upright_gap, mean_inv_ty = _measure_hip_details(frames, ground)
    raw_arm_detach, outward_arm_detach, same_side_arm_detach = _measure_arm_details(frames)
    max_arm_detach = max(outward_arm_detach, same_side_arm_detach if same_side_arm_detach > 0.52 else 0.0)
    inv_leg_splay_deg = _measure_inv_leg_splay_deg(frames)
    dead_tail_ratio = _measure_dead_tail_ratio(clip, frames)
    freeze_tail_ratio = _measure_dead_tail_ratio(clip, frames, deg_s_thresh=10.0, st_s_thresh=0.15)
    air_phase = _air_phase_kind(clip)
    loco = clip.get("locomotion") if isinstance(clip.get("locomotion"), dict) else {}
    intent = src.get("intent") if isinstance(src.get("intent"), dict) else {}
    is_loco = (cat == "locomotion") or bool(loco) or bool(clip.get("loop")) or src.get("generator") in ("loco_pack.py", "r6_loco_synth")
    kind = str(loco.get("kind") or "").lower()
    name_low = (
        f"{clip.get('name', '')} {src.get('prompt', '')} {src.get('archetype', '')} "
        f"{intent.get('archetype', '')} {src.get('clip', '')} {src.get('sequence', '')}"
    ).lower()
    is_aerial = (kind in ("jump", "aerial")) or ("jump" in name_low) or ("aerial" in name_low) or (air_phase in ("jump", "fall"))
    max_torso_y = max((float(fr["Torso"][1, 3]) for fr in frames if "Torso" in fr), default=0.0)
    floor_roll_kw = _has_floor_roll_kw(name_low)
    aerial_flip_kw = (kind in ("jump", "aerial")) or any(
        w in name_low for w in ("flip", "aerial", "backflip", "frontflip", "somersault", "jump")
    )
    is_aerial_flip = (not floor_roll_kw) and (mean_inv_ty > 0.35) and (
        (aerial_flip_kw and max_torso_y >= 0.20)
        or (max_torso_y >= 0.75 and entry_sole <= ground + 0.15 and exit_sole <= ground + 0.15)
    )

    has_sword = isinstance(clip.get("sword"), dict) and bool(clip["sword"].get("tip"))
    try:
        import anim_vision as _AV  # noqa: PLC0415

        _obb_diag = _AV._compute_diagnostics(clip, rig_obj, frames)
        arm_obb_gap = float(_obb_diag.get("arm_obb_gap", 0.0))
        leg_obb_gap = float(_obb_diag.get("leg_obb_gap", 0.0))
    except Exception:
        arm_obb_gap = 0.0
        leg_obb_gap = 0.0

    if cat == "locomotion":
        if outward_gap > 0.75 or leg_obb_gap > 0.25:
            problems.append(f"hip_gap: outward leg detachment {outward_gap:.3f} st / obb {leg_obb_gap:.3f} st")
    elif cat == "acrobatic":
        if outward_gap > 0.55 or upright_gap > 0.60 or leg_obb_gap > 0.30:
            problems.append(f"hip_gap: outward={outward_gap:.3f} st / upright={upright_gap:.3f} st exceeds acrobatic limit")
    else:
        if outward_gap > 0.75 or leg_obb_gap > 0.30 or (not is_lib_import and max_gap > 1.35):
            problems.append(f"hip_gap: max leg detachment {max_gap:.3f} st (outward {outward_gap:.3f} st)")

    if arm_obb_gap > 0.30:
        problems.append(f"arm_gap: visual OBB arm detachment {arm_obb_gap:.3f} st > 0.30 st")
    elif has_sword:
        if outward_arm_detach > 0.75:
            problems.append(f"arm_gap: outward armed arm detachment {outward_arm_detach:.3f} st > 0.75 st")
    elif not is_lib_import and max_arm_detach > 0.52:
        problems.append(f"arm_gap: outward arm detachment {max_arm_detach:.3f} st > 0.52 st")

    sole_cov = _measure_sole_coverage(clip, rig_obj, frames)
    max_sole_cov = max((st["contact_frames"] for st in sole_cov.values()), default=0)
    if cat == "locomotion" and not is_aerial:
        for leg, st in sole_cov.items():
            if st["contact_frames"] < 2:
                problems.append(f"sole_coverage: {leg} has only {st['contact_frames']} floor contact frame(s)")
            if st["foot_phase_air_mismatches"] > 0:
                problems.append(
                    f"foot_phase: {leg} marks {st['foot_phase_air_mismatches']} airborne frame(s) as planted"
                )
    elif cat == "idle_emote":
        for leg, st in sole_cov.items():
            if st["contact_frames"] < 2:
                problems.append(f"sole_coverage: {leg} has only {st['contact_frames']} floor contact frame(s)")
    elif cat == "combat" and not is_aerial:
        if max_sole_cov < 2:
            problems.append(f"sole_coverage: zero grounded foot contact (max {max_sole_cov} frames)")
    elif cat == "acrobatic":
        if air_phase != "fall" and max_sole_cov < 2:
            problems.append(f"sole_coverage: acrobatic move lacks floor contact (max {max_sole_cov} frames)")
        need_grounded_entry = air_phase not in ("fall", "land")
        need_grounded_exit = air_phase not in ("fall", "jump")
        if (need_grounded_entry and entry_sole > ground + 0.12) or (need_grounded_exit and exit_sole > ground + 0.12):
            problems.append(f"sole_coverage: ungrounded entry/exit (entry={entry_sole:.2f}, exit={exit_sole:.2f})")
        def _yaw_err(fr: dict[str, np.ndarray]) -> float:
            if "Torso" not in fr:
                return 0.0
            fwd = fr["Torso"][:3, :3] @ np.array([0.0, 0.0, -1.0], dtype=float)
            return math.degrees(math.atan2(abs(float(fwd[0])), float(-fwd[2])))
        e0, e1 = _yaw_err(frames[0]), _yaw_err(frames[-1])
        if max(e0, e1) > 35.0:
            problems.append(f"facing_drift: entry/exit -Z yaw error {max(e0, e1):.1f} deg > 35.0 deg")
        min_up_y = min((float(fr["Torso"][1, 1]) for fr in frames if "Torso" in fr), default=1.0)
        is_handstand_cartwheel = ("cartwheel" in name_low or "handstand" in name_low) and not floor_roll_kw
        if min_up_y < 0.0 and not is_aerial_flip and not is_handstand_cartwheel:
            if mean_inv_ty > -1.30:
                problems.append(f"hover_inversion: mean inverted Torso Y {mean_inv_ty:.2f} > -1.30 st")
            if inv_leg_splay_deg > 26.0:
                problems.append(f"inv_leg_splay: inverted lateral leg splay {inv_leg_splay_deg:.1f} deg > 26.0 deg")
        if not is_lib_import:
            if air_phase == "fall":
                pass  # mid-air looping cycle has no tail; static_pose enforces liveness
            elif air_phase in ("jump", "land"):
                if freeze_tail_ratio > 0.35:
                    problems.append(f"dead_tail: trailing frozen frames {freeze_tail_ratio:.3f} > 0.35")
            elif dead_tail_ratio > 0.25:
                problems.append(f"dead_tail: trailing quiet frames {dead_tail_ratio:.3f} > 0.25")

    ih_res = None
    sw = clip_eval.get("sword")
    if (
        isinstance(sw, dict)
        and isinstance(sw.get("tip"), list)
        and sw["tip"]
        and all(x is not None for x in sw["tip"])
        and (
            not isinstance(sw.get("grip_path"), list)
            or all(x is not None for x in sw["grip_path"])
        )
    ):
        ih_root = base if os.path.isfile(C.rig_path("r6", base)) else ROOT
        ih_res = IH.read(clip_eval, root=ih_root)
        if ih_res.get("weapon") and float(ih_res.get("worst", 0.0)) > 0.18:
            problems.append(f"in_hand: blade detached by {float(ih_res['worst']):.3f} st (> 0.18)")

    # Hit striker attribution check (do not force on pure dodge/locomotion clips without Hits)
    for ev in clip.get("events") or []:
        if str(ev.get("name", "")).lower() in C.HIT_NAMES and not ev.get("by"):
            problems.append(f"event: Hit at t={ev.get('t')} missing 'by' striker field")

    # Root motion check when directional/travel archetype declared
    intent = src.get("intent") if isinstance(src.get("intent"), dict) else {}
    arch = str(intent.get("archetype") or src.get("archetype") or "")
    direction = str(intent.get("direction") or src.get("direction") or "forward")
    footwork = str(intent.get("footwork") or src.get("footwork") or "default")
    expects_root = (arch == "dodge_dash" or direction in ("left", "right", "backward")) and footwork != "no_step"
    if expects_root:
        rt = clip.get("root")
        if not isinstance(rt, list) or len(rt) != len(clip.get("times") or []):
            problems.append(f"root: travel move ({arch or direction}) missing clip['root'] trajectory")

    return {
        "schema": 1,
        "status": "pass" if not problems else "fail",
        "pass": not problems,
        "name": clip.get("name"),
        "category": cat,
        "problems": problems,
        "hip_gap_studs": {"max": round(max_gap, 4), "right": round(r_gap, 4), "left": round(l_gap, 4), "outward": round(outward_gap, 4)},
        "arm_gap_studs": {"raw": round(raw_arm_detach, 4), "outward": round(outward_arm_detach, 4), "same_side": round(same_side_arm_detach, 4)},
        "sole_coverage": sole_cov,
        "in_hand_worst": round(float(ih_res["worst"]), 4) if ih_res and ih_res.get("weapon") else None,
        "has_root": isinstance(clip.get("root"), list),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cat_arg = None
    if "--category" in args:
        idx = args.index("--category")
        if idx + 1 >= len(args):
            print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: validate_r6.py <clip.json> [--category <cat>]"}))
            return 2
        cat_arg = args[idx + 1]
        args = args[:idx] + args[idx + 2 :]
    if not args:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: validate_r6.py <clip.json> [--category <cat>]"}))
        return 2
    clip = C.load_clip(args[0])
    rep = validate_clip(clip, category=cat_arg, root=ROOT)
    print(json.dumps(rep, indent=1))
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
