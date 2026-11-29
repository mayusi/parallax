"""r6_native_synth.py — Native Roblox R6 Pose-to-Pose Combat Synthesizer (pure code, zero runtime LLMs).

Authors Battlegrounds / Moon Animator R6 combat directly in R6's own visual grammar
using ``assets/rigs/R6_IK.blend`` (or its calibrated CPU twin ``ik_solver.solve_r6_softik_cpu``)
instead of tracing frame-by-frame human mocap curves onto 6 rigid blocks.

Design principles (calibrated to Parallax R6 lessons & assets/animations/calibration):
1. Stepped Extreme Silhouettes First: support `--blocking-clip` to emit held key poses before
   interpolating, or full 60 fps clips with explicit Battlegrounds spacing.
2. Dynamic Athletic Footwork: staggered stances, single-foot lunge steps landing 1-2 frames
   before impact, zero-slide planted sole pivots, and hip-anchored aerial kick arcs that
   avoid both static-foot statues and behind-torso leg poke-through.
3. Asymmetric Battlegrounds Spacing: deliberate anticipation holds -> 2..4f explosive whips
   (`quint_in`/`quart_in`, 1,400-3,000 deg/s) -> 3..4f micro-drift hitstops -> overshoot
   follow-through -> >=50% weighted recovery with overlapping head/arm drag.
4. Beat-Driven Reference Translation: ``synthesize_from_reference_clip`` extracts semantic
   beats (archetype, hit timing, weapon, duration) from R15/SOMA clips while discarding noisy
   human joint trajectories.

CLI:
    python kit/anim/r6_native_synth.py --archetype overhead_cleave --out cleave.clip.json
        [--style aggressive|heavy|proper|calm|snappy] [--blocking-out blocking.clip.json]
        [--pose-out cleave.pose.json] [--blend-out cleave.r6.blend] [--r6-backend auto|blender|cpu]
"""

from __future__ import annotations

import copy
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
import combat_polish as CP  # noqa: E402
import ik_solver as IK  # noqa: E402
import rig_schema as RS  # noqa: E402

NATIVE_STYLE_MODIFIERS: dict[str, dict[str, Any]] = {
    "calm":       {"yaw_mul": 0.90, "crouch_add": 0.00, "tempo": 1.15, "weight": "light",  "hand_spread": 0.95},
    "proper":     {"yaw_mul": 1.00, "crouch_add": 0.02, "tempo": 1.00, "weight": "medium", "hand_spread": 1.00},
    "aggressive": {"yaw_mul": 1.18, "crouch_add": 0.06, "tempo": 0.94, "weight": "medium", "hand_spread": 1.10},
    "heavy":      {"yaw_mul": 1.12, "crouch_add": 0.10, "tempo": 1.12, "weight": "heavy",  "hand_spread": 1.08},
    "snappy":     {"yaw_mul": 1.10, "crouch_add": 0.03, "tempo": 0.85, "weight": "light",  "hand_spread": 1.06},
}


def _unit(v: Any) -> np.ndarray:
    a = np.asarray(v, dtype=float)
    n = float(np.linalg.norm(a))
    return a / n if n > 1e-9 else np.zeros_like(a)


def _hip_anchor_stage(body_spec: dict[str, Any], side: str) -> np.ndarray:
    """Compute exact stage-space R6 hip anchor given a controller ``body`` spec."""
    b_pos = RS.stage_to_blender(body_spec.get("pos", [0.0, 0.0, 0.0]))
    D_body = IK._about(RS.R6_PIVOT_BLENDER["Torso"], IK._body_rot_blender(body_spec), b_pos)
    hip_bl = (D_body @ np.append(IK._R6_HIP_ANCHOR_BLENDER[side], 1.0))[:3]
    return RS.blender_to_stage(hip_bl)


def _kick_foot_from_dir(
    body_spec: dict[str, Any],
    kick_dir_stage: list[float] | np.ndarray,
    leg_len: float = 1.92,
    turn: float = 0.0,
    side: str = "Right Leg",
) -> dict[str, Any]:
    """Place an aerial kicking foot at ``hip_anchor + leg_len * unit(kick_dir_stage)``.

    Guarantees zero rear-torso leg poke-through (`leg_len >= 1.55`) and zero hip socket
    detachment (`leg_len <= 1.96`) in ``R6_IK.blend``'s SoftIK solver.
    """
    hip = _hip_anchor_stage(body_spec, side)
    d = _unit(kick_dir_stage)
    if float(np.linalg.norm(d)) < 1e-6:
        d = np.array([0.0, 0.0, 1.0], dtype=float)
    tgt = hip + d * float(leg_len)
    lift = max(0.05, float(tgt[1]))
    return {"at": [round(float(tgt[0]), 3), round(float(tgt[2]), 3)], "lift": round(lift, 3), "turn": round(float(turn), 2)}


# ---------------------------------------------------------------------------
# Canonical Battlegrounds Native R6 Combat Archetypes
# ---------------------------------------------------------------------------
# Each frame defines exact stage poses (x right, y up from floor, z forward),
# non-uniform Battlegrounds easing segments (`cubic_out` coil -> `quint_in` whip
# -> `linear` hitstop hold -> `cubic_out` overshoot -> `cubic_inout` recover),
# and explicit single-foot stepping / zero-slide pivoting.

NATIVE_ARCHETYPES: dict[str, dict[str, Any]] = {
    "overhead_cleave": {
        "weapon": {"blade": 4.6, "grip_pitch": 55.0, "spacing": 0.78, "kind": "greatsword"},
        "two_hand": True,
        "native_timed": True,
        "duration": 0.96,
        "hit_fracs": [0.40],
        "offsets": {"head": 2},
        "arm_stretch": 0.85,
        "frames": [
            # f00: low coiled hero greatsword guard (cubic_inout eliminates F0 velocity spike; wide zero-clip feet)
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.38, 0.0], 14.0, 26.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.76, 3.02, 1.38], "blade": [-0.14, 0.86, 0.49],
             "r_foot": [0.88, -0.58, 0.0, 24.0], "l_foot": [-0.72, 0.62, 0.0, 4.0]},
            # f13: deep C-curve anticipation arch & high heavy step lift
            {"u": 0.21, "ease": "cubic_out",
             "body": ([0.14, -0.42, -0.30], -24.0, 44.0, 11.0), "head": ([-0.08, 0.16, 1.0], 0.0),
             "r_hand": [0.72, 4.38, -0.26], "blade": [0.06, 0.76, -0.65],
             "r_foot": [0.88, -0.58, 0.0, 26.0], "l_foot": [-0.72, 0.96, 0.52, 2.0]},
            # f17: peak overhead coil hold before explosive whip
            {"u": 0.28, "ease": "quad_in",
             "body": ([0.16, -0.44, -0.36], -28.0, 48.0, 13.0), "head": ([-0.08, 0.20, 1.0], 0.0),
             "r_hand": [0.74, 4.52, -0.36], "blade": [0.08, 0.68, -0.73],
             "r_foot": [0.88, -0.58, 0.0, 28.0], "l_foot": [-0.72, 1.22, 0.56, 0.0]},
            # f21: breakdown — wide lunge foot SLAMS planted before hit + blade crowns high overhead
            {"u": 0.35, "ease": "linear",
             "body": ([0.02, -0.46, 0.26], 10.0, 2.0, -4.0), "head": ([0.0, 0.04, 1.0], 0.0),
             "r_hand": [0.34, 3.82, 1.58], "blade": [-0.04, 0.68, 0.73],
             "r_foot": [0.88, -0.58, 0.0, -8.0], "l_foot": [-0.72, 1.38, 0.0, -6.0]},
            # f24: EXPLOSIVE SLAM IMPACT — deep 40-deg anime lunge + >4.5st hand sweep + wide clear stance
            {"u": 0.42, "ease": "linear",
             "body": ([-0.08, -0.52, 0.66], 40.0, -38.0, -12.0), "head": ([0.06, -0.10, 1.0], 0.0),
             "r_hand": [-0.18, 2.12, 2.18], "blade": [-0.14, -0.48, 0.86],
             "r_foot": [0.88, -0.58, 0.0, -24.0], "l_foot": [-0.72, 1.38, 0.0, -10.0]},
            # f29: 3-frame hitstop micro-drift (heavy greatsword bites into floor)
            {"u": 0.49, "ease": "cubic_out",
             "body": ([-0.09, -0.54, 0.68], 42.0, -41.0, -13.0), "head": ([0.06, -0.12, 1.0], 0.0),
             "r_hand": [-0.24, 1.94, 2.22], "blade": [-0.16, -0.56, 0.81],
             "r_foot": [0.88, -0.58, 0.0, -26.0], "l_foot": [-0.72, 1.38, 0.0, -10.0]},
            # f35: deep overshoot follow-through across left hip (clear silhouette extension)
            {"u": 0.59, "ease": "cubic_inout",
             "body": ([-0.10, -0.50, 0.56], 34.0, -46.0, -13.0), "head": ([0.05, -0.12, 1.0], 0.0),
             "r_hand": [-0.66, 1.76, 1.66], "blade": [-0.24, -0.66, 0.71],
             "r_foot": [0.88, -0.58, 0.0, -26.0], "l_foot": [-0.72, 1.38, 0.0, -10.0]},
            # f46: weighted drag recovery step back
            {"u": 0.79, "ease": "cubic_inout",
             "body": ([-0.02, -0.42, 0.20], 18.0, -6.0, -5.0), "head": ([0.0, -0.02, 1.0], 0.0),
             "r_hand": [0.52, 2.38, 1.44], "blade": [-0.18, 0.38, 0.91],
             "r_foot": [0.88, -0.58, 0.0, 10.0], "l_foot": [-0.72, 0.98, 0.36, 0.0]},
            # f58: settle cleanly into starting hero guard
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.38, 0.0], 14.0, 26.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.76, 3.02, 1.38], "blade": [-0.14, 0.86, 0.49],
             "r_foot": [0.88, -0.58, 0.0, 24.0], "l_foot": [-0.72, 0.62, 0.0, 4.0]},
        ],
    },
    "spinning_kick": {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "striker": "Right Leg",
        "duration": 1.00,
        "hit_fracs": [0.43],
        "offsets": {"arms": 1, "head": 2},
        "arm_stretch": 0.84,
        "frames": [
            # f00: athletic bladed martial-arts stance — left pivot foot sits at origin [0, 0] for 0.000 slide 360 spin
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.22, -0.36, -0.10], 12.0, 22.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [1.68, 2.98, 0.94], "l_hand": [-1.18, 3.30, 1.28],
             "r_foot": [1.06, -0.68, 0.0, 26.0], "l_foot": [0.0, 0.0, 0.0, 8.0], "root_turn": 0.0},
            # f12: smooth shift onto pivot leg & continuous accelerating spin (linear -> zero mid-spin stutter)
            {"u": 0.20, "ease": "linear",
             "body": ([-0.22, -0.44, 0.04], 4.0, -12.0, -20.0), "head": ([0.24, 0.04, 0.97], 0.0),
             "r_hand": [1.78, 2.86, -0.48], "l_hand": [-1.54, 3.24, 0.86],
             "r_kick": {"dir": [0.76, 0.06, -0.38], "len": 1.76, "turn": 28.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -96.0},
            # f19: tight mid-spin chamber accelerating seamlessly into forward-facing roundhouse whip
            {"u": 0.31, "ease": "quad_in",
             "body": ([-0.50, -0.42, -0.06], -16.0, -22.0, -38.0), "head": ([0.45, 0.08, 0.89], 0.0),
             "r_hand": [1.88, 2.96, -1.04], "l_hand": [-1.92, 2.68, 0.32],
             "r_kick": {"dir": [0.64, 0.42, 0.64], "len": 1.74, "turn": -12.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -212.0},
            # f25: EXPLOSIVE HEAD-HEIGHT ROUNDHOUSE APEX (-318 deg -> strikes straight forward in full side profile!)
            {"u": 0.42, "ease": "linear",
             "body": ([-0.86, -0.46, -0.26], -32.0, -26.0, -56.0), "head": ([0.0, 0.16, 1.0], 0.0),
             "r_hand": [2.42, 4.02, -1.58], "l_hand": [-2.68, 1.54, -0.78],
             "r_kick": {"dir": [0.34, 0.59, 0.73], "len": 1.96, "turn": -82.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -318.0},
            # f29: 3-frame hitstop apex extension hold (crisp wide 4-point star silhouette + deep counterweight lean)
            {"u": 0.48, "ease": "cubic_out",
             "body": ([-0.88, -0.46, -0.28], -34.0, -28.0, -57.0), "head": ([0.0, 0.16, 1.0], 0.0),
             "r_hand": [2.46, 4.06, -1.62], "l_hand": [-2.72, 1.50, -0.82],
             "r_kick": {"dir": [0.32, 0.60, 0.73], "len": 1.96, "turn": -86.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -326.0},
            # f36: snap re-chamber completing full 360-deg spin
            {"u": 0.60, "ease": "cubic_inout",
             "body": ([-0.24, -0.42, 0.14], 8.0, -12.0, -18.0), "head": ([0.0, 0.04, 1.0], 0.0),
             "r_hand": [1.64, 2.92, 0.42], "l_hand": [-1.36, 3.24, 0.96],
             "r_kick": {"dir": [0.58, 0.18, 0.79], "len": 1.68, "turn": -20.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -354.0},
            # f44: heavy athletic landing dip (full 360 completion, zero-slide pivot foot)
            {"u": 0.73, "ease": "cubic_inout",
             "body": ([0.24, -0.50, 0.28], 24.0, 12.0, 4.0), "head": ([0.0, -0.04, 1.0], 0.0),
             "r_hand": [1.66, 2.78, 0.96], "l_hand": [-1.20, 3.08, 1.24],
             "r_foot": [1.06, 0.64, 0.0, 14.0], "l_foot": [0.0, 0.0, 0.0, 6.0], "root_turn": -360.0},
            # f52: lifting reset step back into guard
            {"u": 0.87, "ease": "cubic_inout",
             "body": ([0.22, -0.40, 0.06], 16.0, 18.0, -2.0), "head": ([0.0, -0.02, 1.0], 0.0),
             "r_hand": [1.66, 2.92, 0.94], "l_hand": [-1.18, 3.22, 1.26],
             "r_foot": [1.06, -0.04, 0.28, 22.0], "l_foot": [0.0, 0.0, 0.0, 8.0], "root_turn": -360.0},
            # f60: clean settle into martial-arts guard
            {"u": 1.00, "ease": "bezier",
             "body": ([0.22, -0.36, -0.10], 12.0, 22.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [1.68, 2.98, 0.94], "l_hand": [-1.18, 3.30, 1.28],
             "r_foot": [1.06, -0.68, 0.0, 26.0], "l_foot": [0.0, 0.0, 0.0, 8.0], "root_turn": -360.0},
        ],
    },
    "boxing_combo": {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "striker": "Right Arm",
        "duration": 1.26,
        "hit_fracs": [0.20, 0.43, 0.64],
        "offsets": {"arms": 1, "head": 2},
        "arm_stretch": 0.88,
        "frames": [
            # f00: athletic crouched orthodox boxing stance (wide zero-clip feet, clear high boxing guard)
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.36, 0.0], 22.0, 32.0, 2.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [1.86, 3.46, 0.88], "l_hand": [-1.40, 3.62, 1.72],
             "r_foot": [0.86, -0.46, 0.0, 26.0], "l_foot": [-0.74, 0.56, 0.0, 8.0]},
            # f08: bob-and-weave anticipation slip-back + step-in lift (clear upright/back lean contrast)
            {"u": 0.11, "ease": "quad_in",
             "body": ([0.18, -0.50, 0.00], -18.0, 40.0, -14.0), "head": ([-0.02, 0.04, 1.0], 0.0),
             "r_hand": [2.06, 3.42, 0.28], "l_hand": [-1.52, 3.16, 0.96],
             "r_foot": [0.86, -0.46, 0.0, 28.0], "l_foot": [-0.74, 0.84, 0.24, 4.0]},
            # f14: HIT 1 — snapping step-in LEFT JAB (high outward spear + high-wide rear wing -> crisp armpit gap)
            {"u": 0.19, "ease": "linear",
             "body": ([-0.14, -0.52, 0.60], 45.0, -24.0, 12.0), "head": ([0.04, -0.08, 1.0], 0.0),
             "r_hand": [2.36, 3.74, -0.68], "l_hand": [-0.96, 4.22, 3.24],
             "r_foot": [0.86, -0.46, 0.0, 14.0], "l_foot": [-0.74, 1.04, 0.0, 0.0]},
            # f17: 2f jab sting hold
            {"u": 0.23, "ease": "cubic_inout",
             "body": ([-0.15, -0.53, 0.62], 46.0, -26.0, 13.0), "head": ([0.04, -0.08, 1.0], 0.0),
             "r_hand": [2.38, 3.76, -0.72], "l_hand": [-0.94, 4.24, 3.28],
             "r_foot": [0.86, -0.46, 0.0, 14.0], "l_foot": [-0.74, 1.04, 0.0, 0.0]},
            # f25: deep bob-and-weave slip-back coil into right cross (68-deg pitch swing, aligned lean/tilt!)
            {"u": 0.35, "ease": "quad_in",
             "body": ([0.20, -0.52, 0.02], -20.0, 42.0, -16.0), "head": ([-0.04, 0.04, 1.0], 0.0),
             "r_hand": [2.16, 3.56, -0.22], "l_hand": [-1.72, 3.48, 1.88],
             "r_foot": [0.86, -0.46, 0.0, 28.0], "l_foot": [-0.74, 1.04, 0.0, 2.0]},
            # f31: HIT 2 — ALL-IN LUNGING RIGHT CROSS (lean + tilt reinforce forward drive -> crisp LOA!)
            {"u": 0.42, "ease": "linear",
             "body": ([-0.16, -0.54, 0.66], 47.0, -34.0, 18.0), "head": ([0.06, -0.08, 1.0], 0.0),
             "r_hand": [1.08, 4.28, 3.24], "l_hand": [-2.42, 3.76, -1.08],
             "r_foot": [0.86, -0.46, 0.0, -18.0], "l_foot": [-0.74, 1.04, 0.0, -6.0]},
            # f34: 2f cross impact hold
            {"u": 0.45, "ease": "cubic_inout",
             "body": ([-0.17, -0.54, 0.68], 48.0, -36.0, 19.0), "head": ([0.06, -0.08, 1.0], 0.0),
             "r_hand": [1.06, 4.30, 3.28], "l_hand": [-2.46, 3.78, -1.12],
             "r_foot": [0.86, -0.46, 0.0, -20.0], "l_foot": [-0.74, 1.04, 0.0, -6.0]},
            # f41: deep bob-and-weave slip-back + wide open right hook windup
            {"u": 0.54, "ease": "quad_in",
             "body": ([0.20, -0.52, 0.04], -18.0, 44.0, -16.0), "head": ([-0.04, 0.04, 1.0], 0.0),
             "r_hand": [1.72, 3.36, 1.08], "l_hand": [-1.82, 3.44, 0.92],
             "r_foot": [0.86, -0.46, 0.0, 28.0], "l_foot": [-0.74, 1.04, 0.0, 2.0]},
            # f44: smooth mid-arc wide right hook sweep
            {"u": 0.59, "ease": "linear",
             "body": ([0.02, -0.52, 0.36], 26.0, -4.0, 6.0), "head": ([0.02, -0.06, 1.0], 0.0),
             "r_hand": [1.04, 3.88, 2.48], "l_hand": [-1.96, 3.48, 0.24],
             "r_foot": [0.86, -0.46, 0.0, -10.0], "l_foot": [-0.74, 1.04, 0.0, -4.0]},
            # f48: HIT 3 — DEVASTATING FULL-WHIP WIDE RIGHT HOOK (crisp T-star silhouette in all 3 views!)
            {"u": 0.64, "ease": "linear",
             "body": ([-0.18, -0.54, 0.66], 47.0, -38.0, 20.0), "head": ([0.06, -0.08, 1.0], 0.0),
             "r_hand": [-1.62, 4.30, 2.16], "l_hand": [-2.42, 3.68, -1.14],
             "r_foot": [0.86, -0.46, 0.0, -32.0], "l_foot": [-0.74, 1.04, 0.0, -8.0]},
            # f52: 4f heavy hook hitstop bite
            {"u": 0.69, "ease": "cubic_inout",
             "body": ([-0.19, -0.54, 0.68], 48.0, -40.0, 21.0), "head": ([0.06, -0.08, 1.0], 0.0),
             "r_hand": [-1.68, 4.28, 2.08], "l_hand": [-2.46, 3.70, -1.18],
             "r_foot": [0.86, -0.46, 0.0, -34.0], "l_foot": [-0.74, 1.04, 0.0, -8.0]},
            # f59: weighted follow-through recoil (smooth left arm return avoids R15 elbow pop)
            {"u": 0.79, "ease": "cubic_inout",
             "body": ([-0.08, -0.52, 0.36], 36.0, -24.0, 8.0), "head": ([0.03, -0.06, 1.0], 0.0),
             "r_hand": [-0.62, 3.46, 1.72], "l_hand": [-1.84, 3.42, 0.24],
             "r_foot": [0.86, -0.46, 0.0, -16.0], "l_foot": [-0.74, 0.84, 0.22, -2.0]},
            # f65: bouncy step-back reset
            {"u": 0.89, "ease": "cubic_inout",
             "body": ([-0.02, -0.50, 0.14], 30.0, 14.0, 0.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [1.26, 3.36, 1.12], "l_hand": [-1.52, 3.48, 1.32],
             "r_foot": [0.86, -0.46, 0.0, 16.0], "l_foot": [-0.74, 0.66, 0.24, 6.0]},
            # f74: settle cleanly into bladed orthodox guard
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.36, 0.0], 22.0, 32.0, 2.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [1.86, 3.46, 0.88], "l_hand": [-1.40, 3.62, 1.72],
             "r_foot": [0.86, -0.46, 0.0, 26.0], "l_foot": [-0.74, 0.56, 0.0, 8.0]},
        ],
    },
    "diagonal_kesa": {
        "weapon": {"blade": 4.2, "grip_pitch": 52.0, "spacing": 0.74, "kind": "katana"},
        "two_hand": True,
        "native_timed": True,
        "duration": 0.84,
        "hit_fracs": [0.44],
        "offsets": {"head": 2},
        "arm_stretch": 0.82,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.36, 0.0], 12.0, 24.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.76, 2.88, 1.38], "blade": [-0.15, 0.88, 0.45],
             "r_foot": [0.86, -0.58, 0.0, 24.0], "l_foot": [-0.68, 0.64, 0.0, 4.0]},
            {"u": 0.28, "ease": "quad_in",
             "body": ([0.16, -0.44, -0.26], -16.0, 48.0, 11.0), "head": ([-0.08, 0.10, 1.0], 0.0),
             "r_hand": [1.18, 4.02, 0.42], "blade": [0.24, 0.84, -0.48],
             "r_foot": [0.86, -0.58, 0.0, 28.0], "l_foot": [-0.68, 0.98, 0.42, 2.0]},
            {"u": 0.39, "ease": "linear",
             "body": ([0.02, -0.48, 0.32], 22.0, -8.0, -8.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.98, 3.45, 1.65], "blade": [-0.36, 0.48, 0.80],
             "r_foot": [0.86, -0.58, 0.0, -8.0], "l_foot": [-0.68, 1.24, 0.0, -6.0]},
            {"u": 0.45, "ease": "linear",
             "body": ([-0.10, -0.52, 0.64], 38.0, -40.0, -14.0), "head": ([0.05, -0.06, 1.0], 0.0),
             "r_hand": [-0.68, 2.02, 1.88], "blade": [-0.68, -0.45, 0.58],
             "r_foot": [0.86, -0.58, 0.0, -22.0], "l_foot": [-0.68, 1.24, 0.0, -8.0]},
            {"u": 0.52, "ease": "cubic_out",
             "body": ([-0.11, -0.53, 0.66], 40.0, -43.0, -15.0), "head": ([0.05, -0.07, 1.0], 0.0),
             "r_hand": [-0.74, 1.94, 1.82], "blade": [-0.70, -0.48, 0.53],
             "r_foot": [0.86, -0.58, 0.0, -24.0], "l_foot": [-0.68, 1.24, 0.0, -8.0]},
            {"u": 0.65, "ease": "cubic_inout",
             "body": ([-0.08, -0.44, 0.36], 24.0, -36.0, -10.0), "head": ([0.02, -0.04, 1.0], 0.0),
             "r_hand": [-0.84, 1.84, 1.44], "blade": [-0.76, -0.52, 0.39],
             "r_foot": [0.86, -0.58, 0.0, -16.0], "l_foot": [-0.68, 1.24, 0.0, -4.0]},
            {"u": 0.83, "ease": "cubic_inout",
             "body": ([-0.02, -0.38, 0.12], 14.0, 6.0, -5.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.42, 2.46, 1.38], "blade": [-0.30, 0.52, 0.80],
             "r_foot": [0.86, -0.58, 0.0, 12.0], "l_foot": [-0.68, 0.90, 0.26, 2.0]},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.36, 0.0], 12.0, 24.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.76, 2.88, 1.38], "blade": [-0.15, 0.88, 0.45],
             "r_foot": [0.86, -0.58, 0.0, 24.0], "l_foot": [-0.68, 0.64, 0.0, 4.0]},
        ],
    },
    "horizontal_sweep": {
        "weapon": {"blade": 4.2, "grip_pitch": 50.0, "spacing": 0.74, "kind": "katana"},
        "two_hand": True,
        "native_timed": True,
        "duration": 0.84,
        "hit_fracs": [0.41],
        "offsets": {"head": 2},
        "arm_stretch": 0.82,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.38, 0.0], 12.0, 24.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.78, 2.84, 1.34], "blade": [-0.12, 0.88, 0.45],
             "r_foot": [0.88, -0.58, 0.0, 26.0], "l_foot": [-0.70, 0.66, 0.0, 4.0]},
            {"u": 0.26, "ease": "quad_in",
             "body": ([0.18, -0.48, -0.22], 10.0, 52.0, 12.0), "head": ([-0.08, 0.0, 1.0], 0.0),
             "r_hand": [1.72, 3.08, 0.08], "blade": [0.86, 0.12, -0.49],
             "r_foot": [0.88, -0.58, 0.0, 30.0], "l_foot": [-0.70, 0.98, 0.38, 0.0]},
            {"u": 0.38, "ease": "linear",
             "body": ([0.0, -0.52, 0.42], 28.0, -8.0, -7.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.96, 2.98, 1.88], "blade": [0.12, 0.08, 0.99],
             "r_foot": [0.88, -0.58, 0.0, -10.0], "l_foot": [-0.70, 1.24, 0.0, -6.0]},
            {"u": 0.46, "ease": "linear",
             "body": ([-0.12, -0.52, 0.64], 36.0, -44.0, -12.0), "head": ([0.05, 0.0, 1.0], 0.0),
             "r_hand": [-1.06, 2.86, 1.54], "blade": [-0.92, -0.06, 0.38],
             "r_foot": [0.88, -0.58, 0.0, -24.0], "l_foot": [-0.70, 1.24, 0.0, -8.0]},
            {"u": 0.53, "ease": "cubic_out",
             "body": ([-0.14, -0.52, 0.66], 38.0, -47.0, -13.0), "head": ([0.05, 0.0, 1.0], 0.0),
             "r_hand": [-1.14, 2.80, 1.42], "blade": [-0.94, -0.08, 0.33],
             "r_foot": [0.88, -0.58, 0.0, -26.0], "l_foot": [-0.70, 1.24, 0.0, -8.0]},
            {"u": 0.72, "ease": "cubic_inout",
             "body": ([-0.06, -0.44, 0.28], 18.0, -30.0, -8.0), "head": ([0.02, 0.0, 1.0], 0.0),
             "r_hand": [-0.94, 2.76, 1.08], "blade": [-0.90, -0.10, 0.42],
             "r_foot": [0.88, -0.58, 0.0, -12.0], "l_foot": [-0.70, 0.94, 0.26, 0.0]},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.38, 0.0], 12.0, 24.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.78, 2.84, 1.34], "blade": [-0.12, 0.88, 0.45],
             "r_foot": [0.88, -0.58, 0.0, 26.0], "l_foot": [-0.70, 0.66, 0.0, 4.0]},
        ],
    },
    "rising_slash": {
        "weapon": {"blade": 4.2, "grip_pitch": 52.0, "spacing": 0.74, "kind": "katana"},
        "two_hand": True,
        "native_timed": True,
        "duration": 0.84,
        "hit_fracs": [0.41],
        "offsets": {"head": 2},
        "arm_stretch": 0.82,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.36, 0.0], 12.0, 22.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.74, 2.82, 1.38], "blade": [-0.15, 0.88, 0.45],
             "r_foot": [0.86, -0.58, 0.0, 24.0], "l_foot": [-0.68, 0.64, 0.0, 4.0]},
            {"u": 0.26, "ease": "quad_in",
             "body": ([0.16, -0.56, -0.18], 34.0, 46.0, 14.0), "head": ([-0.06, -0.06, 1.0], 0.0),
             "r_hand": [1.46, 1.66, 0.34], "blade": [0.65, -0.70, -0.28],
             "r_foot": [0.86, -0.58, 0.0, 28.0], "l_foot": [-0.68, 0.96, 0.38, 2.0]},
            {"u": 0.38, "ease": "linear",
             "body": ([0.02, -0.44, 0.56], 26.0, -10.0, -5.0), "head": ([0.0, 0.04, 1.0], 0.0),
             "r_hand": [0.56, 3.18, 1.88], "blade": [-0.15, 0.18, 0.97],
             "r_foot": [0.86, -0.58, 0.0, -10.0], "l_foot": [-0.68, 1.22, 0.0, -6.0]},
            {"u": 0.46, "ease": "linear",
             "body": ([-0.10, -0.44, 1.00], 34.0, -40.0, -14.0), "head": ([0.04, 0.16, 1.0], 0.0),
             "r_hand": [-0.46, 4.38, 1.94], "blade": [-0.55, 0.66, 0.51],
             "r_foot": [0.86, -0.58, 0.0, -22.0], "l_foot": [-0.68, 1.22, 0.0, -8.0]},
            {"u": 0.53, "ease": "cubic_out",
             "body": ([-0.11, -0.44, 1.02], 35.0, -43.0, -15.0), "head": ([0.04, 0.18, 1.0], 0.0),
             "r_hand": [-0.52, 4.44, 1.86], "blade": [-0.58, 0.65, 0.49],
             "r_foot": [0.86, -0.58, 0.0, -24.0], "l_foot": [-0.68, 1.22, 0.0, -8.0]},
            {"u": 0.72, "ease": "cubic_inout",
             "body": ([-0.04, -0.34, 0.24], 6.0, -24.0, -6.0), "head": ([0.0, 0.08, 1.0], 0.0),
             "r_hand": [-0.50, 4.12, 1.24], "blade": [-0.60, 0.64, 0.48],
             "r_foot": [0.86, -0.58, 0.0, -10.0], "l_foot": [-0.68, 0.92, 0.26, 0.0]},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.36, 0.0], 12.0, 22.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.74, 2.82, 1.38], "blade": [-0.15, 0.88, 0.45],
             "r_foot": [0.86, -0.58, 0.0, 24.0], "l_foot": [-0.68, 0.64, 0.0, 4.0]},
        ],
    },
    "thrust_lunge": {
        "weapon": {"blade": 4.2, "grip_pitch": 58.0, "spacing": 0.72, "kind": "katana"},
        "two_hand": True,
        "native_timed": True,
        "duration": 0.78,
        "hit_fracs": [0.43],
        "offsets": {"head": 2},
        "arm_stretch": 0.85,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.36, 0.0], 12.0, 24.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.74, 2.80, 1.36], "blade": [-0.10, 0.42, 0.90],
             "r_foot": [0.88, -0.60, 0.0, 28.0], "l_foot": [-0.68, 0.66, 0.0, 4.0]},
            {"u": 0.26, "ease": "quad_in",
             "body": ([0.16, -0.48, -0.34], 16.0, 48.0, 9.0), "head": ([-0.06, 0.0, 1.0], 0.0),
             "r_hand": [1.18, 2.50, -0.34], "blade": [-0.08, 0.05, 0.99],
             "r_foot": [0.88, -0.60, 0.0, 30.0], "l_foot": [-0.68, 1.04, 0.40, 2.0]},
            {"u": 0.42, "ease": "linear",
             "body": ([0.0, -0.54, 0.76], 40.0, -34.0, -10.0), "head": ([0.02, -0.04, 1.0], 0.0),
             "r_hand": [0.22, 2.54, 2.38], "blade": [-0.04, 0.04, 0.99],
             "r_foot": [0.88, -0.60, 0.0, -20.0], "l_foot": [-0.68, 1.42, 0.0, -6.0]},
            {"u": 0.48, "ease": "cubic_out",
             "body": ([-0.02, -0.55, 0.78], 42.0, -37.0, -10.0), "head": ([0.02, -0.04, 1.0], 0.0),
             "r_hand": [0.20, 2.52, 2.42], "blade": [-0.04, 0.02, 0.99],
             "r_foot": [0.88, -0.60, 0.0, -22.0], "l_foot": [-0.68, 1.42, 0.0, -6.0]},
            {"u": 0.72, "ease": "cubic_inout",
             "body": ([-0.02, -0.44, 0.30], 18.0, -16.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.46, 2.66, 1.58], "blade": [-0.08, 0.24, 0.97],
             "r_foot": [0.88, -0.60, 0.0, 8.0], "l_foot": [-0.68, 1.00, 0.26, 0.0]},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.36, 0.0], 12.0, 24.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.74, 2.80, 1.36], "blade": [-0.10, 0.42, 0.90],
             "r_foot": [0.88, -0.60, 0.0, 28.0], "l_foot": [-0.68, 0.66, 0.0, 4.0]},
        ],
    },
    "parry_counter": {
        "weapon": {"blade": 4.2, "grip_pitch": 48.0, "spacing": 0.74, "kind": "katana"},
        "two_hand": True,
        "native_timed": True,
        "duration": 0.84,
        "hit_fracs": [0.55],
        "offsets": {"head": 2},
        "arm_stretch": 0.82,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.36, 0.0], 12.0, 22.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.72, 2.84, 1.32], "blade": [-0.12, 0.88, 0.45],
             "r_foot": [0.86, -0.56, 0.0, 24.0], "l_foot": [-0.68, 0.64, 0.0, 4.0]},
            {"u": 0.22, "ease": "cubic_out",
             "body": ([-0.10, -0.46, -0.14], 8.0, -26.0, -10.0), "head": ([0.0, 0.04, 1.0], 0.0),
             "r_hand": [-0.36, 4.02, 1.48], "blade": [0.85, 0.42, 0.30],
             "r_foot": [0.86, -0.56, 0.0, -10.0], "l_foot": [-0.68, 0.64, 0.0, -4.0]},
            {"u": 0.38, "ease": "quad_in",
             "body": ([0.14, -0.48, -0.22], -8.0, 44.0, 10.0), "head": ([-0.04, 0.06, 1.0], 0.0),
             "r_hand": [1.32, 3.84, 0.50], "blade": [0.50, 0.82, -0.26],
             "r_foot": [0.86, -0.56, 0.0, 26.0], "l_foot": [-0.68, 0.96, 0.38, 2.0]},
            {"u": 0.54, "ease": "linear",
             "body": ([-0.10, -0.52, 0.64], 36.0, -38.0, -12.0), "head": ([0.04, -0.06, 1.0], 0.0),
             "r_hand": [-0.72, 2.12, 1.82], "blade": [-0.74, -0.44, 0.50],
             "r_foot": [0.86, -0.56, 0.0, -22.0], "l_foot": [-0.68, 1.24, 0.0, -8.0]},
            {"u": 0.60, "ease": "cubic_out",
             "body": ([-0.11, -0.53, 0.66], 38.0, -41.0, -13.0), "head": ([0.04, -0.07, 1.0], 0.0),
             "r_hand": [-0.78, 2.04, 1.76], "blade": [-0.76, -0.46, 0.45],
             "r_foot": [0.86, -0.56, 0.0, -24.0], "l_foot": [-0.68, 1.24, 0.0, -8.0]},
            {"u": 0.78, "ease": "cubic_inout",
             "body": ([-0.04, -0.40, 0.24], 16.0, -22.0, -6.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [-0.72, 2.04, 1.32], "blade": [-0.76, -0.48, 0.43],
             "r_foot": [0.86, -0.56, 0.0, 4.0], "l_foot": [-0.68, 0.90, 0.24, 0.0]},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.36, 0.0], 12.0, 22.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.72, 2.84, 1.32], "blade": [-0.12, 0.88, 0.45],
             "r_foot": [0.86, -0.56, 0.0, 24.0], "l_foot": [-0.68, 0.64, 0.0, 4.0]},
        ],
    },
    "uppercut": {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "striker": "Right Arm",
        "duration": 0.84,
        "hit_fracs": [0.42],
        "offsets": {"arms": 1, "head": 2},
        "arm_stretch": 0.75,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.36, 0.0], 14.0, 24.0, 0.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [1.24, 2.82, 0.96], "l_hand": [-1.06, 3.04, 1.24],
             "r_foot": [0.84, -0.58, 0.0, 26.0], "l_foot": [-0.66, 0.60, 0.0, 6.0]},
            {"u": 0.28, "ease": "quad_in",
             "body": ([0.16, -0.58, -0.14], 32.0, 46.0, 14.0), "head": ([-0.04, -0.05, 1.0], 0.0),
             "r_hand": [1.62, 1.56, -0.26], "l_hand": [-1.24, 2.66, 0.98],
             "r_foot": [0.84, -0.58, 0.0, 30.0], "l_foot": [-0.66, 0.92, 0.28, 2.0]},
            {"u": 0.36, "ease": "linear",
             "body": ([0.0, -0.44, 0.34], 24.0, 2.0, 0.0), "head": ([0.0, 0.02, 1.0], 0.0),
             "r_hand": [1.08, 3.04, 1.66], "l_hand": [-1.32, 2.58, 0.32],
             "r_foot": [0.84, -0.58, 0.0, -8.0], "l_foot": [-0.66, 1.10, 0.0, -4.0]},
            {"u": 0.42, "ease": "linear",
             "body": ([-0.10, -0.42, 0.72], 26.0, -34.0, -15.0), "head": ([0.04, 0.16, 1.0], 0.0),
             "r_hand": [0.46, 4.38, 1.76], "l_hand": [-1.46, 2.38, -0.45],
             "r_foot": [0.84, -0.58, 0.0, -28.0], "l_foot": [-0.66, 1.10, 0.0, -8.0]},
            {"u": 0.48, "ease": "cubic_inout",
             "body": ([-0.11, -0.42, 0.74], 26.0, -37.0, -16.0), "head": ([0.04, 0.18, 1.0], 0.0),
             "r_hand": [0.42, 4.44, 1.72], "l_hand": [-1.48, 2.36, -0.48],
             "r_foot": [0.84, -0.58, 0.0, -30.0], "l_foot": [-0.66, 1.10, 0.0, -8.0]},
            {"u": 0.76, "ease": "cubic_inout",
             "body": ([-0.04, -0.34, 0.24], 12.0, -10.0, -4.0), "head": ([0.0, 0.05, 1.0], 0.0),
             "r_hand": [0.82, 3.74, 1.24], "l_hand": [-1.18, 2.76, 0.62],
             "r_foot": [0.84, -0.58, 0.0, 6.0], "l_foot": [-0.66, 0.84, 0.22, 0.0]},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.36, 0.0], 14.0, 24.0, 0.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [1.24, 2.82, 0.96], "l_hand": [-1.06, 3.04, 1.24],
             "r_foot": [0.84, -0.58, 0.0, 26.0], "l_foot": [-0.66, 0.60, 0.0, 6.0]},
        ],
    },
    "dodge_dash": {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "duration": 0.68,
        "hit_fracs": [],
        "offsets": {"arms": 1, "head": 2},
        "arm_stretch": 0.78,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.34, 0.0], 10.0, 22.0, 0.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [1.34, 2.80, 0.85], "l_hand": [-1.24, 2.95, 1.15],
             "r_foot": [0.84, -0.54, 0.0, 20.0], "l_foot": [-0.68, 0.58, 0.0, -4.0], "root_z": 0.0},
            {"u": 0.30, "ease": "cubic_inout",
             "body": ([-0.22, -0.54, 0.76], 44.0, -42.0, -20.0), "head": ([0.06, -0.04, 1.0], 0.0),
             "r_hand": [1.86, 2.32, -1.06], "l_hand": [-1.42, 3.74, 1.88],
             "r_foot": [0.84, -0.62, 0.56, 10.0], "l_foot": [-0.68, 0.90, 0.42, -12.0], "root_z": 1.4},
            {"u": 0.64, "ease": "cubic_inout",
             "body": ([-0.14, -0.46, 0.28], 26.0, -24.0, -10.0), "head": ([0.02, 0.0, 1.0], 0.0),
             "r_hand": [1.62, 2.52, -0.32], "l_hand": [-1.36, 3.18, 1.32],
             "r_foot": [0.84, -0.54, 0.30, 14.0], "l_foot": [-0.68, 0.72, 0.28, -6.0], "root_z": 2.9},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.34, 0.0], 10.0, 22.0, 0.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [1.34, 2.80, 0.85], "l_hand": [-1.24, 2.95, 1.15],
             "r_foot": [0.84, -0.54, 0.0, 20.0], "l_foot": [-0.68, 0.58, 0.0, -4.0], "root_z": 3.3},
        ],
    },
}
NATIVE_ARCHETYPES["roundhouse_kick"] = NATIVE_ARCHETYPES["spinning_kick"]


def resolve_native_archetype(prompt_or_name: str) -> str:
    low = str(prompt_or_name or "").lower()
    if any(w in low for w in ("kick", "roundhouse")):
        return "spinning_kick"
    if any(w in low for w in ("boxing", "jab", "hook", "combo")):
        return "boxing_combo"
    if any(w in low for w in ("overhead", "cleave", "slam", "smash", "chop")):
        return "overhead_cleave"
    if any(w in low for w in ("sweep", "horizontal", "wide", "spin slash")):
        return "horizontal_sweep"
    if any(w in low for w in ("rising", "upper slash", "kiriage", "upward")):
        return "rising_slash"
    if any(w in low for w in ("thrust", "stab", "lunge", "pierce")):
        return "thrust_lunge"
    if any(w in low for w in ("parry", "counter", "deflect", "block")):
        return "parry_counter"
    if any(w in low for w in ("uppercut", "punch")):
        return "uppercut"
    if any(w in low for w in ("dodge", "dash", "evade", "step")):
        return "dodge_dash"
    return "diagonal_kesa"


def _mirror_key_left_handed(entry: dict[str, Any]) -> dict[str, Any]:
    """Mirror a stage pose_spec key across X for left-handed orthodox-southpaw execution."""
    out = copy.deepcopy(entry)
    out["root"]["pos"][0] = round(-float(out["root"]["pos"][0]), 4)
    out["root"]["turn"] = round(-float(out["root"]["turn"]), 2)
    b = out["body"]
    b["pos"][0] = round(-float(b["pos"][0]), 3)
    b["turn"] = round(-float(b["turn"]), 2)
    b["tilt"] = round(-float(b["tilt"]), 2)
    h = out["head"]
    h["look"][0] = round(-float(h["look"][0]), 4)
    h["tilt"] = round(-float(h["tilt"]), 2)

    def _mirror_arm(arm: Any) -> Any:
        if isinstance(arm, dict):
            a2 = copy.deepcopy(arm)
            if "hand" in a2:
                a2["hand"][0] = round(-float(a2["hand"][0]), 3)
            if "blade" in a2:
                a2["blade"][0] = round(-float(a2["blade"][0]), 4)
            return a2
        return arm

    ra_orig, la_orig = out.get("right_arm"), out.get("left_arm")
    out["right_arm"] = _mirror_arm(la_orig)
    out["left_arm"] = _mirror_arm(ra_orig)

    rf_orig, lf_orig = copy.deepcopy(out["right_foot"]), copy.deepcopy(out["left_foot"])
    rf_orig["at"][0] = round(-float(rf_orig["at"][0]), 3)
    rf_orig["turn"] = round(-float(rf_orig["turn"]), 2)
    lf_orig["at"][0] = round(-float(lf_orig["at"][0]), 3)
    lf_orig["turn"] = round(-float(lf_orig["turn"]), 2)
    out["right_foot"] = lf_orig
    out["left_foot"] = rf_orig
    return out


def _apply_direction_override(
    keys: list[dict[str, Any]],
    arch_key: str,
    direction: str,
) -> None:
    """Apply explicit lateral/backward movement direction on directional travel or evasion moves."""
    dir_low = str(direction or "forward").lower()
    if dir_low not in ("left", "right", "backward"):
        return
    sign_x = -1.0 if dir_low == "left" else (1.0 if dir_low == "right" else 0.0)
    z_list = [float(k["root"]["pos"][2]) for k in keys]
    max_z = max((abs(v) for v in z_list), default=0.0)
    if max_z < 0.05:
        # Synthesize crisp travel profile across active beat if archetype had no root travel
        n = len(keys)
        for idx, k in enumerate(keys):
            frac = math.sin(math.pi * (idx / max(n - 1, 1)))
            if dir_low in ("left", "right"):
                k["root"]["pos"][0] = round(sign_x * 3.1 * (idx / max(n - 1, 1)), 3)
                k["body"]["tilt"] = round(float(k["body"]["tilt"]) + sign_x * 16.0 * frac, 2)
                k["body"]["pos"][0] = round(float(k["body"]["pos"][0]) + sign_x * 0.25 * frac, 3)
            else:
                k["root"]["pos"][2] = round(-2.6 * (idx / max(n - 1, 1)), 3)
                k["body"]["lean"] = round(float(k["body"]["lean"]) - 18.0 * frac, 2)
        return

    for k in keys:
        mag = float(k["root"]["pos"][2])
        if dir_low == "left":
            k["root"]["pos"][0] = round(-mag, 3)
            k["root"]["pos"][2] = 0.0
            k["body"]["tilt"] = round(-abs(float(k["body"]["tilt"]) or 14.0), 2)
            k["body"]["pos"][0] = round(-max(abs(float(k["body"]["pos"][0])), 0.16), 3)
            for fk in ("right_foot", "left_foot"):
                if float(k[fk]["lift"]) > 0.05:
                    k[fk]["at"][0] = round(float(k[fk]["at"][0]) - 0.42, 3)
                    k[fk]["at"][1] = round(float(k[fk]["at"][1]) * 0.35, 3)
        elif dir_low == "right":
            # Build exact mirrored left-dodge kinematics so arms stay well away from gimbal singularities
            k["root"]["pos"][0] = round(mag, 3)
            k["root"]["pos"][2] = 0.0
            k["body"]["tilt"] = round(abs(float(k["body"]["tilt"]) or 14.0), 2)
            k["body"]["pos"][0] = round(max(abs(float(k["body"]["pos"][0])), 0.16), 3)
            k["body"]["turn"] = round(-float(k["body"]["turn"]), 2)
            ra_m = copy.deepcopy(k["left_arm"])
            la_m = copy.deepcopy(k["right_arm"])
            if isinstance(ra_m, dict) and "hand" in ra_m:
                ra_m["hand"][0] = round(-float(ra_m["hand"][0]), 3)
            if isinstance(la_m, dict) and "hand" in la_m:
                la_m["hand"][0] = round(-float(la_m["hand"][0]), 3)
            k["right_arm"], k["left_arm"] = ra_m, la_m
            rf_m = copy.deepcopy(k["left_foot"])
            lf_m = copy.deepcopy(k["right_foot"])
            rf_m["at"][0] = round(-float(rf_m["at"][0]), 3)
            rf_m["turn"] = round(-float(rf_m["turn"]), 2)
            lf_m["at"][0] = round(-float(lf_m["at"][0]), 3)
            lf_m["turn"] = round(-float(lf_m["turn"]), 2)
            if float(rf_m["lift"]) > 0.05:
                rf_m["at"][0] = round(float(rf_m["at"][0]) + 0.42, 3)
                rf_m["at"][1] = round(float(rf_m["at"][1]) * 0.35, 3)
            if float(lf_m["lift"]) > 0.05:
                lf_m["at"][0] = round(float(lf_m["at"][0]) + 0.42, 3)
                lf_m["at"][1] = round(float(lf_m["at"][1]) * 0.35, 3)
            k["right_foot"], k["left_foot"] = rf_m, lf_m
        elif dir_low == "backward":
            k["root"]["pos"][2] = round(-0.85 * mag, 3)
            k["body"]["lean"] = round(-abs(float(k["body"]["lean"])) * 0.45, 2)
            k["body"]["pos"][2] = round(-abs(float(k["body"]["pos"][2])), 3)


def _apply_footwork_override(
    keys: list[dict[str, Any]],
    footwork: str,
    handedness: str = "right",
) -> None:
    """Honor explicit planted ('no_step') or forward-lunge ('step_forward') footwork constraints."""
    fw = str(footwork or "default").lower()
    if fw == "no_step":
        r0_at = list(keys[0]["right_foot"]["at"])
        l0_at = list(keys[0]["left_foot"]["at"])
        for k in keys:
            k["right_foot"]["at"] = list(r0_at)
            k["right_foot"]["lift"] = 0.0
            k["left_foot"]["at"] = list(l0_at)
            k["left_foot"]["lift"] = 0.0
            k["root"]["pos"] = [0.0, 0.0, 0.0]
            k["body"]["pos"][2] = round(float(np.clip(k["body"]["pos"][2], -0.22, 0.28)), 3)
    elif fw == "step_forward":
        lead = "right_foot" if handedness == "left" else "left_foot"
        base_z = float(keys[0][lead]["at"][1])
        mid = len(keys) // 2
        for idx, k in enumerate(keys):
            if 0 < idx < len(keys) - 1:
                step_amt = 0.72 if abs(idx - mid) <= max(1, len(keys) // 4) else 0.38
                k[lead]["at"][1] = round(max(float(k[lead]["at"][1]), base_z + step_amt), 3)
                if idx == 1 or idx == len(keys) - 2:
                    k[lead]["lift"] = round(max(float(k[lead]["lift"]), 0.26), 3)


def _build_single_stage(
    archetype: str,
    *,
    style: str = "aggressive",
    fps: int = 60,
    duration_s: float | None = None,
    weapon: dict[str, Any] | None = None,
    two_hand: bool | None = None,
) -> tuple[str, dict[str, Any], dict[str, Any] | None, bool, list[dict[str, Any]], list[dict[str, Any]]]:
    arch_key = archetype if archetype in NATIVE_ARCHETYPES else resolve_native_archetype(archetype)
    arch = NATIVE_ARCHETYPES[arch_key]
    mod = NATIVE_STYLE_MODIFIERS.get(style, NATIVE_STYLE_MODIFIERS["aggressive"])

    dur = float(duration_s) if duration_s is not None else float(arch["duration"]) * float(mod["tempo"])
    n_end = max(16, int(round(dur * int(fps))))
    w_spec = copy.deepcopy(weapon if weapon is not None else arch.get("weapon"))
    use_two_hand = bool(arch.get("two_hand", False) if two_hand is None else two_hand) and (w_spec is not None)

    yaw_mul = float(mod["yaw_mul"])
    crouch_add = float(mod["crouch_add"])
    spread = float(mod["hand_spread"])

    keys: list[dict[str, Any]] = []
    for kf in arch["frames"]:
        f_idx = int(round(float(kf["u"]) * n_end))
        b_pos, lean, turn, tilt = kf["body"]
        is_end = kf["u"] in (0.0, 1.0)
        b_turn = float(turn) if is_end else float(turn) * yaw_mul
        b_dy = max(-0.56, float(b_pos[1]) - (0.0 if is_end else crouch_add))
        body_entry = {
            "pos": [round(float(b_pos[0]), 3), round(b_dy, 3), round(float(b_pos[2]), 3)],
            "lean": round(float(lean), 2),
            "turn": round(b_turn, 2),
            "tilt": round(float(tilt), 2),
        }

        rh = np.asarray(kf["r_hand"], dtype=float).copy()
        if not is_end:
            rh[0] *= spread

        entry: dict[str, Any] = {
            "f": f_idx,
            "ease": str(kf.get("ease", "bezier")),
            "root": {
                "pos": [float(kf.get("root_x", 0.0)), 0.0, float(kf.get("root_z", 0.0))],
                "turn": float(kf.get("root_turn", 0.0)),
            },
            "body": body_entry,
            "head": {"look": list(kf["head"][0]), "tilt": float(kf["head"][1])},
            "right_arm": {"hand": [round(float(v), 3) for v in rh]},
        }
        if w_spec is not None and "blade" in kf:
            bld = _unit(kf["blade"])
            entry["right_arm"]["blade"] = [round(float(v), 4) for v in bld]

        if use_two_hand:
            entry["left_arm"] = "hilt"
        elif "l_hand" in kf:
            lh = np.asarray(kf["l_hand"], dtype=float).copy()
            if not is_end:
                lh[0] *= spread
            entry["left_arm"] = {"hand": [round(float(v), 3) for v in lh]}
        else:
            entry["left_arm"] = {"hand": [-0.88, 2.95, 0.65]}

        if "r_kick" in kf:
            rk = kf["r_kick"]
            entry["right_foot"] = _kick_foot_from_dir(
                body_entry, rk["dir"], leg_len=float(rk.get("len", 1.92)), turn=float(rk.get("turn", 0.0)), side="Right Leg"
            )
        else:
            rf = kf["r_foot"]
            entry["right_foot"] = {"at": [float(rf[0]), float(rf[1])], "lift": float(rf[2]), "turn": float(rf[3])}

        if "l_kick" in kf:
            lk = kf["l_kick"]
            entry["left_foot"] = _kick_foot_from_dir(
                body_entry, lk["dir"], leg_len=float(lk.get("len", 1.92)), turn=float(lk.get("turn", 0.0)), side="Left Leg"
            )
        else:
            lf = kf["l_foot"]
            entry["left_foot"] = {"at": [float(lf[0]), float(lf[1])], "lift": float(lf[2]), "turn": float(lf[3])}

        keys.append(entry)

    seen_f = -1
    for k in keys:
        if k["f"] <= seen_f:
            k["f"] = seen_f + 1
        seen_f = k["f"]

    events = []
    for hf in arch.get("hit_fracs") or []:
        ev: dict[str, Any] = {"name": "Hit", "f": int(round(float(hf) * keys[-1]["f"]))}
        if arch.get("striker"):
            ev["by"] = arch["striker"]
        elif w_spec is not None:
            ev["by"] = "Blade"
        events.append(ev)

    return arch_key, arch, w_spec, use_two_hand, keys, events


def build_native_pose_spec(
    archetype: str,
    *,
    name: str | None = None,
    style: str = "aggressive",
    fps: int = 60,
    duration_s: float | None = None,
    weapon: dict[str, Any] | None = None,
    two_hand: bool | None = None,
    handedness: str = "right",
    direction: str = "forward",
    footwork: str = "default",
    sequence: list[str] | tuple[str, ...] | None = None,
    strike_limb: str | None = None,
) -> dict[str, Any]:
    """Construct a canonical ``R6_IK.blend`` controller ``pose_spec`` with dynamic Battlegrounds grammar."""
    stages = [str(s) for s in sequence if s] if sequence and len(sequence) >= 2 else [archetype]
    mod = NATIVE_STYLE_MODIFIERS.get(style, NATIVE_STYLE_MODIFIERS["aggressive"])

    all_keys: list[dict[str, Any]] = []
    all_events: list[dict[str, Any]] = []
    first_arch_key = None
    first_arch = None
    w_spec_final = None
    use_two_hand_final = False
    gap_f = max(4, int(round(0.08 * int(fps))))

    for st_i, st_arch in enumerate(stages):
        st_dur = (float(duration_s) / len(stages)) if duration_s is not None else None
        a_key, a_def, w_sp, two_h, st_keys, st_evs = _build_single_stage(
            st_arch, style=style, fps=fps, duration_s=st_dur, weapon=weapon, two_hand=two_hand
        )
        if first_arch_key is None:
            first_arch_key, first_arch, w_spec_final, use_two_hand_final = a_key, a_def, w_sp, two_h
        if st_i == 0:
            all_keys.extend(st_keys)
            all_events.extend(st_evs)
        else:
            # Stitch subsequent stage seamlessly after active peak/recovery of previous stage
            f_off = all_keys[-1]["f"] + gap_f
            # Drop redundant settle frame of prior stage if multi-stage combo flows directly
            if len(all_keys) >= 3:
                all_keys.pop()
                f_off = all_keys[-1]["f"] + gap_f
            for sk in st_keys[1:]:
                sk2 = copy.deepcopy(sk)
                sk2["f"] = int(sk["f"] + f_off)
                all_keys.append(sk2)
            for sev in st_evs:
                ev2 = copy.deepcopy(sev)
                ev2["f"] = int(sev["f"] + f_off)
                all_events.append(ev2)

    assert first_arch_key is not None and first_arch is not None
    keys = all_keys
    events = all_events

    if handedness == "left":
        keys = [_mirror_key_left_handed(k) for k in keys]
        for ev in events:
            if ev.get("by") == "Right Leg":
                ev["by"] = "Left Leg"
            elif ev.get("by") == "Left Leg":
                ev["by"] = "Right Leg"
            elif ev.get("by") == "Right Arm":
                ev["by"] = "Left Arm"
            elif ev.get("by") == "Left Arm":
                ev["by"] = "Right Arm"

    if strike_limb:
        for ev in events:
            ev["by"] = strike_limb

    _apply_direction_override(keys, first_arch_key, direction)
    _apply_footwork_override(keys, footwork, handedness=handedness)

    spec: dict[str, Any] = {
        "schema": 1,
        "name": name or f"{first_arch_key}_native_r6",
        "fps": int(fps),
        "loop": False,
        "priority": "Action",
        "legs": "ik",
        "two_hand": use_two_hand_final,
        "arm_stretch": float(first_arch.get("arm_stretch", 0.80)),
        "offsets": copy.deepcopy(first_arch.get("offsets", {"head": 2})),
        "keys": keys,
        "events": events,
        "source": {
            "kind": "r6_native_synth",
            "archetype": first_arch_key,
            "sequence": stages if len(stages) >= 2 else None,
            "style": style,
            "handedness": handedness,
            "direction": direction,
            "footwork": footwork,
            "native_timed": bool(first_arch.get("native_timed", True)),
            "weight": str(mod["weight"]),
        },
    }
    if w_spec_final is not None:
        spec["sword"] = w_spec_final
    return spec


def _stamp_step_events(clip: dict[str, Any], pose_spec: dict[str, Any]) -> None:
    """Emit FootL / FootR / Swing / ActiveStart / Hitstop* / Smear events on natively timed clips."""
    times = np.asarray(clip["times"], dtype=float)
    fps = float(C.clip_fps(clip))
    rig_name = str(clip.get("rig", "R6"))
    rig_obj = C.load_rig(rig_name)
    n = len(times)

    # Preserve non-auto events + Stamp Hitstop & Smear around Hit(s)
    existing = [dict(e) for e in (clip.get("events") or [])]
    hits = [float(e["t"]) for e in existing if str(e.get("name", "")).lower() in C.HIT_NAMES]
    arcs = CP.build_smear_arcs(clip, rig_obj)
    if arcs:
        clip["smear_arcs"] = arcs

    extra: list[dict[str, Any]] = []
    for ht in hits:
        extra.append({"name": "Swing", "t": round(max(0.0, ht - 4.0 / fps), 4)})
        extra.append({"name": "ActiveStart", "t": round(max(0.0, ht - 1.0 / fps), 4)})
        extra.append({"name": "HitstopStart", "t": round(ht, 4)})
        extra.append({"name": "HitstopEnd", "t": round(min(float(times[-1]), ht + 3.0 / fps), 4)})
        extra.append({"name": "ActiveEnd", "t": round(min(float(times[-1]), ht + 5.0 / fps), 4)})
    if arcs:
        best_arc = max(arcs, key=lambda a: a["peak_speed_studs_s"])
        dur = max(1.0 / fps, best_arc["t_end"] - best_arc["t_start"])
        extra.append({"name": "Smear", "t": best_arc["t_start"], "value": f"Right Arm;{dur:g}"})

    # Detect foot landings from FK sole height transitions (R6/R15 compatible)
    frames = C.world_frames(clip, rig_obj)
    feet_names = ("Left Leg", "Right Leg") if rig_name.upper() == "R6" else ("LeftFoot", "RightFoot")
    ground = C.rest_ground(rig_obj, list(feet_names)) or -3.0
    for leg, ev_name in zip(feet_names, ("FootL", "FootR")):
        if leg not in frames[0]:
            continue
        half_y = float(rig_obj["sizes"].get(leg, [1.0, 2.0, 1.0])[1]) / 2.0
        sole_loc = np.array([0.0, -half_y, 0.0, 1.0], dtype=float)
        sole_y = [float((fr[leg] @ sole_loc)[1]) for fr in frames]
        for i in range(1, n):
            if sole_y[i] <= ground + C.CONTACT and sole_y[i - 1] > ground + C.CONTACT + 0.03:
                extra.append({"name": ev_name, "t": round(float(times[i]), 4)})

    all_evs = existing + extra
    all_evs.sort(key=lambda e: float(e["t"]))
    clip["events"] = all_evs


def clip_to_stepped_blocking(clip: dict[str, Any], key_frames: list[int]) -> dict[str, Any]:
    """Create a stepped blocking version holding each extreme key pose with zero in-betweens."""
    out = copy.deepcopy(clip)
    n = len(out["times"])
    ks = sorted({max(0, min(n - 1, int(k))) for k in key_frames} | {0})
    # Map every frame i to the active held keyframe index
    held_idx = []
    cur = ks[0]
    k_ptr = 0
    for i in range(n):
        while k_ptr + 1 < len(ks) and i >= ks[k_ptr + 1]:
            k_ptr += 1
            cur = ks[k_ptr]
        held_idx.append(cur)

    for jdata in (out.get("joints") or {}).values():
        fr = jdata.get("frames") or []
        if len(fr) == n:
            jdata["frames"] = [list(fr[hi]) for hi in held_idx]
    if isinstance(out.get("root"), list) and len(out["root"]) == n:
        out["root"] = [list(out["root"][hi]) for hi in held_idx]
    sw = out.get("sword")
    if isinstance(sw, dict):
        for tr in ("tip", "grip_path", "edge", "grip_rot"):
            if isinstance(sw.get(tr), list) and len(sw[tr]) == n:
                sw[tr] = [list(sw[tr][hi]) for hi in held_idx]
    out["stepped"] = True
    out["name"] = f"{clip.get('name', 'clip')}_blocking"
    out["source"] = {**(out.get("source") or {}), "kind": "blocking", "key_frames": ks}
    return out


def synthesize_native_r6(
    archetype_or_prompt: str,
    *,
    name: str | None = None,
    style: str = "aggressive",
    fps: int = 60,
    duration_s: float | None = None,
    weapon: dict[str, Any] | None = None,
    two_hand: bool | None = None,
    r6_backend: str = "auto",
    save_blend_path: str | None = None,
    blocking_clip: bool = False,
    root: str = ".",
) -> dict[str, Any]:
    """Synthesize a native R6 Battlegrounds clip directly via ``R6_IK.blend`` (or calibrated CPU fallback)."""
    pose_spec = build_native_pose_spec(
        archetype_or_prompt,
        name=name,
        style=style,
        fps=fps,
        duration_s=duration_s,
        weapon=weapon,
        two_hand=two_hand,
    )
    bl = IK.find_blender() if r6_backend in ("auto", "blender") else None
    blend_exists = os.path.isfile(os.path.join(root, "assets", "rigs", "R6_IK.blend"))
    if r6_backend == "blender" and (bl is None or not blend_exists):
        raise FileNotFoundError("Blender or assets/rigs/R6_IK.blend missing for r6_backend='blender'")

    if bl is not None and blend_exists and r6_backend != "cpu":
        clip = IK.solve_r6_blend(pose_spec, save_blend_path=save_blend_path, root=root, blender_bin=bl)
    else:
        clip = IK.solve_r6_softik_cpu(pose_spec, root=root)

    if pose_spec.get("two_hand"):
        clip["two_hand"] = True
    clip["source"] = {**(clip.get("source") or {}), **pose_spec["source"]}
    _stamp_step_events(clip, pose_spec)

    if blocking_clip:
        kf = [int(round(k["f"])) for k in pose_spec["keys"]]
        clip = clip_to_stepped_blocking(clip, kf)

    return {"pose_spec": pose_spec, "clip": clip}


def infer_beats_from_reference_clip(ref_clip: dict[str, Any]) -> dict[str, Any]:
    """Extract only high-level semantic beats (archetype, duration, weapon) from a reference clip."""
    name_low = str(ref_clip.get("name", "")).lower()
    times = np.asarray(ref_clip.get("times") or [0.0], dtype=float)
    dur = float(times[-1]) if len(times) > 1 else 0.90
    has_sword = isinstance(ref_clip.get("sword"), dict)

    if any(w in name_low for w in ("cleave", "overhead", "slam", "greatsword", "claymore")):
        arch = "overhead_cleave"
    elif any(w in name_low for w in ("kick", "roundhouse")):
        arch = "spinning_kick"
    elif any(w in name_low for w in ("boxing", "jab", "hook", "combo", "punch")):
        arch = "boxing_combo"
    elif any(w in name_low for w in ("sweep", "horizontal")):
        arch = "horizontal_sweep"
    elif any(w in name_low for w in ("rising", "kiriage")):
        arch = "rising_slash"
    elif any(w in name_low for w in ("thrust", "lunge", "stab")):
        arch = "thrust_lunge"
    elif has_sword:
        arch = "overhead_cleave"
    else:
        # Geometric fallback on R15 effector peaks
        joints = ref_clip.get("joints") or {}
        if "RightFoot" in joints or "LeftFoot" in joints:
            r_rig = C.load_rig(ref_clip.get("rig", "R15"))
            frames = C.world_frames(ref_clip, r_rig)
            foot_y_max = max(
                max((float(f[p][1, 3]) for f in frames if p in f), default=-3.0)
                for p in ("RightFoot", "LeftFoot", "Right Leg", "Left Leg")
            )
            torso_y = np.median([float(f.get("LowerTorso", f.get("Torso", np.eye(4)))[1, 3]) for f in frames])
            arch = "spinning_kick" if foot_y_max > torso_y - 0.1 else "boxing_combo"
        else:
            arch = "boxing_combo"

    return {
        "archetype": arch,
        "duration": max(0.60, min(1.45, dur)),
        "style": "heavy" if arch == "overhead_cleave" else "aggressive",
        "weapon": copy.deepcopy(NATIVE_ARCHETYPES[arch].get("weapon")),
    }


def synthesize_from_reference_clip(
    ref_clip: dict[str, Any],
    *,
    name: str | None = None,
    style: str | None = None,
    r6_backend: str = "auto",
    save_blend_path: str | None = None,
    blocking_clip: bool = False,
    root: str = ".",
) -> dict[str, Any]:
    """Translate an R15/SOMA reference clip into native R6 using semantic beats only."""
    beats = infer_beats_from_reference_clip(ref_clip)
    use_style = style or beats["style"]
    out_name = name or f"{ref_clip.get('name', beats['archetype'])}_r6_native"
    res = synthesize_native_r6(
        beats["archetype"],
        name=out_name,
        style=use_style,
        duration_s=beats["duration"],
        weapon=beats["weapon"],
        r6_backend=r6_backend,
        save_blend_path=save_blend_path,
        blocking_clip=blocking_clip,
        root=root,
    )
    res["beats"] = beats
    res["clip"]["source"] = {**(res["clip"].get("source") or {}), "ref_clip": ref_clip.get("name"), "beats": beats}
    return res


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--out" not in args:
        print(__doc__)
        return 2

    def _opt(flag: str, default: str | None = None) -> str | None:
        if flag not in args:
            return default
        idx = args.index(flag)
        if idx + 1 >= len(args):
            raise ValueError(f"missing value after {flag}")
        return args[idx + 1]

    try:
        out_path = _opt("--out")
        arch = _opt("--archetype", "overhead_cleave") or "overhead_cleave"
        ref_path = _opt("--from-ref")
        style_opt = _opt("--style")
        r6_backend = _opt("--r6-backend", "auto") or "auto"
        pose_out = _opt("--pose-out")
        blend_out = _opt("--blend-out")
        blocking_out = _opt("--blocking-out")
        vision_sheet = _opt("--vision-sheet")
    except ValueError:
        print(__doc__)
        return 2
    if not out_path:
        print(__doc__)
        return 2
    if "--cpu" in args:
        r6_backend = "cpu"
    name = os.path.splitext(os.path.basename(out_path))[0].split(".")[0]

    if ref_path:
        ref = C.load_clip(ref_path)
        res = synthesize_from_reference_clip(
            ref, name=name, style=style_opt, r6_backend=r6_backend, save_blend_path=blend_out
        )
    else:
        res = synthesize_native_r6(
            arch, name=name, style=style_opt or "aggressive", r6_backend=r6_backend, save_blend_path=blend_out
        )

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(res["clip"], fh, indent=1)
    if pose_out:
        os.makedirs(os.path.dirname(os.path.abspath(pose_out)), exist_ok=True)
        with open(pose_out, "w", encoding="utf-8") as fh:
            json.dump(res["pose_spec"], fh, indent=1)
    if blocking_out:
        kf = [int(round(k["f"])) for k in res["pose_spec"]["keys"]]
        blk = clip_to_stepped_blocking(res["clip"], kf)
        os.makedirs(os.path.dirname(os.path.abspath(blocking_out)), exist_ok=True)
        with open(blocking_out, "w", encoding="utf-8") as fh:
            json.dump(blk, fh, indent=1)
    if vision_sheet:
        import anim_vision as AV  # noqa: PLC0415

        rep = AV.score_clip(res["clip"])
        AV.render_vision_sheet(res["clip"], rep, vision_sheet)

    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass",
                "out": out_path,
                "archetype": res["pose_spec"]["source"]["archetype"],
                "frames": len(res["clip"]["times"]),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
