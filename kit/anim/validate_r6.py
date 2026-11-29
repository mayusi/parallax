"""validate_r6.py — Unified final-output validator for Parallax R6 animation clips.

Runs strictly AFTER all solving, polishing, stylizing, and root/event post-processing:
  1. Engine motion metrics (``clip.metrics``)
  2. Explicit hip-socket attachment gap (Torso [+-0.5, -1.0, 0.0] vs Leg [0, +1.0, 0])
  3. Sole-contact coverage & planted-foot drift per foot (rejects false "0 skate" when
     a locomotion loop/transition has < 2 grounded contact samples per foot)
  4. In-hand weapon fidelity (``in_hand.read``) on armed R6 clips
  5. Event attribution (``Hit`` must name ``by``) and root-motion presence on travel moves

CLI:
    python kit/anim/validate_r6.py <clip.json>
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import in_hand as IH  # noqa: E402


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


def validate_clip(
    clip: dict[str, Any],
    rig: dict[str, Any] | str | None = None,
    root: str = ".",
) -> dict[str, Any]:
    """Run unified final-output R6 geometry, contact, weapon, root, and event validation."""
    rig_name = str((rig["rig"] if isinstance(rig, dict) else rig) or clip.get("rig") or "R6")
    rig_obj = rig if isinstance(rig, dict) else C.load_rig(rig_name, root=root)
    if rig_obj["rig"].upper() != "R6":
        raise ValueError(f"validate_r6 only validates R6 clips (got {rig_obj['rig']})")

    m = C.metrics(clip, rig_obj)
    frames = C.world_frames(clip, rig_obj)
    problems = list(m.get("problems") or [])

    max_gap, r_gap, l_gap = _measure_hip_gaps(frames)
    loco = clip.get("locomotion") if isinstance(clip.get("locomotion"), dict) else {}
    src = clip.get("source") if isinstance(clip.get("source"), dict) else {}
    is_loco = bool(loco) or bool(clip.get("loop")) or src.get("generator") in ("loco_pack.py", "r6_loco_synth")
    kind = str(loco.get("kind") or "")
    hip_limit = 0.45 if is_loco else 1.35
    if max_gap > hip_limit:
        problems.append(f"hip_gap: max leg detachment {max_gap:.3f} st > {hip_limit:.2f} st")

    sole_cov = _measure_sole_coverage(clip, rig_obj, frames)
    expect_ground = is_loco and kind not in ("jump",)
    if expect_ground:
        for leg, st in sole_cov.items():
            if st["contact_frames"] < 2:
                problems.append(f"sole_coverage: {leg} has only {st['contact_frames']} floor contact frame(s)")
            if st["foot_phase_air_mismatches"] > 0:
                problems.append(
                    f"foot_phase: {leg} marks {st['foot_phase_air_mismatches']} airborne frame(s) as planted"
                )

    ih_res = None
    if isinstance(clip.get("sword"), dict) and clip["sword"].get("tip"):
        ih_res = IH.read(clip)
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
        "problems": problems,
        "hip_gap_studs": {"max": round(max_gap, 4), "right": round(r_gap, 4), "left": round(l_gap, 4)},
        "sole_coverage": sole_cov,
        "in_hand_worst": round(float(ih_res["worst"]), 4) if ih_res and ih_res.get("weapon") else None,
        "has_root": isinstance(clip.get("root"), list),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: validate_r6.py <clip.json>"}))
        return 2
    clip = C.load_clip(args[0])
    rep = validate_clip(clip)
    print(json.dumps(rep, indent=1))
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
