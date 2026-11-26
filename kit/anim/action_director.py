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

import clip as C  # noqa: E402
import combat_polish as CP  # noqa: E402
import ik_solver as IK  # noqa: E402
import rig_schema as RS  # noqa: E402
import silhouette_gate as SG  # noqa: E402

STYLE_MODIFIERS: dict[str, dict[str, Any]] = {
    "calm":       {"yaw_mul": 0.90, "crouch_add": 0.00, "tempo": 1.15, "weight": "light",  "hand_spread": 0.95},
    "proper":     {"yaw_mul": 1.00, "crouch_add": 0.02, "tempo": 1.00, "weight": "medium", "hand_spread": 1.00},
    "aggressive": {"yaw_mul": 1.25, "crouch_add": 0.08, "tempo": 0.90, "weight": "medium", "hand_spread": 1.15},
    "heavy":      {"yaw_mul": 1.18, "crouch_add": 0.14, "tempo": 1.30, "weight": "heavy",  "hand_spread": 1.12},
    "snappy":     {"yaw_mul": 1.12, "crouch_add": 0.04, "tempo": 0.80, "weight": "light",  "hand_spread": 1.08},
}

# Canonical stage-space keyframes for each combat archetype (x right, y up from floor, z forward)
# Authoring proportions follow the proven R6_IK.blend combat silhouette grammar.
ARCHETYPES: dict[str, dict[str, Any]] = {
    "diagonal_kesa": {
        "weapon": {"blade": 4.2, "grip_pitch": 20.0, "spacing": 0.72, "kind": "katana"},
        "two_hand": True,
        "duration": 0.70,
        "hit_frac": 0.43,
        "feet": {"r": [0.78, -0.52, 26.0], "l": [-0.52, 0.72, 6.0]},
        "frames": [
            # ready guard -> deep right-shoulder windup -> hip-led slash -> low-left follow -> settle
            {"u": 0.00, "body": ([0.0, -0.32, 0.0], 10, 22, -4), "r_hand": [0.68, 2.75, 1.35], "blade": [-0.15, 0.88, 0.45]},
            {"u": 0.24, "body": ([0.14, -0.44, -0.18], -6, 48, 8), "r_hand": [1.32, 4.45, -0.35], "blade": [0.38, 0.90, -0.22]},
            {"u": 0.40, "body": ([0.02, -0.46, 0.22], 18, -14, -8), "r_hand": [0.95, 3.25, 1.45], "blade": [-0.45, 0.42, 0.78]},
            {"u": 0.46, "body": ([-0.08, -0.48, 0.36], 22, -42, -12), "r_hand": [-0.55, 1.95, 1.55], "blade": [-0.72, -0.48, 0.50]},
            {"u": 0.68, "body": ([-0.05, -0.40, 0.22], 15, -34, -8), "r_hand": [-0.72, 1.80, 1.25], "blade": [-0.78, -0.52, 0.35]},
            {"u": 1.00, "body": ([0.0, -0.32, 0.0], 10, 22, -4), "r_hand": [0.68, 2.75, 1.35], "blade": [-0.15, 0.88, 0.45]},
        ],
    },
    "overhead_cleave": {
        "weapon": {"blade": 4.6, "grip_pitch": 15.0, "spacing": 0.78, "kind": "greatsword"},
        "two_hand": True,
        "duration": 0.85,
        "hit_frac": 0.49,
        "feet": {"r": [0.82, -0.58, 30.0], "l": [-0.55, 0.78, 4.0]},
        "frames": [
            {"u": 0.00, "body": ([0.0, -0.34, 0.0], 10, 20, -4), "r_hand": [0.55, 2.65, 1.35], "blade": [-0.08, 0.92, 0.38]},
            {"u": 0.28, "ease": "quad_in", "body": ([0.08, -0.38, -0.22], -18, 34, 6), "r_hand": [0.58, 4.75, -0.45], "blade": [-0.05, 0.85, -0.52]},
            {"u": 0.43, "ease": "linear", "body": ([0.0, -0.52, 0.24], 20, -14, -5), "r_hand": [0.35, 3.10, 2.30], "blade": [-0.10, 0.26, 0.96]},
            {"u": 0.51, "body": ([-0.04, -0.56, 0.38], 28, -32, -8), "r_hand": [0.18, 1.95, 1.68], "blade": [-0.12, -0.78, 0.61]},
            {"u": 0.74, "body": ([-0.02, -0.48, 0.26], 20, -24, -5), "r_hand": [0.12, 1.65, 1.38], "blade": [-0.10, -0.82, 0.56]},
            {"u": 1.00, "body": ([0.0, -0.34, 0.0], 10, 20, -4), "r_hand": [0.55, 2.65, 1.35], "blade": [-0.08, 0.92, 0.38]},
        ],
    },
    "horizontal_sweep": {
        "weapon": {"blade": 4.2, "grip_pitch": 18.0, "spacing": 0.72, "kind": "katana"},
        "two_hand": True,
        "duration": 0.70,
        "hit_frac": 0.44,
        "feet": {"r": [0.80, -0.52, 28.0], "l": [-0.55, 0.74, 5.0]},
        "frames": [
            {"u": 0.00, "body": ([0.0, -0.34, 0.0], 10, 24, -4), "r_hand": [0.70, 2.75, 1.30], "blade": [-0.12, 0.88, 0.45]},
            {"u": 0.24, "body": ([0.16, -0.46, -0.14], 8, 56, 10), "r_hand": [1.65, 3.05, 0.15], "blade": [0.86, 0.12, -0.49]},
            {"u": 0.41, "body": ([0.0, -0.50, 0.24], 16, -6, -6), "r_hand": [0.92, 2.95, 1.55], "blade": [0.12, 0.08, 0.99]},
            {"u": 0.47, "body": ([-0.10, -0.50, 0.32], 18, -48, -10), "r_hand": [-0.95, 2.85, 1.25], "blade": [-0.92, -0.08, 0.38]},
            {"u": 0.70, "body": ([-0.06, -0.42, 0.20], 14, -38, -7), "r_hand": [-1.05, 2.75, 0.95], "blade": [-0.94, -0.10, 0.32]},
            {"u": 1.00, "body": ([0.0, -0.34, 0.0], 10, 24, -4), "r_hand": [0.70, 2.75, 1.30], "blade": [-0.12, 0.88, 0.45]},
        ],
    },
    "rising_slash": {
        "weapon": {"blade": 4.2, "grip_pitch": 20.0, "spacing": 0.72, "kind": "katana"},
        "two_hand": True,
        "duration": 0.70,
        "hit_frac": 0.45,
        "feet": {"r": [0.76, -0.52, 25.0], "l": [-0.52, 0.72, 6.0]},
        "frames": [
            {"u": 0.00, "body": ([0.0, -0.34, 0.0], 10, 22, -4), "r_hand": [0.68, 2.75, 1.35], "blade": [-0.15, 0.88, 0.45]},
            {"u": 0.25, "body": ([0.14, -0.58, -0.10], 22, 46, 12), "r_hand": [1.35, 1.65, 0.35], "blade": [0.65, -0.70, -0.28]},
            {"u": 0.42, "body": ([0.02, -0.42, 0.20], 12, -10, -4), "r_hand": [0.65, 2.85, 1.55], "blade": [-0.15, 0.12, 0.98]},
            {"u": 0.48, "body": ([-0.08, -0.28, 0.30], 2, -40, -10), "r_hand": [-0.35, 4.15, 1.38], "blade": [-0.55, 0.65, 0.52]},
            {"u": 0.72, "body": ([-0.05, -0.30, 0.18], 6, -30, -6), "r_hand": [-0.48, 4.05, 1.15], "blade": [-0.60, 0.64, 0.48]},
            {"u": 1.00, "body": ([0.0, -0.34, 0.0], 10, 22, -4), "r_hand": [0.68, 2.75, 1.35], "blade": [-0.15, 0.88, 0.45]},
        ],
    },
    "thrust_lunge": {
        "weapon": {"blade": 4.2, "grip_pitch": 55.0, "spacing": 0.72, "kind": "katana"},
        "two_hand": True,
        "duration": 0.68,
        "hit_frac": 0.43,
        "feet": {"r": [0.78, -0.62, 32.0], "l": [-0.50, 0.82, 4.0]},
        "frames": [
            {"u": 0.00, "body": ([0.0, -0.34, 0.0], 10, 24, -4), "r_hand": [0.68, 2.75, 1.35], "blade": [-0.10, 0.42, 0.90]},
            {"u": 0.24, "body": ([0.14, -0.48, -0.28], 14, 50, 8), "r_hand": [1.10, 2.45, -0.35], "blade": [-0.08, 0.05, 0.99]},
            {"u": 0.42, "body": ([0.0, -0.52, 0.42], 22, -24, -6), "r_hand": [0.35, 2.52, 1.90], "blade": [-0.05, 0.04, 0.99]},
            {"u": 0.50, "body": ([-0.04, -0.54, 0.48], 24, -36, -8), "r_hand": [0.30, 2.52, 1.92], "blade": [-0.04, 0.02, 0.99]},
            {"u": 0.74, "body": ([-0.02, -0.44, 0.26], 16, -20, -4), "r_hand": [0.42, 2.60, 1.55], "blade": [-0.08, 0.22, 0.97]},
            {"u": 1.00, "body": ([0.0, -0.34, 0.0], 10, 24, -4), "r_hand": [0.68, 2.75, 1.35], "blade": [-0.10, 0.42, 0.90]},
        ],
    },
    "parry_counter": {
        "weapon": {"blade": 4.2, "grip_pitch": 20.0, "spacing": 0.72, "kind": "katana"},
        "two_hand": True,
        "duration": 0.72,
        "hit_frac": 0.54,
        "feet": {"r": [0.75, -0.50, 24.0], "l": [-0.50, 0.70, 5.0]},
        "frames": [
            {"u": 0.00, "body": ([0.0, -0.32, 0.0], 10, 20, -4), "r_hand": [0.65, 2.75, 1.30], "blade": [-0.12, 0.88, 0.45]},
            {"u": 0.22, "body": ([-0.06, -0.44, -0.08], 6, -24, -8), "r_hand": [-0.35, 3.85, 1.35], "blade": [0.85, 0.42, 0.30]},
            {"u": 0.38, "body": ([0.10, -0.46, -0.10], 8, 40, 8), "r_hand": [1.15, 3.65, 0.55], "blade": [0.50, 0.82, -0.26]},
            {"u": 0.56, "body": ([-0.08, -0.48, 0.32], 20, -38, -10), "r_hand": [-0.65, 2.15, 1.52], "blade": [-0.74, -0.44, 0.50]},
            {"u": 0.76, "body": ([-0.04, -0.38, 0.20], 14, -28, -6), "r_hand": [-0.70, 2.05, 1.25], "blade": [-0.76, -0.48, 0.43]},
            {"u": 1.00, "body": ([0.0, -0.32, 0.0], 10, 20, -4), "r_hand": [0.65, 2.75, 1.30], "blade": [-0.12, 0.88, 0.45]},
        ],
    },
    "uppercut": {
        "weapon": None,
        "two_hand": False,
        "duration": 0.65,
        "hit_frac": 0.46,
        "feet": {"r": [0.70, -0.56, 28.0], "l": [-0.48, 0.70, 4.0]},
        "frames": [
            {"u": 0.00, "body": ([0.0, -0.28, 0.0], 8, 22, 0), "r_hand": [0.95, 2.70, 0.95], "l_hand": [-0.85, 2.95, 1.15]},
            {"u": 0.26, "body": ([0.10, -0.52, -0.08], 16, 42, 10), "r_hand": [1.35, 1.55, -0.20], "l_hand": [-1.05, 2.55, 0.95]},
            {"u": 0.37, "body": ([0.0, -0.38, 0.12], 14, 4, 0), "r_hand": [0.90, 2.95, 1.18], "l_hand": [-1.08, 2.45, 0.45]},
            {"u": 0.48, "body": ([-0.08, -0.22, 0.22], 12, -28, -8), "r_hand": [0.35, 4.55, 1.35], "l_hand": [-1.15, 2.35, -0.25]},
            {"u": 0.72, "body": ([-0.04, -0.26, 0.14], 8, -14, -4), "r_hand": [0.52, 4.25, 1.15], "l_hand": [-1.00, 2.55, 0.35]},
            {"u": 1.00, "body": ([0.0, -0.28, 0.0], 8, 22, 0), "r_hand": [0.95, 2.70, 0.95], "l_hand": [-0.85, 2.95, 1.15]},
        ],
    },
    "roundhouse_kick": {
        "weapon": None,
        "two_hand": False,
        "striker": "Right Leg",
        "duration": 0.72,
        "hit_frac": 0.46,
        "feet": {"r": [0.72, -0.56, 26.0], "l": [-0.48, 0.65, 10.0]},
        "frames": [
            {"u": 0.00, "body": ([0.0, -0.28, 0.0], 8, 20, 0), "r_hand": [0.95, 2.75, 0.95], "l_hand": [-0.85, 2.95, 1.10], "r_foot": [0.72, -0.56, 0.0, 26.0]},
            {"u": 0.22, "body": ([-0.10, -0.38, 0.06], 10, -18, -10), "r_hand": [1.30, 3.15, 0.35], "l_hand": [-1.10, 3.30, 0.95], "r_foot": [0.95, -0.15, 0.85, 42.0]},
            {"u": 0.46, "body": ([-0.22, -0.34, 0.12], 6, -54, -22), "r_hand": [1.55, 3.45, -0.45], "l_hand": [-1.35, 3.35, 0.75], "r_foot": [0.85, 1.55, 1.55, -28.0]},
            {"u": 0.72, "body": ([-0.12, -0.32, 0.06], 8, -32, -12), "r_hand": [1.35, 3.10, 0.20], "l_hand": [-1.10, 3.15, 0.90], "r_foot": [1.15, 0.45, 0.75, 10.0]},
            {"u": 1.00, "body": ([0.0, -0.28, 0.0], 8, 20, 0), "r_hand": [0.95, 2.75, 0.95], "l_hand": [-0.85, 2.95, 1.10], "r_foot": [0.72, -0.56, 0.0, 26.0]},
        ],
    },
    "dodge_dash": {
        "weapon": None,
        "two_hand": False,
        "duration": 0.55,
        "hit_frac": None,
        "feet": {"r": [0.78, -0.50, 22.0], "l": [-0.62, 0.60, -6.0]},
        "frames": [
            {"u": 0.00, "body": ([0.0, -0.28, 0.0], 8, 18, 0), "r_hand": [0.95, 2.75, 0.95], "l_hand": [-0.85, 2.95, 1.10], "root_z": 0.0},
            {"u": 0.24, "body": ([-0.18, -0.54, 0.12], 24, -30, -16), "r_hand": [1.45, 2.35, -0.55], "l_hand": [-1.35, 2.45, -0.45], "root_z": 1.2},
            {"u": 0.58, "body": ([-0.12, -0.46, 0.08], 18, -22, -10), "r_hand": [1.25, 2.55, 0.10], "l_hand": [-1.15, 2.65, 0.25], "root_z": 2.8},
            {"u": 1.00, "body": ([0.0, -0.28, 0.0], 8, 18, 0), "r_hand": [0.95, 2.75, 0.95], "l_hand": [-0.85, 2.95, 1.10], "root_z": 3.2},
        ],
    },
}


def parse_intent(prompt_or_spec: str | dict[str, Any]) -> dict[str, Any]:
    """Parse natural-language prompt or dict into normalized Action Director parameters."""
    if isinstance(prompt_or_spec, dict):
        spec = dict(prompt_or_spec)
        prompt = str(spec.get("prompt", ""))
    else:
        prompt = str(prompt_or_spec)
        spec = {}

    low = prompt.lower()
    archetype = spec.get("archetype")
    if not archetype:
        if any(w in low for w in ("overhead", "cleave", "slam", "smash", "chop")):
            archetype = "overhead_cleave"
        elif any(w in low for w in ("sweep", "horizontal", "wide", "spin slash")):
            archetype = "horizontal_sweep"
        elif any(w in low for w in ("rising", "upper slash", "kiriage", "upward")):
            archetype = "rising_slash"
        elif any(w in low for w in ("thrust", "stab", "lunge", "pierce")):
            archetype = "thrust_lunge"
        elif any(w in low for w in ("parry", "counter", "deflect", "block")):
            archetype = "parry_counter"
        elif any(w in low for w in ("kick", "roundhouse")):
            archetype = "roundhouse_kick"
        elif any(w in low for w in ("uppercut", "punch", "hook", "jab")):
            archetype = "uppercut"
        elif any(w in low for w in ("dodge", "dash", "evade", "step")):
            archetype = "dodge_dash"
        else:
            archetype = "diagonal_kesa"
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

    base = ARCHETYPES[archetype]
    weapon = copy.deepcopy(base.get("weapon"))
    if spec.get("weapon") is not None:
        weapon = copy.deepcopy(spec["weapon"])
    elif weapon is not None and any(w in low for w in ("greatsword", "claymore", "axe")):
        weapon["blade"] = 4.8
        weapon["kind"] = "greatsword"
    elif weapon is not None and "katana" in low:
        weapon["kind"] = "katana"

    name = str(spec.get("name") or "".join(w.capitalize() for w in re.findall(r"[a-zA-Z0-9]+", prompt)[:4]) or archetype.title().replace("_", ""))
    return {
        "name": name,
        "prompt": prompt,
        "archetype": archetype,
        "style": style,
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
    """Build a canonical ``assets/rigs/R6_IK.blend`` controller spec from parsed intent."""
    arch = ARCHETYPES[intent["archetype"]]
    mod = STYLE_MODIFIERS[intent["style"]]
    fps = int(intent["fps"])
    dur = float(arch["duration"]) * float(mod["tempo"])
    n_end = max(12, int(round(dur * fps)))

    yaw_mul = float(mod["yaw_mul"])
    crouch_add = float(mod["crouch_add"])
    spread = float(mod["hand_spread"])
    r_f = arch["feet"]["r"]
    l_f = arch["feet"]["l"]

    keys: list[dict[str, Any]] = []
    for kf in arch["frames"]:
        f_idx = int(round(float(kf["u"]) * n_end))
        b_pos, lean, turn, tilt = kf["body"]
        # Rest key keeps neutral alignment while windup/follow amplify yaw & crouch depth cleanly
        is_end = kf["u"] in (0.0, 1.0)
        b_turn = float(turn) if is_end else float(turn) * yaw_mul
        b_dy = float(b_pos[1]) - (0.0 if is_end else crouch_add)
        rh = np.asarray(kf["r_hand"], dtype=float).copy()
        if not is_end:
            rh[0] *= spread

        entry: dict[str, Any] = {
            "f": f_idx,
            "ease": str(kf.get("ease", "bezier")),
            "root": {"pos": [0.0, 0.0, float(kf.get("root_z", 0.0))], "turn": 0.0},
            "body": {
                "pos": [round(float(b_pos[0]), 3), round(b_dy, 3), round(float(b_pos[2]), 3)],
                "lean": round(float(lean), 2),
                "turn": round(b_turn, 2),
                "tilt": round(float(tilt), 2),
            },
            "head": {"look": [0.0, -0.04, 1.0], "tilt": 0.0},
            "right_arm": {"hand": [round(float(v), 3) for v in rh]},
            "right_foot": copy.deepcopy(
                {"at": [kf["r_foot"][0], kf["r_foot"][1]], "lift": kf["r_foot"][2], "turn": kf["r_foot"][3]}
                if "r_foot" in kf
                else {"at": [r_f[0], r_f[1]], "lift": 0.0, "turn": r_f[2]}
            ),
            "left_foot": {"at": [l_f[0], l_f[1]], "lift": 0.0, "turn": l_f[2]},
        }
        if intent["weapon"] is not None and "blade" in kf:
            bld = _unit(kf["blade"])
            entry["right_arm"]["blade"] = [round(float(v), 4) for v in bld]
        if intent["two_hand"] and intent["weapon"] is not None:
            entry["left_arm"] = "hilt"
        elif "l_hand" in kf:
            entry["left_arm"] = {"hand": [round(float(v), 3) for v in kf["l_hand"]]}
        else:
            entry["left_arm"] = {"hand": [-0.95, 2.85, 0.65]}
        keys.append(entry)

    # Deduplicate monotonic frame numbers if needed
    seen_f = -1
    for k in keys:
        if k["f"] <= seen_f:
            k["f"] = seen_f + 1
        seen_f = k["f"]

    events = []
    if arch.get("hit_frac") is not None:
        hit_f = int(round(float(arch["hit_frac"]) * keys[-1]["f"]))
        ev: dict[str, Any] = {"name": "Hit", "f": hit_f}
        if arch.get("striker"):
            ev["by"] = arch["striker"]
        elif intent["weapon"] is not None:
            ev["by"] = "Blade"
        events.append(ev)

    spec: dict[str, Any] = {
        "schema": 1,
        "name": intent["name"],
        "fps": fps,
        "loop": False,
        "priority": "Action",
        "legs": "ik",
        "arm_stretch": 0.85 if intent["two_hand"] else 0.70,
        "offsets": {"head": 2} if intent["two_hand"] else {"arms": 1, "head": 2},
        "keys": keys,
        "events": events,
        "source": {"kind": "action_director", "archetype": intent["archetype"], "style": intent["style"]},
    }
    if intent["weapon"] is not None:
        spec["sword"] = intent["weapon"]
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

    for f in range(f_end + 1):
        k = sample_key(float(f))
        r = k.get("root") or {}
        rp = RS.stage_to_char(r.get("pos", [0.0, 0.0, 0.0]))
        root_track.append([0.0, 0.0, 0.0, 1.0, round(float(rp[0]), 5), 0.0, round(float(rp[2]), 5)])

        b = k["body"]
        lean, turn, tilt = float(b.get("lean", 0.0)), float(b.get("turn", 0.0)), float(b.get("tilt", 0.0))
        bp = b.get("pos", [0.0, 0.0, 0.0])
        dx_ch, dy_ch, dz_ch = float(bp[0]), float(np.clip(bp[1] * 0.45, -0.15, 0.4)), -float(bp[2])

        R_torso = C.euler_mat((-lean * 0.45, -turn, -tilt * 0.45))
        R_upper = C.euler_mat((-lean * 0.55, 0.0, -tilt * 0.55))
        R_head = C.euler_mat((lean * 0.35, turn * 0.25, tilt * 0.35))
        frames["LowerTorso"].append(C.mat_quat(R_torso) + [round(dx_ch, 5), round(dy_ch, 5), round(dz_ch, 5)])
        frames["UpperTorso"].append(C.mat_quat(R_upper) + [0.0, 0.0, 0.0])
        frames["Head"].append(C.mat_quat(R_head) + [0.0, 0.0, 0.0])

        R_chest = R_torso @ R_upper
        pelvis_ch = np.array([dx_ch, schema.rest_pos["LowerTorso"][1] + dy_ch, dz_ch], dtype=float)
        chest_ch = pelvis_ch + R_torso @ (schema.rest_pos["UpperTorso"] - schema.rest_pos["LowerTorso"])

        ra = k["right_arm"]
        la = k["left_arm"]
        rh_tgt = RS.stage_to_char(ra["hand"], hrp_y=hrp_y) if isinstance(ra, dict) and "hand" in ra else chest_ch + [1.2, -0.5, -0.8]
        r_ch = schema.chains["right_arm"]
        r_sh_piv = chest_ch + R_chest @ (r_ch.rest_pivots[0] - schema.rest_pos["UpperTorso"])
        rh_tgt = _soft_clamp_reach(r_sh_piv, rh_tgt, float(r_ch.bone_lengths[0] + r_ch.bone_lengths[1]))
        r_sol = IK.solve_two_bone_ik(
            r_sh_piv, rh_tgt, r_ch.bone_lengths[0], r_ch.bone_lengths[1],
            pole_vec=R_chest @ np.array([0.85, -0.25, 0.45]), rest_upper_dir=down, rest_lower_dir=down,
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
            pole_vec=R_chest @ np.array([-0.85, -0.25, 0.45]), rest_upper_dir=down, rest_lower_dir=down,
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
            ev_d["by"] = "RightFoot" if e["by"] == "Right Leg" else e["by"]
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
    polished = CP.retime_combat(raw_clip, {"weight": polish_weight}, rig=rig_obj)
    return polished


def evaluate_clip(clip: dict[str, Any], rig_name: str = "R6", root: str = ".") -> dict[str, Any]:
    """Run all objective critics on a clip: clip.metrics + silhouette + kinetic + blade arc."""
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
        if float(drops.max()) < 0.14 and str(clip.get("source", {}).get("archetype", "")) != "uppercut":
            stilt_problems.append(f"stilts: max torso crouch drop {float(drops.max()):.3f} < 0.14 studs")

    problems = list(m["problems"]) + list(sil["problems"]) + list(kin["problems"]) + list(arc["problems"]) + stilt_problems
    return {
        "pass": not problems,
        "problems": problems,
        "metrics": {"feet": m.get("feet"), "fastest": m.get("fastest")},
        "silhouette": sil,
        "kinetic": kin,
        "blade_arc": arc,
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
        best_clip = clip
        best_report = rep
        if rep["pass"]:
            return {
                "status": "pass",
                "iterations": it,
                "fixes_applied": fixes_log,
                "intent": intent,
                "pose_spec": pose_spec,
                "clip": clip,
                "report": rep,
            }
        pose_spec, step_fixes = _refine_pose_spec(pose_spec, rep["problems"], rig=target_rig)
        fixes_log.append(step_fixes)

    assert best_clip is not None and best_report is not None
    return {
        "status": "pass" if best_report["pass"] else "fail",
        "iterations": max_iters,
        "fixes_applied": fixes_log,
        "intent": intent,
        "pose_spec": pose_spec,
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
                "problems": res["report"]["problems"],
            },
            indent=1,
        )
    )
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
