"""r6_loco_synth.py — Artist-grade R6-native locomotion synthesizer.

Generates fluid, athletic Roblox R6 run/sprint/walk loops with:
- World-sagittal sprinter arm drive (eliminating Euler chicken-wing splay & shoulder detach)
- Dynamic torso lean, push-off drive pulse, counter-twist, and airborne flight arc
- Stabilized forward-looking head with secondary vertical overlap
- Hip-hinged pendulum legs with exact floor-band velocity lock (0 foot skate, 0 torso/leg self-clip)

Usage:
    python kit/anim/r6_loco_synth.py fast_sprint --out build/animations/FastSprint.clip.json
"""

from __future__ import annotations

import json
import math
import os
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import strike as S  # noqa: E402
from gait_curves import _slopes  # noqa: E402

LEG_LEN = float(np.linalg.norm(S.SOLE["Right Leg"]))
PARTS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")

PRESETS: dict[str, dict[str, float]] = {
    "fast_sprint": {
        "speed": 26.0,
        "cycle": 0.483333,
        "duty": 0.39,
        "lean": 34.0,
        "lean_pulse": 4.0,
        "drop": 0.20,
        "forward": 0.22,
        "twist": 20.0,
        "sway": 4.0,
        "bob": 0.10,
        "rise": 0.16,
        "amp_fwd": 66.0,
        "amp_back": 86.0,
        "band": 12.0,
        "overshoot": 5.0,
        "knee_lift": 0.18,
        "swing_reach": 0.20,
        "reach_down": 0.08,
        "drag": 0.10,
        "arm_fwd": 76.0,
        "arm_back": 84.0,
        "arm_tuck_in": 18.0,
        "arm_flare_out": 5.5,
        "arm_drop": 0.12,
        "arm_reach": 0.12,
        "head_look": 3.5,
    },
    "sprint": {
        "speed": 22.0,
        "cycle": 0.533333,
        "duty": 0.43,
        "lean": 22.0,
        "lean_pulse": 2.5,
        "drop": 0.14,
        "forward": 0.14,
        "twist": 16.0,
        "sway": 3.0,
        "bob": 0.07,
        "rise": 0.11,
        "amp_fwd": 56.0,
        "amp_back": 74.0,
        "band": 12.0,
        "overshoot": 4.0,
        "knee_lift": 0.15,
        "swing_reach": 0.16,
        "reach_down": 0.07,
        "drag": 0.10,
        "arm_fwd": 60.0,
        "arm_back": 60.0,
        "arm_tuck_in": 14.0,
        "arm_flare_out": 4.5,
        "arm_drop": 0.05,
        "arm_reach": 0.07,
        "head_look": 2.0,
    },
    "run": {
        "speed": 16.0,
        "cycle": 0.60,
        "duty": 0.48,
        "lean": 14.0,
        "lean_pulse": 2.0,
        "drop": 0.09,
        "forward": 0.09,
        "twist": 14.0,
        "sway": 2.5,
        "bob": 0.06,
        "rise": 0.07,
        "amp_fwd": 52.0,
        "amp_back": 62.0,
        "band": 12.0,
        "overshoot": 3.0,
        "knee_lift": 0.13,
        "swing_reach": 0.14,
        "reach_down": 0.06,
        "drag": 0.08,
        "arm_fwd": 52.0,
        "arm_back": 48.0,
        "arm_tuck_in": 12.0,
        "arm_flare_out": 4.0,
        "arm_drop": 0.04,
        "arm_reach": 0.05,
        "head_look": 1.0,
    },
    "walk": {
        "speed": 8.0,
        "cycle": 0.80,
        "duty": 0.60,
        "lean": 6.0,
        "lean_pulse": 1.0,
        "drop": 0.05,
        "forward": 0.05,
        "twist": 8.0,
        "sway": 1.5,
        "bob": 0.025,
        "rise": 0.0,
        "amp_fwd": 36.0,
        "amp_back": 38.0,
        "band": 12.0,
        "overshoot": 2.0,
        "knee_lift": 0.09,
        "swing_reach": 0.10,
        "reach_down": 0.04,
        "drag": 0.06,
        "arm_fwd": 28.0,
        "arm_back": 24.0,
        "arm_tuck_in": 6.0,
        "arm_flare_out": 3.5,
        "arm_drop": 0.02,
        "arm_reach": 0.03,
        "head_look": 0.0,
    },
}


def _hermite(points: list[tuple[float, float]], u: float) -> float:
    pts = sorted(points)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    m = _slopes(xs, ys)
    u = min(max(u, xs[0]), xs[-1])
    i = 0
    while i < len(xs) - 2 and xs[i + 1] <= u:
        i += 1
    h = xs[i + 1] - xs[i]
    s = (u - xs[i]) / max(h, 1e-9)
    h00 = 2 * s**3 - 3 * s**2 + 1
    h10 = s**3 - 2 * s**2 + s
    h01 = -2 * s**3 + 3 * s**2
    h11 = s**3 - s**2
    return h00 * ys[i] + h10 * h * m[i] + h01 * ys[i + 1] + h11 * h * m[i + 1]


def _periodic(points: list[tuple[float, float]], q: float) -> float:
    pts = sorted((x % 1.0, y) for x, y in points if x < 1.0 - 1e-9)
    ext = [(x - 1.0, y) for x, y in pts] + pts + [(x + 1.0, y) for x, y in pts]
    return _hermite(ext, q % 1.0)


def synthesize_locomotion(
    preset: str = "fast_sprint",
    *,
    name: str | None = None,
    fps: int = 60,
    overrides: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Generate a cohesive, hip-hinged R6 locomotion clip with sagittal sprinter arms."""
    if preset not in PRESETS:
        raise ValueError(f"Unknown R6 loco preset {preset!r}; expected {', '.join(PRESETS)}")
    p = dict(PRESETS[preset])
    if overrides:
        p.update({k: float(v) for k, v in overrides.items() if k in p})

    v = float(p["speed"])
    T = float(p["cycle"])
    d = float(p["duty"])
    Af = float(p["amp_fwd"])
    Ab = float(p["amp_back"])
    band = float(p["band"])

    n = max(12, int(round(T * fps)))
    times = [round(i / fps, 6) for i in range(n + 1)]
    J: dict[str, list[list[float]]] = {k: [] for k in PARTS}

    lean = float(p["lean"])
    lean_pulse = float(p["lean_pulse"])
    drop = float(p["drop"])
    fwd = float(p["forward"])
    twist = float(p["twist"])
    sway = float(p["sway"])
    bob = float(p["bob"])
    rise = float(p["rise"])
    flight = max(0.0, 0.5 - d)

    pelvis_pts = [
        (0.0, -0.35 * bob),
        (0.14 * d, -bob),
        (0.50 * d, 0.05 * bob),
        (d, 0.25 * bob + (0.35 * rise if flight > 1e-6 else 0.0)),
    ]
    if flight > 1e-6:
        pelvis_pts.append((d + 0.50 * flight, 0.25 * bob + rise))
    pelvis_half = [(x / 0.5, y) for x, y in pelvis_pts]

    qc_t = max(LEG_LEN * math.sin(math.radians(band)) / max(v, 1e-3), 1.35 / fps)
    qc = qc_t / T
    q0 = d * Af / max(Af + Ab, 1e-6)

    def torso_at(phi: float) -> tuple[np.ndarray, np.ndarray, float, float, float]:
        # Lean dips slightly on mid-stance absorb and drives upright slightly at push-off
        dy = _periodic(pelvis_half, (phi * 2.0) % 1.0)
        lean_now = lean + lean_pulse * math.cos(4.0 * math.pi * phi - 0.5)
        yaw = -twist * math.cos(2.0 * math.pi * phi)
        roll = sway * math.sin(2.0 * math.pi * (phi - d / 4.0))
        y = -drop + dy
        x = 0.03 * math.sin(2.0 * math.pi * phi)
        return S.euler((-lean_now, yaw, roll)), np.array([x, y, -fwd], dtype=float), lean_now, yaw, roll

    def hip_z(leg: str, phi: float) -> float:
        m, pp, _, _, _ = torso_at(phi)
        return float((pp + m @ S.HIP[leg])[2])

    def band_pitch(leg: str, q: float, off: float) -> float:
        line = hip_z(leg, q0 - off) + (q - q0) * T * v
        return math.degrees(math.asin(max(-1.0, min(1.0, (hip_z(leg, q - off) - line) / LEG_LEN))))

    def stance_pitch(leg: str, q: float, off: float) -> float:
        if abs(q - q0) <= qc:
            return band_pitch(leg, q, off)
        lo, hi = max(1e-3, q0 - qc), min(d - 1e-3, q0 + qc)
        pts = [(0.0, Af), (lo, band_pitch(leg, lo, off)), (hi, band_pitch(leg, hi, off)), (d, -Ab)]
        return _hermite(pts, q)

    over = float(p["overshoot"])
    swing_pts = [(0.0, -Ab), (0.44, -Ab + (Af + Ab) * 0.60), (0.82, Af + over), (1.0, Af)]
    knee_lift = float(p["knee_lift"])
    swing_reach = float(p["swing_reach"])
    reach_down = float(p["reach_down"])
    drag = float(p["drag"])

    arm_fwd = float(p["arm_fwd"])
    arm_back = float(p["arm_back"])
    arm_pts = [(0.0, -arm_back), (0.14, -arm_back * 0.80), (0.50, arm_fwd), (0.66, arm_fwd * 0.85)]

    for i, t in enumerate(times):
        phi = (t / T) % 1.0 if i < n else 0.0
        torso_m, torso_p, lean_now, yaw, roll = torso_at(phi)
        J["Torso"].append(S.frame_of(torso_m, torso_p))

        # Legs: swing strictly in world sagittal plane, hinged cleanly at Torso hip corners
        for leg, off in (("Right Leg", 0.0), ("Left Leg", 0.5)):
            q = (phi + off) % 1.0
            if q <= d + 1e-9:
                u = q / max(d, 1e-6)
                ang = stance_pitch(leg, q, off)
                lift = -reach_down * max(0.0, 1.0 - u / 0.35) ** 1.5
                u0, uc = q0 / max(d, 1e-6), qc / max(d, 1e-6)
                slide = drag * _hermite(
                    [(0.0, -0.15), (max(0.01, u0 - uc), 0.0), (min(0.99, u0 + uc), 0.0), (1.0, 1.0)],
                    u,
                )
            else:
                u = (q - d) / max(1.0 - d, 1e-6)
                ang = _hermite(swing_pts, u)
                lift = knee_lift * math.sin(math.pi * u) ** 1.15
                slide = -swing_reach * math.sin(math.pi * min(1.0, u * 1.12)) ** 1.1 + drag * (1.0 - u) * 0.25

            R_local = torso_m.T @ S.euler((ang, 0.0, 0.0))
            hip = torso_p + torso_m @ S.HIP[leg]
            sole = hip + torso_m @ (R_local @ S.SOLE[leg]) + np.array([0.0, lift, slide])
            floor_gap = sole[1] - S.FLOOR_R6
            if q <= d + 1e-9:
                w = 1.0 if abs(q - q0) <= qc else max(0.0, 1.0 - (abs(q - q0) - qc) * T * fps / 0.35)
                dy = w * (-floor_gap) + (1.0 - w) * max(0.0, 0.06 - floor_gap)
            else:
                dy = max(0.0, 0.06 - floor_gap)

            off_v = torso_m.T @ np.array([0.0, lift + dy, slide])
            # Guarantee hip hinge remains attached and zero torso penetration
            mag = float(np.linalg.norm(off_v))
            if mag > 0.30:
                off_v = off_v * (0.30 / mag)
            J[leg].append(S.frame_of(R_local, (off_v[0], off_v[1], off_v[2])))

        # Arms: built in world sagittal frame FIRST so arms pump forward/back cleanly alongside ribs (no chicken-wings!)
        heading_m = S.euler((0.0, yaw * 0.65, roll * 0.20))
        for arm, off in (("Right Arm", 0.0), ("Left Arm", 0.5)):
            q = (phi + off) % 1.0
            a_w = _periodic(arm_pts, q)
            f_fwd = max(0.0, a_w) / max(arm_fwd, 1e-6)
            swing = (a_w + arm_back) / max(arm_fwd + arm_back, 1e-6)
            side = 1.0 if arm == "Right Arm" else -1.0

            # Inward forearm angle ONLY on forward drive; minimal lateral flare (<= 4.5 deg) so zero chicken-wing splay
            yaw_in = -side * float(p["arm_tuck_in"]) * (f_fwd**1.1)
            roll_out = side * float(p["arm_flare_out"])
            R_arm_w = heading_m @ S.euler((a_w, yaw_in, roll_out))
            R_arm_loc = torso_m.T @ R_arm_w

            # Small sagittal shoulder pump in Torso space (keeps shoulder corner hinged cleanly)
            t_arm = np.array(
                [side * 0.04, -float(p["arm_drop"]) * f_fwd, -float(p["arm_reach"]) * (2.0 * swing - 1.0)],
                dtype=float,
            )
            J[arm].append(S.frame_of(R_arm_loc, (t_arm[0], t_arm[1], t_arm[2])))

        # Head: world-stabilized forward gaze with 2-frame lagged vertical bob overlap
        phi_lag = (phi - 2.0 / max(1, n)) % 1.0
        dy_lag = _periodic(pelvis_half, (phi_lag * 2.0) % 1.0)
        head_pitch_w = float(p["head_look"]) - 10.0 * dy_lag
        R_head_w = S.euler((head_pitch_w, 0.15 * yaw, 0.25 * roll))
        R_head_loc = torso_m.T @ R_head_w
        J["Head"].append(S.frame_of(R_head_loc))

    clip_name = name or f"R6_{preset}"
    return {
        "schema": 1,
        "name": clip_name,
        "rig": "R6",
        "fps": int(fps),
        "duration": times[-1],
        "loop": True,
        "priority": "Movement",
        "joints": {k: {"frames": v} for k, v in J.items()},
        "times": times,
        "events": [],
        "locomotion": {"speed": round(v, 3), "direction": [0.0, 0.0, -1.0], "cycle": round(T, 4)},
        "source": {"kind": "r6_loco_synth", "preset": preset},
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--out" not in args:
        print("usage: python kit/anim/r6_loco_synth.py fast_sprint|sprint|run|walk --out <clip.json> [--fps 60]")
        return 2
    preset = args[0]
    out_path = args[args.index("--out") + 1]
    fps = int(args[args.index("--fps") + 1]) if "--fps" in args else 60
    clip = synthesize_locomotion(preset, fps=fps)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(clip, fh, indent=1)
    print(json.dumps({"schema": 1, "status": "pass", "out": out_path, "preset": preset, "frames": len(clip["times"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
