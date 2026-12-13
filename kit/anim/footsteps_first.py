"""footsteps_first.py — Footsteps-first martial & locomotion planner for R6 (direct answer to 'stilts' & falling over).

Plans WHERE the feet go and WHEN first (support-polygon schedule), then places the pelvis/torso
center of mass strictly inside the active support base at every planted beat, emitting an R6
controller spec and solved clip with grounded soles, athletic crouch, and zero off-balance lean.

CLI:
    python kit/anim/footsteps_first.py demo --out <clip.json> [--steps 3] [--stride 0.55]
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
import motion_core as MC  # noqa: E402


def plan_footsteps(
    *,
    n_steps: int = 2,
    stride: float = 0.50,
    stance_width: float = 0.58,
    aframe_half_z: float = 0.48,
    step_dur_s: float = 0.32,
    lift_h: float = 0.28,
    crouch: float = -0.34,
    mode: str = "okuri_ashi",
    fps: int = 60,
    name: str = "FootstepsFirstR6",
) -> dict[str, Any]:
    """Plan a grounded footstep schedule first, then derive balanced torso COM keyframes over it.

    Stage coordinates (matching `ik_solver.solve_r6_softik_cpu`): +Z = forward, +Y = up.
    Modes:
      - `okuri_ashi`: kenjutsu advancing lunge-step (lead foot steps forward first, rear foot catches up)
      - `ayumi_ashi`: alternating passing martial steps
      - `retreat`: defensive rear-foot-first stagger back-steps
    """
    n_steps = max(1, int(n_steps))
    sign = -1.0 if mode == "retreat" else 1.0
    step_z = sign * abs(float(stride))
    hw = max(0.45, float(stance_width))
    hz = max(0.36, float(aframe_half_z))

    cur_z = 0.0
    l_at = [-hw, cur_z + hz]
    r_at = [hw, cur_z - hz]
    t = 0.0

    keys: list[dict[str, Any]] = [
        {
            "t": 0.0,
            "body": {"pos": [0.0, float(crouch), cur_z], "lean": 4.0, "turn": -16.0, "tilt": -5.0},
            "head": {"look": [0.0, 0.04, 1.0], "tilt": 2.0},
            "right_arm": {"swing": 46.0, "out": 20.0, "twist": -20.0},
            "left_arm": {"swing": 58.0, "out": 22.0, "twist": 24.0},
            "left_foot": {"at": [round(l_at[0], 3), round(l_at[1], 3)], "lift": 0.0, "turn": 8.0},
            "right_foot": {"at": [round(r_at[0], 3), round(r_at[1], 3)], "lift": 0.0, "turn": -18.0},
        }
    ]

    for i in range(n_steps):
        next_z = round(cur_z + step_z, 3)
        t_mid1 = round(t + 0.30 * step_dur_s, 4)
        t_land1 = round(t + 0.56 * step_dur_s, 4)
        t_mid2 = round(t + 0.80 * step_dur_s, 4)
        t_end = round(t + 1.15 * step_dur_s, 4)
        alt = 1.0 if i % 2 == 0 else -1.0

        if mode == "retreat":
            # Rear foot (Right) steps back FIRST to catch falling COM, then lead foot (Left) pulls back
            r_new = [hw, round(next_z - hz, 3)]
            l_new = [-hw, round(next_z + hz, 3)]
            keys.append({
                "t": t_mid1,
                "ease": "cubic_out",
                "body": {"pos": [0.0, round(crouch - 0.06, 3), round(0.5 * (cur_z + next_z), 3)], "lean": 2.0, "turn": -26.0 * alt, "tilt": -8.0 * alt},
                "head": {"look": [0.05 * alt, 0.04, 1.0], "tilt": 4.0 * alt},
                "right_arm": {"swing": 82.0 if i % 2 == 0 else 24.0, "out": 30.0, "twist": -26.0},
                "left_arm": {"swing": 30.0 if i % 2 == 0 else 90.0, "out": 28.0, "twist": 28.0},
                "right_foot": {"at": [hw, round(0.5 * (r_at[1] + r_new[1]), 3)], "lift": float(lift_h), "turn": -18.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
            })
            r_at = r_new
            keys.append({
                "t": t_land1,
                "ease": "cubic_out",
                "body": {"pos": [round(0.20 * alt, 3), round(crouch - 0.14, 3), round(next_z - 0.34, 3)], "lean": 25.0, "turn": 34.0 * alt, "tilt": 13.0 * alt},
                "head": {"look": [0.0, 0.03, 1.0], "tilt": -3.0 * alt},
                "right_arm": {"swing": 126.0 if i % 2 == 0 else 28.0, "out": 46.0, "twist": -34.0},
                "left_arm": {"swing": 26.0 if i % 2 == 0 else 126.0, "out": 42.0, "twist": 34.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
            })
            keys.append({
                "t": t_mid2,
                "ease": "cubic_inout",
                "right_arm": {"swing": 64.0, "out": 22.0, "twist": -18.0},
                "left_arm": {"swing": 70.0, "out": 24.0, "twist": 22.0},
                "left_foot": {"at": [-hw, round(0.5 * (l_at[1] + l_new[1]), 3)], "lift": round(lift_h * 0.88, 3), "turn": 8.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
            })
            l_at = l_new
            keys.append({
                "t": t_end,
                "ease": "cubic_inout",
                "body": {"pos": [0.0, float(crouch), next_z], "lean": 6.0, "turn": -14.0, "tilt": -3.0},
                "head": {"look": [0.0, 0.04, 1.0], "tilt": 0.0},
                "right_arm": {"swing": 48.0, "out": 20.0, "twist": -20.0},
                "left_arm": {"swing": 58.0, "out": 22.0, "twist": 24.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
            })
        else:
            # Lead foot (Left) advances FIRST into wide lunge A-frame, then rear foot (Right) drives up
            l_new = [-hw, round(next_z + hz, 3)]
            r_new = [hw, round(next_z - hz, 3)]
            keys.append({
                "t": t_mid1,
                "ease": "cubic_in",
                "body": {"pos": [0.0, round(crouch - 0.05, 3), round(0.5 * (cur_z + next_z), 3)], "lean": 3.0, "turn": -30.0 * alt, "tilt": -8.0 * alt},
                "head": {"look": [0.06 * alt, 0.04, 1.0], "tilt": 4.0 * alt},
                "right_arm": {"swing": 12.0 if i % 2 == 0 else 88.0, "out": 32.0, "twist": -30.0},
                "left_arm": {"swing": 92.0 if i % 2 == 0 else 18.0, "out": 30.0, "twist": 30.0},
                "left_foot": {"at": [-hw, round(0.5 * (l_at[1] + l_new[1]), 3)], "lift": float(lift_h), "turn": 8.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
            })
            l_at = l_new
            keys.append({
                "t": t_land1,
                "ease": "cubic_out",
                "body": {"pos": [round(0.20 * alt, 3), round(crouch - 0.15, 3), round(next_z + 0.35, 3)], "lean": 27.0, "turn": 42.0 * alt, "tilt": 13.5 * alt},
                "head": {"look": [0.0, 0.03, 1.0], "tilt": -4.0 * alt},
                "right_arm": {"swing": 136.0 if i % 2 == 0 else 20.0, "out": 46.0, "twist": -36.0},
                "left_arm": {"swing": 16.0 if i % 2 == 0 else 134.0, "out": 42.0, "twist": 34.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
            })
            keys.append({
                "t": t_mid2,
                "ease": "cubic_inout",
                "right_arm": {"swing": 76.0 if i % 2 == 0 else 48.0, "out": 24.0, "twist": -22.0},
                "left_arm": {"swing": 46.0 if i % 2 == 0 else 78.0, "out": 24.0, "twist": 24.0},
                "right_foot": {"at": [hw, round(0.5 * (r_at[1] + r_new[1]), 3)], "lift": round(lift_h * 0.85, 3), "turn": -18.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
            })
            r_at = r_new
            keys.append({
                "t": t_end,
                "ease": "cubic_inout",
                "body": {"pos": [0.0, float(crouch), next_z], "lean": 6.0, "turn": -14.0, "tilt": -3.0},
                "head": {"look": [0.0, 0.04, 1.0], "tilt": 0.0},
                "right_arm": {"swing": 48.0, "out": 20.0, "twist": -20.0},
                "left_arm": {"swing": 58.0, "out": 22.0, "twist": 24.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
            })
        cur_z = next_z
        t = t_end

    return {
        "name": name,
        "fps": int(fps),
        "legs": "ik",
        "footsteps_first": True,
        "mode": mode,
        "keys": keys,
    }


def synthesize_footsteps_clip(
    *,
    n_steps: int = 2,
    stride: float = 0.50,
    mode: str = "okuri_ashi",
    name: str = "FootstepsFirstR6",
    root: str = ROOT,
    **kwargs: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build and balance-verify an R6 clip from a footsteps-first plan."""
    spec = plan_footsteps(n_steps=n_steps, stride=stride, mode=mode, name=name, **kwargs)
    clip = IK.solve_r6_softik_cpu(spec, root=root)
    clip["source"] = {**(clip.get("source") or {}), "engine": "footsteps_first", "mode": mode, "n_steps": n_steps}
    rig = C.load_rig("r6", root=root)
    bal = MC.clip_balance_report(clip, rig)
    m = C.metrics(clip, rig)
    return clip, {"balance": bal, "metrics_problems": m["problems"], "spec": spec}


def infer_footsteps_params(brief: str) -> dict[str, Any]:
    """Infer footsteps-first mode, step count, and stride from a plain-English brief."""
    low = str(brief or "").lower()
    if any(w in low for w in ("retreat", "backstep", "back step", "backward", "defensive", "stagger back")):
        mode = "retreat"
    elif any(w in low for w in ("passing", "ayumi", "alternating", "walk", "march")):
        mode = "ayumi_ashi"
    else:
        mode = "okuri_ashi"
    import re as _re  # noqa: PLC0415

    m_steps = _re.search(r"\b(\d+)\s*[- ]?steps?\b", low)
    n_steps = max(1, min(6, int(m_steps.group(1)))) if m_steps else 2
    stride = 0.62 if any(w in low for w in ("long", "wide", "deep", "lunge", "sprint")) else (0.38 if any(w in low for w in ("short", "tight", "small")) else 0.50)
    return {"mode": mode, "n_steps": n_steps, "stride": stride}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    indent = 1 if "--pretty" in args else None
    out_p = args[args.index("--out") + 1] if "--out" in args else None
    steps = int(args[args.index("--steps") + 1]) if "--steps" in args else 2
    stride = float(args[args.index("--stride") + 1]) if "--stride" in args else 0.50
    mode = args[args.index("--mode") + 1] if "--mode" in args else "okuri_ashi"
    name = args[args.index("--name") + 1] if "--name" in args else "FootstepsFirstR6"
    clip, info = synthesize_footsteps_clip(n_steps=steps, stride=stride, mode=mode, name=name, root=ROOT)
    if out_p:
        os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(clip, fh, indent=1)
    ok = bool(info["balance"]["balanced"] and not info["metrics_problems"])
    print(json.dumps({"schema": 1, "status": "pass" if ok else "fail",
                      "balance": info["balance"], "problems": info["metrics_problems"], "out": out_p}, indent=indent))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
