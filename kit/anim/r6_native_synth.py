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
import re
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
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
        "hit_fracs": [0.415],
        "offsets": {"head": 2},
        "arm_stretch": 0.24,
        "frames": [
            # f00: low coiled hero greatsword guard (cubic_inout eliminates F0 velocity spike; wide zero-clip feet)
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.38, 0.0], 14.0, 26.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.76, 3.32, 1.12], "blade": [-0.14, 0.86, 0.49],
             "r_foot": [0.88, -0.58, 0.0, 24.0], "l_foot": [-0.72, 0.62, 0.0, 4.0]},
            # f13: deep C-curve anticipation arch & high heavy step lift
            {"u": 0.24, "ease": "cubic_inout",
             "body": ([0.12, -0.42, -0.26], -10.0, 32.0, 8.0), "head": ([-0.06, 0.12, 1.0], 0.0),
             "r_hand": [0.98, 5.04, -0.52], "blade": [0.06, 0.76, -0.65],
             "r_foot": [0.88, -0.58, 0.0, 26.0], "l_foot": [-0.72, 0.96, 0.52, 2.0]},
            # f17: peak overhead coil hold before explosive whip
            {"u": 0.30, "ease": "sine_inout",
             "body": ([0.14, -0.44, -0.32], -6.0, 34.0, 9.0), "head": ([-0.06, 0.14, 1.0], 0.0),
             "r_hand": [1.02, 5.10, -0.82], "blade": [0.08, 0.62, -0.78],
             "r_foot": [0.88, -0.58, 0.0, 28.0], "l_foot": [-0.72, 1.22, 0.56, 0.0]},
            # f21: breakdown — wide lunge foot SLAMS planted before hit + blade overhead
            {"u": 0.36, "ease": "linear",
             "body": ([0.04, -0.47, 0.12], 5.0, 8.0, -2.0), "head": ([0.0, 0.04, 1.0], 0.0),
             "r_hand": [0.44, 4.02, 1.02], "blade": [-0.02, 0.99, 0.04],
             "r_foot": [0.88, -0.58, 0.0, -8.0], "l_foot": [-0.72, 1.38, 0.0, -6.0]},
            # f24: EXPLOSIVE SLAM IMPACT — deep anime lunge + >3.2st hand sweep + wide clear stance
            {"u": 0.42, "ease": "linear",
             "body": ([-0.08, -0.52, 0.52], 22.0, -30.0, -10.0), "head": ([0.05, -0.08, 1.0], 0.0),
             "r_hand": [-0.32, 1.56, 2.16], "blade": [-0.14, -0.48, 0.86],
             "r_foot": [0.88, -0.58, 0.0, -24.0], "l_foot": [-0.72, 1.38, 0.0, -10.0]},
            # f29: 3-frame hitstop micro-drift (heavy greatsword bites into floor)
            {"u": 0.49, "ease": "cubic_out",
             "body": ([-0.09, -0.54, 0.54], 23.0, -32.0, -10.0), "head": ([0.05, -0.09, 1.0], 0.0),
             "r_hand": [-0.38, 1.42, 2.14], "blade": [-0.16, -0.56, 0.81],
             "r_foot": [0.88, -0.58, 0.0, -26.0], "l_foot": [-0.72, 1.38, 0.0, -10.0]},
            # f35: deep overshoot follow-through across left hip (clear silhouette extension)
            {"u": 0.59, "ease": "cubic_inout",
             "body": ([-0.10, -0.50, 0.46], 14.0, -36.0, -10.0), "head": ([0.04, -0.09, 1.0], 0.0),
             "r_hand": [-0.92, 0.96, 1.46], "blade": [-0.24, -0.66, 0.71],
             "r_foot": [0.88, -0.58, 0.0, -26.0], "l_foot": [-0.72, 1.38, 0.0, -10.0]},
            # f46: weighted drag recovery step back
            {"u": 0.79, "ease": "cubic_inout",
             "body": ([-0.02, -0.42, 0.20], 18.0, -6.0, -5.0), "head": ([0.0, -0.02, 1.0], 0.0),
             "r_hand": [0.52, 2.38, 1.44], "blade": [-0.18, 0.38, 0.91],
             "r_foot": [0.88, -0.58, 0.0, 10.0], "l_foot": [-0.72, 0.98, 0.36, 0.0]},
            # f58: settle cleanly into starting hero guard
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.38, 0.0], 14.0, 26.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.76, 3.32, 1.12], "blade": [-0.14, 0.86, 0.49],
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
        "arm_stretch": 0.24,
        "frames": [
            # f00: athletic bladed martial-arts stance — arms tucked forward in tight guard (zero chicken-wing splay)
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.22, -0.36, -0.10], 12.0, 22.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.78, 3.08, 1.38], "l_hand": [-0.74, 3.32, 1.48],
             "r_foot": [1.06, -0.68, 0.0, 26.0], "l_foot": [0.0, 0.0, 0.0, 8.0], "root_turn": 0.0},
            # f12: smooth shift onto pivot leg & continuous accelerating spin (arms pulled tight across torso)
            {"u": 0.20, "ease": "linear",
             "body": ([-0.22, -0.44, 0.04], 4.0, -12.0, -20.0), "head": ([0.24, 0.04, 0.97], 0.0),
             "r_hand": [0.82, 3.06, 1.04], "l_hand": [-0.80, 3.20, 1.24],
             "r_kick": {"dir": [0.76, 0.06, -0.38], "len": 1.76, "turn": 28.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -96.0},
            # f19: tight mid-spin chamber accelerating seamlessly into forward-facing roundhouse whip
            {"u": 0.31, "ease": "quad_in",
             "body": ([-0.50, -0.42, -0.06], -16.0, -22.0, -38.0), "head": ([0.45, 0.08, 0.89], 0.0),
             "r_hand": [0.84, 3.12, 0.88], "l_hand": [-0.82, 2.86, 1.12],
             "r_kick": {"dir": [0.64, 0.42, 0.64], "len": 1.74, "turn": -12.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -212.0},
            # f25: EXPLOSIVE HEAD-HEIGHT ROUNDHOUSE APEX (-318 deg -> sagittal high-back / low-fwd sweep, open concavity!)
            {"u": 0.42, "ease": "linear",
             "body": ([-0.86, -0.46, -0.26], -32.0, -26.0, -56.0), "head": ([0.0, 0.16, 1.0], 0.0),
             "r_hand": [1.46, 4.18, -1.36], "l_hand": [-1.26, 1.72, 1.18],
             "r_kick": {"dir": [0.34, 0.59, 0.73], "len": 1.96, "turn": -82.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -318.0},
            # f29: 3-frame hitstop apex extension hold
            {"u": 0.48, "ease": "cubic_out",
             "body": ([-0.88, -0.46, -0.28], -34.0, -28.0, -57.0), "head": ([0.0, 0.16, 1.0], 0.0),
             "r_hand": [1.48, 4.22, -1.40], "l_hand": [-1.28, 1.68, 1.22],
             "r_kick": {"dir": [0.32, 0.60, 0.73], "len": 1.96, "turn": -86.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -326.0},
            # f36: snap re-chamber completing full 360-deg spin
            {"u": 0.60, "ease": "cubic_inout",
             "body": ([-0.24, -0.42, 0.14], 8.0, -12.0, -18.0), "head": ([0.0, 0.04, 1.0], 0.0),
             "r_hand": [0.84, 3.04, 1.12], "l_hand": [-0.82, 3.20, 1.28],
             "r_kick": {"dir": [0.58, 0.18, 0.79], "len": 1.68, "turn": -20.0},
             "l_foot": [0.0, 0.0, 0.0, 0.0], "root_turn": -354.0},
            # f44: heavy athletic landing dip (full 360 completion, zero-slide pivot foot)
            {"u": 0.73, "ease": "cubic_inout",
             "body": ([0.24, -0.50, 0.28], 24.0, 12.0, 4.0), "head": ([0.0, -0.04, 1.0], 0.0),
             "r_hand": [0.82, 2.94, 1.34], "l_hand": [-0.76, 3.14, 1.46],
             "r_foot": [1.06, 0.64, 0.0, 14.0], "l_foot": [0.0, 0.0, 0.0, 6.0], "root_turn": -360.0},
            # f52: lifting reset step back into guard
            {"u": 0.87, "ease": "cubic_inout",
             "body": ([0.22, -0.40, 0.06], 16.0, 18.0, -2.0), "head": ([0.0, -0.02, 1.0], 0.0),
             "r_hand": [0.78, 3.04, 1.38], "l_hand": [-0.74, 3.26, 1.48],
             "r_foot": [1.06, -0.04, 0.28, 22.0], "l_foot": [0.0, 0.0, 0.0, 8.0], "root_turn": -360.0},
            # f60: clean settle into martial-arts guard
            {"u": 1.00, "ease": "bezier",
             "body": ([0.22, -0.36, -0.10], 12.0, 22.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.78, 3.08, 1.38], "l_hand": [-0.74, 3.32, 1.48],
             "r_foot": [1.06, -0.68, 0.0, 26.0], "l_foot": [0.0, 0.0, 0.0, 8.0], "root_turn": -360.0},
        ],
    },
    "boxing_combo": {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "striker": "Right Arm",
        "duration": 1.26,
        "hit_fracs": [0.203, 0.43, 0.65],
        "offsets": {"arms": 1, "head": 2},
        "expressive": True,
        "arm_slide_min": -0.35,
        "arm_stretch": 0.62,
        "frames": [
            # f00: tight crouched orthodox boxing guard (fists forward of chin/chest, ZERO lateral wing splay)
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.38, 0.0], 18.0, 32.0, 2.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [0.92, 3.06, 1.38], "l_hand": [-0.86, 3.16, 1.72],
             "r_foot": [0.86, -0.46, 0.0, 26.0], "l_foot": [-0.74, 0.56, 0.0, 8.0]},
            # f08: slip-back anticipation + step-in lift (lead left glove stays forward of rotated shoulder!)
            {"u": 0.11, "ease": "quad_in",
             "body": ([0.14, -0.52, -0.04], -10.0, 42.0, -12.0), "head": ([-0.02, 0.04, 1.0], 0.0),
             "r_hand": [1.08, 3.08, 0.92], "l_hand": [-0.24, 3.04, 1.86],
             "r_foot": [0.86, -0.46, 0.0, 28.0], "l_foot": [-0.74, 0.84, 0.24, 4.0]},
            # f14: HIT 1 — crisp forward LEFT JAB (right fist stays clear of leaning head!)
            {"u": 0.19, "ease": "linear",
             "body": ([-0.12, -0.52, 0.54], 38.0, -28.0, 10.0), "head": ([0.04, -0.08, 1.0], 0.0),
             "r_hand": [1.26, 3.04, 0.96], "l_hand": [-0.38, 3.50, 2.54],
             "r_foot": [0.86, -0.46, 0.0, 14.0], "l_foot": [-0.74, 1.04, 0.0, 0.0]},
            # f17: 2f jab sting hold
            {"u": 0.23, "ease": "cubic_inout",
             "body": ([-0.13, -0.53, 0.56], 39.0, -30.0, 11.0), "head": ([0.04, -0.08, 1.0], 0.0),
             "r_hand": [1.26, 3.04, 0.94], "l_hand": [-0.36, 3.52, 2.56],
             "r_foot": [0.86, -0.46, 0.0, 14.0], "l_foot": [-0.74, 1.04, 0.0, 0.0]},
            # f25: deep coil back for right cross (peek-a-boo left hand avoids R15 elbow snap)
            {"u": 0.35, "ease": "quad_in",
             "body": ([0.18, -0.52, 0.02], -12.0, 48.0, -14.0), "head": ([-0.04, 0.04, 1.0], 0.0),
             "r_hand": [1.24, 3.10, 0.34], "l_hand": [-0.88, 3.32, 1.74],
             "r_foot": [0.86, -0.46, 0.0, 28.0], "l_foot": [-0.74, 1.04, 0.0, 2.0]},
            # f31: HIT 2 — explosive RIGHT CROSS driving straight through torso line
            {"u": 0.42, "ease": "linear",
             "body": ([-0.14, -0.54, 0.62], 42.0, -40.0, 16.0), "head": ([0.06, -0.08, 1.0], 0.0),
             "r_hand": [0.22, 3.56, 2.74], "l_hand": [-1.16, 2.98, 1.38],
             "r_foot": [0.86, -0.46, 0.0, -18.0], "l_foot": [-0.74, 1.04, 0.0, -6.0]},
            # f34: 2f cross impact hold
            {"u": 0.45, "ease": "cubic_inout",
             "body": ([-0.15, -0.54, 0.64], 43.0, -42.0, 17.0), "head": ([0.06, -0.08, 1.0], 0.0),
             "r_hand": [0.20, 3.58, 2.78], "l_hand": [-1.18, 2.98, 1.34],
             "r_foot": [0.86, -0.46, 0.0, -20.0], "l_foot": [-0.74, 1.04, 0.0, -6.0]},
            # f41: coil right shoulder back wide for clean whipping hook (lead hand protects front chin!)
            {"u": 0.54, "ease": "quad_in",
             "body": ([0.18, -0.52, 0.04], -10.0, 56.0, -14.0), "head": ([-0.04, 0.04, 1.0], 0.0),
             "r_hand": [1.34, 3.00, 0.68], "l_hand": [-0.86, 3.12, 1.72],
             "r_foot": [0.86, -0.46, 0.0, 28.0], "l_foot": [-0.74, 1.04, 0.0, 2.0]},
            # f44: wide hook sweep passing forward outside line
            {"u": 0.59, "ease": "linear",
             "body": ([0.02, -0.52, 0.36], 24.0, 4.0, 6.0), "head": ([0.02, -0.06, 1.0], 0.0),
             "r_hand": [1.18, 3.46, 2.12], "l_hand": [-1.14, 2.98, 1.44],
             "r_foot": [0.86, -0.46, 0.0, -10.0], "l_foot": [-0.74, 1.04, 0.0, -4.0]},
            # f48: HIT 3 — FULL-WHIP RIGHT HOOK across target (strictly attached to shoulder!)
            {"u": 0.64, "ease": "linear",
             "body": ([-0.16, -0.54, 0.64], 42.0, -52.0, 18.0), "head": ([0.06, -0.08, 1.0], 0.0),
             "r_hand": [-0.88, 3.54, 2.26], "l_hand": [-1.22, 2.88, 1.38],
             "r_foot": [0.86, -0.46, 0.0, -32.0], "l_foot": [-0.74, 1.04, 0.0, -8.0]},
            # f52: 4f hook follow-through hold
            {"u": 0.69, "ease": "cubic_inout",
             "body": ([-0.17, -0.54, 0.66], 43.0, -54.0, 19.0), "head": ([0.06, -0.08, 1.0], 0.0),
             "r_hand": [-0.94, 3.52, 2.20], "l_hand": [-1.22, 2.88, 1.36],
             "r_foot": [0.86, -0.46, 0.0, -34.0], "l_foot": [-0.74, 1.04, 0.0, -8.0]},
            # f59: weighted recoil (keep crouch low for stance solidity)
            {"u": 0.79, "ease": "cubic_inout",
             "body": ([-0.06, -0.52, 0.32], 32.0, -24.0, 8.0), "head": ([0.03, -0.06, 1.0], 0.0),
             "r_hand": [-0.18, 3.18, 1.62], "l_hand": [-1.12, 2.96, 1.48],
             "r_foot": [0.86, -0.46, 0.0, -16.0], "l_foot": [-0.74, 0.84, 0.22, -2.0]},
            # f65: step-back guard reset
            {"u": 0.89, "ease": "cubic_inout",
             "body": ([-0.02, -0.50, 0.12], 24.0, 14.0, 0.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [0.76, 3.06, 1.38], "l_hand": [-0.92, 3.16, 1.48],
             "r_foot": [0.86, -0.46, 0.0, 16.0], "l_foot": [-0.74, 0.66, 0.24, 6.0]},
            # f74: settle cleanly into tight orthodox guard
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.38, 0.0], 18.0, 32.0, 2.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [0.92, 3.06, 1.38], "l_hand": [-0.86, 3.16, 1.72],
             "r_foot": [0.86, -0.46, 0.0, 26.0], "l_foot": [-0.74, 0.56, 0.0, 8.0]},
        ],
    },
    "muay_thai_combo": {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "preserve_exact_body": True,
        "striker": "Right Arm",
        "hit_strikers": ["Left Arm", "Right Arm", "Left Arm"],
        "duration": 1.22,
        "hit_fracs": [0.21, 0.44, 0.72],
        "offsets": {"arms": 1, "head": 2},
        "expressive": True,
        "arm_slide_min": -0.18,
        "arm_stretch": 0.60,
        "sharp_spacing": True,
        "frames": [
            # f00: tall Nak Muai long guard (upright athletic posture, hands cleanly forward of chest OBB, A-frame stance)
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.20, 0.0], 8.0, 26.0, 2.0), "head": ([0.0, -0.04, 1.0], -2.0),
             "r_hand": [1.14, 3.24, 1.56], "l_hand": [-0.94, 3.44, 1.98],
             "r_slide": [0.0, -0.06, 0.24], "l_slide": [0.0, -0.08, 0.28],
             "r_roll": -8.0, "l_roll": 10.0,
             "r_foot": [0.84, -0.54, 0.0, 24.0], "l_foot": [-0.72, 0.68, 0.0, -4.0]},
            # f08: calm Nak Muai lead-foot march anticipation (chambered lead hand -> explosive jab!)
            {"u": 0.11, "ease": "quad_in",
             "body": ([0.06, -0.26, -0.02], 2.0, 36.0, -4.0), "head": ([-0.02, 0.0, 1.0], -3.0),
             "r_hand": [1.26, 3.20, 1.38], "l_hand": [-0.98, 3.22, 1.24],
             "r_slide": [0.0, -0.06, 0.22], "l_slide": [0.0, -0.06, 0.14],
             "r_roll": -10.0, "l_roll": 12.0,
             "r_foot": [0.84, -0.54, 0.0, 26.0], "l_foot": [-0.72, 0.86, 0.20, -4.0]},
            # f14: HIT 1 — razor-sharp LEAD JAB (Left Arm) with calibrated ~0.60 st -Z/-Y thrust slide
            {"u": 0.19, "ease": "linear",
             "body": ([-0.10, -0.28, 0.42], 28.0, -32.0, 10.0), "head": ([0.04, -0.06, 1.0], 2.0),
             "r_hand": [1.34, 3.06, 1.72], "l_hand": [-0.14, 3.54, 2.68],
             "r_slide": [0.02, -0.06, 0.22], "l_slide": [0.0, -0.16, 0.36],
             "r_roll": -10.0, "l_roll": -14.0,
             "r_foot": [0.84, -0.54, 0.0, 14.0], "l_foot": [-0.74, 1.04, 0.0, -6.0]},
            # f18: 5f crisp jab sting hold
            {"u": 0.25, "ease": "sine_inout",
             "body": ([-0.10, -0.28, 0.42], 28.0, -32.0, 10.0), "head": ([0.04, -0.06, 1.0], 2.0),
             "r_hand": [1.34, 3.06, 1.72], "l_hand": [-0.14, 3.54, 2.68],
             "r_slide": [0.02, -0.06, 0.22], "l_slide": [0.0, -0.16, 0.36],
             "r_roll": -10.0, "l_roll": -14.0,
             "r_foot": [0.84, -0.54, 0.0, 14.0], "l_foot": [-0.74, 1.04, 0.0, -6.0]},
            # f27: smooth deep Nak Muai hip coil for heavy rear cross (lead hand holds left-side high guard clear of chest OBB)
            {"u": 0.37, "ease": "quad_in",
             "body": ([0.14, -0.32, 0.02], -12.0, 52.0, -14.0), "head": ([-0.04, 0.04, 1.0], -4.0),
             "r_hand": [1.38, 2.96, 0.80], "l_hand": [-1.26, 3.24, 1.76],
             "r_slide": [0.02, -0.06, 0.14], "l_slide": [-0.04, -0.04, 0.08],
             "r_roll": -6.0, "l_roll": 12.0,
             "r_foot": [0.84, -0.54, 0.0, 28.0], "l_foot": [-0.74, 1.04, 0.0, -2.0]},
            # f32: HIT 2 — explosive HEAVY REAR CROSS (Right Arm) driving straight down centerline (~0.60 st thrust)
            {"u": 0.43, "ease": "linear",
             "body": ([-0.12, -0.34, 0.56], 36.0, -48.0, 16.0), "head": ([0.06, -0.08, 1.0], 4.0),
             "r_hand": [0.16, 3.50, 2.82], "l_hand": [-1.52, 3.12, 2.06],
             "r_slide": [0.0, -0.16, 0.38], "l_slide": [-0.06, -0.06, 0.24],
             "r_roll": 16.0, "l_roll": 10.0,
             "r_foot": [0.84, -0.54, 0.0, -24.0], "l_foot": [-0.74, 1.04, 0.0, -8.0]},
            # f37: 5f heavy cross impact hold
            {"u": 0.50, "ease": "cubic_inout",
             "body": ([-0.12, -0.34, 0.56], 36.0, -48.0, 16.0), "head": ([0.06, -0.08, 1.0], 4.0),
             "r_hand": [0.16, 3.50, 2.82], "l_hand": [-1.52, 3.12, 2.06],
             "r_slide": [0.0, -0.16, 0.38], "l_slide": [-0.06, -0.06, 0.24],
             "r_roll": 16.0, "l_roll": 10.0,
             "r_foot": [0.84, -0.54, 0.0, -24.0], "l_foot": [-0.74, 1.04, 0.0, -8.0]},
            # f44: load weight onto lead hip to cock explosive lead power hook (right hand clear forward of chest)
            {"u": 0.59, "ease": "sine_in",
             "body": ([-0.12, -0.32, 0.24], 10.0, -42.0, 10.0), "head": ([0.04, -0.02, 1.0], 3.0),
             "r_hand": [1.14, 3.16, 1.92], "l_hand": [-1.26, 3.30, 1.58],
             "r_slide": [0.02, -0.06, 0.24], "l_slide": [0.0, -0.08, 0.26],
             "r_roll": -8.0, "l_roll": 12.0,
             "r_foot": [0.84, -0.54, 0.0, -14.0], "l_foot": [-0.74, 1.04, 0.0, -12.0]},
            # f48: mid-hook sweeping arc accelerating sharply into impact at f52
            {"u": 0.64, "ease": "quad_in",
             "body": ([0.02, -0.30, 0.44], 22.0, 8.0, -4.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [1.32, 3.18, 1.80], "l_hand": [-0.68, 3.52, 2.50],
             "r_slide": [0.02, -0.06, 0.24], "l_slide": [0.0, -0.14, 0.34],
             "r_roll": -10.0, "l_roll": -6.0,
             "r_foot": [0.84, -0.54, 0.0, 8.0], "l_foot": [-0.74, 1.04, 0.0, 6.0]},
            # f52: HIT 3 — EXPLOSIVE LEAD POWER HOOK (Left Arm) whipping across centerline (~0.60 st thrust)
            {"u": 0.70, "ease": "linear",
             "body": ([0.14, -0.34, 0.52], 32.0, 56.0, -16.0), "head": ([-0.06, -0.08, 1.0], -4.0),
             "r_hand": [1.40, 3.08, 1.82], "l_hand": [0.76, 3.50, 2.54],
             "r_slide": [0.02, -0.06, 0.22], "l_slide": [0.04, -0.16, 0.36],
             "r_roll": -10.0, "l_roll": -20.0,
             "r_foot": [0.84, -0.54, 0.0, 28.0], "l_foot": [-0.74, 1.04, 0.0, 22.0]},
            # f58: 6f power hook follow-through hold
            {"u": 0.78, "ease": "cubic_inout",
             "body": ([0.14, -0.34, 0.52], 32.0, 56.0, -16.0), "head": ([-0.06, -0.08, 1.0], -4.0),
             "r_hand": [1.40, 3.08, 1.82], "l_hand": [0.76, 3.50, 2.54],
             "r_slide": [0.02, -0.06, 0.22], "l_slide": [0.04, -0.16, 0.36],
             "r_roll": -10.0, "l_roll": -20.0,
             "r_foot": [0.84, -0.54, 0.0, 28.0], "l_foot": [-0.74, 1.04, 0.0, 22.0]},
            # f66: athletic Nak Muai recoil + light lead-foot step-back
            {"u": 0.89, "ease": "cubic_out",
             "body": ([0.04, -0.28, 0.16], 14.0, 38.0, -2.0), "head": ([-0.02, -0.04, 1.0], -2.0),
             "r_hand": [1.22, 3.22, 1.50], "l_hand": [-0.46, 3.40, 1.82],
             "r_slide": [0.0, -0.06, 0.24], "l_slide": [0.0, -0.08, 0.26],
             "r_roll": -8.0, "l_roll": 8.0,
             "r_foot": [0.84, -0.54, 0.0, 26.0], "l_foot": [-0.72, 0.82, 0.18, 2.0]},
            # f74: crisp settle back into tall Nak Muai guard
            {"u": 1.00, "ease": "quart_inout",
             "body": ([0.0, -0.20, 0.0], 8.0, 26.0, 2.0), "head": ([0.0, -0.04, 1.0], -2.0),
             "r_hand": [1.14, 3.24, 1.56], "l_hand": [-0.94, 3.44, 1.98],
             "r_slide": [0.0, -0.06, 0.24], "l_slide": [0.0, -0.08, 0.28],
             "r_roll": -8.0, "l_roll": 10.0,
             "r_foot": [0.84, -0.54, 0.0, 24.0], "l_foot": [-0.72, 0.68, 0.0, -4.0]},
        ],
    },
    "diagonal_kesa": {
        "weapon": {"blade": 4.2, "grip_pitch": 52.0, "spacing": 0.72, "kind": "katana"},
        "two_hand": True,
        "native_timed": True,
        "duration": 0.88,
        "hit_fracs": [0.45],
        "offsets": {"head": 3},
        "arm_stretch": 0.34,
        "frames": [
            # Vault-calibrated chudan stance: crouched drop (-0.42), staggered 1.26 st split
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.42, 0.0], 14.0, 26.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.76, 2.86, 1.44], "blade": [-0.15, 0.88, 0.45],
             "r_foot": [0.84, -0.54, 0.0, 24.0], "l_foot": [-0.72, 0.72, 0.0, 4.0]},
            # Patient deep coil: lead foot lifts wide (-0.78) on 0.36 st arc while rear stays planted
            {"u": 0.25, "ease": "sine_inout",
             "body": ([0.16, -0.52, -0.26], -14.0, 38.0, 9.0), "head": ([-0.06, 0.08, 1.0], 0.0),
             "r_hand": [1.48, 4.92, -0.68], "blade": [0.16, 0.80, -0.58],
             "r_foot": [0.84, -0.54, 0.0, 28.0], "l_foot": [-0.78, 1.04, 0.36, 2.0]},
            # Launch: hips lead 2f ahead of blade as lead foot drives down into 1.78 st lunge
            {"u": 0.335, "ease": "quad_in",
             "body": ([0.10, -0.56, 0.08], 6.0, 22.0, 3.0), "head": ([-0.04, 0.04, 1.0], 0.0),
             "r_hand": [1.22, 4.08, 0.96], "blade": [0.18, 0.95, 0.24],
             "r_foot": [0.84, -0.54, 0.0, 12.0], "l_foot": [-0.74, 1.24, 0.0, -2.0]},
            # Whip cut: explosive diagonal plane across front
            {"u": 0.405, "ease": "linear",
             "body": ([-0.02, -0.58, 0.48], 22.0, -14.0, -8.0), "head": ([0.03, -0.03, 1.0], 0.0),
             "r_hand": [0.28, 2.86, 2.06], "blade": [-0.46, 0.18, 0.87],
             "r_foot": [0.84, -0.54, 0.0, -10.0], "l_foot": [-0.74, 1.24, 0.0, -6.0]},
            # HIT: full torso commitment, rear foot pivots 69% of hip yaw, forward hilt clearance
            {"u": 0.45, "ease": "linear",
             "body": ([-0.09, -0.62, 0.72], 30.0, -34.0, -11.0), "head": ([0.06, -0.06, 1.0], 0.0),
             "r_hand": [-0.94, 1.38, 2.14], "blade": [-0.68, -0.45, 0.58],
             "r_foot": [0.84, -0.54, 0.0, -24.0], "l_foot": [-0.74, 1.24, 0.0, -8.0]},
            # Moving zanshin hold (+0.6 st forward hilt clearance, never clips chest)
            {"u": 0.54, "ease": "cubic_out",
             "body": ([-0.10, -0.62, 0.74], 31.0, -36.0, -11.0), "head": ([0.06, -0.06, 1.0], 0.0),
             "r_hand": [-1.02, 1.32, 2.08], "blade": [-0.70, -0.48, 0.53],
             "r_foot": [0.84, -0.54, 0.0, -26.0], "l_foot": [-0.74, 1.24, 0.0, -8.0]},
            # Single-foot rear follow-up gather step (lead stays planted while rear slides forward)
            {"u": 0.68, "ease": "cubic_inout",
             "body": ([-0.05, -0.50, 0.34], 16.0, -22.0, -7.0), "head": ([0.02, -0.03, 1.0], 0.0),
             "r_hand": [-0.88, 1.56, 1.88], "blade": [-0.70, -0.42, 0.58],
             "r_foot": [0.86, -0.34, 0.20, -12.0], "l_foot": [-0.74, 1.24, 0.0, -4.0]},
            # Rear plants -> lead steps smoothly back to chudan (one foot at a time!)
            {"u": 0.84, "ease": "cubic_inout",
             "body": ([-0.02, -0.44, 0.14], 14.0, 8.0, -5.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.42, 2.50, 1.48], "blade": [-0.30, 0.52, 0.80],
             "r_foot": [0.84, -0.54, 0.0, 14.0], "l_foot": [-0.74, 0.94, 0.24, 2.0]},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.42, 0.0], 14.0, 26.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.76, 2.86, 1.44], "blade": [-0.15, 0.88, 0.45],
             "r_foot": [0.84, -0.54, 0.0, 24.0], "l_foot": [-0.72, 0.72, 0.0, 4.0]},
        ],
    },
    "horizontal_sweep": {
        "weapon": {"blade": 4.2, "grip_pitch": 50.0, "spacing": 0.72, "kind": "katana"},
        "two_hand": True,
        "native_timed": True,
        "duration": 0.88,
        "hit_fracs": [0.445],
        "offsets": {"head": 3},
        "arm_stretch": 0.44,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.44, 0.0], 14.0, 26.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.78, 2.84, 1.40], "blade": [-0.12, 0.88, 0.45],
             "r_foot": [0.88, -0.62, 0.0, 26.0], "l_foot": [-0.72, 0.72, 0.0, 4.0]},
            {"u": 0.24, "ease": "sine_inout",
             "body": ([0.16, -0.54, -0.24], -12.0, 18.0, 9.0), "head": ([-0.05, 0.02, 1.0], 0.0),
             "r_hand": [2.04, 3.56, 0.58], "blade": [0.76, 0.22, -0.61],
             "r_foot": [0.88, -0.62, 0.0, 30.0], "l_foot": [-0.78, 1.04, 0.38, 0.0]},
            {"u": 0.33, "ease": "quad_in",
             "body": ([0.10, -0.58, 0.14], 14.0, 6.0, 4.0), "head": ([-0.03, 0.0, 1.0], 0.0),
             "r_hand": [1.26, 3.06, 1.70], "blade": [0.82, 0.16, 0.55],
             "r_foot": [0.88, -0.62, 0.0, 12.0], "l_foot": [-0.74, 1.32, 0.0, -2.0]},
            {"u": 0.405, "ease": "linear",
             "body": ([0.0, -0.62, 0.52], 26.0, -8.0, -5.0), "head": ([0.0, -0.03, 1.0], 0.0),
             "r_hand": [0.22, 2.94, 2.58], "blade": [-0.22, 0.04, 0.97],
             "r_foot": [0.88, -0.62, 0.0, -14.0], "l_foot": [-0.74, 1.32, 0.0, -6.0]},
            {"u": 0.46, "ease": "linear",
             "body": ([-0.10, -0.64, 0.72], 35.0, -18.0, -9.0), "head": ([0.08, -0.08, 1.0], 0.0),
             "r_hand": [-1.14, 2.38, 2.90], "blade": [-0.58, -0.06, 0.81],
             "r_foot": [0.88, -0.62, 0.0, -24.0], "l_foot": [-0.74, 1.28, 0.0, -8.0]},
            {"u": 0.54, "ease": "cubic_out",
             "body": ([-0.12, -0.64, 0.74], 36.0, -20.0, -9.0), "head": ([0.08, -0.08, 1.0], 0.0),
             "r_hand": [-1.20, 2.32, 2.86], "blade": [-0.58, -0.08, 0.81],
             "r_foot": [0.88, -0.62, 0.0, -26.0], "l_foot": [-0.74, 1.28, 0.0, -8.0]},
            {"u": 0.72, "ease": "cubic_inout",
             "body": ([-0.06, -0.44, 0.24], 14.0, -10.0, -6.0), "head": ([0.02, 0.0, 1.0], 0.0),
             "r_hand": [-1.02, 2.36, 2.22], "blade": [-0.64, -0.10, 0.76],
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
        "hit_fracs": [0.455],
        "offsets": {"head": 2},
        "arm_stretch": 0.48,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.44, 0.0], 14.0, 24.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.74, 2.82, 1.44], "blade": [-0.15, 0.88, 0.45],
             "r_foot": [0.86, -0.52, 0.0, 24.0], "l_foot": [-0.72, 0.72, 0.0, 4.0]},
            {"u": 0.14, "ease": "sine_inout",
             "body": ([0.08, -0.54, -0.06], 26.0, 38.0, 6.0), "head": ([-0.03, -0.02, 1.0], 0.0),
             "r_hand": [1.18, 2.28, 1.08], "blade": [0.64, 0.24, 0.73],
             "r_foot": [0.86, -0.52, 0.0, 26.0], "l_foot": [-0.76, 0.90, 0.24, 3.0]},
            {"u": 0.25, "ease": "sine_inout",
             "body": ([0.16, -0.64, -0.12], 24.0, 36.0, 10.0), "head": ([-0.05, -0.04, 1.0], 0.0),
             "r_hand": [1.38, 1.48, -0.10], "blade": [0.58, -0.70, 0.42],
             "r_foot": [0.86, -0.52, 0.0, 28.0], "l_foot": [-0.78, 1.08, 0.38, 2.0]},
            {"u": 0.335, "ease": "quad_in",
             "body": ([0.10, -0.58, 0.22], 16.0, 14.0, 4.0), "head": ([-0.02, 0.0, 1.0], 0.0),
             "r_hand": [1.04, 2.24, 1.62], "blade": [0.42, -0.44, 0.79],
             "r_foot": [0.86, -0.52, 0.0, 10.0], "l_foot": [-0.74, 1.28, 0.0, -2.0]},
            {"u": 0.405, "ease": "linear",
             "body": ([0.0, -0.56, 0.66], 28.0, -12.0, -6.0), "head": ([0.04, -0.02, 1.0], 0.0),
             "r_hand": [0.06, 3.52, 2.42], "blade": [-0.26, 0.36, 0.90],
             "r_foot": [0.86, -0.52, 0.0, -14.0], "l_foot": [-0.74, 1.28, 0.0, -6.0]},
            {"u": 0.46, "ease": "linear",
             "body": ([-0.10, -0.56, 0.90], 32.0, -32.0, -10.0), "head": ([0.06, -0.04, 1.0], 0.0),
             "r_hand": [-0.98, 4.44, 2.72], "blade": [-0.40, 0.56, 0.72],
             "r_foot": [0.86, -0.52, 0.0, -24.0], "l_foot": [-0.74, 1.28, 0.0, -8.0]},
            {"u": 0.54, "ease": "sine_inout",
             "body": ([-0.11, -0.56, 0.92], 32.0, -34.0, -10.0), "head": ([0.06, -0.04, 1.0], 0.0),
             "r_hand": [-1.02, 4.50, 2.68], "blade": [-0.42, 0.56, 0.71],
             "r_foot": [0.86, -0.52, 0.0, -26.0], "l_foot": [-0.74, 1.28, 0.0, -8.0]},
            # Single-foot rear gather step before lead steps back
            {"u": 0.70, "ease": "cubic_inout",
             "body": ([-0.04, -0.46, 0.34], 10.0, -20.0, -6.0), "head": ([0.0, 0.06, 1.0], 0.0),
             "r_hand": [-0.70, 3.92, 2.52], "blade": [-0.32, 0.54, 0.78],
             "r_foot": [0.86, -0.32, 0.20, -10.0], "l_foot": [-0.74, 1.28, 0.0, -2.0]},
            {"u": 0.85, "ease": "cubic_inout",
             "body": ([-0.02, -0.44, 0.14], 12.0, 6.0, -4.0), "head": ([0.0, 0.02, 1.0], 0.0),
             "r_hand": [0.36, 3.12, 1.72], "blade": [-0.20, 0.72, 0.66],
             "r_foot": [0.86, -0.52, 0.0, 12.0], "l_foot": [-0.74, 0.96, 0.24, 2.0]},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.44, 0.0], 14.0, 24.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.74, 2.82, 1.44], "blade": [-0.15, 0.88, 0.45],
             "r_foot": [0.86, -0.52, 0.0, 24.0], "l_foot": [-0.72, 0.72, 0.0, 4.0]},
        ],
    },
    "thrust_lunge": {
        "weapon": {"blade": 4.2, "grip_pitch": 46.0, "spacing": 0.72, "kind": "katana"},
        "two_hand": True,
        "native_timed": True,
        "duration": 0.90,
        "hit_fracs": [0.44],
        "offsets": {"head": 2},
        "arm_stretch": 0.44,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.36, 0.0], 10.0, 18.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.74, 2.80, 1.36], "blade": [-0.10, 0.42, 0.90],
             "r_foot": [0.88, -0.60, 0.0, 28.0], "l_foot": [-0.68, 0.66, 0.0, 4.0]},
            {"u": 0.28, "ease": "sine_inout",
             "body": ([0.16, -0.48, -0.28], -12.0, 34.0, 8.0), "head": ([-0.04, 0.0, 1.0], 0.0),
             "r_hand": [1.56, 1.72, -0.52], "blade": [0.46, -0.20, 0.86],
             "r_foot": [0.88, -0.60, 0.0, 30.0], "l_foot": [-0.68, 1.04, 0.40, 2.0]},
            {"u": 0.35, "ease": "sine_inout",
             "body": ([0.10, -0.50, -0.02], 2.0, 16.0, 3.0), "head": ([-0.01, -0.01, 1.0], 0.0),
             "r_hand": [1.14, 2.26, 0.22], "blade": [0.24, -0.08, 0.97],
             "r_foot": [0.88, -0.60, 0.0, 10.0], "l_foot": [-0.68, 1.18, 0.14, 0.0]},
            {"u": 0.435, "ease": "linear",
             "body": ([-0.04, -0.56, 0.74], 28.0, -32.0, -8.0), "head": ([0.08, -0.08, 1.0], 0.0),
             "r_hand": [-0.84, 4.16, 2.48], "blade": [-0.24, 0.28, 0.93],
             "r_foot": [0.88, -0.60, 0.0, -20.0], "l_foot": [-0.68, 1.32, 0.0, -6.0]},
            {"u": 0.49, "ease": "cubic_inout",
             "body": ([-0.05, -0.57, 0.76], 29.0, -34.0, -8.0), "head": ([0.08, -0.08, 1.0], 0.0),
             "r_hand": [-0.88, 4.20, 2.52], "blade": [-0.24, 0.26, 0.93],
             "r_foot": [0.88, -0.60, 0.0, -22.0], "l_foot": [-0.68, 1.32, 0.0, -6.0]},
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
        "hit_fracs": [0.54],
        "offsets": {"head": 2},
        "arm_stretch": 0.24,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.36, 0.0], 12.0, 22.0, -4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.72, 2.84, 1.32], "blade": [-0.12, 0.88, 0.45],
             "r_foot": [0.86, -0.56, 0.0, 24.0], "l_foot": [-0.68, 0.64, 0.0, 4.0]},
            {"u": 0.22, "ease": "cubic_out",
             "body": ([-0.10, -0.46, -0.14], 8.0, -26.0, -10.0), "head": ([0.0, 0.04, 1.0], 0.0),
             "r_hand": [-0.24, 4.02, 1.62], "blade": [0.85, 0.42, 0.30],
             "r_foot": [0.86, -0.56, 0.0, -10.0], "l_foot": [-0.68, 0.64, 0.0, -4.0]},
            {"u": 0.38, "ease": "quad_in",
             "body": ([0.14, -0.48, -0.22], -8.0, 44.0, 10.0), "head": ([-0.04, 0.06, 1.0], 0.0),
             "r_hand": [1.34, 4.04, 0.64], "blade": [0.50, 0.82, -0.26],
             "r_foot": [0.86, -0.56, 0.0, 26.0], "l_foot": [-0.68, 0.96, 0.38, 2.0]},
            {"u": 0.54, "ease": "linear",
             "body": ([-0.10, -0.52, 0.64], 36.0, -38.0, -12.0), "head": ([0.04, -0.06, 1.0], 0.0),
             "r_hand": [-0.74, 1.88, 1.94], "blade": [-0.74, -0.44, 0.50],
             "r_foot": [0.86, -0.56, 0.0, -22.0], "l_foot": [-0.68, 1.24, 0.0, -8.0]},
            {"u": 0.60, "ease": "cubic_out",
             "body": ([-0.11, -0.53, 0.66], 38.0, -41.0, -13.0), "head": ([0.04, -0.07, 1.0], 0.0),
             "r_hand": [-0.80, 1.80, 1.88], "blade": [-0.76, -0.46, 0.45],
             "r_foot": [0.86, -0.56, 0.0, -24.0], "l_foot": [-0.68, 1.24, 0.0, -8.0]},
            {"u": 0.78, "ease": "cubic_inout",
             "body": ([-0.04, -0.40, 0.24], 16.0, -22.0, -6.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [-0.64, 1.88, 1.82], "blade": [-0.62, -0.44, 0.65],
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
        "arm_stretch": 0.24,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.36, 0.0], 14.0, 24.0, 0.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [0.96, 3.04, 1.24], "l_hand": [-0.88, 3.16, 1.38],
             "r_foot": [0.84, -0.58, 0.0, 26.0], "l_foot": [-0.66, 0.60, 0.0, 6.0]},
            {"u": 0.28, "ease": "linear",
             "body": ([0.16, -0.58, -0.14], 32.0, 46.0, 14.0), "head": ([-0.04, -0.05, 1.0], 0.0),
             "r_hand": [1.24, 1.92, -0.10], "l_hand": [-0.18, 3.04, 1.66],
             "r_foot": [0.84, -0.58, 0.0, 30.0], "l_foot": [-0.66, 0.92, 0.28, 2.0]},
            {"u": 0.36, "ease": "linear",
             "body": ([0.06, -0.48, 0.18], 26.0, 14.0, 4.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [0.96, 2.48, 1.18], "l_hand": [-0.88, 2.94, 1.12],
             "r_foot": [0.84, -0.58, 0.0, -8.0], "l_foot": [-0.66, 1.10, 0.0, -4.0]},
            {"u": 0.42, "ease": "linear",
             "body": ([-0.10, -0.42, 0.72], 26.0, -34.0, -15.0), "head": ([0.04, 0.16, 1.0], 0.0),
             "r_hand": [0.16, 4.08, 1.94], "l_hand": [-0.92, 2.66, 0.52],
             "r_foot": [0.84, -0.58, 0.0, -28.0], "l_foot": [-0.66, 1.10, 0.0, -8.0]},
            {"u": 0.48, "ease": "cubic_inout",
             "body": ([-0.11, -0.42, 0.74], 26.0, -37.0, -16.0), "head": ([0.04, 0.18, 1.0], 0.0),
             "r_hand": [0.12, 4.12, 1.90], "l_hand": [-0.94, 2.64, 0.48],
             "r_foot": [0.84, -0.58, 0.0, -30.0], "l_foot": [-0.66, 1.10, 0.0, -8.0]},
            {"u": 0.76, "ease": "cubic_inout",
             "body": ([-0.04, -0.34, 0.24], 12.0, -10.0, -4.0), "head": ([0.0, 0.05, 1.0], 0.0),
             "r_hand": [0.76, 3.54, 1.24], "l_hand": [-0.96, 2.96, 0.88],
             "r_foot": [0.84, -0.58, 0.0, 6.0], "l_foot": [-0.66, 0.84, 0.22, 0.0]},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.36, 0.0], 14.0, 24.0, 0.0), "head": ([0.0, -0.05, 1.0], 0.0),
             "r_hand": [0.96, 3.04, 1.24], "l_hand": [-0.88, 3.16, 1.38],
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
        "arm_stretch": 0.24,
        "frames": [
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.26, 0.0], 10.0, 22.0, 0.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [1.34, 2.80, 0.85], "l_hand": [-1.24, 2.95, 1.15],
             "r_foot": [0.84, -0.54, 0.0, 20.0], "l_foot": [-0.68, 0.58, 0.0, -4.0], "root_z": 0.0},
            {"u": 0.15, "ease": "cubic_inout",
             "body": ([-0.10, -0.28, 0.24], 24.0, -8.0, -8.0), "head": ([0.03, -0.02, 1.0], 0.0),
             "r_hand": [1.62, 2.44, 0.56], "l_hand": [-1.36, 3.42, 1.54],
             "r_foot": [0.84, -0.54, 0.16, 16.0], "l_foot": [-0.68, 0.58, 0.15, -6.0], "root_z": 0.0},
            {"u": 0.30, "ease": "cubic_inout",
             "body": ([-0.20, -0.36, 0.66], 44.0, -46.0, -22.0), "head": ([0.06, -0.04, 1.0], 0.0),
             "r_hand": [2.24, 2.34, -1.28], "l_hand": [-1.76, 3.98, 2.04],
             "r_foot": [0.96, -0.70, 0.27, 10.0], "l_foot": [-0.78, 0.96, 0.24, -12.0], "root_z": 1.35},
            {"u": 0.64, "ease": "cubic_inout",
             "body": ([-0.10, -0.28, 0.24], 24.0, -22.0, -9.0), "head": ([0.02, 0.0, 1.0], 0.0),
             "r_hand": [1.74, 2.22, 0.08], "l_hand": [-1.36, 3.22, 1.32],
             "r_foot": [0.84, -0.54, 0.14, 18.0], "l_foot": [-0.68, 0.58, 0.14, -4.0], "root_z": 3.3},
            {"u": 0.85, "ease": "cubic_inout",
             "body": ([-0.04, -0.32, 0.08], 16.0, 8.0, -3.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [1.50, 2.52, 0.54], "l_hand": [-1.28, 3.04, 1.22],
             "r_foot": [0.84, -0.54, 0.0, 18.0], "l_foot": [-0.68, 0.58, 0.0, -4.0], "root_z": 3.3},
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.26, 0.0], 10.0, 22.0, 0.0), "head": ([0.0, 0.0, 1.0], 0.0),
             "r_hand": [1.34, 2.80, 0.85], "l_hand": [-1.24, 2.95, 1.15],
             "r_foot": [0.84, -0.54, 0.0, 20.0], "l_foot": [-0.68, 0.58, 0.0, -4.0], "root_z": 3.3},
        ],
    },
}
NATIVE_ARCHETYPES["roundhouse_kick"] = NATIVE_ARCHETYPES["spinning_kick"]


def _register_extended_archetypes() -> None:
    """Register calibrated R6-native roll, acrobatic, and idle/emote archetypes."""
    NATIVE_ARCHETYPES["dodge_roll"] = {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "category": "acrobatic",
        "legs": "fk",
        "loop": False,
        "priority": "Action",
        "preserve_exact_body": True,
        "min_body_y": -2.35,
        "head_chin_tuck_deg": -58.0,
        "head_chin_tuck_span": [0.08, 0.88],
        "emit_smear": False,
        "duration": 0.85,
        "hit_fracs": [],
        "offsets": {},
        "arm_stretch": 0.24,
        "frames": [
            # f00: upright -Z athletic ready stance, soles planted (-2.975), corners >= -3.00, stationary root
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.035, 0.0], 8.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 28.0, "out": 10.0, "twist": -8.0, "slide": [0.0, 0.0, 0.0]},
             "l_arm_fk": {"swing": 36.0, "out": 10.0, "twist": 8.0, "slide": [0.0, 0.0, 0.0]},
             "r_leg": {"swing": 6.0, "out": 0.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "l_leg": {"swing": 10.0, "out": 0.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "root_z": 0.0},
            # f04: weight coil & early leg tuck cleanly above -2.90 BEFORE root translates (zero foot slide!)
            {"u": 0.08, "ease": "cubic_out",
             "body": ([0.02, -0.34, 0.10], 34.0, -10.0, 12.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 64.0, "out": 8.0, "twist": -6.0, "slide": [-0.10, -0.02, 0.16]},
             "l_arm_fk": {"swing": 54.0, "out": 8.0, "twist": 6.0, "slide": [0.10, -0.02, 0.14]},
             "r_leg": {"swing": 72.0, "out": 6.0, "twist": 0.0, "slide": [0.0, 0.36, 0.08]},
             "l_leg": {"swing": 76.0, "out": 6.0, "twist": 0.0, "slide": [0.0, 0.36, 0.08]},
             "root_z": 0.0},
            # f09: forward dive & diagonal shoulder entry (lean=72 keeps upY > 0.25 until tuck is complete!)
            {"u": 0.17, "ease": "quad_in",
             "body": ([0.04, -0.82, 0.18], 72.0, -22.0, 32.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 86.0, "out": -14.0, "twist": -6.0, "slide": [-0.32, -0.08, 0.36]},
             "l_arm_fk": {"swing": 74.0, "out": -12.0, "twist": 6.0, "slide": [0.32, -0.08, 0.32]},
             "r_leg": {"swing": 94.0, "out": 7.0, "twist": 0.0, "slide": [0.0, 0.64, 0.28]},
             "l_leg": {"swing": 96.0, "out": 7.0, "twist": 0.0, "slide": [0.0, 0.64, 0.30]},
             "root_z": 0.80},
            # f15: diagonal shoulder contact ON floor (lean=152, tilt=40 keeps head clear, torso drops -1.35)
            {"u": 0.30, "ease": "linear",
             "body": ([0.06, -1.35, 0.10], 152.0, -24.0, 40.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 86.0, "out": -18.0, "twist": 0.0, "slide": [-0.38, -0.14, 0.44]},
             "l_arm_fk": {"swing": 80.0, "out": -18.0, "twist": 0.0, "slide": [0.38, -0.14, 0.42]},
             "r_leg": {"swing": 90.0, "out": 8.0, "twist": 0.0, "slide": [0.0, 0.64, 0.44]},
             "l_leg": {"swing": 92.0, "out": 8.0, "twist": 0.0, "slide": [0.0, 0.64, 0.44]},
             "root_z": 2.45},
            # f21: diagonal scapula roll ON floor (lean=228, tilt=32 clears head, torso drops -1.98 matching s15259391918_6)
            {"u": 0.42, "ease": "linear",
             "body": ([0.04, -1.98, 0.0], 228.0, -16.0, 32.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 86.0, "out": -18.0, "twist": 0.0, "slide": [-0.38, -0.14, 0.44]},
             "l_arm_fk": {"swing": 84.0, "out": -18.0, "twist": 0.0, "slide": [0.38, -0.14, 0.44]},
             "r_leg": {"swing": 82.0, "out": 8.0, "twist": 0.0, "slide": [0.0, 0.62, 0.50]},
             "l_leg": {"swing": 82.0, "out": 8.0, "twist": 0.0, "slide": [0.0, 0.62, 0.50]},
             "root_z": 4.35},
            # f30: back-to-hip floor roll (Torso drops ~2.16 st onto -3.0 floor matching s15259391918_6)
            {"u": 0.58, "ease": "cubic_inout",
             "body": ([0.02, -2.16, -0.08], 272.0, -6.0, 14.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 80.0, "out": -14.0, "twist": 0.0, "slide": [-0.34, -0.12, 0.40]},
             "l_arm_fk": {"swing": 76.0, "out": -14.0, "twist": 0.0, "slide": [0.34, -0.12, 0.38]},
             "r_leg": {"swing": 74.0, "out": 7.0, "twist": 0.0, "slide": [0.0, 0.50, 0.44]},
             "l_leg": {"swing": 74.0, "out": 7.0, "twist": 0.0, "slide": [0.0, 0.50, 0.44]},
             "root_z": 6.15},
            # f38: uncoil & kick-out with open arm counterbalance (soles kept > -2.88 while root finishes travel!)
            {"u": 0.74, "ease": "cubic_out",
             "body": ([0.0, -1.14, 0.14], 324.0, 0.0, 4.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 54.0, "out": 14.0, "twist": -4.0, "slide": [0.0, -0.04, 0.12]},
             "l_arm_fk": {"swing": -20.0, "out": 16.0, "twist": 4.0, "slide": [0.0, -0.02, 0.0]},
             "r_leg": {"swing": 16.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.36, 0.08]},
             "l_leg": {"swing": 32.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.36, 0.08]},
             "root_z": 7.55},
            # f45: root already settled at 7.55 BEFORE soles touch -3.0 floor (low athletic crouch absorb!)
            {"u": 0.88, "ease": "cubic_inout",
             "body": ([0.0, -0.22, 0.06], 350.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 38.0, "out": 12.0, "twist": -6.0, "slide": [0.0, 0.0, 0.02]},
             "l_arm_fk": {"swing": 24.0, "out": 12.0, "twist": 6.0, "slide": [0.0, 0.0, 0.02]},
             "r_leg": {"swing": 4.0, "out": 1.0, "twist": 0.0, "slide": [0.0, 0.18, 0.0]},
             "l_leg": {"swing": 14.0, "out": 1.0, "twist": 0.0, "slide": [0.0, 0.18, 0.0]},
             "root_z": 7.55},
            # f51: crisp upright -Z guard recovery, soles planted (-2.975), corners >= -3.00 (zero dead tail)
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.035, 0.0], 360.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 28.0, "out": 10.0, "twist": -8.0, "slide": [0.0, 0.0, 0.0]},
             "l_arm_fk": {"swing": 36.0, "out": 10.0, "twist": 8.0, "slide": [0.0, 0.0, 0.0]},
             "r_leg": {"swing": 6.0, "out": 0.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "l_leg": {"swing": 10.0, "out": 0.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "root_z": 7.55},
        ],
    }
    NATIVE_ARCHETYPES["parkour_roll"] = NATIVE_ARCHETYPES["dodge_roll"]

    NATIVE_ARCHETYPES["aerial_flip"] = {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "category": "acrobatic",
        "legs": "fk",
        "loop": False,
        "priority": "Action",
        "preserve_exact_body": True,
        "min_body_y": -0.90,
        "head_chin_tuck_deg": -42.0,
        "head_chin_tuck_span": [0.18, 0.82],
        "emit_smear": False,
        "duration": 0.92,
        "hit_fracs": [],
        "offsets": {},
        "arm_stretch": 0.24,
        "frames": [
            # f00: upright -Z ready stance, soles planted (-2.97), corners >= -3.01
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.045, 0.0], 8.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 22.0, "out": 7.0, "twist": -4.0, "slide": [0.0, 0.0, 0.0]},
             "l_arm_fk": {"swing": 26.0, "out": 7.0, "twist": 4.0, "slide": [0.0, 0.0, 0.0]},
             "r_leg": {"swing": 4.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "l_leg": {"swing": 12.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "root_z": 0.0},
            # f09: deep spring crouch gather & arm swing back (legs stay nearly planted in place!)
            {"u": 0.16, "ease": "cubic_inout",
             "body": ([0.0, -0.44, -0.04], 26.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": -44.0, "out": 12.0, "twist": 0.0, "slide": [0.0, 0.0, -0.06]},
             "l_arm_fk": {"swing": -44.0, "out": 12.0, "twist": 0.0, "slide": [0.0, 0.0, -0.06]},
             "r_leg": {"swing": 22.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.32, 0.04]},
             "l_leg": {"swing": 28.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.32, 0.04]},
             "root_z": 0.0},
            # f13: smooth takeoff acceleration & mid-swing arm whip (eliminates cubic_out 80 deg pop)
            {"u": 0.23, "ease": "linear",
             "body": ([0.0, 0.56, 0.0], -16.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 24.0, "out": 14.0, "twist": 0.0, "slide": [-0.08, -0.04, 0.10]},
             "l_arm_fk": {"swing": 24.0, "out": 14.0, "twist": 0.0, "slide": [0.08, -0.04, 0.10]},
             "r_leg": {"swing": 48.0, "out": 5.0, "twist": 0.0, "slide": [-0.01, 0.34, 0.16]},
             "l_leg": {"swing": 50.0, "out": 5.0, "twist": 0.0, "slide": [0.01, 0.34, 0.16]},
             "root_z": -0.22},
            # f18: explosive takeoff & upward arm whip into tuck (upright hip_gap <= 0.43)
            {"u": 0.31, "ease": "linear",
             "body": ([0.0, 1.58, 0.0], -56.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 80.0, "out": 12.0, "twist": 0.0, "slide": [-0.14, -0.08, 0.24]},
             "l_arm_fk": {"swing": 80.0, "out": 12.0, "twist": 0.0, "slide": [0.14, -0.08, 0.24]},
             "r_leg": {"swing": 72.0, "out": 7.0, "twist": 0.0, "slide": [-0.02, 0.36, 0.26]},
             "l_leg": {"swing": 72.0, "out": 7.0, "twist": 0.0, "slide": [0.02, 0.36, 0.26]},
             "root_z": -0.45},
            # f25: high inverted apex (-140 deg, well framed in 3-view cameras!)
            {"u": 0.44, "ease": "linear",
             "body": ([0.0, 2.38, 0.0], -140.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 92.0, "out": -6.0, "twist": 0.0, "slide": [-0.20, -0.14, 0.40]},
             "l_arm_fk": {"swing": 92.0, "out": -6.0, "twist": 0.0, "slide": [0.20, -0.14, 0.40]},
             "r_leg": {"swing": 78.0, "out": 7.0, "twist": 0.0, "slide": [-0.03, 0.38, 0.28]},
             "l_leg": {"swing": 78.0, "out": 7.0, "twist": 0.0, "slide": [0.03, 0.38, 0.28]},
             "root_z": -0.95},
            # f32: inverted flip pass (-220 deg)
            {"u": 0.57, "ease": "linear",
             "body": ([0.0, 2.20, 0.0], -220.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 88.0, "out": -6.0, "twist": 0.0, "slide": [-0.20, -0.14, 0.40]},
             "l_arm_fk": {"swing": 88.0, "out": -6.0, "twist": 0.0, "slide": [0.20, -0.14, 0.40]},
             "r_leg": {"swing": 76.0, "out": 7.0, "twist": 0.0, "slide": [-0.03, 0.38, 0.28]},
             "l_leg": {"swing": 76.0, "out": 7.0, "twist": 0.0, "slide": [0.03, 0.38, 0.28]},
             "root_z": -1.45},
            # f39: spot landing & open out (-298 deg)
            {"u": 0.71, "ease": "cubic_out",
             "body": ([0.0, 1.05, 0.0], -298.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 54.0, "out": 18.0, "twist": 0.0, "slide": [0.0, 0.0, 0.08]},
             "l_arm_fk": {"swing": 54.0, "out": 18.0, "twist": 0.0, "slide": [0.0, 0.0, 0.08]},
             "r_leg": {"swing": 28.0, "out": 6.0, "twist": 0.0, "slide": [0.0, 0.26, 0.10]},
             "l_leg": {"swing": 36.0, "out": 6.0, "twist": 0.0, "slide": [0.0, 0.26, 0.10]},
             "root_z": -1.90},
            # f47: absorbed crouch landing onto planted soles (root already settled!)
            {"u": 0.85, "ease": "cubic_inout",
             "body": ([0.0, -0.38, 0.0], -340.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 46.0, "out": 14.0, "twist": -4.0, "slide": [0.0, 0.0, 0.04]},
             "l_arm_fk": {"swing": 50.0, "out": 14.0, "twist": 4.0, "slide": [0.0, 0.0, 0.04]},
             "r_leg": {"swing": 16.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.35, 0.02]},
             "l_leg": {"swing": 24.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.35, 0.02]},
             "root_z": -1.90},
            # f55: crisp upright -Z guard recovery, soles planted (-2.97)
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.045, 0.0], -352.0, 0.0, 0.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 22.0, "out": 7.0, "twist": -4.0, "slide": [0.0, 0.0, 0.0]},
             "l_arm_fk": {"swing": 26.0, "out": 7.0, "twist": 4.0, "slide": [0.0, 0.0, 0.0]},
             "r_leg": {"swing": 4.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "l_leg": {"swing": 12.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "root_z": -1.90},
        ],
    }
    NATIVE_ARCHETYPES["backflip"] = NATIVE_ARCHETYPES["aerial_flip"]

    NATIVE_ARCHETYPES["aerial_kick"] = {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "category": "acrobatic",
        "legs": "fk",
        "loop": False,
        "priority": "Action",
        "striker": "Right Leg",
        "preserve_exact_body": True,
        "min_body_y": -0.75,
        "emit_smear": True,
        "duration": 0.92,
        "hit_fracs": [0.46],
        "offsets": {"arms": 1},
        "arm_stretch": 0.24,
        "frames": [
            # f00: bladed stance ready, grounded soles (-2.97), corners >= -3.01
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.045, 0.0], 10.0, 18.0, -2.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 34.0, "out": 8.0, "twist": -6.0, "slide": [0.0, 0.0, 0.0]},
             "l_arm_fk": {"swing": 44.0, "out": 8.0, "twist": 6.0, "slide": [0.0, 0.0, 0.0]},
             "r_leg": {"swing": 4.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "l_leg": {"swing": 16.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "root_z": 0.0, "root_turn": 0.0},
            # f08: crouch gather on planted soles (root stationary -> zero foot slide!)
            {"u": 0.15, "ease": "cubic_inout",
             "body": ([0.0, -0.30, 0.02], 22.0, 32.0, 6.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": -26.0, "out": 12.0, "twist": 0.0, "slide": [0.0, 0.0, -0.04]},
             "l_arm_fk": {"swing": -18.0, "out": 12.0, "twist": 0.0, "slide": [0.0, 0.0, -0.04]},
             "r_leg": {"swing": 16.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.28, 0.04]},
             "l_leg": {"swing": 24.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.28, 0.04]},
             "root_z": 0.0, "root_turn": 0.0},
            # f13: mid-takeoff spin step (<= 75 deg root_turn step for exact Blender/CPU Head parity)
            {"u": 0.23, "ease": "linear",
             "body": ([0.0, 0.42, 0.0], 6.0, 8.0, -10.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 12.0, "out": 15.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "l_arm_fk": {"swing": 18.0, "out": 13.0, "twist": 0.0, "slide": [0.0, 0.0, 0.02]},
             "r_leg": {"swing": 36.0, "out": 6.0, "twist": -4.0, "slide": [0.0, 0.29, 0.15]},
             "l_leg": {"swing": 38.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.30, 0.17]},
             "root_z": 0.65, "root_turn": -72.0},
            # f17: airborne rising spin & chamber (upright_hip_gap <= 0.44)
            {"u": 0.31, "ease": "linear",
             "body": ([0.0, 1.05, 0.0], -10.0, -14.0, -24.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 48.0, "out": 18.0, "twist": 0.0, "slide": [0.0, 0.0, 0.04]},
             "l_arm_fk": {"swing": 54.0, "out": 14.0, "twist": 0.0, "slide": [0.0, 0.0, 0.06]},
             "r_leg": {"swing": 50.0, "out": 10.0, "twist": -8.0, "slide": [0.0, 0.30, 0.26]},
             "l_leg": {"swing": 52.0, "out": 6.0, "twist": 0.0, "slide": [0.0, 0.32, 0.30]},
             "root_z": 1.35, "root_turn": -145.0},
            # f21: mid-spin whip launch (accelerates via quad_in into explosive f24..f25 apex)
            {"u": 0.38, "ease": "quad_in",
             "body": ([0.0, 1.28, 0.0], -18.0, -19.0, -34.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 10.0, "out": 23.0, "twist": 0.0, "slide": [0.0, 0.0, 0.02]},
             "l_arm_fk": {"swing": 62.0, "out": 16.0, "twist": 0.0, "slide": [0.0, 0.0, 0.07]},
             "r_leg": {"swing": 68.0, "out": 12.0, "twist": -12.0, "slide": [0.0, 0.24, 0.25]},
             "l_leg": {"swing": 55.0, "out": 6.0, "twist": 0.0, "slide": [0.0, 0.31, 0.31]},
             "root_z": 1.85, "root_turn": -205.0},
            # f25: airborne roundhouse kick apex (framed cleanly inside 3-view cameras!)
            {"u": 0.45, "ease": "linear",
             "body": ([0.0, 1.40, 0.0], -26.0, -24.0, -42.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": -28.0, "out": 28.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "l_arm_fk": {"swing": 68.0, "out": 18.0, "twist": 0.0, "slide": [0.0, 0.0, 0.08]},
             "r_leg": {"swing": 110.0, "out": 16.0, "twist": -20.0, "slide": [0.0, 0.14, 0.24]},
             "l_leg": {"swing": 58.0, "out": 6.0, "twist": 0.0, "slide": [0.0, 0.30, 0.32]},
             "root_z": 2.45, "root_turn": -298.0},
            # f29: 2-frame aerial kick extension hold (cubic_inout avoids f30 re-chamber spike)
            {"u": 0.52, "ease": "cubic_inout",
             "body": ([0.0, 1.35, 0.0], -24.0, -24.0, -40.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": -24.0, "out": 26.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "l_arm_fk": {"swing": 64.0, "out": 16.0, "twist": 0.0, "slide": [0.0, 0.0, 0.08]},
             "r_leg": {"swing": 108.0, "out": 15.0, "twist": -18.0, "slide": [0.0, 0.14, 0.24]},
             "l_leg": {"swing": 54.0, "out": 6.0, "twist": 0.0, "slide": [0.0, 0.28, 0.30]},
             "root_z": 2.95, "root_turn": -325.0},
            # f39: re-chamber & descend onto landing stance (root already settled before touchdown!)
            {"u": 0.71, "ease": "cubic_inout",
             "body": ([0.0, 0.65, 0.04], 12.0, 6.0, -8.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 28.0, "out": 12.0, "twist": 0.0, "slide": [0.0, 0.0, 0.02]},
             "l_arm_fk": {"swing": 36.0, "out": 12.0, "twist": 0.0, "slide": [0.0, 0.0, 0.04]},
             "r_leg": {"swing": 22.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.26, 0.08]},
             "l_leg": {"swing": 28.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.26, 0.08]},
             "root_z": 3.60, "root_turn": -360.0},
            # f47: cushioned landing absorb on planted soles (root settled)
            {"u": 0.85, "ease": "cubic_inout",
             "body": ([0.0, -0.30, 0.02], 22.0, 14.0, -2.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 38.0, "out": 9.0, "twist": -6.0, "slide": [0.0, 0.0, 0.02]},
             "l_arm_fk": {"swing": 46.0, "out": 9.0, "twist": 6.0, "slide": [0.0, 0.0, 0.02]},
             "r_leg": {"swing": 16.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.28, 0.02]},
             "l_leg": {"swing": 24.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.28, 0.02]},
             "root_z": 3.60, "root_turn": -360.0},
            # f55: crisp upright -Z guard recovery, soles planted (-2.97)
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.045, 0.0], 10.0, 18.0, -2.0), "head": (None, 0.0),
             "r_arm_fk": {"swing": 34.0, "out": 8.0, "twist": -6.0, "slide": [0.0, 0.0, 0.0]},
             "l_arm_fk": {"swing": 44.0, "out": 8.0, "twist": 6.0, "slide": [0.0, 0.0, 0.0]},
             "r_leg": {"swing": 4.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "l_leg": {"swing": 16.0, "out": 2.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
             "root_z": 3.60, "root_turn": -360.0},
        ],
    }

    NATIVE_ARCHETYPES["hero_idle"] = {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "category": "idle_emote",
        "legs": "ik",
        "loop": True,
        "priority": "Idle",
        "preserve_exact_body": True,
        "emit_smear": False,
        "duration": 2.00,
        "hit_fracs": [],
        "offsets": {"arms": 3, "head": 4},
        "arm_stretch": 0.12,
        "frames": [
            # f00: grounded staggered athletic ready stance (elbows tucked forward, zero arm splay!)
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.02, -0.24, 0.0], 10.0, 20.0, -2.0), "head": ([0.02, 0.02, 1.0], -1.5),
             "r_hand": [0.82, 2.74, 1.38], "l_hand": [-0.72, 2.92, 1.54],
             "r_foot": [0.80, -0.44, 0.0, 22.0], "l_foot": [-0.68, 0.44, 0.0, -6.0]},
            # f30: inhale / weight shift back onto rear leg, subtle guard lift & foot pivot
            {"u": 0.25, "ease": "cubic_inout",
             "body": ([0.08, -0.20, -0.04], 6.0, 28.0, 2.5), "head": ([-0.04, 0.05, 1.0], 1.5),
             "r_hand": [0.88, 2.96, 1.24], "l_hand": [-0.66, 3.12, 1.62],
             "r_foot": [0.80, -0.44, 0.0, 28.0], "l_foot": [-0.68, 0.44, 0.0, -2.0]},
            # f60: athletic crouch sink & forward coil check
            {"u": 0.50, "ease": "cubic_inout",
             "body": ([-0.04, -0.34, 0.04], 15.0, 14.0, -4.0), "head": ([0.06, -0.02, 1.0], -2.5),
             "r_hand": [0.76, 2.66, 1.52], "l_hand": [-0.78, 2.82, 1.46],
             "r_foot": [0.80, -0.44, 0.0, 16.0], "l_foot": [-0.68, 0.44, 0.0, -10.0]},
            # f90: exhale rise & counter-sway
            {"u": 0.75, "ease": "cubic_inout",
             "body": ([0.06, -0.22, -0.02], 8.0, 25.0, 1.0), "head": ([-0.02, 0.04, 1.0], 0.5),
             "r_hand": [0.86, 2.88, 1.30], "l_hand": [-0.68, 3.04, 1.58],
             "r_foot": [0.80, -0.44, 0.0, 26.0], "l_foot": [-0.68, 0.44, 0.0, -4.0]},
            # f120: seamless loop closure to f00
            {"u": 1.00, "ease": "cubic_inout",
             "body": ([0.02, -0.24, 0.0], 10.0, 20.0, -2.0), "head": ([0.02, 0.02, 1.0], -1.5),
             "r_hand": [0.82, 2.74, 1.38], "l_hand": [-0.72, 2.92, 1.54],
             "r_foot": [0.80, -0.44, 0.0, 22.0], "l_foot": [-0.68, 0.44, 0.0, -6.0]},
        ],
    }

    NATIVE_ARCHETYPES["emote_beckon"] = {
        "weapon": None,
        "two_hand": False,
        "native_timed": True,
        "category": "idle_emote",
        "legs": "ik",
        "loop": False,
        "priority": "Action",
        "preserve_exact_body": True,
        "emit_smear": False,
        "duration": 1.50,
        "hit_fracs": [],
        "offsets": {"arms": 2, "head": 3},
        "arm_stretch": 0.14,
        "frames": [
            # f00: grounded staggered athletic ready stance (arms relaxed down/forward)
            {"u": 0.00, "ease": "cubic_inout",
             "body": ([0.0, -0.22, 0.0], 14.0, 14.0, -2.0), "head": ([0.0, 0.02, 1.0], 0.0),
             "r_hand": [1.04, 2.04, 0.56], "l_hand": [-0.94, 2.48, 1.06],
             "r_foot": [0.80, -0.44, 0.0, 18.0], "l_foot": [-0.68, 0.44, 0.0, -6.0]},
            # f18: lean back confidently & extend right arm boldly outward-forward (clear silhouette contrast!)
            {"u": 0.20, "ease": "cubic_inout",
             "body": ([0.12, -0.14, -0.10], -10.0, 34.0, 7.0), "head": ([-0.04, 0.06, 1.0], 3.0),
             "r_hand": [1.42, 3.46, 2.16], "l_hand": [-1.16, 2.12, -0.32],
             "r_foot": [0.80, -0.44, 0.0, 28.0], "l_foot": [-0.68, 0.62, 0.14, 0.0]},
            # f34: crisp beckon curl-in toward chest/shoulder & weight drop
            {"u": 0.38, "ease": "cubic_inout",
             "body": ([-0.08, -0.36, 0.08], 16.0, 4.0, -5.0), "head": ([0.02, 0.04, 1.0], -2.0),
             "r_hand": [0.74, 3.74, 0.92], "l_hand": [-0.92, 2.44, 1.24],
             "r_foot": [0.80, -0.44, 0.0, 16.0], "l_foot": [-0.68, 0.44, 0.0, -6.0]},
            # f50: second bold challenge extension outward-forward
            {"u": 0.56, "ease": "cubic_inout",
             "body": ([0.12, -0.14, -0.10], -10.0, 34.0, 7.0), "head": ([-0.04, 0.06, 1.0], 3.0),
             "r_hand": [1.44, 3.50, 2.18], "l_hand": [-1.18, 2.10, -0.34],
             "r_foot": [0.80, -0.44, 0.0, 28.0], "l_foot": [-0.68, 0.44, 0.0, -2.0]},
            # f66: second beckon curl-in & drop coil
            {"u": 0.74, "ease": "cubic_inout",
             "body": ([-0.08, -0.36, 0.08], 16.0, 4.0, -5.0), "head": ([0.02, 0.04, 1.0], -2.0),
             "r_hand": [0.74, 3.74, 0.92], "l_hand": [-0.92, 2.44, 1.24],
             "r_foot": [0.80, -0.44, 0.0, 16.0], "l_foot": [-0.68, 0.44, 0.0, -6.0]},
            # f90: smooth settle back to grounded ready stance
            {"u": 1.00, "ease": "bezier",
             "body": ([0.0, -0.22, 0.0], 14.0, 14.0, -2.0), "head": ([0.0, 0.02, 1.0], 0.0),
             "r_hand": [1.04, 2.04, 0.56], "l_hand": [-0.94, 2.48, 1.06],
             "r_foot": [0.80, -0.44, 0.0, 18.0], "l_foot": [-0.68, 0.44, 0.0, -6.0]},
        ],
    }
    NATIVE_ARCHETYPES["idle_emote"] = NATIVE_ARCHETYPES["emote_beckon"]
    NATIVE_ARCHETYPES["combat_ready_idle"] = NATIVE_ARCHETYPES["hero_idle"]


_register_extended_archetypes()


def resolve_native_archetype(prompt_or_name: str) -> str:
    low = str(prompt_or_name or "").lower()
    if any(
        w in low
        for w in ("dodge roll", "parkour roll", "shoulder roll", "dodge_roll", "parkour_roll", "shoulder_roll", "tumble")
    ) or re.search(r"\broll(?:s|ed|ing)?\b", low):
        return "dodge_roll"
    if any(w in low for w in ("aerial kick", "flying kick", "jump kick")) or (
        any(w in low for w in ("aerial", "flying", "jump", "acrobatic")) and "kick" in low
    ):
        return "aerial_kick"
    if any(w in low for w in ("backflip", "frontflip", "flip", "somersault", "vault", "acrobatic")):
        return "aerial_flip"
    if any(w in low for w in ("emote", "beckon", "wave", "taunt")):
        return "emote_beckon"
    if any(w in low for w in ("idle", "stance", "breathing", "ready")):
        return "hero_idle"
    if any(w in low for w in ("kick", "roundhouse")):
        return "spinning_kick"
    if any(w in low for w in ("muay", "nak muai", "muay_thai", "thai")):
        return "muay_thai_combo"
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
    if any(w in low for w in ("parry", "parried", "counter", "deflect", "block")) or re.search(
        r"\bparr(?:y|ies|ying|ied)\b", low
    ):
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
    if h.get("look") is not None:
        h["look"][0] = round(-float(h["look"][0]), 4)
    h["tilt"] = round(-float(h["tilt"]), 2)

    def _mirror_limb(limb: Any) -> Any:
        if isinstance(limb, dict):
            a2 = copy.deepcopy(limb)
            if "hand" in a2:
                a2["hand"][0] = round(-float(a2["hand"][0]), 3)
            if "blade" in a2:
                a2["blade"][0] = round(-float(a2["blade"][0]), 4)
            if "twist" in a2:
                a2["twist"] = round(-float(a2["twist"]), 2)
            if "roll" in a2:
                a2["roll"] = round(-float(a2["roll"]), 2)
            if isinstance(a2.get("elbow_hint"), list) and len(a2["elbow_hint"]) == 3:
                a2["elbow_hint"][0] = round(-float(a2["elbow_hint"][0]), 4)
            if isinstance(a2.get("slide"), list) and len(a2["slide"]) == 3:
                a2["slide"][0] = round(-float(a2["slide"][0]), 4)
            return a2
        return limb

    ra_orig, la_orig = out.get("right_arm"), out.get("left_arm")
    out["right_arm"] = _mirror_limb(la_orig)
    out["left_arm"] = _mirror_limb(ra_orig)

    if "right_foot" in out and "left_foot" in out:
        rf_orig, lf_orig = copy.deepcopy(out["right_foot"]), copy.deepcopy(out["left_foot"])
        rf_orig["at"][0] = round(-float(rf_orig["at"][0]), 3)
        rf_orig["turn"] = round(-float(rf_orig["turn"]), 2)
        lf_orig["at"][0] = round(-float(lf_orig["at"][0]), 3)
        lf_orig["turn"] = round(-float(lf_orig["turn"]), 2)
        out["right_foot"] = lf_orig
        out["left_foot"] = rf_orig
    if "right_leg" in out and "left_leg" in out:
        rl_orig, ll_orig = out.get("right_leg"), out.get("left_leg")
        out["right_leg"] = _mirror_limb(ll_orig)
        out["left_leg"] = _mirror_limb(rl_orig)
    return out


def _apply_direction_override(
    keys: list[dict[str, Any]],
    arch_key: str,
    direction: str,
) -> None:
    """Apply explicit lateral/backward movement direction on directional travel or evasion moves."""
    dir_low = str(direction or "forward").lower()
    if dir_low not in ("left", "right", "backward") or not keys:
        return
    sign_x = -1.0 if dir_low == "left" else (1.0 if dir_low == "right" else 0.0)
    is_fk_acro = ("right_leg" in keys[0]) or (
        arch_key in ("dodge_roll", "parkour_roll", "aerial_flip", "backflip", "aerial_kick")
    )

    if is_fk_acro:
        n = len(keys)
        if arch_key in ("aerial_flip", "backflip") and dir_low == "backward":
            return
        if arch_key in ("dodge_roll", "parkour_roll") and dir_low == "backward":
            for idx, k in enumerate(keys):
                k["root"]["pos"][2] = round(-abs(float(k["root"]["pos"][2])), 3)
                if 1 < idx < n - 2:
                    # Turn 180 deg smoothly while airborne/tucked (f00, f04 and f45, f51 stay 0 deg on floor)
                    u_air = (idx - 1) / float(max(1, n - 3))
                    turn_w = min(1.0, math.sin(math.pi * u_air) * 1.45)
                    k["root"]["turn"] = round(float(k["root"].get("turn", 0.0)) + 180.0 * turn_w, 2)
            return
        if arch_key == "aerial_kick" and dir_low == "backward":
            for k in keys:
                k["root"]["pos"][2] = round(-0.75 * abs(float(k["root"]["pos"][2])), 3)
            return
        if dir_low in ("left", "right"):
            for idx, k in enumerate(keys):
                mag = abs(float(k["root"]["pos"][2]))
                k["root"]["pos"][0] = round(sign_x * mag, 3)
                k["root"]["pos"][2] = 0.0
                if arch_key != "aerial_kick" and 1 < idx < n - 2:
                    u_air = (idx - 1) / float(max(1, n - 3))
                    k["root"]["turn"] = round(float(k["root"].get("turn", 0.0)) + sign_x * 90.0 * math.sin(math.pi * u_air), 2)
            return

    z_list = [float(k["root"]["pos"][2]) for k in keys]
    max_z = max((abs(v) for v in z_list), default=0.0)
    if max_z < 0.05:
        if arch_key in ("spinning_kick", "roundhouse_kick"):
            return
        # Stationary IK archetype: perform a compact zero-slide 2-step travel keeping hip sockets tight
        n = len(keys)
        if n < 3 or "right_foot" not in keys[0] or "left_foot" not in keys[0]:
            return
        travel = [sign_x * 1.0, 0.0] if dir_low in ("left", "right") else [0.0, -0.65]
        if dir_low == "left":
            first_fk, second_fk = "left_foot", "right_foot"
        elif dir_low == "right":
            first_fk, second_fk = "right_foot", "left_foot"
        else:
            first_fk, second_fk = "right_foot", "left_foot"
        first_0 = list(keys[0][first_fk]["at"])
        second_0 = list(keys[0][second_fk]["at"])
        mid = max(1, n // 2)
        has_blade = any(isinstance(k.get("right_arm"), dict) and "blade" in k["right_arm"] for k in keys) or any(
            isinstance(k.get("left_arm"), dict) and "blade" in k["left_arm"] for k in keys
        )
        start_step_idx = 2 if (dir_low == "backward" and has_blade and n >= 6) else 0
        for idx, k in enumerate(keys):
            if idx <= start_step_idx:
                u = 0.0
            else:
                u = (idx - start_step_idx) / float(max(1, n - 1 - start_step_idx))
            frac = math.sin(math.pi * u)
            s_root = u * u * (3.0 - 2.0 * u)
            rx = round(travel[0] * s_root, 3)
            rz = round(travel[1] * s_root, 3)
            k["root"]["pos"][0] = rx
            k["root"]["pos"][2] = rz
            if dir_low in ("left", "right"):
                dx_b = round(sign_x * (0.08 if has_blade else 0.14) * frac, 3)
                k["body"]["tilt"] = round(float(k["body"]["tilt"]) + sign_x * (6.0 if has_blade else 10.0) * frac, 2)
                k["body"]["pos"][0] = round(float(k["body"]["pos"][0]) + dx_b, 3)
                if has_blade:
                    for arm_k in ("right_arm", "left_arm"):
                        if isinstance(k.get(arm_k), dict) and "hand" in k[arm_k]:
                            k[arm_k]["hand"][0] = round(float(k[arm_k]["hand"][0]) + dx_b, 3)
            elif (not has_blade and arch_key != "boxing_combo") or (arch_key != "boxing_combo" and idx >= max(5, mid)) or (arch_key == "boxing_combo" and idx >= n - 3):
                k["body"]["lean"] = round(float(k["body"]["lean"]) - (4.0 if (has_blade or arch_key == "boxing_combo") else 10.0) * frac, 2)

            if idx <= start_step_idx or idx == n - 1:
                k[first_fk]["at"] = list(first_0)
                k[first_fk]["lift"] = 0.0
                k[second_fk]["at"] = list(second_0)
                k[second_fk]["lift"] = 0.0
            elif idx <= mid:
                u1 = (idx - start_step_idx) / float(max(1, mid - start_step_idx))
                k[second_fk]["at"] = [round(second_0[0] - rx, 3), round(second_0[1] - rz, 3)]
                k[second_fk]["lift"] = 0.0
                s1 = u1 * u1 * (3.0 - 2.0 * u1)
                wx1 = first_0[0] + travel[0] * s1
                wz1 = first_0[1] + travel[1] * s1
                k[first_fk]["at"] = [round(wx1 - rx, 3), round(wz1 - rz, 3)]
                k[first_fk]["lift"] = round(0.24 * math.sin(math.pi * u1), 3) if idx < mid else 0.0
            else:
                u2 = (idx - mid) / float(max(1, n - 1 - mid))
                k[first_fk]["at"] = [round(first_0[0] + travel[0] - rx, 3), round(first_0[1] + travel[1] - rz, 3)]
                k[first_fk]["lift"] = 0.0
                s2 = u2 * u2 * (3.0 - 2.0 * u2)
                wx2 = second_0[0] + travel[0] * s2
                wz2 = second_0[1] + travel[1] * s2
                k[second_fk]["at"] = [round(wx2 - rx, 3), round(wz2 - rz, 3)]
                k[second_fk]["lift"] = round(0.24 * math.sin(math.pi * u2), 3)
        return

    n = len(keys)
    f0_k = float(keys[0]["f"])
    f_span_k = max(1.0, float(keys[-1]["f"]) - f0_k)
    final_mag = float(keys[-1]["root"]["pos"][2])
    for idx, k in enumerate(keys):
        mag = float(k["root"]["pos"][2])
        is_end = (idx == 0 or idx == n - 1)
        u_i = (float(k["f"]) - f0_k) / f_span_k
        if dir_low in ("left", "right"):
            if arch_key == "dodge_dash":
                k["root"]["pos"][2] = 0.0
                if is_end:
                    k["root"]["pos"][0] = round(sign_x * mag, 3)
                    k["body"]["tilt"] = 0.0
                    k["body"]["pos"][0] = 0.0
                elif u_i <= 0.22:
                    # Stay planted in XZ while lifting off the floor (zero f1 foot slide), swing Right Arm smoothly outward
                    k["ease"] = "sine_inout"
                    k["root"]["pos"][0] = 0.0
                    k["body"]["pos"] = [round(sign_x * 0.14, 3), -0.26, 0.18]
                    k["body"]["lean"] = 22.0
                    k["body"]["turn"] = -4.0
                    k["body"]["tilt"] = round(sign_x * 8.0, 2)
                    if dir_low == "left":
                        k["right_arm"] = {"hand": [1.62, 2.46, 0.54]}
                        k["left_arm"] = {"hand": [-1.32, 3.20, 1.36]}
                    else:
                        k["right_arm"] = {"hand": [1.64, 2.44, 0.54]}
                        k["left_arm"] = {"hand": [-1.36, 3.22, 1.32]}
                    lead_ft = "left_foot" if dir_low == "left" else "right_foot"
                    trail_ft = "right_foot" if dir_low == "left" else "left_foot"
                    k[lead_ft] = {"at": list(keys[0][lead_ft]["at"]), "lift": 0.16, "turn": round(sign_x * -4.0, 2)}
                    k[trail_ft] = {"at": list(keys[0][trail_ft]["at"]), "lift": 0.15, "turn": round(sign_x * 6.0, 2)}
                elif u_i <= 0.45:
                    k["ease"] = "linear"
                    k["root"]["pos"][0] = round(sign_x * 0.85, 3)
                    k["body"]["pos"] = [round(sign_x * 0.28, 3), -0.36, 0.44]
                    k["body"]["lean"] = 44.0
                    k["body"]["turn"] = -34.0 if dir_low == "left" else -38.0
                    k["body"]["tilt"] = round(sign_x * 22.0, 2)
                    if dir_low == "left":
                        k["right_arm"] = {"hand": [1.88, 2.40, -0.22]}
                        k["left_arm"] = {"hand": [-1.48, 3.62, 1.66]}
                    else:
                        k["right_arm"] = {"hand": [1.92, 2.38, -0.24]}
                        k["left_arm"] = {"hand": [-1.62, 3.74, 1.72]}
                    lead_ft = "left_foot" if dir_low == "left" else "right_foot"
                    trail_ft = "right_foot" if dir_low == "left" else "left_foot"
                    k[lead_ft] = {"at": [round(sign_x * 1.14, 3), 0.62], "lift": 0.26, "turn": round(sign_x * -14.0, 2)}
                    k[trail_ft] = {"at": [round(-sign_x * 0.52, 3), -0.56], "lift": 0.23, "turn": round(sign_x * 12.0, 2)}
                elif u_i <= 0.75:
                    # Settle root X and landing foot XZ BEFORE descending onto floor (zero FOOT_SLIDE across all tempos)
                    k["root"]["pos"][0] = round(sign_x * final_mag, 3)
                    k["body"]["pos"] = [round(sign_x * 0.18, 3), -0.28, 0.22]
                    k["body"]["lean"] = 24.0
                    k["body"]["turn"] = -20.0
                    k["body"]["tilt"] = round(sign_x * 10.0, 2)
                    if dir_low == "left":
                        k["right_arm"] = {"hand": [1.74, 2.24, 0.08]}
                        k["left_arm"] = {"hand": [-1.40, 3.34, 1.42]}
                    else:
                        k["right_arm"] = {"hand": [1.80, 2.20, 0.08]}
                        k["left_arm"] = {"hand": [-1.46, 3.38, 1.38]}
                    lead_ft = "left_foot" if dir_low == "left" else "right_foot"
                    trail_ft = "right_foot" if dir_low == "left" else "left_foot"
                    k[lead_ft] = {"at": list(keys[0][lead_ft]["at"]), "lift": 0.15, "turn": keys[0][lead_ft]["turn"]}
                    k[trail_ft] = {"at": list(keys[0][trail_ft]["at"]), "lift": 0.14, "turn": keys[0][trail_ft]["turn"]}
                else:
                    # Land cleanly with root already settled at final X=3.30 (zero landing foot slide!)
                    k["root"]["pos"][0] = round(sign_x * mag, 3)
                    k["body"]["pos"] = [round(sign_x * 0.06, 3), -0.32, 0.08]
                    k["body"]["lean"] = 16.0
                    k["body"]["turn"] = 8.0
                    k["body"]["tilt"] = round(sign_x * 4.0, 2)
                    k["right_arm"] = {"hand": [1.54, 2.48, 0.56]}
                    k["left_arm"] = {"hand": [-1.30, 3.04, 1.22]}
                    lead_ft = "left_foot" if dir_low == "left" else "right_foot"
                    trail_ft = "right_foot" if dir_low == "left" else "left_foot"
                    k[lead_ft] = {"at": list(keys[0][lead_ft]["at"]), "lift": 0.0, "turn": keys[0][lead_ft]["turn"]}
                    k[trail_ft] = {"at": list(keys[0][trail_ft]["at"]), "lift": 0.0, "turn": keys[0][trail_ft]["turn"]}
            else:
                k["root"]["pos"][0] = round(sign_x * mag, 3)
                k["root"]["pos"][2] = 0.0
                if not is_end:
                    k["body"]["tilt"] = round(sign_x * max(abs(float(k["body"]["tilt"])), 14.0), 2)
                    k["body"]["pos"][0] = round(sign_x * max(abs(float(k["body"]["pos"][0])), 0.16), 3)
        elif dir_low == "backward":
            k["root"]["pos"][2] = round(-0.85 * mag, 3)
            if not is_end:
                k["body"]["lean"] = round(-abs(float(k["body"]["lean"])) * 0.45, 2)
                k["body"]["pos"][2] = round(-abs(float(k["body"]["pos"][2])), 3)


def _apply_footwork_override(
    keys: list[dict[str, Any]],
    footwork: str,
    handedness: str = "right",
    arch_key: str = "",
) -> None:
    """Honor explicit planted ('no_step') or forward-lunge ('step_forward') footwork constraints."""
    fw = str(footwork or "default").lower()
    if not keys or "right_foot" not in keys[0] or "left_foot" not in keys[0]:
        return
    if fw == "no_step":
        r0_at = list(keys[0]["right_foot"]["at"])
        l0_at = list(keys[0]["left_foot"]["at"])
        is_kick = arch_key in ("spinning_kick", "roundhouse_kick", "aerial_kick")
        r_max_lift = max((float(k["right_foot"].get("lift", 0.0)) for k in keys if "right_foot" in k), default=0.0)
        l_max_lift = max((float(k["left_foot"].get("lift", 0.0)) for k in keys if "left_foot" in k), default=0.0)
        kick_foot = None
        if is_kick or max(r_max_lift, l_max_lift) > 1.0:
            kick_foot = "right_foot" if r_max_lift >= l_max_lift else "left_foot"
        for k in keys:
            if "right_foot" in k and kick_foot != "right_foot":
                k["right_foot"]["at"] = list(r0_at)
                k["right_foot"]["lift"] = 0.0
            if "left_foot" in k and kick_foot != "left_foot":
                k["left_foot"]["at"] = list(l0_at)
                k["left_foot"]["lift"] = 0.0
            k["root"]["pos"] = [0.0, 0.0, 0.0]
            if kick_foot is None:
                k["body"]["pos"][2] = round(float(np.clip(k["body"]["pos"][2], -0.22, 0.28)), 3)
    elif fw == "step_forward":
        lead = "right_foot" if handedness == "left" else "left_foot"
        base_z = float(keys[0][lead]["at"][1])
        mid = len(keys) // 2
        for idx, k in enumerate(keys):
            if 0 < idx < len(keys) - 1 and lead in k:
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

    preserve_exact = bool(arch.get("preserve_exact_body", False))
    min_body_y = float(arch.get("min_body_y", -0.56))
    legs_mode = str(arch.get("legs", "ik")).lower()

    dur = float(duration_s) if duration_s is not None else float(arch["duration"]) * (1.0 if preserve_exact else float(mod["tempo"]))
    n_end = max(16, int(round(dur * int(fps))))
    w_spec = copy.deepcopy(weapon if weapon is not None else arch.get("weapon"))
    use_two_hand = bool(arch.get("two_hand", False) if two_hand is None else two_hand) and (w_spec is not None)

    yaw_mul = 1.0 if preserve_exact else float(mod["yaw_mul"])
    crouch_add = 0.0 if preserve_exact else float(mod["crouch_add"])
    spread = 1.0 if preserve_exact else float(mod["hand_spread"])

    frames_src: list[dict[str, Any]] = arch["frames"]
    hit_fracs_src: list[float] = list(arch.get("hit_fracs") or [])
    if duration_s is not None and abs(dur - float(arch["duration"])) > 1e-6:
        if arch_key in ("dodge_roll", "parkour_roll"):
            orig = copy.deepcopy(arch["frames"])
            orig[0]["ease"] = "linear"
            preload_kf: dict[str, Any] = {
                "u": 1.0 / n_end,
                "ease": "cubic_out",
                "body": ([0.002, -0.040, 0.01], 9.0, -1.0, 1.0),
                "head": (None, 0.0),
                "r_arm_fk": {"swing": 31.0, "out": 9.8, "twist": -7.8, "slide": [-0.01, 0.0, 0.01]},
                "l_arm_fk": {"swing": 38.0, "out": 9.8, "twist": 7.8, "slide": [0.01, 0.0, 0.01]},
                "r_leg": {"swing": 7.0, "out": 0.5, "twist": 0.0, "slide": [0.0, 0.03, 0.01]},
                "l_leg": {"swing": 11.0, "out": 0.5, "twist": 0.0, "slide": [0.0, 0.03, 0.01]},
                "root_z": 0.0,
            }
            u_coil = max(0.08, 4.0 / n_end)
            if dur > 1.2:
                u_coil = min(u_coil, 7.0 / n_end)
            orig[1]["u"] = u_coil
            if n_end < 40:
                orig[1]["ease"] = "sine_inout"
                orig[2]["u"] = max(float(orig[2]["u"]), u_coil + 3.0 / n_end)
                orig[2]["ease"] = "linear"
                if float(orig[3]["u"]) < float(orig[2]["u"]) + 2.0 / n_end:
                    orig[3]["u"] = float(orig[2]["u"]) + 2.0 / n_end
                b3_pos = list(orig[3]["body"][0])
                b3_pos[1] = -1.52
                orig[3]["body"] = (b3_pos, orig[3]["body"][1], orig[3]["body"][2], orig[3]["body"][3])
                b4_pos = list(orig[4]["body"][0])
                b4_pos[1] = -2.08
                orig[4]["body"] = (b4_pos, orig[4]["body"][1], orig[4]["body"][2], orig[4]["body"][3])
            elif float(orig[2]["u"]) < u_coil + 4.0 / n_end:
                orig[2]["u"] = u_coil + 4.0 / n_end
            if dur > 1.5:
                orig[2]["r_leg"]["swing"] = 100.0
                orig[2]["l_leg"]["swing"] = 100.0
                orig[2]["r_leg"]["out"] = 9.0
                orig[2]["l_leg"]["out"] = 9.0
                orig[3]["r_leg"]["swing"] = 96.0
                orig[3]["l_leg"]["swing"] = 96.0
                orig[3]["r_leg"]["out"] = 9.5
                orig[3]["l_leg"]["out"] = 9.5
                orig[6]["u"] = 0.78
                orig[7]["u"] = 0.90
                orig[7]["ease"] = "linear"
            frames_src = [orig[0], preload_kf] + orig[1:]
        elif arch_key == "overhead_cleave" and dur > 1.05:
            frames_src = copy.deepcopy(arch["frames"])
            frames_src[2]["ease"] = "linear"
            frames_src[3]["ease"] = "quad_in"
            hit_fracs_src = [0.42]
        elif arch_key == "dodge_dash":
            frames_src = copy.deepcopy(arch["frames"])
            for idx in range(1, min(5, len(frames_src) - 1)):
                sign = 1.0 if idx <= 2 else -1.0
                b_pos, lean, turn, tilt = frames_src[idx]["body"]
                frames_src[idx]["body"] = (
                    [b_pos[0], min(float(b_pos[1]), -0.42), b_pos[2]],
                    lean,
                    float(turn) + sign * 20.0,
                    tilt,
                )
                if "r_hand" in frames_src[idx]:
                    rh_d = list(frames_src[idx]["r_hand"])
                    frames_src[idx]["r_hand"] = [round(float(rh_d[0]) + sign * 0.50 + 0.44, 3), rh_d[1], round(float(rh_d[2]) + 0.30, 3)]
                if "l_hand" in frames_src[idx]:
                    lh_d = list(frames_src[idx]["l_hand"])
                    frames_src[idx]["l_hand"] = [round(float(lh_d[0]) - sign * 0.50 - 0.44, 3), lh_d[1], round(float(lh_d[2]) + 0.30, 3)]

    keys: list[dict[str, Any]] = []
    for kf in frames_src:
        f_idx = int(round(float(kf["u"]) * n_end))
        b_pos, lean, turn, tilt = kf["body"]
        is_end = kf["u"] in (0.0, 1.0)
        b_turn = float(turn) if is_end else float(turn) * yaw_mul
        b_dy = max(min_body_y, float(b_pos[1]) - (0.0 if is_end else crouch_add))
        body_entry = {
            "pos": [round(float(b_pos[0]), 3), round(b_dy, 3), round(float(b_pos[2]), 3)],
            "lean": round(float(lean), 2),
            "turn": round(b_turn, 2),
            "tilt": round(float(tilt), 2),
        }

        head_look = kf["head"][0]
        entry: dict[str, Any] = {
            "f": f_idx,
            "ease": str(kf.get("ease", "bezier")),
            "root": {
                "pos": [float(kf.get("root_x", 0.0)), 0.0, float(kf.get("root_z", 0.0))],
                "turn": float(kf.get("root_turn", 0.0)),
            },
            "body": body_entry,
            "head": {
                "look": list(head_look) if head_look is not None else None,
                "tilt": float(kf["head"][1]),
            },
        }

        if "r_arm_fk" in kf:
            entry["right_arm"] = copy.deepcopy(kf["r_arm_fk"])
        else:
            rh = np.asarray(kf["r_hand"], dtype=float).copy()
            if not is_end:
                rh[0] *= spread
            entry["right_arm"] = {"hand": [round(float(v), 3) for v in rh]}
            if w_spec is not None and "blade" in kf:
                bld = _unit(kf["blade"])
                entry["right_arm"]["blade"] = [round(float(v), 4) for v in bld]
            if "r_roll" in kf:
                entry["right_arm"]["roll"] = round(float(kf["r_roll"]), 2)
            if "r_slide" in kf:
                entry["right_arm"]["slide"] = [round(float(v), 4) for v in kf["r_slide"]]
            if "r_elbow_hint" in kf:
                entry["right_arm"]["elbow_hint"] = [round(float(v), 4) for v in kf["r_elbow_hint"]]

        if "l_arm_fk" in kf:
            entry["left_arm"] = copy.deepcopy(kf["l_arm_fk"])
        elif use_two_hand:
            entry["left_arm"] = "hilt"
        elif "l_hand" in kf:
            lh = np.asarray(kf["l_hand"], dtype=float).copy()
            if not is_end:
                lh[0] *= spread
            entry["left_arm"] = {"hand": [round(float(v), 3) for v in lh]}
            if "l_roll" in kf:
                entry["left_arm"]["roll"] = round(float(kf["l_roll"]), 2)
            if "l_slide" in kf:
                entry["left_arm"]["slide"] = [round(float(v), 4) for v in kf["l_slide"]]
            if "l_elbow_hint" in kf:
                entry["left_arm"]["elbow_hint"] = [round(float(v), 4) for v in kf["l_elbow_hint"]]
        else:
            entry["left_arm"] = {"hand": [-0.88, 2.95, 0.65]}

        if "r_leg" in kf or "r_leg_fk" in kf:
            entry["right_leg"] = copy.deepcopy(kf.get("r_leg") or kf.get("r_leg_fk"))
        elif "r_kick" in kf:
            rk = kf["r_kick"]
            entry["right_foot"] = _kick_foot_from_dir(
                body_entry, rk["dir"], leg_len=float(rk.get("len", 1.92)), turn=float(rk.get("turn", 0.0)), side="Right Leg"
            )
        elif "r_foot" in kf:
            rf = kf["r_foot"]
            entry["right_foot"] = {"at": [float(rf[0]), float(rf[1])], "lift": float(rf[2]), "turn": float(rf[3])}
        elif legs_mode != "fk":
            entry["right_foot"] = {"at": [0.5, 0.0], "lift": 0.0, "turn": 0.0}

        if "l_leg" in kf or "l_leg_fk" in kf:
            entry["left_leg"] = copy.deepcopy(kf.get("l_leg") or kf.get("l_leg_fk"))
        elif "l_kick" in kf:
            lk = kf["l_kick"]
            entry["left_foot"] = _kick_foot_from_dir(
                body_entry, lk["dir"], leg_len=float(lk.get("len", 1.92)), turn=float(lk.get("turn", 0.0)), side="Left Leg"
            )
        elif "l_foot" in kf:
            lf = kf["l_foot"]
            entry["left_foot"] = {"at": [float(lf[0]), float(lf[1])], "lift": float(lf[2]), "turn": float(lf[3])}
        elif legs_mode != "fk":
            entry["left_foot"] = {"at": [-0.5, 0.0], "lift": 0.0, "turn": 0.0}

        keys.append(entry)

    seen_f = -1
    for k in keys:
        if k["f"] <= seen_f:
            k["f"] = seen_f + 1
        seen_f = k["f"]

    events = []
    hit_strikers = list(arch.get("hit_strikers") or [])
    for idx_h, hf in enumerate(hit_fracs_src):
        ev: dict[str, Any] = {"name": "Hit", "f": int(round(float(hf) * keys[-1]["f"]))}
        if idx_h < len(hit_strikers) and hit_strikers[idx_h]:
            ev["by"] = str(hit_strikers[idx_h])
        elif arch.get("striker"):
            ev["by"] = arch["striker"]
        elif w_spec is not None:
            ev["by"] = "Blade"
        events.append(ev)

    return arch_key, arch, w_spec, use_two_hand, keys, events


def _parse_prompt_modifiers(
    prompt: str,
    *,
    handedness: str | None = None,
    direction: str | None = None,
    footwork: str | None = None,
) -> tuple[str, str, str]:
    """Parse optional handedness, direction, and footwork modifiers from a prompt string."""
    low = str(prompt or "").lower()
    h = str(handedness or "").lower()
    if h not in ("left", "right"):
        h = "left" if re.search(r"\b(left[- ]handed|left[- ]hand|southpaw|left[- ]leg|left[- ]side)\b", low) else "right"

    low_nodir_hand = re.sub(r"\b(left|right)[- ]?(handed|hand|leg|side)\b", " ", low)
    d = str(direction or "").lower()
    if d not in ("left", "right", "backward", "forward"):
        if re.search(r"\b(?:dodge|dash|evade|step|strafe|move|sidestep)\s+left\b|\bleftward\b|\bleft\b", low_nodir_hand):
            d = "left"
        elif re.search(r"\b(?:dodge|dash|evade|step|strafe|move|sidestep)\s+right\b|\brightward\b|\bright\b", low_nodir_hand):
            d = "right"
        elif re.search(r"\b(backward|backwards|retreat|step\s+back|back\s+step|dodge\s+back|dash\s+back)\b", low_nodir_hand):
            d = "backward"
        else:
            d = "forward"

    fw = str(footwork or "").lower()
    if fw not in ("no_step", "step_forward", "step_back", "default"):
        if re.search(r"\b(no[- ]step|without\s+(?:a\s+)?step|planted|stationary|in[- ]place)\b", low):
            fw = "no_step"
        elif re.search(r"\b(forward[- ]step|step[- ]forward|with\s+(?:a\s+)?(?:forward\s+)?step|lunge[- ]step)\b", low):
            fw = "step_forward"
        elif re.search(r"\b(step[- ]back|back[- ]step|retreat[- ]step)\b", low):
            fw = "step_back"
        else:
            fw = "default"
    return h, d, fw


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
    stage_directions: list[str] | tuple[str, ...] | None = None,
    footwork: str = "default",
    sequence: list[str] | tuple[str, ...] | None = None,
    strike_limb: str | None = None,
) -> dict[str, Any]:
    """Construct a canonical ``R6_IK.blend`` controller ``pose_spec`` with dynamic Battlegrounds grammar."""
    stages = [str(s) for s in sequence if s] if sequence and len(sequence) >= 2 else [archetype]
    mod = NATIVE_STYLE_MODIFIERS.get(style, NATIVE_STYLE_MODIFIERS["aggressive"])

    # Route ALL multi-stage combos through independent per-stage solve + stitching
    # so cumulative root transforms, Hit.by / Smear attribution, and FK/IK legs stay exact.
    stage_defs: list[tuple[str, dict[str, Any]]] = []
    if len(stages) >= 2:
        for st_arch in stages:
            ak = st_arch if st_arch in NATIVE_ARCHETYPES else resolve_native_archetype(st_arch)
            stage_defs.append((ak, NATIVE_ARCHETYPES[ak]))
        needs_per_stage_solve = True
    else:
        needs_per_stage_solve = False

    stage_specs: list[dict[str, Any]] | None = None
    blend_frames_override: int | None = None
    stage_durs_override: list[float] | None = None
    if needs_per_stage_solve:
        stage_specs = []
        any_weapon = any(d.get("weapon") is not None for _, d in stage_defs)
        any_earlier_weapon = False
        if duration_s is not None:
            n_stages = len(stages)
            n_target = max(16 * n_stages + (n_stages - 1) * 7, int(round(float(duration_s) * int(fps))))
            blend_frames_override = max(
                6,
                min(max(12, int(round(0.20 * int(fps)))), (n_target - 16 * n_stages) // (n_stages - 1) - 1),
            )
            rem_frames = max(16 * n_stages, n_target - (n_stages - 1) * (blend_frames_override + 1))
            stage_durs_override = [
                (rem_frames // n_stages + (1 if i < (rem_frames % n_stages) else 0)) / float(fps)
                for i in range(n_stages)
            ]
        for st_i, st_arch in enumerate(stages):
            st_dur = stage_durs_override[st_i] if stage_durs_override is not None else None
            ak = st_arch if st_arch in NATIVE_ARCHETYPES else resolve_native_archetype(st_arch)
            if st_dur is None and ak in ("hero_idle", "combat_ready_idle"):
                st_dur = 0.70
            a_def = NATIVE_ARCHETYPES[ak]
            st_weapon = copy.deepcopy(a_def.get("weapon"))
            if weapon is not None and st_weapon is not None:
                st_weapon = copy.deepcopy(weapon)
            if stage_directions and st_i < len(stage_directions):
                st_dir = str(stage_directions[st_i])
            elif ak in ("dodge_dash", "dodge_roll", "parkour_roll", "aerial_flip", "backflip", "aerial_kick"):
                st_dir = direction
            elif st_i == 0 and not (
                st_weapon is not None
                and any(s in ("dodge_dash", "dodge_roll", "parkour_roll", "aerial_flip", "backflip", "aerial_kick") for s in stages[1:])
            ):
                st_dir = direction
            else:
                st_dir = "forward"
            sub_spec = build_native_pose_spec(
                ak,
                name=f"{name or stages[0]}_stage_{st_i}",
                style=style,
                fps=fps,
                duration_s=st_dur,
                weapon=st_weapon,
                two_hand=bool(a_def.get("two_hand", False)) if st_weapon is not None else False,
                handedness=handedness,
                direction=st_dir,
                footwork=footwork,
                sequence=None,
                strike_limb=None,
            )
            # Keep weapon carried steadily in front guard during dodge_dash inside weaponed combos
            # so the 4.2-stud blade stays in-hand without arm-counterbalance velocity spikes.
            if any_weapon and ak == "dodge_dash":
                sub_spec["offsets"] = {}
                carry_arm = "left_arm" if handedness == "left" else "right_arm"
                sx_carry = -1.0 if handedness == "left" else 1.0
                for k_sub in sub_spec.get("keys") or []:
                    k_sub[carry_arm] = {
                        "swing": 38.0,
                        "out": 12.0,
                        "twist": round(-6.0 * sx_carry, 2),
                        "slide": [0.0, 0.0, 0.0],
                    }
            # If an earlier stage carries a sword into an unarmed FK flip/roll, tuck the sword arm
            # rather than windmilling a 4.2-stud blade faster than the strike Hit peak.
            if any_earlier_weapon and st_weapon is None and str(a_def.get("legs", "ik")).lower() == "fk":
                carry_arm = "left_arm" if handedness == "left" else "right_arm"
                for k_sub in sub_spec.get("keys") or []:
                    arm_sp = k_sub.get(carry_arm)
                    if isinstance(arm_sp, dict) and "swing" in arm_sp:
                        arm_sp["swing"] = round(22.0 + 0.25 * (float(arm_sp["swing"]) - 22.0), 2)
                        arm_sp["out"] = round(max(-10.0, min(14.0, float(arm_sp.get("out", 0.0)))), 2)
                        if isinstance(arm_sp.get("slide"), list):
                            arm_sp["slide"] = [round(float(v) * 0.35, 4) for v in arm_sp["slide"]]
            if st_weapon is not None:
                any_earlier_weapon = True
            stage_specs.append(sub_spec)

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

    if handedness == "left" and direction == "left":
        eff_dir = "right"
    elif handedness == "left" and direction == "right":
        eff_dir = "left"
    else:
        eff_dir = direction
    _apply_direction_override(keys, first_arch_key, eff_dir)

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

    _apply_footwork_override(keys, footwork, handedness=handedness, arch_key=first_arch_key)

    emit_smear = bool(first_arch.get("emit_smear", (w_spec_final is not None) or bool(first_arch.get("hit_fracs"))))
    legs_mode = str(first_arch.get("legs", "ik")).lower()
    striker_meta = first_arch.get("striker")
    if striker_meta and handedness == "left":
        striker_meta = str(striker_meta).replace("Right", "Left") if "Right" in str(striker_meta) else striker_meta
    if strike_limb and strike_limb != "Blade":
        striker_meta = strike_limb

    combo_cat = str(first_arch.get("category", "combat"))
    if (
        len(stages) >= 2
        and w_spec_final is None
        and any(str(d.get("category", "combat")).lower() == "acrobatic" and str(d.get("legs", "ik")).lower() == "fk" for _, d in stage_defs)
    ):
        combo_cat = "acrobatic"

    is_expressive = bool(first_arch.get("expressive", False))
    arm_stretch_val = min(
        IK.R6_EXPRESSIVE_ARM_SLIDE_MAX,
        float(first_arch.get("arm_stretch", IK.R6_EXPRESSIVE_ARM_SLIDE_MAX if is_expressive else 0.24)),
    )
    arm_slide_min_val = float(
        first_arch.get("arm_slide_min", IK.R6_EXPRESSIVE_ARM_SLIDE_MIN if is_expressive else 0.0)
    )

    spec: dict[str, Any] = {
        "schema": 1,
        "name": name or f"{first_arch_key}_native_r6",
        "fps": int(fps),
        "loop": bool(first_arch.get("loop", False)),
        "priority": str(first_arch.get("priority", "Action")),
        "legs": legs_mode,
        "two_hand": use_two_hand_final,
        "expressive": is_expressive,
        "arm_slide_min": arm_slide_min_val,
        "arm_stretch": arm_stretch_val,
        "sharp_spacing": bool(first_arch.get("sharp_spacing", False)),
        "offsets": copy.deepcopy(first_arch.get("offsets", {"head": 2})),
        "keys": keys,
        "events": events,
        "source": {
            "kind": "r6_native_synth",
            "archetype": first_arch_key,
            "category": combo_cat,
            "sequence": stages if len(stages) >= 2 else None,
            "style": style,
            "handedness": handedness,
            "direction": direction,
            "footwork": footwork,
            "striker": striker_meta,
            "native_timed": bool(first_arch.get("native_timed", True)),
            "emit_smear": emit_smear,
            "head_chin_tuck_deg": float(first_arch.get("head_chin_tuck_deg", 0.0)),
            "head_chin_tuck_span": list(first_arch.get("head_chin_tuck_span", [0.10, 0.88])),
            "fk_floor_guard": bool(legs_mode == "fk" or first_arch.get("fk_floor_guard", False)),
            "weight": str(mod["weight"]),
        },
    }
    if stage_specs is not None:
        spec["stages"] = stage_specs
    if blend_frames_override is not None:
        spec["blend_frames"] = blend_frames_override
    if w_spec_final is not None:
        spec["sword"] = w_spec_final
    return spec


def _apply_post_solve_fk_guards(clip: dict[str, Any], pose_spec: dict[str, Any], root: str = ROOT) -> None:
    """Apply smooth bell-curve head chin tuck and lightweight FK floor guard across all R6 parts."""
    root = root or ROOT
    src = pose_spec.get("source") or (clip.get("source") or {})
    joints = clip.setdefault("joints", {})
    times = clip.get("times") or []
    n = len(times)
    if n < 2:
        return

    if str(clip.get("rig", "R6")).upper() == "R6":
        for jname in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
            if jname not in joints or len((joints[jname] or {}).get("frames") or []) != n:
                joints[jname] = {"frames": [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in range(n)]}

    chin_deg = float(src.get("head_chin_tuck_deg", 0.0))
    if abs(chin_deg) > 1e-3 and "Head" in joints and len(joints["Head"].get("frames") or []) == n:
        span = src.get("head_chin_tuck_span") or [0.10, 0.88]
        u0, u1 = float(span[0]), max(float(span[0]) + 1e-3, float(span[1]))
        h_frames = joints["Head"]["frames"]
        for i in range(n):
            u = i / float(max(n - 1, 1))
            if u0 <= u <= u1:
                w = math.sin(math.pi * (u - u0) / (u1 - u0)) ** 2
                R_cur = C.quat_mat(h_frames[i][:4])
                R_new = R_cur @ C.euler_mat((chin_deg * w, 0.0, 0.0))
                h_frames[i] = [round(float(v), 6) for v in C.mat_quat(R_new)] + list(h_frames[i][4:7])

    if src.get("fk_floor_guard") and "Torso" in joints and len(joints["Torso"].get("frames") or []) == n:
        rig_obj = C.load_rig(str(clip.get("rig", "R6")), root=root)
        ground = float(C.rest_ground(rig_obj, ["Right Leg", "Left Leg"]) or -3.0)
        frames_w = C.world_frames(clip, rig_obj)
        t_frames = joints["Torso"]["frames"]
        for i in range(n):
            min_y = min(
                float(C.lowest(rig_obj, part, frames_w[i][part]))
                for part in rig_obj["order"]
                if part in frames_w[i]
            )
            if min_y < ground - 0.015:
                lift_y = (ground - 0.01) - min_y
                t_frames[i] = list(t_frames[i][:4]) + [
                    t_frames[i][4],
                    round(float(t_frames[i][5]) + lift_y, 6),
                    t_frames[i][6],
                ]

    # Clear hand-into-Torso / hand-into-Head depth (collide.BARS['hand_torso']=0.35) cleanly without breaking two-hand grip or blade in-hand
    if str(clip.get("rig", "R6")).upper() == "R6" and "Torso" in joints and ("Right Arm" in joints or "Left Arm" in joints):
        rig_col = C.load_rig("R6", root=root)
        wf_col = C.world_frames(clip, rig_col)
        hand_end_loc = np.array([0.0, -0.9, 0.0, 1.0], dtype=float)
        two_hand_clip = bool(clip.get("two_hand"))
        sw_d = clip.get("sword") if isinstance(clip.get("sword"), dict) else None
        has_sw = bool(sw_d and isinstance(sw_d.get("tip"), list) and len(sw_d["tip"]) == n and isinstance(sw_d.get("grip_path"), list) and len(sw_d["grip_path"]) == n)
        root_tr = clip.get("root") if (isinstance(clip.get("root"), list) and len(clip["root"]) == n) else None
        raw_push = np.zeros((n, 3), dtype=float)
        for i in range(n):
            M_t = wf_col[i]["Torso"]
            inv_t = np.linalg.inv(M_t)
            inv_h = np.linalg.inv(wf_col[i]["Head"]) if "Head" in wf_col[i] else None
            need_fwd = 0.0
            for arm_n in ("Left Arm", "Right Arm"):
                if arm_n not in wf_col[i]:
                    continue
                hp_w = (wf_col[i][arm_n] @ hand_end_loc)[:3]
                for inv_b, half_b in ((inv_t, np.array([1.0, 1.0, 0.5])), (inv_h, np.array([1.0, 0.5, 0.5]))):
                    if inv_b is None:
                        continue
                    lp = (inv_b[:3, :3] @ hp_w) + inv_b[:3, 3]
                    rm = half_b - np.abs(lp)
                    if (rm > 0.0).all():
                        dep = float(rm.min())
                        if dep > 0.24:
                            # Push toward character forward (-Z in Torso/Head local frame) cleanly out of chest/head OBB
                            need_z = min(0.38, max(dep - 0.20, 0.5 + float(lp[2]) - 0.22) if lp[2] < 0.1 else (dep - 0.20))
                            need_fwd = max(need_fwd, need_z)
            if need_fwd > 1e-4:
                raw_push[i, 2] = -min(0.36, need_fwd)
        if float(np.abs(raw_push[:, 2]).max()) > 1e-4:
            # 3-tap smooth push curve so 1-frame pops never arise
            ker_p = np.array([0.25, 0.5, 0.25], dtype=float)
            sm_z = np.convolve(np.pad(raw_push[:, 2], (1, 1), mode="edge"), ker_p, mode="valid")
            sm_z = np.minimum(sm_z, raw_push[:, 2])
            for i in range(n):
                dz_loc = float(sm_z[i])
                if abs(dz_loc) < 1e-5:
                    continue
                dp_t = np.array([0.0, 0.0, dz_loc], dtype=float)
                for arm_n in ("Right Arm", "Left Arm"):
                    if arm_n in joints and len((joints[arm_n] or {}).get("frames") or []) == n:
                        fr_a = joints[arm_n]["frames"][i]
                        # In two-hand grip keep both arms locked together; else push only colliding arms
                        if two_hand_clip or arm_n == "Left Arm":
                            p_a = np.asarray(fr_a[4:7], dtype=float) + dp_t
                            pn = float(np.linalg.norm(p_a))
                            max_pn = max(0.45, float(pose_spec.get("arm_stretch", 0.45))) if pose_spec.get("expressive") else 0.45
                            if pn > max_pn:
                                p_a = p_a * (max_pn / pn)
                            joints[arm_n]["frames"][i] = list(fr_a[:4]) + [round(float(p_a[ax]), 5) for ax in range(3)]
                if has_sw and two_hand_clip:
                    dp_w = wf_col[i]["Torso"][:3, :3] @ dp_t
                    if root_tr is not None:
                        dp_rec = C.quat_mat(root_tr[i][:4]).T @ dp_w
                    else:
                        dp_rec = dp_w
                    sw_d["tip"][i] = [round(float(sw_d["tip"][i][ax]) + float(dp_rec[ax]), 4) for ax in range(3)]
                    sw_d["grip_path"][i] = [round(float(sw_d["grip_path"][i][ax]) + float(dp_rec[ax]), 4) for ax in range(3)]


def _build_limb_smear_arcs(
    clip: dict[str, Any],
    rig_obj: dict[str, Any],
    part_name: str,
    threshold_ratio: float = 0.45,
) -> list[dict[str, Any]]:
    """Build smear-arc descriptors for a specific R6 striker limb (e.g. Right Leg, Left Leg, Left Arm)."""
    times = np.asarray(clip["times"], dtype=float)
    n = len(times)
    if n < 3:
        return []
    frames = C.world_frames(clip, rig_obj)
    if part_name not in frames[0]:
        return []
    dt = np.maximum(np.diff(times), 1e-6)
    is_leg = "Leg" in part_name
    inner_y = 1.0 if is_leg else 0.5
    outer = np.asarray([(f[part_name] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3] for f in frames], dtype=float)
    inner = np.asarray([(f[part_name] @ np.array([0.0, inner_y, 0.0, 1.0]))[:3] for f in frames], dtype=float)
    sp = np.linalg.norm(np.diff(outer, axis=0), axis=1) / dt
    peak_sp = float(sp.max())
    if peak_sp < 2.0:
        return []
    thr = peak_sp * float(threshold_ratio)
    arcs: list[dict[str, Any]] = []
    i = 0
    while i < len(sp):
        if sp[i] >= thr:
            a = i
            while i + 1 < len(sp) and sp[i + 1] >= thr:
                i += 1
            b = min(n - 1, i + 1)
            if b - a >= 1:
                seg_v = outer[a : b + 1] - inner[a : b + 1]
                if len(seg_v) >= 3:
                    _, _, vt = np.linalg.svd(seg_v, full_matrices=False)
                    nrm = _unit(vt[-1])
                else:
                    nrm = _unit(np.cross(seg_v[-1], seg_v[0])) if len(seg_v) >= 2 else np.array([0.0, 1.0, 0.0])
                span = b - a + 1
                opacity = [round(math.sin(math.pi * (k + 0.5) / span), 3) for k in range(span)]
                arcs.append(
                    {
                        "part": part_name,
                        "start_f": int(a),
                        "end_f": int(b),
                        "t_start": round(float(times[a]), 4),
                        "t_end": round(float(times[b]), 4),
                        "peak_speed_studs_s": round(float(sp[a : max(a + 1, b)].max()), 2),
                        "plane_normal": [round(float(x), 4) for x in nrm],
                        "outer_arc": [[round(float(x), 4) for x in p] for p in outer[a : b + 1]],
                        "inner_arc": [[round(float(x), 4) for x in p] for p in inner[a : b + 1]],
                        "opacity_curve": opacity,
                    }
                )
        i += 1
    return arcs


def _stamp_step_events(clip: dict[str, Any], pose_spec: dict[str, Any]) -> None:
    """Emit FootL / FootR / Swing / ActiveStart / Hitstop* / Smear events on natively timed clips."""
    times = np.asarray(clip["times"], dtype=float)
    fps = float(C.clip_fps(clip))
    rig_name = str(clip.get("rig", "R6"))
    rig_obj = C.load_rig(rig_name, root=ROOT)
    n = len(times)

    # Preserve non-auto events + Stamp Hitstop & Smear around Hit(s)
    existing = [dict(e) for e in (clip.get("events") or [])]
    hit_evs = [e for e in existing if str(e.get("name", "")).lower() in C.HIT_NAMES]
    hits = [float(e["t"]) for e in hit_evs]
    src_meta = pose_spec.get("source") or (clip.get("source") or {})
    emit_smear = bool(src_meta.get("emit_smear", True))

    has_sword = isinstance(clip.get("sword"), dict) and bool(clip["sword"].get("tip"))
    striker_limb = src_meta.get("striker")
    if not striker_limb and hit_evs:
        by_val = hit_evs[0].get("by")
        if by_val and by_val != "Blade":
            striker_limb = str(by_val)
    if not striker_limb:
        striker_limb = "Left Arm" if src_meta.get("handedness") == "left" else "Right Arm"
    smear_part = "Right Arm" if (has_sword and src_meta.get("handedness") != "left") else (
        "Left Arm" if has_sword else str(striker_limb)
    )

    if emit_smear:
        if has_sword or smear_part == "Right Arm":
            arcs = CP.build_smear_arcs(clip, rig_obj)
            for a in arcs:
                a.setdefault("part", smear_part)
        else:
            arcs = _build_limb_smear_arcs(clip, rig_obj, smear_part)
    else:
        arcs = []

    if arcs:
        clip["smear_arcs"] = arcs
    else:
        clip.pop("smear_arcs", None)

    extra: list[dict[str, Any]] = []
    for ht in hits:
        extra.append({"name": "Swing", "t": round(max(0.0, ht - 4.0 / fps), 4)})
        extra.append({"name": "ActiveStart", "t": round(max(0.0, ht - 1.0 / fps), 4)})
        extra.append({"name": "HitstopStart", "t": round(ht, 4)})
        extra.append({"name": "HitstopEnd", "t": round(min(float(times[-1]), ht + 3.0 / fps), 4)})
        extra.append({"name": "ActiveEnd", "t": round(min(float(times[-1]), ht + 5.0 / fps), 4)})
    if arcs and emit_smear:
        best_arc = max(arcs, key=lambda a: a["peak_speed_studs_s"])
        dur = max(1.0 / fps, best_arc["t_end"] - best_arc["t_start"])
        arc_part = str(best_arc.get("part") or smear_part)
        extra.append({"name": "Smear", "t": best_arc["t_start"], "value": f"{arc_part};{dur:g}"})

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


def _compute_sword_sample_from_arm(
    M_arm_char: np.ndarray,
    sword_spec: dict[str, Any],
) -> tuple[list[float], list[float], list[float]]:
    """Compute character-space (tip, grip, edge) attached to an R6 arm transform."""
    gp = float(sword_spec.get("grip_pitch", 0.0))
    spacing = float(sword_spec.get("spacing", 0.75))
    blade_len = float(sword_spec.get("blade", 4.2))
    R_arm = M_arm_char[:3, :3]
    hand_ch = (M_arm_char @ np.array([0.0, -1.0, 0.0, 1.0], dtype=float))[:3]
    d_loc_ch = RS.P3_BLENDER_TO_CHAR @ IK._grip_dir_blender(gp)
    d_ch = _unit(R_arm @ d_loc_ch)
    e_loc_ch = RS.P3_BLENDER_TO_CHAR @ (-(IK._rot_axis([1.0, 0.0, 0.0], -gp)[:, 2]))
    e_ch = _unit(R_arm @ e_loc_ch)
    g_ch = hand_ch - d_ch * (spacing / 2.0)
    t_ch = hand_ch + d_ch * (blade_len + 0.36)
    return (
        [round(float(v), 4) for v in t_ch],
        [round(float(v), 4) for v in g_ch],
        [round(float(v), 4) for v in e_ch],
    )


def _stitch_stage_clips(
    stage_clips: list[dict[str, Any]],
    stage_specs: list[dict[str, Any]],
    pose_spec: dict[str, Any],
    *,
    root: str = ROOT,
) -> dict[str, Any]:
    """Stitch independently solved stage clips with smooth cubic crossfades, root chaining, and floor guards."""
    fps = int(pose_spec.get("fps", 60))
    rig_obj = C.load_rig("R6", root=root or ROOT)
    ground = float(C.rest_ground(rig_obj, ["Right Leg", "Left Leg"]) or -3.0)
    deform_names = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
    blend_f = int(pose_spec.get("blend_frames") or max(12, int(round(0.20 * fps))))

    sw_spec = next((s.get("sword") for s in stage_specs if isinstance(s.get("sword"), dict)), None)
    handedness = str((pose_spec.get("source") or {}).get("handedness", "right")).lower()
    primary_arm = "Left Arm" if handedness == "left" else "Right Arm"

    out_joints: dict[str, list[list[float]]] = {jn: [] for jn in deform_names}
    out_root: list[list[float]] = []
    out_events: list[dict[str, Any]] = []
    out_smear_arcs: list[dict[str, Any]] = []
    out_tips: list[list[float]] = []
    out_grips: list[list[float]] = []
    out_edges: list[list[float]] = []

    has_any_root = any(isinstance(c.get("root"), list) and len(c["root"]) == len(c["times"]) for c in stage_clips)
    cur_R_root = np.eye(3, dtype=float)
    cur_p_root = np.zeros(3, dtype=float)
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)

    def _pack_root(Rm: np.ndarray, pv: np.ndarray) -> list[float]:
        return [round(float(v), 6) for v in C.mat_quat(Rm)] + [round(float(v), 5) for v in pv]

    def _slerp_dir(d0: np.ndarray, d1: np.ndarray, u: float) -> np.ndarray:
        a, b = _unit(d0), _unit(d1)
        dot = float(np.clip(np.dot(a, b), -1.0, 1.0))
        if dot > 0.9995:
            return _unit(a * (1.0 - u) + b * u)
        if dot < -0.9995:
            ortho = np.cross(a, np.array([0.0, 1.0, 0.0]) if abs(a[1]) < 0.9 else np.array([1.0, 0.0, 0.0]))
            ortho = _unit(ortho)
            ang = math.pi * u
            return _unit(a * math.cos(ang) + ortho * math.sin(ang))
        om = math.acos(dot)
        return _unit((math.sin((1.0 - u) * om) * a + math.sin(u * om) * b) / math.sin(om))

    def _torso_mat(fr_dict: dict[str, list[float]]) -> np.ndarray:
        xform = {jn: (C.quat_mat(fr_dict[jn][:4]), np.asarray(fr_dict[jn][4:7], dtype=float)) for jn in deform_names}
        return C.fk(rig_obj, xform)["Torso"]

    def _should_sheathe_stage(sub_spec: dict[str, Any]) -> bool:
        if sub_spec.get("sword") is not None:
            return False
        sub_arch = str((sub_spec.get("source") or {}).get("archetype") or "")
        return sub_arch != "dodge_dash"

    sx_sheath = -1.0 if handedness == "left" else 1.0
    sheath_len = (float(sw_spec.get("blade", 4.2)) + 0.36 + float(sw_spec.get("spacing", 0.75)) / 2.0) if sw_spec is not None else 4.92
    d_sheath_loc = _unit(np.array([-0.38 * sx_sheath, -0.925, 0.0], dtype=float))
    g_sheath_loc = -0.5 * sheath_len * d_sheath_loc + np.array([0.0, 0.0, 0.45], dtype=float)
    e_sheath_loc = np.array([0.0, 0.0, 1.0], dtype=float)
    sword_sheathed = False

    def _append_sheathed_sword(fr_dict: dict[str, list[float]], seg_len: float = sheath_len) -> None:
        M_t = _torso_mat(fr_dict)
        R_t = M_t[:3, :3]
        g_ch = (M_t @ np.append(g_sheath_loc, 1.0))[:3]
        d_ch = _unit(R_t @ d_sheath_loc)
        t_ch = g_ch + d_ch * seg_len
        e_ch = _unit(R_t @ e_sheath_loc)
        out_tips.append([round(float(v), 4) for v in t_ch])
        out_grips.append([round(float(v), 4) for v in g_ch])
        out_edges.append([round(float(v), 4) for v in e_ch])

    def _append_sword_for_frame(fr_dict: dict[str, list[float]]) -> None:
        if sw_spec is None:
            return
        xform = {jn: (C.quat_mat(fr_dict[jn][:4]), np.asarray(fr_dict[jn][4:7], dtype=float)) for jn in deform_names}
        fk_m = C.fk(rig_obj, xform)
        t_ch, g_ch, e_ch = _compute_sword_sample_from_arm(fk_m[primary_arm], sw_spec)
        out_tips.append(t_ch)
        out_grips.append(g_ch)
        out_edges.append(e_ch)

    for st_i, sc in enumerate(stage_clips):
        n_sc = len(sc["times"])
        sc_joints = sc.get("joints") or {}
        sc_root = sc.get("root") if isinstance(sc.get("root"), list) and len(sc["root"]) == n_sc else [
            [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in range(n_sc)
        ]

        # Transform stage root track into cumulative world frame
        xf_root: list[list[float]] = []
        last_R, last_p = cur_R_root.copy(), cur_p_root.copy()
        for rk in sc_root:
            Rm = cur_R_root @ C.quat_mat(rk[:4])
            pv = cur_p_root + cur_R_root @ np.asarray(rk[4:7], dtype=float)
            xf_root.append(_pack_root(Rm, pv))
            last_R, last_p = Rm, pv

        def _sc_frame(jn: str, idx: int) -> list[float]:
            fr_list = (sc_joints.get(jn) or {}).get("frames") or []
            if idx < len(fr_list):
                return [float(v) for v in fr_list[idx]]
            return [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]

        sc_sw = sc.get("sword") if isinstance(sc.get("sword"), dict) and sc["sword"].get("tip") and len(sc["sword"]["tip"]) == n_sc else None
        entering_sheath = (sw_spec is not None and sc_sw is None and _should_sheathe_stage(stage_specs[st_i]))
        leaving_sheath = (sw_spec is not None and sc_sw is not None and sword_sheathed)
        if st_i == 0 and entering_sheath:
            sword_sheathed = True

        if st_i > 0:
            prev_pose = {jn: list(out_joints[jn][-1]) for jn in deform_names}
            next_pose = {jn: _sc_frame(jn, 0) for jn in deform_names}
            held_root = _pack_root(cur_R_root, cur_p_root)
            if entering_sheath and not sword_sheathed and out_tips:
                M_prev_t = _torso_mat(prev_pose)
                M_prev_t_inv = np.linalg.inv(M_prev_t)
                g_prev_ch = np.asarray(out_grips[-1], dtype=float)
                t_prev_ch = np.asarray(out_tips[-1], dtype=float)
                e_prev_ch = np.asarray(out_edges[-1], dtype=float)
                seg_len_sh = max(1.0, float(np.linalg.norm(t_prev_ch - g_prev_ch)))
                g_loc_start = (M_prev_t_inv @ np.append(g_prev_ch, 1.0))[:3]
                t_loc_start = (M_prev_t_inv @ np.append(t_prev_ch, 1.0))[:3]
                d_loc_start = _unit(t_loc_start - g_loc_start)
                e_loc_start = _unit(M_prev_t[:3, :3].T @ e_prev_ch)
                out_events.append({"name": "SwordSheathe", "t": round(len(out_joints["Torso"]) / float(fps), 6)})
                sword_sheathed = True
                sh_mode = "to_sheath"
            elif leaving_sheath:
                M_next_t = _torso_mat(next_pose)
                M_next_t_inv = np.linalg.inv(M_next_t)
                g_next_ch = np.asarray(sc_sw["grip_path"][0], dtype=float)
                t_next_ch = np.asarray(sc_sw["tip"][0], dtype=float)
                e_next_ch = np.asarray(sc_sw["edge"][0], dtype=float)
                seg_len_sh = max(1.0, float(np.linalg.norm(t_next_ch - g_next_ch)))
                g_loc_end = (M_next_t_inv @ np.append(g_next_ch, 1.0))[:3]
                t_loc_end = (M_next_t_inv @ np.append(t_next_ch, 1.0))[:3]
                d_loc_end = _unit(t_loc_end - g_loc_end)
                e_loc_end = _unit(M_next_t[:3, :3].T @ e_next_ch)
                sh_mode = "from_sheath"
            elif sword_sheathed and sc_sw is None:
                seg_len_sh = sheath_len
                sh_mode = "stay_sheathed"
            else:
                sh_mode = "in_hand"

            for k in range(1, blend_f + 1):
                s = k / float(blend_f + 1)
                u = s * s * (3.0 - 2.0 * s)
                fr_b: dict[str, list[float]] = {}
                for jn in deform_names:
                    q = C.slerp(prev_pose[jn][:4], next_pose[jn][:4], u)
                    p = [prev_pose[jn][c] * (1.0 - u) + next_pose[jn][c] * u for c in range(4, 7)]
                    fr_b[jn] = [round(float(v), 6) for v in q] + [round(float(v), 6) for v in p]
                # Lift Left Leg slightly in a natural mid-transition step so stance-width shift has <= 0.05 st/frame slide
                step_lift = 0.24 * math.sin(math.pi * s)
                if step_lift > 0.02:
                    fr_b["Left Leg"][5] = round(float(fr_b["Left Leg"][5]) + step_lift, 6)
                # Ground/floor guard on transition frame
                xform = {jn: (C.quat_mat(fr_b[jn][:4]), np.asarray(fr_b[jn][4:7], dtype=float)) for jn in deform_names}
                fk_m = C.fk(rig_obj, xform)
                min_sole_y = min(float((fk_m["Right Leg"] @ sole_loc)[1]), float((fk_m["Left Leg"] @ sole_loc)[1]))
                min_any_y = min(float(C.lowest(rig_obj, p, fk_m[p])) for p in deform_names)
                if min_sole_y > ground + 0.015:
                    # Gently settle Torso down so planted Right Leg sole stays on floor during stance blend
                    dy_settle = ground - min_sole_y
                    if min_any_y + dy_settle >= ground - 0.015:
                        fr_b["Torso"][5] = round(float(fr_b["Torso"][5]) + dy_settle, 6)
                elif min_any_y < ground - 0.01:
                    fr_b["Torso"][5] = round(float(fr_b["Torso"][5]) + (ground - 0.005 - min_any_y), 6)
                for jn in deform_names:
                    out_joints[jn].append(fr_b[jn])
                if has_any_root:
                    out_root.append(held_root)
                if sw_spec is not None:
                    if sh_mode == "to_sheath":
                        M_bt = _torso_mat(fr_b)
                        g_l = g_loc_start * (1.0 - u) + g_sheath_loc * u
                        d_l = _slerp_dir(d_loc_start, d_sheath_loc, u)
                        e_l = _unit(e_loc_start * (1.0 - u) + e_sheath_loc * u)
                        g_c = (M_bt @ np.append(g_l, 1.0))[:3]
                        d_c = _unit(M_bt[:3, :3] @ d_l)
                        out_tips.append([round(float(v), 4) for v in (g_c + d_c * seg_len_sh)])
                        out_grips.append([round(float(v), 4) for v in g_c])
                        out_edges.append([round(float(v), 4) for v in _unit(M_bt[:3, :3] @ e_l)])
                    elif sh_mode == "from_sheath":
                        M_bt = _torso_mat(fr_b)
                        g_l = g_sheath_loc * (1.0 - u) + g_loc_end * u
                        d_l = _slerp_dir(d_sheath_loc, d_loc_end, u)
                        e_l = _unit(e_sheath_loc * (1.0 - u) + e_loc_end * u)
                        g_c = (M_bt @ np.append(g_l, 1.0))[:3]
                        d_c = _unit(M_bt[:3, :3] @ d_l)
                        out_tips.append([round(float(v), 4) for v in (g_c + d_c * seg_len_sh)])
                        out_grips.append([round(float(v), 4) for v in g_c])
                        out_edges.append([round(float(v), 4) for v in _unit(M_bt[:3, :3] @ e_l)])
                    elif sh_mode == "stay_sheathed":
                        _append_sheathed_sword(fr_b, seg_len_sh)
                    else:
                        _append_sword_for_frame(fr_b)

            if sh_mode == "from_sheath":
                out_events.append({"name": "SwordDraw", "t": round(len(out_joints["Torso"]) / float(fps), 6)})
                sword_sheathed = False

        f_offset = len(out_joints["Torso"])
        t_offset = f_offset / float(fps)
        for i in range(n_sc):
            fr_i = {jn: _sc_frame(jn, i) for jn in deform_names}
            for jn in deform_names:
                out_joints[jn].append(fr_i[jn])
            if has_any_root:
                out_root.append(xf_root[i])
            if sw_spec is not None:
                if sc_sw is not None:
                    out_tips.append([round(float(v), 4) for v in sc_sw["tip"][i]])
                    out_grips.append([round(float(v), 4) for v in sc_sw["grip_path"][i]])
                    out_edges.append([round(float(v), 4) for v in sc_sw["edge"][i]])
                elif sword_sheathed or entering_sheath:
                    _append_sheathed_sword(fr_i, sheath_len)
                else:
                    _append_sword_for_frame(fr_i)

        for ev in sc.get("events") or []:
            ev2 = dict(ev)
            ev2["t"] = round(float(ev2["t"]) + t_offset, 6)
            out_events.append(ev2)

        for arc in sc.get("smear_arcs") or []:
            arc2 = copy.deepcopy(arc)
            arc2["start_f"] = int(arc["start_f"]) + f_offset
            arc2["end_f"] = int(arc["end_f"]) + f_offset
            arc2["t_start"] = round(float(arc["t_start"]) + t_offset, 4)
            arc2["t_end"] = round(float(arc["t_end"]) + t_offset, 4)
            out_smear_arcs.append(arc2)

        cur_R_root, cur_p_root = last_R, last_p

    n_total = len(out_joints["Torso"])
    times = [round(i / float(fps), 6) for i in range(n_total)]
    out_events.sort(key=lambda e: float(e["t"]))
    src_meta = dict(pose_spec.get("source") or {})
    clip: dict[str, Any] = {
        "schema": 1,
        "name": pose_spec.get("name", "multi_stage_native_r6"),
        "rig": "R6",
        "fps": fps,
        "duration": times[-1],
        "loop": False,
        "priority": str(pose_spec.get("priority", "Action")),
        "joints": {jn: {"frames": frs} for jn, frs in out_joints.items()},
        "times": times,
        "events": out_events,
        "source": {
            **(stage_clips[0].get("source") or {}),
            **src_meta,
            "native_timed": True,
            "multi_stage_stitched": True,
        },
    }
    if out_smear_arcs:
        clip["smear_arcs"] = out_smear_arcs
    if has_any_root:
        clip["root"] = out_root
    if sw_spec is not None and out_tips:
        blade_len = float(sw_spec.get("blade", 4.2))
        spacing = float(sw_spec.get("spacing", 0.75))
        clip["sword"] = {
            "length": blade_len + 0.36 + spacing / 2.0,
            "grip": spacing,
            "tip": out_tips,
            "grip_path": out_grips,
            "edge": out_edges,
        }
        if sw_spec.get("kind"):
            clip["sword"]["kind"] = str(sw_spec["kind"])
    return clip


def _strip_root_from_sword(clip: dict[str, Any]) -> None:
    """Convert Blender-baked world-space `sword` tracks into root-relative character space.

    ``pose_r6.py`` writes ``sword`` in world space while ``ik_solver._restore_event_by_and_root``
    strips ``clip['root']`` from ``Torso`` only, leaving ``sword`` with ``root`` double-applied
    when ``thumbs.blade_line`` / ``clip.metrics`` re-applies ``clip['root']``.
    """
    root_tr = clip.get("root")
    sw = clip.get("sword")
    times = clip.get("times") or []
    if not (isinstance(root_tr, list) and isinstance(sw, dict) and len(root_tr) == len(times)):
        return
    tips = sw.get("tip")
    grips = sw.get("grip_path")
    edges = sw.get("edge")
    if not (isinstance(tips, list) and len(tips) == len(times)):
        return
    for i, rk in enumerate(root_tr):
        Rm = C.quat_mat(rk[:4])
        pv = np.asarray(rk[4:7], dtype=float)
        t_ch = Rm.T @ (np.asarray(tips[i], dtype=float) - pv)
        tips[i] = [round(float(v), 4) for v in t_ch]
        if isinstance(grips, list) and i < len(grips):
            g_ch = Rm.T @ (np.asarray(grips[i], dtype=float) - pv)
            grips[i] = [round(float(v), 4) for v in g_ch]
        if isinstance(edges, list) and i < len(edges):
            e_ch = Rm.T @ np.asarray(edges[i], dtype=float)
            edges[i] = [round(float(v), 4) for v in e_ch]


def _solve_and_stitch_stages(
    pose_spec: dict[str, Any],
    *,
    r6_backend: str = "auto",
    save_blend_path: str | None = None,
    root: str = ROOT,
) -> dict[str, Any]:
    """Solve each stage spec in ``pose_spec['stages']`` with its own IK/FK settings and stitch cleanly."""
    root = root or ROOT
    stage_specs = pose_spec["stages"]
    bl = IK.find_blender() if r6_backend in ("auto", "blender") else None
    blend_exists = os.path.isfile(os.path.join(root, "assets", "rigs", "R6_IK.blend"))
    if r6_backend == "blender" and (bl is None or not blend_exists):
        raise FileNotFoundError("Blender or assets/rigs/R6_IK.blend missing for r6_backend='blender'")

    stage_clips: list[dict[str, Any]] = []
    for sub_spec in stage_specs:
        if bl is not None and blend_exists and r6_backend != "cpu":
            cl = IK.solve_r6_blend(sub_spec, save_blend_path=None, root=root, blender_bin=bl)
            _strip_root_from_sword(cl)
        else:
            cl = IK.solve_r6_softik_cpu(sub_spec, root=root, expressive=bool(sub_spec.get("expressive", False)))
        if sub_spec.get("two_hand"):
            cl["two_hand"] = True
        cl["source"] = {**(cl.get("source") or {}), **(sub_spec.get("source") or {})}
        _apply_post_solve_fk_guards(cl, sub_spec, root=root)
        _stamp_step_events(cl, sub_spec)
        stage_clips.append(cl)
    return _stitch_stage_clips(stage_clips, stage_specs, pose_spec, root=root)


def synthesize_native_r6(
    archetype_or_prompt: str,
    *,
    name: str | None = None,
    style: str = "aggressive",
    fps: int = 60,
    duration_s: float | None = None,
    weapon: dict[str, Any] | None = None,
    two_hand: bool | None = None,
    handedness: str | None = None,
    direction: str | None = None,
    footwork: str | None = None,
    sequence: list[str] | tuple[str, ...] | None = None,
    strike_limb: str | None = None,
    r6_backend: str = "auto",
    save_blend_path: str | None = None,
    blocking_clip: bool = False,
    root: str = ROOT,
) -> dict[str, Any]:
    """Synthesize a native R6 Battlegrounds clip directly via ``R6_IK.blend`` (or calibrated CPU fallback)."""
    root = root or ROOT
    h_eff, d_eff, fw_eff = _parse_prompt_modifiers(
        archetype_or_prompt, handedness=handedness, direction=direction, footwork=footwork
    )
    pose_spec = build_native_pose_spec(
        archetype_or_prompt,
        name=name,
        style=style,
        fps=fps,
        duration_s=duration_s,
        weapon=weapon,
        two_hand=two_hand,
        handedness=h_eff,
        direction=d_eff,
        footwork=fw_eff,
        sequence=sequence,
        strike_limb=strike_limb,
    )
    if isinstance(pose_spec.get("stages"), list) and len(pose_spec["stages"]) >= 2:
        clip = _solve_and_stitch_stages(
            pose_spec, r6_backend=r6_backend, save_blend_path=save_blend_path, root=root
        )
    else:
        bl = IK.find_blender() if r6_backend in ("auto", "blender") else None
        blend_exists = os.path.isfile(os.path.join(root, "assets", "rigs", "R6_IK.blend"))
        if r6_backend == "blender" and (bl is None or not blend_exists):
            raise FileNotFoundError("Blender or assets/rigs/R6_IK.blend missing for r6_backend='blender'")

        if bl is not None and blend_exists and r6_backend != "cpu":
            clip = IK.solve_r6_blend(pose_spec, save_blend_path=save_blend_path, root=root, blender_bin=bl)
            _strip_root_from_sword(clip)
        else:
            clip = IK.solve_r6_softik_cpu(pose_spec, root=root, expressive=bool(pose_spec.get("expressive", False)))

        if pose_spec.get("two_hand"):
            clip["two_hand"] = True
        clip["source"] = {**(clip.get("source") or {}), **pose_spec["source"]}
        _apply_post_solve_fk_guards(clip, pose_spec, root=root)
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
    elif any(w in name_low for w in ("muay", "nak muai", "thai")):
        arch = "muay_thai_combo"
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
            r_rig = C.load_rig(ref_clip.get("rig", "R15"), root=ROOT)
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
    root: str = ROOT,
) -> dict[str, Any]:
    """Translate an R15/SOMA reference clip into native R6 using semantic beats only."""
    root = root or ROOT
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
            ref, name=name, style=style_opt, r6_backend=r6_backend, save_blend_path=blend_out, root=ROOT
        )
    else:
        res = synthesize_native_r6(
            arch, name=name, style=style_opt or "aggressive", r6_backend=r6_backend, save_blend_path=blend_out, root=ROOT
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

        rep = AV.score_clip(res["clip"], root=ROOT)
        AV.render_vision_sheet(res["clip"], rep, vision_sheet, root=ROOT)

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
