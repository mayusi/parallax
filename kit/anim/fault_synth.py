"""fault_synth.py — Deterministic synthetic bad-clip generator for testing & training fault detectors.

Deliberately builds R6 clips exhibiting named owner faults (`stilts`, `arm_only`, `off_balance`,
`foot_skate`, `pop_spike`) with zero owner effort so fault detectors (`owner_faults.py`,
`clip.metrics`, `motion_core.balance_margin`) are proven to catch regressions.

CLI:
    python kit/anim/fault_synth.py <fault_name> --out <clip.json>
    python kit/anim/fault_synth.py verify-detectors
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

FAULTS = ("stilts", "arm_only", "off_balance", "foot_skate", "pop_spike")


def _base_times(dur_s: float = 1.0, fps: int = 60) -> list[float]:
    n = int(round(dur_s * fps)) + 1
    return [round(i / fps, 6) for i in range(n)]


def build_fault_clip(fault_name: str, *, root: str = ROOT) -> dict[str, Any]:
    """Synthesize an R6 clip intentionally containing `fault_name`."""
    fn = str(fault_name).strip().lower()
    if fn not in FAULTS:
        raise ValueError(f"Unknown synthetic fault {fault_name!r}; expected one of {FAULTS}")

    if fn == "stilts":
        # Sword cut with zero crouch (standing bolt upright like stilts)
        spec = {
            "name": "SynthFault_Stilts",
            "fps": 60,
            "legs": "ik",
            "sword": {"blade": 4.2, "spacing": 0.55},
            "keys": [
                {"t": 0.0, "body": {"pos": [0.0, 0.0, 0.0], "lean": 0.0, "turn": -20.0, "tilt": 0.0},
                 "right_arm": {"hand": [0.9, 0.6, 0.6], "blade": [0.4, 0.8, 0.4]},
                 "left_arm": {"on_blade": 0.5},
                 "left_foot": {"at": [-0.5, 0.0], "lift": 0.0}, "right_foot": {"at": [0.5, 0.0], "lift": 0.0}},
                {"t": 0.35, "body": {"pos": [0.0, -0.02, 0.0], "lean": 2.0, "turn": 25.0, "tilt": 0.0},
                 "right_arm": {"hand": [-0.9, -0.3, 0.9], "blade": [-0.6, -0.5, 0.6]},
                 "left_arm": {"on_blade": 0.5}},
                {"t": 0.90, "body": {"pos": [0.0, 0.0, 0.0], "lean": 0.0, "turn": -10.0, "tilt": 0.0},
                 "right_arm": {"hand": [0.7, 0.3, 0.7], "blade": [0.2, 0.7, 0.6]},
                 "left_arm": {"on_blade": 0.5}},
            ],
        }
        return IK.solve_r6_softik_cpu(spec, root=root)

    if fn == "arm_only":
        # Sword cut where torso stays completely frozen and hand barely sweeps (< 2.0 st)
        spec = {
            "name": "SynthFault_ArmOnly",
            "fps": 60,
            "legs": "ik",
            "sword": {"blade": 4.2, "spacing": 0.55},
            "keys": [
                {"t": 0.0, "body": {"pos": [0.0, -0.30, 0.0], "lean": 4.0, "turn": 0.0, "tilt": 0.0},
                 "right_arm": {"hand": [0.55, 0.10, 0.80], "blade": [0.1, 0.7, 0.7]},
                 "left_arm": {"on_blade": 0.5},
                 "left_foot": {"at": [-0.5, 0.4], "lift": 0.0}, "right_foot": {"at": [0.5, -0.4], "lift": 0.0}},
                {"t": 0.35, "body": {"pos": [0.0, -0.30, 0.0], "lean": 4.0, "turn": 0.0, "tilt": 0.0},
                 "right_arm": {"hand": [0.25, -0.15, 0.92], "blade": [-0.2, -0.5, 0.8]},
                 "left_arm": {"on_blade": 0.5}},
                {"t": 0.85, "body": {"pos": [0.0, -0.30, 0.0], "lean": 4.0, "turn": 0.0, "tilt": 0.0},
                 "right_arm": {"hand": [0.55, 0.10, 0.80], "blade": [0.1, 0.7, 0.7]},
                 "left_arm": {"on_blade": 0.5}},
            ],
        }
        return IK.solve_r6_softik_cpu(spec, root=root)

    if fn == "off_balance":
        # Both feet planted far ahead (+0.75) while torso leans backward (-18 deg) behind support polygon
        spec = {
            "name": "SynthFault_OffBalance",
            "fps": 60,
            "legs": "ik",
            "keys": [
                {"t": 0.0, "body": {"pos": [0.0, -0.25, -0.65], "lean": -18.0, "turn": 0.0, "tilt": 0.0},
                 "left_foot": {"at": [-0.5, 0.75], "lift": 0.0}, "right_foot": {"at": [0.5, 0.70], "lift": 0.0}},
                {"t": 0.8, "body": {"pos": [0.0, -0.25, -0.65], "lean": -18.0, "turn": 0.0, "tilt": 0.0},
                 "left_foot": {"at": [-0.5, 0.75], "lift": 0.0}, "right_foot": {"at": [0.5, 0.70], "lift": 0.0}},
            ],
        }
        return IK.solve_r6_softik_cpu(spec, root=root)

    if fn == "foot_skate":
        # Grounded foot sliding 2.5 studs across the floor with lift=0.0
        spec = {
            "name": "SynthFault_FootSkate",
            "fps": 60,
            "legs": "ik",
            "keys": [
                {"t": 0.0, "body": {"pos": [0.0, -0.25, 0.0], "lean": 4.0, "turn": 0.0, "tilt": 0.0},
                 "left_foot": {"at": [-0.5, 0.3], "lift": 0.0}, "right_foot": {"at": [0.5, -0.3], "lift": 0.0}},
                {"t": 0.25, "body": {"pos": [0.0, -0.25, 2.5], "lean": 4.0, "turn": 0.0, "tilt": 0.0},
                 "left_foot": {"at": [-0.5, 2.8], "lift": 0.0}, "right_foot": {"at": [0.5, 2.2], "lift": 0.0}},
                {"t": 0.60, "body": {"pos": [0.0, -0.25, 2.5], "lean": 4.0, "turn": 0.0, "tilt": 0.0},
                 "left_foot": {"at": [-0.5, 2.8], "lift": 0.0}, "right_foot": {"at": [0.5, 2.2], "lift": 0.0}},
            ],
        }
        return IK.solve_r6_softik_cpu(spec, root=root)

    # pop_spike: sudden 1-frame 145-degree + 1.4-stud Right Arm teleport pop
    times = _base_times(0.6, 60)
    n = len(times)
    ident = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    joints = {j: {"frames": [list(ident) for _ in range(n)]} for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")}
    a = math.radians(145.0) * 0.5
    joints["Right Arm"]["frames"][n // 2] = [round(math.sin(a), 6), 0.0, 0.0, round(math.cos(a), 6), 1.4, 0.8, 0.0]
    return {"schema": 1, "name": "SynthFault_PopSpike", "rig": "R6", "fps": 60, "times": times, "duration": times[-1], "joints": joints}


def verify_detectors(root: str = ROOT) -> dict[str, Any]:
    """Verify every detector reliably catches its synthetic bad clip."""
    import motion_core as MC  # noqa: PLC0415
    import owner_faults as OF  # noqa: PLC0415

    rig = C.load_rig("r6", root=root)
    results: dict[str, Any] = {}

    c_st = build_fault_clip("stilts", root=root)
    f_st = [x["fault"] for x in OF.faults(c_st)]
    results["stilts"] = {"caught": "stilts" in f_st, "detected": f_st}

    c_ao = build_fault_clip("arm_only", root=root)
    f_ao = [x["fault"] for x in OF.faults(c_ao)]
    results["arm_only"] = {"caught": "arm-only" in f_ao, "detected": f_ao}

    c_ob = build_fault_clip("off_balance", root=root)
    bm = MC.clip_balance_report(c_ob, rig)
    results["off_balance"] = {"caught": not bm["balanced"], "min_margin_st": bm["min_margin_st"]}

    c_fs = build_fault_clip("foot_skate", root=root)
    m_fs = C.metrics(c_fs, rig)
    results["foot_skate"] = {"caught": any("slide" in p.lower() for p in m_fs["problems"]), "problems": m_fs["problems"]}

    import fast_turns as FT  # noqa: PLC0415

    c_pop = build_fault_clip("pop_spike", root=root)
    m_pop = C.metrics(c_pop, rig)
    _, ft_prob = FT.gate(c_pop)
    pop_caught = any("pop" in p.lower() for p in m_pop["problems"]) or bool(ft_prob)
    results["pop_spike"] = {"caught": pop_caught, "problems": m_pop["problems"], "fast_turn": ft_prob}

    all_ok = all(r["caught"] for r in results.values())
    return {
        "schema": 1,
        "status": "pass" if all_ok else "fail",
        "results": results,
        "summary": f"fault_synth verify: {sum(1 for r in results.values() if r['caught'])}/{len(results)} synthetic faults caught",
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    if args[0] == "verify-detectors":
        rep = verify_detectors(ROOT)
        print(json.dumps(rep, indent=1))
        return 0 if rep["status"] == "pass" else 1
    fn = args[0]
    out_p = args[args.index("--out") + 1] if "--out" in args else None
    clip = build_fault_clip(fn, root=ROOT)
    if out_p:
        os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(clip, fh, indent=1)
        print(json.dumps({"schema": 1, "status": "pass", "fault": fn, "out": out_p}))
    else:
        print(json.dumps({"schema": 1, "status": "pass", "fault": fn, "frames": len(clip["times"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
