"""gesture_synth.py — Parametric Gesture Compiler for unlimited `proc_blade` weapons & N-hit combos.

Compiles high-level beat specs (weapon profile, 1H vs 2H grip spacing, cut plane angles,
weight/tempo scaling, footwork pattern, and N-hit combo chaining) into schema-valid
`proc_blade.py` gesture JSONs on demand — without copying loved poses verbatim.

CLI:
    python kit/anim/gesture_synth.py <Name> [--weapon katana|greatsword|dagger|spear|axe|scythe|sword]
        [--cuts kesa,gyaku,yoko | --hits 3] [--two-hand | --one-hand] [--grip-spacing 0.54]
        [--weight 1.0] [--footwork lunge|planted|turning|passing|sliding|cross_step|pivot]
        [--brief "<plain-English brief>"] [--out <gesture.json>]
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import motion_core as MC  # noqa: E402

# Weapon profiles: calibrated geometric/weight parameters (studs & relative mass).
WEAPON_PROFILES: dict[str, dict[str, Any]] = {
    "katana": {
        "kind": "katana",
        "length": 5.03,
        "grip": 1.23,
        "two_hand": True,
        "grip_spacing": 0.44,
        "weight": 1.0,
        "arm_slide": 0.64,
    },
    "greatsword": {
        "kind": "greatsword",
        "length": 6.40,
        "grip": 1.55,
        "two_hand": True,
        "grip_spacing": 0.50,
        "weight": 1.25,
        "arm_slide": 0.70,
    },
    "claymore": {
        "kind": "greatsword",
        "length": 6.30,
        "grip": 1.50,
        "two_hand": True,
        "grip_spacing": 0.50,
        "weight": 1.22,
        "arm_slide": 0.70,
    },
    "odachi": {
        "kind": "katana",
        "length": 6.60,
        "grip": 1.60,
        "two_hand": True,
        "grip_spacing": 0.52,
        "weight": 1.28,
        "arm_slide": 0.70,
    },
    "sword": {
        "kind": "sword",
        "length": 4.60,
        "grip": 1.05,
        "two_hand": False,
        "grip_spacing": 0.44,
        "weight": 0.96,
        "arm_slide": 0.68,
    },
    "longsword": {
        "kind": "sword",
        "length": 5.10,
        "grip": 1.25,
        "two_hand": True,
        "grip_spacing": 0.48,
        "weight": 1.05,
        "arm_slide": 0.68,
    },
    "dagger": {
        "kind": "dagger",
        "length": 2.40,
        "grip": 0.60,
        "two_hand": False,
        "grip_spacing": 0.35,
        "weight": 0.92,
        "arm_slide": 0.68,
    },
    "wakizashi": {
        "kind": "katana",
        "length": 3.40,
        "grip": 0.85,
        "two_hand": False,
        "grip_spacing": 0.42,
        "weight": 0.94,
        "arm_slide": 0.68,
    },
    "spear": {
        "kind": "spear",
        "length": 6.80,
        "grip": 1.80,
        "two_hand": True,
        "grip_spacing": 0.52,
        "weight": 1.12,
        "arm_slide": 0.70,
    },
    "halberd": {
        "kind": "spear",
        "length": 6.90,
        "grip": 1.85,
        "two_hand": True,
        "grip_spacing": 0.52,
        "weight": 1.22,
        "arm_slide": 0.70,
    },
    "axe": {
        "kind": "axe",
        "length": 4.50,
        "grip": 1.35,
        "two_hand": True,
        "grip_spacing": 0.48,
        "weight": 1.20,
        "arm_slide": 0.68,
    },
    "scythe": {
        "kind": "scythe",
        "length": 6.20,
        "grip": 1.70,
        "two_hand": True,
        "grip_spacing": 0.52,
        "weight": 1.18,
        "arm_slide": 1.10,
    },
}

# Named cut plane angles (degrees in character frontal XY plane):
#   0 = horizontal R->L (yoko), +45 = high-right to low-left (kesa),
#   +90 = vertical overhead chop, 180 = horizontal L->R (yoko_rev),
#   225 / -135 = rising low-left to high-right (gyaku), -90 = rising uppercut.
CUT_PRESETS: dict[str, dict[str, Any]] = {
    "yoko": {"plane_deg": 0.0, "mode": "slash"},
    "horizontal": {"plane_deg": 0.0, "mode": "slash"},
    "cleave": {"plane_deg": 18.0, "mode": "slash"},
    "kesa": {"plane_deg": 45.0, "mode": "slash"},
    "diagonal": {"plane_deg": 45.0, "mode": "slash"},
    "overhead": {"plane_deg": 60.0, "mode": "slash"},
    "chop": {"plane_deg": 60.0, "mode": "slash"},
    "yoko_rev": {"plane_deg": 180.0, "mode": "slash"},
    "reverse": {"plane_deg": 175.0, "mode": "slash"},
    "gyaku": {"plane_deg": 225.0, "mode": "slash"},
    "rising": {"plane_deg": 252.0, "mode": "slash"},
    "uppercut": {"plane_deg": 255.0, "mode": "slash"},
    "thrust": {"plane_deg": 0.0, "mode": "thrust"},
    "stab": {"plane_deg": 0.0, "mode": "thrust"},
    "lunge_thrust": {"plane_deg": 0.0, "mode": "thrust"},
    "spin": {"plane_deg": 10.0, "mode": "spin"},
}

DEFAULT_COMBO_CYCLES: dict[str, list[str]] = {
    "spear": ["thrust", "yoko", "thrust", "gyaku", "overhead"],
    "halberd": ["kesa", "thrust", "yoko_rev", "overhead", "yoko"],
    "dagger": ["kesa", "yoko_rev", "thrust", "gyaku", "yoko"],
    "axe": ["overhead", "yoko_rev", "kesa", "gyaku", "overhead"],
    "scythe": ["yoko", "gyaku", "yoko_rev", "kesa", "overhead"],
    "default": ["kesa", "gyaku", "yoko", "yoko_rev", "overhead", "thrust"],
}

VALID_FOOTWORK = ("planted", "turning", "passing", "sliding", "lunge", "cross_step", "pivot")


def _unit(v: list[float] | tuple[float, ...]) -> list[float]:
    u = MC.unit_vec(v, fallback=[0.0, 0.0, -1.0])
    return [round(float(x), 4) for x in u]


def resolve_weapon_profile(
    weapon: str = "katana",
    *,
    length: float | None = None,
    grip: float | None = None,
    two_hand: bool | None = None,
    grip_spacing: float | None = None,
    weight: float | None = None,
) -> dict[str, Any]:
    key = str(weapon or "katana").strip().lower()
    prof = dict(WEAPON_PROFILES.get(key, WEAPON_PROFILES["katana"]))
    prof["weapon"] = key if key in WEAPON_PROFILES else "katana"
    if length is not None:
        prof["length"] = max(1.2, float(length))
    if grip is not None:
        prof["grip"] = max(0.35, float(grip))
    if two_hand is not None:
        prof["two_hand"] = bool(two_hand)
    if grip_spacing is not None:
        prof["grip_spacing"] = max(0.25, min(1.10, float(grip_spacing)))
    if weight is not None:
        prof["weight"] = max(0.55, min(2.0, float(weight)))
    return prof


def _normalize_cut(cut: Any) -> dict[str, Any]:
    if isinstance(cut, (int, float)):
        return {"name": f"cut_{int(round(float(cut)))}", "plane_deg": float(cut), "mode": "slash"}
    if isinstance(cut, str):
        tok = cut.strip().lower().replace("-", "_")
        if tok in CUT_PRESETS:
            return {"name": tok, **CUT_PRESETS[tok]}
        try:
            ang = float(tok)
            return {"name": f"cut_{int(round(ang))}", "plane_deg": ang, "mode": "slash"}
        except ValueError:
            return {"name": "kesa", **CUT_PRESETS["kesa"]}
    if isinstance(cut, dict):
        preset_name = str(cut.get("preset") or cut.get("name") or "kesa").strip().lower()
        base = dict(CUT_PRESETS.get(preset_name, CUT_PRESETS["kesa"]))
        if "plane_deg" in cut:
            base["plane_deg"] = float(cut["plane_deg"])
        if "mode" in cut:
            base["mode"] = str(cut["mode"]).strip().lower()
        base["name"] = str(cut.get("name") or preset_name)
        return base
    return {"name": "kesa", **CUT_PRESETS["kesa"]}


def _slash_vectors(plane_deg: float, mode: str) -> dict[str, Any]:
    """Generate windup/launch/contact/through vectors + torso coil for a cut plane angle."""
    if mode == "thrust":
        return {
            "wind_yaw": -32.0,
            "wind_pitch": -4.0,
            "wind_roll": 6.0,
            "wind_reach": _unit([0.52, -0.06, 0.42]),
            "wind_blade": _unit([-0.06, 0.08, -0.98]),
            "launch_yaw": -6.0,
            "launch_pitch": 10.0,
            "launch_reach": _unit([0.34, 0.02, -0.58]),
            "launch_blade": _unit([-0.02, 0.06, -0.99]),
            "hit_yaw": 30.0,
            "hit_pitch": 20.0,
            "hit_roll": -6.0,
            "hit_reach": _unit([0.10, 0.08, -0.98]),
            "hit_blade": _unit([0.0, 0.04, -0.99]),
            "thr_yaw": 36.0,
            "thr_pitch": 24.0,
            "thr_roll": -8.0,
            "thr_reach": _unit([-0.08, 0.10, -0.97]),
            "thr_blade": _unit([-0.05, 0.06, -0.99]),
        }

    rad = math.radians(plane_deg)
    cx, sy = math.cos(rad), math.sin(rad)
    # Direction sign of horizontal sweep (positive cx = Right->Left sweep, negative cx = Left->Right)
    horiz_sign = 1.0 if cx >= -0.15 else -1.0
    if abs(cx) < 0.25:
        horiz_sign = 1.0

    # Start (windup) sits at +(cx, sy) in frontal XY plane; end (through) sits at -(cx, sy).
    # Keep Z safely outside torso (forward -Z bias on low/reverse swings) so the blade never clips the chest.
    if cx < -0.25:
        # Left-to-right / rising-reverse swing: start forward-left clear of chest with blade angled
        # cleanly off the Left Arm axis (prevents hilt_pass collinearity twist pop), sweep wide to right
        w_x = 0.42 * cx - 0.06
        w_y = 0.56 * sy + 0.06
        w_z = -0.88
        wb_x = 0.54 * cx - 0.10
        wb_y = (0.70 * sy - 0.28) if sy <= 0.0 else (0.70 * sy + 0.28)
        wb_z = -0.44
        t_x = -0.78 * cx + 0.14
        t_y = -0.58 * sy + 0.08
        t_z = -0.35
        tb_x = -0.72 * cx + 0.14
        tb_y = -0.48 * sy + 0.10
        tb_z = -0.52
    else:
        w_x = 0.80 * cx + 0.16 * horiz_sign
        w_y = 0.84 * sy + 0.14
        w_z = 0.22 if (sy >= 0.25 and cx >= -0.1) else -0.45
        wb_x = 0.44 * cx + 0.14 * horiz_sign
        wb_y = 0.76 * sy + 0.18
        wb_z = 0.34 if (sy >= 0.25 and cx >= -0.1) else -0.58
        t_x = -0.76 * cx - 0.14 * horiz_sign
        t_y = -0.56 * sy - 0.06
        t_z = -0.34 if sy >= 0.25 else -0.44
        tb_x = -0.72 * cx - 0.08 * horiz_sign
        tb_y = -0.48 * sy - 0.08
        tb_z = -0.54

    l_x = 0.44 * cx
    l_y = 0.58 * sy + 0.16
    l_z = -0.80

    h_x = -0.46 * cx
    h_y = -0.34 * sy - 0.04
    h_z = -0.86

    lb_x = 0.18 * cx
    lb_y = 0.68 * sy + 0.14
    lb_z = -0.78

    # Wide authentic kenjutsu slash plane at contact (never poking straight ahead like a stick)
    hb_x = -0.76 * cx
    hb_y = -0.66 * sy - 0.06
    hb_z = -0.58

    wind_yaw = -34.0 * horiz_sign
    hit_yaw = 36.0 * horiz_sign
    thr_yaw = 44.0 * horiz_sign
    # Keep torso athletically balanced over support polygon (never falling backward off-balance)
    wind_pitch = -4.0 if sy >= 0 else 12.0
    hit_pitch = 16.0 if sy >= 0 else 5.0
    thr_pitch = 19.0 if sy >= 0 else 3.0

    return {
        "wind_yaw": round(wind_yaw, 2),
        "wind_pitch": round(wind_pitch, 2),
        "wind_roll": round(9.0 * horiz_sign, 2),
        "wind_reach": _unit([w_x, w_y, w_z]),
        "wind_blade": _unit([wb_x, wb_y, wb_z]),
        "launch_yaw": round(-4.0 * horiz_sign, 2),
        "launch_pitch": round(0.5 * (wind_pitch + hit_pitch), 2),
        "launch_reach": _unit([l_x, l_y, l_z]),
        "launch_blade": _unit([lb_x, lb_y, lb_z]),
        "hit_yaw": round(hit_yaw, 2),
        "hit_pitch": round(hit_pitch, 2),
        "hit_roll": round(-9.0 * horiz_sign, 2),
        "hit_reach": _unit([h_x, h_y, h_z]),
        "hit_blade": _unit([hb_x, hb_y, hb_z]),
        "thr_yaw": round(thr_yaw, 2),
        "thr_pitch": round(thr_pitch, 2),
        "thr_roll": round(-11.0 * horiz_sign, 2),
        "thr_reach": _unit([t_x, t_y, t_z]),
        "thr_blade": _unit([tb_x, tb_y, tb_z]),
    }


def spec_from_brief(
    brief: str,
    name: str = "SynthCut",
    *,
    weapon: str | None = None,
    hits: int | None = None,
    footwork: str | None = None,
    two_hand: bool | None = None,
) -> dict[str, Any]:
    """Parse a plain-English combat brief into a high-level gesture_synth spec."""
    low = str(brief or "").lower()

    # 1. Detect weapon
    w_name = weapon
    if not w_name:
        for cand in (
            "greatsword",
            "claymore",
            "odachi",
            "wakizashi",
            "longsword",
            "katana",
            "halberd",
            "spear",
            "scythe",
            "dagger",
            "axe",
            "sword",
        ):
            if re.search(rf"\b{re.escape(cand)}", low):
                w_name = cand
                break
    w_name = w_name or "katana"

    # 2. Detect grip handedness override
    th = two_hand
    if th is None:
        if any(tok in low for tok in ("one-hand", "one hand", "1h", "single-hand", "single hand")):
            th = False
        elif any(tok in low for tok in ("two-hand", "two hand", "2h", "both hands")):
            th = True

    # 3. Detect hit count
    n_hits = hits
    if n_hits is None:
        m = re.search(r"\b(\d+)\s*[- ]?(?:hit|cut|slash|strike|combo)\b", low)
        if m:
            n_hits = max(1, min(12, int(m.group(1))))
        else:
            wmap = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
            for w_tok, num in wmap.items():
                if re.search(rf"\b{w_tok}\s*[- ]?(?:hit|cut|slash|strike|combo)\b", low):
                    n_hits = num
                    break
        if n_hits is None:
            clauses = [c.strip() for c in re.split(r"\bthen\b|->", low) if c.strip()]
            atk_clauses = [
                c
                for c in clauses
                if any(k in c for k in ("slash", "cut", "cleave", "sweep", "thrust", "stab", "chop", "overhead", "rising", "kesa", "gyaku", "yoko"))
            ]
            n_hits = max(1, min(12, len(atk_clauses))) if len(atk_clauses) >= 2 else 1

    # 4. Detect cut planes mentioned in order
    found_cuts: list[str] = []
    cut_tokens = [
        ("kesa", "kesa"),
        ("gyaku", "gyaku"),
        ("yokogiri", "yoko"),
        ("yoko", "yoko"),
        ("overhead", "overhead"),
        ("vertical", "overhead"),
        ("chop", "overhead"),
        ("rising", "rising"),
        ("uppercut", "rising"),
        ("thrust", "thrust"),
        ("stab", "thrust"),
        ("pierce", "thrust"),
        ("horizontal", "yoko"),
        ("reverse", "yoko_rev"),
        ("diagonal", "kesa"),
        ("cleave", "cleave"),
        ("spin", "spin"),
    ]
    matches: list[tuple[int, str]] = []
    for tok, preset in cut_tokens:
        for mm in re.finditer(rf"\b{re.escape(tok)}", low):
            matches.append((mm.start(), preset))
    matches.sort(key=lambda x: x[0])
    for _, preset in matches:
        if not found_cuts or found_cuts[-1] != preset:
            found_cuts.append(preset)

    cycle = DEFAULT_COMBO_CYCLES.get(w_name, DEFAULT_COMBO_CYCLES["default"])
    cuts: list[str] = []
    for idx in range(max(1, int(n_hits))):
        if idx < len(found_cuts):
            cuts.append(found_cuts[idx])
        else:
            cand = cycle[idx % len(cycle)]
            if cuts and cand == cuts[-1]:
                cand = cycle[(idx + 1) % len(cycle)]
            cuts.append(cand)

    # 5. Detect footwork
    fw = footwork
    if not fw:
        for cand in ("cross_step", "passing", "sliding", "turning", "pivot", "lunge", "planted"):
            if cand.replace("_", " ") in low or cand in low:
                fw = cand
                break
    fw = fw or ("passing" if len(cuts) >= 2 else "lunge")

    # 6. Detect weight modifier
    weight_mult = 1.0
    if any(w in low for w in ("heavy", "massive", "crushing", "slow", "colossal")):
        weight_mult = 1.25
    elif any(w in low for w in ("light", "quick", "fast", "rapid", "snappy")):
        weight_mult = 0.84

    return {
        "name": name,
        "weapon": w_name,
        "two_hand": th,
        "cuts": cuts,
        "footwork": fw,
        "weight_scale": weight_mult,
    }


def compile_gesture(spec: dict[str, Any], *, verdict_edits: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compile a parametric weapon/combo spec into a full `proc_blade` gesture JSON dict."""
    name = str(spec.get("name") or "synth_blade_gesture")
    prof = resolve_weapon_profile(
        spec.get("weapon", "katana"),
        length=spec.get("length"),
        grip=spec.get("grip"),
        two_hand=spec.get("two_hand"),
        grip_spacing=spec.get("grip_spacing"),
        weight=spec.get("weight"),
    )
    weight = float(prof["weight"]) * float(spec.get("weight_scale", 1.0))
    weight = max(0.60, min(1.85, weight))

    raw_cuts = spec.get("cuts")
    if not raw_cuts:
        n_hits = max(1, min(12, int(spec.get("hits", 1))))
        cycle = DEFAULT_COMBO_CYCLES.get(prof["weapon"], DEFAULT_COMBO_CYCLES["default"])
        raw_cuts = [cycle[i % len(cycle)] for i in range(n_hits)]
    cuts = [_normalize_cut(c) for c in raw_cuts]
    n_cuts = len(cuts)

    fw = str(spec.get("footwork") or ("passing" if n_cuts >= 2 else "lunge")).strip().lower()
    if fw not in VALID_FOOTWORK:
        fw = "planted"

    two_hand = bool(prof["two_hand"])
    grip_spacing = float(prof["grip_spacing"])

    # Guard stance (chudan-no-kamae for 2H, compact ready stance for 1H)
    guard_torso = {
        "pitch": round(9.0 * min(1.15, weight), 2),
        "roll": -2.0,
        "yaw": 15.0,
        "x": 0.0,
        "crouch": round(min(0.38, 0.24 * math.sqrt(weight)), 3),
        "z": 0.0,
    }
    guard_sword = (
        {"reach": [0.35, -0.05, -0.92], "blade": [-0.15, 0.72, -0.68]}
        if two_hand
        else {"reach": [0.46, -0.10, -0.84], "blade": [0.08, 0.68, -0.72]}
    )

    beats: list[dict[str, Any]] = [
        {
            "name": "guard",
            "t": 0.0,
            "phase": "rest",
            "stiff": 1.0,
            "torso": dict(guard_torso),
            "sword": dict(guard_sword),
            "head": {"look": 1.0, "tilt": 0.0},
        },
        {
            "name": "thought",
            "t": round(0.065 * math.sqrt(weight), 4),
            "seg": "settle",
            "phase": "rest",
            "stiff": 0.9,
            "torso": {
                "pitch": round(guard_torso["pitch"] - 1.5, 2),
                "roll": 0.0,
                "yaw": 11.0,
                "crouch": guard_torso["crouch"],
                "z": 0.02,
            },
            "sword": (
                {"reach": [0.39, 0.08, -0.89], "blade": [-0.04, 0.76, -0.64]}
                if two_hand
                else {"reach": [0.50, 0.04, -0.82], "blade": [0.14, 0.74, -0.65]}
            ),
            "head": {"look": 1.0, "tilt": -1.0},
        },
    ]

    # Grounded athletic kenjutsu A-frame base with generous lateral R6 thigh clearance (zero LEG_SELF_CLIP!)
    left_steps: list[dict[str, Any]] = [{"t": 0.0, "at": [-0.68, -0.44]}]
    right_steps: list[dict[str, Any]] = [{"t": 0.0, "at": [0.70, 0.42]}]

    cur_t = float(beats[-1]["t"])
    cur_z = 0.0
    left_z = -0.44
    right_z = 0.42
    # Single-hit keeps classic 0.75-1.15s dossier duration; multi-hit chains compactly (~0.45s/hit)
    time_scale = max(1.0, math.sqrt(weight))
    step_stride = 0.0 if fw == "planted" else (0.48 if n_cuts == 1 else round(min(0.36, 1.15 / n_cuts), 3))
    crouch_hit = round(min(0.42, 0.36 * math.sqrt(weight)), 3)

    for idx, cut in enumerate(cuts):
        suf = "" if n_cuts == 1 else str(idx + 1)
        is_spin = str(cut.get("mode")) == "spin"
        vec = _slash_vectors(float(cut["plane_deg"]), str(cut["mode"]))

        # Timings per beat (calibrated with safe dt_launch/dt_hit floors so aggressive lightweight weapons never pop or skid)
        dt_wind = (0.18 if idx == 0 else 0.16) * time_scale
        dt_launch = (0.17 if is_spin else max(0.09, (0.095 if weight >= 1.15 else 0.09) * time_scale))
        dt_hit = (0.28 if is_spin else max(0.095, (0.11 if weight >= 1.15 else 0.095) * time_scale))
        dt_thr = (0.16 if is_spin else max(0.09, (0.115 if weight >= 1.15 else 0.09) * time_scale))
        dt_hold = (0.14 if idx == n_cuts - 1 else 0.085) * time_scale

        t_wind = round(cur_t + dt_wind, 4)
        t_launch = round(t_wind + dt_launch, 4)
        t_hit = round(t_launch + dt_hit, 4)
        t_thr = round(t_hit + dt_thr, 4)
        t_hold = round(t_thr + dt_hold, 4)

        cut_stride = (0.22 if is_spin else step_stride)
        next_z = round(cur_z - cut_stride, 3)

        # True kenjutsu okuri-ashi A-frame footwork:
        # Lead leg (Left) always lands ahead of torso (next_z - 0.48) BEFORE impact while rear leg (Right)
        # braces strictly behind torso (+0.44) with lateral clearance (-0.70 / +0.72) so R6 thighs never clip.
        if cut_stride > 0.0:
            if is_spin:
                left_steps.append({"t": round(max(cur_t, t_wind), 4), "at": [-0.68 if idx == 0 else -0.70, left_z]})
                left_z = round(next_z - 0.44, 3)
                left_steps.append({"t": round(t_hit + 0.02, 4), "at": [-0.70, left_z], "lift": 0.28})
                right_steps.append({"t": round(max(cur_t, t_launch - 0.02), 4), "at": [0.70, right_z]})
                right_z = round(next_z + 0.40, 3)
                right_steps.append({"t": round(t_thr, 4), "at": [0.70, right_z], "lift": 0.24})
            else:
                lead_x = -0.70 if idx % 2 == 0 else -0.68
                rear_x = 0.72 if idx % 2 == 0 else 0.70
                left_steps.append({"t": round(max(cur_t, t_wind - 0.05), 4), "at": [lead_x if idx > 0 else -0.68, left_z]})
                left_z = round(next_z - 0.48, 3)
                left_steps.append({"t": round(t_hit - 0.02, 4), "at": [lead_x, left_z], "lift": 0.28})
                # Rear push-off foot stays planted behind hips through impact, then catches up on hold
                if n_cuts >= 2:
                    right_steps.append({"t": round(t_hit, 4), "at": [rear_x if idx > 0 else 0.70, right_z]})
                    right_z = round(next_z + 0.44, 3)
                    right_steps.append({"t": round(t_hold, 4), "at": [rear_x, right_z], "lift": 0.22})

        wind_z = round(cur_z + 0.04, 3)
        launch_z = round(0.5 * (cur_z + next_z), 3)

        wind_beat: dict[str, Any] = {
            "name": f"windup{suf}",
            "t": t_wind,
            "seg": "antic",
            "phase": "windup",
            "stiff": 1.0,
            "torso": {
                "pitch": vec["wind_pitch"],
                "roll": vec["wind_roll"],
                "yaw": vec["wind_yaw"],
                "x": -0.06 if vec["wind_yaw"] < 0 else 0.06,
                "crouch": round(max(0.20, guard_torso["crouch"] - 0.02), 3),
                "z": wind_z,
            },
            "sword": {"reach": vec["wind_reach"], "blade": vec["wind_blade"]},
            "head": {"look": 1.0, "tilt": -3.0 if vec["wind_yaw"] < 0 else 3.0},
        }
        beats.append(wind_beat)
        launch_beat: dict[str, Any] = {
            "name": f"launch{suf}",
            "t": t_launch,
            "seg": "stroke",
            "phase": ["windup", "strike", 0.35],
            "stiff": 1.35,
            "torso": {
                "pitch": vec["launch_pitch"],
                "roll": 0.0,
                "yaw": vec["launch_yaw"],
                "x": 0.02,
                "crouch": round(0.5 * (guard_torso["crouch"] + crouch_hit), 3),
                "z": launch_z,
            },
            "sword": {"reach": vec["launch_reach"], "blade": vec["launch_blade"]},
            "head": {"look": 0.0 if is_spin else 1.0, "tilt": 1.0},
        }
        if is_spin:
            launch_beat["spin"] = {"turns": 1, "to": f"contact{suf}"}
        beats.append(launch_beat)
        beats.append(
            {
                "name": f"contact{suf}",
                "t": t_hit,
                "seg": "stroke",
                "phase": "strike",
                "stiff": 1.3 if weight >= 1.15 else 1.55,
                "torso": {
                    "pitch": vec["hit_pitch"],
                    "roll": vec["hit_roll"],
                    "yaw": vec["hit_yaw"] + (360.0 if is_spin else 0.0),
                    "x": 0.08 if vec["hit_yaw"] > 0 else -0.08,
                    "crouch": crouch_hit,
                    "z": next_z,
                },
                "sword": {"reach": vec["hit_reach"], "blade": vec["hit_blade"]},
                "head": {"look": 0.0 if is_spin else 1.0, "tilt": 3.5},
            }
        )
        beats.append(
            {
                "name": f"through{suf}",
                "t": t_thr,
                "seg": "through",
                "phase": "strike",
                "stiff": 1.3,
                "torso": {
                    "pitch": vec["thr_pitch"],
                    "roll": vec["thr_roll"],
                    "yaw": vec["thr_yaw"] + (360.0 if is_spin else 0.0),
                    "x": 0.10 if vec["thr_yaw"] > 0 else -0.10,
                    "crouch": round(min(0.48, crouch_hit + 0.02), 3),
                    "z": round(next_z - 0.04, 3),
                },
                "sword": {"reach": vec["thr_reach"], "blade": vec["thr_blade"]},
                "head": {"look": 0.0 if is_spin else 1.0, "tilt": 4.0},
            }
        )
        beats.append(
            {
                "name": f"hold{suf}",
                "t": t_hold,
                "seg": "hold",
                "phase": "after",
                "drift": True,
                "stiff": 0.9,
                "torso": {
                    "pitch": round(vec["thr_pitch"] * 0.85, 2),
                    "roll": round(vec["thr_roll"] * 0.85, 2),
                    "yaw": round(vec["thr_yaw"] * 0.90, 2) + (360.0 if cut.get("mode") == "spin" else 0.0),
                    "x": 0.08 if vec["thr_yaw"] > 0 else -0.08,
                    "crouch": round(max(0.24, crouch_hit - 0.03), 3),
                    "z": next_z,
                },
                "sword": {"reach": vec["thr_reach"], "blade": vec["thr_blade"]},
                "head": {"look": 1.0, "tilt": 2.5},
            }
        )

        cur_t = t_hold
        cur_z = next_z

    # Recovery back to balanced guard (hold settle briefly so spring dynamics close cleanly to guard stance)
    spin_yaw_off = 360.0 * sum(1 for c in cuts if c.get("mode") == "spin")
    t_rec = round(cur_t + 0.16 * time_scale, 4)
    t_settle = round(t_rec + 0.15 * time_scale, 4)
    t_end = round(t_settle + (0.16 if n_cuts == 1 else 0.08), 4)

    end_z = 0.0 if n_cuts == 1 else cur_z
    beats.append(
        {
            "name": "recover",
            "t": t_rec,
            "seg": "settle",
            "phase": ["after", "rest", 0.5],
            "stiff": 1.0,
            "torso": {
                "pitch": round(guard_torso["pitch"] + 3.0, 2),
                "roll": -3.0,
                "yaw": 20.0 + spin_yaw_off,
                "x": 0.03,
                "crouch": round(guard_torso["crouch"] + 0.02, 3),
                "z": round(0.5 * (cur_z + end_z), 3),
            },
            "sword": {"reach": [-0.08, -0.10, -0.95], "blade": [-0.25, 0.42, -0.87]},
            "head": {"look": 1.0, "tilt": 1.0},
        }
    )
    beats.append(
        {
            "name": "settle",
            "t": t_settle,
            "seg": "settle",
            "phase": "rest",
            "stiff": 1.6,
            "torso": {**guard_torso, "yaw": guard_torso["yaw"] + spin_yaw_off, "z": end_z},
            "sword": dict(guard_sword),
            "head": {"look": 1.0, "tilt": 0.0},
        }
    )
    if n_cuts == 1:
        beats.append(
            {
                "name": "guard_end",
                "t": t_end,
                "seg": "settle",
                "phase": "rest",
                "stiff": 1.8,
                "torso": {**guard_torso, "yaw": guard_torso["yaw"] + spin_yaw_off, "z": end_z},
                "sword": dict(guard_sword),
                "head": {"look": 1.0, "tilt": 0.0},
            }
        )

    # Finalize foot schedules cleanly (keep lateral clearance -0.68/+0.70 so R6 thighs never clip on recovery)
    if n_cuts == 1 and step_stride > 0.0:
        left_steps.append({"t": round(cur_t, 4), "at": [-0.70, left_z]})
        left_steps.append({"t": t_settle, "at": [-0.68, -0.44], "lift": 0.22, "recover": True})
        right_steps.append({"t": t_settle, "at": [0.70, 0.42]})
    else:
        left_steps.append({"t": t_settle, "at": left_steps[-1]["at"]})
        if n_cuts >= 2 and abs(right_z - (end_z + 0.44)) > 0.5:
            right_steps.append({"t": round(t_rec - 0.04, 4), "at": right_steps[-1]["at"]})
            right_steps.append({"t": t_settle, "at": [0.70, round(end_z + 0.44, 3)], "lift": 0.24})
        else:
            right_steps.append({"t": t_settle, "at": right_steps[-1]["at"]})

    has_spin = any(c.get("mode") == "spin" for c in cuts)
    gesture: dict[str, Any] = {
        "name": name,
        "kind": "blade",
        "two_hand": two_hand,
        "hand": "Right Arm",
        "free": "Left Arm",
        "lead_leg": "Left Leg",
        "rear_leg": "Right Leg",
        "target": [0.0, 0.4, round(min(-3.0, cur_z - 3.0), 2)],
        "grip_spacing": round(grip_spacing, 3),
        "arm_slide": float(prof["arm_slide"]),
        "arm_twist_rate": 16.0,
        "leg_slide": 0.90,
        "footwork": fw,
        "recovery": "back" if n_cuts == 1 else "none",
        **({"pivot_share": {"Left Leg": 1.0, "Right Leg": 1.0}} if has_spin else {}),
        "end": t_end,
        "weapon_profile": prof,
        "cuts": [c["name"] for c in cuts],
        "feet": {
            "Left Leg": left_steps,
            "Right Leg": right_steps,
        },
        "beats": beats,
    }
    if spec.get("balance_polish"):
        gesture["balance_polish"] = True
    if spec.get("breathing_head_lead") or spec.get("breathing") or spec.get("head_lead"):
        gesture["breathing_head_lead"] = True

    eff_edits = verdict_edits if verdict_edits is not None else spec.get("verdict_edits")
    if isinstance(eff_edits, dict) and eff_edits:
        import verdict_feedback as VF  # noqa: PLC0415

        gesture, applied = VF.apply_edits_for_route("gesture", gesture, eff_edits)
        if applied:
            gesture["verdict_edits_applied"] = applied
    return gesture


def polish_gesture_clip(
    clip: dict[str, Any],
    *,
    balance_polish: bool = False,
    breathing_head_lead: bool = False,
    balance_tolerance_st: float = -0.25,
    root: str = ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Opt-in COM balance + breathing/head-lead polish for any clip built from a gesture_synth gesture."""
    out = clip
    info: dict[str, Any] = {"balance": None, "layered_polish": False}
    if balance_polish:
        out, info["balance"] = MC.ensure_com_balance(out, tolerance_st=balance_tolerance_st, root=root)
    if breathing_head_lead:
        out = MC.apply_breathing_and_head_lead(out, root=root)
        info["layered_polish"] = True
    return out, info


def dossier_stub_for_weapon(weapon_profile: dict[str, Any], name: str = "synth_weapon") -> dict[str, Any]:
    """Build a minimal compatible dossier dict so `proc_blade.build()` works with any synthesized weapon."""
    return {
        "schema": 3,
        "name": name,
        "category": "combat",
        "build": {
            "builder": "fp_weapon",
            "sword": {
                "length": float(weapon_profile.get("length", 5.03)),
                "grip": float(weapon_profile.get("grip", 1.23)),
                "kind": str(weapon_profile.get("kind", "katana")),
            },
            "gestures": {},
        },
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0

    def _flag(flag: str, default: str | None = None) -> str | None:
        if flag in args:
            i = args.index(flag)
            if i + 1 < len(args):
                return args[i + 1]
        return default

    name = args[0] if not args[0].startswith("--") else "synth_gesture"
    brief = _flag("--brief")
    weapon = _flag("--weapon")
    cuts_raw = _flag("--cuts")
    hits_raw = _flag("--hits")
    footwork = _flag("--footwork")
    spacing_raw = _flag("--grip-spacing")
    weight_raw = _flag("--weight")
    length_raw = _flag("--length")
    out_path = _flag("--out")

    two_hand: bool | None = None
    if "--two-hand" in args:
        two_hand = True
    elif "--one-hand" in args:
        two_hand = False

    if brief:
        spec = spec_from_brief(
            brief,
            name=name,
            weapon=weapon,
            hits=int(hits_raw) if hits_raw else None,
            footwork=footwork,
            two_hand=two_hand,
        )
    else:
        spec = {
            "name": name,
            "weapon": weapon or "katana",
            "two_hand": two_hand,
            "footwork": footwork,
        }
        if hits_raw:
            spec["hits"] = int(hits_raw)

    if cuts_raw:
        spec["cuts"] = [c.strip() for c in cuts_raw.split(",") if c.strip()]
    if spacing_raw:
        spec["grip_spacing"] = float(spacing_raw)
    if weight_raw:
        spec["weight"] = float(weight_raw)
    if length_raw:
        spec["length"] = float(length_raw)

    gesture = compile_gesture(spec)
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(gesture, fh, indent=1)
            fh.write("\n")

    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass",
                "name": gesture["name"],
                "weapon": gesture["weapon_profile"]["weapon"],
                "two_hand": gesture["two_hand"],
                "cuts": gesture["cuts"],
                "beats": len(gesture["beats"]),
                "duration": gesture["end"],
                "out": out_path,
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
