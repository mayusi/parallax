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
            "body": {"pos": [0.0, float(crouch), cur_z], "lean": 9.0 if sign > 0 else 5.0, "turn": -12.0, "tilt": 0.0},
            "head": {"look": [0.0, 0.04, 1.0], "tilt": 0.0},
            "right_arm": {"swing": 46.0, "out": 18.0, "twist": -20.0},
            "left_arm": {"swing": 58.0, "out": 20.0, "twist": 24.0},
            "left_foot": {"at": [round(l_at[0], 3), round(l_at[1], 3)], "lift": 0.0, "turn": 8.0},
            "right_foot": {"at": [round(r_at[0], 3), round(r_at[1], 3)], "lift": 0.0, "turn": -18.0},
        }
    ]

    for i in range(n_steps):
        next_z = round(cur_z + step_z, 3)
        t_mid1 = round(t + 0.35 * step_dur_s, 4)
        t_land1 = round(t + 0.65 * step_dur_s, 4)
        t_mid2 = round(t + 0.85 * step_dur_s, 4)
        t_end = round(t + 1.15 * step_dur_s, 4)

        if mode == "retreat":
            # Rear foot (Right) steps back FIRST to catch falling COM, then lead foot (Left) pulls back
            r_new = [hw, round(next_z - hz, 3)]
            l_new = [-hw, round(next_z + hz, 3)]
            keys.append({
                "t": t_mid1,
                "body": {"pos": [0.0, round(crouch - 0.04, 3), round(0.5 * (cur_z + next_z), 3)], "lean": 2.0, "turn": -6.0, "tilt": 0.0},
                "right_foot": {"at": [hw, round(0.5 * (r_at[1] + r_new[1]), 3)], "lift": float(lift_h), "turn": -18.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
            })
            r_at = r_new
            keys.append({
                "t": t_land1,
                "body": {"pos": [0.0, float(crouch), next_z], "lean": 6.0, "turn": -10.0, "tilt": 0.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
            })
            keys.append({
                "t": t_mid2,
                "left_foot": {"at": [-hw, round(0.5 * (l_at[1] + l_new[1]), 3)], "lift": round(lift_h * 0.88, 3), "turn": 8.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
            })
            l_at = l_new
            keys.append({
                "t": t_end,
                "body": {"pos": [0.0, float(crouch), next_z], "lean": 7.0, "turn": -12.0, "tilt": 0.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
            })
        else:
            # Lead foot (Left) advances FIRST into wide lunge A-frame, then rear foot (Right) drives up
            l_new = [-hw, round(next_z + hz, 3)]
            r_new = [hw, round(next_z - hz, 3)]
            keys.append({
                "t": t_mid1,
                "body": {"pos": [0.0, round(crouch - 0.05, 3), round(0.5 * (cur_z + next_z), 3)], "lean": 12.0, "turn": 16.0 if i % 2 == 0 else -16.0, "tilt": 0.0},
                "left_foot": {"at": [-hw, round(0.5 * (l_at[1] + l_new[1]), 3)], "lift": float(lift_h), "turn": 8.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
            })
            l_at = l_new
            keys.append({
                "t": t_land1,
                "body": {"pos": [0.0, round(crouch - 0.06, 3), next_z], "lean": 14.0, "turn": 22.0 if i % 2 == 0 else -20.0, "tilt": 0.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
                "right_foot": {"at": list(r_at), "lift": 0.0, "turn": -18.0},
            })
            keys.append({
                "t": t_mid2,
                "right_foot": {"at": [hw, round(0.5 * (r_at[1] + r_new[1]), 3)], "lift": round(lift_h * 0.85, 3), "turn": -18.0},
                "left_foot": {"at": list(l_at), "lift": 0.0, "turn": 8.0},
            })
            r_at = r_new
            keys.append({
                "t": t_end,
                "body": {"pos": [0.0, float(crouch), next_z], "lean": 10.0, "turn": -10.0, "tilt": 0.0},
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


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    out_p = args[args.index("--out") + 1] if "--out" in args else None
    steps = int(args[args.index("--steps") + 1]) if "--steps" in args else 2
    stride = float(args[args.index("--stride") + 1]) if "--stride" in args else 0.50
    mode = args[args.index("--mode") + 1] if "--mode" in args else "okuri_ashi"
    clip, info = synthesize_footsteps_clip(n_steps=steps, stride=stride, mode=mode, root=ROOT)
    if out_p:
        os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(clip, fh, indent=1)
    print(json.dumps({"schema": 1, "status": "pass" if (info["balance"]["balanced"] and not info["metrics_problems"]) else "fail",
                      "balance": info["balance"], "problems": info["metrics_problems"], "out": out_p}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
