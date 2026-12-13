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
import inspect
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

import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import combat_polish as CP  # noqa: E402
import ik_solver as IK  # noqa: E402
import in_hand as IH  # noqa: E402
import motion_core as MC  # noqa: E402
import r6_loco_synth as RLS  # noqa: E402
import r6_native_synth as RNS  # noqa: E402
import rig_schema as RS  # noqa: E402
import silhouette_gate as SG  # noqa: E402
import validate_r6 as VR  # noqa: E402

ARCHETYPES: dict[str, dict[str, Any]] = RNS.NATIVE_ARCHETYPES
ARCHETYPES.setdefault("roundhouse_kick", RNS.NATIVE_ARCHETYPES["spinning_kick"])

STYLE_MODIFIERS: dict[str, dict[str, Any]] = RNS.NATIVE_STYLE_MODIFIERS


_UNSUPPORTED_LOCO_PATTERNS: tuple[tuple[str, str], ...] = (
    ("crawl", r"\bcrawl(?:ing|s|ed)?\b"),
    ("swim", r"\b(?:swim(?:ming|s)?|swam|swum)\b"),
    ("climb", r"\bclimb(?:ing|s|ed)?\b"),
    ("sit", r"\b(?:sit(?:ting|s)?|sat|seated)\b"),
    ("kneel", r"\b(?:kneel(?:ing|s|ed)?|knelt)\b"),
    ("crouch", r"\bcrouch(?:ing|es|ed)?\b"),
    ("squat", r"\bsquat(?:ting|s|ted)?\b"),
    ("lie", r"\blying\b"),
    ("backpedal", r"\bbackpedal(?:l?ing|s|l?ed)?\b"),
)


def _strip_bracket_metadata(text: str) -> str:
    """Strip PromptX bracketed metadata tags like `[intent=aggressive; 3-hit combo]`."""
    cleaned = re.sub(r"\[[^\]]*\]", " ", str(text or ""))
    return re.sub(r"\s+", " ", cleaned).strip()


def _split_action_clauses(text: str) -> list[str]:
    """Split sequence clauses without splitting on `;` inside `[...]` brackets."""
    cleaned = _strip_bracket_metadata(text).lower()
    if not cleaned:
        return []
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in cleaned:
        if ch == "[":
            depth += 1
            buf.append(ch)
        elif ch == "]":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == ";" and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    out: list[str] = []
    for p in parts:
        for sub in re.split(r"\b(?:then|into)\b|->", p):
            s = sub.strip()
            if s:
                out.append(s)
    return out


def _match_archetype_clause(clause_low: str) -> tuple[str | None, str | None]:
    """Match one clause to a native R6 archetype or locomotion preset, or report an unsupported request."""
    if any(
        w in clause_low
        for w in ("dodge roll", "parkour roll", "shoulder roll", "dodge_roll", "parkour_roll", "shoulder_roll", "tumble")
    ) or re.search(r"\broll(?:s|ed|ing)?\b", clause_low):
        return "dodge_roll", None
    if any(w in clause_low for w in ("aerial kick", "flying kick", "jump kick")) or (
        any(w in clause_low for w in ("aerial", "flying", "jump", "acrobatic")) and "kick" in clause_low
    ):
        return "aerial_kick", None
    if any(w in clause_low for w in ("backflip", "frontflip", "flip", "somersault", "vault", "acrobatic")):
        return "aerial_flip", None
    if any(w in clause_low for w in ("emote", "beckon", "wave", "taunt")):
        return "emote_beckon", None
    bad = [label for label, pat in _UNSUPPORTED_LOCO_PATTERNS if re.search(pat, clause_low)]
    if bad:
        return None, f"unsupported non-combat action: {' '.join(bad)}"
    if any(w in clause_low for w in ("idle", "stance", "breathing", "ready")):
        return "hero_idle", None
    if (
        "fast sprint" in clause_low
        or "fast_sprint" in clause_low
        or "fast sprinting" in clause_low
        or "fast sprinted" in clause_low
        or (any(w in clause_low for w in ("fast", "lean", "ninja", "dash", "battlegrounds")) and re.search(r"\bsprint(?:s|ing|ed)?\b", clause_low))
    ):
        return "loco:fast_sprint", None
    if re.search(r"\bsprint(?:s|ing|ed)?\b", clause_low):
        return "loco:sprint", None
    if re.search(r"\bwalk(?:s|ing|ed)?\b", clause_low):
        return "loco:walk", None
    if re.search(r"\b(?:run(?:s|ning)?|ran|jog(?:s|ging|ged)?)\b", clause_low):
        return "loco:run", None
    if any(w in clause_low for w in ("muay thai", "muay_thai", "nak muai", "thai boxing", "thai combo")):
        is_pure_kick = any(w in clause_low for w in ("kick", "roundhouse")) and not any(
            w in clause_low for w in ("punch", "combo", "jab", "cross", "hook", "3-hit", "3 hit")
        )
        if not is_pure_kick:
            mt_arch = "muay_thai_combo" if "muay_thai_combo" in RNS.NATIVE_ARCHETYPES else "boxing_combo"
            return mt_arch, None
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
    if any(w in clause_low for w in ("parry", "parried", "counter", "deflect", "block")) or re.search(
        r"\bparr(?:y|ies|ying|ied)\b", clause_low
    ):
        return "parry_counter", None
    if any(w in clause_low for w in ("uppercut", "punch")):
        return "uppercut", None
    if any(w in clause_low for w in ("kesa", "diagonal", "slash", "cut", "katana", "sword", "greatsword")):
        return "diagonal_kesa", None
    if any(w in clause_low for w in ("dodge", "dash", "evade", "step")):
        return "dodge_dash", None
    if clause_low.strip():
        return None, f"unrecognized combat action clause: {clause_low.strip()}"
    return None, None


def _parse_direction_text(text: str) -> str:
    low_nodir_hand = re.sub(r"\b(left|right)[- ]?(handed|hand|leg|side)\b", " ", str(text or "").lower())
    if re.search(r"\b(?:dodge|dash|evade|step|strafe|move|sidestep)\s+left\b|\bleftward\b|\bleft\b", low_nodir_hand):
        return "left"
    if re.search(r"\b(?:dodge|dash|evade|step|strafe|move|sidestep)\s+right\b|\brightward\b|\bright\b", low_nodir_hand):
        return "right"
    if re.search(r"\b(backward|backwards|retreat|step\s+back|back\s+step|dodge\s+back|dash\s+back)\b", low_nodir_hand):
        return "backward"
    return "forward"


def parse_intent(prompt_or_spec: str | dict[str, Any]) -> dict[str, Any]:
    """Parse natural-language prompt or dict into normalized Action Director parameters."""
    if isinstance(prompt_or_spec, dict):
        spec = dict(prompt_or_spec)
        prompt = str(spec.get("prompt", ""))
    else:
        prompt = str(prompt_or_spec)
        spec = {}

    low = prompt.lower()
    clauses = _split_action_clauses(prompt)
    seq_arches: list[str] = []
    stage_directions: list[str] = []
    unsupported: list[str] = list(spec.get("unsupported") or [])
    loco_preset: str | None = spec.get("loco_preset")

    if spec.get("archetype"):
        archetype = str(spec["archetype"])
        if archetype in RLS.PRESETS:
            loco_preset = archetype
            archetype = "locomotion"
        elif archetype == "locomotion":
            loco_preset = loco_preset or "run"
        seq_arches = [str(s) for s in (spec.get("sequence") or [archetype])]
    else:
        for cl in (clauses or [low]):
            arch_hit, bad_reason = _match_archetype_clause(cl)
            if arch_hit and arch_hit.startswith("loco:"):
                loco_preset = arch_hit.split(":", 1)[1]
                seq_arches.append("locomotion")
                stage_directions.append(_parse_direction_text(cl))
            elif arch_hit:
                seq_arches.append(arch_hit)
                stage_directions.append(_parse_direction_text(cl))
            elif seq_arches and re.fullmatch(
                r"(?:a\s+)?(?:(?:standing|ready|combat|idle|hero|balanced|clean(?:ly)?)\s+)*(?:guard|stance|pose|posture|recovery|landing)(?:\s+cleanly)?",
                cl.strip(),
            ):
                continue
            elif bad_reason:
                unsupported.append(bad_reason)
        if seq_arches and not unsupported:
            archetype = seq_arches[0]
        else:
            archetype = seq_arches[0] if seq_arches else "diagonal_kesa"
            if not unsupported and not seq_arches:
                unsupported.append("empty prompt" if not low.strip() else f"unsupported prompt: {prompt.strip()}")

    if len(seq_arches) >= 2 and "locomotion" in seq_arches:
        msg = "mixed locomotion + action sequences are not supported in native synthesis"
        if msg not in unsupported:
            unsupported.append(msg)

    if archetype != "locomotion" and archetype not in ARCHETYPES:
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

    direction = str(spec.get("direction") or "").lower()
    if direction not in ("left", "right", "backward", "forward"):
        direction = _parse_direction_text(low)
        stage_dirs_out: list[str] | None = stage_directions if len(seq_arches) >= 2 and len(stage_directions) == len(seq_arches) else None
    else:
        stage_dirs_out = [str(d) for d in spec["stage_directions"]] if isinstance(spec.get("stage_directions"), list) else None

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

    base = {} if archetype == "locomotion" else ARCHETYPES[archetype]
    category = str(spec.get("category") or ("locomotion" if archetype == "locomotion" else base.get("category", "combat"))).lower()
    if category == "dodge_roll":
        category = "acrobatic"
    weapon = copy.deepcopy(base.get("weapon"))
    if spec.get("weapon") is not None:
        weapon = copy.deepcopy(spec["weapon"])
    elif weapon is not None and any(w in low for w in ("greatsword", "claymore", "axe")):
        weapon["blade"] = 4.8
        weapon["kind"] = "greatsword"
    elif weapon is not None and "katana" in low:
        weapon["kind"] = "katana"
    if (
        not spec.get("category")
        and len(seq_arches) >= 2
        and weapon is None
        and any(
            ARCHETYPES.get(sa, {}).get("category") == "acrobatic"
            and str(ARCHETYPES.get(sa, {}).get("legs", "ik")).lower() == "fk"
            for sa in seq_arches
        )
    ):
        category = "acrobatic"

    strike_limb = spec.get("strike_limb")
    if not strike_limb:
        if weapon is not None:
            strike_limb = "Blade"
        elif archetype in ("roundhouse_kick", "spinning_kick", "aerial_kick"):
            strike_limb = "Left Leg" if handedness == "left" else "Right Leg"
        elif base.get("striker") and not base.get("hit_strikers"):
            st = str(base["striker"])
            if handedness == "left":
                st = st.replace("Right", "Left") if "Right" in st else st
            strike_limb = st

    dur_raw = spec.get("duration_s")
    duration_s: float | None = None
    if dur_raw is not None:
        try:
            dur_val = float(dur_raw)
            if math.isfinite(dur_val) and dur_val > 0.0:
                duration_s = dur_val
        except (TypeError, ValueError):
            pass

    name = str(spec.get("name") or "".join(w.capitalize() for w in re.findall(r"[a-zA-Z0-9]+", prompt)[:4]) or archetype.title().replace("_", ""))
    return {
        "name": name,
        "prompt": prompt,
        "archetype": archetype,
        "category": category,
        "loco_preset": loco_preset,
        "sequence": seq_arches if len(seq_arches) >= 2 else None,
        "stage_directions": stage_dirs_out,
        "style": style,
        "handedness": handedness,
        "direction": direction,
        "footwork": footwork,
        "strike_limb": strike_limb,
        "unsupported": unsupported,
        "rig": str(spec.get("rig", "R6")).upper(),
        "fps": int(round(MC.clip_fps(spec))),
        "duration_s": duration_s,
        "weapon": weapon,
        "two_hand": bool(spec.get("two_hand", base.get("two_hand", False) and weapon is not None)),
        "balance_polish": bool(spec.get("balance_polish", False)),
        "breathing_head_lead": bool(spec.get("breathing_head_lead", False)),
    }


def _unit(v: np.ndarray | list[float]) -> np.ndarray:
    return MC.unit_vec(v)


def build_pose_spec(intent: dict[str, Any]) -> dict[str, Any]:
    """Build a canonical ``assets/rigs/R6_IK.blend`` controller spec via ``r6_native_synth``."""
    spec = RNS.build_native_pose_spec(
        intent["archetype"],
        name=intent["name"],
        style=intent["style"],
        fps=int(intent["fps"]),
        duration_s=intent.get("duration_s"),
        weapon=intent.get("weapon"),
        two_hand=intent.get("two_hand"),
        handedness=str(intent.get("handedness", "right")),
        direction=str(intent.get("direction", "forward")),
        stage_directions=intent.get("stage_directions"),
        footwork=str(intent.get("footwork", "default")),
        sequence=intent.get("sequence"),
        strike_limb=intent.get("strike_limb"),
    )
    spec["source"] = {
        **(spec.get("source") or {}),
        "kind": "action_director",
        "archetype": intent["archetype"],
        "category": intent.get("category", "combat"),
        "style": intent["style"],
        "handedness": intent.get("handedness", "right"),
        "direction": intent.get("direction", "forward"),
        "footwork": intent.get("footwork", "default"),
        "sequence": intent.get("sequence"),
        "unsupported": list(intent.get("unsupported") or []),
        "intent": {
            "archetype": intent["archetype"],
            "category": intent.get("category", "combat"),
            "sequence": intent.get("sequence"),
            "handedness": intent.get("handedness", "right"),
            "direction": intent.get("direction", "forward"),
            "footwork": intent.get("footwork", "default"),
            "strike_limb": intent.get("strike_limb"),
            "unsupported": list(intent.get("unsupported") or []),
        },
    }
    return spec


def _pose_spec_to_r15_clip(pose_spec: dict[str, Any], root: str = ROOT) -> dict[str, Any]:
    """Solve a controller ``pose_spec`` directly onto ``kit/anim/rigs/r15.json`` via 2-bone IK."""
    root = root or ROOT
    schema = RS.load_schema("R15", root=root)
    fps = int(round(MC.clip_fps(pose_spec)))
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
                u = MC.eval_ease(a.get("ease", "bezier"), (fc - a["f"]) / span)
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

    # Localized R15 2-bone IK arm pop damper: smooth isolated 1-frame elbow/shoulder kinks
    # without altering broad swing arcs or R6 paths.
    for arm_j in ("RightUpperArm", "RightLowerArm", "LeftUpperArm", "LeftLowerArm"):
        fr_list = clip["joints"][arm_j]["frames"]
        if len(fr_list) < 5:
            continue
        for _ in range(4):
            qs = [np.asarray(fr[:4], dtype=float) for fr in fr_list]
            for i in range(1, len(qs)):
                if float(np.dot(qs[i], qs[i - 1])) < 0.0:
                    qs[i] = -qs[i]
            steps = [
                float(np.degrees(2.0 * np.arccos(min(1.0, abs(float(np.dot(qs[i], qs[i - 1])))))))
                for i in range(1, len(qs))
            ]
            bad_idx = set()
            for i in range(1, len(steps) - 1):
                nb = 0.5 * (steps[i - 1] + steps[i + 1])
                if steps[i] > 20.0 and steps[i] > max(18.0, 2.5 * nb):
                    bad_idx.add(i)
                    bad_idx.add(i + 1)
            if not bad_idx:
                break
            new_fr = list(fr_list)
            for idx in sorted(bad_idx):
                if 0 < idx < len(fr_list) - 1:
                    q_mid = C.slerp(qs[idx - 1], qs[idx + 1], 0.5)
                    q_sm = C.slerp(qs[idx], q_mid, 0.5)
                    new_fr[idx] = [round(float(v), 6) for v in q_sm] + list(fr_list[idx][4:])
            fr_list = new_fr
        clip["joints"][arm_j]["frames"] = fr_list
    return clip


def solve_pose_spec(
    pose_spec: dict[str, Any],
    rig: str = "R6",
    r6_backend: str = "auto",
    save_blend_path: str | None = None,
    polish_weight: str = "medium",
    root: str = ROOT,
) -> dict[str, Any]:
    """Solve ``pose_spec`` onto ``assets/rigs/R6_IK.blend`` (or R15) and apply combat polish."""
    root = root or ROOT
    rig_up = str(rig).upper()
    if rig_up == "R6" and isinstance(pose_spec.get("stages"), list) and len(pose_spec["stages"]) >= 2:
        return RNS._solve_and_stitch_stages(
            pose_spec,
            r6_backend=r6_backend,
            save_blend_path=save_blend_path,
            root=root,
        )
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
            RNS._strip_root_from_sword(raw_clip)
        else:
            raw_clip = IK.solve_r6_softik_cpu(pose_spec, root=root)
        rig_obj = C.load_rig("R6", root=root)

    if pose_spec.get("two_hand"):
        raw_clip["two_hand"] = True
    src_meta = pose_spec.get("source") or {}
    if src_meta.get("native_timed"):
        raw_clip["source"] = {**(raw_clip.get("source") or {}), **src_meta}
        if rig_up == "R6":
            RNS._apply_post_solve_fk_guards(raw_clip, pose_spec, root=root)
        CP._soften_joint_pops(raw_clip, max_deg=86.0)
        RNS._stamp_step_events(raw_clip, pose_spec)
        return raw_clip
    polished = CP.retime_combat(raw_clip, {"weight": polish_weight}, rig=rig_obj)
    return polished


def evaluate_clip(
    clip: dict[str, Any],
    rig_name: str = "R6",
    root: str = ROOT,
    category: str | None = None,
) -> dict[str, Any]:
    """Run all objective critics + Pro-R6 Multi-Modal AI Vision on a clip (category-aware)."""
    root = root or ROOT
    rig_obj = C.load_rig(rig_name, root=root)
    m = C.metrics(clip, rig_obj)
    frames = C.world_frames(clip, rig_obj)
    src_meta = clip.get("source") or {}
    arch = str(src_meta.get("archetype") or (src_meta.get("intent") or {}).get("archetype") or "")
    cat = str(
        category
        or src_meta.get("category")
        or (src_meta.get("intent") or {}).get("category")
        or ("locomotion" if clip.get("locomotion") else "combat")
    ).lower()
    if cat == "dodge_roll":
        cat = "acrobatic"

    sil = SG.check_silhouette(clip, rig_obj, frames=frames)
    kin = SG.check_kinetic_coupling(clip, rig_obj, frames=frames)
    evs_all = clip.get("events") or []
    if any(str(e.get("name", "")).lower() in C.HIT_NAMES and e.get("by") == "Blade" for e in evs_all):
        arc_clip = {
            **clip,
            "events": [
                e for e in evs_all
                if not (str(e.get("name", "")).lower() in C.HIT_NAMES and e.get("by") and e.get("by") != "Blade")
            ],
        }
        arc = SG.check_blade_arc(arc_clip)
    else:
        arc = SG.check_blade_arc(clip)

    # Anti-stilt guard only for grounded combat moves (not uppercut / idle_emote / acrobatic / locomotion)
    stilt_problems: list[str] = []
    torso_name = "Torso" if rig_name.upper() == "R6" else "LowerTorso"
    kin_problems = list(kin["problems"])
    if torso_name in frames[0] and torso_name in rig_obj.get("rest", {}):
        rest_y = float(rig_obj["rest"][torso_name][1])
        drops = np.array([rest_y - float(fr[torso_name][1, 3]) for fr in frames], dtype=float)
        min_drop = 0.14 if rig_name.upper() == "R6" else 0.11
        if cat == "combat" and float(drops.max()) < min_drop and arch != "uppercut":
            stilt_problems.append(f"stilts: max torso crouch drop {float(drops.max()):.3f} < {min_drop:.2f} studs")
        # For mixed combat+acrobatic (floor-roll or aerial flip/kick) stitched combos, evaluate stance crouch hold
        # on upright grounded combat frames so airborne rise or deep floor-roll drops do not dilute crouch_hold_share.
        if src_meta.get("multi_stage_stitched") and (float(drops.max()) > 1.0 or float(drops.min()) < -0.40):
            upright_drops = np.array(
                [d for d, fr in zip(drops, frames) if float(fr[torso_name][1, 1]) > 0.72 and -0.15 <= d <= 0.75],
                dtype=float,
            )
            if len(upright_drops) >= 6:
                u_max = float(upright_drops.max())
                u_share = float(np.mean(upright_drops >= 0.5 * u_max)) if u_max > 0.05 else 0.0
                if u_max >= min_drop and u_share >= 0.40:
                    kin_problems = [p for p in kin_problems if not p.startswith("stilts: crouch is a brief dip")]

    av_params = inspect.signature(AV.score_clip).parameters
    av_kwargs: dict[str, Any] = {"rig": rig_obj, "root": root}
    if "category" in av_params:
        av_kwargs["category"] = cat
    if "clip_name" in av_params:
        av_kwargs["clip_name"] = clip.get("name")
    vision: dict[str, Any] | None = AV.score_clip(clip, **av_kwargs)

    vision_problems: list[str] = []
    combat_only_flags = {"STATIC_FEET", "ARM_ONLY_SWING", "LOW_LINE_OF_ACTION"}
    if cat in ("idle_emote", "locomotion"):
        combat_only_flags.add("WEAK_KICK")
    elif cat == "acrobatic" and "kick" not in arch and "kick" not in str(clip.get("name", "")).lower():
        combat_only_flags.add("WEAK_KICK")

    if rig_name.upper() == "R6" and vision is not None:
        check_flags = {
            "BLOB_SILHOUETTE",
            "CRAMPED_SILHOUETTE",
            "LOW_LINE_OF_ACTION",
            "WEAK_KICK",
            "STATIC_FEET",
            "F0_VELOCITY_SPIKE",
            "WINDUP_VELOCITY_SPIKE",
            "LEG_SELF_CLIP",
            "SOCKET_DETACH",
            "ARM_SPLAY",
            "HIP_HINGE_GAP",
            "TORSO_LIMB_CLIP",
            "DEAD_TAIL",
            "FOOT_SLIDE",
            "OFF_FACING",
            "FACING_DRIFT",
            "HOVER_INVERSION",
            "UNTUCKED_ROLL",
            "FLOATING_RECOVERY",
            "LEG_SPLAY_INVERSION",
            "NO_GROUND_CONTACT",
            "GROUND_PEN",
            "POP_FAULT",
            "OWNER_FAULT",
        }
        for fl in vision.get("flags") or []:
            tag = fl.split("(")[0]
            if cat != "combat" and tag in combat_only_flags:
                continue
            if cat in ("idle_emote", "acrobatic") and tag in ("BLOB_SILHOUETTE", "CRAMPED_SILHOUETTE") and "category" not in av_params:
                continue
            if tag in check_flags:
                vision_problems.append(f"vision:{fl}")
        hyg_score = float((vision.get("hygiene") or {}).get("score", 100.0))
        if cat == "idle_emote" and "category" not in av_params:
            if hyg_score < 70.0:
                vision_problems.append(f"vision:hygiene({hyg_score:.1f} < 70)")
        elif (vision.get("verdict") == "FAIL" or vision.get("gate") == "FAIL") and not vision_problems:
            vision_problems.append(f"vision:FAIL(overall={vision.get('overall')})")

    vr_problems: list[str] = []
    if rig_name.upper() == "R6":
        vr_params = inspect.signature(VR.validate_clip).parameters
        vr_kwargs: dict[str, Any] = {"rig": rig_obj, "root": root}
        if "category" in vr_params:
            vr_kwargs["category"] = cat
        vr_res = VR.validate_clip(clip, **vr_kwargs)
        existing_m = set(m["problems"])
        for vp in vr_res.get("problems") or []:
            if vp not in existing_m:
                vr_problems.append(vp)

    acro_problems: list[str] = []
    if cat == "acrobatic" and rig_name.upper() == "R6" and "Torso" in frames[0]:
        fwd0_z = float(frames[0]["Torso"][2, 2])
        fwd_end_z = float(frames[-1]["Torso"][2, 2])
        if fwd0_z < 0.70 or fwd_end_z < 0.70:
            acro_problems.append(f"acrobatic: entry/exit must face -Z (torso +Z z={fwd0_z:.2f}, {fwd_end_z:.2f})")
        if arch in ("dodge_roll", "parkour_roll", "aerial_flip", "backflip"):
            min_up_y = min(float(fr["Torso"][1, 1]) for fr in frames)
            if min_up_y > -0.5:
                acro_problems.append(f"acrobatic: {arch} failed to invert (min_up_y={min_up_y:.2f} > -0.5)")
        if arch in ("dodge_roll", "parkour_roll"):
            rest_y = float(rig_obj["rest"]["Torso"][1])
            max_drop = max(rest_y - float(fr["Torso"][1, 3]) for fr in frames)
            if max_drop < 1.0:
                acro_problems.append(f"acrobatic: dodge_roll torso drop {max_drop:.2f} < 1.0 st")

    intent_problems: list[str] = []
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

    sil_problems = [] if cat == "idle_emote" else list(sil["problems"])
    problems = (
        list(m["problems"])
        + sil_problems
        + kin_problems
        + list(arc["problems"])
        + stilt_problems
        + vision_problems
        + vr_problems
        + acro_problems
        + intent_problems
        + weapon_problems
    )
    balance = MC.clip_balance_report(clip, rig_obj, root=root) if rig_name.upper() == "R6" else None
    return {
        "pass": not problems,
        "problems": problems,
        "metrics": {"feet": m.get("feet"), "fastest": m.get("fastest")},
        "silhouette": sil,
        "kinetic": kin,
        "blade_arc": arc,
        "balance": balance,
        "vision": vision,
    }


def _refine_keys_list(
    keys: list[dict[str, Any]],
    joined: str,
    rig: str = "R6",
    *,
    is_fk_stage: bool = False,
) -> list[str]:
    """Deterministically repair a single keyframe list in-place and return applied fix labels."""
    fixes: list[str] = []
    if not keys:
        return fixes
    mid_lo = 1
    mid_hi = max(mid_lo + 1, len(keys) - 1)

    if not is_fk_stage and ("arm-only swing" in joined or "torso yaw" in joined or "turn rate" in joined):
        # Coil deeper in anticipation, sweep further in active/follow
        for idx, k in enumerate(keys[mid_lo:mid_hi], start=mid_lo):
            delta = 18.0 if idx <= len(keys) // 2 - 1 else -18.0
            k["body"]["turn"] = round(float(k["body"].get("turn", 0.0)) + delta, 2)
        fixes.append("amplified hip->torso windup & follow yaw")

    if not is_fk_stage and ("stilt" in joined or "crouch" in joined):
        drop_val = -0.45 if rig.upper() == "R6" else -0.22
        for k in keys[mid_lo:mid_hi]:
            k["body"]["pos"][1] = round(min(float(k["body"]["pos"][1]) - 0.14, drop_val), 3)
        fixes.append("deepened and sustained crouch stance across strike keys")

    if "silhouette" in joined:
        for idx, k in enumerate(keys[mid_lo:mid_hi], start=mid_lo):
            sign = 1.0 if idx <= len(keys) // 2 - 1 else -1.0
            if not is_fk_stage:
                k["body"]["turn"] = round(float(k["body"].get("turn", 0.0)) + sign * 10.0, 2)
            for arm_k, s_x in (("right_arm", 1.0), ("left_arm", -1.0)):
                arm_v = k.get(arm_k)
                if isinstance(arm_v, dict) and "hand" in arm_v and (arm_k == "right_arm" or "blade" in arm_v):
                    arm_v["hand"][0] = round(float(arm_v["hand"][0]) + sign * s_x * 0.25, 3)
                    arm_v["hand"][2] = round(float(arm_v["hand"][2]) + 0.15, 3)
        fixes.append("opened camera-facing negative space on arm/blade keys")

    if "blade arc" in joined or "sweep" in joined or "plane" in joined:
        blade_arm = "left_arm" if any(isinstance(k.get("left_arm"), dict) and "blade" in k["left_arm"] for k in keys) else "right_arm"
        sx_b = -1.0 if blade_arm == "left_arm" else 1.0
        b_keys = [k for k in keys if isinstance(k.get(blade_arm), dict) and "blade" in k[blade_arm]]
        if len(b_keys) >= 3:
            b0 = _unit(b_keys[1][blade_arm]["blade"])
            b1 = _unit(b_keys[min(len(b_keys) - 2, 3)][blade_arm]["blade"])
            # Widen separation on cut plane if too narrow
            b_keys[1][blade_arm]["blade"] = [round(float(v), 4) for v in _unit(b0 + np.array([sx_b * 0.45, 0.35, -0.35]))]
            b_keys[min(len(b_keys) - 2, 3)][blade_arm]["blade"] = [round(float(v), 4) for v in _unit(b1 + np.array([-sx_b * 0.55, -0.45, 0.25]))]
            # Snap intermediate blade vector onto great-circle midpoint
            if len(b_keys) >= 4:
                mid_b = _unit(np.asarray(b_keys[1][blade_arm]["blade"]) + np.asarray(b_keys[3][blade_arm]["blade"]))
                if float(np.linalg.norm(mid_b)) < 1e-4:
                    mid_b = np.array([0.0, 0.15, 0.99])
                b_keys[2][blade_arm]["blade"] = [round(float(v), 4) for v in _unit(mid_b)]
            fixes.append("widened and planarized 3D blade cut arc")

    if "f0_velocity_spike" in joined and keys:
        keys[0]["ease"] = "cubic_inout"
        fixes.append("smoothed frame-0 launch ease to cubic_inout")

    if "windup_velocity_spike" in joined and len(keys) >= 4:
        for k in keys[1 : max(2, len(keys) // 2)]:
            if k.get("ease") == "cubic_out":
                k["ease"] = "cubic_inout"
        fixes.append("smoothed mid-windup easing to align peak velocity with Hit")

    if not is_fk_stage and "low_line_of_action" in joined:
        for idx, k in enumerate(keys[mid_lo:mid_hi], start=mid_lo):
            if idx >= len(keys) // 2 - 1:
                k["body"]["lean"] = round(float(k["body"].get("lean", 0.0)) + 8.0, 2)
                k["body"]["pos"][2] = round(float(k["body"]["pos"][2]) + 0.14, 3)
        fixes.append("amplified forward lunge lean & line of action")

    if "blob_silhouette" in joined:
        changed_blob = False
        for k in keys[mid_lo:mid_hi]:
            for arm_k, sign_x in (("right_arm", 1.0), ("left_arm", -1.0)):
                arm_v = k.get(arm_k)
                if isinstance(arm_v, dict) and "hand" in arm_v:
                    arm_v["hand"][0] = round(float(arm_v["hand"][0]) + sign_x * 0.22, 3)
                    changed_blob = True
                elif is_fk_stage and isinstance(arm_v, dict) and "out" in arm_v:
                    arm_v["out"] = round(float(arm_v.get("out", 0.0)) + 4.0, 2)
                    changed_blob = True
        if changed_blob:
            fixes.append("widened counterbalance arm negative space against blob silhouette")

    if not is_fk_stage and "leg_self_clip" in joined:
        for k in keys:
            rf = k.get("right_foot")
            lf = k.get("left_foot")
            if isinstance(rf, dict) and "at" in rf and float(rf["at"][0]) < 0.76:
                rf["at"][0] = 0.82
            if isinstance(lf, dict) and "at" in lf and float(lf["at"][0]) > -0.62:
                lf["at"][0] = -0.68
        fixes.append("widened foot stance laterally to prevent R6 leg OBB clipping")

    if not is_fk_stage and "foot slide" in joined and keys and "right_foot" in keys[0] and "left_foot" in keys[0]:
        anchor_r = list(keys[0]["right_foot"]["at"])
        anchor_l = list(keys[0]["left_foot"]["at"])
        for k in keys:
            if "right_foot" in k and float(k["right_foot"].get("lift", 0.0)) <= 0.01:
                k["right_foot"]["at"] = list(anchor_r)
            if "left_foot" in k and float(k["left_foot"].get("lift", 0.0)) <= 0.01:
                k["left_foot"]["at"] = list(anchor_l)
        fixes.append("locked planted feet onto stationary stage anchors")

    if "pops:" in joined and len(keys) >= 3:
        changed_pop = False
        for k in keys:
            if k.get("ease") in ("linear", "quad_in", "cubic_in"):
                k["ease"] = "cubic_inout"
                changed_pop = True
        if changed_pop:
            fixes.append("smoothed abrupt key easing to eliminate 1-frame pops")

    if not fixes and not is_fk_stage:
        # Generic clarity & energy boost fallback
        for idx, k in enumerate(keys[mid_lo:mid_hi], start=mid_lo):
            k["body"]["turn"] = round(float(k["body"].get("turn", 0.0)) * 1.15, 2)
        fixes.append("boosted kinetic turn contrast")
    return fixes


def _refine_pose_spec(pose_spec: dict[str, Any], problems: list[str], rig: str = "R6") -> tuple[dict[str, Any], list[str]]:
    """Deterministically repair pose_spec keys (and multi-stage sub-specs) to resolve critic failures."""
    spec = copy.deepcopy(pose_spec)
    joined = " | ".join(problems).lower()
    fixes: list[str] = []

    if isinstance(spec.get("stages"), list) and len(spec["stages"]) >= 2:
        for sub_spec in spec["stages"]:
            is_fk = str(sub_spec.get("legs", "ik")).lower() == "fk"
            sub_fixes = _refine_keys_list(sub_spec.get("keys") or [], joined, rig=rig, is_fk_stage=is_fk)
            for fx in sub_fixes:
                if fx not in fixes:
                    fixes.append(fx)
        top_fk = str(spec.get("legs", "ik")).lower() == "fk"
        top_fixes = _refine_keys_list(spec.get("keys") or [], joined, rig=rig, is_fk_stage=top_fk)
        for fx in top_fixes:
            if fx not in fixes:
                fixes.append(fx)
        return spec, fixes

    fixes = _refine_keys_list(spec["keys"], joined, rig=rig, is_fk_stage=(str(spec.get("legs", "ik")).lower() == "fk"))
    return spec, fixes


def direct_move(
    prompt_or_spec: str | dict[str, Any],
    pose_spec_override: dict[str, Any] | None = None,
    rig: str | None = None,
    r6_backend: str = "auto",
    save_blend_path: str | None = None,
    max_iters: int = 4,
    root: str = ROOT,
    *,
    verdict_edits: dict[str, Any] | None = None,
    balance_polish: bool | None = None,
    breathing_head_lead: bool | None = None,
) -> dict[str, Any]:
    """Generate a move from intent/prompt and auto-refine in a closed loop until gates pass."""
    root = root or ROOT
    intent = parse_intent(prompt_or_spec)
    target_rig = str(rig or intent["rig"]).upper()
    use_balance = bool(balance_polish if balance_polish is not None else intent.get("balance_polish", False))
    use_layers = bool(breathing_head_lead if breathing_head_lead is not None else intent.get("breathing_head_lead", False))

    if (
        intent.get("category") == "locomotion"
        and target_rig == "R6"
        and pose_spec_override is None
        and not intent.get("unsupported")
    ):
        preset = str(intent.get("loco_preset") or "run")
        clip = RLS.synthesize_locomotion(preset, name=intent["name"], fps=int(intent["fps"]))
        clip["source"] = {**(clip.get("source") or {}), "kind": "action_director", "category": "locomotion"}
        if use_balance:
            clip, _ = MC.ensure_com_balance(clip, root=root)
        if use_layers:
            clip = MC.apply_breathing_and_head_lead(clip, root=root)
        rep = evaluate_clip(clip, rig_name=target_rig, root=root, category="locomotion")
        return {
            "status": "pass" if rep["pass"] else "fail",
            "iterations": 1,
            "fixes_applied": [],
            "verdict_edits_applied": [],
            "intent": intent,
            "pose_spec": {"kind": "r6_loco_synth", "preset": preset, "name": intent["name"]},
            "clip": clip,
            "report": rep,
        }

    mod = STYLE_MODIFIERS[intent["style"]]
    pose_spec = copy.deepcopy(pose_spec_override) if pose_spec_override is not None else build_pose_spec(intent)

    # Apply owner verdict edits (explicitly supplied OR looked up from past low-score critiques)
    verdict_edits_applied: list[str] = []
    try:
        import verdict_feedback as VF  # noqa: PLC0415

        edits_to_apply = verdict_edits
        if edits_to_apply is None and pose_spec_override is None:
            fb = VF.edits_for_piece(str(intent.get("name") or ""), root=root)
            edits_to_apply = fb.get("edits")
        if edits_to_apply:
            pose_spec, verdict_edits_applied = VF.apply_edits_for_route("direct", pose_spec, edits_to_apply)
    except Exception:
        verdict_edits_applied = []

    fixes_log: list[list[str]] = []
    best_pose_spec = copy.deepcopy(pose_spec)
    best_clip = None
    best_report = None
    best_iter = 0
    best_rank: tuple[int, int, float] | None = None

    def _iter_rank(rep_d: dict[str, Any], c_obj: dict[str, Any]) -> tuple[int, int, float]:
        # Primary: pass (1 > 0), then fewest problems, then lowest jitter/artifact cost
        jitter_cost = 0.0
        try:
            import owner_judge as OJ  # noqa: PLC0415

            art_res = OJ.artifacts(c_obj)
            if isinstance(art_res, tuple):
                jitter_cost = float(art_res[0] or 0.0)
            elif isinstance(art_res, dict):
                jitter_cost = float(art_res.get("cost") or 0.0)
            else:
                jitter_cost = 0.0
        except Exception:
            jitter_cost = 0.0
        return (1 if rep_d.get("pass") else 0, -len(rep_d.get("problems") or []), -round(jitter_cost, 4))

    for it in range(1, max_iters + 1):
        clip = solve_pose_spec(
            pose_spec,
            rig=target_rig,
            r6_backend=r6_backend,
            save_blend_path=save_blend_path,
            polish_weight=str(mod["weight"]),
            root=root,
        )
        if use_balance:
            clip, _ = MC.ensure_com_balance(clip, root=root)
        if use_layers:
            clip = MC.apply_breathing_and_head_lead(clip, root=root)
        rep = evaluate_clip(clip, rig_name=target_rig, root=root, category=intent.get("category"))
        cur_rank = _iter_rank(rep, clip)
        if best_rank is None or cur_rank > best_rank:
            best_rank = cur_rank
            best_pose_spec = copy.deepcopy(pose_spec)
            best_clip = clip
            best_report = rep
            best_iter = it
        if rep["pass"]:
            return {
                "status": "pass",
                "iterations": it,
                "best_iteration": best_iter,
                "fixes_applied": fixes_log,
                "verdict_edits_applied": verdict_edits_applied,
                "intent": intent,
                "pose_spec": best_pose_spec,
                "clip": best_clip,
                "report": best_report,
            }
        if it < max_iters:
            pose_spec, step_fixes = _refine_pose_spec(pose_spec, rep["problems"], rig=target_rig)
            fixes_log.append(step_fixes)

    assert best_clip is not None and best_report is not None
    return {
        "status": "pass" if best_report["pass"] else "fail",
        "iterations": max_iters,
        "best_iteration": best_iter,
        "fixes_applied": fixes_log,
        "verdict_edits_applied": verdict_edits_applied,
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

    res = direct_move(spec_in, rig=rig, r6_backend=r6_backend, save_blend_path=blend_out, root=ROOT)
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
        AV.render_vision_sheet(res["clip"], res["report"]["vision"], vision_sheet, root=ROOT)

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
