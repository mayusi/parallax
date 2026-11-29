"""action_director.py — Closed-loop self-refining Action Director for zero-iteration combat quality.

Eliminates manual keyframe micromanagement by turning a concise prompt or move intent
(e.g. "heavy overhead greatsword cleave", "aggressive katana diagonal kesa", "spinning roundhouse kick")
into a stylistically strong, gate-verified animation on first generation:
1. Parses intent & weapon/style parameters across rich biomechanical archetypes.
2. Authors canonical ``assets/rigs/R6_IK.blend`` controller keys (wide stance, torso coil,
   hip lead, clear negative-space weapon arc, asymmetrical guard/off-hand) or R15 2-bone IK.
3. Solves via ``R6_IK.blend`` (with calibrated Tier 0 CPU fallback) and polishes spacing
   via ``combat_polish.py`` (anticipation hold -> 2..4f snap -> hitstop -> smear arcs).
4. Runs all 4 objective critics (``clip.metrics``, ``check_silhouette``,
   ``check_kinetic_coupling``, ``check_blade_arc``) in a closed loop and automatically
   repairs any silhouette burial, arm-only swing, stilt posture, or arc flaw before returning.

CLI:
    python kit/anim/action_director.py "<prompt>" --out <clip.json>
        [--rig R6|R15] [--style aggressive|heavy|snappy|proper|calm]
        [--pose-out <Name>.pose.json] [--blend-out <Name>.r6.blend] [--r6-backend auto|blender|cpu]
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
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import combat_polish as CP  # noqa: E402
import ik_solver as IK  # noqa: E402
import in_hand as IH  # noqa: E402
import r6_native_synth as RNS  # noqa: E402
import rig_schema as RS  # noqa: E402
import silhouette_gate as SG  # noqa: E402

ARCHETYPES: dict[str, dict[str, Any]] = RNS.NATIVE_ARCHETYPES
ARCHETYPES.setdefault("roundhouse_kick", RNS.NATIVE_ARCHETYPES["spinning_kick"])

STYLE_MODIFIERS: dict[str, dict[str, Any]] = RNS.NATIVE_STYLE_MODIFIERS


_UNSUPPORTED_LOCO_WORDS = (
    "crawl", "swim", "climb", "sit", "dance", "walk", "jog", "run", "sprint", "idle", "backpedal",
)


def _match_archetype_clause(clause_low: str) -> tuple[str | None, str | None]:
    """Match one clause to a combat archetype or report an unsupported request."""
    if any(w in clause_low for w in ("kick", "roundhouse")):
        return "roundhouse_kick", None
    if any(w in clause_low for w in ("boxing", "jab", "hook", "combo")):
        return "boxing_combo", None
    if any(w in clause_low for w in ("overhead", "cleave", "slam", "smash", "chop")):
        return "overhead_cleave", None
    if any(w in clause_low for w in ("sweep", "horizontal", "wide", "spin slash")):
        return "horizontal_sweep", None
    if any(w in clause_low for w in ("rising", "upper slash", "kiriage", "upward")):
        return "rising_slash", None
    if any(w in clause_low for w in ("thrust", "stab", "lunge", "pierce")):
        return "thrust_lunge", None
    if any(w in clause_low for w in ("parry", "counter", "deflect", "block")):
        return "parry_counter", None
    if any(w in clause_low for w in ("uppercut", "punch")):
        return "uppercut", None
    if any(w in clause_low for w in ("dodge", "dash", "evade", "step")):
        return "dodge_dash", None
    if any(w in clause_low for w in ("kesa", "diagonal", "slash", "cut", "katana", "sword", "greatsword")):
        return "diagonal_kesa", None
    bad = [w for w in _UNSUPPORTED_LOCO_WORDS if re.search(rf"\b{re.escape(w)}\b", clause_low)]
    if bad:
        return None, f"unsupported non-combat action: {' '.join(bad)}"
    if clause_low.strip():
        return None, f"unrecognized combat action clause: {clause_low.strip()}"
    return None, None


def parse_intent(prompt_or_spec: str | dict[str, Any]) -> dict[str, Any]:
    """Parse natural-language prompt or dict into normalized Action Director parameters."""
    if isinstance(prompt_or_spec, dict):
        spec = dict(prompt_or_spec)
        prompt = str(spec.get("prompt", ""))
    else:
        prompt = str(prompt_or_spec)
        spec = {}

    low = prompt.lower()
    clauses = [c.strip() for c in re.split(r"\b(?:then|into)\b|->|;", low) if c.strip()]
    seq_arches: list[str] = []
    unsupported: list[str] = list(spec.get("unsupported") or [])

    if spec.get("archetype"):
        archetype = str(spec["archetype"])
        seq_arches = [str(s) for s in (spec.get("sequence") or [archetype])]
    else:
        for cl in (clauses or [low]):
            arch_hit, bad_reason = _match_archetype_clause(cl)
            if arch_hit:
                seq_arches.append(arch_hit)
            elif bad_reason:
                unsupported.append(bad_reason)
        if seq_arches:
            archetype = seq_arches[0]
        else:
            archetype = "diagonal_kesa"
            if low.strip() and not unsupported:
                unsupported.append(f"unsupported prompt: {prompt.strip()}")

    if archetype not in ARCHETYPES:
        raise ValueError(f"Unknown archetype {archetype!r}")

    style = spec.get("style")
    if not style:
        if any(w in low for w in ("heavy", "greatsword", "brutal", "crush", "colossal")):
            style = "heavy"
        elif any(w in low for w in ("aggressive", "fierce", "fast", "anime")):
            style = "aggressive"
        elif any(w in low for w in ("snappy", "quick", "light", "rapid")):
            style = "snappy"
        elif any(w in low for w in ("calm", "measured", "gentle")):
            style = "calm"
        else:
            style = "proper"
    if style not in STYLE_MODIFIERS:
        style = "proper"

    handedness = str(spec.get("handedness") or "").lower()
    if handedness not in ("left", "right"):
        if re.search(r"\b(left[- ]handed|left[- ]hand|southpaw|left[- ]leg|left[- ]side)\b", low):
            handedness = "left"
        else:
            handedness = "right"

    low_nodir_hand = re.sub(r"\b(left|right)[- ]?(handed|hand|leg|side)\b", " ", low)
    direction = str(spec.get("direction") or "").lower()
    if direction not in ("left", "right", "backward", "forward"):
        if re.search(r"\b(?:dodge|dash|evade|step|strafe|move|sidestep)\s+left\b|\bleftward\b|\bleft\b", low_nodir_hand):
            direction = "left"
        elif re.search(r"\b(?:dodge|dash|evade|step|strafe|move|sidestep)\s+right\b|\brightward\b|\bright\b", low_nodir_hand):
            direction = "right"
        elif re.search(r"\b(backward|backwards|retreat|step\s+back|back\s+step|dodge\s+back|dash\s+back)\b", low_nodir_hand):
            direction = "backward"
        else:
            direction = "forward"

    footwork = str(spec.get("footwork") or "").lower()
    if footwork not in ("no_step", "step_forward", "step_back", "default"):
        if re.search(r"\b(no[- ]step|without\s+(?:a\s+)?step|planted|stationary|in[- ]place)\b", low):
            footwork = "no_step"
        elif re.search(r"\b(forward[- ]step|step[- ]forward|with\s+(?:a\s+)?(?:forward\s+)?step|lunge[- ]step)\b", low):
            footwork = "step_forward"
        elif re.search(r"\b(step[- ]back|back[- ]step|retreat[- ]step)\b", low):
            footwork = "step_back"
        else:
            footwork = "default"

    base = ARCHETYPES[archetype]
    weapon = copy.deepcopy(base.get("weapon"))
    if spec.get("weapon") is not None:
        weapon = copy.deepcopy(spec["weapon"])
    elif weapon is not None and any(w in low for w in ("greatsword", "claymore", "axe")):
        weapon["blade"] = 4.8
        weapon["kind"] = "greatsword"
    elif weapon is not None and "katana" in low:
        weapon["kind"] = "katana"

    strike_limb = spec.get("strike_limb")
    if not strike_limb:
        if weapon is not None:
            strike_limb = "Blade"
        elif archetype in ("roundhouse_kick", "spinning_kick"):
            strike_limb = "Left Leg" if handedness == "left" else "Right Leg"
        elif base.get("striker"):
            st = str(base["striker"])
            if handedness == "left":
                st = st.replace("Right", "Left") if "Right" in st else st
            strike_limb = st

    name = str(spec.get("name") or "".join(w.capitalize() for w in re.findall(r"[a-zA-Z0-9]+", prompt)[:4]) or archetype.title().replace("_", ""))
    return {
        "name": name,
        "prompt": prompt,
        "archetype": archetype,
        "sequence": seq_arches if len(seq_arches) >= 2 else None,
        "style": style,
        "handedness": handedness,
        "direction": direction,
        "footwork": footwork,
        "strike_limb": strike_limb,
        "unsupported": unsupported,
        "rig": str(spec.get("rig", "R6")).upper(),
        "fps": int(spec.get("fps", 60)),
        "weapon": weapon,
        "two_hand": bool(spec.get("two_hand", base.get("two_hand", False) and weapon is not None)),
    }


def _unit(v: np.ndarray | list[float]) -> np.ndarray:
    a = np.asarray(v, dtype=float)
    n = float(np.linalg.norm(a))
    return a / n if n > 1e-9 else np.zeros_like(a)


def build_pose_spec(intent: dict[str, Any]) -> dict[str, Any]:
    """Build a canonical ``assets/rigs/R6_IK.blend`` controller spec via ``r6_native_synth``."""
    spec = RNS.build_native_pose_spec(
        intent["archetype"],
        name=intent["name"],
        style=intent["style"],
        fps=int(intent["fps"]),
        weapon=intent.get("weapon"),
        two_hand=intent.get("two_hand"),
        handedness=str(intent.get("handedness", "right")),
        direction=str(intent.get("direction", "forward")),
        footwork=str(intent.get("footwork", "default")),
        sequence=intent.get("sequence"),
        strike_limb=intent.get("strike_limb"),
    )
    spec["source"] = {
        **(spec.get("source") or {}),
        "kind": "action_director",
        "archetype": intent["archetype"],
        "style": intent["style"],
        "handedness": intent.get("handedness", "right"),
        "direction": intent.get("direction", "forward"),
        "footwork": intent.get("footwork", "default"),
        "sequence": intent.get("sequence"),
        "unsupported": list(intent.get("unsupported") or []),
        "intent": {
            "archetype": intent["archetype"],
            "sequence": intent.get("sequence"),
            "handedness": intent.get("handedness", "right"),
            "direction": intent.get("direction", "forward"),
            "footwork": intent.get("footwork", "default"),
            "strike_limb": intent.get("strike_limb"),
            "unsupported": list(intent.get("unsupported") or []),
        },
    }
    return spec


def _pose_spec_to_r15_clip(pose_spec: dict[str, Any], root: str = ".") -> dict[str, Any]:
    """Solve a controller ``pose_spec`` directly onto ``kit/anim/rigs/r15.json`` via 2-bone IK."""
    schema = RS.load_schema("R15", root=root)
    fps = int(pose_spec.get("fps", 60))
    keys = IK._merge_r6_keys(pose_spec, fps)
    f_end = int(math.ceil(keys[-1]["f"] - 1e-6))
    times = [round(f / fps, 6) for f in range(f_end + 1)]
    down = np.array([0.0, -1.0, 0.0], dtype=float)
    hrp_y = schema.hrp_height
    ankle_to_sole = abs(schema.ground_y - schema.chains["right_leg"].rest_pivots[2][1])

    def _soft_clamp_reach(piv: np.ndarray, tgt: np.ndarray, total_len: float) -> np.ndarray:
        vec = tgt - piv
        dist = float(np.linalg.norm(vec))
        soft_start = 0.72 * total_len
        hard_max = 0.94 * total_len
        if dist <= soft_start or dist < 1e-6:
            return tgt
        da = hard_max - soft_start
        eff = soft_start + da * (1.0 - math.exp(-(dist - soft_start) / da))
        return piv + vec * (eff / dist)

    def sample_key(fq: float) -> dict[str, Any]:
        fc = max(keys[0]["f"], min(keys[-1]["f"], fq))
        for a, b in zip(keys, keys[1:]):
            if a["f"] <= fc <= b["f"]:
                span = max(b["f"] - a["f"], 1e-9)
                u = IK._eval_ease(a.get("ease", "bezier"), (fc - a["f"]) / span)
                return IK._interp_dict(a, b, u)
        return keys[-1]

    r15_joints = (
        "LowerTorso", "UpperTorso", "Head",
        "RightUpperArm", "RightLowerArm", "RightHand",
        "LeftUpperArm", "LeftLowerArm", "LeftHand",
        "RightUpperLeg", "RightLowerLeg", "RightFoot",
        "LeftUpperLeg", "LeftLowerLeg", "LeftFoot",
    )
    frames: dict[str, list[list[float]]] = {j: [] for j in r15_joints}
    sword = pose_spec.get("sword")
    tips, grips, edges = [], [], []
    gp = float(sword.get("grip_pitch", 0.0)) if sword else 0.0
    spacing = float(sword.get("spacing", 0.75)) if sword else 0.75
    blade_len = float(sword.get("blade", 4.2)) if sword else 0.0
    root_track: list[list[float]] = []
    prev_arm_pole: dict[str, np.ndarray] = {}

    for f in range(f_end + 1):
        k = sample_key(float(f))
        r = k.get("root") or {}
        rp = RS.stage_to_char(r.get("pos", [0.0, 0.0, 0.0]))
        r_turn = float(r.get("turn", 0.0))
        rq = C.mat_quat(C.euler_mat((0.0, -r_turn, 0.0))) if abs(r_turn) > 1e-4 else [0.0, 0.0, 0.0, 1.0]
        root_track.append(rq + [round(float(rp[0]), 5), 0.0, round(float(rp[2]), 5)])

        b = k["body"]
        lean, turn, tilt = float(b.get("lean", 0.0)), float(b.get("turn", 0.0)), float(b.get("tilt", 0.0))
        bp = b.get("pos", [0.0, 0.0, 0.0])
        dx_ch, dy_ch, dz_ch = float(bp[0]), float(np.clip(bp[1] * 0.55, -0.26, 0.4)), -float(bp[2])

        R_torso = C.euler_mat((-lean * 0.45, -turn, -tilt * 0.45))
        R_upper = C.euler_mat((-lean * 0.55, 0.0, -tilt * 0.55))
        R_head = C.euler_mat((lean * 0.35, turn * 0.25, tilt * 0.35))
        frames["LowerTorso"].append(C.mat_quat(R_torso) + [round(dx_ch, 5), round(dy_ch, 5), round(dz_ch, 5)])
        frames["UpperTorso"].append(C.mat_quat(R_upper) + [0.0, 0.0, 0.0])
        frames["Head"].append(C.mat_quat(R_head) + [0.0, 0.0, 0.0])

        R_chest = R_torso @ R_upper
        pelvis_ch = np.array([dx_ch, schema.rest_pos["LowerTorso"][1] + dy_ch, dz_ch], dtype=float)
        chest_ch = pelvis_ch + R_torso @ (schema.rest_pos["UpperTorso"] - schema.rest_pos["LowerTorso"])

        def _transport_pole(key: str, sh_piv: np.ndarray, tgt: np.ndarray, sign_x: float) -> np.ndarray:
            u_loc = _unit(R_chest.T @ (tgt - sh_piv))
            base_pole = np.array([0.85 * sign_x, -0.25, 0.45], dtype=float)
            base_perp = base_pole - float(np.dot(base_pole, u_loc)) * u_loc
            if key not in prev_arm_pole:
                if float(np.linalg.norm(base_perp)) < 0.35:
                    fb = np.array([0.0, -0.45, 0.89], dtype=float)
                    base_perp = fb - float(np.dot(fb, u_loc)) * u_loc
                p_perp = _unit(base_perp)
            else:
                prev_p = prev_arm_pole[key]
                p_perp = _unit(prev_p - float(np.dot(prev_p, u_loc)) * u_loc)
                bp_norm = float(np.linalg.norm(base_perp))
                if bp_norm >= 0.45:
                    bp_u = base_perp / bp_norm
                    if float(np.dot(bp_u, p_perp)) > 0.2:
                        p_perp = _unit(0.75 * p_perp + 0.25 * bp_u)
            prev_arm_pole[key] = p_perp
            return R_chest @ p_perp

        ra = k["right_arm"]
        la = k["left_arm"]
        left_primary = (isinstance(la, dict) and "blade" in la) or (ra == "hilt" or (isinstance(ra, dict) and "on_blade" in ra))

        if left_primary:
            l_ch = schema.chains["left_arm"]
            l_sh_piv = chest_ch + R_chest @ (l_ch.rest_pivots[0] - schema.rest_pos["UpperTorso"])
            lh_tgt = RS.stage_to_char(la["hand"], hrp_y=hrp_y) if isinstance(la, dict) and "hand" in la else chest_ch + [-1.2, -0.5, -0.8]
            lh_tgt = _soft_clamp_reach(l_sh_piv, lh_tgt, float(l_ch.bone_lengths[0] + l_ch.bone_lengths[1]))
            l_sol = IK.solve_two_bone_ik(
                l_sh_piv, lh_tgt, l_ch.bone_lengths[0], l_ch.bone_lengths[1],
                pole_vec=_transport_pole("left_arm", l_sh_piv, lh_tgt, -1.0), rest_upper_dir=down, rest_lower_dir=down,
            )
            frames["LeftUpperArm"].append(C.mat_quat(R_chest.T @ l_sol["R_upper"]) + [0.0, 0.0, 0.0])
            frames["LeftLowerArm"].append(C.mat_quat(l_sol["R_upper"].T @ l_sol["R_lower"]) + [0.0, 0.0, 0.0])
            frames["LeftHand"].append([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])

            if sword is not None and isinstance(la, dict) and "blade" in la:
                b_ch = _unit(RS.stage_to_char(la["blade"]))
                hand_w = l_sol["end_pos"]
                grips.append([round(float(v), 4) for v in (hand_w - b_ch * (spacing * 0.5))])
                tips.append([round(float(v), 4) for v in (hand_w + b_ch * (blade_len + 0.36))])
                edges.append([round(float(v), 4) for v in _unit(np.cross(b_ch, [0.0, 1.0, 0.0]) if abs(b_ch[1]) < 0.9 else [1.0, 0.0, 0.0])])
                hilt_tgt = hand_w - b_ch * spacing
            else:
                hilt_tgt = RS.stage_to_char(ra["hand"], hrp_y=hrp_y) if isinstance(ra, dict) and "hand" in ra else chest_ch + [1.0, -0.4, -0.6]

            is_hilt = ra == "hilt" or (isinstance(ra, dict) and "on_blade" in ra)
            rh_tgt = hilt_tgt if is_hilt else (RS.stage_to_char(ra["hand"], hrp_y=hrp_y) if isinstance(ra, dict) and "hand" in ra else chest_ch + [1.0, -0.4, -0.6])
            r_ch = schema.chains["right_arm"]
            r_sh_piv = chest_ch + R_chest @ (r_ch.rest_pivots[0] - schema.rest_pos["UpperTorso"])
            rh_tgt = _soft_clamp_reach(r_sh_piv, rh_tgt, float(r_ch.bone_lengths[0] + r_ch.bone_lengths[1]))
            r_sol = IK.solve_two_bone_ik(
                r_sh_piv, rh_tgt, r_ch.bone_lengths[0], r_ch.bone_lengths[1],
                pole_vec=_transport_pole("right_arm", r_sh_piv, rh_tgt, 1.0), rest_upper_dir=down, rest_lower_dir=down,
            )
            frames["RightUpperArm"].append(C.mat_quat(R_chest.T @ r_sol["R_upper"]) + [0.0, 0.0, 0.0])
            frames["RightLowerArm"].append(C.mat_quat(r_sol["R_upper"].T @ r_sol["R_lower"]) + [0.0, 0.0, 0.0])
            frames["RightHand"].append([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])
        else:
            rh_tgt = RS.stage_to_char(ra["hand"], hrp_y=hrp_y) if isinstance(ra, dict) and "hand" in ra else chest_ch + [1.2, -0.5, -0.8]
            r_ch = schema.chains["right_arm"]
            r_sh_piv = chest_ch + R_chest @ (r_ch.rest_pivots[0] - schema.rest_pos["UpperTorso"])
            rh_tgt = _soft_clamp_reach(r_sh_piv, rh_tgt, float(r_ch.bone_lengths[0] + r_ch.bone_lengths[1]))
            r_sol = IK.solve_two_bone_ik(
                r_sh_piv, rh_tgt, r_ch.bone_lengths[0], r_ch.bone_lengths[1],
                pole_vec=_transport_pole("right_arm", r_sh_piv, rh_tgt, 1.0), rest_upper_dir=down, rest_lower_dir=down,
            )
            frames["RightUpperArm"].append(C.mat_quat(R_chest.T @ r_sol["R_upper"]) + [0.0, 0.0, 0.0])
            frames["RightLowerArm"].append(C.mat_quat(r_sol["R_upper"].T @ r_sol["R_lower"]) + [0.0, 0.0, 0.0])
            frames["RightHand"].append([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])

            if sword is not None and isinstance(ra, dict) and "blade" in ra:
                b_ch = _unit(RS.stage_to_char(ra["blade"]))
                hand_w = r_sol["end_pos"]
                grips.append([round(float(v), 4) for v in (hand_w - b_ch * (spacing * 0.5))])
                tips.append([round(float(v), 4) for v in (hand_w + b_ch * (blade_len + 0.36))])
                edges.append([round(float(v), 4) for v in _unit(np.cross(b_ch, [0.0, 1.0, 0.0]) if abs(b_ch[1]) < 0.9 else [1.0, 0.0, 0.0])])
                hilt_tgt = hand_w - b_ch * spacing
            else:
                hilt_tgt = RS.stage_to_char(la["hand"], hrp_y=hrp_y) if isinstance(la, dict) and "hand" in la else chest_ch + [-1.0, -0.4, -0.6]

            is_hilt = la == "hilt" or (isinstance(la, dict) and "on_blade" in la)
            lh_tgt = hilt_tgt if is_hilt else (RS.stage_to_char(la["hand"], hrp_y=hrp_y) if isinstance(la, dict) and "hand" in la else chest_ch + [-1.0, -0.4, -0.6])
            l_ch = schema.chains["left_arm"]
            l_sh_piv = chest_ch + R_chest @ (l_ch.rest_pivots[0] - schema.rest_pos["UpperTorso"])
            lh_tgt = _soft_clamp_reach(l_sh_piv, lh_tgt, float(l_ch.bone_lengths[0] + l_ch.bone_lengths[1]))
            l_sol = IK.solve_two_bone_ik(
                l_sh_piv, lh_tgt, l_ch.bone_lengths[0], l_ch.bone_lengths[1],
                pole_vec=_transport_pole("left_arm", l_sh_piv, lh_tgt, -1.0), rest_upper_dir=down, rest_lower_dir=down,
            )
            frames["LeftUpperArm"].append(C.mat_quat(R_chest.T @ l_sol["R_upper"]) + [0.0, 0.0, 0.0])
            frames["LeftLowerArm"].append(C.mat_quat(l_sol["R_upper"].T @ l_sol["R_lower"]) + [0.0, 0.0, 0.0])
            frames["LeftHand"].append([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])

        for fkey, ch_key, u_name, l_name, f_name in (
            ("right_foot", "right_leg", "RightUpperLeg", "RightLowerLeg", "RightFoot"),
            ("left_foot", "left_leg", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot"),
        ):
            ch = schema.chains[ch_key]
            hip_piv = pelvis_ch + R_torso @ (ch.rest_pivots[0] - schema.rest_pos["LowerTorso"])
            fspec = k[fkey]
            at_xz = fspec.get("at", [0.5 if fkey == "right_foot" else -0.5, 0.0])
            lift = float(fspec.get("lift", 0.0))
            fturn = float(fspec.get("turn", 0.0))
            ankle_st = np.array([float(at_xz[0]), lift + ankle_to_sole, float(at_xz[1])], dtype=float)
            sol = IK.solve_two_bone_ik(
                hip_piv,
                RS.stage_to_char(ankle_st, hrp_y=hrp_y),
                ch.bone_lengths[0],
                ch.bone_lengths[1],
                pole_vec=R_torso @ np.array([0.0, 0.0, -1.0]),
                rest_upper_dir=down,
                rest_lower_dir=down,
                foot_floor_y=schema.ground_y + ankle_to_sole,
            )
            frames[u_name].append(C.mat_quat(R_torso.T @ sol["R_upper"]) + [0.0, 0.0, 0.0])
            frames[l_name].append(C.mat_quat(sol["R_upper"].T @ sol["R_lower"]) + [0.0, 0.0, 0.0])
            R_fw = C.euler_mat((0.0, -fturn, 0.0))
            frames[f_name].append(C.mat_quat(sol["R_lower"].T @ R_fw) + [0.0, 0.0, 0.0])

    events = []
    for e in pose_spec.get("events") or []:
        t = float(e["f"]) / fps if "f" in e else float(e["t"])
        ev_d: dict[str, Any] = {"name": e["name"], "t": round(t, 6)}
        if "by" in e:
            ev_d["by"] = "RightFoot" if e["by"] == "Right Leg" else ("LeftFoot" if e["by"] == "Left Leg" else e["by"])
        events.append(ev_d)

    clip: dict[str, Any] = {
        "schema": 1,
        "name": pose_spec.get("name", "DirectedR15"),
        "rig": "R15",
        "fps": fps,
        "duration": times[-1],
        "loop": False,
        "priority": pose_spec.get("priority", "Action"),
        "joints": {k: {"frames": v} for k, v in frames.items()},
        "times": times,
        "events": events,
        "source": pose_spec.get("source", {"kind": "action_director_r15"}),
    }
    has_root_motion = any(
        abs(rt[4]) > 1e-4 or abs(rt[6]) > 1e-4 or abs(rt[1]) > 1e-4
        for rt in root_track
    )
    if has_root_motion:
        clip["root"] = root_track
    if sword is not None and tips:
        clip["sword"] = {
            "length": blade_len + 0.36 + spacing / 2.0,
            "grip": spacing,
            "tip": tips,
            "grip_path": grips,
            "edge": edges,
            **({"kind": str(sword["kind"])} if sword.get("kind") else {}),
        }

    # Guard against calf-box ground penetration when knees bend over thin R15 feet:
    # if LowerLeg bottom dips below ground_y - 0.025, nudge LowerTorso Y up and re-solve legs.
    rig_r15 = C.load_rig("R15", root=root)
    n_f = len(times)
    for _pass in range(2):
        check_frames = C.world_frames(clip, rig_r15)
        fixed_any = False
        min_allowed = schema.ground_y - 0.025
        for i in range(n_f):
            low_calf = min(
                C.lowest(rig_r15, "RightLowerLeg", check_frames[i]["RightLowerLeg"]),
                C.lowest(rig_r15, "LeftLowerLeg", check_frames[i]["LeftLowerLeg"]),
            )
            if low_calf < min_allowed:
                fixed_any = True
                lt_fr = clip["joints"]["LowerTorso"]["frames"][i]
                lt_fr[5] = round(float(lt_fr[5]) + (min_allowed - low_calf) + 0.005, 5)
        if not fixed_any:
            break
        out_frames = C.world_frames(clip, rig_r15)
        for i in range(n_f):
            k = sample_key(float(i))
            M_lt_ch = out_frames[i]["LowerTorso"]
            R_torso = M_lt_ch[:3, :3]
            pelvis_ch = M_lt_ch[:3, 3]
            for fkey, ch_key, u_name, l_name, f_name in (
                ("right_foot", "right_leg", "RightUpperLeg", "RightLowerLeg", "RightFoot"),
                ("left_foot", "left_leg", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot"),
            ):
                ch = schema.chains[ch_key]
                hip_piv = pelvis_ch + R_torso @ (ch.rest_pivots[0] - schema.rest_pos["LowerTorso"])
                fspec = k[fkey]
                at_xz = fspec.get("at", [0.5 if fkey == "right_foot" else -0.5, 0.0])
                lift = float(fspec.get("lift", 0.0))
                fturn = float(fspec.get("turn", 0.0))
                ankle_st = np.array([float(at_xz[0]), lift + ankle_to_sole, float(at_xz[1])], dtype=float)
                sol = IK.solve_two_bone_ik(
                    hip_piv,
                    RS.stage_to_char(ankle_st, hrp_y=hrp_y),
                    ch.bone_lengths[0],
                    ch.bone_lengths[1],
                    pole_vec=R_torso @ np.array([0.0, 0.0, -1.0]),
                    rest_upper_dir=down,
                    rest_lower_dir=down,
                    foot_floor_y=schema.ground_y + ankle_to_sole,
                )
                clip["joints"][u_name]["frames"][i] = C.mat_quat(R_torso.T @ sol["R_upper"]) + [0.0, 0.0, 0.0]
                clip["joints"][l_name]["frames"][i] = C.mat_quat(sol["R_upper"].T @ sol["R_lower"]) + [0.0, 0.0, 0.0]
                R_fw = C.euler_mat((0.0, -fturn, 0.0))
                clip["joints"][f_name]["frames"][i] = C.mat_quat(sol["R_lower"].T @ R_fw) + [0.0, 0.0, 0.0]
    return clip


def solve_pose_spec(
    pose_spec: dict[str, Any],
    rig: str = "R6",
    r6_backend: str = "auto",
    save_blend_path: str | None = None,
    polish_weight: str = "medium",
    root: str = ".",
) -> dict[str, Any]:
    """Solve ``pose_spec`` onto ``assets/rigs/R6_IK.blend`` (or R15) and apply combat polish."""
    rig_up = str(rig).upper()
    if rig_up == "R15":
        raw_clip = _pose_spec_to_r15_clip(pose_spec, root=root)
        rig_obj = C.load_rig("R15", root=root)
    else:
        bl = IK.find_blender() if r6_backend in ("auto", "blender") else None
        blend_exists = os.path.isfile(os.path.join(root, "assets", "rigs", "R6_IK.blend"))
        if r6_backend == "blender" and (bl is None or not blend_exists):
            raise FileNotFoundError("Blender or assets/rigs/R6_IK.blend missing for r6_backend='blender'")
        if bl is not None and blend_exists and r6_backend != "cpu":
            raw_clip = IK.solve_r6_blend(pose_spec, save_blend_path=save_blend_path, root=root, blender_bin=bl)
        else:
            raw_clip = IK.solve_r6_softik_cpu(pose_spec, root=root)
        rig_obj = C.load_rig("R6", root=root)

    if pose_spec.get("two_hand"):
        raw_clip["two_hand"] = True
    src_meta = pose_spec.get("source") or {}
    if src_meta.get("native_timed"):
        raw_clip["source"] = {**(raw_clip.get("source") or {}), **src_meta}
        RNS._stamp_step_events(raw_clip, pose_spec)
        return raw_clip
    polished = CP.retime_combat(raw_clip, {"weight": polish_weight}, rig=rig_obj)
    return polished


def evaluate_clip(clip: dict[str, Any], rig_name: str = "R6", root: str = ".") -> dict[str, Any]:
    """Run all objective critics + Pro-R6 Multi-Modal AI Vision on a clip."""
    rig_obj = C.load_rig(rig_name, root=root)
    m = C.metrics(clip, rig_obj)
    frames = C.world_frames(clip, rig_obj)
    sil = SG.check_silhouette(clip, rig_obj, frames=frames)
    kin = SG.check_kinetic_coupling(clip, rig_obj, frames=frames)
    arc = SG.check_blade_arc(clip)

    # Anti-stilt guard even on non-sword combat kicks/punches
    stilt_problems: list[str] = []
    torso_name = "Torso" if rig_name.upper() == "R6" else "LowerTorso"
    if torso_name in frames[0] and torso_name in rig_obj.get("rest", {}):
        rest_y = float(rig_obj["rest"][torso_name][1])
        drops = np.array([rest_y - float(fr[torso_name][1, 3]) for fr in frames], dtype=float)
        min_drop = 0.14 if rig_name.upper() == "R6" else 0.11
        if float(drops.max()) < min_drop and str(clip.get("source", {}).get("archetype", "")) != "uppercut":
            stilt_problems.append(f"stilts: max torso crouch drop {float(drops.max()):.3f} < {min_drop:.2f} studs")

    vision: dict[str, Any] | None = AV.score_clip(clip, rig=rig_obj, root=root)
    vision_problems: list[str] = []
    if rig_name.upper() == "R6":
        for fl in vision.get("flags") or []:
            tag = fl.split("(")[0]
            if tag in (
                "BLOB_SILHOUETTE",
                "CRAMPED_SILHOUETTE",
                "LOW_LINE_OF_ACTION",
                "WEAK_KICK",
                "STATIC_FEET",
                "F0_VELOCITY_SPIKE",
                "WINDUP_VELOCITY_SPIKE",
                "LEG_SELF_CLIP",
            ):
                vision_problems.append(f"vision:{fl}")
        if vision.get("verdict") == "FAIL" and not vision_problems:
            vision_problems.append(f"vision:FAIL(overall={vision.get('overall')})")

    intent_problems: list[str] = []
    src_meta = clip.get("source") or {}
    unsup = src_meta.get("unsupported") or (src_meta.get("intent") or {}).get("unsupported") or []
    if unsup:
        intent_problems.append(f"intent:unsupported({'; '.join(str(x) for x in unsup)})")

    weapon_problems: list[str] = []
    if rig_name.upper() == "R6" and isinstance(clip.get("sword"), dict) and clip["sword"].get("tip"):
        try:
            ih = IH.read(clip)
            if ih.get("weapon") and float(ih.get("worst", 0.0)) > 0.18:
                weapon_problems.append(f"in_hand: weapon loose from grip by {float(ih['worst']):.2f} st")
        except Exception as exc:
            weapon_problems.append(f"in_hand: {exc}")

    problems = (
        list(m["problems"])
        + list(sil["problems"])
        + list(kin["problems"])
        + list(arc["problems"])
        + stilt_problems
        + vision_problems
        + intent_problems
        + weapon_problems
    )
    return {
        "pass": not problems,
        "problems": problems,
        "metrics": {"feet": m.get("feet"), "fastest": m.get("fastest")},
        "silhouette": sil,
        "kinetic": kin,
        "blade_arc": arc,
        "vision": vision,
    }


def _refine_pose_spec(pose_spec: dict[str, Any], problems: list[str], rig: str = "R6") -> tuple[dict[str, Any], list[str]]:
    """Deterministically repair pose_spec keys to resolve critic failures."""
    spec = copy.deepcopy(pose_spec)
    keys = spec["keys"]
    fixes: list[str] = []
    joined = " | ".join(problems).lower()
    mid_lo = 1
    mid_hi = max(mid_lo + 1, len(keys) - 1)

    if "arm-only swing" in joined or "torso yaw" in joined or "turn rate" in joined:
        # Coil deeper in anticipation, sweep further in active/follow
        for idx, k in enumerate(keys[mid_lo:mid_hi], start=mid_lo):
            delta = 18.0 if idx <= len(keys) // 2 - 1 else -18.0
            k["body"]["turn"] = round(float(k["body"].get("turn", 0.0)) + delta, 2)
        fixes.append("amplified hip->torso windup & follow yaw")

    if "stilt" in joined or "crouch" in joined:
        drop_val = -0.45 if rig.upper() == "R6" else -0.22
        for k in keys[mid_lo:mid_hi]:
            k["body"]["pos"][1] = round(min(float(k["body"]["pos"][1]) - 0.14, drop_val), 3)
        fixes.append("deepened and sustained crouch stance across strike keys")

    if "silhouette" in joined:
        for idx, k in enumerate(keys[mid_lo:mid_hi], start=mid_lo):
            sign = 1.0 if idx <= len(keys) // 2 - 1 else -1.0
            k["body"]["turn"] = round(float(k["body"].get("turn", 0.0)) + sign * 10.0, 2)
            ra = k.get("right_arm")
            if isinstance(ra, dict) and "hand" in ra:
                ra["hand"][0] = round(float(ra["hand"][0]) + sign * 0.25, 3)
                ra["hand"][2] = round(float(ra["hand"][2]) + 0.15, 3)
        fixes.append("opened camera-facing negative space on arm/blade keys")

    if "blade arc" in joined or "sweep" in joined or "plane" in joined:
        b_keys = [k for k in keys if isinstance(k.get("right_arm"), dict) and "blade" in k["right_arm"]]
        if len(b_keys) >= 3:
            b0 = _unit(b_keys[1]["right_arm"]["blade"])
            b1 = _unit(b_keys[min(len(b_keys) - 2, 3)]["right_arm"]["blade"])
            # Widen separation on cut plane if too narrow
            b_keys[1]["right_arm"]["blade"] = [round(float(v), 4) for v in _unit(b0 + np.array([0.45, 0.35, -0.35]))]
            b_keys[min(len(b_keys) - 2, 3)]["right_arm"]["blade"] = [round(float(v), 4) for v in _unit(b1 + np.array([-0.55, -0.45, 0.25]))]
            # Snap intermediate blade vector onto great-circle midpoint
            if len(b_keys) >= 4:
                mid_b = _unit(np.asarray(b_keys[1]["right_arm"]["blade"]) + np.asarray(b_keys[3]["right_arm"]["blade"]))
                if float(np.linalg.norm(mid_b)) < 1e-4:
                    mid_b = np.array([0.0, 0.15, 0.99])
                b_keys[2]["right_arm"]["blade"] = [round(float(v), 4) for v in _unit(mid_b)]
            fixes.append("widened and planarized 3D blade cut arc")

    if "f0_velocity_spike" in joined and keys:
        keys[0]["ease"] = "cubic_inout"
        fixes.append("smoothed frame-0 launch ease to cubic_inout")

    if "windup_velocity_spike" in joined and len(keys) >= 4:
        for k in keys[1 : max(2, len(keys) // 2)]:
            if k.get("ease") == "cubic_out":
                k["ease"] = "cubic_inout"
        fixes.append("smoothed mid-windup easing to align peak velocity with Hit")

    if "low_line_of_action" in joined:
        for idx, k in enumerate(keys[mid_lo:mid_hi], start=mid_lo):
            if idx >= len(keys) // 2 - 1:
                k["body"]["lean"] = round(float(k["body"].get("lean", 0.0)) + 8.0, 2)
                k["body"]["pos"][2] = round(float(k["body"]["pos"][2]) + 0.14, 3)
        fixes.append("amplified forward lunge lean & line of action")

    if "blob_silhouette" in joined:
        for k in keys[mid_lo:mid_hi]:
            for arm_k, sign_x in (("right_arm", 1.0), ("left_arm", -1.0)):
                arm_v = k.get(arm_k)
                if isinstance(arm_v, dict) and "hand" in arm_v:
                    arm_v["hand"][0] = round(float(arm_v["hand"][0]) + sign_x * 0.22, 3)
        fixes.append("widened counterbalance arm negative space against blob silhouette")

    if "leg_self_clip" in joined:
        for k in keys:
            rf = k.get("right_foot")
            lf = k.get("left_foot")
            if isinstance(rf, dict) and "at" in rf and float(rf["at"][0]) < 0.76:
                rf["at"][0] = 0.82
            if isinstance(lf, dict) and "at" in lf and float(lf["at"][0]) > -0.62:
                lf["at"][0] = -0.68
        fixes.append("widened foot stance laterally to prevent R6 leg OBB clipping")

    if "foot slide" in joined:
        anchor_r = list(keys[0]["right_foot"]["at"])
        anchor_l = list(keys[0]["left_foot"]["at"])
        for k in keys:
            if float(k["right_foot"].get("lift", 0.0)) <= 0.01:
                k["right_foot"]["at"] = list(anchor_r)
            if float(k["left_foot"].get("lift", 0.0)) <= 0.01:
                k["left_foot"]["at"] = list(anchor_l)
        fixes.append("locked planted feet onto stationary stage anchors")

    if not fixes:
        # Generic clarity & energy boost fallback
        for idx, k in enumerate(keys[mid_lo:mid_hi], start=mid_lo):
            k["body"]["turn"] = round(float(k["body"].get("turn", 0.0)) * 1.15, 2)
        fixes.append("boosted kinetic turn contrast")
    return spec, fixes


def direct_move(
    prompt_or_spec: str | dict[str, Any],
    pose_spec_override: dict[str, Any] | None = None,
    rig: str | None = None,
    r6_backend: str = "auto",
    save_blend_path: str | None = None,
    max_iters: int = 4,
    root: str = ".",
) -> dict[str, Any]:
    """Generate a move from intent/prompt and auto-refine in a closed loop until gates pass."""
    intent = parse_intent(prompt_or_spec)
    target_rig = str(rig or intent["rig"]).upper()
    mod = STYLE_MODIFIERS[intent["style"]]
    pose_spec = copy.deepcopy(pose_spec_override) if pose_spec_override is not None else build_pose_spec(intent)

    fixes_log: list[list[str]] = []
    best_pose_spec = copy.deepcopy(pose_spec)
    best_clip = None
    best_report = None

    for it in range(1, max_iters + 1):
        clip = solve_pose_spec(
            pose_spec,
            rig=target_rig,
            r6_backend=r6_backend,
            save_blend_path=save_blend_path,
            polish_weight=str(mod["weight"]),
            root=root,
        )
        rep = evaluate_clip(clip, rig_name=target_rig, root=root)
        best_pose_spec = copy.deepcopy(pose_spec)
        best_clip = clip
        best_report = rep
        if rep["pass"]:
            return {
                "status": "pass",
                "iterations": it,
                "fixes_applied": fixes_log,
                "intent": intent,
                "pose_spec": best_pose_spec,
                "clip": clip,
                "report": rep,
            }
        if it < max_iters:
            pose_spec, step_fixes = _refine_pose_spec(pose_spec, rep["problems"], rig=target_rig)
            fixes_log.append(step_fixes)

    assert best_clip is not None and best_report is not None
    return {
        "status": "pass" if best_report["pass"] else "fail",
        "iterations": max_iters,
        "fixes_applied": fixes_log,
        "intent": intent,
        "pose_spec": best_pose_spec,
        "clip": best_clip,
        "report": best_report,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--out" not in args:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: action_director.py \"<prompt>\" --out <clip.json> [--rig R6|R15] [--style aggressive|heavy|snappy|proper|calm] [--pose-out p] [--blend-out b] [--r6-backend auto|blender|cpu]"}))
        return 2

    prompt = args[0]
    out_path = args[args.index("--out") + 1]
    rig = args[args.index("--rig") + 1] if "--rig" in args else "R6"
    style = args[args.index("--style") + 1] if "--style" in args else None
    pose_out = args[args.index("--pose-out") + 1] if "--pose-out" in args else None
    blend_out = args[args.index("--blend-out") + 1] if "--blend-out" in args else None
    blocking_out = args[args.index("--blocking-out") + 1] if "--blocking-out" in args else None
    vision_sheet = args[args.index("--vision-sheet") + 1] if "--vision-sheet" in args else None
    r6_backend = args[args.index("--r6-backend") + 1] if "--r6-backend" in args else "auto"
    if "--cpu" in args:
        r6_backend = "cpu"

    spec_in: dict[str, Any] = {"prompt": prompt, "rig": rig}
    if style:
        spec_in["style"] = style
    spec_in["name"] = os.path.splitext(os.path.basename(out_path))[0].split(".")[0]

    res = direct_move(spec_in, rig=rig, r6_backend=r6_backend, save_blend_path=blend_out)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(res["clip"], fh, indent=1)
    if pose_out:
        os.makedirs(os.path.dirname(os.path.abspath(pose_out)), exist_ok=True)
        with open(pose_out, "w", encoding="utf-8") as fh:
            json.dump(res["pose_spec"], fh, indent=1)
    if blocking_out:
        kf = [int(round(k["f"])) for k in res["pose_spec"]["keys"]]
        blk = RNS.clip_to_stepped_blocking(res["clip"], kf)
        os.makedirs(os.path.dirname(os.path.abspath(blocking_out)), exist_ok=True)
        with open(blocking_out, "w", encoding="utf-8") as fh:
            json.dump(blk, fh, indent=1)
    if vision_sheet and res["report"].get("vision"):
        AV.render_vision_sheet(res["clip"], res["report"]["vision"], vision_sheet)

    print(
        json.dumps(
            {
                "schema": 1,
                "status": res["status"],
                "out": out_path,
                "rig": res["clip"]["rig"],
                "archetype": res["intent"]["archetype"],
                "style": res["intent"]["style"],
                "iterations": res["iterations"],
                "fixes_applied": res["fixes_applied"],
                "vision_overall": res["report"]["vision"]["overall"] if res["report"].get("vision") else None,
                "problems": res["report"]["problems"],
            },
            indent=1,
        )
    )
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
